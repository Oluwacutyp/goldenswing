"""Real-trader backtest: BIAS -> LOCATION -> TRIGGER -> ATR RISK -> SIZING.

Replaces the textbook mtf12 harness logic (next-bar-open chase, fixed
2R floor, fixed 72-bar time stop, 4-condition displacement gate,
amd_phase="unknown", rough sessions).

Real-trader rules, all causal (closed bars only):

- HTF veto, never democracy. Bias != 0 required.
- Sweep of liquidity (Asia high/low, PDH/PDL, range high/low) ->
  displacement -> retracement to FVG/OB -> LIMIT fill AT POI.
  Patient limit, never market-chase. Gap out of POI = SKIP.
  No retracement = NO TRADE.
- Displacement = strong body closing beyond swing + FVG created.
  Confirmation, not a 4-condition textbook gate that kills all trades.
- AMD: Accumulation = range, Manipulation = sweep, Distribution =
  expansion after sweep. Only Manipulation -> Distribution trades.
- Killzones: London 07-10 UTC, NY 12-15 UTC, Asia 00-06 UTC as range.
  No expansion trades in deep Asia unless clear manipulation +
  displacement (which AMD already requires).
- Stop = structural invalidation (sweep extreme + buffer) BUT with
  max-stop gate: stop > 2.5x ATR14 -> REJECT, do not take absurd stops.
- Target = opposing liquidity pool (PDH/PDL, Asia high/low, zone-TF
  swing) with >= 1.5R. If nearest pool gives < 1.5R, SKIP.
- Exit = stop (wins ties), target, opposing structural break,
  emergency time stop only (not primary).
- Risk: $0.12/trade (1% of $12), position = risk / stop_distance.
  Daily loss limit: stop after -2R/day. No compounding.
  Margin: margin_50x reported separately, infeasible if > balance.

$12 honesty: same two ledgers as mtf12 (fractional R + 1-unit
feasible). Margin is NOT folded into feasibility.
"""
from __future__ import annotations

import argparse
import math
import sys
from collections import Counter

import numpy as np
import pandas as pd

from ..live.multitf import (
    PAPER_START_BALANCE_12,
    PRESETS,
    TimeframeConfig,
    atr14,
    check_hard_veto,
    evaluate_bias,
    find_swings,
    get_preset,
)
from .harness import (
    _ascii_float,
    _dir_ok,
    _fin,
    _frame_arrays,
    _friction_ok,
    _int_ok,
    _NoDupAction,
    _plain_dict,
    _plain_items,
    _plain_str,
    _pos,
    _risk_ok,
)
from .mtf12 import (
    _EPS_R,
    MAX_R,
    TF_MINUTES,
    _boundary_fmt,
    _check_subset,
    _closed_pos,
    _frame_duration,
    _secret_shaped,
    _summarize,
    build_tf_frames,
    infer_tf,
    load_ohlc_csv,
    session_of,
)

# patience window for limit revisit, in trigger bars
PATIENCE_BARS = 20
# emergency time stop, by trigger TF (emergency only, not primary)
EMERGENCY_BARS = {"M1": 300, "M5": 200, "M15": 120, "H1": 100, "H4": 60, "D1": 30}
MAX_STOP_ATR = 2.5
MIN_TARGET_R = 1.5
DAILY_LOSS_LIMIT_R = -2.0
WINDOW = 300


# ------------------------------------------------------------------ sessions
def killzone_of(ts: pd.Timestamp) -> str:
    """Real killzone label from UTC hour.  Unreadable stamp reads
    "unknown", never a fabricated session.  Epoch numbers/bools are
    not stamps (0 used to read as 1970 Asia)."""
    # Exact stamps only (geo5c): an epoch number (incl. np.int64),
    # a bare date, or a date string is not a bar timestamp —
    # pd.Timestamp() coerced all three into a fabricated session
    # (0 -> 1970 Asia, "2026-01-05 08:00" -> London KZ).
    from datetime import datetime as _dt
    if not isinstance(ts, _dt):
        return "unknown"
    try:
        ts = pd.Timestamp(ts)
    except (ValueError, TypeError, OverflowError):
        return "unknown"
    if pd.isna(ts):
        return "unknown"
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    h = ts.hour
    if 0 <= h < 6:
        return "Asia"
    if 7 <= h < 10:
        return "London KZ"
    if 12 <= h < 15:
        return "NY KZ"
    return "Off-KZ"


def _utc_index(frame) -> pd.DatetimeIndex | None:
    """Frame clock in UTC, or None when it is not an honest clock
    (non-datetime, NaT, unsorted, duplicated).  Naive stamps are
    read as UTC (repo convention); aware stamps convert — Asia
    pools keyed on local hour were session lookahead/mislabels."""
    if type(frame) is not pd.DataFrame \
            or type(frame.index) is not pd.DatetimeIndex \
            or frame.index.isna().any() \
            or not frame.index.is_monotonic_increasing \
            or frame.index.has_duplicates:
        return None
    idx = frame.index
    return idx.tz_convert("UTC") if idx.tz is not None \
        else idx.tz_localize("UTC")


def _swing_arrays(frame):
    """(high, low) float arrays with corrupt bars masked to NaN, so
    a corrupt extreme can never mint a swing pool/reference."""
    arrs = _frame_arrays(frame)
    if arrs is None:
        return None
    _o, highs, lows, _c, valid = arrs
    return (np.where(valid, highs, np.nan),
            np.where(valid, lows, np.nan))


# ------------------------------------------------------------------ pools
def daily_pools(trigger: pd.DataFrame) -> dict:
    """Per-date PDH/PDL + Asia (00-06 UTC) high/low, from trigger bars.

    PDH/PDL for date D = previous calendar day's high/low (causal).
    Asia high/low here is the FULL 00-06 window of date D — querying
    it before 06:00 on D is lookahead, so the run loop uses
    :func:`causal_asia_arrays` for Asia and this only for PDH/PDL.
    Corrupt bars are absent (an inf high used to become PDH and the
    Asia pool for the next day); a missing/corrupt previous
    calendar day yields no PDH/PDL (never an older day's); a frame
    without a datetime clock has no pools."""
    idx = _utc_index(trigger)
    if idx is None or not len(trigger):
        return {}
    arrs = _frame_arrays(trigger)
    if arrs is None:
        return {}
    _o, highs, lows, _c, valid = arrs
    out: dict = {}
    dates = sorted(set(idx.date))
    # PDH/PDL is the PREVIOUS CALENDAR day only: a missing day
    # (weekend/holiday gap in the frame) or a fully corrupt day
    # means no previous day — carrying an older day's high forward
    # pooled a stale level as if it were yesterday's.
    day_high: dict = {}
    day_low: dict = {}
    for d in dates:
        mask = (idx.date == d) & valid
        if mask.any():
            day_high[d] = float(highs[mask].max())
            day_low[d] = float(lows[mask].min())
    for d in dates:
        mask = (idx.date == d) & valid
        asia_mask = mask & (idx.hour >= 0) & (idx.hour < 6)
        prev = d - pd.Timedelta(days=1)
        out[d] = {
            "pdh": day_high.get(prev),
            "pdl": day_low.get(prev),
            "asia_high": float(highs[asia_mask].max())
            if asia_mask.any() else None,
            "asia_low": float(lows[asia_mask].min())
            if asia_mask.any() else None,
        }
    return out


