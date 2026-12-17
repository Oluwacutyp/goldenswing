"""Feed round5 slice A audit: MT5 feed degenerate shapes.

Probe shapes on base 7d20c52: a 1970/ancient
tick (and one whose time_msc disagrees by a day) served as a
live quote; a corrupt/jump duplicate bar open poisoned the good
print at the same open; locked and fractional-second ticks_range
rows served; wrong-instrument-scale bars (EURUSD-priced) warmed
and refreshed healthy against a 4000 gold tick; a cache-delta
seam jump replaced the cached close and was re-saved as truth;
fractional-second / non-UTC-tz bar stamps passed the shared
clean floor; an invisible/unselected symbol read market-open;
an unbounded copy_rates over-return was built whole; a shut-down
feed still served tick/bars/market-open; a mutated NaN pump
interval killed the pump in the fallback sleep; oversized
warmup-cache/offset files were read whole before any check.
"""
from __future__ import annotations

import json
import time
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed.mt5 import (
    MT5Feed,
    MT5FeedConfig,
    MT5Unavailable,
    TickPump,
)

TS = int(time.time())
NOW = datetime.now(timezone.utc)
H1 = 3600


def _aligned(period=H1, age_periods=1):
    return TS // period * period - age_periods * period


def _rates(n=5, *, period=H1, price=4000.0):
    last = _aligned(period)
    return [{"time": last - (n - 1 - i) * period,
             "open": price, "high": price + 5, "low": price - 5,
             "close": price + 1, "tick_volume": 10,
             "real_volume": 0, "spread": 24} for i in range(n)]


def _eur_rates(n):
    rows = _rates(n, price=1.08)
    for row in rows:
        row.update(open=1.08, high=1.09, low=1.07, close=1.085,
                   spread=2)
    return rows


class FakeMT5:
    TIMEFRAME_M1 = 1
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_M30 = 30
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16388
    TIMEFRAME_D1 = 16408
    TIMEFRAME_W1 = 32769
    TIMEFRAME_MN1 = 49153
    COPY_TICKS_ALL = 0

    def __init__(self):
        self.rates = _rates()
        self.range_rates = []
        self.ticks = []
        self.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                       time_msc=TS * 1000, volume=1, volume_real=0)
        self.info = NS(point=0.01, digits=2, trade_mode=4,
                       visible=True, select=True, name="XAUUSD")

    def initialize(self, **kw):
        return True

    def shutdown(self):
        pass

    def terminal_info(self):
        return NS(connected=True, server="S")

    def account_info(self):
        return NS(login=123, server="S", balance=1.0, equity=1.0,
                  margin=0.0, margin_free=1.0, currency="USD",
                  leverage=100, trade_mode=0)

    def symbol_select(self, symbol, flag):
        return symbol == "XAUUSD"

    def symbols_get(self):
        return [NS(name="XAUUSD")]

    def symbol_info(self, symbol):
        return self.info

    def symbol_info_tick(self, symbol):
        return self.tick

    def copy_rates_from_pos(self, symbol, tf, pos, count):
        return list(self.rates)

    def copy_rates_range(self, symbol, tf, start, end):
        return list(self.range_rates)

    def copy_ticks_range(self, symbol, start, end, flags):
        return list(self.ticks)

    def last_error(self):
        return (0, "ok")


def _feed(fake=None, **kw):
    kw.setdefault("max_fetch_retries", 1)
    return MT5Feed(MT5FeedConfig(**kw), mt5_module=fake or FakeMT5())


# ---------------------------------------------------------- 1 tick stamps
@pytest.mark.parametrize("stamp", [
    1, 946684800, TS - 20 * 86400,
])
def test_tick_ancient_epoch_absent(stamp):
    fake = FakeMT5()
    fake.tick = NS(bid=4000.0, ask=4000.3, time=stamp,
                   volume=1, volume_real=0)
    assert _feed(fake).tick() is None
    # Weekend-stale (2d) still returns: the pause is real.
    fake.tick = NS(bid=4000.0, ask=4000.3, time=TS - 2 * 86400,
                   volume=1, volume_real=0)
    assert _feed(fake).tick() is not None


