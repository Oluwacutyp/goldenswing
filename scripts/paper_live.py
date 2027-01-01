"""Start the GoldenSwing paper loop (live feed, paper money).

Paper only: OANDA multi-TF feed (D1/H4/H1/M15/M30/M5) -> hierarchy
gate (D1 bias -> H4 zones -> H1 trigger -> session entry clock) ->
playbook signals -> confluence -> Telegram alerts -> paper fills ->
journal.  No MT5, no live orders.

A signal that fails the hierarchy NEVER fires — that is the correct
new behaviour, not a regression (a trigger without its
higher-timeframe zone/bias is not a trade).

Telegram/Email credentials come from the environment (GS_TELEGRAM_BOT_TOKEN,
GS_TELEGRAM_CHAT_ID, ...); when absent, alerts land in the outbox dir.

Usage:
    python3 scripts/paper_live.py [--max-bars N] [--balance X]
    python3 scripts/paper_live.py --once      # one cron tick, then exit

--once processes any new closed bars since the last tick and exits.
State (bar buffer, playbook streaming state, paper positions, MTF
stack) persists in data/paper_state/ between ticks.  See SYSTEM.md
§9.5 for the cron pattern.  Never run --once concurrently with the
daemon loop.
"""
from __future__ import annotations

import argparse
import math
import re as _re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from goldenswing.execution.runner import LiveRunner, RunnerConfig
from goldenswing.feed import MultiOandaFeed, MultiOandaFeedConfig


def _argv_guard(parser, argv):
    """Known flags only, stated once, values redacted
    (feed11c): argparse echoed unknown/positional/
    boolean=value secret dress verbatim, and duplicate
    flags last-won.  Abbreviation is off at the parser."""
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv is not a list")
    tokens = list(sys.argv[1:] if argv is None else argv)
    if len(tokens) > 16:
        parser.error("too many arguments")
    _value = {'balance', 'poll-seconds', 'max-bars'}
    _bool = {'once', 'help'}
    seen = set()
    skip_next = False
    for idx, tok in enumerate(tokens):
        if type(tok) is not str or len(tok) > 8192:
            parser.error("argv must be plain strings")
        if skip_next:
            skip_next = False
            continue
        if tok == "--":
            if idx + 1 < len(tokens):
                parser.error(
                    "unrecognized arguments (value redacted)")
            break
        if tok in ("-h", "--help"):
            name = "help"
        elif tok.startswith("--") and len(tok) > 2:
            name, eq, _val = tok[2:].partition("=")
            if name not in _value and name not in _bool:
                parser.error(
                    "unrecognized arguments (value redacted)")
            if eq and name in _bool:
                parser.error(
                    f"argument --{name}: ignored explicit "
                    "argument (value redacted)")
            if name in _value and not eq \
                    and idx + 1 < len(tokens):
                nxt = tokens[idx + 1]
                if type(nxt) is str and (
                        not nxt.startswith("-")
                        or _re.fullmatch(
                            r"-\d+|-\d*\.\d+", nxt)):
                    skip_next = True
        else:
            parser.error(
                "unrecognized arguments (value redacted)")
        if name in seen:
            parser.error("duplicate flag")
        seen.add(name)
    if "help" in seen and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def _strict_int(text):
    """Plain ASCII int only: int() also accepts 1_0 and unicode
    digits, respellings a shell history should not mint."""
    if type(text) is not str or not _re.fullmatch(
            r"[+-]?[0-9]{1,18}", text):
        raise argparse.ArgumentTypeError(
            "not a plain integer (value redacted)")
    return int(text)


def _strict_float(text):
    """Plain ASCII decimal only: float() also accepts nan/inf
    words, 1_0 and unicode digits; 1e999 overflows to inf."""
    if type(text) is not str or not _re.fullmatch(
            r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)"
            r"([eE][+-]?[0-9]{1,3})?", text):
        raise argparse.ArgumentTypeError(
            "not a plain number (value redacted)")
    value = float(text)
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(
            "not a finite number (value redacted)")
    return value



