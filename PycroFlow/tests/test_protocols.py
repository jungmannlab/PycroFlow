import unittest
import logging

import PycroFlow.protocols as pprot
from PycroFlow.tests import TEST_OUTPUT_DIR

logger = logging.getLogger(__name__)


class TestProtocolBuilder(unittest.TestCase):

    def setUp(self):
        pass

    def tearDown(self):
        pass

    def test_01(self):
        pb = pprot.ProtocolBuilder()
        del pb

    def test_02(self):
        pb = pprot.ProtocolBuilder()

        frames = 1000
        t_exp = 100
        message = "msg"
        pb.create_step_acquire(nframes=frames, t_exp=t_exp, message=message)

        steps_expect = {
            "fluid": [],
            "illu": [],
            "img": [
                {
                    "$type": "acquire",
                    "frames": frames,
                    "t_exp": t_exp,
                    "message": message,
                }
            ],
        }
        self.assertEqual(pb.steps, steps_expect)

    def test_03(self):
        pb = pprot.ProtocolBuilder()

        system = "fluid"
        target = "img"
        message = "msg"
        pb.create_step_waitfor_signal(system, target, message)

        steps_expect = {
            "fluid": [
                {
                    "$type": "wait for signal",
                    "target": target,
                    "value": message,
                }
            ],
            "illu": [],
            "img": [],
        }
        self.assertEqual(pb.steps, steps_expect)

    def test_04(self):
        pb = pprot.ProtocolBuilder()

        system = "fluid"
        message = "msg"
        pb.create_step_signal(system, message)

        steps_expect = {
            "fluid": [{"$type": "signal", "value": message}],
            "illu": [],
            "img": [],
        }
        self.assertEqual(pb.steps, steps_expect)

    def test_05(self):
        pb = pprot.ProtocolBuilder()

        volume = 500
        reservoir_id = 3
        pb.reservoir_vols = {3: 0}
        pb.create_step_inject(volume, reservoir_id)

        # create_step_inject defaults delay=0 and includes it in the entry.
        steps_expect = {
            "fluid": [
                {
                    "$type": "inject",
                    "volume": volume,
                    "reservoir_id": reservoir_id,
                    "delay": 0,
                }
            ],
            "illu": [],
            "img": [],
        }
        self.assertEqual(pb.steps, steps_expect)

        res_vol_expect = {reservoir_id: volume}

        self.assertEqual(pb.reservoir_vols, res_vol_expect)

    def test_06(self):
        pb = pprot.ProtocolBuilder()

        t_incu = 120  # minutes
        pb.create_step_incubate(t_incu)

        # create_step_incubate converts minutes -> seconds and stores the
        # numeric value; orchestration.run_protocol coerces with float().
        steps_expect = {
            "fluid": [{"$type": "incubate", "duration": t_incu * 60}],
            "illu": [],
            "img": [],
        }
        self.assertEqual(pb.steps, steps_expect)

    def test_07(self):
        # Exchange step builder smoke-test. The exact step list is pinned
        # byte-by-byte in test_regression_protocols.test_create_steps_snapshots
        # (fixture: exchange_basic). Here we just exercise the new nested
        # config schema and assert each subsystem produced non-empty steps.
        pb = pprot.ProtocolBuilder()

        reservoir_names = {
            1: "R1",
            3: "R3",
            5: "R5",
            6: "R6",
            7: "R2",
            8: "R4",
            9: "Res9",
            10: "Buffer B+",
        }
        flow_acq_config = {
            "save_dir": TEST_OUTPUT_DIR,
            "base_name": "AutomationTest_R2R4",
            "fluid": {
                "parameters": {},
                "settings": {
                    "vol_wash_pre": 50,
                    "vol_wash": 500,
                    "vol_reagent": 500,
                    "vol_reagent_post": 100,
                    "vol_remove_before_wash": 50,
                    "wait_after_pickup": 5,
                    "reservoir_names": reservoir_names,
                    "experiment": {
                        "type": "Exchange",
                        "wash_buffer": "Buffer B+",
                        "imagers": ["R4", "R2"],
                    },
                },
            },
            "img": {
                "parameters": {},
                "settings": {
                    "frames": 50000,
                    "darkframes": 50,
                    "t_exp": 100,
                },
            },
        }
        pb.reservoir_vols = {id: 0 for id in reservoir_names}

        pb.create_steps_exchange(flow_acq_config)

        self.assertGreater(len(pb.steps["fluid"]), 0)
        self.assertGreater(len(pb.steps["img"]), 0)

    def test_08(self):
        # MERPAINT step builder smoke-test.
        pb = pprot.ProtocolBuilder()

        reservoir_names = {
            1: "ad_1",
            2: "ad_2",
            3: "ad_3",
            4: "er_1",
            5: "er_2",
            6: "er_3",
            7: "R2",
            8: "R4",
            9: "Res9",
            10: "Buffer B+",
            11: "HybBuf",
        }
        flow_acq_config = {
            "save_dir": TEST_OUTPUT_DIR,
            "base_name": "AutomationTest_R2R4",
            "fluid": {
                "parameters": {},
                "settings": {
                    "vol_wash_pre": 50,
                    "vol_wash": 500,
                    "vol_reagent": 500,
                    "vol_reagent_post": 100,
                    "vol_remove_before_wash": 50,
                    "wait_after_pickup": 5,
                    "reservoir_names": reservoir_names,
                    "experiment": {
                        "type": "MERPAINT",
                        "wash_buffer": "Buffer B+",
                        "hybridization_buffer": "HybBuf",
                        "imaging_buffer": "Buffer B+",
                        "wash_buffer_vol": 500,
                        "hybridization_buffer_vol": 750,
                        "imaging_buffer_vol": 400,
                        "imager_vol": 400,
                        "adapter_vol": 400,
                        "hybridization_time": 600,
                        "imagers": ["R4", "R2"],
                        "adapters": ["ad_1", "ad_2", "ad_3"],
                        "erasers": ["er_1", "er_2", "er_3"],
                    },
                },
            },
            "img": {
                "parameters": {},
                "settings": {
                    "frames": 50000,
                    "darkframes": 50,
                    "t_exp": 100,
                },
            },
        }
        pb.reservoir_vols = {id: 0 for id in reservoir_names}

        pb.create_steps_MERPAINT(flow_acq_config)

        self.assertGreater(len(pb.steps["fluid"]), 0)
        self.assertGreater(len(pb.steps["img"]), 0)

    def test_09(self):
        # FlushTest step builder smoke-test.
        # NOTE: create_steps_flushtest still reads the *legacy flat* config
        # shape (config['fluid_settings'] / config['imaging_settings']),
        # unlike create_steps_exchange / _MERPAINT which were migrated to the
        # nested 'fluid'/'img' schema. Testing it with the shape it actually
        # consumes; harmonizing flushtest to the nested schema is a separate
        # production change (rig-risk) outside this test fix.
        pb = pprot.ProtocolBuilder()

        reservoir_names = {
            1: "ad_1",
            2: "ad_2",
            3: "ad_3",
            4: "er_1",
            5: "er_2",
            6: "er_3",
            7: "R2",
            8: "R4",
            9: "Res9",
            10: "Buffer B+",
            11: "HybBuf",
        }
        flow_acq_config = {
            "save_dir": TEST_OUTPUT_DIR,
            "base_name": "AutomationTest_R2R4",
            "fluid_settings": {
                "vol_wash": 500,
                "vol_reagent": 500,
                "vol_reagent_post": 100,
                "reservoir_names": reservoir_names,
                "experiment": {
                    "type": "FlushTest",
                    "fluids": ["R4", "Buffer B+", "R2"],
                    "fluid_vols": [100, 300, 200],
                },
            },
            "imaging_settings": {
                "frames": 50000,
                "t_exp": 100,
            },
        }
        pb.reservoir_vols = {id: 0 for id in reservoir_names}

        pb.create_steps_flushtest(flow_acq_config)

        self.assertGreater(len(pb.steps["fluid"]), 0)
        self.assertGreater(len(pb.steps["img"]), 0)

    def test_10(self):
        # Full create_protocol pipeline test — produces a YAML output file.
        pb = pprot.ProtocolBuilder()

        reservoir_names = {
            1: "R1",
            3: "R3",
            5: "R5",
            6: "R6",
            7: "R2",
            8: "R4",
            9: "Res9",
            10: "Buffer B+",
        }
        flow_acq_config = {
            "save_dir": TEST_OUTPUT_DIR,
            "protocol_folder": TEST_OUTPUT_DIR,
            "base_name": "AutomationTest_R2R4",
            "fluid": {
                "parameters": {},
                "settings": {
                    "vol_wash_pre": 50,
                    "vol_wash": 500,
                    "vol_reagent": 500,
                    "vol_reagent_post": 100,
                    "vol_remove_before_wash": 50,
                    "wait_after_pickup": 5,
                    "reservoir_names": reservoir_names,
                    "experiment": {
                        "type": "Exchange",
                        "wash_buffer": "Buffer B+",
                        "imagers": ["R4", "R2"],
                    },
                },
            },
            "img": {
                "parameters": {},
                "settings": {
                    "frames": 50000,
                    "darkframes": 50,
                    "t_exp": 100,
                },
            },
        }
        pb.reservoir_vols = {id: 0 for id in reservoir_names}

        fname, steps = pb.create_protocol(flow_acq_config)
        self.assertTrue(fname.endswith(".yaml"))
        self.assertGreater(len(steps["fluid"]), 0)
        self.assertGreater(len(steps["img"]), 0)


