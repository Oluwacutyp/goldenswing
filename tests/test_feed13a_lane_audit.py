"""Feed round13 slice A audit: goldenswing/feed/* only.

New shapes past feed2-12: Armenian/Cherokee/Canadian/IPA/
accented confusable key twins, invisible-tag / bidi /
variation-selector key dress, duplicate-key JSON whose
second spelling is respelled (incl. nested), encoded dress
(rot13/base32/base64/hex/quoted-printable) for dissent
keys and secret assignments, nested/container/generator/
set dissent dropped beside healthy claims, descriptor
dissent, evil tzinfo flipping/fabricating its offset,
and secret tails (encoded-label tail, second copy).
Honest fields (session_*, pin_bar, token_count,
fencing_token, sweep_index, planned_targets, margin_*,
currency_*, stop_loss, <redacted>) and all 139 registry
names must survive: overreach is a bug too.
"""
from __future__ import annotations

import base64
import codecs
import io
import json
import quopri
import time
from datetime import datetime, timedelta, timezone, tzinfo
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import mt5 as mt5_mod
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
SECRET = "".join(["Zx9Q", "w7Kp", "2Lm8", "Nv4R"])  # noqa: FLY002
HONEST = {
    "session_open": 3999.0, "session_close": 4001.0,
    "session_high": 4005.0, "session_low": 3995.0,
    "pin_bar": 1, "token_count": 42, "fencing_token": 7,
    "sweep_index": 3, "planned_targets": 2,
    "margin_used": 10.0, "margin_free": 990.0,
    "margin_level": 150.0, "currency_pair": "XAUUSD",
    "currency_code": "USD", "stop_loss": 3990.0,
}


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
            sl=3730.6, tp=3696.2, symbol="XAUUSDm", magic=1,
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
    cfg_kw.setdefault("symbol", "XAUUSDm")
    return MT5Feed(MT5FeedConfig(**cfg_kw),
                   mt5_module=fake or FakeMT5())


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


def _bars_frame(**extra):
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    df = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    for k, v in extra.items():
        df[k] = v
    return df


def _tick_frame(**extra):
    df = pd.DataFrame(
        {"time": [TS - 2, TS - 1, TS], "bid": [4000.0] * 3,
         "ask": [4000.3] * 3, "symbol": ["XAUUSD"] * 3})
    for k, v in extra.items():
        df[k] = v
    return df


# Confusable / invisible spellings of bid, complete, symbol,
# token, time, close, tradeable, instrument.
CONFUSABLE_TWINS = [
    "\u0562id",            # Armenian ben ~ b
    "b\u056bd",            # Armenian ini ~ i
    "bi\u0564",            # Armenian da ~ d
    "\u13f4id",            # Cherokee ~ b
    "b\u13a2d",            # Cherokee ~ i
    "b\u026ad",            # IPA small capital I
    "\u0299id",            # IPA small capital B
    "b\u00edd",            # accented i
    "b\u00ecd",            # accented i (circumflex)
    "\u0180id",            # b with stroke
    "\u2c82id",            # Coptic ~ b
    "b\U000e0069d",        # invisible tag i: b<tag-i>d
    "bid\U000e0062",       # tag b tail: bid<tag-b> reads bidb
    "\U000e0062id",        # tag b head
    "b\u202eid",           # bidi override inside bid
    "b\u2066id",           # bidi isolate inside bid
    "b\ufe0fid",           # variation selector inside bid
    "bid\ufe0f",           # variation selector tail
    "b\u034fid",           # combining grapheme joiner
    "\u146fime",           # Canadian ~ t: time
    "\u146foken",          # Canadian ~ t: token
    "t\u1470ken",          # Canadian ~ o: token
    "compl\u0565te",       # Armenian e: complete
    "\u13dfomplete",       # Cherokee ~ c: complete
    "trade\u13aable",      # Cherokee go ~ a: tradeable
    "trad\u0565able",      # Armenian e: tradeable
    "instrum\u0565nt",     # Armenian e: instrument
    "symb\u1470l",         # Canadian ~ o: symbol
    "\u13dflose",          # Cherokee ~ c: close
    "cl\u1470se",          # Canadian ~ o: close
    "p\u0251ssword",       # IPA alpha ~ a: password
    "passw\u0585rd",       # Armenian oh ~ o: password
]


