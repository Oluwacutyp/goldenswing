"""Replay chart-pattern sheet organs on the real export."""
import argparse
import json
import sys

from goldenswing.playbooks.chart_patterns import chart_pattern2_trades
from goldenswing.playbooks.strategy_breadth import load, run_trades


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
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
                parser.error(f"duplicate flag --{name}")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error(f"unknown flag {tok}")
            if "h" in seen:
                parser.error("duplicate flag -h")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens



def main(argv=None):
    # argv used to be ignored: --help/junk started a full replay.
    _ap = argparse.ArgumentParser(description=__doc__,
                                  allow_abbrev=False)
    _ap.parse_args(_argv_guard(_ap, argv))
    h1, h4 = load("H1"), load("H4")
    trades = chart_pattern2_trades(h1, h4)
    out = {}
    for name in sorted(trades):
        out[name] = run_trades(h1, trades[name], timeout=48)
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))
    return out


def _exit_code(out) -> int:
    total = sum(v.get("n", 0) for v in out.values()
                if type(v) is dict)
    return 0 if total else 3


if __name__ == "__main__":
    raise SystemExit(_exit_code(main(sys.argv[1:])))
