"""Validity vs bar-count expiry replay (owner correction
2026-12-12).

Population: pending LIMITs at H4 POI zone levels (the live
engine's own ``poi_for_direction``), placed on H1 closes when
the level sits 0.25-2.5 ATR away, invalidation beyond the zone,
target 1.5R.  Each setup is then governed four ways on the
same bars:

- ``old4``: cancelled unfilled after 4 H1 bars (the shipped
  ``pending_expiry_bars`` flaw);
- ``old6``: cancelled after 6 bars (setup-lifecycle window);
- ``validity``: re-judged every H1 bar by
  ``execution.validity`` — dies only when conviction collapses;
- ``never``: never cancelled (control).

Plus labelled variants: validity with online weight learning
(walk-forward — a weight update uses only outcomes already
resolved by that bar) and kill-floor sensitivity 0.25/0.45.

Fill = bar range reaches the level; spread $0.24 charged;
stop-first when one bar covers stop and target; max hold 96
H1 bars then exit at close (outcome horizon, not validity).
Setups neither filled nor killed within 240 bars are censored
and counted, never silently dropped.

Both directions reported honestly: fills rescued after the
old expiry, and validity kills earlier than the old expiry
whose counterfactual fill would have lost/won.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.execution import validity as V
from goldenswing.live.atr import atr_series
from goldenswing.live.multitf import poi_for_direction

EXP = Path.home() / "workspace/gs-mt5-export-20261211"
SPREAD = 0.24

# Row basis stamping (unstamped-replay audit): every
# summary row names its audited spread + overlap basis.
import importlib.util as _ilu_basis
from pathlib import Path as _Path_basis
_spec_basis = _ilu_basis.spec_from_file_location(
    "_gs_spread_naming_basis",
    _Path_basis(__file__).with_name("spread_naming.py"))
_sn_basis = _ilu_basis.module_from_spec(_spec_basis)
_spec_basis.loader.exec_module(_sn_basis)


def _basis(row, source, rule, scope="population"):
    return _sn_basis.basis_named_row(
        row, source, overlap=(rule, scope),
        charged=(0.24,) if source == _FLAT else ())


_FLAT = _sn_basis.FLAT_SPREAD_SOURCE
MAX_WAIT = 240          # outcome horizon (10 days of H1)
MAX_HOLD = 96


def load(tf):
    """Export frame, validated (scripts8b): duplicate/conflicting,
    unsorted or future stamps, NaN/impossible OHLC and a respelled
    tf interpolated into the path used to measure as history."""
    import stat as _stat
    if type(tf) is not str or tf not in ("H1", "H4", "D1"):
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
    return df.reset_index(drop=True)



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

def outcome(h1, fill_i, d, level, inv, target):
    """R outcome from the fill bar, stop-first, spread charged.

    Degenerate geometry/index/direction -> (None, None), counted
    as censored by callers, never a fabricated R.
    """
    if (not _dir_ok(d) or not _idx_ok(fill_i, len(h1))
            or _fin(level) is None or _fin(inv) is None
            or _fin(target) is None):
        return None, None
    level, inv, target, d = float(level), float(inv), float(target), int(d)
    risk = (level - inv) * d
    if not risk > 0 or (target - level) * d <= 0 \
            or level <= 0 or inv <= 0 or target <= 0 \
            or SPREAD / risk > 0.10 or fill_i >= len(h1) - 1:
        # Negative/epsilon geometry and last-bar fills minted R.
        return None, None
    cost_r = SPREAD / risk
    hi, lo, cl = h1["high"].values, h1["low"].values, \
        h1["close"].values
    try:
        _hi = np.asarray(hi, dtype=float)
        _lo = np.asarray(lo, dtype=float)
        _cl = np.asarray(cl, dtype=float)
    except (TypeError, ValueError):
        return None, None
    if not (np.isfinite(_hi).all() and np.isfinite(_lo).all()
            and np.isfinite(_cl).all() and (_cl > 0).all()
            and (_hi >= _cl).all() and (_lo <= _cl).all()
            and (_hi >= _lo).all()):
        return None, None  # NaN/impossible bars (scripts8b)
    for j in range(fill_i, min(len(h1), fill_i + MAX_HOLD)):
        hit_stop = lo[j] <= inv if d > 0 else hi[j] >= inv
        hit_tgt = hi[j] >= target if d > 0 else lo[j] <= target
        if hit_stop:
            # scripts9b: gap-through stop exits at the bar
            # extreme nearest the stop, not a fabricated -1R.
            _exit = min(inv, hi[j]) if d > 0 else max(inv, lo[j])
            return (_exit - level) * d / risk - cost_r, j
        if hit_tgt:
            # Actual target distance, not a hardcoded 1.5R: a
            # target 0.1R away used to book 1.5R (scripts8b).
            return (target - level) * d / risk - cost_r, j
    j = min(len(h1) - 1, fill_i + MAX_HOLD - 1)
    return d * (cl[j] - level) / risk - cost_r, j


def build_population(h1, h4, atr_h1):
    setups = []
    h4_times = h4["time"].values
    last_placed = {}
    for i in range(300, len(h1) - MAX_WAIT, 6):
        t = h1["time"].iloc[i]
        # Decision at H1 close (t+1h): only H4 bars CLOSED by
        # then (open+4h <= t+1h); the forming H4 bar's future
        # OHLC must not build the POI zone.
        h4_upto = int(np.searchsorted(
            h4_times, np.datetime64(t - pd.Timedelta(hours=3)),
            side="right"))
        if h4_upto < 60:
            continue
        frame_h4 = h4.iloc[:h4_upto]
        price = float(h1["close"].iloc[i])
        atr = float(atr_h1[i])
        if atr <= 0:
            continue
        for d in (1, -1):
            zone = poi_for_direction(frame_h4, d, swing_n=3)
            if not zone:
                continue
            level = float(zone["level"])
            dist = abs(price - level) / atr
            if not (0.25 <= dist <= 2.5):
                continue
            if d > 0 and level >= price:
                continue
            if d < 0 and level <= price:
                continue
            key = (d, round(level / (0.5 * atr)))
            if i - last_placed.get(key, -10**9) < 48:
                continue
            last_placed[key] = i
            far = float(zone["bottom"]) if d > 0 \
                else float(zone["top"])
            inv = far - d * 0.25 * atr
            risk = abs(level - inv)
            if risk < 0.5 * atr:
                inv = level - d * 0.75 * atr
                risk = abs(level - inv)
            setups.append({
                "i": i, "d": d, "level": level, "inv": inv,
                "target": level + d * 1.5 * risk,
                "zone": (float(zone["bottom"]),
                         float(zone["top"])),
                "atr": atr})
    return setups


def frames_at(h1, h4, d1, j):
    t = h1["time"].iloc[j]
    out = {}
    # Decision at H1 bar j's close (t+1h).  HTF bars count only
    # once CLOSED by then: H4 open <= t-3h, D1 open <= t-23h.
    # searchsorted(open < t) used to include the forming HTF bar.
    _lag = {"H4": pd.Timedelta(hours=3),
            "D1": pd.Timedelta(hours=23)}
    for tf, df in (("H1", h1), ("H4", h4), ("D1", d1)):
        upto = j + 1 if tf == "H1" else int(np.searchsorted(
            df["time"].values, np.datetime64(t - _lag[tf]),
            side="right"))
        sub = df.iloc[max(0, upto - 300):upto]
        out[tf] = {k: sub[k].values
                   for k in ("open", "high", "low", "close")}
    return out


def simulate(h1, h4, d1, atr_h1, setups, rule, *,
             weights=None, learn=False, kill_floor=None):
    """Govern every setup under one rule.  Returns rows."""
    hi, lo, cl = h1["high"].values, h1["low"].values, \
        h1["close"].values
    hours = h1["time"].dt.hour.values
    if type(rule) is not str or rule not in (
            "old4", "old6", "validity", "never"):
        # A respelled/unknown rule used to fall through every
        # branch and silently behave as the "never" control.
        raise ValueError(f"unknown validity rule {rule!r}")
    if kill_floor is not None and _fin(kill_floor) is None:
        raise ValueError(f"kill_floor must be finite: {kill_floor!r}")
    weights = weights or V.EvidenceWeights()
    pending_learn = []   # (resolve_bar, evidence, conviction, y)
    rows = []
    for s in setups:
        i, d = s["i"], s["d"]
        # Walk-forward learning: apply only resolutions whose
        # outcome bar is already past at placement time... and
        # as bars advance inside the wait (checked per bar).
        state = V.ValidityState(prior=0.6)
        touches = 0
        bars_in_zone = 0
        was_in_zone = False
        filled = killed = None
        kill_bar = fill_bar = None
        last_evidence, last_conv = [], state.conviction
        for j in range(i + 1, min(len(h1), i + MAX_WAIT)):
            if learn:
                due = [p for p in pending_learn if p[0] <= j]
                pending_learn = [p for p in pending_learn
                                  if p[0] > j]
                for _, ev, conv, y in due:
                    weights.learn(ev, conviction=conv,
                                  outcome_valid=y)
            age = j - i
            # Fill check first: price arriving at the level on
            # this bar fills before any close-based judgment.
            if (d > 0 and lo[j] <= s["level"]) or \
                    (d < 0 and hi[j] >= s["level"]):
                filled, fill_bar = True, j
                break
            in_zone = s["zone"][0] <= cl[j] <= s["zone"][1]
            if in_zone:
                bars_in_zone += 1
                if not was_in_zone:
                    touches += 1
            was_in_zone = in_zone
            if rule == "old4" and age >= 4:
                killed, kill_bar = "bar_expiry_4", j
                break
            if rule == "old6" and age >= 6:
                killed, kill_bar = "bar_expiry_6", j
                break
            if rule == "validity":
                atr = float(atr_h1[j]) or s["atr"]
                ctx = {
                    "direction": d, "level": s["level"],
                    "invalidation": s["inv"],
                    "zone": s["zone"], "target": s["target"],
                    "atr": atr, "price": float(cl[j]),
                    "frames": frames_at(h1, h4, d1, j),
                    "entry_tf": "H1", "hour_utc": int(hours[j]),
                    "age_bars": age, "touches": touches,
                    "bars_in_zone": bars_in_zone, "kind": "limit"}
                ev = V.gather_evidence(ctx)
                verdict = V.rejudge(state, ev, weights)
                last_evidence, last_conv = ev, verdict.conviction
                floor = (V.KILL_CONVICTION if kill_floor is None
                         else float(kill_floor))
                if verdict.conviction < floor:
                    killed, kill_bar = "conviction_collapse", j
                    break
        row = {"i": i, "d": d, "level": s["level"],
               "filled": bool(filled), "kill": killed,
               "fill_age": (fill_bar - i) if filled else None,
               "kill_age": (kill_bar - i) if killed else None,
               "censored": not filled and not killed}
        if filled:
            r, res_bar = outcome(h1, fill_bar, d, s["level"],
                                 s["inv"], s["target"])
            row["r"] = r
            if r is None:
                row["censored"] = True
            if learn and r is not None:
                pending_learn.append(
                    (res_bar, last_evidence, last_conv, r > 0))
        elif killed:
            # Counterfactual: what if it had stayed resting?
            cf_fill = None
            for j in range(kill_bar + 1,
                           min(len(h1), i + MAX_WAIT)):
                if (d > 0 and lo[j] <= s["level"]) or \
                        (d < 0 and hi[j] >= s["level"]):
                    cf_fill = j
                    break
            if cf_fill is not None:
                r, res_bar = outcome(h1, cf_fill, d, s["level"],
                                     s["inv"], s["target"])
                row["cf_r"] = r
                row["cf_fill_age"] = cf_fill - i
                if learn and r is not None:
                    # Kill was right iff counterfactual lost.
                    pending_learn.append(
                        (res_bar, last_evidence, last_conv,
                         r > 0))
            else:
                row["cf_r"] = None
                if learn:
                    pending_learn.append(
                        (i + MAX_WAIT, last_evidence, last_conv,
                         False))
        rows.append(row)
    return rows, weights


def stats(rows):
    fills = [r for r in rows if r["filled"]]
    kills = [r for r in rows if r["kill"]]
    rs, _nf, _cen = _finite_rs([r.get("r") for r in fills])
    return _basis({
        "nonfinite": _nf, "censored_r": _cen,
        "setups": len(rows), "fills": len(fills),
        "kills": len(kills),
        "censored": sum(r["censored"] for r in rows),
        "exp_r_per_fill": round(float(np.mean(rs)), 4)
        if rs else None,
        "total_r": round(float(np.sum(rs)), 2) if rs else 0.0,
        "exp_r_per_setup": round(float(np.sum(rs)) / len(rows), 4)
        if rows else None,
        "median_fill_age_bars": float(np.median(
            [r["fill_age"] for r in fills])) if fills else None,
        "median_kill_age_bars": float(np.median(
            [r["kill_age"] for r in kills])) if kills else None,
    }, _FLAT, "unspaced_all_candidates_v1",
        "population_once_subsets_inherit")


def main():
    h1, h4, d1 = load("H1"), load("H4"), load("D1")
    atr_h1 = atr_series(h1["high"].values, h1["low"].values,
                        h1["close"].values)
    setups = build_population(h1, h4, atr_h1)
    print(f"population: {len(setups)} pending limits "
          f"({sum(s['d'] > 0 for s in setups)} long / "
          f"{sum(s['d'] < 0 for s in setups)} short)")
    out = {"population": len(setups)}
    results = {}
    for rule in ("old4", "old6", "validity", "never"):
        rows, _ = simulate(h1, h4, d1, atr_h1, setups, rule)
        results[rule] = rows
        out[rule] = stats(rows)
        print(rule, out[rule])
    # Rescued: filled under validity after old4 would have
    # cancelled (fill_age > 4), and their expectancy.
    rescued = [r for r in results["validity"]
               if r["filled"] and r["fill_age"] > 4]
    out["rescued_after_4"] = {
        "n": len(rescued),
        "exp_r": round(float(np.mean(
            [r["r"] for r in rescued])), 4) if rescued else None,
        "total_r": round(float(np.sum(
            [r["r"] for r in rescued])), 2) if rescued else 0.0,
        "max_fill_age_bars": max(
            (r["fill_age"] for r in rescued), default=None)}
    print("rescued_after_4", out["rescued_after_4"])
    # Early kills: validity killed before bar 4; counterfactual
    # of those fills (avoided losses vs missed wins).
    early = [r for r in results["validity"]
             if r["kill"] and r["kill_age"] < 4]
    early_cf = [r["cf_r"] for r in early if r.get("cf_r")
                is not None]
    out["validity_kills_before_4"] = {
        "n": len(early),
        "would_have_filled": len(early_cf),
        "cf_exp_r": round(float(np.mean(early_cf)), 4)
        if early_cf else None,
        "cf_total_r_avoided": round(float(np.sum(early_cf)), 2)
        if early_cf else 0.0}
    print("validity_kills_before_4",
          out["validity_kills_before_4"])
    # All validity kills: counterfactual honesty.
    kills = [r for r in results["validity"] if r["kill"]]
    cf = [r["cf_r"] for r in kills if r.get("cf_r") is not None]
    out["validity_kills_all"] = {
        "n": len(kills), "would_have_filled": len(cf),
        "cf_exp_r": round(float(np.mean(cf)), 4) if cf else None}
    print("validity_kills_all", out["validity_kills_all"])
    # Halves for the validity rule.
    half = len(setups) // 2
    for name, part in (("h1", results["validity"][:half]),
                       ("h2", results["validity"][half:])):
        out[f"validity_{name}"] = stats(part)
        print(f"validity_{name}", out[f"validity_{name}"])
    # Learning variant (walk-forward).
    rows_l, w = simulate(h1, h4, d1, atr_h1, setups, "validity",
                         learn=True)
    out["validity_learned"] = stats(rows_l)
    out["learned_weights"] = {
        k: round(v, 3) for k, v in sorted(w.weights.items())}
    out["learn_outcomes"] = w.outcomes
    print("validity_learned", out["validity_learned"])
    print("learned_weights", out["learned_weights"],
          "outcomes", w.outcomes)
    # Kill-floor sensitivity (labelled variants).
    for floor in (0.25, 0.45):
        rows_f, _ = simulate(h1, h4, d1, atr_h1, setups,
                             "validity", kill_floor=floor)
        out[f"validity_floor_{floor}"] = stats(rows_f)
        print(f"validity_floor_{floor}",
              out[f"validity_floor_{floor}"])
    if not len(setups):
        print("INCONCLUSIVE: zero measured sample — "
              "report not overwritten")
        return 3
    dest = Path.home() / "workspace/gs-validity-verify"
    if dest.is_symlink() or (dest / "replay.json").is_symlink() or ((dest / "replay.json").exists() and not (dest / "replay.json").is_file()):
        raise SystemExit(f"refusing symlinked dest dir: {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "replay.json").write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    print("wrote", dest / "replay.json")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: validity_replay.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: validity_replay.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
