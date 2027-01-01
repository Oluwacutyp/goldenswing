#!/usr/bin/env python3
"""Cost-gate filter experiment (Workstream B, part 2) — writes
experiments/COSTGATE.md.

Measures the GOD-CE broker-cost gate STANDALONE on the three Phase-9
playbooks, through the reusable salvage harness
(``scripts/experiment_salvage.py``):

- Baseline: the playbook's EXISTING book — engine context gates
  applied (session scope, setup tripwire, hunting ground), score >=
  the playbook's live_threshold, greedy chronological via
  ``harness.build_book``.  Verified against the known targets
  (sweep_reversal canary 199/+28.92%/PF 1.25, fvg_midline 48/+34.61%,
  trendline_retest 61/+15.40%) before anything is measured.
- Cost-gated: candidates failing ``confluence.cost_gate_ok`` removed
  BEFORE booking; the book is re-built greedily (the phase-routing
  lesson: removing trades re-times everything downstream — never
  subtract cut trades from the baseline book).

DOCTRINE: the gate is a filter, not a score tweak.  ``cost_bps=4.0``
and ``min_net_tp1_r=0.6`` are the PINE DEFAULTS — no tuning against
these results.  This script reports what the defaults do.

Importable: ``from experiment_costgate import run_costgate_experiment,
main`` (scripts dir on sys.path).
"""
from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from experiment_salvage import (
    costgate_keep_fn,
    engine_gated_candidates,
    load_ctx_and_candidates,
    run_filter_experiment,
)
from run_confluence_book import CANARY, SHADOW_TARGETS

from goldenswing.confluence import ConfluenceConfig, cost_gate_ok
from goldenswing.playbooks.base import Candidate, EngineContext

REPORT_PATH = _REPO_ROOT / "experiments" / "COSTGATE.md"


# ------------------------------------------------------------ gate run

# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def gate_with_reasons(ctx: EngineContext, candidates: list[Candidate],
                      cfg: ConfluenceConfig | None = None
                      ) -> list[tuple[Candidate, bool, str]]:
    """Apply the cost gate to every candidate, keeping the reason.

    Entry price is the harness fill price: open of the entry bar
    (``ctx.df["open"].iloc[candidate.entry_index]``).  Never raises —
    ``cost_gate_ok`` fails closed, and an out-of-range entry bar is a
    fail-closed cut with its own reason.
    """
    cfg = cfg or ConfluenceConfig()
    opens = ctx.df["open"].to_numpy(dtype=float)
    out: list[tuple[Candidate, bool, str]] = []
    for cand in candidates:
        i = cand.entry_index
        if i < 0 or i >= len(opens):
            out.append((cand, False, "no-entry-bar: entry_index out of range"))
            continue
        ok, reason = cost_gate_ok(cand.outcome.signal, float(opens[i]),
                                  cfg, playbook=cand.playbook)
        out.append((cand, ok, reason))
    return out


def run_costgate_experiment(playbook_name: str, ctx: EngineContext,
                            candidates: list[Candidate],
                            cfg: ConfluenceConfig | None = None) -> dict:
    """Cost-gate experiment for one playbook, through the salvage
    harness.

    Uses the SHARED ``costgate_keep_fn`` (same function object as the
    harness demo — the two paths agree by construction) and returns
    the harness result dict plus:

    - ``gate_reasons``: failure-leg counts among the cut candidates
      (``risk-too-small`` / ``net-tp1-r-too-low`` / fail-closed reasons),
    - ``cfg_used``: the (untuned) gate parameters.
    """
    cfg = cfg or ConfluenceConfig()
    gated = gate_with_reasons(ctx, candidates, cfg)
    verdict = {id(c): ok for c, ok, _ in gated}
    keep = costgate_keep_fn(ctx, cfg)

    # Belt and braces: the shared keep_fn must agree with the recorded
    # per-candidate verdicts (same gate, same entry price).
    for cand, ok, _reason in gated:
        assert keep(cand, None) == ok, \
            f"keep_fn/gate_with_reasons disagree on {cand.playbook} " \
            f"bar {cand.signal_index}"

    res = run_filter_experiment(playbook_name, ctx, candidates, keep)
    legs: dict[str, int] = {}
    for _cand, ok, reason in gated:
        if not ok:
            leg = reason.split(":")[0]
            legs[leg] = legs.get(leg, 0) + 1
    res["gate_reasons"] = legs
    res["cfg_used"] = {"cost_bps": cfg.cost_bps,
                       "min_net_tp1_r": cfg.min_net_tp1_r}
    return res


