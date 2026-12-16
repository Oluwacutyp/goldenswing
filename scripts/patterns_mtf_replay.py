"""Replay all chart patterns across M5/M15/H1/H4/D1 (real export).

Pre-declared shapes in chart_patterns_mtf docstring.  Prints JSON:
{tf: {variant: stats}} with halves; timeout 48 bars of pattern TF.
"""
import argparse
import json
import time

from goldenswing.playbooks.chart_patterns_mtf import (
    BIAS_TF,
    PATTERN_TFS,
    TIMEOUT_BARS,
    pattern_trades_mtf,
)
from goldenswing.playbooks.strategy_breadth import load, run_trades


def main():
    # argv used to be ignored: --help/junk started a full replay.
    argparse.ArgumentParser(description=__doc__).parse_args()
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


if __name__ == "__main__":
    main()
