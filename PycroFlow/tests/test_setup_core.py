"""Hermetic tests for the headless setup-wizard logic (PycroFlow.setup_core).

No Qt, no instruments: env read/write, first-run detection, template cloning,
validation, and the best-effort connectivity probes (monet / registry) with
injected fakes.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from PycroFlow import configs, setup_core


class _TmpEnv(unittest.TestCase):
    """Base: isolate the user setups dir and PYCROFLOW_HOME in a tempdir."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="pf-setupcore-")
        self.addCleanup(shutil.rmtree, self._tmp, ignore_errors=True)
        env = {
            "PYCROFLOW_SETUPS_DIR": os.path.join(self._tmp, "setups"),
            "PYCROFLOW_HOME": self._tmp,
        }
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)


class TestEnvPathAndFirstRun(_TmpEnv):
    def test_env_path_uses_pycroflow_home(self):
        self.assertEqual(setup_core.env_path(), Path(self._tmp) / ".env")

    def test_first_run_true_when_nothing_configured(self):
        self.assertTrue(setup_core.first_run())

    def test_first_run_false_with_env(self):
        setup_core.write_env({setup_core.ENV_SPILL_PORT: "COM5"})
        self.assertFalse(setup_core.first_run())

    def test_first_run_false_with_a_user_setup(self):
        configs.save_setup("MyRig", {"setup": "MyRig", "emulated": False})
        self.assertFalse(setup_core.first_run())


class TestEnvReadWrite(_TmpEnv):
    def test_write_then_read_roundtrip(self):
        setup_core.write_env(
            {
                setup_core.ENV_REGISTRY_URL: "http://reg:8000",
                setup_core.ENV_REGISTRY_TOKEN: "secret-tok",
            }
        )
        got = setup_core.read_env()
        self.assertEqual(got[setup_core.ENV_REGISTRY_URL], "http://reg:8000")
        self.assertEqual(got[setup_core.ENV_REGISTRY_TOKEN], "secret-tok")

    def test_update_in_place_preserves_comments_and_other_keys(self):
        ep = setup_core.env_path()
        ep.write_text(
            "# a comment\nPAINT_REGISTRY_URL=old\nPYCROFLOW_SPILL_PORT=COM1\n",
            encoding="utf-8",
        )
        setup_core.write_env({setup_core.ENV_REGISTRY_URL: "new"})
        body = ep.read_text(encoding="utf-8")
        self.assertIn("# a comment", body)
        self.assertIn("PAINT_REGISTRY_URL=new", body)
        self.assertNotIn("PAINT_REGISTRY_URL=old", body)
        self.assertIn("PYCROFLOW_SPILL_PORT=COM1", body)  # untouched

    def test_write_env_collapses_duplicate_keys(self):
        # A (malformed) .env with a repeated key: the update rewrites the first
        # and the stale later duplicate is dropped, so the value can't be
        # shadowed by the dupe on read.
        ep = setup_core.env_path()
        ep.write_text(
            "PAINT_REGISTRY_URL=old1\nFOO=bar\nPAINT_REGISTRY_URL=old2\n",
            encoding="utf-8",
        )
        setup_core.write_env({setup_core.ENV_REGISTRY_URL: "new"})
        body = ep.read_text(encoding="utf-8")
        self.assertEqual(body.count("PAINT_REGISTRY_URL="), 1)
        self.assertIn("PAINT_REGISTRY_URL=new", body)
        self.assertNotIn("old2", body)
        self.assertIn("FOO=bar", body)  # unrelated key untouched

    def test_write_env_updates_live_process_env(self):
        # A saved value takes effect in the running process immediately — the
        # startup load is override=False, so a rotated token would otherwise be
        # shadowed by the old os.environ value until a restart (Doctor 401).
        os.environ[setup_core.ENV_REGISTRY_TOKEN] = "old-token"
        setup_core.write_env({setup_core.ENV_REGISTRY_TOKEN: "new-token"})
        self.assertEqual(
            os.environ.get(setup_core.ENV_REGISTRY_TOKEN), "new-token"
        )
        # An empty value clears it in-process (treated as unset downstream).
        setup_core.write_env({setup_core.ENV_REGISTRY_TOKEN: ""})
        self.assertNotIn(setup_core.ENV_REGISTRY_TOKEN, os.environ)

    def test_written_file_is_private(self):
        ep = setup_core.write_env({setup_core.ENV_SPILL_PORT: "COM9"})
        mode = stat.S_IMODE(os.stat(ep).st_mode)
        # Owner-only on POSIX; Windows ignores the group/other bits.
        if os.name != "nt":
            self.assertEqual(mode, stat.S_IRUSR | stat.S_IWUSR)


