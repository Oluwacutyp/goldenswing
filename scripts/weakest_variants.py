"""Predeclared variant replay for weakest playbooks (weakest lane).

Declared BEFORE measuring (compose/sequence/conviction/multi-TF,
SOUL.md S10). Subjects: retracement_trap, v_reversal, fvg_limit
(gate-passing audit: -0.154 n=218 / -0.158 n=80 / -0.034 n=252).
Prior dead variants (zone gate, displacement filter, reclaim
window) are NOT re-run. New angles only:
  base          gate-passing r_net as audited
  target1R/2R   exit geometry (fixed 1.5R may amputate/overreach)
  htf_aligned   H4 EMA200 agrees with direction (trend join)
  htf_counter   H4 EMA200 opposes (exhaustion against trend)
  session       London/NY hours 07-21 UTC
  confirm_close SEQUENCE: close beyond entry-bar extreme within
                3 bars, enter at that close (structure after setup)
  retest_mid    deep midpoint limit (entry/invalidation midpoint,
                24-bar fill window, invalidation close kills) —
                the geometry that rescued order_block
  long_only / short_only  asymmetry check
Stop-first, $0.24 spread as spread/risk, halves reported.
Wire rule: expectancy > 0 AND both halves > 0 AND n >= 30.
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured; candidate r_net rows name the producer charge proven per population from the precharged stamp. Legacy rows: re-run, never relabel.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from spread_naming import (candidate_named_row,
                           candidate_outcomes_for, named_row)
from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader

SPREAD = 0.24
NAMES = {"retracement_trap", "v_reversal", "fvg_limit"}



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

def summ(rs):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs:
        return {"n": 0, "nonfinite": _nf, "censored": _cen}
    h = len(rs) // 2
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen, "exp": round(float(np.mean(rs)), 4),
            "total": round(float(np.sum(rs)), 2),
            "h1": round(float(np.mean(rs[:h])), 4) if h else None,
            "h2": round(float(np.mean(rs[h:])), 4) if h else None}


def simulate(direction, entry, stop, inval, target_r, h, l, c, start,
             max_hold=96):
    if (not _dir_ok(direction) or _fin(entry) is None
            or _fin(stop) is None or _fin(inval) is None
            or _fin(target_r) is None or not float(target_r) > 0
            or not _idx_ok(start, len(c))
            or type(max_hold).__name__ not in ("int", "int64", "int32")
            or int(max_hold) <= 0):
        return None
    direction = int(direction)
    entry, stop, inval = float(entry), float(stop), float(inval)
    target_r = float(target_r)
    risk = (entry - stop) * direction
    if not risk > 0:
        return None
    if entry <= 0 or stop <= 0 or inval <= 0 \
            or (entry - inval) * direction <= 0 \
            or target_r > 10 or SPREAD / risk > 0.10:
        # Negative prices, wrong-side invalidation, absurd target
        # multiple and epsilon risk (no friction cap) minted R
        # in the variant sims (scripts8b).
        return None
    try:
        h, l, c = (np.asarray(x, dtype=float) for x in (h, l, c))
    except (TypeError, ValueError):
        return None
    if not (h.ndim == l.ndim == c.ndim == 1
            and len(h) == len(l) == len(c)
            and np.isfinite(h).all() and np.isfinite(l).all()
            and np.isfinite(c).all() and (c > 0).all()
            and (h >= c).all() and (l <= c).all()
            and (h >= l).all()):
        return None  # NaN/impossible bars (scripts8b)
    target = entry + direction * target_r * risk
    for k in range(start + 1, min(start + max_hold + 1, len(c))):
        if direction == 1 and c[k] < inval:
            return (c[k] - entry) / risk - SPREAD / risk
        if direction == -1 and c[k] > inval:
            return (entry - c[k]) / risk - SPREAD / risk
        # scripts9b: gap-through stop, exit at nearest extreme.
        if direction == 1:
            if l[k] <= stop:
                return (min(stop, h[k]) - entry) / risk \
                    - SPREAD / risk
            if h[k] >= target:
                return target_r - SPREAD / risk
        else:
            if h[k] >= stop:
                return (entry - max(stop, l[k])) / risk \
                    - SPREAD / risk
            if l[k] <= target:
                return target_r - SPREAD / risk
    return None


def _htf_aligned(h4, t, d):
    """True/False from the last H4 bar CLOSED by the H1 signal
    bar's close (t+1h); None when no closed H4 / bad direction.
    The forming H4 bar (open <= t < close) never aligns."""
    if not _dir_ok(d):
        return None
    try:
        closed = h4[h4.index + pd.Timedelta(hours=4)
                    <= pd.Timestamp(t) + pd.Timedelta(hours=1)]
    except Exception:  # noqa: BLE001 - degenerate time/index
        return None
    if not len(closed):
        return None
    close = _fin(closed["close"].iloc[-1])
    ema = _fin(closed["ema200"].iloc[-1])
    if close is None or ema is None or close == ema:
        return None
    return (close > ema) == (int(d) == 1)


def main():
    raw = {tf: obd.load(tf) for tf in ("M15", "H1", "H4", "D1")}
    frames = {tf: df.set_index(pd.DatetimeIndex(df["time"]))
              for tf, df in raw.items()}
    h1 = frames["H1"]
    _o, h, l, c = [h1[x].to_numpy(float)
                   for x in ("open", "high", "low", "close")]
    times = h1.index
    h4 = frames["H4"].copy()
    h4["ema200"] = h4["close"].ewm(span=200, adjust=False).mean()
    states = MarketReader().read(h1)
    months = (raw["M15"]["time"].iloc[-1]
              - raw["M15"]["time"].iloc[0]).days / 30.44
    out = {}
    for spec in PLAYBOOK_REGISTRY:
        if spec.name not in NAMES:
            continue
        pb = spec.playbook_class()
        ctx = EngineContext(df=h1, states=states, years=months / 12,
                            instrument="XAUUSD")
        cands = pb.candidates(ctx)
        keys = ("base", "target1R", "target2R", "htf_aligned",
                "htf_counter", "session", "confirm_close",
                "retest_mid", "long_only", "short_only")
        V = {k: [] for k in keys}
        VO = {k: [] for k in ("base", "htf_aligned",
                              "htf_counter", "session",
                              "long_only", "short_only")}
        for cand in cands:
            sig = cand.outcome.signal
            try:
                ok, _ = pb.check_context(cand, ctx)
            except Exception:  # noqa: BLE001
                ok = False
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2 if sig.entry_zone else 0)
            geo = assess_geometry(
                entry=entry, invalidation=sig.invalidation,
                targets=sig.targets, direction=sig.direction,
                atr=sig.atr)
            fric = assess_entry_friction(
                entry=entry, stop=sig.broker_stop or sig.invalidation,
                spread_price=SPREAD)
            if not (ok and cand.base_score >= pb.live_threshold
                    and not geo.refused
                    and not getattr(fric, "refused", False)):
                continue
            idx = cand.entry_index
            d = sig.direction
            if not _idx_ok(idx, len(times)) or not _dir_ok(d):
                continue
            stop = sig.broker_stop or sig.invalidation
            inval = sig.invalidation
            V["base"].append(cand.r_net)
            VO["base"].append(cand.outcome)
            V["target1R"].append(
                simulate(d, entry, stop, inval, 1.0, h, l, c, idx))
            V["target2R"].append(
                simulate(d, entry, stop, inval, 2.0, h, l, c, idx))
            t = times[idx]
            aligned = _htf_aligned(h4, t, d)
            if aligned is not None:
                _hk = "htf_aligned" if aligned else "htf_counter"
                V[_hk].append(cand.r_net)
                VO[_hk].append(cand.outcome)
            if 7 <= t.hour < 21:
                V["session"].append(cand.r_net)
                VO["session"].append(cand.outcome)
            _lk = "long_only" if d == 1 else "short_only"
            V[_lk].append(cand.r_net)
            VO[_lk].append(cand.outcome)
            for k in range(idx + 1, min(idx + 4, len(c))):
                if (d == 1 and c[k] > h[idx]) or \
                        (d == -1 and c[k] < l[idx]):
                    V["confirm_close"].append(
                        simulate(d, c[k], stop, inval, 1.5,
                                 h, l, c, k))
                    break
            mid = (entry + inval) / 2
            for k in range(idx + 1, min(idx + 25, len(c))):
                if (d == 1 and c[k] < inval) or \
                        (d == -1 and c[k] > inval):
                    break
                if (d == 1 and l[k] <= mid) or \
                        (d == -1 and h[k] >= mid):
                    V["retest_mid"].append(
                        simulate(d, mid, stop, inval, 1.5, h, l, c, k))
                    break
        # Own-simulate keys stamp the flat basis; candidate
        # r_net keys name the producer charge proven per
        # population from the precharged stamp.
        out[spec.name] = {
            k: (named_row(summ(v), SPREAD, overlap=("unspaced_all_candidates_v1", "per_subset_bucket")) if k in
                ("target1R", "target2R", "confirm_close",
                 "retest_mid") else candidate_named_row(
                     summ(v),
                     candidate_outcomes_for(v, VO[k]), overlap=("candidate_pool_producer_spacing_v1", "per_playbook"), pool_playbooks={spec.name: len(v)}))
            for k, v in V.items()}
        print(spec.name, json.dumps(out[spec.name], allow_nan=False), flush=True)
    if not any(v["base"]["n"] for v in out.values()):
        print("INCONCLUSIVE: zero base sample — report not overwritten")
        return 3
    if Path("/home/hatch/workspace/gs-weakest-verify/variants.json").is_symlink() or any(p.is_symlink() for p in Path("/home/hatch/workspace/gs-weakest-verify/variants.json").parents) or (Path("/home/hatch/workspace/gs-weakest-verify/variants.json").exists() and (not Path("/home/hatch/workspace/gs-weakest-verify/variants.json").is_file() or Path("/home/hatch/workspace/gs-weakest-verify/variants.json").stat().st_nlink > 1)):
        raise SystemExit("refusing symlinked report path")
    Path("/home/hatch/workspace/gs-weakest-verify/variants.json").write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    return 0




def main_multitf():
    """Predeclared round 2 (declared before measuring): same three
    detectors on M15 and H4 frames, gate-passing, base shape only.
    Owner multi-TF rule: single-TF verdict is artifact until proven.
    """
    raw = {tf: obd.load(tf) for tf in ("M15", "H4")}
    months = (raw["M15"]["time"].iloc[-1]
              - raw["M15"]["time"].iloc[0]).days / 30.44
    out = {}
    for tf, df0 in raw.items():
        df = df0.set_index(pd.DatetimeIndex(df0["time"]))
        states = MarketReader().read(df)
        for spec in PLAYBOOK_REGISTRY:
            if spec.name not in NAMES:
                continue
            pb = spec.playbook_class()
            ctx = EngineContext(df=df, states=states,
                                years=months / 12,
                                instrument="XAUUSD")
            rs = []
            ocs = []
            for cand in pb.candidates(ctx):
                sig = cand.outcome.signal
                try:
                    ok, _ = pb.check_context(cand, ctx)
                except Exception:  # noqa: BLE001
                    ok = False
                entry = sig.entry_ref or (
                    sum(sig.entry_zone) / 2 if sig.entry_zone else 0)
                geo = assess_geometry(
                    entry=entry, invalidation=sig.invalidation,
                    targets=sig.targets, direction=sig.direction,
                    atr=sig.atr)
                fric = assess_entry_friction(
                    entry=entry,
                    stop=sig.broker_stop or sig.invalidation,
                    spread_price=SPREAD)
                if ok and cand.base_score >= pb.live_threshold \
                        and not geo.refused \
                        and not getattr(fric, "refused", False):
                    rs.append(cand.r_net)
                    ocs.append(cand.outcome)
            out[f"{spec.name}@{tf}"] = candidate_named_row(
                summ(rs), candidate_outcomes_for(rs, ocs), overlap=("candidate_pool_producer_spacing_v1", "per_playbook"), pool_playbooks={spec.name: len(rs)})
            print(tf, spec.name, json.dumps(out[f"{spec.name}@{tf}"], allow_nan=False),
                  flush=True)
    if not any(v["n"] for v in out.values()):
        print("INCONCLUSIVE: zero sample — report not overwritten")
        return 3
    if Path("/home/hatch/workspace/gs-weakest-verify/multitf.json").is_symlink() or any(p.is_symlink() for p in Path("/home/hatch/workspace/gs-weakest-verify/multitf.json").parents) or (Path("/home/hatch/workspace/gs-weakest-verify/multitf.json").exists() and (not Path("/home/hatch/workspace/gs-weakest-verify/multitf.json").is_file() or Path("/home/hatch/workspace/gs-weakest-verify/multitf.json").stat().st_nlink > 1)):
        raise SystemExit("refusing symlinked report path")
    Path("/home/hatch/workspace/gs-weakest-verify/multitf.json").write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


def _cli(argv=None):
    if argv is not None and (type(argv) not in (list, tuple) or any(type(t) is not str for t in argv)):
        print("usage: weakest_variants.py [multitf]", file=sys.stderr)
        raise SystemExit(2)
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv in (["-h"], ["--help"]):
        print("usage: weakest_variants.py [multitf]")
        raise SystemExit(0)
    if argv == ["multitf"]:
        return main_multitf()
    if argv:
        print("usage: weakest_variants.py [multitf]",
              file=sys.stderr)
        raise SystemExit(2)
    return main()


if __name__ == "__main__":
    import sys as _sys
    raise SystemExit(_cli(_sys.argv[1:]))
