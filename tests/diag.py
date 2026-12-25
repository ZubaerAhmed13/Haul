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
        print('SERVER', f'{time.time() % 60:.3f}', path, self.headers.get('User-Agent', '')[:12], flush=True)
        pages = {'page': '<title>Test page</title><h1>A page with a video</h1><audio src="/song.m4a" controls preload="auto"></audio><br><a href="/file" style="font-size:40px">GET THE FILE</a>'
                         '<script>document.cookie="member=yes";fetch("/live.m3u8");var i=new Image;i.src="http://ads.doubleclick.net:8099/ad.png";document.title="Calls: "+typeof RTCPeerConnection</script>'}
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

    window("document.getElementById('b-browse').click()")
    time.sleep(4)
    tap('Search or enter an address')
    sh(f"input text '{B}/page'")
    sh('input keyevent ENTER')
    time.sleep(5)
    sh('input keyevent BACK')
    time.sleep(3)
    print(adb('root')); time.sleep(5); adb('wait-for-device'); adb('forward', 'tcp:7000', f"tcp:{door['port']}")
    print('tcpdump', sh('which tcpdump; id; uname -r'))
    window("api('settings', {vpn_only: true})")
    time.sleep(3)
    sh(f'cmd appops set {PKG} ACTIVATE_VPN allow')
    dump = subprocess.Popen(['adb', 'shell', 'tcpdump -i any -n -tt -l "tcp port 8099" 2>&1'], stdout=open('/tmp/dump', 'w'))
    mon = subprocess.Popen(['adb', 'shell', 'ip -ts monitor rule address route 2>&1'], stdout=open('/tmp/mon', 'w'))
    sh('logcat -c')
    # The comparison: a program of the shell, which has nothing to do with Haul.
    for n in range(10):
        seen.clear()
        t = time.time() % 60
        sh(f'am broadcast -n {PKG}/io.github.zubaerahmed13.haul.TestSwitch --es vpn on')
        time.sleep(3)
        if n == 0:
            window("document.getElementById('b-browse').click()")
            time.sleep(3)
        other = subprocess.Popen(['adb', 'shell', f'(printf "GET /other{n} HTTP/1.0\\r\\n\\r\\n"; sleep 12) | nc -w 12 10.0.2.2 8099'], stdout=subprocess.DEVNULL)
        time.sleep(2 + n * 0.45)
        print('ROUND', n, 'on', f'{t:.2f}', 'off', f'{time.time() % 60:.3f}', 'phone', sh('date +%S.%N').strip()[:7], flush=True)
        sh(f'am broadcast -n {PKG}/io.github.zubaerahmed13.haul.TestSwitch --es vpn off')
        time.sleep(4)
        print('RESULT', n, [(p, h.get('User-Agent', '')[:7]) for p, h in seen], flush=True)
        other.kill()
    print(sh('logcat -d -v time -s Haul:* | grep -E "DIAG|VPN"'))
    sh('pkill tcpdump; pkill ip')
    time.sleep(1)
    print('DUMP'); print(open('/tmp/dump').read()[-60000:]); print('MON'); print(open('/tmp/mon').read()[-30000:])
except Exception:
    import traceback
    traceback.print_exc()
