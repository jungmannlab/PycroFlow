import os
import unittest
from unittest.mock import MagicMock, patch
import logging

import PycroFlow.imaging as pim
from PycroFlow.tests import TEST_OUTPUT_DIR

logger = logging.getLogger(__name__)


def _make_config():
    return {
        "save_dir": TEST_OUTPUT_DIR,
        "base_name": "AutomationTest_R2R4",
        # ImagingSystem.__init__ seeds a PFS log from these tags via the
        # (mocked) Core; values are irrelevant, only the keys must exist.
        "pfs_pars": {
            "tag_pfs": "PFSOffset",
            "tag_zdrive": "ZDrive",
            "tag_status": "PFS",
            "prop_status": "PFS Status",
            "prop_state": "PFS in Range",
        },
    }


def _make_protocol():
    return {
        "parameters": {
            "show_progress": False,
            "show_display": True,
            "close_display_after_acquisition": True,
        },
        "protocol_entries": [
            {
                "$type": "acquire",
                "frames": 10,
                "t_exp": 100,
                "message": "round_1",
            },
        ],
    }


class TestImaging(unittest.TestCase):
    """Exercise ImagingSystem with the pycromanager / MM Core surface mocked.

    ``imaging.py`` binds ``Acquisition`` / ``multi_d_acquisition_events`` at
    import time (``from pycromanager import ...``) and pulls Core/Studio from
    ``services.mm_core``. We therefore patch those names *where they are used*
    rather than reaching into ``pycromanager`` submodules (whose layout is a
    vendor detail — the old ``pycromanager.acquisitions`` path no longer
    exists, which is what made this test error in setUp).
    """

    def setUp(self):
        # Acquisition is used as a context manager; MagicMock supports the
        # protocol out of the box (__enter__/__exit__ return MagicMocks).
        self.mock_acquisition = patch("PycroFlow.imaging.Acquisition").start()
        self.addCleanup(patch.stopall)
        patch(
            "PycroFlow.imaging.multi_d_acquisition_events", return_value=[None]
        ).start()

        # Avoid touching a real Micro-Manager: hand back mock Core/Studio and
        # neutralize the filesystem MM-Core lock.
        self.mock_core = MagicMock(name="core")
        # PFS property reads: a healthy status so engage_pfs() settles at once
        # (a bare MagicMock status reads as unhealthy and would spin the
        # engage_pfs timeout). Position reads return a number.
        self.mock_core.get_property.return_value = "Locked in Focus"
        self.mock_core.get_position.return_value = 100.0
        self.mock_studio = MagicMock(name="studio")
        patch(
            "PycroFlow.services.mm_core.get_core", return_value=self.mock_core
        ).start()
        patch(
            "PycroFlow.services.mm_core.get_studio",
            return_value=self.mock_studio,
        ).start()
        patch("PycroFlow.imaging.MmCoreLock").start()

    def test_01_construction(self):
        """ImagingSystem constructs + self-tests WITHOUT creating a run folder.

        The run folder is resolved + created at run start (prepare_savedir),
        not at connect, so a mere connect no longer writes into save_dir.
        """
        isy = pim.ImagingSystem(_make_config())
        isy._assign_protocol(_make_protocol())
        # __init__ runs test_acquisition(), which opens one Acquisition.
        self.assertTrue(self.mock_acquisition.called)
        # Nothing created at connect; it resolves at run start.
        self.assertFalse(isy._savedir_ready)
        run_dir = isy.prepare_savedir()
        self.assertTrue(os.path.isdir(run_dir))
        self.assertEqual(isy.config["save_dir"], run_dir)

    def test_self_test_timeout_does_not_block_connect(self):
        """A hanging self-test acquisition must not hang connect (watchdog)."""
        import threading
        import time

        release = threading.Event()

        def _hang(self):
            # Safety cap so a regression can't hang CI forever; a working
            # watchdog returns long before this.
            release.wait(3.0)
            return 0

        cfg = _make_config()
        cfg["test_acquisition_timeout_s"] = 0.3
        try:
            with patch.object(
                pim.ImagingSystem, "_run_test_acquisition", _hang
            ):
                start = time.monotonic()
                isy = pim.ImagingSystem(cfg)
                elapsed = time.monotonic() - start
        finally:
            release.set()
        # Connect finished despite the self-test hanging, and did NOT wait for
        # the full 3s hang — the 0.3s watchdog let it proceed.
        self.assertIsNotNone(isy.core)
        self.assertLess(elapsed, 2.0)

    def test_self_test_skipped_when_timeout_zero(self):
        """imaging.test_acquisition_timeout_s == 0 skips the self-test."""
        cfg = _make_config()
        cfg["test_acquisition_timeout_s"] = 0
        with patch.object(
            pim.ImagingSystem, "_run_test_acquisition"
        ) as run_test:
            pim.ImagingSystem(cfg)
        run_test.assert_not_called()

    def test_live_state_reads_focus_and_stage(self):
        """live_state() snapshots PFS / z / xy / exposure from the Core."""
        self.mock_core.get_exposure.return_value = 100.0
        self.mock_core.get_x_position.return_value = 1.0
        self.mock_core.get_y_position.return_value = 2.0
        isy = pim.ImagingSystem(_make_config())
        st = isy.live_state()
        self.assertEqual(st["pfs_status"], "Locked in Focus")
        self.assertEqual(st["pfs_offset"], 100.0)
        self.assertEqual(st["zdrive"], 100.0)
        self.assertEqual(st["xy"], (1.0, 2.0))
        self.assertEqual(st["exposure"], 100.0)
        self.assertIn("acquiring", st)

    def test_live_state_never_raises_on_bad_core(self):
        """A Core whose reads raise yields None fields, not an exception."""
        isy = pim.ImagingSystem(_make_config())
        self.mock_core.get_position.side_effect = RuntimeError("zmq down")
        self.mock_core.get_property.side_effect = RuntimeError("zmq down")
        st = isy.live_state()
        self.assertIsNone(st["pfs_status"])
        self.assertIsNone(st["zdrive"])

    def test_record_movie_engages_pfs(self):
        """Every acquisition engages+settles PFS (single-FOV path too)."""
        isy = pim.ImagingSystem(_make_config())
        isy._assign_protocol(_make_protocol())
        self.mock_core.set_property.reset_mock()
        isy.record_movie(
            TEST_OUTPUT_DIR, "m", "m", {"frames": 10, "t_exp": 100}
        )
        self.mock_core.set_property.assert_any_call(
            "PFS", "PFS in Range", "On"
        )

    def test_record_movie_can_skip_pfs_engage(self):
        """imaging.engage_pfs == False leaves PFS untouched by the acquisition."""
        cfg = _make_config()
        cfg["engage_pfs"] = False
        isy = pim.ImagingSystem(cfg)
        isy._assign_protocol(_make_protocol())
        self.mock_core.set_property.reset_mock()
        isy.record_movie(
            TEST_OUTPUT_DIR, "m2", "m2", {"frames": 10, "t_exp": 100}
        )
        engaged = [
            c
            for c in self.mock_core.set_property.call_args_list
            if "On" in c.args
        ]
        self.assertEqual(engaged, [])

    def test_set_pfs_offset_writes_the_offset(self):
        isy = pim.ImagingSystem(_make_config())
        self.mock_core.set_position.reset_mock()
        isy.set_pfs_offset(123.0)
        self.mock_core.set_position.assert_called_with("PFSOffset", 123.0)

    def test_run_start_snapshot_captured_at_run_start(self):
        """prepare_savedir() snapshots focus/stage; it surfaces in the state."""
        isy = pim.ImagingSystem(_make_config())
        self.assertIsNone(isy.run_start_state)
        isy.prepare_savedir()
        self.assertIsNotNone(isy.run_start_state)
        self.assertEqual(isy.run_start_state["zdrive"], 100.0)
        self.assertEqual(isy.run_start_state["pfs_offset"], 100.0)
        # Exposed to the GUI via live_state() and cached_state().
        self.assertEqual(isy.live_state()["run_start"]["zdrive"], 100.0)
        self.assertEqual(isy.cached_state()["run_start"]["zdrive"], 100.0)

    def test_prepare_savedir_appends_when_folder_exists(self):
        """An existing target folder gets the first free _1/_2 suffix rather
        than erroring — so running into one save_dir twice never collides."""
        import types

        name = "savedir_collision_test"

        def make():
            o = types.SimpleNamespace(
                config={"save_dir": TEST_OUTPUT_DIR, "base_name": name}
            )
            return pim.ImagingSystem.prepare_savedir(o)

        p0, p1, p2 = make(), make(), make()
        self.assertEqual(p0, os.path.join(TEST_OUTPUT_DIR, name))
        self.assertEqual(p1, os.path.join(TEST_OUTPUT_DIR, name + "_1"))
        self.assertEqual(p2, os.path.join(TEST_OUTPUT_DIR, name + "_2"))
        for p in (p0, p1, p2):
            self.assertTrue(os.path.isdir(p))

    def test_prepare_savedir_redirects_to_the_live_design(self):
        """prepare_savedir(save_dir, base_name) writes under the NEW location,
        not the one bound at connect — the stale-save_dir fix."""
        isy = pim.ImagingSystem(_make_config())
        new_root = os.path.join(TEST_OUTPUT_DIR, "redirected_root")
        run_dir = isy.prepare_savedir(new_root, "edited_name")
        self.assertEqual(run_dir, os.path.join(new_root, "edited_name"))
        self.assertTrue(os.path.isdir(run_dir))
        self.assertEqual(isy.config["save_dir"], run_dir)

    def test_02(self):
        """Executing an 'acquire' entry drives a pycromanager Acquisition."""
        isy = pim.ImagingSystem(_make_config())
        isy._assign_protocol(_make_protocol())

        calls_before = self.mock_acquisition.call_count
        isy.execute_protocol_entry(0)

        # The acquire entry opened a further Acquisition and set the exposure
        # to the entry's t_exp.
        self.assertGreater(self.mock_acquisition.call_count, calls_before)
        self.mock_core.set_exposure.assert_any_call(100)
        # The dataset name drops the old 'prtclstep{i}' prefix (here the entry
        # has no structured fields, so it falls back to the message), and its
        # PFS log lands under supporting_data/ rather than beside the movie.
        pfs_log = os.path.join(
            isy.config["save_dir"],
            "supporting_data",
            "round_1_pfs.xlsx",
        )
        self.assertTrue(os.path.isfile(pfs_log))

    def test_monitoring_acquire_arms_subtitle_overlay(self):
        """A monitoring acquire entry arms the frame subtitle; a plain one
        does not."""
        isy = pim.ImagingSystem(_make_config())
        proto = _make_protocol()
        proto["protocol_entries"] = [
            {
                "$type": "acquire",
                "frames": 5,
                "t_exp": 100,
                "message": "round_monitor-x",
                "name": "imager1 (wash monitor)",
                "monitoring": True,
            },
            {"$type": "acquire", "frames": 5, "t_exp": 100, "message": "sci"},
        ]
        isy._assign_protocol(proto)
        # Stub the actual recording — we only care about the overlay arming.
        isy.do_all_recordings = lambda *a, **k: None
        isy.prepare_savedir = lambda *a, **k: None
        isy._savedir_ready = True

        isy.execute_protocol_entry(0)
        self.assertIsNotNone(isy._monitor_overlay)
        self.assertEqual(
            isy._monitor_overlay["label"], "imager1 (wash monitor)"
        )
        # A subsequent scientific acquire disarms it.
        isy.execute_protocol_entry(1)
        self.assertIsNone(isy._monitor_overlay)

    def test_image_process_fn_overlays_monitor_frames_only(self):
        """image_process_fn burns the subtitle into monitor frames and leaves
        scientific frames byte-identical."""
        import time
        import queue
        import numpy as np

        isy = pim.ImagingSystem(_make_config())
        isy._assign_protocol(_make_protocol())
        isy.curr_frame = 1  # skip the every-100th-frame PFS branch
        frame = np.zeros((64, 64), dtype=np.uint16)

        # No overlay armed -> the frame is returned untouched.
        isy._monitor_overlay = None
        out, _ = isy.image_process_fn(frame.copy(), {}, queue.Queue())
        self.assertTrue(np.array_equal(out, frame))

        # Overlay armed -> a subtitle is burned into the bottom of the frame.
        isy._monitor_overlay = {
            "label": "imager1 (wash monitor)",
            "start": time.time(),
        }
        out2, _ = isy.image_process_fn(frame.copy(), {}, queue.Queue())
        self.assertEqual(out2.shape, frame.shape)
        self.assertEqual(out2.dtype, frame.dtype)
        self.assertFalse(np.array_equal(out2, frame))
        self.assertTrue(np.array_equal(out2[:30], frame[:30]))  # top untouched


