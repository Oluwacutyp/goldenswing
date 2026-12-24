"""Feed round8 slice A audit: MT5 bars/freshness only.

New shapes on base 1c3949b (feed2-7a already fixed): a broker
callback mutating shutdown / cfg.symbol / UTC offset
reentrantly mid-copy_rates still served bars (and warm saved
them under the flipped symbol); warm_one after shutdown served
the disk cache; a scale-fatal warm fell back to an unchecked
foreign-scale cache; a foreign-scale gap-backfill head welded
to a gold refresh; 1-2 bar off-grid / sub-period frames passed
grid+shape+range (the <3 exemption); future latest bars passed
shape, naive/RangeIndex/unhashable-TF crashed shape/grid raw;
an eq-lying TF string misrouted _closed_only/closed_bar_close;
unknown/whitespace warm TF vanished silently.  Plus the owner
Copy-on-Write live shape: read-only-backed frames through the
whole bar path under copy_on_write=True, returned frames
writable and never aliasing the caller's.  Corrupt inputs must
never read healthy/live; honest paths stay green.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.feed.mt5 import (
    MT5Feed,
    MT5FeedConfig,
    MT5Unavailable,
)

TS = int(time.time())
NOW = datetime.now(timezone.utc)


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
        self.rates = _rates(120)
        self.range_rates = []
        self.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                       time_msc=TS * 1000, volume=1,
                       volume_real=0)
        self.info = NS(point=0.01, digits=2, trade_mode=4,
                       visible=True, select=True, name="XAUUSD")
        self.acct = NS(login=123, server="S", balance=1000.0,
                       equity=1000.0, margin=0.0,
                       margin_free=1000.0, currency="USD",
                       leverage=100, trade_mode=0)

    def initialize(self, **kw):
        return True

    def shutdown(self):
        pass

    def terminal_info(self):
        return NS(connected=True, server="S")

    def account_info(self):
        return self.acct

    def symbol_select(self, symbol, flag):
        return True

    def symbols_get(self):
        return [NS(name="XAUUSD")]

    def symbol_info(self, symbol):
        return self.info

    def symbol_info_tick(self, symbol):
        return self.tick

    def copy_rates_from_pos(self, symbol, tf, pos, count):
        return self.rates

    def copy_rates_range(self, symbol, tf, start, end):
        return self.range_rates

    def last_error(self):
        return (0, "ok")


def _rates(n=5, *, period=3600, price=4000.0, end=None):
    last = (end or TS) // period * period - period
    return [{"time": last - (n - 1 - i) * period,
             "open": price, "high": price + 5,
             "low": price - 5, "close": price + 1,
             "tick_volume": 10, "real_volume": 0, "spread": 24}
            for i in range(n)]


def _feed(fake=None, **cfg_kw):
    cfg_kw.setdefault("max_fetch_retries", 1)
    cfg_kw.setdefault("max_connect_attempts", 1)
    return MT5Feed(MT5FeedConfig(**cfg_kw),
                   mt5_module=fake or FakeMT5())


def _bars(n=5, *, price=4000.0):
    idx = pd.date_range(
        pd.Timestamp.now(tz="UTC").floor("h")
        - pd.Timedelta(hours=n), periods=n, freq="1h", tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 5, "low": price - 5,
         "close": price + 1, "volume": 10.0, "real_volume": 0,
         "spread": 24}, index=idx)


# ------------------------------------------ reentrant TOCTOU flips
def test_reentrant_identity_flip_never_serves_bars(tmp_path):
    for mutate in (
            lambda feed: setattr(feed, "_shutdown", True),
            lambda feed: setattr(feed.cfg, "symbol", "EURUSD"),
            lambda feed: setattr(feed.cfg, "symbol", "XAUUSDm"),
            lambda feed: setattr(
                feed, "_utc_offset_seconds", 1800.0)):
        fake = FakeMT5()
        feed = _feed(fake)
        orig = fake.copy_rates_from_pos

        def evil(symbol, tf, pos, count, _m=mutate, _f=feed,
                 _o=orig):
            _m(_f)
            return _o(symbol, tf, pos, count)

        fake.copy_rates_from_pos = evil
        with pytest.raises(MT5Unavailable):
            feed.bars("H1", 5)
        assert feed.poll_status()["ok"] is False
        # Restore recovers.
        fake.copy_rates_from_pos = orig
        feed._shutdown = False
        feed.cfg.symbol = "XAUUSD"
        feed._utc_offset_seconds = 0.0
        assert len(feed.bars("H1", 5)) == 5

    # Range path: same flip mid-copy_rates_range is loud.
    fake = FakeMT5()
    fake.range_rates = _rates(5)
    feed = _feed(fake)
    orig_range = fake.copy_rates_range

    def evil_range(symbol, tf, start, end):
        feed._shutdown = True
        return orig_range(symbol, tf, start, end)

    fake.copy_rates_range = evil_range
    with pytest.raises(MT5Unavailable):
        feed.bars_range("H1", NOW - timedelta(hours=10), NOW)

    # Warm: flipped symbol must not relabel/save the cache.
    cache = tmp_path / "cache"
    fake = FakeMT5()
    feed = _feed(fake, warm_bars={"H1": 100},
                 warmup_cache_dir=str(cache))
    orig = fake.copy_rates_from_pos

    def evil_warm(symbol, tf, pos, count):
        feed.cfg.symbol = "XAUUSDm"
        return orig(symbol, tf, pos, count)

    fake.copy_rates_from_pos = evil_warm
    assert len(feed.warm_one("H1")) == 0
    assert not cache.exists() or os.listdir(cache) == []
    assert feed.poll_status()["ok"] is False
    fake.copy_rates_from_pos = orig
    feed.cfg.symbol = "XAUUSD"
    assert len(feed.warm_one("H1")) >= 99


def test_shutdown_warm_never_serves_cache(tmp_path):
    fake = FakeMT5()
    feed = _feed(fake, warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path / "cache"))
    assert len(feed.warm_one("H1")) >= 99
    feed._shutdown = True
    assert len(feed.warm_one("H1")) == 0
    assert feed._warm_errors.get("H1")
    assert len(feed.warm_start_all()["H1"]) == 0
    assert feed.poll_status()["ok"] is False
    feed._shutdown = False
    assert len(feed.warm_one("H1")) >= 99


def test_warm_unknown_tf_named_not_silent():
    for junk in ("   ", "XX", 123, None, ["H1"]):
        feed = _feed()
        assert len(feed.warm_one(junk)) == 0
        assert feed._warm_errors, junk
        assert feed.poll_status()["ok"] is False


# --------------------------------------- scale-fatal cache fallback
def test_scale_fatal_warm_never_falls_back_to_foreign_cache(
        tmp_path):
    fake = FakeMT5()
    feed = _feed(fake, warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path / "cache"))
    assert len(feed.warm_one("H1")) >= 99
    # Tick mid now proves both live bars and cache are the
    # wrong instrument scale: neither may warm the stack.
    feed._last_tick_mid = 1.1
    assert len(feed.warm_one("H1")) == 0
    assert feed._warm_errors.get("H1")
    assert feed.poll_status()["ok"] is False
    # Terminal down too: still no foreign cache serve.
    fake.rates = []
    assert len(feed.warm_one("H1")) == 0
    feed._last_tick_mid = 4000.0
    fake.rates = _rates(120)
    assert len(feed.warm_one("H1")) >= 99


def test_foreign_backfill_head_never_welds_to_refresh():
    fake = FakeMT5()
    feed = _feed(fake)
    feed._last_tick_mid = 4000.0

    def foreign_range(symbol, tf, start, end):
        s = int(start.timestamp()) // 3600 * 3600
        e = int(end.timestamp())
        return [{"time": t, "open": 1.1, "high": 1.11,
                 "low": 1.09, "close": 1.1, "tick_volume": 10,
                 "real_volume": 0, "spread": 24}
                for t in range(s, e, 3600)]

    fake.copy_rates_range = foreign_range
    since = NOW - timedelta(days=30)
    out = feed.fetch_new_all({"H1": since}, tfs=("H1",))
    frame = out["H1"]
    assert len(frame) == 0 or frame["close"].min() > 100.0
    assert feed._tf_errors.get("H1")
    assert feed.poll_status()["ok"] is False
    # Honest gold backfill still welds and reads healthy.
    fake.copy_rates_range = lambda symbol, tf, start, end: [
        {**r, "time": t} for t, r in zip(
            range(int(start.timestamp()) // 3600 * 3600,
                  int(end.timestamp()), 3600),
            _rates(10000, end=int(end.timestamp())))]
    feed2 = _feed(fake)
    feed2._last_tick_mid = 4000.0
    out = feed2.fetch_new_all({"H1": since}, tfs=("H1",))
    assert len(out["H1"]) > 500
    assert out["H1"]["close"].min() > 100.0


# ------------------------------------------- thin off-grid / shape
def test_thin_off_grid_and_subperiod_frames_refused(tmp_path):
    feed = _feed()
    for n in (2, 3):
        frame = _bars(n)
        frame.index = frame.index + pd.Timedelta(minutes=37)
        assert feed._grid_error("H1", frame) is not None
        assert feed._frame_shape_error(
            "H1", frame, NOW) is not None
    # On-grid minutes, sub-period spacing (M5 wearing H1).
    frame = _bars(2)
    frame.index = pd.DatetimeIndex(
        [frame.index[0], frame.index[0]
         + pd.Timedelta(minutes=5)])
    assert feed._frame_shape_error("H1", frame, NOW) is not None
    # Honest 2-bar weekend gap still passes shape.
    frame = _bars(2)
    frame.index = pd.DatetimeIndex(
        [frame.index[0] - pd.Timedelta(days=2), frame.index[1]])
    assert feed._frame_shape_error("H1", frame, NOW) is None
    # Range: 2 M5-spaced bars in an H1 window are loud.
    fake = FakeMT5()
    last = TS // 3600 * 3600 - 3600
    fake.range_rates = [
        {**_rates(1)[0], "time": last},
        {**_rates(1)[0], "time": last + 300}]
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars_range(
            "H1", datetime.fromtimestamp(last - 3600, timezone.utc),
            datetime.fromtimestamp(last + 7200, timezone.utc))
    # Off-grid frame never banks as warmup-cache truth.
    cache = tmp_path / "cache"
    feed = _feed(warmup_cache_dir=str(cache))
    off = _bars(120)
    off.index = off.index + pd.Timedelta(minutes=37)
    feed._save_warmup_cache("H1", off)
    assert not cache.exists() or os.listdir(cache) == []
    # Range: 2 bars at :37 are loud too.
    fake.range_rates = [
        {**_rates(1)[0], "time": last - 3600 + 37 * 60},
        {**_rates(1)[0], "time": last + 37 * 60}]
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars_range(
            "H1", datetime.fromtimestamp(last - 3600, timezone.utc),
            datetime.fromtimestamp(last + 7200, timezone.utc))


def test_shape_future_naive_and_junk_frames_fail_closed():
    feed = _feed()
    future = _bars(5)
    future.index = future.index + pd.Timedelta(days=30)
    assert feed._frame_shape_error("H1", future, NOW) is not None
    naive = _bars(5)
    naive.index = naive.index.tz_localize(None)
    assert feed._frame_shape_error("H1", naive, NOW) is not None
    plain = pd.DataFrame({"close": [1.0, 2.0, 3.0]})
    assert feed._frame_shape_error("H1", plain, NOW) is not None
    assert feed._grid_error("H1", plain) is not None
    nat = _bars(3)
    nat.index = pd.DatetimeIndex(
        [nat.index[0], pd.NaT, nat.index[2]])
    assert feed._frame_shape_error("H1", nat, NOW) is not None
    for junk_tf in (["H1"], {"H1": 1}, 123, None):
        assert feed._grid_error(junk_tf, _bars(3)) is not None
        assert feed._frame_shape_error(
            junk_tf, _bars(3), NOW) is not None
        assert feed._freshness_allowance(
            junk_tf, NOW) > timedelta(0)
    class LyingFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return LyingFrame

    lying = LyingFrame(_bars(5))
    assert feed._grid_error("H1", lying) is not None
    assert feed._frame_shape_error("H1", lying, NOW) is not None
    assert len(MT5Feed._closed_only(lying, "H1", NOW)) == 0
    # Date-only refresh cursor is junk, named, no fetch.
    feed = _feed()
    out = feed.fetch_new_all(
        {"H1": NOW.strftime("%Y-%m-%d")}, tfs=("H1",))
    assert len(out["H1"]) == 0
    assert feed._cursor_errors.get("H1")
    # Forming bar (open within the skew band) still passes.
    forming = _bars(5)
    assert feed._frame_shape_error("H1", forming, NOW) is None


def test_lying_tf_string_never_misroutes():
    class EqTF(str):
        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("H1")

    # One fresh clock for frame and judgement (battery85):
    # module NOW ages across an hour boundary during a long
    # battery batch while the frame is built from wall now,
    # and the closed count drops to 3 on the stale clock.
    now = datetime.now(timezone.utc)
    frame = _bars(5)
    frame.index = pd.date_range(
        pd.Timestamp(now).floor("h")
        - pd.Timedelta(hours=4), periods=5, freq="1h", tz="UTC")
    closed = MT5Feed._closed_only(frame, EqTF("H1"), now)
    assert len(closed) == 4  # H1 rule, not the MN1 branch
    assert MT5Feed.closed_bar_close(
        EqTF("H1"), now) == pd.Timestamp(now).floor("1h")
    feed = _feed()
    assert feed._grid_error(EqTF("H1"), frame) is None
    assert feed._warm_stale_after(EqTF("H1")) == \
        feed._warm_stale_after("H1")


# --------------------------------- CoW / read-only / aliasing path
def _readonly(frame):
    for col in frame.columns:
        frame[col].to_numpy().setflags(write=False)
    return frame


def test_copy_on_write_readonly_bar_path(tmp_path):
    with pd.option_context("mode.copy_on_write", True):
        # Clean: read-only backing, bad volume rewritten to 0
        # copy-first, caller frame untouched.
        src = _bars(5)
        src["volume"] = -1.0
        _readonly(src)
        cleaned = MT5Feed._clean_bars(src)
        assert len(cleaned) == 5
        assert cleaned["volume"].tolist() == [0.0] * 5
        assert src["volume"].tolist() == [-1.0] * 5
        # Returned frame is writable (reader daily-bar shape:
        # writing into its arrays must not crash read-only).
        # to_numpy() is read-only by CoW design; the frame
        # itself must accept pandas-level writes copy-first.
        arr = cleaned["close"].to_numpy(copy=True)
        arr[0] = 4002.0
        cleaned.iloc[0, cleaned.columns.get_loc("close")] = 4002.0
        assert cleaned["close"].iloc[0] == 4002.0

        # Bars from read-only DataFrame / structured rates.
        rates = _readonly(pd.DataFrame(_rates(5)))
        fake = FakeMT5()
        fake.rates = rates
        frame = _feed(fake).bars("H1", 5)
        assert len(frame) == 5
        frame.iloc[0, frame.columns.get_loc("close")] = 4002.0
        assert rates["close"].tolist() == [4001.0] * 5
        dtype = [("time", "i8"), ("open", "f8"), ("high", "f8"),
                 ("low", "f8"), ("close", "f8"),
                 ("tick_volume", "i8"), ("real_volume", "i8"),
                 ("spread", "i8")]
        raw = np.array(
            [(r["time"], r["open"], r["high"], r["low"],
              r["close"], 10, 0, 24) for r in _rates(5)],
            dtype=dtype)
        raw.setflags(write=False)
        fake.rates = raw
        assert len(_feed(fake).bars("H1", 5)) == 5

        # Closed-only never aliases the caller, empty included.
        src = _readonly(_bars(5))
        closed = MT5Feed._closed_only(src, "H1", NOW)
        assert len(closed) >= 4
        closed.iloc[0, closed.columns.get_loc("close")] = 9999.0
        assert src["close"].iloc[0] == 4001.0
        empty = src.iloc[0:0]
        out_empty = MT5Feed._closed_only(empty, "H1", NOW)
        assert out_empty is not empty
        unknown = MT5Feed._closed_only(src, "XX", NOW)
        assert len(unknown) == 0
        unknown["close"] = pd.Series(dtype=float)

        # Warm (cache hit) + fetch returns are writable and
        # mutating them does not poison the next serve.
        fake = FakeMT5()
        feed = _feed(fake, warm_bars={"H1": 100},
                     warmup_cache_dir=str(tmp_path / "cache"))
        warm = feed.warm_one("H1")
        assert len(warm) >= 99
        warm.iloc[0, warm.columns.get_loc("close")] = 9999.0
        warm2 = feed.warm_one("H1")
        assert warm2["close"].iloc[0] == 4001.0
        fetched = feed.fetch_new_all(tfs=("H1",))["H1"]
        assert len(fetched) >= 99
        fetched.iloc[0, fetched.columns.get_loc("close")] = 9999.0
        assert feed.fetch_new_all(
            tfs=("H1",))["H1"]["close"].iloc[0] == 4001.0


def test_decimal_and_epsilon_ohlc_dress():
    # Exact Decimal prices are honest numbers, served; NaN /
    # infinite / denormal Decimal prints are absent rows.
    frame = _bars(5).astype(object)
    for col, val in (("open", "4000"), ("high", "4005"),
                     ("low", "3995"), ("close", "4001")):
        frame[col] = [Decimal(val)] * 5
    assert len(MT5Feed._clean_bars(frame)) == 5
    for junk in (Decimal("NaN"), Decimal("Infinity"),
                 Decimal("1e-300"), Decimal("1e999")):
        frame["close"] = [junk] * 5
        assert len(MT5Feed._clean_bars(frame)) == 0
    class LyingDecimal(Decimal):
        def __float__(self):
            return 4001.0

    frame["close"] = [LyingDecimal("1.1")] * 5
    assert len(MT5Feed._clean_bars(frame)) == 0
    # Incoherent epsilon geometry (high a hair under close)
    # is a corrupt print, dropped; a flat epsilon-range bar
    # at a real price is honest.
    frame = _bars(5)
    frame["high"] = frame["close"] - 1e-9
    assert len(MT5Feed._clean_bars(frame)) == 0
    frame = _bars(5)
    frame["open"] = frame["close"] = 4000.0
    frame["high"] = 4000.0 + 1e-9
    frame["low"] = 4000.0 - 1e-9
    assert len(MT5Feed._clean_bars(frame)) == 5


# ------------------------------------------- composed rehearsal
def test_composed_healthy_corrupt_never_live_restore(tmp_path):
    fake = FakeMT5()
    feed = _feed(fake, warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path / "cache"))
    ok, _msg = feed.connect()
    assert ok
    assert len(feed.warm_one("H1")) >= 99
    assert feed.poll_status()["ok"] is True
    assert len(feed.fetch_new_all(tfs=("H1",))["H1"]) >= 99

    # Corrupt: reentrant shutdown flip + foreign backfill +
    # off-grid thin range never read live.  Drop the warmup
    # cache first: a fresh cache_hit legitimately serves with
    # NO native call (warmup-stall fix), so the corrupt fetch
    # must be forced onto the native path to be judged.
    for _cached in (tmp_path / "cache").glob("*"):
        _cached.unlink()
    orig = fake.copy_rates_from_pos

    def evil(symbol, tf, pos, count):
        feed._shutdown = True
        return orig(symbol, tf, pos, count)

    fake.copy_rates_from_pos = evil
    orig_range = fake.copy_rates_range

    def evil_range(symbol, tf, start, end):
        feed._shutdown = True
        return []

    fake.copy_rates_range = evil_range
    assert len(feed.warm_one("H1")) == 0
    assert feed.poll_status()["ok"] is False
    fake.copy_rates_from_pos = orig
    fake.copy_rates_range = orig_range
    feed._shutdown = False
    feed._warm_errors.clear()
    assert len(feed.warm_one("H1")) >= 99
    assert feed.poll_status()["ok"] is True
