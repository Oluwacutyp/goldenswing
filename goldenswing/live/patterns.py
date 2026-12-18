"""Institutional price-action + order-flow pattern library.

Every detector here is a CHAINED component, never a standalone trade
signal.  A pattern alone fires nothing: patterns only matter inside
the narrative state machine (``live/narrative.py``):

    HTF Zone -> Liquidity Sweep -> Displacement -> CHoCH/BOS + FVG
    -> Entry (FVG / OB / breaker / mitigation block)

All detectors are pure functions of CLOSED bars only — no lookahead,
no persistent state, nothing to desync.  Each returns a dict with
at least ``present`` (bool), ``score`` (0-100 contribution),
``invalidation`` (price, or None) and ``detail`` (human-readable
evidence).  ``present=False`` always carries ``reason`` so a caller
can tell "pattern absent" from "not enough bars".

The library covers the full institutional toolkit, as chained
components:

- Market structure: HH/HL, LH/LL, CHoCH, BOS, MSB
- Order blocks: bullish/bearish OB, breaker, mitigation block
- FVG: bullish/bearish, inversion, BPR, CE
- Liquidity: equal highs/lows pools, sweep, run, stop hunt,
  buy-side / sell-side, session highs/lows
- QM (Quasimodo), premium/discount + OTE, AMD phases,
  inducement (IDM), turtle soup, SMT divergence,
  sessions/killzones, volume confirm, news pause.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .multitf import (
    atr14,
    detect_bos_msch_choch,
    displacement_quality,
    find_swings,
    preset_for_frame,
)

SWING_N = 3
DISPLACEMENT_MIN_ATR = 1.5
SWEEP_MIN_ATR = 0.25
FVG_MIN_ATR = 0.05


# ---------------------------------------------------------------- helpers

def _arr(df: pd.DataFrame, col: str) -> np.ndarray:
    return df[col].to_numpy(dtype=float)


def _atr(df: pd.DataFrame) -> float:
    try:
        v = float(atr14(df))
    except Exception:
        return 0.0
    return v if v > 0 else 0.0


def _absent(reason: str) -> dict:
    return {"present": False, "score": 0.0, "invalidation": None,
            "detail": reason, "reason": reason}


def _swings(df: pd.DataFrame, n: int = SWING_N):
    return find_swings(_arr(df, "high"), _arr(df, "low"), n)

def _lookback_ok(v) -> bool:
    return type(v) is int and 1 <= v <= 10000


def _exact_dir(v) -> int:
    return v if type(v) is int and v in (1, -1) else 0


def _finite_pos(v) -> float | None:
    if isinstance(v, bool) or not isinstance(
            v, (int, float, np.integer, np.floating)):
        return None
    out = float(v)
    return out if np.isfinite(out) and 0 < out <= 1e12 else None


def _clock(df):
    """(asi8 stamps, median step ns) or (None, None).

    A readable clock must be strictly increasing: duplicate /
    descending stamps are a corrupt feed, and every positional
    detector would otherwise read future bars as past (play9b).
    Frames with no clock at all read (None, None) and stay
    positional-only; a clock claim that is unreadable is junk.
    """
    stamps = None
    if isinstance(df.index, pd.DatetimeIndex):
        stamps = df.index
    elif "time" in df.columns:
        raw = df["time"]
        if list(df.columns).count("time") != 1:
            return False, None
        if pd.api.types.is_datetime64_any_dtype(raw):
            stamps = pd.DatetimeIndex(raw)
        else:
            return False, None
    if stamps is None:
        return None, None
    if stamps.hasnans or not stamps.is_monotonic_increasing \
            or stamps.has_duplicates:
        return False, None
    asi8 = stamps.asi8
    step = int(np.median(np.diff(asi8))) if len(asi8) > 1 else None
    return asi8, step


def _frame_ok(df) -> bool:
    return _sound_ohlc(df) and _clock(df)[0] is not False


def _sound_ohlc(df) -> bool:
    """Real numeric, finite, positive, possible bars only.

    String prices coerced, complex discarded its imaginary
    part, a NaN close read as discount/longs, and an
    impossible close outside [low, high] fabricated the
    premium/OTE read (census3).  Corrupt is absent."""
    if not isinstance(df, pd.DataFrame) or len(df) == 0:
        return False
    cols = list(df.columns)
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return False
    arrs = {}
    for c in ("open", "high", "low", "close"):
        dtype = df[c].dtype
        if not pd.api.types.is_numeric_dtype(dtype) \
                or pd.api.types.is_bool_dtype(dtype) \
                or pd.api.types.is_complex_dtype(dtype):
            return False
        arrs[c] = df[c].to_numpy(dtype=float)
    o, h, l, c = (arrs[k] for k in ("open", "high", "low", "close"))
    tol = 1e-6 * np.maximum(h, 1.0)
    return bool(np.all(
        np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
        & np.isfinite(c) & (o > 0) & (h > 0) & (l > 0)
        & (c > 0) & (h >= l) & (h <= 1e12)
        & (o >= l - tol) & (o <= h + tol)
        & (c >= l - tol) & (c <= h + tol)))


# ---------------------------------------------------------------- structure

def structure_event(df: pd.DataFrame, *, trend: int = 0,
                    config=None) -> dict:
    """Last-bar structure event: CHoCH / BOS / MSCH / MSB / none.

    Wraps ``detect_bos_msch_choch`` and adds MSB: a CHoCH that also
    clears the OLDER minor level — a confirmed reversal, not just a
    first break against the trend.

    A break exists on the confirmation criteria (confirmation.py):
    close beyond the last opposing swing by >= 0.1x ATR, on a
    body-dominated bar closing in the break direction.  Bar size is
    quality, not existence — the result carries a ``displacement``
    dict (body ratios + ``strong``, the old displacement gate's
    verdict) so a caller that needs strength can read it.

    ``config`` is the clock-appropriate preset for this frame.  When
    omitted it is inferred from the frame's bar spacing (M5 bars get
    SCALP, not the D1/H4/H1 default).
    """
    if df is None or not _frame_ok(df) \
            or len(df) < 2 * SWING_N + 5 \
            or not (type(trend) is int and trend in (-1, 0, 1)):
        return _absent("not enough bars for structure")
    if config is not None and not all(
            isinstance(getattr(config, attr, None), (int, float))
            and not isinstance(getattr(config, attr, None), bool)
            and np.isfinite(getattr(config, attr))
            for attr in ("break_body_wick_min", "displacement_body_mult",
                         "atr_mult", "body_range_min")):
        return _absent("unreadable structure config")
    highs, lows = _swings(df)
    if len(highs) < 2 or len(lows) < 2:
        return _absent("fewer than 2 confirmed swings per side")
    ref_high, ref_low = highs[-1][1], lows[-1][1]
    min_high = highs[-2][1] if len(highs) >= 2 else None
    min_low = lows[-2][1] if len(lows) >= 2 else None
    atr = _atr(df)
    cfg = config if config is not None else preset_for_frame(df)
    ev = detect_bos_msch_choch(df, ref_high, ref_low, atr, trend=trend,
                               minor_high=min_high, minor_low=min_low,
                               config=cfg)
    if ev is None:
        return _absent("no BOS/CHoCH/MSCH on last bar")
    close = float(df["close"].iloc[-1])
    is_msb = False
    if ev.startswith("CHoCH"):
        # MSB: CHoCH that also cleared the older minor level.
        if ev.endswith("bull") and min_high is not None \
                and close > min_high:
            is_msb = True
        if ev.endswith("bear") and min_low is not None \
                and close < min_low:
            is_msb = True
    direction = 1 if ev.endswith("bull") else -1
    kind = "MSB" if is_msb else ev.split("_")[0]
    inv = ref_low if direction > 0 else ref_high
    return {"present": True, "score": 75.0 if kind in ("CHoCH", "MSB")
            else 60.0, "invalidation": float(inv),
            "detail": f"{kind} {ev} close {close:.1f}",
            "kind": kind, "event": ev, "direction": direction,
            "ref_high": float(ref_high), "ref_low": float(ref_low),
            "displacement": displacement_quality(df, atr, config=cfg)}


# First breaks against the bias: an MSCH / CHoCH / MSB event on the
# faster clock.  A CHoCH is the first break against the prior trend
# (confirmation.py: close beyond the last opposing swing by >= 0.1 x
# ATR, body-dominated, never wick-only); in this detector's taxonomy
# that break is an MSCH while the older minor level still holds and
# a CHoCH/MSB once it clears it too.  BOS is a continuation break
# and never qualifies.
_FIRST_BREAK_KINDS = ("MSCH", "CHoCH", "MSB")


def _latest_first_break(faster: pd.DataFrame, trend: int,
                        lookback: int = 18) -> dict | None:
    """Latest first-break event on a faster clock, or None.

    Evaluates ``structure_event`` on each recent closed bar as-of
    that bar (no future candles leak), with ``trend`` as the prior
    trend the break is measured against.  MSCH labelling does not
    read ``trend`` at all; the CHoCH-vs-BOS label does, and a break
    against the trend is a CHoCH precisely because the trend runs
    the other way — the label is the definition working, not a
    circle.  Callers pass the RAW swing bias here and correct once;
    the corrected bias is never fed back into this scan.
    """
    if faster is None or not _frame_ok(faster) or len(faster) < 35 \
            or not _lookback_ok(lookback):
        return None
    start = max(2 * SWING_N + 5, len(faster) - lookback)
    latest = None
    for pos in range(start, len(faster)):
        prefix = faster.iloc[:pos + 1]
        try:
            event = structure_event(prefix, trend=trend)
        except (ValueError, TypeError, IndexError, KeyError):
            continue
        if event.get("present") \
                and event.get("kind") in _FIRST_BREAK_KINDS \
                and event.get("direction") in (-1, 1):
            latest = {**event, "event_ts": faster.index[pos]}
    return latest


def trend_bias(df: pd.DataFrame, *, swing_n: int = SWING_N,
               faster: pd.DataFrame | None = None,
               faster_lookback: int = 18) -> dict:
    """HH/HL vs LH/LL on the last two confirmed swing pairs.

    The swing read alone lags by construction (it needs two
    confirmed swing pairs), so after a turn it keeps pointing the
    old way while the entry clock has already confirmed the new
    one.  When ``faster`` (closed bars from a faster clock, e.g.
    M5 under an M15 bias) is given, the bias never reports a
    direction a confirmed faster break has already overturned:
    the latest MSCH / CHoCH / MSB event in the recent faster
    window whose direction contradicts the swing bias flips the
    bias to that direction.  The flip happens on the FIRST break
    — a CHoCH is the first break against the prior trend
    (confirmation.py) and an MSCH is that same break with the
    older level still holding; waiting for the MSB (CHoCH + BOS)
    would arm into the move.  BOS never qualifies: it is a
    continuation break.  A flat (0) swing bias has no direction
    to overturn and stays 0.

    The scan is single-pass: events are evaluated with the RAW
    swing bias as the prior trend, then the bias is corrected
    once.  The corrected bias is never fed back into the scan,
    so the correction cannot oscillate.  ``base_bias`` is the
    swing read; ``overturn`` / ``overturn_kind`` name the flipping
    break (0 / None when the swing read stands).  ``base_detail``
    is the swing read's detail, so a caller can name the overturn
    against the slow clock it read from.  Without ``faster`` the
    behaviour is exactly the old swing read.
    """
    if df is None or not _frame_ok(df) or not _lookback_ok(swing_n) \
            or swing_n > 50 or len(df) < 2 * swing_n + 5:
        return {"bias": 0, "detail": "not enough bars",
                "base_bias": 0, "overturn": 0, "overturn_kind": None,
                "base_detail": "not enough bars"}
    highs, lows = _swings(df, swing_n)
    if len(highs) < 2 or len(lows) < 2:
        return {"bias": 0, "detail": "fewer than 2 swings per side",
                "base_bias": 0, "overturn": 0, "overturn_kind": None,
                "base_detail": "fewer than 2 swings per side"}
    hh = highs[-1][1] > highs[-2][1]
    hl = lows[-1][1] > lows[-2][1]
    lh = highs[-1][1] < highs[-2][1]
    ll = lows[-1][1] < lows[-2][1]
    if hh and hl:
        base, detail = 1, "HH + HL"
    elif lh and ll:
        base, detail = -1, "LH + LL"
    else:
        return {"bias": 0, "detail": "mixed swings (range)",
                "base_bias": 0, "overturn": 0, "overturn_kind": None,
                "base_detail": "mixed swings (range)"}
    if faster is None:
        return {"bias": base, "detail": detail, "base_bias": base,
                "overturn": 0, "overturn_kind": None,
                "base_detail": detail}
    # A faster frame from another era (future bars, or a dead
    # feed a week behind) never overturns today's bias (play9b).
    slow_clock, slow_step = _clock(df)
    fast_clock, fast_step = _clock(faster) \
        if faster is not None and _frame_ok(faster) else (False, None)
    if slow_clock is not None:
        if fast_clock is None or fast_clock is False:
            return {"bias": base, "detail": detail, "base_bias": base,
                    "overturn": 0, "overturn_kind": None,
                    "base_detail": detail}
        ahead = int(fast_clock[-1]) - int(slow_clock[-1])
        if ahead > max(slow_step or 0, fast_step or 0) \
                or ahead < -96 * 3600 * 10**9:
            return {"bias": base, "detail": detail, "base_bias": base,
                    "overturn": 0, "overturn_kind": None,
                    "base_detail": detail}
    event = _latest_first_break(faster, base, lookback=faster_lookback)
    if event is None or int(event["direction"]) != -base:
        return {"bias": base, "detail": detail, "base_bias": base,
                "overturn": 0, "overturn_kind": None,
                "base_detail": detail}
    direction = int(event["direction"])
    kind = str(event["kind"])
    return {"bias": direction,
            "detail": f"{kind} reversal overrides {detail}",
            "base_bias": base, "overturn": direction,
            "overturn_kind": kind, "base_detail": detail}


# ---------------------------------------------------------------- order blocks

def order_blocks(df: pd.DataFrame, *, lookback: int = 60) -> list[dict]:
    """Bullish / bearish order blocks from displacement bars.

    An OB is the last OPPOSITE candle before a displacement bar
    (body > 1.5x the 20-bar mean body).  The OB band is that
    candle's full range.  Returns unmitigated + mitigated blocks
    (newest first); mitigation = a later close inside the band
    that then pushes 0.5 ATR beyond it.
    """
    if not _lookback_ok(lookback) or df is None \
            or len(df) < 25 or not _frame_ok(df):
        return []
    sub = df.tail(lookback)
    o, h, l, c = (_arr(sub, k) for k in ("open", "high", "low", "close"))
    atr = _atr(df)
    if atr <= 0:
        return []
    bodies = np.abs(c - o)
    mean_body = float(np.mean(bodies[:-1])) if len(bodies) > 1 else 0.0
    out: list[dict] = []
    for i in range(1, len(sub) - 1):
        if bodies[i] <= 1.5 * mean_body or bodies[i] <= 0:
            continue
        direction = 1 if c[i] > o[i] else -1
        # OB = last opposite candle before the displacement bar.
        j = i - 1
        if j < 0 or (c[j] > o[j]) == (direction > 0):
            continue
        top, bottom = float(h[j]), float(l[j])
        mitigated = False
        for k in range(i + 1, len(sub)):
            if bottom <= c[k] <= top:
                # Inside close: mitigated only if it then pushes
                # 0.5 ATR beyond the band.
                later = c[k + 1:] if k + 1 < len(sub) else np.array([])
                if direction > 0 and len(later) \
                        and float(np.max(later)) > top + 0.5 * atr:
                    mitigated = True
                if direction < 0 and len(later) \
                        and float(np.min(later)) < bottom - 0.5 * atr:
                    mitigated = True
                break
        # Touch count: distinct visits into the band after the
        # displacement bar (first touch is the friend's validity
        # criterion; measured 2026-12-12, gs-ob-definitions-verify:
        # first-touch fills beat multi-touch on H1 OB/breaker).
        touches = 0
        in_band = False
        for k in range(i + 1, len(sub)):
            now_in = l[k] <= top and h[k] >= bottom
            if now_in and not in_band:
                touches += 1
            in_band = now_in
        out.append({"kind": "bullish_ob" if direction > 0
                    else "bearish_ob", "direction": direction,
                    "top": top, "bottom": bottom,
                    "level": (top + bottom) / 2.0,
                    "midpoint": (top + bottom) / 2.0,
                    "touches": touches,
                    "bar_index": int(i),
                    "ts": sub.index[i], "mitigated": mitigated,
                    "score": 55.0 if not mitigated else 20.0})
    out.sort(key=lambda b: b["bar_index"], reverse=True)
    return out


def breaker_blocks(df: pd.DataFrame, *, lookback: int = 60) -> list[dict]:
    """Breakers: an OB that was BROKEN (close through its far
    edge, against the OB) and now acts as flipped
    support/resistance.

    A bullish OB breaks when a later bar closes BELOW its bottom;
    a bearish OB when a later bar closes ABOVE its top.  (The
    previous implementation tested the opposite inequality — a
    close beyond the band in the OB's OWN direction, which the
    displacement itself nearly always produces — and scanned the
    whole window including bars before the OB existed.  Measured
    2026-12-12, gs-ob-breaker-verify: as-coded breakers were
    same-direction continuation zones mislabelled as flipped;
    corrected polarity matches smc_reference's is_breaker.)
    """
    obs = order_blocks(df, lookback=lookback)
    if not obs:
        return []
    c = _arr(df.tail(lookback), "close")
    out = []
    for ob in obs:
        if ob["mitigated"]:
            continue
        # Broken = a close after the OB's displacement bar,
        # through the far edge, against the OB direction.
        later = c[ob["bar_index"] + 1:]
        if ob["direction"] > 0:
            broken = bool(np.any(later < ob["bottom"]))
        else:
            broken = bool(np.any(later > ob["top"]))
        if broken:
            out.append({**ob, "kind": "breaker",
                        "direction": -ob["direction"],
                        "score": 65.0})
    return out


def mitigation_blocks(df: pd.DataFrame, *, lookback: int = 60) -> list[dict]:
    """Mitigation blocks: OBs that were mitigated and now act as
    the fresh OB for the next leg (the mitigation itself becomes
    the level)."""
    return [ob for ob in order_blocks(df, lookback=lookback)
            if ob["mitigated"]]


# ---------------------------------------------------------------- FVG

def fvg_list(df: pd.DataFrame, *, lookback: int = 120) -> list[dict]:
    """All FVGs in the window with fill / inversion state.

    Bullish FVG at bar i: low[i] > high[i-2] (gap up, unfilled
    imbalance).  Bearish: high[i] < low[i-2].  CE = 50% of the
    gap.  Inversion: the gap was filled (close through the far
    edge) and price then reversed — the filled FVG flips to
    support/resistance.  BPR: a bullish + bearish FVG overlapping
    (balanced price range = strong level).
    """
    if df is None or not _lookback_ok(lookback) \
            or not _frame_ok(df) or len(df) < 5:
        return []
    sub = df.tail(lookback)
    h, l, c = (_arr(sub, k) for k in ("high", "low", "close"))
    atr = _atr(df)
    out: list[dict] = []
    for i in range(2, len(sub)):
        if h[i] - l[i] <= FVG_MIN_ATR * atr and atr > 0:
            continue
        if l[i] > h[i - 2]:
            gap = (float(h[i - 2]), float(l[i]))
            direction = 1
        elif h[i] < l[i - 2]:
            gap = (float(h[i]), float(l[i - 2]))
            direction = -1
        else:
            continue
        top, bottom = max(gap), min(gap)
        filled = False
        inverted = False
        for k in range(i + 1, len(sub)):
            if bottom <= c[k] <= top:
                filled = True
            if filled and ((direction > 0 and c[k] < bottom)
                           or (direction < 0 and c[k] > top)):
                inverted = True
                break
        out.append({"kind": "bullish_fvg" if direction > 0
                    else "bearish_fvg", "direction": direction,
                    "top": top, "bottom": bottom,
                    "ce": (top + bottom) / 2.0,
                    "bar_index": int(i), "ts": sub.index[i],
                    "filled": filled, "inverted": inverted,
                    "score": 60.0 if not filled else (
                        65.0 if inverted else 25.0)})
    # BPR: overlapping bull + bear FVGs.
    for a in out:
        for b in out:
            if a is b or a["direction"] == b["direction"]:
                continue
            if min(a["top"], b["top"]) > max(a["bottom"], b["bottom"]):
                a["bpr"] = True
                a["score"] = max(a["score"], 75.0)
    out.sort(key=lambda f: f["bar_index"], reverse=True)
    return out


def unfilled_fvgs(df: pd.DataFrame, *, direction: int | None = None,
                  lookback: int = 120) -> list[dict]:
    """Unfilled FVGs (optionally one direction) — the entry levels."""
    if direction is not None and _exact_dir(direction) == 0:
        return []
    return [f for f in fvg_list(df, lookback=lookback)
            if not f["filled"] and (direction is None
                                    or f["direction"] == direction)]


# ---------------------------------------------------------------- liquidity

def liquidity_pools(df: pd.DataFrame, *, tol_atr: float = 0.5,
                    min_points: int = 3, lookback: int = 240) -> list[dict]:
    """Equal highs / equal lows clusters = liquidity pools.

    3+ swing highs (or lows) within tol_atr x ATR of each other.
    Buy-side liquidity sits above equal highs; sell-side below
    equal lows.  Pools are where stops rest — and where sweeps hunt.
    """
    if df is None or not _frame_ok(df) or len(df) < 10:
        return []
    # Degenerate params are no evidence: tol=inf pooled every
    # swing into one fake pool; lookback<=0 tail()s the wrong end.
    tol = _finite_pos(tol_atr) if tol_atr != 0 else 0.0
    if tol is None or tol > 10.0 or not _lookback_ok(lookback) \
            or type(min_points) is not int \
            or not 3 <= min_points <= 1000:
        return []
    tol_atr = tol
    atr = _atr(df)
    if not np.isfinite(atr) or atr <= 0:
        return []
    sub = df.tail(lookback)
    highs, lows = find_swings(_arr(sub, "high"), _arr(sub, "low"),
                              SWING_N)
    pools: list[dict] = []
    for side, swings in (("buy_side", highs), ("sell_side", lows)):
        levels = [p for _, p in swings]
        used = [False] * len(levels)
        for i, lv in enumerate(levels):
            if used[i]:
                continue
            group = [lv]
            used[i] = True
            for j in range(i + 1, len(levels)):
                if not used[j] and abs(levels[j] - lv) <= tol_atr * atr:
                    group.append(levels[j])
                    used[j] = True
            if len(group) >= min_points:
                pools.append({"side": side, "level": float(np.mean(group)),
                              "points": len(group), "score": 70.0,
                              "detail": f"{len(group)} equal "
                              f"{'highs' if side == 'buy_side' else 'lows'}"})
    return pools


def detect_sweep(df: pd.DataFrame, level: float, *, direction: int,
                 atr: float | None = None) -> dict:
    """Liquidity sweep of ``level`` on the last bars.

    Sweep = a bar wicks BEYOND the level by >= SWEEP_MIN_ATR x ATR
    and CLOSES BACK on the inside.  ``direction`` is the intended
    trade direction AFTER the sweep (opposite the sweep push):
    a sweep above a high (+1 push) sets up a SHORT (-1).
    A wick alone (no close back inside) is not a sweep.
    """
    if df is None or not _frame_ok(df) or len(df) < 2 \
            or _exact_dir(direction) == 0 \
            or _finite_pos(level) is None:
        return _absent("not enough bars for sweep")
    level = _finite_pos(level)
    a = _finite_pos(atr) if atr is not None else _atr(df)
    if a is None or a <= 0:
        return _absent("ATR unmeasurable")
    h, l, c = (_arr(df, k) for k in ("high", "low", "close"))
    for i in range(len(df) - 1, max(0, len(df) - 6), -1):
        if direction < 0:  # sweep above a high -> short
            if h[i] >= level + SWEEP_MIN_ATR * a and c[i] < level:
                return {"present": True, "score": 70.0,
                        "invalidation": float(h[i]),
                        "detail": f"sweep above {level:.1f}: wick "
                        f"{h[i]:.1f}, close back {c[i]:.1f}",
                        "wick": float(h[i]), "close": float(c[i]),
                        "bar_index": int(i), "ts": df.index[i]}
        else:  # sweep below a low -> long
            if l[i] <= level - SWEEP_MIN_ATR * a and c[i] > level:
                return {"present": True, "score": 70.0,
                        "invalidation": float(l[i]),
                        "detail": f"sweep below {level:.1f}: wick "
                        f"{l[i]:.1f}, close back {c[i]:.1f}",
                        "wick": float(l[i]), "close": float(c[i]),
                        "bar_index": int(i), "ts": df.index[i]}
    return _absent("no sweep wick + close-back-inside in last 5 bars")


def detect_displacement(df: pd.DataFrame, *, direction: int,
                        window: int = 3,
                        min_atr: float = DISPLACEMENT_MIN_ATR) -> dict:
    """Violent move: >= min_atr x ATR in <= window bars, with an
    FVG left behind.  Displacement without an FVG is drift, not
    institutional sponsorship."""
    if df is None or not _frame_ok(df) \
            or _exact_dir(direction) == 0 \
            or not _lookback_ok(window) or window > 1000 \
            or _finite_pos(min_atr) is None or min_atr > 100.0 \
            or len(df) < window + 2:
        return _absent("not enough bars for displacement")
    atr = _atr(df)
    if atr <= 0:
        return _absent("ATR unmeasurable")
    c = _arr(df, "close")
    start = float(c[-window - 1])
    end = float(c[-1])
    move = (end - start) * direction
    if move < min_atr * atr:
        return _absent(f"move {move:.1f} < {min_atr}x ATR "
                       f"({min_atr * atr:.1f}) in {window} bars")
    fvgs = [f for f in fvg_list(df, lookback=window + 6)
            if f["direction"] == direction and not f["filled"]]
    if not fvgs:
        return _absent("displacement without an FVG — drift, not "
                       "sponsorship")
    return {"present": True, "score": 75.0,
            "invalidation": float(min(c[-window - 1:]))
            if direction > 0 else float(max(c[-window - 1:])),
            "detail": f"displacement {move:.1f} = "
            f"{move / atr:.1f}x ATR in {window} bars, FVG left",
            "move_atr": float(move / atr), "fvg": fvgs[0]}


# ---------------------------------------------------------------- QM / premium / OTE

def detect_qm(df: pd.DataFrame, *, lookback: int = 120) -> dict:
    """Quasimodo: head-and-shoulders structure, entry at the QM
    shoulder / OB.  Short QM: higher high (head), lower high
    (right shoulder), break below the neckline (low between head
    and right shoulder).  Mirror for longs.  Returns the most
    recent completed QM, or absent."""
    if df is None or not _frame_ok(df) or not _lookback_ok(lookback) \
            or len(df) < 30:
        return _absent("not enough bars for QM")
    sub = df.tail(lookback)
    highs, lows = find_swings(_arr(sub, "high"), _arr(sub, "low"),
                              SWING_N)
    if len(highs) < 3 or len(lows) < 2:
        return _absent("fewer than 3 swing highs / 2 swing lows")
    # Short QM: head = max high, shoulders on either side, the
    # right shoulder below the head, neckline = low between head
    # and right shoulder; trigger = close below neckline.
    for d in (-1, 1):
        if d < 0:
            head_i, head_p = max(highs, key=lambda p: p[1])
            later = [p for p in highs if p[0] > head_i]
            earlier = [p for p in highs if p[0] < head_i]
            if not later or not earlier:
                continue
            shoulder_i, shoulder_p = later[-1]
            if shoulder_p >= head_p:
                continue
            neck = [p for p in lows
                    if head_i < p[0] < shoulder_i]
            if not neck:
                continue
            neckline = min(p for _, p in neck)
            closes = _arr(sub, "close")
            # Sequence: the shoulder swing confirms at
            # shoulder_i+SWING_N; a break before that close is
            # not a QM break, and a later close back through
            # the head invalidates the completed QM (play9b).
            trig = [i for i in range(shoulder_i + SWING_N, len(sub))
                    if closes[i] < neckline]
            if trig and not np.any(closes[trig[0]:] > head_p):
                return {"present": True, "score": 70.0,
                        "invalidation": float(head_p),
                        "detail": f"short QM head {head_p:.1f} "
                        f"shoulder {shoulder_p:.1f} neckline "
                        f"{neckline:.1f}", "direction": -1,
                        "neckline": float(neckline),
                        "head": float(head_p),
                        "shoulder": float(shoulder_p)}
        else:
            head_i, head_p = min(lows, key=lambda p: p[1])
            later = [p for p in lows if p[0] > head_i]
            earlier = [p for p in lows if p[0] < head_i]
            if not later or not earlier:
                continue
            shoulder_i, shoulder_p = later[-1]
            if shoulder_p <= head_p:
                continue
            neck = [p for p in highs
                    if head_i < p[0] < shoulder_i]
            if not neck:
                continue
            neckline = max(p for _, p in neck)
            closes = _arr(sub, "close")
            trig = [i for i in range(shoulder_i + SWING_N, len(sub))
                    if closes[i] > neckline]
            if trig and not np.any(closes[trig[0]:] < head_p):
                return {"present": True, "score": 70.0,
                        "invalidation": float(head_p),
                        "detail": f"long QM head {head_p:.1f} "
                        f"shoulder {shoulder_p:.1f} neckline "
                        f"{neckline:.1f}", "direction": 1,
                        "neckline": float(neckline),
                        "head": float(head_p),
                        "shoulder": float(shoulder_p)}
    return _absent("no completed QM in window")


def premium_discount(df: pd.DataFrame, *, lookback: int = 120) -> dict:
    """Equilibrium (50% of the range), premium / discount, OTE.

    Premium (above EQ) = shorts only.  Discount (below EQ) =
    longs only.  OTE = 62-79% Fibonacci retracement of the last
    displacement leg — the optimal trade entry on the retrace.
    """
    if not _lookback_ok(lookback) or df is None \
            or len(df) < 10 or not _frame_ok(df):
        return {"eq": None, "detail": "not enough bars"}
    sub = df.tail(lookback)
    hi, lo = float(sub["high"].max()), float(sub["low"].min())
    if not hi > lo:
        return {"eq": None, "detail": "flat range: no premium/discount"}
    eq = (hi + lo) / 2.0
    last = float(sub["close"].iloc[-1])
    # Last displacement leg: the largest 5-bar move in the window.
    c = _arr(sub, "close")
    best = (0.0, 0, 0)
    for i in range(len(c) - 5):
        mv = abs(float(c[i + 5]) - float(c[i]))
        if mv > best[0]:
            best = (mv, i, i + 5)
    _, a, b = best
    leg_lo, leg_hi = min(float(c[a]), float(c[b])), \
        max(float(c[a]), float(c[b]))
    leg_dir = 1 if float(c[b]) > float(c[a]) else -1
    span = leg_hi - leg_lo
    ote = {"low": leg_hi - 0.79 * span, "high": leg_hi - 0.62 * span} \
        if leg_dir > 0 else \
        {"low": leg_lo + 0.62 * span, "high": leg_lo + 0.79 * span}
    return {"eq": eq, "range_high": hi, "range_low": lo,
            "zone": "premium" if last > eq else "discount",
            "allowed_direction": -1 if last > eq else 1,
            "ote": ote, "ote_50": (leg_hi + leg_lo) / 2.0,
            "detail": f"EQ {eq:.1f}, price {last:.1f} in "
            f"{'premium (shorts only)' if last > eq else 'discount (longs only)'}"}


# ---------------------------------------------------------------- AMD / inducement / turtle soup

def amd_phase(df: pd.DataFrame, *, lookback: int = 120) -> dict:
    """Accumulation -> Manipulation -> Distribution, from bars.

    Accumulation: range + compression (ATR contracting, inside
    bars).  Manipulation: a sweep in the last N bars.  Distribution:
    displacement + BOS after a sweep.  AMD is the NARRATIVE the
    state machine maps to — never a gate on its own.
    """
    if df is None or not _frame_ok(df) or not _lookback_ok(lookback) \
            or len(df) < 30:
        return {"phase": "unknown", "detail": "not enough bars"}
    sub = df.tail(lookback)
    atr = _atr(df)
    atrs = sub["high"].rolling(14).max() - sub["low"].rolling(14).min()
    compressed = False
    if len(atrs) >= 28:
        recent = float(np.nanmean(atrs.tail(14)))
        older = float(np.nanmean(atrs.iloc[-28:-14]))
        compressed = older > 0 and recent < 0.75 * older
    h, l, c = (_arr(sub, k) for k in ("high", "low", "close"))
    swept = None
    # The swept range is the range BEFORE the sweep bar: testing
    # against a window maximum that includes the sweep bar itself
    # made manipulation/distribution unreachable (play9b), and
    # int(sub.index[i]) crashed on a DatetimeIndex / rewound on a
    # tail() window.  Positions only.
    for i in range(len(sub) - 1, max(0, len(sub) - 20), -1):
        if i < 10 or atr <= 0:
            continue
        hi = float(np.max(h[:i]))
        lo = float(np.min(l[:i]))
        if h[i] >= hi + 0.25 * atr and c[i] < hi:
            swept = ("high", float(h[i]), int(i))
            break
        if l[i] <= lo - 0.25 * atr and c[i] > lo:
            swept = ("low", float(l[i]), int(i))
            break
    if swept is not None:
        # Displacement after the sweep?
        tail = sub.iloc[swept[2] + 1:]
        if len(tail):
            mv = float(tail["close"].iloc[-1] - tail["close"].iloc[0])
            if abs(mv) >= DISPLACEMENT_MIN_ATR * atr:
                return {"phase": "distribution",
                        "detail": f"sweep {swept[0]} then "
                        f"displacement {mv:.1f}",
                        "sweep": swept}
        return {"phase": "manipulation",
                "detail": f"sweep {swept[0]} {swept[1]:.1f}, "
                "awaiting displacement", "sweep": swept}
    if compressed:
        return {"phase": "accumulation",
                "detail": "range + ATR compression"}
    return {"phase": "unknown",
            "detail": "no accumulation / sweep signature"}


def inducement_level(df: pd.DataFrame, *, direction: int) -> dict:
    """IDM: the last swing before the sweep — the inducement that
    must be taken before the true move.  Longs: the last lower
    low swept (sell-side inducement).  Shorts: the last higher
    high swept (buy-side inducement)."""
    if df is None or not _frame_ok(df) or len(df) < 10 \
            or _exact_dir(direction) == 0:
        return _absent("not enough bars for inducement")
    highs, lows = _swings(df)
    if direction > 0:
        if not lows:
            return _absent("no swing lows")
        lv = lows[-1][1]
        return {"present": True, "score": 50.0, "invalidation": None,
                "detail": f"sell-side inducement low {lv:.1f}",
                "level": float(lv), "direction": 1}
    if not highs:
        return _absent("no swing highs")
    lv = highs[-1][1]
    return {"present": True, "score": 50.0, "invalidation": None,
            "detail": f"buy-side inducement high {lv:.1f}",
            "level": float(lv), "direction": -1}


def turtle_soup(df: pd.DataFrame, level: float, *,
                direction: int) -> dict:
    """Turtle soup: sweep of a prior high/low + reclaim close back
    inside within 2 bars.  The classic failed-breakout fade."""
    sweep = detect_sweep(df, level, direction=direction)
    if not sweep["present"]:
        return _absent("no sweep for turtle soup")
    return {"present": True, "score": 72.0,
            "invalidation": sweep["invalidation"],
            "detail": "turtle soup: " + sweep["detail"],
            "sweep": sweep}


# ---------------------------------------------------------------- SMT / sessions / volume / news

def smt_divergence(xau: pd.DataFrame, other: pd.DataFrame,
                   *, name: str = "DXY") -> dict:
    """Smart Money Technique: correlated assets diverge at swings.

    XAU makes a lower low while the correlated asset makes a
    higher low (or vice versa) at the same swing — divergence at
    the turning point.  Returns direction implied for XAU.
    """
    if xau is None or other is None or not _frame_ok(xau) \
            or not _frame_ok(other) or len(xau) < 10 \
            or len(other) < 10 or type(name) is not str or not name:
        return _absent("not enough bars for SMT")
    x_clock, x_step = _clock(xau)
    o_clock, _o_step = _clock(other)
    # Divergence is a same-moment read: a stale/future
    # correlated frame diverges from another era (play9b).
    if x_clock is not None and o_clock is not None and \
            abs(int(x_clock[-1]) - int(o_clock[-1])) > \
            max(x_step or 0, 96 * 3600 * 10**9):
        return _absent("SMT frames are not contemporaneous")
    _, x_lows = _swings(xau)
    _, o_lows = _swings(other)
    _, x_highs = _swings(xau)
    _, o_highs = _swings(other)
    if len(x_lows) >= 2 and len(o_lows) >= 2 \
            and x_lows[-1][1] < x_lows[-2][1] \
            and o_lows[-1][1] > o_lows[-2][1]:
        return {"present": True, "score": 65.0,
                "invalidation": None,
                "detail": f"SMT bullish divergence vs {name}: "
                "XAU lower low, other higher low",
                "direction": 1}
    if len(x_highs) >= 2 and len(o_highs) >= 2 \
            and x_highs[-1][1] > x_highs[-2][1] \
            and o_highs[-1][1] < o_highs[-2][1]:
        return {"present": True, "score": 65.0,
                "invalidation": None,
                "detail": f"SMT bearish divergence vs {name}: "
                "XAU higher high, other lower high",
                "direction": -1}
    return _absent(f"no SMT divergence vs {name}")


def session_label(ts) -> dict:
    """Session + killzone for a timestamp (NY time).

    London killzone 02:00-05:00 NY, NY killzone 07:00-10:00 NY,
    silver bullet 10:00 NY, London close 11:00 NY, NY close
    15:00 NY, Asia range overnight.  Uses the reader's session
    clock when available, UTC-hour fallback otherwise.

    Fail-closed (geo5c): only an exact datetime/Timestamp is a
    clock — epoch numbers, bare dates and date strings used to
    coerce into a fabricated session/killzone.  Unknown time is
    session "unknown", not in killzone, named.  Weekend-closed
    bars (Fri 17:00 ET -> Sun 18:00 ET) are never in a killzone:
    the clock maps, but the market is shut.
    """
    from datetime import datetime as _dt
    if not isinstance(ts, _dt) or pd.isna(ts):
        return {"session": "unknown", "killzone": None,
                "in_killzone": False,
                "detail": "session unknown, killzone none "
                          "(unreadable timestamp)"}
    try:
        from ..reader.session_timeframes import session_of
        sess, _ = session_of(pd.Timestamp(ts))
    except Exception:
        sess = "unknown"
    try:
        stamp = pd.Timestamp(ts)
        ny = stamp.tz_convert("America/New_York") \
            if stamp.tzinfo is not None else \
            stamp.tz_localize("UTC").tz_convert("America/New_York")
        hh = (ny.hour + ny.minute / 60.0 + ny.second / 3600.0
              + ny.microsecond / 3.6e9)
    except Exception:
        return {"session": "unknown", "killzone": None,
                "in_killzone": False,
                "detail": "session unknown, killzone none "
                          "(unreadable timestamp)"}
    # Weekend close: Saturday all day, Sunday before the 18:00 ET
    # reopen, Friday from the 17:00 ET close.
    dow = ny.dayofweek  # Mon=0 .. Sun=6
    if dow == 5 or (dow == 6 and hh < 18.0) or (dow == 4 and hh >= 17.0):
        return {"session": sess, "killzone": None,
                "in_killzone": False,
                "detail": f"session {sess}, killzone none "
                          "(weekend closed)"}
    killzone = None
    if 2.0 <= hh < 5.0:
        killzone = "london_killzone"
    elif 10.0 <= hh < 10.5:
        # The 10:00 New York silver-bullet window is after the NY KZ;
        # keep it distinct instead of shadowed by the 07:00-10:00 branch.
        killzone = "silver_bullet"
    elif 7.0 <= hh < 10.0:
        killzone = "ny_killzone"
    elif 11.0 <= hh < 12.0:
        killzone = "london_close"
    elif 15.0 <= hh < 16.0:
        killzone = "ny_close"
    return {"session": sess, "killzone": killzone,
            "in_killzone": killzone is not None,
            "detail": f"session {sess}, killzone {killzone or 'none'}"}


def volume_confirm(df: pd.DataFrame, *, ratio_min: float = 1.5) -> dict:
    """Volume spike on the last bar: tick volume >= ratio x the
    20-bar mean.  Confirmation context, never a gate."""
    if df is None or not _frame_ok(df) \
            or "volume" not in df.columns or len(df) < 21 \
            or _finite_pos(ratio_min) is None:
        return {"present": False, "score": 0.0,
                "detail": "no volume data"}
    v_dtype = df["volume"].dtype
    if not pd.api.types.is_numeric_dtype(v_dtype) \
            or pd.api.types.is_bool_dtype(v_dtype) \
            or pd.api.types.is_complex_dtype(v_dtype):
        return {"present": False, "score": 0.0,
                "detail": "no volume data"}
    v = _arr(df.tail(21), "volume")
    if not np.all(np.isfinite(v)) or np.any(v < 0):
        return {"present": False, "score": 0.0,
                "detail": "corrupt volume data"}
    mean = float(np.mean(v[:-1]))
    if mean <= 0:
        return {"present": False, "score": 0.0,
                "detail": "zero mean volume"}
    ratio = float(v[-1]) / mean
    return {"present": ratio >= ratio_min, "score": 10.0,
            "invalidation": None,
            "detail": f"volume ratio {ratio:.2f} "
            f"({'surge' if ratio >= ratio_min else 'no surge'})",
            "ratio": ratio}


def news_pause(calendar, now) -> dict:
    """High-impact news pause: no NEW entries 15 min before to
    45 min after a high-impact event (management only in the
    window).  Delegates to the existing NewsCalendar — this is
    the pattern-library surface for it.

    Fail-closed (feed4 lane): no calendar, a calendar that
    raises, a garbage verdict, or an UNKNOWN/degraded calendar
    all read paused=True — blindness about prints is never
    read as a quiet tape on a pause surface.  Only a known
    calendar outside its windows reads paused=False."""
    if calendar is None:
        return {"paused": True, "regime": "UNKNOWN",
                "degraded": True,
                "detail": "no news calendar — paused (fail-closed)"}
    try:
        ex = calendar.execution_state(now)
    except Exception as exc:  # noqa: BLE001 — fail closed
        return {"paused": True, "regime": "UNKNOWN",
                "degraded": True,
                "detail": f"news check failed: {exc} "
                          "— paused (fail-closed)"}
    regime = getattr(ex, "regime", None)
    degraded = getattr(ex, "degraded", False) is True
    if getattr(ex, "paused", None) is True \
            and regime in ("HIGH_VOL_NEWS", "EXTREME_NEWS"):
        return {"paused": True, "regime": regime,
                "degraded": degraded,
                "detail": f"news {regime}, paused=True"}
    if getattr(ex, "paused", None) is False \
            and regime == "NORMAL" and not degraded:
        return {"paused": False, "regime": regime,
                "degraded": False,
                "detail": "news NORMAL, paused=False"}
    # UNKNOWN / STALE-degraded / garbage verdict: the calendar
    # cannot prove the tape is quiet, so the pause holds.
    return {"paused": True,
            "regime": regime if isinstance(regime, str)
            else "UNKNOWN",
            "degraded": True,
            "detail": f"news calendar {regime!r} degraded="
                      f"{degraded} — paused (fail-closed)"}
