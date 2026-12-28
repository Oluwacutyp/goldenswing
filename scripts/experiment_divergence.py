"""Run the RSI-divergence experiment and print the report tables."""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.data import load_gold_h1, load_peers
from goldenswing.backtest.validation import COMBO_A
from goldenswing.experiments import divergence as D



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



def _book_row(label: str, res) -> str:
    b = res.book60
    guard = _row_guard(label, _count(b.get("trades")),
                       [_fin(b.get(k)) for k in ("win_rate", "avg_r", "return_pct", "max_dd_pct", "sharpe", "avg_hold")]
                       + [_fin(res.shadow60.get("avg_r"))],
                       pf=b.get("pf"))
    if guard:
        return guard
    return (f"| {label} | {res.n_signals} | {b['trades']} | "
            f"{b['win_rate']:.1f} | {_pf(b['pf'])} | {b['return_pct']:+.2f}% | "
            f"{b['max_dd_pct']:.2f}% | {b['sharpe']:.2f} | "
            f"{b['avg_r']:+.3f} | {res.shadow60['avg_r']:+.3f} |")



def _ctx_row(label: str, s: dict) -> str:
    guard = _row_guard(label, _count(s.get("n")),
                       [_fin(s.get(k)) for k in ("avg_r", "win")],
                       pf=s.get("pf"))
    if guard:
        return guard
    return (f"| {label:16s} | {s['n']:4d} | {s['avg_r']:+.3f} | "
            f"{s['win']:.3f} | {_pf(s['pf'])} |")


def main() -> int:
    print(_reg_basis.basis_line("experiment_divergence.py"))
    print(_reg_basis.basis_line("experiment_divergence.py", secondary=True))
    print(_reg_basis.basis_line("experiment_divergence.py", basis="context_buckets"))
    df = load_gold_h1()
    if len(df) < 2:
        print("INCONCLUSIVE: fewer than 2 bars")
        return 3
    print(f"bars: {len(df)}  {df.index[0]} -> {df.index[-1]}")
    peers = load_peers()
    print(f"peers: {sorted(peers) if peers else None}")

    variants = {
        "rsi14_drsi2": D.featurize(df, peers, rsi_period=14, min_drsi=2.0),
        "rsi9_drsi2": D.featurize(df, peers, rsi_period=9, min_drsi=2.0),
        "rsi14_drsi1": D.featurize(df, peers, rsi_period=14, min_drsi=1.0),
        "rsi14_drsi4": D.featurize(df, peers, rsi_period=14, min_drsi=4.0),
    }
    for name, states in variants.items():
        n_div = sum(len(s.features.divergence.divergences) for s in states)
        print(f"census {name}: active-divergence bar-slots={n_div} "
              f"{D.divergence_census(states)}")

    print("\n== ROLE 1: scored family (anchor = COMBO_A + aoc) ==")
    print("| config | signals | trades | win% | PF | return | MaxDD | "
          "Sharpe | avgR | shadow60 |")
    anchor, test14 = D.run_family_test(df, variants["rsi14_drsi2"])
    print(_book_row("anchor", anchor))
    print(_book_row("divergence rsi14", test14))
    _, test9 = D.run_family_test(df, variants["rsi9_drsi2"])
    print(_book_row("divergence rsi9", test9))
    for name, states in (("rsi14", variants["rsi14_drsi2"]),
                         ("rsi9", variants["rsi9_drsi2"])):
        hits, n = D.gate_firing_rate(df, states)
        print(f"gate firing {name}: {hits}/{n} signals carried a "
              f"divergence factor")

    print("\n== ROLE 2: entry context (anchor-signal shadow R) ==")
    print("| bucket | n | avgR | win | PF |")
    outcomes = D.anchor_outcomes(df, variants["rsi14_drsi2"])
    print(f"anchor signals simulated: {len(outcomes)}")
    for name, states in variants.items():
        print(f"-- {name} --")
        for bucket, s in D.context_table(states, outcomes).items():
            print(_ctx_row(bucket, s))
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_divergence.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_divergence.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
