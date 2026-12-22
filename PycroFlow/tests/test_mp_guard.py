"""Tests for the frozen-build multiprocessing re-exec guard."""

import os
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


class GuardFrozenChildTest(unittest.TestCase):
    def setUp(self):
        # Isolate the ownership sentinel for each test.
        self._saved = os.environ.pop(_mp_guard._OWNER_ENV, None)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop(_mp_guard._OWNER_ENV, None)
        else:
            os.environ[_mp_guard._OWNER_ENV] = self._saved

    def test_not_frozen_is_a_noop(self):
        # Even a helper-looking argv must not exec/exit when not frozen.
        argv = ["x", "-c", "raise RuntimeError('multiprocessing')"]
        _mp_guard.guard_frozen_child(argv=argv, frozen=False)
        self.assertNotIn(_mp_guard._OWNER_ENV, os.environ)

    def test_frozen_main_claims_ownership(self):
        _mp_guard.guard_frozen_child(argv=["pycroflow-gui.exe"], frozen=True)
        self.assertEqual(
            os.environ.get(_mp_guard._OWNER_ENV), str(os.getpid())
        )

    def test_frozen_owner_already_us_is_idempotent(self):
        os.environ[_mp_guard._OWNER_ENV] = str(os.getpid())
        # Same pid -> not a child, must return without exiting.
        _mp_guard.guard_frozen_child(argv=["pycroflow-gui.exe"], frozen=True)

    def test_frozen_tracker_helper_runs_code_and_exits(self):
        argv = ["x", "-c", "GUARD_RAN = 1  # multiprocessing"]
        with self.assertRaises(SystemExit) as ctx:
            _mp_guard.guard_frozen_child(argv=argv, frozen=True)
        self.assertEqual(ctx.exception.code, 0)

    def test_frozen_child_with_foreign_owner_bails(self):
        # An inherited owner env with a different pid => this is a re-exec.
        os.environ[_mp_guard._OWNER_ENV] = str(os.getpid() + 1)
        with self.assertRaises(SystemExit) as ctx:
            _mp_guard.guard_frozen_child(
                argv=["pycroflow-gui.exe"], frozen=True
            )
        self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
