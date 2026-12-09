# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

PycroFlow is a Python framework for coordinating microscopy image acquisition, fluid handling (Hamilton liquid handlers), and illumination control in automated fluorescence microscopy experiments (Exchange-PAINT, MERPAINT, Z-PAINT). It targets Windows 10 with hardware serial communication. Python 3.11+.

See `ARCHITECTURE.md` for the package map, `docs/architecture.md` for detail, and `docs/adr/` for the rationale behind major decisions.

## Repository & workflow

- **Branching:** dev branch `develop`; release path `develop` → `master` (tag on `master`). Work each task on its own feature branch and PR per the **Branch map** in the work-order briefs (see standing pointers). Don't pin the current branch here — check the tracker's branch-state note or `git`; a pinned branch is what goes stale. This repo is one of several checked out under the `DNA-PAINT-FullAutomation` workspace.
- **Versioning:** driven by `setuptools-scm` from the latest reachable **git tag** (single source of truth — `pyproject.toml` has `dynamic = ["version"]`, no static number). At build/install time scm writes the resolved value into `PycroFlow/_version.py` (git-ignored, generated); `PycroFlow.__init__` imports it (`from ._version import version`), falling back to `importlib.metadata` then `"0.0.0"` in an uninstalled source tree. `[tool.setuptools_scm]` sets `fallback_version` for checkouts with no reachable tag. To release, create an annotated `vX.Y.Z` git tag — do **not** edit a version string.
- **Changelog:** keep `CHANGELOG.md` (Keep a Changelog format, SemVer) current — add an entry under the `[Unreleased]` heading in every PR that changes behaviour, and promote `[Unreleased]` to a dated, version-stamped section when you cut a release tag.

### Standing pointers

Workspace-level planning docs live in the sibling `planning/` folder — `@`-reference them as `../../planning/…` from this repo root:

- **Playbook** — `../../planning/DNA-PAINT_ClaudeCode-Implementation-Playbook.md` (operating model, Step 0 foundations, gated work-order sequence)
- **Design doc** — `../../planning/DNA-PAINT_Automation-Recommendation.md` (the automation recommendation: initiatives, roadmap, target architecture)
- **Work-order briefs** — `../../planning/DNA-PAINT_Work-Order-Briefs.md` (paste-ready briefs S0A/S0B + WP-1…WP-16)
- **Progress tracker** — `../../planning/DNA-PAINT_Implementation-Progress-Tracker.md` (tick-off worksheet + "where we are")
- **Planning index / reading guide** — `../../planning/README.md`
- **ModuleSpec contract reference** — `../../planning/picasso-workflow_Module-Annotations_Reference.md`
- **Cross-repo contracts** (registry OpenAPI spec + published client, shared metric/workflow schemas) are produced in Step 0B and published from `picasso-registry`; record their concrete paths here once S0B lands.

## Commands

### Install
```bash
pip install -e ".[dev]"        # dev / CI (hardware libs mocked in tests)
pip install -e ".[hardware]"   # lab Windows box (real instruments)
pip install -e ".[gui]"        # PyQt6 for the `pycroflow-gui` frontend
```
Console scripts: `pycroflow` (CLI), `pycroflow-gui` (Qt GUI).
All metadata, dependencies, and build config live in `pyproject.toml` (canonical — there is no `setup.py`). There is no `requirements.txt` — its former contents are fully covered by the core `dependencies` plus the `[hardware]` / `[dev]` / `[gui]` extras.

## Configuration

