"""Tests for the high-level experiment design: schema, setup configs,
builder split, and the ExperimentService translate path."""

import os
import tempfile
import unittest

import PycroFlow
from PycroFlow import configs
from PycroFlow.protocols import ProtocolBuilder
from PycroFlow.schemas import (
    validate_experiment_design,
    ExperimentDesignValidationError,
)
from PycroFlow.services import ExperimentService
from PycroFlow.tests import chdir_to_test_output

_EXAMPLE = os.path.join(
    os.path.dirname(PycroFlow.__file__), "examples", "sph_resi_6plex.yaml"
)


def _example_design():
    # Loading a design from disk chdirs to its folder (so run output lands
    # beside it). Restore the test output dir, or later tests write their
    # run records into the checkout.
    svc = ExperimentService()
    try:
        return svc.load_experiment_design(_EXAMPLE)
    finally:
        chdir_to_test_output()


class TestExperimentDesignSchema(unittest.TestCase):

    def test_accepts_example_sphresi(self):
        design = _example_design()
        model = validate_experiment_design(design)
        self.assertEqual(model.fluid.settings.experiment.type, "SPH-RESI")

    def test_fields_declare_units(self):
        from PycroFlow.schemas.experiment_design import (
            field_unit,
            FluidParameters,
            FluidSettings,
            ImgSettings,
            IlluSettings,
            ResiRound,
        )

        def u(model, field):
            return field_unit(model.model_fields[field])

        self.assertEqual(u(FluidParameters, "max_velocity"), "µl/min")
        self.assertEqual(u(FluidParameters, "clean_delay"), "s")
        self.assertEqual(u(FluidParameters, "inject_in_to_out_delay"), "s")
        self.assertEqual(u(FluidSettings, "vol_wash"), "µl")
        self.assertEqual(u(ResiRound, "adapter_incubation"), "min")
        self.assertEqual(u(ImgSettings, "t_exp"), "ms")
        self.assertEqual(u(IlluSettings, "power_acq"), "mW")
        self.assertEqual(u(IlluSettings, "warmup_delay"), "s")
        # Unitless fields report None.
        self.assertIsNone(u(FluidParameters, "extractionfactor"))

    def test_key_fields_carry_tooltips(self):
        from PycroFlow.schemas.experiment_design import (
            field_meta,
            ExchangeExperiment,
            FluidParameters,
            FluidSettings,
        )

        def tip(model, field):
            return field_meta(model.model_fields[field]).get("tooltip")

        # Volumes / velocities / experiment fields explain themselves on hover.
        # vol_reagent covers imagers too (not adapter-only), and points at the
        # Exchange counterpart.
        vol_reagent_tip = tip(FluidSettings, "vol_reagent").lower()
        self.assertIn("imager", vol_reagent_tip)
        self.assertIn("vol_imager_post", vol_reagent_tip)
        self.assertTrue(tip(FluidSettings, "vol_wash"))
        self.assertTrue(tip(FluidParameters, "extractionfactor"))
        self.assertTrue(tip(FluidParameters, "max_velocity"))
        self.assertIn("wash", tip(ExchangeExperiment, "wash_buffer").lower())

    def test_fluid_settings_reordered_and_wash_buffers_removed(self):
        from PycroFlow.schemas.experiment_design import FluidSettings

        fields = list(FluidSettings.model_fields)
        # Wash buffers live only in the experiment block now.
        self.assertNotIn("wash_buffer_1", fields)
        self.assertNotIn("wash_buffer_2", fields)
        # Reservoir tables first; volumes then the cleaning section above
        # the experiment block.
        self.assertEqual(fields[:2], ["reservoir_names", "special_names"])
        self.assertEqual(fields[-2:], ["cleaning", "experiment"])

    def test_cleaning_section_fields_and_metadata(self):
        from PycroFlow.schemas.experiment_design import (
            CleaningSettings,
            field_meta,
        )

        fields = CleaningSettings.model_fields
        # The rounds field is an add/remove dropdown-rows editor like imagers.
        rounds_meta = field_meta(fields["cleaning_rounds"])
        self.assertEqual(rounds_meta.get("choices_from"), "reservoir_names")
        self.assertEqual(rounds_meta.get("title"), "cleaning rounds")
        self.assertIn("{}", rounds_meta.get("row_label", ""))
        # Reuse toggle defaults to reuse (chain mode).
        self.assertTrue(CleaningSettings().reuse_cleaning_liquid)
        self.assertEqual(CleaningSettings().extra_volume, 100)
        self.assertEqual(CleaningSettings().flush_out_strokes, 1)
        self.assertTrue(CleaningSettings().require_needles_confirmation)

    def test_cleaning_section_round_trips(self):
        from PycroFlow.schemas.experiment_design import FluidSettings

        fs = FluidSettings.model_validate(
            {
                "vol_wash": 10,
                "reservoir_names": {1: "R1", 2: "H2O"},
                "cleaning": {
                    "cleaning_rounds": ["H2O"],
                    "reuse_cleaning_liquid": False,
                    "pre_empty_volume": 200,
                    "flush_out_strokes": 3,
                },
                "experiment": {
                    "type": "Exchange",
                    "wash_buffer": "R1",
                    "imagers": ["R1"],
                },
            }
        )
        self.assertEqual(fs.cleaning.cleaning_rounds, ["H2O"])
        self.assertFalse(fs.cleaning.reuse_cleaning_liquid)
        self.assertEqual(fs.cleaning.pre_empty_volume, 200)
        self.assertEqual(fs.cleaning.flush_out_strokes, 3)

    def test_legacy_cleaning_reservoirs_migrates(self):
        # A design predating the cleaning section still loads: the flat list
        # becomes the cleaning section's rounds.
        from PycroFlow.schemas.experiment_design import FluidSettings

        fs = FluidSettings.model_validate(
            {
                "vol_wash": 10,
                "reservoir_names": {1: "R1"},
                "cleaning_reservoirs": ["h2o", 16],
                "experiment": {
                    "type": "Exchange",
                    "wash_buffer": "R1",
                    "imagers": ["R1"],
                },
            }
        )
        self.assertEqual(fs.cleaning.cleaning_rounds, ["h2o", 16])
        self.assertNotIn("cleaning_reservoirs", fs.model_dump())

    def test_illu_section_has_no_parameters(self):
        from PycroFlow.schemas.experiment_design import IlluSection

        # The illu 'parameters' block is gone — the monet config name comes
        # from the microscope setup, not the design.
        self.assertNotIn("parameters", IlluSection.model_fields)
        # The example (no longer carrying illu.parameters) still validates.
        model = validate_experiment_design(_example_design())
        self.assertEqual(model.illu.settings.laser, 642)

    def test_units_do_not_break_validation(self):
        # json_schema_extra is metadata only — the example still validates and
        # round-trips through model_dump(by_alias=True).
        model = validate_experiment_design(_example_design())
        self.assertEqual(model.fluid.parameters.max_velocity, 10000)

    def test_accepts_exchange(self):
        design = {
            "base_name": "x",
            "fluid": {
                "settings": {
                    "vol_wash": 10,
                    "vol_reagent": 5,
                    "reservoir_names": {1: "R1"},
                    "experiment": {
                        "type": "Exchange",
                        "wash_buffer": "B",
                        "imagers": ["R1"],
                    },
                }
            },
            "img": {"settings": {"t_exp": 100, "frames": 100}},
        }
        model = validate_experiment_design(design)
        self.assertEqual(model.fluid.settings.experiment.type, "Exchange")

    @staticmethod
    def _exchange_design(imagers, initial_imager=None):
        experiment = {
            "type": "Exchange",
            "wash_buffer": "B",
            "imagers": list(imagers),
        }
        if initial_imager is not None:
            experiment["initial_imager"] = initial_imager
        return {
            "base_name": "x",
            "fluid": {
                "settings": {
                    "vol_wash": 10,
                    "vol_reagent": 5,
                    "reservoir_names": {1: "R1", 2: "R2"},
                    "experiment": experiment,
                }
            },
            "img": {"settings": {"t_exp": 100, "frames": 100}},
        }

    def test_initial_imager_reuse_no_longer_raises(self):
        # Reusing the initial imager in the rounds is a redundant imaging round,
        # which is allowed (e.g. for testing) — it must validate, not raise.
        from PycroFlow.schemas import design_warnings

        design = self._exchange_design(["R1"], initial_imager="R1")
        model = validate_experiment_design(design)  # no raise
        warnings = design_warnings(model)
        self.assertTrue(any("R1" in w for w in warnings))
        # design_warnings accepts the raw dict too.
        self.assertTrue(design_warnings(design))

    def test_duplicate_imagers_not_flagged(self):
        # Repeating imagers across rounds is ordinary Exchange-PAINT — it must
        # NOT produce warnings (the operator explicitly wants redundant rounds).
        from PycroFlow.schemas import design_warnings

        design = self._exchange_design(["R1", "R2", "R1", "R2"])
        self.assertEqual(design_warnings(design), [])

    def test_clean_design_has_no_warnings(self):
        from PycroFlow.schemas import design_warnings

        design = self._exchange_design(["R1"], initial_imager="R2")
        # R2 is initial and NOT in the rounds list -> no warning.
        self.assertEqual(design_warnings(design), [])

    def test_rejects_bad_experiment_type(self):
        design = _example_design()
        design["fluid"]["settings"]["experiment"]["type"] = "NOPE"
        with self.assertRaises(ExperimentDesignValidationError):
            validate_experiment_design(design)

    def test_rejects_missing_required(self):
        design = _example_design()
        del design["fluid"]["settings"]["vol_wash"]
        with self.assertRaises(ExperimentDesignValidationError):
            validate_experiment_design(design)

    def test_hyphenated_aliases_round_trip(self):
        model = validate_experiment_design(_example_design())
        d = model.model_dump(by_alias=True)
        exp = d["fluid"]["settings"]["experiment"]
        self.assertIn("target-rounds", exp)
        tr = exp["target-rounds"]["A1"]
        self.assertIn("RESI-rounds", tr)
        self.assertIn("RESI-imager", tr)

    def test_power_nonacq_defaults_to_acq(self):
        model = validate_experiment_design(
            {
                "base_name": "x",
                "fluid": {
                    "settings": {
                        "vol_wash": 1,
                        "reservoir_names": {1: "R1"},
                        "experiment": {
                            "type": "Exchange",
                            "wash_buffer": "B",
                            "imagers": ["R1"],
                        },
                    }
                },
                "img": {"settings": {"t_exp": 100}},
                "illu": {"settings": {"laser": 642, "power_acq": 70}},
            }
        )
        self.assertEqual(model.illu.settings.power_nonacq, 70)


