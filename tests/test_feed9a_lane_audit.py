"""Feed round9 slice A audit: MT5 feed (goldenswing/feed/mt5.py).

New shapes past feed2-8a: respelled/leet/Greek/slots twins beside
canonical tick/symbol/account/position fields (only account vars()
with a Cyrillic-only map was checked); a Fraction subclass lying
through __float__ minting a gold bid over a stored 1; divergent
duplicate / respelled DataFrame columns first-wins in bars, ticks
and _clean_bars; epsilon (nextafter) spread serving as zero
friction; shutdown/identity-switch claimed state still serving
available/account/positions/point; TOCTOU flips during
ticks_range/order_margin/poll terminal_info/connect identity;
secret-shaped broker errors and hostile reprs leaking into
connect messages, logs and the config repr; time-only cursor /
closed_bar_close strings guessing today's date; a pump delivering
a foreign series after cfg.symbol mutation.  Plus the owner
Copy-on-Write shape and live fixtures (killzone SHORT
3719.9/3730.6/3696.2, comment GS_bpr_hier_m1_20_8b598a).
Corrupt inputs fail closed named; the honest path still flows.
"""
from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timedelta, timezone
from fractions import Fraction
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

TS = int(time.time())
NOW = datetime.now(timezone.utc)
SECRET = "hunter2secret"
TOKEN = "ghp_" + "A" * 36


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
        last = TS // 3600 * 3600 - 3600
        self.rates = [
            {"time": last - (119 - i) * 3600, "open": 4000.0,
             "high": 4005.0, "low": 3995.0, "close": 4001.0,
             "tick_volume": 10, "real_volume": 0, "spread": 24}
            for i in range(120)]
        self.ticks = [
            {"time": TS - 60 + i, "bid": 4000.0, "ask": 4000.3,
             "volume": 1, "flags": 6} for i in range(3)]
        self.tick = NS(bid=3719.9, ask=3720.1, time=TS,
                       time_msc=TS * 1000, volume=1,
                       volume_real=0, symbol="XAUUSD")
        self.info = NS(point=0.01, digits=2, trade_mode=4,
                       visible=True, select=True, name="XAUUSD",
                       trade_contract_size=100.0,
                       margin_initial=0.0)
        self.acct = NS(login=123, server="S", balance=1000.0,
                       equity=1000.0, margin=0.0,
                       margin_free=1000.0, currency="USD",
                       leverage=100, trade_mode=0)
        self.positions = [NS(
            ticket=7, type=1, volume=0.01, price_open=3719.9,
            sl=3730.6, tp=3696.2, symbol="XAUUSD", magic=1,
            comment="GS_bpr_hier_m1_20_8b598a", time=TS - 60)]

    def initialize(self, **kw):
        return True

    def shutdown(self):
        pass

    def terminal_info(self):
        return NS(connected=True, server="S", path="/p",
                  data_path="/d", build=1)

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
        return self.rates

    def copy_ticks_range(self, symbol, start, end, flags):
        return self.ticks

    def positions_get(self, symbol=None):
        return self.positions

    def order_calc_margin(self, kind, symbol, volume, price):
        return volume * 100.0 * price / 100.0

    def last_error(self):
        return (0, "ok")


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


