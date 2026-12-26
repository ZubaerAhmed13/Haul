"""Attacks Haul the way a hostile website, a curious internet provider or another program would.
Needs administrator rights, for an address that looks like the internet but stays on this computer."""
import http.client
import http.server
import json
import os
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

PY, HERE = sys.argv[1], Path(__file__).resolve().parent
APP = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else HERE.parent / 'app' / 'app.py'
ROOT = Path(tempfile.mkdtemp(prefix='haul sec '))
DATA, OUT = ROOT / 'data', ROOT / 'out'
DATA.mkdir()
WEB = '203.0.113.5'  # an address reserved for examples: nobody on the internet has it
WIN, MAC = os.name == 'nt', sys.platform == 'darwin'
LOOP = 'Loopback Pseudo-Interface 1'


def address(on):
    subprocess.run(['netsh', 'interface', 'ipv4', *(['add', 'address', LOOP, WEB, '255.255.255.255'] if on else ['delete', 'address', LOOP, WEB])] if WIN else
                   ['sudo', 'ifconfig', 'lo0', *(['alias', WEB, '255.255.255.255'] if on else ['-alias', WEB])] if MAC else
                   ['ip', 'addr', 'add' if on else 'del', WEB + '/32', 'dev', 'lo'], capture_output=True)
    for _ in range(40 if on else 0):  # Windows takes a moment
        try:
            return socket.create_server((WEB, 0)).close()
        except OSError:
            time.sleep(0.5)


address(True)
FFMPEG = shutil.which('ffmpeg') or subprocess.run([PY, '-s', '-c', 'import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())'], capture_output=True, text=True).stdout.strip()
bad = []


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else info, flush=True)
    bad.extend([] if good else [name])


subprocess.run([FFMPEG, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:d=4', '-f', 'lavfi', '-i', 'sine=440:d=4', '-shortest',
                '-c:v', 'libx264', '-c:a', 'aac', 'clip.mp4'], cwd=ROOT, check=True)
subprocess.run([FFMPEG, '-v', 'error', '-y', '-i', 'clip.mp4', '-c', 'copy', '-hls_time', '2', 'good.m3u8'], cwd=ROOT, check=True)
subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'k.pem', '-out', 'c.pem', '-days', '30', '-subj',
                '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1'], cwd=ROOT, check=True, capture_output=True)
web_seen, router_seen, names_seen, tor_seen = [], [], [], []


class Quiet(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def send(self, code, kind, body, **more):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        for k, v in more.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


class Web(Quiet):
    def do_GET(self):
        path = self.path.split('?')[0]
        web_seen.append((self.client_address[0], self.headers.get('Host', '').split(':')[0], path, self.headers.get('Cookie')))
        if path == '/to-router':
            return self.send(302, 'text/plain', b'', Location=f'http://127.0.0.1:{ROUTER}/reboot')
        if path == '/to-router-number':
            return self.send(302, 'text/plain', b'', Location=f'http://2130706433:{ROUTER}/reboot')
        if path == '/to-other':
            return self.send(302, 'text/plain', b'', Location=f'http://other.test:{PORT}/clip.mp4')
        if path == '/bad.m3u8':
            return self.send(200, 'application/vnd.apple.mpegurl', f'#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\nhttp://127.0.0.1:{ROUTER}/reboot.ts\n#EXT-X-ENDLIST\n'.encode())
        if path == '/page':
            return self.send(200, 'text/html', f'<title>Page</title><video src="/clip.mp4"></video><img src="http://127.0.0.1:{ROUTER}/x.jpg">'.encode())
        f = ROOT / path.strip('/')
        if not f.is_file():
            return self.send(404, 'text/plain', b'')
        data, r = f.read_bytes(), re.match(r'bytes=(\d+)-(\d*)', self.headers.get('Range') or '')
        kind = {'.mp4': 'video/mp4', '.m3u8': 'application/vnd.apple.mpegurl'}.get(f.suffix, 'video/mp2t')
        if not r:
            return self.send(200, kind, data)
        a, b = int(r[1]), min(int(r[2] or len(data) - 1), len(data) - 1)
        self.send(206, kind, data[a:b + 1], **{'Content-Range': f'bytes {a}-{b}/{len(data)}'})


class Router(Quiet):
    def do_GET(self):
        router_seen.append(self.path)
        self.send(200, 'text/plain', b'rebooting')


ADDRESSES = {'site.test': WEB, 'other.test': WEB, 'rebind.test': '127.0.0.1', 'intranet.test': '192.168.1.1'}


class Names(Quiet):
    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)['name'][0]
        names_seen.append((self.client_address[0], q))
        ip = ADDRESSES.get(q)
        self.send(200, 'application/dns-json', json.dumps({'Status': 0 if ip else 3, 'Answer': [{'type': 1, 'data': ip}] if ip else []}).encode())


