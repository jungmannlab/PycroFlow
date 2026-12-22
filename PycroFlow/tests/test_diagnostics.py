"""Tests for the frontend-agnostic DiagnosticsService (Doctor checks)."""

import types
import unittest
from unittest import mock

import urllib.error

from PycroFlow.services import ExperimentState
from PycroFlow.services.diagnostics import (
    CheckStatus,
    DiagnosticsService,
    summarize,
)


class _Dev:
    """Minimal pump/valve stub exposing the ``get_status`` ping."""

    def __init__(self, reply):
        self._reply = reply

    def get_status(self):
        if isinstance(self._reply, Exception):
            raise self._reply
        return self._reply


class _FakeFluid:
    def __init__(self):
        self.multiplexer = _Dev("MX;")
        self.pump_a = _Dev("ok-a")
        self.pump_out = _Dev("ok-out")
        # 'ibidi' aliases the multiplexer (must not be double-counted);
        # valve 'A' never answers -> FAIL.
        self.valve_a = {"ibidi": self.multiplexer, "A": _Dev("")}


class _FakeSys:
    def __init__(
        self,
        fluid=None,
        imaging=None,
        illumination=None,
        setup="Emulator",
        emulated=True,
        lasers=None,
        monet_setup=None,
        valve_types=None,
        configured_valve_types=None,
        valve_positions=None,
        poweron_valve_types=None,
    ):
        self.fluid_system = fluid
        self.imaging_system = imaging
        self.illumination_system = illumination
        self._setup = setup
        self._emulated = emulated
        self._lasers = lasers or []
        self._monet_setup = monet_setup
        self._valve_types = valve_types or {}
        self._configured_valve_types = configured_valve_types or {}
        self._valve_positions = valve_positions or {}
        self._poweron_valve_types = poweron_valve_types or {}

    def pump_valve_type(self, pump_name):
        return self._valve_types.get(pump_name)

    def pump_poweron_valve_type(self, pump_name):
        return self._poweron_valve_types.get(pump_name)

    def configured_valve_type(self, pump_name):
        return self._configured_valve_types.get(pump_name)

    def pump_valve_position(self, pump_name):
        return self._valve_positions.get(pump_name)

    def connection_states(self):
        return {
            "fluid": self.fluid_system is not None,
            "imaging": self.imaging_system is not None,
            "illumination": self.illumination_system is not None,
        }

    def setup_name(self):
        return self._setup

    def is_emulated(self):
        return self._emulated

    def laser_options(self):
        return self._lasers

    def get_monet_setup(self):
        return self._monet_setup


class _FakeExp:
    def __init__(self, state=ExperimentState.IDLE):
        self.state = state


def _by_name(results):
    return {r.name: r for r in results}