# ------------------------------------------- respelled twin fields
def test_respelled_twins_never_serve_tick_symbol_account_position():
    # Tick: Bid/Symbol twins beside canonical bid/symbol.
    fake = FakeMT5()
    fake.tick.Bid = 1.0
    fake.tick.Symbol = "EURUSD"
    assert _feed(fake).tick() is None
    fake = FakeMT5()
    fake.tick.__dict__["bіd"] = 1.0  # Cyrillic і
    assert _feed(fake).tick() is None
    # Symbol info: tradeMode/Visible twins claim closed/hidden.
    fake = FakeMT5()
    fake.info.tradeMode = 0
    fake.info.Visible = False
    ok, _why = _feed(fake).market_open()
    assert ok is False
    fake = FakeMT5()
    fake.info.Point = 1.0
    with pytest.raises(MT5Unavailable):
        _feed(fake).symbol_point_digits("XAUUSD")
    # Account: leet/Greek twins past the Cyrillic-only map.
    for twin in ("bαlance", "ba1ance", "equ1ty", "marginFr33",
                 "trade_m0de", "l0gin", "leverag3", "curr3ncy",
                 "b4lance"):
        fake = FakeMT5()
        fake.acct.__dict__[twin] = 1
        with pytest.raises(MT5Unavailable):
            _feed(fake).account_state()

    # Account: __slots__ twin (invisible to vars()).
    class SlotAcct:
        __slots__ = ("Balance", "balance", "currency",
                     "equity", "leverage", "login", "margin",
                     "margin_free", "server", "trade_mode")

        def __init__(self):
            self.login = 123
            self.server = "S"
            self.balance = self.equity = 1000.0
            self.margin = 0.0
            self.margin_free = 1000.0
            self.currency = "USD"
            self.leverage = 100
            self.trade_mode = 0
            self.Balance = 1.0

    fake = FakeMT5()
    fake.acct = SlotAcct()
    with pytest.raises(MT5Unavailable):
        _feed(fake).account_state()
    # Position row: Sl twin + epsilon volume + hostile comment.
    fake = FakeMT5()
    fake.positions[0].Sl = 1.0
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    fake = FakeMT5()
    fake.positions[0].volume = 1e-12
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    fake = FakeMT5()
    fake.positions[0].comment = f"x\nFAKE LOG {TOKEN}"
    out = _feed(fake).open_positions()
    assert "\n" not in out[0]["comment"]
    assert TOKEN not in out[0]["comment"]
    # Dict tick twins (pump seam) + terminal Connected twin.
    assert _valid_tick(
        {"symbol": "XAUUSD", "Symbol": "EURUSD", "bid": 4000.0,
         "Bid": 1.0, "ask": 4000.3, "time": NOW},
        "XAUUSD") is False
    fake = FakeMT5()
    fake.terminal_info = lambda: NS(
        connected=True, Connected=False, server="S")
    assert _feed(fake).available() is False
    assert _feed(fake).poll_status()["ok"] is False
    # Honest shapes still serve.
    feed = _feed()
    assert feed.tick()["bid"] == 3719.9
    assert feed.market_open() == (True, "")
    assert feed.account_state()["trade_mode"] == 0
    assert feed.open_positions()[0]["sl"] == 3730.6


def test_fraction_lie_and_epsilon_spread_never_serve():
    class EvilFrac(Fraction):
        def __float__(self):
            return 4000.0

    fake = FakeMT5()
    fake.tick.bid = EvilFrac(1, 1)  # stored 1, claims 4000
    fake.tick.ask = 4000.3
    assert _feed(fake).tick() is None
    fake = FakeMT5()
    fake.positions[0].price_open = EvilFrac(1, 1000000)
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    # Honest exact Fraction at a real price still serves.
    fake = FakeMT5()
    fake.tick.bid = Fraction(37199, 10)
    fake.tick.ask = Fraction(37201, 10)
    assert _feed(fake).tick()["bid"] == pytest.approx(3719.9)
    # Epsilon spread: zero friction on an impossible quote.
    fake = FakeMT5()
    fake.tick.ask = math.nextafter(fake.tick.bid, 4000.0)
    assert _feed(fake).tick() is None
    assert _valid_tick(
        {"symbol": "XAUUSD", "bid": 3719.9,
         "ask": math.nextafter(3719.9, 4000.0), "time": NOW},
        "XAUUSD") is False
    fake = FakeMT5()
    fake.ticks = [{"time": TS - 60, "bid": 3719.9,
                   "ask": math.nextafter(3719.9, 4000.0),
                   "volume": 1, "flags": 6}]
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)