class TestOptionalDarkframes(unittest.TestCase):
    """Leaving ``darkframes`` empty drops the dark-frame acquisitions."""

    @staticmethod
    def _protocol(darkframes="omit"):
        from PycroFlow.schemas import validate_experiment_design

        design = {
            "base_name": "x",
            "save_dir": TEST_OUTPUT_DIR,
            "fluid": {
                "settings": {
                    "vol_wash": 200.0,
                    "vol_reagent": 100.0,
                    "reservoir_names": {2: "Buffer", 3: "I1", 4: "I2"},
                    "special_names": {},
                    "experiment": {
                        "type": "Exchange",
                        "wash_buffer": "Buffer",
                        "imagers": ["I1", "I2"],
                    },
                }
            },
            "img": {"settings": {"t_exp": 100.0, "frames": 10}},
            "illu": {"settings": {"laser": 560, "power_acq": 35.0}},
        }
        if darkframes != "omit":
            design["img"]["settings"]["darkframes"] = darkframes
        design = validate_experiment_design(design).model_dump(by_alias=True)
        return pprot.ProtocolBuilder().build_protocol(design)

    @staticmethod
    def _entries(protocol):
        for sub in protocol.values():
            if isinstance(sub, dict):
                for entry in sub.get("protocol_entries", []):
                    yield entry

    def _acquire_names(self, protocol):
        return [
            e.get("name")
            for e in self._entries(protocol)
            if e["$type"] == "acquire"
        ]

    def _fluid_entries(self, protocol):
        return [e["$type"] for e in protocol["fluid"]["protocol_entries"]]

    @staticmethod
    def _monitor_protocol(
        monitor_t_exp=None,
        margin=2.0,
        initial_imager=None,
        vol_reagent_post=None,
    ):
        from PycroFlow.schemas import validate_experiment_design

        experiment = {
            "type": "Exchange",
            "wash_buffer": "Buffer",
            "imagers": ["I1", "I2"],
            "monitor_fluid": True,
            "monitor_margin_s": margin,
        }
        if initial_imager is not None:
            experiment["initial_imager"] = initial_imager
        if monitor_t_exp is not None:
            experiment["monitor_t_exp"] = monitor_t_exp
        settings = {
            "vol_wash": 200.0,
            "vol_reagent": 100.0,
            "reservoir_names": {2: "Buffer", 3: "I1", 4: "I2"},
            "special_names": {},
            "experiment": experiment,
        }
        if vol_reagent_post is not None:
            settings["vol_reagent_post"] = vol_reagent_post
        design = {
            "base_name": "x",
            "save_dir": TEST_OUTPUT_DIR,
            "fluid": {
                "parameters": {"max_velocity": 200.0},
                "settings": settings,
            },
            "img": {"settings": {"t_exp": 100.0, "frames": 10}},
            "illu": {"settings": {"laser": 560, "power_acq": 35.0}},
        }
        design = validate_experiment_design(design).model_dump(by_alias=True)
        return pprot.ProtocolBuilder().build_protocol(design)

    def test_acquire_entries_carry_round_role_target(self):
        # The imaging system formats dataset names from these structured
        # fields (filename_template) and routes dark movies to supporting_data.
        proto = self._protocol(darkframes=10)
        acqs = [e for e in self._entries(proto) if e["$type"] == "acquire"]
        mains = [
            e
            for e in acqs
            if not e.get("monitoring") and e.get("role") != "dark"
        ]
        darks = [e for e in acqs if e.get("role") == "dark"]
        self.assertTrue(mains and darks)
        for e in mains:
            self.assertIsInstance(e.get("round"), int)
            self.assertIn(e.get("target"), ("I1", "I2"))
            # 'acquisition' is the default, so it is left off the entry.
            self.assertIsNone(e.get("role"))
        for e in darks:
            self.assertIsInstance(e.get("round"), int)
            self.assertIn(e.get("target"), ("I1", "I2"))

    def test_monitor_covers_initial_imager_wash(self):
        # With an initial imager, its wash-out flush is also monitored (it was
        # the one flush leg with no concurrent monitor movie), and the sequence
        # stays runnable (paired signals).
        from PycroFlow.schemas import check_runnable

        with_initial = self._monitor_protocol(initial_imager="I1")
        without = self._monitor_protocol()
        n_with = sum(
            1
            for e in with_initial["img"]["protocol_entries"]
            if e.get("monitoring")
        )
        n_without = sum(
            1
            for e in without["img"]["protocol_entries"]
            if e.get("monitoring")
        )
        self.assertEqual(n_with, n_without + 1)
        self.assertEqual(check_runnable(with_initial), [])

    def test_monitor_covers_reagent_post_topup(self):
        # When a reagent top-up is scheduled (vol_reagent_post set), it gets a
        # concurrent monitor movie too; with no top-up there is nothing extra.
        from PycroFlow.schemas import check_runnable

        with_post = self._monitor_protocol(vol_reagent_post=20.0)
        without = self._monitor_protocol()
        n_with = sum(
            1
            for e in with_post["img"]["protocol_entries"]
            if e.get("monitoring")
        )
        n_without = sum(
            1
            for e in without["img"]["protocol_entries"]
            if e.get("monitoring")
        )
        # One top-up monitor per imager round (2 imagers).
        self.assertEqual(n_with, n_without + 2)
        self.assertEqual(check_runnable(with_post), [])

    def test_monitor_acquisitions_tagged_role_monitor(self):
        proto = self._monitor_protocol()
        monitors = [
            e for e in proto["img"]["protocol_entries"] if e.get("monitoring")
        ]
        self.assertTrue(monitors)
        for m in monitors:
            self.assertEqual(m.get("role"), "monitor")

    def test_monitor_fluid_inserts_concurrent_acquisitions(self):
        from PycroFlow.schemas import check_runnable

        proto = self._monitor_protocol()
        # The monitor-enabled sequence is still runnable (paired signals).
        self.assertEqual(check_runnable(proto), [])
        img = proto["img"]["protocol_entries"]
        monitors = [e for e in img if e.get("monitoring")]
        # 2 imager injections + 1 inter-round wash = 3 monitors.
        self.assertEqual(len(monitors), 3)
        for m in monitors:
            self.assertEqual(m["$type"], "acquire")
            self.assertIn("wash monitor", m["name"])
            self.assertGreaterEqual(m["frames"], 1)

    def test_monitor_signals_are_paired(self):
        proto = self._monitor_protocol()
        fluid = proto["fluid"]["protocol_entries"]
        img = proto["img"]["protocol_entries"]
        starts = {
            e["value"]
            for e in fluid
            if e["$type"] == "signal"
            and str(e["value"]).startswith("monitor-start")
        }
        img_waits = {
            e["value"]
            for e in img
            if e["$type"] == "wait for signal" and "monitor" in str(e["value"])
        }
        # Every monitor-start fluid signal is awaited (via illu's monitor-power
        # relay, which the img side waits on). At minimum there are 3 starts.
        self.assertEqual(len(starts), 3)
        self.assertTrue(img_waits)

    def test_monitor_frames_scale_with_exposure(self):
        # Halving the monitor exposure roughly doubles the frame count (same
        # wall-clock window covered).
        coarse = self._monitor_protocol(monitor_t_exp=100.0)
        fine = self._monitor_protocol(monitor_t_exp=50.0)
        c = next(
            e for e in coarse["img"]["protocol_entries"] if e.get("monitoring")
        )
        f = next(
            e for e in fine["img"]["protocol_entries"] if e.get("monitoring")
        )
        self.assertEqual(f["t_exp"], 50.0)
        self.assertGreater(f["frames"], c["frames"])

    def test_monitor_off_by_default(self):
        proto = self._protocol()
        monitors = [e for e in self._entries(proto) if e.get("monitoring")]
        self.assertEqual(monitors, [])

    def test_darkframes_set_keeps_the_acquisitions(self):
        names = self._acquire_names(self._protocol(darkframes=5))
        self.assertIn("I1 (dark frames)", names)

    def test_omitted_darkframes_drops_the_acquisitions(self):
        protocol = self._protocol()  # field absent entirely
        names = self._acquire_names(protocol)
        self.assertEqual(names, ["I1", "I2"])
        self.assertFalse([n for n in names if "dark" in str(n)])
        # No acquire entry may carry a None frame count (which previously
        # failed protocol validation with a confusing pydantic error).
        for entry in self._entries(protocol):
            if entry["$type"] == "acquire":
                self.assertIsInstance(entry["frames"], int)

    def test_none_and_zero_behave_like_omitted(self):
        for value in (None, 0):
            names = self._acquire_names(self._protocol(darkframes=value))
            self.assertEqual(names, ["I1", "I2"], msg=repr(value))

    def test_the_wash_is_still_performed(self):
        # Only the acquisition goes away — the wash it followed must stay,
        # or rounds would run into each other.
        with_dark = self._fluid_entries(self._protocol(darkframes=5))
        without = self._fluid_entries(self._protocol())
        self.assertEqual(with_dark.count("inject"), without.count("inject"))
        self.assertEqual(
            with_dark.count("pump_out"), without.count("pump_out")
        )

    def test_no_orphaned_waits_without_darkframes(self):
        # Dropping steps must not leave a 'wait for signal' whose signal was
        # removed with them — that would deadlock the run.
        protocol = self._protocol()
        signals = {
            e["value"]
            for e in self._entries(protocol)
            if e["$type"] == "signal"
        }
        waits = {
            e["value"]
            for e in self._entries(protocol)
            if e["$type"] == "wait for signal"
        }
        self.assertEqual(waits - signals, set())


