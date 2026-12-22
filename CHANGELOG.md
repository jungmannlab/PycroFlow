# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Doctor valve-type check now reads the true power-on / DIP valve type, and
  `setValveType`-at-connect is opt-out.** The pump's firmware valve type is now
  read at connect **before** PycroFlow's optional `setValveType`
  (`Pump.poweron_valve_type`, `SystemService.pump_poweron_valve_type`), so the
  Doctor row shows the real hardware/DIP configuration rather than an echo of
  the software override — and a wrong DIP (hardware type ≠ config) warns
  truthfully. A setup can set `fluid.pumps.<pump>.set_valve_type: false` to
  **skip** the software `setValveType` entirely and let the DIP / hardware
  govern — for a pump whose correct 8-port config the override was breaking down
  to a smaller port count.

- **"Move pump valve" can force a rotation direction, and the Doctor tab reads
  back the live valve position.** For diagnosing a distribution-valve port that
  won't move: the manual *Move pump valve* control gains a **direction** choice
  (shortest / clockwise / counter-clockwise) so a port the shortest arc can't
  reach — e.g. one across a position the valve won't rotate through — can be
  tried the long way round (`Pump.set_valve(direction=...)`,
  `SystemService.set_pump_valve(direction=...)`). And a new "Fluid · <pump>
  valve position" Doctor check reports the firmware's *actual* reported position
  (`Pump.get_valve_position()`, `?24000`), so a command the valve ignored
  (reported position ≠ the one sent) is visible.

- **Doctor tab reads back each pump's firmware valve type.** A new "Fluid ·
  <pump> valve type" check queries the PSD's reported valve type and compares it
  to the configured `valve_type` — flagging a **mismatch** (WARN) when the
  firmware is stuck at a smaller valve than configured (the signature of a
  distribution valve whose higher ports silently don't move; set the valve-type
  DIP switch + power-cycle). Backed by `Pump.get_valve_type()` and
  `SystemService.pump_valve_type()` / `configured_valve_type()`.

### Changed

- **Pump move is now pump-aware.** The pickup/dispense direction only offers
  ports 1–8 for a **distribution-valve** pump; a Y-valve pump (e.g. `pump_out`)
  gets just `in`/`out`. Reservoir auto-resolution and routing apply only to
  `pump_a` (the pump that carries reservoirs), so a `pump_out` move no longer
  assumes pump_a's configuration.

### Fixed

- **PSD distribution valves now home across all their ports (not just the first
  ~6).** A PSD syringe pump carrying a multi-port distribution valve only ever
  got the syringe `Z`/`Y` init ("assign valve output to the syringe side"),
  which doesn't home the valve across its full rotation — so an 8-port head
  reached only its first ~6 ports while the *same* valve on a standalone MVP
  (which does send `initializeValve`) worked fully. `Pump.__init__` now sends
  the MVP-style explicit valve init (`initializeValve` + `enableValveMovement`)
  for a distribution valve, after the syringe init, so all ports are reachable.
  Plain Y / single valves are unchanged.

- **Doctor valve-type check no longer false-alarms on a Y valve.** A Y / single
  valve drives in/out with the I/O position commands regardless of the
  firmware's valve-type code, so a mismatch there is harmless — the check now
  reports OK for a Y-configured pump (e.g. `pump_out` reporting firmware type 0)
  instead of a spurious MISMATCH warning. Distribution-valve mismatches still
  warn.

- **Live schematic lights the right leg when a pump's in/out is swapped.** The
  wiring schematic decided which leg (reservoir/mux vs sample/waste) was active
  by comparing the pump's reported valve position against the literal `in`/`out`
  — ignoring a setup that swaps `input_pos`/`output_pos`. It now matches against
  each pump's configured sides (exposed in the live state), so a pump_out wired
  with `in`→sample / `out`→waste lights the extraction leg (and labels "IN →
  sample") correctly. Distribution-valve port lighting is unchanged.

- **Distribution-valve pumps now move to every port, not just the first few.**
  `Pump.__init__` never told the PSD its valve type, so the firmware kept its
  power-on / DIP-switch default (commonly a 3-port valve) — an 8-port head would
  then move to ports 1–3 but silently ignore 4–8. Init now sends the declared
  `valve_type`'s port count (`setValveType`, e.g. `8-5` → 8-port) for
  distribution valves. Plain Y / single valves are untouched, so existing rigs
  are unchanged.
- **Pump move understands distribution-valve ports.** In the Fluid tab's "Pump
  move", the pickup/dispense direction only offered `in`/`out` (the Y-valve
  sides), so there was no way to draw from / push to a specific port of an
  8-port pump. Each direction now also offers ports **1–8** (like the
  single-stroke control). And because the routing is known from the setup,
  picking a **reservoir** auto-fills its pump_a direction: the reservoir's own
  port when it is wired directly on pump_a's valve, or `in` when it is reached
  through the multiplexer (a direct-tap reservoir is then driven by that port
  alone, with no redundant routing). The selector stays editable, so a raw
  port / `in` / `out` can still be chosen.

### Added

- **Fluid schematic draws pump_a's distribution valve as a "V1" hub.** When
  pump_a carries its own N-port distribution valve, the schematic now renders it
  as a labelled `V1` hub circle (matching the MVP rotary valves) with its
  directly-wired reservoirs hanging below it, the multiplexer feed joining from
  above, and its common leg running into the pump — instead of the previous bare
  tap-box column, which read like loose reservoirs rather than a valve device.
  The hub shows the live selected port. Y-valve pumps are unchanged.

- **Distribution-valve pump support in the Fluid tab manual controls.** The
  single-stroke "Port" dropdown now offers numbered positions 1–8 in addition
  to `in` / `out`, and a new **Move pump valve** control switches a pump's
  integrated valve to any position (`in` / `out` / 1–8) without a stroke — so a
  distribution-valve pump head (e.g. the 8-port valve on newer rigs) can have
  each port reached and verified, where the 2-port `in` / `out` of a Y valve
  could not. `SystemService.single_stroke` now accepts an integer `port`, and a
  new `SystemService.set_pump_valve(pump, pos)` drives the valve alone. The
  numeric positions map to the PSD distribution-valve move command; `in` / `out`
  still resolve through the pump's `input_pos` / `output_pos` config.

- **Live sample-level gauge in the fluid schematic.** The sample box now shows a
  liquid-level bar (like the pump syringe barrels), fed per step from the volume
  simulation at the running step — scaled to the sample capacity, or the run's
  peak when no capacity is set.
- **Tubing dead-volume from inner diameter + length.** A setup's tubing segment
  can now specify an inner diameter + length instead of an explicit volume; the
  volume is computed as π·(id/2)²·length. An explicit volume still wins.
- **Experiment Design: imager autofill + consistent collapsible reservoir
  tables.** The Exchange rounds "Autofill: one per reservoir" now skips
  reservoirs assigned a special role (buffers/air/water). The reservoir-manifold
  tables use the same left-side disclosure arrow as the rest of the tree and
  start collapsed.

- **Live step cursor + sample overlay on the Fluid volume plots.** While a run
  is orchestrating, a bright vertical cursor tracks the current fluid step on
  both volume plots. The reservoirs/waste overview also overlays the sample
  curve, so the sample level reads in context against the reservoir and waste
  totals (its own prominent chart below still shows it zoomed).
- **Startup splash screen.** The GUI now shows a branded splash (logo +
  version) the moment it launches, bridging the several-second main-window
  construction + setup load so a double-click gives instant feedback instead of
  an apparent hang. Best-effort and purely cosmetic — any failure to build it
  is swallowed and startup proceeds unchanged.
- **Volume-over-protocol preview in the Fluid tab.** A new panel (under the
  live schematic) plots the simulated per-step volumes of the loaded Run
  Sequence: a top chart of every reservoir's cumulative draw plus waste, and a
  separate, more prominent chart below it for the sample chamber with its
  capacity drawn as a dashed line — so the overflow-prone sample curve is never
  buried under the reservoir lines. Refreshes on translate and whenever the tab
  is shown; a header line flags the peak sample volume and any overflow. The
  x-axis shows imager rounds as labelled major ticks and steps as minor ticks,
  and hovering reads out the step (and round) plus every series' value at that
  step. Dependency-free (`QPainter`, no matplotlib), consistent with the
  Imaging tab's drift plot.
- **Sample-overflow safety check.** The Experiment Design's fluid settings gain
  a `sample_capacity` (max volume the sample chamber holds) and a
  `sample_initial_volume`. When a capacity is set, translating the design now
  simulates the per-step sample volume (`PycroFlow.protocols.volume_simulation`,
  using the same extraction-factor bookkeeping the fluid system uses) and
  **refuses to build a protocol that would overflow the chamber**, naming the
  offending step and the amount over. Opt-in — leaving `sample_capacity` empty
  skips the check, so existing designs are unaffected. Also clarifies the
  per-round top-up (`vol_reagent_post`) tooltip: it is injected once **per
  round** (N rounds ⇒ N×), which is distinct from the experiment block's
  single end-of-run `final_topup`.

### Changed

- **Recalibrated the fluid-inject and imaging-acquire duration estimates from
  rig run logs.** Injects were underestimated by up to ~45 % at large volumes
  (a 3 ml inject estimated at ~6.5 min actually took ~9.4 min), making the
  syringe-barrel progress animation trail the real pump; the motion term assumed
  the aspirate stroke ran at the commanded dispense velocity, but on the Hamilton
  PSD pumps it is ~half that. The inject/air-chase estimate now uses an effective
  velocity of `0.67 × max_velocity` (`DEFAULT_INJECT_VELOCITY_FRACTION`;
  measured R²=0.999 across three runs, 50 µl–2.95 ml), overridable per setup with
  an absolute `est_inject_velocity` (µl/min); `pump_out` is pure dispense and
  keeps the full velocity. Separately, the per-frame acquire overhead default
  dropped from 0.09 s to 0 (`DEFAULT_FRAME_OVERHEAD_S`): a streaming sCMOS
  overlaps readout with the exposure, so a 40k-frame movie takes essentially
  `frames × t_exp` — the old value inflated long-movie ETAs ~1.9× (7602 s vs the
  real ~4010 s). Estimate-only; no effect on acquisition or pump commands.
- **Setup-wiring sanity check.** Assembling a fluid config now logs loud
  warnings when a reservoir's `valve_pos` references a valve address that isn't
  wired (the route is otherwise silently dropped, so that valve shows no
  reservoirs in the schematic) or when two reservoirs share identical routing.
- **Microscope setup is now registered once per run (deduped), not stamped on
  every FOV.** Each live-analysis run registers the active setup YAML through
  the picasso-registry `/setup_config` endpoint (content-hash deduped) and
  references the returned `setup_config_id` on its `acquisition_run` rows,
  instead of repeating the full `config_yaml` on every FOV. Requires a
  synchronous registry client (the buffered one discards the deduped id); when
  no registry URL is configured — or the endpoint errors — it falls back to the
  previous inline YAML stamping, so provenance is never lost. The registration
  uses a short HTTP timeout (`PYCROFLOW_REGISTRY_SYNC_TIMEOUT`, default 3s) so a
  configured-but-unreachable registry fails fast to the inline fallback instead
  of stalling run start. Bumps the pinned `picasso-registry` client to v0.9.0.
- **"Start at round…" can now include or skip the wash-out.** Resuming a run
  part-way through previously always started at the round's imager
  *injection*, silently skipping the buffer wash-out of the previous imager
  (risking carry-over). The picker now offers, per round, **"with wash-out of
  previous imager"** (re-runs that wash first) and **"injection only (sample
  already washed)"**, defaulting to the wash-inclusive option. When you pick
  injection-only, the confirm dialog spells out exactly which wash steps are
  skipped so the carry-over consequence is explicit.


- **Run Sequence tab is now vertically resizable.** The per-subsystem step
  lists and the "Step parameters" box sit in a draggable vertical splitter, so
  growing the tab (or dragging the handle) enlarges the step lists instead of
  only the parameters box. Neither pane can collapse to zero.
- **Rounds are named consistently with the design.** When an Exchange design
  declares an `initial_imager` (already in the sample, imaged first), the round
  selectors — "Start at round…" and the Run Sequence "Go to" dropdown — now
  label it **"Initial imager round"** and number the exchange rounds from 1
  ("Round 1", "Round 2", …), instead of counting the pre-loaded imager as
  "Round 1". Designs without an initial imager are unchanged ("Round 1",
  "Round 2", …). Removes the off-by-one when picking where to resume a run.

### Fixed

