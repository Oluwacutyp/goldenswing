"""QM checklist replay on the real export (gold).

Sequenced conviction evidence (goldenswing/playbooks/
qm_checklist.py) vs the current clock-expiry QM population.
Spread $0.24 charged per trade in R inside the live
_simulate (qm_m5 SPREAD/risk, once — this script must not
subtract it again; it did, double-charging 0.48/risk),
stop-first ladder exits, non-overlap headline, halves by time.
Rows measured before the fix are overstated-cost; re-run,
never adjust.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_at
from goldenswing.playbooks.qm_checklist import checklist_evidence
from goldenswing.playbooks.qm_m5 import M5_PARAMS, _QMEngine, _simulate
from goldenswing.playbooks.qm_m15 import M15_PARAMS

EXP = Path.home() / "workspace/gs-mt5-export-20261211"


def load(tf):
    """Export frame, validated (scripts8b): duplicate/conflicting,
    unsorted or future stamps, NaN/impossible OHLC and a respelled
    tf interpolated into the path used to measure as history."""
    import stat as _stat
    if type(tf) is not str or tf not in ("M5", "M15", "H1", "H4"):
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


def htf_bias(df_htf, times):
    c = df_htf["close"].to_numpy(float)
    s = pd.Series(c).rolling(50).mean().to_numpy()
    pos = np.searchsorted(df_htf.index.values, times.values,
                          side="right") - 2  # last closed bar
    pos = np.maximum(pos, 0)
    return np.array([0 if np.isnan(s[p]) else (1 if c[p] > s[p] else -1)
                     for p in pos])


def h4_level_near(df_h4, times, levels, dirs):
    h = df_h4["high"].to_numpy(float)
    low = df_h4["low"].to_numpy(float)
    c = df_h4["close"].to_numpy(float)
    out = []
    for t, lev, d in zip(times, levels, dirs):
        p = np.searchsorted(df_h4.index.values, np.datetime64(t),
                            side="right") - 2
        if p < 25:
            out.append(False)
            continue
        atr = atr_at(h, low, c, p, 14)
        swings = []
        for i in range(max(3, p - 20), p - 2):
            if d == 1 and low[i] == min(low[i - 3:i + 4]):
                swings.append(low[i])
            if d == -1 and h[i] == max(h[i - 3:i + 4]):
                swings.append(h[i])
        out.append(atr > 0 and any(abs(lev - s) <= 0.48 * atr
                                   for s in swings))
    return np.array(out)


POPULATION_BASIS = (
    "QM touches, clock-expiry params widened "
    "(max_pattern/max_retrace=inf), min_target_r=1.5 floor, "
    "spread $0.24 charged once inside _simulate, "
    "non-overlap by max_hold_bars; filtered/sim-none/"
    "overlap drops counted, never silent")


def population(tf, params):
    R, _accounting = population_with_accounting(tf, params)
    return R


def population_with_accounting(tf, params):
    df = load(tf)
    o, h, low, c = [df[x].to_numpy(float)
                    for x in ("open", "high", "low", "close")]
    p = dataclasses.replace(params, max_pattern_bars=10 ** 9,
                            max_retrace_bars=10 ** 9, min_target_r=1.5)
    eng = _QMEngine(p)
    touches = []
    for t in range(len(df)):
        touches += eng.process(o, h, low, c, t, collect=True)
    rows = []
    filtered = sim_none = 0
    for tc in touches:
        if (_fin(tc.target_r) is None or tc.target_r < 1.5
                or _fin(tc.risk) is None or tc.risk <= 0
                or not _dir_ok(tc.direction)):
            filtered += 1
            continue
        sim = _simulate(dataclasses.replace(tc, min_target_r=1.5),
                        o, h, low, c)
        if sim is None:
            # Censored (invalid/timeout/data-end): counted in
            # the denominator story, never vanished.
            sim_none += 1
            continue
        rows.append({"touch": tc.touch_index, "dir": tc.direction,
                         "time": df.index[tc.touch_index],
                         "r": sim[3],  # net: _simulate charged SPREAD/risk
                         "wait": tc.touch_index - tc.break_index,
                         "qm_level": tc.qm_level, "_tc": tc})
    R = pd.DataFrame(rows, columns=[
        "touch", "dir", "time", "r", "wait", "qm_level",
        "_tc", "conviction", "rej"])
    if not len(R):
        accounting = {
            "touches": len(touches), "filtered": filtered,
            "sim_none_censored": sim_none, "rows": 0,
            "overlap_dropped": 0, "kept": 0}
        assert accounting["touches"] == (
            filtered + sim_none), accounting
        return R, accounting
    h4b = htf_bias(load("H4"), R["time"])
    h1b = htf_bias(load("H1"), R["time"])
    agree = np.where((h4b == R.dir) & (h1b == R.dir), R.dir,
                     np.where((h4b == -R.dir) & (h1b == -R.dir),
                              -R.dir, 0))
    lvl = h4_level_near(load("H4"), R["time"],
                        R.qm_level.to_numpy(), R.dir.to_numpy())
    conv, rej = [], []
    for (_, row), ab, lv in zip(R.iterrows(), agree, lvl):
        ev = checklist_evidence(row._tc, o, h, low, c,
                                timestamp=row.time, htf_bias=int(ab),
                                h4_level=bool(lv))
        conv.append(ev["conviction"])
        rej.append(ev["rejection"])
    R["conviction"] = conv
    R["rej"] = rej
    # non-overlap by hold bars
    hold = params.max_hold_bars
    keep, last = [], -1
    for i, row in R.sort_values("touch").iterrows():
        if row.touch > last:
            keep.append(i)
            last = row.touch + hold
    accounting = {
        "touches": len(touches), "filtered": filtered,
        "sim_none_censored": sim_none, "rows": len(rows),
        "overlap_dropped": len(rows) - len(keep),
        "kept": len(keep)}
    assert accounting["touches"] == (
        filtered + sim_none + len(rows)), accounting
    assert len(rows) == len(keep) + accounting[
        "overlap_dropped"], accounting
    return R.loc[keep], accounting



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

def stats(R, label):
    _clean, _nf, _cen = _finite_rs(
        list(R.r) if len(R) and "r" in R else [])
    if not _clean:
        print(f"{label:28s} n=0 INCONCLUSIVE nonfinite={_nf} "
              f"censored={_cen}")
        return 0
    R = R[[_fin(v) is not None for v in R.r]]
    mid = R.time.median()
    h1, h2 = R[R.time < mid], R[R.time >= mid]
    _loss = abs(R.r[R.r < 0].sum())
    pf = (R.r[R.r > 0].sum() / _loss) if _loss else None
    pf_s = f"{pf:.2f}" if pf is not None else "n/a"
    h1_s = f"{h1.r.mean():+.3f}" if len(h1) else "n/a"
    h2_s = f"{h2.r.mean():+.3f}" if len(h2) else "n/a"
    print(f"{label:28s} n={len(R):4d} exp={R.r.mean():+.3f} "
          f"PF={pf_s} tot={R.r.sum():+7.1f} "
          f"H1={h1_s} H2={h2_s} "
          f"nonfinite={_nf}")
    return len(R)


def main() -> int:
    total = 0
    print(f"population basis: {POPULATION_BASIS}")
    print("rows measured before the single-charge fix are "
          "stale; this rerun supersedes them, never adjust.")
    for tf, params in (("M15", M15_PARAMS), ("M5", M5_PARAMS)):
        R, accounting = population_with_accounting(tf, params)
        print(f"\n=== {tf} QM checklist (1.5R floor, non-overlap) ===")
        print(f"population {tf}: {accounting}")
        total += stats(R, "ALL touches") or 0
        stats(R[R.wait <= params.max_retrace_bars], "current clock expiry")
        for th in (1, 2, 3, 4):
            stats(R[R.conviction >= th], f"conviction>={th}")
        stats(R[R.rej], "rejection candle")
        stats(R[~R.rej], "no rejection")
    if not total:
        print("INCONCLUSIVE: no QM touches on either timeframe")
        return 3
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: qm_checklist_replay.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: qm_checklist_replay.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