# ------------------------------------------------------------ report

from math import isfinite as _isfinite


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

def _fmt(x, nd: int = 2) -> str:
    if x is None:
        return "n/a(no losses)"
    if _fin(x) is None:
        return "invalid"
    return f"{float(x):.{nd}f}"


def _pf_value(x):
    """PF for comparison: None/+inf = no losses (cap), else finite
    >= 0 or None-if-invalid marker via _fin check by caller."""
    if x is None or x == float("inf"):
        return 99.0
    v = _fin(x)
    return v if v is not None and v >= 0 else None


def _total_r(m: dict) -> float:
    return m["avg_r"] * m["trades"]


def _trades(m: dict):
    n = m.get("trades")
    # scripts9b: exact stored int only — a class NAMED int64
    # with a lying __int__ claimed a sample it never had.
    if type(n) is int:
        return n
    if (type(n).__module__ == "numpy"
            and type(n).__name__ in ("int64", "int32")):
        return int(n.item())
    return None


def _row(label: str, m: dict) -> str:
    n = _trades(m)
    if n == 0:
        return f"| {label} | 0 | INCONCLUSIVE (no sample) |"
    vals = [_fin(m.get(k)) for k in
            ("win_rate", "avg_r", "max_dd_pct", "return_pct")]
    if n is None or n < 0 or any(v is None for v in vals):
        return f"| {label} | invalid |"
    return (f"| {label} | {n} | {_total_r(m):+.1f} | "
            f"{_fmt(m['pf'])} | {m['win_rate']:.1f} | "
            f"{m['avg_r']:+.3f} | {m['max_dd_pct']:.2f} | "
            f"{m['return_pct']:+.2f} |")


def verdict(b: dict, f: dict) -> tuple[str, str]:
    """Whole-book verdict.  Rule (documented, not tuned): the book
    IMPROVES if equity return is up >= 1pt with PF not materially
    worse; HURTS if return is down >= 1pt; otherwise NEUTRAL.  PF and
    MaxDD are reported alongside — the rule is a summary, not the
    evidence."""
    vals = [_fin(b.get("return_pct")), _fin(f.get("return_pct")),
            _fin(b.get("max_dd_pct")), _fin(f.get("max_dd_pct")),
            _pf_value(b.get("pf")), _pf_value(f.get("pf"))]
    if any(v is None for v in vals):
        # scripts9b: metric values are never echoed — a
        # secret-shaped label in a book dict rode into reports.
        return "INVALID", "non-finite/negative book metric"
    _tb, _tf = _trades(b), _trades(f)
    if ("trades" in b and (_tb is None or _tb < 30)) or (
            "trades" in f and (_tf is None or _tf < 30)):
        # scripts9b: a stated negative/one-trade/junk-count
        # book is missing evidence, not a book the other
        # side "improves" on (30 = the wire sample bar).
        # Absent trades is the legacy book shape (pinned).
        return "INCONCLUSIVE", (
            "trades below the 30-trade sample bar: "
            "no measured book")
    d_ret = vals[1] - vals[0]
    d_pf = vals[5] - vals[4]
    if d_ret >= 1.0 and d_pf >= -0.05:
        s = "IMPROVES"
    elif d_ret <= -1.0:
        s = "HURTS"
    else:
        s = "NEUTRAL"
    why = (f"return {b['return_pct']:+.2f}% -> {f['return_pct']:+.2f}% "
           f"({d_ret:+.2f}pt), PF {_fmt(b['pf'])} -> {_fmt(f['pf'])} "
           f"({d_pf:+.2f}), MaxDD {b['max_dd_pct']:.2f}% -> "
           f"{f['max_dd_pct']:.2f}%")
    return s, why


