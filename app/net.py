"""Finds out whether this computer's internet traffic goes through a VPN."""
import os
import re
import socket
import subprocess
import sys

NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
TUNNEL_NAME = re.compile(r'^(utun|tun|tap|wg|ppp|ipsec|proton|nordlynx|tailscale|mullvad)', re.I)
TUNNEL_TEXT = re.compile(r'wireguard|wintun|openvpn|tap-windows|tap-|tunnel|vpn|nordlynx|proton|mullvad|\bikev2\b', re.I)
VIRTUAL_LAN = re.compile(r'hyper-v|vethernet|vmware|virtualbox|bluetooth|docker|wsl', re.I)
_known = {}


def outgoing_ip(target='1.1.1.1'):
    """The local address used to reach the internet. Choosing a route sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect((target, 53))
            return s.getsockname()[0]
        except OSError:
            return None


def run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW,
                              errors='replace').stdout
    except (OSError, subprocess.SubprocessError):
        return ''


def mac_interface(text, ip):
    """Which interface has this address, from the output of ifconfig."""
    name = ''
    for line in text.splitlines():
        if m := re.match(r'(\w+): ', line):
            name = m[1]
        elif re.match(rf'\s+inet {re.escape(ip)}\s', line):
            return name
    return ''


def linux_interface(text, ip):
    m = re.search(rf'^\d+: (\S+)\s+inet {re.escape(ip)}/', text, re.M)
    return m[1] if m else ''


def windows_is_tunnel(text):
    """text is 'type|name|description' of one adapter. If in doubt, the answer is no."""
    kind, _, rest = text.strip().partition('|')
    if not kind or VIRTUAL_LAN.search(rest):
        return False
    return kind in ('Ppp', 'Tunnel', '23', '131') or bool(TUNNEL_TEXT.search(rest))


def is_tunnel(ip):
    if sys.platform == 'darwin':
        return bool(TUNNEL_NAME.match(mac_interface(run('/sbin/ifconfig'), ip)))
    if os.name == 'nt':
        script = ('[Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | ? { $_.GetIPProperties()'
                  f".UnicastAddresses.Address.IPAddressToString -contains '{ip}' }} | select -First 1 | "
                  "% { \"$($_.NetworkInterfaceType)|$($_.Name)|$($_.Description)\" }")
        return windows_is_tunnel(run('powershell', '-NoProfile', '-Command', script))
    return bool(TUNNEL_NAME.match(linux_interface(run('ip', '-o', '-4', 'addr'), ip)))


def vpn_ip():
    """The address of the VPN if all traffic goes through one, otherwise None."""
    if test := os.environ.get('HAUL_TUNNEL') or os.environ.get('HAUL_TEST_TUNNEL'):  # Android tells the app; tests pretend
        try:
            with open(test, encoding='utf-8') as f:
                return f.read().strip() or None
        except OSError:
            return None
    ip = outgoing_ip()
    # A VPN that only covers some addresses does not count.
    if not ip or any(outgoing_ip(t) != ip for t in ('9.9.9.9', '142.250.1.1', '208.67.222.222')):
        return None
    if ip not in _known:
        if len(_known) > 50:
            _known.clear()
        _known[ip] = is_tunnel(ip)
    return ip if _known[ip] else None


def tor_port():
    """The port of Tor Browser (9150) or of Tor itself (9050), if it runs and speaks SOCKS5."""
    for port in map(int, os.environ.get('HAUL_TEST_TOR', '9150,9050').split(',')):
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=2) as s:
                s.sendall(b'\x05\x01\x00')
                if s.recv(2) == b'\x05\x00':
                    return port
        except OSError:
            pass
    return None
