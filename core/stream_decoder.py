"""Video oqimini o'qish va dekodlash (alohida QThread'da).

Paket formati (scrcpy v4.1):
  12 baytli sarlavha. 1-bit = 1 bo'lsa "session packet" (kenglik/balandlik, burilishda keladi),
  aks holda media paket: [u64: flaglar + PTS][u32: hajm] + H.264 ma'lumot.

Kechikishni kamaytirish (USB):
  - FFmpeg dekoderi LOW_DELAY rejimida, frame-threading yo'q (har bir kadr darhol chiqadi)
  - Soketda keyingi to'liq kadr allaqachon kutib turgan bo'lsa, joriy kadrni rasmga
    aylantirmaymiz (frame dropping) — ekranga faqat eng so'nggi kadr chiqadi.

Silliq ko'rsatish (Wi-Fi, smooth=True):
  adb har bir paket uchun telefondan "qabul qilindi" (OKAY) kutadi — Wi-Fi'da kadrlar RTT (15–50 ms)
  bo'yicha to'da-to'da keladi, katta kadrlar +150 ms kechikadi (o'lchov 2026-12-12). Kadr tashlansa
  ekranda 60 o'rniga 20–50 fps va notekis harakat bo'ladi. Shuning uchun Wi-Fi'da hech bir kadr
  tashlanmaydi: har biri telefondagi vaqti (PTS) bo'yicha tekis ko'rsatiladi (jitter-bufer, scrcpy'dagi
  --video-buffer kabi). Bufer o'lchami avtomatik: so'nggi 2 s tebranishning 95-persentili, ≤ 150 ms.
"""

from __future__ import annotations

import collections
import fcntl
import math
import os
import socket
import struct
import termios
import threading
import time
import traceback
from typing import Optional

import av
import numpy as np
from PyQt6 import sip
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtGui import QImage

from .session import recv_exact

FLAG_SESSION = 0x80          # sarlavhaning 0-baytidagi eng katta bit
PACKET_FLAG_CONFIG = 1 << 62
PTS_MASK = (1 << 61) - 1     # 63-bit: session, 62: config, 61: key frame, qolgani — PTS (mikrosekund)
MAX_CONSECUTIVE_DROPS = 4    # ekran butunlay qotib qolmasligi uchun chegara
SMOOTH_MAX_DELAY = 0.150     # jitter-bufer yuqori chegarasi (s)
MAX_QUEUE = 12               # navbatdagi kadrlar (~200 ms); ko'pi — eskisi tashlanadi
STILL_FPS = 20               # telefon (PTS bo'yicha) bundan kam kadr chiqarsa — ekran deyarli tinch
                             # (o'zgarmasa telefon har 100 ms'da bir xil kadrni takrorlaydi: ~10 fps)
STATS_LOG_LIMIT = 1_000_000  # statistika jurnali shu hajmdan oshsa .1 ga ko'chiriladi


class PlayoutClock:
    """Telefon PTS'ini kompyuterdagi ko'rsatish vaqtiga aylantiradi (moslashuvchan jitter-bufer).

    transit = kelgan_vaqt − PTS (soatlar farqi + tarmoq kechikishi). Eng tez yetib kelgan kadr (so'nggi
    10 s dagi minimum) — asos; qolganlari undan qancha kechikkani — tebranish. Bufer = so'nggi 2 s
    tebranishining 95-persentili: oshsa darhol kattalashadi, kamaysa sekin kichrayadi (sakrash bo'lmasin).
    """

    def __init__(self, max_delay: float = SMOOTH_MAX_DELAY, jitter_window: float = 2.0,
                 base_window: float = 10.0, percentile: float = 0.95, decay: float = 0.03):
        self.max_delay, self.jitter_window, self.base_window = max_delay, jitter_window, base_window
        self.percentile, self.decay = percentile, decay
        self.reset()

    def reset(self) -> None:
        self._hist: collections.deque = collections.deque()   # (kelgan vaqt, transit)
        self._last_pts: Optional[float] = None
        self.delay = 0.0

    def due(self, pts: float, arrival: float) -> float:
        """Kadrni ko'rsatish vaqti (time.monotonic() o'lchovida)."""
        if self._last_pts is not None and (pts < self._last_pts or pts - self._last_pts > 2.0):
            self.reset()                       # yangi enkoder (burilish) yoki uzilish — qaytadan
        self._last_pts = pts
        hist = self._hist
        hist.append((arrival, arrival - pts))
        while arrival - hist[0][0] > self.base_window:
            hist.popleft()
        base = min(t for _, t in hist)
        recent = sorted(t - base for a, t in hist if arrival - a <= self.jitter_window)
        target = min(self.max_delay, recent[max(0, math.ceil(self.percentile * len(recent)) - 1)])
        if target >= self.delay:
            self.delay = target
        else:
            self.delay += (target - self.delay) * self.decay
        return pts + base + self.delay


