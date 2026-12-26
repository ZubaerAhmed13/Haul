"""The only way out for Haul's browser on Mac and Windows.

The browser sends everything to this small proxy on this computer. The gate decides for each connection:
Tor if you chose Tor, the VPN's own address if you chose "only through my VPN", otherwise the normal way.
When the VPN or Tor ends, every open connection is cut and nothing new gets out. Other programs and websites
can't use it: it asks for a password that changes with every start."""
import asyncio
import base64
import hashlib
import hmac
import re
import secrets
import socket
import sys
import threading
import urllib.parse
import urllib.request

import guard

CHUNK = 131072
CHECK = 'check.haul.invalid'  # exists nowhere but here
SKIP = {'proxy-authorization', 'proxy-connection', 'connection', 'keep-alive'}


class Refused(Exception):
    pass


def split_host(target, port):
    """host:port, [v6]:port or host, as (host, port)."""
    m = re.fullmatch(r'(?:\[([\da-fA-F:.]+)\]|([^\[\]:/\s@]+))(?::(\d{1,5}))?', target)
    if not m or not 0 < int(m[3] or port) < 65536:
        raise Refused('bad address')
    return m[1] or m[2], int(m[3] or port)


class Gate:
    def __init__(self, haul):
        self.haul, self.port, self.key = haul, 0, secrets.token_urlsafe(24)
        self.good = b'Basic ' + base64.b64encode(f'haul:{self.key}'.encode())
        self.open, self.line, self.loop, self.names = set(), None, None, (None, None)

    # life
    def start(self):
        ready = threading.Event()

        def run():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            server = self.loop.run_until_complete(asyncio.start_server(self.serve, '127.0.0.1', 0, limit=65536))
            self.port = server.sockets[0].getsockname()[1]
            self.line = self.now()
            ready.set()
            self.loop.run_forever()
        threading.Thread(target=run, daemon=True).start()
        ready.wait(10)

    def now(self):
        """Which way is right at this moment? None means that nothing may leave."""
        h = self.haul
        s = h.settings
        if not h.allowed():
            return None
        if s['tor']:
            return ('tor', h.tor)
        if s['vpn_only'] and h.vpn:
            return ('vpn', h.vpn)
        return ('proxy', s['proxy']) if s['proxy'] else ('plain', '')

    def changed(self):
        """Called several times a second. Connections of an earlier line end at once."""
        if self.loop and self.now() != self.line:
            self.loop.call_soon_threadsafe(self.sync)

    def sync(self):
        """Only ever runs in the gate's own thread, so that a fresh connection is never taken for an old one."""
        line = self.now()
        if line != self.line:
            self.line = line
            self.cut()
        return line

    def cut(self):
        for w in list(self.open):
            w.transport.abort()

    # one connection
    async def serve(self, reader, writer):
        far = None
        try:
            head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 30)
            lines = head.decode('latin-1').split('\r\n')
            method, target, _ = lines[0].split(' ', 2)
            if target.startswith('/'):
                return  # somebody who thinks this is a website gets no answer at all
            headers = [x.split(':', 1) for x in lines[1:] if ':' in x]
            given = next((v.strip().encode('latin-1') for k, v in headers if k.lower() == 'proxy-authorization'), b'')
            if not hmac.compare_digest(given, self.good):
                writer.write(b'HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="Haul"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                return await writer.drain()
            line = self.sync()
            try:
                if method == 'CONNECT':
                    host, port = split_host(target, 443)
                    first, body = b'', None
                else:
                    host, port, first, body = self.plain_request(method, target, headers)
                if host == CHECK:
                    return await self.vouch(reader, writer, target if method != 'CONNECT' else '')
                far_reader, far = await asyncio.wait_for(self.dial(host, port), 30)
            except (OSError, Refused, asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError) as e:
                print('Gate:', type(e).__name__, file=sys.stderr)  # never which site
                # 599 is a number that no website uses, so the browser knows that this is no page.
                writer.write(b'HTTP/1.1 599 Not reachable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                return await writer.drain()
            self.open |= {writer, far}
            if self.sync() != line:
                return  # the VPN ended while this connection was being made
            if method == 'CONNECT':
                writer.write(b'HTTP/1.1 200 OK\r\n\r\n')
            else:
                far.write(first)
            up = asyncio.ensure_future(self.pump(reader, far, body))
            await self.pump(far_reader, writer, None)
            up.cancel()
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
            pass
        finally:
            for w in (writer, far):
                self.open.discard(w)
                if w:
                    w.close()

    async def vouch(self, reader, writer, target):
        """A window asks for a page that only the gate can give. If it arrives, the window's traffic really comes through here."""
        if not target:
            writer.write(b'HTTP/1.1 200 OK\r\n\r\n')
            target = (await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 30)).split(b' ')[1].decode('latin-1')
        word = urllib.parse.urlsplit(target).path.strip('/')
        page = f'<title>{hmac.new(self.key.encode(), word.encode(), hashlib.sha256).hexdigest()}</title>'.encode()
        writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nCache-Control: no-store\r\nConnection: close\r\nContent-Length: %d\r\n\r\n%s' % (len(page), page))
        await writer.drain()

    def plain_request(self, method, target, headers):
        """An unencrypted request, passed on without what is only meant for the gate."""
        u = urllib.parse.urlsplit(target)
        if u.scheme != 'http' or not re.fullmatch(r'[A-Z]{3,10}', method):
            raise Refused('bad request')
        host, port = split_host(u.netloc.rsplit('@', 1)[-1], 80)
        names = {k.lower(): v.strip() for k, v in headers}
        if 'transfer-encoding' in names:
            raise Refused('unknown length')
        path = urllib.parse.urlunsplit(('', '', u.path or '/', u.query, ''))
        keep = ''.join(f'{k}:{v}\r\n' for k, v in headers if k.lower() not in SKIP)
        return host, port, f'{method} {path} HTTP/1.1\r\n{keep}Connection: close\r\n\r\n'.encode('latin-1'), int(names.get('content-length') or 0)

    async def pump(self, source, target, most):
        try:
            while most is None or most > 0:
                data = await source.read(CHUNK if most is None else min(CHUNK, most))
                if not data:
                    break
                most = most if most is None else most - len(data)
                target.write(data)
                await target.drain()
            if most is None and target.can_write_eof():
                target.write_eof()
        except (OSError, RuntimeError):
            target.close()

    # the way out
    async def dial(self, host, port):
        line = self.now()
        if not line:
            raise Refused('no VPN')
        kind, value = line
        if kind != 'plain' and guard.is_local(host):
            raise Refused('the home network is not part of a VPN')
        if kind == 'tor':
            return await self.through(f'socks5h://haul:browser@127.0.0.1:{value}', host, port)
        if kind == 'proxy':
            return await self.through(value, host, port)
        if kind == 'vpn':
            if self.names[0] != value:
                self.names = (value, guard.Guard(bind=value))
            found = [host] if guard.as_ip(host) else await self.loop.run_in_executor(None, self.names[1].private_lookup, host)
            return await self.first(found, port, (value, 0))
        system = {} if guard.is_local(host) else urllib.request.getproxies()
        upstream = system.get('https' if port != 80 else 'http') or system.get('all')
        if upstream and not urllib.request.proxy_bypass(host):
            return await self.through(upstream, host, port)
        found = await self.loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        ips = list(dict.fromkeys(a[4][0] for a in found))
        # A website whose name suddenly points into your home network is an attack.
        if not guard.is_local(host):
            ips = [ip for ip in ips if not guard.is_local(ip)]
        return await self.first(ips, port, None)

    async def first(self, ips, port, own):
        """Try the addresses one after the other, but don't wait long for the first ones."""
        problem = OSError('no address')
        for i, ip in enumerate(ips[:6]):
            if own and guard.as_ip(ip).version != 4:
                continue
            try:
                return await asyncio.wait_for(asyncio.open_connection(ip, port, local_addr=own, limit=CHUNK), 4 if i < len(ips) - 1 else 20)
            except (OSError, asyncio.TimeoutError) as e:
                problem = e
        raise problem if isinstance(problem, OSError) else OSError('no answer')

    async def through(self, address, host, port):
        """Another proxy in between. It looks up the website's name, so nobody else hears it."""
        p = urllib.parse.urlsplit(address if '://' in address else 'http://' + address)
        user, word = (urllib.parse.unquote(x or '') for x in (p.username, p.password))
        r, w = await asyncio.open_connection(p.hostname, p.port or (1080 if p.scheme.startswith('socks') else 80 if p.scheme == 'http' else 443),
                                             ssl=True if p.scheme == 'https' else None, limit=CHUNK)
        try:
            if p.scheme in ('http', 'https'):
                name = f'[{host}]' if ':' in host else host
                login = 'Proxy-Authorization: Basic ' + base64.b64encode(f'{user}:{word}'.encode()).decode() + '\r\n' if user else ''
                w.write(f'CONNECT {name}:{port} HTTP/1.1\r\nHost: {name}:{port}\r\n{login}\r\n'.encode())
                if b' 200' not in (await r.readuntil(b'\r\n\r\n')).split(b'\r\n')[0]:
                    raise OSError('the proxy refused')
            elif p.scheme.startswith('socks5'):
                w.write(b'\x05\x01\x02' if user else b'\x05\x01\x00')
                if await r.readexactly(2) != (b'\x05\x02' if user else b'\x05\x00'):
                    raise OSError('the proxy wants something else')
                if user:
                    a, b = user.encode(), word.encode()
                    w.write(bytes([1, len(a)]) + a + bytes([len(b)]) + b)
                    if (await r.readexactly(2))[1]:
                        raise OSError('the proxy refused the password')
                ip = guard.as_ip(host)
                name = host.encode('idna') if not ip else b''
                w.write(b'\x05\x01\x00' + ((b'\x01' if ip.version == 4 else b'\x04') + ip.packed if ip else bytes([3, len(name)]) + name) + port.to_bytes(2, 'big'))
                answer = await r.readexactly(4)
                if answer[1]:
                    raise OSError('the proxy could not reach the site')
                await r.readexactly({1: 4, 4: 16}.get(answer[3]) or (await r.readexactly(1))[0])
                await r.readexactly(2)
            else:
                raise OSError('unknown kind of proxy')
            return r, w
        except BaseException:
            w.close()
            raise
