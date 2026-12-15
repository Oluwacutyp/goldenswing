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
    if not outcomes or not states:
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
        if isinstance(r, bool):
            continue
        try:
            r = float(r)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(r):
            continue
        raw = st.features.phase.phase if st.features is not None else None
        key = (phase_group(raw), playbook_of(st, o.signal.kind))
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


@dataclass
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
        if isinstance(self.golden_threshold, bool) \
                or not isinstance(self.golden_threshold,
                                  (int, float)) \
                or not math.isfinite(self.golden_threshold) \
                or self.golden_threshold <= 0:
            self.golden_threshold = 60.0
        if isinstance(self.cap, bool) \
                or not isinstance(self.cap, (int, float)) \
                or not math.isfinite(self.cap) or self.cap <= 0 \
                or self.cap >= self.golden_threshold:
            self.cap = (self.golden_threshold - 1.0
                        if self.golden_threshold > 1.0
                        else self.golden_threshold / 2.0)
        try:
            self.muted = frozenset(
                k for k in self.muted
                if isinstance(k, tuple) and len(k) == 2
                and k[0] in PHASE_GROUPS
                and isinstance(k[1], str) and k[1])
        except TypeError:
            self.muted = frozenset()

    def cap_for(self, phase_raw: str | None, playbook: str) -> float | None:
        if not isinstance(playbook, str):
            return None
        if (phase_group(phase_raw), playbook) in self.muted:
            return self.cap
        return None


def derive_route_table(cells: dict[tuple[str, str], CellStats],
                       min_n: int = MUTE_MIN_N,
                       golden_threshold: float = 60.0) -> RouteTable:
    """Mute exactly the cells that are measured losers with enough
    sample: avg R < 0 AND n >= min_n.  Nothing else is touched."""
    if isinstance(min_n, bool) or not isinstance(min_n, int) or min_n < 1:
        min_n = MUTE_MIN_N
    if isinstance(golden_threshold, bool) \
            or not isinstance(golden_threshold, (int, float)) \
            or not math.isfinite(golden_threshold) \
            or golden_threshold <= 0:
        golden_threshold = 60.0
    cells = cells if isinstance(cells, dict) else {}
    muted = frozenset(
        key for key, c in cells.items()
        if isinstance(key, tuple) and len(key) == 2
        and key[0] in PHASE_GROUPS
        and isinstance(key[1], str) and key[1]
        and isinstance(getattr(c, "n", None), int)
        and not isinstance(c.n, bool)
        and c.n >= min_n
        and isinstance(getattr(c, "avg_r", None), (int, float))
        and not isinstance(c.avg_r, bool)
        and math.isfinite(c.avg_r) and c.avg_r < 0.0)
    # Cap strictly inside (0, threshold): threshold - 1 for the
    # normal gate, half the gate when the gate itself is <= 1
    # (threshold - 1 would be <= 0, no cap at all).
    cap = (golden_threshold - 1.0 if golden_threshold > 1.0
           else golden_threshold / 2.0)
    return RouteTable(cells=dict(cells), muted=muted, min_n=min_n,
                      cap=cap, golden_threshold=golden_threshold)


def matrix_rows(cells: dict[tuple[str, str], CellStats]):
    """Full (phase × playbook) grid for reporting — observed cells
    plus explicit empty cells, in stable order."""
    cells = cells if isinstance(cells, dict) else {}
    for ph in PHASE_GROUPS:
        for pb in PLAYBOOKS:
            yield ph, pb, cells.get((ph, pb), CellStats())