def test_tick_time_msc_divergence_absent():
    fake = FakeMT5()
    fake.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                   time_msc=(TS - 86400) * 1000,
                   volume=1, volume_real=0)
    assert _feed(fake).tick() is None
    fake.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                   time_msc="junk", volume=1, volume_real=0)
    assert _feed(fake).tick() is None


# ------------------------------------------------- 2 duplicate bar poison
def test_corrupt_duplicate_does_not_kill_good_bar():
    fake = FakeMT5()
    rows = _rates(5)
    dup = {**rows[2], "close": float("nan"), "high": float("nan")}
    fake.rates = rows + [dup]
    frame = _feed(fake).bars("H1", 6)
    assert frame["close"].tolist() == [4001.0] * 5


def test_jump_duplicate_does_not_replace_good_bar():
    fake = FakeMT5()
    rows = _rates(5)
    dup = {**rows[-1], "open": 40000.0, "high": 40005.0,
           "low": 39995.0, "close": 40001.0}
    fake.rates = rows + [dup]
    frame = _feed(fake).bars("H1", 6)
    assert frame["close"].tolist() == [4001.0] * 5
    # A revised valid duplicate still wins (terminal re-send).
    fake.rates = rows + [{**rows[-1], "close": 4002.0}]
    frame = _feed(fake).bars("H1", 6)
    assert frame["close"].tolist() == [4001.0] * 4 + [4002.0]


# ------------------------------------------------------- 3 ticks_range
def test_ticks_range_locked_and_fractional_absent():
    fake = FakeMT5()
    fake.ticks = [
        {"time": TS - 120, "bid": 4000.0, "ask": 4000.0,
         "volume": 1, "flags": 0},
        {"time": TS - 60.5, "bid": 4000.0, "ask": 4000.3,
         "volume": 1, "flags": 0},
        {"time": TS - 60, "bid": 4000.0, "ask": 4000.3,
         "volume": 1, "flags": 0},
    ]
    out = _feed(fake).ticks_range(NOW - timedelta(hours=1),
                                  NOW + timedelta(hours=1))
    assert len(out) == 1
    assert out["ask"].iloc[0] > out["bid"].iloc[0]


# ------------------------------------------------- 4 wrong-scale / seam
def test_wrong_scale_warm_and_fetch_fail_closed():
    fake = FakeMT5()
    # Battery47: the tick was 217s old by the time the long
    # battery reached this test — too stale to calibrate the
    # offset, and the scale reference was never seeded, so
    # EURUSD bars warmed healthy.  A stale tick's price is
    # still the scale witness; pin that shape explicitly.
    fake.tick = NS(bid=4000.0, ask=4000.3,
                   time=int(time.time()) - 3817,
                   time_msc=(int(time.time()) - 3817) * 1000,
                   volume=1, volume_real=0)
    fake.rates = _eur_rates(100)
    feed = _feed(fake, warm_bars={"H1": 100})
    ok, _ = feed.connect()
    assert ok
    assert len(feed.warm_one("H1")) == 0
    assert feed.poll_status()["ok"] is False

    fake.rates = _eur_rates(20)
    feed = _feed(fake)
    ok, _ = feed.connect()
    assert ok
    out = feed.fetch_new_all(tfs=("H1",))
    assert len(out["H1"]) == 0
    assert feed.poll_status()["ok"] is False


