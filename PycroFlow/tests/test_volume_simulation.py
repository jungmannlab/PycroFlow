"""Tests for the per-step volume simulation + the build-time overflow gate."""

import os
import unittest

import yaml

import PycroFlow
from PycroFlow.protocols.builder import ProtocolBuilder
from PycroFlow.protocols.volume_simulation import (
    round_boundaries,
    simulate_volumes,
)

_EXCHANGE_4PLEX = os.path.join(
    os.path.dirname(PycroFlow.__file__), "examples", "exchange_4plex.yaml"
)


def _fluid(entries, extractionfactor=1):
    return {
        "fluid": {
            "parameters": {"extractionfactor": extractionfactor},
            "protocol_entries": entries,
        }
    }


class TestSimulateVolumes(unittest.TestCase):

    def test_empty_protocol_returns_only_initial_state(self):
        t = simulate_volumes({}, sample_initial=50.0)
        self.assertEqual(t.sample, [50.0])
        self.assertEqual(t.waste, [0.0])
        self.assertEqual(t.reservoirs, {})
        self.assertEqual(t.sample_peak, 50.0)
        self.assertEqual(t.peak_index, -1)

    def test_flow_through_inject_is_net_zero_for_sample(self):
        # Default extractionfactor 1: inject volume == extracted volume.
        t = simulate_volumes(
            _fluid([{"$type": "inject", "reservoir_id": 0, "volume": 500}]),
            sample_initial=100.0,
        )
        self.assertEqual(t.sample, [100.0, 100.0])  # unchanged
        self.assertEqual(t.waste, [0.0, 500.0])  # all 500 to waste
        self.assertEqual(t.reservoirs[0], [0.0, 500.0])  # 500 drawn

    def test_topup_inject_accumulates_in_sample(self):
        # extractionfactor 0 keeps the whole volume in the chamber.
        entries = [
            {
                "$type": "inject",
                "reservoir_id": 1,
                "volume": 200,
                "extractionfactor": 0,
            },
            {
                "$type": "inject",
                "reservoir_id": 1,
                "volume": 200,
                "extractionfactor": 0,
            },
        ]
        t = simulate_volumes(_fluid(entries), sample_initial=100.0)
        self.assertEqual(t.sample, [100.0, 300.0, 500.0])
        self.assertEqual(t.waste, [0.0, 0.0, 0.0])  # nothing extracted

    def test_pump_out_removes_from_sample(self):
        t = simulate_volumes(
            _fluid([{"$type": "pump_out", "volume": 100}]),
            sample_initial=300.0,
        )
        self.assertEqual(t.sample, [300.0, 200.0])
        self.assertEqual(t.waste, [0.0, 100.0])

    def test_strong_extraction_clamps_sample_at_zero(self):
        # extractionfactor > 1 over-pumps to clear the chamber; it pulls air
        # once empty and must not drive the level negative.
        entries = [
            {
                "$type": "inject",
                "reservoir_id": 0,
                "volume": 800,
                "extractionfactor": 6,
            },  # nets -4000, clamps to 0
            {
                "$type": "inject",
                "reservoir_id": 1,
                "volume": 50,
                "extractionfactor": 0,
            },  # kept-in top-up -> 50
        ]
        t = simulate_volumes(
            _fluid(entries, extractionfactor=6), sample_initial=50.0
        )
        self.assertEqual(t.sample, [50.0, 0.0, 50.0])

    def test_peak_and_overflow(self):
        entries = [
            {
                "$type": "inject",
                "reservoir_id": 1,
                "volume": 300,
                "extractionfactor": 0,
            },
            {"$type": "pump_out", "volume": 100},
        ]
        t = simulate_volumes(
            _fluid(entries), sample_initial=100.0, sample_capacity=350.0
        )
        self.assertEqual(t.sample_peak, 400.0)
        self.assertEqual(t.peak_index, 0)  # after the first (top-up) step
        self.assertAlmostEqual(t.overflow_amount(), 50.0)

    def test_no_capacity_means_no_overflow(self):
        t = simulate_volumes(
            _fluid(
                [
                    {
                        "$type": "inject",
                        "reservoir_id": 0,
                        "volume": 9999,
                        "extractionfactor": 0,
                    }
                ]
            )
        )
        self.assertEqual(t.overflow_amount(), 0.0)

    def test_flush_and_coordination_are_net_zero(self):
        entries = [
            {"$type": "flush", "flushfactor": 1},
            {"$type": "signal", "value": 1},
            {"$type": "incubate", "duration": 5},
        ]
        t = simulate_volumes(_fluid(entries), sample_initial=120.0)
        self.assertEqual(t.sample, [120.0, 120.0, 120.0, 120.0])


class TestRoundBoundaries(unittest.TestCase):

    def test_empty_protocol_has_no_rounds(self):
        self.assertEqual(round_boundaries({}), [])

    def test_exchange_rounds_from_signal_tokens(self):
        entries = [
            {"$type": "inject", "reservoir_id": 0, "volume": 100},
            {"$type": "signal", "value": "done flushing img-0"},
            {"$type": "wait for signal", "value": "done imaging img-0"},
            {"$type": "signal", "value": "done flushing img-dark-0"},
            {"$type": "inject", "reservoir_id": 1, "volume": 100},
            {"$type": "signal", "value": "done flushing img-1"},
        ]
        bounds = round_boundaries(_fluid(entries))
        # img-0 first seen at index 1, img-1 at index 5; dark-frame ignored.
        self.assertEqual(bounds, [(1, "R1"), (5, "R2")])

    def test_four_plex_example_has_four_rounds(self):
        with open(_EXCHANGE_4PLEX) as f:
            proto = ProtocolBuilder().build_protocol(yaml.safe_load(f))
        bounds = round_boundaries(proto)
        self.assertEqual([lbl for _, lbl in bounds], ["R1", "R2", "R3", "R4"])
        # Indices are strictly increasing.
        idxs = [i for i, _ in bounds]
        self.assertEqual(idxs, sorted(idxs))


class TestOverflowGate(unittest.TestCase):

    def _config(self):
        with open(_EXCHANGE_4PLEX) as f:
            return yaml.safe_load(f)

    def test_builds_without_capacity(self):
        cfg = self._config()
        proto = ProtocolBuilder().build_protocol(cfg)
        self.assertIn("fluid", proto)

    def test_within_capacity_builds(self):
        cfg = self._config()
        cfg["fluid"]["settings"]["sample_capacity"] = 100000
        # Should not raise.
        ProtocolBuilder().build_protocol(cfg)

    def test_overflow_raises_with_step_and_amounts(self):
        cfg = self._config()
        cfg["fluid"]["settings"]["sample_capacity"] = 150
        cfg["fluid"]["settings"]["sample_initial_volume"] = 100
        # Open-well: nothing is extracted, so every inject accumulates.
        cfg["fluid"]["parameters"]["extractionfactor"] = 0
        with self.assertRaises(ValueError) as ctx:
            ProtocolBuilder().build_protocol(cfg)
        msg = str(ctx.exception)
        self.assertIn("Sample overflow", msg)
        self.assertIn("150 µl", msg)  # the capacity is named


if __name__ == "__main__":
    unittest.main()
