"""scrcpy sessiyasi: serverni telefonga yuklash, adb forward tunnel, video va boshqaruv soketlariga ulanish.

Ulanish tartibi (scrcpy v4.1, forward tunnel):
  1. adb push scrcpy-server -> /data/local/tmp
  2. adb forward tcp:<port> localabstract:scrcpy_<scid>
  3. adb shell app_process ... Server <versiya> key=value...
  4. 1-soket (video): telefon 1 ta "dummy" bayt yuboradi -> server tayyor
  5. (ovoz yoqilgan bo'lsa) 2-soket: ovoz, keyin boshqaruv soketi
  6. video soketida: qurilma nomi (64 bayt) + kodek id (u32)
"""

from __future__ import annotations

import collections
import random
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass

from .adb_manager import DEVICE_SERVER_PATH, AdbError, AdbManager

CODEC_H264 = 0x68323634  # "h264"
DEVICE_NAME_LENGTH = 64


class SessionError(RuntimeError):
    pass


@dataclass
class StreamConfig:
    max_size: int = 1024          # 0 = telefonning asl o'lchami
    bit_rate: int = 8_000_000
    max_fps: int = 60
    stay_awake: bool = True
    audio: bool = True            # telefon ovozini kompyuterda chalish (Android 11+)
    show_touches: bool = False    # telefonda bosilgan joylarni ko'rsatish


# Wi-Fi tezkor rejimi. O'lchov (2026-12-12, Galaxy Note20 Ultra, 2.4 GHz, adb ~28 Mbit/s):
#   Asl 1440x3088 / 16M / 120fps -> to'liq kadr 418 ms (max 793), PC dekodlash 19.9 ms/kadr (60 fps'ga ulgurmaydi)
#   1920 px / 8M / 60fps         -> 185 ms (max 384), dekodlash 9.2 ms/kadr
# H.265 kechikishni kamaytirmadi (184 ms), PC dekodlashi esa og'irroq — shuning uchun H.264 qoldirildi.
WIFI_MAX_SIZE = 1920
WIFI_MAX_BITRATE = 8_000_000
WIFI_MAX_FPS = 60


def wifi_profile(max_size: int, bit_rate: int, max_fps: int) -> tuple[int, int, int]:
    """Wi-Fi uchun sozlamalarni chegaralaydi (foydalanuvchi tanlagani kichikroq bo'lsa — o'zgarmaydi)."""
    size = WIFI_MAX_SIZE if (not max_size or max_size > WIFI_MAX_SIZE) else max_size
    return size, min(bit_rate, WIFI_MAX_BITRATE), min(max_fps, WIFI_MAX_FPS)


def recv_exact(sock: socket.socket, size: int) -> bytes:
    """Aynan `size` bayt o'qiydi; soket yopilsa ConnectionError."""
    buf = bytearray(size)
    view = memoryview(buf)
    got = 0
    while got < size:
        n = sock.recv_into(view[got:], size - got)
        if n == 0:
            raise ConnectionError("soket yopildi")
        got += n
    return bytes(buf)


