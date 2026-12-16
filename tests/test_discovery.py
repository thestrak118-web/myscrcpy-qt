"""v1.3 — tarmoqdan avtomatik topish testlari (soxta adbd va soxta HTTP server localhost'da)."""

import ipaddress
import os
import socket
import struct
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import discovery as d  # noqa: E402
from core.adb_manager import AdbError, AdbManager  # noqa: E402


class FakeServer:
    """localhost'da bir martalik TCP server: kelgan ma'lumotni saqlaydi va `reply` ni qaytaradi."""

    def __init__(self, reply: bytes):
        self.reply = reply
        self.received = b""
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        try:
            while True:
                conn, _ = self.sock.accept()
                with conn:
                    conn.settimeout(2)
                    try:
                        self.received += conn.recv(4096)
                        conn.sendall(self.reply)
                    except OSError:
                        pass
        except OSError:
            pass

    def close(self):
        self.sock.close()


def auth_reply() -> bytes:   # adbd'ning haqiqiy javobi: AUTH TOKEN(1) + 20 baytli token
    token = bytes(range(20))
    return d.adb_packet(d.A_AUTH, 1, 0, token)


class TestAdbPacket(unittest.TestCase):
    def test_cnxn_probe_format(self):
        p = d.CNXN_PROBE
        cmd, ver, maxdata, length, crc, magic = struct.unpack("<6I", p[:24])
        self.assertEqual(p[:4], b"CNXN")
        self.assertEqual((ver, maxdata, length), (0x01000001, 1024 * 1024, 7))
        self.assertEqual(magic, cmd ^ 0xFFFFFFFF)
        self.assertEqual(crc, sum(b"host::\0"))
        self.assertEqual(p[24:], b"host::\0")

    def test_is_adb_reply(self):
        self.assertTrue(d.is_adb_reply(auth_reply()))
        self.assertTrue(d.is_adb_reply(d.adb_packet(d.A_CNXN, 1, 2, b"device::")))
        self.assertTrue(d.is_adb_reply(d.adb_packet(d.A_STLS, 1, 0, b"")))
        self.assertFalse(d.is_adb_reply(b"HTTP/1.1 400 Bad Request\r\n\r\n"))
        self.assertFalse(d.is_adb_reply(auth_reply()[:23]))           # chala sarlavha
        bad_magic = bytearray(auth_reply())
        bad_magic[20] ^= 0xFF
        self.assertFalse(d.is_adb_reply(bytes(bad_magic)))


