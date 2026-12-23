"""Chart round7 slice A: render-core degenerate audit, deeper.

Secret shapes that still rode chart text/JSON/PNG stamps
(passcode/privkey keys, Authorization Basic, api-key with a
space, PEM/JWT/telegram-shaped values, provenance api_key,
zTXt/iTXt forged provenance), a flipping signal whose drawn
level and annotation disagreed, epsilon risk minting a review
PASS, sub-tick prices formatted as 0.0, year-2200/1800 clocks
printed as live, a fake timeframe label on mtf_state, NaN
patch colours/dashes in array/subclass clothing, epsilon-ATR
"expansion", swing labels whose timestamps contradict their
bar order, and an unbounded sanitize of a huge JSON string.
"""
import os
import struct
import zlib
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import _mpl, tiles
from goldenswing.charts import artifact as A
from goldenswing.charts import engine as E
from goldenswing.charts import safe_json as SJ
from goldenswing.charts import screenshot as SC
from goldenswing.charts import structure as S

NAN = float("nan")
AS_OF = "2026-01-06T00:00:00+00:00"
SIG_ID = f"signal:a:{AS_OF}"
SECRET = "SECRETVAL123456"


def frame(n=30, base=2000.0, freq="1h", start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = np.linspace(base, base + max(n - 1, 0), n)
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2, "close": c + 1,
         "volume": 10.0}, index=idx)


def state(n=30):
    return NS(index=n - 1, timestamp=frame(n).index[-1],
              range_high=None, range_low=None, close=2029.0,
              active_fvgs=[], active_obs=[], pools_above=[],
              pools_below=[], recent_swing_highs=[],
              recent_swing_lows=[], features=None, trend="up",
              vol_regime="normal", session="london")


def lc(**kw):
    d = {"direction": 1, "entry_ref": 2010.0,
         "structural_stop": 2000.0, "targets": [2030.0],
         "entry_zone": None, "fill_price": 2010.0,
         "fill_ts": frame().index[-1].timestamp(),
         "initial_broker_stop": 2000.0,
         "current_broker_stop": None, "partials": [],
         "stop_events": [], "exit_price": None, "exit_ts": None,
         "state": "open", "ticket": 1, "volume": 0.01,
         "exit_reason": ""}
    d.update(kw)
    return NS(**d)


# ------------------------------------------------------------- safe_json
def test_secret_keys_respelled_variants_dropped():
    for key in ("passcode", "passphrase", "privkey", "jwts",
                "otp_value", "user_passcode", "backup_privkey"):
        out = SJ.dumps_strict({key: SECRET, "label": "ENTRY"})
        assert SECRET not in out, key
        assert "ENTRY" in out
    # honest measurements / labels still ride
    assert "london" in SJ.dumps_strict({"session": "london"})
    assert "42" in SJ.dumps_strict({"token_count": 42})


def test_secret_value_shapes_redacted():
    shapes = [
        f"Authorization: Basic {SECRET}",
        f"api key: {SECRET}",
        f"Bearer: {SECRET}",
        f"-----BEGIN PRIVATE KEY----- {SECRET}",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart123",
        f"123456789:AAE{SECRET}abcd1234efgh5678",
    ]
    for shape in shapes:
        out = SJ.dumps_for_html({"label": shape})
        assert SECRET not in out, shape
        assert "signaturepart123" not in out, shape
    assert "ENTRY 2,010.0" in SJ.dumps_strict(
        {"label": "ENTRY 2,010.0"})


def test_huge_json_string_sliced_before_sanitize(monkeypatch):
    # Behaviour pin (chart7a): a huge string is sliced to
    # the 4096 cap before sanitize/redact, so output stays
    # bounded, the honest prefix survives, and a secret in
    # the sliced-away tail never rides. A secret at the
    # head is still redacted, not merely truncated past.
    # (No spy on SJ.sanitize: the chart12 vocab freeze
    # deliberately restores it, so a patched spy is never
    # called -- that freeze is pinned directly below.)
    out = SJ.dumps_strict({"x": "ENTRY " + "a" * 200_000})
    assert len(out) < 5000
    assert "ENTRY" in out
    assert 0 < out.count("a") <= 4096
    out = SJ.dumps_strict(
        {"x": "a" * 200_000 + f" token={SECRET}"})
    assert len(out) < 5000
    assert SECRET not in out
    out = SJ.dumps_strict(
        {"x": f"token={SECRET} " + "a" * 200_000})
    assert len(out) < 5000
    assert SECRET not in out

    class Huge(str):
        pass

    out = SJ.dumps_strict(
        {"x": Huge("ENTRY " + "b" * 200_000
                   + f" token={SECRET}")})
    assert len(out) < 5000
    assert "ENTRY" in out
    assert 0 < out.count("b") <= 4096
    assert SECRET not in out

    # Freeze pin (chart12): rebinding SJ.sanitize must not
    # forge clean output. This forged sanitize strips the
    # assignment name, which would leave the bare secret
    # standing where redact cannot see it; dumps_strict
    # restores the import-captured original instead, so
    # the secret is still redacted and honest text rides.
    orig = SJ.sanitize

    def forged(obj, *a, **k):
        if isinstance(obj, str):
            return obj.replace("token=", "")
        return obj

    monkeypatch.setattr(SJ, "sanitize", forged)
    out = SJ.dumps_strict(
        {"label": f"token={SECRET}", "note": "ENTRY"})
    assert SECRET not in out
    assert "ENTRY" in out
    assert SJ.sanitize is orig
    # Same under the huge-string shape, forged afresh.
    monkeypatch.setattr(SJ, "sanitize", forged)
    out = SJ.dumps_strict(
        {"x": f"token={SECRET} " + "a" * 200_000})
    assert len(out) < 5000
    assert SECRET not in out
    assert SJ.sanitize is orig


