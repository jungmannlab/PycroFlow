"""Run Sequence tab: watch a loaded protocol run — state, progress, log.

Drives :class:`PycroFlow.services.experiment_service.ExperimentService` and
subscribes to a :class:`PycroFlow.gui.qt_bridge.QtBridge` for thread-safe
state/log updates. Owns the run controls — Load run sequence, Start, a
Pause/Resume toggle, and Abort — enabled/relabelled per experiment state.

The three subsystems (fluid / img / illu) run in parallel, so their steps are
shown in three side-by-side lists. Clicking a step in any list shows that
step's parameters in the editable box below, labelled with which list it came
from.
"""

import ast
import copy
import re
import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QBrush
from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QPushButton,
    QLabel,
    QListWidget,
    QComboBox,
    QPlainTextEdit,
    QFileDialog,
    QInputDialog,
    QGroupBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QMessageBox,
    QProgressBar,
    QAbstractItemView,
)

from PycroFlow.services.experiment_service import ExperimentState
from PycroFlow.gui.widgets.dnd import YamlDropMixin
from PycroFlow.protocols.timing import (
    estimate_durations,
    estimate_total_duration,
    estimate_remaining,
    format_duration,
)
from PycroFlow.protocols.describe import action_label

# The subsystems, in display order.
_SYSTEMS = ("fluid", "img", "illu")
_SYSTEM_LABELS = {"fluid": "Fluid", "img": "Imaging", "illu": "Illumination"}

# Scroll a list so the target row sits in the middle of the viewport.
_CENTER = QAbstractItemView.ScrollHint.PositionAtCenter

# States during which we poll the orchestrator for live progress.
_ACTIVE_STATES = {
    ExperimentState.ORCHESTRATING,
    ExperimentState.RUNNING,
    ExperimentState.PAUSED,
}

# Which run controls are enabled in each experiment state. Start is also
# available after a run finished/aborted, to launch a fresh run of the same
# loaded sequence (the service rebuilds the orchestrator for it).
_CAN_START = {
    ExperimentState.LOADED,
    ExperimentState.ORCHESTRATING,
    ExperimentState.PAUSED,
    ExperimentState.FINISHED,
    ExperimentState.ABORTED,
}
# Start-at-round launches a FRESH run that begins partway through the loaded
# sequence (resume-after-abort / re-run from round N). Only offered from the
# non-running states — the orchestrator reads its start index once, when the
# handler threads enter run_protocol, so a mid-run jump is a separate feature.
_CAN_START_AT_ROUND = {
    ExperimentState.LOADED,
    ExperimentState.FINISHED,
    ExperimentState.ABORTED,
}
_CAN_ABORT = {
    ExperimentState.ORCHESTRATING,
    ExperimentState.RUNNING,
    ExperimentState.PAUSED,
}
# Loading a new run sequence is only allowed when nothing is running.
_CAN_LOAD = {
    ExperimentState.IDLE,
    ExperimentState.LOADED,
    ExperimentState.FINISHED,
    ExperimentState.ABORTED,
}
# Clearing the loaded run sequence is allowed when one is loaded but not
# running (nothing to clear in IDLE).
_CAN_CLEAR = {
    ExperimentState.LOADED,
    ExperimentState.FINISHED,
    ExperimentState.ABORTED,
}

# Step-list shading.
_FINISHED_COLOR = QColor("#e8f5e9")  # light green — completed
_ACTIVE_COLOR = QColor("#fff59d")  # amber — currently executing

# Entry types offered by the "Add step" control, per subsystem, with a default
# template. Editing the sequence by hand flags the run as modified (it is no
# longer a faithful instance of its named experiment type), so these are for
# tweaks/tests rather than authoring a protocol from scratch.
_NEW_ENTRY_TEMPLATES = {
    "inject": {"$type": "inject", "reservoir_id": 0, "volume": 10.0},
    "incubate": {"$type": "incubate", "duration": 60.0},
    "flush": {"$type": "flush", "flushfactor": 1.0},
    "pump_out": {"$type": "pump_out", "volume": 10.0},
    "acquire": {"$type": "acquire", "frames": 100, "t_exp": 100.0},
    "await_acquisition": {"$type": "await_acquisition"},
    "signal": {"$type": "signal", "value": "custom signal"},
    "wait for signal": {
        "$type": "wait for signal",
        "target": "img",
        "value": "custom signal",
    },
    "set power": {"$type": "set power", "laser": 560, "power": 30.0},
    "set shutter": {"$type": "set shutter", "state": True},
    "laser enable": {"$type": "laser enable", "laser": "all", "state": True},
}
_SYSTEM_ENTRY_TYPES = {
    "fluid": [
        "inject",
        "incubate",
        "flush",
        "pump_out",
        "signal",
        "wait for signal",
        "await_acquisition",
    ],
    "img": ["acquire", "signal", "wait for signal", "await_acquisition"],
    "illu": [
        "set power",
        "set shutter",
        "laser enable",
        "signal",
        "wait for signal",
    ],
}


class _Stopwatch:
    """Monotonic stopwatch that accumulates running time across pauses.

    :meth:`start` is idempotent (a second start while running is a no-op), so
    it is safe to drive from repeated state-change notifications.
    """

    def __init__(self):
        self._accum = 0.0
        self._since = None

    def reset(self):
        self._accum = 0.0
        self._since = None

    def start(self):
        if self._since is None:
            self._since = time.monotonic()

    def pause(self):
        if self._since is not None:
            self._accum += time.monotonic() - self._since
            self._since = None

    def elapsed(self):
        running = (time.monotonic() - self._since) if self._since else 0.0
        return self._accum + running


