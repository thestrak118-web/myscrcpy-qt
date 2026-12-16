"""Jonli logcat oynasi: ilova bo'yicha filtr, daraja, qidiruv, crash/ANR ajratib ko'rsatish, saqlash."""

from __future__ import annotations

import collections
import datetime
import os
import re
import subprocess

from PyQt6.QtCore import QProcess, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QFileDialog, QHBoxLayout, QLabel,
                             QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from core.adb_manager import AdbManager

# threadtime formati: "11-18 10:07:01.123  1234  1250 E Tag: xabar"
LINE_RE = re.compile(r"^\d\d-\d\d \d\d:\d\d:\d\d\.\d+\s+(\d+)\s+\d+\s+([VDIWEFA])\s")
LEVELS = "VDIWEF"
CRASH_RE = re.compile(r"FATAL EXCEPTION|Fatal signal \d+|\bANR in\b|am_crash|am_anr|Process: \S+, PID")
COLORS = {"V": "#6b7280", "D": "#9aa3ad", "I": "#d1d5db", "W": "#fbbf24", "E": "#f87171",
          "F": "#ff4d4d", "A": "#ff4d4d"}
MAX_LINES = 20000


def documents_dir() -> str:
    home = os.path.expanduser("~")
    try:
        docs = subprocess.run(["xdg-user-dir", "DOCUMENTS"], capture_output=True, text=True,
                              timeout=3).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        docs = ""
    if not docs or os.path.abspath(docs) == home:
        docs = os.path.join(home, "Documents")
    return os.path.join(docs, "myscrcpy")


