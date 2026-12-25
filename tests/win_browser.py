"""Haul's browser on Windows: opened by the installed Haul, used through its own bar. Needs playwright (no browser of its own).

Usage: python tests/win_browser.py <folder of the installed Haul> <folder for pictures>
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_site  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

home, shots = Path(sys.argv[1]), Path(sys.argv[2])
shots.mkdir(exist_ok=True)
data = Path(tempfile.mkdtemp())
(data / 'settings.json').write_text(json.dumps({'folder': str(data / 'out'), 'auto_update': False}))
env = {**os.environ, 'HAUL_DATA': str(data), 'HAUL_NO_WINDOW': '1', 'HAUL_TEST_TUNNEL': str(data / 'none'), 'HAUL_TRACE': '1', 'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS': '--remote-debugging-port=0'}
haul = subprocess.Popen([str(home / 'python' / 'python.exe'), '-s', str(home / 'app' / 'app.py')], env=env)
for _ in range(80):
    time.sleep(0.5)
    if (data / 'port.json').exists():
        break
info = json.loads((data / 'port.json').read_text())


def api(path, body=None):
    r = urllib.request.Request(f'http://127.0.0.1:{info["port"]}/api/{path}', None if body is None else json.dumps(body).encode(), {'X-Token': info['token']})
    return json.load(urllib.request.urlopen(r, timeout=30))


assert api('state')['browser'], 'Haul does not offer its browser'
api('browse', {})


def door(room):
    """The debugging port that this room of the browser has chosen."""
    f = data / 'browser' / room / 'EBWebView' / 'DevToolsActivePort'
    for _ in range(120):
        if f.exists() and f.read_text().strip():
            return f.read_text().split()[0]
        time.sleep(0.5)
    raise SystemExit(f'No {room}: {[str(x.relative_to(data)) for x in (data / "browser").glob("*/*")]}')


with sync_playwright() as p:
    for _ in range(30):
        shell = p.chromium.connect_over_cdp(f'http://127.0.0.1:{door("shell")}')
        bar = next((x for c in shell.contexts for x in c.pages if '/browser' in x.url), None)
        if bar:
            break
        shown = [x.url for c in shell.contexts for x in c.pages]
        shell.close()
        time.sleep(1)
    else:
        listed = urllib.request.urlopen(f'http://127.0.0.1:{door("shell")}/json').read().decode()
        raise SystemExit(f'The bar did not open: {shown} {listed}')
    bar.wait_for_selector('#tiles button', timeout=30000)
    print('bridge', bar.evaluate('[typeof window.webkit, typeof window.chrome, typeof window.chrome?.webview, typeof window.chrome?.webview?.postMessage, Object.keys(window.chrome || {}).join(), location.href]'))
    text = bar.evaluate('async () => {' + browser_site.script + '}')
    bad = browser_site.judge(text)
    for f in (data / 'browser' / 'steps.txt', data / 'browser' / 'errors.txt', data / 'haul.log'):
        if f.exists():
            print('--', f.name, f.read_text(errors='replace')[-3000:])
    if bad:
        print(subprocess.run(['powershell', '-Command', "Get-CimInstance Win32_Process | ? Name -match 'webview|HaulBrowser' | % { $_.Name + ' ' + $_.ProcessId + ' ' + $_.CommandLine.Substring(0, [Math]::Min(420, $_.CommandLine.Length)) }"], capture_output=True, text=True).stdout[:6000])
        try:
            from PIL import ImageGrab
            ImageGrab.grab().save(shots / 'windows-screen.png')
        except Exception as e:
            print('No picture of the screen:', e)
        print('-- pages', urllib.request.urlopen(f'http://127.0.0.1:{door("pages")}/json').read().decode()[:2000])
        print('-- tabs', bar.evaluate('JSON.stringify(tabs)'))
    bar.screenshot(path=str(shots / 'windows-bar.png'))
    try:
        from PIL import ImageGrab
        ImageGrab.grab().save(shots / 'windows-screen.png')
    except Exception as e:
        print('No picture of the screen:', e)
    pages = p.chromium.connect_over_cdp(f'http://127.0.0.1:{door("pages")}')
    open_ = [x for c in pages.contexts for x in c.pages if x.url.startswith(browser_site.base)]
    good = open_ and open_[0].evaluate('typeof window.chrome?.webview?.postMessage') != 'function'
    print('PASS' if good else 'FAIL', 'browser: websites cannot talk to the program', [x.url for x in open_])
    bad += [] if good else ['talk']
api('quit', {})
haul.wait(30)
time.sleep(2)
left = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq HaulBrowser.exe'], capture_output=True, text=True).stdout
good = 'HaulBrowser.exe' not in left
print('PASS' if good else 'FAIL', 'browser: closes together with Haul')
kept = [f for f in (data / 'browser' / 'pages').rglob('Preferences') if info['gatekey'] in f.read_text(errors='replace')]
print('PASS' if not kept else 'FAIL', 'browser: the password of the gate is not kept')
sys.exit(bool(bad or kept or not good))
