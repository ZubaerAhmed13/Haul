"""What is different on Android: torrents through aria2, engine updates without pip, and where things are."""
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ON = bool(os.environ.get('HAUL_ANDROID'))
TOOLS = {name: os.environ.get('HAUL_' + name.upper()) for name in ('ffmpeg', 'qjs', 'aria2c')}


def link_tools(folder):
    """Android only runs programs from the app's own sealed folder. Links give them their usual names."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, real in TOOLS.items():
        link = folder / name
        if real and (not link.is_symlink() or os.readlink(link) != real):
            link.unlink(missing_ok=True)
            link.symlink_to(real)


# ------------------------------------------------------------ engine updates

def pypi(name, version, get):
    info = get(f'https://pypi.org/pypi/{name}/' + (f'{version}/json' if version else 'json')).json()
    if need := re.search(r'>=\s*3\.(\d+)', info['info'].get('requires_python') or ''):
        if int(need[1]) > sys.version_info[1]:
            raise RuntimeError('The newest download engine needs a newer Haul. Look for a new Haul first.')
    file = next(u for u in info['urls'] if u['packagetype'] == 'bdist_wheel' and u['filename'].endswith('-none-any.whl'))
    if not file['url'].startswith('https://files.pythonhosted.org/'):
        raise RuntimeError('The engine came from an unexpected place, so Haul stopped.')
    return info['info'], file


def fetch_engine(target, proxy, env):
    """The newest yt-dlp and gallery-dl, each checked against its published fingerprint and tried out before use."""
    import requests
    proxies = {'https': re.sub(r'^socks5://', 'socks5h://', proxy)} if proxy else {}

    def get(url):
        r = requests.get(url, proxies=proxies, timeout=60)
        r.raise_for_status()
        return r
    ytdlp, first = pypi('yt-dlp', None, get)
    scripts = next((m[1] for r in ytdlp.get('requires_dist') or [] if (m := re.match(r'yt-dlp-ejs==([\w.]+)', r))), None)
    files = [first, pypi('yt-dlp-ejs', scripts, get)[1], pypi('gallery-dl', None, get)[1]]
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for f in files:
        data = get(f['url']).content
        if hashlib.sha256(data).hexdigest() != f['digests']['sha256']:
            raise RuntimeError('A downloaded file was damaged, so Haul did not use it.')
        wheel = target / 'wheel.zip'
        wheel.write_bytes(data)
        with zipfile.ZipFile(wheel) as z:
            z.extractall(target)
        wheel.unlink()
    p = subprocess.run([env['HAUL_PYTHON'] if env.get('HAUL_PYTHON') else sys.executable, '-c', 'import yt_dlp, yt_dlp_ejs, gallery_dl'],
                       env={**env, 'PYTHONPATH': os.pathsep.join([str(target), env.get('PYTHONPATH', '')])}, capture_output=True, text=True, timeout=180)
    if p.returncode:
        print(p.stderr, file=sys.stderr)
        raise RuntimeError('The new download engine does not run on this phone, so Haul kept the old one.')


# ------------------------------------------------------------------ torrents

def torrent(spec, folder, emit, limit):
    """aria2 does the work and is asked every half second how far it is."""
    import guard
    bind, data = spec.get('bind'), Path(spec['data'])
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    secret = secrets.token_hex(24)
    cmd = [TOOLS['aria2c'], '--no-conf', f'--dir={folder}', '--enable-rpc', f'--rpc-listen-port={port}', f'--rpc-secret={secret}', '--quiet',
           '--seed-time=0', '--max-overall-upload-limit=100K', '--file-allocation=none', '--allow-overwrite=true', '--bt-save-metadata=false',
           '--follow-torrent=mem', f'--stop-with-process={os.getpid()}', f'--dht-file-path={data / "dht.dat"}', '--dht-entry-point=router.bittorrent.com:6881',
           '--bt-max-peers=80', f'--max-overall-download-limit={limit.rate or 0}']
    if ca := os.environ.get('SSL_CERT_FILE'):
        cmd.append(f'--ca-certificate={ca}')
    # Only connections that aria2 can tie to the VPN: no DHT, which would use a free socket.
    cmd += [f'--interface={bind}', '--disable-ipv6=true', '--enable-dht=false', '--bt-enable-lpd=false'] if bind else ['--bt-enable-lpd=true']
    for peer in spec.get('peers') or []:
        cmd.append(f'--bt-tracker={peer}')
    p = subprocess.Popen([*cmd, spec.get('torrent') or spec['url']], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=sys.stderr)

    def ask(method, *params):
        c = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        guard._inner.free = True  # this one connection stays inside the phone
        try:
            c.request('POST', '/jsonrpc', json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'aria2.' + method, 'params': ['token:' + secret, *params]}),
                      {'Content-Type': 'application/json'})
            return json.loads(c.getresponse().read()).get('result')
        finally:
            guard._inner.free = False
            c.close()
    named, rate, quiet, path, size = False, limit.rate, 0, None, 0
    while True:
        try:
            items = [*ask('tellActive'), *ask('tellWaiting', 0, 5), *ask('tellStopped', 0, 5)]
            quiet = 0
        except (OSError, ValueError, TypeError, http.client.HTTPException):
            quiet += 1
            if p.poll() is not None or quiet > 60:
                raise RuntimeError('The torrent engine stopped.') from None
            time.sleep(0.5)
            continue
        if rate != limit.rate:
            rate = limit.rate
            ask('changeGlobalOption', {'max-overall-download-limit': str(rate or 0)})
        real = [i for i in items if i.get('bittorrent', {}).get('info')]
        it = next(iter(real or items), None)
        if not it:
            time.sleep(0.5)
            continue
        if it['status'] == 'error':
            raise RuntimeError(it.get('errorMessage') or 'The torrent could not be loaded.')
        if real:
            path, size = os.path.join(folder, it['bittorrent']['info']['name']), int(it['totalLength'])
            if not named:
                named = True
                emit('meta', kind='torrent', title=it['bittorrent']['info']['name'], total=size)
        have, speed = int(it['completedLength']) if real else 0, int(it['downloadSpeed'])
        emit('progress', done=have, total=size or None, speed=speed, live=int(it.get('connections') or 0),
             peers=int(it.get('connections') or 0), eta=(size - have) / speed if speed and size else None)
        if real and size and have >= size or real and it['status'] == 'complete':
            break
        time.sleep(0.5)
    try:
        ask('shutdown')
        p.wait(20)
    except (OSError, ValueError, http.client.HTTPException, subprocess.TimeoutExpired):
        p.kill()
    Path(path + '.aria2').unlink(missing_ok=True)
    emit('done', path=path, size=size)