class TestSetupConfigs(unittest.TestCase):

    def test_list_setups(self):
        setups = configs.list_setups()
        self.assertIn("Emulator", setups)
        self.assertIn("Mercury", setups)

    def test_load_setup_tubing_tuple_keys(self):
        setup = configs.load_setup("Mercury")
        self.assertFalse(setup["emulated"])
        # tubing records convert to a tuple-keyed dict
        self.assertIn(("pump_a", "sample"), setup["fluid"]["tubing"])

    def test_assemble_wires_full_manifold_and_attaches(self):
        setup = configs.load_setup("Emulator")
        ham, tub = configs.assemble_hamilton_config(
            setup,
            {
                "reservoir_names": {1: "A1", 7: "C+"},
                "special_names": {"flushbuffer_a": 7, "h2o": 16},
                "cleaning_reservoirs": ["h2o"],
            },
        )
        # reservoir_a is the setup's FULL manifold (every wired position), not
        # the design's named subset — so the system is fully addressable and a
        # design change needs no reconnect.
        self.assertEqual(
            sorted(r["id"] for r in ham["reservoir_a"]),
            sorted(e["id"] for e in configs.setup_reservoirs(setup)),
        )
        self.assertEqual(ham["special_names"]["flushbuffer_a"], 7)
        # Cleaning entries are resolved to ids for the backend ('h2o' -> 16).
        self.assertEqual(ham["cleaning_reservoirs"], [16])
        self.assertIn("interface", ham)

    def test_assemble_threads_cleaning_block(self):
        setup = configs.load_setup("Emulator")
        ham, _ = configs.assemble_hamilton_config(
            setup,
            {
                "reservoir_names": {1: "A1", 7: "C+"},
                "special_names": {"flushbuffer_a": 7, "h2o": 16},
                "cleaning": {
                    "cleaning_rounds": ["h2o"],
                    "reuse_cleaning_liquid": False,
                    "pre_empty_volume": 150,
                    "extra_volume": 80,
                    "flush_out_strokes": 2,
                },
            },
        )
        # The full manifold is wired (the design's names are just a subset).
        self.assertEqual(
            sorted(r["id"] for r in ham["reservoir_a"]),
            sorted(e["id"] for e in configs.setup_reservoirs(setup)),
        )
        # Cleaning entries are resolved to reservoir ids for the backend
        # (which keys cleaning on ids); the special-role name 'h2o' -> 16.
        self.assertEqual(ham["cleaning_reservoirs"], [16])
        self.assertEqual(ham["cleaning"]["cleaning_rounds"], [16])
        self.assertFalse(ham["cleaning"]["reuse_cleaning_liquid"])
        self.assertEqual(ham["cleaning"]["pre_empty_volume"], 150)
        self.assertEqual(ham["cleaning"]["flush_out_strokes"], 2)

    def test_assemble_cleaning_resolves_friendly_reservoir_names(self):
        # The cleaning-rounds dropdown offers the design's friendly reservoir
        # NAMES; those must resolve to ids (the backend keys cleaning on ids
        # and silently skips an unresolved name). ints and special-role names
        # resolve too.
        setup = configs.load_setup("Emulator")
        ham, _ = configs.assemble_hamilton_config(
            setup,
            {
                "reservoir_names": {1: "PBS", 7: "ImagerA"},
                "special_names": {"flushbuffer_a": 7, "h2o": 16},
                "cleaning": {"cleaning_rounds": ["PBS", "h2o", 1]},
            },
        )
        # PBS (friendly name) -> 1, h2o (special) -> 16, 1 (id) -> 1.
        self.assertEqual(ham["cleaning_reservoirs"], [1, 16, 1])
        self.assertEqual(ham["cleaning"]["cleaning_rounds"], [1, 16, 1])

    def test_assemble_cleaning_unknown_name_raises(self):
        setup = configs.load_setup("Emulator")
        with self.assertRaises(KeyError):
            configs.assemble_hamilton_config(
                setup,
                {
                    "reservoir_names": {1: "PBS"},
                    "cleaning": {"cleaning_rounds": ["not-a-reservoir"]},
                },
            )

    def test_assemble_unknown_reservoir_raises(self):
        setup = configs.load_setup("Emulator")
        with self.assertRaises(KeyError):
            configs.assemble_hamilton_config(
                setup, {"reservoir_names": {999: "nope"}}
            )

    def test_multiplexer_drivers_flatten_to_legacy_config(self):
        # LegacyArchitecture still consumes the flat vendor-shaped dict:
        # hamilton-mvp fills valve_a, ibidi-multiflow fills 'ibidi' instead.
        settings = {"reservoir_names": {1: "R1"}}
        mvp, _ = configs.assemble_hamilton_config(
            configs.load_setup("Mercury"), settings
        )
        self.assertEqual([v["address"] for v in mvp["valve_a"]], [3, 5])
        self.assertNotIn("ibidi", mvp)

        ibidi, _ = configs.assemble_hamilton_config(
            configs.load_setup("IbidiEmulator"), settings
        )
        self.assertEqual(ibidi["valve_a"], [])
        self.assertEqual(ibidi["ibidi"]["channels"], 24)
        self.assertNotIn("driver", ibidi["ibidi"])

    def test_setup_special_names_merge_with_design_overrides(self):
        # The setup supplies the fixed flush-buffer / water roles; a design's
        # special_names override per-role (and the full manifold is wired, so
        # every role's reservoir is routable regardless).
        setup = configs.load_setup("Emulator")  # flushbuffer_a:7, h2o:16
        ham, _ = configs.assemble_hamilton_config(
            setup,
            {
                "reservoir_names": {1: "A1"},
                "special_names": {"flushbuffer_a": 20},
            },
        )
        self.assertEqual(ham["special_names"]["flushbuffer_a"], 20)  # design
        self.assertEqual(ham["special_names"]["h2o"], 16)  # setup default kept
        self.assertEqual(
            sorted(r["id"] for r in ham["reservoir_a"]),
            sorted(e["id"] for e in configs.setup_reservoirs(setup)),
        )

    def test_sparse_manifold_with_multi_channel_routing(self):
        # ibidi manifolds are sparse (ids need not start at 1 or be
        # contiguous) and route through several channels at once.
        setup = configs.load_setup("IbidiEmulator")
        setup["fluid"]["reservoirs"] = [
            {"id": 2, "valve_pos": {"ibidi": [1, 2], 1: "in"}},
            {"id": 8, "valve_pos": {"ibidi": [1, 6, 7, 8], 1: "in"}},
            {"id": 20, "valve_pos": {"ibidi": [1, 6, 7, 19, 20], 1: "in"}},
        ]
        # The truncated manifold doesn't wire the setup's default flush roles,
        # so clear them (the design supplies its own below).
        setup["fluid"]["special_names"] = {}
        ham, _ = configs.assemble_hamilton_config(
            setup,
            {
                "reservoir_names": {2: "imager1", 8: "imager2"},
                "special_names": {"flushbuffer_a": 20},
            },
        )
        # The whole (sparse) manifold is wired.
        self.assertEqual(
            sorted(r["id"] for r in ham["reservoir_a"]), [2, 8, 20]
        )
        by_id = {r["id"]: r for r in ham["reservoir_a"]}
        self.assertEqual(by_id[20]["valve_pos"]["ibidi"], [1, 6, 7, 19, 20])

    def test_reservoir_missing_from_manifold_lists_available(self):
        setup = configs.load_setup("IbidiEmulator")
        setup["fluid"]["reservoirs"] = [
            {"id": 2, "valve_pos": {"ibidi": [1, 2], 1: "in"}}
        ]
        with self.assertRaises(KeyError) as ctx:
            configs.assemble_hamilton_config(
                setup, {"reservoir_names": {7: "nope"}}
            )
        self.assertIn("[2]", str(ctx.exception))

    def test_unknown_multiplexer_driver_raises(self):
        setup = configs.load_setup("Emulator")
        setup["fluid"]["multiplexer"]["driver"] = "nonexistent-mux"
        with self.assertRaises(ValueError):
            configs.assemble_hamilton_config(
                setup, {"reservoir_names": {1: "R1"}}
            )

    def test_legacy_vendor_layout_normalizes(self):
        # The old vendor-grouped layout ('hamilton:' + top-level 'tubing:',
        # with the ibidi block nested inside) still loads, and assembles to
        # the same config as its role-based twin.
        import yaml

        new = configs.load_setup("IbidiEmulator")
        old_yaml = yaml.safe_load(
            """
            setup: IbidiEmulator
            emulated: true
            hamilton:
              system_type: legacy
              interface: {COM: '0', baud: 9600}
              valve_a: []
              ibidi: {port: '7', baud: 115200, channels: 24, address: ibidi,
                      batch_valves: false, switch_delay: 0.01}
              flush_pos: {inject: in, flush: out}
              pump_a: {address: 1, instrument_type: '4', valve_type: Y,
                       syringe: 500u, input_pos: in, output_pos: out,
                       motorsteps_per_step: 1, speed_factor: 2}
              pump_out: {address: 0, instrument_type: '4', valve_type: Y,
                         syringe: 5.0m, input_pos: in, output_pos: out,
                         motorsteps_per_step: 1, speed_factor: 2}
              reservoir_a_manifold:
                - {id: 1, valve_pos: {ibidi: 1, 1: in}}
            tubing:
              - {from: R1, to: pump_a, volume: 325}
        """
        )
        old = configs._normalize_setup(old_yaml)
        self.assertEqual(configs.monet_config(old), "IbidiEmulator")
        self.assertEqual([e["id"] for e in configs.setup_reservoirs(old)], [1])

        settings = {"reservoir_names": {1: "R1"}}
        ham_old, tub_old = configs.assemble_hamilton_config(old, settings)
        ham_new, tub_new = configs.assemble_hamilton_config(new, settings)
        # The hardware layout normalizes identically; reservoir_a differs only
        # because this minimal old-layout twin wires a 1-reservoir manifold
        # while the shipped setup wires all 24 (both are the full manifold of
        # their own file).
        for key in (
            "interface",
            "pump_a",
            "pump_out",
            "valve_a",
            "ibidi",
            "flush_pos",
        ):
            self.assertEqual(ham_old.get(key), ham_new.get(key))
        self.assertEqual(tub_old[("R1", "pump_a")], tub_new[("R1", "pump_a")])


