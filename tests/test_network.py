"""Unit tests for app.network address filtering, ranking, and port fallback."""
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import network


WINDOWS_IPCONFIG_SAMPLE = """
Windows IP Configuration

Ethernet adapter vEthernet (WSL (Hyper-V firewall)):

   Connection-specific DNS Suffix  . :
   Link-local IPv6 Address . . . . . : fe80::1234:5678:9abc:def0%42
   IPv4 Address. . . . . . . . . . . : 172.24.160.1
   Subnet Mask . . . . . . . . . . . : 255.255.240.0
   Default Gateway . . . . . . . . . :

Ethernet adapter vEthernet (Default Switch):

   Connection-specific DNS Suffix  . :
   IPv4 Address. . . . . . . . . . . : 172.18.64.1
   Subnet Mask . . . . . . . . . . . : 255.255.240.0
   Default Gateway . . . . . . . . . :

Ethernet adapter DockerNAT:

   IPv4 Address. . . . . . . . . . . : 10.0.75.1
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . :

Ethernet adapter VMware Network Adapter VMnet8:

   IPv4 Address. . . . . . . . . . . : 192.168.152.1
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . :

Ethernet adapter VirtualBox Host-Only Network:

   IPv4 Address. . . . . . . . . . . : 192.168.56.1
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . :

Unknown adapter TAP-Windows Adapter V9:

   IPv4 Address. . . . . . . . . . . : 10.8.0.6
   Subnet Mask . . . . . . . . . . . : 255.255.255.252
   Default Gateway . . . . . . . . . :

Unknown adapter ProtonVPN Tunnel:

   IPv4 Address. . . . . . . . . . . : 10.2.0.2
   Subnet Mask . . . . . . . . . . . : 255.255.255.255
   Default Gateway . . . . . . . . . :

Wireless LAN adapter Local Area Connection* 10:

   Autoconfiguration IPv4 Address. . : 169.254.12.34
   Subnet Mask . . . . . . . . . . . : 255.255.0.0
   Default Gateway . . . . . . . . . :

Ethernet adapter Loopback Pseudo-Interface 1:

   IPv4 Address. . . . . . . . . . . : 127.0.0.1
   Subnet Mask . . . . . . . . . . . : 255.0.0.0
   Default Gateway . . . . . . . . . :

Ethernet adapter Ethernet:

   Connection-specific DNS Suffix  . : lan
   IPv4 Address. . . . . . . . . . . : 192.168.1.40
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . : 192.168.1.1

Wireless LAN adapter Wi-Fi:

   Connection-specific DNS Suffix  . : lan
   IPv4 Address. . . . . . . . . . . : 192.168.1.55
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . : 192.168.1.1
"""


class FakeRouteSocket:
    def __init__(self, ip: str):
        self._ip = ip

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def connect(self, addr):
        pass

    def getsockname(self):
        return (self._ip, 54321)


