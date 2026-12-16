"""«TV pulti» oynasi — webOS (LG, Ziffler...) va Samsung televizorlarini tarmoq orqali boshqarish.

Ekran uzatilmaydi (bu TV'larda ADB yo'q), lekin: yo'nalish tugmalari / OK / orqaga / bosh ekran, ovoz,
kanal, ilovani ochish, matn yozish, o'chirish. webOS ekran rasmini bersa — tepada kichik ko'rinish.
Barcha tarmoq chaqiruvlari bitta fon oqimida navbat bilan (tugmalar tartibi aralashmasin).
"""

from __future__ import annotations

import queue
import threading
from typing import Callable, Optional

from PyQt6.QtCore import QSettings, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QKeyEvent, QPixmap
from PyQt6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout,
                             QWidget)

from core.control_protocol import Keycode
from core.tv_control import TvClient, TvControlError, make_client, supported_keys

from .icons import make_icon
from .tv_remote import TvRemote
from .widgets import Spinner

KEYMAP = {Qt.Key.Key_Left: Keycode.DPAD_LEFT, Qt.Key.Key_Right: Keycode.DPAD_RIGHT, Qt.Key.Key_Up: Keycode.DPAD_UP,
          Qt.Key.Key_Down: Keycode.DPAD_DOWN, Qt.Key.Key_Return: Keycode.DPAD_CENTER,
          Qt.Key.Key_Enter: Keycode.DPAD_CENTER, Qt.Key.Key_Escape: Keycode.BACK, Qt.Key.Key_Backspace: Keycode.BACK,
          Qt.Key.Key_Home: Keycode.HOME, Qt.Key.Key_PageUp: Keycode.CHANNEL_UP,
          Qt.Key.Key_PageDown: Keycode.CHANNEL_DOWN, Qt.Key.Key_Plus: Keycode.VOLUME_UP,
          Qt.Key.Key_Minus: Keycode.VOLUME_DOWN, Qt.Key.Key_Space: Keycode.MEDIA_PLAY_PAUSE}
PREVIEW_MS = 1200


def settings_key(ip: str) -> str:
    return f"tv_keys/{ip.replace('.', '_')}"


