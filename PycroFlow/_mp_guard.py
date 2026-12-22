"""Stop a frozen one-file exe from re-opening the GUI for multiprocessing helpers.

The live-analysis compute backend uses the multiprocessing ``spawn`` start
method (worker processes + a resource tracker). In a PyInstaller one-file build
``sys.executable`` is the exe itself, so every helper the standard library
launches **re-executes this exe**. Unless each re-exec is intercepted before the
GUI is built, a stray second PycroFlow window appears when a run starts.

Three layers, applied in order, keep that from happening:

1. ``multiprocessing.freeze_support()`` (called first, inline, by the frozen
   entry point) reroutes the ``--multiprocessing-fork`` worker children to the
   worker bootstrap and exits them.
2. :func:`guard_frozen_child` runs the resource-/semaphore-/fork-server tracker
   helper — launched as ``exe <flags> -c "<code>"`` — and exits, since
   ``freeze_support`` does not intercept a ``-c`` invocation.
3. A **process-ownership sentinel** (an env var carrying the main process's pid)
   is the catch-all: the first process to run claims GUI ownership; any later
   re-exec of the exe inherits the env var, sees a pid that isn't its own, and
   exits before building the GUI — regardless of *how* multiprocessing launched
   it. This is what makes the guard robust even if a future
   Python/PyInstaller change alters the child command line.

Everything here is a no-op when not frozen, so it is safe on the source/pip path.
A best-effort launch log (``pycroflow-launch.log`` in the given dir) records how
each process was invoked, to diagnose any re-exec path that slips through.
"""

from __future__ import annotations

import os
import sys

#: Env var carrying the pid of the process that owns the GUI. Children inherit
#: it; a process whose own pid differs is a re-exec and must not build the GUI.
_OWNER_ENV = "PYCROFLOW_GUI_MAIN"


def resource_tracker_code(argv):
    """Return the ``-c`` payload if ``argv`` is a multiprocessing helper launch.

    The tracker helpers are spawned as ``[exe, <flags…>, '-c', '<code>']`` where
    ``<code>`` imports from :mod:`multiprocessing`; interpreter flags (``-E``,
    ``-s``, …) may sit before the ``-c``, so ``-c`` is located by search rather
    than assumed to be ``argv[1]``.

    Parameters
    ----------
    argv : list of str
        A process argv (``sys.argv``).

    Returns
    -------
    str or None
        The code string passed after ``-c`` when it looks like a multiprocessing
        helper, else ``None`` (a normal launch never carries ``-c``).
    """
    try:
        i = argv.index("-c")
    except ValueError:
        return None
    if i + 1 < len(argv) and "multiprocessing" in argv[i + 1]:
        return argv[i + 1]
    return None


def _log_launch(log_dir, argv, note=""):
    """Best-effort append of one launch record (never raises)."""
    if not log_dir:
        return
    try:
        from datetime import datetime

        line = "{} pid={} frozen={} owner={} note={} argv={!r}\n".format(
            datetime.now().isoformat(timespec="seconds"),
            os.getpid(),
            bool(getattr(sys, "frozen", False)),
            os.environ.get(_OWNER_ENV),
            note or "-",
            list(argv),
        )
        with open(
            os.path.join(log_dir, "pycroflow-launch.log"),
            "a",
            encoding="utf-8",
        ) as fh:
            fh.write(line)
    except Exception:  # pragma: no cover - diagnostics must never break launch
        pass


def guard_frozen_child(log_dir=None, argv=None, frozen=None):
    """Exit now if this process is a re-executed multiprocessing child.

    Call this right after ``multiprocessing.freeze_support()`` in the frozen
    entry point, before building any GUI. Runs the ``-c`` tracker helper if this
    is one, otherwise applies the ownership sentinel: the first (main) process
    records its pid and continues; a later re-exec of the exe (which inherited
    the env var) exits with status 0 instead of reaching the GUI.

    Parameters
    ----------
    log_dir : str or None
        Directory for the best-effort ``pycroflow-launch.log``.
    argv : list of str, optional
        Defaults to ``sys.argv``.
    frozen : bool, optional
        Whether this is a frozen build; defaults to
        ``getattr(sys, 'frozen', False)``. A no-op when not frozen.

    Raises
    ------
    SystemExit
        With code 0 when this process is a tracker helper or an unexpected
        re-exec that must not build the GUI.
    """
    if argv is None:
        argv = sys.argv
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        return

    _log_launch(log_dir, argv)

    # Layer 2: run the resource/semaphore/fork-server tracker, then exit.
    code = resource_tracker_code(argv)
    if code is not None:
        _log_launch(log_dir, argv, note="tracker-helper")
        exec(compile(code, "<mp-helper>", "exec"), {"__name__": "__main__"})
        raise SystemExit(0)

    # Layer 3: ownership sentinel — only the process that first claims the GUI
    # builds it; any inherited-env re-exec bails.
    owner = os.environ.get(_OWNER_ENV)
    mypid = str(os.getpid())
    if owner is None:
        os.environ[_OWNER_ENV] = mypid
    elif owner != mypid:
        _log_launch(log_dir, argv, note="child-bail")
        raise SystemExit(0)