class TestReagentVolumes(unittest.TestCase):
    """vol_reagent (before imaging) / vol_reagent_post (after imaging)."""

    @staticmethod
    def _exchange(**settings):
        from PycroFlow.schemas import validate_experiment_design

        design = {
            "base_name": "x",
            "save_dir": TEST_OUTPUT_DIR,
            "fluid": {
                "settings": {
                    "vol_wash": 200.0,
                    "reservoir_names": {2: "Buffer", 3: "I1"},
                    "special_names": {},
                    "experiment": {
                        "type": "Exchange",
                        "wash_buffer": "Buffer",
                        "imagers": ["I1"],
                    },
                    **settings,
                }
            },
            "img": {"settings": {"t_exp": 100.0, "frames": 10}},
        }
        design = validate_experiment_design(design).model_dump(by_alias=True)
        return pprot.ProtocolBuilder().build_protocol(design)

    @staticmethod
    def _injects(protocol):
        return [
            e
            for e in protocol["fluid"]["protocol_entries"]
            if e["$type"] == "inject"
        ]

    @staticmethod
    def _types(protocol):
        return [e["$type"] for e in protocol["fluid"]["protocol_entries"]]

    @staticmethod
    def _topup_design(**topup):
        from PycroFlow.schemas import validate_experiment_design

        experiment = {
            "type": "Exchange",
            "wash_buffer": "Buffer",
            "imagers": ["I1"],
        }
        experiment.update(topup)
        design = {
            "base_name": "x",
            "save_dir": TEST_OUTPUT_DIR,
            "fluid": {
                "settings": {
                    "vol_wash": 200.0,
                    "vol_reagent": 100.0,
                    "reservoir_names": {2: "Buffer", 3: "I1"},
                    "special_names": {},
                    "experiment": experiment,
                }
            },
            "img": {"settings": {"t_exp": 100.0, "frames": 10}},
        }
        design = validate_experiment_design(design).model_dump(by_alias=True)
        return pprot.ProtocolBuilder().build_protocol(design)

    def test_no_post_run_topup_by_default(self):
        proto = self._topup_design()  # final_topup defaults off
        self.assertFalse(
            any(
                e["$type"] == "inject" and e.get("extractionfactor") == 0
                for e in proto["fluid"]["protocol_entries"]
            )
        )

    def test_post_run_topup_injects_buffer_and_stays_in(self):
        from PycroFlow.schemas import check_runnable

        proto = self._topup_design(
            final_topup=True,
            final_topup_reservoir="Buffer",
            final_topup_volume=150.0,
        )
        injects = self._injects(proto)
        last = injects[-1]
        # Keep-wet top-up: Buffer (res 2), 150 µl, no extraction (stays in).
        self.assertEqual(last["reservoir_id"], 2)
        self.assertEqual(last["volume"], 150)
        self.assertEqual(last.get("extractionfactor"), 0)
        self.assertEqual(check_runnable(proto), [])

    def test_post_run_topup_defaults_to_wash_buffer_and_volume(self):
        # No reservoir / volume given -> wash buffer + vol_wash.
        proto = self._topup_design(final_topup=True)
        last = self._injects(proto)[-1]
        self.assertEqual(last["reservoir_id"], 2)  # Buffer
        self.assertEqual(last["volume"], 200)  # vol_wash

    def test_post_run_final_wash_precedes_topup(self):
        from PycroFlow.schemas import check_runnable

        proto = self._topup_design(final_topup=True, final_wash=True)
        # The final wash adds an extra Buffer inject before the keep-wet top-up.
        buffer_injects = [
            e for e in self._injects(proto) if e["reservoir_id"] == 2
        ]
        self.assertGreaterEqual(len(buffer_injects), 2)
        self.assertEqual(self._injects(proto)[-1].get("extractionfactor"), 0)
        self.assertEqual(check_runnable(proto), [])

    def test_vol_reagent_is_the_pre_imaging_inject(self):
        protocol = self._exchange(vol_reagent=120.0)
        # I1 is reservoir 3; its main pre-inject carries the vol_reagent volume.
        vols = [
            e["volume"]
            for e in self._injects(protocol)
            if e["reservoir_id"] == 3
        ]
        self.assertIn(120.0, vols)

    def test_vol_reagent_post_injects_after_acquisition(self):
        # With a post volume, an extra imager inject appears right after the
        # acquire (and not without it).
        without = self._exchange(vol_reagent=120.0)
        with_post = self._exchange(vol_reagent=120.0, vol_reagent_post=15.0)
        self.assertEqual(
            self._types(with_post).count("inject"),
            self._types(without).count("inject") + 1,
        )
        entries = with_post["fluid"]["protocol_entries"]
        types = [e["$type"] for e in entries]
        # The 15 µl top-up follows the imaging wait, i.e. after acquisition.
        post = [
            i
            for i, e in enumerate(entries)
            if e["$type"] == "inject" and e.get("volume") == 15.0
        ]
        self.assertEqual(len(post), 1)
        self.assertIn("wait for signal", types[: post[0]])

    def test_back_compat_vol_imager_post_drives_the_pre_inject(self):
        # Designs predating the split set vol_imager_post; it still feeds the
        # pre-inject (via fallback) and adds no post-inject.
        legacy = self._exchange(vol_imager_post=90.0)
        vols = [
            e["volume"]
            for e in self._injects(legacy)
            if e["reservoir_id"] == 3
        ]
        self.assertIn(90.0, vols)
        # No post-inject was introduced.
        self.assertNotIn(0.0, vols)
        modern = self._exchange(vol_reagent=90.0)
        self.assertEqual(
            self._types(legacy).count("inject"),
            self._types(modern).count("inject"),
        )

    def test_sph_resi_post_inject_after_each_acquisition(self):
        import os
        import yaml
        import PycroFlow
        from PycroFlow.schemas import validate_experiment_design

        path = os.path.join(
            os.path.dirname(PycroFlow.__file__),
            "examples",
            "sph_resi_6plex.yaml",
        )
        raw = yaml.safe_load(open(path))
        base = validate_experiment_design(raw).model_dump(by_alias=True)
        n_acq = sum(
            e["$type"] == "acquire"
            for e in pprot.ProtocolBuilder().build_protocol(base)["img"][
                "protocol_entries"
            ]
        )
        raw["fluid"]["settings"]["vol_reagent_post"] = 25
        withpost = validate_experiment_design(raw).model_dump(by_alias=True)
        proto = pprot.ProtocolBuilder().build_protocol(withpost)
        n_post = sum(
            e["$type"] == "inject" and e.get("volume") == 25
            for e in proto["fluid"]["protocol_entries"]
        )
        # One top-up per acquisition.
        self.assertEqual(n_post, n_acq)


