"""Tests for the synchronous registry-client factory + its short timeout.

``sync_registry_client_from_env`` builds the blocking ``RegistryClient`` used
for the one-shot setup_config registration. It must fail fast (short HTTP
timeout) so a configured-but-unreachable registry never stalls run start.
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from PycroFlow.services import registry as reg


class TestSyncTimeoutFromEnv(unittest.TestCase):
    def test_default_when_unset_or_empty(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PYCROFLOW_REGISTRY_SYNC_TIMEOUT", None)
            self.assertEqual(
                reg._sync_timeout_from_env(), reg.DEFAULT_SYNC_TIMEOUT_S
            )
        with mock.patch.dict(
            os.environ, {"PYCROFLOW_REGISTRY_SYNC_TIMEOUT": ""}
        ):
            self.assertEqual(
                reg._sync_timeout_from_env(), reg.DEFAULT_SYNC_TIMEOUT_S
            )

    def test_numeric_override(self):
        with mock.patch.dict(
            os.environ, {"PYCROFLOW_REGISTRY_SYNC_TIMEOUT": "1.5"}
        ):
            self.assertEqual(reg._sync_timeout_from_env(), 1.5)

    def test_non_numeric_falls_back_to_default(self):
        with mock.patch.dict(
            os.environ, {"PYCROFLOW_REGISTRY_SYNC_TIMEOUT": "soon"}
        ):
            self.assertEqual(
                reg._sync_timeout_from_env(), reg.DEFAULT_SYNC_TIMEOUT_S
            )

    def test_non_positive_falls_back_to_default(self):
        for bad in ("0", "-2"):
            with mock.patch.dict(
                os.environ, {"PYCROFLOW_REGISTRY_SYNC_TIMEOUT": bad}
            ):
                self.assertEqual(
                    reg._sync_timeout_from_env(), reg.DEFAULT_SYNC_TIMEOUT_S
                )


class TestSyncRegistryClientFromEnv(unittest.TestCase):
    def test_none_when_url_unset(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PAINT_REGISTRY_URL", None)
            self.assertIsNone(reg.sync_registry_client_from_env())

    def test_builds_client_with_short_timeout(self):
        calls = {}

        class _FakeClient:
            def __init__(self, url, timeout=None, token=None):
                calls["url"] = url
                calls["timeout"] = timeout
                calls["token"] = token

        fake_module = mock.MagicMock()
        fake_module.RegistryClient = _FakeClient
        with mock.patch.dict(
            os.environ,
            {
                "PAINT_REGISTRY_URL": "http://reg.local",
                "PAINT_REGISTRY_TOKEN": "tok",
                "PYCROFLOW_REGISTRY_SYNC_TIMEOUT": "2",
            },
        ):
            with mock.patch.dict(
                "sys.modules", {"picasso_registry.client": fake_module}
            ):
                client = reg.sync_registry_client_from_env()
        self.assertIsInstance(client, _FakeClient)
        self.assertEqual(calls["url"], "http://reg.local")
        self.assertEqual(calls["timeout"], 2.0)  # not the library's 10s
        self.assertEqual(calls["token"], "tok")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
