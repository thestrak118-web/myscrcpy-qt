"""Telefon ovozini kompyuterda chalish.

Server `audio_codec=raw` bilan ishga tushiriladi: 48 kHz, stereo, 16-bit PCM — dekodlash shart emas,
shuning uchun kechikish minimal. Ovoz tizimdagi `pw-play` (PipeWire), `paplay` yoki `aplay` orqali chiqadi.

Kechikish nazorati: telefon va kompyuter soatlari biroz farq qiladi, tarmoq ham notekis — shuning uchun
navbatdagi ovoz MAX_BUFFER dan oshsa, paket tashlab yuboriladi (ovoz "orqada qolib ketmaydi").
"""

from __future__ import annotations

import shutil
import socket
import struct
import subprocess
import threading
import time
from typing import Callable, Optional

from .session import recv_exact

CODEC_DISABLED = 0
CODEC_ERROR = 1
CODEC_RAW = 0x00726177       # "raw"
PACKET_FLAG_CONFIG = 1 << 62
BYTES_PER_SECOND = 48000 * 2 * 2
MAX_BUFFER = 0.12            # soniya

SINKS = [
    ["pw-play", "--raw", "--rate", "48000", "--channels", "2", "--format", "s16", "--latency", "20ms", "-"],
    ["paplay", "--raw", "--format=s16le", "--rate=48000", "--channels=2", "--latency-msec=20"],
    ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-r", "48000", "-c", "2", "--buffer-time=60000"],
]


class AudioPlayer(threading.Thread):
    def __init__(self, sock: socket.socket, on_status: Callable[[str], None]):
        super().__init__(name="audio", daemon=True)
        self.sock = sock
        self.on_status = on_status
        self.muted = False
        self.dropped = 0
        self._running = True
        self._proc: Optional[subprocess.Popen] = None

    @staticmethod
    def _open_sink() -> Optional[subprocess.Popen]:
        for cmd in SINKS:
            if shutil.which(cmd[0]):
                try:
                    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL, bufsize=0)
                except OSError:
                    continue
        return None

    def run(self) -> None:
        try:
            codec, = struct.unpack(">I", recv_exact(self.sock, 4))
            if codec == CODEC_DISABLED:
                return self.on_status("Ovoz: telefon ovoz uzatishni qo'llab-quvvatlamaydi (Android 11+ kerak)")
            if codec == CODEC_ERROR:
                return self.on_status("Ovoz: telefonda ovozni olishda xato")
            if codec != CODEC_RAW:
                return self.on_status(f"Ovoz: kutilmagan kodek 0x{codec:08x}")
            self._proc = self._open_sink()
            if not self._proc:
                self.on_status("Ovoz: pw-play / paplay / aplay topilmadi")
            self._loop()
        except (ConnectionError, OSError):
            pass
        finally:
            self._close_sink()

    def _loop(self) -> None:
        start, written = 0.0, 0.0
        while self._running:
            header = recv_exact(self.sock, 12)
            pts_flags, size = struct.unpack(">QI", header)
            data = recv_exact(self.sock, size)   # ovoz o'chirilgan bo'lsa ham o'qiymiz (bufer to'lmasin)
            if pts_flags & PACKET_FLAG_CONFIG or self.muted or not self._proc:
                continue
            now = time.monotonic()
            buffered = written - (now - start)
            if buffered < 0:                     # bo'shab qolgan (tarmoq kechikdi) — hisobni qayta boshlaymiz
                start, written, buffered = now, 0.0, 0.0
            if buffered > MAX_BUFFER:
                self.dropped += 1
                continue
            try:
                self._proc.stdin.write(data)
            except (BrokenPipeError, OSError):
                self.on_status("Ovoz: pleyer yopildi")
                self._close_sink()
                continue
            written += len(data) / BYTES_PER_SECOND

    def _close_sink(self) -> None:
        proc, self._proc = self._proc, None
        if proc:
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.kill()
            proc.wait()

    def stop(self) -> None:
        self._running = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._close_sink()
