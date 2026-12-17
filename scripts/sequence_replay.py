"""Sequenced composition replay on the real export (gold).

Rules pre-declared in goldenswing/playbooks/sequence_composition.py.
Spread $0.24, stop-first, unified 1.5R exits, non-overlap headline.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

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
    if df.columns.duplicated().any() or not {
            "time", "open", "high", "low", "close"} <= set(
            df.columns):
        raise ValueError(f"{tf}: missing/duplicate columns")
    times = pd.DatetimeIndex(pd.to_datetime(df["time"], utc=True))
    if (not len(df) or times.has_duplicates
            or not times.is_monotonic_increasing
            or times.isna().any()
            or times.max() > pd.Timestamp.now(tz="UTC")):
        raise ValueError(f"{tf}: duplicate/unsorted/future stamps")
    vals = df[["open", "high", "low", "close"]].to_numpy(
        dtype=float)
    if (not np.isfinite(vals).all() or (vals <= 0).any()
            or (vals[:, 1] < vals[:, [0, 2, 3]].max(axis=1)).any()
            or (vals[:, 2] > vals[:, [0, 1, 3]].min(axis=1)).any()):
        raise ValueError(f"{tf}: impossible OHLC")
    df = df.assign(time=times.tz_localize(None))
    return df.reset_index(drop=True)


def cell(m15, triggers):
    s, trades = run_cell(m15, triggers)
    s["long"] = stats([r["r"] for t, r in trades if t.direction > 0])
    s["short"] = stats([r["r"] for t, r in trades if t.direction < 0])
    return s


def main(argv=None):
    # argv used to be ignored: --help/junk started a full replay.
    argparse.ArgumentParser(description=__doc__, allow_abbrev=False).parse_args(argv)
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
