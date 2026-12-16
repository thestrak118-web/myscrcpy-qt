"""«TV qidirish» oynasi: tarmoqdagi televizorlar, ularning holati va keyingi qadam."""

from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QStackedWidget,
                             QToolButton, QVBoxLayout, QWidget)

from core.adb_manager import Device
from core.tv_finder import TvCandidate, TvSearchResult, find_tvs

from .icons import STATUS_BADGES, make_icon, status_pixmap
from .widgets import Spinner

PLATFORM_LABEL = {"android": "Android TV", "samsung": "Samsung (Tizen)", "lg": "webOS TV (LG va boshqalar)",
                  "other": "Smart TV / pristavka"}

# Android TV'da ADB'ni yoqish — «Yordam» bo'limida raqamlangan qadamlar
ADB_STEPS = (
    "TV: <b>Sozlamalar → Qurilma sozlamalari → Haqida</b>",
    "«<b>Build</b>» qatorini pult bilan <b>7 marta</b> bosing — «Siz endi dasturchisiz» chiqadi",
    "Orqaga → «<b>Dasturchilar uchun</b>» → <b>USB debugging</b> (yoki «Tarmoq orqali nosozliklarni tuzatish») ni yoqing",
    "«Qayta qidirish» → «Ulash» → TV ekranida chiqqan ruxsat oynasini pult bilan tasdiqlang",
)
FIRE_TV = "Fire TV: Sozlamalar → My Fire TV → Developer options → ADB debugging."
# Hech narsa topilmaganda — sabablar
NOT_FOUND_REASONS = (
    "TV yoqilganmi? Kutish rejimida u Wi-Fi'dan uziladi",
    "TV va kompyuter <b>bitta</b> Wi-Fi'dami? Mehmon tarmog'i yoki boshqa router bo'lmasin",
    "Routerda «AP / Client isolation» o'chiqmi?",
)
# Qidiruv bosqichlari: find_tvs() progress xabarining boshi -> bosqich nomi
STEPS = (("ADB porti", "ADB porti (5555)"),
         ("Televizor xizmatlari", "Televizor xizmatlari: mDNS, SSDP / DIAL, 6466 / 8009 portlar"),
         ("Qurilma nomlari", "Qurilma nomlari"))
STATE_COLORS = {key: color for key, (color, _glyph) in STATUS_BADGES.items()}
STATE_COLORS["❔"] = "#8b949e"
STATE_COLORS["✖"] = "#f0a5a5"             # «mos emas» — xato emas, shuning uchun yumshoqroq qizil


def row_state(c: TvCandidate, devices: dict[str, Device], tv_kind: dict[str, bool],
              active: frozenset[str] | set[str] = frozenset()) -> tuple[str, str, str, Optional[str]]:
    """(belgi, turi, holat matni, tugma matni yoki None) — Qt'siz, test qilinadi."""
    dev = devices.get(c.adb_addr) if c.adb_addr else None
    if dev is None:
        dev = next((d for s, d in devices.items() if s.startswith(c.ip + ":")), None)
    known_tv = tv_kind.get(dev.serial) if dev else None
    if c.is_tv or known_tv:
        kind = PLATFORM_LABEL[c.platform]
    elif known_tv is False:
        kind = "Telefon / planshet (ADB)"
    else:
        kind = "Android qurilma (ADB)"
    if dev is not None and dev.serial in active:
        return "▶", kind, "Hozir ko'rsatilmoqda", "Oynaga o'tish"
    if dev is not None and dev.ready:
        return "✅", kind, "ADB ulangan — tayyor", "Ko'rsatish"
    if dev is not None and dev.state == "unauthorized":
        return "⏳", kind, "Ekrandagi «Nosozliklarni tuzatishga ruxsat berish» oynasini pult bilan tasdiqlang", \
            "Qayta urinish"
    if c.adb_addr and "adb-tls-connect" in c.signals:
        return "✅", kind, "«Simsiz nosozliklarni tuzatish» yoqilgan — birinchi marta juftlash so'raladi", "Ulash"
    if c.adb_addr:
        return "✅", kind, "ADB yoqilgan — ulanish mumkin", "Ulash"
    if c.platform == "android":
        return "⚠", kind, "ADB o'chiq — pastdagi «Android TV'da ADB'ni yoqish» bo'yicha yoqing, " \
                          "keyin «Qayta qidirish»", None
    if c.platform in ("samsung", "lg"):
        return "✅", kind, "Pult orqali boshqarish mumkin: tugmalar, ovoz, ilovalar, matn. Ekranini uzatib " \
                          "bo'lmaydi (Android emas)", "Pult"
    return "❔", kind, "ADB topilmadi — Android pristavka bo'lsa, ADB'ni yoqing", None


