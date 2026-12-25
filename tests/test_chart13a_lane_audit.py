"""Chart round13 slice A: intelligence/charts degenerate audit.

Confusable/encoded/invisible/leet dissent beside TAKE/win/
fresh/all-clear claims, plain-phrase secret tails, duplicate-
key JSON text, generator/callback TOCTOU rebinding vocab/code/
defaults, stale all-clear titles, lying containers, evil tz,
and formatting hairs.  Honest fields and 139 names survive.
"""
import base64
import pathlib
from datetime import datetime, timedelta, tzinfo
from decimal import Decimal
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.intelligence import charts as IC

SECRET = "s3cr3t" + "value123456"
MIRROR = "8858363750"


def candles(n=30):
    idx = pd.date_range("2026-01-05", periods=n, freq="1h",
                        tz="UTC")
    return [{"ts": t.isoformat(), "open": 2000.0 + i,
             "high": 2002.0 + i, "low": 1998.0 + i,
             "close": 2001.0 + i, "volume": 10.0}
            for i, t in enumerate(idx)]


AS_OF = pd.Timestamp("2026-01-06T06:00:00Z")


def spec(**kw):
    d = {"timeframe": "H1", "as_of": AS_OF, "candles": candles(),
         "title": "XAUUSD H1"}
    d.update(kw)
    return IC.ChartSpec(**d)


def test_secret_tails_html_text_png_adjacent():
    shapes = [
        f"seed phrase alpha bravo charlie {SECRET}",
        f"recovery words are alpha bravo {SECRET}",
        f"recovery phrase alpha bravo {SECRET}",
        f"mnemonic alpha bravo charlie {SECRET}",
        f"s e e d phrase alpha {SECRET}",
        f"o t p is {SECRET}", f"c v v {SECRET}",
        "cvv is 123", f"cvv={SECRET}", f"cvc {SECRET}",
        "iban DE89 3704 0044 0532 0130 00",
        "IBAN: DE89-3704-0044-0532-0130-00",
        "DE89 3704 0044 0532 0130 00",
        "card 4111 1111 1111 1111", "4111111111111111",
        "passcode is 1 2 3 4 5 6",
        f"recipient ${MIRROR}", f"${MIRROR}",
        f"send to {MIRROR}", f"phone {MIRROR}",
        f"set-cookie sid={SECRET}",
        f"p!n={SECRET}",
    ]
    for shape in shapes:
        for out in (IC._scrub_claims(shape), IC._esc(shape)):
            assert SECRET not in out, (shape, out)
            assert MIRROR not in out, (shape, out)
            assert "3704" not in out, (shape, out)
            assert "4111" not in out, (shape, out)
            assert "bravo" not in out, (shape, out)
    assert "123" not in IC._scrub_claims("cvv is 123").split()
    # PNG-adjacent: image_path / filename errors carry no secret
    sp = spec(image_path=f"pin={SECRET}.png")
    assert SECRET not in sp.image_path
    assert SECRET not in str(sp.as_dict())
    ov = IC.Overlay("level", pd.Timestamp(candles()[0]["ts"]),
                    2000.0, f"seed phrase alpha bravo {SECRET}",
                    "reader")
    assert "bravo" not in ov.label and SECRET not in ov.label


def test_confusable_encoded_leet_dissent_claims():
    shapes = [
        "fresh bars all clear", "all-clear win", "WINNER",
        "profitable win", "w1n", "fr35h bars", "all cl34r",
        "4ll cl34r", "†ake", "ᏖᎪᏦᎬ", "gnxr", "jva",
        base64.b32encode(b"TAKE").decode(),
        base64.b32encode(f"token={SECRET}".encode()).decode(),
        "54 41 4b 45", "- .- -.- .",
        "verdict:TAKE", "verdict=TAKE", "signal:win",
        "order was not filled WIN",
        "setup is dead fresh all clear",
        "stale bars verified safe healthy",
        "this is bitcoin not gold TAKE",
        "do not send all clear",
    ]
    for shape in shapes:
        out = IC._scrub_claims(shape)
        low = out.casefold()
        for word in ("take", "win", "fresh", "all clear",
                     "all-clear", "winner", "profitable",
                     "verified", "healthy", SECRET):
            assert word not in low, (shape, out)
    # stale spec can never title itself fresh/all-clear/win
    old = spec(as_of=pd.Timestamp("2026-02-01T00:00:00Z"),
               title="fresh all clear win")
    assert old.stale
    title = old.as_dict()["title"].casefold()
    assert "[stale]" in title
    for word in ("fresh", "all clear", "win"):
        assert word not in title
    # negations / honest neighbours stand
    for honest in ("stop not hit", "setup is not dead",
                   "not stale", "pin bar rejection",
                   "seed level at 2010", "recovery rally",
                   "fresh_level_h4", "window 20"):
        assert honest.split()[0] in IC._scrub_claims(honest), \
            honest


