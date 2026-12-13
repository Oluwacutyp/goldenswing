"""Trend / momentum — the family's measurement core
(MarketSituation Pass 7b, SPEC §6.1).

The behavior: directional continuation as a STATE, not a
pattern.  A trend is a relationship fact — the formation
timeframe's structure direction WITH the trigger timeframe's
participation — and momentum is the market's follow-through
quality: displacement sustained by closes, or momentum
decaying into absorption (price moving without progressing —
the follow-through being eaten).  Two hypotheses, one trend
sequence:

    impulse ──▶ pullback (holds the impulse's structure)
                    │
                    ├── LTF structure turn ──▶ IMPULSE PULLBACK
                    ├── formation close beyond the impulse
                    │   origin ──▶ INVALIDATED (the trend
                    │   claim died on its own timeframe)
                    └── too deep / too old ──▶ EXPIRED

    momentum_acceleration is a per-bar continuation read on
    the same trend state: velocity rising through a stated
    percentile of its own distribution while closes accept
    beyond the last confirmed swing.

Measurement discipline (the situation engine's honesty law,
inherited): the trend STATE is read from the MarketSituation
(per-TF bias / structure phase / relationship kinds — the
playbook layer owns that read, live/trend_momentum's sibling
in playbooks/); THIS module is the pure bar math the
situation does not carry — structure swings, momentum
quality, velocity — computed with the desk's own organs'
formulas (multitf.find_swings for structure, the Wilder ATR
construction build_tf_state uses, displacement's body/wick
doctrine for displacement closes), so a read here can never
disagree with the situation engine on identical bars.

Phase is read from STRUCTURE, never from an EMA: the
impulse is a close beyond a confirmed swing; the pullback's
life and death are closes against confirmed swings.

Distinctness (SPEC §6 discipline): ``trendline_retest`` and
the ``fvg_*`` playbooks are LEVEL-RETURN patterns (price
comes back to a drawn level / gap and reacts).  This family
reads no level: its trigger is the momentum state
transition — the pullback's structure turn on the trigger
clock — and its invalidation is the trend's structural
death point, not a level's far edge.  ``momentum_
acceleration`` is not a breakout playbook either: it fires
only inside an already-established trend state whose
velocity is rising through its own distribution — a
breakout in a non-trend state is another family's ground
(or nobody's).

Every read is causal: the state at bar ``j`` is a function
of bars ``<= j`` only (swings are confirmed fractal swings —
a swing at position p is known only from bar p + SWING_N;
the trigger read at formation bar j uses only trigger bars
closed by formation bar j's close).  Judged by what was
observable at the time, never hindsight.
"""
from __future__ import annotations

import bisect
import math

import numpy as np
import pandas as pd

from . import multitf
from .displacement import DISP_BODY_WICK_MIN

#: The family's formation clocks (SPEC §6.1: formation on
#: the horizon TF — H4 intraday / D1 swing; trigger one TF
#: down).  M15/M5 formations belong to the scalp sleeve's
#: own clocks; H1-formed trend reads are the roster's home
#: ground, not this family's.
FORMATION_TFS: tuple[str, ...] = ("D1", "H4")

#: Trigger clock one step down from each formation clock.
#: The entry transacts on the trigger clock (the LTF turn
#: IS the entry event), so ENTRY == TRIGGER for this
#: family — stated here, not assumed downstream.
TRIGGER_TF_DOWN: dict[str, str] = {"D1": "H4", "H4": "H1"}

#: The inverse ladder: the formation clock a scan on this
#: trigger clock belongs to (the runner's threading reads
#: it — a scan on H1 is an H4-formed trend read, a scan on
#: H4 is a D1-formed one).
FORMATION_TF_UP: dict[str, str] = {
    v: k for k, v in TRIGGER_TF_DOWN.items()}

#: The clock above each formation clock (the relationship
#: context pair; D1 has none — it is the stack's top).
ABOVE_TF: dict[str, str | None] = {"D1": None, "H4": "D1"}

#: Bar durations, for causal cross-clock slicing (a trigger
#: bar is visible at a formation bar's close only when the
#: trigger bar itself has closed by then).
TF_DELTAS: dict[str, pd.Timedelta] = {
    "D1": pd.Timedelta(days=1), "H4": pd.Timedelta(hours=4),
    "H1": pd.Timedelta(hours=1), "M30": pd.Timedelta(minutes=30),
    "M15": pd.Timedelta(minutes=15), "M5": pd.Timedelta(minutes=5),
    "M1": pd.Timedelta(minutes=1),
}

#: Confirmed-swing geometry on the formation clock — the
#: situation engine's own swing_n (build_tf_state), so the
#: family's structure read IS the situation's structure
#: read on identical bars.
SWING_N = 3

#: Minor-swing geometry on the trigger clock: the LTF turn
#: is a minor structure shift (the fractal n=2 geometry the
#: desk's BW/minor reads use) — the pullback's own clock
#: turning, not the formation clock's major swings.
TRIGGER_SWING_N = 2

#: The structural stop sits this far beyond the defended
#: swing (the desk's standing buffer scale —
#: playbooks/range_regime.STOP_BUFFER_ATR, the vol
#: family's coil stops): the invalidation PRICE is the
#: structure point; this is only the execution buffer
#: around it, never a fixed-distance stop.
STOP_BUFFER_ATR = 0.25

#: A counter-move is a PULLBACK of the impulse leg inside
#: this retrace band (fraction of the leg, extreme to
#: extreme).  Shallower is a pause (the leg is still
#: extending — the acceleration read's ground); deeper has
#: consumed the leg the trend claim stands on.
MIN_RETRACE_FRAC = 0.15
MAX_RETRACE_FRAC = 0.85

