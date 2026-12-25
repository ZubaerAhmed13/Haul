"""The gate between the Android browser and the VPN, on its own.

Usage: python3 tests/test_gate.py <command that starts the gate and prints its port>"""
import hashlib
import http.server
import os
import shlex
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

R = Path(tempfile.mkdtemp())
subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'k.pem', '-out', 'c.pem', '-days', '3', '-subj', '/CN=site.test',
                '-addext', 'subjectAltName=DNS:site.test'], cwd=R, check=True, capture_output=True)
BIG, seen, bad = os.urandom(20_000_000), [], []


def check(name, good, info=''):
    print('PASS' if good else 'FAIL', name, '' if good else info, flush=True)
    bad.extend([] if good else [name])


class Web(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        seen.append((self.client_address[0], self.command, self.path, dict(self.headers), body))
        if self.path == '/slow':
            self.send_response(200)
            self.end_headers()
            try:
                for _ in range(200):
                    self.wfile.write(b'x' * 1000)
                    time.sleep(0.05)
            except OSError:
                seen.append('cut')
            return
        out = BIG if self.path == '/big' else body or b'hello'
        self.send_response(200)
        self.send_header('Content-Length', str(len(out)))
        self.end_headers()
        self.wfile.write(out)
    do_POST = do_GET


def serve(tls):
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Web)
    s.handle_error = lambda *a: None
    if tls:
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        c.load_cert_chain(R / 'c.pem', R / 'k.pem')
        s.socket = c.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s.server_address[1]


W, T = serve(False), serve(True)
gate = subprocess.Popen(shlex.split(sys.argv[1]), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(R / 'errors', 'w'), text=True)
G = int(gate.stdout.readline())


def curl(*a):
    r = subprocess.run(['curl', '-s', '-m', '20', '--noproxy', '', '-x', f'http://127.0.0.1:{G}', '--cacert', R / 'c.pem', *a], capture_output=True)
    return r.returncode, r.stdout


check('http', curl(f'http://site.test:{W}/a?b=c')[1] == b'hello' and seen[-1][2] == '/a?b=c' and seen[-1][3]['Host'] == f'site.test:{W}', seen[-1:])
check('https', curl(f'https://site.test:{T}/x')[1] == b'hello')
check('only from the address of the VPN', {s[0] for s in seen} == {'127.0.0.2'}, seen)
curl('-H', 'Proxy-Authorization: secret', '-H', 'Proxy-Connection: keep-alive', '-H', 'Cookie: a=b', f'http://site.test:{W}/h')
check('passes on headers, except its own', seen[-1][3].get('Cookie') == 'a=b' and not [k for k in seen[-1][3] if k.lower().startswith('proxy')], seen[-1])
for port, kind in ((W, 'http'), (T, 'https')):
    check(f'large file, {kind}', hashlib.sha256(curl(f'{kind}://site.test:{port}/big')[1]).digest() == hashlib.sha256(BIG).digest())
    (R / 'up').write_bytes(BIG[:3_000_000])
    check(f'sending a file, {kind}', curl('-H', 'Expect:', '--data-binary', f'@{R}/up', f'{kind}://site.test:{port}/up')[1] == BIG[:3_000_000])
out = curl(f'http://site.test:{W}/1', f'http://site.test:{W}/2', f'http://127.0.0.1:{W}/3')[1]
check('several one after another', out == b'hello' * 3 and [s[2] for s in seen[-3:]] == ['/1', '/2', '/3'])
check('an address without a path', curl(f'http://site.test:{W}')[1] == b'hello' and seen[-1][2] == '/')
n = len(seen)
code, _ = curl('-f', f'http://gone.test:{W}/x')
check('fails when the VPN cannot reach it', code == 22 and len(seen) == n, code)
check('the same for https', curl(f'https://gone.test:{T}/x')[0] != 0 and len(seen) == n)
many = [threading.Thread(target=lambda: curl(f'https://site.test:{T}/many')) for _ in range(40)]
[t.start() for t in many]
[t.join() for t in many]
check('forty at once', sum(s[2] == '/many' for s in seen) == 40)
for junk in (b'', b'\r\n\r\n', b'GET / HTTP/1.1\r\nHost: x\r\n\r\n', b'CONNECT nonsense HTTP/1.1\r\n\r\n', b'CONNECT a:99999 HTTP/1.1\r\n\r\n', b'\xff' * 400_000, b'GET file:///etc/passwd HTTP/1.1\r\n\r\n'):
    with socket.create_connection(('127.0.0.1', G)) as s:
        try:
            s.sendall(junk)
            s.shutdown(socket.SHUT_WR)
            s.settimeout(5)
            got = b''
            while d := s.recv(1000):
                got += d
        except ConnectionError:
            got = b''
    check(f'nonsense is refused {junk[:22]}', b' 200 ' not in got and b'root:' not in got, got[:80])
for kind, port in (('http', W), ('https', T)):
    p = subprocess.Popen(['curl', '-s', '-m', '20', '--noproxy', '', '-x', f'http://127.0.0.1:{G}', '--cacert', R / 'c.pem', f'{kind}://site.test:{port}/slow'], stdout=subprocess.DEVNULL)
    time.sleep(1)
    t = time.time()
    gate.stdin.write('drop\n')
    gate.stdin.flush()
    gate.stdout.readline()
    p.wait()
    time.sleep(0.5)
    check(f'everything is cut the moment the VPN drops, {kind}', time.time() - t < 2 and 'cut' in seen, time.time() - t)
    seen.clear()
check('and still works afterwards', curl(f'http://site.test:{W}/again')[1] == b'hello')
for _ in range(150):  # people close pages at any moment
    s = socket.create_connection(('127.0.0.1', G))
    s.sendall(f'GET http://site.test:{W}/big HTTP/1.1\r\nHost: x\r\n\r\n'.encode())
    if _ % 3:
        time.sleep(0.004 * (_ % 7))
    s.close()
time.sleep(2)
gate.kill()
errors = (R / 'errors').read_text()
check('no error is left uncaught, which would end the app', 'Exception' not in errors, errors[-600:])
print(f'{len(bad)} failed' if bad else 'Everything passed')
sys.exit(bool(bad))