### Code Style
- Formatting: Black with 79-char lines. Lint config lives in `pyproject.toml`: `[tool.black]` (`line-length = 79`, `target-version = ["py310"]`) and `[tool.flake8]` (read via the Flake8-pyproject plugin; `max-line-length = 79`, `extend-ignore = E203,E501,W503`). Black owns line wrapping, so **E501 is ignored** (matching the rest of the DNA-PAINT stack); E203/W503 are the standard Black-compatibility ignores. The generated `_version.py` is excluded. `black --check` + `flake8` run in CI and via `.pre-commit-config.yaml` (Black + flake8 + pre-commit-hooks). `ruff` and `mypy` are available via the `[dev]` extra but are not yet wired into CI.
- Docstring convention: NumPy style (numpydoc) — one-line imperative
  summary, then `Parameters` / `Returns` / `Raises` / `Notes` sections with
  dashed underlines and `name : type` fields. Pair with PEP 604 type hints in
  signatures (`from __future__ import annotations`); don't restate a
  parameter's type in prose when the annotation already gives it. Matches the
  upstream `picasso` package.
- Test coverage requirement: 80%

## Working defaults (how to behave in a session)

In-session habits that complement the gates: the STOP-GATE and PR gates govern *when* and *where* to build; these govern *how*.

- **Think before coding.** State your assumptions; if the brief is ambiguous or a simpler approach exists, say so and ask — don't pick silently.
- **Minimal, necessary change.** No speculative abstraction, configurability, or error-handling for cases that can't occur. Every changed line should trace to the work order.
- **Surgical diffs.** Match surrounding style; don't refactor or reformat untouched code, and don't delete pre-existing dead code — mention it instead. Remove only the orphans (imports/vars) your own change creates.
- **Goal-driven.** Turn the brief's ACCEPTANCE into a check you can actually run, and verify it before opening the PR (hosted CI lint + unit is the required merge gate).

## Testing Structure

### Run all tests
```bash
# from the repo root
python -m unittest discover -v
```
The suite runs without vendor SDKs: `PycroFlow/tests/_mock_hardware.py` installs `sys.modules` mocks for pycromanager / monet / pycobolt / nidaqmx when they're not importable. Real SDKs are preferred when present.

### Run a single test file / case
```bash
python -m unittest PycroFlow.tests.test_protocols -v
python -m unittest PycroFlow.tests.test_protocols.TestProtocolBuilder.test_05 -v
```

### Coverage
`coverage` + `pytest-cov` are in the `[dev]` extra and configured under `[tool.coverage.*]` in `pyproject.toml` (scoped to the `PycroFlow` package, tests/emulators omitted), so no `--source`/path flags are needed.

Inline in the pytest run (via `pytest-cov`):
```bash
pytest --cov                          # coverage summary printed after the test run
pytest --cov --cov-report=term-missing
pytest --cov --cov-report=html        # also writes htmlcov/
```
Standalone (unittest runner, or pytest without the plugin):
```bash
coverage run -m unittest discover && coverage report
coverage run -m pytest && coverage report
coverage html                         # browsable report in htmlcov/
```
The suite is unittest-style; pytest works as an alternate runner via the top-level `conftest.py`, which installs the same hardware mocks as `tests/__init__.py`.

### Regenerate protocol regression snapshots (after an intended wire change)
```bash
PYCROFLOW_UPDATE_SNAPSHOTS=1 python -m unittest PycroFlow.tests.test_regression_protocols -v
```
Commit the updated JSON in `PycroFlow/tests/fixtures/snapshots/`.

CI runs on GitHub-hosted `ubuntu-latest` runners as the required merge gate: a `Lint` job (`black --check` + `flake8`, `.github/workflows/lint.yml`) and the hosted unit tests (`python -m unittest discover -v` with the Qt runtime libs + `QT_QPA_PLATFORM=offscreen` so the GUI tests run headlessly, `.github/workflows/unit-tests-hosted.yml`), both on push/PR to `master`/`develop`. The unit tests run a **Python matrix** (`3.11`–`3.14`, mirroring monet; a leg is only viable while picassosr + PyQt6 `<6.12` ship wheels for that Python — drop a leg if it goes red on "no wheels yet"): the per-version `tests (py3.x)` legs do the work, and a small aggregator job named **`Unit Tests (hosted)`** (`needs: tests`, `if: always()`) is the stable REQUIRED status check — it passes only if every leg passes, so adding/dropping a Python version needs **no change to the branch-protection ruleset** (which pins the context `Unit Tests (hosted)`). The Windows unit tier (`.github/workflows/run-unittests-windows.yml`, mirroring the lab target platform) is demoted to `workflow_dispatch` only so a scarce/forks-unavailable runner can't block merges — run it manually from the Actions tab. `ruff`/`mypy` are in the `[dev]` extra but not yet wired into CI.