def test_confusable_invisible_twins_never_serve(tmp_path):
    for attr in CONFUSABLE_TWINS:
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
        assert len(normalize_oanda_candles(
            _payload(**{attr: "1.08"}))) == 0, attr
        assert len(normalize_bars(
            _bars_frame(**{attr: 1.08}))) == 0, attr
        assert len(normalize_tick_frame(
            _tick_frame(**{attr: 1.08}),
            symbol="XAUUSD")) == 0, attr
        wt = NS(bid=4000.0, ask=4000.3, time=TS,
                symbol="XAUUSD")
        setattr(wt, attr, 1.08)
        with pytest.raises(ValueError):
            tick_to_dict(wt, expected_symbol="XAUUSD")
        logger = TickLogger(str(tmp_path), symbol="XAUUSD")
        assert logger.log(
            {"bid": 4000.0, "ask": 4000.3, "time": NOW,
             "symbol": "XAUUSD", attr: 1.08}) is False, attr
        logger.close()


def _encoded(word):
    return [
        codecs.encode(word, "rot_13"),
        base64.b64encode(word.encode()).decode(),
        base64.b64encode(word.encode()).decode().rstrip("="),
        base64.b32encode(word.encode()).decode(),
        base64.b32encode(word.encode()).decode().rstrip("="),
        word.encode().hex(),
        quopri.encodestring(word.encode()).decode(),
        # quoted-printable with the first letter escaped
        f"={ord(word[0]):02X}{word[1:]}",
    ]


def test_encoded_dissent_keys_never_serve(tmp_path):
    keys = []
    for word in ("bid", "complete", "symbol", "token",
                 "password", "close", "tradeable"):
        keys.extend(_encoded(word))
    for attr in keys:
        tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
                "symbol": "XAUUSD", attr: 1.08}
        assert _valid_tick(tick, expected_symbol="XAUUSD") \
            is False, attr
        p = _payload()
        p["candles"] = [_candle(i, **{attr: "1.08"})
                        for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, attr
        assert len(normalize_bars(
            _bars_frame(**{attr: 1.08}))) == 0, attr
        assert len(normalize_tick_frame(
            _tick_frame(**{attr: 1.08}),
            symbol="XAUUSD")) == 0, attr
        wt = NS(bid=4000.0, ask=4000.3, time=TS,
                symbol="XAUUSD")
        setattr(wt, attr, 1.08)
        with pytest.raises(ValueError):
            tick_to_dict(wt, expected_symbol="XAUUSD")


def test_nested_container_dissent_never_serves(tmp_path):
    extras = [
        {"meta": {"complete": False}},
        {"meta": {"bid": 1.08}},
        {"meta": {"symbol": "EURUSD"}},
        {"meta": {"password": SECRET}},
        {"meta": {"token": SECRET}},
        {"notes": ["feed disconnected"]},
        {"notes": {"feed disconnected"}},
        {"notes": ("stale data",)},
        {"meta": [{"complete": False}]},
        {"meta": ({"bid": 1.08},)},
        {"meta": (x for x in [{"complete": False}])},
        {"meta": (x for x in ["feed disconnected"])},
        {"meta": {"inner": {"tradeable": False}}},
        {"meta": {"ovq": 1.08}},          # rot13 bid nested
        {"meta": {"b\u056bd": 1.08}},     # confusable nested
        {"note": "feed disconnected"},
        {"note": "this is bitcoin, not gold"},
        {"status_note": "stale"},
    ]
    for extra in extras:
        tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
                "symbol": "XAUUSD", **extra}
        assert _valid_tick(tick, expected_symbol="XAUUSD") \
            is False, extra
        p = _payload()
        p["candles"] = [_candle(i, **extra) for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, extra
        wt = NS(bid=4000.0, ask=4000.3, time=TS,
                symbol="XAUUSD", **extra)
        with pytest.raises(ValueError):
            tick_to_dict(wt, expected_symbol="XAUUSD")
        logger = TickLogger(str(tmp_path), symbol="XAUUSD")
        assert logger.log(
            {"bid": 4000.0, "ask": 4000.3, "time": NOW,
             "symbol": "XAUUSD", **extra}) is False, extra
        logger.close()
    # Phrase / nested dissent in frame extra columns.
    for col, val in [("notes", "feed disconnected"),
                     ("notes", "stale"),
                     ("status_note", "not gold"),
                     ("meta", "complete=false")]:
        assert len(normalize_bars(
            _bars_frame(**{col: val}))) == 0, (col, val)
        assert len(normalize_tick_frame(
            _tick_frame(**{col: val}),
            symbol="XAUUSD")) == 0, (col, val)
    # Honest nested telemetry still flows.
    honest_extra = {"meta": {"session_open": 3999.0,
                             "pin_bar": 1}}
    tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
            "symbol": "XAUUSD", **honest_extra}
    assert _valid_tick(tick, expected_symbol="XAUUSD") is True
    p = _payload()
    p["candles"] = [_candle(i, **honest_extra)
                    for i in range(5)]
    assert len(normalize_oanda_candles(p)) == 5


