"""Additional coverage for the services layer (lifecycle, manual control,
MM Core ownership) beyond the happy paths in test_stage3_services."""

import os
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

from PycroFlow.services import (
    ExperimentService,
    ExperimentState,
    SystemService,
    mm_core,
)
from PycroFlow.services import get_core, get_studio, reset_core

# ---------------------------------------------------------------------------
# ExperimentService lifecycle
# ---------------------------------------------------------------------------

_MINIMAL = {"fluid": {"protocol_entries": []}}


def _loaded_service_with_mock_orchestrator():
    svc = ExperimentService()
    svc.load_protocol(_MINIMAL)  # builds a real (unstarted) orchestrator
    svc._orchestrator = MagicMock(name="orchestrator")  # swap in a stub
    return svc


class ImagingSaveDirAtRunStartTest(unittest.TestCase):
    """The imaging run folder is resolved from the LIVE design at run start."""

    def _service(self, img):
        svc = ExperimentService(imaging_system=img)
        svc.load_protocol({"img": {"protocol_entries": []}})
        svc._orchestrator = MagicMock(name="orchestrator")
        svc._live = MagicMock(name="live")  # isolate from live-analysis wiring
        return svc

    def test_start_resolves_imaging_savedir_from_live_design(self):
        img = MagicMock(name="imaging")
        svc = self._service(img)
        svc._experiment_design = {
            "save_dir": "/data/run7",
            "base_name": "exp",
        }
        svc.start()
        img.prepare_savedir.assert_called_once_with("/data/run7", "exp")

    def test_start_skips_stub_imaging_without_prepare_savedir(self):
        class _Stub:  # emulated/stub imaging system: no prepare_savedir
            def _assign_protocol(self, _p):
                pass

        svc = self._service(_Stub())
        svc._experiment_design = {"save_dir": "/x", "base_name": "y"}
        svc.start()  # must not raise
        self.assertEqual(svc.state, ExperimentState.RUNNING)