Releases are cut by pushing an annotated `vX.Y.Z` tag (setuptools-scm derives the version — never edit a version string). The `Release — Windows GUI installer` workflow (`.github/workflows/release-windows.yml`, `v*` tag push or manual `workflow_dispatch`) then freezes the GUI into a one-file `pycroflow-gui.exe` (PyInstaller, `packaging/pycroflow-gui.spec` + the `packaging/pycroflow_gui.py` launcher, with a `--selfcheck` bundle-completeness gate), wraps it in a per-user Inno Setup installer (`packaging/pycroflow-gui.iss`), and attaches both to the GitHub Release. This is the same packaging route as the sibling `monet` repo (both are Windows rig-control GUIs; PycroFlow embeds monet's window as a tab) — deliberately **not** picasso-workflow's cross-platform conda `constructor` installers.

### Hardware emulators (`tests/emulators/`)
Behavioral hardware fakes for tests, in three fidelity layers (vs. the import-only `MagicMock` shims in `tests/_mock_hardware.py`):
- **Serial-level** — `hamilton_serial.FakeHamiltonSerial` (+ `patch_serial()` / `make_fake_bus()`) presents a `serial.Serial` surface speaking the Hamilton PSD/MVP wire protocol, so the *real* `SerialBus` / `Pump` / `Valve` run end-to-end (covers the command encode/response decode path). `arduino_serial.FakeArduinoSerial` (+ `connect_interface()`) does the same for `ArduinoSensorInterface`.
- **HAL-level** — `hal_devices.EmulatedPump` / `EmulatedValve` / `EmulatedSpillSensor` implement the `hal/` ABCs with in-memory state + a command log.
- **Subsystem-level** — `subsystems.EmulatedFluidSystem` / `EmulatedImagingSystem` / `EmulatedIlluminationSystem` implement `AbstractSystem` with deterministic pause/resume/abort for driving `ProtocolOrchestrator`.

Tests live in `tests/test_emulators.py`.

## Architecture

### Orchestration (`orchestration/`)
`ProtocolOrchestrator` (in `orchestration/core.py`) manages `FluidHandler` / `ImagingHandler` / `IlluminationHandler` daemon threads. Cross-subsystem sync uses a signal protocol (`$type: 'signal'` / `'wait for signal'`). `orchestration/signal_registry.py` provides an `Event`-backed `SignalRegistry` (no busy-poll, hard timeout); `orchestration/threadexchange.py` provides a per-instance `ThreadExchange` (locks/events/lists/registry). Supports pause/resume/abort. Typed-entry dispatch via `functools.singledispatch`.

### Protocol system (`protocols/` + `protocol_entries.py` + `schemas/`)
Two levels: the **Experiment Design** (high-level intent — volumes, reservoir names, the per-type design like SPH-RESI target/RESI rounds) is compiled into the **Run Sequence** (linearized per-subsystem `$type` entry lists). `ProtocolBuilder` (`protocols/builder.py`) does the compile: `build_protocol(config)` returns the validated dict (no I/O); `create_protocol(config)` also writes the canonical YAML and returns `(fname, steps)`. Experiment types dispatch through the `EXPERIMENT_TYPES` registry (`exchange`, `merpaint`, `flushtest`, `sph-resi`).

The Experiment Design has its own pydantic schema (`schemas/experiment_design.py`, typed `Exchange` + `SPH-RESI`, hyphen aliases via `Field(alias=...)`, `validate_experiment_design`). Fields carry editor metadata in `Field(json_schema_extra=...)` (helpers `_field(...)` / `_unit(...)`; read back via `field_meta` / `field_unit`) — all advisory (no effect on validation), consumed by the schema-driven editor: `unit` (volumes `µl`, velocities `µl/min`, delays `s`, incubations `min`, exposure `ms`, laser power `mW`); `choices` / `choices_from` + `allow_none` (dropdowns — e.g. `mode` is a fixed list; imager/buffer/blocker/adapter fields are dropdowns of the design's reservoir *names*; `illu.settings.laser` is a dropdown of the setup's monet laser lines; a `list[scalar]` with `choices_from` (Exchange `imagers`) becomes add/remove dropdown rows like the RESI-rounds, with optional `title` (group-box name, e.g. "rounds") and `row_label` (per-row template, e.g. "imager round {}", renumbered on add/remove)); `tooltip`; and for mappings `columns` / `display_value_first` / `key_choices_from` / `value_choices_from`. `SchemaForm(..., context=..., skip_fields=...)` threads an observable `FormContext` of dropdown options (`reservoir_names` from the design, `reservoir_ids` from the loaded setup via `SystemService.reservoir_ids()`, `lasers` from the setup's monet config via `SystemService.laser_options()` — both through the design tab's provider callables) down the form tree and omits a union variant's `type` (shown by the selector). The `reservoir_names` table publishes its values live (`provides='reservoir_names'`), so the imager/buffer dropdowns refresh as you edit it. `reservoir_names` / `special_names` render as labelled (ID, name) tables (the latter stored name→id but displayed id-first); reservoir ids are restricted to the setup's manifold. In `FluidSettings` the reservoir tables come first, then volumes/cleaning; the wash buffers are **not** duplicated there — they live only in the `experiment` block (the SPH-RESI builder reads `experiment['wash_buffer_1'/'wash_buffer_2']`). Scalar form labels are left-aligned (`QFormLayout.setLabelAlignment`). — it's the single source of truth for both builder/GUI validation and the schema-driven editor. The Run Sequence is pinned by `schemas/protocol_schema.py` (discriminated union, `extra='allow'`); `protocol_entries.py` exposes the typed models + `parse_entry` / `parse_protocol`.

### Fluid automation (`fluid/` + `pyHamilton/` + `hal/`)
`LegacyArchitecture` (`fluid/legacy.py`) drives Hamilton MVP valves and PSD syringe pumps over serial. Instrument topology lives in `configs/legacy_system.yaml` and `configs/legacy_tubing.yaml`, loaded by `configs/__init__.py` and re-exported as `legacy_system_config` / `legacy_tubing_config`. `pyHamilton/` is the in-house serial driver (`SerialBus` in `communication.py`, `command.py`, `mvp.py`, `psd.py`). `hal/` defines vendor-neutral `Pump` / `Valve` / `SpillSensor` ABCs.

**Air-chase reagent-saver.** A logical `air_chase` Run-Sequence step (emitted by `ProtocolBuilder` only when an Exchange design opts in via `air_chase_imager` / `air_chase_buffer`) chases a just-injected reagent with a plug of air so the reagent left in the shared tubing is pushed into the sample instead of wasted. The step carries **no** reservoir id or volume — both are hardware properties resolved at **execution** time by `LegacyArchitecture._air_chase`: it injects `_vol_pump_a_to_inlet()` µl (the pump→valve_flush→needle dead-volume) from the `special_names['air']` reservoir with `extractionfactor=0`, so the air stops at the needle and never enters the chamber. A setup with no `air` special_name skips it (logged). The run-level timing estimate uses a nominal air volume (`timing.DEFAULT_AIR_CHASE_VOLUME_UL`, override `est_air_chase_volume`) since `timing.py` has no tubing; the live per-step bar uses the exact tubing value.

**ibidi MultiFlOW multiplexer** (`ibidi_multiplexer.py`) is an alternative to the Hamilton MVP rotary valves for reservoir multiplexing (the syringe pumps stay Hamilton). It's a standalone 24-channel bi-stable-valve actuator on its **own** USB serial port; `IbidiMultiplexer` implements the `hal/` `Valve` ABC and presents `set_valve(channel)` (atomic exclusive open via `SETBATCHVALVES`) so `LegacyArchitecture._set_valves` drives it unchanged. A setup wires it with an optional `hamilton.ibidi:` block (`port`/`baud`/`channels`/`address`) and reservoirs whose `valve_pos` is `{ibidi: <channel>, 1: in}` (see `configs/setups/IbidiEmulator.yaml`, a 24-reservoir emulated setup). The serial-level emulator is `tests/emulators/ibidi_serial.py` (`FakeIbidiSerial` / `patch_ibidi_serial`), patched alongside `patch_serial` in `SystemService.connect_fluid` for emulated setups.

**Per-microscope setups** are `<name>.yaml` files — the fixed hardware (interface, valves, pumps, flush_pos, full reservoir manifold, the flush-buffer/water `special_names` roles, tubing, PFS tags) plus the `setup` name (a `monet.CONFIGS` key). A real setup describes one lab's rig, so for a community project they are **user-local, not committed**: only the emulated setups (`Emulator`, `EmulatorCam`, `IbidiEmulator`) ship in `configs/setups/`. Real setups live in a per-user directory — `configs.user_setups_dir()`: `PYCROFLOW_SETUPS_DIR` env override, else `<PYCROFLOW_HOME>/setups`, else `%LOCALAPPDATA%\PycroFlow\setups` (Win) / `$XDG_CONFIG_HOME/PycroFlow/setups` (POSIX). `configs.list_setups()` returns the **union** of shipped + user-local; `configs.load_setup(name)` resolves **user-local first** (a user setup shadows a built-in of the same name), then falls back to the shipped dir, and a value with a suffix is treated as an explicit path. `configs.save_setup(name, data)` writes a setup into the user dir (atomic, `.bak` backup) — the write seam the setup wizard uses. The old committed real rigs `Mercury` / `Ibidi` now live as test fixtures (`tests/fixtures/setups/`, pointed at by `PYCROFLOW_SETUPS_DIR` in `tests/__init__.py` / `conftest.py`) so the non-emulated path keeps test coverage. `configs.assemble_hamilton_config(setup, fluid_settings=None)` builds the `hamilton_config` `LegacyArchitecture` expects from a setup's **full reservoir manifold** (every wired position — so the fluid system connects from the setup alone, no Experiment Design needed, and is fully addressable). A setup's `fluid.special_names` holds the fixed flush-buffer/water roles so flush/fill/clean work right after Connect; an Experiment Design, when given, only *overlays* — its `special_names` (merged over the setup's), cleaning rounds, and `reservoir_names` (the used subset + labels) — applied in place via `LegacyArchitecture.update_reservoirs` with **no serial reconnect** (`SystemService.apply_fluid_design`). The `Emulator` setup (`emulated: true`) makes `SystemService.connect_*` build the *real* drivers over `tests/emulators` (`patch_serial` fake serial for fluid; `EmulatedImaging/IlluminationSystem`) so the whole app runs with no instruments.

