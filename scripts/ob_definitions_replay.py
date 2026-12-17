"""Replay validity-scored OB/breaker across M15/H1/H4 (M5 confirm)."""
import argparse
import json
import sys

from goldenswing.playbooks.ob_definitions import (
    _bias_at,
    breaker_setups,
    evaluate,
    find_setups,
    htf_bias_series,
    load,
    summarize,
)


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



HTF = {"M15": "H1", "H1": "H4", "H4": "D1"}


def main(argv=None):
    # argv used to be ignored: --help/junk started a full replay.
    _ap = argparse.ArgumentParser(description=__doc__,
                                  allow_abbrev=False)
    _ap.parse_args(_argv_guard(_ap, argv))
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


def _exit_code(out) -> int:
    total = sum(row.get("ob_setups", 0) + row.get("breaker_setups", 0)
                for row in out.values()
                if type(row) is dict)
    return 0 if total else 3


if __name__ == "__main__":
    raise SystemExit(_exit_code(main(sys.argv[1:])))
