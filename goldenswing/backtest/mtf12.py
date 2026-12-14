"""Multi-timeframe $12 backtest for the structural engine.

Runs :func:`goldenswing.live.multitf.evaluate` per trigger bar on
rolling windows (causal, closed bars only), one position at a time.
Entry is at the NEXT bar's open (harness parity: the signal is known
at the trigger bar's close), but only if that open is still inside the
POI band — a gap out of the POI skips the trade instead of chasing it.
Risk is recomputed from the actual fill.  Exit: stop wins same-bar
ties, then target, then a 72 trigger-TF-bar time stop.  Cost is
charged in R exactly as the harness does it:
``R_net = R_gross - cost_per_oz / risk_per_oz``.

$12 HONESTY (user-explicit, do not paper over)
--------------------------------------------
``start_balance`` defaults to $12.00 (``PAPER_START_BALANCE_12``).
At the default 1% risk the risk budget is $0.12 per trade.

Every trade is reported in TWO ledgers, never mixed:

- fractional-unit R accounting — ``fractional_units`` is the size
  that would risk exactly the budget (``risk_money / stop_distance``).
  It is a MEASUREMENT device for strategy quality (R-multiples, win
  rate, drawdown).  It is NOT a claim that OANDA would fill it.
- ``oanda_1unit_feasible`` — True iff the risk of ONE ounce (the stop
  distance in dollars, since 1 unit = 1 oz) fits inside the risk
  budget.  Feasible trades are aggregated as a separate subset.
  Margin is reported separately as ``margin_50x`` (1 oz at 50:1) and
  is NOT folded into the flag: OANDA leverage varies by jurisdiction,
  so a single margin rule would be a false universal.  Note that at
  50:1, 1 oz of gold at ~$4000 needs ~$80 margin — a further,
  separate blocker on a $12 account.

Dollar P&L is ``total_R * risk_money`` — it will be tiny.  That is
expected and reported as-is, never inflated.

``amd_phase`` is always ``"unknown"``: AMD-phase classification is not
implemented, and a placeholder label is more honest than a faked one.

TIMEFRAME DATA
--------------
The backtest needs one frame per preset TF.  Coarser frames may be
DERIVED from a finer frame by aggregating closed bars
(:func:`resample_bars`) — that is honest aggregation, not invented
data.  A preset that needs a FINER frame than any supplied data is
refused with a clear error: finer bars cannot be reconstructed from
coarser ones.  E.g. with H1-only data, SWING (D1/H4/H1) runs via
resampling, while INTRADAY (needs M15) is refused.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import pandas as pd

from ..intelligence.data import sound_bars
from ..live.multitf import (PAPER_START_BALANCE_12, PRESETS,
                            TimeframeConfig, evaluate, get_preset)
from .harness import _dir_ok, _fin, _frame_arrays, _pos

# minutes per bar, for coarser/finer reasoning
TF_MINUTES: dict[str, float] = {
    "M1": 1.0, "M5": 5.0, "M15": 15.0, "M30": 30.0, "H1": 60.0,
    "H4": 240.0, "D1": 1440.0, "W1": 10080.0,
}
_RESAMPLE_RULE: dict[str, str] = {
    "M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min",
    "H1": "1h", "H4": "4h", "D1": "1D", "W1": "1W",
}

TIME_STOP_BARS = 72          # trigger-TF bars, harness parity
WINDOW = 300                 # rolling window per TF passed to evaluate


# ---------------------------------------------------------------- helpers
def session_of(ts: pd.Timestamp) -> str:
    """Rough UTC session label from the bar timestamp (naive stamps
    are treated as UTC).  Boundaries are approximate, not exchange
    definitions: Asia 00-08, London 08-13, Overlap 13-17, NY 17-22,
    Asia again 22-24.  An unreadable stamp is "unknown" — it used to
    fabricate "Asia" (NaT.hour comparisons all read False)."""
    try:
        ts = pd.Timestamp(ts)
    except (ValueError, TypeError, OverflowError):
        return "unknown"
    if pd.isna(ts):
        return "unknown"
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    h = ts.hour
    if h < 8:
        return "Asia"
    if h < 13:
        return "London"
    if h < 17:
        return "Overlap"
    if h < 22:
        return "NY"
    return "Asia"


def regime_of(bias: int) -> str:
    """Trend/range from the HTF bias: biased = trending, flat = range.
    Anything that is not exactly -1/0/+1 is "unknown", never trend."""
    if _dir_ok(bias):
        return "trend"
    if isinstance(bias, int) and not isinstance(bias, bool) and bias == 0:
        return "range"
    return "unknown"


def oanda_1unit_feasible(stop_distance: float, risk_money: float) -> bool:
    """Can ONE OANDA unit (1 oz) take this trade inside the risk budget?

    1-unit risk in dollars IS the stop distance (1 oz x $/oz).  Feasible
    iff ``stop_distance <= risk_money``.  Risk-only by design (see the
    module docstring): margin is reported separately as ``margin_50x``.
    """
    stop_f, risk_f = _pos(stop_distance), _pos(risk_money)
    if stop_f is None or risk_f is None:
        return False
    return stop_f <= risk_f


def _frame_duration(frame: pd.DataFrame):
    """Median bar spacing as a Timedelta, or None when the frame has
    no readable clock (too short, non-datetime, unsorted)."""
    if not isinstance(frame, pd.DataFrame) or len(frame) < 2 \
            or not isinstance(frame.index, pd.DatetimeIndex) \
            or frame.index.isna().any() \
            or not frame.index.is_monotonic_increasing:
        return None
    diffs = frame.index.to_series().diff().dropna()
    diffs = diffs[diffs > pd.Timedelta(0)]
    if not len(diffs):
        return None
    step = diffs.median()
    return step if step > pd.Timedelta(0) else None


def _closed_pos(frame: pd.DataFrame, decision_close,
                duration=None) -> int:
    """How many bars of ``frame`` had CLOSED by ``decision_close``.

    Stamp convention is explicit, never guessed from the label:
    frames built by :func:`resample_bars` / :func:`build_tf_frames`
    carry ``attrs["stamp"] == "close"`` (stamp IS the close);
    supplied native frames are open-stamped (the repo convention),
    so a bar counts only when open + duration <= decision.  The old
    slice (stamp <= trigger open) included the native HTF bar
    CONTAINING the trigger bar — future bars — while resampled
    frames read a trigger bar stale.  ``duration`` is the frame's
    median spacing (precompute with :func:`_frame_duration`)."""
    if not isinstance(frame, pd.DataFrame) or not len(frame) \
            or not isinstance(frame.index, pd.DatetimeIndex):
        return 0
    try:
        decision = pd.Timestamp(decision_close)
    except (ValueError, TypeError, OverflowError):
        return 0
    if pd.isna(decision):
        return 0
    if frame.attrs.get("stamp") == "close":
        cutoff = decision
    else:
        if duration is None:
            duration = _frame_duration(frame)
        if duration is None:
            return 0  # cannot prove any bar closed: absent, not guessed
        cutoff = decision - duration
    try:
        return int(frame.index.searchsorted(cutoff, side="right"))
    except TypeError:
        return 0  # tz-naive vs aware mismatch: absent, never guessed


def _clean_resample_source(df: pd.DataFrame) -> pd.DataFrame:
    """Sorted, deduplicated, sound bars only (volume invalid -> 0)."""
    if not isinstance(df, pd.DataFrame) or not len(df) \
            or not isinstance(df.index, pd.DatetimeIndex):
        return pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"])
    out = df.copy()
    if out.index.tz is None:
        out.index = out.index.tz_localize("UTC")
    out = out[out.index.notna()].sort_index()
    out = out[~out.index.duplicated(keep="last")]
    if "volume" in out.columns:
        vol = pd.to_numeric(out["volume"], errors="coerce")
        out["volume"] = vol.where(
            vol.map(lambda v: pd.notna(v) and math.isfinite(v)
                    and v >= 0), 0.0)
    return sound_bars(out)


def resample_bars(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Aggregate a finer frame into coarser ``tf`` bars.

    Input bars are stamped at their OPEN; the output bars are stamped
    at their CLOSE (period end, ``attrs["stamp"] == "close"``), so a
    causal slice selects exactly the bars that had closed by the
    decision instant.  The final partial bucket (if any) carries a
    close stamp in the future and is therefore never selected early
    — no lookahead.  Corrupt bars are absent (blanked before
    aggregation, so an inf high cannot become the HTF high); an
    unsorted/duplicated clock is sorted/deduped, never position-
    guessed; resampling to a FINER tf than the input spacing is
    refused — finer bars cannot be reconstructed from coarser ones.
    """
    if tf not in _RESAMPLE_RULE:
        raise ValueError(f"cannot resample to unknown TF {tf!r}")
    if not isinstance(df, pd.DataFrame) \
            or not isinstance(df.index, pd.DatetimeIndex):
        return df.iloc[0:0].copy() if isinstance(df, pd.DataFrame) \
            else pd.DataFrame(columns=["open", "high", "low", "close"])
    # Step from the raw clock (sorted/deduped, corrupt bars still
    # stamped): cleaning first could widen gaps and fake a coarser
    # step.  An unsorted clock sorted here never shifts bars
    # BACKWARD in time (lookahead by construction).
    clock = df[~df.index.duplicated(keep="last")].sort_index()
    clock = clock[clock.index.notna()]
    step = _frame_duration(clock)
    if step is None or len(clock) < 2:
        return clock.iloc[0:0].copy()
    if TF_MINUTES[tf] < step.total_seconds() / 60.0 - 1e-9:
        raise ValueError(
            f"cannot resample {step} bars down to {tf}: finer bars "
            f"cannot be reconstructed from coarser ones")
    # Corrupt bar = absent before aggregation, so an inf high
    # cannot become the HTF high.
    df = _clean_resample_source(df)
    if len(df) < 2:
        return df.iloc[0:0].copy()
    shifted = df.copy()
    shifted.index = df.index + step
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    has_volume = "volume" in shifted.columns
    if has_volume:
        # Plain sum + all-NaN mask (perf5): the lambda agg took
        # pandas' slow per-bucket Python path for the identical
        # sum(min_count=1) result.
        agg["volume"] = "sum"
    resampled = shifted.resample(_RESAMPLE_RULE[tf], closed="right",
                                 label="right")
    out = resampled.agg(agg)
    if has_volume:
        out.loc[resampled["volume"].count() == 0, "volume"] = float("nan")
    out = out.dropna(subset=["open", "high", "low", "close"])
    # A bucket whose surviving bars are geometrically impossible
    # (e.g. open from one bar, close outside the range) is absent.
    arrs = _frame_arrays(out)
    if arrs is not None:
        out = out[arrs[4]]
    out.attrs["stamp"] = "close"
    return out


