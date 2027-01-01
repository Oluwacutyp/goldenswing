"""Sequenced composition replay on the real export (gold).

Rules pre-declared in goldenswing/playbooks/sequence_composition.py.
Spread $0.24, stop-first, unified 1.5R exits, non-overlap headline.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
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

from goldenswing.playbooks.market_maker import (
    build_context,
    gen_pools,
    gen_triggers,
    run_cell,
    stats,
)
from goldenswing.playbooks.sequence_composition import (
    context_alone_sequenced,
    conviction_sequence_triggers,
    mm2_triggers,
    sequence_triggers,
    sweep_reclaim_triggers,
    validity_sequence_triggers,
)

EXP = Path.home() / "workspace/gs-mt5-export-20261211"
KINDS = ["ob_retest", "reaction", "cisd", "two_touch",
         "breaker", "break_retest", "sweep_reclaim"]


def load(tf):
    """Export frame, validated (scripts8b): duplicate/conflicting,
    unsorted or future stamps, NaN/impossible OHLC and a respelled
    tf interpolated into the path used to measure as history."""
    import stat as _stat
    if type(tf) is not str or tf not in ("M5", "M15", "H1", "H4", "D1"):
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
    times = pd.DatetimeIndex(pd.to_datetime(df["time"], utc=True))
    if (not len(df) or times.has_duplicates
            or not times.is_monotonic_increasing
            or times.isna().any()
            or times.max() + pd.Timedelta(minutes={"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf])
            > pd.Timestamp.now(tz="UTC")):
        raise ValueError(f"{tf}: duplicate/unsorted/future stamps")
    vals = df[["open", "high", "low", "close"]].to_numpy(
        dtype=float)
    if (not np.isfinite(vals).all() or (vals <= 0).any()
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
    if (vals < 50).any() or (vals > 20000).any() or (
            len(_steps) >= 19 and (_steps[0] < _tf_min or (
                _steps[len(_steps) // 2] if len(_steps) % 2 else
                (_steps[len(_steps) // 2 - 1]
                 + _steps[len(_steps) // 2]) / 2) != _tf_min)):
        raise ValueError(f"{tf}: foreign-scale or wrong-spacing bars")
    df = df.assign(time=times.tz_localize(None))
    return df.reset_index(drop=True)


def cell(m15, triggers):
    s, trades = run_cell(m15, triggers)
    s = stamp_overlap(s, "per_cell", "sequential_exit_bar_v1")
    for name, direction in (("long", 1), ("short", -1)):
        s[name] = stamp_overlap(
            stats([r["r"] for t, r in trades
                   if t.direction == direction]),
            "population_once_subsets_inherit",
            "sequential_exit_bar_v1")
    return s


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
    m15, m5, h1, h4, d1 = (load(t) for t in
                           ("M15", "M5", "H1", "H4", "D1"))
    ctx = build_context(m15, m5, h1, h4)
    trig = gen_triggers(m15) + sweep_reclaim_triggers(m15, h1)
    out = {"triggers": {}, "mm2": {}}

    out["context_alone_seq_SUPERSEDED_window"] = cell(
        m15, context_alone_sequenced(m15, ctx))
    for kind in KINDS:
        ts = [t for t in trig if t.kind == kind]
        entry = {"solo": cell(m15, ts)}
        seq, funnel, journal = conviction_sequence_triggers(
            m15, ctx, ts)
        entry["cseq"] = cell(m15, seq)
        entry["funnel"] = funnel
        entry["journal_sample"] = journal[:3]
        for th in (2.0, 4.0):
            s2, _, _ = conviction_sequence_triggers(
                m15, ctx, ts, threshold=th)
            entry[f"threshold_{th}"] = cell(m15, s2)
        for ablate in ("no_bias", "no_arrival", "no_confirm",
                       "no_struct", "bias_all_align"):
            s2, _, _ = conviction_sequence_triggers(
                m15, ctx, ts, ablate=ablate)
            entry[ablate] = cell(m15, s2)
        s2, _ = validity_sequence_triggers(m15, ctx, ts)
        entry["vseq_SUPERSEDED_checklist"] = cell(m15, s2)
        s2, _ = sequence_triggers(m15, ctx, ts)  # superseded windows
        entry["seq_SUPERSEDED_window"] = cell(m15, s2)
        out["triggers"][kind] = entry

    pools = gen_pools(m15, d1)
    for ablate in ("", "no_dol", "no_location", "binary_location",
                   "no_inducement", "no_confirm_struct"):
        ts, funnel = mm2_triggers(m15, ctx, pools, ablate=ablate)
        s = cell(m15, ts)
        s["funnel"] = funnel
        out["mm2"][ablate or "full_retest"] = s
    ts, funnel = mm2_triggers(m15, ctx, pools,
                              entry_mode="displacement")
    s = cell(m15, ts)
    s["funnel"] = funnel
    out["mm2"]["full_displacement"] = s
    ts, funnel = mm2_triggers(m15, ctx, pools,
                              ablate="no_confirm_struct",
                              entry_mode="displacement")
    out["mm2"]["displacement_no_confirm_struct"] = cell(m15, ts)
    print(json.dumps(out, indent=1, default=str, allow_nan=False))
    if not trig:
        print("INCONCLUSIVE: zero triggers")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
