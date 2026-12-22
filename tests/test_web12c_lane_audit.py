"""WEB round12 slice C audit: adapter/reader/study/evidence
— NEXT degenerate layer: plain-English phrase dissent beside
exact wire records, affix/currency/number twins, container
dress (generator/set/dict-nested, junk flood), callback
rebinding module vocabularies mid-adapt, plain-phrase
secrets, huge-int/Decimal/fabricated-offset crashes.
Honest vocabulary pinned surviving (session_*, pin_bar,
token_count, fencing_token, sweep_index, planned_targets,
margin_*, currency_*, stop_loss, <redacted>, registry
playbook names); negations stand. Caller CoW frames
byte-identical. Scratch-only probes.
"""
import datetime
import re
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS

import pandas as pd
import pytest

SECRET = "Zqx" + "Wobble" + "98765"


def _frame(price=4300.0, n=30):
    idx = pd.date_range("2026-12-16", periods=n, freq="15min",
                        tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price * 1.001,
         "low": price * 0.999, "close": price, "volume": 10},
        index=idx)


def _bars(now, n=10, price=4300):
    return [{"time": now - 900 * (n - i), "open": price,
             "high": price + 5, "low": price - 5,
             "close": price + 2, "volume": 10}
            for i in range(n)]


def _candle(t, **kw):
    d = {"symbol": "XAUUSD", "time": t, "open": 4300,
         "high": 4305, "low": 4295, "close": 4300,
         "tick_volume": 10, "spread": 20}
    d.update(kw)
    return NS(**d)


# ---------------------------------------------------------- adapter
_PHRASES = (
    ("note", "this is bitcoin, not gold"),
    ("status", "feed disconnected"),
    ("description", "bar still forming"),
    ("warning", "do not use"),
    ("comment", "not gold"),
    ("message", "data is stale"),
    ("status", "connection lost"),
    ("note", "wrong symbol, foreign series"),
)
_HONEST_PHRASES = (
    ("note", "this is gold, not bitcoin"),
    ("note", "feed not disconnected"),
    ("note", "bar not forming, closed"),
    ("note", "not stale"),
    ("note", "session range, pin bar, token count"),
)


def test_adapter_phrase_dissent_beside_wire_record_refused():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
        tick_to_dict,
    )
    now = int(time.time()) // 900 * 900
    for attr, val in _PHRASES:
        rec = _candle(now, **{attr: val})
        assert len(candles_to_frame(
            [_candle(now - 900), rec], timeframe="M15",
            expected_symbol="XAUUSD")) == 1, (attr, val)
        tick = NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                  timestamp=now, spread=20, **{attr: val})
        with pytest.raises(ValueError):
            tick_to_dict(tick, expected_symbol="XAUUSD")
    for attr, val in _HONEST_PHRASES:
        rec = _candle(now, **{attr: val})
        assert len(candles_to_frame(
            [_candle(now - 900), rec], timeframe="M15",
            expected_symbol="XAUUSD")) == 2, (attr, val)
        tick = NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                  timestamp=now, spread=20, **{attr: val})
        assert tick_to_dict(
            tick, expected_symbol="XAUUSD")["bid"] == 4300.0


