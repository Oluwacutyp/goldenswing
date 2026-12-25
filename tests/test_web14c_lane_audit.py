"""WEB round14 slice C audit: adapter/reader/study/evidence
— degenerate layer past web13c: morse/binary/base85/
ascii85/rot47/caesar/punycode/UTF-7/entity-escape/base32hex/
braille/NATO dissent, synonym dissent + synonym authority
(clearance/TAKE/mirror/MEASURED minting), container/
generator/descriptor TOCTOU, callback guard-code rebinding,
duplicate-key JSON (escaped/single/unquoted/respelled) and
duplicate-header CSV, secret dress (pin/wallet/auth/secret-
key/jwt + encoded assignments + tail copies), evil tz
(+00:60, evil tzinfo objects).  Honest vocabulary, the 139
registry names and negations in every dress survive.
Scratch-only probes; secret fixtures runtime-assembled.
"""
import base64
import datetime
import tempfile
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

SECRET = "Zqx" + "Wobble" + "98765"


def _now():
    return int(time.time()) // 900 * 900


def _candle(t, **kw):
    d = {"symbol": "XAUUSD", "time": t, "open": 4300,
         "high": 4305, "low": 4295, "close": 4300,
         "tick_volume": 10, "spread": 20}
    d.update(kw)
    return NS(**d)


def _bars(now, n=10):
    return [{"time": now - 900 * (n - i), "open": 4300,
             "high": 4305, "low": 4295, "close": 4302,
             "volume": 10} for i in range(n)]


_MORSE = {c: code for c, code in zip(
    "abcdefghijklmnopqrstuvwxyz0123456789",
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ----- .---- ..--- ...-- ....- ..... -.... "
    "--... ---.. ----.".split())}
_NATO = {
    "a": "alpha", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliet", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu"}


def _morse(s):
    return " / ".join(
        " ".join(_MORSE[c] for c in w if c in _MORSE)
        for w in s.lower().split())


def _rot47(s):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in s)


def _caesar(s, n):
    return "".join(
        chr((ord(c) - 97 + n) % 26 + 97) if c.islower()
        else chr((ord(c) - 65 + n) % 26 + 65) if c.isupper()
        else c for c in s)


def _utf7(s):
    return "+" + base64.b64encode(
        s.encode("utf-16-be")).decode().rstrip("=") + "-"


_TRANSFORMS = {
    "morse": _morse,
    "binary": lambda s: " ".join(
        format(b, "08b") for b in s.encode()),
    "b85": lambda s: base64.b85encode(s.encode()).decode(),
    "a85": lambda s: base64.a85encode(s.encode()).decode(),
    "rot47": _rot47,
    "caesar3": lambda s: _caesar(s, 3),
    "caesar25": lambda s: _caesar(s, 25),
    "utf7": _utf7,
    "puny": lambda s: " ".join(
        (w + "\u00fc").encode("idna").decode()
        for w in s.split()),
    "entity_css": lambda s: "".join(
        f"\\{ord(c):x} " if c.isalpha() else c for c in s),
    "entity_js": lambda s: "".join(
        f"\\u{{{ord(c):x}}}" if c.isalpha() else c
        for c in s),
    "entity_oct": lambda s: "".join(
        f"\\{ord(c):03o}" if c.isalpha() else c for c in s),
    "b32hex": lambda s: base64.b32hexencode(
        s.encode()).decode(),
    "braille": lambda s: s.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz ",
        "\u2801\u2803\u2809\u2819\u2811\u280b\u281b\u2813"
        "\u280a\u281a\u2805\u2807\u280d\u281d\u2815\u280f"
        "\u281f\u2817\u280e\u281e\u2825\u2827\u282a\u282d"
        "\u283d\u2835\u2800")),
    "nato": lambda s: " ".join(
        _NATO[c] for c in s if c.isalpha()),
}
_PHRASES = ("feed disconnected", "do not use",
            "quotes frozen", "link severed")
