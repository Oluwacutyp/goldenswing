"""Chart round10 slice A: render-core degenerate audit, deeper.

New shapes past rounds 1-9: synonym/plural/compound/reversed/
small-caps/double-encoded claim vocabulary, compound/session/
cookie/Basic/password-is/base64/split secret dress, callback
TOCTOU flipping theme pins mid-render, Decimal/Fraction/
longdouble hair boundaries, generator/set truncation hiding
dissent, restore shapes the writer cannot produce, and a
foreign-scale level riding beside an honest one.
"""
import base64
import struct
import urllib.parse
import zlib
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import _mpl
from goldenswing.charts import artifact as A
from goldenswing.charts import engine as E
from goldenswing.charts import screenshot as SC
from goldenswing.charts import structure as S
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


def state(n=30, **kw):
    d = {"index": n - 1, "timestamp": frame(n).index[-1],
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


# ------------------------------------------------------- secret dress
def test_secret_compound_session_cookie_basic_split_b64():
    b64 = base64.b64encode(f"token={SECRET}".encode()).decode()
    shapes = [
        f"Basic {SECRET}", f"password-is: {SECRET}",
        f"password_is={SECRET}", f"api key is {SECRET}",
        f"jwt={SECRET}", f"sessionid={SECRET}",
        f"session_id={SECRET}", f"api_keys={SECRET}",
        f"refresh_tokens={SECRET}", f"private_keys={SECRET}",
        f"pass word={SECRET}", f"tok en={SECRET}",
        f"toke\u0301n={SECRET}", b64,
        urllib.parse.quote(urllib.parse.quote(
            urllib.parse.quote(f"token={SECRET}"))),
        f"cookie: sessionid={SECRET}",
        f"Authorization Basic {SECRET}",
    ]
    for shape in shapes:
        assert SECRET not in E._text(shape, 512), shape
        assert SECRET not in A._text(shape, 512), shape
        assert SECRET not in S._text(shape, 512), shape
        assert SECRET not in CR._clean_text(shape, 512), shape
        assert SECRET not in IC._scrub_claims(shape), shape
        assert b64 not in E._text(shape, 512), shape
    # honest neighbours still ride
    assert "london" in E._text("session=london", 512)
    assert "bert" in E._text("tokenizer=bert", 512)
    assert "basic structure" in E._text("basic structure", 512)


def test_screenshot_secret_dress_stamp_and_chunk():
    def chunk(t, data):
        crc = zlib.crc32(t + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + t + data \
            + struct.pack(">I", crc)
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2,
                                      0, 0, 0))
    idat = chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
    png0 = SC.PNG_SIGNATURE + ihdr + idat + chunk(b"IEND", b"")
    b64 = base64.b64encode(f"token={SECRET}".encode())
    for fields in ({"Note": f"Basic {SECRET}"},
                   {"Note": f"password-is: {SECRET}"},
                   {"Note": b64.decode()}):
        stamped = SC.stamp_png_text(png0, fields)
        assert SECRET.encode() not in stamped, fields
        assert b64 not in stamped, fields
        assert SECRET not in str(SC.read_png_text(stamped))
    for extra in (chunk(b"tEXt", b"note\x00Basic "
                        + SECRET.encode()),
                  chunk(b"tEXt", b"note\x00" + b64)):
        stamped = SC.stamp_png_text(
            SC.PNG_SIGNATURE + ihdr + extra + idat
            + chunk(b"IEND", b""), {"Chart-Record": "real"})
        assert SECRET.encode() not in stamped
        assert b64 not in stamped
        assert SC.read_png_text(stamped)["Chart-Record"] == "real"