_SUMMARY_COUNTS = ("bars", "signals", "alerts", "executed",
                   "shadow", "gated", "stale_polls",
                   "hierarchy_blocked")


def _print_summary(summary) -> int:
    """Exact summary shape or failure: an error/secret-key/
    NaN-balance summary printed item-by-item and exited 0
    dressed failure (and credentials) as a healthy tick
    (scripts9c).  Known scalar fields only."""
    if type(summary) is not dict or not (
            set(_SUMMARY_COUNTS)
            | {"paper_balance", "performance"}) <= set(summary) \
            or any(type(k) is not str or any(
                w in k.lower() for w in (
                    "token", "secret", "password", "api_key",
                    "credential", "error"))
                for k in summary):
        print("paper summary unreadable — refusing to "
              "report success")
        return 1
    for key in _SUMMARY_COUNTS:
        if type(summary[key]) is not int or summary[key] < 0:
            print(f"paper summary {key} unreadable")
            return 1
    balance = summary["paper_balance"]
    if type(balance) not in (int, float) \
            or not math.isfinite(balance) \
            or not -1e9 <= balance <= 1e9:
        print("paper summary balance unreadable")
        return 1
    perf = summary["performance"]
    overall = perf.get("overall") if type(perf) is dict else None
    if type(overall) is not dict \
            or type(overall.get("trades")) is not int \
            or overall["trades"] < 0 \
            or type(overall.get("total_r")) not in (int, float) \
            or not math.isfinite(overall["total_r"]):
        print("paper summary performance unreadable")
        return 1
    for key in _SUMMARY_COUNTS:
        print(f"{key}: {summary[key]}")
    print(f"paper_balance: {balance}")
    print(f"performance: {overall['trades']} trades, "
          f"{overall['total_r']:+.2f}R")
    return 0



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
    ap = argparse.ArgumentParser(
        description="GoldenSwing paper loop (live)",
        allow_abbrev=False)
    ap.add_argument("--max-bars", type=_strict_int,
                    default=None,
                    help="stop after N new bars (default: run forever)")
    ap.add_argument("--balance", type=_strict_float,
                    default=None,
                    help="paper starting balance")
    ap.add_argument("--poll-seconds", type=_strict_float,
                    default=300.0,
                    help="seconds between feed polls")
    ap.add_argument("--once", action="store_true",
                    help="process new closed bars since the last tick, "
                         "then exit (cron mode; state in data/paper_state/)")
    args, _code = _hostile_parse(ap, _argv_guard(ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if args is None:
        raise SystemExit(_code)

    if args.max_bars is not None and not 0 < args.max_bars <= 1_000_000:
        ap.error("--max-bars must be in (0, 1000000]")
    if args.balance is not None and not 0 < args.balance <= 1e9:
        # NaN/negative/1e999 balance ran the paper book on
        # fabricated money.
        ap.error("--balance must be finite in (0, 1e9]")
    if not math.isfinite(args.poll_seconds) \
            or not 0.05 <= args.poll_seconds <= 86400:
        # NaN/negative poll = busy-loop hammering the feed (or a
        # sleep that never ends); refuse at the console.
        ap.error("--poll-seconds must be finite in [0.05, 86400]")
    overrides = {}
    if args.balance is not None:
        overrides["paper_balance"] = args.balance
    cfg = RunnerConfig.from_env(**overrides)
    # Production paper loop: hierarchy REQUIRED — a missing stack
    # blocks every signal instead of falling back to H1-only trading.
    cfg.hierarchy_required = True
    runner = LiveRunner(cfg)
    feed = MultiOandaFeed(
        MultiOandaFeedConfig(poll_seconds=args.poll_seconds))
    if args.once:
        print("paper --once: one cron tick, "
              f"journal {cfg.journal_path}")
        return _print_summary(runner.run_paper_once(feed))
    print("paper loop starting: live OANDA multi-TF XAU/USD feed, "
          "hierarchy-gated, paper executor, "
          f"journal {cfg.journal_path}")
    return _print_summary(
        runner.run_paper_loop(feed, max_bars=args.max_bars))


if __name__ == "__main__":
    raise SystemExit(main())