def causal_asia_arrays(trigger: pd.DataFrame
                       ) -> tuple[list[float | None], list[float | None]]:
    """Rolling Asia (00-06 UTC) high/low using only bars <= i.

    The causal replacement for daily_pools' full-day Asia (which
    leaks future bars when queried intraday — exness12 already ran
    causal; real_trader did not).  Corrupt bars are absent; a frame
    without a datetime clock yields all-None."""
    n = len(trigger) if isinstance(trigger, pd.DataFrame) else 0
    high_out: list[float | None] = [None] * n
    low_out: list[float | None] = [None] * n
    idx = _utc_index(trigger)
    if not n or idx is None:
        return high_out, low_out  # dishonest clock: no causal read
    arrs = _frame_arrays(trigger)
    if arrs is None:
        return high_out, low_out
    _o, highs, lows, _c, valid = arrs
    cur_date = None
    ah: float | None = None
    al: float | None = None
    for pos, ts in enumerate(idx):
        if pd.isna(ts):
            high_out[pos], low_out[pos] = ah, al
            continue
        d = ts.date()
        if d != cur_date:
            cur_date = d
            ah = None
            al = None
        if 0 <= ts.hour < 6 and valid[pos]:
            h, l = float(highs[pos]), float(lows[pos])
            ah = h if ah is None else max(ah, h)
            al = l if al is None else min(al, l)
        high_out[pos] = ah
        low_out[pos] = al
    return high_out, low_out


def find_fvgs(bars: pd.DataFrame) -> list[dict]:
    """FVGs as {direction, top, bottom, index}.

    Bull FVG at i: low[i] > high[i-2], gap = [high[i-2], low[i]].
    Bear FVG at i: high[i] < low[i-2], gap = [high[i], low[i-2]].
    Corrupt bars mint no gap (an inf/-inf extreme used to)."""
    arrs = _frame_arrays(bars)
    if arrs is None:
        return []
    _o, highs, lows, _c, valid = arrs
    out = []
    for i in range(2, len(bars)):
        if not (valid[i] and valid[i - 1] and valid[i - 2]):
            continue
        # Epsilon gaps are float dust, not displacement (bt6a).
        dust = max(1e-7, abs(float(lows[i])) * 1e-10)
        if lows[i] - highs[i - 2] > dust:
            out.append({"direction": 1, "top": float(lows[i]),
                        "bottom": float(highs[i - 2]), "index": i})
        elif lows[i - 2] - highs[i] > dust:
            out.append({"direction": -1, "top": float(lows[i - 2]),
                        "bottom": float(highs[i]), "index": i})
    return out


def detect_sweep(trig_win: pd.DataFrame, pools: list[float],
                 direction: int, atr: float) -> dict | None:
    """Sweep of liquidity in the last 20 trigger bars.

    For a LONG (direction +1): sweep of LOWS = low dips below a pool
    then close recovers above it (bear trap).
    For a SHORT (direction -1): sweep of HIGHS = high spikes above a
    pool then close falls back below it.
    Returns {pool, extreme, bar_pos} of the most recent sweep, or None.
    """
    atr_f = _pos(atr)
    if atr_f is None or not _dir_ok(direction):
        return None  # direction 0 used to read as a short sweep
    buf = 0.05 * atr_f
    arrs = _frame_arrays(trig_win)
    if arrs is None:
        return None
    _o, highs, lows, closes, valid = arrs
    n = len(trig_win)
    start = max(0, n - 20)
    items = _plain_items(pools)
    if items is None:
        return None
    clean_pools = [_pos(x) for x in items]
    if any(p is None for p in clean_pools):
        return None  # corrupt pool voids the map, never dropped
    # epsilon ATR: buffer dust made a 1e-10 dip a "sweep" (bt7b)
    if clean_pools and not _risk_ok(atr_f, max(clean_pools)):
        return None
    best = None
    for k in range(start, n):
        if not valid[k]:
            continue
        for pool in clean_pools:
            if direction == 1:
                if lows[k] < pool - buf and closes[k] > pool:
                    best = {"pool": float(pool), "extreme": float(lows[k]),
                            "bar_pos": int(k)}
            else:
                if highs[k] > pool + buf and closes[k] < pool:
                    best = {"pool": float(pool), "extreme": float(highs[k]),
                            "bar_pos": int(k)}
    return best


def detect_displacement(trig_win: pd.DataFrame, atr: float,
                        direction: int) -> dict | None:
    """Displacement: strong body closing beyond recent swing + FVG.

    Real-trader confirmation, not the 4-condition textbook gate.
    Requires: close beyond the most recent swing on the displacement
    side, body >= 0.5x ATR OR body/range >= 0.5, and an FVG in the
    same direction in the last 3 bars.
    """
    atr = _pos(atr)
    if atr is None or not _dir_ok(direction) \
            or type(trig_win) is not pd.DataFrame \
            or len(trig_win) < 5:
        return None
    arrs = _frame_arrays(trig_win)
    if arrs is None or not arrs[4][-1]:
        return None
    o_arr, h_arr, l_arr, c_arr, _valid = arrs
    if not _risk_ok(atr, float(c_arr[-1])):
        return None  # epsilon ATR makes any body "displacement"
    body = abs(float(c_arr[-1]) - float(o_arr[-1]))
    rng = float(h_arr[-1]) - float(l_arr[-1])
    if rng <= 0:
        return None
    if not (body >= 0.5 * atr or body / rng >= 0.5):
        return None
    # recent swing on the displacement side (from bars[:-1]);
    # corrupt bars masked so they cannot mint the reference swing
    masked = _swing_arrays(trig_win)
    if masked is None:
        return None
    highs, lows = find_swings(masked[0][:-1], masked[1][:-1], 3)
    if direction == 1:
        if not highs:
            return None
        ref_high = highs[-1][1]
        if not (float(c_arr[-1]) > ref_high + 0.05 * atr):
            return None
    else:
        if not lows:
            return None
        ref_low = lows[-1][1]
        if not (float(c_arr[-1]) < ref_low - 0.05 * atr):
            return None
    fvgs = [f for f in find_fvgs(trig_win.tail(4)) if f["direction"] == direction]
    if not fvgs:
        return None
    fvg = fvgs[-1]
    return {"fvg_top": fvg["top"], "fvg_bottom": fvg["bottom"],
            "body": float(body), "range": float(rng)}


