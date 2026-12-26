"""Encrypts everything private that Haul keeps: sign-ins, your list, bookmarks, history. It uses AES-256-GCM. The key is not next to them but in the Mac's keychain, or on
Windows locked to your Windows account, so a copied folder or a backup is useless to anyone else."""
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading

MARK = b'HAUL1'
NAME = 'Haul sign-ins'
SECURITY = os.environ.get('HAUL_TEST_SECURITY') or '/usr/bin/security'
HANDED = os.environ.pop('HAUL_KEY', '')  # on Android the phone's key store keeps it and the app hands it over at the start
KEYCHAIN = sys.platform == 'darwin' or bool(os.environ.get('HAUL_TEST_SECURITY'))


class Locked(Exception):
    pass


def private_write(path, data):
    """Written completely or not at all, and only for this user."""
    tmp = path.with_name(path.name + '.new')
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600), 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def dpapi(data, lock):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_char))]
    given, out = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char))), Blob()
    call = ctypes.windll.crypt32.CryptProtectData if lock else ctypes.windll.crypt32.CryptUnprotectData
    if not call(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(out)):
        raise Locked('Windows did not open the key for the saved sign-ins.')
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(out.data, ctypes.c_void_p))


class WrongPassword(Exception):
    pass


def stretch(password, salt):
    """Makes every guess at a password slow and expensive."""
    from Cryptodome.Protocol.KDF import scrypt
    return scrypt(password.encode(), salt, 32, 2 ** 15, 8, 1)


def shut(key, name, data):
    from Cryptodome.Cipher import AES
    nonce = secrets.token_bytes(12)
    box = AES.new(key, AES.MODE_GCM, nonce=nonce)
    box.update(MARK + name.encode())  # the seal also covers which file this is
    data, tag = box.encrypt_and_digest(data)
    return MARK + nonce + tag + data


def unshut(key, name, raw):
    from Cryptodome.Cipher import AES
    if not raw.startswith(MARK):
        raise Locked('Not a sealed file.')
    box = AES.new(key, AES.MODE_GCM, nonce=raw[5:17])
    box.update(MARK + name.encode())
    try:
        return box.decrypt_and_verify(raw[33:], raw[17:33])
    except ValueError:
        raise Locked('This saved file was changed, so Haul does not use it.') from None


