"""Tests for the frozen-build multiprocessing re-exec guard."""

import unittest

from PycroFlow import _mp_guard


class ResourceTrackerCodeTest(unittest.TestCase):
    def test_normal_launch_has_no_c_flag(self):
        self.assertIsNone(
            _mp_guard.resource_tracker_code(["pycroflow-gui.exe"])
        )
        self.assertIsNone(
            _mp_guard.resource_tracker_code(
                ["pycroflow-gui.exe", "--selfcheck"]
            )
        )

    def test_resource_tracker_invocation_is_detected(self):
        # The real shape: interpreter flags may precede -c.
        argv = [
            "pycroflow-gui.exe",
            "-E",
            "-s",
            "-c",
            "from multiprocessing.resource_tracker import main;main(7)",
        ]
        self.assertEqual(
            _mp_guard.resource_tracker_code(argv),
            "from multiprocessing.resource_tracker import main;main(7)",
        )

    def test_unrelated_c_code_is_ignored(self):
        argv = ["pycroflow-gui.exe", "-c", "print('hello')"]
        self.assertIsNone(_mp_guard.resource_tracker_code(argv))


class InstallTest(unittest.TestCase):
    def test_not_frozen_is_a_noop(self):
        # Even a helper-looking argv must not exec/exit when not frozen.
        argv = ["x", "-c", "raise RuntimeError('multiprocessing')"]
        # Should return normally (no SystemExit, no RuntimeError).
        _mp_guard.install(argv=argv, frozen=False)

    def test_normal_frozen_launch_is_a_noop(self):
        _mp_guard.install(argv=["pycroflow-gui.exe"], frozen=True)

    def test_frozen_helper_runs_code_and_exits(self):
        # A frozen -c helper launch runs the payload and exits (never the GUI).
        argv = ["x", "-c", "GUARD_RAN = 1  # multiprocessing"]
        with self.assertRaises(SystemExit) as ctx:
            _mp_guard.install(argv=argv, frozen=True)
        self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
