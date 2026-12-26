"""Uses the real app on a pretend phone (Android emulator) the way a person would.

Usage: python3 tests/android_phone.py <debug apk> <folder for pictures> [<newer debug apk>]     needs adb, ffmpeg, Pillow, websocket-client"""
import base64
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import websocket
from PIL import Image

APK, SHOTS = sys.argv[1], Path(sys.argv[2])
SHOTS.mkdir(exist_ok=True)
PKG, WINDOW = 'app.hl.browser', 'app.hl.browser/io.github.zubaerahmed13.haul.MainActivity'
SDK = 0
M = Path(tempfile.mkdtemp())
bad = []


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else str(info)[:1500], flush=True)
    bad.extend([] if good else [name])


def adb(*a, raw=False, ok=True):
    r = subprocess.run(['adb', *a], capture_output=True, timeout=300)
    if ok and r.returncode:
        print('adb', a, r.stderr.decode()[-500:], flush=True)
    return r.stdout if raw else r.stdout.decode('utf-8', 'replace')


def sh(cmd, **k):
    return adb('shell', cmd, **k)


def shot(name):
    try:
        im = Image.open(io.BytesIO(adb('exec-out', 'screencap', '-p', raw=True))).convert('RGB')
        im.thumbnail((420, 900))
        im.save(SHOTS / f'{name}.jpg', quality=62)
        print(f'PICTURE {name} ' + base64.b64encode((SHOTS / f'{name}.jpg').read_bytes()).decode(), flush=True)
    except Exception as e:
        print('no picture', name, e)


# ------------------------------------------------------- a small internet
subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=640x360:d=6', '-f', 'lavfi', '-i', 'sine=440:d=6', '-shortest', '-c:v', 'libx264',
                '-c:a', 'aac', '-movflags', '+faststart', 'clip.mp4'], cwd=M, check=True)
subprocess.run(['ffmpeg', '-v', 'error', '-i', 'clip.mp4', '-c', 'copy', '-hls_time', '2', 'live.m3u8'], cwd=M, check=True)
subprocess.run(['ffmpeg', '-v', 'error', '-i', 'clip.mp4', '-vn', '-c', 'copy', 'song.m4a'], cwd=M, check=True)
(M / 'big.bin').write_bytes(os.urandom(40_000_000))
(M / 'huge.bin').write_bytes(os.urandom(90_000_000))
with zipfile.ZipFile(M / 'photos.zip', 'w') as z:
    z.writestr('Holiday/one.txt', 'hello')
    z.writestr('Holiday/two.txt', 'world')
seen = []


class Web(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.split('?')[0].strip('/')
        seen.append((path, dict(self.headers)))
        pages = {'page': '<title>Test page</title><h1>A page with a video</h1><audio src="/song.m4a" controls preload="auto"></audio><br><a href="/file" style="font-size:40px">GET THE FILE</a>'
                         '<script>document.cookie="member=yes";fetch("/live.m3u8");var i=new Image;i.src="http://ads.doubleclick.net:8099/ad.png";document.title="Calls: "+typeof RTCPeerConnection</script>'}
        pages['film'] = ('<title>(3) My film</title><body style="margin:0"><video id=v src="/clip.mp4?film" muted autoplay loop playsinline style="width:100%"></video>'
                         '<video src="/clip.mp4?small" muted style="width:90px"></video><p>text</p>')
        pages['made'] = '<title>Made</title><a id=m download="note.txt" style="font-size:40px">SAVE THE NOTE</a><script>m.href = URL.createObjectURL(new Blob(["made by the page"], {type: "text/plain"}))</script>'
        pages['deutsch'] = ('<html lang=de translate=no><meta charset=utf-8><meta name=google content=notranslate><title>Das Wetter</title><body class=notranslate style="font-size:32px">'
                            '<p>Das Wetter ist heute <b>sehr gut</b>, und die Kinder spielen im Garten.</p><p>Ich trinke jeden Morgen eine Tasse Kaffee und lese die Zeitung.</p>'
                            '<canvas id=pic width=900 height=160></canvas><div id=more></div><script>const c = pic.getContext("2d"); c.fillStyle = "#fff"; c.fillRect(0, 0, 900, 160); c.fillStyle = "#111"; c.font = "72px sans-serif"; c.fillText("Das Haus ist sehr alt", 30, 105)</script>')
        if path == 'p/HaulTest1x9':  # looks like an Instagram post
            film = [{'type': 101, 'width': w, 'height': h, 'url': f'{B}/clip.mp4?{h}'} for w, h in ((720, 1280), (360, 640))]
            post = {'pk': '1', 'caption': {'text': 'A day at sea'}, 'user': {'username': 'someone'}, 'video_versions': film, 'has_audio': True, 'video_duration': 6.0}
            pages[path] = '<title>Post</title><script type="application/json">' + json.dumps({'a': [{'xig_polaris_media': {'code': 'HaulTest1x9', 'if_not_gated_logged_out': post}}]}) + '</script>'
        if path in pages:
            return self.give(pages[path].encode(), 'text/html')
        if path == 'file':
            return self.give((M / 'big.bin').read_bytes(), 'application/octet-stream', name='report.pdf')
        f = M / path
        if not path or not f.is_file():
            return self.give(b'', 'text/plain', 404)
        self.give(f.read_bytes(), {'.mp4': 'video/mp4', '.m3u8': 'application/vnd.apple.mpegurl', '.ts': 'video/mp2t', '.zip': 'application/zip'}.get(f.suffix, 'application/octet-stream'))

    def give(self, data, kind, code=200, name=None):
        r = re.match(r'bytes=(\d+)-(\d*)', self.headers.get('Range') or '')
        a, b = 0, len(data) - 1
        if r and data:
            a, b, code = int(r[1]), min(int(r[2] or b), b), 206
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(b - a + 1))
        self.send_header('Accept-Ranges', 'bytes')
        if name:
            self.send_header('Content-Disposition', f'attachment; filename="{name}"')
        if code == 206:
            self.send_header('Content-Range', f'bytes {a}-{b}/{len(data)}')
        self.end_headers()
        slow = 'slow' in self.path
        try:
            for i in range(a, b + 1, 65536):
                self.wfile.write(data[i:min(i + 65536, b + 1)])
                if slow:
                    time.sleep(0.12)
        except OSError:
            self.close_connection = True


