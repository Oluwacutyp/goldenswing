"""Replay chart-pattern sheet organs on the real export."""
import json

from goldenswing.playbooks.chart_patterns import chart_pattern2_trades
from goldenswing.playbooks.strategy_breadth import load, run_trades


def main():
    h1, h4 = load("H1"), load("H4")
    trades = chart_pattern2_trades(h1, h4)
    out = {}
    for name in sorted(trades):
        out[name] = run_trades(h1, trades[name], timeout=48)
    print(json.dumps(out, indent=1, sort_keys=True))
    return out


if __name__ == "__main__":
    main()
