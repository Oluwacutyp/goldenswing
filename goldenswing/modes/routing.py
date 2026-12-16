"""Phase→playbook routing: measured, not believed.

The owner's architecture principle: *the bot must know what works best
in situations and phases — and the phase decides the playbook.*  This
module makes that a measurement, not an opinion:

1. ``build_matrix`` slices an EXISTING shadow book (every signal
   simulated standalone) by (phase at the signal bar × playbook) and
   reports trades / win rate / avg R per cell.
2. ``derive_route_table`` turns the matrix into muting rules: a cell
   whose measured avg R is negative on at least ``MUTE_MIN_N`` trades
   is muted — signals of that playbook in that phase are capped just
   below the golden threshold, so they are visible but never traded.
   Cells with less data are left alone: absence of evidence is not
   evidence, in either direction.

Honesty note: the matrix is computed from the same window it then
routes on (that is the Phase-5 method — derive the table from the
shadow book, re-backtest with it on).  The routing on/off comparison
is therefore IN-SAMPLE evidence about the routing mechanism, not
out-of-sample proof.  MODES.md says so, in those words.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from numbers import Real

from ..golden.detector import PLAYBOOKS, playbook_of

#: Minimum sample before a losing cell may be muted.  Below this the
#: cell is reported but never routed on.
MUTE_MIN_N = 30

#: Phase groups for the matrix: the AMD machine's eight raw labels
#: collapse to the owner's five situations + bases + unknown.
_PHASE_GROUPS = {
    "accumulation": "accumulation",
    "distribution": "distribution",
    "consolidation": "consolidation",
    "manipulation": "manipulation",
    "expansion_up": "expansion",
    "expansion_down": "expansion",
    "trend_up": "trend",
    "trend_down": "trend",
    "unknown": "unknown",
}

PHASE_GROUPS = ("accumulation", "distribution", "consolidation",
                "manipulation", "expansion", "trend", "unknown")


def _finite(v) -> float | None:
    """Finite float or None — a huge int (10**400) is corrupt,
    not an OverflowError escaping math.isfinite."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _cap_below(threshold: float) -> float:
    """Score cap strictly inside (0, threshold): threshold - 1 for
    the normal gate, half the gate when the gate itself is <= 1,
    and one ULP below when threshold - 1 == threshold in float
    (huge gates, where the old cap muted nothing while the cell
    still read muted)."""
    if threshold <= 1.0:
        return threshold / 2.0
    cap = threshold - 1.0
    return cap if cap < threshold else math.nextafter(threshold, 0.0)


def phase_group(raw: str | None) -> str:
    """Group a raw AMD phase label for the routing matrix."""
    if not isinstance(raw, str):
        return "unknown"
    return _PHASE_GROUPS.get(raw, "unknown")


@dataclass(frozen=True)
class CellStats:
    n: int = 0
    win_rate: float = 0.0     # %
    avg_r: float = 0.0
    total_r: float = 0.0


def build_matrix(outcomes, states) -> dict[tuple[str, str], CellStats]:
    """Slice shadow-book outcomes by (phase group × playbook).

    ``outcomes`` are harness Outcomes (each signal simulated
    standalone); ``states`` are the featured MarketStates the signals
    were scanned from — the phase is the AMD label AT the signal bar,
    and the playbook is the detector's own ``playbook_of`` definition,
    so the matrix and the router can never drift apart.
    """
    agg: dict[tuple[str, str], list[float]] = {}
    if not isinstance(states, (list, tuple)) or not states \
            or outcomes is None \
            or isinstance(outcomes, (str, bytes, dict)):
        # States are indexed by signal position: a generator /
        # string / dict has no honest slot for a signal bar.
        return {}
    try:
        outcomes = list(outcomes)
    except TypeError:
        return {}
    for o in outcomes:
        # A negative index must not wrap to the LAST state (phase
        # misattributed from the future), an out-of-range index or a
        # corrupt R is absent — one NaN outcome used to poison the
        # cell avg to NaN, and NaN < 0 is False, silently un-muting
        # a measured losing cell.
        idx = getattr(getattr(o, "signal", None), "index", None)
        if isinstance(idx, bool) or not isinstance(idx, int) \
                or not 0 <= idx < len(states):
            continue
        st = states[idx]
        if st is None:
            continue
        r = getattr(o, "r_net", None)
        if isinstance(r, bool) or not isinstance(r, Real):
            # A string R ("-1.5") was coerced into the matrix and
            # muted cells on fabricated stats.
            continue
        r = _finite(r)
        if r is None:
            continue
        kind = getattr(o.signal, "kind", None)
        if not isinstance(kind, str) or not kind:
            continue
        features = getattr(st, "features", None)
        if features is None:
            raw = None
        elif not hasattr(getattr(features, "phase", None), "phase"):
            # A corrupt feature read is absent, not "unknown"
            # phase evidence (features=None is the honest absent).
            continue
        else:
            raw = features.phase.phase
        try:
            playbook = playbook_of(st, kind)
        except (AttributeError, TypeError, ValueError):
            continue
        if not isinstance(playbook, str) or not playbook:
            continue
        key = (phase_group(raw), playbook)
        agg.setdefault(key, []).append(r)
    cells: dict[tuple[str, str], CellStats] = {}
    for key, rs in agg.items():
        # Scaled mean: 40 x -1e308 overflows a plain sum/mean to
        # -inf, and a non-finite avg_r silently un-muted the loser.
        scale = max(abs(r) for r in rs)
        avg = (scale * (math.fsum(r / scale for r in rs) / len(rs))
               if scale > 0 else 0.0)
        total = avg * len(rs)
        if not math.isfinite(total):
            total = math.copysign(1.7976931348623157e308, total)
        cells[key] = CellStats(
            n=len(rs),
            win_rate=sum(1 for r in rs if r > 0) / len(rs) * 100.0,
            avg_r=float(avg),
            total_r=float(total))
    return cells


