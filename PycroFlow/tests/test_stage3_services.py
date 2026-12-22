"""Tests for the Stage-3 HAL + services layer."""

import unittest
from unittest.mock import MagicMock, patch

from PycroFlow.hal import Pump, Valve, SpillSensor
from PycroFlow.services import (
    ExperimentService,
    ExperimentState,
    SystemService,
    get_core,
    reset_core,
)
from PycroFlow.services import mm_core


def _fake_monet(configs):
    """Patch ``sys.modules['monet']`` with a stub exposing ``CONFIGS``.

    The real monet (if installed at all) knows nothing of this repo's setup
    names, so the illumination tests supply their own config registry.
    """
    import sys
    import types

    fake = types.ModuleType("monet")
    fake.CONFIGS = configs
    return patch.dict(sys.modules, {"monet": fake})


class TestHALAbcsRegisterConcrete(unittest.TestCase):

    def test_hamilton_pump_is_hal_pump(self):
        from PycroFlow.hamilton_components import Pump as HamiltonPump

        self.assertTrue(issubclass(HamiltonPump, Pump))

    def test_hamilton_valve_is_hal_valve(self):
        from PycroFlow.hamilton_components import Valve as HamiltonValve

        self.assertTrue(issubclass(HamiltonValve, Valve))

    def test_arduino_sensor_is_hal_spill_sensor(self):
        from PycroFlow.spill_sensor_arduino import ArduinoSensorInterface

        self.assertTrue(issubclass(ArduinoSensorInterface, SpillSensor))


class TestMmCore(unittest.TestCase):

    def setUp(self):
        # Each test starts with a clean cache.
        reset_core()

    def tearDown(self):
        reset_core()

    def test_lazy_init(self):
        self.assertFalse(mm_core.is_initialized())

    def test_get_core_caches(self):
        # When real pycromanager is installed it tries an actual connection;
        # patch the Core constructor so the test is portable.
        with patch(
            "pycromanager.Core", return_value=MagicMock(name="Core")
        ) as core_cls:
            a = get_core()
            b = get_core()
        self.assertIs(a, b)
        self.assertTrue(mm_core.is_initialized())
        core_cls.assert_called_once()