ThreadingHTTPServer.daemon_threads = True
ThreadingHTTPServer.handle_error = lambda *a: None
threading.Thread(target=ThreadingHTTPServer(('0.0.0.0', 8099), Web).serve_forever, daemon=True).start()
B = 'http://10.0.2.2:8099'

# ------------------------------------------------------------- the engine
door = {}


def connect(limit=120):
    end = time.time() + limit
    while time.time() < end:
        try:
            info = json.loads(sh(f'run-as {PKG} cat no_backup/haul/port.json', ok=False))
            adb('forward', 'tcp:7000', f"tcp:{info['port']}")
            door.update(info)
            if 'jobs' in api('state'):
                return True
        except (ValueError, KeyError, OSError):
            pass
        time.sleep(1)
    print(sh(f'run-as {PKG} sh -c "cat no_backup/haul/start.log no_backup/haul/haul.log; ls -la no_backup no_backup/haul"'))
    print(sh('logcat -d -s Haul:* AndroidRuntime:E DEBUG:* linker:* | tail -80'))
    return False


def api(path, body=None):
    req = urllib.request.Request('http://127.0.0.1:7000/api/' + path, None if body is None else json.dumps(body).encode(),
                                 {'X-Token': door['token'], 'Host': f"127.0.0.1:{door['port']}"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=130))
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b'{}')


def add(url, **opts):
    r = api('add', {'items': [{'url': url}], 'opts': opts})
    assert r.get('added') == 1, r
    return api('state')['jobs'][0]['id']


def job(i):
    return next(j for j in api('state')['jobs'] if j['id'] == i)


def wait(i, limit=120):
    end = time.time() + limit
    while time.time() < end:
        j = job(i)
        if j['status'] in ('done', 'error'):
            break
        time.sleep(0.5)
    if j['status'] == 'error':
        print(api('job', {'id': i, 'action': 'log'}).get('log', '')[-2500:])
    return j


def same(j, name):
    if j['status'] != 'done':
        return False
    out = sh(f"sha256sum '{j['path']}'").split()
    return bool(out) and out[0] == hashlib.sha256((M / name).read_bytes()).hexdigest()