def limit_fill_scan(opens, highs, lows, valid, *, start, last,
                    direction, limit, poi_top, poi_bottom):
    """Patient-limit fill scan: (filled_idx|None, gap_skip).

    A fill requires price to REACH the limit price (long: low <=
    limit; short: high >= limit) — mere overlap with the POI band
    booked fills at POI mid that never traded there.  A gap open
    beyond the far band edge skips (no assumed fill, no chase);
    a corrupt bar cannot fill.  Shared with exness12.

    Degenerate geometry refuses as a skip (``(None, True)``): a
    negative start used to wrap to the last bar, an out-of-range
    ``last`` crashed or filled past the data, string arrays and a
    limit outside the POI band filled at invented prices."""
    start_i, last_i = _int_ok(start), _int_ok(last)
    limit_f, top_f, bot_f = _pos(limit), _pos(poi_top), _pos(poi_bottom)

    def _arr(x):
        # masked arrays filled through their hidden values and
        # ndarray subclasses lie on read (bt7b): plain lists /
        # tuples / exact ndarrays only
        if np.ma.isMaskedArray(x):
            raise ValueError("masked array")
        items = _plain_items(x)
        if items is not None:
            return np.asarray(items)
        if type(x) is np.ndarray:
            return x
        raise ValueError("not a plain array")

    try:
        o, h, l, v = _arr(opens), _arr(highs), _arr(lows), _arr(valid)
    except (TypeError, ValueError):
        return None, True
    if start_i is None or last_i is None or not _dir_ok(direction) \
            or limit_f is None or top_f is None or bot_f is None \
            or top_f - bot_f <= max(1e-7, top_f * 1e-10) \
            or not bot_f <= limit_f <= top_f \
            or o.ndim != 1 or h.ndim != 1 or l.ndim != 1 or v.ndim != 1 \
            or not (len(o) == len(h) == len(l) == len(v)) \
            or o.dtype.kind not in "fiu" or h.dtype.kind not in "fiu" \
            or l.dtype.kind not in "fiu" or v.dtype.kind != "b" \
            or not (0 <= start_i <= last_i < len(o)):
        return None, True
    opens = o.astype(float)
    highs = h.astype(float)
    lows = l.astype(float)
    valid = v
    limit, poi_top, poi_bottom = limit_f, top_f, bot_f
    for j in range(start_i, last_i + 1):
        if not valid[j]:
            continue
        # the mask is a claim, not proof: a "valid" bar whose
        # prices are non-finite, non-positive or geometrically
        # impossible (high < low, open outside [low, high]) is
        # corrupt input — refuse the scan, never fill through it
        if not (math.isfinite(opens[j]) and math.isfinite(highs[j])
                and math.isfinite(lows[j]) and opens[j] > 0
                and highs[j] > 0 and lows[j] > 0
                and lows[j] <= opens[j] <= highs[j]):
            return None, True
        if direction == 1 and opens[j] < poi_bottom:
            return None, True
        if direction == -1 and opens[j] > poi_top:
            return None, True
        if direction == 1 and lows[j] <= limit:
            return j, False
        if direction == -1 and highs[j] >= limit:
            return j, False
    return None, False


def _select_target(cands, *, entry, direction, stop_dist):
    """Nearest opposing pool ahead, or None.

    The nearest pool is the cap the trade must clear: if it gives
    < MIN_TARGET_R the setup is SKIPPED — jumping over it to a
    farther pool booked target R through a level price had to
    pass first.  Pools behind entry are not opposing pools."""
    entry_f, stop_f = _pos(entry), _pos(stop_dist)
    items = _plain_items(cands)
    if entry_f is None or stop_f is None or not _dir_ok(direction) \
            or items is None or not _risk_ok(stop_f, entry_f):
        return None
    parsed = [_pos(c) for c in items]
    if any(p is None for p in parsed):
        return None  # corrupt candidate voids the map, never dropped
    ahead = [p for p in parsed
             if _int_ok(direction) * (p - entry_f) > 0]
    if not ahead:
        return None
    nearest = min(ahead, key=lambda p: abs(p - entry_f))
    if _int_ok(direction) * (nearest - entry_f) / stop_f < MIN_TARGET_R:
        return None
    return float(nearest)