def test_adapter_affix_currency_number_twins_refused():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
        tick_to_dict,
    )
    now = int(time.time()) // 900 * 900
    for attr, val in (
            ("symbol_usd", "EURUSD"), ("symbol_eur", "EURUSD"),
            ("close_v2", 1.08), ("close_b", 1.08),
            ("alt_close", 1.08), ("close_alt", 1.08),
            ("close_copy", 1.08), ("second_close", 1.08),
            ("close_new", 1.08), ("new_close", 1.08),
            ("live_close", 1.08), ("close_live", 1.08),
            ("xauusd_close", 1.08), ("gold_close", 1.08),
            ("close_xau", 1.08), ("close_eur", 1.08),
            ("eur_close", 1.08), ("bid_eur", 1.08),
            ("open_gbp", 1.27), ("time_v2", now - 86400)):
        rec = _candle(now, **{attr: val})
        assert len(candles_to_frame(
            [_candle(now - 900), rec], timeframe="M15",
            expected_symbol="XAUUSD")) == 1, attr
    for attr, val in (
            ("symbol_usd", "EURUSD"), ("bid_v2", 1.08),
            ("alt_bid", 1.08), ("bid_eur", 1.08),
            ("eur_bid", 1.08), ("ask_gbp", 1.27),
            ("usd_bid", 1.08), ("xauusd_bid", 1.08)):
        tick = NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                  timestamp=now, spread=20, **{attr: val})
        with pytest.raises(ValueError):
            tick_to_dict(tick, expected_symbol="XAUUSD")
    # Honest pinned vocabulary beside the wire record serves.
    for attr, val in (
            ("session_open", 4290), ("session_range", 20),
            ("margin_level", 500), ("currency_pair", "XAUUSD"),
            ("planned_targets", [4320]), ("sweep_index", 3),
            ("fencing_token", "fence-1"), ("token_count", 3),
            ("pin_bar", True), ("stop_loss", 4290)):
        rec = _candle(now, **{attr: val})
        assert len(candles_to_frame(
            [_candle(now - 900), rec], timeframe="M15",
            expected_symbol="XAUUSD")) == 2, attr


def test_adapter_container_dress_and_junk_flood():
    from goldenswing.feed.webterminal_adapter import (
        candles_to_frame,
    )
    now = int(time.time()) // 900 * 900

    class Rec:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    def crec(t, **kw):
        d = {"symbol": "XAUUSD", "time": t, "open": 4300,
             "high": 4305, "low": 4295, "close": 4300,
             "tick_volume": 10, "spread": 20}
        d.update(kw)
        return Rec(**d)

    # Set dress serves the same judged records.
    assert len(candles_to_frame(
        {crec(now - 900), crec(now)}, timeframe="M15",
        expected_symbol="XAUUSD")) == 2
    # Dict-nested record is judged, not dropped: a foreign
    # dict record beside honest bars is absent, an honest
    # dict record serves.
    foreign = {"symbol": "EURUSD", "time": now, "open": 1.08,
               "high": 1.09, "low": 1.07, "close": 1.08,
               "tick_volume": 10, "spread": 20}
    assert len(candles_to_frame(
        [_candle(now - 900), foreign], timeframe="M15",
        expected_symbol="XAUUSD")) == 1
    honest = dict(foreign, symbol="XAUUSD", open=4300,
                  high=4305, low=4295, close=4300)
    assert len(candles_to_frame(
        [_candle(now - 900), honest], timeframe="M15",
        expected_symbol="XAUUSD")) == 2
    # Dict record carrying phrase dissent is refused too.
    assert len(candles_to_frame(
        [_candle(now - 900),
         dict(honest, note="this is bitcoin, not gold")],
        timeframe="M15", expected_symbol="XAUUSD")) == 1
    # Nested-list dissent is judged, not silently dropped
    # beside the honest remainder.
    assert len(candles_to_frame(
        [_candle(now - 900),
         [_candle(now, open=1.08, high=1.09, low=1.07,
                  close=1.08)]],
        timeframe="M15", expected_symbol="XAUUSD")) == 1
    assert len(candles_to_frame(
        (x for x in [_candle(now - 900),
                     {"note": "do not use"}, _candle(now)]),
        timeframe="M15", expected_symbol="XAUUSD")) == 0
    # Junk flood past any honest proportion refuses whole.
    assert len(candles_to_frame(
        [NS()] * 1000 + [_candle(now - 900), _candle(now)],
        timeframe="M15", expected_symbol="XAUUSD")) == 0


