"""Feed round15 slice A audit: MT5 + OANDA feed organs.

Round15 dress in feed/_dissent.py (chunked base64/hex/
base32/base32hex, NATO phonetic, braille cells, forged-
authority official/verified stems, pass/pwd secret dress)
must actually be consumed by both organs on every surface:
tick dict, live tick/account objects, bars frame, OANDA
candle/payload, sanity gate, duplicate-key JSON and the
redactors.  Fresh gaps past the shared dress: bare/encoded
pass served everywhere, OANDA served pwd/passcode/forged-
demo/actual_price, official_connected minted connected,
callable (callback) extras and descriptor-object meta were
dropped whole, OANDA nested mappingproxy/deque dissent
served, sanity_gate retained twin columns, and honest
pass_rate/pwd_index telemetry was over-redacted.  Honest
pass_rate/pwd_index/pwd_changed_at, official_volume,
verified_session, true_range, session_*/pin_bar/token_count
and all 139 registry names must serve whole.
"""
from __future__ import annotations

import base64
import io
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed.mt5 import (
    MT5Feed,
    MT5FeedConfig,
    MT5Unavailable,
    _connected,
    _respelled_attr,
    _safe_text,
    _strict_json_load,
    _valid_tick,
)
from goldenswing.feed.oanda import (
    OandaFeedConfig,
    _redact,
    normalize_oanda_candles,
    sanity_gate,
)

TS = int(time.time())
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)
_SECRET_PARTS = ("Zx9", "Qw8", "Er7", "Ty6", "Ui5", "Op4")
SECRET = "".join(_SECRET_PARTS)
HONEST = {
    "session_open": 3999.0, "pin_bar": 1, "token_count": 42,
    "fencing_token": 7, "margin_used": 10.0,
    "currency_pair": "XAUUSD", "pass_rate": 0.95,
    "pwd_index": 3, "pwd_changed_at": "2026-01-01",
    "official_volume": 10, "verified_session": 1,
    "true_range": 5.0,
}
ACCT_CANON = {
    "balance", "equity", "margin", "margin_free",
    "currency", "login", "leverage", "trade_mode",
    "server", "trade_allowed", "trade_expert"}
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
_NATO = {
    "a": "alpha", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "i": "india", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "s": "sierra", "t": "tango"}


def _braille(word):
    return "".join(_BRAILLE[c] for c in word)


def _nato(word, sep=" "):
    return sep.join(_NATO[c] for c in word)


def _chunk(text, n=2, sep=" "):
    return sep.join(text[i:i + n]
                    for i in range(0, len(text), n))


