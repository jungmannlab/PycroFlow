"""
imaging.py

Provides imaging functionality to be used as a system
in orchestration.

imaging config e.g.
flow_acq_config = {
    'save_dir': r'Z://users//grabmayr//microscopy_data',
    'base_name': 'AutomationTest_R2R4',
    'imaging_settings': {
        'frames': 50000,
        't_exp': 100,  # in ms
        'ROI': [512, 512, 512, 512],},
    'mm_parameters': {
        'channel_group': 'Filter turret',
        'filter': '2-G561',
    },
}

imaging protocol e.g.
protocol_imaging = [
    {'$type': 'wait for signal', 'target': 'fluid', 'value': 'round 1 done'},
    {'$type': 'acquire', 'frames': 10000, 't_exp': 100, 'message': 'round_1'},
    {'$type': 'signal', 'value': 'imaging round 1 done'},
]

"""

import os
import re
import threading
import time

# import ic
from datetime import datetime

import pandas as pd

# import logging
from loguru import logger

# pycromanager 1.0 (B8 / Gate-2, decision C41 numpy-2 harmonization).
# Requires a Micro-Manager 2.0 nightly build contemporaneous with (or newer
# than) pycromanager 1.0.0 (2024-08-28): the Python ZMQ client and the Java
# server bundled in the MM nightly share a version handshake, so an older MM
# nightly raises a version-mismatch on connect. PycroFlow runs against the MM
# Java backend (GUI + ZMQ bridge via Core()/Studio()), so the `Acquisition(...)`
# factory routes to JavaBackendAcquisition, which still accepts `show_display`,
# `image_process_fn`, `pre_hardware_hook_fn`, and the
# `image_process_fn(img, meta, event_queue)` / `event_queue.put(None)` abort
# contract used below — all unchanged from 0.29. The only 1.0 break (the
# `Dataset` move to `ndstorage`) doesn't touch this module.
from pycromanager import Acquisition, multi_d_acquisition_events

from PycroFlow.mm_lock import MmCoreLock
from PycroFlow.orchestration import AbstractSystem

# services.mm_core supersedes PyMgrSingleton — Stage 5's in-process Qt GUI
# needs a single shared Core that monet can also see. Use the new accessor
# transparently here so the old singleton stays valid as a fallback.
from PycroFlow.services import mm_core as _mm_core
from PycroFlow.util import (
    ProgressBar,  # PyMgrSingleton kept for back-compat
    PyMgrSingleton,
)

# Nikon PFS statuses that mean focus is lost or unrecoverable. Comparison is
# case-insensitive. If the vendor returns a status not in either set we fall
# back to a substring 'fail' check and emit a WARNING so the new string gets
# noticed.
_PFS_BAD_STATUSES = frozenset(
    s.lower()
    for s in (
        "Failed Focus",
        "Out of Range",
        "Searching",
        "No IR Signal",
        "Defocus",
    )
)
_PFS_OK_STATUSES = frozenset(
    s.lower()
    for s in (
        "Locked in Focus",
        "Within Range",
        "Focusing",
        "Stationary",
    )
)


def _pfs_is_unhealthy(pfs_status):
    """Return True iff ``pfs_status`` indicates focus is lost.

    Replaces the previous ``"failed" in pfs_status.lower()`` substring check
    that misses other bad states. Unknown statuses fall back to the substring
    rule + WARNING so the situation surfaces in logs.
    """
    if not pfs_status:
        return False
    s = pfs_status.lower()
    if s in _PFS_BAD_STATUSES:
        return True
    if s in _PFS_OK_STATUSES:
        return False
    logger.warning(
        "PFS returned an unrecognized status {!r}; falling back to "
        "'fail' substring check. Consider adding it to _PFS_BAD_STATUSES "
        "or _PFS_OK_STATUSES.".format(pfs_status)
    )
    return "fail" in s


# --- results layout: dataset-folder naming + supporting-data routing --------

#: Sub-folder of the run folder that collects non-primary outputs (dark-round
#: and wash-monitor movies, and every PFS log) so the main round movies are
#: easy to find at the top level.
SUPPORTING_DIRNAME = "supporting_data"
#: Acquisition roles whose movies live under ``supporting_data/``.
SUPPORTING_ROLES = ("dark", "monitor")

#: Seconds the connect-time self-test acquisition may run before the connect
#: gives up on it and proceeds anyway (so a stuck MM acquisition engine / broken
#: ZMQ image stream never leaves imaging hanging on "connecting…"). Overridable
#: per setup via ``imaging.test_acquisition_timeout_s``; ``0`` skips the
#: self-test entirely.
DEFAULT_TEST_ACQ_TIMEOUT_S = 30.0
#: Default dataset-folder name template (see ``filename_template``).
DEFAULT_FILENAME_TEMPLATE = "round{round}_{name}"


def _clean_name(name):
    """Make ``name`` a tidy folder token (collapse whitespace / '_' runs)."""
    name = re.sub(r"\s+", "_", str(name).strip())
    name = re.sub(r"_+", "_", name)
    return name.strip("_") or "acquisition"


def _template_has_field(template, field):
    """True if ``template`` uses the ``{field}`` placeholder (any format spec).

    Matches ``{field}``, ``{field:...}`` and ``{field!r}`` but not a different
    name that merely starts with ``field`` (e.g. ``{position}`` for
    ``pos``) — the character after the name must end it (``}``/``:``/``!``).
    """
    return re.search(r"\{" + re.escape(field) + r"[}:!]", template) is not None