**Setup wizard** (`setup_core.py` headless logic + `gui/setup_wizard.py` Qt `SetupWizard`): monet-style first-run onboarding. `setup_core.first_run()` (no non-empty `.env` and no user setups) auto-opens the wizard once (`QTimer.singleShot` from `PycroFlowMainWindow.__init__`); it's also re-runnable from the toolbar's "Setup Wizard…" action. It writes cross-project connectivity to a `0600` `.env` (`setup_core.write_env`, dependency-free — python-dotenv only *reads*) and creates a setup by cloning `configs/setups/Template.yaml` (`setup_core.clone_setup` → `configs.save_setup`). `commit()` is the single persistence seam (also the headless test entry point); `check_registry`/`check_monet_config` are best-effort connectivity probes. The setup page's quick fields (COM/emulated/monet) cover a fast start; its **"Edit full hardware config…"** button opens the structured `gui/tabs/setup_tab.SetupEditorDialog` for the deeper topology, whose result (a complete setup dict) supersedes the quick fields on commit.

### Imaging (`imaging.py` + `services/mm_core.py` + `mm_lock.py`)
`ImagingSystem` wraps pycromanager for acquisition and PFS monitoring. **Multi-position**: the design's `img.settings.use_positions` checkbox makes each acquire step visit every position saved in MM's position list (one movie per position, `*_pos<N>` folders, PFS re-engaged; all positions before the round signal); `position_count()` feeds the position-aware duration estimates (`protocols.timing`, `positions=`/`img_positions=`) and `get_step_progress` spans positions. The MM Core/Studio singletons are owned by `services/mm_core.py` (supersedes `util.PyMgrSingleton`). `mm_lock.MmCoreLock` is a filesystem mutex that prevents PycroFlow imaging and a standalone monet GUI from attaching to MM simultaneously (raises `MmLockHeld`).