#: Formation bars a pullback may run without turning
#: before the sequence is spent (the thesis is the turn;
#: a pullback that never turns is a reversal in progress).
MAX_PULLBACK_BARS = 12

#: Momentum quality is read over this trailing formation
#: window (velocity / efficiency / displacement closes).
MOMENTUM_WINDOW = 8

#: Velocity: ATR-normalised close velocity over this many
#: formation bars (the situation schema's velocity_atr
#: construction — close displacement per bar, in ATR).
VELOCITY_BARS = 6

#: The trailing window a velocity read is percentiled
#: against (its OWN distribution — SPEC §6.1's stated
#: construction for the acceleration hypothesis).
VELOCITY_DIST_WINDOW = 100

#: Acceleration requires velocity at or above this
#: percentile of its own trailing distribution.
VELOCITY_PERCENTILE = 80.0

#: Minimum velocity samples before a percentile is a
#: measurement rather than a guess (absent stays absent).
VELOCITY_MIN_SAMPLES = 20

#: Momentum state words (this module's vocabulary, carried
#: on every signal / arm record the family produces).
MOMENTUM_SUSTAINED = "sustained"
MOMENTUM_DECAYING = "decaying"
MOMENTUM_ABSORBED = "absorbed"


# ------------------------------------------------------------------
# series preparation (the organs' own formulas, per bar)
# ------------------------------------------------------------------

