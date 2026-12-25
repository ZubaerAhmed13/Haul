"""Opens Haul.app, checks its window, lets its browser find a video, then quits it."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

app, shot = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
shot.parent.mkdir(exist_ok=True)
data = Path(tempfile.mkdtemp())
PLAYER = b'''<title>Player</title><video src="/film.mp4" muted></video><script>fetch("/live/master.m3u8")</script>'''


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        kind, body = {'/': ('text/html', b'<title>Page</title><iframe src="/player"></iframe>'), '/player': ('text/html', PLAYER),
                      '/live/master.m3u8': ('application/vnd.apple.mpegurl', b'#EXTM3U')}.get(self.path, ('video/mp4', b'\0' * 500))
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


site = ThreadingHTTPServer(('127.0.0.1', 0), Site)
threading.Thread(target=site.serve_forever, daemon=True).start()
found = data / 'found.json'
env = {**os.environ, 'HAUL_DATA': str(data), 'HAUL_SNAPSHOT': str(shot), 'HAUL_TEST_OUT': str(found),
       'HAUL_TEST_PAGE': f'http://127.0.0.1:{site.server_address[1]}/'}
p = subprocess.Popen([str(app / 'Contents/MacOS/Haul')], env=env)
for _ in range(120):
    time.sleep(0.5)
    if (shot.exists() and found.exists()) or p.poll() is not None:
        break
log = data / 'haul.log'
print(log.read_text() if log.exists() else 'no log')
assert p.poll() is None, 'The app closed by itself'
assert shot.exists() and shot.stat().st_size > 20_000, 'The window stayed empty'
assert found.exists(), 'The browser test gave no answer'
seen = json.loads(found.read_text())
print('Browser found:', seen)
assert {f['kind'] for f in seen} >= {'m3u8', 'mp4'} and all(f['ref'].endswith('/player') for f in seen), 'The browser missed a video'
info = json.loads((data / 'port.json').read_text())
port = info['port']


def api(path, body=None):
    return json.load(urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{port}/api/{path}', body, {'X-Token': info['token']}), timeout=10))


api('offer', b'{"url": "https://example.com/"}')
time.sleep(4)
assert api('state')['offer'] is None, 'The window has no key: it did not fetch what was offered to it'
p.terminate()
p.wait(20)
time.sleep(3)
try:
    urllib.request.urlopen(f'http://127.0.0.1:{port}/ping', timeout=2)
    sys.exit('The download part kept running after the app closed')
except OSError:
    print('The window works and closing it stops everything')
