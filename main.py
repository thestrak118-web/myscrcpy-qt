#!/usr/bin/env python3
"""myscrcpy-qt — Android ekranini kompyuterda ko'rsatish va boshqarish (scrcpy-server v4.x asosida)."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6.QtGui import QIcon, QSurfaceFormat  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from core.adb_manager import AdbError, AdbManager  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.theme import apply_dark_theme  # noqa: E402

__version__ = "1.4.6"


def bitrate(value: str) -> int:
    """'8M', '800K' yoki '8000000' ko'rinishidagi qiymatni o'qiydi."""
    v = value.strip().upper()
    mult = {"K": 1_000, "M": 1_000_000}.get(v[-1:], 1)
    try:
        return int(float(v.rstrip("KM")) * mult)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"noto'g'ri bitreyt: {value}") from e


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Android telefon yoki TV ekranini kompyuterda ko'rsatish va boshqarish")
    p.add_argument("-s", "--serial", help="ulanadigan qurilma seriyasi yoki IP:port")
    p.add_argument("-m", "--max-size", type=int, help="maksimal o'lcham, masalan 1024 (0 = asl)")
    p.add_argument("-b", "--bit-rate", type=bitrate, help="bitreyt, masalan 8M")
    p.add_argument("--max-fps", type=int, help="maksimal kadr tezligi, masalan 60")
    p.add_argument("-c", "--connect", action="store_true", help="ochilishi bilan avtomatik ulanish")
    p.add_argument("-a", "--all", action="store_true",
                   help="ulangan har bir telefon uchun alohida oyna ochib, hammasiga ulanish")
    p.add_argument("--x11", action="store_true",
                   help="X11 (XWayland) rejimi — Wayland'da «har doim ustida» kerak bo'lsa")
    p.add_argument("-V", "--version", action="version", version=f"myscrcpy-qt {__version__}")
    return p.parse_args(argv)


def _install_exception_hooks() -> None:
    """Kutilmagan xato dasturni o'chirmasin (PyQt6 standart holatda abort qiladi) — logga yoziladi."""
    def hook(exc_type, exc, tb):
        sys.stderr.write("myscrcpy: kutilmagan xato (dastur ishlashda davom etadi):\n")
        traceback.print_exception(exc_type, exc, tb)

    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


def main() -> int:
    args = parse_args()
    _install_exception_hooks()
    if args.x11:
        os.environ["QT_QPA_PLATFORM"] = "xcb"

    # Vsync kutmasdan chizish — kechikish kamroq
    fmt = QSurfaceFormat.defaultFormat()
    fmt.setSwapInterval(0)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QApplication(sys.argv)
    app.setApplicationName("myscrcpy")
    app.setOrganizationName("myscrcpy")
    app.setDesktopFileName("myscrcpy")
    app.setApplicationVersion(__version__)
    local_icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "myscrcpy.svg")
    app.setWindowIcon(QIcon.fromTheme("myscrcpy", QIcon(local_icon)))
    apply_dark_theme(app)
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # terminalda Ctrl+C ishlasin

    try:
        adb = AdbManager()
    except AdbError as e:
        QMessageBox.critical(None, "myscrcpy", str(e))
        return 1

    ready = []
    if args.all:
        try:
            ready = [d for d in adb.devices() if d.ready]
        except AdbError:
            ready = []
    if len(ready) > 1:
        for i, dev in enumerate(ready):
            a = argparse.Namespace(**vars(args))
            a.serial, a.connect = dev.serial, True
            win = MainWindow(adb, a)
            win.move(60 + i * 520, 60)
            win.show()
    else:
        if ready:
            args.serial, args.connect = ready[0].serial, True
        MainWindow(adb, args).show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
