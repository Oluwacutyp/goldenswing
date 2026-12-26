"""Fresh-data ingestion: readiness is earned, never assumed.

A synthetic full stack with fresh rows, full spread and
agreeing closes is ready for remeasure (and still not live).
Zero fresh rows, partial spread, a forming trailing bar and
cross-timeframe close disagreement each block by name.
"""
import hashlib

import numpy as np
import pandas as pd

from goldenswing.forecast import ingest
from goldenswing.forecast.fresh_pipeline import FRESH_START

NOW = FRESH_START + pd.Timedelta(days=30)


def _price(close_times):
    hours = (close_times - FRESH_START).total_seconds() / 3600
    return 2000.0 + 10.0 * np.sin(hours / 24.0) + hours * 0.01


def _frame(tf, minutes, bars, start=FRESH_START, spread=0.3):
    idx = pd.date_range(start, periods=bars,
                        freq=pd.Timedelta(minutes=minutes))
    close = _price(idx + pd.Timedelta(minutes=minutes))
    frame = pd.DataFrame(
        {"open": close, "high": close, "low": close,
         "close": close, "volume": 1.0}, index=idx)
    if spread is not None:
        frame["spread"] = spread
    return frame


def _stack(**overrides):
    frames = {
        "M5": _frame("M5", 5, 2400),
        "M15": _frame("M15", 15, 800),
        "H1": _frame("H1", 60, 200),
        "H4": _frame("H4", 240, 50),
        "D1": _frame("D1", 1440, 8),
    }
    frames.update(overrides)
    return frames


def test_ready_stack_is_ready_but_never_live():
    m = ingest.audit_frames(_stack(), now=NOW)
    assert m["ready_for_remeasure"] is True
    assert m["blockers"] == []
    assert m["live_allowed"] is False
    assert m["fresh_h1_rows"] == 200
    assert m["potential_complete_blocks"] == 1
    assert m["cross_timeframe_closes"]["total_mismatches"] == 0
    assert len(m["manifest_hash"]) == 64


def test_zero_fresh_rows_blocks_by_name():
    old = FRESH_START - pd.Timedelta(days=30)
    frames = {tf: _frame(tf, ingest.TF_MINUTES[tf], 200, start=old)
              for tf in ("M5", "M15", "H1", "H4", "D1")}
    m = ingest.audit_frames(frames, now=NOW)
    assert m["ready_for_remeasure"] is False
    assert "zero_fresh_h1_rows" in m["blockers"]
    assert m["potential_complete_blocks"] == 0


def test_partial_spread_and_missing_tf_block():
    h1 = _frame("H1", 60, 200)
    h1.loc[h1.index[:10], "spread"] = np.nan
    frames = _stack(H1=h1)
    del frames["D1"]
    m = ingest.audit_frames(frames, now=NOW)
    assert "spread_partial:H1" in m["blockers"]
    assert "missing_timeframes:D1" in m["blockers"]


def test_forming_trailing_bar_blocks():
    m = ingest.audit_frames(
        _stack(), now=FRESH_START + pd.Timedelta(hours=199,
                                                 minutes=30))
    assert "trailing_bar_forming:H1" in m["blockers"]
    assert m["ready_for_remeasure"] is False


def test_cross_timeframe_close_mismatch_blocks():
    h1 = _frame("H1", 60, 200)
    h1.loc[h1.index[100], "close"] += 5.0
    m = ingest.audit_frames(_stack(H1=h1), now=NOW)
    assert "cross_timeframe_close_mismatch" in m["blockers"]
    assert m["cross_timeframe_closes"]["total_mismatches"] > 0


def test_source_manifest_hashes_bytes(tmp_path):
    path = tmp_path / "mt5-H1-x.csv"
    path.write_bytes(b"time,close\n2026-12-12,2000\n")
    [entry] = ingest.source_manifest({"H1": path})
    assert entry["sha256"] == hashlib.sha256(
        path.read_bytes()).hexdigest()
    assert entry["bytes"] == len(path.read_bytes())
