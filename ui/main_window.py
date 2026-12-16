"""Asosiy oyna: ulanish paneli, video, o'ng yon panel, holat qatori, drag-and-drop,
logcat, makro, ovoz, clipboard sinxronlash, oyna rejimlari, bir nechta oyna."""

from __future__ import annotations

import argparse
import datetime
import os
import subprocess
from typing import Callable, Optional

from PyQt6.QtCore import (QEvent, QObject, QRegularExpression, QRunnable, QSettings, QSize, Qt, QThreadPool,
                          QTimer, pyqtSignal)
from PyQt6.QtGui import (QAction, QCloseEvent, QDragEnterEvent, QDropEvent, QGuiApplication, QKeyEvent,
                         QKeySequence, QRegularExpressionValidator)
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
                             QToolButton, QVBoxLayout, QWidget, QWidgetAction)

SIDEBAR_WIDTH = 64
HANDLE_WIDTH = 14

from core import control_protocol as cp
from core import discovery
from core.adb_manager import AdbError, AdbManager, Device
from core.audio_player import AudioPlayer
from core.macro import MacroPlayer, MacroRecorder
from core.session import WIFI_MAX_BITRATE, WIFI_MAX_FPS, WIFI_MAX_SIZE, ScrcpySession, StreamConfig, wifi_profile
from core.stream_decoder import StreamDecoder
from core.unlock import PinStore, unlock

from .dialogs import AppLauncherDialog, MacroPlayDialog, PinDialog
from .icons import make_icon
from .logcat_window import LogcatWindow, documents_dir
from .pair_dialog import PairDialog
from .tv_remote import TvRemote
from .tv_search import TvSearchDialog
from .video_widget import USING_OPENGL, EmptyState, VideoWidget

K = Qt.Key
KEYMAP = {
    K.Key_Return.value: cp.Keycode.ENTER, K.Key_Enter.value: cp.Keycode.ENTER,
    K.Key_Backspace.value: cp.Keycode.DEL, K.Key_Delete.value: cp.Keycode.FORWARD_DEL,
    K.Key_Tab.value: cp.Keycode.TAB, K.Key_Escape.value: cp.Keycode.BACK,
    K.Key_Up.value: cp.Keycode.DPAD_UP, K.Key_Down.value: cp.Keycode.DPAD_DOWN,
    K.Key_Left.value: cp.Keycode.DPAD_LEFT, K.Key_Right.value: cp.Keycode.DPAD_RIGHT,
    K.Key_Home.value: cp.Keycode.MOVE_HOME, K.Key_End.value: cp.Keycode.MOVE_END,
    K.Key_PageUp.value: cp.Keycode.PAGE_UP, K.Key_PageDown.value: cp.Keycode.PAGE_DOWN,
}
SIZES = [("720 px", 720), ("1024 px", 1024), ("1280 px", 1280), ("1600 px", 1600),
         ("1920 px", 1920), ("Asl", 0)]
BITRATES = [("2 Mb/s", 2_000_000), ("4 Mb/s", 4_000_000), ("8 Mb/s", 8_000_000),
            ("16 Mb/s", 16_000_000)]
FPS = [("30 fps", 30), ("60 fps", 60), ("90 fps", 90), ("120 fps", 120)]

WINDOWS: list["MainWindow"] = []        # ochiq oynalar (GC o'chirib yubormasligi uchun)
ACTIVE: dict[str, "MainWindow"] = {}    # seriya -> shu qurilmaga ulangan oyna
TV_KIND: dict[str, bool] = {}           # seriya -> Android TV'mi (qayta ulanishda qayta so'ralmaydi)
TV_PENDING: set[str] = set()            # turi hozir aniqlanayotgan seriyalar
DISCOVERY = {"busy": False}             # tarmoqdan qidirish bir vaqtda faqat bitta (barcha oynalar uchun)
ATTEMPTED: dict[str, float] = {}        # manzil -> oxirgi avtomatik adb connect vaqti
DISCOVER_INTERVAL_MS = 30_000
BAND_WARNED: set[str] = set()          # 2.4 GHz ogohlantirishi har bir qurilma uchun bir marta
PAIRABLE: list[str] = []               # topilgan, lekin juftlanmagan «Simsiz nosozliklarni tuzatish» manzillari
PAIR_PREFIX = "pair:"                  # qurilmalar ro'yxatida juftlash kerak bo'lgan element ma'lumoti
# Ulanmagan paytdagi bo'sh ekran maslahatlari
HINTS_SETUP = ("Telefon: Sozlamalar → Dasturchilar uchun → USB debugging ni yoqing va kabel bilan ulang",
               "Wi-Fi orqali: «Wi-Fi ▾» → IP manzil yoki kod bilan juftlash",
               "Televizor: «TV qidirish» tugmasi")
HINTS_READY = ("Enter — ulanish",
               "Ulangach: o'ng tugma — Orqaga, o'rta tugma — Bosh ekran, F11 — to'liq ekran",
               "Faylni oynaga tashlang: .apk o'rnatiladi, boshqalari Download papkasiga")


# ---------------------------------------------------------------- fon vazifalari
class _TaskSignals(QObject):
    done = pyqtSignal(object)
    failed = pyqtSignal(str)


class Task(QRunnable):
    """Bloklovchi funksiyani (adb, tarmoq) GUI'ni qotirmasdan fonda bajaradi."""

    def __init__(self, fn: Callable, *args):
        super().__init__()
        self.setAutoDelete(False)
        self.fn, self.args = fn, args
        self.signals = _TaskSignals()

    def run(self) -> None:
        try:
            result = self.fn(*self.args)
        except Exception as e:  # noqa: BLE001 — xatoni foydalanuvchiga ko'rsatamiz
            self.signals.failed.emit(str(e) or e.__class__.__name__)
            return
        self.signals.done.emit(result)