class TestExperimentService(unittest.TestCase):

    def test_initial_state_is_idle(self):
        svc = ExperimentService()
        self.assertEqual(svc.state, ExperimentState.IDLE)
        self.assertIsNone(svc.orchestrator)
        self.assertIsNone(svc.protocol)

    def test_load_protocol_transitions_to_loaded(self):
        from PycroFlow.examples.demo_protocols import protocol

        svc = ExperimentService()
        svc.load_protocol(protocol)
        self.assertEqual(svc.state, ExperimentState.LOADED)
        self.assertIsNotNone(svc.orchestrator)
        self.assertIs(svc.protocol, protocol)

    def test_state_observer_fires(self):
        from PycroFlow.examples.demo_protocols import protocol

        svc = ExperimentService()
        transitions = []
        svc.add_state_observer(lambda o, n: transitions.append((o, n)))
        svc.load_protocol(protocol)
        self.assertEqual(
            transitions,
            [
                (ExperimentState.IDLE, ExperimentState.LOADED),
            ],
        )

    def test_reload_while_loaded_renotifies_observers(self):
        # Regression: a re-translate/re-load over an already-loaded protocol is
        # LOADED -> LOADED; observers (the Run Sequence view) must still fire so
        # the displayed steps refresh instead of going stale.
        from PycroFlow.examples.demo_protocols import protocol

        svc = ExperimentService()
        svc.load_protocol(protocol)
        self.assertEqual(svc.state, ExperimentState.LOADED)
        transitions = []
        svc.add_state_observer(lambda o, n: transitions.append((o, n)))
        svc.load_protocol(dict(protocol))
        self.assertEqual(
            transitions,
            [(ExperimentState.LOADED, ExperimentState.LOADED)],
        )

    def test_log_observer_fires(self):
        from PycroFlow.examples.demo_protocols import protocol

        svc = ExperimentService()
        lines = []
        svc.add_log_observer(lambda msg: lines.append(msg))
        svc.load_protocol(protocol)
        self.assertEqual(len(lines), 1)
        self.assertIn("loaded", lines[0])

    def test_observer_exception_does_not_break_service(self):
        from PycroFlow.examples.demo_protocols import protocol

        svc = ExperimentService()
        svc.add_state_observer(
            lambda o, n: (_ for _ in ()).throw(RuntimeError("boom"))
        )
        # Must not raise.
        svc.load_protocol(protocol)
        self.assertEqual(svc.state, ExperimentState.LOADED)

    def test_load_protocol_while_running_rejects(self):
        from PycroFlow.examples.demo_protocols import protocol

        svc = ExperimentService()
        svc.load_protocol(protocol)
        # Hand-walk into a forbidden state to verify the guard.
        svc._set_state(ExperimentState.RUNNING)
        with self.assertRaises(RuntimeError):
            svc.load_protocol(protocol)

    def test_abort_idempotent_without_orchestrator(self):
        # abort() with no protocol loaded must not raise.
        ExperimentService().abort()

    def _running_svc_with_mock_orch(self):
        svc = ExperimentService()
        svc._orchestrator = MagicMock(name="orch")
        svc._live = MagicMock(name="live")
        svc._set_state(ExperimentState.RUNNING)
        return svc

    def test_finalize_if_done_errored_aborts(self):
        # A fatal step error -> ABORTED, driven by the service so every
        # frontend transitions identically (through observers).
        svc = self._running_svc_with_mock_orch()
        svc._orchestrator.poll_protocol_finished.return_value = True
        svc._orchestrator.poll_protocol_errored.return_value = True
        self.assertIs(svc.finalize_if_done(), ExperimentState.ABORTED)
        self.assertIs(svc.state, ExperimentState.ABORTED)

    def test_finalize_if_done_clean_finish_ends(self):
        svc = self._running_svc_with_mock_orch()
        svc._orchestrator.poll_protocol_finished.return_value = True
        svc._orchestrator.poll_protocol_errored.return_value = False
        self.assertIs(svc.finalize_if_done(), ExperimentState.FINISHED)
        self.assertIs(svc.state, ExperimentState.FINISHED)

    def test_finalize_if_done_still_running_is_noop(self):
        svc = self._running_svc_with_mock_orch()
        svc._orchestrator.poll_protocol_finished.return_value = False
        self.assertIsNone(svc.finalize_if_done())
        self.assertIs(svc.state, ExperimentState.RUNNING)

    def test_finalize_if_done_noop_when_not_running(self):
        svc = ExperimentService()
        svc._orchestrator = MagicMock(name="orch")
        svc._orchestrator.poll_protocol_finished.return_value = True
        # Not in RUNNING (e.g. already FINISHED/IDLE) -> no transition.
        self.assertIsNone(svc.finalize_if_done())

    def test_attach_systems_sets_refs(self):
        svc = ExperimentService()
        f, i, lum = object(), object(), object()
        svc.attach_systems(
            fluid_system=f, imaging_system=i, illumination_system=lum
        )
        self.assertIs(svc._fluid_system, f)
        self.assertIs(svc._imaging_system, i)
        self.assertIs(svc._illumination_system, lum)

    def test_attach_systems_feeds_orchestrator(self):
        from PycroFlow.examples.demo_protocols import protocol

        svc = ExperimentService()
        fluid = MagicMock(name="fluid_system")
        svc.attach_systems(fluid_system=fluid)
        svc.load_protocol(protocol)
        self.assertIs(svc.orchestrator.fluid_system, fluid)

    def test_attach_systems_rejected_while_active(self):
        svc = ExperimentService()
        svc._set_state(ExperimentState.RUNNING)
        with self.assertRaises(RuntimeError):
            svc.attach_systems()

    def test_start_rebuilds_with_systems_attached_after_load(self):
        # Regression: connecting hardware AFTER load/translate must still
        # feed the orchestrator — start() rebuilds it. Otherwise handlers
        # see system=None and the protocol finishes immediately.
        from PycroFlow.examples.demo_protocols import protocol

        svc = ExperimentService()
        svc.load_protocol(protocol)
        self.assertIsNone(svc.orchestrator.fluid_system)
        fluid = MagicMock(name="fluid")
        svc.attach_systems(fluid_system=fluid)
        with (
            patch(
                "PycroFlow.orchestration.core.ProtocolOrchestrator."
                "start_orchestration"
            ),
            patch(
                "PycroFlow.orchestration.core.ProtocolOrchestrator."
                "start_protocol"
            ),
        ):
            svc.start()
        self.assertIs(svc.orchestrator.fluid_system, fluid)
        self.assertEqual(svc.state, ExperimentState.RUNNING)

    def test_modified_flag_set_and_reset(self):
        proto = {
            "fluid": {
                "protocol_entries": [
                    {"$type": "inject", "reservoir_id": 1, "volume": 10}
                ]
            }
        }
        svc = ExperimentService()
        svc.load_protocol(proto)
        self.assertFalse(svc.protocol_modified)
        svc.mark_protocol_modified()
        self.assertTrue(svc.protocol_modified)
        # Reloading a protocol resets the flag (pristine again).
        svc.load_protocol(proto)
        self.assertFalse(svc.protocol_modified)

    def test_start_blocks_modified_hanging_sequence(self):
        proto = {
            "img": {
                "protocol_entries": [
                    {
                        "$type": "wait for signal",
                        "target": "fluid",
                        "value": "nobody-emits-this",
                    }
                ]
            }
        }
        svc = ExperimentService()
        svc.load_protocol(proto)
        svc.mark_protocol_modified()
        with self.assertRaises(RuntimeError) as ctx:
            svc.start()
        self.assertIn("hang", str(ctx.exception).lower())

    def test_start_gate_skips_unmodified_sequence(self):
        # The same hanging protocol, NOT hand-edited, is not blocked by the
        # gate (un-edited runs keep their existing behavior).
        proto = {
            "img": {
                "protocol_entries": [
                    {
                        "$type": "wait for signal",
                        "target": "fluid",
                        "value": "nobody-emits-this",
                    }
                ]
            }
        }
        svc = ExperimentService()
        svc.load_protocol(proto)
        with (
            patch(
                "PycroFlow.orchestration.core.ProtocolOrchestrator."
                "start_orchestration"
            ),
            patch(
                "PycroFlow.orchestration.core.ProtocolOrchestrator."
                "start_protocol"
            ),
        ):
            svc.start()  # must not raise over the (skipped) runnable gate
        self.assertEqual(svc.state, ExperimentState.RUNNING)


