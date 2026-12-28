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
import re
from pathlib import Path

import numpy as np
import pandas as pd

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
    "non-overlap by exit bar (exit_bar_v1, greedy once "
    "over the population, subsets inherit kept), "
    "halves by bar count; "
    "sim-none censored and overlap drops counted, "
    "never silent; halves/exit-reasons/conviction subsets "
    "name their kept denominator, excluded and invalid")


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
            if (type(sim) not in (tuple, list)
                    or len(sim) < 6
                    or not (type(sim[4]) is int
                            or type(sim[4]) in _NP_INT)
                    or not touch.touch_index <= int(sim[4])
                    < len(df)):
                sim_none += 1
                continue
            _entry, _stop, _target, r, exit_idx, reason = sim
            exit_idx = int(exit_idx)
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


_NP_INT = (np.int8, np.int16, np.int32, np.int64,
           np.uint8, np.uint16, np.uint32, np.uint64)
_NP_NUM = _NP_INT + (np.float16, np.float32, np.float64)


def _fin(x):
    """Finite float or None; exact plain/numpy numbers only — a
    float subclass lies through __float__ (stored -5 claims
    +999) and can flip between check and use (scripts7c).
    Real numpy scalar classes only, never name spoofs."""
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

def stats(trades, n_bars):
    if not (type(n_bars) is int or type(n_bars) in _NP_INT) \
            or int(n_bars) <= 0:
        # Junk n_bars silently rewrote both halves before.
        raise ValueError(f"bad n_bars {n_bars!r}")
    n_bars = int(n_bars)
    _raw = list(trades or [])
    trades = [tr for tr in _raw
              if isinstance(tr, dict)
              and _idx_ok(tr.get("touch"), n_bars)
              and _idx_ok(tr.get("exit"), n_bars)
              and int(tr["exit"]) >= int(tr["touch"])]
    # Non-overlap by actual exit bar (exit_bar_v1),
    # shared with checklist/candles.
    kept = greedy_exit_bar([
        (int(tr["touch"]), int(tr["exit"]), tr)
        for tr in trades])
    def agg(rows, denominator_kept=None):
        _clean, _nf, _cen = _finite_rs([x.get("r") for x in rows])
        base = {"rows": len(rows), "spread_price": 0.24, "spread_source": "hardcoded_flat_assumed_unbound_not_per_bar_measured",
                **overlap_fields(
                    "population_once_subsets_inherit",
                    "exit_bar_v1"),
                "nonfinite": _nf,
                "censored": _cen}
        if denominator_kept is not None:
            # Half n alone hid the kept population it was
            # drawn from and the rows in the other half.
            base["denominator_kept"] = denominator_kept
            base["excluded_rows"] = denominator_kept - len(rows)
            base["share_of_kept_rows"] = (
                round(len(rows) / denominator_kept, 4)
                if denominator_kept else None)
        if not _clean:
            # No measured rows: no basis stamp over an
            # empty population (dilution guard).
            empty = {k: v for k, v in base.items()
                     if k not in ("spread_price",
                                  "spread_source")
                     and not k.startswith("overlap_")}
            return {"n": 0, **empty,
                    "row_basis_applies": False}
        rs = np.array(_clean)
        wins = rs[rs > 0].sum()
        losses = -rs[rs < 0].sum()
        return {"n": len(_clean), **base,
                "exp_r": round(float(rs.mean()), 4),
                "total_r": round(float(rs.sum()), 2),
                "pf": round(float(wins / losses), 3) if losses else None,
                "win": round(float((rs > 0).mean()), 3)}
    mid = n_bars // 2
    half1 = [x for x in kept if x["touch"] < mid]
    half2 = [x for x in kept if x["touch"] >= mid]
    assert len(half1) + len(half2) == len(kept)
    out = {"all": agg(kept, denominator_kept=len(kept)),
           "half1": agg(half1, denominator_kept=len(kept)),
           "half2": agg(half2, denominator_kept=len(kept)),
           "valid_trades": len(trades),
           "invalid_rows_dropped": len(_raw) - len(trades),
           "kept_nonoverlap": len(kept),
           "overlap_dropped": len(trades) - len(kept),
           "spread_price": 0.24,
           "spread_source":
               "hardcoded_flat_assumed_unbound_not_per_"
               "bar_measured",
           **overlap_fields(
               "population_once_subsets_inherit", "exit_bar_v1")}
    # Conviction presence denominator: clock trades carry
    # None, conviction trades a 0..1 value; junk/out-of-range
    # must not read as present evidence.
    conv_present = conv_missing = conv_invalid = 0
    for x in kept:
        value = x.get("conviction")
        if value is None:
            conv_missing += 1
        elif _fin(value) is None or not 0.0 <= _fin(value) <= 1.0:
            conv_invalid += 1
        else:
            conv_present += 1
    assert conv_present + conv_missing + conv_invalid == len(kept)
    out["conviction_denominator"] = {
        "kept": len(kept), "present": conv_present,
        "missing": conv_missing, "invalid": conv_invalid,
        "share_present_of_kept": (
            round(conv_present / len(kept), 4) if kept else None),
        "row_basis_applies": False}
    for field in ("wait_retrace", "wait_pattern", "hold"):
        measured = []
        for x in kept:
            v = _fin(x.get(field))
            if (v is None or v < 0 or v > n_bars
                    or v != int(v)
                    or (field != "hold"
                        and v > int(x["touch"]))):
                continue
            if field == "hold" and int(v) != (
                    int(x["exit"]) - int(x["touch"])):
                continue
            if field in ("wait_retrace", "wait_pattern"):
                _other = _fin(x.get(
                    "wait_pattern" if field == "wait_retrace"
                    else "wait_retrace"))
                if (_other is not None and _other >= 0
                        and v + _other > int(x["touch"])):
                    continue
            measured.append(v)
        out[f"{field}_max"] = (
            max(measured) if measured else None)
        out[f"{field}_denominator"] = {
            "kept": len(kept), "measured": len(measured),
            "invalid": len(kept) - len(measured),
            "row_basis_applies": False}
    reasons = {}
    invalid_reason = 0
    for x in kept:
        reason = x.get("reason")
        if (type(reason) is not str
                or not re.fullmatch(r"[a-z0-9_]+", reason)):
            invalid_reason += 1
            continue
        reasons[reason] = reasons.get(reason, 0) + 1
    assert sum(reasons.values()) + invalid_reason == len(kept)
    out["exit_reasons"] = reasons
    # Nested subset cells carry the same flat/exit-bar
    # basis as all/half rows: an extracted reason cell
    # must not borrow the document basis unnamed.
    _cell_basis = {
        "spread_price": 0.24,
        "spread_source":
            "hardcoded_flat_assumed_unbound_not_per_bar_"
            "measured",
        **overlap_fields(
            "population_once_subsets_inherit",
            "exit_bar_v1")}
    out["exit_reason_denominator"] = {
        "kept": len(kept), "invalid_reason": invalid_reason,
        "reasons": {
            name: {"n": n,
                   "share_of_kept": (
                       round(n / len(kept), 4) if kept else None),
                   **_cell_basis}
            for name, n in sorted(reasons.items())}}
    return out