# -------------------------------------- duplicate/respelled columns
def test_divergent_duplicate_and_respelled_columns_refused():
    # Bars: divergent duplicate close / symbol, respelled Close.
    fake = FakeMT5()
    df = pd.DataFrame(fake.rates)
    fake.rates = pd.concat(
        [df, df[["close"]].assign(close=1.1)], axis=1)
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)
    fake = FakeMT5()
    df = pd.DataFrame(fake.rates)
    df["symbol"] = "XAUUSD"
    fake.rates = pd.concat(
        [df, pd.DataFrame({"symbol": ["EURUSD"] * len(df)})],
        axis=1)
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)
    fake = FakeMT5()
    fake.rates = [{**r, "Close": 1.1, "Symbol": "EURUSD"}
                  for r in fake.rates]
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)
    # Identical duplicate column stays the feed3 honest shape.
    fake = FakeMT5()
    df = pd.DataFrame(fake.rates)
    fake.rates = pd.concat([df, df[["close"]]], axis=1)
    assert len(_feed(fake).bars("H1", 5)) == 5
    # Ticks: divergent duplicate bid.
    fake = FakeMT5()
    df = pd.DataFrame(fake.ticks)
    fake.ticks = pd.concat(
        [df, df[["bid"]].assign(bid=1.1)], axis=1)
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)
    # _clean_bars: divergent duplicate is absent whole; the
    # caller's read-only-backed frame is byte-identical after.
    with pd.option_context("mode.copy_on_write", True):
        src = _bars()
        dup = pd.concat(
            [src, src[["close"]].assign(close=1.1)], axis=1)
        for col in dup.columns:
            dup[col].to_numpy(copy=False).setflags(write=False) \
                if hasattr(dup[col].to_numpy(copy=False),
                           "setflags") else None
        before = dup.copy(deep=True)
        assert len(MT5Feed._clean_bars(dup)) == 0
        pd.testing.assert_frame_equal(dup, before)
        respelled = _bars()
        respelled["Close"] = 1.1
        assert len(MT5Feed._clean_bars(respelled)) == 0
        assert len(MT5Feed._clean_bars(_bars())) == 5


# --------------------------------- shutdown / identity claimed state
def test_shutdown_and_identity_switch_never_serve_claimed_state():
    fake = FakeMT5()
    feed = _feed(fake, login=123, server="S")
    assert feed.connect()[0] is True
    assert feed.available() is True
    feed.shutdown()
    assert feed.available() is False
    with pytest.raises(MT5Unavailable):
        feed.account_state()
    with pytest.raises(MT5Unavailable):
        feed.open_positions()
    with pytest.raises(MT5Unavailable):
        feed.symbol_point_digits("XAUUSD")
    # Identity switch after a proven connect: another demo
    # account's money is not this feed's proven account.
    fake = FakeMT5()
    feed = _feed(fake, login=123, server="S")
    assert feed.connect()[0] is True
    fake.acct.login = 999
    with pytest.raises(MT5Unavailable):
        feed.account_state()
    fake.acct.login = 123
    fake.acct.server = "OtherBroker"
    with pytest.raises(MT5Unavailable):
        feed.account_state()
    fake.acct.server = "S"
    assert feed.account_state()["login"] == 123
    # No account at connect: login unproven, never "connected".
    fake = FakeMT5()
    fake.account_info = lambda: None
    ok, msg = _feed(fake).connect()
    assert ok is False and "account" in msg
    # trade_allowed=False (investor login): market gate closed.
    fake = FakeMT5()
    fake.acct.trade_allowed = False
    ok, why = _feed(fake).market_open()
    assert ok is False and "trade_allowed" in why
    fake = FakeMT5()
    fake.acct.trade_expert = "false"
    assert _feed(fake).market_open()[0] is False
    # Failed connect: tick/account do not serve claimed-live.
    fake = FakeMT5()
    fake.initialize = lambda **kw: False
    feed = _feed(fake)
    assert feed.connect()[0] is False
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable):
        feed.account_state()


