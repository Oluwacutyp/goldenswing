"""Feed round10 slice A audit: MT5 feed (goldenswing/feed/mt5.py).

New shapes past feed2-9a: Greek-beta/small-caps/percent- and
entity-encoded and compound-alias twins (bid_price, stop_loss,
account_balance) beside canonical fields; a lying numeric-subclass
__repr__ and new secret shapes (quoted keys, URL userinfo, Basic
auth, glpat-/hf_ tokens, unpadded/colon-hex/escaped encodings of
the configured secret) leaking through _safe_repr/_safe_text and
the raw-exception error paths outside connect (bars, poll_status,
warm errors, reconnect); attribute-property callbacks flipping
feed identity during tick/account reads (the broker-call TOCTOU
was closed, the property read was not); present-but-junk tick
last/flags ignored beside a served quote; alias-volume and off-midpoint mid claims in _valid_tick;
position identifier duplicates and impossible
resting SL/TP vs price_current; divergent spread/mid/last
columns and extra secret columns warehoused by ticks_range /
_clean_bars; account-vs-terminal server divergence and a
respelled symbols_get row minting connect; bidi-dressed config
symbol/server.  Corrupt inputs fail closed named; the honest
owner fixture still flows.
"""
from __future__ import annotations

import base64
import logging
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
    _safe_repr,
    _safe_text,
    _valid_tick,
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


# --------------------------------- encoded/alias/Greek twin fields
def test_encoded_alias_greek_twins_never_serve():
    for attr in ("βid", "bid_price", "bidPrice", "%62id",
                 "%2562id", "\\u0062id", "&#98;id", "&#x62;id",
                 "ʙid", "ask_price", "symbol_name"):
        fake = FakeMT5()
        setattr(fake.tick, attr, 1.0)
        assert _feed(fake).tick() is None, attr
    for attr in ("βalance", "account_balance", "balance_usd",
                 "login_id", "server_name", "equity_value",
                 "trade_mode_code", "%62alance"):
        fake = FakeMT5()
        setattr(fake.acct, attr, 1)
        with pytest.raises(MT5Unavailable):
            _feed(fake).account_state()
    for attr in ("stop_loss", "take_profit", "entry_price",
                 "open_price", "ticket_id", "volume_lots"):
        fake = FakeMT5()
        setattr(fake.positions[0], attr, 1)
        with pytest.raises(MT5Unavailable):
            _feed(fake).open_positions()
    # Dict tick + bar columns carry the same shapes.
    assert _valid_tick(
        {"symbol": "XAUUSD", "bid": 4000.0, "bid_price": 1.0,
         "ask": 4000.3, "time": NOW}, "XAUUSD") is False
    fake = FakeMT5()
    fake.rates = [{**r, "close_price": 1.1} for r in fake.rates]
    with pytest.raises(MT5Unavailable):
        _feed(fake).bars("H1", 5)
    # Honest MT5 account/symbol fields are NOT twins: margin
    # level/initial/maintenance, trade_allowed, credit, name.
    fake = FakeMT5()
    fake.acct.margin_level = 0.0
    fake.acct.margin_initial = 0.0
    fake.acct.margin_maintenance = 0.0
    fake.acct.trade_allowed = True
    fake.acct.credit = 0.0
    fake.acct.name = "Owner"
    assert _feed(fake).account_state()["balance"] == 1000.0
    assert _feed().tick()["bid"] == 3719.9


