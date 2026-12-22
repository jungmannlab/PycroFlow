"""Tests for hamilton_components: tubing/reservoir data structures (pure
logic) and Pump/Valve driven against the Hamilton serial emulator."""

import threading
import unittest

import PycroFlow.pyHamilton as ham
from PycroFlow.hamilton_components import (
    Reservoir,
    ReservoirDict,
    TubingConfig,
    Pump,
    Valve,
)
from PycroFlow.tests.emulators import patch_serial

# ---------------------------------------------------------------------------
# Pure data structures (no hardware)
# ---------------------------------------------------------------------------


class TubingConfigTest(unittest.TestCase):
    def test_get_returns_entry(self):
        tc = TubingConfig({("R0", "pump_a"): 42})
        self.assertEqual(tc.get("R0", "pump_a"), 42)

    def test_reservoir_to_pump_direct(self):
        tc = TubingConfig({("R2", "pump_a"): 17})
        self.assertEqual(tc.get_reservoir_to_pump(2, "a"), 17)

    def test_reservoir_to_pump_assembled_along_segments(self):
        tc = TubingConfig({("R2", "V0"): 10, ("V0", "pump_a"): 5})
        self.assertEqual(tc.get_reservoir_to_pump(2, "a"), 15)

    def test_reservoir_to_pump_via_special_name(self):
        tc = TubingConfig({("R2", "pump_a"): 8})
        tc.set_special_names({"buffer": 2})
        self.assertEqual(tc.get_reservoir_to_pump("buffer", "a"), 8)

    def test_reservoir_to_closest_valve(self):
        tc = TubingConfig({("R2", "V0"): 11})
        self.assertEqual(tc.get_reservoir_to_closest_valve(2), 11)

    def test_reservoir_to_closest_valve_missing_raises(self):
        tc = TubingConfig({("R2", "sample"): 11})
        with self.assertRaises(KeyError):
            tc.get_reservoir_to_closest_valve(2)

    def test_set_reservoir_to_pump(self):
        tc = TubingConfig({})
        tc.set_reservoir_to_pump(3, "a", 99)
        self.assertEqual(tc.get_reservoir_to_pump(3, "a"), 99)


class ReservoirDictTest(unittest.TestCase):
    def test_add_and_lookup(self):
        rd = ReservoirDict()
        rd.add(Reservoir(0, {0: 3, 1: 2}))
        rd.add(Reservoir(1, {0: 2}))
        self.assertEqual(rd.len, 2)
        self.assertEqual(rd.get_reservoir_nvalves(0), 2)
        self.assertEqual(rd.get_reservoir_nvalves(1), 1)
        self.assertEqual(rd.get_reservoir_valve_positions(0), {0: 3, 1: 2})

    def test_accepts_str_ids(self):
        rd = ReservoirDict()
        rd.add(Reservoir(0, {0: 3}))
        # input functions may pass string ids
        self.assertEqual(rd.get_reservoir_nvalves("0"), 1)

    def test_reservoir_nvalves_property(self):
        self.assertEqual(Reservoir(0, {0: 1, 1: 2, 2: 3}).nvalves, 3)


# ---------------------------------------------------------------------------
# Pump / Valve against the serial emulator
# ---------------------------------------------------------------------------


