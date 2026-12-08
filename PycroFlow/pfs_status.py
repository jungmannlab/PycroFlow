"""Nikon PFS status classification — the single source of truth.

Shared by the imaging backend (``imaging.py``) and the Qt Imaging tab so the
two never diverge on what counts as "in focus". Deliberately dependency-light
(loguru only, no pycromanager), so the GUI can import it without pulling the
hardware stack.
"""

from loguru import logger

#: PFS statuses that mean focus is lost or unrecoverable (lower-cased).
PFS_BAD_STATUSES = frozenset(
    s.lower()
    for s in (
        "Failed Focus",
        "Out of Range",
        "Searching",
        "No IR Signal",
        "Defocus",
    )
)
#: PFS statuses that mean focus is held / in range (lower-cased).
PFS_OK_STATUSES = frozenset(
    s.lower()
    for s in (
        "Locked in Focus",
        "Within Range",
        "Focusing",
        "Stationary",
    )
)


def is_unhealthy(pfs_status):
    """Return True iff ``pfs_status`` indicates focus is lost.

    Unknown statuses fall back to a substring ``'fail'`` check plus a WARNING so
    the new string surfaces in the logs. Empty / ``None`` is treated as "not
    unhealthy" (unknown, not a failure).
    """
    if not pfs_status:
        return False
    s = str(pfs_status).lower()
    if s in PFS_BAD_STATUSES:
        return True
    if s in PFS_OK_STATUSES:
        return False
    logger.warning(
        "PFS returned an unrecognized status {!r}; falling back to "
        "'fail' substring check. Consider adding it to PFS_BAD_STATUSES "
        "or PFS_OK_STATUSES.".format(pfs_status)
    )
    return "fail" in s


def is_healthy(pfs_status):
    """Return True iff ``pfs_status`` is a known in-focus status."""
    if not pfs_status:
        return False
    return str(pfs_status).lower() in PFS_OK_STATUSES
