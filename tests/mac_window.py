"""Opens Haul.app, checks that its window shows the interface, then quits it."""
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
env = {**os.environ, 'HAUL_DATA': str(data), 'HAUL_SNAPSHOT': str(shot)}
p = subprocess.Popen([str(app / 'Contents/MacOS/Haul')], env=env)
for _ in range(120):
    time.sleep(0.5)
    if shot.exists() or p.poll() is not None:
        break
log = data / 'haul.log'
print(log.read_text() if log.exists() else 'no log')
assert p.poll() is None, 'The app closed by itself'
assert shot.exists() and shot.stat().st_size > 20_000, 'The window stayed empty'
port = json.loads((data / 'port.json').read_text())['port']
p.terminate()
p.wait(20)
time.sleep(3)
try:
    urllib.request.urlopen(f'http://127.0.0.1:{port}/ping', timeout=2)
    sys.exit('The download part kept running after the app closed')
except OSError:
    print('The window works and closing it stops everything')