class HamiltonDeviceTest(unittest.TestCase):
    def setUp(self):
        self.flag = threading.Event()
        self._saved = ham.communication.abort_wait_response_flag
        ham.communication.abort_wait_response_flag = threading.Event()
        self._ctx = patch_serial()
        self.fake = self._ctx.__enter__()
        ham.connect("18", 9600)

    def tearDown(self):
        self._ctx.__exit__(None, None, None)
        ham.communication.abort_wait_response_flag = self._saved

    def _pump(self, output_pos="out"):
        return Pump(
            "2",
            "500u",
            instrument_type="4",
            valve_type="Y",
            output_pos=output_pos,
            input_pos="in",
            waste_pos=1,
            pause_flag=self.flag,
            abort_flag=self.flag,
        )

    def test_construct_with_input_output_position(self):
        # output_pos == 'in' exercises the 'Y' init branch.
        pump = self._pump(output_pos="in")
        self.assertEqual(pump.syringe_volume, 500.0)

    def test_get_status_returns_response(self):
        pump = self._pump()
        self.assertIn("`", pump.get_status())

    def test_distribution_valve_sets_valve_type_at_init(self):
        # An 8-port distribution valve ('8-5' -> type 6) must configure the
        # PSD's port count at init (h2100<type>), else ports beyond the firmware
        # default silently don't move.
        before = len(self.fake.command_log)
        Pump(
            "2",
            "500u",
            instrument_type="4",
            valve_type="8-5",
            output_pos=8,
            input_pos=1,
            pause_flag=self.flag,
            abort_flag=self.flag,
        )
        sent = [msg for _, msg in self.fake.command_log[before:]]
        self.assertTrue(
            any("h21006" in msg for msg in sent),
            "8-port valve did not set valve type 6 at init: {}".format(sent),
        )

    def test_get_valve_type_reports_configured_type(self):
        # An 8-5 pump configures itself at init (setValveType 6); the valve-type
        # query reads that back — the real diagnostic for "ports won't move".
        pump = Pump(
            "2",
            "500u",
            instrument_type="4",
            valve_type="8-5",
            output_pos=8,
            input_pos=1,
            pause_flag=self.flag,
            abort_flag=self.flag,
        )
        self.assertEqual(pump.get_valve_type(), "6")

    def test_set_valve_forced_direction_sends_cw_ccw(self):
        # Forcing a rotation direction emits the clockwise/ccw valve command
        # (h2400 / h2500) instead of shortest-direction (h2600) — the escape
        # hatch for a port the shortest arc can't reach.
        pump = Pump(
            "2",
            "500u",
            instrument_type="4",
            valve_type="8-5",
            output_pos=8,
            input_pos=1,
            pause_flag=self.flag,
            abort_flag=self.flag,
        )
        before = len(self.fake.command_log)
        pump.set_valve(7, direction="cw")
        sent = [msg for _, msg in self.fake.command_log[before:]]
        self.assertTrue(any("h24007" in m for m in sent), sent)
        before = len(self.fake.command_log)
        pump.set_valve(7, direction="ccw")
        sent = [msg for _, msg in self.fake.command_log[before:]]
        self.assertTrue(any("h25007" in m for m in sent), sent)

    def test_get_valve_position_reads_commanded_port(self):
        pump = Pump(
            "2",
            "500u",
            instrument_type="4",
            valve_type="8-5",
            output_pos=8,
            input_pos=1,
            pause_flag=self.flag,
            abort_flag=self.flag,
        )
        pump.set_valve(5)
        self.assertEqual(pump.get_valve_position(), "5")

    def test_y_valve_reports_type_1(self):
        # A Y valve never sends setValveType, so the emulator reports its
        # default type 1 (Y / single).
        pump = self._pump()
        self.assertEqual(pump.get_valve_type(), "1")

    def test_distribution_valve_initializes_the_valve(self):
        # A distribution-valve PSD gets the MVP-style explicit valve init
        # (initializeValve h20000 + enableValveMovement) so it homes across all
        # ports — the fix for an 8-port head only reaching ~6 ports. Sent even
        # with set_valve_type off (it is the valve homing, not the type).
        before = len(self.fake.command_log)
        Pump(
            "2",
            "500u",
            instrument_type="4",
            valve_type="8-5",
            output_pos=8,
            input_pos=1,
            set_valve_type=False,
            pause_flag=self.flag,
            abort_flag=self.flag,
        )
        sent = [msg for _, msg in self.fake.command_log[before:]]
        self.assertTrue(any("h20000" in m for m in sent), sent)
        self.assertTrue(any("h20001" in m for m in sent), sent)

    def test_y_valve_does_not_initialize_distribution_valve(self):
        before = len(self.fake.command_log)
        self._pump()  # valve_type Y
        sent = [msg for _, msg in self.fake.command_log[before:]]
        self.assertFalse(any("h20000" in m for m in sent), sent)

    def test_set_valve_type_false_skips_configuration(self):
        # Opting out leaves the valve-type command unsent, so the DIP / hardware
        # config governs (the escape hatch for a pump the software override
        # breaks). The power-on type is still captured.
        before = len(self.fake.command_log)
        pump = Pump(
            "2",
            "500u",
            instrument_type="4",
            valve_type="8-5",
            output_pos=8,
            input_pos=1,
            set_valve_type=False,
            pause_flag=self.flag,
            abort_flag=self.flag,
        )
        sent = [msg for _, msg in self.fake.command_log[before:]]
        self.assertFalse(any("h2100" in m for m in sent), sent)
        # Power-on type was read before the (skipped) override.
        self.assertEqual(pump.poweron_valve_type, "1")

    def test_poweron_valve_type_captured_before_override(self):
        # With the override on, the power-on read (emulator default '1') is
        # captured before setValveType writes '6'.
        pump = Pump(
            "2",
            "500u",
            instrument_type="4",
            valve_type="8-5",
            output_pos=8,
            input_pos=1,
            pause_flag=self.flag,
            abort_flag=self.flag,
        )
        self.assertEqual(pump.poweron_valve_type, "1")
        self.assertEqual(pump.get_valve_type(), "6")  # current, overridden

    def test_y_valve_does_not_set_valve_type(self):
        # A plain Y valve keeps the untouched init path (no h2100 set-valve-type)
        # so existing Y-valve rigs are unchanged.
        before = len(self.fake.command_log)
        self._pump()  # valve_type='Y'
        sent = [msg for _, msg in self.fake.command_log[before:]]
        self.assertFalse(
            any("h2100" in msg for msg in sent),
            "Y valve unexpectedly sent a set-valve-type command: {}".format(
                sent
            ),
        )

    def test_stop_current_move_is_safe(self):
        pump = self._pump()
        pump.stop_current_move()  # sends terminate; emulator acks

    def test_decode_response_valid(self):
        pump = self._pump()
        self.assertEqual(pump.decode_response("/0`12000\x03"), "12000")

    def test_decode_response_not_ready_raises(self):
        pump = self._pump()
        with self.assertRaises(ValueError):
            pump.decode_response("/0@\x03")  # busy, no ready byte

    def test_decode_response_incomplete_raises(self):
        pump = self._pump()
        with self.assertRaises(ValueError):
            pump.decode_response("/0`12000")  # no ETX

    def test_set_velocity_sends_command(self):
        # Regression: set_velocity used to raise TypeError from a stray unary
        # '+' on the first command string. It must now build and send the
        # start/max/stop velocity command. Values chosen to convert in-range.
        pump = self._pump()
        before = len(self.fake.command_log)
        pump.set_velocity(100, 1000, 100)  # µL/min
        sent = self.fake.command_log[before:]
        self.assertTrue(
            any("V" in msg for _, msg in sent),
            "set_velocity issued no max-velocity command",
        )

    def test_velocity_conversion_round_trips(self):
        pump = self._pump()
        sps = pump.velocity_upm2sps(600)
        self.assertIsInstance(sps, int)
        self.assertAlmostEqual(pump.velocity_sps2upm(sps), 600, delta=5)

    def test_set_valve_none_is_noop(self):
        pump = self._pump()
        # output_pos resolves; passing None directly returns early.
        pump.set_valve(None)

    def test_resume_current_move_after_pickup(self):
        pump = self._pump()
        pump.pickup(100, waitForPump=True)
        pump.wait_until_done()
        # resume recomputes missing volume from the emulated syringe position.
        pump.resume_current_move()

    def test_valve_deferred_move_returns_exec_command(self):
        valve = Valve("1", "MVP", "8-5")
        valve.pause_flag = self.flag
        valve.abort_flag = self.flag
        exec_cmd = valve.set_valve(3, move_now=False)
        # move_now=False returns the execute-buffer command for later.
        self.assertEqual(exec_cmd, "R")
        valve.wait_until_done()
        self.assertIn("`", valve.get_status())

    def test_pump_flags_default_to_events(self):
        # Regression: building a Pump without orchestration (e.g. to run
        # fill_tubings directly) left pause_flag/abort_flag as None, so the
        # flag-checking loops raised AttributeError. They must default to
        # unset Events so direct hardware use works.
        pump = Pump(
            "2",
            "500u",
            instrument_type="4",
            valve_type="Y",
            output_pos="out",
            input_pos="in",
            waste_pos=1,
        )
        self.assertIsInstance(pump.pause_flag, threading.Event)
        self.assertIsInstance(pump.abort_flag, threading.Event)
        self.assertFalse(pump.pause_flag.is_set())
        pump.set_valve("in")  # exercises the flag loop; must not raise

    def test_valve_flags_default_to_events(self):
        # Same regression for valves: set_valve hits the
        # `while self.pause_flag.is_set()` loop that crashed with None.
        valve = Valve("1", "MVP", "8-5")
        self.assertIsInstance(valve.pause_flag, threading.Event)
        self.assertIsInstance(valve.abort_flag, threading.Event)
        valve.set_valve(3, move_now=False)  # must not raise


if __name__ == "__main__":
    unittest.main()
