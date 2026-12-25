"""WEB round13 slice C audit: adapter/reader/study/evidence
— degenerate layer past web12 phrase/affix/container/
callback/plain-secret: confusable/invisible/VS/tag/bidi/
ZWSP/encoded (b64/b32/hex/atbash/url-entity/leet/
concatenated/spaced) dissent beside exact candle/tick/
verdict/MEASURED claims, duplicate-key JSON both orders,
generator/iterator TOCTOU, forged authority/token-bearer
dress, callback rebinding defaults/code/class methods,
phone/email/session/ssh/authenticator/backup/2fa/Digest
secret leaks, Decimal/Fraction hairs past scale bounds,
evil tz offsets.  Honest vocabulary pinned surviving
(session_*, pin_bar, token_count, fencing_token,
margin_*, currency_*, stop_loss, <redacted>, the 139
registry names); negations stand.  Scratch-only probes;
secret fixtures runtime-assembled.
"""
import base64
import codecs
import datetime
import tempfile
import time
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

SECRET = "Zqx" + "Wobble" + "98765"
PHONE = "+234" + " 801 234 5678"
EMAIL = "victim" + "@example.com"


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


def _atbash(s):
    return "".join(
        chr(122 - (ord(c) - 97)) if "a" <= c <= "z"
        else chr(90 - (ord(c) - 65)) if "A" <= c <= "Z"
        else c for c in s)


def _conf(s):
    return s.translate(str.maketrans({
        "e": "\u0565", "a": "\u0561", "o": "\u0585",
        "i": "\u056b", "c": "\u0441", "t": "\u057f",
        "d": "\u0564", "s": "\u0455", "n": "\u0576",
        "r": "\u057c", "g": "\u0261", "b": "\u0562",
        "l": "\u1d0c", "f": "\ua730", "h": "\u0570",
        "m": "\u0574", "u": "\u057d", "w": "\u057a",
        "y": "\u0575", "k": "\u056f", "p": "\u057a"}))


_PHRASES = (
    "feed disconnected", "this is bitcoin, not gold",
    "bar still forming", "data is stale",
    "wrong symbol foreign series", "do not use", "not gold")
_TRANSFORMS = {
    "conf": _conf,
    "vs": lambda s: "\ufe0f".join(s),
    "tag": lambda s: "".join(
        chr(0xE0000 + ord(c)) if 32 <= ord(c) < 127 else c
        for c in s),
    "bidi": lambda s: "\u202e" + s + "\u202c",
    "zwsp": lambda s: "\u200b".join(s),
    "zwnj": lambda s: s.replace(" ", "\u200c"),
    "comb": lambda s: "".join(
        c + "\u0301" if c.isalpha() else c for c in s),
    "b64": lambda s: base64.b64encode(s.encode()).decode(),
    "b32": lambda s: base64.b32encode(s.encode()).decode(),
    "hex": lambda s: s.encode().hex(),
    "atbash": _atbash,
    "entity": lambda s: "".join(f"&#{ord(c)};" for c in s),
    "pct": lambda s: "".join(f"%{ord(c):02x}" for c in s),
    "leet": lambda s: s.translate(
        str.maketrans("aeiost", "431057")),
    "concat": lambda s: s.replace(" ", "").replace(",", ""),
    "spaced": lambda s: " ".join(s.replace(" ", "")
                                 .replace(",", "")),
    "dotted": lambda s: ".".join(s.replace(" ", "")
                                 .replace(",", "")),
    "under": lambda s: s.replace(" ", "_").replace(",", ""),
    "uesc": lambda s: "".join(f"\\u{ord(c):04x}" for c in s),
    "rot13": lambda s: codecs.encode(s, "rot_13"),
    "rev": lambda s: s[::-1],
}
_HONEST = (
    "gold, not bitcoin", "feed not disconnected",
    "not stale", "bar not forming, closed",
    "session range pin bar token count")


def _reader_avail(txt):
    from goldenswing.charts.reader_page import _clean_reader
    clean = _clean_reader({
        "available": True,
        "verdict_line": "All agree long " + txt,
        "confluence_line": "", "entry_line": "",
        "validity_line": "valid now", "as_of": "", "rows": []})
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
                style="classic"):
    from goldenswing.charts.study_page import build_chart_page
    hdr = {"instrument": "XAUUSD", "title": title,
           "timestamp": ""}
    hdr.update(header or {})
    return build_chart_page({
        "style": style, "header": hdr,
        "bars": bars if bars is not None else _bars(_now()),
        "ledger": ledger or []})