# ------------------------------------------------------------------ text
def test_chart_text_redacts_secrets_everywhere():
    for mod in (E, A, S):
        assert SECRET not in mod._text(f"token={SECRET}", 512)
        assert SECRET not in mod._text(f"Bearer {SECRET}", 512)
    assert SECRET not in tiles._text(f"token={SECRET}")
    # tiles canonicalizes homoglyphs like the other surfaces;
    # homoglyph TAKE scrubs as the claim word it is (chart10)
    assert tiles._text("ЕNTRY ТARGET") == "ENTRY TARGET"
    assert tiles._text("ТAKE") == ""
    assert E._text("ENTRY 2,010.0", 64) == "ENTRY 2,010.0"


def test_artifact_record_never_carries_secret():
    rec = A.build_artifact_record(
        chart_id="c", instrument="XAUUSD", playbook="p", tf="H1",
        as_of=AS_OF,
        objects=[{"kind": "trade-level", "role": "entry",
                  "panel": "trade", "tf": "H1", "ts": AS_OF,
                  "price": 2000.0,
                  "label": f" ENTRY token={SECRET} ",
                  "source_obs_id": SIG_ID,
                  "source_kind": "signal", "edge_label": True}],
        refused=[],
        provenance={"commit": "abc", "api_key": SECRET},
        renderer="r",
        panels=[{"role": "trade", "tf": "H1",
                 "ylim": [1900, 2100], "height_px": 500,
                 "frame_start": "", "frame_end": ""}])
    assert SECRET not in str(rec)
    assert rec["provenance"] == {"commit": "abc"}
    # a hand-built record smuggling the secret back into
    # provenance (hash recomputed) is not the builder's record
    rec["provenance"] = {"commit": "abc", "api_key": SECRET}
    rec["record_sha"] = A.record_sha(rec)
    verdict = A.review_chart(
        rec, frames={"H1": frame()},
        signal={"entry": 2000, "stop": 1990, "direction": 1,
                "targets": []})
    assert verdict["verdict"] == "REJECT"


# ------------------------------------------------------------ screenshot
def _chunk(typ, data):
    return (struct.pack(">I", len(data)) + typ + data
            + struct.pack(">I", zlib.crc32(typ + data)
                          & 0xFFFFFFFF))


def test_stamp_png_secret_case_and_text_chunk_forgery():
    png = E._render_mpl(frame(5), state(5), None)
    out = SC.stamp_png_text(png, {
        "api_key": SECRET, "Chart-Record": "real",
        "chart-record": "evil", "Note": f"Bearer {SECRET}"})
    assert SECRET.encode() not in out
    text = SC.read_png_text(out)
    assert text["Chart-Record"] == "real"
    assert "chart-record" not in text
    assert "api_key" not in text
    # forged zTXt/iTXt provenance under the stamped key must
    # not survive beside the real tEXt stamp
    for forged_chunk in (
            _chunk(b"zTXt", b"Chart-Record\x00\x00"
                   + zlib.compress(b"forged")),
            _chunk(b"iTXt",
                   b"Chart-Record\x00\x00\x00\x00\x00forged")):
        forged = png[:33] + forged_chunk + png[33:]
        stamped = SC.stamp_png_text(forged,
                                    {"Chart-Record": "real"})
        assert stamped.count(b"Chart-Record") == 1
        assert SC.read_png_text(stamped)["Chart-Record"] == "real"


