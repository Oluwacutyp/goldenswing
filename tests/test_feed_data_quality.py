"""Feed/data-quality defects (2026-12-12 lane): simulated stale/gap feeds.

- Weekend data-health: market closed is not a feed gap.
- Stale-tick UTC calibration must not shift every bar by days.
- Invalid quotes (zero/inverted) never reach management.
- Duplicate/NaN bars never enter a frame.
- fetch_new_all must not silently drop bars beyond its 500 cap.
"""
import datetime as dt
import time
from types import SimpleNamespace

import numpy as np
import pandas as pd
from mt5_fakes import FakeMT5, RangeFakeMT5

from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.live.data_health import check_data_health

UTC = dt.timezone.utc


def test_weekend_closed_market_is_not_a_feed_gap():
    # Sat 2026-12-12 17:00 UTC; last H4/D1 closes are Fri's
    # session close, Fri 17:00 ET = 22:00 UTC (dayroll/data8c:
    # H4 closes on the ET grid, D1 closes 17:00 ET).  A Sat
    # 00:00 UTC close is after the market close — a fabricated
    # weekend bar, never Friday's bar.
    now = dt.datetime(2026, 12, 12, 17, 0, tzinfo=UTC)
    fri_close = dt.datetime(2026, 12, 11, 22, 0, tzinfo=UTC)
    health = check_data_health(fri_close, fri_close, now=now)
    assert health.healthy, health.reason
    sat = dt.datetime(2026, 12, 12, 0, 0, tzinfo=UTC)
    assert not check_data_health(sat, sat, now=now).healthy


def test_weekday_gap_still_fails_closed():
    # Wed 2026-12-09 13:00 UTC, market open, H4 close stuck at 00:00.
    now = dt.datetime(2026, 12, 9, 13, 0, tzinfo=UTC)
    h4 = dt.datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    d1 = dt.datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    assert not check_data_health(h4, d1, now=now).healthy


def test_stale_tick_does_not_calibrate_offset_by_days():
    fake = FakeMT5(server_offset_seconds=7200)
    stale = int(time.time()) - 2 * 86400 + 7200
    fake.symbol_info_tick = lambda s: SimpleNamespace(
        bid=2000.0, ask=2000.3, time=stale)
    feed = MT5Feed(MT5FeedConfig(), mt5_module=fake)
    feed._calibrate_utc_offset()
    assert abs(feed._utc_offset_seconds) <= 14 * 3600
    assert feed._utc_offset_seconds == 0.0  # rejected, not -46h


def test_invalid_quotes_are_not_ticks():
    for bid, ask in [(0.0, 0.0), (2000.0, 1999.0), (-1.0, 2000.0)]:
        fake = FakeMT5(tick_script=[(bid, ask, 0)])
        feed = MT5Feed(MT5FeedConfig(), mt5_module=fake)
        assert feed.tick() is None, (bid, ask)


def test_frame_dedupes_and_drops_nonfinite_bars():
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    base = int(time.time()) // 3600 * 3600
    rows = [
        (base, 2000.0, 2001.0, 1999.0, 2000.5, 10, 0, 30),
        (base, 2000.0, 2002.0, 1999.0, 2001.5, 12, 0, 30),  # dup, newer
        (base + 3600, np.nan, np.nan, np.nan, np.nan, 0, 0, 0),
        (base + 7200, 2001.0, 2000.0, 2002.0, 2001.0, 5, 0, 30),  # h<l
    ]
    dtype = [("time", "i8"), ("open", "f8"), ("high", "f8"),
             ("low", "f8"), ("close", "f8"), ("tick_volume", "i8"),
             ("real_volume", "i8"), ("spread", "i8")]
    df = feed._frame(np.array(rows, dtype=dtype))
    assert len(df) == 1
    assert df.iloc[0]["close"] == 2001.5  # keep last duplicate


def test_fetch_new_all_recovers_gap_beyond_500_cap():
    fake = RangeFakeMT5()
    feed = MT5Feed(MT5FeedConfig(granularities=("M5",),
                                  macro_tfs=()), mt5_module=fake)
    feed.connect()
    # Cursor 800 M5 bars ago: the 500-bar refresh alone loses 300.
    cursor = pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=5 * 800)
    out = feed.fetch_new_all({"M5": cursor}, tfs=("M5",))
    assert len(out["M5"]) > 500
    assert out["M5"].index[0] <= cursor + pd.Timedelta(minutes=10)
