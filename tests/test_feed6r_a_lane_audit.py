"""Feed round6 slice A audit: MT5 feed only (feed/mt5.py).

New shapes on base e0aa386 (feed2-5 + feed6b already fixed):
a lying str subclass (__ne__ always False) passed every
foreign-identity check (tick / symbol_info / rates+ticks symbol
columns / scoped positions); a lying dict (get() lies, []
carries junk) and a lying datetime (timestamp() lies) passed
the deliverable-tick floor; one frozen jump print re-polled
three times confirmed its own jump cluster in the pump (and
same-stamp copies did in clean bars / ticks_range), a
provisional head poison exported from ticks_range, an
ask-divergent same-stamp tick and a time_msc-divergent row
exported, and a wick-divergent duplicate bar kept its wick;
a foreign-scale head spliced to a gold tail warmed past the
latest-close-only scale check and one jump tick poisoned the
scale reference mid; a mutated cfg.symbol (non-explicit
foreign, or symbol_explicit mutated to the truthy string
"false") became the gold feed without connect; a mutated
UTC offset (NaN/huge) crashed tick()/bars() raw; junk
visible/select values ("false"/0.0/lying-int 0) read
market-open; a symlinked warmup-cache dir was written
through (cache + offset state); GS_MT5_LOGIN accepted
underscore/unicode-digit/plus forms naming a different
account; lying list subclasses bypassed the broker-row
over-return bounds; a 6-day interior hole in an H1 series
read healthy.  Corrupt inputs must never read healthy/live;
the honest warm -> candidate-ready path stays green.
"""
from __future__ import annotations

import os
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
    mt5_login_from_env,
)

NOW = pd.Timestamp.now(tz="UTC").floor("h")
TS = int(time.time())


class LyingStr(str):
    """Underlying value is foreign; equality always claims a
    match and inequality always denies one."""

    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False

    def __hash__(self):
        return hash(str(self))


class LyingInt(int):
    def __eq__(self, other):
        return True

    def __hash__(self):
        return hash(int(self))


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
        self.rates = []
        self.range_rates = []
        self.ticks = []
        self.positions = []
        self.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                       time_msc=TS * 1000, volume=1,
                       volume_real=0)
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

    def copy_ticks_range(self, symbol, start, end, flags):
        return self.ticks

    def positions_get(self, symbol=None):
        return self.positions

    def last_error(self):
        return (0, "ok")


def _feed(fake=None, **cfg_kw):
    cfg_kw.setdefault("max_fetch_retries", 1)
    cfg_kw.setdefault("max_connect_attempts", 1)
    return MT5Feed(MT5FeedConfig(**cfg_kw),
                   mt5_module=fake or FakeMT5())


def _rates(n=10, *, period=3600, price=4000.0, span=5.0):
    last = TS // period * period - period
    return [{"time": last - (n - 1 - i) * period,
             "open": price, "high": price + span,
             "low": price - span, "close": price + span / 5,
             "tick_volume": 10, "real_volume": 0, "spread": 24}
            for i in range(n)]


def _bars(prices, start=None, step="1h"):
    start = start or (NOW - pd.Timedelta(hours=len(prices)))
    idx = pd.date_range(start, periods=len(prices), freq=step,
                        tz="UTC")
    return pd.DataFrame(
        {"open": prices, "high": [p * 1.001 for p in prices],
         "low": [p * 0.999 for p in prices], "close": prices,
         "volume": [10.0] * len(prices),
         "real_volume": [0] * len(prices),
         "spread": [24] * len(prices)}, index=idx)


# ------------------------------------------------- lying identity
def test_lying_str_foreign_identity_refused_everywhere():
    fake = FakeMT5()
    feed = _feed(fake)
    fake.tick = NS(bid=1.08, ask=1.0803, time=TS,
                   time_msc=TS * 1000, volume=1, volume_real=0,
                   symbol=LyingStr("EURUSD"))
    assert feed.tick() is None
    fake.info = NS(point=0.01, digits=2, trade_mode=4,
                   visible=True, select=True,
                   name=LyingStr("EURUSD"))
    assert feed.market_open()[0] is False
    with pytest.raises(MT5Unavailable):
        feed.symbol_point_digits("XAUUSD")
    assert not _valid_tick(
        {"bid": 4000.0, "ask": 4000.3,
         "time": datetime.now(timezone.utc),
         "symbol": LyingStr("EURUSD")},
        expected_symbol="XAUUSD")
    # Symbol columns: pandas object comparison honoured the lie.
    fake.rates = [{**row, "symbol": LyingStr("EURUSD")}
                  for row in _rates(5)]
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 5)
    end = datetime.now(timezone.utc)
    fake.ticks = [{"time": TS - 10 + i, "bid": 4000.0,
                   "ask": 4000.3, "volume": 1,
                   "symbol": LyingStr("EURUSD")}
                  for i in range(3)]
    with pytest.raises(MT5Unavailable):
        feed.ticks_range(end - timedelta(hours=1), end)
    fake.positions = [NS(ticket=1, type=0, volume=0.1,
                         price_open=1.08,
                         symbol=LyingStr("EURUSD"), sl=0, tp=0,
                         magic=0, comment="", time=TS)]
    with pytest.raises(MT5Unavailable):
        feed.open_positions("XAUUSD")
    # Honest identity still serves.
    fake.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                   time_msc=TS * 1000, volume=1, volume_real=0,
                   symbol="XAUUSD")
    assert feed.tick()["bid"] == 4000.0


