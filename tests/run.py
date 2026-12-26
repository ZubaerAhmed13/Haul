"""Tests a real, running Haul against a local test server.

Usage: python tests/run.py <python that runs Haul> <path to app.py> [--packaged]
Works on Windows, macOS and Linux. No website is contacted, except PyPI for the update test.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

PY, APP = sys.argv[1:3]
PACKAGED = '--packaged' in sys.argv
ROOT = Path(tempfile.mkdtemp(prefix='haul test '))
DATA, OUT, MEDIA = ROOT / 'data', ROOT / 'Ausgabe ü', ROOT / 'media'
for d in (DATA, MEDIA):
    d.mkdir()
B = 'http://127.0.0.1:8099'
(DATA / 'settings.json').write_text(json.dumps({'folder': str(OUT), 'auto_update': False, 'connections': 16}))
ENV = {**os.environ, 'HAUL_DATA': str(DATA), 'HAUL_NO_WINDOW': '1', 'HAUL_OWN_FFMPEG': '1', 'NO_PROXY': '127.0.0.1',
       'no_proxy': '127.0.0.1', 'PYTHONDONTWRITEBYTECODE': '1', 'HAUL_TEST_TUNNEL': str(ROOT / 'tunnel'),
       'HAUL_TEST_COUNTDOWN': '4', 'HAUL_TEST_POWER': str(ROOT / 'power')}
POWER = ROOT / 'power'
if os.name != 'nt':
    ENV['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'  # like an app started from the Dock: no other FFmpeg around
failed = []
open_url = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else info, flush=True)
    if not good:
        failed.append(name)


def boot():
    global proc, url, token
    proc = subprocess.Popen([PY, '-s', APP], env=ENV)
    for _ in range(240):
        time.sleep(0.25)
        try:
            info = json.loads((DATA / 'port.json').read_text())
            url, token = 'http://127.0.0.1:%d' % info['port'], info['token']
            if 'jobs' in api('state'):  # after a crash the old file may still be there for a moment
                return
        except (OSError, ValueError):
            pass
    log = DATA / 'haul.log'
    sys.exit('Haul did not start.\n' + (log.read_text() if log.exists() else ''))


def api(path, body=None):
    req = urllib.request.Request(url + '/api/' + path, None if body is None else json.dumps(body).encode(), {'X-Token': token})
    try:
        return json.load(open_url(req, timeout=130))
    except urllib.error.HTTPError as e:
        return {'http': e.code, **json.loads(e.read())}


def add(link, **opts):
    r = api('add', {'items': [{'url': link}], 'opts': opts})
    assert r.get('added') == 1, r
    return api('state')['jobs'][0]['id']


def get(jid):
    return next(j for j in api('state')['jobs'] if j['id'] == jid)


def wait(jid, states=('done', 'error'), limit=60):
    end = time.time() + limit
    while time.time() < end:
        j = get(jid)
        if j['status'] in states:
            break
        time.sleep(0.1)
    return j


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def intact(j):
    return j['status'] == 'done' and sha(j['path']) == BIG


boot()
ff = str(DATA / 'bin' / ('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'))
check('own ffmpeg works', subprocess.run([ff, '-version'], capture_output=True).returncode == 0)


def ffmpeg(*args):
    subprocess.run([ff, '-v', 'error', '-y', *args], cwd=MEDIA, check=True)


def streams(path):
    text = subprocess.run([ff, '-hide_banner', '-i', path], capture_output=True).stderr.decode('utf-8', 'replace')
    d = re.search(r'Duration: (\d+):(\d+):([\d.]+)', text)
    return text.count('Video:'), text.count('Audio:'), text.count('Subtitle:'), int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3])


(MEDIA / 'big.bin').write_bytes(os.urandom(60_000_000))
BIG = sha(MEDIA / 'big.bin')
ffmpeg('-f', 'lavfi', '-i', 'testsrc2=s=1280x720:r=30:d=12', '-f', 'lavfi', '-i', 'sine=440:d=12', '-c:v', 'libx264',
       '-preset', 'ultrafast', '-b:v', '6M', '-c:a', 'aac', '-shortest', 'clip.mp4')
ffmpeg('-i', 'clip.mp4', '-map', '0:v', '-map', '0:a', '-c', 'copy', '-f', 'dash', '-seg_duration', '4', 'dash.mpd')
ffmpeg('-f', 'lavfi', '-i', 'testsrc2=s=640x360', '-frames:v', '1', 'poster.jpg')
for n, color in enumerate(('red', 'green', 'blue')):
    ffmpeg('-f', 'lavfi', '-i', f'color={color}:s=320x240', '-frames:v', '1', f'pic{n}.jpg')
(MEDIA / 'album.html').write_text('<html><head><title>Album</title></head><body><p>Hello</p>' + ''.join(
    f'<img src="{B}/fast/pic{n}.jpg">' for n in range(3)) + '</body></html>')
# a page whose video is only named in the script of an embedded player, and only served to that player
hidden = (B + '/origin/clip.mp4?token=1').replace('/', '\\/')
(MEDIA / 'player.html').write_text('<html><body><script>var setup = {"file": "' + hidden + '"}</script></body></html>')
(MEDIA / 'embed.html').write_text('<html><title>Embedded</title><img src="/fast/pic0.jpg"><iframe src="/fast/player.html"></iframe></html>')
(MEDIA / 'en.srt').write_text('1\n00:00:01,000 --> 00:00:04,000\nHello\n')
(MEDIA / 'rich.html').write_text('<html><title>Rich clip</title><video poster="/fast/poster.jpg"><source src="/slow/clip.mp4" '
                                 'type="video/mp4"><track kind="subtitles" srclang="en" src="/fast/en.srt"></video>')
server = subprocess.Popen([sys.executable, str(Path(__file__).with_name('server.py')), str(MEDIA)])
time.sleep(1.5)
try:
    check('plain file', intact(wait(add(B + '/fast/big.bin'))))
    t = time.time()
    check('many connections', intact(wait(add(B + '/slow/big.bin'))))
    took = time.time() - t
    check('faster than one connection', took < 25, f'{took:.1f}s, one connection needs 40s')
    check('server drops connections', intact(wait(add(B + '/flaky/big.bin'))))
    check('server allows only four', intact(wait(add(B + '/max4/big.bin'))))
    check('server without ranges', intact(wait(add(B + '/norange/big.bin'))))
    j = wait(add(B + '/named/clip.mp4'))
    check('file name cannot leave the folder', j['status'] == 'done' and Path(j['path']).parent == OUT, j)

    i = add(B + '/slow/big.bin')
    while get(i)['done'] < 8_000_000:
        time.sleep(0.1)
    api('job', {'id': i, 'action': 'pause'})
    a = get(i)
    check('pause', a['status'] == 'paused' and 0 < a['done'] < 60_000_000, a)
    proc.kill()
    proc.wait()
    time.sleep(1.5)
    boot()
    check('list survives a crash', get(i)['status'] == 'paused')
    api('job', {'id': i, 'action': 'resume'})
    first = 0
    while not first:
        j = get(i)
        first = j['done'] if j['status'] == 'running' and j['speed'] else j['done'] if j['status'] == 'done' else 0
        time.sleep(0.02)
    check('continues from the same place', first >= a['done'], (a['done'], first))
    check('resumed file is intact', intact(wait(i)))
    check('partial files are gone', not (OUT / '.haul-partial').exists())

    api('settings', {'limit': 5_000_000})
    i = add(B + '/fast/big.bin')
    while not get(i)['done']:
        time.sleep(0.1)
    time.sleep(1)
    d, t = get(i)['done'], time.time()
    time.sleep(4)
    rate = (get(i)['done'] - d) / (time.time() - t)
    check('speed limit', 3.5e6 < rate < 6e6, f'{rate / 1e6:.2f} MB/s')
    api('settings', {'limit': 0})
    check('limit removed while running', intact(wait(i, limit=15)))

    p = api('probe', {'url': B + '/fast/rich.html'})
    check('finds a video in a page', p.get('kind') == 'video' and p.get('thumb'), p)
    j = wait(add(B + '/fast/rich.html', subs='en'))
    check('cover and subtitles', j['status'] == 'done' and streams(j['path'])[:3] == (2, 1, 1), (j.get('error'), j.get('path')))
    j = wait(add(B + '/fast/dash.mpd'))
    check('joins picture and sound', j['status'] == 'done' and streams(j['path'])[:2] == (1, 1), j.get('error'))
    j = wait(add(B + '/page/fast/clip.mp4', mode='audio', audio='mp3'))
    check('MP3', j['status'] == 'done' and j['path'].endswith('.mp3'), j.get('error'))
    j = wait(add(B + '/page/fast/clip.mp4', clip=[3, 7]))
    check('part of a video', j['status'] == 'done' and 3.6 < streams(j['path'])[3] < 4.5, j.get('error'))
    j = wait(add(B + '/fast/none.bin'))
    check('missing file is explained', (j.get('error') or {}).get('code') == 'gone', j.get('error'))
    check('refuses local files', api('add', {'items': [{'url': 'file:///etc/passwd'}]}).get('http') == 400)

    deno = subprocess.run([PY, '-s', '-c', 'import sys; sys.path.insert(0, sys.argv[1]); import app, os, shutil, subprocess;'
                           'd = shutil.which("deno", path=app.worker_env()["PATH"]); print(d);'
                           'sys.exit(subprocess.run([d, "--version"]).returncode if d else 1)', str(Path(APP).parent)],
                          env=ENV, capture_output=True, text=True)
    check('YouTube helper (deno) starts', deno.returncode == 0, deno.stdout + deno.stderr)

    # pictures
    p = api('probe', {'url': B + '/fast/album.html'})
    check('finds pictures when there is no video', p.get('kind') == 'gallery' and len(p.get('entries', [])) == 3 and p.get('thumb'), p)
    r = api('add', {'items': [{'url': B + '/fast/album.html', 'kind': 'gallery', 'title': 'Album'}], 'opts': {'picks': [1, 3]}})
    j = wait(api('state')['jobs'][0]['id'])
    check('downloads the chosen pictures', j['status'] == 'done' and len(list(Path(j['path']).glob('*.jpg'))) == 2, j)
    j = wait(add(B + '/fast/album.html'))
    check('album without looking first', j['status'] == 'done' and len(list(Path(j['path']).iterdir())) == 3, j)

    # videos hidden in pages
    p = api('probe', {'url': B + '/fast/embed.html'})
    found = p.get('entries') or [{}]
    check('finds a video inside an embedded player', len(found) == 1 and '/origin/clip.mp4?token=1' in found[0].get('url', ''), p)
    api('add', {'items': [{**found[0], 'kind': 'video'}], 'opts': {}})
    j = wait(api('state')['jobs'][0]['id'])
    check('downloads it as that player would', j['status'] == 'done' and Path(j['path']).name.startswith('Embedded'), j)
    j = wait(add(B + '/fast/embed.html'))
    check('the same without looking first', j['status'] == 'done', j.get('error'))

    # files that already exist are never touched
    video = wait(add(B + '/page/fast/clip.mp4'))
    api('add', {'items': [{'url': B + '/fast/clip.mp4', 'expect': 5000}], 'opts': {}})
    j = wait(api('state')['jobs'][0]['id'])
    check('another video than the one you chose is refused', j['status'] == 'error' and j['error']['code'] == 'wrong' and not j.get('path'), j)
    api('add', {'items': [{'url': B + '/fast/clip.mp4', 'expect': 12}], 'opts': {}})
    j = wait(api('state')['jobs'][0]['id'])
    check('and the right one is saved', j['status'] == 'done', j.get('error'))
    s = api('study', {'items': [{'url': B + '/fast/dash.mpd', 'kind': 'mpd', 'ref': B + '/'}, {'url': 'file:///etc/passwd', 'kind': 'file'}]})
    check('knows how long a stream is', len(s.get('items', [])) == 1 and 11.5 < s['items'][0]['length'] < 12.5 and s['items'][0]['res'] == 720, s)
    before = sha(video['path'])
    sound = wait(add(B + '/page/fast/clip.mp4', mode='audio', audio='mp3'))
    again = wait(add(B + '/page/fast/clip.mp4'))
    check('existing files stay untouched', sound['status'] == again['status'] == 'done' and Path(video['path']).exists()
          and sha(video['path']) == before and len({video['path'], sound['path'], again['path']}) == 3, (video, sound, again))

    # sign-in made in Haul's window
    j = wait(add(B + '/signin/clip.mp4'))
    check('refused without sign-in', j['status'] == 'error', j)
    (DATA / 'cookies.txt').write_text('# Netscape HTTP Cookie File\n#HttpOnly_127.0.0.1\tFALSE\t/\tFALSE\t0\tsessionid\tabc\n')
    api('job', {'id': j['id'], 'action': 'resume'})
    j = wait(j['id'])
    check('works after signing in', j['status'] == 'done' and api('state')['signed'], j.get('error'))
    check('sign-in is encrypted and the plain file gone', not (DATA / 'cookies.txt').exists() and b'sessionid' not in (DATA / 'cookies.enc').read_bytes())

    # a sign-in handed over by the browser extension, for one download only
    (DATA / 'cookies.enc').unlink()
    cookies = [{'domain': '127.0.0.1', 'path': '/', 'name': 'sessionid', 'value': 'abc', 'httpOnly': True}]
    j = wait(add(B + '/signin/clip.mp4'))
    check('sign-in is gone', j['status'] == 'error', j)
    api('cookies', {'id': j['id'], 'cookies': cookies})
    j = wait(j['id'])
    check('sign-in from the browser works', j['status'] == 'done' and 'cookies' not in j, j.get('error'))
    api('add', {'items': [{'url': B + '/signin/clip.mp4', 'cookies': cookies}], 'opts': {}})
    j = wait(api('state')['jobs'][0]['id'])
    check('and right from the start', j['status'] == 'done', j.get('error'))
    time.sleep(0.5)
    check('it is deleted afterwards', not list((DATA / 'signins').glob('*')))
    state = api('state')
    placed = DATA / 'Haul Browser Extension' / 'manifest.json'
    check('extension folder is ready', placed.exists() and json.loads(placed.read_text())['version'] == state['extension'], state['extension'])

    # unpacking
    with zipfile.ZipFile(MEDIA / 'photos.zip', 'w') as z:
        z.writestr('trip/one.txt', 'hello')
        z.writestr('trip/two.txt', 'world')
    with zipfile.ZipFile(MEDIA / 'hostile.zip', 'w') as z:
        z.writestr('../../escaped.txt', 'x')
    j = wait(add(B + '/fast/photos.zip'))
    check('unpacks an archive', j['status'] == 'done' and j['unpacked'] and (OUT / 'photos' / 'trip' / 'one.txt').exists() or (OUT / 'trip' / 'one.txt').exists(), (j, [str(f) for f in OUT.rglob('*.txt')]))
    check('and keeps it', (OUT / 'photos.zip').exists())
    j = wait(add(B + '/fast/hostile.zip'))
    check('a hostile archive is refused but kept', j['status'] == 'done' and not j['unpacked'] and j['note'] and (OUT / 'hostile.zip').exists() and not list(ROOT.rglob('escaped.txt')), j)
    api('settings', {'unpack': False})
    j = wait(add(B + '/fast/photos.zip'))
    check('unpacking can be switched off', j['status'] == 'done' and not j['unpacked'], j)
    api('settings', {'unpack': True, 'unpack_delete': True})
    api('job', {'id': j['id'], 'action': 'unpack'})
    time.sleep(0.6)
    k = wait(j['id'])
    check('unpacks later when asked', k['status'] == 'done' and k['unpacked'], k)
    j = wait(add(B + '/fast/photos.zip'))
    check('deletes the archive only if you want', j['unpacked'] and not list(OUT.glob('photos (3).zip')) and (OUT / 'photos.zip').exists(), [f.name for f in OUT.iterdir()])
    api('settings', {'unpack_delete': False})

    # when everything is done
    api('after', {'action': 'sleep'})
    time.sleep(3)
    check('does not sleep before anything was downloaded', not POWER.exists() and api('state')['finish_in'] is None)
    i = add(B + '/slow/big.bin')
    time.sleep(3)
    check('nor while something runs', not POWER.exists() and api('state')['finish_in'] is None)
    wait(i)
    time.sleep(1)
    check('counts down first', api('state')['finish_in'] is not None and not POWER.exists(), api('state')['after'])
    api('after', {'action': ''})
    time.sleep(5)
    check('can be cancelled', not POWER.exists())
    for what in ('sleep',) if sys.platform == 'darwin' else ('sleep', 'shutdown'):  # macOS would ask for permission
        api('after', {'action': what})
        wait(add(B + '/fast/clip.mp4'))
        time.sleep(6)
        check(f'then does it: {what}', POWER.exists() and POWER.read_text() == what and api('state')['after'] == '')
        POWER.unlink(missing_ok=True)

    # VPN only: a pretend VPN with its own address, 127.0.0.2
    clients = lambda: json.load(open_url(B + '/_clients/'))
    outside = lambda seen: [c for c in seen if c[0] != '127.0.0.2']
    tunnel = ROOT / 'tunnel'
    api('settings', {'vpn_only': True})
    clients()
    i = add(B + '/fast/big.bin')
    time.sleep(3)
    check('waits while the VPN is off', get(i)['status'] == 'queued' and not clients())
    check('does not even look at a link', 'VPN' in api('probe', {'url': B + '/fast/rich.html'}).get('error', '') and not clients())
    tunnel.write_text('127.0.0.2')
    check('starts when the VPN is on', intact(wait(i)))
    api('probe', {'url': B + '/fast/rich.html'})
    j = wait(add(B + '/fast/rich.html', subs='en'))
    check('video through the VPN', j['status'] == 'done', j.get('error'))
    j = wait(add(B + '/fast/dash.mpd'))
    check('stream through the VPN', j['status'] == 'done', j.get('error'))
    j = wait(add(B + '/page/fast/clip.mp4', clip=[3, 7]))
    check('clip through the VPN', j['status'] == 'done' and 3.6 < streams(j['path'])[3] < 4.5, j)
    j = wait(add(B + '/page/fast/clip.mp4', mode='audio', audio='mp3', clip=[3, 7]))
    check('sound clip through the VPN', j['status'] == 'done' and 3.6 < streams(j['path'])[3] < 4.5, j)
    j = wait(add(B + '/fast/album.html'))
    check('pictures through the VPN', j['status'] == 'done', j.get('error'))
    seen = clients()
    check('no connection outside the VPN', seen and not outside(seen), seen)
    i = add(B + '/slow/big.bin')
    end = time.time() + 30
    while get(i)['done'] < 5_000_000 and time.time() < end:
        time.sleep(0.05)
    tunnel.write_text('')
    end = time.time() + 6
    while get(i)['status'] == 'running' and time.time() < end:
        time.sleep(0.05)
    check('stops when the VPN drops', get(i)['status'] == 'queued', get(i))
    seen = clients()
    time.sleep(3)
    check('nothing leaves while the VPN is off', not outside(seen) and not clients() and get(i)['status'] == 'queued', seen)
    tunnel.write_text('127.0.0.2')
    check('carries on when the VPN is back', intact(wait(i)) and not outside(clients()))
    api('settings', {'vpn_only': False})
    tunnel.write_text('')

    if PACKAGED:
        api('update', {})
        while api('state')['engine']['busy']:
            time.sleep(0.5)
        e = api('state')['engine']
        check('engine update', re.search('newest|Updated', e['message']) and (DATA / 'engine' / 'yt_dlp').is_dir(), e)
        check('works after the update', intact(wait(add(B + '/fast/big.bin'))))
        j = wait(add(B + '/fast/album.html'))
        check('pictures after the update', j['status'] == 'done', j.get('error'))
    api('settings', {'forget': True})
    subprocess.run([PY, '-s', APP, '--quit'], env=ENV, timeout=60)
    try:
        proc.wait(15)
        check('quits when asked', True)
        check('the list on the disk is encrypted', not (DATA / 'jobs.json').exists() and not any(b'big.bin' in f.read_bytes() or b'clip.mp4' in f.read_bytes() for f in [*DATA.glob('*'), *(DATA / 'logs').glob('*')] if f.is_file()))
        gone = not list((DATA / 'thumbs').iterdir())
        boot()
        left = api('state')['jobs']
        check('private mode forgets finished downloads', gone and not [j for j in left if j['status'] == 'done'], left)
    except subprocess.TimeoutExpired:
        check('quits when asked', False)
finally:
    proc.kill()
    server.kill()
    if failed:
        print((DATA / 'haul.log').read_text(encoding='utf-8', errors='replace')[-3000:])
        for f in sorted((DATA / 'logs').glob('*.log'))[:4]:
            print('----', f.name, '\n', f.read_text(encoding='utf-8', errors='replace')[-1500:])
print(f'{len(failed)} failed' if failed else 'Everything passed')
sys.exit(bool(failed))
