"""The phone layout in a real browser with a pretend Android around it.

Usage: python3 tests/test_phone_ui.py <python that runs Haul> <folder for pictures>"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
PY, SHOTS = sys.argv[1], Path(sys.argv[2])
SHOTS.mkdir(exist_ok=True)
R = Path(tempfile.mkdtemp())
D, M = R / 'data', R / 'media'
D.mkdir()
M.mkdir()
bad = []


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else info, flush=True)
    bad.extend([] if good else [name])


with zipfile.ZipFile(M / 'Holiday-photos.zip', 'w') as z:
    z.writestr('a/b.txt', 'x' * 9000)
FILM = 'A-film-with-a-rather-long-name-that-needs-more-than-one-line-on-a-phone.mkv'
(M / FILM).write_bytes(os.urandom(150_000_000))
subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=1280x720:d=4', '-c:v', 'libx264', str(M / 'clip.mp4')], check=True)
(D / 'settings.json').write_text(json.dumps({'folder': str(R / 'out'), 'auto_update': False, 'limit': 3_000_000}))
srv = subprocess.Popen([sys.executable, str(HERE / 'server.py'), str(M)])
env = {**os.environ, 'HAUL_DATA': str(D), 'HAUL_NO_WINDOW': '1', 'HAUL_ANDROID': '1', 'HAUL_TUNNEL': str(R / 'tunnel'), 'NO_PROXY': '127.0.0.1', 'no_proxy': '127.0.0.1'}
p = subprocess.Popen([PY, '-s', str(HERE.parent / 'app/app.py')], env=env)
for _ in range(60):
    time.sleep(0.25)
    if (D / 'port.json').exists():
        break
i = json.loads((D / 'port.json').read_text())
base = f"http://127.0.0.1:{i['port']}"
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
B = 'http://127.0.0.1:8099'
STUB = '''window.sent = []; window.HaulAndroid = { post: t => { sent.push(JSON.parse(t)) }, clipboard: () => window.clip || '' }'''


def api(path, b=None):
    return json.load(op.open(urllib.request.Request(base + '/api/' + path, None if b is None else json.dumps(b).encode(), {'X-Token': i['token']}), timeout=130))


def add(*urls, **o):
    api('add', {'items': [{'url': u, **o} for u in urls], 'opts': {}})


try:
    with sync_playwright() as pw:
        b = pw.chromium.launch(args=['--no-sandbox'])
        dark = b.new_context(viewport={'width': 390, 'height': 800}, device_scale_factor=2, has_touch=True, is_mobile=True, color_scheme='dark')
        c = b.new_context(viewport={'width': 390, 'height': 800}, device_scale_factor=2, has_touch=True, is_mobile=True)
        errs = []

        def page(ctx):
            g = ctx.new_page()
            g.add_init_script(STUB)
            g.on('pageerror', lambda e: errs.append(str(e)))
            g.on('dialog', lambda d: d.accept())
            g.goto(f"{base}/#key={i['token']}")
            g.wait_for_timeout(1200)
            return g

        def shot(g, name):
            g.wait_for_timeout(350)
            g.screenshot(path=SHOTS / f'{name}.png')

        def row(text):
            return g.locator('#list tr', has_text=text)

        def hold(where):
            box = where.bounding_box()
            g.mouse.move(box['x'] + 120, box['y'] + 25)
            g.mouse.down()
            g.wait_for_timeout(600)
            g.mouse.up()
        g = page(c)
        shot(g, '1-empty')
        check('the empty page explains sharing', 'tap Share' in g.inner_text('#empty'))
        g.evaluate(f"window.clip = '{B}/fast/clip.mp4'")
        g.tap('#fab')
        g.tap('#paste')
        g.wait_for_selector('#panel .foot .main', timeout=30000)
        shot(g, '2-add')
        g.tap('#panel .foot .main')
        g.wait_for_timeout(500)
        add(f'{B}/fast/Holiday-photos.zip', f'{B}/missing/nothing.bin')
        g.wait_for_timeout(5000)
        g.wait_for_timeout(1500)
        add(f'{B}/fast/{FILM}')
        g.wait_for_timeout(4000)
        shot(g, '3-list')
        wide = g.evaluate('document.documentElement.scrollWidth')
        check('nothing sticks out at the side', wide == 390, wide)
        small = g.evaluate("[...document.querySelectorAll('button')].filter(b => b.offsetParent && b.offsetHeight < 40).map(b => b.textContent)")
        check('all buttons are large enough for a finger', not small, small)
        row('clip').tap()
        g.wait_for_timeout(600)
        check('a tap opens a finished file', any(m['action'] == 'open' and m['path'].endswith('clip.mp4') for m in g.evaluate('sent')), g.evaluate('sent'))
        row('film-with').locator('.go2').tap()
        g.wait_for_timeout(1500)
        check('the round button pauses', next(j for j in api('state')['jobs'] if 'film-with' in j['title'])['status'] == 'paused')
        row('film-with').tap()
        shot(g, '4-details')
        check('details come from below with all actions', g.is_visible('#acts') and 'Continue' in g.inner_text('#acts'), g.inner_text('#info'))
        check('back closes them', g.evaluate('haulBack()') is True and not g.is_visible('#info'))
        row('film-with').locator('.go2').tap()
        row('clip').locator('.go2').tap()
        g.wait_for_timeout(300)
        g.locator('#acts button', has_text='Share').tap()
        check('sharing a file', any(m['action'] == 'share' for m in g.evaluate('sent')))
        hold(row('clip'))
        row('Holiday').tap()
        g.wait_for_timeout(200)
        shot(g, '5-select')
        check('a long press starts selecting', g.inner_text('#p-count') == '2' and not g.is_visible('#bar'), g.inner_text('#p-count'))
        g.evaluate('haulBack()')
        check('back ends selecting', g.is_visible('#bar'))
        g.tap('#b-menu')
        shot(g, '6-menu')
        g.locator('#side button', has_text='Archives').tap()
        g.wait_for_timeout(500)
        check('categories', g.inner_text('#b-title') == 'Archives' and g.locator('#list tr').count() == 1, g.inner_text('#b-title'))
        g.evaluate('haulBack()')
        check('back returns to everything', g.locator('#list tr').count() == 4 and g.evaluate('haulBack()') is False)
        g.tap('#b-seek')
        g.fill('#seek', 'holiday')
        g.wait_for_timeout(300)
        check('search', g.locator('#list tr').count() == 1)
        g.evaluate('haulBack()')
        g.tap('#b-more')
        shot(g, '7-more')
        g.locator('#menu button', has_text='Speed limit').tap()
        g.locator('#menu button', has_text='Full speed').tap()
        g.wait_for_timeout(500)
        check('speed limit', api('state')['settings']['limit'] == 0)
        g.tap('#b-more')
        g.locator('#menu button', has_text='Settings').tap()
        shot(g, '8-settings')
        text = g.inner_text('#settings')
        check('no computer things in the settings', not [w for w in ('Firefox', 'your computer', 'Drag', 'Safari') if w in text], text)
        g.locator('#privacy').scroll_into_view_if_needed()
        g.evaluate("document.getElementById('privacy').scrollIntoView()")
        shot(g, '9-privacy')
        g.tap('#vpnset')
        check('opens the VPN settings', g.evaluate('sent').pop()['action'] == 'vpn')
        g.tap('#strict')
        g.wait_for_timeout(1200)
        g.evaluate('haulBack()')
        check('strictest settings stop everything without a VPN', api('state')['settings']['vpn_only'] and g.evaluate("sent.some(m => m.action === 'net' && m.ok === false)"))
        api('settings', {'vpn_only': False, 'limit': 2_000_000})
        g.evaluate(f"haulGrab({{file: true, url: '{B}/fast/{FILM}?2', title: 'manual.pdf', size: 150000000, ref: '{B}/', cookies: [{{name: 'a', value: 'b', domain: '127.0.0.1', path: '/'}}]}})")
        shot(g, '10-file')
        g.tap('#panel .foot .main')
        g.wait_for_timeout(900)
        j = api('state')['jobs'][0]
        check('a file caught in the browser', j['title'].startswith('manual.pdf') and j['kind'] == 'file', j)
        g.evaluate('haulFolder("%s")' % (R / 'other'))
        g.wait_for_timeout(500)
        check('the chosen folder is used', api('state')['settings']['folder'] == str(R / 'other'))
        before = len(api('state')['jobs'])
        br = api('brief')
        check('the notification gets its numbers', br['running'] and br['ended'] and len(api('state')['jobs']) == before, br)
        d = page(dark)
        shot(d, '11-dark')
        d.evaluate("haulOpen('https://example.com/x')")
        d.wait_for_timeout(300)
        check('a shared link waits for your tap', d.input_value('#links') == 'https://example.com/x')
        w = b.new_page(viewport={'width': 1180, 'height': 800})
        w.on('pageerror', lambda e: errs.append(str(e)))
        w.goto(f"{base}/#key={i['token']}")
        w.wait_for_timeout(1200)
        w.screenshot(path=SHOTS / '12-computer.png')
        check('the computer layout is unchanged', w.is_visible('#tools') and not w.is_visible('#fab') and not w.is_visible('#bar') and w.is_visible('#head'))
        check('no errors', not errs, errs)
finally:
    p.terminate()
    srv.terminate()
print(f'{len(bad)} failed' if bad else 'Everything passed')
sys.exit(bool(bad))
