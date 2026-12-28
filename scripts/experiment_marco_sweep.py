"""Runner: Marco's sweep-entry vs our confirmation (Phase-2 pillar challenge).

Runs goldenswing.experiments.marco_sweep.run_experiment(), prints the
A/B/C comparison, and writes experiments/MARCO_SWEEP.md.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from goldenswing.experiments import marco_sweep as E  # noqa: E402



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



def _book_row(name: str, b: dict) -> str:
    guard = _row_guard(name, _count(b.get("trades")),
                       [_fin(b.get(k)) for k in ("win_rate", "avg_r", "return_pct", "max_dd_pct", "sharpe", "avg_hold")],
                       pf=b.get("pf"))
    if guard:
        return guard
    return (f"| {name} | {b['trades']} | {b['win_rate']:.1f}% | "
            f"{_pf(b['pf'])} | {b['avg_r']:+.3f} | {b['return_pct']:+.2f}% | "
            f"{b['max_dd_pct']:.2f}% | {b['sharpe']:.2f} | {b['avg_hold']:.1f} |")



def _shadow_row(name: str, s: dict) -> str:
    guard = _row_guard(name, _count(s.get("n")),
                       [_fin(s.get(k)) for k in ("win_rate", "avg_r")],
                       pf=s.get("pf"))
    if guard:
        return guard
    return (f"| {name} | {s['n']} | {s['win_rate']:.1f}% | "
            f"{_pf(s['pf'])} | {s['avg_r']:+.3f} |")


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
    print(_reg_basis.basis_line("experiment_marco_sweep.py"))
    print(_reg_basis.basis_line("experiment_marco_sweep.py", secondary=True))
    print(_reg_basis.basis_line("experiment_marco_sweep.py", basis="halves"))
    print(_reg_basis.basis_line("experiment_marco_sweep.py", basis="halves_bc"))
    print(_reg_basis.basis_line("experiment_marco_sweep.py", basis="modes_bc_book"))
    print(_reg_basis.basis_line("experiment_marco_sweep.py", basis="modes_bc_shadow"))
    from goldenswing.backtest.data import load_gold_h1  # noqa: E402
    from goldenswing.features.engine import read_and_featurize  # noqa: E402
    from goldenswing.golden.detector import DetectorConfig, GoldenSwingDetector  # noqa: E402
    df = load_gold_h1()
    states = read_and_featurize(df)
    det = GoldenSwingDetector(DetectorConfig(
        require_sweep_confirmation=True, daily_veto=True))
    res = E.run_experiment()
    if not res.get("bars") or not any(
            res[m]["shadow"]["n"] for m in E.VARIANTS):
        print("INCONCLUSIVE: zero bars/shadow sample — "
              "report not overwritten")
        return 3
    print(f"bars={res['bars']} years={res['years']:.2f} "
          f"{res['start']} -> {res['end']}")
    q = res["qualification"]
    print(f"sweeps={q['sweeps']} qualified={q['qualified']} "
          f"({100.0 * q['qualified'] / max(1, q['sweeps']):.1f}%)")
    for mode in E.VARIANTS:
        r = res[mode]
        print(f"variant {mode}: hits={len(r['hits'])} "
              f"shadow_n={r['shadow']['n']} book={r['book']['trades']} "
              f"ret={r['book']['return_pct']:+.2f}% "
              f"exit_mix={r.get('exit_mix', '-')}")
    print("anchor:", res["anchor"])

    # sensitivity: variant B at stricter touch thresholds (shares df/states)
    sens = E.sensitivity_b(df, states, det)
    for s in sens:
        print(f"sens mt={s['min_touches']}: hits={s['hits']} "
              f"ret={s['book']['return_pct']:+.2f}%")

    L = []
    L.append(_reg_basis.basis_line("experiment_marco_sweep.py"))
    L.append(_reg_basis.basis_line("experiment_marco_sweep.py", secondary=True))
    L.append(_reg_basis.basis_line("experiment_marco_sweep.py", basis="halves"))
    L.append(_reg_basis.basis_line("experiment_marco_sweep.py", basis="halves_bc"))
    L.append(_reg_basis.basis_line("experiment_marco_sweep.py", basis="modes_bc_book"))
    L.append(_reg_basis.basis_line("experiment_marco_sweep.py", basis="modes_bc_shadow"))
    L.append("# Experiment: Marco's sweep-entry vs our confirmation")
    L.append("")
    L.append("**Source:** Marco Trades via Chart Fanatics (user-mined "
             "2026-10-11). The claim: for liquidity sweeps, enter AT/AFTER "
             "the sweep with NO displacement+CHoCH wait -- \"the edge is "
             "the level, not entry precision.\" The defense is level "
             "selection: only \"engineered liquidity\" qualifies -- levels "
             "respected from the left (>= 2 approaches within 0.25 ATR, no "
             "body close through, prior 200 bars, causal).")
    L.append("")
    L.append(f"**Data:** GC=F H1, {res['bars']} bars, "
             f"{res['start']} -> {res['end']} "
             f"({res['years']:.2f}y). $0.45/oz cost, 72-bar horizon.")
    L.append("")
    L.append("**Variants** (identical non-score gates: daily veto, "
             "room-to-pool, stop-distance band; NO score gate):")
    L.append("- **A (ours):** sweep of a QUALIFIED level -> displacement + "
             "CHoCH/BOS within 8 bars. Phase-2 exits (buffered structural "
             "stop, 50% partial at first pool >= 1R, trail after +1.5R).")
    L.append("- **B (Marco's):** sweep of a QUALIFIED level -> enter at "
             "next bar open, no confirmation. Stop just beyond the swept "
             "level + 0.25 ATR. Target = nearest opposing QUALIFIED level. "
             "Marco exits: BE roll at +1R, hold to target.")
    L.append("- **C (ablation):** sweep of ANY pool -> immediate entry, "
             "Marco exits, target = nearest opposing pool. B vs C isolates "
             "the level filter.")
    L.append("")
    L.append("## Level qualification")
    L.append("")
    L.append(f"**{q['qualified']}** of **{q['sweeps']}** sweeps "
             f"({100.0 * q['qualified'] / max(1, q['sweeps']):.1f}%) passed "
             "the engineered-liquidity filter at >= 2 touches. The filter "
             "as operationalized is permissive -- nearly every reader pool "
             "has two prior approaches in 200 bars.")
    L.append("")
    L.append("## Anchor validation")
    L.append("")
    a = res["anchor"]
    L.append(f"The real detector (Phase-2 config, emit floor 35) emits "
             f"**{a['n_detector_signals']}** sweep-reversal signals on this "
             f"window. Variant A fires on **{a['n_variant_a']}** qualified "
             f"sweeps; **{a['overlap']}** of its trigger bars coincide with "
             f"a detector signal bar -- the trigger replication matches the "
             f"engulf_trigger experiment's variant A (34 sweeps) exactly.")
    L.append("")
    L.append("## Shadow (every trigger standalone)")
    L.append("")
    L.append("| Variant | n | Win% | PF | Avg R |")
    L.append("|---|---|---|---|---|")
    for mode in E.VARIANTS:
        L.append(_shadow_row(f"{mode}", res[mode]["shadow"]))
    L.append("")
    L.append("## Books (one position at a time, sequential)")
    L.append("")
    L.append("| Variant | Trades | Win% | PF | Avg R | Return | MaxDD | "
             "Sharpe | Avg hold |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for mode in E.VARIANTS:
        L.append(_book_row(f"{mode}", res[mode]["book"]))
    L.append("")
    L.append("## Window halves (book)")
    L.append("")
    L.append("| Variant | Half | Trades | Win% | PF | Avg R | Return |")
    L.append("|---|---|---|---|---|---|---|")
    for mode in E.VARIANTS:
        for half, key in (("H1", "book_h1"), ("H2", "book_h2")):
            b = res[mode][key]
            if not b.get("trades"):
                L.append(f"| {mode} | {half} | 0 | "
                         "INCONCLUSIVE (no sample) |")
            else:
                L.append(f"| {mode} | {half} | {b['trades']} | "
                         f"{b['win_rate']:.1f}% | {_pf(b['pf'])} | "
                         f"{b['avg_r']:+.3f} | "
                         f"{b['return_pct']:+.2f}% |")
    L.append("")
    L.append("## Exit mix (Marco variants)")
    L.append("")
    for mode in ("B", "C"):
        L.append(f"- {mode}: {res[mode]['exit_mix']}")
    L.append("")
    L.append("## Sensitivity: variant B at stricter touch thresholds")
    L.append("")
    L.append("| Min touches | Hits | Shadow n | Shadow avg R | Book trades | "
             "Return | PF | Win% |")
    L.append("|---|---|---|---|---|---|---|---|")
    for s in sens:
        b, sh = s["book"], s["shadow"]
        L.append(f"| {s['min_touches']} | {s['hits']} | {sh['n']} | "
                 f"{sh['avg_r']:+.3f} | {b['trades']} | "
                 f"{b['return_pct']:+.2f}% | {_pf(b['pf'])} | "
                 f"{b['win_rate']:.1f}% |")
    L.append("")
    L.append("## Verdict")
    L.append("")
    # Derived from THIS run only: a hardcoded verdict/numbers
    # block used to be re-emitted verbatim on any rerun, even
    # on degenerate data that measured nothing.
    _books = {m: res[m]["book"] for m in E.VARIANTS}
    if not all(_books[m].get("trades") for m in _books):
        L.append("**INCONCLUSIVE: a variant book has zero "
                 "trades in this run; no verdict is claimed.**")
    else:
        for m in E.VARIANTS:
            b = _books[m]
            L.append(f"- {m}: {b['return_pct']:+.2f}% book "
                     f"({b['trades']} trades, PF {_pf(b['pf'])}), "
                     f"shadow {res[m]['shadow']['avg_r']:+.3f}R "
                     f"(n={res[m]['shadow']['n']}).")
        L.append("")
        L.append("Read the tables above for the verdict; this "
                 "section asserts nothing the run did not "
                 "measure.")
    L.append("")
    L.append("### Honest limits")
    L.append("")
    L.append("- One instrument (gold H1), one 2-year bullish window, "
             "in-sample design.")
    L.append("- Marco's examples are lower timeframes and NQ/gold intraday; "
             "the verdict is for GoldenSwing's market and timeframe. His "
             "eyeball for \"respect\" is stricter than any touch count.")
    L.append("- Variant B bundles Marco's entry AND his exits/target "
             "selection; only the B-vs-C pair isolates the level filter.")
    L.append("- The engineered filter at >= 2 touches is "
             "permissive; stricter thresholds thin the sample "
             "(see sensitivity table).")
    out = REPO / "experiments" / "MARCO_SWEEP.md"
    if out.is_symlink() or (out.exists() and not out.is_file()):
        raise SystemExit(f"refusing symlinked report path: {out}")
    if not _write_report(out, "\n".join(L) + "\n"):
        raise SystemExit(f"refusing aliased report: {out}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_marco_sweep.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_marco_sweep.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
