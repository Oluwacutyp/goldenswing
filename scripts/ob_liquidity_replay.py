"""Next-liquidity target vs fixed 2R, midpoint score>=4 shapes."""
import argparse
import json

from goldenswing.playbooks.ob_definitions import (
    _bias_at,
    breaker_setups,
    evaluate,
    find_setups,
    htf_bias_series,
    load,
    stats,
)

HTF = {"M15": "H1", "H1": "H4"}


def main():
    # argv used to be ignored: --help/junk started a full replay.
    argparse.ArgumentParser(description=__doc__).parse_args()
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
        half = len(df) // 2
        for kind, setups in (("ob", obs), ("breaker", brks)):
            for mode in ("fixed", "liquidity", "liquidity_max"):
                trades = [t for t in evaluate(
                    df, setups, entry_mode="midpoint",
                    target_mode=mode) if t["score"] >= 4]
                out[f"{tf}_{kind}_{mode}"] = {
                    **stats([t["r"] for t in trades]),
                    "h1exp": stats([t["r"] for t in trades
                                    if t["bar"] < half]).get("exp"),
                    "h2exp": stats([t["r"] for t in trades
                                    if t["bar"] >= half]).get("exp")}
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))
    return out


if __name__ == "__main__":
    main()
