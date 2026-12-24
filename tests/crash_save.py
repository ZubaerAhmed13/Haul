"""Kills Haul's saving code at random moments. The list must survive every time."""
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / 'app'
CHILD = '''
import sys, threading
sys.path.insert(0, sys.argv[1])
import app
from pathlib import Path
target = Path(sys.argv[2])
rows = [{'id': str(i), 'title': 'x' * 300} for i in range(2500)]
def work():
    while True:
        app.write_json(target, rows)
for _ in range(6):
    threading.Thread(target=work, daemon=True).start()
print('ready', flush=True)
threading.Event().wait()
'''
folder = Path(tempfile.mkdtemp())
target = folder / 'jobs.json'
bad, rounds = 0, int(sys.argv[1]) if len(sys.argv) > 1 else 40
for _ in range(rounds):
    p = subprocess.Popen([sys.executable, '-c', CHILD, str(APP), str(target)], stdout=subprocess.PIPE,
                         env={**os.environ, 'HAUL_DATA': str(folder)})
    p.stdout.readline()
    while not target.exists():
        time.sleep(0.01)
    time.sleep(random.uniform(0.05, 0.25))
    p.kill()
    p.wait()
    try:
        assert len(json.loads(target.read_text(encoding='utf-8'))) == 2500
    except (ValueError, AssertionError, OSError):
        bad += 1
left = len(list(folder.iterdir()))
print(f'{bad} of {rounds} crashes damaged the list; {left} files in the folder')
sys.exit(bool(bad or left > 12))