class TestResultsLayout(unittest.TestCase):
    """The dataset-folder naming / supporting-data planner (pure, no MM)."""

    SD = "/run"
    SUP = "/run/supporting_data"

    def _plan(self, pentry, n, structure="flat", tmpl="round{round}_{name}"):
        return pim.plan_acquisition_targets(
            pentry,
            save_dir=self.SD,
            supporting_dir=self.SUP,
            n_positions=n,
            folder_structure=structure,
            filename_template=tmpl,
        )

    def _main(self, **kw):
        e = {
            "$type": "acquire",
            "round": 0,
            "target": "ALFA-L1",
            "role": "acquisition",
            "message": "round_img-0-ALFA-L1",
        }
        e.update(kw)
        return e

    def test_single_position_has_no_pos_suffix_or_subfolder(self):
        # One (or zero) position -> no _posN suffix and no position sub-folder.
        for n in (0, 1):
            self.assertEqual(
                self._plan(self._main(), n),
                [(self.SD, "round0_ALFA-L1", "round0_ALFA-L1")],
            )

    def test_flat_multi_position_suffixes_pos(self):
        got = self._plan(self._main(), 2)
        self.assertEqual(
            got,
            [
                (self.SD, "round0_ALFA-L1_pos0", "round0_ALFA-L1_pos0"),
                (self.SD, "round0_ALFA-L1_pos1", "round0_ALFA-L1_pos1"),
            ],
        )

    def test_by_round_nests_positions_under_round(self):
        got = self._plan(self._main(), 2, "by_round")
        self.assertEqual(got[0][0], os.path.join(self.SD, "round0_ALFA-L1"))
        self.assertEqual(got[0][1], "pos0")
        # PFS log keeps a flat, unique name so logs never collide.
        self.assertEqual(got[1][2], "round0_ALFA-L1_pos1")

    def test_by_position_nests_rounds_under_position(self):
        got = self._plan(self._main(), 2, "by_position")
        self.assertEqual(got[0][0], os.path.join(self.SD, "pos0"))
        self.assertEqual(got[0][1], "round0_ALFA-L1")

    def test_dark_and_monitor_go_to_supporting_data(self):
        dark = self._plan(self._main(role="dark"), 1)
        self.assertEqual(dark[0][0], self.SUP)
        mon = self._plan(self._main(role="monitor"), 1)
        self.assertEqual(mon[0][0], self.SUP)

    def test_dark_name_is_disambiguated_from_main(self):
        # Default template omits {role}; the main and dark acquire of one round
        # share round+target, so a dark movie's dataset/PFS/FOV name must be
        # role-prefixed or its PFS log would overwrite the main movie's.
        main = self._plan(self._main(), 1)[0]
        dark = self._plan(self._main(role="dark"), 1)[0]
        self.assertEqual(main[1], "round0_ALFA-L1")
        self.assertEqual(dark[1], "dark_round0_ALFA-L1")
        # The PFS basename (third element / FOV id) differs too.
        self.assertNotEqual(main[2], dark[2])

    def test_role_in_template_is_not_double_prefixed(self):
        # When the template already places {role}, no extra role_ prefix.
        got = self._plan(
            self._main(role="dark"), 1, "flat", "{role}_round{round}_{name}"
        )
        self.assertEqual(got[0][1], "dark_round0_ALFA-L1")

    def test_legacy_entry_without_fields_falls_back_to_message(self):
        legacy = {"$type": "acquire", "message": "round_img-3-foo"}
        self.assertEqual(
            self._plan(legacy, 1),
            [(self.SD, "round_img-3-foo", "round_img-3-foo")],
        )

    def test_template_placeholders_and_no_double_pos(self):
        name = pim.format_acquisition_name(
            self._main(), "{role}_round{round}_{name}"
        )
        self.assertEqual(name, "acquisition_round0_ALFA-L1")
        # A {pos} in the template is used as-is, not doubled by a _posN suffix.
        got = self._plan(self._main(), 2, "flat", "r{round}_{name}_p{pos}")
        self.assertEqual(got[0][1], "r0_ALFA-L1_p0")


if __name__ == "__main__":
    unittest.main()