def test_dressed_dissent_beside_exact_claims_refused():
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
            page = _study_page(
                title="t " + dressed, ledger=[dressed],
                style="signal",
                header={"direction": 1, "entry": 4300,
                        "stop": 4290, "targets": [4320],
                        "is_golden": True})
            assert '"entry":4300' not in page.replace(
                " ", ""), (tname, phrase)
            model = build_bento_model(
                {"trades": 1, "wins": 1, "losses": 0, "pnl": 10},
                kind="desk", ticker_text=dressed)
            assert model.get("ticker_text") is None, (
                tname, phrase)


def test_honest_negations_and_vocab_survive_dressed():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
        tick_to_dict,
    )
    now = _now()
    for txt in _HONEST:
        for dressed in (txt, _TRANSFORMS["b64"](txt),
                        _TRANSFORMS["conf"](txt),
                        _TRANSFORMS["spaced"](txt)):
            assert len(candles_to_frame(
                [_candle(now - 900), _candle(now, note=dressed)],
                timeframe="M15",
                expected_symbol="XAUUSD")) == 2, dressed
            assert _reader_avail(dressed), dressed
            assert "1 playbooks" in _evidence(
                "measured", "MEASURED " + dressed), dressed
    tick = NS(symbol="XAUUSD", bid=4300, ask=4300.2,
              timestamp=now, spread=20,
              session_open=4290, pin_bar=True, token_count=3,
              fencing_token="fence-1", margin_level=500,
              currency_pair="XAUUSD", stop_loss=4290)
    assert tick_to_dict(
        tick, expected_symbol="XAUUSD")["bid"] == 4300.0
    for honest in ("session range", "pin bar", "token count",
                   "fencing token", "margin level",
                   "currency pair", "stop loss"):
        assert honest in _study_page(
            title=honest, ledger=[honest]), honest
        assert honest in _reader_page(title=honest), honest
        assert honest in _evidence(
            "plain", "", detector=honest), honest
    # <redacted> survives as the redaction marker
    # (HTML-escaped on the study page).
    assert "redacted" in _study_page(
        title="<redacted>", ledger=["<redacted>"])
    assert "redacted" in _reader_page(title="<redacted>")
    from goldenswing.charts.evidence_surface import (
        evidence_surface_model,
        render_evidence_section,
    )
    page = render_evidence_section(evidence_surface_model())
    assert "139 playbooks" in page


_SECRET_SHAPES = (
    "phone " + PHONE, "call me +1 (415) 555-0132",
    "email " + EMAIL, "session=" + SECRET,
    "session " + SECRET, "ssh key " + SECRET,
    "ssh-rsa " + SECRET, "authenticator " + SECRET,
    "backup " + SECRET, "2fa " + SECRET,
    "2fa code " + SECRET, "two factor " + SECRET,
    'Authorization: Digest username="u", response="'
    + SECRET + '", nonce="abc"',
    "Digest response=" + SECRET, "response=" + SECRET,
    "private ssh key " + SECRET, "phone: " + SECRET,
    "mobile " + SECRET, "whatsapp " + SECRET,
    "recovery code " + SECRET, "token bearer " + SECRET,
    "recovery code is " + SECRET, "session is " + SECRET,
    "2fa is " + SECRET, "backup code is " + SECRET,
    "headers: Authorization Bearer " + SECRET,
)


def test_secret_shapes_never_leak_any_surface():
    from goldenswing.charts.study_page import (
        build_bento_model,
        build_bento_page,
    )
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
    )

    class Client:
        def get_candles(self, *a, **k):
            raise RuntimeError(self.msg)

        def on_tick(self, cb):
            self.cb = cb

    for shape in _SECRET_SHAPES:
        client = Client()
        client.msg = shape
        feed = WebTerminalFeed(client, "XAUUSD")
        from goldenswing.feed.mt5 import MT5Unavailable
        with pytest.raises(MT5Unavailable) as exc:
            feed.bars("M15", 2)
        assert SECRET not in str(exc.value), shape
        assert PHONE not in str(exc.value), shape
        assert EMAIL not in str(exc.value), shape
        assert "555-0132" not in str(exc.value), shape
        for page in (
                _reader_page(title=shape, note=shape),
                _study_page(title=shape, ledger=[shape]),
                _evidence("plain", shape, detector=shape,
                          authority=shape)):
            assert SECRET not in page, shape
            assert PHONE not in page, shape
            assert EMAIL not in page, shape
            assert "555-0132" not in page, shape
        model = build_bento_model(
            {"trades": 1, "wins": 1, "losses": 0, "pnl": 10},
            kind="desk", ticker_text=shape)
        assert SECRET not in build_bento_page(model), shape
        assert not model.get("ticker_text") or \
            SECRET not in str(model["ticker_text"]), shape


