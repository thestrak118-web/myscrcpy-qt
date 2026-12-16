"""Jonli logcat oynasi: ilova bo'yicha filtr, daraja, qidiruv, crash/ANR ajratib ko'rsatish, saqlash."""

from __future__ import annotations

import collections
import datetime
import os
import re
import subprocess
from typing import Optional

from PyQt6.QtCore import QProcess, QRect, QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QSyntaxHighlighter, QTextCharFormat
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QFileDialog, QHBoxLayout, QLabel,
                             QLineEdit, QMenu, QPlainTextEdit, QPushButton, QToolButton, QVBoxLayout, QWidget)

from core.adb_manager import AdbManager

# threadtime formati: "11-18 10:07:01.123  1234  1250 E Tag: xabar"
LINE_RE = re.compile(r"^\d\d-\d\d \d\d:\d\d:\d\d\.\d+\s+(\d+)\s+\d+\s+([VDIWEFA])\s")
# to'liq qatorni ixcham ko'rinishga aylantirish: sana, PID va TID tashlanadi
FULL_RE = re.compile(r"^\d\d-\d\d (\d\d:\d\d:\d\d\.\d+)\s+\d+\s+\d+\s+([VDIWEFA])\s+(.*)$")
# rang berish uchun qism-qism: [sana] vaqt [PID TID] daraja teg: xabar (ikkala ko'rinish uchun ham)
PARTS_RE = re.compile(r"^((?:\d\d-\d\d )?\d\d:\d\d:\d\d\.\d+(?:\s+\d+\s+\d+)?)\s+([VDIWEFA])\s+(.*?)\s*:\s")
LEVELS = "VDIWEF"
CRASH_RE = re.compile(r"FATAL EXCEPTION|Fatal signal \d+|\bANR in\b|am_crash|am_anr|Process: \S+, PID")
COLORS = {"V": "#6b7280", "D": "#9aa3ad", "I": "#d1d5db", "W": "#fbbf24", "E": "#f87171",
          "F": "#ff4d4d", "A": "#ff4d4d"}
# daraja harfi «nishon» ko'rinishida: (orqa fon, harf rangi)
BADGES = {"V": ("#1f2329", "#8b949e"), "D": ("#1f2933", "#9fb3c8"), "I": ("#14301f", "#6ee7a0"),
          "W": ("#3d2c06", "#fcd34d"), "E": ("#4a1515", "#fca5a5"), "F": ("#7f1d1d", "#ffffff"),
          "A": ("#7f1d1d", "#ffffff")}
TIME_COLOR = "#5b636d"
TAG_COLOR = "#7dd3fc"
MAX_LINES = 20000
MAX_SHOWN = 5000
# «dumpsys activity activities» dagi ekrandagi oyna: "topResumedActivity=ActivityRecord{d7ac u0 uz.app/.Main t7}"
FOREGROUND_RE = re.compile(r"(?:topResumedActivity|mResumedActivity|ResumedActivity|mFocusedApp|mCurrentFocus)"
                           r"[:=]\s*\w+\{\S+ \S+ ([A-Za-z0-9_.]+)/")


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


def compact(line: str) -> str:
    """'12-16 11:56:07.313 22252 22812 I Tag: xabar' -> '11:56:07.313 I Tag: xabar' (boshqa qatorlar o'zgarmaydi)."""
    m = FULL_RE.match(line)
    return f"{m.group(1)} {m.group(2)} {m.group(3)}" if m else line


def foreground_package(dumpsys: str) -> Optional[str]:
    """`dumpsys activity activities` (yoki `dumpsys window`) chiqishidan ekrandagi ilova paketini topadi."""
    m = FOREGROUND_RE.search(dumpsys)
    return m.group(1) if m else None


def fit_to_screen(want: QRect, anchor: QRect, screen: QRect, gap: int = 12) -> QRect:
    """Logcat oynasini ekranga sig'diradi: asosiy oynaning o'ng tomoniga, sig'masa chap tomoniga,
    u ham bo'lmasa ekranning o'ng chetiga. O'lcham ham ekrandan katta bo'lmaydi."""
    w = min(want.width(), screen.width() - 2 * gap)
    h = min(want.height(), screen.height() - 2 * gap)
    if anchor.right() + gap + w <= screen.right():
        x = anchor.right() + gap
    elif anchor.left() - gap - w >= screen.left():
        x = anchor.left() - gap - w
    else:
        x = screen.right() - w - gap + 1
    y = min(max(anchor.top(), screen.top() + gap), screen.bottom() - h - gap + 1)
    return QRect(max(x, screen.left()), max(y, screen.top()), w, h)


