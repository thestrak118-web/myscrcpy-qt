"""v1.3 — «TV qidirish» testlari: mDNS paketlari, SSDP/UPnP, tasniflash, oyna holatlari."""

import http.server
import ipaddress
import os
import struct
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import tv_finder as tf  # noqa: E402
from core.adb_manager import Device  # noqa: E402


# ---------------------------------------------------------------- DNS paket yasash
def rr(name: bytes, rtype: int, rdata: bytes) -> bytes:
    return name + struct.pack(">HHIH", rtype, 0x8001, 120, len(rdata)) + rdata


def txt(**kv) -> bytes:
    return b"".join(bytes([len(x)]) + x for x in (f"{k}={v}".encode() for k, v in kv.items()))


def response(*records: bytes) -> bytes:
    return struct.pack(">6H", 0, 0x8400, 0, len(records), 0, 0) + b"".join(records)


def cast_packet(fn="Mehmonxona TV", md="Chromecast", ca="4101") -> bytes:
    svc = tf.dns_name("_googlecast._tcp.local")            # 12-baytdan boshlanadi
    inst = b"\x0cChromecast-1\xc0\x0c"                      # siqilgan: "Chromecast-1" + pointer(12)
    return response(rr(svc, tf.T_PTR, inst),
                    rr(inst, tf.T_TXT, txt(fn=fn, md=md, ca=ca)),
                    rr(inst, tf.T_SRV, struct.pack(">HHH", 0, 0, 8009) + tf.dns_name("cc-1.local")),
                    rr(tf.dns_name("cc-1.local"), tf.T_A, bytes([192, 168, 1, 40])))


def host_from(*packets: bytes) -> tf.MdnsHost:
    h = tf.MdnsHost()
    for p in packets:
        tf.merge_mdns(h, tf.parse_dns(p))
    return h


class TestMdns(unittest.TestCase):
    def test_query(self):
        q = tf.mdns_query()
        self.assertEqual(struct.unpack(">6H", q[:12]), (0, 0, 4, 0, 0, 0))
        self.assertIn(tf.dns_name("_androidtvremote2._tcp.local") + struct.pack(">HH", 12, 0x8001), q)

    def test_googlecast_with_compression(self):
        h = host_from(cast_packet())
        self.assertEqual(h.services, {"googlecast"})
        self.assertEqual(h.names["googlecast"], "Chromecast-1")
        self.assertEqual((h.txt["fn"], h.txt["md"], h.txt["ca"]), ("Mehmonxona TV", "Chromecast", "4101"))
        self.assertEqual(h.ports["googlecast"], 8009)

    def test_android_tv_remote_and_adb_tls(self):
        atv = tf.dns_name("_androidtvremote2._tcp.local")
        adb = tf.dns_name("_adb-tls-connect._tcp.local")
        inst = tf.dns_name("adb-ABC123-xyz._adb-tls-connect._tcp.local")
        p = response(rr(atv, tf.T_PTR, tf.dns_name("Xiaomi TV._androidtvremote2._tcp.local")),
                     rr(adb, tf.T_PTR, inst),
                     rr(inst, tf.T_SRV, struct.pack(">HHH", 0, 0, 37123) + tf.dns_name("tv.local")))
        h = host_from(p)
        self.assertEqual(h.services, {"androidtvremote2", "adb-tls-connect"})
        self.assertEqual(h.names["androidtvremote2"], "Xiaomi TV")
        c = tf.classify("192.168.1.30", h, None, {}, set(), "")
        self.assertEqual((c.platform, c.is_tv, c.adb_addr, c.name), ("android", True, "192.168.1.30:37123", "Xiaomi TV"))

    def test_malformed_packets_do_not_crash(self):
        good = cast_packet()
        for bad in (b"", b"\x00" * 5, good[:30], good[:-3],
                    struct.pack(">6H", 0, 0x8400, 0, 1, 0, 0) + b"\xc0\x0c" + b"\x00" * 10):   # pointer halqasi
            tf.parse_dns(bad)                       # istisno chiqmasligi kerak
        self.assertEqual(len(tf.parse_dns(good[:-3])), 3)   # oxirgi (A) yozuv chala — oldingilari saqlanadi


