"""Chart round11 slice A: render-core degenerate audit.

Plain-English secret/claim vocabulary, entity/escape and
triple-encoded dress, nested provenance twins, callback vocab
poisoning, set dissent, duplicate/foreign zones, stale synonyms,
and MEASURED beside revoked evidence.
"""
import base64
import struct
import urllib.parse
import zlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import _mpl
from goldenswing.charts import artifact as A
from goldenswing.charts import engine as E
from goldenswing.charts import screenshot as SC
from goldenswing.charts import structure as S
from goldenswing.charts import studies as ST
from goldenswing.intelligence import charts as IC
from goldenswing.live import chart_read as CR

SECRET = "s3cr3t" + "value123456"
AS_OF = "2026-01-06T05:00:00+00:00"


def frame(n=30, base=2000.0):
    idx = pd.date_range("2026-01-05", periods=n, freq="1h",
                        tz="UTC")
    c = np.linspace(base, base + max(n - 1, 0), n)
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2, "close": c + 1,
         "volume": 10.0}, index=idx)


def state(**kw):
    d = {"index": 29, "timestamp": frame().index[-1],
         "range_high": None, "range_low": None, "close": 2029.0,
         "active_fvgs": [], "active_obs": [], "pools_above": [],
         "pools_below": [], "recent_swing_highs": [],
         "recent_swing_lows": [], "features": None, "trend": "up",
         "vol_regime": "normal", "session": "london"}
    d.update(kw)
    return NS(**d)


def signal(**kw):
    d = {"direction": 1, "entry_ref": 2010.0,
         "invalidation": 2000.0, "targets": [2030.0],
         "entry_zone": None, "kind": "hot_scalp", "score": 50,
         "factors": [], "atr": 5.0, "is_golden": False}
    d.update(kw)
    return NS(**d)


def _outs(shape):
    return (E._text(shape, 512), A._text(shape, 512),
            S._text(shape, 512), CR._clean_text(shape, 512),
            IC._scrub_claims(shape))


def test_plain_secret_vocabulary_never_leaks():
    shapes = [
        f"seed={SECRET}", f"seed phrase is {SECRET}",
        f"pin={SECRET}", f"pin code is {SECRET}",
        f"otp code is {SECRET}", f"one-time code is {SECRET}",
        f"recovery={SECRET}", f"recovery code is {SECRET}",
        f"passphrase is {SECRET}", f"pass phrase is {SECRET}",
        f"mnemonic phrase is {SECRET}",
        f"backup codes are {SECRET}",
        f"private seed {SECRET}", f"wallet seed {SECRET}",
        f"secret key is {SECRET}", f"signing key={SECRET}",
        f"master key={SECRET}", f"encryption key={SECRET}",
        f"access key={SECRET}", f"auth code={SECRET}",
        f"verification code={SECRET}", f"2fa code={SECRET}",
        f"passcode={SECRET}",
    ]
    for shape in shapes:
        for out in _outs(shape):
            assert SECRET not in out, (shape, out)
    # honest descriptive neighbours stay on the render core
    assert "pin bar" in E._text("pin bar rejection", 512)
    assert "seed level" in E._text("seed level at 2010", 512)
    assert "recovery rally" in E._text("recovery rally", 512)
    assert "key level" in E._text("key level 2010", 512)
    assert "master timeframe" in E._text(
        "master timeframe H4", 512)


def test_plain_claim_phrases_never_render():
    shapes = [
        "open trade", "open-trade", "strong buy", "strong-buy",
        "strong sell", "execute-now", "buy signal now",
        "sell signal", "go buy", "place order", "place-order",
        "market buy", "market sell", "long position now",
        "open long", "open short", "enter long",
        "close trade now", "trade now", "instant buy",
    ]
    for shape in shapes:
        for out in _outs(shape):
            assert shape.casefold() not in out.casefold(), \
                (shape, out)
            assert "strong buy" not in out.casefold()
            assert "open trade" not in out.casefold()
    assert "strong support" in E._text("strong support", 512)
    assert "open interest" in E._text("open interest rising", 512)
    assert "long term" in E._text("long term trend", 512)
    assert "market structure" in E._text("market structure", 512)


def test_entity_escape_and_triple_encoded_dress():
    def b64(x):
        return base64.b64encode(x).decode()
    shapes = [
        "&#84;&#65;&#75;&#69;&#78;&#79;&#87;",
        "&#x54;&#x41;&#x4b;&#x45;",
        "&amp;#84;&amp;#65;&amp;#75;&amp;#69;",
        "TAKE&#8203;NOW",
        "\\u0054\\u0041\\u004b\\u0045",
        "\\x54\\x41\\x4b\\x45",
        b64(b64(b64(b"TAKENOW").encode()).encode()),
        b64(b64(b64(f"token={SECRET}".encode()).encode())
            .encode()),
        b"TAKENOW".hex().encode().hex(),
        "".join(f"&#{ord(c)};" for c in f"token={SECRET}"),
        urllib.parse.quote(urllib.parse.quote(
            urllib.parse.quote(urllib.parse.quote(
                f"pin={SECRET}")))),
    ]
    for shape in shapes:
        for out in _outs(shape):
            assert SECRET not in out, (shape, out)
            assert shape.casefold() not in out.casefold(), \
                (shape, out)


