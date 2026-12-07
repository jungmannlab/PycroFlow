"""A tiny dependency-free sparkline: a rolling line plot of recent values.

Used by the Imaging tab to visualise z-drive / PFS-offset drift over a run
without pulling in a plotting dependency. Push values with :meth:`push`; the
widget keeps the last ``capacity`` points and repaints a normalised polyline
(min…max auto-scaled) with the latest value highlighted.
"""

from collections import deque

from PyQt6.QtCore import QPointF
from PyQt6.QtGui import QPainter, QPen, QColor
from PyQt6.QtWidgets import QWidget


class Sparkline(QWidget):
    def __init__(self, capacity=120, color="#1565c0", parent=None):
        super().__init__(parent)
        self._values = deque(maxlen=max(2, int(capacity)))
        self._color = QColor(color)
        self.setMinimumHeight(28)
        self.setMinimumWidth(80)

    def push(self, value):
        """Append a numeric sample (ignored if value is None / non-numeric)."""
        try:
            self._values.append(float(value))
        except (TypeError, ValueError):
            return
        self.update()

    def clear(self):
        self._values.clear()
        self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        h = self.height()
        pad = 2.0
        # Baseline so an empty/flat series still reads as "no drift".
        painter.setPen(QPen(QColor("#dddddd"), 1))
        painter.drawLine(int(pad), h // 2, int(w - pad), h // 2)
        values = list(self._values)
        if len(values) < 2:
            return
        vmin = min(values)
        vmax = max(values)
        span = vmax - vmin
        if span <= 0:
            span = 1.0  # flat line: draw it centred
        n = len(values)
        xw = (w - 2 * pad) / (n - 1)
        yh = h - 2 * pad

        def _pt(i, v):
            x = pad + i * xw
            # invert y (0 at top); higher value → higher on screen
            y = pad + yh * (1.0 - (v - vmin) / span)
            return QPointF(x, y)

        painter.setPen(QPen(self._color, 1.5))
        prev = _pt(0, values[0])
        for i in range(1, n):
            cur = _pt(i, values[i])
            painter.drawLine(prev, cur)
            prev = cur
        # Highlight the latest sample.
        painter.setPen(QPen(self._color, 1))
        painter.setBrush(self._color)
        last = _pt(n - 1, values[-1])
        painter.drawEllipse(last, 2.0, 2.0)
