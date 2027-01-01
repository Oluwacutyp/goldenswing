"""Replay all chart patterns across M5/M15/H1/H4/D1 (real export).

Pre-declared shapes in chart_patterns_mtf docstring.  Prints JSON:
{tf: {variant: stats}} with halves; timeout 48 bars of pattern TF.
"""
import argparse
import json
import sys
import time

from goldenswing.playbooks.chart_patterns_mtf import (
    BIAS_TF,
    PATTERN_TFS,
    TIMEOUT_BARS,
    pattern_trades_mtf,
)
from goldenswing.playbooks.strategy_breadth import load, run_trades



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



def main(argv=None):
    # argv used to be ignored: --help/junk started a full replay.
    _ap = _Parser(description=__doc__,
                                  allow_abbrev=False)
    _ap.parse_args(_argv_guard(_ap, argv))
    frames = {tf: load(tf) for tf in
              ("M5", "M15", "H1", "H4", "D1")}
    out = {}
    for tf in PATTERN_TFS:
        t0 = time.time()
        trades = pattern_trades_mtf(frames[tf], tf, frames[BIAS_TF[tf]])
        out[tf] = {name: _basis(
                       run_trades(frames[tf], ts,
                                  timeout=TIMEOUT_BARS),
                       _FLAT,
                       "busy_suppression_entry_plus_1_v1",
                       "per_subset_bucket")
                   for name, ts in sorted(trades.items())}
        print(f"# {tf}: {len(frames[tf])} bars, "
              f"{sum(len(v) for v in trades.values())} raw trades, "
              f"{time.time() - t0:.1f}s", flush=True)
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))
    return out


def _exit_code(out) -> int:
    total = sum(cell.get("n", 0) for row in out.values()
                if type(row) is dict
                for cell in row.values()
                if type(cell) is dict)
    return 0 if total else 3


if __name__ == "__main__":
    raise SystemExit(_exit_code(main(sys.argv[1:])))