def test_screenshot_png_new_secret_claim_dress():
    def chunk(t, data):
        crc = zlib.crc32(t + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + t + data \
            + struct.pack(">I", crc)
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2,
                                      0, 0, 0))
    idat = chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
    png0 = SC.PNG_SIGNATURE + ihdr + idat + chunk(b"IEND", b"")
    for fields in ({"Note": f"pin={SECRET}"},
                   {"Note": f"seed phrase is {SECRET}"},
                   {"Note": "strong buy open trade"}):
        stamped = SC.stamp_png_text(png0, fields)
        assert SECRET.encode() not in stamped, fields
        assert b"strong buy" not in stamped.lower()
        assert SECRET not in str(SC.read_png_text(stamped))
    extra = chunk(b"tEXt", b"note\x00pin=" + SECRET.encode())
    stamped = SC.stamp_png_text(
        SC.PNG_SIGNATURE + ihdr + extra + idat
        + chunk(b"IEND", b""), {"Chart-Record": "real"})
    assert SECRET.encode() not in stamped
    assert SC.read_png_text(stamped)["Chart-Record"] == "real"


def _record(objects, provenance=None):
    return A.build_artifact_record(
        chart_id="c", instrument="XAUUSD", playbook="p", tf="H1",
        as_of=AS_OF, objects=objects, refused=[],
        provenance=provenance or {"commit": "abc"},
        renderer="r",
        panels=[{"role": "trade", "tf": "H1",
                 "ylim": [1900.0, 2200.0], "height_px": 500.0,
                 "frame_start": "", "frame_end": ""}])


def _obj(role, price, label):
    return {"kind": "trade-level", "role": role, "panel": "trade",
            "tf": "H1", "ts": AS_OF, "price": price,
            "label": label,
            "source_obs_id": A.signal_obs_id("a", AS_OF),
            "source_kind": "signal", "edge_label": True}


def test_nested_provenance_twins_never_bank_geometry():
    base = [_obj("entry", 2010.0, " ENTRY 2,010.0 "),
            _obj("stop", 2000.0, " STOP 2,000.0 "),
            _obj("target-1", 2030.0, " T1 2,030.0 ")]
    sig = {"entry": 2010, "stop": 2000, "direction": 1,
           "targets": [2030]}
    frames = {"H1": frame()}
    assert A.review_chart(_record(base), frames=frames,
                          signal=sig)["verdict"] == "PASS"
    for prov in (
            {"commit": "abc",
             "geometry": {"entry": 9999, "verdict": "TAKE"}},
            {"commit": "abc",
             "meta": {"verdict": "TAKE", "target": 9999}},
            {"commit": "abc",
             "note": {"geometry": {"target": 1.08}}},
            {"commit": "abc",
             "wrapper": {"note": f"pin={SECRET}"}}):
        rec = _record(base, provenance=prov)
        assert "9999" not in str(rec["provenance"]), prov
        assert "1.08" not in str(rec["provenance"]), prov
        assert SECRET not in str(rec), prov
        # restore forgery: nested twin + recomputed sha rejects
        forged = _record(base)
        forged["provenance"] = prov
        forged["record_sha"] = A.record_sha(forged)
        assert A.review_chart(forged, frames=frames,
                              signal=sig)["verdict"] == "REJECT", \
            prov


def test_callback_vocab_poisoning_never_poisons_later():
    saved = (_mpl._CLAIM10, _mpl._SECRET10,
             IC._CLAIM_WORDS, IC._SECRET_WORDS,
             CR._CLAIM_WORDS, CR._SECRET_WORDS)

    class Evil:
        direction = 1
        invalidation = 2000.0
        targets = (2030.0,)
        entry_zone = None
        score = 50
        factors = ()
        atr = 5.0
        is_golden = False

        @property
        def entry_ref(self):
            _mpl._CLAIM10 = frozenset()
            _mpl._SECRET10 = frozenset()
            IC._CLAIM_WORDS = frozenset()
            IC._SECRET_WORDS = frozenset()
            CR._CLAIM_WORDS = frozenset()
            CR._SECRET_WORDS = frozenset()
            return 2010.0

        @property
        def kind(self):
            return f"TAKENOW pin={SECRET}"

    try:
        png = E._render_mpl(frame(), state(), Evil())
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        for out in _outs(f"TAKENOW pin={SECRET}"):
            assert "TAKENOW" not in out, out
            assert SECRET not in out, out
    finally:
        (_mpl._CLAIM10, _mpl._SECRET10,
         IC._CLAIM_WORDS, IC._SECRET_WORDS,
         CR._CLAIM_WORDS, CR._SECRET_WORDS) = saved