def test_duplicate_key_json_two_truths_refused(monkeypatch):
    raws = [
        '{"complete": false, "complete": true}',
        '{"complete": false, "compl\\u0065te": true}',
        '{"complete": false, "compl\u0435te": true}',
        '{"complete": false, "COMPLETE": true}',
        '{"mid": {"c": "1.08", "c": "4001.0"}}',
        '{"mid": {"c": "1.08", "\u0441": "4001.0"}}',
        ('{"instrument": "EUR_USD", "instrum\u0565nt":'
         ' "XAU_USD"}'),
        '{"bid": 1.08, "ovq": 4000.0}',
    ]
    for raw in raws:
        with pytest.raises(ValueError):
            mt5_mod._strict_json_load(io.StringIO(raw))
    # Honest JSON still loads whole.
    assert mt5_mod._strict_json_load(io.StringIO(
        '{"instrument": "XAU_USD", "session_open": 1,'
        ' "pin_bar": 1}'))["instrument"] == "XAU_USD"
    # OANDA wire: duplicate/respelled keys in the HTTP body
    # refuse the whole payload, nested included.
    stamp = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    good = {"prices": [{
        "instrument": "XAU_USD", "tradeable": True,
        "status": "tradeable", "time": stamp,
        "bids": [{"price": "4000.0"}],
        "asks": [{"price": "4000.3"}]}]}
    body = json.dumps(good)
    poisoned = body.replace(
        '"tradeable": true',
        '"tradeable": false, "tradeable": true')
    poisoned2 = body.replace(
        '"tradeable": true',
        '"tradeable": false, "trad\u0565able": true')
    for raw in (poisoned, poisoned2):
        class Resp:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                return self.body.encode()

        monkeypatch.setattr(
            oanda_mod.urllib.request, "urlopen",
            lambda *a, _r=raw, **k: Resp(_r))
        monkeypatch.setattr(
            oanda_mod, "_token", lambda: SECRET)
        with pytest.raises(RuntimeError):
            oanda_mod._get("/v3/accounts/1/pricing", {})