class TestBuilderSplit(unittest.TestCase):

    def test_build_protocol_no_io(self):
        design = _example_design()
        before = set(os.listdir("."))
        protocol = ProtocolBuilder().build_protocol(design)
        after = set(os.listdir("."))
        self.assertEqual(before, after)  # nothing written
        self.assertIn("fluid", protocol)
        self.assertGreater(len(protocol["fluid"]["protocol_entries"]), 0)

    def test_create_protocol_writes(self):
        design = _example_design()
        with tempfile.TemporaryDirectory() as d:
            design["save_dir"] = d
            fname, steps = ProtocolBuilder().create_protocol(design)
            self.assertTrue(os.path.exists(os.path.join(d, fname)))
            self.assertIn("fluid", steps)


class TestEmulatedFluidOps(unittest.TestCase):

    def _connected(self):
        from PycroFlow.services import SystemService

        svc = SystemService()
        svc.load_setup("Emulator")
        svc.connect_fluid(
            {
                "parameters": {
                    "max_velocity": 200,
                    "clean_velocity": 200,
                    "clean_delay": 0,
                },
                "settings": {
                    "reservoir_names": {1: "R1", 7: "C+"},
                    "special_names": {"flushbuffer_a": 7, "h2o": 16},
                    "cleaning_reservoirs": ["h2o"],
                },
            }
        )
        return svc

    def test_fill_tubings_runs(self):
        svc = self._connected()
        svc.fill_tubings()  # over the fake serial; must not raise

    def test_fill_expels_flushbuffer_through_output_needle(self):
        # Regression (same class as the cleaning fix): on a flush-valve-less
        # setup the final flushbuffer expel in fill_tubings must push out the
        # sample needle. It must never ask _set_flush_valve to route to the
        # input ('inject') side — that would yank pump_a off its output port
        # mid-dispense and push the buffer to the reservoir side instead.
        from unittest import mock

        svc = self._connected()
        fs = svc.fluid_system
        self.assertIsNone(fs._sample_side_flushvalve())
        with mock.patch.object(
            fs, "_set_flush_valve", wraps=fs._set_flush_valve
        ) as flush_spy:
            fs.fill_tubings()
        # The flush-valve path is exercised (dest != 'sample' -> True) but is
        # never driven to the input side (False) during the fill.
        args = [c.args[0] for c in flush_spy.call_args_list if c.args]
        self.assertNotIn(False, args)

    def test_clean_tubings_is_gui_safe(self):
        from unittest import mock

        svc = self._connected()
        # No terminal prompt: even with input() sabotaged, clean runs.
        with mock.patch(
            "builtins.input",
            side_effect=AssertionError("input() must not be called"),
        ):
            svc.clean_tubings()

    def test_clean_expels_through_output_needle_not_input(self):
        # Regression: on a flush-valve-less setup (the ibidi multiplexer; the
        # Emulator likewise declares no valve_flush) the cleaning expel must
        # leave pump_a at its OUTPUT port so liquid is pushed out the sample
        # needle and pump_out can extract it. Previously the expel passed
        # dispense_flushvalve=False, which drove _set_flush_valve to reset
        # pump_a to its input position right before the dispense, so liquid
        # was only shuffled between input reservoirs.
        from unittest import mock

        svc = self._connected()
        fs = svc.fluid_system
        # No real flush valve -> the expel must not touch the flush valve.
        self.assertIsNone(fs._sample_side_flushvalve())
        with (
            mock.patch.object(
                fs, "_set_flush_valve", wraps=fs._set_flush_valve
            ) as flush_spy,
            mock.patch.object(
                fs.pump_out, "dispense", wraps=fs.pump_out.dispense
            ) as pumpout_dispense,
            mock.patch(
                "builtins.input",
                side_effect=AssertionError("input() must not be called"),
            ),
        ):
            svc.clean_tubings()
        # The pump's own valve is never yanked back to the input side mid-clean.
        flush_spy.assert_not_called()
        # And pump_out actually extracted the expelled liquid to waste.
        self.assertTrue(pumpout_dispense.called)

    def test_estimate_cleaning_volume_reuse_vs_discard(self):
        # Discard (fresh liquid per reservoir) needs more than reuse (one
        # fill shuttled through all reservoirs).
        from PycroFlow.services import SystemService

        def _svc(reuse):
            s = SystemService()
            s.load_setup("Emulator")
            s.connect_fluid(
                {
                    "parameters": {"max_velocity": 200, "clean_velocity": 200},
                    "settings": {
                        "reservoir_names": {1: "R1", 2: "R2", 7: "C+"},
                        "special_names": {"flushbuffer_a": 7, "h2o": 16},
                        "cleaning": {
                            "cleaning_rounds": ["h2o"],
                            "reuse_cleaning_liquid": reuse,
                            "extra_volume": 100,
                        },
                    },
                }
            )
            return s

        reuse_vol = _svc(True).estimate_cleaning_volume()
        discard_vol = _svc(False).estimate_cleaning_volume()
        self.assertIsNotNone(reuse_vol)
        self.assertIsNotNone(discard_vol)
        self.assertGreater(discard_vol, reuse_vol)

    def test_estimate_cleaning_volume_none_without_system(self):
        from PycroFlow.services import SystemService

        self.assertIsNone(SystemService().estimate_cleaning_volume())

    def test_clean_tubings_without_reservoirs_raises(self):
        # An empty/unresolved cleaning_reservoirs would pump nothing — clean
        # must raise (so the GUI reports it) instead of silently completing.
        from PycroFlow.services import SystemService

        svc = SystemService()
        svc.load_setup("Emulator")
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200, "clean_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1", 7: "C+"},
                    "special_names": {"flushbuffer_a": 7},
                    "cleaning_reservoirs": [],
                },
            }
        )
        with self.assertRaises(ValueError):
            svc.clean_tubings()

    def test_disconnect_releases_systems(self):
        from PycroFlow.services import SystemService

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
        svc.connect_imaging()
        svc.connect_illumination()
        self.assertEqual(
            svc.connection_states(),
            {"fluid": True, "imaging": True, "illumination": True},
        )
        svc.disconnect_all()
        self.assertEqual(
            svc.connection_states(),
            {"fluid": False, "imaging": False, "illumination": False},
        )
        # Idempotent: disconnecting again is a safe no-op.
        svc.disconnect_all()
        # And the hardware is free to reconnect afterwards.
        svc.connect_fluid(
            {
                "parameters": {"max_velocity": 200},
                "settings": {
                    "reservoir_names": {1: "R1"},
                    "special_names": {"flushbuffer_a": 1},
                },
            }
        )
        self.assertTrue(svc.connection_states()["fluid"])

    def test_inject_step_duration_estimate(self):
        fluid = self._connected().fluid_system
        # inject of 1000 µl at 200 µl/min -> ~2*1000/200 = 10 min = 600 s.
        est = fluid._estimate_entry_duration(
            {"$type": "inject", "volume": 1000}
        )
        self.assertGreaterEqual(est, 600)
        # non-time-based steps have no estimate.
        self.assertIsNone(
            fluid._estimate_entry_duration({"$type": "signal", "value": "x"})
        )

    def test_get_step_progress_during_inject(self):
        import time

        fluid = self._connected().fluid_system
        # Idle: nothing running.
        self.assertIsNone(fluid.get_step_progress())
        # Simulate a running inject started 1 s ago with a 100 s estimate.
        fluid._step_estimate = (time.time() - 1.0, 100.0, "inject")
        cur, tot, label = fluid.get_step_progress()
        self.assertEqual((tot, label), (100.0, "inject"))
        self.assertTrue(0.5 <= cur <= 3.0)
        # Elapsed is capped at the estimate.
        fluid._step_estimate = (time.time() - 500.0, 100.0, "inject")
        self.assertEqual(fluid.get_step_progress()[0], 100.0)


