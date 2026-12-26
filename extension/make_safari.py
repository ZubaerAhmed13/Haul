"""Turns this folder into the version that lives inside Haul.app for Safari. Usage: make_safari.py <target folder>"""
import json
import shutil
import sys
from pathlib import Path

here, target = Path(__file__).resolve().parent, Path(sys.argv[1])
target.mkdir(parents=True, exist_ok=True)
for name in ('background.js', 'choose.js', 'watch.js', 'content.js', 'panel.js', 'sites.js', 'popup.html', 'popup.js'):
    shutil.copy(here / name, target / name)
shutil.copytree(here / 'icons', target / 'icons', dirs_exist_ok=True)
shutil.copy(here.parent / 'app' / 'grab.js', target / 'grab.js')
manifest = json.loads((here / 'manifest.json').read_text())
for key in ('key', 'minimum_chrome_version'):
    manifest.pop(key, None)
manifest['name'] = 'Haul'
# Safari has no network watching here; grab.js watches the page and Haul.app passes messages on.
manifest['permissions'] = [p for p in manifest['permissions'] if p != 'webRequest'] + ['nativeMessaging', 'tabs']
(target / 'manifest.json').write_text(json.dumps(manifest, indent=2))
