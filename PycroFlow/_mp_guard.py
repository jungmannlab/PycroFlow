"""Stop a frozen one-file exe from re-opening the GUI for multiprocessing helpers.

The live-analysis compute backend uses the multiprocessing ``spawn`` start
method. In a PyInstaller one-file build every helper process the standard
library launches re-executes **this same exe**, because ``sys.executable`` is
the exe itself:

* worker / spawn children run as ``exe --multiprocessing-fork …`` —
  :func:`multiprocessing.freeze_support` reroutes those to the worker bootstrap
  and they never reach the GUI;
* the **resource tracker** runs as
  ``exe <interp-flags> -c "from multiprocessing.resource_tracker import
  main;main(<fd>)"`` — ``freeze_support`` does **not** intercept a ``-c``
  invocation, so without a guard the exe falls through to the GUI launch and a
  second PycroFlow window pops up when a run starts.

:func:`install` calls ``freeze_support`` and then, if this process was launched
as the ``-c`` resource-tracker helper, runs that code and exits — so the exe
never re-enters the GUI for a child process. Everything here is a no-op when not
frozen, so it is safe to call from the normal (source / pip) entry point too.
"""

from __future__ import annotations

import sys


def resource_tracker_code(argv):
    """Return the ``-c`` payload if ``argv`` is a multiprocessing helper launch.

    The resource tracker is spawned as ``[exe, <flags…>, '-c', '<code>']`` where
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


def install(argv=None, frozen=None):
    """Guard a frozen entry point against multiprocessing re-exec of the GUI.

    Call this as the first thing in the frozen entry point. Runs
    ``multiprocessing.freeze_support()`` (handles the ``--multiprocessing-fork``
    worker children) and, when frozen and launched as the ``-c`` resource-tracker
    helper, executes that helper and exits instead of building the GUI.

    Parameters
    ----------
    argv : list of str, optional
        Defaults to ``sys.argv``.
    frozen : bool, optional
        Whether this is a frozen (PyInstaller) build; defaults to
        ``getattr(sys, 'frozen', False)``.
    """
    import multiprocessing

    multiprocessing.freeze_support()

    if argv is None:
        argv = sys.argv
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        return
    code = resource_tracker_code(argv)
    if code is None:
        return
    # Run multiprocessing's helper (e.g. the resource tracker loop) with a
    # __main__-like namespace, then exit — never fall through to the GUI.
    exec(compile(code, "<mp-helper>", "exec"), {"__name__": "__main__"})
    raise SystemExit(0)
