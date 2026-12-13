"""DST/session-calendar lane audit regressions."""
from datetime import datetime, timezone

import pandas as pd

from goldenswing.live.data_health import check_data_health
from goldenswing.live.market_hours import (
    last_market_close,
    seconds_since_market_open,
    xauusd_market_open,
)
from goldenswing.live.news import NewsCalendar
from goldenswing.live.regime import session_of as regime_session
from goldenswing.reader.session_timeframes import tag_sessions


def _z(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def test_degenerate_clock_closed_never_crashes():
    for bad in ["2026-12-13", 123, 1.5, True, pd.NaT, object(),
                datetime.min.replace(tzinfo=timezone.utc)]:
        assert xauusd_market_open(bad) is False
        assert seconds_since_market_open(bad) is None
        assert last_market_close(bad) is None
    # Year-9999 edge: Fri 18:59 ET, closed, no overflow.
    edge = datetime.max.replace(tzinfo=timezone.utc)
    assert xauusd_market_open(edge) is False
    assert seconds_since_market_open(edge) is None


def test_dst_sunday_open_and_friday_close():
    # Spring forward Sun 2026-03-08: open 18:00 EDT = 22:00Z.
    assert xauusd_market_open(_z("2026-03-08T21:59")) is False
    assert xauusd_market_open(_z("2026-03-08T22:00")) is True
    # Fall back Sun 2026-11-01: open 18:00 EST = 23:00Z.
    assert xauusd_market_open(_z("2026-11-01T22:59")) is False
    assert xauusd_market_open(_z("2026-11-01T23:00")) is True
    # Friday closes track ET across both transitions.
    assert xauusd_market_open(_z("2026-03-06T21:59")) is True   # EST
    assert xauusd_market_open(_z("2026-03-06T22:00")) is False
    assert xauusd_market_open(_z("2026-10-30T20:59")) is True   # EDT
    assert xauusd_market_open(_z("2026-10-30T21:00")) is False


def test_eve_sessions_do_not_exist():
    # OANDA gaps: no Dec-31 evening session into Jan 1, no
    # Thu-evening session into Good Friday.
    assert xauusd_market_open(_z("2025-12-31T23:30")) is False
    assert xauusd_market_open(_z("2026-04-02T22:30")) is False
    # Thanksgiving / July eves DO trade (early close next day).
    assert xauusd_market_open(_z("2025-11-26T23:30")) is True
    assert xauusd_market_open(_z("2026-07-02T22:30")) is True


def test_last_market_close_real_not_phantom():
    # Good Friday evening: last close Thu 17:00 ET = 21:00Z.
    assert last_market_close(_z("2026-04-04T00:00")) == _z("2026-04-02T21:00")
    # Christmas midday: Dec 24 14:00 ET = 19:00Z.
    assert last_market_close(_z("2026-12-25T17:00")) == _z("2026-12-24T19:00")
    # Saturday evening: Friday 17:00 ET.
    assert last_market_close(_z("2026-12-12T23:00")) == _z("2026-12-11T22:00")


def test_holiday_health_no_phantom_gap():
    health = check_data_health(_z("2026-04-02T20:00"),
                               _z("2026-04-02T00:00"),
                               _z("2026-04-04T00:00"))
    assert health.healthy is True
    health = check_data_health(_z("2026-12-24T18:00"),
                               _z("2026-12-24T00:00"),
                               _z("2026-12-25T17:00"))
    assert health.healthy is True


def test_nfp_fallback_et_date_not_utc():
    nc = NewsCalendar()
    # Thu 02:00Z is Wed evening ET; NFP is Friday, never Thursday.
    events = nc._fallback_events(_z("2026-01-01T02:00"))
    assert [str(e.time) for e in events] == ["2026-01-02 13:30:00+00:00"]
    events = nc._fallback_events(_z("2026-03-05T02:00"))
    assert [str(e.time) for e in events] == ["2026-03-06 13:30:00+00:00"]


def test_regime_degenerate_session_unknown():
    for bad in [None, "x", 123, pd.NaT, float("nan")]:
        assert regime_session(bad) == "unknown"


def test_tag_sessions_degenerate_index():
    assert tag_sessions(None) == ([], [])
    assert tag_sessions("2026-01-01") == ([], [])
    assert tag_sessions(123) == ([], [])