class ExperimentLifecycleTest(unittest.TestCase):
    def test_start_from_loaded_runs(self):
        svc = _loaded_service_with_mock_orchestrator()
        svc.start()
        self.assertEqual(svc.state, ExperimentState.RUNNING)
        svc._orchestrator.start_orchestration.assert_called_once()
        svc._orchestrator.start_protocol.assert_called_once()

    def test_start_forwards_system_steps(self):
        svc = _loaded_service_with_mock_orchestrator()
        svc.start(system_steps={"fluid": 3})
        svc._orchestrator.start_protocol.assert_called_once_with({"fluid": 3})

    def test_pause_resume_transitions(self):
        svc = _loaded_service_with_mock_orchestrator()
        svc.start()
        svc.pause()
        self.assertEqual(svc.state, ExperimentState.PAUSED)
        svc._orchestrator.pause_protocol.assert_called_once()
        svc.resume()
        self.assertEqual(svc.state, ExperimentState.RUNNING)
        svc._orchestrator.resume_protocol.assert_called_once()

    def test_abort_transitions(self):
        svc = _loaded_service_with_mock_orchestrator()
        svc.start()
        svc.abort()
        self.assertEqual(svc.state, ExperimentState.ABORTED)
        svc._orchestrator.abort_protocol.assert_called_once()

    def test_end_transitions(self):
        svc = _loaded_service_with_mock_orchestrator()
        svc.start()
        svc.end()
        self.assertEqual(svc.state, ExperimentState.FINISHED)
        svc._orchestrator.end_orchestration.assert_called_once()

    def test_end_without_orchestrator_noop(self):
        ExperimentService().end()  # must not raise

    def test_start_after_finished_rebuilds_and_runs(self):
        # A finished run can be relaunched: start() rebuilds a fresh
        # orchestrator (old handler threads have exited) and runs again.
        svc = _loaded_service_with_mock_orchestrator()
        svc.start()
        svc.end()
        self.assertEqual(svc.state, ExperimentState.FINISHED)
        with patch.object(svc, "_build_orchestrator") as build:
            svc.start()
        build.assert_called_once()
        self.assertEqual(svc.state, ExperimentState.RUNNING)

    def test_clear_protocol_resets_to_idle(self):
        svc = _loaded_service_with_mock_orchestrator()
        self.assertEqual(svc.state, ExperimentState.LOADED)
        svc.clear_protocol()
        self.assertEqual(svc.state, ExperimentState.IDLE)
        self.assertIsNone(svc.protocol)
        self.assertIsNone(svc._orchestrator)

    def test_clear_protocol_refused_while_active(self):
        svc = _loaded_service_with_mock_orchestrator()
        svc.start()
        self.assertEqual(svc.state, ExperimentState.RUNNING)
        with self.assertRaises(RuntimeError):
            svc.clear_protocol()
        self.assertIsNotNone(svc.protocol)

    def test_clear_design_forgets_design_only(self):
        svc = _loaded_service_with_mock_orchestrator()
        svc._experiment_design = {"base_name": "x"}
        svc.clear_design()
        self.assertIsNone(svc.experiment_design)
        # The loaded run sequence is untouched.
        self.assertIsNotNone(svc.protocol)

    def test_start_after_aborted_rebuilds_and_runs(self):
        svc = _loaded_service_with_mock_orchestrator()
        svc.start()
        svc.abort()
        self.assertEqual(svc.state, ExperimentState.ABORTED)
        with patch.object(svc, "_build_orchestrator") as build:
            svc.start()
        build.assert_called_once()
        self.assertEqual(svc.state, ExperimentState.RUNNING)

    def test_is_finished_delegates(self):
        svc = _loaded_service_with_mock_orchestrator()
        svc._orchestrator.poll_protocol_finished.return_value = True
        self.assertTrue(svc.is_finished())

    def test_is_finished_false_without_orchestrator(self):
        self.assertFalse(ExperimentService().is_finished())

    def test_start_without_protocol_raises(self):
        with self.assertRaises(RuntimeError):
            ExperimentService().start()

    def test_pause_without_protocol_raises(self):
        with self.assertRaises(RuntimeError):
            ExperimentService().pause()

    def test_load_from_yaml(self):
        svc = ExperimentService()
        fd, path = tempfile.mkstemp(suffix=".yaml")
        try:
            with os.fdopen(fd, "w") as f:
                f.write("fluid:\n  protocol_entries: []\n")
            svc.load_protocol_from_yaml(path)
        finally:
            os.unlink(path)
        self.assertEqual(svc.state, ExperimentState.LOADED)
        self.assertEqual(svc.protocol, {"fluid": {"protocol_entries": []}})


# ---------------------------------------------------------------------------
# SystemService manual control
# ---------------------------------------------------------------------------