def test_find_browser_override_must_be_executable(tmp_path,
                                                  monkeypatch):
    plain = tmp_path / "chrome"
    plain.write_text("not a browser")
    plain.chmod(0o644)
    monkeypatch.setenv("GS_CHART_BROWSER", str(plain))
    found = SC.find_browser()
    assert found is None or found[0] != str(plain)
    plain.chmod(0o755)
    assert SC.find_browser() == (str(plain), "system")


# ---------------------------------------------------------------- engine
class _FlipSignal:
    direction = 1
    invalidation = 2000.0
    targets = (2030.0,)
    entry_zone = None
    kind = "k"
    score = 80
    factors = ()
    atr = 4.0
    is_golden = False

    def __init__(self):
        self.reads = 0

    @property
    def entry_ref(self):
        self.reads += 1
        return 2010.0 if self.reads == 1 else 2999.0


def test_classic_render_flipping_signal_one_read(monkeypatch):
    captured = {}
    orig = E._annotation_lines

    def wrap(st, sig, fc, inst, mode):
        lines = orig(st, sig, fc, inst, mode)
        captured["lines"] = lines
        return lines

    monkeypatch.setattr(E, "_annotation_lines", wrap)
    png = E._render_mpl(frame(), state(), _FlipSignal())
    assert png[:4] == b"\x89PNG"
    # the drawn ENTRY level read 2010 first; the annotation
    # must claim the same price, not the flipped second read
    assert any("Entry 2,010.0" in line
               for line in captured["lines"])


def test_small_prices_and_epsilon_risk_not_zero():
    assert E._fmt(0.001) == "0.001"
    assert A._fmt(0.001) == "0.001"
    assert E._fmt(2010.0) == "2,010.0"
    sig = NS(direction=1, entry_ref=2010.0,
             invalidation=2009.999, targets=[2030.0],
             entry_zone=None, kind="k", score=80, factors=(),
             atr=4.0, is_golden=False)
    lines = E._annotation_lines(state(), sig, None, "XAUUSD",
                                None)
    assert any("Risk dist 0.001" in line for line in lines)


def test_implausible_clocks_not_printed_as_live():
    for stamp in ("2200-01-01", "1800-01-01"):
        ts = pd.Timestamp(stamp, tz="UTC")
        assert E._ts_text(ts) == ""
        assert S._iso(ts) == ""
        assert A.bar_obs_id("H1", ts) == ""
    assert E._ts_text(pd.Timestamp("2026-01-05", tz="UTC"))
    future = frame(30, start="2200-01-05")
    st = state()
    st.timestamp = future.index[-1]
    with pytest.raises(ValueError):
        E._render_mpl(future, st, None)
    with pytest.raises(ValueError):
        S.measure_workspace(future)


# ------------------------------------------------------------- structure
def test_mtf_state_fake_timeframe_refused():
    h1 = frame(60, freq="1h")
    assert S.mtf_state(h1, tf="H1")["available"] is True
    for fake in ("M1", "M15", "D1"):
        out = S.mtf_state(h1, tf=fake)
        assert out["available"] is False, fake
    m5 = frame(60, freq="5min")
    assert S.mtf_state(m5, tf="M5")["available"] is True


def test_volatility_epsilon_atr_no_expansion():
    idx = pd.date_range("2026-01-05", periods=60, freq="1h",
                        tz="UTC")
    c = np.full(60, 2000.0)
    c[-1] = 2000.0 + 1e-9
    f = pd.DataFrame(
        {"open": c, "high": c + 1e-12, "low": c - 1e-12,
         "close": c}, index=idx)
    out = S.volatility_regime(f)
    assert out["regime"] == "unknown"
    honest = S.volatility_regime(frame(60))
    assert honest["regime"] in ("normal", "expansion",
                                "contraction")


def test_label_swings_ts_contradicting_index_dropped():
    pts = [S.SwingPoint(5, pd.Timestamp("2026-01-05", tz="UTC"),
                        2010.0, "high"),
           S.SwingPoint(6, pd.Timestamp("2020-01-01", tz="UTC"),
                        2020.0, "high")]
    out = S.label_swings(pts)
    assert len(out) == 1 and out[0]["bar"] == 5
    honest = [S.SwingPoint(5, pd.Timestamp("2026-01-05",
                                           tz="UTC"),
                           2010.0, "high"),
              S.SwingPoint(9, pd.Timestamp("2026-01-06",
                                           tz="UTC"),
                           2020.0, "high")]
    assert [p["label"] for p in S.label_swings(honest)] == [
        "H", "HH"]


