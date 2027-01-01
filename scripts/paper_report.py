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



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv is not a list")
    tokens = list(sys.argv[1:] if argv is None else argv)
    seen = set()
    for tok in tokens:
        if tok == "--":
            break
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag -h")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens




def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile23): non-list argv crashed, argparse/guard
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Paper OOS report from the paper trade journal.",
        allow_abbrev=False)
    parser.add_argument("journal", nargs="?", default=None,
                        help="journal path (default: "
                             "data/trade_journal.jsonl)")
    args, _code = _hostile_parse(parser, _argv_guard(parser, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if args is None:
        return _code
    print(_reg_basis.basis_line("paper_report.py"))
    if args.journal is not None and (
            not args.journal.strip()
            or args.journal.strip() in ("-", "--")):
        parser.error("journal path must not be blank/dash")
    path = Path(args.journal) if args.journal else \
        REPO_ROOT / "data" / "trade_journal.jsonl"
    _absolute = path if path.is_absolute() else Path.cwd() / path
    if path.is_symlink() or any(
            a.is_symlink() for a in _absolute.parents):
        # An ancestor link reads a journal the operator never
        # named, same as a final-component link (scripts8c).
        print(f"paper journal is/under a symlink — "
              f"refusing: {_md(path)}")
        return 1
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