# --------------------------------------- secret shapes / encodings
def test_secret_shapes_encodings_and_repr_never_leak(caplog):
    class EvilFloat(float):
        def __repr__(self):
            return f"{TOKEN}\nFAKE LOG " + "x" * 100000

    class EvilInt(int):
        def __repr__(self):
            return TOKEN

    for value in (EvilFloat(1.0), EvilInt(1)):
        out = _safe_repr(value)
        assert TOKEN not in out and "\n" not in out
        assert len(out) < 200
    assert _safe_repr(3719.9) == "3719.9"
    shapes = [
        f"password is {SECRET}",
        f"'password': '{SECRET}'",
        f'"token": "{SECRET}"',
        f"https://user:{SECRET}@broker.example/x",
        "Authorization: Basic dXNlcjpwYXNz",
        "glpat-" + "A" * 20,
        "hf_" + "A" * 34,
        "npm_" + "A" * 36,
        "-----BEGIN PRIVATE KEY-----",
        f"pwd {SECRET}",
    ]
    for shape in shapes:
        assert SECRET not in _safe_text(shape), shape
        assert "A" * 20 not in _safe_text(shape), shape
    # Encodings of the configured secret itself.
    raw = SECRET.encode()
    encodings = [
        base64.b64encode(raw).decode().rstrip("="),
        base64.urlsafe_b64encode(raw).decode().rstrip("="),
        raw.hex(":"),
        raw.hex(" "),
        "".join(f"\\u{ord(c):04x}" for c in SECRET),
        "".join(f"&#{ord(c)};" for c in SECRET),
        "".join(f"%{b:02x}" for b in raw),
    ]
    for enc in encodings:
        out = _safe_text(f"leak {enc} end", secrets=(SECRET,))
        assert enc not in out, enc
    # Raw-exception paths outside connect: bars / poll / warm /
    # reconnect / range must not echo broker error text.
    fake = FakeMT5()

    def boom(*a, **kw):
        raise RuntimeError(f"boom {TOKEN}\nFAKE LOG")

    fake.copy_rates_from_pos = boom
    with pytest.raises(MT5Unavailable) as err:
        _feed(fake).bars("H1", 5)
    assert TOKEN not in str(err.value)
    assert "\nFAKE" not in str(err.value)
    fake = FakeMT5()
    fake.copy_rates_range = boom
    with pytest.raises(MT5Unavailable) as err:
        _feed(fake).bars_range(
            "H1", NOW - timedelta(hours=2), NOW)
    assert TOKEN not in str(err.value)
    fake = FakeMT5()
    feed = _feed(fake)
    fake.terminal_info = boom
    status = feed.poll_status()
    assert status["ok"] is False
    assert TOKEN not in status["reason"]
    assert "\n" not in status["reason"]
    feed = _feed()
    feed._warm_errors = {"H1": f"x {TOKEN}\nFAKE"}
    assert TOKEN not in feed.poll_status()["reason"]
    assert "\n" not in feed.poll_status()["reason"]
    fake = FakeMT5()
    fake.initialize = boom
    ok, msg = _feed(fake).reconnect()
    assert ok is False and TOKEN not in msg and "\n" not in msg
    # Pump reconnect message is logged, not raw.
    class GenericFeed:
        cfg = NS(symbol="XAUUSD", tick_interval=0)

        def tick(self):
            return None

        def reconnect(self):
            return False, f"{TOKEN}\nFAKE LOG"

    pump = TickPump(GenericFeed(), interval=0,
                    sleep=lambda _s: None,
                    clock=iter([0.0, 1000.0, 1000.0]).__next__,
                    market_open=lambda: True)
    with caplog.at_level(logging.WARNING,
                         logger="goldenswing.feed.mt5"):
        pump.run(lambda _t: None, max_ticks=1)
    assert TOKEN not in caplog.text
    assert "\nFAKE LOG" not in caplog.text


# --------------------------- property-callback identity TOCTOU
def test_property_callback_identity_flips_never_serve():
    # Tick bid property flips shutdown/symbol/offset mid-read.
    for flip in ("shutdown", "symbol", "offset"):
        fake = FakeMT5()
        feed = _feed(fake)

        class FlipTick:
            _flip = flip
            _feed = feed
            symbol = "XAUUSD"
            ask = 3720.1
            time = TS
            time_msc = TS * 1000
            volume = 1
            volume_real = 0

            @property
            def bid(self):
                if self._flip == "shutdown":
                    self._feed._shutdown = True
                elif self._flip == "symbol":
                    self._feed.cfg.symbol = "XAUUSDm"
                else:
                    self._feed._utc_offset_seconds = 3600.0
                return 3719.9

        fake.tick = FlipTick()
        assert feed.tick() is None, flip
    # Account money property rewrites cfg identity to match a
    # switched account: the proven identity stands.
    fake = FakeMT5()
    feed = _feed(fake, login=123, server="S")
    assert feed.connect()[0] is True

    class FlipAcct:
        login = 999
        server = "Other"
        equity = 1000.0
        margin = 0.0
        margin_free = 1000.0
        currency = "USD"
        leverage = 100
        trade_mode = 0

        @property
        def balance(self):
            feed.cfg.login = 999
            feed.cfg.server = "Other"
            return 1000.0

    fake.acct = FlipAcct()
    with pytest.raises(MT5Unavailable):
        feed.account_state()
    # Honest property-free reads still serve.
    assert _feed().tick()["bid"] == 3719.9
    assert _feed().account_state()["login"] == 123


