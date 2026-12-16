"""1.4.4 — ixcham Wi-Fi menyusi va aqlli «Ulash» (port yo'q → 5555, juftlanmagan → juftlash oynasi)."""

import argparse
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.adb_manager import AdbManager  # noqa: E402


class TestWifiMenu(unittest.TestCase):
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

    def setUp(self):
        from PyQt6.QtCore import QSettings
        from ui import main_window as mw
        QSettings("myscrcpy", "myscrcpy-qt").clear()
        adb = mock.Mock(spec=AdbManager)
        adb.devices.return_value = []
        self.win = mw.MainWindow(adb, argparse.Namespace(serial=None, max_size=0, bit_rate=8_000_000, max_fps=60,
                                                         connect=False, all=False, x11=False))
        self.win.refresh_timer.stop()
        self.win.discover_timer.stop()
        self.tasks = []
        self.win.run_task = lambda fn, *a, **k: self.tasks.append((fn, a, k))
        self.addCleanup(lambda: setattr(self.win, "_closing", True))

    def test_menu_is_compact(self):
        from PyQt6.QtWidgets import QLineEdit
        texts = [a.text() for a in self.win.wifi_menu.actions() if a.text()]
        self.assertEqual(texts, ["Tarmoqdan qidirish", "USB → Wi-Fi", "Avtomatik topish", "Qo'shimcha"])
        more = self.win.wifi_menu.actions()[-1].menu()
        self.assertEqual([a.text() for a in more.actions()], ["Kod / QR bilan juftlash...",
                                                               "Barcha portlarni tekshirish"])
        box = self.win.wifi_menu.actions()[0].defaultWidget()
        self.assertEqual(len(box.findChildren(QLineEdit)), 1)          # faqat bitta kiritish maydoni
        self.assertFalse(hasattr(self.win, "pair_code_edit"))

    def test_auto_discover_setting_roundtrip(self):
        from PyQt6.QtCore import QSettings
        self.assertTrue(self.win.discover_cb.isChecked())              # sukut bo'yicha yoqilgan
        self.win.discover_cb.setChecked(False)
        self.win._save_settings()
        self.assertEqual(str(QSettings("myscrcpy", "myscrcpy-qt").value("auto_discover")).lower(), "false")

    def test_bare_ip_gets_default_port(self):
        self.win.wifi_edit.setText(" 192.168.1.20 ")
        self.win.connect_wifi()
        fn, args, _ = self.tasks[-1]
        self.assertIs(fn, self.win.adb.connect_wifi)
        self.assertEqual(args, ("192.168.1.20:5555",))

    def test_invalid_address_rejected(self):
        self.win.wifi_edit.setText("192.168.1.20 :abc")
        with mock.patch.object(self.win, "show_error") as err:
            self.win.connect_wifi()
        err.assert_called_once()
        self.assertEqual(self.tasks, [])

    def test_unpaired_phone_opens_pair_dialog(self):
        self.win.wifi_edit.setText("192.168.1.15:33133")
        self.win.connect_wifi()
        _, args, kw = self.tasks[-1]
        with mock.patch.object(self.win, "open_pair_dialog") as pair:
            kw["on_fail"]("192.168.1.15:33133 ga ulanib bo'lmadi")
        pair.assert_called_once_with("192.168.1.15:33133")

    def test_success_starts_mirroring(self):
        self.win.wifi_edit.setText("192.168.1.15:33133")
        self.win.connect_wifi()
        _, _, kw = self.tasks[-1]
        kw["on_done"]("192.168.1.15:33133")
        self.assertEqual(self.win._pending_serial, "192.168.1.15:33133")


if __name__ == "__main__":
    unittest.main()
