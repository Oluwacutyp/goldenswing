"""Strategy-breadth replay: composed marginal measurement, JSON out.

Usage: python scripts/breadth_replay.py [--out PATH]
"""
import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path

# Repo root, never the cwd: sys.path "." let whatever directory
# the operator stood in shadow the goldenswing package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.playbooks.market_maker import gen_triggers
from goldenswing.playbooks.strategy_breadth import (
    _htf_sma_bias,
    candle_marginal,
    chart_pattern_trades,
    ichimoku_trades,
    load,
    run_trades,
    structure_states,
)


def _json_safe(obj):
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def show(title, rows):
    print(f"\n== {title}")
    for name, s in rows:
        if s.get("n"):
            print(f"{name:28s} n={s['n']:4d} exp={s['exp']:+.3f} "
                  f"pf={s['pf']} total={s['total']:+.1f} "
                  f"h1={s['h1']} (n{s['n1']}) h2={s['h2']} (n{s['n2']})")
        else:
            print(f"{name:28s} n=0")


def main(argv: list[str] | None = None) -> int:
    # argv used to be ignored: --help started the replay and
    # wrote through a fixed /tmp path (symlink-followed).
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path,
                    default=Path("/tmp/breadth_results.json"),
                    help="JSON results path")
    args = ap.parse_args(argv)
    if args.out.is_symlink() or (args.out.exists() and not args.out.is_file()):
        print(f"--out {args.out} is a symlink/directory — refusing",
              file=sys.stderr)
        return 2
    m15, m5, h1, h4 = load("M15"), load("M5"), load("H1"), load("H4")
    if len(m15) < 500:
        print(f"INCONCLUSIVE: {len(m15)} M15 bars below the "
              f"500-bar floor for a breadth reading.")
        return 3
    results = {}

    ich = ichimoku_trades(m15, h1, h4)
    results["ichimoku"] = {k: run_trades(m15, v) for k, v in ich.items()}
    show("ICHIMOKU (M15 entries, H1 organ)",
         sorted(results["ichimoku"].items()))

    triggers = gen_triggers(m15)
    print(f"\nbase triggers: {len(triggers)}")
    by_fam, any_conf, same, all_trig = candle_marginal(m15, triggers)
    results["candles"] = {k: run_trades(m15, v)
                          for k, v in sorted(by_fam.items())}
    results["candles"]["ANY_CONFIRM"] = run_trades(m15, any_conf)
    results["candles"]["TRIGGER_ONLY_SAME_SUBSET"] = run_trades(m15, same)
    results["candles"]["TRIGGER_ONLY_ALL"] = run_trades(m15, all_trig)
    bias = _htf_sma_bias(m15, h1, h4)
    gated = [t for t in any_conf if bias[t[0]] == t[1]]
    gated_trig = [t for t in same if bias[t[0]] == t[1]]
    results["candles"]["ANY_CONFIRM_HTFBIAS"] = run_trades(m15, gated)
    results["candles"]["TRIGGER_ONLY_HTFBIAS"] = run_trades(m15, gated_trig)
    for fam, tr in sorted(by_fam.items()):
        g = [t for t in tr if bias[t[0]] == t[1]]
        results["candles"][fam + "_htfbias"] = run_trades(m15, g)
    show("CANDLESTICK confirmation marginal", results["candles"].items())

    chart = chart_pattern_trades(h1, h4)
    results["chart"] = {k: run_trades(h1, v, timeout=48)
                        for k, v in sorted(chart.items())}
    show("CHART PATTERNS (H1 breakout)", results["chart"].items())

    # internal/external structure census read on composed entries:
    # any-confirm trades split by state at entry
    ext, internal, align = structure_states(m15, m5, h1, h4)
    groups = {}
    for i, d, stop, _tag in any_conf:
        if ext[i] == 0 or internal[i] == 0:
            state = "no_external_or_internal"
        elif internal[i] == d and ext[i] == d:
            state = "aligned_int_ext"
        elif ext[i] == d and internal[i] == -d:
            state = "counter_internal_pullback"
        elif ext[i] == -d and internal[i] == d:
            state = "internal_choch_against_external"
        else:
            state = "against_both"
        groups.setdefault(state, []).append((i, d, stop, state))
        a = int(align[i]) * d
        groups.setdefault(f"fractal_align_{a:+d}", []).append(
            (i, d, stop, "align"))
    results["structure"] = {k: run_trades(m15, v)
                            for k, v in sorted(groups.items())}
    show("INTERNAL/EXTERNAL structure read", results["structure"].items())

    # gate ablation: aligned-only vs all composed entries
    gated = [t for t in any_conf
             if internal[t[0]] == t[1] and ext[t[0]] == t[1]]
    results["structure"]["GATE_aligned_only"] = run_trades(m15, gated)
    results["structure"]["GATE_none_all"] = run_trades(m15, any_conf)
    show("STRUCTURE GATE ablation",
         [(k, results["structure"][k]) for k in
          ("GATE_none_all", "GATE_aligned_only")])

    args.out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(args.out.parent), prefix=args.out.name + ".",
        suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_json_safe(results), f, indent=1,
                      default=str,
                      allow_nan=False)
        os.replace(tmp_name, args.out)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    print(f"\nJSON {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