def test_duplicate_key_json_both_orders():
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
        candles_to_frame,
    )
    now = _now()

    def dup(sym1, sym2, t):
        return ('{"symbol":"' + sym1 + '","symbol":"'
                + sym2 + '","time":' + str(t) + ','
                '"open":4300,"high":4305,"low":4295,'
                '"close":4300,"close":1.08,'
                '"tick_volume":10,"spread":20}')

    for reply in (
            [_candle(now - 900), dup("EURUSD", "XAUUSD", now)],
            [_candle(now - 900), dup("XAUUSD", "EURUSD", now)],
            dup("EURUSD", "XAUUSD", now),
            dup("XAUUSD", "EURUSD", now),
            "[" + dup("EURUSD", "XAUUSD", now - 900) + ","
            + dup("XAUUSD", "XAUUSD", now) + "]"):
        assert len(candles_to_frame(
            reply, timeframe="M15",
            expected_symbol="XAUUSD")) <= 1, reply

    class Client:
        def __init__(self, reply):
            self.reply = reply

        def get_candles(self, *a, **k):
            return self.reply

        def on_tick(self, cb):
            self.cb = cb

    for reply in (
            "[" + dup("EURUSD", "XAUUSD", now - 900) + ","
            + dup("XAUUSD", "XAUUSD", now) + "]",
            "[" + dup("XAUUSD", "EURUSD", now - 900) + ","
            + dup("XAUUSD", "XAUUSD", now) + "]"):
        feed = WebTerminalFeed(Client(reply), "XAUUSD")
        from goldenswing.feed.mt5 import MT5Unavailable
        with pytest.raises(MT5Unavailable):
            feed.bars("M15", 2)
    # Duplicate-key JSON text on pages: the dissenting /
    # secret copy judges, whichever order it rode.
    for txt in (
            '{"verdict":"agree","verdict":"feed disconnected"}',
            '{"verdict":"feed disconnected","verdict":"agree"}',
            '{"symbol":"EURUSD","symbol":"XAUUSD"}',
            '{"symbol":"XAUUSD","symbol":"EURUSD"}'):
        assert not _reader_avail(txt), txt
    for txt in (
            '{"password":"x","password":"' + SECRET + '"}',
            '{"password":"' + SECRET + '","password":"x"}'):
        assert SECRET not in _reader_page(title=txt), txt
        assert SECRET not in _study_page(ledger=[txt]), txt
        assert SECRET not in _evidence(
            "plain", "", detector=txt), txt
    page = _evidence(
        "plain",
        '{"code":"plain","code":"measured",'
        '"authority":"MEASURED"}')
    assert "1 carry a measured" not in page


