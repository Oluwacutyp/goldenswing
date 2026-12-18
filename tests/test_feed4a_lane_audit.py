"""Feed4 slice A audit: MT5 feed + tick log degenerate shapes.

Gold crosses auto-detected as gold, stale/thin/wrong-spacing live
fetches served healthy, sub-resolution and jump prints delivered,
_valid_tick blind to mid/spread/volume/symbol/age, poll_status
healthy forever, empty gap-backfill dropping months silently,
foreign/duplicate tick rows relabeled, unbounded range windows,
fractional epoch/volume/spread, junk broker constants, and
TickLogger trusting supplied spread / duplicates / ancient days.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed.mt5 import (
    MT5Feed,
    MT5FeedConfig,
    MT5Unavailable,
    TickPump,
    _valid_tick,
)
from goldenswing.feed.tick_log import TickLogger, normalize_tick_frame

NOW = datetime.now(timezone.utc)
TS = int(time.time())
H1 = 3600


def _aligned(period=H1, age_periods=1):
    base = TS // period * period
    return base - age_periods * period


def _rates(n=5, *, period=H1, end_age=1, price=4000.0, **over):
    last = _aligned(period, end_age)
    rows = []
    for i in range(n):
        row = {"time": last - (n - 1 - i) * period,
               "open": price, "high": price + 5, "low": price - 5,
               "close": price + 1, "tick_volume": 10,
               "real_volume": 0, "spread": 24}
        row.update(over)
        rows.append(row)
    return rows


class FakeMT5:
    TIMEFRAME_M1 = 1
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16388
    TIMEFRAME_D1 = 16408
    TIMEFRAME_W1 = 32769
    TIMEFRAME_MN1 = 49153
    COPY_TICKS_ALL = 0

    def __init__(self, symbols=("XAUUSD",)):
        self.symbols = list(symbols)
        self.rates = _rates()
        self.range_rates = []
        self.ticks = []
        self.range_calls = 0
        self.tick_calls = 0
        self.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                       volume=1, volume_real=0)
        self.info = NS(point=0.01, digits=2, trade_mode=4)

    def initialize(self, **kw):
        return True

    def shutdown(self):
        pass

    def terminal_info(self):
        return NS(connected=True, server="Srv")

    def account_info(self):
        return NS(login=42, server="Srv", balance=1.0, equity=1.0,
                  margin=0.0, margin_free=1.0, currency="USD",
                  leverage=500, trade_mode=0)

    def symbol_select(self, symbol, enable):
        return symbol in self.symbols

    def symbols_get(self):
        return [NS(name=s) for s in self.symbols]

    def symbol_info(self, symbol):
        return self.info if symbol in self.symbols else None

    def symbol_info_tick(self, symbol):
        return self.tick

    def copy_rates_from_pos(self, symbol, tf, pos, count):
        return self.rates

    def copy_rates_range(self, symbol, tf, start, end):
        self.range_calls += 1
        return self.range_rates

    def copy_ticks_range(self, symbol, start, end, flags):
        self.tick_calls += 1
        return self.ticks

    def last_error(self):
        return (0, "ok")


def _feed(fake=None, **kw):
    kw.setdefault("max_fetch_retries", 1)
    kw.setdefault("max_connect_attempts", 1)
    kw.setdefault("granularities", ("H1",))
    kw.setdefault("macro_tfs", ())
    return MT5Feed(MT5FeedConfig(**kw), mt5_module=fake or FakeMT5())


# --------------------------------------------------------------- 1 detect
@pytest.mark.parametrize("symbols", [
    ["XAUUSDJPY"], ["XAUUSDEUR"], ["XAUUSD evil"],
    ["XAUUSDJPY", "XAUUSDEUR", "EURUSD"],
])
def test_detect_never_chooses_gold_cross(symbols):
    feed = _feed(FakeMT5(symbols))
    ok, _msg = feed.connect()
    assert not ok
    assert feed.cfg.symbol == "XAUUSD"


@pytest.mark.parametrize("symbols,want", [
    (["XAUUSDJPY", "XAUUSD.r"], "XAUUSD.r"),
    (["XAUUSDEUR", "XAUUSDm"], "XAUUSDm"),
    (["XAUUSD.pro"], "XAUUSD.pro"),
    (["XAUUSD_i"], "XAUUSD_i"),
])
def test_detect_suffix_variants_ok(symbols, want):
    feed = _feed(FakeMT5(symbols))
    ok, _msg = feed.connect()
    assert ok
    assert feed.cfg.symbol == want


# ------------------------------------------------- 2 freshness/depth/spacing
def test_warm_stale_thin_wrong_spacing_fail_closed():
    fake = FakeMT5()
    fake.rates = _rates(100, end_age=24 * 60)  # latest 60d old
    feed = _feed(fake, warm_bars={"H1": 100})
    assert len(feed.warm_one("H1")) == 0
    assert feed.poll_status()["ok"] is False

    fake.rates = _rates(1)  # 1 fresh bar for a 100-bar warmup
    feed = _feed(fake, warm_bars={"H1": 100})
    assert len(feed.warm_one("H1")) == 0
    assert feed.poll_status()["ok"] is False

    fake.rates = _rates(100, period=300)  # M5 spacing served as H1
    feed = _feed(fake, warm_bars={"H1": 100})
    assert len(feed.warm_one("H1")) == 0
    assert feed.poll_status()["ok"] is False


def test_warm_fresh_full_ok_and_poll_ok():
    fake = FakeMT5()
    fake.rates = _rates(100)
    feed = _feed(fake, warm_bars={"H1": 100})
    assert len(feed.warm_one("H1")) >= 99
    assert feed.poll_status()["ok"] is True


def test_fetch_stale_thin_wrong_spacing_not_healthy():
    fake = FakeMT5()
    fake.rates = _rates(5, end_age=24 * 60)
    feed = _feed(fake)
    out = feed.fetch_new_all(tfs=("H1",))
    assert len(out["H1"]) == 0
    assert feed.poll_status()["ok"] is False

    fake.rates = _rates(1)
    feed = _feed(fake)
    feed.fetch_new_all(tfs=("H1",))
    assert feed.poll_status()["ok"] is False

    fake.rates = _rates(20, period=300)
    feed = _feed(fake)
    out = feed.fetch_new_all(tfs=("H1",))
    assert len(out["H1"]) == 0
    assert feed.poll_status()["ok"] is False


# ------------------------------------------------------- 3 continuity/min
def test_tick_min_price_and_degenerate_spread():
    fake = FakeMT5()
    fake.tick = NS(bid=1e-12, ask=2e-12, time=TS, volume=1,
                   volume_real=0)
    assert _feed(fake).tick() is None
    fake.tick = NS(bid=0.01, ask=1.01, time=TS, volume=1,
                   volume_real=0)
    assert _feed(fake).tick() is None


def _pump_seq(seq, **kw):
    class SeqFeed:
        cfg = MT5FeedConfig()

        def __init__(self):
            self.seq = list(seq)
            self.reconnects = 0

        def tick(self):
            return self.seq.pop(0) if self.seq else None

        def reconnect(self):
            self.reconnects += 1
            return True, "ok"

    feed = SeqFeed()
    kw.setdefault("sleep", lambda s: None)
    return feed, TickPump(feed, interval=0, **kw)


def _tk(sec, bid, **over):
    tick = {"bid": bid, "ask": bid + 0.3, "mid": bid + 0.15,
            "spread": 0.3, "time": NOW + timedelta(seconds=sec),
            "tick_volume": 1, "real_volume": 0}
    tick.update(over)
    return tick


def test_pump_jump_prints_not_delivered():
    _feed_obj, pump = _pump_seq(
        [_tk(0, 4000.0), _tk(1, 40000.0), _tk(2, 40.0),
         _tk(3, 4001.0)])
    got = []
    pump.run(got.append, max_ticks=2)
    assert [t["bid"] for t in got] == [4000.0, 4001.0]


def test_pump_sustained_jump_reanchors():
    _feed_obj, pump = _pump_seq(
        [_tk(0, 4000.0), _tk(1, 5000.0), _tk(2, 5001.0),
         _tk(3, 5002.0), _tk(4, 5003.0)])
    got = []
    pump.run(got.append, max_ticks=3)
    assert [t["bid"] for t in got] == [4000.0, 5002.0, 5003.0]


def test_bar_absurd_geometry_spread_min_price_absent():
    fake = FakeMT5()
    good = _rates(1)[0]
    rows = [
        {**good, "time": good["time"] - 5 * H1},
        {**good, "time": good["time"] - 4 * H1, "open": 1e-12,
         "high": 2e-12, "low": 1e-13, "close": 1.5e-12},
        {**good, "time": good["time"] - 3 * H1, "high": 40000.0,
         "low": 40.0},
        {**good, "time": good["time"] - 2 * H1, "spread": 10 ** 7},
        {**good, "time": good["time"] - H1, "close": 40000.0,
         "high": 40005.0, "low": 39995.0, "open": 39999.0},
        good,
    ]
    fake.rates = rows
    frame = _feed(fake).bars("H1", 6)
    assert frame["close"].tolist() == [4001.0, 4001.0]


# ------------------------------------------------------------- 4 _valid_tick
@pytest.mark.parametrize("over", [
    {"mid": float("nan")}, {"mid": 9999.0}, {"mid": "x"},
    {"spread": -0.3}, {"spread": 99.0}, {"spread": float("inf")},
    {"tick_volume": float("inf")}, {"tick_volume": -1},
    {"tick_volume": 1.5}, {"real_volume": float("nan")},
    {"symbol": 123}, {"symbol": ""},
])
def test_valid_tick_mid_spread_volume_symbol(over):
    assert not _valid_tick(_tk(0, 4000.0, **over))
    assert _valid_tick(_tk(0, 4000.0, symbol="XAUUSD"))


def test_valid_tick_foreign_and_ancient():
    assert not _valid_tick(_tk(0, 4000.0, symbol="EURUSD"),
                           expected_symbol="XAUUSD")
    ancient = _tk(0, 4000.0)
    ancient["time"] = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert not _valid_tick(ancient)


def test_pump_foreign_and_ancient_not_delivered_watchdog():
    _f, pump = _pump_seq([_tk(0, 4000.0, symbol="EURUSD"),
                          _tk(1, 4000.0, symbol="XAUUSD")])
    got = []
    pump.run(got.append, max_ticks=1)
    assert len(got) == 1

    base = datetime(2020, 1, 1, tzinfo=timezone.utc)
    seq = [{**_tk(0, 4000.0), "time": base + timedelta(seconds=i)}
           for i in range(10)]
    clock = [0.0]

    def sleep(_s):
        clock[0] += 30.0

    feed_obj, pump = _pump_seq(seq, reconnect_after_sec=60.0,
                               clock=lambda: clock[0], sleep=sleep,
                               market_open=lambda: True)
    got = []
    spins = [0]

    def idle():
        spins[0] += 1
        if spins[0] >= 8:
            pump.stop()

    pump.run(got.append, on_idle=idle)
    assert got == []
    assert feed_obj.reconnects >= 1  # ancient never reset watchdog


# ------------------------------------------------------------ 5 poll_status
def test_poll_never_fetched_and_shutdown_not_ok():
    feed = _feed()
    status = feed.poll_status()
    assert status["ok"] is False and status["reason"]
    ok, _ = feed.connect()
    assert ok
    assert feed.poll_status()["ok"] is False  # connected, never fetched
    feed.fetch_new_all(tfs=("H1",))
    assert feed.poll_status()["ok"] is True
    feed.shutdown()
    assert feed.poll_status()["ok"] is False


def test_poll_ancient_bars_and_last_ok_not_ok():
    feed = _feed()
    feed.fetch_new_all(tfs=("H1",))
    assert feed.poll_status()["ok"] is True
    feed._tf_last_bar["H1"] = pd.Timestamp(NOW - timedelta(days=60))
    assert feed.poll_status()["ok"] is False

    feed = _feed()
    feed.fetch_new_all(tfs=("H1",))
    feed._tf_last_ok["H1"] = time.monotonic() - 30 * 86400
    assert feed.poll_status()["ok"] is False


@pytest.mark.parametrize("tfs", [123, (), ("XYZ",)])
def test_fetch_junk_roster_poll_not_ok(tfs):
    feed = _feed()
    feed.fetch_new_all(tfs=tfs)
    status = feed.poll_status()
    assert status["ok"] is False and status["reason"]


# ---------------------------------------------------------- 6 gap backfill
def test_empty_gap_backfill_not_healthy():
    fake = FakeMT5()
    fake.rates = _rates(5)
    fake.range_rates = []
    feed = _feed(fake)
    cursor = NOW - timedelta(days=330)
    feed.fetch_new_all({"H1": cursor}, tfs=("H1",))
    status = feed.poll_status()
    assert status["ok"] is False
    assert "backfill" in (status["reason"] or "") \
        or "gap" in (status["reason"] or "")


def test_partial_gap_backfill_not_healthy():
    fake = FakeMT5()
    fake.rates = _rates(5)
    fake.range_rates = _rates(24)  # only the last day of an 11mo gap
    feed = _feed(fake)
    feed.fetch_new_all({"H1": NOW - timedelta(days=330)}, tfs=("H1",))
    assert feed.poll_status()["ok"] is False


# ------------------------------------------- 7 ticks_range / normalize rows
def _tick_row(sec, bid=4000.0, **over):
    row = {"time": TS + sec, "bid": bid, "ask": bid + 0.3,
           "volume": 1, "flags": 0}
    row.update(over)
    return row


def test_ticks_range_foreign_duplicates_all_corrupt():
    fake = FakeMT5()
    fake.ticks = [_tick_row(-120, symbol="EURUSD"),
                  _tick_row(-60, symbol="XAUUSD"),
                  _tick_row(-60, symbol="XAUUSD")]
    out = _feed(fake).ticks_range(NOW - timedelta(hours=1),
                                  NOW + timedelta(hours=1))
    assert len(out) == 1

    fake.ticks = [_tick_row(-60, bid=float("nan"))]
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1),
                                NOW + timedelta(hours=1))
    fake.ticks = [_tick_row(-60, symbol="EURUSD")]
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1),
                                NOW + timedelta(hours=1))
    # Valid rows merely outside the window: empty, not an error.
    fake.ticks = [_tick_row(-86400)]
    out = _feed(fake).ticks_range(NOW - timedelta(hours=1),
                                  NOW + timedelta(hours=1))
    assert len(out) == 0


def test_normalize_foreign_not_relabeled_duplicates_deduped():
    df = pd.DataFrame([
        _tick_row(-120, symbol="EURUSD"),
        _tick_row(-60, symbol="XAUUSD"),
        _tick_row(-60, symbol="XAUUSD"),
    ])
    out = normalize_tick_frame(df, symbol="XAUUSD")
    assert len(out) == 1
    assert set(out["symbol"]) == {"XAUUSD"}


# ------------------------------------------------------------- 8 range caps
def test_range_windows_bounded_and_over_return_capped():
    fake = FakeMT5()
    feed = _feed(fake)
    with pytest.raises(MT5Unavailable):
        feed.bars_range("H1", NOW - timedelta(days=3650), NOW)
    assert fake.range_calls == 0
    with pytest.raises(MT5Unavailable):
        feed.ticks_range(NOW - timedelta(days=365), NOW)
    assert fake.tick_calls == 0

    # 1000 distinct-minute bars inside a 1-day H1 window.
    last = _aligned(60, 1)
    fake.range_rates = [
        {"time": last - i * 60, "open": 4000.0, "high": 4005.0,
         "low": 3995.0, "close": 4001.0, "tick_volume": 1,
         "real_volume": 0, "spread": 24} for i in range(1000)]
    with pytest.raises(MT5Unavailable):
        feed.bars_range("H1", NOW - timedelta(days=1),
                        NOW + timedelta(hours=1))


def test_fetch_ancient_cursor_bounded():
    fake = FakeMT5()
    feed = _feed(fake)
    out = feed.fetch_new_all(
        {"H1": datetime(2000, 1, 3, tzinfo=timezone.utc)},
        tfs=("H1",))
    assert len(out["H1"]) == 0
    assert fake.range_calls == 0
    assert feed.poll_status()["ok"] is False


# ------------------------------------------------------- 9 fractional shapes
def test_fractional_epoch_volume_spread():
    fake = FakeMT5()
    good = _rates(3)
    rows = [
        {**good[0], "time": good[0]["time"] + 0.5},
        {**good[1], "tick_volume": 1.5, "real_volume": 0.5},
        {**good[2], "spread": 24.5},
        {**good[2], "time": good[2]["time"] + 0.5},
    ]
    fake.rates = rows
    frame = _feed(fake).bars("H1", 4)
    assert len(frame) == 1
    assert frame["volume"].iloc[0] == 0
    assert frame["real_volume"].iloc[0] == 0


# ------------------------------------------------------ 10 broker constants
@pytest.mark.parametrize("const", ["16385", True, 1.5, 999, -1, None])
def test_junk_tf_const_refused(const):
    fake = FakeMT5()
    fake.TIMEFRAME_H1 = const
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)


def test_duplicate_tf_const_and_junk_copy_ticks_refused():
    fake = FakeMT5()
    fake.TIMEFRAME_H1 = 5  # M5's const wearing H1's name
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)
    fake = FakeMT5()
    fake.COPY_TICKS_ALL = "all"
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)
    fake.COPY_TICKS_ALL = 2  # TRADE-only is not ALL
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)


def test_point_digits_mismatch_refused():
    fake = FakeMT5()
    fake.info = NS(point=0.001, digits=2)
    with pytest.raises(MT5Unavailable):
        _feed(fake).symbol_point_digits("XAUUSD")
    fake.info = NS(point=0.01, digits=2)
    assert _feed(fake).symbol_point_digits("XAUUSD") == (0.01, 2)


def test_ticklogger_spread_recomputed_duplicates_ancient(tmp_path):
    logger = TickLogger(tmp_path, symbol="XAUUSD")
    tick = {"time": NOW, "bid": 4000.0, "ask": 4000.3,
            "spread": 0.3, "tick_volume": 1.5, "symbol": "XAUUSD"}
    # A divergent spread claim is corrupt, never silently
    # recomputed-and-warehoused (feed9c supersedes feed4a).
    assert logger.log({**tick, "spread": 0.01}) is False
    assert logger.log(tick) is True
    assert logger.log(dict(tick)) is False  # exact duplicate
    ancient = {**tick, "time": datetime(2020, 1, 1,
                                        tzinfo=timezone.utc)}
    assert logger.log(ancient) is False
    logger.close()
    files = list(tmp_path.glob("mt5_ticks_*.csv"))
    assert len(files) == 1
    lines = files[0].read_text().strip().splitlines()
    assert len(lines) == 2  # header + one row
    assert lines[1].endswith(",0,0,0.30000")  # frac vol absent, spread true
