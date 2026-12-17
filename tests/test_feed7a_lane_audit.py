"""Feed round7 slice A audit: MT5 feed only (feed/mt5.py).

New shapes on base e2f5c85 (feed2-6r already fixed): flipping
identity properties read more than once (tick symbol /
symbol_info name validated on one read, foreign on the next);
a broker callback mutating shutdown/symbol reentrantly
mid-tick still served live; raising cfg descriptors and
containers dying mid-iteration (tfs generator, cursor dict,
warm_bars dict, environ) crashed raw; a 5000-digit env login
ValueError'd in int(); duplicate position tickets, denormal
entry/level prices and future open_time served; incoherent /
1e308 account money and zero margin for absurd volume/price
served; a non-half-hour UTC offset (mutated or configured)
stamped ticks 15min off; the pump delivered a reused dict
object the feed later mutated in place (aliasing); connect
succeeded on a foreign/invisible symbol_info claim; a cache
dir under a symlinked parent was written through, duplicate
JSON keys in offset state last-won, and offset provenance
absent identity beat a measured identity.  Corrupt inputs
must never read healthy/live; honest paths stay green.
"""
from __future__ import annotations

import json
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
    mt5_login_from_env,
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
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1

    def __init__(self):
        self.rates = _rates(120)
        self.range_rates = []
        self.ticks = []
        self.positions = []
        self.tick = NS(bid=4000.0, ask=4000.3, time=TS,
                       time_msc=TS * 1000, volume=1,
                       volume_real=0)
        self.info = NS(point=0.01, digits=2, trade_mode=4,
                       visible=True, select=True, name="XAUUSD")
        self.acct = NS(login=123, server="S", balance=1000.0,
                       equity=1000.0, margin=0.0,
                       margin_free=1000.0, currency="USD",
                       leverage=100, trade_mode=0)
        self.margin = 12.5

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

    def copy_ticks_range(self, symbol, start, end, flags):
        return self.ticks

    def positions_get(self, symbol=None):
        return self.positions

    def order_calc_margin(self, order_type, symbol, vol, px):
        return self.margin

    def last_error(self):
        return (0, "ok")


def _rates(n=5, *, period=3600, price=4000.0):
    last = TS // period * period - period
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


def _bars(n=5):
    idx = pd.date_range(
        pd.Timestamp.now(tz="UTC").floor("h")
        - pd.Timedelta(hours=n), periods=n, freq="1h", tz="UTC")
    return pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0, "real_volume": 0,
         "spread": 24}, index=idx)


# ------------------------------------------- flipping identity reads
def test_flipping_identity_property_read_once():
    class FlipTick:
        def __init__(self):
            self.n = 0
            self.bid, self.ask = 4000.0, 4000.3
            self.time, self.time_msc = TS, TS * 1000
            self.volume = self.volume_real = 1

        @property
        def symbol(self):
            self.n += 1
            return "XAUUSD" if self.n == 1 else "EURUSD"

    fake = FakeMT5()
    fake.tick = FlipTick()
    # One read, one verdict: the validated value is the value
    # used; a later flip cannot relabel the served print.
    tick = _feed(fake).tick()
    assert tick is not None and tick["symbol"] == "XAUUSD"
    assert fake.tick.n == 1

    class FlipInfo:
        def __init__(self):
            self.n = 0
            self.trade_mode, self.visible = 4, True
            self.select, self.point, self.digits = True, 0.01, 2

        @property
        def name(self):
            self.n += 1
            return "XAUUSD" if self.n == 1 else "EURUSD"

    fake = FakeMT5()
    fake.info = FlipInfo()
    assert _feed(fake).market_open()[0] is True
    assert fake.info.n == 1
    fake.info = FlipInfo()
    assert _feed(fake).symbol_point_digits("XAUUSD") == (0.01, 2)
    assert fake.info.n == 1


def test_reentrant_broker_mutation_never_serves_live():
    fake = FakeMT5()
    feed = _feed(fake)
    orig = fake.symbol_info_tick

    def evil(symbol):
        feed._shutdown = True
        feed.cfg.symbol = "EURUSD"
        return orig(symbol)

    fake.symbol_info_tick = evil
    assert feed.tick() is None
    assert feed.poll_status()["ok"] is False
    # Restore recovers.
    fake.symbol_info_tick = orig
    feed._shutdown = False
    feed.cfg.symbol = "XAUUSD"
    assert feed.tick()["bid"] == 4000.0


