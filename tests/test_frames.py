"""Kadrni QImage'ga aylantirish: tekislangan (padding) qatorlarda rasm qiyshaymasligi kerak.

Bug: Samsung SM-N986N'da 1920 px sifatda video kengligi 894 px — FFmpeg qatorni 3584 baytga tekislaydi
(894*4 = 3576), avvalgi kod esa uzluksiz massiv kutardi va ulanish yiqilardi.
"""

import os
import sys
import unittest

import av
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.stream_decoder import frame_to_qimage  # noqa: E402

# Haqiqiy qurilmalarda uchragan va noqulay kengliklar
SIZES = [(894, 1920), (316, 720), (448, 1024), (720, 1640), (1440, 3088), (1640, 720), (894, 1919), (30, 64)]


def make_frame(w: int, h: int) -> av.VideoFrame:
    rgb = np.zeros((h, w, 3), np.uint8)
    rgb[:, : w // 2] = (220, 20, 20)     # chap yarmi qizil
    rgb[:, w // 2:] = (20, 20, 220)      # o'ng yarmi ko'k
    return av.VideoFrame.from_ndarray(rgb, format="rgb24").reformat(format="yuv420p")


def rgb_at(img, x, y):
    c = img.pixel(x, y)
    return (c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF


class TestFrameToQImage(unittest.TestCase):
    def test_sizes_and_no_skew(self):
        for w, h in SIZES:
            with self.subTest(size=f"{w}x{h}"):
                img, owner = frame_to_qimage(make_frame(w, h))
                self.assertFalse(img.isNull())
                self.assertEqual((img.width(), img.height()), (w, h))
                # 4 burchak: noto'g'ri qator uzunligida pastki qatorlar suriladi va ranglar almashadi
                for x, y, red in ((2, 2, True), (w - 3, 2, False), (2, h - 3, True), (w - 3, h - 3, False)):
                    r, g, b = rgb_at(img, x, y)
                    if red:
                        self.assertGreater(r, 150, f"({x},{y}) qizil bo'lishi kerak: {(r, g, b)}")
                        self.assertLess(b, 90)
                    else:
                        self.assertGreater(b, 150, f"({x},{y}) ko'k bo'lishi kerak: {(r, g, b)}")
                        self.assertLess(r, 90)

    def test_image_survives_after_frame_dropped(self):
        img, owner = frame_to_qimage(make_frame(894, 1920))
        copy = img.copy()                       # skrinshot shunday qiladi
        del owner
        self.assertEqual((copy.width(), copy.height()), (894, 1920))
        self.assertGreater(rgb_at(copy, 2, 1917)[0], 150)


if __name__ == "__main__":
    unittest.main()