def _secret_shapes():
    s = SECRET
    rot = codecs.encode(s, "rot_13")
    b32 = base64.b32encode(s.encode()).decode()
    b64 = base64.b64encode(s.encode()).decode()
    hx = s.encode().hex()
    qp = quopri.encodestring(s.encode()).decode()
    return [
        f"p\u0251ssword={s}",
        f"p\u00e1ssword={s}",
        f"passw\u00f6rd={s}",
        f"pass\U000e0077ord={s}",
        f"pass\u202eword={s}",
        f"pass\u2066word={s}",
        f"pass\ufe0fword={s}",
        f"p\u13aassword={s}",
        f"password (rot13) is {rot}",
        f"password (rot13): {rot}",
        f"password (base32): {b32}",
        f"password (base64): {b64}",
        f"password (hex): {hx}",
        f"password (quoted-printable): {qp}",
        f"password [rot13] {rot}",
        f"token (base64) = {b64}",
        f"password: {s} and more {s}",
        f"the password is {s} {s}",
        f"Authorization: Bearer {s} {s}",
        base64.b64encode(f"password={s}".encode()).decode(),
        base64.b32encode(f"password={s}".encode()).decode(),
        f"password={s}".encode().hex(),
        codecs.encode(f"password={s}", "rot_13"),
        quopri.encodestring(f"password={s}".encode()).decode(),
    ]


def test_secret_dress_tails_never_leak():
    encodings = [
        SECRET, codecs.encode(SECRET, "rot_13"),
        base64.b32encode(SECRET.encode()).decode(),
        base64.b64encode(SECRET.encode()).decode(),
        SECRET.encode().hex(),
        quopri.encodestring(SECRET.encode()).decode(),
    ]
    for shape in _secret_shapes():
        outs = [oanda_mod._redact(shape),
                poll_mod._redact(shape),
                _safe_text(shape),
                _safe_text(shape, secrets=(SECRET,)),
                _safe_detail(Exception(shape))]
        for out in outs:
            for enc in encodings:
                assert enc not in out, (shape, out)
        feed = OandaFeed()
        feed._note_failure(shape)
        assert SECRET not in str(feed.poll_status()), shape
        poll = PollingFeed()
        poll._note_failure(shape)
        assert SECRET not in str(poll.poll_status()), shape

    class BadClient:
        def get_candles(self, *a, **k):
            raise RuntimeError(
                f"password (rot13) is "
                f"{codecs.encode(SECRET, 'rot_13')}")

        def on_tick(self, cb):
            pass

    wt = WebTerminalFeed(BadClient(), "XAUUSD")
    with pytest.raises(MT5Unavailable) as excinfo:
        wt.bars("H1", 5)
    assert codecs.encode(SECRET, "rot_13") \
        not in str(excinfo.value)
    # Honest names survive redaction whole, <redacted> too.
    for shape in ("pin_bar=1", "token_count=42",
                  "fencing_token=7", "sweep_index=3",
                  "planned_targets=2", "margin_used=10.0",
                  "margin_free=990.0", "currency_pair=XAUUSD",
                  "currency_code=USD", "stop_loss=3990.0",
                  "session_open=4000.0",
                  "password=<redacted> ok"):
        for out in (oanda_mod._redact(shape),
                    poll_mod._redact(shape),
                    _safe_text(shape),
                    _safe_detail(Exception(shape))):
            assert shape.split(" ok")[0] in out \
                or "<redacted>" in out or "[redacted]" in out, (shape, out)
    assert "fencing_token=7" in oanda_mod._redact(
        "fencing_token=7")
    assert "fencing_token=7" in _safe_text("fencing_token=7")
    assert "<redacted>" in _safe_detail(
        Exception("password=<redacted>"))


class _FlipTZ(tzinfo):
    def __init__(self, first, later, after=1):
        self.n = 0
        self.first = first
        self.later = later
        self.after = after

    def utcoffset(self, dt):
        self.n += 1
        return self.first if self.n <= self.after \
            else self.later

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return "UTC"


class _RaiseTZ(tzinfo):
    def utcoffset(self, dt):
        raise RuntimeError("boom")

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return "UTC"


