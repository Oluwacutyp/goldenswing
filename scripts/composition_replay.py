"""Composition + market-maker replay on the real export (gold).

Rules pre-declared in goldenswing/playbooks/market_maker.py.
Spread $0.24, stop-first, non-overlap headline.
"""
from __future__ import annotations

import argparse
import sys
import json
from pathlib import Path

import pandas as pd

import importlib.util as _ilu
_spec = _ilu.spec_from_file_location(
    "_gs_overlap_semantics",
    Path(__file__).with_name("overlap_semantics.py"))
_overlap = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_overlap)
stamp_overlap = _overlap.stamp_overlap

# Spread basis: every row stamped here charged the flat
# $0.24 (audited); stamp_overlap now names it per row.
_spec_sn = _ilu.spec_from_file_location(
    "_gs_spread_naming",
    Path(__file__).with_name("spread_naming.py"))
_sn = _ilu.module_from_spec(_spec_sn)
_spec_sn.loader.exec_module(_sn)


def stamp_overlap(row, scope, rule):
    return _sn.basis_named_row(
        row, _sn.FLAT_SPREAD_SOURCE, overlap=(rule, scope),
        charged=(0.24,))
overlap_fields = _overlap.overlap_fields

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.market_maker import (
    build_context,
    gen_pools,
    gen_triggers,
    mm_triggers,
    run_cell,
    stats,
)
from goldenswing.playbooks.owner_method import (
    Trigger,
    confirmation_candle,
)

EXP = Path.home() / "workspace/gs-mt5-export-20261211"
KINDS = ["ob_retest", "reaction", "cisd", "two_touch",
         "breaker", "break_retest"]


