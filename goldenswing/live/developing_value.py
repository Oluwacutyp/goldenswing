"""Developing value area — the §6.3 EXTENSION of
``live/volume_profile.py`` (MarketSituation Pass 7c).

The desk's value layer today describes COMPLETED value:
``volume_profile`` over a finished window, and the day
object's prior-day VA.  The auction/value family needs
value as it BUILDS — the developing (intraday, cumulative)
value area: POC / VAH / VAL recomputed causally over the
current trading day's bars as each new bar prints, so the
migration of value (the auction re-pricing itself, or
refusing to) is a measurable series rather than a story.

This module is that computation, and it is the SHARED
value-state layer: the situation's ``location.value``
carries its current state (the runner builds it here),
the auction/value family reads its per-bar history here,
and Pass 7d's mean-reversion family will read the same
state — one implementation of developing value, never a
private re-derivation per family.

Construction parity is a pinned contract: the histogram
is ``volume_profile``'s own (24 bins over the slice's
range, each bar's volume spread uniformly across the
bins its range touches, value area = the top bins
holding 70% of volume), so the developing state at a
day's last bar EQUALS ``volume_profile(day)`` on the
same bars — a test pins it.  Day boundaries are the
desk's own (``day_context.trading_day_key`` — the NY
trading day), so the family's "today" is the day
object's "today".

VOLUME PROVENANCE, named never dressed: MT5's ``volume``
column is TICK VOLUME (the count of ticks per bar), not
traded volume — ``volume_profile``'s docstring has always
said so.  Every state this module returns carries
``volume_basis = "tick_volume"`` and every journal record
the family writes repeats it: the profile is a tick-
activity profile, and its levels are read as such.

Absent stays absent (the situation engine's honesty
law): a day with fewer than MIN_BARS bars, a flat range
or zero volume yields ``status`` naming why and None
levels — never a synthesized POC.
"""
from __future__ import annotations

import bisect
import math

import numpy as np
import pandas as pd

from . import day_context
from .volume_profile import MIN_BARS, PROFILE_BINS, VALUE_AREA_PCT, _strict_float
from .volume_profile import profile_histogram as _shared_histogram
from .volume_profile import profile_histogram_arrays as _shared_histogram_arrays

#: The volume basis of every profile in this engine:
#: MT5's volume column is tick volume.  Named on every
#: state and every journal record that carries a value
#: read (see the module docstring).
VOLUME_BASIS = "tick_volume"

#: The family's clocks (SPEC §6.3): the developing area
#: builds on the day's H1 bars; the auction family's
#: trigger clock is M15.  Stated here because the value
#: layer is where the day's bars are defined.
FORMATION_TF = "H1"
TRIGGER_TF = "M15"

#: An HVN (high-volume node) is a local-maximum bin
#: holding at least this share of the POC bin's volume —
#: a real shelf of activity, not a rounding bump.
HVN_MIN_SHARE = 0.50

#: An LVN (low-volume node) is a local-minimum bin
#: holding at most this share of the POC bin's volume,
#: flanked by HVNs on BOTH sides — thin air price can
#: traverse fast, with a shelf behind and a shelf ahead
#: (the traversal hypothesis's geometry, SPEC §6.3).
LVN_MAX_SHARE = 0.35

#: Migration dead-band, in bin widths: an edge or POC
#: that moved less than this between consecutive bars
#: reads "steady", not a direction — bin re-spanning as
#: the day's range grows makes sub-band moves arithmetic,
#: not auction facts.
MIGRATION_DEADBAND_BINS = 0.25


# ------------------------------------------------------------------
# histogram + value area (volume_profile's construction, verbatim)
# ------------------------------------------------------------------

