"""Kichik umumiy vidjetlar: aylanuvchi «kutilmoqda» belgisi."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget


class Spinner(QWidget):
    """Aylanuvchi yoy — faqat ko'rinib turganda aylanadi (yashirin bo'lsa protsessor yemaydi)."""

    def __init__(self, size: int = 40, color: str = "#3b82f6", parent=None):
        super().__init__(parent)
        self._size = size
        self._color = QColor(color)
        self._angle = 0
        self._timer = QTimer(self, interval=33, timeout=self._tick)
        self.setFixedSize(size, size)

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    def _tick(self) -> None:
        self._angle = (self._angle + 12) % 360
        self.update()

    def showEvent(self, e) -> None:
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e) -> None:
        self._timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(3.0, self._size / 10)
        r = QRectF(w, w, self._size - 2 * w, self._size - 2 * w)
        track = QColor(self._color)
        track.setAlpha(45)
        p.setPen(QPen(track, w))
        p.drawEllipse(r)
        pen = QPen(self._color, w)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(r, -self._angle * 16, 100 * 16)
        p.end()
