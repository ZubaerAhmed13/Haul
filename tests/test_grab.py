"""The page watcher in a real browser (needs playwright): fetch, XHR, players and embedded frames."""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

HOOK = (Path(__file__).resolve().parent.parent / 'app/grab.js').read_text()
FAKE = 'window.webkit = {messageHandlers: {found: {postMessage: m => console.log("FOUND " + JSON.stringify(m))}}};'
PAGE = '''<title>My page</title><iframe src="https://player.example/embed"></iframe><video src="/plain/movie?id=7" muted></video>
<script>fetch("/api/list.json"); fetch("https://cdn.example/a/master.m3u8?t=1").then(r => r.text()).then(t => window.ok = t)</script>'''
FRAME = '''<script>const x = new XMLHttpRequest(); x.open("GET", "/stream/abc"); x.send();
for (const n of [1, 2, 3]) fetch("/a/seg-" + n + ".m4s"); fetch("/a/segment1.ts"); fetch("/v/init.mp4")</script>'''


def answer(route):
    u = route.request.url
    kind, body = ('text/html', PAGE) if u == 'https://site.example/' else ('text/html', FRAME) if u.endswith('/embed') else \
        ('application/vnd.apple.mpegurl', '#EXTM3U') if 'master' in u or 'stream/abc' in u else ('application/json', '{}')
    route.fulfill(status=200, content_type=kind, body=body, headers={'Access-Control-Allow-Origin': '*'})


with sync_playwright() as p:
    page = p.chromium.launch().new_page()
    found = []
    page.on('console', lambda m: found.append(json.loads(m.text[6:])) if m.text.startswith('FOUND ') else None)
    page.add_init_script(FAKE + HOOK)
    page.route('**/*', answer)
    page.goto('https://site.example/')
    page.wait_for_timeout(1500)
    got = {(f['url'], f['kind'], f['ref']) for f in found}
    assert got == {('https://cdn.example/a/master.m3u8?t=1', 'm3u8', 'https://site.example/'),
                   ('https://player.example/stream/abc', 'm3u8', 'https://player.example/embed'),
                   ('https://site.example/plain/movie?id=7', 'video', 'https://site.example/')}, got
    assert page.evaluate('window.ok') == '#EXTM3U', 'the page itself must keep working'
print('Page watcher finds streams, players and embedded frames, and ignores fragments')
