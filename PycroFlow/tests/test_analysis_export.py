"""Tests for the picasso-workflow analysis-folder generator."""

import os
import unittest

import yaml

from PycroFlow import analysis_export as ax
from PycroFlow.tests import TEST_OUTPUT_DIR


class RenderTest(unittest.TestCase):
    TAGS = ["cell 1_round1_R1", "cell 1_round2_R2", "cell 1_round3_R3"]
    PATHS = ["/data/run/round1_R1", "/data/run/round2_R2", "/data/run/r3.tif"]

    def test_start_workflow_is_valid_python(self):
        src = ax.render_start_workflow(self.TAGS, self.PATHS, aggregate=True)
        compile(src, "start_workflow.py", "exec")  # must parse

    def test_start_workflow_has_expected_modules_and_datasets(self):
        src = ax.render_start_workflow(self.TAGS, self.PATHS, aggregate=True)
        for module in (
            "analysis_documentation",
            "load_dataset_movie",
            "picasso_localize",
            "picasso_undrift_rcc",
            "picasso_undrift_aim",
            "save_single_dataset",
            "load_datasets_to_aggregate",
            "align_channels",
            "save_datasets_aggregated",
        ):
            self.assertIn(module, src)
        self.assertIn("AggregationWorkflowCoordinator", src)
        self.assertIn("#tags", src)
        self.assertIn(self.TAGS[0], src)
        self.assertIn(self.PATHS[0], src)
        self.assertIn(
            "run_analysis(workflow_modules_sgl, " "workflow_modules_agg)", src
        )

    def test_single_only_uses_single_coordinator(self):
        src = ax.render_start_workflow(self.TAGS, self.PATHS, aggregate=False)
        self.assertIn("SingleWorkflowCoordinator", src)
        self.assertNotIn("workflow_modules_agg", src)
        self.assertIn("run_analysis(workflow_modules_sgl)", src)

    def test_aggregation_references_save_single_dataset_index(self):
        # save_single_dataset is the 6th sgl module (index 5) -> 05_...
        agg = ax.aggregation_modules()
        load = dict(agg)["load_datasets_to_aggregate"]
        self.assertIn("05_save_single_dataset", load["filepaths"][1])

    def test_src_loc_info_is_a_bare_dict(self):
        # Must be a mapping, not a list — the picasso-workflow GUI loader
        # requires isinstance(yaml.safe_load(f), dict) and ignores a list.
        info = ax.src_loc_info(self.TAGS, self.PATHS)
        self.assertIsInstance(info, dict)
        self.assertEqual(info["#tags"], self.TAGS)
        self.assertEqual(info["filepath"], self.PATHS)


class WriteFolderTest(unittest.TestCase):
    def setUp(self):
        self.out = os.path.join(TEST_OUTPUT_DIR, "pw_export_test")
        for f in ("start_workflow.py", "src_loc.yaml"):
            p = os.path.join(self.out, f)
            if os.path.exists(p):
                os.remove(p)

    def test_writes_both_files_loadable(self):
        tags = ["cell 1_a", "cell 1_b"]
        paths = ["/data/a.ome.tif", "/data/b.ome.tif"]
        ax.write_analysis_folder(self.out, tags, paths, aggregate=True)
        wf = os.path.join(self.out, "start_workflow.py")
        yml = os.path.join(self.out, "src_loc.yaml")
        self.assertTrue(os.path.isfile(wf))
        self.assertTrue(os.path.isfile(yml))
        with open(wf) as f:
            compile(f.read(), wf, "exec")
        with open(yml) as f:
            loaded = yaml.safe_load(f)
        # The picasso-workflow GUI folder loader requires a dict here, not a
        # list — a list leaves the dataset table empty.
        self.assertIsInstance(loaded, dict)
        self.assertEqual(loaded["#tags"], tags)
        self.assertEqual(loaded["filepath"], paths)

    def test_overwrite_guard(self):
        tags, paths = ["cell 1_a"], ["/data/a.tif"]
        ax.write_analysis_folder(self.out, tags, paths)
        wf = os.path.join(self.out, "start_workflow.py")
        with open(wf, "a") as f:
            f.write("\n# operator edit\n")
        # Re-export without overwrite must NOT clobber the edit.
        ax.write_analysis_folder(self.out, tags, paths, overwrite=False)
        with open(wf) as f:
            self.assertIn("# operator edit", f.read())
        # With overwrite it is replaced.
        ax.write_analysis_folder(self.out, tags, paths, overwrite=True)
        with open(wf) as f:
            self.assertNotIn("# operator edit", f.read())

    def test_length_mismatch_raises(self):
        with self.assertRaises(ValueError):
            ax.write_analysis_folder(self.out, ["a"], ["x", "y"])

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            ax.write_analysis_folder(self.out, [], [])