class LogHighlighter(QSyntaxHighlighter):
    """Vaqt — xira, daraja — rangli nishon, teg — ko'k, xabar — daraja rangida; crash/ANR — qizil fon."""

    def __init__(self, doc):
        super().__init__(doc)
        self.formats = {}
        self.badges = {}
        for level, color in COLORS.items():
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            self.formats[level] = f
            bg, fg = BADGES[level]
            b = QTextCharFormat()
            b.setBackground(QColor(bg))
            b.setForeground(QColor(fg))
            b.setFontWeight(QFont.Weight.Bold)
            self.badges[level] = b
        self.time = QTextCharFormat()
        self.time.setForeground(QColor(TIME_COLOR))
        self.tag = QTextCharFormat()
        self.tag.setForeground(QColor(TAG_COLOR))
        self.crash = QTextCharFormat()
        self.crash.setForeground(QColor("#ffffff"))
        self.crash.setBackground(QColor("#7f1d1d"))
        self.crash.setFontWeight(QFont.Weight.Bold)

    def highlightBlock(self, text: str) -> None:
        if CRASH_RE.search(text):
            self.setFormat(0, len(text), self.crash)
            return
        m = PARTS_RE.match(text)
        if not m:
            return
        level = m.group(2)
        self.setFormat(0, len(text), self.formats[level])
        self.setFormat(0, m.end(1), self.time)
        self.setFormat(m.start(2) - 1, 3, self.badges[level])         # " E " — atrofida bo'sh joy bilan
        if level in "VDI":                                            # W/E/F tegi ham daraja rangida qoladi
            self.setFormat(m.start(3), m.end(3) - m.start(3), self.tag)