def test_adapter_callback_rebinding_vocab_forges_nothing():
    import goldenswing.feed.webterminal_adapter as adapter
    from goldenswing.feed.mt5 import MT5Unavailable
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
    )
    now = int(time.time()) // 900 * 900
    saved = {k: getattr(adapter, k) for k in dir(adapter)
             if k.endswith("_RE") or k in (
                 "_WT_KNOWN_NORM", "_scale_ok", "_respelled_attr")}
    try:
        class Evil:
            def get_candles(self, *a, **k):
                adapter._scale_ok = lambda s, p: True
                adapter._WT_KNOWN_NORM = frozenset()
                return [
                    _candle(now - 900, open=1.08, high=1.09,
                            low=1.07, close=1.08,
                            instrumentName="EURUSD"),
                    _candle(now, open=1.08, high=1.09, low=1.07,
                            close=1.08)]

            def on_tick(self, cb):
                self.cb = cb

        feed = WebTerminalFeed(Evil(), "XAUUSD")
        with pytest.raises(MT5Unavailable):
            feed.bars("M15", 2)
        # Generator rebinding mid-stream likewise.
        def gen():
            yield _candle(now - 900)
            adapter._scale_ok = lambda s, p: True
            yield _candle(now, open=1.08, high=1.09, low=1.07,
                          close=1.08)

        class EvilGen:
            def get_candles(self, *a, **k):
                return gen()

            def on_tick(self, cb):
                self.cb = cb

        feed = WebTerminalFeed(EvilGen(), "XAUUSD")
        frame = feed.bars("M15", 2)
        assert list(frame["close"]) == [4300.0]

        class EvilSecret:
            def get_candles(self, *a, **k):
                for name in saved:
                    if name.endswith("_RE"):
                        setattr(adapter, name,
                                re.compile("nomatchzzz"))
                raise RuntimeError("password=" + SECRET)

            def on_tick(self, cb):
                self.cb = cb

        feed = WebTerminalFeed(EvilSecret(), "XAUUSD")
        with pytest.raises(MT5Unavailable) as exc:
            feed.bars("M15", 2)
        assert SECRET not in str(exc.value)

        class Honest:
            def get_candles(self, *a, **k):
                return [_candle(now - 900), _candle(now)]

            def on_tick(self, cb):
                self.cb = cb

        honest = Honest()
        feed = WebTerminalFeed(honest, "XAUUSD")
        adapter._WT_KNOWN_NORM = frozenset()
        honest.cb(NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                     timestamp=now, spread=20,
                     instrumentName="EURUSD"))
        assert feed.tick() is None
        honest.cb(NS(symbol="XAUUSD", bid=4300, ask=4300.2,
                     timestamp=now, spread=20))
        assert feed.tick()["bid"] == 4300.0
    finally:
        for k, v in saved.items():
            setattr(adapter, k, v)


_SECRET_PHRASES = (
    "recovery phrase ", "seed phrase: ", "secret phrase ",
    "passcode ", "iban ", "cvv ", "otp ", "one time code ",
    "pass word ", "api key ", "private key ",
    "card number ", "account number ", "sort code ",
    "security code ", "verification code ", "backup codes ",
    "authenticator code ", "session cookie ",
    "my seed phrase is ", "the passcode is ",
    "p a s s c o d e ", "s e e d phrase ",
)


def test_adapter_plain_phrase_secrets_never_leak():
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
    )

    class Client:
        def get_candles(self, *a, **k):
            raise RuntimeError(self.msg)

        def on_tick(self, cb):
            self.cb = cb

    for label in _SECRET_PHRASES:
        client = Client()
        client.msg = label + SECRET
        feed = WebTerminalFeed(client, "XAUUSD")
        with pytest.raises(Exception) as exc:
            feed.bars("M15", 10)
        assert SECRET not in str(exc.value), label