# --------------------- present-but-junk fields never fabricated
def test_present_junk_last_flags_never_serve():
    for attr, value in (("last", 1.0), ("last", "junk"),
                        ("flags", "junk"), ("flags", -1),
                        ("flags", 1.5)):
        fake = FakeMT5()
        setattr(fake.tick, attr, value)
        assert _feed(fake).tick() is None, (attr, value)
    # Absent volume/last/flags (older fakes) still serve;
    # last=0 is the honest no-last-print gold shape.
    fake = FakeMT5()
    fake.tick = NS(bid=3719.9, ask=3720.1, time=TS,
                   symbol="XAUUSD", last=0.0, flags=6)
    assert _feed(fake).tick()["tick_volume"] == 0.0
    # Junk volume/leverage/currency read absent — pinned
    # feed2/feed3 doctrine, unchanged.
    fake = FakeMT5()
    fake.tick.volume = float("inf")
    assert _feed(fake).tick()["tick_volume"] == 0.0
    fake = FakeMT5()
    fake.acct.currency = 123
    fake.acct.leverage = "junk"
    state = _feed(fake).account_state()
    assert state["currency"] == "" and state["leverage"] == 0
    # _valid_tick alias/mid/last/flags coherence.
    base = {"symbol": "XAUUSD", "bid": 4000.0, "ask": 4000.3,
            "time": NOW}
    assert _valid_tick({**base, "tick_volume": 10,
                        "volume": 999}, "XAUUSD") is False
    assert _valid_tick({**base, "real_volume": 1,
                        "volume_real": 999}, "XAUUSD") is False
    assert _valid_tick({**base, "mid": 4000.0},
                       "XAUUSD") is False
    assert _valid_tick({**base, "mid": 4000.15},
                       "XAUUSD") is True
    assert _valid_tick({**base, "last": 1.0},
                       "XAUUSD") is False
    assert _valid_tick({**base, "flags": "junk"},
                       "XAUUSD") is False
    assert _valid_tick({**base, "tick_volume": 10,
                        "volume": 10}, "XAUUSD") is True


# --------------------------------------- position row coherence
def test_position_identity_magic_resting_levels_coherent():
    # Duplicate identifier under distinct tickets: one position
    # counted/managed twice.
    fake = FakeMT5()
    twin = NS(**vars(fake.positions[0]))
    twin.ticket = 8
    fake.positions[0].identifier = 99
    twin.identifier = 99
    fake.positions.append(twin)
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    fake = FakeMT5()
    twin = NS(**vars(fake.positions[0]))
    twin.ticket = 8
    fake.positions[0].external_id = "ext-1"
    twin.external_id = "ext-1"
    fake.positions.append(twin)
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    # Junk magic reads absent (0) — pinned feed3 doctrine.
    fake = FakeMT5()
    fake.positions[0].magic = "junk"
    assert _feed(fake).open_positions()[0]["magic"] == 0
    # Impossible resting levels vs price_current: a SHORT whose
    # TP sits above the current price (or SL below it) would
    # already have triggered — the row is not one position.
    fake = FakeMT5()
    fake.positions[0].price_current = 3710.0
    fake.positions[0].tp = 3720.0
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    fake = FakeMT5()
    fake.positions[0].price_current = 3740.0
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    fake = FakeMT5()
    fake.positions[0].price_current = "junk"
    with pytest.raises(MT5Unavailable):
        _feed(fake).open_positions()
    # Honest owner fixture with a coherent current price flows.
    fake = FakeMT5()
    fake.positions[0].price_current = 3715.0
    fake.positions[0].identifier = 99
    pos = _feed(fake).open_positions()[0]
    assert (pos["entry_price"], pos["sl"], pos["tp"]) == \
        (3719.9, 3730.6, 3696.2)