class TestCloneAndValidate(_TmpEnv):
    def test_clone_template_overrides_and_saves(self):
        data = setup_core.clone_setup(
            "Template",
            "MyScope",
            overrides={
                "fluid.pumps.interface.COM": "7",
                "illumination.config": "MyScopeMonet",
            },
        )
        self.assertEqual(data["setup"], "MyScope")
        self.assertEqual(data["fluid"]["pumps"]["interface"]["COM"], "7")
        self.assertEqual(data["illumination"]["config"], "MyScopeMonet")
        # Round-trips through save_setup -> load_setup (normalised).
        setup_core.save_setup("MyScope", data)
        self.assertIn("MyScope", configs.list_setups())
        loaded = configs.load_setup("MyScope")
        self.assertEqual(loaded["setup"], "MyScope")

    def test_clone_does_not_mutate_source(self):
        a = setup_core.clone_setup("Template", "A", {"setup": "A"})
        b = setup_core.clone_setup("Template", "B")
        self.assertEqual(b["setup"], "B")
        self.assertNotEqual(a["fluid"], None)

    def test_apply_override_none_is_noop(self):
        data = setup_core.clone_setup(
            "Template", "X", {"fluid.pumps.interface.COM": None}
        )
        # The template's placeholder COM is left untouched by a None override.
        self.assertEqual(data["fluid"]["pumps"]["interface"]["COM"], "0")

    def test_validate_flags_missing_name_and_com(self):
        self.assertIn(
            "setup name is empty", setup_core.validate_setup({"fluid": {}})
        )
        probs = setup_core.validate_setup(
            {"setup": "R", "emulated": False, "fluid": {"pumps": {}}}
        )
        self.assertTrue(any("COM" in p for p in probs))

    def test_validate_emulated_needs_no_com(self):
        self.assertEqual(
            setup_core.validate_setup(
                {"setup": "E", "emulated": True, "fluid": {}}
            ),
            [],
        )