class TestTranslate(unittest.TestCase):

    def test_translate_from_design(self):
        svc = ExperimentService()
        svc.load_experiment_design(_EXAMPLE)
        protocol = svc.translate()
        self.assertEqual(svc.state.value, "loaded")
        self.assertGreater(len(protocol["fluid"]["protocol_entries"]), 0)
        self.assertGreater(len(protocol["img"]["protocol_entries"]), 0)
        self.assertGreater(len(protocol["illu"]["protocol_entries"]), 0)

    def test_attach_systems_feeds_translate(self):
        from unittest.mock import MagicMock

        svc = ExperimentService()
        fluid = MagicMock(name="fluid")
        svc.attach_systems(fluid_system=fluid)
        svc.load_experiment_design(_EXAMPLE)
        svc.translate()
        self.assertIs(svc.orchestrator.fluid_system, fluid)

    def test_load_from_path_changes_cwd(self):
        import shutil

        original = os.getcwd()
        self.addCleanup(os.chdir, original)
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        dst = os.path.join(folder, "design.yaml")
        shutil.copy(_EXAMPLE, dst)
        ExperimentService().load_experiment_design(dst)
        self.assertEqual(
            os.path.realpath(os.getcwd()), os.path.realpath(folder)
        )

    def test_load_from_dict_keeps_cwd(self):
        # Build the design first: loading it *from a path* chdirs, which is
        # exactly what this test asserts does NOT happen for a dict.
        design = _example_design()
        original = os.getcwd()
        self.addCleanup(os.chdir, original)
        ExperimentService().load_experiment_design(design)
        self.assertEqual(os.getcwd(), original)


