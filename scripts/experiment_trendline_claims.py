"""Run the three trendline-claim experiments and print report tables."""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.experiments import trendline_claims as T



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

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
    return v if math.isfinite(v) else None


def _count(x):
    v = _fin(x)
    return int(v) if v is not None and v >= 0 and v == int(v) else None


def _pf(pf) -> str:
    """PF cell: no-losses is n/a (undefined), never 'inf'."""
    if pf == float("inf"):
        return "n/a(no losses)"
    v = _fin(pf)
    return f"{v:.2f}" if v is not None and v >= 0 else "invalid"


def _row_guard(name, n, vals, pf=None):
    """Zero sample is INCONCLUSIVE and corrupt metrics are invalid;
    neither may print a fabricated 0.000 expectancy / 0.00 PF."""
    if n is None or any(v is None for v in vals) or (
            pf is not None and _pf(pf) == "invalid"):
        return f"| {name} | invalid |"
    if n == 0:
        return f"| {name} | 0 | INCONCLUSIVE (no sample) |"
    return None



def _q_row(label: str, q: dict) -> str:
    guard = _row_guard(label, _count(q.get("n_touches")),
                       [_fin(q.get(k)) for k in
                        ("bounce_rate", "mean_adverse_atr",
                         "median_adverse_atr", "failed_touch_rate")])
    if guard:
        return guard
    return (f"| {label:8s} | {q['n_lines']:5d} | {q['n_touches']:6d} | "
            f"{q['bounce_rate']:.3f} | {q['mean_adverse_atr']:+.3f} | "
            f"{q['median_adverse_atr']:+.3f} | {q['failed_touch_rate']:.3f} |")



def _ctx_row(label: str, s: dict) -> str:
    guard = _row_guard(label, _count(s.get("n")),
                       [_fin(s.get(k)) for k in ("avg_r", "win_rate")],
                       pf=s.get("pf"))
    if guard:
        return guard
    return (f"| {label:10s} | {s['n']:4d} | {s['avg_r']:+.3f} | "
            f"{s['win_rate']:5.1f} | {_pf(s['pf'])} |")



def _book_row(label: str, b: dict) -> str:
    guard = _row_guard(label, _count(b.get("trades")),
                       [_fin(b.get(k)) for k in ("win_rate", "avg_r", "return_pct", "max_dd_pct", "sharpe")],
                       pf=b.get("pf"))
    if guard:
        return guard
    return (f"| {label:12s} | {b['trades']:4d} | {b['win_rate']:5.1f} | "
            f"{_pf(b['pf'])} | {b['return_pct']:+7.2f}% | "
            f"{b['max_dd_pct']:5.2f}% | {b['sharpe']:+.2f} | "
            f"{b['avg_r']:+.3f} |")



def _shadow_row(label: str, s: dict) -> str:
    guard = _row_guard(label, _count(s.get("n")),
                       [_fin(s.get(k)) for k in ("win_rate", "avg_r")],
                       pf=s.get("pf"))
    if guard:
        return guard
    return (f"| {label:12s} | {s['n']:4d} | {s['win_rate']:5.1f} | "
            f"{_pf(s['pf'])} | {'':9s} | {'':7s} | {'':6s} | "
            f"{s['avg_r']:+.3f} |")


def main() -> int:
    print(_reg_basis.basis_line("experiment_trendline_claims.py"))
    print(_reg_basis.basis_line("experiment_trendline_claims.py", secondary=True))
    print(_reg_basis.basis_line("experiment_trendline_claims.py", basis="context_rows"))
    print(_reg_basis.basis_line("experiment_trendline_claims.py", basis="halves"))
    res = T.run_experiment()
    print(f"bars: {res['bars']}  {res['start']} -> {res['end']}")

    a = res["anchor"].book60
    print("\n== ANCHOR (COMBO_A + aoc @ >=60) ==")
    print(_book_row("anchor", a))
    ok = (abs(a["return_pct"] - 28.92) < 0.05 and a["trades"] == 199
          and abs(a["pf"] - 1.25) < 0.01)
    print("anchor reproduces:", "YES" if ok else "NO — STOP, CHECK FEED")
    if not ok:
        # Continuing past a failed anchor used to print claims
        # on an unverified feed and exit 0.
        return 1

    c29 = res["c29"]
    print("\n== CLAIM #29a: touch quality (shadow vs body anchors) ==")
    print("| conv.    | lines | touches | bounce | meanAdv | medAdv | "
          "failed |")
    print(_q_row("shadow", c29["quality_shadow"]))
    print(_q_row("body", c29["quality_body"]))
    print("\n== CLAIM #29b: entry context "
          f"(n_outcomes={c29['n_outcomes']}) ==")
    print("| bucket     | n    | avgR   | win%  | PF   |")
    for label, ctx in (("sh:touch", c29["context_shadow"]["touch"]),
                       ("sh:no_touch", c29["context_shadow"]["no_touch"]),
                       ("bd:touch", c29["context_body"]["touch"]),
                       ("bd:no_touch", c29["context_body"]["no_touch"])):
        print(_ctx_row(label, ctx))

    c30 = res["c30"]
    print("\n== CLAIM #30: wedges as continuation ==")
    print(f"wedges: {c30['n_wedges']} {c30['wedge_types']}  "
          f"breakouts: {c30['n_breakouts']}")
    br = c30["breakouts"]
    kinds: dict[str, list[float]] = {}
    for b in br:
        kinds.setdefault(b["kind"], []).append(b["drift_r"])
    import numpy as np
    print("| group              | n    | meanDrift | win%  |")
    for k, v in kinds.items():
        arr = np.array(v)
        print(f"| {k:18s} | {len(v):4d} | {arr.mean():+.3f}     | "
              f"{np.mean(arr > 0) * 100:5.1f} |")
    base = c30["base_rate"]
    print(f"| {'base_rate':18s} | {base['n']:4d} | "
          f"{base['mean_drift']:+.3f}     | {base['win_rate']:5.1f} |")
    bk = c30["book"]
    print("\n| book         | trds | win%  | PF   | return  | MaxDD | "
          "Sharpe | avgR   |")
    print(_shadow_row("shadow", bk["shadow"]))
    print(_book_row("book", bk["book"]))
    print(_book_row("book_h1", bk["book_h1"]))
    print(_book_row("book_h2", bk["book_h2"]))

    c31 = res["c31"]
    print(f"\n== CLAIM #31: trendline breakout-retest "
          f"(n_signals={c31['n_signals']}) ==")
    print("| book         | trds | win%  | PF   | return  | MaxDD | "
          "Sharpe | avgR   |")
    print(_shadow_row("shadow", c31["shadow"]))
    print(_book_row("book", c31["book"]))
    print(_book_row("book_h1", c31["book_h1"]))
    print(_book_row("book_h2", c31["book_h2"]))
    print("exit mix:", c31["exit_mix"])
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_trendline_claims.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_trendline_claims.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
