"""Feed-health lane audit: future tick is stale evidence, not silence.

Probe-confirmed on main e8f22eb: note_tick silently dropped a
far-future tick (clock-poison guard) so tick_state read
``no_ticks`` and the future check inside tick_state was dead
code; degenerate ``now`` crashed state/describe; bool samples
fabricated latency/slippage; _gap_bars(inf) raised
OverflowError; DataHealth(healthy="false") read healthy and
ended gaps; a persisted future gap start silenced escalation.
"""
import json
from datetime import datetime, timedelta, timezone

import pandas as pd

from goldenswing.live.data_health import DataHealth, GapTracker, check_data_health
from goldenswing.live.health import HealthMonitor

BASE = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)  # Monday
INF = float("inf")
NAN = float("nan")


def test_future_tick_only_is_stale_not_no_ticks():
    # Wall-relative: note_tick judges futurity against the wall
    # clock, so a fixed BASE+1d stopped being future once the
    # wall passed it (time bomb, battery30).
    now = datetime.now(timezone.utc)
    h = HealthMonitor()
    h.note_tick(now + timedelta(days=1))
    assert h.tick_state(now) == "stale"
    assert "tick_stale" in h.breaches(now)
    assert h.tick_age_sec(now) is None  # never accepted as a tick
    assert "clock poison" in h.describe(now)


def test_future_poison_cleared_by_next_sane_tick():
    now = datetime.now(timezone.utc)
    h = HealthMonitor()
    h.note_tick(now + timedelta(days=1))
    assert h.tick_state(now) == "stale"
    h.note_tick(now + timedelta(seconds=1))
    assert h.tick_state(now + timedelta(seconds=1)) == "live"


def test_future_poison_does_not_lock_out_real_ticks():
    now = datetime.now(timezone.utc)
    h = HealthMonitor()
    h.note_tick(now - timedelta(seconds=10))
    h.note_tick(now + timedelta(days=1))
    assert h.tick_state(now) == "stale"  # latest arrival is poison
    h.note_tick(now + timedelta(seconds=1))
    assert h.tick_state(now + timedelta(seconds=1)) == "live"


def test_degenerate_now_never_crashes_health():
    h = HealthMonitor()
    h.note_tick(datetime.now(timezone.utc))
    for bad in ("garbage", pd.NaT, 123, NAN, [], {}):
        assert h.tick_state(bad) == "live", bad
        assert h.tick_age_sec(bad) is not None, bad
        assert "health:" in h.describe(bad), bad
        assert h.breaches(bad) == set(), bad


def test_bool_samples_and_thresholds_are_absent():
    h = HealthMonitor(tick_stale_sec=True)
    assert h.tick_stale_sec == 120.0
    h.note_order(True)
    h.note_fill(True, 1.0)
    h.note_fill(1.0, True)
    assert h.latency_stats()["n"] == 0
    assert h.slippage_stats()["n"] == 0


def test_data_health_degenerate_now_is_wall_not_crash():
    for bad in ("garbage", pd.NaT, 123, NAN, []):
        out = check_data_health(None, None, bad)
        assert not out.healthy, bad  # no bars is never fresh


def test_gap_bars_inf_and_healthy_string_do_not_fabricate(tmp_path):
    assert not DataHealth("false", "x")
    assert not DataHealth(1, "x")
    g = GapTracker(str(tmp_path))
    event = g.update(DataHealth(False, "gap", INF), BASE, 1.0)
    assert event is not None and event.kind == "started"
    assert event.h4_gap_bars == 0
    # "false" health must not end the gap as a recovery.
    assert g.update(DataHealth("false", "x"), BASE, 1.0) is None
    assert g.update(None, BASE, 1.0) is None


def test_gap_persisted_future_start_and_alerted_string(tmp_path):
    (tmp_path / "gap_state.json").write_text(json.dumps(
        {"open_gap": {
            "started_at": (BASE + timedelta(days=365)).isoformat(),
            "h4_gap_bars": 1, "heat_at_start_pct": 1.0,
            "alerted": "false"}}))
    g = GapTracker(str(tmp_path))
    # First update clamps the future start to now (persisted);
    # escalation then fires on the holding threshold.
    assert g.update(DataHealth(False, "gap", 1), BASE, 1.0) is None
    event = g.update(DataHealth(False, "gap", 1),
                     BASE + timedelta(hours=30), 1.0)
    assert event is not None and event.kind == "escalated"


def test_gap_degenerate_now_and_started_at(tmp_path):
    g = GapTracker(str(tmp_path))
    event = g.update(DataHealth(False, "gap", 1), "garbage", 1.0,
                     started_at="garbage")
    assert event is not None and event.kind == "started"