class TestSubsystemDeselection(unittest.TestCase):
    """A subsystem can be deselected in the design (``enabled: false``) so it
    is left out of the compiled Run Sequence without dangling waits."""

    def _entries(self, protocol, system):
        return protocol.get(system, {}).get("protocol_entries", [])

    def _wait_targets(self, protocol):
        targets = set()
        for system in protocol.values():
            for entry in system["protocol_entries"]:
                if entry.get("$type") == "wait for signal":
                    targets.add(entry["target"])
        return targets

    def test_enabled_defaults_true_and_round_trips(self):
        model = validate_experiment_design(_example_design())
        self.assertTrue(model.fluid.enabled)
        self.assertTrue(model.img.enabled)
        self.assertTrue(model.illu.enabled)
        d = model.model_dump(by_alias=True)
        self.assertTrue(d["illu"]["enabled"])

    def test_all_enabled_matches_baseline(self):
        # Adding the flag must not change the emitted protocol when everything
        # is enabled (the default) — same subsystems, same waits.
        protocol = ProtocolBuilder().build_protocol(_example_design())
        self.assertEqual(set(protocol.keys()), {"fluid", "img", "illu"})

    def test_deselect_illu_drops_key_and_waits(self):
        design = _example_design()
        design["illu"]["enabled"] = False
        protocol = ProtocolBuilder().build_protocol(design)
        self.assertNotIn("illu", protocol)
        # fluid + img still present and non-empty (structure intact).
        self.assertTrue(self._entries(protocol, "fluid"))
        self.assertTrue(self._entries(protocol, "img"))
        # No survivor waits on the dropped illu subsystem.
        self.assertNotIn("illu", self._wait_targets(protocol))

    def test_deselect_img_drops_key_and_orphan_fluid_waits(self):
        design = _example_design()
        design["img"]["enabled"] = False
        protocol = ProtocolBuilder().build_protocol(design)
        self.assertNotIn("img", protocol)
        self.assertTrue(self._entries(protocol, "fluid"))
        # The fluid 'wait for signal target=img' (done imaging) is pruned;
        # likewise any illu wait on img.
        self.assertNotIn("img", self._wait_targets(protocol))

    def test_design_without_illu_block_compiles(self):
        # An absent illu section (illu -> None after validation) must not
        # crash the exchange builder; it just yields a fluid+img protocol.
        design = {
            "base_name": "x",
            "fluid": {
                "settings": {
                    "vol_wash": 10,
                    "vol_reagent": 5,
                    "reservoir_names": {1: "R1"},
                    "experiment": {
                        "type": "Exchange",
                        "wash_buffer": "R1",
                        "imagers": ["R1"],
                    },
                }
            },
            "img": {"settings": {"t_exp": 100, "frames": 100}},
        }
        design = ExperimentService().load_experiment_design(design)
        protocol = ProtocolBuilder().build_protocol(design)
        self.assertEqual(set(protocol.keys()), {"fluid", "img"})

    def test_deselected_subsystem_not_wired_into_orchestrator(self):
        from unittest.mock import MagicMock

        design = _example_design()
        design["illu"]["enabled"] = False
        svc = ExperimentService()
        svc.attach_systems(
            fluid_system=MagicMock(),
            imaging_system=MagicMock(),
            illumination_system=MagicMock(),
        )
        svc.load_experiment_design(design)
        svc.translate()
        # The illu handler must not receive a system (its protocol key is
        # absent), otherwise it would crash on an empty entry list mid-run.
        self.assertIsNone(svc._orchestrator.illumination_system)
        self.assertIsNotNone(svc._orchestrator.fluid_system)
        self.assertIsNotNone(svc._orchestrator.imaging_system)