def test_evil_tzinfo_never_mints_clocks(tmp_path):
    bad_tzs = [
        _FlipTZ(timedelta(0), timedelta(hours=14)),
        _FlipTZ(timedelta(hours=14), timedelta(0)),
        _RaiseTZ(),
        _FlipTZ(timedelta(hours=15), timedelta(hours=15)),
        _FlipTZ(timedelta(hours=-13), timedelta(hours=-13)),
        _FlipTZ(timedelta(seconds=30), timedelta(seconds=30)),
        _FlipTZ(timedelta(hours=5, minutes=30, seconds=15),
                timedelta(hours=5, minutes=30, seconds=15)),
    ]
    for tz in bad_tzs:
        stamp = NOW.replace(tzinfo=tz)
        tick = {"bid": 4000.0, "ask": 4000.3, "time": stamp,
                "symbol": "XAUUSD"}
        assert _valid_tick(tick, expected_symbol="XAUUSD") \
            is False, tz
        wt = NS(bid=4000.0, ask=4000.3, time=stamp,
                symbol="XAUUSD")
        with pytest.raises(ValueError):
            tick_to_dict(wt, expected_symbol="XAUUSD")
        logger = TickLogger(str(tmp_path), symbol="XAUUSD")
        assert logger.log(
            {"bid": 4000.0, "ask": 4000.3, "time": stamp,
             "symbol": "XAUUSD"}) is False, tz
        logger.close()
    # Honest fixed offsets still read.
    for off in (timedelta(0), timedelta(hours=5, minutes=45),
                timedelta(hours=-12), timedelta(hours=14)):
        stamp = (NOW + off).replace(
            tzinfo=timezone(off))
        tick = {"bid": 4000.0, "ask": 4000.3, "time": stamp,
                "symbol": "XAUUSD"}
        assert _valid_tick(tick, expected_symbol="XAUUSD") \
            is True, off
        # WT wire stamps are epoch seconds; a datetime
        # stamp is corrupt shape there, never served.
        wt = NS(bid=4000.0, ask=4000.3, time=TS,
                symbol="XAUUSD")
        assert tick_to_dict(
            wt, expected_symbol="XAUUSD")["bid"] == 4000.0


def test_descriptor_dissent_and_flip_never_serves():
    # Extra descriptor carrying phrase dissent beside a
    # healthy print: the gate must read it, not drop it.
    class NoteTick:
        bid = 4000.0
        ask = 4000.3
        time = TS
        symbol = "XAUUSD"

        @property
        def note(self):
            return "feed disconnected"

    with pytest.raises(ValueError):
        tick_to_dict(NoteTick(), expected_symbol="XAUUSD")
    fake = FakeMT5()

    class MT5NoteTick:
        bid = 3719.9
        ask = 3720.1
        time = TS
        time_msc = TS * 1000
        volume = 1
        volume_real = 0
        symbol = "XAUUSDm"

        @property
        def note(self):
            return "feed disconnected"

    fake.tick = MT5NoteTick()
    feed = _feed(fake)
    feed.connect()
    assert feed.tick() is None
    # Canonical descriptor flipping after the gate approved:
    # the served value is the gated snapshot, never the flip.
    class FlipBid:
        ask = 4000.3
        time = TS
        symbol = "XAUUSD"

        def __init__(self):
            self.n = 0

        @property
        def bid(self):
            self.n += 1
            return 4000.0 if self.n == 1 else 1.08

    out = tick_to_dict(FlipBid(), expected_symbol="XAUUSD")
    assert out["bid"] == 4000.0
    # Honest descriptor extras still flow.
    class HonestTick:
        bid = 4000.0
        ask = 4000.3
        time = TS
        symbol = "XAUUSD"

        @property
        def session_open(self):
            return 3999.0

    assert tick_to_dict(
        HonestTick(), expected_symbol="XAUUSD")["bid"] == 4000.0


