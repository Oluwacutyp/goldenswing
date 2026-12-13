"""Startup-sim2 lane audit (2026-12-13 cold-start re-run).

Deaths found by the sim on main e4a3972:
1. Journal path is a directory: the startup gate read the
   exists-but-unreadable journal as a genuine first run and
   PASSed ("journal sound"), then the runner died raw
   (IsADirectoryError) at its first log_note after history
   fetch.  An existing-but-unreadable journal is never a
   first run — the gate HALTs named, and the runner refuses
   to start named before warmup.
2. Invalid-tick log flood: a zero/inverted quote warns on
   every pump spin (658 lines in ~160s at sim cadence;
   ~4/s at production cadence, forever, e.g. a symbol the
   broker stopped quoting over a weekend).  Tick warnings
   throttle to one per minute per cause with a suppressed
   count; the tick itself stays absent either way.
"""
import logging
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
from mt5_fakes import FakeMT5

from goldenswing.execution.startup_gate import run_startup_gate
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def _frames():
    def frame(end, freq):
        idx = pd.date_range(end=end, periods=5, freq=freq, tz="UTC")
        return pd.DataFrame({"close": [2000.0] * 5}, index=idx)
    return {"H1": frame("2026-12-14 11:00", "h"),
            "H4": frame("2026-12-14 08:00", "4h"),
            "D1": frame("2026-12-13 00:00", "D")}


class _Executor:
    def positions(self, symbol=None):
        return []


def test_gate_halts_on_journal_directory(tmp_path):
    journal = tmp_path / "mt5_journal.jsonl"
    journal.mkdir()
    verdict = run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=260101,
        executor=_Executor(), frames=_frames(), now=NOW)
    assert verdict.ready is False
    assert verdict.block_reason
    assert "journal" in verdict.block_reason.lower()


def test_gate_missing_journal_still_first_run(tmp_path):
    verdict = run_startup_gate(
        journal_path=tmp_path / "mt5_journal.jsonl",
        symbol="XAUUSD", magic=260101,
        executor=_Executor(), frames=_frames(), now=NOW)
    assert verdict.ready is True


class _ZeroTickMT5(FakeMT5):
    def symbol_info_tick(self, symbol):
        t = int(time.time())
        return SimpleNamespace(bid=0.0, ask=0.0, time=t,
                               time_msc=t * 1000)


def test_invalid_tick_warning_throttled(caplog):
    feed = MT5Feed(MT5FeedConfig(symbol="XAUUSD"),
                   mt5_module=_ZeroTickMT5())
    with caplog.at_level(logging.WARNING, logger="goldenswing.feed.mt5"):
        for _ in range(50):
            assert feed.tick() is None
    hits = [r for r in caplog.records
            if "invalid tick" in r.getMessage()]
    assert len(hits) == 1


def test_invalid_tick_warning_repeats_with_count(caplog):
    feed = MT5Feed(MT5FeedConfig(symbol="XAUUSD"),
                   mt5_module=_ZeroTickMT5())
    with caplog.at_level(logging.WARNING, logger="goldenswing.feed.mt5"):
        feed.tick()
        feed.tick()
        # Age the throttle window past a minute: next warning
        # fires and names how many were suppressed.
        for key, (at, suppressed) in list(
                feed._tick_warn_state.items()):
            feed._tick_warn_state[key] = (at - 61.0, suppressed)
        feed.tick()
    hits = [r.getMessage() for r in caplog.records
            if "invalid tick" in r.getMessage()]
    assert len(hits) == 2
    assert "suppressed" in hits[1]
