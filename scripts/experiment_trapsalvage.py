"""GOD-CE salvage: measure trap-intelligence components standalone per playbook.

For each playbook (sweep_reversal, fvg_midline, trendline_retest):
  1. Subset MAP: baseline book trades split by trap state at the entry bar
     (boost / oppose / neutral) — where each component fires, how those
     trades did. Fake-breakout incidence reported (single-bar event, too
     sparse for a filter; it feeds the SFP latch).
  2. Book-level filter variants (the phase-routing lesson: a cell can look
     good while the book gets worse — only whole-book improvement counts):
       - boost_only   : keep candidates with direction-aligned trap boost
       - sfp_only     : keep candidates with direction-aligned SFP active
       - beyond_only  : keep candidates with direction-aligned beyond-FVG reclaim
       - ifvg_only    : keep candidates with direction-aligned iFVG test
       - nobait       : drop candidates with direction bait flag
       - nooppose     : drop candidates with opposed trap boost active
       - nolure       : drop candidates with direction lure flag
  3. Books use each playbook's REAL booking rule: the anchor's
     live_threshold=60 on signal.score (the 199-trade canary); sleeves
     unfiltered (threshold 0). Trap row read at the candidate's ENTRY bar
     (harness convention); trap memory is 12 bars.

A component earns promotion only if its variant improves the WHOLE
sequential book. No thresholds tuned — trap params are pine/godce defaults.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from experiment_salvage import (
    engine_gated_candidates,
    load_ctx_and_candidates,
    run_filter_experiment,
)

from goldenswing.backtest.harness import book_metrics, build_book
from goldenswing.features.traps import compute_trap_features

# Playbook booking thresholds (mirror the confluence books).
THRESHOLDS = {"sweep_reversal": 60.0, "fvg_midline": 0.0, "trendline_retest": 0.0}
# Canary: baseline books must reproduce the validated numbers.
CANARY = {
    "sweep_reversal": {"trades": 199, "return_pct": 28.92},
    "fvg_midline": {"trades": 48, "return_pct": 34.61},
    "trendline_retest": {"trades": 61, "return_pct": 15.40},
}



from math import isfinite as _isfinite



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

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
    elif (type(x).__module__ == "numpy"
            and type(x).__name__ in (
                "float64", "float32", "int64", "int32")):
        v = float(x.item())
    else:
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    # Exact types: a class NAMED int64 with a lying __int__
    # passed the old type-name check (scripts7a).
    if type(d) is int:
        return d in (1, -1)
    return (type(d).__module__ == "numpy"
            and type(d).__name__ in ("int64", "int32")
            and int(d.item()) in (1, -1))


def _idx_ok(i, n):
    if type(i) is int:
        v = i
    elif (type(i).__module__ == "numpy"
            and type(i).__name__ in ("int64", "int32")):
        v = int(i.item())
    else:
        return False
    return type(n) is int and 0 <= v < n


def _flag(v):
    """Trap flag: only True / finite 1 counts.  NaN, 'false',
    2.0, None are all False -- never truthiness."""
    if v is True or type(v).__name__ == "bool_" and bool(v):
        return True
    return _fin(v) == 1.0

def _dir_flags(row: pd.Series, direction: int) -> dict:
    keys = ("boost", "oppose", "bait", "lure", "sfp", "beyond",
            "ifvg", "fake")
    if not _dir_ok(direction):
        return {k: False for k in keys}
    long = int(direction) > 0
    return {
        "boost": _flag(row["trap_boost_long"] if long else row["trap_boost_short"]),
        "oppose": _flag(row["trap_boost_short"] if long else row["trap_boost_long"]),
        "bait": _flag(row["bait_long"] if long else row["bait_short"]),
        "lure": _flag(row["lure_long"] if long else row["lure_short"]),
        "sfp": _flag(row["sfp_bear_active"] if long else row["sfp_bull_active"]),
        "beyond": _flag(row["beyond_bull"] if long else row["beyond_bear"]),
        "ifvg": _flag(row["ifvg_demand"] if long else row["ifvg_supply"]),
        "fake": _flag(row["fake_brk_dn"] if long else row["fake_brk_up"]),
    }


def playbook_book(candidates, threshold: float, years: float):
    return build_book([c.outcome for c in candidates], threshold)


def subset_map(candidates, threshold: float, trap_df) -> dict:
    """Baseline book trades grouped by trap state at entry bar."""
    book = playbook_book(candidates, threshold, 0.0)
    groups: dict[str, list[float]] = {"boost": [], "oppose": [], "neutral": []}
    bait_rs, lure_rs = [], []
    fake_n = 0
    dropped = 0
    for o in book:
        if (not _idx_ok(o.entry_index, len(trap_df))
                or not _dir_ok(o.signal.direction)):
            dropped += 1
            continue
        f = _dir_flags(trap_df.iloc[o.entry_index], o.signal.direction)
        if f["fake"]:
            fake_n += 1
        if f["boost"]:
            groups["boost"].append(o.r_net)
        elif f["oppose"]:
            groups["oppose"].append(o.r_net)
        else:
            groups["neutral"].append(o.r_net)
        if f["bait"]:
            bait_rs.append(o.r_net)
        if f["lure"]:
            lure_rs.append(o.r_net)

    def summ(rs):
        clean, _nf, _cen = _finite_rs(rs)
        arr = np.array(clean, dtype=float)
        return {"n": int(len(arr)), "nonfinite": _nf,
                "censored": _cen,
                "avg_r": float(arr.mean()) if len(arr) else 0.0,
                "win_rate": float(np.mean(arr > 0) * 100) if len(arr) else 0.0,
                "total_r": float(arr.sum()) if len(arr) else 0.0}

    out = {k: summ(v) for k, v in groups.items()}
    out["bait"] = summ(bait_rs)
    out["lure"] = summ(lure_rs)
    out["fake_brk_trades"] = fake_n
    out["dropped_out_of_range"] = dropped
    return out


VARIANTS = {
    "boost_only": lambda c, f: f["boost"],
    "sfp_only": lambda c, f: f["sfp"],
    "beyond_only": lambda c, f: f["beyond"],
    "ifvg_only": lambda c, f: f["ifvg"],
    "nobait": lambda c, f: not f["bait"],
    "nooppose": lambda c, f: not f["oppose"],
    "nolure": lambda c, f: not f["lure"],
}


def run_all(trap_df=None) -> dict:
    ctx, playbooks, raw = load_ctx_and_candidates()
    gated = engine_gated_candidates(ctx, playbooks)
    if trap_df is None:
        print("computing trap features ...", flush=True)
        trap_df = compute_trap_features(ctx.df)
    assert len(trap_df) == len(ctx.df)

    results: dict = {}
    for name in ("sweep_reversal", "fvg_midline", "trendline_retest"):
        cands = gated[name]
        thr = THRESHOLDS[name]
        base_book = playbook_book(cands, thr, ctx.years)
        base = book_metrics(base_book, ctx.years)
        # canary
        can = CANARY[name]
        assert base["trades"] == can["trades"], \
            f"CANARY {name}: {base['trades']} != {can['trades']}"
        assert abs(base["return_pct"] - can["return_pct"]) < 0.5, \
            f"CANARY {name}: {base['return_pct']} != {can['return_pct']}"
        res = {"n_candidates": len(cands), "baseline": base,
               "subset_map": subset_map(cands, thr, trap_df), "variants": {}}
        for v, pred in VARIANTS.items():
            def keep(cand, trap_row, _p=pred):
                if trap_row is None:
                    return True
                return bool(_p(cand, _dir_flags(trap_row, cand.direction)))

            # trap row at ENTRY bar (harness convention)
            kept = [c for c in cands
                    if keep(c, trap_df.iloc[c.entry_index]
                            if c.entry_index < len(trap_df) else None)]
            filt_book = playbook_book(kept, thr, ctx.years)
            f_ = book_metrics(filt_book, ctx.years)
            cut_rs = np.array([c.outcome.r_net for c in cands if c not in kept])
            res["variants"][v] = {
                "n_kept": len(kept), "n_cut": len(cands) - len(kept),
                "base_trades": base["trades"], "filt_trades": f_["trades"],
                "base_ret": base["return_pct"], "filt_ret": f_["return_pct"],
                "base_pf": base["pf"], "filt_pf": f_["pf"],
                "base_avg_r": base["avg_r"], "filt_avg_r": f_["avg_r"],
                "cut_avg_r": float(cut_rs.mean()) if len(cut_rs) else 0.0,
                "cut_win": float(np.mean(cut_rs > 0) * 100) if len(cut_rs) else 0.0,
            }
        results[name] = res
    return results


def main():
    print(_reg_basis.basis_line("experiment_trapsalvage.py"))
    results = run_all()
    if not sum(res["n_candidates"]
               for res in results.values()):
        print("INCONCLUSIVE: zero candidates measured")
        return 3
    for name, res in results.items():
        b = res["baseline"]
        print(f"\n{'=' * 72}\n{name}  (candidates: {res['n_candidates']}, "
              f"threshold: {THRESHOLDS[name]})")
        print(f"baseline: n={b['trades']} ret={b['return_pct']:.2f}% "
              f"PF={b['pf']:.2f} win={b['win_rate']:.1f}% avgR={b['avg_r']:+.3f}")
        print("-- subset map (baseline book, trap state at entry bar) --")
        for k, s in res["subset_map"].items():
            if k == "fake_brk_trades":
                print(f"  fake-breakout trades in book: {s}")
                continue
            print(f"  {k:8s} n={s['n']:4d} avgR={s['avg_r']:+.3f} "
                  f"win={s['win_rate']:.1f}% totalR={s['total_r']:+.1f}")
        print("-- filter variants (whole-book, re-built) --")
        for v, d in res["variants"].items():
            print(f"  {v:12s} kept={d['n_kept']:4d} cut={d['n_cut']:4d} | "
                  f"n {d['base_trades']}->{d['filt_trades']} | "
                  f"ret {d['base_ret']:+.2f}%->{d['filt_ret']:+.2f}% | "
                  f"PF {d['base_pf']:.2f}->{d['filt_pf']:.2f} | "
                  f"cut avgR={d['cut_avg_r']:+.3f} win={d['cut_win']:.0f}%")
    return results


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_trapsalvage.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_trapsalvage.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    _r = main()
    raise SystemExit(_r if type(_r) is int else 0)
