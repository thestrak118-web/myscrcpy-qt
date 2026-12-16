"""scrcpy v4.x boshqaruv protokoli (kompyuter -> telefon).

Format manbasi: scrcpy v4.1 app/src/control_msg.c va server ControlMessageReader.java.
Barcha sonlar big-endian. Bu modulda Qt yo'q, shuning uchun uni alohida test qilish oson.
"""

from __future__ import annotations

import socket
import struct
import threading
from enum import IntEnum
from typing import Callable, Optional

INJECT_TEXT_MAX_BYTES = 300
CLIPBOARD_TEXT_MAX_BYTES = (1 << 18) - 14
SCAN_FILE_PATH_MAX_BYTES = 256
START_APP_NAME_MAX_BYTES = 255

POINTER_ID_MOUSE = 0xFFFFFFFFFFFFFFFF          # -1
POINTER_ID_GENERIC_FINGER = 0xFFFFFFFFFFFFFFFE  # -2


class MsgType(IntEnum):
    INJECT_KEYCODE = 0
    INJECT_TEXT = 1
    INJECT_TOUCH_EVENT = 2
    INJECT_SCROLL_EVENT = 3
    BACK_OR_SCREEN_ON = 4
    EXPAND_NOTIFICATION_PANEL = 5
    EXPAND_SETTINGS_PANEL = 6
    COLLAPSE_PANELS = 7
    GET_CLIPBOARD = 8
    SET_CLIPBOARD = 9
    SET_DISPLAY_POWER = 10
    ROTATE_DEVICE = 11
    UHID_CREATE = 12
    UHID_INPUT = 13
    UHID_DESTROY = 14
    OPEN_HARD_KEYBOARD_SETTINGS = 15
    START_APP = 16
    RESET_VIDEO = 17
    CAMERA_SET_TORCH = 18
    CAMERA_ZOOM_IN = 19
    CAMERA_ZOOM_OUT = 20
    RESIZE_DISPLAY = 21
    SCAN_FILE = 22


class KeyAction(IntEnum):
    DOWN = 0
    UP = 1


class MotionAction(IntEnum):
    DOWN = 0
    UP = 1
    MOVE = 2


class Keycode(IntEnum):
    HOME = 3
    BACK = 4
    DPAD_UP = 19
    DPAD_DOWN = 20
    DPAD_LEFT = 21
    DPAD_RIGHT = 22
    DPAD_CENTER = 23    # TV pultidagi «OK»
    VOLUME_UP = 24
    VOLUME_DOWN = 25
    POWER = 26
    A = 29
    TAB = 61
    SPACE = 62
    ENTER = 66
    DEL = 67            # Backspace
    MENU = 82
    MEDIA_PLAY_PAUSE = 85
    MEDIA_NEXT = 87
    MEDIA_PREVIOUS = 88
    MEDIA_REWIND = 89
    MEDIA_FAST_FORWARD = 90
    PAGE_UP = 92
    PAGE_DOWN = 93
    ESCAPE = 111
    FORWARD_DEL = 112   # Delete
    MOVE_HOME = 122
    MOVE_END = 123
    VOLUME_MUTE = 164
    CHANNEL_UP = 166
    CHANNEL_DOWN = 167
    SETTINGS = 176
    APP_SWITCH = 187    # Recent apps


class Meta(IntEnum):
    SHIFT_ON = 0x01
    SHIFT_LEFT_ON = 0x40
    ALT_ON = 0x02
    ALT_LEFT_ON = 0x10
    CTRL_ON = 0x1000
    CTRL_LEFT_ON = 0x2000


BUTTON_PRIMARY = 1


# ---------------------------------------------------------------- yordamchilar
def u16fp(value: float) -> int:
    """[0, 1] oralig'idagi float -> u16 fixed point (scrcpy sc_float_to_u16fp)."""
    v = int(max(0.0, value) * 65536)
    return min(v, 0xFFFF)


