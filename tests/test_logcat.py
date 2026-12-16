"""Logcat oynasi: ixcham format, ekrandagi ilovani aniqlash, ergashish gorizontal surmasligi, joylashuv."""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRect  # noqa: E402

from ui import logcat_window as lw  # noqa: E402

RAW = "12-16 11:56:07.313 22252 22812 I SearchManagerService: _updateSearchables completed."
LONG = ("12-16 11:56:07.506  1346 17074 D PositionAlgorithm: getMediaContainerHeight() height = 489 "
        "container Visibility = 8, isValid = false, mIsDozing = false, " + "x" * 400)


class TestFormat(unittest.TestCase):
    def test_compact_drops_date_pid_tid(self):
        self.assertEqual(lw.compact(RAW), "11:56:07.313 I SearchManagerService: _updateSearchables completed.")

    def test_compact_keeps_other_lines(self):
        self.assertEqual(lw.compact("--------- beginning of main"), "--------- beginning of main")
        self.assertEqual(lw.compact("\tat uz.app.Main.onCreate(Main.java:12)"),
                         "\tat uz.app.Main.onCreate(Main.java:12)")

    def test_parts_regex_both_formats(self):
        for text in (RAW, lw.compact(RAW)):
            m = lw.PARTS_RE.match(text)
            self.assertIsNotNone(m, text)
            self.assertEqual(m.group(2), "I")
            self.assertEqual(m.group(3), "SearchManagerService")
        m = lw.PARTS_RE.match("11:56:07.313 W ActivityManager  : Slow operation")
        self.assertEqual((m.group(2), m.group(3)), ("W", "ActivityManager"))
        m = lw.PARTS_RE.match("11:59:20.630 I Telecom:SamsungTelecomServiceImpl: isInManagedCall - x : y")
        self.assertEqual(m.group(3), "Telecom:SamsungTelecomServiceImpl")     # tegda ':' bo'lishi mumkin


class TestForeground(unittest.TestCase):
    def test_top_resumed_activity(self):   # Android 13, Galaxy Note20 Ultra (haqiqiy chiqish)
        out = ("      topResumedActivity=ActivityRecord{d7ac83d u0 com.sec.android.app.launcher/"
               ".activities.LauncherActivity} t7}\n"
               "  ResumedActivity: ActivityRecord{d7ac83d u0 com.sec.android.app.launcher/.activities.LauncherActivity} t7}")
        self.assertEqual(lw.foreground_package(out), "com.sec.android.app.launcher")

    def test_old_android_and_window_dump(self):
        self.assertEqual(lw.foreground_package(
            "    mResumedActivity: ActivityRecord{4a1 u0 uz.consort.growz/.MainActivity t12}"), "uz.consort.growz")
        self.assertEqual(lw.foreground_package(
            "  mCurrentFocus=Window{feadab8 u0 uz.consort.growz/uz.consort.growz.MainActivity}"), "uz.consort.growz")

    def test_nothing(self):
        self.assertIsNone(lw.foreground_package("ACTIVITY MANAGER ACTIVITIES (dumpsys activity activities)\n"))


class TestPlacement(unittest.TestCase):
    screen = QRect(0, 0, 1920, 1080)

    def test_right_of_main_window(self):
        r = lw.fit_to_screen(QRect(0, 0, 1000, 700), QRect(100, 50, 500, 900), self.screen)
        self.assertEqual((r.x(), r.y(), r.width(), r.height()), (611, 50, 1000, 700))

    def test_left_when_no_room_on_right(self):
        r = lw.fit_to_screen(QRect(0, 0, 1000, 700), QRect(1300, 50, 560, 900), self.screen)
        self.assertEqual(r.right(), 1300 - 12 - 1)

    def test_never_off_screen(self):
        small = QRect(0, 0, 1280, 800)
        r = lw.fit_to_screen(QRect(0, 0, 1000, 700), QRect(400, 200, 500, 900), small)
        self.assertTrue(small.contains(r), r)
        big = lw.fit_to_screen(QRect(0, 0, 3000, 2000), QRect(0, 0, 10, 10), small)
        self.assertTrue(small.contains(big), big)


class TestWindow(unittest.TestCase):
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

    def window(self, wrap: bool):
        from PyQt6.QtCore import QSettings, Qt
        settings = QSettings("myscrcpy", "myscrcpy-qt")
        settings.setValue("logcat_wrap", wrap)
        settings.setValue("logcat_full", False)
        adb = mock.Mock(adb="/bin/true")
        win = lw.LogcatWindow(adb, "192.168.1.6:5555", "test")
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        win.resize(700, 400)
        win.show()
        self.addCleanup(win.close)
        return win

    def fill(self, win, n=300):
        win.feed("".join(f"{LONG} {i}\n" if i % 7 == 0 else f"{RAW} {i}\n" for i in range(n)))
        win._flush()
        self.app.processEvents()

    def test_follow_does_not_scroll_horizontally(self):
        """Xato: «Oxiriga ergashish» oxirgi uzun qator oxirini ko'rsatib, qatorlar boshini yashirardi."""
        win = self.window(wrap=False)
        self.fill(win, 295)                     # oxirgi qator (294 = 7*42) — uzun
        h, v = win.view.horizontalScrollBar(), win.view.verticalScrollBar()
        self.assertGreater(h.maximum(), 0)      # haqiqatan ham gorizontal aylantirish bor
        self.assertEqual(h.value(), 0)
        self.assertEqual(v.value(), v.maximum())
        win.rerender()
        self.app.processEvents()
        self.assertEqual(h.value(), 0)

    def test_compact_display_and_count(self):
        win = self.window(wrap=True)
        win.feed("--------- beginning of main\n" + RAW + "\n")
        win._flush()
        self.assertEqual(win.view.toPlainText(), lw.compact(RAW))
        self.assertEqual(win.count_label.text(), "1 / 1 qator")
        win.act_full.setChecked(True)           # to'liq format — qayta chiziladi
        self.assertEqual(win.view.toPlainText(), RAW)

    def test_scrolling_up_stops_following(self):
        win = self.window(wrap=False)
        self.fill(win)
        bar = win.view.verticalScrollBar()
        bar.triggerAction(bar.SliderAction.SliderPageStepSub)
        self.app.processEvents()
        self.assertFalse(win.follow.isChecked())
        before = bar.value()
        self.fill(win, 20)                      # yangi qatorlar o'qilayotgan joyni surmaydi
        self.assertEqual(bar.value(), before)
        bar.triggerAction(bar.SliderAction.SliderToMaximum)
        self.app.processEvents()
        self.assertTrue(win.follow.isChecked())


if __name__ == "__main__":
    unittest.main()
