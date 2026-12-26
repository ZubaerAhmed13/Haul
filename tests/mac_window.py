"""Opens Haul.app, checks its window, lets its browser find a video, then quits it."""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

app, shot = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
shot.parent.mkdir(exist_ok=True)
data = Path(tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser_site  # noqa: E402

found, script = data / 'found.json', data / 'script.js'
script.write_text(browser_site.script)
(data / 'settings.json').write_text(json.dumps({'folder': str(data / 'out'), 'auto_update': False}))
env = {**os.environ, 'HAUL_DATA': str(data), 'HAUL_SNAPSHOT': str(shot), 'HAUL_TEST_OUT': str(found), 'HAUL_TEST_SCRIPT': str(script),
       'HAUL_TEST_TUNNEL': str(data / 'none')}
p = subprocess.Popen([str(app / 'Contents/MacOS/Haul')], env=env)
for _ in range(1300):
    time.sleep(0.5)
    if (shot.exists() and found.exists()) or p.poll() is not None:
        break
log = data / 'haul.log'
print(log.read_text() if log.exists() else 'no log')
assert p.poll() is None, 'The app closed by itself'
assert shot.exists() and shot.stat().st_size > 20_000, 'The window stayed empty'
assert found.exists(), 'The browser test gave no answer'
if found.with_suffix('.png').exists():
    (shot.parent / 'mac-browser.png').write_bytes(found.with_suffix('.png').read_bytes())
bad = browser_site.judge(found.read_text())
subprocess.run(['screencapture', '-x', str(shot.parent / 'screen.png')])
subprocess.run(['sips', '-Z', '1100', '-s', 'format', 'jpeg', '-s', 'formatOptions', '55', str(shot.parent / 'screen.png'), '--out', str(shot.parent / 'screen.jpg')], capture_output=True)
for name in ('screen.jpg',):
    if (shot.parent / name).exists():
        browser_site.picture(shot.parent / name, 'mac')
assert not bad, bad
info = json.loads((data / 'port.json').read_text())
port = info['port']


def api(path, body=None):
    return json.load(urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{port}/api/{path}', body, {'X-Token': info['token']}), timeout=10))


api('offer', b'{"url": "https://example.com/"}')
time.sleep(4)
assert api('state')['offer'] is None, 'The window has no key: it did not fetch what was offered to it'
# "Haul" in the Share menu, and "Download with Haul" in the Services menu: both must be known to macOS.
share = app / 'Contents/PlugIns/Haul Share.appex'
subprocess.run(['pluginkit', '-a', str(share)])
time.sleep(3)
known = subprocess.run(['pluginkit', '-m', '-v', '-p', 'com.apple.share-services'], capture_output=True, text=True).stdout
print('PASS' if 'haul.share' in known else 'FAIL', 'the Share menu knows Haul')
assert 'haul.share' in known, known
subprocess.run(['/System/Library/CoreServices/pbs', '-update'])
known = subprocess.run(['/System/Library/CoreServices/pbs', '-dump_pboard'], capture_output=True, text=True).stdout
print('PASS' if 'downloadWithHaul' in known else 'INFO no', 'the Services menu knows Haul')
subprocess.run(['osascript', '-l', 'JavaScript', '-e', '''ObjC.import('AppKit'); const p = $.NSPasteboard.pasteboardWithUniqueName; p.clearContents; p.setStringForType('https://example.com/from-services', $.NSPasteboardTypeString); $.NSPerformService('Download with Haul', p)'''], capture_output=True, text=True, timeout=60)
time.sleep(4)
subprocess.run(['screencapture', '-x', str(shot.parent / 'service.png')])
subprocess.run(['sips', '-Z', '900', '-s', 'format', 'jpeg', str(shot.parent / 'service.png'), '--out', str(shot.parent / 'service.jpg')], capture_output=True)
if (shot.parent / 'service.jpg').exists():
    browser_site.picture(shot.parent / 'service.jpg', 'service')
p.terminate()
p.wait(20)
time.sleep(3)
try:
    urllib.request.urlopen(f'http://127.0.0.1:{port}/ping', timeout=2)
    sys.exit('The download part kept running after the app closed')
except OSError:
    print('The window works and closing it stops everything')
