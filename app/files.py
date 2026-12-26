"""Names and marks of files, for the engine and its helpers."""
import os
import re
import sys
import time

IS_WIN = os.name == 'nt'
IS_MAC = sys.platform == 'darwin'
# These can't be seen and can turn a name around, so that "exe.mp4" is really a program.
HIDDEN = re.compile('[\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]')


def plain_name(text):
    """A name that every system takes, without a folder in it."""
    name = re.sub(r'[\x00-\x1f<>:"|?*]', '_', HIDDEN.sub('', re.split(r'[\\/]', str(text))[-1])).strip(' .') or 'File'
    root, ext = os.path.splitext(name)
    if re.fullmatch(r'(con|prn|aux|nul|com\d|lpt\d)', root, re.I):
        root = '_' + root
    ext = ext[:20]
    while len((root + ext).encode()) > 200:
        root = root[:-1]
    return root + ext


def unique(path):
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = f'{root} ({n}){ext}'
        n += 1
    return path


def mark_downloaded(path):
    """Same mark a browser sets, so Windows and macOS still check the file."""
    try:
        if IS_WIN:
            with open(path + ':Zone.Identifier', 'w') as f:
                f.write('[ZoneTransfer]\nZoneId=3\n')
        elif IS_MAC:
            import subprocess
            subprocess.run(['xattr', '-w', 'com.apple.quarantine', f'0081;{int(time.time()):x};Haul;', path],
                           capture_output=True, timeout=10)
    except Exception:
        pass