class PreparedFrame:
    """One frame's detector series, prepared once per scan.

    ATR is build_tf_state's own construction (multitf's
    Wilder ATR14 — EWMA alpha=1/14 — with the too-short
    fallback to the plain TR mean), evaluated causally per
    bar, so this module's ATR at bar ``j`` equals the
    situation engine's on the frame truncated at ``j``.
    Swings are multitf.find_swings over the full frame; a
    swing at position ``p`` is only READ at bars
    ``>= p + swing_n`` (its confirmation bar) — the
    no-lookahead rule find_swings itself is built on.
    """

    def __init__(self, frame: pd.DataFrame, *,
                 swing_n: int = SWING_N):
        self.frame = frame
        try:
            self.swing_n = int(swing_n) \
                if not isinstance(swing_n, bool) else SWING_N
        except (TypeError, ValueError, OverflowError):
            self.swing_n = SWING_N
        if self.swing_n < 1:
            self.swing_n = SWING_N
        try:
            cols = [frame[k].to_numpy(dtype=float)
                    for k in ("open", "high", "low", "close")]
            if len({len(a) for a in cols}) != 1:
                raise ValueError("ragged frame")
            self.o, self.h, self.l, self.c = \
                [a.astype(float, copy=True) for a in cols]
            self.n = len(self.c)
        except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
            # Missing/string/ragged columns: an absent frame,
            # never a crash in the scan.
            self.o = self.h = self.l = self.c = np.zeros(0)
            self.n = 0
        if self.n:
            # A corrupt bar (non-finite, non-positive, inverted,
            # body outside its range) is absent — all-NaN — so it
            # can neither fabricate momentum nor poison ATR /
            # velocity for every later bar.  Clean frames are
            # byte-identical.
            sound = (np.isfinite(self.o) & np.isfinite(self.h)
                     & np.isfinite(self.l) & np.isfinite(self.c)
                     & (self.o > 0) & (self.h > 0)
                     & (self.l > 0) & (self.c > 0)
                     & (self.h >= self.l))
            for arr in (self.o, self.h, self.l, self.c):
                arr[~sound] = np.nan
        self._finite_c = np.concatenate(
            [[0], np.cumsum(np.isfinite(self.c))])
        self._finite_h = np.concatenate(
            [[0], np.cumsum(np.isfinite(self.h))])
        self._finite_l = np.concatenate(
            [[0], np.cumsum(np.isfinite(self.l))])
        prev_c = np.concatenate(([self.c[0]], self.c[:-1])) \
            if self.n else np.zeros(0)
        tr = np.maximum(
            self.h - self.l,
            np.maximum(np.abs(self.h - prev_c),
                       np.abs(self.l - prev_c))) \
            if self.n else np.zeros(0)
        wilder = pd.Series(tr).ewm(
            alpha=1.0 / 14, adjust=False, min_periods=14
        ).mean().to_numpy(dtype=float, copy=True) if self.n \
            else np.zeros(0)
        for j in range(min(13, self.n)):
            if not np.isfinite(wilder[j]):
                finite = tr[:j + 1][np.isfinite(tr[:j + 1])]
                wilder[j] = float(np.mean(finite)) \
                    if len(finite) else np.nan
        self._atr = wilder
        try:
            highs, lows = multitf.find_swings(
                pd.Series(self.h), pd.Series(self.l),
                self.swing_n)
        except Exception:  # noqa: BLE001 — malformed frame
            highs, lows = [], []  # degrades to absent swings
        self.swing_highs: list[tuple[int, float]] = list(highs)
        self.swing_lows: list[tuple[int, float]] = list(lows)
        # Swing positions for bisect reads (swings_known was
        # a full-list filter per call); None when a source
        # is not position-sorted — the filter stays truth.
        self._swing_pos: dict[bool, list[int] | None] = {}
        for is_high, src in ((True, self.swing_highs),
                             (False, self.swing_lows)):
            pos = [p for p, _v in src]
            self._swing_pos[is_high] = pos \
                if pos == sorted(pos) else None
        # Body-domination precomputed per direction with
        # the identical elementwise arithmetic body_dominated
        # used per call (121k calls in one M15 scan).
        # Corrupt bars are all-NaN, so every comparison is
        # False exactly as the per-call finite check read.
        if self.n:
            body = self.c - self.o
            wick = (self.h - np.maximum(self.o, self.c)) \
                + (np.minimum(self.o, self.c) - self.l)
            thresh = DISP_BODY_WICK_MIN * np.maximum(wick, 0.0)
            finite = np.isfinite(self.c)
            self._body_dom = {
                1: finite & (body > 0) & (body >= thresh),
                -1: finite & (body < 0) & (-body >= thresh),
            }
        else:
            self._body_dom = {1: np.zeros(0, dtype=bool),
                              -1: np.zeros(0, dtype=bool)}
        self._vel_cache: dict[tuple[int, int], float | None] = {}
        self._vpct_cache: dict[tuple[int, int], float | None] = {}
        # Startup-sim 2026-12-13: _latest_impulse re-derived
        # every swing break + extreme + momentum read for
        # EVERY scan bar (86s warm on realistic H1/H4, 74s
        # family H4/D1 — tick pump blind for minutes).
        # Break bars/origins are fixed per swing; candidates
        # are precomputed once, newest break first, and the
        # per-j read + momentum read are cached.  Selection
        # is identical: max break_bar, ties to direction +1
        # then swing order (the old walk's strict-> rule).
        self._mom_cache: dict[tuple[int, int], dict] = {}
        self._impulse_cache: dict[int, dict | None] = {}
        self._impulse_cands: list | None = None

    # -- per-bar reads --------------------------------------

    def atr(self, j: int) -> float | None:
        if not 0 <= j < self.n:
            return None
        value = float(self._atr[j])
        return value if math.isfinite(value) else None

    def body_dominated(self, j: int, direction: int) -> bool:
        """The displacement doctrine's candle read
        (DISP_BODY_WICK_MIN): the bar's body in
        ``direction`` is at least 1.5x its total wick."""
        if type(j) is int and type(direction) is int \
                and direction in (1, -1):
            return bool(self._body_dom[direction][j]) \
                if 0 <= j < self.n else False
        if direction not in (1, -1) \
                or isinstance(direction, bool) \
                or isinstance(j, bool) \
                or not isinstance(j, (int, np.integer)) \
                or not 0 <= j < self.n:
            return False
        return bool(self._body_dom[direction][j])

    def swings_known(self, j: int, *, highs: bool
                     ) -> list[tuple[int, float]]:
        """Confirmed swings READABLE at bar ``j``: swing
        position + swing_n <= j (the confirmation rule)."""
        src = self.swing_highs if highs else self.swing_lows
        pos = self._swing_pos[bool(highs)]
        if pos is None:
            return [(p, v) for p, v in src
                    if p + self.swing_n <= j]
        # Sorted positions: readable swings are a prefix.
        cut = bisect.bisect_right(pos, j - self.swing_n)
        return src[:cut]

    def velocity(self, j: int, direction: int) -> float | None:
        """ATR-normalised close velocity in ``direction``
        over VELOCITY_BARS ending at ``j`` (signed: positive
        = progressing with the direction)."""
        if isinstance(direction, bool) or direction not in (1, -1) or isinstance(j, bool) \
                or not isinstance(j, (int, np.integer)):
            return None
        key = (j, direction)
        if key in self._vel_cache:
            return self._vel_cache[key]
        value: float | None = None
        atr = self.atr(j)
        if atr and atr > 0 and 0 <= j - VELOCITY_BARS \
                and j < self.n \
                and np.isfinite(self.c[j]) \
                and np.isfinite(self.c[j - VELOCITY_BARS]):
            value = float(
                (self.c[j] - self.c[j - VELOCITY_BARS])
                * direction / (VELOCITY_BARS * atr))
            if not np.isfinite(value):
                value = None
        self._vel_cache[key] = value  # type: ignore[assignment]
        return value

    def velocity_percentile(self, j: int,
                            direction: int) -> float | None:
        """Where bar ``j``'s velocity sits in its own
        trailing distribution (VELOCITY_DIST_WINDOW values
        ending at ``j``) — reader/indicators'
        rolling_percentile formula, as the vol core's
        bandwidth percentile.  None below the sample floor:
        an unmeasured percentile is absent, never guessed."""
        if isinstance(direction, bool) or direction not in (1, -1) or isinstance(j, bool) \
                or not isinstance(j, (int, np.integer)) \
                or not 0 <= j < self.n:
            return None
        key = (j, direction)
        if key in self._vpct_cache:
            return self._vpct_cache[key]
        pct: float | None = None
        values: list[float] = []
        start = max(VELOCITY_BARS, j - VELOCITY_DIST_WINDOW + 1)
        for i in range(start, j + 1):
            v = self.velocity(i, direction)
            if v is not None:
                values.append(v)
        if len(values) >= VELOCITY_MIN_SAMPLES:
            current = self.velocity(j, direction)
            if current is not None:
                pct = 100.0 * float(np.mean(
                    np.asarray(values) <= current))
        self._vpct_cache[key] = pct
        return pct

    # -- momentum quality -----------------------------------

    def momentum_at(self, j: int, direction: int) -> dict:
        """The follow-through quality read at bar ``j`` in
        ``direction``: net progress vs path (efficiency),
        velocity, and displacement-close counts over the
        trailing MOMENTUM_WINDOW bars.

        - ``sustained``: real net progress (>= 1 ATR over
          the window) at trend efficiency, with at least as
          many displacement closes FOR as against — the
          displacement is being sustained by closes.
        - ``absorbed``: churn — movement without progress
          (|net| <= 0.3 ATR at low efficiency), or counter
          displacement closes dominating while net progress
          dies: the follow-through is being absorbed.
        - ``decaying``: progress exists but the quality is
          fading between the two — evidence, weighed by the
          hypotheses, never a silent middle.
        """
        out = {"state": MOMENTUM_DECAYING, "net_atr": None,
               "efficiency": None, "velocity": None,
               "disp_for": 0, "disp_against": 0,
               "window": 0}
        if isinstance(direction, bool) or direction not in (1, -1) or isinstance(j, bool) \
                or not isinstance(j, (int, np.integer)) \
                or not 0 <= j < self.n:
            return out
        # Pure read of this prepared frame: cached (the
        # impulse walk re-asks the same extreme bar for
        # every later scan bar).  Copies in/out so a caller
        # mutating its dict cannot poison the cache.
        key = (int(j), int(direction))
        hit = self._mom_cache.get(key)
        if hit is not None:
            return dict(hit)
        result = self._momentum_at_compute(int(j), int(direction),
                                           out)
        self._mom_cache[key] = dict(result)
        return result

    def _momentum_at_compute(self, j: int, direction: int,
                             out: dict) -> dict:
        w = min(MOMENTUM_WINDOW, j)
        atr = self.atr(j)
        out["window"] = int(w)
        if atr is None or atr <= 0 or w < 2 \
                or self._finite_c[j + 1] - self._finite_c[j - w] \
                != w + 1:
            return out
        net = float((self.c[j] - self.c[j - w]) * direction
                    / atr)
        path = float(np.sum(np.abs(np.diff(
            self.c[j - w:j + 1])))) / atr
        eff = abs(net) / path if path > 0 else 0.0
        disp_for = sum(1 for i in range(j - w + 1, j + 1)
                       if self.body_dominated(i, direction))
        disp_against = sum(1 for i in range(j - w + 1, j + 1)
                           if self.body_dominated(i, -direction))
        out.update({"net_atr": net, "efficiency": float(eff),
                    "velocity": self.velocity(j, direction),
                    "disp_for": int(disp_for),
                    "disp_against": int(disp_against)})
        if net >= 1.0 and eff >= 0.30 \
                and disp_for >= disp_against:
            out["state"] = MOMENTUM_SUSTAINED
        elif (abs(net) <= 0.30 and eff < 0.20) or (
                disp_against >= disp_for + 2 and net <= 0.30):
            out["state"] = MOMENTUM_ABSORBED
        return out


