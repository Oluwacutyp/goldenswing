"""Phase-B runner: candle context map on 2y GC=F H1.

Runs goldenswing.experiments.candles.run_experiment(), prints the
signal x context table, and writes experiments/CANDLES.md with the
mined claims, the map, and the verdict.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from goldenswing.experiments import candles as C  # noqa: E402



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



def _fmt_row(name: str, st: dict) -> str:
    guard = _row_guard(name, _count(st.get("n")),
                       [_fin(st.get(k)) for k in ("win_rate", "avg_r")],
                       pf=st.get("pf"))
    if guard:
        return guard
    return (f"| {name} | {st['n']} | {st['win_rate']:.1f}% | "
            f"{st['avg_r']:+.3f} | {_pf(st['pf'])} |")


def _earn_verdict(best_n, best_r, ov_n, ov_r) -> bool:
    """Finite, counted evidence only: inf avg-R used to earn."""
    def _n(x):
        if type(x) is int:
            return x
        if (type(x).__module__ == "numpy"
                and type(x).__name__ in ("int64", "int32")):
            return int(x.item())
        return None
    bn, on = _n(best_n), _n(ov_n)
    br, orr = _fin(best_r), _fin(ov_r)
    return bool((bn is not None and bn >= 30
                 and br is not None and br >= 0.10)
                or (on is not None and on >= 50
                    and orr is not None and orr >= 0.05))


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
    print(_reg_basis.basis_line("experiment_candles.py"))
    res = C.run_experiment()
    outcomes = res["outcomes"]
    table = res["map"]
    print(f"setups={res['setups']} outcomes={len(outcomes)}")
    if not outcomes:
        print("INCONCLUSIVE: zero outcomes — report not "
              "overwritten")
        return 3

    lines = []
    lines.append(_reg_basis.basis_line("experiment_candles.py"))
    lines.append("# CANDLES — the how/where/when map")
    lines.append("")
    lines.append("Owner's question: \"we need more knowledge on this candle "
                 "stick stuff.\"  The standing rule applies: candles are not "
                 "good or bad — they are good or bad WHERE they fire.  This "
                 "document is Phase A (mined claims) + Phase B (measured map "
                 "on 2y GC=F H1, repo conventions: next-bar-open entry, "
                 "structural stop + 0.25 ATR, fixed 2R target, 72-bar horizon, "
                 "$0.45/oz).")
    lines.append("")
    lines.append("## Phase A — mined claims")
    lines.append("")
    lines.append("### Bulkowski (Encyclopedia of Candlestick Charts, via "
                 "thepatternsite.com)")
    lines.append("")
    lines.append("- Top reversal rates: three stars in the south 86%, bearish "
                 "three-line strike 84% (BUT only 85 samples in 4.7M candle "
                 "lines — Bulkowski himself warns the best-looking candles "
                 "are too rare to trade), three white soldiers 82%, identical "
                 "three crows 79%, **bearish engulfing 79%**, morning star "
                 "78%, three black crows 78%, morning doji star 76%, three "
                 "outside up 75%, evening star 72%.")
    lines.append("- **Bullish engulfing: 63% reversal but ranks 84/103 "
                 "overall** — it reverses, then the move fizzles. Best used "
                 "as a retrace inside a rising trend; do NOT trade it "
                 "against a primary downtrend.")
    lines.append("- Bearish harami: 53% — a coin flip. Doji: ~55% — a coin "
                 "flip.")
    lines.append("- **Reversal rate is not profitability.** A pattern can "
                 "\"work\" 63% of the time and still be a poor trade.")
    lines.append("- Pattern potency decays 3–5 bars after completion.")
    lines.append("")
    lines.append("### ICT / SMC practitioner claims")
    lines.append("")
    lines.append("- **Displacement candle**: body >= ~1.5x ATR, minimal "
                 "wicks, and it must break structure with the BODY — a "
                 "wick-only break is not a valid MSS.")
    lines.append("- Valid MSS = displacement + structure break + FVG "
                 "creation (all three).")
    lines.append("- **Rejection block** = a zone defined by WICKS (not "
                 "bodies) at a PD array — the long-wick candle IS the level.")
    lines.append("- **Indecision candle** (doji) marks zones; its significance "
                 "comes from location, not the candle alone.")
    lines.append("- **Mitigation blocks are one-touch**: after the first "
                 "retest fills the imbalance, the zone is consumed — do not "
                 "trade the 2nd/3rd approach.")
    lines.append("- **Breaker block body-fixation**: the breaking candle must "
                 "close its body past the extreme; on retest, a wick may "
                 "pierce to the 50% mean threshold but a body close past it "
                 "invalidates.")
    lines.append("- **Inducement gate**: the first pullback after BOS/CHoCH "
                 "must be swept + reversed + MSS-confirmed before any entry.")
    lines.append("- OB entry tiers: aggressive = touch, standard = reaction "
                 "at the 50% midline, conservative = micro-BoS inside the "
                 "zone.")
    lines.append("")
    lines.append("### Our own history (this repo)")
    lines.append("")
    lines.append("- Only **bearish pin bars at supply** carried edge "
                 "(+$1,755 / 31 trades); every bullish candle trigger lost.")
    lines.append("- JeaFx retest-entry experiment: rejection candles AFTER "
                 "confirmation buy a spent move — the BoS bar holds the "
                 "momentum.")
    lines.append("")
    lines.append("## Phase B — measured context map")
    lines.append("")
    lines.append(f"Signals scanned: {res['setups']}, trades taken: "
                 f"{len(outcomes)}.  Entry at next-bar open; stop = signal "
                 "extreme + 0.25 ATR; target fixed 2R (held constant so "
                 "candles are comparable).")
    lines.append("")
    for sig in C.SIGNALS:
        rows = table.get(sig)
        if not rows:
            lines.append(f"### {sig}: no qualifying trades")
            lines.append("")
            continue
        lines.append(f"### {sig}")
        lines.append("")
        lines.append("| cell | n | win% | avg R | PF |")
        lines.append("|---|---|---|---|---|")
        for name, st in rows.items():
            lines.append(_fmt_row(name, st))
        lines.append("")
    lines.append("## Verdict — which candles earn a place")
    lines.append("")
    earned = []
    for sig in C.SIGNALS:
        rows = table.get(sig) or {}
        ov = rows.get("overall", {})
        best_cell, best_r, best_n = "overall", ov.get("avg_r", -9), \
            ov.get("n", 0)
        if _fin(best_r) is None:
            best_r = -9
        for name, st in rows.items():
            if name == "overall":
                continue
            if (type(st.get("n")).__name__ in
                    ("int", "int64", "int32")
                    and st["n"] >= 30
                    and _fin(st.get("avg_r")) is not None
                    and st["avg_r"] > best_r):
                best_cell, best_r, best_n = name, st["avg_r"], st["n"]
        verdict = " earns a place" if _earn_verdict(
            best_n, best_r, ov.get("n", 0), ov.get("avg_r", -9)
        ) else " does NOT earn a place"
        earned.append((sig, best_cell, best_r, best_n, verdict))
        lines.append(f"- **{sig}**: best cell `{best_cell}` "
                     f"(n={best_n}, avg R={best_r:+.3f}){verdict}.")
    lines.append("")
    out = REPO / "experiments" / "CANDLES.md"
    if out.is_symlink() or (out.exists() and not out.is_file()):
        raise SystemExit(f"refusing symlinked report path: {out}")
    if not _write_report(out, "\n".join(lines)):
        raise SystemExit(f"refusing aliased report: {out}")
    print(f"wrote {out}")
    for sig, cell, r, n, v in earned:
        print(f"{sig}: {cell} n={n} avgR={r:+.3f}{v}")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_candles.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_candles.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
