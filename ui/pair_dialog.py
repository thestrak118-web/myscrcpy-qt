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
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QStackedWidget,
                             QToolButton, QVBoxLayout, QWidget)

from core import discovery
from core.adb_manager import AdbManager
from core.tv_finder import PAIRING_SERVICE, mdns_browse

from .widgets import Spinner

CONNECT_SERVICE = "_adb-tls-connect._tcp.local"
WIRELESS_PATH = ("<b>Xiaomi:</b> Sozlamalar → Qo'shimcha sozlamalar → Dasturchilar uchun → "
                 "Simsiz nosozliklarni tuzatish<br>"
                 "<b>Samsung:</b> Sozlamalar → Dasturchilar uchun → Simsiz nosozliklarni tuzatish<br>"
                 "<span style='color:#8b949e'>Telefon va kompyuter bitta Wi-Fi'da bo'lsin. «Dasturchilar uchun» "
                 "yo'q bo'lsa — Telefon haqida → versiya raqamini 7 marta bosing.</span>")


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
        self.setWindowTitle("Telefonni juftlash — myscrcpy")
        self.setMinimumWidth(500)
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
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_qr_page())
        self.pages.addWidget(self._build_code_page())
        v.addWidget(self.pages)

        self.help = QLabel(WIRELESS_PATH, objectName="HelpCard", wordWrap=True)
        self.help.setTextFormat(Qt.TextFormat.RichText)
        self.help.hide()
        v.addWidget(self.help)

        status = QHBoxLayout()
        self.spinner = Spinner(16)
        status.addWidget(self.spinner)
        self.status = QLabel("", objectName="Muted", wordWrap=True)
        status.addWidget(self.status, 1)
        v.addLayout(status)
        self.problem = QLabel("", objectName="Problem", wordWrap=True)
        self.problem.hide()
        v.addWidget(self.problem)

        buttons = QHBoxLayout()
        self.mode_btn = QToolButton(objectName="Disclosure")
        self.mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_btn.clicked.connect(lambda: self.set_mode(code=self.pages.currentIndex() == 0))
        buttons.addWidget(self.mode_btn)
        buttons.addStretch(1)
        close = QPushButton("Yopish")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        v.addLayout(buttons)

        self.poll_timer = QTimer(self, interval=1500, timeout=self._poll)
        self.set_mode(code=self.qr_image is None)          # python3-qrcode yo'q — faqat kod bilan
        self._set_status("Telefon kutilmoqda…", busy=True)

    # ------------------------------------------------------------ sahifalar
    def _build_qr_page(self) -> QWidget:
        page = QWidget()
        h = QHBoxLayout(page)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(18)
        self.qr_image = qr_pixmap(qr_payload(self.qr_name, self.qr_password), size=190)
        self.qr_label = QLabel()
        if self.qr_image is not None:
            self.qr_label.setPixmap(self.qr_image)
            self.qr_label.setFixedSize(self.qr_image.deviceIndependentSize().toSize())
        h.addWidget(self.qr_label, 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.addStretch(1)
        steps = QLabel("Telefonda <b>Simsiz nosozliklarni tuzatish</b> → <b>QR kod bilan juftlash</b> "
                       "ni bosing va shu kodni skanerlang.", wordWrap=True)
        steps.setTextFormat(Qt.TextFormat.RichText)
        text.addWidget(steps)
        text.addWidget(self._where_button(), 0, Qt.AlignmentFlag.AlignLeft)
        text.addStretch(1)
        h.addLayout(text, 1)
        return page

    def _build_code_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        steps = QLabel("Telefonda <b>Simsiz nosozliklarni tuzatish</b> → <b>Juftlash kodi bilan</b> ni bosing "
                       "va chiqqan 6 xonali kodni yozing.", wordWrap=True)
        steps.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(steps)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.addr_edit = QLineEdit(placeholderText="IP:port — o'zi to'ladi",
                                   toolTip="Telefondagi «Juftlash kodi bilan» oynasidagi IP manzil va port")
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
        v.addWidget(self._where_button(), 0, Qt.AlignmentFlag.AlignLeft)
        return page

    def _where_button(self) -> QToolButton:
        """«Qayerda? ▸» — telefondagi yo'lni faqat so'ralganda ko'rsatadi."""
        b = QToolButton(text="Qayerda? ▸", objectName="Disclosure")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(self._toggle_help)
        return b

    def _toggle_help(self) -> None:
        self.help.setVisible(self.help.isHidden())
        arrow = "▾" if self.help.isVisible() else "▸"
        for b in self.findChildren(QToolButton):
            if b.text().startswith("Qayerda?"):
                b.setText(f"Qayerda? {arrow}")
        self.adjustSize()

    def set_mode(self, code: bool) -> None:
        if not code and self.qr_image is None:
            code = True
        self.pages.setCurrentIndex(1 if code else 0)
        if self.qr_image is None:
            self.mode_btn.hide()
        else:
            self.mode_btn.setText("QR kod bilan" if code else "Kod bilan")
        if code:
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
                                     "tuzatish» sahifasidagi «IP manzil va port» ni «Wi-Fi ▾» dagi manzil "
                                     "qatoriga yozib «Ulash» bosing.")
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
