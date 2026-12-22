"""Feed round12 slice A audit: whole goldenswing/feed/*.

New shapes past feed2-11: currency/affix dress on a second
claim (bid_usd / usd_bid / bid_price_usd / xauusd_bid /
balance_usd beside the exact canonical keys), abbreviation
and plain-synonym vocabulary (px / amt / sym / ccy / ts /
dt / time_ms / quote / rate / spot / mark_price /
prev_close / settlement / hi / lo / opening_price),
secret-named extras riding a tick/candle/bar record whole
(token / session_id / password / api_key beside bid/ask —
warehoused, logged and exported as ignorable extras),
squared/regional/dotless-i key dress, fabricated UTC
offsets in string clocks (+15:00 / +13:60 / +00:99 /
+1460 normalized into invented clocks), and secret dress
the redactors missed (password;X, pass=/private=/seed=/
phrase=/2fa=/totp=/jwt=, BearerX glued, PEM header with
body on the line, %3D/entity/Cyrillic/zero-width key
dress).  Honest telemetry names session_* / pin_bar /
token_count must SURVIVE both twin-judging and redaction:
they are session statistics, a candle shape and a count,
not a session credential, a PIN or a token.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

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
SECRET = "".join(["Zx9Q", "w7Kp", "2Lm8", "Nv4R"])
HONEST_EXTRAS = {
    "session_open": 3999.0, "session_close": 4001.0,
    "session_high": 4005.0, "session_low": 3995.0,
    "session_volume": 1234, "pin_bar": 1, "token_count": 42,
}
SECRET_EXTRAS = ("token", "session_id", "password",
                 "api_key", "secret", "pin", "otp",
                 "cookie", "authorization", "credential",
                 "private_key", "seed_phrase")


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


# ------------------------------------- MT5 affix/abbrev twins

def test_mt5_affix_abbrev_secret_twins_never_serve():
    feed = _feed()
    assert feed.connect()[0] is True
    assert feed.tick()["bid"] == 3719.9
    # Honest telemetry extras survive whole.
    fake = FakeMT5()
    for k, v in HONEST_EXTRAS.items():
        setattr(fake.tick, k, v)
    feed = _feed(fake)
    feed.connect()
    assert feed.tick()["bid"] == 3719.9
    assert _valid_tick(
        {"bid": 4000.0, "ask": 4000.3, "time": TS,
         "symbol": "XAUUSD", **HONEST_EXTRAS},
        expected_symbol="XAUUSD") is True

    tick_twins = [
        "bid_usd", "usd_bid", "bid_price_usd", "xauusd_bid",
        "gold_bid", "ask_usd", "bid1", "bid_1", "px", "amt",
        "sym", "ccy", "ts", "dt", "time_ms", "timestamp_ms",
        "epoch_ms", "created_at", "quote", "rate", "spot",
        "gold_price", "price_usd", "usd_price", "value",
        "opening_price", "closing_price", "highest_price",
        "lowest_price", "hi", "lo", "prev_close",
        "previous_close", "settlement", "settle_price",
        "mark_price", "index_price", "fair_price",
        "reference_price", "indicative_bid", "firm_bid",
        "executable_bid", "streaming_bid", "bidPriceUSD",
        "BID_USD", "bid-usd", "bid.usd", "bid/usd",
        *SECRET_EXTRAS,
    ]
    for attr in tick_twins:
        fake = FakeMT5()
        setattr(fake.tick, attr, 1.08)
        feed = _feed(fake)
        feed.connect()
        assert feed.tick() is None, attr
        tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
                "symbol": "XAUUSD", attr: 1.08}
        assert _valid_tick(tick, expected_symbol="XAUUSD") \
            is False, attr

    acct_twins = ["balance_usd", "usd_balance",
                  "equity_usd", "usd_equity", "nav",
                  "net_asset_value", "bal", "account_value_usd",
                  "margin_usd", "free_margin_usd", "token",
                  "session_id"]
    for attr in acct_twins:
        fake = FakeMT5()
        setattr(fake.acct, attr, 5.0)
        feed = _feed(fake)
        ok, _msg = feed.connect()
        served = ok and feed.account_state().get(
            "balance") == 1000.0
        assert not served, attr

    pos_twins = ["entry", "entry_usd", "open_usd",
                 "volume_usd", "lots_usd", "token",
                 "session_id", "px", "rate"]
    for attr in pos_twins:
        fake = FakeMT5()
        setattr(fake.positions[0], attr, 99)
        feed = _feed(fake)
        feed.connect()
        with pytest.raises(MT5Unavailable):
            feed.open_positions()

    for col in ("bid_usd", "px", "mark_price", "prev_close",
                "settlement", "hi", "lo", "quote", "rate",
                "spot", "token", "session_id"):
        fake = FakeMT5()
        for row in fake.rates:
            row[col] = 1.08
        feed = _feed(fake)
        feed.connect()
        try:
            served = len(feed.bars("H1", 5))
        except MT5Unavailable:
            served = 0
        assert served == 0, col
    # Honest bar companions survive.
    fake = FakeMT5()
    for row in fake.rates:
        row.update(HONEST_EXTRAS)
    feed = _feed(fake)
    feed.connect()
    assert len(feed.bars("H1", 5)) == 5


# ----------------------------------- OANDA affix/abbrev twins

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


def test_oanda_affix_abbrev_secret_twins_never_serve(
        monkeypatch):
    assert len(normalize_oanda_candles(_payload())) == 5
    honest = _payload()
    honest["candles"] = [_candle(i, **HONEST_EXTRAS)
                         for i in range(5)]
    assert len(normalize_oanda_candles(honest)) == 5
    twins = ["bid_usd", "usd_bid", "px", "rate", "spot",
             "quote", "value", "amount", "size",
             "mark_price", "prev_close", "settlement",
             "hi", "lo", "last", "created_at", "time_ms",
             "epoch_ms", "sym", "ccy", "ts", "dt",
             *SECRET_EXTRAS]
    for key in twins:
        p = _payload()
        p["candles"] = [_candle(i, **{key: "1.08"})
                        for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, key
        assert len(normalize_oanda_candles(
            _payload(**{key: "1.08"}))) == 0, key
    # Mid-component affix/abbrev subkeys.
    for key in ("c_usd", "close_usd", "px", "rate",
                "mark_price", "prev_close", "hi", "lo",
                "token"):
        p = _payload()
        for c in p["candles"]:
            c["mid"][key] = "1.08"
        assert len(normalize_oanda_candles(p)) == 0, key
    # Pricing affix/secret identity beside honest levels.
    stamp = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    honest_p = {"prices": [{
        "instrument": "XAU_USD", "tradeable": True,
        "status": "tradeable", "time": stamp,
        "bids": [{"price": "4000.0"}],
        "asks": [{"price": "4000.3"}],
        "closeoutBid": "3999.9", "closeoutAsk": "4000.4",
        **HONEST_EXTRAS}]}
    monkeypatch.setattr(oanda_mod, "_get",
                        lambda *a, **k: honest_p)
    mid, _ts = fetch_pricing_mid("XAU_USD", account_id="1")
    assert mid == pytest.approx(4000.15)
    for key in ("bid_usd", "px", "rate", "spot", "quote",
                "mark_price", "token", "session_id"):
        poisoned = {"prices": [dict(
            honest_p["prices"][0], **{key: "1.08"})]}
        monkeypatch.setattr(oanda_mod, "_get",
                            lambda *a, _p=poisoned, **k: _p)
        with pytest.raises(RuntimeError):
            fetch_pricing_mid("XAU_USD", account_id="1")


# ------------------------------ poll / tick_log / WT twins

def _bars_frame(**extra):
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    df = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    for k, v in extra.items():
        df[k] = v
    return df


def test_poll_ticklog_wt_affix_secret_twins_never_serve(
        tmp_path):
    assert len(normalize_bars(_bars_frame())) == 5
    assert len(normalize_bars(
        _bars_frame(**HONEST_EXTRAS))) == 5
    # yfinance honest companions still flow.
    assert len(normalize_bars(_bars_frame(
        **{"Adj Close": 4001.0, "Dividends": 0.0,
           "Stock Splits": 0.0}))) == 5
    for col in ("bid_usd", "usd_close", "close_usd", "px",
                "rate", "spot", "quote", "value", "amount",
                "mark_price", "prev_close", "settlement",
                "hi", "lo", "last", "sym", "ts", "dt",
                "time_ms", *SECRET_EXTRAS):
        assert len(normalize_bars(
            _bars_frame(**{col: 1.08}))) == 0, col

    tdf = pd.DataFrame(
        {"time": [TS - 2, TS - 1, TS], "bid": [4000.0] * 3,
         "ask": [4000.3] * 3, "symbol": ["XAUUSD"] * 3})
    assert len(normalize_tick_frame(
        tdf, symbol="XAUUSD")) == 3
    honest_t = tdf.copy()
    for k, v in HONEST_EXTRAS.items():
        honest_t[k] = v
    assert len(normalize_tick_frame(
        honest_t, symbol="XAUUSD")) == 3
    for col in ("bid_usd", "px", "rate", "spot", "quote",
                "value", "amount", "size", "mark_price",
                "prev_close", "hi", "lo", "last", "sym",
                "time_ms", "epoch_ms", *SECRET_EXTRAS):
        d = tdf.copy()
        d[col] = 1.08
        assert len(normalize_tick_frame(
            d, symbol="XAUUSD")) == 0, col

    logger = TickLogger(str(tmp_path), symbol="XAUUSD")
    tick = {"bid": 4000.0, "ask": 4000.3, "time": NOW,
            "symbol": "XAUUSD", **HONEST_EXTRAS}
    assert logger.log(dict(tick)) is True
    for i, key in enumerate(
            ("bid_usd", "px", "rate", "spot", "quote",
             "mark_price", "prev_close", "hi", "lo",
             "last", "time_ms", *SECRET_EXTRAS)):
        poisoned = {"bid": 4000.0, "ask": 4000.3,
                    "symbol": "XAUUSD", key: 1.08,
                    "time": NOW + timedelta(seconds=i + 1)}
        assert logger.log(poisoned) is False, key
    logger.close()

    wt_tick = NS(bid=4000.0, ask=4000.3, time=TS,
                 symbol="XAUUSD", **HONEST_EXTRAS)
    assert tick_to_dict(wt_tick,
                        expected_symbol="XAUUSD")["bid"] \
        == 4000.0
    for attr in ("bid_usd", "px", "rate", "spot", "quote",
                 "value", "amount", "mark_price",
                 "prev_close", "hi", "lo", "last", "sym",
                 "time_ms", *SECRET_EXTRAS):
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
        [candle(i, **HONEST_EXTRAS) for i in range(5)],
        timeframe="H1", expected_symbol="XAUUSD")) == 5
    for attr in ("bid_usd", "close_usd", "px", "rate",
                 "spot", "quote", "mark_price", "prev_close",
                 "settlement", "hi", "lo", "last",
                 *SECRET_EXTRAS):
        assert len(candles_to_frame(
            [candle(i, **{attr: 1.08}) for i in range(5)],
            timeframe="H1",
            expected_symbol="XAUUSD")) == 0, attr


# --------------------------------------------------- secret dress

def _secret_shapes():
    s = SECRET
    return [
        f"password;{s}",
        f"pass={s}",
        f"private={s}",
        f"seed={s}",
        f"phrase={s}",
        f"2fa={s}",
        f"totp={s}",
        f"jwt={s}",
        f"auth={s}",
        f"Authorization={s}",
        f"Bearer{s}",
        f"-----BEGIN PRIVATE KEY----- {s}",
        f"password%3D{s}",
        f"password&#61;{s}",
        f"p\u0430ssword={s}",
        f"passw\u200bord={s}",
        f"the password is '{s}' ok",
        f"session_id={s}",
        f"token={s}",
        f"pin={s}",
    ]


def test_secret_dress_never_leaks_honest_names_survive():
    for shape in _secret_shapes():
        for redact in (oanda_mod._redact, poll_mod._redact):
            assert SECRET not in redact(shape), shape
        assert SECRET not in _safe_detail(
            Exception(shape)), shape
        assert SECRET not in _safe_text(shape), shape
        assert SECRET not in _safe_text(
            shape, secrets=(SECRET,)), shape
    # Composed status surfaces.
    for shape in _secret_shapes():
        feed = OandaFeed()
        feed._note_failure(shape)
        assert SECRET not in str(feed.poll_status()), shape
        poll = PollingFeed()
        poll._note_failure(shape)
        assert SECRET not in str(poll.poll_status()), shape

    class BadClient:
        def get_candles(self, *a, **k):
            raise RuntimeError(f"auth={SECRET}")

        def on_tick(self, cb):
            pass

    wt = WebTerminalFeed(BadClient(), "XAUUSD")
    with pytest.raises(MT5Unavailable) as excinfo:
        wt.bars("H1", 5)
    assert SECRET not in str(excinfo.value)

    # Honest telemetry names survive redaction whole:
    # name and value, in every redactor.
    for shape in ("pin_bar=1", "token_count=42",
                  "session_open=4000.0",
                  "session_close=4001.0",
                  "session_high=4005.0",
                  "session_low=3995.0",
                  "session_volume=1234"):
        assert shape in oanda_mod._redact(shape), shape
        assert shape in poll_mod._redact(shape), shape
        assert shape in _safe_detail(Exception(shape)), shape
        assert shape in _safe_text(shape), shape


# --------------------------------------- fabricated UTC offsets

def test_fabricated_utc_offsets_never_mint_clocks():
    for off in ("+15:00", "+13:60", "+00:99", "+1460",
                "-13:00", "+24:00"):
        p = _payload()
        for i, c in enumerate(p["candles"]):
            c["time"] = (HOUR - timedelta(hours=5 - i)) \
                .strftime("%Y-%m-%dT%H:%M:%S") + off
        assert len(normalize_oanda_candles(p)) == 0, off
        df = pd.DataFrame(
            {"time": [(NOW - timedelta(seconds=3 - i))
                      .strftime("%Y-%m-%dT%H:%M:%S") + off
                      for i in range(3)],
             "bid": [4000.0] * 3, "ask": [4000.3] * 3,
             "symbol": ["XAUUSD"] * 3})
        assert len(normalize_tick_frame(
            df, symbol="XAUUSD")) == 0, off
        cursor = (NOW - timedelta(hours=1)).strftime(
            "%Y-%m-%dT%H:%M:%S") + off
        assert poll_mod._cursor_or_none(cursor) is None, off
    # Real offsets still read.
    for off in ("+14:00", "-12:00", "+05:45", "Z"):
        p = _payload()
        for i, c in enumerate(p["candles"]):
            base = HOUR - timedelta(hours=5 - i)
            if off == "Z":
                c["time"] = base.strftime(
                    "%Y-%m-%dT%H:%M:%SZ")
            else:
                sign = 1 if off[0] == "+" else -1
                hh, mm = int(off[1:3]), int(off[4:6])
                local = base + sign * timedelta(
                    hours=hh, minutes=mm)
                c["time"] = local.strftime(
                    "%Y-%m-%dT%H:%M:%S") + off
        assert len(normalize_oanda_candles(p)) == 5, off


# --------------------------------------------- key dress twins

def test_squared_regional_dotless_key_dress_never_serves(
        tmp_path):
    for attr in ("\U0001f171\U0001f178\U0001f173",
                 "\U0001f1e7\U0001f1ee\U0001f1e9",
                 "b\u0131d"):
        tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
                "symbol": "XAUUSD", attr: 1.08}
        assert _valid_tick(tick, expected_symbol="XAUUSD") \
            is False, attr
        fake = FakeMT5()
        setattr(fake.tick, attr, 1.08)
        feed = _feed(fake)
        feed.connect()
        assert feed.tick() is None, attr
        p = _payload()
        p["candles"] = [_candle(i, **{attr: "1.08"})
                        for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, attr
        assert len(normalize_bars(
            _bars_frame(**{attr: 1.08}))) == 0, attr
        d = pd.DataFrame(
            {"time": [TS - 1, TS], "bid": [4000.0] * 2,
             "ask": [4000.3] * 2, "symbol": ["XAUUSD"] * 2,
             attr: [1.08] * 2})
        assert len(normalize_tick_frame(
            d, symbol="XAUUSD")) == 0, attr
        wt_tick = NS(bid=4000.0, ask=4000.3, time=TS,
                     symbol="XAUUSD")
        setattr(wt_tick, attr, 1.08)
        with pytest.raises(ValueError):
            tick_to_dict(wt_tick, expected_symbol="XAUUSD")


# --------------------------------------- composed honest flow

def test_composed_honest_feeds_still_flow(tmp_path):
    feed = _feed()
    assert feed.connect()[0] is True
    assert feed.tick()["symbol"] == "XAUUSD"
    assert len(feed.bars("H1", 5)) == 5
    assert feed.market_open()[0] is True
    assert feed.account_state()["balance"] == 1000.0
    assert feed.open_positions()[0]["ticket"] == 7
    assert len(normalize_oanda_candles(_payload())) == 5
    assert len(normalize_bars(_bars_frame())) == 5
    logger = TickLogger(str(tmp_path), symbol="XAUUSD")
    assert logger.log({"bid": 4000.0, "ask": 4000.3,
                       "time": NOW, "symbol": "XAUUSD",
                       **HONEST_EXTRAS}) is True
    logger.close()
    # Honest names in a status line are not redacted away.
    line = ("session_open=4000.0 pin_bar=1 "
            "token_count=42 ok")
    assert "session_open=4000.0" in _safe_text(line)
    assert "pin_bar=1" in oanda_mod._redact(line)
