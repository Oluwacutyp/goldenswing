"""Strategy-breadth replay: composed marginal measurement, JSON out."""
import json
import sys

sys.path.insert(0, ".")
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


def show(title, rows):
    print(f"\n== {title}")
    for name, s in rows:
        if s.get("n"):
            print(f"{name:28s} n={s['n']:4d} exp={s['exp']:+.3f} "
                  f"pf={s['pf']} total={s['total']:+.1f} "
                  f"h1={s['h1']} (n{s['n1']}) h2={s['h2']} (n{s['n2']})")
        else:
            print(f"{name:28s} n=0")


def main():
    m15, m5, h1, h4 = load("M15"), load("M5"), load("H1"), load("H4")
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

    with open("/tmp/breadth_results.json", "w", encoding="utf-8", errors="replace") as f:
        json.dump(results, f, indent=1, default=str)
    print("\nJSON /tmp/breadth_results.json")


if __name__ == "__main__":
    main()
