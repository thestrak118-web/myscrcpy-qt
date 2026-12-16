"""«Telefonni Wi-Fi orqali juftlash» oynasi — Android 11+ «Simsiz nosozliklarni tuzatish».

Ikki usul (ikkalasida ham telefon juftlash xizmatini mDNS orqali e'lon qiladi — porti avtomatik topiladi):
  • QR kod: kompyuter "WIFI:T:ADB;S:<nom>;P:<parol>;;" QR kodini ko'rsatadi, telefon uni skanerlaydi va
    _adb-tls-pairing._tcp xizmatini aynan <nom> bilan e'lon qiladi -> `adb pair ip:port <parol>`.
  • Kod bilan: telefondagi «Juftlash kodi bilan» oynasi ochilganda IP:port mDNS'dan o'zi to'ldiriladi,
    foydalanuvchi faqat 6 xonali kodni yozadi.
Juftlangach, «Simsiz nosozliklarni tuzatish» ulanish portiga (_adb-tls-connect) `adb connect` qilinadi.
"""

from __future__ import annotations

import secrets
import string
from typing import Callable, Optional

from PyQt6.QtCore import QRegularExpression, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPixmap, QRegularExpressionValidator
from PyQt6.QtWidgets import (QButtonGroup, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QStackedWidget,
                             QToolButton, QVBoxLayout, QWidget)

from core import discovery
from core.adb_manager import AdbManager
from core.tv_finder import PAIRING_SERVICE, mdns_browse

from .widgets import Spinner

CONNECT_SERVICE = "_adb-tls-connect._tcp.local"
WIRELESS_PATH = ("<b>Xiaomi / Redmi / POCO:</b> Sozlamalar → Qo'shimcha sozlamalar → Dasturchilar uchun → "
                 "<b>Simsiz nosozliklarni tuzatish</b> (Wireless debugging) ni yoqing va ichiga kiring.<br>"
                 "<b>Samsung:</b> Sozlamalar → Dasturchilar uchun → Simsiz nosozliklarni tuzatish.<br>"
                 "<span style='color:#8b949e'>«Dasturchilar uchun» yo'q bo'lsa: Telefon haqida → "
                 "«MIUI / HyperOS versiyasi» (Samsung: Dasturiy ta'minot ma'lumotlari → «Build raqami») ni "
                 "7 marta bosing.</span>")


def qr_payload(name: str, password: str) -> str:
    """Android «QR kod bilan juftlash» formati (Android Studio bilan bir xil)."""
    return f"WIFI:T:ADB;S:{name};P:{password};;"


def new_qr_credentials() -> tuple[str, str]:
    alphabet = string.ascii_letters + string.digits
    name = "myscrcpy-" + "".join(secrets.choice(alphabet) for _ in range(6))
    password = "".join(secrets.choice(alphabet) for _ in range(12))
    return name, password


