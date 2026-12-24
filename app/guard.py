"""Rules for every connection a download makes.

1. With a VPN: website names are looked up through the VPN too, encrypted, never by the internet provider.
2. With a proxy or Tor: nothing may connect to anything but the proxy.
3. A website can never send Haul into your home network (router, printer, other programs on this computer).
If a rule can't be kept, the connection fails."""
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import urllib.parse
import urllib.request

LOCAL = [ipaddress.ip_network(n) for n in (
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16', '172.16.0.0/12', '192.168.0.0/16',
    '::/128', '::1/128', 'fc00::/7', 'fe80::/10')]
LOCAL_NAME = re.compile(r'^(localhost|[^.]+|(.+\.)?fritz\.box|.+\.(local|localhost|lan|home|internal|intranet|home\.arpa))$', re.I)
RESOLVERS = (('1.1.1.1', 443, '/dns-query'), ('1.0.0.1', 443, '/dns-query'), ('8.8.8.8', 443, '/resolve'))
_inner = threading.local()


def as_ip(text):
    try:
        ip = ipaddress.ip_address(str(text).strip('[]').split('%')[0])
    except ValueError:
        return None
    if ip.version == 6:
        if ip.ipv4_mapped:
            return ip.ipv4_mapped
        if ip in ipaddress.ip_network('64:ff9b::/96'):
            return ipaddress.ip_address(int(ip) & 0xffffffff)
    return ip


def odd_ip(host):
    """Addresses such as 2130706433, 0x7f.1 or 127.1 also mean an address on this computer."""
    if re.fullmatch(r'(0x[\da-f]*|\d+)(\.(0x[\da-f]*|\d+)){0,3}', host, re.I):
        try:
            return ipaddress.ip_address(socket.inet_aton(host))
        except OSError:
            pass
    return None


def is_local(host):
    host = str(host or '').rstrip('.')
    ip = as_ip(host) or odd_ip(host)
    return any(ip in n for n in LOCAL if n.version == ip.version) if ip else bool(LOCAL_NAME.match(host))


def may_be_local(url, referer=None):
    """Only an address in the home network that you gave yourself, or a page that is there itself, opens this door."""
    host = lambda u: urllib.parse.urlsplit(u).hostname
    try:
        return is_local(host(url)) and (not referer or is_local(host(referer)))
    except ValueError:
        return False


def resolvers():
    if test := os.environ.get('HAUL_TEST_DOH'):
        return ((*test.split(':'), '/dns-query'),)
    return RESOLVERS