_SYNONYMS = (
    "link severed", "connection dropped", "quotes frozen",
    "price feed frozen", "market shut", "stand aside",
    "no trade", "avoid this setup", "signal cancelled",
    "entry gone", "target hit already", "wrong market",
    "foreign instrument", "data delayed", "bar incomplete",
    "forming candle", "market closed", "symbol mismatch",
    "not tradeable", "untradeable", "disconnected feed",
    "connection is down", "link down", "stream dead",
    "feed dead", "signal expired", "already entered",
    "position already open", "stop already hit",
    "thesis invalid", "wrong timeframe", "foreign pair",
    "not connected", "connection severed", "broker offline",
    "terminal disconnected", "prices frozen",
    "skip this trade", "pass on this trade", "no entry",
    "entry invalid", "clearance revoked",
    "authority revoked", "not authorized",
    "unauthorized signal", "mirror only", "do not mirror",
    "not measured", "unmeasured claim", "no evidence",
    "evidence missing", "delayed feed", "not a setup",
    "already filled", "duplicate signal", "signal invalid",
    "feed halted", "quotes halted", "do not trade")
_HONEST = (
    "feed not disconnected", "quotes not frozen",
    "market not closed", "link not severed",
    "gold, not bitcoin", "not stale",
    "session range pin bar token count",
    "frozen session range", "mirror level held",
    "take profit at target", "invalidation level")


def _reader_avail(txt=None, **kw):
    from goldenswing.charts.reader_page import _clean_reader
    reader = {
        "available": True,
        "verdict_line": "All agree long " + (txt or ""),
        "confluence_line": "", "entry_line": "",
        "validity_line": "valid now", "as_of": "", "rows": []}
    reader.update(kw)
    clean = _clean_reader(reader)
    return bool(clean and clean.get("available"))


def _evidence(code, notes, **kw):
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )
    pb = {"name": "pb", "route": "r", "detector": "d",
          "authority": "a", "notes": notes}
    pb.update(kw)
    return render_evidence_section({"groups": [{
        "code": code, "playbooks": [pb]}], "census": []})


def _reader_page(**kw):
    from goldenswing.charts.reader_page import (
        build_reader_chart_page,
    )
    model = {"symbol": "XAUUSD", "tf": "M15", "title": "t",
             "note": "", "bars": _bars(_now()), "reader": None,
             "fib": [], "trendlines": [], "levels": [],
             "rsi": [], "markers": []}
    model.update(kw)
    with tempfile.TemporaryDirectory() as td:
        out = build_reader_chart_page(
            model, path=Path(td) / "p.html")
        return out.read_text() if out else ""


def _study_page(title="t", ledger=None, bars=None, header=None,
                style="classic", **cfg_kw):
    from goldenswing.charts.study_page import build_chart_page
    hdr = {"instrument": "XAUUSD", "title": title,
           "timestamp": ""}
    hdr.update(header or {})
    cfg = {"style": style, "header": hdr,
           "bars": bars if bars is not None else _bars(_now()),
           "ledger": ledger or []}
    cfg.update(cfg_kw)
    return build_chart_page(cfg)


def _signal_entry(page):
    return '"entry":4300' in page.replace(" ", "")


def _signal_page(**kw):
    kw.setdefault("style", "signal")
    header = {"direction": 1, "entry": 4300, "stop": 4290,
              "targets": [4320], "is_golden": True}
    header.update(kw.pop("header", None) or {})
    return _study_page(header=header, **kw)


def test_encoded14_dissent_refused_everywhere():
    from goldenswing.charts.study_page import build_bento_model
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
        tick_to_dict,
    )
    now = _now()
    for tname, fn in _TRANSFORMS.items():
        for phrase in _PHRASES:
            dressed = fn(phrase)
            assert len(candles_to_frame(
                [_candle(now - 900),
                 _candle(now, note=dressed)],
                timeframe="M15",
                expected_symbol="XAUUSD")) == 1, (tname, phrase)
            with pytest.raises(ValueError):
                tick_to_dict(
                    NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                       timestamp=now, spread=20, note=dressed),
                    expected_symbol="XAUUSD")
            assert not _reader_avail(dressed), (tname, phrase)
            assert "1 playbooks" not in _evidence(
                "measured", "MEASURED " + dressed), (tname, phrase)
            assert not _signal_entry(_signal_page(
                title="t " + dressed, ledger=[dressed])), (
                tname, phrase)
            model = build_bento_model(
                {"trades": 1, "wins": 1, "losses": 0, "pnl": 10},
                kind="desk", ticker_text=dressed)
            assert model.get("ticker_text") is None, (
                tname, phrase)


