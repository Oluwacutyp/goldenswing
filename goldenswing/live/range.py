"""RANGE regime: D1 flat is a range, not a shutdown.

Contract (2026-10-16, owner: "traders don't wait, they read every
candle"):

- D1 structure bias != 0 -> TREND regime.  The existing trend
  playbooks run, D1 supplies direction, H4 supplies the POI zone.
- D1 structure bias == 0 -> RANGE regime.  The engine is NOT blind:
  it looks for a defined H4/D1 range (clear high + low, >= 2 touches
  each side, width >= 1.5x ATR14, still intact) and arms the RANGE
  playbook set at the edges.  Only when NO defined range exists does
  the engine HOLD, with reason ``no defined range``.
- Range playbooks NEVER fire in TREND regime; trend playbooks NEVER
  fire in RANGE regime.  Regime gating lives in
  ``confluence.ConfluenceEngine.gate_paper_signal`` (one choke
  point, paper path) and is enforced on the ``regime_scope`` each
  playbook declares.
- Range trades use the SAME gates as trend trades: score >= 60,
  confluence, manipulation filter, cost gate, margin/shield.  Nothing
  is loosened — the playbook set changes, not the bar.  Range trades
  size at the doctrine size like every other trade (the old range
  0.5x is gone, survey finding 1.7).

Range edges come from CONFIRMED H4 swings (same ``find_swings`` /
``swing_n`` as the trend POI zones), so a range edge is the same
kind of object as a trend POI — a marked level, never a fitted line.
Touches are counted on H1 bars (the trigger TF): a touch is an H1
bar whose high/low came within 0.25x ATR14(H1) of the edge level.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from .multitf import atr14, find_swings

MIN_TOUCHES = 2          # touches per side for a "defined" range
MIN_WIDTH_ATR = 1.5      # range width must clear this many ATR14(H1)
TOUCH_TOL_ATR = 0.25     # H1 bar counts as a touch within this of edge
MAX_OUTSIDE_CLOSES = 2   # H1 closes outside the band (last 60) before
#                          the range is declared broken / expanding
LOOKBACK_H1 = 120        # H1 bars scanned for touches (~5 days)
COMPRESS_ATR_RATIO = 0.75
_INF = float("inf")  # recent ATR < this x longer ATR = compressed


def _fin_pos(value) -> float | None:
    # Bool/string is not a price (float(True)=1.0,
    # float("4200")=4200.0 fabricated levels from junk).
    if isinstance(value, (bool, str, bytes, bytearray)) \
            or type(value).__name__ == "bool_":
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) and out > 0 else None


def _sound_bar(high, low, close) -> bool:
    """Finite, positive, high >= low (close may gap
    outside the range legitimately)."""
    h, l, c = _fin_pos(high), _fin_pos(low), _fin_pos(close)
    return h is not None and l is not None and c is not None \
        and h >= l


def _range_sound(rd) -> bool:
    return isinstance(rd, RangeDef) \
        and _fin_pos(rd.high) is not None \
        and _fin_pos(rd.low) is not None \
        and _fin_pos(rd.mid) is not None \
        and _fin_pos(rd.atr) is not None \
        and rd.high > rd.low \
        and rd.low <= rd.mid <= rd.high


@dataclass(frozen=True)
class RangeDef:
    """A defined range: edges, touches, width, compression."""

    high: float
    low: float
    mid: float
    width: float
    atr: float  # ATR14(H1) — the measuring unit for the range
    touches_high: int
    touches_low: int
    compressed: bool
    high_index: int
    low_index: int

    def to_dict(self) -> dict:
        return {
            "high": self.high, "low": self.low, "mid": self.mid,
            "width": self.width, "atr": self.atr,
            "touches_high": self.touches_high,
            "touches_low": self.touches_low,
            "compressed": self.compressed,
            "high_index": self.high_index, "low_index": self.low_index,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "RangeDef":
        # Degenerate persisted range = ValueError
        # (fail-closed; packaging callers already catch),
        # never a NaN-edged range trading downstream.
        if not isinstance(d, dict):
            raise ValueError(  # noqa: TRY004 — payload verdict
                "range payload is not a dict")
        high, low = _fin_pos(d.get("high")), _fin_pos(d.get("low"))
        mid, atr = _fin_pos(d.get("mid")), _fin_pos(d.get("atr"))
        width = _fin_pos(d.get("width"))
        if high is None or low is None or mid is None \
                or atr is None or width is None \
                or not high > low or not low <= mid <= high:
            raise ValueError(f"degenerate range payload {d!r}")
        def _count(key):
            v = d.get(key)
            if isinstance(v, bool) or not isinstance(v, int) \
                    or v < 0:
                raise ValueError(f"degenerate range {key} {v!r}")
            return v
        comp = d.get("compressed")
        if not isinstance(comp, bool):
            raise ValueError(  # noqa: TRY004 — payload verdict
                f"degenerate range compressed {comp!r}")
        return cls(high=high, low=low, mid=mid, width=width,
                   atr=atr,
                   touches_high=_count("touches_high"),
                   touches_low=_count("touches_low"),
                   compressed=comp,
                   high_index=_count("high_index"),
                   low_index=_count("low_index"))

    def describe(self) -> str:
        return (
            f"RANGE {self.low:.1f}–{self.high:.1f} "
            f"(width {self.width:.1f} = "
            f"{self.width / self.atr if _fin_pos(self.atr) else float('nan'):.1f}x ATR, "
            f"touches H{self.touches_high}/L{self.touches_low}, "
            f"mid {self.mid:.1f}"
            + (", compressed" if self.compressed else "") + ")"
        )

    def edge_zone(self, side: str) -> dict:
        """POI band for one edge (same construction as trend POI zones:
        level +/- 0.5x ATR).  ``side`` is ``"high"`` (resistance,
        shorts back to mid) or ``"low"`` (support, longs to mid)."""
        if side == "high":
            level, direction = self.high, -1
            kind = "resistance"
        elif side == "low":
            level, direction = self.low, +1
            kind = "support"
        else:
            raise ValueError(f"side must be 'high'/'low', got {side!r}")
        if not _range_sound(self):
            raise ValueError("degenerate range definition")
        half = 0.5 * self.atr
        return {"kind": kind, "level": float(level),
                "top": float(level + half),
                "bottom": float(level - half),
                "direction": direction, "side": side,
                "target": float(self.mid)}

    def edges(self) -> list[dict]:
        return [self.edge_zone("high"), self.edge_zone("low")]


def _inside_bars(frame: pd.DataFrame, n: int = 10) -> int:
    """Count inside bars among the last ``n`` bars of ``frame``."""
    try:
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            return 0
        tail = frame.tail(n)
        highs = tail["high"].to_numpy(dtype=float)
        lows = tail["low"].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 — degenerate absent
        return 0
    count = 0
    for i in range(1, len(highs)):
        if _sound_bar(highs[i], lows[i], highs[i]) \
                and _sound_bar(highs[i - 1], lows[i - 1],
                               highs[i - 1]) \
                and highs[i] <= highs[i - 1] \
                and lows[i] >= lows[i - 1]:
            count += 1
    return count


def detect_range(d1, h4, h1, *, swing_n: int = 3,
                 min_touches: int = MIN_TOUCHES,
                 min_width_atr: float = MIN_WIDTH_ATR) -> RangeDef | None:
    """Detect a defined range, or None.

    Edges are the most recent CONFIRMED H4 swing high / swing low
    (``find_swings``, ``swing_n``).  A range is defined iff:

    - both edges exist, high > low;
    - width >= ``min_width_atr`` x ATR14(H1);
    - >= ``min_touches`` H1 touches per side in the last
      ``LOOKBACK_H1`` H1 bars (bar extreme within ``TOUCH_TOL_ATR``
      x ATR of the edge level);
    - still intact: at most ``MAX_OUTSIDE_CLOSES`` H1 closes outside
      the [low, high] band in the last 60 H1 bars (more = expanding
      / broken, not a range).

    ``compressed`` is True when recent ATR (last 20 H1 bars) is below
    ``COMPRESS_ATR_RATIO`` x ATR14(full H1 frame), or >= 3 inside
    bars sit in the last 10 H1 bars.  Compression is a FACT about
    the range, not a trade — the compression-breakout playbook
    reads it.

    ``d1`` is accepted for signature symmetry with the trend path
    (callers pass the whole stack); the range itself is an H4/H1
    object, so D1 is not read.  ``h4`` MUST be the terminal's own
    native H4 bars — when it is None this returns None.  There is
    NO H4-resample fallback: resampling H1 -> H4 fabricates TF
    structure (real H4 bars have their own opens/closes, session
    boundaries, gaps).  Callers pass native H4 (the runner threads
    ``TimeframeStack`` H4 into the range playbooks; the hierarchy
    passes its sliced native H4).
    """
    if isinstance(swing_n, bool) \
            or not isinstance(swing_n, int) or swing_n < 1:
        swing_n = 3
    if isinstance(min_touches, bool) \
            or not isinstance(min_touches, int) \
            or min_touches < 1:
        min_touches = MIN_TOUCHES
    if _fin_pos(min_width_atr) is None:
        min_width_atr = MIN_WIDTH_ATR
    try:
        if h1 is None or len(h1) < 30:
            return None
        if h4 is None or len(h4) < 2 * swing_n + 5:
            return None
        highs, lows = find_swings(
            h4["high"].to_numpy(dtype=float),
            h4["low"].to_numpy(dtype=float), swing_n)
        # Corrupt H1 bars are absent evidence: they can
        # neither touch an edge nor break the band, and
        # they must not poison ATR.
        h1 = h1[[_sound_bar(h, l, c) for h, l, c in zip(
            h1["high"], h1["low"], h1["close"])]]
        if len(h1) < 30:
            return None
    except Exception:  # noqa: BLE001 — degenerate absent
        return None
    if not highs or not lows:
        return None
    high_idx, high = highs[-1]
    low_idx, low = lows[-1]
    if not high > low:
        return None
    atr_h1 = atr14(h1)
    if _fin_pos(atr_h1) is None:
        return None
    if _fin_pos(high) is None or _fin_pos(low) is None:
        return None
    width = float(high - low)
    if width < min_width_atr * atr_h1:
        return None
    # Touches on H1: bar extreme within tolerance of the edge level.
    tail = h1.tail(LOOKBACK_H1)
    tol = TOUCH_TOL_ATR * atr_h1
    touches_high = int(
        (tail["high"].to_numpy(dtype=float) >= high - tol).sum())
    touches_low = int(
        (tail["low"].to_numpy(dtype=float) <= low + tol).sum())
    if touches_high < min_touches or touches_low < min_touches:
        return None
    # Still intact: few closes outside the band recently.
    recent = h1.tail(60)
    outside = int(((recent["close"] > high) |
                   (recent["close"] < low)).sum())
    if outside > MAX_OUTSIDE_CLOSES:
        return None
    # Compression: ATR contracting, or a cluster of inside bars.
    recent_atr = atr14(h1.tail(20))
    compressed = (recent_atr < COMPRESS_ATR_RATIO * atr_h1) \
        or _inside_bars(h1, 10) >= 3
    return RangeDef(high=float(high), low=float(low),
                    mid=float((high + low) / 2.0), width=width,
                    atr=float(atr_h1),
                    touches_high=touches_high, touches_low=touches_low,
                    compressed=bool(compressed),
                    high_index=int(high_idx), low_index=int(low_idx))


def _ewm_atr(trs: list[float], period: int = 14) -> float:
    """ATR over a TR list, exactly as :func:`multitf.atr14`.

    pandas EWM (adjust=False, alpha=1/period) seeded at the first
    TR; mean when shorter than the period. The incremental
    detector uses this on its stored TR history so its ATR matches
    the stateless path bit-for-bit (up to float rounding).
    """
    trs = [float(t) for t in trs
           if _fin_pos(t) is not None or t == 0]
    if not trs:
        return 0.0
    if isinstance(period, bool) or not isinstance(period, int) \
            or period < 1:
        period = 14
    if len(trs) < period:
        return float(sum(trs) / len(trs))
    ema = float(trs[0])
    alpha = 1.0 / period
    for tr in trs[1:]:
        ema = alpha * float(tr) + (1.0 - alpha) * ema
    return float(ema)


def _float_columns(frame, names):
    """Float column views via one whole-frame matrix extraction.

    ``frame[name].to_numpy(dtype=float)`` per column pays pandas
    ``__getitem__`` + ``to_numpy`` machinery (~25us) per column;
    the range path extracts 10 columns per bar (scan + H4 feed +
    H1 feed).  ``frame.to_numpy(dtype=float)`` is a view of the
    consolidated block when every column is float64, and the
    per-column values are identical either way (same float
    conversion, strided views).  Returns None when the matrix
    route cannot prove identical values — missing/duplicate
    column names, a non-float-convertible extra column, junk
    shapes — and the caller falls back to its original path,
    whose verdict (success or absent) is then preserved.
    """
    try:
        positions = [frame.columns.get_loc(name) for name in names]
        if any(isinstance(pos, bool) or not isinstance(pos, int)
               for pos in positions):
            return None
        matrix = frame.to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 — caller fallback decides
        return None
    if matrix.ndim != 2 or matrix.shape[0] != len(frame):
        return None
    return [matrix[:, pos] for pos in positions]


class RangeDetector:
    """Incremental range detector — the O(n) replacement for
    calling :func:`detect_range` on a growing prefix per bar.

    The old playbook scan called ``detect_range`` (full-prefix
    ``find_swings`` + full-prefix ATR) every 24 H1 bars, so a
    full-history fast-forward was O(n^2). This class keeps the
    state and only processes NEWLY appended bars:

    - H4 swings: a swing at position ``i`` is confirmed once
      ``n`` bars exist after it. Positions already confirmable
      before an update never change (their neighbourhood is
      fixed), so each update only evaluates candidates in
      ``[old_len - n, new_len - n)`` — O(new bars * n).
    - H1 ATR: Wilder's ATR is recursive; each new bar updates it
      in O(1). TR history (last 40) gives the tail-20 ATR for the
      compression check, via :func:`_ewm_atr`.
    - Touches / outside closes / inside bars: computed over the
      last 120 / 60 / 10 H1 bars kept in a deque — O(1) per
      ``detect()`` call.

    ``update(h4, h1)`` takes FULL frames and appends only bars
    newer than the last seen timestamp (idempotent on re-feeds).
    Frames must be appended in time order and must never be
    rewritten in place (the runner's stack only appends). ``detect()``
    returns the same ``RangeDef`` :func:`detect_range` would return
    on the same full frames (up to float rounding), or None.
    """

    def __init__(self, *, swing_n: int = 3,
                 min_touches: int = MIN_TOUCHES,
                 min_width_atr: float = MIN_WIDTH_ATR) -> None:
        self.swing_n = swing_n if isinstance(swing_n, int) \
            and not isinstance(swing_n, bool) and swing_n >= 1 \
            else 3
        self.min_touches = min_touches \
            if isinstance(min_touches, int) \
            and not isinstance(min_touches, bool) \
            and min_touches >= 1 else MIN_TOUCHES
        self.min_width_atr = float(min_width_atr) \
            if _fin_pos(min_width_atr) is not None \
            else MIN_WIDTH_ATR
        self._h4_high: list[float] = []
        self._h4_low: list[float] = []
        self._h4_last_ts = None
        self._h4_last_ns: int | None = None
        self._swing_highs: list[tuple[int, float]] = []
        self._swing_lows: list[tuple[int, float]] = []
        self._h1: list[tuple[float, float, float]] = []  # (h, l, c)
        self._h1_last_ts = None
        self._h1_last_ns: int | None = None
        self._atr = 0.0  # pandas-EWM value once count >= 14
        self._ema = 0.0  # EWM recursion seeded at the first TR
        self._atr_count = 0
        self._prev_close: float | None = None
        self._trs: list[float] = []  # last 40 true ranges

    # ------------------------------------------------------------ feed
    def update(self, h4, h1) -> None:
        """Append newly closed bars from full ``h4`` / ``h1`` frames."""
        self.update_upto(h4, None, h1, None)

    def update_upto(self, h4, h4_count, h1, h1_count) -> None:
        """Append bars from frame PREFIXES ``h4[:h4_count]`` /
        ``h1[:h1_count]`` (``None`` count = whole frame).

        The range playbooks' causal cut used to materialise
        ``h4.iloc[:pos]`` + ``df.iloc[:j+1]`` DataFrames on every
        bar and this method then re-sliced them (``iloc[start:]``
        + per-column ``__getitem__``): ~0.9ms of pandas machinery
        per call with zero new bars, paid per bar per range
        playbook (the scan recomputes whenever the cached range
        is None, i.e. most bars).  The fast core below reads the
        same values from column views + the index's int64-ns
        array and appends exactly the bars the slice path would:
        monotonic no-NaT DatetimeIndex, bars with ts <= last seen
        skipped (first of a duplicate stamp wins), corrupt bar =
        NaN placeholder, identical ATR recursion arithmetic.
        Anything degenerate (junk/non-monotonic/NaT clock, mixed
        naive/aware feeds, missing/duplicate/non-numeric columns)
        falls back to the original slice path verbatim.
        """
        self._feed_h4(h4, h4_count)
        self._feed_h1(h1, h1_count)

    @staticmethod
    def _prefix_count(frame, count) -> int | None:
        """Validated prefix length, or None = use the slow path."""
        try:
            total = len(frame) if frame is not None else 0
        except Exception:  # noqa: BLE001
            return None
        if count is None:
            return total
        if isinstance(count, bool) or not isinstance(count, int):
            return None
        return min(max(count, 0), total)

    def _fast_index(self, frame, last_ts):
        """int64-ns index array if the fast core may read ``frame``.

        Requires a monotonic, NaT-free DatetimeIndex whose
        naive/aware shape matches the last accepted stamp (a
        mixed feed's comparisons raise in the slow path and every
        bar is skipped there — that verdict is preserved by
        falling back, never by comparing raw ns across shapes).
        """
        idx = getattr(frame, "index", None)
        if not isinstance(idx, pd.DatetimeIndex) \
                or idx.hasnans or not idx.is_monotonic_increasing:
            return None
        if last_ts is not None and (
                not isinstance(last_ts, pd.Timestamp)
                or (last_ts.tzinfo is None) != (idx.tz is None)):
            return None
        return idx.asi8

    @staticmethod
    def _columns(frame, names):
        """Float column views, or None (slow path decides)."""
        return _float_columns(frame, names)

    def _feed_h4(self, h4, count) -> None:
        n = self._prefix_count(h4, count)
        if n is None:
            self._feed_h4_slow(h4, count)
            return
        if not n:
            return
        ns = self._fast_index(h4, self._h4_last_ts)
        cols = self._columns(h4, ("high", "low")) \
            if ns is not None else None
        if cols is None:
            self._feed_h4_slow(h4, count)
            return
        highs, lows = cols
        last_ns = self._h4_last_ns
        start = int(ns.searchsorted(last_ns, side="right")) \
            if last_ns is not None else 0
        start = min(start, n)
        h4_high = self._h4_high
        h4_low = self._h4_low
        nan = float("nan")
        accepted = -1
        for i in range(start, n):
            t = int(ns[i])
            if last_ns is not None and t <= last_ns:
                continue
            last_ns = t
            accepted = i
            hi = float(highs[i])
            lo = float(lows[i])
            # _sound_bar(hi, lo, hi), inlined (0 < x < inf is
            # finite-and-positive; NaN fails both comparisons).
            if 0 < hi < _INF and 0 < lo < _INF and hi >= lo:
                h4_high.append(hi)
                h4_low.append(lo)
            else:
                h4_high.append(nan)
                h4_low.append(nan)
        if accepted >= 0:
            self._h4_last_ns = last_ns
            self._h4_last_ts = h4.index[accepted]
        self._confirm_new_swings()

    def _feed_h1(self, h1, count) -> None:
        n = self._prefix_count(h1, count)
        if n is None:
            self._feed_h1_slow(h1, count)
            return
        if not n:
            return
        ns = self._fast_index(h1, self._h1_last_ts)
        cols = self._columns(h1, ("high", "low", "close")) \
            if ns is not None else None
        if cols is None:
            self._feed_h1_slow(h1, count)
            return
        highs, lows, closes = cols
        last_ns = self._h1_last_ns
        start = int(ns.searchsorted(last_ns, side="right")) \
            if last_ns is not None else 0
        start = min(start, n)
        bars = self._h1
        trs = self._trs
        prev_close = self._prev_close
        ema = self._ema
        atr_count = self._atr_count
        nan = float("nan")
        accepted = -1
        for i in range(start, n):
            t = int(ns[i])
            if last_ns is not None and t <= last_ns:
                continue
            last_ns = t
            accepted = i
            high = float(highs[i])
            low = float(lows[i])
            close = float(closes[i])
            # _sound_bar(high, low, close), inlined.
            if not (0 < high < _INF and 0 < low < _INF
                    and 0 < close < _INF and high >= low):
                bars.append((nan, nan, nan))
                continue
            bars.append((high, low, close))
            if prev_close is None:
                tr = high - low
            else:
                tr = max(high - low,
                         abs(high - prev_close),
                         abs(low - prev_close))
            prev_close = close
            trs.append(tr)
            if len(trs) > 40:
                trs.pop(0)
            atr_count += 1
            if atr_count == 1:
                ema = float(tr)
            else:
                ema = (tr / 14.0 + (13.0 / 14.0) * ema)
        if accepted >= 0:
            self._h1_last_ns = last_ns
            self._h1_last_ts = h1.index[accepted]
            self._prev_close = prev_close
            self._ema = ema
            self._atr = ema
            self._atr_count = atr_count

    def _feed_h4_slow(self, h4, count) -> None:
        """Original slice path (degenerate shapes only)."""
        try:
            total = len(h4) if h4 is not None else 0
        except Exception:  # noqa: BLE001
            total = 0
        if count is not None and isinstance(count, int) \
                and not isinstance(count, bool):
            total = min(max(count, 0), total)
            try:
                h4 = h4.iloc[:total]
            except Exception:  # noqa: BLE001
                return
        if total:
            idx = h4.index
            start = 0
            if self._h4_last_ts is not None:
                try:
                    if idx.is_monotonic_increasing:
                        start = int(idx.searchsorted(
                            self._h4_last_ts, side="right"))
                    else:
                        start = 0
                except Exception:
                    start = 0
            try:
                new = h4.iloc[start:]
                highs = new["high"].to_numpy(dtype=float)
                lows = new["low"].to_numpy(dtype=float)
            except Exception:  # noqa: BLE001 — absent frame
                highs = lows = []
                new = h4.iloc[0:0]
            for ts, hi, lo in zip(new.index, highs, lows):
                try:
                    if self._h4_last_ts is not None \
                            and ts <= self._h4_last_ts:
                        continue
                except Exception:  # noqa: BLE001,S112 — bad clock absent
                    continue
                self._h4_last_ts = ts
                self._h4_last_ns = ts.value \
                    if isinstance(ts, pd.Timestamp) else None
                if _sound_bar(hi, lo, hi):
                    self._h4_high.append(float(hi))
                    self._h4_low.append(float(lo))
                else:
                    self._h4_high.append(float("nan"))
                    self._h4_low.append(float("nan"))
            self._confirm_new_swings()

    def _feed_h1_slow(self, h1, count) -> None:
        """Original slice path (degenerate shapes only)."""
        try:
            total = len(h1) if h1 is not None else 0
        except Exception:  # noqa: BLE001
            total = 0
        if count is not None and isinstance(count, int) \
                and not isinstance(count, bool):
            total = min(max(count, 0), total)
            try:
                h1 = h1.iloc[:total]
            except Exception:  # noqa: BLE001
                return
        if total:
            idx = h1.index
            start = 0
            if self._h1_last_ts is not None:
                try:
                    if idx.is_monotonic_increasing:
                        start = int(idx.searchsorted(
                            self._h1_last_ts, side="right"))
                    else:
                        start = 0
                except Exception:
                    start = 0
            try:
                new = h1.iloc[start:]
                highs = new["high"].to_numpy(dtype=float)
                lows = new["low"].to_numpy(dtype=float)
                closes = new["close"].to_numpy(dtype=float)
            except Exception:  # noqa: BLE001 — absent frame
                highs = lows = closes = []
                new = h1.iloc[0:0]
            for ts, high, low, close in zip(new.index, highs, lows,
                                            closes):
                try:
                    if self._h1_last_ts is not None \
                            and ts <= self._h1_last_ts:
                        continue
                except Exception:  # noqa: BLE001,S112 — bad clock absent
                    continue
                self._h1_last_ts = ts
                self._h1_last_ns = ts.value \
                    if isinstance(ts, pd.Timestamp) else None
                high = float(high)
                low = float(low)
                close = float(close)
                if not _sound_bar(high, low, close):
                    nan = float("nan")
                    self._h1.append((nan, nan, nan))
                    continue
                self._h1.append((high, low, close))
                if self._prev_close is None:
                    tr = high - low
                else:
                    tr = max(high - low,
                             abs(high - self._prev_close),
                             abs(low - self._prev_close))
                self._prev_close = close
                self._trs.append(tr)
                if len(self._trs) > 40:
                    self._trs.pop(0)
                self._atr_count += 1
                if self._atr_count == 1:
                    self._ema = float(tr)
                else:
                    self._ema = (tr / 14.0
                                 + (13.0 / 14.0) * self._ema)
                self._atr = self._ema


    def _confirm_new_swings(self) -> None:
        """Confirm swings that became confirmable with the new bars.

        Only candidates in ``[old_len - n, new_len - n)`` are
        evaluated: positions before that were already confirmable
        in a previous update (and their verdicts are final).
        ``_pending_from`` tracks the first not-yet-evaluated
        position across updates.
        """
        n = self.swing_n
        total = len(self._h4_high)
        start = getattr(self, "_pending_from", n)
        end = total - n  # positions [start, end) are now confirmable
        if end <= start:
            return
        for i in range(start, end):
            lo = i - n
            hi = i + n + 1
            h = self._h4_high[i]
            if all(h > self._h4_high[j] for j in range(lo, hi)
                   if j != i):
                self._swing_highs.append((i, h))
            low = self._h4_low[i]
            if all(low < self._h4_low[j] for j in range(lo, hi)
                   if j != i):
                self._swing_lows.append((i, low))
        self._pending_from = end

    # ------------------------------------------------------------ detect
    def detect(self) -> RangeDef | None:
        """Current range, or None — same contract as detect_range."""
        if len(self._h1) < 30:
            return None
        if not self._swing_highs or not self._swing_lows:
            return None
        high_idx, high = self._swing_highs[-1]
        low_idx, low = self._swing_lows[-1]
        if not high > low:
            return None
        # Below 14 bars atr14 returns the mean of TRs, not the EWM.
        atr_h1 = self._atr if self._atr_count >= 14 else \
            (sum(self._trs) / len(self._trs) if self._trs else 0.0)
        if _fin_pos(atr_h1) is None \
                or _fin_pos(high) is None \
                or _fin_pos(low) is None:
            return None
        width = float(high - low)
        if width < self.min_width_atr * atr_h1:
            return None
        # One pass over the touch tail; the outside-close window
        # (last 60) is its suffix.  NaN placeholders compare
        # False everywhere, exactly as the three generator sums
        # this replaces counted them.
        tail = self._h1[-LOOKBACK_H1:]
        tol = TOUCH_TOL_ATR * atr_h1
        high_band = high - tol
        low_band = low + tol
        outside_from = len(tail) - 60
        touches_high = touches_low = outside = 0
        for i, (h, l, c) in enumerate(tail):
            if h >= high_band:
                touches_high += 1
            if l <= low_band:
                touches_low += 1
            if i >= outside_from and (c > high or c < low):
                outside += 1
        if touches_high < self.min_touches \
                or touches_low < self.min_touches:
            return None
        if outside > MAX_OUTSIDE_CLOSES:
            return None
        recent_atr = _ewm_atr(self._trs[-20:])
        inside = 0
        last10 = self._h1[-10:]
        for i in range(1, len(last10)):
            if last10[i][0] <= last10[i - 1][0] \
                    and last10[i][1] >= last10[i - 1][1]:
                inside += 1
        compressed = (recent_atr < COMPRESS_ATR_RATIO * atr_h1) \
            or inside >= 3
        return RangeDef(high=float(high), low=float(low),
                        mid=float((high + low) / 2.0), width=width,
                        atr=float(atr_h1),
                        touches_high=int(touches_high),
                        touches_low=int(touches_low),
                        compressed=bool(compressed),
                        high_index=int(high_idx),
                        low_index=int(low_idx))

    def reset(self) -> None:
        """Drop all state (fresh backtest / symbol change)."""
        self.__init__(swing_n=self.swing_n,
                      min_touches=self.min_touches,
                      min_width_atr=self.min_width_atr)


def resolve_range_touch(range_def: RangeDef,
                        mid_price: float) -> dict | None:
    """Edge whose POI band contains ``mid_price``, or None.

    The band is level +/- 0.5x ATR — the same band the trend trigger
    uses.  A price inside a band is AT that edge; anything else is
    between edges, waiting.
    """
    price = _fin_pos(mid_price)
    if price is None or not _range_sound(range_def):
        return None
    for edge in range_def.edges():
        if edge["bottom"] <= price <= edge["top"]:
            return edge
    return None


def range_setup(range_def: RangeDef, *, bias_h4: int = 0,
                h4_context: str = "", ref_level: float | None = None,
                atr_h1: float | None = None, buf: float | None = None,
                h4_highs: list | None = None,
                h4_lows: list | None = None,
                swing_n: int = 3) -> dict:
    """A live-setup dict for a RANGE regime (``live_setup`` shape).

    ``direction`` is 0 — a range has no single direction; the tick
    clock resolves the touched edge (``resolve_range_touch``) into
    a per-edge direction/zone before arming the pending.  ``zone``
    is None for the same reason; ``edges`` carries both bands.
    """
    atr = _fin_pos(atr_h1) or _fin_pos(
        getattr(range_def, "atr", None)) or 0.0
    bias = bias_h4 if isinstance(bias_h4, int) \
        and not isinstance(bias_h4, bool) \
        and bias_h4 in (1, -1, 0) else 0
    return {
        "regime": "range", "bias_d1": 0, "bias_h4": bias,
        "h4_context": h4_context, "direction": 0, "zone": None,
        "edges": range_def.edges(), "range": range_def.to_dict(),
        "ref_level": ref_level, "atr_h1": atr,
        "buf": float(buf) if _fin_pos(buf) is not None
        else 0.5 * atr,
        "h4_highs": list(h4_highs or []),
        "h4_lows": list(h4_lows or []),
        "swing_n": swing_n if isinstance(swing_n, int)
        and not isinstance(swing_n, bool) and swing_n >= 1
        else 3,
    }


# ------------------------------------------------------- boundary machine
# Sweep vs breakout at a range edge — the exact boundary moment.
#
# A wick beyond an edge is NOT a trade.  A single close beyond is NOT
# a regime switch.  The machine below is the single place that
# decides, on CLOSED bars only, in sequence:
#
# FAILED SWEEP (mean-reversion): an M5/M15 bar wicks beyond an edge
# by >= SWEEP_WICK_ATR x ATR14 but closes back INSIDE the range, AND
# a LATER M5/M15 bar closes inside + BOS reclaim in the
# mean-reversion direction + an FVG confirm.  Only then is the edge
# sweep-confirmed and the range edge sweep playbook may fire.
# Wick alone = no trade (event ``sweep_wick``, log "sweep wick,
# awaiting reclaim close").
#
# SUCCESSFUL BREAKOUT (regime switch): an H1 bar closes beyond an edge
# by >= BREAKOUT_CLOSE_ATR x ATR14, AND the next H1 bar closes
# beyond again (2 consecutive closes beyond), AND M15 BOS in the
# breakout direction.  Only then does the regime switch RANGE ->
# BREAKOUT_TREND (D1 still flat, so it is NOT a D1 TREND — trend
# playbooks arm in the breakout direction, range playbooks stop).
# Size is 0.5x until a retest of the broken edge holds (price touches
# the broken edge and closes back in the breakout direction), then
# 1.0x.  A retest is an ENTRY-CLOCK event (rework 2026-11-27): it is
# detected on M15 closes, and the window is counted in M15 bars —
# the old H1-close retest waited whole hours while price ran away
# from the edge (25 Nov live status: $47.6 below the broken edge
# while the retest was still "pending").  No retest within
# RETEST_WINDOW_M15 M15 bars: the breakout stands on the 2nd close
# + BOS alone, still 0.5x until a retest holds (a later retest
# still upgrades the size).  The regime lock stays H1: the lock is
# range-regime hysteresis and does not gate the fire.
#
# ANTI-WHIPSAW / HYSTERESIS:
# - Regime lock: once the regime switches, it holds a minimum of
#   REGIME_LOCK_H1 H1 bars before it can switch back.  No flip-flop
#   on a single bar.
# - Buffer band: edge +/- BUFFER_ATR x ATR14 is a NO-TRADE zone for
#   a regime switch — only a sweep wick counts there.  A breakout
#   must CLOSE beyond the buffer (beyond + 0.5 ATR), not just touch.
# - False breakout guard: price closes beyond, then closes back
#   inside within the decision window (failed breakout) -> log
#   "false breakout, back to RANGE", regime reverts to RANGE after
#   the lock expires, and the mean-reversion playbook arms on the
#   reclaim (the reclaim close inside IS the sweep confirm).
# - Cooldown: after a false breakout or a Close-Rule invalidation,
#   COOLDOWN_H1 H1 bars before the next range edge trade on the
#   same edge.
#
# All counters are RELATIVE (bars remaining), and cursors are bar
# CLOSE TIMESTAMPS, so the whole machine round-trips through
# ``RegimeState`` (``live/regime_state.py``) and survives a restart
# with the hysteresis clock intact.  A restart never re-counts a
# bar: ``update()`` skips bars at or before the persisted
# ``last_processed_*_close`` timestamps.
SWEEP_WICK_ATR = 0.25     # wick beyond edge to count as a sweep probe
BREAKOUT_CLOSE_ATR = 0.5  # H1 close beyond edge to count as breakout
BUFFER_ATR = 0.25         # no-trade band around an edge (regime switch)
REGIME_LOCK_H1 = 4        # min H1 bars a regime holds before switching
RETEST_WINDOW_M15 = 16    # M15 bars to see a retest after breakout
                          # (rework 2026-11-27: the retest is an
                          # entry-clock event — 4 H1 bars of wall
                          # time, counted in M15 bars)
COOLDOWN_H1 = 2           # H1 bars cooldown per edge after false breakout
SWEEP_WICK_EXPIRY_M15 = 12  # M15 bars a wick waits for reclaim
SWEEP_CONFIRM_EXPIRY_M15 = 12  # M15 bars a sweep confirm stays armed
BREAKOUT_DECIDE_H1 = 2    # H1 bars to decide a beyond-1 close
FVG_LOOKBACK_M15 = 5      # M15 bars scanned for a confirming FVG

EDGE_SIDES = ("high", "low")


@dataclass
class BoundaryEvent:
    """One boundary decision, in order.  ``kind`` values:

    sweep_wick / sweep_confirmed / sweep_expired /
    breakout_pending (1/2 closes, or 2/2 awaiting M15 BOS) /
    breakout_confirmed (regime switch) / breakout_stalled /
    false_breakout / retest_held / retest_missed /
    regime_reverted / cooldown_started.
    """

    kind: str
    edge: str  # "high" / "low" / "" (regime-wide)
    detail: str
    h1_ts: object = None  # H1 bar close timestamp of the deciding bar


def _edge_state() -> dict:
    return {
        "state": "inside",  # inside | wick | sweep_confirmed |
        # beyond1 | beyond2_no_bos | awaiting_retest |
        # retest_held | breakout_no_retest
        "wick_price": None,
        "wick_ts": None,
        "wick_pos": -1,      # positional index of the wick M15 bar
        "wick_age_m15": 0,
        "confirm_age_m15": 0,
        "reclaim_bars": 0,   # M15 bars since wick closing inside
        "beyond_closes": 0,  # consecutive H1 closes beyond the edge
        "decide_remaining": 0,  # H1 bars left to decide a beyond-1
    }


class BoundaryTracker:
    """Sweep-vs-breakout state machine for one defined range.

    Fed with closed H1 + M15 frames (``update``).  The frames are
    the FULL current frames; only bars newer than the last
    processed close timestamp are consumed, so re-feeding the same
    frames (or restarting from persisted state) never double-counts
    a bar.  Pure bar logic — no feed, no orders, no clock.
    """

    def __init__(self, range_def: RangeDef):
        self.range_def = range_def
        self.atr = float(range_def.atr)
        self.regime = "range"  # "range" | "breakout_trend"
        self.breakout_direction = 0
        self.breakout_edge: str | None = None
        self.breakout_id = 0  # increments per confirmed breakout
        self.lock_remaining = 0
        self.retest_remaining = 0
        self.retest_held = False
        self.pending_revert = False
        self.regime_since_ts = None
        self.breakout_first_close_ts = None
        self.sweep_confirmed: set = set()
        self.cooldown_remaining: dict = {"high": 0, "low": 0}
        self.edge: dict = {s: _edge_state() for s in EDGE_SIDES}
        self.last_h1_ts = None
        self.last_m15_ts = None

    # ---------------------------------------------------------- queries
    @property
    def breakout_pending(self) -> bool:
        return any(
            self.edge[s]["state"] in ("beyond1", "beyond2_no_bos")
            for s in EDGE_SIDES)

    def sweep_armed(self, side: str) -> bool:
        return side in self.sweep_confirmed

    def arm_allowed(self, side: str) -> bool:
        """May a range edge trade arm on ``side`` right now?"""
        return self.cooldown_remaining.get(side, 0) <= 0

    def snapshot(self) -> dict:
        """Runner / /status / verdict view of the machine."""
        return {
            "regime": self.regime,
            "breakout_direction": self.breakout_direction,
            "breakout_edge": self.breakout_edge,
            "breakout_id": self.breakout_id,
            "retest_held": self.retest_held,
            "retest_remaining_m15": int(self.retest_remaining),
            "lock_remaining_h1": int(self.lock_remaining),
            "pending_revert": bool(self.pending_revert),
            "sweep_confirmed_edges": sorted(self.sweep_confirmed),
            "cooldown_edges": sorted(
                s for s in EDGE_SIDES
                if self.cooldown_remaining.get(s, 0) > 0),
            "cooldown_remaining_h1": dict(self.cooldown_remaining),
            "edge_states": {
                s: {"state": self.edge[s]["state"],
                    "beyond_closes": self.edge[s]["beyond_closes"],
                    "wick_age_m15": self.edge[s]["wick_age_m15"],
                    "reclaim_bars": self.edge[s]["reclaim_bars"]}
                for s in EDGE_SIDES},
            "range": self.range_def.to_dict(),
        }

    # ------------------------------------------------------- persistence
    def to_regime_state(self):
        """Serialize the hysteresis clock for ``regime_state.py``."""
        from .regime_state import RegimeState

        sweep_pending = []
        for side in EDGE_SIDES:
            st = self.edge[side]
            if st["state"] in ("wick", "sweep_confirmed"):
                sweep_pending.append({
                    "edge": side, "wick_price": st["wick_price"],
                    "wick_ts": (st["wick_ts"].isoformat()
                                if st["wick_ts"] is not None else None),
                    "wick_age_m15": int(st["wick_age_m15"]),
                    "reclaim_bars_confirmed": int(st["reclaim_bars"]),
                    "confirmed": st["state"] == "sweep_confirmed"})
        return RegimeState(
            regime=self.regime,
            regime_since_ts=(
                self.regime_since_ts.isoformat()
                if self.regime_since_ts is not None else None),
            regime_since_bar=(
                self.breakout_first_close_ts.isoformat()
                if self.breakout_first_close_ts is not None else None),
            lock_remaining_h1=int(self.lock_remaining),
            breakout_confirm_count=int(
                self.edge[self.breakout_edge]["beyond_closes"]
                if self.breakout_edge else 0),
            breakout_direction=int(self.breakout_direction),
            breakout_edge=self.breakout_edge,
            breakout_first_close_time=(
                self.breakout_first_close_ts.isoformat()
                if self.breakout_first_close_ts is not None else None),
            sweep_pending=sweep_pending,
            cooldown_remaining_h1=dict(self.cooldown_remaining),
            last_range_high=float(self.range_def.high),
            last_range_low=float(self.range_def.low),
            last_range_mid=float(self.range_def.mid),
            last_range_atr=float(self.range_def.atr),
            last_processed_bar_close=(
                self.last_h1_ts.isoformat()
                if self.last_h1_ts is not None else None),
            last_processed_m15_close=(
                self.last_m15_ts.isoformat()
                if self.last_m15_ts is not None else None),
        )

    def apply_regime_state(self, state) -> None:
        """Restore the hysteresis clock from a verified RegimeState.

        Counters resume EXACTLY (no reset, no fabrication).  Bar
        cursors resume from the persisted last-processed closes,
        so ``update()`` skips already-counted bars.
        """
        def _counter(value, cap):
            # Bounded: a direct junk state object restored
            # lock/confirm/cooldown = 10**18 (the file path is
            # validated in regime_state.validate_payload; this
            # seam must not trust its caller either).
            return value if isinstance(value, int) \
                and not isinstance(value, bool) \
                and 0 <= value <= cap else 0

        def _stamp(value):
            if not value or isinstance(value, (bool, int, float)):
                return None
            try:
                ts = pd.Timestamp(value)
            except Exception:
                return None
            if pd.isna(ts):
                return None
            aware = ts if ts.tzinfo is not None \
                else ts.tz_localize("UTC")
            now = pd.Timestamp.now(tz="UTC")
            if aware < pd.Timestamp("2000-01-01", tz="UTC") \
                    or aware > now + pd.Timedelta(days=1):
                return None  # forged clock: no cursor
            return ts

        self.lock_remaining = _counter(
            getattr(state, "lock_remaining_h1", 0), 24)
        direction = getattr(state, "breakout_direction", 0)
        self.breakout_direction = direction \
            if direction in (1, -1) \
            and not isinstance(direction, bool) else 0
        edge = getattr(state, "breakout_edge", None)
        self.breakout_edge = edge if edge in EDGE_SIDES else None
        regime = getattr(state, "regime", "range")
        self.regime = regime if regime in (
            "range", "breakout_trend") else "range"
        self.retest_held = False
        self.pending_revert = False
        self.retest_remaining = 0
        if self.regime == "breakout_trend":
            # A restored breakout is still awaiting its retest
            # unless the persist happened after it held — the
            # retest state itself is not persisted (it resolves
            # on the next M15 bar from price action, conservatively
            # re-checking the touch rather than trusting a flag).
            self.retest_remaining = RETEST_WINDOW_M15
            self.breakout_id = 1  # restored breakout already fired
        if self.breakout_edge in EDGE_SIDES:
            self.edge[self.breakout_edge]["beyond_closes"] = \
                _counter(getattr(
                    state, "breakout_confirm_count", 0), 2)
            if self.regime == "breakout_trend":
                self.edge[self.breakout_edge]["state"] = \
                    "awaiting_retest"
        cooldowns = getattr(state, "cooldown_remaining_h1", None)
        if isinstance(cooldowns, dict):
            for key, val in cooldowns.items():
                if key in EDGE_SIDES:
                    self.cooldown_remaining[key] = _counter(val, 24)
        pending = getattr(state, "sweep_pending", None)
        for entry in pending if isinstance(pending, (list, tuple)) \
                else []:
            if not isinstance(entry, dict):
                continue
            side = entry.get("edge")
            wick = _fin_pos(entry.get("wick_price"))
            if side not in EDGE_SIDES or wick is None:
                continue
            st = self.edge[side]
            st["wick_price"] = wick
            st["wick_age_m15"] = _counter(
                entry.get("wick_age_m15"), 96)
            st["reclaim_bars"] = _counter(
                entry.get("reclaim_bars_confirmed"), 96)
            confirmed = entry.get("confirmed") is True
            st["state"] = "sweep_confirmed" if confirmed \
                else "wick"
            if confirmed:
                self.sweep_confirmed.add(side)
            st["wick_ts"] = _stamp(entry.get("wick_ts"))
        self.last_h1_ts = _stamp(
            getattr(state, "last_processed_bar_close", None))
        self.last_m15_ts = _stamp(
            getattr(state, "last_processed_m15_close", None))
        self.breakout_first_close_ts = _stamp(
            getattr(state, "breakout_first_close_time", None))
        self.regime_since_ts = _stamp(
            getattr(state, "regime_since_ts", None))

    # ------------------------------------------------------------ feeding
    def update(self, h1, m15) -> list[BoundaryEvent]:
        """Consume newly closed H1 + M15 bars, in time order.

        M15 bars first (sweep wick / reclaim / BOS / retest live
        on M15), then H1 bars (breakout closes / lock / cooldown
        live on H1).  Bars at or before the last-processed close
        are skipped — idempotent across restarts and re-feeds.
        """
        events: list[BoundaryEvent] = []
        if not _range_sound(self.range_def):
            return events
        try:
            m15_len = len(m15) if m15 is not None else 0
        except Exception:  # noqa: BLE001
            m15_len = 0
        if m15_len:
            events.extend(self._process_m15(m15))
        try:
            h1_len = len(h1) if h1 is not None else 0
        except Exception:  # noqa: BLE001
            h1_len = 0
        if h1_len:
            events.extend(self._process_h1(h1, m15))
        return events

    def _new_bars(self, frame, last_ts):
        """(positions, timestamps) of bars newer than ``last_ts``."""
        out = []
        try:
            n = len(frame)
        except Exception:  # noqa: BLE001
            return out
        for pos in range(n):
            try:
                ts = frame.index[pos]
                if last_ts is None or ts > last_ts:
                    out.append((pos, ts))
            except Exception:  # noqa: BLE001,S112 — bad clock absent
                continue
        return out

    def _process_m15(self, m15) -> list[BoundaryEvent]:
        events: list[BoundaryEvent] = []
        atr = self.atr
        for pos, ts in self._new_bars(m15, self.last_m15_ts):
            self.last_m15_ts = ts
            row = m15.iloc[pos]
            try:
                close = float(row["close"])
                high = float(row["high"])
                low = float(row["low"])
            except Exception:
                continue
            if not _sound_bar(high, low, close):
                continue  # corrupt bar is absent evidence
            prev_close = None
            if pos > 0:
                try:
                    prev_close = float(m15.iloc[pos - 1]["close"])
                    if _fin_pos(prev_close) is None:
                        prev_close = None
                except Exception:
                    prev_close = None
            for side in EDGE_SIDES:
                if self.cooldown_remaining.get(side, 0) > 0:
                    continue  # cooling edge: no new probes
                if self.regime != "range" \
                        and side != self.breakout_edge:
                    continue  # breakout: only the broken edge matters
                st = self.edge[side]
                edge_level = self.range_def.high \
                    if side == "high" else self.range_def.low
                if self.regime == "range":
                    # --- sweep wick: probe beyond + close inside.
                    if st["state"] in ("inside",):
                        if side == "high" and prev_close is not None \
                                and prev_close <= edge_level \
                                and high > edge_level \
                                + SWEEP_WICK_ATR * atr \
                                and close <= edge_level:
                            st["state"] = "wick"
                            st["wick_price"] = high
                            st["wick_ts"] = ts
                            st["wick_pos"] = pos
                            st["wick_age_m15"] = 0
                            st["reclaim_bars"] = 0
                            events.append(BoundaryEvent(
                                "sweep_wick", side,
                                "sweep wick, awaiting reclaim close",
                                self.last_h1_ts))
                    # --- reclaim: a LATER bar closes inside + BOS + FVG.
                    elif st["state"] == "wick" and pos > st["wick_pos"]:
                        st["wick_age_m15"] += 1
                        inside = (close <= edge_level) \
                            if side == "high" \
                            else (close >= edge_level)
                        if inside:
                            st["reclaim_bars"] += 1
                            direction = -1 if side == "high" else +1
                            bos = self._m15_bos(
                                m15, direction, close_price=close,
                                upto_pos=st["wick_pos"])
                            fvg = self._has_fvg(m15, direction,
                                                upto_pos=pos)
                            if bos and fvg:
                                st["state"] = "sweep_confirmed"
                                st["confirm_age_m15"] = 0
                                self.sweep_confirmed.add(side)
                                events.append(BoundaryEvent(
                                    "sweep_confirmed", side,
                                    "sweep reclaim confirmed "
                                    "(M15 BOS + FVG)", self.last_h1_ts))
                        if st["wick_age_m15"] > SWEEP_WICK_EXPIRY_M15 \
                                and st["state"] == "wick":
                            st["state"] = "inside"
                            st["wick_price"] = None
                            events.append(BoundaryEvent(
                                "sweep_expired", side,
                                "sweep wick expired, no reclaim",
                                self.last_h1_ts))
                    elif st["state"] == "sweep_confirmed":
                        st["confirm_age_m15"] += 1
                        if st["confirm_age_m15"] \
                                > SWEEP_CONFIRM_EXPIRY_M15:
                            st["state"] = "inside"
                            st["wick_price"] = None
                            self.sweep_confirmed.discard(side)
                            events.append(BoundaryEvent(
                                "sweep_expired", side,
                                "sweep confirm expired",
                                self.last_h1_ts))
                elif self.regime == "breakout_trend" \
                        and side == self.breakout_edge \
                        and st["state"] == "beyond2_no_bos":
                    # 2nd H1 close beyond already printed; the M15
                    # BOS is the last confirmation piece.
                    if self._m15_bos(m15, self.breakout_direction,
                                     close_price=close,
                                     upto_pos=pos):
                        self._confirm_breakout(ts, events)
                elif self.regime == "breakout_trend" \
                        and side == self.breakout_edge \
                        and st["state"] == "awaiting_retest" \
                        and not self.retest_held:
                    # Retest on the ENTRY clock (rework 2026-11-27):
                    # the M15 bar touches the broken edge band and
                    # closes back in the breakout direction.  The
                    # H1 close used to be the retest detector, so a
                    # breakout waited whole hours while price ran
                    # away from the edge.
                    touches_band = (low <= edge_level + BUFFER_ATR * atr
                                    and high >= edge_level - BUFFER_ATR * atr)
                    closes_breakout_way = (close > edge_level) \
                        if side == "high" else (close < edge_level)
                    if touches_band and closes_breakout_way:
                        self.retest_held = True
                        st["state"] = "retest_held"
                        events.append(BoundaryEvent(
                            "retest_held", side,
                            "retest of broken edge held — size 0.5x -> 1.0x",
                            self.last_h1_ts))
            # Retest window (rework 2026-11-27): counted in M15
            # bars — one decrement per M15 close.  No retest within
            # RETEST_WINDOW_M15 bars -> the breakout stands on 2nd
            # close + BOS alone, still 0.5x until a retest holds (a
            # later retest upgrades).
            if self.regime == "breakout_trend" \
                    and not self.retest_held \
                    and self.retest_remaining > 0:
                self.retest_remaining -= 1
                if self.retest_remaining == 0:
                    st = self.edge[self.breakout_edge]
                    if st["state"] == "awaiting_retest":
                        st["state"] = "breakout_no_retest"
                    events.append(BoundaryEvent(
                        "retest_missed", self.breakout_edge or "",
                        "no retest within 16 M15 bars — breakout "
                        "stands on 2nd close + BOS, size stays 0.5x",
                        self.last_h1_ts))
        return events

    def _process_h1(self, h1, m15) -> list[BoundaryEvent]:
        events: list[BoundaryEvent] = []
        atr = self.atr
        for pos, ts in self._new_bars(h1, self.last_h1_ts):
            self.last_h1_ts = ts
            row = h1.iloc[pos]
            try:
                close = float(row["close"])
                high = float(row["high"])
                low = float(row["low"])
            except Exception:
                continue
            if not _sound_bar(high, low, close):
                continue  # corrupt bar ticks no clock
            # --- hysteresis clocks tick on H1 closes.
            if self.lock_remaining > 0:
                self.lock_remaining -= 1
            for side in EDGE_SIDES:
                if self.cooldown_remaining.get(side, 0) > 0:
                    self.cooldown_remaining[side] -= 1
            if self.pending_revert and self.lock_remaining <= 0:
                self._revert_to_range(ts, events,
                                      "lock expired after false "
                                      "breakout")
            if self.regime == "breakout_trend":
                self._process_h1_breakout(h1, pos, ts, close, high,
                                          low, events)
            else:
                self._process_h1_range(ts, close, high, low, events,
                                       m15=m15)
        return events

    def _process_h1_range(self, ts, close, high, low, events,
                          *, m15=None) -> None:
        """H1 logic while regime == RANGE: breakout counting."""
        atr = self.atr
        for side in EDGE_SIDES:
            st = self.edge[side]
            edge_level = self.range_def.high \
                if side == "high" else self.range_def.low
            beyond = (close > edge_level + BREAKOUT_CLOSE_ATR * atr) \
                if side == "high" else \
                (close < edge_level - BREAKOUT_CLOSE_ATR * atr)
            inside = (close <= edge_level) if side == "high" \
                else (close >= edge_level)
            if st["state"] in ("inside", "wick", "sweep_confirmed"):
                if beyond:
                    st["state"] = "beyond1"
                    st["beyond_closes"] = 1
                    st["decide_remaining"] = BREAKOUT_DECIDE_H1
                    if self.breakout_first_close_ts is None:
                        self.breakout_first_close_ts = ts
                    events.append(BoundaryEvent(
                        "breakout_pending", side,
                        "close beyond 1/2, awaiting 2nd close", ts))
            elif st["state"] == "beyond1":
                if beyond:
                    st["beyond_closes"] = 2
                    # M15 BOS decides now if already printed (the
                    # M15 bars of this same update ran first), else
                    # the machine waits in beyond2_no_bos.
                    bos = False
                    try:
                        m15_len = len(m15) if m15 is not None else 0
                    except Exception:  # noqa: BLE001
                        m15_len = 0
                    if m15_len:
                        bos = self._m15_bos(
                            m15, +1 if side == "high" else -1,
                            close_price=float(m15.iloc[-1]["close"]),
                            upto_pos=len(m15) - 1)
                    if bos:
                        st["state"] = "beyond2_no_bos"
                        self._confirm_breakout(ts, events)
                    else:
                        st["state"] = "beyond2_no_bos"
                        st["decide_remaining"] = BREAKOUT_DECIDE_H1
                        events.append(BoundaryEvent(
                            "breakout_pending", side,
                            "close beyond 2/2, awaiting M15 BOS", ts))
                elif inside:
                    self._false_breakout(side, ts, events,
                                        "close back inside after "
                                        "1 beyond close")
                else:
                    # Close inside the buffer band: neither beyond
                    # nor inside — no decision, window shrinks.
                    st["decide_remaining"] -= 1
                    if st["decide_remaining"] <= 0:
                        st["state"] = "inside"
                        st["beyond_closes"] = 0
                        events.append(BoundaryEvent(
                            "breakout_stalled", side,
                            "beyond-1 close never confirmed "
                            "within window", ts))
            elif st["state"] == "beyond2_no_bos":
                if inside:
                    self._false_breakout(side, ts, events,
                                        "close back inside before "
                                        "M15 BOS")
                else:
                    st["decide_remaining"] -= 1
                    if st["decide_remaining"] <= 0:
                        st["state"] = "inside"
                        st["beyond_closes"] = 0
                        events.append(BoundaryEvent(
                            "breakout_stalled", side,
                            "M15 BOS never arrived within window",
                            ts))

    def _process_h1_breakout(self, h1, pos, ts, close, high, low,
                             events) -> None:
        """H1 logic while regime == BREAKOUT_TREND: failure only.

        The retest is an entry-clock (M15) event — detected in
        _process_m15, never here (rework 2026-11-27).  What H1
        still decides: a close back inside the edge after the
        breakout is a false breakout (regime reverts after the
        H1 lock expires).
        """
        atr = self.atr
        side = self.breakout_edge
        if side not in EDGE_SIDES:
            return
        st = self.edge[side]
        edge_level = self.range_def.high \
            if side == "high" else self.range_def.low
        if self.retest_held:
            return  # retest held: breakout genuine, no revert
        closes_inside = (close < edge_level - BUFFER_ATR * atr) \
            if side == "high" else \
            (close > edge_level + BUFFER_ATR * atr)
        if closes_inside:
            self._false_breakout(side, ts, events,
                                 "close back inside after breakout")

    def _confirm_breakout(self, ts, events) -> None:
        """2 closes beyond + M15 BOS: RANGE -> BREAKOUT_TREND."""
        side = None
        for s in EDGE_SIDES:
            if self.edge[s]["state"] == "beyond2_no_bos":
                side = s
                break
        if side is None:
            return
        direction = +1 if side == "high" else -1
        self.regime = "breakout_trend"
        self.breakout_direction = direction
        self.breakout_edge = side
        self.breakout_id += 1
        self.lock_remaining = REGIME_LOCK_H1
        self.retest_remaining = RETEST_WINDOW_M15
        self.retest_held = False
        self.pending_revert = False
        self.regime_since_ts = ts
        self.edge[side]["state"] = "awaiting_retest"
        self.sweep_confirmed.discard(side)
        events.append(BoundaryEvent(
            "breakout_confirmed", side,
            f"RANGE -> BREAKOUT_TREND {direction:+d} "
            f"(2 closes beyond + M15 BOS), lock {REGIME_LOCK_H1} H1, "
            f"size 0.5x until retest", ts))

    def _false_breakout(self, side: str, ts, events,
                        reason: str) -> None:
        """Close beyond, then close back inside: failed breakout."""
        self.cooldown_remaining[side] = COOLDOWN_H1
        # The reclaim close inside IS the sweep confirm: the
        # mean-reversion playbook arms on the reclaim (sweep logic).
        self.sweep_confirmed.add(side)
        st = self.edge[side]
        st["state"] = "inside"
        st["beyond_closes"] = 0
        st["decide_remaining"] = 0
        st["wick_price"] = None
        events.append(BoundaryEvent(
            "false_breakout", side,
            f"false breakout, back to RANGE ({reason}); "
            f"cooldown {COOLDOWN_H1} H1 on this edge, "
            f"mean-reversion arms on reclaim", ts))
        events.append(BoundaryEvent(
            "cooldown_started", side,
            f"cooldown {COOLDOWN_H1} H1 on {side} edge", ts))
        if self.regime == "breakout_trend":
            if self.lock_remaining > 0:
                # Lock holds the regime: revert when it expires.
                self.pending_revert = True
            else:
                self._revert_to_range(ts, events, reason)

    def _revert_to_range(self, ts, events, reason: str) -> None:
        self.regime = "range"
        self.breakout_direction = 0
        self.breakout_edge = None
        self.retest_held = False
        self.retest_remaining = 0
        self.pending_revert = False
        self.breakout_first_close_ts = None
        events.append(BoundaryEvent(
            "regime_reverted", "",
            f"false breakout, back to RANGE ({reason})", ts))

    def note_invalidation(self, side: str) -> BoundaryEvent | None:
        """Close-Rule invalidation on an edge: cooldown, sweep dead.

        Called by the runner when an armed touch on this edge fails
        the Close Rule.  Returns the cooldown event (or None for a
        bad side).  The invalidation itself is journalled by the
        caller; this only arms the boundary cooldown.
        """
        if side not in EDGE_SIDES:
            return None
        self.cooldown_remaining[side] = COOLDOWN_H1
        self.sweep_confirmed.discard(side)
        self.edge[side]["state"] = "inside"
        self.edge[side]["wick_price"] = None
        return BoundaryEvent(
            "cooldown_started", side,
            f"cooldown {COOLDOWN_H1} H1 on {side} edge "
            f"(Close-Rule invalidation)", self.last_h1_ts)

    # ------------------------------------------------------------ helpers
    def _m15_bos(self, m15, direction: int, *, close_price: float,
                 upto_pos: int) -> bool:
        """M15 break of structure in ``direction`` at ``close_price``.

        The reference swing is the last CONFIRMED M15 swing from
        bars up to ``upto_pos`` (the wick bar for a reclaim, the
        latest bar for a breakout).  ``find_swings`` only returns
        confirmed swings (3 bars each side), so the reference can
        never be the forming / unconfirmed extreme.
        """
        if direction not in (1, -1) \
                or isinstance(direction, bool) \
                or _fin_pos(close_price) is None \
                or isinstance(upto_pos, bool) \
                or not isinstance(upto_pos, int) \
                or upto_pos < 2 * 3 + 5:
            return False
        try:
            sub = m15.iloc[:upto_pos + 1]
            highs, lows = find_swings(
                sub["high"].to_numpy(dtype=float),
                sub["low"].to_numpy(dtype=float), 3)
        except Exception:
            return False
        if direction > 0:
            return bool(highs) \
                and _fin_pos(highs[-1][1]) is not None \
                and close_price > highs[-1][1]
        return bool(lows) \
            and _fin_pos(lows[-1][1]) is not None \
            and close_price < lows[-1][1]

    def _has_fvg(self, m15, direction: int, *, upto_pos: int) -> bool:
        """Unfilled fair-value gap in ``direction`` ending at ``upto_pos``.

        Bearish (direction -1): a bar's low sits above a later bar's
        high (gap down, ``low[i-1] > high[i+1]``).  Bullish: the
        mirror (``high[i-1] < low[i+1]``).  Scanned over the last
        FVG_LOOKBACK_M15 M15 bars — the gap must belong to the
        reclaim move, not ancient history.
        """
        if direction not in (1, -1) \
                or isinstance(direction, bool) \
                or isinstance(upto_pos, bool) \
                or not isinstance(upto_pos, int) or upto_pos < 0:
            return False
        start = max(0, upto_pos - (FVG_LOOKBACK_M15 - 1))
        try:
            window = m15.iloc[start:upto_pos + 1]
            highs = window["high"].to_numpy(dtype=float)
            lows = window["low"].to_numpy(dtype=float)
        except Exception:
            return False
        for i in range(1, len(highs) - 1):
            if _fin_pos(highs[i - 1]) is None \
                    or _fin_pos(lows[i - 1]) is None \
                    or _fin_pos(highs[i + 1]) is None \
                    or _fin_pos(lows[i + 1]) is None:
                continue
            if direction < 0 and lows[i - 1] > highs[i + 1]:
                return True
            if direction > 0 and highs[i - 1] < lows[i + 1]:
                return True
        return False
