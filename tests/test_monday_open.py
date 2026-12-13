"""Monday-open readiness: weekend-gap feed health + calendar."""
from datetime import datetime, timezone

from goldenswing.live.health import HealthMonitor
from goldenswing.live.market_hours import seconds_since_market_open, xauusd_market_open


def _dt(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def test_sunday_open_calendar_winter():
    assert xauusd_market_open(_dt("2026-12-13T22:59")) is False
    assert xauusd_market_open(_dt("2026-12-13T23:00")) is True
    assert seconds_since_market_open(_dt("2026-12-13T23:01")) == 60.0
    assert seconds_since_market_open(_dt("2026-12-12T12:00")) is None


def test_weekend_gap_tick_not_stale_at_open():
    h = HealthMonitor()
    h.note_tick(_dt("2026-12-11T21:59"))
    # +60s after Sunday open: expected pause, no false breach.
    assert h.tick_state(_dt("2026-12-13T23:01")) == "closed_expected"
    assert "tick_stale" not in h.breaches(_dt("2026-12-13T23:01"))
    # +10min with still no tick: genuine stale, fail loud.
    assert h.tick_state(_dt("2026-12-13T23:10")) == "stale"
    assert "tick_stale" in h.breaches(_dt("2026-12-13T23:10"))


def test_no_ticks_ever_at_open_grace():
    h = HealthMonitor()
    assert h.tick_state(_dt("2026-12-13T23:01")) == "closed_expected"
    assert h.tick_state(_dt("2026-12-13T23:10")) == "no_ticks"
