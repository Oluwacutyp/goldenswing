"""Reset a latched risk halt — the human action SYSTEM.md §7.4 describes.

Usage:
    python scripts/risk_reset.py --reason "tail event, regime intact"
    python scripts/risk_reset.py --reason "..." --kill-switch  # also clear KILL

The halt is latched by design: a halted system never resumes itself.
This script prints the current halt state, requires an explicit
--reason (journaled), and refuses to run without it.  It never touches
the trade journal.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.risk import RiskConfig, RiskGuards

# The live MT5 engine's state file (MT5RunnerConfig.risk_state_path =
# DATA_DIR / "mt5_risk_state.json").  The script used to default to
# data/risk_state.json — the LEGACY runner's file (execution/runner.py),
# which the live engine never writes — so on 2026-12-07 it read a stale
# file that said "not halted" while the engine was HALTED on six
# consecutive losses.  --state still overrides, for the legacy file.
DEFAULT_RISK_STATE = "mt5_risk_state.json"


def default_state_path(repo: Path | None = None) -> Path:
    """The risk state the live engine guards read.

    The engine's RiskGuards load ``data/mt5_risk_state.json``
    (mt5_runner.py), not ``data/risk_state.json`` — the old
    default here silently reset a file the engine never reads,
    printing "halted: False / nothing to reset" while the engine
    stayed halted.  This is the single source for the default;
    ``--state`` still overrides it.
    """
    root = repo or Path(__file__).resolve().parents[1]
    return root / "data" / DEFAULT_RISK_STATE


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reason", required=True,
                    help="why the halt is being cleared (journaled)")
    ap.add_argument("--state", default=None,
                    help=f"risk state path (default: data/{DEFAULT_RISK_STATE} — "
                         "the file the live engine's guards read)")
    ap.add_argument("--journal", default=None,
                    help="trade journal path (default: data/trade_journal.jsonl)")
    ap.add_argument("--kill-switch", action="store_true",
                    help="also remove the KILL file if present")
    ap.add_argument("--kill-path", default=None,
                    help="KILL file path (default: data/KILL)")
    args = ap.parse_args(argv)
    for flag, value in (("--state", args.state),
                        ("--journal", args.journal),
                        ("--kill-path", args.kill_path)):
        if value is not None and not value.strip():
            # An empty --state used to fall back to the DEFAULT
            # live state file — resetting a file never named.
            print(f"{flag} must not be empty")
            return 2
    if args.kill_path is not None and not args.kill_switch:
        print("--kill-path without --kill-switch does nothing; "
              "refusing to report success for an action not taken")
        return 2
    if not args.reason.strip():
        # A blank rationale defeats the journaled-reason contract.
        print("--reason must say why the halt is being cleared")
        return 2

    repo = Path(__file__).resolve().parents[1]
    state_path = (Path(args.state) if args.state
                  else default_state_path(repo))
    if not state_path.is_file():
        # Missing state used to read as "not halted / nothing to
        # reset" rc0 — the operator believes a halt was checked
        # when no state file was ever read.
        print(f"risk state file not found: {state_path}")
        return 2
    guards = RiskGuards(state_path, RiskConfig())
    if getattr(guards, "load_error", None):
        print(f"risk state unreadable: {guards.load_error}")
        return 2
    st = guards.state
    print(f"halted: {st.get('halted')}")
    print(f"halt_reason: {st.get('halt_reason') or '(none)'}")
    actions: list[str] = []
    if st.get("halted"):
        guards.reset_halt()
        print("halt cleared.")
        actions.append("halt cleared")
    else:
        print("halt is not latched.")

    # --kill-switch is its own operator action: it must be honored
    # even when no halt is latched (the old early return left the
    # KILL file in place while reporting success).
    kill_failed = False
    if args.kill_switch:
        kp = Path(args.kill_path) if args.kill_path else repo / "data" / "KILL"
        if kp.is_dir():
            print(f"KILL path is a directory, not removing: {kp}")
            kill_failed = True
        elif kp.exists():
            try:
                kp.unlink()
            except OSError as exc:
                print(f"could not remove {kp}: {exc}")
                kill_failed = True
            else:
                print(f"removed {kp}")
                actions.append("KILL removed")
        else:
            print("no KILL file present")

    if not actions:
        print("nothing to reset.")
        return 2 if kill_failed else 0

    journal_path = Path(args.journal) if args.journal else repo / "data" / "trade_journal.jsonl"
    TradeJournal(journal_path).log_note(
        f"RISK HALT RESET by operator ({', '.join(actions)}): "
        f"{args.reason.strip()}")
    print(f"journaled reset rationale to {journal_path}")
    return 2 if kill_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