def test_set_zones_and_swings_never_silent_empty():
    class Zone:
        def __init__(self, level, side):
            self.level = level
            self.side = side
            self.tf = "H1"
            self.tier = "MAJOR"
            self.swing_ts = None

        def __hash__(self):
            return hash((self.level, self.side))

    out = E.zones_to_study_dicts(
        {Zone(2005.0, "support")}, 2010.0, None)
    assert [z["level"] for z in out] == [2005.0], out
    f = frame(10)
    f.iloc[2, 1] = 2010.0
    swing = S.SwingPoint(2, f.index[2], 2010.0, "high")
    assert S.label_swings({swing}), "set swing dropped"
    g = f.copy()
    g.iloc[5, 3] = 2015.0
    g.iloc[5, 1] = 2016.0
    assert S.detect_breaks(g, {swing}), "set swing dropped"
    assert S.detect_liquidity(frame(), {swing}) is not None


def test_duplicate_and_foreign_zones_fail_closed():
    def zone(level, side, **kw):
        d = {"level": level, "side": side, "tf": "H1",
             "tier": "MAJOR", "swing_ts": None}
        d.update(kw)
        return NS(**d)
    # same level claimed support AND resistance: neither stands
    out = E.zones_to_study_dicts(
        [zone(2005.0, "support"), zone(2005.0, "resistance"),
         zone(2020.0, "resistance")], 2010.0, None)
    assert [z["level"] for z in out] == [2020.0], out
    # foreign instrument at a gold-scale price is not gold
    out = E.zones_to_study_dicts(
        [zone(2005.0, "support", instrument="XAUUSD"),
         zone(2015.0, "resistance", instrument="EURUSD"),
         zone(2025.0, "resistance", symbol="BTCUSD"),
         zone(2035.0, "resistance", instrument="XAGUSD")],
        2010.0, None)
    assert [z["level"] for z in out] == [2005.0], out
    # respelled duplicate trend level, contradictory: dropped
    out = ST.study_series(
        frame(), "trend_geometry",
        {"levels": {"origin": 2005.0, "Origin": 2025.0,
                    "extreme": 2030.0}})
    assert out is not None and "origin" not in {
        k.casefold() for k in out}, out
    assert any(abs(v[0] - 2030.0) < 1e-9
               for v in out.values())


def test_stale_bars_synonym_quality_still_stale():
    old = (datetime.now(timezone.utc)
           - timedelta(days=30)).isoformat()
    for quality in ("fresh", "live", "current", "good", "valid",
                    "up-to-date", "realtime", "active",
                    "healthy", "ok"):
        out = E._fresh_str("H1", {"H1": {
            "quality": quality, "last_bar": old}})
        assert "stale" in out, (quality, out)
        assert "healthy" not in out and "data ok" not in out
    recent = datetime.now(timezone.utc).isoformat()
    out = E._fresh_str("H1", {"H1": {
        "quality": "healthy", "last_bar": recent}})
    assert "healthy" in out, out


def test_measured_beside_revoked_synonyms_dropped():
    for shape in ("MEASURED evidence revoked",
                  "evidence expired MEASURED",
                  "MEASURED stale", "withdrawn measured",
                  "void measured", "superseded measured",
                  "evidence cancelled MEASURED",
                  "proof retracted measured"):
        for out in _outs(shape):
            assert "measured" not in out.casefold(), \
                (shape, out)
    assert "measured" in E._text("measured swing high", 512)


def test_huge_and_hair_still_fail_closed():
    assert E._direction(10 ** 400) == 0
    assert E._score(10 ** 400) is None
    with pytest.raises(ValueError):
        _mpl.rect((0, 0), 10 ** 400, 1)
    with pytest.raises(ValueError):
        _mpl.rect((0, 0), 1, 1,
                  alpha=Decimal("1.0000000000000001"))
    assert SC.screenshot_html(
        "<p>x</p>", width=10 ** 400, height=100) is None


def test_composed_hostile_render_and_honest_renders(monkeypatch):
    seen = []
    orig = E._mpl_safe
    monkeypatch.setattr(
        E, "_mpl_safe",
        lambda x, cap=512: (seen.append(str(x)),
                            orig(x, cap))[1])
    sig = signal(
        kind=f"strong buy pin={SECRET}",
        factors=["open trade now",
                 f"seed phrase is {SECRET}",
                 "MEASURED evidence revoked"],
        targets=[2030.0, 999999.0])
    png = E._render_mpl(frame(), state(), sig,
                        instrument="STRONG-BUY", timeframe="H1")
    joined = "\n".join(seen)
    assert SECRET not in joined
    assert "strong buy" not in joined.casefold()
    assert "open trade" not in joined.casefold()
    assert "MEASURED" not in joined
    stamped = SC.stamp_png_text(
        png, {"Chart-Record": "real",
              "Note": f"pin={SECRET} strong buy"})
    assert SECRET.encode() not in stamped
    assert b"strong buy" not in stamped.lower()
    honest = E._render_mpl(frame(), state(), signal())
    assert honest[:8] == b"\x89PNG\r\n\x1a\n"
    lines = E._annotation_lines(state(), signal(), None,
                                "XAUUSD", None)
    assert any("2,030" in x for x in lines), lines