# ------------------------- divergent/extra columns warehoused
def test_divergent_extra_columns_never_warehoused():
    fake = FakeMT5()
    for row in fake.ticks:
        row.update(spread=0.0, mid=1.0, note=TOKEN)
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)
    fake = FakeMT5()
    for row in fake.ticks:
        row.update(last=1.0)
    with pytest.raises(MT5Unavailable):
        _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)
    fake = FakeMT5()
    for row in fake.ticks:
        row.update(note=TOKEN, spread=0.3, mid=4000.15)
    out = _feed(fake).ticks_range(NOW - timedelta(hours=1), NOW)
    assert "note" not in out.columns
    assert TOKEN not in out.to_string()
    # _clean_bars: extra secret column + attrs dropped, caller
    # read-only-backed frame byte-identical (CoW).
    with pd.option_context("mode.copy_on_write", True):
        src = _bars()
        src["note"] = TOKEN
        src.attrs["note"] = TOKEN
        before = src.copy(deep=True)
        cleaned = MT5Feed._clean_bars(src)
        assert list(cleaned.columns) == [
            "open", "high", "low", "close", "volume",
            "real_volume", "spread"]
        assert TOKEN not in str(cleaned.attrs)
        pd.testing.assert_frame_equal(src, before)
        assert src.attrs == {"note": TOKEN}


# --------------------------- connect identity coherence / cfg
def test_connect_identity_coherence_and_bidi_cfg():
    # Account server vs terminal server divergence: neither
    # claim may mint the proven identity.
    fake = FakeMT5()
    fake.acct.server = "Other"
    fake.terminal_info = lambda: NS(connected=True, server="S")
    ok, _msg = _feed(fake, login=123, server="Other").connect()
    assert ok is False
    # Respelled symbols_get row beside a discovery-only name:
    # ambiguous evidence, never the detected gold series.
    # (XAUUSDm itself is now verified directly as a broker
    # candidate — select + symbol_info + tick agreeing — so
    # discovery evidence is not consulted for it.)
    fake = FakeMT5()
    fake.symbol_select = lambda s, flag: s == "XAUUSD.pro"
    row = NS(name="XAUUSD.pro")
    row.Name = "EURUSD"
    fake.symbols_get = lambda: [row]
    fake.info.name = "XAUUSD.pro"
    fake.tick.symbol = "XAUUSD.pro"
    assert _feed(fake).connect()[0] is False
    # Bidi/zero-width dressed config never stands.
    cfg = MT5FeedConfig(symbol="XAUUSD\u202e",
                        server="S\nFAKE LOG")
    assert cfg.symbol == "XAUUSD"
    assert cfg.server is None
    feed = _feed()
    feed.cfg.symbol = "XAUUSD\u200b"
    assert feed.tick() is None
    # closed_bar_close parse errors are named, never raw echoes.
    with pytest.raises(ValueError) as err:
        MT5Feed.closed_bar_close(
            "H1", f"2026-02-30 18:00 {TOKEN}")
    assert TOKEN not in str(err.value)


# ------------------------------------------- composed rehearsal
def test_composed_owner_fixture_healthy_corrupt_restore(tmp_path):
    fake = FakeMT5()
    feed = _feed(fake, login=123, server="S",
                 warm_bars={"H1": 100},
                 warmup_cache_dir=str(tmp_path / "cache"))
    assert feed.connect()[0] is True
    assert len(feed.warm_one("H1")) >= 99
    assert feed.tick()["bid"] == 3719.9
    assert feed.market_open() == (True, "")
    assert feed.account_state()["trade_mode"] == 0
    assert feed.open_positions()[0]["sl"] == 3730.6
    assert feed.poll_status()["ok"] is True

    # Corrupt: alias twin + junk flags + server divergence.
    fake.tick.bid_price = 1.0
    fake.tick.flags = "junk"
    fake.acct.server = "Other"
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable):
        feed.account_state()
    assert feed.poll_status()["ok"] is True  # fetch health only

    # Restore honest: everything flows again.
    del fake.tick.bid_price
    del fake.tick.flags
    fake.acct.server = "S"
    assert feed.tick()["bid"] == 3719.9
    assert feed.account_state()["login"] == 123
    assert feed.poll_status()["ok"] is True
