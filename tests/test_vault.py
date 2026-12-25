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
