"""Unpacks downloaded archives without letting them write anywhere else."""
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

IS_WIN = os.name == 'nt'
PLAIN = IS_WIN or bool(os.environ.get('HAUL_ANDROID'))  # no links and no permissions in the download folder
SINGLE = re.compile(r'\.(zip|tar|tgz|tbz2|txz|tar\.(gz|bz2|xz)|7z|rar)$', re.I)
PART = re.compile(r'\.(part\d+\.rar|(zip|7z|rar)\.\d{3})$', re.I)
MAX_FILES = 200_000


class Problem(Exception):
    """Something the person should read. The archive itself is always kept."""


def can(path):
    return bool(SINGLE.search(path)) and not PART.search(path)


def inside(name):
    """The name as a safe relative path, or a Problem."""
    clean = name.replace('\\', '/')
    parts = [p for p in clean.split('/') if p not in ('', '.')]
    if clean.startswith('/') or re.match(r'[A-Za-z]:', clean) or '..' in parts or '\0' in name:
        raise Problem('This archive tries to write outside its folder, so Haul did not unpack it.')
    if IS_WIN:
        parts = [re.sub(r'[<>:"|?*\x00-\x1f]', '_', p).rstrip(' .') or '_' for p in parts]
    return '/'.join(parts)


def check_room(total, count, target):
    if count > MAX_FILES:
        raise Problem('This archive holds too many files, so Haul did not unpack it.')
    if total > shutil.disk_usage(target).free - 500_000_000:
        raise Problem('There is not enough space on the disk to unpack this archive.')


def unpack_zip(path, target):
    with zipfile.ZipFile(path) as z:
        entries = [i for i in z.infolist() if not i.filename.startswith('__MACOSX/')]
        if any(i.flag_bits & 1 for i in entries):
            raise Problem('This archive has a password. Open it yourself to enter it.')
        check_room(sum(i.file_size for i in entries), len(entries), target)
        links = []
        for i in entries:
            name = inside(i.filename)
            if not name:
                continue
            out, mode = target / name, i.external_attr >> 16
            if i.is_dir():
                out.mkdir(parents=True, exist_ok=True)
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            if stat.S_ISLNK(mode):
                links.append((out, z.read(i).decode('utf-8', 'replace') if i.file_size < 4096 else '..'))
                continue
            left = i.file_size  # what the archive promised; it may not deliver more
            with z.open(i) as src, open(out, 'wb') as dst:
                while chunk := src.read(1 << 20):
                    left -= len(chunk)
                    if left < 0:
                        raise Problem('This archive is damaged, so Haul did not unpack it.')
                    dst.write(chunk)
            if not PLAIN and mode & 0o111:
                out.chmod(0o755)
        # Links come last, so nothing can be written through one.
        for out, goal in links:
            end = os.path.normpath(os.path.join(os.path.dirname(os.path.relpath(out, target)), goal))
            if goal.startswith(('/', '\\')) or os.path.isabs(goal) or end.startswith('..'):
                raise Problem('This archive tries to write outside its folder, so Haul did not unpack it.')
            if not PLAIN and not out.exists():
                out.symlink_to(goal)


def unpack_tar(path, target):
    with tarfile.open(path) as t:
        total = count = 0
        for m in t:
            total, count = total + m.size, count + 1
            check_room(total, count, target)
        try:
            t.extractall(target, filter='data')
        except tarfile.FilterError:
            raise Problem('This archive tries to write outside its folder, so Haul did not unpack it.') from None


def system_tool():
    """macOS and Windows bring a program that reads 7z and rar."""
    if sys.platform == 'darwin':
        return '/usr/bin/tar'
    if IS_WIN:
        tool = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'tar.exe')
        return tool if os.path.exists(tool) else None
    return shutil.which('bsdtar')


def unpack_other(path, target):
    tool = system_tool()
    if not tool:
        raise Problem('This computer has no program for this kind of archive.')
    options = {'stdin': subprocess.DEVNULL, 'capture_output': True, 'creationflags': 0x08000000 if IS_WIN else 0,
               'env': {**os.environ, 'LC_ALL': 'en_US.UTF-8'}}

    def fail(p):
        text = p.stderr.decode('utf-8', 'replace')
        print(text[-2000:], file=sys.stderr)
        if re.search(r'passphrase|encrypt|password', text, re.I):
            raise Problem('This archive has a password. Open it yourself to enter it.')
        raise Problem('This archive is damaged, or of a kind your computer cannot open.')
    names = subprocess.run([tool, '-tf', path], **options)
    if names.returncode:
        fail(names)
    listed = names.stdout.decode('utf-8', 'replace').splitlines()
    for n in listed:
        inside(n)
    sizes = subprocess.run([tool, '-tvf', path], **options).stdout.decode('utf-8', 'replace')
    check_room(sum(int(m[1]) for m in re.finditer(r'^\S+\s+\d+\s+\S+\s+\S+\s+(\d+)\s', sizes, re.M)), len(listed), target)
    p = subprocess.run([tool, '-xf', path, '-C', str(target), '--no-same-owner', '--no-same-permissions'], **options)
    if p.returncode:
        fail(p)


def check_result(target):
    """Whatever unpacked it: no link may lead out of the folder."""
    base = os.path.realpath(target)
    for root, dirs, files in os.walk(target):
        for n in dirs + files:
            full = os.path.join(root, n)
            if os.path.islink(full) and os.path.commonpath([base, os.path.realpath(full)]) != base:
                raise Problem('This archive tries to write outside its folder, so Haul did not unpack it.')


def unpack(path, work, unique):
    """Unpacks next to the archive and returns the new file or folder."""
    if PART.search(path):
        raise Problem('This archive comes in several parts. Download all parts, then open the first one yourself.')
    target = Path(work) / 'unpacked'
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    kind = SINGLE.search(path)[1].lower()
    done = False
    try:
        (unpack_zip if kind == 'zip' else unpack_other if kind in ('7z', 'rar') else unpack_tar)(path, target)
        check_result(target)
        done = True
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, NotImplementedError, UnicodeError, ValueError, RuntimeError) as e:
        print(repr(e), file=sys.stderr)
        raise Problem('This archive is damaged, or of a kind Haul cannot open.') from None
    except OSError as e:
        print(repr(e), file=sys.stderr)
        raise Problem('This archive could not be unpacked here.') from None
    finally:
        if not done:
            shutil.rmtree(target, ignore_errors=True)
    items = [p for p in target.iterdir() if p.name != '.DS_Store']
    if not items:
        raise Problem('This archive is empty.')
    folder = Path(path).parent
    if len(items) == 1:  # no folder around a single thing
        final = Path(unique(str(folder / items[0].name)))
        os.replace(items[0], final)
    else:
        final = Path(unique(str(folder / SINGLE.sub('', Path(path).name))))
        os.replace(target, final)
    return str(final)
