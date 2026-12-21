"""Feed round11 slice A audit: whole goldenswing/feed/* surface.

New shapes past feed2-10: synonym/plural/compound vocabulary
(best_bid, offer, bids, instrument/ticker/pair, balances,
position_id, stop_loss_price, closes/close_price, is_complete/
forming dissent, timeframe beside granularity) beside the exact
canonical keys in every feed organ — rounds 1-10 folded
respellings and a curated compound list, but a plain English
synonym second claim was ignored whole and the canonical print
served as truth; secret dress the weaker redactors missed
(Authorization=Bearer <secret> scheme-consumed, compound
*_key/passphrase/session_id keys, quoted multi-word and
"password is 'x'", redis empty-user and Azure AccountKey
connection strings, SG./ya29./sk-ant- provider shapes, and the
configured MT5 secret reversed/rot13/base32/base85/spaced/
entity-upper/hex-escape encoded); uppercase-X entity and
\\xNN key dress plus small-caps ꜰ in the MT5 key fold;
longdouble and Decimal/Fraction underflow-to-zero hair
boundaries in the numeric seams.  Corrupt inputs fail closed
named; honest fixtures (incl. yfinance Adj Close and OANDA
bids/asks pricing levels) still flow.
"""
from __future__ import annotations

import base64
import codecs
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.feed import oanda as oanda_mod
from goldenswing.feed import poll as poll_mod
from goldenswing.feed.mt5 import (
    MT5Feed,
    MT5FeedConfig,
    MT5Unavailable,
    _safe_text,
    _valid_tick,
)
from goldenswing.feed.oanda import (
    OandaFeed,
    fetch_pricing_mid,
    normalize_oanda_candles,
)
from goldenswing.feed.poll import PollingFeed, normalize_bars
from goldenswing.feed.tick_log import TickLogger, normalize_tick_frame
from goldenswing.feed.webterminal_adapter import (
    WebTerminalFeed,
    _safe_detail,
    candles_to_frame,
    tick_to_dict,
)

TS = int(time.time())
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)
# Runtime-assembled secret fixture; never a literal
# provider-shaped string in the test source.
SECRET = "".join(  # noqa: FLY002 - runtime-assembled
    ["Zx9Q", "w7Kp", "2Lm8", "Nv4R"])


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


# ------------------------------------- MT5 synonym/plural twins

def test_mt5_synonym_plural_compound_twins_never_serve():
    # Honest pin first.
    feed = _feed()
    assert feed.connect()[0] is True
    assert feed.tick()["bid"] == 3719.9
    assert feed.account_state()["balance"] == 1000.0
    assert len(feed.bars("H1", 5)) == 5
    assert feed.open_positions()[0]["ticket"] == 7

    tick_twins = ["bids", "asks", "best_bid", "best_ask",
                  "bid_px", "offer", "offer_price", "top_bid",
                  "current_bid", "buy_price", "sell_price",
                  "bid_value", "price_bid", "instrument",
                  "ticker", "pair", "mid_price", "last_price",
                  "trade_price", "timestamp", "epoch", "qty",
                  "quantity"]
    for attr in tick_twins:
        fake = FakeMT5()
        setattr(fake.tick, attr,
                "EURUSD" if attr in ("instrument", "ticker",
                                     "pair") else 1.08)
        feed = _feed(fake)
        feed.connect()
        assert feed.tick() is None, attr
        tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
                "symbol": "XAUUSD", attr: 1.08}
        assert _valid_tick(tick, expected_symbol="XAUUSD") \
            is False, attr

    acct_twins = ["balances", "equities", "cash", "funds",
                  "net_liquidation", "buying_power",
                  "available_margin", "margin_available",
                  "account_number", "free_margin_amount"]
    for attr in acct_twins:
        fake = FakeMT5()
        setattr(fake.acct, attr, 5.0)
        feed = _feed(fake)
        ok, _msg = feed.connect()
        served = ok and feed.account_state().get(
            "balance") == 1000.0
        assert not served, attr

    pos_twins = ["tickets", "position_id", "order_id",
                 "stop_loss_price", "take_profit_price",
                 "qty", "quantity", "instrument", "ticker",
                 "side", "direction"]
    for attr in pos_twins:
        fake = FakeMT5()
        setattr(fake.positions[0], attr,
                "EURUSD" if attr in ("instrument", "ticker")
                else 99)
        feed = _feed(fake)
        feed.connect()
        with pytest.raises(MT5Unavailable):
            feed.open_positions()

    # Bars: a synonym column beside the canonical OHLC.
    for col in ("closes", "close_price", "best_bid",
                "instrument", "volumes", "qty"):
        fake = FakeMT5()
        for row in fake.rates:
            row[col] = "EURUSD" if col == "instrument" else 1.08
        feed = _feed(fake)
        feed.connect()
        try:
            served = len(feed.bars("H1", 5))
        except MT5Unavailable:
            served = 0  # named refusal is fail-closed
        assert served == 0, col


