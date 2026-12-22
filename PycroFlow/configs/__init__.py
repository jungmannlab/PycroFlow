"""Instrument-specific configs shipped with PycroFlow.

This subpackage holds YAML descriptions of instrument hardware — valves,
pumps, reservoirs, tubing volumes — previously baked into
``hamilton_architecture.py`` as module-scope dicts.

Per-microscope setups (``setups/<name>.yaml``, loaded by :func:`load_setup`)
group hardware by **role**, each role naming the driver serving it:

* ``fluid`` — ``pumps`` (``driver: hamilton-psd``), ``multiplexer``
  (``driver: hamilton-mvp`` with ``valves``, or ``driver: ibidi-multiflow``
  with its own serial ``port``), ``flush_pos``, ``reservoirs``, ``tubing``
* ``imaging`` — ``pfs_pars``
* ``illumination`` — ``{backend: monet, config: <monet.CONFIGS key>}``; the
  monet config names the *microscope*, which may differ from the setup's own
  name (see :func:`monet_config` and ADR 008)

:class:`LegacyArchitecture` still consumes a flat, vendor-shaped config dict;
:func:`assemble_hamilton_config` is the single translation point.

The package data is included via ``[tool.setuptools.package-data]`` in
``pyproject.toml``.
"""

import copy
import os
import shutil
from pathlib import Path

import yaml
from loguru import logger

_CONFIG_DIR = Path(__file__).resolve().parent
_SETUP_DIR = _CONFIG_DIR / "setups"

#: Multiplexer drivers a setup's ``fluid.multiplexer.driver`` may name.
HAMILTON_MVP = "hamilton-mvp"
IBIDI_MULTIFLOW = "ibidi-multiflow"
MULTIPLEXER_DRIVERS = (HAMILTON_MVP, IBIDI_MULTIFLOW)


def user_setups_dir():
    """Return the per-user directory for local (uncommitted) setup configs.

    A microscope setup describes one lab's specific rig, so it does not belong
    in the shipped package (that only carries the emulated setups + a template).
    Real setups live in a per-user directory instead, discovered here.

    Resolution order:

    1. the ``PYCROFLOW_SETUPS_DIR`` environment variable, used verbatim;
    2. ``<PYCROFLOW_HOME>/setups`` when the frozen-GUI launcher set
       ``PYCROFLOW_HOME``;
    3. the per-user config location otherwise —
       ``%LOCALAPPDATA%\\PycroFlow\\setups`` on Windows,
       ``$XDG_CONFIG_HOME/PycroFlow/setups`` (``~/.config`` default) elsewhere.

    The directory is not created here; :func:`save_setup` creates it on write.
    """
    override = os.environ.get("PYCROFLOW_SETUPS_DIR")
    if override:
        return Path(override)
    home = os.environ.get("PYCROFLOW_HOME")
    if home:
        base = Path(home)
    elif os.name == "nt":
        base = (
            Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PycroFlow"
        )
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
        base = Path(xdg) / "PycroFlow"
    return base / "setups"


def builtin_setups_dir():
    """Return the shipped (read-only) setups directory inside the package.

    Only the emulated setups and ``Template.yaml`` ship here; real microscope
    rigs are user-local (:func:`user_setups_dir`). Exposed so the diagnostics
    can show operators where the built-ins live.
    """
    return _SETUP_DIR


def _setup_file(name):
    """Resolve a setup *name* to its YAML path.

    A bare setup name resolves to the user-local
    ``<user_setups_dir>/<name>.yaml`` when that file exists, else the built-in
    ``configs/setups/<name>.yaml`` — so a user-local setup shadows a built-in
    of the same name. A value is treated as an explicit path (returned
    unchanged) only when it has a directory component or a YAML suffix, so a
    dotted bare name like ``'Mercury.v2'`` still resolves to
    ``Mercury.v2.yaml`` rather than being opened literally.
    """
    p = Path(name)
    if p.parent != Path(".") or p.suffix.lower() in (".yaml", ".yml"):
        return p
    user = user_setups_dir() / f"{name}.yaml"
    if user.is_file():
        return user
    return _SETUP_DIR / f"{name}.yaml"


def _resolve(path_or_name, suffix, base=None):
    """Accept either a bare name ('default') or a path; return a Path."""
    p = Path(path_or_name)
    if p.suffix == "":
        p = (base or _CONFIG_DIR) / f"{path_or_name}{suffix}"
    return p


