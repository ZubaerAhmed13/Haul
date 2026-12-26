"""Haul's browser: first its only way out (the gate), then its interface with a pretend window around it.

Usage: python tests/test_browser.py <python that runs Haul> [path to app.py] [--gate]   (--gate leaves out the interface, which needs playwright)
"""
import base64
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

args = [a for a in sys.argv[1:] if not a.startswith('--')]
PY, APP = args[0], args[1] if len(args) > 1 else str(Path(__file__).resolve().parent.parent / 'app' / 'app.py')
ROOT = Path(tempfile.mkdtemp())
DATA, OUT, TUNNEL = ROOT / 'data', ROOT / 'out', ROOT / 'tunnel'
DATA.mkdir()
bad, seen = [], []


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else str(info)[:900], flush=True)
    bad.extend([] if good else [name])


MEDIA = ROOT / 'media'
MEDIA.mkdir()
PAGES = {
    '/player': '''<title>(2) A long film | Site</title><body style="margin:0"><video id=film src="/one.webm" muted autoplay loop style="width:640px;height:360px"></video>
        <video src="/two.webm" muted style="width:200px;height:110px"></video><p>text</p>''',
    '/deutsch': '''<html lang=de translate=no><meta name=google content=notranslate><title>Guten Tag</title><body class=notranslate style="margin:0">
        <h1>Willkommen</h1><p id=a>Das ist ein <b>guter</b> Satz.</p><button>Weiter</button><input placeholder="Suche hier"><code>nicht anfassen</code><div id=more></div>''',
}


