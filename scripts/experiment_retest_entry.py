"""Run the JeaFx retest-entry sleeve experiment.

Produces, for each entry mode ("mid" = zone midline, "edge" = the
first-touched zone edge — the literal reading of the video), the
sleeve's two variants (next-highs pool target vs fixed 2R), books,
shadow grades, window halves, and the fill-rate read, then writes
experiments/RETEST_ENTRY.md.

The Combo-A anchor (+25.62%) and the CHoCH->FVG variant B (+25.88%,
PF 1.41) are quoted from their committed reports rather than re-run.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.data import load_gold_h1
from goldenswing.backtest.harness import book_metrics, build_book, slice_stats
from goldenswing.experiments.retest_entry import (
    ENTRY_EDGE,
    ENTRY_MID,
    FIXED_TP_R,
    find_fill,
    run_sleeve,
    scan_setups,
    select_pool_target,
    simulate_trade,
)
from goldenswing.features.engine import read_and_featurize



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



def _fmt_book(name, book):
    guard = _row_guard(name, _count(book.get("trades")),
                       [_fin(book.get(k)) for k in ("win_rate", "avg_r", "return_pct", "max_dd_pct", "sharpe", "avg_hold")],
                       pf=book.get("pf"))
    if guard:
        return guard
    return (f"| {name} | {book['trades']} | {book['win_rate']:.1f} | "
            f"{_pf(book['pf'])} | {book['avg_r']:+.3f} | "
            f"{book['return_pct']:+.2f}% | {book['max_dd_pct']:.2f}% | "
            f"{book['sharpe']:.2f} |"
            + (f" {book['avg_hold']:.1f} |" if True else ""))



def _fmt_shadow(name, s):
    guard = _row_guard(name, _count(s.get("n")),
                       [_fin(s.get(k)) for k in ("win_rate", "avg_r")],
                       pf=s.get("pf"))
    if guard:
        return guard
    return (f"| {name} | {s['n']} | {s['win_rate']:.1f} | {_pf(s['pf'])} | "
            f"{s['avg_r']:+.3f} |")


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


def main() -> int:
    print(_reg_basis.basis_line("experiment_retest_entry.py"))
    print(_reg_basis.basis_line("experiment_retest_entry.py", secondary=True))
    print(_reg_basis.basis_line("experiment_retest_entry.py", basis="halves"))
    print(_reg_basis.basis_line("experiment_retest_entry.py", basis="legacy_reference"))
    df = load_gold_h1()
    if len(df) < 2:
        print("INCONCLUSIVE: fewer than 2 bars — report not "
              "overwritten")
        return 3
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    mid_bar = len(df) // 2

    lines = []
    lines.append(_reg_basis.basis_line("experiment_retest_entry.py"))
    lines.append(_reg_basis.basis_line("experiment_retest_entry.py", secondary=True))
    A = lines.append
    A("# Experiment: JeaFx retest entry (sweep highs -> demand -> BoS -> "
      "retest)")
    A("")
    A("**Source:** JeaFx short, narration: downtrend sweeps the highs, "
      "trades down into HTF demand, a strong push breaks structure up, "
      "enter on the retest of the demand level, stop beneath the low, "
      "target the next highs. Mirrored for shorts.")
    A("")
    A("**Data:** GC=F H1, 11426 bars, 2024-10-11 04:00:00+00:00 -> "
      "2026-10-09 20:00:00+00:00 (1.99y). Cost $0.45/oz, 1% risk, "
      "72-bar horizon, v1 exit conventions (stop wins ties, adverse "
      "opens). Zones come from the repo's supply_demand family (fresh + "
      "daily-bias gated, the detector's zone convention).")
    A("")
    A("**Entry modes:** `mid` = resting limit at the zone midline (the "
      "FVG-midline experiment's convention); `edge` = resting limit at "
      "the first-touched zone edge (top for longs / bottom for shorts — "
      "the literal reading of \"bought when price retested that level\").")
    A("")

    states = read_and_featurize(df)
    for entry in (ENTRY_MID, ENTRY_EDGE):
        res = run_sleeve(entry=entry)

        setups = scan_setups(df, states, entry=entry)
        fills = []
        for s in setups:
            fl = find_fill(df, s)
            if fl is not None:
                fills.append(fl)
        outs_a, outs_b = [], []
        for fl in fills:
            d = fl.setup.direction
            tgt = select_pool_target(states, fl)
            if tgt is not None:
                outs_a.append(simulate_trade(df, fl, tgt))
            outs_b.append(simulate_trade(df, fl, fl.entry + d * FIXED_TP_R
                                         * fl.setup.risk))

        def halves(outcomes):
            h1 = [o for o in outcomes if o.signal.index < mid_bar]
            h2 = [o for o in outcomes if o.signal.index >= mid_bar]
            return (book_metrics(build_book(h1, 0.0), years / 2),
                    book_metrics(build_book(h2, 0.0), years / 2))

        a_h1, a_h2 = halves(outs_a)
        b_h1, b_h2 = halves(outs_b)

        def dir_split(outcomes, d):
            sub = [o for o in outcomes if o.signal.direction == d]
            return slice_stats(sub), book_metrics(build_book(sub, 0.0),
                                                 years)

        a_lng_s, _ = dir_split(outs_a, 1)
        a_sht_s, _ = dir_split(outs_a, -1)
        sbs = sum(1 for f in fills if f.same_bar_stop)
        sbs_pct = (sbs / len(fills) * 100) if fills else 0.0

        A(f"## Entry mode: `{entry}`")
        A("")
        A("### Funnel")
        A("")
        A(f"- Setups scanned (fresh BoS + fresh demand/supply + failed "
          f"opposite sweep): {res.n_setups}")
        A(f"- Resting limits filled: {res.n_fills}")
        fill_rate = (res.n_fills / res.n_setups * 100) if res.n_setups \
            else 0
        A(f"- Fill rate: {fill_rate:.1f}% — the retest-entry tradeoff")
        A(f"- Same-bar stops (fill bar also takes the stop): {sbs} "
          f"({sbs_pct:.1f}% of fills)")
        A(f"- Cancelled (24-bar expiry, retest never came): "
          f"{res.n_cancelled}")
        A(f"- Filled but no qualifying pool target (>= 1R room): "
          f"{res.n_skipped_no_pool} (variant A only)")
        A("")
        A("### Books (one position at a time, sequential)")
        A("")
        A("| Book | Trades | Win% | PF | Avg R | Return | MaxDD | Sharpe | "
          "Avg hold |")
        A("|---|---|---|---|---|---|---|---|---|")
        A(_fmt_book(f"Sleeve A ({entry}): retest + next-highs pool",
                    res.variant_a))
        A(_fmt_book(f"Sleeve B ({entry}): retest + fixed 2R", res.variant_b))
        A("")
        A("### Shadow (every fill standalone)")
        A("")
        A("| Slice | n | Win% | PF | Avg R |")
        A("|---|---|---|---|---|")
        A(_fmt_shadow(f"Sleeve A ({entry}) shadow", res.shadow_a))
        A(_fmt_shadow(f"Sleeve B ({entry}) shadow", res.shadow_b))
        A(_fmt_shadow(f"Sleeve A ({entry}) longs", a_lng_s))
        A(_fmt_shadow(f"Sleeve A ({entry}) shorts", a_sht_s))
        A("")
        A("### Window halves")
        A("")
        A("| Book | Trades | Win% | PF | Avg R | Return | MaxDD | Sharpe | "
          "Avg hold |")
        A("|---|---|---|---|---|---|---|---|---|")
        A(_fmt_book(f"Sleeve A ({entry}) first half", a_h1))
        A(_fmt_book(f"Sleeve A ({entry}) second half", a_h2))
        A(_fmt_book(f"Sleeve B ({entry}) first half", b_h1))
        A(_fmt_book(f"Sleeve B ({entry}) second half", b_h2))
        A("")

        print(f"[{entry}] setups={res.n_setups} fills={res.n_fills} "
              f"cancelled={res.n_cancelled} no_pool={res.n_skipped_no_pool} "
              f"sbs={sbs}")
        print(f"[{entry}] A: {res.variant_a['return_pct']:+.2f}% "
              f"PF={res.variant_a['pf']:.2f} n={res.variant_a['trades']}")
        print(f"[{entry}] B: {res.variant_b['return_pct']:+.2f}% "
              f"PF={res.variant_b['pf']:.2f} n={res.variant_b['trades']}")

    A("## Reference books (committed reports)")
    A("")
    A("| Book | Trades | Win% | PF | Avg R | Return | MaxDD | Sharpe | "
      "Avg hold |")
    A("|---|---|---|---|---|---|---|---|---|")
    A("| Combo A anchor @60 (VALIDATION.md) | 199 | 45.2 | 1.22 | +0.124 "
      "| +25.62% | 11.04% | 0.91 | 19.5 |")
    A("| CHoCH->FVG sleeve B @2R (CHoCH_FVG_MID_OB.md) | 97 | 45.4 | 1.41 "
      "| +0.250 | +25.88% | 8.85% | 1.11 | 11.8 |")
    A("")
    A("## Verdict")
    A("")
    A("_Filled in after the numbers land._")
    A("")
    out_path = (Path(__file__).resolve().parents[1] / "experiments"
                / "RETEST_ENTRY.md")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.is_symlink() or (out_path.exists() and not out_path.is_file()):
        raise SystemExit(f"refusing symlinked report path: {out_path}")
    if not _write_report(out_path, "\n".join(lines)):
        raise SystemExit(f"refusing aliased report: {out_path}")
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_retest_entry.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_retest_entry.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