class Vault:
    """One random key seals the files. That key itself is sealed with the key of this device and, if you chose one, your password."""

    def __init__(self, folder):
        self.file, self._key, self.lock = folder / 'key.bin', None, threading.RLock()
        self.data_file, self._data = folder / 'data.key', None

    def key(self):
        with self.lock:
            if not self._key:
                self._key = bytes.fromhex(HANDED) if HANDED else self.keychain() if KEYCHAIN else self.from_file()
            return self._key

    def read_data_file(self):
        try:
            return json.loads(self.data_file.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            raise Locked('The key for your saved data is damaged.') from None

    def has_password(self):
        try:
            return bool((self.read_data_file() or {}).get('salt'))
        except Locked:
            return False

    @property
    def sealed(self):
        """True until the password was given."""
        return self._data is None and self.has_password()

    def outer(self, password, salt):
        return hmac.new(self.key(), stretch(password, salt) if salt else b'', hashlib.sha256).digest()

    def write_data_key(self, password):
        salt = secrets.token_bytes(16) if password else b''
        box = shut(self.outer(password, salt), 'data.key', self._data)
        private_write(self.data_file, json.dumps({'salt': salt.hex(), 'box': box.hex()}).encode())

    def data_key(self):
        with self.lock:
            if self._data is None:
                kept = self.read_data_file()
                if kept is None:
                    self._data = secrets.token_bytes(32)
                    self.write_data_key('')
                elif kept['salt']:
                    raise Locked('Haul is locked.')
                else:
                    self._data = unshut(self.outer('', b''), 'data.key', bytes.fromhex(kept['box']))
            return self._data

    def right(self, password):
        kept = self.read_data_file()
        if not kept or not kept['salt']:
            return not password
        try:
            return hmac.compare_digest(unshut(self.outer(password, bytes.fromhex(kept['salt'])), 'data.key', bytes.fromhex(kept['box'])), self._data or b'') if self._data else \
                bool(unshut(self.outer(password, bytes.fromhex(kept['salt'])), 'data.key', bytes.fromhex(kept['box'])))
        except Locked:
            return False

    def unlock(self, password):
        with self.lock:
            kept = self.read_data_file()
            if kept and kept['salt']:
                try:
                    self._data = unshut(self.outer(password, bytes.fromhex(kept['salt'])), 'data.key', bytes.fromhex(kept['box']))
                except Locked:
                    raise WrongPassword from None

    def set_password(self, old, new):
        with self.lock:
            if self.has_password() and not self.right(old):
                raise WrongPassword
            self.data_key()
            self.write_data_key(new)

    def start_over(self):
        """You forgot the password: a new key. Whatever was sealed with the old one is lost."""
        with self.lock:
            self.data_file.unlink(missing_ok=True)
            self._data = None

    def keychain(self):
        def run(*args, text=None):
            try:
                return subprocess.run([SECURITY, *args], input=text, capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as e:
                raise Locked(f'The keychain did not answer: {e}') from None

        def read():
            r = run('find-generic-password', '-a', 'haul', '-s', NAME, '-w')
            if r.returncode == 44:  # there is none yet
                return None
            if r.returncode or not re.fullmatch(r'[0-9a-f]{64}', r.stdout.strip()):
                raise Locked('Your keychain is locked.')
            return bytes.fromhex(r.stdout.strip())
        if key := read():
            return key
        # Given as input and not as an argument, because every program can see the arguments of others.
        run('-i', text=f'add-generic-password -a haul -s "{NAME}" -w {secrets.token_hex(32)}\n')
        if key := read():
            return key
        raise Locked('The keychain did not save the key.')

    def from_file(self):
        windows = os.name == 'nt'
        try:
            raw = self.file.read_bytes()
            key = dpapi(raw, False) if windows else raw
            if len(key) != 32:
                raise Locked('The key for the saved sign-ins is damaged.')
            return key
        except FileNotFoundError:
            key = secrets.token_bytes(32)
            private_write(self.file, dpapi(key, True) if windows else key)
            return key

    def save(self, path, data):
        private_write(path, shut(self.data_key(), path.name, data.encode() if isinstance(data, str) else data))

    def load_bytes(self, path):
        raw = path.read_bytes()
        try:
            return unshut(self.data_key(), path.name, raw)
        except Locked:
            if self.sealed:
                raise
            return unshut(self.key(), path.name, raw)  # from Haul 1.6 or older; the next save uses the new key

    def load(self, path):
        return self.load_bytes(path).decode()


class Diary:
    """History with a password of its own. New pages can always be added, but only the password shows what is in it:
    adding uses a public key, reading needs the private one, and that is sealed with the password."""

    def __init__(self, vault, folder):
        self.vault, self.file, self.new, self.head = vault, folder / 'history.enc', folder / 'history-new.enc', folder / 'history.key'
        self._secret, self.lock = None, threading.RLock()

    def card(self):
        try:
            return json.loads(self.vault.load(self.head)) if self.head.exists() else None
        except (OSError, ValueError):
            return None

    @property
    def locked(self):
        return self.card() is not None and self._secret is None

    def close(self):
        self._secret = None

    @staticmethod
    def mix(point):
        return hashlib.sha256(b'HAUL-history' + int(point.x).to_bytes(32, 'big')).digest()

    def read(self):
        with self.lock:
            if self.card() is None:
                return self._merge(json.loads(self.vault.load(self.file)) if self.file.exists() else [], [])
            if self._secret is None:
                raise Locked('The history is locked.')
            old = json.loads(unshut(self.mix(self._secret.pointQ * self._secret.d), self.file.name, self.vault.load_bytes(self.file))) if self.file.exists() else []
            return self._merge(old, self._waiting())

    def _waiting(self):
        from Cryptodome.PublicKey import ECC
        out = []
        for line in self.vault.load(self.new).splitlines() if self.new.exists() else ():
            x, y, box = line.split(':')
            out += json.loads(unshut(self.mix(ECC.EccPoint(int(x, 16), int(y, 16), 'P-256') * self._secret.d), 'visit', bytes.fromhex(box)))
        return out

    @staticmethod
    def _merge(old, fresh):
        seen, out = set(), []
        for v in sorted([*fresh, *old], key=lambda v: -v['at']):
            if v['url'] not in seen:
                seen.add(v['url'])
                out.append(v)
        return out[:2000]

    def write(self, items):
        """Replaces everything. Needs the history to be open."""
        with self.lock:
            text = json.dumps(items)
            if self.card() is None:
                self.vault.save(self.file, text)
            else:
                if self._secret is None:
                    raise Locked('The history is locked.')
                self.vault.save(self.file, shut(self.mix(self._secret.pointQ * self._secret.d), self.file.name, text.encode()))
                self.new.unlink(missing_ok=True)

    def add(self, visits):
        with self.lock:
            card = self.card()
            if card is None or self._secret is not None:
                return self.write(self._merge(self.read(), visits))
            from Cryptodome.PublicKey import ECC
            mine = ECC.generate(curve='P-256')
            box = shut(self.mix(ECC.EccPoint(int(card['x'], 16), int(card['y'], 16), 'P-256') * mine.d), 'visit', json.dumps(visits).encode())
            old = self.vault.load(self.new).splitlines() if self.new.exists() else []
            self.vault.save(self.new, '\n'.join([*old[-1500:], f'{int(mine.pointQ.x):x}:{int(mine.pointQ.y):x}:{box.hex()}']))

    def wipe(self):
        with self.lock:
            for f in (self.file, self.new):
                f.unlink(missing_ok=True)

    def unlock(self, password):
        from Cryptodome.PublicKey import ECC
        with self.lock:
            card = self.card()
            if card:
                try:
                    raw = unshut(stretch(password, bytes.fromhex(card['salt'])), 'history.key', bytes.fromhex(card['box']))
                except Locked:
                    raise WrongPassword from None
                self._secret = ECC.construct(curve='P-256', d=int.from_bytes(raw, 'big'))

    def set_password(self, old, new):
        from Cryptodome.PublicKey import ECC
        with self.lock:
            if self.card():
                self.unlock(old)
            items = self.read()
            if not new:
                self.head.unlink(missing_ok=True)
                self._secret = None
                self.new.unlink(missing_ok=True)
                return self.write(items)
            secret, salt = ECC.generate(curve='P-256'), secrets.token_bytes(16)
            box = shut(stretch(new, salt), 'history.key', int(secret.d).to_bytes(32, 'big'))
            self.vault.save(self.head, json.dumps({'x': f'{int(secret.pointQ.x):x}', 'y': f'{int(secret.pointQ.y):x}', 'salt': salt.hex(), 'box': box.hex()}))
            self._secret = secret
            self.write(items)

    def start_over(self):
        self.wipe()
        self.head.unlink(missing_ok=True)
        self._secret = None