### Illumination (`illumination.py`)
`IlluminationSystem` manages laser power/wavelength via **monet**, which is an external sibling repository (not vendored — see `docs/adr/004`). Tests mock it. The monet config name is the **microscope setup** name (a `monet.CONFIGS` key), passed to `IlluminationSystem(setup=...)` by `SystemService.connect_illumination` — *not* carried in the experiment design. The Experiment Design only holds illumination **intent** (`illu.settings`: laser, power_acq/nonacq in mW, warmup, shutter); it has no `illu.parameters` (monet provides the per-microscope calibration; the old `channel_group`/`filter`/`ROI` were unused). monet loads lazily on first laser use (`_ensure_monet`).

**Future networked clients (registry / monet HTTP APIs).** When PycroFlow starts writing to `picasso-registry` or calling monet's HTTP power API (WP-4 / WP-12x), those calls cross a machine boundary and carry a **bearer token** read from local/per-machine config (env or gitignored secrets — never committed, never logged). This is the client side of the stack-wide service-auth pattern; see `picasso-registry/docs/adr/001-service-authentication.md` and Open-Decisions **A9**. Local seams (serial, pycromanager localhost ZMQ, the Aria localhost socket, `mm_lock`) stay auth-free by design — keep them loopback/OS-isolated, never bound to `0.0.0.0`.

