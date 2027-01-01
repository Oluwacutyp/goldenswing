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



# Row basis stamping (unstamped-replay audit).
import importlib.util as _ilu_basis
from pathlib import Path as _Path_basis
_spec_basis = _ilu_basis.spec_from_file_location(
    "_gs_spread_naming_basis",
    _Path_basis(__file__).with_name("spread_naming.py"))
_sn_basis = _ilu_basis.module_from_spec(_spec_basis)
_spec_basis.loader.exec_module(_sn_basis)


def _basis(row, source, rule, scope="population"):
    return _sn_basis.basis_named_row(
        row, source, overlap=(rule, scope),
        charged=(0.24,) if source == _FLAT else ())


_FLAT = _sn_basis.FLAT_SPREAD_SOURCE

class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    # Exact argv snapshot (hostile26): argv=123 crashed
    # list(), dict/generator dispatched as tokens.
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv must be a token list")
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
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens



HTF = {"M15": "H1", "H1": "H4", "H4": "D1"}


def main(argv=None):
    # argv used to be ignored: --help/junk started a full replay.
    _ap = _Parser(description=__doc__,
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
                def _stamp_tree(node):
                    if type(node) is dict and "n" in node:
                        return _basis(
                            node, _FLAT,
                            "sequential_formed_after_exit_v1",
                            "population_once_subsets_inherit")
                    if type(node) is dict:
                        return {k: _stamp_tree(v)
                                for k, v in node.items()}
                    return node
                out[tf][f"{kind}_{mode}"] = _stamp_tree(
                    summarize(df, trades))
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))
    return out


def _exit_code(out) -> int:
    total = sum(row.get("ob_setups", 0) + row.get("breaker_setups", 0)
                for row in out.values()
                if type(row) is dict)
    return 0 if total else 3


if __name__ == "__main__":
    raise SystemExit(_exit_code(main(sys.argv[1:])))