# ------------------------------------------------------- TOCTOU flips
def test_toctou_flips_mid_read_never_serve():
    # ticks_range: shutdown flip inside copy_ticks_range.
    fake = FakeMT5()
    feed = _feed(fake)
    orig = fake.copy_ticks_range

    def evil_ticks(symbol, start, end, flags):
        feed._shutdown = True
        return orig(symbol, start, end, flags)

    fake.copy_ticks_range = evil_ticks
    with pytest.raises(MT5Unavailable):
        feed.ticks_range(NOW - timedelta(hours=1), NOW)
    # tick(): UTC-offset flip inside symbol_info_tick.
    fake = FakeMT5()
    feed = _feed(fake)

    def evil_tick(symbol):
        feed._utc_offset_seconds = 3600.0
        return NS(bid=4000.0, ask=4000.3, time=TS + 3600,
                  time_msc=(TS + 3600) * 1000, volume=1,
                  volume_real=0, symbol="XAUUSD")

    fake.symbol_info_tick = evil_tick
    assert feed.tick() is None
    # order_margin: shutdown flip inside the calc.
    fake = FakeMT5()
    feed = _feed(fake)
    orig_calc = fake.order_calc_margin

    def evil_calc(kind, symbol, volume, price):
        feed._shutdown = True
        return orig_calc(kind, symbol, volume, price)

    fake.order_calc_margin = evil_calc
    assert feed.order_margin(
        volume=0.01, price=3719.9, direction=-1) is None
    # poll_status: terminal_info fabricating fetch health.
    fake = FakeMT5()
    feed = _feed(fake)

    def evil_term():
        feed._tf_attempted = {"H1"}
        feed._tf_last_ok = {"H1": time.monotonic()}
        feed._tf_last_bar = {
            "H1": pd.Timestamp.now(tz="UTC")}
        return NS(connected=True, server="S")

    fake.terminal_info = evil_term
    assert feed.poll_status()["ok"] is False
    # connect: cfg identity flip inside account_info (the
    # configured login is rewritten to match the terminal).
    fake = FakeMT5()
    fake.acct.login = 999
    feed = _feed(fake, login=123, server="S")

    def evil_acct():
        feed.cfg.login = 999
        return fake.acct

    fake.account_info = evil_acct
    assert feed.connect()[0] is False
    # account_state: margin_free read flips REAL -> DEMO.
    class FlipAcct:
        def __init__(self):
            self.login = 123
            self.server = "S"
            self.balance = self.equity = 1000.0
            self.margin = 0.0
            self.currency = "USD"
            self.leverage = 100
            self.trade_mode = 2

        @property
        def margin_free(self):
            self.trade_mode = 0
            return 1000.0

    fake = FakeMT5()
    fake.acct = FlipAcct()
    # Snapshot-first: the REAL classification read before
    # the money fields stands; the flip never mints demo.
    assert _feed(fake).account_state()["trade_mode"] == 2
    # Honest reads still serve after every flip shape.
    feed = _feed()
    assert feed.tick() is not None
    assert feed.order_margin(
        volume=0.01, price=3719.9, direction=-1) is not None


# --------------------------------------------------- secret leakage
def test_secret_shapes_never_leak_into_errors_logs_or_repr(caplog):
    assert SECRET not in repr(MT5FeedConfig(password=SECRET))
    fake = FakeMT5()

    def boom(**kw):
        raise RuntimeError(
            f"auth failed password={SECRET} token={TOKEN}")

    fake.initialize = boom
    ok, msg = _feed(fake, login=123, password=SECRET,
                    server="S").connect()
    assert ok is False
    assert SECRET not in msg and TOKEN not in msg
    # Hostile repr: secret + newline + flood in a tick warn.
    class EvilRepr:
        def __repr__(self):
            return f"{TOKEN}\nFAKE LOG " + "x" * 100000

    fake = FakeMT5()
    fake.tick.bid = EvilRepr()
    with caplog.at_level(logging.WARNING,
                         logger="goldenswing.feed.mt5"):
        assert _feed(fake).tick() is None
    assert TOKEN not in caplog.text
    assert "\nFAKE LOG" not in caplog.text
    assert len(caplog.text) < 5000
    # Env login typo carrying a pasted secret is not echoed.
    with caplog.at_level(logging.WARNING,
                         logger="goldenswing.feed.mt5"):
        caplog.clear()
        assert mt5_login_from_env(
            {"GS_MT5_LOGIN": TOKEN}) is None
    assert TOKEN not in caplog.text
    # Pump unsound-tick report carries no extra-field secret.
    class GenericFeed:
        cfg = NS(symbol="XAUUSD", tick_interval=0)

        def tick(self):
            return {"symbol": "XAUUSD", "bid": "junk",
                    "ask": 4000.3, "time": NOW,
                    "note": TOKEN}

    errors = []
    pump = TickPump(GenericFeed(), interval=0,
                    sleep=lambda _s: None)
    pump.run(lambda _t: None, max_ticks=1,
             on_error=errors.append)
    assert errors and TOKEN not in str(errors[0])