def run_real_trader_backtest(df_by_tf: dict[str, pd.DataFrame],
                             preset: TimeframeConfig, *,
                             start_balance: float = PAPER_START_BALANCE_12,
                             cost_per_oz: float = 0.45,
                             risk_pct: float = 0.01,
                             slippage_per_oz: float = 0.0,
                             enable_veto: bool = True) -> dict:
    """Run real-trader logic over the trigger frame.

    ``enable_veto=False`` skips the hard veto (before/after runs).
    The result carries ``veto_blocked`` (setups killed by the hard
    veto) and ``veto_enabled``.  Veto TFs absent from ``df_by_tf``
    are fail-open (no veto), so callers that pass only
    bias/zone/trigger frames still run.
    """
    # Lying dict subclass reads as its underlying storage (bt6a);
    # respelled duplicate keys after plain-str canonicalization
    # are ambiguous and refused.
    if isinstance(df_by_tf, dict):
        plain_frames: dict = {}
        for _k, _v in dict.items(df_by_tf):
            _pk = _plain_str(_k)
            if _pk is None or _pk in plain_frames:
                raise ValueError("df_by_tf keys must be plain TF names")
            plain_frames[_pk] = _v
        df_by_tf = plain_frames
    if not isinstance(df_by_tf, dict) \
            or not isinstance(enable_veto, bool):
        raise ValueError(  # noqa: TRY004 - named refusal contract
            "df_by_tf must be a dict and enable_veto "
            "a bool (\"false\" used to enable the veto)")
    # Snapshot the preset ONCE (bt7b TOCTOU): a flipping
    # property validated as H4 then reported/traded as M1.
    _snap = {k: getattr(preset, k, None) for k in
             ("bias_tf", "zone_tf", "trigger_tf", "swing_n",
              "veto_tf", "veto_tf2")}
    preset = TimeframeConfig(
        _snap["bias_tf"], _snap["zone_tf"], _snap["trigger_tf"],
        swing_n=_snap["swing_n"], veto_tf=_snap["veto_tf"],
        veto_tf2=_snap["veto_tf2"])
    swing_n = _int_ok(preset.swing_n)
    if swing_n is None or swing_n < 1:
        raise ValueError("preset swing_n must be a positive int")
    for _tf in (preset.bias_tf, preset.zone_tf, preset.trigger_tf):
        if type(_tf) is not str or _tf not in TF_MINUTES:
            raise ValueError(f"unknown preset timeframe {_tf!r}")
    for _vtf in (preset.veto_tf, preset.veto_tf2):
        if _vtf is not None and (type(_vtf) is not str
                                 or _vtf not in TF_MINUTES):
            raise ValueError(f"unknown veto timeframe {_vtf!r}")
    missing = [tf for tf in (preset.bias_tf, preset.zone_tf,
                             preset.trigger_tf) if tf not in df_by_tf]
    if missing:
        raise ValueError(f"missing frames for TFs {missing}; call "
                         f"build_tf_frames first")

    def _prep(frame, label):
        # Sort is honest normalization; a duplicated/NaT clock is
        # not — same-timestamp bars are future information twice.
        if type(frame) is not pd.DataFrame \
                or type(frame.index) is not pd.DatetimeIndex \
                or frame.index.isna().any() \
                or frame.index.has_duplicates:
            raise ValueError(f"{label} frame needs a deduplicated "
                             "DatetimeIndex")
        out = frame.sort_index().copy()
        if _frame_arrays(out) is None:
            raise ValueError(f"{label} frame lacks usable OHLC columns")
        out.index = _utc_index(out)
        return out

    trigger = _prep(df_by_tf[preset.trigger_tf], "trigger")
    zone = _prep(df_by_tf[preset.zone_tf], "zone")
    bias_df = _prep(df_by_tf[preset.bias_tf], "bias")
    veto_dfs: dict[str, pd.DataFrame] = {}
    for vtf in (getattr(preset, "veto_tf", None),
                getattr(preset, "veto_tf2", None)):
        if vtf and vtf in df_by_tf:
            veto_dfs[vtf] = _prep(df_by_tf[vtf], f"veto {vtf}")
    n = len(trigger)
    if n < 2:
        raise ValueError("trigger frame too short")
    bal, rp = _pos(start_balance), _pos(risk_pct)
    cost_f, slip_f = _fin(cost_per_oz), _fin(slippage_per_oz)
    if bal is None or rp is None or rp > 1 or cost_f is None \
            or cost_f < 0 or slip_f is None or slip_f < 0:
        raise ValueError(
            "start_balance/risk_pct must be positive (risk_pct <= 1) "
            "and costs finite non-negative")
    risk_money = bal * rp
    if not math.isfinite(risk_money) or risk_money <= 0 \
            or risk_money > 1e12:
        raise ValueError("risk_money must be finite and bounded")
    pools_by_date = daily_pools(trigger)
    asia_high_causal, asia_low_causal = causal_asia_arrays(trigger)
    arrs = _frame_arrays(trigger)
    if arrs is None:
        raise ValueError("trigger frame lacks usable OHLC columns")
    opens, highs, lows, closes, valid = arrs
    times = trigger.index
    trig_dur = _frame_duration(trigger) or pd.Timedelta(
        minutes=TF_MINUTES.get(preset.trigger_tf, 60.0))
    zone_dur, bias_dur = _frame_duration(zone), _frame_duration(bias_df)
    veto_durs = {vtf: _frame_duration(vdf)
                 for vtf, vdf in veto_dfs.items()}
    # HTF freshness + spacing.  Freshness refuses: an HTF clock
    # that does not overlap the trigger window (stale a year back,
    # or wholly in the future) cannot bias these trades — it used
    # to run and trade on ancient structure.  Spacing is surfaced:
    # a frame labelled H1 whose bars are 5 minutes apart is not
    # an H1 bias, but supplied-frame callers (and this module's
    # own suite) feed window frames whose spacing is derived
    # from the data for causality; the mismatch is named in the
    # result instead of silently pretending the label is true.
    htf_spacing_warnings: list[str] = []

    def _check_htf(frame, label, tf_name, dur):
        expected = TF_MINUTES.get(tf_name)
        if expected is not None and dur is not None:
            spacing = dur.total_seconds() / 60.0
            if abs(spacing - expected) > max(1.0, 0.25 * expected):
                htf_spacing_warnings.append(
                    f"{label} frame labelled {tf_name} has "
                    f"{spacing:.1f}min bar spacing")
        if len(frame) and (frame.index[-1] < trigger.index[0]
                           or frame.index[0] > trigger.index[-1]):
            raise ValueError(
                f"{label} frame clock does not overlap the "
                "trigger window (stale/future HTF)")

    _check_htf(trigger, "trigger", preset.trigger_tf, trig_dur)
    _check_htf(bias_df, "bias", preset.bias_tf, bias_dur)
    _check_htf(zone, "zone", preset.zone_tf, zone_dur)
    for vtf, vdf in veto_dfs.items():
        _check_htf(vdf, f"veto {vtf}", vtf, veto_durs.get(vtf))

    trades: list[dict] = []
    blocked_trades: list[dict] = []
    rejects: Counter = Counter()
    veto_blocked_by_direction: Counter = Counter()
    daily_r: dict = {}
    evaluated = 0
    emergency = EMERGENCY_BARS.get(preset.trigger_tf, 120)
    i = 30
    while i <= n - 2:
        t = times[i]
        day = t.date()
        if daily_r.get(day, 0.0) <= DAILY_LOSS_LIMIT_R:
            # daily loss limit hit: skip to next day
            j = i
            while j < n and times[j].date() == day:
                j += 1
            i = max(j, i + 1)
            continue
        decision = t + trig_dur  # signal known at trigger bar close
        zpos = _closed_pos(zone, decision, zone_dur)
        bpos = _closed_pos(bias_df, decision, bias_dur)
        trig_win = trigger.iloc[max(0, i - WINDOW + 1):i + 1]
        zone_win = zone.iloc[max(0, zpos - WINDOW):zpos]
        bias_win = bias_df.iloc[max(0, bpos - WINDOW):bpos]
        evaluated += 1
        # Shadow flag: this iteration was veto-blocked, so the setup
        # below is evaluated as a COUNTERFACTUAL (what the blocked
        # trade would have done, same entry/exit logic) and lands in
        # blocked_trades, never in trades / daily_r.  The main loop
        # advances only i+1 on shadow iterations — a blocked trade
        # never occupies the account.
        shadow_blocked = False

        bias = evaluate_bias(bias_win, swing_n=preset.swing_n)
        if bias == 0:
            rejects["bias_flat"] += 1
            i += 1
            continue
        # HARD VETO: next-higher TF strongly disagreeing with the main
        # bias kills the setup outright.  Flat / agreeing /
        # weak-opposite veto TFs pass.  Missing veto frame = fail-open.
        # A vetoed setup FALLS THROUGH to the same pipeline below in
        # shadow mode, so blocked_trades measures what the veto
        # removed instead of guessing it.
        if enable_veto:
            vetoed = False
            for vtf, vdf in veto_dfs.items():
                vpos = _closed_pos(vdf, decision, veto_durs.get(vtf))
                vwin = vdf.iloc[max(0, vpos - WINDOW):vpos]
                if check_hard_veto(vwin, bias,
                                   swing_n=preset.swing_n)["vetoed"]:
                    vetoed = True
                    break
            if vetoed:
                rejects["hard_veto"] += 1
                veto_blocked_by_direction[
                    "long" if bias == 1 else "short"] += 1
                shadow_blocked = True
        direction = bias  # HTF veto: trigger must equal bias
        atr_t = _pos(atr14(trig_win))
        if atr_t is None:
            rejects["no_atr"] += 1
            i += 1
            continue
        # liquidity pools for sweep: recent swings + Asia + PDH/PDL
        _mh, _ml = _swing_arrays(trig_win) or (None, None)
        th, tl = find_swings(_mh, _ml, preset.swing_n) \
            if _mh is not None else ([], [])
        pool_vals: list[float] = []
        if direction == 1:
            pool_vals += [p for _, p in tl[-3:]]
        else:
            pool_vals += [p for _, p in th[-3:]]
        dp = pools_by_date.get(day, {})
        # previous-day pools + today's Asia SO FAR (causal arrays:
        # daily_pools' Asia is the full 00-06 window — querying it
        # intraday leaked future bars into sweep and target pools)
        if dp.get("pdl") is not None and direction == 1:
            pool_vals.append(dp["pdl"])
        if dp.get("pdh") is not None and direction == -1:
            pool_vals.append(dp["pdh"])
        if asia_low_causal[i] is not None and direction == 1:
            pool_vals.append(asia_low_causal[i])
        if asia_high_causal[i] is not None and direction == -1:
            pool_vals.append(asia_high_causal[i])

        sweep = detect_sweep(trig_win, pool_vals, direction, atr_t)
        if sweep is None:
            rejects["no_sweep"] += 1
            i += 1
            continue
        disp = detect_displacement(trig_win, atr_t, direction)
        if disp is None:
            rejects["no_displacement"] += 1
            i += 1
            continue
        # sweep must precede displacement (sweep bar before last bar)
        if sweep["bar_pos"] >= len(trig_win) - 1:
            # sweep on the trigger bar itself is not manipulation-then-
            # distribution; it is the same bar. Require separation.
            rejects["sweep_displacement_order"] += 1
            i += 1
            continue
        amd_phase = "manipulation_to_distribution"

        # POI = FVG gap from displacement
        poi_top, poi_bottom = disp["fvg_top"], disp["fvg_bottom"]
        if poi_top <= poi_bottom:
            rejects["bad_poi"] += 1
            i += 1
            continue
        poi_mid = 0.5 * (poi_top + poi_bottom)
        kz = killzone_of(t)
        # deep Asia filter: already requires sweep+displacement via AMD,
        # so Asia is allowed only when both are present (they are).
        # No extra block; killzone is reported.

        # ---- patient LIMIT at POI mid: fill only when price
        # actually reaches the limit (band overlap is not a fill) ----
        last_pat = min(i + PATIENCE_BARS, n - 1)
        filled_idx, gap_skip = limit_fill_scan(
            opens, highs, lows, valid, start=i + 1, last=last_pat,
            direction=direction, limit=poi_mid,
            poi_top=poi_top, poi_bottom=poi_bottom)
        j = filled_idx if filled_idx is not None else last_pat
        if gap_skip:
            rejects["gap_out_of_poi"] += 1
            i = i + 1 if shadow_blocked else (j + 1 if j + 1 > i else i + 1)
            continue
        if filled_idx is None:
            rejects["no_retracement"] += 1
            i = i + 1 if shadow_blocked else last_pat + 1
            continue
        entry = float(poi_mid)
        # stop = sweep extreme + buffer (structural invalidation)
        buf = 0.1 * atr_t
        if direction == 1:
            stop = float(sweep["extreme"] - buf)
            if not stop < entry:
                rejects["stop_invalid"] += 1
                i = i + 1 if shadow_blocked else filled_idx + 1
                continue
        else:
            stop = float(sweep["extreme"] + buf)
            if not stop > entry:
                rejects["stop_invalid"] += 1
                i = i + 1 if shadow_blocked else filled_idx + 1
                continue
        stop_dist = abs(entry - stop)
        if stop_dist <= max(1e-7, abs(entry) * 1e-10) \
                or not math.isfinite(risk_money / stop_dist):
            rejects["stop_invalid"] += 1
            i = i + 1 if shadow_blocked else filled_idx + 1
            continue
        if stop_dist > MAX_STOP_ATR * atr_t:
            rejects["stop_too_wide"] += 1
            i = i + 1 if shadow_blocked else filled_idx + 1
            continue
        # ---- target: opposing liquidity pool >= 1.5R ----
        # candidates: PDH/PDL, Asia high/low, zone-TF swings
        cands: list[float] = []
        if direction == 1:
            if dp.get("pdh") is not None:
                cands.append(dp["pdh"])
            if asia_high_causal[i] is not None:
                cands.append(asia_high_causal[i])
            _zh, _zl = _swing_arrays(zone_win) or (None, None)
            zh, _ = find_swings(_zh, _zl, preset.swing_n) \
                if _zh is not None else ([], [])
            cands += [p for _, p in zh if p > entry]
        else:
            if dp.get("pdl") is not None:
                cands.append(dp["pdl"])
            if asia_low_causal[i] is not None:
                cands.append(asia_low_causal[i])
            _zh, _zl = _swing_arrays(zone_win) or (None, None)
            _, zl = find_swings(_zh, _zl, preset.swing_n) \
                if _zh is not None else ([], [])
            cands += [p for _, p in zl if p < entry]
        target = _select_target(cands, entry=entry,
                                direction=direction,
                                stop_dist=stop_dist)
        target_pool = target
        if target is None:
            rejects["target_lt_1p5R"] += 1
            i = i + 1 if shadow_blocked else filled_idx + 1
            continue
        target_r = direction * (target - entry) / stop_dist
        if not _friction_ok(cost_f + slip_f, stop_dist):
            rejects["friction"] += 1
            i = i + 1 if shadow_blocked else filled_idx + 1
            continue
        # Clock/spent geometry between signal and fill: a >4d hole
        # read as adjacent bars, or price already crossing target
        # or stop before the limit filled, spends the setup —
        # booking it later fabricates the trade (bt6a).
        spent = False
        for k in range(i + 1, filled_idx):
            if not valid[k] or (times[k] - times[k - 1]) \
                    > pd.Timedelta(days=4):
                spent = True
                break
            if direction == 1 and (highs[k] >= target
                                   or lows[k] <= stop):
                spent = True
                break
            if direction == -1 and (lows[k] <= target
                                    or highs[k] >= stop):
                spent = True
                break
        if filled_idx > i and (times[filled_idx]
                               - times[filled_idx - 1]) \
                > pd.Timedelta(days=4):
            spent = True
        if spent:
            rejects["spent_before_fill"] += 1
            i = i + 1 if shadow_blocked else filled_idx + 1
            continue

        # ---- exit scan: stop wins ties, then target, then opposing
        # structural break, then emergency time stop ----
        last = min(filled_idx + emergency, n - 1)
        exit_price, exit_idx, reason = float(closes[last]), last, "timeout"
        corrupt_walk = False
        for k in range(filled_idx, last + 1):
            if not valid[k] or (k > filled_idx and (times[k]
                                - times[k - 1])
                                > pd.Timedelta(days=4)):
                corrupt_walk = True
                break
            if direction == 1:
                if lows[k] <= stop:
                    exit_price = stop if opens[k] > stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if k > filled_idx and highs[k] >= target:
                    # fill-bar target excluded: the favourable
                    # extreme may precede the intrabar limit fill
                    exit_price = target if opens[k] < target else opens[k]
                    exit_idx, reason = k, "target"
                    break
                # opposing structural break: close below the most
                # recent higher low (CHoCH against the position)
                if k > filled_idx + 2:
                    w = trigger.iloc[max(0, k - 50):k + 1]
                    _wh, _wl = _swing_arrays(w) or (None, None)
                    _, wl = find_swings(_wh, _wl, 3) \
                        if _wh is not None else ([], [])
                    if len(wl) >= 2 and closes[k] < wl[-1][1] - buf:
                        exit_price = float(closes[k])
                        exit_idx, reason = k, "structure_break"
                        break
            else:
                if highs[k] >= stop:
                    exit_price = stop if opens[k] < stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if k > filled_idx and lows[k] <= target:
                    exit_price = target if opens[k] > target else opens[k]
                    exit_idx, reason = k, "target"
                    break
                if k > filled_idx + 2:
                    w = trigger.iloc[max(0, k - 50):k + 1]
                    _wh, _wl = _swing_arrays(w) or (None, None)
                    wh, _ = find_swings(_wh, _wl, 3) \
                        if _wh is not None else ([], [])
                    if len(wh) >= 2 and closes[k] > wh[-1][1] + buf:
                        exit_price = float(closes[k])
                        exit_idx, reason = k, "structure_break"
                        break
        if corrupt_walk:
            rejects["corrupt_walk"] += 1
            i = i + 1 if shadow_blocked else filled_idx + 1
            continue
        if reason == "timeout" and last < filled_idx + emergency:
            rejects["truncated_horizon"] += 1
            i = i + 1 if shadow_blocked else filled_idx + 1
            continue
        r_gross = direction * (exit_price - entry) / stop_dist
        r_net = r_gross - (cost_f + slip_f) / stop_dist
        if not math.isfinite(r_net):
            rejects["corrupt_walk"] += 1
            i = i + 1 if shadow_blocked else filled_idx + 1
            continue
        feasible = stop_dist <= risk_money
        trade = {
            "signal_index": int(i), "entry_index": int(filled_idx),
            "exit_index": int(exit_idx), "exit_reason": reason,
            "direction": int(direction), "entry": float(entry),
            "stop": float(stop), "target": float(target),
            "target_pool": target_pool, "target_R": float(target_r),
            "exit_price": float(exit_price),
            "r_gross": float(r_gross), "r_net": float(r_net),
            "fractional_units": float(risk_money / stop_dist),
            "oanda_1unit_feasible": bool(feasible),
            "margin_50x": float(entry / 50.0),
            "session": session_of(times[i]),
            "killzone": kz,
            "regime": "trend" if bias != 0 else "range",
            "htf_state": int(bias),
            "amd_phase": amd_phase,
            "hold_bars": int(exit_idx - filled_idx),
            "zone_level": float(poi_mid),
            "trigger": f"sweep_disp_{'bull' if direction == 1 else 'bear'}",
            "poi_top": float(poi_top), "poi_bottom": float(poi_bottom),
            "sweep_pool": float(sweep["pool"]),
            "sweep_extreme": float(sweep["extreme"]),
            "stop_atr": float(stop_dist / atr_t) if atr_t else 0.0,
            "entry_type": "limit_poi",
            "veto_blocked": bool(shadow_blocked),
        }
        if shadow_blocked:
            # Counterfactual only: never touches daily_r / trades.
            blocked_trades.append(trade)
            i = i + 1
            continue
        exit_day = times[exit_idx].date()
        daily_r[exit_day] = daily_r.get(exit_day, 0.0) + r_net
        trades.append(trade)
        i = exit_idx

    feasible = [t for t in trades if t["oanda_1unit_feasible"]]
    by_session = {}
    for key in ("Asia", "London", "Overlap", "NY"):
        by_session[key] = _summarize(
            [t for t in trades if t["session"] == key], risk_money)
    by_killzone = {}
    for key in ("Asia", "London KZ", "NY KZ", "Off-KZ"):
        by_killzone[key] = _summarize(
            [t for t in trades if t["killzone"] == key], risk_money)
    by_regime = {key: _summarize(
        [t for t in trades if t["regime"] == key], risk_money)
        for key in ("trend", "range")}
    by_direction = {
        "long": _summarize([t for t in trades if t["direction"] == 1],
                           risk_money),
        "short": _summarize([t for t in trades if t["direction"] == -1],
                            risk_money),
    }
    by_amd = {key: _summarize(
        [t for t in trades if t["amd_phase"] == key], risk_money)
        for key in ("manipulation_to_distribution",)}
    by_half = {
        "first": _summarize(
            [t for t in trades if t["signal_index"] < n // 2],
            risk_money),
        "second": _summarize(
            [t for t in trades if t["signal_index"] >= n // 2],
            risk_money),
    }
    blocked_by_direction = {
        "long": _summarize(
            [t for t in blocked_trades if t["direction"] == 1], risk_money),
        "short": _summarize(
            [t for t in blocked_trades if t["direction"] == -1], risk_money),
    }
    return {
        "preset": {"bias_tf": preset.bias_tf, "zone_tf": preset.zone_tf,
                   "trigger_tf": preset.trigger_tf,
                   "swing_n": preset.swing_n},
        "engine": "real_trader_v1",
        "start_balance": bal,
        "risk_pct": rp,
        "risk_money": risk_money,
        "cost_per_oz": cost_f,
        "slippage_per_oz": slip_f,
        "n_trigger_bars": n,
        "evaluated_bars": evaluated,
        "rejects": dict(rejects),
        "htf_spacing_warnings": htf_spacing_warnings,
        "veto_blocked": int(rejects.get("hard_veto", 0)),
        "veto_enabled": bool(enable_veto),
        "veto_blocked_by_direction": dict(veto_blocked_by_direction),
        "blocked_trades": blocked_trades,
        "blocked_summary": _summarize(blocked_trades, risk_money),
        "blocked_by_direction": blocked_by_direction,
        "trades": trades,
        "summary": _summarize(trades, risk_money),
        "feasible_1unit": _summarize(feasible, risk_money),
        "by_session": by_session,
        "by_killzone": by_killzone,
        "by_regime": by_regime,
        "by_direction": by_direction,
        "by_half": by_half,
        "by_amd": by_amd,
    }


def _row(label: str, s: dict) -> str:
    pf = "inf" if math.isinf(s["profit_factor"]) else \
        _boundary_fmt(s["profit_factor"], 2)
    return (f"| {label} | {s['total_trades']} | "
            f"{_boundary_fmt(s['win_rate'], 1)} | "
            f"{_boundary_fmt(s['total_R'], 2, True)} | "
            f"{_boundary_fmt(s['avg_R'], 3, True)} | "
            f"{_boundary_fmt(s['max_drawdown_R'], 2)} | {pf} | "
            f"${_boundary_fmt(s['dollar_pnl'], 2, True)} |")


def _report_slice(s) -> dict:
    if not isinstance(s, dict):
        raise ValueError(  # noqa: TRY004 - named refusal
            "report slice must be a dict")
    plain = _plain_dict(s)
    if plain is None or not set(plain) <= {
            "total_trades", "wins", "zero_r", "win_rate", "total_R",
            "avg_R", "max_drawdown_R", "profit_factor",
            "dollar_pnl"}:
        raise ValueError("report slice keys forged")
    s = plain
    out = {}
    for k in ("total_trades", "win_rate", "total_R", "avg_R",
               "max_drawdown_R", "profit_factor", "dollar_pnl"):
        v = dict.get(s, k)
        if k == "profit_factor" and isinstance(v, float) \
                and math.isinf(v) and v > 0:
            out[k] = v
            continue
        f = _fin(v)
        if f is None:
            raise ValueError(f"report slice {k} must be finite")
        out[k] = f
    if out["total_trades"] < 0 or out["total_trades"] % 1:
        raise ValueError("report total_trades must be a count")
    # Impossible arithmetic is a forged report, not a summary
    # (bt7b): win% 999 / non-granular win%, avgR != totalR/n,
    # PF and $ signs disagreeing with total R, negative
    # drawdown, and non-zero totals over zero trades all
    # rendered as glowing markdown on base.
    n = int(out["total_trades"])
    out["total_trades"] = n
    total = out["total_R"]
    dd = out["max_drawdown_R"]
    pf = out["profit_factor"]
    if not 0.0 <= out["win_rate"] <= 100.0 or dd < 0 or pf < 0 \
            or abs(total) > n * MAX_R or abs(out["avg_R"]) > MAX_R \
            or dd > n * MAX_R:
        raise ValueError("report slice ranges are impossible")
    wins_f = out["win_rate"] * n / 100.0
    wins = round(wins_f)
    if abs(wins_f - wins) > 1e-6:
        raise ValueError("report win_rate granularity impossible")
    if "wins" in s:
        w = dict.get(s, "wins")
        if _int_ok(w) is None or _int_ok(w) != wins:
            raise ValueError("report wins disagree with win_rate")
    zero_r = _int_ok(dict.get(s, "zero_r")) \
        if "zero_r" in s else None
    if "zero_r" in s and (zero_r is None
                          or not 0 <= zero_r <= n - wins):
        raise ValueError("report zero_r forged")
    out["wins"] = wins
    if zero_r is not None:
        out["zero_r"] = zero_r
    tol = 1e-6 * max(1.0, abs(total), dd)
    if n == 0:
        if any(out[k] != 0 for k in
               ("win_rate", "total_R", "avg_R", "max_drawdown_R",
                "profit_factor", "dollar_pnl")):
            raise ValueError("zero-trade slice must be all zero")
        return out
    if abs(out["avg_R"] - total / n) \
            > 1e-9 * max(1.0, abs(total)):
        raise ValueError("report avg_R != total_R / trades")
    # PF/drawdown geometry (bt9b): no epsilon band dressing a
    # PF-0 all-win slice, no $1e308 total, no drawdown beyond
    # the gross loss PF/total imply, PF inf only all-win or
    # wins beside accounted zero-R trades.
    if dd < max(0.0, -total) - tol:
        raise ValueError("report drawdown forged")
    if wins == n:
        if not math.isinf(pf) or total <= 0 or dd > tol:
            raise ValueError("report all-win geometry forged")
    elif wins == 0:
        if pf != 0.0 or total > tol or abs(dd + total) > tol:
            raise ValueError("report no-win geometry forged")
    elif math.isinf(pf):
        if total <= wins * _EPS_R or dd > tol \
                or zero_r != n - wins:
            raise ValueError("report PF inf with losses")
    else:
        if pf == 0.0 or (pf < 1.0 and total >= 0) \
                or (pf > 1.0 and total <= 0) \
                or (pf == 1.0 and total != 0):
            raise ValueError("report PF disagrees with total_R")
        neg_cap = n - wins - (zero_r or 0)
        if pf == 1.0:
            if dd > min(wins, neg_cap) * MAX_R + tol:
                raise ValueError("report drawdown forged")
        else:
            gross_loss = abs(total) / abs(pf - 1.0)
            if pf * gross_loss <= wins * _EPS_R \
                    or gross_loss <= _EPS_R \
                    or pf * gross_loss > wins * MAX_R + tol \
                    or gross_loss > neg_cap * MAX_R + tol \
                    or dd > gross_loss + tol \
                    or (neg_cap > 0
                        and dd < gross_loss / neg_cap - tol):
                raise ValueError("report PF/drawdown geometry forged")
    if out["dollar_pnl"] * total < 0 or (
            total == 0 and out["dollar_pnl"] != 0):
        raise ValueError("report $ sign disagrees with total_R")
    return out


def format_report(result: dict) -> str:
    if not isinstance(result, dict):
        raise ValueError(  # noqa: TRY004 - named refusal
            "report result must be a dict")
    result = {(_plain_str(k) or k): v
              for k, v in dict.items(result)}
    preset = dict.get(result, "preset")
    if not isinstance(preset, dict):
        raise ValueError(  # noqa: TRY004 - named refusal
            "report preset must be a dict")
    for _k in ("bias_tf", "zone_tf", "trigger_tf"):
        if _plain_str(dict.get(preset, _k)) not in TF_MINUTES:
            raise ValueError("report preset TFs must be plain names")
    if _int_ok(dict.get(preset, "swing_n")) is None:
        raise ValueError("report preset swing_n must be an int")
    for _k in ("summary", "feasible_1unit", "blocked_summary",
               "blocked_long", "blocked_short"):
        if _k in result:
            result[_k] = _report_slice(result[_k])
    _group_keys = {
        "by_direction": {"long", "short"},
        "by_killzone": {"Asia", "London KZ", "NY KZ", "Off-KZ"},
        "by_session": {"Asia", "London", "Overlap", "NY"},
        "by_regime": {"trend", "range"},
        "by_amd": {"manipulation_to_distribution"},
        "blocked_by_direction": {"long", "short"}}
    for _group, _keys in _group_keys.items():
        grp = dict.get(result, _group)
        if grp is not None:
            plain_grp = _plain_dict(grp)
            if plain_grp is None or set(plain_grp) != _keys:
                raise ValueError(
                    f"report {_group} keys forged")
            result[_group] = {k: _report_slice(v)
                              for k, v in plain_grp.items()}
    for _k in ("n_trigger_bars", "evaluated_bars", "veto_blocked"):
        if _k in result and (_int_ok(result[_k]) is None
                             or _int_ok(result[_k]) < 0):
            raise ValueError(f"report {_k} must be a count")
    for _k in ("start_balance", "risk_pct", "risk_money",
               "cost_per_oz", "slippage_per_oz"):
        if _k in result and _fin(result[_k]) is None:
            raise ValueError(f"report {_k} must be finite")
    for _k in ("summary", "feasible_1unit", "by_direction",
               "by_killzone", "by_session", "by_regime", "by_amd",
               "rejects", "n_trigger_bars", "evaluated_bars",
               "start_balance", "risk_pct", "risk_money",
               "cost_per_oz", "slippage_per_oz"):
        if _k not in result:
            raise ValueError(f"report missing {_k}")
    engine = result.get("engine", "real_trader_v1")
    if not isinstance(engine, str) or not all(
            ch.isalnum() or ch in "_.-" for ch in engine) \
            or not engine or len(engine) > 64 \
            or _secret_shaped(engine):
        raise ValueError("report engine must be a plain name")
    result["engine"] = engine
    if not isinstance(result.get("veto_enabled", True), bool):
        raise ValueError(  # noqa: TRY004 - named refusal
            "report veto_enabled must be a bool")
    if result["evaluated_bars"] > result["n_trigger_bars"]:
        raise ValueError("evaluated bars exceed trigger bars")
    if result["start_balance"] <= 0 \
            or not 0 < result["risk_pct"] <= 1 \
            or result["cost_per_oz"] < 0 \
            or result["slippage_per_oz"] < 0 \
            or abs(result["risk_money"]
                   - result["start_balance"]
                   * result["risk_pct"]) \
            > 1e-9 * max(1.0, abs(result["risk_money"])):
        raise ValueError("report balance/risk arithmetic impossible")
    rejects = result["rejects"]
    if not isinstance(rejects, dict) or any(
            not _plain_str(k) or len(k) > 64
            or _secret_shaped(k) or not all(
                ch.isalnum() or ch in "_.-" for ch in k)
            or _int_ok(v) is None or _int_ok(v) < 0
            for k, v in dict.items(rejects)):
        raise ValueError("report rejects must be plain counts")
    veto_dir = result.get("veto_blocked_by_direction", {})
    if not isinstance(veto_dir, dict) or any(
            k not in ("long", "short")
            or _int_ok(v) is None or _int_ok(v) < 0
            for k, v in dict.items(veto_dir)):
        raise ValueError("report veto directions must be counts")
    # cross-slice coherence: direction/killzone/session/regime/
    # AMD slices partition ALL; feasible is a subset; $ = R*risk
    summary = result["summary"]
    for _group in ("by_direction", "by_killzone", "by_session",
                   "by_regime", "by_amd"):
        grp = result[_group]
        if sum(v["total_trades"] for v in grp.values()) \
                != summary["total_trades"] \
                or sum(v["wins"] for v in grp.values()) \
                != summary["wins"] or abs(
                sum(v["total_R"] for v in grp.values())
                - summary["total_R"]) \
                > 1e-6 * max(1.0, abs(summary["total_R"])) or abs(
                sum(v["dollar_pnl"] for v in grp.values())
                - summary["dollar_pnl"]) \
                > 1e-6 * max(1.0, abs(summary["dollar_pnl"])):
            raise ValueError(
                f"report {_group} does not partition ALL")
    # A feasible subset richer than the book (bt11b): counts,
    # wins, remainder capacity and gross win/loss bounds.
    _check_subset(summary, result["feasible_1unit"], "feasible")
    if "blocked_summary" in result \
            and "blocked_by_direction" in result:
        blocked = result["blocked_summary"]
        grp = result["blocked_by_direction"]
        if sum(v["total_trades"] for v in grp.values()) \
                != blocked["total_trades"] \
                or sum(v["wins"] for v in grp.values()) \
                != blocked["wins"] or abs(
                sum(v["total_R"] for v in grp.values())
                - blocked["total_R"]) \
                > 1e-6 * max(1.0, abs(blocked["total_R"])) or abs(
                sum(v["dollar_pnl"] for v in grp.values())
                - blocked["dollar_pnl"]) \
                > 1e-6 * max(1.0, abs(blocked["dollar_pnl"])):
            raise ValueError("blocked slices do not partition")
    # Veto/count coherence (bt8c): a report claiming 999 vetoed
    # setups beside empty rejects, blocked trades beyond the
    # veto count, or more trades than evaluated bars is forged,
    # however consistent each slice looks alone.
    veto_blocked = _int_ok(result.get("veto_blocked", 0))
    if veto_blocked is None or veto_blocked < 0 \
            or veto_blocked != rejects.get("hard_veto", 0) \
            or sum(veto_dir.values()) != veto_blocked \
            or summary["total_trades"] > result["evaluated_bars"] \
            or ("blocked_summary" in result and result[
                "blocked_summary"]["total_trades"] > veto_blocked):
        raise ValueError("report veto/count arithmetic impossible")
    if "by_half" in result:
        grp = result["by_half"]
        if not isinstance(grp, dict) or set(grp) != {
                "first", "second"}:
            raise ValueError("report by_half must partition ALL")
        halves = {k: _report_slice(v)
                  for k, v in dict.items(grp)}
        if sum(v["total_trades"] for v in halves.values()) \
                != summary["total_trades"] \
                or sum(v["wins"] for v in halves.values()) \
                != summary["wins"] or abs(
                sum(v["total_R"] for v in halves.values())
                - summary["total_R"]) \
                > 1e-6 * max(1.0, abs(summary["total_R"])):
            raise ValueError("report by_half does not partition ALL")
        result["by_half"] = halves
    _all_slices = [summary, result["feasible_1unit"]] + [
        v for _group in ("by_direction", "by_killzone",
                         "by_session", "by_regime", "by_amd",
                         "blocked_by_direction")
        for v in (result.get(_group) or {}).values()]
    if "blocked_summary" in result:
        _all_slices.append(result["blocked_summary"])
    for _slice in _all_slices:
        if abs(_slice["dollar_pnl"]
               - _slice["total_R"] * result["risk_money"]) \
                > 1e-6 * max(1.0, abs(_slice["dollar_pnl"])):
            raise ValueError("report $ != total_R * risk_money")
    p = result["preset"]
    lines = [
        "# GoldenSwing — Real-Trader $12 Backtest",
        "",
        f"**Engine:** {result.get('engine')} | **Preset:** {p['bias_tf']} bias / "
        f"{p['zone_tf']} zones / {p['trigger_tf']} trigger "
        f"(swing_n={p['swing_n']}). Trigger bars: {result['n_trigger_bars']:,}, "
        f"evaluated: {result['evaluated_bars']:,}.",
        "",
        f"**Balance:** ${result['start_balance']:.2f} | "
        f"**Risk:** {result['risk_pct']:.1%} = "
        f"${result['risk_money']:.2f}/trade (fixed, no compounding) | "
        f"**Cost:** ${result['cost_per_oz']:.2f}/oz + "
        f"${result['slippage_per_oz']:.2f} slippage | "
        f"**Daily loss limit:** -2R/day | "
        f"**Max stop:** {MAX_STOP_ATR}x ATR | "
        f"**Min target:** {MIN_TARGET_R}R | "
        f"**Entries:** LIMIT at POI only | "
        f"**Hard veto:** {'ON' if result.get('veto_enabled', True) else 'OFF'}"
        f" — blocked {result.get('veto_blocked', 0)} setups.",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("ALL (fractional-unit R)",
             _report_slice(result.get("summary"))),
        _row("OANDA 1-unit feasible", result["feasible_1unit"]),
        "",
        "## By direction (shorts are NOT hidden)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Long", result["by_direction"]["long"]),
        _row("Short", result["by_direction"]["short"]),
        "",
        "## Blocked trades (what the hard veto removed — counterfactual,",
        "## same entry/exit logic, evaluated independently per setup;",
        "## blocked trades may overlap each other, unlike real trades)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Blocked (would-have-taken)",
             result.get("blocked_summary", _summarize([], 0.12))),
        _row("Blocked long",
             result.get("blocked_by_direction", {}).get(
                 "long", _summarize([], 0.12))),
        _row("Blocked short",
             result.get("blocked_by_direction", {}).get(
                 "short", _summarize([], 0.12))),
        "",
        f"Veto-blocked setups by direction: "
        f"{result.get('veto_blocked_by_direction', {})} "
        f"(setups blocked, incl. ones that later failed sweep/displacement).",
        "",
        "## By killzone (UTC)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for key in ("Asia", "London KZ", "NY KZ", "Off-KZ"):
        lines.append(_row(key, result["by_killzone"][key]))
    lines += [
        "",
        "## By session (UTC, rough)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for key in ("Asia", "London", "Overlap", "NY"):
        lines.append(_row(key, result["by_session"][key]))
    lines += [
        "",
        "## By regime (HTF bias)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Trend", result["by_regime"]["trend"]),
        _row("Range", result["by_regime"]["range"]),
        "",
        "## By AMD phase",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Manipulation->Distribution",
             result["by_amd"]["manipulation_to_distribution"]),
        "",
        "## Rejection reasons (why setups did NOT become trades)",
        "",
    ]
    for reason, cnt in sorted(result["rejects"].items(),
                              key=lambda kv: -kv[1]):
        lines.append(f"- {reason}: {cnt}")
    lines += [
        "",
        "## Honesty notes",
        "",
        "- Fractional-unit R measures STRATEGY quality, not OANDA fills.",
        "- 1-unit feasible = stop distance <= $0.12 risk budget. Margin "
        "is separate: at 50:1, 1 oz at ~$4000 needs ~$80 margin.",
        "- Entries are LIMIT at POI mid. Gap out of POI = skip, no chase.",
        "- AMD is implemented (sweep -> displacement), not 'unknown'.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="GoldenSwing real-trader $12 backtest",
        allow_abbrev=False)
    ap.add_argument("--csv", required=True, action=_NoDupAction,
                    help="base OHLC CSV (ts,open,high,low,close,volume)")
    ap.add_argument("--preset", default="swing",
                    choices=sorted(PRESETS), action=_NoDupAction)
    ap.add_argument("--balance", type=_ascii_float,
                    default=PAPER_START_BALANCE_12,
                    action=_NoDupAction)
    ap.add_argument("--risk-pct", type=_ascii_float, default=0.01,
                    action=_NoDupAction)
    ap.add_argument("--cost-per-oz", type=_ascii_float, default=0.45,
                    action=_NoDupAction)
    ap.add_argument("--slippage-per-oz", type=_ascii_float,
                    default=0.0, action=_NoDupAction)
    ap.add_argument("--no-veto", action=_NoDupAction, nargs=0,
                    const=True, default=False,
                    help="disable the hard veto (before/after comparison)")
    for tf in ("d1", "h4", "m15", "m5", "m1"):
        ap.add_argument(f"--{tf}", default=None,
                        action=_NoDupAction)
    args = ap.parse_args(argv)
    preset = get_preset(args.preset)
    base = load_ohlc_csv(args.csv)
    frames = {infer_tf(base): base}
    for tf, path in (("D1", args.d1), ("H4", args.h4), ("M15", args.m15),
                     ("M5", args.m5), ("M1", args.m1)):
        if path:
            frames[tf] = load_ohlc_csv(path)
    try:
        frames = build_tf_frames(frames, preset)
        result = run_real_trader_backtest(
            frames, preset, start_balance=args.balance,
            cost_per_oz=args.cost_per_oz, risk_pct=args.risk_pct,
            slippage_per_oz=args.slippage_per_oz,
            enable_veto=not args.no_veto)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    print(format_report(result))
    print(f"Frames used: "
          + ", ".join(f"{tf}={len(frames[tf]):,}"
                      for tf in (preset.bias_tf, preset.zone_tf,
                                 preset.trigger_tf)))


if __name__ == "__main__":
    main()