class DiagnosticsTest(unittest.TestCase):
    def setUp(self):
        # Keep every test independent of the real environment's registry vars.
        self._env = mock.patch.dict(
            "os.environ",
            {"PAINT_REGISTRY_URL": "", "PAINT_REGISTRY_TOKEN": ""},
            clear=False,
        )
        self._env.start()
        import os

        os.environ.pop("PAINT_REGISTRY_URL", None)
        os.environ.pop("PAINT_REGISTRY_TOKEN", None)

    def tearDown(self):
        self._env.stop()

    def test_run_all_has_expected_categories(self):
        results = DiagnosticsService(_FakeSys()).run_all()
        cats = {r.category for r in results}
        self.assertEqual(
            cats,
            {"Environment", "Locations", "Subsystems", "Connectors"},
        )

    def test_location_rows_report_resolved_paths(self):
        from PycroFlow import configs

        results = DiagnosticsService(_FakeSys()).run_all()
        rows = _by_name(results)
        # The user-setups row names the resolved directory so an operator
        # knows where to drop a <name>.yaml.
        self.assertIn(
            str(configs.user_setups_dir()), rows["Setups (user)"].detail
        )
        self.assertIn(
            str(configs.builtin_setups_dir()),
            rows["Setups (built-in)"].detail,
        )
        self.assertEqual(rows["Setups (built-in)"].status, CheckStatus.OK)

    def test_config_home_row_shows_a_resolved_path(self):
        # With PYCROFLOW_HOME unset but PYCROFLOW_SETUPS_DIR set (the test env),
        # the row must not be left vague — it points at the Setups (user) row.
        import os

        from PycroFlow import configs

        os.environ.pop("PYCROFLOW_HOME", None)
        rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        home_row = rows["Config home"]
        self.assertEqual(home_row.status, CheckStatus.OK)
        self.assertIn("PYCROFLOW_SETUPS_DIR", home_row.detail)

        # And with PYCROFLOW_HOME set, it echoes that resolved path.
        with mock.patch.dict(
            "os.environ", {"PYCROFLOW_HOME": "/tmp/pf-home"}, clear=False
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        self.assertIn("/tmp/pf-home", rows["Config home"].detail)
        # Sanity: configs resolution honours the same override.
        self.assertTrue(str(configs.user_setups_dir()))

    def test_disconnected_subsystems_warn_and_skip_pings(self):
        results = DiagnosticsService(_FakeSys()).run_all()
        rows = _by_name(results)
        self.assertEqual(rows["Fluid"].status, CheckStatus.WARN)
        self.assertEqual(rows["Imaging"].status, CheckStatus.WARN)
        self.assertEqual(rows["Illumination"].status, CheckStatus.WARN)
        # No device pings when nothing is connected.
        self.assertNotIn("Fluid · pump_a", rows)

    def test_setup_ok_with_emulated_note(self):
        results = DiagnosticsService(_FakeSys(setup="Mercury")).run_all()
        setup = _by_name(results)["Setup"]
        self.assertEqual(setup.status, CheckStatus.OK)
        self.assertIn("Mercury", setup.detail)
        self.assertIn("emulated", setup.detail)

    def test_setup_warn_when_none(self):
        results = DiagnosticsService(_FakeSys(setup=None)).run_all()
        self.assertEqual(_by_name(results)["Setup"].status, CheckStatus.WARN)

    def test_fluid_device_pings(self):
        svc = DiagnosticsService(_FakeSys(fluid=_FakeFluid()))
        rows = _by_name(svc.run_all())
        self.assertEqual(rows["Fluid · pump_a"].status, CheckStatus.OK)
        self.assertEqual(rows["Fluid · pump_out"].status, CheckStatus.OK)
        self.assertEqual(
            rows["Fluid · ibidi multiplexer"].status, CheckStatus.OK
        )
        # Non-answering valve -> FAIL; multiplexer not pinged twice.
        self.assertEqual(rows["Fluid · valve A"].status, CheckStatus.FAIL)
        self.assertNotIn("Fluid · valve ibidi", rows)

    def test_device_ping_exception_is_fail_not_raise(self):
        fluid = _FakeFluid()
        fluid.pump_a = _Dev(RuntimeError("boom"))
        rows = _by_name(DiagnosticsService(_FakeSys(fluid=fluid)).run_all())
        self.assertEqual(rows["Fluid · pump_a"].status, CheckStatus.FAIL)

    def test_valve_type_row_ok_when_matching(self):
        sys = _FakeSys(
            fluid=_FakeFluid(),
            valve_types={"pump_a": "6", "pump_out": "1"},
            configured_valve_types={"pump_a": "6", "pump_out": "1"},
        )
        rows = _by_name(DiagnosticsService(sys).run_all())
        self.assertEqual(
            rows["Fluid · pump_a valve type"].status, CheckStatus.OK
        )
        self.assertIn("8-port", rows["Fluid · pump_a valve type"].detail)

    def test_valve_type_row_warns_on_mismatch(self):
        # Firmware stuck at a smaller valve than configured -> WARN (the
        # ports-won't-move signature).
        sys = _FakeSys(
            fluid=_FakeFluid(),
            valve_types={"pump_a": "5"},  # firmware: 6-port
            configured_valve_types={"pump_a": "6"},  # config: 8-port
        )
        row = _by_name(DiagnosticsService(sys).run_all())[
            "Fluid · pump_a valve type"
        ]
        self.assertEqual(row.status, CheckStatus.WARN)
        self.assertIn("MISMATCH", row.detail)

    def test_valve_type_row_ok_for_y_valve_despite_mismatch(self):
        # A Y valve uses in/out commands regardless of the firmware's valve-type
        # code, so firmware 0 vs config 1 (Y) must NOT warn — it's not a real
        # problem (the pump still moves in/out).
        sys = _FakeSys(
            fluid=_FakeFluid(),
            valve_types={"pump_out": "0"},  # firmware: unknown
            configured_valve_types={"pump_out": "1"},  # config: Y
        )
        row = _by_name(DiagnosticsService(sys).run_all())[
            "Fluid · pump_out valve type"
        ]
        self.assertEqual(row.status, CheckStatus.OK)
        self.assertNotIn("MISMATCH", row.detail)

    def test_valve_type_row_uses_poweron_and_flags_dip_mismatch(self):
        # The hardware (power-on) type is the truth: a 6-port DIP under an 8-5
        # config warns, even though software setValveType later wrote type 6.
        sys = _FakeSys(
            fluid=_FakeFluid(),
            poweron_valve_types={"pump_a": "5"},  # DIP: 6-port
            valve_types={"pump_a": "6"},  # after setValveType: 8-port
            configured_valve_types={"pump_a": "6"},  # config: 8-port
        )
        row = _by_name(DiagnosticsService(sys).run_all())[
            "Fluid · pump_a valve type"
        ]
        self.assertEqual(row.status, CheckStatus.WARN)
        self.assertIn("power-on", row.detail)
        self.assertIn("6-port", row.detail)  # the hardware truth
        self.assertIn("MISMATCH", row.detail)

    def test_valve_type_row_poweron_match_is_ok(self):
        # DIP already 8-port -> OK even though software also set it.
        sys = _FakeSys(
            fluid=_FakeFluid(),
            poweron_valve_types={"pump_a": "6"},
            valve_types={"pump_a": "6"},
            configured_valve_types={"pump_a": "6"},
        )
        row = _by_name(DiagnosticsService(sys).run_all())[
            "Fluid · pump_a valve type"
        ]
        self.assertEqual(row.status, CheckStatus.OK)

    def test_valve_position_row_reports_firmware_position(self):
        sys = _FakeSys(
            fluid=_FakeFluid(),
            valve_positions={"pump_a": "7", "pump_out": "1"},
        )
        rows = _by_name(DiagnosticsService(sys).run_all())
        row = rows["Fluid · pump_a valve position"]
        self.assertEqual(row.status, CheckStatus.OK)
        self.assertIn("7", row.detail)

    def test_valve_position_row_skips_when_unavailable(self):
        rows = _by_name(
            DiagnosticsService(_FakeSys(fluid=_FakeFluid())).run_all()
        )
        self.assertEqual(
            rows["Fluid · pump_a valve position"].status, CheckStatus.SKIP
        )

    def test_valve_type_row_skips_when_unavailable(self):
        rows = _by_name(
            DiagnosticsService(_FakeSys(fluid=_FakeFluid())).run_all()
        )
        self.assertEqual(
            rows["Fluid · pump_a valve type"].status, CheckStatus.SKIP
        )

    def test_pings_skipped_during_a_run(self):
        svc = DiagnosticsService(
            _FakeSys(fluid=_FakeFluid(), imaging=object()),
            _FakeExp(ExperimentState.RUNNING),
        )
        rows = _by_name(svc.run_all())
        self.assertEqual(rows["Fluid · devices"].status, CheckStatus.SKIP)
        self.assertEqual(rows["Imaging · MM Core"].status, CheckStatus.SKIP)
        # The cached connection rows still show.
        self.assertEqual(rows["Fluid"].status, CheckStatus.OK)
        self.assertNotIn("Fluid · pump_a", rows)

    def test_lasers_ok_when_present(self):
        svc = DiagnosticsService(
            _FakeSys(illumination=object(), lasers=[488, 561])
        )
        rows = _by_name(svc.run_all())
        self.assertEqual(rows["Illumination · lasers"].status, CheckStatus.OK)
        self.assertIn("488", rows["Illumination · lasers"].detail)

    def test_registry_skipped_when_unconfigured(self):
        rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        self.assertEqual(rows["Registry · client"].status, CheckStatus.SKIP)
        self.assertEqual(
            rows["Registry · reachability"].status, CheckStatus.SKIP
        )

    def test_registry_reachable_ok(self):
        import os

        os.environ["PAINT_REGISTRY_URL"] = "http://registry.local"
        resp = mock.MagicMock()
        resp.getcode.return_value = 200
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        with mock.patch(
            "PycroFlow.services.diagnostics.urllib.request.urlopen",
            return_value=resp,
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        self.assertEqual(
            rows["Registry · reachability"].status, CheckStatus.OK
        )

    def test_registry_auth_rejected_warns(self):
        import os

        os.environ["PAINT_REGISTRY_URL"] = "http://registry.local"
        err = urllib.error.HTTPError(
            "http://registry.local", 401, "Unauthorized", None, None
        )
        with mock.patch(
            "PycroFlow.services.diagnostics.urllib.request.urlopen",
            side_effect=err,
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        row = rows["Registry · reachability"]
        self.assertEqual(row.status, CheckStatus.WARN)
        self.assertIn("auth rejected", row.detail)

    def test_registry_health_ok_but_write_probe_rejected_warns(self):
        # /health is unauthenticated (200), but the guarded /handoff probe
        # 401s -> the machine can't write, so WARN even though health is green.
        import os

        os.environ["PAINT_REGISTRY_URL"] = "http://registry.local"
        os.environ.pop("PAINT_REGISTRY_TOKEN", None)

        def _urlopen(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else req
            if "/handoff" in url:
                raise urllib.error.HTTPError(
                    url, 401, "Unauthorized", None, None
                )
            resp = mock.MagicMock()
            resp.getcode.return_value = 200
            resp.read.return_value = b"{}"
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = False
            return resp

        with mock.patch(
            "PycroFlow.services.diagnostics.urllib.request.urlopen",
            side_effect=_urlopen,
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        row = rows["Registry · reachability"]
        self.assertEqual(row.status, CheckStatus.WARN)
        self.assertIn("token", row.detail)
        self.assertIn("unset", row.detail)

    def test_registry_unreachable_fails(self):
        import os

        os.environ["PAINT_REGISTRY_URL"] = "http://registry.local"
        with mock.patch(
            "PycroFlow.services.diagnostics.urllib.request.urlopen",
            side_effect=urllib.error.URLError("connection refused"),
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        self.assertEqual(
            rows["Registry · reachability"].status, CheckStatus.FAIL
        )

    def test_registry_token_never_in_detail(self):
        import os

        secret = "SUPER-SECRET-TOKEN-xyz"
        os.environ["PAINT_REGISTRY_URL"] = "http://registry.local"
        os.environ["PAINT_REGISTRY_TOKEN"] = secret
        resp = mock.MagicMock()
        resp.getcode.return_value = 200
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        with mock.patch(
            "PycroFlow.services.diagnostics.urllib.request.urlopen",
            return_value=resp,
        ):
            results = DiagnosticsService(_FakeSys()).run_all()
        for r in results:
            self.assertNotIn(secret, r.detail)

    def test_monet_configs_loaded_ok(self):
        fake = types.SimpleNamespace(
            CONFIGS={"Mercury": {}}, PROTOCOLS={"Mercury": {}}
        )
        with mock.patch.object(
            DiagnosticsService, "_import_monet", return_value=fake
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        self.assertEqual(rows["monet · library"].status, CheckStatus.OK)
        self.assertEqual(rows["monet · configs"].status, CheckStatus.OK)
        self.assertIn("1 config", rows["monet · configs"].detail)

    def test_monet_configs_without_protocols_warn(self):
        fake = types.SimpleNamespace(CONFIGS={"Mercury": {}}, PROTOCOLS={})
        with mock.patch.object(
            DiagnosticsService, "_import_monet", return_value=fake
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        self.assertEqual(rows["monet · configs"].status, CheckStatus.WARN)

    def test_monet_not_installed_warns_and_skips(self):
        with mock.patch.object(
            DiagnosticsService, "_import_monet", return_value=None
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        self.assertEqual(rows["monet · library"].status, CheckStatus.WARN)
        self.assertEqual(rows["monet · configs"].status, CheckStatus.SKIP)

    def test_monet_microscope_skipped_without_setup(self):
        fake = types.SimpleNamespace(CONFIGS={"Mercury": {}}, PROTOCOLS={})
        with mock.patch.object(
            DiagnosticsService, "_import_monet", return_value=fake
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup=None)).run_all()
            )
        self.assertEqual(rows["monet · microscope"].status, CheckStatus.SKIP)

    def test_monet_microscope_found(self):
        fake = types.SimpleNamespace(
            CONFIGS={"Mercury": {}}, PROTOCOLS={"Mercury": {}}
        )
        with mock.patch.object(
            DiagnosticsService, "_import_monet", return_value=fake
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Mercury")).run_all()
            )
        row = rows["monet · microscope"]
        self.assertEqual(row.status, CheckStatus.OK)
        self.assertIn("Mercury", row.detail)

    def test_monet_microscope_config_without_protocol_warns(self):
        fake = types.SimpleNamespace(CONFIGS={"Mercury": {}}, PROTOCOLS={})
        with mock.patch.object(
            DiagnosticsService, "_import_monet", return_value=fake
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Mercury")).run_all()
            )
        row = rows["monet · microscope"]
        self.assertEqual(row.status, CheckStatus.WARN)
        self.assertIn("no protocol", row.detail)

    def test_monet_microscope_not_found_fails(self):
        fake = types.SimpleNamespace(
            CONFIGS={"Mercury": {}}, PROTOCOLS={"Mercury": {}}
        )
        with mock.patch.object(
            DiagnosticsService, "_import_monet", return_value=fake
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Venus")).run_all()
            )
        row = rows["monet · microscope"]
        self.assertEqual(row.status, CheckStatus.FAIL)
        self.assertIn("Venus", row.detail)
        self.assertIn("Mercury", row.detail)  # lists what is available

    def test_registry_probes_health_endpoint(self):
        import os

        os.environ["PAINT_REGISTRY_URL"] = "http://mibweather:8001"
        seen = []

        def _fake_urlopen(req, timeout=None):
            seen.append(req.full_url)
            resp = mock.MagicMock()
            resp.getcode.return_value = 200
            resp.read.return_value = b'{"status": "ok", "version": "9.9"}'
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = False
            return resp

        with mock.patch(
            "PycroFlow.services.diagnostics.urllib.request.urlopen",
            side_effect=_fake_urlopen,
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        # Probes /health first (not the bare base URL, which would 404), then
        # the guarded /handoff endpoint to check write auth.
        self.assertEqual(seen[0], "http://mibweather:8001/health")
        self.assertTrue(any("/handoff" in u for u in seen))
        row = rows["Registry · reachability"]
        self.assertEqual(row.status, CheckStatus.OK)
        self.assertIn("9.9", row.detail)

    def test_registry_health_404_warns_not_fail(self):
        import os

        os.environ["PAINT_REGISTRY_URL"] = "http://mibweather:8001"
        err = urllib.error.HTTPError(
            "http://mibweather:8001/health", 404, "Not Found", None, None
        )
        with mock.patch(
            "PycroFlow.services.diagnostics.urllib.request.urlopen",
            side_effect=err,
        ):
            rows = _by_name(DiagnosticsService(_FakeSys()).run_all())
        row = rows["Registry · reachability"]
        self.assertEqual(row.status, CheckStatus.WARN)
        self.assertIn("404", row.detail)

    def test_monet_database_no_entry_warns(self):
        fake = types.SimpleNamespace(
            CONFIGS={"Mercury": {}}, PROTOCOLS={"Mercury": {}}
        )
        with mock.patch.object(
            DiagnosticsService, "_import_monet", return_value=fake
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Mercury")).run_all()
            )
        self.assertEqual(rows["monet · database"].status, CheckStatus.WARN)

    def test_monet_database_server_reachable_ok(self):
        fake = types.SimpleNamespace(
            CONFIGS={"Mercury": {"database": "http://mibweather:8002"}},
            PROTOCOLS={"Mercury": {}},
        )
        info = {
            "reachable": True,
            "ok": True,
            "detail": "authenticated as 'mercury' (scope: write)",
        }
        with (
            mock.patch.object(
                DiagnosticsService, "_import_monet", return_value=fake
            ),
            mock.patch.object(
                DiagnosticsService, "_monet_server_auth", return_value=info
            ),
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Mercury")).run_all()
            )
        self.assertEqual(rows["monet · database"].status, CheckStatus.OK)

    def test_monet_database_server_unreachable_fails(self):
        fake = types.SimpleNamespace(
            CONFIGS={"Mercury": {"database": "http://mibweather:8002"}},
            PROTOCOLS={"Mercury": {}},
        )
        info = {
            "reachable": False,
            "ok": False,
            "detail": "server unreachable: connection refused",
        }
        with (
            mock.patch.object(
                DiagnosticsService, "_import_monet", return_value=fake
            ),
            mock.patch.object(
                DiagnosticsService, "_monet_server_auth", return_value=info
            ),
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Mercury")).run_all()
            )
        self.assertEqual(rows["monet · database"].status, CheckStatus.FAIL)

    def test_monet_database_server_auth_failed_warns(self):
        fake = types.SimpleNamespace(
            CONFIGS={"Mercury": {"database": "http://mibweather:8002"}},
            PROTOCOLS={"Mercury": {}},
        )
        info = {
            "reachable": True,
            "ok": False,
            "detail": "401 — token invalid",
        }
        with (
            mock.patch.object(
                DiagnosticsService, "_import_monet", return_value=fake
            ),
            mock.patch.object(
                DiagnosticsService, "_monet_server_auth", return_value=info
            ),
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Mercury")).run_all()
            )
        self.assertEqual(rows["monet · database"].status, CheckStatus.WARN)

    def test_monet_database_fallback_probe_when_io_unavailable(self):
        # monet.io can't be imported (heavy deps missing on a minimal rig) ->
        # _monet_server_auth returns None -> stdlib /health probe is used.
        fake = types.SimpleNamespace(
            CONFIGS={"Mercury": {"database": "http://mibweather:8000"}},
            PROTOCOLS={"Mercury": {}},
        )
        with (
            mock.patch.object(
                DiagnosticsService, "_import_monet", return_value=fake
            ),
            mock.patch.object(
                DiagnosticsService, "_monet_server_auth", return_value=None
            ),
            mock.patch.object(
                DiagnosticsService,
                "_probe_url",
                return_value=(True, 200, '{"status": "ok"}'),
            ),
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Mercury")).run_all()
            )
        row = rows["monet · database"]
        self.assertEqual(row.status, CheckStatus.OK)
        self.assertIn("reachable", row.detail)

    def test_monet_database_fallback_unreachable_fails(self):
        fake = types.SimpleNamespace(
            CONFIGS={"Mercury": {"database": "http://mibweather:8000"}},
            PROTOCOLS={"Mercury": {}},
        )
        with (
            mock.patch.object(
                DiagnosticsService, "_import_monet", return_value=fake
            ),
            mock.patch.object(
                DiagnosticsService, "_monet_server_auth", return_value=None
            ),
            mock.patch.object(
                DiagnosticsService,
                "_probe_url",
                return_value=(False, None, "connection refused"),
            ),
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Mercury")).run_all()
            )
        self.assertEqual(rows["monet · database"].status, CheckStatus.FAIL)

    def test_monet_database_local_file(self):
        import os
        import tempfile

        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            fake = types.SimpleNamespace(
                CONFIGS={"Mercury": {"database": path}},
                PROTOCOLS={"Mercury": {}},
            )
            with mock.patch.object(
                DiagnosticsService, "_import_monet", return_value=fake
            ):
                rows = _by_name(
                    DiagnosticsService(
                        _FakeSys(monet_setup="Mercury")
                    ).run_all()
                )
            self.assertEqual(rows["monet · database"].status, CheckStatus.OK)
        finally:
            os.remove(path)

        # Missing file -> WARN (may be relative to monet's cwd).
        fake_missing = types.SimpleNamespace(
            CONFIGS={"Mercury": {"database": "/no/such/power_database.xlsx"}},
            PROTOCOLS={"Mercury": {}},
        )
        with mock.patch.object(
            DiagnosticsService, "_import_monet", return_value=fake_missing
        ):
            rows = _by_name(
                DiagnosticsService(_FakeSys(monet_setup="Mercury")).run_all()
            )
        self.assertEqual(rows["monet · database"].status, CheckStatus.WARN)

    def test_summarize_counts(self):
        results = DiagnosticsService(_FakeSys(fluid=_FakeFluid())).run_all()
        counts = summarize(results)
        self.assertEqual(sum(counts.values()), len(results))
        self.assertGreaterEqual(counts[CheckStatus.OK], 1)


if __name__ == "__main__":
    unittest.main()