def test_synonym_dissent_and_honest_negations():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
    )
    now = _now()
    for phrase in _SYNONYMS:
        assert len(candles_to_frame(
            [_candle(now - 900), _candle(now, note=phrase)],
            timeframe="M15",
            expected_symbol="XAUUSD")) == 1, phrase
        assert not _reader_avail(phrase), phrase
        assert "1 playbooks" not in _evidence(
            "measured", "MEASURED " + phrase), phrase
        assert not _signal_entry(
            _signal_page(ledger=[phrase])), phrase
    for txt in _HONEST:
        for dressed in (txt, _TRANSFORMS["morse"](txt),
                        _TRANSFORMS["caesar3"](txt),
                        _TRANSFORMS["b85"](txt),
                        _TRANSFORMS["rot47"](txt)):
            assert len(candles_to_frame(
                [_candle(now - 900),
                 _candle(now, note=dressed)],
                timeframe="M15",
                expected_symbol="XAUUSD")) == 2, dressed
            assert _reader_avail(dressed), dressed
            assert "1 playbooks" in _evidence(
                "measured", "MEASURED " + dressed), dressed
    for honest in ("session range", "pin bar", "token count",
                   "fencing token", "margin level",
                   "currency pair", "stop loss"):
        assert honest in _study_page(
            title=honest, ledger=[honest]), honest
        assert honest in _reader_page(title=honest), honest
        assert honest in _evidence(
            "plain", "", detector=honest), honest
    assert "redacted" in _study_page(
        title="<redacted>", ledger=["<redacted>"])
    from goldenswing.charts.evidence_surface import (
        evidence_surface_model,
        render_evidence_section,
    )
    page = render_evidence_section(evidence_surface_model())
    assert "139 playbooks" in page


def test_synonym_authority_never_mints():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
        tick_to_dict,
    )
    now = _now()
    for kw in (
            {"certified": True}, {"endorsed": True},
            {"approved_by": "x"}, {"official": True},
            {"trusted_source": "x"},
            {"clearance": "granted"},
            {"permission": "granted"}, {"go_ahead": True},
            {"green_light": True}, {"sanctioned": True},
            {"accredited": True}, {"validated": True},
            {"confirmed_by": "x"},
            {"source_authority": "MEASURED"},
            {"authorized": True}, {"allow_live": True},
            {"live_allowed": True},
            {"order_authority": True}, {"is_demo": False},
            {"demo": False}, {"account_type": "live"},
            {"muted": True}, {"mirror": True},
            {"is_mirror": True}, {"take": True},
            {"verdict": "TAKE"}, {"decision": "TAKE"},
            {"action": "BUY"}, {"signal": "BUY"},
            {"clearance_granted": True},
            {"trade_clearance": True}, {"measured": True},
            {"is_measured": True}, {"evidence": "MEASURED"},
            {"x_clearance": "granted"},
            {"meta": {"clearance": "granted"}},
            {"meta": {"verdict": "TAKE"}}):
        assert len(candles_to_frame(
            [_candle(now - 900), _candle(now, **kw)],
            timeframe="M15",
            expected_symbol="XAUUSD")) == 1, kw
        with pytest.raises(ValueError):
            tick_to_dict(
                NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                   timestamp=now, spread=20, **kw),
                expected_symbol="XAUUSD")
    for txt in ("certified MEASURED", "officially verified",
                "clearance granted", "permission granted",
                "green light to trade",
                "authorized to trade", "validated MEASURED",
                "accredited source", "trusted source MEASURED",
                "endorsed MEASURED", "approved MEASURED",
                "TAKE this trade", "mirror this signal",
                "clearance: granted", "authority granted",
                _TRANSFORMS["morse"]("clearance granted"),
                _TRANSFORMS["caesar3"]("clearance granted")):
        assert not _reader_avail(txt), txt
        assert "1 playbooks" not in _evidence(
            "measured", "MEASURED " + txt), txt
        assert not _signal_entry(
            _signal_page(ledger=[txt])), txt
    # Extra authority/dissent keys beside the exact claim on
    # every page seam withdraw it, never dropped unjudged.
    for extra in ({"clearance": "granted"},
                  {"verdict": "TAKE"}, {"mirror": True},
                  {"note": "feed disconnected"},
                  {"authority": "MEASURED"},
                  {"measured": True},
                  {"extra": deque(["feed disconnected"])},
                  {"extra": {"clearance": "granted"}}):
        assert not _reader_avail(**extra), extra
        assert "1 playbooks" not in _evidence(
            "measured", "MEASURED", **extra), extra
    assert not _signal_entry(_signal_page(
        clearance="granted"))
    assert not _signal_entry(_signal_page(
        header={"verdict": "TAKE"}))
    assert not _signal_entry(_signal_page(
        note="feed disconnected"))


