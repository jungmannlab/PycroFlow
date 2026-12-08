"""Imaging tab: connection + live focus/stage readout + manual PFS controls.

Shows live PFS state/status, PFS offset, z-drive, XY stage, exposure and
acquisition progress, with small sparklines of z-drive / PFS-offset drift. The
readout polls the MM Core only when the system is **idle**; while a run owns the
Core it shows the acquisition's own cached per-frame readings instead (so it
never contends with the orchestrator). Manual PFS controls (engage / set
offset) are idle-only — they write to the hardware.
"""

import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QGroupBox,
    QFormLayout,
    QPushButton,
    QDoubleSpinBox,
    QComboBox,
)

from PycroFlow.gui.widgets.sparkline import DriftPlot
from PycroFlow.gui.widgets.worker import run_in_background

# PFS status classification is shared with the imaging backend via
# PycroFlow.pfs_status (dependency-light — no pycromanager pulled in), so the
# colour coding never diverges from what the acquisition treats as in-focus.
from PycroFlow.pfs_status import is_healthy, is_unhealthy

#: Drift-plot time windows: (label, seconds; None = all).
_DRIFT_WINDOWS = (
    ("1 min", 60),
    ("5 min", 300),
    ("15 min", 900),
    ("All", None),
)
_DEFAULT_WINDOW_INDEX = 1  # 5 min