def _records_to_tubing(records):
    """Convert the on-disk tubing record list to a tuple-keyed dict.

    YAML cannot represent tuple keys, so tubing volumes are stored as
    ``{from, to, volume}`` records that round-trip to
    ``{('from', 'to'): volume, ...}``.
    """
    result = {}
    for record in records:
        result[(record["from"], record["to"])] = record["volume"]
    return result


def load_legacy_system(name="legacy_system"):
    """Load a legacy system config YAML and return the parsed dict.

    ``name`` may be either a basename (e.g. ``'legacy_system'``) found in
    :mod:`PycroFlow.configs`, or an absolute / relative path to a YAML file.
    """
    path = _resolve(name, ".yaml")
    with open(path) as f:
        return yaml.safe_load(f)


def load_legacy_tubing(name="legacy_tubing"):
    """Load a legacy tubing config and convert list-of-records to
    tuple-keyed dict, matching the original in-source dict shape.

    YAML cannot natively represent tuple keys, so the on-disk format is::

        - from: R21
          to: pump_a
          volume: 365

    which round-trips to ``{('R21', 'pump_a'): 365, ...}``.
    """
    path = _resolve(name, ".yaml")
    with open(path) as f:
        records = yaml.safe_load(f)
    return _records_to_tubing(records)


# --- Per-microscope setup (hardware) configs -----------------------------


def list_setups():
    """Return the names of the available setup configs.

    The union of the shipped built-in setups (``configs/setups/*.yaml`` — the
    emulated setups + the template) and the user-local setups
    (:func:`user_setups_dir`), sorted and de-duplicated. A user-local setup
    shadows a built-in of the same name when loaded.

    Returns
    -------
    list of str
        Sorted base names (e.g. the shipped
        ``['Emulator', 'EmulatorCam', 'IbidiEmulator']`` plus any user-local
        setups).
    """
    names = set()
    if _SETUP_DIR.is_dir():
        names.update(p.stem for p in _SETUP_DIR.glob("*.yaml"))
    udir = user_setups_dir()
    if udir.is_dir():
        names.update(p.stem for p in udir.glob("*.yaml"))
    return sorted(names)


def setup_path(name):
    """Return the on-disk path to a setup's YAML file for READING.

    ``name`` is a setup basename (resolved user-local-first, see
    :func:`_setup_file`) or a path. For *writing* edited values back use
    :func:`user_setup_path` — a bare built-in resolves here to the shipped
    package dir, which is read-only (and a wiped temp dir in the frozen GUI).
    """
    return str(_setup_file(name))


def user_setup_path(name):
    """Return the **user-dir** path a setup is written to (never the package).

    Writes always go to :func:`user_setups_dir`, so editing a built-in setup
    forks an editable copy there (which then shadows the built-in on load) and
    nothing is ever written to the shipped/bundled dir — which is read-only, or
    the wiped ``sys._MEIPASS`` unpack dir in the frozen one-file exe. A value
    that is already a path is returned unchanged.
    """
    if Path(name).suffix != "":
        return str(Path(name))
    return str(user_setups_dir() / f"{name}.yaml")


def load_setup_file(name):
    """Return a setup's raw, on-disk YAML content (un-normalised).

    Unlike :func:`load_setup` — which normalises to the role-based layout and
    converts tubing to a tuple-keyed dict — this returns the dict exactly as
    written on disk. It is the clone source that pairs with :func:`save_setup`:
    ``save_setup(name, edit(load_setup_file(src)))`` round-trips safely, whereas
    feeding :func:`load_setup`'s normalised result to :func:`save_setup` would
    fail (tuple keys are not YAML-serialisable). Resolution is user-local-first,
    see :func:`_setup_file`.

    Parameters
    ----------
    name : str
        Setup name (user-local-first, else built-in) or path.

    Returns
    -------
    dict
        The parsed YAML, unmodified.
    """
    with open(_setup_file(name)) as f:
        return yaml.safe_load(f)


def save_setup(name, data):
    """Write a setup to the per-user setups dir as ``<name>.yaml``.

    Creates :func:`user_setups_dir` if needed, backs up an existing file to
    ``<name>.yaml.bak``, and writes atomically. ``data`` must be the on-disk
    setup shape (tubing as ``{from, to, volume}`` records, not the tuple-keyed
    dict :func:`load_setup` returns) — use :func:`load_setup_file` as the clone
    source, not :func:`load_setup`.

    Parameters
    ----------
    name : str
        Setup basename (no extension).
    data : dict
        The setup content to serialise.

    Returns
    -------
    pathlib.Path
        The path written.
    """
    udir = user_setups_dir()
    udir.mkdir(parents=True, exist_ok=True)
    dest = udir / f"{name}.yaml"
    if dest.is_file():
        shutil.copy2(dest, dest.with_name(dest.name + ".bak"))
    tmp = dest.with_name(dest.name + ".tmp")
    with open(tmp, "w") as f:
        yaml.safe_dump(data, f, sort_keys=False)
    os.replace(tmp, dest)
    return dest