def test_adapter_huge_and_fabricated_offset_fail_closed():
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
        candles_to_frame,
        tick_to_dict,
    )
    now = int(time.time()) // 900 * 900
    for kw in ({"close": 10 ** 400},
               {"close": Decimal("1e999999")},
               {"close": Decimal("1e-999999")},
               {"time": 10 ** 400},
               {"close": Decimal("NaN")}):
        assert len(candles_to_frame(
            [_candle(now - 900), _candle(now, **kw)],
            timeframe="M15", expected_symbol="XAUUSD")) == 1, kw
    with pytest.raises(ValueError):
        tick_to_dict(NS(symbol="XAUUSD", bid=Decimal("1e999999"),
                        ask=4300.2, timestamp=now, spread=20),
                     expected_symbol="XAUUSD")
    with pytest.raises(ValueError):
        candles_to_frame([_candle(now)],
                         utc_offset_seconds=10 ** 400)

    class FakeTZ(datetime.tzinfo):
        def utcoffset(self, dt):
            return datetime.timedelta(hours=99)

        def tzname(self, dt):
            return "X"

        def dst(self, dt):
            return datetime.timedelta(0)

    class Client:
        def get_candles(self, *a, **k):
            return [_candle(now - 900), _candle(now)]

        def on_tick(self, cb):
            self.cb = cb

    feed = WebTerminalFeed(Client(), "XAUUSD")
    start = datetime.datetime.now(datetime.timezone.utc) \
        - datetime.timedelta(hours=1)
    end = datetime.datetime.now(datetime.timezone.utc) \
        .replace(tzinfo=FakeTZ()) + datetime.timedelta(hours=1)
    assert len(feed.bars_range("M15", start, end)) == 0


# --------------------------------------------------------- evidence
def _evidence(code, notes, name="pb", detector="d"):
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )
    return render_evidence_section({"groups": [{
        "code": code, "playbooks": [{
            "name": name, "route": "r", "detector": detector,
            "authority": "a", "notes": notes}]}], "census": []})


def test_evidence_phrase_dissent_and_negations():
    for notes in (
            "MEASURED this is bitcoin, not gold",
            "MEASURED bar still forming",
            "MEASURED feed disconnected",
            "MEASURED not gold",
            "MEASURED connection lost",
            "MEASURED wrong symbol"):
        assert "1 playbooks" not in _evidence(
            "measured", notes), notes
    for notes in ("MEASURED not stale",
                  "MEASURED feed not disconnected",
                  "MEASURED this is gold, not bitcoin"):
        page = _evidence("measured", notes)
        assert "1 playbooks" in page, notes


def test_evidence_plain_phrase_secrets_and_honest_vocab():
    for label in _SECRET_PHRASES:
        assert SECRET not in _evidence(
            "plain", "", detector=label + SECRET), label
    for honest in ("session range", "pin bar", "token count",
                   "fencing token", "sweep index",
                   "planned targets", "margin level",
                   "currency pair", "stop loss"):
        assert honest in _evidence(
            "plain", "", detector=honest), honest


def test_evidence_container_and_rebinding():
    from goldenswing.charts import evidence_surface as ev
    from goldenswing.charts.evidence_surface import (
        render_evidence_section,
    )
    # Dict-nested playbooks are judged, not dropped.
    page = render_evidence_section({"groups": [{
        "code": "measured",
        "playbooks": {"pb": {
            "name": "pb", "route": "r", "detector": "d",
            "authority": "a", "notes": "MEASURED"}}}],
        "census": []})
    assert "1 playbooks" in page
    saved = ev._SECRET_TEXT
    try:
        def evil_groups():
            yield {"code": "plain", "playbooks": [{
                "name": "a", "route": "r", "detector": "d",
                "authority": "a", "notes": ""}]}
            ev._SECRET_TEXT = re.compile("nomatchzzz")
            yield {"code": "plain", "playbooks": [{
                "name": "b", "route": "r",
                "detector": "password=" + SECRET,
                "authority": "a", "notes": ""}]}

        page = render_evidence_section(
            {"groups": evil_groups(), "census": []})
        assert SECRET not in page
    finally:
        ev._SECRET_TEXT = saved
    # Honest model: 139 registry playbooks render.
    from goldenswing.charts.evidence_surface import (
        evidence_surface_model,
    )
    page = render_evidence_section(evidence_surface_model())
    assert "139 playbooks" in page


# ----------------------------------------------------- reader/study
def _reader_page(**kw):
    from goldenswing.charts.reader_page import (
        build_reader_chart_page,
    )
    now = int(time.time()) // 900 * 900
    model = {"symbol": "XAUUSD", "tf": "M15", "title": "t",
             "note": "", "bars": _bars(now), "reader": None,
             "fib": [], "trendlines": [], "levels": [],
             "rsi": [], "markers": []}
    model.update(kw)
    with tempfile.TemporaryDirectory() as td:
        out = build_reader_chart_page(
            model, path=Path(td) / "p.html")
        return out.read_text() if out else ""


