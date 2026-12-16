"""Replay validity-scored OB/breaker across M15/H1/H4 (M5 confirm)."""
import argparse
import json

from goldenswing.playbooks.ob_definitions import (
    _bias_at,
    breaker_setups,
    evaluate,
    find_setups,
    htf_bias_series,
    load,
    summarize,
)

HTF = {"M15": "H1", "H1": "H4", "H4": "D1"}


def main():
    # argv used to be ignored: --help/junk started a full replay.
    argparse.ArgumentParser(description=__doc__).parse_args()
    m5 = load("M5")
    out = {}
    for tf, htf_name in HTF.items():
        df, htf = load(tf), load(htf_name)
        obs = find_setups(df, htf)
        brks = breaker_setups(df, obs)
        times, bias = htf_bias_series(htf)
        df_times = df["time"].to_numpy()
        for b in brks:
            b["evidence"]["htf_align"] = int(
                _bias_at(times, bias, df_times[b["formed"]])
                == b["direction"])
        out[tf] = {"ob_setups": len(obs), "breaker_setups": len(brks)}
        for kind, setups in (("ob", obs), ("breaker", brks)):
            for mode in ("proximal", "midpoint", "confirm"):
                trades = evaluate(df, setups, entry_mode=mode, m5=m5)
                out[tf][f"{kind}_{mode}"] = summarize(df, trades)
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))
    return out


if __name__ == "__main__":
    main()