class ImagingTab(QWidget):
    #: Live-readout poll period (ms).
    POLL_MS = 500

    def __init__(
        self,
        system_service,
        on_connect=None,
        run_active=None,
        parent=None,
    ):
        super().__init__(parent)
        self._svc = system_service
        self._on_connect = on_connect
        # Callable -> bool: True while a run owns the Core (skip hardware reads).
        self._run_active = run_active or (lambda: False)
        self._poll_in_flight = False
        self._build_ui()
        self._timer = QTimer(self)
        self._timer.setInterval(self.POLL_MS)
        self._timer.timeout.connect(self._poll)

    # -- UI --------------------------------------------------------------------
    def _build_ui(self):
        layout = QVBoxLayout(self)

        status_box = QGroupBox("Imaging system")
        box_layout = QVBoxLayout(status_box)
        status_row = QHBoxLayout()
        connected = self._svc.imaging_system is not None
        self.status_label = QLabel(
            "connected" if connected else "not connected"
        )
        status_row.addWidget(self.status_label)
        status_row.addStretch()
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        status_row.addWidget(self.connect_btn)
        box_layout.addLayout(status_row)
        layout.addWidget(status_box)

        focus_box = QGroupBox("Live focus && stage")
        focus_layout = QVBoxLayout(focus_box)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.pfs_label = QLabel("—")
        form.addRow("PFS", self.pfs_label)
        self.offset_label = QLabel("—")
        form.addRow("PFS offset", self.offset_label)
        self.zdrive_label = QLabel("—")
        form.addRow("Z-drive", self.zdrive_label)
        self.xy_label = QLabel("—")
        form.addRow("XY stage", self.xy_label)
        self.exposure_label = QLabel("—")
        form.addRow("Exposure", self.exposure_label)
        self.acq_label = QLabel("idle")
        form.addRow("Acquisition", self.acq_label)
        self.runstart_label = QLabel("—")
        self.runstart_label.setStyleSheet("color: #777777;")
        self.runstart_label.setWordWrap(True)
        form.addRow("At run start", self.runstart_label)
        focus_layout.addLayout(form)

        window_row = QHBoxLayout()
        window_row.addWidget(QLabel("Drift window"))
        self.window_combo = QComboBox()
        for label, _seconds in _DRIFT_WINDOWS:
            self.window_combo.addItem(label)
        self.window_combo.setCurrentIndex(_DEFAULT_WINDOW_INDEX)
        self.window_combo.currentIndexChanged.connect(self._on_window_changed)
        window_row.addWidget(self.window_combo)
        window_row.addStretch()
        focus_layout.addLayout(window_row)

        spark = QFormLayout()
        self.zdrive_spark = DriftPlot(color="#1565c0")
        spark.addRow("Z-drive drift", self.zdrive_spark)
        self.offset_spark = DriftPlot(color="#6a1b9a")
        spark.addRow("PFS offset drift", self.offset_spark)
        focus_layout.addLayout(spark)
        self._on_window_changed(_DEFAULT_WINDOW_INDEX)

        # Manual PFS controls (idle-only — these write to the hardware).
        controls = QHBoxLayout()
        self.engage_btn = QPushButton("Engage PFS")
        self.engage_btn.clicked.connect(self._on_engage_clicked)
        controls.addWidget(self.engage_btn)
        controls.addWidget(QLabel("Set offset"))
        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setRange(-100000.0, 100000.0)
        self.offset_spin.setDecimals(2)
        controls.addWidget(self.offset_spin)
        self.set_offset_btn = QPushButton("Apply")
        self.set_offset_btn.clicked.connect(self._on_set_offset_clicked)
        controls.addWidget(self.set_offset_btn)
        controls.addStretch()
        focus_layout.addLayout(controls)
        layout.addWidget(focus_box)

        self.last_acq_label = QLabel("—")
        last_form = QFormLayout()
        last_form.addRow("Last acquisition", self.last_acq_label)
        layout.addLayout(last_form)
        layout.addStretch()

        self._update_controls_enabled()

    # -- lifecycle -------------------------------------------------------------
    def showEvent(self, event):  # noqa: N802 - Qt override
        super().showEvent(event)
        self._timer.start()
        self._poll()

    def hideEvent(self, event):  # noqa: N802 - Qt override
        super().hideEvent(event)
        self._timer.stop()

    def set_status_text(self, text):
        """Set the status label (e.g. 'connecting…') from the coordinator."""
        self.status_label.setText(text)

    def set_run_lock(self, locked):
        """Disable connect + manual controls while an experiment is running."""
        self.connect_btn.setEnabled(not locked)
        self._update_controls_enabled()

    def _update_controls_enabled(self):
        connected = self._svc.imaging_system is not None
        idle = not self._run_active()
        for btn in (self.engage_btn, self.set_offset_btn, self.offset_spin):
            btn.setEnabled(connected and idle)

    def _on_connect_clicked(self):
        if self._on_connect is not None:
            self._on_connect()

    def _on_window_changed(self, index):
        """Apply the selected drift-plot time window to both plots."""
        if 0 <= index < len(_DRIFT_WINDOWS):
            seconds = _DRIFT_WINDOWS[index][1]
            self.zdrive_spark.set_window(seconds)
            self.offset_spark.set_window(seconds)

    # -- live polling ----------------------------------------------------------
    def _poll(self):
        """Pull one focus/stage snapshot (off the GUI thread) and render it."""
        if self._poll_in_flight:
            return
        if self._svc.imaging_system is None:
            self.status_label.setText("not connected")
            self.acq_label.setText("idle")
            return
        self.status_label.setText("connected")
        allow_hardware = not self._run_active()
        self._poll_in_flight = True

        def work():
            return self._svc.imaging_live_state(allow_hardware=allow_hardware)

        run_in_background(
            self, work, on_done=self._apply_state, on_error=self._poll_done
        )

    def _poll_done(self, _):
        self._poll_in_flight = False

    def _apply_state(self, state):
        self._poll_in_flight = False
        if not state:
            return
        start = state.get("run_start") or {}
        self.pfs_label.setText(self._format_pfs(state))
        self.offset_label.setText(
            self._with_baseline(
                state.get("pfs_offset"), start.get("pfs_offset")
            )
        )
        self.zdrive_label.setText(
            self._with_baseline(
                state.get("zdrive"), start.get("zdrive"), unit=" µm"
            )
        )
        self.xy_label.setText(
            self._format_xy(state.get("xy"), start.get("xy"))
        )
        self.exposure_label.setText(self._fmt(state.get("exposure"), " ms"))
        self.runstart_label.setText(self._format_runstart(start))
        if state.get("acquiring"):
            cur = state.get("curr_frame") or 0
            tot = state.get("curr_n_frames") or 0
            self.acq_label.setText("acquiring {}/{} frames".format(cur, tot))
        else:
            self.acq_label.setText("idle")
        t = time.monotonic()
        self.zdrive_spark.push(state.get("zdrive"), t)
        self.offset_spark.push(state.get("pfs_offset"), t)
        last = state.get("last_dataset")
        if last:
            import os

            self.last_acq_label.setText(os.path.basename(str(last)))

    # -- manual controls -------------------------------------------------------
    def _on_engage_clicked(self):
        if self._svc.imaging_system is None or self._run_active():
            return
        self.engage_btn.setEnabled(False)

        def work():
            return self._svc.imaging_engage_pfs()

        def done(_):
            self._update_controls_enabled()
            self._poll()

        def err(exc):
            from PyQt6.QtWidgets import QMessageBox

            self._update_controls_enabled()
            QMessageBox.warning(
                self,
                "Engage PFS",
                "Could not engage PFS:\n\n{!r}".format(exc),
            )

        run_in_background(self, work, on_done=done, on_error=err)

    def _on_set_offset_clicked(self):
        if self._svc.imaging_system is None or self._run_active():
            return
        offset = self.offset_spin.value()
        self.set_offset_btn.setEnabled(False)

        def work():
            return self._svc.imaging_set_pfs_offset(offset)

        def done(_):
            self._update_controls_enabled()
            self._poll()

        def err(exc):
            from PyQt6.QtWidgets import QMessageBox

            self._update_controls_enabled()
            QMessageBox.warning(
                self,
                "Set PFS offset",
                "Could not set offset:\n\n{!r}".format(exc),
            )

        run_in_background(self, work, on_done=done, on_error=err)

    # -- coordinator hook ------------------------------------------------------
    def refresh(self):
        """Update connection state + controls (called on connect/disconnect)."""
        connected = self._svc.imaging_system is not None
        self.status_label.setText(
            "connected" if connected else "not connected"
        )
        if not connected:
            self.zdrive_spark.clear()
            self.offset_spark.clear()
        self._update_controls_enabled()
        self._poll()

    # -- formatting ------------------------------------------------------------
    @staticmethod
    def _fmt(value, unit=""):
        if value is None:
            return "—"
        try:
            return "{:.2f}{}".format(float(value), unit)
        except (TypeError, ValueError):
            return str(value)

    @staticmethod
    def _as_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _with_baseline(self, now, start, unit=""):
        """Format ``now`` and, when a run-start baseline exists, its delta.

        e.g. ``100.50 µm  (start 100.20, Δ+0.30)`` — Δ coloured when it exceeds
        a small threshold so drift from the Live-view focus is obvious.
        """
        text = self._fmt(now, unit)
        n = self._as_float(now)
        s = self._as_float(start)
        if n is None or s is None:
            return text
        delta = n - s
        return "{}  (start {:.2f}, Δ{:+.2f})".format(text, s, delta)

    def _format_xy(self, xy, start=None):
        if not xy:
            return "—"
        try:
            text = "{:.1f}, {:.1f} µm".format(float(xy[0]), float(xy[1]))
        except (TypeError, ValueError, IndexError):
            return str(xy)
        if start:
            try:
                dx = float(xy[0]) - float(start[0])
                dy = float(xy[1]) - float(start[1])
                text += "  (Δ{:+.1f}, {:+.1f})".format(dx, dy)
            except (TypeError, ValueError, IndexError):
                pass
        return text

    def _format_runstart(self, start):
        if not start:
            return "—"
        return "z-drive {} · PFS offset {} · XY {} · PFS {}".format(
            self._fmt(start.get("zdrive"), " µm"),
            self._fmt(start.get("pfs_offset")),
            self._format_xy(start.get("xy")),
            start.get("pfs_status") or "—",
        )

    def _format_pfs(self, state):
        status = state.get("pfs_status")
        pfs_state = state.get("pfs_state")
        text = str(status) if status is not None else "—"
        if status is None:
            color = "#777777"
        elif is_unhealthy(status):
            color = "#c62828"
        elif is_healthy(status):
            color = "#2e7d32"
        else:
            color = "#b8860b"
        suffix = ""
        if pfs_state is not None:
            suffix = "  ({})".format(pfs_state)
        self.pfs_label.setStyleSheet("color: {};".format(color))
        return "{}{}".format(text, suffix)
