"""MACD Momentum Entry Engine replay — owner-shared 2026-12-12.

Measures the port (goldenswing/playbooks/macd_momentum.py) on the
real MT5 export with the owner's method as the PRIMARY
configuration (H1+M15 EMA200 direction gate + M1 retest entries +
fixed-pips ladder), plus labelled ablations: bias on/off, retest
on/off, fixed-pips vs ATR risk model, M5/M15 entries as secondary
context.  Corrected spread $0.24/trade charged in R.  No parameter
is tuned: every number is the source default or a labelled
ablation/variant.

Usage:
  python scripts/macd_momentum_replay.py [export_dir] [out_json]
"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.playbooks.macd_momentum import (
    DEFAULT_PARAMS,
    bias_series,
    compute_indicators,
    retest_series,
    run_machine,
)
from goldenswing.reader.session_timeframes import session_of

# Defaults only: argv is parsed in main(), never captured at
# import time (under pytest argv[1] is a test path, and a later
# main() would have written to a pytest argument).
EXPORT = Path("~/workspace/gs-mt5-export-20261211").expanduser()
OUT = None


def load(tf: str) -> pd.DataFrame:
    df = pd.read_csv(EXPORT / f"mt5-{tf}-20251201-20261211.csv",
                     parse_dates=["time"])
    df = df.set_index("time").sort_index()
    # 11 duplicated M1 timestamps in the export; keep the last.
    return df[~df.index.duplicated(keep="last")]



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf are dropped and counted, never coerced into
    expectancy or PF; None (invalid/timeout simulate) is censored,
    counted, never silently vanished from the denominator story.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        if isinstance(r, (bool, str)) or type(r).__name__ == "bool_":
            nonfinite += 1
            continue
        try:
            v = float(r)
        except (TypeError, ValueError):
            nonfinite += 1
            continue
        if not _isfinite(v) or abs(v) > 1e6:
            # |R|>1e6 is corrupt, not expectancy; it also
            # overflowed total/PF to inf in JSON reports.
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; bool/str never coerced."""
    if isinstance(x, (bool, str)) or type(x).__name__ == "bool_":
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return type(d).__name__ in ("int", "int64", "int32") and int(d) in (1, -1)


def _idx_ok(i, n):
    return (type(i).__name__ in ("int", "int64", "int32")
            and 0 <= int(i) < n)

def cells(trades: list[dict]) -> dict:
    _clean, _nf, _cen = _finite_rs(
        [t.get("r_net") for t in trades or []])
    n = len(_clean)
    if not n:
        return {"n": 0, "nonfinite": _nf, "censored": _cen}
    r = np.array(_clean)
    wins = r[r > 0]
    losses = r[r <= 0]
    curve = np.cumsum(r)
    dd = float(np.max(np.maximum.accumulate(curve) - curve)) \
        if n else 0.0
    return {
        "n": n, "nonfinite": _nf, "censored": _cen, "win_rate": round(len(wins) / n, 3),
        "total_r": round(float(r.sum()), 2),
        "expectancy": round(float(r.mean()), 3),
        "pf": round(float(wins.sum() / abs(losses.sum())), 2)
        if len(losses) and losses.sum() else None,
        "max_dd_r": round(dd, 2),
        "avg_win": round(float(wins.mean()), 3) if len(wins) else None,
        "avg_loss": round(float(losses.mean()), 3)
        if len(losses) else None,
    }


def run_config(df, h1, m15, *, bias_on, retest_on, risk_model,
               entry_minutes, retest_window=30):
    p = replace(DEFAULT_PARAMS, risk_model=risk_model)
    o, h, l, c = (df[k].to_numpy(dtype=float)
                  for k in ("open", "high", "low", "close"))
    ind = compute_indicators(o, h, l, c, p)
    bias = bias_series(df, h1, m15, entry_minutes) if bias_on else None
    rl = rs = None
    if retest_on:
        rl, rs = retest_series(o, h, l, c, ind["atr"],
                               window=retest_window)
    res = run_machine(o, h, l, c, p, bias=bias, retest_long=rl,
                      retest_short=rs, ind=ind)
    for tr in res["trades"]:
        tr["ts"] = str(df.index[tr["signal_idx"]])
        tr["session"] = session_of(df.index[tr["signal_idx"]])[0]
    return res


def split(trades, key):
    groups: dict[str, list] = {}
    for t in trades:
        groups.setdefault(str(key(t)), []).append(t)
    return {k: cells(v) for k, v in sorted(groups.items())}