class Guard:
    def __init__(self, bind=None, proxy='', local=False):
        parts = urllib.parse.urlsplit(proxy or '')
        self.bind, self.local = bind, local
        self.proxy = (parts.hostname, parts.port or {'http': 80, 'https': 443}.get(parts.scheme, 1080)) if proxy else None
        # A proxy set for the whole computer is the user's own choice and often runs on this computer.
        self.system = set() if proxy else {(p.hostname, p.port) for p in map(urllib.parse.urlsplit, urllib.request.getproxies().values()) if p.hostname}
        self.names, self.proxy_ips, self.lock = {}, set(), threading.Lock()
        self.lookup, self.context = socket.getaddrinfo, ssl.create_default_context()
        try:
            import certifi
            self.context.load_verify_locations(certifi.where())
        except ImportError:
            pass
        if ca := os.environ.get('HAUL_TEST_CA'):
            self.context.load_verify_locations(ca)

    def private_lookup(self, name):
        """Ask for the address of a website inside the VPN."""
        name = name.rstrip('.').lower()
        with self.lock:
            if name in self.names:
                return self.names[name]
        problem = None
        for host, port, path in resolvers():
            c = http.client.HTTPSConnection(host, int(port), timeout=8, source_address=(self.bind, 0), context=self.context)
            try:
                _inner.free = True
                c.request('GET', f'{path}?' + urllib.parse.urlencode({'name': name.encode('idna').decode(), 'type': 'A'}),
                          headers={'Accept': 'application/dns-json'})
                r = c.getresponse()
                answer = json.loads(r.read(200_000))
                if r.status != 200:
                    raise OSError(f'name service answered {r.status}')
                found = [a['data'] for a in answer.get('Answer') or [] if a.get('type') == 1 and as_ip(a['data'])]
                if not found:
                    raise socket.gaierror(socket.EAI_NONAME, f'getaddrinfo: {name} does not exist')
                with self.lock:
                    self.names[name] = found
                return found
            except socket.gaierror:
                raise
            except (OSError, ValueError, KeyError, http.client.HTTPException) as e:
                problem = e
            finally:
                _inner.free = False
                c.close()
        raise OSError(f'DNS_PRIVATE: {name}: {problem!r}')

    def addresses(self, name):
        if as_ip(name):
            return [name]
        if self.bind and not is_local(name):
            return self.private_lookup(name)
        return [a[4][0] for a in self.lookup(name, None, 0, socket.SOCK_STREAM)]

    def getaddrinfo(self, host, port, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        if name is None or as_ip(name) or name == 'localhost':
            return self.lookup(host, port, *args, **kwargs)
        if self.proxy:
            if name != self.proxy[0]:
                raise OSError(f'PROXY_BYPASS: name lookup of {name}')
            found = self.lookup(host, port, *args, **kwargs)
            self.proxy_ips |= {a[4][0] for a in found}
            return found
        if self.bind and not is_local(name):
            return [a for ip in self.private_lookup(name) for a in self.lookup(ip, port, *args, **kwargs)]
        return self.lookup(host, port, *args, **kwargs)

    def check(self, address):
        """Called right before each connection, with the address that is really used."""
        if not isinstance(address, tuple) or getattr(_inner, 'free', False):
            return
        ip = as_ip(address[0])
        if self.proxy:
            if address[1] == self.proxy[1] and (address[0] == self.proxy[0] or address[0] in self.proxy_ips or
                                                (self.proxy[0] == 'localhost' and ip and ip.is_loopback)):
                return
            raise OSError(f'PROXY_BYPASS: connection to {address[0]}')
        if ip and not self.local and is_local(ip) and (address[0], address[1]) not in self.system:
            raise OSError(f'LOCAL_NETWORK: {address[0]}')

    def install(self):
        guard = self
        socket.getaddrinfo = self.getaddrinfo
        connect, connect_ex, pair = socket.socket.connect, socket.socket.connect_ex, socket.socketpair

        def checked(self, address):
            if self.family in (socket.AF_INET, socket.AF_INET6):
                guard.check(address)
            return connect(self, address)

        def checked_ex(self, address):
            if self.family in (socket.AF_INET, socket.AF_INET6):
                guard.check(address)
            return connect_ex(self, address)

        def own_pair(*args, **kwargs):  # Windows builds these out of two connections to itself
            before, _inner.free = getattr(_inner, 'free', False), True
            try:
                return pair(*args, **kwargs)
            finally:
                _inner.free = before
        socket.socket.connect, socket.socket.connect_ex, socket.socketpair = checked, checked_ex, own_pair

    def guard_curl(self, handler):
        """The part that imitates a browser brings its own network code, so it is told every address beforehand."""
        if self.proxy:
            return  # names go to the proxy, and it is given no other way out
        from curl_cffi import CurlOpt
        from yt_dlp.networking.exceptions import TransportError
        from yt_dlp.utils.networking import select_proxy
        send = handler._send
        guard = self

        def one(session, original, kwargs):
            parts = urllib.parse.urlsplit(kwargs['url'])
            port = parts.port or (443 if parts.scheme == 'https' else 80)
            if parts.scheme not in ('http', 'https') or not parts.hostname:
                raise OSError(f'Unsupported address {kwargs["url"][:80]}')
            found = guard.addresses(parts.hostname)
            for ip in found:
                guard.check((ip, port))
            if not as_ip(parts.hostname):
                pinned = ','.join(f'[{ip}]' if ':' in ip else ip for ip in found)
                session.curl.setopt(CurlOpt.RESOLVE, [f'{parts.hostname}:{port}:{pinned}'])
            return original(**{**kwargs, 'allow_redirects': False})

        def guarded(self, request):
            session = self._get_instance(
                cookiejar=self._get_cookiejar(request) if 'cookie' not in request.headers else None)
            original = session.__dict__.setdefault('_haul', session.request)
            if select_proxy(request.url, self._get_proxies(request)):
                session.request = original
            else:

                def follow(**kwargs):
                    kwargs.pop('max_redirects', None)
                    for _ in range(8):
                        r = one(session, original, kwargs)
                        to = r.headers.get('location')
                        if r.status_code not in (301, 302, 303, 307, 308) or not to:
                            return r
                        r.close()
                        new = urllib.parse.urljoin(kwargs['url'], to)
                        old_host, new_host = (urllib.parse.urlsplit(u).netloc for u in (kwargs['url'], new))
                        headers = dict(kwargs.get('headers') or {})
                        if old_host != new_host:  # a sign-in is only for the site it belongs to
                            headers = {k: v for k, v in headers.items() if k.lower() not in ('cookie', 'authorization')}
                        kwargs = {**kwargs, 'url': new, 'headers': headers}
                        if r.status_code in (301, 302, 303) and kwargs.get('method') != 'HEAD':
                            kwargs.update(method='GET', data=None)
                    return r
                session.request = follow
            try:
                return send(self, request)
            except OSError as e:
                raise TransportError(cause=e) from e
        handler._send = guarded