class TestProbe(unittest.TestCase):
    def test_real_adb_like_server(self):
        srv = FakeServer(auth_reply())
        try:
            self.assertTrue(d.probe_adb("127.0.0.1", srv.port))
            self.assertTrue(srv.received.startswith(b"CNXN"))
        finally:
            srv.close()

    def test_other_service_on_port_is_ignored(self):
        srv = FakeServer(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        try:
            self.assertFalse(d.probe_adb("127.0.0.1", srv.port))
        finally:
            srv.close()

    def test_closed_port(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.assertFalse(d.probe_adb("127.0.0.1", port))

    def test_scan_hosts(self):
        srv = FakeServer(auth_reply())
        try:
            self.assertEqual(d.scan_hosts(["127.0.0.1"], port=srv.port), [f"127.0.0.1:{srv.port}"])
            self.assertEqual(d.scan_hosts([], port=srv.port), [])
        finally:
            srv.close()


IP_ADDR = """1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever
3: wlan0    inet 192.168.1.16/24 brd 192.168.1.255 scope global dynamic noprefixroute wlan0\\       valid_lft 80000sec
4: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\\       valid_lft forever
7: tun0    inet 10.8.0.2/24 scope global tun0\\       valid_lft forever
9: eth1@if8    inet 10.0.5.20/24 scope global eth1\\       valid_lft forever
"""
ROUTE = "default via 192.168.1.1 dev wlan0 proto dhcp src 192.168.1.16 metric 600\n"


class TestNetworks(unittest.TestCase):
    def test_parse_ip_addr(self):
        got = d.parse_ip_addr(IP_ADDR)
        self.assertEqual([n for n, _ in got], ["lo", "wlan0", "docker0", "tun0", "eth1"])
        self.assertEqual(str(got[1][1]), "192.168.1.16/24")

    def test_default_route_interface_only(self):   # docker/VPN skanerlanmaydi
        nets = d.pick_networks(d.parse_ip_addr(IP_ADDR), d.parse_default_ifaces(ROUTE))
        self.assertEqual([str(n) for n in nets], ["192.168.1.16/24"])

    def test_no_default_route_skips_virtual(self):
        nets = d.pick_networks(d.parse_ip_addr(IP_ADDR), set())
        self.assertEqual([str(n) for n in nets], ["192.168.1.16/24", "10.0.5.20/24"])

    def test_public_ip_not_scanned(self):
        nets = d.pick_networks([("eth0", ipaddress.IPv4Interface("8.8.4.4/24"))], {"eth0"})
        self.assertEqual(nets, [])

    def test_hosts_to_scan_excludes_self(self):
        hosts = d.hosts_to_scan(ipaddress.IPv4Interface("192.168.1.16/24"))
        self.assertEqual(len(hosts), 253)
        self.assertNotIn("192.168.1.16", hosts)
        self.assertEqual((hosts[0], hosts[-1]), ("192.168.1.1", "192.168.1.254"))

    def test_big_network_limited_to_own_24(self):   # /16 = 65 534 manzil — faqat o'z /24 qismi
        hosts = d.hosts_to_scan(ipaddress.IPv4Interface("10.20.30.40/16"))
        self.assertEqual(len(hosts), 253)
        self.assertTrue(all(h.startswith("10.20.30.") for h in hosts))


MDNS = """List of discovered mdns services
adb-R58M1234-AbCdEf\t_adb-tls-connect._tcp\t192.168.1.20:37689
adb-R58M1234-AbCdEf\t_adb-tls-pairing._tcp\t192.168.1.20:40111
adb-TV998877\t_adb._tcp\t192.168.1.30:5555
"""


class TestFindAndConnect(unittest.TestCase):
    def setUp(self):
        self.adb = AdbManager(adb_path="adb")
        self.connects = []

    def fake_run(self, connect_out):
        def run(*args, serial=None, timeout=30):
            if args[:2] == ("mdns", "services"):
                return MDNS
            if args[0] == "connect":
                self.connects.append(args[1])
                out = connect_out(args[1])
                if isinstance(out, Exception):
                    raise out
                return out
            raise AssertionError(args)
        return run

    def test_parse_mdns(self):
        got = d.parse_mdns_services(MDNS)
        self.assertEqual(len(got), 3)
        self.assertEqual(got[0], ("adb-R58M1234-AbCdEf", "_adb-tls-connect._tcp", "192.168.1.20:37689"))

    def test_mdns_connect_services_only_and_status(self):
        outs = {"192.168.1.20:37689": "connected to 192.168.1.20:37689",
                "192.168.1.30:5555": "failed to authenticate to 192.168.1.30:5555"}
        with mock.patch.object(self.adb, "run", side_effect=self.fake_run(outs.get)):
            res = d.find_and_connect(self.adb, set(), {}, networks=[], now=1000.0)
        self.assertEqual(self.connects, ["192.168.1.20:37689", "192.168.1.30:5555"])   # pairing porti emas
        self.assertEqual(res.connected, ["192.168.1.20:37689"])
        self.assertEqual(res.unauthorized, ["192.168.1.30:5555"])

    def test_already_known_devices_are_skipped(self):
        known = {"adb-R58M1234-AbCdEf._adb-tls-connect._tcp", "192.168.1.30:5555"}
        with mock.patch.object(self.adb, "run", side_effect=self.fake_run(lambda a: "connected to " + a)):
            res = d.find_and_connect(self.adb, known, {}, networks=[], now=1000.0)
        self.assertEqual(self.connects, [])
        self.assertEqual(res.connected, [])

    def test_cooldown_and_force(self):
        attempted = {}
        refused = AdbError("adb connect: failed to connect to '192.168.1.30:5555': Connection refused")

        def out(addr):
            return refused if addr.endswith(":5555") else "connected to " + addr

        with mock.patch.object(self.adb, "run", side_effect=self.fake_run(out)):
            r1 = d.find_and_connect(self.adb, set(), attempted, networks=[], now=1000.0)
            self.assertIn("192.168.1.30:5555", r1.failed)
            n = len(self.connects)
            d.find_and_connect(self.adb, set(), attempted, networks=[], now=1000.0 + 60)   # 1 daqiqadan keyin
            self.assertEqual(len(self.connects), n, "avtomatik rejimda darhol qayta urinmasligi kerak")
            d.find_and_connect(self.adb, set(), attempted, networks=[], now=1000.0 + 60, force=True)
            self.assertEqual(len(self.connects), n + 2, "⟳ (force) bosilganda qayta urinadi")
            d.find_and_connect(self.adb, set(), attempted, networks=[], now=1000.0 + 60 + d.RETRY_AFTER)
            self.assertEqual(len(self.connects), n + 4, "RETRY_AFTER dan keyin yana urinadi")

    def test_scan_results_merged_without_duplicates(self):
        srv = FakeServer(auth_reply())
        try:
            nets = [ipaddress.IPv4Interface("127.0.0.5/32")]
            with mock.patch.object(d, "hosts_to_scan", return_value=["127.0.0.1"]), \
                    mock.patch.object(d, "ADB_PORT", srv.port), \
                    mock.patch.object(d, "scan_hosts", side_effect=lambda hosts: [f"{h}:{srv.port}" for h in hosts
                                                                                if d.probe_adb(h, srv.port)]), \
                    mock.patch.object(self.adb, "run", side_effect=self.fake_run(lambda a: "connected to " + a)):
                res = d.find_and_connect(self.adb, set(), {}, networks=nets, now=0.0)
            self.assertIn(f"127.0.0.1:{srv.port}", res.connected)
            self.assertEqual(len(res.connected), len(set(res.connected)))
            self.assertEqual(res.scanned, 1)
        finally:
            srv.close()

    def test_mdns_failure_does_not_break_scan(self):
        def run(*args, serial=None, timeout=30):
            raise AdbError("adb mdns: unknown command")
        with mock.patch.object(self.adb, "run", side_effect=run):
            res = d.find_and_connect(self.adb, set(), {}, networks=[], now=0.0)
        self.assertEqual((res.connected, res.unauthorized, res.failed), ([], [], {}))


if __name__ == "__main__":
    unittest.main()
