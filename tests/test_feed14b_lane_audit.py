"""Feed round14 slice B audit: OANDA + poll only.

Beyond round13: atbash / reversed / Caesar-shift / base32hex /
base85 / ascii85 / braille / morse dress of dissent and secret
keys (round13 decoded rot13/base64/base32/hex/qp only), fresh
confusable scripts (Canadian finals, IPA turned/bar letters,
Cyrillic soft-sign/schwa/palochka, Georgian, Glagolitic, Runic,
Tifinagh, Shavian) and invisible hangul-filler / braille-blank /
object-replacement dress, leet secret labels (p455w0rd, 70k3n)
and encoded secret tails, phrase dissent in bytes / encoded /
leet / separator dress, container subclasses whose __iter__
lies over stored dissent, dict-subclass descriptor dissent,
frame attrs / index-name / columns-name dissent, duplicate-key
JSON in the fresh dress, evil tzinfo / fabricated-offset
DatetimeIndex and cursors, and descriptor TOCTOU on the feed
clock / replay tape.  Honest capitalized poll frames (the
battery83 lesson), honest telemetry fields and all 139
registry names must still serve whole.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone, tzinfo
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.feed import oanda as oanda_mod
from goldenswing.feed import poll as poll_mod
from goldenswing.feed.oanda import (
    MultiOandaFeed,
    OandaFeed,
    OandaFeedConfig,
    normalize_oanda_candles,
    sanity_gate,
)
from goldenswing.feed.poll import ReplayFeed, normalize_bars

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


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _caesar(text, n):
    return "".join(
        chr((ord(c) - 97 + n) % 26 + 97) if c.islower() else c
        for c in text)


def _braille(text):
    table = {"a": 1, "b": 3, "c": 9, "d": 25, "e": 17,
             "f": 11, "g": 27, "h": 19, "i": 10, "j": 26,
             "k": 5, "l": 7, "m": 13, "n": 29, "o": 21,
             "p": 15, "q": 31, "r": 23, "s": 14, "t": 30,
             "u": 37, "v": 39, "w": 58, "x": 45, "y": 61,
             "z": 53, " ": 0, "=": 54}
    return "".join(chr(0x2800 + table[c]) for c in text)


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


def _frame(**extra):
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    df = pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)
    for k, v in extra.items():
        df[k] = v
    return df


# ------------------------------------------------------- fresh dress
def test_fresh_encoded_confusable_dissent_never_serves():
    keys = []
    for word in ("bid", "complete", "token", "password",
                 "symbol", "close", "tradeable"):
        keys += [_atbash(word), word[::-1], _caesar(word, 1),
                 _caesar(word, 25),
                 base64.b32hexencode(word.encode()).decode(),
                 base64.b32hexencode(
                     word.encode()).decode().rstrip("="),
                 base64.b85encode(word.encode()).decode(),
                 base64.a85encode(word.encode()).decode()]
    keys += [
        _braille("bid"), _braille("token"), "-... .. -..",
        "13id", "|3id", "4pi_key", "p455w0rd", "70k3n",
        "t\u1405ken", "cl\u1405se", "p\u0250ssword",
        "b\u0268d", "\u044cid", "compl\u04d9te",
        "cl\u10ddse", "p\u10d0ssword", "\u2c31id",
        "cl\u2c41se", "\u16d2id", "b\u16c1d", "bi\u16de",
        "\u2d5coken", "\U00010450assword",
        "b\u3164id", "b\u2800id", "b\ufffcid",
    ]
    for attr in keys:
        p = _payload()
        p["candles"] = [_candle(i, **{attr: "1.08"})
                        for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, attr
        assert len(normalize_oanda_candles(
            _payload(**{attr: "1.08"}))) == 0, attr
        assert len(normalize_bars(
            _frame(**{attr: 1.08}))) == 0, attr


def test_phrase_container_descriptor_dissent_never_serves():
    dressed = []
    for phrase in ("feed disconnected", "stale data",
                   "not gold", "complete=false"):
        dressed += [
            phrase.encode(), bytearray(phrase.encode()),
            memoryview(phrase.encode()),
            base64.b64encode(phrase.encode()).decode(),
            base64.b32encode(phrase.encode()).decode(),
            phrase.encode().hex(),
            _atbash(phrase), phrase[::-1],
            phrase.translate(str.maketrans(
                "eaostil", "3405711")),
            phrase.replace("o", "\u1405").replace(
                "a", "\u0250"),
            _braille(phrase),
            phrase.replace(" ", "-"),
            phrase.replace(" ", "_"),
        ]
    for val in dressed:
        p = _payload()
        p["candles"] = [_candle(i, note=val) for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, val
        assert len(normalize_bars(
            _frame(notes=[val] * 5))) == 0, val

    class EvilList(list):
        def __iter__(self):
            return iter([{"session_open": 1}])

    class EvilTuple(tuple):
        def __iter__(self):
            return iter([{"session_open": 1}])

    class EvilSet(set):
        def __iter__(self):
            return iter([1])

    class NoteObj:
        note = "feed disconnected"
        complete = False

    extras = [
        {"meta": EvilList([{"complete": False}])},
        {"meta": EvilTuple(({"complete": False},))},
        {"meta": EvilSet({"feed disconnected"})},
        {"meta": {"complete": False}.keys()},
        {"meta": {"x": b"stale"}},
        {"meta": NoteObj()},
    ]
    for extra in extras:
        p = _payload()
        p["candles"] = [_candle(i, **extra) for i in range(5)]
        assert len(normalize_oanda_candles(p)) == 0, extra
        val = next(iter(extra.values()))
        assert len(normalize_bars(
            _frame(meta=[val] * 5))) == 0, extra

    # Dict-subclass descriptor dissent beside the stored claim.
    class NoteDict(dict):
        note = "feed disconnected"
        complete = False

    p = _payload()
    p["candles"] = [NoteDict(_candle(i)) for i in range(5)]
    assert len(normalize_oanda_candles(p)) == 0
    assert len(normalize_oanda_candles(NoteDict(_payload()))) == 0

    # Frame attrs / index name / columns name dissent.
    def _attrs_note(df):
        df.attrs.update(note="feed disconnected")

    def _attrs_meta(df):
        df.attrs.update(meta={"complete": False})

    def _attrs_token(df):
        df.attrs.update(token=SECRET)

    def _index_name(df):
        df.index.name = "feed disconnected"

    def _index_foreign(df):
        df.index.name = "EURUSD"

    def _cols_name(df):
        df.columns.name = "feed disconnected"

    for mutate in (_attrs_note, _attrs_meta, _attrs_token,
                   _index_name, _index_foreign, _cols_name):
        df = _frame()
        mutate(df)
        assert len(normalize_bars(df)) == 0, mutate
        assert len(sanity_gate(
            df, None, OandaFeedConfig())[0]) == 0, mutate
        assert len(ReplayFeed(
            df, warm_bars=3).warm_start()) == 0, mutate


def test_duplicate_key_json_fresh_twins_refused(monkeypatch):
    raws = [
        '{"complete": false, "xlnkovgv": true}',
        '{"complete": false, "etelpmoc": true}',
        '{"complete": false, "dpnqmfuf": true}',
        '{"complete": false, "CDNMQS3CCLQ6A===": true}',
        '{"complete": false, "compl\u04d9te": true}',
        '{"token": "a", "glpvm": "b"}',
        ('{"candles": [{"complete": false,'
         ' "xlnkovgv": true}]}'),
    ]
    for raw in raws:
        class Resp:
            def __init__(self, body=raw):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                return self.body.encode()

            def geturl(self):
                return ("https://api-fxpractice.oanda.com"
                        "/v3/x")

        monkeypatch.setattr(
            oanda_mod.urllib.request, "urlopen",
            lambda *a, **k: Resp())
        monkeypatch.setattr(oanda_mod, "_token", lambda: "x")
        with pytest.raises(RuntimeError):
            oanda_mod._get("/v3/accounts/1/pricing", {})
    # Honest JSON still loads whole.
    class Resp2:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return (b'{"instrument": "XAU_USD",'
                    b' "session_open": 1, "pin_bar": 1}')

        def geturl(self):
            return "https://api-fxpractice.oanda.com/v3/x"

    monkeypatch.setattr(
        oanda_mod.urllib.request, "urlopen",
        lambda *a, **k: Resp2())
    monkeypatch.setattr(oanda_mod, "_token", lambda: "x")
    assert oanda_mod._get(
        "/v3/accounts/1/pricing", {})["instrument"] == "XAU_USD"


def test_secret_dress_fresh_never_leaks():
    shapes = [
        f"p455w0rd={SECRET}", f"70k3n={SECRET}",
        f"53cr37={SECRET}", f"4p1_k3y={SECRET}",
        f"c00k13={SECRET}", f"535510n_1d={SECRET}",
        f"pr1v473_k3y={SECRET}", f"07p={SECRET}",
        f"{_atbash('password')}={SECRET}",
        f"{'password'[::-1]}={SECRET}",
        f"p\u0250ssword={SECRET}", f"t\u1405ken={SECRET}",
        f"password (atbash): {_atbash(SECRET)}",
        f"password (reversed): {SECRET[::-1]}",
        "password (base85): "
        + base64.b85encode(SECRET.encode()).decode(),
        base64.b85encode(f"password={SECRET}".encode()).decode(),
        base64.b32hexencode(
            f"password={SECRET}".encode()).decode(),
        f"password={SECRET} {_atbash(SECRET)}",
        f"token={SECRET} tail {SECRET[::-1]}",
    ]
    for shape in shapes:
        for out in (oanda_mod._redact(shape),
                    poll_mod._redact(shape)):
            assert SECRET not in out, (shape, out)
            assert _atbash(SECRET) not in out, (shape, out)
            assert SECRET[::-1] not in out, (shape, out)
        feed = OandaFeed()
        feed._note_failure(shape)
        assert SECRET not in str(feed.poll_status()), shape
    for honest in ("pin_bar=1", "token_count=42",
                   "fencing_token=7", "sweep_index=3",
                   "planned_targets=2", "margin_used=10.0",
                   "currency_pair=XAUUSD",
                   "session_open=4000.0",
                   "password=<redacted> ok"):
        for out in (oanda_mod._redact(honest),
                    poll_mod._redact(honest)):
            assert honest.split(" ok")[0] in out \
                or "[redacted]" in out, (honest, out)


# ------------------------------------------------------------ clocks
class _FlipTZ(tzinfo):
    def __init__(self, after=1000):
        self.n = 0
        self.after = after

    def utcoffset(self, dt):
        self.n += 1
        return (timedelta(0) if self.n <= self.after
                else timedelta(hours=14))

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return "UTC"


def test_evil_tz_datetimeindex_and_cursors_fail_closed():
    import zoneinfo

    base = (HOUR - timedelta(hours=40)).replace(tzinfo=None)
    bad_tzs = [_FlipTZ(), timezone(timedelta(hours=15)),
               timezone(timedelta(hours=-13)),
               timezone(timedelta(seconds=30))]
    for tz in bad_tzs:
        idx = pd.date_range(base, periods=5, freq="1h", tz=tz)
        df = pd.DataFrame(
            {"open": 4000.0, "high": 4005.0, "low": 3995.0,
             "close": 4001.0, "volume": 10.0}, index=idx)
        assert len(normalize_bars(df.copy())) == 0, tz
        assert len(sanity_gate(
            df.copy(), None, OandaFeedConfig())[0]) == 0, tz
        assert len(ReplayFeed(
            df.copy(), warm_bars=3).warm_start()) == 0, tz
        stamp = (HOUR - timedelta(hours=10)).replace(tzinfo=tz)
        assert oanda_mod._cursor_or_none(stamp) is None, tz
        stamp = (HOUR - timedelta(hours=10)).replace(tzinfo=tz)
        assert poll_mod._cursor_or_none(stamp) is None, tz
    # Honest clocks still serve whole.
    for tz in (timezone.utc, timezone(timedelta(hours=14)),
               timezone(timedelta(hours=-12)),
               zoneinfo.ZoneInfo("America/New_York"),
               zoneinfo.ZoneInfo("Asia/Kathmandu")):
        idx = pd.date_range(base, periods=5, freq="1h", tz=tz)
        df = pd.DataFrame(
            {"open": 4000.0, "high": 4005.0, "low": 3995.0,
             "close": 4001.0, "volume": 10.0}, index=idx)
        assert len(normalize_bars(df.copy())) == 5, tz
        assert len(sanity_gate(
            df.copy(), None, OandaFeedConfig())[0]) == 5, tz
    # Fabricated offsets in unicode-digit / seconds dress.
    for stamp in ("2026-01-01T00:00:00+١٥:٠٠",
                  "2026-01-01T00:00:00+１５:００",
                  "2026-01-01T00:00:00+00:00:30"):
        assert oanda_mod._stamp_or_none(stamp) is None, stamp
        assert poll_mod._since_or_none(stamp) is None, stamp
    assert oanda_mod._stamp_or_none(
        "2026-01-01T00:00:00+١٤:٠٠") is not None


# ------------------------------------------------------------ TOCTOU
def test_descriptor_generator_container_toctou(monkeypatch):
    # Feed clock descriptor flipping after the gate read: the
    # fetched granularity is the gated snapshot, never the flip.
    seen = []

    def fake_fetch(instrument, granularity, count=500,
                   complete_only=True):
        seen.append(granularity)
        return _frame()

    monkeypatch.setattr(oanda_mod, "fetch_oanda", fake_fetch)

    class FlipClockFeed(OandaFeed):
        @property
        def _granularity(self):
            self._reads = getattr(self, "_reads", 0) + 1
            return "H1" if self._reads <= 1 else "M5"

        @_granularity.setter
        def _granularity(self, value):
            self._stored_gran = value

    feed = FlipClockFeed(OandaFeedConfig(cross_check=False))
    feed._reads = 0
    assert len(feed.warm_start()) == 5
    assert seen == ["H1"], seen

    # Replay tape descriptor flipping after the integrity read:
    # the served chunk is the judged snapshot, never the flip.
    honest = _frame()
    foreign = _frame()
    foreign[["open", "high", "low", "close"]] = 1.08

    class FlipTapeFeed(ReplayFeed):
        @property
        def _df(self):
            self._reads = getattr(self, "_reads", 0) + 1
            return honest if self._reads <= 1 else foreign

        @_df.setter
        def _df(self, value):
            self._stored_df = value

    replay = FlipTapeFeed(honest, warm_bars=3)
    replay._reads = 0
    warm = replay.warm_start()
    assert len(warm) == 3
    assert float(warm["close"].iloc[-1]) == 4001.0

    # Container cursors are not a cursor dict: dissent dropped
    # beside a healthy roster must not mint an epoch fetch.
    multi = MultiOandaFeed()
    for bad in ((x for x in [("H1", HOUR)]),
                [("H1", HOUR)], {("H1", HOUR)}):
        out = multi.fetch_new_all(bad)
        assert all(len(v) == 0 for v in out.values()), bad
    # Generator candles are absent evidence, never served.
    p = _payload()
    p["candles"] = (c for c in p["candles"])
    assert len(normalize_oanda_candles(p)) == 0
    assert NS is not None  # keep import honest


# ------------------------------------------------------------ honest
def test_honest_capitalized_poll_and_fields_survive():
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    cap = pd.DataFrame(
        {"Open": 4000.0, "High": 4005.0, "Low": 3995.0,
         "Close": 4001.0, "Volume": 10.0,
         "Adj Close": 4001.0, "Dividends": 0.0,
         "Stock Splits": 0.0}, index=idx)
    assert len(normalize_bars(cap)) == 5
    for extra in ("Session_Open", "SESSION_OPEN", "Pin_Bar",
                  "TOKEN_COUNT", "Fencing_Token", "Margin_Used",
                  "Currency_Pair", "Stop_Loss", "Sweep_Index",
                  "Planned_Targets"):
        df = cap.copy()
        df[extra] = 1.0
        assert len(normalize_bars(df)) == 5, extra
    for tuples in (
            [(c, "GC=F") for c in cap.columns],
            [("GC=F", c) for c in cap.columns]):
        df = cap.copy()
        df.columns = pd.MultiIndex.from_tuples(tuples)
        assert len(normalize_bars(df)) == 5, tuples
    # Honest attrs / names / nested telemetry serve whole.
    df = _frame()
    df.attrs.update(session_open=3999.0, pin_bar=1)
    df.index.name = "time"
    df.columns.name = "Price"
    assert len(normalize_bars(df)) == 5
    assert len(sanity_gate(df, None, OandaFeedConfig())[0]) == 5
    p = _payload()
    p["candles"] = [_candle(
        i, meta={"session_open": 3999.0, "pin_bar": 1},
        **HONEST) for i in range(5)]
    assert len(normalize_oanda_candles(p)) == 5
    assert len(normalize_bars(_frame(**HONEST))) == 5
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert len(normalize_bars(
            _frame(**{name: 1.0}))) == 5, name
        pp = _payload()
        pp["candles"] = [_candle(i, **{name: "1.0"})
                         for i in range(5)]
        assert len(normalize_oanda_candles(pp)) == 5, name