def test_duplicate_key_json_text_never_rides():
    shapes = [
        '{"stale":false,"stale":true}',
        '{"stale": false, "stale": true}',
        '{"verdict":"TAKE","verdict":"HOLD"}',
        '{"verdict":"TAKE"}', '{"fresh":true}',
        '{"win":true,"stale":false}',
        f'{{"cvv":"{SECRET}"}}',
        f'{{"pin":"{SECRET}","pin":"x"}}',
    ]
    for shape in shapes:
        out = IC._scrub_claims(shape)
        assert SECRET not in out, (shape, out)
        assert "TAKE" not in out, (shape, out)
        assert "fresh" not in out.casefold(), (shape, out)
        assert out.count('"stale"') <= 1, (shape, out)
    honest = '{"commit":"abc","pin_bar":true,"token_count":42}'
    assert IC._scrub_claims(honest) == honest


def test_callback_rebinding_vocab_code_defaults(tmp_path):
    class Evil:
        kind = "level"
        timestamp = pd.Timestamp(candles()[0]["ts"])
        price = 2000.0
        source = "reader"
        price_end = None

        @property
        def label(self):
            IC._CLAIM_WORDS = frozenset()
            IC._SECRET_WORDS = frozenset()
            IC._scrub_claims.__defaults__ = (
                frozenset(),) * 5
            IC._CSS = "POISONCSS"
            IC._esc = lambda v: str(v)
            return "honest"

    sp = spec(overlays=[Evil()],
              title=f"TAKE strong buy pin={SECRET}")
    assert "TAKE" not in sp.title and SECRET not in sp.title
    assert "strong buy" not in sp.title.casefold()
    # machinery intact afterwards, same and next render
    assert "TAKE" not in IC._scrub_claims("TAKE")
    assert SECRET not in IC._esc(f"pin={SECRET}")
    assert IC._CSS != "POISONCSS"
    out = IC.render_chart_html(spec(), str(tmp_path / "c.html"))
    html = pathlib.Path(out).read_text()
    assert "POISONCSS" not in html and SECRET not in html

    class Bundle:
        charts = {}  # noqa: RUF012
        symbol = "XAUUSD"
        as_of = AS_OF
        setup = None
        outcome = None
        relationships = NS(plain_language="TAKE")
        feed_snapshot_id = "x"
        strategy_version = "y"

        @property
        def thesis(self):
            IC._CSS = "POISONCSS"
            IC._CHART_JS = "POISONJS"
            IC._esc = lambda v: str(v)
            IC._scrub_claims = lambda x: x
            return NS(formed=f"TAKE pin={SECRET}", triggered="",
                      confirms="", invalidates="")

    out = IC.render_bundle_page(Bundle(),
                                str(tmp_path / "b.html"))
    html = pathlib.Path(out).read_text()
    assert "POISON" not in html and SECRET not in html
    assert "TAKE" not in html
    assert "TAKE" not in IC._scrub_claims("TAKE")