@dataclass(frozen=True)
class RouteTable:
    """Muting rules derived from a measured matrix.

    ``cap_for`` is the duck-typed hook the detector calls: it returns
    the score cap for a (phase, playbook) pair, or None when the pair
    is not muted.  The cap sits one point below the golden threshold
    (59 vs 60) — the same "visible but never a Golden Swing" pattern
    as the Phase-4 MTF veto.
    """

    cells: dict = field(default_factory=dict)
    muted: frozenset = frozenset()
    min_n: int = MUTE_MIN_N
    cap: float = 59.0
    golden_threshold: float = 60.0

    def __post_init__(self):
        # A non-finite cap is no cap at all while the cell still
        # reads muted; a cap at/above the golden threshold
        # mutes nothing while reading muted.  Junk muted
        # entries (unknown phase vocabulary) can never match
        # honestly — phase_group only ever returns PHASE_GROUPS.
        # Frozen + copied cells: mutating the caller's dict (or
        # table.cap = nan after construction) used to rewrite the
        # measured table under the detector.
        thr = _finite(self.golden_threshold)
        object.__setattr__(
            self, "golden_threshold",
            thr if thr is not None and thr > 0 else 60.0)
        cap = _finite(self.cap)
        object.__setattr__(
            self, "cap",
            cap if cap is not None and 0 < cap < self.golden_threshold
            else _cap_below(self.golden_threshold))
        if isinstance(self.min_n, bool) \
                or not isinstance(self.min_n, int) or self.min_n < 1:
            object.__setattr__(self, "min_n", MUTE_MIN_N)
        object.__setattr__(
            self, "cells",
            dict(self.cells) if isinstance(self.cells, dict) else {})
        muted = self.muted
        if isinstance(muted, (str, bytes, dict)):
            muted = ()
        try:
            entries = list(muted)
        except TypeError:
            entries = []
        object.__setattr__(self, "muted", frozenset(
            (k[0], k[1]) for k in entries
            if isinstance(k, (tuple, list)) and len(k) == 2
            and k[0] in PHASE_GROUPS
            and isinstance(k[1], str) and k[1]))

    def cap_for(self, phase_raw: str | None, playbook: str) -> float | None:
        if not isinstance(playbook, str):
            return None
        if (phase_group(phase_raw), playbook) in self.muted:
            # Re-validate at call time: a forged cap (object
            # __setattr__ past the frozen gate) must not un-mute.
            thr = _finite(self.golden_threshold)
            thr = thr if thr is not None and thr > 0 else 60.0
            cap = _finite(self.cap)
            if cap is None or not 0 < cap < thr:
                cap = _cap_below(thr)
            return cap
        return None


def derive_route_table(cells: dict[tuple[str, str], CellStats],
                       min_n: int = MUTE_MIN_N,
                       golden_threshold: float = 60.0) -> RouteTable:
    """Mute exactly the cells that are measured losers with enough
    sample: avg R < 0 AND n >= min_n.  Nothing else is touched."""
    if isinstance(min_n, bool) or not isinstance(min_n, int) or min_n < 1:
        min_n = MUTE_MIN_N
    thr = _finite(golden_threshold)
    golden_threshold = thr if thr is not None and thr > 0 else 60.0
    cells = cells if isinstance(cells, dict) else {}
    muted = frozenset(
        key for key, c in cells.items()
        if isinstance(key, tuple) and len(key) == 2
        and key[0] in PHASE_GROUPS
        and isinstance(key[1], str) and key[1]
        and isinstance(getattr(c, "n", None), int)
        and not isinstance(c.n, bool)
        and c.n >= min_n
        and (_finite(getattr(c, "avg_r", None)) or 0.0) < 0.0)
    cap = _cap_below(golden_threshold)
    return RouteTable(cells=dict(cells), muted=muted, min_n=min_n,
                      cap=cap, golden_threshold=golden_threshold)


def matrix_rows(cells: dict[tuple[str, str], CellStats]):
    """Full (phase × playbook) grid for reporting — observed cells
    plus explicit empty cells, in stable order."""
    cells = cells if isinstance(cells, dict) else {}
    for ph in PHASE_GROUPS:
        for pb in PLAYBOOKS:
            yield ph, pb, cells.get((ph, pb), CellStats())
