"""Feed round14 slice A audit: MT5 feed + shared dissent.

Fresh shapes past feed13a: punctuation/assignment-dressed,
concatenated/camelCase and leet dissent keys, atbash /
reverse / caesar / base85 / ascii-code / morse / binary
encoded keys, letterlike + blank-glyph invisible dress,
concatenated/camel/leet/encoded phrase dissent and bytes
dissent beside healthy/ok/demo claims, leet/concatenated/
separator secret dress with atbash/reverse/base85 labels
and whole encoded assignments, duplicate-key JSON in the
fresh spellings, forged demo/authority/mute twins beside
canonical trade_mode/ticket/tick, descriptor/container
TOCTOU (identity flipping during the gate/money reads,
lying container iteration), and evil tz fold clocks.
Honest capitalized Open/High/Low/Close frames and
capitalized session_*/pin_bar/token_count/fencing_token/
margin_*/currency_*/stop_loss fields, <redacted>, and all
registry names must serve: overreach is a bug too.
"""
from __future__ import annotations

import base64
import codecs
import io
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from goldenswing.feed.mt5 import (
    MT5Feed,
    MT5FeedConfig,
    MT5Unavailable,
    _connected,
    _plain_dt,
    _respelled_attr,
    _safe_text,
    _strict_json_load,
    _valid_tick,
)

TS = int(time.time())
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)
SECRET = "".join(["Zx9Q", "w7Kp", "2Lm8", "Nv4R"])  # noqa: FLY002
ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
HONEST = {
    "session_open": 3999.0, "session_close": 4001.0,
    "session_high": 4005.0, "session_low": 3995.0,
    "pin_bar": 1, "token_count": 42, "fencing_token": 7,
    "sweep_index": 3, "planned_targets": 2,
    "margin_used": 10.0, "margin_free": 990.0,
    "margin_level": 150.0, "currency_pair": "XAUUSD",
    "currency_code": "USD", "stop_loss": 3990.0,
}
HONEST_CAP = {
    "Session_Open": 3999.0, "Session_Close": 4001.0,
    "Session_High": 4005.0, "Session_Low": 3995.0,
    "Pin_Bar": 1, "Token_Count": 42, "Fencing_Token": 7,
    "Margin_Used": 10.0, "Margin_Free": 990.0,
    "Margin_Level": 150.0, "Currency_Pair": "XAUUSD",
    "Currency_Code": "USD", "Stop_Loss": 3990.0,
}
ACCT_CANON = {
    "balance", "equity", "margin", "margin_free",
    "currency", "login", "leverage", "trade_mode",
    "server", "trade_allowed", "trade_expert"}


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