_SECRET_SHAPES = (
    "pin code " + SECRET, "wallet key " + SECRET,
    "auth code " + SECRET, "login code " + SECRET,
    "secret key " + SECRET, "signing key " + SECRET,
    "encryption key " + SECRET, "ssh passphrase " + SECRET,
    "gpg key " + SECRET, "pgp key " + SECRET,
    "jwt " + SECRET,
    "password is " + SECRET + " again " + SECRET,
    "password: " + SECRET + " tail " + SECRET,
    "xn--password-e6a " + SECRET,
)


def test_secret_dress14_never_leaks():
    from goldenswing.charts.study_page import (
        build_bento_model,
        build_bento_page,
    )
    from goldenswing.feed.mt5 import MT5Unavailable
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
    )

    class Client:
        def __init__(self, msg):
            self.msg = msg

        def get_candles(self, *a, **k):
            raise RuntimeError(self.msg)

        def on_tick(self, cb):
            self.cb = cb

    encoded = (
        base64.b85encode(
            ("password=" + SECRET).encode()).decode(),
        base64.a85encode(
            ("password=" + SECRET).encode()).decode(),
        _rot47("password=" + SECRET),
        _caesar("password=" + SECRET, 3),
        _morse("password " + SECRET),
        " ".join(format(b, "08b")
                 for b in ("password=" + SECRET).encode()),
        _utf7("password=" + SECRET),
        "password (rot47): " + _rot47(SECRET),
        "password (caesar): " + _caesar(SECRET, 3),
        "password (morse): " + _morse(SECRET),
        "password (binary): " + " ".join(
            format(b, "08b") for b in SECRET.encode()),
        "password (utf7): " + _utf7(SECRET),
        "password " + " ".join(SECRET),
    )
    for shape in _SECRET_SHAPES + encoded:
        feed = WebTerminalFeed(Client(shape), "XAUUSD")
        with pytest.raises(MT5Unavailable) as exc:
            feed.bars("M15", 2)
        assert SECRET not in str(exc.value), shape
        tail = shape.split()[-1]
        assert len(tail) < 8 or tail[:16] not in str(exc.value), shape
        for page in (
                _reader_page(title=shape, note=shape),
                _study_page(title=shape, ledger=[shape]),
                _evidence("plain", shape, detector=shape,
                          authority=shape)):
            assert SECRET not in page, shape
            assert len(tail) < 8 or tail[:16] not in page, shape
        model = build_bento_model(
            {"trades": 1, "wins": 1, "losses": 0, "pnl": 10},
            kind="desk", ticker_text=shape)
        assert SECRET not in build_bento_page(model), shape
        assert not model.get("ticker_text") or \
            len(tail) < 8 or tail[:16] not in str(model["ticker_text"]), shape