def test_cache_delta_seam_jump_not_served_or_saved(tmp_path):
    fake = FakeMT5()
    fake.rates = _rates(100)
    feed = _feed(fake, warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path))
    ok, _ = feed.connect()
    assert ok
    assert len(feed.warm_one("H1")) >= 99
    last = _aligned()
    fake.range_rates = [
        {"time": last, "open": 40000.0, "high": 40005.0,
         "low": 39995.0, "close": 40001.0, "tick_volume": 10,
         "real_volume": 0, "spread": 24}]
    frame = feed.warm_one("H1")
    assert frame["close"].max() < 5000.0
    # The poisoned seam was not re-saved: a fresh feed on the
    # same cache still warms on the good series.
    fake.range_rates = []
    feed2 = _feed(fake, warm_bars={"H1": 100},
                  warmup_cache_dir=str(tmp_path))
    frame2 = feed2.warm_one("H1")
    assert len(frame2) >= 99
    assert frame2["close"].max() < 5000.0


# ------------------------------------------------- 5 clean-floor stamps
def test_clean_bars_fractional_second_and_tz_normalized():
    base = pd.Timestamp(NOW).floor("h")
    idx = pd.DatetimeIndex([
        base - pd.Timedelta(hours=3),
        base - pd.Timedelta(hours=2) + pd.Timedelta(milliseconds=500),
        base - pd.Timedelta(hours=1)])
    df = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 1, "real_volume": 0,
         "spread": 24}, index=idx)
    out = MT5Feed._clean_bars(df)
    assert len(out) == 2
    assert all(ts.microsecond == 0 for ts in out.index)

    idx_ny = pd.DatetimeIndex(
        [base - pd.Timedelta(hours=2),
         base - pd.Timedelta(hours=1)]).tz_convert(
             "America/New_York")
    df_ny = df.iloc[[0, 2]].copy()
    df_ny.index = idx_ny
    out_ny = MT5Feed._clean_bars(df_ny)
    assert str(out_ny.index.tz) == "UTC"
    assert out_ny.index[-1] == base - pd.Timedelta(hours=1)


# ------------------------------------------------------- 6 market_open
@pytest.mark.parametrize("over", [
    {"visible": False}, {"select": False},
    {"visible": 0}, {"select": 0},
])
def test_market_open_invisible_unselected_closed(over):
    fake = FakeMT5()
    fake.info = NS(point=0.01, digits=2, trade_mode=4,
                   visible=True, select=True, name="XAUUSD")
    for key, val in over.items():
        setattr(fake.info, key, val)
    is_open, _reason = _feed(fake).market_open()
    assert is_open is False


# ------------------------------------------------- 7 over-return bound
def test_bars_over_return_bounded():
    fake = FakeMT5()
    row = _rates(1)[0]
    fake.rates = [row] * 300_001
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)


# ------------------------------------------------------- 8 shutdown
def test_shutdown_feed_serves_nothing_live():
    fake = FakeMT5()
    feed = _feed(fake)
    ok, _ = feed.connect()
    assert ok
    feed.shutdown()
    assert feed.tick() is None
    assert feed.market_open()[0] is False
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 5)
    with pytest.raises(MT5Unavailable):
        feed.ticks_range(NOW - timedelta(hours=1), NOW)
    assert len(feed.warm_one("H1")) == 0
    assert feed.poll_status()["ok"] is False
    # Reconnect revives it.
    ok, _ = feed.reconnect()
    assert ok
    assert feed.tick() is not None


# ------------------------------------------------- 9 pump mutated state
def test_pump_mutated_interval_and_reconnect_survive():
    class SeqFeed:
        cfg = MT5FeedConfig()

        def __init__(self):
            self.seq = [
                {"bid": 4000.0, "ask": 4000.3, "mid": 4000.15,
                 "spread": 0.3, "time": NOW, "symbol": "XAUUSD"},
                {"bid": 4001.0, "ask": 4001.3, "mid": 4001.15,
                 "spread": 0.3,
                 "time": NOW + timedelta(seconds=1),
                 "symbol": "XAUUSD"},
            ]

        def tick(self):
            return self.seq.pop(0) if self.seq else None

    def bad_sleep(_s):
        raise RuntimeError("sleep exploded")

    pump = TickPump(SeqFeed(), interval=0, sleep=bad_sleep)
    pump.interval = float("nan")
    pump.reconnect_after_sec = float("nan")
    got = []
    pump.run(got.append, max_ticks=2)
    assert [t["bid"] for t in got] == [4000.0, 4001.0]


