"""Replay all chart patterns across M5/M15/H1/H4/D1 (real export).

Pre-declared shapes in chart_patterns_mtf docstring.  Prints JSON:
{tf: {variant: stats}} with halves; timeout 48 bars of pattern TF.
"""
import argparse
import json
import sys
import time

from goldenswing.playbooks.chart_patterns_mtf import (
    BIAS_TF,
    PATTERN_TFS,
    TIMEOUT_BARS,
    pattern_trades_mtf,
)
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
    frames = {tf: load(tf) for tf in
              ("M5", "M15", "H1", "H4", "D1")}
    out = {}
    for tf in PATTERN_TFS:
        t0 = time.time()
        trades = pattern_trades_mtf(frames[tf], tf, frames[BIAS_TF[tf]])
        out[tf] = {name: run_trades(frames[tf], ts,
                                    timeout=TIMEOUT_BARS)
                   for name, ts in sorted(trades.items())}
        print(f"# {tf}: {len(frames[tf])} bars, "
              f"{sum(len(v) for v in trades.values())} raw trades, "
              f"{time.time() - t0:.1f}s", flush=True)
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))
    return out


def _exit_code(out) -> int:
    total = sum(cell.get("n", 0) for row in out.values()
                if type(row) is dict
                for cell in row.values()
                if type(cell) is dict)
    return 0 if total else 3


if __name__ == "__main__":
    raise SystemExit(_exit_code(main(sys.argv[1:])))
