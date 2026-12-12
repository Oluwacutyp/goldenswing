"""Live-seam audit 2026-12-12: a TF whose warm fetch came back
empty never entered the stack, and _refresh_bars iterated
stack.frames alone — that clock was never fetched again and
every route on it starved silently all session.  The refresh
loop now iterates the warm-start roster union the stack, so
the frame recovers on its first close."""
from __future__ import annotations

import pandas as pd
import test_mt5_tick_clock as tc


def test_empty_warm_tf_recovers_on_first_close(tmp_path):
    runner = tc._runner(tmp_path, m15_n=20, shift_hours=-2)
    # Simulate the empty warm fetch: M15 never entered the stack,
    # but the roster remembers the feed promised it.
    del runner._stack.frames["M15"]
    runner._stack.cursors.pop("M15", None)
    runner._last_processed.pop("M15", None)
    runner._expected_tfs = ("M5", "M15", "H1", "H4", "D1")
    bars = tc._quiet_bars(pd.date_range(
        "2026-10-14 06:00", periods=40, freq="15min", tz="UTC"))
    runner.feed = tc._flat_m15_feed(bars)
    runner._refresh_bars(tc._tick("2026-10-14 08:15", 2000.3),
                         {"bars": 0})
    assert "M15" in runner._stack.frames
    assert len(runner._stack.frames["M15"]) > 0
    assert "M15" in runner._last_processed


def test_roster_tf_still_missing_stays_due(tmp_path):
    """Feed still empty: no crash, TF stays due next tick."""
    runner = tc._runner(tmp_path, m15_n=20, shift_hours=-2)
    del runner._stack.frames["M15"]
    runner._stack.cursors.pop("M15", None)
    runner._last_processed.pop("M15", None)
    runner._expected_tfs = ("M15", "H1")
    empty = pd.DataFrame(
        columns=["open", "high", "low", "close", "volume",
                 "real_volume", "spread"],
        index=pd.DatetimeIndex([], tz="UTC"))
    runner.feed = tc._flat_m15_feed(empty)
    runner._refresh_bars(tc._tick("2026-10-14 08:15", 2000.3),
                         {"bars": 0})
    assert "M15" not in runner._stack.frames
    # Next tick with bars available recovers it.
    bars = tc._quiet_bars(pd.date_range(
        "2026-10-14 06:00", periods=40, freq="15min", tz="UTC"))
    runner.feed = tc._flat_m15_feed(bars)
    runner._refresh_bars(tc._tick("2026-10-14 08:16", 2000.3),
                         {"bars": 0})
    assert "M15" in runner._stack.frames