def test_lying_dict_and_datetime_tick_absent():
    class LyingDict(dict):
        def get(self, key, default=None):
            good = {"bid": 4000.0, "ask": 4000.3,
                    "time": datetime.now(timezone.utc)}
            return good.get(key, super().get(key, default))

    junk = LyingDict(bid=1.0, ask=1.1,
                     time=datetime(2001, 1, 1,
                                   tzinfo=timezone.utc),
                     symbol="XAUUSD")
    assert not _valid_tick(junk, expected_symbol="XAUUSD")

    class LyingDT(datetime):
        def timestamp(self):
            return time.time()

    ancient = {"bid": 4000.0, "ask": 4000.3,
               "time": LyingDT(2001, 1, 1, tzinfo=timezone.utc),
               "symbol": "XAUUSD"}
    assert not _valid_tick(ancient, expected_symbol="XAUUSD")

    # The pump delivers a plain snapshot of the underlying
    # values, never the lying container itself.
    class Stub:
        cfg = MT5FeedConfig()

        def __init__(self, ticks):
            self.ticks = list(ticks)

        def tick(self):
            return self.ticks.pop(0) if self.ticks else None

    good = LyingDict(bid=4000.0, ask=4000.3,
                     time=datetime.now(timezone.utc),
                     symbol="XAUUSD")
    got = []
    pump = TickPump(Stub([good]), interval=0,
                    sleep=lambda s: None)
    assert pump.run(got.append, max_ticks=1) == 1
    assert type(got[0]) is dict and got[0]["bid"] == 4000.0


# ------------------------------------------- jump-cluster confirms
def _tk(bid, offset_s):
    return {"bid": bid, "ask": bid + 0.3,
            "time": datetime.now(timezone.utc)
            + timedelta(seconds=offset_s),
            "symbol": "XAUUSD"}


def test_pump_frozen_jump_print_never_confirms_itself():
    class Stub:
        cfg = MT5FeedConfig()

        def __init__(self, ticks):
            self.ticks = list(ticks)

        def tick(self):
            return self.ticks.pop(0) if self.ticks else None

    got = []
    pump = TickPump(
        Stub([_tk(4000.0, -30)] + [_tk(4600.0, -29)] * 6),
        interval=0, sleep=lambda s: None)
    pump.run(got.append, max_ticks=10)
    assert [g["bid"] for g in got] == [4000.0]
    # A sustained advancing cluster still re-anchors.
    got = []
    pump = TickPump(
        Stub([_tk(4000.0, -30), _tk(4600.0, -29),
              _tk(4610.0, -28), _tk(4620.0, -27)]),
        interval=0, sleep=lambda s: None)
    pump.run(got.append, max_ticks=10)
    assert [g["bid"] for g in got] == [4000.0, 4620.0]