def build_tf_frames(frames: dict[str, pd.DataFrame],
                    preset: TimeframeConfig) -> dict[str, pd.DataFrame]:
    """Ensure a frame exists for every TF the preset needs.

    Coarser frames are resampled from the finest available frame;
    a preset needing a FINER frame than supplied raises ValueError.
    Veto TFs (``preset.veto_tf`` / ``preset.veto_tf2``) are
    best-effort: if no finer frame exists to resample from, the veto
    TF is left missing and the engine treats it as fail-open (no
    veto), never an error.
    """
    have = {}
    for tf, frame in (frames or {}).items():
        marked = frame.copy()
        marked.attrs.setdefault("stamp", "open")
        have[tf] = marked
    for tf in (preset.bias_tf, preset.zone_tf, preset.trigger_tf):
        if tf in have:
            continue
        if tf not in TF_MINUTES:
            raise ValueError(f"preset needs unknown TF {tf!r}")
        finer = [t for t in have
                 if t in TF_MINUTES and TF_MINUTES[t] < TF_MINUTES[tf]]
        if not finer:
            raise ValueError(
                f"preset needs {tf} bars (or finer) but only "
                f"{sorted(have)} available — finer bars cannot be "
                f"reconstructed from coarser ones")
        src = min(finer, key=lambda t: TF_MINUTES[t])
        have[tf] = resample_bars(have[src], tf)
    for tf in (getattr(preset, "veto_tf", None),
               getattr(preset, "veto_tf2", None)):
        if not tf or tf in have:
            continue
        finer = [t for t in have
                 if t in TF_MINUTES and TF_MINUTES[t] < TF_MINUTES[tf]]
        if not finer:
            continue  # veto unavailable -> fail-open, not an error
        src = min(finer, key=lambda t: TF_MINUTES[t])
        have[tf] = resample_bars(have[src], tf)
    return have


