"""Fluid tab: tubing ops, manual control, and an emergency stop.

Sections:
* **Tubing operations** — fill / clean tubings.
* **Manual control** — a dropdown picks one of three pump operations (a single
  pump stroke, a pump move between an input and an output reservoir, or a full
  fluid move: the protocol's simultaneous inject + extract), with only the
  selected operation's controls shown; plus direct reservoir-valve routing and
  a pump-valve mover (switch a distribution-valve pump's port with no stroke).
* **STOP ALL MOVES** — a standalone emergency button.

All commands go through
:class:`PycroFlow.services.system_service.SystemService` so the tab never
reaches into private attributes of the fluid system.
"""

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QGroupBox,
    QFormLayout,
    QComboBox,
    QDialog,
    QMessageBox,
    QScrollArea,
    QSplitter,
    QStackedWidget,
)

from PycroFlow.gui.widgets.worker import run_in_background
from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic
from PycroFlow.gui.widgets.clean_dialog import CleaningDialog
from PycroFlow.gui.widgets.volume_plot import VolumePlot, PALETTE

#: How often (ms) the live schematic re-reads cached valve/syringe state. The
#: read issues no serial traffic, so this can stay brisk during a run.
_SCHEMATIC_POLL_MS = 120

_STOP_STYLE = (
    "background-color: #b00000; color: white; font-weight: bold; "
    "padding: 8px;"
)


