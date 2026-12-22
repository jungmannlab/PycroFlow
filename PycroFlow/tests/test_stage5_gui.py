"""Headless tests for the Stage 5 Qt GUI.

Run with the offscreen Qt platform so no display is needed. Skipped
entirely when PyQt6 is not installed (e.g. a minimal CI job without the
[gui] extra). These cover the wiring we can verify without a human: the
package is import-safe without PyQt6, the qt_bridge translates service
observer callbacks into Qt signals, the main window builds with all four
tabs, and the monet tab degrades to a placeholder when monet is absent and
embeds a window when it's present.

What these do NOT cover (needs the lab Windows box with real instruments):
live acquisition, real laser control from the monet tab, and the
single-process MM Core conflict resolution.
"""

import importlib
import os
import sys
import types
import unittest

from PycroFlow import configs

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PyQt6  # noqa: F401

    _HAVE_PYQT6 = True
except ImportError:
    _HAVE_PYQT6 = False

# CI isolates the Qt GUI tests into their own process. Under one-process
# `unittest discover`, the native worker threads the live-analysis process
# backend leaks (spawn Processes + loguru's enqueue writer on a multiprocessing
# queue) outlive their own tests, and a leftover native thread alongside
# PyQt6's offscreen event loop SIGSEGVs the whole run on the hosted runner. The
# CI's main pass sets this flag to skip the Qt modules, then runs them alone in
# a fresh interpreter where no such threads exist.
if os.environ.get("PYCROFLOW_ISOLATE_GUI_TESTS") == "1":
    raise unittest.SkipTest(
        "GUI tests run in a dedicated CI process "
        "(PYCROFLOW_ISOLATE_GUI_TESTS=1)"
    )


def _import_safe_without_pyqt6():
    """import PycroFlow.gui must not import PyQt6 at package level."""
    mod = importlib.import_module("PycroFlow.gui")
    return mod


