"""Yon panel ikonkalari — QPainter bilan chiziladi (tashqi ikonka to'plami kerak emas)."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QTransform

SIZE = 48
DISABLED = "#454c56"      # o'chiq tugma ikonkasi
RECORD_RED = "#ef4444"


def _speaker(p: QPainter) -> None:
    path = QPainterPath()
    path.moveTo(8, 19)
    path.lineTo(16, 19)
    path.lineTo(25, 11)
    path.lineTo(25, 37)
    path.lineTo(16, 29)
    path.lineTo(8, 29)
    path.closeSubpath()
    p.drawPath(path)


def _draw(kind: str, p: QPainter) -> None:
    if kind == "back":
        p.drawPolygon(QPolygonF([QPointF(31, 12), QPointF(31, 36), QPointF(13, 24)]))
    elif kind == "home":
        p.drawEllipse(QRectF(13, 13, 22, 22))
    elif kind == "recent":
        p.drawRoundedRect(QRectF(14, 14, 20, 20), 3, 3)
    elif kind == "vol_up":
        _speaker(p)
        p.drawLine(QPointF(31, 24), QPointF(41, 24))
        p.drawLine(QPointF(36, 19), QPointF(36, 29))
    elif kind == "vol_down":
        _speaker(p)
        p.drawLine(QPointF(31, 24), QPointF(41, 24))
    elif kind in ("screen_on", "screen_off"):
        p.drawRoundedRect(QRectF(15, 8, 18, 32), 3, 3)
        p.drawLine(QPointF(21, 35), QPointF(27, 35))
        if kind == "screen_off":
            p.drawLine(QPointF(9, 9), QPointF(39, 39))
    elif kind == "screenshot":
        p.drawRoundedRect(QRectF(8, 15, 32, 22), 4, 4)
        p.drawEllipse(QRectF(18, 19, 12, 12))
        p.drawLine(QPointF(17, 15), QPointF(20, 10))
        p.drawLine(QPointF(20, 10), QPointF(28, 10))
        p.drawLine(QPointF(28, 10), QPointF(31, 15))
    elif kind == "panel":   # sozlamalar paneli: slayderlar
        for y, x in ((14, 30), (24, 18), (34, 26)):
            p.drawLine(QPointF(9, y), QPointF(39, y))
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawEllipse(QPointF(x, y), 3.5, 3.5)
    elif kind == "power":
        p.drawArc(QRectF(12, 12, 24, 24), 120 * 16, 300 * 16)
        p.drawLine(QPointF(24, 9), QPointF(24, 23))
    elif kind == "notifications":
        p.drawLine(QPointF(12, 15), QPointF(36, 15))
        p.drawLine(QPointF(12, 24), QPointF(36, 24))
        p.drawLine(QPointF(12, 33), QPointF(28, 33))
    elif kind == "rotate":
        p.drawArc(QRectF(12, 12, 24, 24), 30 * 16, 280 * 16)
        p.drawPolygon(QPolygonF([QPointF(36, 9), QPointF(37, 19), QPointF(28, 16)]))
    elif kind == "logcat":   # hujjat + qatorlar
        p.drawRoundedRect(QRectF(11, 8, 26, 32), 3, 3)
        for y, x2 in ((16, 31), (22, 31), (28, 26), (34, 29)):
            p.drawLine(QPointF(16, y), QPointF(x2, y))
    elif kind == "record":
        red = QColor(RECORD_RED if p.pen().color() != QColor(DISABLED) else DISABLED)
        p.setBrush(red)
        p.setPen(QPen(red, 2))
        p.drawEllipse(QRectF(14, 14, 20, 20))
    elif kind == "unlock":     # ochiq qulf
        p.drawRoundedRect(QRectF(12, 22, 24, 18), 3, 3)
        p.drawArc(QRectF(15, 7, 14, 16), 0, 180 * 16)
        p.drawLine(QPointF(15, 15), QPointF(15, 22))
        p.setBrush(p.pen().color())
        p.drawEllipse(QPointF(24, 30), 2, 2)
    elif kind == "collapse":   # » — panelni o'ngga yig'ish
        for dx in (0, 10):
            p.drawLine(QPointF(15 + dx, 15), QPointF(23 + dx, 24))
            p.drawLine(QPointF(23 + dx, 24), QPointF(15 + dx, 33))
    elif kind == "more":
        p.setBrush(p.pen().color())
        for x in (14, 24, 34):
            p.drawEllipse(QPointF(x, 24), 2.6, 2.6)
    # ---------------------------------------------------------- TV pulti
    elif kind in ("up", "down", "left", "right"):
        pts = {"up": ((24, 13), (36, 31), (12, 31)), "down": ((24, 35), (12, 17), (36, 17)),
               "left": ((13, 24), (31, 12), (31, 36)), "right": ((35, 24), (17, 36), (17, 12))}[kind]
        p.setBrush(p.pen().color())
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
    elif kind == "menu":       # ☰
        for y in (15, 24, 33):
            p.drawLine(QPointF(12, y), QPointF(36, y))
    elif kind == "mute":
        _speaker(p)
        p.drawLine(QPointF(31, 19), QPointF(41, 29))
        p.drawLine(QPointF(41, 19), QPointF(31, 29))
    elif kind == "play_pause":
        p.setBrush(p.pen().color())
        p.drawPolygon(QPolygonF([QPointF(10, 13), QPointF(10, 35), QPointF(25, 24)]))
        p.drawLine(QPointF(31, 14), QPointF(31, 34))
        p.drawLine(QPointF(38, 14), QPointF(38, 34))
    elif kind in ("prev", "next"):
        p.setBrush(p.pen().color())
        if kind == "next":
            p.drawPolygon(QPolygonF([QPointF(12, 13), QPointF(12, 35), QPointF(30, 24)]))
            p.drawLine(QPointF(35, 13), QPointF(35, 35))
        else:
            p.drawPolygon(QPolygonF([QPointF(36, 13), QPointF(36, 35), QPointF(18, 24)]))
            p.drawLine(QPointF(13, 13), QPointF(13, 35))
    elif kind in ("rewind", "forward"):
        p.setBrush(p.pen().color())
        for dx in (0, 13):
            if kind == "forward":
                p.drawPolygon(QPolygonF([QPointF(10 + dx, 14), QPointF(10 + dx, 34), QPointF(23 + dx, 24)]))
            else:
                p.drawPolygon(QPolygonF([QPointF(25 + dx, 14), QPointF(25 + dx, 34), QPointF(12 + dx, 24)]))
    elif kind == "settings":   # tishli g'ildirak
        p.drawEllipse(QPointF(24, 24), 9, 9)
        p.drawEllipse(QPointF(24, 24), 3.2, 3.2)
        for i in range(8):
            t = QTransform().translate(24, 24).rotate(i * 45)
            p.drawLine(t.map(QPointF(0, -9)), t.map(QPointF(0, -14)))
    elif kind == "tv":         # televizor
        p.drawRoundedRect(QRectF(8, 11, 32, 22), 3, 3)
        p.drawLine(QPointF(18, 38), QPointF(30, 38))
        p.drawLine(QPointF(24, 33), QPointF(24, 38))
    # ---------------------------------------------------------- ulanish paneli
    elif kind == "refresh":    # ⟳ — aylana o'q
        p.drawArc(QRectF(12, 12, 24, 24), 60 * 16, 290 * 16)
        p.setBrush(p.pen().color())
        p.drawPolygon(QPolygonF([QPointF(33, 8), QPointF(35, 18), QPointF(25, 16)]))
    elif kind == "wifi":       # Wi-Fi to'lqinlari
        for r in (17, 11):
            p.drawArc(QRectF(24 - r, 34 - r, 2 * r, 2 * r), 45 * 16, 90 * 16)
        p.setBrush(p.pen().color())
        p.drawEllipse(QPointF(24, 33), 2.6, 2.6)
    elif kind == "usb":        # USB vilkasi
        p.drawLine(QPointF(24, 8), QPointF(24, 40))
        p.drawLine(QPointF(24, 26), QPointF(15, 19))
        p.drawLine(QPointF(15, 19), QPointF(15, 15))
        p.drawLine(QPointF(24, 31), QPointF(33, 24))
        p.drawLine(QPointF(33, 24), QPointF(33, 20))
        p.setBrush(p.pen().color())
        p.drawPolygon(QPolygonF([QPointF(24, 6), QPointF(20, 12), QPointF(28, 12)]))
        p.drawEllipse(QPointF(15, 14), 2.4, 2.4)
        p.drawRect(QRectF(31, 17, 4, 4))
        p.drawEllipse(QPointF(24, 40), 3, 3)


def _pixmap(kind: str, color: str, scale: int, width: float) -> QPixmap:
    pm = QPixmap(SIZE * scale, SIZE * scale)
    pm.setDevicePixelRatio(scale)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    _draw(kind, p)
    p.end()
    return pm


def make_icon(kind: str, color: str = "#e6e8eb", width: float = 2.6) -> QIcon:
    """Oddiy holat — berilgan rangda; o'chiq (disabled) holat — xira kulrang, tugma faol emasligi ko'rinsin.

    width — chiziq qalinligi (48 px kanvasda); kichik o'lchamda (16 px) ko'rsatiladigan ikonkalar uchun kattaroq."""
    icon = QIcon()
    for scale in (1, 2):  # oddiy va HiDPI ekranlar uchun
        icon.addPixmap(_pixmap(kind, color, scale, width), QIcon.Mode.Normal)
        icon.addPixmap(_pixmap(kind, DISABLED, scale, width), QIcon.Mode.Disabled)
    return icon


# ---------------------------------------------------------------- holat nishonlari («TV qidirish» qatorlari)
# kalit (row_state belgisi) -> (rang, chizma)
STATUS_BADGES = {"✅": ("#22c55e", "check"), "▶": ("#3b82f6", "play"), "⏳": ("#f59e0b", "dots"),
                 "⚠": ("#f59e0b", "bang"), "✖": ("#ef4444", "cross"), "❔": ("#6b7280", "question")}


def status_pixmap(key: str, size: int = 34, scale: int = 2) -> QPixmap:
    """Rangli doira ichida belgi: ✓ tayyor, ▶ ko'rsatilmoqda, … kutilmoqda, ! diqqat, ✕ mos emas, ? noma'lum."""
    color, glyph = STATUS_BADGES.get(key, STATUS_BADGES["❔"])
    pm = QPixmap(size * scale, size * scale)
    pm.setDevicePixelRatio(scale)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    base = QColor(color)
    ring = QColor(base)
    ring.setAlpha(60)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ring)
    p.drawEllipse(QRectF(0, 0, size, size))
    p.setBrush(base)
    inset = size * 0.14
    p.drawEllipse(QRectF(inset, inset, size - 2 * inset, size - 2 * inset))
    k = size / 34.0
    pen = QPen(QColor("#ffffff"), 2.6 * k)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    def pt(x: float, y: float) -> QPointF:
        return QPointF(x * k, y * k)

    if glyph == "check":
        p.drawPolyline(QPolygonF([pt(11, 17.5), pt(15.2, 21.5), pt(23, 13)]))
    elif glyph == "play":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawPolygon(QPolygonF([pt(14, 11.5), pt(14, 22.5), pt(23, 17)]))
    elif glyph == "dots":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        for x in (11.5, 17, 22.5):
            p.drawEllipse(pt(x, 17), 1.9 * k, 1.9 * k)
    elif glyph == "bang":
        p.drawLine(pt(17, 10.5), pt(17, 18.5))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(pt(17, 23), 1.8 * k, 1.8 * k)
    elif glyph == "cross":
        p.drawLine(pt(12.5, 12.5), pt(21.5, 21.5))
        p.drawLine(pt(21.5, 12.5), pt(12.5, 21.5))
    else:                                   # savol belgisi
        path = QPainterPath()
        path.moveTo(pt(13, 14))
        path.cubicTo(pt(13, 9.5), pt(21, 9.5), pt(21, 14))
        path.cubicTo(pt(21, 17), pt(17, 17), pt(17, 20))
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(pt(17, 24), 1.7 * k, 1.7 * k)
    p.end()
    return pm
