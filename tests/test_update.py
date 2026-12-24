"""Haul replaces itself: a pretend GitHub, a pretend Haul.app, and stand-ins for Apple's tools (macOS and Linux only).

Usage: python tests/test_update.py <python that runs Haul>"""
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PY = sys.argv[1]
REPO = Path(__file__).resolve().parent.parent
ROOT = Path(tempfile.mkdtemp(prefix='haul up '))
state = {'release': None, 'files': {}}
bad = []


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else info, flush=True)
    bad.extend([] if good else [name])


class GitHub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps(state['release']).encode() if self.path == '/latest' and state['release'] else state['files'].get(self.path)
        self.send_response(200 if body else 404)
        self.end_headers()
        self.wfile.write(body or b'{}')


web = ThreadingHTTPServer(('127.0.0.1', 0), GitHub)
threading.Thread(target=web.serve_forever, daemon=True).start()
B = f'http://127.0.0.1:{web.server_address[1]}'

tools = ROOT / 'tools'
tools.mkdir()
SCRIPTS = {
    'hdiutil': 'if [ "$1" = attach ]; then for a in "$@"; do :; done; while [ "$1" != -mountpoint ]; do shift; done; tar -xf "$a" -C "$2"; fi',
    'ditto': 'cp -R "$1" "$2"',
    'codesign': '[ ! -e "$LOG.unsigned" ]',
    'open': 'echo "$1" >> "$LOG"',
}
for name, text in SCRIPTS.items():
    (tools / name).write_text(f'#!/bin/bash\nLOG="{ROOT}/opened"\n{text}\n')
    (tools / name).chmod(0o755)


def make_app(folder, version):
    app = folder / 'Haul.app'
    shutil.copytree(REPO / 'app', app / 'Contents/Resources/app', ignore=shutil.ignore_patterns('__pycache__'))
    (app / 'Contents/Resources/app/VERSION').write_text(version + '\n')
    (app / 'Contents/Resources/app/packaged').touch()
    with open(app / 'Contents/Info.plist', 'wb') as f:
        plistlib.dump({'CFBundleIdentifier': 'io.github.zubaerahmed13.haul', 'CFBundleShortVersionString': version}, f)
    return app


def publish(version, inside=None, damage=False, name='Haul-Mac-Apple-silicon.dmg', **more):
    made = Path(tempfile.mkdtemp(dir=ROOT))
    make_app(made, inside or version)
    pack = ROOT / 'pack.tar'
    subprocess.run(['tar', '-cf', str(pack), '-C', str(made), 'Haul.app'], check=True)
    data = pack.read_bytes()
    path = f'/{version}/{name}'
    state['files'][path] = data[:-1] + b'!' if damage else data
    state['release'] = {'tag_name': 'v' + version, 'assets': [{'name': name, 'state': 'uploaded', 'size': len(data), 'browser_download_url': B + path,
                        'digest': 'sha256:' + hashlib.sha256(data).hexdigest()}], **more}


apps, data = ROOT / 'Applications', ROOT / 'data'
apps.mkdir()
data.mkdir()
(data / 'settings.json').write_text(json.dumps({'folder': str(ROOT / 'out'), 'auto_update': False}))
app = make_app(apps, '1.3.0')
env = {**os.environ, 'HAUL_DATA': str(data), 'HAUL_NO_WINDOW': '1', 'HAUL_TEST_UPDATES': B + '/latest', 'HAUL_TEST_AS': 'mac',
       'PATH': f'{tools}:{os.environ["PATH"]}', 'PYTHONDONTWRITEBYTECODE': '1', 'NO_PROXY': '127.0.0.1', 'no_proxy': '127.0.0.1',
       'HAUL_TEST_TUNNEL': str(ROOT / 'none')}
go = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def boot():
    global proc, url, token
    proc = subprocess.Popen([PY, str(app / 'Contents/Resources/app/app.py')], env=env)
    for _ in range(100):
        time.sleep(0.2)
        try:
            url = 'http://127.0.0.1:%d' % json.loads((data / 'port.json').read_text())['port']
            token = json.loads((data / 'port.json').read_text())['token']
            return
        except (OSError, ValueError):
            pass
    sys.exit('Haul did not start')


def api(path, body=None):
    try:
        return json.load(go(urllib.request.Request(url + '/api/' + path, None if body is None else json.dumps(body).encode(), {'X-Token': token}), timeout=30))
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def look():
    r = api('haul', {})
    while (s := api('state'))['engine']['busy']:
        time.sleep(0.1)
    return r, s


def version():
    return (app / 'Contents/Resources/app/VERSION').read_text().strip()


def refuse(word):
    api('haul', {'install': True})
    while (s := api('state'))['engine']['busy']:
        time.sleep(0.1)
    return word in s['engine']['message'] and version() == '1.3.0' and proc.poll() is None, s['engine']['message']


boot()
check('private page is explained', 'public' in look()[1]['engine']['message'], api('state')['engine'])
publish('1.3.0')
check('same version is no update', not look()[1]['newer'] and 'newest' in api('state')['engine']['message'])
publish('1.2.9')
check('older version is no update', not look()[1]['newer'])
publish('1.4.0', prerelease=True)
check('trial version is no update', not look()[1]['newer'])
publish('1.4.0', name='Something-else.dmg')
check('waits until the files are there', not look()[1]['newer'])
publish('1.4.0')
state['release']['assets'][0]['browser_download_url'] = 'https://evil.example/Haul.dmg'
check('ignores files from elsewhere', not look()[1]['newer'])
publish('1.4.0', damage=True)
look()
check('refuses a changed file', *refuse('not the published one'))
publish('1.4.0', inside='1.1.0')
look()
check('refuses a wrong app inside', *refuse('damaged'))
publish('1.4.0')
look()
(ROOT / 'opened.unsigned').touch()
check('refuses a broken seal', *refuse('damaged'))
(ROOT / 'opened.unsigned').unlink()

publish('1.10.0')
check('finds a new version', look()[1]['newer'] == '1.10.0', api('state')['newer'])
api('add', {'items': [{'url': 'http://127.0.0.1:1/later'}], 'opts': {'start_at': time.time() + 9999}})
api('haul', {'install': True})
try:
    proc.wait(30)
except subprocess.TimeoutExpired:
    pass
check('closes for the update', proc.poll() is not None, api('state')['engine'] if proc.poll() is None else '')
time.sleep(2)
check('new version is in place and opened', version() == '1.10.0' and (ROOT / 'opened').read_text().strip().endswith('Haul.app'))
check('old version is kept for now', (data / 'update/Haul-old.app').exists())
boot()
s = api('state')
check('says so after the restart', s['news'] == 'Haul was updated to 1.10.0.' and s['version'] == '1.10.0', s['news'])
check('the list is still there', len(s['jobs']) == 1)
check('cleans up once it runs', not (data / 'update').exists())

# the app cannot be moved: everything stays as it was
publish('1.11.0')
look()
(tools / 'mv').write_text('#!/bin/bash\nexit 1\n')
(tools / 'mv').chmod(0o755)
api('haul', {'install': True})
proc.wait(30)
time.sleep(2)
(tools / 'mv').unlink()
boot()
s = api('state')
check('if macOS refuses, the old one stays and says what to do', version() == '1.10.0' and 'yourself' in s['news'], s['news'])
check('and the new one is ready by hand', (data / 'update/Haul.app').exists())
proc.kill()
print(f'{len(bad)} failed' if bad else 'Everything passed')
sys.exit(bool(bad))