class TestSystemService(unittest.TestCase):

    def test_require_raises_when_subsystem_none(self):
        svc = SystemService()
        with self.assertRaises(RuntimeError):
            svc.fill_tubings()

    def test_stop_all_moves_is_safe_without_fluid(self):
        SystemService().stop_all_moves()

    def test_close_idempotent(self):
        svc = SystemService()
        svc.close()  # nothing to close
        svc.close()  # still nothing — must not raise

    def test_close_disconnects_fluid_architecture(self):
        # close() must release the fluid architecture (which owns the ibidi
        # multiplexer's serial port), not just imaging — otherwise the port is
        # closed only at GC time and can stay held across a PycroFlow restart.
        fluid = MagicMock()
        svc = SystemService(fluid_system=fluid)
        with patch("PycroFlow.hamilton_architecture.disconnect"):
            svc.close()
        fluid.close.assert_called_once()
        self.assertIsNone(svc.fluid_system)

    def test_manual_pump_delegates(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        fluid._pump.return_value = 42
        svc = SystemService(fluid_system=fluid)
        result = svc.manual_pump("pump_a", vol=100)
        self.assertEqual(result, 42)
        fluid._pump.assert_called_once_with(fluid.pump_a, vol=100)

    def test_single_stroke_pickup_does_one_movement(self):
        # One syringe movement only: set the valve, then a single pickup —
        # never a pickup+dispense cycle, and never the _pump round trip.
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        fluid.pump_a.syringe_volume = 500
        svc = SystemService(fluid_system=fluid)
        svc.single_stroke("pump_a", 120.0, action="pickup", port="in")
        fluid.pump_a.set_valve.assert_called_once_with("in")
        fluid.pump_a.pickup.assert_called_once_with(120.0, waitForPump=True)
        fluid.pump_a.dispense.assert_not_called()
        fluid._pump.assert_not_called()

    def test_single_stroke_dispense_passes_velocity(self):
        fluid = MagicMock()
        fluid.pump_out = MagicMock()
        fluid.pump_out.syringe_volume = 500
        svc = SystemService(fluid_system=fluid)
        svc.single_stroke(
            "pump_out", 80.0, action="dispense", port="out", velocity=300
        )
        fluid.pump_out.set_valve.assert_called_once_with("out")
        fluid.pump_out.dispense.assert_called_once_with(
            80.0, 300, waitForPump=True
        )
        fluid.pump_out.pickup.assert_not_called()

    def test_single_stroke_rejects_oversized_volume(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        fluid.pump_a.syringe_volume = 100
        svc = SystemService(fluid_system=fluid)
        with self.assertRaises(ValueError):
            svc.single_stroke("pump_a", 250.0, action="pickup", port="in")
        fluid.pump_a.pickup.assert_not_called()

    def test_single_stroke_rejects_bad_action(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        fluid.pump_a.syringe_volume = 500
        svc = SystemService(fluid_system=fluid)
        with self.assertRaises(ValueError):
            svc.single_stroke("pump_a", 10.0, action="flush", port="in")

    def test_single_stroke_numeric_port_addresses_valve_position(self):
        # A distribution-valve pump: the stroke moves through a numbered port,
        # which is forwarded verbatim to set_valve (not remapped to in/out).
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        fluid.pump_a.syringe_volume = 500
        svc = SystemService(fluid_system=fluid)
        svc.single_stroke("pump_a", 100.0, action="pickup", port=3)
        fluid.pump_a.set_valve.assert_called_once_with(3)

    def test_single_stroke_rejects_bad_port(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        fluid.pump_a.syringe_volume = 500
        svc = SystemService(fluid_system=fluid)
        with self.assertRaises(ValueError):
            svc.single_stroke("pump_a", 10.0, action="pickup", port=9)
        fluid.pump_a.set_valve.assert_not_called()

    def test_set_pump_valve_moves_valve_only(self):
        # Moves the valve with no stroke — exactly one set_valve, no pumping.
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        svc = SystemService(fluid_system=fluid)
        svc.set_pump_valve("pump_a", 5)
        fluid.pump_a.set_valve.assert_called_once_with(5, direction="shortest")
        fluid.pump_a.pickup.assert_not_called()
        fluid.pump_a.dispense.assert_not_called()

    def test_set_pump_valve_forwards_direction(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        svc = SystemService(fluid_system=fluid)
        svc.set_pump_valve("pump_a", 7, direction="cw")
        fluid.pump_a.set_valve.assert_called_once_with(7, direction="cw")

    def test_set_pump_valve_rejects_bad_direction(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        svc = SystemService(fluid_system=fluid)
        with self.assertRaises(ValueError):
            svc.set_pump_valve("pump_a", 7, direction="sideways")
        fluid.pump_a.set_valve.assert_not_called()

    def test_pump_poweron_valve_type_reads_stored_attr(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock(poweron_valve_type="5")
        svc = SystemService(fluid_system=fluid)
        self.assertEqual(svc.pump_poweron_valve_type("pump_a"), "5")

    def test_pump_valve_position_queries_the_pump(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        fluid.pump_a.get_valve_position.return_value = "7"
        svc = SystemService(fluid_system=fluid)
        self.assertEqual(svc.pump_valve_position("pump_a"), "7")

    def test_set_pump_valve_accepts_in_out(self):
        fluid = MagicMock()
        fluid.pump_out = MagicMock()
        svc = SystemService(fluid_system=fluid)
        svc.set_pump_valve("pump_out", "out")
        fluid.pump_out.set_valve.assert_called_once_with(
            "out", direction="shortest"
        )

    def test_set_pump_valve_rejects_bad_position(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        svc = SystemService(fluid_system=fluid)
        with self.assertRaises(ValueError):
            svc.set_pump_valve("pump_a", 0)
        fluid.pump_a.set_valve.assert_not_called()

    def test_set_pump_valve_unknown_pump_raises_keyerror(self):
        fluid = MagicMock(spec=["pump_a"])
        fluid.pump_a = MagicMock()
        svc = SystemService(fluid_system=fluid)
        with self.assertRaises(KeyError):
            svc.set_pump_valve("pump_z", "in")

    def test_pump_a_move_dir_resolves_from_setup(self):
        svc = SystemService()
        svc._setup = {
            "fluid": {
                "pumps": {"pump_a": {"address": 1, "valve_type": "8-5"}},
                "multiplexer": {
                    "driver": "hamilton-mvp",
                    "valves": [{"address": 2, "valve_type": "8-5"}],
                },
                "reservoirs": [
                    {"id": 1, "valve_pos": {1: 7}},  # direct on pump_a port 7
                    {"id": 7, "valve_pos": {2: 8, 1: 1}},  # via the mux
                ],
            }
        }
        # Direct tap -> its pump_a port; mux-routed -> the input side.
        self.assertEqual(svc.pump_a_move_dir(1), 7)
        self.assertEqual(svc.pump_a_move_dir(7), "in")
        # Unknown reservoir -> None (caller leaves the direction alone).
        self.assertIsNone(svc.pump_a_move_dir(99))

    def test_pump_a_move_dir_none_without_setup(self):
        self.assertIsNone(SystemService().pump_a_move_dir(1))

    def test_configured_valve_type_and_distribution(self):
        svc = SystemService()
        svc._setup = {
            "fluid": {
                "pumps": {
                    "pump_a": {"valve_type": "8-5"},
                    "pump_out": {"valve_type": "Y"},
                }
            }
        }
        self.assertEqual(svc.configured_valve_type("pump_a"), "6")
        self.assertEqual(svc.configured_valve_type("pump_out"), "1")
        self.assertTrue(svc.pump_is_distribution_valve("pump_a"))
        self.assertFalse(svc.pump_is_distribution_valve("pump_out"))
        # No setup / unknown pump -> None / False.
        self.assertIsNone(SystemService().configured_valve_type("pump_a"))
        self.assertFalse(SystemService().pump_is_distribution_valve("pump_a"))

    def test_pump_valve_type_queries_the_pump(self):
        fluid = MagicMock()
        fluid.pump_a = MagicMock()
        fluid.pump_a.get_valve_type.return_value = "6"
        svc = SystemService(fluid_system=fluid)
        self.assertEqual(svc.pump_valve_type("pump_a"), "6")
        fluid.pump_a.get_valve_type.assert_called_once_with()

    def test_pump_valve_type_unknown_pump_raises(self):
        fluid = MagicMock(spec=["pump_a"])
        fluid.pump_a = MagicMock()
        svc = SystemService(fluid_system=fluid)
        with self.assertRaises(KeyError):
            svc.pump_valve_type("pump_z")

    def test_fluid_state_snapshot_carries_in_out_pos(self):
        # The schematic needs each pump's configured in/out sides to resolve a
        # swapped input_pos/output_pos when lighting its legs.
        fluid = MagicMock()
        fluid.multiplexer = None
        fluid.valve_a = {}
        fluid.pump_out = None
        fluid.pump_a = MagicMock(
            valve_pos="out",
            input_pos="out",
            output_pos="in",
            target_volume=0,
            syringe_volume=500,
        )
        svc = SystemService(fluid_system=fluid)
        snap = svc.fluid_state()["pump_a"]
        self.assertEqual(snap["valve"], "out")
        self.assertEqual(snap["input_pos"], "out")
        self.assertEqual(snap["output_pos"], "in")

    def test_connection_states(self):
        svc = SystemService()
        self.assertEqual(
            svc.connection_states(),
            {"fluid": False, "imaging": False, "illumination": False},
        )
        svc.imaging_system = object()
        self.assertTrue(svc.connection_states()["imaging"])

    def test_connect_imaging_builds_and_stores(self):
        sentinel = object()
        with patch("PycroFlow.imaging.ImagingSystem", return_value=sentinel):
            svc = SystemService()
            result = svc.connect_imaging({"pfs_pars": {}})
        self.assertIs(result, sentinel)
        self.assertIs(svc.imaging_system, sentinel)

    def test_connect_illumination_builds_and_stores(self):
        sentinel = object()
        svc = SystemService()
        svc.load_setup("Mercury")
        with (
            patch(
                "PycroFlow.illumination.IlluminationSystem",
                return_value=sentinel,
            ),
            _fake_monet({"Mercury": {}}),
        ):
            result = svc.connect_illumination()
        self.assertIs(result, sentinel)
        self.assertIs(svc.illumination_system, sentinel)

    def test_connect_illumination_without_monet_config_raises(self):
        # No setup loaded -> nothing declares a monet config.
        svc = SystemService()
        with self.assertRaises(RuntimeError):
            svc.connect_illumination()

    def test_connect_illumination_unknown_monet_config_raises(self):
        # The setup names a monet config that monet does not know: fail at
        # connect (so the GUI shows "not connected") rather than mid-run.
        svc = SystemService()
        svc.load_setup("Mercury")
        with _fake_monet({"SomeOtherScope": {}}):
            with self.assertRaises(KeyError):
                svc.connect_illumination()
        self.assertIsNone(svc.illumination_system)

    def test_monet_config_may_differ_from_setup_name(self):
        # A fluidics setup (Ibidi) running on another microscope illuminates
        # with THAT microscope's monet config. The exact key is lab-tuned in
        # the shipped YAML (Mercury today, Mercury_nopf tomorrow) — assert
        # the MECHANISM: it differs from the setup's own name and threads
        # through laser_options and connect_illumination unchanged.
        svc = SystemService()
        svc.load_setup("Ibidi")
        self.assertEqual(svc.setup_name(), "Ibidi")
        monet_key = svc.get_monet_setup()
        self.assertNotEqual(monet_key, "Ibidi")
        with _fake_monet({monet_key: {"lasers": {560: {}, 488: {}}}}):
            self.assertEqual(svc.laser_options(), [488, 560])
            with patch("PycroFlow.illumination.IlluminationSystem") as IS:
                svc.connect_illumination()
        IS.assert_called_once_with(setup=monet_key)

    def test_laser_options_from_monet_config(self):
        svc = SystemService()
        svc.load_setup("Mercury")
        with _fake_monet({"Mercury": {"lasers": {640: {}, 488: {}, 561: {}}}}):
            self.assertEqual(svc.laser_options(), [488, 561, 640])

    def test_laser_options_string_keys_become_ints(self):
        # monet config keys may be YAML strings; the design's laser is an int.
        svc = SystemService()
        svc.load_setup("Mercury")
        with _fake_monet({"Mercury": {"lasers": {"640": {}, "488": {}}}}):
            self.assertEqual(svc.laser_options(), [488, 640])

    def test_laser_options_from_single_laser_config(self):
        # A single-laser monet config names its line in index[LASER_TAG]
        # rather than in a 'lasers' mapping.
        svc = SystemService()
        svc.load_setup("Mercury")
        with _fake_monet({"Mercury": {"index": {"wavelength [nm]": 561}}}):
            self.assertEqual(svc.laser_options(), [561])

    def test_laser_options_empty_when_config_names_no_laser(self):
        svc = SystemService()
        svc.load_setup("Mercury")
        with _fake_monet({"Mercury": {"powermeter": {}}}):
            self.assertEqual(svc.laser_options(), [])

    def test_laser_options_empty_without_real_config(self):
        # Emulator has no monet config (and monet may be mocked) -> empty.
        svc = SystemService()
        svc.load_setup("Emulator")
        self.assertEqual(svc.laser_options(), [])
        # No setup at all -> empty too.
        self.assertEqual(SystemService().laser_options(), [])

    def test_connect_illumination_passes_monet_setup(self):
        # The monet config name is taken from the chosen microscope setup.
        svc = SystemService()
        svc.load_setup("Mercury")  # non-emulated -> real illumination path
        with (
            patch("PycroFlow.illumination.IlluminationSystem") as IS,
            _fake_monet({"Mercury": {}}),
        ):
            svc.connect_illumination()
        IS.assert_called_once_with(setup="Mercury")

    def test_describe_route_names_the_valves_and_channels(self):
        # The manual controls show what routing to a reservoir will do.
        svc = SystemService()
        setup = svc.load_setup("IbidiEmulator")
        setup["fluid"]["reservoirs"] = [
            {"id": 8, "valve_pos": {"ibidi": [1, 6, 7, 8], 1: "in"}}
        ]
        text = svc.describe_reservoir_route(8)
        self.assertIn("ibidi multiplexer opens channels 1, 6, 7, 8", text)
        self.assertIn("all others closed", text)  # unlike a rotary valve
        self.assertIn("pump_a", text)
        # Without a fluid system the design cannot be using it.
        self.assertIn("not used by the design", text)

    def test_describe_route_for_hamilton_valves(self):
        svc = SystemService()
        svc.load_setup("Mercury")
        text = svc.describe_reservoir_route(14)
        self.assertIn("MVP valve 3", text)
        self.assertIn("MVP valve 5", text)

    def test_describe_route_unwired_and_no_setup(self):
        svc = SystemService()
        self.assertIn("No setup", svc.describe_reservoir_route(1))
        svc.load_setup("Mercury")
        self.assertIn("not wired", svc.describe_reservoir_route(999))

    def test_reservoir_route_returns_the_valve_map(self):
        svc = SystemService()
        setup = svc.load_setup("IbidiEmulator")
        setup["fluid"]["reservoirs"] = [
            {"id": 3, "valve_pos": {"ibidi": [1, 3], 1: "in"}}
        ]
        self.assertEqual(svc.reservoir_route(3)["ibidi"], [1, 3])
        self.assertEqual(svc.reservoir_route(4), {})

    def test_connect_fluid_requires_setup(self):
        svc = SystemService()
        with self.assertRaises(RuntimeError):
            svc.connect_fluid({"settings": {"reservoir_names": {}}})

    def test_connect_fluid_emulated_builds_legacy(self):
        # The Emulator setup connects the real LegacyArchitecture over the
        # fake serial wire emulator; design parameters are seeded so manual
        # ops work immediately.
        from PycroFlow.fluid.legacy import LegacyArchitecture

        svc = SystemService()
        svc.load_setup("Emulator")
        fluid = {
            "parameters": {"max_velocity": 200, "clean_velocity": 200},
            "settings": {
                "reservoir_names": {1: "R1", 7: "C+"},
                "special_names": {"flushbuffer_a": 7},
            },
        }
        fs = svc.connect_fluid(fluid)
        self.assertIsInstance(fs, LegacyArchitecture)
        self.assertIs(svc.fluid_system, fs)
        self.assertEqual(fs.parameters["max_velocity"], 200)

    def test_connect_fluid_without_design_uses_full_manifold(self):
        # Fluid connects from the setup alone (no experiment design): the full
        # manifold is wired and the setup's fixed special_names apply, so
        # flush/fill/clean work right after connect.
        from PycroFlow.fluid.legacy import LegacyArchitecture

        svc = SystemService()
        svc.load_setup("Emulator")
        fs = svc.connect_fluid()  # no design
        self.assertIsInstance(fs, LegacyArchitecture)
        self.assertEqual(
            sorted(fs.reservoir_a.keys()), sorted(svc.reservoir_ids())
        )
        # Emulator's setup special_names (flushbuffer_a: 7, h2o: 16).
        self.assertEqual(fs.special_names["flushbuffer_a"], 7)
        self.assertEqual(fs.special_names["h2o"], 16)

    def test_apply_fluid_design_overlays_in_place(self):
        # Loading a design onto a connected system applies labels /
        # special_names / parameters in place, with no reconnect (same object).
        svc = SystemService()
        svc.load_setup("Emulator")
        fs = svc.connect_fluid()  # full manifold, setup special_names
        design_fluid = {
            "parameters": {"max_velocity": 321},
            "settings": {
                "reservoir_names": {1: "A1"},
                "special_names": {
                    "flushbuffer_a": 6
                },  # override the setup's 7
            },
        }
        self.assertTrue(svc.apply_fluid_design(design_fluid))
        self.assertIs(svc.fluid_system, fs)  # NOT reconnected
        self.assertEqual(fs.special_names["flushbuffer_a"], 6)  # design wins
        self.assertEqual(fs.special_names["h2o"], 16)  # setup default kept
        self.assertEqual(fs.parameters["max_velocity"], 321)
        # Still the full manifold (design is just an overlay).
        self.assertEqual(
            sorted(fs.reservoir_a.keys()), sorted(svc.reservoir_ids())
        )

    def test_apply_fluid_design_without_params_preserves_live_state(self):
        # An overlay that brings no fluid parameters must NOT reset the
        # system's parameters or wipe its live volume counters.
        svc = SystemService()
        svc.load_setup("Emulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 500},
                "settings": {"reservoir_names": {1: "A1"}},
            }
        )
        fs = svc.fluid_system
        fs.reservoir_totals = {1: 999.0}  # simulate a live plan
        svc.apply_fluid_design({"settings": {"reservoir_names": {2: "B2"}}})
        self.assertEqual(fs.parameters["max_velocity"], 500)  # not reset
        self.assertEqual(fs.reservoir_totals, {1: 999.0})  # counters intact

    def test_load_setup_and_monet_name(self):
        svc = SystemService()
        svc.load_setup("Emulator")
        self.assertTrue(svc.is_emulated())
        self.assertEqual(svc.get_monet_setup(), "Emulator")

    def test_has_multiplexer(self):
        svc = SystemService()
        self.assertFalse(svc.has_multiplexer())  # no setup loaded
        svc.load_setup("IbidiEmulator")
        self.assertTrue(svc.has_multiplexer())
        svc.load_setup("Emulator")
        self.assertFalse(svc.has_multiplexer())

    def test_close_all_valves_closes_every_channel(self):
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1", 2: "R2"},
                    "special_names": {"flushbuffer_a": 7},
                },
            }
        )
        mux = svc.fluid_system.multiplexer
        mux.select([1, 2, 3])
        self.assertTrue(any(mux.channel_states))
        svc.close_all_valves()
        self.assertFalse(any(mux.channel_states))

    def test_close_all_valves_without_multiplexer_raises(self):
        svc = SystemService()
        svc.load_setup("Emulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1"},
                    "special_names": {"flushbuffer_a": 1},
                },
            }
        )
        with self.assertRaises(RuntimeError):
            svc.close_all_valves()

    def test_open_all_valves_opens_every_channel(self):
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1", 2: "R2"},
                    "special_names": {"flushbuffer_a": 7},
                },
            }
        )
        mux = svc.fluid_system.multiplexer
        mux.close_all()
        self.assertFalse(any(mux.channel_states))
        svc.open_all_valves()
        self.assertTrue(all(mux.channel_states))

    def test_open_all_valves_without_multiplexer_raises(self):
        svc = SystemService()
        svc.load_setup("Emulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1"},
                    "special_names": {"flushbuffer_a": 1},
                },
            }
        )
        with self.assertRaises(RuntimeError):
            svc.open_all_valves()

    def test_full_fluid_move_routes_then_injects(self):
        # The manual equivalent of a protocol 'inject': route the valves to the
        # reservoir, then drive pump_a (reservoir -> sample) and pump_out
        # (sample -> waste) together via the architecture's ``_inject``.
        from unittest.mock import MagicMock

        svc = SystemService()
        svc.fluid_system = MagicMock(name="fluid_system")
        svc.set_valves = MagicMock(name="set_valves")
        svc.full_fluid_move(3, 120.0, velocity=200.0, extractionfactor=1.5)
        svc.set_valves.assert_called_once_with(3)
        svc.fluid_system._inject.assert_called_once_with(
            120.0, delay=0, velocity=200.0, extractionfactor=1.5
        )

    def test_full_fluid_move_defaults_optional_kwargs(self):
        # Blank velocity / extraction factor are omitted so ``_inject`` falls
        # back to the design's parameters.
        from unittest.mock import MagicMock

        svc = SystemService()
        svc.fluid_system = MagicMock(name="fluid_system")
        svc.set_valves = MagicMock(name="set_valves")
        svc.full_fluid_move(5, 80.0)
        svc.fluid_system._inject.assert_called_once_with(80.0, delay=0)

    def test_toggle_multiplexer_channel_flips_raw_state(self):
        # A raw manual override: toggling one channel does not disturb others
        # and ignores reservoir routing entirely.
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
        mux = svc.fluid_system.multiplexer
        self.assertFalse(mux.channel_states[4])
        self.assertTrue(svc.toggle_multiplexer_channel(5))  # closed -> open
        self.assertTrue(mux.channel_states[4])
        self.assertFalse(svc.toggle_multiplexer_channel(5))  # open -> closed
        self.assertFalse(mux.channel_states[4])

    def test_toggle_multiplexer_without_mux_raises(self):
        svc = SystemService()
        svc.load_setup("Emulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1"},
                    "special_names": {"flushbuffer_a": 1},
                },
            }
        )
        with self.assertRaises(RuntimeError):
            svc.toggle_multiplexer_channel(1)

    def test_toggle_pump_valve_flips_in_out(self):
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1"},
                    "special_names": {},
                },
            }
        )
        self.assertEqual(svc.toggle_pump_valve("pump_a"), "in")  # None -> in
        self.assertEqual(svc.fluid_system.pump_a.valve_pos, "in")
        self.assertEqual(svc.toggle_pump_valve("pump_a"), "out")
        self.assertEqual(svc.toggle_pump_valve("pump_a"), "in")
        with self.assertRaises(KeyError):
            svc.toggle_pump_valve("pump_nope")

    def test_fluid_topology_reads_grid_and_taps(self):
        # The live-schematic topology is read straight from the setup: the
        # ibidi grid geometry, the pump-wired port, and each port's tap.
        svc = SystemService()
        svc.load_setup("Ibidi")
        topo = svc.fluid_topology()
        mux = topo["multiplexer"]
        self.assertEqual((mux["cols"], mux["rows"]), (6, 4))
        self.assertEqual(mux["channels"], 24)
        self.assertEqual(mux["pump_channel"], 1)
        # R8 is tapped at its leaf channel (last in the route [1, 6, 12, 8]).
        self.assertEqual(mux["ports"][8]["reservoir"], 8)
        # Ports 6/12 are shared bridges on the way to R8..R24.
        self.assertIn(8, mux["ports"][6]["used_by"])
        self.assertIn(8, mux["ports"][12]["used_by"])
        # The (meandered) tubing path to R8 is 1->6->12->8.
        for edge in [(1, 6), (6, 12), (12, 8)]:
            self.assertIn(edge, mux["edges"])
        # Each reservoir's full ordered route is exposed for path highlight.
        self.assertEqual(mux["routes"][8], [1, 6, 12, 8])
        self.assertEqual(mux["routes"][23], [1, 6, 12, 7, 13, 18, 24, 23])
        # The old meander-numbering leftover (a direct 6->7 link) is gone.
        self.assertNotIn((6, 7), mux["edges"])
        self.assertNotIn((7, 6), mux["edges"])
        self.assertTrue(topo["pumps"]["pump_a"])
        self.assertTrue(topo["pumps"]["pump_out"])
        self.assertIsNone(topo["valves"])  # ibidi setup has no rotary valves

    def test_fluid_topology_describes_chained_mvp_valves(self):
        # A Hamilton MVP setup yields a `valves` topology (not `multiplexer`):
        # the root valve taps its own reservoirs and bridges to the next valve.
        svc = SystemService()
        svc.load_setup("Mercury")
        topo = svc.fluid_topology()
        self.assertIsNone(topo["multiplexer"])
        vt = topo["valves"]
        v3, v5 = vt["valves"]
        self.assertEqual((v3["address"], v3["index"], v3["ports"]), (3, 0, 8))
        self.assertEqual((v5["address"], v5["index"], v5["ports"]), (5, 1, 8))
        # V3 ports 2..8 tap reservoirs 1..7; port 1 bridges to valve 5.
        self.assertEqual(v3["taps"][2], 1)
        self.assertEqual(v3["taps"][8], 7)
        self.assertEqual(v3["bridges"], {1: 5})
        # V5 taps reservoirs 14..21 and bridges nowhere (it is the leaf valve).
        self.assertEqual(v5["taps"][8], 21)
        self.assertEqual(v5["bridges"], {})
        # Routes run root -> leaf as (valve, port) pairs.
        self.assertEqual(vt["routes"][1], [(3, 2)])
        self.assertEqual(vt["routes"][21], [(3, 1), (5, 8)])
        # Mercury wires a flush_waste sink (pump_a -> flush_waste).
        self.assertTrue(topo["flush_waste"])

    def test_fluid_topology_pump_a_direct_reservoirs(self):
        # A pump_a with an N-port distribution valve carries reservoirs on its
        # own ports; the topology exposes those taps + the valve's
        # sample/waste/mux ports so the schematic can draw them on the pump.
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
                    {"id": 7, "valve_pos": {2: 2, 1: 5}},
                ],
            },
        }
        topo = svc.fluid_topology()
        d = topo["pump_a_direct"]
        self.assertEqual(d["address"], 1)
        # R1/R2 tap pump_a ports 6/7 directly; R6/R7 go through the MVP, so
        # they are NOT direct taps (only the bridge port 5 is noted).
        self.assertEqual(d["taps"], {6: 1, 7: 2})
        self.assertEqual(d["routes"][1], [(1, 6)])
        self.assertEqual(d["routes"][2], [(1, 7)])
        self.assertNotIn(6, d["routes"])
        self.assertNotIn(7, d["routes"])
        self.assertEqual((d["sample_port"], d["waste_port"]), (4, 3))
        self.assertEqual(d["mux_port"], 5)
        # The MVP routes are gated on pump_a's bridge port (5), so an MVP
        # reservoir only reads as live when pump_a also selects the mux feed —
        # not merely when its own rotary valve is parked (avoids double-light).
        self.assertEqual(topo["valves"]["routes"][6], [(2, 1), (1, 5)])
        self.assertEqual(topo["valves"]["routes"][7], [(2, 2), (1, 5)])

    def test_fluid_topology_pump_a_direct_none_for_y_valve(self):
        # A plain Y-valve pump_a has no direct reservoir ports.
        svc = SystemService()
        svc.load_setup("Mercury")
        self.assertIsNone(svc.fluid_topology()["pump_a_direct"])

    def test_fluid_waste_labels_track_extraction_and_flush(self):
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200, "extractionfactor": 2},
                "settings": {
                    "reservoir_names": {1: "Imager 1"},
                    "special_names": {},
                },
            }
        )
        svc.fluid_system._assign_protocol(
            {
                "parameters": {"max_velocity": 200, "extractionfactor": 2},
                "protocol_entries": [
                    {"$type": "inject", "reservoir_id": 1, "volume": 300},
                    {"$type": "pump_out", "volume": 100},
                ],
            }
        )
        waste = svc.fluid_waste_labels()
        # Extraction waste planned = 2*(300+100) = 800 µl; flush_waste wired.
        self.assertEqual(waste["waste"]["total_vol"], 800.0)
        self.assertEqual(waste["waste"]["used_vol"], 0.0)
        self.assertIn("flush_waste", waste)
        # Recording flush volume backfills its total from the amount received.
        svc.fluid_system._record_waste("flush_waste", 650)
        waste = svc.fluid_waste_labels()
        self.assertEqual(waste["flush_waste"]["used_vol"], 650.0)
        self.assertEqual(waste["flush_waste"]["total_vol"], 650.0)

    def test_fluid_reservoir_labels_names_and_usage(self):
        # After connecting, the labels expose the design's names and mark
        # which setup-wired reservoirs the design actually uses.
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "Imager 1", 3: "Buffer"},
                    "special_names": {},
                },
            }
        )
        labels = svc.fluid_reservoir_labels()
        self.assertEqual(labels[1]["name"], "Imager 1")
        self.assertTrue(labels[1]["used"])
        self.assertEqual(labels[3]["name"], "Buffer")
        self.assertTrue(labels[3]["used"])
        # A wired-but-unused reservoir is present, named None, marked unused.
        self.assertEqual(labels[2]["name"], None)
        self.assertFalse(labels[2]["used"])
        # No protocol assigned yet -> zero planned/used volume.
        self.assertEqual(labels[1]["used_vol"], 0.0)
        self.assertEqual(labels[1]["total_vol"], 0.0)
        # Not connected -> empty (schematic then stays neutral).
        self.assertEqual(SystemService().fluid_reservoir_labels(), {})

    def test_reservoir_labels_track_planned_and_pumped_volume(self):
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "Imager 1", 2: "Buffer"},
                    "special_names": {},
                },
            }
        )
        # Assigning a protocol sets the per-reservoir planned totals.
        svc.fluid_system._assign_protocol(
            {
                "parameters": {"max_velocity": 200},
                "protocol_entries": [
                    {"$type": "inject", "reservoir_id": 1, "volume": 300},
                    {"$type": "inject", "reservoir_id": 1, "volume": 200},
                    {"$type": "inject", "reservoir_id": 2, "volume": 1000},
                ],
            }
        )
        labels = svc.fluid_reservoir_labels()
        self.assertEqual(labels[1]["total_vol"], 500.0)
        self.assertEqual(labels[2]["total_vol"], 1000.0)
        self.assertEqual(labels[1]["used_vol"], 0.0)
        # Recording pumped volume shows up as used.
        svc.fluid_system._record_used(1, 300)
        self.assertEqual(svc.fluid_reservoir_labels()[1]["used_vol"], 300.0)

    def test_toggle_and_labels_survive_reservoir_resync(self):
        # sync_fluid_reservoirs re-applies a changed design live (no serial
        # reconnect) and refreshes the schematic's names/usage.
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {"reservoir_names": {1: "A"}, "special_names": {}},
            }
        )
        self.assertFalse(svc.fluid_reservoir_labels()[2]["used"])
        # Edit the design to add reservoir 2, then re-sync (as Translate does).
        svc.sync_fluid_reservoirs(
            {
                "settings": {
                    "reservoir_names": {1: "A", 2: "B"},
                    "special_names": {},
                }
            }
        )
        labels = svc.fluid_reservoir_labels()
        self.assertTrue(labels[2]["used"])
        self.assertEqual(labels[2]["name"], "B")

    def test_fluid_topology_none_without_setup_and_no_mux(self):
        svc = SystemService()
        self.assertIsNone(svc.fluid_topology())
        svc.load_setup("Mercury")  # Hamilton MVP, no ibidi multiplexer
        topo = svc.fluid_topology()
        self.assertIsNone(topo["multiplexer"])

    def test_fluid_state_reflects_routing_without_serial_poll(self):
        # fluid_state() reads cached driver attributes only (no bus traffic),
        # so it is safe to poll live — here it mirrors a manual route.
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {i: "R%d" % i for i in range(1, 4)},
                    "special_names": {},
                },
            }
        )
        self.assertIsNone(SystemService().fluid_state())  # not connected
        svc.set_valves(3)
        state = svc.fluid_state()
        opened = [
            i + 1 for i, v in enumerate(state["multiplexer"]["open"]) if v
        ]
        self.assertEqual(opened, [3])
        self.assertEqual(state["pump_a"]["valve"], "in")
        self.assertEqual(state["pump_a"]["capacity"], 500.0)
        self.assertIsNotNone(state["pump_out"])

    def test_fill_tubings_without_flushbuffer_skips_final_flush(self):
        # A design that defines no 'flushbuffer_a' must not crash fill: the
        # post-fill flushbuffer step is skipped rather than dead-ending in
        # the tubing lookup for an unrouted 'flushbuffer_a'.
        svc = SystemService()
        svc.load_setup("IbidiEmulator")
        svc.connect_fluid(
            {
                "parameters": {
                    "max_velocity": 200,
                    "clean_velocity": 200,
                    "clean_delay": 0,
                },
                "settings": {
                    "reservoir_names": {1: "R1", 2: "R2"},
                    "special_names": {},
                },
            }
        )
        svc.fill_tubings()  # must not raise


