"""Replay composed trend-following system on the real export.

Entry TFs H1/M15/M5 (D1/H4 direction).  Primary gate: every entry
method x every exit mode.  Gate ablations on combined entries.
"""
import argparse
import json
import sys

from goldenswing.playbooks.strategy_breadth import load
from goldenswing.playbooks.trend_following import (
    EXIT_MODES,
    GATES,
    METHODS,
    TrendContext,
    gen_entries,
    run_variant,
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
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in bare parse_args (hostile14)."""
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


def main(argv=None):
    # argv used to be ignored: --help/junk started a full replay.
    _ap = _Parser(description=__doc__, allow_abbrev=False)
    _ap.parse_args(_argv_guard(_ap, argv))
    frames = {tf: load(tf) for tf in ("D1", "H4", "H1", "M15", "M5")}
    out = {}
    for tf in ("H1", "M15", "M5"):
        ctx = TrendContext(frames, tf)
        out[tf] = {}
        entries = gen_entries(ctx, "primary")
        for method in METHODS:
            out[tf][method] = {
                mode: _basis(run_variant(
                    ctx, entries[method], mode),
                    _FLAT, "sequential_exit_bar_v1",
                    "per_variant")
                for mode in EXIT_MODES}
        out[tf]["gates_combined"] = {}
        for gate in GATES:
            if gate == "primary":
                continue
            ent = gen_entries(ctx, gate)["combined"]
            out[tf]["gates_combined"][gate] = {
                mode: _basis(run_variant(ctx, ent, mode),
                             _FLAT,
                             "sequential_exit_bar_v1",
                             "per_variant")
                for mode in ("fixed2", "trail", "choch", "trail_choch")}
        print(f"== {tf} done", flush=True)
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))
    total = 0
    for tf_out in out.values():
        for cell in tf_out.values():
            if isinstance(cell, dict):
                for v in cell.values():
                    if isinstance(v, dict):
                        total += v.get("n", 0) or 0
    if not total:
        print("INCONCLUSIVE: zero trades in every cell")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