def _dress(word):
    """Round15 spellings of one stem."""
    b64 = base64.b64encode(word.encode()).decode()
    b32 = base64.b32encode(word.encode()).decode()
    b32h = base64.b32hexencode(word.encode()).decode()
    out = [
        _chunk(b64), _chunk(b64, 3, "-"), _chunk(b64, 2, "\n"),
        _chunk(word.encode().hex(), 2, "-"),
        _chunk(b32.rstrip("="), 4, "-"),
        _chunk(b32h.rstrip("="), 4, "-"),
        _braille(word),
    ]
    if all(c in _NATO for c in word):
        out += [_nato(word), _nato(word, "-"),
                _nato(word, "_"), _nato(word, "")]
    return out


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
        last = TS // 3600 * 3600 - 3600
        self.rates = [
            {"time": last - (119 - i) * 3600, "open": 4000.0,
             "high": 4005.0, "low": 3995.0, "close": 4001.0,
             "tick_volume": 10, "real_volume": 0, "spread": 24}
            for i in range(120)]
        self.tick = NS(bid=3719.9, ask=3720.1, time=TS,
                       time_msc=TS * 1000, volume=1,
                       volume_real=0, symbol="XAUUSDm")
        self.info = NS(point=0.01, digits=2, trade_mode=4,
                       visible=True, select=True,
                       name="XAUUSDm",
                       trade_contract_size=100.0,
                       margin_initial=0.0)
        self.acct = NS(login=123, server="S", balance=1000.0,
                       equity=1000.0, margin=0.0,
                       margin_free=1000.0, currency="USD",
                       leverage=100, trade_mode=0)
        self.positions = [NS(
            ticket=7, type=1, volume=0.01, price_open=3719.9,
            price_current=3720.0, sl=3730.6, tp=3696.2,
            symbol="XAUUSDm", magic=1,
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
        return [NS(name="XAUUSDm")]

    def symbol_info(self, symbol):
        return self.info

    def symbol_info_tick(self, symbol):
        return self.tick

    def copy_rates_from_pos(self, symbol, tf, pos, count):
        return self.rates

    def copy_rates_range(self, symbol, tf, start, end):
        return self.rates

    def positions_get(self, symbol=None):
        return self.positions

    def last_error(self):
        return (0, "ok")


def _feed(fake=None):
    return MT5Feed(
        MT5FeedConfig(max_fetch_retries=1,
                      max_connect_attempts=1,
                      symbol="XAUUSDm"),
        mt5_module=fake or FakeMT5())


def _tick(**extra):
    tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
            "symbol": "XAUUSD"}
    tick.update(extra)
    return tick


def _frame(**extra):
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    df = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    for k, v in extra.items():
        df[k] = v
    return df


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


def _refused_everywhere(key):
    assert _valid_tick(
        _tick(**{key: 1.08}),
        expected_symbol="XAUUSD") is False, key
    assert len(MT5Feed._clean_bars(
        _frame(**{key: 1.08}))) == 0, key
    p = _payload()
    p["candles"] = [_candle(i, **{key: "1.08"})
                    for i in range(5)]
    assert len(normalize_oanda_candles(p)) == 0, key
    assert len(normalize_oanda_candles(
        _payload(**{key: "1.08"}))) == 0, key
    assert len(sanity_gate(
        _frame(**{key: 1.08}), None,
        OandaFeedConfig())[0]) == 0, key


def test_chunked_nato_braille_dissent_never_serves():
    for word in ("bid", "close", "complete", "symbol",
                 "token", "password", "pass", "pwd",
                 "tradeable"):
        for key in _dress(word):
            _refused_everywhere(key)


def test_forged_authority_pass_pwd_demo_never_serves():
    keys = [
        "pass", "pwd", "passcode", "pass_code",
        "official_close", "officialclose", "verified_close",
        "canonical_bid", "real_symbol", "true_close",
        "actual_price", "certified_complete",
        "trusted_token", "official_password", "official_pass",
        "verified_pwd", "genuine_demo", "official_demo",
        "verified_demo", "canonical_demo",
        "official_connected", "verified_connected",
        "official_healthy", "trusted_complete",
        "official Y2xv c2U=", "official-close",
        "close_official", "official" + _braille("close"),
        "verified " + _braille("close"),
        "official " + _nato("close"),
    ]
    for key in keys:
        _refused_everywhere(key)
    # Live tick / account / terminal surfaces.
    for key in ("official_pass", "official_connected",
                "pass"):
        fake = FakeMT5()
        setattr(fake.tick, key, 1.08)
        feed = _feed(fake)
        feed.connect()
        assert feed.tick() is None, key
        acct = NS(balance=1000.0, trade_mode=2,
                  **{key: 1.08})
        assert _respelled_attr(acct, ACCT_CANON) is not None, \
            key
    assert _connected(NS(
        connected=True, official_connected=True)) is False
    assert _connected(NS(
        connected=True, verified_healthy=True)) is False
    assert _connected(NS(connected=True)) is True
    fake = FakeMT5()
    fake.acct.trade_mode = 2
    fake.acct.official_demo = True
    with pytest.raises(MT5Unavailable):
        _feed(fake).account_state()
    # Duplicate-key JSON in the round15 spellings.
    for raw in (
            '{"bid": 1.08, "official_bid": 4000.0}',
            '{"close": 1.08, "Y2xv c2U=": 4000.0}',
            '{"complete": false, "verified_complete": true}',
            '{"pass": "x"}', '{"official_pass": "x"}'):
        with pytest.raises(ValueError):
            _strict_json_load(io.StringIO(raw))


def test_container_callback_descriptor_dissent():
    class MetaObj:
        def __init__(self):
            self.official_close = 1.08

        @property
        def note(self):
            return "healthy"

    extras = [
        {"meta": {"official_close": 1.08}},
        {"meta": {"pass": SECRET}},
        {"meta": {"pwd": SECRET}},
        {"meta": {"official_pass": SECRET}},
        {"meta": MappingProxyType({"complete": False})},
        {"meta": deque([{"complete": False}])},
        {"meta": MetaObj()},
        {"meta": lambda: {"complete": False}},
        {"callback": lambda: {"complete": False}},
        {"on_tick": lambda: None},
        {"note": "official close 1.08"},
        {"note": "verified close"},
    ]
    for extra in extras:
        assert _valid_tick(
            _tick(**extra),
            expected_symbol="XAUUSD") is False, extra
        p = _payload()
        p["candles"] = [_candle(i, **extra) for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, extra


def test_pass_pwd_secret_dress_never_leaks():
    shapes = [
        f"pass {SECRET}", f"pwd {SECRET}",
        f"pass={SECRET}", f"pwd={SECRET}",
        f"pass: {SECRET}", f"pwd is {SECRET}",
        f"passcode={SECRET}", f"official_pass={SECRET}",
        f"verified pwd={SECRET}",
        f"password (nato): {SECRET}",
        f"password (braille): {SECRET}",
        f"password (chunked): {SECRET}",
        f"password (base32hex): {SECRET}",
    ]
    for shape in shapes:
        assert SECRET not in _safe_text(shape), shape
        assert SECRET not in _redact(shape), shape
    # Honest telemetry survives the redactors whole.
    for shape in ("pass_rate=0.95", "pwd_index=3",
                  "pwd_changed_at=2026-01-01",
                  "pass rate 95", "official_volume=10",
                  "true_range=5", "pin_bar=1",
                  "token_count=42"):
        assert shape in _safe_text(shape), shape
        assert shape in _redact(shape), shape


def test_honest_names_and_registry_serve():
    assert _valid_tick(
        _tick(**HONEST), expected_symbol="XAUUSD") is True
    assert len(MT5Feed._clean_bars(_frame(**HONEST))) == 5
    assert len(normalize_oanda_candles(
        _payload(**{k: str(v) for k, v in HONEST.items()}
                 ))) == 5
    assert len(sanity_gate(
        _frame(**HONEST), None, OandaFeedConfig())[0]) == 5
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert _valid_tick(
            _tick(**{name: 1.0}),
            expected_symbol="XAUUSD") is True, name
        assert len(MT5Feed._clean_bars(
            _frame(**{name: 1.0}))) == 5, name
        assert len(normalize_oanda_candles(
            _payload(**{name: "1"}))) == 5, name


def test_composed_honest_feed_still_flows():
    feed = _feed()
    assert feed.connect()[0] is True
    assert feed.tick()["bid"] == 3719.9
    assert len(feed.bars("H1", 5)) == 5
    assert feed.account_state()["trade_mode"] == 0
    assert feed.open_positions()[0]["ticket"] == 7
    assert len(normalize_oanda_candles(_payload())) == 5
    assert len(sanity_gate(
        _frame(), None, OandaFeedConfig())[0]) == 5
