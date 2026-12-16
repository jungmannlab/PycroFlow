"""Tests for registry setup stamping (setup_acquisition_fields).

Content-addresses the active microscope setup onto the acquisition_run record
(microscope_id + full config_yaml + a SHA-256 "version"), best-effort.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PycroFlow import configs
from PycroFlow.live_analysis.registry_payload import (
    build_fov_payload,
    register_setup_config_fields,
    setup_acquisition_fields,
)


class _FakeSyncClient:
    """Records register_setup_config calls; returns a configurable id."""

    def __init__(self, resp=None, raises=None):
        self._resp = resp
        self._raises = raises
        self.calls = []

    def register_setup_config(self, **fields):
        self.calls.append(fields)
        if self._raises is not None:
            raise self._raises
        return self._resp


class TestSetupAcquisitionFields(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="pf-stamp-")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        p = mock.patch.dict(os.environ, {"PYCROFLOW_SETUPS_DIR": self._tmp})
        p.start()
        self.addCleanup(p.stop)

    def test_empty_or_unknown_name_is_noop(self):
        self.assertEqual(setup_acquisition_fields(None), {})
        self.assertEqual(setup_acquisition_fields(""), {})
        self.assertEqual(setup_acquisition_fields("NoSuchRig"), {})

    def test_stamps_name_yaml_and_hash(self):
        configs.save_setup("Rig", {"setup": "Rig", "emulated": False})
        text = Path(configs.setup_path("Rig")).read_text(encoding="utf-8")
        fields = setup_acquisition_fields("Rig")
        self.assertEqual(fields["microscope_id"], "Rig")
        self.assertEqual(fields["config_yaml"], text)
        self.assertEqual(
            fields["extra"]["setup_sha256"],
            hashlib.sha256(text.encode("utf-8")).hexdigest(),
        )

    def test_hash_changes_with_content(self):
        configs.save_setup("Rig", {"setup": "Rig", "n": 1})
        h1 = setup_acquisition_fields("Rig")["extra"]["setup_sha256"]
        configs.save_setup("Rig", {"setup": "Rig", "n": 2})
        h2 = setup_acquisition_fields("Rig")["extra"]["setup_sha256"]
        self.assertNotEqual(h1, h2)

    def test_fields_flow_into_acquisition_run_payload(self):
        configs.save_setup("Rig", {"setup": "Rig"})
        acq = setup_acquisition_fields("Rig")
        payload = build_fov_payload(
            run_id="r1", metrics={"n_locs": 1}, acquisition=acq
        )
        row = payload["acquisition_run"]
        self.assertEqual(row["id"], "r1")  # not clobbered by the merge
        self.assertEqual(row["microscope_id"], "Rig")
        self.assertIn("config_yaml", row)
        self.assertEqual(
            row["extra"]["setup_sha256"], acq["extra"]["setup_sha256"]
        )


class TestRegisterSetupConfigFields(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="pf-sc-")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        p = mock.patch.dict(os.environ, {"PYCROFLOW_SETUPS_DIR": self._tmp})
        p.start()
        self.addCleanup(p.stop)
        configs.save_setup("Rig", {"setup": "Rig", "emulated": False})
        self._text = Path(configs.setup_path("Rig")).read_text(
            encoding="utf-8"
        )
        self._digest = hashlib.sha256(self._text.encode("utf-8")).hexdigest()

    def test_dedup_path_references_id_not_inline_yaml(self):
        client = _FakeSyncClient(resp={"id": "SC123"})
        fields = register_setup_config_fields("Rig", client)
        self.assertEqual(
            fields, {"microscope_id": "Rig", "setup_config_id": "SC123"}
        )
        self.assertNotIn("config_yaml", fields)
        # It posted the YAML + content hash once.
        self.assertEqual(len(client.calls), 1)
        call = client.calls[0]
        self.assertEqual(call["content_hash"], self._digest)
        self.assertEqual(call["config_yaml"], self._text)
        self.assertEqual(call["name"], "Rig")

    def test_none_client_falls_back_to_inline(self):
        fields = register_setup_config_fields("Rig", None)
        self.assertEqual(fields["microscope_id"], "Rig")
        self.assertEqual(fields["config_yaml"], self._text)
        self.assertEqual(fields["extra"]["setup_sha256"], self._digest)

    def test_client_error_falls_back_to_inline(self):
        client = _FakeSyncClient(raises=RuntimeError("registry down"))
        fields = register_setup_config_fields("Rig", client)
        self.assertEqual(fields["config_yaml"], self._text)

    def test_no_id_in_response_falls_back_to_inline(self):
        client = _FakeSyncClient(resp={"ok": True})
        fields = register_setup_config_fields("Rig", client)
        self.assertEqual(fields["config_yaml"], self._text)

    def test_unknown_setup_is_noop(self):
        client = _FakeSyncClient(resp={"id": "SC9"})
        self.assertEqual(register_setup_config_fields("NoSuchRig", client), {})
        self.assertEqual(register_setup_config_fields(None, client), {})
        self.assertEqual(client.calls, [])

    def test_inline_fallback_reads_setup_only_once(self):
        # The fallback must reuse the already-read YAML, not re-open + re-hash.
        import PycroFlow.live_analysis.registry_payload as rp

        real_read = rp._read_setup
        with mock.patch.object(
            rp, "_read_setup", side_effect=real_read
        ) as spy:
            fields = register_setup_config_fields("Rig", None)
        self.assertEqual(fields["config_yaml"], self._text)
        self.assertEqual(spy.call_count, 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
