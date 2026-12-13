"""Day-boundary lane: NY trading day (18:00 ET reopen) everywhere.

Measured on the MT5 H1 export (6,123 bars, Dec-2025..Dec-2026):
legacy fixed-UTC killzone wrong on 676 bars (all summer), UTC
VWAP reset flipped the VWAP side on 337, UTC reader daily_bias
flipped on 607, UTC "daily" bars were 322 fragments vs 267 real
trading days.
"""
import pandas as pd

from goldenswing.features.config import FeatureConfig
from goldenswing.features.volume import volume_arrays
from goldenswing.reader.reader import MarketReader
from goldenswing.reader.session_timeframes import (
    session_of,
    tag_sessions,
    trading_day_close_ns,
    trading_day_ids,
    trading_day_keys,
)


def _idx(*stamps):
    return pd.DatetimeIndex(list(stamps), tz="UTC")


def test_trading_day_sunday_open_and_roll():
    # Sunday 18:00 ET winter = 23:00Z opens Monday's trading day.
    keys = trading_day_keys(_idx("2026-12-13 22:59", "2026-12-13 23:00"))
    assert [str(k.date()) for k in keys] == ["2026-12-13", "2026-12-14"]
    # Summer: 18:00 EDT = 22:00Z.
    keys = trading_day_keys(_idx("2026-07-12 21:59", "2026-07-12 22:00"))
    assert [str(k.date()) for k in keys] == ["2026-07-12", "2026-07-13"]
    # 17:00 ET close belongs to its own day; close instant exact.
    keys = trading_day_keys(_idx("2026-12-14 22:00"))
    assert str(keys[0].date()) == "2026-12-14"
    close = pd.Timestamp(trading_day_close_ns(keys)[0], tz="UTC")
    assert close == pd.Timestamp("2026-12-14 22:00", tz="UTC")


def test_trading_day_dst_transitions():
    # Spring forward 2026-03-08: 18:00 EDT Sun = 22:00Z opens Monday.
    keys = trading_day_keys(_idx("2026-03-08 21:59", "2026-03-08 22:00"))
    assert [str(k.date()) for k in keys] == ["2026-03-08", "2026-03-09"]
    # Fall back 2026-11-01: 18:00 EST Sun = 23:00Z.
    keys = trading_day_keys(_idx("2026-11-01 22:59", "2026-11-01 23:00"))
    assert [str(k.date()) for k in keys] == ["2026-11-01", "2026-11-02"]
    # NaT gets a unique negative id, never a phantom day.
    idx = _idx("2026-12-14 00:00").append(
        pd.DatetimeIndex([pd.NaT], tz="UTC"))
    ids = trading_day_ids(idx)
    assert ids[0] > 0 and ids[1] < 0


def test_tag_sessions_parity_dst_weeks():
    for start in ("2026-03-01", "2026-10-25", "2026-07-01"):
        idx = pd.date_range(start, periods=24 * 14, freq="h", tz="UTC")
        names, kzs = tag_sessions(idx)
        assert [(n, k) for n, k in zip(names, kzs)] == \
            [session_of(ts) for ts in idx]
    names, kzs = tag_sessions(
        pd.DatetimeIndex([pd.NaT], tz="UTC"))
    assert names == ["off"] and kzs == [None]


def test_reader_killzone_dst_summer():
    # 06:00Z in July = 02:00 EDT: London killzone opens.  The
    # legacy fixed-UTC tagger called 06:00Z off-killzone.
    idx = pd.date_range("2026-07-01 00:00", periods=48, freq="h",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
         "volume": 10.0}, index=idx)
    states = MarketReader().read(df)
    by_hour = {ts.hour: s.killzone for ts, s in zip(idx[:24], states)}
    assert by_hour[6] is True    # 02:00 EDT
    assert by_hour[11] is True   # 07:00 EDT NY killzone
    assert by_hour[5] is False


def test_vwap_resets_at_trading_day_open():
    # Two bars before the Sunday 18:00 ET reopen (23:00Z winter)
    # at 100, then the reopen bar at 200: session VWAP at the
    # reopen is 200, not a UTC-day blend.
    idx = _idx("2026-12-13 21:00", "2026-12-13 22:00",
               "2026-12-13 23:00", "2026-12-14 00:00")
    df = pd.DataFrame(
        {"open": [100, 100, 200, 200], "high": [100, 100, 200, 200],
         "low": [100, 100, 200, 200], "close": [100, 100, 200, 200],
         "volume": [10.0] * 4}, index=idx)
    _, vwap, available = volume_arrays(df, FeatureConfig())
    assert available and vwap[2] == 200.0 and vwap[3] == 200.0
