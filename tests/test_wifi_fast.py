"""v1.3.3 — Wi-Fi tezkor rejimi: sozlamalarni chegaralash, chastota, ulanishda qo'llanishi."""

import argparse
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.adb_manager import AdbError, AdbManager, Device, parse_wifi_frequency  # noqa: E402
from core.session import wifi_profile  # noqa: E402

M = 1_000_000


class TestWifiProfile(unittest.TestCase):
    def test_heavy_settings_are_limited(self):      # foydalanuvchining sozlamasi: Asl, 16M, 120fps
        self.assertEqual(wifi_profile(0, 16 * M, 120), (1920, 8 * M, 60))

    def test_light_settings_unchanged(self):
        self.assertEqual(wifi_profile(1280, 4 * M, 30), (1280, 4 * M, 30))
        self.assertEqual(wifi_profile(720, 2 * M, 60), (720, 2 * M, 60))

    def test_boundaries(self):                       # BVA: aynan chegarada va bir pog'ona ustida
        self.assertEqual(wifi_profile(1920, 8 * M, 60), (1920, 8 * M, 60))
        self.assertEqual(wifi_profile(1921, 8 * M + 1, 61), (1920, 8 * M, 60))
        self.assertEqual(wifi_profile(2560, 4 * M, 90), (1920, 4 * M, 60))


class TestWifiFrequency(unittest.TestCase):
    LINE = ('mWifiInfo SSID: "Uy_WiFi", BSSID: 0c:ef:15:54:5d:60, MAC: 02:00:00:00:00:00, Security type: 2, '
            'Supplicant state: COMPLETED, Wi-Fi standard: 4, RSSI: -44, Link speed: 172Mbps, Tx Link speed: '
            '172Mbps, Max Supported Tx Link speed: 573Mbps, Rx Link speed: 206Mbps, Frequency: 2422MHz, Net ID: 3')

    def test_parse(self):
        self.assertEqual(parse_wifi_frequency(self.LINE), 2422)
        self.assertEqual(parse_wifi_frequency(self.LINE.replace("2422", "5785")), 5785)
        self.assertIsNone(parse_wifi_frequency("mWifiInfo SSID: <unknown ssid>, Frequency: -1MHz"))
        self.assertIsNone(parse_wifi_frequency(""))

    def test_adb_call(self):
        adb = AdbManager(adb_path="adb")
        with mock.patch.object(adb, "run", return_value=self.LINE) as run:
            self.assertEqual(adb.wifi_frequency("X"), 2422)
        run.assert_called_once_with("shell", "dumpsys wifi | grep -m1 mWifiInfo", serial="X", timeout=8)
        with mock.patch.object(adb, "run", side_effect=AdbError("offline")):
            self.assertIsNone(adb.wifi_frequency("X"))


class TestConnectAppliesProfile(unittest.TestCase):
    """toggle_connection() serverga qanday sozlama yuborishini tekshiradi (haqiqiy ulanishsiz)."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtCore import QSettings
        from PyQt6.QtWidgets import QApplication
        cls.tmp = tempfile.TemporaryDirectory()
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, cls.tmp.name)
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def make_window(self):
        from PyQt6.QtCore import QSettings
        from ui import main_window as mw
        QSettings("myscrcpy", "myscrcpy-qt").clear()   # har bir test toza sozlamalar bilan
        adb = mock.Mock(spec=AdbManager)
        adb.devices.return_value = []
        win = mw.MainWindow(adb, argparse.Namespace(serial=None, max_size=0, bit_rate=16 * M, max_fps=120,
                                                    connect=False, all=False, x11=False))
        win.refresh_timer.stop()
        win.discover_timer.stop()
        win.run_task = lambda *a, **k: None          # ulanish fonda boshlanmasin
        self.addCleanup(lambda: setattr(win, "_closing", True))
        return mw, win

    def connect(self, mw, win, dev):
        win._fill_devices([dev])
        captured = []
        with mock.patch.object(mw, "ScrcpySession", side_effect=lambda adb, serial, cfg: captured.append(cfg) or mock.Mock()):
            win.toggle_connection()
        win.connecting = False
        return captured[0]

    def test_wifi_device_gets_fast_profile(self):
        mw, win = self.make_window()
        cfg = self.connect(mw, win, Device("192.168.1.14:5555", "device", "SM_N986N"))
        self.assertEqual((cfg.max_size, cfg.bit_rate, cfg.max_fps), (1920, 8 * M, 60))
        self.assertTrue(win._fast_wifi_active)
        self.assertIn("⚡ Wi-Fi tez rejim", win._profile_note)
        self.assertNotIn("o'chirish", win._profile_note)       # o'chirish tugmasi yo'q — maslahat ham yo'q

    def test_usb_device_keeps_user_settings(self):
        mw, win = self.make_window()
        cfg = self.connect(mw, win, Device("R58M1234", "device", "SM_N986N"))
        self.assertEqual((cfg.max_size, cfg.bit_rate, cfg.max_fps), (0, 16 * M, 120))
        self.assertFalse(win._fast_wifi_active)

    def test_no_toggle_always_automatic(self):
        """1.3.4: «⚡ Wi-Fi» tugmasi yo'q; eski sozlama fast_wifi=false bo'lsa ham Wi-Fi tez rejimda."""
        from PyQt6.QtCore import QSettings
        mw, win = self.make_window()
        self.assertFalse(hasattr(win, "fastwifi_cb"))
        from PyQt6.QtWidgets import QCheckBox
        chips = [w.text() for cls in (mw.QPushButton, QCheckBox, mw.QToolButton) for w in win.findChildren(cls)]
        chips += [a.text() for a in win.wifi_menu.actions()]
        self.assertFalse(any("⚡" in t for t in chips), chips)
        QSettings("myscrcpy", "myscrcpy-qt").setValue("fast_wifi", False)   # 1.3.3 dan qolgan sozlama
        win._restore_settings()
        cfg = self.connect(mw, win, Device("192.168.1.14:5555", "device", "SM_N986N"))
        self.assertEqual((cfg.max_size, cfg.bit_rate, cfg.max_fps), (1920, 8 * M, 60))
        win._save_settings()
        self.assertFalse(QSettings("myscrcpy", "myscrcpy-qt").contains("fast_wifi"))   # eski kalit tozalandi

    def test_wifi_smaller_choice_kept(self):
        mw, win = self.make_window()
        win.size_combo.setCurrentIndex(win.size_combo.findData(1280))
        cfg = self.connect(mw, win, Device("192.168.1.14:5555", "device", "SM_N986N"))
        self.assertEqual(cfg.max_size, 1280)                    # kichikroq tanlov o'zgarmaydi

    def test_band_warning_once(self):
        mw, win = self.make_window()
        sess = mock.Mock(serial="192.168.1.77:5555")
        win.session = sess
        win._on_wifi_band(sess, 2422)
        self.assertIn("2.4 GHz", win.status_label.text())
        win.show_status("boshqa")
        win._on_wifi_band(sess, 2422)                # ikkinchi marta — takrorlanmaydi
        self.assertEqual(win.status_label.text(), "boshqa")
        other = mock.Mock(serial="192.168.1.78:5555")
        win.session = other
        win._on_wifi_band(other, 5785)               # 5 GHz — ogohlantirish yo'q
        self.assertEqual(win.status_label.text(), "boshqa")
        win.session = None


if __name__ == "__main__":
    unittest.main()
