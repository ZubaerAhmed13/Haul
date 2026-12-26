"""The test website for Haul's browser on Mac and Windows, and what a good result looks like."""
import json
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
    '/popup': b'<title>Pop</title><script>window.open("/player"); setTimeout(() => window.open("/player"), 500)</script>',
    '/ads': b'<title>Ads</title><script>const say = x => document.title = "Ads " + x</script><script src="https://securepubads.doubleclick.net/tag/js/gpt.js" onload="say(\'loaded\')" onerror="say(\'blocked\')"></script>',
    '/who': b'<title>...</title><script>document.title = "Cookie: " + document.cookie</script>',
    '/calls': b'<title>...</title><script>document.title = "Calls: " + typeof RTCPeerConnection + typeof webkitRTCPeerConnection</script>',
}


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        seen.append((time.time(), self.path))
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

    def log_message(self, *a):
        pass


def own_address():
    """The address of this computer in its network. Systems treat 127.0.0.1 specially, so it would prove nothing about the gate."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(('1.1.1.1', 53))
        return s.getsockname()[0]


site = ThreadingHTTPServer(('0.0.0.0', 0), Site)
threading.Thread(target=site.serve_forever, daemon=True).start()
base = f'http://{own_address()}:{site.server_address[1]}'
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
