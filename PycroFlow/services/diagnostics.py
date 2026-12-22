"""Frontend-agnostic health checks for subsystems and external connectors.

The GUI's **Doctor** tab and the CLI's ``doctor`` command both consume this
service: it runs a list of named checks and returns structured
:class:`CheckResult` rows (status + human detail), so a single place answers
"which systems and connectors are actually working?" when a run misbehaves.

Each check is defensive — it never raises (an unexpected error becomes a
``FAIL`` row) — and verifies as much as is cheaply possible without side
effects: the on-disk locations setups / ``.env`` / config home resolve to, the
cached connection state, a serial ``get_status`` round-trip to each fluid
device, a Micro-Manager Core ping, the monet library plus whether its
config/protocol YAMLs loaded, the requested microscope was found, and its
calibration database (server URL or local file) is reachable, and an HTTP
reachability probe of the picasso-registry's ``/health`` endpoint.

Checks that talk to the instruments (the serial pings, the MM Core ping) are
**skipped while a run is active** so they never contend with the orchestrator
for the bus; cached state, the on-disk location rows, and the network/library
checks still run. Adding a new connector (or location row) is adding one small
method that returns ``(status, detail)`` and calling it from the matching
``_*_checks`` helper invoked by :meth:`DiagnosticsService.run_all`.

No secrets are ever placed in a result detail — the registry bearer token is
sent in the probe's ``Authorization`` header but never echoed back.
"""

from __future__ import annotations

import enum
import json
import os
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from loguru import logger

from PycroFlow.services.experiment_service import ExperimentState

#: Experiment states during which the orchestrator owns the instruments, so
#: the serial / MM-Core pings are skipped to avoid contending for the bus.
_ACTIVE_STATES = frozenset(
    {
        ExperimentState.ORCHESTRATING,
        ExperimentState.RUNNING,
        ExperimentState.PAUSED,
    }
)


class CheckStatus(enum.Enum):
    """Outcome of a single diagnostic check."""

    OK = "ok"
    SKIP = "skip"
    WARN = "warn"
    FAIL = "fail"


@dataclass
class CheckResult:
    """One diagnostic row: a named check, its status, and a human detail."""

    name: str
    category: str
    status: CheckStatus
    detail: str = ""
    duration_s: Optional[float] = None


def summarize(results: List[CheckResult]) -> dict:
    """Count results per status (keys are the :class:`CheckStatus` members)."""
    counts = {status: 0 for status in CheckStatus}
    for result in results:
        counts[result.status] += 1
    return counts