# ------------------------------------------------------------- the window
def window(code, which='127.0.0.1'):
    """Runs JavaScript in a page of the app."""
    pid = sh(f'pidof {PKG}').split()[0]
    adb('forward', 'tcp:9222', f'localabstract:webview_devtools_remote_{pid}')
    for _ in range(20):
        try:
            pages = json.load(urllib.request.urlopen('http://127.0.0.1:9222/json', timeout=10))
            page = next(p for p in pages if which in p['url'])
            break
        except (OSError, StopIteration, ValueError):
            time.sleep(1)
    else:
        return 'no such page open'
    ws = websocket.create_connection(page['webSocketDebuggerUrl'], timeout=30, suppress_origin=True)
    ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {'expression': code, 'awaitPromise': True, 'returnByValue': True, 'userGesture': True}}))
    while True:
        m = json.loads(ws.recv())
        if m.get('id') == 1:
            ws.close()
            r = m['result']
            return r['result'].get('value') if 'exceptionDetails' not in r else 'ERROR ' + json.dumps(r['exceptionDetails'])[:400]


def screen():
    sh('uiautomator dump /sdcard/ui.xml', ok=False)
    try:
        return list(ET.fromstring(sh('cat /sdcard/ui.xml')).iter('node'))
    except ET.ParseError:
        return []


def tap(text, limit=20):
    end = time.time() + limit
    while time.time() < end:
        for n in screen():
            if re.search(text, (n.get('text') or '') + '|' + (n.get('content-desc') or ''), re.I):
                x1, y1, x2, y2 = map(int, re.findall(r'\d+', n.get('bounds')))
                sh(f'input tap {(x1 + x2) // 2} {(y1 + y2) // 2}')
                return True
        time.sleep(1)
    print('not on the screen:', text, [(n.get('text'), n.get('content-desc')) for n in screen() if n.get('text') or n.get('content-desc')][:30])
    return False


SDK = int(sh('getprop ro.build.version.sdk'))
print('Android API', SDK, sh('getprop ro.product.cpu.abi').strip(), sh('dumpsys package com.google.android.webview | grep versionName | head -1').strip())
sh('settings put global window_animation_scale 0; settings put global transition_animation_scale 0; settings put global animator_duration_scale 0')
adb('uninstall', PKG, ok=False)
print(adb('install', '-r', APK))
if SDK >= 33:
    sh(f'pm grant {PKG} android.permission.POST_NOTIFICATIONS')
if SDK <= 29:
    sh(f'pm grant {PKG} android.permission.WRITE_EXTERNAL_STORAGE')
sh('logcat -c')
t0 = time.time()
sh(f'am start -W -n {WINDOW}')
started = connect()
check('the app starts and its engine runs', started)
if not started:
    shot('0-start')
    sys.exit(1)
