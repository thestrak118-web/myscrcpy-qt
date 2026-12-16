"""v1.3 — Android TV qo'llab-quvvatlash testlari: TV'ni aniqlash, IP tanlash, juftlash, pult."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import control_protocol as cp  # noqa: E402
from core.adb_manager import AdbError, AdbManager, looks_like_tv, pick_lan_ip, wifi_error_hint  # noqa: E402

FEATURES_TV = "feature:android.hardware.wifi\nfeature:android.software.leanback\nfeature:android.software.live_tv\n"
FEATURES_PHONE = "feature:android.hardware.telephony\nfeature:android.hardware.touchscreen\n"


class TestLooksLikeTv(unittest.TestCase):
    def test_characteristics_tv(self):
        self.assertTrue(looks_like_tv("tv", ""))
        self.assertTrue(looks_like_tv("nosdcard,tv", ""))
        self.assertTrue(looks_like_tv(" TV \n", ""))

    def test_leanback_feature(self):
        self.assertTrue(looks_like_tv("default", FEATURES_TV))
        self.assertTrue(looks_like_tv("", "feature:android.software.leanback_only"))
        self.assertTrue(looks_like_tv("", "feature:android.hardware.type.television"))

    def test_phone_and_tablet_are_not_tv(self):
        self.assertFalse(looks_like_tv("default", FEATURES_PHONE))
        self.assertFalse(looks_like_tv("nosdcard", ""))
        self.assertFalse(looks_like_tv("tablet", FEATURES_PHONE))
        self.assertFalse(looks_like_tv("", ""))

    def test_not_fooled_by_substring(self):   # "tv" boshqa so'z ichida bo'lsa — TV emas
        self.assertFalse(looks_like_tv("stv_custom", ""))


IP_PHONE = """1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN group default qlen 1000
    inet 127.0.0.1/8 scope host lo
       valid_lft forever preferred_lft forever
12: rmnet_data0: <UP,LOWER_UP> mtu 1500 qdisc mq state UNKNOWN group default qlen 1000
    inet 10.71.4.18/30 scope global rmnet_data0
30: wlan0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc mq state UP group default qlen 3000
    inet 192.168.1.20/24 brd 192.168.1.255 scope global wlan0
"""

IP_TV_ETHERNET = """1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536
    inet 127.0.0.1/8 scope host lo
2: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500
    inet 192.168.0.105/24 brd 192.168.0.255 scope global eth0
