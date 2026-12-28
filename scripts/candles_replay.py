"""Candlestick library as conviction evidence, per timeframe.

Owner sheet 2026-12-12; blanket confirmation already measured
dead — here every pattern family is measured as EVIDENCE inside
composed contexts, on EVERY clock (M5/M15/H1/H4/D1), because a
pattern's value is timeframe-specific:

- bias context: HTF bias (next clock up, SMA50, last closed
  bar) defines direction; decision bars trade WITH bias at the
  next open.  Pattern aligned/against at the decision bar vs
  the no-pattern baseline = marginal contribution.
- pullback context: same, restricted to price within 0.5 ATR
  of the TF's EMA50 (retest character).
- QM context (M5/M15): patterns completing at the QM touch
  bar, aligned/against vs all touches (live _simulate exits;
  its R is already net of the $0.24 spread charged inside
  _simulate — measure_qm subtracted it again
  (double-charging 0.48/risk); QM rows measured before the fix are
  overstated-cost and rows spaced by max_hold_bars measured
  a different population, re-run never adjust. Bias/pullback rows
  use this script's own exit walk and charge SPREAD once).

Unified exits for bias/pullback: stop 1.0x Wilder ATR14,
target 1.5R, hold 48 bars, stop-first, spread $0.24 charged
in R.  Non-overlap by actual exit bar (exit_bar_v1,
greedy per subset bucket; fixed-hold-spaced rows stale,
rerun).  Halves by time.

Pre-declared earn rule (bias context headline): n>=30,
delta vs baseline >= +0.08R, both halves exp > 0, and
aligned beats against (directional separation).
Invert: n>=30, delta <= -0.08R.  Else noise/thin.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.live.candle_taxonomy import patterns_at

import importlib.util as _ilu
_spec = _ilu.spec_from_file_location(
    "_overlap_semantics_sibling",
    Path(__file__).resolve().parent / "overlap_semantics.py")
_overlap = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_overlap)
greedy_exit_bar = _overlap.greedy_exit_bar
overlap_fields = _overlap.overlap_fields

EXP = Path.home() / "workspace/gs-mt5-export-20261211"
SPREAD = 0.24
HOLD = 48
LADDER = {"M5": "M15", "M15": "H1", "H1": "H4", "H4": "D1",
          "D1": "D1"}


def load(tf):
    """Export frame, validated (scripts8b): duplicate/conflicting,
    unsorted or future stamps, NaN/impossible OHLC and a respelled
    tf interpolated into the path used to measure as history."""
    import stat as _stat
    if type(tf) is not str or tf not in ("M5", "M15", "H1", "H4", "D1"):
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


def bias_series(tf, df):
    """HTF SMA50 bias at each bar of df (last CLOSED HTF bar)."""
    htf = load(LADDER[tf])
    c = htf["close"].to_numpy(float)
    sma = pd.Series(c).rolling(50).mean().to_numpy()
    pos = np.searchsorted(htf.index.values, df.index.values,
                          side="right") - 2
    out = np.zeros(len(df), dtype=int)
    ok = (pos >= 0) & ~np.isnan(sma[np.maximum(pos, 0)])
    p = np.maximum(pos, 0)
    out[ok] = np.where(c[p[ok]] > sma[p[ok]], 1, -1)
    return out



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying-subclass are dropped and counted,
    never coerced into expectancy or PF; None is censored,
    counted, never silently vanished.  |R| > 1e6 is corrupt.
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
    """Finite float or None; exact stored types only
    (scripts7a: float() read a lying subclass/__float__/
    Decimal claim as the measurement, and float(10**400)
    crashed with OverflowError)."""
    if type(x) is float:
        v = x
    elif type(x) is int:
        if abs(x) > 10 ** 18:
            return None
        v = float(x)
    elif type(x) in _NP_NUM:
        v = float(x.item())
    else:
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    # Exact types: a class NAMED int64 with a lying __int__
    # passed the old type-name check (scripts7a).
    if type(d) is int:
        return d in (1, -1)
    return (type(d) in _NP_INT
            and int(d.item()) in (1, -1))


def _idx_ok(i, n):
    if type(i) is int:
        v = i
    elif type(i) in _NP_INT:
        v = int(i.item())
    else:
        return False
    return type(n) is int and 0 <= v < n

def simulate_with_exit(o, h, l, c, t, d, atr):
    """Enter open t+1, direction d; stop 1 ATR, target
    1.5R.  Returns (r, exit_bar): the exit bar is the
    overlap basis, so it is never discarded for a
    fixed-hold spacing proxy."""
    if (not _dir_ok(d) or not _idx_ok(t, len(c))
            or _fin(atr) is None or not float(atr) > 0
            or t + 1 >= len(c)):
        return None
    d, atr = int(d), float(atr)
    if SPREAD / atr > 0.10 or atr > 1e6:
        # Epsilon ATR minted -2.4e8R; absurd ATR a free pass.
        return None
    try:
        o, h, l, c = (np.asarray(x, dtype=float)
                      for x in (o, h, l, c))
    except (TypeError, ValueError):
        return None
    if not (o.ndim == h.ndim == l.ndim == c.ndim == 1
            and len(o) == len(h) == len(l) == len(c)
            and np.isfinite(o).all() and np.isfinite(h).all()
            and np.isfinite(l).all() and np.isfinite(c).all()
            and (c > 0).all() and (h >= c).all()
            and (l <= c).all() and (h >= l).all()
            and (o >= l).all() and (o <= h).all()):
        # NaN/negative/impossible bars minted NaN or fake R.
        return None
    entry = o[t + 1]
    risk = atr
    stop = entry - d * risk
    target = entry + d * 1.5 * risk
    end = min(len(c) - 1, t + HOLD)
    for k in range(t + 1, end + 1):
        # scripts9b: a bar opening beyond the stop fills at
        # its open (gap), never at the stop price (-1R).
        if d == 1:
            if l[k] <= stop:
                return ((min(stop, o[k]) - entry) / risk
                        - SPREAD / risk, k)
            if h[k] >= target:
                return (1.5 - SPREAD / risk, k)
        else:
            if h[k] >= stop:
                return ((entry - max(stop, o[k])) / risk
                        - SPREAD / risk, k)
            if l[k] <= target:
                return (1.5 - SPREAD / risk, k)
    return (d * (c[end] - entry) / risk - SPREAD / risk,
            end)


def simulate(o, h, l, c, t, d, atr):
    """R only, for callers that do not space trades."""
    out = simulate_with_exit(o, h, l, c, t, d, atr)
    return None if out is None else out[0]


def nonoverlap(rows):
    """rows: (t, r, time, exit_bar); exit_bar_v1 greedy.

    A row without its exit bar refuses by name instead of
    falling back to fixed-HOLD spacing, which measured a
    different population under the same "non-overlap" label.
    """
    triples = []
    for row in rows or []:
        if type(row) not in (tuple, list) or len(row) < 4:
            raise ValueError(
                f"nonoverlap row lacks exit bar: {row!r}")
        touch, exit_bar = row[0], row[3]
        if type(touch) in _NP_INT:
            touch = int(touch)
        if type(exit_bar) in _NP_INT:
            exit_bar = int(exit_bar)
        triples.append((touch, exit_bar, row))
    return greedy_exit_bar(triples)


def stats(rows):
    rows = list(rows or [])
    raw_rows = len(rows)
    well_formed = [x for x in rows
                   if type(x) in (tuple, list) and len(x) >= 3
                   and _idx_ok(x[0], 10 ** 18)]
    invalid_rows = raw_rows - len(well_formed)
    rows = well_formed
    clean, _nf, _cen = _finite_rs([x[1] for x in rows])
    rows = [x for x in rows
            if _fin(x[1]) is not None
            and abs(_fin(x[1])) <= 1e6]
    if not rows:
        _ts = pd.Series(pd.to_datetime(
            [x[2] if type(x[2]) is str or hasattr(x[2], "year")
             else None for x in well_formed],
            errors="coerce"))
        return {"n": 0, "rows": raw_rows, "spread_price": 0.24, "spread_source": "hardcoded_flat_assumed_unbound_not_per_bar_measured",
                "spacing_basis":
                    "unspaced_rows_no_overlap_rule_applied",
                "invalid_rows": invalid_rows, "h1_n": 0,
                "h2_n": 0,
                "invalid_time_n": int(_ts.isna().sum()),
                "nonfinite": _nf, "censored": _cen}
    r = np.array(clean)
    ts = pd.Series(pd.to_datetime(
        [x[2] if type(x[2]) is str or hasattr(x[2], "year")
         else None for x in rows], errors="coerce"))
    invalid_time = int(ts.isna().sum())
    mid = ts.median()
    h1 = r[(ts < mid).to_numpy()]
    h2 = r[(ts >= mid).to_numpy()]
    pf = (r[r > 0].sum() / abs(r[r < 0].sum())
          if (r < 0).any() and r[r < 0].sum() != 0 else None)
    return {"n": len(r), "rows": raw_rows, "spread_price": 0.24, "spread_source": "hardcoded_flat_assumed_unbound_not_per_bar_measured",
            "spacing_basis":
                "unspaced_rows_no_overlap_rule_applied",
            "invalid_rows": invalid_rows,
            "h1_n": int(len(h1)), "h2_n": int(len(h2)),
            "invalid_time_n": invalid_time,
            "nonfinite": _nf, "censored": _cen, "exp": round(float(r.mean()), 3),
            "pf": round(float(pf), 2) if pf is not None else None,
            "tot": round(float(r.sum()), 1),
            "h1": round(float(h1.mean()), 3) if len(h1) else None,
            "h2": round(float(h2.mean()), 3) if len(h2) else None}


def subset_stats(raw_rows_list, kept_rows_list,
                 baseline_kept, baseline_label):
    """Pattern subset stats with its denominator story.

    Pattern n alone hid raw assignments before non-overlap,
    overlap drops inside the pattern, and the baseline kept
    population the subset is compared against.  Kept pattern
    rows are greedy-spaced on their own, so the ratio is
    kept_vs_baseline_kept (a count ratio), never dressed as
    a subset share of baseline members.
    """
    raw_rows_list = list(raw_rows_list or [])
    kept_rows_list = list(kept_rows_list or [])
    raw = len(raw_rows_list)
    kept = len(kept_rows_list)
    if kept > raw:
        raise ValueError(
            f"subset kept {kept} exceeds raw {raw}")
    from collections import Counter as _Counter
    try:
        phantom = _Counter(kept_rows_list or []) - _Counter(
            raw_rows_list or [])
    except TypeError as exc:
        raise ValueError(f"unhashable subset rows: {exc}")
    if phantom:
        # Fabricated/duplicated kept rows dressed as a
        # subset of raw with overlap_dropped=0.
        raise ValueError(
            f"subset kept rows not in raw: {list(phantom)[:3]}")
    if type(baseline_kept) in _NP_INT:
        baseline_kept = int(baseline_kept)
    if type(baseline_kept) is not int or baseline_kept < 0:
        raise ValueError(f"bad baseline denominator "
                         f"{baseline_kept!r}")
    for _row in list(raw_rows_list or []) + list(
            kept_rows_list or []):
        if (type(_row) not in (tuple, list) or len(_row) < 4
                or not _idx_ok(_row[0], 10 ** 18)
                or not _idx_ok(_row[3], 10 ** 18)
                or int(_row[3]) < int(_row[0])
                or _fin(_row[1]) is None):
            raise ValueError(
                f"malformed subset row (exit bar required) "
                f"{_row!r}")
    # The exit_bar_v1 stamp is earned, not asserted: kept
    # must be exactly the greedy exit-bar subset of raw, or
    # a legacy max-hold subset would be relabelled.
    from collections import Counter as _C2
    try:
        _greedy = _C2(nonoverlap(raw_rows_list))
        _kept_c = _C2(kept_rows_list)
    except TypeError as exc:
        raise ValueError(f"unhashable subset rows: {exc}")
    if _greedy != _kept_c:
        raise ValueError(
            "subset kept is not the exit_bar_v1 greedy "
            f"subset of raw (kept {kept}, greedy "
            f"{sum(_greedy.values())}): refusing to stamp "
            "exit_bar_v1 on another spacing")
    out = stats(kept_rows_list)
    out.update({
        # stats() spacing_basis describes the raw rows;
        # this row is the exit-bar kept subset, so the
        # basis is overwritten, never contradictory.
        "spacing_basis":
            "exit_bar_strictly_after_previous_exit",
        "raw_rows": raw,
        "overlap_dropped": raw - kept,
        **overlap_fields("per_subset_bucket", "exit_bar_v1"),
        "baseline_kept_denominator": baseline_kept,
        "baseline_label": baseline_label,
        "kept_vs_baseline_kept": (
            round(kept / baseline_kept, 4)
            if baseline_kept else None),
        "measured_n_vs_baseline_kept": (
            round(out["n"] / baseline_kept, 4)
            if baseline_kept else None)})
    return out


def pattern_buckets(touch_rows):
    """Aligned/against/indecision pattern buckets for QM rows.

    touch_rows: (touch_index, r, time, direction, patterns,
    atr_ok, exit_bar).  Bucket rows carry the exit bar
    through when given, so subset spacing is exit_bar_v1.  Indecision patterns (direction 0) used to fall
    between aligned and against and vanish; junk names/
    directions and duplicate assignments were absorbed
    silently.  Every assignment is now counted exactly once:
    aligned + against + indecision + invalid + duplicates
    == assignments, and touches with/without patterns
    reconcile against the row denominator.
    """
    touch_rows = list(touch_rows or [])
    invalid_touch_rows = 0
    invalid_names: dict[str, int] = {}
    atr_invalid_names: dict[str, int] = {}
    aligned, against, indecision = {}, {}, {}
    assignments = invalid = duplicates = 0
    touches_with = multi = 0
    only_invalid_touches = 0
    atr_invalid_assignments = 0
    max_per_touch = 0
    atr_invalid_touches = 0
    for _row in touch_rows:
        if type(_row) not in (tuple, list) or len(_row) != 7:
            # Exit-less legacy rows cannot enter a bucket
            # that will be exit-bar spaced downstream.
            invalid_touch_rows += 1
            continue
        ti, r, ts, direction, patterns, atr_ok, exit_bar = _row
        if type(exit_bar) in _NP_INT:
            exit_bar = int(exit_bar)
        if type(atr_ok) is np.bool_:
            atr_ok = bool(atr_ok)
        if atr_ok is not True:
            atr_invalid_touches += 1
        _container_invalid = False
        if type(patterns) in (str, bytes, dict) \
                or patterns is None:
            if patterns is not None:
                assignments += 1
                invalid += 1
                _container_invalid = True
            patterns = []
        else:
            patterns = list(patterns)
        seen = set()
        valid_here = 0
        for item in patterns:
            assignments += 1
            try:
                name, pdir = item
            except (TypeError, ValueError):
                invalid += 1
                continue
            if type(pdir) in _NP_INT:
                pdir = int(pdir)
            if (type(name) is not str or not name
                    or type(pdir) is not int
                    or pdir not in (1, -1, 0)
                    or not _dir_ok(direction)
                    or not _idx_ok(ti, 10 ** 18)
                    or type(exit_bar) is not int
                    or exit_bar < int(ti)
                    or _fin(r) is None):
                invalid += 1
                if type(name) is str and name:
                    invalid_names[name] = (
                        invalid_names.get(name, 0) + 1)
                continue
            if (name, pdir) in seen:
                duplicates += 1
                continue
            seen.add((name, pdir))
            if atr_ok is not True:
                # Counted, never measured as pattern evidence
                # (measure_tf excludes ATR-invalid bars too).
                atr_invalid_assignments += 1
                atr_invalid_names[name] = (
                    atr_invalid_names.get(name, 0) + 1)
                continue
            valid_here += 1
            if pdir == 0:
                bucket = indecision
            elif pdir == direction:
                bucket = aligned
            else:
                bucket = against
            bucket.setdefault(name, []).append(
                (ti, r, ts, exit_bar))
        if valid_here:
            touches_with += 1
        elif patterns or _container_invalid:
            only_invalid_touches += 1
        if valid_here >= 2:
            multi += 1
        max_per_touch = max(max_per_touch, valid_here)
    accounting = {
        "row_touches": len(touch_rows) - invalid_touch_rows,
        "touches_with_patterns": touches_with,
        "touches_without_patterns":
            len(touch_rows) - invalid_touch_rows
            - touches_with - only_invalid_touches,
        "multi_pattern_touches": multi,
        "max_assignments_per_touch": max_per_touch,
        "assignments": assignments,
        "aligned_assignments":
            sum(len(v) for v in aligned.values()),
        "against_assignments":
            sum(len(v) for v in against.values()),
        "indecision_assignments":
            sum(len(v) for v in indecision.values()),
        "invalid_assignments": invalid,
        "duplicate_assignments_dropped": duplicates,
        "atr_invalid_touches": atr_invalid_touches,
        "atr_invalid_assignments": atr_invalid_assignments,
        "touches_with_valid_patterns": touches_with,
        "touches_with_only_invalid_assignments":
            only_invalid_touches,
        "invalid_touch_rows": invalid_touch_rows,
        "invalid_pattern_names": invalid_names,
        "atr_invalid_pattern_names": atr_invalid_names}
    assert accounting["assignments"] == (
        accounting["aligned_assignments"]
        + accounting["against_assignments"]
        + accounting["indecision_assignments"]
        + invalid + duplicates
        + atr_invalid_assignments), accounting
    return aligned, against, indecision, accounting


def _n_ok(n):
    return (type(n) is int or type(n) in _NP_INT) \
        and int(n) >= 30


def _verdict(a, ag, base):
    """EARNS/INVERTS/noise-thin.  Every leg must be measured:
    aligned, against AND baseline each n>=30 with finite exp.
    A missing/thin against used to count as "separated" and a
    one-trade baseline minted a huge delta -- both fabricated
    EARNS from absent evidence."""
    if not (_n_ok(a.get("n")) and _n_ok(ag.get("n"))
            and _n_ok(base.get("n"))):
        return "noise/thin"
    # scripts9b: corrupt R dropped upstream censors the
    # sample — survivors cannot mint EARNS/INVERTS.
    for _leg in (a, ag, base):
        for _key in ("nonfinite", "censored", "invalid_time_n",
                     "invalid_rows"):
            # Missing gate key is unknown, never zero.
            if _key not in _leg:
                return "noise/thin"
            _v = _leg[_key]
            if type(_v) is not int or _v != 0:
                return "noise/thin"
    # A 1/29 half split is not two measured halves.
    if not (type(a.get("h1_n")) is int and a["h1_n"] >= 10
            and type(a.get("h2_n")) is int
            and a["h2_n"] >= 10
            and a["h1_n"] + a["h2_n"] == int(a["n"])):
        return "noise/thin"
    exp, ag_exp, base_exp = (_fin(a.get("exp")),
                             _fin(ag.get("exp")),
                             _fin(base.get("exp")))
    h1, h2 = _fin(a.get("h1")), _fin(a.get("h2"))
    if None in (exp, ag_exp, base_exp, h1, h2):
        return "noise/thin"
    if max(abs(exp), abs(ag_exp), abs(base_exp),
           abs(h1), abs(h2)) > 1e6:
        return "noise/thin"
    delta = exp - base_exp
    if delta >= 0.08 and h1 > 0 and h2 > 0 and exp > ag_exp:
        return "EARNS"
    if delta <= -0.08:
        return "INVERTS"
    return "noise/thin"


def measure_tf(tf):
    df = load(tf)
    o, h, l, c = [df[x].to_numpy(float)
                  for x in ("open", "high", "low", "close")]
    atr = atr_series(h, l, c)
    bias = bias_series(tf, df)
    ema50 = pd.Series(c).ewm(span=50, adjust=False).mean().to_numpy()
    times = df.index
    base, base_pb = [], []
    aligned: dict[str, list] = {}
    against: dict[str, list] = {}
    indecision: dict[str, list] = {}
    aligned_pb: dict[str, list] = {}
    against_pb: dict[str, list] = {}
    indecision_pb: dict[str, list] = {}
    censored: dict[str, dict] = {}
    invalid_names: dict[str, int] = {}
    # Eligible-bar denominator: bias=0 / ATR-invalid bars and
    # sim-None rows used to vanish before raw_rows, and
    # indecision patterns masqueraded as aligned.
    pop = {"scanned_bars": 0, "bias_zero_bars": 0,
           "atr_invalid_bars": 0, "eligible_bars": 0,
           "baseline_attempted": 0, "baseline_sim_none": 0,
           "pattern_assignments": 0,
           "invalid_assignments": 0,
           "duplicate_assignments_dropped": 0,
           "sim_none_assignment_bars": 0,
           "sim_none_assignments": 0,
           "eligible_pullback_bars": 0,
           "baseline_pullback_attempted": 0,
           "baseline_pullback_sim_none": 0,
           "invalid_pullback_assignments": 0,
           "duplicate_pullback_assignments": 0,
           "sim_none_pullback_assignments": 0}
    for t in range(60, len(df) - 1):
        pop["scanned_bars"] += 1
        d = int(bias[t])
        if d == 0:
            pop["bias_zero_bars"] += 1
            continue
        if not np.isfinite(atr[t]) or atr[t] <= 0:
            pop["atr_invalid_bars"] += 1
            continue
        pop["eligible_bars"] += 1
        pats = patterns_at(o, h, l, c, float(atr[t]), t)
        pullback = abs(c[t] - ema50[t]) <= 0.5 * atr[t]
        if pullback:
            pop["eligible_pullback_bars"] += 1
        attempted = t % 4 == 0 or bool(pats)
        _sim = simulate_with_exit(
            o, h, l, c, t, d, float(atr[t])) \
            if attempted else None
        r, exit_bar = _sim if _sim is not None else (None, None)
        if t % 4 == 0:
            pop["baseline_attempted"] += 1
            if pullback:
                pop["baseline_pullback_attempted"] += 1
            if r is None:
                pop["baseline_sim_none"] += 1
                if pullback:
                    pop["baseline_pullback_sim_none"] += 1
            else:
                base.append((t, r, times[t], exit_bar))
                if pullback:
                    base_pb.append((t, r, times[t], exit_bar))
        if pats and r is None:
            pop["sim_none_assignment_bars"] += 1
        seen = set()
        for item in pats or []:
            pop["pattern_assignments"] += 1
            try:
                name, pdir = item
            except (TypeError, ValueError):
                pop["invalid_assignments"] += 1
                if pullback:
                    pop["invalid_pullback_assignments"] += 1
                continue
            if type(pdir) in _NP_INT:
                pdir = int(pdir)
            if (type(name) is not str or not name
                    or type(pdir) is not int
                    or pdir not in (1, -1, 0)):
                pop["invalid_assignments"] += 1
                if pullback:
                    pop["invalid_pullback_assignments"] += 1
                if type(name) is str and name:
                    invalid_names[name] = (
                        invalid_names.get(name, 0) + 1)
                continue
            if (name, pdir) in seen:
                pop["duplicate_assignments_dropped"] += 1
                if pullback:
                    pop["duplicate_pullback_assignments"] += 1
                continue
            seen.add((name, pdir))
            if r is None:
                # Censored assignment, counted per pattern —
                # never a vanished pattern name.
                pop["sim_none_assignments"] += 1
                if pullback:
                    pop["sim_none_pullback_assignments"] += 1
                leg = ("indecision" if pdir == 0 else
                       "aligned" if pdir == d else "against")
                entry = censored.setdefault(name, {
                    "aligned": 0, "against": 0, "indecision": 0,
                    "aligned_pullback": 0, "against_pullback": 0,
                    "indecision_pullback": 0})
                entry[leg] += 1
                if pullback:
                    entry[f"{leg}_pullback"] += 1
                continue
            if pdir == 0:
                indecision.setdefault(name, []).append(
                    (t, r, times[t], exit_bar))
                if pullback:
                    indecision_pb.setdefault(name, []).append(
                        (t, r, times[t], exit_bar))
            elif pdir == d:
                aligned.setdefault(name, []).append(
                    (t, r, times[t], exit_bar))
                if pullback:
                    aligned_pb.setdefault(name, []).append(
                        (t, r, times[t], exit_bar))
            else:
                against.setdefault(name, []).append(
                    (t, r, times[t], exit_bar))
                if pullback:
                    against_pb.setdefault(name, []).append(
                        (t, r, times[t], exit_bar))
    assert pop["scanned_bars"] == (
        pop["bias_zero_bars"] + pop["atr_invalid_bars"]
        + pop["eligible_bars"]), pop
    _bucket_raw = sum(
        len(v) for bucket in (aligned, against, indecision)
        for v in bucket.values())
    assert pop["pattern_assignments"] == (
        _bucket_raw + pop["invalid_assignments"]
        + pop["duplicate_assignments_dropped"]
        + pop["sim_none_assignments"]), pop
    pop.update(overlap_fields("per_subset_bucket", "exit_bar_v1"))
    pop["baseline_rows"] = len(base)
    pop["baseline_pullback_rows"] = len(base_pb)
    base_kept = nonoverlap(base)
    base_pb_kept = nonoverlap(base_pb)
    base_s = subset_stats(base, base_kept, len(base_kept),
                          "baseline_bias_kept")
    base_pb_s = subset_stats(base_pb, base_pb_kept,
                             len(base_pb_kept),
                             "baseline_pullback_kept")
    out = {"baseline_bias": base_s, "baseline_pullback": base_pb_s,
           "population": pop, "patterns": {},
           "population_basis": (
               "bias/pullback touches, own exit walk, "
               "spread $0.24 once, non-overlap by exit "
               "bar (exit_bar_v1, greedy per subset "
               "bucket); fixed-hold-spaced rows stale, "
               "rerun supersedes, never adjust")}
    for name in sorted(set(aligned) | set(against)
                       | set(indecision) | set(censored)
                       | set(invalid_names)):
        a = subset_stats(aligned.get(name, []),
                         nonoverlap(aligned.get(name, [])),
                         len(base_kept), "baseline_bias_kept")
        ag = subset_stats(against.get(name, []),
                          nonoverlap(against.get(name, [])),
                          len(base_kept), "baseline_bias_kept")
        ind = subset_stats(indecision.get(name, []),
                           nonoverlap(indecision.get(name, [])),
                           len(base_kept), "baseline_bias_kept")
        ap = subset_stats(aligned_pb.get(name, []),
                          nonoverlap(aligned_pb.get(name, [])),
                          len(base_pb_kept),
                          "baseline_pullback_kept")
        ind_pb = subset_stats(
            indecision_pb.get(name, []),
            nonoverlap(indecision_pb.get(name, [])),
            len(base_pb_kept), "baseline_pullback_kept")
        ag_pb = subset_stats(
            against_pb.get(name, []),
            nonoverlap(against_pb.get(name, [])),
            len(base_pb_kept), "baseline_pullback_kept")
        delta = (round(a["exp"] - base_s["exp"], 3)
                 if a.get("exp") is not None
                 and base_s.get("exp") is not None else None)
        verdict = _verdict(a, ag, base_s)
        out["patterns"][name] = {
            "aligned": a, "against": ag, "indecision": ind,
            "aligned_pullback": ap,
            "against_pullback": ag_pb,
            "indecision_pullback": ind_pb,
            "censored_assignments": censored.get(name, {
                "aligned": 0, "against": 0, "indecision": 0,
                "aligned_pullback": 0, "against_pullback": 0,
                "indecision_pullback": 0}),
            "invalid_assignments": invalid_names.get(name, 0),
            "atr_invalid_assignments": 0,
            "delta_vs_baseline": delta, "verdict": verdict}
    return out


def measure_qm(tf):
    if type(tf) is not str or tf not in ("M5", "M15"):
        # Respelled/other TF used to silently take M5 params.
        raise ValueError(f"measure_qm tf must be M5/M15: {tf!r}")
    from goldenswing.playbooks.qm_m5 import M5_PARAMS, _QMEngine, _simulate
    from goldenswing.playbooks.qm_m15 import M15_PARAMS
    params = M15_PARAMS if tf == "M15" else M5_PARAMS
    df = load(tf)
    o, h, l, c = [df[x].to_numpy(float)
                  for x in ("open", "high", "low", "close")]
    atr = atr_series(h, l, c)
    p = dataclasses.replace(params, max_pattern_bars=10 ** 9,
                            max_retrace_bars=10 ** 9,
                            min_target_r=1.5)
    eng = _QMEngine(p)
    touches = []
    for t in range(len(df)):
        touches += eng.process(o, h, l, c, t, collect=True)
    rows, touch_rows = [], []
    filtered = sim_none = 0
    for tc in touches:
        if (_fin(tc.target_r) is None or tc.target_r < 1.5
                or _fin(tc.risk) is None or tc.risk <= 0
                or not _dir_ok(tc.direction)
                or not _idx_ok(tc.touch_index, len(df))):
            filtered += 1
            continue
        sim = _simulate(dataclasses.replace(tc, min_target_r=1.5),
                        o, h, l, c)
        if sim is None:
            sim_none += 1
            continue
        ti = tc.touch_index
        if type(sim) in (tuple, list) and len(sim) >= 5 \
                and type(sim[4]) in _NP_INT:
            sim = (*sim[:4], int(sim[4]), *sim[5:])
        if (type(sim) not in (tuple, list) or len(sim) < 5
                or type(sim[4]) is not int
                or not ti <= sim[4] < len(df)):
            # Junk exit cannot be spaced on max-hold proxy.
            sim_none += 1
            continue
        r = sim[3]  # net: _simulate charged SPREAD/risk
        rows.append((ti, r, df.index[ti], sim[4]))
        atr_ok = (_fin(atr[ti]) is not None
                  and float(atr[ti]) > 0)
        touch_rows.append((
            ti, r, df.index[ti], tc.direction,
            patterns_at(o, h, l, c, float(atr[ti]), ti),
            atr_ok, sim[4]))
    aligned, against, indecision, pattern_accounting = \
        pattern_buckets(touch_rows)
    kept = nonoverlap(rows)
    base = subset_stats(rows, kept, len(kept),
                        "baseline_qm_kept")
    accounting = {
        "touches": len(touches), "filtered": filtered,
        "sim_none_censored": sim_none, "rows": len(rows),
        "overlap_dropped": len(rows) - len(kept),
        "kept": len(kept),
        **overlap_fields("per_subset_bucket", "exit_bar_v1"),
        "pattern_subsets": pattern_accounting}
    assert accounting["touches"] == (
        filtered + sim_none + len(rows)), accounting
    out = {"baseline_qm": base, "patterns": {},
           "population": accounting,
           "population_basis": (
               f"QM {tf} touches, clock params widened, "
               "min_target_r=1.5, spread $0.24 charged once "
               "inside _simulate, non-overlap by exit "
               "bar (exit_bar_v1, greedy per subset "
               "bucket; max-hold-spaced rows stale, "
               "rerun); pattern subsets name raw/"
               "overlap/baseline-kept denominators and "
               "indecision assignments; pre-fix QM rows "
               "stale, rerun supersedes, never adjust")}
    for name in sorted(
            set(aligned) | set(against) | set(indecision)
            | set(pattern_accounting["invalid_pattern_names"])
            | set(pattern_accounting[
                "atr_invalid_pattern_names"])):
        a = subset_stats(aligned.get(name, []),
                         nonoverlap(aligned.get(name, [])),
                         len(kept), "baseline_qm_kept")
        ag = subset_stats(against.get(name, []),
                          nonoverlap(against.get(name, [])),
                          len(kept), "baseline_qm_kept")
        ind = subset_stats(indecision.get(name, []),
                           nonoverlap(indecision.get(name, [])),
                           len(kept), "baseline_qm_kept")
        out["patterns"][name] = {
            "aligned": a, "against": ag, "indecision": ind,
            "invalid_assignments": pattern_accounting[
                "invalid_pattern_names"].get(name, 0),
            "atr_invalid_assignments": pattern_accounting[
                "atr_invalid_pattern_names"].get(name, 0),
            "delta_vs_baseline": (
                round(a["exp"] - base["exp"], 3)
                if a["n"] and base["n"] else None)}
    return out


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)


def main():
    result = {}
    for tf in ("M5", "M15", "H1", "H4", "D1"):
        result[tf] = measure_tf(tf)
        b = result[tf]["baseline_bias"]
        print(f"\n=== {tf} bias baseline n={b['n']} "
              f"exp={b.get('exp')} H1={b.get('h1')} H2={b.get('h2')}")
        print(f"population {tf}: {result[tf]['population']}")
        for name, v in result[tf]["patterns"].items():
            a = v["aligned"]
            if (a["n"] >= 10 or v["against"]["n"] >= 10
                    or v["indecision"]["n"] >= 10):
                print(f"  {name:32s} al n={a['n']:4d} "
                      f"raw={a['raw_rows']} "
                      f"overlap_dropped={a['overlap_dropped']} "
                      f"vs_baseline_kept_n="
                      f"{a['baseline_kept_denominator']} "
                      f"exp={a.get('exp')} d={v['delta_vs_baseline']} "
                      f"H1(n={a.get('h1_n')})={a.get('h1')} "
                      f"H2(n={a.get('h2_n')})={a.get('h2')} "
                      f"ag n={v['against']['n']:4d} "
                      f"raw={v['against']['raw_rows']} "
                      f"exp={v['against'].get('exp')} "
                      f"pb n={v['aligned_pullback']['n']:4d} "
                      f"raw={v['aligned_pullback']['raw_rows']} "
                      f"vs_pb_kept_n="
                      f"{v['aligned_pullback']['baseline_kept_denominator']} "
                      f"exp={v['aligned_pullback'].get('exp')} "
                      f"indecision n={v['indecision']['n']:4d} "
                      f"raw={v['indecision']['raw_rows']} "
                      f"{v['verdict']}")
    for tf in ("M5", "M15"):
        result[f"QM_{tf}"] = measure_qm(tf)
        b = result[f"QM_{tf}"]["baseline_qm"]
        print(f"\n=== QM {tf} baseline n={b['n']} exp={b.get('exp')}")
        print(f"population QM_{tf}: "
              f"{result[f'QM_{tf}']['population']}")
        print(result[f"QM_{tf}"]["population_basis"])
        for name, v in result[f"QM_{tf}"]["patterns"].items():
            if (v["aligned"]["n"] >= 10 or v["against"]["n"] >= 10
                    or v["indecision"]["n"] >= 10):
                print(f"  {name:32s} al n={v['aligned']['n']:4d} "
                      f"raw={v['aligned']['raw_rows']} "
                      f"overlap_dropped="
                      f"{v['aligned']['overlap_dropped']} "
                      f"vs_baseline_kept_n="
                      f"{v['aligned']['baseline_kept_denominator']} "
                      f"exp={v['aligned'].get('exp')} "
                      f"d={v['delta_vs_baseline']} "
                      f"ag n={v['against']['n']:4d} "
                      f"raw={v['against']['raw_rows']} "
                      f"exp={v['against'].get('exp')} "
                      f"indecision n={v['indecision']['n']:4d} "
                      f"raw={v['indecision']['raw_rows']}")
    if not sum(result[tf]["baseline_bias"]["n"] for tf in ("M5", "M15", "H1", "H4", "D1")):
        print("INCONCLUSIVE: zero measured sample — "
              "report not overwritten")
        return 3
    if not sum(result[f"QM_{tf}"]["baseline_qm"]["n"]
               for tf in ("M5", "M15")):
        # QM populations measured zero on both clocks: an
        # exit-0 report would cite QM rows that do not
        # exist.  Named inconclusive, report untouched.
        print("INCONCLUSIVE: QM population zero on M5 and "
              "M15 — report not overwritten")
        return 3
    out = Path.home() / "workspace/gs-candles-verify/replay.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.is_symlink() or (out.exists() and not out.is_file()):
        raise SystemExit(f"refusing symlinked report path: {out}")
    if not _write_report(out, json.dumps(
            result, indent=1, default=str, allow_nan=False)):
        raise SystemExit(f"refusing aliased report: {out}")
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: candles_replay.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: candles_replay.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