print(f'first start took {time.time() - t0:.0f} s')
try:
    time.sleep(4)
    shot('1-empty')
    s = api('state')
    print('engine', s['engine'], 'folder', s['settings']['folder'], 'free', s['free'])
    check('Android layout', window('document.documentElement.className') == 'phone' and s['os'] == 'android')
    check('FFmpeg is there', s['ffmpeg'])

    print('-- downloading')
    j = wait(add(B + '/big.bin'))
    check('a file with many connections', same(j, 'big.bin'), j)
    check('it is in Download/Haul', j.get('path') == '/storage/emulated/0/Download/Haul/big.bin', j)
    j = wait(add(B + '/clip.mp4'))
    check('a video file', j['status'] == 'done' and same(j, 'clip.mp4'), j)
    j = wait(add(B + '/live.m3u8'))
    check('a stream, joined by FFmpeg', j['status'] == 'done' and j['path'].endswith('.mp4'), j)
    if j['status'] == 'done':
        adb('pull', j['path'], str(M / 'out.mp4'))
        probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type:format=duration', '-of', 'csv=p=0', 'out.mp4'], cwd=M, capture_output=True, text=True).stdout
        check('it plays', 'video' in probe and 'audio' in probe and 5 < float(probe.split()[-1]) < 7, probe)
    j = wait(add(B + '/live.m3u8', mode='audio', audio='mp3'))
    check('as MP3', j['status'] == 'done' and j['path'].endswith('.mp3'), j)
    j = wait(add(B + '/photos.zip'))
    check('an archive is unpacked', j['status'] == 'done' and j.get('unpacked') and sh("cat '/sdcard/Download/Haul/Holiday/two.txt'") == 'world', j)
    i = add(B + '/huge.bin?slow')
    time.sleep(6)
    window("document.querySelector('#list .go2').click()")
    time.sleep(2)
    a = job(i)
    check('pause with the round button', a['status'] == 'paused' and a['done'] > 0, a)
    shot('2-list')
    window("document.querySelector('#list .go2').click()")
    time.sleep(4)

    print('-- in the background')
    sh('input keyevent HOME')
    time.sleep(8)
    x = job(i)
    time.sleep(5)
    y = job(i)
    check('carries on behind other apps', y['status'] == 'running' and y['done'] > x['done'] > a['done'], (a['done'], x['done'], y['done']))
    note = sh('dumpsys notification --noredact')
    check('shows the progress', f'pkg={PKG}' in note and 'huge.bin' in note, note[-600:])
    services = sh(f'dumpsys activity services {PKG}')
    check('as a protected service', 'isForeground=true' in services, services[-800:])
    sh('cmd statusbar expand-notifications')
    time.sleep(2)
    shot('3-notification')
    sh('cmd statusbar collapse')
    j = wait(i, 200)
    check('and finishes there, undamaged', same(j, 'huge.bin'), j)
    time.sleep(9)
    note = sh('dumpsys notification --noredact')
    check('tells you when it is done', 'Download finished' in note)
    check('and stops using the battery', 'isForeground=true' not in sh(f'dumpsys activity services {PKG}') and 'haul:downloads' not in sh('dumpsys power | grep -i "wake_lock.*haul"', ok=False))

    print('-- from other apps')
    sh(f"am start -W -a android.intent.action.SEND -t text/plain --es android.intent.extra.TEXT 'Look {B}/clip.mp4?shared' -n {WINDOW}")
    time.sleep(6)
    shot('4-shared')
    check('a shared link is looked up', 'shared' in (window("document.getElementById('links').value") or '') and window("!!document.querySelector('#panel .foot .main')"), window("document.getElementById('panel').innerText"))
    window("document.querySelector('#panel .foot .main').click()")
    time.sleep(1)
    j = wait(api('state')['jobs'][0]['id'])
    check('and downloaded with one tap', j['status'] == 'done' and 'shared' in j['url'], j)
    n = len(api('state')['jobs'])
    sh(f"am start -W -a android.intent.action.VIEW -d '{B}/big.bin?sneaky' -n {WINDOW}")
    time.sleep(3)
    check('a link from another app waits for your tap', len(api('state')['jobs']) == n and 'sneaky' in window("document.getElementById('links').value"))
    sh('input keyevent BACK')
    time.sleep(1)
    check('back closes the sheet', window("document.querySelector('dialog[open]') === null") is True)

    print('-- an Instagram post that the engine does not get')
    sh(f'am broadcast -n {PKG}/io.github.zubaerahmed13.haul.TestSwitch --es instagram {B}')
    window("document.getElementById('links').value = 'https://www.instagram.com/reel/HaulTest1x9/'; look()")
    words = ''
    for _ in range(60):
        words = str(window("document.getElementById('panel').innerText"))
        if 'More options' in words or 'Sign in' in words:
            break
        time.sleep(1)
    check('Haul opens the post in its own browser and offers its versions', 'someone' in words and '720p' in words and '360p' in words and 'All 2 versions' in words, words)
    check('and leaves nothing open', 'no such page' not in str(window('1')) and not any('HaulTest1x9' in p['url'] for p in json.load(urllib.request.urlopen('http://127.0.0.1:9222/json', timeout=10))))
    shot('4b-instagram')
    window("document.getElementById('links').value = ''; document.getElementById('panel').hidden = true")

    print('-- the browser')
    seen.clear()
    window("document.getElementById('b-browse').click()")
    time.sleep(4)
    shot('5-browser')
    check('address field', tap('Search or enter an address'))
    sh(f"input text '{B}/page'")
    sh('input keyevent ENTER')
    time.sleep(8)
    shot('6-page')
    head = next((h for p, h in seen if p == 'page'), {})
    print('what the website sees:', head)
    check('websites are not told who you are or that this is Haul', head and not re.search('haul|zubaer', json.dumps(head), re.I) and '; wv' not in head.get('User-Agent', ''), head)
    title = window('document.title', '/page')
    check('no video calls that could tell your real address', title == 'Calls: undefined', title)
    for n in range(3):  # the button must not depend on luck
        seen.clear()
        window('location.reload()', '/page')
        time.sleep(5)
        check(f'the button is there after loading again ({n + 1})', any((x.get('text') or '') == 'Download' for x in screen()), [x.get('text') for x in screen()])
    check('takes the stream at once', tap(r'^Download[|]'))
    time.sleep(4)
    shot('8-chosen')
    for _ in range(20):
        if window("!!document.querySelector('#panel .foot .main')", 'sheet') is True:
            break
        time.sleep(1)
    text = str(window("document.getElementById('panel').innerText", 'sheet'))
    check('the choices open on top of the page', 'Sound only' in text and 'More options' in text and 'BrowserActivity' in sh('dumpsys activity activities | grep -i topResumed'), text)
    shot('8a-choices')
    window("document.querySelector('#panel .foot .main').click()", 'sheet')
    time.sleep(2)
    check('and you stay in the browser', 'BrowserActivity' in sh('dumpsys activity activities | grep -i topResumed') and 'no such page' in str(window('1', 'sheet')))
    j = wait(api('state')['jobs'][0]['id'])
    check('the found stream downloads', j['status'] == 'done' and j['url'].endswith('live.m3u8'), j)
    last = [h for p, h in seen if p == 'live.m3u8'][-1]
    check('with the page as its origin and your sign-in', last.get('Referer', '').endswith('/page') and 'member=yes' in last.get('Cookie', ''), last)
    check('the menu', tap('[|]More$'))
    time.sleep(1)
    shot('8b-menu')
    check('leaving the browser', tap('^Downloads[|]'))
    time.sleep(2)
    window("document.getElementById('b-browse').click()")
    time.sleep(5)
    check('the browser remembers its tabs', window('location.pathname', '/page') == '/page')
    check('a file link in a page', tap('GET THE FILE'))
    time.sleep(6)
    window("document.querySelector('#panel .foot .main').click()", 'sheet')
    time.sleep(1)
    j = wait(api('state')['jobs'][0]['id'])
    check('is caught and downloaded', j['status'] == 'done' and 'report' in j['title'] and same(j, 'big.bin'), j)

    def visit(path):
        # A long press on the address would open a menu, so go through the start page.
        ok = tap('[|]Home$')
        time.sleep(2)
        ok = ok and tap('Search or enter an address')
        sh(f"input text '{B}/{path}'")
        sh('input keyevent ENTER')
        time.sleep(7)
        return ok

    print('-- the one video you watch')
    check('a page with two videos', visit('film'))
    check('the button', tap('^Download[|]'))
    words = ''
    for _ in range(30):
        words = str(window("document.getElementById('panel').innerText", 'sheet'))
        if '0:0' in words and 'Looking' not in words:
            break
        time.sleep(1)
    time.sleep(2)
    shot('8g-film')
    check('its name and length', 'My film' in words and '0:06' in words, words)
    check('and its picture', (window("document.querySelector('.found img')?.naturalWidth || 0", 'sheet') or 0) > 100)
    window("document.querySelector('#panel .foot .main').click()", 'sheet')
    time.sleep(2)
    j = wait(api('state')['jobs'][0]['id'])
    check('exactly that one is saved', j['status'] == 'done' and '?film' in j['url'] and same(j, 'clip.mp4'), j)
    check('a file that the page makes itself', visit('made') and tap('SAVE THE NOTE') and tap('^Save[|]'))
    time.sleep(4)
    check('is saved too', sh("cat '/sdcard/Download/Haul/note.txt'") == 'made by the page', sh('ls -la /sdcard/Download/Haul'))

    print('-- translating')
    check('a page in another language', visit('deutsch'))
    shot('8h-offer')
    check('offers the translation', tap('^Translate[|]'))
    text = ''
    for _ in range(100):
        time.sleep(3)
        text = str(window('document.body.innerText', '/deutsch'))
        if 'weather' in text.lower() and 'coffee' in text.lower():
            break
    shot('8i-translated')
    check('translates it on the phone, though the page forbids it', 'weather' in text.lower() and 'coffee' in text.lower(), (text, [x.get('text') for x in screen()]))
    window("document.querySelector('#more').innerHTML = '<p>Die Katze sitzt auf dem Tisch.</p>'", '/deutsch')
    time.sleep(8)
    text = str(window("document.querySelector('#more').innerText", '/deutsch'))
    check('and what comes later', 'cat' in text.lower(), text)
    check('and the text in pictures', tap('^Options[|]') and tap('^Translate the text in pictures'))
    for _ in range(50):
        time.sleep(3)
        text = str(window('document.documentElement.lastElementChild.innerText', '/deutsch'))
        if 'house' in text.lower():
            break
    shot('8j-picture')
    check('really', 'house' in text.lower(), (text, [x.get('text') for x in screen()]))
    check('and gives the original back', tap('Close the translation'))
    time.sleep(2)
    check('the original is back', 'Wetter' in str(window('document.body.innerText', '/deutsch')))
    check('back to the first page', visit('page'))

    def private(path):
        ok = tap('[|]More$') and tap('^New private tab')
        time.sleep(2)
        ok = ok and tap('Search or enter an address')
        sh(f"input text '{B}/{path}'")
        sh('input keyevent ENTER')
        time.sleep(6)
        return ok

    seen.clear()
    check('a private tab', private('page'))
    head = next((h for p, h in seen if p == 'page'), {})
    check('the site does not know you there', head and 'member' not in head.get('Cookie', ''), head)
    kept = sh(f'run-as {PKG} cat shared_prefs/{sh(f"run-as {PKG} ls shared_prefs").split()[0]}')
    lists = sh(f'run-as {PKG} cat shared_prefs/haul.xml') + sh(f'run-as {PKG} sh -c "cat no_backup/haul/*.enc | strings"', ok=False)
    check('no address of a page lies open on the phone', '/page' not in lists and '/film' not in lists and '10.0.2.2' not in lists, lists[-1500:])
    shot('8b-private')
    check('find in the page', tap('[|]More$') and tap('^Find in this page') and tap('Close the search'))
    check('the cards of the private tabs', tap('[|]Tabs$'))
    time.sleep(1)
    shot('8c-private-tabs')
    names = lambda: [x.get('content-desc') or '' for x in screen()]
    hidden = names()
    check('the cards of the other tabs', tap('Your tabs'))
    time.sleep(1)
    shot('8d-tabs')
    shown = names()
    check('private tabs stand on their own', any(x.endswith(', private tab') for x in hidden) and not any(x.endswith(', tab') for x in hidden) and any(x.endswith(', tab') for x in shown) and not any(x.endswith(', private tab') for x in shown), (hidden, shown))
    sh('input keyevent BACK')
    time.sleep(1)
    check('the address bar moves to the bottom', tap('[|]More$') and tap('^Address bar at the bottom'))
    time.sleep(1)
    more = [int(re.findall(r'\d+', x.get('bounds'))[1]) for x in screen() if x.get('content-desc') == 'More']
    tall = int(re.findall(r'x(\d+)', sh('wm size'))[-1])
    shot('8e-bottom')
    check('really', more and more[0] > tall * 0.7, (more, tall))
    check('and back up', tap('[|]More$') and tap('^Address bar at the bottom'))
    time.sleep(1)
    check('the start page', tap('[|]Home$'))
    time.sleep(3)
    shot('8f-home')
    check('leaving it', tap('[|]More$') and tap('^Downloads[|]'))
    time.sleep(2)
    window("document.getElementById('b-browse').click()")
    time.sleep(4)
    check('the private tab is gone', tap('[|]Tabs$') and tap('Private tabs'))
    time.sleep(1)
    check('really gone', not any(x.endswith(', private tab') for x in names()), names())
    sh('input keyevent BACK')
    time.sleep(1)
    check('back to the list', tap('[|]More$') and tap('^Downloads[|]'))
    time.sleep(2)

    print('-- privacy')
    check('no VPN is seen as no VPN', api('state')['vpn'] is False)
    window("document.getElementById('strict').onclick()")
    time.sleep(3)
    k = add(B + '/clip.mp4?novpn')
    time.sleep(5)
    asked = [p for p, h in seen]
    check('strictest settings download nothing without a VPN', job(k)['status'] == 'queued', job(k))
    seen.clear()
    sh(f'am start -n {WINDOW}')
    window("document.getElementById('t-browse').onclick()")
    time.sleep(2)
    check('and the browser stays shut', not seen and 'BrowserActivity' not in sh('dumpsys activity activities | grep -i topResumed'), seen)
    seen.clear()
    sh(f'cmd appops set {PKG} ACTIVATE_VPN allow')
    sh(f'am broadcast -n {PKG}/io.github.zubaerahmed13.haul.TestSwitch --es vpn on')
    time.sleep(8)
    s = api('state')
    check('a VPN is noticed', s['vpn'] is True and s['protected'], (s['vpn'], sh('ip addr show tun0', ok=False), sh(f'run-as {PKG} cat no_backup/haul/tunnel')))
    check('and downloads start by themselves', job(k)['status'] in ('running', 'error', 'waiting'), job(k))
    shot('9-vpn')
    window("document.getElementById('b-browse').click()")
    time.sleep(8)
    check('nothing goes around the VPN, not even from the browser', not seen, seen)
    l = add(B + '/huge.bin?slowvpn')
    time.sleep(3)
    sh(f'am broadcast -n {PKG}/io.github.zubaerahmed13.haul.TestSwitch --es vpn off')
    time.sleep(8)
    check('when the VPN drops everything stops', api('state')['vpn'] is False and not seen and job(l)['status'] in ('queued', 'waiting', 'error'), (seen, job(l)))
    for x in (k, l):
        api('job', {'id': x, 'action': 'pause'})
    for n in range(7):  # the moment of the drop is what matters, so more than once
        sh(f'am broadcast -n {PKG}/io.github.zubaerahmed13.haul.TestSwitch --es vpn on')
        time.sleep(4 + 0.7 * n)
        if n in (2, 4):  # also with a private tab in front
            check('private tab with the VPN on', private('page?secret'))
        tries = [x for x in sh('cat /proc/net/tcp /proc/net/tcp6').splitlines() if re.search(r':1FA3 0[12] ', x)]  # open, or trying to
        sh(f'am broadcast -n {PKG}/io.github.zubaerahmed13.haul.TestSwitch --es vpn off')
        time.sleep(4)
        check(f'also the {n + 2}. time, while the browser is trying', not seen and tries and all('0200630A:' in x for x in tries), (seen, tries))
        seen.clear()
    time.sleep(2)
    check('the browser says why it is closed', any('Connect your VPN' in (n.get('text') or '') for n in screen()))
    shot('9b-dropped')
    sh('input keyevent BACK')
    time.sleep(2)
    # A VPN that works: the ordinary connection, taken for one.
    sh(f'am broadcast -n {PKG}/io.github.zubaerahmed13.haul.TestSwitch --es vpn pretend')
    time.sleep(3)
    window("document.getElementById('b-browse').click()")
    time.sleep(8)
    check('the browser works through the VPN', window('location.pathname', '/page') == '/page' and {'page', 'live.m3u8', 'song.m4a'} <= {p for p, h in seen}, seen)
    check('and finds videos there', any((x.get('text') or '') == 'Download' for x in screen()), [x.get('text') for x in screen()])
    shot('9c-through')
    sh(f'am broadcast -n {PKG}/io.github.zubaerahmed13.haul.TestSwitch --es vpn honest')
    time.sleep(3)
    check('and closes again when it ends', any('Connect your VPN' in (n.get('text') or '') for n in screen()))
    sh('input keyevent BACK')
    time.sleep(2)
    window("api('settings', {vpn_only: false, forget: false})")
    api('job', {'id': l, 'action': 'remove'})
    api('job', {'id': k, 'action': 'resume'})
    time.sleep(3)
    window("document.getElementById('b-browse').click()")
    time.sleep(5)
    check('the browser opens again with its page', window('location.pathname', '/page') == '/page')
    sh('input keyevent BACK')
    time.sleep(1)
    sh('input keyevent BACK')
    time.sleep(1)
    j = wait(k)
    check('goes on when you allow it', j['status'] == 'done', j)
    files = sh(f'run-as {PKG} ls -la no_backup/haul')
    check('nobody else can read its data', not sh(f'ls /data/data/{PKG}/no_backup', ok=False).strip() and 'port.json' in files, files)

    print('-- locks')
    api('password', {'what': 'history', 'new': 'nur ich'})
    api('password', {'what': 'app', 'new': 'geheim'})
    api('settings', {'lock_after': 1})
    window("document.getElementById('b-browse').click()")
    time.sleep(6)
    check('the history asks for its password', tap('[|]More$') and tap('^History[|]') and tap('^Password of the history[|]'))
    sh("input text 'falsch'")
    check('a wrong one', tap('^Open[|]') and tap('^Password of the history[|]'))
    sh("input text 'nur%sich'")
    tap('^Open[|]')
    time.sleep(2)
    check('the right one opens it', any('My film' in (x.get('text') or '') for x in screen()), [x.get('text') for x in screen()])
    shot('9d-history')
    sh('input keyevent HOME')
    time.sleep(66)
    sh(f'am start -n {WINDOW}')
    time.sleep(4)
    shot('9e-locked')
    check('Haul locks itself in the background', api('state').get('locked') is True and window("document.getElementById('lock').hidden") is False, api('state'))
    check('and shows nothing', 'clip' not in str(window('document.body.innerText')), window('document.body.innerText'))
    window("document.querySelector('#lock input').value = 'geheim'; document.querySelector('#lock form').requestSubmit()")
    time.sleep(3)
    check('the password opens it', api('state').get('locked') is False)
    check('and can be taken away', api('password', {'what': 'app', 'old': 'geheim', 'new': ''}) == {} == api('password', {'what': 'history', 'old': 'nur ich', 'new': ''}))

    print('-- after a crash')
    i = add(B + '/huge.bin?slow2')
    time.sleep(5)
    sh(f'am force-stop {PKG}')
    time.sleep(3)
    left = [x for x in sh('ps -A -o PID,NAME,ARGS').splitlines() if 'libpython' in x or 'libffmpeg' in x]
    check('nothing keeps running when Haul is gone', not left, left)
    sh(f'am start -W -n {WINDOW}')
    t0 = time.time()
    check('starts again', connect())
    print(f'later start took {time.time() - t0:.0f} s')
    j = wait(i, 200)
    check('and carries on by itself', same(j, 'huge.bin'), j)
    pid = next(x.split()[0] for x in sh('ps -A -o PID,ARGS').splitlines() if 'app.py' in x)
    sh(f'run-as {PKG} kill -9 {pid}')
    time.sleep(2)
    check('repairs itself when only the engine dies', connect(60))
    time.sleep(5)
    check('and the window finds it again', window("document.querySelectorAll('#list tr').length") > 5, window('document.body.innerText'))

    print('-- the engine stays fresh')
    before = api('state')['engine']['version']
    api('update', {})
    for _ in range(60):
        time.sleep(2)
        e = api('state')['engine']
        if not e['busy']:
            break
    check('looks for a new download engine', 'newest' in e['message'] or 'Updated' in e['message'], e)
    print('--', before, e)

    if len(sys.argv) > 3:
        print('-- a new Haul')
        api('settings', {'forget': False, 'folder': '/storage/emulated/0/Documents/Haul test'})
        adb('push', sys.argv[3], '/data/local/tmp/next.apk')
        sh(f'chmod 644 /data/local/tmp/next.apk; run-as {PKG} cp /data/local/tmp/next.apk no_backup/haul/next.apk; cmd appops set {PKG} REQUEST_INSTALL_PACKAGES allow')
        kept = len(api('state')['jobs'])
        sh(f'am start -n {WINDOW}')
        window(f"native.postMessage({{action: 'install', path: '/data/user/0/{PKG}/no_backup/haul/next.apk'}})")
        time.sleep(6)
        shot('8b-update')
        check('Android asks before installing', tap('^(Update|Install)[|]'))
        for _ in range(40):
            time.sleep(2)
            if 'versionName=99.0.0' in sh(f'dumpsys package {PKG}'):
                break
        check('the new version is installed', 'versionName=99.0.0' in sh(f'dumpsys package {PKG}'))
        time.sleep(3)
        sh(f'am start -W -n {WINDOW}')
        check('it starts', connect())
        s = api('state')
        check('and your list and settings are still there', len(s['jobs']) == kept and 'Haul test' in s['settings']['folder'], (kept, len(s['jobs']), s['settings']['folder']))
        j = wait(add(B + '/clip.mp4?after'))
        check('and it downloads, into the folder you chose', same(j, 'clip.mp4') and 'Documents/Haul test' in j['path'], j)
        time.sleep(3)
    print('-- real websites (only for information, they often refuse computers like this one)')
    for name, url in {'YouTube': 'https://www.youtube.com/watch?v=jNQXAC9IVRw', 'Vimeo': 'https://vimeo.com/76979871', 'archive.org': 'https://archive.org/details/Rapid_Reader_1972',
                      'Wikimedia': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a9/Example.jpg/640px-Example.jpg'}.items():
        t0 = time.time()
        try:
            r = api('probe', {'url': url})
            text = r.get('title') or r.get('error')
        except OSError as e:
            text = e
        print('INFO', name, f'{time.time() - t0:.0f} s', str(text)[:300], flush=True)
    j = wait(add('https://www.youtube.com/watch?v=jNQXAC9IVRw', mode='video', res=240), 200)
    print('INFO YouTube download', j['status'], j.get('path'), (j.get('error') or {}).get('message'))
    api('settings', {'theme': 'dark'})
    sh(f'am start -n {WINDOW}')
    time.sleep(3)
    shot('9-dark')
    mem = re.findall(r'TOTAL PSS:\s+(\d+)', sh(f'dumpsys meminfo {PKG}'))
    print('INFO memory in MB', [int(m) // 1024 for m in mem])
    crash = sh('logcat -d -s AndroidRuntime:E')
    check('never crashed', PKG not in crash, crash[-2500:])
except Exception as e:
    import traceback
    traceback.print_exc()
    shot('error')
    print(sh('logcat -d -s Haul:* AndroidRuntime:E chromium:E | tail -60'))
    bad.append(repr(e))
print(f'{len(bad)} failed: {bad}' if bad else 'Everything passed')
sys.exit(bool(bad))