### Services (`services/`)
Frontend-agnostic layer both the CLI and the Qt GUI consume: `ExperimentService` (lifecycle + observer hooks), `SystemService` (manual hardware control), `mm_core` (Core ownership), `registry.py` (the shared from-env `BufferedRegistryClient` factory: `PAINT_REGISTRY_URL`/`PAINT_REGISTRY_TOKEN`/`PYCROFLOW_REGISTRY_BUFFER`; unset = quietly disabled), and `live_run.py`.

**Live analysis in orchestrated runs (WP-LIVE-INT).** `ExperimentService` owns a `LiveRunCoordinator` (`services/live_run.py`): at run start it lazily builds the WP-4 `LiveAnalysisService` (mints the ULID run_id of record, posts the experiment-level registry record the per-FOV `acquisition_run` rows link to), runs one `run_fov` per imaging `acquire` step over a `FrameTap` (`live_analysis/frame_tap.py`) that `ImagingSystem.record_movie`/`image_process_fn` feed from the production acquisition, and tears down on end/abort with the C21 end-of-run laser interlock (`interlock_per_fov=False` — per-clean-FOV all-off would race the illumination handler; abort/error still engage immediately). **Threading:** the acquisition thread only enqueues — a per-run FOV task queue is drained by one consumer thread (FOVs never overlap, no joins on the acquisition thread), and `stop_run` does only the fast detach synchronously, handing joins/interlock/registry-close to a background teardown thread so `abort()`/`end()` never block the GUI (`wait_idle()` is the explicit block for tests/CLI). The tap's RAM backlog is **soft-bounded** (`max_pending_frames`, default 256): beyond it frames are dropped from the live stream (counted + logged loudly; the raw movie on disk is untouched). Enabled only when the imaging system's `config` carries a picasso `camera_info` block — one spelling for real and emulated systems (tunables in the optional `config['live_analysis']` block, incl. `archive_dir`, which enables the per-FOV C15 raw-movie archive move; unset = movies stay in the save_dir, logged once per run); `PYCROFLOW_LIVE_ANALYSIS=0` kills it; otherwise the run is unchanged. A client's early-abort ends ONLY the nearest FOV: abort requests are generation-counted (`abort_generation`/`clear_abort(generation=...)`) so a request landing between FOVs is served to the next one and never silently lost — distinct from the orchestrator Abort. **Setup provenance:** each `acquisition_run` is stamped with the active microscope setup — `microscope_id` (name), `config_yaml` (the full setup YAML) and `extra.setup_sha256` (its content hash) — via `registry_payload.setup_acquisition_fields(setup_name)` (read once per run from `configs.setup_path`, merged into the per-FOV acquisition fields in `LiveRunCoordinator._on_fov_start`; best-effort, no-op on unknown/unreadable setup). This content-addresses the now-uncommitted user-local setup onto the dataset; a deduplicating picasso-registry `/setup_config` endpoint is a planned follow-up. Synchronous producers (the emulated imaging system, tests) feed the tap via `FrameTap.feed_frames`, the single implementation of the bracketing protocol. GUI: the WP-GUI `LiveShell` is mounted as the main window's **Live** tab (via `gui/tabs/live_tab.py`'s `LiveTabHost`), auto-connected to `ExperimentService.live_service` while a run is active. The tab's **"Start MM preview"** toggle (`services/live_preview.py`, `LivePreviewSession`) watches Micro-Manager's own Live view with no protocol running — WP-4's `RamPeekFrameSource` (non-destructive circular-buffer peek, lossy/view-only, now accepting `camera_info` so the stream localizes) feeds `run_fov`, and thumbnails reach the Overview from the source's `latest_frame`; read-only by design (no registry records, no interlock), looping `MockFrameSource` segments on emulated setups, auto-stopped + disabled while a run owns the camera.

### Spill sensor (`spill_sensor_arduino.py`)
`ArduinoSensorInterface` polls an Arduino over serial for wetness/spill detection in a background thread. Port via the `PYCROFLOW_SPILL_PORT` env var.

### Frontends (`frontend_cli.py`, `gui/`)
`PycroFlowInteractive` (`cmd.Cmd`) is the `pycroflow` console entry point; lifecycle commands route through `services/`. `gui/` is the `pycroflow-gui` PyQt6 frontend (`[gui]` extra): a `PycroFlowMainWindow` with a toolbar (setup selector + Connect + run controls) over tabs (**Experiment Design / Run Sequence / Fluid / Imaging / Webcams / Live / Monet / Setup / Doctor**), all on the same `services/` layer. The **Setup** tab (`gui/tabs/setup_tab.SetupEditorTab`) is a structured editor for a microscope **setup** YAML, built on the same `SchemaForm` + a `SetupConfig` pydantic schema (`schemas/setup.py`); it edits the regular hardware fields (pump params, interface, flush_pos, tubing, PFS tags, illumination) and keeps the parts a scalar form can't render safely — the reservoir **wiring** (`reservoirs[].valve_pos`, which carries list values + mixed int/`'ibidi'` keys), the multiplexer, and extra blocks (`camera_info`, `live_analysis`, `monitoring`) — in a raw-YAML panel preserved byte-for-byte. `schemas/setup.split_setup`/`merge_setup` carve the structured vs passthrough subtrees with a `merge(*split(x)) == x` round-trip guarantee; saving refreshes the toolbar setup selector. The **Live** tab hosts the WP-GUI `LiveShell` (passive until a run starts; auto-connected to `ExperimentService.live_service`, unsubscribed after — its sidebar Early-abort ends only the current FOV and is deliberately not run-locked). The toolbar holds only the setup selector + Connect; the run controls (Load run sequence, Start, a single Pause/Resume toggle, Abort) live in the Run Sequence tab, enabled/relabelled per experiment state. The window title shows the package version (`PycroFlow <__version__>`). A **Help** menu (`_build_menu`) carries About (version/author/© Jungmann Lab/GitHub link via `_message_with_links`), License (`LICENSE.md` in a dialog), and Check for Updates… (`PycroFlow.updates.check_for_update` against the GitHub Releases API, off-thread via `run_in_background`, never raises, never nags a `0.0.0`/untagged build). The **microscope setup** is chosen in the toolbar combo (drives the Monet tab); **Connect** connects every subsystem **including fluid** — which wires the setup's full reservoir manifold and so needs no experiment design (loading a design later overlays its reservoir selection / `special_names` / cleaning in place via `apply_fluid_design`, with no fluid reconnect — `_on_design_changed`). Subsystems also **autoconnect** when an experiment design is loaded — the main window is the connection coordinator (`_connect_system`/`_autoconnect`, fluid/illumination in background workers, imaging on the GUI thread for MM/ZMQ safety) and mirrors the connected systems into `ExperimentService`. Each subsystem tab shows its connection status + a manual Connect/Reconnect (illumination status lives in the Monet tab). While an experiment is running (ORCHESTRATING/RUNNING/PAUSED) the manual hardware controls — setup selector, per-tab connect, fluid manual ops, and the embedded monet GUI — are disabled so they can't fight the orchestrator for the instruments (the fluid emergency STOP stays enabled). **Experiment Design** is a schema-driven structured editor (`gui/widgets/schema_form.py`, generated from the `ExperimentDesign` pydantic model) with Load/Save/Translate (loading a design *from a file* `os.chdir`s to its folder so run outputs land beside it); **Run Sequence** shows the compiled steps in three side-by-side per-subsystem lists (fluid/img/illu) with a single editable parameter box below (labelled with the last-clicked step's list); clicking a step selects + centres the concurrent step in the other two lists (traced via the signal/wait-for-signal happens-before graph → longest-path "logical levels"), and a "Center on current step" button (enabled only while running) scrolls all three lists to the running step, live progress bars (overall + rounds + within-current-round steps + per-subsystem within-step bars for imaging frames, fluid incubation waits, and fluid inject/pump-out — the latter a volume/velocity time estimate, not pump polling — fed by `ExperimentService.step_progress()` → each handler's `get_step_progress()`), and step shading. Protocol/design YAML can be drag&dropped onto their tabs (`gui/widgets/dnd.py`). Long blocking calls run via `gui/widgets/worker.py` (`run_in_background`) so the UI never freezes. The Monet tab embeds monet's `MonetWidget(initial_microscope=<setup>)` (falls back to `MonetMainWindow`, then a placeholder if monet is absent/mocked/a non-PyQt6 `QWidget`). `gui/qt_bridge.py` marshals service observer callbacks onto the GUI thread as Qt signals. The package is import-safe without PyQt6 — Qt is imported lazily so `import PycroFlow.gui` and the test suite work without the `[gui]` extra.

### Logging
loguru, configured by `PycroFlow.setup_logging(clean_old=False)`. **Importing the package no longer touches the filesystem** — frontends call `setup_logging` explicitly (the CLI does, with `clean_old=True`). `pyHamilton` and `monet` logs are filtered out of the main log.

## Key Patterns

- **Abstract base classes:** `AbstractSystem` / `AbstractSystemHandler` (`orchestration/core.py`) define the subsystem contract; `hal/` defines the hardware contract.
- **Threading:** one daemon thread per subsystem handler; sync via `threading.Event`, `queue.Queue`, `threading.Lock`, and `SignalRegistry`.
- **Configuration:** instrument configs are YAML (`configs/`); protocol configs load from YAML and validate against the pydantic schema.
- **Back-compat shims:** `PycroFlow.hamilton_architecture`, `PycroFlow.protocols`, and `PycroFlow.orchestration` re-export from their new submodule homes so old import paths keep working.
- **Tests use `unittest`** with `unittest.mock`. `tests/__init__.py` installs hardware mocks and uses a tempdir for outputs (it does NOT clear `PycroFlow/TestData/`). Protocol output is pinned by snapshot regression.