def test_mt5_encoded_smallcaps_key_dress_never_serves():
    for attr in ("b&#X69;d", "\\x62id", "margin_ꜰree",
                 "ᵇⁱᵈ", "b&#x69;d"):
        fake = FakeMT5()
        if "margin" in attr:
            setattr(fake.acct, attr, 5.0)
            feed = _feed(fake)
            ok, _msg = feed.connect()
            served = ok and feed.account_state().get(
                "balance") == 1000.0
            assert not served, attr
        else:
            setattr(fake.tick, attr, 1.08)
            feed = _feed(fake)
            feed.connect()
            assert feed.tick() is None, attr


# ----------------------------------- OANDA synonym/complete twins

def _candle(i, **extra):
    c = {"time": (HOUR - timedelta(hours=5 - i)).strftime(
             "%Y-%m-%dT%H:%M:%SZ"),
         "mid": {"o": "4000.0", "h": "4005.0",
                 "l": "3995.0", "c": "4001.0"},
         "volume": 10, "complete": True}
    c.update(extra)
    return c


def _payload(**extra):
    p = {"instrument": "XAU_USD", "granularity": "H1",
         "candles": [_candle(i) for i in range(5)]}
    p.update(extra)
    return p


def test_oanda_synonym_twins_and_complete_dissent(monkeypatch):
    assert len(normalize_oanda_candles(_payload())) == 5
    # Top-level identity synonyms beside instrument/granularity.
    for key, val in [("symbol", "EUR_USD"),
                     ("ticker", "EUR_USD"),
                     ("instruments", "EUR_USD"),
                     ("timeframe", "M1"), ("tf", "M1"),
                     ("interval", "1m"),
                     ("granularities", "M1")]:
        assert len(normalize_oanda_candles(
            _payload(**{key: val}))) == 0, key
    # Candle-level: complete dissent and synonym claims.
    for key, val in [("is_complete", False),
                     ("closed", False), ("is_closed", False),
                     ("forming", True), ("completes", False),
                     ("volumes", 999), ("qty", 999),
                     ("ticker", "EUR_USD"),
                     ("mid_price", "1.08"),
                     ("close_price", "1.08"),
                     ("timestamp", "2001-01-01T00:00:00Z")]:
        p = _payload()
        p["candles"] = [_candle(i, **{key: val})
                        for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, key
    # Mid-component synonym subkeys.
    for key in ("opens", "close_price", "closes", "bid",
                "ask", "open_price"):
        p = _payload()
        for c in p["candles"]:
            c["mid"][key] = "1.08"
        assert len(normalize_oanda_candles(p)) == 0, key
    # Pricing: honest bids/asks levels flow; synonym identity
    # beside them refuses.
    stamp = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    honest = {"prices": [{
        "instrument": "XAU_USD", "tradeable": True,
        "status": "tradeable", "time": stamp,
        "bids": [{"price": "4000.0"}],
        "asks": [{"price": "4000.3"}],
        "closeoutBid": "3999.9", "closeoutAsk": "4000.4"}]}
    monkeypatch.setattr(oanda_mod, "_get",
                        lambda *a, **k: honest)
    mid, _ts = fetch_pricing_mid("XAU_USD", account_id="1")
    assert mid == pytest.approx(4000.15)
    for key, val in [("symbol", "EUR_USD"),
                     ("ticker", "EUR_USD"),
                     ("best_bid", "1.08"), ("offer", "1.08"),
                     ("mid_price", "1.08")]:
        poisoned = {"prices": [dict(honest["prices"][0],
                                    **{key: val})]}
        monkeypatch.setattr(oanda_mod, "_get",
                            lambda *a, _p=poisoned, **k: _p)
        with pytest.raises(RuntimeError):
            fetch_pricing_mid("XAU_USD", account_id="1")


# ------------------------------ poll / tick_log / webterminal twins

def _bars_frame(**extra):
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    df = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    for k, v in extra.items():
        df[k] = v
    return df


def test_poll_ticklog_wt_synonym_twins_never_serve(tmp_path):
    assert len(normalize_bars(_bars_frame())) == 5
    # yfinance Adj Close is an honest companion column.
    assert len(normalize_bars(
        _bars_frame(**{"Adj Close": 4001.0}))) == 5
    for col in ("closes", "close_price", "bid", "ask",
                "best_bid", "offer", "symbol", "instrument",
                "ticker", "volumes", "qty", "last_price",
                "mid_price", "timestamp"):
        val = "EURUSD" if col in ("symbol", "instrument",
                                  "ticker") else 1.08
        assert len(normalize_bars(
            _bars_frame(**{col: val}))) == 0, col

    tdf = pd.DataFrame(
        {"time": [TS - 2, TS - 1, TS], "bid": [4000.0] * 3,
         "ask": [4000.3] * 3, "symbol": ["XAUUSD"] * 3})
    assert len(normalize_tick_frame(
        tdf, symbol="XAUUSD")) == 3
    for col in ("bids", "best_bid", "offer", "instrument",
                "ticker", "mid_price", "price", "timestamp",
                "qty", "pair"):
        d = tdf.copy()
        d[col] = "EURUSD" if col in ("instrument", "ticker",
                                     "pair") else 1.08
        assert len(normalize_tick_frame(
            d, symbol="XAUUSD")) == 0, col

    logger = TickLogger(str(tmp_path), symbol="XAUUSD")
    tick = {"bid": 4000.0, "ask": 4000.3, "time": NOW,
            "symbol": "XAUUSD"}
    assert logger.log(dict(tick)) is True
    for i, key in enumerate(
            ("bids", "best_bid", "offer", "instrument",
             "ticker", "mid_price", "price", "timestamp",
             "qty", "pair")):
        poisoned = dict(tick)
        poisoned[key] = "EURUSD" if key in (
            "instrument", "ticker", "pair") else 1.08
        poisoned["time"] = NOW + timedelta(seconds=i + 1)
        assert logger.log(poisoned) is False, key
    logger.close()

    wt_tick = NS(bid=4000.0, ask=4000.3, time=TS,
                 symbol="XAUUSD")
    assert tick_to_dict(wt_tick,
                        expected_symbol="XAUUSD")["bid"] \
        == 4000.0
    for attr in ("bids", "best_bid", "offer", "instrument",
                 "ticker", "pair", "mid_price", "price",
                 "qty", "closes", "close_price", "epoch"):
        poisoned = NS(bid=4000.0, ask=4000.3, time=TS,
                      symbol="XAUUSD")
        setattr(poisoned, attr, 1.08)
        with pytest.raises(ValueError):
            tick_to_dict(poisoned, expected_symbol="XAUUSD")

    def candle(i, **extra):
        c = NS(time=int((HOUR - timedelta(hours=5 - i))
                        .timestamp()),
               open=4000.0, high=4005.0, low=3995.0,
               close=4001.0, volume=10, spread=24,
               symbol="XAUUSD")
        for k, v in extra.items():
            setattr(c, k, v)
        return c

    assert len(candles_to_frame(
        [candle(i) for i in range(5)], timeframe="H1",
        expected_symbol="XAUUSD")) == 5
    for attr in ("closes", "close_price", "last_price",
                 "price", "instrument", "ticker", "volumes",
                 "qty", "forming", "is_closed", "complete"):
        assert len(candles_to_frame(
            [candle(i, **{attr: 1.08}) for i in range(5)],
            timeframe="H1",
            expected_symbol="XAUUSD")) == 0, attr


# --------------------------------------------------- secret dress

def _secret_shapes():
    s = SECRET
    return [
        f"Authorization=Bearer {s}",
        f"Authorization: Bearer {s}",
        f"token: Bearer {s}",
        f"password=Basic {s}",
        f"passphrase={s}",
        f"passcode: {s}",
        f"otp={s}",
        f"pin={s}",
        f"credential={s}",
        f"session_id={s}",
        f"aws_secret_access_key={s}",
        f"signing_key={s}",
        f"encryption_key={s}",
        f"master_key={s}",
        f"access_key={s}",
        f"secret_key={s}",
        f"verification_code={s}",
        f"recovery_code={s}",
        f"seed_phrase={s}",
        f"mnemonic={s}",
        f'password="correct horse {s}"',
        f"the password is '{s}' ok",
        f"pwd : {s}",
        f"secret -> {s}",
        f"token|{s}",
        f"Basic: {s}",
        f"Authorization: Digest username=u, response={s}",
        ("DefaultEndpointsProtocol=https;AccountName=x;"
         f"AccountKey={s}==;EndpointSuffix=core.windows.net"),
        f"redis://:{s}@host:6379/0",
        f"mongodb+srv://user:{s}@cluster.example.net/db",
        "failed " + "S" + "G." + "A" * 22 + "." + "B" * 43,
        "failed " + "ya" + "29." + "C" * 30,
        "failed " + "sk-" + "ant-" + "D" * 30,
        "failed " + "sk-" + "proj-" + "E" * 30,
        "failed " + "xapp" + "-1-A0" + "F" * 20,
    ]


def test_secret_dress_never_leaks_any_feed_status():
    shapes = _secret_shapes()
    for shape in shapes:
        for redact in (oanda_mod._redact, poll_mod._redact):
            assert SECRET not in redact(shape), shape
        assert SECRET not in _safe_detail(
            Exception(shape)), shape
        assert SECRET not in _safe_text(
            shape, secrets=(SECRET,)), shape
    # Provider shapes carry no SECRET; assert the shape body
    # itself is gone from every redactor.
    for shape in shapes[-5:]:
        body = shape.split(" ", 1)[1]
        assert body not in oanda_mod._redact(shape), shape
        assert body not in poll_mod._redact(shape), shape
    # Composed: status surfaces of both polling feeds.
    for shape in shapes:
        feed = OandaFeed()
        feed._note_failure(shape)
        assert SECRET not in str(feed.poll_status()), shape
        poll = PollingFeed()
        poll._note_failure(shape)
        assert SECRET not in str(poll.poll_status()), shape
    # Composed: web-terminal client error surface.
    class BadClient:
        def get_candles(self, *a, **k):
            raise RuntimeError(
                f"Authorization=Bearer {SECRET}")

        def on_tick(self, cb):
            pass

    wt = WebTerminalFeed(BadClient(), "XAUUSD")
    with pytest.raises(MT5Unavailable) as excinfo:
        wt.bars("H1", 5)
    assert SECRET not in str(excinfo.value)


def test_configured_secret_transforms_never_leak_mt5():
    s = SECRET
    transforms = [
        s[::-1],
        codecs.encode(s, "rot_13"),
        base64.b32encode(s.encode()).decode(),
        base64.b85encode(s.encode()).decode(),
        " ".join(s),
        ".".join(s),
        "\u200b".join(s),
        "".join(f"&#X{ord(c):X};" for c in s),
        "".join(f"\\U{ord(c):08x}" for c in s),
        "".join(f"\\x{ord(c):02x}" for c in s),
        "".join(f"={ord(c):02X}" for c in s),
    ]
    for shape in transforms:
        out = _safe_text(f"failed {shape} end",
                         secrets=(s,))
        assert shape not in out, shape
        assert s not in out, shape


# ------------------------------------------- numeric hair boundaries

def test_numeric_hair_boundaries_never_serve():
    # longdouble is not a wire print any feed sent.
    tick = NS(bid=np.longdouble(4000.0), ask=4000.3, time=TS,
              symbol="XAUUSD")
    with pytest.raises(ValueError):
        tick_to_dict(tick, expected_symbol="XAUUSD")
    # Decimal/Fraction underflow to float 0.0 is absent, not a
    # zero volume/price claim.
    tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
            "symbol": "XAUUSD",
            "volume": Decimal("1e-999999")}
    assert _valid_tick(tick, expected_symbol="XAUUSD") is False
    tick["volume"] = Fraction(1, 10 ** 400)
    assert _valid_tick(tick, expected_symbol="XAUUSD") is False
    # Huge-exponent Decimal price in an OANDA candle.
    p = _payload()
    for c in p["candles"]:
        c["mid"]["c"] = Decimal("1e999999")
    assert len(normalize_oanda_candles(p)) == 0
    # Honest Decimal/Fraction prints still serve.
    tick = {"bid": Decimal("4000.0"), "ask": Fraction(80006, 20),
            "time": TS, "symbol": "XAUUSD", "volume": 1}
    assert _valid_tick(tick, expected_symbol="XAUUSD") is True


def test_composed_honest_feeds_still_flow(tmp_path):
    feed = _feed()
    assert feed.connect()[0] is True
    assert feed.tick()["symbol"] == "XAUUSD"
    assert len(feed.bars("H1", 5)) == 5
    assert feed.market_open()[0] is True
    assert len(normalize_oanda_candles(_payload())) == 5
    assert len(normalize_bars(_bars_frame())) == 5
    logger = TickLogger(str(tmp_path), symbol="XAUUSD")
    assert logger.log({"bid": 4000.0, "ask": 4000.3,
                       "time": NOW,
                       "symbol": "XAUUSD"}) is True
    logger.close()