# ------------------------------------------------------------------ core
def _summarize(trades: list[dict], risk_money: float) -> dict:
    """Aggregate over measurable trades only: a non-finite r_net is
    unmeasured and excluded (it used to poison every total), and a
    degenerate risk budget reports dollar_pnl 0, never sign-flipped."""
    rs = []
    for t in trades or []:
        r = _fin(t.get("r_net")) if isinstance(t, dict) else None
        if r is not None:
            rs.append(r)
    if not rs:
        return {"total_trades": 0, "wins": 0, "win_rate": 0.0,
                "total_R": 0.0, "avg_R": 0.0, "max_drawdown_R": 0.0,
                "profit_factor": 0.0, "dollar_pnl": 0.0}
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    if losses and sum(losses) != 0:
        pf = sum(wins) / abs(sum(losses))
    elif wins:
        pf = float("inf")
    else:
        pf = 0.0
    # max drawdown on the cumulative-R curve (peak-to-trough, in R)
    peak, max_dd, cum = 0.0, 0.0, 0.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    risk_f = _fin(risk_money)
    return {"total_trades": len(rs), "wins": len(wins),
            "win_rate": 100.0 * len(wins) / len(rs),
            "total_R": float(sum(rs)), "avg_R": float(sum(rs) / len(rs)),
            "max_drawdown_R": float(max_dd), "profit_factor": float(pf),
            "dollar_pnl": float(sum(rs) * risk_f)
            if risk_f is not None and risk_f >= 0 else 0.0}