# -------------------------------------- raising / dying containers
def test_raising_cfg_and_dying_containers_fail_closed():
    feed = _feed()

    class EvilCfg:
        symbol_explicit = False

        @property
        def symbol(self):
            raise RuntimeError("boom")

    feed.cfg = EvilCfg()
    assert feed.tick() is None
    assert feed.market_open()[0] is False
    assert feed.poll_status()["ok"] is False
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 5)

    def dying():
        yield "H1"
        raise RuntimeError("die mid-iteration")

    feed = _feed()
    assert feed.fetch_new_all(tfs=dying()) == {}
    assert feed.poll_status()["ok"] is False

    class DyingDict(dict):
        def get(self, key, default=None):
            raise RuntimeError("die get")

        def items(self):
            raise RuntimeError("die items")

    feed = _feed()
    assert feed.fetch_new_all(DyingDict(), tfs=("H1",)) == {}
    assert feed.poll_status()["ok"] is False
    assert mt5_login_from_env(DyingDict()) is None
    feed.cfg.warm_bars = DyingDict()
    assert len(feed.warm_one("H1")) >= 99  # defaults stand
    cfg = MT5FeedConfig(warm_bars=DyingDict())
    assert cfg.warm_bars["H1"] == 2000


def test_env_login_overflow_digits_absent():
    assert mt5_login_from_env(
        {"GS_MT5_LOGIN": "9" * 5000}) is None
    assert mt5_login_from_env({"GS_MT5_LOGIN": "12345"}) == 12345


# ------------------------------------------------------- positions
def test_positions_duplicate_ticket_and_degenerate_fields():
    row = NS(ticket=7, type=0, volume=0.1, price_open=4000.0,
             symbol="XAUUSD", sl=0, tp=0, magic=0, comment="",
             time=TS)
    fake = FakeMT5()
    fake.positions = [row, row]
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    # Denormal entry / level prices are corrupt rows, loud.
    for over in ({"price_open": 1e-300}, {"sl": 1e-300},
                 {"tp": 5e-324}):
        fake.positions = [NS(**{**vars(row), **over})]
        with pytest.raises(MT5Unavailable):
            _feed(fake).open_positions()
    # Future/ancient open_time is absent evidence, not a stamp.
    for stamp in (TS + 10 * 365 * 86400, 1,
                  datetime(2100, 1, 1, tzinfo=timezone.utc)):
        fake.positions = [NS(**{**vars(row), "time": stamp})]
        assert _feed(fake).open_positions()[0]["open_time"] is None
    fake.positions = [row]
    assert _feed(fake).open_positions()[0]["ticket"] == 7


# ------------------------------------------------- account / margin
def test_account_incoherent_and_margin_claims_refused():
    fake = FakeMT5()
    fake.acct = NS(login=123, server="S", balance=1.0,
                   equity=1e308, margin=0.0, margin_free=1e308,
                   currency="usd", leverage=100, trade_mode=0)
    with pytest.raises(MT5Unavailable):
        _feed(fake).account_state()
    fake.acct = NS(login=123, server="S", balance=1000.0,
                   equity=1000.0, margin=0.0, margin_free=99999.0,
                   currency="usd", leverage=100, trade_mode=0)
    with pytest.raises(MT5Unavailable):
        _feed(fake).account_state()
    fake.acct.margin_free = 1000.0
    assert _feed(fake).account_state()["currency"] == "USD"

    fake.margin = 0.0  # zero margin for a real order: no size
    assert _feed(fake).order_margin(
        volume=0.1, price=4000.0, direction=1) is None
    # Size8b: flat 12.5 at any volume refused at decision
    # stage; honest scaling calc (400 at 0.1) stands.
    fake.margin = 12.5
    assert _feed(fake).order_margin(
        volume=1e308, price=4000.0, direction=1) is None
    assert _feed(fake).order_margin(
        volume=0.1, price=1e-300, direction=1) is None
    assert _feed(fake).order_margin(
        volume=0.1, price=4000.0, direction=1) is None
    fake.order_calc_margin = lambda ot, s, vol, px: 4000.0 * vol
    assert _feed(fake).order_margin(
        volume=0.1, price=4000.0, direction=1) == 400.0


# ------------------------------------------------------------ offset
def test_offset_off_half_hour_grid_never_stamps():
    fake = FakeMT5()
    feed = _feed(fake)
    feed._utc_offset_seconds = 10800.0 + 900.0
    feed._offset_source = "config"
    feed._offset_proven = True
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 5)
    # Configured quarter-hour offset falls back to calibrate.
    assert MT5FeedConfig(
        utc_offset_hours=3.25).utc_offset_hours is None
    assert MT5FeedConfig(
        utc_offset_hours=5.5).utc_offset_hours == 5.5
    feed._utc_offset_seconds = 10800.0
    assert feed.tick() is not None


# ------------------------------------------------------- pump alias
def test_pump_snapshot_not_aliased_to_feed_dict():
    class Stub:
        cfg = MT5FeedConfig()

        def __init__(self):
            self.d = {"bid": 4000.0, "ask": 4000.3,
                      "time": NOW, "symbol": "XAUUSD"}
            self.n = 0

        def tick(self):
            self.n += 1
            if self.n == 2:
                self.d.update(
                    bid=4001.0, ask=4001.3,
                    time=NOW + timedelta(seconds=1))
            return self.d if self.n <= 2 else None

    got = []
    TickPump(Stub(), interval=0,
             sleep=lambda s: None).run(got.append, max_ticks=2)
    assert [g["bid"] for g in got] == [4000.0, 4001.0]
    assert got[0] is not got[1]