SAMSUNG_XML = b"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0"><device>
<deviceType>urn:samsung.com:device:RemoteControlReceiver:1</deviceType>
<friendlyName>[TV] Samsung 7 Series (55)</friendlyName><manufacturer>Samsung Electronics</manufacturer>
<modelName>UE55RU7400</modelName></device></root>"""


class TestSsdp(unittest.TestCase):
    def test_parse_ssdp(self):
        h = tf.parse_ssdp(b"HTTP/1.1 200 OK\r\nST: urn:dial-multiscreen-org:service:dial:1\r\n"
                          b"Location: http://192.168.1.50:8001/dd.xml\r\nSERVER: WebOS/4.1.0 UPnP/1.0\r\n\r\n")
        self.assertEqual(h["location"], "http://192.168.1.50:8001/dd.xml")
        self.assertEqual(h["server"], "WebOS/4.1.0 UPnP/1.0")

    def test_location_only_same_host_http(self):
        self.assertTrue(tf.location_allowed("http://192.168.1.50:8001/dd.xml", "192.168.1.50"))
        self.assertFalse(tf.location_allowed("http://192.168.1.1/dd.xml", "192.168.1.50"))    # boshqa xost
        self.assertFalse(tf.location_allowed("https://192.168.1.50/dd.xml", "192.168.1.50"))
        self.assertFalse(tf.location_allowed("file:///etc/passwd", "192.168.1.50"))
        self.assertFalse(tf.location_allowed("http://[bad", "192.168.1.50"))

    def test_parse_description(self):
        d = tf.parse_description(SAMSUNG_XML)
        self.assertEqual(d["manufacturer"], "Samsung Electronics")
        self.assertEqual(d["modelName"], "UE55RU7400")
        self.assertEqual(tf.parse_description(b"<not xml"), {})

    def test_fetch_description_from_local_server(self):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(SAMSUNG_XML)

            def log_message(self, *_a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            d = tf.fetch_description(f"http://127.0.0.1:{srv.server_port}/dd.xml")
            self.assertEqual(d["friendlyName"], "[TV] Samsung 7 Series (55)")
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(tf.fetch_description("http://127.0.0.1:1/x"), {})   # yopiq port

    def test_parse_neigh(self):
        out = ("192.168.1.1 dev wlan0 lladdr 0c:ef:15:54:5d:60 REACHABLE\n"
               "192.168.1.30 dev wlan0 lladdr 28:6d:cd:11:22:33 STALE\n"
               "192.168.1.99 dev wlan0 FAILED\n"
               "172.17.0.2 dev docker0 lladdr 02:42:ac:11:00:02 STALE\n"
               "fe80::1 dev wlan0 lladdr 0c:ef:15:54:5d:60 router STALE\n")
        self.assertEqual(tf.parse_neigh(out, ipaddress.ip_network("192.168.1.0/24")), ["192.168.1.1", "192.168.1.30"])


def ssdp_host(*targets, server=""):
    return tf.SsdpHost(targets=set(targets), server=server)


DIAL = "urn:dial-multiscreen-org:service:dial:1"


class TestClassify(unittest.TestCase):
    def test_android_tv_without_adb(self):
        h = tf.MdnsHost(services={"androidtvremote2"}, names={"androidtvremote2": "Sony BRAVIA"})
        c = tf.classify("192.168.1.30", h, None, {}, set(), "")
        self.assertEqual((c.platform, c.is_tv, c.adb_addr), ("android", True, ""))

    def test_port_6466_means_android_tv(self):
        c = tf.classify("192.168.1.31", None, None, {}, {6466}, "")
        self.assertEqual((c.platform, c.is_tv), ("android", True))

    def test_cast_speaker_is_not_tv(self):
        h = host_from(cast_packet(fn="Oshxona", md="Google Nest Mini", ca="2052"))
        self.assertIsNone(tf.classify("192.168.1.41", h, None, {}, set(), ""))

    def test_old_chromecast_is_tv_but_not_android(self):
        c = tf.classify("192.168.1.40", host_from(cast_packet()), None, {}, set(), "")
        self.assertEqual((c.platform, c.is_tv, c.name), ("other", True, "Mehmonxona TV"))

    def test_samsung(self):
        c = tf.classify("192.168.1.50", None, ssdp_host(DIAL, "urn:samsung.com:device:RemoteControlReceiver:1"),
                        tf.parse_description(SAMSUNG_XML), set(), "")
        self.assertEqual((c.platform, c.is_tv), ("samsung", True))
        self.assertEqual(c.title, "[TV] Samsung 7 Series (55)")

    def test_lg_webos(self):
        c = tf.classify("192.168.1.51", None, ssdp_host(DIAL, server="WebOS/4.1.0 UPnP/1.0"),
                        {"friendlyName": "Zal TV", "manufacturer": "LG Electronics"}, set(), "")
        self.assertEqual(c.platform, "lg")

    def test_fire_tv_is_android(self):
        c = tf.classify("192.168.1.52", None, ssdp_host(DIAL), {"manufacturer": "Amazon", "modelName": "AFTMM"},
                        set(), "")
        self.assertEqual(c.platform, "android")

    def test_artel_renderer_is_tv(self):     # O'zbekiston brendi
        c = tf.classify("192.168.1.53", None, ssdp_host("urn:schemas-upnp-org:device:MediaRenderer:1"),
                        {"manufacturer": "Artel", "friendlyName": "Artel UA43H3502"}, set(), "")
        self.assertTrue(c.is_tv)

    def test_pc_media_renderer_is_not_tv(self):
        self.assertIsNone(tf.classify("192.168.1.2", None, ssdp_host("urn:schemas-upnp-org:device:MediaRenderer:1"),
                                      {"manufacturer": "Microsoft Corporation"}, set(), ""))

    def test_phone_with_adb_listed_but_not_tv(self):
        c = tf.classify("192.168.1.14", tf.MdnsHost(services={"adb"}, ports={"adb": 5555}), None, {}, set(),
                        "192.168.1.14:5555")
        self.assertEqual((c.is_tv, c.platform, c.adb_addr), (False, "android", "192.168.1.14:5555"))

    def test_nothing(self):
        self.assertIsNone(tf.classify("192.168.1.3", None, None, {}, set(), ""))


class TestFindTvsMerge(unittest.TestCase):
    def test_merge_all_sources(self):
        net = ipaddress.IPv4Interface("192.168.1.16/24")
        mdns = {"192.168.1.30": tf.MdnsHost(services={"androidtvremote2"}, names={"androidtvremote2": "Mi TV"}),
                "192.168.1.16": tf.MdnsHost(services={"adb"})}                      # o'zimiz — tashlanadi
        ssdp = {"192.168.1.50": tf.SsdpHost(targets={DIAL}, locations={"http://192.168.1.50:8001/dd.xml",
                                                                       "http://10.0.0.1/evil.xml"})}
        fetched = []

        def fake_fetch(url):
            fetched.append(url)
            return tf.parse_description(SAMSUNG_XML)

        neigh = mock.Mock(stdout="192.168.1.30 dev wlan0 lladdr aa:bb:cc:dd:ee:01 REACHABLE\n"
                                 "192.168.1.14 dev wlan0 lladdr aa:bb:cc:dd:ee:02 REACHABLE\n")
        with mock.patch.object(tf.discovery, "local_networks", return_value=[net]), \
                mock.patch.object(tf, "mdns_browse", return_value=mdns), \
                mock.patch.object(tf, "ssdp_search", return_value=ssdp), \
                mock.patch.object(tf.discovery, "scan_hosts", return_value=["192.168.1.14:5555"]), \
                mock.patch.object(tf.subprocess, "run", return_value=neigh), \
                mock.patch.object(tf, "port_open", side_effect=lambda h, p: (h, p) == ("192.168.1.30", 6466)), \
                mock.patch.object(tf, "fetch_description", side_effect=fake_fetch):
            res = tf.find_tvs()
        self.assertEqual(fetched, ["http://192.168.1.50:8001/dd.xml"])      # boshqa xostga so'rov yo'q
        by_ip = {c.ip: c for c in res.candidates}
        self.assertEqual(sorted(by_ip), ["192.168.1.14", "192.168.1.30", "192.168.1.50"])
        self.assertEqual(by_ip["192.168.1.30"].platform, "android")
        self.assertIn("androidtv", by_ip["192.168.1.30"].signals)
        self.assertEqual(by_ip["192.168.1.50"].platform, "samsung")
        self.assertFalse(by_ip["192.168.1.14"].is_tv)
        self.assertEqual(res.networks, ["192.168.1.0/24"])
        self.assertEqual(res.scanned, 253)


class TestRowState(unittest.TestCase):
    def setUp(self):
        self.tv = tf.TvCandidate("192.168.1.30", name="Mi TV", platform="android", is_tv=True,
                                 adb_addr="192.168.1.30:5555")

    def test_ready(self):
        icon, kind, _text, action = __import__("ui.tv_search", fromlist=["row_state"]).row_state(
            self.tv, {"192.168.1.30:5555": Device("192.168.1.30:5555", "device")}, {})
        self.assertEqual((icon, kind, action), ("✅", "Android TV", "Ko'rsatish"))

    def test_states(self):
        from ui.tv_search import row_state
        un = {"192.168.1.30:5555": Device("192.168.1.30:5555", "unauthorized")}
        self.assertEqual(row_state(self.tv, un, {})[0], "⏳")
        self.assertEqual(row_state(self.tv, {}, {})[3], "Ulash")
        no_adb = tf.TvCandidate("192.168.1.31", platform="android", is_tv=True)
        self.assertEqual(row_state(no_adb, {}, {})[:1] + row_state(no_adb, {}, {})[3:], ("⚠", None))
        sam = tf.TvCandidate("192.168.1.50", platform="samsung", is_tv=True)
        self.assertEqual(row_state(sam, {}, {})[::3], ("✅", "Pult"))     # 1.4.6: pult orqali boshqariladi
        phone = tf.TvCandidate("192.168.1.14", platform="android", adb_addr="192.168.1.14:5555")
        devs = {"192.168.1.14:5555": Device("192.168.1.14:5555", "device")}
        self.assertEqual(row_state(phone, devs, {"192.168.1.14:5555": False})[1], "Telefon / planshet (ADB)")

    def test_currently_shown_device(self):
        from ui.tv_search import row_state
        devs = {"192.168.1.30:5555": Device("192.168.1.30:5555", "device")}
        self.assertEqual(row_state(self.tv, devs, {}, {"192.168.1.30:5555"})[::3], ("▶", "Oynaga o'tish"))

    def test_device_matched_by_ip_when_port_differs(self):   # mDNS orqali boshqa port bilan ulangan
        from ui.tv_search import row_state
        tv = tf.TvCandidate("192.168.1.30", platform="android", is_tv=True)
        devs = {"192.168.1.30:41234": Device("192.168.1.30:41234", "device")}
        self.assertEqual(row_state(tv, devs, {})[3], "Ko'rsatish")


class TestDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_render_and_connect_button(self):
        from PyQt6.QtWidgets import QPushButton
        from ui.tv_search import TvSearchDialog
        dlg = TvSearchDialog(lambda *a, **k: None, lambda: {}, {})
        dlg.result = tf.TvSearchResult(candidates=[
            tf.TvCandidate("192.168.1.30", name="Mi TV", platform="android", is_tv=True, adb_addr="192.168.1.30:5555"),
            tf.TvCandidate("192.168.1.50", name="Samsung", platform="samsung", is_tv=True)],
            networks=["192.168.1.0/24"], scanned=253, seconds=3.2)
        dlg.show()
        dlg.render()
        got, remote = [], []
        dlg.connect_requested.connect(got.append)
        dlg.remote_requested.connect(remote.append)
        buttons = [b for b in dlg.list_box.findChildren(QPushButton)]
        self.assertEqual([b.text().strip() for b in buttons], ["Ulash", "Pult"])   # Samsung — pult
        buttons[0].click()
        self.assertEqual(got, ["192.168.1.30:5555"])
        self.assertFalse(dlg.isVisible(), "tugma bosilgach oyna o'zi yopilishi kerak")
        self.assertIn("televizor: 2", dlg.status.text())
        dlg.show()
        buttons[1].click()
        self.assertEqual([(c.ip, c.platform) for c in remote], [("192.168.1.50", "samsung")])
        self.assertFalse(dlg.isVisible())

    def test_active_device_and_problem_reopens(self):
        from PyQt6.QtWidgets import QPushButton
        from ui.tv_search import TvSearchDialog
        devs = {"192.168.1.14:5555": Device("192.168.1.14:5555", "device", "SM_N986N")}
        dlg = TvSearchDialog(lambda *a, **k: None, lambda: devs, {}, active=lambda: {"192.168.1.14:5555"})
        dlg.result = tf.TvSearchResult(candidates=[
            tf.TvCandidate("192.168.1.14", platform="android", adb_addr="192.168.1.14:5555")], scanned=253)
        dlg.render()
        self.assertEqual([b.text() for b in dlg.list_box.findChildren(QPushButton)], ["Oynaga o'tish"])
        dlg.hide()
        dlg.show_problem("192.168.1.30:5555: qurilma ruxsat bermadi")
        self.assertTrue(dlg.isVisible())
        self.assertFalse(dlg.problem.isHidden())
        self.assertTrue(dlg.problem.text().startswith("192.168.1.30:5555"))

    def test_empty_result_message(self):
        from ui.tv_search import TvSearchDialog
        dlg = TvSearchDialog(lambda *a, **k: None, lambda: {}, {})
        dlg.result = tf.TvSearchResult(networks=["192.168.1.0/24"], scanned=253, seconds=3.0)
        dlg.render()
        self.assertIn("Televizor topilmadi", dlg.status.text())
        self.assertEqual(dlg.pages.currentIndex(), dlg.PAGE_EMPTY)
        self.assertTrue(dlg.help_btn.isChecked())                  # ADB yo'riqnomasi o'zi ochiladi

    def test_search_progress_steps(self):
        from ui.tv_search import TvSearchDialog, step_index
        self.assertEqual(step_index("ADB porti tekshirilmoqda (253 manzil)..."), 0)
        self.assertEqual(step_index("Televizor xizmatlari tekshirilmoqda..."), 1)
        self.assertEqual(step_index("Qurilma nomlari olinmoqda..."), 2)
        self.assertEqual(step_index("boshqa"), -1)
        started = []
        dlg = TvSearchDialog(lambda *a, **k: started.append(a), lambda: {}, {})
        dlg.search()
        self.assertTrue(dlg.searching and started)
        self.assertEqual(dlg.pages.currentIndex(), dlg.PAGE_SEARCH)
        self.assertFalse(dlg.again_btn.isEnabled())
        dlg._on_progress("Televizor xizmatlari tekshirilmoqda...")
        self.assertIn("✓", dlg.step_labels[0].text())
        self.assertIn("<b>", dlg.step_labels[1].text())
        dlg._on_result(tf.TvSearchResult(candidates=[
            tf.TvCandidate("192.168.1.30", name="Mi TV", platform="android", is_tv=True,
                           adb_addr="192.168.1.30:5555")], scanned=253))
        self.assertEqual(dlg.pages.currentIndex(), dlg.PAGE_LIST)
        self.assertFalse(dlg.help_btn.isChecked())                 # hammasi tayyor — yordam yopiq
        self.assertTrue(dlg.again_btn.isEnabled())

    def test_non_android_tv_gets_remote(self):
        from ui.tv_search import row_state
        webos = tf.TvCandidate("192.168.1.19", name="webOS TV 65QW700U", platform="lg", is_tv=True)
        icon, kind, text, action = row_state(webos, {}, {})
        self.assertEqual((icon, action), ("✅", "Pult"))
        self.assertIn("webOS", kind)
        self.assertIn("Pult", text)


if __name__ == "__main__":
    unittest.main()