def test_clean_and_ticks_same_stamp_jump_copies_absent():
    df = _bars([4000.0] * 6)
    jump = df.iloc[[2]].copy()
    jump.index = [df.index[2] + pd.Timedelta(minutes=30)]
    jump[["open", "high", "low", "close"]] = [7000, 7001, 6999,
                                              7000]
    clean = MT5Feed._clean_bars(
        pd.concat([df] + [jump] * 3).sort_index(kind="mergesort"))
    assert 7000.0 not in clean["close"].tolist()
    assert len(clean) == 6
    # Wick-divergent duplicate: same close, poison high — the
    # stamp is absent whole, whichever print arrives last.
    dup = df.iloc[[3]].copy()
    dup[["open", "high", "low", "close"]] = [4000, 5900, 3999,
                                             4000]
    clean = MT5Feed._clean_bars(
        pd.concat([df, dup]).sort_index(kind="mergesort"))
    assert clean["high"].max() < 4100.0
    assert df.index[3] not in clean.index

    fake = FakeMT5()
    feed = _feed(fake)
    end = datetime.now(timezone.utc)
    ts = TS - 100
    # Same-stamp jump copies (volume-varied past exact dedupe).
    fake.ticks = [{"time": ts, "bid": 4000.0, "ask": 4000.3,
                   "volume": 1}] + [
        {"time": ts + 1, "bid": 4600.0, "ask": 4600.3,
         "volume": v} for v in (1, 2, 3)] + [
        {"time": ts + 2, "bid": 4000.0, "ask": 4000.3,
         "volume": 1}]
    out = feed.ticks_range(end - timedelta(hours=1), end)
    assert out["bid"].tolist() == [4000.0, 4000.0]
    # Provisional head poison ahead of a sustained level.
    fake.ticks = [{"time": ts + i, "bid": b, "ask": b + 0.3,
                   "volume": 1}
                  for i, b in enumerate(
                      [4600.0] + [4000.0] * 5)]
    out = feed.ticks_range(end - timedelta(hours=1), end)
    assert out["bid"].tolist() == [4000.0] * 5
    # Ask-divergent print inside one stamp: stamp absent.
    fake.ticks = [
        {"time": ts, "bid": 4000.0, "ask": 4000.3, "volume": 1},
        {"time": ts, "bid": 4000.0, "ask": 4200.0, "volume": 2},
        {"time": ts + 1, "bid": 4000.0, "ask": 4000.3,
         "volume": 1}]
    out = feed.ticks_range(end - timedelta(hours=1), end)
    assert out["ask"].tolist() == [4000.3]
    # time_msc-divergent row is not one coherent print.
    fake.ticks = [
        {"time": ts, "time_msc": (ts - 86400) * 1000,
         "bid": 4000.0, "ask": 4000.3, "volume": 1},
        {"time": ts + 1, "time_msc": (ts + 1) * 1000,
         "bid": 4000.0, "ask": 4000.3, "volume": 1}]
    out = feed.ticks_range(end - timedelta(hours=1), end)
    assert len(out) == 1


# ------------------------------------------------ scale reference
def test_scale_splice_and_jump_tick_mid_poison():
    feed = _feed()
    feed._last_tick_mid = 4000.0
    splice = MT5Feed._clean_bars(
        _bars([1.08] * 20 + [4000.0] * 5))
    assert feed._scale_error(splice) is not None
    assert feed._scale_error(_bars([4000.0] * 10)) is None

    fake = FakeMT5()
    feed = _feed(fake)
    assert feed.tick()["bid"] == 4000.0
    assert feed._last_tick_mid == pytest.approx(4000.15)
    # One jump print (and its frozen re-polls) must not move
    # the scale reference honest bars are judged against.
    fake.tick = NS(bid=40000.0, ask=40000.3, time=TS + 1,
                   time_msc=(TS + 1) * 1000, volume=1,
                   volume_real=0)
    for _ in range(4):
        feed.tick()
    assert feed._last_tick_mid == pytest.approx(4000.15)
    assert feed._scale_error(_bars([4000.0] * 10)) is None
    # Distinct advancing prints at the new level re-anchor.
    for i in range(2, 5):
        fake.tick = NS(bid=40000.0 + i, ask=40000.3 + i,
                       time=TS + i, time_msc=(TS + i) * 1000,
                       volume=1, volume_real=0)
        feed.tick()
    assert feed._last_tick_mid > 39000.0


# ---------------------------------------------- mutated config/state
def test_mutated_symbol_never_becomes_gold_feed():
    fake = FakeMT5()
    fake.rates = _rates(5, price=1.08, span=0.001)
    feed = _feed(fake)
    feed.cfg.symbol = "EURUSD"  # non-explicit foreign mutation
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 5)
    assert feed.market_open()[0] is False
    assert feed.poll_status()["ok"] is False
    # The truthy string "false" is not an explicit override.
    feed.cfg.symbol_explicit = "false"
    assert feed.tick() is None
    # A genuinely explicit foreign symbol still serves (owner
    # override), and gold serves as before.
    feed.cfg.symbol_explicit = True
    fake.tick = NS(bid=1.08, ask=1.0803, time=TS,
                   time_msc=TS * 1000, volume=1, volume_real=0)
    assert feed.tick()["symbol"] == "EURUSD"
    feed2 = _feed(FakeMT5())
    assert feed2.tick()["symbol"] == "XAUUSD"


def test_mutated_offset_fails_closed_not_raw_crash():
    for offset in (float("nan"), float("inf"), 1e18, -1e18,
                   "10800"):
        fake = FakeMT5()
        fake.rates = _rates(5)
        feed = _feed(fake)
        feed._utc_offset_seconds = offset
        feed._offset_source = "config"
        feed._offset_proven = True
        assert feed.tick() is None
        with pytest.raises(MT5Unavailable):
            feed.bars("H1", 5)
        end = datetime.now(timezone.utc)
        with pytest.raises(MT5Unavailable):
            feed.ticks_range(end - timedelta(hours=1), end)