def profile_histogram(frame: pd.DataFrame, *,
                      bins: int = PROFILE_BINS):
    """(centers, bin_vol, edges) for ``frame`` — the exact
    binning ``volume_profile`` computes, by delegation to
    its shared core (24 bins over the frame's range; each
    bar's volume spread uniformly across the bins its
    range touches, nearest bin when narrower than the bin
    spacing).  None when the frame cannot carry a profile
    (the caller names the status).  One construction, so
    the developing state at a day's last bar EQUALS
    ``volume_profile(day)`` — including narrow bars."""
    hist, _status = _shared_histogram(frame, bins=bins)
    return hist


def value_area(centers: np.ndarray, bin_vol: np.ndarray, *,
               va_pct: float = VALUE_AREA_PCT) -> dict:
    """POC / VAH / VAL from a histogram — ``volume_profile``'s
    accumulation (top bins by volume until the value-area
    share is held), so the two modules can never disagree
    on the same histogram.  A degenerate histogram reads
    absent (None levels), never an arbitrary bin."""
    absent = {"poc": None, "vah": None, "val": None}
    va_pct = _strict_float(va_pct)
    if va_pct is None:
        return absent
    centers_raw, bin_vol_raw = np.asarray(centers), np.asarray(bin_vol)
    if centers_raw.dtype.kind not in "fiu" \
            or bin_vol_raw.dtype.kind not in "fiu":
        return absent
    try:
        centers = centers_raw.astype(float)
        bin_vol = bin_vol_raw.astype(float)
    except Exception:  # noqa: BLE001 - lying array subclass
        return absent
    if centers.ndim != 1 or bin_vol.ndim != 1 \
            or len(centers) == 0 \
            or len(centers) != len(bin_vol) \
            or not np.isfinite(centers).all() \
            or not np.isfinite(bin_vol).all() \
            or (bin_vol < 0).any() \
            or (centers <= 0).any() \
            or (len(centers) > 1
                and (np.diff(centers) <= 0).any()) \
            or not 0.0 < va_pct <= 1.0:
        return absent
    total = float(bin_vol.sum())
    if not math.isfinite(total) or total <= 0:
        return absent
    return _value_area_core(centers, bin_vol, total, va_pct)


def _value_area_core(centers, bin_vol, total, va_pct):
    # The accumulation itself (perf4 split): callers that
    # already hold a validated histogram (the developing
    # series) skip re-validating 24 bins per bar; the
    # arithmetic — numpy total/argmax/argsort, list
    # accumulation in argsort order — is verbatim.
    poc_idx = int(np.argmax(bin_vol))
    poc = float(centers[poc_idx])
    # POC bin anchors the VA (volume_profile's construction):
    # tied volumes otherwise exclude the argmax bin from the
    # top-bins VA, leaving poc outside [val, vah].
    order = [poc_idx] + [int(i) for i in np.argsort(bin_vol)[::-1]
                         if int(i) != poc_idx]
    # List reads (perf3): identical accumulation order and
    # max/min values, no fancy-index copy for the VA prices.
    vol_list = bin_vol.tolist()
    centers_list = centers.tolist()
    vah = val = None
    acc = 0.0
    for idx in order:
        if acc >= total * va_pct:
            break
        price = centers_list[idx]
        vah = price if vah is None or price > vah else vah
        val = price if val is None or price < val else val
        acc += vol_list[idx]
    return {"poc": poc,
            "vah": float(vah) if vah is not None else poc,
            "val": float(val) if val is not None else poc}


