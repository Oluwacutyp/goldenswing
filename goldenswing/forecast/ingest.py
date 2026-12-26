"""Fresh-data ingestion audit: is this export fit to remeasure?

``fresh_pipeline.load_frames`` already refuses corrupt, respelled,
ambiguous, future-stamped and wrong-cadence exports. What it does
not produce is a provenance manifest saying *what arrived* and
whether it can support a fresh-window measurement at all: source
hashes, per-timeframe span/cadence/gaps, fresh rows since
FRESH_START, spread coverage, cross-timeframe close consistency,
and whether the trailing bar is still forming.

This module is that manifest. It promotes nothing:
``live_allowed`` is always False here, readiness only means
"fit to hand to ``remeasure``", and every blocker is named —
zero fresh rows, a partial stack, absent/partial spread, a
forming trailing bar, or closes that disagree across timeframes
at the same close instant all block readiness instead of being
silently absorbed into a gate number.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .fresh_pipeline import BLOCK_BARS, FRESH_START, HORIZON
from .mtf import MTF_TFS

MANIFEST_SCHEMA = "forecast-fresh-ingest-v1"
TF_MINUTES = {"M5": 5, "M15": 15, "M30": 30, "H1": 60,
              "H2": 120, "H4": 240, "D1": 1440}


def source_manifest(paths: dict) -> list[dict]:
    """SHA-256 provenance for {timeframe: path} source files."""
    out = []
    for tf in sorted(paths):
        path = Path(paths[tf])
        raw = path.read_bytes()
        out.append({"timeframe": tf, "path": str(path),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "bytes": len(raw)})
    return out


def _frame_summary(tf, frame, now):
    idx = frame.index
    minutes = TF_MINUTES.get(tf)
    gaps = (np.diff(idx.asi8) / 60e9) if len(idx) > 1 else np.array([])
    spread = None
    if "spread" in frame.columns and len(frame):
        vals = pd.to_numeric(frame["spread"], errors="coerce")
        known = vals.notna() & np.isfinite(vals) & (vals >= 0)
        spread = {
            "coverage": float(known.mean()),
            "median": float(vals[known].median()) if known.any()
            else None,
        }
    trailing = bool(
        minutes and len(idx)
        and idx.max() + pd.Timedelta(minutes=minutes) > now)
    return {
        "rows": int(len(frame)),
        "start": str(idx.min()) if len(idx) else None,
        "end": str(idx.max()) if len(idx) else None,
        "duplicates": int(idx.duplicated().sum()),
        "monotonic": bool(idx.is_monotonic_increasing),
        "median_cadence_minutes": float(np.median(gaps))
        if len(gaps) else None,
        "gaps_over_1p5x_cadence": int(
            (gaps > 1.5 * minutes).sum()) if minutes and len(gaps)
        else 0,
        "largest_gap_minutes": float(gaps.max()) if len(gaps)
        else None,
        "fresh_rows": int((idx >= FRESH_START).sum()),
        "spread": spread,
        "trailing_bar_forming": trailing,
    }


def _cross_tf_closes(frames):
    """Closes at the same close instant must agree across TFs.

    Frames are open-stamped, so shift each index by its bar
    duration before comparing; comparing same-open closes would
    flag every honest export.
    """
    stamped = {}
    for tf, frame in frames.items():
        if tf in TF_MINUTES and frame is not None and len(frame) \
                and "close" in frame.columns:
            s = frame["close"].astype(float).copy()
            s.index = s.index + pd.Timedelta(
                minutes=TF_MINUTES[tf])
            stamped[tf] = s[~s.index.duplicated(keep="last")]
    pairs, mismatches, worst = [], 0, 0.0
    tfs = sorted(stamped, key=lambda t: TF_MINUTES[t])
    for i, a in enumerate(tfs):
        for b in tfs[i + 1:]:
            common = stamped[a].index.intersection(stamped[b].index)
            if not len(common):
                continue
            diff = (stamped[a].loc[common]
                    - stamped[b].loc[common]).abs()
            bad = int((diff > 1e-6).sum())
            mismatches += bad
            worst = max(worst, float(diff.max()))
            pairs.append({"pair": f"{a}/{b}",
                          "common_close_instants": int(len(common)),
                          "mismatches": bad,
                          "max_abs_diff": float(diff.max())})
    return {"pairs": pairs, "total_mismatches": mismatches,
            "max_abs_diff": worst}


def audit_frames(frames: dict, sources: list[dict] | None = None,
                 *, now=None) -> dict:
    """Ingestion manifest + readiness verdict. Never promotes."""
    now = pd.Timestamp.now(tz="UTC") if now is None else now
    if now.tz is None:
        now = now.tz_localize("UTC")
    summaries = {
        tf: _frame_summary(tf, frames[tf], now)
        for tf in sorted(frames)
        if frames[tf] is not None and len(frames[tf])}
    blockers = []
    missing = [tf for tf in MTF_TFS if tf not in summaries]
    if missing:
        blockers.append(f"missing_timeframes:{','.join(missing)}")
    for tf, s in summaries.items():
        if s["duplicates"] or not s["monotonic"]:
            blockers.append(f"corrupt_index:{tf}")
        if s["trailing_bar_forming"]:
            blockers.append(f"trailing_bar_forming:{tf}")
        if s["spread"] is None:
            blockers.append(f"spread_absent:{tf}")
        elif s["spread"]["coverage"] < 1.0:
            blockers.append(f"spread_partial:{tf}")
    fresh_h1 = summaries.get("H1", {}).get("fresh_rows", 0)
    # Conservative potential only: a complete block also needs
    # horizon bars after it to grade; remeasure decides blocks.
    potential = max(0, (fresh_h1 - HORIZON) // BLOCK_BARS)
    if fresh_h1 == 0:
        blockers.append("zero_fresh_h1_rows")
    elif potential == 0:
        blockers.append("no_complete_fresh_block_possible")
    cross = _cross_tf_closes(frames)
    if cross["total_mismatches"]:
        blockers.append("cross_timeframe_close_mismatch")
    manifest = {
        "artifact": MANIFEST_SCHEMA,
        "fresh_start": str(FRESH_START),
        "block_bars": BLOCK_BARS,
        "horizon": HORIZON,
        "audited_at": str(now),
        "sources": sources or [],
        "frames": summaries,
        "frames_missing_from_full_stack": missing,
        "fresh_h1_rows": fresh_h1,
        "potential_complete_blocks": int(potential),
        "cross_timeframe_closes": cross,
        "ready_for_remeasure": not blockers,
        "blockers": blockers,
        "live_allowed": False,
        "evidence_level": (
            "ingestion provenance/readiness only; not a gate "
            "measurement and never a promotion"),
        "limits": [
            "Readiness means fit to hand to remeasure; the "
            "p5-gates-v1 verdict is remeasure's alone.",
            "Potential blocks are arithmetic on fresh H1 rows, "
            "not blocks evaluated.",
            "Absent/partial spread blocks readiness; friction "
            "is never read as zero.",
            "A forming trailing bar blocks readiness; partial "
            "bars are not graded as complete.",
        ],
    }
    canonical = json.dumps(
        {k: manifest[k] for k in
         ("sources", "frames", "fresh_h1_rows", "blockers")},
        sort_keys=True, default=str)
    manifest["manifest_hash"] = hashlib.sha256(
        canonical.encode()).hexdigest()
    return manifest