def build_report(results: dict[str, dict], cfg: ConfluenceConfig) -> str:
    L = [
        "# Cost-gate filter experiment (GOD-CE salvage, Workstream B)",
        "",
        "**Data:** GC=F H1 (gold futures), 11,426 bars, 2024-10-11 -> "
        "2026-10-09 (1.99y) — the same window every Phase-9 book is "
        "measured on.",
        "",
        "**The gate** (pine-faithful port of the GOD-CE broker-cost gate, "
        "`goldenswing/confluence.py::cost_gate_ok`, from GOD-CE-SLIM.pine "
        "§entries):",
        "",
        f"- `cost_px = entry * {cfg.cost_bps:g} / 10000` "
        "(round-trip cost in price terms)",
        "- leg 1: `risk = |entry - invalidation| >= 2 * cost_px`",
        "- leg 2: `tp1_r - cost_px / risk >= "
        f"{cfg.min_net_tp1_r:g}`, where `tp1_r` is the nearest "
        "liquidity-pool target ahead in the trade direction; fallback "
        "when no target lies ahead: fvg_midline -> 2.0 (its validated "
        "fixed-2R exit), otherwise 1.5 (the pine's configured tp1RR "
        "default)",
        "- entry = open of the entry bar (the harness fill price); the "
        "gate never raises — missing data fails closed with a reason",
        "",
        "**Doctrine:** the gate is a filter, not a score tweak. "
        f"`cost_bps={cfg.cost_bps:g}` and "
        f"`min_net_tp1_r={cfg.min_net_tp1_r:g}` are the PINE DEFAULTS — "
        "nothing was tuned against these results.  This report is what "
        "the defaults do.",
        "",
        "**Method:** baseline = the playbook's existing book (engine "
        "context gates applied, score >= live_threshold, greedy "
        "chronological via `harness.build_book` — verified against the "
        "known targets first).  Cost-gated = gate failures removed "
        "BEFORE booking, book re-built greedily (the phase-routing "
        "lesson: removing trades re-times everything downstream).",
        "",
        "## Per-playbook results",
        "",
    ]
    for name in ("sweep_reversal", "fvg_midline", "trendline_retest"):
        r = results[name]
        b, f = r["baseline"], r["filtered"]
        cp = r["cut_profile"]
        v, why = verdict(b, f)
        L += [
            f"### {name}",
            "",
            f"Eligible candidates: {r['n_candidates']} "
            f"(kept {r['n_kept']}, cut {r['n_cut']}).",
            "",
            "| Book | Trades | Total R | PF | Win% | Avg R | MaxDD% | Return% |",
            "|---|---|---|---|---|---|---|---|",
            _row("baseline", b),
            _row("cost-gated", f),
            "",
            "**Gate failure legs** (among the "
            f"{r['n_cut']} cut): " +
            (", ".join(f"`{leg}` ×{n}"
                       for leg, n in sorted(r["gate_reasons"].items()))
             if r["gate_reasons"] else "none — gate cut nothing"),
            "",
            "**Cut-trade profile** (standalone r_net of the removed "
            "trades — did the gate cut losers or winners?):",
            "",
            f"- n={cp['n']}, win {cp['win_rate']:.1f}%, avg "
            f"{cp['avg_r']:+.3f}R, total {cp['total_r']:+.1f}R, "
            f"PF {_fmt(cp['pf'])}",
            f"- buckets: " + ", ".join(
                f"{k} ×{v}" for k, v in cp["buckets"].items()),
            f"- exit reasons: " + ", ".join(
                f"{k} ×{v}" for k, v in
                sorted(cp["exit_reasons"].items())) if cp["exit_reasons"]
            else "- exit reasons: —",
            "",
            f"**Verdict: {v}** — {why}.",
            "",
        ]
    L += [
        "## Cross-playbook summary",
        "",
        "| Playbook | Δ trades | Δ total R | Δ PF | Δ win% | Δ MaxDD% | "
        "Δ return% | Verdict |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name in ("sweep_reversal", "fvg_midline", "trendline_retest"):
        r = results[name]
        b, f = r["baseline"], r["filtered"]
        v, _ = verdict(b, f)
        L.append(
            f"| {name} | {f['trades'] - b['trades']:+d} | "
            f"{_total_r(f) - _total_r(b):+.1f} | "
            f"{_fmt(f['pf'] - b['pf']) if f['pf'] != float('inf') and b['pf'] != float('inf') else 'n/a'} | "
            f"{f['win_rate'] - b['win_rate']:+.1f} | "
            f"{f['max_dd_pct'] - b['max_dd_pct']:+.2f} | "
            f"{f['return_pct'] - b['return_pct']:+.2f} | {v} |")
    L += [
        "",
        "## What didn't survive",
        "",
        "- The GOD-CE engine as a whole stays killed as tested "
        "(experiments/GODCE_ENGINE.md) — this salvage measured ONLY its "
        "broker-cost gate, standalone, on real playbooks.",
        "- Any playbook where the whole book does not improve keeps its "
        "existing firing rules: the gate is not adopted there.",
        "",
        "## What's still weak",
        "",
        "- One window, one instrument, one strongly bullish stretch for "
        "gold — nothing here is validated out of sample.",
        "- The gate uses the pine's flat 4 bps round-trip; real costs "
        "vary by session, spread regime and broker.",
        "- Cut-trade profiles are standalone simulations — descriptive "
        "of what the gate removed, not a counterfactual book.",
        "",
    ]
    L.append(_reg_basis.basis_line(
        "experiment_costgate.py"))
    L.append(_reg_basis.basis_line(
        "experiment_costgate.py", basis="cut_profile"))
    return "\n".join(L)


# ------------------------------------------------------------ main
def _check_baseline(name: str, m: dict, trades: int, ret: float,
                    pf: float | None = None) -> None:
    assert m["trades"] == trades, \
        f"BASELINE DRIFT {name}: trades {m['trades']} != {trades}"
    assert abs(m["return_pct"] - ret) <= 0.01, \
        f"BASELINE DRIFT {name}: return {m['return_pct']:.2f} != {ret}"
    if pf is not None:
        assert abs(m["pf"] - pf) <= 0.01, \
            f"BASELINE DRIFT {name}: PF {m['pf']:.2f} != {pf}"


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


def main(argv: list[str] | None = None) -> dict:
    # Exact argv snapshot (hostile25): argv=123 crashed
    # list(); string argv char-split past the usage door.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings \u2014 refusing",
                  file=sys.stderr)
            return 2
        argv = list(argv)
    if argv is None:
        argv = sys.argv[1:]
    print(_reg_basis.basis_line("experiment_costgate.py"))
    print(_reg_basis.basis_line("experiment_costgate.py", basis="cut_profile"))
    if argv:
        if list(argv) in (["-h"], ["--help"]):
            print("usage: experiment_costgate.py (no arguments)")
            raise SystemExit(0)
        print("usage: experiment_costgate.py (no arguments)",
              file=sys.stderr)
        return 2
    cfg = ConfluenceConfig()  # pine defaults — untuned, by doctrine
    ctx, playbooks, _raw = load_ctx_and_candidates()
    gated = engine_gated_candidates(ctx, playbooks)

    results: dict[str, dict] = {}
    for name, pb in playbooks.items():
        eligible = [c for c in gated[name]
                    if c.outcome.signal.score >= pb.live_threshold]
        res = run_costgate_experiment(name, ctx, eligible, cfg)
        results[name] = res
        b = res["baseline"]
        print(f"== {name}: eligible {res['n_candidates']}, "
              f"kept {res['n_kept']}, cut {res['n_cut']} "
              f"(legs: {res['gate_reasons']}) ==")
        print(f"  baseline: {_row('base', b)}")
        print(f"  gated:    {_row('gate', res['filtered'])}")
        v, why = verdict(b, res["filtered"])
        print(f"  verdict: {v} — {why}")

    # Baselines must reproduce the known books before any claim is made.
    b = results["sweep_reversal"]["baseline"]
    _check_baseline("sweep_reversal", b, CANARY["trades"],
                    CANARY["return_pct"], CANARY["pf"])
    for name in ("fvg_midline", "trendline_retest"):
        tgt = SHADOW_TARGETS[name]
        _check_baseline(name, results[name]["baseline"], tgt["trades"],
                        tgt["return_pct"])
    print("baselines reproduce the known books (canary + shadow targets)")

    if REPORT_PATH.is_symlink() or (REPORT_PATH.exists() and not REPORT_PATH.is_file()):

        raise SystemExit(f"refusing symlinked report path: {REPORT_PATH}")

    if not _write_report(REPORT_PATH,
                         build_report(results, cfg)):
        raise SystemExit(
            f"refusing aliased report: {REPORT_PATH}")
    print(f"\n[written to {REPORT_PATH}]")
    return results


if __name__ == "__main__":
    _r = main(sys.argv[1:])
    raise SystemExit(_r if type(_r) is int else 0)