class DiagnosticsService:
    """Run subsystem + connector health checks and return structured rows.

    Parameters
    ----------
    system_service : SystemService
        Source of connection state and the live subsystem objects.
    experiment_service : ExperimentService, optional
        Consulted only for the run state, so instrument-touching checks are
        skipped while a run owns the hardware.
    http_timeout : float, default: 4.0
        Per-request timeout for the registry reachability probe, in seconds.
    """

    DEFAULT_HTTP_TIMEOUT = 4.0

    def __init__(
        self,
        system_service,
        experiment_service=None,
        *,
        http_timeout: float = DEFAULT_HTTP_TIMEOUT,
    ):
        self._sys = system_service
        self._exp = experiment_service
        self._http_timeout = float(http_timeout)

    # -- public ---------------------------------------------------------------
    def run_all(self) -> List[CheckResult]:
        """Run every check and return the rows (grouped category by category)."""
        results: List[CheckResult] = []
        results.extend(self._environment_checks())
        results.extend(self._location_checks())
        results.extend(self._subsystem_checks())
        results.extend(self._connector_checks())
        return results

    def run_active(self) -> bool:
        """True when a run owns the instruments (pings are skipped)."""
        if self._exp is None:
            return False
        try:
            return self._exp.state in _ACTIVE_STATES
        except Exception:  # pragma: no cover - defensive
            return False

    # -- check runner ---------------------------------------------------------
    def _run(
        self,
        name: str,
        category: str,
        fn: Callable[[], Tuple[CheckStatus, str]],
    ) -> CheckResult:
        """Run one check function, turning any exception into a FAIL row."""
        start = time.perf_counter()
        try:
            status, detail = fn()
        except Exception as exc:  # noqa: BLE001 - a check must never raise
            logger.opt(exception=exc).debug("diagnostic {!r} raised", name)
            status, detail = CheckStatus.FAIL, "check raised: {!r}".format(exc)
        return CheckResult(
            name, category, status, detail, time.perf_counter() - start
        )

    # -- environment ----------------------------------------------------------
    def _environment_checks(self) -> List[CheckResult]:
        return [self._run("Setup", "Environment", self._check_setup)]

    def _check_setup(self) -> Tuple[CheckStatus, str]:
        name = self._sys.setup_name()
        if not name:
            return CheckStatus.WARN, "no setup loaded"
        emulated = " (emulated)" if self._sys.is_emulated() else ""
        return CheckStatus.OK, "{}{}".format(name, emulated)

    # -- locations ------------------------------------------------------------
    def _location_checks(self) -> List[CheckResult]:
        """Report where setups, the ``.env``, and the config home live on disk.

        Purely informational (no I/O beyond a ``stat``/``glob``): the point is
        to show the resolved paths so an operator knows where to drop a setup
        YAML (user setups are not shipped) and where secrets are read from.
        """
        return [
            self._run("Setups (user)", "Locations", self._check_setups_user),
            self._run(
                "Setups (built-in)", "Locations", self._check_setups_builtin
            ),
            self._run(".env (secrets)", "Locations", self._check_env_file),
            self._run("Config home", "Locations", self._check_config_home),
        ]

    def _check_setups_user(self) -> Tuple[CheckStatus, str]:
        """Writable per-user setups dir — where to drop e.g. Ibidi.yaml."""
        from PycroFlow import configs

        udir = configs.user_setups_dir()
        via = (
            " (via PYCROFLOW_SETUPS_DIR)"
            if os.environ.get("PYCROFLOW_SETUPS_DIR")
            else ""
        )
        if not udir.is_dir():
            detail = (
                "{}{} — does not exist yet (created on first save; "
                "drop <name>.yaml here)".format(udir, via)
            )
            return CheckStatus.WARN, detail
        names = sorted(p.stem for p in udir.glob("*.yaml"))
        if not names:
            detail = "{}{} — empty (drop <name>.yaml here)".format(udir, via)
            return CheckStatus.WARN, detail
        return CheckStatus.OK, "{}{} — {} setup(s): {}".format(
            udir, via, len(names), ", ".join(names)
        )

    def _check_setups_builtin(self) -> Tuple[CheckStatus, str]:
        """Read-only shipped setups dir (emulated setups + Template)."""
        from PycroFlow import configs

        sdir = configs.builtin_setups_dir()
        names = (
            sorted(p.stem for p in sdir.glob("*.yaml"))
            if sdir.is_dir()
            else []
        )
        return CheckStatus.OK, "{} — read-only: {}".format(
            sdir, ", ".join(names) or "(none)"
        )

    def _check_env_file(self) -> Tuple[CheckStatus, str]:
        """The ``.env`` holding connectivity secrets (registry token …)."""
        from PycroFlow import setup_core

        ep = setup_core.env_path()
        if ep.is_file():
            detail = (
                "{} — present (registry URL/token, monet, "
                "spill port)".format(ep)
            )
            return CheckStatus.OK, detail
        detail = "{} — not present (using shell env / defaults)".format(ep)
        return CheckStatus.WARN, detail

    def _check_config_home(self) -> Tuple[CheckStatus, str]:
        """``PYCROFLOW_HOME`` (set by the frozen launcher) or its fallback."""
        home = os.environ.get("PYCROFLOW_HOME")
        if home:
            return CheckStatus.OK, "{} (PYCROFLOW_HOME)".format(home)
        if os.environ.get("PYCROFLOW_SETUPS_DIR"):
            # Setups are explicitly redirected, so there is no single home dir
            # (the actual setups dir is shown in the "Setups (user)" row).
            return (
                CheckStatus.OK,
                "PYCROFLOW_HOME unset (setups via PYCROFLOW_SETUPS_DIR)",
            )
        # No frozen launcher: the per-user config base is the setups dir's
        # parent — resolve + show it so the location is never left implicit.
        from PycroFlow import configs

        base = configs.user_setups_dir().parent
        detail = "{} (PYCROFLOW_HOME unset; per-user default)".format(base)
        return CheckStatus.OK, detail

    # -- subsystems -----------------------------------------------------------
    def _subsystem_checks(self) -> List[CheckResult]:
        results: List[CheckResult] = []
        states = self._sys.connection_states()
        active = self.run_active()

        # Fluid: connection, then a serial ping of each device.
        results.append(self._connection_row("Fluid", states.get("fluid")))
        fs = self._sys.fluid_system
        if fs is not None:
            if active:
                results.append(
                    CheckResult(
                        "Fluid · devices",
                        "Subsystems",
                        CheckStatus.SKIP,
                        "skipped during a run (orchestrator owns the bus)",
                    )
                )
            else:
                results.extend(self._fluid_device_pings(fs))

        # Imaging: connection, then an MM Core ping.
        results.append(self._connection_row("Imaging", states.get("imaging")))
        if self._sys.imaging_system is not None:
            if active:
                results.append(
                    CheckResult(
                        "Imaging · MM Core",
                        "Subsystems",
                        CheckStatus.SKIP,
                        "skipped during a run",
                    )
                )
            else:
                results.append(
                    self._run(
                        "Imaging · MM Core",
                        "Subsystems",
                        self._check_mm_core,
                    )
                )

        # Illumination: connection, then the monet config / laser lines.
        results.append(
            self._connection_row("Illumination", states.get("illumination"))
        )
        if self._sys.illumination_system is not None:
            results.append(
                self._run(
                    "Illumination · lasers",
                    "Subsystems",
                    self._check_lasers,
                )
            )
        return results

    @staticmethod
    def _connection_row(label: str, connected) -> CheckResult:
        status = CheckStatus.OK if connected else CheckStatus.WARN
        detail = "connected" if connected else "not connected"
        return CheckResult(label, "Subsystems", status, detail)

    def _fluid_device_pings(self, fs) -> List[CheckResult]:
        """One serial ``get_status`` round-trip per pump / valve / multiplexer."""
        results: List[CheckResult] = []
        mux = getattr(fs, "multiplexer", None)
        for attr in ("pump_a", "pump_out"):
            pump = getattr(fs, attr, None)
            if pump is not None:
                results.append(
                    self._ping_device("Fluid · {}".format(attr), pump)
                )
                results.append(self._valve_type_row(attr))
                results.append(self._valve_position_row(attr))
        if mux is not None:
            results.append(self._ping_device("Fluid · ibidi multiplexer", mux))
        for addr, valve in (getattr(fs, "valve_a", {}) or {}).items():
            if valve is mux:
                continue  # already pinged as the multiplexer
            results.append(
                self._ping_device("Fluid · valve {}".format(addr), valve)
            )
        return results

    def _ping_device(self, label: str, device) -> CheckResult:
        def fn() -> Tuple[CheckStatus, str]:
            get_status = getattr(device, "get_status", None)
            if not callable(get_status):
                return CheckStatus.SKIP, "no get_status()"
            reply = get_status()
            if reply:
                return CheckStatus.OK, "responsive: {}".format(
                    str(reply).strip()
                )
            return CheckStatus.FAIL, "no response"

        return self._run(label, "Subsystems", fn)

    def _valve_type_row(self, attr: str) -> CheckResult:
        """Report a pump's firmware valve type (hardware/DIP) vs the config.

        Uses the **power-on** type read before PycroFlow's optional
        ``setValveType`` — the real hardware/DIP state — so the row is not
        just an echo of the software override. The current (post-override) type
        is appended when it differs. For a **distribution** valve a mismatch is
        the signature of a head stuck at a smaller port count (ports beyond it
        don't move). A **Y / single** valve drives in/out regardless of its
        code, so a mismatch there is OK, not WARN.
        """
        from PycroFlow.hamilton_components import VALVE_TYPE_NAMES

        def name(code):
            return VALVE_TYPE_NAMES.get(str(code).strip(), "unknown")

        def fn() -> Tuple[CheckStatus, str]:
            poweron = self._sys.pump_poweron_valve_type(attr)
            current = self._sys.pump_valve_type(attr)
            # Prefer the power-on (hardware/DIP) value; fall back to current.
            reported = poweron if poweron is not None else current
            if reported is None:
                return CheckStatus.SKIP, "no valve-type query"
            reported = str(reported).strip()
            detail = "hardware (power-on): type {} ({})".format(
                reported, name(reported)
            )
            if current is not None and str(current).strip() != reported:
                detail += "; now (after setValveType): type {} ({})".format(
                    str(current).strip(), name(current)
                )
            configured = self._sys.configured_valve_type(attr)
            if configured is None:
                return CheckStatus.OK, detail
            detail += "; config: type {} ({})".format(
                configured, name(configured)
            )
            # A Y / single valve drives in/out with the I/O position commands
            # regardless of the firmware's valve-type code, so a mismatch there
            # is harmless — only a distribution valve's port count matters.
            if configured == "1":
                return (
                    CheckStatus.OK,
                    detail + " — in/out only, port count n/a",
                )
            if configured != reported:
                return CheckStatus.WARN, (
                    detail + " — MISMATCH: the hardware valve type differs "
                    "from the config; check the valve-type DIP switch and "
                    "power-cycle"
                )
            return CheckStatus.OK, detail

        return self._run(
            "Fluid · {} valve type".format(attr), "Subsystems", fn
        )

    def _valve_position_row(self, attr: str) -> CheckResult:
        """Report a pump's firmware-reported current valve position.

        The *hardware's* reported position — distinct from the last commanded
        one. After a manual "Move pump valve" to a port that didn't move, this
        shows where the valve actually is, so an ignored command (reported
        position != the one sent) is visible.
        """

        def fn() -> Tuple[CheckStatus, str]:
            pos = self._sys.pump_valve_position(attr)
            if pos is None:
                return CheckStatus.SKIP, "no position query"
            return CheckStatus.OK, "at position {}".format(str(pos).strip())

        return self._run(
            "Fluid · {} valve position".format(attr), "Subsystems", fn
        )

    def _check_mm_core(self) -> Tuple[CheckStatus, str]:
        img = self._sys.imaging_system
        core = getattr(img, "core", None)
        if core is None:
            return CheckStatus.WARN, "no Micro-Manager Core handle"
        for meth in ("get_version_info", "getVersionInfo"):
            fn = getattr(core, meth, None)
            if callable(fn):
                return CheckStatus.OK, "responsive: {}".format(
                    str(fn()).strip()[:80]
                )
        return CheckStatus.OK, "Core handle present"

    def _check_lasers(self) -> Tuple[CheckStatus, str]:
        lasers = self._sys.laser_options()
        if lasers:
            return CheckStatus.OK, "{} laser line(s): {}".format(
                len(lasers), ", ".join(str(x) for x in lasers)
            )
        return CheckStatus.WARN, "no laser lines from the monet config"

    # -- connectors -----------------------------------------------------------
    def _connector_checks(self) -> List[CheckResult]:
        return [
            self._run(
                "Registry · client", "Connectors", self._check_registry_client
            ),
            self._run(
                "Registry · reachability",
                "Connectors",
                self._check_registry_reachable,
            ),
            self._run(
                "monet · library", "Connectors", self._check_monet_library
            ),
            self._run(
                "monet · configs", "Connectors", self._check_monet_configs
            ),
            self._run(
                "monet · microscope",
                "Connectors",
                self._check_monet_microscope,
            ),
            self._run(
                "monet · database",
                "Connectors",
                self._check_monet_database,
            ),
        ]

    def _check_registry_client(self) -> Tuple[CheckStatus, str]:
        url = os.environ.get("PAINT_REGISTRY_URL")
        if not url:
            return (
                CheckStatus.SKIP,
                "not configured (PAINT_REGISTRY_URL unset)",
            )
        try:
            import picasso_registry.buffered_client  # noqa: F401
        except Exception:
            return (
                CheckStatus.WARN,
                "configured but picasso_registry is not installed",
            )
        token = "set" if os.environ.get("PAINT_REGISTRY_TOKEN") else "unset"
        return CheckStatus.OK, "client available; token {}".format(token)

    def _check_registry_reachable(self) -> Tuple[CheckStatus, str]:
        """Probe the registry's public ``/health`` endpoint.

        Hitting the base URL would 404 on most API servers (the root path has
        no route) and read as a false warning, so we probe ``/health``, which
        picasso-registry serves unauthenticated as ``{status, version}``.
        """
        base = os.environ.get("PAINT_REGISTRY_URL")
        if not base:
            return (
                CheckStatus.SKIP,
                "not configured (PAINT_REGISTRY_URL unset)",
            )
        token = os.environ.get("PAINT_REGISTRY_TOKEN")
        root = base.rstrip("/")
        reachable, code, body = self._probe_url(root + "/health", token)
        if not reachable:
            return CheckStatus.FAIL, "unreachable: {}".format(body)
        if code == 200:
            info = self._parse_health(body)
            healthy = (
                "healthy ({})".format(info) if info else "reachable (HTTP 200)"
            )
            # /health is deliberately unauthenticated, so a green health says
            # nothing about whether this machine can WRITE records. Probe a
            # guarded (read-scoped), side-effect-free endpoint with the token.
            auth_reachable, auth_code, _ = self._probe_url(
                root + "/handoff?limit=1", token
            )
            if auth_reachable and auth_code in (401, 403):
                if token:
                    return (
                        CheckStatus.WARN,
                        "{}, but the token was rejected (HTTP {}) — writes "
                        "will fail".format(healthy, auth_code),
                    )
                return (
                    CheckStatus.WARN,
                    "{}, but writes require a bearer token (HTTP {}) and "
                    "PAINT_REGISTRY_TOKEN is unset".format(healthy, auth_code),
                )
            if auth_reachable and auth_code == 200:
                if token:
                    return CheckStatus.OK, "{}; token accepted".format(healthy)
                return (
                    CheckStatus.OK,
                    "{}; server auth disabled".format(healthy),
                )
            return CheckStatus.OK, healthy
        if code == 404:
            return (
                CheckStatus.WARN,
                "reachable but /health 404 (old or misconfigured server?)",
            )
        if code in (401, 403):
            return (
                CheckStatus.WARN,
                "reachable but auth rejected (HTTP {} — check "
                "PAINT_REGISTRY_TOKEN)".format(code),
            )
        return CheckStatus.WARN, "reachable (HTTP {})".format(code)

    def _probe_url(
        self, url: str, token: Optional[str] = None
    ) -> Tuple[bool, Optional[int], str]:
        """GET ``url`` with a short timeout.

        Returns ``(reachable, http_code, body_or_reason)``: ``reachable`` is
        True whenever the server answered at all (any HTTP status, including an
        error status, means the host is up). Any bearer ``token`` goes in the
        ``Authorization`` header and is never returned in the body/reason.
        """
        req = urllib.request.Request(url, method="GET")
        if token:
            req.add_header("Authorization", "Bearer {}".format(token))
        try:
            with urllib.request.urlopen(
                req, timeout=self._http_timeout
            ) as resp:
                body = resp.read(512).decode("utf-8", "replace")
                return True, resp.getcode(), body
        except urllib.error.HTTPError as exc:
            return True, exc.code, exc.reason or ""
        except urllib.error.URLError as exc:
            return False, None, str(exc.reason)
        except (TimeoutError, socket.timeout):
            return (
                False,
                None,
                "timed out after {:.0f}s".format(self._http_timeout),
            )

    @staticmethod
    def _parse_health(body: str) -> Optional[str]:
        """Pull ``status`` / ``version`` out of a JSON ``/health`` body."""
        try:
            data = json.loads(body)
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        parts = []
        if data.get("status") is not None:
            parts.append("status={}".format(data["status"]))
        if data.get("version") is not None:
            parts.append("version={}".format(data["version"]))
        return ", ".join(parts) if parts else None

    @staticmethod
    def _import_monet():
        """Return the ``monet`` module, or None if it cannot be imported."""
        try:
            import monet

            return monet
        except Exception:
            return None

    def _monet_setup_name(self) -> Optional[str]:
        """The monet ``CONFIGS`` key the loaded setup illuminates with.

        This is the *microscope* requested (``illumination.config``), which may
        differ from the setup's own name. None when no setup is loaded.
        """
        getter = getattr(self._sys, "get_monet_setup", None)
        if not callable(getter):
            return None
        try:
            return getter()
        except Exception:  # pragma: no cover - defensive
            return None

    def _check_monet_library(self) -> Tuple[CheckStatus, str]:
        monet = self._import_monet()
        if monet is None:
            return CheckStatus.WARN, "monet is not installed"
        # In tests / without the real package monet is a MagicMock, whose
        # CONFIGS is not a real dict — flag that rather than reporting healthy.
        if not isinstance(getattr(monet, "CONFIGS", None), dict):
            return (
                CheckStatus.WARN,
                "monet imported but appears mocked (CONFIGS is not a dict)",
            )
        return CheckStatus.OK, "monet library importable (local)"

    def _check_monet_configs(self) -> Tuple[CheckStatus, str]:
        """Whether monet's config + protocol YAMLs have been loaded."""
        monet = self._import_monet()
        if monet is None:
            return CheckStatus.SKIP, "monet not installed"
        configs = getattr(monet, "CONFIGS", None)
        protocols = getattr(monet, "PROTOCOLS", None)
        if not isinstance(configs, dict) or not isinstance(protocols, dict):
            return (
                CheckStatus.WARN,
                "CONFIGS/PROTOCOLS not loaded (monet uninitialised or mocked)",
            )
        if not configs:
            return CheckStatus.WARN, "no monet configs loaded (0 microscopes)"
        detail = "{} config(s), {} protocol(s)".format(
            len(configs), len(protocols)
        )
        if not protocols:
            return (
                CheckStatus.WARN,
                "configs loaded but no protocols — " + detail,
            )
        return CheckStatus.OK, detail

    def _check_monet_microscope(self) -> Tuple[CheckStatus, str]:
        """Whether the microscope the setup requests exists in monet."""
        name = self._monet_setup_name()
        if not name:
            return (
                CheckStatus.SKIP,
                "no microscope requested (no setup / illumination config)",
            )
        monet = self._import_monet()
        if monet is None:
            return CheckStatus.SKIP, "monet not installed"
        configs = getattr(monet, "CONFIGS", None)
        protocols = getattr(monet, "PROTOCOLS", None)
        if not isinstance(configs, dict):
            return (
                CheckStatus.WARN,
                "cannot verify {!r}: monet.CONFIGS unavailable".format(name),
            )
        in_configs = name in configs
        in_protocols = isinstance(protocols, dict) and name in protocols
        if in_configs and in_protocols:
            return CheckStatus.OK, "{!r} found (config + protocol)".format(
                name
            )
        if in_configs:
            return (
                CheckStatus.WARN,
                "{!r} has a config but no protocol".format(name),
            )
        have = ", ".join(sorted(configs)) if configs else "none"
        return (
            CheckStatus.FAIL,
            "{!r} not found in monet configs (have: {})".format(name, have),
        )

    def _check_monet_database(self) -> Tuple[CheckStatus, str]:
        """Whether the microscope's calibration database is reachable.

        monet configs name the calibration store in ``database``: nowadays a
        monet calibration *server* URL (``http(s)://…``), historically a local
        ``.xlsx`` file. A URL is probed via :func:`monet.io.check_server_auth`
        (``GET /health`` + ``/auth/whoami``); a file path is checked for
        existence.
        """
        name = self._monet_setup_name()
        if not name:
            return CheckStatus.SKIP, "no microscope requested"
        monet = self._import_monet()
        if monet is None:
            return CheckStatus.SKIP, "monet not installed"
        configs = getattr(monet, "CONFIGS", None)
        if not isinstance(configs, dict):
            return CheckStatus.SKIP, "monet.CONFIGS unavailable"
        mconfig = configs.get(name)
        if not isinstance(mconfig, dict):
            return CheckStatus.SKIP, "no config for {!r}".format(name)
        db = mconfig.get("database")
        if not isinstance(db, str) or not db:
            return (
                CheckStatus.WARN,
                "config {!r} names no calibration database".format(name),
            )
        if db.startswith("http://") or db.startswith("https://"):
            return self._check_monet_server(db)
        # Legacy local calibration file (e.g. an .xlsx workbook).
        if os.path.exists(db):
            return CheckStatus.OK, "local calibration file present: {}".format(
                db
            )
        return (
            CheckStatus.WARN,
            "local calibration file not found (path may be relative to "
            "monet's working dir): {}".format(db),
        )

    def _check_monet_server(self, url: str) -> Tuple[CheckStatus, str]:
        # Prefer monet's own client probe (authoritative, same token logic),
        # but it lives in monet.io, which pulls in matplotlib/pandas/numpy/
        # icecream — often absent on a minimal rig env even when `import monet`
        # works. So fall back to a stdlib /health probe when it can't load.
        info = self._monet_server_auth(url)
        if info is None:
            return self._probe_monet_health(url)
        detail = info.get("detail") or url
        if not info.get("reachable"):
            return CheckStatus.FAIL, "database server unreachable: {}".format(
                detail
            )
        if info.get("ok"):
            return (
                CheckStatus.OK,
                "database server reachable + authorized — {}".format(detail),
            )
        return (
            CheckStatus.WARN,
            "database server reachable but auth failed — {}".format(detail),
        )

    def _probe_monet_health(self, url: str) -> Tuple[CheckStatus, str]:
        """Reachability probe of a monet server using only stdlib HTTP.

        Used when :func:`monet.io.check_server_auth` can't be imported. The
        server's ``/health`` is public; ``/auth/whoami`` reports auth with the
        ``PAINT_MONET_TOKEN`` monet itself would send.
        """
        base = url.rstrip("/")
        reachable, code, body = self._probe_url(base + "/health")
        if not reachable:
            return (
                CheckStatus.FAIL,
                "database server unreachable: {} ({})".format(url, body),
            )
        if code != 200:
            return CheckStatus.WARN, "{} answered /health with HTTP {}".format(
                url, code
            )
        # Reachable; probe auth with the same token monet uses.
        token = os.environ.get("PAINT_MONET_TOKEN")
        _, auth_code, _ = self._probe_url(base + "/auth/whoami", token)
        if auth_code in (401, 403):
            return (
                CheckStatus.WARN,
                "reachable but auth failed (HTTP {} — check "
                "PAINT_MONET_TOKEN): {}".format(auth_code, url),
            )
        return (
            CheckStatus.OK,
            "database server reachable ({} /health ok)".format(url),
        )

    def _monet_server_auth(self, url: str):
        """Call monet's client-side server probe, or None if unavailable.

        Returns the :func:`monet.io.check_server_auth` dict (reachability +
        auth), or None when monet.io can't be imported (its heavy import
        chain) or is mocked — the caller then falls back to a stdlib probe.
        """
        try:
            from monet.io import check_server_auth
        except Exception as exc:
            logger.debug(
                "monet.io unavailable ({!r}); using stdlib probe", exc
            )
            return None
        try:
            result = check_server_auth(url, timeout=self._http_timeout)
        except Exception as exc:  # never let a probe break the check
            logger.debug("monet check_server_auth raised: {!r}", exc)
            return None
        return result if isinstance(result, dict) else None


__all__ = [
    "CheckStatus",
    "CheckResult",
    "DiagnosticsService",
    "summarize",
]
