"""Boshqaruv protokoli testlari.

Kutilgan baytlar scrcpy v4.1 ning rasmiy testlaridan olingan:
app/tests/test_control_msg_serialize.c
Ishga tushirish:  python3 -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import control_protocol as cp  # noqa: E402


class TestOfficialVectors(unittest.TestCase):
    def test_inject_keycode(self):
        data = cp.inject_keycode(cp.KeyAction.UP, cp.Keycode.ENTER, repeat=5,
                                 metastate=cp.Meta.SHIFT_ON | cp.Meta.SHIFT_LEFT_ON)
        self.assertEqual(data, bytes([0, 0x01, 0, 0, 0, 0x42, 0, 0, 0, 0x05, 0, 0, 0, 0x41]))

    def test_inject_text(self):
        self.assertEqual(cp.inject_text("hello, world!"),
                         bytes([1, 0, 0, 0, 0x0d]) + b"hello, world!")

    def test_inject_touch(self):
        data = cp.inject_touch(cp.MotionAction.DOWN, 100, 200, 1080, 1920, pressure=1.0,
                               pointer_id=0x1234567887654321,
                               action_button=cp.BUTTON_PRIMARY, buttons=cp.BUTTON_PRIMARY)
        expected = bytes([2, 0x00,
                          0x12, 0x34, 0x56, 0x78, 0x87, 0x65, 0x43, 0x21,
                          0, 0, 0, 0x64, 0, 0, 0, 0xc8,
                          0x04, 0x38, 0x07, 0x80,
                          0xff, 0xff,
                          0, 0, 0, 1,
                          0, 0, 0, 1])
        self.assertEqual(data, expected)
        self.assertEqual(len(data), 32)

    def test_inject_scroll(self):
        data = cp.inject_scroll(260, 1026, 1080, 1920, hscroll=16, vscroll=-16, buttons=1)
        expected = bytes([3,
                          0, 0, 0x01, 0x04, 0, 0, 0x04, 0x02,
                          0x04, 0x38, 0x07, 0x80,
                          0x7F, 0xFF,
                          0x80, 0x00,
                          0, 0, 0, 1])
        self.assertEqual(data, expected)

    def test_set_clipboard(self):
        data = cp.set_clipboard("hello, world!", paste=True, sequence=0x0102030405060708)
        self.assertEqual(data, bytes([9, 1, 2, 3, 4, 5, 6, 7, 8, 1, 0, 0, 0, 0x0d]) + b"hello, world!")

    def test_set_display_power(self):
        self.assertEqual(cp.set_display_power(True), bytes([10, 1]))
        self.assertEqual(cp.set_display_power(False), bytes([10, 0]))

    def test_back_or_screen_on(self):
        self.assertEqual(cp.back_or_screen_on(cp.KeyAction.UP), bytes([4, 1]))


class TestEdgeCases(unittest.TestCase):
    def test_text_truncated_to_300_bytes(self):
        data = cp.inject_text("a" * 1000)
        self.assertEqual(int.from_bytes(data[1:5], "big"), 300)

    def test_truncation_does_not_split_utf8(self):
        text = "‘" * 200                      # har biri 3 bayt
        payload = cp.inject_text(text)[5:]
        self.assertEqual(len(payload), 300)
        payload.decode("utf-8")               # xato bermasligi kerak

    def test_truncation_odd_boundary(self):
        payload = cp.inject_text("a" + "ў" * 200)[5:]   # 1 + 2*n bayt
        self.assertLessEqual(len(payload), 300)
        payload.decode("utf-8")

    def test_fixed_point_limits(self):
        self.assertEqual(cp.u16fp(1.0), 0xFFFF)
        self.assertEqual(cp.u16fp(0.0), 0)
        self.assertEqual(cp.u16fp(-3), 0)
        self.assertEqual(cp.i16fp(1.0), 0x7FFF)
        self.assertEqual(cp.i16fp(-1.0), -0x8000)

    def test_scroll_clamped(self):
        a = cp.inject_scroll(0, 0, 10, 10, hscroll=100, vscroll=-100)
        b = cp.inject_scroll(0, 0, 10, 10, hscroll=16, vscroll=-16)
        self.assertEqual(a, b)

    def test_generic_finger_pointer(self):
        data = cp.inject_touch(cp.MotionAction.UP, 1, 2, 3, 4)
        self.assertEqual(data[2:10], b"\xff" * 7 + b"\xfe")

    def test_scan_file(self):
        self.assertEqual(cp.scan_file("/sdcard/a.jpg"), bytes([22, 0, 0, 0, 13]) + b"/sdcard/a.jpg")


if __name__ == "__main__":
    unittest.main()