class StreamDecoder(QThread):
    frame_ready = pyqtSignal()                 # yangi kadr tayyor (GUI update() chaqiradi)
    session_changed = pyqtSignal(int, int)     # video o'lchami (kenglik, balandlik)
    # dekodlangan fps, ko'rsatilgan fps, tashlangan kadrlar, bufer (ms), ekran tinchmi (faqat takror kadrlar)
    stats = pyqtSignal(float, float, int, float, bool)
    stream_error = pyqtSignal(str)

    def __init__(self, sock: socket.socket, parent=None, smooth: bool = False, stats_log: Optional[str] = None):
        super().__init__(parent)
        self.sock = sock
        self.smooth = smooth
        self.stats_log = stats_log
        self._running = True
        self._lock = threading.Lock()
        self._latest: Optional[tuple[QImage, object]] = None  # (rasm, uning xotirasi)
        self._decoded = self._shown = self._dropped = 0
        self._clock = PlayoutClock()
        self._queue: collections.deque = collections.deque()   # (ko'rsatish vaqti, rasm, xotira)
        self._cv = threading.Condition()
        self._presenter: Optional[threading.Thread] = None

    # ------------------------------------------------------------ GUI uchun
    def latest_frame(self) -> Optional[tuple[QImage, object]]:
        """(rasm, xotira) juftligi. Chizish tugaguncha juftlikni ushlab turing:
        QImage xotirani o'zi egallamaydi, xotira ikkinchi elementda."""
        with self._lock:
            return self._latest

    def stop(self) -> None:
        self._running = False
        with self._cv:
            self._cv.notify_all()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # bloklangan recv() ni uyg'otadi
        except OSError:
            pass

    # ------------------------------------------------------------ oqim
    def run(self) -> None:
        if self.smooth:
            self._presenter = threading.Thread(target=self._present_loop, name="FramePacer", daemon=True)
            self._presenter.start()
        try:
            self._loop()
        except (ConnectionError, OSError) as e:
            if self._running:
                self.stream_error.emit(f"Video oqim uzildi: {e}")
        except av.error.FFmpegError as e:
            if self._running:
                self.stream_error.emit(f"Dekodlash xatosi: {e}")
        except Exception as e:  # noqa: BLE001 — QThread'dagi xato butun dasturni to'xtatmasin
            traceback.print_exc()
            if self._running:
                self.stream_error.emit(f"Video xatosi: {type(e).__name__}: {e}")
        finally:
            with self._cv:
                self._running = False
                self._cv.notify_all()
            if self._presenter is not None:
                self._presenter.join(1.0)

    def _make_codec(self):
        codec = av.CodecContext.create("h264", "r")
        try:
            codec.flags |= av.codec.context.Flags.low_delay
        except (AttributeError, TypeError):  # PyAV'ning eski versiyalari
            codec.options = {"flags": "low_delay"}
        codec.thread_type = "SLICE"
        return codec

    def _loop(self) -> None:
        codec = self._make_codec()
        config = b""
        drops_in_row = 0
        t_stats = time.monotonic()
        win_first: Optional[float] = None   # statistika oynasidagi birinchi/oxirgi PTS va kadrlar soni:
        win_last, win_count = 0.0, 0        # telefon chiqargan fps (tarmoq qotishiga bog'liq emas)

        while self._running:
            header = recv_exact(self.sock, 12)
            if header[0] & FLAG_SESSION:
                width, height = struct.unpack_from(">II", header, 4)
                self.session_changed.emit(width, height)
                self._clock.reset()
                continue

            pts_flags, size = struct.unpack(">QI", header)
            data = recv_exact(self.sock, size)
            arrival = time.monotonic()
            if pts_flags & PACKET_FLAG_CONFIG:
                config = data          # SPS/PPS: keyingi kadr bilan birga beriladi (scrcpy ham shunday qiladi)
                continue
            if config:
                data, config = config + data, b""
            pts = (pts_flags & PTS_MASK) / 1e6
            if win_first is None or pts < win_first:
                win_first, win_count = pts, 0
            win_last, win_count = pts, win_count + 1

            for frame in codec.decode(av.Packet(data)):
                self._decoded += 1
                if self.smooth:
                    self._enqueue(frame, self._clock.due(pts, arrival))
                    continue
                if drops_in_row < MAX_CONSECUTIVE_DROPS and self._next_frame_waiting():
                    drops_in_row += 1
                    self._dropped += 1
                    continue
                drops_in_row = 0
                self._publish(frame)

            now = time.monotonic()
            if now - t_stats >= 1.0:
                dt = now - t_stats
                with self._lock:
                    decoded, shown, dropped = self._decoded / dt, self._shown / dt, self._dropped
                    self._decoded = self._shown = 0
                span = win_last - win_first if win_first is not None else 0.0
                phone_fps = (win_count - 1) / span if span > 0 else 0.0
                still = win_count > 0 and phone_fps < STILL_FPS
                buffer_ms = self._clock.delay * 1000 if self.smooth else 0.0
                self.stats.emit(decoded, shown, dropped, buffer_ms, still)
                self._log_stats(decoded, shown, dropped, buffer_ms, still, phone_fps)
                win_first = None
                t_stats = now

    # ------------------------------------------------------------ silliq ko'rsatish (Wi-Fi)
    def _enqueue(self, frame: av.VideoFrame, due: float) -> None:
        image, owner = frame_to_qimage(frame)
        with self._cv:
            self._queue.append((due, image, owner))
            while len(self._queue) > MAX_QUEUE:      # kompyuter ulgurmayapti — eskisini tashlaymiz
                self._queue.popleft()
                self._dropped += 1
            self._cv.notify()

    def _present_loop(self) -> None:
        """Navbatdagi kadrni o'z vaqtida ekranga chiqaradi (alohida oqim)."""
        while True:
            with self._cv:
                while self._running and not self._queue:
                    self._cv.wait(0.5)
                if not self._running:
                    self._queue.clear()
                    return
                due = self._queue[0][0]
                wait = due - time.monotonic()
                if wait > 0.0005:
                    self._cv.wait(wait)              # yangi kadr kelsa ham uyg'onadi — qayta hisoblanadi
                    continue
                _, image, owner = self._queue.popleft()
                now = time.monotonic()
                while self._queue and self._queue[0][0] <= now:   # bir nechtasining vaqti o'tib ketgan —
                    _, image, owner = self._queue.popleft()       # eng yangisini ko'rsatamiz
                    self._dropped += 1
            self._set_latest(image, owner)

    def _log_stats(self, decoded: float, shown: float, dropped: int, buffer_ms: float, still: bool,
                   phone_fps: float = 0.0) -> None:
        if not self.stats_log:
            return
        try:
            os.makedirs(os.path.dirname(self.stats_log), exist_ok=True)
            if os.path.exists(self.stats_log) and os.path.getsize(self.stats_log) > STATS_LOG_LIMIT:
                os.replace(self.stats_log, self.stats_log + ".1")
            with open(self.stats_log, "a") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} mode={'silliq' if self.smooth else 'tez'} "
                        f"telefon={phone_fps:.1f} keldi={decoded:.1f} korsatildi={shown:.1f} tashlangan={dropped} "
                        f"bufer_ms={buffer_ms:.0f} tinch={int(still)}\n")
        except OSError:
            pass

    def _next_frame_waiting(self) -> bool:
        """Soket buferida keyingi media paket to'liq kelib bo'lganmi?"""
        try:
            avail = struct.unpack("i", fcntl.ioctl(self.sock.fileno(), termios.FIONREAD, b"\0\0\0\0"))[0]
            if avail < 12:
                return False
            header = self.sock.recv(12, socket.MSG_PEEK)
        except OSError:
            return False
        if len(header) < 12 or header[0] & FLAG_SESSION:
            return False
        _, size = struct.unpack(">QI", header)
        return avail >= 12 + size

    def _publish(self, frame: av.VideoFrame) -> None:
        image, owner = frame_to_qimage(frame)
        self._set_latest(image, owner)

    def _set_latest(self, image: QImage, owner: object) -> None:
        with self._lock:
            self._latest = (image, owner)           # owner QImage xotirasini tirik saqlaydi
            self._shown += 1
        self.frame_ready.emit()


def frame_to_qimage(frame: av.VideoFrame) -> tuple[QImage, object]:
    """YUV kadrni nusxa olmasdan QImage'ga aylantiradi. Qaytaradi: (rasm, xotira egasi).

    FFmpeg qatorlarni xotirada tekislaydi: masalan kenglik 894 bo'lsa, qator 894*4=3576 emas,
    3584 bayt. Shuning uchun Qt'ga kenglik*4 emas, haqiqiy qator uzunligi (line_size) beriladi.
    """
    rgb = frame.reformat(format="bgra")          # swscale (C) da YUV -> BGRA, yangi xotira
    plane = rgb.planes[0]
    try:
        ptr = sip.voidptr(plane.buffer_ptr)
        image = QImage(ptr, rgb.width, rgb.height, plane.line_size, QImage.Format.Format_RGB32)
        return image, rgb
    except (AttributeError, TypeError):            # buffer_ptr yo'q eski PyAV — nusxa bilan
        arr = np.ascontiguousarray(rgb.to_ndarray())
        image = QImage(arr.data, rgb.width, rgb.height, arr.strides[0], QImage.Format.Format_RGB32)
        return image, arr
