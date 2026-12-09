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
        self.assertEqual(
            tags,
            ["cell 1_round1_R1_1", "cell 1_round2_R2_1", "cell 1_round3_R3"],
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
