"""Session/calendar lane: export-proven holidays, weekend
data-health last close, regime session DST."""
from datetime import datetime, timezone

from goldenswing.live.data_health import check_data_health
from goldenswing.live.market_hours import xauusd_market_open
from goldenswing.live.regime import session_of as regime_session


def _utc(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def test_christmas_and_new_year_closed_until_18et():
    # Export: 2025-12-24 last H1 bar 18:00Z (13 ET, close 14 ET),
    # next bar 2025-12-25 23:00Z (18 ET reopen).
    assert xauusd_market_open(_utc("2025-12-24T18:30")) is True
    assert xauusd_market_open(_utc("2025-12-24T19:30")) is False
    assert xauusd_market_open(_utc("2025-12-25T15:00")) is False
    assert xauusd_market_open(_utc("2025-12-25T23:00")) is True
    # 2026-01-01 closed until 18 ET (23:00Z).
    assert xauusd_market_open(_utc("2026-01-01T15:00")) is False
    assert xauusd_market_open(_utc("2026-01-01T23:00")) is True


def test_good_friday_closed():
    # Export: 2026-04-02 last bar 20:00Z, next 2026-04-05 22:00Z.
    assert xauusd_market_open(_utc("2026-04-03T15:00")) is False
    assert xauusd_market_open(_utc("2026-04-05T22:00")) is True


def test_thanksgiving_and_july_observed_early_close():
    # Export: 2026-11-26 gap 19:00Z bar -> 23:00Z (close 15 ET,
    # reopen 18 ET).
    assert xauusd_market_open(_utc("2026-11-26T19:30")) is True
    assert xauusd_market_open(_utc("2026-11-26T20:30")) is False
    assert xauusd_market_open(_utc("2026-11-26T23:00")) is True
    # 2026-07-03 (Jul 4 Sat, observed Fri): last bar 16:00Z
    # (12 ET, close 13 ET), reopen Sunday 18 ET.
    assert xauusd_market_open(_utc("2026-07-03T16:30")) is True
    assert xauusd_market_open(_utc("2026-07-03T17:30")) is False
    assert xauusd_market_open(_utc("2026-07-03T23:00")) is False


def test_data_health_weekend_judged_at_friday_close():
    # Last H4 close Fri 20:00Z, D1 close Fri 00:00Z: healthy
    # all weekend, not a phantom multi-bar gap from Saturday
    # 17 ET onward.
    h4 = _utc("2026-12-11T20:00")
    d1 = _utc("2026-12-11T00:00")
    for s in ("2026-12-12T15:00", "2026-12-12T23:00",
              "2026-12-13T15:00", "2026-12-13T22:00"):
        out = check_data_health(h4, d1, _utc(s))
        assert out.healthy, (s, out)


def test_regime_session_dst_aware():
    # Summer 11:30Z = 07:30 EDT: overlap (NY open), not london.
    assert regime_session(_utc("2026-07-08T11:30")) == "overlap"
    # Winter 11:30Z = 06:30 EST: london.
    assert regime_session(_utc("2026-01-07T11:30")) == "london"
    # Summer 20:30Z = 16:30 EDT: offhours (NY closed 16 ET).
    assert regime_session(_utc("2026-07-08T20:30")) == "offhours"
    assert regime_session(None) == "unknown"