def i16fp(value: float) -> int:
    """[-1, 1] oralig'idagi float -> i16 fixed point (scrcpy sc_float_to_i16fp)."""
    v = int(value * 32768)
    return max(-0x8000, min(v, 0x7FFF))


def _utf8_truncated(text: str, max_bytes: int) -> bytes:
    """UTF-8 ga o'giradi va harfni o'rtasidan kesmasdan max_bytes gacha qisqartiradi."""
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return data
    # oxirida yarim qolgan harf bo'lsa, faqat o'sha tashlanadi
    return data[:max_bytes].decode("utf-8", "ignore").encode("utf-8")


def _string(text: str, max_bytes: int) -> bytes:
    data = _utf8_truncated(text, max_bytes)
    return struct.pack(">I", len(data)) + data


# ---------------------------------------------------------------- xabarlar
def inject_keycode(action: int, keycode: int, repeat: int = 0, metastate: int = 0) -> bytes:
    return struct.pack(">BBIII", MsgType.INJECT_KEYCODE, action, keycode, repeat, metastate)


def inject_text(text: str) -> bytes:
    return struct.pack(">B", MsgType.INJECT_TEXT) + _string(text, INJECT_TEXT_MAX_BYTES)


def inject_touch(action: int, x: int, y: int, width: int, height: int,
                 pressure: float = 1.0, pointer_id: int = POINTER_ID_GENERIC_FINGER,
                 action_button: int = 0, buttons: int = 0) -> bytes:
    return struct.pack(">BBQiiHHHII", MsgType.INJECT_TOUCH_EVENT, action, pointer_id,
                       x, y, width, height, u16fp(pressure), action_button, buttons)


def inject_scroll(x: int, y: int, width: int, height: int,
                  hscroll: float, vscroll: float, buttons: int = 0) -> bytes:
    """hscroll/vscroll: [-16, 16] oralig'ida (scrcpy shunday normallashtiradi)."""
    h = i16fp(max(-1.0, min(1.0, hscroll / 16)))
    v = i16fp(max(-1.0, min(1.0, vscroll / 16)))
    return struct.pack(">BiiHHhhI", MsgType.INJECT_SCROLL_EVENT, x, y, width, height, h, v, buttons)


def back_or_screen_on(action: int) -> bytes:
    return struct.pack(">BB", MsgType.BACK_OR_SCREEN_ON, action)


def set_clipboard(text: str, paste: bool, sequence: int = 0) -> bytes:
    """sequence=0 bo'lsa telefon tasdiq (ACK) yubormaydi."""
    return struct.pack(">BQB", MsgType.SET_CLIPBOARD, sequence, 1 if paste else 0) + \
        _string(text, CLIPBOARD_TEXT_MAX_BYTES)


def set_display_power(on: bool) -> bytes:
    return struct.pack(">BB", MsgType.SET_DISPLAY_POWER, 1 if on else 0)


def scan_file(path: str) -> bytes:
    """Telefonga yuklangan faylni galereya/fayl menejerida darhol ko'rinadigan qiladi."""
    return struct.pack(">B", MsgType.SCAN_FILE) + _string(path, SCAN_FILE_PATH_MAX_BYTES)


def start_app(name: str, force_stop: bool = False) -> bytes:
    """Ilovani paket nomi bilan ochadi. force_stop=True bo'lsa avval to'xtatadi ("+" prefiksi)."""
    if force_stop and not name.startswith("+"):
        name = "+" + name
    data = _utf8_truncated(name, START_APP_NAME_MAX_BYTES)
    return struct.pack(">BB", MsgType.START_APP, len(data)) + data


def simple(msg_type: MsgType) -> bytes:
    """Qo'shimcha ma'lumotsiz xabarlar (panelni ochish, burish va h.k.)."""
    return struct.pack(">B", msg_type)


# ---------------------------------------------------------------- telefondan keladigan xabarlar
DEVICE_MSG_CLIPBOARD = 0      # [0][u32 uzunlik][utf8 matn]
DEVICE_MSG_ACK_CLIPBOARD = 1  # [1][u64 sequence]
DEVICE_MSG_UHID_OUTPUT = 2    # [2][u16 id][u16 uzunlik][ma'lumot]


