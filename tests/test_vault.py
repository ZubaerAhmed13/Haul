"""Seals a pretend sign-in with the real key store of this computer: keychain, Windows account, or a private file on Linux.

Usage: <python that runs Haul> -B tests/test_vault.py"""
import subprocess
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / 'app'
sys.path.insert(0, str(APP))
import vault  # noqa: E402

folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix='haul vault '))
file = folder / 'x.enc'
if len(sys.argv) > 1:  # a later start of Haul
    print(vault.Vault(folder).load(file))
    sys.exit()
v = vault.Vault(folder)
v.save(file, 'TOPSECRET ü')
again = subprocess.run([sys.executable, '-B', '-X', 'utf8', __file__, str(folder)], capture_output=True, text=True, encoding='utf-8')
assert again.stdout.strip() == 'TOPSECRET ü', again
assert b'TOPSECRET' not in file.read_bytes()
key = folder / 'key.bin'
if sys.platform == 'darwin':
    assert not key.exists(), 'The key must only be in the keychain'
elif sys.platform == 'win32':
    assert v.key() not in key.read_bytes(), 'The key must be locked to the Windows account'
moved = folder / 'y.enc'
moved.write_bytes(file.read_bytes())
try:
    v.load(moved)
    sys.exit('A sealed file was accepted under another name')
except vault.Locked:
    print('Sign-ins are sealed, and open again after a restart')

# a password for Haul, and one of its own for the history
old = folder / 'old.enc'
vault.private_write(old, vault.shut(v.key(), 'old.enc', b'from 1.6'))
assert v.load(old) == 'from 1.6'
v.set_password('', 'geheim')
assert v.load(file) == 'TOPSECRET ü'
w = vault.Vault(folder)
assert w.sealed
for f in (file, old):
    try:
        w.load(f)
        sys.exit('Opened without the password')
    except vault.Locked:
        pass


def wrong(do):
    try:
        do()
    except vault.WrongPassword:
        return True
    sys.exit('A wrong password was accepted')


wrong(lambda: w.unlock('x'))
w.unlock('geheim')
assert w.load(file) == 'TOPSECRET ü' and w.right('geheim') and not w.right('geheim ')
h = vault.Diary(w, folder)
h.add([{'url': 'https://a', 'title': 'A', 'at': 1}])
h.set_password('', 'eins')
h.close()
assert h.locked
h.add([{'url': 'https://b', 'title': 'B', 'at': 2}])  # still written down while it is locked
try:
    h.read()
    sys.exit('The history opened without its password')
except vault.Locked:
    pass
wrong(lambda: h.unlock('geheim'))
h.unlock('eins')
assert [x['title'] for x in h.read()] == ['B', 'A']
assert not any(b'https' in p.read_bytes() for p in folder.iterdir())
h.set_password('eins', '')
w.set_password('geheim', '')
assert len(h.read()) == 2 and not vault.Vault(folder).sealed
print('Passwords: nothing opens without them, wrong ones are refused, and they can be taken away again')