def load_setup(name):
    """Load a per-microscope setup (hardware) config.

    ``name`` is a setup basename in ``configs/setups`` (e.g. ``'Mercury'``)
    or a path to a YAML file. The result is normalised to the role-based
    layout (``fluid`` / ``imaging`` / ``illumination``, see
    :func:`_normalize_setup`) and ``fluid.tubing`` is converted to the
    tuple-keyed dict shape used by :class:`LegacyArchitecture`.

    Parameters
    ----------
    name : str
        Setup name (user-local-first, else built-in) or path.

    Returns
    -------
    dict
        The normalised setup.
    """
    path = _setup_file(name)
    with open(path) as f:
        setup = yaml.safe_load(f)
    return _normalize_setup(setup, source=path)


def _normalize_setup(setup, source=None):
    """Return ``setup`` in the canonical role-based layout.

    Setups group hardware by *role* — ``fluid`` (pumps, multiplexer,
    reservoirs, tubing), ``imaging``, ``illumination`` — with each role naming
    the driver that serves it. The historical layout grouped by *vendor*
    (a single ``hamilton:`` block that also held the ibidi multiplexer, plus a
    top-level ``tubing:``); it is translated here so old setup files keep
    working, with a deprecation warning.

    Parameters
    ----------
    setup : dict
        A parsed setup YAML in either layout.
    source : path-like, optional
        Where it was read from — only used in the deprecation message.

    Returns
    -------
    dict
        The setup with a ``fluid`` block and an ``illumination`` block;
        ``fluid['tubing']`` is a tuple-keyed dict.
    """
    setup = copy.deepcopy(setup)
    if "hamilton" in setup:
        setup = _translate_legacy_setup(setup, source=source)

    fluid = setup.setdefault("fluid", {})
    if isinstance(fluid.get("tubing"), list):
        fluid["tubing"] = _records_to_tubing(fluid["tubing"])

    illu = setup.setdefault("illumination", {})
    illu.setdefault("backend", "monet")
    # Before illumination had its own block the setup's own name doubled as
    # the monet config key. Keep that as the fallback.
    if not illu.get("config"):
        illu["config"] = setup.get("setup")
    return setup


def _translate_legacy_setup(setup, source=None):
    """Translate a vendor-grouped (``hamilton:``) setup to the role layout."""
    logger.warning(
        "setup {} uses the deprecated vendor-grouped 'hamilton:' layout; "
        "please migrate it to the role-based 'fluid:' layout "
        "(see configs/setups/Mercury.yaml)".format(
            source if source is not None else setup.get("setup")
        )
    )
    hamilton = setup.pop("hamilton")
    fluid = {"system_type": hamilton.get("system_type", "legacy")}

    pumps = {"driver": "hamilton-psd", "interface": hamilton["interface"]}
    for key in ("pump_a", "pump_out"):
        if key in hamilton:
            pumps[key] = hamilton[key]
    fluid["pumps"] = pumps

    if hamilton.get("ibidi"):
        mux = dict(hamilton["ibidi"])
        mux["driver"] = IBIDI_MULTIFLOW
    else:
        mux = {"driver": HAMILTON_MVP, "valves": hamilton.get("valve_a", [])}
    fluid["multiplexer"] = mux

    for src, dst in (
        ("flush_pos", "flush_pos"),
        ("valve_flush", "valve_flush"),
        ("reservoir_a_manifold", "reservoirs"),
    ):
        if src in hamilton:
            fluid[dst] = hamilton[src]
    if "tubing" in setup:
        fluid["tubing"] = setup.pop("tubing")

    setup["fluid"] = fluid
    return setup


def monet_config(setup):
    """Return the monet ``CONFIGS`` key a setup's illumination uses.

    The monet config names the *microscope* whose lasers are driven; a setup
    name may differ from it (e.g. the ``Ibidi`` fluidics setup running on the
    ``Mercury`` microscope). Falls back to the setup's own name for setups
    that predate the ``illumination`` block.

    Parameters
    ----------
    setup : dict or None
        A setup from :func:`load_setup`.

    Returns
    -------
    str or None
        The monet config name, or None if none is configured.
    """
    if not setup:
        return None
    illu = setup.get("illumination") or {}
    return illu.get("config") or setup.get("setup")


