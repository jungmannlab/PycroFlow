"""Hardware-control commands the frontends expose.

Wraps the fluid / imaging / illumination systems so the CLI (and future
GUI) can drive them without reaching into private attributes. Previous
``frontend_cli`` poked ``self.fluid_system._pump`` directly — that's the
sort of leakage this service eliminates.
"""

from __future__ import annotations

from loguru import logger


from PycroFlow.configs import HAMILTON_MVP, IBIDI_MULTIFLOW


def _as_wavelength(value):
    """Return ``value`` as an int wavelength if it parses, else unchanged.

    monet config keys may be YAML ints (``640``) or strings (``'640'``); the
    experiment design's ``laser`` field is an int.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _check_pump_valve_pos(pos):
    """Return a validated pump valve position: ``'in'``, ``'out'`` or 1–8.

    A distribution-valve head addresses ports by integer; a numeric string
    (e.g. a GUI dropdown's label) is accepted and coerced. Anything else
    raises ``ValueError`` before the command reaches the pump.
    """
    if pos in ("in", "out"):
        return pos
    try:
        n = int(pos)
    except (TypeError, ValueError):
        n = None
    if n is not None and 1 <= n <= 8:
        return n
    raise ValueError(
        "pump valve position must be 'in', 'out' or an integer 1–8, "
        "not {!r}".format(pos)
    )


def _load_yaml_or_dict(config):
    """Return ``config`` as a dict: load YAML if a path, else pass through.

    Parameters
    ----------
    config : str or dict
        A path to a YAML config file, or an already-parsed config dict.

    Returns
    -------
    dict
        The configuration dictionary.
    """
    if isinstance(config, str):
        import yaml

        with open(config) as f:
            return yaml.full_load(f)
    return config


class SystemService:
    """Adapter around the three subsystem objects.

    The service does NOT instantiate the underlying systems — pass them in.
    That keeps construction (which needs hardware) separate from this
    adapter, so the GUI can build a SystemService in a unit test by
    handing in mocks.
    """

    def __init__(
        self,
        fluid_system=None,
        imaging_system=None,
        illumination_system=None,
    ):
        self.fluid_system = fluid_system
        self.imaging_system = imaging_system
        self.illumination_system = illumination_system
        self._setup = None
        self._setup_name = None
        self._monet_config = None

    # --- Setup (per-microscope hardware) -------------------------------

    def load_setup(self, name):
        """Load a per-microscope setup (hardware) config by name.

        Parameters
        ----------
        name : str
            Setup name (e.g. ``'Mercury'`` / ``'Emulator'``) or a path.

        Returns
        -------
        dict
            The parsed setup config.
        """
        from PycroFlow.configs import load_setup, monet_config

        self._setup = load_setup(name)
        self._setup_name = self._setup.get("setup", name)
        self._monet_config = monet_config(self._setup)
        if self._setup.get("emulated"):
            # Warm the emulator import on THIS (main) thread. Importing the
            # tests package runs install_hardware_mocks(), whose subprocess
            # imports deadlock if first triggered from a worker thread; doing
            # it here means later background connects find it cached.
            import PycroFlow.tests.emulators  # noqa: F401
        return self._setup

    @property
    def setup(self):
        return self._setup

    def setup_name(self):
        """Return the loaded setup's own name (as in the setup selector)."""
        return self._setup_name

    def get_monet_setup(self):
        """Return the monet ``CONFIGS`` key the loaded setup illuminates with.

        This names the *microscope* whose lasers are driven, which need not be
        the setup's own name (e.g. an ``Ibidi`` fluidics setup running on the
        ``Mercury`` microscope declares ``illumination.config: Mercury``).
        """
        return self._monet_config

    def is_emulated(self) -> bool:
        """Whether the loaded setup runs against emulated hardware."""
        return bool(self._setup and self._setup.get("emulated"))

    def reservoir_ids(self) -> list:
        """Reservoir ids wired in the current setup's manifold (sorted).

        Empty when no setup is loaded. Used by the GUI to restrict the
        experiment design's reservoir-id inputs to the setup's hardware.
        """
        from PycroFlow.configs import setup_reservoirs

        ids = [
            e["id"]
            for e in setup_reservoirs(self._setup)
            if isinstance(e, dict) and "id" in e
        ]
        return sorted(ids)

    def laser_options(self) -> list:
        """Laser lines (wavelengths) defined in the setup's monet config.

        monet configs come in two shapes: a multi-laser one with a ``lasers``
        mapping keyed by wavelength, and a single-laser one that names its
        line in ``index[monet.LASER_TAG]`` only. Both are read here, so the
        GUI's laser dropdown is populated either way.

        Returns
        -------
        list
            Wavelengths (ints where they parse as such), sorted. Empty when
            no setup is loaded, monet/the config is unavailable (not
            installed, or mocked in tests), or the config names no laser —
            the design's ``laser`` field stays typeable in that case.
        """
        name = self.get_monet_setup()
        if not name:
            return []
        try:
            import monet
        except Exception as exc:
            logger.debug(
                "no laser options: monet import failed: {!r}".format(exc)
            )
            return []
        configs = getattr(monet, "CONFIGS", None)
        if not isinstance(configs, dict):
            logger.debug("no laser options: monet.CONFIGS is unavailable")
            return []
        mconfig = configs.get(name)
        if not isinstance(mconfig, dict):
            logger.warning(
                "no laser options: monet config {!r} not found (have: "
                "{})".format(name, sorted(configs))
            )
            return []

        lasers = mconfig.get("lasers")
        if isinstance(lasers, dict) and lasers:
            return sorted(_as_wavelength(k) for k in lasers)
        # Single-laser config: the line lives in the database index instead.
        index = mconfig.get("index")
        tag = getattr(monet, "LASER_TAG", "wavelength [nm]")
        if isinstance(index, dict) and index.get(tag) is not None:
            return [_as_wavelength(index[tag])]
        logger.warning(
            "monet config {!r} declares no lasers (neither a 'lasers' "
            "mapping nor index[{!r}]); the design's laser field stays "
            "free-text".format(name, tag)
        )
        return []

    # --- Connection ----------------------------------------------------

    def connection_states(self) -> dict:
        """Return which subsystems are currently connected.

        Returns
        -------
        dict
            Maps ``'fluid'`` / ``'imaging'`` / ``'illumination'`` to a bool
            (True when that subsystem object has been built/connected).
        """
        return {
            "fluid": self.fluid_system is not None,
            "imaging": self.imaging_system is not None,
            "illumination": self.illumination_system is not None,
        }

    def connect_fluid(self, fluid=None):
        """Build and connect the Hamilton (legacy) fluid system.

        The fluid hardware is fully specified by the loaded setup (the full
        reservoir manifold), so it connects from the setup alone — **no
        experiment design required** (``configs.assemble_hamilton_config``
        wires every manifold position). An experiment design, when given,
        overlays its reservoir labels / ``special_names`` / cleaning; changing
        the design later is applied in place via
        :meth:`sync_fluid_reservoirs` (no serial reconnect). For an emulated
        setup the *real* drivers run over the fake serial wire emulator, so
        fill/clean/manual-pump all work without instruments.

        Parameters
        ----------
        fluid : dict, optional
            An experiment design's ``fluid`` section (``settings`` +
            optional ``parameters``) or a bare settings dict. Omit / ``None``
            to connect the full manifold from the setup alone.

        Returns
        -------
        object
            The constructed fluid system.
        """
        if self._setup is None:
            raise RuntimeError("no setup loaded; call load_setup first")
        from PycroFlow.configs import assemble_hamilton_config
        import PycroFlow.hamilton_architecture as ha

        fluid = fluid or {}
        if "settings" in fluid:
            settings = fluid["settings"]
            parameters = fluid.get("parameters", {})
        else:  # a bare settings dict, or {} -> setup-only (full manifold)
            settings = fluid
            parameters = {}

        hamilton, tubing = assemble_hamilton_config(self._setup, settings)
        if hamilton.get("system_type") != "legacy":
            raise NotImplementedError(
                "system_type {!r} is not implemented".format(
                    hamilton.get("system_type")
                )
            )
        interface = hamilton["interface"]

        if self.is_emulated():
            from PycroFlow.tests.emulators import (
                patch_serial,
                patch_ibidi_serial,
            )

            # patch_ibidi_serial is a no-op unless the setup wires an ibidi
            # multiplexer (whose driver opens its own serial port).
            with patch_serial(), patch_ibidi_serial():
                ha.connect(interface["COM"], interface["baud"])
                self.fluid_system = ha.LegacyArchitecture(hamilton, tubing)
        else:
            ha.connect(interface["COM"], interface["baud"])
            self.fluid_system = ha.LegacyArchitecture(hamilton, tubing)

        # Seed parameters so manual fill/clean/pump work before a Run
        # Sequence is loaded; translate later re-assigns the full protocol.
        self.fluid_system._assign_protocol(
            {"parameters": dict(parameters), "protocol_entries": []}
        )
        # Remember the design's reservoir names so the live schematic can
        # label ports and mark which reservoirs the design actually uses.
        self._store_reservoir_names(settings.get("reservoir_names"))
        return self.fluid_system

    def _store_reservoir_names(self, reservoir_names) -> None:
        """Stash the design's ``{id: name}`` on the fluid system (for labels)."""
        if self.fluid_system is not None:
            self.fluid_system._reservoir_names = dict(reservoir_names or {})

    def connect_imaging(self, imaging_config=None):
        """Build and connect the imaging system.

        For an emulated setup an :class:`EmulatedImagingSystem` is built and
        ``imaging_config`` is ignored. Otherwise a real
        :class:`PycroFlow.imaging.ImagingSystem` is built from
        ``imaging_config`` (assemble it with
        :func:`PycroFlow.configs.assemble_imaging_config`).

        Parameters
        ----------
        imaging_config : str or dict, optional
            Imaging config (path or dict). Required for a real setup.

        Returns
        -------
        object
            The constructed imaging system.
        """
        if self.is_emulated():
            from PycroFlow.tests.emulators import EmulatedImagingSystem

            self.imaging_system = EmulatedImagingSystem()
        else:
            import PycroFlow.imaging as im

            self.imaging_system = im.ImagingSystem(
                _load_yaml_or_dict(imaging_config)
            )
        return self.imaging_system

    # -- imaging focus / stage live readout --------------------------------
    def imaging_live_state(self, allow_hardware=True):
        """Return the imaging system's focus/stage snapshot, or None.

        ``allow_hardware`` reads the MM Core directly (idle polling); pass
        ``False`` while a run owns the Core to return the acquisition's cached
        readings instead (``cached_state``). Never raises — an emulated or
        minimal imaging system that lacks the methods yields ``None``.
        """
        img = self.imaging_system
        if img is None:
            return None
        meth = "live_state" if allow_hardware else "cached_state"
        fn = getattr(img, meth, None)
        if not callable(fn):
            return None
        try:
            return fn()
        except Exception:  # pragma: no cover - defensive
            return None

    def imaging_engage_pfs(self):
        """Engage + settle PFS on the imaging system (idle-only). No-op if N/A."""
        img = self.imaging_system
        fn = getattr(img, "engage_pfs", None)
        if callable(fn):
            return fn()
        return None

    def imaging_set_pfs_offset(self, offset):
        """Set the PFS offset on the imaging system (idle-only)."""
        img = self.imaging_system
        fn = getattr(img, "set_pfs_offset", None)
        if not callable(fn):
            raise RuntimeError("imaging system has no settable PFS offset")
        return fn(offset)

    # -- picasso-workflow analysis export ----------------------------------
    def run_output_dir(self):
        """The imaging system's resolved run output folder, or None.

        After a run, ``prepare_savedir`` stores the resolved run folder on
        ``imaging_system.config['save_dir']``; this returns it so the GUI can
        offer to export an analysis folder for the just-finished run.
        """
        cfg = getattr(self.imaging_system, "config", None)
        if isinstance(cfg, dict):
            return cfg.get("save_dir")
        return None

    def export_analysis_folder(
        self, run_dir=None, aggregate=True, overwrite=False
    ):
        """Write a picasso-workflow ``analysis/`` folder for a run.

        Parameters
        ----------
        run_dir : str, optional
            Run folder to export for; defaults to :meth:`run_output_dir`.
        aggregate : bool, default True
            Emit an aggregation workflow (single-dataset per channel + the
            across-channel aggregation).
        overwrite : bool, default False
            Replace an existing ``start_workflow.py`` (operator edits are kept
            otherwise).

        Returns
        -------
        str or None
            The analysis folder path, or ``None`` when there is no run folder /
            no acquired datasets.
        """
        import os

        from PycroFlow import analysis_export

        if run_dir is None:
            run_dir = self.run_output_dir()
        if not run_dir or not os.path.isdir(run_dir):
            return None
        return analysis_export.export_from_run(
            run_dir, aggregate=aggregate, overwrite=overwrite
        )

    def connect_illumination(self):
        """Build the illumination system.

        For an emulated setup an :class:`EmulatedIlluminationSystem` is built.
        Otherwise the setup's monet config name is validated against
        ``monet.CONFIGS`` and a real
        :class:`PycroFlow.illumination.IlluminationSystem` is built with it.
        The lasers themselves still open lazily on first use, so connecting
        does not claim the laser COM port (the Monet tab stays usable) — but a
        misconfigured setup fails here instead of mid-run.

        Returns
        -------
        object
            The constructed illumination system.

        Raises
        ------
        RuntimeError
            The setup declares no monet config name.
        KeyError
            The monet config name is not among ``monet.CONFIGS``.
        """
        if self.is_emulated():
            from PycroFlow.tests.emulators import EmulatedIlluminationSystem

            self.illumination_system = EmulatedIlluminationSystem()
        else:
            import PycroFlow.illumination as il

            name = self.get_monet_setup()
            self._check_monet_config(name)
            self.illumination_system = il.IlluminationSystem(setup=name)
        return self.illumination_system

    @staticmethod
    def _check_monet_config(name) -> None:
        """Verify ``name`` is a usable monet config key. Raise if it is not.

        When monet is absent or mocked (``CONFIGS`` is not a dict, as in the
        test suite) the check is skipped with a warning rather than failing —
        the same defensiveness as :meth:`laser_options`.
        """
        if not name:
            raise RuntimeError(
                "the loaded setup declares no monet config; set "
                "'illumination: {config: <monet CONFIGS key>}' in its "
                "setup YAML"
            )
        try:
            import monet
        except Exception as exc:
            logger.warning(
                "monet is not importable ({!r}); connecting illumination "
                "without validating config {!r}".format(exc, name)
            )
            return
        configs = getattr(monet, "CONFIGS", None)
        if not isinstance(configs, dict):
            logger.warning(
                "monet.CONFIGS is unavailable; connecting illumination "
                "without validating config {!r}".format(name)
            )
            return
        if name not in configs:
            raise KeyError(
                "monet config {!r} does not exist. The setup's "
                "illumination.config must name the microscope's monet "
                "config; available: {}".format(name, sorted(configs))
            )

    # --- Disconnection -------------------------------------------------

    def disconnect_fluid(self) -> None:
        """Release the fluid (Hamilton serial) connection. No-op if absent."""
        if self.fluid_system is None:
            return
        # Release resources the architecture owns directly (ibidi multiplexer
        # serial port, spill sensor) before tearing down the Hamilton bus and
        # dropping the reference. ``ha.disconnect()`` only closes the Hamilton
        # bus; the ibidi port is a separate serial link and would otherwise be
        # closed only at GC time — which on a PycroFlow restart can leave it
        # held, needing a physical USB/power replug to reconnect.
        close = getattr(self.fluid_system, "close", None)
        if callable(close):
            try:
                close()
            except Exception as exc:
                logger.warning(
                    "fluid architecture close failed: {!r}".format(exc)
                )
        try:
            import PycroFlow.hamilton_architecture as ha

            if self.is_emulated():
                from PycroFlow.tests.emulators import patch_serial

                with patch_serial():
                    ha.disconnect()
            else:
                ha.disconnect()
        except Exception as exc:
            logger.warning("fluid disconnect failed: {!r}".format(exc))
        self.fluid_system = None

    def disconnect_imaging(self) -> None:
        """Release the imaging system (and its MM Core lock)."""
        if self.imaging_system is None:
            return
        try:
            if hasattr(self.imaging_system, "close"):
                self.imaging_system.close()
        except Exception as exc:
            logger.warning("imaging disconnect failed: {!r}".format(exc))
        self.imaging_system = None

    def disconnect_illumination(self) -> None:
        """Release the illumination system (closes monet if it exposes one)."""
        if self.illumination_system is None:
            return
        try:
            for name in ("close", "shutdown", "disconnect"):
                fn = getattr(self.illumination_system, name, None)
                if callable(fn):
                    fn()
                    break
        except Exception as exc:
            logger.warning("illumination disconnect failed: {!r}".format(exc))
        self.illumination_system = None

    def disconnect(self, key: str) -> None:
        """Disconnect one subsystem ('fluid'/'imaging'/'illumination')."""
        {
            "fluid": self.disconnect_fluid,
            "imaging": self.disconnect_imaging,
            "illumination": self.disconnect_illumination,
        }[key]()

    def disconnect_all(self) -> None:
        """Disconnect every connected subsystem."""
        self.disconnect_fluid()
        self.disconnect_imaging()
        self.disconnect_illumination()

    # --- Fluid ---------------------------------------------------------

    def fill_tubings(self, progress=None) -> None:
        self._require("fluid_system")
        kwargs = {}
        if progress is not None:
            kwargs["progress"] = progress
        self.fluid_system.fill_tubings(**kwargs)

    def clean_tubings(
        self,
        *,
        res_to_clean=None,
        cleaning_reservoirs=None,
        pre_empty_volumes=None,
        progress=None,
    ) -> None:
        """Run the tubing-cleaning procedure.

        Called with no arguments (the CLI / a bare GUI confirm) cleans every
        wired reservoir with the design's cleaning defaults. The GUI clean
        dialog instead passes explicit overrides.

        Parameters
        ----------
        res_to_clean : list of int or str, optional
            Subset of reservoirs (ids or special names) whose paths to clean.
            ``None`` cleans every wired reservoir bar the cleaning tanks.
        cleaning_reservoirs : list, optional
            Subset of cleaning-liquid reservoirs (ids or special names) to use,
            in order. ``None`` uses the design's cleaning rounds.
        pre_empty_volumes : dict, optional
            ``{reservoir_id: volume}`` leftover volumes to pump out of each
            reservoir before cleaning. ``None`` uses the design's single
            ``pre_empty_volume`` for every reservoir.
        """
        # confirm=False: no terminal prompt — GUI callers confirm via a
        # dialog before calling, and there is no stdin to block on. Unspecified
        # cleaning parameters default from the design's cleaning section,
        # stored on the architecture as ``cleaning_config``.
        self._require("fluid_system")
        kwargs = {"confirm": False}
        if res_to_clean is not None:
            kwargs["res_to_clean"] = res_to_clean
        if cleaning_reservoirs is not None:
            kwargs["cleaning_reservoirs"] = cleaning_reservoirs
        if pre_empty_volumes is not None:
            kwargs["max_reservoir_vol"] = pre_empty_volumes
        if progress is not None:
            kwargs["progress"] = progress
        self.fluid_system.clean_tubings(**kwargs)

    def cleaning_plan(self):
        """Per-reservoir data for the GUI clean dialog, or ``None``.

        Describes what the clean procedure would operate on so the dialog can
        offer per-reservoir choices: which reservoirs to clean (each with the
        planned inject volume from the protocol and the tubing dead-volume to
        its inlet), which cleaning liquids are available, and the design
        defaults. Reads cached attributes only (no serial I/O). ``None`` when
        no fluid system is connected.

        Returns
        -------
        dict or None
            ``{'reservoirs': [{'id', 'name', 'used', 'injected', 'dead_vol'}],
            'cleaning_rounds': [{'entry', 'id', 'name'}],
            'default_pre_empty': float | None,
            'default_load': float | None}``.
        """
        fs = self.fluid_system
        if fs is None:
            return None
        cfg = getattr(fs, "cleaning_config", {}) or {}
        rounds = cfg.get("cleaning_rounds") or getattr(
            fs, "cleaning_reservoirs", []
        )
        # ``cleaning_reservoirs`` is a list in the assembled config, but a raw
        # legacy config may carry it as a {pos: entry} dict (clean_tubings
        # handles that too); take its values so both shapes yield tank entries.
        if isinstance(rounds, dict):
            rounds = list(rounds.values())
        else:
            rounds = list(rounds or [])
        clean_ids = set(fs._resolve_cleaning_reservoir_ids(rounds))
        names = getattr(fs, "_reservoir_names", {}) or {}
        # Reverse special_names ({name: id}) so a reservoir wired only under a
        # role name (e.g. a flush buffer) still shows a label.
        rev_special = {
            rid: name
            for name, rid in (getattr(fs, "special_names", {}) or {}).items()
        }

        def _name(rid):
            return (
                names.get(rid) or names.get(str(rid)) or rev_special.get(rid)
            )

        totals = getattr(fs, "reservoir_totals", {}) or {}
        calc = getattr(fs, "_calc_vol_to_inlet", None)
        reservoirs = []
        for rid in getattr(fs, "reservoir_a", {}).keys():
            if rid in clean_ids:
                continue
            try:
                dead = float(calc(rid)) if callable(calc) else None
            except Exception:  # pragma: no cover - tubing model incomplete
                dead = None
            reservoirs.append(
                {
                    "id": rid,
                    "name": _name(rid),
                    "used": rid in totals,
                    "injected": float(totals.get(rid, 0) or 0),
                    "dead_vol": dead,
                }
            )
        cleaning_rounds = []
        for entry in rounds:
            rid = (
                entry
                if isinstance(entry, int)
                else fs.special_names.get(entry)
            )
            cleaning_rounds.append(
                {
                    "entry": entry,
                    "id": rid,
                    "name": entry if isinstance(entry, str) else _name(rid),
                }
            )
        # The setup's flush/wash buffer, offered as an always-available rinse
        # liquid in the clean dialog (so a plain tubing rinse is possible with
        # no dedicated cleaning rounds configured).
        wash_id = (getattr(fs, "special_names", {}) or {}).get("flushbuffer_a")
        # reservoir_a is a ReservoirDict (no __contains__); test against keys().
        wired = set((getattr(fs, "reservoir_a", {}) or {}).keys())
        wash_buffer = None
        if (
            wash_id is not None
            and wash_id in wired
            and wash_id not in clean_ids
        ):
            wash_buffer = {
                "entry": wash_id,
                "id": wash_id,
                "name": _name(wash_id) or "flush buffer",
            }
        return {
            "reservoirs": reservoirs,
            "cleaning_rounds": cleaning_rounds,
            "wash_buffer": wash_buffer,
            "default_pre_empty": cfg.get("pre_empty_volume"),
            "default_load": cfg.get("default_reservoir_load"),
        }

    def cleaning_requires_confirmation(self) -> bool:
        """Whether the design's cleaning section asks for a needles-connected
        confirmation before cleaning (default True; True when disconnected)."""
        cfg = getattr(self.fluid_system, "cleaning_config", None) or {}
        return bool(cfg.get("require_needles_confirmation", True))

    def estimate_cleaning_volume(self):
        """Estimate the cleaning liquid required (µl), or ``None``.

        Advisory, like the other per-liquid volume estimates: reuses the
        architecture's tubing model (``_calc_vol_to_inlet``) to sum the fill
        volumes the clean procedure would pump, so the GUI can warn when a
        cleaning tank is too small. ``None`` when no fluid system is connected
        or the tubing model is unavailable.

        Reuse mode (``chain``) shuttles one fill volume through every reservoir
        per round; discard mode (``individual``) draws a fresh fill per
        reservoir. A pre-empty step adds its volume per reservoir.

        Returns
        -------
        float or None
            Estimated total cleaning-liquid volume in µl.
        """
        fs = self.fluid_system
        if fs is None:
            return None
        calc = getattr(fs, "_calc_vol_to_inlet", None)
        if not callable(calc):
            return None
        cfg = getattr(fs, "cleaning_config", {}) or {}
        rounds = cfg.get("cleaning_rounds") or getattr(
            fs, "cleaning_reservoirs", []
        )
        n_rounds = len(rounds) if rounds else 0
        if not n_rounds:
            return None
        # Reservoirs actually cleaned = all wired reservoirs minus the cleaning
        # tanks themselves. Reuse the architecture's own resolution so the
        # estimate can't drift from what clean_tubings actually does.
        clean_ids = fs._resolve_cleaning_reservoir_ids(rounds)
        res_to_clean = fs._reservoirs_to_clean(clean_ids)
        if not res_to_clean:
            return None
        try:
            inlets = [float(calc(rid)) for rid in res_to_clean]
        except Exception:  # pragma: no cover - tubing model incomplete
            return None
        extra = float(cfg.get("extra_volume", 100) or 0)
        reuse = cfg.get("reuse_cleaning_liquid", True)
        if reuse:
            # One fill shuttled through every reservoir: the largest path sets
            # the fill volume for the round.
            per_round = max(inlets) + extra
        else:
            per_round = sum(v + extra for v in inlets)
        total = n_rounds * per_round
        pre_empty = cfg.get("pre_empty_volume")
        if pre_empty:
            total += sum(inlets) + float(pre_empty) * len(res_to_clean)
        return total

    def deliver_fluid(self, reservoir_id: int, volume: float) -> None:
        self._require("fluid_system")
        self.fluid_system.deliver_fluid(reservoir_id, volume)

    def sync_fluid_reservoirs(self, fluid) -> bool:
        """Re-apply an experiment design's reservoirs to the live system.

        The fluid system is built from the design at connect time, but the
        design keeps being edited afterwards. Adding a reservoir and
        re-translating would otherwise leave the connected system routing by
        the old list, and the run would die on the first step touching the
        new one. Call this whenever the design may have changed (the GUI does
        it on translate); it rebuilds the reservoir bookkeeping only, with no
        serial reconnect.

        Parameters
        ----------
        fluid : dict
            The design's ``fluid`` section (or a bare settings dict).

        Returns
        -------
        bool
            True if the live system was updated, False if there was nothing
            to update (not connected, no setup, or an emulated/simple system
            that does not take a reservoir config).
        """
        if self.fluid_system is None or self._setup is None:
            return False
        update = getattr(self.fluid_system, "update_reservoirs", None)
        if not callable(update):
            return False
        settings = fluid.get("settings", fluid) if fluid else {}
        if not settings:
            return False
        from PycroFlow.configs import assemble_hamilton_config

        hamilton, _ = assemble_hamilton_config(self._setup, settings)
        update(hamilton)
        # Keep the schematic's port names/usage in step with the new design.
        self._store_reservoir_names(settings.get("reservoir_names"))
        logger.debug(
            "fluid reservoirs re-synced from the design: {}".format(
                sorted(getattr(self.fluid_system, "reservoir_paths", {}))
            )
        )
        return True

    def apply_fluid_design(self, fluid) -> bool:
        """Overlay an experiment design onto the live fluid system in place.

        The fluid hardware is already connected (to the setup's full
        manifold), so loading or changing a design does **not** reconnect: it
        re-applies the design's reservoir labels / ``special_names`` / cleaning
        (:meth:`sync_fluid_reservoirs`) and, when the design carries fluid
        ``parameters``, re-seeds them (so manual fill/clean/pump reflect the
        design before a Run Sequence is translated), all without a serial
        reconnect.

        Parameters
        ----------
        fluid : dict
            The design's ``fluid`` section (``settings`` + optional
            ``parameters``) or a bare settings dict.

        Returns
        -------
        bool
            True if a live fluid system was updated, else False.
        """
        if self.fluid_system is None:
            return False
        fluid = fluid or {}
        parameters = fluid.get("parameters") if "settings" in fluid else None
        changed = self.sync_fluid_reservoirs(fluid)
        # Only re-seed when the design actually brings parameters: a bare
        # _assign_protocol with an empty plan would reset the system's
        # parameters AND its live volume counters, wiping them when the design
        # has no fluid parameters (or none at all).
        if parameters:
            self.fluid_system._assign_protocol(
                {"parameters": dict(parameters), "protocol_entries": []}
            )
        return changed or bool(parameters)

    def routable_reservoirs(self) -> list:
        """Reservoir ids the connected fluid system can currently route to."""
        if self.fluid_system is None:
            return []
        return sorted(getattr(self.fluid_system, "reservoir_paths", {}) or {})

    def fluid_reservoir_labels(self) -> dict:
        """Per-reservoir ``{name, used, used_vol, total_vol}`` for the schematic.

        Combines the setup's wired reservoir ids with the connected design's
        ``reservoir_names`` (labels), ``reservoir_paths`` (which ids the design
        routes to), and the live volume counters the fluid handler keeps
        (``reservoir_totals`` = planned inject volume, ``reservoir_used`` =
        pumped so far). Empty when no fluid system is connected — the schematic
        then leaves every port neutral. Reads cached attributes only (no serial
        I/O), so it is safe to poll continuously during a run.

        Returns
        -------
        dict
            ``{reservoir_id: {'name': str | None, 'used': bool,
            'used_vol': float µl, 'total_vol': float µl}}`` over every
            reservoir wired in the setup manifold.
        """
        fs = self.fluid_system
        if fs is None:
            return {}
        names = getattr(fs, "_reservoir_names", {}) or {}
        # "used" = the reservoirs the loaded design actually names, NOT every
        # wired position: the system always wires the full manifold (all ids
        # are routable), so reservoir_paths can't distinguish the design's
        # subset. With no design loaded, nothing is marked used.
        used = {int(rid) for rid in names}
        totals = getattr(fs, "reservoir_totals", {}) or {}
        pumped = getattr(fs, "reservoir_used", {}) or {}
        labels = {}
        for rid in self.reservoir_ids():
            labels[rid] = {
                "name": names.get(rid) or names.get(str(rid)),
                "used": rid in used,
                "used_vol": float(pumped.get(rid, 0) or 0),
                "total_vol": float(totals.get(rid, 0) or 0),
            }
        return labels

    def fluid_waste_labels(self) -> dict:
        """Per-waste-sink ``{used_vol, total_vol}`` for the schematic gauges.

        Mirrors :meth:`fluid_reservoir_labels` for the waste sinks the fluid
        handler tracks: ``waste`` (the extraction pump's sink — fills live as
        injects/pump-outs run, planned total from the protocol) and, when the
        setup wires it, ``flush_waste`` (fed only by the prep flush/fill
        routines, so it stays empty during a run). Reads cached attributes
        only (no serial I/O). Empty when no fluid system is connected.

        Returns
        -------
        dict
            ``{sink: {'used_vol': float µl, 'total_vol': float µl}}`` for each
            waste sink present (``'waste'`` always; ``'flush_waste'`` only when
            wired in the setup).
        """
        fs = self.fluid_system
        if fs is None:
            return {}
        totals = getattr(fs, "waste_totals", {}) or {}
        used = getattr(fs, "waste_used", {}) or {}
        sinks = ["waste"]
        if self._tubing_wires_flush_waste((self._setup or {}).get("fluid")):
            sinks.append("flush_waste")
        labels = {}
        for sink in sinks:
            u = float(used.get(sink, 0) or 0)
            t = float(totals.get(sink, 0) or 0)
            # flush_waste has no protocol-planned total; once it has received
            # any volume, treat that as its expected fill so the gauge reads
            # against a total rather than staying blank.
            if t <= 0 and u > 0:
                t = u
            labels[sink] = {"used_vol": u, "total_vol": t}
        return labels

    def reservoir_route(self, reservoir_id) -> dict:
        """Return the ``{valve address: position}`` map for a reservoir.

        Read from the setup's manifold, so it answers "what would setting
        the valves to this reservoir actually do?" whether or not the loaded
        design uses it. Empty dict if the id is not wired.
        """
        from PycroFlow.configs import setup_reservoirs

        for entry in setup_reservoirs(self._setup):
            if entry.get("id") == reservoir_id:
                return dict(entry.get("valve_pos") or {})
        return {}

    def _valve_labels(self) -> dict:
        """Map each valve address in the setup to a human-readable name."""
        fluid = (self._setup or {}).get("fluid") or {}
        labels = {}
        pumps = fluid.get("pumps") or {}
        for name in ("pump_a", "pump_out"):
            address = (pumps.get(name) or {}).get("address")
            if address is not None:
                labels[address] = name
        mux = fluid.get("multiplexer") or {}
        if mux.get("driver") == IBIDI_MULTIFLOW:
            labels[mux.get("address", "ibidi")] = "ibidi multiplexer"
        for valve in mux.get("valves") or []:
            address = valve.get("address")
            if address is not None:
                labels[address] = "MVP valve {}".format(address)
        return labels

    def describe_reservoir_route(self, reservoir_id) -> str:
        """Describe, in words, how a reservoir is reached.

        Spells out which valve goes where — including that the ibidi
        multiplexer opens several channels at once and closes the rest — so
        the manual controls say what they are about to do to the hardware.

        Returns
        -------
        str
            A one-line description, or an explanatory line when the
            reservoir is not wired / no setup is loaded.
        """
        if self._setup is None:
            return "No setup loaded."
        route = self.reservoir_route(reservoir_id)
        if not route:
            return "Reservoir {} is not wired in setup {!r}.".format(
                reservoir_id, self._setup_name
            )
        labels = self._valve_labels()
        parts = []
        for address, position in route.items():
            name = labels.get(address, "valve {}".format(address))
            if isinstance(position, (list, tuple, set)):
                channels = ", ".join(str(c) for c in position)
                parts.append(
                    "{} opens channels {} (all others closed)".format(
                        name, channels
                    )
                )
            else:
                parts.append("{} → {}".format(name, position))
        in_design = False
        if self.fluid_system is not None:
            in_design = reservoir_id in getattr(
                self.fluid_system, "reservoir_paths", {}
            )
        return "Reservoir {}: {}. {}".format(
            reservoir_id,
            "; ".join(parts),
            (
                "Used by the loaded experiment design."
                if in_design
                else "Wired in the setup, not used by the design."
            ),
        )

    def set_valves(self, reservoir_id: int) -> None:
        """Route the manifold valves to access ``reservoir_id`` (manual).

        Manual control is not limited to the reservoirs the loaded experiment
        design names: any reservoir wired in the *setup's* manifold can be
        reached, which is what testing the plumbing needs. Design-selected
        reservoirs still go through the fluid system's own routing.

        Raises
        ------
        KeyError
            ``reservoir_id`` is not wired in the setup's manifold.
        """
        self._require("fluid_system")
        try:
            self.fluid_system._set_valves(reservoir_id)
            return
        except KeyError:
            pass  # not part of the design; fall back to the setup manifold
        from PycroFlow.configs import setup_reservoirs

        for entry in setup_reservoirs(self._setup):
            if entry.get("id") == reservoir_id:
                self.fluid_system.set_valve_positions(entry["valve_pos"])
                return
        raise KeyError(
            "reservoir {!r} is not wired in setup {!r}'s fluid.reservoirs "
            "(which wires {})".format(
                reservoir_id, self._setup_name, self.reservoir_ids()
            )
        )

    def has_multiplexer(self) -> bool:
        """True when the loaded setup multiplexes reservoirs with an ibidi unit.

        Determined from the setup config, so it is answerable before the
        fluid system is connected (the GUI uses it to show the ibidi-only
        "close all valves" control).
        """
        fluid = (self._setup or {}).get("fluid") or {}
        mux = fluid.get("multiplexer") or {}
        return mux.get("driver") == IBIDI_MULTIFLOW

    def close_all_valves(self) -> None:
        """Close every ibidi multiplexer channel — route to nothing (manual).

        Leaves all channels closed so no reservoir feeds the pump. Only
        meaningful for setups using the ibidi multiplexer; the Hamilton MVP
        rotary valves are always at exactly one position and have nothing to
        close.

        Raises
        ------
        RuntimeError
            The connected fluid system has no ibidi multiplexer.
        """
        self._require("fluid_system")
        mux = getattr(self.fluid_system, "multiplexer", None)
        if mux is None:
            raise RuntimeError(
                "the connected fluid system has no ibidi multiplexer to "
                "close"
            )
        mux.close_all()

    def open_all_valves(self) -> None:
        """Open every ibidi multiplexer channel at once (manual).

        The counterpart to :meth:`close_all_valves`: the multiplexer's
        channels are independent bi-stable valves, so unlike a Hamilton MVP
        rotary valve (always at exactly one port) they can all be opened
        together. Only meaningful for setups using the ibidi multiplexer.

        Raises
        ------
        RuntimeError
            The connected fluid system has no ibidi multiplexer.
        """
        self._require("fluid_system")
        mux = getattr(self.fluid_system, "multiplexer", None)
        if mux is None:
            raise RuntimeError(
                "the connected fluid system has no ibidi multiplexer to "
                "open"
            )
        mux.open_all()

    def toggle_multiplexer_channel(self, channel):
        """Flip one ibidi channel open<->closed, ignoring reservoir routing.

        A raw manual override for probing the plumbing: opens the channel if
        it is closed (or its state is unknown) and closes it if open, leaving
        every other channel untouched — unlike :meth:`set_valves`, which opens
        a reservoir's whole route exclusively.

        Parameters
        ----------
        channel : int
            Channel to toggle (1..channels).

        Returns
        -------
        bool
            The channel's new open state (True = open/flowing).

        Raises
        ------
        RuntimeError
            The connected fluid system has no ibidi multiplexer.
        """
        self._require("fluid_system")
        mux = getattr(self.fluid_system, "multiplexer", None)
        if mux is None:
            raise RuntimeError(
                "the connected fluid system has no ibidi multiplexer"
            )
        states = getattr(mux, "channel_states", []) or []
        idx = channel - 1
        current = states[idx] if 0 <= idx < len(states) else None
        new_open = not bool(current)
        mux.set_channel(channel, new_open)
        return new_open

    def toggle_pump_valve(self, pump_name):
        """Flip a pump's syringe valve between its 'in' and 'out' ports.

        A raw manual override of the syringe routing: ``'in'`` connects the
        syringe to the multiplexer (reservoir) side, ``'out'`` to the sample
        side. An unknown current position resolves to ``'in'``.

        Parameters
        ----------
        pump_name : str
            ``'pump_a'`` or ``'pump_out'``.

        Returns
        -------
        str
            The new valve position (``'in'`` or ``'out'``).

        Raises
        ------
        KeyError
            No pump of that name exists on the fluid system.
        """
        self._require("fluid_system")
        pump = getattr(self.fluid_system, pump_name, None)
        if pump is None:
            raise KeyError(
                "no such pump on fluid_system: {!r}".format(pump_name)
            )
        new_pos = "out" if getattr(pump, "valve_pos", None) == "in" else "in"
        pump.set_valve(new_pos)
        return new_pos

    # --- Live fluid schematic (topology + valve/syringe state) ----------

    def fluid_topology(self):
        """Describe the fluid wiring for the live schematic, from the setup.

        Read purely from the loaded setup config (not the connected
        hardware), so the schematic can be drawn before anything is
        connected and reflects exactly what the YAML wires. Only the ibidi
        multiplexer layout is described here — the pump/sample/waste macro
        topology is fixed for the legacy architecture.

        The ibidi ports are numbered left-to-right, bottom-to-top on their
        physical grid (``grid_cols`` wide, default 6): port 1 lower left, port
        6 lower right, port 7 directly above port 1. The *tubing* between ports
        meanders — that shape is captured by ``edges`` (traced from each
        reservoir's route), not by the port numbering. The grid geometry is
        returned so the widget can place each port without re-deriving it.

        Returns
        -------
        dict or None
            ``None`` when no setup is loaded. Otherwise a dict with
            ``'pumps'`` (which of pump_a / pump_out exist) and
            ``'multiplexer'`` — ``None`` when the setup has no ibidi unit,
            else ``{channels, cols, rows, pump_channel, ports, edges}``.
            ``ports[ch]['reservoir']`` is the reservoir *tapped* at that
            channel (the last channel in its ``valve_pos`` route — the leaf);
            ``ports[ch]['used_by']`` lists every reservoir whose route opens
            the channel (so shared bridge channels are visible); ``edges``
            are the ``(from, to)`` manifold links traced by consecutive
            channels in each route; ``routes`` maps each reservoir id to its
            ordered channel list (for highlighting one reservoir's path).
        """
        if self._setup is None:
            return None
        fluid = self._setup.get("fluid") or {}
        pumps = fluid.get("pumps") or {}
        topo = {
            "pumps": {
                "pump_a": "pump_a" in pumps,
                "pump_out": "pump_out" in pumps,
            },
            "multiplexer": None,
            "valves": None,
            # flush_waste is a distinct waste sink only when the setup's
            # tubing actually wires it (``pump_a -> flush_waste``).
            "flush_waste": self._tubing_wires_flush_waste(fluid),
            # Reservoirs wired straight onto pump_a's own distribution valve
            # (not through a multiplexer), plus that valve's sample/waste/mux
            # ports. ``None`` for a plain Y-valve pump. Present on every return
            # path, so the schematic can draw it whatever the multiplexer is.
            "pump_a_direct": self._pump_a_direct_topology(fluid),
        }
        mux = fluid.get("multiplexer") or {}
        driver = mux.get("driver")
        if driver == HAMILTON_MVP:
            topo["valves"] = self._mvp_valves_topology(mux)
            self._gate_valve_routes_through_pump_a(topo)
            return topo
        if driver != IBIDI_MULTIFLOW:
            return topo

        address = mux.get("address", "ibidi")
        channels = int(mux.get("channels", 24))
        cols = int(mux.get("grid_cols", 6)) or 6
        rows = (channels + cols - 1) // cols
        pump_channel = int(mux.get("pump_channel", 1))

        ports = {
            ch: {"reservoir": None, "used_by": []}
            for ch in range(1, channels + 1)
        }
        edges = set()
        routes = {}
        from PycroFlow.configs import setup_reservoirs

        for entry in setup_reservoirs(self._setup):
            if not isinstance(entry, dict):
                continue
            rid = entry.get("id")
            chans = self._ibidi_channels(entry.get("valve_pos"), address)
            if rid is not None:
                routes[rid] = chans
            for ch in chans:
                if ch in ports:
                    ports[ch]["used_by"].append(rid)
            # Consecutive channels in a route trace the manifold path from
            # the pump to the reservoir; their union is the wiring tree.
            for a, b in zip(chans, chans[1:]):
                if a in ports and b in ports:
                    edges.add((a, b))
            if chans:
                tap = chans[-1]  # the leaf: last channel in the route
                if tap in ports:
                    ports[tap]["reservoir"] = rid
        topo["multiplexer"] = {
            "channels": channels,
            "cols": cols,
            "rows": rows,
            "pump_channel": pump_channel,
            "ports": ports,
            "edges": sorted(edges),
            "routes": routes,
        }
        return topo

    @staticmethod
    def _ibidi_channels(valve_pos, address):
        """Extract a reservoir's ibidi channel list from its ``valve_pos``.

        Accepts a single channel (``{ibidi: 3}``) or a list
        (``{ibidi: [1, 3]}``); returns ``[]`` when the mapping names no ibidi
        channel.
        """
        if not isinstance(valve_pos, dict):
            return []
        pos = valve_pos.get(address)
        if pos is None:
            return []
        if isinstance(pos, (list, tuple)):
            return [int(c) for c in pos]
        return [int(pos)]

    def _mvp_valves_topology(self, mux):
        """Describe chained Hamilton MVP rotary valves for the schematic.

        The setup lists the valves in chain order (root first — the one wired
        to the pump); each reservoir's ``valve_pos`` names the port to select
        on every valve on its path. A rotary valve selects exactly one port at
        a time, so each port either **taps** a reservoir (the leaf valve of its
        route) or **bridges** to the next valve downstream.

        Returns
        -------
        dict
            ``{'valves': [ {address, index, ports, taps, bridges}, ...],
            'routes': {reservoir_id: [(valve_address, port), ...]}}`` — ``taps``
            maps a port to the reservoir tapped there, ``bridges`` maps a port
            to the downstream valve address it chains to, and each route lists
            ``(valve, port)`` from the root valve to the reservoir's leaf.
        """
        from PycroFlow.configs import setup_reservoirs

        valves_cfg = mux.get("valves") or []
        addrs = [v.get("address") for v in valves_cfg]
        addr_index = {a: i for i, a in enumerate(addrs)}
        valves = [
            {
                "address": v.get("address"),
                "index": i,
                "ports": self._valve_port_count(v.get("valve_type")),
                "taps": {},
                "bridges": {},
            }
            for i, v in enumerate(valves_cfg)
        ]
        routes = {}
        for entry in setup_reservoirs(self._setup):
            if not isinstance(entry, dict):
                continue
            rid = entry.get("id")
            vp = entry.get("valve_pos")
            if not isinstance(vp, dict):
                continue
            # (chain index, valve address, port) for the MVP valves this
            # reservoir routes through, ordered root -> leaf.
            chain = sorted(
                (
                    (addr_index[a], a, p)
                    for a, p in vp.items()
                    if a in addr_index
                ),
                key=lambda t: t[0],
            )
            if not chain:
                continue
            routes[rid] = [(a, p) for _i, a, p in chain]
            for k in range(len(chain) - 1):
                i, _a, p = chain[k]
                valves[i]["bridges"][p] = chain[k + 1][1]  # downstream address
            i, _a, p = chain[-1]
            valves[i]["taps"][p] = rid  # leaf: this port taps the reservoir
        return {"valves": valves, "routes": routes}

    def _pump_a_direct_topology(self, fluid):
        """Reservoirs wired straight onto pump_a's own distribution valve.

        When pump_a carries an N-port distribution valve (not a simple Y
        valve), reservoirs can be plumbed onto its ports directly — no
        multiplexer in between — and the same valve also selects the sample
        and waste (flush) ports. Those reservoirs reference only pump_a's valve
        address in their ``valve_pos`` (e.g. ``{1: 6}``); reservoirs that reach
        the pump *through* a multiplexer also name a multiplexer address
        (``{2: 1, 1: 5}``) and belong to that multiplexer, not here.

        Returns
        -------
        dict or None
            ``None`` when pump_a has a Y / single valve, or no reservoir taps
            it directly and it has no flush/sample ports. Otherwise
            ``{address, taps, routes, sample_port, waste_port, mux_port}``:
            ``taps`` maps a pump_a valve port to the reservoir on it; ``routes``
            maps each such reservoir to ``[(pump_a_address, port)]`` (so the
            schematic can highlight/light its path like a valve route);
            ``sample_port`` / ``waste_port`` are pump_a's inject / flush valve
            positions; ``mux_port`` is the pump_a port the multiplexer feeds
            into (``None`` when not discernible).
        """
        pumps = fluid.get("pumps") or {}
        pump_a = pumps.get("pump_a") or {}
        address = pump_a.get("address")
        if address is None or not self._is_distribution_valve(
            pump_a.get("valve_type")
        ):
            return None
        mux_addrs = self._multiplexer_addresses(fluid)

        from PycroFlow.configs import setup_reservoirs

        taps = {}
        routes = {}
        mux_ports = set()
        for entry in setup_reservoirs(self._setup):
            if not isinstance(entry, dict):
                continue
            vp = entry.get("valve_pos")
            if not isinstance(vp, dict):
                continue
            port = vp.get(address)
            # pump_a's valve ports are numbered; 'in'/'out'/None mean a Y-style
            # pump leg, not a reservoir tap.
            if not isinstance(port, int) or isinstance(port, bool):
                continue
            if any(a in mux_addrs for a in vp):
                # Routed through a multiplexer: it taps the mux, and uses this
                # pump_a port only as the bridge the mux feeds into.
                mux_ports.add(port)
                continue
            rid = entry.get("id")
            taps[port] = rid
            routes[rid] = [(address, port)]

        flush_pos = fluid.get("flush_pos") or {}
        sample_port = flush_pos.get("inject")
        waste_port = flush_pos.get("flush")
        if not taps and sample_port is None and waste_port is None:
            return None
        return {
            "address": address,
            "taps": taps,
            "routes": routes,
            "sample_port": sample_port,
            "waste_port": waste_port,
            # A single shared bridge port is meaningful; ambiguity -> None.
            "mux_port": next(iter(mux_ports)) if len(mux_ports) == 1 else None,
        }

    @staticmethod
    def _gate_valve_routes_through_pump_a(topo):
        """Append pump_a's mux-bridge port to each multiplexer-valve route.

        When pump_a carries a distribution valve, every multiplexer-routed
        reservoir reaches the pump through one fixed pump_a port (the mux
        bridge). The MVP routes are built from the rotary valves alone and omit
        it, so a reservoir would read as live whenever its own rotary valve is
        parked at its port — even while pump_a's valve has actually selected a
        *different* leg (a direct tap, sample or waste), lighting two reservoir
        paths at once. Appending ``(pump_a_address, mux_port)`` makes the route
        (and thus the live/active test) also require pump_a to be at the
        mux-feed port. No-op when pump_a is a plain Y valve or the bridge port
        is not discernible.
        """
        direct = topo.get("pump_a_direct") or {}
        mux_port = direct.get("mux_port")
        if mux_port is None:
            return
        bridge = (direct["address"], mux_port)
        routes = (topo.get("valves") or {}).get("routes") or {}
        for route in routes.values():
            if bridge not in route:
                route.append(bridge)

    @staticmethod
    def _is_distribution_valve(valve_type):
        """True when ``valve_type`` is a numbered-port distribution valve.

        A Y valve (``'Y'``) or single valve (``'1'``) has no reservoir ports;
        anything else (e.g. ``'8-5'``) is a distribution valve whose ports can
        take reservoirs directly. A missing valve type is treated as Y-style
        (not a distribution valve).
        """
        if valve_type is None:
            return False
        return str(valve_type) not in ("Y", "1")

    def _multiplexer_addresses(self, fluid):
        """Serial addresses owned by the reservoir multiplexer (MVP/ibidi)."""
        mux = fluid.get("multiplexer") or {}
        driver = mux.get("driver")
        if driver == HAMILTON_MVP:
            return {
                v.get("address")
                for v in (mux.get("valves") or [])
                if isinstance(v, dict)
            }
        if driver == IBIDI_MULTIFLOW:
            return {mux.get("address", "ibidi")}
        return set()

    @staticmethod
    def _tubing_wires_flush_waste(fluid):
        """True when the setup's tubing wires a ``flush_waste`` sink.

        Handles both the assembled tuple-keyed form (``{(from, to): vol}``)
        and the raw list-of-segments form (``[{from, to, volume}, ...]``).
        """
        tubing = (fluid or {}).get("tubing") or {}
        if isinstance(tubing, dict):
            return any(
                isinstance(k, (tuple, list)) and "flush_waste" in k
                for k in tubing
            )
        if isinstance(tubing, list):
            return any(
                isinstance(s, dict)
                and "flush_waste" in (s.get("from"), s.get("to"))
                for s in tubing
            )
        return False

    @staticmethod
    def _valve_port_count(valve_type):
        """Number of selectable ports from a valve type like ``'8-5'``."""
        try:
            return int(str(valve_type).split("-")[0])
        except (TypeError, ValueError):
            return 8

    def fluid_state(self):
        """Snapshot the live valve and syringe state for the schematic.

        Reads only cached driver attributes — ``multiplexer.channel_states``
        and each pump's ``valve_pos`` / ``target_volume`` — so it issues
        **no** serial traffic and is safe to poll continuously, including
        while the orchestrator owns the bus during a run.

        Returns
        -------
        dict or None
            ``None`` when no fluid system is connected. Otherwise
            ``{'multiplexer', 'pump_a', 'pump_out'}``. ``multiplexer`` is
            ``{'channels', 'open'}`` (or ``None``) where ``open[i]`` is the
            last-commanded state of channel ``i+1`` (True = open/flowing) or
            ``None`` when unknown (e.g. after a raw ``SETALL``). ``valves`` is
            ``{valve_address: last-selected position}`` for chained MVP rotary
            valves (empty for an ibidi setup). Each pump is
            ``{'valve', 'volume', 'capacity'}``; ``valve`` is the syringe
            port — ``'in'`` (the multiplexer side) or ``'out'`` (the sample
            side).
        """
        fs = self.fluid_system
        if fs is None:
            return None
        state = {
            "multiplexer": None,
            "valves": {},
            "pump_a": None,
            "pump_out": None,
        }
        mux = getattr(fs, "multiplexer", None)
        if mux is not None:
            states = list(getattr(mux, "channel_states", []) or [])
            state["multiplexer"] = {
                "channels": int(getattr(mux, "channels", len(states))),
                "open": states,
            }
        # Rotary MVP valve positions (last commanded, cached in-process). The
        # pump's own Y-valve is in ``valve_a`` too; harmless, the schematic
        # only reads the reservoir-multiplexer addresses from the topology.
        for addr, valve in (getattr(fs, "valve_a", {}) or {}).items():
            state["valves"][addr] = getattr(valve, "valve_pos", None)
        for name in ("pump_a", "pump_out"):
            state[name] = self._pump_snapshot(getattr(fs, name, None))
        return state

    @staticmethod
    def _pump_snapshot(pump):
        """Cached ``{valve, volume, capacity}`` for a pump (no serial poll)."""
        if pump is None:
            return None
        capacity = float(getattr(pump, "syringe_volume", 0) or 0)
        # target_volume is the commanded syringe fill, updated in-process on
        # every pickup/dispense; get_current_volume() would poll the bus.
        volume = float(getattr(pump, "target_volume", 0) or 0)
        if capacity > 0:
            volume = max(0.0, min(volume, capacity))
        return {
            "valve": getattr(pump, "valve_pos", None),
            # The pump's configured 'in'/'out' sides. set_valve('in'/'out')
            # stores the *resolved* input_pos/output_pos as valve_pos, so the
            # schematic lights a leg by matching the reported position against
            # these — which reflects a swapped input_pos/output_pos.
            "input_pos": getattr(pump, "input_pos", None),
            "output_pos": getattr(pump, "output_pos", None),
            "volume": volume,
            "capacity": capacity,
        }

    def stop_all_moves(self) -> None:
        """Emergency stop on the fluid system. Safe to call from anywhere."""
        if self.fluid_system is None:
            return
        try:
            self.fluid_system.stop_all_moves()
        except Exception as exc:
            logger.warning("stop_all_moves failed: {!r}".format(exc))

    def manual_pump(self, pump_name: str, *args, **kwargs):
        """Drive a named pump manually. Replaces the previous
        ``self.fluid_system._pump`` reach-through in the CLI.

        ``pump_name`` is one of the keys exposed by the fluid system
        (e.g. ``'pump_a'``, ``'pump_out'``). Extra args are forwarded.
        """
        self._require("fluid_system")
        pump_method = getattr(self.fluid_system, "_pump", None)
        if pump_method is None:
            raise RuntimeError("fluid_system has no _pump method")
        pump_obj = getattr(self.fluid_system, pump_name, None)
        if pump_obj is None:
            raise KeyError(
                "no such pump on fluid_system: {!r}".format(pump_name)
            )
        return pump_method(pump_obj, *args, **kwargs)

    def single_stroke(
        self,
        pump_name: str,
        vol: float,
        action: str = "pickup",
        port: str | int = "in",
        velocity=None,
    ) -> None:
        """Run one syringe movement on a named pump — draw OR expel.

        Unlike :meth:`manual_pump` (which does a full pickup-then-dispense
        cycle via the architecture's ``_pump``), this is a single syringe
        stroke: it sets the pump's integrated valve to ``port`` and then issues
        exactly one ``pickup`` or ``dispense``. Reservoir routing is left
        untouched, so the stroke moves liquid through wherever the valves
        currently point.

        Parameters
        ----------
        pump_name : str
            ``'pump_a'`` or ``'pump_out'``.
        vol : float
            Volume for the single stroke (µl). Must not exceed the syringe
            capacity — one stroke is never split into multiple syringe fills.
        action : str, default: ``'pickup'``
            ``'pickup'`` aspirates into the syringe; ``'dispense'`` expels.
        port : str or int, default: ``'in'``
            Which syringe valve position to move through. ``'in'`` / ``'out'``
            resolve through the pump's ``input_pos`` / ``output_pos`` config
            (the only choice on a 2-port Y valve); an integer ``1``–``8``
            addresses a distribution valve's port directly.
        velocity : float, optional
            Flow velocity (µl/min). Defaults to the pump's own default.

        Raises
        ------
        KeyError
            No pump of that name exists on the fluid system.
        ValueError
            ``action`` is not ``'pickup'``/``'dispense'``, ``port`` is not a
            valid valve position, or ``vol`` exceeds the syringe capacity.
        """
        self._require("fluid_system")
        if action not in ("pickup", "dispense"):
            raise ValueError(
                "action must be 'pickup' or 'dispense', not {!r}".format(
                    action
                )
            )
        port = _check_pump_valve_pos(port)
        pump = getattr(self.fluid_system, pump_name, None)
        if pump is None:
            raise KeyError(
                "no such pump on fluid_system: {!r}".format(pump_name)
            )
        capacity = float(getattr(pump, "syringe_volume", 0) or 0)
        if capacity and vol > capacity:
            raise ValueError(
                "single stroke volume {} µl exceeds the syringe capacity "
                "{} µl; a single stroke is one syringe movement and is "
                "never split".format(vol, capacity)
            )
        pump.set_valve(port)
        move = pump.pickup if action == "pickup" else pump.dispense
        if velocity is None:
            move(vol, waitForPump=True)
        else:
            move(vol, velocity, waitForPump=True)

    def set_pump_valve(
        self, pump_name: str, pos: str | int, direction: str = "shortest"
    ) -> None:
        """Move a pump's integrated valve to a position — no liquid moved.

        Pumps on a distribution-valve head (e.g. an 8-port valve) have more
        than the ``in`` / ``out`` of a 2-port Y valve. This drives the valve
        on its own so each port can be reached and verified without a stroke.

        Parameters
        ----------
        pump_name : str
            ``'pump_a'`` or ``'pump_out'``.
        pos : str or int
            ``'in'`` / ``'out'`` (resolved through the pump's
            ``input_pos`` / ``output_pos`` config), or an integer ``1``–``8``
            addressing a distribution valve's port directly.
        direction : {'shortest', 'cw', 'ccw'}
            Rotation direction for a numbered-port move; ``'cw'`` / ``'ccw'``
            force a direction when the shortest arc can't reach a port.

        Raises
        ------
        KeyError
            No pump of that name exists on the fluid system.
        ValueError
            ``pos`` is not a valid valve position.
        """
        self._require("fluid_system")
        pos = _check_pump_valve_pos(pos)
        if direction not in ("shortest", "cw", "ccw"):
            raise ValueError(
                "direction must be 'shortest', 'cw' or 'ccw', not "
                "{!r}".format(direction)
            )
        pump = getattr(self.fluid_system, pump_name, None)
        if pump is None:
            raise KeyError(
                "no such pump on fluid_system: {!r}".format(pump_name)
            )
        pump.set_valve(pos, direction=direction)

    def pump_valve_position(self, pump_name: str):
        """Query a pump's firmware-reported valve position (serial round-trip).

        Returns what the hardware says its valve is at — distinct from the
        last commanded position — or None when the pump can't be queried.
        Raises ``KeyError`` for an unknown pump.
        """
        self._require("fluid_system")
        pump = getattr(self.fluid_system, pump_name, None)
        if pump is None:
            raise KeyError(
                "no such pump on fluid_system: {!r}".format(pump_name)
            )
        getter = getattr(pump, "get_valve_position", None)
        if not callable(getter):
            return None
        return getter()

    def pump_a_move_dir(self, reservoir_id):
        """Resolve pump_a's valve direction to reach a reservoir in a move.

        A manual Pump move draws/pushes through a pump_a valve position. The
        routing is known from the setup, so a reservoir's position resolves to:

        * an **int port** when it taps pump_a's own distribution valve directly
          (its ``valve_pos`` names only pump_a's address) — pump_a's valve goes
          straight to that port;
        * ``'in'`` when it is reached **through a multiplexer** (its
          ``valve_pos`` also names a mux valve) — pump_a stays on its input
          side and the multiplexer does the routing;
        * ``'in'`` / ``'out'`` verbatim when the setup already gives pump_a's
          position symbolically (a plain Y-valve pump).

        Returns ``None`` when no setup is loaded, the reservoir is not wired, or
        pump_a has no address — the caller then leaves the direction untouched.

        Parameters
        ----------
        reservoir_id : int
            The reservoir to resolve.

        Returns
        -------
        int or str or None
            The pump_a direction (``1``–``8`` / ``'in'`` / ``'out'``), or None.
        """
        if self._setup is None:
            return None
        fluid = self._setup.get("fluid") or {}
        pumps = fluid.get("pumps") or {}
        pa_addr = (pumps.get("pump_a") or {}).get("address")
        if pa_addr is None:
            return None
        mux_addrs = self._multiplexer_addresses(fluid)
        from PycroFlow.configs import setup_reservoirs

        for entry in setup_reservoirs(self._setup):
            if not isinstance(entry, dict) or entry.get("id") != reservoir_id:
                continue
            vp = entry.get("valve_pos")
            if not isinstance(vp, dict):
                return None
            # Reached through a multiplexer -> pump_a stays on its input side.
            if any(a in mux_addrs for a in vp):
                return "in"
            port = vp.get(pa_addr)
            if isinstance(port, bool):
                return None
            if isinstance(port, int):
                return port
            if port in ("in", "out"):
                return port
            return None
        return None

    def configured_valve_type(self, pump_name):
        """Mapped valve-type code for a pump from the loaded setup, or None.

        Reads ``fluid.pumps.<pump_name>.valve_type`` and maps it the same way
        the driver does (e.g. ``'8-5'`` → ``'6'``). None when there is no setup,
        pump, or ``valve_type``, or the value is unrecognised.
        """
        if self._setup is None:
            return None
        pumps = (self._setup.get("fluid") or {}).get("pumps") or {}
        vt = (pumps.get(pump_name) or {}).get("valve_type")
        if vt is None:
            return None
        from PycroFlow.hamilton_components import map_valve_type

        try:
            return map_valve_type(vt)
        except KeyError:
            return None

    def pump_is_distribution_valve(self, pump_name):
        """True when a pump's configured valve has numbered ports (not Y).

        Drives the manual Pump-move UI: a distribution valve exposes ports 1–8
        to pick, a Y / single valve only ``in`` / ``out``.
        """
        code = self.configured_valve_type(pump_name)
        return code is not None and code != "1"

    def pump_valve_type(self, pump_name):
        """Query a pump's firmware-reported valve-type code (serial round-trip).

        Returns the code the pump *actually* reports (``'1'``–``'6'``) right
        now, or None when it can't be queried. Note this reflects any software
        ``setValveType`` sent at connect — see :meth:`pump_poweron_valve_type`
        for the hardware/DIP value read before that override. Raises
        ``KeyError`` for an unknown pump.
        """
        self._require("fluid_system")
        pump = getattr(self.fluid_system, pump_name, None)
        if pump is None:
            raise KeyError(
                "no such pump on fluid_system: {!r}".format(pump_name)
            )
        getter = getattr(pump, "get_valve_type", None)
        if not callable(getter):
            return None
        return getter()

    def pump_poweron_valve_type(self, pump_name):
        """Valve-type code the pump reported at connect, before any override.

        This is the firmware's power-on / DIP-switch (or auto-detected)
        configuration — the real hardware state, captured before PycroFlow's
        optional ``setValveType``. Returns None when unavailable. Raises
        ``KeyError`` for an unknown pump.
        """
        self._require("fluid_system")
        pump = getattr(self.fluid_system, pump_name, None)
        if pump is None:
            raise KeyError(
                "no such pump on fluid_system: {!r}".format(pump_name)
            )
        return getattr(pump, "poweron_valve_type", None)

    def full_fluid_move(
        self,
        reservoir_id: int,
        volume: float,
        velocity=None,
        extractionfactor=None,
        delay: float = 0,
    ):
        """Inject from a reservoir to the sample while extracting to waste.

        The protocol ``inject`` step done manually: route the manifold valves
        to ``reservoir_id``, then run pump_a (reservoir → sample) and pump_out
        (sample → waste) together over ``volume`` µl. Unlike
        :meth:`manual_pump` (one pump at a time), this is the full two-pump
        exchange a Run Sequence ``inject`` performs.

        Parameters
        ----------
        reservoir_id : int
            Reservoir to inject from. Routed via :meth:`set_valves`, so any id
            wired in the setup manifold is allowed (not only design ids).
        volume : float
            Total volume to inject (µl); split into syringe strokes as needed.
        velocity : float, optional
            Injection velocity (µl/min). Defaults to the design's
            ``max_velocity``.
        extractionfactor : float, optional
            Extraction-to-injection flow-rate ratio for pump_out. Defaults to
            the design's ``extractionfactor``.
        delay : float, default: 0
            Seconds to settle between each stroke's pickup and dispense.

        Raises
        ------
        KeyError
            ``reservoir_id`` is not wired in the setup's manifold.
        """
        self._require("fluid_system")
        inject = getattr(self.fluid_system, "_inject", None)
        if inject is None:
            raise RuntimeError("fluid_system has no _inject method")
        self.set_valves(reservoir_id)
        kwargs = {"delay": delay}
        if velocity is not None:
            kwargs["velocity"] = velocity
        if extractionfactor is not None:
            kwargs["extractionfactor"] = extractionfactor
        inject(volume, **kwargs)

    # --- Imaging -------------------------------------------------------

    def close_imaging(self) -> None:
        """Release the MM Core lock (Stage 1) and any other resources."""
        if self.imaging_system is None:
            return
        if hasattr(self.imaging_system, "close"):
            self.imaging_system.close()

    # --- Illumination --------------------------------------------------

    def set_laser(self, laser: int) -> None:
        self._require("illumination_system")
        self.illumination_system.set_laser(laser)

    def set_laser_enabled(self, laser: int, enabled: bool = True) -> None:
        self._require("illumination_system")
        self.illumination_system.set_laser_enabled(laser, enabled=enabled)

    def set_sample_power(self, power: float, warmup_delay: float = 0) -> None:
        self._require("illumination_system")
        self.illumination_system.set_sample_power(power, warmup_delay)

    # --- Cleanup -------------------------------------------------------

    def close(self) -> None:
        """Release everything releasable. Idempotent."""
        self.stop_all_moves()
        self.disconnect_fluid()
        self.close_imaging()

    # --- Internals -----------------------------------------------------

    def _require(self, attr: str) -> None:
        if getattr(self, attr, None) is None:
            raise RuntimeError(
                "SystemService.{} is None; no {} configured".format(
                    attr, attr.replace("_system", "")
                )
            )