class DeriveFromRunTest(unittest.TestCase):
    def test_scans_datasets_skips_supporting_and_analysis(self):
        run = os.path.join(TEST_OUTPUT_DIR, "pw_run_scan")
        d1 = os.path.join(run, "round1_R1_1")
        os.makedirs(d1, exist_ok=True)
        # pycromanager dataset: first chunk + a later chunk + a non-image file.
        open(os.path.join(d1, "round1_R1_NDTiffStack.tif"), "w").close()
        open(os.path.join(d1, "round1_R1_NDTiffStack_1.tif"), "w").close()
        open(os.path.join(d1, "display_settings.json"), "w").close()
        os.makedirs(os.path.join(run, "round2_R2_1"), exist_ok=True)
        os.makedirs(os.path.join(run, "supporting_data"), exist_ok=True)
        os.makedirs(os.path.join(run, "analysis"), exist_ok=True)
        open(os.path.join(run, "round3_R3.ome.tif"), "w").close()
        tags, paths = ax.analysis_targets_from_run(run, dataset_name="cell 1")
        # The channel part carries no underscore (picasso-workflow splits the
        # tag on its last "_"), so every channel shares the "cell 1" dataset.
        self.assertEqual(
            tags,
            ["cell 1_round1-R1-1", "cell 1_round2-R2-1", "cell 1_round3-R3"],
        )
        # A dataset folder points at the FIRST NDTiffStack file (not the folder,
        # not the _1 chunk).
        self.assertEqual(
            paths[0], os.path.join(d1, "round1_R1_NDTiffStack.tif")
        )
        # A folder with no image file falls back to the folder path.
        self.assertEqual(paths[1], os.path.join(run, "round2_R2_1"))
        self.assertTrue(all(p.startswith(run) for p in paths))
        self.assertFalse(any("supporting_data" in p for p in paths))

    def test_export_from_run_writes_folder(self):
        run = os.path.join(TEST_OUTPUT_DIR, "pw_run_export")
        os.makedirs(os.path.join(run, "round1_R1"), exist_ok=True)
        out = ax.export_from_run(run, overwrite=True)
        self.assertEqual(out, os.path.join(run, "analysis"))
        self.assertTrue(os.path.isfile(os.path.join(out, "start_workflow.py")))

    def test_export_from_empty_run_is_noop(self):
        run = os.path.join(TEST_OUTPUT_DIR, "pw_run_empty")
        os.makedirs(run, exist_ok=True)
        self.assertIsNone(ax.export_from_run(run))

    def test_no_positions_is_one_dataset_with_round_channels(self):
        # A multi-round run WITHOUT positions must export as ONE dataset
        # (cell 1) whose channels are the imager rounds — not one dataset per
        # round.
        run = os.path.join(TEST_OUTPUT_DIR, "pw_run_4plex")
        for name in (
            "round0_R1-Mito_1",
            "round1_LifeAct_1",
            "round2_R4-NPC_1",
            "round3_R1-Mito_1",
        ):
            os.makedirs(os.path.join(run, name), exist_ok=True)
        groups = ax.analysis_groups_from_run(run, dataset_name="cell 1")
        self.assertEqual(len(groups), 1)
        label, tags, _ = groups[0]
        self.assertIsNone(label)
        self.assertEqual(len(tags), 4)  # four channels in one dataset
        # Writes a single analysis/ whose src_loc is a GUI-loadable dict.
        out = ax.export_from_run(run, overwrite=True)
        self.assertEqual(out, os.path.join(run, "analysis"))
        with open(os.path.join(out, "src_loc.yaml")) as f:
            loaded = yaml.safe_load(f)
        self.assertIsInstance(loaded, dict)
        self.assertEqual(len(loaded["#tags"]), 4)

    def test_positions_split_into_one_folder_per_position(self):
        # A run WITH positions (flat ``_pos<N>`` layout) exports one dataset
        # per position, each with the rounds as channels.
        run = os.path.join(TEST_OUTPUT_DIR, "pw_run_pos")
        for pos in (0, 1):
            for r, name in ((0, "R1-Mito"), (1, "LifeAct"), (2, "R4-NPC")):
                folder = "round{}_{}_pos{}_1".format(r, name, pos)
                os.makedirs(os.path.join(run, folder), exist_ok=True)
        groups = ax.analysis_groups_from_run(run, dataset_name="cell 1")
        self.assertEqual([g[0] for g in groups], ["pos0", "pos1"])
        # Same round at different positions -> same channel tag within its FOV.
        self.assertEqual(groups[0][1], groups[1][1])
        self.assertEqual(len(groups[0][1]), 3)
        out = ax.export_from_run(run, overwrite=True)
        self.assertEqual(out, os.path.join(run, "analysis"))
        self.assertEqual(sorted(os.listdir(out)), ["pos0", "pos1"])
        for sub in ("pos0", "pos1"):
            with open(os.path.join(out, sub, "src_loc.yaml")) as f:
                loaded = yaml.safe_load(f)
            self.assertIsInstance(loaded, dict)
            self.assertEqual(len(loaded["#tags"]), 3)

    def _mk_dataset(self, *parts):
        d = os.path.join(*parts)
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "x_NDTiffStack.tif"), "w").close()

    def test_nested_by_position_layout_groups_by_position(self):
        # pos<N>/<round> nesting: one group per position, rounds as channels.
        run = os.path.join(TEST_OUTPUT_DIR, "pw_run_bypos")
        for pos in (0, 1):
            for rnd in ("round0_R1", "round1_R2"):
                self._mk_dataset(run, "pos{}".format(pos), rnd)
        groups = ax.analysis_groups_from_run(run, dataset_name="cell 1")
        self.assertEqual([g[0] for g in groups], ["pos0", "pos1"])
        self.assertEqual(
            groups[0][1], ["cell 1_round0-R1", "cell 1_round1-R2"]
        )

    def test_nested_by_round_layout_groups_by_position(self):
        # <round>/pos<N> nesting: still grouped by position, not by round.
        run = os.path.join(TEST_OUTPUT_DIR, "pw_run_byround")
        for rnd in ("round0_R1", "round1_R2"):
            for pos in (0, 1):
                self._mk_dataset(run, rnd, "pos{}".format(pos))
        groups = ax.analysis_groups_from_run(run, dataset_name="cell 1")
        self.assertEqual([g[0] for g in groups], ["pos0", "pos1"])
        self.assertEqual(len(groups[0][1]), 2)

    def test_unpositioned_datasets_not_dropped_in_multiposition_run(self):
        # A tag-less dataset alongside positioned ones must be exported, not
        # silently dropped.
        run = os.path.join(TEST_OUTPUT_DIR, "pw_run_mixed")
        for pos in (0, 1):
            self._mk_dataset(run, "round0_R1_pos{}_1".format(pos))
        self._mk_dataset(run, "reference_1")
        groups = ax.analysis_groups_from_run(run, dataset_name="cell 1")
        labels = [g[0] for g in groups]
        self.assertEqual(labels, ["pos0", "pos1", "unpositioned"])
        self.assertEqual(groups[-1][1], ["cell 1_reference-1"])

    def test_tags_split_into_one_dataset_with_channels(self):
        # picasso-workflow groups a flat tag list into datasets by splitting
        # each tag on its LAST "_". A no-position multi-round run must therefore
        # produce tags that all share ONE dataset prefix with distinct,
        # underscore-free channels (regression for "loads as N datasets").
        run = os.path.join(TEST_OUTPUT_DIR, "pw_run_tagsplit")
        for name in ("round0_R1-Mito_1", "round1_LifeAct_1"):
            os.makedirs(os.path.join(run, name), exist_ok=True)
        ((_, tags, _),) = ax.analysis_groups_from_run(
            run, dataset_name="cell 1"
        )
        datasets = {t.rsplit("_", 1)[0] for t in tags}
        channels = [t.rsplit("_", 1)[1] for t in tags]
        self.assertEqual(datasets, {"cell 1"})  # one dataset
        self.assertEqual(len(set(channels)), 2)  # two distinct channels
        self.assertTrue(all("_" not in ch for ch in channels))


class ServiceExportTest(unittest.TestCase):
    def test_export_from_last_run_dir(self):
        import types

        from PycroFlow.services import SystemService

        run = os.path.join(TEST_OUTPUT_DIR, "pw_svc_run")
        os.makedirs(os.path.join(run, "round1_R1"), exist_ok=True)
        svc = SystemService()
        svc.imaging_system = types.SimpleNamespace(config={"save_dir": run})
        self.assertEqual(svc.run_output_dir(), run)
        out = svc.export_analysis_folder(overwrite=True)
        self.assertEqual(out, os.path.join(run, "analysis"))
        self.assertTrue(os.path.isfile(os.path.join(out, "start_workflow.py")))

    def test_no_imaging_or_dir_returns_none(self):
        from PycroFlow.services import SystemService

        svc = SystemService()
        self.assertIsNone(svc.run_output_dir())
        self.assertIsNone(svc.export_analysis_folder())


if __name__ == "__main__":
    unittest.main()