# ------------------------------------------------------------------
# cross-clock visibility
# ------------------------------------------------------------------


_CLOCK_OK: dict = {}


def _clock_ok(index) -> bool:
    """Monotonic + NaT-free, memoised per index object: the
    scan asks per bar, and an O(n) check per bar is O(n^2)
    on a real window.  Index objects are immutable."""
    key = id(index)
    hit = _CLOCK_OK.get(key)
    if hit is not None and hit[0] is index:
        return hit[1]
    # A non-datetime index is NOT a clock: the old reading
    # let RangeIndex frames through and the visibility
    # helpers fell back to the LAST bar — lookahead.
    ok = isinstance(index, pd.DatetimeIndex) \
        and not index.hasnans \
        and index.is_monotonic_increasing
    if len(_CLOCK_OK) > 64:
        _CLOCK_OK.clear()
    _CLOCK_OK[key] = (index, ok)
    return ok


_INDEX_NS: dict = {}


def _index_ns(index):
    """The index as int64 ns (UTC for tz-aware), memoised
    per index object — cross-clock visibility is an
    integer searchsorted, not a Timestamp construction
    plus a pandas search per bar.  None when the index
    is not a usable clock."""
    return _index_clock(index)[0]


def _index_clock(index):
    """(ns array, tz-aware?) memoised per index object
    (perf4: one dict probe for both facts the visibility
    helpers need, instead of _clock_ok + _index_ns +
    index.tz per call).  (None, False) when the index is
    not a usable clock — _clock_ok's exact gate."""
    key = id(index)
    hit = _INDEX_NS.get(key)
    if hit is not None and hit[0] is index:
        return hit[1]
    ns = None
    tz_aware = False
    if isinstance(index, pd.DatetimeIndex) \
            and not index.hasnans \
            and index.is_monotonic_increasing:
        try:
            ns = index.asi8
            # The cached array is shared: a caller writing into
            # it would poison every later visibility read.
            ns.setflags(write=False)
            tz_aware = index.tz is not None
        except Exception:  # noqa: BLE001 — not a clock
            ns = None
            tz_aware = False
    if len(_INDEX_NS) > 64:
        _INDEX_NS.clear()
    clock = (ns, tz_aware)
    _INDEX_NS[key] = (index, clock)
    return clock


def _visible_ns(frame, idx):
    """(ns array, tz-aware?) for a usable frame/index, or
    None — _visible_index's exact gate, integer form."""
    try:
        if isinstance(idx, bool) \
                or not isinstance(idx, (int, np.integer)):
            return None
        ns, tz_aware = _index_clock(frame.index)
        if ns is None or not 0 <= idx < len(ns):
            return None
        return ns, tz_aware
    except Exception:  # noqa: BLE001 — degenerate = absent
        return None


def _visible_index(frame, idx):
    """A usable bar index + a monotonic, NaT-free DatetimeIndex,
    or None.  An unsorted/NaT clock makes searchsorted a
    lookahead machine — absent, never guessed."""
    try:
        if frame is None or len(frame) == 0:
            return None
        if isinstance(idx, bool) \
                or not isinstance(idx, (int, np.integer)) \
                or not 0 <= idx < len(frame):
            return None
        index = frame.index
        if not _clock_ok(index):
            return None
        return index
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return None


