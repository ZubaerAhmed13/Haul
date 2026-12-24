"""The browser extension in a real Chromium with a real, running Haul.

Usage: python tests/test_extension.py <python that runs Haul> <path to app.py>   (needs playwright, websockets and ffmpeg)
"""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright
from websockets.sync.client import connect

PY, APP = sys.argv[1:3]
EXT = Path(__file__).resolve().parent.parent / 'extension'
ROOT = Path(tempfile.mkdtemp())
M, DATA, OUT = ROOT / 'media', ROOT / 'data', ROOT / 'out'
M.mkdir()
DATA.mkdir()
(DATA / 'settings.json').write_text(json.dumps({'folder': str(OUT), 'auto_update': False}))
bad = []


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else info, flush=True)
    bad.extend([] if good else [name])


def ff(*a):
    subprocess.run(['ffmpeg', '-v', 'error', '-y', *a], cwd=M, check=True)


for name, seconds in (('film', 12), ('ad', 4)):
    ff('-f', 'lavfi', '-i', f'testsrc2=s=640x360:r=25:d={seconds}', '-f', 'lavfi', '-i', f'sine=440:d={seconds}', '-c:v', 'libx264',
       '-b:v', '900k', '-g', '50', '-c:a', 'aac', '-shortest', f'{name}.mp4')
    ff('-i', f'{name}.mp4', '-c:v', 'libvpx', '-b:v', '900k', '-deadline', 'realtime', '-c:a', 'libvorbis', f'{name}.webm')
    ff('-i', f'{name}.mp4', '-c', 'copy', '-hls_time', '2', '-hls_list_size', '0', f'{name}-720.m3u8')
    (M / f'{name}.m3u8').write_text(f'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=640x360\n{name}-720.m3u8\n')
(M / 'locked.m3u8').write_text('#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://x",KEYFORMAT="com.apple.streamingkeydelivery"\n#EXTINF:12.0,\nx.ts\n')
STYLE = '<style>body{margin:40px}video,iframe{width:640px;height:360px;border:0}.cover{position:absolute;width:640px;height:360px}</style>'
BLOB = '''<div class="cover"></div><video muted autoplay loop></video><script>(async()=>{for (const u of %s) await (await fetch(u)).text();
document.querySelector('video').src=URL.createObjectURL(await (await fetch('/%s')).blob())})()</script>'''
PAGES = {
    '/adverts': '<title>(3) The film</title>' + STYLE + BLOB % ('["/ad.m3u8","/ad-720.m3u8","/film.m3u8","/film-720.m3u8","/film-7200.ts"]', 'data/film'),
    '/plain': '<title>Plain</title>' + STYLE + '<video src="/film.webm" muted autoplay loop></video>',
    '/outer': '<title>Outer page</title>' + STYLE + '<iframe src="http://localhost:%d/inner"></iframe>',
    '/inner': '<title>Inner</title><style>body{margin:0}video{width:640px;height:360px}</style><video src="/guarded/film.webm" muted autoplay loop></video>',
    '/locked': '<title>Locked</title>' + STYLE + BLOB % ('["/locked.m3u8"]', 'data/film'),
}


