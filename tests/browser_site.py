"""The test website for Haul's browser on Mac and Windows, and what a good result looks like."""
import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

seen = []
MASTER = b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\na.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=300000,RESOLUTION=320x180\nb.m3u8\n'
PAGES = {
    '/': b'<title>Page</title><style>body{font:20px sans-serif;margin:40px;background:#fff7e6}iframe{width:640px;height:300px;border:1px solid #999}</style><h1>A website with a video</h1><p>This is a test page.</p><iframe src="/player"></iframe>',
    '/player': b'<title>Player</title><video src="/film.mp4" muted></video><script>fetch("/live/master.m3u8")</script>',
    # The film you watch stands among a copy, an advert and a small one. On /outer it is in a player from another website.
    '/watch': b'<title>(1) My film</title><body style="margin:0"><video id=film src="/film.mp4" muted autoplay loop playsinline style="width:640px;height:360px"></video><video src="/advert.mp4" muted playsinline style="width:160px"></video><script>fetch("/film.mp4?copy");fetch("/live/master.m3u8")</script>',
    '/outer': b'<title>Outer page</title><body style="margin:0"><h1>Text</h1><iframe src="%OTHER%/watch" style="width:660px;height:380px;border:0"></iframe>',
    '/deutsch': '''<html lang=de translate=no><head><meta charset=utf-8><meta name=google content=notranslate><title>Das Wetter</title></head><body class=notranslate style="margin:20px;font:18px sans-serif">
        <h1>Guten Morgen</h1><p id=a>Das Wetter ist heute <b>sehr gut</b>, und die Kinder spielen im Garten.</p><p>Ich trinke jeden Morgen eine Tasse Kaffee und lese die Zeitung.</p><canvas id=pic width=640 height=110></canvas><div id=more></div>
        <video muted playsinline style="width:200px" src="/film.mp4"><track kind=subtitles srclang=de src="/sub.vtt" default></video>
        <script>const c = pic.getContext('2d'); c.fillStyle = '#fff'; c.fillRect(0, 0, 640, 110); c.fillStyle = '#111'; c.font = '44px Arial, sans-serif'; c.fillText('Das Haus ist sehr alt', 20, 70)</script>'''.encode(),
    '/popup': b'<title>Pop</title><script>window.open("/player"); setTimeout(() => window.open("/player"), 500)</script>',
    '/ads': b'<title>Ads</title><script>const say = x => document.title = "Ads " + x</script><script src="https://securepubads.doubleclick.net/tag/js/gpt.js" onload="say(\'loaded\')" onerror="say(\'blocked\')"></script>',
    '/who': b'<title>...</title><script>document.title = "Cookie: " + document.cookie</script>',
    '/calls': b'<title>...</title><script>document.title = "Calls: " + typeof RTCPeerConnection + typeof webkitRTCPeerConnection</script>',
}


HERE = Path(__file__).resolve().parent


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        seen.append((time.time(), self.path))
        name = self.path.split('?')[0]
        if name == '/sub.vtt':
            return self.give('text/vtt', 'WEBVTT\n\n00:00.000 --> 00:39.000\nWo ist der Bahnhof?\n'.encode())
        if (name == '/film.mp4' and '/player' not in (self.headers.get('Referer') or '')) or name == '/advert.mp4':
            return self.give('video/mp4', (HERE / name[1:]).read_bytes())
        kind, body = ('text/html', PAGES[self.path]) if self.path in PAGES else ('application/vnd.apple.mpegurl', MASTER) if self.path.endswith('.m3u8') else ('video/mp4', b'\0' * 300_000)
        if self.path == '/favicon.ico':
            return self.send_error(404)
        self.send_response(200)
        if self.path == '/file':
            self.send_header('Content-Disposition', 'attachment; filename="report.zip"')
        if self.path == '/':
            self.send_header('Set-Cookie', 'member=yes; Path=/; Max-Age=3600')
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def give(self, kind, data):
        r = re.match(r'bytes=(\d+)-(\d*)', self.headers.get('Range') or '')
        a, b = (int(r[1]), min(int(r[2] or len(data) - 1), len(data) - 1)) if r else (0, len(data) - 1)
        self.send_response(206 if r else 200)
        self.send_header('Content-Type', kind)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(b - a + 1))
        if r:
            self.send_header('Content-Range', f'bytes {a}-{b}/{len(data)}')
        self.end_headers()
        try:
            self.wfile.write(data[a:b + 1])
        except OSError:
            pass

    def log_message(self, *a):
        pass