class SystemServiceTest(unittest.TestCase):
    def test_fluid_commands_delegate(self):
        fluid = MagicMock()
        svc = SystemService(fluid_system=fluid)
        svc.fill_tubings()
        svc.clean_tubings()
        svc.deliver_fluid(2, 150)
        fluid.fill_tubings.assert_called_once()
        # Bare clean passes only confirm=False (design defaults otherwise).
        fluid.clean_tubings.assert_called_once_with(confirm=False)
        fluid.deliver_fluid.assert_called_once_with(2, 150)

    def test_clean_tubings_forwards_overrides(self):
        fluid = MagicMock()
        svc = SystemService(fluid_system=fluid)
        svc.clean_tubings(
            res_to_clean=[1, 2],
            cleaning_reservoirs=[9],
            pre_empty_volumes={1: 50},
        )
        fluid.clean_tubings.assert_called_once_with(
            confirm=False,
            res_to_clean=[1, 2],
            cleaning_reservoirs=[9],
            max_reservoir_vol={1: 50},
        )

    def test_cleaning_plan_structures_reservoirs_and_rounds(self):
        class _FakeFluid:
            cleaning_config = {
                "cleaning_rounds": ["h2o"],
                "pre_empty_volume": 50,
                "default_reservoir_load": 200,
            }
            cleaning_reservoirs = []
            special_names = {"h2o": 9, "flushbuffer_a": 8}
            _reservoir_names = {1: "R1-imager", 2: "R2-imager"}
            reservoir_totals = {1: 120.0}
            reservoir_a = {1: None, 2: None, 9: None}

            def _resolve_cleaning_reservoir_ids(self, rounds):
                return [
                    self.special_names.get(r, r) if isinstance(r, str) else r
                    for r in rounds
                ]

            def _calc_vol_to_inlet(self, rid):
                return 10.0 * rid

        svc = SystemService(fluid_system=_FakeFluid())
        plan = svc.cleaning_plan()
        self.assertEqual(plan["default_pre_empty"], 50)
        self.assertEqual(plan["default_load"], 200)
        # Cleaning tank (9) is excluded from the reservoirs to clean.
        by_id = {r["id"]: r for r in plan["reservoirs"]}
        self.assertEqual(set(by_id), {1, 2})
        self.assertTrue(by_id[1]["used"])
        self.assertEqual(by_id[1]["injected"], 120.0)
        self.assertEqual(by_id[1]["name"], "R1-imager")
        self.assertEqual(by_id[1]["dead_vol"], 10.0)
        self.assertFalse(by_id[2]["used"])
        self.assertEqual(
            plan["cleaning_rounds"],
            [{"entry": "h2o", "id": 9, "name": "h2o"}],
        )

    def test_clean_tubings_forwards_progress(self):
        fluid = MagicMock()
        svc = SystemService(fluid_system=fluid)
        cb = lambda *_: None  # noqa: E731
        svc.clean_tubings(progress=cb)
        fluid.clean_tubings.assert_called_once_with(confirm=False, progress=cb)

    def test_cleaning_plan_offers_wired_wash_buffer(self):
        # The setup's flush/wash buffer (flushbuffer_a) is offered as an
        # always-available rinse liquid when it is wired and not already a
        # cleaning tank — so a plain rinse is possible with no cleaning rounds.
        # reservoir_a is a real ReservoirDict (as on a connected rig): it has
        # no __contains__, so cleaning_plan must test membership via keys().
        from PycroFlow.hamilton_components import Reservoir, ReservoirDict

        res = ReservoirDict()
        res.add(Reservoir(1, {}))
        res.add(Reservoir(8, {}))

        class _FakeFluid:
            cleaning_config = {}
            cleaning_reservoirs = []
            special_names = {"flushbuffer_a": 8}
            _reservoir_names = {8: "PBS"}
            reservoir_totals = {}
            reservoir_a = res

            def _resolve_cleaning_reservoir_ids(self, rounds):
                return [r for r in rounds if isinstance(r, int)]

            def _calc_vol_to_inlet(self, rid):
                return 10.0

        plan = SystemService(fluid_system=_FakeFluid()).cleaning_plan()
        self.assertEqual(
            plan["wash_buffer"], {"entry": 8, "id": 8, "name": "PBS"}
        )
        # No dedicated cleaning rounds here.
        self.assertEqual(plan["cleaning_rounds"], [])

    def test_cleaning_plan_none_without_fluid(self):
        self.assertIsNone(SystemService().cleaning_plan())

    def test_cleaning_plan_handles_dict_cleaning_reservoirs(self):
        # A raw legacy config may carry cleaning_reservoirs as a {pos: entry}
        # dict (no cleaning block); cleaning_plan must read its values, not
        # its keys, when resolving the cleaning tanks.
        class _FakeFluid:
            cleaning_config = {}
            cleaning_reservoirs = {0: "h2o"}
            special_names = {"h2o": 9}
            _reservoir_names = {1: "R1"}
            reservoir_totals = {}
            reservoir_a = {1: None, 9: None}

            def _resolve_cleaning_reservoir_ids(self, rounds):
                return [
                    self.special_names.get(r, r) if isinstance(r, str) else r
                    for r in rounds
                ]

            def _calc_vol_to_inlet(self, rid):
                return 5.0

        plan = SystemService(fluid_system=_FakeFluid()).cleaning_plan()
        # Tank 9 (resolved from the dict's "h2o" value) is excluded; only the
        # real reservoir 1 is offered.
        self.assertEqual([r["id"] for r in plan["reservoirs"]], [1])
        self.assertEqual(
            plan["cleaning_rounds"],
            [{"entry": "h2o", "id": 9, "name": "h2o"}],
        )

    def test_illumination_commands_delegate(self):
        illu = MagicMock()
        svc = SystemService(illumination_system=illu)
        svc.set_laser(561)
        svc.set_laser_enabled(561, enabled=False)
        svc.set_sample_power(40, warmup_delay=0)
        illu.set_laser.assert_called_once_with(561)
        illu.set_laser_enabled.assert_called_once_with(561, enabled=False)
        illu.set_sample_power.assert_called_once_with(40, 0)

    def test_illumination_require_raises_when_absent(self):
        with self.assertRaises(RuntimeError):
            SystemService().set_laser(488)

    def test_close_imaging_calls_close(self):
        imaging = MagicMock()
        svc = SystemService(imaging_system=imaging)
        svc.close_imaging()
        imaging.close.assert_called_once()

    def test_close_imaging_noop_without_system(self):
        SystemService().close_imaging()  # must not raise

    def test_stop_all_moves_swallows_errors(self):
        fluid = MagicMock()
        fluid.stop_all_moves.side_effect = RuntimeError("boom")
        # Should log and not propagate.
        SystemService(fluid_system=fluid).stop_all_moves()

    def test_manual_pump_no_pump_method(self):
        # fluid_system without a _pump attribute.
        fluid = types.SimpleNamespace(pump_a=object())
        svc = SystemService(fluid_system=fluid)
        with self.assertRaises(RuntimeError):
            svc.manual_pump("pump_a")

    def test_manual_pump_unknown_pump(self):
        # has _pump but no such pump attribute.
        fluid = types.SimpleNamespace(_pump=lambda *a, **k: "ok")
        svc = SystemService(fluid_system=fluid)
        with self.assertRaises(KeyError):
            svc.manual_pump("pump_zzz")

    def test_close_is_idempotent_and_calls_through(self):
        fluid = MagicMock()
        imaging = MagicMock()
        svc = SystemService(fluid_system=fluid, imaging_system=imaging)
        svc.close()
        fluid.stop_all_moves.assert_called_once()
        imaging.close.assert_called_once()


# ---------------------------------------------------------------------------
# mm_core ownership
# ---------------------------------------------------------------------------


class MmCoreTest(unittest.TestCase):
    def setUp(self):
        reset_core()

    def tearDown(self):
        reset_core()

    def test_get_studio_caches(self):
        with patch(
            "pycromanager.Studio", return_value=MagicMock(name="Studio")
        ) as studio_cls:
            a = get_studio()
            b = get_studio()
        self.assertIs(a, b)
        studio_cls.assert_called_once()
        self.assertTrue(mm_core.is_initialized())

    def test_reset_core_clears_cache(self):
        with patch("pycromanager.Core", return_value=MagicMock()):
            get_core()
        self.assertTrue(mm_core.is_initialized())
        reset_core()
        self.assertFalse(mm_core.is_initialized())

    def test_share_with_monet_sets_pycrocore(self):
        # monet is mocked at import; share_with_monet should assign our Core
        # onto monet.beampath.pycrocore.
        import monet.beampath as mbp

        with patch("pycromanager.Core", return_value=MagicMock(name="Core")):
            mm_core.share_with_monet()
            self.assertIs(mbp.pycrocore, get_core())


if __name__ == "__main__":
    unittest.main()