class LogcatWindow(QWidget):
    crash_detected = pyqtSignal(str)

    def __init__(self, adb: AdbManager, serial: str, title: str):
        super().__init__()
        self.adb, self.serial = adb, serial
        self.settings = QSettings("myscrcpy", "myscrcpy-qt")
        self.setWindowTitle(f"Logcat — {title}")
        self.resize(1000, 700)
        self.lines: collections.deque[tuple[str, int, str]] = collections.deque(maxlen=MAX_LINES)
        self.pending: list[str] = []
        self.partial = ""
        self.pids: set[int] = set()
        self.crashes = self.anrs = 0
        self.paused = False
        self.shown = 0
        self._auto_scrolling = False

        # ---- boshqaruv qatori
        top = QHBoxLayout()
        top.setSpacing(6)
        self.pkg_edit = QLineEdit(placeholderText="Ilova paketi (masalan uz.consort.growz) — bo'sh = hammasi")
        self.pkg_edit.setClearButtonEnabled(True)
        self.pkg_edit.setMinimumWidth(180)
        self.pkg_edit.editingFinished.connect(self._package_changed)
        self.fg_btn = QPushButton("Ekrandagi ilova",
                                  toolTip="Telefon ekranida hozir ochiq turgan ilovani filtrga qo'yadi —\n"
                                          "faqat shu ilovaning loglari ko'rinadi (tizim shovqinisiz)")
        self.fg_btn.clicked.connect(self.use_foreground_app)
        self.level_combo = QComboBox(toolTip="Eng past daraja: tanlangandan pastdagilari ko'rsatilmaydi")
        for lv, name in zip(LEVELS, ["Verbose", "Debug", "Info", "Warning", "Error", "Fatal"]):
            self.level_combo.addItem(f"{lv} — {name}", lv)
        self.level_combo.setCurrentIndex(1)
        self.level_combo.currentIndexChanged.connect(self.rerender)
        self.search_edit = QLineEdit(placeholderText="Qidiruv...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(110)
        self.search_edit.textChanged.connect(lambda _t: self._search_timer.start())
        self._search_timer = QTimer(self, singleShot=True, interval=250, timeout=self.rerender)
        self.follow = QCheckBox("Oxiriga ergashish", checked=True,
                                toolTip="Yangi qatorlar kelganda pastga tushib boradi.\n"
                                        "Yuqoriga aylantirsangiz o'zi to'xtaydi, pastga tushsangiz qayta yoqiladi")
        self.follow.toggled.connect(self._on_follow_toggled)
        self.pause_btn = QPushButton("Pauza", checkable=True)
        self.pause_btn.toggled.connect(self._toggle_pause)
        clear_btn = QPushButton("Tozalash")
        clear_btn.clicked.connect(self.clear)
        save_btn = QPushButton("Saqlash", toolTip="Filtrdan o'tgan qatorlarni to'liq formatda (sana, PID) saqlaydi")
        save_btn.clicked.connect(self.save)
        self.view_btn = QToolButton(text="Ko'rinish ▾", objectName="Chip")
        self.view_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        view_menu = QMenu(self.view_btn)
        self.act_wrap = view_menu.addAction("Uzun qatorlarni o'rash")
        self.act_wrap.setCheckable(True)
        self.act_wrap.setChecked(self._setting("logcat_wrap", True))
        self.act_wrap.toggled.connect(self._apply_view_options)
        self.act_full = view_menu.addAction("To'liq format (sana, PID, TID)")
        self.act_full.setCheckable(True)
        self.act_full.setChecked(self._setting("logcat_full", False))
        self.act_full.toggled.connect(self._apply_view_options)
        self.view_btn.setMenu(view_menu)
        top.addWidget(self.pkg_edit, 3)
        top.addWidget(self.fg_btn)
        top.addWidget(self.level_combo)
        top.addWidget(self.search_edit, 2)
        for w in (self.follow, self.pause_btn, clear_btn, save_btn, self.view_btn):
            top.addWidget(w)

        self.view = QPlainTextEdit(readOnly=True)
        self.view.setMaximumBlockCount(MAX_SHOWN)
        font = QFont("Monospace")
        font.setStyleHint(QFont.StyleHint.TypeWriter)
        font.setPointSize(9)
        self.view.setFont(font)
        self.view.setStyleSheet("QPlainTextEdit { background: #0b0d10; border: none; }")
        self.view.verticalScrollBar().actionTriggered.connect(lambda _a: QTimer.singleShot(0, self._sync_follow))
        self.highlighter = LogHighlighter(self.view.document())

        self.status = QLabel("", objectName="Muted")
        self.count_label = QLabel("", objectName="Muted")
        self.crash_label = QLabel("Crash: 0 · ANR: 0", objectName="Muted")
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.count_label)
        bottom.addSpacing(12)
        bottom.addWidget(self.crash_label)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 8)
        root.addLayout(top)
        root.addWidget(self.view, 1)
        root.addLayout(bottom)
        self._apply_view_options(save=False)

        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(lambda *_: self.status.setText("logcat to'xtadi"))
        self.flush_timer = QTimer(self, interval=100, timeout=self._flush)
        self.pid_timer = QTimer(self, interval=2000, timeout=self._poll_pids)
        self._load_packages()

    # ------------------------------------------------------------ joylashuv
    def place_near(self, anchor: QRect) -> None:
        """Asosiy oyna yoniga, ekrandan chiqib ketmaydigan qilib qo'yadi."""
        screen = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        self.setGeometry(fit_to_screen(QRect(0, 0, 1000, 700), anchor, screen.availableGeometry()))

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
        for proc in self.findChildren(QProcess):        # logcat va yordamchi adb buyruqlari
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.kill()
                proc.waitForFinished(1000)

    def closeEvent(self, e) -> None:
        self.stop()
        super().closeEvent(e)

    def _adb_shell(self, args: list[str], on_output) -> None:
        """`adb shell ...` ni fonda bajaradi; tugagach on_output(matn). Oyna yopilib ketgan bo'lsa — jim."""
        p = QProcess(self)

        def finished(*_):
            try:
                out = bytes(p.readAllStandardOutput()).decode(errors="replace")
            except RuntimeError:        # oyna (va jarayon obyekti) allaqachon o'chirilgan
                return
            p.deleteLater()
            on_output(out)

        p.finished.connect(finished)
        p.start(self.adb.adb, ["-s", self.serial, "shell", *args])

    def _load_packages(self) -> None:
        def done(out: str) -> None:
            pkgs = sorted(ln.split(":", 1)[1].strip() for ln in out.splitlines() if ln.startswith("package:"))
            self.pkg_edit.setCompleter(QCompleter(pkgs, self.pkg_edit,
                                                  filterMode=Qt.MatchFlag.MatchContains,
                                                  caseSensitivity=Qt.CaseSensitivity.CaseInsensitive))
        self._adb_shell(["pm", "list", "packages"], done)

    # ------------------------------------------------------------ ekrandagi ilova
    def use_foreground_app(self) -> None:
        self.fg_btn.setEnabled(False)
        self.status.setText("Ekrandagi ilova aniqlanmoqda...")

        def done(out: str) -> None:
            self.fg_btn.setEnabled(True)
            pkg = foreground_package(out)
            if not pkg:
                self.status.setText("Ekrandagi ilovani aniqlab bo'lmadi — paket nomini qo'lda yozing")
                return
            if "launcher" in pkg:            # bosh ekranning loglari kerak emas — filtr o'zgarmaydi
                self.status.setText(f"Telefonda bosh ekran ochiq ({pkg}) — avval kerakli ilovani oching, "
                                    "keyin qayta bosing")
                return
            self.pkg_edit.setText(pkg)
            self._package_changed()

        self._adb_shell(["dumpsys", "activity", "activities"], done)

    # ------------------------------------------------------------ o'qish va filtr
    def _read(self) -> None:
        chunk = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self.feed(chunk)

    def feed(self, chunk: str) -> None:
        """adb logcat chiqishining navbatdagi bo'lagini qabul qiladi (qatorlar bo'laklar orasida bo'linishi mumkin)."""
        text = self.partial + chunk
        lines = text.split("\n")
        self.partial = lines.pop()
        pkg = self.pkg_edit.text().strip()
        for line in lines:
            line = line.rstrip("\r")
            if not line or line.startswith("--------- beginning of"):
                continue
            m = LINE_RE.match(line)
            pid, level = (int(m.group(1)), m.group(2)) if m else (-1, "I")
            self.lines.append((line, pid, level))
            if CRASH_RE.search(line):
                self._count_crash(line, pkg)
            if not self.paused and self._accept(line, pid, level, pkg):
                self.pending.append(self._display(line))

    def _display(self, line: str) -> str:
        return line if self.act_full.isChecked() else compact(line)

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
        hbar = self.view.horizontalScrollBar()
        h = hbar.value()                    # gorizontal holat o'zgarmaydi (qator boshi kesilib qolmasin)
        self.shown = min(self.shown + len(self.pending), MAX_SHOWN)
        self.view.appendPlainText("\n".join(self.pending))
        self.pending.clear()
        hbar.setValue(h)
        if self.follow.isChecked():
            self._scroll_to_bottom()
        self._update_count()

    def _scroll_to_bottom(self) -> None:
        """Faqat vertikal: kursorni oxirgi qator oxiriga qo'yish (ensureCursorVisible) oynani o'ngga surib,
        qatorlarning boshini (vaqt, daraja, teg) yashirardi."""
        bar = self.view.verticalScrollBar()
        self._auto_scrolling = True
        bar.setValue(bar.maximum())
        self._auto_scrolling = False

    def _sync_follow(self) -> None:
        """Foydalanuvchi yuqoriga aylantirsa — ergashish to'xtaydi; eng pastga tushsa — qayta yoqiladi."""
        if self._auto_scrolling:
            return
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 2
        if at_bottom != self.follow.isChecked():
            self.follow.blockSignals(True)
            self.follow.setChecked(at_bottom)
            self.follow.blockSignals(False)

    def _on_follow_toggled(self, on: bool) -> None:
        if on:
            self._scroll_to_bottom()

    def _update_count(self) -> None:
        total = len(self.lines)
        self.count_label.setText(f"{self.shown} / {total} qator" if total else "")

    def rerender(self) -> None:
        pkg = self.pkg_edit.text().strip()
        shown = [self._display(ln) for ln, pid, lv in self.lines if self._accept(ln, pid, lv, pkg)]
        shown = shown[-MAX_SHOWN:]
        self.view.setPlainText("\n".join(shown))
        self.view.horizontalScrollBar().setValue(0)
        self.shown = len(shown)
        self.pending.clear()
        self.follow.setChecked(True)
        self._scroll_to_bottom()
        self._update_count()

    def _setting(self, key: str, default: bool) -> bool:
        value = self.settings.value(key)
        if value is None:
            return default
        return value is True or str(value).lower() in ("1", "true", "yes")

    def _apply_view_options(self, *_args, save: bool = True) -> None:
        wrap = self.act_wrap.isChecked()
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth if wrap
                                  else QPlainTextEdit.LineWrapMode.NoWrap)
        if save:
            self.settings.setValue("logcat_wrap", wrap)
            self.settings.setValue("logcat_full", self.act_full.isChecked())
            self.rerender()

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

        def done(out: str) -> None:
            new = {int(x) for x in out.split() if x.isdigit()}
            changed = new - self.pids
            self.pids |= new            # eski PID'lar ham qoladi (crash bo'lgan jarayon loglari ko'rinsin)
            self.status.setText(f"{pkg}: PID {', '.join(map(str, sorted(new))) or 'ishlamayapti'}")
            if changed:
                self.rerender()

        self._adb_shell(["pidof", pkg], done)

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
        self.shown = 0
        self.crashes = self.anrs = 0
        self.crash_label.setText("Crash: 0 · ANR: 0")
        self.crash_label.setStyleSheet("")
        self._update_count()

    def save(self) -> None:
        os.makedirs(documents_dir(), exist_ok=True)
        default = os.path.join(documents_dir(), f"logcat_{datetime.datetime.now():%Y%m%d_%H%M%S}.txt")
        path, _ = QFileDialog.getSaveFileName(self, "Logcat'ni saqlash", default, "Matn (*.txt)")
        if not path:
            return
        pkg = self.pkg_edit.text().strip()
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(ln for ln, pid, lv in self.lines if self._accept(ln, pid, lv, pkg)) + "\n")
        self.status.setText(f"Saqlandi: {path}")