class TestRunSaveDir(unittest.TestCase):
    """_run_save_dir: design wins, else PYCROFLOW_SAVE_DIR, else cwd."""

    def test_precedence(self):
        import os
        from unittest import mock
        from PycroFlow.services.experiment_service import _run_save_dir

        self.assertEqual(_run_save_dir({"save_dir": "/explicit"}), "/explicit")
        with mock.patch.dict(os.environ, {"PYCROFLOW_SAVE_DIR": "/data"}):
            self.assertEqual(_run_save_dir({}), "/data")
            # an explicit design save_dir still wins over the env default
            self.assertEqual(_run_save_dir({"save_dir": "/x"}), "/x")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PYCROFLOW_SAVE_DIR", None)
            self.assertEqual(_run_save_dir({}), ".")  # dev/test unaffected

    def test_default_none_preserves_imaging_config_fallback(self):
        # The imaging prepare_savedir call passes default=None so an unset
        # save_dir stays falsy and prepare_savedir's own config['save_dir']
        # fallback wins — coercing to "." would suppress it (raw data -> cwd).
        import os
        from unittest import mock
        from PycroFlow.services.experiment_service import _run_save_dir

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PYCROFLOW_SAVE_DIR", None)
            self.assertIsNone(_run_save_dir({}, default=None))
            # env default still wins over the None fallback when set
            os.environ["PYCROFLOW_SAVE_DIR"] = "/data"
            self.assertEqual(_run_save_dir({}, default=None), "/data")
        # an explicit design save_dir always wins regardless of default
        self.assertEqual(_run_save_dir({"save_dir": "/x"}, default=None), "/x")


if __name__ == "__main__":
    unittest.main()