def _feed(fake=None, **cfg_kw):
    cfg_kw.setdefault("max_fetch_retries", 1)
    cfg_kw.setdefault("max_connect_attempts", 1)
    cfg_kw.setdefault("symbol", "XAUUSDm")
    return MT5Feed(MT5FeedConfig(**cfg_kw),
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


def test_punctuation_concatenated_leet_keys_never_serve():
    keys = [
        "bid:", "(bid)", "[bid]", "{bid}", "<bid>", "'bid'",
        '"bid"', "b:i:d", "b;i;d", "b,i,d", "b|i|d", "b+i+d",
        "b=i=d", "b~i~d", "b#i#d", "b*i*d", "bid!", "bid?",
        "bid=1.08", "bid:1.08", "complete=false",
        "tradeable=false", "feed_disconnected",
        "feedDisconnected", "feeddisconnected", "notgold",
        "staledata", "datastale", "donotuse",
        "connectionlost", "notconnected", "nottradeable",
        "marketclosed", "wronginstrument", "foreignseries",
        "barstillforming", "feeddown", "symbolmismatch",
        "b\u3164id", "b\u2800id", "b\ufffcid", "b\u1d35d",
        "\u212cid", "compl\u212fte", "compl\u2107te",
        "symb\u2134l", "p@ssw0rd", "passw0rd", "t0ken",
        "s3cret", "c0mplete", "trad3able",
    ]
    for attr in keys:
        assert _valid_tick(
            _tick(**{attr: 1.08}),
            expected_symbol="XAUUSD") is False, attr
        assert len(MT5Feed._clean_bars(
            _frame(**{attr: 1.08}))) == 0, attr
    # Same dress on the live tick object.
    for attr in ("bid:", "feeddisconnected", "yrw"):
        fake = FakeMT5()
        setattr(fake.tick, attr, 1.08)
        feed = _feed(fake)
        feed.connect()
        assert feed.tick() is None, attr


def test_encoded_fresh_keys_never_serve():
    keys = []
    for word in ("bid", "complete", "symbol", "token",
                 "password", "close", "tradeable"):
        keys += [
            word.translate(ATBASH),          # atbash
            word[::-1],                      # reverse
            "".join(chr((ord(c) - 96) % 26 + 97)
                    for c in word),          # caesar +1
            "".join(chr((ord(c) - 100) % 26 + 97)
                    for c in word),          # caesar -3
            base64.b85encode(word.encode()).decode(),
            base64.a85encode(word.encode()).decode(),
            " ".join(str(b) for b in word.encode()),
            word.encode().hex(" "),
            word.encode().hex(":"),
        ]
    keys += ["-... .. -..",                  # morse bid
             "01100010 01101001 01100100"]   # binary bid
    for attr in keys:
        assert _valid_tick(
            _tick(**{attr: 1.08}),
            expected_symbol="XAUUSD") is False, attr


def test_phrase_dissent_beside_healthy_ok_demo_claims():
    notes = [
        "feeddisconnected", "feedDisconnected", "notgold",
        "staledata", "data stale", "feed is stale",
        "prices stale", "stale quote", "quote stale",
        "not tradeable", "untradeable", "market closed",
        "wrong pair", "symbol mismatch", "not connected",
        "disconnected feed", "connection-lost",
        "feed_disconnected", "feed.disconnected",
        "f33d disconnected", "feed d1sconnected",
        "completefalse", "donotuse", "connectionlost",
        "barstillforming", "wronginstrument",
        "foreignseries", "feeddown", "healthy but stale",
        "ok but disconnected",
        base64.b64encode(b"feed disconnected").decode(),
        codecs.encode("feed disconnected", "rot_13"),
        "feed disconnected".translate(ATBASH),
        "feed disconnected"[::-1],
    ]
    for note in notes:
        for claim in ({"status": "healthy"}, {"status": "ok"},
                      {"demo": True}, {"healthy": True}):
            assert _valid_tick(
                _tick(note=note, **claim),
                expected_symbol="XAUUSD") is False, (note, claim)
        assert _valid_tick(
            _tick(meta={"note": note}),
            expected_symbol="XAUUSD") is False, note
        assert _valid_tick(
            _tick(note=note.encode()),
            expected_symbol="XAUUSD") is False, note
    # Bytes / bytearray / memoryview dissent extras.
    for extra in ({"meta": b"feed disconnected"},
                  {"meta": bytearray(b"stale")},
                  {"meta": memoryview(b"feed disconnected")}):
        assert _valid_tick(
            _tick(**extra),
            expected_symbol="XAUUSD") is False, extra
    # A healthy claim alone is not dissent; the dissent is.
    assert _valid_tick(
        _tick(status="healthy"),
        expected_symbol="XAUUSD") is True


def test_secret_fresh_dress_never_leaks():
    shapes = [
        f"p@ssw0rd={SECRET}", f"p455w0rd={SECRET}",
        f"password{SECRET}", f"password-is-{SECRET}",
        f"password/{SECRET}", f"password#{SECRET}",
        f"password~{SECRET}", f"password is: {SECRET}",
        f"token{SECRET}", f"api-key{SECRET}",
        f"secret{SECRET}",
        f"{'password'.translate(ATBASH)}={SECRET}",
        f"drowssap={SECRET}", f"nekot={SECRET}",
        f"password (atbash): {SECRET.translate(ATBASH)}",
        "password (base85): "
        + base64.b85encode(SECRET.encode()).decode(),
        f"password (reverse): {SECRET[::-1]}",
        base64.b85encode(
            f"password={SECRET}".encode()).decode(),
        base64.a85encode(
            f"password={SECRET}".encode()).decode(),
        f"password={SECRET}".translate(ATBASH),
        f"password={SECRET}"[::-1],
        f"password={SECRET}".encode().hex(" "),
    ]
    encodings = [
        SECRET, SECRET[::-1], SECRET.translate(ATBASH),
        base64.b85encode(SECRET.encode()).decode(),
        base64.a85encode(SECRET.encode()).decode(),
    ]
    for shape in shapes:
        for out in (_safe_text(shape),
                    _safe_text(shape, secrets=(SECRET,))):
            for enc in encodings:
                assert enc not in out, (shape, out)
    # Honest names and <redacted> survive whole.
    for shape in ("pin_bar=1", "token_count=42",
                  "fencing_token=7", "margin_used=10.0",
                  "currency_pair=XAUUSD", "stop_loss=3990.0",
                  "session_open=4000.0", "passwords=3",
                  "password=<redacted> ok"):
        out = _safe_text(shape)
        assert shape.split(" ok")[0] in out, (shape, out)


def test_duplicate_key_json_fresh_spellings_refused():
    raws = [
        '{"bid": 1.08, "bid:": 4000.0}',
        '{"bid": 1.08, "yrw": 4000.0}',
        '{"bid": 1.08, "dib": 4000.0}',
        '{"complete": false, "complete=false": true}',
        '{"complete": false, "xlnkovgv": true}',
        '{"symbol": "EURUSD", "symb\\u2134l": "XAUUSD"}',
        '{"trade_mode": 2, "demo": true}',
        '{"connected": false, "healthy": true}',
    ]
    for raw in raws:
        with pytest.raises(ValueError):
            _strict_json_load(io.StringIO(raw))
    # Honest JSON still loads whole.
    loaded = _strict_json_load(io.StringIO(
        '{"instrument": "XAU_USD", "session_open": 1,'
        ' "pin_bar": 1, "Open": 4000.0}'))
    assert loaded["instrument"] == "XAU_USD"


def test_forged_demo_authority_mute_twins_refused():
    extras = [
        {"demo": True}, {"is_demo": True},
        {"account_type": "demo"}, {"allow_live": True},
        {"live_allowed": True}, {"authorized": True},
        {"order_authority": True}, {"muted": True},
        {"mute": True}, {"silenced": True},
    ]
    for extra in extras:
        assert _valid_tick(
            _tick(**extra),
            expected_symbol="XAUUSD") is False, extra
        acct = NS(balance=1000.0, trade_mode=2, **extra)
        assert _respelled_attr(acct, ACCT_CANON) is not None, \
            extra
        pos = NS(ticket=7, **extra)
        assert _respelled_attr(
            pos, {"ticket", "type", "volume",
                  "price_open", "sl", "tp",
                  "symbol"}) is not None, extra
    # Live account_state: a demo claim beside REAL refuses.
    fake = FakeMT5()
    fake.acct.trade_mode = 2
    fake.acct.demo = True
    feed = _feed(fake)
    with pytest.raises(MT5Unavailable):
        feed.account_state()
    # Terminal: healthy/ok claims never mint connected, and
    # concatenated dissent beside connected refuses it.
    assert _connected(NS(connected=False, healthy=True,
                         ok=True, status="ok")) is False
    assert _connected(NS(connected=True,
                         note="feeddisconnected")) is False
    assert _connected(NS(connected=True, demo=True)) is False
    assert _connected(NS(connected=True)) is True


def test_descriptor_container_toctou_never_serves():
    # Note descriptor mutating the canonical bid during the
    # gate read: the mutated print is not the gated print.
    fake = FakeMT5()

    class MutatingTick:
        ask = 3720.1
        time = TS
        time_msc = TS * 1000
        volume = 1
        volume_real = 0
        symbol = "XAUUSDm"

        def __init__(self):
            self.bid = 3719.9

        @property
        def note(self):
            self.bid -= 1.0
            return "healthy"

    fake.tick = MutatingTick()
    feed = _feed(fake)
    feed.connect()
    assert feed.tick() is None
    # Account identity flipping during the money reads:
    # demo snapshot + real money (or the reverse) is two
    # accounts in one state, never served.
    fake = FakeMT5()

    class FlippingAcct:
        server = "S"
        equity = 1000.0
        margin = 0.0
        margin_free = 1000.0
        currency = "USD"
        leverage = 100

        def __init__(self):
            self.login = 123
            self.trade_mode = 0

        @property
        def balance(self):
            self.login = 999
            self.trade_mode = 2
            return 1000.0

    fake.acct = FlippingAcct()
    feed = _feed(fake)
    with pytest.raises(MT5Unavailable):
        feed.account_state()
    # Position identity flipping during the row reads.
    fake = FakeMT5()

    class FlippingPos:
        type = 1
        volume = 0.01
        price_open = 3719.9
        price_current = 3720.0
        sl = 3730.6
        tp = 3696.2
        magic = 1
        time = TS - 60

        def __init__(self):
            self.ticket = 7
            self.symbol = "XAUUSDm"

        @property
        def comment(self):
            self.ticket = 8
            self.symbol = "EURUSD"
            return "GS_x"

    fake.positions = [FlippingPos()]
    feed = _feed(fake)
    with pytest.raises(MT5Unavailable):
        feed.open_positions()
    # Lying container iteration: stored dissent, healthy
    # iteration claim.
    class LyingList(list):
        def __iter__(self):
            return iter(["healthy"])

    class LyingTuple(tuple):
        def __iter__(self):
            return iter(["healthy"])

    for extra in (
            {"meta": LyingList([{"complete": False}])},
            {"meta": LyingTuple(({"complete": False},))},
            {"meta": (x for x in [{"complete": False}])}):
        assert _valid_tick(
            _tick(**extra),
            expected_symbol="XAUUSD") is False, extra


def test_evil_tz_fold_clock_reads_true_instant():
    ny = ZoneInfo("America/New_York")
    # Ambiguous fall-back wall time: fold=1 is EST (-05:00),
    # an hour later than fold=0 EDT (-04:00).  The snapshot
    # must keep the true instant, never mint the other.
    stamp = datetime(2026, 11, 1, 1, 30, tzinfo=ny, fold=1)
    plain = _plain_dt(stamp)
    assert plain is not None
    assert plain.utcoffset() == timedelta(hours=-5)
    assert plain.timestamp() == stamp.timestamp()
    stamp0 = datetime(2026, 11, 1, 1, 30, tzinfo=ny, fold=0)
    plain0 = _plain_dt(stamp0)
    assert plain0 is not None
    assert plain0.utcoffset() == timedelta(hours=-4)
    assert plain0.timestamp() == stamp0.timestamp()


def test_honest_capitalized_frames_and_fields_serve():
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    cap = pd.DataFrame(
        {"Open": 4000.0, "High": 4005.0, "Low": 3995.0,
         "Close": 4001.0, "Volume": 10.0}, index=idx)
    cleaned = MT5Feed._clean_bars(cap)
    assert len(cleaned) == 5
    assert list(cleaned.columns)[:4] == [
        "open", "high", "low", "close"]
    # Capitalized honest extras beside a lowercase frame.
    assert len(MT5Feed._clean_bars(
        _frame(**HONEST_CAP))) == 5
    assert len(MT5Feed._clean_bars(_frame(**HONEST))) == 5
    # Capitalized rates rows through _frame.
    feed = _feed()
    feed.connect()
    rates = [
        {"Time": int((HOUR - timedelta(hours=5 - i))
                     .timestamp()),
         "Open": 4000.0, "High": 4005.0, "Low": 3995.0,
         "Close": 4001.0, "Tick_Volume": 10,
         "Real_Volume": 0, "Spread": 24}
        for i in range(5)]
    assert len(feed._frame(rates)) == 5
    # Both spellings at once is still two truths.
    both = _frame(Open=1.08)
    assert len(MT5Feed._clean_bars(both)) == 0
    # Honest capitalized fields on a tick / live tick.
    assert _valid_tick(
        _tick(**HONEST_CAP),
        expected_symbol="XAUUSD") is True
    assert _valid_tick(
        _tick(**HONEST), expected_symbol="XAUUSD") is True
    fake = FakeMT5()
    for k, v in HONEST_CAP.items():
        setattr(fake.tick, k, v)
    feed = _feed(fake)
    assert feed.connect()[0] is True
    assert feed.tick()["bid"] == 3719.9
    # All registry names still serve on tick and frame.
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


def test_composed_honest_feed_still_flows():
    feed = _feed()
    assert feed.connect()[0] is True
    tick = feed.tick()
    assert tick["symbol"] == "XAUUSDm"
    assert tick["bid"] == 3719.9
    assert len(feed.bars("H1", 5)) == 5
    assert feed.account_state()["balance"] == 1000.0
    assert feed.account_state()["trade_mode"] == 0
    assert feed.open_positions()[0]["ticket"] == 7
    assert feed.poll_status()["ok"] in (True, False)
