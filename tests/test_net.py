"""Recognising a VPN from what each system reports."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'app'))
import net  # noqa: E402

MAC = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 11:22:33:44:55:66
\tinet 192.168.178.20 netmask 0xffffff00 broadcast 192.168.178.255
utun0: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1380
\tinet6 fe80::1%utun0 prefixlen 64 scopeid 0x10
utun6: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1420
\tinet 10.2.0.2 --> 10.2.0.2 netmask 0xffffffff
"""
LINUX = "2: eth0    inet 172.17.0.2/16 brd 172.17.255.255 scope global eth0\n5: wg0    inet 10.2.0.2/32 scope global wg0\n"
name = lambda ip: net.mac_interface(MAC, ip)
assert name('10.2.0.2') == 'utun6' and net.TUNNEL_NAME.match('utun6')
assert name('192.168.178.20') == 'en0' and not net.TUNNEL_NAME.match('en0')
assert name('192.168.178.2') == ''  # only whole addresses count
assert net.linux_interface(LINUX, '10.2.0.2') == 'wg0' and net.linux_interface(LINUX, '172.17.0.2') == 'eth0'
for text, vpn in {
    'Wireless80211|WLAN|Intel(R) Wi-Fi 6 AX201 160MHz': False, 'Ethernet|Ethernet|Realtek PCIe GbE Family Controller': False,
    'Ethernet|vEthernet (Extern)|Hyper-V Virtual Ethernet Adapter #2': False, '': False,
    '53|ProtonVPN|WireGuard Tunnel': True, '53|NordLynx|NordLynx Tunnel': True, 'Ethernet|Ethernet 3|TAP-Windows Adapter V9': True,
    'Ppp|Arbeit|Arbeit': True, '53|Mullvad|Mullvad Tunnel': True,
}.items():
    assert net.windows_is_tunnel(text) == vpn, text
print('VPN recognition works; here:', net.outgoing_ip(), net.vpn_ip())
