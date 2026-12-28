"""Run the CHoCH -> FVG-midline -> opposing-OB sleeve experiment.

Produces the sleeve's two variants (OB target vs fixed 2R), the Combo-A
detector anchor book, and the detector's own CHoCH-adjacent slice, then
writes experiments/CHoCH_FVG_MID_OB.md.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.data import load_gold_h1, load_peers
from goldenswing.backtest.harness import (
    book_metrics,
    build_book,
    simulate_signal_v2,
    slice_stats,
)
from goldenswing.experiments.choch_fvg import (
    CHOCH_FRESH_BARS,
    find_fill,
    run_sleeve,
    scan_setups,
    select_ob_target,
    simulate_trade,
)
from goldenswing.features.engine import read_and_featurize
from goldenswing.golden.detector import GoldenSwingDetector
from goldenswing.modes.config import SWING
from goldenswing.reader.reader import MarketReader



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
    print(_reg_basis.basis_line("experiment_choch_fvg.py"))
    print(_reg_basis.basis_line("experiment_choch_fvg.py", secondary=True))
    print(_reg_basis.basis_line("experiment_choch_fvg.py", basis="anchor_book"))
    print(_reg_basis.basis_line("experiment_choch_fvg.py", basis="anchor_shadow"))
    print(_reg_basis.basis_line("experiment_choch_fvg.py", basis="halves"))
    print(_reg_basis.basis_line("experiment_choch_fvg.py", basis="choch_slice"))
    df = load_gold_h1()
    if len(df) < 2:
        print("INCONCLUSIVE: fewer than 2 bars — report not "
              "overwritten")
        return 3
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    mid_bar = len(df) // 2

    # ---- the sleeve ----------------------------------------------------
    res = run_sleeve()

    # halves for the sleeve books (regime-robustness read)
    states = MarketReader().read(df)
    setups = scan_setups(df, states)
    fills_a, fills_b = [], []
    for s in setups:
        fl = find_fill(df, s)
        if fl is None:
            continue
        fills_a.append(fl)
    outs_a, outs_b = [], []
    for fl in fills_a:
        from goldenswing.experiments.choch_fvg import FIXED_TP_R
        d = fl.setup.direction
        tgt = select_ob_target(df, states, fl)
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

    # ---- detector anchor: Combo-A swing book (must reproduce +25.62%) ---
    peers = load_peers()
    fstates = read_and_featurize(df, peers)
    det = GoldenSwingDetector(SWING.detector_config())
    sigs = det.scan(fstates)
    det_outs = [o for o in (simulate_signal_v2(df, s) for s in sigs)
                if o is not None]
    anchor = book_metrics(build_book(det_outs, 60.0), years)

    # ---- detector's own CHoCH-adjacent slice ----------------------------
    choch_outs = []
    for o in det_outs:
        st = fstates[o.signal.index]
        ev = st.last_structure_event
        if (ev is not None and ev.kind == "CHOCH"
                and ev.direction == o.signal.direction
                and st.structure_event_age is not None
                and st.structure_event_age <= CHOCH_FRESH_BARS):
            choch_outs.append(o)
    choch_shadow = slice_stats(choch_outs)
    choch_book = book_metrics(build_book(choch_outs, 60.0), years)

    # ---- direction split for the sleeve --------------------------------
    def dir_split(outcomes, d):
        sub = [o for o in outcomes if o.signal.direction == d]
        return slice_stats(sub), book_metrics(build_book(sub, 0.0), years)

    a_lng_s, a_lng_b = dir_split(outs_a, 1)
    a_sht_s, a_sht_b = dir_split(outs_a, -1)

    lines = []
    lines.append(_reg_basis.basis_line("experiment_choch_fvg.py"))
    lines.append(_reg_basis.basis_line("experiment_choch_fvg.py", secondary=True))
    lines.append(_reg_basis.basis_line("experiment_choch_fvg.py", basis="anchor_book"))
    lines.append(_reg_basis.basis_line("experiment_choch_fvg.py", basis="anchor_shadow"))
    lines.append(_reg_basis.basis_line("experiment_choch_fvg.py", basis="halves"))
    A = lines.append
    A("# Experiment: CHoCH -> FVG-midline -> opposing-OB (user sleeve)")
    A("")
    A("**Source:** user's own words from the LuxAlgo video: wait for a "
      "bullish CHoCH, enter at the midline of a bullish FVG, exit at the "
      "next opposing ('red') order block scaled by risk:reward.")
    A("")
    A(f"**Data:** GC=F H1, {res.bars} bars, {res.start} -> {res.end} "
      f"({res.years:.2f}y). Cost $0.45/oz, 1% risk, 72-bar horizon, "
      "v1 exit conventions (stop wins ties, adverse opens).")
    A("")
    A("## Funnel")
    A("")
    A(f"- Setups scanned (fresh CHoCH + paired untraded FVG midline): "
      f"{res.n_setups}")
    A(f"- Resting limits filled: {res.n_fills}")
    A(f"- Cancelled (FVG died or 24-bar expiry, not trades): "
      f"{res.n_cancelled}")
    A(f"- Filled but no qualifying opposing OB (>= 1R room): "
      f"{res.n_skipped_no_ob} (variant A only)")
    A("")
    A("## Books (one position at a time, sequential)")
    A("")
    A("| Book | Trades | Win% | PF | Avg R | Return | MaxDD | Sharpe | "
      "Avg hold |")
    A("|---|---|---|---|---|---|---|---|---|")
    A(_fmt_book("Sleeve A: FVG-mid + OB target", res.variant_a))
    A(_fmt_book("Sleeve B: FVG-mid + fixed 2R", res.variant_b))
    A(_fmt_book("Detector anchor (Combo A @60)", anchor))
    A(_fmt_book("Detector CHoCH-adjacent slice (@60)", choch_book))
    A("")
    A("## Shadow (every fill standalone)")
    A("")
    A("| Slice | n | Win% | PF | Avg R |")
    A("|---|---|---|---|---|")
    A(_fmt_shadow("Sleeve A shadow", res.shadow_a))
    A(_fmt_shadow("Sleeve B shadow", res.shadow_b))
    A(_fmt_shadow("Detector CHoCH-adjacent shadow", choch_shadow))
    A(_fmt_shadow("Sleeve A longs", a_lng_s))
    A(_fmt_shadow("Sleeve A shorts", a_sht_s))
    A("")
    A("## Window halves (sleeve books)")
    A("")
    A("| Book | Trades | Win% | PF | Avg R | Return | MaxDD | Sharpe | "
      "Avg hold |")
    A("|---|---|---|---|---|---|---|---|---|")
    A(_fmt_book("Sleeve A first half", a_h1))
    A(_fmt_book("Sleeve A second half", a_h2))
    A(_fmt_book("Sleeve B first half", b_h1))
    A(_fmt_book("Sleeve B second half", b_h2))
    A("")
    A("## Verdict")
    A("")
    A("_Filled in after the numbers land._")
    A("")
    out_path = (Path(__file__).resolve().parents[1] / "experiments"
                / "CHoCH_FVG_MID_OB.md")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.is_symlink() or (out_path.exists() and not out_path.is_file()):
        raise SystemExit(f"refusing symlinked report path: {out_path}")
    if not _write_report(out_path, "\n".join(lines)):
        raise SystemExit(f"refusing aliased report: {out_path}")
    print(f"setups={res.n_setups} fills={res.n_fills} "
          f"cancelled={res.n_cancelled} no_ob={res.n_skipped_no_ob}")
    print(f"A: {res.variant_a['return_pct']:+.2f}% "
          f"PF={res.variant_a['pf']:.2f} n={res.variant_a['trades']}")
    print(f"B: {res.variant_b['return_pct']:+.2f}% "
          f"PF={res.variant_b['pf']:.2f} n={res.variant_b['trades']}")
    print(f"anchor: {anchor['return_pct']:+.2f}% n={anchor['trades']}")
    print(f"detector CHoCH slice book: {choch_book['return_pct']:+.2f}% "
          f"n={choch_book['trades']}")
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_choch_fvg.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_choch_fvg.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