def format_acquisition_name(pentry, template, pos=None):
    """Dataset-folder base name for an acquire entry, from ``template``.

    Uses the entry's structured ``round`` / ``target`` / ``role`` fields via
    the ``{round}`` / ``{name}`` / ``{role}`` / ``{pos}`` placeholders. Falls
    back to the entry's ``message`` verbatim (tidied) when those fields are
    absent — e.g. experiment types not yet wired to emit them — or when the
    template references an unknown placeholder.

    Parameters
    ----------
    pentry : dict
        An ``acquire`` protocol entry.
    template : str
        The ``filename_template`` (``{round}``/``{name}``/``{role}``/``{pos}``).
    pos : int, optional
        Position index to substitute for ``{pos}`` (blank when ``None``).

    Returns
    -------
    str
        The tidied dataset-folder base name.
    """
    rnd = pentry.get("round")
    target = pentry.get("target")
    if rnd is None or target is None:
        return _clean_name(pentry.get("message", "acquisition"))
    fields = {
        "round": rnd,
        "name": target,
        "role": pentry.get("role", "acquisition"),
        "pos": "" if pos is None else pos,
    }
    try:
        return _clean_name(template.format(**fields))
    except (KeyError, IndexError, ValueError) as exc:
        # The entry HAS the structured fields, so this is a bad template (an
        # unknown placeholder or a malformed spec) rather than a legacy entry —
        # surface it instead of silently reverting to the message name.
        logger.warning(
            "filename_template {!r} failed ({}); using the step message {!r}. "
            "Valid placeholders: {{round}} {{name}} {{role}} {{pos}}.".format(
                template, exc, pentry.get("message")
            )
        )
        return _clean_name(pentry.get("message", "acquisition"))


def plan_acquisition_targets(
    pentry,
    *,
    save_dir,
    supporting_dir,
    n_positions,
    folder_structure="flat",
    filename_template=DEFAULT_FILENAME_TEMPLATE,
):
    """Plan where each movie of one acquire step is written.

    Returns one ``(directory, dataset_name, pfs_basename)`` per movie: the
    pycromanager dataset is written to ``directory/dataset_name``, and its PFS
    log to ``supporting_dir/<pfs_basename>_pfs.xlsx``. ``pfs_basename`` is the
    flat, unique name (round + position), so PFS logs never collide even when
    the datasets are nested.

    Layout rules (``folder_structure``):

    * ``'flat'`` — one dataset folder per movie at the top level; a ``_posN``
      suffix is added for multi-position runs (unless the template already
      includes ``{pos}``).
    * ``'by_round'`` — one folder per round, each position a ``posN`` sub-folder.
    * ``'by_position'`` — one folder per position, each round nested inside.

    With a single position (or none) no position sub-folder or suffix is added.
    Dark-round / wash-monitor movies (``role`` in :data:`SUPPORTING_ROLES`) are
    rooted at ``supporting_dir`` instead of ``save_dir``.

    Parameters
    ----------
    pentry : dict
        An ``acquire`` protocol entry.
    save_dir, supporting_dir : str
        The run folder and its ``supporting_data`` sub-folder.
    n_positions : int
        Number of MM positions this step visits (0 or 1 → no position split).
    folder_structure : str
        ``'flat'`` / ``'by_round'`` / ``'by_position'``.
    filename_template : str
        The dataset-folder name template.

    Returns
    -------
    list of (str, str, str)
        ``(directory, dataset_name, pfs_basename)`` per movie, in position
        order.
    """
    role = pentry.get("role", "acquisition")
    root = supporting_dir if role in SUPPORTING_ROLES else save_dir
    template = filename_template or DEFAULT_FILENAME_TEMPLATE
    structure = folder_structure or "flat"
    n = n_positions or 0
    # Disambiguate supporting-role movies by role unless the template already
    # places {role} itself: a round's main and dark acquisitions share the same
    # round + target, so without this their dataset/PFS/FOV names would collide
    # (and the dark PFS log would overwrite the main movie's focus log).
    role_prefix = (
        ""
        if role == "acquisition" or _template_has_field(template, "role")
        else role + "_"
    )
    append_pos = not _template_has_field(template, "pos")

    def styled(pos):
        return role_prefix + format_acquisition_name(pentry, template, pos)

    def flat_name(pos):
        base = styled(pos)
        if pos is not None and append_pos:
            base = "{}_pos{}".format(base, pos)
        return base

    if n <= 1:
        name = flat_name(None)
        return [(root, name, name)]

    targets = []
    round_name = styled(None)
    for p in range(n):
        if structure == "by_round":
            targets.append(
                (
                    os.path.join(root, round_name),
                    "pos{}".format(p),
                    flat_name(p),
                )
            )
        elif structure == "by_position":
            targets.append(
                (
                    os.path.join(root, "pos{}".format(p)),
                    round_name,
                    flat_name(p),
                )
            )
        else:  # flat
            targets.append((root, flat_name(p), flat_name(p)))
    return targets


# logger = logging.getLogger(__name__)
# ic.configureOutput(outputFunction=logger.debug)