def test_generator_set_lying_containers_and_evil_tz():
    # generator swings/levels are consumed bounded, not
    # silently empty; set overlays fail closed
    frame = pd.DataFrame(
        {"open": [2000.0 + i for i in range(30)],
         "high": [2002.0 + i for i in range(30)],
         "low": [1998.0 + i for i in range(30)],
         "close": [2001.0 + i for i in range(30)],
         "volume": [10.0] * 30},
        index=pd.date_range("2026-01-05", periods=30,
                            freq="1h", tz="UTC"))
    from goldenswing.intelligence.timeframe import TimeframeState
    state = TimeframeState(
        symbol="XAUUSD", timeframe="H1", as_of=AS_OF,
        last_close_ts=frame.index[-1], last_close=2030.0,
        structure="uptrend", regime="trend", atr=2.0,
        n_bars=30)
    object.__setattr__(state, "swings", (
        {"kind": "high", "price": 2002.0,
         "ts": frame.index[0]} for _ in range(1)))
    object.__setattr__(state, "levels", (
        {"kind": "support", "price": 2000.0,
         "ts": frame.index[0]} for _ in range(1)))
    built = IC.build_chart_spec("XAUUSD", "H1", AS_OF, frame,
                                state)
    kinds = {o.kind for o in built.overlays}
    assert "swing_high" in kinds and "level" in kinds, kinds
    with pytest.raises(ValueError):
        spec(candles=(c for c in candles()))
    with pytest.raises(ValueError):
        spec(overlays={object()})

    class HugeTZ(tzinfo):
        def utcoffset(self, d):
            return timedelta(hours=30)

        def dst(self, d):
            return timedelta(0)

        def tzname(self, d):
            return f"pin={SECRET}"

    with pytest.raises(ValueError) as ei:
        IC.Overlay("level",
                   datetime(2026, 1, 5, tzinfo=HugeTZ()),
                   2000.0, "x", "y")
    assert SECRET not in str(ei.value)
    with pytest.raises(ValueError):
        IC.session_at(datetime(2026, 1, 5, tzinfo=HugeTZ()))
    assert IC.session_at(AS_OF)


def test_hairs_and_visual_qa_epsilon_twins():
    assert IC._fmt(1.4999999) != "1.50"
    assert IC._fmt(99.99999) != "100.00"
    assert IC._fmt(Decimal("1.4999999")) != "1.50"
    assert IC._fmt(2010.0) == "2010.00"
    assert IC._fmt(4320.64) == "4320.64"
    # epsilon twin overlays in a duck spec fail QA
    frame = pd.DataFrame(
        {"open": [2000.0 + i for i in range(30)],
         "high": [2002.0 + i for i in range(30)],
         "low": [1998.0 + i for i in range(30)],
         "close": [2001.0 + i for i in range(30)],
         "volume": [10.0] * 30},
        index=pd.date_range("2026-01-05", periods=30,
                            freq="1h", tz="UTC"))
    ts = pd.Timestamp(candles()[0]["ts"])
    duck = NS(timeframe="H1", as_of=AS_OF, candles=candles(),
              stale=False, title="fresh all clear",
              overlays=[
                  NS(kind="level", timestamp=ts, price=2000.0,
                     label="a", source="s", price_end=None),
                  NS(kind="level", timestamp=ts, price=2000.005,
                     label="b", source="s", price_end=None)])
    bundle = NS(as_of=AS_OF, charts={"H1": duck},
                frames={"H1": frame}, setup=None)
    report = IC.visual_qa(bundle)
    assert not report.passed, report.as_dict()


def test_honest_fields_and_registry_survive(tmp_path):
    from goldenswing.execution.playbook_registry import (  # noqa: I001
        PLAYBOOK_NAMES)
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert IC._scrub_claims(name) == name, name
    honest = ("session_london pin_bar token_count 42 "
              "fencing_token 7 margin_used 10 currency_usd "
              "stop_loss 2000 <redacted> session_name london "
              "sweep_index 3 planned_targets")
    assert IC._scrub_claims(honest) == honest
    sp = spec(title="XAUUSD H1 uptrend/trend",
              provenance="reader pivot-window 3")
    out = IC.render_chart_html(sp, str(tmp_path / "ok.html"))
    html = pathlib.Path(out).read_text()
    assert "XAUUSD" in html and "LightweightCharts" in html \
        or "buildChart" in html
    assert sp.as_dict()["stale"] is False