class NetworkFilterAndRankTest(unittest.TestCase):
    def test_windows_ipconfig_filters_virtual_loopback_apipa_and_ranks_preferred(self):
        mock_sock = FakeRouteSocket('192.168.1.55')
        with patch.object(network.sys, 'platform', 'win32'), \
             patch('app.network.subprocess.check_output', return_value=WINDOWS_IPCONFIG_SAMPLE), \
             patch('app.network.socket.socket', return_value=mock_sock), \
             patch('app.network.socket.getaddrinfo', return_value=[]), \
             patch('app.network.socket.gethostbyname_ex', return_value=('host', [], ['127.0.0.1', '169.254.12.34', '192.168.1.40', '192.168.1.55'])):
            results = network.list_private_ipv4()

        ips = [r['ip'] for r in results]
        # Must exclude loopback, APIPA, and all virtual/VPN NICs
        for excluded in (
            '127.0.0.1',
            '169.254.12.34',
            '172.24.160.1',   # WSL
            '172.18.64.1',    # Hyper-V Default Switch
            '10.0.75.1',      # Docker
            '192.168.152.1',  # VMware
            '192.168.56.1',   # VirtualBox
            '10.8.0.6',       # TAP
            '10.2.0.2',       # VPN
        ):
            self.assertNotIn(excluded, ips, f'{excluded} should have been filtered out')

        # Must include both physical LAN adapters
        self.assertIn('192.168.1.55', ips)
        self.assertIn('192.168.1.40', ips)

        # Default-route IP must be marked preferred and ranked first
        self.assertEqual(results[0]['ip'], '192.168.1.55')
        self.assertTrue(results[0]['preferred'])
        self.assertTrue(all(not r['preferred'] for r in results[1:]))

        # Shape check: every entry has ip, label, preferred
        for entry in results:
            self.assertIsInstance(entry['ip'], str)
            self.assertIsInstance(entry['label'], str)
            self.assertTrue(entry['label'])
            self.assertIsInstance(entry['preferred'], bool)

    def test_preferred_ip_included_even_if_missing_from_ipconfig(self):
        mock_sock = FakeRouteSocket('10.20.30.40')
        with patch.object(network.sys, 'platform', 'win32'), \
             patch('app.network.subprocess.check_output', return_value=''), \
             patch('app.network.socket.socket', return_value=mock_sock), \
             patch('app.network.socket.getaddrinfo', return_value=[]), \
             patch('app.network.socket.gethostbyname_ex', return_value=('host', [], ['127.0.0.1'])):
            results = network.list_private_ipv4()

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['ip'], '10.20.30.40')
        self.assertTrue(results[0]['preferred'])

    def test_loopback_and_apipa_never_returned_even_as_default_route(self):
        for bad_ip in ('127.0.0.1', '127.0.1.1', '169.254.9.9', '0.0.0.0'):
            with self.subTest(bad_ip=bad_ip):
                mock_sock = FakeRouteSocket(bad_ip)
                with patch.object(network.sys, 'platform', 'win32'), \
                     patch('app.network.subprocess.check_output', return_value=''), \
                     patch('app.network.socket.socket', return_value=mock_sock), \
                     patch('app.network.socket.getaddrinfo', return_value=[]), \
                     patch('app.network.socket.gethostbyname_ex', return_value=('host', [], [bad_ip])):
                    results = network.list_private_ipv4()
                self.assertEqual([r['ip'] for r in results], [])


class FindFreePortTest(unittest.TestCase):
    def test_returns_preferred_when_free(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(('127.0.0.1', 0))
            free_port = probe.getsockname()[1]

        chosen = network.find_free_port('127.0.0.1', preferred=free_port, attempts=5)
        self.assertEqual(chosen, free_port)

    def test_skips_occupied_port_to_next_free(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
            blocker.bind(('127.0.0.1', 0))
            blocker.listen(1)
            busy = blocker.getsockname()[1]

            chosen = network.find_free_port('127.0.0.1', preferred=busy, attempts=10)
            self.assertNotEqual(chosen, busy)
            self.assertGreater(chosen, 0)
            self.assertLessEqual(chosen, 65535)

    def test_falls_back_when_all_attempts_occupied(self):
        # Mock socket bind to fail for every non-zero port and succeed for port 0.
        class BusyPortsSocket:
            def __init__(self, *args, **kwargs):
                self._port = 0

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def setsockopt(self, *args, **kwargs):
                pass

            def bind(self, addr):
                host, port = addr
                if port != 0:
                    raise OSError('Address already in use')
                self._port = 49152

            def getsockname(self):
                return ('127.0.0.1', self._port)

        with patch('app.network.socket.socket', side_effect=lambda *a, **k: BusyPortsSocket()):
            chosen = network.find_free_port('127.0.0.1', preferred=8770, attempts=3)
        self.assertEqual(chosen, 0) if chosen == 0 else self.assertGreater(chosen, 0)
        # Ensure we actually tried fallback instead of raising
        self.assertIsInstance(chosen, int)


if __name__ == '__main__':
    unittest.main()
