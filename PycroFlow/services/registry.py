"""Shared picasso-registry client construction (env-configured, optional).

One place builds the instrument-side registry client so every PycroFlow
writer (the live-analysis records today, monitoring-clip indexing when it
lands) shares one convention:

* ``PAINT_REGISTRY_URL`` — the registry base URL; unset means registry use
  is DISABLED (the factory returns None and callers run unchanged).
* ``PAINT_REGISTRY_TOKEN`` — optional bearer token (A9/C18: env or
  per-machine gitignored secrets only — never committed, never logged).
* ``PYCROFLOW_REGISTRY_BUFFER`` — path of the on-disk write buffer
  (default ``registry_buffer.sqlite`` in the working directory).

The client is the WP-3 ``BufferedRegistryClient``: writes land in a durable
SQLite buffer and a background thread replays them, so a registry outage
never stalls or fails a run on the instrument PC. The factory itself never
raises — any setup problem logs a warning and disables registry use.
"""

from __future__ import annotations

import os

from loguru import logger


def registry_client_from_env(*, buffer_path: str | None = None):
    """Build a ``BufferedRegistryClient`` from the environment.

    Parameters
    ----------
    buffer_path : str or None
        Overrides the ``PYCROFLOW_REGISTRY_BUFFER`` env var / default.

    Returns
    -------
    object or None
        The buffered client, or None when ``PAINT_REGISTRY_URL`` is unset,
        the ``picasso-registry`` client is not installed, or construction
        fails — callers treat None as "registry disabled".
    """
    url = os.environ.get("PAINT_REGISTRY_URL")
    if not url:
        logger.info(
            "registry: PAINT_REGISTRY_URL unset; registry writes disabled"
        )
        return None
    try:
        from picasso_registry.buffered_client import BufferedRegistryClient
    except Exception as exc:  # ImportError or a broken install
        logger.warning(
            "registry: picasso-registry client unavailable ({!r}); "
            "registry writes disabled",
            exc,
        )
        return None
    token = os.environ.get("PAINT_REGISTRY_TOKEN")
    buf = buffer_path or os.environ.get(
        "PYCROFLOW_REGISTRY_BUFFER", "registry_buffer.sqlite"
    )
    try:
        client = BufferedRegistryClient(url, buffer_path=buf, token=token)
    except Exception as exc:  # never let registry setup break a run
        logger.warning(
            "registry: could not start the registry client ({!r}); "
            "registry writes disabled",
            exc,
        )
        return None
    logger.info("registry: writes -> {}", url)
    return client


# Short HTTP timeout for the one-shot synchronous setup_config registration,
# so an unreachable-but-configured registry can't stall run start (overridable
# via PYCROFLOW_REGISTRY_SYNC_TIMEOUT). The registry library defaults to 10s.
DEFAULT_SYNC_TIMEOUT_S = 3.0


def _sync_timeout_from_env() -> float:
    """Resolve the synchronous-client HTTP timeout (seconds).

    ``PYCROFLOW_REGISTRY_SYNC_TIMEOUT`` overrides the default; a missing,
    empty, non-numeric, or non-positive value falls back to
    :data:`DEFAULT_SYNC_TIMEOUT_S`.
    """
    raw = os.environ.get("PYCROFLOW_REGISTRY_SYNC_TIMEOUT")
    if not raw:
        return DEFAULT_SYNC_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        logger.warning(
            "registry: ignoring non-numeric "
            "PYCROFLOW_REGISTRY_SYNC_TIMEOUT={!r}",
            raw,
        )
        return DEFAULT_SYNC_TIMEOUT_S
    return value if value > 0 else DEFAULT_SYNC_TIMEOUT_S


def sync_registry_client_from_env():
    """Build a *synchronous* ``RegistryClient`` from the environment.

    Reads the same ``PAINT_REGISTRY_URL`` / ``PAINT_REGISTRY_TOKEN`` as
    :func:`registry_client_from_env`, but returns the plain, blocking client
    rather than the fire-and-forget ``BufferedRegistryClient``.

    This is for the handful of calls that must read a server-decided id back
    synchronously — chiefly ``register_setup_config`` (content-hash dedup can
    return an id different from any client-stamped one, which the buffered
    client discards). Run-logging stays on the buffered client; this is a
    one-shot at run start.

    The client is given a **short HTTP timeout** (``PYCROFLOW_REGISTRY_SYNC_TIMEOUT``
    seconds, default ``DEFAULT_SYNC_TIMEOUT_S``) rather than the library's 10s
    default: this call sits on the run-start path (and, from the GUI, the GUI
    thread), so a configured-but-unreachable registry must fail fast and let
    the caller fall back to inline stamping instead of stalling the run. The
    full registry timeout would re-introduce exactly the run-start stall the
    buffered client exists to avoid.

    Returns
    -------
    object or None
        The synchronous client, or None when ``PAINT_REGISTRY_URL`` is unset,
        the ``picasso-registry`` client is not installed, or construction
        fails — callers treat None as "no synchronous registry".
    """
    url = os.environ.get("PAINT_REGISTRY_URL")
    if not url:
        return None
    try:
        from picasso_registry.client import RegistryClient
    except Exception as exc:  # ImportError or a broken install
        logger.warning(
            "registry: picasso-registry client unavailable ({!r}); "
            "synchronous registry disabled",
            exc,
        )
        return None
    token = os.environ.get("PAINT_REGISTRY_TOKEN")
    timeout = _sync_timeout_from_env()
    try:
        return RegistryClient(url, timeout=timeout, token=token)
    except Exception as exc:  # never let registry setup break a run
        logger.warning(
            "registry: could not start the synchronous client ({!r}); "
            "synchronous registry disabled",
            exc,
        )
        return None
