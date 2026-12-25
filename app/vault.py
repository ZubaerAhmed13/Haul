"""Encrypts sign-ins with AES-256-GCM. The key is not next to them but in the Mac's keychain, or on
Windows locked to your Windows account, so a copied folder or a backup is useless to anyone else."""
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


class Vault:
    def __init__(self, folder):
        self.file, self._key, self.lock = folder / 'key.bin', None, threading.Lock()

    def key(self):
        with self.lock:
            if not self._key:
                self._key = bytes.fromhex(HANDED) if HANDED else self.keychain() if KEYCHAIN else self.from_file()
            return self._key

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

    def save(self, path, text):
        from Cryptodome.Cipher import AES
        nonce = secrets.token_bytes(12)
        box = AES.new(self.key(), AES.MODE_GCM, nonce=nonce)
        box.update(MARK + path.name.encode())  # the seal also covers which file this is
        data, tag = box.encrypt_and_digest(text.encode())
        private_write(path, MARK + nonce + tag + data)

    def load(self, path):
        from Cryptodome.Cipher import AES
        raw = path.read_bytes()
        if not raw.startswith(MARK):
            raise Locked('Not a sealed file.')
        box = AES.new(self.key(), AES.MODE_GCM, nonce=raw[5:17])
        box.update(MARK + path.name.encode())
        try:
            return box.decrypt_and_verify(raw[33:], raw[17:33]).decode()
        except ValueError:
            raise Locked('This saved sign-in was changed, so Haul does not use it.') from None