def qr_pixmap(text: str, size: int = 220) -> Optional[QPixmap]:
    """QR kod rasmi (python3-qrcode kerak; bo'lmasa None — faqat kod bilan juftlash qoladi)."""
    try:
        import qrcode
    except ImportError:
        return None
    qr = qrcode.QRCode(border=3, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    cell = max(2, size // n)
    side = cell * n
    pm = QPixmap(side * 2, side * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(QColor("#ffffff"))
    p = QPainter(pm)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#000000"))
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                p.drawRect(x * cell, y * cell, cell, cell)
    p.end()
    return pm


def find_pairing(hosts: dict, name: Optional[str] = None, ip: Optional[str] = None) -> Optional[str]:
    """mDNS natijasidan juftlash manzili (ip:port): QR uchun — aynan shu nom bilan, kod uchun — shu IP'dan
    (IP noma'lum bo'lsa — birinchisi). Qt'siz, test qilinadi."""
    for host_ip, host in sorted(hosts.items()):
        port = host.ports.get("adb-tls-pairing")
        if not port:
            continue
        if name is not None and host.names.get("adb-tls-pairing") != name:
            continue
        if name is None and ip and host_ip != ip:
            continue
        return f"{host_ip}:{port}"
    return None


class PairDialog(QDialog):
    paired = pyqtSignal(str)          # juftlandi va ulandi: ulanish manzili (ip:port)

    def __init__(self, adb: AdbManager, run_task: Callable, target: str = "", parent=None):
        """target — topilgan, lekin juftlanmagan «Simsiz nosozliklarni tuzatish» manzili (ip:port) yoki bo'sh."""
        super().__init__(parent)
        self.setWindowTitle("Telefonni Wi-Fi orqali juftlash — myscrcpy")
        self.setMinimumWidth(620)
        self.adb, self._run_task = adb, run_task
        self.target_ip = target.rsplit(":", 1)[0] if target else ""
        self.connect_addr: dict[str, str] = {}            # ip -> «Simsiz nosozliklarni tuzatish» ulanish manzili
        if target:
            self.connect_addr[self.target_ip] = target
        self.qr_name, self.qr_password = new_qr_credentials()
        self._local_ips: Optional[list[str]] = None
        self._polling = False
        self._busy = False                                # juftlash/ulanish ketmoqda
        self._auto_filled = ""

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)
        v.addWidget(QLabel("Telefonni Wi-Fi orqali juftlash (bir marta)", objectName="Title"))
        intro = (f"<b>{self.target_ip}</b> da «Simsiz nosozliklarni tuzatish» yoqilgan, lekin bu kompyuter u bilan "
                 "hali juftlanmagan. Bir marta juftlansa, keyin o'zi ulanadi." if target else
                 "Android 11+ telefonni USB kabelsiz ulash uchun bir marta juftlash kerak.")
        lbl = QLabel(intro, objectName="Muted", wordWrap=True)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(lbl)
        path = QLabel(WIRELESS_PATH, objectName="HelpCard", wordWrap=True)
        path.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(path)

        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self.qr_tab = QToolButton(text="QR kod bilan", objectName="Chip", checkable=True)
        self.code_tab = QToolButton(text="6 xonali kod bilan", objectName="Chip", checkable=True)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for b in (self.qr_tab, self.code_tab):
            group.addButton(b)
            tabs.addWidget(b)
        tabs.addStretch(1)
        v.addLayout(tabs)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_qr_page())
        self.pages.addWidget(self._build_code_page())
        v.addWidget(self.pages)
        self.qr_tab.toggled.connect(lambda on: on and self.pages.setCurrentIndex(0))
        self.code_tab.toggled.connect(lambda on: on and self._show_code_page())

        status = QHBoxLayout()
        self.spinner = Spinner(18)
        status.addWidget(self.spinner)
        self.status = QLabel("", objectName="Muted", wordWrap=True)
        status.addWidget(self.status, 1)
        v.addLayout(status)
        self.problem = QLabel("", objectName="Problem", wordWrap=True)
        self.problem.hide()
        v.addWidget(self.problem)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Yopish")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        v.addLayout(buttons)

        self.poll_timer = QTimer(self, interval=1500, timeout=self._poll)
        if self.qr_image is not None:
            self.qr_tab.setChecked(True)
        else:                                             # python3-qrcode yo'q — faqat kod bilan
            self.qr_tab.setEnabled(False)
            self.qr_tab.setToolTip("QR uchun python3-qrcode paketi kerak: sudo apt install python3-qrcode")
            self.code_tab.setChecked(True)
        self._set_status("Telefon kutilmoqda…", busy=True)

    # ------------------------------------------------------------ sahifalar
    def _build_qr_page(self) -> QWidget:
        page = QWidget()
        h = QHBoxLayout(page)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(16)
        self.qr_image = qr_pixmap(qr_payload(self.qr_name, self.qr_password))
        self.qr_label = QLabel()
        if self.qr_image is not None:
            self.qr_label.setPixmap(self.qr_image)
            self.qr_label.setFixedSize(self.qr_image.deviceIndependentSize().toSize())
        h.addWidget(self.qr_label, 0, Qt.AlignmentFlag.AlignTop)
        steps = QLabel("<table cellspacing='4'>"
                       "<tr><td style='color:#7dd3fc'><b>1.</b></td><td>Telefonda «Simsiz nosozliklarni tuzatish» "
                       "ichida <b>«QR kod bilan qurilmani juftlash»</b> ni bosing</td></tr>"
                       "<tr><td style='color:#7dd3fc'><b>2.</b></td><td>Chapdagi QR kodni telefon kamerasi bilan "
                       "skanerlang</td></tr>"
                       "<tr><td style='color:#7dd3fc'><b>3.</b></td><td>Qolgani o'zi bo'ladi: juftlanadi va "
                       "ulanadi</td></tr></table>"
                       "<p style='color:#8b949e'>Telefon va kompyuter bitta Wi-Fi'da bo'lishi kerak.</p>",
                       wordWrap=True)
        steps.setTextFormat(Qt.TextFormat.RichText)
        h.addWidget(steps, 1)
        return page

    def _build_code_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        steps = QLabel("<table cellspacing='4'>"
                       "<tr><td style='color:#7dd3fc'><b>1.</b></td><td>Telefonda «Simsiz nosozliklarni tuzatish» "
                       "ichida <b>«Juftlash kodi bilan qurilmani juftlash»</b> ni bosing</td></tr>"
                       "<tr><td style='color:#7dd3fc'><b>2.</b></td><td>Manzil o'zi to'ldiriladi — telefonda "
                       "chiqqan <b>6 xonali kodni</b> yozing va «Juftlash» ni bosing</td></tr></table>",
                       wordWrap=True)
        steps.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(steps)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.addr_edit = QLineEdit(placeholderText="IP:port — telefon oynasi ochilganda o'zi to'ladi",
                                   toolTip="Telefondagi «Juftlash kodi bilan» oynasidagi IP manzil va port")
        self.addr_edit.setMinimumWidth(230)
        row.addWidget(self.addr_edit, 1)
        self.code_edit = QLineEdit(placeholderText="kod", maxLength=6)
        self.code_edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}")))
        self.code_edit.setFixedWidth(90)
        self.code_edit.returnPressed.connect(self.pair_with_code)
        row.addWidget(self.code_edit)
        self.pair_btn = QPushButton("Juftlash", objectName="Accent")
        self.pair_btn.clicked.connect(self.pair_with_code)
        row.addWidget(self.pair_btn)
        v.addLayout(row)
        return page

    def _show_code_page(self) -> None:
        self.pages.setCurrentIndex(1)
        QTimer.singleShot(0, self.code_edit.setFocus)

    # ------------------------------------------------------------ holat
    def _set_status(self, text: str, busy: bool = False) -> None:
        self.status.setText(text)
        self.spinner.setVisible(busy)

    def _set_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def showEvent(self, e) -> None:
        self.poll_timer.start()
        QTimer.singleShot(0, self._poll)
        super().showEvent(e)

    def closeEvent(self, e) -> None:
        self.poll_timer.stop()
        super().closeEvent(e)

    # ------------------------------------------------------------ mDNS kuzatuvi
    def _poll(self) -> None:
        if self._polling or self._busy or not self.isVisible():
            return
        self._polling = True

        def browse():
            if self._local_ips is None:
                self._local_ips = [str(n.ip) for n in discovery.local_networks()]
            return mdns_browse(self._local_ips, timeout=1.2, services=(PAIRING_SERVICE, CONNECT_SERVICE))

        def done(hosts) -> None:
            self._polling = False
            self._on_hosts(hosts)

        def failed(_msg: str) -> None:
            self._polling = False

        self._run_task(browse, on_done=done, on_fail=failed)

    def _on_hosts(self, hosts: dict) -> None:
        for ip, host in hosts.items():
            if "adb-tls-connect" in host.ports:
                self.connect_addr[ip] = f"{ip}:{host.ports['adb-tls-connect']}"
        if self._busy:
            return
        if self.pages.currentIndex() == 0:
            addr = find_pairing(hosts, name=self.qr_name)
            if addr:                                      # telefon QR'ni skanerladi
                self._pair(addr, self.qr_password, qr=True)
            return
        addr = find_pairing(hosts, ip=self.target_ip or None)
        if addr and self.addr_edit.text().strip() in ("", self._auto_filled):
            self._auto_filled = addr
            self.addr_edit.setText(addr)
            self._set_status(f"✓ Telefondagi juftlash oynasi topildi: {addr} — endi 6 xonali kodni yozing")
            self.code_edit.setFocus()

    # ------------------------------------------------------------ juftlash va ulanish
    def pair_with_code(self) -> None:
        addr, code = self.addr_edit.text().strip(), self.code_edit.text().strip()
        if not addr:
            return self._set_problem("Telefonda «Juftlash kodi bilan» oynasini oching — manzil o'zi to'ladi "
                                     "(yoki oynadagi IP:port ni yozing)")
        if len(code) != 6:
            return self._set_problem("Telefonda ko'rsatilgan 6 xonali kodni yozing")
        self._pair(addr, code, qr=False)

    def _pair(self, addr: str, secret: str, qr: bool) -> None:
        self._busy = True
        self._set_problem("")
        self.pair_btn.setEnabled(False)
        self._set_status(f"Juftlanmoqda: {addr}…", busy=True)
        ip = addr.rsplit(":", 1)[0]

        def failed(msg: str) -> None:
            self._busy = False
            self.pair_btn.setEnabled(True)
            if qr:                                        # QR bir martalik — yangisini ko'rsatamiz
                self._renew_qr()
            self._set_status("Telefon kutilmoqda…", busy=True)
            self._set_problem(msg)

        self._run_task(self.adb.pair, addr, secret, qr, on_done=lambda _out: self._on_paired(ip), on_fail=failed)

    def _renew_qr(self) -> None:
        self.qr_name, self.qr_password = new_qr_credentials()
        pm = qr_pixmap(qr_payload(self.qr_name, self.qr_password))
        if pm is not None:
            self.qr_label.setPixmap(pm)

    def _on_paired(self, ip: str) -> None:
        self.code_edit.clear()
        target = self.connect_addr.get(ip)
        if not target:                                    # ulanish porti hali noma'lum — mDNS'dan kutamiz
            self._set_status("✓ Juftlandi. Ulanish porti aniqlanmoqda…", busy=True)
            self._busy = False
            self._wait_connect(ip, tries=8)
            return
        self._connect(target)

    def _wait_connect(self, ip: str, tries: int) -> None:
        if ip in self.connect_addr:
            self._busy = True
            return self._connect(self.connect_addr[ip])
        if tries <= 0:
            self._set_status("✓ Juftlandi")
            return self._set_problem("Juftlandi, lekin ulanish porti topilmadi — telefondagi «Simsiz nosozliklarni "
                                     "tuzatish» sahifasidagi «IP manzil va port» ni asosiy oynadagi «Wi-Fi ▾ → "
                                     "Ulash» qatoriga yozing.")
        self._poll()
        QTimer.singleShot(1500, lambda: self._wait_connect(ip, tries - 1))

    def _connect(self, addr: str) -> None:
        self._set_status(f"✓ Juftlandi. Ulanmoqda: {addr}…", busy=True)

        def done(address: str) -> None:
            self._busy = False
            self._set_status(f"✓ Ulandi: {address}")
            self.paired.emit(address)
            self.close()

        def failed(msg: str) -> None:
            self._busy = False
            self.pair_btn.setEnabled(True)
            self._set_status("✓ Juftlandi")
            self._set_problem(f"Juftlandi, lekin ulanib bo'lmadi: {msg}")

        self._run_task(self.adb.connect_wifi, addr, on_done=done, on_fail=failed)
