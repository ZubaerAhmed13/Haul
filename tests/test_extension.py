"""The browser extension in a real Chromium with a real, running Haul.

Usage: python tests/test_extension.py <python that runs Haul> <path to app.py> [--safari]
--safari tries the Safari version of the code, with a stand-in for the part inside Haul.app.   (needs playwright, websockets and ffmpeg)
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
SAFARI = '--safari' in sys.argv
ROOT = Path(tempfile.mkdtemp())
EXT = Path(__file__).resolve().parent.parent / 'extension'
if SAFARI:
    subprocess.run([sys.executable, str(EXT / 'make_safari.py'), str(ROOT / 'safari')], check=True)
    EXT = ROOT / 'safari'
STAND_IN = """#!%s
import json, struct, sys, urllib.request, urllib.error
size = struct.unpack('=I', sys.stdin.buffer.read(4))[0]
m = json.loads(sys.stdin.buffer.read(size))
r = urllib.request.Request(m['url'], (m.get('body') or '').encode() or None, m['headers'], method=m['method'])
try:
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=m['wait'] / 1000) as a:
        out = {'status': a.status, 'text': a.read().decode()}
except urllib.error.HTTPError as e:
    out = {'status': e.code, 'text': e.read().decode()}
except Exception as e:
    out = {'error': str(e)}
b = json.dumps(out).encode()
sys.stdout.buffer.write(struct.pack('=I', len(b)) + b)
""" % sys.executable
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
ff('-i', 'film.mp4', '-vf', 'scale=320:180', '-c:a', 'copy', '-hls_time', '2', '-hls_list_size', '0', 'film-small.m3u8')
(M / 'film.m3u8').write_text('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=640x360,FRAME-RATE=25,CODECS="avc1.64001e,mp4a.40.2"\nfilm-720.m3u8\n'
                             '#EXT-X-STREAM-INF:BANDWIDTH=300000,RESOLUTION=320x180,FRAME-RATE=25,CODECS="avc1.64001e,mp4a.40.2"\nfilm-small.m3u8\n')
(M / 'locked.m3u8').write_text('#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://x",KEYFORMAT="com.apple.streamingkeydelivery"\n#EXTINF:12.0,\nx.ts\n')
STYLE = '<style>body{margin:40px}video,iframe{width:640px;height:360px;border:0}.cover{position:absolute;width:640px;height:360px}</style>'
BLOB = '''<div class="cover"></div><video muted autoplay loop></video><script>(async()=>{for (const u of %s) await (await fetch(u)).text();
document.querySelector('video').src=URL.createObjectURL(await (await fetch('/%s')).blob())})()</script>'''
PAGES = {
    '/adverts': '<title>(3) The film</title>' + STYLE + BLOB % ('["/ad.m3u8","/ad-720.m3u8","/film.m3u8","/film-720.m3u8","/film-7200.ts"]', 'data/film'),
    '/plain': '<title>Plain</title>' + STYLE + '<video src="/film.webm" muted autoplay loop></video>',
    '/outer': '<title>Outer page</title>' + STYLE + '<iframe src="http://localhost:%d/inner"></iframe>',
    '/inner': '<title>Inner</title><style>body{margin:0}video{width:640px;height:360px}</style><video src="/guarded/film.webm" muted autoplay loop></video>',
    '/members': '<title>Members</title>' + STYLE + '<video src="/login/film.webm" muted autoplay loop></video>',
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
        if path.startswith('/login/') and 'sessionid=abc' not in (self.headers.get('Cookie') or ''):
            return self.send(401, 'text/plain', b'log in')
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
last = []


def ask(path, body=None):
    info = json.loads((DATA / 'port.json').read_text())
    r = urllib.request.Request(f'http://127.0.0.1:{info["port"]}/api/{path}', None if body is None else json.dumps(body).encode(), {'X-Token': info['token']})
    return json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=20))


def jobs():
    """Haul's own list, or what it was when Haul was last open: on the disk it is encrypted."""
    global last
    try:
        last = ask('state')['jobs']
    except OSError:
        pass
    return last


FEED = '<title>Instagram</title>' + STYLE + ''.join(
    f'<article><a href="/user{n}/">user{n}</a><div><div><video muted></video></div></div><a href="/user{n}/p/CODE{n}xyz/">2 h</a></article>' for n in (1, 2))

