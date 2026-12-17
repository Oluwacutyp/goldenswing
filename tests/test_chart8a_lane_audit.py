"""Chart round8 slice A: render-core degenerate audit, deeper.

New shapes past rounds 1-7: underscored/leet/encoded secret
assignments and bare Authorization/Cookie values, diacritic and
small-cap secret keys, boundary dressing (forecast 1.00/0.00,
percent-dressed drawdown limit, epsilon FVG/swing), free-text
clocks ("now"/"LIVE") minted as provenance, string/boolean/
complex/category study prices, verdict trend-geometry labels,
invisible/secret patch kwargs, flipping lifecycle state and
planned-with-fill incoherence, future lifecycle events ledgered
as happened, inverted premium/zone/OTE bands silently swapped,
a trendline callback mutating frame/theme/state mid-render,
review PASS from verdict labels / fill-substituted entry /
Decimal record prices, PNG post-IEND forgery riding a stamp,
unknown-timeframe and future-frame measured state, and a
partial first session presented as completed.
"""
import struct
import zlib
from decimal import Decimal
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
from goldenswing.charts import studies as ST

AS_OF = "2026-01-06T00:00:00+00:00"
SIG_ID = f"signal:a:{AS_OF}"
SECRET = "SECRETVALUE123456"


def frame(n=30, base=2000.0, freq="1h", start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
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
def test_secret_value_respellings_encoded_and_prefixed():
    shapes = [
        f"client_secret={SECRET}", f"my_token={SECRET}",
        f"user_password={SECRET}", f"Authorization: {SECRET}",
        f"Authorization={SECRET}", f"Cookie: session={SECRET}",
        f"Set-Cookie: id={SECRET}; Path=/", f"sessionid={SECRET}",
        f"otp={SECRET}", f"token2={SECRET}", f"tokens={SECRET}",
        f"t0ken={SECRET}", f"p@ssword: {SECRET}",
        f"B\u0435arer {SECRET}", f"Bearer%20{SECRET}",
        f"token%3D{SECRET}", f"token&#61;{SECRET}",
        f"api.key: {SECRET}", f"mnemonic: {SECRET}",
        f"seed phrase: {SECRET}", f"auth={SECRET}",
        f"AKIA{SECRET}ABCD", f"ghp_{SECRET}abcd1234",
        f"sk-{SECRET}abcd", f"t\u00f6ken={SECRET}",
    ]
    for shape in shapes:
        out = SJ.dumps_strict({"label": shape})
        assert SECRET not in out, shape
    # honest measurements / session names still ride
    assert "42" in SJ.dumps_strict({"label": "token_count=42"})
    assert "london" in SJ.dumps_strict({"label": "session=london"})
    assert "ENTRY 2,010.0" in SJ.dumps_strict(
        {"label": "ENTRY 2,010.0"})
    assert "bert" in SJ.dumps_strict({"label": "tokenizer=bert"})


def test_secret_keys_diacritic_smallcap_combining():
    for key in ("t\u00f6ken", "p\u00e4ssword", "s\u00e9cret",
                "apik\u00e9y", "authoriz\u00e4tion",
                "credenti\u00e4l", "cook\u00efe", "b\u00e9arer",
                "passw\u00f8rd", "\u1d1boken",
                "token\u0301", "my_t\u00f6ken"):
        out = SJ.dumps_strict({key: SECRET, "label": "ENTRY"})
        assert SECRET not in out, key
        assert "ENTRY" in out
    assert "42" in SJ.dumps_strict({"token_count": 42})
    assert "bert" in SJ.dumps_strict({"tokenizer": "bert"})


def test_chart_text_redacts_respelled_secrets():
    for mod in (E, A, S):
        assert SECRET not in mod._text(f"client_secret={SECRET}", 512)
        assert SECRET not in mod._text(f"t0ken={SECRET}", 512)
    assert SECRET not in tiles._text(f"Authorization: {SECRET}")
    assert E._text("ENTRY 2,010.0", 64) == "ENTRY 2,010.0"


# ---------------------------------------------------------------- engine
def test_forecast_boundary_never_certainty_or_zero():
    assert "1.00" not in E.ForecastNote(
        prob_direction=0.999).line()
    assert "0.00" not in E.ForecastNote(
        prob_direction=0.004).line()
    assert "top 0%" not in E.ForecastNote(rank_pct=100.0).line()
    assert "top 100%" not in E.ForecastNote(rank_pct=0.4).line()
    # exact endpoints and ordinary values still print plainly
    assert "P(move) 1.00" in E.ForecastNote(
        prob_direction=1.0).line()
    assert "P(move) 0.62" in E.ForecastNote(
        prob_direction=0.62).line()


def test_annotation_forged_forecast_and_enum_text():
    st = state(trend="TAKE LIVE", vol_regime="PASS",
               session="LIVE")
    lines = E._annotation_lines(
        st, None, NS(line=lambda: "TAKE LIVE PASS"),
        "TAKEUSD", "LIVE")
    joined = "\n".join(lines)
    assert "TAKE LIVE PASS" not in joined
    assert "trend TAKE" not in joined
    assert "PASS vol" not in joined
    assert "TAKEUSD" not in joined
    honest = E._annotation_lines(
        state(), None, None, "XAUUSD", None)
    assert "trend up" in "\n".join(honest)
    sig = NS(direction=1, entry_ref=2010.0, invalidation=2000.0,
             targets=[2030.0], entry_zone=None, kind="k",
             score=80, factors=[], atr=4.0, is_golden=False)
    with_forecast = E._annotation_lines(
        state(), sig, E.ForecastNote(prob_direction=0.62),
        "XAUUSD", None)
    assert "P(move) 0.62" in "\n".join(with_forecast)


def test_free_text_clock_is_not_provenance():
    for junk in ("LIVE TAKE", "now", "today", "2026-99-99"):
        assert E._ts_text(junk) == "", junk
        assert E._swing_ts_text(junk) == "", junk
    assert E._ts_text(AS_OF) == "2026-01-06 00:00 UTC"
    assert A.bar_obs_id("LIVE", "now") == ""
    assert A.bar_obs_id("H1", "now") == ""
    assert A.signal_obs_id("a", "LIVE") == ""
    assert A._parse_bar_obs("bar:H1:now") is None
    assert A.bar_obs_id("H1", AS_OF).startswith("bar:H1:2026-")
    assert A.signal_obs_id("a", AS_OF) == SIG_ID


def test_clean_lc_flipping_state_and_coherence():
    class FlipLC:
        def __init__(self):
            self.reads = 0
            for k, v in vars(lc()).items():
                if k != "state":
                    setattr(self, k, v)

        @property
        def state(self):
            self.reads += 1
            return "open" if self.reads == 1 else f"TAKE {SECRET}"

    assert E._clean_lc(FlipLC()).state in (
        "planned", "open", "closed")
    # planned claimed, fill proven: proven state wins
    planned = E._clean_lc(lc(state="planned"))
    assert planned.state == "open"
    exited = E._clean_lc(lc(
        state="planned", exit_price=2030.0,
        exit_ts=frame().index[-1].timestamp() + 3600))
    assert exited.state == "closed"
    # events before the fill / after the exit never happened
    fill_ts = frame().index[-1].timestamp()
    cleaned = E._clean_lc(lc(
        partials=[NS(ts=fill_ts - 3600, price=2020.0,
                     volume=0.005)],
        stop_events=[NS(ts=fill_ts - 60, level=2005.0,
                        reason="early")],
        exit_price=2030.0, exit_ts=fill_ts + 3600))
    assert cleaned.partials == ()
    assert cleaned.stop_events == ()


def test_role_trade_future_events_not_ledgered(monkeypatch):
    seen, specs_seen = [], []
    orig_safe = E._mpl_safe
    monkeypatch.setattr(
        E, "_mpl_safe",
        lambda x, cap=512: (seen.append(str(x)),
                            orig_safe(x, cap))[1])
    monkeypatch.setattr(
        E, "_mt5_edge_labels",
        lambda ax, x_hi, specs: specs_seen.extend(
            s.get("text", "") for s in specs))
    future = 4102444800.0  # 2100: no bar contains it
    E._render_role_trade(
        frame(), lc(state="planned", fill_ts=future,
                    partials=[NS(ts=future, price=2020.0,
                                 volume=0.005)],
                    stop_events=[NS(ts=future, level=2005.0,
                                    reason="later")],
                    exit_price=2030.0, exit_ts=future),
        instrument="XAUUSD", tf_label="H1", playbook="p",
        score_line="s")
    joined = "\n".join(seen + specs_seen)
    assert "fill @" not in joined
    assert "partial" not in joined
    assert "exit 2,030" not in joined
    assert " FILL" not in joined
    assert " EXIT" not in joined
    # honest filled lifecycle still ledgers
    seen.clear()
    specs_seen.clear()
    E._render_role_trade(
        frame(), lc(), instrument="XAUUSD", tf_label="H1",
        playbook="p", score_line="s")
    assert "fill @" in "\n".join(seen)


class _FakeAx:
    def __init__(self):
        self.spans, self.lines, self.texts, self.patches = \
            [], [], [], []

    def axhspan(self, *a, **k):
        self.spans.append(a)

    def axhline(self, *a, **k):
        self.lines.append(a)

    def text(self, *a, **k):
        self.texts.append(a[2] if len(a) > 2 else "")

    def add_patch(self, p):
        self.patches.append(p)

    def plot(self, *a, **k):
        pass


def test_inverted_bands_not_swapped_and_labels_whitelisted():
    ax = _FakeAx()
    E._mt5_premium_discount(ax, 0, 10, 2100.0, 2000.0,
                            E._THEMES["classic"])
    assert ax.spans == []  # inverted range is absent, not swapped
    ax = _FakeAx()
    E._mt5_premium_discount(ax, 0, 10, 2000.0, 2100.0,
                            E._THEMES["classic"])
    assert len(ax.spans) == 2
    ax = _FakeAx()
    specs = E._mt5_fib(ax, 10, [], (2100.0, 2000.0),
                       E._THEMES["classic"])
    assert ax.spans == [] and specs == []
    ax = _FakeAx()
    specs = E._mt5_nearby_lines(
        ax, 10, [{"level": 2000.0, "side": "support",
                  "tier": "TAKE LIVE", "tf": "LIVE"}],
        E._THEMES["classic"])
    assert "TAKE" not in specs[0]["text"]
    assert "LIVE" not in specs[0]["text"]
    ax = _FakeAx()
    specs = E._mt5_session_levels(
        ax, 10, [{"high": 2010.0, "low": 1990.0,
                  "label_high": "TAKE LIVE",
                  "label_low": "PASS"}],
        E._THEMES["classic"])
    assert all("TAKE" not in s["text"] and "PASS" not in s["text"]
               for s in specs)
    # inverted signal zone skips nothing, fabricates no band
    zones = [NS(level=2005.0, side="support", tf="H1",
                tier="MAJOR", swing_ts=None)]
    out = E.zones_to_study_dicts(
        zones, 2010.0, {"bottom": 2100.0, "top": 2000.0})
    assert len(out) == 1


def test_trendline_callback_cannot_mutate_render():
    df = frame()
    st = state()

    def make_features(mutate):
        class Line:
            anchor1_index = 5
            direction = 1
            state = "ACTIVE"

            def price_at(self, x):
                if mutate:
                    df.iloc[-1, df.columns.get_loc("close")] = 9999.0
                    E._THEMES["classic"]["bg"] = "#ff0000"
                    st.timestamp = frame().index[0]
                    st.trend = "TAKE"
                return 2005.0

        return NS(trendlines=NS(active=[Line()]), fib=None)

    honest_state = state()
    honest_state.features = make_features(False)
    honest = E._render_mpl(frame(), honest_state, None)
    bg = E._THEMES["classic"]["bg"]
    try:
        st.features = make_features(True)
        forged = E._render_mpl(df, st, None)
    finally:
        E._THEMES["classic"]["bg"] = bg
    assert forged == honest


def test_flipping_state_timestamp_one_read():
    class FlipState:
        def __init__(self):
            self.reads = 0
            for k, v in vars(state()).items():
                if k != "timestamp":
                    setattr(self, k, v)

        @property
        def timestamp(self):
            self.reads += 1
            return frame().index[-1] if self.reads == 1 \
                else frame().index[0]

    honest = E._render_mpl(frame(), state(), None)
    assert E._render_mpl(frame(), FlipState(), None) == honest


# ---------------------------------------------------------------- studies
def test_studies_dtype_dress_never_computes():
    idx = frame(40).index
    dresses = [
        pd.array([str(2000 + i) for i in range(40)],
                 dtype="string"),
        pd.array([True] * 40, dtype="boolean"),
        np.array([2000 + i + 5j for i in range(40)]),
        pd.Categorical([2000 + i for i in range(40)]),
    ]
    for vals in dresses:
        df = pd.DataFrame(
            {"open": vals, "high": vals, "low": vals,
             "close": vals}, index=idx)
        out = ST.study_series(df, "ema_pair",
                              {"fast": 2, "slow": 3})
        assert out is None or not np.isfinite(
            out["fast"]).any(), type(vals)
    honest = ST.study_series(frame(40), "ema_pair",
                             {"fast": 9, "slow": 21})
    assert np.isfinite(honest["fast"][-1])


def test_trend_geometry_verdict_labels_absent():
    out = ST.study_series(frame(5), "trend_geometry", {"levels": {
        "TAKE LIVE PASS": 2010.0, "t0ken": 2020.0,
        "Impulse origin": 2005.0, "origin": 2006.0}})
    assert set(out) == {"Impulse origin", "origin"}
    assert ST.study_series(
        frame(40), "bollinger", {"period": 1}) is None
    honest = ST.study_series(frame(40), "bollinger",
                             {"period": 20})
    assert np.isfinite(honest["upper"][-1])


# ------------------------------------------------------------------ tiles
def test_drawdown_percent_limit_is_unavailable():
    ax = _FakeAx()
    tiles.drawdown_bar(ax, x0=0, x1=1, y=0, h=0.1,
                       drawdown=0.212, limit=15, halted=False)
    assert any("unavailable" in t for t in ax.texts)
    ax = _FakeAx()
    tiles.drawdown_bar(ax, x0=0, x1=1, y=0, h=0.1,
                       drawdown=0.212, limit=0.15, halted=False)
    assert ax.texts == ["HALT"] and len(ax.patches) == 2


# -------------------------------------------------------------------- mpl
def test_patch_invisible_or_secret_kwargs_refused():
    for kw in ({"alpha": 0}, {"visible": False},
               {"facecolor": f"token={SECRET}"},
               {"hatch": SECRET}, {"transform": "x"},
               {"facecolor": (1, 0, 0, 0)}):
        with pytest.raises((ValueError, TypeError)) as exc:
            _mpl.rect((0, 0), 1, 1, **kw)
        assert SECRET not in str(exc.value)
    patch = _mpl.rect((0, 0), 1, 1, facecolor="#26a69a",
                      edgecolor="none", alpha=0.5, linewidth=1.0)
    assert patch.get_visible()


# --------------------------------------------------------------- artifact
def _record(objects, provenance=None, as_of=AS_OF, panels=None):
    return A.build_artifact_record(
        chart_id="c", instrument="XAUUSD", playbook="p", tf="H1",
        as_of=as_of, objects=objects, refused=[],
        provenance=provenance or {"commit": "abc"},
        renderer="r",
        panels=panels or [{"role": "trade", "tf": "H1",
                           "ylim": [1900, 2200],
                           "height_px": 500.0,
                           "frame_start": "", "frame_end": ""}])


def _obj(role, price, label, **kw):
    d = {"kind": "trade-level", "role": role, "panel": "trade",
         "tf": "H1", "ts": AS_OF, "price": price, "label": label,
         "source_obs_id": SIG_ID, "source_kind": "signal",
         "edge_label": True}
    d.update(kw)
    return d


_BASE = [_obj("entry", 2010.0, " ENTRY 2,010.0 "),
         _obj("stop", 2000.0, " STOP 2,000.0 "),
         _obj("target-1", 2030.0, " T1 2,030.0 ")]
_SIGNAL = {"entry": 2010, "stop": 2000, "direction": 1,
           "targets": [2030]}


def test_review_forged_labels_and_substitutes_reject():
    frames = {"H1": frame()}
    assert A.review_chart(
        _record(_BASE), frames=frames,
        signal=_SIGNAL)["verdict"] == "PASS"
    verdict_label = [_obj("entry", 2010.0,
                          " ENTRY 2,010.0 TAKE LIVE PASS ")] \
        + _BASE[1:]
    assert A.review_chart(
        _record(verdict_label), frames=frames,
        signal=_SIGNAL)["verdict"] == "REJECT"
    # a fill line does not substitute for the missing entry level
    epoch = pd.Timestamp(AS_OF).timestamp()
    fill_only = [_obj(
        "fill", 2150.0, " FILL 2,150.0 ", source_kind="event",
        source_obs_id=f"event:fill:{epoch:.3f}")] + _BASE[1:]
    assert A.review_chart(
        _record(fill_only), frames=frames,
        signal=_SIGNAL)["verdict"] == "REJECT"
    # Decimal record price is not the builder's float record
    rec = _record(_BASE)
    rec["objects"][0]["price"] = Decimal(2010)
    rec["record_sha"] = A.record_sha(rec)
    assert A.review_chart(
        rec, frames=frames, signal=_SIGNAL)["verdict"] == "REJECT"
    # diacritic secret key in provenance
    rec = _record(_BASE, provenance={
        "commit": "abc", "t\u00f6ken": SECRET})
    assert SECRET not in str(rec)
    # free-text as_of / panel span clocks
    rec = _record(_BASE, as_of="now")
    assert A.review_chart(
        rec, frames=frames, signal=_SIGNAL)["verdict"] == "REJECT"
    rec = _record(_BASE, panels=[{
        "role": "trade", "tf": "H1", "ylim": [1900, 2200],
        "height_px": 500.0, "frame_start": "now",
        "frame_end": "now"}])
    assert A.review_chart(
        rec, frames=frames, signal=_SIGNAL)["verdict"] == "REJECT"


def test_review_frames_respelled_first_wins_and_nearby():
    fr = frame()
    bar = {"kind": "swing-marker", "role": "swing",
           "panel": "trade", "tf": "H1",
           "ts": fr.index[10].isoformat(),
           "price": float(fr["high"].iloc[10]), "label": "H",
           "source_obs_id": A.bar_obs_id("H1", fr.index[10]),
           "source_kind": "bar", "edge_label": False}
    forged = fr.copy()
    forged.iloc[10, forged.columns.get_loc("high")] = 9999.0
    rec = _record(_BASE + [bar])
    # canonical first key wins, as the collector reads frames
    assert A.review_chart(
        rec, frames={"\uff28\uff11": fr, "H1": forged},
        signal=_SIGNAL)["verdict"] == "PASS"
    nearby = A._nearby_by_level({"nearby": [
        {"level": 2000.0, "tf": "H1", "tier": "MINOR",
         "side": "support"},
        {"level": 2000.0, "tf": "H1", "tier": "MAJOR",
         "side": "resistance"}]})
    assert nearby[(2000.0, "H1")]["tier"] == "MINOR"


# ------------------------------------------------------------- screenshot
def _chunk(typ, data):
    return (struct.pack(">I", len(data)) + typ + data
            + struct.pack(">I", zlib.crc32(typ + data)
                          & 0xFFFFFFFF))


def test_stamp_png_post_iend_and_malformed_forgery():
    png = E._render_mpl(frame(5), state(5), None)
    forged = png + _chunk(b"tEXt", b"Chart-Record\x00forged") \
        + _chunk(b"IEND", b"")
    stamped = SC.stamp_png_text(forged, {"Chart-Record": "real"})
    assert b"forged" not in stamped
    assert SC.read_png_text(stamped)["Chart-Record"] == "real"
    # malformed chunk before IEND: no stamp rides beside forgery
    malformed = png[:33] + b"\x00\x00\x00\x05junk" \
        + _chunk(b"tEXt", b"Chart-Record\x00forged") + png[33:]
    out = SC.stamp_png_text(malformed, {"Chart-Record": "real"})
    assert b"real" not in out
    # case/space-variant duplicates read first-wins only
    dup = png[:-12] + _chunk(b"tEXt", b"Chart-Record\x00real") \
        + _chunk(b"tEXt", b"chart-record \x00forged") + png[-12:]
    text = SC.read_png_text(dup)
    assert text.get("Chart-Record") == "real"
    assert "chart-record " not in text
    # secret-key chunks are never read back as provenance
    secret_png = png[:-12] + _chunk(
        b"tEXt", f"api_key\x00{SECRET}".encode()) + png[-12:]
    assert SECRET not in str(SC.read_png_text(secret_png))


def test_stamp_chart_png_commit_run_shapes():
    png = E._render_mpl(frame(5), state(5), None)
    out = A.stamp_chart_png(png, {
        "record_sha": "a" * 64,
        "provenance": {"commit": SECRET, "run_id": SECRET}})
    assert SECRET.encode() not in out
    honest = A.stamp_chart_png(png, {
        "record_sha": "a" * 64,
        "provenance": {"commit": "abc1234def",
                       "run_id": "0123456789ab"}})
    text = SC.read_png_text(honest)
    assert text["Chart-Commit"] == "abc1234def"
    assert text["Chart-Run"] == "0123456789ab"


# -------------------------------------------------------------- structure
def test_mtf_unknown_tf_and_future_frame_absent():
    assert S.mtf_state(frame(), tf="LIVE")["available"] is False
    assert S.mtf_state(frame(1), tf="H1")["available"] is False
    assert S.mtf_state(frame(), tf="H1")["available"] is True
    future = frame(30, start="2099-01-05")
    assert E._frame_usable(future) is False
    with pytest.raises(ValueError):
        S.measure_workspace(future)
    assert ST.study_series(future, "ema_pair") is None


def test_structure_epsilon_and_partial_session():
    idx = pd.date_range("2026-01-05", periods=6, freq="1h",
                        tz="UTC")
    eps = pd.DataFrame(
        {"open": [2000., 2000., 2002., 2002., 2002., 2002.],
         "high": [2001., 2001., 2003., 2003., 2003., 2003.],
         "low": [1999., 1999., 2001.0000000001, 2001.5,
                 2001.5, 2001.5],
         "close": [2000., 2000., 2002., 2002., 2002., 2002.]},
        index=idx)
    gaps = S.detect_fvgs(eps)
    assert all(g["top"] - g["bottom"] > 1e-9 for g in gaps)
    pts = [S.SwingPoint(0, idx[0], 2000.0, "high"),
           S.SwingPoint(5, idx[5], 2000.0000000001, "high"),
           S.SwingPoint(10, pd.Timestamp("2200-01-01", tz="UTC"),
                        1990.0, "low")]
    labels = S.label_swings(pts)
    assert [x["label"] for x in labels] == ["H", "EH"]
    assert S.volatility_regime(frame(3))["regime"] == "unknown"
    # first session starts mid-day: not a completed session
    partial = frame(96, start="2026-01-05 12:00")
    dates = [x["date"] for x in S.session_levels(partial,
                                                 count=30)]
    assert "2026-01-05" not in dates
    assert "2026-01-06" in dates


# -------------------------------------------------------------- composed
def test_composed_forged_signal_no_live_secret_claim(monkeypatch):
    seen = []
    orig_safe = E._mpl_safe
    monkeypatch.setattr(
        E, "_mpl_safe",
        lambda x, cap=512: (seen.append(str(x)),
                            orig_safe(x, cap))[1])
    sig = NS(direction=1, entry_ref=2010.0, invalidation=2000.0,
             targets=[2030.0], entry_zone=None,
             kind=f"client_secret={SECRET}", score=99.9,
             factors=[f"t0ken={SECRET}"], atr=4.0,
             is_golden=False)
    png = E._render_mpl(frame(), state(trend="TAKE"),
                        sig, instrument="TAKEUSD",
                        timeframe="LIVE")
    joined = "\n".join(seen)
    assert SECRET not in joined
    assert "TAKEUSD" not in joined
    assert "LIVE" not in joined
    stamped = SC.stamp_png_text(
        png, {"Chart-Record": "real", "t\u00f6ken": SECRET,
              "Note": f"B\u0435arer {SECRET}"})
    assert SECRET.encode() not in stamped
    assert SC.read_png_text(stamped)["Chart-Record"] == "real"
