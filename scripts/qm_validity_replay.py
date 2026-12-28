"""QM clock-expiry vs conviction-validity replay (real export).

Before: legacy bar-count expiries (max_pattern / max_retrace /
max_hold timeout).  After: continuous conviction re-judgment
(execution/validity.py organ, age weight 0.0) in the QM engine.
Spread $0.24 charged per trade in R inside the live
_simulate (qm_m5 SPREAD/risk, once — this script must not
subtract it again; it did, double-charging 0.48/risk),
stop-first ladder exits, non-overlap headline, halves by time.
Reports written before the fix are overstated-cost; re-run,
never adjust.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.playbooks.qm_m5 import M5_PARAMS, _QMEngine, _simulate
from goldenswing.playbooks.qm_m15 import M15_PARAMS

EXP = Path.home() / "workspace/gs-mt5-export-20261211"


def load(tf):
    """Export frame, validated (scripts8b): duplicate/conflicting,
    unsorted or future stamps, NaN/impossible OHLC and a respelled
    tf interpolated into the path used to measure as history."""
    import stat as _stat
    if type(tf) is not str or tf not in ("M5", "M15"):
        raise ValueError(f"unknown timeframe {tf!r}")
    src = EXP / f"mt5-{tf}-20251201-20261211.csv"
    if src.is_symlink() or not _stat.S_ISREG(src.lstat().st_mode):
        raise ValueError(f"{tf}: not a regular export file")
    df = pd.read_csv(src, parse_dates=["time"])
    # scripts9b: pandas mangles a duplicate header to close.1,
    # so duplicated() never fired — the impostor first close,
    # a respelled/homoglyph twin, or a secret-shaped extra
    # column measured beside the honest series.  Exact export
    # columns only.
    if not {"time", "open", "high", "low", "close"} <= set(
            df.columns) or not set(df.columns) <= {
            "time", "open", "high", "low", "close", "volume",
            "real_volume", "spread"}:
        raise ValueError(f"{tf}: missing/duplicate/extra columns")
    times = pd.DatetimeIndex(pd.to_datetime(df["time"], utc=True))
    if (not len(df) or times.has_duplicates
            or not times.is_monotonic_increasing
            or times.isna().any()
            or times.max() + pd.Timedelta(minutes={"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf])
            > pd.Timestamp.now(tz="UTC")):
        raise ValueError(f"{tf}: duplicate/unsorted/future stamps")
    vals = df[["open", "high", "low", "close"]].to_numpy(
        dtype=float)
    if (not np.isfinite(vals).all() or (vals <= 0).any()
            or (vals[:, 1] < vals[:, [0, 2, 3]].max(axis=1)).any()
            or (vals[:, 2] > vals[:, [0, 1, 3]].min(axis=1)).any()):
        raise ValueError(f"{tf}: impossible OHLC")
    # scripts9b: foreign-scale tape (EURUSD ~1.08, BTC ~90000)
    # in a gold file, bars of another timeframe wearing this
    # filename (spacing median/min), and a forming last bar
    # (close still future) are not this measurement.
    _tf_min = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf]
    _steps = sorted(
        s / 60.0 for s in times.to_series().diff(
        ).dt.total_seconds().dropna())
    if (vals < 50).any() or (vals > 20000).any() or (
            len(_steps) >= 19 and (_steps[0] < _tf_min or (
                _steps[len(_steps) // 2] if len(_steps) % 2 else
                (_steps[len(_steps) // 2 - 1]
                 + _steps[len(_steps) // 2]) / 2) != _tf_min)):
        raise ValueError(f"{tf}: foreign-scale or wrong-spacing bars")
    df = df.assign(time=times.tz_localize(None))
    return df.set_index("time")


POPULATION_BASIS = (
    "QM touches per timeframe under clock vs conviction "
    "expiry, spread $0.24 charged once inside _simulate, "
    "non-overlap by exit bar, halves by bar count; "
    "sim-none censored and overlap drops counted, "
    "never silent")


def run(df, params):
    trades, engine, _accounting = run_with_accounting(
        df, params)
    return trades, engine


def run_with_accounting(df, params):
    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    engine = _QMEngine(params)
    trades = []
    touches = sim_none = 0
    for t in range(len(df)):
        for touch in engine.process(o, h, low, c, t, collect=True):
            touches += 1
            sim = _simulate(touch, o, h, low, c)
            if sim is None:
                sim_none += 1
                continue
            _entry, _stop, _target, r, exit_idx, reason = sim
            r_net = r  # net: _simulate charged SPREAD/risk
            trades.append({
                "touch": touch.touch_index, "exit": exit_idx,
                "r": r_net, "reason": reason,
                "wait_pattern": touch.break_index - touch.p0_index,
                "wait_retrace": touch.touch_index - touch.break_index,
                "hold": exit_idx - touch.touch_index,
                "conviction": getattr(touch, "validity_conviction",
                                      None),
            })
    accounting = {"touches": touches,
                  "sim_none_censored": sim_none,
                  "trades": len(trades)}
    assert touches == sim_none + len(trades), accounting
    return trades, engine, accounting



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying subclasses are dropped and counted,
    never coerced into expectancy or PF; None (invalid/timeout
    simulate) is censored, counted, never silently vanished
    from the denominator story.  |R|>1e6 is corrupt.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        v = _fin(r)
        if v is None or abs(v) > 1e6:
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; exact plain/numpy numbers only — a
    float subclass lies through __float__ (stored -5 claims
    +999) and can flip between check and use (scripts7c)."""
    if type(x).__module__ not in ("builtins", "numpy") \
            or type(x).__name__ not in (
                "int", "float", "int64", "int32",
                "float64", "float32"):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return (type(d).__module__ in ("builtins", "numpy") and type(d).__name__ in ("int", "int64", "int32")) and int(d) in (1, -1)