3: wlan0: <NO-CARRIER,BROADCAST,MULTICAST,UP> mtu 1500
"""


class TestPickLanIp(unittest.TestCase):
    def test_phone_prefers_wifi_over_mobile_data(self):
        self.assertEqual(pick_lan_ip(IP_PHONE), "192.168.1.20")

    def test_tv_on_ethernet(self):     # oldingi versiya faqat wlan0'ni qidirardi — TV'da xato berardi
        self.assertEqual(pick_lan_ip(IP_TV_ETHERNET), "192.168.0.105")

    def test_wifi_preferred_when_both(self):
        both = IP_TV_ETHERNET.replace("3: wlan0: <NO-CARRIER,BROADCAST,MULTICAST,UP> mtu 1500\n",
                                      "3: wlan0: <UP> mtu 1500\n    inet 192.168.0.50/24 scope global wlan0\n")
        self.assertEqual(pick_lan_ip(both), "192.168.0.50")

    def test_nothing_usable(self):
        self.assertIsNone(pick_lan_ip("1: lo: <LOOPBACK>\n    inet 127.0.0.1/8 scope host lo\n"))
        self.assertIsNone(pick_lan_ip("2: wlan0: <UP>\n    inet 169.254.3.4/16 scope link wlan0\n"))
        self.assertIsNone(pick_lan_ip(""))

    def test_interface_with_peer_suffix(self):   # "eth0@if5" ko'rinishi (konteyner/emulyator)
        self.assertEqual(pick_lan_ip("7: eth0@if5: <UP>\n    inet 10.0.2.15/24 scope global eth0\n"), "10.0.2.15")


class TestAdbManagerTv(unittest.TestCase):
    def setUp(self):
        self.adb = AdbManager(adb_path="adb")

    def test_is_tv_by_characteristics_skips_feature_query(self):
        with mock.patch.object(self.adb, "run", return_value="tv") as run:
            self.assertTrue(self.adb.is_tv("X"))
        self.assertEqual(run.call_count, 1)

    def test_is_tv_by_features(self):
        with mock.patch.object(self.adb, "run", side_effect=["default", FEATURES_TV]):
            self.assertTrue(self.adb.is_tv("X"))

    def test_phone(self):
        with mock.patch.object(self.adb, "run", side_effect=["default", FEATURES_PHONE]):
            self.assertFalse(self.adb.is_tv("X"))

    def test_adb_error_is_unknown_not_phone(self):
        # Vaqtinchalik xato TV'ni «telefon» deb keshga yozib qo'ymasligi kerak
        with mock.patch.object(self.adb, "run", side_effect=AdbError("device offline")):
            self.assertIsNone(self.adb.is_tv("X"))

    def test_enable_wifi_uses_ethernet_ip(self):
        calls = []

        def fake_run(*args, serial=None, timeout=30):
            calls.append(args)
            if args[:2] == ("shell", "ip"):
                return IP_TV_ETHERNET
            return ""

        with mock.patch.object(self.adb, "run", side_effect=fake_run), \
                mock.patch.object(self.adb, "connect_wifi", return_value="192.168.0.105:5555") as conn, \
                mock.patch.object(self.adb, "is_stable", return_value=True), \
                mock.patch("core.adb_manager.time.sleep"):
            self.assertEqual(self.adb.enable_wifi("USB123"), "192.168.0.105:5555")
        conn.assert_called_with("192.168.0.105:5555")
        self.assertIn(("tcpip", "5555"), calls)

    def test_enable_wifi_without_network(self):
        with mock.patch.object(self.adb, "run", return_value="1: lo: <LOOPBACK>\n    inet 127.0.0.1/8\n"):
            with self.assertRaisesRegex(AdbError, "tarmoqqa"):
                self.adb.enable_wifi("USB123")


class TestPairValidation(unittest.TestCase):
    """Noto'g'ri kiritilgan ma'lumot adb'ga yuborilmasligi kerak (BVA / EP)."""

    def setUp(self):
        self.adb = AdbManager(adb_path="adb")

    def check_rejected(self, address, code):
        with mock.patch.object(self.adb, "run") as run:
            with self.assertRaises(AdbError):
                self.adb.pair(address, code)
        run.assert_not_called()

    def test_code_boundaries(self):
        self.check_rejected("192.168.1.20:37123", "12345")     # 5 raqam
        self.check_rejected("192.168.1.20:37123", "1234567")   # 7 raqam
        self.check_rejected("192.168.1.20:37123", "12a456")    # harf
        self.check_rejected("192.168.1.20:37123", "")

    def test_address_needs_port(self):
        self.check_rejected("192.168.1.20", "123456")
        self.check_rejected("192.168.1.20:", "123456")
        self.check_rejected("192.168.1.20:37123; rm -rf /", "123456")

    def test_valid_pair(self):
        with mock.patch.object(self.adb, "run", return_value="Successfully paired to 192.168.1.20:37123 [guid=x]") as run:
            self.adb.pair(" 192.168.1.20:37123 ", " 123456 ")
        run.assert_called_once_with("pair", "192.168.1.20:37123", "123456", timeout=25)

    def test_wrong_code_message(self):
        with mock.patch.object(self.adb, "run", return_value="Failed: Wrong password or connection was dropped."):
            with self.assertRaisesRegex(AdbError, "kodi noto'g'ri"):
                self.adb.pair("192.168.1.20:37123", "123456")


class TestWifiHints(unittest.TestCase):
    def test_refused_mentions_tv(self):
        msg = wifi_error_hint("192.168.0.105:5555", "failed to connect to '192.168.0.105:5555': Connection refused")
        self.assertIn("Android TV", msg)

    def test_unauthorized(self):
        msg = wifi_error_hint("192.168.0.105:5555", "failed to authenticate to 192.168.0.105:5555")
        self.assertIn("ruxsat", msg)


class TestTvKeycodes(unittest.TestCase):
    """Android KeyEvent qiymatlari (developer.android.com/reference/android/view/KeyEvent)."""

    def test_values(self):
        expected = {"DPAD_CENTER": 23, "MEDIA_PLAY_PAUSE": 85, "MEDIA_NEXT": 87, "MEDIA_PREVIOUS": 88,
                    "MEDIA_REWIND": 89, "MEDIA_FAST_FORWARD": 90, "VOLUME_MUTE": 164,
                    "CHANNEL_UP": 166, "CHANNEL_DOWN": 167, "SETTINGS": 176}
        for name, value in expected.items():
            self.assertEqual(int(cp.Keycode[name]), value, name)

    def test_dpad_center_message(self):
        data = cp.inject_keycode(cp.KeyAction.DOWN, cp.Keycode.DPAD_CENTER)
        self.assertEqual(data, bytes([0, 0, 0, 0, 0, 23, 0, 0, 0, 0, 0, 0, 0, 0]))


class TestTvRemoteWidget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_buttons_emit_keycodes_and_take_no_focus(self):
        from PyQt6.QtCore import Qt
        from ui.tv_remote import GROUPS, TvRemote
        remote = TvRemote()
        got = []
        remote.key_pressed.connect(got.append)
        codes = [int(c) for group in GROUPS for _k, _t, c, _r in group]
        self.assertEqual(len(codes), len(set(codes)), "bir xil keycode ikki tugmada")
        for code in codes:
            b = remote.buttons[code]
            self.assertEqual(b.focusPolicy(), Qt.FocusPolicy.NoFocus)
            b.click()
        self.assertEqual(got, codes)

    def test_navigation_buttons_repeat(self):
        from ui.tv_remote import TvRemote
        remote = TvRemote()
        for code in (cp.Keycode.DPAD_UP, cp.Keycode.DPAD_DOWN, cp.Keycode.DPAD_LEFT, cp.Keycode.DPAD_RIGHT):
            self.assertTrue(remote.buttons[int(code)].autoRepeat())
        self.assertFalse(remote.buttons[int(cp.Keycode.DPAD_CENTER)].autoRepeat())   # OK ikki marta bosilmasin


if __name__ == "__main__":
    unittest.main()
