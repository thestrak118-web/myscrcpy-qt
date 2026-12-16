"""«📺 TV qidirish» oynasi: tarmoqdagi televizorlar, ularning holati va keyingi qadam."""

from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout,
                             QWidget)

from core.adb_manager import Device
from core.tv_finder import TvCandidate, TvSearchResult, find_tvs

PLATFORM_LABEL = {"android": "Android TV", "samsung": "Samsung (Tizen)", "lg": "LG (webOS)",
                  "other": "Smart TV / pristavka"}

HELP_HTML = (
    "<b>Android TV'da ADB'ni yoqish</b> (bir marta): Sozlamalar → Qurilma sozlamalari → Haqida → «Build» ni "
    "7 marta bosing → «Dasturchilar uchun» → <b>USB debugging</b> (yoki «Tarmoq orqali nosozliklarni "
    "tuzatish»). Fire TV: Sozlamalar → My Fire TV → Developer options → ADB debugging.<br>"
    "<b>TV ro'yxatda yo'q bo'lsa:</b> • TV yoqilganmi (kutish rejimida Wi-Fi'dan uziladi) • TV va kompyuter "
    "<b>bitta</b> Wi-Fi'dami (mehmon tarmog'i yoki boshqa router emasmi) • routerda «AP / Client isolation» "
    "o'chiqmi. Samsung va LG televizorlari Android emas — ular bilan ishlamaydi."
)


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
    if c.adb_addr:
        return "✅", kind, "ADB yoqilgan — ulanish mumkin", "Ulash"
    if c.platform == "android":
        return "⚠", kind, "ADB o'chiq — pastdagi yo'riqnoma bo'yicha yoqing, keyin «Qayta qidirish»", None
    if c.platform in ("samsung", "lg"):
        return "✖", kind, "Android emas — ekranini uzatib/boshqarib bo'lmaydi", None
    return "❔", kind, "ADB topilmadi — Android pristavka bo'lsa, ADB'ni yoqing", None


class TvSearchDialog(QDialog):
    connect_requested = pyqtSignal(str)       # ulanish kerak bo'lgan ADB manzil (ip:port)
    _progress = pyqtSignal(str)               # fon oqimidan holat matni

    def __init__(self, run_task: Callable, devices: Callable[[], dict[str, Device]],
                 tv_kind: dict[str, bool], parent=None, active: Callable[[], set[str]] = set):
        super().__init__(parent)
        self.setWindowTitle("TV qidirish — myscrcpy")
        self.setMinimumSize(560, 420)
        self._run_task = run_task
        self._devices = devices
        self._tv_kind = tv_kind
        self._active = active                       # hozir ko'rsatilayotgan qurilmalar (seriyalar)
        self.searching = False
        self.result: Optional[TvSearchResult] = None

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(10)
        v.addWidget(QLabel("📺 Tarmoqdagi televizorlar", objectName="Title"))
        self.status = QLabel("", objectName="Muted", wordWrap=True)
        v.addWidget(self.status)

        self.list_box = QWidget(objectName="TvList")
        self.list_lay = QVBoxLayout(self.list_box)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        self.list_lay.setSpacing(8)
        self.list_lay.addStretch(1)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        scroll.setWidget(self.list_box)
        v.addWidget(scroll, 1)

        self.help = QLabel(HELP_HTML, objectName="Muted", wordWrap=True)
        self.help.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.help)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.again_btn = QPushButton("⟳ Qayta qidirish")
        self.again_btn.clicked.connect(self.search)
        close = QPushButton("Yopish")
        close.clicked.connect(self.close)
        buttons.addWidget(self.again_btn)
        buttons.addWidget(close)
        v.addLayout(buttons)

        self._progress.connect(lambda m: self.status.setText("🔎 " + m))

    # ------------------------------------------------------------ qidiruv
    def search(self) -> None:
        if self.searching:
            return
        self.searching = True
        self.again_btn.setEnabled(False)
        self.status.setText("🔎 Qidirilmoqda... (3–6 soniya)")
        self._clear_rows()
        self._run_task(find_tvs, self._progress.emit, on_done=self._on_result, on_fail=self._on_fail)

    def _on_fail(self, msg: str) -> None:
        self.searching = False
        self.again_btn.setEnabled(True)
        self.status.setText(f"Qidirib bo'lmadi: {msg}")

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
        where = f"{nets}, {res.scanned} ta manzil, {res.seconds:.1f} s"
        if tvs:
            self.status.setText(f"Topildi — televizor: {tvs}" + (f", boshqa ADB qurilma: {others}" if others else "")
                                + f"  ({where})")
        else:
            self.status.setText(f"⚠ Televizor topilmadi ({where})." + (f" Boshqa ADB qurilma: {others}." if others else "")
                                + " Pastdagi ro'yxatni tekshiring.")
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

    def _clear_rows(self) -> None:
        while self.list_lay.count() > 1:
            w = self.list_lay.takeAt(0).widget()
            if w:
                w.deleteLater()

    def _row(self, c: TvCandidate, icon: str, kind: str, text: str, action: Optional[str]) -> QFrame:
        row = QFrame(objectName="TvRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(10)
        h.addWidget(QLabel(icon, objectName="TvIcon"))
        col = QVBoxLayout()
        col.setSpacing(2)
        title = QLabel(f"<b>{_esc(c.title)}</b>  <span style='color:#8b949e'>{_esc(kind)}</span>")
        title.setTextFormat(Qt.TextFormat.RichText)
        col.addWidget(title)
        extra = " ".join(x for x in (c.manufacturer, c.model) if x and x not in c.title)
        detail = QLabel(" · ".join(x for x in (c.adb_addr or c.ip, extra, text) if x), objectName="Muted",
                        wordWrap=True)
        col.addWidget(detail)
        h.addLayout(col, 1)
        if action:
            b = QPushButton(action, objectName="Accent" if action != "Qayta urinish" else "")
            target = c.adb_addr or next((s for s in self._devices() if s.startswith(c.ip + ":")), "")
            b.clicked.connect(lambda _=False, a=target: self._request(a))
            h.addWidget(b)
        return row

    def _request(self, addr: str) -> None:
        if addr:
            self.close()                              # tanlandi — oyna yopiladi, natija asosiy oynada
            self.connect_requested.emit(addr)

    def show_problem(self, message: str) -> None:
        """Ulanish muvaffaqiyatsiz bo'lsa — oynani xabar bilan qayta ochadi (asosiy oynada ko'rinmay qolmasin)."""
        self.render()
        self.status.setText("⚠ " + message)
        self.show()
        self.raise_()
        self.activateWindow()


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
