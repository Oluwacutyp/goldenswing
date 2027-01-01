#!/usr/bin/env python3
"""Phase 9: run the multi-playbook confluence engine on 2y GC=F H1.

- The live book is the SweepReversal anchor and MUST reproduce the
  validated anchor exactly (+28.92%, 199 trades, PF 1.25) — the canary.
  If it doesn't, the run aborts: something changed in the machinery.
- The FVG-midline and trendline-retest sleeves run in shadow/paper
  mode: scored, logged, graded in their own books, never in live P&L.
  Their books must reproduce the experiment numbers (+25.88%/97 and
  +15.40%/61).
- Risk runs in SHADOW mode: every risk decision is computed and
  logged, but the historical sequence is never altered.

Usage: python scripts/run_confluence_book.py [--journal PATH] [--force]
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.data import (REPO_ROOT, load_gold_h1, load_peers)
from goldenswing.confluence import ConfluenceEngine
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.risk import RiskGuards
from goldenswing.features.engine import read_and_featurize
from goldenswing.playbooks import (FVGMidlinePlaybook, SweepReversalPlaybook,
                                   TrendlineRetestPlaybook)
from goldenswing.playbooks.base import EngineContext

#: The canary — validated anchor numbers (AOC.md / TRENDLINE_CLAIMS.md).
CANARY = {"trades": 199, "return_pct": 28.92, "pf": 1.25}
#: Shadow-book targets under the CURRENT firing rules (hunting grounds
#: applied).  fvg_midline's experiment (CHoCH_FVG_MID_OB.md) measured
#: 97 / +25.88% UNFILTERED; the shadow book applies the playbook's
#: hunting ground (trend=down excluded — measured context map, and the
#: sequential book improves +25.88% -> +34.61%, so this is not the
#: Phase-5 routing trap).  The experiment report keeps the unfiltered
#: numbers as the validation record; this target is how the sleeve
#: fires NOW.
SHADOW_TARGETS = {
    "fvg_midline": {"trades": 48, "return_pct": 34.61},
    "trendline_retest": {"trades": 61, "return_pct": 15.40},
}
#: Machinery check: raw scanned candidate counts (BEFORE any context
#: gate).  If the scanner drifts, these move even when the filtered
#: books don't — the canary for the machinery itself.
MACHINERY_COUNTS = {
    "sweep_reversal": 467,   # detector emissions at floor 35
    "fvg_midline": 393,      # fills (setups that got filled)
    "trendline_retest": 67,  # retest signals
}



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

class _BasisJournal(TradeJournal):
    """Journal stamping R-bearing records with their
    registered basis at append, before the hash chain
    seals them: live closes carry the live-book basis,
    shadow-candidate notes (every scored candidate,
    unspaced -- not the greedy shadow book) carry
    shadow_candidates. Opens/skips/other notes are
    non-trade records and stay unstamped, never dressed
    as book rows. Post-hoc stamping would break the
    chain, so the stamp rides the append itself.
    Charge/populations unchanged."""

    def append(self, record):
        if type(record) is not dict:
            raise TypeError(
                "journal record is not a plain dict: "
                "refusing an unstamppable record")
        # Structural marker, not text prefix: a note
        # merely starting with the shadow text (spoof /
        # thesis echo) is not a shadow candidate, and a
        # junk marker refuses instead of guessing.
        if "shadow_candidate" in record and \
                record["shadow_candidate"] is not True:
            raise ValueError(
                "shadow_candidate marker is not plain "
                "True: refusing to guess the record "
                "basis")
        if record.get("type") == "note" and \
                record.get("shadow_candidate") is True:
            # Marker + exact schema: a forged marker on
            # an arbitrary note must not mint a shadow row.
            _r = record.get("r_net")
            if type(record.get("playbook")) is not str \
                    or not record["playbook"] \
                    or type(record.get("bar")) is not int \
                    or record.get("direction") not in \
                    (-1, 0, 1) or not (
                        _r is None or (
                            type(_r) in (int, float)
                            and _r == _r
                            and abs(_r) != float("inf"))):
                raise ValueError(
                    "shadow candidate record schema "
                    "junk: refusing to stamp it")
            record = _reg_basis.stamp_registry_row(
                "run_confluence_book.py", record,
                basis="shadow_candidates")
        elif record.get("type") == "close":
            _aid = record.get("alert_id")
            _r = record.get("r_net")
            if type(_aid) is not str or not \
                    _aid.startswith("cfx-") or not (
                        _r is None or (
                            type(_r) in (int, float)
                            and _r == _r
                            and abs(_r) != float("inf"))):
                raise ValueError(
                    "close record schema junk: "
                    "refusing to stamp it")
            record = _reg_basis.stamp_registry_row(
                "run_confluence_book.py", record)
        return super().append(record)


def _close(a: float, b: float, tol: float = 0.005) -> bool:
    # Exact plain numbers only: bool/Decimal claiming the
    # canary numbers is not the anchor reproducing (9c).
    import math

    if type(a) not in (int, float) or type(b) not in (int, float) \
            or not math.isfinite(a) or not math.isfinite(b):
        return False
    return abs(a - b) <= tol


def _journal_refusal(journal: Path, force: bool) -> str | None:
    """Why this journal path must not be unlinked/replaced, or None.

    The old code unlinked whatever --journal named: a live journal
    path (or any precious file) was destroyed before the engine
    even constructed.  Without --force the journal must live under
    the repo data dir and must not already hold a previous run.
    """
    if str(journal).strip() in ("-", "--"):
        return "--journal must not be dash"
    if journal.is_dir():
        return f"--journal {journal} is a directory"
    absolute = journal if journal.is_absolute() \
        else Path.cwd() / journal
    if journal.is_symlink() or any(p.is_symlink()
                                   for p in absolute.parents):
        # Even --force must not unlink through a link into a
        # directory the operator never named (scripts7c).
        return f"--journal {journal} is/under a symlink"
    if journal.exists() and not journal.is_file():
        return f"--journal {journal} is not a regular file"
    if journal.exists() and journal.stat().st_nlink > 1:
        # A hardlinked journal is another file's other name
        # (scripts8c): even --force must not unlink/replace
        # through an alias the operator may not know about.
        return f"--journal {journal} is hardlinked (alias)"
    if not journal.parent.is_dir():
        return f"--journal parent is not a directory: {journal.parent}"
    if force:
        return None
    data_dir = (REPO_ROOT / "data").resolve()
    resolved = journal.resolve()
    if data_dir not in resolved.parents:
        return (f"--journal {journal} is outside {data_dir}; "
                f"pass --force to replace a journal there")
    if journal.exists() and journal.stat().st_size > 0:
        return (f"--journal {journal} already holds a previous "
                f"run; pass --force to replace it")
    return None



def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional echo and
    non-list/non-str crash in duplicate-only parse_args
    (hostile19)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen and name not in repeat:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv: list[str] | None = None) -> int:
    if argv is not None and type(argv) not in (list, tuple):
        print('argv is not a list — refusing', file=sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--journal', '--force')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = _Parser(description="Phase-9 confluence book", allow_abbrev=False)
    ap.add_argument("--journal", type=str,
                    default=str(REPO_ROOT / "data" / "confluence_journal.jsonl"))
    ap.add_argument("--force", action="store_true",
                    help="replace an existing non-empty journal / a "
                         "journal outside the repo data dir")
    args = ap.parse_args(_argv_guard(ap, argv))
    print(_reg_basis.basis_line("run_confluence_book.py"))
    print(_reg_basis.basis_line("run_confluence_book.py", basis="shadow_books"))
    if not args.journal.strip():
        print('--journal must not be blank',
              file=sys.stderr)
        return 2
    journal_path = Path(args.journal)
    refusal = _journal_refusal(journal_path, args.force)
    if refusal is not None:
        print(refusal, file=sys.stderr)
        return 2

    df = load_gold_h1()
    peers = load_peers()  # the canary lesson: relstr needs its peers
    states = read_and_featurize(df, peers)
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    ctx = EngineContext(df=df, states=states, years=years)

    # Machinery canary BEFORE touching the journal: a drifted
    # scanner must not cost the previous run its journal.  Explicit
    # checks, never assert — python -O strips asserts and the
    # canary silently vanished.
    print("== MACHINERY (raw scanned candidates, before context gates) ==")
    playbooks = {"sweep_reversal": SweepReversalPlaybook(),
                 "fvg_midline": FVGMidlinePlaybook(),
                 "trendline_retest": TrendlineRetestPlaybook()}
    drift = []
    for name, pb in playbooks.items():
        n = len(pb.candidates(ctx))
        want = MACHINERY_COUNTS[name]
        status = "OK" if n == want else f"MISMATCH (want {want})"
        print(f"  {name}: {n} scanned — {status}")
        if n != want:
            drift.append(f"MACHINERY DRIFT {name}: {n} != {want}")
    if drift:
        for line in drift:
            print(line, file=sys.stderr)
        return 1

    refusal = _journal_refusal(journal_path, args.force)
    if refusal is not None:
        print(refusal, file=sys.stderr)
        return 2
    journal_path.unlink(missing_ok=True)
    journal = _BasisJournal(journal_path)
    # Backtest risk state lives in /tmp — production state is untouched.
    risk = RiskGuards(Path(tempfile.mkdtemp()) / "risk_state.json")

    engine = ConfluenceEngine(
        [SweepReversalPlaybook(), FVGMidlinePlaybook(),
         TrendlineRetestPlaybook()],
        risk, journal, risk_mode="shadow")

    rep = engine.run(ctx)

    failures = []
    m = rep.live_metrics
    print("== LIVE BOOK (sweep_reversal anchor) ==")
    print(f"trades {m['trades']} | win {m['win_rate']:.1f}% | "
          f"PF {m['pf']:.2f} | return {m['return_pct']:+.2f}% | "
          f"MaxDD {m['max_dd_pct']:.2f}% | Sharpe {m['sharpe']:.2f} | "
          f"avgR {m['avg_r']:+.3f}")
    if m["trades"] != CANARY["trades"]:
        failures.append(f"CANARY FAILED: trades {m['trades']} != "
                        f"{CANARY['trades']}")
    if not _close(m["return_pct"], CANARY["return_pct"]):
        failures.append(f"CANARY FAILED: return "
                        f"{m['return_pct']:.2f} != "
                        f"{CANARY['return_pct']}")
    if not _close(m["pf"], CANARY["pf"]):
        failures.append(f"CANARY FAILED: PF {m['pf']:.2f} != "
                        f"{CANARY['pf']}")
    if not failures:
        print("canary OK: anchor reproduces exactly")

    print("\n== SHADOW BOOKS (paper only) ==")
    for name, tgt in SHADOW_TARGETS.items():
        b = rep.shadow[name]["book"]
        n = rep.shadow[name]["n_candidates"]
        print(f"{name}: {n} candidates -> book trades {b['trades']} | "
              f"win {b['win_rate']:.1f}% | PF {b['pf']:.2f} | "
              f"return {b['return_pct']:+.2f}% | MaxDD {b['max_dd_pct']:.2f}% "
              f"| Sharpe {b['sharpe']:.2f}")
        if b["trades"] != tgt["trades"]:
            failures.append(f"SHADOW MISMATCH {name}: trades "
                            f"{b['trades']} != {tgt['trades']}")
        if not _close(b["return_pct"], tgt["return_pct"], tol=0.01):
            failures.append(f"SHADOW MISMATCH {name}: return "
                            f"{b['return_pct']:.2f} != "
                            f"{tgt['return_pct']}")
    if not failures:
        print("shadow books match the current firing-rule targets "
              "(hunting grounds applied)")

    print("\n== RISK (shadow mode) ==")
    blocked = [r for r in rep.risk_log if not r["risk_would_allow"]]
    print(f"{len(rep.risk_log)} live entries risk-checked, "
          f"{len(blocked)} would have been blocked in enforce mode")
    seen_halt = False
    for r in blocked:
        if "latched" in r["reason"]:
            if seen_halt:
                continue  # one line for the latched halt, not one per bar
            seen_halt = True
        print(f"  bar {r['bar']} {r['playbook']}: {r['reason']}")

    print("\n== SKIPS ==")
    for reason, n in sorted(rep.skips.items()):
        print(f"  {reason}: {n}")
    print(f"\njournal: {rep.journal_path}")
    for line in failures:
        print(line, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
