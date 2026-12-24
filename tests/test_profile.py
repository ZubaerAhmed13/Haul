"""Whole profiles, tried on a pretend site. Run with the Python inside Haul."""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else str(ROOT / 'app'))
os.environ['NO_PROXY'] = os.environ['no_proxy'] = '127.0.0.1'
asked = []


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        asked.append(self.path)
        busy = self.path.startswith('/busy')
        self.send_response(429 if busy else 200)
        self.end_headers()
        self.wfile.write(b'\xff\xd8\xff' + self.path.encode())

    def log_message(self, *a):
        pass


server = HTTPServer(('127.0.0.1', 0), Site)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f'http://127.0.0.1:{server.server_address[1]}'

import worker  # noqa: E402
from gallery_dl import extractor  # noqa: E402
from gallery_dl.extractor.common import Extractor, Message  # noqa: E402


class Posts(Extractor):
    category, subcategory, root = 'instagram', 'posts', base
    pattern = r'https://pretend\.example/(\w+)/posts'
    posts = 5

    def items(self):
        for n in range(self.posts, 0, -1):
            data = {'username': 'anna', 'post_shortcode': f'P{n}', 'date': datetime.datetime(2026, 1, n), 'description': 'Hi'}
            yield Message.Directory, '', data
            for i, ext in enumerate(('jpg', 'mp4')):
                yield Message.Url, f'{base}/{n}-{i}.{ext}', {**data, 'extension': ext}


class User(Extractor):
    category, subcategory, root = 'instagram', 'user', base
    pattern = r'https://pretend\.example/(\w+)/?$'

    def items(self):
        yield Message.Queue, 'https://pretend.example/anna/posts', {'_extractor': Posts}


for cls in (Posts, User):
    extractor.add(cls)
tmp = Path(tempfile.mkdtemp())
for d in ('data/thumbs', 'tmp', 'out'):
    (tmp / d).mkdir(parents=True)
events = []
worker.emit = lambda ev, **data: events.append((ev, data))


def go(**opts):
    events.clear()
    asked.clear()
    worker.download({'url': 'https://pretend.example/anna/', 'kind': 'profile', 'opts': {'mode': 'video', **opts},
                     'settings': {'folder': str(tmp / 'out')}, 'data': str(tmp / 'data'), 'tmp': str(tmp / 'tmp')})
    done = dict(events)['done']
    return done, sorted(p.name for p in Path(done['path']).iterdir())


done, files = go(newest=2)
assert files == ['anna 2026-01-04 P4.jpg', 'anna 2026-01-04 P4.mp4', 'anna 2026-01-05 P5.jpg', 'anna 2026-01-05 P5.mp4'], files
assert Path(done['path']).name == 'Instagram anna' and done['count'] == 4
done, files = go()
assert len(files) == 10 and done['count'] == 6 and done['known'] == 4, done
done, files = go()
assert done['count'] == 0 and not [a for a in asked if a.endswith('mp4')], 'loaded something again'
Posts.posts = 6
done, files = go(want='photos')
assert done['count'] == 1 and 'anna 2026-01-06 P6.jpg' in files and 'anna 2026-01-06 P6.mp4' not in files, files
base_ok, base = base, base + '/busy'
Posts.posts = 7
try:
    go()
    raise SystemExit('a busy site must stop the download')
except Exception as e:
    assert worker.explain(e)['code'] == 'busy', repr(e)
print('Profiles: newest first, limits, skipping known files, only photos, stopping when the site is busy')
