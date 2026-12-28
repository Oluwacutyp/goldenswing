"""QM checklist replay on the real export (gold).

Sequenced conviction evidence (goldenswing/playbooks/
qm_checklist.py) vs the current clock-expiry QM population.
Spread $0.24 charged per trade in R inside the live
_simulate (qm_m5 SPREAD/risk, once — this script must not
subtract it again; it did, double-charging 0.48/risk),
stop-first ladder exits, non-overlap by exit bar
(exit_bar_v1), halves by time.  Rows measured before the
single-charge fix are overstated-cost and rows spaced by
max_hold_bars measured a different population; re-run,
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

import importlib.util as _ilu
_spec = _ilu.spec_from_file_location(
    "_overlap_semantics_sibling",
    Path(__file__).resolve().parent / "overlap_semantics.py")
_overlap = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_overlap)
greedy_exit_bar = _overlap.greedy_exit_bar
overlap_fields = _overlap.overlap_fields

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
    "non-overlap by exit bar (exit_bar_v1, greedy once "
    "over the population, subsets inherit kept; "
    "max-hold-spaced rows stale, rerun); filtered/sim-none/"
    "overlap drops counted, never silent; every subset "
    "(clock/conviction/rejection) names its rows and kept "
    "denominators, excluded-valid, invalid and "
    "overlap-dropped qualifiers")


SUBSET_LABELS = (
    "current clock expiry", "conviction>=1", "conviction>=2",
    "conviction>=3", "conviction>=4", "rejection candle",
    "no rejection")


def _classify_subset(row, label, params):
    """qualifying / excluded_valid / invalid for one row.

    Junk conviction/wait/rejection used to read as simply
    below-threshold / no-rejection through NaN comparison
    and truthiness, so the subset denominator silently
    absorbed corrupt rows as honest exclusions.
    """
    if label == "current clock expiry":
        wait = _fin(row.get("wait"))
        limit = _fin(getattr(params, "max_retrace_bars", None))
        if (wait is None or wait < 0 or wait > 1e6
                or wait != int(wait) or limit is None
                or limit < 0 or limit > 1e6
                or limit != int(limit)):
            return "invalid"
        return "qualifying" if wait <= limit else "excluded_valid"
    if label.startswith("conviction>="):
        conv = _fin(row.get("conviction"))
        # Evidence weights sum to single digits; 999 is
        # corrupt, never conviction>=4 qualifying.
        if conv is None or not -10.0 <= conv <= 10.0:
            return "invalid"
        threshold = float(label.rsplit(">=", 1)[1])
        return ("qualifying" if conv >= threshold
                else "excluded_valid")
    if label in ("rejection candle", "no rejection"):
        rej = row.get("rej")
        if type(rej) is not bool and not type(rej) is np.bool_:
            return "invalid"
        want = label == "rejection candle"
        return ("qualifying" if bool(rej) is want
                else "excluded_valid")
    raise ValueError(f"unknown subset {label!r}")


def subset_mask(R, label, params):
    """Strict qualifying mask; invalid rows never qualify."""
    return pd.Series(
        [_classify_subset(row, label, params) == "qualifying"
         for _i, row in R.iterrows()],
        index=R.index, dtype=bool)


def subset_denominators(R_rows, keep_index, params):
    """Per-subset denominator story, rows and kept.

    A conviction>=3 n read alone hid how many kept touches
    it was drawn from, how many qualifiers overlap dropped,
    and how many rows were invalid rather than below the
    threshold.  Every subset reconciles:
    qualifying + excluded_valid + invalid == denominator,
    at both the pre-overlap rows and kept stages.
    """
    if not R_rows.index.is_unique:
        # Keep labels would match every duplicate row and
        # inflate the kept denominator.
        raise ValueError("subset denominators need unique index")
    keep_index = list(keep_index)
    if len(keep_index) != len(set(keep_index)):
        raise ValueError("duplicate keep_index labels")
    keep = set(keep_index)
    if not keep <= set(R_rows.index):
        raise ValueError("keep_index outside rows frame")
    out = {}
    records = list(R_rows.iterrows())
    for label in SUBSET_LABELS:
        counts = {"rows": len(records), "kept": len(keep)}
        for stage, rows in (
                ("rows", records),
                ("kept", [(i, r) for i, r in records
                          if i in keep])):
            for kind in ("qualifying", "excluded_valid",
                         "invalid"):
                counts[f"{stage}_{kind}"] = sum(
                    1 for _i, row in rows
                    if _classify_subset(row, label, params)
                    == kind)
            assert counts[f"{stage}_qualifying"] + counts[
                f"{stage}_excluded_valid"] + counts[
                f"{stage}_invalid"] == counts[stage], (
                label, counts)
        counts["overlap_dropped_qualifying"] = (
            counts["rows_qualifying"]
            - counts["kept_qualifying"])
        assert counts["overlap_dropped_qualifying"] >= 0
        counts["share_of_kept"] = (
            round(counts["kept_qualifying"] / counts["kept"], 4)
            if counts["kept"] else None)
        out[label] = counts
    return out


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
        if type(sim) in (tuple, list) and len(sim) >= 5 \
                and type(sim[4]) in _NP_INT:
            sim = (*sim[:4], int(sim[4]), *sim[5:])
        if (type(sim) not in (tuple, list) or len(sim) < 5
                or type(sim[4]) is not int
                or not tc.touch_index <= sim[4] < len(df)):
            # Exit bar is the overlap basis; a junk exit
            # cannot be spaced on a max-hold proxy instead.
            sim_none += 1
            continue
        rows.append({"touch": tc.touch_index, "exit": sim[4],
                         "dir": tc.direction,
                         "time": df.index[tc.touch_index],
                         "r": sim[3],  # net: _simulate charged SPREAD/risk
                         "wait": tc.touch_index - tc.break_index,
                         "qm_level": tc.qm_level, "_tc": tc})
    R = pd.DataFrame(rows, columns=[
        "touch", "exit", "dir", "time", "r", "wait",
        "qm_level", "_tc", "conviction", "rej"])
    if not len(R):
        accounting = {
            "touches": len(touches), "filtered": filtered,
            "sim_none_censored": sim_none, "rows": 0,
            "overlap_dropped": 0, "kept": 0,
            **overlap_fields(
                "population_once_subsets_inherit", "exit_bar_v1"),
            "spread_price": 0.24, "spread_source": "hardcoded_flat_assumed_unbound_not_per_bar_measured",
            "subsets": subset_denominators(R, [], params)}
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
    # Non-overlap by actual exit bar (exit_bar_v1), the
    # same rule validity/candles use; max-hold spacing
    # dropped already-exited trades and was not comparable.
    keep = greedy_exit_bar([
        (int(row.touch), int(row.exit), i)
        for i, row in R.iterrows()])
    accounting = {
        "touches": len(touches), "filtered": filtered,
        "sim_none_censored": sim_none, "rows": len(rows),
        "overlap_dropped": len(rows) - len(keep),
        "kept": len(keep),
        **overlap_fields("population_once_subsets_inherit", "exit_bar_v1"),
        "spread_price": 0.24, "spread_source": "hardcoded_flat_assumed_unbound_not_per_bar_measured",
        "subsets": subset_denominators(R, keep, params)}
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


_NP_INT = (np.int8, np.int16, np.int32, np.int64,
           np.uint8, np.uint16, np.uint32, np.uint64)
_NP_NUM = _NP_INT + (np.float16, np.float32, np.float64)


def _fin(x):
    """Finite float or None; exact plain/numpy numbers only — a
    float subclass lies through __float__ (stored -5 claims
    +999) and can flip between check and use (scripts7c).
    Real numpy scalar classes only: a fake class named
    numpy.float64 is not a measurement."""
    if type(x) in (int, float):
        v = float(x)
    elif type(x) in _NP_NUM:
        v = float(x.item())
    else:
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return (type(d) is int or type(d) in _NP_INT) and int(d) in (1, -1)


def _idx_ok(i, n):
    return ((type(i) is int or type(i) in _NP_INT)
            and 0 <= int(i) < n)

def _denominator_suffix(subset):
    if not isinstance(subset, dict):
        return ""
    return (
        f" qualifying={subset.get('kept_qualifying')} "
        f"of_kept={subset.get('kept')} "
        f"share_of_kept={subset.get('share_of_kept')} "
        f"excluded_valid={subset.get('kept_excluded_valid')} "
        f"classification_invalid={subset.get('kept_invalid')} "
        f"rows_qualifying={subset.get('rows_qualifying')} "
        f"of_rows={subset.get('rows')} "
        f"overlap_dropped_qualifying="
        f"{subset.get('overlap_dropped_qualifying')}")


def stats(R, label, subset=None):
    _clean, _nf, _cen = _finite_rs(
        list(R.r) if len(R) and "r" in R else [])
    suffix = _denominator_suffix(subset)
    _times = pd.Series(pd.to_datetime(
        [t if type(t) is str or hasattr(t, "year") else None
         for t in (R.time if "time" in R else [])],
        errors="coerce"), index=R.index)
    _invalid_time = int(_times.isna().sum())
    if not _clean:
        print(f"{label:28s} n=0 INCONCLUSIVE rows={len(R)} "
              f"nonfinite={_nf} censored={_cen} "
              f"invalid_time={_invalid_time}{suffix}")
        return 0
    R = R[[_fin(v) is not None and abs(_fin(v)) <= 1e6
           for v in R.r]]
    R = R.assign(time=_times.loc[R.index])
    valid_time = R.time.notna()
    invalid_time = int((~valid_time).sum())
    Rt = R[valid_time]
    mid = Rt.time.median() if len(Rt) else None
    h1 = Rt[Rt.time < mid] if len(Rt) else Rt
    h2 = Rt[Rt.time >= mid] if len(Rt) else Rt
    _loss = abs(R.r[R.r < 0].sum())
    pf = (R.r[R.r > 0].sum() / _loss) if _loss else None
    pf_s = f"{pf:.2f}" if pf is not None else "n/a"
    h1_s = f"{h1.r.mean():+.3f}" if len(h1) else "n/a"
    h2_s = f"{h2.r.mean():+.3f}" if len(h2) else "n/a"
    print(f"{label:28s} n={len(R):4d} exp={R.r.mean():+.3f} "
          f"PF={pf_s} tot={R.r.sum():+7.1f} "
          f"H1(n={len(h1)})={h1_s} H2(n={len(h2)})={h2_s} "
          f"invalid_time={invalid_time} "
          f"nonfinite={_nf} censored={_cen}{suffix}")
    return len(R)


def main() -> int:
    total = 0
    print(f"population basis: {POPULATION_BASIS}")
    print("spread basis: flat $0.24 hardcoded assumed "
          "unbound not per-bar measured, charged once in "
          "_simulate; overlap exit_bar_v1 population-once, "
          "subsets inherit")
    print("rows measured before the single-charge fix are "
          "stale; this rerun supersedes them, never adjust.")
    for tf, params in (("M15", M15_PARAMS), ("M5", M5_PARAMS)):
        R, accounting = population_with_accounting(tf, params)
        print(f"\n=== {tf} QM checklist (1.5R floor, non-overlap) ===")
        print(f"population {tf}: {accounting}")
        total += stats(R, "ALL touches", subset={
            "kept_qualifying": len(R),
            "kept": accounting["kept"],
            "share_of_kept": 1.0 if len(R) else None,
            "kept_excluded_valid": 0, "kept_invalid": 0,
            "rows_qualifying": accounting["rows"],
            "rows": accounting["rows"],
            "overlap_dropped_qualifying":
                accounting["overlap_dropped"]}) or 0
        for label in SUBSET_LABELS:
            sub = R[subset_mask(R, label, params)]
            subset = accounting["subsets"][label]
            assert len(sub) == subset["kept_qualifying"], (
                label, len(sub), subset)
            stats(sub, label, subset=subset)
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