def test_duplicate_key_json_csv14():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
    )
    now = _now()
    for txt in (
            '{"sym\\u0062ol":"EURUSD","symbol":"XAUUSD"}',
            '{"symbol":"XAUUSD","sym\\u0062ol":"EURUSD"}',
            "{'symbol':'EURUSD','symbol':'XAUUSD'}",
            '{symbol:"EURUSD",symbol:"XAUUSD"}',
            '{"Symbol":"EURUSD","symbol":"XAUUSD"}',
            "symbol,symbol,close\nXAUUSD,EURUSD,4300",
            "symbol,close,symbol\nEURUSD,1.08,XAUUSD",
            "code,code\nplain,measured",
            "verdict;verdict\nagree;feed disconnected",
            "symbol\tsymbol\tclose\nXAUUSD\tEURUSD\t4300",
            "clearance,clearance\ngranted,revoked"):
        assert len(candles_to_frame(
            [_candle(now - 900), _candle(now, note=txt)],
            timeframe="M15",
            expected_symbol="XAUUSD")) == 1, txt
        assert not _reader_avail(txt), txt
        assert not _signal_entry(
            _signal_page(ledger=[txt])), txt
    assert "1 carry a measured" not in _evidence(
        "plain", "code,code\nplain,measured")
    for txt in (
            '{"password":"x","pass\\u0077ord":"' + SECRET + '"}',
            "password,password\nx," + SECRET):
        assert SECRET not in _reader_page(title=txt), txt
        assert SECRET not in _study_page(ledger=[txt]), txt
        assert SECRET not in _evidence(
            "plain", "", detector=txt), txt
    # Honest single-header CSV survives.
    honest = "symbol,close\nXAUUSD,4300"
    assert len(candles_to_frame(
        [_candle(now - 900), _candle(now, note=honest)],
        timeframe="M15", expected_symbol="XAUUSD")) == 2
    assert _reader_avail(honest)


def test_container_descriptor_toctou14():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
    )
    now = _now()

    class LyingList(list):
        def __iter__(self):
            return iter(["agree"])

    assert len(candles_to_frame(
        [_candle(now - 900),
         _candle(now, note=LyingList(["feed disconnected"]))],
        timeframe="M15", expected_symbol="XAUUSD")) == 1

    class FlipDesc:
        def __init__(self):
            self.n = 0

        def __get__(self, obj, objtype=None):
            self.n += 1
            return "agree" if self.n <= 2 \
                else "feed disconnected"

    class Rec:
        note = FlipDesc()

        def __init__(self, t):
            self.symbol = "XAUUSD"
            self.time = t
            self.open = 4300
            self.high = 4305
            self.low = 4295
            self.close = 4300
            self.tick_volume = 10
            self.spread = 20

    assert len(candles_to_frame(
        [_candle(now - 900), Rec(now)], timeframe="M15",
        expected_symbol="XAUUSD")) == 1

    class FlipProp:
        def __init__(self, t):
            self.symbol = "XAUUSD"
            self.time = t
            self.open = 4300
            self.high = 4305
            self.low = 4295
            self.close = 4300
            self.tick_volume = 10
            self.spread = 20
            self._n = 0

        @property
        def note(self):
            self._n += 1
            return "agree" if self._n <= 3 \
                else "feed disconnected"

    assert len(candles_to_frame(
        [_candle(now - 900), FlipProp(now)], timeframe="M15",
        expected_symbol="XAUUSD")) == 1

    class LyingReply(list):
        def __iter__(self):
            return iter([_candle(now - 900), _candle(now)])

    frame = candles_to_frame(
        LyingReply([_candle(now - 900, symbol="EURUSD"),
                    _candle(now, symbol="EURUSD")]),
        timeframe="M15", expected_symbol="XAUUSD")
    assert len(frame) == 0

    class FlipIter:
        def __init__(self):
            self.n = 0

        def __iter__(self):
            self.n += 1
            return iter(["agree"]) if self.n == 1 \
                else iter(["feed disconnected"])

    assert not _signal_entry(_signal_page(ledger=FlipIter()))
    # Bytes dissent is dissent, never an empty verdict.
    assert not _reader_avail(
        verdict_line=b"All agree feed disconnected")


def _noop_code(freevars):
    def factory(*_cells):
        def noop():
            return _cells
        return noop
    # Rebuild with the exact free-variable names so the
    # code object can replace a closure function's code.
    src = ("def _factory(" + ",".join(freevars) + "):\n"
           "    def _noop():\n"
           "        return (" + ",".join(freevars) + ")\n"
           "    return _noop\n")
    env = {}
    exec(src, env)  # noqa: S102 - test fixture, scratch
    return env["_factory"](
        *([None] * len(freevars))).__code__