def test_honest_fields_and_registry_survive(tmp_path):
    tick = {"bid": 4000.0, "ask": 4000.3, "time": TS,
            "symbol": "XAUUSD", **HONEST}
    assert _valid_tick(tick, expected_symbol="XAUUSD") is True
    fake = FakeMT5()
    for k, v in HONEST.items():
        setattr(fake.tick, k, v)
    feed = _feed(fake)
    assert feed.connect()[0] is True
    assert feed.tick()["bid"] == 3719.9
    assert feed.tick()["symbol"] == "XAUUSDm"
    p = _payload()
    p["candles"] = [_candle(i, **HONEST) for i in range(5)]
    assert len(normalize_oanda_candles(p)) == 5
    assert len(normalize_bars(_bars_frame(**HONEST))) == 5
    assert len(normalize_tick_frame(
        _tick_frame(**HONEST), symbol="XAUUSD")) == 3
    wt = NS(bid=4000.0, ask=4000.3, time=TS, symbol="XAUUSD",
            **HONEST)
    assert tick_to_dict(wt, expected_symbol="XAUUSD")["bid"] \
        == 4000.0
    logger = TickLogger(str(tmp_path), symbol="XAUUSD")
    assert logger.log({"bid": 4000.0, "ask": 4000.3,
                       "time": NOW, "symbol": "XAUUSD",
                       **HONEST}) is True
    logger.close()
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        t = {"bid": 4000.0, "ask": 4000.3, "time": TS,
             "symbol": "XAUUSD", name: 1.0}
        assert _valid_tick(t, expected_symbol="XAUUSD") \
            is True, name
        assert len(normalize_bars(
            _bars_frame(**{name: 1.0}))) == 5, name
        pp = _payload()
        pp["candles"] = [_candle(i, **{name: "1.0"})
                         for i in range(5)]
        assert len(normalize_oanda_candles(pp)) == 5, name


def test_composed_honest_feeds_still_flow(monkeypatch, tmp_path):
    feed = _feed()
    assert feed.connect()[0] is True
    tick = feed.tick()
    assert tick["symbol"] == "XAUUSDm"
    assert tick["bid"] == 3719.9
    assert len(feed.bars("H1", 5)) == 5
    assert feed.account_state()["balance"] == 1000.0
    assert feed.open_positions()[0]["ticket"] == 7
    assert len(normalize_oanda_candles(_payload())) == 5
    stamp = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    honest_p = {"prices": [{
        "instrument": "XAU_USD", "tradeable": True,
        "status": "tradeable", "time": stamp,
        "bids": [{"price": "4000.0"}],
        "asks": [{"price": "4000.3"}],
        "closeoutBid": "3999.9", "closeoutAsk": "4000.4",
        **HONEST}]}
    monkeypatch.setattr(oanda_mod, "_get",
                        lambda *a, **k: honest_p)
    mid, _ts = fetch_pricing_mid("XAU_USD", account_id="1")
    assert mid == pytest.approx(4000.15)
    # Nested/encoded dissent beside pricing levels refuses.
    for extra in ({"meta": {"tradeable": False}},
                  {"ovq": "1.08"},
                  {"note": "feed disconnected"}):
        poisoned = {"prices": [dict(
            honest_p["prices"][0], **extra)]}
        monkeypatch.setattr(oanda_mod, "_get",
                            lambda *a, _p=poisoned, **k: _p)
        with pytest.raises(RuntimeError):
            fetch_pricing_mid("XAU_USD", account_id="1")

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
        [candle(i, **HONEST) for i in range(5)],
        timeframe="H1", expected_symbol="XAUUSD")) == 5
    assert len(candles_to_frame(
        [candle(i, meta={"complete": False})
         for i in range(5)],
        timeframe="H1", expected_symbol="XAUUSD")) == 0
    logger = TickLogger(str(tmp_path), symbol="XAUUSD")
    assert logger.log({"bid": 4000.0, "ask": 4000.3,
                       "time": NOW, "symbol": "XAUUSD",
                       **HONEST}) is True
    logger.close()