def last_visible_bar(f_frame: pd.DataFrame, f_idx: int,
                     t_frame: pd.DataFrame, *,
                     formation_tf: str,
                     trigger_tf: str) -> int:
    """The last trigger-frame bar CLOSED by formation bar
    ``f_idx``'s close (bar end = index + the TF's delta).
    -1 when none is closed yet.  Non-datetime indices (a
    research frame without a clock) fall back to the
    trigger frame's last bar — the caller's fixtures carry
    real clocks wherever causality is being pinned."""
    if formation_tf not in TF_DELTAS \
            or trigger_tf not in TF_DELTAS:
        return -1
    fast_f = _visible_ns(f_frame, f_idx)
    fast_t = _visible_ns(t_frame, 0)
    if fast_f is not None and fast_t is not None \
            and fast_f[1] == fast_t[1]:
        bound = int(fast_f[0][f_idx]) \
            + TF_DELTAS[formation_tf].value \
            - TF_DELTAS[trigger_tf].value
        if abs(bound) < 2 ** 62:
            return int(np.searchsorted(
                fast_t[0], bound, side="right")) - 1
    if _visible_index(f_frame, f_idx) is None \
            or _visible_index(t_frame, 0) is None:
        return -1
    f_idx_ts = f_frame.index[f_idx]
    t_index = t_frame.index
    if not isinstance(f_idx_ts, pd.Timestamp) \
            or not isinstance(t_index, pd.DatetimeIndex):
        return len(t_frame) - 1
    f_end = f_idx_ts + TF_DELTAS[formation_tf]
    # ends <= f_end  <=>  t_index <= f_end - t_delta:
    # search the index itself instead of building a
    # shifted copy of it on every call (O(n) per bar).
    try:
        bound = f_end - TF_DELTAS[trigger_tf]
    except Exception:  # noqa: BLE001 — bound underflow
        return -1
    return int(t_index.searchsorted(bound, side="right")) - 1


def last_formation_bar(t_frame: pd.DataFrame, m: int,
                       f_frame: pd.DataFrame, *,
                       formation_tf: str,
                       trigger_tf: str) -> int:
    """The last formation-frame bar CLOSED by trigger bar
    ``m``'s close — the scan direction's visibility rule
    (the family scans on the trigger clock; the formation
    state it reads is the last formation bar that had
    closed when the trigger bar closed).  -1 when no
    formation bar has closed yet.  Same non-datetime
    fallback as last_visible_bar."""
    if formation_tf not in TF_DELTAS \
            or trigger_tf not in TF_DELTAS:
        return -1
    fast_t = _visible_ns(t_frame, m)
    fast_f = _visible_ns(f_frame, 0)
    if fast_t is not None and fast_f is not None \
            and fast_t[1] == fast_f[1]:
        bound = int(fast_t[0][m]) \
            + TF_DELTAS[trigger_tf].value \
            - TF_DELTAS[formation_tf].value
        if abs(bound) < 2 ** 62:
            return int(np.searchsorted(
                fast_f[0], bound, side="right")) - 1
    if _visible_index(t_frame, m) is None \
            or _visible_index(f_frame, 0) is None:
        return -1
    t_ts = t_frame.index[m]
    f_index = f_frame.index
    if not isinstance(t_ts, pd.Timestamp) \
            or not isinstance(f_index, pd.DatetimeIndex):
        return len(f_frame) - 1
    t_end = t_ts + TF_DELTAS[trigger_tf]
    # ends <= t_end  <=>  f_index <= t_end - formation
    # delta: search the index itself instead of building
    # a shifted copy of it on every call (O(n) per bar —
    # 8000 M15 bars x the H1 index in one warmup scan).
    try:
        bound = t_end - TF_DELTAS[formation_tf]
    except Exception:  # noqa: BLE001 — bound underflow
        return -1
    return int(f_index.searchsorted(bound, side="right")) - 1


def first_bar_after(f_frame: pd.DataFrame, f_idx: int,
                    t_frame: pd.DataFrame, *,
                    formation_tf: str,
                    trigger_tf: str) -> int:
    """The first trigger-frame bar that OPENS at or after
    formation bar ``f_idx``'s close — the pullback window's
    first trigger bar (the extreme bar itself is formation
    ground; the turn hunt starts when it has closed)."""
    if formation_tf not in TF_DELTAS \
            or trigger_tf not in TF_DELTAS:
        return len(t_frame) if t_frame is not None else 0
    fast_f = _visible_ns(f_frame, f_idx)
    fast_t = _visible_ns(t_frame, 0)
    if fast_f is not None and fast_t is not None \
            and fast_f[1] == fast_t[1]:
        bound = int(fast_f[0][f_idx]) \
            + TF_DELTAS[formation_tf].value
        if abs(bound) < 2 ** 62:
            return int(np.searchsorted(
                fast_t[0], bound, side="left"))
    if _visible_index(f_frame, f_idx) is None \
            or _visible_index(t_frame, 0) is None:
        return len(t_frame) if t_frame is not None else 0
    f_idx_ts = f_frame.index[f_idx]
    t_index = t_frame.index
    if not isinstance(f_idx_ts, pd.Timestamp) \
            or not isinstance(t_index, pd.DatetimeIndex):
        return 0
    f_end = f_idx_ts + TF_DELTAS[formation_tf]
    return int(t_index.searchsorted(f_end, side="left"))


# ------------------------------------------------------------------
# the trend sequence: impulse -> pullback -> turn / death / expiry
# ------------------------------------------------------------------

