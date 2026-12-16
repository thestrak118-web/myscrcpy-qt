"""Wi-Fi'da silliq ko'rsatish (1.3.5): kadrlar to'da-to'da kelsa ham tashlanmasin va tekis ko'rsatilsin.

Muammo (2026-12-12, foydalanuvchi: "fps juda past", "60 fps doimiy bo'lsin"): adb har bir paket uchun
telefondan OKAY kutadi (telefonda delayed_ack yo'q), shuning uchun Wi-Fi'da kadrlar RTT bo'yicha to'da bo'lib
keladi. Eski mantiq to'dadagi oxirgisidan boshqa kadrlarni tashlardi → ekranda 60 o'rniga 20–50 fps.
"""

import argparse
import os
import random
import socket
import statistics
import struct
import sys
import threading
import time
import unittest
from fractions import Fraction
from unittest import mock

import av
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt  # noqa: E402

from core.stream_decoder import SMOOTH_MAX_DELAY, PlayoutClock, StreamDecoder  # noqa: E402

FPS = 60


def clumped_arrivals(n, clump, extra_jitter=0.0, seed=1):
    """Telefon 60 fps chiqaradi; PC'ga har `clump` kadr birga keladi (oxirgisi tayyor bo'lganda)."""
    rnd = random.Random(seed)
    out = []
    for k in range(0, n, clump):
        idx = list(range(k, min(n, k + clump)))
        t = idx[-1] / FPS + 0.010 + rnd.uniform(0, extra_jitter)
        out += [(i / FPS, t) for i in idx]
    out.sort(key=lambda x: x[1])
    return out


class TestPlayoutClock(unittest.TestCase):
    def test_clumps_become_even(self):
        clock = PlayoutClock()
        dues = [clock.due(p, a) for p, a in clumped_arrivals(240, 3, extra_jitter=0.010)]
        steady = dues[60:]                                   # 1 s isinish
        gaps = [(b - a) * 1000 for a, b in zip(steady, steady[1:])]
        self.assertAlmostEqual(statistics.median(gaps), 1000 / FPS, delta=1.0)
        self.assertGreater(sum(12 <= g <= 22 for g in gaps) / len(gaps), 0.9, gaps)

    def test_frames_not_shown_before_arrival(self):
        clock = PlayoutClock()
        arr = clumped_arrivals(240, 3, extra_jitter=0.010)
        late = sum(clock.due(p, a) < a - 1e-9 for p, a in arr[60:])
        self.assertLess(late / len(arr[60:]), 0.08)          # 95-persentil: ozgina kech qolishi mumkin

    def test_delay_capped(self):
        clock = PlayoutClock()
        arr = clumped_arrivals(60, 1)
        arr += [(1.0 + i / FPS, 1.0 + i / FPS + 0.6) for i in range(30)]   # 600 ms tiqilish
        for p, a in arr:
            due = clock.due(p, a)
            self.assertLessEqual(due - a, SMOOTH_MAX_DELAY + 1e-9)          # kadr ≤ 150 ms ushlab turiladi
        self.assertLessEqual(clock.delay, SMOOTH_MAX_DELAY)

    def test_delay_shrinks_when_network_calms(self):
        clock = PlayoutClock()
        for p, a in clumped_arrivals(120, 4):                 # ~50 ms tebranish
            clock.due(p, a)
        high = clock.delay
        for i in range(120, 600):                             # keyin tekis tarmoq
            clock.due(i / FPS, i / FPS + 0.010)
        self.assertGreater(high, 0.040)
        self.assertLess(clock.delay, high / 3)

    def test_reset_on_pts_jump_back(self):
        clock = PlayoutClock()
        for p, a in clumped_arrivals(60, 3):
            clock.due(p, a)
        due = clock.due(0.0, 50.0)                            # yangi enkoder: PTS boshidan
        self.assertAlmostEqual(due, 50.0)
        self.assertEqual(clock.delay, 0.0)


def encode_frames(n, w=64, h=64):
    enc = av.CodecContext.create("libx264", "w")
    enc.width, enc.height, enc.pix_fmt = w, h, "yuv420p"
    enc.time_base, enc.framerate = Fraction(1, FPS), FPS
    enc.options = {"tune": "zerolatency", "preset": "ultrafast"}
    packets = []
    for i in range(n):
        rgb = np.zeros((h, w, 3), np.uint8)
        rgb[:, (i * 3) % w] = 255                             # har kadr boshqacha
        fr = av.VideoFrame.from_ndarray(rgb, format="rgb24").reformat(format="yuv420p")
        fr.pts = i
        packets += [bytes(p) for p in enc.encode(fr)]
    packets += [bytes(p) for p in enc.encode(None)]
    return packets[:n]