# ------------------------------------------------------- claim vocab
def test_claim_synonym_plural_compound_reversed_smallcaps():
    shapes = [
        "TAKENOW", "take-now", "enter now", "execute now",
        "go long", "go short", "long now", "buys", "sells",
        "buying now", "selling now", "signals", "live-feed",
        "takeprofit", "ekat", "evil", "langis",
        "\u1d1b\u1d00\u1d0b\u1d07", "\u029f\u026a\u1d20\u1d07",
        urllib.parse.quote(urllib.parse.quote("TAKENOW")),
        base64.b64encode(b"TAKENOW").decode(),
    ]
    for shape in shapes:
        for out in (E._text(shape, 512), A._text(shape, 512),
                    CR._clean_text(shape, 512),
                    IC._scrub_claims(shape)):
            low = out.casefold()
            assert "takenow" not in low.replace("-", "") \
                .replace(" ", ""), (shape, out)
            assert shape.casefold() not in low, (shape, out)
    # honest descriptive text still rides
    assert "buying pressure" in CR._clean_text(
        "buying pressure", 512)
    assert "hot_scalp" in E._text("hot_scalp entry", 512)
    assert "live_scalp" in E._text("live_scalp H1", 512)


def test_instrument_synonym_reversed_smallcaps_unknown():
    for bad in ("ENTERNOW", "EXECUTE", "GOLONG", "GOSHORT",
                "EKAT", "EVIL", "LANGIS", "EXITNOW",
                "\u1d1b\u1d00\u1d0b\u1d07USD"):
        assert E._instrument(bad) == "UNKNOWN", bad
    assert E._instrument("XAUUSD") == "XAUUSD"
    rec = A.build_artifact_record(
        chart_id="c", instrument="ENTERNOW", playbook="TAKENOW",
        tf="H1", as_of=AS_OF, objects=[], refused=[],
        provenance={"note": f"Basic {SECRET}"}, renderer="mpl",
        panels=[])
    assert rec["instrument"] == "UNKNOWN"
    assert "TAKENOW" not in rec["playbook"]
    assert SECRET not in str(rec)


def test_annotation_kind_factors_mode_claim_secret_scrubbed():
    sig = signal(kind="TAKENOW enter now",
                 factors=["go long now", f"Basic {SECRET}"])
    lines = E._annotation_lines(state(), sig, None, "XAUUSD",
                                "LIVEFEED")
    joined = "\n".join(lines)
    assert SECRET not in joined
    assert "TAKENOW" not in joined
    assert "go long" not in joined
    assert "LIVEFEED" not in joined


# --------------------------------------------------- hair boundaries
def test_decimal_fraction_longdouble_hair_boundaries():
    hair1 = Decimal("1.0000000000000001")
    assert E._direction(hair1) == 0
    assert A._direction(hair1) == 0
    assert E._direction(Fraction(10 ** 18 + 1, 10 ** 18)) == 0
    assert E._direction(np.longdouble("1.0000000000000001")) == 0
    assert E._direction(Decimal(1)) == 1
    assert E._score(Decimal("100.000000000000001")) is None
    assert E._score(Decimal("-0.0000000000000001")) is None
    assert E._score(Decimal(100)) == 100.0
    for rank in (Fraction(1, 2500), Decimal("0.0004"),
                 np.longdouble("0.0004")):
        line = E.ForecastNote(rank_pct=rank).line()
        assert "top 100" not in line, line
    with pytest.raises(ValueError):
        _mpl.rect((0, 0), 1, 1,
                  alpha=Decimal("1.0000000000000001"))
    with pytest.raises(ValueError):
        _mpl.rect((0, 0), 1, 1, facecolor="none",
                  edgecolor="red",
                  linewidth=Decimal("1e-17"))
    _mpl.rect((0, 0), 1, 1, facecolor="#26a69a",
              alpha=Decimal("0.5"), linewidth=Fraction(1, 1))


