"""Named candlestick taxonomy — the standard named patterns as
first-class, causal bar-geometry reads.

The Phase 2 capability census recorded this capability as
ABSENT: the engine measured candle geometry (body/wick ratios in
live/confirmation.py, QM pattern tags) but no detector anywhere
named a hammer, a doji or an engulfing-by-name.  This module is
that detector.  It is an EVIDENCE source: the census-wiring
consumer (live/census_evidence.py) records its reads on live
evaluation records; nothing here gates, scores or decides.

Definitions are the textbook ones, built where possible on the
repo's own canonical geometry (experiments/candles.py — the
context-map study the definitions were mined for):

- **doji** — repo ``is_doji``: body <= 10% of range on a range
  >= 0.5 ATR (indecision).  Subtypes replace the plain name when
  they qualify (one name per bar-shape, never stacked):
  **dragonfly_doji** (lower wick >= 60% of range, upper <= 15% —
  rejection of lows, +1), **gravestone_doji** (mirror, -1),
  **long_legged_doji** (both wicks >= 30% of range, 0).
- **pin family** — repo ``pin_bar`` geometry (dominant wick
  >= 2x body and >= 50% of range), named by the causal trend
  context of the bars BEFORE the pattern bar (net close move
  over the prior 3 bars): lower-wick rejection after a decline
  = **hammer** (+1); the same shape after an advance =
  **hanging_man** (-1); upper-wick rejection after an advance
  = **shooting_star** (-1); after a decline =
  **inverted_hammer** (+1); with no clear prior trend the
  generic **pin_bar_bullish** / **pin_bar_bearish** names are
  used, so every pin event carries exactly one name.
- **bullish_engulfing / bearish_engulfing** — repo ``engulfing``
  (bar body fully engulfs the prior body, opposite colours),
  named by its sign.
- **piercing_line** (+1) / **dark_cloud_cover** (-1) — two-bar:
  a strong prior body; the pattern bar opens beyond the prior
  CLOSE and closes back past the prior body's midpoint without
  fully engulfing it.  (Gap conditions are stated against the
  prior close, the standard continuous-market adaptation —
  24h FX/CFD bars rarely gap beyond the prior extreme.)
- **morning_star** (+1) / **evening_star** (-1) — three-bar: a
  strong first body, a small-bodied star bar closing beyond
  the first bar's close, and a confirming bar closing past
  the first body's midpoint.

Sheet completion (2026-12-12 candle reference, measured as
conviction evidence per timeframe — see
``live/candle_evidence.py``): spinning tops, marubozu, harami,
kicker, tweezer top/bottom, morning/evening doji star, three
white soldiers / black crows, engulfing sandwich, abandoned
baby, rising/falling three methods.  Gap conditions are
stated against prior closes (continuous-market adaptation).

Causality: a pattern completing at bar ``t`` is a function of
bars <= t only (trend context uses bars < t).  The truncation
property is test-pinned.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..experiments.candles import engulfing as _engulfing
from ..experiments.candles import is_doji as _is_doji
from ..experiments.candles import pin_bar as _pin_bar
from ..heikin_ashi import valid_ohlc as _valid_ohlc
from ..reader.indicators import atr as _atr_series

#: Every name this detector can emit (the census-named set:
#: hammer / doji family / engulfing-by-name, plus the standard
#: single/two/three-bar canon built from the same geometry).
PATTERN_NAMES = (
    "doji", "dragonfly_doji", "gravestone_doji",
    "long_legged_doji",
    "hammer", "hanging_man", "inverted_hammer", "shooting_star",
    "pin_bar_bullish", "pin_bar_bearish",
    "bullish_engulfing", "bearish_engulfing",
    "piercing_line", "dark_cloud_cover",
    "morning_star", "evening_star",
    "spinning_top_bullish", "spinning_top_bearish",
    "marubozu_bullish", "marubozu_bearish",
    "bullish_harami", "bearish_harami",
    "bullish_kicker", "bearish_kicker",
    "tweezer_bottom", "tweezer_top",
    "morning_doji_star", "evening_doji_star",
    "three_white_soldiers", "three_black_crows",
    "bullish_engulfing_sandwich", "bearish_engulfing_sandwich",
    "bullish_abandoned_baby", "bearish_abandoned_baby",
    "rising_three_methods", "falling_three_methods",
)

# Doji subtype wick shares (fractions of the bar's range).
_DRAGONFLY_LOWER_MIN = 0.60
_DRAGONFLY_UPPER_MAX = 0.15
_LONG_LEGGED_MIN = 0.30
# A "strong" body for piercing / dark-cloud / star first bars:
# at least this share of the bar's own range.
_STRONG_BODY_FRAC = 0.50
# Star bar: body at most this share of its own range.
_STAR_BODY_FRAC = 0.30


def _trend_before(c: np.ndarray, i: int) -> int:
    """Causal trend context from bars strictly before bar ``i``:
    the net close move over the prior 3 bars.  +1 advance,
    -1 decline, 0 no clear trend (or not enough history)."""
    if i < 4:
        return 0
    if c[i - 1] > c[i - 4]:
        return 1
    if c[i - 1] < c[i - 4]:
        return -1
    return 0


def patterns_at(o, h, l, c, atr_v: float, i: int) -> list[tuple[str, int]]:
    """Every named pattern COMPLETING at bar ``i`` (a function
    of bars <= i only).  Returns [(name, direction)] with
    direction +1 bullish / -1 bearish / 0 indecision."""
    out: list[tuple[str, int]] = []
    # Degenerate input reads absent, never fabricated: index in
    # bounds, every bar the pattern window can touch (i-4..i)
    # geometrically possible, ATR finite (inf ATR made tweezer
    # tolerance infinite; NaN/negative ATR is unknown = 0.0,
    # the sheet patterns' existing bypass semantics).
    try:
        n = len(c)
        atr_v = float(atr_v)
    except (TypeError, ValueError):
        return out
    if not np.isfinite(atr_v) or atr_v < 0:
        atr_v = 0.0
    if i < 1 or i >= n or not (len(o) == len(h) == len(l) == n):
        return out
    # perf21a: exact float64 arrays (the hierarchy scan
    # shape) judge the 5-bar window scalar-wise — the
    # sliced valid_ohlc built ~20 tiny arrays per bar.
    # Same predicate per bar; anything else keeps the
    # array path whole.
    if type(o) is np.ndarray and type(h) is np.ndarray \
            and type(l) is np.ndarray \
            and type(c) is np.ndarray \
            and o.ndim == h.ndim == l.ndim == c.ndim == 1 \
            and o.dtype == h.dtype == l.dtype == c.dtype \
            == np.float64:
        for j in range(max(0, i - 4), i + 1):
            oo, hh, ll, cc = o[j], h[j], l[j], c[j]
            if not (np.isfinite(oo) and np.isfinite(hh)
                    and np.isfinite(ll) and np.isfinite(cc)
                    and oo > 0 and hh > 0 and ll > 0 and cc > 0
                    and hh >= max(oo, cc)
                    and ll <= min(oo, cc)):
                return out
    elif not _valid_ohlc(o[max(0, i - 4):i + 1],
                         h[max(0, i - 4):i + 1],
                         l[max(0, i - 4):i + 1],
                         c[max(0, i - 4):i + 1]).all():
        return out
    rng = h[i] - l[i]
    if rng <= 0:
        return out
    body = c[i] - o[i]
    upper = h[i] - max(o[i], c[i])
    lower = min(o[i], c[i]) - l[i]

    # --- doji family (repo is_doji definition) ----------------
    if _is_doji(o, h, l, c, atr_v, i):
        if lower >= _DRAGONFLY_LOWER_MIN * rng \
                and upper <= _DRAGONFLY_UPPER_MAX * rng:
            out.append(("dragonfly_doji", 1))
        elif upper >= _DRAGONFLY_LOWER_MIN * rng \
                and lower <= _DRAGONFLY_UPPER_MAX * rng:
            out.append(("gravestone_doji", -1))
        elif lower >= _LONG_LEGGED_MIN * rng \
                and upper >= _LONG_LEGGED_MIN * rng:
            out.append(("long_legged_doji", 0))
        else:
            out.append(("doji", 0))
    else:
        # --- pin family (repo pin_bar geometry, trend-named) --
        pin = _pin_bar(o, h, l, c, i)
        if pin:
            trend = _trend_before(c, i)
            if pin > 0:      # lower-wick rejection
                name = ("hammer" if trend < 0 else
                        "hanging_man" if trend > 0 else
                        "pin_bar_bullish")
                out.append((name, 1 if trend <= 0 else -1))
            else:            # upper-wick rejection
                name = ("shooting_star" if trend > 0 else
                        "inverted_hammer" if trend < 0 else
                        "pin_bar_bearish")
                out.append((name, -1 if trend >= 0 else 1))

    # --- engulfing-by-name (repo engulfing geometry) ----------
    eng = _engulfing(o, h, l, c, i)
    if eng > 0:
        out.append(("bullish_engulfing", 1))
    elif eng < 0:
        out.append(("bearish_engulfing", -1))

    # --- piercing line / dark cloud cover ----------------------
    b_prev = c[i - 1] - o[i - 1]
    rng_prev = h[i - 1] - l[i - 1]
    if rng_prev > 0 and abs(b_prev) >= _STRONG_BODY_FRAC * rng_prev:
        mid_prev = (o[i - 1] + c[i - 1]) / 2.0
        if b_prev < 0 and body > 0 and not eng:
            # Bullish: opens at/below the prior close, closes
            # past the prior body's midpoint, short of the open.
            if o[i] <= c[i - 1] and mid_prev < c[i] < o[i - 1]:
                out.append(("piercing_line", 1))
        elif b_prev > 0 and body < 0 and not eng:
            if o[i] >= c[i - 1] and o[i - 1] < c[i] < mid_prev:
                out.append(("dark_cloud_cover", -1))

    # --- morning / evening star --------------------------------
    if i >= 2:
        b0 = c[i - 2] - o[i - 2]
        rng0 = h[i - 2] - l[i - 2]
        b1 = c[i - 1] - o[i - 1]
        rng1 = h[i - 1] - l[i - 1]
        if rng0 > 0 and rng1 > 0 \
                and abs(b0) >= _STRONG_BODY_FRAC * rng0 \
                and abs(b1) <= _STAR_BODY_FRAC * rng1:
            mid0 = (o[i - 2] + c[i - 2]) / 2.0
            if b0 < 0 and c[i - 1] < c[i - 2] and body > 0 \
                    and c[i] > mid0:
                out.append(("morning_star", 1))
            elif b0 > 0 and c[i - 1] > c[i - 2] and body < 0 \
                    and c[i] < mid0:
                out.append(("evening_star", -1))

    out.extend(_sheet_patterns(o, h, l, c, atr_v, i, out))
    return out


def _sheet_patterns(o, h, l, c, atr_v, i, existing):
    """Reference-sheet patterns completing at bar ``i``.
    Causal; names already emitted for this bar are not
    duplicated in a second guise (kicker suppresses the plain
    engulfing name it contains)."""
    out = []
    names = {n for n, _ in existing}
    rng = h[i] - l[i]
    body = c[i] - o[i]
    abody = abs(body)
    upper = h[i] - max(o[i], c[i])
    lower = min(o[i], c[i]) - l[i]
    b_prev = c[i - 1] - o[i - 1]
    rng_prev = h[i - 1] - l[i - 1]
    strong_prev = rng_prev > 0 and abs(b_prev) >= 0.5 * rng_prev

    # --- single: marubozu / spinning top ----------------------
    if abody >= 0.90 * rng and (atr_v <= 0 or abody >= 0.8 * atr_v):
        out.append(("marubozu_bullish" if body > 0
                    else "marubozu_bearish", 1 if body > 0 else -1))
    elif not names & {"doji", "dragonfly_doji", "gravestone_doji",
                      "long_legged_doji", "hammer", "hanging_man",
                      "inverted_hammer", "shooting_star",
                      "pin_bar_bullish", "pin_bar_bearish"} \
            and 0.10 * rng < abody <= 0.30 * rng \
            and upper >= 0.25 * rng and lower >= 0.25 * rng \
            and (atr_v <= 0 or rng >= 0.4 * atr_v):
        out.append(("spinning_top_bullish" if body > 0
                    else "spinning_top_bearish",
                    1 if body > 0 else -1))

    # --- double: harami / kicker / tweezer --------------------
    if strong_prev:
        lo_prev = min(o[i - 1], c[i - 1])
        hi_prev = max(o[i - 1], c[i - 1])
        inside = lo_prev <= min(o[i], c[i]) \
            and max(o[i], c[i]) <= hi_prev
        if inside and abody <= 0.5 * abs(b_prev) and body != 0:
            if b_prev < 0 and body > 0:
                out.append(("bullish_harami", 1))
            elif b_prev > 0 and body < 0:
                out.append(("bearish_harami", -1))
        # Kicker: opens beyond the prior OPEN against the prior
        # body and closes strong the other way.
        if abody >= 0.8 * abs(b_prev) and abody >= 0.6 * rng:
            if b_prev < 0 and body > 0 and o[i] >= o[i - 1]:
                out.append(("bullish_kicker", 1))
            elif b_prev > 0 and body < 0 and o[i] <= o[i - 1]:
                out.append(("bearish_kicker", -1))
    tol = 0.05 * atr_v if atr_v > 0 else 0.02 * rng
    trend = _trend_before(c, i)
    if abs(l[i] - l[i - 1]) <= tol and trend < 0 \
            and c[i] > l[i] + 0.5 * rng:
        out.append(("tweezer_bottom", 1))
    if abs(h[i] - h[i - 1]) <= tol and trend > 0 \
            and c[i] < h[i] - 0.5 * rng:
        out.append(("tweezer_top", -1))

    if i >= 2:
        b0 = c[i - 2] - o[i - 2]
        rng0 = h[i - 2] - l[i - 2]
        b1 = c[i - 1] - o[i - 1]
        rng1 = h[i - 1] - l[i - 1]
        strong0 = rng0 > 0 and abs(b0) >= 0.5 * rng0
        mid0 = (o[i - 2] + c[i - 2]) / 2.0
        star_doji = rng1 > 0 and abs(b1) <= 0.10 * rng1
        # --- doji star / abandoned baby -----------------------
        if strong0 and star_doji:
            gap = 0.1 * atr_v if atr_v > 0 else 0.0
            if b0 < 0 and c[i - 1] < c[i - 2] and body > 0 \
                    and c[i] > mid0:
                baby = c[i - 1] < c[i - 2] - gap and o[i] > c[i - 1]
                out.append(("bullish_abandoned_baby" if baby
                            else "morning_doji_star", 1))
            elif b0 > 0 and c[i - 1] > c[i - 2] and body < 0 \
                    and c[i] < mid0:
                baby = c[i - 1] > c[i - 2] + gap and o[i] < c[i - 1]
                out.append(("bearish_abandoned_baby" if baby
                            else "evening_doji_star", -1))
        # --- three soldiers / crows ---------------------------
        bodies = [b0, b1, body]
        ranges = [rng0, rng1, rng]
        if all(r > 0 for r in ranges):
            if all(b >= 0.5 * r for b, r in zip(bodies, ranges)) \
                    and c[i - 2] < c[i - 1] < c[i] \
                    and o[i - 2] < o[i - 1] < o[i] \
                    and o[i - 1] < c[i - 2] and o[i] < c[i - 1]:
                out.append(("three_white_soldiers", 1))
            if all(-b >= 0.5 * r for b, r in zip(bodies, ranges)) \
                    and c[i - 2] > c[i - 1] > c[i] \
                    and o[i - 2] > o[i - 1] > o[i] \
                    and o[i - 1] > c[i - 2] and o[i] > c[i - 1]:
                out.append(("three_black_crows", -1))
        # --- engulfing sandwich -------------------------------
        # Outer bars share a colour and the third engulfs the
        # middle opposite bar yet closes beyond the first
        # bar's close: the middle move was absorbed.
        if strong0 and b1 != 0 and body != 0 \
                and (b1 > 0) != (b0 > 0) and (body > 0) == (b0 > 0) \
                and abs(body) >= abs(b1):
            if b0 < 0 and c[i] > c[i - 2]:
                out.append(("bullish_engulfing_sandwich", 1))
            elif b0 > 0 and c[i] < c[i - 2]:
                out.append(("bearish_engulfing_sandwich", -1))

    # --- rising / falling three methods (5 bars) --------------
    if i >= 4:
        b_first = c[i - 4] - o[i - 4]
        rng_first = h[i - 4] - l[i - 4]
        mids = [c[i - k] - o[i - k] for k in (3, 2, 1)]
        contained = all(
            l[i - 4] <= min(o[i - k], c[i - k])
            and max(o[i - k], c[i - k]) <= h[i - 4]
            for k in (3, 2, 1))
        if rng_first > 0 and abs(b_first) >= 0.6 * rng_first \
                and contained and body != 0 \
                and (body > 0) == (b_first > 0) \
                and all((m > 0) != (b_first > 0) or m == 0
                        for m in mids) \
                and abs(body) >= 0.5 * rng:
            if b_first > 0 and c[i] > c[i - 4]:
                out.append(("rising_three_methods", 1))
            elif b_first < 0 and c[i] < c[i - 4]:
                out.append(("falling_three_methods", -1))
    # Kicker contains engulfing: one name for the event.
    if any(n.endswith("_kicker") for n, _ in out):
        existing[:] = [(n, d) for n, d in existing
                       if not n.endswith("_engulfing")]
    return out


def detect_named_patterns(df: pd.DataFrame, *,
                          window: int = 10) -> list[dict]:
    """Named patterns completing on the last ``window`` bars of
    ``df`` (the frame as the caller holds it — closed bars on
    the live path).  Each entry: name, direction, the
    completing bar's positional index + timestamp, and its age
    in bars relative to the frame's last bar.  Oldest first."""
    if not isinstance(df, pd.DataFrame) or len(df) < 2:
        return []
    # Exact window only: "10"/True/10.9 are corrupt config,
    # never coerced into a lookback (census3).
    if not isinstance(window, int) \
            or isinstance(window, bool) \
            or not 1 <= window <= 10000:
        return []
    cols = list(df.columns)
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return []
    for c in ("open", "high", "low", "close"):
        dtype = df[c].dtype
        if not pd.api.types.is_numeric_dtype(dtype) \
                or pd.api.types.is_bool_dtype(dtype) \
                or pd.api.types.is_complex_dtype(dtype):
            return []
    try:
        o = df["open"].to_numpy(dtype=float)
        h = df["high"].to_numpy(dtype=float)
        l = df["low"].to_numpy(dtype=float)
        c = df["close"].to_numpy(dtype=float)
        atr_s = _atr_series(df).to_numpy(dtype=float)
    except (TypeError, ValueError, KeyError):
        return []
    tol = 1e-6 * np.maximum(h, 1.0)
    if not np.all(np.isfinite(o) & np.isfinite(h)
                  & np.isfinite(l) & np.isfinite(c)
                  & (o > 0) & (h > 0) & (l > 0) & (c > 0)
                  & (h >= l) & (h <= 1e12)
                  & (o >= l - tol) & (o <= h + tol)
                  & (c >= l - tol) & (c <= h + tol)):
        return []
    n = len(df)
    out: list[dict] = []
    for i in range(max(1, n - window), n):
        atr_v = float(atr_s[i]) if np.isfinite(atr_s[i]) else 0.0
        for name, direction in patterns_at(o, h, l, c, atr_v, i):
            out.append({
                "name": name, "direction": direction,
                "bar_index": int(i),
                "bar_ts": str(df.index[i]),
                "bars_ago": int(n - 1 - i)})
    return out