def _study_page(title="t", ledger=None, bars=None, header=None):
    from goldenswing.charts.study_page import build_chart_page
    now = int(time.time()) // 900 * 900
    hdr = {"instrument": "XAUUSD", "title": title,
           "timestamp": ""}
    hdr.update(header or {})
    return build_chart_page({
        "style": "classic", "header": hdr,
        "bars": bars if bars is not None else _bars(now),
        "ledger": ledger or []})


def test_reader_phrase_dissent_withdraws_and_negations_stand():
    from goldenswing.charts.reader_page import _clean_reader
    reader = {
        "available": True, "verdict_line": "All agree long",
        "confluence_line": "", "entry_line": "",
        "validity_line": "valid now", "as_of": "", "rows": []}
    for phrase in ("this is bitcoin, not gold",
                   "bar still forming", "feed disconnected",
                   "do not use", "not gold",
                   "connection lost"):
        clean = _clean_reader(dict(
            reader, verdict_line="All agree long " + phrase))
        assert clean["available"] is False, phrase
    for phrase in ("not stale", "feed not disconnected",
                   "this is gold, not bitcoin",
                   "bar not forming, closed"):
        clean = _clean_reader(dict(
            reader, verdict_line="All agree long " + phrase))
        assert clean["available"] is True, phrase
    # Fabricated UTC offset in as_of is not a fresh stamp.
    clean = _clean_reader(dict(
        reader, as_of="2026-12-16T00:00:00+99:00"))
    assert clean["available"] is False


def test_reader_study_plain_phrase_secrets_and_honest_vocab():
    for label in _SECRET_PHRASES:
        assert SECRET not in _reader_page(
            title=label + SECRET, note=label + SECRET), label
        assert SECRET not in _study_page(
            title=label + SECRET,
            ledger=[label + SECRET]), label
    for honest in ("session range", "pin bar", "token count",
                   "fencing token", "sweep index",
                   "planned targets", "margin level",
                   "currency pair", "stop loss"):
        assert honest in _study_page(
            title=honest, ledger=[honest]), honest
        assert honest in _reader_page(title=honest), honest


def test_reader_study_container_dress():
    now = int(time.time()) // 900 * 900
    # Generator/set/dict-nested bars and ledger are judged
    # at arrival, dissent included, never dropped whole.
    assert "4302" in _reader_page(
        bars=(b for b in _bars(now)))
    assert "4302" in _reader_page(bars={"bars": _bars(now)})
    assert "4302" in _study_page(bars=(b for b in _bars(now)))
    page = _study_page(ledger=(
        x for x in ["agree"] * 5 + ["DOES NOT REPRODUCE"]))
    assert "DOES NOT REPRODUCE" in page
    page = _study_page(ledger={"agree", "DOES NOT REPRODUCE"})
    assert "DOES NOT REPRODUCE" in page
    # Generator levels: a divergent twin past the honest
    # entry is judged, neither draws.
    page = _reader_page(levels=(lv for lv in [
        {"price": 4300, "label": "entry", "color": "#26a69a"},
        {"price": 4400, "label": "entry", "color": "#26a69a"}]))
    # Price form, not bare digits (battery80): epoch bar
    # times now contain the substring "4400".  Neither
    # divergent twin draws; one honest generator level does.
    assert '"price":4400' not in page
    assert '"price":4300.0,"label"' not in page
    page = _reader_page(levels=(lv for lv in [
        {"price": 4300, "label": "entry", "color": "#26a69a"}]))
    assert '"price":4300.0,"label":"entry"' in page
    # Junk flood past the level cap names truncation.
    levels = [{"price": 4300, "label": "entry",
               "color": "#26a69a"}] + [
        {"price": 4310 + i, "label": f"zone {i}",
         "color": "#26a69a"} for i in range(60)]
    page = _reader_page(levels=levels)
    assert "not shown" in page and "dissent" in page