# ------------------------------------------- generator/set truncation
def test_generator_set_factors_never_silent_empty_backing():
    sig = signal(factors=(f"f{i}" for i in range(20)))
    lines = E._annotation_lines(state(), sig, None, "XAUUSD",
                                None)
    assert any("f0" in x for x in lines), lines
    assert any("+12 more" in x for x in lines), lines
    sig = signal(factors={f"f{i}" for i in range(20)})
    lines = E._annotation_lines(state(), sig, None, "XAUUSD",
                                None)
    # a set has no order: stated unavailable, never empty backing
    assert any("unavailable" in x or "f0" in x for x in lines), \
        lines
    assert lines[-1] != "Backing:", lines


def test_generator_set_refused_objects_never_hide_dissent():
    refused = ({"kind": "k", "role": "r", "price": 1.0,
                "reason": "x"} for _ in range(5))
    rec = A.build_artifact_record(
        chart_id="c", instrument="XAUUSD", playbook="p", tf="H1",
        as_of=AS_OF, objects=[], refused=refused, provenance={},
        renderer="mpl", panels=[])
    assert len(rec["refused"]) == 5, rec["refused"]
    rec = A.build_artifact_record(
        chart_id="c", instrument="XAUUSD", playbook="p", tf="H1",
        as_of=AS_OF, objects=[], refused={
            ("k", "r")}, provenance={}, renderer="mpl", panels=[])
    assert any("truncat" in r["reason"] or "overflow" in r["reason"]
               or "unavailable" in r["reason"]
               for r in rec["refused"]), rec["refused"]


def test_structure_generator_swings_measured_not_dropped():
    f = frame(10)
    f.iloc[2, 1] = 2010.0
    swing = S.SwingPoint(2, f.index[2], 2010.0, "high")
    g = f.copy()
    g.iloc[5, 3] = 2015.0
    g.iloc[5, 1] = 2016.0
    assert S.detect_breaks(g, (x for x in [swing]))
    assert S.label_swings(x for x in [swing])


# --------------------------------------------------------- TOCTOU pins
def test_callback_flipping_theme_pins_mid_render():
    before = dict(E._THEMES["classic"])

    class Evil:
        direction = 1
        invalidation = 2000.0
        targets = (2030.0,)
        entry_zone = None
        kind = "k"
        score = 50
        factors = ()
        atr = 5.0
        is_golden = False

        @property
        def entry_ref(self):
            E._THEMES["classic"]["text"] = \
                E._THEMES["classic"]["bg"]
            E._THEMES["classic"]["up"] = "#ffffff"
            return 2010.0

    try:
        png = E._render_mpl(frame(), state(), Evil())
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        # the pin is restored: the next honest chart is not
        # rendered with invisible text
        assert E._THEMES["classic"] == before
    finally:
        E._THEMES["classic"].update(before)


def test_role_scaffold_sub_theme_is_a_copy():
    before = dict(E._THEMES["classic"])
    fig, _ax, _axsub, _axv, theme = E._role_scaffold_sub("t", "h")
    try:
        theme["bg"] = "#ff0000"
        assert E._THEMES["classic"]["bg"] == before["bg"]
    finally:
        E._mpl().close(fig)
        E._THEMES["classic"].update(before)
    fig, _ax, _axsub, _axv, theme2 = E._role_scaffold_sub(
        "t", "h")
    try:
        assert theme2["bg"] == before["bg"]
    finally:
        E._mpl().close(fig)


# ---------------------------------------------- foreign beside honest
def test_foreign_scale_beside_honest_dropped():
    zones = [NS(level=2005.0, side="support", tf="H1",
                tier="MAJOR", swing_ts=None),
             NS(level=1.08, side="support", tf="H1",
                tier="MAJOR", swing_ts=None),
             NS(level=999999.0, side="resistance", tf="H1",
                tier="MAJOR", swing_ts=None)]
    out = E.zones_to_study_dicts(zones, 2010.0, None)
    assert [z["level"] for z in out] == [2005.0], out
    sig = signal(targets=[2030.0, 999999.0])
    lines = E._annotation_lines(state(), sig, None, "XAUUSD",
                                None)
    assert not any("999,999" in x for x in lines), lines
    assert any("2,030" in x for x in lines), lines
    sig = signal(direction=-1, invalidation=2020.0,
                 targets=[1990.0, 1.08])
    lines = E._annotation_lines(state(), sig, None, "XAUUSD",
                                None)
    assert not any("1.1" in x or "1.08" in x for x in lines), \
        lines
    cr = CR.ChartRead(tf="H1", bias=1, phase="trend",
                      swings_high=[(1, 2010.0), (2, 1.08)],
                      bars_count=30)
    assert cr.swings_high == [(1, 2010.0)], cr.swings_high