class ImagingSystem(AbstractSystem):
    def __init__(self, config):
        self.config = config

        # Record which interpreter + acquisition-stack versions this process is
        # actually running, as the first imaging log line. A GUI launched from
        # a different conda env than the operator's console is the commonest
        # rig confusion (the `[gui]` extra does NOT install pycromanager — it
        # lives in `[hardware]`), and numpy 2.x vs pycromanager's image
        # deserialization is the flagged ZMQ-stream risk; both are answered
        # here instead of guessed at.
        self._log_acquisition_env()

        # Acquire the single-process MM Core lock BEFORE touching Core/Studio.
        # If a separately-run monet GUI (or another PycroFlow instance) is
        # already attached, MmLockHeld is raised here with a clear message
        # instead of producing a silently broken second connection. Stage 5's
        # in-process Qt GUI removes the need for this guard by sharing the
        # Core within one process; the lock is still useful in the two-
        # process world.
        self._mm_lock = MmCoreLock()
        self._mm_lock.acquire()

        # Step-by-step connect logging: each line below is the LAST one printed
        # if that step hangs, so a stuck connect is never ambiguous in the log.
        logger.debug("imaging connect: acquiring MM Core…")
        self.core = _mm_core.get_core()
        logger.debug("imaging connect: MM Core ready; acquiring MM Studio…")
        self.studio = _mm_core.get_studio()
        logger.debug("imaging connect: MM Studio ready.")

        self.handler_ref = None

        # WP-LIVE-INT: optional live-analysis frame tap. When the live-run
        # coordinator attaches a FrameTap here, record_movie brackets each FOV
        # and image_process_fn tees every frame into it (plus honors its
        # end-this-FOV early-abort). None = no live analysis, zero overhead.
        self.frame_tap = None
        # On-disk path of the most recently finished acquisition's dataset
        # (best-effort; None when unknown) — the live-run coordinator stamps
        # it on the FOV's archive config at end-of-FOV.
        self.last_dataset_path = None

        # Within-acquisition progress (for the GUI step bar): frames acquired
        # so far / total, whether an acquisition is currently running, and —
        # under use_positions — which MM position-list entry is being imaged.
        self.curr_frame = 0
        self.curr_n_frames = 0
        self.acquiring = False
        self.curr_position = 0
        self.n_positions = 0
        # Latest focus/stage readings, refreshed from the acquisition's own
        # per-frame PFS log so the GUI can show live focus info DURING a run
        # without issuing its own (contending) Core reads. When idle the GUI
        # calls live_state() to read the Core directly instead.
        self.last_pfs_state = None
        self.last_pfs_status = None
        self.last_pfs_offset = None
        self.last_zdrive = None
        # Focus/stage snapshot taken at RUN START (prepare_savedir), so the GUI
        # can contrast "where the run began" with "now".
        self.run_start_state = None
        # position_count() cache — one MM query per run (reset when a
        # protocol is assigned), so per-step consumers (timing log, ETA)
        # never repeat the ZMQ round-trip.
        self._position_count = None

        # PFS logging
        # self.pfs_pars = {  # for Mercury
        #     'tag_pfs': 'TIPFSOffset',
        #     'tag_zdrive': 'TIZDrive',
        #     'tag_status': 'TIPFSStatus',
        #     'prop_state': 'State',
        #     'prop_status': 'Status',
        #     'deltat': 10}
        # self.pfs_pars = {  # for Crick
        #     'tag_pfs': 'PFS',
        #     'tag_zdrive': 'ZDrive',
        #     'tag_status': 'PFS',
        #     'prop_state': 'PFS in Range',
        #     'prop_status': 'PFS Status',
        #     'deltat': 10}

        logger.debug("imaging connect: probing PFS / z-drive state…")
        self.pfs_pars = config["pfs_pars"]
        self.pfs_log = pd.DataFrame(
            {
                "datetime": [datetime.now()],
                "frame": [0],
                "pfs": [self._read_pfs_offset()],
                "zdrive": [
                    self.core.get_position(self.pfs_pars["tag_zdrive"])
                ],
                "status": [
                    self.core.get_property(
                        self.pfs_pars["tag_status"],
                        self.pfs_pars["prop_status"],
                    )
                ],
                "state": [
                    self.core.get_property(
                        self.pfs_pars["tag_status"],
                        self.pfs_pars["prop_state"],
                    )
                ],
            }
        )

        # The run folder is resolved + created at RUN START (prepare_savedir),
        # NOT here at connect. Binding it at connect made the save location
        # stale — a design loaded/edited after connect wrote raw data to the
        # previously-connected design's folder — and spawned an empty folder on
        # every reconnect. These keep the *design* values to resolve from; the
        # resolved run dir and "ready" flag are set per run.
        self._base_save_dir = self.config.get("save_dir")
        self._base_name = self.config.get("base_name")
        self._acq_dir = None
        self._supporting_dir = None
        self._savedir_ready = False
        self.create_starttime()

        # test whether all is set up correctly (bounded — see test_acquisition)
        logger.debug("imaging connect: running self-test acquisition…")
        self.test_acquisition()
        logger.debug("imaging connect: self-test acquisition done.")

        self.acq_lock = threading.Lock()
        self.acq_pause = threading.Event()
        self.acq_abort = threading.Event()

        logger.debug("Imaging system is set up and ready.")

    # -- focus / stage live state ------------------------------------------
    @staticmethod
    def _safe(fn):
        """Call ``fn`` returning its value, or None if the Core read raises."""
        try:
            return fn()
        except Exception:  # noqa: BLE001 - live reads must never raise
            return None

    def _read_pfs_offset(self):
        """Current PFS offset (``tag_pfs``), or None if untagged/unreadable."""
        tag = self.pfs_pars.get("tag_pfs")
        if not tag:
            return None
        return self._safe(lambda: self.core.get_position(tag))

    def _read_pfs_state(self):
        return self._safe(
            lambda: self.core.get_property(
                self.pfs_pars["tag_status"], self.pfs_pars["prop_state"]
            )
        )

    def _read_pfs_status(self):
        return self._safe(
            lambda: self.core.get_property(
                self.pfs_pars["tag_status"], self.pfs_pars["prop_status"]
            )
        )

    def _read_xy(self):
        """Current XY stage position as ``(x, y)``, or None."""
        for getx, gety in (
            ("get_x_position", "get_y_position"),
            ("getXPosition", "getYPosition"),
        ):
            fx = getattr(self.core, getx, None)
            fy = getattr(self.core, gety, None)
            if callable(fx) and callable(fy):
                xy = self._safe(lambda: (fx(), fy()))
                if xy is not None:
                    return xy
        return None

    def _focus_snapshot(self):
        """Read the focus/stage fields from the Core (no acq metadata)."""
        zdrive = self._safe(
            lambda: self.core.get_position(self.pfs_pars["tag_zdrive"])
        )
        return {
            "pfs_state": self._read_pfs_state(),
            "pfs_status": self._read_pfs_status(),
            "pfs_offset": self._read_pfs_offset(),
            "zdrive": zdrive,
            "xy": self._read_xy(),
            "exposure": self._safe(self.core.get_exposure),
        }

    def live_state(self):
        """Snapshot of focus / stage / acquisition state for the GUI.

        Reads the MM Core directly, so the caller MUST NOT invoke this while a
        run owns the Core (the GUI polls it only when idle; during a run it
        reads the cached ``last_*`` values the acquisition refreshes instead).
        Never raises — any unreadable field comes back as ``None``.

        Returns
        -------
        dict
            ``pfs_state`` / ``pfs_status`` / ``pfs_offset`` / ``zdrive`` /
            ``xy`` / ``exposure`` plus ``acquiring`` / ``curr_frame`` /
            ``curr_n_frames`` and ``run_start`` (the run-start snapshot).
        """
        snap = self._focus_snapshot()
        snap.update(
            {
                "acquiring": self.acquiring,
                "curr_frame": self.curr_frame,
                "curr_n_frames": self.curr_n_frames,
                "run_start": self.run_start_state,
            }
        )
        return snap

    def cached_state(self):
        """Latest focus readings captured during acquisition (no Core reads).

        What the GUI shows DURING a run (when it must not touch the Core): the
        values the per-frame PFS logger last recorded, plus the run-start
        snapshot so the operator can see drift from where the run began.
        """
        return {
            "pfs_state": self.last_pfs_state,
            "pfs_status": self.last_pfs_status,
            "pfs_offset": self.last_pfs_offset,
            "zdrive": self.last_zdrive,
            "xy": None,
            "exposure": None,
            "acquiring": self.acquiring,
            "curr_frame": self.curr_frame,
            "curr_n_frames": self.curr_n_frames,
            "run_start": self.run_start_state,
        }

    def set_pfs_offset(self, offset):
        """Set the PFS offset (``tag_pfs``). Idle-only; best-effort.

        Returns the newly-read offset, or raises if there is no PFS offset tag
        or the write fails (the GUI surfaces the error).
        """
        tag = self.pfs_pars.get("tag_pfs")
        if not tag:
            raise RuntimeError("this setup has no PFS offset tag (tag_pfs)")
        self.core.set_position(tag, float(offset))
        return self._read_pfs_offset()

    def engage_pfs(self, timeout_s=5.0, poll_s=0.2):
        """Turn PFS on and wait (up to ``timeout_s``) until it reports healthy.

        Best-effort: logs and returns ``False`` on timeout / error rather than
        raising, so an acquisition is never blocked by a flaky PFS. Returns
        ``True`` once the status is healthy (or there is nothing to engage).
        """
        pars = self.pfs_pars
        if not pars.get("tag_status"):
            return True
        try:
            self.core.set_property(
                pars["tag_status"], pars["prop_state"], "On"
            )
        except Exception as exc:  # noqa: BLE001 - never fail the acquisition
            logger.warning("could not engage PFS: {!r}".format(exc))
            return False
        deadline = time.time() + max(0.0, timeout_s)
        status = self._read_pfs_status()
        while time.time() < deadline:
            status = self._read_pfs_status()
            if status is not None and not _pfs_is_unhealthy(status):
                return True
            time.sleep(poll_s)
        logger.warning(
            "PFS did not report a healthy status within {:.1f}s (last: {!r}); "
            "continuing the acquisition anyway.".format(timeout_s, status)
        )
        return False

    def prepare_savedir(self, save_dir=None, base_name=None):
        """Resolve + create this run's acquisition folder; return its path.

        Called at RUN START from the LIVE experiment design (so editing the
        design's ``save_dir`` / ``base_name`` redirects where raw data lands),
        falling back to the connect-time values. Target folder is
        ``save_dir / base_name``; an existing one gets the first free
        ``_1`` / ``_2`` … suffix so a re-run never collides with an earlier
        run. The chosen path is logged so the operator never has to hunt for
        it, and stored on ``config['save_dir']`` (the acquisition contract).
        """
        if save_dir:
            self._base_save_dir = save_dir
        if base_name:
            self._base_name = base_name
        base_dir = (
            getattr(self, "_base_save_dir", None)
            or self.config.get("save_dir")
            or "."
        )
        base_nm = (
            getattr(self, "_base_name", None)
            or self.config.get("base_name")
            or "experiment"
        )
        base = os.path.join(base_dir, base_nm)
        sdir = base
        n = 0
        while os.path.exists(sdir):
            n += 1
            sdir = "{}_{:d}".format(base, n)
        os.makedirs(sdir)
        self._acq_dir = sdir
        self.config["save_dir"] = sdir
        # Dark-round / wash-monitor movies and all PFS logs are collected here
        # so the primary round movies stay uncluttered at the run-folder top.
        self._supporting_dir = os.path.join(sdir, SUPPORTING_DIRNAME)
        os.makedirs(self._supporting_dir, exist_ok=True)
        self._savedir_ready = True
        # Snapshot focus/stage at RUN START (before the first acquisition
        # engages PFS) so the GUI can show what the system was in when the run
        # began vs. now — making any drift from the Live-view focus obvious.
        # Best-effort: a snapshot read must never block run-folder creation.
        try:
            self.run_start_state = self._focus_snapshot()
            zs = self.run_start_state
            logger.info(
                "imaging run start focus: z-drive={} PFS-offset={} xy={} "
                "PFS={!r}".format(
                    zs.get("zdrive"),
                    zs.get("pfs_offset"),
                    zs.get("xy"),
                    zs.get("pfs_status"),
                )
            )
        except Exception as exc:  # noqa: BLE001 - snapshot is best-effort
            logger.debug("run-start focus snapshot skipped ({!r})".format(exc))
        logger.info("imaging run data -> {}".format(sdir))
        return sdir

    def create_starttime(self):
        self.starttime_str = datetime.now().strftime("_%y-%m-%d_%H%M")

    def _assign_protocol(self, protocol):
        self.protocol = protocol
        # New run: re-read MM's position list on the next position_count(), and
        # re-resolve the save folder on the next acquire (a fresh run folder,
        # from the current design). Assigned at both load and run start, so the
        # folder itself is only created lazily at the first acquire.
        self._position_count = None
        self._savedir_ready = False
        # Subtitle state for the fluorescence "fluid step monitor" movie; set
        # per acquire entry (monitoring only) and read in image_process_fn.
        self._monitor_overlay = None

    def execute_protocol_entry(self, i):
        """execute protocol entry i"""
        pentry = self.protocol["protocol_entries"][i]
        if pentry["$type"] == "acquire":
            logger.debug(
                "executing protocol entry {:d}: {:s}".format(i, str(pentry))
            )
            # Caption monitor movies (never scientific acquisitions) with the
            # step name + elapsed, burned into the frames like subtitles.
            if pentry.get("monitoring"):
                self._monitor_overlay = {
                    "label": pentry.get("name") or "fluid monitor",
                    "start": time.time(),
                }
            else:
                self._monitor_overlay = None
            # Resolve + create this run's folder on the first acquire (if the
            # run-start hook didn't already), so config['save_dir'] below is the
            # real run folder. Idempotent within a run via _savedir_ready.
            if not self._savedir_ready:
                self.prepare_savedir()
            acquisition_config = self.config.copy()
            if pentry.get("frames"):
                acquisition_config["frames"] = pentry["frames"]
            if pentry.get("t_exp"):
                acquisition_config["t_exp"] = pentry["t_exp"]
            # Dataset-folder names come from the entry's structured fields via
            # the filename_template (no 'prtclstep{i}' prefix any more); the
            # position layout + supporting-data routing are planned per movie
            # in do_all_recordings.
            self.do_all_recordings(pentry, acquisition_config)

            logger.debug("done executing protocol entry {:d}".format(i))

    def do_all_recordings(self, pentry, acquisition_config):
        """Record every movie of one acquire step.

        Under ``use_positions`` the stage visits each MM position (PFS
        re-engaged) and records one movie per position; otherwise a single
        movie is recorded. The dataset-folder name, position layout
        (``folder_structure``) and supporting-data routing are planned by
        :func:`plan_acquisition_targets`; a single position gets no position
        sub-folder or suffix.

        Parameters
        ----------
        pentry : dict
            The ``acquire`` protocol entry (carries round / target / role).
        acquisition_config : dict
            The acquisition parameters (frames / t_exp / save_dir / ...).
        """
        use_positions = self.config.get("use_positions", False)
        pos_list = None
        n = 0
        if use_positions:
            pos_list = (
                self.studio.get_position_list_manager().get_position_list()
            )
            n = pos_list.get_number_of_positions()
            if n == 0:
                logger.warning(
                    "use_positions is on but MM's position list is empty — "
                    "acquiring the current position only. Save positions in "
                    "MM (Stage Position List) before the run."
                )
        targets = plan_acquisition_targets(
            pentry,
            save_dir=self.config["save_dir"],
            supporting_dir=self._supporting_dir,
            n_positions=n,
            folder_structure=self.config.get("folder_structure", "flat"),
            filename_template=self.config.get(
                "filename_template", DEFAULT_FILENAME_TEMPLATE
            ),
        )
        if not (use_positions and n > 0):
            directory, name, pfs_name = targets[0]
            self.record_movie(directory, name, pfs_name, acquisition_config)
            return
        self.n_positions = n
        try:
            for i in range(n):
                self.curr_position = i
                pos = pos_list.get_position(i)
                logger.debug("moving to position {:d}".format(i))
                pos.go_to_position(pos, self.core)
                # record_movie engages + settles PFS after the move, so no
                # separate set_property("On") is needed here any more.
                directory, name, pfs_name = targets[i]
                self.record_movie(
                    directory, name, pfs_name, acquisition_config
                )
        finally:
            self.curr_position = 0
            self.n_positions = 0

    def pause_execution(self):
        """Pause protocol execution.

        Sets the shared ``acq_pause`` event consumed by the per-frame callback
        ``image_process_fn`` so the next frame loop iteration parks until the
        flag clears.
        """
        logger.debug("Imaging system sets its own pause flag")
        self.acq_pause.set()

    def resume_execution(self):
        """Resume protocol execution after pausing.

        Returns True so :meth:`AbstractSystemHandler.housekeeping` exits the
        pause loop. Returning None (the previous behavior) was a bug: the
        housekeeping loop treats falsy returns as "still paused" and re-enters
        the pause branch forever.
        """
        logger.debug("Imaging system clears its own pause flag")
        self.acq_pause.clear()
        return True

    def abort_execution(self):
        """Abort protocol execution"""
        logger.debug("setting abort flag")
        self.acq_abort.set()

    def close(self):
        """Release the MM Core lock and any other process-level resources.

        Call this when the imaging system is no longer needed (e.g. on CLI
        exit) so a subsequent monet session can attach. The lock also
        releases on GC via :meth:`MmCoreLock.__del__`, but explicit cleanup
        is preferred.
        """
        try:
            self._mm_lock.release()
        except Exception as exc:
            logger.warning("MM Core lock release failed: {!r}".format(exc))

    def check_finished(self):
        pass
        # if self.acq_lock:
        #     if self.acq_th.i == self.acq_th.n - 1:
        #         self.acq_th.join()

    @staticmethod
    def _log_acquisition_env():
        """Log the interpreter + pycromanager/numpy versions once at connect.

        Reaching this point already proves ``pycromanager`` imported (it is a
        module-level import; a missing install fails earlier, at
        ``import PycroFlow.imaging``), so this confirms *which* install the
        running process uses — the answer to "the GUI logs frames but my
        console has no pycromanager" (two different environments) — and the
        numpy version, the suspect in the numpy-2 vs pycromanager image-stream
        ABI. Best-effort: never raises.
        """
        import sys

        try:
            import pycromanager

            pm_version = getattr(pycromanager, "__version__", "unknown")
        except Exception as exc:  # pragma: no cover - import-order defensive
            pm_version = "NOT IMPORTABLE ({!r})".format(exc)
        try:
            import numpy

            np_version = numpy.__version__
        except Exception:  # pragma: no cover - numpy is a hard dep
            np_version = "unknown"
        logger.info(
            "imaging acquisition env: python={} | pycromanager={} | "
            "numpy={}".format(sys.executable, pm_version, np_version)
        )

    def test_acquisition(self):
        """Fail-early self-test, bounded by a timeout so connect can't hang.

        Runs a short throwaway acquisition in a watchdog thread. If MM's
        acquisition engine or the pycromanager<->MM ZMQ image stream is stuck
        (the acquisition never completes), the ``with Acquisition(...)`` block
        would otherwise block forever and leave the imaging tab on
        "connecting…". We bound it: after
        ``imaging.test_acquisition_timeout_s`` seconds (default
        :data:`DEFAULT_TEST_ACQ_TIMEOUT_S`) we log a loud warning and let the
        connect finish anyway. ``0`` skips the self-test entirely.
        """
        timeout = self.config.get(
            "test_acquisition_timeout_s", DEFAULT_TEST_ACQ_TIMEOUT_S
        )
        try:
            timeout = float(timeout)
        except (TypeError, ValueError):
            timeout = DEFAULT_TEST_ACQ_TIMEOUT_S
        if timeout <= 0:
            logger.info(
                "imaging self-test acquisition skipped "
                "(imaging.test_acquisition_timeout_s <= 0)."
            )
            return

        result = {"streamed": None, "error": None}

        def _worker():
            try:
                result["streamed"] = self._run_test_acquisition()
            except BaseException as exc:  # reported back on the caller thread
                result["error"] = exc

        worker = threading.Thread(
            target=_worker, name="pycroflow-test-acq", daemon=True
        )
        worker.start()
        worker.join(timeout)
        if worker.is_alive():
            logger.warning(
                "imaging self-test acquisition did not finish within {:.0f}s — "
                "connecting anyway. MM's acquisition engine or the "
                "pycromanager<->MM ZMQ image stream is likely stuck; real runs "
                "and the Live preview may show NO images even though the "
                "connection and MM's own native Live work. Align the MM 2.0 "
                "nightly with pycromanager 1.0, or set "
                "imaging.test_acquisition_timeout_s (0 skips this "
                "self-test).".format(timeout)
            )
            return
        if result["error"] is not None:
            raise result["error"]

        if result["streamed"] == 0:
            logger.error(
                "test acquisition completed but 0/10 frames reached the "
                "pycromanager (Python) client. The MM connection and MM's own "
                "native Live can still work in this state — this is the "
                "signature of a pycromanager 1.0 <-> Micro-Manager nightly "
                "version mismatch or a blocked ZMQ image stream. Until it is "
                "resolved, both orchestrated runs and the Live preview will "
                "show NO images even though fluidics run normally. Align the "
                "MM 2.0 nightly with pycromanager 1.0 (see the Acquisition "
                "import note in imaging.py)."
            )
        else:
            logger.info(
                "test acquisition streamed {}/10 frames to the Python "
                "client.".format(result["streamed"])
            )

    def _run_test_acquisition(self):
        """Run the throwaway self-test acquisition; return frames streamed.

        Separated from :meth:`test_acquisition` so the latter can run it under a
        watchdog timeout. Blocks until the acquisition completes (or hangs).
        """
        # test the possibility to acquire (fail early)
        if self.studio.live().is_live_mode_on():
            self.studio.live().set_live_mode_on(False)
        events = multi_d_acquisition_events(
            num_time_points=10, time_interval_s=0, channel_exposures_ms=[100]
        )
        # Count the frames that actually reach the pycromanager (Python)
        # client. `acq.acquire(...)` returns without raising even when the
        # MM->ZMQ image stream delivers nothing, so a bare test "passes" and
        # the system reports "connected" while every real run and the live
        # preview silently show no images. Teeing through an image_process_fn
        # (the same hook record_movie uses) turns that silent failure into a
        # loud, actionable log line at connect time.
        streamed = {"n": 0}

        def _count(img, meta, event_queue):
            streamed["n"] += 1
            return (img, meta)

        # The self-test writes to a throwaway temp dir, NOT the run folder:
        # the real run folder is resolved later, at run start, from the live
        # design (prepare_savedir). Writing here would create it at connect —
        # the stale-path / empty-folder bug this split fixes.
        import shutil
        import tempfile

        tmp = tempfile.mkdtemp(prefix="pycroflow_testacq_")
        try:
            with Acquisition(
                directory=tmp,
                name="testacquisition",
                show_display=False,
                image_process_fn=_count,
                debug=False,
            ) as acq:
                acq.acquire(events)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return streamed["n"]

    def record_movie(self, acq_dir, acq_name, pfs_name, acquisition_config):
        """Record a movie via pycromanager.

        Parameters
        ----------
        acq_dir : str
            The directory the pycromanager dataset is written into (created if
            needed — it may be a nested round/position folder).
        acq_name : str
            The dataset-folder name pycromanager creates under ``acq_dir``.
        pfs_name : str
            Flat, unique base name for the PFS log, written to the run's
            ``supporting_data`` folder as ``<pfs_name>_pfs.xlsx`` so logs never
            collide even when datasets are nested.
        acquisition_config : dict
            The acquisition configuration, comprising ``frames`` (number of
            frames) and ``t_exp`` (exposure time).
        """
        os.makedirs(acq_dir, exist_ok=True)
        n_frames = acquisition_config["frames"]
        t_exp = acquisition_config["t_exp"]
        # chan_group = self.protocol['parameters']['channel_group']
        # filter = self.protocol['parameters']['filter']
        # roi = self.protocol['parameters']['ROI']

        # record PFS locations
        self.pfs_log = pd.DataFrame(
            columns=["datetime", "frame", "pfs", "state", "status", "zdrive"],
            index=range(int(acquisition_config["frames"] / 100)),
        )
        self.curr_frame = 0
        self.curr_n_frames = n_frames
        self.acquiring = True
        self.is_out_of_focus = False

        self.core.set_exposure(t_exp)
        # Engage + settle PFS before EVERY acquisition (not just the
        # multi-position path): the MM acquisition engine can interrupt
        # continuous focus, and a single-FOV run previously never re-engaged
        # it, so the movie could record out of focus even though Live looked
        # fine. Best-effort + configurable (imaging.engage_pfs: false to skip).
        if self.config.get("engage_pfs", True):
            self.engage_pfs()
        self.studio.get_application().refresh_gui()
        if self.protocol["parameters"].get("show_progress"):
            self.probar = ProgressBar("Acquisition", n_frames)
        # WP-LIVE-INT: bracket the FOV for the live-analysis tap (try/finally
        # so the reader always gets its end-of-FOV sentinel, even when the
        # acquisition raises — otherwise the live pipeline would wait forever).
        viewer = None  # only assigned on the show_display path below
        self.last_dataset_path = None
        tap = self.frame_tap
        if tap is not None:
            # Use the flat, unique name as the FOV id so live-analysis /
            # registry records stay distinct even when datasets are nested.
            tap.start_fov(pfs_name, acquisition_config)
        try:
            with Acquisition(
                directory=acq_dir,
                name=acq_name,
                show_display=self.protocol["parameters"].get(
                    "show_display", True
                ),
                image_process_fn=self.image_process_fn,
            ) as acq:
                events = multi_d_acquisition_events(
                    num_time_points=n_frames,
                    time_interval_s=0,  # t_exp/1000,
                    # channel_group=chan_group, channels=[filter],
                    channel_exposures_ms=[t_exp],
                    order="tcpz",
                )
                acq.acquire(events)
                try:
                    # Actual on-disk dataset dir (pycromanager may suffix
                    # the requested name) — consumed by the live-analysis
                    # archive step. Best-effort only.
                    self.last_dataset_path = acq.get_dataset().path
                except Exception:
                    self.last_dataset_path = None
                if self.protocol["parameters"].get("show_display", True):
                    try:
                        viewer = acq.get_viewer()
                    except Exception:
                        viewer = None
                        pass
        finally:
            if tap is not None:
                tap.end_fov()
        time.sleep(0.2)
        if viewer is not None and self.protocol["parameters"].get(
            "close_display_after_acquisition", True
        ):
            viewer.close()
        self.acquiring = False
        # curr_frame counts frames that reached image_process_fn (the Python
        # client). Zero means the MDA ran but the camera streamed NO frames to
        # pycromanager — the raw movie on disk is empty. Surface it loudly:
        # with fluidics working this is otherwise a silent no-op run, and it
        # is the same MM<->pycromanager streaming fault test_acquisition warns
        # about. A nonzero count here with an empty dataset on disk instead
        # points at the save path (pycromanager/ndstorage), not the stream.
        # Skip the warning when the FOV was intentionally stopped before any
        # frame (operator Abort, or a live-analysis early-FOV-end) — that is
        # not a streaming fault and the scary message would misdiagnose it.
        aborted = self.acq_abort.is_set() or (
            tap is not None and tap.fov_end_requested()
        )
        if self.curr_frame == 0 and not aborted:
            logger.error(
                "acquisition {!r}: 0 frames reached the pycromanager client "
                "(requested {} frames at {} ms exposure) — nothing was saved. "
                "The fluidics ran but no images were acquired. Check the "
                "pycromanager 1.0 <-> Micro-Manager nightly version handshake "
                "and the ZMQ image stream.".format(acq_name, n_frames, t_exp)
            )
        # PFS logs live under supporting_data/, keyed by the flat unique name
        # (so nested datasets don't collide), not beside each dataset folder.
        pfs_dir = getattr(self, "_supporting_dir", None) or acq_dir
        self.pfs_log.to_excel(os.path.join(pfs_dir, pfs_name + "_pfs.xlsx"))
        if self.protocol["parameters"].get("show_progress"):
            self.probar.end_progress()
        logger.debug("acquired all images of {:s}".format(acq_name))

    def get_step_progress(self):
        """Frames acquired so far within the current acquire step.

        Returns
        -------
        tuple or None
            ``(current, total, label)`` while acquiring, else ``None``.
            Under ``use_positions`` the bar spans ALL positions of the step
            (``current = position_index * frames + frame``) and the label
            names the position being imaged.
        """
        if not (self.acquiring and self.curr_n_frames):
            return None
        if self.n_positions > 1:
            return (
                self.curr_position * self.curr_n_frames + self.curr_frame,
                self.n_positions * self.curr_n_frames,
                "frames \u00b7 pos {}/{}".format(
                    self.curr_position + 1, self.n_positions
                ),
            )
        return (self.curr_frame, self.curr_n_frames, "frames")

    def position_count(self):
        """MM position-list length when ``use_positions`` is on, else 1.

        Drives the multi-position factor of the duration estimates
        (:func:`PycroFlow.protocols.timing.estimate_entry_duration`).
        Best-effort: any MM hiccup degrades to 1, never raises. The MM query
        runs ONCE per assigned protocol (cached) — per-step consumers (the
        STEP_TIMING log) must not pay a ZMQ round-trip per step, and the ETA
        and the per-step records then agree even if the operator edits MM's
        list mid-run (the acquisition loop itself always reads the live list).
        """
        if not self.config.get("use_positions", False):
            return 1
        if self._position_count is not None:
            return self._position_count
        try:
            pos_list = (
                self.studio.get_position_list_manager().get_position_list()
            )
            self._position_count = max(
                1, int(pos_list.get_number_of_positions())
            )
        except Exception as exc:  # noqa: BLE001 - estimate-only, stay soft
            logger.warning(
                "could not read MM's position list ({!r}); assuming 1".format(
                    exc
                )
            )
            self._position_count = 1
        return self._position_count

    def image_process_fn(self, img, meta, event_queue):
        if self.protocol["parameters"].get("show_progress"):
            try:
                self.probar.progress_increment()
            except Exception as e:
                print(e)
        # log PFS position. These ZMQ property reads can hiccup on a busy
        # Core mid-stream; a raise here would propagate into pycromanager's
        # image-processor thread and silently stop EVERY subsequent frame from
        # being saved. Guard it so a PFS read failure degrades logging only —
        # the frame itself is always still returned for saving below.
        pfs_status = None
        if self.curr_frame % 100 == 0:
            try:
                pfs_state = self.core.get_property(
                    self.pfs_pars["tag_status"], self.pfs_pars["prop_state"]
                )
                pfs_status = self.core.get_property(
                    self.pfs_pars["tag_status"], self.pfs_pars["prop_status"]
                )
                pfs_offset = self._read_pfs_offset()
                zdrive = self.core.get_position(self.pfs_pars["tag_zdrive"])
                self.pfs_log.loc[int(self.curr_frame / 100)] = {
                    "datetime": datetime.now(),
                    "frame": self.curr_frame,
                    "pfs": pfs_offset,
                    "zdrive": zdrive,
                    "state": pfs_state,
                    "status": pfs_status,
                }
                # Expose the latest readings so the GUI can show live focus
                # info during the run without its own (contending) Core reads.
                self.last_pfs_state = pfs_state
                self.last_pfs_status = pfs_status
                self.last_pfs_offset = pfs_offset
                self.last_zdrive = zdrive
            except Exception as exc:  # noqa: BLE001 - must never kill the MDA
                logger.error(
                    "PFS logging raised on frame {} ({!r}); continuing the "
                    "acquisition (frame still saved).".format(
                        self.curr_frame, exc
                    )
                )
            if (
                _pfs_is_unhealthy(pfs_status)
                and (self.handler_ref is not None)
                and (not self.is_out_of_focus)
            ):
                self.is_out_of_focus = (
                    True  # make sure to only pause and rewind once
                )
                self.handler_ref.pause_protocol()
                self.handler_ref.change_protocol_iteration(-1)
                print(
                    "Pausing protocol because PFS is off. Rewinding protocol \
                    for img to re-acquire, but this acquisition will continue \
                    to the end. Execute 'resume_protocol' when ready."
                )
                # abort the acquisition
                event_queue.put(None)

        # WP-LIVE-INT: tee the frame to the live-analysis tap (non-blocking,
        # exception-proof inside the tap) and honor its end-this-FOV request —
        # the live early-abort ends ONLY the current MDA (frames so far stay
        # saved); the protocol continues with its next entry.
        tap = self.frame_tap
        if tap is not None:
            tap.push(img, meta)
            if tap.fov_end_requested():
                event_queue.put(None)

        # should the acquisition be aborted?
        if self.acq_abort.is_set():
            # abort the acquisition
            event_queue.put(None)
        # if the acquisition is paused, go into a loop
        t_pause_start = time.time()
        i_pause = 0
        while self.acq_pause.is_set():
            if i_pause == 0:
                print("Pausing acquisition.")
            i_pause += 1
            # abort the acquisition if it additionally gets aborted
            if self.acq_abort.is_set():
                # abort the acquisition
                event_queue.put(None)
            time.sleep(0.05)
        if i_pause > 0:
            t_pause = time.time() - t_pause_start
            print(f"resuming after {t_pause:.1f} s of pausing.")

        self.curr_frame += 1

        # Burn the step subtitle into monitor-movie frames only (gated by the
        # per-entry flag set in execute_protocol_entry); scientific
        # acquisitions are returned untouched. Best-effort — an overlay failure
        # must never stop the MDA, so the raw frame is still saved.
        overlay = getattr(self, "_monitor_overlay", None)
        if overlay is not None:
            try:
                from PycroFlow.monitoring.overlay import (
                    burn_subtitle_gray,
                    subtitle_text,
                )

                img = burn_subtitle_gray(
                    img,
                    subtitle_text(
                        overlay["label"], time.time() - overlay["start"]
                    ),
                )
            except Exception as exc:  # noqa: BLE001 - never kill the MDA
                logger.warning(
                    "monitor subtitle overlay failed ({!r})".format(exc)
                )

        return (img, meta)

    def record_movie_in_thread(self, acq_name, acquisition_config):
        """Record a movie via pycromanager in a separate thread.

        Parameters
        ----------
        acq_name : str
            The name of the acquisition; pycromanager creates the
            respective directory.
        acquisition_config : dict
            The acquisition configuration, comprising the following keys:

            ``save_dir``
                The directory to save the acquisition in.
            ``frames``
                The number of frames to acquire.
            ``t_exp``
                The exposure time.
        """
        acq_dir = acquisition_config["save_dir"]
        n_frames = acquisition_config["frames"]
        t_exp = acquisition_config["t_exp"]
        # chan_group = acquisition_config['mm_parameters']['channel_group']
        # filter = acquisition_config['mm_parameters']['filter']
        # roi = acquisition_config['ROI']

        acq_th = AcquisitionThread(
            self.acq_lock,
            self.acq_pause,
            self.acq_abort,
            acq_dir,
            acq_name,
            n_frames,
            t_exp,
        )
        acq_th.run()


