"""A dependency-free multi-series plot of per-step protocol volumes.

Used by the Fluid tab to preview how the sample-chamber, waste and reservoir
volumes evolve across a compiled Run Sequence (see
:mod:`PycroFlow.protocols.volume_simulation`). Rendered with ``QPainter`` in the
V0.8 dark/gold theme so it needs no matplotlib/pyqtgraph dependency, matching
the existing :class:`PycroFlow.gui.widgets.sparkline.DriftPlot`.

Call :meth:`set_series` with one or more ``{name, color, values}`` series (the
``values`` are the cumulative volume after each step, x = step index) plus an
optional ``threshold`` (e.g. the sample capacity) drawn as a dashed line and the
imager-round boundaries (major x-axis ticks; steps are minor ticks). Hovering
shows the step and every series' value at that step.
"""

from PyQt6.QtCore import QPointF
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QToolTip, QWidget

from PycroFlow.protocols.timing import format_volume

#: A readable categorical palette for reservoir series on the dark background.
PALETTE = [
    "#d4af5a",
    "#6fb3d2",
    "#8bc98b",
    "#d98b8b",
    "#b69bd6",
    "#d6a96f",
    "#79c7bf",
    "#c77f9f",
    "#9fb36f",
    "#8f9bd6",
]


class VolumePlot(QWidget):
    def __init__(self, title="", y_unit="µl", parent=None):
        super().__init__(parent)
        self._title = title
        self._y_unit = y_unit
        self._series = []  # [{'name': str, 'color': str, 'values': [float]}]
        self._threshold = None
        self._threshold_label = ""
        self._rounds = []  # [(step_index, 'R1'), ...] major x-axis ticks
        self._placeholder = (
            "No protocol loaded — translate a design to preview."
        )
        self._hover = None  # step index under the cursor, or None
        self._current = None  # running fluid step index (live cursor), or None
        self._geom = None  # (left, plot_w, top, plot_h, nspan) from last paint
        self.setMinimumHeight(140)
        self.setMinimumWidth(240)
        self.setMouseTracking(True)
        f = QFont()
        f.setPointSize(7)
        self._font = f

    def set_series(
        self,
        series,
        threshold=None,
        threshold_label="",
        round_boundaries=None,
    ):
        """Replace the plotted series.

        Parameters
        ----------
        series : list of dict
            Each ``{'name': str, 'color': '#rrggbb', 'values': [float, ...]}``.
        threshold : float or None
            A horizontal reference line (e.g. the sample capacity), µl.
        threshold_label : str
            Short label drawn next to the threshold line.
        round_boundaries : list of (int, str) or None
            ``(step_index, label)`` per imager round — drawn as labelled major
            x-axis ticks (steps are the minor ticks).
        """
        self._series = [s for s in (series or []) if s.get("values")]
        self._threshold = threshold
        self._threshold_label = threshold_label or ""
        self._rounds = list(round_boundaries or [])
        self._hover = None
        self.update()

    def clear(self):
        self._series = []
        self._threshold = None
        self._rounds = []
        self._hover = None
        self._current = None
        self.update()

    def set_current_step(self, index):
        """Mark the running fluid step (a live cursor), or clear with ``None``."""
        if index != self._current:
            self._current = index
            self.update()

    def _n_steps(self):
        return max((len(s["values"]) - 1 for s in self._series), default=0)

    def _index_at(self, x):
        """Nearest step index for a widget x-coordinate, or None."""
        if self._geom is None or not self._series:
            return None
        left, plot_w, _top, _plot_h, nspan = self._geom
        frac = (x - left) / plot_w if plot_w else 0.0
        idx = int(round(frac * nspan))
        return max(0, min(self._n_steps(), idx))

    def mouseMoveEvent(self, event):  # noqa: N802 - Qt override
        idx = self._index_at(event.position().x())
        if idx != self._hover:
            self._hover = idx
            self.update()
        if idx is not None:
            parts = ["step {}".format(idx)]
            label = dict(self._rounds).get(idx)
            if label:
                parts[0] += " · {}".format(label)
            for s in self._series:
                vals = s["values"]
                if idx < len(vals):
                    parts.append(
                        "{}: {}".format(s["name"], format_volume(vals[idx]))
                    )
            QToolTip.showText(
                event.globalPosition().toPoint(), "\n".join(parts), self
            )

    def leaveEvent(self, event):  # noqa: N802 - Qt override
        if self._hover is not None:
            self._hover = None
            self.update()

    def _bounds(self):
        """(n_steps, vmax) across every series value and the threshold."""
        n = 0
        vmax = 0.0
        for s in self._series:
            vals = s["values"]
            n = max(n, len(vals) - 1)
            if vals:
                vmax = max(vmax, max(vals))
        if self._threshold is not None:
            vmax = max(vmax, float(self._threshold))
        return n, vmax

    def paintEvent(self, event):  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self._font)
        w = self.width()
        h = self.height()

        # Title (top-left).
        title_h = 0.0
        if self._title:
            painter.setPen(QPen(QColor("#d4af5a"), 1))
            painter.drawText(6, 12, self._title)
            title_h = 16.0

        if not self._series:
            painter.setPen(QPen(QColor("#9aa0ac"), 1))
            painter.drawText(
                10, int(max(title_h, 10) + h / 2 - title_h), self._placeholder
            )
            return

        # Legend (top, below the title) — colored swatch + series name, wrapped.
        legend_x = 6.0
        legend_y = title_h + 12.0
        line_h = 12.0
        for s in self._series:
            name = s.get("name", "")
            sw = 9.0
            tw = painter.fontMetrics().horizontalAdvance(name)
            if legend_x + sw + 4 + tw > w - 4:  # wrap
                legend_x = 6.0
                legend_y += line_h
            painter.fillRect(
                int(legend_x),
                int(legend_y - 7),
                int(sw),
                int(sw),
                QColor(s.get("color", "#d4af5a")),
            )
            painter.setPen(QPen(QColor("#c7cad2"), 1))
            painter.drawText(int(legend_x + sw + 4), int(legend_y), name)
            legend_x += sw + 4 + tw + 10
        legend_h = legend_y + 6.0

        left = 48.0  # y labels
        bottom = 22.0  # minor/major ticks + round labels
        top = legend_h
        right = 8.0
        plot_w = max(1.0, w - left - right)
        plot_h = max(1.0, h - top - bottom)

        n, vmax = self._bounds()
        if vmax <= 0:
            vmax = 1.0
        vmax *= 1.08  # headroom
        nspan = max(1, n)
        # Remember geometry so mouse-x maps to a step index for hover.
        self._geom = (left, plot_w, top, plot_h, nspan)

        def _pt(i, v):
            x = left + plot_w * (i / nspan)
            y = top + plot_h * (1.0 - v / vmax)
            return QPointF(x, y)

        # y gridlines + labels.
        for k in range(5):
            frac = k / 4.0
            y = top + plot_h * frac
            value = vmax * (1.0 - frac)
            painter.setPen(QPen(QColor("#24262c"), 1))
            painter.drawLine(int(left), int(y), int(w - right), int(y))
            painter.setPen(QPen(QColor("#6a6f7a"), 1))
            painter.drawText(2, int(y + 3), _fmt(value))

        # Threshold (capacity) line — dashed red, labelled.
        if self._threshold is not None and float(self._threshold) > 0:
            yv = top + plot_h * (1.0 - float(self._threshold) / vmax)
            pen = QPen(QColor("#e06c6c"), 1.4)
            pen.setStyle(pen.style().DashLine)
            painter.setPen(pen)
            painter.drawLine(int(left), int(yv), int(w - right), int(yv))
            if self._threshold_label:
                painter.setPen(QPen(QColor("#e06c6c"), 1))
                painter.drawText(
                    int(left + 4), int(yv - 2), self._threshold_label
                )

        # Series polylines.
        for s in self._series:
            vals = s["values"]
            if len(vals) < 2:
                continue
            painter.setPen(QPen(QColor(s.get("color", "#d4af5a")), 1.6))
            prev = _pt(0, vals[0])
            for i, v in enumerate(vals[1:], start=1):
                cur = _pt(i, v)
                painter.drawLine(prev, cur)
                prev = cur

        # x-axis: minor ticks per step, major ticks + labels per imager round.
        baseline = top + plot_h
        if nspan <= 80:  # skip minor ticks when too dense to read
            painter.setPen(QPen(QColor("#3a3d45"), 1))
            for i in range(n + 1):
                x = _pt(i, 0).x()
                painter.drawLine(
                    int(x), int(baseline), int(x), int(baseline + 3)
                )
        for idx, label in self._rounds:
            if idx < 0 or idx > n:
                continue
            x = _pt(idx, 0).x()
            painter.setPen(QPen(QColor("#33373f"), 1))  # faint round guide
            painter.drawLine(int(x), int(top), int(x), int(baseline))
            painter.setPen(QPen(QColor("#d4af5a"), 1))  # major tick + label
            painter.drawLine(int(x), int(baseline), int(x), int(baseline + 7))
            painter.drawText(int(x) - 7, int(baseline + 17), label)

        # Live cursor: a solid bright line at the running fluid step.
        if self._current is not None and 0 <= self._current <= n:
            cx = _pt(self._current, 0).x()
            painter.setPen(QPen(QColor("#f9e2af"), 2))
            painter.drawLine(int(cx), int(top), int(cx), int(baseline))

        # Hover: dashed cursor + a dot on each series at the hovered step.
        if self._hover is not None and 0 <= self._hover <= n:
            hx = _pt(self._hover, 0).x()
            pen = QPen(QColor("#9aa0ac"), 1)
            pen.setStyle(pen.style().DashLine)
            painter.setPen(pen)
            painter.drawLine(int(hx), int(top), int(hx), int(baseline))
            for s in self._series:
                vals = s["values"]
                if self._hover < len(vals):
                    color = QColor(s.get("color", "#d4af5a"))
                    painter.setBrush(color)
                    painter.setPen(QPen(color, 1))
                    painter.drawEllipse(
                        _pt(self._hover, vals[self._hover]), 2.6, 2.6
                    )


def _fmt(microliters):
    """Compact y-axis tick label (µl or ml)."""
    v = float(microliters or 0)
    if v < 1000:
        return "{:d}".format(int(round(v)))
    return "{:.1f}k".format(v / 1000.0)