if __name__ == "__main__":
    unittest.main()


class TestUsePositions(unittest.TestCase):
    """The multi-position checkbox: schema -> design dump -> imaging config."""

    _DESIGN = {
        "base_name": "x",
        "fluid": {
            "settings": {
                "vol_wash": 10,
                "vol_reagent": 5,
                "reservoir_names": {1: "R1"},
                "experiment": {
                    "type": "Exchange",
                    "wash_buffer": "B",
                    "imagers": ["R1"],
                },
            }
        },
        "img": {
            "settings": {"t_exp": 100, "frames": 100, "use_positions": True}
        },
    }

    def test_schema_carries_use_positions_default_off(self):
        model = validate_experiment_design(self._DESIGN)
        self.assertTrue(model.img.settings.use_positions)
        dumped = model.model_dump(by_alias=True)
        self.assertTrue(dumped["img"]["settings"]["use_positions"])
        # Default stays off for existing designs.
        plain = {
            **self._DESIGN,
            "img": {"settings": {"t_exp": 100, "frames": 100}},
        }
        model = validate_experiment_design(plain)
        self.assertFalse(model.img.settings.use_positions)

    def test_assemble_imaging_config_threads_it_through(self):
        from PycroFlow import configs

        setup = configs.load_setup("Emulator")
        design = validate_experiment_design(self._DESIGN).model_dump(
            by_alias=True
        )
        cfg = configs.assemble_imaging_config(setup, design)
        self.assertTrue(cfg["use_positions"])


