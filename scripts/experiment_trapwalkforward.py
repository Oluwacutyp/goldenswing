"""Trap-salvage walk-forward: does the trap filter survive OOS?

Same expanding-window grid as scripts/walkforward.py (train 12mo, step
3mo, four OOS windows).  For each playbook and each trap variant, the
variant is applied as a candidate pre-filter (trap state read at the
ENTRY bar, from trap_df computed once on the full history — the state
machines are causal, no lookahead), then the playbook's validated
booking rule runs (anchor: live_threshold=60; sleeves: 0).

Variants under test (the ones that improved the full-sample book):
  - trendline_retest: boost_only
  - sweep_reversal:  boost_only, nobait, nooppose  (rescue check)

Also prints the IS (0-12mo) vs OOS (12-24mo) split for baseline vs
variant — both halves must agree in sign for a claim of stability.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from experiment_salvage import (  # noqa: E402
    engine_gated_candidates,
    load_ctx_and_candidates,
)
from experiment_trapsalvage import _dir_flags  # noqa: E402

from goldenswing.backtest.harness import book_metrics, build_book  # noqa: E402
from goldenswing.features.traps import compute_trap_features  # noqa: E402

THRESHOLDS = {"sweep_reversal": 60.0, "fvg_midline": 0.0, "trendline_retest": 0.0}
TESTS = {
    "trendline_retest": ("boost_only",),
    "sweep_reversal": ("boost_only", "nobait", "nooppose"),
    "fvg_midline": (),  # nothing improved the book; nothing to walk forward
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

def _months(df: pd.DataFrame):
    """Exact elapsed months from the first bar (back9c):
    ``.days`` truncated partial days, so a signal up to a
    day before the 12mo boundary was booked out-of-sample
    (scripts/walkforward.py fixed this shape; this script
    kept the truncation)."""
    return (df.index - df.index[0]).total_seconds() \
        / 86400.0 / 30.44


def _sound_candidates(cands, n_bars: int) -> list:
    """Candidates whose indices form a causal trade inside
    the frame (back9c, walkforward convention): exact
    signal/entry/exit, signal == outcome signal, entry at
    or after signal, exit at or after entry, no duplicate
    object double-booking a window.  The baseline book
    indexed ``months[c.signal_index]`` unchecked — a
    negative index wrapped to the last bar and booked a
    future candidate into an OOS window."""
    out, seen = [], set()
    for c in cands or []:
        if id(c) in seen:
            continue
        seen.add(id(c))
        si = getattr(c, "signal_index", None)
        oc = getattr(c, "outcome", None)
        sig = getattr(oc, "signal", None)
        if not _idx_ok(si, n_bars) \
                or not _dir_ok(getattr(c, "direction", None)) \
                or oc is None or sig is None \
                or getattr(sig, "index", None) != si \
                or not _idx_ok(getattr(oc, "entry_index", None),
                               n_bars) \
                or not _idx_ok(getattr(oc, "exit_index", None),
                               n_bars) \
                or not si <= oc.entry_index <= oc.exit_index:
            continue
        out.append(c)
    return out


def trap_filter(cands, variant: str, trap_df: pd.DataFrame):
    preds = {
        "boost_only": lambda f: f["boost"],
        "nobait": lambda f: not f["bait"],
        "nooppose": lambda f: not f["oppose"],
    }
    if variant not in preds:
        raise ValueError(
            f"unknown trap variant {variant!r}; "
            f"expected one of {sorted(preds)}")
    pred = preds[variant]

    def ok(c):
        i = c.entry_index
        if not _idx_ok(i, len(trap_df)) or not _dir_ok(c.direction):
            return False
        return bool(pred(_dir_flags(trap_df.iloc[i], c.direction)))

    return [c for c in cands if ok(c)]


def main() -> int:
    print(_reg_basis.basis_line("experiment_trapwalkforward.py"))
    ctx, playbooks, _ = load_ctx_and_candidates()
    gated = engine_gated_candidates(ctx, playbooks)
    if not sum(len(v) for v in gated.values()):
        print("INCONCLUSIVE: zero candidates measured")
        return 3
    print("computing trap features ...", flush=True)
    trap_df = compute_trap_features(ctx.df)
    assert len(trap_df) == len(ctx.df)

    df = ctx.df
    months = _months(df)
    total_months = float(months[-1])
    train_months, step_months = 12, 3
    if total_months <= train_months:
        print(f"INCONCLUSIVE: {total_months:.1f}mo sample "
              f"cannot form a {train_months}mo train window "
              "plus OOS windows — nothing measured.")
        return 3

    for name, variants in TESTS.items():
        if not variants:
            print(f"\n{name}: no surviving variant — skipped")
            continue
        cands = _sound_candidates(gated[name], len(df))
        thr = THRESHOLDS[name]
        print(f"\n{'=' * 78}\n{name} (threshold {thr})")
        print(f"{'window':>12} {'variant':>12} {'n':>5} {'ret%':>9} "
              f"{'PF':>6} {'win%':>6} {'avgR':>7}")
        is_all, oos_all = [], []
        for v in ("baseline",) + tuple(variants):
            vc = cands if v == "baseline" else trap_filter(cands, v, trap_df)
            start = train_months
            rows = []
            while start < total_months - 1e-9:
                end = min(start + step_months, total_months)
                wc = [c for c in vc
                      if start <= months[c.signal_index] < end]
                book = build_book([c.outcome for c in wc], thr)
                m = book_metrics(book, (end - start) / 12.0)
                rows.append((f"{start:.0f}-{end:.0f}mo", m))
                if v == "baseline":
                    oos_all.extend(book)
                start += step_months
            # IS (0-12) vs OOS (12-24) aggregates for this variant
            is_book = build_book(
                [c.outcome for c in vc if months[c.signal_index] < 12], thr)
            oos_book = build_book(
                [c.outcome for c in vc if months[c.signal_index] >= 12], thr)
            m_is = book_metrics(is_book, 1.0)
            m_oos = book_metrics(oos_book, total_months / 12.0 - 1.0)
            for win, m in rows:
                print(f"{win:>12} {v:>12} {m['trades']:>5} "
                      f"{m['return_pct']:>+9.2f} {m['pf']:>6.2f} "
                      f"{m['win_rate']:>6.1f} {m['avg_r']:>+7.3f}")
            print(f"{'IS 0-12mo':>12} {v:>12} {m_is['trades']:>5} "
                  f"{m_is['return_pct']:>+9.2f} {m_is['pf']:>6.2f} "
                  f"{m_is['win_rate']:>6.1f} {m_is['avg_r']:>+7.3f}")
            print(f"{'OOS 12-24mo':>12} {v:>12} {m_oos['trades']:>5} "
                  f"{m_oos['return_pct']:>+9.2f} {m_oos['pf']:>6.2f} "
                  f"{m_oos['win_rate']:>6.1f} {m_oos['avg_r']:>+7.3f}")

    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_trapwalkforward.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_trapwalkforward.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