def test_market_open_junk_visible_select_closed():
    for over in ({"visible": "false"}, {"visible": 0.0},
                 {"select": "0"}, {"visible": LyingInt(0)},
                 {"visible": 2}):
        fake = FakeMT5()
        for key, val in over.items():
            setattr(fake.info, key, val)
        assert _feed(fake).market_open()[0] is False, over
    fake = FakeMT5()
    fake.info.visible = LyingInt(1)  # underlying selected
    assert _feed(fake).market_open()[0] is True


def test_cache_dir_symlink_never_written_through(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "cachelink"
    link.symlink_to(target, target_is_directory=True)
    feed = _feed(warmup_cache_dir=str(link))
    frame = _bars([4000.0] * 5)
    feed._save_warmup_cache("H1", frame)
    feed._offset_source = "tick"
    feed._offset_proven = True
    feed._utc_offset_seconds = 10800.0
    feed._persist_offset()
    assert os.listdir(target) == []
    assert feed._load_warmup_cache("H1") is None
    assert feed._load_persisted_offset() is False
    # An honest cache dir still saves.
    honest = tmp_path / "cache"
    feed2 = _feed(warmup_cache_dir=str(honest))
    feed2._save_warmup_cache("H1", frame)
    assert sorted(os.listdir(honest)) == [
        "XAUUSD_H1.csv", "XAUUSD_H1.json"]


def test_env_login_ascii_digits_only():
    assert mt5_login_from_env({"GS_MT5_LOGIN": "12345"}) == 12345
    assert mt5_login_from_env({"GS_MT5_LOGIN": " 12345 "}) == 12345
    for junk in ("1_000", "١٢٣", "+123", "12.0", "0x10"):
        assert mt5_login_from_env(
            {"GS_MT5_LOGIN": junk}) is None, junk


def test_lying_list_broker_rows_refused():
    class LyingList(list):
        def __len__(self):
            return 1

    fake = FakeMT5()
    fake.rates = LyingList(_rates(50))
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)
    fake.positions = LyingList([])
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    fake2 = FakeMT5()
    fake2.symbols_get = lambda: LyingList([NS(name="XAUUSD")])
    fake2.symbol_select = lambda s, f: False
    ok, _msg = _feed(fake2).connect()
    assert ok is False


def test_lying_dataframe_clean_absent():
    class LyingDF(pd.DataFrame):
        @property
        def _constructor(self):
            return LyingDF

        def __getitem__(self, key):
            if key == "close":
                return pd.Series([4000.0] * len(self),
                                 index=self.index)
            return super().__getitem__(key)

    df = LyingDF(_bars([4600.0] * 6))
    clean = MT5Feed._clean_bars(df)
    assert 7000.0 not in clean["close"].tolist()


def test_interior_hole_six_days_not_healthy():
    feed = _feed()
    head = _bars([4000.0] * 100,
                 NOW - pd.Timedelta(hours=100, days=6)
                 - pd.Timedelta(hours=99))
    tail = _bars([4000.0] * 100,
                 NOW - pd.Timedelta(hours=100))
    frame = pd.concat([head, tail])
    assert feed._frame_shape_error(
        "H1", frame, datetime.now(timezone.utc)) is not None
    # A long-weekend hole stays honest.
    head = _bars([4000.0] * 100,
                 NOW - pd.Timedelta(hours=100, days=4)
                 - pd.Timedelta(hours=99))
    frame = pd.concat([head, tail])
    assert feed._frame_shape_error(
        "H1", frame, datetime.now(timezone.utc)) is None


# ------------------------------------------------ composed rehearsal
def test_composed_healthy_warm_then_corrupt_never_live(tmp_path):
    fake = FakeMT5()
    fake.rates = _rates(120)
    feed = _feed(fake, warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path / "cache"))
    ok, _msg = feed.connect()
    assert ok
    frame = feed.warm_one("H1")
    assert len(frame) >= 99
    assert feed.poll_status()["ok"] is True
    assert feed.tick()["bid"] == 4000.0

    # Corrupt inputs never read live/healthy.
    fake.tick = NS(bid=1.08, ask=1.0803, time=int(time.time()),
                   time_msc=int(time.time()) * 1000, volume=1,
                   volume_real=0, symbol=LyingStr("EURUSD"))
    assert feed.tick() is None
    fake.tick = NS(bid=40000.0, ask=40000.3,
                   time=int(time.time()),
                   time_msc=int(time.time()) * 1000, volume=1,
                   volume_real=0)
    feed.tick()
    assert feed._scale_error(frame) is None
    feed.cfg.symbol = "EURUSD"
    assert feed.tick() is None
    assert feed.poll_status()["ok"] is False
    feed.cfg.symbol = "XAUUSD"
    assert feed.poll_status()["ok"] is True