class TestDecoderClumpedStream(unittest.TestCase):
    """Haqiqiy H.264 oqimi soket orqali 3 tadan to'da bo'lib keladi (Wi-Fi'dagidek)."""

    N, CLUMP = 90, 3

    @classmethod
    def setUpClass(cls):
        cls.packets = encode_frames(cls.N)

    def run_stream(self, smooth, frame_gap=1 / FPS, clump=None, log=None):
        clump = clump or self.CLUMP
        a, b = socket.socketpair()
        dec = StreamDecoder(b, smooth=smooth, stats_log=log)
        shown_at, self.stats = [], []
        dec.frame_ready.connect(lambda: shown_at.append(time.monotonic()), Qt.ConnectionType.DirectConnection)
        dec.stats.connect(lambda *s: self.stats.append(s), Qt.ConnectionType.DirectConnection)
        worker = threading.Thread(target=dec.run, daemon=True)
        worker.start()
        t0 = time.monotonic()
        for k in range(0, self.N, clump):
            blob = b""
            for i in range(k, min(self.N, k + clump)):
                blob += struct.pack(">QI", int(i * frame_gap * 1_000_000), len(self.packets[i])) + self.packets[i]
            ready = t0 + (min(self.N, k + clump) - 1) * frame_gap + 0.010
            time.sleep(max(0.0, ready - time.monotonic()))
            a.sendall(blob)
        time.sleep(0.5)                                       # navbatdagilar ko'rsatilib bo'lsin
        dec.stop()
        a.close()
        worker.join(3)
        b.close()
        return shown_at, dec

    def test_smooth_shows_every_frame_evenly(self):
        shown_at, dec = self.run_stream(smooth=True)
        self.assertGreaterEqual(len(shown_at), self.N - 4, "Wi-Fi rejimida kadrlar tashlanmasligi kerak")
        gaps = [(y - x) * 1000 for x, y in zip(shown_at[30:], shown_at[31:])]
        self.assertAlmostEqual(statistics.median(gaps), 1000 / FPS, delta=3.0)
        self.assertGreater(sum(8 <= g <= 26 for g in gaps) / len(gaps), 0.8, [round(g) for g in gaps])
        self.assertFalse(worker_alive(dec))

    def test_moving_screen_not_still_and_logged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "sub", "video_stats.log")
            self.run_stream(smooth=True, log=log)
            self.assertTrue(self.stats, "statistika chiqmadi")
            decoded, shown, dropped, buffer_ms, still = self.stats[0]
            self.assertFalse(still)
            self.assertGreater(buffer_ms, 5)
            with open(log) as f:
                line = f.read()
            self.assertIn("mode=silliq", line)
            self.assertRegex(line, r"telefon=(5\d|6\d)\.\d")    # telefon PTS bo'yicha ~60 fps

    def test_still_screen_detected(self):
        """Ekran o'zgarmasa telefon har 100 ms'da takror kadr yuboradi — «ekran tinch»."""
        self.N = 16
        self.run_stream(smooth=True, frame_gap=0.1, clump=1)
        self.assertTrue(self.stats)
        self.assertTrue(self.stats[0][4])

    def test_fast_mode_drops_clumped_frames(self):
        shown_at, _ = self.run_stream(smooth=False)
        self.assertLess(len(shown_at), self.N * 0.6)          # eski mantiq: to'dadan faqat oxirgisi


def worker_alive(dec):
    return dec._presenter is not None and dec._presenter.is_alive()


class TestWindowUsesSmoothOnWifi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        from PyQt6.QtCore import QSettings
        from PyQt6.QtWidgets import QApplication
        cls.tmp = tempfile.TemporaryDirectory()
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, cls.tmp.name)
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def connected_window(self, serial):
        from PyQt6.QtCore import QSettings
        from core.adb_manager import AdbManager, Device
        from ui import main_window as mw
        QSettings("myscrcpy", "myscrcpy-qt").clear()
        adb = mock.Mock(spec=AdbManager)
        adb.devices.return_value = []
        win = mw.MainWindow(adb, argparse.Namespace(serial=None, max_size=0, bit_rate=16_000_000, max_fps=120,
                                                    connect=False, all=False, x11=False))
        win.refresh_timer.stop()
        win.discover_timer.stop()
        win.run_task = lambda *a, **k: None
        win._fill_devices([Device(serial, "device", "SM_N986N")])
        self.addCleanup(lambda: setattr(win, "_closing", True))
        sess = mock.Mock(serial=serial, audio_sock=None, server_version="4.1")
        with mock.patch.object(mw, "StreamDecoder") as dec_cls, mock.patch.object(mw.cp, "ControlChannel"):
            win._on_connected(sess)
        win.decoder = None
        ACTIVE = mw.ACTIVE
        ACTIVE.pop(serial, None)
        return win, dec_cls

    def test_wifi_smooth_usb_fast(self):
        _, dec_cls = self.connected_window("192.168.1.14:5555")
        self.assertTrue(dec_cls.call_args.kwargs["smooth"])
        self.assertTrue(dec_cls.call_args.kwargs["stats_log"].endswith("myscrcpy/video_stats.log"))
        _, dec_cls = self.connected_window("R58M1234")
        self.assertFalse(dec_cls.call_args.kwargs["smooth"])

    def test_label_still_vs_moving(self):
        win, _ = self.connected_window("192.168.1.14:5555")
        win._on_stats(10.0, 10.0, 0, 40.0, True)
        self.assertIn("ekran tinch", win.info_label.text())
        self.assertNotIn("10 fps", win.info_label.text())
        win._on_stats(60.0, 59.6, 0, 40.0, False)
        self.assertIn("60 fps", win.info_label.text())
        win._on_stats(60.0, 60.0, 0)                          # eski 3 argumentli chaqiruv ham ishlaydi
        self.assertIn("60 fps", win.info_label.text())


if __name__ == "__main__":
    unittest.main()
