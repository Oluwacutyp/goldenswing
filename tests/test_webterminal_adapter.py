"""Web-terminal adapter seam tests (mt5direct spike).

Fake client + fake records only — no network, no credentials, no
client library. The records mirror the wire layouts documented in
the spike record (48-byte candle, 50-byte tick) at the dataclass
field level the adapter consumes.
"""
from dataclasses import dataclass
from datetime import datetime, timezone

import pandas as pd
import pytest

from goldenswing.feed.mt5 import MT5Unavailable
from goldenswing.feed.webterminal_adapter import (
    BAR_COLUMNS,
    WebTerminalFeed,
    candles_to_frame,
    tick_to_dict,
)


@dataclass(frozen=True)
class FakeCandle:
    time: int
    open: float
    high: float
    low: float
    close: float
    tick_volume: int
    spread: int


@dataclass(frozen=True)
class FakeTick:
    symbol: str
    bid: float
    ask: float
    timestamp: int
    spread: int


def _candle(ts, close=3780.0):
    return FakeCandle(time=ts, open=close - 1.0, high=close + 2.0,
                      low=close - 2.0, close=close,
                      tick_volume=1234, spread=25)


class FakeClient:
    """Duck-typed web-terminal client; records every request."""

    def __init__(self, candles):
        self._candles = candles
        self.requests = []
        self.tick_callback = None

    def get_candles(self, symbol, timeframe, count=None,
                    from_ts=None, to_ts=None):
        self.requests.append((symbol, timeframe, count,
                              from_ts, to_ts))
        return list(self._candles)

    def on_tick(self, callback):
        self.tick_callback = callback


def test_candles_to_frame_matches_mt5feed_contract():
    frame = candles_to_frame([_candle(1700000000),
                              _candle(1700003600, 3785.0)])
    assert list(frame.columns) == BAR_COLUMNS
    assert isinstance(frame.index, pd.DatetimeIndex)
    assert str(frame.index.tz) == "UTC"
    assert frame.index[0] == pd.Timestamp(1700000000, unit="s",
                                          tz="UTC")
    assert frame["close"].tolist() == [3780.0, 3785.0]
    assert frame["volume"].tolist() == [1234, 1234]
    # Wire record has no real_volume field: carried as 0, never faked.
    assert frame["real_volume"].tolist() == [0, 0]
    assert frame["spread"].tolist() == [25, 25]


def test_candles_to_frame_empty_keeps_contract():
    frame = candles_to_frame([])
    assert list(frame.columns) == BAR_COLUMNS
    assert len(frame) == 0
    assert str(frame.index.tz) == "UTC"


def test_candles_to_frame_sorts_and_dedupes_forming_bar():
    frame = candles_to_frame([_candle(1700003600, 3781.0),
                              _candle(1700000000),
                              _candle(1700003600, 3789.0)])
    assert frame.index.is_monotonic_increasing
    assert len(frame) == 2
    # Re-sent forming bar supersedes its earlier copy.
    assert frame["close"].iloc[-1] == 3789.0


def test_candles_to_frame_applies_server_utc_offset():
    # Exness-style server clock UTC+2: bar stamped 2h ahead of UTC.
    frame = candles_to_frame([_candle(1700000000 + 7200)],
                             utc_offset_seconds=7200)
    assert frame.index[0] == pd.Timestamp(1700000000, unit="s",
                                          tz="UTC")


def test_tick_to_dict_matches_mt5feed_contract():
    tick = FakeTick(symbol="XAUUSDm", bid=3780.10, ask=3780.35,
                    timestamp=1700000000, spread=25)
    out = tick_to_dict(tick)
    assert out["bid"] == 3780.10
    assert out["ask"] == 3780.35
    assert out["mid"] == pytest.approx(3780.225)
    # Price units, not the wire record's points.
    assert out["spread"] == pytest.approx(0.25)
    assert out["time"] == datetime.fromtimestamp(1700000000,
                                                 tz=timezone.utc)
    assert out["tick_volume"] == 0.0
    assert out["real_volume"] == 0.0


def test_feed_bars_and_tick_cache():
    # bars() is the latest history: the fixture must be fresh,
    # a 2023 latest bar is a dead feed, not history (web4c).
    import time as _time
    base = int(_time.time()) // 3600 * 3600
    client = FakeClient([_candle(base - 3600), _candle(base)])
    feed = WebTerminalFeed(client, "XAUUSDm")
    assert feed.tick() is None
    frame = feed.bars("H1", 2)
    assert len(frame) == 2
    assert client.requests == [("XAUUSDm", "H1", 2, None, None)]
    # Ticks for other symbols never pollute the cache.  Live
    # tick stamps must be fresh: a 2023-stamped print served as
    # the current quote is impossible data (expiry audit).
    now_s = int(_time.time())
    client.tick_callback(FakeTick("EURUSDm", 1.1, 1.1002,
                                  now_s, 2))
    assert feed.tick() is None
    client.tick_callback(FakeTick("XAUUSDm", 3780.1, 3780.35,
                                  now_s, 25))
    assert feed.tick()["bid"] == 3780.1


def test_feed_bars_empty_raises_unavailable():
    feed = WebTerminalFeed(FakeClient([]), "XAUUSDm")
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 10)


def test_feed_bars_range_shifts_to_server_clock_and_filters():
    base = 1700000000
    client = FakeClient([_candle(base + 7200 + 3600 * i)
                         for i in range(4)])
    feed = WebTerminalFeed(client, "XAUUSDm",
                           utc_offset_seconds=7200)
    start = datetime.fromtimestamp(base + 3600, tz=timezone.utc)
    end = datetime.fromtimestamp(base + 3 * 3600, tz=timezone.utc)
    frame = feed.bars_range("H1", start, end)
    # Wire request carries server-clock timestamps.
    _, _, _, from_ts, to_ts = client.requests[0]
    assert from_ts == base + 3600 + 7200
    assert to_ts == base + 3 * 3600 + 7200
    # Returned index is UTC and clipped to [start, end).
    assert frame.index[0] == pd.Timestamp(base + 3600, unit="s",
                                          tz="UTC")
    assert len(frame) == 2