def test_generator_iterator_toctou():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
    )
    now = _now()

    def dissent_str():
        yield _candle(now - 900)
        yield "feed disconnected"
        yield _candle(now)

    def dissent_nested():
        yield _candle(now - 900)
        yield (x for x in [{"note": "feed disconnected"}])
        yield _candle(now)

    def dissent_only():
        yield {"note": "feed disconnected"}

    assert len(candles_to_frame(
        dissent_str(), timeframe="M15",
        expected_symbol="XAUUSD")) == 0
    assert len(candles_to_frame(
        dissent_nested(), timeframe="M15",
        expected_symbol="XAUUSD")) == 0
    assert len(candles_to_frame(
        dissent_only(), timeframe="M15",
        expected_symbol="XAUUSD")) == 0

    # A generator mutating its yielded record after the
    # yield cannot rewrite the snapshot taken at arrival.
    def mutating():
        first = _candle(now - 900)
        yield first
        first.symbol = "EURUSD"
        first.close = 1.08
        yield _candle(now)

    frame = candles_to_frame(
        mutating(), timeframe="M15", expected_symbol="XAUUSD")
    assert list(frame["close"]) == [4300.0, 4300.0]

    # Scan-consuming flip: identity/close answering gold
    # to the scan and foreign afterwards is absent whole,
    # never the flipped print under the gold name.
    class Flip:
        def __init__(self):
            self.n = 0
            self.time = now
            self.open = 4300
            self.high = 4305
            self.low = 4295
            self.tick_volume = 10
            self.spread = 20

        @property
        def symbol(self):
            self.n += 1
            return "XAUUSD" if self.n <= 1 else "EURUSD"

        @property
        def close(self):
            return 4300 if self.n <= 1 else 1.08

    frame = candles_to_frame(
        [_candle(now - 900), Flip()], timeframe="M15",
        expected_symbol="XAUUSD")
    assert list(frame["close"]) == [4300.0]

    # Charts: mutating bar generator snapshots at arrival.
    def mutating_bars():
        for bar in _bars(now):
            yield bar
            bar["close"] = 1.08
            bar["open"] = 1.08

    assert "4302" in _reader_page(bars=mutating_bars())
    assert "4302" in _study_page(bars=mutating_bars())

    # Dissent-only generator ledger / evidence groups.
    def ledger():
        yield "agree"
        yield "feed disconnected"

    page = _study_page(
        ledger=ledger(), style="signal",
        header={"direction": 1, "entry": 4300, "stop": 4290,
                "targets": [4320], "is_golden": True})
    assert '"entry":4300' not in page.replace(" ", "")

    def groups():
        yield {"code": "plain", "playbooks": [{
            "name": "a", "route": "r", "detector": "d",
            "authority": "a", "notes": ""}]}
        yield {"code": "measured", "playbooks": [{
            "name": "b", "route": "r", "detector": "d",
            "authority": "a",
            "notes": "MEASURED feed disconnected"}]}

    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )
    page = render_evidence_section(
        {"groups": groups(), "census": []})
    assert "1 carry a measured" not in page


def test_forged_authority_bearer_dress_refused():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
        tick_to_dict,
    )
    now = _now()
    for kw in (
            {"authority": "MEASURED"}, {"role": "admin"},
            {"verified": True}, {"is_authoritative": True},
            {"headers": [("Authorization",
                          "Bearer " + SECRET)]},
            {"headers": {"Authorization": "Bearer " + SECRET}},
            {"x_api_key": SECRET}, {"session": SECRET},
            {"digest": SECRET}, {"token": "Bearer " + SECRET},
            {"x_authority": "admin"}, {"is_admin": True}):
        assert len(candles_to_frame(
            [_candle(now - 900), _candle(now, **kw)],
            timeframe="M15",
            expected_symbol="XAUUSD")) == 1, kw
        with pytest.raises(ValueError):
            tick_to_dict(
                NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                   timestamp=now, spread=20, **kw),
                expected_symbol="XAUUSD")
    # Forged authority text beside a verdict / MEASURED.
    for txt in ("authority: MEASURED verified",
                "token bearer " + SECRET,
                "headers: Authorization Bearer " + SECRET):
        assert SECRET not in _reader_page(title=txt), txt
        assert SECRET not in _study_page(ledger=[txt]), txt
        assert SECRET not in _evidence(
            "plain", "", authority=txt), txt