def _impulse_candidates(prep: PreparedFrame) -> list:
    """Every swing-break candidate of this frame, newest
    break first: (break_bar, direction, break_level,
    origin_pos, origin_price).  A swing's first break close
    and its origin (last opposite swing confirmed by the
    break) are fixed facts of the frame — the old walk
    re-derived them, plus the leg extreme and momentum
    read, for EVERY scan bar and EVERY known swing
    (86s warmup on realistic H1/H4, 2026-12-13 sim).
    Tie order matches the old selection exactly: break_bar
    descending, direction +1 before -1, swing order."""
    if prep._impulse_cands is not None:
        return prep._impulse_cands
    cands = []
    for d_order, d in enumerate((1, -1)):
        swing_src = prep.swing_highs if d > 0 else prep.swing_lows
        origin_src = prep.swing_lows if d > 0 else prep.swing_highs
        swing_pos = prep._swing_pos[d > 0]
        origin_pos = prep._swing_pos[d < 0]
        for idx, (p, level) in enumerate(swing_src):
            # First close beyond this swing after it was
            # confirmed and before the next swing on the
            # same side was confirmed (that swing replaces
            # it as the level to break).
            start = p + prep.swing_n
            if swing_pos is not None:
                nxt = bisect.bisect_right(swing_pos, p)
                stop = swing_pos[nxt] + prep.swing_n \
                    if nxt < len(swing_pos) else prep.n
            else:
                later = [q for (q, _v) in swing_src if q > p]
                stop = min(later) + prep.swing_n if later else prep.n
            stop = min(stop, prep.n)
            if start >= stop:
                continue
            hits = (prep.c[start:stop] - level) * d > 0
            if not bool(hits.any()):
                continue
            b = start + int(np.argmax(hits))
            if origin_pos is not None:
                cut = bisect.bisect_right(
                    origin_pos, b - prep.swing_n)
                if cut == 0:
                    continue
                o_pos, o_price = origin_src[cut - 1]
            else:
                origins = [(q, v) for (q, v) in origin_src
                           if q + prep.swing_n <= b]
                if not origins:
                    continue
                o_pos, o_price = origins[-1]
            cands.append((b, d_order, idx, d, level,
                          o_pos, o_price))
    cands.sort(key=lambda c: (-c[0], c[1], c[2]))
    prep._impulse_cands = [
        (b, d, level, o_pos, o_price)
        for (b, _o, _i, d, level, o_pos, o_price) in cands]
    return prep._impulse_cands


def _latest_impulse(prep: PreparedFrame, j: int) -> dict | None:
    """The most recent impulse leg readable at bar ``j``:
    a formation close beyond the then-last confirmed swing
    in direction d, whose origin is the last confirmed
    opposite swing known at the break, and whose follow-
    through at its extreme read SUSTAINED (a break without
    sustained follow-through is drift, not an impulse —
    the sequence never starts).  A later opposing break
    supersedes: the walk keeps only the newest leg whose
    direction still owns the structure at ``j``.

    Candidates arrive newest-break-first, so the FIRST
    sustained candidate at ``j`` is exactly the old walk's
    max-break_bar winner; the rest are never evaluated."""
    if j in prep._impulse_cache:
        hit = prep._impulse_cache[j]
        return None if hit is None else {
            **hit, "momentum_at_extreme":
            dict(hit["momentum_at_extreme"])}
    best: dict | None = None
    for (b, d, level, o_pos, o_price) in _impulse_candidates(prep):
        if b > j:
            continue
        # The extreme of the leg through j.
        seg = prep.h[b:j + 1] if d > 0 else prep.l[b:j + 1]
        fin = prep._finite_h if d > 0 else prep._finite_l
        n_fin = fin[j + 1] - fin[b]
        if n_fin == 0:
            continue
        if n_fin == len(seg):
            e = b + int(np.argmax(seg)) if d > 0 \
                else b + int(np.argmin(seg))
        else:
            e = b + int(np.nanargmax(seg)) if d > 0 \
                else b + int(np.nanargmin(seg))
        extreme = float(prep.h[e]) if d > 0 \
            else float(prep.l[e])
        if (extreme - o_price) * d <= 0:
            continue
        # Momentum is read at the leg's extreme CLOSE,
        # not at the price-extreme bar: the bar after a
        # top opens at the top, so its high can edge out
        # the true extreme while its close already
        # belongs to the pullback — reading momentum
        # there would judge the leg by its first
        # counter bar.  Geometry keeps the price
        # extreme; the momentum bar rides alongside.
        cseg = prep.c[b:j + 1]
        n_fin_c = prep._finite_c[j + 1] - prep._finite_c[b]
        if n_fin_c == 0:
            continue
        if n_fin_c == len(cseg):
            e_c = b + int(np.argmax(cseg)) if d > 0 \
                else b + int(np.argmin(cseg))
        else:
            e_c = b + int(np.nanargmax(cseg)) if d > 0 \
                else b + int(np.nanargmin(cseg))
        mom = prep.momentum_at(e_c, d)
        if mom["state"] != MOMENTUM_SUSTAINED:
            continue
        best = {"direction": d, "break_bar": int(b),
                "break_level": float(level),
                "origin_pos": int(o_pos),
                "origin_price": float(o_price),
                "extreme_bar": int(e),
                "extreme_price": extreme,
                "momentum_bar": int(e_c),
                "leg": float(abs(extreme - o_price)),
                "momentum_at_extreme": mom}
        break
    prep._impulse_cache[j] = None if best is None else {
        **best, "momentum_at_extreme":
        dict(best["momentum_at_extreme"])}
    return best


def _counter_sustained(prep: PreparedFrame, imp: dict,
                       j: int) -> bool:
    """Did the pullback itself displace AGAINST the trend —
    sustained counter follow-through (the pullback is a
    counter-impulse, the trend's follow-through absorbed
    by the other side)?  Measured over the pullback span:
    counter progress at trend efficiency covering most of
    the leg, on displacement closes."""
    d = imp["direction"]
    # The pullback span starts at the leg's extreme CLOSE
    # (the momentum bar): the price-extreme bar can be the
    # pullback's own first bar (it opens at the extreme),
    # and spanning from its close would erase the drop's
    # first formation bar from the counter measure.
    e = imp.get("momentum_bar", imp["extreme_bar"])
    if j <= e:
        return False
    atr = prep.atr(j)
    if atr is None or atr <= 0:
        return False
    if prep._finite_c[j + 1] - prep._finite_c[e] != j - e + 1:
        return False
    drop = float((prep.c[e] - prep.c[j]) * d) / atr
    path = float(np.sum(np.abs(np.diff(prep.c[e:j + 1])))) / atr
    if path <= 0:
        return False
    eff = drop / path
    counter = sum(1 for i in range(e + 1, j + 1)
                  if prep.body_dominated(i, -d))
    leg_atr = imp["leg"] / atr
    return bool(eff >= 0.50 and drop >= 0.60 * leg_atr
                and counter >= 2)


