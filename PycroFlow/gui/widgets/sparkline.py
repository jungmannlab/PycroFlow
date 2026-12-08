"""A tiny dependency-free drift plot: a rolling time-series line with axes.

Used by the Imaging tab to visualise z-drive / PFS-offset drift over a run
without a plotting dependency. Push ``(value, timestamp)`` samples with
:meth:`push`; the widget keeps the last ``capacity`` points, auto-scales the y
range, draws the polyline over a selectable time ``window``, and labels the
x-axis (relative time, e.g. ``-5m`` … ``now``) and the y-axis (min / max).
"""

from collections import deque

from PyQt6.QtCore import QPointF
from PyQt6.QtGui import QPainter, QPen, QColor, QFont
from PyQt6.QtWidgets import QWidget


class DriftPlot(QWidget):
    def __init__(self, capacity=10800, color="#1565c0", parent=None):
        super().__init__(parent)
        # (timestamp_seconds, value) samples, oldest first.
        self._pts = deque(maxlen=max(2, int(capacity)))
        self._color = QColor(color)
        self._window_s = None  # None = show all samples
        self.setMinimumHeight(60)
        self.setMinimumWidth(120)
        f = QFont()
        f.setPointSize(7)
        self._font = f

    def push(self, value, timestamp):
        """Append a numeric sample at ``timestamp`` (seconds, monotonic)."""
        try:
            v = float(value)
            t = float(timestamp)
        except (TypeError, ValueError):
            return
        self._pts.append((t, v))
        self.update()

    def set_window(self, seconds):
        """Set the visible time window in seconds (None / 0 = show all)."""
        self._window_s = seconds if seconds and seconds > 0 else None
        self.update()

    def clear(self):
        self._pts.clear()
        self.update()

    def _visible(self):
        """Samples within the selected window, relative to the latest sample."""
        pts = list(self._pts)
        if not pts:
            return [], 0.0
        t_now = pts[-1][0]
        if self._window_s is not None:
            cutoff = t_now - self._window_s
            pts = [(t, v) for (t, v) in pts if t >= cutoff]
        return pts, t_now

    @staticmethod
    def _fmt_time(dt):
        """Format a negative-seconds offset (dt <= 0) as a short label."""
        dt = abs(dt)
        if dt < 90:
            return "-{:d}s".format(int(round(dt)))
        return "-{:.1f}m".format(dt / 60.0)

    def paintEvent(self, event):  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self._font)
        w = self.width()
        h = self.height()
        left = 42.0  # room for y labels
        bottom = 14.0  # room for x labels
        top = 2.0
        right = 4.0
        plot_w = max(1.0, w - left - right)
        plot_h = max(1.0, h - top - bottom)

        # Frame + baseline
        painter.setPen(QPen(QColor("#dddddd"), 1))
        painter.drawLine(
            int(left), int(top + plot_h), int(w - right), int(top + plot_h)
        )

        pts, t_now = self._visible()
        if len(pts) < 2:
            painter.setPen(QPen(QColor("#999999"), 1))
            painter.drawText(
                int(left + 4),
                int(top + plot_h / 2),
                "collecting…",
            )
            return

        vmin = min(v for _, v in pts)
        vmax = max(v for _, v in pts)
        span = vmax - vmin
        if span <= 0:
            span = 1.0
        t0 = pts[0][0]
        tspan = t_now - t0
        if tspan <= 0:
            tspan = 1.0

        def _pt(t, v):
            x = left + plot_w * ((t - t0) / tspan)
            y = top + plot_h * (1.0 - (v - vmin) / span)
            return QPointF(x, y)

        painter.setPen(QPen(self._color, 1.5))
        prev = _pt(*pts[0])
        for t, v in pts[1:]:
            cur = _pt(t, v)
            painter.drawLine(prev, cur)
            prev = cur
        painter.setBrush(self._color)
        painter.setPen(QPen(self._color, 1))
        painter.drawEllipse(_pt(*pts[-1]), 2.0, 2.0)

        # y-axis scale: evenly spaced gridlines + value labels (top..bottom).
        n_ticks = 3 if plot_h < 70 else 5
        for i in range(n_ticks):
            frac = i / (n_ticks - 1)  # 0 at top .. 1 at bottom
            y = top + plot_h * frac
            value = vmax - frac * (vmax - vmin)
            painter.setPen(QPen(QColor("#eeeeee"), 1))
            painter.drawLine(int(left), int(y), int(w - right), int(y))
            painter.setPen(QPen(QColor("#666666"), 1))
            # Nudge the top/bottom labels inside the widget so they're not clipped.
            ty = y + (8 if i == 0 else (0 if i == n_ticks - 1 else 3))
            painter.drawText(2, int(ty), "{:.2f}".format(value))

        # x-axis labels: window start (left) and "now" (right)
        painter.drawText(
            int(left),
            int(h - 2),
            self._fmt_time(t0 - t_now),
        )
        painter.drawText(
            int(w - right - 22),
            int(h - 2),
            "now",
        )


# Back-compat alias (the earlier axis-less name).
Sparkline = DriftPlot