def serve(host, handler, tls=False):
    s = http.server.ThreadingHTTPServer((host, 0), handler)
    if tls:
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        c.load_cert_chain(ROOT / 'c.pem', ROOT / 'k.pem')
        s.socket = c.wrap_socket(s.socket, server_side=True)
    s.handle_error = lambda *a: None
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s.server_address[1]


PORT, ROUTER, DOH = serve(WEB, Web), serve('127.0.0.1', Router), serve('127.0.0.1', Names, True)


def tor(sock):
    """A stand-in for Tor that writes down what it is asked for."""
    try:
        n = sock.recv(2)[1]
        ways = sock.recv(n)
        user = b''
        if 2 in ways:
            sock.sendall(b'\x05\x02')
            size = sock.recv(2)[1]
            user = sock.recv(size)
            user += b':' + sock.recv(sock.recv(1)[0])
            sock.sendall(b'\x01\x00')
        else:
            sock.sendall(b'\x05\x00')
        head = sock.recv(4)
        if len(head) < 4:
            return
        kind = head[3]
        host = sock.recv(sock.recv(1)[0]).decode() if kind == 3 else socket.inet_ntoa(sock.recv(4))
        port = struct.unpack('>H', sock.recv(2))[0]
        tor_seen.append((kind, host, user.decode()))
        out = socket.create_connection((ADDRESSES.get(host, host), port))
        sock.sendall(b'\x05\x00\x00\x01\0\0\0\0\0\0')

        def pump(a, b):
            try:
                while d := a.recv(65536):
                    b.sendall(d)
                b.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        threading.Thread(target=pump, args=(out, sock), daemon=True).start()
        pump(sock, out)
    except (OSError, IndexError):
        pass