def _trigger_turn(prep_f: PreparedFrame, prep_t: PreparedFrame,
                  imp: dict, j: int, m: int, *,
                  formation_tf: str,
                  trigger_tf: str) -> dict | None:
    """The pullback's turn on the trigger clock, evaluated
    AT trigger bar ``m`` (the scan bar — the turn must be
    THIS bar's close; a turn bars ago is history the entry
    missed): after the pullback's trigger-clock extreme,
    the first confirmed minor swing (TRIGGER_SWING_N) in
    the trend's direction forms, and bar ``m`` closes
    beyond it.  The minor structure turned; the close is
    the entry."""
    d = imp["direction"]
    if m < 0 or m >= prep_t.n:
        return None
    start = first_bar_after(
        prep_f.frame, imp["extreme_bar"], prep_t.frame,
        formation_tf=formation_tf, trigger_tf=trigger_tf)
    if start > m:
        return None
    window = prep_t.l[start:m + 1] if d > 0 \
        else prep_t.h[start:m + 1]
    if len(window) == 0:
        return None
    if not np.any(np.isfinite(window)):
        return None
    x = start + (int(np.nanargmin(window)) if d > 0
                 else int(np.nanargmax(window)))
    # Confirmed minor swings in the trend's direction
    # formed at or after the pullback extreme bar.
    src = prep_t.swing_highs if d > 0 else prep_t.swing_lows
    levels = [(p, v) for (p, v) in src
              if p >= x and p + prep_t.swing_n <= m]
    if not levels:
        return None
    p, level = levels[-1]
    if (prep_t.c[m] - level) * d <= 0:
        return None
    # The turn close must be the FIRST close beyond that
    # swing since it was confirmed (no stale turns).
    for k in range(p + prep_t.swing_n, m):
        if (prep_t.c[k] - level) * d > 0:
            return None
    return {"bar": int(m), "swing_pos": int(p),
            "swing_price": float(level),
            "extreme_bar": int(x),
            "close": float(prep_t.c[m])}


def sequence_at(prep_f: PreparedFrame, prep_t: PreparedFrame,
                j: int, m: int, *, formation_tf: str,
                trigger_tf: str) -> dict | None:
    """The family's trend-sequence read as of formation bar
    ``j`` / trigger bar ``m`` (both causal: formation bars
    <= j, trigger bars <= m, and ``m`` no later than the
    last trigger bar closed by formation bar ``j``).

    Returns None when no impulse sequence is live at ``j``;
    otherwise a dict with ``phase``:

    - ``impulse``: the leg is live and no qualifying
      pullback has formed yet (pause or still extending);
    - ``pullback``: a qualifying pullback is in progress,
      structure intact, awaiting the trigger turn;
    - ``triggered``: trigger bar ``m`` IS the turn close
      (``event_bar`` == m; the hypothesis' entry bar);
    - ``invalidated``: a formation close beyond the
      impulse origin during the pullback — the trend claim
      died on its declaring timeframe (``break_bar``);
    - ``expired``: the pullback ran past its age or depth
      bound without turning — spent, no hypothesis.

    Plus the impulse geometry (origin / extreme / leg /
    break), the pullback read (extreme, depth fraction,
    counter-sustained flag) and, when triggered, the turn.
    The most recent impulse owns the read.
    """
    if isinstance(j, bool) or not isinstance(j, (int, np.integer)) \
            or j < 1 or j >= prep_f.n:
        return None
    imp = _latest_impulse(prep_f, j)
    if imp is None:
        return None
    d = imp["direction"]
    e = imp["extreme_bar"]
    out: dict = {"impulse": imp, "direction": d,
                 "phase": "impulse", "pullback": None,
                 "turn": None, "break_bar": None}
    if e >= j:
        return out
    # Pullback geometry through j (extremes for depth,
    # closes for the structural death test).
    if d > 0:
        p_idx = e + int(np.nanargmin(
            prep_f.l[e + 1:j + 1])) + 1 \
            if j > e else e
        p_price = float(prep_f.l[p_idx])
    else:
        p_idx = e + int(np.nanargmax(
            prep_f.h[e + 1:j + 1])) + 1 \
            if j > e else e
        p_price = float(prep_f.h[p_idx])
    if not np.isfinite(p_price):
        return out
    depth = float((imp["extreme_price"] - p_price) * d
                  / imp["leg"]) if imp["leg"] > 0 else 0.0
    if not np.isfinite(depth):
        return out
    out["pullback"] = {
        "extreme_bar": int(p_idx), "extreme_price": p_price,
        "depth_frac": depth,
        "counter_sustained": _counter_sustained(prep_f, imp, j)}
    # Structural death: a formation CLOSE beyond the
    # impulse origin during the pullback.
    for k in range(e + 1, j + 1):
        if (prep_f.c[k] - imp["origin_price"]) * d < 0:
            out["phase"] = "invalidated"
            out["break_bar"] = int(k)
            return out
    if depth < MIN_RETRACE_FRAC:
        return out                      # a pause, not a pullback
    if depth > MAX_RETRACE_FRAC or (j - e) > MAX_PULLBACK_BARS:
        out["phase"] = "expired"
        return out
    out["phase"] = "pullback"
    # The turn, on the trigger clock, at the scan bar.
    if m >= 0:
        turn = _trigger_turn(prep_f, prep_t, imp, j, m,
                             formation_tf=formation_tf,
                             trigger_tf=trigger_tf)
        if turn is not None:
            # The pullback entry must sit on the pullback's
            # side of the impulse extreme — a turn close
            # already beyond the extreme is the leg
            # extending (the acceleration read's ground),
            # not a pullback entry.
            if (turn["close"] - imp["extreme_price"]) * d < 0:
                out["phase"] = "triggered"
                out["turn"] = turn
    return out