def video_stats_path() -> str:
    """Video statistikasi jurnali (har soniya bir qator) — fps muammolarini dalil bilan tekshirish uchun."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "myscrcpy", "video_stats.log")


def pictures_dir() -> str:
    home = os.path.expanduser("~")
    try:
        pics = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True,
                              timeout=3).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pics = ""
    if not pics or os.path.abspath(pics) == home:
        pics = os.path.join(home, "Pictures")
    return os.path.join(pics, "myscrcpy")


def _bool(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).lower() in ("1", "true", "yes")


# ---------------------------------------------------------------- asosiy oyna
class MainWindow(QMainWindow):
    connection_lost = pyqtSignal(str)
    clipboard_received = pyqtSignal(str)
    audio_status = pyqtSignal(str)
    macro_progress = pyqtSignal(int, int)
    macro_done = pyqtSignal(str)
    discover_progress = pyqtSignal(str)

    def __init__(self, adb: AdbManager, args):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        WINDOWS.append(self)
        self._closing = False          # yopilgach fon vazifalari/taymerlar UI'ga tegmasin
        self.adb = adb
        self.args = args
        self.settings = QSettings("myscrcpy", "myscrcpy-qt")
        self.pool = QThreadPool.globalInstance()
        self._tasks: set[Task] = set()

        self.session: Optional[ScrcpySession] = None
        self.decoder: Optional[StreamDecoder] = None
        self.control: Optional[cp.ControlChannel] = None
        self.audio: Optional[AudioPlayer] = None
        self.logcat: Optional[LogcatWindow] = None
        self.recorder = MacroRecorder()
        self.player: Optional[MacroPlayer] = None
        self.devices: dict[str, Device] = {}
        self.display_on = True
        self.connecting = False
        self.refreshing = False
        self.auto_connect = bool(args.connect)
        self.video_size = (0, 0)
        self._repeat = 0
        self._reconnecting = False
        self._clip_from_device = self._clip_to_device = ""
        self._panel_before_fullscreen = False
        self.last_app = str(self.settings.value("last_app", ""))
        self.last_macro = str(self.settings.value("last_macro", ""))
        self.pins = PinStore()
        self._unlocking = False
        self._auto_unlock = _bool(self.settings.value("auto_unlock"), False)
        self.is_tv = False                 # ulangan qurilma Android TV'mi
        self._remote_wanted = False        # TV pulti ko'rinishi kerakmi (to'liq ekrandan chiqqanda tiklanadi)
        self.tv_dialog: Optional[TvSearchDialog] = None
        self._pending_serial: Optional[str] = None   # «TV qidirish» dan tanlangan — tayyor bo'lishi bilan ulanadi
        self._dev_sig: tuple = ()
        self._fast_wifi_active = False     # joriy ulanishda Wi-Fi tezkor rejimi qo'llandimi
        self._profile_note = ""
        self._last_error: Optional[tuple[str, str]] = None    # (sarlavha, xabar) — bo'sh ekranda ko'rsatiladi
        self.pair_dialog: Optional[PairDialog] = None

        self.setWindowTitle("myscrcpy")
        self.setAcceptDrops(True)
        self.resize(500, 900)
        self._build_ui()
        self._restore_settings()
        self._sidebar_visible = True
        self._sidebar_shrunk = 0
        self._set_sidebar(_bool(self.settings.value("sidebar_visible"), True), adjust=False)

        self.connection_lost.connect(self._on_connection_lost)
        self.clipboard_received.connect(self._on_device_clipboard)
        self.audio_status.connect(lambda m: self.show_status(m, 8000))
        self.macro_progress.connect(lambda d, t: self.show_status(f"▶ Makro: {d}/{t}"))
        self.macro_done.connect(self._on_macro_done)
        self.discover_progress.connect(lambda m: self.show_status("🔎 " + m))
        QGuiApplication.clipboard().dataChanged.connect(self._on_pc_clipboard)

        # Sifat/ovoz/bosishlar o'zgarsa (ulanib turganda) — yangi sozlama bilan qayta ulanamiz.
        # Signallar _restore_settings() dan keyin ulanadi, aks holda tiklash jarayonida ishlab ketadi.
        self.quality_timer = QTimer(self, singleShot=True, interval=400, timeout=self._apply_quality)
        for combo in (self.size_combo, self.bitrate_combo, self.fps_combo):
            combo.currentIndexChanged.connect(self._on_quality_changed)
        for box in (self.audio_cb, self.touches_cb):
            box.toggled.connect(self._on_quality_changed)
        self.clip_cb.toggled.connect(lambda _on: self._save_settings())

        self.refresh_timer = QTimer(self, interval=2500, timeout=self.refresh_devices)
        self.refresh_timer.start()
        QTimer.singleShot(0, self.refresh_devices)
        # Tarmoqdagi TV/telefonlarni avtomatik topish: ochilganda va ulanmagan paytda har 30 soniyada
        self.discover_timer = QTimer(self, interval=DISCOVER_INTERVAL_MS, timeout=self.discover_devices)
        self.discover_timer.start()
        self._later(700, self.discover_devices)

    # ============================================================ UI qurish
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.panel = self._build_panel()
        root.addWidget(self.panel)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.video = VideoWidget(self._latest_frame)
        self.video.action_clicked.connect(self._on_empty_action)
        self.video.touch.connect(self._on_touch)
        self.video.scroll.connect(self._on_scroll)
        self.video.back_requested.connect(self.action_back)
        self.video.home_requested.connect(lambda: self._press(cp.Keycode.HOME))
        self.video.key_event.connect(self._on_key)
        body.addWidget(self.video, 1)
        self.sidebar = self._build_sidebar()
        body.addWidget(self.sidebar)
        # Panel yashirilganda o'ng chetda qoladigan ingichka tutqich — bosilsa panel qaytadi
        self.sidebar_handle = QToolButton(objectName="SidebarHandle", text="‹",
                                          toolTip="Yon panelni ko'rsatish (F10)")
        self.sidebar_handle.setFixedWidth(HANDLE_WIDTH)
        self.sidebar_handle.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.sidebar_handle.clicked.connect(self.toggle_sidebar)
        self.sidebar_handle.hide()
        body.addWidget(self.sidebar_handle)
        root.addLayout(body, 1)
        self.tv_remote = TvRemote()
        self.tv_remote.key_pressed.connect(self._on_remote_key)
        self.tv_remote.hide()
        root.addWidget(self.tv_remote)
        self.setCentralWidget(central)

        # Holat nuqtasi: kulrang — ulanmagan, sariq — ulanmoqda, yashil — ulangan, qizil — xato
        self.status_dot = QLabel("●", objectName="StatusDot")
        self.status_dot.setProperty("state", "off")
        self.status_label = QLabel("Tayyor")
        # Tor oynada uzun matn oynani kengaytirmasin — qisqaradi, to'liq matn tooltip'da
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_label.setMinimumWidth(40)
        self.info_label = QLabel(self._idle_info())
        self.statusBar().addWidget(self.status_dot)
        self.statusBar().addWidget(self.status_label, 1)
        self.statusBar().addPermanentWidget(self.info_label)
        self._set_connected_ui(False)
        self._update_empty_state()

    def _build_panel(self) -> QFrame:
        """Ixcham panel: 1-qator — qurilma/Wi-Fi/ulanish, 2-qator — sifat va qo'shimcha tugmalar."""
        panel = QFrame(objectName="Panel")
        v = QVBoxLayout(panel)
        v.setContentsMargins(10, 7, 10, 7)
        v.setSpacing(6)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.device_combo = QComboBox(toolTip="Qurilma")
        self.device_combo.setMinimumWidth(120)
        self.device_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.device_combo.setIconSize(QSize(16, 16))
        self.device_combo.currentIndexChanged.connect(self._on_device_selected)
        self.refresh_btn = QPushButton(icon=make_icon("refresh", width=3.4),
                                       toolTip="Qurilmalar ro'yxatini yangilash va tarmoqdan "
                                               "(Android TV / telefon) qidirish")
        self.refresh_btn.setFixedWidth(34)
        self.refresh_btn.clicked.connect(self._refresh_and_discover)
        self.tv_btn = QPushButton(" TV qidirish", icon=make_icon("tv", width=3.4),
                                  toolTip="Tarmoqdagi televizorlarni qidirish (ADB yoqilmagan bo'lsa ham "
                                          "topadi va nima qilish kerakligini ko'rsatadi)")
        self.tv_btn.clicked.connect(self.open_tv_search)
        self.wifi_btn = QToolButton(text="Wi-Fi ▾", objectName="Chip",
                                    toolTip="Qo'lda tarmoq orqali ulanish — telefon yoki Android TV "
                                            "(IP manzil, kod bilan juftlash, USB → Wi-Fi, avtomatik topish)")
        self.wifi_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.wifi_btn.setMenu(self._build_wifi_menu())
        self.connect_btn = QPushButton("Ulanish", objectName="Accent")
        self.connect_btn.clicked.connect(self.toggle_connection)
        for w in (self.device_combo, self.refresh_btn, self.tv_btn, self.wifi_btn, self.connect_btn):
            row1.addWidget(w)
        v.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        self.size_combo, self.bitrate_combo, self.fps_combo = (self._combo(SIZES), self._combo(BITRATES),
                                                                self._combo(FPS))
        hint = "\nUlanib turganda o'zgartirsangiz, avtomatik qayta ulanadi"
        wifi_hint = (f"\nWi-Fi'da avtomatik tez rejim: ≤ {WIFI_MAX_SIZE} px, ≤ {WIFI_MAX_BITRATE // 1_000_000} Mb/s, "
                     f"≤ {WIFI_MAX_FPS} fps (USB'da — tanlanganidek)")
        self.size_combo.setToolTip("Maksimal o'lcham (kichikroq = tezroq)" + hint + wifi_hint)
        self.bitrate_combo.setToolTip("Video bitreyti (kattaroq = sifatliroq)" + hint + wifi_hint)
        self.fps_combo.setToolTip("Maksimal kadr tezligi" + hint + wifi_hint)
        for c in (self.size_combo, self.bitrate_combo, self.fps_combo):
            c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(5)
            row2.addWidget(c, 1)
        row2.addSpacing(4)
        self.audio_cb = self._chip("Ovoz", "Telefon ovozini kompyuterda chalish (Android 11+)" + hint)
        self.touches_cb = self._chip("Bosish", "Telefonda bosilgan joylarni nuqta bilan ko'rsatish" + hint)
        self.clip_cb = self._chip("Bufer", "Kompyuter va telefon almashuv buferi (clipboard) avtomatik "
                                           "sinxronlanadi: birida nusxalangani ikkinchisida joylanadi")
        for chip in (self.audio_cb, self.touches_cb, self.clip_cb):
            row2.addWidget(chip)
        v.addLayout(row2)

        self.error_label = QLabel("", objectName="Error", wordWrap=True)
        self.error_label.hide()
        v.addWidget(self.error_label)
        return panel

    @staticmethod
    def _chip(text: str, tip: str) -> QToolButton:
        """Yoqib-o'chiriladigan kichik tugma (checkbox o'rniga — kamroq joy oladi)."""
        b = QToolButton(text=text, objectName="Chip", toolTip=tip, checkable=True)
        b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        return b

    def _build_wifi_menu(self) -> QMenu:
        menu = QMenu(self)
        box = QWidget(objectName="WifiBox")
        grid = QGridLayout(box)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(8)

        # 1-qator: IP manzil bo'yicha ulanish (telefon yoki TV)
        grid.addWidget(QLabel("Ulash:"), 0, 0)
        self.wifi_edit = QLineEdit(placeholderText="192.168.1.20:5555")
        self.wifi_edit.setMinimumWidth(170)
        self.wifi_edit.returnPressed.connect(self.connect_wifi)
        grid.addWidget(self.wifi_edit, 0, 1, 1, 2)
        connect = QPushButton("Ulash", toolTip="adb connect <manzil> — port yozilmasa 5555")
        connect.clicked.connect(self.connect_wifi)
        grid.addWidget(connect, 0, 3)
        self.usb_wifi_btn = QPushButton("USB → Wi-Fi",
                                        toolTip="USB'dagi qurilmada tarmoq ADB'sini yoqib, unga ulanadi")
        self.usb_wifi_btn.clicked.connect(self.enable_wifi)
        grid.addWidget(self.usb_wifi_btn, 0, 4)

        # 2-qator: Android 11+ «Simsiz nosozliklarni tuzatish» — kod bilan juftlash (USB'siz)
        grid.addWidget(QLabel("Juftlash:"), 1, 0)
        self.pair_edit = QLineEdit(placeholderText="192.168.1.20:37123",
                                   toolTip="Qurilmadagi «Qurilmani kod bilan juftlash» oynasidagi IP:port")
        self.pair_edit.setMinimumWidth(150)
        grid.addWidget(self.pair_edit, 1, 1)
        self.pair_code_edit = QLineEdit(placeholderText="kod", maxLength=6,
                                        toolTip="6 xonali juftlash kodi")
        self.pair_code_edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}")))
        self.pair_code_edit.setFixedWidth(70)
        self.pair_code_edit.returnPressed.connect(self.pair_wifi)
        grid.addWidget(self.pair_code_edit, 1, 2)
        pair = QPushButton("Juftlash", toolTip="adb pair <IP:port> <kod> — Android 11+")
        pair.clicked.connect(self.pair_wifi)
        grid.addWidget(pair, 1, 3, 1, 2)

        # 3-qator: avtomatik topish
        self.discover_cb = QCheckBox("Tarmoqdan avtomatik topish (Android TV / telefon)",
                                     toolTip="Dastur ochilganda va har 30 soniyada (ulanmagan paytda) mahalliy "
                                             "tarmoqdan ADB yoqilgan qurilmalarni qidiradi va ularga ulanadi:\n"
                                             "• mDNS (Android 11+ «Simsiz nosozliklarni tuzatish»)\n"
                                             "• 5555-port (TV'dagi «USB debugging» / «Tarmoq orqali "
                                             "nosozliklarni tuzatish»)")
        self.discover_cb.toggled.connect(self._on_discover_toggled)
        grid.addWidget(self.discover_cb, 2, 0, 1, 3)
        find = QPushButton("Hozir qidirish", toolTip="Tarmoqdan darhol qidirish (⟳ tugmasi ham shunday)")
        find.clicked.connect(lambda: (self.wifi_menu.hide(), self.discover_devices(manual=True)))
        grid.addWidget(find, 2, 3, 1, 2)

        # 4-qator: QR / kod bilan juftlash oynasi va barcha portlarni tekshirish
        qr_pair = QPushButton("QR / kod bilan juftlash...",
                              toolTip="Android 11+ «Simsiz nosozliklarni tuzatish»: telefon QR kodni skanerlaydi "
                                      "yoki 6 xonali kodni yozasiz — port o'zi topiladi")
        qr_pair.clicked.connect(lambda: (self.wifi_menu.hide(), self.open_pair_dialog()))
        grid.addWidget(qr_pair, 3, 0, 1, 2)
        deep = QPushButton("Barcha portlarni tekshirish",
                           toolTip="Telefon bitta Wi-Fi'da, lekin topilmasa: tarmoqdagi tirik qurilmalarning "
                                   "BARCHA portlarida (1–65535) ADB qidiriladi — 30–60 soniya.\n"
                                   "Yopiq portga javob bermaydigan qurilmalar (Windows kompyuterlari) o'tkazib "
                                   "yuboriladi.")
        deep.clicked.connect(lambda: (self.wifi_menu.hide(), self.discover_devices(manual=True, deep=True)))
        grid.addWidget(deep, 3, 2, 1, 3)

        hint = QLabel(
            "<b>Android TV'ni ulash:</b><br>"
            "1. TV: Sozlamalar → Qurilma sozlamalari → Haqida → «Build» ni 7 marta bosing.<br>"
            "2. «Dasturchilar uchun» → <b>USB debugging</b> (yoki «Tarmoq orqali nosozliklarni tuzatish») "
            "ni yoqing.<br>"
            "3. TV kompyuter bilan bitta tarmoqda bo'lsa, dastur uni <b>o'zi topadi</b> (yoki «TV qidirish») — TV'da chiqqan "
            "ruxsat oynasini pult bilan tasdiqlang. Topilmasa, TV IP manzilini (Sozlamalar → Tarmoq) "
            "«Ulash» qatoriga yozing.<br>"
            "<b>Telefon (Android 11+, masalan Xiaomi) USB'siz:</b> «Simsiz nosozliklarni tuzatish» ni yoqing — "
            "dastur uni o'zi topadi va <b>«QR / kod bilan juftlash»</b> oynasini ochadi (bir marta).",
            objectName="Muted", wordWrap=True)
        hint.setTextFormat(Qt.TextFormat.RichText)
        hint.setMinimumWidth(480)
        grid.addWidget(hint, 4, 0, 1, 5)

        action = QWidgetAction(menu)
        action.setDefaultWidget(box)
        menu.addAction(action)
        menu.aboutToShow.connect(lambda: QTimer.singleShot(0, self.wifi_edit.setFocus))
        self.wifi_menu = menu
        return menu

    @staticmethod
    def _combo(items) -> QComboBox:
        c = QComboBox()
        for label, value in items:
            c.addItem(label, value)
        return c

    def _build_sidebar(self) -> QFrame:
        bar = QFrame(objectName="Sidebar")
        bar.setFixedWidth(SIDEBAR_WIDTH)
        outer = QVBoxLayout(bar)
        outer.setContentsMargins(0, 0, 0, 0)
        # Tugmalar aylantiriladigan maydonda — oyna past bo'lsa ham (masalan, gorizontal telefon)
        # oyna balandligi yon panelga bog'lanib qolmaydi; g'ildirak bilan aylantiriladi.
        scroll = QScrollArea(objectName="SidebarScroll", widgetResizable=True,
                             frameShape=QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setObjectName("SidebarViewport")
        inner = QWidget(objectName="SidebarInner")
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        v = QVBoxLayout(inner)
        v.setContentsMargins(10, 12, 10, 12)
        v.setSpacing(8)

        def button(kind: str, tip: str, slot, checkable=False) -> QToolButton:
            b = QToolButton(objectName="SideButton", toolTip=tip, checkable=checkable)
            b.setIcon(make_icon(kind))
            b.setIconSize(QSize(26, 26))
            if slot:
                b.clicked.connect(slot)
            v.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
            return b

        def separator() -> None:
            line = QFrame(objectName="SideSep")
            line.setFixedHeight(1)
            v.addWidget(line)

        self.hide_btn = button("collapse", "Yon panelni yashirish (F10)", self.toggle_sidebar)
        self.panel_btn = button("panel", "Ulanish va sozlamalar paneli", self.toggle_panel, checkable=True)
        separator()
        self.screen_btn = None
        self.control_buttons = [       # navigatsiya
            button("back", "Orqaga (o'ng tugma / Esc)", self.action_back),
            button("home", "Bosh ekran (o'rta tugma)", lambda: self._press(cp.Keycode.HOME)),
            button("recent", "Oxirgi ilovalar", lambda: self._press(cp.Keycode.APP_SWITCH)),
        ]
        separator()                    # ovoz
        self.control_buttons += [
            button("vol_up", "Ovozni balandlatish", lambda: self._press(cp.Keycode.VOLUME_UP)),
            button("vol_down", "Ovozni pasaytirish", lambda: self._press(cp.Keycode.VOLUME_DOWN)),
        ]
        separator()                    # qurilma
        self.screen_btn = button("screen_on", "Telefon ekranini o'chirish (uzatish davom etadi)",
                                 self.toggle_display_power, checkable=True)
        self.unlock_btn = button("unlock", "Qulfni PIN bilan ochish", self.unlock_phone)
        separator()                    # asboblar
        self.shot_btn = button("screenshot", "Skrinshot (kompyuterga saqlash)", self.take_screenshot)
        self.logcat_btn = button("logcat", "Logcat oynasi (jonli loglar, crash/ANR)", self.toggle_logcat)
        self.record_btn = button("record", "Makro yozish: boshlash / to'xtatish", self.toggle_record,
                                 checkable=True)
        self.record_btn.setProperty("role", "record")      # yozilayotganda qizil
        self.control_buttons += [self.screen_btn, self.unlock_btn, self.shot_btn, self.logcat_btn,
                                 self.record_btn]

        self.more_btn = button("more", "Boshqa amallar", None)
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_btn.setMenu(self._build_menu())
        v.addStretch(1)
        self.power_btn = button("power", "Quvvat tugmasi", lambda: self._press(cp.Keycode.POWER))
        self.control_buttons.append(self.power_btn)
        return bar

    def _build_menu(self) -> QMenu:
        m = QMenu(self)

        def act(text, slot, checkable=False, shortcut=None, needs_device=True) -> QAction:
            a = QAction(text, self, checkable=checkable)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
                a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
                self.addAction(a)       # menyu yopiq bo'lsa ham qisqa tugma ishlasin
            m.addAction(a)
            if needs_device:
                self.device_actions.append(a)
            return a

        self.device_actions: list[QAction] = []
        self.act_app = act("Ilovani ochish...", self.launch_app)
        self.act_unlock = act("Qulfni ochish (PIN kiritish)...", lambda: self.unlock_phone(ask=True))
        self.act_forget_pin = act("Saqlangan PIN'ni o'chirish", self.forget_pin)
        self.act_play = act("Makroni ijro etish...", self.play_macro)
        self.act_stop_macro = act("Makro ijrosini to'xtatish", self.stop_macro)
        m.addSeparator()
        self.act_rotate = act("Ekranni burish", lambda: self._send(cp.simple(cp.MsgType.ROTATE_DEVICE)))
        self.act_fit = act("Oynani videoga moslash", lambda: self._fit_window(*self.video_size))
        self.act_remote = act("TV pulti", self.toggle_tv_remote, checkable=True, shortcut="F9")
        self.act_mute = act("Kompyuterda ovozni o'chirish", self.toggle_mute, checkable=True)
        m.addSeparator()
        self.act_full = act("To'liq ekran", self.toggle_fullscreen, checkable=True, shortcut="F11",
                            needs_device=False)
        self.act_top = act("Har doim ustida", self.toggle_on_top, checkable=True, needs_device=False)
        self.act_sidebar = act("Yon panelni yashirish", self.toggle_sidebar, shortcut="F10",
                               needs_device=False)
        m.addSeparator()
        self.act_new = act("Yangi oyna (boshqa telefon)", self.open_new_window, needs_device=False)
        return m

    # ============================================================ yordamchilar
    def run_task(self, fn: Callable, *args, on_done: Callable | None = None,
                 on_fail: Callable[[str], None] | None = None) -> None:
        task = Task(fn, *args)
        self._tasks.add(task)

        def finished(handler, value):
            self._tasks.discard(task)
            if handler and not self._closing:
                handler(value)

        task.signals.done.connect(lambda r: finished(on_done, r))
        task.signals.failed.connect(lambda m: finished(on_fail or self.show_error, m))
        self.pool.start(task)

    def _later(self, ms: int, fn: Callable) -> None:
        """QTimer.singleShot — lekin oyna yopilgan bo'lsa chaqirilmaydi."""
        QTimer.singleShot(ms, lambda: None if self._closing else fn())

    def show_status(self, text: str, timeout_ms: int = 0) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)
        if timeout_ms:
            self._later(timeout_ms, lambda t=text: self.status_label.text() == t and
                        self.status_label.setText("Ulangan" if self.session else "Tayyor"))

    def show_error(self, text: str) -> None:
        self.status_label.setText("Xato: " + text.splitlines()[0][:120])
        self.error_label.setText(text)
        self.error_label.setVisible(bool(text))

    def _latest_frame(self):
        return self.decoder.latest_frame() if self.decoder else None

    @staticmethod
    def _restyle(widget: QWidget, name: str) -> None:
        widget.setObjectName(name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _device_name(self) -> str:
        return (self.session.device_name or self.session.serial) if self.session else ""

    @staticmethod
    def _idle_info() -> str:
        """Ulanmagan paytda holat qatorining o'ng tomoni: versiya va chizish usuli."""
        render = "OpenGL" if USING_OPENGL else "Raster"
        version = QGuiApplication.applicationVersion()
        return f"v{version} · {render}" if version else render

    @staticmethod
    def _short_name(dev: Device) -> str:
        return dev.model.replace("_", " ") or dev.serial

    def _set_dot(self, state: str) -> None:
        if self.status_dot.property("state") != state:
            self.status_dot.setProperty("state", state)
            self._restyle(self.status_dot, "StatusDot")

    def _update_empty_state(self) -> None:
        """Video yo'q paytdagi ekran va holat nuqtasini joriy vaziyatga moslaydi."""
        if self._closing:
            return
        serial = self.device_combo.currentData()
        dev = self.devices.get(serial) if serial else None
        if self.session:
            name = self._device_name()
            state = EmptyState("Video kutilmoqda…", f"{name} — birinchi kadr kelishi bilan ko'rinadi", "busy")
            dot = "on"
        elif self.connecting:
            state = EmptyState("Ulanmoqda…", f"{self._short_name(dev)} — scrcpy-server ishga tushirilmoqda"
                               if dev else "", "busy")
            dot = "busy"
        elif self._last_error:
            title, msg = self._last_error
            ready = dev is not None and dev.ready and ACTIVE.get(dev.serial) in (None, self)
            state = EmptyState(title, msg.splitlines()[0][:180] if msg else "", "error",
                               action="Qayta ulanish" if ready else "",
                               hints=() if ready else HINTS_SETUP)
            dot = "error"
        elif serial and str(serial).startswith(PAIR_PREFIX):
            addr = str(serial)[len(PAIR_PREFIX):]
            state = EmptyState("Telefon topildi — juftlash kerak",
                               f"{addr.rsplit(':', 1)[0]} da «Simsiz nosozliklarni tuzatish» yoqilgan, lekin bu "
                               "kompyuter u bilan hali juftlanmagan", "wait", action="Juftlash",
                               hints=("Bir marta: QR kodni telefon bilan skanerlang yoki 6 xonali kodni yozing",
                                      "Keyingi safar o'zi ulanadi"))
            dot = "busy"
        elif dev is None:
            state = EmptyState("Qurilma topilmadi",
                               "Telefonni USB kabel bilan ulang yoki u bilan bitta Wi-Fi tarmog'ida bo'ling",
                               "idle", hints=HINTS_SETUP)
            dot = "off"
        elif dev.state == "unauthorized":
            state = EmptyState("Ruxsat kutilmoqda",
                               "Telefon ekranidagi «USB debugging'ga ruxsat berasizmi?» oynasida "
                               "«Ruxsat berish» ni bosing", "wait")
            dot = "busy"
        elif not dev.ready:
            state = EmptyState(f"Qurilma holati: {dev.state}",
                               "Kabelni qayta ulang yoki telefonda USB debugging'ni o'chirib-yoqing", "wait")
            dot = "off"
        elif ACTIVE.get(dev.serial) not in (None, self):
            state = EmptyState("Boshqa oynada ochiq", f"{self._short_name(dev)} boshqa oynada ko'rsatilmoqda — "
                               "ro'yxatdan boshqa qurilmani tanlang", "idle")
            dot = "off"
        else:
            kind = "Android TV" if TV_KIND.get(dev.serial) else ("Wi-Fi" if dev.is_wifi else "USB")
            via = f"{kind} · {dev.serial}" if dev.is_wifi else f"{kind} orqali ulangan"
            state = EmptyState(self._short_name(dev), f"{via} — tayyor", "ready", action="Ulanish",
                               hints=HINTS_READY)
            dot = "off"
        self.video.set_empty_state(state)
        self._set_dot(dot)

    def _on_device_selected(self, _index: int) -> None:
        """Foydalanuvchi ro'yxatdan boshqa qurilmani tanladi — eski xato endi tegishli emas."""
        self._last_error = None
        serial = self.device_combo.currentData()
        self.device_combo.setToolTip(f"Qurilma: {serial}" if serial else "Qurilma")
        if not self.session:
            self._update_empty_state()

    def _on_empty_action(self) -> None:
        if not self.session and not self.connecting:
            self.toggle_connection()

    # ------------------------------------------------------------ juftlash (Simsiz nosozliklarni tuzatish)
    def open_pair_dialog(self, addr: str = "") -> None:
        if self.pair_dialog is not None and self.pair_dialog.isVisible():
            self.pair_dialog.raise_()
            self.pair_dialog.activateWindow()
            return
        self.pair_dialog = PairDialog(self.adb, self.run_task, addr, self)
        self.pair_dialog.paired.connect(self._on_paired_connected)
        self.pair_dialog.show()

    def _on_paired_connected(self, address: str) -> None:
        ip = address.rsplit(":", 1)[0]
        PAIRABLE[:] = [a for a in PAIRABLE if a.rsplit(":", 1)[0] != ip]
        self._open_device(address)          # ro'yxatda paydo bo'lishi bilan ko'rsatish o'zi boshlanadi

    # ============================================================ qurilmalar
    def refresh_devices(self, force: bool = False) -> None:
        if self._closing or self.refreshing or self.connecting or (self.session and not force):
            return
        self.refreshing = True

        def done(devs):
            self.refreshing = False
            self._fill_devices(devs)

        def fail(msg):
            self.refreshing = False
            self.show_status("adb: " + msg)

        self.run_task(self.adb.devices, on_done=done, on_fail=fail)

    def _fill_devices(self, devs: list[Device]) -> None:
        current = self.device_combo.currentData() or self.args.serial
        self.devices = {d.serial: d for d in devs}
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for d in devs:
            owner = ACTIVE.get(d.serial)
            busy = "  (boshqa oynada)" if owner is not None and owner is not self else ""
            state = "" if d.ready else f" — {d.state}"
            kind = "tv" if TV_KIND.get(d.serial) else ("wifi" if d.is_wifi else "usb")
            self.device_combo.addItem(make_icon(kind, "#9aa4b2", width=3.4),
                                      self._short_name(d) + state + busy, d.serial)
        dev_ips = {d.serial.rsplit(":", 1)[0] for d in devs if d.is_wifi}
        PAIRABLE[:] = [a for a in PAIRABLE if a.rsplit(":", 1)[0] not in dev_ips]   # juftlanib ulangan
        for addr in PAIRABLE:
            self.device_combo.addItem(make_icon("wifi", "#f59e0b", width=3.4),
                                      f"{addr.rsplit(':', 1)[0]} — juftlash kerak", PAIR_PREFIX + addr)
        if not devs and not PAIRABLE:
            self.device_combo.addItem("Qurilma topilmadi", None)
        idx = self.device_combo.findData(current) if current else -1
        if idx < 0:
            free = [i for i, d in enumerate(devs) if d.ready and ACTIVE.get(d.serial) in (None, self)]
            idx = free[0] if free else (len(devs) if PAIRABLE else 0)   # tayyor yo'q — juftlash elementi
        if self.device_combo.itemData(idx) != current:
            self._last_error = None             # boshqa qurilma tanlandi — eski xato tegishli emas
        self.device_combo.setCurrentIndex(idx)
        self.device_combo.blockSignals(False)
        serial = self.device_combo.currentData()
        self.device_combo.setToolTip(f"Qurilma: {serial}" if serial else "Qurilma")
        if not self.session:
            self.connect_btn.setEnabled(any(d.ready for d in devs) or bool(PAIRABLE))
            if not self.connecting:
                self._update_empty_state()
        pend = self._pending_serial
        if pend and pend in self.devices and not self.session and not self.connecting:
            i = self.device_combo.findData(pend)
            if i >= 0:
                self.device_combo.setCurrentIndex(i)
            if self.devices[pend].ready:          # TV'da ruxsat berildi — ko'rsatishni boshlaymiz
                self._pending_serial = None
                self.toggle_connection()
        if self.auto_connect and not self.session and any(d.ready for d in devs):
            self.auto_connect = False
            self.toggle_connection()
        self._probe_kinds(devs)
        sig = tuple(sorted((d.serial, d.state) for d in devs))
        if sig != self._dev_sig:                  # holat o'zgargandagina «TV qidirish» ro'yxatini yangilaymiz
            self._dev_sig = sig
            if self.tv_dialog is not None and self.tv_dialog.isVisible() and not self.tv_dialog.searching:
                self.tv_dialog.render()

    # ------------------------------------------------------------ qurilma turi (TV / telefon)
    def _probe_kinds(self, devs: list[Device]) -> None:
        """Ro'yxatdagi tayyor qurilmalar TV ekanini fonda aniqlaydi (har biri uchun bir marta)."""
        for d in devs:
            if d.ready and d.serial not in TV_KIND and d.serial not in TV_PENDING:
                TV_PENDING.add(d.serial)
                self.run_task(self.adb.is_tv, d.serial,
                              on_done=lambda tv, s=d.serial: self._on_kind_probed(s, tv),
                              on_fail=lambda _m, s=d.serial: TV_PENDING.discard(s))

    def _on_kind_probed(self, serial: str, tv: Optional[bool]) -> None:
        TV_PENDING.discard(serial)
        if tv is None:                      # aniqlab bo'lmadi — keyingi yangilanishda qayta urinamiz
            return
        TV_KIND[serial] = tv
        if tv and not self.session and serial in self.devices:
            self._fill_devices(list(self.devices.values()))   # ro'yxatda 📺 belgisi chiqsin

    # ------------------------------------------------------------ tarmoqdan avtomatik topish
    def _refresh_and_discover(self) -> None:
        self.refresh_devices(force=True)
        self.discover_devices(manual=True)

    def _on_discover_toggled(self, on: bool) -> None:
        self._save_settings()
        if on:
            self.discover_devices(manual=True)

    def discover_devices(self, manual: bool = False, deep: bool = False) -> None:
        """Mahalliy tarmoqdan ADB yoqilgan TV/telefonlarni qidiradi va yangilariga ulanadi (fonda).
        deep=True — tirik qurilmalarning barcha portlari ham tekshiriladi (30–60 s)."""
        if self._closing:
            return
        if DISCOVERY["busy"]:
            if manual:
                self.show_status("🔎 Tarmoqdan qidiruv davom etmoqda — tugashini kuting...", 4000)
            return
        if not manual and (not self.discover_cb.isChecked() or self.session or self.connecting):
            return
        DISCOVERY["busy"] = True
        if deep:
            self.show_status("🔎 Barcha portlar tekshirilmoqda (30–60 soniya)...")
        elif manual:
            self.show_status("🔎 Tarmoqdan Android TV / telefon qidirilmoqda...")
        fallback_known = set(self.devices)
        adb = self.adb
        progress = self.discover_progress.emit if (manual or deep) else None

        def work() -> discovery.DiscoveryResult:
            try:
                try:
                    known = {d.serial for d in adb.devices()}   # eng so'nggi ro'yxat
                except AdbError:
                    known = fallback_known
                return discovery.find_and_connect(adb, known, ATTEMPTED, force=manual, deep=deep,
                                                  progress=progress)
            finally:
                DISCOVERY["busy"] = False

        self.run_task(work, on_done=lambda res: self._on_discovered(res, manual),
                      on_fail=lambda msg: manual and self.show_error(f"Tarmoqdan qidirib bo'lmadi: {msg}"))

    def _on_discovered(self, res: discovery.DiscoveryResult, manual: bool) -> None:
        new_pairable = [a for a in res.need_pairing if a not in PAIRABLE]
        for addr in res.need_pairing:
            ip = addr.rsplit(":", 1)[0]
            PAIRABLE[:] = [a for a in PAIRABLE if a.rsplit(":", 1)[0] != ip] + [addr]   # port o'zgargan bo'lsa
        if res.need_pairing:
            self._fill_devices(list(self.devices.values()))    # ro'yxatda «juftlash kerak» elementi
        if res.connected or res.unauthorized:
            self.refresh_devices(force=True)
        if res.need_pairing and not (res.connected or res.unauthorized):
            ips = ", ".join(a.rsplit(":", 1)[0] for a in res.need_pairing)
            self.show_status(f"📱 Topildi: {ips} — «Simsiz nosozliklarni tuzatish» yoqilgan, bir marta juftlash "
                             "kerak (QR yoki 6 xonali kod)", 20000)
            if manual or new_pairable:          # o'zi so'radi yoki yangi telefon — juftlash oynasini ochamiz
                self.open_pair_dialog(res.need_pairing[0])
            return
        if res.unauthorized:
            self.show_status(f"📺 Topildi: {', '.join(res.unauthorized)} — qurilma ekranidagi «Nosozliklarni "
                             "tuzatishga ruxsat berish» oynasini pult bilan tasdiqlang", 20000)
        elif res.connected:
            self.show_status(f"📺 Tarmoqda topildi va ulandi: {', '.join(res.connected)}", 8000)
        elif manual:
            nets = ", ".join(res.networks) or "mahalliy tarmoq topilmadi"
            msg = f"Tarmoqda yangi qurilma topilmadi ({nets}, {res.scanned} ta manzil tekshirildi)."
            if res.deep is not None:
                d = res.deep
                msg = (f"Barcha portlar tekshirildi: {len(d.scanned_hosts)} ta qurilma × 65 535 port "
                       f"({d.seconds:.0f} s), {len(d.skipped_hosts)} tasi yopiq portga javob bermaydi "
                       "(Windows / uxlab yotgan qurilma) — yangi ADB topilmadi.")
            if res.failed:
                msg += " Ulanib bo'lmadi: " + "; ".join(f"{a}: {e[:60]}" for a, e in res.failed.items())
            else:
                msg += (" Telefonda «Simsiz nosozliklarni tuzatish» yoqilganmi? Yoki USB orqali ulab «USB → Wi-Fi» "
                        "bosing. TV'da — «USB debugging» / «Tarmoq orqali nosozliklarni tuzatish».")
            self.show_status(msg, 20000)

    def connect_wifi(self) -> None:
        self.wifi_menu.hide()
        addr = self.wifi_edit.text().strip()
        if not addr:
            return self.show_error("Wi-Fi manzilini kiriting, masalan 192.168.1.20:5555")
        self.show_status(f"{addr} ga ulanmoqda...")
        self.run_task(self.adb.connect_wifi, addr, on_done=self._on_wifi_connected)

    def enable_wifi(self) -> None:
        self.wifi_menu.hide()
        dev = self.devices.get(self.device_combo.currentData())
        if not dev or dev.is_wifi or not dev.ready:
            return self.show_error("Avval telefonni USB orqali ulang va ro'yxatdan tanlang")
        self.show_status("Wi-Fi ADB yoqilmoqda...")
        self.run_task(self.adb.enable_wifi, dev.serial, on_done=self._on_wifi_connected)

    def _on_wifi_connected(self, address: str) -> None:
        self.wifi_edit.setText(address)
        self.settings.setValue("wifi", address)
        self.error_label.hide()
        self.show_status(f"Wi-Fi orqali ulandi: {address}", 5000)
        self.args.serial = address
        self.refresh_devices(force=True)

    # ------------------------------------------------------------ «📺 TV qidirish»
    def open_tv_search(self) -> None:
        if self.tv_dialog is None:
            self.tv_dialog = TvSearchDialog(self.run_task, lambda: dict(self.devices), TV_KIND, self,
                                            active=lambda: set(ACTIVE))
            self.tv_dialog.connect_requested.connect(self._connect_from_search)
            self.tv_dialog.deep_requested.connect(lambda: self.discover_devices(manual=True, deep=True))
        self.tv_dialog.show()
        self.tv_dialog.raise_()
        self.tv_dialog.activateWindow()
        self.tv_dialog.search()

    def _bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _showing_window(self, addr: str) -> Optional["MainWindow"]:
        """Shu qurilmani (yoki shu IP'dagi qurilmani) ko'rsatayotgan oyna."""
        host = addr.rsplit(":", 1)[0]
        return ACTIVE.get(addr) or next((w for s, w in ACTIVE.items() if s.rsplit(":", 1)[0] == host), None)

    def _connect_from_search(self, addr: str) -> None:
        owner = self._showing_window(addr)
        if owner is not None:                   # allaqachon ko'rsatilmoqda — o'sha oynani oldinga chiqaramiz
            owner._bring_to_front()
            owner.show_status("▶ Bu qurilma shu oynada ko'rsatilmoqda", 5000)
            return
        self._bring_to_front()
        self.show_status(f"{addr} ga ulanmoqda...")

        def failed(msg: str) -> None:
            if "ruxsat" not in msg and not addr.endswith(":5555"):
                # Simsiz nosozliklarni tuzatish porti: kompyuter hali juftlanmagan — juftlash oynasi
                self.show_status(f"📱 {addr} — bir marta juftlash kerak", 10000)
                self.open_pair_dialog(addr)
                return
            self.show_error(msg)
            if "ruxsat" in msg:                 # TV'da tasdiqlanishi bilan o'zi ulanadi
                self._pending_serial = addr
                self.refresh_devices(force=True)
                msg += " Tasdiqlanishi bilan ko'rsatish o'zi boshlanadi."
            if self.tv_dialog is not None:
                self.tv_dialog.show_problem(msg)

        self.run_task(self.adb.connect_wifi, addr, on_done=self._open_device, on_fail=failed)

    def _open_device(self, addr: str) -> None:
        self._on_wifi_connected(addr)
        owner = self._showing_window(addr)
        if owner is not None:
            owner._bring_to_front()
            owner.show_status("▶ Bu qurilma shu oynada ko'rsatilmoqda", 5000)
            return
        if self.session or self.connecting:     # bu oynada boshqa qurilma — TV yangi oynada ochiladi
            args = argparse.Namespace(**vars(self.args))
            args.serial, args.connect = addr, False
            win = MainWindow(self.adb, args)
            win._pending_serial = addr
            win.move(self.x() + 48, self.y() + 48)
            win.show()
            return
        self._pending_serial = addr
        self.refresh_devices(force=True)

    def pair_wifi(self) -> None:
        addr = self.pair_edit.text().strip()
        code = self.pair_code_edit.text().strip()
        if not addr or not code:
            return self.show_error("Juftlash uchun qurilmadagi IP:port va 6 xonali kodni kiriting")
        self.wifi_menu.hide()
        self.show_status(f"{addr} bilan juftlanmoqda...")
        self.run_task(self.adb.pair, addr, code, on_done=lambda _out, a=addr: self._on_paired(a))

    def _on_paired(self, pair_addr: str) -> None:
        self.pair_code_edit.clear()      # kod bir martalik
        self.error_label.hide()
        host = pair_addr.rsplit(":", 1)[0]
        if not self.wifi_edit.text().startswith(host + ":"):
            self.wifi_edit.setText(host + ":")
        self.show_status("Juftlandi ✓ Endi qurilmadagi «IP manzil va port» ni «Ulash» qatoriga yozib "
                         "«Ulash» bosing (juftlash porti boshqa)", 15000)
        self.refresh_devices(force=True)  # adb ba'zan o'zi ulanadi (mDNS)

    # ============================================================ ulanish
    def toggle_connection(self) -> None:
        if self.session:
            self.disconnect_device("Uzildi")
            return
        if self.connecting:
            return
        self._pending_serial = None             # foydalanuvchi o'zi tanladi
        serial = self.device_combo.currentData()
        if serial and str(serial).startswith(PAIR_PREFIX):  # topilgan, lekin juftlanmagan telefon
            return self.open_pair_dialog(str(serial)[len(PAIR_PREFIX):])
        dev = self.devices.get(serial)
        if not serial or not dev:
            return self.show_error("Qurilma tanlanmagan")
        if not dev.ready:
            hint = " — telefonda «USB debugging'ga ruxsat berish» oynasini tasdiqlang" \
                if dev.state == "unauthorized" else ""
            return self.show_error(f"Qurilma holati: {dev.state}{hint}")
        owner = ACTIVE.get(serial)
        if owner is not None and owner is not self:
            return self.show_error("Bu qurilma boshqa oynada ochiq")

        size, rate, fps = (self.size_combo.currentData(), self.bitrate_combo.currentData(),
                           self.fps_combo.currentData())
        self._fast_wifi_active, self._profile_note = False, ""
        if dev.is_wifi:                     # Wi-Fi'da doim avtomatik tez rejim (o'lchov: 418 → 185 ms)
            fast = wifi_profile(size, rate, fps)
            if fast != (size, rate, fps):
                self._fast_wifi_active = True
                size, rate, fps = fast
                self._profile_note = f"⚡ Wi-Fi tez rejim: {size} px, {rate // 1_000_000} Mb/s, {fps} fps"
        config = StreamConfig(max_size=size, bit_rate=rate, max_fps=fps,
                              audio=self.audio_cb.isChecked(),
                              show_touches=self.touches_cb.isChecked())
        self._save_settings()
        self.connecting = True
        self._last_error = None
        self.error_label.hide()
        self.connect_btn.setEnabled(False)
        self.connect_btn.setText("Ulanmoqda...")
        self._update_empty_state()
        self.show_status(f"{dev.label} ga ulanmoqda...")
        session = ScrcpySession(self.adb, serial, config)
        self.run_task(session.start, on_done=lambda _: self._on_connected(session),
                      on_fail=self._on_connect_failed)

    def _on_connected(self, session: ScrcpySession) -> None:
        self.connecting = False
        self.session = session
        ACTIVE[session.serial] = self
        self.control = cp.ControlChannel(
            session.control_sock,
            on_closed=lambda: self.connection_lost.emit("Boshqaruv kanali uzildi"),
            on_clipboard=self.clipboard_received.emit)
        dev = self.devices.get(session.serial)
        smooth = bool(dev is not None and dev.is_wifi)      # Wi-Fi: kadr tashlanmaydi, PTS bo'yicha tekis
        self.decoder = StreamDecoder(session.video_sock, smooth=smooth, stats_log=video_stats_path())
        self.decoder.frame_ready.connect(self.video.update)
        self.decoder.session_changed.connect(self._on_session_changed)
        self.decoder.stats.connect(self._on_stats)
        self.decoder.stream_error.connect(self._on_connection_lost)
        self.decoder.start()
        if session.audio_sock:
            self.audio = AudioPlayer(session.audio_sock, on_status=self.audio_status.emit)
            self.audio.muted = self.act_mute.isChecked()
            self.audio.start()

        self.display_on = True
        self._set_connected_ui(True)
        self._update_empty_state()
        if not self._reconnecting:          # sozlama almashtirilganda panel ochiq qolsin
            self.panel.hide()
        self._reconnecting = False
        self.panel_btn.setChecked(not self.panel.isHidden())
        name = self._device_name()
        self.setWindowTitle(f"myscrcpy — {name}")
        self.show_status(f"Ulandi: {name}")
        self.status_label.setToolTip(f"Ulandi: {name}\nSeriya: {session.serial}\n"
                                     f"scrcpy-server v{session.server_version}")
        self.video.setFocus()
        self._on_pc_clipboard()             # ulanish paytidagi kompyuter clipboard'i ham telefonga
        if dev is not None and dev.is_wifi:     # tezkor rejim haqida + telefon 2.4 GHz'dami
            if self._profile_note:
                self.show_status(f"Ulandi: {name}  ·  {self._profile_note}", 10000)
            self.run_task(self.adb.wifi_frequency, session.serial,
                          on_done=lambda f, s=session: self._on_wifi_band(s, f), on_fail=lambda _m: None)
        if TV_KIND.get(session.serial) is not None:
            self._on_device_kind(session, TV_KIND[session.serial])
        else:                               # Android TV'mi — fonda aniqlanadi (ulanishni sekinlashtirmaydi)
            self.run_task(self.adb.is_tv, session.serial,
                          on_done=lambda tv, s=session: self._on_device_kind(s, tv),
                          on_fail=lambda _m: None)
        if self._auto_unlock and self.pins.get(self._device_id()):
            self._later(1200, lambda: self.unlock_phone(auto=True))

    def _on_wifi_band(self, session: ScrcpySession, freq: Optional[int]) -> None:
        if session is not self.session or not freq or freq >= 3000 or session.serial in BAND_WARNED:
            return
        BAND_WARNED.add(session.serial)
        msg = (f"📶 Qurilma 2.4 GHz Wi-Fi'da ({freq} MHz) — sekinroq va kechikishi ko'p. Routeringizning 5 GHz "
               "tarmog'iga ulansangiz ancha tezlashadi.")
        if self._profile_note:
            msg = self._profile_note + "  ·  " + msg
        self.show_status(msg, 20000)

    def _on_device_kind(self, session: ScrcpySession, tv: Optional[bool]) -> None:
        if tv is not None:                  # None — aniqlab bo'lmadi, keshga yozilmaydi
            TV_KIND[session.serial] = tv
        if session is not self.session:     # bu orada uzilgan yoki boshqa qurilmaga ulangan
            return
        tv = bool(tv)
        self.is_tv = tv
        word = "TV" if tv else "Telefon"
        self.screen_btn.setToolTip(f"{word} ekranini o'chirish (uzatish davom etadi)")
        if not tv:
            return
        self.setWindowTitle(f"myscrcpy — {self._device_name()} [TV]")
        self._set_tv_remote(True, fit=True)
        self.show_status("📺 Android TV — pastda pult. Klaviatura: strelkalar, Enter = OK, Esc = Orqaga, "
                         "F9 = pultni yashirish", 10000)

    def _on_quality_changed(self, *_args) -> None:
        self._save_settings()
        if self.session and not self.connecting:
            self.quality_timer.start()      # bir nechta o'zgarishni bitta qayta ulanishga birlashtiradi

    def _apply_quality(self) -> None:
        if not self.session or self.connecting:
            return
        self._reconnecting = True
        self.disconnect_device("Sozlama o'zgardi — qayta ulanmoqda...")
        self.toggle_connection()

    def _on_connect_failed(self, msg: str) -> None:
        self.connecting = False
        self._reconnecting = False
        self._set_connected_ui(False)
        self.is_tv = False
        self._set_tv_remote(False)
        self._last_error = ("Ulanib bo'lmadi", msg)
        self._update_empty_state()
        self.show_error(msg)

    def _on_connection_lost(self, reason: str) -> None:
        if self.session:
            self.disconnect_device(reason)
            self._last_error = ("Aloqa uzildi", reason)
            self._update_empty_state()
            self.show_error(reason)

    def disconnect_device(self, reason: str = "Uzildi", blocking: bool = False) -> None:
        decoder, control, session, audio = self.decoder, self.control, self.session, self.audio
        self.decoder = self.control = self.session = self.audio = None
        if self.player:
            self.player.stop()
        if self.recorder.active:
            self.toggle_record()            # yozilganini saqlab qo'yamiz
        if session and ACTIVE.get(session.serial) is self:
            del ACTIVE[session.serial]
        if decoder:
            decoder.stop()
            decoder.wait(2000)
        if audio:
            audio.stop()
        if control:
            control.close()
        if session:
            if blocking:
                session.stop()
            else:
                self.run_task(session.stop, on_fail=lambda _m: None)
        self._set_connected_ui(False)
        if not self._reconnecting:          # sozlama almashtirilganda pult joyida qolsin
            self.is_tv = False
            self._set_tv_remote(False)
        self.setWindowTitle("myscrcpy")
        self._update_empty_state()
        self.info_label.setText(self._idle_info())
        self.info_label.setToolTip("")
        if not self.isFullScreen():
            self.panel.show()
        self.panel_btn.setChecked(not self.panel.isHidden())
        self.show_status(reason)
        self._later(300, lambda: self.refresh_devices(force=True))

    def _set_connected_ui(self, connected: bool) -> None:
        self.connect_btn.setText("Uzish" if connected else "Ulanish")
        self._restyle(self.connect_btn, "Danger" if connected else "Accent")
        self.connect_btn.setEnabled(connected or any(d.ready for d in self.devices.values()))
        for w in (self.device_combo, self.refresh_btn):   # sifat ro'yxatlari doim faol
            w.setEnabled(not connected)
        for b in self.control_buttons:
            b.setEnabled(connected)
        for a in self.device_actions:
            a.setEnabled(connected)
        self.act_stop_macro.setEnabled(bool(self.player))
        self.act_mute.setEnabled(connected and bool(self.audio))
        self.screen_btn.setChecked(False)
        self.screen_btn.setIcon(make_icon("screen_on"))
        self.record_btn.setChecked(self.recorder.active)
        self.panel_btn.setChecked(not self.panel.isHidden())

    def _on_session_changed(self, width: int, height: int) -> None:
        rotated = (width > height) != (self.video_size[0] > self.video_size[1])
        first = self.video_size == (0, 0)
        self.video_size = (width, height)
        if first or rotated:
            self._later(0, lambda: self._fit_window(width, height))

    def _fit_window(self, w: int, h: int) -> None:
        if not w or not h or self.isMaximized() or self.isFullScreen():
            return
        screen = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        chrome_w = self.width() - self.video.width()
        chrome_h = self.height() - self.video.height()
        scale = min((screen.height() * 0.92 - chrome_h) / h, (screen.width() * 0.92 - chrome_w) / w, 1.0)
        self.resize(int(w * scale) + chrome_w, int(h * scale) + chrome_h)

    def _on_stats(self, decoded: float, shown: float, dropped: int, buffer_ms: float = 0.0,
                  still: bool = False) -> None:
        w, h = self.video_size
        parts = [f"{w}×{h}", "ekran tinch" if still else f"{shown:.0f} fps"]
        if self._fast_wifi_active:
            parts.insert(0, "⚡Wi-Fi")
        if self.recorder.active:
            parts.append("● REC")
        self.info_label.setText(" · ".join(parts))
        audio = "yo'q"
        if self.audio:
            audio = "kompyuterda o'chirilgan" if self.audio.muted else "yoqilgan"
        smooth = self.decoder is not None and self.decoder.smooth
        mode = (f"Silliq ko'rsatish (Wi-Fi): har kadr telefondagi vaqti bo'yicha, bufer {buffer_ms:.0f} ms"
                if smooth else "Tez ko'rsatish (USB): eng so'nggi kadr darhol")
        still_note = ("\nTelefon ekrani o'zgarmayapti — yangi kadr yo'q (telefon har 100 ms'da bir xil "
                      "kadrni takrorlaydi). Qimirlatsangiz fps ko'rinadi.") if still else ""
        self.info_label.setToolTip(f"Video: {w}×{h}\nKo'rsatilgan: {shown:.0f} fps, "
                                   f"telefondan kelgan: {decoded:.0f} fps\nTashlangan kadrlar: {dropped}\n"
                                   f"{mode}\nOvoz: {audio}{still_note}\nJurnal: {video_stats_path()}")

    # ============================================================ boshqaruv
    def _send(self, data: bytes, record: bool = True) -> None:
        if not self.control:
            return
        if record and self.recorder.active:
            self.recorder.raw(data)
        self.control.send(data)

    def _press(self, keycode: int) -> None:
        self._send(cp.inject_keycode(cp.KeyAction.DOWN, keycode) + cp.inject_keycode(cp.KeyAction.UP, keycode))

    def action_back(self) -> None:
        # BACK_OR_SCREEN_ON: ekran o'chiq bo'lsa yoqadi, aks holda Orqaga
        self._send(cp.back_or_screen_on(cp.KeyAction.DOWN) + cp.back_or_screen_on(cp.KeyAction.UP))

    # ============================================================ TV pulti
    def _on_remote_key(self, keycode: int) -> None:
        if keycode == cp.Keycode.BACK:
            self.action_back()              # ekran o'chiq bo'lsa yoqadi
        else:
            self._press(keycode)
        self.video.setFocus()

    def toggle_tv_remote(self, on: bool) -> None:
        self._set_tv_remote(bool(on) and self.session is not None, fit=True)
        self.video.setFocus()

    def _set_tv_remote(self, visible: bool, fit: bool = False) -> None:
        was = not self.tv_remote.isHidden()
        self._remote_wanted = visible
        self.act_remote.setChecked(visible)
        if self.isFullScreen():             # to'liq ekrandan chiqqanda tiklanadi
            return
        self.tv_remote.setVisible(visible)
        if fit and visible and not was and self.video_size != (0, 0):
            # Pult video ostidan joy oladi — oynani pult balandligiga moslaymiz
            self.centralWidget().layout().activate()
            self._fit_window(*self.video_size)

    def _on_touch(self, action: int, x: int, y: int) -> None:
        if not self.control:
            return
        w, h = self.video.frame_size()
        if self.recorder.active:
            self.recorder.touch(action, x / w, y / h)
        pressure = 0.0 if action == cp.MotionAction.UP else 1.0
        self.control.send(cp.inject_touch(action, x, y, w, h, pressure))

    def _on_scroll(self, x: int, y: int, hscroll: float, vscroll: float) -> None:
        if not self.control:
            return
        w, h = self.video.frame_size()
        if self.recorder.active:
            self.recorder.scroll(x / w, y / h, hscroll, vscroll)
        self.control.send(cp.inject_scroll(x, y, w, h, hscroll, vscroll))

    def _paste_to_device(self, text: str) -> None:
        self._clip_to_device = text         # telefon buni qaytarib yuborsa, e'tiborsiz qoldiramiz
        self._send(cp.set_clipboard(text, paste=True))

    def _on_key(self, e: QKeyEvent, pressed: bool) -> None:
        key = int(e.key().value) if hasattr(e.key(), "value") else int(e.key())
        if not self.control:                       # ulanmagan: Enter — tanlangan qurilmaga ulanish
            if (pressed and not e.isAutoRepeat() and key in (K.Key_Return.value, K.Key_Enter.value)
                    and not self.session and not self.connecting):
                self.toggle_connection()
            return
        mods = e.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if ctrl and key == K.Key_V.value:              # kompyuter clipboard'ini telefonga joylash
            if pressed and not e.isAutoRepeat():
                text = QGuiApplication.clipboard().text()
                if text:
                    self._paste_to_device(text)
            return

        keycode, meta = KEYMAP.get(key), 0
        if keycode is None and ctrl and K.Key_A.value <= key <= K.Key_Z.value:
            keycode = cp.Keycode.A + (key - K.Key_A.value)   # Ctrl+A, Ctrl+C, ...
            meta = cp.Meta.CTRL_ON | cp.Meta.CTRL_LEFT_ON
        if keycode is not None:
            if shift:
                meta |= cp.Meta.SHIFT_ON | cp.Meta.SHIFT_LEFT_ON
            if not pressed and e.isAutoRepeat():
                return
            self._repeat = (self._repeat + 1) if (pressed and e.isAutoRepeat()) else 0
            action = cp.KeyAction.DOWN if pressed else cp.KeyAction.UP
            self._send(cp.inject_keycode(action, keycode, self._repeat, meta))
            return

        if pressed and not ctrl and not alt:
            text = e.text()
            if text and text.isprintable():
                if text.isascii():
                    self._send(cp.inject_text(text))
                else:                                     # o‘zbekcha ‘, kirill va h.k.
                    self._paste_to_device(text)

    def toggle_display_power(self) -> None:
        if not self.control:
            return
        self.display_on = not self.display_on
        self._send(cp.set_display_power(self.display_on), record=False)
        self.screen_btn.setChecked(not self.display_on)
        self.screen_btn.setIcon(make_icon("screen_on" if self.display_on else "screen_off"))
        word = "TV" if self.is_tv else "Telefon"
        self.screen_btn.setToolTip(f"{word} ekranini yoqish" if not self.display_on
                                   else f"{word} ekranini o'chirish (uzatish davom etadi)")
        self.show_status(f"{word} ekrani o'chirildi, boshqaruv davom etadi" if not self.display_on
                         else f"{word} ekrani yoqildi", 4000)

    def take_screenshot(self) -> None:
        frame = self._latest_frame()
        if frame is None:
            return
        img = frame[0].copy()  # o'z xotirasiga ega nusxa (fon oqimida saqlash uchun)
        path = os.path.join(pictures_dir(), f"screenshot_{datetime.datetime.now():%Y%m%d_%H%M%S}.png")

        def save() -> str:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".part"
            if not img.save(tmp, "PNG"):
                raise OSError(f"saqlab bo'lmadi: {path}")
            os.replace(tmp, path)       # chala yozilgan fayl hech qachon ko'rinmaydi
            return path

        self.run_task(save, on_done=lambda p: self.show_status(f"Skrinshot: {p}", 6000))

    def toggle_panel(self) -> None:
        self.panel.setVisible(self.panel.isHidden())
        self.panel_btn.setChecked(not self.panel.isHidden())

    # ============================================================ qulfni ochish
    def _device_id(self) -> str:
        if not self.session:
            return ""
        return self.session.hw_serial or self.session.serial

    def unlock_phone(self, ask: bool = False, auto: bool = False) -> None:
        if not self.session or not self.control or self._unlocking:
            return
        dev_id = self._device_id()
        pin = None if ask else self.pins.get(dev_id)
        from_store = pin is not None
        save_after = False
        if pin is None:
            if auto:
                return
            dlg = PinDialog(self.pins.available, self._auto_unlock, self)
            if not dlg.exec():
                return
            pin = dlg.pin()
            self._auto_unlock = dlg.auto_cb.isChecked() and dlg.save_cb.isChecked()
            self.settings.setValue("auto_unlock", self._auto_unlock)
            save_after = dlg.save_cb.isChecked()    # faqat qulf haqiqatan ochilgandan keyin saqlanadi
        self._unlocking = True
        self.unlock_btn.setEnabled(False)
        if not auto:
            self.show_status("Qulf ochilmoqda...")
        serial = self.session.serial

        def done(result):
            ok, msg = result
            self._unlocking = False
            self.unlock_btn.setEnabled(bool(self.control))
            if save_after and ok:
                if msg == "Qulf ochildi":
                    if self.pins.set(dev_id, pin):
                        msg += " — PIN keyring'da saqlandi"
                    else:
                        msg += " — PIN saqlanmadi (keyring ishlamadi)"
                else:
                    msg += " — PIN tekshirilmadi, shuning uchun saqlanmadi (telefon qulflanganda qayta bosing)"
            if not ok and from_store:
                # Saqlangan PIN ishlamadi — qayta-qayta noto'g'ri urinib telefonni bloklamaslik uchun o'chiramiz
                self.pins.delete(dev_id)
                msg += ". Saqlangan PIN o'chirildi — keyingi safar qayta kiriting"
            if auto and ok and msg == "Telefon allaqachon ochiq":
                return
            if ok:
                self.show_status(("🔓 " if msg == "Qulf ochildi" else "") + msg, 5000)
            else:
                self.show_error(msg)
            self.video.setFocus()

        def failed(msg):
            self._unlocking = False
            self.unlock_btn.setEnabled(bool(self.control))
            self.show_error(msg)

        self.run_task(unlock, self.adb, serial,
                      lambda data: self.control.send(data) if self.control else False,
                      lambda: self.video_size, pin, on_done=done, on_fail=failed)

    def forget_pin(self) -> None:
        if self.pins.delete(self._device_id()):
            self.show_status("Saqlangan PIN o'chirildi", 4000)
        else:
            self.show_status("Bu telefon uchun saqlangan PIN yo'q", 4000)

    # ============================================================ ilova ochish
    def launch_app(self) -> None:
        if not self.session:
            return
        dlg = AppLauncherDialog(self.adb, self.session.serial, self.last_app, self)
        if not dlg.exec():
            return
        self.last_app = dlg.package()
        self.settings.setValue("last_app", self.last_app)
        self._send(cp.start_app(self.last_app, force_stop=dlg.force.isChecked()))
        self.show_status(f"Ochilmoqda: {self.last_app}", 5000)
        if self.logcat and not self.logcat.pkg_edit.text().strip():
            self.logcat.pkg_edit.setText(self.last_app)
            self.logcat._package_changed()
        self.video.setFocus()

    # ============================================================ logcat
    def toggle_logcat(self) -> None:
        if not self.session:
            return
        if self.logcat and self.logcat.isVisible() and self.logcat.serial == self.session.serial:
            self.logcat.close()
            return
        if not self.logcat or self.logcat.serial != self.session.serial:
            if self.logcat:
                self.logcat.close()
            self.logcat = LogcatWindow(self.adb, self.session.serial, self._device_name())
            self.logcat.crash_detected.connect(lambda m: self.show_status(f"⚠ Crash/ANR: {m}", 15000))
            if self.last_app:
                self.logcat.pkg_edit.setText(self.last_app)
                QTimer.singleShot(0, self.logcat._package_changed)
            self.logcat.place_near(self.frameGeometry())   # ekrandan chiqib ketmasin
        self.logcat.show()
        self.logcat.raise_()
        self.logcat.start()

    # ============================================================ makro
    def toggle_record(self) -> None:
        if self.recorder.active:
            macro = self.recorder.stop()
            self.record_btn.setChecked(False)
            if macro and macro.events:
                path = os.path.join(documents_dir(), "macros",
                                    f"macro_{datetime.datetime.now():%Y%m%d_%H%M%S}.json")
                try:
                    macro.save(path)
                except OSError as e:
                    return self.show_error(f"Makroni saqlab bo'lmadi: {e}")
                self.last_macro = path
                self.settings.setValue("last_macro", path)
                self.show_status(f"Makro saqlandi: {path} ({len(macro.events)} hodisa, "
                                 f"{macro.duration:.1f} s)", 10000)
            else:
                self.show_status("Makro bo'sh — hech narsa yozilmadi", 4000)
            return
        if not self.control:
            self.record_btn.setChecked(False)
            return
        if self.player:
            self.stop_macro()
        self.recorder.start(self._device_name(), datetime.datetime.now().isoformat(timespec="seconds"))
        self.record_btn.setChecked(True)
        self.show_status("● Makro yozilmoqda — bosish, surish va tugmalar saqlanadi. To'xtatish: ● tugmasi")
        self.video.setFocus()

    def play_macro(self) -> None:
        if not self.control:
            return
        if self.recorder.active:
            self.toggle_record()
        dlg = MacroPlayDialog(os.path.join(documents_dir(), "macros"), self.last_macro, self)
        if not dlg.exec() or not dlg.macro:
            return
        self.last_macro = dlg.path_edit.text()
        self.settings.setValue("last_macro", self.last_macro)
        if self.player:
            self.player.stop()
        self.player = MacroPlayer(dlg.macro,
                                  send=lambda data: self.control.send(data) if self.control else False,
                                  video_size=lambda: self.video_size,
                                  on_progress=self.macro_progress.emit, on_done=self.macro_done.emit,
                                  speed=dlg.speed.value(), repeat=dlg.repeat.value())
        self.act_stop_macro.setEnabled(True)
        self.player.start()
        self.video.setFocus()

    def stop_macro(self) -> None:
        if self.player:
            self.player.stop()

    def _on_macro_done(self, message: str) -> None:
        self.player = None
        self.act_stop_macro.setEnabled(False)
        self.show_status(message, 8000)

    # ============================================================ ovoz va clipboard
    def toggle_mute(self, muted: bool) -> None:
        if self.audio:
            self.audio.muted = muted
        self.show_status("Kompyuterda ovoz o'chirildi" if muted else "Ovoz yoqildi", 3000)

    def _on_device_clipboard(self, text: str) -> None:
        if not self.clip_cb.isChecked() or not text or text == self._clip_to_device:
            return
        self._clip_from_device = text
        QGuiApplication.clipboard().setText(text)
        self.show_status("📋 Telefondan nusxalandi", 2500)

    def _on_pc_clipboard(self) -> None:
        if not self.control or not self.clip_cb.isChecked():
            return
        text = QGuiApplication.clipboard().text()
        if not text or text in (self._clip_from_device, self._clip_to_device):
            return
        self._clip_to_device = text
        self._send(cp.set_clipboard(text, paste=False), record=False)

    def changeEvent(self, e: QEvent) -> None:
        # Wayland'da clipboard o'zgarishi faqat oyna faol bo'lganda keladi — faollashganda tekshiramiz
        if e.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._on_pc_clipboard()
        super().changeEvent(e)

    # ============================================================ oyna rejimlari
    def toggle_fullscreen(self, on: bool) -> None:
        if on:
            self._panel_before_fullscreen = not self.panel.isHidden()
            for w in (self.panel, self.sidebar, self.sidebar_handle, self.statusBar(), self.tv_remote):
                w.hide()
            self.showFullScreen()
            self.show_status("To'liq ekran — chiqish: F11")
        else:
            self.showNormal()
            self._set_sidebar(self._sidebar_visible, adjust=False)
            self.statusBar().show()
            self.tv_remote.setVisible(self._remote_wanted and self.session is not None)
            self.panel.setVisible(self._panel_before_fullscreen or not self.session)
            self.panel_btn.setChecked(not self.panel.isHidden())
        self.act_full.setChecked(on)
        self.video.setFocus()

    def toggle_sidebar(self) -> None:
        if self.isFullScreen():
            return
        self._set_sidebar(not self._sidebar_visible)
        self.settings.setValue("sidebar_visible", self._sidebar_visible)
        if not self._sidebar_visible:
            self.show_status("Panel yashirildi: ‹ yoki F10", 5000)
        self.video.setFocus()

    def _set_sidebar(self, visible: bool, adjust: bool = True) -> None:
        """Yon panelni ko'rsatadi/yashiradi; oyna kengligini ham moslaydi (video chetida bo'sh joy qolmasin)."""
        changed = visible != self._sidebar_visible
        old_w = self.width()
        self._sidebar_visible = visible
        self.sidebar.setVisible(visible)
        self.sidebar_handle.setVisible(not visible)
        self.act_sidebar.setText("Yon panelni yashirish" if visible else "Yon panelni ko'rsatish")
        delta = SIDEBAR_WIDTH - HANDLE_WIDTH
        if not adjust:
            self._sidebar_shrunk = 0 if visible else delta
            return
        if changed and not (self.isMaximized() or self.isFullScreen()):
            if visible:
                target = old_w + self._sidebar_shrunk   # faqat avval qisqargan miqdorni qaytaramiz
            else:
                self.centralWidget().layout().activate()
                target = max(old_w - delta, self.minimumSizeHint().width())
                self._sidebar_shrunk = old_w - target
            self.resize(target, self.height())

    def toggle_on_top(self, on: bool) -> None:
        if on and QGuiApplication.platformName() == "wayland":
            self.act_top.setChecked(False)
            QMessageBox.information(
                self, "Har doim ustida",
                "GNOME Wayland'da dastur o'zini boshqa oynalar ustida ushlab tura olmaydi.\n\n"
                "Yechim: oyna sarlavhasida o'ng tugma bosing (yoki Alt+Space) → «Har doim ustida».\n"
                "Yoki dasturni X11 rejimida oching:  myscrcpy --x11")
            return
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.show()

    def open_new_window(self) -> None:
        mine = self.session.serial if self.session else None
        free = [d for d in self.devices.values()
                if d.ready and d.serial != mine and ACTIVE.get(d.serial) is None]
        args = argparse.Namespace(**vars(self.args))
        args.serial = free[0].serial if free else None
        args.connect = bool(free)
        win = MainWindow(self.adb, args)
        win.move(self.x() + 48, self.y() + 48)
        win.show()
        if not free:
            win.show_status("Bo'sh qurilma yo'q — boshqa telefonni ulang va ⟳ bosing")

    # ============================================================ drag & drop
    def dragEnterEvent(self, e: QDragEnterEvent) -> None:
        urls = e.mimeData().urls() if e.mimeData().hasUrls() else []
        if any(u.isLocalFile() for u in urls):
            e.acceptProposedAction()
            self.show_status("Qo'yib yuboring: .apk o'rnatiladi, boshqa fayllar Download papkasiga")

    def dropEvent(self, e: QDropEvent) -> None:
        files = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.isLocalFile() and os.path.isfile(u.toLocalFile())]
        serial = self.session.serial if self.session else self.device_combo.currentData()
        if not files:
            return
        if not serial:
            return self.show_error("Fayl yuborish uchun qurilma tanlang")
        e.acceptProposedAction()
        self.show_status(f"{len(files)} ta fayl yuborilmoqda...")
        self.run_task(self._transfer_files, serial, files,
                      on_done=lambda res: self.show_status("  ".join(res), 10000))

    def _transfer_files(self, serial: str, files: list[str]) -> list[str]:
        """Fon oqimida ishlaydi."""
        results = []
        for path in files:
            name = os.path.basename(path)
            try:
                if name.lower().endswith(".apk"):
                    self.adb.install(serial, path)
                    results.append(f"✓ {name} o'rnatildi")
                else:
                    remote = f"/sdcard/Download/{name}"
                    self.adb.push(serial, path, remote)
                    if self.control:
                        self.control.send(cp.scan_file(remote))  # galereyada darhol ko'rinsin
                    results.append(f"✓ {name} → {remote}")
            except AdbError as err:
                results.append(f"✗ {name}: {str(err).splitlines()[-1][:80]}")
        return results

    # ============================================================ sozlamalar
    def _restore_settings(self) -> None:
        s = self.settings
        self.wifi_edit.setText(str(s.value("wifi", "")))
        for combo, key, arg, default_idx in ((self.size_combo, "max_size", self.args.max_size, 1),
                                             (self.bitrate_combo, "bit_rate", self.args.bit_rate, 2),
                                             (self.fps_combo, "max_fps", self.args.max_fps, 1)):
            raw = arg if arg is not None else s.value(key)
            try:
                value = int(raw) if raw is not None else None
            except (TypeError, ValueError):
                value = None
            idx = combo.findData(value) if value is not None else -1
            if idx < 0 and value is not None:          # ro'yxatda yo'q qiymat (CLI dan)
                combo.addItem(str(value), value)
                idx = combo.count() - 1
            combo.setCurrentIndex(idx if idx >= 0 else default_idx)
        self.audio_cb.setChecked(_bool(s.value("audio"), True))
        self.touches_cb.setChecked(_bool(s.value("show_touches"), False))
        self.clip_cb.setChecked(_bool(s.value("clipboard_sync"), True))
        self.discover_cb.blockSignals(True)  # tiklashda qidiruv ishga tushib ketmasin
        self.discover_cb.setChecked(_bool(s.value("auto_discover"), True))
        self.discover_cb.blockSignals(False)
        geo = s.value("geometry")
        if geo is not None and len(WINDOWS) == 1:
            self.restoreGeometry(geo)

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("wifi", self.wifi_edit.text().strip())
        s.setValue("max_size", self.size_combo.currentData())
        s.setValue("bit_rate", self.bitrate_combo.currentData())
        s.setValue("max_fps", self.fps_combo.currentData())
        s.setValue("audio", self.audio_cb.isChecked())
        s.setValue("show_touches", self.touches_cb.isChecked())
        s.setValue("clipboard_sync", self.clip_cb.isChecked())
        s.remove("fast_wifi")               # 1.3.3 dagi tugma sozlamasi — endi kerak emas
        s.setValue("auto_discover", self.discover_cb.isChecked())

    def closeEvent(self, e: QCloseEvent) -> None:
        if self.session:
            self.disconnect_device("Yopilmoqda", blocking=True)
        self._closing = True
        self._save_settings()
        if not self.isFullScreen():
            self.settings.setValue("geometry", self.saveGeometry())
        self.refresh_timer.stop()
        self.discover_timer.stop()
        if self.tv_dialog is not None:
            self.tv_dialog.close()
        if self.logcat:
            self.logcat.close()
        if self in WINDOWS:
            WINDOWS.remove(self)
        if not WINDOWS:
            self.pool.waitForDone(3000)
        super().closeEvent(e)