class LogHighlighter(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        self.formats = {}
        for level, color in COLORS.items():
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            self.formats[level] = f
        self.crash = QTextCharFormat()
        self.crash.setForeground(QColor("#ffffff"))
        self.crash.setBackground(QColor("#7f1d1d"))
        self.crash.setFontWeight(QFont.Weight.Bold)

    def highlightBlock(self, text: str) -> None:
        if CRASH_RE.search(text):
            self.setFormat(0, len(text), self.crash)
            return
        m = LINE_RE.match(text)
        if m:
            self.setFormat(0, len(text), self.formats[m.group(2)])


class LogcatWindow(QWidget):
    crash_detected = pyqtSignal(str)

    def __init__(self, adb: AdbManager, serial: str, title: str):
        super().__init__()
        self.adb, self.serial = adb, serial
        self.setWindowTitle(f"Logcat — {title}")
        self.resize(1000, 700)
        self.lines: collections.deque[tuple[str, int, str]] = collections.deque(maxlen=MAX_LINES)
        self.pending: list[str] = []
        self.partial = ""
        self.pids: set[int] = set()
        self.crashes = self.anrs = 0
        self.paused = False

        # ---- boshqaruv qatori
        top = QHBoxLayout()
        self.pkg_edit = QLineEdit(placeholderText="Ilova paketi (masalan uz.consort.growz) — bo'sh = hammasi")
        self.pkg_edit.setClearButtonEnabled(True)
        self.pkg_edit.editingFinished.connect(self._package_changed)
        self.level_combo = QComboBox()
        for lv, name in zip(LEVELS, ["Verbose", "Debug", "Info", "Warning", "Error", "Fatal"]):
            self.level_combo.addItem(f"{lv} — {name}", lv)
        self.level_combo.setCurrentIndex(1)
        self.level_combo.currentIndexChanged.connect(self.rerender)
        self.search_edit = QLineEdit(placeholderText="Qidiruv...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(lambda _t: self._search_timer.start())
        self._search_timer = QTimer(self, singleShot=True, interval=250, timeout=self.rerender)
        self.pause_btn = QPushButton("Pauza", checkable=True)
        self.pause_btn.toggled.connect(self._toggle_pause)
        clear_btn = QPushButton("Tozalash")
        clear_btn.clicked.connect(self.clear)
        save_btn = QPushButton("Saqlash")
        save_btn.clicked.connect(self.save)
        self.follow = QCheckBox("Oxiriga ergashish", checked=True)
        top.addWidget(self.pkg_edit, 3)
        top.addWidget(self.level_combo)
        top.addWidget(self.search_edit, 2)
        for w in (self.follow, self.pause_btn, clear_btn, save_btn):
            top.addWidget(w)

        self.view = QPlainTextEdit(readOnly=True)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setMaximumBlockCount(5000)
        font = QFont("Monospace")
        font.setStyleHint(QFont.StyleHint.TypeWriter)
        font.setPointSize(9)
        self.view.setFont(font)
        self.view.setStyleSheet("QPlainTextEdit { background: #0b0d10; border: none; }")
        self.highlighter = LogHighlighter(self.view.document())

        self.status = QLabel("", objectName="Muted")
        self.crash_label = QLabel("Crash: 0 · ANR: 0", objectName="Muted")
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.crash_label)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 8)
        root.addLayout(top)
        root.addWidget(self.view, 1)
        root.addLayout(bottom)

        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(lambda *_: self.status.setText("logcat to'xtadi"))
        self.flush_timer = QTimer(self, interval=100, timeout=self._flush)
        self.pid_timer = QTimer(self, interval=2000, timeout=self._poll_pids)
        self._load_packages()

    # ------------------------------------------------------------ jarayon
    def start(self) -> None:
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            return
        self.proc.start(self.adb.adb, ["-s", self.serial, "logcat", "-v", "threadtime", "-T", "300"])
        self.flush_timer.start()
        self.status.setText(f"logcat: {self.serial}")

    def stop(self) -> None:
        self.flush_timer.stop()
        self.pid_timer.stop()
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()
            self.proc.waitForFinished(1000)

    def closeEvent(self, e) -> None:
        self.stop()
        super().closeEvent(e)

    def _load_packages(self) -> None:
        def done():
            out = bytes(p.readAllStandardOutput()).decode(errors="replace")
            pkgs = sorted(l.split(":", 1)[1].strip() for l in out.splitlines() if l.startswith("package:"))
            self.pkg_edit.setCompleter(QCompleter(pkgs, self.pkg_edit,
                                                  filterMode=Qt.MatchFlag.MatchContains,
                                                  caseSensitivity=Qt.CaseSensitivity.CaseInsensitive))
        p = QProcess(self)
        p.finished.connect(lambda *_: done())
        p.start(self.adb.adb, ["-s", self.serial, "shell", "pm", "list", "packages"])

    # ------------------------------------------------------------ o'qish va filtr
    def _read(self) -> None:
        chunk = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        text = self.partial + chunk
        lines = text.split("\n")
        self.partial = lines.pop()
        pkg = self.pkg_edit.text().strip()
        for line in lines:
            line = line.rstrip("\r")
            if not line:
                continue
            m = LINE_RE.match(line)
            pid, level = (int(m.group(1)), m.group(2)) if m else (-1, "I")
            self.lines.append((line, pid, level))
            if CRASH_RE.search(line):
                self._count_crash(line, pkg)
            if not self.paused and self._accept(line, pid, level, pkg):
                self.pending.append(line)

    def _count_crash(self, line: str, pkg: str) -> None:
        if pkg and pkg not in line and "FATAL EXCEPTION" not in line:
            return
        if "ANR in" in line or "am_anr" in line:
            self.anrs += 1
        elif "FATAL EXCEPTION" in line or "Fatal signal" in line:
            self.crashes += 1
        else:
            return
        self.crash_label.setText(f"Crash: {self.crashes} · ANR: {self.anrs}")
        self.crash_label.setStyleSheet("color: #f87171; font-weight: 600;")
        self.crash_detected.emit(line.split(": ", 1)[-1][:120])

    def _accept(self, line: str, pid: int, level: str, pkg: str) -> bool:
        min_level = self.level_combo.currentData()
        lv = "F" if level == "A" else level
        if LEVELS.index(lv) < LEVELS.index(min_level) and not CRASH_RE.search(line):
            return False
        if pkg:
            if pid not in self.pids and not (pkg in line and CRASH_RE.search(line)):
                return False
        q = self.search_edit.text().strip().lower()
        return not q or q in line.lower()

    def _flush(self) -> None:
        if not self.pending:
            return
        at_bottom = self.follow.isChecked()
        self.view.appendPlainText("\n".join(self.pending))
        self.pending.clear()
        if at_bottom:
            self.view.moveCursor(QTextCursor.MoveOperation.End)
            self.view.ensureCursorVisible()

    def rerender(self) -> None:
        pkg = self.pkg_edit.text().strip()
        shown = [l for l, pid, lv in self.lines if self._accept(l, pid, lv, pkg)]
        self.view.setPlainText("\n".join(shown[-5000:]))
        self.view.moveCursor(QTextCursor.MoveOperation.End)
        self.pending.clear()

    def _package_changed(self) -> None:
        pkg = self.pkg_edit.text().strip()
        if pkg:
            self._poll_pids()
            self.pid_timer.start()
        else:
            self.pid_timer.stop()
            self.pids.clear()
            self.rerender()

    def _poll_pids(self) -> None:
        pkg = self.pkg_edit.text().strip()
        if not pkg:
            return
        p = QProcess(self)

        def done():
            out = bytes(p.readAllStandardOutput()).decode(errors="replace")
            new = {int(x) for x in out.split() if x.isdigit()}
            changed = new - self.pids
            self.pids |= new            # eski PID'lar ham qoladi (crash bo'lgan jarayon loglari ko'rinsin)
            self.status.setText(f"{pkg}: PID {', '.join(map(str, sorted(new))) or 'ishlamayapti'}")
            if changed:
                self.rerender()

        p.finished.connect(lambda *_: done())
        p.start(self.adb.adb, ["-s", self.serial, "shell", "pidof", pkg])

    # ------------------------------------------------------------ tugmalar
    def _toggle_pause(self, on: bool) -> None:
        self.paused = on
        self.pause_btn.setText("Davom etish" if on else "Pauza")
        if not on:
            self.rerender()

    def clear(self) -> None:
        self.lines.clear()
        self.pending.clear()
        self.view.clear()
        self.crashes = self.anrs = 0
        self.crash_label.setText("Crash: 0 · ANR: 0")
        self.crash_label.setStyleSheet("")

    def save(self) -> None:
        os.makedirs(documents_dir(), exist_ok=True)
        default = os.path.join(documents_dir(), f"logcat_{datetime.datetime.now():%Y%m%d_%H%M%S}.txt")
        path, _ = QFileDialog.getSaveFileName(self, "Logcat'ni saqlash", default, "Matn (*.txt)")
        if not path:
            return
        pkg = self.pkg_edit.text().strip()
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(l for l, pid, lv in self.lines if self._accept(l, pid, lv, pkg)) + "\n")
        self.status.setText(f"Saqlandi: {path}")