def parse_device_messages(buf: bytearray) -> list[tuple[int, object]]:
    """Buferdan to'liq kelgan xabarlarni ajratib oladi (va buferdan o'chiradi).

    Qaytaradi: [(turi, qiymat), ...]. Chala xabar buferda keyingi o'qishgacha qoladi.
    """
    out: list[tuple[int, object]] = []
    while buf:
        kind = buf[0]
        if kind == DEVICE_MSG_CLIPBOARD:
            if len(buf) < 5:
                break
            size = int.from_bytes(buf[1:5], "big")
            if len(buf) < 5 + size:
                break
            out.append((kind, bytes(buf[5:5 + size]).decode("utf-8", "replace")))
            del buf[:5 + size]
        elif kind == DEVICE_MSG_ACK_CLIPBOARD:
            if len(buf) < 9:
                break
            out.append((kind, int.from_bytes(buf[1:9], "big")))
            del buf[:9]
        elif kind == DEVICE_MSG_UHID_OUTPUT:
            if len(buf) < 5:
                break
            size = int.from_bytes(buf[3:5], "big")
            if len(buf) < 5 + size:
                break
            out.append((kind, bytes(buf[5:5 + size])))
            del buf[:5 + size]
        else:                       # noma'lum tur — sinxronlashni tiklab bo'lmaydi
            out.append((-1, kind))
            buf.clear()
    return out


# ---------------------------------------------------------------- kanal
class ControlChannel:
    """Boshqaruv soketi: xabarlarni yuboradi va telefondan kelganlarini (clipboard) o'qiydi.

    Telefondan keladigan xabarlarni o'qib turish shart: aks holda bufer to'lib, telefon
    tomoni qotib qolishi mumkin. O'qish to'xtasa (b''), ulanish uzilgan.
    """

    def __init__(self, sock: socket.socket, on_closed: Optional[Callable[[], None]] = None,
                 on_clipboard: Optional[Callable[[str], None]] = None):
        self.sock = sock
        self._lock = threading.Lock()
        self._on_closed = on_closed
        self._on_clipboard = on_clipboard
        self.alive = True
        self._reader = threading.Thread(target=self._read_loop, name="control-reader", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        buf = bytearray()
        try:
            while self.alive:
                data = self.sock.recv(65536)
                if not data:
                    break
                buf += data
                for kind, value in parse_device_messages(buf):
                    if kind == DEVICE_MSG_CLIPBOARD and self._on_clipboard:
                        self._on_clipboard(value)
        except OSError:
            pass
        self._mark_closed()

    def _mark_closed(self) -> None:
        if self.alive:
            self.alive = False
            if self._on_closed:
                self._on_closed()

    def send(self, data: bytes) -> bool:
        if not self.alive:
            return False
        try:
            with self._lock:
                self.sock.sendall(data)
            return True
        except OSError:
            self._mark_closed()
            return False

    # qulay usullar
    def press_key(self, keycode: int, metastate: int = 0) -> None:
        self.send(inject_keycode(KeyAction.DOWN, keycode, 0, metastate) +
                  inject_keycode(KeyAction.UP, keycode, 0, metastate))

    def type_text(self, text: str) -> None:
        """Uzun matnni 300 baytlik bo'laklarga bo'lib yuboradi."""
        while text:
            chunk = _utf8_truncated(text, INJECT_TEXT_MAX_BYTES).decode("utf-8")
            if not chunk:
                break
            self.send(inject_text(chunk))
            text = text[len(chunk):]

    def paste_text(self, text: str) -> None:
        """ASCII bo'lmagan matnni (masalan, o‘zbekcha ‘ yoki kirill) clipboard orqali joylaydi."""
        self.send(set_clipboard(text, paste=True))

    def close(self) -> None:
        self.alive = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