def nodes(centers: np.ndarray, bin_vol: np.ndarray,
          edges: np.ndarray) -> dict:
    """High / low volume nodes from a histogram.

    Extrema are read on PLATEAU-MERGED runs (consecutive
    equal-volume bins are one shelf, read at its middle
    bin): an HVN is a run that is a local maximum holding
    >= HVN_MIN_SHARE of the POC bin's volume; an LVN is a
    run that is a local minimum holding <= LVN_MAX_SHARE,
    with an HVN run on both sides — its ``below_hvn`` /
    ``above_hvn`` are those shelves' prices (the
    traversal's near and far nodes)."""
    raw = [np.asarray(v) for v in (centers, bin_vol, edges)]
    if any(a.dtype.kind not in "fiu" for a in raw):
        return {"hvns": [], "lvns": []}
    centers, bin_vol, edges = (a.astype(float) for a in raw)
    if centers.ndim != 1 or bin_vol.ndim != 1 \
            or edges.ndim != 1 or len(bin_vol) == 0 \
            or len(centers) != len(bin_vol) \
            or len(edges) != len(bin_vol) + 1 \
            or not np.isfinite(centers).all() \
            or not np.isfinite(bin_vol).all() \
            or not np.isfinite(edges).all() \
            or (bin_vol < 0).any() \
            or (np.diff(edges) <= 0).any() \
            or (len(centers) > 1
                and (np.diff(centers) <= 0).any()) \
            or (centers <= 0).any() or (edges <= 0).any() \
            or (centers < edges[:-1]).any() \
            or (centers > edges[1:]).any() \
            or float(bin_vol.max()) <= 0:
        return {"hvns": [], "lvns": []}
    return _nodes_core(centers, bin_vol, edges)


