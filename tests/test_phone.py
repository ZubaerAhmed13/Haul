"""The Android torrent engine against a pretend swarm on this computer (Linux only, needs aria2c, strace and libtorrent for the pretend swarm).

Usage: python tests/test_phone.py"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import libtorrent as lt

APP = Path(__file__).resolve().parent.parent / 'app'
R = Path(tempfile.mkdtemp(prefix='haul bt '))
(R / 'seed/Album').mkdir(parents=True)
for name, n in (('one.bin', 5_000_000), ('zwei ü.bin', 900_000)):
    (R / 'seed/Album' / name).write_bytes(os.urandom(n))
bad = []


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else info, flush=True)
    bad.extend([] if good else [name])


class Tracker(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        Tracker.seen.append(self.client_address[0])
        body = lt.bencode({b'interval': 5, b'peers': bytes([127, 0, 0, 1]) + SEED.listen_port().to_bytes(2, 'big')})
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


SEED = lt.session({'listen_interfaces': '127.0.0.1:0', 'enable_dht': False, 'enable_lsd': False, 'enable_upnp': False, 'allow_multiple_connections_per_ip': True})
tracker = ThreadingHTTPServer(('127.0.0.1', 0), Tracker)
threading.Thread(target=tracker.serve_forever, daemon=True).start()
T = f'http://127.0.0.1:{tracker.server_address[1]}/announce'
fs = lt.file_storage()
lt.add_files(fs, str(R / 'seed/Album'))
ct = lt.create_torrent(fs, 0, lt.create_torrent.v1_only)
ct.add_tracker(T)
ct.add_tracker('udp://203.0.113.9:6969/announce')
lt.set_piece_hashes(ct, str(R / 'seed'))
raw = lt.bencode(ct.generate())
(R / 'a.torrent').write_bytes(raw)
info = lt.torrent_info(str(R / 'a.torrent'))
SEED.add_torrent({'ti': info, 'save_path': str(R / 'seed')})
MAGNET = f'magnet:?xt=urn:btih:{info.info_hash()}&tr={urllib.parse.quote(T, safe="")}&tr={urllib.parse.quote("udp://203.0.113.9:6969/announce", safe="")}'
aria = shutil.which('aria2c')


def run(name, trace=None, on=True, **more):
    data, out = R / name / 'data', R / name / 'out'
    data.mkdir(parents=True)
    if on:
        (data / 'torrent-engine/on').mkdir(parents=True)
    spec = {'task': 'download', 'id': name, 'url': MAGNET, 'opts': {}, 'data': str(data), 'tmp': str(R / name / 'tmp'), 'rate': 0, 'kind': 'torrent',
            'settings': {'folder': str(out), 'proxy': '', 'sort': '', 'connections': 4, 'unpack': False}, 'cookies': '', **more}
    Path(spec['tmp']).mkdir()
    cmd = [sys.executable, str(APP / 'worker.py')]
    if trace:
        cmd = ['strace', '-f', '-qq', '-e', 'trace=bind,connect,sendto', '-o', str(trace), *cmd]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env={**os.environ, 'HAUL_ANDROID': '1', 'HAUL_ARIA2C': aria})
    p.stdin.write(json.dumps(spec) + '\n')
    p.stdin.flush()
    timer = threading.Timer(90, p.kill)
    timer.start()
    events = [json.loads(x) for x in p.stdout if x.startswith('{')]
    timer.cancel()
    p.wait()
    return events, out


def same(out):
    return all((out / 'Album' / f.name).is_file() and (out / 'Album' / f.name).read_bytes() == f.read_bytes() for f in (R / 'seed/Album').iterdir())


ev, out = run('magnet')
check('magnet link', ev[-1]['ev'] == 'done' and same(out), ev[-2:])
check('tells its name and size', any(e['ev'] == 'meta' and e['title'] == 'Album' and e['total'] == 5_900_000 for e in ev), ev[:3])
check('leaves nothing extra behind', sorted(p.name for p in out.rglob('*')) == ['Album', 'one.bin', 'zwei ü.bin'], [p.name for p in out.rglob('*')])
ev, out = run('file', torrent=str(R / 'a.torrent'))
check('torrent file', ev[-1]['ev'] == 'done' and same(out), ev[-2:])
ev, out = run('off', on=False)
check('off until you turn it on', ev[-1]['ev'] == 'error' and ev[-1]['code'] == 'torrent', ev)
ev, out = run('proxy', settings={'folder': str(R / 'p'), 'proxy': 'socks5h://127.0.0.1:9', 'sort': '', 'connections': 4, 'tor': False})
check('never around a proxy', ev[-1]['ev'] == 'error' and ev[-1]['code'] == 'private', ev)
Tracker.seen.clear()
ev, out = run('vpn', trace=R / 'trace', bind='127.0.0.2')
check('inside the VPN', ev[-1]['ev'] == 'done' and same(out) and set(Tracker.seen) == {'127.0.0.2'}, (ev[-2:], Tracker.seen))
loose, tied = [], set()
for line in (R / 'trace').read_text(errors='replace').splitlines():
    if m := re.search(r'^(\d+) +bind\((\d+), .*inet_addr\("([\d.]+)"\)', line):
        tied.add((m[1], m[2])) if m[3] == '127.0.0.2' else tied.discard((m[1], m[2]))
    elif (m := re.search(r'^(\d+) +(connect|sendto)\((\d+), .*inet_addr\("([\d.]+)"\)', line)) and (m[1], m[3]) not in tied:
        port = re.search(r'htons\((\d+)\)', line)[1]
        if not (m[4] == '127.0.0.1' and int(port) not in (tracker.server_address[1], SEED.listen_port())):  # Haul asking its own engine
            loose.append(line)
check('no connection outside the VPN', not loose, loose[:4])
shutil.rmtree(R, ignore_errors=True)
print(f'{len(bad)} failed' if bad else 'Everything passed')
sys.exit(bool(bad))
