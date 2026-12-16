"""TV pulti — Android TV'ni sichqoncha bilan boshqarish uchun video ostidagi panel.

Android TV'da sensorli ekran yo'q: interfeys pultdagi yo'nalish tugmalari (D-pad) va «OK» bilan
boshqariladi. Tugmalar fokus olmaydi, shuning uchun klaviatura (strelkalar, Enter, Esc) video
oynasida ishlashda davom etadi.
"""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QToolButton

from core.control_protocol import Keycode

from .icons import make_icon

BUTTON = 34

# (ikonka nomi yoki matn, tooltip, keycode, bosib turilganda takrorlansinmi)
GROUPS: list[list[tuple[str, str, int, bool]]] = [
    [("left", "Chapga (←)", Keycode.DPAD_LEFT, True),
     ("up", "Yuqoriga (↑)", Keycode.DPAD_UP, True),
     ("OK", "OK — tanlash (Enter)", Keycode.DPAD_CENTER, False),
     ("down", "Pastga (↓)", Keycode.DPAD_DOWN, True),
     ("right", "O'ngga (→)", Keycode.DPAD_RIGHT, True)],
    [("back", "Orqaga (Esc / o'ng tugma)", Keycode.BACK, False),
     ("home", "Bosh ekran (o'rta tugma)", Keycode.HOME, False),
     ("menu", "Menyu", Keycode.MENU, False),
     ("settings", "Sozlamalar", Keycode.SETTINGS, False)],
    [("vol_down", "Ovozni pasaytirish", Keycode.VOLUME_DOWN, True),
     ("mute", "Ovozsiz", Keycode.VOLUME_MUTE, False),
     ("vol_up", "Ovozni balandlatish", Keycode.VOLUME_UP, True)],
    [("prev", "Oldingi", Keycode.MEDIA_PREVIOUS, False),
     ("rewind", "Orqaga o'tkazish (bosib turing)", Keycode.MEDIA_REWIND, True),
     ("play_pause", "Ijro / pauza", Keycode.MEDIA_PLAY_PAUSE, False),
     ("forward", "Oldinga o'tkazish (bosib turing)", Keycode.MEDIA_FAST_FORWARD, True),
     ("next", "Keyingi", Keycode.MEDIA_NEXT, False)],
    [("CH+", "Kanal + (efir TV bo'lsa)", Keycode.CHANNEL_UP, False),
     ("CH−", "Kanal − (efir TV bo'lsa)", Keycode.CHANNEL_DOWN, False)],
]
TEXT_BUTTONS = {"OK", "CH+", "CH−"}


class TvRemote(QFrame):
    key_pressed = pyqtSignal(int)     # Android keycode

    def __init__(self, parent=None):
        super().__init__(parent, objectName="TvRemote")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(4)
        lay.addStretch(1)
        self.buttons: dict[int, QToolButton] = {}
        for gi, group in enumerate(GROUPS):
            if gi:
                lay.addSpacing(12)
            for kind, tip, code, repeat in group:
                lay.addWidget(self._button(kind, tip, int(code), repeat))
        lay.addStretch(1)

    def _button(self, kind: str, tip: str, code: int, repeat: bool) -> QToolButton:
        b = QToolButton(objectName="RemoteOk" if kind == "OK" else "RemoteButton", toolTip=tip)
        if kind in TEXT_BUTTONS:
            b.setText(kind)
        else:
            b.setIcon(make_icon(kind))
            b.setIconSize(QSize(20, 20))
        b.setFixedSize(BUTTON + (8 if kind == "OK" else 0), BUTTON)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)     # klaviatura video oynasida qolsin
        if repeat:
            b.setAutoRepeat(True)
            b.setAutoRepeatDelay(350)
            b.setAutoRepeatInterval(110)
        b.clicked.connect(lambda _=False, c=code: self.key_pressed.emit(c))
        self.buttons[code] = b
        return b
