"""1.4.3: «Telefonni Wi-Fi orqali juftlash» — QR kod / 6 xonali kod, port mDNS'dan avtomatik."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import tv_finder as tf  # noqa: E402
from core.adb_manager import AdbError, AdbManager  # noqa: E402


def host(**ports_and_names):
    h = tf.MdnsHost()
    for key, (port, name) in ports_and_names.items():
        svc = key.replace("_", "-")
        h.services.add(svc)
        h.ports[svc] = port
        h.names[svc] = name
    return h


class TestHelpers(unittest.TestCase):
    def test_qr_payload_and_credentials(self):
        from ui.pair_dialog import new_qr_credentials, qr_payload
        name, pwd = new_qr_credentials()
        self.assertTrue(name.startswith("myscrcpy-"))
        self.assertRegex(pwd, r"^[A-Za-z0-9]{12}$")
        self.assertEqual(qr_payload("myscrcpy-abc", "pw123456"), "WIFI:T:ADB;S:myscrcpy-abc;P:pw123456;;")

    def test_find_pairing(self):
        from ui.pair_dialog import find_pairing
        hosts = {"192.168.1.15": host(adb_tls_pairing=(37123, "myscrcpy-abc"), adb_tls_connect=(46201, "adb-x")),
                 "192.168.1.30": host(adb_tls_pairing=(40000, "other"))}
        self.assertEqual(find_pairing(hosts, name="myscrcpy-abc"), "192.168.1.15:37123")
        self.assertIsNone(find_pairing(hosts, name="myscrcpy-zzz"))
        self.assertEqual(find_pairing(hosts, ip="192.168.1.30"), "192.168.1.30:40000")
        self.assertEqual(find_pairing(hosts), "192.168.1.15:37123")

    def test_service_key_knows_pairing(self):
        self.assertEqual(tf._service_key("myscrcpy-abc._adb-tls-pairing._tcp.local"), "adb-tls-pairing")

    def test_qr_password_allowed_only_for_qr(self):
        adb = AdbManager(adb_path="adb")
        with mock.patch.object(adb, "run", return_value="Successfully paired to 192.168.1.15:37123"):
            adb.pair("192.168.1.15:37123", "Ab3dE6fG9hJk", qr=True)
            with self.assertRaises(AdbError):
                adb.pair("192.168.1.15:37123", "Ab3dE6fG9hJk")


class TestDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make(self, target="192.168.1.15:46201"):
        from ui.pair_dialog import PairDialog
        self.adb = mock.Mock(spec=AdbManager)
        self.adb.pair.return_value = "Successfully paired"
        self.adb.connect_wifi.side_effect = lambda a: a
        self.tasks = []

        def run_task(fn, *args, on_done=None, on_fail=None):   # sinxron, mDNS tarmoqqa chiqmaydi
            self.tasks.append(fn)
            if getattr(fn, "__name__", "") == "browse":
                return
            try:
                result = fn(*args)
            except AdbError as e:
                return on_fail and on_fail(str(e))
            on_done and on_done(result)

        dlg = PairDialog(self.adb, run_task, target)
        got = []
        dlg.paired.connect(got.append)
        return dlg, got

    def test_qr_flow_pairs_and_connects(self):
        dlg, got = self.make()
        self.assertEqual(dlg.pages.currentIndex(), 0)              # python3-qrcode bor — QR birinchi
        self.assertIsNotNone(dlg.qr_label.pixmap())
        dlg._on_hosts({"192.168.1.15": host(adb_tls_connect=(46201, "adb-x"))})
        self.adb.pair.assert_not_called()                          # telefon hali skanerlamagan
        dlg._on_hosts({"192.168.1.15": host(adb_tls_pairing=(37123, dlg.qr_name),
                                            adb_tls_connect=(46201, "adb-x"))})
        self.adb.pair.assert_called_once_with("192.168.1.15:37123", dlg.qr_password, True)
        self.adb.connect_wifi.assert_called_once_with("192.168.1.15:46201")
        self.assertEqual(got, ["192.168.1.15:46201"])

    def test_code_flow_autofills_address(self):
        dlg, got = self.make()
        dlg.mode_btn.click()                                       # «Kod bilan»
        self.assertEqual(dlg.pages.currentIndex(), 1)
        dlg._on_hosts({"192.168.1.15": host(adb_tls_pairing=(37999, "adb-ABC"))})
        self.assertEqual(dlg.addr_edit.text(), "192.168.1.15:37999")
        dlg.code_edit.setText("123456")
        dlg.pair_with_code()
        self.adb.pair.assert_called_once_with("192.168.1.15:37999", "123456", False)
        self.assertEqual(got, ["192.168.1.15:46201"])

    def test_wrong_code_shows_problem_and_new_qr(self):
        dlg, got = self.make()
        old_name = dlg.qr_name
        self.adb.pair.side_effect = AdbError("Juftlash kodi noto'g'ri yoki eskirgan — telefonda yangi kod oling.")
        dlg._on_hosts({"192.168.1.15": host(adb_tls_pairing=(37123, old_name))})
        self.assertFalse(dlg.problem.isHidden())
        self.assertNotEqual(dlg.qr_name, old_name)                 # QR bir martalik — yangisi
        self.assertEqual(got, [])
        self.assertFalse(dlg._busy)

    def test_compact_layout(self):
        dlg, _ = self.make()
        self.assertTrue(dlg.help.isHidden())                       # yo'l faqat «Qayerda?» bosilganda
        self.assertEqual(dlg.mode_btn.text(), "Kod bilan")
        dlg._toggle_help()
        self.assertFalse(dlg.help.isHidden())
        dlg.mode_btn.click()
        self.assertEqual(dlg.mode_btn.text(), "QR kod bilan")


if __name__ == "__main__":
    unittest.main()
