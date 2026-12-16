"""v1.1 funksiyalari testlari: ilova ochish, telefon xabarlari, makro."""

import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import control_protocol as cp  # noqa: E402
from core.macro import Macro, MacroPlayer, MacroRecorder, event_to_bytes  # noqa: E402


class TestStartApp(unittest.TestCase):
    def test_start_app(self):   # scrcpy test_serialize_start_app bilan bir xil format
        self.assertEqual(cp.start_app("firefox"), bytes([16, 7]) + b"firefox")

    def test_force_stop_prefix(self):
        self.assertEqual(cp.start_app("uz.app", force_stop=True), bytes([16, 7]) + b"+uz.app")
        self.assertEqual(cp.start_app("+uz.app", force_stop=True), bytes([16, 7]) + b"+uz.app")

    def test_rotate(self):
        self.assertEqual(cp.simple(cp.MsgType.ROTATE_DEVICE), bytes([11]))


class TestDeviceMessages(unittest.TestCase):
    def clip(self, text):
        data = text.encode()
        return bytes([0]) + len(data).to_bytes(4, "big") + data

    def test_clipboard(self):
        buf = bytearray(self.clip("salom o‘zbek"))
        self.assertEqual(cp.parse_device_messages(buf), [(0, "salom o‘zbek")])
        self.assertEqual(buf, bytearray())

    def test_split_across_reads(self):
        raw = self.clip("hello, world!")
        buf = bytearray(raw[:7])
        self.assertEqual(cp.parse_device_messages(buf), [])     # hali to'liq emas
        buf += raw[7:]
        self.assertEqual(cp.parse_device_messages(buf), [(0, "hello, world!")])

    def test_several_messages_and_ack(self):
        ack = bytes([1]) + (0x0102030405060708).to_bytes(8, "big")
        uhid = bytes([2, 0, 5, 0, 3, 7, 8, 9])
        buf = bytearray(self.clip("a") + ack + uhid + self.clip("b"))
        self.assertEqual(cp.parse_device_messages(buf),
                         [(0, "a"), (1, 0x0102030405060708), (2, bytes([7, 8, 9])), (0, "b")])

    def test_unknown_type_clears_buffer(self):
        buf = bytearray([99, 1, 2, 3])
        self.assertEqual(cp.parse_device_messages(buf), [(-1, 99)])
        self.assertEqual(buf, bytearray())


class TestMacro(unittest.TestCase):
    def test_roundtrip_and_scaling(self):
        rec = MacroRecorder()
        rec.start("test", "2026-11-18")
        rec.touch(cp.MotionAction.DOWN, 0.5, 0.25)
        rec.touch(cp.MotionAction.UP, 0.5, 0.25)
        rec.raw(cp.inject_keycode(cp.KeyAction.DOWN, cp.Keycode.HOME))
        macro = rec.stop()
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.json")
            macro.save(path)
            loaded = Macro.load(path)
        self.assertEqual(len(loaded.events), 3)
        # boshqa o'lchamda ham to'g'ri koordinata
        self.assertEqual(event_to_bytes(loaded.events[0], 448, 1024),
                         cp.inject_touch(cp.MotionAction.DOWN, 224, 256, 448, 1024, 1.0))
        self.assertEqual(event_to_bytes(loaded.events[0], 720, 1640),
                         cp.inject_touch(cp.MotionAction.DOWN, 360, 410, 720, 1640, 1.0))
        self.assertEqual(event_to_bytes(loaded.events[1], 448, 1024)[22:24], b"\x00\x00")  # UP: bosim 0
        self.assertEqual(event_to_bytes(loaded.events[2], 1, 1),
                         cp.inject_keycode(cp.KeyAction.DOWN, cp.Keycode.HOME))

    def test_edge_coordinate_clamped(self):
        ev = {"type": "touch", "action": 0, "x": 1.0, "y": 1.0, "t": 0}
        data = event_to_bytes(ev, 100, 200)
        self.assertEqual(int.from_bytes(data[10:14], "big"), 99)
        self.assertEqual(int.from_bytes(data[14:18], "big"), 199)

    def test_bad_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write('{"version": 99}')
        try:
            with self.assertRaises(ValueError):
                Macro.load(f.name)
        finally:
            os.unlink(f.name)

    def test_player_sends_all_and_repeats(self):
        macro = Macro(events=[{"type": "raw", "data": "0b", "t": 0.0},
                              {"type": "raw", "data": "0b", "t": 0.01}])
        sent, done = [], threading.Event()
        result = {}
        p = MacroPlayer(macro, send=lambda b: sent.append(b) or True, video_size=lambda: (10, 10),
                        on_progress=lambda d, t: None,
                        on_done=lambda m: (result.setdefault("msg", m), done.set()),
                        speed=4.0, repeat=2)
        p.start()
        self.assertTrue(done.wait(5))
        self.assertEqual(sent, [b"\x0b"] * 4)
        self.assertIn("tugadi", result["msg"])

    def test_player_stops_when_disconnected(self):
        macro = Macro(events=[{"type": "raw", "data": "0b", "t": 0.0}])
        done = threading.Event()
        result = {}
        p = MacroPlayer(macro, send=lambda b: False, video_size=lambda: (10, 10),
                        on_progress=lambda d, t: None,
                        on_done=lambda m: (result.setdefault("msg", m), done.set()))
        p.start()
        self.assertTrue(done.wait(5))
        self.assertIn("ulanish yo'q", result["msg"])


if __name__ == "__main__":
    unittest.main()
