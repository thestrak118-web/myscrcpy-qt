"""Telefon ekran qulfini PIN (yoki parol) bilan ochish.

Xavfsizlik:
  - PIN GNOME Keyring'da (Secret Service) shifrlangan holda saqlanadi, oddiy faylga yozilmaydi.
  - Faqat BITTA urinish: noto'g'ri PIN'da qayta urinilmaydi (Android bir necha xatodan keyin bloklaydi).
  - PIN makroga, logga yoki holat qatoriga yozilmaydi.
"""

from __future__ import annotations

import re
import time
from typing import Callable, Optional

from . import control_protocol as cp
from .adb_manager import AdbError, AdbManager

KEYCODE_WAKEUP = 224
KEYRING_SERVICE = "myscrcpy"
PIN_RE = re.compile(r"[\x21-\x7e]{4,32}")   # ASCII, bo'sh joysiz (PIN yoki oddiy parol)


def valid_pin(pin: str) -> bool:
    return bool(PIN_RE.fullmatch(pin))


# ---------------------------------------------------------------- holat
def is_locked(adb: AdbManager, serial: str) -> bool:
    out = adb.shell(serial, "dumpsys", "window", timeout=10)
    m = re.search(r"isKeyguardShowing=(true|false)", out)
    if m:
        return m.group(1) == "true"
    return "mDreamingLockscreen=true" in out


def is_screen_on(adb: AdbManager, serial: str) -> bool:
    out = adb.shell(serial, "dumpsys", "power", timeout=10)
    return "mWakefulness=Awake" in out


# ---------------------------------------------------------------- saqlash
class PinStore:
    """GNOME Keyring orqali PIN saqlash. Keyring bo'lmasa — saqlanmaydi (har safar so'raladi)."""

    def __init__(self):
        try:
            import keyring
            from keyring.backends import fail
            try:  # GLib'siz SecretService (libsecret backend Qt'ning GLib sikli bilan to'qnashadi)
                from keyring.backends import SecretService
                backend = SecretService.Keyring()
                if backend.priority > 0:
                    keyring.set_keyring(backend)
            except Exception:  # noqa: BLE001 — bo'lmasa standart backend qoladi
                pass
            self._kr = keyring
            self.available = not isinstance(keyring.get_keyring(), fail.Keyring)
        except Exception:  # noqa: BLE001 — keyring o'rnatilmagan yoki ishlamaydi
            self._kr = None
            self.available = False

    def get(self, device_id: str) -> Optional[str]:
        if not self.available or not device_id:
            return None
        try:
            return self._kr.get_password(KEYRING_SERVICE, device_id)
        except Exception:  # noqa: BLE001
            return None

    def set(self, device_id: str, pin: str) -> bool:
        if not self.available or not device_id:
            return False
        try:
            self._kr.set_password(KEYRING_SERVICE, device_id, pin)
            return True
        except Exception:  # noqa: BLE001
            return False

    def delete(self, device_id: str) -> bool:
        if not self.available or not device_id:
            return False
        try:
            self._kr.delete_password(KEYRING_SERVICE, device_id)
            return True
        except Exception:  # noqa: BLE001
            return False


# ---------------------------------------------------------------- ochish
def unlock_messages(pin: str, width: int, height: int) -> list[tuple[bytes, float]]:
    """Qulfni ochish uchun (xabar, keyingi kutish soniyasi) ro'yxati. Alohida — test qilish oson bo'lsin."""
    seq: list[tuple[bytes, float]] = [
        (cp.inject_keycode(cp.KeyAction.DOWN, KEYCODE_WAKEUP) +
         cp.inject_keycode(cp.KeyAction.UP, KEYCODE_WAKEUP), 0.7),
    ]
    # Pastdan yuqoriga surish — PIN oynasini chiqaradi
    x = width // 2
    y0, y1 = int(height * 0.85), int(height * 0.30)
    steps = 6
    seq.append((cp.inject_touch(cp.MotionAction.DOWN, x, y0, width, height, 1.0), 0.02))
    for i in range(1, steps + 1):
        y = y0 + (y1 - y0) * i // steps
        seq.append((cp.inject_touch(cp.MotionAction.MOVE, x, y, width, height, 1.0), 0.03))
    seq.append((cp.inject_touch(cp.MotionAction.UP, x, y1, width, height, 0.0), 0.9))
    seq.append((cp.inject_text(pin), 0.3))
    seq.append((cp.inject_keycode(cp.KeyAction.DOWN, cp.Keycode.ENTER) +
                cp.inject_keycode(cp.KeyAction.UP, cp.Keycode.ENTER), 1.5))
    return seq


def unlock(adb: AdbManager, serial: str, send: Callable[[bytes], bool],
           video_size: Callable[[], tuple[int, int]], pin: str) -> tuple[bool, str]:
    """Bloklovchi (fon oqimida chaqiring). Qaytaradi: (muvaffaqiyat, xabar)."""
    if not valid_pin(pin):
        return False, "PIN kamida 4 belgi bo'lishi kerak (bo'sh joysiz)"
    try:
        if not is_locked(adb, serial):
            if not is_screen_on(adb, serial):
                send(cp.inject_keycode(cp.KeyAction.DOWN, KEYCODE_WAKEUP) +
                     cp.inject_keycode(cp.KeyAction.UP, KEYCODE_WAKEUP))
            return True, "Telefon allaqachon ochiq"
        width, height = video_size()
        if not width or not height:
            return False, "Video o'lchami noma'lum — avval ulaning"
        for data, wait in unlock_messages(pin, width, height):
            if not send(data):
                return False, "Ulanish uzildi"
            time.sleep(wait)
        if is_locked(adb, serial):
            return False, ("Qulf ochilmadi — PIN noto'g'ri bo'lishi mumkin. "
                           "Telefon bloklanmasligi uchun qayta urinilmadi")
        return True, "Qulf ochildi"
    except AdbError as e:
        return False, f"Holatni tekshirib bo'lmadi: {e}"