def open_tor():
    s = socket.create_server(('127.0.0.1', TOR))

    def loop():
        while True:
            try:
                c = s.accept()[0]
            except OSError:
                return
            threading.Thread(target=tor, args=(c,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return s


with socket.create_server(('127.0.0.1', 0)) as s:
    TOR = s.getsockname()[1]
tunnel = ROOT / 'tunnel'
clean = {k: v for k, v in os.environ.items() if not k.lower().endswith('_proxy')}
ENV = {**clean, 'HAUL_DATA': str(DATA), 'HAUL_NO_WINDOW': '1', 'HAUL_TEST_TUNNEL': str(tunnel), 'HAUL_TEST_DOH': f'127.0.0.1:{DOH}',
       'HAUL_TEST_CA': str(ROOT / 'c.pem'), 'HAUL_TEST_TOR': str(TOR)}
(DATA / 'settings.json').write_text(json.dumps({'folder': str(OUT), 'auto_update': False}))
STRACE = shutil.which('strace') if sys.platform == 'linux' else None  # Git for Windows has another program of that name
trace = ROOT / 'trace'
proc = subprocess.Popen([*([STRACE, '-f', '-qq', '-e', 'trace=connect,sendto,sendmmsg', '-o', str(trace)] if STRACE else []), PY, '-s', str(APP)],
                        env=ENV, stderr=subprocess.DEVNULL, start_new_session=not WIN)
for _ in range(100):
    time.sleep(0.2)
    if (DATA / 'port.json').exists():
        break
if not (DATA / 'port.json').exists():
    sys.exit(f'Haul did not start ({proc.poll()}): ' + ((DATA / 'haul.log').read_text(errors='replace') if (DATA / 'haul.log').exists() else 'no log'))
info = json.loads((DATA / 'port.json').read_text())
P, KEY = info['port'], info['token']
time.sleep(1)


def raw(method, path, headers=None, body=None, host=None):
    """(status, text), or (None, '') if Haul hung up without a word."""
    c = http.client.HTTPConnection('127.0.0.1', P, timeout=30)
    try:
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        c.putheader('Host', host or f'127.0.0.1:{P}')
        for k, v in (headers or {}).items():
            c.putheader(k, v)
        data = json.dumps(body).encode() if body is not None else b''
        c.putheader('Content-Length', str(len(data)))
        c.endheaders(data)
        r = c.getresponse()
        return r.status, r.read().decode('utf-8', 'replace')
    except (http.client.HTTPException, OSError):
        return None, ''
    finally:
        c.close()


def api(path, body=None, key=KEY):
    code, text = raw('GET' if body is None else 'POST', '/api/' + path, {'X-Token': key}, body)
    return {**json.loads(text or '{}'), 'http': code}


def job(i):
    return next(j for j in api('state')['jobs'] if j['id'] == i)


def add(url, **item):
    api('add', {'items': [{'url': url, 'title': '', **item}], 'opts': {}})
    return api('state')['jobs'][0]['id']


def wait(i, limit=60):
    end = time.time() + limit
    while time.time() < end:
        j = job(i)
        if j['status'] in ('done', 'error', 'waiting'):
            return j
        time.sleep(0.2)
    return job(i)


def content(f):
    try:
        return f.read_bytes()
    except FileNotFoundError:  # a log that Haul has just sealed
        return b''


EXT = {'Origin': 'chrome-extension://ebekhdcnjblfknhcegemlhbiigjjiege', 'X-Haul-Extension': 'Chrome 1.2.0'}
SILENT = (None, '')
try:
    print('-- a website you visit, or another program')
    code, page = raw('GET', '/')
    check('the page itself holds no key', code == 200 and KEY not in page and 'TOKEN = \'\'' in page)
    for name, h in {'from another website': {'Sec-Fetch-Site': 'cross-site'}, 'with another origin': {'Origin': 'https://evil.example'},
                    'from another port': {'Origin': 'http://127.0.0.1:3000', 'Sec-Fetch-Site': 'same-site'}, 'from a sandbox': {'Origin': 'null'},
                    'from another extension': {'Origin': 'chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'}}.items():
        got = [raw('GET', '/ping', h), raw('POST', '/pair', h, {}), raw('POST', '/api/add', {**h, 'X-Token': KEY}, {}), raw('OPTIONS', '/api/add', h)]
        check('no answer at all ' + name, all(g == SILENT for g in got), got)
    check('no answer to a rebound name', raw('GET', '/ping', host=f'evil.example:{P}') == SILENT == raw('GET', '/', host='evil.example'))
    check('no key, no list', raw('GET', '/api/state')[0] == 404 and raw('GET', '/api/state', {'X-Token': 'x'})[0] == 404 and raw('GET', '/api/state', {'X-Token': 'é'})[0] == 404)
    check('no pairing without being the extension', raw('POST', '/pair', {}, {})[0] == 403)
    check('a wrong ticket opens nothing', raw('POST', '/open', {}, {'ticket': 'None'})[0] == 403 and raw('POST', '/open', {}, {})[0] == 403)
    ticket = api('ticket', {})['ticket']
    first, second = raw('POST', '/open', {}, {'ticket': ticket}), raw('POST', '/open', {}, {'ticket': ticket})
    check('a ticket works once', first[0] == 200 and KEY in first[1] and second[0] == 403, (first, second))
    if os.name == 'posix':
        modes = [(f.name, oct(f.stat().st_mode & 0o777)) for f in (DATA, DATA / 'port.json') if f.stat().st_mode & 0o077]
        check('other users cannot read the key', not modes, modes)

    print('-- the browser extension has a small key')
    code, text = raw('POST', '/pair', EXT, {})
    small = json.loads(text)['token']
    check('it gets its own key', code == 200 and small != KEY)
    check('the old extension still connects, also only with the small key', raw('GET', '/', {'X-Haul-Extension': 'Chrome 1.1.0'})[1] == f"TOKEN = '{small}'")
    denied = {p: api(p, {}, small)['http'] for p in ('settings', 'job', 'all', 'quit', 'update', 'haul', 'ticket', 'pick-folder', 'torrents', 'probe', 'after', 'torrent-file', 'shelf', 'browse', 'signin', 'signout')}
    denied['read shelf'] = raw('GET', '/api/shelf', {'X-Token': small})[0] if raw('GET', '/api/shelf', {'X-Token': small})[0] != 404 else 403
    check('it cannot change or control anything', set(denied.values()) == {403}, denied)
    tunnel.write_text('127.0.0.2')
    time.sleep(1.5)
    api('settings', {'vpn_only': True})
    own = add(f'http://site.test:{PORT}/clip.mp4?private')
    api('add', {'items': [{'url': f'http://site.test:{PORT}/clip.mp4?browser'}], 'opts': {}}, small)
    seen = api('state', key=small)
    check('it sees only its own downloads', [j['url'][-8:] for j in seen['jobs']] == ['?browser'] and str(OUT) not in json.dumps(seen), seen)
    mine = seen['jobs'][0]['id']
    check('it cannot control other downloads', all(api('control', {'id': own, 'action': a}, small)['http'] == 400 for a in ('pause', 'resume', 'remove', 'reveal')))
    check('nor do more than pause, continue, cancel and show', all(api('control', {'id': mine, 'action': a}, small)['http'] == 400 for a in ('delete', 'open', 'link', 'log', 'hash', 'limit', 'unpack', 'front')))
    sly = {'fmt': "137/../../x", 'lang': "en]/b[height>1", 'name': '../../../evil\n', 'res': 720}
    api('add', {'items': [{'url': f'http://site.test:{PORT}/clip.mp4?sly', 'torrent': '/etc/passwd'}], 'opts': sly}, small)
    j = next(j for j in api('state')['jobs'] if j['url'].endswith('?sly'))
    check('odd version numbers and languages are dropped', 'fmt' not in j['opts'] and 'lang' not in j['opts'], j['opts'])
    j = wait(j['id'])
    check('a file name cannot leave the folder', j['status'] == 'done' and Path(j['path']).resolve().parent == Path(OUT).resolve(), j)
    before = len(router_seen)
    look = api('versions', {'url': f'http://127.0.0.1:{ROUTER}/reboot', 'ref': f'http://site.test:{PORT}/page'}, small)
    check('looking up versions cannot reach your home network for a website', len(router_seen) == before and 'error' in look, (look, router_seen))
    check('it cannot add a sign-in to others', api('cookies', {'id': own, 'cookies': []}, small)['http'] == 400)

    print('-- inside the VPN')
    j = wait(own)
    check('download by name works', j['status'] == 'done', j)
    check('the name was looked up inside the VPN', names_seen and {n[0] for n in names_seen} == {'127.0.0.2'}, names_seen)
    check('all connections left from the VPN', {w[0] for w in web_seen} == {'127.0.0.2'}, web_seen)
    check('the finished file does not say where it came from', j.get('path') and b'site.test' not in Path(j['path']).read_bytes())
    j = wait(add(f'http://site.test:{PORT}/good.m3u8'))
    check('stream by name works', j['status'] == 'done', j)
    check('and does not say it either', j.get('path') and b'site.test' not in Path(j['path']).read_bytes())
    j = wait(add(f'http://unknown.test:{PORT}/clip.mp4'))
    check('an unknown name fails instead of asking the provider', j['status'] != 'done' and ('127.0.0.2', 'unknown.test') in names_seen, j)

    print('-- a website that points into your home network')
    api('settings', {'vpn_only': False})
    site = f'http://{WEB}:{PORT}'
    for name, url in {'redirect': '/to-router', 'redirect with a number': '/to-router-number', 'stream': '/bad.m3u8'}.items():
        j = wait(add(site + url))
        check(f'{name} to the router is stopped', j['status'] != 'done' and not router_seen, (router_seen, j))
    check('and explained', wait(add(site + '/to-router'))['error']['code'] == 'local', j)
    j = wait(add(f'http://127.0.0.1:{ROUTER}/reboot', ref=site + '/page'))
    check('a video link in a page cannot do it either', j['status'] != 'done' and not router_seen, j)
    api('settings', {'vpn_only': True})
    time.sleep(1)
    for host in ('rebind.test', 'intranet.test'):
        j = wait(add(f'http://{host}:{ROUTER}/reboot'))
        check(f'a name that hides a home address is stopped ({host})', j['status'] != 'done' and not router_seen, j)
    j = wait(add(f'http://127.0.0.1:{ROUTER}/reboot'))
    check('an address you type yourself works', j['status'] == 'done' and router_seen, j)

    print('-- the part that imitates a browser')
    probe = f'''
import sys, json; sys.path.insert(0, {str(APP.parent)!r}); import worker, guard
bind, proxy, urls = json.loads(sys.argv[1])
worker.GUARD = guard.Guard(bind, proxy); worker.GUARD.install()
y = worker.load_ytdlp()
from yt_dlp.networking import Request; from yt_dlp.networking.impersonate import ImpersonateTarget
for u in urls:
    o = {{'quiet': True, 'source_address': bind, 'proxy': proxy or None}}
    try:
        with y.YoutubeDL(o) as d: r = d.urlopen(Request(u, headers={{'Cookie': 'secret=1'}}, extensions={{'impersonate': ImpersonateTarget('chrome')}})); print('OK', r.status, len(r.read()))
    except Exception as e: print('NO', repr(e)[:200])
'''

    def imitate(bind, proxy, *urls):
        r = subprocess.run([PY, '-s', '-c', probe, json.dumps([bind, proxy, urls])], env=ENV, capture_output=True, text=True)
        return [x for x in r.stderr.splitlines() if x[:3] in ('OK ', 'NO ')] or [r.stderr[-900:]]  # the worker keeps stdout for itself
    router_seen.clear()
    web_seen.clear()
    names_seen.clear()
    got = imitate('127.0.0.2', '', f'http://site.test:{PORT}/clip.mp4', f'http://site.test:{PORT}/to-other', f'http://site.test:{PORT}/to-router', f'http://rebind.test:{ROUTER}/x')
    check('works through the VPN, also when sent on', [g[:2] for g in got] == ['OK', 'OK', 'NO', 'NO'], got)
    check('names and connections stay inside', {n[0] for n in names_seen} == {w[0] for w in web_seen} == {'127.0.0.2'}, (names_seen, web_seen))
    check('cannot be sent to the router', not router_seen, router_seen)
    check('a sign-in is not passed to another site', not [w for w in web_seen if w[1] == 'other.test' and w[3]] and [w for w in web_seen if w[1] == 'site.test' and w[3]], web_seen)

    print('-- Tor')
    api('settings', {'vpn_only': False, 'tor': True})
    time.sleep(1.5)
    web_seen.clear()
    names_seen.clear()
    a = add(f'http://site.test:{PORT}/clip.mp4?tor1')
    time.sleep(2)
    check('waits until Tor is open', job(a)['status'] == 'queued' and not web_seen)
    check('does not look at links before', 'Tor' in api('probe', {'url': site + '/page'}).get('error', '') and not web_seen)
    door = open_tor()
    b = add(f'http://site.test:{PORT}/good.m3u8?tor2')
    ja, jb = wait(a), wait(b)
    check('downloads through Tor', ja['status'] == jb['status'] == 'done', (ja, jb))
    p = api('probe', {'url': f'http://site.test:{PORT}/page'})
    check('looks at pages through Tor', 'error' not in p, p)
    real = [t for t in tor_seen if t[1]]
    check('Tor looks up every name', real and all(t[0] == 3 for t in real) and not names_seen, (real, names_seen))
    check('every download has its own route', len({t[2] for t in real}) >= 3 and all(t[2] for t in real), real)
    check('nothing reached the site except through Tor', web_seen and len({t for t in real}) >= 3 and not [w for w in web_seen if w[0] == '127.0.0.2'], web_seen)
    got = imitate(None, f'socks5h://haul:x@127.0.0.1:{TOR}', f'http://site.test:{PORT}/clip.mp4')
    check('the browser imitation uses it too', got and got[0].startswith('OK') and tor_seen[-1] == (3, 'site.test', 'haul:x'), (got, tor_seen[-1]))
    direct = subprocess.run([PY, '-s', '-c', f'''
import sys; sys.path.insert(0, {str(APP.parent)!r}); import guard, socket, urllib.request
guard.Guard(None, 'socks5h://a:b@127.0.0.1:{TOR}').install()
for f in (lambda: socket.create_connection(('{WEB}', {PORT}), 3), lambda: socket.getaddrinfo('site.test', 80), lambda: urllib.request.urlopen('http://{WEB}:{PORT}/direct', timeout=3)):
    try: f(); print('LEAK')
    except OSError as e: print('PROXY_BYPASS' in str(e))
'''], env=ENV, capture_output=True, text=True).stdout.split()
    check('nothing can go around Tor', direct == ['True'] * 3, direct)
    door.close()
    api('settings', {'tor': False})

    print('-- passwords')
    LIMITED = json.loads(raw('POST', '/pair', EXT, {})[1])['token']
    made = raw('POST', '/api/made', {'X-Token': LIMITED, 'X-Name': 'x.txt'}, {})[0]
    check('the extension cannot save files of its own', made == 403, made)
    got = api('made', {'a': 1})
    name = Path(got['path'])
    check('a file that a page made is saved', name.read_text() == '{"a": 1}' and name.parent == OUT, got)
    c = http.client.HTTPConnection('127.0.0.1', P, timeout=30)
    c.request('POST', '/api/made', b'x', {'X-Token': KEY, 'X-Name': urllib.parse.quote('../../a\u202egpj.exe')})
    got = json.loads(c.getresponse().read())
    check('its name cannot leave the folder or hide what it is', Path(got['path']).parent == OUT and got['name'] == 'agpj.exe', got)
    api('shelf', {'visits': [{'url': 'https://seen.example/x', 'title': 'Seen', 'at': 1}]})
    check('too short a password is refused', api('password', {'what': 'app', 'new': 'abc'})['http'] == 400)
    check('a password can be set', api('password', {'what': 'app', 'new': 'correct horse'})['http'] == 200 and api('password', {'what': 'history', 'new': 'second one'})['http'] == 200)
    check('the extension cannot unlock or set one', raw('POST', '/api/unlock', {'X-Token': LIMITED}, {'password': 'correct horse'})[0] == 403 == raw('POST', '/api/password', {'X-Token': LIMITED}, {'what': 'app', 'old': 'correct horse', 'new': ''})[0])
    api('lock', {'history': True})
    k = api('shelf')
    check('the history has a lock of its own', k['history_locked'] and k['history'] == [] and api('state')['jobs'], k)
    check('the password of Haul does not open it', api('unlock', {'history': True, 'password': 'correct horse'})['http'] == 400)
    api('unlock', {'history': True, 'password': 'second one'})
    check('its own does', [h['title'] for h in api('shelf')['history']] == ['Seen'], api('shelf'))
    api('lock', {})
    s = api('state')
    check('locked: the list is empty', s['locked'] and s['jobs'] == [] and set(s['settings']) == {'theme', 'vpn_only', 'tor'}, s)
    tried = {p: api(p, {} if m else None)['http'] for p, m in (('shelf', 0), ('shelf', 1), ('add', 1), ('settings', 1), ('probe', 1), ('job', 1), ('signout', 1), ('made', 1), ('password', 1), ('tr/records', 0))}
    check('locked: nothing else answers', set(tried.values()) <= {423, 404}, tried)
    check('locked: not for the extension either', raw('GET', '/api/state', {'X-Token': LIMITED})[0] == 423 == raw('POST', '/api/add', {'X-Token': LIMITED}, {})[0])
    first = [api('unlock', {'password': f'guess {n}'}) for n in range(7)]
    check('guessing gets slower and slower', all(x['http'] == 400 for x in first) and 'Too many' not in first[0]['error'] and 'Too many' in first[-1]['error'], first)
    check('and then even the right one must wait', api('unlock', {'password': 'correct horse'})['http'] == 400)
    time.sleep(12)
    check('the right one opens it', api('unlock', {'password': 'correct horse'})['http'] == 200 and api('state')['jobs'], api('state').get('locked'))
    check('the old password is needed to change it', api('password', {'what': 'app', 'old': 'no', 'new': ''})['http'] == 400)
    check('and it can be taken away', api('password', {'what': 'app', 'old': 'correct horse', 'new': ''})['http'] == 200 == api('password', {'what': 'history', 'old': 'second one', 'new': ''})['http'] and not api('state')['password'], api('state').get('password'))

    print('-- what is saved')
    (DATA / 'cookies.txt').write_text('# Netscape HTTP Cookie File\n.instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tTOPSECRET\n')
    check('a sign-in is recognised', api('state')['signed'] == ['instagram.com'])
    files = [f for f in DATA.rglob('*') if f.is_file()]
    check('and is nowhere in readable form', not [f for f in files if b'TOPSECRET' in content(f)] and (DATA / 'cookies.enc').exists())
    sealed = bytearray((DATA / 'cookies.enc').read_bytes())
    sealed[-1] ^= 1
    (DATA / 'cookies.enc').write_bytes(sealed)
    check('a changed one is refused', api('state')['signed'] == [])
    if not WIN:
        fake = ROOT / 'security'
        fake.write_text(f'''#!{sys.executable}
import sys, os
f = {str(ROOT / 'keychain')!r}
open({str(ROOT / 'args')!r}, 'a').write(' '.join(sys.argv) + chr(10))
if sys.argv[1] == '-i': open(f, 'w').write(sys.stdin.read().split(' -w ')[1].strip())
elif os.path.exists({str(ROOT / 'locked')!r}): sys.exit(36)
elif os.path.exists(f): print(open(f).read())
else: sys.exit(44)
''')
        fake.chmod(0o755)
        keychain = [PY, '-s', '-c', f'''
import sys, pathlib; sys.path.insert(0, {str(APP.parent)!r}); import vault
d = pathlib.Path({str(ROOT)!r}); v = vault.Vault(d)
try:
    if sys.argv[1] == 'save': v.save(d / 'x.enc', 'hello')
    print(vault.Vault(d).load(d / 'x.enc'), (d / 'key.bin').exists())
except vault.Locked as e: print('Locked', e)
''']
        env = {**ENV, 'HAUL_TEST_SECURITY': str(fake)}
        out = subprocess.run([*keychain, 'save'], env=env, capture_output=True, text=True)
        key = (ROOT / 'keychain').read_text()
        check('on a Mac the key is only in the keychain', out.stdout == 'hello False\n' and len(key) == 64 and key not in (ROOT / 'args').read_text(), out)
        (ROOT / 'locked').touch()
        out = subprocess.run([*keychain, 'load'], env=env, capture_output=True, text=True).stdout
        check('a locked keychain stays locked', out.startswith('Locked') and (ROOT / 'keychain').read_text() == key, out)
finally:
    proc.terminate()
    time.sleep(1.5)
    if not WIN:
        try:
            os.killpg(proc.pid, 9)  # strace does not pass on the request to end
        except (ProcessLookupError, PermissionError):  # already gone; macOS says it the second way
            pass
    address(False)
if STRACE:
    question = lambda text: [x for x in text.splitlines() if re.search(r'send(to|mmsg)\(', x) and re.search(r'site|unknown|other|rebind', x)
                             and r'"\5\1\0\3' not in x and '"GET ' not in x]  # that is the question to Tor, where it belongs
    control = subprocess.run([STRACE, '-f', '-qq', '-e', 'trace=sendto,sendmmsg', PY, '-c', 'import socket; socket.getaddrinfo("site.test", 80)'], capture_output=True, text=True)
    check('(the watcher does notice an ordinary lookup)', question(control.stderr), control.stderr[-600:])
    sent = question(trace.read_text(errors='replace'))
    check('the system never saw a website name being looked up', not sent, sent[:3])
else:
    print('(strace is missing, so the system itself was not watched)')
print(f'{len(bad)} failed' if bad else 'Everything passed')
sys.exit(bool(bad))