def run_mtf12_backtest(df_by_tf: dict[str, pd.DataFrame],
                       preset: TimeframeConfig, *,
                       start_balance: float = PAPER_START_BALANCE_12,
                       cost_per_oz: float = 0.45,
                       risk_pct: float = 0.01,
                       slippage_per_oz: float = 0.0,
                       enable_veto: bool = True) -> dict:
    """Run the multi-TF engine over the trigger frame.

    ``df_by_tf`` must contain a frame for every TF the preset needs
    (use :func:`build_tf_frames` first).  Frames need a DatetimeIndex
    (UTC) — timestamp alignment is what keeps the HTF slices causal.
    Risk is a FIXED fraction of the starting balance per trade (no
    compounding): with a $12 balance the compounding difference is
    negligible and fixed risk keeps R accounting clean.
    ``enable_veto=False`` skips the hard veto (before/after runs).
    The result carries ``veto_blocked`` (signals killed by the hard
    veto) and ``veto_enabled``.
    """
    missing = [tf for tf in (preset.bias_tf, preset.zone_tf,
                             preset.trigger_tf) if tf not in df_by_tf]
    if missing:
        raise ValueError(f"missing frames for TFs {missing}; call "
                         f"build_tf_frames first")
    trigger = df_by_tf[preset.trigger_tf].sort_index()
    zone = df_by_tf[preset.zone_tf].sort_index()
    bias_df = df_by_tf[preset.bias_tf].sort_index()
    for name, frame in (("trigger", trigger), ("zone", zone),
                        ("bias", bias_df)):
        if not isinstance(frame.index, pd.DatetimeIndex):
            raise ValueError(f"{name} frame needs a DatetimeIndex "
                             f"(got {type(frame.index).__name__})")
    # veto frames, sorted once (not per bar)
    veto_dfs: dict[str, pd.DataFrame] = {}
    for vtf in (getattr(preset, "veto_tf", None),
                getattr(preset, "veto_tf2", None)):
        if vtf and vtf in df_by_tf:
            veto_dfs[vtf] = df_by_tf[vtf].sort_index()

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

    trades: list[dict] = []
    skipped_gap = 0
    skipped_bad_stop = 0
    veto_blocked = 0
    evaluated = 0
    i = 30  # need a trigger window for ATR / avg-body / swings
    while i <= n - 2:  # need bar i+1 for the next-open entry
        t = times[i]
        decision = t + trig_dur  # signal known at trigger bar close
        zpos = _closed_pos(zone, decision, zone_dur)
        bpos = _closed_pos(bias_df, decision, bias_dur)
        trig_win = trigger.iloc[max(0, i - WINDOW + 1):i + 1]
        zone_win = zone.iloc[max(0, zpos - WINDOW):zpos]
        bias_win = bias_df.iloc[max(0, bpos - WINDOW):bpos]
        eval_frames = {preset.bias_tf: bias_win, preset.zone_tf: zone_win,
                       preset.trigger_tf: trig_win}
        for vtf, vdf in veto_dfs.items():
            vpos = _closed_pos(vdf, decision, veto_durs.get(vtf))
            eval_frames[vtf] = vdf.iloc[max(0, vpos - WINDOW):vpos]
        res = evaluate(eval_frames, preset, enable_veto=enable_veto)
        evaluated += 1
        if not res["signal"]:
            if res.get("reason") == "hard_veto":
                veto_blocked += 1
            i += 1
            continue
        # enter at the NEXT bar's open, only if still inside the POI band
        fill = _pos(opens[i + 1]) if valid[i + 1] else None
        band = res.get("zone") or {}
        band_lo, band_hi = _pos(band.get("bottom")), _pos(band.get("top"))
        if fill is None or band_lo is None or band_hi is None \
                or not (band_lo <= fill <= band_hi):
            skipped_gap += 1
            i += 1
            continue
        stop = _pos(res.get("stop"))
        d = res.get("direction")
        if stop is None or not _dir_ok(d):
            skipped_bad_stop += 1
            i += 1
            continue
        d = int(d)
        risk = (fill - stop) * d
        if not math.isfinite(risk) or risk <= 0:
            skipped_bad_stop += 1
            i += 1
            continue
        # target: evaluate()'s pool target, with the 2R floor
        # re-measured from the actual fill (harness rule).
        pool = _pos(res.get("target"))
        if pool is not None and (pool - fill) * d >= 2.0 * risk:
            target = pool
        else:
            target = fill + d * 2.0 * risk

        # exit scan from the entry bar; stop wins same-bar ties.
        last = min(i + TIME_STOP_BARS, n - 1)
        exit_price, exit_idx, reason = float(closes[last]), last, "timeout"
        corrupt_walk = False
        for k in range(i + 1, last + 1):
            if not valid[k]:
                corrupt_walk = True  # outcome unmeasured, never booked
                break
            if d == 1:
                if lows[k] <= stop:
                    exit_price = stop if opens[k] > stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if highs[k] >= target:
                    exit_price = target if opens[k] < target else opens[k]
                    exit_idx, reason = k, "target"
                    break
            else:
                if highs[k] >= stop:
                    exit_price = stop if opens[k] < stop else opens[k]
                    exit_idx, reason = k, "stop"
                    break
                if lows[k] <= target:
                    exit_price = target if opens[k] > target else opens[k]
                    exit_idx, reason = k, "target"
                    break
        if corrupt_walk or not valid[last] and reason == "timeout":
            skipped_bad_stop += 1
            i += 1
            continue
        if reason == "timeout" and last < i + TIME_STOP_BARS:
            skipped_bad_stop += 1  # truncated horizon: unmeasured
            i += 1
            continue
        r_gross = d * (exit_price - fill) / risk
        r_net = r_gross - (cost_f + slip_f) / risk
        if not math.isfinite(r_net):
            skipped_bad_stop += 1
            i += 1
            continue
        trades.append({
            "signal_index": int(i), "entry_index": int(i + 1),
            "exit_index": int(exit_idx), "exit_reason": reason,
            "direction": d, "entry": fill, "stop": stop,
            "target": float(target), "exit_price": float(exit_price),
            "r_gross": float(r_gross), "r_net": float(r_net),
            "fractional_units": float(risk_money / risk),
            "oanda_1unit_feasible": bool(
                oanda_1unit_feasible(risk, risk_money)),
            "margin_50x": float(fill / 50.0),
            "session": session_of(times[i]),
            "regime": regime_of(res.get("bias")),
            "htf_state": int(res["bias"]) if _dir_ok(res.get("bias"))
            or res.get("bias") == 0 else 0,
            "amd_phase": "unknown",
            "hold_bars": int(exit_idx - i),
            "zone_level": _fin(band.get("level")) or 0.0,
            "trigger": res["trigger"],
        })
        # resume at the exit bar: the next signal enters at exit+1,
        # so positions can never overlap.
        i = exit_idx

    feasible = [t for t in trades if t["oanda_1unit_feasible"]]
    by_session = {}
    for key in ("Asia", "London", "Overlap", "NY"):
        by_session[key] = _summarize(
            [t for t in trades if t["session"] == key], risk_money)
    by_regime = {key: _summarize(
        [t for t in trades if t["regime"] == key], risk_money)
        for key in ("trend", "range")}
    by_direction = {
        "long": _summarize([t for t in trades if t["direction"] == 1],
                           risk_money),
        "short": _summarize([t for t in trades if t["direction"] == -1],
                            risk_money),
    }
    by_half = {
        "first": _summarize(
            [t for t in trades if t["signal_index"] < n // 2],
            risk_money),
        "second": _summarize(
            [t for t in trades if t["signal_index"] >= n // 2],
            risk_money),
    }
    return {
        "preset": {"bias_tf": preset.bias_tf, "zone_tf": preset.zone_tf,
                   "trigger_tf": preset.trigger_tf,
                   "swing_n": preset.swing_n},
        "start_balance": bal,
        "risk_pct": rp,
        "risk_money": risk_money,
        "cost_per_oz": cost_f,
        "slippage_per_oz": slip_f,
        "n_trigger_bars": n,
        "evaluated_bars": evaluated,
        "skipped_gap_out_of_poi": skipped_gap,
        "skipped_bad_stop": skipped_bad_stop,
        "veto_blocked": veto_blocked,
        "veto_enabled": bool(enable_veto),
        "trades": trades,
        "summary": _summarize(trades, risk_money),
        "feasible_1unit": _summarize(feasible, risk_money),
        "by_session": by_session,
        "by_regime": by_regime,
        "by_direction": by_direction,
        "by_half": by_half,
    }


# ------------------------------------------------------------------ report
def _row(label: str, s: dict) -> str:
    pf = "inf" if math.isinf(s["profit_factor"]) else f"{s['profit_factor']:.2f}"
    return (f"| {label} | {s['total_trades']} | {s['win_rate']:.1f} | "
            f"{s['total_R']:+.2f} | {s['avg_R']:+.3f} | "
            f"{s['max_drawdown_R']:.2f} | {pf} | "
            f"${s['dollar_pnl']:+.2f} |")


def format_report(result: dict) -> str:
    p = result["preset"]
    lines = [
        "# GoldenSwing — Multi-TF $12 Backtest",
        "",
        f"**Preset:** {p['bias_tf']} bias / {p['zone_tf']} zones / "
        f"{p['trigger_tf']} trigger (swing_n={p['swing_n']}). "
        f"Trigger bars: {result['n_trigger_bars']:,}, evaluated: "
        f"{result['evaluated_bars']:,}, skipped (gap out of POI): "
        f"{result['skipped_gap_out_of_poi']}, skipped (bad stop): "
        f"{result['skipped_bad_stop']}, hard-veto blocked: "
        f"{result.get('veto_blocked', 0)} "
        f"(veto {'ON' if result.get('veto_enabled', True) else 'OFF'}).",
        "",
        f"**Balance:** ${result['start_balance']:.2f} | "
        f"**Risk:** {result['risk_pct']:.1%} = "
        f"${result['risk_money']:.2f}/trade (fixed, no compounding) | "
        f"**Cost:** ${result['cost_per_oz']:.2f}/oz + "
        f"${result['slippage_per_oz']:.2f} slippage.",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("ALL (fractional-unit R)", result["summary"]),
        _row("OANDA 1-unit feasible", result["feasible_1unit"]),
        "",
        "## By direction (shorts are NOT hidden)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("Long", result["by_direction"]["long"]),
        _row("Short", result["by_direction"]["short"]),
        "",
        "## Both halves (a one-half edge is a regime artifact)",
        "",
        "| Slice | Trades | Win% | Total R | Avg R | MaxDD R | PF | $ P&L |",
        "|---|---|---|---|---|---|---|---|",
        _row("First half", result["by_half"]["first"]),
        _row("Second half", result["by_half"]["second"]),
        "",
        "## By session (UTC)",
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
        "## Honesty notes",
        "",
        "- Fractional-unit R measures STRATEGY quality.  It is not a "
        "claim that OANDA would fill those sizes.",
        "- The OANDA 1-unit feasible subset counts only trades whose "
        "1-oz risk fits the $0.12 budget.  Margin is NOT in that flag: "
        "at 50:1, 1 oz of gold at ~$4000 needs ~$80 margin — a further, "
        "separate blocker on a $12 account.",
        "- `amd_phase` is `unknown` throughout: AMD classification is "
        "not implemented, not faked.",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------- CLI
def load_ohlc_csv(path: str | Path) -> pd.DataFrame:
    """Load an OANDA-style CSV (``ts,open,high,low,close,volume``) with
    a UTC DatetimeIndex."""
    df = pd.read_csv(path)
    if "ts" not in df.columns:
        raise ValueError(f"{path}: no ts column")
    if df.columns.duplicated().any() or any(
            c not in df.columns
            for c in ("open", "high", "low", "close")):
        raise ValueError(f"{path}: frame lacks usable OHLC columns")
    df = df.rename(columns={"ts": "timestamp"})
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True,
                                     errors="coerce")
    df = df[df["timestamp"].notna()].set_index("timestamp")
    # Corrupt bars absent, duplicates keep-last, clock sorted — the
    # loader used to hand inf/inverted bars straight to the engine.
    return _clean_resample_source(df)


def infer_tf(df: pd.DataFrame) -> str:
    """TF name from the median bar interval."""
    if not isinstance(df, pd.DataFrame) or len(df) < 2 \
            or not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("cannot infer TF: no bar clock")
    clock = df[~df.index.duplicated(keep="last")].sort_index()
    clock = clock[clock.index.notna()]
    step = _frame_duration(clock)
    if step is None:
        raise ValueError("cannot infer TF: no positive bar interval")
    minutes = step.total_seconds() / 60.0
    best = min(TF_MINUTES, key=lambda t: abs(TF_MINUTES[t] - minutes))
    if abs(TF_MINUTES[best] - minutes) > 1.0:
        raise ValueError(
            f"cannot infer TF: median bar is {minutes:.1f} minutes")
    return best


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="GoldenSwing multi-TF $12 backtest")
    ap.add_argument("--csv", required=True,
                    help="base OHLC CSV (ts,open,high,low,close,volume)")
    ap.add_argument("--preset", default="swing",
                    choices=sorted(PRESETS),
                    help="preset (default: swing)")
    ap.add_argument("--balance", type=float,
                    default=PAPER_START_BALANCE_12)
    ap.add_argument("--risk-pct", type=float, default=0.01)
    ap.add_argument("--cost-per-oz", type=float, default=0.45)
    ap.add_argument("--slippage-per-oz", type=float, default=0.0)
    ap.add_argument("--no-veto", action="store_true",
                    help="disable the hard veto (before/after comparison)")
    for tf in ("d1", "h4", "m15", "m5", "m1"):
        ap.add_argument(f"--{tf}", default=None,
                        help=f"optional extra {tf.upper()} CSV")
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
        result = run_mtf12_backtest(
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