def death_stage_accounting(engine):
    """Journaled death-stage sample vs deaths_total.

    Stage counts alone read as the whole death population;
    the journal is a sample, so name both denominators and
    refuse a sample larger than the total it samples.
    """
    missing_attrs = not (
        hasattr(engine, "deaths_total")
        and hasattr(engine, "deaths"))
    total = getattr(engine, "deaths_total", 0)
    if type(total) in _NP_INT:
        total = int(total)
    invalid_total = type(total) is not int or total < 0
    if invalid_total:
        total = None
    deaths = getattr(engine, "deaths", [])
    invalid_container = type(deaths) not in (list, tuple)
    if invalid_container:
        deaths = []
    stages = {}
    journaled = 0
    invalid = 0
    for death in deaths:
        journaled += 1
        stage = death.get("stage") if isinstance(death, dict) else None
        if type(stage) is not str or not stage:
            invalid += 1
            continue
        stages[stage] = stages.get(stage, 0) + 1
    exceeds = bool(total is not None and journaled > total)
    return {
        "invalid_deaths_container": invalid_container,
        "invalid_deaths_total": invalid_total,
        "missing_death_attrs": missing_attrs,
        "deaths_total": total,
        "journaled_sample": journaled,
        "invalid_stage": invalid,
        "unjournaled": (
            total - journaled
            if total is not None and journaled <= total
            and not invalid_container
            and not missing_attrs else None),
        "sample_exceeds_total": exceeds,
        "stages": {
            name: {"n": n,
                   "share_of_journaled": (
                       round(n / journaled, 4) if journaled else None),
                   "share_of_deaths_total": (
                       round(n / total, 4)
                       if total and not exceeds else None),
                   # Deaths are pre-trade counts, never
                   # charged/spaced: basis-inapplicable,
                   # never dressed in trade basis.
                   "row_basis_applies": False}
            for name, n in sorted(stages.items())}}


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
            death_accounting = death_stage_accounting(engine)
            s["death_stage_denominator"] = death_accounting
            s["death_stages_journaled_sample"] = {
                name: v["n"] for name, v in
                death_accounting["stages"].items()}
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
