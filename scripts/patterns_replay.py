"""Replay chart-pattern sheet organs on the real export."""
import argparse
import json

from goldenswing.playbooks.chart_patterns import chart_pattern2_trades
from goldenswing.playbooks.strategy_breadth import load, run_trades


def main():
    # argv used to be ignored: --help/junk started a full replay.
    argparse.ArgumentParser(description=__doc__).parse_args()
    h1, h4 = load("H1"), load("H4")
    trades = chart_pattern2_trades(h1, h4)
    out = {}
    for name in sorted(trades):
        out[name] = run_trades(h1, trades[name], timeout=48)
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))
    return out


if __name__ == "__main__":
    main()