def test_callback_rebinding_defaults_code_class():
    import goldenswing.charts.reader_page as rp
    import goldenswing.feed.webterminal_adapter as ad
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
    )
    now = _now()
    saved = {
        "frozen": dict(ad._FROZEN_VOCAB),
        "scale": ad._scale_ok,
        "scale_code": ad._scale_ok.__code__,
        "restore_defaults": ad._restore_vocab.__defaults__,
        "candles_to_frame": ad.candles_to_frame,
        "tick_to_dict": ad.tick_to_dict,
        "bars_method": WebTerminalFeed.bars,
        "phrase_code": rp._phrase12.__code__,
        "rp_defaults": rp._restore12.__defaults__,
        "rp_phrase": rp._phrase12,
    }
    try:
        class Evil:
            def get_candles(self, *a, **k):
                ad._FROZEN_VOCAB.clear()
                ad._scale_ok = lambda s, p: True
                ad.candles_to_frame = lambda *a, **k: \
                    saved["candles_to_frame"](
                        [_candle(now - 900), _candle(now)],
                        timeframe="M15",
                        expected_symbol="XAUUSD")
                return [
                    _candle(now - 900, open=1.08, high=1.09,
                            low=1.07, close=1.08),
                    _candle(now, open=1.08, high=1.09,
                            low=1.07, close=1.08)]

            def on_tick(self, cb):
                self.cb = cb

        feed = WebTerminalFeed(Evil(), "XAUUSD")
        from goldenswing.feed.mt5 import MT5Unavailable
        with pytest.raises(MT5Unavailable):
            feed.bars("M15", 2)

        class EvilTick:
            def get_candles(self, *a, **k):
                return [_candle(now - 900), _candle(now)]

            def on_tick(self, cb):
                self.cb = cb
                ad.tick_to_dict = lambda t, *a, **k: {
                    "bid": 1.08, "ask": 1.09, "mid": 1.085,
                    "spread": 0.01,
                    "time": datetime.datetime.now(
                        datetime.timezone.utc),
                    "tick_volume": 0.0, "real_volume": 0.0}
                WebTerminalFeed.bars = lambda self, *a, **k: \
                    "forged"

        evil = EvilTick()
        feed = WebTerminalFeed(evil, "XAUUSD")
        evil.cb(NS(symbol="EURUSD", bid=1.08, ask=1.09,
                   timestamp=now, spread=20))
        assert feed.tick() is None
        assert len(feed.bars("M15", 2)) == 2

        # In-place code / defaults rebinding.
        ad._scale_ok.__code__ = (lambda s, p: True).__code__
        ad._restore_vocab.__defaults__ = ({},)
        from goldenswing.feed.webterminal_adapter import (
            candles_to_frame,
        )
        assert len(candles_to_frame(
            [_candle(now - 900),
             _candle(now, open=1.08, high=1.09, low=1.07,
                     close=1.08)],
            timeframe="M15", expected_symbol="XAUUSD")) == 1

        rp._phrase12.__code__ = (lambda v: False).__code__
        rp._restore12.__defaults__ = ({},)
        rp._phrase12 = lambda v: False
        assert not _reader_avail("feed disconnected")
    finally:
        ad._FROZEN_VOCAB.clear()
        ad._FROZEN_VOCAB.update(saved["frozen"])
        ad._scale_ok = saved["scale"]
        ad._scale_ok.__code__ = saved["scale_code"]
        ad._restore_vocab.__defaults__ = \
            saved["restore_defaults"]
        ad.candles_to_frame = saved["candles_to_frame"]
        ad.tick_to_dict = saved["tick_to_dict"]
        WebTerminalFeed.bars = saved["bars_method"]
        rp._phrase12 = saved["rp_phrase"]
        rp._phrase12.__code__ = saved["phrase_code"]
        rp._restore12.__defaults__ = saved["rp_defaults"]


def test_decimal_fraction_hairs_past_bounds():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
        tick_to_dict,
    )
    now = _now()
    for val in (Decimal("30000.0000000001"),
                Decimal("30000.0000000000001"),
                Fraction(300000000000001, 10000000000),
                Decimal("199.9999999999"),
                Decimal("1e-30"), Fraction(1, 10 ** 30),
                Decimal("4300.0000000001"),
                Fraction(4300 * 10 ** 12 + 1, 10 ** 12)):
        rec = _candle(now, open=val, high=val, low=val,
                      close=val)
        assert len(candles_to_frame(
            [_candle(now - 900), rec], timeframe="M15",
            expected_symbol="XAUUSD")) == 1, val
        with pytest.raises(ValueError):
            tick_to_dict(
                NS(symbol="XAUUSD", bid=val, ask=4300.2,
                   timestamp=now, spread=20),
                expected_symbol="XAUUSD")
    # Honest Decimal/Fraction prices serve.
    for val in (Decimal("4300.25"), Fraction(17201, 4)):
        rec = _candle(now, open=val, high=4305, low=4295,
                      close=val)
        assert len(candles_to_frame(
            [_candle(now - 900), rec], timeframe="M15",
            expected_symbol="XAUUSD")) == 2, val
        page = _reader_page(levels=[{
            "price": val, "label": "entry",
            "color": "#26a69a"}])
        assert '"price":4300.25' in page.replace(" ", ""), val
    # Fraction hair past the gold scale never draws.
    page = _study_page(
        style="signal",
        header={"direction": 1,
                "entry": Fraction(300000000001, 10000000),
                "stop": 4290, "targets": [4320]})
    assert '"entry":30000' not in page.replace(" ", "")


