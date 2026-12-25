"""Instagram posts that Haul's browser on Android has opened: reading the page, then the engine without asking Instagram.

Usage: python tests/test_post.py <python that runs Haul>   (needs playwright; Instagram itself is not contacted)
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PY, APP = sys.argv[1], Path(__file__).resolve().parent.parent / 'app'
ROOT = Path(tempfile.mkdtemp())
bad = []


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else str(info)[:900], flush=True)
    bad.extend([] if good else [name])


for h in (720, 360):
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc=size={h * 9 // 16 // 2 * 2}x{h}:rate=25:duration=4', '-f', 'lavfi', '-i', 'sine=duration=4',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', f'v{h}.mp4'], cwd=ROOT, check=True)
subprocess.run(['ffmpeg', '-v', 'error', '-i', 'v360.mp4', '-frames:v', '1', 'p.jpg'], cwd=ROOT, check=True)


class Site(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(ROOT), **k)

    def log_message(self, *a):
        pass


server = ThreadingHTTPServer(('127.0.0.1', 0), Site)
threading.Thread(target=server.serve_forever, daemon=True).start()
B = f'http://127.0.0.1:{server.server_address[1]}'
versions = [{'type': 101, 'width': h * 9 // 16, 'height': h, 'url': f'{B}/v{h}.mp4'} for h in (720, 360)]
picture = {'candidates': [{'width': 200, 'height': 360, 'url': f'{B}/p.jpg'}]}
reel = {'pk': '123', 'caption': {'text': 'A <b>good</b> day\nsecond line'}, 'user': {'username': 'someone', 'full_name': 'Some One', 'secret': 'x'}, 'video_versions': versions, 'image_versions2': picture,
        'has_audio': True, 'video_duration': 4.0}
other = {**reel, 'code': 'OTHER', 'video_versions': [{'type': 1, 'width': 1, 'height': 1, 'url': 'http://wrong/'}]}
album = {'pk': '5', 'code': 'ALBUM', 'user': {'username': 'someone'}, 'caption': {'text': 'Trip'}, 'carousel_media': [{'image_versions2': picture}, {'video_versions': versions, 'image_versions2': picture}]}


def wrap(post):
    deep = {'require': [['ScheduledServerJS', 'handle', None, [{'__bbox': {'require': [['RelayPrefetchedStreamCache', 'next', [], ['x', {'__bbox': {'result': {'data': post}}}]]]}}]]]}
    return f'<script type="application/json" data-sjs>{json.dumps(deep).replace("<", chr(92) + "u003c")}</script>'


pages = {
    'reel': wrap({'more': [other]}) + wrap({'xig_polaris_media': {'code': 'REEL', 'if_not_gated_logged_out': reel}}),
    'signed': wrap({'xdt_api__v1__media__shortcode__web_info': {'items': [{**reel, 'code': 'REEL'}]}}),
    'gated': wrap({'more': [other]}) + wrap({'xig_polaris_media': {'code': 'REEL', 'if_not_gated_logged_out': None}}),
    'tidy': wrap({'xig_polaris_media': {'if_not_gated_logged_out': reel}}) + '<script>document.currentScript.previousSibling.remove()</script>',
    'album': wrap({'xig_polaris_media': {'code': 'ALBUM', 'if_not_gated_logged_out': album}}),
}
for k, v in pages.items():
    (ROOT / f'{k}.html').write_text('<!doctype html><title>x</title>' + v)
script = (APP / 'post.js').read_text().split('*/', 1)[1].strip()
got = {}
from playwright.sync_api import sync_playwright  # noqa: E402
with sync_playwright() as p:
    page = p.chromium.launch().new_page()
    for k in pages:
        page.goto(f'{B}/{k}.html')
        for _ in range(8):
            got[k] = page.evaluate(f'({script})({json.dumps("ALBUM" if k == "album" else "REEL")})')
            if got[k]:
                break
            page.wait_for_timeout(200)
good = lambda k: got[k] and json.loads(got[k])['video_versions'][0]['url'].endswith('/v720.mp4')
check('reads a public reel without a sign-in', good('reel'), got['reel'])
check('and one with a sign-in', good('signed'), got['signed'])
check('never takes the video of another post', got['gated'] is None, got['gated'])
check('asks for the page again if it was tidied up', good('tidy'), got['tidy'])
check('takes only what is needed', 'secret' not in got['reel'], got['reel'])
check('reads an album', got['album'] and len(json.loads(got['album'])['carousel_media']) == 2, got['album'])


def engine(task, url, post, **opts):
    (ROOT / 'tmp').mkdir(exist_ok=True)
    (ROOT / 'out').mkdir(exist_ok=True)
    spec = {'task': task, 'url': url, 'page': post, 'kind': opts.pop('kind', 'video'), 'opts': {'mode': 'video', 'res': 0, 'audio': 'mp3', 'container': 'mp4', 'subs': '', **opts}, 'cookies': '', 'data': str(ROOT), 'bind': None,
            'settings': {'folder': str(ROOT / 'out'), 'proxy': '', 'connections': 4, 'browser': '', 'cover': False, 'sort': False}, 'ffmpeg': None, 'tmp': str(ROOT / 'tmp'), 'folder': str(ROOT / 'out'), 'rate': 0, 'id': 'x', 'local_test': True}
    code = f'''
import sys, json
sys.path.insert(0, {str(APP)!r})
import worker
spec = json.loads(sys.stdin.read())
try: worker.{task}(spec)
except Exception as e: worker.emit("error", **worker.explain(e))
'''
    env = {**os.environ, 'NO_PROXY': '127.0.0.1', 'no_proxy': '127.0.0.1'}
    out = subprocess.run([PY, '-c', code], input=json.dumps(spec), capture_output=True, text=True, timeout=120, env=env)
    lines = [json.loads(x) for x in out.stdout.splitlines() if x.startswith('{')]
    return (lines[-1] if lines else {'ev': 'nothing'}), out.stderr[-1500:]


R = 'https://www.instagram.com/reel/REEL/'
r, log = engine('probe', R, got['reel'])
check('the engine lists every resolution', [q['res'] for q in r.get('qualities', [])] in ([405, 202], [404, 202]), (r, log))
check('with who made it', r.get('by') == 'Some One' and r.get('duration') == 4.0, r)
r, log = engine('download', R, got['reel'], res=202)
size = lambda f: subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,height', '-of', 'csv=p=0', f], capture_output=True, text=True).stdout.split()
check('and downloads the one you choose, with sound', r.get('ev') == 'done' and {'video,360', 'audio'} <= set(size(r['path'])), (r, log))
r, log = engine('probe', 'https://www.instagram.com/p/ALBUM/', got['album'])
check('an album shows its pictures and videos', r.get('kind') == 'gallery' and [e['video'] for e in r['entries']] == [False, True], (r, log))
r, log = engine('download', 'https://www.instagram.com/p/ALBUM/', got['album'], kind='gallery')
files = sorted(f.suffix for f in (ROOT / 'out').rglob('*') if f.is_file() and 'ALBUM' in f.name)
check('and saves them', files == ['.jpg', '.mp4'], (files, r, log))
code = "import sys; sys.path.insert(0, %r); import worker; e = worker.explain; print(e(Exception('ERROR: [Instagram] X: Unable to download webpage: HTTP Error 429: Too Many Requests'))['code'], e(Exception('ERROR: [youtube] X: HTTP Error 429: Too Many Requests'))['code'])" % str(APP)
out = subprocess.run([PY, "-c", code], capture_output=True, text=True).stderr.split()  # the engine keeps its normal output for itself
check('Instagram\'s "too many requests" leads to the sign-in, that of others does not', out == ['login', 'busy'], out)
print(f'{len(bad)} failed' if bad else 'Everything passed')
os._exit(bool(bad))