def step_index(message: str) -> int:
    """find_tvs() progress xabari qaysi bosqichga tegishli (topilmasa -1)."""
    return next((i for i, (prefix, _t) in enumerate(STEPS) if message.startswith(prefix)), -1)


class TvSearchDialog(QDialog):
    connect_requested = pyqtSignal(str)       # ulanish kerak bo'lgan ADB manzil (ip:port)
    remote_requested = pyqtSignal(object)     # webOS / Samsung TV — pult oynasi (TvCandidate)
    deep_requested = pyqtSignal()             # «Barcha portlar» — asosiy oynada chuqur qidiruv
    _progress = pyqtSignal(str)               # fon oqimidan holat matni

    PAGE_SEARCH, PAGE_LIST, PAGE_EMPTY = range(3)

    def __init__(self, run_task: Callable, devices: Callable[[], dict[str, Device]],
                 tv_kind: dict[str, bool], parent=None, active: Callable[[], set[str]] = set):
        super().__init__(parent)
        self.setWindowTitle("TV qidirish — myscrcpy")
        self.setMinimumSize(560, 460)
        self.resize(660, 640)
        self._run_task = run_task
        self._devices = devices
        self._tv_kind = tv_kind
        self._active = active                       # hozir ko'rsatilayotgan qurilmalar (seriyalar)
        self.searching = False
        self.result: Optional[TvSearchResult] = None
        self._step = -1

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        icon = QLabel()
        icon.setPixmap(make_icon("tv", "#7dd3fc", width=3.0).pixmap(QSize(26, 26)))
        head.addWidget(icon)
        head.addWidget(QLabel("Tarmoqdagi televizorlar", objectName="Title"))
        head.addStretch(1)
        v.addLayout(head)
        self.status = QLabel("", objectName="Muted", wordWrap=True)
        v.addWidget(self.status)
        self.problem = QLabel("", objectName="Problem", wordWrap=True)
        self.problem.hide()
        v.addWidget(self.problem)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_search_page())
        self.pages.addWidget(self._build_list_page())
        self.pages.addWidget(self._build_empty_page())
        v.addWidget(self.pages, 1)

        # «Android TV'da ADB'ni yoqish» — kerak bo'lganda ochiladigan yordam
        self.help_btn = QToolButton(objectName="Disclosure", checkable=True)
        self.help_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.help_btn.toggled.connect(self._set_help)
        v.addWidget(self.help_btn)
        steps = "".join(f"<tr><td style='color:#7dd3fc; padding-right:8px'><b>{i}.</b></td><td>{s}</td></tr>"
                        for i, s in enumerate(ADB_STEPS, 1))
        self.help = QLabel(f"<table cellspacing='3'>{steps}</table><div style='color:#8b949e'>{FIRE_TV}</div>",
                           objectName="HelpCard", wordWrap=True)
        self.help.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.help)
        self._set_help(False)

        buttons = QHBoxLayout()
        deep = QPushButton("Barcha portlarni tekshirish",
                           toolTip="Qurilma bitta Wi-Fi'da, lekin ro'yxatda yo'q bo'lsa: tirik qurilmalarning barcha "
                                   "portlarida (1–65535) ADB qidiriladi — 30–60 soniya, natija asosiy oynada")
        deep.clicked.connect(lambda: (self.close(), self.deep_requested.emit()))
        buttons.addWidget(deep)
        buttons.addStretch(1)
        self.again_btn = QPushButton(" Qayta qidirish", icon=make_icon("refresh", width=3.4))
        self.again_btn.clicked.connect(self.search)
        close = QPushButton("Yopish")
        close.clicked.connect(self.close)
        buttons.addWidget(self.again_btn)
        buttons.addWidget(close)
        v.addLayout(buttons)

        self._progress.connect(self._on_progress)

    # ------------------------------------------------------------ sahifalar
    def _build_search_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addStretch(1)
        self.spinner = Spinner(44)
        lay.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(10)
        title = QLabel("Qidirilmoqda… (3–6 soniya)", objectName="Title")
        lay.addWidget(title, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(6)
        self.step_labels = []
        for _prefix, text in STEPS:
            # to'liq kenglikda, matn markazda — qalin (joriy) bosqich matni kesilib qolmasin
            lbl = QLabel(text, objectName="Step", alignment=Qt.AlignmentFlag.AlignHCenter)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            self.step_labels.append(lbl)
            lay.addWidget(lbl)
        lay.addStretch(2)
        return page

    def _build_list_page(self) -> QWidget:
        self.list_box = QWidget(objectName="TvList")
        self.list_lay = QVBoxLayout(self.list_box)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        self.list_lay.setSpacing(8)
        self.list_lay.addStretch(1)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        scroll.setWidget(self.list_box)
        return scroll

    def _build_empty_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addStretch(1)
        icon = QLabel()
        icon.setPixmap(make_icon("tv", "#454c56", width=2.4).pixmap(QSize(56, 56)))
        lay.addWidget(icon, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(QLabel("Televizor topilmadi", objectName="Title"), 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(6)
        lay.addWidget(_reasons_card())
        lay.addStretch(1)
        return page

    def _set_help(self, on: bool) -> None:
        if self.help_btn.isChecked() != on:
            self.help_btn.setChecked(on)        # toggled qayta chaqiradi
            return
        self.help.setVisible(on)
        self.help_btn.setText(("▾ " if on else "▸ ") + "Android TV'da ADB'ni yoqish (bir marta)")

    def _render_steps(self) -> None:
        for i, (lbl, (_p, text)) in enumerate(zip(self.step_labels, STEPS)):
            if i < self._step:
                lbl.setText(f"<span style='color:#22c55e'>✓</span>&nbsp; <span style='color:#8b949e'>{text}</span>")
            elif i == self._step:
                lbl.setText(f"<span style='color:#3b82f6'>●</span>&nbsp; <b>{text}</b>")
            else:
                lbl.setText(f"<span style='color:#454c56'>○&nbsp; {text}</span>")

    # ------------------------------------------------------------ qidiruv
    def search(self) -> None:
        if self.searching:
            return
        self.searching = True
        self.again_btn.setEnabled(False)
        self.problem.hide()
        self.status.setText("Mahalliy tarmoq tekshirilmoqda — TV'da ADB yoqilmagan bo'lsa ham topiladi")
        self._step = 0
        self._render_steps()
        self.pages.setCurrentIndex(self.PAGE_SEARCH)
        self._clear_rows()
        self._run_task(find_tvs, self._progress.emit, on_done=self._on_result, on_fail=self._on_fail)

    def _on_progress(self, message: str) -> None:
        i = step_index(message)
        if i >= 0:
            self._step = i
            self._render_steps()

    def _on_fail(self, msg: str) -> None:
        self.searching = False
        self.again_btn.setEnabled(True)
        self.pages.setCurrentIndex(self.PAGE_EMPTY)
        self.status.setText("Qidiruv tugamadi")
        self._show_problem_text(f"Qidirib bo'lmadi: {msg}")

    def _on_result(self, res: TvSearchResult) -> None:
        self.searching = False
        self.again_btn.setEnabled(True)
        self.result = res
        self.render()

    def render(self) -> None:
        """Natijani (va qurilmalar ro'yxatidagi joriy holatni) qayta chizadi."""
        res = self.result
        if res is None:
            return
        self._clear_rows()
        nets = ", ".join(res.networks) or "mahalliy tarmoq topilmadi"
        tvs = sum(1 for c in res.candidates if c.is_tv)
        others = len(res.candidates) - tvs
        where = f"{nets} · {res.scanned} ta manzil · {res.seconds:.1f} s"
        if tvs:
            self.status.setText(f"Topildi — televizor: {tvs}" + (f", boshqa ADB qurilma: {others}" if others else "")
                                + f"   ({where})")
        elif others:
            self.status.setText(f"Televizor topilmadi, boshqa ADB qurilma: {others}   ({where})")
        else:
            self.status.setText(f"Televizor topilmadi   ({where})")
        devices = self._devices()
        for c in res.candidates:                  # nomi yo'q, lekin adb'da ulangan — modelini ko'rsatamiz
            if not c.name:
                dev = devices.get(c.adb_addr) or next((d for s, d in devices.items()
                                                        if s.startswith(c.ip + ":")), None)
                if dev and dev.model:
                    c.name = dev.model.replace("_", " ")
        active = self._active()
        rows = [(c, row_state(c, devices, self._tv_kind, active)) for c in res.candidates]
        rows.sort(key=lambda r: (r[1][3] is None, not r[0].is_tv, r[0].ip))   # ulanadiganlar va TV'lar tepada
        for c, state in rows:
            self.list_lay.insertWidget(self.list_lay.count() - 1, self._row(c, *state))
        if rows and not tvs:                      # faqat telefon/boshqa qurilma — TV nega yo'qligi
            self.list_lay.insertWidget(self.list_lay.count() - 1, _reasons_card("Televizor ro'yxatda yo'q bo'lsa:"))
        self.pages.setCurrentIndex(self.PAGE_LIST if rows else self.PAGE_EMPTY)
        # ADB yoqish yo'riqnomasi kerak bo'lganda o'zi ochiladi: TV yo'q yoki Android TV'da ADB o'chiq
        self._set_help(not tvs or any(state[0] == "⚠" for _c, state in rows))

    def _clear_rows(self) -> None:
        while self.list_lay.count() > 1:
            w = self.list_lay.takeAt(0).widget()
            if w:
                w.deleteLater()

    def _row(self, c: TvCandidate, icon: str, kind: str, text: str, action: Optional[str]) -> QFrame:
        row = QFrame(objectName="TvRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(12, 10, 12, 10)
        h.setSpacing(12)
        badge = QLabel(objectName="TvBadge")
        badge.setPixmap(status_pixmap(icon, 34))
        badge.setFixedSize(34, 34)
        h.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(3)
        title = QLabel(f"<b>{_esc(c.title)}</b>&nbsp;&nbsp;<span style='color:#8b949e'>{_esc(kind)}</span>")
        title.setTextFormat(Qt.TextFormat.RichText)
        col.addWidget(title)
        state = QLabel(_esc(text), wordWrap=True)
        state.setStyleSheet(f"color: {STATE_COLORS.get(icon, '#8b949e')}; background: transparent;")
        col.addWidget(state)
        extra = " ".join(x for x in (c.manufacturer, c.model) if x and x not in c.title)
        detail = QLabel(" · ".join(x for x in (c.adb_addr or c.ip, extra) if x), objectName="Muted", wordWrap=True)
        col.addWidget(detail)
        h.addLayout(col, 1)
        if action == "Pult":
            b = QPushButton(" Pult", icon=make_icon("tv", width=3.4), objectName="Accent")
            b.clicked.connect(lambda _=False, cand=c: (self.close(), self.remote_requested.emit(cand)))
            h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        elif action:
            b = QPushButton(action, objectName="Accent" if action != "Qayta urinish" else "")
            target = c.adb_addr or next((s for s in self._devices() if s.startswith(c.ip + ":")), "")
            b.clicked.connect(lambda _=False, a=target: self._request(a))
            h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _request(self, addr: str) -> None:
        if addr:
            self.close()                              # tanlandi — oyna yopiladi, natija asosiy oynada
            self.connect_requested.emit(addr)

    def _show_problem_text(self, message: str) -> None:
        self.problem.setText(message)
        self.problem.show()

    def show_problem(self, message: str) -> None:
        """Ulanish muvaffaqiyatsiz bo'lsa — oynani xabar bilan qayta ochadi (asosiy oynada ko'rinmay qolmasin)."""
        self.render()
        self._show_problem_text(message)
        self.show()
        self.raise_()
        self.activateWindow()


def _reasons_card(title: str = "") -> QLabel:
    items = "".join(f"<li style='margin-bottom:4px'>{r}</li>" for r in NOT_FOUND_REASONS)
    head = f"<b>{title}</b>" if title else ""
    card = QLabel(f"{head}<ul style='margin-left:-18px'>{items}</ul>", objectName="HelpCard", wordWrap=True)
    card.setTextFormat(Qt.TextFormat.RichText)
    return card


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