def _nodes_core(centers, bin_vol, edges):
    # The extrema read itself (perf4 split, as
    # _value_area_core): validated-histogram callers skip
    # the numpy validation reduces per bar.
    n = len(bin_vol)
    # List reads (perf3): identical values/comparisons.
    vol_list = bin_vol.tolist()
    centers_list = centers.tolist()
    edges_list = edges.tolist()
    runs: list[tuple[int, int, float]] = []
    start = 0
    for i in range(1, n + 1):
        if i == n or vol_list[i] != vol_list[start]:
            runs.append((start, i - 1, vol_list[start]))
            start = i
    poc_vol = max(vol_list) if n else 0.0

    # Extrema inlined (perf4): identical comparisons,
    # no per-run closure calls.
    nruns = len(runs)
    hvn_runs = []
    for k in range(nruns):
        v = runs[k][2]
        if v >= HVN_MIN_SHARE * poc_vol \
                and (k == 0 or v > runs[k - 1][2]) \
                and (k + 1 == nruns or v > runs[k + 1][2]):
            hvn_runs.append(k)

    def _price(k: int) -> float:
        s, e, _v = runs[k]
        return centers_list[(s + e) // 2]

    hvns = [_price(k) for k in hvn_runs]
    lvns: list[dict] = []
    for k in range(nruns):
        v = runs[k][2]
        if v > LVN_MAX_SHARE * poc_vol \
                or not ((k == 0 or v < runs[k - 1][2])
                        and (k + 1 == nruns
                             or v < runs[k + 1][2])):
            continue
        below = [r for r in hvn_runs if r < k]
        above = [r for r in hvn_runs if r > k]
        if not below or not above:
            continue
        s, e, _v = runs[k]
        # Slice S5 (audit §3(d)): the flanking shelves'
        # volume shares (fraction of the POC bin's volume)
        # ride the node — the traversal's shelf-strength
        # evidence, already computed here, never re-derived
        # downstream.
        lvns.append({
            "price": _price(k),
            "low": edges_list[s],
            "high": edges_list[e + 1],
            "below_hvn": _price(below[-1]),
            "above_hvn": _price(above[0]),
            "below_hvn_share": float(
                runs[below[-1]][2] / poc_vol) if poc_vol else 0.0,
            "above_hvn_share": float(
                runs[above[0]][2] / poc_vol) if poc_vol else 0.0,
        })
    return {"hvns": hvns, "lvns": lvns}


# ------------------------------------------------------------------
# the causal developing series over one frame
# ------------------------------------------------------------------

def _migration_word(delta: float | None,
                    bin_width: float | None) -> str | None:
    delta = _strict_float(delta)
    bin_width = _strict_float(bin_width)
    if delta is None or bin_width is None or bin_width <= 0:
        return None
    band = MIGRATION_DEADBAND_BINS * bin_width
    if delta > band:
        return "rising"
    if delta < -band:
        return "falling"
    return "steady"


def _bar_index(j) -> int | None:
    """Plain int for a bar index, else None: a lying int
    subclass (raising __int__) is absent, never a crash."""
    if isinstance(j, bool) or not isinstance(
            j, (int, np.integer)):
        return None
    try:
        return int(j)
    except Exception:  # noqa: BLE001
        return None


def _copy_state(state: dict) -> dict:
    """Caller-owned copy of a cached state: mutating a
    returned state must never rewrite the series cache
    (every later read / migration leg)."""
    out = dict(state)
    out["hvns"] = list(state.get("hvns") or [])
    out["lvns"] = [dict(x) if isinstance(x, dict) else x
                   for x in (state.get("lvns") or [])]
    for key in ("migration", "prev"):
        if isinstance(state.get(key), dict):
            out[key] = dict(state[key])
    return out


class DevelopingSeries:
    """The developing value area of a frame's days, read
    causally per bar: ``at(j)`` is a function of bars
    ``<= j`` only (the day slice ends at ``j``), so a read
    at bar ``j`` on the full frame equals the read on the
    frame truncated at ``j`` — judged by what was
    observable at the time, never hindsight.

    One series per scan; states are cached per bar (a
    day's slice is re-profiled per read — at H1 cadence
    the day holds <= ~24 bars and the histogram is 24
    bins, the same order of work ``day_context`` already
    does per refresh; it must not creep to faster clocks,
    SPEC §10.2 risk 3)."""

    def __init__(self, frame: pd.DataFrame | None):
        if not isinstance(frame, pd.DataFrame):
            frame = None
        self.frame = frame
        self.n = len(frame) if frame is not None else 0
        self._undated = not (
            frame is not None and isinstance(
                frame.index, pd.DatetimeIndex))
        if frame is not None and isinstance(
                frame.index, pd.DatetimeIndex) \
                and not frame.index.is_monotonic_increasing:
            # An unsorted clock is a lookahead machine: a
            # day slice by position would include bars
            # timestamped after the read bar.  Absent,
            # never guessed (the trend lane's clock rule).
            self._keys = [None] * self.n
        elif frame is not None and isinstance(
                frame.index, pd.DatetimeIndex):
            # NaT bars belong to no trading day: key None,
            # never a crash and never grouped with a day.
            # Vectorised trading_day_key (same NY +6h
            # normalize, applied to the whole index at
            # once); the scalar loop is the fallback for
            # any index shape the vector path refuses.
            try:
                self._keys = day_context.trading_day_keys(
                    frame.index)
            except Exception:  # noqa: BLE001 — scalar truth
                self._keys = [
                    None if pd.isna(ts)
                    else day_context.trading_day_key(ts)
                    for ts in frame.index]
        else:
            # A non-datetime frame is one undated day —
            # the read still works, the day_key says so.
            self._keys = [None] * self.n
        # Day membership precomputed once: day_positions
        # was an O(j) scan per read — O(n^2) over a scan
        # (the M15 families' top cost).  Positions per key
        # in frame order + each bar's rank within its day;
        # a read is a slice of the day's own positions.
        self._day_pos: dict = {}
        self._day_rank = [0] * self.n
        for i, key in enumerate(self._keys):
            if key is None:
                continue
            bucket = self._day_pos.setdefault(key, [])
            self._day_rank[i] = len(bucket)
            bucket.append(i)
        # Re-delivered bars (reader5b): a duplicate timestamp's
        # earlier copy is superseded by its replacement
        # (keep-last, the feed convention volume_profile and
        # the zone store already honour).  _dup_next[i] is the
        # position of i's replacement; a read at j drops every
        # bar superseded within its own prefix, so the probe
        # bar re-delivered is ONE bar — never a second close,
        # never double volume — while a read at the first copy
        # (replacement not yet in the prefix) stays the clean
        # causal read.
        self._dup_next: dict[int, int] = {}
        if frame is not None and isinstance(
                frame.index, pd.DatetimeIndex) \
                and frame.index.is_monotonic_increasing \
                and not frame.index.hasnans \
                and not frame.index.is_unique:
            seen: dict = {}
            for i in range(self.n - 1, -1, -1):
                ts = frame.index[i]
                if ts in seen:
                    self._dup_next[i] = seen[ts]
                seen[ts] = i
        self._cache: dict[int, dict] = {}
        self._hist: dict[int, tuple] = {}
        # Perf4: day_key strings + the high/low/volume
        # columns extracted ONCE.  _compute used to slice
        # the day frame (iloc) and re-extract its columns
        # through pandas on every bar read — the auction /
        # reversion scans' top cost.  The extraction is the
        # histogram's own conversion; any shape it refuses
        # (missing/duplicate columns, non-numeric values)
        # leaves _cols None and _compute takes the original
        # frame path verbatim, statuses included.
        self._day_key_strs = [
            key.date().isoformat()
            if hasattr(key, "date") else None
            for key in self._keys]
        self._cols = None
        if frame is not None and {"high", "low", "volume"} \
                .issubset(frame.columns) \
                and not frame.columns.duplicated().any() \
                and all(frame[c].dtype.kind in "fiu"
                        for c in ("high", "low", "volume")):
            try:
                cols = frame[["high", "low", "volume"]] \
                    .to_numpy(dtype=float)
                if cols.ndim == 2 and cols.shape[1] == 3:
                    self._cols = (cols[:, 0], cols[:, 1],
                                  cols[:, 2])
            except (TypeError, ValueError):
                self._cols = None

    def day_positions(self, j: int) -> list[int]:
        """Frame positions of bar ``j``'s trading day, up
        to and including ``j``."""
        j = _bar_index(j)
        if j is None or j < 0 or j >= self.n:
            return []
        key = self._keys[j]
        if key is None:
            # Undated frame = one day; a NaT bar = no day.
            return list(range(j + 1)) if self._undated else []
        pos = self._day_pos[key][:self._day_rank[j] + 1]
        if self._dup_next:
            pos = [i for i in pos
                   if self._dup_next.get(i, j + 1) > j]
        return pos

    def at(self, j: int) -> dict:
        """The developing value state as of bar ``j``."""
        j = _bar_index(j)
        if j is None:
            return self._compute(-1)
        if j in self._cache:
            return _copy_state(self._cache[j])
        state = self._compute(j)
        self._cache[j] = state
        return _copy_state(state)

    def _compute(self, j: int, _migration: bool = True) -> dict:
        frame = self.frame
        if not isinstance(j, (int, np.integer)) \
                or isinstance(j, bool) or j < 0 or j >= self.n:
            return {"day_key": None, "bars": 0, "poc": None,
                    "vah": None, "val": None,
                    "bin_width": None,
                    "volume_basis": VOLUME_BASIS,
                    "hvns": [], "lvns": [], "migration": None,
                    "prev": None, "status": "no frame"}
        key = self._keys[j]
        day_key = self._day_key_strs[j]
        base = {"day_key": day_key, "bars": 0, "poc": None,
                "vah": None, "val": None, "bin_width": None,
                "volume_basis": VOLUME_BASIS,
                "hvns": [], "lvns": [], "migration": None,
                "prev": None}
        if frame is None or j < 0 or j >= self.n:
            return {**base, "status": "no frame"}
        # Day membership without copying the position list
        # (perf4): bucket + rank are day_positions' own
        # contents; the undated frame is one day 0..j and a
        # NaT bar belongs to no day (empty, as before).
        if key is None:
            pos = list(range(j + 1)) if self._undated else []
            first = 0
            count = len(pos)
            contiguous = bool(pos)
        else:
            bucket = self._day_pos[key]
            pos = bucket[:self._day_rank[j] + 1]
            if self._dup_next:
                pos = [i for i in pos
                       if self._dup_next.get(i, j + 1) > j]
            count = len(pos)
            first = pos[0] if pos else 0
            contiguous = bool(pos) \
                and pos[-1] - first == count - 1
        base["bars"] = count
        if count < MIN_BARS:
            return {**base, "status": "insufficient bars"}
        if not {"high", "low", "volume"}.issubset(
                frame.columns):
            return {**base, "status": "missing columns"}
        if self._cols is not None:
            high, low, volume = self._cols
            hist = status = None
            # Incremental histogram (perf4): when the
            # previous bar's day histogram is already
            # computed and this bar does not extend the
            # day's range, the edges/centers are unchanged
            # and the bin volumes are the previous list
            # plus this bar's share appended LAST — the
            # identical per-bin addition sequence the full
            # construction performs in bar order, so the
            # floats are bit-identical.  A range-extending
            # or corrupt bar, or a previous bar not yet
            # computed (out-of-order reads), takes the full
            # construction below.
            prev_hist = self._hist.get(j - 1) \
                if contiguous and first < j else None
            if prev_hist is not None:
                lo, hi, centers, centers_list, \
                    prev_vol, edges = prev_hist
                hj, lj, vj = (float(high[j]), float(low[j]),
                              float(volume[j]))
                if math.isfinite(hj) and math.isfinite(lj) \
                        and math.isfinite(vj) and vj >= 0 \
                        and lj > 0 and hj >= lj \
                        and lj >= lo and hj <= hi:
                    bin_vol_list = list(prev_vol)
                    a = bisect.bisect_left(centers_list, lj)
                    b = bisect.bisect_right(
                        centers_list, hj) - 1
                    if a <= b:
                        share = vj / (b - a + 1)
                        for k in range(a, b + 1):
                            bin_vol_list[k] += share
                    else:
                        mid = (lj + hj) / 2.0
                        k = bisect.bisect_left(
                            centers_list, mid)
                        if k <= 0:
                            idx = 0
                        elif k >= len(centers_list):
                            idx = len(centers_list) - 1
                        else:
                            idx = k - 1 \
                                if abs(centers_list[k - 1]
                                       - mid) \
                                <= abs(centers_list[k] - mid) \
                                else k
                        bin_vol_list[idx] += vj
                    hist = (centers,
                            np.asarray(bin_vol_list,
                                       dtype=float),
                            edges)
                    status = "ok"
                    self._hist[j] = (lo, hi, centers,
                                     centers_list,
                                     bin_vol_list, edges)
            if hist is None:
                if contiguous:
                    hist, status = \
                        _shared_histogram_arrays(
                            high[first:j + 1],
                            low[first:j + 1],
                            volume[first:j + 1])
                else:
                    hist, status = \
                        _shared_histogram_arrays(
                            high[pos], low[pos], volume[pos])
                if hist is not None:
                    centers, bin_vol, edges = hist
                    self._hist[j] = (
                        float(edges[0]), float(edges[-1]),
                        centers, centers.tolist(),
                        bin_vol.tolist(), edges)
        else:
            # A contiguous day slice is the same rows in
            # the same order without the fancy-index copy.
            day = frame.iloc[first:j + 1] \
                if pos and contiguous \
                else frame.iloc[pos]
            hist, status = _shared_histogram(day)
        if hist is None:
            return {**base, "status": status}
        centers, bin_vol, edges = hist
        # The shared construction already validated this
        # histogram (finite, non-negative, positive total,
        # strictly increasing edges) — the cores skip
        # re-validating it per bar (perf4).
        va = _value_area_core(centers, bin_vol,
                              float(bin_vol.sum()),
                              VALUE_AREA_PCT)
        nd = _nodes_core(centers, bin_vol, edges)
        bin_width = float(edges[1] - edges[0])
        state = {**base, "status": "ok",
                 "poc": va["poc"], "vah": va["vah"],
                 "val": va["val"], "bin_width": bin_width,
                 "hvns": nd["hvns"], "lvns": nd["lvns"]}
        # Migration vs the SAME DAY's previous bar (a day's
        # first measurable state has no predecessor — the
        # migration block is absent, never zero-filled).
        # ITERATIVE, never recursive: at(j) used to call
        # at(j-1) -> at(j-2) -> ... — RecursionError on a long
        # day/undated frame and O(n^2) re-profiling on a cold
        # read.  Migration needs only the previous bar's
        # levels, so compute that one state directly (its own
        # migration block is not read here); a cached previous
        # state (the sequential scan) is reused as before.
        if _migration and len(pos) >= 2:
            # Previous KEPT day bar: frame j-1 may be this
            # bar's own superseded first copy (re-delivery),
            # and migration against itself reads "steady"
            # whatever value actually did.
            prev_pos = pos[-2]
            prev = self._cache.get(prev_pos)
            if prev is None:
                prev = self._compute(prev_pos,
                                     _migration=False)
            if prev.get("status") == "ok" \
                    and prev.get("day_key") == day_key:
                deltas = {
                    f"{k}_delta": float(state[k] - prev[k])
                    for k in ("poc", "vah", "val")}
                state["prev"] = {
                    k: prev[k] for k in ("poc", "vah", "val")}
                state["migration"] = {
                    **deltas,
                    **{k: _migration_word(deltas[f"{k}_delta"],
                                          bin_width)
                       for k in ("poc", "vah", "val")}}
        return state


def developing_state(frame: pd.DataFrame | None,
                     j: int) -> dict:
    """One-shot causal read (builds a series; scans that
    read many bars hold a DevelopingSeries instead)."""
    j = _bar_index(j)
    if not isinstance(frame, pd.DataFrame) \
            or j is None or j < 0 or j >= len(frame):
        return {"status": "no frame", "day_key": None,
                "bars": 0, "poc": None, "vah": None,
                "val": None, "bin_width": None,
                "volume_basis": VOLUME_BASIS, "hvns": [],
                "lvns": [], "migration": None, "prev": None}
    return DevelopingSeries(frame).at(j)


def current_developing(frame: pd.DataFrame | None) -> dict:
    """The developing state at the frame's last bar — the
    situation block's read (the day so far, as it stands)."""
    if not isinstance(frame, pd.DataFrame) or not len(frame):
        return developing_state(
            frame if isinstance(frame, pd.DataFrame) else None, -1)
    return developing_state(frame, len(frame) - 1)


def migrated_toward(state: dict, ref: dict | None,
                    direction: int) -> bool:
    """Has value migrated TOWARD ``direction`` between the
    reference state and ``state`` — the POC or the probed
    edge (VAH up / VAL down) moved in the direction by
    more than the migration dead-band.  The acceptance
    read's migration leg (SPEC §6.3: closes beyond value
    + value migrating toward price = the auction
    re-pricing).  Degenerate direction/levels/bin width
    read no migration — corrupt data never re-prices."""
    direction = _bar_index(direction)
    if direction not in (1, -1):
        return False
    if not isinstance(state, dict) or not isinstance(ref, dict) \
            or not ref or dict.get(state, "status") != "ok" \
            or dict.get(ref, "status") not in ("ok", None):
        return False
    # A reference from another trading day is not migration
    # evidence (value resets with the day).
    day_now = dict.get(state, "day_key")
    day_ref = dict.get(ref, "day_key")
    if day_now is not None and day_ref is not None \
            and day_now != day_ref:
        return False
    bin_width = _strict_float(dict.get(state, "bin_width"))
    if bin_width is None or bin_width <= 0:
        return False
    band = MIGRATION_DEADBAND_BINS * bin_width
    edge = "vah" if direction > 0 else "val"
    for key in ("poc", edge):
        now = _strict_float(dict.get(state, key))
        was = _strict_float(dict.get(ref, key))
        if now is None or was is None:
            continue
        if (now - was) * direction > band:
            return True
    return False