# ------------------------------------------------- 10 oversized files
def test_oversized_cache_and_offset_files_refused_unread(
        tmp_path, monkeypatch):
    fake = FakeMT5()
    feed = _feed(fake, warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path))
    csv_path, sidecar = feed._warmup_cache_paths("H1")
    with open(sidecar, "w", encoding="utf-8") as f:
        json.dump({"symbol": "XAUUSD", "tf": "H1",
                   "warm_bars": 100, "server": None, "login": None,
                   "utc_offset": 0.0, "content_key": "x",
                   "rows": 100, "last_bar": str(NOW)}, f)
    with open(csv_path, "wb") as f:
        f.write(b"x" * (65 * 1024 * 1024))

    reads = []
    real_read_csv = pd.read_csv

    def counting_read_csv(*args, **kw):
        reads.append(args)
        return real_read_csv(*args, **kw)

    monkeypatch.setattr(pd, "read_csv", counting_read_csv)
    assert feed._load_warmup_cache("H1") is None
    assert reads == []

    offset_path = tmp_path / "mt5_utc_offset.json"
    offset_path.write_bytes(b" " * (2 * 1024 * 1024))
    assert feed._load_persisted_offset() is False


# ------------------------------------------------- 11 composed rehearsal
Rate = namedtuple(
    "Rate", ["time", "open", "high", "low", "close",
             "tick_volume", "real_volume", "spread"])
Tick = namedtuple(
    "Tick", ["bid", "ask", "time", "time_msc", "volume",
             "volume_real"])


def test_composed_live_shape_rehearsal(tmp_path):
    """Strict fake (namedtuple rows as the terminal returns):
    connect -> warmup -> fetch -> poll healthy; then a corrupt
    tick and a corrupt bar must not poison or serve live."""
    fake = FakeMT5()
    fake.rates = [Rate(**row) for row in _rates(100)]
    fake.tick = Tick(bid=4000.0, ask=4000.3, time=TS,
                     time_msc=TS * 1000, volume=1, volume_real=0)
    feed = _feed(fake, warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path))
    ok, _ = feed.connect()
    assert ok
    frame = feed.warm_one("H1")
    assert len(frame) >= 99
    assert frame.index[-1] + pd.Timedelta(hours=1) \
        <= pd.Timestamp(NOW) + pd.Timedelta(seconds=5)
    out = feed.fetch_new_all(
        {"H1": frame.index[-1]}, tfs=("H1",))
    assert len(out["H1"]) == 0  # nothing newer closed yet
    assert feed.poll_status()["ok"] is True

    # Corrupt tick: ancient stamp at a jump price.
    fake.tick = Tick(bid=40000.0, ask=40000.3, time=TS - 30 * 86400,
                     time_msc=(TS - 30 * 86400) * 1000,
                     volume=1, volume_real=0)
    assert feed.tick() is None

    # Corrupt bar: jump duplicate of the last closed open.
    rows = _rates(100)
    dup = {**rows[-1], "open": 40000.0, "high": 40005.0,
           "low": 39995.0, "close": 40001.0}
    fake.rates = [Rate(**row) for row in rows + [dup]]
    frame2 = feed.warm_one("H1")
    assert frame2["close"].max() < 5000.0
    assert feed.poll_status()["ok"] is True

    # Pump over the real feed: corrupt tick held, good delivered.
    fake.tick = Tick(bid=4000.0, ask=4000.3, time=int(time.time()),
                     time_msc=int(time.time()) * 1000,
                     volume=1, volume_real=0)
    pump = TickPump(feed, interval=0, sleep=lambda s: None)
    got = []
    pump.run(got.append, max_ticks=1)
    assert len(got) == 1 and got[0]["bid"] == 4000.0
