"""Simulate per-step liquid volumes across a compiled Run Sequence.

Pure helpers (no hardware, no Qt) that walk a compiled fluid protocol and track,
after every fluid step, how much liquid sits **in the sample chamber**, how much
has gone to **waste**, and how much has been **drawn from each reservoir**. The
sample curve is the critical one: a run that keeps injecting reagent without
extracting it (a mis-set top-up, an ``extractionfactor < 1``) steadily fills the
chamber and can overflow the well.

The volume bookkeeping mirrors :func:`PycroFlow.protocols.timing.estimate_volumes`
exactly, so the two never disagree:

* an ``inject`` of ``volume`` from ``reservoir_id`` draws ``volume`` from that
  reservoir and sends ``extractionfactor × volume`` to waste; what stays in the
  chamber is the difference, ``volume × (1 − extractionfactor)``. A normal
  flow-through inject (``extractionfactor = 1``) nets zero chamber change (it
  exchanges the liquid); a keep-it-in top-up (``extractionfactor = 0``) adds the
  whole volume.
* a ``pump_out`` of ``volume`` sends ``extractionfactor × volume`` to waste and
  removes exactly that from the chamber.

The chamber is modelled as a tank clamped at a **floor of zero**: a strong
extraction (``extractionfactor > 1``, used to fully clear the chamber between
rounds) just empties it and then pulls air — it cannot drive the level negative.
So the level oscillates between empty and the kept-in top-up volume, and only an
un-extracted inject (a low ``extractionfactor`` top-up, or an open well where
nothing is withdrawn) makes it climb toward overflow.
* ``flush`` and ``air_chase`` carry no resolvable volume here (the wash volume
  lives in the design, not the entry; the air chase stops at the needle and
  never enters the chamber), so they are **net-zero** for the sample — the same
  omission ``estimate_volumes`` makes. Coordination / imaging steps change
  nothing.

The entry's own ``extractionfactor`` wins when it sets one; otherwise the fluid
``parameters['extractionfactor']`` applies (default 1).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: Matches the imager-round token the builder puts in fluid signal values
#: (``'done flushing img-2'`` → round 2). ``img-dark-N`` dark-frame signals do
#: NOT match (``img-`` is followed by ``dark``, not a digit), so they are
#: excluded from the round markers.
_ROUND_TOKEN_RE = re.compile(r"img-(\d+)\b")


@dataclass
class VolumeTrace:
    """Cumulative volumes after each fluid step of a compiled protocol.

    Every list is aligned to the fluid ``protocol_entries`` and prefixed with
    the starting state, so it has ``len(entries) + 1`` points: index ``0`` is
    the state before any step, index ``i + 1`` the state after entry ``i``.

    Attributes
    ----------
    sample : list of float
        Volume in the sample chamber (µl), starting at ``sample_initial``.
    waste : list of float
        Cumulative volume sent to waste (µl).
    reservoirs : dict of int to list of float
        Per reservoir id, the cumulative volume drawn from it (µl).
    labels : list of str
        A short label per step (``'3: inject'``), length ``len(entries)``.
    sample_initial : float
        Starting chamber volume.
    sample_capacity : float or None
        The configured maximum chamber volume, if any (for overflow checks).
    """

    sample: list[float] = field(default_factory=list)
    waste: list[float] = field(default_factory=list)
    reservoirs: dict[int, list[float]] = field(default_factory=dict)
    labels: list[str] = field(default_factory=list)
    sample_initial: float = 0.0
    sample_capacity: float | None = None

    @property
    def sample_peak(self) -> float:
        """The highest sample-chamber volume reached (µl)."""
        return max(self.sample) if self.sample else self.sample_initial

    @property
    def peak_index(self) -> int:
        """Step index (0-based into ``labels``) at which the peak is reached.

        ``-1`` when the peak is the starting volume (before any step).
        """
        if not self.sample:
            return -1
        peak = max(self.sample)
        return self.sample.index(peak) - 1

    def overflow_amount(self) -> float:
        """How far the peak exceeds the capacity (µl); ``0`` if it fits / unset."""
        if self.sample_capacity is None:
            return 0.0
        return max(0.0, self.sample_peak - self.sample_capacity)


def _entry_ef(entry, default_ef):
    """The extraction factor for one entry: its own, else the fluid default."""
    ef = entry.get("extractionfactor")
    try:
        return float(ef) if ef is not None else default_ef
    except (TypeError, ValueError):
        return default_ef


def simulate_volumes(
    protocol, *, sample_initial=0.0, sample_capacity=None
) -> VolumeTrace:
    """Trace sample / waste / per-reservoir volumes across a compiled protocol.

    Parameters
    ----------
    protocol : dict
        A compiled Run Sequence protocol
        (``{'fluid': {'protocol_entries': [...], 'parameters': {...}}}``).
    sample_initial : float, optional
        Volume already in the sample chamber at the start, µl (default 0).
    sample_capacity : float or None, optional
        Maximum chamber volume, µl — stored on the trace for overflow checks;
        it does not clamp the simulation.

    Returns
    -------
    VolumeTrace
        Cumulative volumes after every fluid step (see :class:`VolumeTrace`).
        A protocol with no fluid subsystem yields a trace holding only the
        starting state.
    """
    try:
        sample_initial = float(sample_initial or 0.0)
    except (TypeError, ValueError):
        sample_initial = 0.0
    trace = VolumeTrace(
        sample=[sample_initial],
        waste=[0.0],
        reservoirs={},
        labels=[],
        sample_initial=sample_initial,
        sample_capacity=sample_capacity,
    )
    fluid = (protocol or {}).get("fluid")
    if not isinstance(fluid, dict):
        return trace
    entries = fluid.get("protocol_entries") or []
    params = fluid.get("parameters") or {}
    try:
        default_ef = float(params.get("extractionfactor", 1))
    except (TypeError, ValueError):
        default_ef = 1.0

    sample = sample_initial
    waste = 0.0
    # Pre-seed every reservoir ever injected so each series spans all steps.
    for entry in entries:
        if isinstance(entry, dict) and entry.get("$type") == "inject":
            rid = entry.get("reservoir_id")
            trace.reservoirs.setdefault(rid, [0.0])
    drawn = {rid: 0.0 for rid in trace.reservoirs}

    for i, entry in enumerate(entries):
        if isinstance(entry, dict):
            type_ = entry.get("$type")
            try:
                vol = float(entry.get("volume") or 0)
            except (TypeError, ValueError):
                vol = 0.0
            if type_ == "inject" and vol:
                ef = _entry_ef(entry, default_ef)
                rid = entry.get("reservoir_id")
                drawn[rid] = drawn.get(rid, 0.0) + vol
                waste += ef * vol
                # Clamp at empty: a strong extraction just pulls air once the
                # chamber is dry, it can't make the level negative.
                sample = max(0.0, sample + vol - ef * vol)
            elif type_ == "pump_out" and vol:
                ef = _entry_ef(entry, default_ef)
                waste += ef * vol
                sample = max(0.0, sample - ef * vol)
            label = "{}: {}".format(i, type_ or "?")
        else:
            label = "{}: ?".format(i)
        trace.labels.append(label)
        trace.sample.append(sample)
        trace.waste.append(waste)
        for rid, series in trace.reservoirs.items():
            series.append(drawn.get(rid, 0.0))
    return trace


def round_boundaries(protocol):
    """Fluid-step indices that start each imager round, for x-axis major ticks.

    Reads the imager-round token (``img-<N>``) the builder embeds in fluid
    signal values and returns the first fluid-step index that references each
    round. Dark-frame rounds (``img-dark-<N>``) are ignored. Designs that use no
    such tokens (e.g. non-Exchange) yield an empty list.

    Parameters
    ----------
    protocol : dict
        A compiled Run Sequence protocol.

    Returns
    -------
    list of (int, str)
        ``(step_index, label)`` per round in round order, label ``'R<n>'``
        (1-based). Empty when no round tokens are present.
    """
    fluid = (protocol or {}).get("fluid")
    if not isinstance(fluid, dict):
        return []
    first_index = {}
    for i, entry in enumerate(fluid.get("protocol_entries") or []):
        if not isinstance(entry, dict):
            continue
        value = entry.get("value")
        if not isinstance(value, str):
            continue
        match = _ROUND_TOKEN_RE.search(value)
        if match:
            rnd = int(match.group(1))
            first_index.setdefault(rnd, i)
    return [
        (first_index[rnd], "R{}".format(rnd + 1))
        for rnd in sorted(first_index)
    ]