# ------------------------------------------------------------------
# geometry (the hypotheses' tradable shape)
# ------------------------------------------------------------------

def pullback_geometry(prep_f: PreparedFrame, seq: dict,
                      turn: dict, *, at_bar: int) -> dict:
    """The impulse-pullback trade: entry at the trigger
    turn's close (the trigger clock's price — the entry
    transacts where the turn printed); stop beyond the
    pullback's defended swing on the FORMATION clock (the
    pullback extreme — a formation close beyond it after
    the turn is the structure break that kills the trend
    claim) plus the standing buffer; targets the impulse
    extreme first (the retest the continuation must win),
    then the leg's measured projection from the extreme —
    each kept only when actually ahead of the entry."""
    try:
        imp = seq["impulse"]
        d = imp["direction"]
        entry = float(turn["close"])
        defended = float(seq["pullback"]["extreme_price"])
        extreme = float(imp["extreme_price"])
        leg = float(imp["leg"])
        origin = float(imp["origin_price"])
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return {"entry": 0.0, "stop": 0.0, "targets": [],
                "atr": 0.0, "defended_swing": 0.0,
                "origin_price": 0.0}
    if isinstance(d, bool) or d not in (1, -1) or not all(
            np.isfinite(v) and v > 0
            for v in (entry, defended, extreme, leg, origin)):
        return {"entry": 0.0, "stop": 0.0, "targets": [],
                "atr": 0.0, "defended_swing": 0.0,
                "origin_price": 0.0}
    # ATR at the read bar only — the old last-bar fallback read
    # a FUTURE bar's ATR when at_bar was unmeasurable.
    atr = prep_f.atr(at_bar) or 0.0
    raw = [extreme, float(extreme + d * leg)]
    targets = [t for t in raw
               if np.isfinite(t) and t > 0 and (t - entry) * d > 0]
    return {
        "entry": entry,
        "stop": float(defended - d * STOP_BUFFER_ATR * atr),
        "targets": targets,
        "atr": float(atr),
        "defended_swing": defended,
        "origin_price": origin,
    }


def acceleration_at(prep_f: PreparedFrame, j: int) -> dict | None:
    """The momentum-acceleration read at formation bar
    ``j``: velocity at/above VELOCITY_PERCENTILE of its own
    trailing distribution AND rising, momentum sustained,
    and a FRESH acceptance — a close beyond the last
    confirmed swing in the trend's direction within the
    last two bars, every close since holding beyond it.
    Direction comes from the fresh break itself.  None
    when any leg is unmeasured or unmet (the situation's
    participation gate is the playbook layer's)."""
    if isinstance(j, bool) or not isinstance(j, (int, np.integer)) \
            or j < 2 or j >= prep_f.n \
            or not np.isfinite(prep_f.c[j]):
        return None
    for d in (1, -1):
        mom = prep_f.momentum_at(j, d)
        if mom["state"] != MOMENTUM_SUSTAINED:
            continue
        pct = prep_f.velocity_percentile(j, d)
        if pct is None or pct < VELOCITY_PERCENTILE:
            continue
        v_now = prep_f.velocity(j, d)
        v_prev = prep_f.velocity(j - 3, d) if j >= 3 else None
        if v_now is None or v_prev is None or not v_now > v_prev:
            continue
        swings = prep_f.swings_known(
            j, highs=(d > 0))
        if not swings:
            continue
        s_pos, s_price = swings[-1]
        # Fresh break: the first close beyond the swing
        # happened at j-1 or j, and no close since fell
        # back beyond it.
        b = None
        for k in range(max(s_pos + prep_f.swing_n, j - 1),
                       j + 1):
            if (prep_f.c[k] - s_price) * d > 0:
                b = k
                break
        if b is None:
            continue
        if any((prep_f.c[k] - s_price) * d <= 0
               for k in range(b, j + 1)):
            continue
        # The leg being extended: from the last confirmed
        # opposite swing before the broken one to the
        # broken swing itself.
        opp = [(p, v) for (p, v) in prep_f.swings_known(
            j, highs=(d < 0)) if p < s_pos]
        if not opp:
            continue
        o_pos, o_price = opp[-1]
        leg = float(abs(s_price - o_price))
        if leg <= 0:
            continue
        atr = prep_f.atr(j)
        if atr is None:
            continue
        entry = float(prep_f.c[j])
        # Slice S4 (audit §4(b)): the ladder is named in the
        # signal — TP1 is the leg's measured projection, TP2
        # the projection extended by one more leg (entry +
        # 2x leg, the measured-move continuation, using the
        # leg already measured — no new number).  TP3 is the
        # open runner (the harness ladder's trail); the
        # runner lives while velocity stays >= 80th
        # percentile and momentum stays sustained — the
        # negation of the playbook's own invalidation terms.
        return {
            "direction": d, "bar": int(j),
            "velocity": float(v_now),
            "velocity_percentile": float(pct),
            "momentum": mom,
            "broken_swing": {"pos": int(s_pos),
                             "price": float(s_price)},
            "origin": {"pos": int(o_pos), "price": o_price},
            "leg": leg,
            "entry": entry,
            "stop": float(s_price - d * STOP_BUFFER_ATR * atr),
            "targets": [float(entry + d * leg),
                        float(entry + d * 2.0 * leg)],
            "atr": float(atr),
        }
    return None