class TestInitialImagerValidation(unittest.TestCase):
    """initial_imager must not also be an exchange round (double-imaging)."""

    def _design(self, initial, imagers):
        return {
            "base_name": "x",
            "fluid": {
                "settings": {
                    "vol_wash": 10,
                    "vol_reagent": 5,
                    "reservoir_names": {1: "R1", 2: "R2", 3: "R3"},
                    "experiment": {
                        "type": "Exchange",
                        "wash_buffer": "R3",
                        "initial_imager": initial,
                        "imagers": imagers,
                    },
                }
            },
            "img": {"settings": {"t_exp": 100, "frames": 100}},
        }

    def test_overlap_allowed_but_warned(self):
        # Redundant imaging rounds are allowed (e.g. for testing): reusing the
        # initial imager in the rounds validates, but surfaces a soft warning
        # rather than a hard error.
        from PycroFlow.schemas import design_warnings

        model = validate_experiment_design(self._design("R1", ["R1", "R2"]))
        self.assertEqual(model.fluid.settings.experiment.initial_imager, "R1")
        warnings = design_warnings(model)
        self.assertTrue(any("R1" in w for w in warnings))

    def test_separate_initial_and_imagers_ok(self):
        model = validate_experiment_design(self._design("R1", ["R2"]))
        self.assertEqual(model.fluid.settings.experiment.initial_imager, "R1")

    def test_no_initial_imager_ok(self):
        model = validate_experiment_design(self._design(None, ["R1", "R2"]))
        self.assertIsNone(model.fluid.settings.experiment.initial_imager)