# ------------------------------------------------------------ connect
def test_connect_foreign_or_invisible_symbol_info_refused():
    fake = FakeMT5()
    fake.info = NS(point=0.01, digits=2, trade_mode=4,
                   visible=True, select=True, name="EURUSD")
    ok, _msg = _feed(fake).connect()
    assert ok is False
    fake.info = NS(point=0.01, digits=2, trade_mode=4,
                   visible=False, select=True, name="XAUUSD")
    ok, _msg = _feed(fake).connect()
    assert ok is False
    fake.info = NS(point=0.01, digits=2, trade_mode=4,
                   visible=True, select=True, name="XAUUSD")
    ok, _msg = _feed(fake).connect()
    assert ok is True


# ------------------------------------------------------- cache paths
def test_cache_parent_symlink_never_written_through(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)
    feed = _feed(warmup_cache_dir=str(link / "sub"))
    feed._save_warmup_cache("H1", _bars())
    feed._offset_source = "tick"
    feed._offset_proven = True
    feed._utc_offset_seconds = 10800.0
    feed._persist_offset()
    assert os.listdir(target) == []
    assert feed._load_warmup_cache("H1") is None
    assert feed._load_persisted_offset() is False


def test_cache_hardlink_write_through_scratch_only(tmp_path):
    # Scratch-only destructive probe: hardlinked cache files
    # are replaced, never written through to the victim inode.
    cache = tmp_path / "cache"
    cache.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    os.link(victim, cache / "XAUUSD_H1.csv")
    os.link(victim, cache / "XAUUSD_H1.json")
    os.link(victim, cache / "mt5_utc_offset.json")
    feed = _feed(warmup_cache_dir=str(cache))
    feed._save_warmup_cache("H1", _bars())
    feed._offset_source = "tick"
    feed._offset_proven = True
    feed._utc_offset_seconds = 10800.0
    feed._persist_offset()
    assert victim.read_text(encoding="utf-8") == "keep me"


def test_offset_state_duplicate_keys_and_absent_identity(tmp_path):
    path = tmp_path / "mt5_utc_offset.json"
    path.write_text(
        '{"symbol": "EURUSD", "symbol": "XAUUSD",'
        ' "server": "S", "login": 123,'
        f' "offset_seconds": 10800, "saved_at": {time.time()}}}',
        encoding="utf-8")
    feed = _feed(warmup_cache_dir=str(tmp_path))
    assert feed._load_persisted_offset() is False
    # Absent claimed identity cannot beat a measured identity.
    path.write_text(json.dumps(
        {"symbol": "XAUUSD", "offset_seconds": 10800,
         "saved_at": time.time()}), encoding="utf-8")
    feed._measured_login = 999
    feed._measured_server = "Other"
    assert feed._load_persisted_offset() is False
    # Matching provenance still loads.
    path.write_text(json.dumps(
        {"symbol": "XAUUSD", "server": "Other", "login": 999,
         "offset_seconds": 10800, "saved_at": time.time()}),
        encoding="utf-8")
    assert feed._load_persisted_offset() is True


def test_masked_containers_refused():
    import numpy as np

    fake = FakeMT5()
    dtype = [("time", "i8"), ("open", "f8"), ("high", "f8"),
             ("low", "f8"), ("close", "f8"),
             ("tick_volume", "i8"), ("real_volume", "i8"),
             ("spread", "i8")]
    fake.rates = np.ma.array(
        [(TS // 3600 * 3600 - 3600, 4000, 4005, 3995, 4001,
          10, 0, 24)], dtype=dtype)
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 1)
    fake.positions = np.ma.array([1, 2])
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()


# ------------------------------------------------- composed rehearsal
def test_composed_healthy_then_corrupt_never_live(tmp_path):
    fake = FakeMT5()
    feed = _feed(fake, warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path / "cache"))
    ok, _msg = feed.connect()
    assert ok
    frame = feed.warm_one("H1")
    assert len(frame) >= 99
    assert feed.poll_status()["ok"] is True
    got = []
    TickPump(feed, interval=0,
             sleep=lambda s: None).run(got.append, max_ticks=1)
    assert got[0]["bid"] == 4000.0

    # Corrupt: flipping foreign tick + duplicate tickets +
    # off-grid offset never read live; restore recovers.
    fake.positions = [NS(ticket=7, type=0, volume=0.1,
                         price_open=4000.0, symbol="XAUUSD",
                         sl=0, tp=0, magic=0, comment="",
                         time=TS)] * 2
    with pytest.raises(MT5Unavailable):
        feed.open_positions()
    feed._utc_offset_seconds = 900.0
    assert feed.tick() is None
    feed._utc_offset_seconds = 0.0
    fake.positions = []
    assert feed.tick()["bid"] == 4000.0
    assert feed.poll_status()["ok"] is True
