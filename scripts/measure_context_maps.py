#!/usr/bin/env python3
"""Phase 10 methodology: measure each playbook's context-performance map.

For every playbook: where does the R concentrate across session,
killzone, volatility regime, trend, HTF-bias alignment, AMD phase and
day-of-week?  The map is the playbook's hunting ground — data, not
prose.  Prints per-dimension tables and saves the raw maps to
goldenswing/playbooks/context_maps.json.

Usage: python scripts/measure_context_maps.py [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from types import SimpleNamespace as NS

import pandas as pd

from goldenswing.backtest.data import REPO_ROOT, load_gold_h1, load_peers
from goldenswing.confluence import ConfluenceEngine
from goldenswing.contextmap import DIMENSIONS, derive_hunting_ground, measure_map
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.risk import RiskGuards
from goldenswing.features.engine import read_and_featurize
from goldenswing.playbooks import (
    FVGMidlinePlaybook,
    SweepReversalPlaybook,
    TrendlineRetestPlaybook,
)
from goldenswing.playbooks.base import EngineContext



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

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


def _out_refusal(path):
    """Symlink/ancestor/non-regular/hardlink report destinations
    refuse: write_text truncates through every one of them."""
    path = Path(path)
    if not str(path).strip() or str(path).strip() == "-":
        return "refusing blank/dash report path"
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(a.is_symlink() for a in absolute.parents):
        return f"refusing symlinked ancestor for report path {path}"
    if path.is_symlink():
        return f"refusing symlinked report path {path}"
    if path.exists():
        if not path.is_file():
            return f"refusing non-regular report path {path}"
        try:
            if path.stat().st_nlink > 1:
                return f"refusing hardlinked report path {path}"
        except OSError:
            return f"refusing unstatable report path {path}"
    return None



def _book_outcomes(engine: ConfluenceEngine, ctx: EngineContext,
                   pb) -> list:
    """The playbook's traded book: live-book path for the anchor,
    greedy shadow path for sleeves (their live_threshold is 0)."""
    # Distinct copies of one signal are one trade; exact
    # score/threshold types only (bool/NaN comparisons hid
    # junk candidates in the book — scripts9a).
    if type(pb.live_threshold) not in (int, float):
        return []
    cands, seen = [], set()
    for c in pb.candidates(ctx):
        if type(c.base_score) not in (int, float) \
                or not c.base_score >= pb.live_threshold:
            continue
        key = (getattr(c, "signal_index", None),
               getattr(c, "direction", None),
               getattr(getattr(c, "outcome", None),
                       "exit_index", None))
        if id(c) in seen or key in seen:
            continue
        seen.add(id(c))
        seen.add(key)
        cands.append(c)
    return ConfluenceEngine._greedy(
        [c.outcome for c in cands], pb.live_threshold)


def _overall_avg_r(outs) -> float | None:
    """Mean R, or None on zero/non-finite sample — 0.0 used to
    read as a measured breakeven hunting ground."""
    import math

    vals = []
    seen = set()
    for o in outs:
        if id(o) in seen:
            continue
        seen.add(id(o))
        v = o.r_net
        # Exact stored types only: a class named float/float64
        # claiming another value through __float__ is not R.
        if type(v) in (int, float):
            try:
                value = float(v)
            except OverflowError:
                return None
        elif type(v).__module__ == "numpy" and type(v).__name__ in (
                "float64", "float32", "int64", "int32"):
            value = float(v.item())
        else:
            return None
        if not math.isfinite(value) or abs(value) > 1e6:
            return None
        vals.append(value)
    if not vals:
        return None
    try:
        mean = math.fsum(vals) / len(vals)
    except OverflowError:
        return None
    return mean if math.isfinite(mean) else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="context-performance maps", allow_abbrev=False)
    ap.add_argument("--out", type=str, default=str(
        REPO_ROOT / "goldenswing" / "playbooks" / "context_maps.json"))
    args = ap.parse_args(_argv_guard(ap, argv))
    print(_reg_basis.basis_line("measure_context_maps.py"))
    if not args.out.strip():
        print("--out must not be blank", file=sys.stderr)
        return 2
    out_path = Path(args.out)
    _refusal = _out_refusal(out_path)
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2

    df = load_gold_h1()
    if len(df) < 2:
        print("INCONCLUSIVE: fewer than 2 H1 bars")
        return 3
    # Future/corrupt bars featurized as a context map before
    # the index check ever ran (scripts9a).
    from datetime import datetime, timedelta, timezone
    try:
        _cols = df[["open", "high", "low", "close"]] \
            .to_numpy(dtype=float)
        _last = df.index[-1].to_pydatetime()
        if _last.tzinfo is None:
            _last = _last.replace(tzinfo=timezone.utc)
        _bad = (not isinstance(df.index, pd.DatetimeIndex)
                or df.index.hasnans
                or df.index.has_duplicates
                or not df.index.is_monotonic_increasing
                or not all(math.isfinite(v)
                           for v in _cols.ravel())
                or (_cols <= 0).any() or (_cols > 1e6).any()
                or _last > datetime.now(timezone.utc)
                + timedelta(days=1))
    except Exception:  # noqa: BLE001 - corrupt frame
        _bad = True
    if _bad:
        print("INCONCLUSIVE: H1 frame is future/corrupt — "
              "no context map is stated")
        return 3
    peers = load_peers()
    states = read_and_featurize(df, peers)
    if not df.index.is_monotonic_increasing \
            or df.index.has_duplicates:
        print("INCONCLUSIVE: H1 index not strictly increasing")
        return 3
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
    if not years > 0:
        print("INCONCLUSIVE: H1 span is not positive")
        return 3
    ctx = EngineContext(df=df, states=states, years=years,
                        instrument="GC=F")

    playbooks = [SweepReversalPlaybook(), FVGMidlinePlaybook(),
                 TrendlineRetestPlaybook()]
    # engine only needed for the greedy book-builder; risk/journal unused
    tmp = Path(tempfile.mkdtemp())
    engine = ConfluenceEngine(playbooks, RiskGuards(tmp / "r.json"),
                              TradeJournal(tmp / "j.jsonl"))

    all_maps: dict[str, dict] = {}
    for pb in playbooks:
        outs = _book_outcomes(engine, ctx, pb)
        overall = _overall_avg_r(outs)
        m = measure_map(outs, states)
        # Hunting ground derives only from a measured overall;
        # zero trades gets an empty verdict, not bonuses
        # computed against a fabricated 0.0.
        if overall is None:
            hg = NS(excluded=set(), bonuses={},
                    to_dict=dict)
        else:
            hg = derive_hunting_ground(m, overall)
        # Nested map cells are rows too: stamp each cell,
        # not only the playbook entry carrying them.
        if outs:
            m = {dim: {level:
                        _reg_basis.stamp_registry_row(
                            "measure_context_maps.py",
                            cell, basis="map_cells")
                        for level, cell in levels.items()}
                 for dim, levels in m.items()}
            _entry = _reg_basis.stamp_registry_row(
                "measure_context_maps.py", {
                    "n_trades": len(outs),
                    "overall_avg_r": overall,
                    "map": m,
                    "hunting_ground": hg.to_dict(),
                })
        else:
            # Zero trades: no basis over no rows.
            m = {dim: {level: {**cell,
                                "row_basis_applies": False}
                        for level, cell in levels.items()}
                 for dim, levels in m.items()}
            _entry = {
                "n_trades": 0, "overall_avg_r": overall,
                "map": m,
                "hunting_ground": hg.to_dict(),
                "row_basis_applies": False}
        all_maps[pb.name] = _entry
        overall_s = (f"{overall:+.3f}" if overall is not None
                     else "n/a INCONCLUSIVE")
        print(f"\n{'=' * 70}\n{pb.name}: {len(outs)} trades, "
              f"overall avg R {overall_s}")
        for dim in DIMENSIONS:
            print(f"  [{dim}]")
            levels = sorted(m[dim].items(),
                            key=lambda kv: kv[1]["avg_r"])
            for lvl, c in levels:
                flag = ""
                if (dim, lvl) in hg.excluded:
                    flag = "  <-- EXCLUDE (decisively bad)"
                elif (dim, lvl) in hg.bonuses:
                    flag = (f"  <-- PROVEN (+{hg.bonuses[(dim, lvl)]:.0f} "
                            f"bonus)")
                h1 = c["half1_avg_r"]
                h2 = c["half2_avg_r"]
                htxt = (f"h1 {h1:+.3f} h2 {h2:+.3f}"
                        if h1 is not None and h2 is not None else "halves n/a")
                print(f"    {lvl:>14}: n={c['n']:>4} win={c['win_rate']:.0%} "
                      f"avgR={c['avg_r']:+.3f} totR={c['total_r']:+.1f} "
                      f"{htxt}{flag}")
        if not hg.excluded and not hg.bonuses:
            print("  no exclusions, no proven cells — fires everywhere, "
                  "no map bonuses")

    if all(v["n_trades"] == 0 for v in all_maps.values()):
        print("INCONCLUSIVE: no trades for any playbook — "
              "maps not overwritten")
        return 3
    # Loader contract: a stamped map doc must revalidate
    # under the registered basis before publish, so a
    # future reader can refuse foreign/junk maps by name
    # instead of tolerating them silently.
    try:
        _fields = _reg_basis.registry_fields(
            "measure_context_maps.py")
        _cell_fields = _reg_basis.registry_fields(
            "measure_context_maps.py", basis="map_cells")
        for _pb, _entry in all_maps.items():
            if type(_entry) is not dict:
                raise ValueError(
                    f"context map {_pb!r} entry junk")
            if _entry.get("n_trades") == 0:
                if _entry.get("row_basis_applies") \
                        is not False or \
                        "spread_source" in _entry:
                    raise ValueError(
                        f"context map {_pb!r} zero-trade "
                        "entry dressed in a basis")
                continue
            if any(_entry.get(k) != v
                   for k, v in _fields.items()):
                raise ValueError(
                    f"context map {_pb!r} entry basis "
                    "does not match the registered basis")
            if type(_entry.get("hunting_ground")) \
                    is not dict:
                raise ValueError(
                    f"context map {_pb!r} hunting_ground "
                    "is not a plain dict")
            for _dim, _levels in _entry["map"].items():
                for _lvl, _cell in _levels.items():
                    if type(_cell) is not dict or any(
                            _cell.get(k) != v for k, v
                            in _cell_fields.items()):
                        raise ValueError(
                            f"context map {_pb!r} cell "
                            f"{_dim}/{_lvl} basis does "
                            "not match map_cells basis")
    except (ValueError, KeyError, AttributeError) as exc:
        print(f"context map basis refused: {exc}",
              file=sys.stderr)
        return 2
    _refusal = _out_refusal(out_path)
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    out_path.write_text(json.dumps(all_maps, indent=1,
                                   allow_nan=False), encoding="utf-8", newline="\n")
    print(f"\nmaps saved to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