class ExperimentTab(YamlDropMixin, QWidget):
    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self._service = service
        self._bridge = bridge
        self.enable_yaml_drop()
        # Per-subsystem backing store: the entry dicts shown in each list, and
        # the round index of each entry (for the current-round bar). Entries
        # are references into the loaded protocol, so editing them in the table
        # mutates the protocol the orchestrator runs.
        self._entries = {s: [] for s in _SYSTEMS}
        self._round_of = {s: [] for s in _SYSTEMS}
        # Human-readable description of each round (one per imaging acquire),
        # used to annotate the "Round k/N" status line.
        self._round_names = []
        # {reservoir_id: name} from the loaded design, to name injected
        # reservoirs in the live action readout ({} when a bare Run Sequence
        # was loaded without a design).
        self._reservoir_names = {}
        # Per-step logical "time" (longest-path level over the signal/wait
        # happens-before graph), used to correlate concurrent steps across
        # systems. {system: [level per entry]}.
        self._levels = {s: [] for s in _SYSTEMS}
        # Estimated per-entry durations (seconds) per system, and their total,
        # used for the time-remaining / total-duration estimates. Refreshed
        # whenever a protocol is (re)populated.
        self._durations = {s: [] for s in _SYSTEMS}
        self._total_duration = 0.0
        # Wall-clock stopwatches for the elapsed-time readouts: one for the
        # whole run, one reset at the start of each round. Both accumulate
        # only while RUNNING (frozen on pause/finish).
        self._overall_sw = _Stopwatch()
        self._round_sw = _Stopwatch()
        self._round_index_seen = -1
        # The step whose parameters are shown (the last one clicked).
        self._current_sys = None
        self._current_row = -1
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(500)
        # --- post-run replay (feature: scrub a finished run). The scrubber now
        # lives in the global ReplayBar above the tabs (so a run can be scrubbed
        # from any tab); this tab only contributes the run-sequence step
        # highlight (:meth:`replay_set_progress`, the controller's progress
        # sink) and routes step/round clicks back to the bar as timeline jumps.
        self._replay_active = False
        # Callback(system, index) set by the main window -> ReplayBar.seek_to_step
        # so clicking a step/round jumps the timeline while replaying.
        self.on_replay_seek_step = None
        # Callback() the main window sets to drop a now-stale replay when the
        # loaded sequence is structurally edited.
        self.on_sequence_edited = None
        self._build_ui()
        self._connect_signals()
        self._refresh_controls(self._service.state)

    def _build_ui(self):
        layout = QVBoxLayout(self)

        # --- status row
        status_row = QHBoxLayout()
        status_row.addWidget(QLabel("State:"))
        self.state_label = QLabel(self._service.state.value)
        self.state_label.setObjectName("state_label")
        status_row.addWidget(self.state_label)
        # Shown only once the loaded sequence has been hand-edited: the run is
        # then recorded as "<type>-modified", not a faithful named experiment.
        self.modified_label = QLabel("⚠ modified sequence")
        self.modified_label.setStyleSheet("color: #b8860b; font-weight: bold;")
        self.modified_label.setVisible(False)
        status_row.addWidget(self.modified_label)
        status_row.addStretch()
        layout.addLayout(status_row)

        # --- run controls
        controls = QHBoxLayout()
        self.load_btn = QPushButton("Load run sequence…")
        self.clear_btn = QPushButton("Clear")
        self.start_btn = QPushButton("Start")
        # Launch a fresh run that begins partway through the sequence (resume
        # after an abort / re-run from a chosen round).
        self.start_at_btn = QPushButton("Start at round…")
        # One button toggles Pause/Resume depending on the run state.
        self.pause_resume_btn = QPushButton("Pause")
        self.abort_btn = QPushButton("Abort")
        for b in (
            self.load_btn,
            self.clear_btn,
            self.start_btn,
            self.start_at_btn,
            self.pause_resume_btn,
            self.abort_btn,
        ):
            controls.addWidget(b)
        controls.addStretch()
        layout.addLayout(controls)

        # --- progress
        # A grid keeps the bars aligned: column 0 = label, column 1 = bar (the
        # only stretching column, so all bars share width and right edge),
        # column 2 = the right-aligned current/total count. The bars show only
        # the percentage; the verbose elapsed/remaining estimates live in a
        # single summary line below (in-bar text is unreliable on macOS's
        # minimal progress-bar style and made the bars' right edges ragged).
        prog_box = QGroupBox("Progress")
        prog_grid = QGridLayout(prog_box)
        prog_grid.setColumnStretch(1, 1)
        # Time summary (top, centered): estimated total before the run;
        # elapsed / remaining / total (overall and current-round) while it
        # runs. In-bar text is unreliable on macOS's minimal progress-bar
        # style and made the bars' right edges ragged, so the verbose
        # estimates live here rather than inside the bars.
        self.total_estimate_label = QLabel("")
        self.total_estimate_label.setStyleSheet("color: gray;")
        self.total_estimate_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        prog_grid.addWidget(self.total_estimate_label, 0, 0, 1, 3)
        # A grid keeps the bars aligned: column 0 = label, column 1 = bar (the
        # only stretching column, so all bars share width and right edge),
        # column 2 = the right-aligned current/total count.
        self.overall_bar, self.overall_count, _ = self._add_bar(
            prog_grid, 1, "Overall"
        )
        # Steps performed within the round currently being executed.
        self.current_round_bar, self.current_round_count, _ = self._add_bar(
            prog_grid, 2, "Steps in Round"
        )
        # Round counter + per-subsystem step status on one line.
        self.step_status = QLabel("—")
        self.step_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        prog_grid.addWidget(self.step_status, 3, 0, 1, 3)
        # Per-subsystem within-step progress (e.g. imaging frames, fluid
        # incubation wait). Only meaningful for some steps, so each row is
        # hidden until its subsystem reports sub-progress.
        self.substep_bars = {}
        for i, system in enumerate(_SYSTEMS):
            bar, count, name = self._add_bar(
                prog_grid, 4 + i, _SYSTEM_LABELS[system]
            )
            self.substep_bars[system] = (name, bar, count)
            self._set_substep_visible(system, False)
        layout.addWidget(prog_box)

        # --- per-subsystem step lists (side by side) + parameters below
        steps_box = QGroupBox("Run Sequence Steps")
        steps_layout = QVBoxLayout(steps_box)

        steps_head = QHBoxLayout()
        self.center_btn = QPushButton("Center on current step")
        self.center_btn.clicked.connect(self._center_on_current)
        steps_head.addWidget(self.center_btn)
        # Jump the three lists to the start of a major step (a round). The
        # combo is repopulated per protocol with one entry per exchange round
        # (and "Start of run"); selecting one centres all three lists on that
        # round's first entry in each subsystem.
        steps_head.addWidget(QLabel("Go to:"))
        self.goto_combo = QComboBox()
        self.goto_combo.setMinimumWidth(220)
        self.goto_combo.activated.connect(self._on_goto_selected)
        steps_head.addWidget(self.goto_combo)
        steps_head.addWidget(
            QLabel(
                "Click a step to highlight the concurrent step in the other "
                "systems."
            )
        )
        steps_head.addStretch()
        steps_layout.addLayout(steps_head)

        # The step lists (with their edit toolbar) and the parameters box sit
        # in a vertical splitter so the operator can resize BOTH: dragging the
        # handle grows the step lists at the expense of the parameters box (or
        # vice versa), instead of the parameters box's table eating every extra
        # pixel of height.
        splitter = QSplitter(Qt.Orientation.Vertical)

        lists_pane = QWidget()
        lists_pane_layout = QVBoxLayout(lists_pane)
        lists_pane_layout.setContentsMargins(0, 0, 0, 0)

        lists_row = QHBoxLayout()
        self.step_lists = {}
        for system in _SYSTEMS:
            col = QVBoxLayout()
            col.addWidget(QLabel(_SYSTEM_LABELS[system]))
            lst = QListWidget()
            self.step_lists[system] = lst
            col.addWidget(lst)
            lists_row.addLayout(col, 1)
        lists_pane_layout.addLayout(lists_row, 1)

        # --- sequence edit toolbar (operates on the selected step/list)
        edit_row = QHBoxLayout()
        edit_row.addWidget(QLabel("Edit selected list:"))
        self.add_type_combo = QComboBox()
        self.add_type_combo.setMinimumWidth(150)
        edit_row.addWidget(self.add_type_combo)
        self.add_step_btn = QPushButton("Add")
        self.dup_step_btn = QPushButton("Duplicate")
        self.del_step_btn = QPushButton("Delete")
        self.move_up_btn = QPushButton("Move ↑")
        self.move_down_btn = QPushButton("Move ↓")
        for b in (
            self.add_step_btn,
            self.dup_step_btn,
            self.del_step_btn,
            self.move_up_btn,
            self.move_down_btn,
        ):
            edit_row.addWidget(b)
        edit_row.addStretch()
        lists_pane_layout.addLayout(edit_row)
        # Inline (non-blocking) consistency feedback after an edit.
        self.consistency_label = QLabel("")
        self.consistency_label.setWordWrap(True)
        lists_pane_layout.addWidget(self.consistency_label)
        splitter.addWidget(lists_pane)

        params_box = QGroupBox("Step parameters (editable)")
        params_layout = QVBoxLayout(params_box)
        self.step_param_label = QLabel("Select a step above to view it.")
        params_layout.addWidget(self.step_param_label)
        self.step_table = QTableWidget(0, 2)
        self.step_table.setHorizontalHeaderLabels(["Parameter", "Value"])
        self.step_table.horizontalHeader().setStretchLastSection(True)
        self.step_table.verticalHeader().setVisible(False)
        params_layout.addWidget(self.step_table)
        self.apply_btn = QPushButton("Apply changes")
        self.apply_btn.setEnabled(False)
        params_layout.addWidget(self.apply_btn)
        splitter.addWidget(params_box)

        # Extra height goes to the step lists by default; neither pane may
        # collapse to zero, so a drag can always bring either back.
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setCollapsible(0, False)
        splitter.setCollapsible(1, False)
        steps_layout.addWidget(splitter, 1)

        layout.addWidget(steps_box, 1)

        # --- log pane (compact — it carries little detail)
        log_box = QGroupBox("Log")
        log_layout = QVBoxLayout(log_box)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(100)
        log_layout.addWidget(self.log_view)
        layout.addWidget(log_box)

    @staticmethod
    def _add_bar(grid, row, label):
        """Add a labelled progress bar row; return (bar, count, name_label).

        Column 0 holds the description, column 1 the bar (shows the percent),
        column 2 a right-aligned ``current/total`` count.
        """
        name = QLabel(label)
        grid.addWidget(name, row, 0)
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setFormat("%p%")
        grid.addWidget(bar, row, 1)
        count = QLabel("0/0")
        count.setMinimumWidth(70)
        count.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        grid.addWidget(count, row, 2)
        return bar, count, name

    def _connect_signals(self):
        self._bridge.state_changed.connect(self._on_state_changed)
        self._bridge.log_message.connect(self._on_log)
        for system, lst in self.step_lists.items():
            # currentRowChanged covers keyboard navigation; itemClicked also
            # fires when the user clicks a row that is ALREADY current in that
            # list (e.g. clicking back and forth between the systems), which
            # currentRowChanged does not — both route to the same handler so
            # the parameter box always follows the last interaction.
            lst.currentRowChanged.connect(
                lambda row, s=system: self._on_step_selected(s, row)
            )
            lst.itemClicked.connect(
                lambda item, s=system, lw=lst: self._on_step_selected(
                    s, lw.row(item)
                )
            )
        self.apply_btn.clicked.connect(self._on_apply)
        self.add_step_btn.clicked.connect(self._on_add_step)
        self.dup_step_btn.clicked.connect(self._on_duplicate_step)
        self.del_step_btn.clicked.connect(self._on_delete_step)
        self.move_up_btn.clicked.connect(lambda: self._on_move_step(-1))
        self.move_down_btn.clicked.connect(lambda: self._on_move_step(1))
        self._poll_timer.timeout.connect(self._poll_progress)
        self.load_btn.clicked.connect(self._on_load)
        self.clear_btn.clicked.connect(self._on_clear)
        self.start_btn.clicked.connect(self._on_start)
        self.start_at_btn.clicked.connect(self._on_start_at_round)
        self.pause_resume_btn.clicked.connect(self._on_pause_resume)
        self.abort_btn.clicked.connect(self._on_abort)

    # --- run controls

    def _on_load(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Run Sequence YAML", "", "YAML files (*.yaml *.yml)"
        )
        if path:
            self.load_protocol_path(path)

    def _on_clear(self):
        reply = QMessageBox.question(
            self,
            "Clear run sequence",
            "Unload the current run sequence? This clears the loaded steps "
            "and progress (the hardware connections stay).",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._service.clear_protocol()

    def _on_start(self):
        self._launch_run()

    def _launch_run(self, system_steps=None):
        # Refuse to launch a hand-edited sequence that would hang (orphan /
        # circular wait). Scoped to edited sequences so un-edited runs behave
        # exactly as before (the service applies the same scoping as a
        # backstop).
        issues = (
            self._service.check_runnable()
            if getattr(self._service, "protocol_modified", False) is True
            else []
        )
        if issues:
            QMessageBox.critical(
                self,
                "Run Sequence would hang",
                "This sequence cannot run as-is:\n\n• "
                + "\n• ".join(issues)
                + "\n\nFix the steps (or reload/translate) before starting.",
            )
            return
        try:
            self._service.start(system_steps=system_steps)
        except Exception as exc:
            QMessageBox.critical(self, "Could not start run", "{}".format(exc))

    def _on_start_at_round(self):
        # Launch a fresh run that SKIPS everything before a chosen round. The
        # skipped fluidic/illumination steps do NOT run — the operator asserts
        # the sample already holds that round's state (resume after an abort).
        # Skipped cross-subsystem signals are pre-seeded by the orchestrator so
        # the run doesn't deadlock waiting on an emission that never happens.
        names = self._round_names
        if len(names) < 2:
            return
        has_initial = self._has_initial_imager()
        # Build (label, round_index, include_wash) choices. A round with a
        # distinct wash-out offers BOTH a wash-inclusive start and an
        # injection-only start (sample already prepared); others offer one.
        entries = []
        default = None
        for r, name in enumerate(names):
            base = self._round_label(r, name, has_initial)
            wash_fluid = self._goto_targets(r, include_wash=True).get(
                "fluid", 0
            )
            inj_fluid = self._goto_targets(r).get("fluid", 0)
            if inj_fluid > wash_fluid:
                if default is None:
                    default = len(entries)  # prefer the first wash-inclusive
                entries.append(
                    (base + " — with wash-out of previous imager", r, True)
                )
                entries.append(
                    (
                        base + " — injection only (sample already washed)",
                        r,
                        False,
                    )
                )
            else:
                entries.append((base, r, False))
        if default is None:
            default = min(1, len(entries) - 1)
        labels = [e[0] for e in entries]
        choice, ok = QInputDialog.getItem(
            self,
            "Start at round",
            "Begin the run at which point?\n(Everything before it is SKIPPED "
            "— it will NOT run.)",
            labels,
            default,
            editable=False,
        )
        if not ok:
            return
        label, round_index, include_wash = entries[labels.index(choice)]
        targets = self._goto_targets(round_index, include_wash=include_wash)
        extra = ""
        if not include_wash:
            wash = self._round_wash_summary(round_index)
            if wash:
                extra = (
                    "\n\nThis also SKIPS this round's wash-out of the previous "
                    "imager ({}). Choose this only if the sample is already "
                    "washed/prepared — otherwise the previous imager carries "
                    "over.".format(wash)
                )
        reply = QMessageBox.warning(
            self,
            "Start at {}?".format(label),
            "The run will begin at {}.\n\n"
            "Everything before it will be SKIPPED — those fluidics, imaging and "
            "illumination steps will NOT run. Make sure the sample physically "
            "holds the right state before continuing.{}\n\nStart the run "
            "here?".format(label, extra),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._launch_run(system_steps=targets)

    def _on_pause_resume(self):
        if self._service.state is ExperimentState.RUNNING:
            self._service.pause()
        elif self._service.state is ExperimentState.PAUSED:
            self._service.resume()

    def _on_abort(self):
        self._service.abort()

    def load_protocol_path(self, path):
        """Programmatic load (used by the toolbar / drag&drop / tests)."""
        self._service.load_protocol_from_yaml(path)
        self._populate_steps()

    def on_yaml_dropped(self, path):
        """Load a Run Sequence YAML dropped onto the tab."""
        self.load_protocol_path(path)

    def _can_start_at_round(self, state):
        """Whether "Start at round…" is offered: a startable state with a
        choice of rounds (more than one) to begin from."""
        return state in _CAN_START_AT_ROUND and len(self._round_names) > 1

    def _refresh_controls(self, state):
        """Enable/disable + relabel the run controls for the given state."""
        self.load_btn.setEnabled(state in _CAN_LOAD)
        self.clear_btn.setEnabled(state in _CAN_CLEAR)
        self.start_btn.setEnabled(state in _CAN_START)
        self.start_at_btn.setEnabled(self._can_start_at_round(state))
        self.abort_btn.setEnabled(state in _CAN_ABORT)
        # Centring on the current step only makes sense while one is running.
        self.center_btn.setEnabled(state in _ACTIVE_STATES)
        self._refresh_edit_controls(state)
        if state is ExperimentState.RUNNING:
            self.pause_resume_btn.setText("Pause")
            self.pause_resume_btn.setEnabled(True)
        elif state is ExperimentState.PAUSED:
            self.pause_resume_btn.setText("Resume")
            self.pause_resume_btn.setEnabled(True)
        else:
            self.pause_resume_btn.setText("Pause")
            self.pause_resume_btn.setEnabled(False)

    # --- bridge-driven UI updates (run on the GUI thread)

    def _img_positions(self):
        """MM position-list factor for the duration estimates (1 offline).

        The count lives in MM at runtime, so it is only known once the
        imaging system is connected — estimates computed at protocol-load
        time are refreshed when the run starts (imaging is connected then).
        """
        system = getattr(self._service, "imaging_system", None)
        try:
            return getattr(system, "position_count", lambda: 1)()
        except Exception:
            return 1

    def _refresh_durations(self, protocol=None):
        protocol = protocol if protocol is not None else self._service.protocol
        positions = self._img_positions()
        self._durations = estimate_durations(protocol, img_positions=positions)
        self._total_duration = estimate_total_duration(
            protocol, img_positions=positions
        )

    def _on_state_changed(self, old, new):
        self.state_label.setText(new.value)
        # Clear any red "aborted — step error" styling from a prior run.
        self.state_label.setStyleSheet("")
        self._refresh_controls(new)
        if new is ExperimentState.ORCHESTRATING:
            # Imaging is connected by now: fold the MM position-list count
            # into the ETA/remaining estimates (use_positions runs).
            self._refresh_durations()
            self._update_total_estimate_label()
        # Repopulate the step lists whenever a protocol becomes loaded,
        # regardless of how it was loaded (toolbar, drag&drop, programmatic),
        # so the view always reflects the active protocol. Clearing it
        # (-> IDLE) empties the lists and resets the progress display.
        if new is ExperimentState.LOADED:
            self._populate_steps()
        elif new is ExperimentState.IDLE:
            self._populate_steps()
            self._reset_progress_display()
        # Drive the elapsed-time stopwatches: they run only while steps
        # actually execute (RUNNING), and freeze on pause/finish/abort.
        if new is ExperimentState.RUNNING:
            self._overall_sw.start()
            self._round_sw.start()
        else:
            self._overall_sw.pause()
            self._round_sw.pause()
        # Poll for live progress while the orchestrator runs; one immediate
        # update so the bars reflect the new state right away.
        if new in _ACTIVE_STATES:
            if not self._poll_timer.isActive():
                self._poll_timer.start()
        else:
            self._poll_timer.stop()
        self._poll_progress()

    def _on_log(self, message):
        self.log_view.appendPlainText(message)

    # --- helpers

    def _populate_steps(self):
        protocol = self._service.protocol or {}
        for system in _SYSTEMS:
            lst = self.step_lists[system]
            lst.clear()
            sub = protocol.get(system, {})
            entries = (
                sub.get("protocol_entries", [])
                if isinstance(sub, dict)
                else []
            )
            self._entries[system] = list(entries)
            self._round_of[system] = self._round_indices(entries)
            for i, entry in enumerate(entries):
                type_ = (
                    entry.get("$type", "?") if isinstance(entry, dict) else "?"
                )
                lst.addItem("{:d}: {}".format(i, type_))
        self._levels = self._compute_levels()
        self._round_names = [
            self._acquire_label(e)
            for e in self._entries.get("img", [])
            if isinstance(e, dict)
            and e.get("$type") == "acquire"
            and not self._is_dark(e)
            and not self._is_monitoring(e)
        ]
        design = self._service.experiment_design or {}
        self._reservoir_names = (
            (design.get("fluid") or {}).get("settings") or {}
        ).get("reservoir_names") or {}
        self._populate_goto_combo()
        # _round_names is only known now; refresh the start-at-round button
        # (its enablement depends on the round count, and _refresh_controls
        # runs before this on the LOADED transition, with stale names).
        self.start_at_btn.setEnabled(
            self._can_start_at_round(self._service.state)
        )
        self._refresh_durations(protocol)
        self._overall_sw.reset()
        self._round_sw.reset()
        self._round_index_seen = -1
        self._update_total_estimate_label()
        self._current_sys = None
        self._current_row = -1
        self.step_table.setRowCount(0)
        self.step_param_label.setText("Select a step above to view it.")
        self.apply_btn.setEnabled(False)
        self._update_modified_badge()
        self._refresh_edit_controls(self._service.state)

    def _reset_progress_display(self):
        """Zero the progress bars / counters / status (used when cleared)."""
        self.overall_bar.setValue(0)
        self.overall_count.setText("0/0")
        self.current_round_bar.setValue(0)
        self.current_round_count.setText("0/0")
        self.step_status.setText("—")
        for system in _SYSTEMS:
            self._set_substep_visible(system, False)

    def _update_total_estimate_label(self):
        """Show the estimated total run time (or clear it when unknown)."""
        if self._total_duration > 0:
            self.total_estimate_label.setText(
                "Estimated sequence duration: ~{}".format(
                    format_duration(self._total_duration)
                )
            )
        else:
            self.total_estimate_label.setText("")

    def _update_time_summary(self, overall_remaining, round_remaining):
        """Refresh the single elapsed / remaining / total time line.

        Before the run (or with no timing estimate) it shows just the total
        estimate; once running it shows elapsed, remaining and total for the
        whole run, plus elapsed / remaining for the current round.
        """
        elapsed = self._overall_sw.elapsed()
        if self._total_duration <= 0 or elapsed <= 0:
            self._update_total_estimate_label()
            return
        txt = "Overall: {} elapsed · ~{} left · ~{} total".format(
            format_duration(elapsed),
            format_duration(overall_remaining),
            format_duration(self._total_duration),
        )
        round_elapsed = self._round_sw.elapsed()
        if round_remaining > 0 or round_elapsed > 0:
            txt += "        Round: {} elapsed · ~{} left".format(
                format_duration(round_elapsed),
                format_duration(round_remaining),
            )
        self.total_estimate_label.setText(txt)

    def _compute_levels(self):
        """Assign each step a logical 'time' for cross-system correlation.

        Builds the happens-before graph from program order (a step follows the
        previous one in its system) plus signal -> wait edges (a
        ``wait for signal`` follows the ``signal`` that emits its value), then
        takes the longest-path level of each node. Steps with the same level
        run concurrently; per system the level is strictly increasing, so the
        step a system is in at level ``L`` is its last step with level <= L.
        """
        # value -> (system, index) of the signal that emits it.
        sigmap = {}
        for system in _SYSTEMS:
            for i, e in enumerate(self._entries[system]):
                if isinstance(e, dict) and e.get("$type") == "signal":
                    val = e.get("value")
                    if val is not None and val not in sigmap:
                        sigmap[val] = (system, i)
        levels = {s: [0] * len(self._entries[s]) for s in _SYSTEMS}
        total = sum(len(self._entries[s]) for s in _SYSTEMS)
        # Longest-path relaxation; converges in <= (longest chain) passes,
        # bounded by the node count.
        for _ in range(total + 1):
            changed = False
            for system in _SYSTEMS:
                entries = self._entries[system]
                for i, e in enumerate(entries):
                    lvl = levels[system][i - 1] + 1 if i > 0 else 0
                    if (
                        isinstance(e, dict)
                        and e.get("$type") == "wait for signal"
                    ):
                        dep = sigmap.get(e.get("value"))
                        if dep is not None:
                            ds, di = dep
                            lvl = max(lvl, levels[ds][di] + 1)
                    if lvl != levels[system][i]:
                        levels[system][i] = lvl
                        changed = True
            if not changed:
                break
        return levels

    def _concurrent_indices(self, system, idx):
        """For each *other* system, the step it runs during ``system``[idx].

        Returns {other_system: index}. Uses the logical levels: per system a
        step occupies the interval from just after the previous step up to its
        own level (a blocked ``wait`` spans until its signal arrives, so its
        level is high). So the step a system is in at level ``L`` is the first
        one whose level >= L (levels are strictly increasing per system); if
        ``L`` is past the system's last step, it has finished — show the last.
        """
        out = {}
        levs = self._levels.get(system) or []
        if idx >= len(levs):
            return out
        target = levs[idx]
        for other in _SYSTEMS:
            if other == system:
                continue
            other_levs = self._levels.get(other) or []
            if not other_levs:
                continue
            best = len(other_levs) - 1
            for j, lv in enumerate(other_levs):
                if lv >= target:
                    best = j
                    break
            out[other] = best
        return out

    def _center_on_current(self):
        """Scroll all three lists so the current step sits in the centre."""
        prog = self._service.progress()
        if not prog:
            return
        for system in _SYSTEMS:
            lst = self.step_lists[system]
            if not lst.count():
                continue
            cur = prog.get(system, (0, 0))[0]
            cur = min(max(cur, 0), lst.count() - 1)
            lst.scrollToItem(lst.item(cur), _CENTER)

    # --- post-run replay (scrub a finished run) ------------------------

    def set_replay_active(self, on):
        """Tell the tab whether the global ReplayBar is in replay mode.

        While active, clicking a step / picking a round jumps the timeline (via
        :attr:`on_replay_seek_step`) instead of the live cross-highlight.
        """
        self._replay_active = bool(on)

    def replay_set_progress(self, prog):
        """Progress sink for replay: drive the same progress bars the live run
        does (overall + steps-in-round + status line) and highlight the step
        active at the scrubbed time. Reuses the live render helpers but without
        the live-only side effects (round stopwatch, substep bars, finish
        detection), and marks the active step even though the run state is
        terminal, so the operator sees exactly where the run was at time T."""
        if not prog:
            return
        self._set_overall_bar(prog)
        done_rounds, total_rounds = self._round_counts(prog.get("img"))
        self._set_step_status(prog, done_rounds, total_rounds)
        if total_rounds:
            current = min(done_rounds, total_rounds)
            done, total, _ = self._current_round_counts(prog, current)
            pct = int(100 * done / total) if total else 0
            self.current_round_bar.setValue(pct)
            self.current_round_count.setText("{}/{}".format(done, total))
        else:
            self.current_round_bar.setValue(0)
            self.current_round_count.setText("—")
        for system in _SYSTEMS:
            lst = self.step_lists[system]
            cur = prog.get(system, (0, 0))[0]
            for idx in range(lst.count()):
                item = lst.item(idx)
                if item is None:
                    continue
                if idx < cur:
                    item.setBackground(_FINISHED_COLOR)
                elif idx == cur:
                    item.setBackground(_ACTIVE_COLOR)
                    lst.scrollToItem(item, _CENTER)
                else:
                    item.setBackground(QBrush())

    # --- major-step (round) navigation

    def _populate_goto_combo(self):
        """Fill the Go-to combo with one entry per round + "Start of run".

        Each item's data is the 0-based round index (``-1`` for the start of
        the run), which :meth:`_round_start_indices` maps to the first entry
        of that round in each subsystem.
        """
        combo = self.goto_combo
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Start of run", -1)
        has_initial = self._has_initial_imager()
        for r, name in enumerate(self._round_names):
            combo.addItem(self._round_label(r, name, has_initial), r)
        combo.setCurrentIndex(0)
        combo.blockSignals(False)
        combo.setEnabled(combo.count() > 1)

    def _has_initial_imager(self):
        """Whether the first imaging round is a pre-loaded *initial imager*.

        An Exchange design may declare an ``initial_imager`` already in the
        sample — its injection is skipped and it is imaged first — so the
        first round is the "initial imager round" rather than exchange round
        1. Known only from the loaded design; with just a bare Run Sequence
        loaded (no design), the rounds fall back to plain 1-based numbering.
        """
        design = self._service.experiment_design or {}
        settings = (design.get("fluid") or {}).get("settings") or {}
        experiment = settings.get("experiment")
        if not isinstance(experiment, dict):
            return False
        return bool(experiment.get("initial_imager"))

    @staticmethod
    def _round_label(r, name, has_initial):
        """Display name for round ``r`` (0-based) in the round-selection UIs.

        With a pre-loaded initial imager the rounds read "Initial imager
        round", "Round 1", "Round 2", …; without one they read "Round 1",
        "Round 2", … . ``name`` (the imager / target readable name) is
        appended when present.
        """
        if has_initial and r == 0:
            base = "Initial imager round"
        else:
            base = "Round {}".format(r if has_initial else r + 1)
        return base + (": {}".format(name) if name else "")

    @staticmethod
    def _nondark_round_tag(entry):
        """The ``img-<N>`` round tag of a non-dark imaging acquire, or None.

        Parsed from the acquire ``message`` (``'round_img-1-EGFR'`` ->
        ``'img-1'``); the per-round signal values embed the same tag
        (``'done flushing img-1'`` / ``'done setting power round img-1'``), so
        it correlates the round across all three subsystems.
        """
        if not isinstance(entry, dict):
            return None
        m = re.search(r"(img-\d+)", str(entry.get("message", "")))
        return m.group(1) if m else None

    @staticmethod
    def _block_start(entries, idx):
        """Walk back from ``idx`` over contiguous ``wait for signal`` entries.

        Lands on the top of the step's prep block (its power/flush waits), so
        centring shows the whole round-start, not just the acquire line.
        """
        i = idx
        while (
            i > 0
            and isinstance(entries[i - 1], dict)
            and entries[i - 1].get("$type") == "wait for signal"
        ):
            i -= 1
        return i

    def _goto_targets(self, round_index, include_wash=False):
        """Per-subsystem index to centre for the selected major step.

        ``round_index < 0`` is the start of the run (0 everywhere). Otherwise,
        with ``include_wash=False`` (default) each list lands on the START of
        that round's own work — the imager INJECTION for fluid, the imaging
        prep/acquire for img, the power-set for illu — skipping the previous
        round's trailing wash-out. With ``include_wash=True`` each list lands on
        the round-block boundary instead, which lumps in the wash-out of the
        previous imager (so a resume from here re-runs that wash before the new
        imager goes in). Falls back to the round-block start when a tag can't be
        correlated, and clamps to the list end.
        """
        out = {s: 0 for s in _SYSTEMS}
        if round_index < 0:
            return out
        img_entries = self._entries.get("img", [])
        nondark = [
            i
            for i, e in enumerate(img_entries)
            if isinstance(e, dict)
            and e.get("$type") == "acquire"
            and not self._is_dark(e)
            and not self._is_monitoring(e)
        ]
        if round_index >= len(nondark):
            return {
                s: max(len(self._entries.get(s, [])) - 1, 0) for s in _SYSTEMS
            }
        acq_idx = nondark[round_index]
        tag = self._nondark_round_tag(img_entries[acq_idx])

        if include_wash:
            # Wash-inclusive: the top of the round's block, which lumps in the
            # wash-out of the previous imager — start here to re-run that wash.
            return self._round_block_starts(round_index)

        # img: the top of this acquire's prep block.
        out["img"] = self._block_start(img_entries, acq_idx)

        if tag is None:  # unparseable — fall back to the round-block starts.
            blocks = self._round_block_starts(round_index)
            out["fluid"] = blocks["fluid"]
            out["illu"] = blocks["illu"]
            return out

        # fluid: the imager injection — the inject just before this round's
        # "done flushing <tag>" signal, PROVIDED that signal precedes the
        # round's "done imaging <tag>" wait (i.e. the imager is injected
        # before imaging). For a pre-loaded initial imager the flushing is the
        # post-imaging wash, so there is no pre-injection -> stay at 0.
        out["fluid"] = self._fluid_injection_index(tag)
        # illu: the power-set that precedes this round's "done setting power"
        # signal.
        out["illu"] = self._illu_power_index(tag)
        return out

    def _round_block_starts(self, round_index):
        """First entry of ``round_index``'s block per subsystem (wash-inclusive).

        The round-block boundary lumps in the previous imager's wash-out, so a
        resume from here re-runs that wash before the new imager is injected.
        Falls back to the run start (0) for a subsystem with no entry in the
        round.
        """
        out = {}
        for system in _SYSTEMS:
            rounds = self._round_of.get(system) or []
            idx = next(
                (i for i, r in enumerate(rounds) if r == round_index), None
            )
            out[system] = idx if idx is not None else 0
        return out

    def _round_wash_summary(self, round_index):
        """Human summary of the wash-out fluid steps that an "injection only"
        start skips for ``round_index`` — the entries between the round-block
        boundary and the imager injection. Empty when there is no distinct wash.
        """
        fluid = self._entries.get("fluid", [])
        start = self._round_block_starts(round_index).get("fluid", 0)
        inject = self._goto_targets(round_index).get("fluid", 0)
        parts = []
        for e in fluid[start:inject]:
            if not isinstance(e, dict):
                continue
            t = e.get("$type")
            if t == "pump_out":
                parts.append(
                    "pump-out {:g} µl".format(e.get("volume", 0) or 0)
                )
            elif t == "inject":
                parts.append(
                    "inject {:g} µl (reservoir {})".format(
                        e.get("volume", 0) or 0, e.get("reservoir_id", "?")
                    )
                )
        return ", ".join(parts)

    def _fluid_injection_index(self, tag):
        fluid = self._entries.get("fluid", [])
        flush_i = self._signal_index(fluid, "done flushing {}".format(tag))
        wait_i = self._wait_index(fluid, "done imaging round {}".format(tag))
        if flush_i is None or (wait_i is not None and wait_i < flush_i):
            return 0  # pre-loaded initial imager (or no match): run start
        # Back up over the contiguous inject(s) feeding this flush signal.
        i = flush_i
        while (
            i > 0
            and isinstance(fluid[i - 1], dict)
            and fluid[i - 1].get("$type") == "inject"
        ):
            i -= 1
        return i

    def _illu_power_index(self, tag):
        illu = self._entries.get("illu", [])
        sig_i = self._signal_index(
            illu, "done setting power round {}".format(tag)
        )
        if sig_i is None:
            return 0
        i = sig_i
        while (
            i > 0
            and isinstance(illu[i - 1], dict)
            and illu[i - 1].get("$type") in ("set power", "set shutter")
        ):
            i -= 1
        return i

    @staticmethod
    def _signal_index(entries, value):
        for i, e in enumerate(entries):
            if (
                isinstance(e, dict)
                and e.get("$type") == "signal"
                and e.get("value") == value
            ):
                return i
        return None

    @staticmethod
    def _wait_index(entries, value):
        for i, e in enumerate(entries):
            if (
                isinstance(e, dict)
                and e.get("$type") == "wait for signal"
                and e.get("value") == value
            ):
                return i
        return None

    def _on_goto_selected(self, _index):
        """Centre all three lists on the start of the selected round.

        Each list is selected + centred on the START of that round's own work
        (see :meth:`_goto_targets`). The per-list ``currentRowChanged``
        cross-highlight (which would otherwise re-select a *concurrent* step in
        the other lists and clobber the targets) is blocked for the duration.
        """
        round_index = self.goto_combo.currentData()
        if round_index is None:
            return
        targets = self._goto_targets(round_index)
        for system in _SYSTEMS:
            lst = self.step_lists[system]
            if not lst.count():
                continue
            row = min(max(targets.get(system, 0), 0), lst.count() - 1)
            lst.blockSignals(True)
            lst.setCurrentRow(row)
            lst.blockSignals(False)
            lst.scrollToItem(lst.item(row), _CENTER)
        # The list signals were blocked above, so refresh the parameter box
        # explicitly — anchor on the round-defining imaging step (its own
        # list is already positioned; no re-highlight).
        for anchor in ("img", "fluid", "illu"):
            lst = self.step_lists[anchor]
            if lst.count() and lst.currentRow() >= 0:
                self._show_step_params(anchor, lst.currentRow())
                break
        # In replay, jump the timeline to that round's start (its imaging step).
        if self._replay_active and callable(self.on_replay_seek_step):
            self.on_replay_seek_step("img", targets.get("img", 0))

    @staticmethod
    def _is_dark(entry):
        """Whether an entry belongs to a dark-frame acquisition.

        Dark frames are recorded per imager for background/bleaching and are
        *not* a separate exchange round: the builder tags them with ``dark`` in
        the acquire ``name``/``message`` (e.g. ``'EGFR (dark frames)'`` /
        ``'round_img-dark-0-EGFR'``) and in the fluid/illu ``wait for signal``
        value (``'done imaging round dark-0'``). Grouping them with their imager
        gives one round per exchange imager.
        """
        if not isinstance(entry, dict):
            return False
        text = " ".join(
            str(entry.get(k, "")) for k in ("name", "message", "value")
        ).lower()
        return "dark" in text

    @staticmethod
    def _is_monitoring(entry):
        """Whether an acquire is a wash/flush-monitoring movie, not a round.

        Monitoring acquisitions run concurrently with a fluid injection to
        watch washing efficiency; they carry ``monitoring: True`` (and a
        ``'(wash monitor)'`` name / ``round_monitor-`` message). Like dark
        frames, they are folded out of the exchange-round count.
        """
        if not isinstance(entry, dict):
            return False
        if entry.get("monitoring"):
            return True
        text = " ".join(
            str(entry.get(k, "")) for k in ("name", "message")
        ).lower()
        return "monitor" in text

    @classmethod
    def _is_round_marker(cls, entry):
        """Whether an entry marks the end of a round for its subsystem.

        Each PycroFlow round is one *exchange imager*; subsystems sync on its
        imaging acquisition. So a round closes at an ``acquire`` (imaging) or at
        the ``wait for signal`` on the imaging subsystem (fluid/illumination
        wait for imaging to finish before the next round) -- but a dark-frame
        acquisition (and its fluid/illu wait) is folded into the imager's round,
        not counted separately.
        """
        if (
            not isinstance(entry, dict)
            or cls._is_dark(entry)
            or cls._is_monitoring(entry)
        ):
            return False
        type_ = entry.get("$type")
        if type_ == "acquire":
            return True
        if type_ == "wait for signal" and entry.get("target") == "img":
            return True
        return False

    @classmethod
    def _round_indices(cls, entries):
        """Return the round index of each entry (markers before it)."""
        out = []
        seen = 0
        for entry in entries:
            out.append(seen)
            if cls._is_round_marker(entry):
                seen += 1
        return out

    # --- live progress

    def _poll_progress(self):
        prog = self._service.progress()
        if not prog:
            return
        self._set_overall_bar(prog)
        done_rounds, total_rounds = self._round_counts(prog.get("img"))
        self._set_step_status(prog, done_rounds, total_rounds)
        round_remaining = self._update_current_round_bar(
            prog, done_rounds, total_rounds
        )
        self._update_time_summary(
            estimate_remaining(self._durations, prog), round_remaining
        )
        self._update_substep_bars()
        self._shade_steps(prog)
        self._check_finished()

    def _set_overall_bar(self, prog):
        """Overall bar + count from a ``{sys: (cur, total)}`` progress map."""
        done = sum(c for c, _ in prog.values())
        total = sum(t for _, t in prog.values())
        pct = int(100 * done / total) if total else 0
        self.overall_bar.setValue(pct)
        self.overall_count.setText("{}/{}".format(done, total))

    def _set_step_status(self, prog, done_rounds, total_rounds):
        """The single Round-k/N + per-subsystem step-status line."""
        parts = []
        if total_rounds:
            # 1-based number of the round currently executing, plus a short
            # description of what that round images (imager / target / RESI).
            current_round = min(done_rounds + 1, total_rounds)
            label = ""
            if 0 <= current_round - 1 < len(self._round_names):
                label = self._round_names[current_round - 1]
            parts.append(
                "Round {}/{}{}".format(
                    current_round,
                    total_rounds,
                    ": {}".format(label) if label else "",
                )
            )
        for key in _SYSTEMS:
            if key in prog:
                cur, tot = prog[key]
                parts.append(
                    "{} {}/{} ({})".format(
                        key, cur, tot, self._step_name(key, cur)
                    )
                )
        self.step_status.setText("      ".join(parts))

    def _current_round_counts(self, prog, current_round):
        """(done, total, remaining_s) steps for ``current_round`` across systems.

        Pure — no stopwatch/UI side effects, so both the live bar and the replay
        bar can use it.
        """
        done = total = 0
        remaining = 0.0
        for system in _SYSTEMS:
            cur = prog.get(system, (0, 0))[0]
            durs = self._durations.get(system, [])
            for idx, rnd in enumerate(self._round_of.get(system, [])):
                if rnd == current_round:
                    total += 1
                    if idx < cur:
                        done += 1
                    elif idx < len(durs):
                        remaining += durs[idx]
        return done, total, remaining

    def _check_finished(self):
        """Leave the running state once every subsystem has finished.

        The orchestrator runs to completion on its own threads but does not
        announce it; we detect it here (the poll already runs while RUNNING)
        and call ``end()``, which transitions to FINISHED. That re-enables the
        run controls and unlocks the hardware tabs via the usual state-change
        handlers.
        """
        # A run can reach a terminal state two ways: completing all steps, or a
        # handler aborting it on an unrecoverable step error (e.g. the ibidi
        # valve failing after its retries). The service centralizes that
        # decision and drives the transition (through abort()/end(), notifying
        # observers); here we only add the loud error surfacing. It is
        # NON-blocking — this runs on the progress-poll timer, so a modal
        # dialog would freeze the event loop.
        terminal = self._service.finalize_if_done()
        if terminal is ExperimentState.ABORTED:
            msg = self._service.error_message() or "unknown error"
            self._on_log("RUN ABORTED — step error: {}".format(msg))
            self.state_label.setText("aborted — step error (see log)")
            self.state_label.setStyleSheet(
                "color: #d9534f; font-weight: bold;"
            )

    def _set_substep_visible(self, system, visible):
        for w in self.substep_bars[system]:
            w.setVisible(visible)

    def _update_substep_bars(self):
        """Update the per-subsystem within-step bars (hidden when N/A)."""
        getter = getattr(self._service, "step_progress", None)
        sp = getter() if callable(getter) else {}
        if not isinstance(sp, dict):
            sp = {}
        for system in _SYSTEMS:
            prog = sp.get(system)
            if not (isinstance(prog, (tuple, list)) and len(prog) == 3):
                self._set_substep_visible(system, False)
                continue
            cur, tot, name = prog
            _, bar, count = self.substep_bars[system]
            bar.setValue(int(100 * cur / tot) if tot else 0)
            count.setText(self._substep_caption(name, cur, tot))
            self._set_substep_visible(system, True)

    @staticmethod
    def _substep_caption(name, cur, tot):
        # Imaging counts frames; the fluid steps (incubate / inject /
        # pump_out) are time-based and shown in seconds.
        if name == "frames":
            return "frames {}/{}".format(int(cur), int(tot))
        return "{} {:.0f}/{:.0f} s".format(name, cur, tot)

    def _step_name(self, system, cur):
        """Human-readable action a subsystem is currently on (or 'done').

        E.g. ``'inject Imager 1'`` / ``'acquire EGFR'`` / ``'wait'`` instead of
        the raw ``$type``, so the status line reads as what is happening now.
        """
        entries = self._entries.get(system, [])
        if 0 <= cur < len(entries) and isinstance(entries[cur], dict):
            return action_label(entries[cur], self._reservoir_names)
        if entries and cur >= len(entries):
            return "done"
        return "—"

    @staticmethod
    def _acquire_label(entry):
        """Short human-readable description of an acquire (round) entry.

        Uses the ``name`` the protocol builder attaches (e.g. ``'R1'`` for
        Exchange-PAINT, ``'A1 RESI round 2'`` / ``'A1 barcode (pre)'`` for
        SPH-RESI). Falls back to the legacy ``message`` (minus its
        ``round_`` prefix) for protocols built before names existed.
        """
        name = entry.get("name")
        if name:
            return str(name)
        msg = entry.get("message")
        if isinstance(msg, str):
            return msg[len("round_") :] if msg.startswith("round_") else msg
        return ""

    def _round_counts(self, img_prog):
        """(completed_rounds, total_rounds) from the imaging acquisitions.

        One round per *exchange imager*: dark-frame acquisitions are folded into
        their imager's round, not counted separately. ``done_rounds`` is the
        number of imager rounds fully behind the one currently imaging.
        """
        protocol = self._service.protocol or {}
        img = protocol.get("img", {})
        entries = (
            img.get("protocol_entries", []) if isinstance(img, dict) else []
        )
        acquire_idx = [
            i
            for i, e in enumerate(entries)
            if isinstance(e, dict)
            and e.get("$type") == "acquire"
            and not self._is_dark(e)
            and not self._is_monitoring(e)
        ]
        total_rounds = len(acquire_idx)
        if not total_rounds:
            return 0, 0
        cur = img_prog[0] if img_prog else 0
        # The imager group cur is in = number of imager acquires reached
        # (<= cur); the rounds fully behind it are that minus one.
        started = sum(1 for i in acquire_idx if i <= cur)
        done_rounds = max(0, started - 1)
        return done_rounds, total_rounds

    def _update_current_round_bar(self, prog, done_rounds, total_rounds):
        """Show step progress within the round currently being executed.

        Counts, across all subsystems, the steps belonging to the in-progress
        round (index ``done_rounds``) and how many of those are done. Returns
        the estimated seconds of work left in the round (for the time line).
        """
        if not total_rounds:
            self.current_round_bar.setValue(0)
            self.current_round_count.setText("—")
            return 0.0
        current = min(done_rounds, total_rounds)
        # Restart the round stopwatch whenever execution moves to a new round,
        # so its elapsed reading is time spent in the *current* round.
        if current != self._round_index_seen:
            self._round_index_seen = current
            self._round_sw.reset()
            if self._service.state is ExperimentState.RUNNING:
                self._round_sw.start()
        done, total, remaining = self._current_round_counts(prog, current)
        pct = int(100 * done / total) if total else 0
        self.current_round_bar.setValue(pct)
        self.current_round_count.setText("{}/{}".format(done, total))
        return remaining

    def _shade_steps(self, prog):
        active = self._service.state in _ACTIVE_STATES
        for system in _SYSTEMS:
            lst = self.step_lists[system]
            cur, _ = prog.get(system, (0, 0))
            for idx in range(lst.count()):
                item = lst.item(idx)
                if item is None:
                    continue
                if idx < cur:
                    item.setBackground(_FINISHED_COLOR)
                elif idx == cur and active:
                    item.setBackground(_ACTIVE_COLOR)
                else:
                    item.setBackground(QBrush())

    def _on_step_selected(self, system, row):
        """Show the clicked step's parameters and correlate the other lists.

        Three lists feed one parameter box (which shows the *last* clicked
        step). Clicking also selects + centres, in the other two systems, the
        step they will be in while the clicked step runs (traced via the
        signal / wait-for-signal happens-before graph).
        """
        if row < 0:
            # Deselection — e.g. from clearing another list, or repopulating.
            return
        if self._replay_active and callable(self.on_replay_seek_step):
            # In replay, clicking a step jumps the timeline to when that step
            # became active (the ReplayBar seeks); the recorded progress then
            # shades the lists.
            self._show_step_params(system, row)
            self._refresh_edit_controls(self._service.state)
            self.on_replay_seek_step(system, row)
            return
        self._highlight_concurrent(system, row)
        self._show_step_params(system, row)
        self._refresh_edit_controls(self._service.state)

    def _highlight_concurrent(self, system, row):
        """Select + centre the concurrent step in the OTHER two lists."""
        corr = self._concurrent_indices(system, row)
        for other, lst in self.step_lists.items():
            if other == system:
                continue
            lst.blockSignals(True)
            j = corr.get(other)
            if j is not None and 0 <= j < lst.count():
                lst.setCurrentRow(j)
                lst.scrollToItem(lst.item(j), _CENTER)
            else:
                lst.setCurrentRow(-1)
            lst.blockSignals(False)

    def _show_step_params(self, system, row):
        """Populate the editable parameter box from ``system``'s step ``row``.

        Separate from :meth:`_highlight_concurrent` so callers that have
        already positioned the lists (the Go-to selector, which blocks the
        list signals) can refresh the box without re-triggering the
        cross-highlight.
        """
        self._current_sys = system
        self._current_row = row
        self.step_table.setRowCount(0)
        entries = self._entries.get(system, [])
        if row < 0 or row >= len(entries):
            self.step_param_label.setText("Select a step above to view it.")
            self.apply_btn.setEnabled(False)
            return
        entry = entries[row]
        type_ = entry.get("$type", "?") if isinstance(entry, dict) else "?"
        self.step_param_label.setText(
            "{} · step {}: {}".format(_SYSTEM_LABELS[system], row, type_)
        )
        if not isinstance(entry, dict):
            # Non-dict entry: show it read-only, nothing to edit.
            self._set_value_row(0, "value", entry, editable=False)
            self.step_table.setRowCount(1)
            self.apply_btn.setEnabled(False)
            return
        # '$type' first (read-only — it is the schema discriminator), then
        # the remaining parameters in definition order.
        keys = [k for k in entry if k != "$type"]
        if "$type" in entry:
            keys = ["$type"] + keys
        self.step_table.setRowCount(len(keys))
        for r, key in enumerate(keys):
            self._set_value_row(r, key, entry[key], editable=(key != "$type"))
        self.apply_btn.setEnabled(True)

    def _on_apply(self):
        """Write edited table values back into the selected step entry.

        The entry is a reference into the loaded protocol, so this mutates
        the protocol the orchestrator runs (future, not-yet-executed steps
        pick up the change). Fields that fail type coercion are left
        unchanged and reported.
        """
        entries = self._entries.get(self._current_sys, [])
        row = self._current_row
        if row < 0 or row >= len(entries):
            return
        entry = entries[row]
        if not isinstance(entry, dict):
            return
        errors = []
        for r in range(self.step_table.rowCount()):
            key_item = self.step_table.item(r, 0)
            value_item = self.step_table.item(r, 1)
            if key_item is None or value_item is None:
                continue
            key = key_item.text()
            if key == "$type":
                continue
            original = value_item.data(Qt.ItemDataRole.UserRole)
            try:
                entry[key] = self._coerce(value_item.text(), original)
            except (ValueError, SyntaxError) as exc:
                errors.append("{}: {}".format(key, exc))
        if errors:
            QMessageBox.warning(
                self,
                "Could not apply some values",
                "These fields were left unchanged:\n\n" + "\n".join(errors),
            )
        # Re-render from the stored entry so displayed text and the cached
        # value types reflect what was actually written.
        self._on_step_selected(self._current_sys, row)
        # A parameter edit (e.g. an acquire step's frames / t_exp) changes the
        # duration estimate and, like a structural edit, makes the run a
        # non-faithful instance — refresh the estimates + modified badge so the
        # ETA/total track the edit instead of going stale.
        self._service.mark_protocol_modified()
        self._refresh_durations()
        self._update_total_estimate_label()
        self._update_modified_badge()

    # --- structural sequence editing (add / duplicate / delete / move)

    def _refresh_edit_controls(self, state):
        """Enable the edit toolbar only when a sequence can be edited.

        Editing is allowed when nothing is running (``state in _CAN_LOAD``) and
        a protocol is loaded. Add needs a target system; the per-row actions
        need a selected row. The add-type combo is repopulated for the selected
        system so only that subsystem's valid step types are offered.
        """
        can_edit = state in _CAN_LOAD and bool(self._service.protocol)
        system = self._current_sys
        row = self._current_row
        has_system = can_edit and system in _SYSTEM_ENTRY_TYPES
        has_row = has_system and 0 <= row < len(self._entries.get(system, []))
        # Populate the add-type combo for the selected system.
        wanted = _SYSTEM_ENTRY_TYPES.get(system, []) if has_system else []
        current = [
            self.add_type_combo.itemText(i)
            for i in range(self.add_type_combo.count())
        ]
        if current != wanted:
            self.add_type_combo.blockSignals(True)
            self.add_type_combo.clear()
            self.add_type_combo.addItems(wanted)
            self.add_type_combo.blockSignals(False)
        self.add_type_combo.setEnabled(has_system)
        self.add_step_btn.setEnabled(has_system)
        self.dup_step_btn.setEnabled(has_row)
        self.del_step_btn.setEnabled(has_row)
        self.move_up_btn.setEnabled(has_row and row > 0)
        self.move_down_btn.setEnabled(
            has_row and row < len(self._entries.get(system, [])) - 1
        )

    def _protocol_entries(self, system):
        """The underlying (mutable) protocol entry list for ``system``.

        Edits must mutate the list the orchestrator runs — ``self._entries`` is
        a shallow copy rebuilt on every repopulate, so inserting/removing there
        would be lost. Returns None when the system is absent.
        """
        proto = self._service.protocol or {}
        sub = proto.get(system)
        if isinstance(sub, dict) and isinstance(
            sub.get("protocol_entries"), list
        ):
            return sub["protocol_entries"]
        return None

    def _after_structural_edit(self, system, select_row):
        """Common tail for every structural edit.

        Flags the run modified, re-renders the lists, restores the selection,
        refreshes the duration estimates + modified badge, and runs the
        (non-blocking) consistency check.
        """
        self._service.mark_protocol_modified()
        # A structural edit desyncs the step lists from any recorded run, so a
        # stale replay would highlight the wrong steps — drop it (the main
        # window clears the ReplayBar, which exits replay mode if active).
        if callable(self.on_sequence_edited):
            self.on_sequence_edited()
        self._populate_steps()
        self._update_modified_badge()
        # Restore a sensible selection so the user can keep editing.
        entries = self._entries.get(system, [])
        if entries:
            row = min(max(select_row, 0), len(entries) - 1)
            lst = self.step_lists[system]
            lst.setCurrentRow(row)  # fires _on_step_selected -> params + edit
        else:
            self._current_sys = system
            self._current_row = -1
            self._refresh_edit_controls(self._service.state)
        self._check_consistency_inline()

    def _on_add_step(self):
        system = self._current_sys
        entries = self._protocol_entries(system)
        if entries is None:
            return
        type_ = self.add_type_combo.currentText()
        template = _NEW_ENTRY_TEMPLATES.get(type_)
        if template is None:
            return
        at = self._current_row + 1 if self._current_row >= 0 else len(entries)
        entries.insert(at, copy.deepcopy(template))
        self._after_structural_edit(system, at)

    def _on_duplicate_step(self):
        system = self._current_sys
        entries = self._protocol_entries(system)
        row = self._current_row
        if entries is None or not (0 <= row < len(entries)):
            return
        entries.insert(row + 1, copy.deepcopy(entries[row]))
        self._after_structural_edit(system, row + 1)

    def _on_delete_step(self):
        system = self._current_sys
        entries = self._protocol_entries(system)
        row = self._current_row
        if entries is None or not (0 <= row < len(entries)):
            return
        del entries[row]
        self._after_structural_edit(system, row)

    def _on_move_step(self, delta):
        system = self._current_sys
        entries = self._protocol_entries(system)
        row = self._current_row
        if entries is None or not (0 <= row < len(entries)):
            return
        j = row + delta
        if not (0 <= j < len(entries)):
            return
        entries[row], entries[j] = entries[j], entries[row]
        self._after_structural_edit(system, j)

    def _update_modified_badge(self):
        self.modified_label.setVisible(
            bool(getattr(self._service, "protocol_modified", False))
        )

    def _check_consistency_inline(self):
        """Show a non-blocking consistency hint for the edited sequence."""
        issues = self._service.check_runnable()
        if issues:
            self.consistency_label.setStyleSheet("color: #d9534f;")
            self.consistency_label.setText(
                "⚠ Sequence problem:  " + "   ".join(issues)
            )
        else:
            self.consistency_label.setStyleSheet("color: #2e7d32;")
            self.consistency_label.setText("✓ Sequence consistent")

    # --- editing helpers

    def _set_value_row(self, r, key, value, editable):
        key_item = QTableWidgetItem(str(key))
        key_item.setFlags(key_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.step_table.setItem(r, 0, key_item)

        value_item = QTableWidgetItem(self._format_value(value))
        # Stash the original value so _coerce knows the target type.
        value_item.setData(Qt.ItemDataRole.UserRole, value)
        if not editable:
            value_item.setFlags(
                value_item.flags() & ~Qt.ItemFlag.ItemIsEditable
            )
        self.step_table.setItem(r, 1, value_item)

    @staticmethod
    def _format_value(value):
        """Render a value for the cell. Containers use a literal-parseable
        repr so :meth:`_coerce` can round-trip them via ast.literal_eval."""
        if isinstance(value, (list, dict, tuple)):
            return repr(value)
        return str(value)

    @staticmethod
    def _coerce(text, original):
        """Convert edited cell text back to the original value's type.

        Booleans accept true/false/1/0/yes/no/on/off; ints and floats parse
        directly; strings pass through; None and container types are parsed
        as Python literals. Raises ValueError/SyntaxError on bad input.
        """
        text = text.strip()
        if isinstance(original, bool):  # before int — bool subclasses int
            low = text.lower()
            if low in ("true", "1", "yes", "on"):
                return True
            if low in ("false", "0", "no", "off"):
                return False
            raise ValueError("expected a boolean")
        if isinstance(original, int):
            return int(text)
        if isinstance(original, float):
            return float(text)
        if isinstance(original, str):
            return text
        # None or container types: parse a Python literal.
        return ast.literal_eval(text)