def load(tf):
    """Export frame, validated (scripts7a): duplicate/unsorted
    stamps were silently sorted, non-finite/impossible OHLC
    and future (forming) bars measured as history."""
    import stat as _stat
    if type(tf) is not str or tf not in (
            "M1", "M5", "M15", "H1", "H4", "D1"):
        raise ValueError(f"unknown timeframe {tf!r}")
    src = EXP / f"mt5-{tf}-20251201-20261211.csv"
    if src.is_symlink() or not _stat.S_ISREG(src.lstat().st_mode):
        raise ValueError(f"{tf}: not a regular export file")
    df = pd.read_csv(src, parse_dates=["time"])
    # scripts9b: pandas mangles a duplicate header to close.1,
    # so duplicated() never fired — the impostor first close,
    # a respelled/homoglyph twin, or a secret-shaped extra
    # column measured beside the honest series.  Exact export
    # columns only.
    if not {"time", "open", "high", "low", "close"} <= set(
            df.columns) or not set(df.columns) <= {
            "time", "open", "high", "low", "close", "volume",
            "real_volume", "spread"}:
        raise ValueError(f"{tf}: missing/duplicate/extra columns")
    times = pd.DatetimeIndex(df["time"])
    if times.tz is None:
        times = times.tz_localize("UTC")
    if (not len(df) or times.has_duplicates
            or not times.is_monotonic_increasing
            or times.isna().any()
            or times.max() + pd.Timedelta(minutes={"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf])
            > pd.Timestamp.now(tz="UTC")):
        raise ValueError(f"{tf}: duplicate/unsorted/future stamps")
    vals = df[["open", "high", "low", "close"]].to_numpy(
        dtype=float)
    import math as _math
    if (not all(_math.isfinite(v) for v in vals.ravel())
            or (vals <= 0).any()
            or (vals[:, 1] < vals[:, [0, 2, 3]].max(axis=1)).any()
            or (vals[:, 2] > vals[:, [0, 1, 3]].min(axis=1)).any()):
        raise ValueError(f"{tf}: impossible OHLC")
    # scripts9b: foreign-scale tape (EURUSD ~1.08, BTC ~90000)
    # in a gold file, bars of another timeframe wearing this
    # filename (spacing median/min), and a forming last bar
    # (close still future) are not this measurement.
    _tf_min = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf]
    _steps = sorted(
        s / 60.0 for s in times.to_series().diff(
        ).dt.total_seconds().dropna())
    if any(v < 50 or v > 20000 for v in vals.ravel()) or (
            len(_steps) >= 19 and (_steps[0] < _tf_min or (
                _steps[len(_steps) // 2] if len(_steps) % 2 else
                (_steps[len(_steps) // 2 - 1]
                 + _steps[len(_steps) // 2]) / 2) != _tf_min)):
        raise ValueError(f"{tf}: foreign-scale or wrong-spacing bars")
    df = df.assign(time=times)
    return df.reset_index(drop=True)


def _cell(m15, triggers):
    s, trades = run_cell(m15, triggers)
    return stamp_overlap(s, "per_cell", "sequential_exit_bar_v1"), trades


def _subset(trades, direction):
    return stamp_overlap(
        stats([r["r"] for t, r in trades
               if t.direction == direction]),
        "population_once_subsets_inherit",
        "sequential_exit_bar_v1")



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in bare parse_args (hostile15)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile29): dict/generator/set
        # dispatched as tokens, generator consumed.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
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


def main(argv=None) -> int:
    # argv used to be ignored: --help/junk started a full replay.
    _ap = _Parser(allow_abbrev=False, description=__doc__)
    _ap.parse_args(_argv_guard(_ap, argv))
    m15, m5, h1, h4, d1 = (load(t) for t in
                           ("M15", "M5", "H1", "H4", "D1"))
    ctx = build_context(m15, m5, h1, h4)
    atr = atr_series(m15["high"].to_numpy(float),
                     m15["low"].to_numpy(float),
                     m15["close"].to_numpy(float))
    c = m15["close"].to_numpy(float)
    trig = gen_triggers(m15)
    out = {"part1": {}, "part2": {}}

    # context-without-trigger baseline
    base = []
    for i in range(300, len(m15) - 100):
        d = ctx.bias[i]
        if d == 0 or not ctx.keylevel[i]:
            continue
        if confirmation_candle(m15, i, d) and ctx.struct_ok(i, d):
            base.append(Trigger("context_only", i, d, float(c[i]),
                                float(c[i] - d * atr[i]),
                                float(c[i] + d * 1.5 * atr[i])))
    out["part1"]["context_only"] = _cell(m15, base)[0]

    pooled_solo, pooled_comp = [], []
    for kind in KINDS:
        ts = [t for t in trig if t.kind == kind]
        comp = [t for t in ts if ctx.ok(m15, t.index, t.direction)]
        seq = [t for t in ts if ctx.ok_seq(m15, t.index, t.direction)]
        # context pieces separately, to see which piece does work
        pieces = {}
        for name, fn in [
                ("bias", lambda t: ctx.bias[t.index] == t.direction),
                ("keylevel", lambda t: ctx.keylevel[t.index]),
                ("confirm", lambda t: confirmation_candle(
                    m15, t.index, t.direction) is not None),
                ("struct", lambda t: ctx.struct_ok(t.index,
                                                   t.direction))]:
            pieces[name] = _cell(m15, [t for t in ts if fn(t)])[0]
        solo_s, _ = _cell(m15, ts)
        comp_s, comp_trades = _cell(m15, comp)
        out["part1"][kind] = {
            "solo": solo_s, "composed": comp_s,
            "composed_seq": _cell(m15, seq)[0],
            "pieces": pieces,
            "composed_long": _subset(comp_trades, 1),
            "composed_short": _subset(comp_trades, -1)}
        pooled_solo += ts
        pooled_comp += comp
    out["part1"]["pooled"] = {
        "solo": _cell(m15, pooled_solo)[0],
        "composed": _cell(m15, pooled_comp)[0]}

    pools = gen_pools(m15, d1)
    swing_pools = gen_pools(m15, d1, any_swing=True)
    out["part2"]["pool_count"] = len(pools)
    for ablate in ["", "no_bias", "no_premium_discount",
                   "no_inducement", "no_displacement", "no_retest",
                   "no_confirm_struct", "fixed_target"]:
        ts = mm_triggers(m15, ctx, pools, ablate)
        s, trades = _cell(m15, ts)
        s["long"] = _subset(trades, 1)
        s["short"] = _subset(trades, -1)
        out["part2"][ablate or "full"] = s
    for ablate in ["", "no_premium_discount", "no_inducement",
                   "no_displacement", "no_retest",
                   "no_confirm_struct", "fixed_target"]:
        ts = mm_triggers(m15, ctx, pools, ablate,
                         bias_arr=ctx.bias_htf)
        s, trades = _cell(m15, ts)
        s["long"] = _subset(trades, 1)
        s["short"] = _subset(trades, -1)
        out["part2"]["htf_" + (ablate or "full")] = s
    ts = mm_triggers(m15, ctx, swing_pools, "any_swing_pool",
                     bias_arr=ctx.bias_htf)
    out["part2"]["htf_any_swing_pool"] = _cell(m15, ts)[0]
    ts = mm_triggers(m15, ctx, swing_pools, "any_swing_pool")
    out["part2"]["any_swing_pool"] = _cell(m15, ts)[0]
    print(json.dumps(out, indent=1, default=str, allow_nan=False))
    if not trig:
        print("INCONCLUSIVE: zero triggers measured")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
