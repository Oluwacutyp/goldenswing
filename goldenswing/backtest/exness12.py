"""Exness $12 -> $100 TIMING backtest. NOT OANDA. NOT R-grinding.

User correction (2026-10-13): Exness Standard MT5, max leverage 1:2000,
min spread 0.2, commission 0.00 USD per side. Min lot 0.01.

A $12 account for fast growth is NOT about stop-loss / 1% R grinding.
It is about TIMING + leverage: catching sweep -> displacement -> impulse,
riding the move, exiting on reversal / opposing liquidity. Stop is
structural invalidation / margin-call reality, NOT the edge.

Specs (from user + screenshot, account number never recorded):
- Starting balance $12.00
- Fixed size 0.01 lot = 1 oz (1 lot XAUUSD = 100 oz). Lot scaling tested
  separately: 0.02 lot = 2 oz, 0.05 lot = 5 oz.
- Leverage configurable 1:2 (lowest) to unlimited (user-explicit).
  Baseline tested: 1:2000. Margin per trade = notional / leverage.
  At $4000 gold: 1:2000 -> ~$2.00 margin. 1:2 -> ~$2000 margin, so a
  $12 account CANNOT open even 0.01 lot at 1:2 (shown as impossible,
  not viable). Unlimited -> margin ~$0. Free margin = equity - margin.
  CRITICAL: leverage changes MARGIN, not PnL per lot. PnL per 0.01 lot
  stays $1 per $1 gold move at any leverage. Unlimited only increases
  PnL if lot size scales up, which also scales loss per move and
  blow-up speed: $12 adverse at 0.01 = blow, $6 at 0.02 = blow,
  $2.40 at 0.05 = blow (before spread).
- Spread 0.2 interpreted as $0.20 per oz per trade (round-trip cost on
  entry, scales with lot: 0.01 -> $0.20, 0.02 -> $0.40, 0.05 -> $1.00).
  Commission 0.00. Slippage assumption 0.00 (stated, optimistic).
- LIMITATION (not modeled, do not invent a rule): Exness can restrict /
  reduce leverage around news / weekends / high-margin-requirement
  periods. This backtest uses constant leverage per run. Real live
  leverage may drop during those windows, raising margin and
  stop-out risk beyond what is modeled here.
- Stop-out: Exness Standard margin call 60%, stop-out 0% (verified
  against Exness Help Center, Margin call and stop out levels by
  account type, plus multiple secondary sources). Margin level =
  equity / used_margin * 100. Stop-out when equity <= 0.
  Margin call (60%) is a warning only, never closes.
  Negative balance protection restores to $0 (assumed, not relied on
  for PnL beyond flooring at $0).
- No $0.12 / 1% risk, no R-multiples, no daily -2R limit, no max-stop
  gate (wide stops are NOT rejected; margin is the real constraint).
  A trade whose structural stop is wider than margin room will
  stop-out before the structural stop if price goes that far.

Signal logic (reuses real_trader.py helpers, same causal rules):
- HTF veto, never democracy. Bias != 0 required.
- Sweep (Asia/PDH/PDL/range) -> displacement (strong body + FVG) ->
  retracement -> LIMIT fill AT POI mid. Gap out = skip. No retracement
  = no trade. No chasing.
- AMD: only Manipulation -> Distribution.
- Killzones: Asia 00-06, London KZ 07-10, NY KZ 12-15 UTC.
- Target = nearest opposing liquidity pool with move >= MIN_TARGET_MOVE
  ($1.00, see below). If no pool qualifies, skip.
- Exit = stop-out blow-up (equity <= 0) > structural stop > target >
  opposing structure break > emergency time stop only.

MIN_TARGET_MOVE = $1.00: a target closer than $1.00 cannot cover the
$0.20 spread + noise in a timing model. This is a stated assumption,
not market truth. It replaces the old >=1.5R rule (R does not exist
here).

Data: real OANDA spot XAU candles used as proxy for Exness spot.
Basis is immaterial for timing logic (stated). Coarser frames resampled
from finer via build_tf_frames; finer never reconstructed from coarser.

PnL in $: PnL_net = direction * (exit - entry) * 1 oz - spread - commission
- slippage. Balance evolves trade by trade (compounding). One position
at a time. If balance < margin at entry, cannot open -> simulation ends
as "cannot_open" (account too small to open 0.01 lot).

Blow-up: if equity hits <= 0 intra-trade, position closed at stop-out
price, balance = $0.00, simulation stops (reset_on_blowup=False) or
resets to $12 and continues counting blow-ups (reset_on_blowup=True,
for blow-up-rate estimation).
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

from ..live.multitf import PRESETS, TimeframeConfig, atr14, check_hard_veto, evaluate_bias, find_swings, get_preset
from ..live.revival import (VARIANTS as REVIVAL_VARIANTS, body_stop_level, find_breaker, godce_allow, has_bodybreak, has_engulfing, marco_entry, ote_zone, retest_edge_limit)
from .harness import (_NoDupAction, _ascii_float, _dir_ok, _fin,
                      _frame_arrays, _int_ok, _pf_value, _plain_dict,
                      _plain_items, _plain_str, _pos, _vocab_key)
from .mtf12 import (TF_MINUTES, _EPS_R, _check_tf_frame,
                    _check_tz, _closed_pos, _frame_duration,
                    _normalized_reason, _plain_trade, _secret_shaped,
                    _boundary_fmt, _declared_ids, _id_dedupe,
                    _trade_identity,
                    _trade_row_ok, build_tf_frames,
                    infer_tf, load_ohlc_csv, session_of)
from .real_trader import EMERGENCY_BARS, PATIENCE_BARS, causal_asia_arrays, daily_pools, detect_displacement, detect_sweep, killzone_of, limit_fill_scan

# Exness Standard MT5 specs (user screenshot + verified stop-out)
START_BALANCE_12 = 12.00
LOT_OZ = 1.0  # 0.01 lot XAUUSD = 1 oz
LEVERAGE = 2000.0
SPREAD_PER_OZ = 0.20  # 0.2 interpreted as $0.20/oz
COMMISSION_PER_TRADE = 0.00
MARGIN_CALL_LEVEL = 60.0  # % margin level, warning only
STOP_OUT_LEVEL = 0.0  # % margin level, equity <= 0 closes
MIN_TARGET_MOVE = 1.00  # $ minimum impulse to opposing pool
WINDOW = 300


def margin_required(entry: float, lot_oz: float = LOT_OZ, leverage: float = LEVERAGE) -> float:
    """Margin = notional / leverage. Notional = entry * oz.

    Unlimited leverage (inf, or None) -> margin ~$0. 1:2 -> ~$2000 at
    $4000 gold.  Degenerate entry/lot/leverage raises ValueError —
    a negative entry used to report negative margin (free money)."""
    entry_f, lot_f = _pos(entry), _pos(lot_oz)
    if entry_f is None or lot_f is None:
        raise ValueError("entry and lot_oz must be finite positive")
    if leverage is None or (isinstance(leverage, float)
                            and math.isinf(float.__float__(leverage))
                            and float.__float__(leverage) > 0):
        return 0.0
    lev = _pos(leverage)
    if lev is None:
        raise ValueError("leverage must be positive or inf for unlimited")
    out = entry_f * lot_f / lev
    if not math.isfinite(out):
        # Overflow margin (size6a) is unreadable, never inf
        # evidence a caller could read as covered/uncovered.
        raise ValueError("margin requirement overflow")
    return float(out)


def stop_out_price(entry: float, direction: int, balance_before: float, spread: float = SPREAD_PER_OZ, lot_oz: float = LOT_OZ) -> float:
    """Price at which equity hits $0 (stop-out 0%).

    Equity(t) = balance_before + direction*(price-entry)*oz - spread_total,
    where spread_total = spread_per_oz * oz.
    Set = 0 -> price = entry -/+ (balance_before - spread_total) / oz.
    For 1 oz: long stop-out = entry - (balance - spread).
    For 2 oz: long stop-out = entry - (balance - 2*spread)/2.
    Direction must be exactly +/-1 (0/2 used to read as short)."""
    entry_f, lot_f = _pos(entry), _pos(lot_oz)
    bal, spread_f = _fin(balance_before), _fin(spread)
    if entry_f is None or lot_f is None or not _dir_ok(direction) \
            or bal is None or bal < 0 or spread_f is None or spread_f < 0:
        raise ValueError(
            "stop_out_price needs positive entry/lot, direction +/-1, "
            "non-negative balance and spread")
    room = bal - spread_f * lot_f
    out = entry_f - _int_ok(direction) * room / lot_f
    if not math.isfinite(out):
        # Denormal lot divided the room into an infinite price.
        raise ValueError("stop-out price overflow")
    return float(out)


_LEVERAGE_RE = re.compile(
    r"^[0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?$|^\.[0-9]+$")


def parse_leverage(value: str | float) -> float:
    """Parse CLI leverage: 'unlimited' / 'inf' -> inf, else a finite
    float >= 1 in plain ASCII spelling.  Unicode digits,
    underscores, denormals and sub-1 "leverage" are refused,
    never passed through to margin math (bt7a)."""
    if isinstance(value, bool):
        raise ValueError(f"unusable leverage {value!r}")
    if isinstance(value, (int, float)):
        # Stored value only (size6a): leverage stored 2 claiming
        # inf parsed as unlimited — margin $0 on a 1:2 account.
        try:
            lev = float.__float__(value) if isinstance(value, float) \
                else float(int.__int__(value))
        except OverflowError:
            raise ValueError(
                f"unusable leverage {value!r}") from None
        if math.isinf(lev) and lev > 0:
            return lev
    else:
        if type(value) is not str:
            raise ValueError(f"unusable leverage {value!r}")
        text = value.strip().lower()
        if text in ("unlimited", "inf", "infinity",
                    "1:unlimited", "1:inf"):
            return float("inf")
        if ":" in text:  # allow "1:2000" or "2000"
            parts = text.split(":")
            if len(parts) != 2 or parts[0] != "1":
                raise ValueError(f"unusable leverage {value!r}")
            text = parts[1]
        if not _LEVERAGE_RE.match(text):
            raise ValueError(f"unusable leverage {value!r}")
        lev = float(text)
    # "-inf" read as unlimited (margin $0) and "1e400" overflowed
    # to inf: only the named unlimited spellings are unlimited.
    if not math.isfinite(lev) or lev < 1.0:
        raise ValueError(f"leverage must be >= 1, got {value!r}")
    return lev


def leverage_label(leverage: float) -> str:
    if isinstance(leverage, float) \
            and math.isinf(float.__float__(leverage)) \
            and float.__float__(leverage) > 0:
        return "1:Unlimited"
    lev = _pos(leverage)
    if lev is None:
        return "1:unknown"
    # Truthful label: 0.5 is not 1:0 and 1999.6 is not 1:2000.
    return f"1:{lev:.0f}" if lev == int(lev) else f"1:{lev:g}"


def _trade_plain(t) -> dict | None:
    """Stored trade fields, read underlying once: a dict subclass
    whose get() flips signal_index double-counted one trade,
    and a lying trades list yielded rows it does not store."""
    return _plain_trade(t)


def _summarize_dollar(trades: list[dict]) -> dict:
    empty = {"total_trades": 0, "wins": 0, "win_rate": 0.0,
             "total_pnl": 0.0, "avg_pnl": 0.0, "avg_win": 0.0,
             "avg_loss": 0.0, "profit_factor": 0.0,
             "max_drawdown_dollar": 0.0, "moves_caught": 0}
    items = _plain_items(trades)
    if items is None:
        try:
            items = list(trades) if trades is not None else []
        except TypeError:
            items = []
    if not items:
        return dict(empty)
    # Forged rows are unmeasured: |pnl| beyond any $12-book
    # reality overflowed sums to inf, and the same trade listed
    # twice (object or signal identity) counted twice.
    rows, seen_ids = [], set()
    by_key: dict = {}
    by_trade_id: dict = {}
    conflicted: set = set()
    for seq, t in enumerate(items):
        if not isinstance(t, dict) or id(t) in seen_ids:
            continue
        seen_ids.add(id(t))
        plain = _trade_plain(t)
        if plain is None:
            continue
        v = _fin(plain.get("pnl_net"))
        if v is None or abs(v) > 1e12:
            # Unmeasured rows never register dedupe: a junk
            # first copy poisoned the honest trade (bt9b).
            continue
        ident = _trade_identity(plain, v)
        if ident is None:
            continue       # incoherent geometry: unmeasured (bt10b)
        key, order, sig = ident
        if not _trade_row_ok(plain, v, dollar=True):
            # As mtf12: never counts, still conflicts a twin.
            if key in by_key and by_key[key] != sig:
                conflicted.add(key)
            by_key.setdefault(key, sig)
            _id_dedupe(by_trade_id, _declared_ids(plain), key,
                       (sig[0], sig[2]), conflicted)
            continue
        if key in by_key:
            if by_key[key] != sig:
                conflicted.add(key)
            _id_dedupe(by_trade_id, _declared_ids(plain), key,
                       (sig[0], sig[2]), conflicted)
            continue
        by_key[key] = sig
        if _id_dedupe(by_trade_id, _declared_ids(plain), key,
                      (sig[0], sig[2]), conflicted):
            continue       # one declared id, listed twice
        rows.append((key, (order is None, order or 0, seq), plain, v))
    rows = [(order, plain, v) for key, order, plain, v in rows
            if key not in conflicted]
    # Drawdown follows trade chronology, never list order.
    rows.sort(key=lambda row: row[0])
    rows = [(plain, v) for _order, plain, v in rows]
    pnls = [v for _plain, v in rows]
    if not pnls:
        return dict(empty)
    wins = [p for p in pnls if p > _EPS_R]
    losses = [p for p in pnls if p <= _EPS_R]
    neg = [p for p in pnls if p < -_EPS_R]
    if neg:
        pf = math.fsum(wins) / abs(math.fsum(neg))
    elif wins:
        pf = float("inf")
    else:
        pf = 0.0
    # max drawdown on balance curve is computed by caller; here use cumulative PnL curve
    peak, max_dd, cum = 0.0, 0.0, 0.0
    for p in pnls:
        cum += p
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    return {"total_trades": len(pnls), "wins": len(wins),
            "win_rate": 100.0 * len(wins) / len(pnls),
            "total_pnl": float(math.fsum(pnls)),
            "avg_pnl": float(math.fsum(pnls) / len(pnls)),
            "avg_win": float(math.fsum(wins) / len(wins)) if wins else 0.0,
            "avg_loss": float(math.fsum(losses) / len(losses)) if losses else 0.0,
            "profit_factor": float(pf), "max_drawdown_dollar": float(max_dd),
            # A losing "target" exit caught no move (bt11b).
            "moves_caught": int(sum(
                1 for plain, _v in rows
                if _v > _EPS_R
                and _normalized_reason(plain) == "target"))}


def run_exness_backtest(df_by_tf: dict[str, pd.DataFrame], preset: TimeframeConfig, *,
                        start_balance: float = START_BALANCE_12,
                        leverage: float = LEVERAGE,
                        spread_per_oz: float = SPREAD_PER_OZ,
                        commission_per_trade: float = COMMISSION_PER_TRADE,
                        slippage_per_oz: float = 0.0,
                        lot_oz: float = LOT_OZ,
                        reset_on_blowup: bool = False,
                        enable_veto: bool = True,
                        variant: str = "base",
                        godce_filter: bool = False) -> dict:
    """Run Exness timing logic over the trigger frame. One position at a time.

    ``enable_veto=False`` skips the hard veto (before/after runs).
    The result carries ``veto_blocked`` and ``veto_enabled``.
    Veto TFs absent from ``df_by_tf`` are fail-open (no veto).

    ``variant`` selects a revived strategy variant (see
    ``goldenswing/live/revival.py``): base | ote | engulf | retest |
    breaker_t3 | marco | body_stop | bodybreak. All variants keep
    hard veto + Exness timing + LIMIT discipline except ``marco``,
    which deliberately skips the confirmation wait (that IS the
    experiment, flagged high-risk). ``godce_filter=True`` adds the
    GODCE regime filter (filter only, never an entry).
    """
    if type(variant) is not str or variant not in REVIVAL_VARIANTS:
        raise ValueError(f"unknown variant {variant!r}; expected one of {REVIVAL_VARIANTS}")
    for label, flag in (("enable_veto", enable_veto),
                        ("reset_on_blowup", reset_on_blowup),
                        ("godce_filter", godce_filter)):
        if not isinstance(flag, bool):
            raise ValueError(f"{label} must be a bool")  # noqa: TRY004
    if not isinstance(df_by_tf, dict):
        raise ValueError("frames must be a dict of TF frames")  # noqa: TRY004
    # Plain underlying snapshot: a lying mapping, or a respelled
    # duplicate TF key beside the honest one, is forged input.
    plain_frames = _plain_dict(df_by_tf)
    if plain_frames is None or any(
            # Vocab-vs-vocab: the leet-folding _vocab_key maps
            # "H1" to "hl", so upper() never matched TF_MINUTES
            # and a respelled duplicate TF key rode in (bt9b).
            _vocab_key(k) in {_vocab_key(tf) for tf in TF_MINUTES}
            and k not in TF_MINUTES
            for k in plain_frames):
        raise ValueError("frames must be keyed by exact timeframe names")
    df_by_tf = plain_frames
    # Preset fields read ONCE: a flipping trigger_tf property
    # relabelled the bias frame as the trigger tape (bt7a).
    bias_tf = _plain_str(getattr(preset, "bias_tf", None))
    zone_tf = _plain_str(getattr(preset, "zone_tf", None))
    trigger_tf = _plain_str(getattr(preset, "trigger_tf", None))
    veto_raw = [getattr(preset, a, None)
                for a in ("veto_tf", "veto_tf2")]
    veto_tfs = [_plain_str(v) if v is not None else None
                for v in veto_raw]
    swing_n = _int_ok(getattr(preset, "swing_n", None))
    needed = [bias_tf, zone_tf, trigger_tf]
    if any(tf not in TF_MINUTES for tf in needed) \
            or any(tf is not None and tf not in TF_MINUTES
                   for tf in veto_tfs) \
            or swing_n is None or swing_n < 1:
        raise ValueError("preset names an unknown timeframe/swing_n")
    missing = [tf for tf in needed if tf not in df_by_tf]
    if missing:
        raise ValueError(f"missing frames for TFs {missing}; call build_tf_frames first")
    # Spacing/geometry/tz validated against the TF labels (mtf12
    # parity): a 15-minute tape labelled D1 bias, or an inf bias
    # bar, traded as HTF context — future/mislabelled clocks.
    for tf in dict.fromkeys(needed):
        _check_tf_frame(tf, df_by_tf[tf])
    trigger = df_by_tf[trigger_tf].sort_index()
    zone = df_by_tf[zone_tf].sort_index()
    bias_df = df_by_tf[bias_tf].sort_index()
    veto_dfs: dict[str, pd.DataFrame] = {}
    for vtf in veto_tfs:
        if vtf and vtf in df_by_tf:
            _check_tf_frame(vtf, df_by_tf[vtf])
            veto_dfs[vtf] = df_by_tf[vtf].sort_index()
    _check_tz({trigger_tf: trigger, zone_tf: zone,
               bias_tf: bias_df, **veto_dfs})
    # Veto without a (judgeable) frame is OFF, never labelled ON.
    veto_min = max(15, 2 * swing_n + 5)
    veto_available = any(tf is not None for tf in veto_tfs) and all(
        tf is None or (tf in veto_dfs
                       and len(veto_dfs[tf]) >= veto_min)
        for tf in veto_tfs)
    veto_on = enable_veto and veto_available
    n = len(trigger)
    if n < 32:
        # Warmup is 30 bars and entry needs bar i+1: shorter
        # evaluates nothing and must not report a book.
        raise ValueError("trigger frame too short to evaluate")
    bal = _pos(start_balance)
    spread_f, comm_f = _fin(spread_per_oz), _fin(commission_per_trade)
    slip_f, lot_f = _fin(slippage_per_oz), _pos(lot_oz)
    if leverage is None:
        leverage = float("inf")   # documented unlimited; the
        # result/trade float(leverage) used to crash on None
    elif isinstance(leverage, float) \
            and math.isinf(float.__float__(leverage)) \
            and float.__float__(leverage) > 0:
        leverage = float("inf")
    else:
        leverage = _pos(leverage)
    if bal is None or spread_f is None or spread_f < 0 \
            or comm_f is None or comm_f < 0 or slip_f is None \
            or slip_f < 0 or lot_f is None or leverage is None \
            or not isinstance(trigger.index, pd.DatetimeIndex):
        raise ValueError(
            "start_balance/lot_oz positive, costs finite non-negative, "
            "leverage positive or unlimited, trigger on a datetime clock")
    # Plain numeric locals from here on: the original arguments
    # are never re-read inside the walk.
    start_balance = bal
    spread_per_oz, commission_per_trade = spread_f, comm_f
    slippage_per_oz, lot_oz = slip_f, lot_f
    pools_by_date = daily_pools(trigger)
    # CAUSAL Asia pools: daily_pools() computes Asia high/low from the FULL
    # day, including bars after t (lookahead). For Exness we must use only
    # Asia bars with index <= i. PDH/PDL from pools_by_date are previous-day
    # only, so they are causal.
    arrs = _frame_arrays(trigger)
    if arrs is None:
        raise ValueError("trigger frame lacks usable OHLC columns")
    opens, highs, lows, closes, valid = arrs
    times = trigger.index
    asia_high_causal, asia_low_causal = causal_asia_arrays(trigger)
    trig_dur = _frame_duration(trigger) or pd.Timedelta(
        minutes=TF_MINUTES.get(trigger_tf, 60.0))
    zone_dur, bias_dur = _frame_duration(zone), _frame_duration(bias_df)
    veto_durs = {vtf: _frame_duration(vdf)
                 for vtf, vdf in veto_dfs.items()}

    balance = bal
    equity_curve = [bal]
    peak_balance = bal
    max_dd_dollar = 0.0
    trades: list[dict] = []
    blocked_trades: list[dict] = []
    rejects: Counter = Counter()
    veto_blocked_by_direction: Counter = Counter()
    blocked_blowups = 0
    evaluated = 0
    blowups = 0
    cannot_open = False
    emergency = EMERGENCY_BARS.get(trigger_tf, 120)
    i = 30
    while i <= n - 2:
        t = times[i]
        day = t.date()
        decision = t + trig_dur  # signal known at trigger bar close
        zpos = _closed_pos(zone, decision, zone_dur)
        bpos = _closed_pos(bias_df, decision, bias_dur)
        trig_win = trigger.iloc[max(0, i - WINDOW + 1):i + 1]
        zone_win = zone.iloc[max(0, zpos - WINDOW):zpos]
        bias_win = bias_df.iloc[max(0, bpos - WINDOW):bpos]
        evaluated += 1
        # Shadow flag: veto-blocked setup evaluated as a COUNTERFACTUAL
        # (what the blocked trade would have done, same entry/exit
        # logic) into blocked_trades.  It never touches balance,
        # equity_curve, or blowups, and the main loop advances i+1.
        shadow_blocked = False
        bias = evaluate_bias(bias_win, swing_n=swing_n)
        if bias == 0:
            rejects["bias_flat"] += 1
            i += 1
            continue
        # HARD VETO: next-higher TF strongly disagreeing with the main
        # bias kills the setup outright.  A vetoed setup FALLS THROUGH
        # to the same pipeline below in shadow mode, so blocked_trades
        # measures what the veto removed instead of guessing it.
        if veto_on:
            vetoed = False
            for vtf, vdf in veto_dfs.items():
                vpos = _closed_pos(vdf, decision, veto_durs.get(vtf))
                vwin = vdf.iloc[max(0, vpos - WINDOW):vpos]
                if check_hard_veto(vwin, bias,
                                   swing_n=swing_n)["vetoed"]:
                    vetoed = True
                    break
            if vetoed:
                rejects["hard_veto"] += 1
                veto_blocked_by_direction[
                    "long" if bias == 1 else "short"] += 1
                shadow_blocked = True
        direction = bias
        atr_t = _pos(atr14(trig_win))
        if atr_t is None:
            rejects["no_atr"] += 1
            i += 1
            continue
        th, tl = find_swings(trig_win["high"].to_numpy(), trig_win["low"].to_numpy(), swing_n)
        pool_vals: list[float] = []
        if direction == 1:
            pool_vals += [p for _, p in tl[-3:]]
        else:
            pool_vals += [p for _, p in th[-3:]]
        dp = pools_by_date.get(day, {})
        if dp.get("pdl") is not None and direction == 1:
            pool_vals.append(dp["pdl"])
        if dp.get("pdh") is not None and direction == -1:
            pool_vals.append(dp["pdh"])
        # Causal Asia only (bars <= i). pools_by_date Asia is full-day lookahead, never use it.
        if asia_low_causal[i] is not None and direction == 1:
            pool_vals.append(asia_low_causal[i])
        if asia_high_causal[i] is not None and direction == -1:
            pool_vals.append(asia_high_causal[i])
        # GODCE regime filter (filter only, never an entry). Blocks
        # counter-regime MOM trades; every other mode allows both sides.
        if godce_filter:
            allowed, _mode_name = godce_allow(direction, bias_win)
            if not allowed:
                rejects["godce_regime_block"] += 1
                i += 1
                continue
        sweep = detect_sweep(trig_win, pool_vals, direction, atr_t)
        if sweep is None:
            rejects["no_sweep"] += 1
            i += 1
            continue
        # Absolute trigger-frame index of the sweep bar (trig_win ends
        # at i, so window start = i - len + 1).
        _win_start = i - len(trig_win) + 1
        sweep_abs = _win_start + int(sweep["bar_pos"])
        # Variant dispatch. marco skips displacement entirely (enter at
        # next-bar open after the sweep). bodybreak replaces
        # displacement with a close-through of the sweep candle's body.
        # Every other variant keeps sweep -> displacement.
        disp = None
        entry_override = None
        stop_override = None
        stop_mode = "sweep"
        prefilled = False
        filled_idx = None
        if variant == "marco":
            if i + 1 > n - 1:
                rejects["no_next_bar"] += 1
                i += 1
                continue
            entry_override, stop_override = marco_entry(
                float(opens[i + 1]), float(sweep["extreme"]), direction,
                float(atr_t))
            stop_mode = "marco"
            prefilled = True
            filled_idx = i + 1
            # POI band for bookkeeping: sweep extreme <-> entry.
            poi_top = max(entry_override, float(sweep["extreme"]))
            poi_bottom = min(entry_override, float(sweep["extreme"]))
            amd_phase = "manipulation_to_distribution"
            poi_mid = 0.5 * (poi_top + poi_bottom)
            kz = killzone_of(t)
            gap_skip = False
            last_pat = filled_idx
        elif variant == "bodybreak":
            # Absolute indices throughout: opens/closes are the full
            # frame, so the scan window is (sweep_abs, i], never the
            # window-relative bar_pos (that read bars far in the past).
            if not has_bodybreak(opens, closes, sweep_abs,
                                 sweep_abs, i, direction):
                rejects["no_bodybreak"] += 1
                i += 1
                continue
            # POI: displacement FVG when one exists, else the sweep
            # candle's body band (LIMIT still at a real zone, never
            # mid-air).
            disp = detect_displacement(trig_win, atr_t, direction)
            if disp is not None:
                poi_top, poi_bottom = disp["fvg_top"], disp["fvg_bottom"]
            else:
                poi_top = max(float(opens[sweep_abs]),
                              float(closes[sweep_abs]))
                poi_bottom = min(float(opens[sweep_abs]),
                                 float(closes[sweep_abs]))
            if poi_top <= poi_bottom:
                rejects["bad_poi"] += 1
                i += 1
                continue
            amd_phase = "manipulation_to_distribution"
            poi_mid = 0.5 * (poi_top + poi_bottom)
            kz = killzone_of(t)
            last_pat = min(i + PATIENCE_BARS, n - 1)
            filled_idx, gap_skip = limit_fill_scan(
                opens, highs, lows, valid, start=i + 1,
                last=last_pat, direction=direction, limit=poi_mid,
                poi_top=poi_top, poi_bottom=poi_bottom)
            j = filled_idx if filled_idx is not None else last_pat
        else:
            disp = detect_displacement(trig_win, atr_t, direction)
            if disp is None:
                rejects["no_displacement"] += 1
                i += 1
                continue
            if sweep["bar_pos"] >= len(trig_win) - 1:
                rejects["sweep_displacement_order"] += 1
                i += 1
                continue
            if variant == "engulf":
                _tw = trig_win
                if not has_engulfing(
                        _tw["open"].to_numpy(dtype=float),
                        _tw["high"].to_numpy(dtype=float),
                        _tw["low"].to_numpy(dtype=float),
                        _tw["close"].to_numpy(dtype=float),
                        len(_tw) - 1, direction):
                    rejects["no_engulf"] += 1
                    i += 1
                    continue
            amd_phase = "manipulation_to_distribution"
            poi_top, poi_bottom = disp["fvg_top"], disp["fvg_bottom"]
            if variant == "ote":
                # OTE zone: 62-79% retracement of the sweep->disp leg.
                # Leg extreme in the trade direction over bars
                # [sweep_pos, end of window].
                _seg_h = trig_win["high"].to_numpy(dtype=float)[int(sweep["bar_pos"]):]
                _seg_l = trig_win["low"].to_numpy(dtype=float)[int(sweep["bar_pos"]):]
                disp_extreme = (float(_seg_h.max()) if direction == 1
                                else float(_seg_l.min()))
                poi_bottom, poi_top, _ote_limit = ote_zone(
                    float(sweep["extreme"]), disp_extreme, direction)
                entry_override = float(_ote_limit)
            if poi_top <= poi_bottom:
                rejects["bad_poi"] += 1
                i += 1
                continue
            poi_mid = 0.5 * (poi_top + poi_bottom)
            kz = killzone_of(t)
            if variant == "breaker_t3":
                # Placement T3: touch then close-through against the
                # thesis within the patience window. Trade the breaker.
                _last_pat = min(i + PATIENCE_BARS, n - 1)
                brk = find_breaker(opens, highs, lows, closes, i,
                                   _last_pat, float(poi_top),
                                   float(poi_bottom), direction)
                if brk is None:
                    rejects["no_breaker"] += 1
                    i += 1
                    continue
                # Veto re-check against the BREAKER direction (breaker
                # is counter-bias by construction; it must not fight
                # the veto TF). Missing veto TF = fail-open.
                if veto_on:
                    _brk_vetoed = False
                    for _vtf, _vdf in veto_dfs.items():
                        _vpos = _closed_pos(
                            _vdf,
                            times[brk["violation_idx"]] + trig_dur,
                            veto_durs.get(_vtf))
                        _vwin = _vdf.iloc[max(0, _vpos - WINDOW):_vpos]
                        if check_hard_veto(
                                _vwin, int(brk["direction"]),
                                swing_n=swing_n)["vetoed"]:
                            _brk_vetoed = True
                            break
                    if _brk_vetoed:
                        rejects["breaker_veto"] += 1
                        i += 1
                        continue
                direction = int(brk["direction"])
                entry_override = float(brk["entry"])
                filled_idx = int(brk["violation_idx"])
                prefilled = True
                # Breaker stop: far edge of the consumed zone + buffer.
                # Long breaker: stop below the zone bottom.
                # Short breaker: stop above the zone top.
                stop_override = (float(poi_bottom) - 0.1 * atr_t
                                 if direction == 1 else
                                 float(poi_top) + 0.1 * atr_t)
                stop_mode = "breaker"
                gap_skip = False
                last_pat = filled_idx
            else:
                # patient LIMIT at the variant's limit price:
                # fill only when price reaches it (band overlap
                # booked fills at mid that never traded there;
                # the old OTE post-check also killed the trade
                # instead of letting patience continue)
                if variant == "ote" and entry_override is not None:
                    _limit = float(entry_override)
                elif variant == "retest":
                    _limit = float(retest_edge_limit(
                        float(poi_top), float(poi_bottom),
                        direction)[0])
                else:
                    _limit = float(poi_mid)
                last_pat = min(i + PATIENCE_BARS, n - 1)
                filled_idx, gap_skip = limit_fill_scan(
                    opens, highs, lows, valid, start=i + 1,
                    last=last_pat, direction=direction,
                    limit=_limit, poi_top=poi_top,
                    poi_bottom=poi_bottom)
                j = filled_idx if filled_idx is not None else last_pat
        if gap_skip:
            rejects["gap_out_of_poi"] += 1
            i = i + 1 if shadow_blocked else (j + 1 if j + 1 > i else i + 1)
            continue
        if filled_idx is None:
            rejects["no_retracement"] += 1
            i = i + 1 if shadow_blocked else last_pat + 1
            continue
        # Retest variant: LIMIT at the near edge (not mid). The fill
        # scan already proved the edge was touched (band touch from
        # the retracement side reaches the near edge).
        if variant == "retest" and not prefilled:
            entry_override, _retest_far = retest_edge_limit(
                float(poi_top), float(poi_bottom), direction)
            entry_override = float(entry_override)
        entry = float(entry_override) if entry_override is not None else float(poi_mid)
        # margin check at entry: need balance >= margin to open 0.01 lot.
        # Shadow trades never open: insufficient margin is just a
        # shadow reject, never cannot_open / break.
        marg = margin_required(entry, lot_oz=lot_oz, leverage=leverage)
        if balance < marg:
            rejects["insufficient_margin"] += 1
            if shadow_blocked:
                i += 1
                continue
            cannot_open = True
            break
        if balance <= (spread_per_oz * lot_oz + commission_per_trade
                       + slippage_per_oz * lot_oz):
            rejects["insufficient_for_spread"] += 1
            if shadow_blocked:
                i += 1
                continue
            cannot_open = True
            break
        # structural stop (invalidation, NOT a rejection gate)
        buf = 0.1 * atr_t
        if stop_override is not None:
            # marco (level + 0.25 ATR) / breaker (far edge + 0.1 ATR)
            # already carry their buffer; do not add buf again.
            stop = float(stop_override)
            if direction == 1 and not stop < entry:
                rejects["stop_invalid"] += 1
                i = i + 1 if shadow_blocked else filled_idx + 1
                continue
            if direction == -1 and not stop > entry:
                rejects["stop_invalid"] += 1
                i = i + 1 if shadow_blocked else filled_idx + 1
                continue
        elif variant == "body_stop":
            # Body-anchored stop (original body_stop.py): sweep-candle
            # body extreme +/- 0.15 ATR. No extra buffer on top.
            stop = float(body_stop_level(opens, closes, sweep_abs,
                                         direction, float(atr_t)))
            if direction == 1 and not stop < entry:
                rejects["stop_invalid"] += 1
                i = i + 1 if shadow_blocked else filled_idx + 1
                continue
            if direction == -1 and not stop > entry:
                rejects["stop_invalid"] += 1
                i = i + 1 if shadow_blocked else filled_idx + 1
                continue
        elif variant == "retest":
            # Retest stop: far edge of the zone + buffer.
            _, _far = retest_edge_limit(float(poi_top), float(poi_bottom),
                                        direction)
            stop = float(_far - buf) if direction == 1 else float(_far + buf)
            if direction == 1 and not stop < entry:
                rejects["stop_invalid"] += 1
                i = i + 1 if shadow_blocked else filled_idx + 1
                continue
            if direction == -1 and not stop > entry:
                rejects["stop_invalid"] += 1
                i = i + 1 if shadow_blocked else filled_idx + 1
                continue
        elif direction == 1:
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
        # target: nearest opposing pool with move >= MIN_TARGET_MOVE
        cands: list[float] = []
        if direction == 1:
            if dp.get("pdh") is not None:
                cands.append(dp["pdh"])
            if asia_high_causal[i] is not None:
                cands.append(asia_high_causal[i])
            zh, _ = find_swings(zone_win["high"].to_numpy(), zone_win["low"].to_numpy(), swing_n)
            cands += [p for _, p in zh if p > entry]
        else:
            if dp.get("pdl") is not None:
                cands.append(dp["pdl"])
            if asia_low_causal[i] is not None:
                cands.append(asia_low_causal[i])
            _, zl = find_swings(zone_win["high"].to_numpy(), zone_win["low"].to_numpy(), swing_n)
            cands += [p for _, p in zl if p < entry]
        target = None
        target_pool = None
        for pool in sorted(cands, key=lambda p: abs(p - entry)):
            move = direction * (pool - entry)
            if move >= MIN_TARGET_MOVE:
                target, target_pool = float(pool), float(pool)
                break
        if target is None:
            rejects["target_too_small"] += 1
            i = i + 1 if shadow_blocked else filled_idx + 1
            continue
        target_move = direction * (target - entry)
        # Clock/spent geometry between signal and fill (bt8c,
        # real_trader bt6a parity): a >4d hole read as adjacent
        # bars, or price already crossing target/stop before the
        # limit filled, spends the setup — booking it later
        # fabricates the trade outcome.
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
        balance_before = float(balance)
        spread_total = float(spread_per_oz * lot_oz)
        so_price = stop_out_price(entry, direction, balance_before, spread=spread_per_oz, lot_oz=lot_oz)
        margin_level_entry = (balance_before / marg * 100.0) if marg > 0 else float("inf")
        # exit scan: MUST start at filled_idx+1, NOT filled_idx.
        # Fill is intra-bar at POI mid. Using the fill bar's own high/low
        # for exit assumes you can enter AND exit in the same bar, which
        # is lookahead (72/93 trades exited on hold_bars==0 before fix,
        # inflating win rate to ~84%). Exit only on bars AFTER entry.
        last = min(filled_idx + emergency, n - 1)
        exit_price, exit_idx, reason = float(closes[last]), last, "timeout"
        is_blowup = False
        min_equity = float(balance_before)
        max_adverse = 0.0
        # If fill is on the last bar, no exit bar exists: exit at close (timeout).
        _exit_start = filled_idx + 1 if filled_idx + 1 <= last else filled_idx
        corrupt_walk = False
        for k in range(_exit_start, last + 1):
            if not valid[k] or (k > filled_idx and (times[k]
                                - times[k - 1])
                                > pd.Timedelta(days=4)):
                corrupt_walk = True  # outcome unmeasured, never booked
                break
            # track min equity / max adverse for this trade
            if direction == 1:
                adverse = entry - float(lows[k])
                eq_low = balance_before + (float(lows[k]) - entry) * lot_oz - spread_total
            else:
                adverse = float(highs[k]) - entry
                eq_low = balance_before + (entry - float(highs[k])) * lot_oz - spread_total
            max_adverse = max(max_adverse, float(adverse))
            min_equity = min(min_equity, float(eq_low))
            if direction == 1:
                # stop-out first (conservative: worst case wins)
                if lows[k] <= so_price:
                    exit_price = so_price if opens[k] > so_price else float(opens[k])
                    exit_idx, reason, is_blowup = k, "stop_out_blowup", True
                    break
                if lows[k] <= stop:
                    exit_price = stop if opens[k] > stop else float(opens[k])
                    exit_idx, reason = k, "stop"
                    break
                if highs[k] >= target:
                    exit_price = target if opens[k] < target else float(opens[k])
                    exit_idx, reason = k, "target"
                    break
                if k > filled_idx + 2:
                    w = trigger.iloc[max(0, k - 50):k + 1]
                    _, wl = find_swings(w["high"].to_numpy(), w["low"].to_numpy(), 3)
                    if len(wl) >= 2 and closes[k] < wl[-1][1] - buf:
                        exit_price = float(closes[k])
                        exit_idx, reason = k, "structure_break"
                        break
            else:
                if highs[k] >= so_price:
                    exit_price = so_price if opens[k] < so_price else float(opens[k])
                    exit_idx, reason, is_blowup = k, "stop_out_blowup", True
                    break
                if highs[k] >= stop:
                    exit_price = stop if opens[k] < stop else float(opens[k])
                    exit_idx, reason = k, "stop"
                    break
                if lows[k] <= target:
                    exit_price = target if opens[k] > target else float(opens[k])
                    exit_idx, reason = k, "target"
                    break
                if k > filled_idx + 2:
                    w = trigger.iloc[max(0, k - 50):k + 1]
                    wh, _ = find_swings(w["high"].to_numpy(), w["low"].to_numpy(), 3)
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
        move = direction * (exit_price - entry) * lot_oz
        # Spread scales with lot (per-oz). Commission is flat per trade (0.00 here).
        pnl_net = float(move - spread_total - commission_per_trade - slippage_per_oz * lot_oz)
        if is_blowup:
            # Exness negative balance protection floors at $0
            balance_after = 0.0
            pnl_net = float(-balance_before)  # lose everything, not more
            if shadow_blocked:
                blocked_blowups += 1
            else:
                blowups += 1
        else:
            balance_after = float(balance_before + pnl_net)
            # floor at 0 (negative balance protection)
            if balance_after < 0:
                balance_after = 0.0
                pnl_net = float(-balance_before)
                is_blowup = True
                if shadow_blocked:
                    blocked_blowups += 1
                else:
                    blowups += 1
                reason = "stop_out_blowup"
        # Unlimited (margin 0) has no margin-call level; only equity stop-out applies.
        margin_call_touched = bool(marg > 0 and min_equity <= (MARGIN_CALL_LEVEL / 100.0) * marg)
        trade = {
            "signal_index": int(i), "entry_index": int(filled_idx),
            "exit_index": int(exit_idx), "exit_reason": reason,
            "direction": int(direction), "entry": float(entry),
            "stop": float(stop), "target": float(target),
            "target_pool": target_pool, "target_move": float(target_move),
            "exit_price": float(exit_price),
            "move_dollar": float(move), "pnl_net": float(pnl_net),
            "balance_before": float(balance_before), "balance_after": float(balance_after),
            "margin_required": float(marg), "margin_level_entry": float(margin_level_entry),
            "stop_out_price": float(so_price), "is_blowup": bool(is_blowup),
            "margin_call_touched": bool(margin_call_touched),
            "min_equity": float(min_equity), "max_adverse": float(max_adverse),
            "stop_dist": float(stop_dist),
            "lot_oz": float(lot_oz), "leverage": float(leverage),
            "session": session_of(times[i]), "killzone": kz,
            "regime": "trend" if bias != 0 else "range", "htf_state": int(bias),
            "amd_phase": amd_phase,
            "hold_bars": int(exit_idx - filled_idx),
            "hold_minutes": float((times[exit_idx] - times[filled_idx]).total_seconds() / 60.0),
            "zone_level": float(poi_mid), "trigger": f"sweep_disp_{'bull' if direction == 1 else 'bear'}",
            "poi_top": float(poi_top), "poi_bottom": float(poi_bottom),
            "sweep_pool": float(sweep["pool"]), "sweep_extreme": float(sweep["extreme"]),
            "stop_atr": float(stop_dist / atr_t) if atr_t else 0.0,
            "entry_type": f"limit_poi:{variant}" if variant != "marco" else "market_next_open:marco",
            "veto_blocked": bool(shadow_blocked),
        }
        if shadow_blocked:
            # Counterfactual only: never touches balance / equity curve.
            blocked_trades.append(trade)
            i = i + 1
            continue
        trades.append(trade)
        if is_blowup:
            if reset_on_blowup:
                balance = bal
                equity_curve.append(float(balance))
                i = exit_idx + 1
                continue
            balance = 0.0
            equity_curve.append(0.0)
            break
        balance = float(balance_after)
        equity_curve.append(float(balance))
        peak_balance = max(peak_balance, float(balance))
        # max DD on balance curve
        peak_so_far = max(equity_curve)
        max_dd_dollar = max(max_dd_dollar, peak_so_far - float(balance))
        if balance < marg:
            # cannot open next trade, but let loop hit insufficient_margin naturally;
            # continue to allow rejects to record
            pass
        i = exit_idx + 1 if exit_idx + 1 > i else i + 1

    summary = _summarize_dollar(trades)
    # balance-curve DD (more honest than PnL-curve DD for compounding)
    peak_c, dd_c = bal, 0.0
    for b in equity_curve:
        peak_c = max(peak_c, b)
        dd_c = max(dd_c, peak_c - b)
    by_killzone = {}
    for key in ("Asia", "London KZ", "NY KZ", "Off-KZ"):
        by_killzone[key] = _summarize_dollar([t for t in trades if t["killzone"] == key])
    by_session = {}
    for key in ("Asia", "London", "Overlap", "NY"):
        by_session[key] = _summarize_dollar([t for t in trades if t["session"] == key])
    by_direction = {
        "long": _summarize_dollar([t for t in trades if t["direction"] == 1]),
        "short": _summarize_dollar([t for t in trades if t["direction"] == -1]),
    }
    by_regime = {key: _summarize_dollar([t for t in trades if t["regime"] == key]) for key in ("trend", "range")}
    by_half = {
        "first": _summarize_dollar(
            [t for t in trades if t["signal_index"] < n // 2]),
        "second": _summarize_dollar(
            [t for t in trades if t["signal_index"] >= n // 2]),
    }
    blocked_by_direction = {
        "long": _summarize_dollar([t for t in blocked_trades if t["direction"] == 1]),
        "short": _summarize_dollar([t for t in blocked_trades if t["direction"] == -1]),
    }
    return {
        "preset": {"bias_tf": bias_tf, "zone_tf": zone_tf, "trigger_tf": trigger_tf, "swing_n": swing_n},
        "engine": "exness12_timing_v1",
        "variant": variant,
        "godce_filter": bool(godce_filter),
        "start_balance": bal,
        "final_balance": float(balance),
        "growth_multiple": float(balance / bal),
        "peak_balance": float(peak_balance),
        "max_drawdown_dollar": float(dd_c),
        "leverage": float(leverage), "lot_oz": float(lot_oz),
        "spread_per_oz": float(spread_per_oz), "commission_per_trade": float(commission_per_trade),
        "slippage_per_oz": float(slippage_per_oz),
        "margin_call_level": MARGIN_CALL_LEVEL, "stop_out_level": STOP_OUT_LEVEL,
        "n_trigger_bars": n, "evaluated_bars": evaluated,
        "rejects": dict(rejects),
        "veto_blocked": int(rejects.get("hard_veto", 0)),
        "veto_enabled": bool(veto_on),
        "veto_available": bool(veto_available),
        "veto_blocked_by_direction": dict(veto_blocked_by_direction),
        "blocked_trades": blocked_trades,
        "blocked_summary": _summarize_dollar(blocked_trades),
        "blocked_by_direction": blocked_by_direction,
        "blocked_blowups": int(blocked_blowups),
        "trades": trades, "summary": summary,
        "equity_curve": equity_curve,
        "blowups": int(blowups), "blow_up": bool(blowups > 0),
        "cannot_open": bool(cannot_open),
        "by_killzone": by_killzone, "by_session": by_session,
        "by_direction": by_direction, "by_regime": by_regime,
        "by_half": by_half,
    }


def _check_dollar_summary(s) -> dict:
    """A dollar summary slice that can be printed honestly,
    returned as a plain dict read once from stored values.
    PF sign must agree with total PnL, avg_win/avg_loss signs
    with the win/loss counts, and the averages must recompose
    the total (bt7a)."""
    plain = _plain_dict(s)
    keys = {"total_trades", "wins", "win_rate", "total_pnl",
            "avg_pnl", "avg_win", "avg_loss", "profit_factor",
            "max_drawdown_dollar", "moves_caught"}
    if plain is None or set(plain) != keys:
        raise ValueError("exness report summary forged")
    n = _int_ok(plain["total_trades"])
    wins = _int_ok(plain["wins"])
    moves = _int_ok(plain["moves_caught"])
    vals = {k: _fin(plain[k]) for k in keys
            - {"total_trades", "wins", "moves_caught",
               "profit_factor"}}
    pf_raw = plain["profit_factor"]
    pf = _pf_value(pf_raw)
    if n is None or n < 0 or wins is None or not 0 <= wins <= n \
            or moves is None or not 0 <= moves <= wins \
            or any(v is None for v in vals.values()) \
            or pf is None or pf < 0 \
            or not 0.0 <= vals["win_rate"] <= 100.0 \
            or vals["max_drawdown_dollar"] < 0:
        raise ValueError("exness report summary forged")
    losses = n - wins
    tol = 1e-6 * max(1.0, abs(vals["total_pnl"]))
    if n == 0:
        if wins or moves or pf != 0.0 \
                or any(v != 0.0 for v in vals.values()):
            raise ValueError("exness report summary forged")
    else:
        if abs(vals["avg_pnl"] - vals["total_pnl"] / n) > tol \
                or abs(vals["win_rate"]
                       - 100.0 * wins / n) > 1e-6 \
                or abs(wins * vals["avg_win"]
                       + losses * vals["avg_loss"]
                       - vals["total_pnl"]) > tol \
                or (wins > 0 and vals["avg_win"] <= _EPS_R) \
                or (wins == 0 and vals["avg_win"] != 0.0) \
                or (losses > 0 and vals["avg_loss"] > 0) \
                or (losses == 0 and vals["avg_loss"] != 0.0):
            raise ValueError("exness report summary forged")
        # Per-trade bound + drawdown geometry (bt9b): a 1-trade
        # $1e308 summary and an all-loss book with $0 drawdown
        # printed as results.  |pnl| <= 1e12 per trade in
        # _summarize_dollar; DD >= -total, DD == -total with no
        # wins, DD == 0 with no negative trade, DD <= gross loss.
        if abs(vals["total_pnl"]) > n * 1e12 \
                or vals["avg_win"] > 1e12 \
                or vals["avg_loss"] < -1e12 \
                or vals["max_drawdown_dollar"] > n * 1e12 \
                or vals["max_drawdown_dollar"] \
                < max(0.0, -vals["total_pnl"]) - tol \
                or vals["max_drawdown_dollar"] \
                > losses * abs(vals["avg_loss"]) + tol \
                or (losses > 0 and vals["avg_loss"] < 0
                    and vals["max_drawdown_dollar"]
                    < abs(vals["avg_loss"]) - tol) \
                or (wins == 0 and abs(
                    vals["max_drawdown_dollar"]
                    + vals["total_pnl"]) > tol) \
                or (pf == float("inf")
                    and vals["max_drawdown_dollar"] > tol):
            raise ValueError("exness report summary forged")
        # PF above/below 1 is exactly the sign of total PnL;
        # inf is all-win (or wins beside zero-PnL trades).
        total = vals["total_pnl"]
        if pf == float("inf"):
            # No negative trade beyond epsilon (bt11b).
            coherent = wins > 0 and total > 0 \
                and vals["avg_loss"] >= -_EPS_R
        elif wins == 0:
            coherent = pf == 0.0 and total <= 0
        elif losses and vals["avg_loss"] < 0:
            expect = (wins * vals["avg_win"]
                      / abs(losses * vals["avg_loss"]))
            # Gross loss beyond epsilon (bt11b): PF 5e9 beside
            # avg_loss -2e-10 has no loss trade in it.
            coherent = abs(pf - expect) <= 1e-6 * max(1.0, expect) \
                and losses * abs(vals["avg_loss"]) > _EPS_R
        else:
            coherent = False
        if not coherent:
            raise ValueError("exness report summary pf forged")
    return {"total_trades": n, "wins": wins, "moves_caught": moves,
            **vals, "profit_factor": pf}


def _row_dollar(label: str, s: dict) -> str:
    if type(label) is not str or "|" in label or "\n" in label:
        raise ValueError("exness report row would forge rows")
    s = _check_dollar_summary(s)
    pf = "inf" if math.isinf(s["profit_factor"]) else \
        _boundary_fmt(s["profit_factor"], 2)
    return (f"| {label} | {s['total_trades']} | "
            f"{_boundary_fmt(s['win_rate'], 1)} | "
            f"${_boundary_fmt(s['total_pnl'], 2, True)} | "
            f"${_boundary_fmt(s['avg_pnl'], 2, True)} | "
            f"${_boundary_fmt(s['max_drawdown_dollar'], 2)} | "
            f"{pf} | {s['moves_caught']} |")



def _check_trade_rows(rows_raw, result: dict) -> list[dict]:
    """Trade rows whose PnL/balance geometry recomposes: a
    summary without trades, or PnL that exit geometry never
    printed, is a forged book (bt7a)."""
    items = _plain_items(rows_raw)
    if items is None:
        raise ValueError("exness report trades forged")
    lot = _fin(result["lot_oz"])
    spread = _fin(result["spread_per_oz"])
    comm = _fin(result["commission_per_trade"])
    slip = _fin(result["slippage_per_oz"])
    rows = []
    for raw in items:
        t = _plain_dict(raw)
        if t is None:
            raise ValueError("exness report trades forged")
        sig_i = _int_ok(t.get("signal_index"))
        ent_i = _int_ok(t.get("entry_index"))
        exit_i = _int_ok(t.get("exit_index"))
        direction = _int_ok(t.get("direction"))
        entry, stop, target = (_pos(t.get("entry")),
                               _pos(t.get("stop")),
                               _pos(t.get("target")))
        exit_price = _fin(t.get("exit_price"))
        pnl = _fin(t.get("pnl_net"))
        bal_before = _fin(t.get("balance_before"))
        bal_after = _fin(t.get("balance_after"))
        reason = _plain_str(t.get("exit_reason"))
        if sig_i is None or ent_i is None or exit_i is None \
                or not 0 <= sig_i < ent_i <= exit_i \
                or direction not in (1, -1) \
                or entry is None or stop is None or target is None \
                or exit_price is None or pnl is None \
                or abs(pnl) > 1e12 or bal_before is None \
                or bal_after is None or bal_before < 0 \
                or bal_after < 0 or reason not in (
                    "stop_out_blowup", "stop", "target",
                    "structure_break", "timeout") \
                or _plain_str(t.get("killzone")) not in (
                    "Asia", "London KZ", "NY KZ", "Off-KZ") \
                or _plain_str(t.get("session")) not in (
                    "Asia", "London", "Overlap", "NY") \
                or not isinstance(t.get("is_blowup"), bool) \
                or (direction == 1 and not stop < entry < target) \
                or (direction == -1
                    and not target < entry < stop):
            raise ValueError("exness report trades forged")
        tol = 1e-6 * max(1.0, abs(pnl), abs(bal_before))
        if t["is_blowup"]:
            if reason != "stop_out_blowup" or bal_after != 0.0 \
                    or abs(pnl + bal_before) > tol:
                raise ValueError("exness report trades forged")
        else:
            expect = (direction * (exit_price - entry) * lot
                      - spread * lot - comm - slip * lot)
            if abs(pnl - expect) > tol \
                    or abs(bal_after - (bal_before + pnl)) > tol:
                raise ValueError("exness report trades forged")
        rows.append({**t, "signal_index": sig_i,
                     "entry_index": ent_i, "exit_index": exit_i,
                     "direction": direction, "entry": entry,
                     "stop": stop, "target": target,
                     "exit_price": exit_price, "pnl_net": pnl,
                     "balance_before": bal_before,
                     "balance_after": bal_after,
                     "exit_reason": reason,
                     "killzone": _plain_str(t.get("killzone")),
                     "session": _plain_str(t.get("session"))})
    return rows


def _summary_matches(summary: dict, rows: list[dict]) -> bool:
    recomputed = _summarize_dollar(rows)
    if (summary["total_trades"] != recomputed["total_trades"]
            or summary["wins"] != recomputed["wins"]
            or summary["moves_caught"]
            != recomputed["moves_caught"]):
        return False
    for k in ("win_rate", "total_pnl", "avg_pnl", "avg_win",
              "avg_loss", "max_drawdown_dollar"):
        if abs(summary[k] - recomputed[k]) > 1e-6 * max(
                1.0, abs(recomputed[k])):
            return False
    pf, expect = summary["profit_factor"], recomputed["profit_factor"]
    return (pf == expect if math.isinf(expect)
            else abs(pf - expect) <= 1e-6 * max(1.0, expect))


def format_report(result: dict) -> str:
    plain_result = _plain_dict(result)
    if plain_result is None:
        raise ValueError("exness report needs a measured result")
    result = plain_result
    need = ("preset", "engine", "variant", "godce_filter",
            "start_balance", "final_balance", "growth_multiple",
            "peak_balance", "max_drawdown_dollar", "leverage",
            "lot_oz", "spread_per_oz", "commission_per_trade",
            "slippage_per_oz", "n_trigger_bars", "evaluated_bars",
            "rejects", "veto_blocked", "veto_enabled",
            "veto_available", "blocked_summary",
            "blocked_by_direction", "blocked_blowups", "summary",
            "blowups", "cannot_open", "by_killzone", "by_session",
            "by_direction", "trades", "blocked_trades",
            "equity_curve", "veto_blocked_by_direction")
    preset_plain = _plain_dict(result.get("preset"))
    rejects_plain = _plain_dict(result.get("rejects"))
    if preset_plain is not None:
        result["preset"] = preset_plain
    if rejects_plain is not None:
        result["rejects"] = rejects_plain
    if any(k not in result for k in need) \
            or preset_plain is None or rejects_plain is None \
            or any(_plain_str(result["preset"].get(k))
                   not in TF_MINUTES
                   for k in ("bias_tf", "zone_tf", "trigger_tf")) \
            or _int_ok(result["preset"].get("swing_n")) is None \
            or result["preset"]["swing_n"] < 1 \
            or _plain_str(result["variant"]) not in REVIVAL_VARIANTS \
            or not isinstance(result["godce_filter"], bool) \
            or not isinstance(result["veto_enabled"], bool) \
            or not isinstance(result["veto_available"], bool) \
            or not isinstance(result["cannot_open"], bool) \
            or any(_int_ok(result[k]) is None or result[k] < 0
                   for k in ("n_trigger_bars", "evaluated_bars",
                             "veto_blocked", "blocked_blowups",
                             "blowups")) \
            or result["evaluated_bars"] == 0 \
            or result["evaluated_bars"] > result["n_trigger_bars"] \
            or any(_fin(result[k]) is None for k in
                   ("start_balance", "final_balance",
                    "growth_multiple", "peak_balance",
                    "max_drawdown_dollar", "lot_oz", "spread_per_oz",
                    "commission_per_trade", "slippage_per_oz")) \
            or result["start_balance"] <= 0 \
            or result["final_balance"] < 0 \
            or result["peak_balance"] < result["start_balance"] \
            or result["max_drawdown_dollar"] < 0 \
            or result["lot_oz"] <= 0 or result["spread_per_oz"] < 0 \
            or result["commission_per_trade"] < 0 \
            or result["slippage_per_oz"] < 0 \
            or abs(result["growth_multiple"]
                   - result["final_balance"]
                   / result["start_balance"]) > 1e-9 * max(
                       1.0, result["growth_multiple"]) \
            or (result["veto_enabled"]
                and not result["veto_available"]) \
            or any(_int_ok(v) is None or v < 0
                   for v in result["rejects"].values()):
        # evaluated==0 as a result, absent veto read as ON, NaN
        # balance / forged growth: unmeasured, never printed.
        raise ValueError("exness report needs a measured result")
    engine = _plain_str(result.get("engine"))
    if not engine or any(ord(ch) < 32 or ch == "|" for ch in engine) \
            or len(engine) > 64 or _secret_shaped(engine) \
            or any(not (ch.isalnum() or ch in "_.-")
                   for ch in engine):
        raise ValueError("exness report engine forged")
    # Reject labels render verbatim: vocabulary-shaped only,
    # never a secret/markdown payload (bt9b).  cannot_open is
    # only ever set beside an insufficient-margin/spread
    # reject in the run — claiming it alone is forged.
    if any(not k or len(k) > 64 or _secret_shaped(k)
           or any(not (ch.isalnum() or ch in "_.-") for ch in k)
           for k in result["rejects"]) \
            or (result["cannot_open"] and not (
                result["rejects"].get("insufficient_margin", 0)
                or result["rejects"].get(
                    "insufficient_for_spread", 0))):
        raise ValueError("exness report rejects forged")
    result["engine"] = engine
    lev0 = result["leverage"]
    if not ((isinstance(lev0, float)
             and math.isinf(float.__float__(lev0))
             and float.__float__(lev0) > 0)
            or _pos(lev0) is not None):
        raise ValueError("exness report leverage forged")
    result["summary"] = _check_dollar_summary(result["summary"])
    result["blocked_summary"] = _check_dollar_summary(
        result["blocked_summary"])
    for group, keys in (("by_direction", ("long", "short")),
                        ("by_killzone", ("Asia", "London KZ",
                                         "NY KZ", "Off-KZ")),
                        ("by_session", ("Asia", "London",
                                        "Overlap", "NY")),
                        ("blocked_by_direction", ("long", "short"))):
        sub = _plain_dict(result[group])
        if sub is None or set(sub) != set(keys):
            raise ValueError(f"exness report missing {group}")
        result[group] = {k: _check_dollar_summary(sub[k])
                         for k in keys}
    total = result["summary"]["total_trades"]
    if total > result["evaluated_bars"] \
            or sum(result["by_direction"][k]["total_trades"]
                   for k in ("long", "short")) != total \
            or sum(result["by_killzone"][k]["total_trades"]
                   for k in ("Asia", "London KZ", "NY KZ",
                             "Off-KZ")) != total \
            or sum(result["by_session"][k]["total_trades"]
                   for k in ("Asia", "London", "Overlap",
                             "NY")) != total:
        raise ValueError("exness report slices do not sum to the book")

    # The book must recompose from its trades: summaries, slices,
    # blocked counterfactuals, balance chain and equity curve.
    result["variant"] = _plain_str(result["variant"])
    for k in ("start_balance", "final_balance", "growth_multiple",
              "peak_balance", "max_drawdown_dollar", "lot_oz",
              "spread_per_oz", "commission_per_trade",
              "slippage_per_oz"):
        result[k] = _fin(result[k])
    for k in ("n_trigger_bars", "evaluated_bars", "veto_blocked",
              "blocked_blowups", "blowups"):
        result[k] = _int_ok(result[k])
    result["leverage"] = float("inf") if (
        isinstance(lev0, float)
        and math.isinf(float.__float__(lev0))) else _pos(lev0)
    result["rejects"] = {k: _int_ok(v)
                         for k, v in result["rejects"].items()}
    for k in ("bias_tf", "zone_tf", "trigger_tf"):
        result["preset"][k] = _plain_str(result["preset"][k])
    result["preset"]["swing_n"] = _int_ok(
        result["preset"]["swing_n"])
    trades = _check_trade_rows(result["trades"], result)
    blocked = _check_trade_rows(result["blocked_trades"], result)
    result["trades"], result["blocked_trades"] = trades, blocked
    blocked_total = result["blocked_summary"]["total_trades"]
    veto_by_dir = _plain_dict(result["veto_blocked_by_direction"])
    equity_items = _plain_items(result["equity_curve"])
    equity = [_fin(v) for v in equity_items] \
        if equity_items is not None else None
    if not _summary_matches(result["summary"], trades) \
            or not _summary_matches(result["blocked_summary"],
                                    blocked) \
            or blocked_total > result["veto_blocked"] \
            or sum(result["blocked_by_direction"][k]["total_trades"]
                   for k in ("long", "short")) != blocked_total \
            or result["blocked_blowups"] != sum(
                1 for t in blocked if t["is_blowup"]) \
            or result["blowups"] != sum(
                1 for t in trades if t["is_blowup"]) \
            or veto_by_dir is None \
            or not set(veto_by_dir) <= {"long", "short"} \
            or any(_int_ok(v) is None or v < 0
                   for v in veto_by_dir.values()) \
            or sum(veto_by_dir.values()) != result["veto_blocked"] \
            or equity is None or len(equity) != len(trades) + 1 \
            or any(v is None or v < 0 for v in equity):
        raise ValueError("exness report book does not recompose")
    result["veto_blocked_by_direction"] = {
        k: _int_ok(v) for k, v in veto_by_dir.items()}
    result["equity_curve"] = equity
    for group, field, keys in (
            ("by_direction", "direction", (1, -1)),
            ("by_killzone", "killzone",
             ("Asia", "London KZ", "NY KZ", "Off-KZ")),
            ("by_session", "session",
             ("Asia", "London", "Overlap", "NY"))):
        names = ("long", "short") if field == "direction" else keys
        for name, key in zip(names, keys):
            if not _summary_matches(
                    result[group][name],
                    [t for t in trades if t[field] == key]):
                raise ValueError(
                    "exness report book does not recompose")
    for name, key in (("long", 1), ("short", -1)):
        if not _summary_matches(
                result["blocked_by_direction"][name],
                [t for t in blocked if t["direction"] == key]):
            raise ValueError("exness report book does not recompose")
    tol = 1e-6 * max(1.0, result["start_balance"],
                     result["peak_balance"])
    if abs(equity[0] - result["start_balance"]) > tol \
            or abs(equity[-1] - result["final_balance"]) > tol \
            or abs(max(equity) - result["peak_balance"]) > tol:
        raise ValueError("exness report equity forged")
    peak_c, dd_c = equity[0], 0.0
    for value in equity:
        peak_c = max(peak_c, value)
        dd_c = max(dd_c, peak_c - value)
    if abs(dd_c - result["max_drawdown_dollar"]) > tol:
        raise ValueError("exness report equity forged")
    for i, trade in enumerate(trades):
        expect_before = result["start_balance"] if i == 0 else (
            trades[i - 1]["balance_after"]
            if not trades[i - 1]["is_blowup"]
            else result["start_balance"])
        expect_equity = trade["balance_after"] \
            if not trade["is_blowup"] else equity[i + 1]
        if abs(trade["balance_before"] - expect_before) > tol \
                or (trade["is_blowup"]
                    and equity[i + 1] not in (
                        0.0, result["start_balance"])) \
                or abs(equity[i + 1] - expect_equity) > tol:
            raise ValueError("exness report balance chain forged")
    p = result["preset"]
    lev = result["leverage"]
    lev_label = leverage_label(lev) if not (isinstance(lev, float) and math.isinf(lev)) else "1:Unlimited"
    if isinstance(lev, float) and math.isinf(lev):
        margin_txt = "~$0.00 (unlimited)"
    else:
        margin_txt = f"~${4000.0 / lev * result['lot_oz']:.2f} at $4000 gold"
    lot_label = f"{result['lot_oz']:.2f} oz ({result['lot_oz'] / 100.0:.2f} lot)"
    lines = [
        "# GoldenSwing - Exness $12 Timing Backtest (NOT OANDA)",
        "",
        f"**Engine:** {result.get('engine')} | **Variant:** {result.get('variant', 'base')} | **GODCE filter:** {'ON' if result.get('godce_filter') else 'OFF'} | **Preset:** {p['bias_tf']} bias / {p['zone_tf']} zones / {p['trigger_tf']} trigger (swing_n={p['swing_n']}). Trigger bars: {result['n_trigger_bars']:,}, evaluated: {result['evaluated_bars']:,}.",
        "",
        f"**Balance:** ${result['start_balance']:.2f} -> ${result['final_balance']:.2f} (x{result['growth_multiple']:.2f}) | **Peak:** ${result['peak_balance']:.2f} | **MaxDD:** ${result['max_drawdown_dollar']:.2f} | **Blow-ups:** {result['blowups']} | **Cannot open:** {result['cannot_open']} | **Hard veto:** {'ON' if result['veto_enabled'] else 'OFF'} — blocked {result['veto_blocked']} setups",
        "",
        f"**Size:** {lot_label} fixed | **Leverage:** {lev_label} | **Margin/trade:** {margin_txt} | **Spread:** ${result['spread_per_oz']:.2f}/oz (total ${result['spread_per_oz'] * result['lot_oz']:.2f}/trade) | **Commission:** ${result['commission_per_trade']:.2f} | **Slippage:** ${result['slippage_per_oz']:.2f} (assumed 0) | **Margin call 60% / Stop-out 0% (Exness Standard)**",
        "",
        "| Slice | Trades | Win% | Total $ | Avg $ | MaxDD $ | PF | Moves caught |",
        "|---|---|---|---|---|---|---|---|",
        _row_dollar("ALL", result["summary"]),
        "",
        "## By direction",
        "",
        "| Slice | Trades | Win% | Total $ | Avg $ | MaxDD $ | PF | Moves caught |",
        "|---|---|---|---|---|---|---|---|",
        _row_dollar("Long", result["by_direction"]["long"]),
        _row_dollar("Short", result["by_direction"]["short"]),
        "",
        "## Blocked trades (what the hard veto removed — counterfactual,",
        "## same entry/exit logic, evaluated independently per setup;",
        "## blocked trades may overlap each other, unlike real trades;",
        "## blocked PnL uses the balance at block time, never applied)",
        "",
        "| Slice | Trades | Win% | Total $ | Avg $ | MaxDD $ | PF | Moves caught |",
        "|---|---|---|---|---|---|---|---|",
        _row_dollar("Blocked (would-have-taken)", result["blocked_summary"]),
        _row_dollar("Blocked long", result["blocked_by_direction"]["long"]),
        _row_dollar("Blocked short", result["blocked_by_direction"]["short"]),
        "",
        f"Veto-blocked setups by direction: {result.get('veto_blocked_by_direction', {})} (setups blocked, incl. ones that later failed sweep/displacement). Blocked-trade blow-ups (would-have-blown): {result.get('blocked_blowups', 0)}.",
        "",
        "## By killzone (UTC)",
        "",
        "| Slice | Trades | Win% | Total $ | Avg $ | MaxDD $ | PF | Moves caught |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for key in ("Asia", "London KZ", "NY KZ", "Off-KZ"):
        lines.append(_row_dollar(key, result["by_killzone"][key]))
    lines += [
        "",
        "## By session (UTC, rough)",
        "",
        "| Slice | Trades | Win% | Total $ | Avg $ | MaxDD $ | PF | Moves caught |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for key in ("Asia", "London", "Overlap", "NY"):
        lines.append(_row_dollar(key, result["by_session"][key]))
    lines += [
        "",
        "## Rejection reasons",
        "",
    ]
    for reason, cnt in sorted(result["rejects"].items(), key=lambda kv: -kv[1]):
        lines.append(f"- {reason}: {cnt}")
    lines += [
        "",
        "## Honesty notes",
        "",
        "- PnL in $ = move * lot_oz - spread_total - commission. No R-multiples. Leverage changes margin, not PnL per lot.",
        "- Stop-out 0% = equity <= $0 closes. Margin call 60% is warning only. Unlimited -> margin ~$0, no margin call, only equity stop-out.",
        "- Leverage range 1:2 to unlimited. At 1:2, 0.01 lot margin ~$2000, so $12 CANNOT open (shown as impossible, not viable).",
        "- LIMITATION: Exness can restrict/reduce leverage around news/weekends/HMR. Not modeled; constant leverage per run. Real live margin may be higher in those windows.",
        "- Spread 0.2 interpreted as $0.20/oz. Commission $0. Slippage $0 assumed (optimistic).",
        "- POI-mid LIMIT fill assumes intra-bar path OHLC cannot prove; real fills may be at edge or missed.",
        "- Data is OANDA spot XAU as proxy for Exness spot; basis immaterial for timing logic.",
        "- AMD is simplified (sweep -> displacement).",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="GoldenSwing Exness $12 timing backtest",
        allow_abbrev=False)
    ap.add_argument("--csv", required=True, action=_NoDupAction,
                    help="base OHLC CSV (ts,open,high,low,close,volume)")
    ap.add_argument("--preset", default="swing",
                    choices=sorted(PRESETS), action=_NoDupAction)
    ap.add_argument("--balance", type=_ascii_float,
                    default=START_BALANCE_12, action=_NoDupAction)
    ap.add_argument("--leverage", default="2000",
                    action=_NoDupAction,
                    help="e.g. 2000, 1:2000, 2, unlimited")
    ap.add_argument("--lot-oz", type=_ascii_float, default=LOT_OZ,
                    action=_NoDupAction,
                    help="1.0 = 0.01 lot, 2.0 = 0.02 lot, 5.0 = 0.05 lot")
    ap.add_argument("--spread", type=_ascii_float,
                    default=SPREAD_PER_OZ, action=_NoDupAction)
    ap.add_argument("--slippage", type=_ascii_float, default=0.0,
                    action=_NoDupAction)
    ap.add_argument("--reset-on-blowup", action=_NoDupAction, nargs=0,
                    const=True, default=False,
                    help="reset to $12 after blow-up to estimate blow-up rate")
    ap.add_argument("--no-veto", action=_NoDupAction, nargs=0,
                    const=True, default=False,
                    help="disable the hard veto (before/after comparison)")
    ap.add_argument("--variant", default="base",
                    choices=list(REVIVAL_VARIANTS),
                    action=_NoDupAction,
                    help="revived strategy variant (default base)")
    ap.add_argument("--godce-filter", action=_NoDupAction, nargs=0,
                    const=True, default=False,
                    help="enable GODCE regime filter (filter only, never an entry)")
    for tf in ("d1", "h4", "m15", "m5", "m1"):
        ap.add_argument(f"--{tf}", default=None,
                        action=_NoDupAction)
    args = ap.parse_args(argv)
    leverage = parse_leverage(args.leverage)
    preset = get_preset(args.preset)
    base = load_ohlc_csv(args.csv)
    frames = {infer_tf(base): base}
    for tf, path in (("D1", args.d1), ("H4", args.h4), ("M15", args.m15), ("M5", args.m5), ("M1", args.m1)):
        if path:
            frames[tf] = load_ohlc_csv(path)
    try:
        frames = build_tf_frames(frames, preset)
        result = run_exness_backtest(frames, preset, start_balance=args.balance, leverage=leverage, lot_oz=args.lot_oz, spread_per_oz=args.spread, slippage_per_oz=args.slippage, reset_on_blowup=args.reset_on_blowup, enable_veto=not args.no_veto, variant=args.variant, godce_filter=args.godce_filter)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    print(format_report(result))
    print(f"Frames used: " + ", ".join(f"{tf}={len(frames[tf]):,}" for tf in (preset.bias_tf, preset.zone_tf, preset.trigger_tf)))
    # if single-run blew up, also estimate blow-up rate with resets
    if result["blow_up"] and not args.reset_on_blowup:
        reset_res = run_exness_backtest(frames, preset, start_balance=args.balance, leverage=leverage, lot_oz=args.lot_oz, spread_per_oz=args.spread, slippage_per_oz=args.slippage, reset_on_blowup=True, enable_veto=not args.no_veto)
        total = len(reset_res["trades"]) + reset_res["blowups"]
        rate = 100.0 * reset_res["blowups"] / total if total else 0.0
        print(f"\nBlow-up-rate (reset mode): {reset_res['blowups']} blow-ups in {total} attempts = {rate:.1f}% blow-up rate, final balance ${reset_res['final_balance']:.2f} after resets.")


if __name__ == "__main__":
    main()
