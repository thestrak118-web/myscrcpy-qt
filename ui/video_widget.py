"""Video oynasi: kadrni chizadi va sichqoncha/klaviatura hodisalarini telefon koordinatalariga aylantiradi."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QFont, QFontMetrics, QKeyEvent, QMouseEvent, QPainter, QPen, QPolygonF,
                         QRadialGradient, QWheelEvent)

try:  # GPU orqali masshtablash (CPU yuklamasi kamroq)
    from PyQt6.QtOpenGLWidgets import QOpenGLWidget as _Base
    USING_OPENGL = True
except ImportError:  # OpenGL bo'lmasa oddiy raster chizish
    from PyQt6.QtWidgets import QWidget as _Base
    USING_OPENGL = False

from core.control_protocol import MotionAction

BG = "#0b0d10"
TEXT = "#e6e8eb"
MUTED = "#8b949e"
# holat -> urg'u rangi (telefon ichidagi belgi va orqa yorug'lik)
KIND_COLORS = {"idle": "#5b636d", "ready": "#22c55e", "busy": "#3b82f6", "wait": "#f59e0b", "error": "#ef4444"}


@dataclass
class EmptyState:
    """Video yo'q paytda ko'rsatiladigan holat: rasm, sarlavha, izoh, markaziy tugma va maslahatlar."""
    title: str
    subtitle: str = ""
    kind: str = "idle"                 # idle | ready | busy | wait | error
    action: str = ""                   # markaziy tugma matni (bo'sh — tugma yo'q)
    hints: tuple[str, ...] = field(default_factory=tuple)


class VideoWidget(_Base):
    touch = pyqtSignal(int, int, int)               # action, x, y (video koordinatalari)
    scroll = pyqtSignal(int, int, float, float)     # x, y, hscroll, vscroll
    back_requested = pyqtSignal()
    home_requested = pyqtSignal()
    key_event = pyqtSignal(QKeyEvent, bool)         # hodisa, bosildi(True)/qo'yib yuborildi(False)
    action_clicked = pyqtSignal()                   # bo'sh ekrandagi markaziy tugma bosildi

    def __init__(self, frame_provider: Callable[[], Optional[tuple]], parent=None):
        super().__init__(parent)
        self._frame_provider = frame_provider
        self._target = QRectF()
        self._frame_size = (0, 0)
        self._dragging = False
        self._state = EmptyState("Qurilmani tanlang va «Ulanish» tugmasini bosing")
        self._action_rect = QRectF()
        self._action_hover = False
        self._spin = 0                               # «Ulanmoqda» aylanasining burchagi
        self._spin_timer = QTimer(self, interval=33, timeout=self._tick)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(240, 360)
        self.setMouseTracking(True)                  # bo'sh ekrandagi tugma ustida kursor o'zgarsin
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # ------------------------------------------------------------ chizish
    def set_placeholder(self, text: str) -> None:
        self.set_empty_state(EmptyState(text))

    def set_empty_state(self, state: EmptyState) -> None:
        self._state = state
        if state.kind == "busy":
            self._spin_timer.start()
        else:
            self._spin_timer.stop()
        self.update()

    def empty_state(self) -> EmptyState:
        return self._state

    def _tick(self) -> None:
        if not self._target.isEmpty():               # video chiqdi — aylana kerak emas
            self._spin_timer.stop()
            return
        self._spin = (self._spin + 12) % 360
        self.update()

    def frame_size(self) -> tuple[int, int]:
        return self._frame_size

    def _font(self, px: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
        f = QFont(self.font())
        f.setPixelSize(px)
        f.setWeight(weight)
        return f

    def _paint_empty(self, p: QPainter) -> None:
        """Ulanmagan paytdagi ekran: holatga mos rasm, sarlavha, izoh, «Ulanish» tugmasi, maslahatlar."""
        st = self._state
        accent = QColor(KIND_COLORS.get(st.kind, KIND_COLORS["idle"]))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        w, h = self.width(), self.height()
        col_w = min(380, w - 40)
        x0 = (w - col_w) / 2
        wrap = Qt.TextFlag.TextWordWrap
        center = Qt.AlignmentFlag.AlignHCenter | wrap

        title_f = self._font(18, QFont.Weight.DemiBold)
        sub_f = self._font(13)
        act_f = self._font(14, QFont.Weight.DemiBold)
        hint_f = self._font(12)
        title_h = QFontMetrics(title_f).boundingRect(0, 0, int(col_w), 10_000, center, st.title).height()
        sub_h = (QFontMetrics(sub_f).boundingRect(0, 0, int(col_w), 10_000, center, st.subtitle).height()
                 if st.subtitle else 0)
        hint_w = col_w - 32
        hint_fm = QFontMetrics(hint_f)
        hint_hs = [hint_fm.boundingRect(0, 0, int(hint_w - 14), 10_000, wrap, t).height() for t in st.hints]
        hints_h = (sum(hint_hs) + 8 * (len(hint_hs) - 1) + 28) if st.hints else 0
        phone_w, phone_h = 66, 112
        total = (phone_h + 26 + title_h + (8 + sub_h if sub_h else 0) + (26 + 42 if st.action else 0)
                 + (30 + hints_h if hints_h else 0))
        y = max(16.0, (h - total) / 2)

        # yumshoq yorug'lik (holat rangida; ulanmagan holatda yo'q) va telefon rasmi
        cx = w / 2
        if st.kind != "idle":
            glow = QRadialGradient(QPointF(cx, y + phone_h / 2), 120)
            c = QColor(accent)
            c.setAlpha(38)
            glow.setColorAt(0, c)
            c.setAlpha(0)
            glow.setColorAt(1, c)
            p.fillRect(QRectF(cx - 130, y + phone_h / 2 - 130, 260, 260), glow)
        phone = QRectF(cx - phone_w / 2, y, phone_w, phone_h)
        p.setPen(QPen(QColor("#3a414b"), 2.4))
        p.setBrush(QColor("#13161b"))
        p.drawRoundedRect(phone, 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#2a2f37"))
        p.drawRoundedRect(QRectF(cx - 9, y + 7, 18, 4), 2, 2)          # dinamik joyi
        self._paint_badge(p, st.kind, accent, QPointF(cx, y + phone_h / 2 + 4))
        y += phone_h + 26

        p.setPen(QColor(TEXT))
        p.setFont(title_f)
        p.drawText(QRectF(x0, y, col_w, title_h), center, st.title)
        y += title_h
        if sub_h:
            y += 8
            p.setPen(QColor(MUTED))
            p.setFont(sub_f)
            p.drawText(QRectF(x0, y, col_w, sub_h), center, st.subtitle)
            y += sub_h

        self._action_rect = QRectF()
        if st.action:
            y += 26
            bw = max(168, QFontMetrics(act_f).horizontalAdvance(st.action) + 56)
            r = QRectF(cx - bw / 2, y, bw, 42)
            self._action_rect = r
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#22c55e" if self._action_hover else "#16a34a"))
            p.drawRoundedRect(r, 21, 21)
            p.setPen(QColor("#ffffff"))
            p.setFont(act_f)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, st.action)
            y += 42

        if hints_h:
            y += 30
            card = QRectF(x0, y, col_w, hints_h)
            p.setPen(QPen(QColor("#1f242b"), 1))
            p.setBrush(QColor("#111419"))
            p.drawRoundedRect(card, 12, 12)
            p.setFont(hint_f)
            ty = y + 14
            for text, th in zip(st.hints, hint_hs):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#4b5563"))
                p.drawEllipse(QPointF(x0 + 20, ty + hint_fm.height() / 2), 2.2, 2.2)
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(x0 + 30, ty, hint_w - 14, th), wrap, text)
                ty += th + 8

    def _paint_badge(self, p: QPainter, kind: str, accent: QColor, c: QPointF) -> None:
        """Telefon ichidagi holat belgisi."""
        if kind == "busy":                             # aylanayotgan yoy
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#1e2a3d"), 4))
            p.drawEllipse(c, 16, 16)
            pen = QPen(accent, 4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(QRectF(c.x() - 16, c.y() - 16, 32, 32), -self._spin * 16, 100 * 16)
            return
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        if kind == "ready":                            # ▶ — ulanishga tayyor
            p.drawEllipse(c, 18, 18)
            p.setBrush(QColor("#ffffff"))
            p.drawPolygon(QPolygonF([QPointF(c.x() - 5, c.y() - 8), QPointF(c.x() - 5, c.y() + 8),
                                     QPointF(c.x() + 8, c.y())]))
        elif kind in ("wait", "error"):                # ! — e'tibor kerak
            p.drawEllipse(c, 18, 18)
            p.setBrush(QColor("#ffffff"))
            p.drawRoundedRect(QRectF(c.x() - 2, c.y() - 10, 4, 12), 2, 2)
            p.drawEllipse(QPointF(c.x(), c.y() + 7), 2.4, 2.4)
        else:                                          # idle — kabel uchi (ulanmagan)
            pen = QPen(accent, 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for dx in (-6, 6):
                p.drawLine(QPointF(c.x() + dx, c.y() - 12), QPointF(c.x() + dx, c.y() - 4))
            p.drawRoundedRect(QRectF(c.x() - 11, c.y() - 4, 22, 12), 4, 4)
            p.drawLine(QPointF(c.x(), c.y() + 8), QPointF(c.x(), c.y() + 16))

    def _paint(self, p: QPainter) -> None:
        p.fillRect(self.rect(), QColor(BG))
        frame = self._frame_provider()   # (QImage, xotira) — chizish tugaguncha ushlab turamiz
        img = frame[0] if frame else None
        if img is None or img.isNull():
            self._target = QRectF()
            self._paint_empty(p)
            return
        self._action_rect = QRectF()
        iw, ih = img.width(), img.height()
        ww, wh = self.width(), self.height()
        scale = min(ww / iw, wh / ih)
        tw, th = iw * scale, ih * scale
        self._target = QRectF((ww - tw) / 2, (wh - th) / 2, tw, th)
        self._frame_size = (iw, ih)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawImage(self._target, img)

    if USING_OPENGL:
        def paintGL(self) -> None:
            p = QPainter(self)
            self._paint(p)
            p.end()
    else:
        def paintEvent(self, _event) -> None:
            p = QPainter(self)
            self._paint(p)
            p.end()

    # ------------------------------------------------------------ koordinatalar
    def _map(self, pos: QPointF, clamp: bool) -> Optional[tuple[int, int]]:
        if self._target.isEmpty():
            return None
        if not clamp and not self._target.contains(pos):
            return None
        fw, fh = self._frame_size
        x = (pos.x() - self._target.x()) * fw / self._target.width()
        y = (pos.y() - self._target.y()) * fh / self._target.height()
        return int(min(max(x, 0), fw - 1)), int(min(max(y, 0), fh - 1))

    # ------------------------------------------------------------ sichqoncha
    def mousePressEvent(self, e: QMouseEvent) -> None:
        self.setFocus()
        button = e.button()
        if (button == Qt.MouseButton.LeftButton and self._target.isEmpty()
                and self._action_rect.contains(e.position())):
            self.action_clicked.emit()
            return
        if button == Qt.MouseButton.LeftButton:
            pt = self._map(e.position(), clamp=False)
            if pt:
                self._dragging = True
                self.touch.emit(MotionAction.DOWN, *pt)
        elif button == Qt.MouseButton.RightButton:
            self.back_requested.emit()
        elif button == Qt.MouseButton.MiddleButton:
            self.home_requested.emit()

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        if self._target.isEmpty():                   # bo'sh ekran: faqat tugma ustida qo'l belgisi
            hover = self._action_rect.contains(e.position())
            if hover != self._action_hover:
                self._action_hover = hover
                self.update()
            self.setCursor(Qt.CursorShape.PointingHandCursor if hover else Qt.CursorShape.ArrowCursor)
            return
        if self.cursor().shape() != Qt.CursorShape.PointingHandCursor:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        if self._dragging:
            pt = self._map(e.position(), clamp=True)
            if pt:
                self.touch.emit(MotionAction.MOVE, *pt)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            pt = self._map(e.position(), clamp=True)
            if pt:
                self.touch.emit(MotionAction.UP, *pt)

    def wheelEvent(self, e: QWheelEvent) -> None:
        pt = self._map(e.position(), clamp=False)
        if pt:
            d = e.angleDelta()
            self.scroll.emit(*pt, d.x() / 120.0, d.y() / 120.0)

    # ------------------------------------------------------------ klaviatura
    def keyPressEvent(self, e: QKeyEvent) -> None:
        self.key_event.emit(e, True)

    def keyReleaseEvent(self, e: QKeyEvent) -> None:
        self.key_event.emit(e, False)

    def focusNextPrevChild(self, _next: bool) -> bool:
        return False  # Tab tugmasi fokusni almashtirmasin, telefonga borsin