def setup_reservoirs(setup):
    """Return a setup's reservoir manifold entries (empty list if none)."""
    if not setup:
        return []
    return (setup.get("fluid") or {}).get("reservoirs", []) or []


def _flatten_fluid_config(fluid):
    """Flatten a role-based ``fluid`` block into a legacy hamilton config.

    :class:`LegacyArchitecture` still consumes the flat, vendor-shaped dict
    (``interface`` / ``valve_a`` / ``ibidi`` / ``pump_a`` / ...); the setup
    files describe roles. This is the single translation point between them.
    """
    pumps = fluid.get("pumps", {})
    config = {
        "system_type": fluid.get("system_type", "legacy"),
        "interface": pumps["interface"],
    }
    for key in ("pump_a", "pump_out"):
        if key in pumps:
            config[key] = pumps[key]
    for key in ("flush_pos", "valve_flush"):
        if key in fluid:
            config[key] = fluid[key]

    mux = dict(fluid.get("multiplexer") or {})
    driver = mux.pop("driver", HAMILTON_MVP)
    if driver == HAMILTON_MVP:
        config["valve_a"] = mux.pop("valves", [])
    elif driver == IBIDI_MULTIFLOW:
        # No Hamilton rotary valves: the ibidi unit multiplexes. Its remaining
        # keys (port/baud/channels/address) configure IbidiMultiplexer.
        config["valve_a"] = []
        config["ibidi"] = mux
    else:
        raise ValueError(
            "unknown fluid.multiplexer.driver {!r}; expected one of "
            "{}".format(driver, list(MULTIPLEXER_DRIVERS))
        )
    return config


def _warn_reservoir_wiring(hamilton, manifold):
    """Log loud warnings for reservoir ``valve_pos`` wiring mistakes.

    Catches the two silent failure modes behind an "a valve shows no
    reservoirs" symptom:

    * a ``valve_pos`` keyed by a valve **address that isn't wired** (e.g. the
      MVP is at address 2 but reservoirs reference key 3) — the route is
      silently dropped and that valve looks empty;
    * two reservoirs with **identical routing**, which therefore can't be
      selected independently.

    Non-integer keys (the ibidi multiplexer's ``ibidi`` channel key) are left
    alone. Best-effort: only logs, never raises.
    """
    valid = set()
    pump_a = hamilton.get("pump_a") or {}
    if isinstance(pump_a, dict) and pump_a.get("address") is not None:
        valid.add(pump_a["address"])
    for v in hamilton.get("valve_a") or []:
        if isinstance(v, dict) and v.get("address") is not None:
            valid.add(v["address"])

    seen_routes = {}
    for entry in manifold:
        rid = entry.get("id")
        vp = entry.get("valve_pos")
        if not isinstance(vp, dict):
            continue
        for valve in vp:
            if isinstance(valve, int) and valve not in valid:
                logger.warning(
                    "setup wiring: reservoir {} routes through valve address "
                    "{!r}, which is not wired in this setup (valves: {}). That "
                    "route is dropped, so the reservoir won't appear on that "
                    "valve.".format(rid, valve, sorted(valid, key=str))
                )
        route = frozenset(
            (k, tuple(v) if isinstance(v, list) else v) for k, v in vp.items()
        )
        if route in seen_routes and seen_routes[route] != rid:
            logger.warning(
                "setup wiring: reservoirs {} and {} share identical routing "
                "{} — they can't be selected independently.".format(
                    seen_routes[route], rid, dict(vp)
                )
            )
        else:
            seen_routes.setdefault(route, rid)