- **Frozen GUI no longer spawns a second PycroFlow window when a run starts.**
  The live-analysis compute backend uses multiprocessing `spawn`; in the
  one-file Windows build `sys.executable` is the exe, so every helper the stdlib
  launches re-executes it — and any re-exec that reaches the GUI opens a stray
  second window. `PycroFlow._mp_guard.guard_frozen_child()` (called right after
  `freeze_support()` in the frozen launcher) closes this with a catch-all:
  it runs the resource-tracker `-c` helper and exits, and applies a
  process-ownership sentinel (an env var carrying the main process's pid) so
  **any** re-executed child — whatever command line multiprocessing used —
  exits before building the GUI. A best-effort `pycroflow-launch.log` in the
  per-user dir records how each process was invoked, to diagnose any remaining
  re-exec path. No-op for source/pip runs.
- **picasso-workflow export now groups multi-position runs by position.** The
  analysis-folder export is now position-aware: a run *without* positions
  stays one dataset whose channels are the imager rounds (e.g. a 4-round
  Exchange run → one `cell 1` with four channels — unchanged), while a run
  *with* positions (the default `flat` layout names dataset folders
  `..._pos<N>`) now writes one self-contained `analysis/pos<N>/` folder per
  position, each a one-cell / multi-channel export. Previously every
  position's rounds were flattened into a single group, so channels from
  different fields of view were aligned together. Positions are detected in
  every layout `plan_acquisition_targets` emits (flat `..._pos<N>` names and
  the nested `pos<N>/<round>` / `<round>/pos<N>` folders), and any dataset
  without a position tag in an otherwise multi-position run is exported under
  an `unpositioned/` group rather than silently dropped. A single
  multi-position `src_loc.yaml` is deliberately not written — picasso-workflow's
  folder loader reads it with `yaml.safe_load`, which rejects a multi-document
  file. Channel tags are now emitted in picasso-workflow's `"<dataset>_<channel>"`
  form with the channel part free of underscores: picasso-workflow groups a flat
  tag list into datasets by splitting each tag on its **last** underscore, so
  the previous round folder names (``cell 1_round0_R1-Mito_1``) were read as a
  *separate one-channel dataset per round* instead of one `cell 1` with the
  rounds as channels.
- **Live-render no longer OOMs on a bad localization extent.** The per-FOV
  super-resolution render clamped oversampling but floored it at 1, so when the
  localization field itself exceeded the pixel cap (a wrong `info` Width/Height
  or a single far-flung localization) it tried to allocate a `field²` float
  image — gigabytes — and `MemoryError`d on every render. The oversampling
  clamp now drops below 1 so the whole field renders into a bounded canvas
  (coarser, never an OOM), and an oversized field is logged with its actual
  edge so the root cause (usually missing camera Width/Height) is visible.
- **Live-localization batch failures now log the full traceback.** When a
  live-analysis localize batch raised (e.g. a `FileNotFoundError`), only the
  bare exception repr was logged — hiding *which* file/line failed. The
  compute backend now captures the worker traceback (across the process
  boundary too) and logs it, so the failing path is visible for root-causing.

- **MM live-preview teardown now completes before a run acquires.** Starting a
  run already stops any Micro-Manager live preview, but the teardown was
  asynchronous (the RAM-peek poller closed on a background thread and MM Live
  mode flipped off only as the preview worker unwound). The run could begin
  acquiring while the poller was still issuing peek reads or Live mode was
  still on — concurrent camera/ZMQ access that can wedge the pycromanager↔
  Micro-Manager handshake. The run-lock path now blocks briefly (bounded, so a
  slow ZMQ close can't freeze the GUI) until the preview is fully torn down.

## [0.3.13] - 2026-12-09

### Changed

- **Experiment-Design editor usability.** Nested design sections now start
  **collapsed** so the form opens compact and you expand only what you edit.
  The Fluid settings' **reservoir names** editor was redesigned: instead of a
  free-text ID column that could be typed out of order or mistyped, it now shows
  **one row per reservoir wired in the setup** — you simply type a name next to
  the reservoirs you use, and un-named reservoirs behave exactly as unmentioned
  ones do (ignored). The imager/buffer dropdowns still refresh live as you name
  reservoirs.

### Added

- **Optional air-chase reagent-saver.** An Exchange design can now chase each
  imager (`air_chase_imager`) and/or wash-buffer (`air_chase_buffer`) injection
  with a plug of air drawn from an air-filled container, pushing the reagent
  left in the shared tubing into the sample instead of wasting it on the next
  flush — so less imager/buffer is needed per round. The air volume matches the
  pump-to-needle tubing dead-volume (resolved from the setup's tubing at run
  time), so the air stops at the needle and never enters the chamber. Requires
  an `air` entry in the microscope setup's `fluid.special_names` wired to the
  air container's manifold position; without it the chase is skipped (logged).
  Off by default — existing protocols are unchanged.
- **Optional post-run buffer top-up (keep the sample wet).** An Exchange design
  can now inject buffer into the sample after the run finishes, so it doesn't
  dry out before you return. New Experiment-Design fields: `final_topup` (on/off),
  `final_wash` (wash once more with the wash buffer first), `final_topup_reservoir`
  (defaults to the wash buffer), and `final_topup_volume` (defaults to the wash
  volume). The top-up is injected **without extraction** so the buffer stays in
  the chamber. Off by default — default protocols are unchanged.

### Fixed

- **picasso-workflow `src_loc.yaml` now loads in the GUI (dataset table was
  empty).** The export wrote the datasets as a YAML **list**
  (`[{'#tags': …, 'filepath': …}]`), but the picasso-workflow GUI's folder
  loader requires a bare **dict** (`isinstance(yaml.safe_load(f), dict)`) and
  silently ignores a list — so the workflow modules loaded but the input files
  didn't. `src_loc.yaml` is now written as the bare datasets mapping, matching
  what `picasso.io.save_info(path, [datasets])` produces.

## [0.3.12] - 2026-12-08

### Fixed

- **A saved `.env` value (e.g. a rotated registry token) now takes effect
  without a restart.** `setup_core.write_env` wrote only the file; since the
  startup `.env` load is `override=False`, a token already in `os.environ` from
  launch shadowed the just-saved one — so after rotating `PAINT_REGISTRY_TOKEN`
  the Doctor tab still reported it "healthy but token rejected (HTTP 401)" and
  writes failed until the app was restarted. `write_env` now also applies each
  saved value to the live process environment (empty clears it), so the Doctor
  check and the per-run registry client pick up the new token immediately.

## [0.3.11] - 2026-12-08

### Changed

- **The Fluid tab's live schematic animates the syringe smoothly.** It read only
  the pump's last-commanded target volume, so the barrel jumped step-wise per
  command. The barrel now interpolates toward the target using the within-step
  inject/pump-out progress fraction (`ExperimentService.step_progress`), and the
  poll interval dropped to 120 ms — so the piston moves continuously during a
  run. Display-only (no serial traffic, no hardware change).

### Added

- **Live focus & stage readout on the Imaging tab.** The tab now shows live PFS
  state/status (colour-coded), **PFS offset**, z-drive, XY stage, exposure and
  acquisition progress, with **drift plots** of z-drive / PFS-offset over a run
  (time-labelled x-axis, min/max y-labels, and a selectable **time window** —
  1 / 5 / 15 min / all), plus idle-only manual controls to **engage PFS** and
  **set the PFS offset**. It polls the MM Core only when idle; while a run owns
  the Core it
  shows the acquisition's own cached per-frame readings instead (no contention).
  The PFS offset (`tag_pfs`) is now also recorded in the per-frame
  `*_pfs.xlsx` log and probed at connect (it was previously commented out).

- **picasso-workflow analysis-folder export (`PycroFlow.analysis_export`).**
  Generates a `start_workflow.py` + `src_loc.yaml` (matching the format the
  picasso-workflow GUI emits/loads) pointing at an acquired run's per-channel
  movies, so an Exchange-PAINT run is one step from analysis: load the folder in
  the picasso-workflow GUI, review/edit, run. The single-dataset workflow is
  `analysis_documentation → load_dataset_movie → picasso_localize →
  picasso_undrift_rcc → picasso_undrift_aim → save_single_dataset`; the
  aggregation is `analysis_documentation → load_datasets_to_aggregate →
  align_channels → save_datasets_aggregated`. Channel tags default to
  `cell 1_<round>`. `export_from_run(run_dir)` scans a run folder and writes
  `<run_dir>/analysis/`; re-export never clobbers operator edits unless
  `overwrite=True`.

### Fixed

- **More complete fluid monitoring.** With `monitor_fluid` on, two previously
  unmonitored fluid legs now get a concurrent wash-monitor movie: the **initial
  imager's wash-out** (the flush before the first exchange) and the **reagent
  top-up** injection (`vol_reagent_post`, when scheduled). The final round still
  does no wash, so nothing is added there. All gated by `monitor_fluid`, so
  default protocol snapshots are unchanged.
- **Single-FOV acquisitions now engage + settle PFS before recording.**
  Previously only the multi-position path re-engaged PFS after a stage move; a
  single-FOV run (``use_positions`` off) never did, so if the MM acquisition
  engine interrupted continuous focus the movie could record out of focus even
  though Live looked fine. ``record_movie`` now engages PFS and waits for a
  healthy status before every acquisition (best-effort; disable with
  ``imaging.engage_pfs: false``).

- **Starting a run no longer spawns extra PycroFlow GUI instances (frozen
  build).** The live-analysis compute backend spawns worker processes
  (`multiprocessing` 'spawn'); in the PyInstaller one-file build each spawned
  child re-executes the exe, and without `multiprocessing.freeze_support()` every
  worker re-ran `main()` and opened a whole new GUI — so several PycroFlow
  windows appeared when a run started. The frozen launcher now calls
  `freeze_support()` as its first action, so a spawned child runs its worker and
  exits instead of launching the GUI. (No-op in a normal/dev launch.)

- **Imaging connect no longer hangs forever on "connecting…".** The connect-time
  self-test acquisition (`test_acquisition`) blocks until Micro-Manager's
  acquisition completes; when MM's acquisition engine or the
  pycromanager↔MM ZMQ image stream is stuck (e.g. a pycromanager-1.0 ↔
  MM-nightly mismatch), it never returns, so imaging sat on "connecting…"
  indefinitely. The self-test now runs under a watchdog **timeout** (default
  30 s, set `imaging.test_acquisition_timeout_s` per setup; `0` skips it): on
  timeout it logs a loud warning and lets the connect finish. Added
  step-by-step connect logging (`acquiring MM Core… / Studio… / probing PFS… /
  running self-test…`) so a stuck connect's location is unambiguous in the log.

## [0.3.10] - 2026-12-07

### Fixed

- **Imaging now autoconnects again on a design load, without freezing.** The
  0.3.9 freeze fix over-corrected: it stopped imaging from connecting at all on
  a real rig when a design was loaded (fluid + illumination connected, imaging
  did not). Imaging connect now runs **off the GUI thread** like the other
  subsystems — so a design load (and the Translate / setup-change autoconnect)
  brings imaging up without ever blocking the UI, even when Micro-Manager isn't
  up. The shared MM Core is still created on the GUI thread at startup and
  pycromanager keeps a per-thread ZMQ bridge, so building the imaging system on
  a worker thread is safe. An already-connected imaging system is left untouched
  on a design edit (no MM/ZMQ churn).

## [0.3.9] - 2026-12-07

### Added

- **Doctor tab shows where setups, the `.env`, and the config home live.** A
  new "Locations" group reports the resolved on-disk paths: the writable
  per-user setups directory (where to drop a `<name>.yaml` — real rigs are not
  shipped), the read-only built-in setups directory (emulated setups +
  `Template` only), the `.env` holding connectivity secrets (registry
  URL/token, monet, spill port), and the config home (`PYCROFLOW_HOME` or its
  resolved per-user fallback). This answers "where do my setups go and why did
  a shipped one disappear after an update?" without guessing.
  `configs.builtin_setups_dir()` exposes the shipped dir for the check.

### Fixed

- **GUI no longer freezes when a design is loaded/dropped on a real rig.**
  Loading or drag&dropping an experiment design auto-(re)connected the imaging
  system, which on a real setup attaches to Micro-Manager on the GUI thread —
  so if MM/the ZMQ bridge wasn't up, the UI hung for a very long time on
  pycromanager's connect. A design load now (re)connects imaging only when it
  is already connected (or the setup is emulated and the connect is instant);
  otherwise imaging waits for an explicit Connect / Translate / run-start. Fluid
  and illumination still autoconnect (they run off the GUI thread). Imaging's
  `save_dir`/`base_name` are resolved from the live design at run start, so
  deferring the connect changes nothing about where data lands.

## [0.3.8] - 2026-12-02

### Changed

- **monet dependency bumped `v0.6.13` → `v0.7.17`** (the API PycroFlow uses —
  `monet.CONFIGS`/`PROTOCOLS`, `monet.control.IlluminationLaserControl`,
  `monet.gui.MonetWidget`/`shutdown`, `monet.io.check_server_auth` — is
  unchanged; monet's `PyQt6<7` and `picasso-registry@v0.1.0` pins stay
  compatible with PycroFlow's).
- **You can disconnect monet from the Monet tab.** After connecting monet to
  check the sample live, you can now release it: monet's embedded widget has a
  Connect but no Disconnect, so a new "Disconnect monet" button frees the
  lasers it holds. Starting an experiment also releases monet automatically,
  but disconnecting first is the reliable way (the auto-release fires as the
  run is already starting). This fixes being unable to start a run after a
  live monet check.
- **Clean-tubings dialog is usable out of the box.** It now opens at a
  sensible size (no more resizing to see the table), carries a short preamble
  explaining what the procedure does, and always offers the setup's flush/wash
  buffer as a selectable rinse liquid — checked by default when no dedicated
  cleaning rounds are configured, so a start-of-experiment tubing rinse runs
  straight from the Default view (0 pre-empty, no retraction) without switching
  to Custom. The clean procedure now reports each step (pre-emptying /
  cleaning-with / flushing) to the main-window status bar as it runs.
- **Fill-tubings now explains itself and shows progress.** Clicking "Fill
  tubings" first shows a short confirmation describing what it does (prime each
  reservoir's tubing, then flush the central tubing with buffer), and the
  procedure reports each step (filling from each reservoir, then the central
  flush) to the main-window status bar as it runs.

### Fixed

- **Cleaning-reservoir selection by name now works.** The cleaning-rounds
  dropdown offers the design's friendly reservoir *names*, but the fluid
  backend keys cleaning on reservoir *ids* and silently skipped any name it
  couldn't resolve (it only knew the fixed-role `special_names` like `h2o`), so
  picking a reservoir by its friendly name cleaned nothing.
  `assemble_hamilton_config` now resolves every cleaning entry — int id,
  special-role name, or friendly reservoir name — to an id before handing it to
  the backend (an unknown name raises at connect instead of silently
  no-op'ing).
- **Scrolling the Experiment Design / Setup form no longer changes dropdown
  values.** The schema-driven form's dropdowns ignore mouse-wheel scrolling
  over the (closed) control, so scrolling through a long form passes the wheel
  to the scroll area instead of silently changing whichever dropdown is under
  the cursor. Values now change only by clicking the box and picking an entry;
  the open dropdown list still scrolls normally.

### Added

- **PycroFlow logo + app icon.** A line-art logo in the Picasso/monet family
  (a single continuous line — the automated fluid flow — curling into a
  droplet), in `release/logos/` (`pycroflow-logo-square.svg` motif,
  `pycroflow-logo.svg` wordmark lockup, `pycroflow.ico`, regenerated by
  `make_pycroflow_logo.py`). The GUI now shows the droplet as its window /
  taskbar icon, the frozen `pycroflow-gui.exe` embeds it (so Explorer and the
  Start-menu/desktop shortcuts show it), and the Windows installer carries it
  (`SetupIconFile`).
- **Imaging results are restructured for findability, and the layout is
  configurable.** Dark-round and wash-monitor movies and every PFS `.xlsx`
  log now go under a `supporting_data/` sub-folder, so the primary round
  movies sit uncluttered at the run-folder top level. Two new Experiment
  Design fields under `img.settings` control the rest: `folder_structure`
  (`flat` / `by_round` / `by_position`) lays out multi-position / multi-round
  movies (with no position sub-folder or suffix when only one position is
  used), and `filename_template` names each dataset folder from
  `{round}`/`{name}`/`{role}`/`{pos}` (default `round{round}_{name}`). The old
  `prtclstep{i}_` dataset-name prefix is gone. The builder now stamps each
  `acquire` entry with structured `round` / `role` / `target` provenance (the
  imaging system falls back to the step message for entry types that don't
  supply them). Supporting-role movies are role-prefixed so a round's dark
  movie never shares a name (and PFS log / live-FOV id) with its main movie,
  and the per-FOV raw-movie archive is keyed on the FOV's unique name so a
  nested layout can't make a later FOV overwrite an earlier archived movie.
- **Fluid schematic shows reservoirs wired directly on pump_a.** When pump_a
  carries an N-port distribution valve (rather than a simple Y valve), it also
  multiplexes reservoirs on its own ports and selects the sample / waste legs.
  The Fluid tab's live schematic now draws those directly-wired reservoirs as a
  column of taps on pump_a's inlet (the multiplexer feed joins their rail from
  above), draws pump_a's own route to waste, and lights whichever leg — a
  direct tap, the multiplexer feed, the sample or the waste leg — pump_a's
  valve currently selects (`SystemService.fluid_topology` gains a
  `pump_a_direct` block). Plain Y-valve setups are unchanged.

### Changed

- **Setup schema accepts distribution-valve pump positions.** A pump whose
  head carries an N-port distribution valve (rather than a simple Y valve)
  addresses that valve by integer position and may aspirate without switching
  it. `SetupConfig` now types `pumps.pump_a/pump_out.input_pos` / `output_pos`
  and `flush_pos.inject` / `flush` as `int | str` (`input_pos` also nullable),
  so such rigs validate and load in the structured Setup-tab editor instead of
  being rejected. Y-valve `'in'`/`'out'` names are unaffected (not coerced to
  int).

## [0.3.7] - 2026-11-18

### Added

- **"New from example…" in the Experiment Design tab.** Load a bundled example
  design as a starting point to edit and save. Ships a basic Exchange-PAINT
  example (`examples/exchange_4plex.yaml`) alongside the existing SPH-RESI one;
  example designs are discovered from `PycroFlow.examples.design_examples()`.
- **The registry connectivity check now verifies write access, not just
  reachability.** `/health` is deliberately unauthenticated, so a green health
  probe said nothing about whether this machine could actually write records —
  which meant the setup wizard and the Doctor tab both reported the registry as
  "connected" with no (or an invalid) token. Both now additionally probe a
  guarded, side-effect-free endpoint (`GET /handoff`) with the configured
  token: a missing/rejected token is surfaced as a clear warning that writes
  will fail. (A valid read-only token still passes — there is no harmless write
  to test with — and the message says so.)
- **Structured microscope-setup editor** (`Setup` tab + setup wizard). A new
  schema-driven editor for a setup YAML — pump parameters, serial interface,
  flush positions, tubing, PFS tags and illumination — backed by a `SetupConfig`
  pydantic schema (`PycroFlow.schemas.setup`). Load/edit/save any setup (shipped
  or user-local) from the main window's **Setup** tab, or open it from the setup
  wizard's new **"Edit full hardware config…"** button to configure a new rig in
  detail instead of just its COM port. The reservoir **wiring**
  (`reservoirs[].valve_pos` — list values + mixed int/`ibidi` keys), the
  multiplexer, and extra blocks (`camera_info`, `live_analysis`, `monitoring`)
  are preserved byte-for-byte in a raw-YAML panel (a scalar form would corrupt
  them); `split_setup`/`merge_setup` guarantee `merge(*split(x)) == x` for every
  setup, so editing never loses or mangles a rig's wiring. Saving refreshes the
  toolbar's setup selector.

### Changed

- **The setup wizard now asks for the monet-data *folder*, not a config file
  path.** It derives both `configs.yaml` and `protocols.yaml` inside it and
  writes **both** `MONET_CONFIG_PATHS` and `MONET_PROTOCOL_PATHS` to `.env`
  (mirroring monet's own wizard). Previously it wrote whatever was typed
  verbatim into `MONET_CONFIG_PATHS` and never set `MONET_PROTOCOL_PATHS`, so
  entering the folder left monet unable to find the configs and the protocols
  path had to be added to `.env` by hand. A legacy value pointing straight at
  `configs.yaml` is still accepted (protocols are taken as its sibling).
- **The fluid system now connects from the microscope setup alone — no
  experiment design required.** Previously clicking **Connect** attached every
  subsystem *except* fluid, which waited for a design's reservoir list; the
  fluid system now wires the setup's **full reservoir manifold** (every
  position addressable) so Connect attaches it like the others. A new setup
  field, `fluid.special_names` (the fixed flush-buffer / water roles), lets
  flush/fill/clean work right after Connect; the shipped and template setups
  gain it. Loading or changing an experiment design no longer reconnects the
  fluid hardware — its reservoir selection, `special_names` (overriding the
  setup's) and cleaning are applied **in place** (`SystemService.
  apply_fluid_design`), with no serial reconnect. `assemble_hamilton_config`'s
  `fluid_settings` argument is now optional (omit to build from the setup
  alone). The schematic's "used" highlight now reflects the design's named
  reservoirs rather than every wired position.

## [0.3.6] - 2026-11-11

### Added

- **Clean-tubings options dialog.** Triggering "Clean tubings" from the Fluid
  tab now opens a per-run dialog instead of a bare confirm. The operator can
  pick **which reservoirs to clean** (the reservoirs the loaded run used are
  pre-checked; unused wired reservoirs are listed and can be added, and any
  reservoir can be deselected), set a **per-reservoir pump-out volume** before
  cleaning — *Default* (the design's single pre-empty volume), *Calculated*
  (`loaded − injected`, from an editable per-reservoir loaded volume), or a
  *Custom* value — and choose **which cleaning liquids** to use (all on by
  default). Backs onto new `clean_tubings(res_to_clean=…, max_reservoir_vol={…})`
  support in `LegacyArchitecture` (per-reservoir pre-empty) and a
  `SystemService.cleaning_plan()` that describes what the procedure would
  operate on. A new optional `cleaning.default_reservoir_load` experiment-design
  field seeds the dialog's loaded-volume column. When no fluid system/design is
  connected the old simple confirm + whole-system clean still applies.

### Changed

- **A cleaning `pre_empty_volume` of `0` now skips the pre-empty** (matching the
  field's long-standing "Blank or 0 skips the pre-empty" tooltip). Previously a
  literal `0` still pumped each reservoir's tubing dead-volume; it now skips the
  pre-empty entirely. Leave the field blank or `0` for no pre-empty.

## [0.3.5] - 2026-11-10

### Added

- **ibidi multiplexer auto-reconnects a dropped USB link.** When a valve/pump
  command's retries are exhausted (the link genuinely dropped), the driver now
  tries to re-establish it for up to `reconnect_timeout` seconds (default 120,
  configurable via the setup's `ibidi:` block) before giving up — first on the
  same COM port (covers USB selective-suspend / a transient glitch) and then by
  re-discovering the **same USB device** on a possibly-new port (matched by
  VID/PID/serial, so no other instrument is ever touched). A brief drop/replug
  now **resumes the run transparently** instead of aborting it; the keep-alive
  also self-heals an idle drop before the next command. A truly dead device
  still aborts after the window (never the old multi-day hang). Set
  `reconnect_timeout: 0` to disable.

## [0.3.4] - 2026-11-10

### Added

- **Step subtitles on monitor movies.** The two monitoring recordings are now
  captioned, like movie subtitles, with the current Run-Sequence step and how
  long it has been running — so a recording can be read back against the
  protocol. The webcam monitoring AVIs get the caption composited onto each tile
  (the controller tracks the fluid handler's current step and feeds the capture
  subprocess), and the fluorescence "fluid step monitor" acquisition
  (`monitoring: true` acquire) gets it burned into its frames in
  `image_process_fn`. Scientific acquisitions are never touched. Shared,
  dependency-light overlay helper (`monitoring/overlay.py`, Pillow).
- **Per-FOV super-resolution render saved after each acquisition.** When live
  analysis runs, the FOV's accumulated localizations are rendered (picasso) into
  a super-resolution PNG and written next to the raw movie (`<movie>_render.png`)
  at FOV end — a quick retrospective visual without re-rendering offline.
  Best-effort (never blocks or breaks a run) and configurable via the
  `live_analysis` block (`save_render` default on, `render_oversampling`,
  `render_max_edge`). The path is surfaced on `FovResult.render_path`.
- **Zoom & pan in the live Overview.** The Overview/Zoom image is now a
  pannable, zoomable view: scroll the mouse wheel (or the −/+ buttons) to zoom
  about the cursor, left-drag to pan, **Fit** to frame the whole image, and
  **1:1** for actual pixel size. A zoom/pan you set is preserved across incoming
  frames (the ~2 Hz thumbnail stream no longer snaps the view back) until Fit
  re-arms auto-fit. Contrast, auto-stretch, the boxes overlay, and double-click
  pop-out are unchanged.
### Fixed

- **Editing a Run Sequence step parameter left the duration estimate stale.**
  Applying an edit in the parameter box (e.g. an acquire step's `frames` /
  `t_exp`) mutated the protocol but never recomputed the estimates, so the
  sequence-duration/ETA label kept the old value until a reload or run start.
  `_on_apply` now refreshes the durations + total estimate and flags the run
  modified, matching the structural-edit path.
- **Re-translating an edited design left the Run Sequence stale.** Translating a
  design that was already translated is a `LOADED -> LOADED` state change, which
  `ExperimentService._set_state` swallowed, so the Run Sequence tab never
  repopulated (clearing first was the workaround). `load_protocol` now forces the
  state notification, so a re-translate/re-load always refreshes the view.
- **Laser interlock reported a cryptic `AttributeError` when monet never built.**
  `IlluminationSystem.instrument` was only created on a successful lazy monet
  build, so when the build failed (e.g. a dead Thorlabs beampath device), the
  T3 fail-safe (`all_off` / `beampath_close`) hit
  `AttributeError: 'IlluminationSystem' object has no attribute 'instrument'`.
  `__init__` now initialises `self.instrument = None`, `beampath_open` /
  `beampath_close` guard it explicitly (the latter now logs *"CANNOT close the
  shutter — laser control is not loaded; the shutter was not actuated"* instead
  of a raw attribute error), and the lazy-build guard switched from `hasattr`
  to `is None` so construction (and retry-after-failure) still runs. The
  fail-safe outcome is unchanged (it already reported honestly and escalated to
  CRITICAL) — the failure is now legible. NOTE: when the shared monet build
  fails on one dead device, software still cannot disable the lasers at all;
  physically switch them off / block the beam, and treat a repeatedly dropping
  Thorlabs/USB device like the ibidi link (disable USB selective-suspend).
- **A dropped ibidi USB link could hang a run indefinitely (multi-day stall).**
  The multiplexer's serial port was opened with a read `timeout` but no
  `write_timeout`, so pyserial left writes blocking forever. When the USB link
  dropped mid-run (e.g. USB selective-suspend), the next valve write hung the
  fluid thread inside `Serial.write()` — the command never raised, the existing
  retry→abort path never engaged, and the whole run deadlocked silently (the
  imaging thread parked on a `done flushing` signal the frozen fluid thread
  would never emit). The port now opens with a bounded `write_timeout` (default
  5 s, overridable), so a dead link raises after its retries and propagates to a
  loud orchestration abort instead of hanging.

## [0.3.3] - 2026-11-05

Second rig-feedback hotfix: the installed v0.3.2 GUI still resolved the setups
folder to the bundled test fixtures (`...\_MEIxxxx\PycroFlow\tests\fixtures\setups`)
and offered the test-only Mercury/Ibidi rigs as templates (which failed to
clone). Adds a "Test monet" connectivity probe to the wizard.

### Fixed

- **Frozen GUI still wrote setups into the bundled test-fixtures dir**
  (`...\_MEIxxxx\PycroFlow\tests\fixtures\setups`), and offered the test-only
  `Mercury`/`Ibidi` rigs as templates (which then failed to clone). Root cause:
  production code imports `PycroFlow.tests.emulators` for the shipped Emulator
  setups, and the test package's `__init__` **unconditionally** repointed
  `PYCROFLOW_SETUPS_DIR` at its fixtures — clobbering the whole process. That
  side effect is now guarded (never under a frozen build; `setdefault` so an
  operator/`.env`/app choice always wins), the GUI entry point anchors
  `PYCROFLOW_SETUPS_DIR` to the real per-user dir before any emulator import
  (covers pip installs too), and the PyInstaller bundle no longer ships the
  `tests/` data at all. The from-source test suite still gets its fixtures
  deterministically.

### Added

- **Setup wizard: "Test monet" connectivity probe.** Alongside "Test registry",
  the connectivity page now probes the monet power server
  (`setup_core.check_monet` → `monet.io.check_server_auth`: `GET /health` then
  `/auth/whoami` with `PAINT_MONET_TOKEN`). The server URL is auto-discovered
  from the loaded monet config's `database` field (not re-entered); monet
  configs backed by a local file report OK with "no server to probe".

## [0.3.2] - 2026-11-05

Rig-feedback hotfix for the v0.3.1 installer: the first on-rig test of the
installed GUI surfaced four setup-wizard issues (setups written to the wiped
unpack dir, the Hamilton COM port stored with its `COM` prefix, acquisition
data defaulting into the hidden per-user app dir, and the monet auth token not
being captured).

### Fixed

- **Setup-wizard rig fixes (first on-rig test of the installed GUI).**
  - *Setups saved to an obscure unpack dir.* Editing a built-in setup's
    cameras in the Webcams tab wrote via `configs.setup_path`, which for a
    bundled setup resolves to the read-only / wiped `sys._MEIPASS` package dir
    in the frozen GUI. It now forks-on-write to the user setups dir
    (`configs.user_setup_path`) and that dir is configurable — the wizard's new
    "setups folder" field (and `PYCROFLOW_SETUPS_DIR`) can point it at a
    lab-shared network folder so setups are stored centrally, not lost locally.
  - *Hamilton COM port stored as `COM3` instead of `3`.* The Hamilton PSD/MVP
    driver prefixes `COM` itself, so `interface.COM` must be the bare number.
    The wizard now runs the port field through `setup_core.normalize_com_port`,
    stripping a leading `COM` (so `COM3` / `com3` / `3` all persist as `3`).
  - *Acquisition data defaulted into the hidden per-user app dir.* The frozen
    launcher `chdir`s to `%LOCALAPPDATA%\PycroFlow`, so a relative `save_dir`
    landed there. A run's output dir now falls back to `PYCROFLOW_SAVE_DIR`
    when the design omits `save_dir`, and the wizard's new "data (acquisition)
    folder" field defaults it to a visible `~/Documents/PycroFlow/data` (editable,
    e.g. to a lab drive). When neither is set, the imaging system's own
    `config['save_dir']` (the setup's configured acquisition folder) is still
    honoured before the cwd — the fallback is only widened, never overridden.

### Added

- **Setup wizard: monet auth token + storage-folder fields.** The connectivity
  page now captures the monet server bearer token (`PAINT_MONET_TOKEN`) and the
  setups / acquisition-data folders (`PYCROFLOW_SETUPS_DIR` / `PYCROFLOW_SAVE_DIR`,
  applied to the live process on commit so same-session saves honour them). The
  monet server URL is intentionally not asked here — it lives in the monet
  config's `database` field. Documented in `.env.template`.

- **QC hand-off degrades cleanly with an outdated registry client.** An older
  `picasso-registry` `BufferedRegistryClient` has no `mark_ready()`, which made
  `qc_gate_mark_ready` log a confusing `AttributeError` on **every** FOV. It now
  detects the missing method, logs a single actionable warning per process
  ("update picasso-registry"), and disables the cluster hand-off for the
  session without touching the run.

## [0.3.1] - 2026-11-04

Hotfix for the v0.3.0 Windows installer: the GUI crashed on first launch.

### Fixed

- **Installed GUI crashed on first launch** (`Cannot log to objects of type
  'NoneType'`). A windowed (`console=False`) PyInstaller exe double-clicked with
  no console has `sys.stderr is None`, and `setup_logging` tried to add it as a
  loguru sink. The stderr sink is now skipped when there's no real stream (file
  logs unaffected), and the frozen launcher (`packaging/pycroflow_gui.py`) also
  redirects a `None` `sys.stdout`/`sys.stderr` to a file in the per-user dir so
  `print()` can't crash startup either.
- **Frozen GUI wrote `.env` / resolved setups to the wiped unpack dir.** The
  launcher now sets `PYCROFLOW_HOME` (not just `chdir`), so `setup_core.env_path`
  and `configs.user_setups_dir` both resolve to the persistent per-user dir —
  the setup wizard's `.env` + setups now land where the app reads them.

### Added

- **`PYCROFLOW_SETUP` — default microscope on launch.** The GUI pre-selects the
  setup named by `PYCROFLOW_SETUP` (the toolbar combo is the microscope
  selector; there is no CLI arg), and the setup wizard records the setup it
  creates there — so a fresh install connects to the right rig next launch
  (like monet's `MONET_MICROSCOPE`). Documented in `.env.template`.

## [0.3.0] - 2026-11-04

First release carrying the **Windows installer + release pipeline**, the
**user-local setups + first-run setup wizard**, the **Help menu** (About /
License / Check for Updates), **registry setup-provenance stamping**, and the
**monet 0.6.13** bump — on top of the picasso-1.0 migration and the live slice
shipped in 0.2.0. Hosted CI now runs a Python 3.11–3.14 matrix.

### Fixed

- **Laser fail-safe interlock is honest and escalates on failure.** On an
  abort where a dead beampath device (Thorlabs KDC101 `TL_NO_RESPONSE`)
  stopped monet from building, `IlluminationSystem.beampath_close` swallowed
  the missing-`instrument` error and returned `None`, so `all_off` reported
  `shutter_closed=True` when the shutter was never touched. `beampath_close`
  now returns a bool and `all_off` reports the REAL shutter state; when the
  interlock disables **zero** lasers it now logs `CRITICAL` ("lasers may still
  be ON — physically switch them off") instead of a quiet error. The monet
  build's per-laser power-seed loop is also wrapped so a dead attenuator /
  beampath device no longer aborts the whole build, keeping the lasers
  reachable for the fail-safe to disable.

- **Imaging raw data is saved under the current run's `save_dir`.** The
  acquisition folder is now resolved + created at **run start** from the live
  experiment design (`ImagingSystem.prepare_savedir`, called from
  `ExperimentService.start`), not bound once at imaging connect. A design
  loaded/edited after connecting no longer writes raw NDTiff into the
  previously-connected design's folder, images co-locate with
  `<save_dir>/fluidics_cam`, the chosen path is logged (`imaging run data ->`),
  and a mere reconnect no longer spawns an empty `_N` folder.
- **ibidi multiplexer survives long idle gaps and unclean exits.** A keep-alive
  thread issues a single bounded `ID` probe over idle periods so Windows USB
  selective-suspend can't drop the port mid-run (observed: a ~2.3 h idle during
  a 40k-frame acquire → "device not functioning"); the serial port is released
  via `atexit` even when a crash bypasses the clean-disconnect path; and
  `connect()` retries the open so a restart reconnects without a physical USB
  replug. All overridable via the setup's `multiplexer:` block
  (`keepalive_interval`, `0` disables).
- **Imaging stream diagnostics.** `test_acquisition` counts frames reaching the
  pycromanager (Python) client and logs the interpreter + pycromanager/numpy
  versions at connect, so a dead MM↔Python ZMQ stream (or a `[gui]`-only env
  missing the `[hardware]` pycromanager) is reported loudly instead of running
  fluidics-only with no images.

### Changed

- **Bump the `monet` pin to `v0.6.13`** (`[hardware]` extra, from `v0.4.2`).
  monet drives the lasers via its in-process API and is co-packaged into the
  Windows installer, so the frozen `pycroflow-gui.exe` now ships monet 0.6.13.
  PycroFlow's monet surface (`CONFIGS` / `PROTOCOLS` / `LASER_TAG`,
  `control.IlluminationLaserControl`, `io.check_server_auth`, `gui`,
  `beampath.pycrocore`) is unchanged across the bump.
- **Cap `PyQt6<6.12` in the `[gui]` extra.** The PyQt6-Qt6 6.12.0 native
  libraries SIGSEGV on the offscreen Qt platform when the event loop is pumped
  with a running `QThread`; stay on 6.11.x until a 6.12.x fixes it.

- **Migrate to picasso 1.0** (`picassosr>=1.0.0a1`). The live-analysis seam is
  updated for the 1.0 API: `localize_batch` now converts the identification
  param dict (`"Min. Net Gradient"`, `"Box Size"`) into a
  `picasso.localize.IdentificationParameters` before calling the upstreamed
  `localize.localize_frames` (which in 1.0 takes `identification_parameters=`
  instead of a `params` dict, and `parallel` instead of `threaded`). The live
  NeNA metric now reads `postprocess.nena`'s precision as **nm** (1.0 returns
  nm; 0.11 returned camera pixels), deriving the px value from the pixel size.
  `localize.identify_in_image` and `io.TiffMultiMap` are unchanged in 1.0.

### Added

- **Registry setup stamping (dataset ↔ rig-config provenance).** On a run with
  live analysis, each `acquisition_run` record now references the active
  microscope setup: `microscope_id` (the setup name), `config_yaml` (the full
  setup YAML, verbatim), and `extra.setup_sha256` (a SHA-256 "version" of that
  YAML) — so a dataset in picasso-registry points at the exact, content-addressed
  rig config that produced it, even though setups are now user-local and
  uncommitted. Computed once per run (`registry_payload.setup_acquisition_fields`,
  from `configs.setup_path`) and best-effort (unknown/unreadable setup ⇒ no
  stamp, never blocks a run). A deduplicating `/setup_config` registry endpoint
  (so many runs reference one versioned row instead of repeating the YAML) is a
  planned follow-up in picasso-registry.
- **Help menu — About / License / Check for Updates (monet-style).** The GUI
  main window gains a **Help** menu: *About PycroFlow* (version, © Jungmann Lab
  MPI of Biochemistry, author, clickable GitHub link), *License* (the full
  `LICENSE.md` in a scrollable dialog, with a pointer fallback for frozen
  builds), and *Check for Updates…* — a new `PycroFlow.updates` module queries
  the public GitHub Releases API for the latest `vX.Y.Z` tag and compares it to
  the installed `__version__` (PEP 440 via `packaging`, numeric-tuple fallback).
  The check runs off the GUI thread (`run_in_background`), never raises (offline
  → a friendly warning with the Releases link), and never nags an untagged /
  editable source build. Pairs with the new installer + release pipeline.
- **First-run setup wizard (monet-style onboarding).** A Qt wizard
  (`gui/setup_wizard.py` over the headless, testable `setup_core.py`) guides a
  fresh install through cross-project **connectivity** (picasso-registry
  URL/token with a "Test registry" probe, monet config paths, spill-sensor port
  → written to a private, gitignored, `0600` `.env`) and creating a **microscope
  setup** by cloning a shipped `Template.yaml` and naming it for the rig (saved
  user-local via `configs.save_setup`). It auto-opens once on an unconfigured
  machine (`setup_core.first_run()` — no `.env` and no user setups) and is
  re-runnable from the toolbar's **"Setup Wizard…"** action; creating a setup
  refreshes + selects it in the setup combo. The deeper hardware topology (full
  reservoir manifold + tubing) is cloned from the template as-is for now — the
  wizard says to review it in the saved YAML. Builds on the user-local setup
  storage below.
- **User-local microscope setups (community-friendly configuration).** A real
  setup describes one lab's specific rig, so setups are no longer committed to
  the package. `configs.user_setups_dir()` resolves a per-user directory
  (`PYCROFLOW_SETUPS_DIR` env override → `<PYCROFLOW_HOME>/setups` →
  `%LOCALAPPDATA%\PycroFlow\setups` on Windows / `$XDG_CONFIG_HOME/PycroFlow/setups`
  on POSIX); `configs.list_setups()` returns the **union** of the shipped
  built-ins and the user-local setups; `configs.load_setup()` /
  `configs.setup_path()` resolve **user-local-first** (a user setup shadows a
  built-in of the same name); and new `configs.save_setup(name, data)` writes a
  setup into the user dir atomically (with a `.bak` backup) — the write seam the
  upcoming setup wizard will use. Only the emulated setups (`Emulator`,
  `EmulatorCam`, `IbidiEmulator`) still ship; the former committed real rigs
  `Mercury` / `Ibidi` moved to `tests/fixtures/setups/` (discovered via
  `PYCROFLOW_SETUPS_DIR` in the test bootstrap) so the non-emulated path keeps
  its coverage. First step toward the monet-style setup wizard. **Existing rigs:
  copy your `<name>.yaml` into the new user setups dir (it is no longer shipped
  in the wheel).**
- **Tag-triggered Windows release pipeline (installer + portable exe).** A new
  `Release — Windows GUI installer` workflow (`.github/workflows/release-windows.yml`)
  fires on a `vX.Y.Z` tag push (or manual `workflow_dispatch` dry run): it
  installs `.[gui,hardware,monitoring]`, freezes the GUI into a one-file
  `pycroflow-gui.exe` with PyInstaller (`packaging/pycroflow-gui.spec` +
  `packaging/pycroflow_gui.py` launcher — sets a persistent per-user dir for
  `.env`/logs, bundles the embedded monet tab and the hardware SDKs, and exposes
  `--selfcheck` so CI verifies the frozen bundle imports headlessly), wraps it
  in an Inno Setup installer (`packaging/pycroflow-gui.iss` → per-user Start-menu
  install, no admin), and attaches both to the GitHub Release for the tag. This
  converges PycroFlow onto monet's packaging route (the two are the Full-
  Automation Windows rig-control GUIs; PycroFlow embeds monet's window as a tab)
  rather than picasso-workflow's cross-platform conda `constructor` route. The
  installer shows the project licence on its first page.
- **BSD 2-clause licence (`LICENSE.md`).** Adds the project licence file (the
  same BSD 2-clause text as the sibling `monet` repo, © Heinrich Grabmayr) and
  corrects the package metadata to match it — `pyproject.toml` previously
  declared `license = {text = "MIT"}` with an MIT classifier but shipped no
  licence file; it now points at `LICENSE.md` with the BSD classifier.
- **Start a run at a chosen round (resume after an abort).** The Run Sequence
  tab has a new **"Start at round…"** button (offered from loaded / finished /
  aborted, when the sequence has more than one round): pick a round, confirm a
  warning that the earlier rounds will be skipped and the sample must already
  hold that round's state, and the run launches part-way through. The
  orchestrator reads a per-subsystem start index (`start_protocol(system_steps=…)`
  → `_consume_start_index`) and, crucially, **pre-fires the cross-subsystem
  signals the skipped steps would have emitted** (`_preseed_signals`) so a later
  subsystem waiting on a pre-start signal wakes immediately instead of
  deadlocking on an emission that now never happens. Skipped fluidic /
  illumination steps do NOT run — this is an operator-asserted resume, not a
  replay of the earlier rounds. Normal `Start` is unchanged (empty
  `system_steps` ⇒ begins at index 0).
- **Experiment-design cleaning section.** The free-text `cleaning_reservoirs`
  list is replaced by a structured `cleaning` block (`CleaningSettings` in
  `schemas/experiment_design.py`): add/remove **cleaning-round** dropdown rows
  (one cleaning-liquid reservoir per round, mirroring the exchange `imagers`
  editor), a **reuse-vs-discard** toggle (`reuse_cleaning_liquid` → chain vs
  individual mode), a **pre-empty** extract volume, an **extra overfill**
  volume, clean velocity/delay, **flush-out strokes**, and a needles-connected
  confirmation. The config threads through `configs.assemble_hamilton_config`
  into `LegacyArchitecture.cleaning_config`, from which `clean_tubings()`
  defaults every parameter. Legacy designs with a flat `cleaning_reservoirs`
  list still load (migrated to `cleaning.cleaning_rounds`). The Fluid tab shows
  an advisory **required-cleaning-liquid estimate**
  (`SystemService.estimate_cleaning_volume`) and honours the confirmation flag.
- **Fluid tab: true single pump stroke.** The "Single pump stroke" control now
  performs one syringe movement — **Draw** (pickup) or **Expel** (dispense)
  through a chosen port — instead of a full pickup-and-dispense cycle
  (`SystemService.single_stroke`; volume is validated against the syringe
  capacity and never split).
- **Fluid tab: full fluid move + open-all-valves.** The Manual control section
  now picks one of three pump operations from a dropdown — single pump stroke,
  pump move, or a new **full fluid move** — showing only the selected
  operation's controls (`QStackedWidget`) to de-clutter the tab. The full fluid
  move runs the protocol's `inject` manually: pump_a drives liquid from a
  chosen reservoir to the sample while pump_out simultaneously extracts to
  waste (`SystemService.full_fluid_move` → the architecture's `_inject`, with
  optional velocity / extraction factor). The ibidi multiplexer's "Close all
  valves" button gains an **"Open all valves"** companion
  (`SystemService.open_all_valves` → `multiplexer.open_all()`); both appear only
  on multiplexer setups.
- **WP-9 hand-off QC gate (Phase B).** A rule-based, deterministic QC gate
  (`live_analysis/qc_gate.py`) marks a QC-passed dataset **ready** for cluster
  hand-off. `evaluate_qc(metrics, QcThresholds)` is a pure evaluator scoring a
  `RunningMetrics` snapshot against **configurable thresholds** (carried on
  `FovConfig.qc_thresholds`, not hard-coded): `min_n_locs` (default 1),
  `max_nena_nm` (default off), `min_spots_per_frame` (default off) — a `None`
  threshold disables its rule. It returns a structured verdict
  (`{passed, reasons, metrics}`). In `LiveAnalysisService.run_fov`, after the
  per-FOV `acquisition_run` record is posted (satisfying `mark_ready`'s FK), the
  gate evaluates the final metrics and, **iff they pass** (and coverage is
  complete), calls `registry.mark_ready(acquisition_run_id=...)` so the Phase-C
  cluster worker can `claim` the dataset; a fail records the reasons and does
  **not** ready it. The verdict rides on `FovResult.qc` and the `qc` seam
  channel. Best-effort / non-blocking throughout: registry unset is a no-op (the
  run is byte-identical to today), and a registry outage / duplicate-ready (409)
  / any client error is swallowed and logged — the gate NEVER blocks or breaks
  acquisition.
- **Post-run replay (master scrubber).** A run's live streams are recorded to a
  `*_replay.jsonl` timeline (`live_analysis/replay_recorder.py`): the seam's
  thumbnail/metrics/state/log updates (thumbnails already carry image bytes +
  detection boxes, so no extra capture) plus 0.5 s polls of run-sequence
  progress and fluidics state. After the run, a **global replay bar above the
  tabs** (`gui/widgets/replay_bar.py`) gains a **▶ Replay run** toggle that
  reveals a timeline slider + play/speed controls — above the tabs so a run can
  be scrubbed while viewing ANY tab's data; scrubbing re-emits the recorded
  `LiveUpdate`s through the
  real live panels (image + boxes), drives the fluid schematic (its live poll is
  suspended), drives the acquisition progress bars (overall + steps-in-round +
  status line) to the scrubbed position, highlights the run-sequence step active
  at that moment
  (`live_analysis/replay_player.py` `ReplayController`), **and replays the
  fluidics webcam**: the per-round `.avi` clips are aligned to the timeline via
  a wall-clock anchor recorded in the timeline header, and the composite frame
  for the scrubbed moment is decoded (pure-Python AVI reader, no OpenCV) and
  shown in the Webcams tab (`monitoring/webcam_replay.py`). The slider is a free
  seek (drag to any moment; 1×/2×/4×/8× only sets autoplay speed), and in replay
  mode **clicking a step or picking a round jumps the timeline to when that
  protocol position became active** (mapped from the recorded progress). The
  timeline file embeds the run's protocol in its header, so a past run can be
  reopened from disk — **Open past run…** in the replay bar loads a saved
  `*_replay.jsonl` (its run id disambiguates multiple runs in one folder),
  repopulates the step lists from the embedded protocol, finds the run's webcam
  clips under the folder by run id (incl. `fluidics_cam[_N]` subfolders), and
  enters replay — no live run required.
- **Concurrent wash/flush monitoring (opt-in).** Exchange designs gain
  `monitor_fluid` (+ `monitor_t_exp` / `monitor_margin_s`). When on, the builder
  acquires a short movie **concurrently** with each per-round imager injection
  and inter-round wash so washing/flushing efficiency can be watched live: a
  fluid `monitor-start` signal precedes the injection, illumination raises to
  acquisition power, and the movie is sized from the estimated flush duration
  (`protocols.timing`) + margin. Monitoring acquisitions are flagged
  (`monitoring: True`, `'(wash monitor)'`), excluded from the exchange-round
  count in the GUI, and tagged on the registry FOV.
- **Run-sequence editing.** The Run Sequence tab can add / duplicate / delete /
  move steps (edit toolbar on the selected list). Any structural edit flags the
  run as modified — the registry records `sequence_modified` and suffixes
  `experiment_type` with `-modified` — and runs a consistency check
  (`schemas.check_runnable`) that detects orphan waits and circular (deadlock)
  waits, mirroring the orchestrator's signal matching. The check is an inline
  hint after each edit and a hard **Start** gate for edited sequences.

### Fixed / Changed

- **Cleaning and tubing-fill now expel through the output needle (ibidi fix).**
  On setups without a separate flush valve (the ibidi multiplexer — and in fact
  every shipped setup, since none declares `valve_flush`), the push-out-to-needle
  steps passed `dispense_flushvalve=False` / `pickup_flushvalve=False`, which
  drove `_set_flush_valve` to reset pump_a to its input position right before the
  move — so liquid was only shuffled between input reservoirs instead of being
  pushed out the sample needle. A shared `_sample_side_flushvalve()` helper
  (None on flush-valve-less setups) now governs these strokes so
  `pickup_dir`/`dispense_dir` alone set the pump port; applied to the three
  `clean_tubings` paths **and** the `fill_tubings` / `fill_tubings_reverse` /
  `empty_tubings_to_flushbuffer` needle strokes. Each path is expelled through
  the needle and extracted to waste by `pump_out`.
- **Imager-reuse verification softened to a warning.** Reusing an imager
  (notably `initial_imager` re-listed in the exchange rounds) no longer raises a
  hard validation error — redundant imaging rounds are a legitimate thing to
  want (e.g. for testing). It is now a non-blocking advisory
  (`schemas.experiment_design.design_warnings`), surfaced in the Experiment
  Design tab on Save/Translate; ordinary repeats within the imagers list are not
  flagged at all.

- **ibidi multiplexer serial port is now released deterministically on
  shutdown.** After a PycroFlow restart the ibidi MultiFlOW could not be
  reconnected without physically replugging the USB/power cables. The port was
  only ever closed via garbage-collection-dependent `__del__` hooks: the GUI's
  `SystemService.close()` never disconnected the fluid system, and even
  `disconnect_fluid()` closed only the Hamilton bus (`ha.disconnect()`), not
  the ibidi's separate serial link. Abruptly dropping a live USB-CDC handle
  (potentially mid-command) can leave the actuator's firmware wedged until a
  physical replug.
  - `SystemService.close()` now calls `disconnect_fluid()`, and
    `disconnect_fluid()` now calls `LegacyArchitecture.close()` **before**
    tearing down the Hamilton bus and dropping the reference.
  - New `LegacyArchitecture.close()` — a deterministic, idempotent counterpart
    to `__del__` that stops the spill sensor and closes the multiplexer. Each
    step is best-effort so a spill-sensor failure can't strand the ibidi port.
  - `IbidiMultiplexer.close()` now **clears (discards) the serial buffers**
    under the port lock before closing, so no stale bytes carry into the next
    session. Output is discarded, not drained — closing never blocks on a
    `flush()` that a wedged device would hang forever.
  - `IbidiMultiplexer` opens the port with `exclusive=True` (POSIX lock; a
    no-op on Windows, where COM ports are already exclusive) so a stale handle
    fails the next open loudly instead of two handles silently sharing the line.
  - Hermetic tests: graceful flush-before-close + idempotency, port release via
    `LegacyArchitecture.close()`, and `SystemService.close()` disconnecting the
    fluid architecture.
  - *Note:* if reconnecting turns out to also require a **power** cycle (not just
    a USB replug), the device firmware is wedging rather than the OS holding the
    port — a follow-up to leave the device in a known-idle state (and possibly
    issue a reset command) on close would then be warranted.
- **Webcams tab exposes the capture knobs.** Each camera row now has optional
  **`exp` / `auto-exp` / `fourcc`** fields (blank = leave to the driver), so
  exposure can be tuned against the live preview and saved to the setup from the
  GUI instead of hand-editing YAML. They flow into the preview's `CameraConfig`
  (so the effect is visible on restart) and are written to the `monitoring:`
  block only when set, keeping the YAML minimal.
- **Fluidics monitoring webcam no longer silently records a black clip.** On
  the rig the webcam preview/clip came up dark while the OS camera tool worked.
  The `backend: dshow` config was intact, but the capture committed to the first
  backend that returned *any* frame -- including a valid-but-black one (wrong
  device index / unset exposure / privacy shutter all yield all-zero frames that
  passed the old "is there a frame?" warm-up).
  - `InstrumentFrameSource` warm-up now requires a **non-black** frame (mean >
    `_BLACK_MEAN`) before committing to a backend, and falls through to the next
    candidate otherwise. If no backend yields a bright frame it still commits to
    a black-but-live one (monitoring must never break a run) but logs a **loud,
    actionable warning** pointing at `--probe` and the exposure knobs.
  - New optional per-camera config keys **`exposure` / `auto_exposure` /
    `fourcc`** (`monitoring.cameras[]`), applied to the capture before warm-up --
    many UVC webcams (notably via DirectShow) open but stay black until exposure
    is set manually. No-ops when unset, so existing rigs are unchanged.
  - `--probe` now reports the **brightest** frame over the warm-up window (not
    the first, which is often black), so it no longer mislabels a working camera.
  - `Ibidi.yaml` documents the knobs + the `--probe` recovery step inline.
  - Hermetic tests (fake `cv2`): black-aware warm-up, backend fall-through,
    black-last-resort commit, exposure/fourcc application, config round-trip,
    probe brightness.
- **ibidi valve failures no longer silently hang a run; they retry, then
  abort loudly.** Root cause of a lost overnight run (diagnosed from the rig
  logs): the ibidi multiplexer's serial write intermittently times out
  (`SerialTimeoutException`), which crashed the fluid handler thread — the
  exception was only logged by the thread hook while imaging hung forever on
  a `wait for signal` that would never fire. Now:
  - **Safety margin:** `IbidiMultiplexer._command` retries a failed serial
    command (`command_retries`, default 3; `retry_delay`, default 0.3 s),
    reopening the port between attempts, so a transient USB hiccup is absorbed.
    Both overridable in the setup's `multiplexer:` block.
  - **Loud abort:** a step that still fails after its retries no longer kills
    one thread silently. `AbstractSystemHandler` catches it, logs it loudly,
    records it on the thread exchange (new `error_flag` / `error_message`),
    sets the abort flags so every subsystem's waits return immediately (no
    hang), and drives the run to a terminal state. `ExperimentService` exposes
    `has_errored()` / `error_message()`; the Run Sequence tab surfaces the
    failure (red state + log line) and moves to ABORTED instead of reporting a
    normal finish — non-blocking (no modal from the poll callback).
  - **Follow-up hardening (code review):** the fatal-abort path now also tells
    *every* subsystem to abort its in-flight work (notably setting the imaging
    `acq_abort`) before marking the run finished, so a mid-acquisition movie is
    stopped rather than left running while the run reports done. The terminal
    "run is over" decision is centralized in `ExperimentService.finalize_if_done()`
    (errored → ABORTED, clean → FINISHED) and shared by the GUI poll and the
    CLI, so the CLI (`is_protocol_done` / exit) now reports a fatal abort as an
    error instead of a normal completion. `IbidiMultiplexer` cleanups: the
    retry re-raise chains the original timeout (`raise … from`); the port
    reopen runs under the device lock; and `connect`/reopen share one
    `_open_serial` helper.


### Added

- **Doctor tab + `doctor` CLI command — a diagnostics panel that verifies
  which subsystems and connectors are actually working.** A new frontend-
  agnostic `services.DiagnosticsService` runs a list of defensive checks (each
  returns a typed `CheckResult`, never raises) grouped into Environment,
  Subsystems and Connectors: the loaded setup; cached connection state plus a
  real serial `get_status` round-trip to each fluid pump/valve/ibidi device; a
  Micro-Manager Core ping; the monet laser lines, whether monet's
  config/protocol YAMLs loaded, whether the requested microscope
  (`illumination.config`) is present in `monet.CONFIGS`/`PROTOCOLS`, and
  whether that microscope's **calibration database is reachable** — a monet
  calibration-server URL is probed via `monet.io.check_server_auth`
  (`/health` + `/auth/whoami`, reporting reachable / authorized / auth-failed),
  falling back to a stdlib `/health` probe when `monet.io` can't be imported
  (its matplotlib/pandas/icecream chain is often absent on a minimal rig env,
  even when `import monet` works), and a legacy local `.xlsx` is checked for
  existence; whether the picasso-registry
  is configured, its client importable, and its **`/health`** endpoint
  reachable (probing the base URL would 404 on the root route — reported as a
  false warning — so the public `/health` is used, returning `{status,
  version}`; 401/403 = auth rejected, connection error = unreachable).
  Instrument pings are
  **skipped while a run is active** so they never contend with the orchestrator
  for the bus; the registry bearer token is sent in the probe header but never
  echoed into a result. The GUI gets a **Doctor** tab (grouped, colour-coded
  tree + Run button, auto-runs on first show, off the GUI thread); the CLI gets
  `doctor`. Extending it is adding one method — built so new connectors
  (e.g. a future monet HTTP power API) drop in.
- **Tracked `.env.template`** documenting every per-machine environment
  variable (registry `PAINT_REGISTRY_URL`/`PAINT_REGISTRY_TOKEN`/
  `PYCROFLOW_REGISTRY_BUFFER`, monet paths + token, spill port, the
  live-analysis kill switch) — copy to the gitignored `.env` and fill in;
  never commit the copy. The `pycroflow`/`pycroflow-gui` frontends now load
  `.env` at startup themselves (`PycroFlow.envfile.load_env_file`,
  `override=False`, no-op without python-dotenv), so the registry variables
  work on machines without monet's import-time dotenv load. A test pins the
  template against the env vars the code actually reads.

### Changed

- **Bundle (ibidi + WP-LIVE-INT):** the fluidics-monitoring clip indexer now
  builds its registry client through the stack-wide factory
  (`services/registry.registry_client_from_env`) instead of its own env
  parsing — one convention for every PycroFlow registry writer. Tests that
  pinned lab-tunable shipped-config values (the `Ibidi` setup's monet key,
  the `EmulatorCam` camera roster) now assert the mechanism instead of the
  roster, so lab instrument-config edits no longer break CI.

### Fixed

- Fluidics monitoring **live view now actually starts** during a run. The GUI
  read the capture process's live-frame path once, at the moment the run locked
  the tab — but the capture process spawns a hair later, so the path was still
  `None` and the tab stayed on "Preview stopped". The tab now polls a resolver
  each tick, so the live view appears as soon as the stream is up.

### Changed

- Monitoring clips default to a **numbered** `<save_dir>/fluidics_cam[_N]` (first
  free suffix) instead of a fixed `fluidics_cam`, so multiple runs into one
  `save_dir` don't mix — mirroring the acquisition folder's `_N` numbering.

### Added

- Fluidics monitoring: **live view during a run**. Because the capture process
  owns the cameras while recording, it now also publishes its latest composite
  tile to a small file a few times a second; the GUI Webcams tab shows that as a
  live view for the whole acquisition (the editing controls stay locked). On by
  default; disable per rig with `monitoring.live: false`.

### Changed

- Progress bar counts **one round per exchange imager**: an imager's dark-frame
  acquisition is folded into its round instead of being counted as a separate
  round (Exchange-PAINT; the same dark-fold rule applies to any experiment type
  with dark acquisitions). Dark-free protocols are unaffected.
- Monitoring clip filenames now carry the **fluid step range** the exchange
  spans — `run_<id>_round<NNN>_fluid-step<a>-<b>_<UTC>.avi` (was a single
  `step<SSS>`); the registry row gains `protocol_step_end` alongside
  `protocol_step`.

### Added

- Fluidics monitoring: reliable real-webcam capture on Windows. The instrument
  source now selects the OpenCV backend (defaulting to **DirectShow** on
  Windows, since the default MSMF backend commonly opens a UVC webcam but only
  yields black frames), warms up a few frames on open, and logs the backend +
  resolution + whether a first frame arrived. Configurable via `monitoring.
  backend` (`dshow`/`msmf`/`v4l2`/`any`). New `pycroflow-capture --probe`
  scans camera indices × backends and reports which yield a live (non-black)
  frame, to find the right index/backend on a rig. See the runbook's black-
  preview section.
- Fluidics monitoring: clips now land **with the run** and carry their step.
  The `monitoring.output_dir` is optional — when omitted, clips default to
  `<experiment save_dir>/fluidics_cam/` (resolved at run start), so they sit
  beside the run's other outputs; an explicit `output_dir:` still overrides.
  Each clip's filename encodes the fluid run-sequence step the exchange started
  on (`run_<id>_round<NNN>_step<SSS>_<UTC>.avi`), and that `protocol_step` is
  written onto the `fluidics_round` registry row, so a clip maps to the exact
  Run Sequence entry.
- GUI **Webcams tab**: configure the whole monitoring `monitoring:` block
  without leaving the app — an **output-path** field (with Browse; blank = the
  experiment folder) and an editable **camera list** you can **add/remove**
  rows in (role, device index, resolution), plus a live low-fps tiled preview
  (emulator source for an emulated setup, real webcams otherwise; auto-stopped
  while a run owns the cameras). Apply (in-session, rebuilds the controller for
  the next run) and Save (writes the block back to the setup YAML).
- Fluidics monitoring webcams (WP-FLUIDICS-CAM, Phase 1): record one short
  movie per Exchange round of the fluid-exchange leg (the least-observable,
  most failure-prone part of a run — dry reservoir, mis-primed pump, bubble,
  leak). New `PycroFlow.monitoring` package: a camera-capture service
  (`pycroflow-capture`) that runs in its **own OS process** and, driven by the
  fluidics round lifecycle, writes one tiled `.avi` per round to a configured
  pool dir. Two frame sources record identically and differ only in the source:
  `--emulator` (synthetic numpy frames; the default, used by CI) and
  `--instrument` (real UVC/USB webcams via OpenCV, the optional `[monitoring]`
  extra). The clip writer is a wheel-only pure-Python uncompressed-AVI muxer, so
  the emulator path needs no camera and no camera library. Declare a rig's
  cameras with an optional `monitoring:` block in its setup YAML (see the new
  `EmulatorCam` setup and `docs/WP-FLUIDICS-CAM-RUNBOOK.md`); a setup with no
  such block leaves the subsystem inert. **Isolation invariant:** capture runs
  in a separate process behind a bounded, drop-oldest command queue, so a slow,
  saturated, or unplugged camera degrades to a logged gap (a black tile panel)
  and can never stall or perturb acquisition or the fluidics orchestration.
  Each clip's pool URI is best-effort indexed onto the matching
  `fluidics_round` registry record via `monitoring_video_uri` (the optional
  `[registry]` extra; a down/slow/absent registry never blocks the run). The
  Qt GUI auto-records per round when a camera setup is selected. Read-only, no
  actuation. `SignalRegistry` gained a best-effort observer hook and
  `ExperimentService` a symmetric `remove_state_observer`, both used by the
  monitoring controller without otherwise changing orchestration behaviour.

### Changed

- Run Sequence duration estimates are far more accurate. The per-step model
  (`protocols.timing.estimate_entry_duration`, which drives the design-tab ETA,
  the live remaining-time readout, and the `STEP_TIMING` log's `estimate_s`)
  only counted ideal fluid motion / exposure time and so badly underestimated
  every step — a run estimated at ~1 min actually took ~3.5 min. Calibrated
  from `STEP_TIMING` run logs, it now adds the dominant fixed overheads: an
  `inject` adds ~3.45 s (ibidi channel switching, Hamilton pump-valve
  rotations, the concurrently-driven extraction pump — so a 1 µl inject now
  reads ~3 s, not 0.01 s), a `pump_out` adds ~1.6 s, and an `acquire` adds
  ~0.09 s/frame of camera readout beyond exposure plus ~2 s of per-acquisition
  arm/PFS/ZMQ startup (100 frames @ 100 ms now ~21 s, not 10 s). Each overhead
  is overridable per setup via the subsystem `parameters` block
  (`est_inject_overhead` / `est_pumpout_overhead` / `est_frame_overhead` /
  `est_acquire_setup`) once `protocols.timing_analysis` calibrates it. Also
  removed a duplicated `STEP_TIMING_TAG` definition.
- Dropped the spurious 1 µl pump-out + 1 µl re-inject that preceded every
  flush when `vol_remove_before_flush` is 0 (its default). `create_step_pumpout`
  / `create_step_inject` floor volumes at 1 µl, so a 0 pre-removal compiled to a
  token 1 µl pump-out and a 1 µl re-inject per flush — time spent moving no
  meaningful liquid. `create_stepset_flush` now emits a single inject when no
  pre-removal is requested, and the full pump-out → inject → restore sequence
  only when `vol_remove_before_flush > 0`. Any real under-pressure/suction need
  is served by `inject_precreate_underpressure` (full-syringe pull) or a
  non-zero `vol_remove_before_flush`, not the 1 µl artefact. The `exchange_basic`
  regression snapshot was regenerated (10 × 1 µl injects and 10 × 1 µl
  pump-outs removed).
- Unified the imager/reagent injection volumes across experiment types and
  added an optional post-imaging top-up. `fluid.settings.vol_reagent` is now
  the volume dispensed into the sample **before** imaging each round (imager /
  adapter / blocker) for **both** Exchange and SPH-RESI, and the new
  `vol_reagent_post` is an optional volume dispensed **after** each acquisition
  (skipped when unset). The Exchange builder previously (mis)used
  `vol_imager_post` as its pre-imaging volume and ignored `vol_reagent`; it now
  reads `vol_reagent`, **falling back to `vol_imager_post`** so pre-split
  Exchange designs keep working unchanged. `vol_imager_post` is renamed to
  `vol_reagent_post` in the schema/editor. The regression fixture
  `exchange_basic` and the protocol/description tests moved to the new names
  (its snapshot was regenerated: the imager pre-inject is now the full
  `0.9·imager_volume` and a `0.1·imager_volume` post-inject was added). The
  initial-imager Exchange round injects no top-up (that imager is already in
  the sample and need not be a reservoir).

### Added

- The Fluid live schematic now also draws the **standard Hamilton MVP
  rotary-valve** topology (not just the ibidi multiplexer). Each chained valve
  is a hub drawn **on top**, with its reservoirs stacked in one or two short
  columns **below** it (rather than one wide row, to save horizontal space and
  keep every box readable); the hub's tubing drops radially to a per-column
  rail and branches into each box, and the hub notes its selected port. A
  rotary valve selects one port at a time, so the live path (hub → rail →
  box) is lit and a reservoir box goes green only when its whole root→leaf
  path is live (bridge ports that chain to the next valve are drawn
  hub-to-hub, and the root valve sits nearest pump_a). The boxes carry the
  same volume gauges and hover tooltip (which names the valve→port path) as
  the ibidi ports. Backed by
  `SystemService.fluid_topology()` (new `valves` block: per-valve `taps` /
  `bridges` + per-reservoir `(valve, port)` `routes`) and `fluid_state()` (new
  `valves` map of each MVP valve's last-selected position); the MVP `Valve`
  now caches its `valve_pos` in-process like the pump.
- The Fluid schematic now draws a **waste container** (beside the sample)
  with a live/expected fill gauge analogous to the reservoirs. It is the one
  physical waste bottle both pumps dispense into, fed by two legs: pump_out's
  extraction (lit while pump_out pushes ``out``) and, **only when the setup's
  tubing wires it** (``pump_a → flush_waste``), pump_a's flush. The gauge sums
  both sinks and fills bottom-up with the consumed fraction over ``used /
  total`` — the extraction total is derived from the protocol
  (``extractionfactor × volume`` summed) and accrues live as the run runs;
  flush volume accrues when ``fill_tubings`` flushes (its total backfilled
  from what it received). Backed by `SystemService.fluid_waste_labels()` (+ a
  `flush_waste` flag on `fluid_topology()`) and new `waste_totals` /
  `waste_used` tracking on the fluid handler. Previously waste was only a text
  label on the pump.
- The Fluid live view now tracks **per-reservoir volume**: each in-use port
  shows two vertical gauges — a blue "tank" on the left that starts full and
  drains as the reagent is pumped out, and a waste column on the right that
  fills upward as it is consumed — with exact figures (`X used / Y needed
  (Z%)`) in the hover tooltip. The fluid handler accumulates pumped volume per
  reservoir as inject steps run (`reservoir_used`) and derives the plan from
  the assigned protocol (`reservoir_totals`);
  `SystemService.fluid_reservoir_labels()` exposes both, read cache-only so the
  schematic stays live during a run without serial I/O. The main window also
  opens wide enough (1280×820) to show the wiring schematic without resizing.
- The Run Sequence progress readout now names the **current action** in plain
  language instead of the raw `$type`: e.g. `inject Imager 1`, `acquire EGFR`,
  `extract`, `wait`, `sync` (reservoir names come from the loaded design; a
  bare Run Sequence falls back to `reservoir <id>`). This joins the existing
  `Round k/N: <round name>` prefix (round names are the acquire steps' labels,
  e.g. `R1` / `EGFR barcode (pre)` / `A1 RESI round 2`), so the status line now
  reads e.g. `Round 2/5: EGFR   fluid 7/20 (inject Imager 1)   img 2/5 (acquire
  EGFR)`. Backed by `protocols.describe.action_label`.
- Experiment Design tab now previews **what a design will do**: the compiled
  sequence of events (e.g. "Pump 101 µl of Imager 1 into the sample → Acquire
  30000 frames → Pump 501 µl of Buffer …") and the **total reagent volumes**
  required (per reservoir + grand total, plus total waste — which counts the
  extraction pump's simultaneous `extractionfactor × volume` withdrawal on
  every inject, not just standalone pump-outs), in a foldable "Sequence &
  volumes" panel. The total reagent volume also rides alongside the
  live duration estimate. Backed by pure helpers `protocols.describe`
  (`describe_protocol`) and `protocols.timing` (`estimate_volumes` /
  `format_volume`), both read from the compiled Run Sequence so they work for
  every experiment type.
- Hover tooltips on the Experiment Design parameters explaining what each does
  (volumes, velocities, `extractionfactor`, wash buffers, imagers, laser
  power, …). The schema-driven form now shows the tooltip on the parameter
  **label**, not just the input, so hovering the name answers "what is this?".
- The fluid schematic now shows each reservoir's **name** (from the design) on
  its port and **dims reservoirs the loaded design does not use**, so it is
  clear at a glance which reservoirs are in play. Backed by
  `SystemService.fluid_reservoir_labels()`.

- Live fluid-wiring schematic in the GUI **Fluid** tab: a custom-painted panel
  that draws the ibidi multiplexer's 24 ports on their physical 6×4 grid
  (numbered left-to-right, bottom-to-top: port 1 lower-left wired to pump_a,
  port 7 above port 1), the meandered manifold tubing traced as edges from
  each reservoir's `valve_pos`, and pump_a / sample / pump_out.
  It overlays live state — open/closed channels, the energised flow path, each
  pump's valve position (IN → multiplexer / OUT → sample) and syringe fill —
  polling cached driver attributes (`multiplexer.channel_states`,
  `pump.valve_pos` / `target_volume`) every 300 ms, so it issues no serial
  traffic and stays live during a run. Hovering a port (or picking a reservoir
  in the manual "Set valves" dropdown) highlights that reservoir's full

- Live fluid-wiring schematic in the GUI **Fluid** tab: a custom-painted panel
  that draws the ibidi multiplexer's 24 ports on their physical 6×4 grid
  (numbered left-to-right, bottom-to-top: port 1 lower-left wired to pump_a,
  port 7 above port 1), the meandered manifold tubing traced as edges from
  each reservoir's `valve_pos`, and pump_a / sample / pump_out.
  It overlays live state — open/closed channels, the energised flow path, each
  pump's valve position (IN → multiplexer / OUT → sample) and syringe fill —
  polling cached driver attributes (`multiplexer.channel_states`,
  `pump.valve_pos` / `target_volume`) every 300 ms, so it issues no serial
  traffic and stays live during a run. Hovering a port (or picking a reservoir
  in the manual "Set valves" dropdown) highlights that reservoir's full
  expected path to the pump, so the intended route can be compared against the
  live open-valve path at a glance. Clicking a port toggles that ibidi
  channel open/closed and clicking a pump flips its syringe valve (in ↔ out)
  — both raw manual overrides that ignore reservoir routing, backed by
  `SystemService.toggle_multiplexer_channel()` / `toggle_pump_valve()`, run
  off the GUI thread and blocked while the orchestrator holds the run lock.
  The port-1→pump_a feed is drawn out to the left of the grid and over its
  top so it no longer crosses the other reservoir ports. Backed by new
  frontend-agnostic `SystemService.fluid_topology()` (incl. per-reservoir
  `routes`) / `fluid_state()`. Optional
  `fluid.multiplexer.grid_cols` / `pump_channel` keys tune the drawn geometry
  (default 6 / port 1). Removed a stale duplicate of the Fluid tab's
  `_refresh_reservoirs` / `_update_route_hint` while wiring this in.
### Added

- **WP-LIVE-INT — live analysis on the orchestrated product path.** A normal
  `pycroflow`/`pycroflow-gui` run now gets the WP-4 live pipeline without any
  standalone launcher: `ExperimentService` owns a `LiveRunCoordinator`
  (`services/live_run.py`) that lazily builds the `LiveAnalysisService` at run
  start, mints the ULID run_id of record, runs one `run_fov` per imaging
  `acquire` step, and tears down (with the C21 end-of-run laser interlock) on
  finish/abort. Frames come from the production acquisition via a new
  `FrameTap` (`live_analysis/frame_tap.py`): `ImagingSystem.record_movie`
  brackets each FOV and `image_process_fn` tees every frame into an
  `ImageQueueFrameSource` (non-blocking; the hot path only pays a queue put).
  Enabled when the setup's imaging config carries a picasso `camera_info`
  block (tunables via a `live_analysis` block); `PYCROFLOW_LIVE_ANALYSIS=0`
  is the kill switch. The `EmulatedImagingSystem` synthesizes frames through
  the same tap, so the Emulator setup exercises the whole path.
- **"Live" tab in the main GUI**: the WP-GUI `LiveShell` is mounted in
  `PycroFlowMainWindow`, passive until a run starts, auto-connected to the
  run's live service and unsubscribed after. Its sidebar **Early-abort** ends
  only the CURRENT FOV's acquisition (frames so far stay saved, honest
  partial-coverage record, immediate T3 interlock) and the protocol continues
  — distinct from the orchestrator Abort in the Run Sequence tab.
- **Step-parameter box now follows every selection** (fix): it refreshes when
  jumping via the "Go to" dropdown (the list signals are blocked there, so it
  is updated explicitly, anchored on the round's imaging step) and when
  clicking a row that is already current in another list (wired to
  `itemClicked`, which fires regardless of whether the row changed —
  `currentRowChanged` did not). The handler was split so the box can update
  without re-triggering the cross-list concurrent-step highlight.
- **"Go to" selector lands on the imager injection** (fix): selecting "Round N"
  now centres the fluid list on that round's imager INJECTION (and img on its
  imaging prep), not the previous round's trailing wash — the targets are
  resolved from the per-round signal tags, so a pre-loaded initial-imager
  round 1 correctly stays at the run start. Imaging-timing audit: the exchange
  builder is correct (every non-dark acquire has its imager freshly injected
  or pre-loaded; every dark check follows a wash).
- **Exchange design validation**: `initial_imager` may no longer also appear in
  `imagers` — it is the imager ALREADY in the sample (imaged first, injection
  skipped), so listing it as an exchange round too would image it twice. The
  design now fails validation with a clear message instead of silently
  double-imaging.
- **Run Sequence "Go to" major-step selector**: a dropdown next to "Center on
  current step" lists the run's rounds ("Start of run", "Round 1: <imager>",
  …); selecting one centres all three subsystem lists on that round's first
  step. Rebuilt per protocol, disabled when a bare sequence has no rounds.
- **The Overview now shows frames during orchestrated runs** — the missing
  half of the Live tab. A shared `ThumbnailStreamer`
  (`live_analysis/thumbnails.py`) feeds the Overview from a latest-frame
  provider (change-detect, downsample, detection-box overlay with the live
  localize params); the run coordinator drives it from the frame tap's new
  `latest_frame` display tap (independent of the pipeline backlog), and the
  MM preview now uses the same streamer instead of its own pusher. Before
  this, an orchestrated run reached `fov_started` but left the Overview/Zoom
  canvas empty (only the preview and the launchers pushed thumbnails).
  Tunable via `live_analysis: {thumbnail_max_px, thumbnail_boxes,
  thumbnail_interval_s}`.
- **The Live tab visibly connects to orchestrated runs**: the seam's update
  hub replays its last `state` to late subscribers, so the tab shows
  `experiment_started` the moment a run connects instead of sitting on
  "idle" through the first (often minutes-long) fluid phase — which read as
  "not connected" on the rig; and a status line next to the preview toggle
  now says "watching run <id>" or "live analysis off for this run (check
  camera_info / the log)", so a silently-disabled run is visible at a
  glance.
- **Auto contrast is latchable** (MM-style autostretch): the Overview's Auto
  button is now a toggle — latched, every incoming frame is re-stretched
  with the current ignore-% clip; manually editing black/white takes back
  control and unlatches it. A single click still applies once.
- **The preview toggle now drives MM's Live mode**: "Start MM preview" turns
  Micro-Manager's Live view on when it isn't running (re-ensured on
  param-change re-attach), and the preview's end switches it off again ONLY
  if the preview started it — an operator-started Live view is never yanked.
  Best-effort: an unreachable MM logs a warning and the preview waits for
  frames as before.
- **Box-overlay detection fixed (uint16 wraparound)**: `identify_boxes` fed
  raw uint16 camera frames straight into picasso's numba gradient kernel,
  whose unsigned arithmetic wraps around — background pixels got
  astronomical "net gradients", flooding the overlay with boxes that ignored
  the Min. Net Gradient threshold entirely (and drowned the real spots).
  The frame is now cast to float32 first, exactly as picasso's own
  `identify_in_frame` does ("otherwise numba goes crazy"); a regression test
  pins that raising the threshold reduces detections and an absurd one finds
  nothing. Affected every box pusher (preview, --demo, --live).
- **Review fixes (third adversarial pass) + per-frame boxes**: the Overview
  treats boxes as PER-FRAME data — a thumbnail without boxes clears the
  overlay instead of leaving a previous frame's detections drawn over the
  new image; `ImagingSystem.position_count()` is cached per run (one MM
  query instead of a ZMQ round-trip per protocol step in the STEP_TIMING
  logger); a manually launched `pycroflow-capture` now loads `.env` (clip
  indexing was a silent no-op when the registry URL lived only there);
  Auto/ignore-% re-renders once per change instead of up to three times;
  per-FOV registry records carry the acquisition name (so multi-position
  `_pos<N>` chains are distinguishable); the preview's detection params have
  ONE source (`localize_params`) and a mid-preview sidebar change restarts
  the segment so metrics and boxes agree; the `.env.template` coverage test
  now scans the package for wired env-var literals (list-free).
- **Multi-position acquisition reactivated** (`use_positions`): the dormant
  MM-position-list loop in `ImagingSystem` is reachable again — a new
  checkbox in the Experiment Design (img settings) threads through to the
  imaging config; each acquire step then visits every saved MM position
  (PFS re-engaged) and records one movie per position into its own
  `*_pos<N>` dataset folder, all positions before the round's fluid-exchange
  signal. Live analysis records one FOV chain per position automatically.
  Duration estimates and progress are position-aware: the within-step bar
  spans all positions ("frames · pos i/N"), the run ETA/remaining multiply
  imaging steps by `ImagingSystem.position_count()` (refreshed at run start,
  when MM's list is knowable), STEP_TIMING estimates match, and the design
  tab's ETA flags "× MM positions" (the count lives in MM at design time).
  Needs the light on-rig check: the position loop predates the
  pycromanager-1.0 migration.
- **Sidebar Core controls now steer the preview's box overlay**: the box-size
  / min-net-gradient spinboxes (whose `params_changed` signal previously had
  no consumer — the drawn boxes ignored the entered values) are wired to the
  preview session: seeded at preview start, applied to the next thumbnail
  immediately, and folded into the next pipeline segment's fit parameters.
- **Auto-contrast "ignore %" reference** (MM-style): the Overview's Auto
  button now clips a configurable fraction of darkest/brightest pixels
  (spinbox next to Auto, default 0.1 %, 0 % = true min/max) instead of the
  hardcoded 1/99 percentiles — hot pixels no longer crush the stretch.
- **Preview box overlay**: the MM preview now pushes picasso-style detection
  boxes with each thumbnail (same `identify` step and localize parameters the
  pipeline uses, run on the full frame and scaled onto the downsampled
  thumbnail; toggle off via `live_analysis: {preview_boxes: false}`). The
  identify-for-overlay step is one shared helper (`live_analysis/boxes.py`)
  used by the demo/live launchers and the preview — the Overview's "boxes"
  checkbox now works in all three.
- **Preview review fixes** (adversarial review of the preview commit):
  stopping a preview never blocks the GUI thread (abort is requested first;
  the peek poller's join runs on a background thread); the sidebar
  **Early-abort now ends the preview** — reflected on the toggle — instead of
  silently restarting the segment with reset metrics; emulated preview
  segments are paced (`preview_mock_delay_s`, default 0.05 s) so they no
  longer pin the CPU; thumbnails skip unchanged frames and are downsampled to
  ~512 px (`preview_thumbnail_max_px`) with the scale corrected, instead of
  re-pushing full 8 MB frames twice a second; `latest_frame` is declared on
  the `FrameSource` ABC; the `camera_info`/`live_analysis` readers and the
  options→`FovConfig` plumbing live in one shared `services/imaging_config.py`
  (used by the orchestrated and preview paths); every thumbnail pusher
  (demo/live launchers + preview) shares one `client_seam.push_thumbnail`;
  the `SOURCE_INSTANCE` factory kind became an explicit
  `FovConfig.source_instance` field; docstring gaps closed.
- **MM live-preview mode in the Live tab**: a "Start MM preview" toggle
  (`gui/tabs/live_tab.py` hosting the shell) watches Micro-Manager's own Live
  view through the live pipeline with NO protocol running —
  `services/live_preview.py` drives WP-4's non-destructive
  `RamPeekFrameSource` (now accepting the setup's `camera_info` so the peeked
  stream localizes) and pushes thumbnails to the shell's Overview from the
  source's new `latest_frame` tap. Read-only by design: no registry records,
  no laser interlock, lossy (view-only). On emulated setups the preview loops
  synthetic `MockFrameSource` segments, so it demos and tests with no
  instrument. A starting run stops any preview and disables the toggle (the
  run owns the camera); tunables `preview_poll_s`/`preview_port` ride the
  `live_analysis` config block.
- **Registry auto-connect**: a shared from-env client factory
  (`services/registry.py`, `PAINT_REGISTRY_URL` / `PAINT_REGISTRY_TOKEN` /
  `PYCROFLOW_REGISTRY_BUFFER` → WP-3 `BufferedRegistryClient`; unset = quietly
  disabled) now feeds the live service in production, and each run writes an
  **experiment-level record** (`build_experiment_payload` /
  `post_experiment_record`) that the per-FOV `acquisition_run` rows link to
  via `experiment_id`.

### Fixed

- `post_fov_record` now pre-mints row ids client-side, so the
  acquisition→fov→analysis→metrics FK chain works with the fire-and-forget
  `BufferedRegistryClient` (whose writes return an acknowledgement, not the
  row — chaining on the response id raised `KeyError` in production) and
  dedups exactly on at-least-once replay.
- `LiveAnalysisService.run_fov` records an early-abort honestly even when the
  frame source ends (sentinel) before the per-batch abort check runs again —
  previously such a FOV could be reported clean.
- **Review fixes (adversarial review of WP-LIVE-INT):**
  - The frame tap's live backlog is now **soft-bounded**
    (`live_analysis.max_pending_frames`, default 256): when the pipeline lags
    that far, frames are dropped from the live stream (counted, logged
    loudly) instead of accumulating raw frames in RAM without bound (OOM risk
    on long FOVs; the raw movie on disk is unaffected).
  - **No more blocking joins on hot threads:** FOVs are queued to a single
    per-run consumer thread (the acquisition thread only enqueues — the
    previous design joined the prior FOV's worker for up to 60 s inside
    `record_movie`), and `stop_run` hands joins/interlock/registry-close to a
    background teardown thread so the Abort button / `closeEvent` (GUI
    thread) never freeze on a draining pipeline (`wait_idle()` for tests).
  - **Abort requests are generation-counted**: `clear_abort(generation=...)`
    re-arms exactly the requests a finished FOV consumed, so an early-abort
    landing between FOVs is served to the next FOV instead of being silently
    lost; acquisition-side delivery is gated the same way (one request ends
    at most one MDA).
  - `record_movie` initialises `viewer` before the acquisition block — with
    `show_display: false` it previously raised `UnboundLocalError` after
    every movie (pre-existing).
  - The **C15 archive step is wired** on the orchestrated path:
    `record_movie` captures the finished dataset's on-disk path and, when the
    setup configures `live_analysis.archive_dir`, the per-FOV pipeline moves
    the raw movie; unset, the gap is logged once per run (no longer silent)
    and the record carries `raw_data_path`.
  - One `config['camera_info']` / `config['live_analysis']` spelling for real
    and emulated imaging systems (the `live_camera_info` attribute variant is
    gone); emulators feed the tap via the shared `FrameTap.feed_frames`
    bracketing helper instead of re-implementing the protocol; the
    record-surfacing triad is a single `surface_record` helper used by both
    the per-FOV and experiment-level posts.
- **Python baseline raised 3.10 → 3.11** (`requires-python`, black `target-version`,
  classifier, CI matrices); `picassosr` pin moved from the B7 git-pin bridge to
  `>=0.12.0a3` (picasso 0.12 line, requires 3.11) — C46.

## [0.2.0] - 2026-09-30

First deployable release of the live-analysis slice (C40 "release when useful").
The WP-4 `LiveAnalysisService` + WP-GUI operator frontend + the pycromanager-1.0
migration were validated together on the instrument — **Gate 2 passed all 7
checks on the acq PC** (frames 2000/2000, real NeNA, T3 interlock on all paths,
numpy-2 + pycromanager-1.0.2 + picasso coexist, archive). Depends on the B7
picasso git-pin (until picassosr 0.11.3 hits PyPI) and `monet@v0.4.2` /
`picasso-registry@v0.1.0` (neither on PyPI).

### Added

- **Gate-2 on-instrument integration harness** (`PycroFlow/perf/gate2_harness.py`):
  a single-command, non-interactive harness with `--mode emulator` (hermetic) /
  `--mode instrument` (real MDA + monet interlock) that writes a JSON verdict over
  7 checks (keep-up · no-silent-subsample · live-metrics · registry · T3 interlock
  · pycromanager-1.0 · archive). Full camera_info (`--baseline/--sensitivity/
  --gain/--qe`) + tunable `--min-net-gradient/--box-size`. **Passed on the acq PC
  2026-09-30.**
- **Shared `AcquisitionDriver`** (`live_analysis/acquisition_driver.py`): drives a
  real pycromanager MDA feeding the live pipeline via `image_process_fn` → queue;
  shared by the Gate-2 harness and the GUI `--live` mode.
- **WP-GUI: V0.8 look & feel** (`gui/live/theme.py`) — `setStyle("Fusion")` + the
  V0.8 dark/gold stylesheet, applied app-wide + on the shell root.
- **WP-GUI: `--demo` and `--live` launchers** (`python -m PycroFlow.gui.live`):
  `--demo` animates every panel via a real service + `MockFrameSource` (no
  instrument); `--live` runs a GUI-attached real acquisition (the Gate-2 clean-FOV
  path). Both feed the Overview and draw **optional picasso-style localization
  boxes** (`identify_in_image`, toggle checkbox).
- **WP-GUI: explicit "inert" marking** (`gui/live/inert.py`) — planned/not-yet-
  wired controls are dimmed+dashed+italic with a tooltip and an `inert` property;
  a pinned test forces un-flagging when a control is wired.

### Fixed

- **Live NeNA silently always `None`** — `RunningMetrics` passed `None` as picasso
  `info` to `nena()` and swallowed the error; now wires `camera_info` → `info`.
- **Gate-2 instrument: `frames_localized=0`** — the frame source handed picasso
  only `Pixelsize`; the fit needs the full photon-conversion keys
  (Baseline/Sensitivity/Gain/Qe). Fixed; interlock-path FOVs also switched to the
  driver-fed image queue (were on tiff-tail → hung).

### Added

- **`IlluminationSystem.all_off()` — public T3 fail-safe primitive**
  (`PycroFlow/illumination.py`): runs the lazy monet init (`_ensure_monet`)
  first, then disables **every** laser in `instrument.lasers` fail-safe
  (one laser failing still disables the rest) and closes the shutter, returning
  a `{disabled, failed, shutter_closed, errors}` report and never raising. The
  T3 laser interlock (`live_analysis/laser_interlock.py`) now **prefers this
  public method** over reaching into `.instrument` directly — the direct reach
  bypassed the lazy build and `AttributeError`'d on the first real acquisition
  (laser never disabled; interlock reported "all paths unsafe"). It falls back
  to the duck-typed `.instrument`/`set_laser_enabled` surface only for pure stub
  fakes. Gate-2 harness laser-enable now uses the public API + a `--laser` CLI
  arg (skips with a warning if omitted) instead of `illu.instrument.curr_laser`.

- **WP-GUI — composable operator frontend** (`PycroFlow.gui.live`): the
  V0.8-modelled operator UI rebuilt as a **composable shell** (C31 layout + C32
  shell + A13/C23 thin client) over WP-4's live-analysis seam. A **thin
  subscribing client** (`LiveClientBridge`) turns
  `live_analysis.client_seam.LiveUpdate`s into Qt signals and holds the
  early-abort control call — the single transport-swap point, shaped so a
  WebSocket/SSE+REST client is a later drop-in (no remote transport built now).
  The shell mounts per-module **contributions** discovered via a declared panel
  registry (`contribution.py`); the first contributor is the **operator module**
  (four tab groups: Setup · Live QC · Analysis · Assistant) plus the fixed
  **QC-at-a-glance sidebar** (~15 colour-coded metrics + advisor traffic-light +
  core controls) and the always-visible **Overview/Zoom** panel. **Multi-client
  capable**: several shells subscribe to one service hub independently. Advisor
  findings are consumed behind a **local adapter/Protocol** (`advisor.py`, fed by
  a `MockAdvisor` in tests) so the GUI does not hard-depend on picasso-workflow's
  `qc_advisor` — a marked TODO wires the real findings type via
  `FindingsAdapter.wrap` when WP-ADVISOR lands. Run standalone with
  `python -m PycroFlow.gui.live`. Fully **mock-stream testable**
  (`tests/test_live_gui.py`); headless-importable (offscreen Qt), no WP-4 core
  files modified.

### Changed

- **pycromanager 0.29 → 1.0 acquisition-code migration (WP-PYCRO-1.0, B8 /
  Gate-2; decision C41).** Completes the code-side migration that the C41 pin
  bump (`[hardware]` `pycromanager>=1.0,<2`) deferred. The acquisition API
  PycroFlow uses is largely stable across 0.29→1.0 **when running against the
  Micro-Manager Java backend** (MM 2.0 GUI + ZMQ bridge, which is PycroFlow's
  mode): the `Acquisition(...)` factory dispatches `show_display`,
  `image_process_fn`, `pre_hardware_hook_fn`, and the `image_process_fn(img,
  meta, event_queue)` / `event_queue.put(None)` abort contract through to the
  Java backend unchanged, and `get_dataset()` / `get_viewer()` remain. The one
  breaking change is the **`Dataset` relocation** — in 1.0 the NDTiff reader is
  `from ndstorage import Dataset`, no longer `from pycromanager import Dataset`;
  the WP-1 reader (`perf/reader_process.py`) already resolves `ndstorage →
  ndtiff → pycromanager` in turn, so it needed no change. WP-4's frame sources
  (`live_analysis/frame_source.py`) read via picasso `TiffMultiMap` (tail, the
  authoritative path) and `Core.get_last_tagged_image` (RAM peek) — neither
  touches the relocated `Dataset`, so both are unaffected. **Minimum
  Micro-Manager: a Micro-Manager 2.0 nightly build contemporaneous with (or
  newer than) pycromanager 1.0.0 (released 2024-08-28)** — the Python ZMQ
  client and the Java server bundled in the MM nightly share a version
  handshake, so an older MM nightly raises a version-mismatch. Verified
  statically/headlessly in-container against the real pycromanager 1.0.2; real
  MDA + numpy-2/acquisition ABI coexistence are on the on-instrument Gate-2
  checklist (this repo cannot run Micro-Manager).
- **PycroFlow is now a picasso consumer** (WP-4 live localization). Added base
  dependencies: `picassosr` (temporarily **pinned to a git commit** carrying
  `localize_frames`, PR#705 — a TEMP bridge until picassosr 0.11.3 hits PyPI,
  then revert to `picassosr>=0.11.3`; tracked as planning Open-Decisions **B7**;
  this is the one flagged non-wheel git-URL dependency), `picasso-registry` (the
  per-FOV record sink client), and `python-ulid` (sortable `run_id`, matching the
  registry's ULID convention).
- **Stack-wide dependency harmonization (decision C41, picasso is the anchor).**
  Adopted picasso 0.11.3's shared-lib ranges. Base: `numpy>=1.24,<2` →
  `numpy>=2.2.6,<3` (no longer capped for pycromanager — the `[hardware]` stack
  is bumped to numpy-2-compatible pycromanager 1.0), `pandas>=2.3` →
  `pandas>=2.3.3,<3`, `pyyaml>=6.0` → `pyyaml>=6.0.3,<7`. `[hardware]`:
  `matplotlib>=3.10` → `matplotlib>=3.10.7,<4`. `[gui]`: `PyQt6` →
  `PyQt6>=6.10.2,<7`.
- **`[hardware]`: `pycromanager==0.29.5` → `pycromanager>=1.0,<2`** (numpy-2
  harmonization, C41). This is a MAJOR bump: the acquisition-code migration,
  Micro-Manager compatibility, and on-instrument validation are tracked as **B8
  / Gate-2** and are **not** done here (the acquisition code is not exercised in
  dev/CI). Dropped the explicit `ndtiff==2.2.1` pin — pycromanager 1.0 pulls its
  NDTiff reader (`ndstorage`) transitively, and the WP-1 reader already resolves
  `ndstorage` → `ndtiff` → `pycromanager` in turn.

### Fixed

- **`perf.InstrumentBackend.start()` validates `data_dir` before connecting to
  the MM Core** (WP-PYCRO-1.0). Previously it opened the Core connection first
  and only then checked `data_dir`, so the "refuse to write raw NDTiff into the
  repo" guard depended on Core being a fast-returning mock. With real
  pycromanager 1.0 installed, the connect blocks/times out before the guard
  runs. The guard now fails fast and deterministically regardless of backend.
- **WP-4 NeNA oracle now a real check** (numpy 2 unmasked it). `postprocess.nena`
  reads `Pixelsize` from its `info` argument, so passing `None` raises
  `ValueError: info must be a dict or a list of dicts`. The live
  `RunningMetrics` NeNA path was calling `nena(locs, None)` and swallowing that
  error → silently returning `None`; the T2 oracle then passed vacuously (both
  live and batch NeNA were `None`). `RunningMetrics` now carries the picasso
  `info` (`set_info`, wired from the frame source's `camera_info()` in
  `LiveAnalysisService`) and hands it to every `nena` call, so live NeNA is a
  genuine value; the oracle asserts live NeNA == batch NeNA over the same frames.
- **WP-4 adversarial-review fixes.**
  - *Acquisition integrity (no silent frame-loss):* `run_fov` now reconciles
    frames-read (emitted by the source) against frames-localized (folded into the
    metrics). A clean finish that dropped frames is logged loudly (not a bare
    `assert` stripped under `-O`); abort/error records the TRUE localized count
    plus an explicit `partial`/`aborted`/`errored` coverage block on the FOV
    record (acquisition status `live_localized_partial`, analysis status
    `aborted`/`errored`), so partial coverage is honest, never silent.
  - *NeNA docs corrected:* `nena`'s value is independent of `info` (info only
    prevents a raise on `None`); NeNA is over the full accumulated locs table.
    The oracle now runs the real throttled/incremental path and checks it equals
    an independent single-shot batch NeNA.
  - *Backpressure claim corrected:* the queue bound is enforced by
    `queue.Queue(maxsize)`, not a decorative bare `assert`; `stats()` now carries
    a real accounting check (`submitted == completed + queued + in-flight`, plus
    `unfinished`/`timed_out`).
  - *Drain-thread leak fixed:* the drain/feeder loops exit on the stop flag
    regardless of completion, so a hung/slow worker can't spin them forever;
    `drain_and_stop` always stops and joins, flagging `timed_out` with the
    leaked count. Shared counters are lock-guarded so `stats()` doesn't tear.
  - *Interlock safety:* an interlock that addressed zero lasers (empty/missing
    `lasers` mapping, no `curr_laser`) no longer reports `safe=True` — "safe"
    requires at least one laser actually disabled; the reason is recorded.
  - *Archive stale-dest wedge fixed:* copy to a per-process temp dest, verify it,
    then atomic-`os.replace` into place (clearing any stale partial), so a prior
    failed run can't wedge the checksum permanently.

- Versioning now derives from the git tag via `setuptools-scm` (writes
  `PycroFlow/_version.py`); the manual `version` string in `pyproject.toml`
  is gone. `PycroFlow.__version__` reads the generated module with a fallback.
- Consolidated lint config into `pyproject.toml`: added `[tool.black]`
  (line-length 79, `target-version = ["py310"]`) and `[tool.flake8]`
  (`extend-ignore = E203,E501,W503` — Black owns line length), replacing the
  standalone `.flake8`.
- CI runner strategy (S0A-3): required checks now run on GitHub-hosted runners.
  Split the old combined `tests.yml` into hosted `lint.yml` + hosted
  `unit-tests-hosted.yml` (both trigger on push/PR to `master`/`develop`), and
  demoted the Windows unit tier to `run-unittests-windows.yml` triggered by
  `workflow_dispatch` only so a runner-less self-hosted/Windows check can't
  block merges. Branch protection should list only the hosted checks as
  required.

### Fixed

- Manual "Pump move" in the Fluid tab now honours a `dispense_dir` of `out`
  even when a dispense reservoir is set. Routing to a reservoir (via
  `_set_valves`) also drives pump_a's valve to its input side ("in"), so a
  `dispense_res` supplied alongside `dispense_dir='out'` silently clobbered the
  requested `out` back to `in` — most visible on the ibidi setup, where the
  pump valve *is* one of the reservoir's routed valves (`valve_pos: {..., 1:
  in}`). `_pump` now applies `pickup_res` / `dispense_res` only when the
  matching direction is the input (reservoir) side, ignoring (and logging) the
  reservoir otherwise. All existing callers already pair a reservoir with an
  `in` direction, so their behaviour is unchanged.
- `fill_tubings` (and `fill_tubings_reverse` / cleaning) no longer raise
  `KeyError: "Cannot find any tubing configuation entry leading from R… to a
  valve"` on the ibidi MultiFlOW setup. The multiplexer is not part of the
  tubing graph, so reservoirs daisy-chain toward the pump (`R2 → R1 → pump_a`)
  rather than each tubing directly to a valve. `TubingConfig.
  get_reservoir_to_closest_valve` now falls back to the reservoir's own
  outgoing segment into the next reservoir junction — the dead leg to prime —
  when no valve/`pump_a` is directly downstream. A reservoir dead-ending at a
  non-reservoir sink (e.g. `sample`) still raises.
- `numpy`, `pandas`, and `openpyxl` moved from the `[hardware]` extra into the
  base `dependencies` — they are imported at module load by the core,
  hardware-free `fluid/legacy.py` (numpy) and `imaging.py` (pandas DataFrame +
  `to_excel`, which needs openpyxl), so a plain `pip install -e .` previously
  produced a package whose fluid/imaging modules (and their unit tests) could
  not import. This unblocks the hosted `Unit Tests (hosted)` job, which
  installs only `.[dev,gui]` (no `[hardware]` SDKs). All three are wheel-only,
  so the base install stays wheel-only.
- Exchange builder no longer crashes compiling a design that omits (or
  deselects) the `illu` block: `create_steps_exchange` read the illumination
  settings via `config.get("illu", {}).get("settings")`, which raised
  `AttributeError` when `illu` was present-but-`None`. Now uses
  `(config.get("illu") or {})`, matching the MERPAINT builder.
- `imaging.record_movie` no longer raises `UnboundLocalError` on `viewer` when
  an acquisition runs with `show_display` off — `viewer` is now bound to
  `None` before the acquisition block so the post-acquisition close check is
  safe.
- Reconnecting the Hamilton fluid bus no longer fails with the serial port
  "already occupied". `SerialBus.initialize` now releases any port it already
  holds before opening a new one (and `disconnect` drops the handle), so
  re-applying a changed design — or reconnecting after switching setups — works
  without restarting the GUI. A changed design's reservoirs are also applied
  live on **Translate** (via `update_reservoirs`, no serial reconnect needed).
- Removed a leftover `6 → 7` connector in the ibidi schematic: it came from
  reservoirs 19–23 whose `Ibidi.yaml` routes still listed `6, 7` adjacent (a
  meander-numbering remnant) rather than `6, 12, 7` like the others. The routes
  are reordered to the real tubing path (channel order does not affect
  routing), so the wiring tree is consistent.

### Added

- **WP-4 live analysis** (`PycroFlow/live_analysis/`): the first end-to-end
  slice — acquire one FOV → live-localize (no drift) → metrics to the Quality
  tab → one record to `picasso-registry`. A frontend-agnostic, headless
  `LiveAnalysisService` owns the acquisition + a `frames → locs` pipeline and
  pushes state over a thin client seam (`client_seam.py`: an update channel +
  early-abort control call; in-process Qt signals today, shaped so a
  WebSocket/SSE + REST client is a later drop-in). It never blocks acquisition:
  a **frame-source abstraction** (`frame_source.py`) reads frames — default
  `TiffTailFrameSource` (lossless, reuses WP-1's picasso `TiffMultiMap` reader,
  designed to run in a separate OS process; handles MM's ~4 GB `_1/_2` rollover
  via natural sort and per-`_Pos<N>` batching so a batch never spans two
  positions), plus a lossy `RamPeekFrameSource` (pycromanager
  `Core.get_last_tagged_image`, live-view only) and a hermetic `MockFrameSource`.
  A **pool of worker processes** (`compute_backend.py` / `worker.py`) runs
  picasso `localize_frames` off a **bounded queue**; when it can't keep pace it
  **lags** in contiguous batches (never subsamples the authoritative stream) —
  the runtime backpressure invariant (queue never exceeds its bound) is asserted
  in production code. Running metrics (`metrics.py`): NeNA, localizations/frame,
  background (no live drift correction). A ULID `run_id` is minted at experiment
  start (`run_id.py`) and tags every FOV/record. The compute backend + movie
  write-target are pluggable: `local-subprocess` reading local disk **ships now**
  (default); `remote-worker` (a LAN GPU node reading the pool folder) is a
  **stub** behind the same interface, gated on decision **B5** (register C33
  topology) so the switch is config, not a rewrite.
- **WP-4 laser fail-safe interlock** (`live_analysis/laser_interlock.py`, T3 /
  decision C21): the early-abort path AND any error/crash exit go through a
  `try/finally` interlock that disables every laser (monet's per-laser `enabled`
  setter, via `IlluminationSystem`) and closes the shutter, with automation
  defaulting `lasers_off_finally` ON. Fail-safe (one laser failing still disables
  the rest and closes the shutter) and never blocks/raises into acquisition.
- **WP-4 archive step** (`live_analysis/archive.py`): on the fallback path the
  raw movie is MOVED local → network-drive archive after the live read, with a
  verified sha256 checksum; the local copy is deleted ONLY after the archived
  copy is confirmed. Skipped when acquiring straight to the pool. Only
  localizations ever go to the cluster — the movie is never shipped there.
- **WP-4 Quality tab** (`PycroFlow/gui/tabs/quality_tab.py`): the first client
  over the streaming seam — live metrics (NeNA/locs-per-frame/background), a
  NeNA trend, live pipeline lag (bounded-queue depth), a thumbnail slot, and an
  early-abort button issuing the service's control call. Minimal (the full V0.8
  UI is WP-GUI); Qt is lazy-imported and runs headless.
- **WP-1 live-reader performance harness** (`PycroFlow/perf/`): a
  non-interactive, config-driven harness that benchmarks acquisition at the
  target frame rate with and without a concurrent incremental NDTiff reader,
  sweeping live-evaluation batch sizes and recording circular-buffer occupancy
  (time series + peak), dropped-frame count, and write throughput. Two frame
  sources selectable by flag — `--emulator` (pure-stdlib producer/consumer
  simulation, the CI dry run) and `--instrument` (real pycromanager
  acquisition + NDTiff `Dataset` read) — with identical measurement code. Run
  it via `python -m PycroFlow.perf` / `pycroflow-perf`; each invocation writes
  a timestamped run dir (`run_meta.json` + `metrics.csv` +
  `buffer_timeseries.csv`, schema pinned by `PycroFlow/perf/schema.py`). The
  circular buffer is configured in **MB** (matching Micro-Manager's sequence
  buffer). The large raw NDTiff acquisition is written to a separate
  `data_dir` on a data drive (required in instrument mode, never the repo) and
  deleted after each configuration is measured; only the small run dir is
  git-committed.
- **WP-1 separate-process reader** (`PycroFlow/perf/reader_process.py` /
  `pycroflow-perf-reader`): the design-intended live reader runs as a separate
  OS process reading the movie off disk, selectable with `reader_mode:
  process` (default) vs `thread` (`--reader-mode`). Isolates cross-process disk
  I/O contention from the acquisition's GIL / ZMQ bridge — the decisive
  go/no-go test for option (b). By default it reads through **picasso**
  (`picasso.io.TiffMultiMap`), the lab's analysis package and its actual reader
  for Micro-Manager NDTiff / OME-TIFF movies: tifffile builds a per-frame
  byte-offset table by walking the TIFF IFDs once, each frame is a pure
  `seek` + `readinto` from its offset, the multi-file `_NDTiffStack_N.tif` split
  is handled, and a partially-written trailing IFD is dropped — so it reads a
  still-growing file efficiently and safely, and generates exactly the read-load
  a real live analysis would. New frames are picked up by re-opening (a fast
  tifffile IFD scan), throttled to `reader_reopen_interval_s` (default 2 s) and
  only when the files have grown. If picasso is not installed (or fails), it
  falls back to reading via ndtiff's `Dataset` — resolving the class across SDK
  versions (`ndstorage` / `ndtiff` / top-level `pycromanager`) and reading by
  the dataset's own frame-axis name (pycromanager calls it `time`, not `t`),
  opening once and re-opening only rarely because re-opening a still-being-
  written NDTiff makes ndtiff rebuild its index by scanning every TIFF IFD
  (O(dataset size)). On stop the harness waits up to 300 s (was 60 s) for the
  reader's final flush, which on slow / network storage re-scans the whole movie
  and can take a minute or two — so `reader_frames_read` is not cut short. The
  harness now writes results **incrementally
  after every configuration** (append `metrics.csv` / `buffer_timeseries.csv`,
  refresh `run_meta.json` with `status` / `completed_configs` / `errors`), so a
  later acquisition failure never discards earlier results. The raw NDTiff for
  each configuration is now freed (and the separate reader torn down)
  immediately after that acquisition via `try`/`finally` — so a *failed*
  acquisition can no longer leak tens of GB and break the next config on a
  small local data drive — and `data_dir` defaults to a local path (local disk
  avoids the over-the-network write penalty; peak use stays one acquisition).
  Deletion now closes the NDTiff `Dataset` handle first and verifies the files
  are actually gone (retrying briefly), instead of `rmtree(ignore_errors=True)`
  which silently left memory-mapped NDTiff files on Windows while reporting
  success; a leftover is now reported as a `[wp1] WARNING`. A frame source that
  dies mid-acquisition (e.g. the disk fills) is surfaced as an error that stops
  the sweep and frees its partial data, rather than hanging.
- **WP-1 analysis** (`PycroFlow/perf/analyze_perf.py` / `pycroflow-perf-analyze`):
  ingests one or more run dirs and drafts the live-vs-batch go/no-go against
  documented thresholds, emitting `report.md` + `report.json` (+ optional
  matplotlib plots).
- Docs: `docs/WP-1-RUNBOOK.md` (how to run on the acquisition PC and commit the
  result dir back) and `docs/WP-1-perf-schema.md` (output schema + go/no-go
  thresholds); `results/` for the committed run logs.
- Per-subsystem selection: an `enabled` flag on the fluid / img / illu
  sections of an experiment design lets a subsystem be deselected. The
  builder omits deselected subsystems from the compiled Run Sequence, prunes
  cross-subsystem `wait for signal` entries that targeted a dropped
  subsystem, and raises if nothing is selected; the orchestrator only wires
  hardware for subsystems present in the protocol.
- Shared `.pre-commit-config.yaml` (pre-commit-hooks + Black + flake8 via
  Flake8-pyproject), matching the rest of the DNA-PAINT stack.
- `black --check` and `flake8` lint job in CI.
- Hosted (`ubuntu-latest`) `Unit Tests (hosted)` CI job
  (`unit-tests-hosted.yml`) intended as the required merge gate alongside the
  hosted `Lint` job: installs Qt runtime libs, `pip install -e ".[dev,gui]"`
  (base install stays wheel-only; the hardware stack is mocked), and runs the
  unit suite with `QT_QPA_PLATFORM=offscreen` so the GUI tests run headlessly.
- This changelog.

### Removed

- Legacy `setup.py` shim (`pyproject.toml` is the canonical build config).
- Empty `CHANGELOG.txt` (superseded by this `CHANGELOG.md`).

## [0.1.0]

Initial tagged release. PycroFlow coordinates microscopy image acquisition,
Hamilton fluid handling, and monet illumination control for automated
DNA-PAINT experiments (Exchange-PAINT, MERPAINT, Z-PAINT, SPH-RESI), with a
CLI (`pycroflow`) and a PyQt6 GUI (`pycroflow-gui`) over a shared service layer.