class AcquisitionThread(threading.Thread):
    def __init__(
        self,
        acq_lock,
        acq_pause,
        acq_abort,
        acq_dir,
        acq_name,
        n_frames,
        t_exp,
    ):
        self.lock = acq_abort
        self.ev_pause = acq_pause
        self.ev_abort = acq_abort
        self.acq_dir = acq_dir
        self.acq_name = acq_name
        self.n_frames = n_frames
        self.t_exp = t_exp
        self.i = 0
        self.n = 0
        self.core = PyMgrSingleton.get_core()

    def run(self):
        self.core.set_exposure(self.t_exp)
        self.studio.get_application().refresh_gui()
        with Acquisition(
            directory=self.acq_dir,
            name=self.acq_name,
            show_display=True,
            pre_hardware_hook_fn=self.hook_fn,
        ) as acq:
            events = multi_d_acquisition_events(
                num_time_points=self.n_frames,
                time_interval_s=0,  # t_exp/1000,
                # channel_group=chan_group, channels=[filter],
                channel_exposures_ms=[self.t_exp],
                order="tcpz",
            )
            self.n = len(events)
            acq.acquire(events)

    def hook_fn(self):
        self.abort_on_event()
        self.pause_on_event()
        self.i += 1

    def pause_on_event(self):
        while self.ev_pause.is_set():
            time.sleep(0.02)
            self.abort_on_event()

    def abort_on_event(self):
        if self.ev_abort.is_set():
            raise Exception("Aborting acquisition due to abort hook")