# ------------------------------------------- date guessing / roster
def test_time_only_stamps_and_lying_containers_fail_closed():
    feed = _feed()
    out = feed.fetch_new_all({"H1": "00:00"}, tfs=("H1",))
    assert len(out["H1"]) == 0
    assert feed._cursor_errors.get("H1")
    with pytest.raises(ValueError):
        MT5Feed.closed_bar_close("H1", "00:00")
    # Full date-time strings still work.
    stamp = NOW.strftime("%Y-%m-%d %H:%M:%S")
    assert MT5Feed.closed_bar_close("H1", stamp) is not None

    class LyingDict(dict):
        def items(self):
            return [("H1", 5)]

    feed = _feed()
    feed.cfg.warm_bars = LyingDict(H1=120)
    from goldenswing.feed.mt5 import _warm_map
    assert _warm_map(feed.cfg) == {"H1": 120}
    # Pump: cfg mutated to a foreign non-explicit symbol must
    # not re-label that series as this feed's gold stream.
    class ForeignFeed:
        cfg = NS(symbol="EURUSD", tick_interval=0)

        def tick(self):
            return {"symbol": "EURUSD", "bid": 1.1,
                    "ask": 1.1002, "time": NOW}

    got = []
    pump = TickPump(ForeignFeed(), interval=0,
                    sleep=lambda _s: None)
    pump.run(got.append, max_ticks=1)
    assert got == []


# ------------------------------------------- composed rehearsal
def test_composed_owner_fixture_healthy_corrupt_restore(tmp_path):
    fake = FakeMT5()
    feed = _feed(fake, login=123, server="S",
                 warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path / "cache"))
    assert feed.connect()[0] is True
    assert len(feed.warm_one("H1")) >= 99
    tick = feed.tick()
    assert tick["bid"] == 3719.9 and tick["ask"] == 3720.1
    assert feed.market_open() == (True, "")
    assert feed.account_state()["trade_mode"] == 0
    pos = feed.open_positions()[0]
    assert (pos["entry_price"], pos["sl"], pos["tp"]) == \
        (3719.9, 3730.6, 3696.2)
    assert pos["comment"] == "GS_bpr_hier_m1_20_8b598a"
    assert feed.order_margin(
        volume=0.01, price=3719.9, direction=-1) is not None
    assert feed.poll_status()["ok"] is True

    # Corrupt: respelled twin + epsilon spread + identity
    # switch — no tick, no market-open, no account, not live.
    fake.tick.Bid = 1.0
    fake.tick.ask = math.nextafter(fake.tick.bid, 4000.0)
    fake.acct.login = 999
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable):
        feed.account_state()
    fake.acct.trade_allowed = False
    assert feed.market_open()[0] is False

    # Restore honest: everything flows again.
    del fake.tick.Bid
    fake.tick.ask = 3720.1
    fake.acct.login = 123
    del fake.acct.trade_allowed
    assert feed.tick()["bid"] == 3719.9
    assert feed.market_open() == (True, "")
    assert feed.account_state()["login"] == 123
    assert feed.poll_status()["ok"] is True