class Site(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def handle(self):
        try:
            super().handle()
        except OSError:
            pass

    def do_GET(self):
        path = self.path.split('?')[0]
        if path in PAGES:
            return self.send(200, 'text/html', PAGES[path].replace('%d', str(port)).encode())
        if path.startswith('/guarded/') and '/inner' not in (self.headers.get('Referer') or '') and 'localhost' not in (self.headers.get('Referer') or ''):
            return self.send(403, 'text/plain', b'no')
        f = M / (path.rsplit('/', 1)[-1] + ('.webm' if path.startswith('/data/') else ''))
        if not f.is_file():
            return self.send(404, 'text/plain', b'')
        kind = 'application/octet-stream' if path.startswith('/data/') else {'.m3u8': 'application/vnd.apple.mpegurl', '.webm': 'video/webm', '.mp4': 'video/mp4'}.get(f.suffix, 'video/mp2t')
        data, r = f.read_bytes(), re.match(r'bytes=(\d+)-(\d*)', self.headers.get('Range') or '')
        if not r:
            return self.send(200, kind, data)
        a, b = int(r[1]), min(int(r[2] or len(data) - 1), len(data) - 1)
        self.send(206, kind, data[a:b + 1], f'bytes {a}-{b}/{len(data)}')

    def send(self, code, kind, body, span=None):
        try:
            self.send_response(code)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Accept-Ranges', 'bytes')
            if span:
                self.send_header('Content-Range', span)
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            self.close_connection = True


server = ThreadingHTTPServer(('127.0.0.1', 0), Site)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
B = f'http://127.0.0.1:{port}'
env = {**os.environ, 'HAUL_DATA': str(DATA), 'HAUL_NO_WINDOW': '1', 'NO_PROXY': '127.0.0.1,localhost', 'no_proxy': '127.0.0.1,localhost',
       'HAUL_TEST_TUNNEL': str(ROOT / 'none')}
haul = None


def boot():
    global haul
    haul = subprocess.Popen([PY, APP], env=env)
    time.sleep(4)




class Popup:
    """The real popup of the toolbar button. Playwright does not show it, the debugging port does."""

    def __init__(self):
        plain = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(40):
            time.sleep(0.2)
            tabs = json.load(plain.open(f'http://127.0.0.1:{DEBUG}/json'))
            hit = next((t for t in tabs if t['url'].endswith('/popup.html')), None)
            if hit:
                break
        self.ws, self.n = connect(hit['webSocketDebuggerUrl'], max_size=None, proxy=None), 0

    def send(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({'id': self.n, 'method': method, 'params': params}))
        while (m := json.loads(self.ws.recv(timeout=20))).get('id') != self.n:
            pass
        return m['result']

    def run(self, code):
        return self.send('Runtime.evaluate', expression=code, returnByValue=True, awaitPromise=True)['result'].get('value')

    def shot(self, path):
        path.write_bytes(base64.b64decode(self.send('Page.captureScreenshot', format='png')['data']))

    def close(self):
        try:
            self.run('window.close()')
        except Exception:
            pass


DEBUG = 9333
jobs = lambda: json.loads((DATA / 'jobs.json').read_text())
FEED = '<title>Instagram</title>' + STYLE + ''.join(
    f'<article><a href="/user{n}/">user{n}</a><div><div><video muted></video></div></div><a href="/user{n}/p/CODE{n}xyz/">2 h</a></article>' for n in (1, 2))

with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context(str(ROOT / 'profile'), headless=False, no_viewport=True, args=[
        '--headless=new', f'--disable-extensions-except={EXT}', f'--load-extension={EXT}', '--no-proxy-server', f'--remote-debugging-port={DEBUG}', '--window-size=1000,800'])
    worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event('serviceworker')
    ctx.route('https://www.instagram.com/**', lambda r: r.fulfill(content_type='text/html', body=FEED))
    page = ctx.new_page()
    ident = worker.url.split('/')[2]
    # The layer is closed to pages and to this test, so read it through the accessibility tree and click by position.
    cdp = ctx.new_cdp_session(page)

    def texts():
        return [n['name']['value'] for n in cdp.send('Accessibility.getFullAXTree')['nodes'] if n.get('name', {}).get('value')]

    def click(selector='video', nth=0, wait=1.5):
        page.wait_for_timeout(wait * 1000)
        box = page.locator(selector).nth(nth).bounding_box()
        page.mouse.move(box['x'] + 300, box['y'] + 200)
        page.mouse.move(box['x'] + 320, box['y'] + 210)
        page.wait_for_timeout(300)
        page.mouse.move(box['x'] + 50, box['y'] + 30)
        page.wait_for_timeout(200)
        page.mouse.click(box['x'] + 50, box['y'] + 30)

    def message(pattern, limit=40):
        end = time.time() + limit
        while time.time() < end:
            if hit := next((t for t in texts() if re.search(pattern, t)), None):
                return hit
            page.wait_for_timeout(250)
        return ''

    def length(path):
        return float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path], capture_output=True, text=True).stdout or 0)

    page.goto(B + '/plain')
    click()
    check('says when Haul is closed', message('isn’t open', 12), texts())
    page.screenshot(path=str(ROOT / 'closed.png'))
    boot()
    click()
    check('plain video: one click', message('^Saved'), texts())
    page.screenshot(path=str(ROOT / 'saved.png'))
    page.goto(B + '/adverts')
    click()
    saved = message('^Saved')
    j = jobs()[0]
    check('picks the film, not the advert', saved and '/film.m3u8' in j['url'] and 11 < length(j['path']) < 13, j)
    check('named after the page', Path(j['path']).name.startswith('The film'), j['path'])
    page.goto(B + '/outer')
    page.wait_for_timeout(1000)
    click('iframe')
    end = time.time() + 30
    while time.time() < end and not ('/guarded/' in jobs()[0]['url'] and jobs()[0]['status'] == 'done'):
        time.sleep(0.3)
    check('video in an embedded player', '/guarded/' in jobs()[0]['url'] and jobs()[0]['status'] == 'done', jobs()[0])
    before = len(jobs())
    page.goto(B + '/locked')
    click()
    check('says when a video is copy-protected', message('copy-protected', 12) and len(jobs()) == before, texts())

    # From here on Haul waits for a VPN, so nothing contacts the real Instagram.
    haul.terminate()
    haul.wait(20)
    (DATA / 'settings.json').write_text(json.dumps({'folder': str(OUT), 'auto_update': False, 'vpn_only': True}))
    boot()
    page.goto('https://www.instagram.com/')
    click(nth=1)
    check('finds Haul again after a restart, and says it waits for the VPN', message('Waiting for your VPN', 15), texts())
    check('feed: takes the post under the mouse', jobs()[0]['url'] == 'https://www.instagram.com/user2/p/CODE2xyz/', jobs()[0]['url'])

    def popup(address):
        page.goto(address)
        page.bring_to_front()
        page.wait_for_timeout(1500)
        worker.evaluate('chrome.action.openPopup()')
        pop = Popup()
        page.wait_for_timeout(2500)
        return pop

    pop = popup(B + '/adverts')
    text = pop.run('document.body.innerText')
    check('popup offers the film', 'The film' in text and 'Length 0:12' in text, text)
    check('popup lists the advert as an alternative', '1 more' in text, text)
    pop.shot(ROOT / 'popup.png')
    pop.run("(() => { const s = document.querySelector('select'); s.value = 'mp3'; s.onchange(); document.getElementById('go').click() })()")
    page.wait_for_timeout(1500)
    j = jobs()[0]
    check('popup: only sound', j['opts']['mode'] == 'audio' and '/film.m3u8' in j['url'], j)
    pop.close()
    pop = popup('https://www.instagram.com/')
    text = pop.run('document.body.innerText')
    check('popup on a feed asks to choose', 'more than one post' in text and 'Choose in Haul' in text, text)
    pop.close()
    haul.terminate()
    haul.wait(20)
    pop = popup(B + '/plain')
    text = pop.run('document.body.innerText')
    check('popup says when Haul is closed', 'isn’t open' in text, text)
    boot()
    page.wait_for_timeout(2500)
    text = pop.run('document.body.innerText')
    check('popup continues by itself', 'isn’t open' not in text and 'Plain' in text, text)
    pop.close()
    # a web page must not be able to use Haul through the extension
    page.goto(B + '/plain')
    check('pages cannot reach the extension', page.evaluate('typeof chrome === "undefined" || !chrome.runtime?.sendMessage || !globalThis.haulVideo'))
    ctx.close()
haul.kill()
print('pictures in', ROOT)
print(f'{len(bad)} failed' if bad else 'Everything passed')
sys.exit(bool(bad))