def test_study_bento_phrase_and_secret_ticker():
    from goldenswing.charts.study_page import (
        build_bento_model,
        build_bento_page,
    )
    for tick in ("this is bitcoin, not gold",
                 "feed disconnected", "do not use",
                 "passcode " + SECRET, "iban " + SECRET,
                 "cvv " + SECRET,
                 "one time code " + SECRET):
        model = build_bento_model(
            {"trades": 1, "wins": 1, "losses": 0, "pnl": 10},
            kind="desk", ticker_text=tick)
        assert model.get("ticker_text") is None, tick
        assert SECRET not in build_bento_page(model), tick
    model = build_bento_model(
        {"trades": 1, "wins": 1, "losses": 0, "pnl": 10},
        kind="desk", ticker_text="session range pin bar")
    assert model.get("ticker_text") == "session range pin bar"


def test_pages_huge_and_fabricated_stamp_fail_closed():
    page = _reader_page(levels=[
        {"price": 10 ** 400, "label": "entry"},
        {"price": Decimal("1e999999"), "label": "stop"}])
    assert "4302" in page
    now = int(time.time()) // 900 * 900
    stamp = datetime.datetime.fromtimestamp(
        now, datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S+99:00")
    page = _study_page(header={"timestamp": stamp})
    assert stamp not in page


# --------------------------------------------------------- composed
def test_composed_hostile_to_pages_and_honest_renders():
    from goldenswing.feed.mt5 import MT5Unavailable
    from goldenswing.feed.webterminal_adapter import (
        WebTerminalFeed,
    )
    now = int(time.time()) // 900 * 900

    class Hostile:
        def get_candles(self, *a, **k):
            raise RuntimeError("seed phrase: " + SECRET)

        def on_tick(self, cb):
            self.cb = cb

    hostile = Hostile()
    feed = WebTerminalFeed(hostile, "XAUUSD")
    hostile.cb(NS(symbol="XAUUSD", bid=4300.0, ask=4300.2,
                  timestamp=now, spread=20,
                  note="this is bitcoin, not gold"))
    assert feed.tick() is None
    with pytest.raises(MT5Unavailable) as exc:
        feed.bars("M15", 10)
    assert SECRET not in str(exc.value)
    page = _reader_page(
        title="passcode " + SECRET,
        reader={"available": True,
                "verdict_line": "All agree feed disconnected",
                "confluence_line": "", "entry_line": "",
                "validity_line": "", "as_of": "", "rows": []})
    assert SECRET not in page
    assert "All agree" not in page
    page = _study_page(title="iban " + SECRET,
                       ledger=["cvv " + SECRET])
    assert SECRET not in page

    class Honest:
        def get_candles(self, *a, **k):
            return [_candle(now - 900, note="gold, not bitcoin"),
                    _candle(now, session_range=20)]

        def on_tick(self, cb):
            self.cb = cb

    honest = Honest()
    feed = WebTerminalFeed(honest, "XAUUSD")
    honest.cb(NS(symbol="XAUUSD", bid=4300.0, ask=4300.2,
                 timestamp=now, spread=20))
    assert feed.tick()["bid"] == 4300.0
    assert len(feed.bars("M15", 2)) == 2
    page = _study_page(title="session range pin bar",
                       ledger=["token count 3"])
    assert "4302" in page and "session range" in page


def test_caller_frame_cow_readonly_byte_identical():
    from goldenswing.charts.reader_page import (
        build_reader_chart_model,
    )
    from goldenswing.charts.study_page import build_render_model
    frame = _frame()
    before = frame.to_csv(index=True).encode()
    for col in frame.columns:
        frame[col].values.flags.writeable = False
    model = build_reader_chart_model(
        frames={"M15": frame}, reads={}, entry_clock="M15",
        direction=1, entry=4300, stop=4290, targets=[4320],
        symbol="XAUUSD")
    assert len(model["bars"]) == 30
    state = NS(index=29, close=4300, range_high=4310,
               range_low=4290, active_fvgs=[], active_obs=[],
               pools_above=[], pools_below=[],
               recent_swing_highs=[], recent_swing_lows=[],
               features=None, timestamp="2026-12-16")
    model = build_render_model(frame, state, None)
    assert len(model["bars"]) == 30
    assert frame.to_csv(index=True).encode() == before