class TestGuiImportSafety(unittest.TestCase):

    def test_package_import_does_not_require_pyqt6(self):
        # Importing the package should succeed and must not pull PyQt6 in by
        # itself (the Qt-dependent modules import it lazily).
        before = "PyQt6" in sys.modules
        _import_safe_without_pyqt6()
        # If PyQt6 wasn't already loaded, importing the package shouldn't
        # have loaded it. (When it was already loaded by another test, we
        # can't assert much — just that the import works.)
        if not before:
            self.assertNotIn("PyQt6", sys.modules)


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestDesignFormInteractions(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_reservoir_table_is_collapsible(self):
        from PycroFlow.gui.widgets.schema_form import (
            FormContext,
            _FixedKeyMappingEditor,
        )

        ctx = FormContext()
        ctx.set_options("reservoir_ids", [1, 2, 3])
        m = _FixedKeyMappingEditor(
            int,
            str,
            {1: "R1"},
            "reservoir names",
            rows_from="reservoir_ids",
            context=ctx,
        )
        # Collapsed by default (left-side disclosure arrow, like _ModelEditor).
        self.assertFalse(m._content.isVisibleTo(m))
        m._set_expanded(True)
        self.assertTrue(m._content.isVisibleTo(m))

    def test_imagers_autofill_one_per_reservoir(self):
        from PycroFlow.gui.widgets.schema_form import (
            FormContext,
            _ListChoiceEditor,
        )

        ctx = FormContext()
        ctx.set_options("reservoir_names", ["R1", "R2", "R3"])
        lc = _ListChoiceEditor(
            str, ["R1"], "rounds", choices_key="reservoir_names", context=ctx
        )
        lc._autofill()
        self.assertEqual(lc.get_value(), ["R1", "R2", "R3"])

    def test_autofill_excludes_special_reservoirs(self):
        from PycroFlow.gui.widgets.schema_form import (
            FormContext,
            _FixedKeyMappingEditor,
            _ListChoiceEditor,
        )

        ctx = FormContext()
        ctx.set_options("reservoir_ids", [1, 2, 3])
        ctx.set_options("special_reservoir_ids", ["2"])  # id 2 is a buffer
        rn = _FixedKeyMappingEditor(
            int,
            str,
            {1: "Imager", 2: "Buffer", 3: "Other"},
            "reservoir names",
            rows_from="reservoir_ids",
            provides="reservoir_names",
            context=ctx,
        )
        rn._notify()
        self.assertEqual(
            ctx.get("reservoir_names_nonspecial"), ["Imager", "Other"]
        )
        lc = _ListChoiceEditor(
            str,
            [],
            "rounds",
            choices_key="reservoir_names",
            context=ctx,
            autofill_key="reservoir_names_nonspecial",
        )
        lc._autofill()
        self.assertEqual(lc.get_value(), ["Imager", "Other"])


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestSplash(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_volume_plot_live_cursor(self):
        from PycroFlow.gui.widgets.volume_plot import VolumePlot

        plot = VolumePlot()
        plot.set_series(
            [{"name": "s", "color": "#f9e2af", "values": [0, 1, 2, 3, 4]}]
        )
        plot.set_current_step(2)
        self.assertEqual(plot._current, 2)
        plot.set_current_step(None)
        self.assertIsNone(plot._current)

    def test_schematic_sample_level_gauge(self):
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        sch = FluidSchematic()
        sch.set_sample_level(0.5, "100 µl")
        self.assertEqual(sch._sample_fill, (0.5, "100 µl"))
        sch.set_sample_level(None)
        self.assertIsNone(sch._sample_fill)

    def test_make_splash_builds_a_painted_pixmap(self):
        from PyQt6.QtWidgets import QSplashScreen

        from PycroFlow.gui.app import _make_splash

        splash = _make_splash()
        self.assertIsInstance(splash, QSplashScreen)
        self.assertFalse(splash.pixmap().isNull())

    def test_volume_plot_renders_with_rounds_and_maps_hover(self):
        from PyQt6.QtGui import QPainter, QPixmap

        from PycroFlow.gui.widgets.volume_plot import VolumePlot

        plot = VolumePlot(title="Sample")
        plot.resize(480, 300)
        series = [
            {"name": "sample", "color": "#f9e2af", "values": list(range(21))}
        ]
        plot.set_series(
            series,
            threshold=15,
            threshold_label="cap",
            round_boundaries=[(0, "R1"), (10, "R2")],
        )
        self.assertEqual(plot._rounds, [(0, "R1"), (10, "R2")])
        pm = QPixmap(480, 300)
        painter = QPainter(pm)
        plot.render(painter)
        painter.end()
        # After a paint, mouse-x maps to a step index within range.
        self.assertIsNotNone(plot._geom)
        left, plot_w, _t, _ph, _n = plot._geom
        self.assertEqual(plot._index_at(left), 0)
        self.assertEqual(plot._index_at(left + plot_w), 20)


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestQtBridge(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_state_observer_emits_signal(self):
        from PycroFlow.services import ExperimentService, ExperimentState
        from PycroFlow.gui.qt_bridge import QtBridge

        svc = ExperimentService()
        bridge = QtBridge(svc)
        received = []
        bridge.state_changed.connect(lambda o, n: received.append((o, n)))

        from PycroFlow.examples.demo_protocols import protocol

        svc.load_protocol(protocol)

        # Same-thread emission is synchronous under DirectConnection.
        self.assertEqual(
            received, [(ExperimentState.IDLE, ExperimentState.LOADED)]
        )

    def test_log_observer_emits_signal(self):
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.qt_bridge import QtBridge

        svc = ExperimentService()
        bridge = QtBridge(svc)
        lines = []
        bridge.log_message.connect(lambda m: lines.append(m))

        from PycroFlow.examples.demo_protocols import protocol

        svc.load_protocol(protocol)

        self.assertTrue(any("loaded" in m for m in lines))


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestMainWindow(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        # Loading a design chdirs to its folder; keep test output out of the
        # checkout for whatever runs next.
        from PycroFlow.tests import chdir_to_test_output

        chdir_to_test_output()

    def _build(self):
        from PycroFlow.services import ExperimentService, SystemService
        from PycroFlow.gui.main_window import PycroFlowMainWindow

        return PycroFlowMainWindow(ExperimentService(), SystemService())

    def test_builds_tabs(self):
        w = self._build()
        self.assertEqual(w.tabs.count(), 9)
        self.assertEqual(
            [w.tabs.tabText(i) for i in range(9)],
            [
                "Experiment Design",
                "Run Sequence",
                "Fluid",
                "Imaging",
                "Webcams",
                "Live",
                "Monet",
                "Setup",
                "Doctor",
            ],
        )

    def test_live_tab_attaches_to_runs_live_service(self):
        """WP-LIVE-INT: entering a run state connects the Live tab's shell to
        the run's LiveAnalysisService; leaving it unsubscribes (the shell
        keeps showing the last metrics)."""
        from PycroFlow.live_analysis.service import LiveAnalysisService
        from PycroFlow.services import ExperimentState

        w = self._build()
        self.assertIsNone(w._live_connected)
        service = LiveAnalysisService()
        w._experiment_service._live._service = service
        w._on_experiment_state(
            ExperimentState.LOADED, ExperimentState.ORCHESTRATING
        )
        self.assertIs(w._live_connected, service)
        # The shell's bridge subscribed to the service's update hub.
        self.assertIn(
            w.live_tab.shell._bridge.seam_client, service.hub._clients
        )
        # Connecting shows the run on the status line, and the sticky state
        # reaches the just-attached shell (a real run spends its first
        # minutes in fluid steps — without this the tab showed 'idle').
        self.assertIn("watching run", w.live_tab.preview_status.text())
        w._on_experiment_state(
            ExperimentState.RUNNING, ExperimentState.FINISHED
        )
        self.assertIsNone(w._live_connected)
        self.assertNotIn(
            w.live_tab.shell._bridge.seam_client, service.hub._clients
        )
        self.assertEqual(w.live_tab.preview_status.text(), "")

    def test_live_tab_says_when_run_live_analysis_is_off(self):
        from PycroFlow.services import ExperimentState

        w = self._build()
        # No live service (e.g. camera_info missing) -> the tab says so
        # instead of looking dead.
        w._on_experiment_state(
            ExperimentState.LOADED, ExperimentState.ORCHESTRATING
        )
        self.assertIn("live analysis off", w.live_tab.preview_status.text())

    def test_run_lock_waits_for_preview_teardown(self):
        """Taking the camera for a run blocks briefly on the MM-preview
        teardown (bounded), so MM Live mode is off and the RAM-peek poller has
        released the ZMQ bridge before the run's first acquisition — a
        concurrent peek during an MDA start can wedge the MM handshake.
        Leaving the run lock must not block on the preview."""
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState

        w = self._build()
        w._preview = MagicMock()
        w._preview.wait.return_value = True

        w._on_experiment_state(
            ExperimentState.LOADED, ExperimentState.ORCHESTRATING
        )
        # Blocked on the teardown, with a bounded timeout (never an unbounded
        # join that could hard-freeze the GUI on a slow ZMQ close).
        w._preview.wait.assert_called_once_with(timeout=3.0)

        w._preview.wait.reset_mock()
        w._on_experiment_state(
            ExperimentState.RUNNING, ExperimentState.FINISHED
        )
        w._preview.wait.assert_not_called()

    def test_live_tab_preview_toggle(self):
        """The MM-preview toggle connects the shell to the session's service,
        bounces back when preview is unavailable, and run-lock stops it."""
        from PycroFlow.gui.tabs.live_tab import LiveTabHost
        from PycroFlow.live_analysis.service import LiveAnalysisService

        calls = {"stop": 0}
        service = LiveAnalysisService()

        def stopped():
            calls["stop"] += 1

        # Unavailable: the toggle bounces back unchecked, no stop fired.
        host = LiveTabHost(
            on_start_preview=lambda: None, on_stop_preview=stopped
        )
        host.preview_btn.setChecked(True)
        self.assertFalse(host.preview_btn.isChecked())
        self.assertEqual(calls["stop"], 0)

        # Available: shell subscribes; untoggling stops + unsubscribes.
        host2 = LiveTabHost(
            on_start_preview=lambda: service, on_stop_preview=stopped
        )
        host2.preview_btn.setChecked(True)
        self.assertIn(host2.shell._bridge.seam_client, service.hub._clients)
        host2.preview_btn.setChecked(False)
        self.assertEqual(calls["stop"], 1)
        self.assertNotIn(host2.shell._bridge.seam_client, service.hub._clients)

        # Run lock while previewing: preview stops, toggle disables.
        host2.preview_btn.setChecked(True)
        host2.set_run_lock(True)
        self.assertEqual(calls["stop"], 2)
        self.assertFalse(host2.preview_btn.isChecked())
        self.assertFalse(host2.preview_btn.isEnabled())
        host2.set_run_lock(False)
        self.assertTrue(host2.preview_btn.isEnabled())

        # Service-side end (sidebar Early-abort): the toggle unlatches and
        # the stop callback fires once the abort update reaches the shell.
        host2.preview_btn.setChecked(True)
        service.request_abort()
        self.assertFalse(host2.preview_btn.isChecked())
        self.assertEqual(calls["stop"], 3)

    def test_sidebar_core_controls_steer_the_preview_overlay(self):
        """The sidebar's box-size / min-net-gradient spinboxes reach the
        preview session (seeded at preview start, updated live) — the drawn
        boxes always match the entered values."""
        from PycroFlow.gui.tabs.live_tab import LiveTabHost
        from PycroFlow.live_analysis.service import LiveAnalysisService

        seen = []
        host = LiveTabHost(
            on_start_preview=lambda: LiveAnalysisService(),
            on_overlay_params=seen.append,
        )
        host.preview_btn.setChecked(True)
        # Seeded once at start with the sidebar's current values.
        self.assertTrue(seen)
        self.assertEqual(seen[-1]["Min. Net Gradient"], 5000)
        # Live updates follow the spinboxes.
        host.shell.sidebar.min_gradient.setValue(1234)
        self.assertEqual(seen[-1]["Min. Net Gradient"], 1234)
        host.shell.sidebar.box_size.setValue(9)
        self.assertEqual(seen[-1]["Box Size"], 9)

    def test_window_title_has_version(self):
        from PycroFlow import __version__

        w = self._build()
        self.assertIn(__version__, w.windowTitle())

    def test_run_controls_live_in_run_sequence_tab(self):
        from PycroFlow.examples.demo_protocols import protocol
        from PycroFlow.services import ExperimentState

        w = self._build()
        tab = w.run_sequence_tab
        # Idle: only Load is available.
        self.assertTrue(tab.load_btn.isEnabled())
        self.assertFalse(tab.start_btn.isEnabled())
        self.assertFalse(tab.pause_resume_btn.isEnabled())
        self.assertFalse(tab.abort_btn.isEnabled())
        # Loaded: Start + Load available, Abort not.
        tab._service.load_protocol(protocol)
        self.assertTrue(tab.start_btn.isEnabled())
        self.assertTrue(tab.load_btn.isEnabled())
        self.assertFalse(tab.abort_btn.isEnabled())
        # Running: the toggle shows Pause; Load is disabled.
        tab._service._set_state(ExperimentState.RUNNING)
        self.assertEqual(tab.pause_resume_btn.text(), "Pause")
        self.assertTrue(tab.pause_resume_btn.isEnabled())
        self.assertTrue(tab.abort_btn.isEnabled())
        self.assertFalse(tab.load_btn.isEnabled())
        # Paused: the same toggle shows Resume.
        tab._service._set_state(ExperimentState.PAUSED)
        self.assertEqual(tab.pause_resume_btn.text(), "Resume")
        self.assertTrue(tab.pause_resume_btn.isEnabled())

    def test_pause_resume_toggle_calls_service(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._on_pause_resume()
        svc.pause.assert_called_once()
        svc.resume.assert_not_called()
        svc.state = ExperimentState.PAUSED
        tab._on_pause_resume()
        svc.resume.assert_called_once()

    def _two_round_tab(self):
        """An ExperimentTab (mock service) primed with a two-round sequence."""
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.LOADED
        svc.protocol_modified = False
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._round_names = ["EGFR", "Tom20"]
        tab._entries = {
            "img": [
                {"$type": "acquire", "message": "round_img-0-EGFR"},
                {"$type": "acquire", "message": "round_img-1-Tom20"},
            ],
            "fluid": [],
            "illu": [],
        }
        tab._round_of = {"fluid": [], "img": [0, 1], "illu": []}
        return svc, tab

    def test_start_at_round_launches_with_targets(self):
        from unittest.mock import patch
        from PycroFlow.gui.tabs import experiment_tab as et

        svc, tab = self._two_round_tab()
        expected = tab._goto_targets(1)  # the second round
        with (
            patch.object(
                et.QInputDialog,
                "getItem",
                return_value=("Round 2: Tom20", True),
            ),
            patch.object(
                et.QMessageBox,
                "warning",
                return_value=et.QMessageBox.StandardButton.Yes,
            ),
        ):
            tab._on_start_at_round()
        svc.start.assert_called_once_with(system_steps=expected)

    def test_start_at_round_cancel_does_not_launch(self):
        from unittest.mock import patch
        from PycroFlow.gui.tabs import experiment_tab as et

        svc, tab = self._two_round_tab()
        # Confirmation declined -> no run starts.
        with (
            patch.object(
                et.QInputDialog,
                "getItem",
                return_value=("Round 2: Tom20", True),
            ),
            patch.object(
                et.QMessageBox,
                "warning",
                return_value=et.QMessageBox.StandardButton.Cancel,
            ),
        ):
            tab._on_start_at_round()
        svc.start.assert_not_called()
        # Dismissing the round picker likewise does nothing.
        with (
            patch.object(
                et.QInputDialog, "getItem", return_value=("", False)
            ) as pick,
            patch.object(et.QMessageBox, "warning") as warn,
        ):
            tab._on_start_at_round()
        pick.assert_called_once()
        warn.assert_not_called()
        svc.start.assert_not_called()

    def test_start_at_round_button_enabled_only_when_startable(self):
        from PycroFlow.services import ExperimentState

        svc, tab = self._two_round_tab()
        # Loaded with >1 round -> offered.
        tab._refresh_controls(ExperimentState.LOADED)
        self.assertTrue(tab.start_at_btn.isEnabled())
        # A single-round sequence has nothing to skip -> not offered.
        tab._round_names = ["only"]
        tab._refresh_controls(ExperimentState.LOADED)
        self.assertFalse(tab.start_at_btn.isEnabled())
        # Not offered while a run is active (the start index is read once, at
        # run_protocol entry; a mid-run jump is a separate feature).
        tab._round_names = ["EGFR", "Tom20"]
        tab._refresh_controls(ExperimentState.RUNNING)
        self.assertFalse(tab.start_at_btn.isEnabled())

    def test_experiment_tab_reflects_state(self):
        from PycroFlow.examples.demo_protocols import protocol

        w = self._build()
        w.run_sequence_tab._service.load_protocol(protocol)
        # The bridge updates the label synchronously (same thread).
        self.assertEqual(w.run_sequence_tab.state_label.text(), "loaded")
        # Fluid step list populated from the fluid protocol entries.
        self.assertGreater(w.run_sequence_tab.step_lists["fluid"].count(), 0)

    @staticmethod
    def _table_dict(tab):
        return {
            tab.step_table.item(r, 0).text(): tab.step_table.item(r, 1).text()
            for r in range(tab.step_table.rowCount())
        }

    def test_experiment_tab_shows_step_parameters(self):
        from PycroFlow.examples.demo_protocols import protocol

        w = self._build()
        tab = w.run_sequence_tab
        tab._service.load_protocol(protocol)
        self.assertGreater(tab.step_lists["fluid"].count(), 0)
        # Selecting a step shows that entry's parameters in the table.
        tab.step_lists["fluid"].setCurrentRow(0)
        entry = tab._entries["fluid"][0]
        shown = self._table_dict(tab)
        self.assertEqual(shown.get("$type"), str(entry["$type"]))
        for key in entry:
            self.assertIn(key, shown)
        # The parameter box labels which list the step came from.
        self.assertIn("Fluid", tab.step_param_label.text())

    def test_param_edit_refreshes_duration_estimate(self):
        import copy
        from PycroFlow.examples.demo_protocols import protocol

        w = self._build()
        tab = w.run_sequence_tab
        tab._service.load_protocol(copy.deepcopy(protocol))
        # Find an img acquire step (carries a frame-count duration term).
        entries = tab._service.protocol["img"]["protocol_entries"]
        row = next(
            i for i, e in enumerate(entries) if e.get("$type") == "acquire"
        )
        tab.step_lists["img"].setCurrentRow(row)
        before = tab._total_duration
        self.assertFalse(tab._service.protocol_modified)

        # Bump the frame count in the parameter box and apply.
        shown = {
            tab.step_table.item(r, 0).text(): r
            for r in range(tab.step_table.rowCount())
        }
        frames_row = shown["frames"]
        old_frames = int(entries[row]["frames"])
        tab.step_table.item(frames_row, 1).setText(str(old_frames * 10))
        tab._on_apply()

        # The edit landed in the protocol, the estimate grew, and the run is
        # now flagged modified.
        self.assertEqual(entries[row]["frames"], old_frames * 10)
        self.assertGreater(tab._total_duration, before)
        self.assertTrue(tab._service.protocol_modified)

    def test_sequence_edit_add_delete_move_and_modified_flag(self):
        import copy
        from PycroFlow.examples.demo_protocols import protocol

        w = self._build()
        tab = w.run_sequence_tab
        # Deep-copy: editing mutates the loaded protocol, and the demo object
        # is shared across tests.
        tab._service.load_protocol(copy.deepcopy(protocol))
        entries = tab._service.protocol["fluid"]["protocol_entries"]
        n0 = len(entries)
        self.assertFalse(tab._service.protocol_modified)

        # Add an incubate step after fluid row 0.
        tab.step_lists["fluid"].setCurrentRow(0)
        tab.add_type_combo.setCurrentText("incubate")
        tab._on_add_step()
        self.assertEqual(len(entries), n0 + 1)
        self.assertEqual(entries[1]["$type"], "incubate")
        self.assertTrue(tab._service.protocol_modified)
        # isVisible() is False without a shown window; isHidden() reflects the
        # setVisible intent headlessly.
        self.assertFalse(tab.modified_label.isHidden())

        # Duplicate the current row, then delete it back.
        tab._on_duplicate_step()
        self.assertEqual(len(entries), n0 + 2)
        tab._on_delete_step()
        self.assertEqual(len(entries), n0 + 1)

        # Move a step down then up — order changes but length holds.
        tab.step_lists["fluid"].setCurrentRow(0)
        first_type = entries[0]["$type"]
        tab._on_move_step(1)
        self.assertEqual(entries[1]["$type"], first_type)
        self.assertEqual(len(entries), n0 + 1)

    def test_edit_into_deadlock_is_caught_inline(self):
        import copy
        from PycroFlow.examples.demo_protocols import protocol

        w = self._build()
        tab = w.run_sequence_tab
        tab._service.load_protocol(copy.deepcopy(protocol))
        # Add an img wait for a signal nobody emits -> inline check flags it.
        tab.step_lists["img"].setCurrentRow(0)
        tab.add_type_combo.setCurrentText("wait for signal")
        tab._on_add_step()
        # The freshly added wait defaults to value 'custom signal' (unemitted).
        self.assertIn("⚠", tab.consistency_label.text())

    def test_monitoring_acquires_excluded_from_round_count(self):
        import PycroFlow.protocols as pprot
        from PycroFlow.schemas import validate_experiment_design

        design = {
            "base_name": "x",
            "fluid": {
                "parameters": {"max_velocity": 200.0},
                "settings": {
                    "vol_wash": 200.0,
                    "vol_reagent": 100.0,
                    "reservoir_names": {2: "Buffer", 3: "I1", 4: "I2"},
                    "experiment": {
                        "type": "Exchange",
                        "wash_buffer": "Buffer",
                        "imagers": ["I1", "I2"],
                        "monitor_fluid": True,
                    },
                },
            },
            "img": {"settings": {"t_exp": 100.0, "frames": 10}},
            "illu": {"settings": {"laser": 560, "power_acq": 35.0}},
        }
        design = validate_experiment_design(design).model_dump(by_alias=True)
        proto = pprot.ProtocolBuilder().build_protocol(design)

        w = self._build()
        tab = w.run_sequence_tab
        tab._service.load_protocol(proto)
        # Two imagers -> two scientific rounds, despite the 3 monitor movies.
        self.assertEqual(len(tab._round_names), 2)
        # Go-to combo: "Start of run" + one per round.
        self.assertEqual(tab.goto_combo.count(), 3)
        # Sanity: the protocol really contains monitoring acquires.
        monitors = [
            e for e in proto["img"]["protocol_entries"] if e.get("monitoring")
        ]
        self.assertEqual(len(monitors), 3)

    def test_replay_scrubber_drives_step_highlight(self):
        from PycroFlow.live_analysis.replay_player import ReplayController
        from PycroFlow.gui.tabs.experiment_tab import (
            _ACTIVE_COLOR,
            _FINISHED_COLOR,
        )
        from PycroFlow.examples.demo_protocols import protocol
        import copy

        w = self._build()
        tab = w.run_sequence_tab
        bar = w.replay_bar  # the scrubber lives above the tabs now
        tab._service.load_protocol(copy.deepcopy(protocol))

        # Replay button is disabled until a controller is attached.
        self.assertFalse(bar.replay_btn.isEnabled())

        emitted = []
        events = [
            {
                "t_ms": 0,
                "kind": "state",
                "payload": {"state": "experiment_started"},
            },
            {
                "t_ms": 1000,
                "kind": "progress",
                "payload": {"fluid": [2, 6], "img": [0, 2], "illu": [0, 3]},
            },
        ]
        ctrl = ReplayController(
            events,
            emit_update=emitted.append,
            set_progress=tab.replay_set_progress,
            set_fluid_state=lambda s: None,
        )
        bar.set_controller(ctrl, ctrl.duration_ms)
        self.assertTrue(bar.replay_btn.isEnabled())

        # Entering replay reveals the scrubber; seeking highlights the step
        # the fluid subsystem was on at that time (index 2 -> active).
        bar.replay_btn.setChecked(True)
        self.assertFalse(bar.slider.isHidden())
        bar.slider.setValue(1000)
        fluid_list = tab.step_lists["fluid"]
        self.assertEqual(
            fluid_list.item(2).background().color().name(),
            _ACTIVE_COLOR.name(),
        )
        self.assertEqual(
            fluid_list.item(0).background().color().name(),
            _FINISHED_COLOR.name(),
        )
        # The replay also drives the acquisition progress bars: done 2+0+0=2
        # of total 6+2+3=11 -> ~18%.
        self.assertEqual(tab.overall_count.text(), "2/11")
        self.assertEqual(tab.overall_bar.value(), int(100 * 2 / 11))
        # The live-view 'state' update was re-emitted for the panels.
        self.assertTrue(any(u.kind == "state" for u in emitted))

        # Leaving replay hides the scrubber again.
        bar.replay_btn.setChecked(False)
        self.assertTrue(bar.slider.isHidden())

        # A structural edit desyncs the lists from the recording, so the stale
        # replay is dropped (button disabled, replay mode exited).
        bar.set_controller(ctrl, ctrl.duration_ms)
        bar.replay_btn.setChecked(True)
        tab.step_lists["fluid"].setCurrentRow(0)
        tab.add_type_combo.setCurrentText("incubate")
        tab._on_add_step()
        self.assertFalse(bar.replay_btn.isEnabled())
        self.assertFalse(bar.replay_btn.isChecked())
        self.assertTrue(bar.slider.isHidden())

    def test_replay_click_step_jumps_timeline(self):
        from PycroFlow.live_analysis.replay_player import ReplayController
        from PycroFlow.examples.demo_protocols import protocol
        import copy

        w = self._build()
        tab = w.run_sequence_tab
        bar = w.replay_bar
        tab._service.load_protocol(copy.deepcopy(protocol))
        events = [
            {
                "t_ms": 1000,
                "kind": "progress",
                "payload": {"fluid": [1, 6], "img": [0, 2], "illu": [0, 3]},
            },
            {
                "t_ms": 3000,
                "kind": "progress",
                "payload": {"fluid": [4, 6], "img": [1, 2], "illu": [1, 3]},
            },
        ]
        ctrl = ReplayController(events, set_progress=tab.replay_set_progress)
        bar.set_controller(ctrl, ctrl.duration_ms)
        bar.replay_btn.setChecked(True)

        # Clicking fluid step 4 (in the tab) jumps the global timeline to when
        # fluid reached it.
        tab.step_lists["fluid"].setCurrentRow(4)
        self.assertEqual(bar.slider.value(), 3000)
        # Clicking an earlier step jumps back.
        tab.step_lists["fluid"].setCurrentRow(1)
        self.assertEqual(bar.slider.value(), 1000)

    def test_open_past_run_from_disk(self):
        import os
        import json
        import tempfile
        import datetime as dt
        import numpy as np
        from PycroFlow.monitoring.avi import RawAviWriter

        folder = tempfile.mkdtemp()
        t0 = dt.datetime(2026, 1, 1, 0, 0, 0, tzinfo=dt.timezone.utc)
        jsonl = os.path.join(folder, "base_RUNID_replay.jsonl")
        proto = {
            "fluid": {
                "protocol_entries": [
                    {"$type": "inject", "reservoir_id": 1, "volume": 10},
                    {"$type": "incubate", "duration": 5},
                ]
            },
            "img": {
                "protocol_entries": [
                    {"$type": "acquire", "frames": 5, "t_exp": 100}
                ]
            },
        }
        with open(jsonl, "w") as f:
            f.write(
                json.dumps(
                    {
                        "t_ms": 0,
                        "kind": "meta",
                        "payload": {
                            "t0_utc": t0.timestamp(),
                            "run_id": "RUNID",
                            "protocol": proto,
                        },
                    }
                )
                + "\n"
            )
            f.write(
                json.dumps(
                    {
                        "t_ms": 1000,
                        "kind": "progress",
                        "payload": {"fluid": [1, 2], "img": [0, 1]},
                    }
                )
                + "\n"
            )
        cam = os.path.join(folder, "fluidics_cam")
        os.makedirs(cam)
        clip = os.path.join(
            cam, "run_RUNID_round000_fluid-step0_20260101T000000Z.avi"
        )
        with RawAviWriter(clip, width=4, height=4, fps=5) as cw:
            for v in (7, 8, 9):
                cw.write(np.full((4, 4, 3), v, dtype=np.uint8))

        w = self._build()
        w.open_past_run(jsonl)
        tab = w.run_sequence_tab
        bar = w.replay_bar
        # The embedded protocol repopulated the step lists.
        self.assertEqual(tab.step_lists["fluid"].count(), 2)
        # Replay is wired, enabled and auto-entered (in the global bar).
        self.assertTrue(bar.replay_btn.isEnabled())
        self.assertTrue(bar.active)
        self.assertTrue(tab._replay_active)
        # The run's webcam clip was found by run id (under fluidics_cam/).
        self.assertEqual(w._webcam_replay.clip_count, 1)
        # Scrubbing shows a webcam frame.
        bar.slider.setValue(1000)
        self.assertFalse(w.webcams_tab.preview_label.pixmap().isNull())

    def test_close_event_is_safe(self):
        from PyQt6.QtGui import QCloseEvent

        w = self._build()
        # Should not raise even with no protocol / no hardware.
        w.closeEvent(QCloseEvent())

    def test_progress_bars_and_step_shading(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import (
            ExperimentTab,
            _FINISHED_COLOR,
            _ACTIVE_COLOR,
        )

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        svc.protocol = {
            "fluid": {
                "protocol_entries": [
                    {"$type": "inject", "reservoir_id": 1, "volume": 10},
                    {"$type": "signal", "value": "x"},
                    {"$type": "incubate", "duration": 1},
                ]
            },
            "img": {
                "protocol_entries": [
                    {"$type": "acquire", "frames": 1, "t_exp": 1},
                    {"$type": "acquire", "frames": 1, "t_exp": 1},
                ]
            },
            "illu": {"protocol_entries": []},
        }
        svc.progress.return_value = {
            "fluid": (1, 3),
            "img": (1, 2),
            "illu": (0, 0),
        }
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        tab._poll_progress()
        # overall: done 1+1+0=2 / total 3+2+0=5 = 40%, count shown on the right
        self.assertEqual(tab.overall_bar.value(), 40)
        self.assertEqual(tab.overall_count.text(), "2/5")
        # rounds: 2 acquires, img cur=1 -> imaging the 2nd round of 2, shown as
        # a "Round k/N" prefix on the status line (no separate rounds bar).
        self.assertFalse(hasattr(tab, "round_bar"))
        self.assertIn("Round 2/2", tab.step_status.text())
        # per-subsystem status: centered, current step name in brackets
        from PyQt6.QtCore import Qt

        # fluid cur=1 -> entries[1] is the 'signal' step, shown as 'sync'
        self.assertIn("fluid 1/3 (sync)", tab.step_status.text())
        self.assertTrue(
            bool(tab.step_status.alignment() & Qt.AlignmentFlag.AlignCenter)
        )
        # fluid rows: 0 finished, 1 active (== cur), 2 pending
        fluid = tab.step_lists["fluid"]
        self.assertEqual(fluid.item(0).background().color(), _FINISHED_COLOR)
        self.assertEqual(fluid.item(1).background().color(), _ACTIVE_COLOR)

    def test_round_status_shows_description(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        # Acquires carry the builder's human-readable round 'name'.
        svc.protocol = {
            "fluid": {"protocol_entries": []},
            "img": {
                "protocol_entries": [
                    {
                        "$type": "acquire",
                        "frames": 1,
                        "t_exp": 1,
                        "name": "R1",
                    },
                    {
                        "$type": "acquire",
                        "frames": 1,
                        "t_exp": 1,
                        "name": "A1 RESI round 2",
                    },
                ]
            },
            "illu": {"protocol_entries": []},
        }
        svc.progress.return_value = {
            "fluid": (0, 0),
            "img": (1, 2),
            "illu": (0, 0),
        }
        svc.step_progress.return_value = {}
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        tab._poll_progress()
        # img cur=1 -> on the 2nd acquire (round 2 of 2), labelled by name.
        self.assertIn("Round 2/2: A1 RESI round 2", tab.step_status.text())

    def test_dark_frames_fold_into_imager_round(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        # Exchange with dark frames: EGFR + EGFR-dark + 5T4 -> two imager rounds
        # (the dark acquire is folded into EGFR's round, not counted separately).
        svc.protocol = {
            "fluid": {"protocol_entries": []},
            "img": {
                "protocol_entries": [
                    {
                        "$type": "acquire",
                        "name": "EGFR",
                        "message": "round_img-0-EGFR",
                    },
                    {
                        "$type": "acquire",
                        "name": "EGFR (dark frames)",
                        "message": "round_img-dark-0-EGFR",
                    },
                    {
                        "$type": "acquire",
                        "name": "5T4",
                        "message": "round_img-1-5T4",
                    },
                ]
            },
            "illu": {"protocol_entries": []},
        }
        svc.step_progress.return_value = {}
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        # While imaging EGFR's dark frames (img cur=1) it's still Round 1/2:EGFR.
        svc.progress.return_value = {
            "fluid": (0, 0),
            "img": (1, 3),
            "illu": (0, 0),
        }
        tab._populate_steps()
        tab._poll_progress()
        self.assertIn("Round 1/2: EGFR", tab.step_status.text())
        # On the 5T4 acquire (img cur=2) -> Round 2/2: 5T4.
        svc.progress.return_value = {
            "fluid": (0, 0),
            "img": (2, 3),
            "illu": (0, 0),
        }
        tab._poll_progress()
        self.assertIn("Round 2/2: 5T4", tab.step_status.text())

    def test_current_round_progress_bar(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        # Two rounds: each fluid round ends at a wait-for-img; each img round
        # ends at an acquire.
        svc.protocol = {
            "fluid": {
                "protocol_entries": [
                    {"$type": "inject", "reservoir_id": 1, "volume": 10},
                    {"$type": "signal", "value": "done flushing r0"},
                    {
                        "$type": "wait for signal",
                        "target": "img",
                        "value": "a",
                    },
                    {"$type": "inject", "reservoir_id": 2, "volume": 10},
                    {"$type": "signal", "value": "done flushing r1"},
                    {
                        "$type": "wait for signal",
                        "target": "img",
                        "value": "b",
                    },
                ]
            },
            "img": {
                "protocol_entries": [
                    {"$type": "acquire", "frames": 1, "t_exp": 1},
                    {"$type": "signal", "value": "done imaging r0"},
                    {"$type": "acquire", "frames": 1, "t_exp": 1},
                    {"$type": "signal", "value": "done imaging r1"},
                ]
            },
            "illu": {"protocol_entries": []},
        }
        # Mid round 0: fluid on step 1 of {0,1,2}, img acquire not yet done.
        svc.progress.return_value = {
            "fluid": (1, 6),
            "img": (0, 4),
            "illu": (0, 0),
        }
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        tab._poll_progress()
        # Round-0 steps: fluid 0,1,2 + img 0 = 4 total; done = fluid step 0.
        self.assertEqual(tab.current_round_bar.value(), 25)
        self.assertEqual(tab.current_round_count.text(), "1/4")

    def test_duration_estimate_display(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        # fluid: 60 + 60 = 120 s; img: 1000 * 120 ms = 120 s; total 240 s = 4m.
        svc.protocol = {
            "fluid": {
                "protocol_entries": [
                    {"$type": "incubate", "duration": 60},
                    {"$type": "incubate", "duration": 60},
                ]
            },
            "img": {
                # Zero the calibrated acquire overheads so this stays a test
                # of the incubate+acquire arithmetic, not the tuned constants.
                "parameters": {
                    "est_frame_overhead": 0,
                    "est_acquire_setup": 0,
                },
                "protocol_entries": [
                    {"$type": "acquire", "frames": 1000, "t_exp": 120}
                ],
            },
            "illu": {"protocol_entries": []},
        }
        svc.progress.return_value = {
            "fluid": (0, 2),
            "img": (0, 1),
            "illu": (0, 0),
        }
        svc.step_progress.return_value = {}
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        # Total shown up front (before/at the start of the run).
        self.assertIn(
            "Estimated sequence duration: ~4m", tab.total_estimate_label.text()
        )
        # Once running, the single time line shows elapsed / remaining / total.
        tab._on_state_changed(ExperimentState.LOADED, ExperimentState.RUNNING)
        tab._poll_progress()
        self.assertIn("elapsed", tab.total_estimate_label.text())
        self.assertIn("~4m left", tab.total_estimate_label.text())
        # After the first fluid incubate, remaining drops to 60 + 120 = 3m.
        svc.progress.return_value = {
            "fluid": (1, 2),
            "img": (0, 1),
            "illu": (0, 0),
        }
        tab._poll_progress()
        self.assertIn("~3m left", tab.total_estimate_label.text())
        # The two progress bars stay horizontally aligned (same grid column).
        tab.resize(900, 700)
        tab.show()
        self.app.processEvents()
        geoms = [tab.overall_bar.geometry(), tab.current_round_bar.geometry()]
        self.assertEqual(len({g.x() for g in geoms}), 1)
        self.assertEqual(len({g.width() for g in geoms}), 1)

    def test_elapsed_time_shown_and_frozen_on_pause(self):
        import time
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        svc.protocol = {
            "fluid": {
                "protocol_entries": [{"$type": "incubate", "duration": 60}]
            },
            "img": {
                "protocol_entries": [
                    {"$type": "acquire", "frames": 1000, "t_exp": 120}
                ]
            },
            "illu": {"protocol_entries": []},
        }
        svc.progress.return_value = {
            "fluid": (0, 1),
            "img": (0, 1),
            "illu": (0, 0),
        }
        svc.step_progress.return_value = {}
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        # Entering RUNNING starts the stopwatches; the time line then shows
        # both the overall and the current-round elapsed readings.
        tab._on_state_changed(ExperimentState.LOADED, ExperimentState.RUNNING)
        time.sleep(0.02)
        tab._poll_progress()
        self.assertIn("Overall:", tab.total_estimate_label.text())
        self.assertIn("Round:", tab.total_estimate_label.text())
        self.assertEqual(tab.total_estimate_label.text().count("elapsed"), 2)
        # Pausing freezes the elapsed reading.
        tab._on_state_changed(ExperimentState.RUNNING, ExperimentState.PAUSED)
        frozen = tab._overall_sw.elapsed()
        time.sleep(0.02)
        self.assertAlmostEqual(frozen, tab._overall_sw.elapsed(), places=2)

    def test_poll_ends_run_when_finished(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        svc.protocol = {
            "fluid": {"protocol_entries": [{"$type": "incubate"}]},
            "img": {"protocol_entries": []},
            "illu": {"protocol_entries": []},
        }
        svc.progress.return_value = {
            "fluid": (1, 1),
            "img": (0, 0),
            "illu": (0, 0),
        }
        svc.step_progress.return_value = {}
        svc.finalize_if_done.return_value = ExperimentState.FINISHED
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        # Polling delegates the terminal decision to the service.
        tab._poll_progress()
        svc.finalize_if_done.assert_called()
        # A clean finish does not paint the error label.
        self.assertNotIn("aborted", tab.state_label.text().lower())
        # While still running the service returns None and nothing terminal
        # happens.
        svc.finalize_if_done.reset_mock()
        svc.finalize_if_done.return_value = None
        tab._poll_progress()
        svc.finalize_if_done.assert_called()

    def test_controls_reset_after_run_finishes(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.FINISHED
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._refresh_controls(ExperimentState.FINISHED)
        # Back to a "not running" state: Start available, Pause/Abort off.
        self.assertTrue(tab.start_btn.isEnabled())
        self.assertFalse(tab.pause_resume_btn.isEnabled())
        self.assertFalse(tab.abort_btn.isEnabled())

    def test_clear_button_enabled_only_when_loaded_not_running(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.IDLE
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        for state, enabled in (
            (ExperimentState.IDLE, False),
            (ExperimentState.LOADED, True),
            (ExperimentState.RUNNING, False),
            (ExperimentState.FINISHED, True),
            (ExperimentState.ABORTED, True),
        ):
            tab._refresh_controls(state)
            self.assertEqual(tab.clear_btn.isEnabled(), enabled, state)

    def test_clear_run_sequence_empties_view(self):
        from unittest.mock import MagicMock, patch
        from PyQt6.QtWidgets import QMessageBox
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.LOADED
        svc.protocol = {
            "fluid": {
                "protocol_entries": [{"$type": "incubate", "duration": 1}]
            },
            "img": {"protocol_entries": []},
            "illu": {"protocol_entries": []},
        }
        svc.progress.return_value = {
            "fluid": (1, 1),
            "img": (0, 0),
            "illu": (0, 0),
        }
        svc.step_progress.return_value = {}
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        tab._poll_progress()
        self.assertGreater(tab.step_lists["fluid"].count(), 0)
        # Confirming the dialog clears the run sequence via the service.
        with patch(
            "PycroFlow.gui.tabs.experiment_tab.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            tab._on_clear()
        svc.clear_protocol.assert_called_once()
        # The bridge is mocked here, so drive the resulting IDLE transition
        # ourselves: with no orchestrator, progress() reports nothing and the
        # view empties / the bars reset.
        svc.protocol = None
        svc.progress.return_value = {}
        svc.state = ExperimentState.IDLE
        tab._on_state_changed(ExperimentState.LOADED, ExperimentState.IDLE)
        self.assertEqual(tab.step_lists["fluid"].count(), 0)
        self.assertEqual(tab.overall_count.text(), "0/0")
        self.assertEqual(tab.step_status.text(), "—")

    def test_clear_run_sequence_cancelled_keeps_it(self):
        from unittest.mock import MagicMock, patch
        from PyQt6.QtWidgets import QMessageBox
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.LOADED
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        with patch(
            "PycroFlow.gui.tabs.experiment_tab.QMessageBox.question",
            return_value=QMessageBox.StandardButton.No,
        ):
            tab._on_clear()
        svc.clear_protocol.assert_not_called()

    def test_within_step_bars(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        svc.protocol = {
            "fluid": {"protocol_entries": [{"$type": "incubate"}]},
            "img": {"protocol_entries": [{"$type": "acquire"}]},
            "illu": {"protocol_entries": []},
        }
        svc.progress.return_value = {
            "fluid": (0, 1),
            "img": (0, 1),
            "illu": (0, 0),
        }
        # Imaging mid-acquisition; fluid incubating; illu nothing.
        svc.step_progress.return_value = {
            "img": (200, 500, "frames"),
            "fluid": (12.0, 30.0, "incubate"),
            "illu": None,
        }
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        tab._poll_progress()
        img_bar, img_count = tab.substep_bars["img"][1:]
        # isHidden() reflects the explicit show/hide flag (isVisible() needs a
        # shown top-level window, which offscreen tests don't have).
        self.assertFalse(img_bar.isHidden())
        self.assertEqual(img_bar.value(), 40)
        self.assertEqual(img_count.text(), "frames 200/500")
        fluid_count = tab.substep_bars["fluid"][2]
        self.assertEqual(fluid_count.text(), "incubate 12/30 s")
        # Illumination has no sub-progress -> its row stays hidden.
        self.assertTrue(tab.substep_bars["illu"][1].isHidden())

    @staticmethod
    def _sync_protocol():
        # One round: fluid flushes then signals; img waits, acquires, signals;
        # fluid then waits for imaging.
        return {
            "fluid": {
                "protocol_entries": [
                    {"$type": "inject", "reservoir_id": 1, "volume": 10},
                    {"$type": "signal", "value": "flush0"},
                    {
                        "$type": "wait for signal",
                        "target": "img",
                        "value": "img0",
                    },
                    {"$type": "inject", "reservoir_id": 2, "volume": 10},
                ]
            },
            "img": {
                "protocol_entries": [
                    {
                        "$type": "wait for signal",
                        "target": "fluid",
                        "value": "flush0",
                    },
                    {"$type": "acquire", "frames": 1, "t_exp": 1},
                    {"$type": "signal", "value": "img0"},
                ]
            },
            "illu": {"protocol_entries": []},
        }

    def test_step_correlation_across_systems(self):
        w = self._build()
        tab = w.run_sequence_tab
        tab._service.load_protocol(self._sync_protocol())
        # Click the fluid round-0 inject -> img is parked at its wait.
        tab.step_lists["fluid"].setCurrentRow(0)
        self.assertEqual(tab.step_lists["img"].currentRow(), 0)
        # Click the img acquire -> fluid is blocked at its wait-for-imaging.
        tab.step_lists["img"].setCurrentRow(1)
        self.assertEqual(tab.step_lists["fluid"].currentRow(), 2)
        # The parameter box still reflects the clicked (img) step.
        self.assertIn("Imaging", tab.step_param_label.text())

    def test_center_button_enabled_only_while_running(self):
        from PycroFlow.services import ExperimentState

        w = self._build()
        tab = w.run_sequence_tab
        tab._service.load_protocol(self._sync_protocol())
        self.assertFalse(tab.center_btn.isEnabled())  # loaded, not running
        tab._service._set_state(ExperimentState.RUNNING)
        self.assertTrue(tab.center_btn.isEnabled())
        # Centring must not raise (scrolls each list to its current step).
        tab._center_on_current()

    def test_experiment_tab_lists_all_subsystem_steps(self):
        w = self._build()
        proto = {
            "fluid": {
                "protocol_entries": [
                    {"$type": "inject", "reservoir_id": 1, "volume": 100}
                ]
            },
            "img": {
                "protocol_entries": [
                    {"$type": "acquire", "frames": 10, "t_exp": 100}
                ]
            },
            "illu": {
                "protocol_entries": [
                    {"$type": "set power", "laser": 560, "power": 30}
                ]
            },
        }
        tab = w.run_sequence_tab
        tab._service.load_protocol(proto)
        # Each subsystem has its own list.
        self.assertEqual(
            [tab.step_lists["fluid"].item(0).text()], ["0: inject"]
        )
        self.assertEqual(
            [tab.step_lists["img"].item(0).text()], ["0: acquire"]
        )
        self.assertEqual(
            [tab.step_lists["illu"].item(0).text()], ["0: set power"]
        )
        # Selecting the img step shows its parameters, labelled "Imaging".
        tab.step_lists["img"].setCurrentRow(0)
        shown = self._table_dict(tab)
        self.assertEqual(shown["$type"], "acquire")
        self.assertEqual(shown["frames"], "10")
        self.assertEqual(shown["t_exp"], "100")
        self.assertIn("Imaging", tab.step_param_label.text())
        # With no signals the lone steps are concurrent, so clicking img
        # correlates the other lists to their step 0.
        self.assertEqual(tab.step_lists["fluid"].currentRow(), 0)
        self.assertEqual(tab.step_lists["illu"].currentRow(), 0)

    def _load_inject(self, tab):
        proto = {
            "fluid": {
                "protocol_entries": [
                    {"$type": "inject", "reservoir_id": 1, "volume": 100}
                ]
            }
        }
        tab._service.load_protocol(proto)
        tab.step_lists["fluid"].setCurrentRow(0)

    def _set_cell(self, tab, key, text):
        for r in range(tab.step_table.rowCount()):
            if tab.step_table.item(r, 0).text() == key:
                tab.step_table.item(r, 1).setText(text)
                return
        self.fail("no row for key {!r}".format(key))

    def test_experiment_tab_edit_writes_back_to_protocol(self):
        w = self._build()
        tab = w.run_sequence_tab
        self._load_inject(tab)
        self._set_cell(tab, "volume", "250")
        tab._on_apply()
        # _entries['fluid'][0] is a reference into the loaded protocol, so both
        # the cached entry and the service's protocol are updated, as int.
        self.assertEqual(tab._entries["fluid"][0]["volume"], 250)
        stored = tab._service.protocol["fluid"]["protocol_entries"][0]
        self.assertEqual(stored["volume"], 250)
        self.assertIsInstance(stored["volume"], int)

    def test_experiment_tab_invalid_edit_reported_and_skipped(self):
        from unittest.mock import patch
        from PycroFlow.gui.tabs import experiment_tab as et

        w = self._build()
        tab = w.run_sequence_tab
        self._load_inject(tab)
        self._set_cell(tab, "volume", "not-a-number")
        with patch.object(et.QMessageBox, "warning") as warn:
            tab._on_apply()
        warn.assert_called_once()
        self.assertEqual(tab._entries["fluid"][0]["volume"], 100)

    def test_experiment_tab_type_field_not_editable(self):
        from PyQt6.QtCore import Qt

        w = self._build()
        tab = w.run_sequence_tab
        self._load_inject(tab)
        for r in range(tab.step_table.rowCount()):
            if tab.step_table.item(r, 0).text() == "$type":
                flags = tab.step_table.item(r, 1).flags()
                self.assertFalse(bool(flags & Qt.ItemFlag.ItemIsEditable))
                return
        self.fail("no $type row")


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestMonetTab(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        sys.modules.pop("monet", None)
        sys.modules.pop("monet.gui", None)
        # Restore the shared hardware mocks so later tests that import
        # PycroFlow.illumination / monet still find a mocked monet (these
        # tests pop it to exercise the absent / present paths).
        from PycroFlow.tests._mock_hardware import install_hardware_mocks

        install_hardware_mocks()

    def test_placeholder_when_monet_absent(self):
        sys.modules.pop("monet", None)
        sys.modules.pop("monet.gui", None)
        from PycroFlow.gui.tabs.monet_tab import MonetTab

        # Force the import inside MonetTab to fail by inserting a stub that
        # raises on attribute access of gui.
        tab = MonetTab()
        # No monet -> no embedded window.
        self.assertIsNone(tab._monet_window)
        # shutdown must be safe with no embedded window.
        tab.shutdown()

    def test_embeds_when_monet_present(self):
        from PyQt6.QtWidgets import QWidget

        # Inject a fake monet.gui.MonetMainWindow that is a real QWidget.
        fake_monet = types.ModuleType("monet")
        fake_gui = types.ModuleType("monet.gui")

        class FakeMonetWindow(QWidget):
            def __init__(self):
                super().__init__()
                self.closed = False

            def close(self):
                self.closed = True
                return super().close()

        fake_gui.MonetMainWindow = FakeMonetWindow
        fake_monet.gui = fake_gui
        sys.modules["monet"] = fake_monet
        sys.modules["monet.gui"] = fake_gui

        from PycroFlow.gui.tabs.monet_tab import MonetTab

        tab = MonetTab()
        self.assertIsInstance(tab._monet_window, FakeMonetWindow)
        # shutdown triggers monet's cleanup (close()).
        tab.shutdown()
        self.assertTrue(tab._monet_window.closed)

    def _embed_fake_monet_widget(self):
        """Embed a fake MonetWidget with a `connected` signal + `shutdown`."""
        from PyQt6.QtWidgets import QWidget
        from PyQt6.QtCore import pyqtSignal

        fake_monet = types.ModuleType("monet")
        fake_gui = types.ModuleType("monet.gui")

        class FakeMonetWidget(QWidget):
            connected = pyqtSignal(object)

            def __init__(self):
                super().__init__()
                self.shutdown_calls = 0

            def shutdown(self):
                self.shutdown_calls += 1

        fake_gui.MonetWidget = FakeMonetWidget
        fake_monet.gui = fake_gui
        sys.modules["monet"] = fake_monet
        sys.modules["monet.gui"] = fake_gui
        from PycroFlow.gui.tabs.monet_tab import MonetTab

        return MonetTab()

    def test_disconnect_button_releases_monet(self):
        tab = self._embed_fake_monet_widget()
        win = tab._monet_window
        # Disabled until monet reports it has connected.
        self.assertFalse(tab._disconnect_btn.isEnabled())
        win.connected.emit(object())  # monet's own Connect finished
        self.assertTrue(tab._disconnect_btn.isEnabled())
        # Clicking Disconnect releases monet (shutdown) and disables the button.
        tab.disconnect_monet()
        self.assertEqual(win.shutdown_calls, 1)
        self.assertFalse(tab._monet_connected)
        self.assertFalse(tab._disconnect_btn.isEnabled())

    def test_run_lock_releases_monet(self):
        # Starting a run frees the lasers monet holds (and greys its controls).
        tab = self._embed_fake_monet_widget()
        win = tab._monet_window
        win.connected.emit(object())
        tab.set_run_lock(True)
        self.assertGreaterEqual(win.shutdown_calls, 1)  # monet released
        self.assertFalse(tab._embed_container.isEnabled())
        self.assertFalse(tab._disconnect_btn.isEnabled())

    def test_run_lock_skips_release_when_monet_not_connected(self):
        # When monet was never connected, a run start must NOT call shutdown()
        # (its calibration-worker join could block the GUI for nothing).
        tab = self._embed_fake_monet_widget()
        win = tab._monet_window
        tab.set_run_lock(True)  # monet never connected
        self.assertEqual(win.shutdown_calls, 0)
        self.assertFalse(tab._embed_container.isEnabled())


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestConnectionFlow(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PycroFlow.gui.widgets import worker

        worker.set_synchronous(True)

    def tearDown(self):
        from PycroFlow.gui.widgets import worker

        worker.set_synchronous(False)

    def _win(self):
        from PycroFlow.services import ExperimentService, SystemService
        from PycroFlow.gui.main_window import PycroFlowMainWindow

        return PycroFlowMainWindow(ExperimentService(), SystemService())

    def test_startup_loads_setup_and_drives_monet(self):
        w = self._win()
        self.assertIsNotNone(w._system_service.setup)
        self.assertEqual(
            w._system_service.get_monet_setup(), w.setup_combo.currentText()
        )

    def test_monitoring_attaches_only_for_camera_setup(self):
        w = self._win()
        # The default Emulator setup declares no cameras -> inert.
        w._on_setup_changed("Emulator")
        self.assertIsNone(w._monitoring)
        # EmulatorCam declares a monitoring block -> a controller attaches.
        w._on_setup_changed("EmulatorCam")
        self.assertIsNotNone(w._monitoring)
        # Switching back detaches it (no lingering controller/observer).
        w._on_setup_changed("Emulator")
        self.assertIsNone(w._monitoring)

    def test_autoconnect_on_design_load(self):
        import PycroFlow

        w = self._win()
        w._on_setup_changed("Emulator")
        path = os.path.join(
            os.path.dirname(PycroFlow.__file__),
            "examples",
            "sph_resi_6plex.yaml",
        )
        w.design_tab.load_design_path(path)
        self.assertEqual(
            w._system_service.connection_states(),
            {"fluid": True, "imaging": True, "illumination": True},
        )
        self.assertEqual(w.fluid_tab.status_label.text(), "connected")
        self.assertEqual(w.imaging_tab.status_label.text(), "connected")
        self.assertIsNotNone(w._experiment_service._fluid_system)

    def _design_change_requests(self, w):
        """Return the set of subsystems `_on_design_changed` asks to connect."""
        from unittest.mock import patch

        with patch.object(w, "_connect_system") as connect:
            w._on_design_changed()
        return {c.args[0] for c in connect.call_args_list}

    def _make_real_rig(self, w):
        """Flip the loaded Emulator setup's `emulated` flag off (real rig)."""
        w._system_service._setup = dict(w._system_service._setup)
        w._system_service._setup["emulated"] = False
        # Guard: the handler keys off is_emulated(), so prove the flip took.
        self.assertFalse(w._system_service.is_emulated())

    def test_design_load_connects_imaging_on_real_rig(self):
        # A design load autoconnects imaging on a real rig too (restored after
        # the 0.3.9 over-correction): connecting runs off the GUI thread, so it
        # no longer freezes when MM isn't up.
        w = self._win()
        self._make_real_rig(w)
        requested = self._design_change_requests(w)
        self.assertEqual(requested, {"fluid", "imaging", "illumination"})

    def test_design_load_leaves_connected_imaging_untouched(self):
        # An already-connected imaging system is NOT reconnected on a design
        # load — avoids churning the MM/ZMQ connection on every design edit.
        w = self._win()
        self._make_real_rig(w)
        w._system_service.imaging_system = object()  # already connected
        self.assertNotIn("imaging", self._design_change_requests(w))

    def test_imaging_connect_runs_off_the_gui_thread(self):
        # Guard against the freeze class: imaging connect must be dispatched via
        # run_in_background (never a blocking inline call on the GUI thread), so
        # autoconnect / Translate / toolbar Connect can't hang the UI when MM is
        # down.
        from unittest.mock import patch
        from PycroFlow.gui import main_window as mw

        w = self._win()
        with patch.object(mw, "run_in_background") as bg:
            w._connect_system("imaging", warn_missing=False)
        bg.assert_called_once()

    def test_status_bar_confirms_connections(self):
        import PycroFlow

        w = self._win()
        w._on_setup_changed("Emulator")
        # Before connecting: setup shown, systems not connected.
        text = w.status_label.text()
        self.assertIn("Setup: Emulator", text)
        self.assertIn("not connected", text)
        # After autoconnect (via design load): each system confirmed.
        path = os.path.join(
            os.path.dirname(PycroFlow.__file__),
            "examples",
            "sph_resi_6plex.yaml",
        )
        w.design_tab.load_design_path(path)
        text = w.status_label.text()
        self.assertIn("Fluid: ✓ connected", text)
        self.assertIn("Imaging: ✓ connected", text)
        self.assertIn("Illumination: ✓ connected", text)
        self.assertNotIn("not connected", text)

    def test_auto_export_analysis_on_run_end(self):
        from unittest.mock import patch
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.main_window import _RUN_LOCK_STATES

        w = self._win()
        running = next(iter(_RUN_LOCK_STATES))
        with patch.object(
            w._system_service,
            "export_analysis_folder",
            return_value="/x/analysis",
        ) as exp:
            w._on_experiment_state(running, ExperimentState.IDLE)
        exp.assert_called_once()
        # Not on run START (idle -> running) — only on end.
        with patch.object(w._system_service, "export_analysis_folder") as exp2:
            w._on_experiment_state(ExperimentState.IDLE, running)
        exp2.assert_not_called()

    def test_tools_menu_has_analysis_export(self):
        w = self._win()
        labels = []
        for a in w.menuBar().actions():
            menu = a.menu()
            if menu is not None:
                labels += [x.text() for x in menu.actions()]
        self.assertTrue(
            any("analysis" in t.lower() for t in labels),
            "Tools menu should expose the analysis-export action",
        )

    def test_fluid_connects_without_a_design(self):
        # Fluid connects from the setup's full reservoir manifold alone — no
        # experiment design required, and no warning.
        from unittest.mock import patch
        from PycroFlow.gui import main_window as mw

        w = self._win()
        with patch.object(mw.QMessageBox, "warning") as warn:
            w.fluid_tab._on_connect_clicked()
        warn.assert_not_called()
        self.assertIsNotNone(w._system_service.fluid_system)
        # The whole manifold is wired, not just a design's subset.
        self.assertEqual(
            w._system_service.routable_reservoirs(),
            sorted(w._system_service.reservoir_ids()),
        )

    def test_manual_imaging_connect(self):
        w = self._win()
        w._on_setup_changed("Emulator")
        w.imaging_tab._on_connect_clicked()
        self.assertIsNotNone(w._system_service.imaging_system)
        self.assertEqual(w.imaging_tab.status_label.text(), "connected")

    def test_toolbar_connect_reconnects_when_already_connected(self):
        from unittest.mock import patch
        import PycroFlow

        w = self._win()
        w._on_setup_changed("Emulator")
        path = os.path.join(
            os.path.dirname(PycroFlow.__file__),
            "examples",
            "sph_resi_6plex.yaml",
        )
        w.design_tab.load_design_path(path)  # autoconnects all subsystems
        self.assertEqual(
            w._system_service.connection_states(),
            {"fluid": True, "imaging": True, "illumination": True},
        )
        # _autoconnect skips already-connected subsystems (no-op here)...
        with patch.object(
            w, "_connect_system", wraps=w._connect_system
        ) as auto:
            w._autoconnect()
        auto.assert_not_called()
        # ...but the toolbar Connect re-targets every subsystem regardless, so
        # picking a different setup and hitting Connect actually reconnects.
        with patch.object(
            w, "_connect_system", wraps=w._connect_system
        ) as manual:
            w.act_connect.trigger()
        self.assertEqual(
            {c.args[0] for c in manual.call_args_list},
            {"fluid", "imaging", "illumination"},
        )

    def test_toolbar_connect_warns_without_setup(self):
        from unittest.mock import patch
        from PycroFlow.gui import main_window as mw

        w = self._win()
        w._system_service._setup = None  # simulate no setup loaded
        with patch.object(mw.QMessageBox, "warning") as warn:
            w.act_connect.trigger()
        warn.assert_called_once()

    def test_hardware_locked_during_run(self):
        from PycroFlow.services import ExperimentState

        w = self._win()
        self.assertTrue(w.fluid_tab.connect_btn.isEnabled())
        self.assertTrue(w.setup_combo.isEnabled())

        # Entering a running state locks manual hardware access.
        w._experiment_service._set_state(ExperimentState.RUNNING)
        self.assertFalse(w.fluid_tab.connect_btn.isEnabled())
        self.assertFalse(w.imaging_tab.connect_btn.isEnabled())
        self.assertFalse(w.monet_tab._embed_container.isEnabled())
        self.assertFalse(w.setup_combo.isEnabled())
        self.assertFalse(w.act_connect.isEnabled())
        self.assertFalse(w.act_disconnect.isEnabled())
        # STOP stays available during a run.
        self.assertTrue(w.fluid_tab.stop_btn.isEnabled())

        # Leaving the run unlocks everything again.
        w._experiment_service._set_state(ExperimentState.ABORTED)
        self.assertTrue(w.fluid_tab.connect_btn.isEnabled())
        self.assertTrue(w.monet_tab._embed_container.isEnabled())
        self.assertTrue(w.setup_combo.isEnabled())
        self.assertTrue(w.act_disconnect.isEnabled())

    def test_toolbar_disconnect_releases_all_systems(self):
        import PycroFlow

        w = self._win()
        w._on_setup_changed("Emulator")
        path = os.path.join(
            os.path.dirname(PycroFlow.__file__),
            "examples",
            "sph_resi_6plex.yaml",
        )
        w.design_tab.load_design_path(path)
        self.assertTrue(all(w._system_service.connection_states().values()))
        w.act_disconnect.trigger()
        self.assertEqual(
            w._system_service.connection_states(),
            {"fluid": False, "imaging": False, "illumination": False},
        )
        self.assertIn("not connected", w.status_label.text())

    def test_setup_change_disconnects_systems(self):
        from unittest.mock import patch

        w = self._win()
        w._on_setup_changed("Emulator")
        w.imaging_tab._on_connect_clicked()  # connect (no design needed)
        self.assertIsNotNone(w._system_service.imaging_system)
        # Changing the setup disconnects existing systems first, so the live
        # hardware never disagrees with the selected setup. With no design
        # loaded there is nothing to reconnect, so it stays disconnected.
        with patch.object(
            w._system_service,
            "disconnect_all",
            wraps=w._system_service.disconnect_all,
        ) as da:
            w._on_setup_changed("Emulator")
        da.assert_called_once()
        self.assertEqual(
            w._system_service.connection_states(),
            {"fluid": False, "imaging": False, "illumination": False},
        )

    def test_connect_disconnects_first(self):
        from unittest.mock import patch

        w = self._win()
        w._on_setup_changed("Emulator")
        w.imaging_tab._on_connect_clicked()  # initial connect
        self.assertIsNotNone(w._system_service.imaging_system)
        # Reconnecting frees the existing handle first.
        with patch.object(
            w._system_service, "disconnect", wraps=w._system_service.disconnect
        ) as dc:
            w.imaging_tab._on_connect_clicked()
        dc.assert_any_call("imaging")
        self.assertIsNotNone(w._system_service.imaging_system)

    def test_finished_run_unlocks_hardware(self):
        from PycroFlow.services import ExperimentState

        w = self._win()
        w._experiment_service._set_state(ExperimentState.RUNNING)
        self.assertFalse(w.setup_combo.isEnabled())
        # Completing the run re-enables the fluid / imaging / monet tabs and
        # the toolbar, like an abort does.
        w._experiment_service._set_state(ExperimentState.FINISHED)
        self.assertTrue(w.fluid_tab.connect_btn.isEnabled())
        self.assertTrue(w.imaging_tab.connect_btn.isEnabled())
        self.assertTrue(w.monet_tab._embed_container.isEnabled())
        self.assertTrue(w.setup_combo.isEnabled())
        self.assertTrue(w.act_connect.isEnabled())


def _example_design():
    import PycroFlow
    from PycroFlow.services import ExperimentService
    from PycroFlow.tests import chdir_to_test_output

    path = os.path.join(
        os.path.dirname(PycroFlow.__file__), "examples", "sph_resi_6plex.yaml"
    )
    try:
        return ExperimentService().load_experiment_design(path), path
    finally:
        # The load chdirs to the design's folder; keep test output out of
        # the checkout.
        chdir_to_test_output()


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestSchemaForm(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_roundtrip_and_validate(self):
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import ExperimentDesign

        design, _ = _example_design()
        form = SchemaForm(ExperimentDesign, design)
        model = form.to_model()
        self.assertEqual(model.fluid.settings.experiment.type, "SPH-RESI")
        d = form.to_dict()
        tr = d["fluid"]["settings"]["experiment"]["target-rounds"]["A1"]
        self.assertEqual(len(tr["RESI-rounds"]), 6)

    def test_list_model_editor_add_remove(self):
        from PycroFlow.gui.widgets.schema_form import _ListModelEditor
        from PycroFlow.schemas.experiment_design import ResiRound

        ed = _ListModelEditor(
            ResiRound, [{"adapter": "a", "adapter_incubation": 1}], "RESI"
        )
        self.assertEqual(len(ed.get_value()), 1)
        ed._add_item({"adapter": "b", "adapter_incubation": 2})
        self.assertEqual(len(ed.get_value()), 2)
        ed._remove(ed._items[0])
        self.assertEqual(len(ed.get_value()), 1)
        self.assertEqual(ed.get_value()[0]["adapter"], "b")

    def test_scalar_defaults_seeded(self):
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import FluidParameters

        form = SchemaForm(FluidParameters, {})
        self.assertEqual(form.to_dict()["mode"], "tubing_ignore")

    def test_dropdowns_ignore_wheel_scroll(self):
        # Scrolling the form must not change a dropdown's value: the combo
        # ignores wheel events (so the value only changes by click-and-pick)
        # and the choice editors use that no-scroll combo.
        from PyQt6.QtCore import QPoint, QPointF, Qt
        from PyQt6.QtGui import QWheelEvent
        from PycroFlow.gui.widgets.schema_form import (
            SchemaForm,
            _ChoiceEditor,
            _NoScrollComboBox,
        )
        from PycroFlow.schemas.experiment_design import FluidParameters

        combo = _NoScrollComboBox()
        combo.addItems(["a", "b", "c"])
        combo.setCurrentIndex(1)
        event = QWheelEvent(
            QPointF(0, 0),
            QPointF(0, 0),
            QPoint(0, 0),
            QPoint(0, -120),  # one notch "down" — would advance a stock combo
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        combo.wheelEvent(event)
        self.assertEqual(combo.currentIndex(), 1)  # value unchanged
        self.assertFalse(event.isAccepted())  # propagates to the scroll area

        # The schema form's choice dropdowns ARE this no-scroll combo (mode has
        # a fixed choice list).
        form = SchemaForm(FluidParameters, {})
        editors = form.findChildren(_ChoiceEditor)
        self.assertTrue(editors)
        self.assertTrue(
            any(isinstance(e._combo, _NoScrollComboBox) for e in editors)
        )

    def test_form_labels_are_left_aligned(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QFormLayout
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import FluidParameters

        form = SchemaForm(FluidParameters, {})
        lay = form.layout()
        self.assertIsInstance(lay, QFormLayout)
        self.assertTrue(
            bool(lay.labelAlignment() & Qt.AlignmentFlag.AlignLeft)
        )

    def test_mode_is_dropdown(self):
        from PycroFlow.gui.widgets.schema_form import SchemaForm, _ChoiceEditor
        from PycroFlow.schemas.experiment_design import FluidParameters

        form = SchemaForm(FluidParameters, {})
        ed = form.field_editor("mode")
        self.assertIsInstance(ed, _ChoiceEditor)
        items = [ed._combo.itemText(i) for i in range(ed._combo.count())]
        self.assertEqual(set(items), {"tubing_ignore", "tubing_stack"})
        self.assertEqual(ed.get_value(), "tubing_ignore")

    def test_imager_fields_are_name_dropdowns(self):
        from PycroFlow.gui.widgets.schema_form import SchemaForm, _ChoiceEditor
        from PycroFlow.schemas.experiment_design import SphResiExperiment

        form = SchemaForm(
            SphResiExperiment,
            {
                "type": "SPH-RESI",
                "wash_buffer_1": "R1",
                "blocker": "R2",
                "blocker_incubation": 5,
                "round0": None,
                "target-rounds": {},
            },
            context={"reservoir_names": ["R1", "R2", "C+"]},
            skip_fields={"type"},
        )
        ed = form.field_editor("wash_buffer_1")
        self.assertIsInstance(ed, _ChoiceEditor)
        items = [ed._combo.itemText(i) for i in range(ed._combo.count())]
        self.assertIn("R1", items)
        self.assertIn("C+", items)
        self.assertIn("", items)  # the None option

    def test_laser_is_dropdown_from_monet_lasers(self):
        from PycroFlow.gui.widgets.schema_form import SchemaForm, _ChoiceEditor
        from PycroFlow.schemas.experiment_design import IlluSettings

        form = SchemaForm(
            IlluSettings,
            {"laser": 642, "power_acq": 70},
            context={"lasers": [488, 561, 640, 642]},
        )
        ed = form.field_editor("laser")
        self.assertIsInstance(ed, _ChoiceEditor)
        items = [ed._combo.itemText(i) for i in range(ed._combo.count())]
        self.assertEqual(items, ["488", "561", "640", "642"])
        # The selected laser round-trips back to an int.
        self.assertEqual(form.to_dict()["laser"], 642)
        self.assertIsInstance(form.to_dict()["laser"], int)

    def test_laser_stays_typeable_without_monet_lasers(self):
        # A monet config that declares no lasers (or no setup loaded) must
        # not lock the field: the dropdown is editable, so any wavelength
        # can still be entered.
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import IlluSettings

        form = SchemaForm(
            IlluSettings,
            {"laser": 642, "power_acq": 70},
            context={"lasers": []},
        )
        ed = form.field_editor("laser")
        self.assertTrue(ed._combo.isEditable())
        ed._combo.setCurrentText("750")
        self.assertEqual(form.to_dict()["laser"], 750)

    def test_reservoir_names_show_one_row_per_setup_reservoir(self):
        # reservoir_names is a fixed row per setup reservoir (name the used
        # ones, leave the rest blank). Built before a setup loads, so it must
        # follow the context: initially only the loaded design's ids show, then
        # every setup reservoir gets a row when the setup arrives.
        from PycroFlow.gui.widgets.schema_form import (
            SchemaForm,
            FormContext,
            _FixedKeyMappingEditor,
        )
        from PycroFlow.schemas.experiment_design import FluidSettings

        ctx = FormContext({"reservoir_ids": []})
        form = SchemaForm(
            FluidSettings,
            {
                "vol_wash": 10,
                "reservoir_names": {1: "imager1", 2: "imager2"},
                "experiment": {"type": "Exchange", "wash_buffer": "imager1"},
            },
            context=ctx,
        )
        ed = form.field_editor("reservoir_names")
        self.assertIsInstance(ed, _FixedKeyMappingEditor)
        # No setup yet -> only the named ids from the loaded design.
        self.assertEqual(sorted(ed._name_widgets), [1, 2])
        # Setup arrives -> one row per reservoir id (named + blank alike).
        ctx.set_options("reservoir_ids", [1, 2, 3])
        self.assertEqual(sorted(ed._name_widgets), [1, 2, 3])
        # Blank id 3 is omitted; entered names survive the rebuild.
        self.assertEqual(ed.get_value(), {1: "imager1", 2: "imager2"})
        # Naming 3 adds it; clearing 1's name drops it (behaves as unlisted).
        ed._name_widgets[3].setText("imager3")
        ed._name_widgets[1].setText("")
        self.assertEqual(ed.get_value(), {2: "imager2", 3: "imager3"})

    def test_model_editor_collapsed_by_default(self):
        # Nested design blocks open collapsed so the deep tree isn't
        # overwhelming; the body is hidden until the arrow is toggled.
        from PycroFlow.gui.widgets.schema_form import _ModelEditor
        from PycroFlow.schemas.experiment_design import ExchangeExperiment

        ed = _ModelEditor(
            ExchangeExperiment,
            {"type": "Exchange", "wash_buffer": "x"},
            "experiment",
        )
        self.assertFalse(ed._toggle.isChecked())
        self.assertTrue(ed._form.isHidden())  # explicitly hidden -> collapsed
        # Toggling expands it (data is always readable regardless).
        ed._toggle.setChecked(True)
        self.assertFalse(ed._form.isHidden())
        self.assertIn("wash_buffer", ed.get_value())

    @staticmethod
    def _next_tab_stop(w):
        """The widget Tab would move focus to (Qt skips non-tabbable ones)."""
        from PyQt6.QtCore import Qt

        cur = w.nextInFocusChain()
        while cur is not w:
            if cur.focusPolicy() & Qt.FocusPolicy.TabFocus:
                return cur
            cur = cur.nextInFocusChain()
        return None

    def test_setup_options_refresh_into_live_form(self):
        # Picking/switching a setup after a design is loaded must refresh the
        # setup-derived dropdowns in place, not leave them stale.
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )

        lasers = []
        tab = ExperimentDesignTab(
            ExperimentService(),
            laser_options_provider=lambda: list(lasers),
            reservoir_ids_provider=lambda: [1, 2],
        )
        tab._set_form(
            {
                "base_name": "x",
                "illu": {"settings": {"laser": 642, "power_acq": 70}},
            }
        )
        illu = tab._form.field_editor("illu")
        ed = illu._form.field_editor("settings")._form.field_editor("laser")
        self.assertEqual(
            [ed._combo.itemText(i) for i in range(ed._combo.count())], ["642"]
        )
        lasers[:] = [488, 561, 640]
        tab.refresh_setup_options()
        self.assertEqual(
            [ed._combo.itemText(i) for i in range(ed._combo.count())],
            ["488", "561", "640", "642"],
        )

    def test_imager_dropdowns_update_live_on_reservoir_edit(self):
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import FluidSettings

        form = SchemaForm(
            FluidSettings,
            {
                "vol_wash": 10,
                "reservoir_names": {1: "R1", 2: "R2"},
                "experiment": {"type": "Exchange", "wash_buffer": "R1"},
            },
            context={
                "reservoir_names": ["R1", "R2"],
                "reservoir_ids": [1, 2, 3],
            },
        )
        wb = form.field_editor("experiment")._form.field_editor("wash_buffer")
        self.assertIn(
            "R2", [wb._combo.itemText(i) for i in range(wb._combo.count())]
        )
        # Rename reservoir 2 in the table -> the imager dropdown updates.
        name_cell = form.field_editor("reservoir_names")._name_widgets[2]
        name_cell.setText("NEWDYE")
        items = [wb._combo.itemText(i) for i in range(wb._combo.count())]
        self.assertIn("NEWDYE", items)
        self.assertNotIn("R2", items)

    def test_exchange_imagers_are_addremove_dropdowns(self):
        from PycroFlow.gui.widgets.schema_form import (
            SchemaForm,
            _ListChoiceEditor,
            _ChoiceEditor,
        )
        from PycroFlow.schemas.experiment_design import ExchangeExperiment

        form = SchemaForm(
            ExchangeExperiment,
            {"type": "Exchange", "wash_buffer": "C+", "imagers": ["R1", "R2"]},
            context={"reservoir_names": ["R1", "R2", "R3", "C+"]},
            skip_fields={"type"},
        )
        ed = form.field_editor("imagers")
        self.assertIsInstance(ed, _ListChoiceEditor)
        self.assertEqual(len(ed._items), 2)
        # Box is titled 'rounds' with a per-row 'imager round {k}' label.
        self.assertEqual(ed.title(), "rounds")
        self.assertEqual(
            [lbl.text() for _, _, lbl in ed._items],
            ["imager round 1", "imager round 2"],
        )
        # Each round is a reservoir-name dropdown.
        row0 = ed._items[0][1]
        self.assertIsInstance(row0, _ChoiceEditor)
        self.assertIn(
            "R3", [row0._combo.itemText(i) for i in range(row0._combo.count())]
        )
        # Add / remove rows like the RESI rounds; labels renumber.
        ed._add_item("R3")
        self.assertEqual(form.to_dict()["imagers"], ["R1", "R2", "R3"])
        self.assertEqual(ed._items[-1][2].text(), "imager round 3")
        ed._remove(ed._items[0])
        self.assertEqual(form.to_dict()["imagers"], ["R2", "R3"])
        self.assertEqual(
            [lbl.text() for _, _, lbl in ed._items],
            ["imager round 1", "imager round 2"],
        )

    def test_exchange_field_order_initial_imager_before_rounds(self):
        from PycroFlow.schemas.experiment_design import ExchangeExperiment

        fields = [f for f in ExchangeExperiment.model_fields if f != "type"]
        # The core fields keep their order (initial_imager before the rounds);
        # the optional wash-monitoring fields follow.
        self.assertEqual(
            fields[:3], ["wash_buffer", "initial_imager", "imagers"]
        )
        self.assertEqual(
            fields[3:],
            [
                "monitor_fluid",
                "monitor_t_exp",
                "monitor_margin_s",
                "air_chase_imager",
                "air_chase_buffer",
                "final_topup",
                "final_wash",
                "final_topup_reservoir",
                "final_topup_volume",
            ],
        )

    def test_exchange_imager_rows_update_live_on_reservoir_edit(self):
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import FluidSettings

        data = {
            "vol_wash": 10,
            "reservoir_names": {1: "R1", 2: "R2"},
            "experiment": {
                "type": "Exchange",
                "wash_buffer": "R1",
                "imagers": ["R1"],
            },
        }
        form = SchemaForm(
            FluidSettings,
            data,
            context={
                "reservoir_names": ["R1", "R2"],
                "reservoir_ids": [1, 2, 3],
            },
        )
        imagers = form.field_editor("experiment")._form.field_editor("imagers")
        row0 = imagers._items[0][1]
        self.assertIn(
            "R2", [row0._combo.itemText(i) for i in range(row0._combo.count())]
        )
        # Rename reservoir 2 -> the imager dropdown options follow.
        form.field_editor("reservoir_names")._name_widgets[2].setText("NEWDYE")
        self.assertIn(
            "NEWDYE",
            [row0._combo.itemText(i) for i in range(row0._combo.count())],
        )

    def test_experiment_type_not_duplicated(self):
        # The union selector supplies 'type'; the variant sub-form must not
        # render a separate 'type' editor, but to_dict still carries it.
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import FluidSettings

        form = SchemaForm(
            FluidSettings,
            {
                "vol_wash": 10,
                "reservoir_names": {1: "R1"},
                "experiment": {"type": "Exchange", "wash_buffer": "R1"},
            },
            context={"reservoir_names": ["R1"]},
        )
        union = form.field_editor("experiment")
        self.assertNotIn("type", union._form._editors)
        self.assertEqual(union.get_value()["type"], "Exchange")

    def test_special_names_id_first_and_roundtrips(self):
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import FluidSettings

        form = SchemaForm(
            FluidSettings,
            {
                "vol_wash": 10,
                "reservoir_names": {1: "R1", 7: "C+"},
                "special_names": {"flushbuffer_a": 7},
                "experiment": {"type": "Exchange", "wash_buffer": "R1"},
            },
            context={"reservoir_names": ["R1", "C+"], "reservoir_ids": [1, 7]},
        )
        sn = form.field_editor("special_names")
        self.assertTrue(sn._dvf)  # the id (value) is shown first
        # Stored mapping is still name -> id.
        self.assertEqual(form.to_dict()["special_names"], {"flushbuffer_a": 7})

    def test_reservoir_rows_are_the_setup_ids(self):
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import FluidSettings

        form = SchemaForm(
            FluidSettings,
            {
                "vol_wash": 10,
                "reservoir_names": {1: "R1"},
                "experiment": {"type": "Exchange", "wash_buffer": "R1"},
            },
            context={"reservoir_names": ["R1"], "reservoir_ids": [1, 2, 3]},
        )
        rn = form.field_editor("reservoir_names")
        # One fixed row per setup reservoir id (in order) — ids can't be
        # mistyped / reordered / duplicated any more.
        self.assertEqual(sorted(rn._name_widgets), [1, 2, 3])
        self.assertEqual(rn.get_value(), {1: "R1"})

    def test_cleaning_section_renders(self):
        # The flat cleaning_reservoirs field became a nested cleaning section;
        # it must render its own editor in the fluid settings form.
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import FluidSettings

        form = SchemaForm(
            FluidSettings,
            {
                "vol_wash": 10,
                "reservoir_names": {1: "R1"},
                "experiment": {"type": "Exchange", "wash_buffer": "R1"},
            },
            context={"reservoir_names": ["R1"]},
        )
        self.assertIsNotNone(form.field_editor("cleaning"))

    def test_units_shown_next_to_inputs(self):
        from PyQt6.QtWidgets import QLabel
        from PycroFlow.gui.widgets.schema_form import SchemaForm
        from PycroFlow.schemas.experiment_design import FluidParameters

        form = SchemaForm(FluidParameters, {})
        vel = form.field_editor("max_velocity")
        self.assertIn(
            "µl/min", [lbl.text() for lbl in vel.findChildren(QLabel)]
        )
        # A unitless field gets no unit label.
        ef = form.field_editor("extractionfactor")
        self.assertEqual([lbl.text() for lbl in ef.findChildren(QLabel)], [])


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestExperimentDesignTab(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        # Loading a design chdirs to its folder; keep test output out of the
        # checkout for whatever runs next.
        from PycroFlow.tests import chdir_to_test_output

        chdir_to_test_output()

    def test_load_and_translate(self):
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )

        _, path = _example_design()
        svc = ExperimentService()
        translated = []
        tab = ExperimentDesignTab(
            svc, on_translated=lambda: translated.append(1)
        )
        tab.load_design_path(path)
        self.assertEqual(
            svc.experiment_design["fluid"]["settings"]["experiment"]["type"],
            "SPH-RESI",
        )
        tab._on_translate()
        self.assertEqual(svc.state.value, "loaded")
        self.assertEqual(translated, [1])

    def test_new_from_example_loads_bundled_design(self):
        from PycroFlow.services import ExperimentService
        from PycroFlow.examples import design_examples
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )

        examples = design_examples()
        self.assertTrue(examples)  # at least one shipped example design
        by_label = dict(examples)
        self.assertIn("exchange 4plex", by_label)
        cwd_before = os.getcwd()
        loaded = []
        tab = ExperimentDesignTab(
            ExperimentService(), on_design_loaded=lambda: loaded.append(1)
        )
        tab._load_example(by_label["exchange 4plex"])
        self.assertEqual(
            tab._svc.experiment_design["fluid"]["settings"]["experiment"][
                "type"
            ],
            "Exchange",
        )
        self.assertEqual(loaded, [1])
        # Loading an example must NOT chdir into the package examples folder.
        self.assertEqual(os.getcwd(), cwd_before)

    def test_drag_drop_loads_design(self):
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )

        _, path = _example_design()
        svc = ExperimentService()
        tab = ExperimentDesignTab(svc)
        tab.on_yaml_dropped(path)
        self.assertIsNotNone(svc.experiment_design)

    def test_reservoir_ids_provider_feeds_form(self):
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )

        self.addCleanup(os.chdir, os.getcwd())  # load_design_path chdirs
        _, path = _example_design()
        tab = ExperimentDesignTab(
            ExperimentService(),
            reservoir_ids_provider=lambda: [1, 2, 3, 4, 5, 6, 7],
        )
        tab.load_design_path(path)
        settings = (
            tab._form.field_editor("fluid")
            ._form.field_editor("settings")
            ._form
        )
        rn = settings.field_editor("reservoir_names")
        # The provider's reservoir ids each get a row in the fixed table.
        self.assertTrue({1, 2, 3, 4, 5, 6, 7}.issubset(set(rn._name_widgets)))

    def test_save_dir_absolute_path_hint(self):
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )

        tab = ExperimentDesignTab(ExperimentService())
        editor = tab._form.field_editor("save_dir")
        line = editor.line_edit()
        # Relative path -> hint shows the resolved absolute destination.
        line.setText("subdir")
        self.assertEqual(
            tab._save_dir_hint.text(), "→ {}".format(os.path.abspath("subdir"))
        )
        # '.' resolves to the working directory.
        line.setText(".")
        self.assertEqual(
            tab._save_dir_hint.text(), "→ {}".format(os.path.abspath("."))
        )
        # Absolute path -> no hint shown.
        line.setText(os.path.abspath("subdir"))
        self.assertEqual(tab._save_dir_hint.text(), "")

    def test_duration_estimate_is_automatic_no_button(self):
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )

        self.addCleanup(os.chdir, os.getcwd())  # load_design_path chdirs
        _, path = _example_design()
        tab = ExperimentDesignTab(ExperimentService())
        # The explicit button is gone — estimation is live.
        self.assertFalse(hasattr(tab, "estimate_btn"))
        tab.load_design_path(path)
        tab._recompute_estimate()  # fire the debounced recompute directly
        text = tab.estimate_label.text()
        self.assertIn("Estimated: ~", text)
        # Total reagent volume now rides alongside the duration.
        self.assertIn("reagents", text)
        # The folded preview lists the volumes and the event sequence.
        preview = tab.preview_text.toPlainText()
        self.assertIn("Volumes required:", preview)
        self.assertIn("Sequence of events:", preview)

    def test_incomplete_design_estimate_is_graceful(self):
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )

        # Empty default form cannot compile; the label says so, no exception.
        tab = ExperimentDesignTab(ExperimentService())
        tab._recompute_estimate()
        self.assertIn("incomplete", tab.estimate_label.text())

    def test_sections_are_collapsible_without_dropping_data(self):
        from PyQt6.QtCore import Qt
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )
        from PycroFlow.gui.widgets.schema_form import _ModelEditor

        self.addCleanup(os.chdir, os.getcwd())
        _, path = _example_design()
        tab = ExperimentDesignTab(ExperimentService())
        tab.load_design_path(path)
        sections = tab._form.findChildren(_ModelEditor)
        self.assertTrue(sections)
        # Each section has an arrow toggle, COLLAPSED (▸) by default.
        self.assertTrue(all(hasattr(s, "_toggle") for s in sections))
        fluid = tab._form.field_editor("fluid")
        self.assertEqual(fluid._toggle.arrowType(), Qt.ArrowType.RightArrow)
        self.assertFalse(fluid._form.isVisibleTo(fluid))
        # Expanding flips the arrow and shows the body; data is read either way.
        fluid._toggle.setChecked(True)
        self.assertEqual(fluid._toggle.arrowType(), Qt.ArrowType.DownArrow)
        self.assertTrue(fluid._form.isVisibleTo(fluid))
        self.assertIn("fluid", tab._form.to_dict())
        # Collapsing again hides the body but keeps the value.
        fluid._toggle.setChecked(False)
        self.assertEqual(fluid._toggle.arrowType(), Qt.ArrowType.RightArrow)
        self.assertFalse(fluid._form.isVisibleTo(fluid))
        self.assertIn("fluid", tab._form.to_dict())

    def test_clear_resets_design_and_form(self):
        from unittest.mock import patch
        from PycroFlow.services import ExperimentService
        from PycroFlow.gui.tabs import experiment_design_tab as edt
        from PycroFlow.gui.tabs.experiment_design_tab import (
            ExperimentDesignTab,
        )

        self.addCleanup(os.chdir, os.getcwd())
        _, path = _example_design()
        svc = ExperimentService()
        tab = ExperimentDesignTab(svc)
        tab.load_design_path(path)
        self.assertIsNotNone(svc.experiment_design)
        loaded_name = tab._form.to_dict().get("base_name")
        self.assertTrue(loaded_name)
        # Confirming clears the service design and rebuilds an empty form.
        with patch.object(
            edt.QMessageBox,
            "question",
            return_value=edt.QMessageBox.StandardButton.Yes,
        ):
            tab._on_clear()
        self.assertIsNone(svc.experiment_design)
        self.assertNotEqual(tab._form.to_dict().get("base_name"), loaded_name)


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestMonetSetSetup(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        sys.modules.pop("monet", None)
        sys.modules.pop("monet.gui", None)
        from PycroFlow.tests._mock_hardware import install_hardware_mocks

        install_hardware_mocks()

    def test_set_setup_preselects_without_autoconnect(self):
        from PyQt6.QtWidgets import QWidget, QComboBox

        fake_monet = types.ModuleType("monet")
        fake_gui = types.ModuleType("monet.gui")

        class FakeMonetWidget(QWidget):
            def __init__(self, initial_microscope=None):
                super().__init__()
                self.initial_microscope = initial_microscope
                self._scope_combo = QComboBox()
                self._scope_combo.addItems(["Emulator", "Mercury"])

        fake_gui.MonetWidget = FakeMonetWidget
        fake_monet.gui = fake_gui
        sys.modules["monet"] = fake_monet
        sys.modules["monet.gui"] = fake_gui

        from PycroFlow.gui.tabs.monet_tab import MonetTab

        tab = MonetTab()
        tab.set_setup("Mercury")
        # No auto-connect: initial_microscope is NOT passed (avoids fighting
        # PycroFlow's IlluminationSystem for the laser COM port).
        self.assertIsNone(tab._monet_window.initial_microscope)
        # The scope is pre-selected for display.
        self.assertEqual(
            tab._monet_window._scope_combo.currentText(), "Mercury"
        )


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestFluidTab(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PycroFlow.gui.widgets import worker

        worker.set_synchronous(True)

    def tearDown(self):
        from PycroFlow.gui.widgets import worker

        worker.set_synchronous(False)

    def _tab(self, reservoir_ids=(1, 3, 8, 20), cleaning_plan=None):
        from unittest.mock import MagicMock
        from PycroFlow.gui.tabs.fluid_tab import FluidTab

        svc = MagicMock(name="system_service")
        svc.fluid_system = object()
        # The manual valve dropdown is filled from the setup's manifold.
        svc.reservoir_ids.return_value = list(reservoir_ids)
        # No per-reservoir plan by default -> _on_clean takes the simple
        # confirm + whole-system fallback (the dialog branch is covered
        # separately and by TestCleaningDialog).
        svc.cleaning_plan.return_value = cleaning_plan
        return FluidTab(svc), svc

    def test_fill_confirm_yes_calls_service_with_progress(self):
        from unittest.mock import patch
        from PycroFlow.gui.tabs import fluid_tab as ft

        tab, svc = self._tab()
        with patch.object(
            ft.QMessageBox,
            "question",
            return_value=ft.QMessageBox.StandardButton.Yes,
        ):
            tab._on_fill()
        svc.fill_tubings.assert_called_once()
        # A progress callback is threaded through for the status-bar steps.
        self.assertTrue(
            callable(svc.fill_tubings.call_args.kwargs.get("progress"))
        )

    def test_fill_confirm_no_does_nothing(self):
        from unittest.mock import patch
        from PycroFlow.gui.tabs import fluid_tab as ft

        tab, svc = self._tab()
        with patch.object(
            ft.QMessageBox,
            "question",
            return_value=ft.QMessageBox.StandardButton.No,
        ):
            tab._on_fill()
        svc.fill_tubings.assert_not_called()

    def test_clean_confirm_yes_calls_service(self):
        from unittest.mock import patch
        from PycroFlow.gui.tabs import fluid_tab as ft

        tab, svc = self._tab()
        with patch.object(
            ft.QMessageBox,
            "question",
            return_value=ft.QMessageBox.StandardButton.Yes,
        ):
            tab._on_clean()
        svc.clean_tubings.assert_called_once()

    def test_clean_confirm_no_does_nothing(self):
        from unittest.mock import patch
        from PycroFlow.gui.tabs import fluid_tab as ft

        tab, svc = self._tab()
        svc.cleaning_requires_confirmation.return_value = True
        with patch.object(
            ft.QMessageBox,
            "question",
            return_value=ft.QMessageBox.StandardButton.No,
        ):
            tab._on_clean()
        svc.clean_tubings.assert_not_called()

    def test_clean_skips_dialog_when_confirmation_waived(self):
        from unittest.mock import patch
        from PycroFlow.gui.tabs import fluid_tab as ft

        tab, svc = self._tab()
        svc.cleaning_requires_confirmation.return_value = False
        with patch.object(
            ft.QMessageBox,
            "question",
            side_effect=AssertionError("dialog must not be shown"),
        ):
            tab._on_clean()
        svc.clean_tubings.assert_called_once()

    def test_clean_opens_dialog_and_forwards_selections(self):
        from unittest.mock import patch
        from PyQt6.QtWidgets import QDialog
        from PycroFlow.gui.tabs import fluid_tab as ft

        plan = {
            "reservoirs": [
                {
                    "id": 1,
                    "name": "R1",
                    "used": True,
                    "injected": 0.0,
                    "dead_vol": 10.0,
                }
            ],
            "cleaning_rounds": [{"entry": "h2o", "id": 9, "name": "h2o"}],
            "default_pre_empty": None,
            "default_load": None,
        }
        tab, svc = self._tab(cleaning_plan=plan)
        sel = {
            "res_to_clean": [1],
            "cleaning_reservoirs": ["h2o"],
            "pre_empty_volumes": {1: 0.0},
        }
        # Stand in for the dialog: accept and return our selection.
        with patch.object(ft, "CleaningDialog", autospec=True) as fake:
            fake.return_value.exec.return_value = QDialog.DialogCode.Accepted
            fake.return_value.selections.return_value = sel
            tab._on_clean()
        svc.clean_tubings.assert_called_once()
        kwargs = svc.clean_tubings.call_args.kwargs
        self.assertEqual({k: kwargs[k] for k in sel}, sel)
        # A progress callback is threaded through for the status-bar steps.
        self.assertTrue(callable(kwargs.get("progress")))

    def test_clean_dialog_cancel_does_nothing(self):
        from unittest.mock import patch
        from PyQt6.QtWidgets import QDialog
        from PycroFlow.gui.tabs import fluid_tab as ft

        plan = {
            "reservoirs": [
                {"id": 1, "name": "R1", "used": True, "injected": 0.0}
            ],
            "cleaning_rounds": [],
            "default_pre_empty": None,
            "default_load": None,
        }
        tab, svc = self._tab(cleaning_plan=plan)
        with patch.object(ft, "CleaningDialog", autospec=True) as fake:
            fake.return_value.exec.return_value = QDialog.DialogCode.Rejected
            tab._on_clean()
        svc.clean_tubings.assert_not_called()

    def test_clean_estimate_hint_renders_number(self):
        tab, svc = self._tab()
        svc.estimate_cleaning_volume.return_value = 1234.0
        tab._refresh_clean_estimate()
        self.assertIn("1234", tab.clean_volume_hint.text())
        # A non-numeric / unavailable estimate clears the hint.
        svc.estimate_cleaning_volume.return_value = None
        tab._refresh_clean_estimate()
        self.assertEqual(tab.clean_volume_hint.text(), "")

    def test_stroke_calls_single_stroke(self):
        # The single stroke is one syringe movement (draw OR expel), driven by
        # an action + port, not a full pickup+dispense cycle.
        tab, svc = self._tab()
        tab.stroke_pump.setCurrentText("pump_a")
        tab.stroke_vol.setText("150")
        tab.stroke_vel.setText("200")
        tab.stroke_action.setCurrentIndex(
            tab.stroke_action.findData("dispense")
        )
        tab.stroke_port.setCurrentText("out")
        tab._on_stroke()
        svc.single_stroke.assert_called_once_with(
            "pump_a",
            vol=150.0,
            action="dispense",
            port="out",
            velocity=200.0,
        )
        svc.manual_pump.assert_not_called()

    def test_stroke_omits_velocity_when_blank(self):
        tab, svc = self._tab()
        tab.stroke_pump.setCurrentText("pump_out")
        tab.stroke_vol.setText("50")
        tab.stroke_action.setCurrentIndex(tab.stroke_action.findData("pickup"))
        tab.stroke_port.setCurrentText("in")
        tab._on_stroke()
        svc.single_stroke.assert_called_once_with(
            "pump_out", vol=50.0, action="pickup", port="in"
        )

    def test_stroke_numeric_port_passes_position(self):
        # A distribution-valve pump: the Port dropdown offers 1–8, whose int
        # data flows through as the valve position (not the "in"/"out" label).
        tab, svc = self._tab()
        tab.stroke_pump.setCurrentText("pump_a")
        tab.stroke_vol.setText("100")
        tab.stroke_action.setCurrentIndex(tab.stroke_action.findData("pickup"))
        tab.stroke_port.setCurrentIndex(tab.stroke_port.findData(4))
        tab._on_stroke()
        svc.single_stroke.assert_called_once_with(
            "pump_a", vol=100.0, action="pickup", port=4
        )

    def test_move_pump_valve_calls_service(self):
        tab, svc = self._tab()
        tab.pump_valve_pump.setCurrentText("pump_a")
        tab.pump_valve_pos.setCurrentIndex(tab.pump_valve_pos.findData(6))
        tab._on_move_pump_valve()
        svc.set_pump_valve.assert_called_once_with(
            "pump_a", 6, direction="shortest"
        )

    def test_move_pump_valve_in_out_passes_string(self):
        tab, svc = self._tab()
        tab.pump_valve_pump.setCurrentText("pump_out")
        tab.pump_valve_pos.setCurrentIndex(tab.pump_valve_pos.findData("out"))
        tab._on_move_pump_valve()
        svc.set_pump_valve.assert_called_once_with(
            "pump_out", "out", direction="shortest"
        )

    def test_move_pump_valve_forced_direction(self):
        tab, svc = self._tab()
        tab.pump_valve_pump.setCurrentText("pump_a")
        tab.pump_valve_pos.setCurrentIndex(tab.pump_valve_pos.findData(7))
        tab.pump_valve_dir.setCurrentIndex(tab.pump_valve_dir.findData("cw"))
        tab._on_move_pump_valve()
        svc.set_pump_valve.assert_called_once_with("pump_a", 7, direction="cw")

    def test_move_dir_numeric_ports_pass_through(self):
        # On a distribution-valve pump, Pump move can draw from / push to a
        # specific port: the dir dropdowns offer 1-8, whose int data flows
        # through as pickup_dir / dispense_dir (not an "in"/"out" label).
        tab, svc = self._tab()
        tab.move_pump.setCurrentText("pump_a")
        tab.move_vol.setText("120")
        tab.move_pickup_dir.setCurrentIndex(tab.move_pickup_dir.findData(7))
        tab.move_dispense_dir.setCurrentIndex(
            tab.move_dispense_dir.findData(8)
        )
        tab._on_move()
        svc.manual_pump.assert_called_once_with(
            "pump_a", vol=120.0, pickup_dir=7, dispense_dir=8
        )

    def test_move_dir_defaults_are_in_and_out(self):
        # Backward-compatible defaults for the Y-valve case: draw from the
        # input side, push to the output side.
        tab, svc = self._tab()
        tab.move_vol.setText("50")
        tab._on_move()
        svc.manual_pump.assert_called_once_with(
            "pump_a", vol=50.0, pickup_dir="in", dispense_dir="out"
        )

    def test_move_dir_options_depend_on_pump(self):
        # A distribution-valve pump (pump_a) exposes ports 1-8; a Y-valve pump
        # (pump_out) only in/out — picked up when the pump selector changes.
        tab, svc = self._tab()
        svc.pump_is_distribution_valve.side_effect = lambda p: p == "pump_a"
        tab.move_pump.setCurrentText("pump_a")
        tab._refresh_move_dir_options()
        datas = [
            tab.move_pickup_dir.itemData(i)
            for i in range(tab.move_pickup_dir.count())
        ]
        self.assertEqual(datas, ["in", "out", 1, 2, 3, 4, 5, 6, 7, 8])
        tab.move_pump.setCurrentText("pump_out")  # fires the rebuild
        datas = [
            tab.move_dispense_dir.itemData(i)
            for i in range(tab.move_dispense_dir.count())
        ]
        self.assertEqual(datas, ["in", "out"])

    def test_move_pump_out_skips_reservoir_autoresolve(self):
        # Reservoirs belong to pump_a; a pump_out move must not auto-resolve a
        # pump_a port from the reservoir field.
        tab, svc = self._tab()
        svc.pump_is_distribution_valve.side_effect = lambda p: p == "pump_a"
        tab.move_pump.setCurrentText("pump_out")
        tab.move_pickup_res.setText("3")
        svc.pump_a_move_dir.assert_not_called()

    def test_move_pump_out_does_not_route_reservoir(self):
        # Even if a reservoir id is typed, a pump_out move doesn't pass it.
        tab, svc = self._tab()
        svc.pump_is_distribution_valve.side_effect = lambda p: p == "pump_a"
        tab.move_pump.setCurrentText("pump_out")
        tab.move_vol.setText("40")
        tab.move_pickup_res.setText("3")
        tab.move_pickup_dir.setCurrentIndex(tab.move_pickup_dir.findData("in"))
        tab._on_move()
        svc.manual_pump.assert_called_once_with(
            "pump_out", vol=40.0, pickup_dir="in", dispense_dir="out"
        )

    def test_move_reservoir_direct_tap_autoselects_port(self):
        # A reservoir wired directly on pump_a's valve resolves to its port;
        # the move is reached by that port alone (no redundant reservoir id,
        # which the executor would ignore).
        tab, svc = self._tab()
        svc.pump_a_move_dir.return_value = 7
        tab.move_vol.setText("60")
        tab.move_pickup_res.setText("1")  # triggers auto-resolve -> port 7
        self.assertEqual(tab.move_pickup_dir.currentData(), 7)
        tab._on_move()
        svc.manual_pump.assert_called_once_with(
            "pump_a", vol=60.0, pickup_dir=7, dispense_dir="out"
        )

    def test_move_reservoir_on_mux_autoselects_in_and_routes(self):
        # A reservoir reached through the multiplexer resolves to 'in', and is
        # then routed via its id (pump_a stays on the input side).
        tab, svc = self._tab()
        svc.pump_a_move_dir.return_value = "in"
        tab.move_vol.setText("60")
        tab.move_pickup_res.setText("7")
        self.assertEqual(tab.move_pickup_dir.currentData(), "in")
        tab._on_move()
        svc.manual_pump.assert_called_once_with(
            "pump_a",
            vol=60.0,
            pickup_dir="in",
            dispense_dir="out",
            pickup_res=7,
        )

    def test_move_includes_reservoirs(self):
        tab, svc = self._tab()
        svc.pump_a_move_dir.return_value = "in"
        tab.move_pump.setCurrentText("pump_a")
        tab.move_vol.setText("80")
        tab.move_pickup_res.setText("5")
        tab.move_dispense_res.setText("7")
        tab.move_pickup_dir.setCurrentIndex(tab.move_pickup_dir.findData("in"))
        tab.move_dispense_dir.setCurrentIndex(
            tab.move_dispense_dir.findData("in")
        )
        tab._on_move()
        svc.manual_pump.assert_called_once_with(
            "pump_a",
            vol=80.0,
            pickup_dir="in",
            dispense_dir="in",
            pickup_res=5,
            dispense_res=7,
        )

    def test_valve_dropdown_offers_the_setups_manifold(self):
        # Sparse manifolds (ibidi) are common: the ids offered are exactly
        # those the setup wires, not a 1..N range nor the design's subset.
        tab, _ = self._tab(reservoir_ids=(2, 3, 8, 20))
        self.assertEqual(
            [tab.valve_res.itemData(i) for i in range(tab.valve_res.count())],
            [2, 3, 8, 20],
        )

    def test_set_valves_calls_service(self):
        tab, svc = self._tab()
        tab.valve_res.setCurrentIndex(tab.valve_res.findData(8))
        tab._on_set_valves()
        svc.set_valves.assert_called_once_with(8)

    def test_close_all_valves_calls_service(self):
        tab, svc = self._tab()
        tab._on_close_valves()
        svc.close_all_valves.assert_called_once()

    def test_open_all_valves_calls_service(self):
        tab, svc = self._tab()
        tab._on_open_valves()
        svc.open_all_valves.assert_called_once()

    def test_all_valves_buttons_only_for_multiplexer(self):
        # The ibidi-only open/close controls show for multiplexer setups and
        # hide for Hamilton-rotary-valve ones.
        tab, svc = self._tab()
        svc.has_multiplexer.return_value = True
        tab._refresh_reservoirs()
        self.assertFalse(tab.close_valves_btn.isHidden())
        self.assertFalse(tab.open_valves_btn.isHidden())
        svc.has_multiplexer.return_value = False
        tab._refresh_reservoirs()
        self.assertTrue(tab.close_valves_btn.isHidden())
        self.assertTrue(tab.open_valves_btn.isHidden())

    def test_operation_dropdown_switches_the_shown_controls(self):
        # Picking an operation shows only that operation's panel.
        tab, _ = self._tab()
        self.assertEqual(tab.mode_select.count(), 3)
        for i in range(3):
            tab.mode_select.setCurrentIndex(i)
            self.assertEqual(tab.mode_stack.currentIndex(), i)

    def test_full_move_calls_service(self):
        tab, svc = self._tab()
        tab.full_res.setCurrentIndex(tab.full_res.findData(8))
        tab.full_vol.setText("120")
        tab.full_vel.setText("200")
        tab.full_ef.setText("1.5")
        tab._on_full_move()
        svc.full_fluid_move.assert_called_once_with(
            8, 120.0, velocity=200.0, extractionfactor=1.5
        )

    def test_full_move_omits_blank_optionals(self):
        tab, svc = self._tab()
        tab.full_res.setCurrentIndex(tab.full_res.findData(3))
        tab.full_vol.setText("80")
        tab._on_full_move()
        svc.full_fluid_move.assert_called_once_with(3, 80.0)

    def test_full_move_dropdown_offers_the_setups_manifold(self):
        tab, _ = self._tab(reservoir_ids=(2, 3, 8, 20))
        self.assertEqual(
            [tab.full_res.itemData(i) for i in range(tab.full_res.count())],
            [2, 3, 8, 20],
        )

    def test_close_all_valves_button_only_for_multiplexer(self):
        # The ibidi-only control is shown for multiplexer setups and hidden
        # for Hamilton-rotary-valve ones.
        tab, svc = self._tab()
        svc.has_multiplexer.return_value = True
        tab._refresh_reservoirs()
        self.assertFalse(tab.close_valves_btn.isHidden())
        svc.has_multiplexer.return_value = False
        tab._refresh_reservoirs()
        self.assertTrue(tab.close_valves_btn.isHidden())

    def test_set_valves_without_wired_reservoirs_warns(self):
        from unittest.mock import patch
        from PycroFlow.gui.tabs import fluid_tab as ft

        tab, svc = self._tab(reservoir_ids=())
        self.assertFalse(tab.valve_btn.isEnabled())
        with patch.object(ft.QMessageBox, "warning") as warn:
            tab._on_set_valves()
        warn.assert_called_once()
        svc.set_valves.assert_not_called()

    def test_route_hint_follows_the_selected_reservoir(self):
        tab, svc = self._tab(reservoir_ids=(2, 8))
        svc.describe_reservoir_route.side_effect = (
            lambda rid: "route for {}".format(rid)
        )
        tab.valve_res.setCurrentIndex(tab.valve_res.findData(8))
        self.assertEqual(tab.valve_route.text(), "route for 8")
        tab.valve_res.setCurrentIndex(tab.valve_res.findData(2))
        self.assertEqual(tab.valve_route.text(), "route for 2")

    def test_route_hint_without_a_setup(self):
        tab, _ = self._tab(reservoir_ids=())
        self.assertIn("No reservoirs wired", tab.valve_route.text())

    def test_manual_controls_are_explained(self):
        # The two pump groups differ in whether they re-route the valves;
        # that difference must be stated, not left to be discovered.
        tab, _ = self._tab()
        from PyQt6.QtWidgets import QLabel

        hints = " ".join(lbl.text() for lbl in tab.findChildren(QLabel))
        self.assertIn("does NOT change reservoir routing", hints)
        self.assertIn("Sets the valves itself", hints)
        self.assertIn("no liquid is moved", hints)
        self.assertTrue(tab.stroke_pump.toolTip())
        self.assertTrue(tab.move_pickup_res.toolTip())
        self.assertTrue(tab.valve_res.toolTip())

    def test_refresh_follows_a_setup_change(self):
        tab, svc = self._tab(reservoir_ids=(1, 2))
        svc.reservoir_ids.return_value = [5, 6, 7]
        tab.refresh()
        self.assertEqual(
            [tab.valve_res.itemData(i) for i in range(tab.valve_res.count())],
            [5, 6, 7],
        )

    def test_stop_calls_service(self):
        tab, svc = self._tab()
        tab._on_stop()
        svc.stop_all_moves.assert_called_once()


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestWorker(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _pump_until(self, predicate, timeout=5.0):
        import time

        deadline = time.time() + timeout
        while not predicate() and time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.005)

    def test_runs_off_thread_and_calls_on_done(self):
        from PyQt6.QtWidgets import QWidget
        from PyQt6.QtCore import QThread
        from PycroFlow.gui.widgets import worker

        worker.set_synchronous(False)
        owner = QWidget()
        results = []
        threads = []

        def work():
            threads.append(QThread.currentThread())
            return 21 * 2

        worker.run_in_background(owner, work, on_done=results.append)
        self._pump_until(lambda: results)
        self.assertEqual(results, [42])
        # ran on a different thread than the GUI thread
        self.assertIsNot(threads[0], self.app.thread())

    def test_on_error_called_for_exception(self):
        from PyQt6.QtWidgets import QWidget
        from PycroFlow.gui.widgets import worker

        worker.set_synchronous(False)
        owner = QWidget()
        errors = []

        def boom():
            raise RuntimeError("nope")

        worker.run_in_background(owner, boom, on_error=errors.append)
        self._pump_until(lambda: errors)
        self.assertIsInstance(errors[0], RuntimeError)


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestFluidSchematic(unittest.TestCase):
    """The live fluid-wiring schematic renders topology + valve state."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_grid_layout_matches_hardware_numbering(self):
        # Ports numbered left-to-right, bottom-to-top: port 1 lower left,
        # port 6 lower right, port 7 directly above port 1.
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        cell = FluidSchematic._grid_cell
        self.assertEqual(cell(1, 6, 4), (0, 3))  # bottom-left
        self.assertEqual(cell(6, 6, 4), (5, 3))  # bottom-right
        self.assertEqual(cell(7, 6, 4), (0, 2))  # above port 1, row start
        self.assertEqual(cell(12, 6, 4), (5, 2))  # end of the second row

    def test_syringe_interpolates_toward_target_with_progress(self):
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        w = FluidSchematic()
        pa = lambda v: {  # noqa: E731
            "pump_a": {"valve": "in", "volume": v, "capacity": 500.0}
        }
        # Baseline target 0 (no progress -> snaps).
        w.set_state(pa(0.0))
        self.assertEqual(w._display_volume("pump_a", {"volume": 0.0}), 0.0)
        # New target 400 at 50% progress -> halfway (0 -> 200).
        w.set_state(pa(400.0), progress=0.5)
        self.assertAlmostEqual(
            w._display_volume("pump_a", {"volume": 400.0}), 200.0
        )
        # Same target at 100% progress -> reaches the target.
        w.set_state(pa(400.0), progress=1.0)
        self.assertAlmostEqual(
            w._display_volume("pump_a", {"volume": 400.0}), 400.0
        )
        # A fresh target with no progress snaps to it.
        w.set_state(pa(100.0))
        self.assertEqual(w._display_volume("pump_a", {"volume": 100.0}), 100.0)

    def test_fluid_tab_progress_fraction(self):
        from PycroFlow.gui.tabs.fluid_tab import FluidTab
        from PycroFlow.services import SystemService

        svc = SystemService()
        # (elapsed, estimate, label) -> fraction; None when no/garbage progress.
        tab = FluidTab(svc, fluid_progress=lambda: (3.0, 6.0, "inject R1"))
        self.assertAlmostEqual(tab._fluid_progress_fraction(), 0.5)
        tab._fluid_progress = lambda: None
        self.assertIsNone(tab._fluid_progress_fraction())
        tab._fluid_progress = lambda: (5.0, 0.0, "x")  # zero estimate
        self.assertIsNone(tab._fluid_progress_fraction())

    def test_renders_topology_and_live_state_without_error(self):
        from PyQt6.QtGui import QPixmap
        from PycroFlow.services import SystemService
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        svc = SystemService()
        svc.load_setup("Ibidi")
        widget = FluidSchematic()
        widget.resize(900, 500)
        widget.set_topology(svc.fluid_topology())
        opened = [c in (1, 6, 12, 8) for c in range(1, 25)]
        widget.set_state(
            {
                "multiplexer": {"channels": 24, "open": opened},
                "pump_a": {"valve": "in", "volume": 250.0, "capacity": 500.0},
                "pump_out": {
                    "valve": "out",
                    "volume": 0.0,
                    "capacity": 5000.0,
                },
            }
        )
        pix = QPixmap(widget.size())
        widget.render(pix)  # exercises paintEvent; must not raise
        self.assertFalse(pix.isNull())
        # Robust to missing / partial data too.
        widget.set_topology(None)
        widget.render(pix)
        widget.set_topology({"multiplexer": None, "pumps": {}})
        widget.set_state(None)
        widget.render(pix)

    def test_renders_pump_a_direct_taps(self):
        from PyQt6.QtGui import QPixmap
        from PycroFlow.services import SystemService
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        svc = SystemService()
        svc._setup = {
            "setup": "DistribRig",
            "fluid": {
                "pumps": {
                    "pump_a": {
                        "address": 1,
                        "valve_type": "8-5",
                        "input_pos": None,
                        "output_pos": 4,
                    },
                    "pump_out": {"address": 0, "valve_type": "Y"},
                },
                "multiplexer": {
                    "driver": "hamilton-mvp",
                    "valves": [{"address": 2, "valve_type": "8-5"}],
                },
                "flush_pos": {"inject": 4, "flush": 3},
                "reservoirs": [
                    {"id": 1, "valve_pos": {1: 6}},
                    {"id": 2, "valve_pos": {1: 7}},
                    {"id": 6, "valve_pos": {2: 1, 1: 5}},
                ],
            },
        }
        widget = FluidSchematic()
        widget.resize(900, 460)
        widget.set_topology(svc.fluid_topology())
        # pump_a's distribution valve selects port 6 -> reservoir 1 is live.
        widget.set_state(
            {
                "multiplexer": None,
                "valves": {2: 1, 1: 6},
                "pump_a": {"valve": 6, "volume": 250.0, "capacity": 500.0},
                "pump_out": {"valve": "in", "volume": 0.0, "capacity": 5000.0},
            }
        )
        pix = QPixmap(widget.size())
        widget.render(pix)  # exercises paintEvent with the tap column
        self.assertFalse(pix.isNull())
        # The directly-wired reservoirs became hover-testable boxes on the pump
        # and their single-hop routes are highlightable.
        self.assertIn(1, widget._res_rects)
        self.assertIn(2, widget._res_rects)
        self.assertEqual(widget._routes()[1], [(1, 6)])
        # A direct tap's tooltip reads as a pump_a valve route, not "ibidi".
        widget._update_hover_tooltip(1)
        self.assertIn("port 6", widget.toolTip())
        self.assertNotIn("ibidi", widget.toolTip())
        # Double-light guard: pump_a at a DIRECT port (6) while the MVP valve
        # is parked at reservoir 6's port (1) must NOT light reservoir 6 — its
        # route is gated on pump_a also being at the mux-feed port (5).
        routes = widget._topo["valves"]["routes"]
        self.assertEqual(routes[6], [(2, 1), (1, 5)])
        self.assertIsNone(
            FluidSchematic._active_reservoir(routes, {2: 1, 1: 6})
        )
        self.assertEqual(
            FluidSchematic._active_reservoir(routes, {2: 1, 1: 5}), 6
        )

    def test_at_side_resolves_configured_in_out(self):
        # A leg/label is lit by matching the reported position against the
        # pump's configured input_pos/output_pos, not the literal 'in'/'out' —
        # so a swapped config lights the right side.
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        at = FluidSchematic._at_side
        # Default mapping: 'in' is the input side.
        self.assertTrue(at("in", "in", "in"))
        self.assertFalse(at("out", "in", "in"))
        # Swapped: input_pos='out' -> the 'out' position IS the input side.
        self.assertTrue(at("out", "out", "in"))
        self.assertFalse(at("in", "out", "in"))
        # Unconfigured -> falls back to the literal default.
        self.assertTrue(at("in", None, "in"))
        # Distribution-valve numeric ports compare directly.
        self.assertTrue(at(3, 3, "in"))
        self.assertFalse(at(5, 1, "in"))

    def test_swapped_pump_out_renders_without_error(self):
        # Regression for the in/out-inversion fix: a pump_out whose
        # input_pos/output_pos are swapped paints (the extraction leg + label
        # now resolve through the configured sides).
        from PyQt6.QtGui import QPixmap
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        widget = FluidSchematic()
        widget.resize(900, 460)
        widget.set_topology(
            {"pumps": {"pump_a": True, "pump_out": True}, "multiplexer": None}
        )
        widget.set_state(
            {
                "multiplexer": None,
                "valves": {},
                "pump_a": {
                    "valve": "in",
                    "input_pos": "in",
                    "output_pos": "out",
                    "volume": 100,
                    "capacity": 500,
                },
                # Drawing from sample: valve_pos == input_pos == 'out'.
                "pump_out": {
                    "valve": "out",
                    "input_pos": "out",
                    "output_pos": "in",
                    "volume": 0,
                    "capacity": 5000,
                },
            }
        )
        pix = QPixmap(widget.size())
        widget.render(pix)
        self.assertFalse(pix.isNull())

    def test_renders_pump_a_valve_hub_without_direct_taps(self):
        # A distribution-valve pump_a whose reservoirs all route through the
        # multiplexer still draws its own V1 hub (the column is reserved on the
        # valve, not only when it carries direct taps) and must not raise.
        from PyQt6.QtGui import QPixmap
        from PycroFlow.services import SystemService
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        svc = SystemService()
        svc._setup = {
            "setup": "DistribRig",
            "fluid": {
                "pumps": {
                    "pump_a": {
                        "address": 1,
                        "valve_type": "8-5",
                        "input_pos": 1,
                        "output_pos": 8,
                    },
                    "pump_out": {"address": 0, "valve_type": "Y"},
                },
                "multiplexer": {
                    "driver": "hamilton-mvp",
                    "valves": [{"address": 2, "valve_type": "8-5"}],
                },
                "flush_pos": {"inject": 8, "flush": 7},
                # Every reservoir reaches pump_a through the mux (port 1 bridge);
                # none taps pump_a's valve directly.
                "reservoirs": [
                    {"id": 1, "valve_pos": {2: 8, 1: 1}},
                    {"id": 2, "valve_pos": {2: 7, 1: 1}},
                ],
            },
        }
        topo = svc.fluid_topology()
        # The distribution valve is present even though it has no direct taps.
        self.assertIsNotNone(topo["pump_a_direct"])
        self.assertEqual(topo["pump_a_direct"]["taps"], {})
        widget = FluidSchematic()
        widget.resize(900, 460)
        widget.set_topology(topo)
        widget.set_state(
            {
                "multiplexer": None,
                "valves": {2: 8, 1: 1},
                "pump_a": {"valve": 1, "volume": 0.0, "capacity": 500.0},
                "pump_out": {"valve": "in", "volume": 0.0, "capacity": 5000.0},
            }
        )
        pix = QPixmap(widget.size())
        widget.render(pix)  # exercises the V1 hub paint path
        self.assertFalse(pix.isNull())

    def test_reservoir_labels_render_names_and_dim_unused(self):
        from PyQt6.QtGui import QPixmap
        from PycroFlow.services import SystemService
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        svc = SystemService()
        svc.load_setup("Ibidi")
        widget = FluidSchematic()
        widget.resize(900, 500)
        widget.set_topology(svc.fluid_topology())
        labels = {
            rid: {"name": None, "used": False, "used_vol": 0, "total_vol": 0}
            for rid in range(1, 25)
        }
        labels[1] = {
            "name": "Imager 1",
            "used": True,
            "used_vol": 0,
            "total_vol": 0,
        }
        labels[8] = {
            "name": "Buffer",
            "used": True,
            "used_vol": 150,
            "total_vol": 600,
        }
        widget.set_reservoir_labels(labels)
        # Stored and used in the hover tooltip (name + unused note + volume).
        self.assertEqual(widget._res_labels[8]["name"], "Buffer")
        widget._update_hover_tooltip(8)
        self.assertIn("Buffer", widget.toolTip())
        self.assertIn("150 µl used", widget.toolTip())
        self.assertIn("600 µl needed", widget.toolTip())
        widget._update_hover_tooltip(2)
        self.assertIn("not used", widget.toolTip())
        # Rendering with labels + volume bars must not raise.
        widget.render(QPixmap(widget.size()))

    def test_renders_mvp_valve_topology(self):
        from PyQt6.QtGui import QPixmap
        from PycroFlow.services import SystemService
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        svc = SystemService()
        svc.load_setup("Mercury")
        widget = FluidSchematic()
        widget.resize(1000, 560)
        widget.set_topology(svc.fluid_topology())
        # Valve 3 at its bridge port (1), valve 5 at port 8 -> reservoir 21.
        widget.set_state(
            {
                "multiplexer": None,
                "valves": {3: 1, 5: 8, 1: "in"},
                "pump_a": {"valve": "in", "volume": 100, "capacity": 500},
                "pump_out": {"valve": "out", "volume": 0, "capacity": 5000},
            }
        )
        widget.set_reservoir_labels(
            {
                1: {
                    "name": "Buffer",
                    "used": True,
                    "used_vol": 200,
                    "total_vol": 800,
                },
                21: {
                    "name": "Imager 8",
                    "used": True,
                    "used_vol": 0,
                    "total_vol": 703,
                },
            }
        )
        # Reservoir 21 is the fully-routed reservoir (its whole path matches).
        routes = widget._routes()
        self.assertEqual(widget._active_reservoir(routes, {3: 1, 5: 8}), 21)
        # Painting lays out the reservoir boxes (hit-test rects) and must not
        # raise; the box for reservoir 21 is then present for hover/click.
        widget.render(QPixmap(widget.size()))
        self.assertIn(21, widget._res_rects)
        widget._update_hover_tooltip(21)
        self.assertIn("valve 3 → port 1", widget.toolTip())
        self.assertIn("valve 5 → port 8", widget.toolTip())

    def test_highlight_reservoir_marks_its_full_route(self):
        from PycroFlow.services import SystemService
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        svc = SystemService()
        svc.load_setup("Ibidi")
        widget = FluidSchematic()
        widget.set_topology(svc.fluid_topology())
        # No selection -> nothing highlighted.
        self.assertEqual(widget._active_highlight(), (None, set()))
        # Selecting a reservoir highlights every channel on its route.
        widget.highlight_reservoir(8)
        rid, channels = widget._active_highlight()
        self.assertEqual(rid, 8)
        self.assertEqual(channels, {1, 6, 12, 8})
        # A transient hover overrides the persistent selection.
        widget._hover_res = 23
        rid, channels = widget._active_highlight()
        self.assertEqual(rid, 23)
        self.assertEqual(channels, {1, 6, 7, 12, 13, 18, 24, 23})
        # Clearing the selection (hover gone) highlights nothing.
        widget._hover_res = None
        widget.highlight_reservoir(None)
        self.assertEqual(widget._active_highlight(), (None, set()))

    def test_hovering_a_port_highlights_and_emits(self):
        from PyQt6.QtGui import QPixmap, QMouseEvent
        from PyQt6.QtCore import QEvent, Qt
        from PycroFlow.services import SystemService
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        svc = SystemService()
        svc.load_setup("Ibidi")
        widget = FluidSchematic()
        widget.resize(1000, 560)
        widget.set_topology(svc.fluid_topology())
        widget.render(QPixmap(widget.size()))  # populates the port hit-boxes

        hovered = []
        widget.reservoir_hovered.connect(hovered.append)
        pos = widget._port_rects[8].center()
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            pos,
            pos,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        widget.mouseMoveEvent(move)
        self.assertEqual(widget._hover_res, 8)
        self.assertEqual(hovered, [8])
        rid, channels = widget._active_highlight()
        self.assertEqual((rid, channels), (8, {1, 6, 12, 8}))
        # Leaving the widget clears the transient highlight.
        widget.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertIsNone(widget._hover_res)
        self.assertEqual(hovered, [8, None])

    def test_clicking_a_port_or_pump_emits_toggle_signals(self):
        from PyQt6.QtGui import QPixmap, QMouseEvent
        from PyQt6.QtCore import QEvent, Qt
        from PycroFlow.services import SystemService
        from PycroFlow.gui.widgets.fluid_schematic import FluidSchematic

        svc = SystemService()
        svc.load_setup("Ibidi")
        widget = FluidSchematic()
        widget.resize(1000, 560)
        widget.set_topology(svc.fluid_topology())
        widget.render(QPixmap(widget.size()))  # populates the hit-boxes

        channels, pumps = [], []
        widget.channel_clicked.connect(channels.append)
        widget.pump_clicked.connect(pumps.append)

        def click(pos):
            widget.mousePressEvent(
                QMouseEvent(
                    QEvent.Type.MouseButtonPress,
                    pos,
                    pos,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
            )

        click(widget._port_rects[8].center())
        click(widget._pump_rects["pump_a"].center())
        click(widget._pump_rects["pump_out"].center())
        self.assertEqual(channels, [8])
        self.assertEqual(pumps, ["pump_a", "pump_out"])


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestFluidTabSchematic(unittest.TestCase):
    """The Fluid tab embeds the schematic and polls live state."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_tab_reloads_topology_and_pushes_state_on_refresh(self):
        from PycroFlow.services import SystemService
        from PycroFlow.gui.tabs.fluid_tab import FluidTab

        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        tab = FluidTab(svc)
        # Topology is rebuilt from the setup on refresh.
        tab.refresh()
        self.assertIsNotNone(tab.schematic._topo)
        self.assertEqual(tab.schematic._topo["multiplexer"]["channels"], 24)
        # A live connection makes the polled snapshot flow to the widget.
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1", 2: "R2"},
                    "special_names": {},
                },
            }
        )
        svc.set_valves(2)
        tab._refresh_schematic_state()
        opened = [
            i + 1
            for i, v in enumerate(tab.schematic._state["multiplexer"]["open"])
            if v
        ]
        self.assertEqual(opened, [2])

    def test_reservoir_dropdown_drives_schematic_highlight(self):
        from PycroFlow.services import SystemService
        from PycroFlow.gui.tabs.fluid_tab import FluidTab

        svc = SystemService()
        svc.load_setup("Ibidi")
        tab = FluidTab(svc)
        tab.refresh()
        # Pick a reservoir in the manual "Set valves" dropdown; the schematic
        # highlights that reservoir's route.
        index = tab.valve_res.findData(8)
        self.assertGreaterEqual(index, 0)
        tab.valve_res.setCurrentIndex(index)
        rid, channels = tab.schematic._active_highlight()
        self.assertEqual(rid, 8)
        self.assertEqual(channels, {1, 6, 12, 8})

    def test_schematic_clicks_toggle_hardware_and_respect_run_lock(self):
        from PycroFlow.gui.widgets import worker
        from PycroFlow.services import SystemService
        from PycroFlow.gui.tabs.fluid_tab import FluidTab

        worker.set_synchronous(True)
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1", 2: "R2"},
                    "special_names": {},
                },
            }
        )
        tab = FluidTab(svc)
        tab.refresh()
        mux = svc.fluid_system.multiplexer

        # A port click toggles that raw channel through the service.
        self.assertFalse(mux.channel_states[6])
        tab.schematic.channel_clicked.emit(7)
        self.assertTrue(mux.channel_states[6])
        # A pump click flips its syringe valve.
        tab.schematic.pump_clicked.emit("pump_a")
        self.assertEqual(svc.fluid_system.pump_a.valve_pos, "in")

        # While the orchestrator holds the run lock, clicks are ignored.
        tab.set_run_lock(True)
        tab.schematic.channel_clicked.emit(7)
        self.assertTrue(mux.channel_states[6])  # unchanged


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestWebcamsTab(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _tab(self, setup_name="EmulatorCam"):
        from PycroFlow.services import SystemService
        from PycroFlow.gui.tabs.webcams_tab import WebcamsTab

        svc = SystemService()
        svc.load_setup(setup_name)
        # The shipped setup's camera roster is LAB-TUNED (and has drifted
        # before); pin a known three-camera list here so the editor tests
        # stay hermetic w.r.t. config edits.
        svc.setup["monitoring"]["cameras"] = [
            {"role": "reservoir", "device": 0, "width": 320, "height": 240},
            {"role": "pump", "device": 1, "width": 320, "height": 240},
            {"role": "sample", "device": 2, "width": 320, "height": 240},
        ]
        self._changed = 0

        def on_changed():
            self._changed += 1

        return WebcamsTab(svc, on_config_changed=on_changed), svc

    def test_replay_frame_display_and_mode(self):
        import numpy as np

        tab, _ = self._tab()
        # Entering replay mode stops any preview and labels the pane.
        tab.set_replay_mode(True)
        # Pushing a recorded composite frame renders without error and sets a
        # pixmap on the preview label.
        frame = np.full((8, 8, 3), 128, dtype=np.uint8)
        tab.show_replay_frame(frame)
        self.assertFalse(tab.preview_label.pixmap().isNull())
        # A missing frame is a no-op (holds the last shown frame).
        tab.show_replay_frame(None)
        self.assertFalse(tab.preview_label.pixmap().isNull())

    def test_rows_apply_and_empty_setup(self):
        tab, svc = self._tab()
        self.assertEqual(len(tab._rows), 3)  # EmulatorCam has 3 cameras
        tab._rows[1]["device"].setValue(5)
        tab._apply()
        self.assertEqual(svc.setup["monitoring"]["cameras"][1]["device"], 5)
        self.assertGreaterEqual(self._changed, 1)
        # A setup with no monitoring block -> editor with zero camera rows.
        svc.load_setup("Emulator")
        tab.refresh()
        self.assertEqual(len(tab._rows), 0)

    def test_rebuild_does_not_orphan_widgets(self):
        from PyQt6.QtWidgets import QPushButton

        tab, _ = self._tab()
        before = len(tab.findChildren(QPushButton))
        for _ in range(4):
            tab.refresh()
            self.app.processEvents()  # flush deleteLater of the old content
        self.assertEqual(len(tab.findChildren(QPushButton)), before)

    def test_add_and_remove_camera(self):
        tab, svc = self._tab()
        self.assertEqual(len(tab._rows), 3)
        tab._add_camera_row()  # -> 4
        tab._rows[-1]["role"].setCurrentText("sample")
        tab._rows[-1]["device"].setValue(7)
        self.assertEqual(len(tab._rows), 4)
        tab._remove_camera_row(tab._rows[0])  # -> 3
        self.assertEqual(len(tab._rows), 3)
        tab._apply()
        cams = svc.setup["monitoring"]["cameras"]
        self.assertEqual(len(cams), 3)
        self.assertEqual(cams[-1]["device"], 7)

    def test_output_path_applies_and_clears(self):
        tab, svc = self._tab()
        tab._output_edit.setText("/data/mycam")
        tab._apply()
        self.assertEqual(svc.setup["monitoring"]["output_dir"], "/data/mycam")
        # Blank -> the key is dropped (falls back to the experiment folder).
        tab._output_edit.setText("")
        tab._apply()
        self.assertNotIn("output_dir", svc.setup["monitoring"])

    def test_exposure_fields_apply_and_omit_when_blank(self):
        tab, svc = self._tab()
        tab._rows[0]["exposure"].setText("-6")
        tab._rows[0]["auto_exposure"].setText("0.25")
        tab._rows[0]["fourcc"].setText("mjpg")
        tab._apply()
        cams = svc.setup["monitoring"]["cameras"]
        self.assertEqual(cams[0]["exposure"], -6.0)
        self.assertEqual(cams[0]["auto_exposure"], 0.25)
        self.assertEqual(cams[0]["fourcc"], "MJPG")  # upper-cased
        # A row left blank emits no capture knobs (keeps the YAML minimal).
        self.assertNotIn("exposure", cams[1])
        self.assertNotIn("auto_exposure", cams[1])
        self.assertNotIn("fourcc", cams[1])

    def test_exposure_seeds_from_block_and_feeds_preview(self):
        from PycroFlow.services import SystemService
        from PycroFlow.gui.tabs.webcams_tab import WebcamsTab

        svc = SystemService()
        svc.load_setup("EmulatorCam")
        svc.setup["monitoring"]["cameras"] = [
            {
                "role": "reservoir",
                "device": 0,
                "width": 320,
                "height": 240,
                "exposure": -5,
                "auto_exposure": 0.75,
                "fourcc": "mjpg",  # lower-case in YAML -> shown upper-cased
            },
        ]
        tab = WebcamsTab(svc)
        self.assertEqual(tab._rows[0]["exposure"].text(), "-5")
        self.assertEqual(tab._rows[0]["auto_exposure"].text(), "0.75")
        self.assertEqual(tab._rows[0]["fourcc"].text(), "MJPG")  # seeded upper
        # _current_cameras is what the preview opens the camera with.
        cam = tab._current_cameras()[0]
        self.assertEqual(cam.exposure, -5.0)
        self.assertEqual(cam.auto_exposure, 0.75)
        self.assertEqual(cam.fourcc, "MJPG")

    def test_exposure_validator_uses_c_locale(self):
        from PyQt6.QtCore import QLocale

        tab, _ = self._tab()
        # C locale so the field accepts '.' decimals matching float() parsing
        # (a system-locale validator would accept '-6,5' which _parse_float
        # silently drops -- relevant on a German/French-locale rig).
        self.assertEqual(
            tab._rows[0]["exposure"].validator().locale(), QLocale.c()
        )
        self.assertEqual(
            tab._rows[0]["auto_exposure"].validator().locale(), QLocale.c()
        )

    def test_emulated_preview_yields_a_frame(self):
        import time

        tab, _ = self._tab()
        received = []
        tab.start_preview()
        tab._worker.frame_ready.connect(lambda img: received.append(img))
        t0 = time.time()
        while not received and time.time() - t0 < 5:
            self.app.processEvents()
            time.sleep(0.02)
        tab.stop_preview()
        self.assertTrue(received, "no preview frame from the emulator source")
        self.assertGreater(received[0].width(), 0)

    def test_run_lock_disables_and_stops(self):
        tab, _ = self._tab()
        tab.start_preview()
        tab.set_run_lock(True)
        self.assertIsNone(tab._worker)  # preview stopped
        self.assertFalse(tab.apply_btn.isEnabled())
        self.assertFalse(tab._rows[0]["device"].isEnabled())

    def test_live_view_shows_published_frame(self):
        import tempfile

        import numpy as np

        from PycroFlow.monitoring.capture_service import _write_ppm_atomic

        tab, _ = self._tab()
        ppm = os.path.join(tempfile.mkdtemp(), "live.ppm")
        _write_ppm_atomic(ppm, np.full((20, 30, 3), (0, 128, 255), np.uint8))
        tab.set_run_lock(True, live_path=ppm)
        self.assertIsNotNone(tab._live_timer)  # live polling started
        tab._poll_live()  # tick once
        self.assertIsNotNone(tab.preview_label.pixmap())
        self.assertFalse(tab.preview_label.pixmap().isNull())
        tab.set_run_lock(False)
        self.assertIsNone(tab._live_timer)  # stopped on unlock

    def test_live_view_resolves_path_provider_lazily(self):
        # Reproduces the spawn-vs-lock race: the provider returns None at lock
        # time (capture not spawned yet), then the real path a moment later.
        import tempfile

        import numpy as np

        from PycroFlow.monitoring.capture_service import _write_ppm_atomic

        tab, _ = self._tab()
        ppm = os.path.join(tempfile.mkdtemp(), "live.ppm")
        box = {"path": None}  # provider starts empty (not spawned)
        tab.set_run_lock(True, live_path=lambda: box["path"])
        self.assertIsNotNone(tab._live_timer)  # polling despite no path yet
        tab._poll_live()  # no path -> stays on the waiting message, no crash
        # Capture "spawns": path + file appear; the next poll shows the frame.
        _write_ppm_atomic(ppm, np.full((10, 16, 3), (10, 200, 30), np.uint8))
        box["path"] = ppm
        tab._poll_live()
        self.assertIsNotNone(tab.preview_label.pixmap())
        self.assertFalse(tab.preview_label.pixmap().isNull())
        tab.set_run_lock(False)

    def test_save_writes_block_to_yaml(self):
        import tempfile
        import unittest.mock as mock

        import yaml as _yaml
        from PyQt6.QtWidgets import QMessageBox

        tab, svc = self._tab()
        tab._rows[0]["device"].setValue(4)
        tab._output_edit.setText("/data/mycam")
        # Editing a built-in forks an editable copy into the user setups dir
        # (never the read-only / MEIPASS-wiped bundled package dir). Isolate
        # that dir to a tempdir and assert the edit lands at user_setup_path,
        # leaving the shipped built-in untouched.
        udir = tempfile.mkdtemp()
        with (
            mock.patch.dict(os.environ, {"PYCROFLOW_SETUPS_DIR": udir}),
            mock.patch.object(
                QMessageBox,
                "question",
                return_value=QMessageBox.StandardButton.Yes,
            ),
        ):
            tab._save()
            dest = configs.user_setup_path("EmulatorCam")
        self.assertEqual(os.path.dirname(dest), udir)
        with open(dest) as f:
            written = _yaml.safe_load(f)
        self.assertEqual(written["monitoring"]["cameras"][0]["device"], 4)
        self.assertEqual(written["monitoring"]["output_dir"], "/data/mycam")
        # The shipped built-in is left as-is (fork-on-write, not in-place) —
        # read the package file directly so a user-dir shadow can't mask it.
        with open(configs._SETUP_DIR / "EmulatorCam.yaml") as f:
            shipped = _yaml.safe_load(f)
        self.assertEqual(shipped["monitoring"]["cameras"][0]["device"], 0)


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestCleaningDialog(unittest.TestCase):
    """The clean-tubings options dialog: defaults, per-reservoir pump-out
    modes, and the OK-enabled validity rule."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def _plan():
        return {
            "reservoirs": [
                {
                    "id": 1,
                    "name": "R1",
                    "used": True,
                    "injected": 120.0,
                    "dead_vol": 10.0,
                },
                {
                    "id": 2,
                    "name": "R2",
                    "used": False,
                    "injected": 0.0,
                    "dead_vol": 10.0,
                },
            ],
            "cleaning_rounds": [{"entry": "h2o", "id": 9, "name": "h2o"}],
            "default_pre_empty": 50.0,
            "default_load": 200.0,
        }

    def _dialog(self):
        from PycroFlow.gui.widgets.clean_dialog import CleaningDialog

        return CleaningDialog(self._plan())

    def test_wash_buffer_makes_default_view_actionable(self):
        # With no dedicated cleaning rounds, the wash buffer is offered and
        # checked by default, so Default mode (0 pre-empty) is runnable without
        # switching to Custom — the start-of-experiment rinse case.
        from PyQt6.QtWidgets import QDialogButtonBox
        from PycroFlow.gui.widgets.clean_dialog import CleaningDialog

        plan = self._plan()
        plan["cleaning_rounds"] = []
        plan["wash_buffer"] = {"entry": 6, "id": 6, "name": "PBS"}
        plan["default_pre_empty"] = 0.0
        dlg = CleaningDialog(plan, require_confirm=False)
        ok = dlg._buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.assertTrue(ok.isEnabled())  # runnable in the DEFAULT view
        sel = dlg.selections()
        self.assertEqual(sel["cleaning_reservoirs"], [6])  # rinse with PBS
        self.assertEqual(sel["pre_empty_volumes"], {1: 0.0})  # no retract
        # It opens at a usable size, not the tiny table size-hint.
        self.assertGreaterEqual(dlg.size().width(), 700)

    def test_wash_buffer_offered_but_unchecked_when_rounds_exist(self):
        # When cleaning rounds ARE configured, the wash buffer is still offered
        # but not checked by default (don't change configured behaviour).
        from PycroFlow.gui.widgets.clean_dialog import CleaningDialog

        plan = self._plan()  # has an h2o cleaning round
        plan["wash_buffer"] = {"entry": 6, "id": 6, "name": "PBS"}
        dlg = CleaningDialog(plan, require_confirm=False)
        checked = dlg.selections()["cleaning_reservoirs"]
        self.assertIn("h2o", checked)
        self.assertNotIn(6, checked)

    def test_defaults_check_used_reservoirs_only(self):
        sel = self._dialog().selections()
        # Only the run-used reservoir is pre-checked; cleaning liquids are all
        # on; default mode uses the design's pre-empty volume.
        self.assertEqual(sel["res_to_clean"], [1])
        self.assertEqual(sel["cleaning_reservoirs"], ["h2o"])
        self.assertEqual(sel["pre_empty_volumes"], {1: 50.0})

    def test_calculated_mode_is_loaded_minus_injected(self):
        dlg = self._dialog()
        dlg._rows[0]["mode"].setCurrentText("Calculated")  # prefills load=200
        self.assertEqual(dlg.selections()["pre_empty_volumes"], {1: 80.0})

    def test_custom_mode_uses_entered_value(self):
        dlg = self._dialog()
        dlg._rows[0]["mode"].setCurrentText("Custom")
        dlg._rows[0]["spin"].setValue(42)
        self.assertEqual(dlg.selections()["pre_empty_volumes"][1], 42.0)

    def test_ok_disabled_when_nothing_selected(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QDialogButtonBox

        dlg = self._dialog()
        dlg._rows[0]["check"].setCheckState(Qt.CheckState.Unchecked)
        ok = dlg._buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(ok.isEnabled())

    def test_can_check_an_unused_reservoir(self):
        from PyQt6.QtCore import Qt

        dlg = self._dialog()
        dlg._rows[1]["check"].setCheckState(Qt.CheckState.Checked)
        self.assertEqual(sorted(dlg.selections()["res_to_clean"]), [1, 2])

    def test_all_checked_when_run_marks_nothing_used(self):
        from PycroFlow.gui.widgets.clean_dialog import CleaningDialog

        plan = self._plan()
        for res in plan["reservoirs"]:
            res["used"] = False
        dlg = CleaningDialog(plan)
        self.assertEqual(sorted(dlg.selections()["res_to_clean"]), [1, 2])

    def test_ok_disabled_when_all_liquids_unchecked(self):
        from PyQt6.QtWidgets import QDialogButtonBox

        # Liquids are configured, so a clean must use at least one — a
        # pre-empty-only run would clean nothing. Deselecting every liquid
        # disables OK even though a reservoir and pump-out are set.
        dlg = self._dialog()
        dlg._rows[0]["mode"].setCurrentText("Custom")
        dlg._rows[0]["spin"].setValue(50)
        for cb, _ in dlg._liquid_boxes:
            cb.setChecked(False)
        ok = dlg._buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(ok.isEnabled())

    def test_pre_empty_only_allowed_without_cleaning_liquids(self):
        from PyQt6.QtWidgets import QDialogButtonBox
        from PycroFlow.gui.widgets.clean_dialog import CleaningDialog

        # With no cleaning liquids configured at all, a pre-empty-only run is
        # the only possible action, so a non-zero pump-out stays valid.
        plan = self._plan()
        plan["cleaning_rounds"] = []
        plan["default_pre_empty"] = 50.0
        dlg = CleaningDialog(plan)
        ok = dlg._buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.assertTrue(ok.isEnabled())
        sel = dlg.selections()
        self.assertEqual(sel["cleaning_reservoirs"], [])
        self.assertEqual(sel["pre_empty_volumes"], {1: 50.0})


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestGotoMajorStep(unittest.TestCase):
    """The Run Sequence tab's Go-to combo centres on round starts."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _tab(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.LOADED
        svc.experiment_design = {}
        # Initial-imager exchange: round 1 (img-0) is pre-loaded (no fluid
        # injection, washed AFTER imaging); round 2 (img-1) injects its imager
        # before imaging. Mirrors the real builder's signal tags.
        svc.protocol = {
            "fluid": {
                "protocol_entries": [
                    {
                        "$type": "wait for signal",
                        "target": "img",
                        "value": "done imaging round img-0",
                    },
                    {"$type": "inject", "reservoir_id": 3, "volume": 10},
                    {"$type": "signal", "value": "done flushing img-0"},
                    {"$type": "inject", "reservoir_id": 1, "volume": 10},
                    {"$type": "signal", "value": "done flushing img-1"},
                ]
            },
            "img": {
                "protocol_entries": [
                    {
                        "$type": "acquire",
                        "frames": 1,
                        "t_exp": 1,
                        "message": "round_img-0-A",
                    },
                    {"$type": "signal", "value": "done imaging round img-0"},
                    {
                        "$type": "acquire",
                        "frames": 1,
                        "t_exp": 1,
                        "message": "round_img-1-B",
                    },
                ]
            },
            "illu": {"protocol_entries": []},
        }
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        return tab

    def test_combo_lists_rounds_plus_start(self):
        tab = self._tab()
        items = [
            tab.goto_combo.itemText(i) for i in range(tab.goto_combo.count())
        ]
        self.assertEqual(items[0], "Start of run")
        self.assertEqual(len(items), 3)  # start + 2 rounds
        self.assertIn("Round 1", items[1])
        self.assertIn("Round 2", items[2])
        self.assertTrue(tab.goto_combo.isEnabled())

    def test_combo_labels_initial_imager_round(self):
        """When the design declares a pre-loaded initial imager, the first
        round is labelled "Initial imager round" and the exchange rounds
        number from 1 — only the labels change, not the round indices."""
        tab = self._tab()
        tab._service.experiment_design = {
            "fluid": {"settings": {"experiment": {"initial_imager": "A"}}}
        }
        tab._populate_steps()
        items = [
            tab.goto_combo.itemText(i) for i in range(tab.goto_combo.count())
        ]
        self.assertEqual(items[0], "Start of run")
        self.assertTrue(items[1].startswith("Initial imager round"))
        self.assertTrue(items[2].startswith("Round 1"))
        # Round indices (combo item data) are unchanged — labels only.
        self.assertEqual(tab.goto_combo.itemData(1), 0)
        self.assertEqual(tab.goto_combo.itemData(2), 1)

    def test_selecting_round_centres_on_imager_injection(self):
        """Round N lands on its imager INJECTION (fluid) / imaging prep (img),
        NOT the previous round's trailing wash."""
        tab = self._tab()
        self.assertEqual(tab.goto_combo.itemData(2), 1)  # "Round 2"
        tab.goto_combo.setCurrentIndex(2)
        tab._on_goto_selected(2)
        # Round 2's imager injection is fluid[3] (the inject before
        # "done flushing img-1"), NOT fluid[1] (the wash after round 1).
        self.assertEqual(tab.step_lists["fluid"].currentRow(), 3)
        self.assertEqual(tab.step_lists["img"].currentRow(), 2)

    def test_round_1_initial_imager_stays_at_run_top(self):
        """Round 1 with a pre-loaded initial imager has no injection before
        imaging, so fluid stays at the run start (step 0)."""
        tab = self._tab()
        tab.goto_combo.setCurrentIndex(1)  # "Round 1"
        tab._on_goto_selected(1)
        self.assertEqual(tab.step_lists["fluid"].currentRow(), 0)
        self.assertEqual(tab.step_lists["img"].currentRow(), 0)

    def test_goto_updates_the_parameter_box(self):
        """Jumping via the dropdown refreshes the param box (the list signals
        are blocked, so it must be refreshed explicitly)."""
        tab = self._tab()
        tab.goto_combo.setCurrentIndex(2)  # "Round 2"
        tab._on_goto_selected(2)
        # Anchored on the img round-2 acquire (row 2).
        self.assertEqual(tab._current_sys, "img")
        self.assertEqual(tab._current_row, 2)
        self.assertIn("Imaging", tab.step_param_label.text())
        self.assertGreater(tab.step_table.rowCount(), 0)

    def test_clicking_already_current_row_updates_param_box(self):
        """Clicking a row that is already current in another list still
        switches the param box to it (itemClicked, not currentRowChanged)."""
        tab = self._tab()
        # Select fluid row 3 -> cross-highlight positions img at its
        # concurrent row; the param box shows fluid.
        tab._on_step_selected("fluid", 3)
        self.assertEqual(tab._current_sys, "fluid")
        # Now the operator clicks img's currently-selected row: itemClicked
        # fires even though img's current row did not change, so the box must
        # switch to img.
        img = tab.step_lists["img"]
        row = max(img.currentRow(), 0)
        tab._on_step_selected("img", row)
        self.assertEqual(tab._current_sys, "img")
        self.assertEqual(tab._current_row, row)
        self.assertIn("Imaging", tab.step_param_label.text())

    def test_combo_disabled_without_rounds(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.LOADED
        svc.experiment_design = {}
        svc.protocol = {
            "fluid": {"protocol_entries": []},
            "img": {"protocol_entries": []},
            "illu": {"protocol_entries": []},
        }
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._populate_steps()
        self.assertEqual(tab.goto_combo.count(), 1)  # just "Start of run"
        self.assertFalse(tab.goto_combo.isEnabled())

    def test_include_wash_vs_injection_only_targets(self):
        """Wash-inclusive start lands fluid at the round-block boundary (which
        lumps in the previous imager's wash-out); injection-only lands at the
        imager injection, skipping that wash."""
        tab = self._tab()
        inj = tab._goto_targets(1)  # injection-only (default)
        wash = tab._goto_targets(1, include_wash=True)
        self.assertLess(wash["fluid"], inj["fluid"])
        self.assertEqual(wash["fluid"], tab._round_block_starts(1)["fluid"])
        # The skipped-wash summary names the wash inject that injection-only
        # would skip (reservoir 3 in this fixture).
        self.assertIn("reservoir 3", tab._round_wash_summary(1))

    def test_start_at_round_wash_option_launches_wash_targets(self):
        """Picking the 'with wash-out' entry starts the run at the
        wash-inclusive targets (so the previous imager is washed out)."""
        from unittest.mock import patch
        from PycroFlow.gui.tabs import experiment_tab as et

        tab = self._tab()
        wash_label = "Round 2: img-1-B — with wash-out of previous imager"
        expected = tab._goto_targets(1, include_wash=True)
        with (
            patch.object(
                et.QInputDialog, "getItem", return_value=(wash_label, True)
            ),
            patch.object(
                et.QMessageBox,
                "warning",
                return_value=et.QMessageBox.StandardButton.Yes,
            ),
        ):
            tab._on_start_at_round()
        tab._service.start.assert_called_once_with(system_steps=expected)


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestRunErrorSurfacing(unittest.TestCase):
    """A run aborted on a step error surfaces loudly + non-blocking."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_errored_finish_aborts_and_shows_error(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        # The service centralizes the terminal decision; a fatal error ->
        # ABORTED. The tab only adds the loud surfacing.
        svc.finalize_if_done.return_value = ExperimentState.ABORTED
        svc.error_message.return_value = "ibidi valve write timeout"
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._check_finished()  # must NOT block (no modal dialog)
        svc.finalize_if_done.assert_called_once()
        self.assertIn("aborted", tab.state_label.text().lower())
        self.assertIn("ibidi valve write timeout", tab.log_view.toPlainText())

    def test_clean_finish_still_ends_normally(self):
        from unittest.mock import MagicMock
        from PycroFlow.services import ExperimentState
        from PycroFlow.gui.tabs.experiment_tab import ExperimentTab

        svc = MagicMock(name="service")
        svc.state = ExperimentState.RUNNING
        # A clean completion -> FINISHED; the tab must not paint the error
        # label or log an abort.
        svc.finalize_if_done.return_value = ExperimentState.FINISHED
        tab = ExperimentTab(svc, MagicMock(name="bridge"))
        tab._check_finished()
        svc.finalize_if_done.assert_called_once()
        self.assertNotIn("aborted", tab.state_label.text().lower())


class TestDoctorTab(unittest.TestCase):
    """The Doctor tab renders DiagnosticsService results grouped + coloured."""

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    class _Dev:
        def get_status(self):
            return "ok"

    class _Fluid:
        multiplexer = None
        valve_a = {}

        def __init__(self):
            self.pump_a = TestDoctorTab._Dev()
            self.pump_out = TestDoctorTab._Dev()

    class _Sys:
        def __init__(self, fluid):
            self.fluid_system = fluid
            self.imaging_system = None
            self.illumination_system = None

        def connection_states(self):
            return {
                "fluid": self.fluid_system is not None,
                "imaging": False,
                "illumination": False,
            }

        def setup_name(self):
            return "Emulator"

        def is_emulated(self):
            return True

        def laser_options(self):
            return []

    def test_run_populates_tree_and_summary(self):
        import os
        from unittest.mock import patch
        from PycroFlow.gui.widgets import worker
        from PycroFlow.gui.tabs.doctor_tab import DoctorTab

        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PAINT_REGISTRY_URL", "PAINT_REGISTRY_TOKEN")
        }
        worker.set_synchronous(True)
        try:
            with patch.dict(os.environ, env, clear=True):
                tab = DoctorTab(self._Sys(self._Fluid()), None)
                tab.run_diagnostics()
        finally:
            worker.set_synchronous(False)

        # Category parents with child rows, and a counted summary.
        self.assertGreater(tab.tree.topLevelItemCount(), 0)
        total_children = sum(
            tab.tree.topLevelItem(i).childCount()
            for i in range(tab.tree.topLevelItemCount())
        )
        self.assertGreater(total_children, 0)
        self.assertIn("ok", tab.summary_label.text())
        self.assertTrue(tab.run_btn.isEnabled())

    def test_refresh_is_noop(self):
        from PycroFlow.gui.tabs.doctor_tab import DoctorTab

        tab = DoctorTab(self._Sys(None), None)
        tab.refresh()  # must not raise or trigger I/O


class _FakeImagingSvc:
    """Minimal SystemService surface for the Imaging tab live readout."""

    def __init__(self, state=None, connected=True):
        self.imaging_system = object() if connected else None
        self._state = state or {}
        self.allow_hardware_calls = []
        self.engaged = False
        self.offset_set = None

    def imaging_live_state(self, allow_hardware=True):
        self.allow_hardware_calls.append(allow_hardware)
        return self._state

    def imaging_engage_pfs(self):
        self.engaged = True

    def imaging_set_pfs_offset(self, offset):
        self.offset_set = offset


@unittest.skipUnless(_HAVE_PYQT6, "PyQt6 not installed")
class TestImagingTab(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PycroFlow.gui.widgets import worker

        worker.set_synchronous(True)

    def tearDown(self):
        from PycroFlow.gui.widgets import worker

        worker.set_synchronous(False)

    def _tab(self, **kw):
        from PycroFlow.gui.tabs.imaging_tab import ImagingTab

        return ImagingTab(**kw)

    def test_apply_state_renders_focus_fields(self):
        svc = _FakeImagingSvc()
        tab = self._tab(system_service=svc)
        tab._apply_state(
            {
                "pfs_status": "Locked in Focus",
                "pfs_state": "On",
                "pfs_offset": 12.0,
                "zdrive": 100.5,
                "xy": (1.0, 2.0),
                "exposure": 100.0,
                "acquiring": False,
            }
        )
        self.assertIn("Locked in Focus", tab.pfs_label.text())
        self.assertIn("12.00", tab.offset_label.text())
        self.assertIn("100.50", tab.zdrive_label.text())
        self.assertIn("1.0, 2.0", tab.xy_label.text())
        self.assertIn("100.00", tab.exposure_label.text())
        self.assertEqual(tab.acq_label.text(), "idle")

    def test_run_start_baseline_and_delta_shown(self):
        # The run-start snapshot + the live delta make drift from Live obvious.
        svc = _FakeImagingSvc()
        tab = self._tab(system_service=svc)
        tab._apply_state(
            {
                "zdrive": 100.5,
                "pfs_offset": 12.0,
                "xy": (1.0, 2.0),
                "acquiring": False,
                "run_start": {
                    "zdrive": 100.0,
                    "pfs_offset": 11.5,
                    "xy": (1.0, 2.0),
                    "pfs_status": "Locked in Focus",
                },
            }
        )
        self.assertIn("start 100.00", tab.zdrive_label.text())
        self.assertIn("Δ+0.50", tab.zdrive_label.text())
        self.assertIn("start 11.50", tab.offset_label.text())
        self.assertIn("z-drive 100.00", tab.runstart_label.text())

    def test_pfs_colour_uses_shared_backend_classification(self):
        # "Within Range" / "Out of Range" are backend statuses the tab's old
        # private set didn't know; via the shared pfs_status module they now
        # colour correctly (green / red), never silently amber.
        svc = _FakeImagingSvc()
        tab = self._tab(system_service=svc)
        tab._apply_state({"pfs_status": "Within Range", "acquiring": False})
        self.assertIn("2e7d32", tab.pfs_label.styleSheet())  # green
        tab._apply_state({"pfs_status": "Out of Range", "acquiring": False})
        self.assertIn("c62828", tab.pfs_label.styleSheet())  # red

    def test_drift_window_combo_sets_plot_window(self):
        svc = _FakeImagingSvc()
        tab = self._tab(system_service=svc)
        tab.window_combo.setCurrentIndex(0)  # 1 min
        self.assertEqual(tab.zdrive_spark._window_s, 60)
        self.assertEqual(tab.offset_spark._window_s, 60)
        tab.window_combo.setCurrentIndex(3)  # All
        self.assertIsNone(tab.zdrive_spark._window_s)

    def test_drift_plot_paints_across_edge_cases(self):
        from PyQt6.QtGui import QPixmap
        from PycroFlow.gui.widgets.sparkline import DriftPlot

        p = DriftPlot()
        p.resize(200, 80)
        p.render(QPixmap(p.size()))  # empty -> "collecting…"
        p.push(1.0, 0.0)
        p.render(QPixmap(p.size()))  # single point
        p.push(1.0, 1.0)
        p.push(1.0, 2.0)
        p.render(QPixmap(p.size()))  # flat line (span == 0)
        p.push(2.0, 3.0)
        p.push(3.5, 4.0)
        p.render(QPixmap(p.size()))  # varied -> gridlines + polyline

    def test_drift_plot_window_filters_by_time(self):
        from PycroFlow.gui.widgets.sparkline import DriftPlot

        p = DriftPlot()
        for i in range(10):
            p.push(float(i), float(i))  # value=i at t=i (0..9)
        p.set_window(3)  # last 3 s → t >= 6
        visible, t_now = p._visible()
        self.assertEqual(t_now, 9.0)
        self.assertTrue(all(t >= 6.0 for t, _ in visible))
        p.set_window(None)  # all
        self.assertEqual(len(p._visible()[0]), 10)

    def test_acquiring_label_shows_frame_count(self):
        svc = _FakeImagingSvc()
        tab = self._tab(system_service=svc)
        tab._apply_state(
            {"acquiring": True, "curr_frame": 5, "curr_n_frames": 10}
        )
        self.assertIn("5/10", tab.acq_label.text())

    def test_poll_reads_cached_during_a_run(self):
        # While a run owns the Core, the tab must NOT read hardware directly.
        svc = _FakeImagingSvc(state={"acquiring": True})
        tab = self._tab(system_service=svc, run_active=lambda: True)
        tab._poll()
        self.assertEqual(svc.allow_hardware_calls[-1], False)

    def test_poll_reads_hardware_when_idle(self):
        svc = _FakeImagingSvc(state={"acquiring": False})
        tab = self._tab(system_service=svc, run_active=lambda: False)
        tab._poll()
        self.assertEqual(svc.allow_hardware_calls[-1], True)

    def test_manual_controls_disabled_when_disconnected(self):
        tab = self._tab(system_service=_FakeImagingSvc(connected=False))
        self.assertFalse(tab.engage_btn.isEnabled())
        self.assertFalse(tab.set_offset_btn.isEnabled())

    def test_manual_controls_disabled_during_run(self):
        tab = self._tab(
            system_service=_FakeImagingSvc(), run_active=lambda: True
        )
        self.assertFalse(tab.engage_btn.isEnabled())

    def test_engage_and_set_offset_delegate_and_refresh(self):
        svc = _FakeImagingSvc()
        tab = self._tab(system_service=svc)
        tab._on_engage_clicked()
        self.assertTrue(svc.engaged)
        # The done-callback re-polls, so the display is refreshed afterwards.
        self.assertGreater(len(svc.allow_hardware_calls), 0)
        before = len(svc.allow_hardware_calls)
        tab.offset_spin.setValue(42.0)
        tab._on_set_offset_clicked()
        self.assertEqual(svc.offset_set, 42.0)
        self.assertGreater(len(svc.allow_hardware_calls), before)