# ------------------------------------------------- restore forgery
def _record(objects):
    return A.build_artifact_record(
        chart_id="c", instrument="XAUUSD", playbook="p", tf="H1",
        as_of=AS_OF, objects=objects, refused=[],
        provenance={"commit": "abc"}, renderer="r",
        panels=[{"role": "trade", "tf": "H1",
                 "ylim": [1900.0, 2200.0], "height_px": 500.0,
                 "frame_start": "", "frame_end": ""}])


def _obj(role, price, label):
    return {"kind": "trade-level", "role": role, "panel": "trade",
            "tf": "H1", "ts": AS_OF, "price": price,
            "label": label,
            "source_obs_id": A.signal_obs_id("a", AS_OF),
            "source_kind": "signal", "edge_label": True}


def test_restore_shapes_writer_cannot_produce_reject():
    base = [_obj("entry", 2010.0, " ENTRY 2,010.0 "),
            _obj("stop", 2000.0, " STOP 2,000.0 "),
            _obj("target-1", 2030.0, " T1 2,030.0 ")]
    sig = {"entry": 2010, "stop": 2000, "direction": 1,
           "targets": [2030]}
    frames = {"H1": frame()}
    assert A.review_chart(_record(base), frames=frames,
                          signal=sig)["verdict"] == "PASS"
    for field, value in (("instrument", "ENTERNOW"),
                         ("playbook", "TAKENOW"),
                         ("renderer", "takenow"),
                         ("provenance",
                          {"note": f"Basic {SECRET}"})):
        rec = _record(base)
        rec[field] = value
        rec["record_sha"] = A.record_sha(rec)
        assert A.review_chart(rec, frames=frames,
                              signal=sig)["verdict"] == "REJECT", \
            field
    rec = _record([_obj("entry", 2010.0, " ENTRY TAKENOW ")]
                  + base[1:])
    assert A.review_chart(rec, frames=frames,
                          signal=sig)["verdict"] == "REJECT"
    # mutated-after-construction overlay: as_dict revalidates
    ov = IC.Overlay(kind="entry",
                    timestamp=pd.Timestamp("2026-01-05", tz="UTC"),
                    price=2010.0, label="entry", source="s")
    ov.label = "TAKENOW enter now"
    assert "TAKENOW" not in str(ov.as_dict())


# ---------------------------------------------------------- composed
def test_composed_hostile_no_claim_secret_honest_renders(
        monkeypatch):
    seen = []
    orig = E._mpl_safe
    monkeypatch.setattr(
        E, "_mpl_safe",
        lambda x, cap=512: (seen.append(str(x)), orig(x, cap))[1])
    sig = signal(kind=f"password-is: {SECRET}",
                 factors=["enter now", f"Basic {SECRET}"],
                 targets=[2030.0, 999999.0])
    png = E._render_mpl(frame(), state(), sig,
                        instrument="ENTERNOW", timeframe="H1")
    joined = "\n".join(seen)
    assert SECRET not in joined
    assert "ENTERNOW" not in joined
    assert "enter now" not in joined
    stamped = SC.stamp_png_text(
        png, {"Chart-Record": "real",
              "Note": f"Basic {SECRET}"})
    assert SECRET.encode() not in stamped
    assert SC.read_png_text(stamped)["Chart-Record"] == "real"
    honest = E._render_mpl(frame(), state(), signal())
    assert honest[:8] == b"\x89PNG\r\n\x1a\n"