def main(argv=None) -> int:
    global EXPORT, OUT
    import argparse
    ap = argparse.ArgumentParser(
        description="MACD momentum replay [export_dir] [out_json]")
    ap.add_argument("export_dir", nargs="?", type=Path,
                    default=EXPORT)
    ap.add_argument("out_json", nargs="?", type=Path, default=None)
    args = ap.parse_args(argv)
    if args.out_json is not None and (
            args.out_json.is_symlink()
            or (args.out_json.exists()
                and not args.out_json.is_file())):
        print(f"out {args.out_json} is a symlink/non-regular "
              "file — refusing", file=sys.stderr)
        return 2
    EXPORT, OUT = args.export_dir, args.out_json
    frames = {tf: load(tf) for tf in ("M1", "M5", "M15", "H1")}
    if any(not len(df) for df in frames.values()):
        print("INCONCLUSIVE: an export frame is empty")
        return 3
    h1, m15 = frames["H1"], frames["M15"]
    report: dict = {
        "export": str(EXPORT),
        "frames": {tf: {"bars": len(df),
                        "from": str(df.index[0]),
                        "to": str(df.index[-1])}
                   for tf, df in frames.items()},
        "configs": {},
    }
    print("frames:", report["frames"])

    def add(name, tf, minutes, **kw):
        res = run_config(frames[tf], h1, m15,
                         entry_minutes=minutes, **kw)
        trades = res["trades"]
        floor_pass = [t for t in trades if t["atr"] > 0
                      and t["stop_dist"] / t["atr"] >= 0.5
                      and abs(t["targets"][0] - t["entry"])
                      / t["atr"] >= 1.0]
        report["configs"][name] = {
            "cells": cells(trades),
            "floor_pass": cells(floor_pass),
            "floor_refused_n": len(trades) - len(floor_pass),
            "median_atr": round(float(np.median(
                [t["atr"] for t in trades])), 2) if trades else None,
            "open_at_end": res["open_trade"] is not None,
            "signals": len(res["signals"]),
        }
        print(f"{name:44s}", report["configs"][name]["cells"])
        return res

    # Primary + ablations on M1.
    primary = add("M1 PRIMARY bias+retest fixed",
                  "M1", 1, bias_on=True, retest_on=True,
                  risk_model="XAUUSD Fixed Pips")
    add("M1 bias+retest ATR", "M1", 1, bias_on=True, retest_on=True,
        risk_model="ATR Based")
    add("M1 bias only fixed", "M1", 1, bias_on=True,
        retest_on=False, risk_model="XAUUSD Fixed Pips")
    add("M1 retest only fixed", "M1", 1, bias_on=False,
        retest_on=True, risk_model="XAUUSD Fixed Pips")
    add("M1 engine-only fixed (script defaults)", "M1", 1,
        bias_on=False, retest_on=False,
        risk_model="XAUUSD Fixed Pips")
    add("M1 engine-only ATR", "M1", 1, bias_on=False,
        retest_on=False, risk_model="ATR Based")
    add("M1 PRIMARY retest-window-15 variant", "M1", 1,
        bias_on=True, retest_on=True,
        risk_model="XAUUSD Fixed Pips", retest_window=15)
    add("M1 PRIMARY retest-window-60 variant", "M1", 1,
        bias_on=True, retest_on=True,
        risk_model="XAUUSD Fixed Pips", retest_window=60)
    # Secondary clocks.
    for tf, minutes in (("M5", 5), ("M15", 15)):
        add(f"{tf} bias+retest fixed", tf, minutes, bias_on=True,
            retest_on=True, risk_model="XAUUSD Fixed Pips")
        add(f"{tf} bias+retest ATR", tf, minutes, bias_on=True,
            retest_on=True, risk_model="ATR Based")
        add(f"{tf} engine-only fixed", tf, minutes, bias_on=False,
            retest_on=False, risk_model="XAUUSD Fixed Pips")

    # Primary splits.
    trades = primary["trades"]
    mid = len(trades) // 2
    report["primary_splits"] = {
        "grade": split(trades, lambda t: t["grade"]),
        "a_plus_vs_rest": split(
            trades, lambda t: "A+" if t["grade"] == "A+" else "rest"),
        "setup_type": split(trades, lambda t: t["setup_type"]),
        "session": split(trades, lambda t: t["session"]),
        "direction": split(
            trades, lambda t: "long" if t["direction"] == 1
            else "short"),
        "exit_reason": split(trades, lambda t: t["exit_reason"]),
        "halves_by_trade_count": {
            "H1": cells(trades[:mid]), "H2": cells(trades[mid:])},
        "score_band": split(
            trades, lambda t: "85+" if t["score"] >= 85 else
            "75-85" if t["score"] >= 75 else "<75"),
    }
    # Geometry-floor admission on the primary (inv>=0.5x, TP1>=1x).
    floor_pass = [t for t in trades if t["atr"] > 0
                  and t["stop_dist"] / t["atr"] >= 0.5
                  and abs(t["targets"][0] - t["entry"]) / t["atr"]
                  >= 1.0]
    report["primary_floor"] = {
        "pass": cells(floor_pass),
        "refused_n": len(trades) - len(floor_pass),
        "median_atr": round(float(np.median(
            [t["atr"] for t in trades])), 2) if trades else None,
    }
    days = max(1, (frames["M1"].index[-1]
                   - frames["M1"].index[0]).days)
    report["primary_character"] = {
        "signals_per_calendar_day": round(
            len(primary["signals"]) / days, 2),
        "a_plus_share": round(
            sum(1 for t in trades if t["grade"] == "A+")
            / max(1, len(trades)), 3),
        "tp3_rate": round(
            sum(1 for t in trades if t["exit_reason"] == "TP3")
            / max(1, len(trades)), 3),
        "tp3_rate_a_plus": round(
            sum(1 for t in trades if t["grade"] == "A+"
                and t["exit_reason"] == "TP3")
            / max(1, sum(1 for t in trades
                         if t["grade"] == "A+")), 3),
    }
    print(json.dumps(report["primary_splits"], indent=1, allow_nan=False))
    print("floor:", report["primary_floor"])
    print("character:", report["primary_character"])
    if OUT:
        if OUT.is_symlink() or (OUT.exists() and not OUT.is_file()):
            raise SystemExit(f"refusing symlinked report path: {OUT}")
        OUT.write_text(json.dumps(report, indent=1, default=str, allow_nan=False))
        print("wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