class TestAirChase(unittest.TestCase):
    """Optional air-chase after imager / wash-buffer injections."""

    @staticmethod
    def _design(**experiment):
        from PycroFlow.schemas import validate_experiment_design

        exp = {
            "type": "Exchange",
            "wash_buffer": "Buffer",
            # Two rounds, so there is an inter-round wash to chase too.
            "imagers": ["I1", "I2"],
        }
        exp.update(experiment)
        design = {
            "base_name": "x",
            "save_dir": TEST_OUTPUT_DIR,
            "fluid": {
                "settings": {
                    "vol_wash": 200.0,
                    "vol_reagent": 100.0,
                    "reservoir_names": {2: "Buffer", 3: "I1", 4: "I2"},
                    "special_names": {},
                    "experiment": exp,
                }
            },
            "img": {"settings": {"t_exp": 100.0, "frames": 10}},
        }
        design = validate_experiment_design(design).model_dump(by_alias=True)
        return pprot.ProtocolBuilder().build_protocol(design)

    @staticmethod
    def _entries(proto):
        return proto["fluid"]["protocol_entries"]

    def test_no_air_chase_by_default(self):
        proto = self._design()
        self.assertNotIn(
            "air_chase", [e["$type"] for e in self._entries(proto)]
        )

    def test_air_chase_imager_follows_each_imager_inject(self):
        proto = self._design(air_chase_imager=True)
        entries = self._entries(proto)
        # Each imager inject (reservoir 3/4) is immediately followed by a chase.
        chases_after_imager = 0
        for i, e in enumerate(entries[:-1]):
            if e["$type"] == "inject" and e["reservoir_id"] in (3, 4):
                if entries[i + 1]["$type"] == "air_chase":
                    chases_after_imager += 1
        self.assertEqual(chases_after_imager, 2)  # one per imager round
        # No buffer chase was added (buffer flag off): every chase follows an
        # imager inject, so the chase count equals the imager-chase count.
        self.assertEqual(
            [e["$type"] for e in entries].count("air_chase"),
            chases_after_imager,
        )

    def test_air_chase_precedes_the_imaging_wait(self):
        # The chase must run before the fluid 'done flushing' signal so imaging
        # waits for the reagent to be fully delivered.
        proto = self._design(air_chase_imager=True)
        types = [e["$type"] for e in self._entries(proto)]
        first_chase = types.index("air_chase")
        # the signal that releases imaging comes after the chase
        self.assertIn("signal", types[first_chase:])

    def test_air_chase_buffer_follows_wash_injects(self):
        proto = self._design(air_chase_buffer=True)
        entries = self._entries(proto)
        chases_after_buffer = 0
        for i, e in enumerate(entries[:-1]):
            if e["$type"] == "inject" and e["reservoir_id"] == 2:
                if entries[i + 1]["$type"] == "air_chase":
                    chases_after_buffer += 1
        self.assertGreaterEqual(chases_after_buffer, 1)
        # Imager injects were NOT chased (imager flag off).
        for i, e in enumerate(entries[:-1]):
            if e["$type"] == "inject" and e["reservoir_id"] in (3, 4):
                self.assertNotEqual(entries[i + 1]["$type"], "air_chase")

    def test_air_chase_entries_validate(self):
        from PycroFlow.schemas import check_runnable

        proto = self._design(air_chase_imager=True, air_chase_buffer=True)
        self.assertIn("air_chase", [e["$type"] for e in self._entries(proto)])
        self.assertEqual(check_runnable(proto), [])
