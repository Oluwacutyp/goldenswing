"""Session/calendar truth vs real export (2026-12-12 lane).

Broker bars (mt5 export, UTC): Sunday first bar 23:00 UTC winter /
22:00 summer (18:00 ET); Friday last bar 21:45 winter / 20:45
summer (close 17:00 ET); daily break 17:00-18:00 ET year-round.
Fixed-UTC calendar was an hour wrong all winter.
"""
from datetime import datetime, timezone

from goldenswing.live.market_hours import xauusd_market_open
from goldenswing.live.news import NewsCalendar


def _utc(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def test_winter_friday_evening_still_open():
    # Fri 2026-01-09 21:30 UTC = 16:30 ET, bars exist to 21:45.
    assert xauusd_market_open(_utc("2026-01-09T21:30")) is True
    assert xauusd_market_open(_utc("2026-01-09T22:30")) is False


def test_winter_sunday_open_23utc_not_22():
    assert xauusd_market_open(_utc("2026-01-11T22:30")) is False
    assert xauusd_market_open(_utc("2026-01-11T23:00")) is True


def test_summer_anchors():
    # Fri 2026-07-10 close 21:00 UTC; Sun open 22:00 UTC.
    assert xauusd_market_open(_utc("2026-07-10T20:30")) is True
    assert xauusd_market_open(_utc("2026-07-10T21:30")) is False
    assert xauusd_market_open(_utc("2026-07-12T21:30")) is False
    assert xauusd_market_open(_utc("2026-07-12T22:00")) is True


def test_daily_break_17_to_18_et():
    assert xauusd_market_open(_utc("2026-01-07T22:30")) is False
    assert xauusd_market_open(_utc("2026-01-07T23:00")) is True
    assert xauusd_market_open(_utc("2026-07-08T21:30")) is False
    assert xauusd_market_open(_utc("2026-07-08T22:00")) is True


def test_nfp_fallback_0830_et_both_seasons():
    cal = NewsCalendar.__new__(NewsCalendar)
    winter = cal._fallback_events(_utc("2026-01-01T00:00"))
    summer = cal._fallback_events(_utc("2026-07-01T00:00"))
    assert winter[0].time.hour == 13 and winter[0].time.minute == 30
    assert summer[0].time.hour == 12 and summer[0].time.minute == 30