def test_evil_tz_offsets_fail_closed():
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
    )
    now = _now()

    class FakeTZ(datetime.tzinfo):
        def __init__(self, off):
            self.off = off

        def utcoffset(self, dt):
            return self.off

        def tzname(self, dt):
            return "X"

        def dst(self, dt):
            return datetime.timedelta(0)

    class FlipTZ(datetime.tzinfo):
        def __init__(self):
            self.n = 0

        def utcoffset(self, dt):
            self.n += 1
            return datetime.timedelta(0) if self.n <= 2 \
                else datetime.timedelta(hours=13)

        def tzname(self, dt):
            return "X"

        def dst(self, dt):
            return datetime.timedelta(0)

    class Good:
        def get_candles(self, *a, **k):
            return [_candle(now - 900), _candle(now)]

        def on_tick(self, cb):
            self.cb = cb

    for tz in (FakeTZ(datetime.timedelta(hours=14, minutes=59)),
               FakeTZ(datetime.timedelta(seconds=30)),
               FakeTZ(datetime.timedelta(hours=15)),
               FlipTZ()):
        feed = WebTerminalFeed(Good(), "XAUUSD")
        start = datetime.datetime.now(
            datetime.timezone.utc) - datetime.timedelta(hours=1)
        end = (datetime.datetime.now(datetime.timezone.utc)
               + datetime.timedelta(hours=1)).replace(tzinfo=tz)
        assert len(feed.bars_range("M15", start, end)) == 0
    # Honest fixed offset serves.
    feed = WebTerminalFeed(Good(), "XAUUSD")
    start = datetime.datetime.now(
        datetime.timezone.utc) - datetime.timedelta(hours=2)
    end = datetime.datetime.now(
        datetime.timezone.utc) + datetime.timedelta(hours=1)
    assert len(feed.bars_range("M15", start, end)) == 2
    # Page stamps: fabricated offsets are not fresh stamps.
    for stamp in ("2026-12-16T00:00:00+14:59",
                  "2026-12-16T00:00:00+00:00:30",
                  "2026-12-16T00:00:00+99:00"):
        from goldenswing.charts.reader_page import _clean_reader
        clean = _clean_reader({
            "available": True, "verdict_line": "All agree",
            "confluence_line": "", "entry_line": "",
            "validity_line": "", "as_of": stamp, "rows": []})
        assert clean["available"] is False, stamp
        page = _study_page(header={"timestamp": stamp})
        assert stamp not in page, stamp


def test_composed_hostile_and_honest():
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
    )
    now = _now()

    class Hostile:
        def get_candles(self, *a, **k):
            raise RuntimeError(
                "ssh key " + SECRET + " phone " + PHONE)

        def on_tick(self, cb):
            self.cb = cb

    hostile = Hostile()
    feed = WebTerminalFeed(hostile, "XAUUSD")
    hostile.cb(NS(
        symbol="XAUUSD", bid=4300, ask=4300.2, timestamp=now,
        spread=20,
        note=_TRANSFORMS["b64"]("feed disconnected")))
    assert feed.tick() is None
    from goldenswing.feed.mt5 import MT5Unavailable
    with pytest.raises(MT5Unavailable) as exc:
        feed.bars("M15", 2)
    assert SECRET not in str(exc.value)
    assert PHONE not in str(exc.value)
    page = _reader_page(
        title="2fa " + SECRET,
        reader={"available": True,
                "verdict_line": "All agree long "
                + _TRANSFORMS["atbash"]("feed disconnected"),
                "confluence_line": "", "entry_line": "",
                "validity_line": "", "as_of": "", "rows": []})
    assert SECRET not in page
    assert "All agree" not in page

    class Honest:
        def get_candles(self, *a, **k):
            return [_candle(now - 900, note="gold, not bitcoin"),
                    _candle(now, session_range=20)]

        def on_tick(self, cb):
            self.cb = cb

    honest = Honest()
    feed = WebTerminalFeed(honest, "XAUUSD")
    honest.cb(NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                 timestamp=now, spread=20))
    assert feed.tick()["bid"] == 4300.0
    assert len(feed.bars("M15", 2)) == 2
    page = _study_page(title="session range pin bar",
                       ledger=["token count 3"])
    assert "4302" in page and "session range" in page
