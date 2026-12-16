"""Paper OOS report: per-playbook stats from the paper trade journal.

The paper loop journals every fill (open) and every managed close with
playbook, direction, score, r_net and timestamps.  This script joins
them into the same shape the walk-forward/promotion analysis consumes:
per-playbook trade counts, total R, profit factor, win rate — the OOS
growth the paper loop exists to produce.

Stats come from goldenswing.execution.reporting (shared with the
Telegram /report command) — one implementation, two surfaces.

Usage: python3 scripts/paper_report.py [journal_path]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from goldenswing.execution.reporting import (  # noqa: E402
    _fmt, _md, _pf_fmt, open_positions, paper_book_stats)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Paper OOS report from the paper trade journal.")
    parser.add_argument("journal", nargs="?", default=None,
                        help="journal path (default: "
                             "data/trade_journal.jsonl)")
    args = parser.parse_args(argv)
    if args.journal is not None and not args.journal.strip():
        parser.error("journal path must not be blank")
    path = Path(args.journal) if args.journal else \
        REPO_ROOT / "data" / "trade_journal.jsonl"
    if not path.is_file():
        # A missing journal is an error, never a reason to create
        # its parent dirs (TradeJournal would) and report on air.
        print(f"paper journal not found: {_md(path)}")
        return 1
    from goldenswing.execution.learning import TradeJournal
    journal = TradeJournal(path)
    stats = paper_book_stats(journal)
    per_pb = stats.get("per_playbook") \
        if type(stats) is dict else None
    # Exact types: a lying dict subclass values()/items()
    # fabricated closed trades over an empty journal.
    if type(per_pb) is not dict or not any(
            type(s) is dict
            and type(s.get("trades")) is int
            and s["trades"] > 0 for s in per_pb.values()):
        print(f"no paper opens in {_md(path)}")
        return 1
    print(f"paper journal: {_md(path)}")
    print(f"{'playbook':<18}{'trades':>8}{'win%':>7}{'+R':>9}"
          f"{'avgR':>8}{'PF':>7}{'pnl':>12}")
    total = 0
    for pb, s in sorted(per_pb.items(), key=lambda kv: str(kv[0])):
        if type(s) is not dict \
                or type(s.get("trades")) is not int \
                or s["trades"] <= 0:
            continue
        total += s["trades"]
        # Guarded formatters shared with /report: pf=None
        # (all-breakeven) and overflowed totals render n/a,
        # never a crash and never a printed inf.
        print(f"{_md(pb):<18}{s['trades']:>8}"
              f"{_fmt(s.get('win_rate'), '{:.0f}'):>6}%"
              f"{_fmt(s.get('total_r')):>8}"
              f"{_fmt(s.get('avg_r')):>7}"
              f"{_pf_fmt(s.get('pf')):>7}"
              f"{_fmt(s.get('total_pnl')):>11}"
              + (" (overflow: totals undefined)"
                 if s.get("overflow") else ""))
    unclosed = len(open_positions(journal))
    print(f"total closed paper trades: {total} "
          f"({unclosed} opens without a close record)")
    print("promotion bar: >=50 OOS trades per sleeve + stability")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
