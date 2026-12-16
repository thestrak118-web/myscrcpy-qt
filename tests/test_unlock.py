"""PIN bilan qulf ochish testlari (soxta telefon bilan — haqiqiy PIN kerak emas)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import control_protocol as cp  # noqa: E402
from core import unlock as ul  # noqa: E402

PIN = "482913"


class FakeAdb:
    """dumpsys javoblarini ketma-ket qaytaradi."""

    def __init__(self, locked_states, screen_on=True):
        self.locked_states = list(locked_states)
        self.screen_on = screen_on
        self.calls = 0

    def shell(self, serial, *args, timeout=15):
        self.calls += 1
        if args[:2] == ("dumpsys", "window"):
            locked = self.locked_states.pop(0) if len(self.locked_states) > 1 else self.locked_states[0]
            return f"    isKeyguardShowing={'true' if locked else 'false'}\n"
        if args[:2] == ("dumpsys", "power"):
            return "  mWakefulness=" + ("Awake" if self.screen_on else "Asleep")
        return ""


class TestUnlock(unittest.TestCase):
    def setUp(self):
        self._sleep = ul.time.sleep
        ul.time.sleep = lambda s: None
        self.sent = []

    def tearDown(self):
        ul.time.sleep = self._sleep

    def send(self, data):
        self.sent.append(data)
        return True

    def texts(self):
        return [m for m in self.sent if m[0] == cp.MsgType.INJECT_TEXT]

    def test_valid_pin(self):
        for good in ("1234", "482913", "pass1234"):
            self.assertTrue(ul.valid_pin(good), good)
        for bad in ("", "123", "12 34", "ПИН1234", "1" * 33):
            self.assertFalse(ul.valid_pin(bad), bad)

    def test_message_sequence(self):
        seq = [m for m, _ in ul.unlock_messages(PIN, 720, 1640)]
        self.assertEqual(seq[0], cp.inject_keycode(cp.KeyAction.DOWN, 224) + cp.inject_keycode(cp.KeyAction.UP, 224))
        touches = [m for m in seq if m[0] == cp.MsgType.INJECT_TOUCH_EVENT]
        ys = [int.from_bytes(m[14:18], "big") for m in touches]
        self.assertEqual(ys, sorted(ys, reverse=True))          # pastdan yuqoriga
        self.assertEqual(touches[0][1], cp.MotionAction.DOWN)
        self.assertEqual(touches[-1][1], cp.MotionAction.UP)
        self.assertEqual(seq[-2], cp.inject_text(PIN))
        self.assertEqual(seq[-1], cp.inject_keycode(cp.KeyAction.DOWN, cp.Keycode.ENTER) +
                         cp.inject_keycode(cp.KeyAction.UP, cp.Keycode.ENTER))

    def test_success(self):
        ok, msg = ul.unlock(FakeAdb([True, False]), "s", self.send, lambda: (720, 1640), PIN)
        self.assertTrue(ok)
        self.assertEqual(msg, "Qulf ochildi")
        self.assertEqual(self.texts(), [cp.inject_text(PIN)])

    def test_wrong_pin_single_attempt(self):
        ok, msg = ul.unlock(FakeAdb([True, True]), "s", self.send, lambda: (720, 1640), PIN)
        self.assertFalse(ok)
        self.assertEqual(len(self.texts()), 1)                   # faqat bitta urinish
        self.assertIn("qayta urinilmadi", msg)
        self.assertNotIn(PIN, msg)

    def test_already_unlocked_sends_nothing(self):
        ok, msg = ul.unlock(FakeAdb([False]), "s", self.send, lambda: (720, 1640), PIN)
        self.assertTrue(ok)
        self.assertEqual(self.sent, [])
        self.assertIn("allaqachon", msg)

    def test_unlocked_but_screen_off_only_wakes(self):
        ok, _ = ul.unlock(FakeAdb([False], screen_on=False), "s", self.send, lambda: (720, 1640), PIN)
        self.assertTrue(ok)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.texts(), [])

    def test_invalid_pin_touches_nothing(self):
        adb = FakeAdb([True])
        ok, _ = ul.unlock(adb, "s", self.send, lambda: (720, 1640), "12")
        self.assertFalse(ok)
        self.assertEqual(adb.calls, 0)
        self.assertEqual(self.sent, [])

    def test_disconnected_midway(self):
        ok, msg = ul.unlock(FakeAdb([True]), "s", lambda d: False, lambda: (720, 1640), PIN)
        self.assertFalse(ok)
        self.assertIn("uzildi", msg)


if __name__ == "__main__":
    unittest.main()