class TvControlWindow(QWidget):
    _result = pyqtSignal(object, object)        # (callback, qiymat) — fon oqimidan GUI'ga
    _prompt = pyqtSignal()

    def __init__(self, platform: str, ip: str, name: str = "", settings: Optional[QSettings] = None,
                 client: Optional[TvClient] = None, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.platform, self.ip, self.name = platform, ip, name or ip
        self.settings = settings or QSettings("myscrcpy", "myscrcpy-qt")
        key = str(self.settings.value(settings_key(ip), "") or "")
        self.client = client or make_client(platform, ip, key)
        self.connected = False
        self._preview_busy = False
        self._jobs: queue.Queue = queue.Queue()
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._result.connect(lambda cb, value: cb(value) if cb else None)
        self._prompt.connect(self._on_prompt)

        self.setWindowTitle(f"{self.name} — TV pulti — myscrcpy")
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(10)

        self.preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(240)
        self.preview.setStyleSheet("background: #0b0d10; border-radius: 8px;")
        self.preview.hide()                      # faqat TV ekran rasmini bersa ko'rinadi
        v.addWidget(self.preview, 1)

        head = QHBoxLayout()
        self.spinner = Spinner(16)
        head.addWidget(self.spinner)
        self.status = QLabel("", objectName="Muted", wordWrap=True)
        head.addWidget(self.status, 1)
        self.retry_btn = QPushButton("Qayta ulash")
        self.retry_btn.clicked.connect(self.start)
        self.retry_btn.hide()
        head.addWidget(self.retry_btn)
        self.power_btn = QPushButton(icon=make_icon("power"), toolTip="TV'ni o'chirish")
        self.power_btn.setFixedWidth(36)
        self.power_btn.clicked.connect(self._power_off)
        head.addWidget(self.power_btn)
        v.addLayout(head)

        self.remote = TvRemote()
        self.remote.key_pressed.connect(self.send_key)
        ok = supported_keys(platform)
        for code, b in self.remote.buttons.items():
            b.setVisible(code in ok)                 # bu TV'da yo'q tugmalar ko'rsatilmaydi
        v.addWidget(self.remote)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.apps_combo = QComboBox(toolTip="TV'dagi ilovani ochish")
        self.apps_combo.addItem("Ilovani ochish…", "")
        self.apps_combo.setMinimumWidth(180)
        self.apps_combo.activated.connect(self._launch_selected)
        row.addWidget(self.apps_combo)
        self.text_edit = QLineEdit(placeholderText="TV'ga matn yozish (qidiruv maydoni ochiq bo'lsa) — Enter",
                                   toolTip="TV'da klaviatura ochiq bo'lganda matnni yuboradi")
        self.text_edit.returnPressed.connect(self._send_text)
        row.addWidget(self.text_edit, 1)
        v.addLayout(row)

        self.setMinimumWidth(max(560, self.remote.sizeHint().width() + 28))
        self.preview_timer = QTimer(self, interval=PREVIEW_MS, timeout=self._refresh_preview)
        self._set_controls(False)
        self._worker.start()

    # ------------------------------------------------------------ fon oqimi
    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            fn, on_done, on_fail = job
            try:
                value = fn()
            except TvControlError as e:
                self._emit(on_fail, str(e))
            except Exception as e:              # kutilmagan — oyna qotib qolmasin
                self._emit(on_fail, f"{type(e).__name__}: {e}")
            else:
                self._emit(on_done, value)

    def _emit(self, cb, value) -> None:
        try:
            self._result.emit(cb, value)
        except RuntimeError:                    # oyna allaqachon yopilgan/o'chirilgan
            pass

    def submit(self, fn: Callable, on_done: Optional[Callable] = None,
               on_fail: Optional[Callable[[str], None]] = None) -> None:
        self._jobs.put((fn, on_done, on_fail or self._on_error))

    # ------------------------------------------------------------ holat
    def _set_status(self, text: str, busy: bool = False, error: bool = False) -> None:
        self.status.setText(text)
        self.status.setStyleSheet("color: #f0a5a5;" if error else "")
        self.spinner.setVisible(busy)

    def _set_controls(self, on: bool) -> None:
        for w in (self.remote, self.apps_combo, self.text_edit, self.power_btn):
            w.setEnabled(on)

    def start(self) -> None:
        self.retry_btn.hide()
        self._set_controls(False)
        self._set_status(f"{self.ip} ga ulanmoqda…", busy=True)
        self.submit(lambda: self.client.connect(on_prompt=self._prompt.emit), self._on_connected, self._on_fail)

    def _on_prompt(self) -> None:
        self._set_status("TV ekranida ruxsat so'raldi — pult bilan «Ruxsat berish» (Allow / Yes) ni tanlang "
                         "(bir marta)", busy=True)

    def _on_connected(self, key: str) -> None:
        self.connected = True
        if key:
            self.settings.setValue(settings_key(self.ip), key)
        self._set_status("✓ Ulandi — tugmalar, strelkalar, Enter, Esc ishlaydi")
        self._set_controls(True)
        self.setFocus()
        self.submit(self.client.apps, self._fill_apps, lambda _m: None)
        if self.client.can_screenshot:
            self._refresh_preview()

    def _on_fail(self, msg: str) -> None:
        self.connected = False
        self._set_controls(False)
        self.preview_timer.stop()
        self._set_status(msg, error=True)
        self.retry_btn.show()

    def _on_error(self, msg: str) -> None:
        if "uzildi" in msg or "aloqa yo'q" in msg:
            return self._on_fail(msg + " — «Qayta ulash» ni bosing")
        self._set_status(msg, error=True)

    # ------------------------------------------------------------ amallar
    def send_key(self, code: int) -> None:
        if self.connected:
            self.submit(lambda: self.client.key(code))

    def _send_text(self) -> None:
        text = self.text_edit.text()
        if text and self.connected:
            self.submit(lambda: self.client.text(text, enter=True),
                        lambda _r: self._set_status("✓ Matn yuborildi"))
            self.text_edit.clear()

    def _fill_apps(self, apps: list[tuple[str, str]]) -> None:
        self.apps_combo.clear()
        self.apps_combo.addItem(f"Ilovani ochish… ({len(apps)})" if apps else "Ilovalar ro'yxati yo'q", "")
        for title, app_id in apps:
            self.apps_combo.addItem(title, app_id)

    def _launch_selected(self, index: int) -> None:
        app_id = self.apps_combo.itemData(index)
        title = self.apps_combo.itemText(index)
        self.apps_combo.setCurrentIndex(0)
        if app_id and self.connected:
            self.submit(lambda: self.client.launch(app_id), lambda _r: self._set_status(f"✓ Ochildi: {title}"))
        self.setFocus()

    def _power_off(self) -> None:
        if QMessageBox.question(self, "TV'ni o'chirish",
                                f"{self.name} o'chirilsinmi?\nKeyin uni pult bilan yoqish kerak bo'ladi.") \
                != QMessageBox.StandardButton.Yes:
            return
        self.submit(self.client.power_off, lambda _r: self._on_fail("TV o'chirildi"))

    def _refresh_preview(self) -> None:
        if self._preview_busy or not self.connected or not self.isVisible():
            return
        self._preview_busy = True

        def done(data: bytes) -> None:
            self._preview_busy = False
            pm = QPixmap()
            if not data or not pm.loadFromData(data):
                return self._no_preview()
            self.preview.show()
            self.preview.setPixmap(pm.scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
            if not self.preview_timer.isActive():
                self.preview_timer.start()

        def failed(_msg: str) -> None:
            self._preview_busy = False
            self._no_preview()

        self.submit(self.client.screenshot, done, failed)

    def _no_preview(self) -> None:
        self.preview_timer.stop()
        if self.preview.isVisible():
            self.preview.hide()
            self.adjustSize()

    # ------------------------------------------------------------ klaviatura va yopish
    def keyPressEvent(self, e: QKeyEvent) -> None:
        if not self.text_edit.hasFocus() and self.connected:
            code = KEYMAP.get(Qt.Key(e.key()))
            if code is not None and int(code) in supported_keys(self.platform):
                return self.send_key(int(code))
        super().keyPressEvent(e)

    def closeEvent(self, e) -> None:
        self.preview_timer.stop()
        self.connected = False
        self._jobs.put((self.client.close, None, lambda _m: None))
        self._jobs.put(None)
        super().closeEvent(e)

    def sizeHint(self) -> QSize:
        return QSize(640, 200)
