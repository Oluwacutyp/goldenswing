"""Run the OTE-as-entry-zone experiment (claim #60, ICT MMXM).

Compares the sweep-reversal playbook's confirmation trigger against a
resting limit at the OTE zone (62/70/79% fib of the manipulation leg),
same setups, Phase-2 exits held constant.  Writes
experiments/OTE_ENTRY.md.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.experiments.ote_entry import FIB_LEVELS, run_ote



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
                       [_fin(book.get(k)) for k in ("win_rate", "avg_r", "return_pct", "max_dd_pct", "sharpe")],
                       pf=book.get("pf"))
    if guard:
        return guard
    return (f"| {name} | {book['trades']} | {book['win_rate']:.1f} | "
            f"{_pf(book['pf'])} | {book['avg_r']:+.3f} | "
            f"{book['return_pct']:+.2f}% | {book['max_dd_pct']:.2f}% | "
            f"{book['sharpe']:.2f} |")



def _fmt_shadow(name, s):
    guard = _row_guard(name, _count(s.get("n")),
                       [_fin(s.get(k)) for k in ("win_rate", "avg_r")],
                       pf=s.get("pf"))
    if guard:
        return guard
    return (f"| {name} | {s['n']} | {s['win_rate']:.1f} | {_pf(s['pf'])} | "
            f"{s['avg_r']:+.3f} |")


def _halves(name, outcomes, mid_bar, years_half):
    from goldenswing.backtest.harness import book_metrics, build_book
    h1 = [o for o in outcomes if o.signal.index < mid_bar]
    h2 = [o for o in outcomes if o.signal.index >= mid_bar]
    b1 = book_metrics(build_book(h1, 60.0), years_half)
    b2 = book_metrics(build_book(h2, 60.0), years_half)
    def _half(label, b):
        guard = _row_guard(label, _count(b.get("trades")),
                           [_fin(b.get("return_pct"))], pf=b.get("pf"))
        if guard:
            return guard
        return (f"| {label} | {b['trades']} | "
                f"{b['return_pct']:+.2f}% | {_pf(b['pf'])} |")
    return _half(f"{name} H1", b1) + "\n" + _half(f"{name} H2", b2)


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
    print(_reg_basis.basis_line("experiment_ote_entry.py"))
    print(_reg_basis.basis_line("experiment_ote_entry.py", secondary=True))
    print(_reg_basis.basis_line("experiment_ote_entry.py", basis="anchor_book"))
    print(_reg_basis.basis_line("experiment_ote_entry.py", basis="anchor_shadow"))
    print(_reg_basis.basis_line("experiment_ote_entry.py", basis="halves"))
    print(_reg_basis.basis_line("experiment_ote_entry.py", basis="anchor_halves"))
    res = run_ote()
    mid_bar = res.bars // 2
    years_half = res.years / 2.0

    # Strict same-setup anchor: only the signals that produced OTE setups.
    from goldenswing.backtest.harness import book_metrics, build_book
    setup_idx = set(res.setup_indices)
    anchor_same = [o for o in res.anchor_outcomes
                   if o.signal.index in setup_idx]
    anchor_same_book = book_metrics(build_book(anchor_same, 60.0), res.years)
    if not res.n_setups or not anchor_same_book.get("trades"):
        # Zero sample overwrote the report and exited 0.
        print("INCONCLUSIVE: no OTE setups / anchor trades; "
              "report not overwritten")
        return 3

    lines = []
    lines.append(_reg_basis.basis_line("experiment_ote_entry.py"))
    lines.append(_reg_basis.basis_line("experiment_ote_entry.py", secondary=True))
    lines.append(_reg_basis.basis_line("experiment_ote_entry.py", basis="anchor_book"))
    lines.append(_reg_basis.basis_line("experiment_ote_entry.py", basis="anchor_shadow"))
    lines.append(_reg_basis.basis_line("experiment_ote_entry.py", basis="halves"))
    A = lines.append
    A("# Experiment: OTE as the entry zone (claim #60)")
    A("")
    A("**Claim (ICT MMXM, mined 2026-10-11):** after the manipulation leg "
      "(sweep + displacement), place a resting limit at the Optimal Trade "
      "Entry zone (62-79% fib retracement), confluent with the displacement "
      "order block — instead of chasing a confirmation trigger.")
    A("")
    A(f"**Data:** GC=F H1, {res.bars:,} bars, {res.start} -> {res.end} "
      f"({res.years:.2f}y). $0.45/oz cost, Phase-2 exits, 72-bar horizon.")
    A("")
    A(f"**Universe:** {res.n_signals} detector sweep_reversal signals @ "
      f">=60 (the confirmed sweep universe); {res.n_setups} produced an "
      "OTE setup (fib zone + OB confluence + pullback side).")
    A("")
    A("## Books (one position at a time, entry mechanic is the variable)")
    A("")
    A("| Book | Trades | Win% | PF | Avg R | Return | MaxDD | Sharpe |")
    A("|---|---|---|---|---|---|---|---|")
    A(_fmt_book("Anchor (confirmation trigger)", res.anchor_book))
    A(_fmt_book("Anchor on OTE setups only", anchor_same_book))
    for fib in FIB_LEVELS:
        fr = res.fib[fib]
        A(_fmt_book(f"OTE {int(fib*100)}% limit", fr["book"]))
    A("")
    A("## Shadow (every fill standalone)")
    A("")
    A("| Slice | n | Win% | PF | Avg R |")
    A("|---|---|---|---|---|")
    A(_fmt_shadow("Anchor sweep slice", res.anchor_shadow))
    for fib in FIB_LEVELS:
        fr = res.fib[fib]
        A(_fmt_shadow(f"OTE {int(fib*100)}% fills", fr["shadow"]))
    A("")
    A("## Fill mechanics per fib level")
    A("")
    A("| Fib | Setups | Fills | Fill rate | Expired/violated | Risk-band skip |")
    A("|---|---|---|---|---|---|")
    for fib in FIB_LEVELS:
        fr = res.fib[fib]
        A(f"| {int(fib*100)}% | {res.n_setups} | {fr['n_fills']} | "
          f"{fr['fill_rate']:.1%} | {fr['n_expired']} | {fr['n_risk_skip']} |")
    A("")
    A("## The two questions the experiment was built to answer")
    A("")
    A("**1. Fill-price improvement** (OTE fill vs the anchor's next-bar-open "
      "entry, in OTE-risk units; positive = OTE got the better price):")
    A("")
    for fib in FIB_LEVELS:
        fr = res.fib[fib]
        A(f"- {int(fib*100)}%: {fr['fill_improve_avg_r']:+.3f}R per filled trade")
    A("")
    A("**2. Missed-trade cost** (what the anchor did with the setups the "
      "OTE limit never filled — the runners that never pulled back):")
    A("")
    for fib in FIB_LEVELS:
        fr = res.fib[fib]
        A(f"- {int(fib*100)}%: {fr['missed_n']} missed setups, "
          f"avg {fr['missed_avg_r']:+.3f}R, total {fr['missed_total_r']:+.1f}R")
    A("")
    A("## Window halves (regime robustness)")
    A("")
    A("| Book | Trades | Return | PF |")
    A("|---|---|---|---|")
    A(_halves("Anchor", res.anchor_outcomes, mid_bar, years_half))
    for fib in FIB_LEVELS:
        fr = res.fib[fib]
        A(_halves(f"OTE {int(fib*100)}%", fr["outcomes"], mid_bar,
                  years_half))
    A("")
    A("## Verdict")
    A("")
    # Derived from THIS run only (see marco_sweep note).
    if not res.n_setups or not anchor_same_book.get("trades"):
        A("**INCONCLUSIVE: no OTE setups / anchor trades in "
          "this run; no verdict is claimed.**")
    else:
        A(f"- Anchor on OTE setups: "
          f"{anchor_same_book['return_pct']:+.2f}% "
          f"({anchor_same_book['trades']} trades).")
        for fib in FIB_LEVELS:
            fr = res.fib[fib]
            A(f"- OTE {int(fib*100)}%: "
              f"{fr['book']['return_pct']:+.2f}% "
              f"({fr['book']['trades']} trades), fill "
              f"improvement {fr['fill_improve_avg_r']:+.3f}R, "
              f"missed {fr['missed_n']} setups averaging "
              f"{fr['missed_avg_r']:+.3f}R.")
        A("")
        A("Read the tables above for the verdict; this section "
          "asserts nothing the run did not measure.")
    A("")
    A("## Honest limits")
    A("")
    A("- One instrument (gold H1), one 2-year bullish window, in-sample.")
    A("- The OTE stop sits 0.25 ATR beyond the sweep extreme; the anchor's "
      "stop sits 0.15 + 0.25 = 0.40 ATR beyond it (detector invalidation + "
      "harness buffer). The 0.15 ATR delta is disclosed, not hidden.")
    A("- Pools ahead are the signal bar's pools for both variants.")
    A("- The MMXM model also uses SMT divergence and session filters we "
      "do not model; this tests the OTE entry mechanic alone.")

    out = Path(__file__).resolve().parents[1] / "experiments" / "OTE_ENTRY.md"
    if out.is_symlink() or (out.exists() and not out.is_file()):
        raise SystemExit(f"refusing symlinked report path: {out}")
    if not _write_report(out, "\n".join(lines) + "\n"):
        raise SystemExit(f"refusing aliased report: {out}")
    print(f"wrote {out}")
    print()
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_ote_entry.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_ote_entry.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