class TestConnectivityProbes(_TmpEnv):
    def test_registry_unset_is_not_configured(self):
        v = setup_core.check_registry("")
        self.assertFalse(v["ok"])
        self.assertIn("not set", v["detail"])

    def _fake_requests(self, status_by_path):
        """A fake ``requests`` module returning a canned status per URL path."""
        calls = []

        class _Resp:
            def __init__(self, status_code):
                self.status_code = status_code

        def _get(url, headers=None, params=None, timeout=None):
            calls.append({"url": url, "headers": headers, "params": params})
            # match on the trailing endpoint (/health, /handoff)
            for key, code in status_by_path.items():
                if url.endswith(key):
                    return _Resp(code)
            return _Resp(404)

        return types.SimpleNamespace(get=_get), calls

    def test_registry_reachable_authenticated(self):
        # /health up AND the token accepted on the guarded /handoff probe.
        fake, calls = self._fake_requests({"/health": 200, "/handoff": 200})
        with mock.patch.dict(sys.modules, {"requests": fake}):
            v = setup_core.check_registry("http://reg:8000/", token="t")
        self.assertTrue(v["ok"])
        self.assertIn("token accepted", v["detail"])
        urls = [c["url"] for c in calls]
        self.assertEqual(urls[0], "http://reg:8000/health")
        self.assertTrue(any(u.endswith("/handoff") for u in urls))
        self.assertEqual(calls[0]["headers"], {"Authorization": "Bearer t"})

    def test_registry_reachable_but_auth_rejected(self):
        # /health is unauthenticated so it passes; the guarded probe 401s.
        fake, _ = self._fake_requests({"/health": 200, "/handoff": 401})
        with mock.patch.dict(sys.modules, {"requests": fake}):
            # no token: server requires one -> NOT ok, writes would fail.
            v = setup_core.check_registry("http://reg:8000")
            vt = setup_core.check_registry("http://reg:8000", token="bad")
        self.assertFalse(v["ok"])
        self.assertIn("none is set", v["detail"])
        self.assertFalse(vt["ok"])
        self.assertIn("rejected", vt["detail"])

    def test_registry_auth_disabled_without_token(self):
        # No token but the guarded endpoint answers 200 -> auth is off.
        fake, _ = self._fake_requests({"/health": 200, "/handoff": 200})
        with mock.patch.dict(sys.modules, {"requests": fake}):
            v = setup_core.check_registry("http://reg:8000")
        self.assertTrue(v["ok"])
        self.assertIn("auth is disabled", v["detail"])

    def test_registry_unreachable(self):
        def _boom(*a, **k):
            raise OSError("refused")

        fake_bad = types.SimpleNamespace(get=_boom)
        with mock.patch.dict(sys.modules, {"requests": fake_bad}):
            v2 = setup_core.check_registry("http://reg:8000")
        self.assertFalse(v2["ok"])
        self.assertIn("unreachable", v2["detail"])

    def test_registry_write_probe_timeout_is_not_ok(self):
        # /health answers but the guarded /handoff probe times out: the check
        # is about write access, so it must not report a confident green.
        class _Resp:
            status_code = 200

        def _get(url, headers=None, params=None, timeout=None):
            if url.endswith("/handoff"):
                raise OSError("timed out")
            return _Resp()

        fake = types.SimpleNamespace(get=_get)
        with mock.patch.dict(sys.modules, {"requests": fake}):
            v = setup_core.check_registry("http://reg:8000", token="t")
        self.assertFalse(v["ok"])
        self.assertIn("could not verify write access", v["detail"])

    def test_derive_monet_paths_from_folder(self):
        folder = os.path.join("Y:", "monet-data")
        cfg, proto = setup_core.derive_monet_paths(folder)
        self.assertEqual(cfg, os.path.join(folder, "configs.yaml"))
        self.assertEqual(proto, os.path.join(folder, "protocols.yaml"))

    def test_derive_monet_paths_from_configs_file(self):
        # A legacy value already pointing at configs.yaml keeps working: it is
        # the configs path and protocols.yaml is its sibling.
        folder = os.path.join("Y:", "monet-data")
        cfg, proto = setup_core.derive_monet_paths(
            os.path.join(folder, "configs.yaml")
        )
        self.assertEqual(cfg, os.path.join(folder, "configs.yaml"))
        self.assertEqual(proto, os.path.join(folder, "protocols.yaml"))

    def test_derive_monet_paths_empty(self):
        self.assertEqual(setup_core.derive_monet_paths(""), (None, None))
        self.assertEqual(setup_core.derive_monet_paths(None), (None, None))

    def test_monet_folder_from_env(self):
        folder = os.path.join(os.sep, "data", "monet")
        self.assertEqual(
            setup_core.monet_folder_from_env(
                {"MONET_CONFIG_PATHS": os.path.join(folder, "configs.yaml")}
            ),
            folder,
        )
        self.assertEqual(setup_core.monet_folder_from_env({}), "")

    def test_monet_folder_from_env_windows_path_on_posix(self):
        # A .env written on Windows ('Y:/monet-data/configs.yaml') must prefill
        # sensibly even when read on POSIX, where os.pathsep (':') would
        # otherwise split off the drive letter.
        self.assertEqual(
            setup_core.monet_folder_from_env(
                {"MONET_CONFIG_PATHS": "Y:/monet-data/configs.yaml"}
            ),
            "Y:/monet-data",
        )

    def test_monet_config_present_and_absent(self):
        fake_monet = types.SimpleNamespace(CONFIGS={"Scope": {}})
        with mock.patch.dict(sys.modules, {"monet": fake_monet}):
            self.assertTrue(setup_core.check_monet_config("Scope")["ok"])
            self.assertFalse(setup_core.check_monet_config("Nope")["ok"])
        self.assertFalse(setup_core.check_monet_config("")["ok"])

    def test_monet_not_importable(self):
        # A clean ImportError path (no monet) is reported, never raised.
        import builtins

        real_import = builtins.__import__

        def _no_monet(name, *a, **k):
            if name == "monet" or name.startswith("monet."):
                raise ImportError("no monet")
            return real_import(name, *a, **k)

        with mock.patch.dict(sys.modules, {}, clear=False):
            sys.modules.pop("monet", None)
            with mock.patch.object(builtins, "__import__", _no_monet):
                v = setup_core.check_monet()
        self.assertFalse(v["ok"])
        self.assertIn("not importable", v["detail"])

    def test_monet_local_database_reports_ok_without_probe(self):
        # monet importable, configs use a local file database -> OK, no server
        # probe attempted.
        fake_monet = types.SimpleNamespace(
            CONFIGS={"Scope": {"database": "../power_database.xlsx"}}
        )
        with mock.patch.dict(sys.modules, {"monet": fake_monet}):
            v = setup_core.check_monet()
        self.assertTrue(v["ok"])
        self.assertIn("no server to probe", v["detail"])

    def test_monet_server_probe_uses_discovered_url_and_token(self):
        # A config with an http database -> check_monet probes it via
        # monet.io.check_server_auth, exporting the token first.
        calls = {}

        def _check_server_auth(server_url, timeout=10):
            calls["url"] = server_url
            calls["token"] = os.environ.get(setup_core.ENV_MONET_TOKEN)
            return {"ok": True, "detail": "reachable + authed"}

        fake_io = types.SimpleNamespace(check_server_auth=_check_server_auth)
        fake_monet = types.SimpleNamespace(
            CONFIGS={"Scope": {"database": "https://monet:8002"}},
            io=fake_io,  # real monet exposes `io` as an attribute post-import
        )
        with mock.patch.dict(
            sys.modules, {"monet": fake_monet, "monet.io": fake_io}
        ):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(setup_core.ENV_MONET_TOKEN, None)
                v = setup_core.check_monet(token="mtok")
        self.assertTrue(v["ok"])
        self.assertEqual(calls["url"], "https://monet:8002")
        # the token is visible to the probe...
        self.assertEqual(calls["token"], "mtok")
        self.assertIn("authed", v["detail"])
        # ...but does not linger in the process afterwards (it was unset before).
        self.assertIsNone(os.environ.get(setup_core.ENV_MONET_TOKEN))

    def test_enumerate_serial_ports_returns_list(self):
        self.assertIsInstance(setup_core.enumerate_serial_ports(), list)


class TestComAndSaveDir(unittest.TestCase):
    def test_normalize_com_port_strips_com_prefix(self):
        # The Hamilton driver prefixes "COM" itself -> store the bare number.
        self.assertEqual(setup_core.normalize_com_port("COM3"), "3")
        self.assertEqual(setup_core.normalize_com_port(" com3 "), "3")
        self.assertEqual(setup_core.normalize_com_port("3"), "3")
        self.assertEqual(setup_core.normalize_com_port("COM12"), "12")
        # A non-COM value (POSIX / unusual) is returned stripped, unchanged.
        self.assertEqual(
            setup_core.normalize_com_port("/dev/ttyUSB0"), "/dev/ttyUSB0"
        )

    def test_default_save_dir_is_under_pycroflow_data(self):
        d = setup_core.default_save_dir()
        self.assertEqual(os.path.basename(d), "data")
        self.assertEqual(os.path.basename(os.path.dirname(d)), "PycroFlow")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