def own_address():
    """The address of this computer in its network. Systems treat 127.0.0.1 specially, so it would prove nothing about the gate."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(('1.1.1.1', 53))
        return s.getsockname()[0]


site, other = ThreadingHTTPServer(('0.0.0.0', 0), Site), ThreadingHTTPServer(('0.0.0.0', 0), Site)
for x in (site, other):
    threading.Thread(target=x.serve_forever, daemon=True).start()
base = f'http://{own_address()}:{site.server_address[1]}'
PAGES['/outer'] = PAGES['/outer'].replace(b'%OTHER%', f'http://{own_address()}:{other.server_address[1]}'.encode())
script = (Path(__file__).resolve().parent / 'browser_script.js').read_text(encoding='utf-8').replace('%SITE%', base)


def picture(path, name):
    """A small copy in the log, because files of a test run are hard to get at."""
    import base64
    print('PICTURE', name, base64.b64encode(Path(path).read_bytes()).decode())


def judge(text):
    """Prints every check and returns the failed ones."""
    got = json.loads(text) if text.startswith('{') else {'error': text}
    print(base, json.dumps(got, indent=1))
    bad = []

    def check(name, good):
        print('PASS' if good else 'FAIL', name, flush=True)
        bad.extend([] if good else [name])

    check('browser: no errors', 'error' not in got)
    check('browser: opens a page through the gate', got.get('opened'))
    check('browser: finds the videos of an embedded player', {f['kind'] for f in got.get('found', [])} >= {'m3u8', 'file'} and all(f['ref'].endswith('/player') for f in got['found']))
    check('browser: shows the real versions', '720p' in str(got.get('versions')) and '180p' in str(got.get('versions')))
    check('browser: downloads the one you choose', (got.get('job') or {}).get('res') == 180 and got['job']['ref'].endswith('/player'))
    check('browser: passes on the sign-in of the page', 'member=yes' in got.get('cookies', []))
    one, two = got.get('one') or {}, got.get('two') or {}
    check('browser: shows the one video you watch, with name, length and picture', 'My film' in str(one.get('text')) and '0:40' in str(one.get('text')) and one.get('picture', 0) > 100 and 'advert' not in str(one.get('text')))
    check('browser: also inside a player of another website', 'Outer page' in str(two.get('text')) and '0:40' in str(two.get('text')))
    saved = got.get('saved') or {}
    check('browser: the saved file is exactly that video', saved.get('status') == 'done' and Path(saved['path']).read_bytes() == (HERE / 'film.mp4').read_bytes())
    tr = got.get('words') or {}
    check('browser: translates a page that forbids it', 'orning' in str(tr.get('page')) and 'weather' in str(tr.get('page')).lower() and 'coffee' in str(tr.get('page')).lower())
    check('browser: and what comes later', 'cat' in str(tr.get('later')).lower())
    check('browser: and the text in pictures', 'house' in str(tr.get('picture')).lower() and 'old' in str(tr.get('picture')).lower())
    check('browser: and the subtitles', 'station' in str(tr.get('subtitle')).lower())
    check('browser: and gives the original back', 'Guten Morgen' in str(tr.get('back')) and 'Bahnhof' in str(tr.get('back')))
    check('browser: hands files to Haul', got.get('file') == 'report.zip')
    check('browser: no pop-ups', got.get('popups') == 0)
    check('browser: blocks ads', got.get('ads') == 'Ads blocked')
    check('browser: a private tab is unknown to the site', got.get('private') == 'Cookie: ' or got.get('private') == 'Cookie:')
    check('browser: a normal tab is not', 'member=yes' in str(got.get('normal')))
    check('browser: tabs in the title bar take a real click', got.get('press', True))
    check('browser: tabs on the side make room', got.get('aside') == 224)
    check('browser: forgets one site when asked', str(got.get('forgot')).startswith('Cookie'))
    check('browser: says when a page does not open', got.get('fail'))
    check('browser: no video calls', got.get('calls') == 'Calls: undefinedundefined')
    check('browser: without the VPN nothing is shown', got.get('stopped') and 'VPN is off' in str(got.get('blocked')))
    cut = got.get('outside_cut') or ['?']
    check('browser: a real website opens, but not without the VPN, also not in a private tab', got.get('outside') and 'Example' not in str(cut[0]) and cut[-1] and cut[0] != '?')
    check('browser: comes back with it', got.get('back'))
    around = [t for t, path in seen if path in ('/calls', '/who') and got.get('t1', 0) < t * 1000 < got.get('t2', 0)]
    check('browser: while it is cut off, nothing reaches the website', got.get('t2') and not around)
    return bad