# ------------------------------------------------------------------- mpl
def test_mpl_patch_colour_and_dash_geometry_refused():
    class Tup(tuple):
        pass

    for fn in (
            lambda: _mpl.rect(
                (0, 0), 1, 1,
                facecolor=np.array([NAN, 0.0, 0.0])),
            lambda: _mpl.rect(
                (0, 0), 1, 1, facecolor=Tup((NAN, 0.0, 0.0))),
            lambda: _mpl.rect(
                (0, 0), 1, 1, edgecolor=np.array([2.0, 0, 0])),
            lambda: _mpl.rect(
                (0, 0), 1, 1, linestyle=(0, (NAN, 1))),
            lambda: _mpl.rect((0, 0), np.str_("1.5"), 1)):
        with pytest.raises((ValueError, TypeError)):
            fn()
    ok = _mpl.rect((0, 0), 1, 1,
                   facecolor=np.array([1.0, 0.0, 0.0]),
                   linestyle=(0, (4, 2)))
    assert ok.get_facecolor()[0] == 1.0


# -------------------------------------------------------------- artifact
def _record(objects):
    return A.build_artifact_record(
        chart_id="c", instrument="XAUUSD", playbook="p", tf="H1",
        as_of=AS_OF, objects=objects, refused=[],
        provenance={"commit": "abc"}, renderer="r",
        panels=[{"role": "trade", "tf": "H1",
                 "ylim": [1900, 2100], "height_px": 500,
                 "frame_start": "", "frame_end": ""}])


def _obj(role, price, label):
    return {"kind": "trade-level", "role": role, "panel": "trade",
            "tf": "H1", "ts": AS_OF, "price": price,
            "label": label, "source_obs_id": SIG_ID,
            "source_kind": "signal", "edge_label": True}


def test_review_epsilon_risk_never_passes():
    objs = [_obj("entry", 2000.0, " ENTRY 2,000.0 "),
            _obj("stop", 1999.999999, " STOP 2,000.0 ")]
    verdict = A.review_chart(
        _record(objs), frames={"H1": frame()},
        signal={"entry": 2000, "stop": 1999.999999,
                "direction": 1, "targets": []})
    assert verdict["verdict"] == "REJECT"
    honest = [_obj("entry", 2000.0, " ENTRY 2,000.0 "),
              _obj("stop", 1990.0, " STOP 1,990.0 ")]
    verdict = A.review_chart(
        _record(honest), frames={"H1": frame()},
        signal={"entry": 2000, "stop": 1990, "direction": 1,
                "targets": []})
    assert verdict["verdict"] == "PASS", verdict


# ------------------------------------------------------- composed rehearsal
def test_composed_honest_truthful_forged_cannot_ride():
    f = frame(60)
    sig = NS(direction=1, entry_ref=2050.0, invalidation=2040.0,
             targets=[2070.0], entry_zone=(2048.0, 2052.0),
             kind="qm", score=82,
             factors=["H1 BOS", f"token={SECRET}"], atr=4.0,
             is_golden=False)
    st = state(60)
    st.close = float(f["close"].iloc[-1])
    lines = E._annotation_lines(st, sig, None, "XAUUSD", None)
    joined = "\n".join(lines)
    assert "Entry 2,050.0" in joined
    assert "Stop  2,040.0" in joined
    assert SECRET not in joined
    png = E._render_mpl(f, st, sig, style="signal")
    assert png[:4] == b"\x89PNG"
    stamped = SC.stamp_png_text(png, {"Chart-Record": "abc123",
                                      "api_key": SECRET})
    assert SECRET.encode() not in stamped
    assert SC.read_png_text(stamped)["Chart-Record"] == "abc123"
    life = lc(entry_ref=2050.0, structural_stop=2040.0,
              targets=[2070.0], fill_price=None, fill_ts=None,
              initial_broker_stop=None,
              entry_zone=(2048.0, 2052.0))
    objs, refused = A.collect_chart_objects(
        lifecycle=life, context=None, frames={"H1": f},
        alert_id="a", as_of=AS_OF, style="roles", studies={})
    assert not refused
    rec = _record([o.as_dict() for o in objs])
    assert SECRET not in str(rec)
    verdict = A.review_chart(
        rec, frames={"H1": f},
        signal={"entry": 2050, "stop": 2040, "direction": 1,
                "targets": [2070]})
    assert verdict["verdict"] == "PASS", verdict
    # future bar + secret label cannot ride the page JSON
    bars = SJ.clean_bar_dicts([
        {"time": int(f.index[-1].timestamp()), "open": 2058,
         "high": 2060, "low": 2057, "close": 2059},
        {"time": int(f.index[-1].timestamp()) + 365 * 86400,
         "open": 9999, "high": 9999, "low": 9999,
         "close": 9999}])
    assert len(bars) == 1 and bars[0]["close"] == 2059.0
    assert SECRET not in SJ.dumps_for_html(
        {"label": f"Bearer {SECRET}", "bars": bars})
    assert os.path.basename(__file__)