def assemble_hamilton_config(setup, fluid_settings=None):
    """Combine a setup's fluid hardware into a LegacyArchitecture config.

    The connected fluid system always wires the setup's **full reservoir
    manifold** (every candidate position), so it can be connected from the
    setup alone — no experiment design required — and a later design change is
    applied in place (:meth:`LegacyArchitecture.update_reservoirs`) with no
    serial reconnect. An experiment design only *overlays*: ``special_names``
    (overriding the setup's fixed flush-buffer/water roles), the ``cleaning``
    rounds, and the friendly ``reservoir_names`` labels (which mark the
    design's used subset — stored separately, not here).

    Parameters
    ----------
    setup : dict
        A setup config from :func:`load_setup` (``fluid`` block with the
        reservoir manifold and, optionally, the fixed-role ``special_names``).
    fluid_settings : dict, optional
        An experiment design's ``fluid.settings`` overlay — optional
        ``special_names`` (merged over the setup's), a ``cleaning`` block (or
        the legacy flat ``cleaning_reservoirs``), and ``reservoir_names``
        (validated against the manifold). Omit / empty to build from the setup
        alone.

    Returns
    -------
    (dict, dict)
        ``(hamilton_config, tubing_config)`` ready for
        ``LegacyArchitecture(hamilton_config, tubing_config)``.

    Raises
    ------
    KeyError
        If the design references a reservoir id not wired in the manifold.
    """
    fluid_settings = fluid_settings or {}
    fluid = copy.deepcopy(setup["fluid"])
    hamilton = _flatten_fluid_config(fluid)
    manifold = fluid.get("reservoirs", []) or []
    by_id = {entry["id"]: entry for entry in manifold}
    try:
        _warn_reservoir_wiring(hamilton, manifold)
    except Exception:  # advisory only — never block config assembly
        pass

    # special_names: the setup's fixed hardware roles (flush buffer, water),
    # overridden by anything the design specifies.
    special_names = dict(fluid.get("special_names", {}) or {})
    special_names.update(fluid_settings.get("special_names", {}) or {})

    # Cleaning config lives in the ``cleaning`` block (``cleaning_rounds`` =
    # one reservoir per round). Fall back to the legacy flat
    # ``cleaning_reservoirs`` list for designs predating the block.
    cleaning_block = dict(fluid_settings.get("cleaning") or {})
    if cleaning_block:
        cleaning = list(cleaning_block.get("cleaning_rounds", []) or [])
    else:
        cleaning = fluid_settings.get("cleaning_reservoirs", []) or []

    # Resolve each cleaning entry to a reservoir id. The GUI's cleaning-rounds
    # dropdown offers the design's friendly reservoir *names* (reservoir_names),
    # so accept those as well as int ids and special-role names (e.g. 'h2o');
    # the fluid backend keys cleaning purely on ids, so a name that reaches it
    # unresolved is silently skipped (the bug this fixes).
    name_to_id = {
        name: rid
        for rid, name in (
            fluid_settings.get("reservoir_names", {}) or {}
        ).items()
    }

    def _cleaning_id(res):
        if isinstance(res, int) and not isinstance(res, bool):
            return res
        if res in special_names:
            return special_names[res]
        if res in name_to_id:
            return name_to_id[res]
        raise KeyError(
            "Cleaning reservoir {!r} is not an int id, a special-role name "
            "({}), or a reservoir name ({})".format(
                res, sorted(special_names), sorted(name_to_id)
            )
        )

    cleaning = [_cleaning_id(res) for res in cleaning]

    # Validate every id the design references is actually wired — even though
    # reservoir_a is the full manifold, this catches a design/setup mismatch
    # (a typo'd reservoir id, a role pointing at an unwired position) early.
    referenced = list(fluid_settings.get("reservoir_names", {}).keys())
    referenced += list(special_names.values())
    referenced += cleaning
    for rid in referenced:
        if rid not in by_id:
            raise KeyError(
                "Reservoir id {!r} is not wired in setup {!r}'s "
                "fluid.reservoirs (which wires {})".format(
                    rid, setup.get("setup"), sorted(by_id)
                )
            )

    # The connected system wires the FULL manifold (all positions addressable).
    hamilton["reservoir_a"] = list(manifold)
    hamilton["special_names"] = special_names
    hamilton["cleaning_reservoirs"] = cleaning
    # Full cleaning config for clean_tubings() (the rounds plus the behaviour
    # knobs); the rounds mirror ``cleaning_reservoirs`` so legacy readers that
    # only know that key keep working.
    if cleaning_block:
        cleaning_block["cleaning_rounds"] = cleaning
        hamilton["cleaning"] = cleaning_block
    return hamilton, fluid.get("tubing", {})


def assemble_imaging_config(setup, design):
    """Build the imaging config from a setup + an experiment design.

    The setup supplies the fixed ``pfs_pars`` (under ``imaging``); the design
    supplies ``save_dir`` / ``base_name`` (and optionally ``use_positions``).

    Parameters
    ----------
    setup : dict
        A setup config from :func:`load_setup`.
    design : dict
        An experiment design dict (``save_dir``, ``base_name``, ``img``).

    Returns
    -------
    dict
        Config for :class:`PycroFlow.imaging.ImagingSystem`.
    """
    cfg = copy.deepcopy(setup.get("imaging", {}))
    cfg.setdefault("save_dir", design.get("save_dir", "."))
    cfg["base_name"] = design.get("base_name", "experiment")
    img = design.get("img", {})
    settings = img.get("settings", {}) if isinstance(img, dict) else {}
    for key in ("use_positions", "folder_structure", "filename_template"):
        if key in settings:
            cfg[key] = settings[key]
    return cfg
