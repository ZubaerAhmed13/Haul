"""Unpacking, with ordinary and with hostile archives."""
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parent.parent / 'app'))
import archive  # noqa: E402
import worker  # noqa: E402

ROOT = Path(tempfile.mkdtemp(prefix='haul arch '))
WIN = os.name == 'nt'
n = 0


def place(name):
    global n
    n += 1
    d = ROOT / str(n) / 'Downloads'
    d.mkdir(parents=True)
    return d / name


def make_zip(entries, name='box.zip', **options):
    p = place(name)
    with zipfile.ZipFile(p, 'w', zipfile.ZIP_DEFLATED) as z:
        for e, data in entries:
            z.writestr(e, data, **options)
    return p


def link(name, goal):
    i = zipfile.ZipInfo(name)
    i.create_system, i.external_attr = 3, (stat.S_IFLNK | 0o777) << 16
    return i, goal


def go(p):
    return Path(archive.unpack(str(p), str(p.parent.parent / 'work'), worker.unique))


def refused(p, word):
    before = sorted(x.name for x in p.parent.iterdir())
    try:
        out = go(p)
    except archive.Problem as e:
        assert word in str(e), (word, str(e))
        assert p.exists() and sorted(x.name for x in p.parent.iterdir()) == before, 'something was left behind'
        assert not list(ROOT.rglob('evil*')), 'escaped!'
        return
    raise SystemExit(f'{p.name} should have been refused, got {out}')


# ordinary
out = go(make_zip([('a.txt', 'A'), ('sub/ü b.txt', 'B'), ('__MACOSX/._a.txt', 'x')]))
assert out.name == 'box' and (out / 'sub/ü b.txt').read_text() == 'B' and not (out / '__MACOSX').exists()
out = go(make_zip([('Photos/1.jpg', '1'), ('Photos/2.jpg', '2')]))
assert out.name == 'Photos' and len(list(out.iterdir())) == 2, 'one folder inside needs no second folder around it'
p = make_zip([('song.mp3', 'm')])
(p.parent / 'song.mp3').write_text('mine')
assert go(p).name == 'song (2).mp3' and (p.parent / 'song.mp3').read_text() == 'mine', 'existing files stay'
tool = zipfile.ZipInfo('App.app/run')
tool.create_system, tool.external_attr = 3, 0o100755 << 16
out = go(make_zip([(tool, '#!'), link('App.app/current', 'run')]))
assert WIN or (os.access(out / 'run', os.X_OK) and os.readlink(out / 'current') == 'run'), 'Mac apps must stay usable'
for ending in ('tar', 'tar.gz', 'tgz', 'tar.bz2', 'tar.xz'):
    p = place('data.' + ending)
    with tarfile.open(p, 'w:' + {'tgz': 'gz', 'tar': ''}.get(ending, ending[4:])) as t:
        for name in ('x/1', 'y/2'):
            i = tarfile.TarInfo(name)
            i.size = 2
            t.addfile(i, io.BytesIO(b'ok'))
    out = go(p)
    assert out.name == 'data' and (out / 'y/2').read_bytes() == b'ok', ending
if archive.system_tool():
    src = ROOT / 'src'
    (src / 'Kisten').mkdir(parents=True)
    (src / 'Kisten' / 'eins.txt').write_text('1')
    p = place('sieben.7z')
    subprocess.run([archive.system_tool(), '--format', '7zip', '-cf', str(p), '-C', str(src), 'Kisten'], check=True)
    assert (go(p) / 'eins.txt').read_text() == '1'
    p = place('kaputt.7z')
    p.write_bytes(b'7z\xbc\xaf\x27\x1c' + os.urandom(500))
    refused(p, 'damaged')
    print('7z works')
else:
    print('no program for 7z here')

# hostile
for name in ('../evil.txt', '/tmp/evil.txt', 'a/../../evil.txt', '..\\evil.txt', 'C:/evil.txt', 'C:\\evil.txt'):
    refused(make_zip([('ok.txt', 'x'), (name, 'bad')]), 'outside')
refused(make_zip([link('door', '../../..'), ('ok.txt', 'x')]), 'outside')
refused(make_zip([link('door', '/etc')]), 'outside')
refused(make_zip([link('door', '../..'), ('door/evil.txt', 'bad')]), 'a')
p = place('t.tar')
with tarfile.open(p, 'w') as t:
    i = tarfile.TarInfo('../../evil.txt')
    i.size = 3
    t.addfile(i, io.BytesIO(b'bad'))
refused(p, 'outside')
p = place('l.tar')
with tarfile.open(p, 'w') as t:
    i = tarfile.TarInfo('door')
    i.type, i.linkname = tarfile.SYMTYPE, '/etc'
    t.addfile(i)
refused(p, 'outside')
# a bomb: claims more than the disk holds
p = make_zip([('big', b'0' * 1000)])
raw = bytearray(p.read_bytes())
for sig, at in ((b'PK\x01\x02', 24), (b'PK\x03\x04', 22)):
    raw[raw.find(sig) + at:raw.find(sig) + at + 4] = (0xFFFFFFF0).to_bytes(4, 'little')
p.write_bytes(raw)
real, archive.shutil.disk_usage = shutil.disk_usage, lambda _: type('U', (), {'free': 2_000_000_000})
refused(p, 'space')
archive.shutil.disk_usage = real
# a bomb: delivers more than it claims
p = make_zip([('big', b'0' * 5_000_000)])
raw = bytearray(p.read_bytes())
for sig, at in ((b'PK\x01\x02', 24), (b'PK\x03\x04', 22)):
    raw[raw.find(sig) + at:raw.find(sig) + at + 4] = (10).to_bytes(4, 'little')
p.write_bytes(raw)
try:
    out = go(p)
    assert out.stat().st_size <= 10, 'grew beyond what it claimed'
except archive.Problem:
    pass
archive.MAX_FILES, keep = 5, archive.MAX_FILES
refused(make_zip([(f'{k}.txt', '') for k in range(9)]), 'too many')
archive.MAX_FILES = keep
# odd
p = place('broken.zip')
p.write_bytes(b'PK\x03\x04 not really')
refused(p, 'damaged')
refused(make_zip([]), 'empty')
p = make_zip([('secret.txt', 'x')])
raw = bytearray(p.read_bytes())
raw[raw.find(b'PK\x01\x02') + 8] |= 1
raw[raw.find(b'PK\x03\x04') + 6] |= 1
p.write_bytes(raw)
refused(p, 'password')
for name, yes in {'a.zip': 1, 'A.ZIP': 1, 'a.tar.gz': 1, 'a.7z': 1, 'a.part1.rar': 0, 'a.7z.001': 0, 'a.docx': 0, 'a.gz': 0, 'a.dmg': 0, 'zip': 0}.items():
    assert archive.can(name) == bool(yes), name
print('Unpacking: ordinary archives open, hostile ones are refused, the archive always stays')