with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context(str(ROOT / 'profile'), headless=False, no_viewport=True, args=[
        '--headless=new', f'--disable-extensions-except={EXT}', f'--load-extension={EXT}', '--no-proxy-server', f'--remote-debugging-port={DEBUG}', '--window-size=1000,800'])
    worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event('serviceworker')
    ctx.route('https://www.instagram.com/**', lambda r: r.fulfill(content_type='text/html', body=FEED))
    page = ctx.new_page()
    ident = worker.url.split('/')[2]
    if SAFARI:
        (ROOT / 'stand_in.py').write_text(STAND_IN)
        (ROOT / 'stand_in.py').chmod(0o755)
        hosts = ROOT / 'profile' / 'NativeMessagingHosts'
        hosts.mkdir(exist_ok=True)
        (hosts / 'haul.json').write_text(json.dumps({'name': 'haul', 'description': 'test', 'path': str(ROOT / 'stand_in.py'), 'type': 'stdio',
                                                     'allowed_origins': [f'chrome-extension://{ident}/']}))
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

    def press(name, exact=True, role=None):
        for _ in range(40):
            node = next((n for n in cdp.send('Accessibility.getFullAXTree')['nodes'] if (n.get('name', {}).get('value') or '') and
                         (n['name']['value'] == name if exact else re.search(name, n['name']['value'])) and n['role']['value'] in ([role] if role else ['button', 'radio', 'DisclosureTriangle'])), None)
            if node:
                break
            page.wait_for_timeout(250)
        if not node:
            raise SystemExit(f'No {name!r} to press: {texts()}')
        cdp.send('DOM.scrollIntoViewIfNeeded', {'backendNodeId': node['backendDOMNodeId']})
        q = cdp.send('DOM.getBoxModel', {'backendNodeId': node['backendDOMNodeId']})['model']['content']
        page.mouse.click((q[0] + q[2]) / 2, (q[1] + q[5]) / 2)

    def height(path):
        return int(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v', '-show_entries', 'stream=height', '-of', 'csv=p=0', path], capture_output=True, text=True).stdout.strip() or 0)

    worker.evaluate("chrome.storage.local.set({ ask: false })")  # first the quick way: one click takes the version chosen last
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

    # the panel: every version, and what else can be chosen
    worker.evaluate("chrome.storage.local.set({ ask: true })")
    page.goto(B + '/adverts')
    click()
    check('the panel shows the real versions', message('^180p', 20) and message('^360p', 1), texts())
    check('and names the film', any('The film' in t for t in texts()), texts())
    page.screenshot(path=str(ROOT / 'panel.png'))
    press('^180p', exact=False, role='radio')
    press('Download')
    check('takes the resolution you choose', message('^Saved') and height(jobs()[0]['path']) == 180, (texts(), jobs()[0]))
    check('and offers to show the file', message('^Show in folder$', 5), texts())
    page.goto(B + '/adverts?2')
    click()
    message('^360p', 20)
    press('All 2 versions')
    check('all versions with their codec', message('H.264', 5), texts())
    press('More options')
    page.wait_for_timeout(300)
    box = lambda name: next(n for n in cdp.send('Accessibility.getFullAXTree')['nodes'] if n['role']['value'] == 'textbox' and n.get('name', {}).get('value') == name)['backendDOMNodeId']
    for name, text in (('0:30', '0:02'), ('1:45', '0:06')):
        cdp.send('DOM.scrollIntoViewIfNeeded', {'backendNodeId': box(name)})
        q = cdp.send('DOM.getBoxModel', {'backendNodeId': box(name)})['model']['content']
        page.mouse.click((q[0] + q[2]) / 2, (q[1] + q[5]) / 2)
        page.keyboard.type(text)
    page.screenshot(path=str(ROOT / 'more.png'))
    press('Download')
    check('only a part of it', message('^Saved') and 3 < length(jobs()[0]['path']) < 5.5, (jobs()[0], length(jobs()[0]['path'])))
    page.goto(B + '/adverts?3')
    click()
    message('^360p', 20)
    press('Only sound')
    press('Download')
    check('only the sound', message('^Saved') and jobs()[0]['path'].endswith('.mp3'), jobs()[0])
    page.goto(B + '/plain?panel')
    click()
    check('a single file says that there is one version', message('one version', 20), texts())
    page.keyboard.press('Escape')
    page.wait_for_timeout(300)
    check('Escape closes the panel', not message('one version', 0.5), texts())
    page.goto(B + '/members')
    click()
    check('asks for the sign-in before the download', message('^Use my .* sign-in$', 25), texts())
    page.screenshot(path=str(ROOT / 'panel-signin.png'))
    worker.evaluate("chrome.storage.local.set({ ask: false, choice: { mode: 'video', res: 1080, audio: 'mp3', container: 'mp4', subs: '', sponsor: false } })")

    # From here on Haul waits for a VPN, so nothing contacts the real Instagram.
    haul.terminate()
    haul.wait(20)
    (DATA / 'settings.json').write_text(json.dumps({'folder': str(OUT), 'auto_update': False, 'vpn_only': True}))
    boot()
    page.goto('https://www.instagram.com/')
    click(nth=1)
    check('finds Haul again after a restart, and says it waits for the VPN', message('Waiting for your VPN', 15), texts())
    check('feed: takes the post under the mouse', jobs()[0]['url'] == 'https://www.instagram.com/user2/p/CODE2xyz/', jobs()[0]['url'])
    for j in jobs():
        if j['status'] != 'done':
            ask('job', {'id': j['id'], 'action': 'remove'})
    jobs()
    haul.terminate()
    haul.wait(20)
    (DATA / 'settings.json').write_text(json.dumps({'folder': str(OUT), 'auto_update': False}))

    # Haul is closed: the message offers to open it, and the download carries on by itself
    page.goto(B + '/plain')
    click()
    check('offers to open Haul', message('^Open Haul$', 15), texts())
    page.screenshot(path=str(ROOT / 'offer.png'))
    before = len(jobs())

    press('Open Haul')
    boot()
    check('and carries on by itself', message('^Saved', 30) and len(jobs()) == before + 1, texts())

    # The browser is still asking whether haul:// may be opened, which a person would answer.
    page = ctx.new_page()
    cdp = ctx.new_cdp_session(page)

    # a video only for signed-in people, with a sign-in in this browser
    ctx.add_cookies([{'name': 'sessionid', 'value': 'abc', 'domain': '127.0.0.1', 'path': '/', 'httpOnly': True}])
    page.goto(B + '/members')
    click()
    if message('Use my .* sign-in', 25):
        page.screenshot(path=str(ROOT / 'signin.png'))
        press('^Use my .* sign-in$', exact=False)
        check('uses the sign-in after one click', message('^Saved', 30), texts())
    else:
        page.screenshot(path=str(ROOT / 'signin.png'))
        check('offers the sign-in of this browser', False, (texts(), jobs()[0]))
    page.goto(B + '/members?again')
    click()
    check('remembers that for this site', message('^Saved', 30) and not message('Use my', 0.5), texts())
    state = json.loads((DATA / 'browsers.json').read_text())
    check('Haul knows the browser is connected', ('Safari' if SAFARI else 'Chrome') in state, state)
    (haul.terminate(), haul.wait(20))
    (DATA / 'settings.json').write_text(json.dumps({'folder': str(OUT), 'auto_update': False, 'vpn_only': True}))
    boot()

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
    check('popup offers the film', 'The film' in text and '0:12' in text, text)
    check('popup hides adverts, copies and pieces', not re.search(r'on this page|\bad\b|0:04', text) and '|' not in (rest := pop.run("[...document.querySelectorAll('.alt button')].map(b => b.textContent).join('|')")), (rest, text))
    check('popup shows a picture of the video', pop.run("(() => { const c = document.querySelector('canvas'); if (!c) return 0; const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; return new Set(d.filter((_, i) => i % 401 === 0)).size })()") > 20)
    pop.shot(ROOT / 'popup.png')

    def tap(selector):
        x, y = pop.run(f"(() => {{ const n = [...document.querySelectorAll('button')].find(b => b.textContent === '{selector}'); n.scrollIntoView(); const r = n.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2] }})()")
        for kind in ('mousePressed', 'mouseReleased'):
            pop.send('Input.dispatchMouseEvent', type=kind, x=x, y=y, button='left', clickCount=1)
        page.wait_for_timeout(400)

    tap('Only sound')
    tap('Download')
    page.wait_for_timeout(1500)
    j = jobs()[0]
    check('popup: only sound', j['opts']['mode'] == 'audio' and '/film.m3u8' in j['url'], j)
    page.wait_for_timeout(1500)
    tap('Cancel')
    page.wait_for_timeout(800)
    check('popup: cancel', not any(x['id'] == j['id'] for x in jobs()), jobs()[0])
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