class Site(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def do_GET(self):
        seen.append((self.path, self.client_address[0], dict(self.headers)))
        n = int(self.headers.get('Content-Length') or 0)
        body = b'hello ' + self.path.encode() + self.rfile.read(n)
        kind = 'text/html'
        if self.path in PAGES:
            body = PAGES[self.path].encode()
        name = self.path.split('?')[0].lstrip('/')
        if name.endswith('.webm') and (MEDIA / name).exists():
            kind, body = 'video/webm', (MEDIA / name).read_bytes()
        if self.path.startswith('/film.m3u8'):
            kind, body = 'application/vnd.apple.mpegurl', b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\na.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=300000,RESOLUTION=320x180\nb.m3u8\n'
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET


site = ThreadingHTTPServer(('0.0.0.0', 0), Site)
port = site.server_address[1]
threading.Thread(target=site.serve_forever, daemon=True).start()

# a line that sends slowly for ever, to see whether open connections are cut
drip = socket.create_server(('127.0.0.1', 0))


def drop(c):
    try:
        while True:
            c.sendall(b'.')
            time.sleep(0.05)
    except OSError:
        pass


threading.Thread(target=lambda: [threading.Thread(target=drop, args=(drip.accept()[0],), daemon=True).start() for _ in range(99)], daemon=True).start()

# a pretend Tor that notes where it is asked to go
asked = []
tor = socket.create_server(('127.0.0.1', 0))


def onion(c):
    try:
        ways = c.recv(300)
        if 2 in ways[2:]:
            c.sendall(b'\x05\x02')
            login = c.recv(600)
            c.sendall(b'\x01\x00')
        else:
            login = b''
            c.sendall(b'\x05\x00')
        q = c.recv(600)
        if not q:
            return
        asked.append((q[5:5 + q[4]].decode() if q[3] == 3 else 'an address', login))
        c.sendall(b'\x05\x00\x00\x01' + b'\0' * 6)
        c.recv(65536)
        c.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nonion')
    except OSError:
        pass
    finally:
        c.close()


threading.Thread(target=lambda: [threading.Thread(target=onion, args=(tor.accept()[0],), daemon=True).start() for _ in range(999)], daemon=True).start()

env = {**os.environ, 'HAUL_DATA': str(DATA), 'HAUL_NO_WINDOW': '1', 'HAUL_TEST_TUNNEL': str(TUNNEL), 'HAUL_TEST_TOR': str(tor.getsockname()[1])}
for k in list(env):
    if k.lower().endswith('_proxy'):
        env.pop(k)
SETTINGS = {'folder': str(OUT), 'auto_update': False}


def boot(**more):
    (DATA / 'settings.json').write_text(json.dumps({**SETTINGS, **more}))
    p = subprocess.Popen([PY, APP], env=env)
    for _ in range(80):
        time.sleep(0.25)
        try:
            info = json.loads((DATA / 'port.json').read_text())
            if info.get('gate'):
                return p, info
        except (OSError, ValueError):
            pass
    raise SystemExit('Haul did not start: ' + (DATA / 'haul.log').read_text()[-2000:])


def stop():
    """Like "Quit Haul", so that it can tidy up."""
    try:
        api('quit', {})
    except OSError:
        pass
    haul.wait(30)
    (DATA / 'port.json').unlink(missing_ok=True)


haul, info = boot()
open_ = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def api(path, body=None, token=None):
    r = urllib.request.Request(f'http://127.0.0.1:{info["port"]}/api/{path}', None if body is None else json.dumps(body).encode(), {'X-Token': token or info['token']})
    try:
        return json.load(open_(r, timeout=40))
    except urllib.error.HTTPError as e:
        return {'status': e.code, **json.load(e)}


def raw(text, wait=5):
    with socket.create_connection(('127.0.0.1', info['gate']), timeout=wait) as c:
        c.sendall(text.encode())
        out = b''
        try:
            while b := c.recv(65536):
                out += b
                if len(out) > 100_000:
                    break
        except OSError:
            pass
        return out.decode('latin-1')


login = lambda: 'Proxy-Authorization: Basic ' + base64.b64encode(f'haul:{info["gatekey"]}'.encode()).decode() + '\r\n'


def through(host, p, path='/x'):
    """Like a browser: ask the gate for a line, then talk to the site."""
    c = http.client.HTTPConnection('127.0.0.1', info['gate'], timeout=12)
    c.set_tunnel(host, p, {'Proxy-Authorization': login().split(': ', 1)[1].strip()})
    try:
        c.request('GET', path)
        return c.getresponse().read().decode()
    except OSError as e:
        return f'no: {e}'
    finally:
        c.close()


check('gate: a website gets no answer', raw(f'GET / HTTP/1.1\r\nHost: 127.0.0.1:{info["gate"]}\r\n\r\n') == '')
check('gate: nobody without the password', '407' in raw('CONNECT 127.0.0.1:80 HTTP/1.1\r\n\r\n') and '407' in raw('CONNECT 127.0.0.1:80 HTTP/1.1\r\nProxy-Authorization: Basic aGF1bDp4\r\n\r\n'))
check('gate: encrypted way', through('127.0.0.1', port) == 'hello /x', through('127.0.0.1', port))
answer = raw(f'GET http://127.0.0.1:{port}/plain?a=1 HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nProxy-Connection: keep-alive\r\n{login()}Cookie: a=b\r\n\r\n')
check('gate: unencrypted way', 'hello /plain?a=1' in answer, answer)
sent = {k.lower() for k in seen[-1][2]}
import hashlib, hmac  # noqa: E401
proof = '<title>' + hmac.new(info['gatekey'].encode(), b'word-1', hashlib.sha256).hexdigest() + '</title>'
check('gate: proves itself to the window, both ways', proof in raw(f'GET http://check.haul.invalid/word-1 HTTP/1.1\r\nHost: check.haul.invalid\r\n{login()}\r\n')
      and through('check.haul.invalid', 80, '/word-1') == proof, through('check.haul.invalid', 80, '/word-1'))
check('gate: but to nobody else', proof not in raw('GET http://check.haul.invalid/word-1 HTTP/1.1\r\nHost: check.haul.invalid\r\n\r\n'))
check('gate: its password never reaches the site', not any('proxy' in k for k in sent) and 'cookie' in sent, sent)
answer = raw(f'POST http://127.0.0.1:{port}/form HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n{login()}Content-Length: 5\r\n\r\nabcdeGET /smuggled HTTP/1.1\r\n\r\n')
check('gate: a form, and nothing hidden behind it', 'hello /formabcde' in answer and not any('smuggled' in s[0] for s in seen), answer)
for what in ('CONNECT nonsense:99999 HTTP/1.1', 'CONNECT a b HTTP/1.1', 'GET ftp://127.0.0.1/ HTTP/1.1', 'CONNECT x@127.0.0.1:80 HTTP/1.1', f'GET http://127.0.0.1:{port}/ HTTP/1.1\r\nTransfer-Encoding: chunked'):
    answer = raw(f'{what}\r\n{login()}\r\n')
    check(f'gate refuses {what[:34]!r}', '200' not in answer.split('\r\n')[0], answer[:200])

# only through the VPN
stop()
# "127.0.0.2" is the address of the pretend VPN; the site sees who calls
TUNNEL.write_text('127.0.0.2')
haul, info = boot(vpn_only=True)
check('VPN: the home network is out of reach', through('127.0.0.1', port).startswith('no'), through('127.0.0.1', port))
sys.path.insert(0, str(Path(APP).parent))
if sys.platform != 'win32':
    # talk to the class itself, with the pretend VPN allowed to reach this computer
    code = f'''
import sys, types, time, threading, socket
sys.path.insert(0, {str(Path(APP).parent)!r})
import base64
import gate, guard
guard.is_local = lambda h: False
h = types.SimpleNamespace(settings=dict(tor=False, vpn_only=True, proxy=""), vpn="127.0.0.2", tor=None)
h.allowed = lambda: bool(h.vpn)
g = gate.Gate(h); g.start()
auth = "Proxy-Authorization: Basic " + base64.b64encode(("haul:" + g.key).encode()).decode()
def line(p):
    c = socket.create_connection(("127.0.0.1", g.port), timeout=5)
    c.sendall(f"CONNECT 127.0.0.1:{{p}} HTTP/1.1\\r\\n{{auth}}\\r\\n\\r\\n".encode())
    return c, c.recv(100)
c, a = line({port}); c.sendall(b"GET /vpn HTTP/1.1\\r\\nHost: x\\r\\nConnection: close\\r\\n\\r\\n"); print("OPEN", b"200" in a, len(c.recv(9999)) > 5)
c, a = line({drip.getsockname()[1]}); c.recv(5)
h.vpn = None; g.changed(); t = time.time(); n = 0
try:
    while (b := c.recv(4096)): n += len(b)
except OSError: pass
print("CUT", time.time() - t < 0.5, n)
c, a = line({port}); print("CLOSED", a.startswith(b"HTTP/1.1 599"))
h.vpn = "127.0.0.2"; g.changed(); time.sleep(.2)
c, a = line({port}); print("BACK", b"200" in a)
good = 0
for n in range(40):  # the very first connection after a change must survive the next look at the line
    h.vpn = None; g.changed(); h.vpn = "127.0.0.2"
    c, a = line({drip.getsockname()[1]}); g.changed(); time.sleep(.05); c.settimeout(2)
    try: good += b"200" in a and len(c.recv(5)) > 0 and len(c.recv(5)) > 0
    except OSError: pass
print("STEADY", good)
'''
    out = subprocess.run([PY, '-c', code], capture_output=True, text=True, timeout=60)
    check('VPN: leaves from the address of the VPN', 'OPEN True True' in out.stdout and any(s[0] == '/vpn' and s[1] == '127.0.0.2' for s in seen), out)
    check('VPN ends: open connections are cut at once', 'CUT True' in out.stdout, out)
    check('VPN ends: nothing new gets out', 'CLOSED True' in out.stdout, out)
    check('VPN is back: the first connection stays', 'STEADY 40' in out.stdout, out)
    check('VPN is back: it works again', 'BACK True' in out.stdout, out)
TUNNEL.unlink()
time.sleep(1.5)
check('the interface knows that nothing may leave', api('state?quiet')['allowed'] is False)
check('no way out without the VPN', through('example.com', 443).startswith('no'))
stop()
haul, info = boot(tor=True)
time.sleep(1)
check('Tor: goes through it, by name', through('some-site.example', 80) == 'onion' and asked[-1][0] == 'some-site.example', asked)
check('Tor: a route of its own', b'browser' in asked[-1][1], asked)
check('Tor: the home network is out of reach', through('192.168.1.1', 80).startswith('no') and through('localhost', port).startswith('no'))
stop()
haul, info = boot()

# bookmarks and history
api('shelf', {'marks': [{'url': 'https://example.com/secret-place', 'title': 'Mine'}, {'url': 'javascript:alert(1)', 'title': 'x'}], 'visits': [{'url': 'https://example.org/was-here', 'title': 'H', 'at': 5}, {'url': 'javascript:1', 'title': 'x'}], 'prefs': {'ads': True, 'x': {'no': 1}}})
kept = api('shelf')
check('bookmarks are kept, and only web pages', [m['url'] for m in kept['marks']] == ['https://example.com/secret-place'] and kept['prefs'] == {'ads': True}, kept)
check('on the disk they are unreadable', (DATA / 'browser.enc').exists() and not any(b'secret-place' in f.read_bytes() or b'was-here' in f.read_bytes() for f in [*DATA.glob('*'), *(DATA / 'signins').glob('*')] if f.is_file() and f.suffix != '.part' and f.stat().st_size < 9_000_000))
api('signin', {'site': 'example.com', 'cookies': [{'name': 'sessionid', 'value': 'abc', 'domain': '.example.com', 'path': '/'}, {'name': 'x', 'value': 'y', 'domain': 'evil.org', 'path': '/'}]})
check('a sign-in from the browser is known', api('state')['signed'] == ['example.com'], api('state')['signed'])
check('and none without cookies', 'status' in api('signin', {'site': 'other.org', 'cookies': []}))
api('signout', {})
check('sign out', api('state')['signed'] == [])
stop()
haul, info = boot(forget=True)
check('bookmarks survive a restart', len(api('shelf').get('marks', [])) == 1, api('shelf'))
stop()
haul, info = boot()
check('"forget" erases the history, not the bookmarks', api('shelf').get('history') == [] and len(api('shelf')['marks']) == 1, api('shelf'))

if '--gate' not in sys.argv:
    from playwright.sync_api import sync_playwright
    from websockets.sync.client import connect
    for name, color, seconds in (('one', 'testsrc2=s=640x360', 40), ('two', 'smptebars=s=320x180', 9)):
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'{color}:r=15:d={seconds}', '-c:v', 'libvpx', '-b:v', '200k', '-deadline', 'realtime', str(MEDIA / f'{name}.webm')], check=True)
    # The translator itself needs Mozilla's language files, which are loaded only in the tests on GitHub. Here a stand-in changes every word.
    STAND_IN = '''onmessage = ({ data: m }) => { const ok = m.do === 'languages' ? { from: ['de', 'en'], to: ['de', 'en'] } : m.do === 'guess' ? { language: 'de' }
        : m.do === 'translate' ? { out: m.items.map(i => ({ id: i.id, parts: i.parts.map(p => p.replace(/\\p{L}+/gu, w => 'EN' + w.length)) })) } : {}; postMessage({ id: m.id, ok }) }'''
    with sync_playwright() as p:
        b = p.chromium.launch(args=['--no-proxy-server', '--remote-debugging-port=9334'])
        page = b.new_page(viewport={'width': 1200, 'height': 780})
        page.on('pageerror', lambda e: check('no errors in the interface', False, e))
        page.add_init_script('window.sent = []; if (window === top) window.haulTest = { postMessage: m => { sent.push(m); if (m.do === "cookies") setTimeout(() => fromNative({ ev: "cookies", id: m.id, list: [{ name: "a", value: "b", domain: "127.0.0.1", path: "/" }] }), 20);'
                             'if (m.do === "run") inPage(m.code).then(r => fromNative({ ev: "ran", id: m.id, list: r == null ? [] : [r] })); if (m.do === "shot") inShot().then(r => fromNative({ ev: "shot", id: m.id, data: r })) } }')
        inside = b.new_page(viewport={'width': 800, 'height': 600})  # stands for the web page in the window
        inside.goto(f'http://127.0.0.1:{port}/empty')
        tabs_ = json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:9334/json'))
        wire, turn = connect(next(x for x in tabs_ if x['url'].endswith('/empty'))['webSocketDebuggerUrl'], max_size=None, proxy=None), [0]

        def dev(method, **params):  # Playwright can't be asked from inside its own callback
            turn[0] += 1
            wire.send(json.dumps({'id': turn[0], 'method': method, 'params': params}))
            while (m := json.loads(wire.recv(timeout=15))).get('id') != turn[0]:
                pass
            return m.get('result', {})
        page.expose_function('inPage', lambda code: dev('Runtime.evaluate', expression=code, returnByValue=True).get('result', {}).get('value'))
        page.expose_function('inShot', lambda: 'data:image/png;base64,' + dev('Page.captureScreenshot', format='png')['data'])
        page.route('**/tr/worker.js', lambda r: r.fulfill(content_type='text/javascript', body=STAND_IN))
        page.goto(f'http://127.0.0.1:{info["port"]}/browser#key={info["token"]}')
        page.wait_for_selector('#tiles button')
        last = lambda do: page.evaluate('d => sent.filter(m => m.do === d).at(-1)', do)
        event = lambda **m: page.evaluate('m => fromNative(m)', m)
        text = lambda: page.inner_text('body')
        check('start page with your bookmark', 'Mine' in page.inner_text('#tiles'), text())
        check('the key is gone from the address', info['token'] not in page.url, page.url)
        page.screenshot(path=str(ROOT / 'home.png'))
        for typed, wanted in (('example.com', 'https://example.com'), ('two words', 'https://duckduckgo.com/?q=two%20words'), ('http://a.de/x', 'https://a.de/x'), ('what?', 'https://duckduckgo.com/?q=what%3F'), ('192.168.1.5:80/a', 'http://192.168.1.5:80/a')):
            page.fill('#address', typed)
            page.press('#address', 'Enter')
            check(f'address: {typed}', last('go')['url'] == wanted, last('go'))
        t = last('go')['tab']
        here = f'http://127.0.0.1:{port}/watch'
        event(ev='start', tab=t)
        event(ev='page', tab=t, url=here, title='A film', loading=False, back=True, forward=False)
        check('the page is shown below the bar', last('place')['tab'] == t and last('place')['top'] >= 88 and last('place')['right'] == 0, last('place'))
        event(ev='found', tab=t, url=f'http://127.0.0.1:{port}/film.m3u8', type='application/vnd.apple.mpegurl', size=100, ref=here)
        event(ev='found', tab=t, url=f'http://127.0.0.1:{port}/seg-1.ts', type='video/mp2t', size=999999, ref=here)
        event(ev='found', tab=t, url=f'http://127.0.0.1:{port}/ding.mp3', type='audio/mpeg', size=2000, ref=here)
        page.click('#get')
        sheet = page.frame_locator('iframe')
        sheet.locator('.pick button', has_text='720p').wait_for(timeout=30000)
        check('the versions appear next to the page', last('place')['right'] == 390 and '180p' in sheet.locator('.pick').inner_text(), sheet.locator('body').inner_text())
        check('named after the page', 'A film' in sheet.locator('h2').first.inner_text() or 'A film' in sheet.locator('body').inner_text(), sheet.locator('body').inner_text())
        page.wait_for_timeout(400)
        page.screenshot(path=str(ROOT / 'versions.png'))
        sheet.locator('.pick button', has_text='180p').click()
        sheet.locator('#add .foot .main').click()
        page.wait_for_selector('.job')
        j = api('state?quiet')['jobs'][0]
        check('downloads what you chose', j['opts']['res'] == 180 and j['opts']['referer'] == here and j['title'] == 'A film', j)
        page.screenshot(path=str(ROOT / 'loads.png'))
        # the one video you are watching, among several on the page
        inside.goto(f'http://127.0.0.1:{port}/player')
        inside.wait_for_function("document.querySelector('#film').currentTime > .5")
        player = f'http://127.0.0.1:{port}/player'
        event(ev='start', tab=t)
        event(ev='page', tab=t, url=player, title='(2) A long film | Site', loading=False)
        for name, size in (('two', 900000), ('one', 700000), ('one', 700000), ('advert', 400000)):
            event(ev='found', tab=t, url=f'http://127.0.0.1:{port}/{name}.webm' if name != 'advert' else 'https://imasdk.googleapis.com/ads/x.mp4', type='video/webm', size=size, ref=player)
        page.click('#get')
        sheet = page.frame_locator('iframe')
        sheet.locator('#add .foot .main').wait_for(timeout=30000)
        page.wait_for_timeout(1200)
        words = sheet.locator('body').inner_text()
        page.screenshot(path=str(ROOT / 'one.png'))
        check('shows the video you watch, with name and length', 'A long film' in words and '0:40' in words and 'x.mp4' not in words, words)
        check('and its picture', sheet.locator('.found img').evaluate('n => n.naturalWidth') > 100, words)
        sheet.locator('#add .foot .main').click()
        page.wait_for_selector('.job')
        end = time.time() + 40
        while time.time() < end and api('state?quiet')['jobs'][0]['status'] not in ('done', 'error'):
            time.sleep(0.3)
        j = api('state?quiet')['jobs'][0]
        check('the saved file is that video', j['status'] == 'done' and Path(j['path']).read_bytes() == (MEDIA / 'one.webm').read_bytes(), j)

        # translating: text that is there, that comes later, and on a page that forbids it
        inside.goto(f'http://127.0.0.1:{port}/deutsch')
        event(ev='start', tab=t)
        event(ev='page', tab=t, url=f'http://127.0.0.1:{port}/deutsch', title='Guten Tag', loading=False)
        page.wait_for_timeout(600)
        check('a page in another language: the button hints at it', 'hint' in page.get_attribute('#words', 'class'), page.get_attribute('#words', 'class'))
        page.click('#words')
        try:
            inside.wait_for_function("document.querySelector('h1').textContent === 'EN10'", timeout=15000)
        except Exception as e:
            print(e)
        inside.wait_for_timeout(700)
        got = inside.evaluate("[document.querySelector('#a').innerHTML, document.querySelector('button').textContent, document.querySelector('input').placeholder, document.querySelector('code').textContent, document.title]")
        check('translates a page that forbids it, with its bold words', got == ['EN3 EN3 EN3 <b>EN5</b> EN4.', 'EN6', 'EN5 EN4', 'nicht anfassen', 'EN5 EN3'], got)
        inside.evaluate("document.querySelector('#more').innerHTML = '<p>Neuer Text beim Rollen</p>'")
        inside.wait_for_timeout(2500)
        check('and what comes while you scroll', inside.inner_text('#more') == 'EN5 EN4 EN4 EN6', inside.inner_text('#more'))
        page.screenshot(path=str(ROOT / 'words.png'))
        page.click('text=Show original')
        inside.wait_for_timeout(500)
        got = inside.evaluate("[document.querySelector('#a').innerHTML, document.querySelector('#more').innerText, document.querySelector('input').placeholder, document.title]")
        check('and gives the original back', got == ['Das ist ein <b>guter</b> Satz.', 'Neuer Text beim Rollen', 'Suche hier', 'Guten Tag'], got)
        event(ev='page', tab=t, url=here, title='A film', loading=False)
        page.click('#star')
        page.click('#more')
        page.wait_for_timeout(200)
        page.screenshot(path=str(ROOT / 'menu.png'))
        page.click('text=History')
        check('history', 'A film' in page.inner_text('#in'), page.inner_text('#in'))
        page.click('#sideclose')
        page.keyboard.press('Control+f')
        page.fill('#strip2 input', 'abc')
        check('find in the page', last('find')['text'] == 'abc', last('find'))
        page.keyboard.press('Escape')
        page.keyboard.press('Control+Shift+N')
        page.fill('#address', 'private.example')
        page.press('#address', 'Enter')
        check('private tab', last('open')['priv'] is True, last('open'))
        p2 = last('open')['tab']
        event(ev='page', tab=p2, url='https://private.example/', title='Private thing', loading=False)
        page.wait_for_timeout(1700)
        kept = json.dumps(api('shelf'))
        check('a private tab leaves nothing behind', 'private.example' not in kept and '/watch' in kept, kept)
        event(ev='opened', tab='n1', **{'from': t}, url='https://pop.example/')
        check('a window that a page opens becomes a tab', page.locator('.tab').count() == 3 and last('place')['tab'] == 'n1', text())
        event(ev='closed', tab='n1')
        event(ev='file', tab=t, url=f'http://127.0.0.1:{port}/paper.pdf', name='paper.pdf', size=5000)
        page.frame_locator('iframe').locator('h2', has_text='paper.pdf').wait_for(timeout=15000)
        check('a file goes to Haul', True)
        page.click('#sideclose')
        event(ev='fail', tab=page.evaluate('cur.id'), text='No connection')
        check('a page that fails says so', 'did not open' in text() and last('place')['tab'] == '', text())
        api('settings', {'vpn_only': True})
        page.wait_for_selector('text=Your VPN is off')
        check('without the VPN every page is hidden', last('place')['tab'] == '' and last('net')['ok'] is False, last('place'))
        page.screenshot(path=str(ROOT / 'vpn.png'))
        api('settings', {'vpn_only': False})
        page.wait_for_timeout(1500)
        check('and comes back', 'VPN is off' not in text())
        # locks
        api('password', {'what': 'history', 'new': 'nur ich'})
        api('lock', {'history': True})
        page.wait_for_timeout(1500)
        page.keyboard.press('Control+h')
        page.wait_for_timeout(400)
        check('the history asks for its password', 'A film' not in page.inner_text('#in') and page.locator('#in input[type=password]').count() == 1, page.inner_text('#in'))
        page.screenshot(path=str(ROOT / 'history-lock.png'))
        page.fill('#in input[type=password]', 'falsch')
        page.keyboard.press('Enter')
        page.wait_for_timeout(1200)
        check('a wrong one does not open it', 'A film' not in page.inner_text('#in'), page.inner_text('#in'))
        page.fill('#in input[type=password]', 'nur ich')
        page.keyboard.press('Enter')
        page.wait_for_timeout(1500)
        check('the right one does', 'A film' in page.inner_text('#in'), page.inner_text('#in'))
        page.click('#sideclose')
        api('password', {'what': 'app', 'new': 'geheim'})
        api('lock', {})
        page.wait_for_selector('#lock:not([hidden])')
        page.wait_for_timeout(400)
        check('locked: no page is shown', last('place')['tab'] == '', last('place'))
        page.screenshot(path=str(ROOT / 'lock.png'))
        page.fill('#pass', 'geheim')
        page.keyboard.press('Enter')
        page.wait_for_selector('#lock[hidden]', state='attached')
        check('and it opens again', True)
        api('password', {'what': 'app', 'old': 'geheim', 'new': ''})
        api('password', {'what': 'history', 'old': 'nur ich', 'new': ''})
        page.reload()
        page.wait_for_selector('.tab')
        page.wait_for_timeout(500)
        check('your tabs are back', 'A film' in page.inner_text('#tabs') and 'Private' not in page.inner_text('#tabs'), page.inner_text('#tabs'))
        other = b.new_context().new_page()
        other.goto(f'http://127.0.0.1:{info["port"]}/browser')
        other.wait_for_timeout(500)
        check('nobody else can open it', 'Only Haul itself' in other.inner_text('body'))
        b.close()
haul.kill()
print('pictures in', ROOT)
print(f'{len(bad)} failed' if bad else 'Everything passed')
os._exit(bool(bad))