def _idx_ok(i, n):
    return ((type(i).__module__ in ("builtins", "numpy") and type(i).__name__ in ("int", "int64", "int32"))
            and 0 <= int(i) < n)

def stats(trades, n_bars):
    if type(n_bars).__name__ not in ("int", "int64", "int32") \
            or int(n_bars) <= 0:
        n_bars = 0
    _raw = list(trades or [])
    trades = [tr for tr in _raw
              if isinstance(tr, dict)
              and _idx_ok(tr.get("touch"), 10 ** 18)
              and _idx_ok(tr.get("exit"), 10 ** 18)]
    # non-overlap: next touch strictly after previous exit
    kept, last_exit = [], -1
    for tr in sorted(trades, key=lambda x: x["touch"]):
        if tr["touch"] > last_exit:
            kept.append(tr)
            last_exit = tr["exit"]
    def agg(rows):
        _clean, _nf, _cen = _finite_rs([x.get("r") for x in rows])
        if not _clean:
            return {"n": 0, "nonfinite": _nf, "censored": _cen}
        rs = np.array(_clean)
        wins = rs[rs > 0].sum()
        losses = -rs[rs < 0].sum()
        return {"n": len(_clean), "nonfinite": _nf,
                "censored": _cen, "exp_r": round(float(rs.mean()), 4),
                "total_r": round(float(rs.sum()), 2),
                "pf": round(float(wins / losses), 3) if losses else None,
                "win": round(float((rs > 0).mean()), 3)}
    mid = n_bars // 2 if n_bars else 10 ** 18
    out = {"all": agg(kept),
           "half1": agg([x for x in kept if x["touch"] < mid]),
           "half2": agg([x for x in kept if x["touch"] >= mid]),
           "valid_trades": len(trades),
           "invalid_rows_dropped": len(_raw) - len(trades),
           "kept_nonoverlap": len(kept),
           "overlap_dropped": len(trades) - len(kept)}
    if kept:
        out["wait_retrace_max"] = max((x.get("wait_retrace") or 0) for x in kept)
        out["wait_pattern_max"] = max((x.get("wait_pattern") or 0) for x in kept)
        out["hold_max"] = max((x.get("hold") or 0) for x in kept)
        reasons = {}
        for x in kept:
            reasons[x.get("reason", "?")] = reasons.get(x.get("reason", "?"), 0) + 1
        out["exit_reasons"] = reasons
    return out


def main():
    result = {"_population_basis": POPULATION_BASIS,
              "_stale_basis": (
                  "reports before the single-charge fix are "
                  "overstated-cost; superseded by rerun, "
                  "never adjusted")}
    for tf, params in (("M5", M5_PARAMS), ("M15", M15_PARAMS)):
        df = load(tf)
        for label, p in (
                ("clock", dataclasses.replace(params,
                                              clock_expiry=True)),
                ("conviction", dataclasses.replace(
                    params, clock_expiry=False))):
            trades, engine, accounting = \
                run_with_accounting(df, p)
            s = stats(trades, len(df))
            s["population"] = accounting
            s["deaths"] = getattr(engine, "deaths_total", 0)
            death_reasons = {}
            for d in getattr(engine, "deaths", []):
                k = d.get("stage", "?")
                death_reasons[k] = death_reasons.get(k, 0) + 1
            s["death_stages_journaled_sample"] = death_reasons
            result[f"{tf}_{label}"] = s
            print(tf, label, json.dumps(s, allow_nan=False), flush=True)
    if not sum(v.get("all", {}).get("n", 0) for v in result.values() if isinstance(v, dict)):
        print("INCONCLUSIVE: zero measured sample — "
              "report not overwritten")
        return 3
    out = Path.home() / "workspace/gs-qm-validity-verify"
    if out.is_symlink() or (out / "replay.json").is_symlink() or ((out / "replay.json").exists() and not (out / "replay.json").is_file()):
        raise SystemExit(f"refusing symlinked report path: {out}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "replay.json").write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    print("wrote", out / "replay.json")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: qm_validity_replay.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: qm_validity_replay.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
