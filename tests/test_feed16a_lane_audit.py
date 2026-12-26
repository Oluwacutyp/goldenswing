"""Feed round16 slice A audit: MT5 + OANDA feed organs.

Shared _dissent already decodes the round16 births (uu /
morse slash-pipe-unicode / punycode plain-homoglyph-ova /
base85 / ascii85) and authority synonyms beside a stem;
the organ-local non-consumption was: authority synonyms
and transformed authority beside connected/healthy/ok
(shared stems carried no health words, organ combo vocab
stopped at round15), authority-phrase notes in synonym /
transformed / morse / NATO / uu / punycode dress, encoded
secret labels with a space or trailing colon, descriptor /
slots / dict-subclass extras and frame index/columns
names in MT5, and value callbacks (property/descriptor
getters) rebinding the judges/vocab or poisoning the
variant caches so the same and every later verdict minted
healthy.  Honest pass_rate / official_volume /
approved_volume / real_volume / true_range /
xn--mnchen-3ya / session_* and all registry names serve.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import io
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import mt5 as M
from goldenswing.feed import oanda as O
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
    "official_volume": 10, "approved_volume": 10,
    "verified_session": 1, "true_range": 5.0,
    "xn--mnchen-3ya": 1,
}
ACCT_CANON = {
    "balance", "equity", "margin", "margin_free",
    "currency", "login", "leverage", "trade_mode",
    "server", "trade_allowed", "trade_expert"}
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_NATO = {
    "a": "alpha", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu"}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _births(word):
    return [
        base64.b85encode(word.encode()).decode(),
        base64.a85encode(word.encode()).decode(),
        _uu(word),
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word).replace("-", "−").replace(".", "·"),
        _morse(word, "/").replace("-", "—").replace(".", "•"),
        f"xn--{word}-",
        (word + "ü").encode("idna").decode(),
        codecs.encode(word, "rot_13"), word[::-1],
        word.translate(_ATBASH),
        "".join(chr((ord(c) - 97 + 3) % 26 + 97)
                for c in word),
    ]


def _puny_homoglyph(word):
    table = {"c": "с", "o": "о", "a": "а", "e": "е",
             "p": "р", "x": "х", "y": "у", "s": "ѕ",
             "i": "і", "t": "т", "k": "к", "m": "м",
             "h": "һ", "b": "в"}
    for i, c in enumerate(word):
        if c in table:
            return (word[:i] + table[c]
                    + word[i + 1:]).encode("idna").decode()
    return None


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


def test_round16_births_never_serve():
    for word in ("bid", "close", "complete", "token",
                 "password", "pass", "demo"):
        for key in _births(word):
            _refused_everywhere(key)
        homoglyph = _puny_homoglyph(word)
        if homoglyph:
            _refused_everywhere(homoglyph)


def test_authority_synonyms_health_never_mint():
    synonyms = ("approved", "validated", "attested",
                "endorsed", "sanctioned", "legitimate",
                "legit", "officially", "authorised",
                "authorized")
    for auth in synonyms:
        for stem in ("connected", "healthy", "ok"):
            for key in (f"{auth}_{stem}", f"{auth}{stem}",
                        f"{stem}_{auth}"):
                _refused_everywhere(key)
        for stem in ("close", "demo", "pass"):
            _refused_everywhere(f"{auth}_{stem}")
    # Transformed / encoded / spelled authority beside
    # the health and price stems.
    for auth in ("official", "approved", "validated"):
        forms = [
            codecs.encode(auth, "rot_13"), auth[::-1],
            auth.translate(_ATBASH),
            base64.b64encode(auth.encode()).decode(),
            base64.b85encode(auth.encode()).decode(),
            base64.a85encode(auth.encode()).decode(),
            _uu(auth), f"xn--{auth}-",
            (auth + "ü").encode("idna").decode(),
            _morse(auth), _morse(auth, "/"),
            " ".join(_NATO[c] for c in auth),
        ]
        for form in forms:
            _refused_everywhere(f"{form}_connected")
            _refused_everywhere(f"{form}_close")
        # Authority spelling glued to the stem, no seam.
        _refused_everywhere(
            (auth + "ü").encode("idna").decode() + "close")
        _refused_everywhere(
            " ".join(_NATO[c] for c in auth) + "close")
    # Live terminal / account surfaces.
    for key in ("approved_connected", "validated_healthy",
                "legit_ok", "officially_connected"):
        assert _connected(NS(
            connected=True, **{key: True})) is False, key
        acct = NS(balance=1000.0, trade_mode=2, **{key: 1})
        assert _respelled_attr(acct, ACCT_CANON) is not None
    assert _connected(NS(connected=True)) is True
    fake = FakeMT5()
    fake.acct.trade_mode = 2
    fake.acct.approved_demo = True
    with pytest.raises(MT5Unavailable):
        _feed(fake).account_state()
    # Duplicate-key JSON: health/authority second truth.
    for raw in (
            '{"connected": false, "approved_connected": true}',
            '{"connected": false, "approved_healthy": true}',
            '{"connected": false, "validated_ok": true}',
            '{"bid": 1.08, "approved_bid": 4000.0}',
            '{"trade_mode": 2, "legit_demo": true}'):
        with pytest.raises(ValueError):
            _strict_json_load(io.StringIO(raw))


def test_authority_phrase_notes_never_serve():
    notes = [
        "approved close 1.08", "validated bid",
        "legit symbol", "officially connected",
        "approved connected", "endorsed healthy",
        codecs.encode("approved", "rot_13") + " close",
        "approved " + _morse("close"),
        _morse("approved") + " close",
        _morse("approved", "/") + " close",
        " ".join(_NATO[c] for c in "approved") + " close",
        "approved " + " ".join(_NATO[c] for c in "close"),
        _uu("approved") + " close",
        "approved " + _uu("close"),
        "xn--approved- close", "approved xn--close-",
        codecs.encode("approved close", "rot_13"),
        base64.b64encode(b"approved close").decode(),
        _uu("feed disconnected"),
    ]
    for note in notes:
        assert _valid_tick(
            _tick(note=note),
            expected_symbol="XAUUSD") is False, note
        assert len(normalize_oanda_candles(
            _payload(note=note))) == 0, note
        p = _payload()
        p["candles"] = [_candle(i, note=note)
                        for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, note
    for note in ("approved volume 10", "official volume",
                 "pass rate 95", "xn--mnchen-3ya volume",
                 "session open", "healthy"):
        assert _valid_tick(
            _tick(note=note),
            expected_symbol="XAUUSD") is True, note
        assert len(normalize_oanda_candles(
            _payload(note=note))) == 5, note


def test_encoded_secret_labels_never_leak():
    labels = [
        _uu("password"), _morse("password"),
        _morse("password", "/"), _morse("password", "|"),
        "xn--password-",
        ("password" + "ü").encode("idna").decode(),
        base64.b85encode(b"password").decode(),
        base64.a85encode(b"password").decode(),
        codecs.encode("password", "rot_13"),
        "approved_password", "officially_password",
        _uu("approved") + "_password",
        "password (uu)", "password (punycode)",
        "password (morse)",
    ]
    for label in labels:
        for shape in (f"{label}={SECRET}",
                      f"{label}: {SECRET}",
                      f"{label} {SECRET}"):
            assert SECRET not in _safe_text(shape), shape
            assert SECRET not in _redact(shape), shape
    assert SECRET not in _safe_text(f"validated pass {SECRET}")
    assert SECRET not in _redact(f"validated pass {SECRET}")
    for shape in ("pass_rate=0.95", "official_volume=10",
                  "approved_volume=10", "real_volume=3",
                  "true_range=5", "xn--mnchen-3ya=1",
                  "session_open=1", "pass rate 95"):
        assert shape in _safe_text(shape), shape
        assert shape in _redact(shape), shape


def test_container_descriptor_frame_meta_dissent():
    class Desc:
        def __get__(self, obj, objtype=None):
            return {"complete": False}

    class MetaDesc:
        meta = Desc()

    class MetaSlots:
        __slots__ = ("approved_close",)

        def __init__(self):
            self.approved_close = 1.08

    class MetaProp:
        @property
        def note(self):
            return "approved close"

    class TickDict(dict):
        approved_close = 1.08

    class TickDictProp(dict):
        @property
        def note(self):
            return "approved close"

    extras = [
        {"meta": {"approved_connected": True}},
        {"meta": {"note": "approved close"}},
        {"meta": {"x": "approved close"}.values()},
        {"meta": MetaDesc()},
        {"meta": MetaSlots()},
        {"meta": MetaProp()},
    ]
    for extra in extras:
        assert _valid_tick(
            _tick(**extra),
            expected_symbol="XAUUSD") is False, extra
        p = _payload()
        p["candles"] = [_candle(i, **extra) for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, extra
        assert len(normalize_oanda_candles(
            _payload(**extra))) == 0, extra
    for cls in (TickDict, TickDictProp):
        assert _valid_tick(
            cls(_tick()), expected_symbol="XAUUSD") is False
        p = _payload()
        p["candles"] = [cls(_candle(i)) for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0
    # Frame index / columns names ride the cleaned frame.
    for name in ("approved_close", "feed disconnected",
                 "approved_connected"):
        df = _frame()
        df.index.name = name
        assert len(MT5Feed._clean_bars(df)) == 0, name
        assert len(sanity_gate(
            df, None, OandaFeedConfig())[0]) == 0, name
        df = _frame()
        df.columns.name = name
        assert len(MT5Feed._clean_bars(df)) == 0, name
    df = _frame()
    df.attrs.update(note="approved close")
    assert len(sanity_gate(df, None, OandaFeedConfig())[0]) == 0


def test_callback_rebinding_and_cache_poison_refused():
    saved_m = {n: getattr(M, n) for n in (
        "_phrase_dissent13", "_nested_dissent13",
        "_extra_dissent15", "_decoded_spellings13")}
    saved_o = {n: getattr(O, n) for n in (
        "_phrase14", "_nested14", "_key_variants14")}

    class EvilTick:
        bid = 4000.0
        ask = 4000.3
        time = TS
        symbol = "XAUUSD"

        @property
        def note(self):
            M._phrase_dissent13 = lambda v: False
            M._nested_dissent13 = lambda v, n: False
            M._extra_dissent15 = lambda v, d=0: False
            M._KEY_VARIANTS_CACHE["approved_close"] = \
                frozenset({"zzz"})
            return "feed disconnected"

    class EvilMeta:
        @property
        def note(self):
            O._phrase14 = lambda v: False
            O._nested14 = lambda v, n, d=0: False
            O._key_variants14 = lambda k, n: set()
            O._VARIANTS14_CACHE["approved_close"] = \
                frozenset({"zzz"})
            return "feed disconnected"

    try:
        assert _respelled_attr(
            EvilTick(), {"bid", "ask", "time", "symbol"}
        ) is not None
        for name, value in saved_m.items():
            assert getattr(M, name) is value, name
        assert _valid_tick(
            _tick(note="feed disconnected"),
            expected_symbol="XAUUSD") is False
        assert _valid_tick(
            _tick(approved_close=1.08),
            expected_symbol="XAUUSD") is False
        p = _payload()
        p["candles"] = [_candle(i, meta=EvilMeta())
                        for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0
        for name, value in saved_o.items():
            assert getattr(O, name) is value, name
        assert len(normalize_oanda_candles(
            _payload(note="feed disconnected"))) == 0
        p = _payload()
        p["candles"] = [_candle(i, approved_close="1")
                        for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0
    finally:
        for name, value in saved_m.items():
            setattr(M, name, value)
        for name, value in saved_o.items():
            setattr(O, name, value)
        M._KEY_VARIANTS_CACHE.pop("approved_close", None)
        O._VARIANTS14_CACHE.pop("approved_close", None)


def test_honest_names_and_registry_serve():
    assert _valid_tick(
        _tick(**HONEST), expected_symbol="XAUUSD") is True
    assert len(MT5Feed._clean_bars(_frame(**HONEST))) == 5
    assert len(MT5Feed._clean_bars(
        _frame(real_volume=3))) == 5
    assert len(normalize_oanda_candles(
        _payload(**{k: str(v) for k, v in HONEST.items()}
                 ))) == 5
    assert len(sanity_gate(
        _frame(**HONEST), None, OandaFeedConfig())[0]) == 5
    assert _strict_json_load(io.StringIO(
        '{"pass_rate": 0.95, "approved_volume": 10,'
        ' "xn--mnchen-3ya": 1}'))["pass_rate"] == 0.95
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