class ScrcpySession:
    def __init__(self, adb: AdbManager, serial: str, config: StreamConfig):
        self.adb = adb
        self.serial = serial
        self.config = config
        self.port: int | None = None
        self.proc: subprocess.Popen | None = None
        self.video_sock: socket.socket | None = None
        self.control_sock: socket.socket | None = None
        self.audio_sock: socket.socket | None = None
        self.device_name = ""
        self.hw_serial = ""           # ro.serialno — USB va Wi-Fi'da bir xil (PIN shunga bog'lanadi)
        self.server_version = ""
        self.log: collections.deque[str] = collections.deque(maxlen=60)

    # ------------------------------------------------------------ ishga tushirish
    def start(self, connect_timeout: float = 10.0) -> None:
        """Bloklovchi: GUI oqimida emas, alohida oqimda chaqiring."""
        try:
            server = self.adb.find_server()
            self.server_version = server.version
            self.adb.push(self.serial, server.path, DEVICE_SERVER_PATH, timeout=60)
            try:
                self.hw_serial = self.adb.shell(self.serial, "getprop", "ro.serialno").strip()
            except AdbError:
                self.hw_serial = ""

            scid = random.randint(1, 0x7FFFFFFF)
            self.port = self.adb.forward(self.serial, f"localabstract:scrcpy_{scid:08x}")
            self.proc = self.adb.start_server(self.serial, server, self._params(scid))
            threading.Thread(target=self._read_log, name="server-log", daemon=True).start()

            self.video_sock = self._connect_first(connect_timeout)
            if self.config.audio:
                self.audio_sock = self._connect()   # kodek id'ni AudioPlayer o'qiydi
            self.control_sock = self._connect()

            name = recv_exact(self.video_sock, DEVICE_NAME_LENGTH)
            self.device_name = name.split(b"\0", 1)[0].decode("utf-8", "replace")
            codec_id, = struct.unpack(">I", recv_exact(self.video_sock, 4))
            if codec_id != CODEC_H264:
                raise SessionError(f"Kutilmagan video kodek: 0x{codec_id:08x}")

            self.video_sock.settimeout(None)
            self.control_sock.settimeout(None)
        except (AdbError, SessionError):
            self.stop()
            raise
        except (OSError, ConnectionError) as e:
            self.stop()
            raise SessionError(f"Ulanishda xato: {e}. {self._last_log()}") from e

    def _params(self, scid: int) -> dict:
        c = self.config
        params = {
            "scid": f"{scid:08x}",
            "log_level": "info",
            "tunnel_forward": True,
            "audio": c.audio,
            "control": True,
            "video_codec": "h264",
            "video_bit_rate": c.bit_rate,
            "max_fps": c.max_fps,
            "clipboard_autosync": True,      # telefon clipboard'i o'zgarsa xabar keladi
            "stay_awake": c.stay_awake,
        }
        if c.audio:
            params["audio_codec"] = "raw"     # dekodlashsiz PCM — eng kam kechikish
        if c.show_touches:
            params["show_touches"] = True     # server sessiya tugagach asl holatga qaytaradi
        if c.max_size:
            params["max_size"] = c.max_size
        return params

    def _connect(self) -> socket.socket:
        s = socket.create_connection(("127.0.0.1", self.port), timeout=3)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # Nagle o'chiriladi
        return s

    def _connect_first(self, timeout: float) -> socket.socket:
        """adb forward ulanishni darhol qabul qiladi, shuning uchun dummy baytni kutib tekshiramiz."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc and self.proc.poll() is not None:
                time.sleep(0.2)  # oxirgi log qatorlari yetib kelsin
                raise SessionError(f"Server to'xtab qoldi. {self._last_log()}")
            try:
                s = self._connect()
                s.settimeout(2)
                if s.recv(1):
                    return s
                s.close()
            except OSError:
                pass
            time.sleep(0.1)
        raise SessionError(f"Serverga {timeout:.0f} soniyada ulanib bo'lmadi. {self._last_log()}")

    def _read_log(self) -> None:
        proc = self.proc
        if not proc or not proc.stdout:
            return
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                self.log.append(line)
                print("[server]", line, flush=True)

    def _last_log(self) -> str:
        errors = [l for l in self.log if "ERROR" in l or "Exception" in l or "does not match" in l]
        return ("Server: " + " | ".join(errors[-3:])) if errors else ""

    # ------------------------------------------------------------ to'xtatish
    def stop(self) -> None:
        for s in (self.video_sock, self.audio_sock, self.control_sock):
            if s:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()
        self.video_sock = self.control_sock = self.audio_sock = None
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        if self.port:
            self.adb.remove_forward(self.serial, self.port)
            self.port = None