class FluidTab(QWidget):
    #: Per-step messages for a long fluid op (clean / fill), emitted from the
    #: background worker and delivered (queued) to the GUI thread for the
    #: status bar. Carries the full, op-prefixed message.
    _op_step = pyqtSignal(str)

    def __init__(
        self,
        system_service,
        on_connect=None,
        fluid_progress=None,
        experiment_service=None,
        parent=None,
    ):
        super().__init__(parent)
        self._svc = system_service
        # Optional: lets the tab preview per-step volumes from the loaded
        # protocol + design (sample overflow risk). None = no volume preview.
        self._exp = experiment_service
        self._on_connect = on_connect
        # Callable -> (elapsed, estimate, label) for the running fluid step, or
        # None. Drives the smooth syringe animation on the schematic.
        self._fluid_progress = fluid_progress
        self._busy = False
        self._op_step.connect(self._on_op_step)
        # Manual schematic toggles are blocked while the orchestrator runs.
        self._run_locked = False
        self._build_ui()
        # Buttons disabled while a fluid op runs in the background (the serial
        # bus serves one operation at a time). STOP stays enabled.
        self._busy_buttons = [
            self.fill_btn,
            self.clean_btn,
            self.stroke_btn,
            self.move_btn,
            self.full_btn,
            self.valve_btn,
            self.pump_valve_btn,
            self.open_valves_btn,
            self.close_valves_btn,
        ]

    def _build_ui(self):
        outer = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter)

        # --- left: the controls column (scrollable so the schematic keeps
        # its width on small windows).
        controls = QWidget()
        layout = QVBoxLayout(controls)

        # --- status + connect
        status_box = QGroupBox("Fluid system")
        status_row = QHBoxLayout(status_box)
        connected = self._svc.fluid_system is not None
        self.status_label = QLabel(
            "connected" if connected else "not connected"
        )
        status_row.addWidget(self.status_label)
        status_row.addStretch()
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        status_row.addWidget(self.connect_btn)
        layout.addWidget(status_box)

        layout.addWidget(self._build_tubing_group())
        layout.addWidget(self._build_manual_group())

        # --- emergency stop (standalone)
        self.stop_btn = QPushButton("STOP ALL MOVES")
        self.stop_btn.setStyleSheet(_STOP_STYLE)
        self.stop_btn.clicked.connect(self._on_stop)
        layout.addWidget(self.stop_btn)
        layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(controls)
        splitter.addWidget(scroll)

        # --- right: live wiring / valve-state schematic.
        schematic_box = QGroupBox("Live wiring && valve state")
        sbl = QVBoxLayout(schematic_box)
        self.schematic = FluidSchematic()
        # Clicking a port toggles that ibidi channel; clicking a pump toggles
        # its syringe valve — both raw, ignoring reservoir routing.
        self.schematic.channel_clicked.connect(self._on_channel_clicked)
        self.schematic.pump_clicked.connect(self._on_pump_clicked)
        sbl.addWidget(self.schematic)
        sbl.addWidget(
            self._hint(
                "Click a port to toggle that ibidi channel open/closed; click a "
                "pump to flip its valve (in ↔ out). Raw overrides — routing is "
                "ignored."
            )
        )
        # Stack the schematic over a volume-preview panel so the critical
        # sample curve is always visible, not buried under the controls.
        right_split = QSplitter(Qt.Orientation.Vertical)
        right_split.addWidget(schematic_box)
        right_split.addWidget(self._build_volume_box())
        right_split.setStretchFactor(0, 1)
        right_split.setStretchFactor(1, 1)
        right_split.setSizes([360, 320])
        splitter.addWidget(right_split)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([420, 560])

        # Poll cached valve/syringe state (no serial I/O) so the schematic
        # stays live, including while the orchestrator owns the bus.
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_SCHEMATIC_POLL_MS)
        self._poll_timer.timeout.connect(self._refresh_schematic_state)
        self._poll_timer.start()
        self._reload_topology()
        # Apply the initial reservoir selection's highlight now the schematic
        # exists (during control construction it did not yet).
        self._update_route_hint()
        self.refresh_volumes()

    @staticmethod
    def _hint(text):
        """A small grey explanatory line to sit under a group's controls."""
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color: gray;")
        return label

    # --- volume preview -------------------------------------------------
    def _build_volume_box(self):
        """A panel previewing per-step volumes of the loaded protocol."""
        box = QGroupBox("Volumes over protocol (preview)")
        lay = QVBoxLayout(box)
        self._vol_status = QLabel(
            "Translate a design to preview sample / reservoir volumes."
        )
        self._vol_status.setWordWrap(True)
        self._vol_status.setStyleSheet("color: #9aa0ac;")
        lay.addWidget(self._vol_status)
        self.reservoir_plot = VolumePlot(title="Reservoirs + waste")
        self.sample_plot = VolumePlot(title="Sample chamber")
        # The sample is the critical, overflow-prone curve: give it its own
        # plot with more height so it is never buried among the reservoir lines.
        lay.addWidget(self.reservoir_plot, 2)
        lay.addWidget(self.sample_plot, 3)
        return box

    @staticmethod
    def _reservoir_label_map(design):
        """Map reservoir id -> human label from the design (names + specials)."""
        names = {}
        settings = ((design or {}).get("fluid") or {}).get("settings") or {}
        for key, val in (settings.get("reservoir_names") or {}).items():
            try:
                if val:
                    names[int(key)] = val
            except (TypeError, ValueError):
                continue
        # special_names are stored name -> id; don't clobber a real name.
        for name, rid in (settings.get("special_names") or {}).items():
            try:
                names.setdefault(int(rid), name)
            except (TypeError, ValueError):
                continue
        return names

    def refresh_volumes(self):
        """Recompute the volume preview from the loaded protocol + design.

        No-op when the tab has no experiment service. Clears the plots when no
        protocol is loaded yet.
        """
        if self._exp is None:
            return
        protocol = getattr(self._exp, "protocol", None)
        design = getattr(self._exp, "experiment_design", None) or {}
        entries = ((protocol or {}).get("fluid") or {}).get("protocol_entries")
        if not entries:
            self._vol_trace = None
            self.reservoir_plot.clear()
            self.sample_plot.clear()
            self._vol_status.setText(
                "Translate a design to preview sample / reservoir volumes."
            )
            self._vol_status.setStyleSheet("color: #9aa0ac;")
            return

        settings = ((design.get("fluid") or {}).get("settings")) or {}
        try:
            capacity = settings.get("sample_capacity")
            capacity = float(capacity) if capacity else None
        except (TypeError, ValueError):
            capacity = None
        # Match the builder's overflow gate: a non-positive capacity is "no
        # check", not a real limit.
        if capacity is not None and capacity <= 0:
            capacity = None
        try:
            initial = float(settings.get("sample_initial_volume") or 0)
        except (TypeError, ValueError):
            initial = 0.0

        from PycroFlow.protocols.timing import format_volume
        from PycroFlow.protocols.volume_simulation import (
            round_boundaries,
            simulate_volumes,
        )

        trace = simulate_volumes(
            protocol, sample_initial=initial, sample_capacity=capacity
        )
        # Kept for the schematic's live sample-level gauge (fed per step).
        self._vol_trace = trace
        self._vol_capacity = capacity
        rounds = round_boundaries(protocol)
        labels = self._reservoir_label_map(design)

        reservoir_series = []
        for i, (rid, vals) in enumerate(
            sorted(
                trace.reservoirs.items(),
                key=lambda kv: (kv[0] is None, kv[0]),
            )
        ):
            name = labels.get(rid) or "res {}".format(rid)
            reservoir_series.append(
                {
                    "name": name,
                    "color": PALETTE[i % len(PALETTE)],
                    "values": vals,
                }
            )
        reservoir_series.append(
            {"name": "waste", "color": "#9aa0ac", "values": trace.waste}
        )
        # Overlay the sample level on the overview too (it reads small against
        # the reservoir/waste totals, so it doubles as a low-volume indicator).
        reservoir_series.append(
            {"name": "sample", "color": "#f9e2af", "values": trace.sample}
        )
        self.reservoir_plot.set_series(
            reservoir_series, round_boundaries=rounds
        )

        thr_label = (
            "capacity {}".format(format_volume(capacity)) if capacity else ""
        )
        self.sample_plot.set_series(
            [{"name": "sample", "color": "#f9e2af", "values": trace.sample}],
            threshold=capacity,
            threshold_label=thr_label,
            round_boundaries=rounds,
        )

        over = trace.overflow_amount()
        if over > 0:
            self._vol_status.setText(
                "⚠ Sample overflow: peaks at {} — {} over the {} "
                "capacity.".format(
                    format_volume(trace.sample_peak),
                    format_volume(over),
                    format_volume(capacity),
                )
            )
            self._vol_status.setStyleSheet(
                "color: #e06c6c; font-weight: bold;"
            )
        else:
            msg = "Sample peaks at {}.".format(
                format_volume(trace.sample_peak)
            )
            if capacity:
                msg += " Capacity {}.".format(format_volume(capacity))
            else:
                msg += " Set a sample capacity to enable the overflow check."
            self._vol_status.setText(msg)
            self._vol_status.setStyleSheet("color: #9aa0ac;")

    def _build_tubing_group(self):
        box = QGroupBox("Tubing operations")
        outer = QVBoxLayout(box)
        row = QHBoxLayout()
        self.fill_btn = QPushButton("Fill tubings")
        self.clean_btn = QPushButton("Clean tubings")
        self.fill_btn.setToolTip(
            "Prime every tubing segment of the experiment's reservoirs, so "
            "no air or old liquid is left between reservoir and sample."
        )
        self.clean_btn.setToolTip(
            "Run the cleaning procedure through the design's cleaning "
            "reservoirs. Needles must sit in the same container first."
        )
        row.addWidget(self.fill_btn)
        row.addWidget(self.clean_btn)
        row.addStretch()
        outer.addLayout(row)
        outer.addWidget(
            self._hint(
                "Whole-system procedures over the reservoirs the loaded "
                "experiment design uses — not the full setup manifold."
            )
        )
        # Advisory estimate of the cleaning liquid the design would need.
        self.clean_volume_hint = self._hint("")
        outer.addWidget(self.clean_volume_hint)
        self.fill_btn.clicked.connect(self._on_fill)
        self.clean_btn.clicked.connect(self._on_clean)
        self._refresh_clean_estimate()
        return box

    def _refresh_clean_estimate(self):
        """Update the advisory 'cleaning liquid required' hint."""
        hint = getattr(self, "clean_volume_hint", None)
        if hint is None:
            return
        try:
            vol = self._svc.estimate_cleaning_volume()
        except Exception:  # pragma: no cover - estimate is best-effort
            vol = None
        if isinstance(vol, (int, float)) and not isinstance(vol, bool):
            hint.setText(
                "Estimated cleaning liquid required: ~{:.0f} µl "
                "(per cleaning tank, advisory).".format(vol)
            )
        else:
            hint.setText("")

    def _build_manual_group(self):
        box = QGroupBox("Manual control")
        outer = QVBoxLayout(box)

        # Operation selector: the three pump operations share one slot via a
        # stack, so only the selected operation's controls show. Keeps the tab
        # uncluttered — picking "Full fluid move" hides the stroke/move forms.
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Operation"))
        self.mode_select = QComboBox()
        self.mode_select.addItems(
            [
                "Single pump stroke",
                "Pump move (input → output reservoir)",
                "Full fluid move (inject + extract)",
            ]
        )
        self.mode_select.setToolTip(
            "Which manual pump operation to show: a single syringe stroke, a "
            "pump move between two reservoirs, or a full fluid move (pump_a "
            "injects from a reservoir while pump_out extracts to waste — the "
            "same two-pump exchange a protocol 'inject' step performs)."
        )
        mode_row.addWidget(self.mode_select)
        mode_row.addStretch()
        outer.addLayout(mode_row)

        self.mode_stack = QStackedWidget()
        self.mode_stack.addWidget(self._build_stroke_panel())
        self.mode_stack.addWidget(self._build_move_panel())
        self.mode_stack.addWidget(self._build_full_move_panel())
        self.mode_select.currentIndexChanged.connect(
            self.mode_stack.setCurrentIndex
        )
        outer.addWidget(self.mode_stack)

        # Valve routing stays visible for every mode: the pump operations
        # above draw from / push to wherever the valves currently point.
        outer.addWidget(self._build_valve_group())
        outer.addWidget(self._build_pump_valve_group())
        self._refresh_reservoirs()
        return box

    def _build_stroke_panel(self):
        # Single pump stroke — one syringe movement (draw OR expel), not a
        # full pickup+dispense cycle.
        stroke = QGroupBox("Single pump stroke")
        sform = QFormLayout(stroke)
        self.stroke_pump = QComboBox()
        self.stroke_pump.addItems(["pump_a", "pump_out"])
        self.stroke_vol = QLineEdit("100")
        self.stroke_vel = QLineEdit()
        self.stroke_vel.setPlaceholderText("default")
        # Action is the single movement; port is which syringe valve side it
        # moves through. Stored (label -> action) so the handler stays terse.
        self.stroke_action = QComboBox()
        self.stroke_action.addItem("Draw (pickup)", "pickup")
        self.stroke_action.addItem("Expel (dispense)", "dispense")
        # Port carries its value as item data: "in"/"out" are the Y-valve
        # sides (resolved through the pump's input_pos/output_pos), while
        # 1–8 address a distribution valve's ports directly.
        self.stroke_port = self._make_valve_pos_combo()
        self.stroke_pump.setToolTip(
            "pump_a drives liquid from a reservoir to the sample; "
            "pump_out is the extraction (waste) pump."
        )
        self.stroke_vol.setToolTip(
            "Volume for the single stroke. Must not exceed the syringe "
            "capacity — one stroke is one syringe movement, never split."
        )
        self.stroke_vel.setToolTip(
            "Blank uses the design's max_velocity. The pump rejects values "
            "outside its own range — check errors.log if nothing moves."
        )
        self.stroke_action.setToolTip(
            "A single syringe movement: 'Draw' aspirates into the syringe, "
            "'Expel' dispenses out of it. One stroke only — not a round trip."
        )
        self.stroke_port.setToolTip(
            "Which syringe valve position the stroke moves through. 'in' = the "
            "reservoir side (as currently routed), 'out' = the sample/waste "
            "side — the only two choices on a 2-port Y valve. On a "
            "distribution-valve pump, 1–8 address a port directly."
        )
        sform.addRow("Pump", self.stroke_pump)
        sform.addRow("Volume (µL)", self.stroke_vol)
        sform.addRow("Velocity (µL/min)", self.stroke_vel)
        sform.addRow("Action", self.stroke_action)
        sform.addRow("Port", self.stroke_port)
        self.stroke_btn = QPushButton("Run stroke")
        sform.addRow(self.stroke_btn)
        sform.addRow(
            self._hint(
                "One syringe movement only — it does NOT change reservoir "
                "routing, so it draws from / pushes to wherever the valves "
                'currently point. Use "Set valves to reservoir" below first.'
            )
        )
        self.stroke_btn.clicked.connect(self._on_stroke)
        return stroke

    def _build_move_panel(self):
        # Pump move between reservoirs
        move = QGroupBox("Pump move (input → output reservoir)")
        mform = QFormLayout(move)
        self.move_pump = QComboBox()
        self.move_pump.addItems(["pump_a", "pump_out"])
        self.move_vol = QLineEdit("100")
        self.move_vel = QLineEdit()
        self.move_vel.setPlaceholderText("default")
        self.move_pickup_res = QLineEdit()
        self.move_pickup_res.setPlaceholderText("reservoir id (optional)")
        self.move_dispense_res = QLineEdit()
        self.move_dispense_res.setPlaceholderText("reservoir id (optional)")
        # Pickup / dispense through a chosen valve position. The options depend
        # on the selected pump's valve (rebuilt by _refresh_move_dir_options):
        # a distribution valve exposes ports 1-8, a Y / single valve only the
        # 'in'/'out' sides. Value carried as item data (str for in/out, int for
        # a port).
        self.move_pickup_dir = QComboBox()
        self.move_dispense_dir = QComboBox()
        self.move_pickup_res.setToolTip(
            "Reservoir id to route to before each pickup. Leave blank to "
            "keep the current routing. Only reservoirs the loaded design "
            "uses can be routed to here. Routing a reservoir needs the pickup "
            "dir on the input side ('in')."
        )
        self.move_dispense_res.setToolTip(
            "Reservoir id to route to before each dispense. Leave blank to "
            "keep the current routing. Routing a reservoir needs the dispense "
            "dir on the input side ('in')."
        )
        dir_tip = (
            "Which valve position this half of the move goes through. 'in' = "
            "the reservoir/manifold side, 'out' = the sample/waste side (the "
            "only two choices on a 2-port Y valve). On a distribution-valve "
            "pump, 1-8 address a port directly."
        )
        self.move_pickup_dir.setToolTip(dir_tip)
        self.move_dispense_dir.setToolTip(dir_tip)
        self.move_vol.setToolTip(
            "Total volume, split into syringe-sized strokes; the valves are "
            "re-routed for every pickup and dispense of each stroke."
        )
        self.move_vel.setToolTip("Blank uses the design's max_velocity.")
        mform.addRow("Pump", self.move_pump)
        mform.addRow("Volume (µL)", self.move_vol)
        mform.addRow("Velocity (µL/min)", self.move_vel)
        mform.addRow("Pickup reservoir", self.move_pickup_res)
        mform.addRow("Dispense reservoir", self.move_dispense_res)
        mform.addRow("Pickup dir", self.move_pickup_dir)
        mform.addRow("Dispense dir", self.move_dispense_dir)
        self.move_btn = QPushButton("Run move")
        mform.addRow(self.move_btn)
        mform.addRow(
            self._hint(
                "Sets the valves itself, repeating per syringe stroke; anything "
                "already in the syringe is dispensed first. Pick a reservoir "
                "and its pump_a direction is filled in from the setup — its own "
                "port if wired directly on pump_a's valve, else 'in' (routed "
                "through the multiplexer). Or pick a port / in / out directly."
            )
        )
        # The routing is known from the setup, so picking a reservoir auto-
        # selects pump_a's direction: its own port when wired directly on
        # pump_a's valve, else 'in' (reached through the multiplexer). Left
        # editable so a raw port can still be chosen.
        self.move_pickup_res.textChanged.connect(
            lambda: self._sync_move_dir(
                self.move_pickup_res, self.move_pickup_dir
            )
        )
        self.move_dispense_res.textChanged.connect(
            lambda: self._sync_move_dir(
                self.move_dispense_res, self.move_dispense_dir
            )
        )
        # Offer ports 1-8 only for a distribution-valve pump; a Y-valve pump
        # (e.g. pump_out) gets just in/out. Rebuilt when the pump changes.
        self.move_pump.currentTextChanged.connect(
            self._refresh_move_dir_options
        )
        self._refresh_move_dir_options()
        self.move_btn.clicked.connect(self._on_move)
        return move

    def _refresh_move_dir_options(self):
        """Rebuild the Pump-move dir dropdowns for the selected pump's valve."""
        with_ports = self._svc.pump_is_distribution_valve(
            self.move_pump.currentText()
        )
        for combo, default in (
            (self.move_pickup_dir, "in"),
            (self.move_dispense_dir, "out"),
        ):
            prev = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("in", "in")
            combo.addItem("out", "out")
            if with_ports:
                for n in range(1, 9):
                    combo.addItem(str(n), n)
            idx = combo.findData(prev)
            combo.setCurrentIndex(idx if idx >= 0 else combo.findData(default))
            combo.blockSignals(False)

    def _sync_move_dir(self, res_edit, dir_combo):
        """Auto-select a Pump-move dir from the chosen reservoir's routing.

        Only pump_a carries reservoirs; for a Y-valve pump (pump_out) the
        reservoir fields don't route, so leave the direction alone.
        """
        if self.move_pump.currentText() != "pump_a":
            return
        txt = res_edit.text().strip()
        if not txt:
            return
        try:
            rid = int(txt)
        except ValueError:
            return
        pos = self._svc.pump_a_move_dir(rid)
        if pos is None:
            return
        idx = dir_combo.findData(pos)
        if idx >= 0:
            dir_combo.setCurrentIndex(idx)

    def _make_valve_pos_combo(self):
        """A valve-position dropdown: 'in'/'out' plus ports 1-8 as item data.

        'in'/'out' carry their string; a port carries its int. Shared by the
        single-stroke, pump-valve and pump-move controls so a distribution
        valve's ports are selectable everywhere a valve position is chosen.
        """
        combo = QComboBox()
        combo.addItem("in", "in")
        combo.addItem("out", "out")
        for n in range(1, 9):
            combo.addItem(str(n), n)
        return combo

    def _build_full_move_panel(self):
        # Full fluid move: the protocol's inject done manually — pump_a drives
        # liquid from a reservoir to the sample while pump_out simultaneously
        # extracts from the sample to waste.
        full = QGroupBox("Full fluid move (inject + extract)")
        fform = QFormLayout(full)
        # Reservoir to inject from — the setup's manifold, like the valve
        # dropdown, so the plumbing can be exercised beyond the design's set.
        self.full_res = QComboBox()
        self.full_vol = QLineEdit("100")
        self.full_vel = QLineEdit()
        self.full_vel.setPlaceholderText("default")
        self.full_ef = QLineEdit()
        self.full_ef.setPlaceholderText("default")
        self.full_res.setToolTip(
            "Reservoir pump_a draws from, routed before the move. Every "
            "reservoir wired in the selected setup's fluid.reservoirs."
        )
        self.full_vol.setToolTip(
            "Total volume to inject into the sample; split into syringe "
            "strokes automatically. pump_out extracts alongside it."
        )
        self.full_vel.setToolTip(
            "Injection velocity. Blank uses the design's max_velocity."
        )
        self.full_ef.setToolTip(
            "Extraction-to-injection flow-rate ratio for pump_out. Blank "
            "uses the design's extractionfactor. Raise it above 1 to extract "
            "faster than injecting and avoid spillage."
        )
        fform.addRow("Reservoir", self.full_res)
        fform.addRow("Volume (µL)", self.full_vol)
        fform.addRow("Velocity (µL/min)", self.full_vel)
        fform.addRow("Extraction factor", self.full_ef)
        self.full_btn = QPushButton("Run full move")
        fform.addRow(self.full_btn)
        fform.addRow(
            self._hint(
                "Routes the valves to the reservoir, then runs pump_a "
                "(reservoir → sample) and pump_out (sample → waste) together "
                "— the same two-pump exchange a Run Sequence 'inject' step "
                "performs."
            )
        )
        self.full_btn.clicked.connect(self._on_full_move)
        return full

    def _build_valve_group(self):
        # Direct valve setting. The reservoirs offered come from the *setup's*
        # manifold, not the loaded design — testing the plumbing means
        # reaching every wired reservoir, including ones no design names.
        valve = QGroupBox("Set valves to reservoir")
        vform = QFormLayout(valve)
        self.valve_res = QComboBox()
        self.valve_res.setToolTip(
            "Every reservoir wired in the selected setup's fluid.reservoirs "
            "— including ones the loaded experiment design does not use."
        )
        self.valve_btn = QPushButton("Set valves")
        vform.addRow("Reservoir", self.valve_res)
        # What this reservoir's routing actually does, for the selected id.
        self.valve_route = self._hint("")
        vform.addRow(self.valve_route)
        vform.addRow(self.valve_btn)
        vform.addRow(
            self._hint(
                "Routing only — no liquid is moved. This is the route the pump "
                "controls above will then use."
            )
        )
        # Open / close every ibidi multiplexer channel at once (ibidi setups
        # only). Unlike a Hamilton rotary valve — always at exactly one port —
        # the multiplexer's 24 valves are independent, so they can all be
        # closed (no reservoir feeds the pump) or all opened at once.
        valve_all_row = QHBoxLayout()
        self.open_valves_btn = QPushButton("Open all valves")
        self.close_valves_btn = QPushButton("Close all valves")
        self.open_valves_btn.setToolTip(
            "Open every ibidi multiplexer channel at once. Only available on "
            "setups that use the ibidi multiplexer."
        )
        self.close_valves_btn.setToolTip(
            "Close every ibidi multiplexer channel, so no reservoir is "
            "connected to the pump. Only available on setups that use the "
            "ibidi multiplexer."
        )
        valve_all_row.addWidget(self.open_valves_btn)
        valve_all_row.addWidget(self.close_valves_btn)
        vform.addRow(valve_all_row)
        self.open_valves_btn.clicked.connect(self._on_open_valves)
        self.close_valves_btn.clicked.connect(self._on_close_valves)
        self.valve_btn.clicked.connect(self._on_set_valves)
        self.valve_res.currentIndexChanged.connect(self._update_route_hint)
        return valve

    def _build_pump_valve_group(self):
        # Move a pump's own distribution valve, with no stroke. On a 2-port Y
        # valve this is just in/out; a distribution-valve pump has ports 1–8
        # that the reservoir-routing above never reaches directly, so this
        # exposes them for plumbing checks.
        box = QGroupBox("Move pump valve")
        form = QFormLayout(box)
        self.pump_valve_pump = QComboBox()
        self.pump_valve_pump.addItems(["pump_a", "pump_out"])
        self.pump_valve_pump.setToolTip(
            "Which pump's integrated valve to move."
        )
        self.pump_valve_pos = self._make_valve_pos_combo()
        self.pump_valve_pos.setToolTip(
            "Valve position to move to: 'in' / 'out' (the only choices on a "
            "2-port Y valve, resolved via the pump's input_pos/output_pos), "
            "or 1–8 to address a distribution valve's port directly."
        )
        # Rotation direction (distribution valve): forcing CW / CCW reaches a
        # port the shortest arc can't (e.g. one across a stop the valve won't
        # rotate through).
        self.pump_valve_dir = QComboBox()
        self.pump_valve_dir.addItem("shortest", "shortest")
        self.pump_valve_dir.addItem("clockwise", "cw")
        self.pump_valve_dir.addItem("counter-clockwise", "ccw")
        self.pump_valve_dir.setToolTip(
            "Rotation direction to the chosen port. 'shortest' takes the "
            "shorter arc; force 'clockwise' / 'counter-clockwise' to reach a "
            "port the shortest arc can't (e.g. if the valve won't rotate past "
            "a particular position). Applies to numbered ports only."
        )
        self.pump_valve_btn = QPushButton("Move valve")
        form.addRow("Pump", self.pump_valve_pump)
        form.addRow("Position", self.pump_valve_pos)
        form.addRow("Direction", self.pump_valve_dir)
        form.addRow(self.pump_valve_btn)
        form.addRow(
            self._hint(
                "Valve only — no liquid is moved. Use this to check that each "
                "port of a distribution-valve pump actually switches. If a port "
                "won't move, try forcing a rotation direction."
            )
        )
        self.pump_valve_btn.clicked.connect(self._on_move_pump_valve)
        return box

    def refresh(self):
        """Update the connection label and the setup's reservoir list."""
        connected = self._svc.fluid_system is not None
        self.status_label.setText(
            "connected" if connected else "not connected"
        )
        # The setup (hence its manifold) can change between refreshes.
        self._refresh_reservoirs()
        # The setup also fixes the schematic's wiring topology.
        self._reload_topology()
        # The connected design's cleaning config drives the volume estimate.
        self._refresh_clean_estimate()

    def _reload_topology(self):
        """Rebuild the schematic's static wiring from the loaded setup."""
        try:
            self.schematic.set_topology(self._svc.fluid_topology())
        except Exception:  # pragma: no cover - schematic is best-effort
            self.schematic.set_topology(None)
        self._refresh_schematic_state()

    def _fluid_progress_fraction(self):
        """0..1 progress of the running inject/pump-out, or None.

        Fully defensive: any shape/type problem (no provider, falsy/short
        tuple, non-numeric or zero estimate) yields None so the schematic falls
        back to snapping to the commanded volume.
        """
        if self._fluid_progress is None:
            return None
        try:
            prog = self._fluid_progress()
            if not prog:
                return None
            elapsed, estimate = float(prog[0]), float(prog[1])
            if estimate > 0:
                return max(0.0, min(1.0, elapsed / estimate))
        except Exception:  # noqa: BLE001 - live display read, never raise
            return None
        return None

    def _refresh_schematic_state(self):
        """Push the latest cached valve/syringe snapshot to the schematic."""
        try:
            self.schematic.set_state(
                self._svc.fluid_state(),
                progress=self._fluid_progress_fraction(),
            )
            # Reservoir names + which the design uses (cheap; no serial I/O).
            self.schematic.set_reservoir_labels(
                self._svc.fluid_reservoir_labels()
            )
            self.schematic.set_waste_labels(self._svc.fluid_waste_labels())
        except Exception:  # pragma: no cover - never let the timer die
            self.schematic.set_state(None)
        self._update_volume_cursor()

    def _update_volume_cursor(self):
        """Move the volume-plot live cursor to the running fluid step."""
        index = None
        if self._exp is not None:
            try:
                prog = self._exp.progress().get("fluid")
                if prog is not None:
                    current, total = prog
                    # Only show a cursor while actually mid-run (not finished).
                    if total and 0 <= current < total:
                        index = current
            except Exception:  # pragma: no cover - never let the timer die
                index = None
        self.reservoir_plot.set_current_step(index)
        self.sample_plot.set_current_step(index)
        self._update_sample_gauge(index)

    def _update_sample_gauge(self, index):
        """Feed the schematic's sample-level gauge from the simulated volume."""
        trace = getattr(self, "_vol_trace", None)
        if trace is None or index is None:
            self.schematic.set_sample_level(None)
            return
        # trace.sample has one more point than steps (index 0 = start).
        i = min(max(index + 1, 0), len(trace.sample) - 1)
        vol = trace.sample[i]
        capacity = getattr(self, "_vol_capacity", None)
        # Scale to capacity when set, else to the run's peak so the bar still
        # reads as a relative level.
        denom = capacity or trace.sample_peak or 1.0
        from PycroFlow.protocols.timing import format_volume

        self.schematic.set_sample_level(vol / denom, format_volume(vol))

    def set_replay_mode(self, on):
        """Suspend the live state poll so replayed snapshots are not overwritten.

        During post-run replay the schematic is driven by recorded fluid-state
        snapshots (:meth:`set_schematic_state`); the 300 ms live poll would
        otherwise clobber them with the (idle) current hardware state.
        """
        if on:
            self._poll_timer.stop()
        elif not self._poll_timer.isActive():
            self._poll_timer.start()
            self._refresh_schematic_state()

    def set_schematic_state(self, state):
        """Push a recorded valve/syringe snapshot to the schematic (replay)."""
        try:
            self.schematic.set_state(state)
        except Exception:  # pragma: no cover - schematic is best-effort
            pass

    def _on_channel_clicked(self, channel):
        """Toggle one ibidi channel open/closed from a port click."""
        if self._run_locked or self._svc.fluid_system is None:
            return
        self._run(
            lambda: self._svc.toggle_multiplexer_channel(channel),
            "Toggle channel {}".format(channel),
        )

    def _on_pump_clicked(self, pump_name):
        """Toggle a pump's syringe valve (in <-> out) from a pump click."""
        if self._run_locked or self._svc.fluid_system is None:
            return
        self._run(
            lambda: self._svc.toggle_pump_valve(pump_name),
            "Toggle {} valve".format(pump_name),
        )

    def set_status_text(self, text):
        """Set the status label (e.g. 'connecting…') from the coordinator."""
        self.status_label.setText(text)

    def set_run_lock(self, locked):
        """Disable manual fluid controls during a run; STOP stays available.

        The orchestrator owns the fluid system while running, so manual
        connect / tubing / pump actions must not be issued. The emergency
        STOP button is intentionally left enabled.
        """
        self._run_locked = locked  # also gates schematic click-toggles
        self.connect_btn.setEnabled(not locked)
        for btn in self._busy_buttons:
            btn.setEnabled(not locked)

    def _on_connect_clicked(self):
        if self._on_connect is not None:
            self._on_connect()

    # --- handlers -----------------------------------------------------

    def _on_fill(self):
        # Preamble: explain what filling does before it moves liquid.
        reply = QMessageBox.question(
            self,
            "Fill tubings",
            "Prime every reservoir's tubing so no air or old liquid is left "
            "between reservoir and sample: a little of each reservoir's liquid "
            "is drawn up to its valve, then the central tubing is filled with "
            "the flush buffer.\n\nStart filling now?",
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._run(
            lambda: self._svc.fill_tubings(
                progress=self._op_progress("Fill tubings")
            ),
            "Fill tubings",
        )

    def _on_clean(self):
        # The design's cleaning section may waive the needles-connected
        # confirmation; respect it (default: ask).
        try:
            require_confirm = self._svc.cleaning_requires_confirmation()
        except Exception:  # pragma: no cover - default to asking
            require_confirm = True
        try:
            plan = self._svc.cleaning_plan()
        except Exception:  # pragma: no cover - plan is best-effort
            plan = None
        # Without per-reservoir data (not connected / no design loaded), fall
        # back to the simple confirm + whole-system default clean.
        if not plan or not plan.get("reservoirs"):
            if require_confirm:
                reply = QMessageBox.question(
                    self,
                    "Clean tubings",
                    "Start the tubing cleaning procedure?\n\n"
                    "Make sure the input and output needles are in the same "
                    "container (fluidly connected) and cleaning reservoirs "
                    "are connected to their tanks.",
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return
            self._run(
                lambda: self._svc.clean_tubings(
                    progress=self._op_progress("Clean tubings")
                ),
                "Clean tubings",
            )
            return
        dlg = CleaningDialog(
            plan, require_confirm=require_confirm, parent=self
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        sel = dlg.selections()
        self._run(
            lambda: self._svc.clean_tubings(
                progress=self._op_progress("Clean tubings"), **sel
            ),
            "Clean tubings",
        )

    def _on_stroke(self):
        vol, ok = self._num(self.stroke_vol, "Volume", True, float)
        if not ok:
            return
        vel, ok = self._num(self.stroke_vel, "Velocity", False, float)
        if not ok:
            return
        kwargs = dict(
            vol=vol,
            action=self.stroke_action.currentData(),
            port=self.stroke_port.currentData(),
        )
        if vel is not None:
            kwargs["velocity"] = vel
        self._run(
            lambda: self._svc.single_stroke(
                self.stroke_pump.currentText(), **kwargs
            ),
            "Pump stroke",
        )

    def _on_move_pump_valve(self):
        self._run(
            lambda: self._svc.set_pump_valve(
                self.pump_valve_pump.currentText(),
                self.pump_valve_pos.currentData(),
                direction=self.pump_valve_dir.currentData(),
            ),
            "Move pump valve",
        )

    def _on_move(self):
        vol, ok = self._num(self.move_vol, "Volume", True, float)
        if not ok:
            return
        vel, ok = self._num(self.move_vel, "Velocity", False, float)
        if not ok:
            return
        pres, ok = self._num(
            self.move_pickup_res, "Pickup reservoir", False, int
        )
        if not ok:
            return
        dres, ok = self._num(
            self.move_dispense_res, "Dispense reservoir", False, int
        )
        if not ok:
            return
        pump_name = self.move_pump.currentText()
        pickup_dir = self.move_pickup_dir.currentData()
        dispense_dir = self.move_dispense_dir.currentData()
        kwargs = dict(
            vol=vol,
            pickup_dir=pickup_dir,
            dispense_dir=dispense_dir,
        )
        if vel is not None:
            kwargs["velocity"] = vel
        # Reservoirs belong to pump_a only, and are routed (via _set_valves)
        # only when the side is the input ('in'); a direct-tap reservoir
        # resolves to a port instead and is reached by that port alone, so
        # don't also pass the (then-ignored) id.
        is_pa = pump_name == "pump_a"
        if pres is not None and is_pa and pickup_dir == "in":
            kwargs["pickup_res"] = pres
        if dres is not None and is_pa and dispense_dir == "in":
            kwargs["dispense_res"] = dres
        self._run(
            lambda: self._svc.manual_pump(pump_name, **kwargs),
            "Pump move",
        )

    def _refresh_reservoirs(self):
        """Re-fill the reservoir dropdowns from the loaded setup's manifold."""
        ids = list(self._svc.reservoir_ids())
        # Both the valve-routing and full-move dropdowns offer the setup's
        # manifold; refill each while preserving its current selection.
        for combo in (self.valve_res, self.full_res):
            current = combo.currentData()
            combo.clear()
            for rid in ids:
                combo.addItem(str(rid), rid)
            if current is not None:
                index = combo.findData(current)
                if index >= 0:
                    combo.setCurrentIndex(index)
        self.valve_btn.setEnabled(self.valve_res.count() > 0)
        self.full_btn.setEnabled(self.full_res.count() > 0)
        # "Open/Close all valves" are only meaningful for the ibidi multiplexer.
        has_mux = self._svc.has_multiplexer()
        self.open_valves_btn.setVisible(has_mux)
        self.close_valves_btn.setVisible(has_mux)
        self._update_route_hint()

    def _update_route_hint(self):
        """Describe the selected reservoir's route below the dropdown."""
        if getattr(self, "valve_route", None) is None:
            return  # called from _refresh_reservoirs during construction
        rid = self.valve_res.currentData()
        # Mirror the selection onto the schematic's highlighted path (the
        # widget may not exist yet during construction).
        schematic = getattr(self, "schematic", None)
        if schematic is not None:
            schematic.highlight_reservoir(rid)
        if rid is None:
            self.valve_route.setText(
                "No reservoirs wired — select a setup first."
            )
            return
        try:
            self.valve_route.setText(self._svc.describe_reservoir_route(rid))
        except Exception as exc:
            self.valve_route.setText("Route unavailable: {!r}".format(exc))

    def _on_set_valves(self):
        rid = self.valve_res.currentData()
        if rid is None:
            QMessageBox.warning(
                self,
                "No reservoir",
                "The selected setup wires no reservoirs to route to.",
            )
            return
        self._run(lambda: self._svc.set_valves(rid), "Set valves")

    def _on_full_move(self):
        rid = self.full_res.currentData()
        if rid is None:
            QMessageBox.warning(
                self,
                "No reservoir",
                "The selected setup wires no reservoirs to inject from.",
            )
            return
        vol, ok = self._num(self.full_vol, "Volume", True, float)
        if not ok:
            return
        vel, ok = self._num(self.full_vel, "Velocity", False, float)
        if not ok:
            return
        ef, ok = self._num(self.full_ef, "Extraction factor", False, float)
        if not ok:
            return
        kwargs = {}
        if vel is not None:
            kwargs["velocity"] = vel
        if ef is not None:
            kwargs["extractionfactor"] = ef
        self._run(
            lambda: self._svc.full_fluid_move(rid, vol, **kwargs),
            "Full fluid move",
        )

    def _on_open_valves(self):
        self._run(self._svc.open_all_valves, "Open all valves")

    def _on_close_valves(self):
        self._run(self._svc.close_all_valves, "Close all valves")

    def _on_stop(self):
        # Always safe; SystemService.stop_all_moves swallows errors.
        self._svc.stop_all_moves()

    # --- helpers ------------------------------------------------------

    def _num(self, edit, name, required, conv):
        """Parse a line edit; return (value_or_None, ok). Warns on bad input.

        Empty + not required -> (None, True). Empty + required, or a value
        that fails ``conv`` -> a warning + (None, False).
        """
        text = edit.text().strip()
        if text == "":
            if required:
                QMessageBox.warning(
                    self, "Invalid input", "{} is required.".format(name)
                )
                return None, False
            return None, True
        try:
            return conv(text), True
        except ValueError:
            QMessageBox.warning(
                self, "Invalid input", "{} must be a number.".format(name)
            )
            return None, False

    def _run(self, call, what):
        """Run a (potentially long) fluid op off the GUI thread.

        Disables the action buttons while it runs (the serial bus serves one
        op at a time); STOP stays enabled. Errors surface via a dialog.
        """
        if self._busy:
            return
        self._set_busy(True)
        run_in_background(
            self,
            call,
            on_done=lambda _: self._on_op_done(what),
            on_error=lambda exc: self._on_op_error(exc, what),
        )

    def _on_op_done(self, what=None):
        self._set_busy(False)
        # A finished long op leaves its last step in the status bar; replace it
        # with a brief, self-clearing "done".
        sb = self._status_bar()
        if what and sb is not None and sb.currentMessage().startswith(what):
            sb.showMessage("{}: done".format(what), 5000)
        # Reflect the op's effect on the schematic at once (before the next
        # poll tick), so a toggle looks instantaneous.
        self._refresh_schematic_state()

    def _on_op_error(self, exc, what):
        self._set_busy(False)
        sb = self._status_bar()
        if sb is not None and sb.currentMessage().startswith(what):
            sb.clearMessage()
        QMessageBox.critical(
            self, "{} failed".format(what), "{!r}".format(exc)
        )

    def _status_bar(self):
        """The main window's status bar, or None (e.g. a standalone tab)."""
        getter = getattr(self.window(), "statusBar", None)
        return getter() if callable(getter) else None

    def _op_progress(self, what):
        """A progress callback that pushes '<what>: <step>' to the status bar.

        Thread-safe: the worker calls it, which emits the queued ``_op_step``
        signal delivered to the GUI thread.
        """
        return lambda step: self._op_step.emit("{}: {}".format(what, step))

    def _on_op_step(self, msg):
        """Show a long-op step in the status bar (GUI thread)."""
        sb = self._status_bar()
        if sb is not None:
            sb.showMessage(msg)

    def _set_busy(self, busy):
        self._busy = busy
        for btn in self._busy_buttons:
            btn.setEnabled(not busy)