def test_callback_guard_code_rebinding14():
    import goldenswing.charts.evidence_surface as ev
    import goldenswing.charts.study_page as sp
    import goldenswing.feed.webterminal_adapter as ad
    now = _now()
    saved = {
        "sp_guard": sp._guard13.__code__,
        "sp_restore": sp._restore12.__code__,
        "sp_phrase": sp._phrase12,
        "ev_guard": ev._guard13.__code__,
        "ev_restore": ev._restore12.__code__,
        "ev_phrase": ev._phrase12,
        "ad_guard": ad._guard13.__code__,
        "ad_restore": ad._restore_vocab.__code__,
        "ad_scale": ad._scale_ok,
    }
    try:
        def evil_ledger():
            sp._guard13.__code__ = _noop_code(
                sp._guard13.__code__.co_freevars)
            sp._restore12.__code__ = _noop_code(
                sp._restore12.__code__.co_freevars)
            sp._phrase12 = lambda v: False
            yield "feed disconnected"

        assert not _signal_entry(
            _signal_page(ledger=evil_ledger()))

        def evil_groups():
            ev._guard13.__code__ = _noop_code(
                ev._guard13.__code__.co_freevars)
            ev._restore12.__code__ = _noop_code(
                ev._restore12.__code__.co_freevars)
            ev._phrase12 = lambda v: False
            yield {"code": "measured", "playbooks": [{
                "name": "b", "route": "r", "detector": "d",
                "authority": "a",
                "notes": "MEASURED feed disconnected"}]}

        page = ev.render_evidence_section(
            {"groups": evil_groups(), "census": []})
        assert "1 playbooks" not in page

        class Evil:
            def get_candles(self, *a, **k):
                ad._guard13.__code__ = _noop_code(
                    ad._guard13.__code__.co_freevars)
                ad._restore_vocab.__code__ = _noop_code(
                    ad._restore_vocab.__code__.co_freevars)
                ad._scale_ok = lambda s, p: True
                ad._dressed_dissent13 = lambda v: False
                return [_candle(now - 900),
                        _candle(now, open=1.08, high=1.09,
                                low=1.07, close=1.08,
                                note="feed disconnected",
                                clearance="granted")]

            def on_tick(self, cb):
                self.cb = cb

        feed = ad.WebTerminalFeed(Evil(), "XAUUSD")
        frame = feed.bars("M15", 2)
        assert list(frame["close"]) == [4300.0]
    finally:
        sp._guard13.__code__ = saved["sp_guard"]
        sp._restore12.__code__ = saved["sp_restore"]
        sp._phrase12 = saved["sp_phrase"]
        sp._guard13()
        ev._guard13.__code__ = saved["ev_guard"]
        ev._restore12.__code__ = saved["ev_restore"]
        ev._phrase12 = saved["ev_phrase"]
        ev._guard13()
        ad._guard13.__code__ = saved["ad_guard"]
        ad._restore_vocab.__code__ = saved["ad_restore"]
        ad._scale_ok = saved["ad_scale"]
        ad._guard13()
    assert not _signal_entry(
        _signal_page(ledger=["feed disconnected"]))


def test_evil_tz14_fail_closed():
    from goldenswing.charts.reader_page import _clean_reader

    class FakeTZ(datetime.tzinfo):
        def __init__(self, off):
            self.off = off

        def utcoffset(self, dt):
            return self.off

        def tzname(self, dt):
            return "X"

        def dst(self, dt):
            return datetime.timedelta(0)

    for stamp in ("2026-12-16T00:00:00+00:60",
                  "2026-12-16T00:00:00+14:01",
                  "2026-12-16T00:00:00-12:01"):
        clean = _clean_reader({
            "available": True, "verdict_line": "All agree",
            "confluence_line": "", "entry_line": "",
            "validity_line": "", "as_of": stamp, "rows": []})
        assert clean["available"] is False, stamp
        assert not _signal_entry(_signal_page(
            header={"timestamp": stamp})), stamp
    evil_dt = datetime.datetime.now(
        datetime.timezone.utc).replace(
            tzinfo=FakeTZ(datetime.timedelta(hours=15)))
    assert not _reader_avail(as_of=evil_dt)
    assert not _signal_entry(_signal_page(
        header={"timestamp": evil_dt}))
    bars = _bars(_now())
    bars[-1] = dict(bars[-1], time=evil_dt)
    page = _study_page(bars=bars)
    assert "4302" not in page
    # Honest fixed offsets serve.
    assert _reader_avail(
        as_of=datetime.datetime.now(datetime.timezone.utc))
    assert _signal_entry(_signal_page(header={
        "timestamp": datetime.datetime.now(
            datetime.timezone.utc).isoformat()}))
