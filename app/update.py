"""Finds, checks and installs new versions of Haul from its page on GitHub."""
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = 'ZubaerAhmed13/Haul'
TEST = os.environ.get('HAUL_TEST_UPDATES')  # the automatic tests answer in place of GitHub
LATEST = TEST or f'https://api.github.com/repos/{REPO}/releases/latest'
FILES = TEST.rsplit('/', 1)[0] + '/' if TEST else f'https://github.com/{REPO}/releases/download/'
PAGE = f'https://github.com/{REPO}/releases/latest'
BUNDLE = 'io.github.zubaerahmed13.haul'


class NoUpdates(Exception):
    pass


class OnlyGitHub(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, url):
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ''
        if not TEST and (parts.scheme != 'https' or not re.search(r'(^|\.)(github\.com|githubusercontent\.com)$', host)):
            raise NoUpdates('The download led somewhere unexpected, so Haul stopped.')
        return super().redirect_request(req, fp, code, msg, headers, url)


def opener(proxy=''):
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(certifi.where())
    except ImportError:
        pass
    handlers = [OnlyGitHub(), urllib.request.HTTPSHandler(context=context)]
    if TEST:
        handlers.append(urllib.request.ProxyHandler({}))
    elif proxy.startswith('http'):
        handlers.append(urllib.request.ProxyHandler({'https': proxy}))
    elif proxy:
        raise NoUpdates('Haul cannot update itself through this kind of proxy.')
    made = urllib.request.build_opener(*handlers)
    made.addheaders = [('User-Agent', 'Haul'), ('Accept', 'application/vnd.github+json')]
    return made


def numbers(version):
    return tuple(int(n) for n in version.split('.'))


def wanted_file():
    if os.environ.get('HAUL_ANDROID'):
        return 'Haul-Android.apk'
    if sys.platform == 'darwin' or TEST and os.environ.get('HAUL_TEST_AS') == 'mac':
        return 'Haul-Mac-Apple-silicon.dmg' if platform.machine() == 'arm64' or TEST else 'Haul-Mac-Intel.dmg'
    return 'Haul-Windows-Setup.exe'


def check(current, proxy=''):
    """The newest version if it is newer than this one and ready for this computer, otherwise None."""
    try:
        with opener(proxy).open(LATEST, timeout=20) as r:
            release = json.loads(r.read(2_000_000))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NoUpdates("Haul can't see its page on GitHub. Updates only work while the repository is public.") from None
        raise NoUpdates('GitHub did not answer properly. Try again later.') from None
    except (OSError, ValueError):
        raise NoUpdates('Haul could not reach GitHub. Check your internet connection.') from None
    m = re.fullmatch(r'v(\d{1,4}\.\d{1,4}\.\d{1,4})', str(release.get('tag_name')))
    if not m or numbers(m[1]) <= numbers(current) or release.get('draft') or release.get('prerelease'):
        return None
    asset = next((a for a in release.get('assets') or [] if a.get('name') == wanted_file() and a.get('state') == 'uploaded'), None)
    digest = re.fullmatch(r'sha256:([0-9a-f]{64})', str((asset or {}).get('digest')))
    if not asset or not digest or not str(asset.get('browser_download_url')).startswith(FILES):
        return None  # the files are attached a few minutes after a release is published
    return {'version': m[1], 'name': asset['name'], 'url': asset['browser_download_url'], 'size': int(asset['size']),
            'sha256': digest[1]}


def fetch(info, folder, report, proxy=''):
    """Downloads the file and makes sure that it is exactly the published one."""
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(folder).free < info['size'] * 5:
        raise NoUpdates('There is not enough space on the disk for the update.')
    path, part, sha, got = folder / info['name'], folder / 'update.part', hashlib.sha256(), 0
    with opener(proxy).open(info['url'], timeout=30) as r, open(part, 'wb') as f:
        while chunk := r.read(1 << 18):
            got += len(chunk)
            if got > info['size']:
                break
            sha.update(chunk)
            f.write(chunk)
            report(got / info['size'])
    if got != info['size'] or sha.hexdigest() != info['sha256']:
        part.unlink()
        raise NoUpdates('The downloaded update is not the published one, so Haul did not install it. Try again later.')
    os.replace(part, path)
    return path


def app_folder(here):
    """Where Haul.app is, if it can be replaced there."""
    app = next((p for p in Path(here).parents if p.suffix == '.app'), None)
    if not app:
        return None
    if '/AppTranslocation/' in str(app) or str(app).startswith('/Volumes/'):
        raise NoUpdates('Move Haul into the Applications folder first, then open it from there and try again.')
    return app


SWAP = r'''#!/bin/sh
# Waits until Haul has closed, then puts the new version in its place. If that fails, the old one comes back.
pid="$1"; new="$2"; app="$3"; old="$4"; result="$5"
n=0
while kill -0 "$pid" 2>/dev/null; do
  sleep 0.5; n=$((n + 1))
  if [ $n -gt 120 ]; then echo busy > "$result"; exit 1; fi
done
if mv "$app" "$old"; then
  if mv "$new" "$app"; then echo done > "$result"; else mv "$old" "$app"; echo failed > "$result"; fi
else
  echo failed > "$result"
fi
open "$app"
'''


def install_mac(dmg, info, here, folder, pid):
    app = app_folder(here)
    if not app:
        raise NoUpdates('Haul could not find itself in the Applications folder.')
    mount, new, old = folder / 'mount', folder / 'Haul.app', folder / 'Haul-old.app'
    for p in (new, old):
        shutil.rmtree(p, ignore_errors=True)
    mount.mkdir(exist_ok=True)

    def run(*cmd):
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode:
            print(cmd[0], p.stderr[-1500:], file=sys.stderr)
        return not p.returncode
    if not run('hdiutil', 'attach', '-nobrowse', '-readonly', '-noautoopen', '-mountpoint', str(mount), str(dmg)):
        raise NoUpdates('The update could not be opened.')
    try:
        if not run('ditto', str(mount / 'Haul.app'), str(new)):
            raise NoUpdates('The update could not be unpacked.')
    finally:
        run('hdiutil', 'detach', '-force', str(mount))
    with open(new / 'Contents/Info.plist', 'rb') as f:
        plist = plistlib.load(f)
    if plist.get('CFBundleIdentifier') != BUNDLE or plist.get('CFBundleShortVersionString') != info['version'] \
            or not run('codesign', '--verify', '--deep', '--strict', str(new)):
        shutil.rmtree(new, ignore_errors=True)
        raise NoUpdates('The update is damaged, so Haul did not install it.')
    script, result = folder / 'swap.sh', folder / 'result'
    script.write_text(SWAP)
    result.unlink(missing_ok=True)
    (folder / 'expected').write_text(info['version'])
    subprocess.Popen(['/bin/sh', str(script), str(pid), str(new), str(app), str(old), str(result)], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def install_windows(setup):
    """The installer closes Haul, replaces it and opens it again."""
    subprocess.Popen([str(setup), '/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/relaunch=1'],
                     creationflags=0x00000008 | 0x00000200, close_fds=True)


def after_start(folder, version):
    """What became of the last update. Cleans up only once the new version really runs."""
    try:
        expected = (folder / 'expected').read_text().strip()
    except OSError:
        return ''
    if expected == version:
        shutil.rmtree(folder, ignore_errors=True)
        return f'Haul was updated to {version}.'
    try:
        result = (folder / 'result').read_text().strip()
    except OSError:
        return ''
    (folder / 'expected').unlink()
    if result == 'failed':
        return 'macOS did not let Haul replace itself. The new version is ready: drag it into Applications yourself.'
    return ''
