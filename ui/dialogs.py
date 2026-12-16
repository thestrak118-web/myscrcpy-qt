"""Kichik dialoglar: ilovani nomi bilan ochish, makroni ijro etish sozlamalari."""

from __future__ import annotations

import os

from PyQt6.QtCore import QProcess, Qt
from PyQt6.QtWidgets import (QCheckBox, QCompleter, QDialog, QDialogButtonBox, QDoubleSpinBox,
                             QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                             QSpinBox, QVBoxLayout)

from core.adb_manager import AdbManager
from core.macro import Macro
from core.unlock import valid_pin


class AppLauncherDialog(QDialog):
    """Paket nomini tanlash (o'rnatilgan ilovalar ro'yxatidan avtomatik to'ldirish bilan)."""

    def __init__(self, adb: AdbManager, serial: str, last: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ilovani ochish")
        self.setMinimumWidth(420)
        self.edit = QLineEdit(last, placeholderText="masalan: uz.consort.growz")
        self.edit.setClearButtonEnabled(True)
        self.third_party = QCheckBox("Faqat o'rnatilgan ilovalar (tizim ilovalarisiz)", checked=True)
        self.third_party.toggled.connect(self._load)
        self.force = QCheckBox("Avval to'xtatib, toza ishga tushirish (force-stop)")
        self.info = QLabel("Ilovalar ro'yxati yuklanmoqda...", objectName="Muted")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Ochish")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Paket nomi:"))
        v.addWidget(self.edit)
        v.addWidget(self.third_party)
        v.addWidget(self.force)
        v.addWidget(self.info)
        v.addWidget(buttons)
        self.adb, self.serial = adb, serial
        self._proc = None
        self._load()

    def _load(self) -> None:
        args = ["-s", self.serial, "shell", "pm", "list", "packages"]
        if self.third_party.isChecked():
            args.append("-3")
        self._proc = p = QProcess(self)

        def done():
            out = bytes(p.readAllStandardOutput()).decode(errors="replace")
            pkgs = sorted(l.split(":", 1)[1].strip() for l in out.splitlines() if l.startswith("package:"))
            c = QCompleter(pkgs, self.edit)
            c.setFilterMode(Qt.MatchFlag.MatchContains)
            c.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            self.edit.setCompleter(c)
            self.info.setText(f"{len(pkgs)} ta ilova topildi — yozishni boshlang")

        p.finished.connect(lambda *_: done())
        p.start(self.adb.adb, args)

    def _accept(self) -> None:
        if self.edit.text().strip():
            self.accept()

    def package(self) -> str:
        return self.edit.text().strip()


class MacroPlayDialog(QDialog):
    def __init__(self, directory: str, last_path: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Makroni ijro etish")
        self.setMinimumWidth(460)
        self.directory = directory
        self.macro: Macro | None = None
        self.path_edit = QLineEdit(last_path, readOnly=True)
        browse = QPushButton("Tanlash...")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse)
        self.speed = QDoubleSpinBox(minimum=0.25, maximum=8.0, singleStep=0.25, value=1.0, suffix=" ×")
        self.repeat = QSpinBox(minimum=1, maximum=1000, value=1, suffix=" marta")
        self.info = QLabel("", objectName="Muted")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Ijro etish")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form = QFormLayout(self)
        form.addRow("Fayl:", row)
        form.addRow("Tezlik:", self.speed)
        form.addRow("Takrorlash:", self.repeat)
        form.addRow(self.info)
        form.addRow(buttons)
        if last_path:
            self._load(last_path)

    def _browse(self) -> None:
        os.makedirs(self.directory, exist_ok=True)
        path, _ = QFileDialog.getOpenFileName(self, "Makro fayli", self.directory, "Makro (*.json)")
        if path:
            self._load(path)

    def _load(self, path: str) -> None:
        try:
            self.macro = Macro.load(path)
        except (OSError, ValueError) as e:
            self.macro = None
            self.info.setText(f"Xato: {e}")
            return
        self.path_edit.setText(path)
        self.info.setText(f"{len(self.macro.events)} ta hodisa, {self.macro.duration:.1f} s"
                          f"{' — ' + self.macro.device if self.macro.device else ''}")

    def _accept(self) -> None:
        if self.macro and self.macro.events:
            self.accept()


class PinDialog(QDialog):
    """Telefon PIN kodini so'rash. PIN ekranda ko'rinmaydi (yulduzchalar)."""

    def __init__(self, can_save: bool, auto_unlock: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Qulfni ochish")
        self.setMinimumWidth(380)
        self.edit = QLineEdit(placeholderText="PIN kod")
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setMaxLength(32)
        self.save_cb = QCheckBox("Eslab qolish (GNOME Keyring'da shifrlangan)", checked=can_save)
        self.save_cb.setEnabled(can_save)
        if not can_save:
            self.save_cb.setToolTip("Keyring topilmadi — PIN har safar so'raladi")
        self.auto_cb = QCheckBox("Ulanganda telefon qulflangan bo'lsa, avtomatik ochish", checked=auto_unlock)
        self.auto_cb.setEnabled(can_save)
        self.info = QLabel("Faqat bitta urinish qilinadi — PIN noto'g'ri bo'lsa ham telefon bloklanmaydi.",
                           objectName="Muted", wordWrap=True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Ochish")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Telefon ekran qulfi PIN kodi (yoki paroli):"))
        v.addWidget(self.edit)
        v.addWidget(self.save_cb)
        v.addWidget(self.auto_cb)
        v.addWidget(self.info)
        v.addWidget(buttons)

    def _accept(self) -> None:
        if valid_pin(self.edit.text()):
            self.accept()
        else:
            self.info.setText("PIN kamida 4 belgi bo'lishi kerak (bo'sh joysiz, lotin/raqam).")
            self.info.setObjectName("Error")
            self.info.style().unpolish(self.info)
            self.info.style().polish(self.info)

    def pin(self) -> str:
        return self.edit.text()
