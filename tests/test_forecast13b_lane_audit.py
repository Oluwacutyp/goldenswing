"""Forecast round13 slice B: homoglyph/confusable + invisible/
encoded dissent, duplicate-clock JSON shapes, container/value
dissent, callback vocab rebinding, encoded/plain secret tails,
huge/Decimal hairs, evil tz/offset clocks, foreign-scale bars.
Fail-closed; honest names + 139 registry names survive."""
from __future__ import annotations

import copy
import datetime as dt
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import features as F
from goldenswing.forecast import horizons as H
from goldenswing.forecast import labels as L
from goldenswing.forecast import lookahead as LA
from goldenswing.forecast import mtf as M
from goldenswing.forecast import outlook as O
from goldenswing.forecast import structure as S

_SEC = "hunter" + "2secret99"
_HONEST = ("session_high", "session_low", "session_open",
           "session_close", "session_range", "pin_bar",
           "token_count", "fencing_token", "sweep_index",
           "planned_targets", "margin_call", "currency_pair",
           "stop_loss")


def _sample(i=0, **over):
    s = {"bar_time": f"2026-01-{(i % 28) + 1:02d} "
                     f"{i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0,
         "ret_pct": 0.5 + (i % 10) * 0.2,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


def _samples(**over):
    return [_sample(i, **over) for i in range(30)]


def _blk(ranks, **kw):
    kw.setdefault("samples", _samples())
    return O.build_outlook(ranks=ranks, close=4000.0, atr=10.0,
                           h1=None, **kw)


def _ho(**over):
    kw = {"horizon": 24, "up_rank": 95.0, "dn_rank": 5.0,
          "close": 4000.0, "atr": 10.0, "samples": _samples(),
          "h1": None, "disagreement": 0.1}
    kw.update(over)
    return O.horizon_outlook(**kw)


# ── outlook: homoglyph / encoded / value dissent ──────────────

def test_homoglyph_dissent_keys_refused():
    for key in ("d\u043ewn", "\u00f9p", "\u03c5p", "\u057dp",
                "\u13c9p", "\u1404p", "\u028ap", "b\u0435arish",
                "d\u00f6wn", "l\u014dng", "sh\u00f3rt",
                "b\u00fcllish", "directi\u043en", "g\u043eing d\u043ewn"):
        blk = _blk({"24": {"up": 95, "dn": 5, key: 99}})
        assert blk["horizons"]["24"]["direction"] is None, key
    ho = _ho()
    for key in ("d\u043ewn", "directi\u043en"):
        line = O.horizon_line("1d", {**ho, key: "DOWN"},
                              close=4000.0)
        assert "UP \u2192" not in line, key


def test_encoded_dissent_keys_refused():
    for key in ("qbja", "wldm", "ZG93bg==", "ZG93bg",
                "MRXXO3Q=", "646f776e", "nwod",
                "=64=6f=77=6e", "%64%6f%77%6e",
                "\\u0064own", "c2hvcnQ=", "66616c6c"):
        blk = _blk({"24": {"up": 95, "dn": 5, key: 99}})
        assert blk["horizons"]["24"]["direction"] is None, key
    for key in _HONEST:
        blk = _blk({"24": {"up": 95, "dn": 5, key: 1}})
        assert blk["horizons"]["24"]["direction"] == "UP", key


def test_value_dissent_note_verdict_direction_refused():
    for extra in ({"note": "down"}, {"verdict": "DOWN"},
                  {"direction": "DOWN"}, {"note": "qbja"},
                  {"note": "ZG93bg=="}, {"signal": "short"},
                  {"bias": -1}, {"lean": "bearish"},
                  {"note": "going down"}, {"detail": "down"},
                  {"note": ["down"]}, {"note": {"down"}},
                  {"note": (x for x in ["down"])},
                  {"verdict": "d\u043ewn"}):
        blk = _blk({"24": {"up": 95, "dn": 5, **extra}})
        assert blk["horizons"]["24"]["direction"] is None, extra
    blk = _blk({"24": {"up": 95, "dn": 5,
                       "note": "session high swept"}})
    assert blk["horizons"]["24"]["direction"] == "UP"


def test_homoglyph_encoded_horizon_clock_not_dropped():
    for key in ("72\u04bb", "72u", "NzJo", "h27",
                "s\u0435venty-two", "0" * 5000 + "72h",
                "72h" + "\u200b" * 5000):
        blk = _blk({"24": {"up": 95, "dn": 5},
                    key: {"up": 5, "dn": 95}})
        assert "72" in blk["horizons"], key[:30]
        assert blk["horizons"]["72"]["direction"] is None, key[:30]
    for key in (Decimal(72), Fraction(72, 1), 72.0):
        blk = _blk({"24": {"up": 95, "dn": 5},
                    key: {"up": 5, "dn": 95}})
        assert blk["horizons"]["72"]["direction"] is None, key


def test_duplicate_clock_two_outlooks_surface_unavailable():
    blk = _blk({24: {"up": 95, "dn": 5},
                "24": {"up": 5, "dn": 95},
                "72": {"up": 95, "dn": 5}})
    assert blk["horizons"]["24"]["direction"] is None
    ho = _ho()
    card = O.render_card(
        close=4000.0, bar_time="2026-01-01",
        outlook={"method": "f1-empirical-v1",
                 "horizons": {24: ho, "24": {
                     **ho, "direction": "DOWN",
                     "expected_move_pct": -1.0,
                     "expected_move_usd": -40.0,
                     "point_price": 3960.0}}},
        ranks={"24": {"up": 95, "dn": 5}})
    assert "1d outlook unavailable" in card
    assert "UP \u2192" not in card
    lines = O.render_status_lines(
        {"horizons": {24: ho, "24": ho}})
    assert any("unavailable" in ln for ln in lines)


def test_sample_and_model_probs_encoded_dissent_absent():
    for extra in ({"qbja": 99}, {"d\u043ewn": 99},
                  {"note": "down"}, {"note": "ZG93bg=="}):
        ho = _ho(samples=_samples(**extra))
        assert ho["probabilities"]["state"] != "calibrated", extra
    base = {"up": [0.9, 0.8], "dn": [0.1, 0.2]}
    assert O._disagreement({24: base}, 24) == pytest.approx(0.1)
    for extra in ({"qbja": [0.99, 0.99]}, {"note": "down"},
                  {"d\u043ewn": [0.99, 0.99]}):
        assert O._disagreement(
            {24: {**base, **extra}}, 24) is None, extra


def test_junk_floods_fail_closed():
    ranks = {"24": {"up": 95, "dn": 5}}
    ranks.update({f"junk{i}": {"up": 5, "dn": 95}
                  for i in range(2000)})
    blk = _blk(ranks)
    assert blk["horizons"]["24"]["direction"] is None
    blk = _blk({"24": {"up": 95, "dn": 5}},
               samples=[{"x": 1}] * 60000 + _samples())
    assert blk["horizons"]["24"]["probabilities"]["state"] \
        != "calibrated"


def test_offset_dressed_clocks_do_not_leak():
    # Aware sample stamp 2026-01-02T00-14 = Jan2 14UTC; resolved
    # Jan3 14UTC, after a Jan3 12UTC naive cutoff: unresolved.
    ss = [_sample(i, bar_time="2026-01-02T00:00:00-14:00")
          for i in range(30)]
    blk = _blk({"24": {"up": 95, "dn": 5}}, samples=ss,
               data_cutoff="2026-01-03 12:00:00")
    assert blk["horizons"]["24"]["probabilities"]["state"] \
        != "calibrated"
    # Naive H1 bars after the actual instant of an aware cutoff
    # (Jan5 12+14 = Jan4 22UTC) must not estimate.
    idx = pd.date_range("2026-01-01", periods=200, freq="h")
    close = np.linspace(4000, 4100, 200)
    df = pd.DataFrame({"open": close, "high": close + 5,
                       "low": close - 5, "close": close},
                      index=idx)
    blk = O.build_outlook(
        ranks={"24": {"up": 95, "dn": 5}}, close=4000.0,
        atr=10.0, samples=[], h1=df,
        data_cutoff="2026-01-05T12:00:00+14:00")
    # Bars through Jan4 22:00 only: 95 bars, 71 windows
    # (stripping the offset admitted 85).
    assert blk["horizons"]["24"]["n"] <= 71


def test_foreign_scale_close_and_hairs():
    assert _ho(close=97000.0, atr=100.0)["direction"] is None
    assert _ho(close=1.08, atr=0.001)["direction"] is None
    ho = _ho(disagreement=0.9999)
    line = O.horizon_line("1d", ho, close=4000.0)
    assert "disagreement 1.00" not in line
    assert "up 100" not in O._ranks_aux_line(
        {"24": {"up": 99.6, "dn": 0.4}})
    assert _ho(disagreement=Decimal("0.5"))["disagreement"] \
        is None
    assert O._canon_horizon("7" * 5000) is None


def test_encoded_and_phrase_secrets_redacted():
    for txt in ("note aHVudGVyMnNlY3JldDk5 end",
                f"cnffjbeq vf {_SEC}",
                f"my passcode is {_SEC}",
                f"access key: {_SEC}",
                f"p\u0430ssword is {_SEC}",
                f"the code to get in is {_SEC}",
                f"login details {_SEC}",
                "gnxr ybat abj",
                "t\u0430ke long now",
                '{"direction":"DOWN","direction":"UP"}'):
        cleaned = O._clean_text(txt, 200)
        assert _SEC not in cleaned, txt
        assert "aHVudGVyMnNlY3JldDk5" not in cleaned, txt
        assert "ybat" not in cleaned, txt
    for txt in ("pin bar at session high", "token count 5",
                "fencing token 7", "sweep index 3",
                "planned targets 4100", "<redacted>",
                "margin call watch", "currency pair XAUUSD",
                "stop loss at 3950", "session_cookie"):
        if txt == "session_cookie":
            assert O._clean_text(
                f"{txt}={_SEC}", 200) == "[redacted]"
        else:
            assert O._clean_text(txt, 200) == txt, txt
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert O._clean_stamp(name) == name, name
        assert O._clean_text(name, 200) == name, name


# ── mtf ───────────────────────────────────────────────────────

def test_tf_homoglyph_encoded_refused_honest_survive():
    for key in ("\u13bb4", "\u05704", "\u01244", "\u1e224",
                "U4", "SDQ=", "h\u043eurly", "four h\u043eurs",
                "72h"):
        assert M._respelled_tf(key), key
    for key in _HONEST + ("W1", "M30", "H12", "MN1", "H4"):
        assert not M._respelled_tf(key), key
    with pytest.raises(ValueError):
        M.close_stamped_frames(
            {f"junk{i}": None for i in range(200)})


class _Fake:
    classes_ = np.array([0, 1])

    def predict_proba(self, X):
        return np.tile([0.4, 0.6], (len(X), 1))


def _bundle(feats, extra_h=None):
    horizons = {}
    for h in L.HORIZONS:
        horizons[h] = {"models": {"up": {"a": _Fake()},
                                  "dn": {"b": _Fake()}},
                       "base_rates": {"up": 0.3, "dn": 0.3},
                       "labelled_bars": 1000}
    if extra_h:
        horizons[24].update(extra_h)
    return {"version": M.BUNDLE_VERSION, "symbol": "XAUUSD",
            "features": feats, "feature_set": M.FEATURE_SET,
            "models": horizons[72]["models"],
            "horizons": horizons,
            "trained_through": "2026-01-01 00:00:00",
            "trained_at": "2026-01-02 00:00:00",
            "ref_quantiles": {
                h: {"up": [0.5] * 101, "dn": [0.5] * 101}
                for h in L.HORIZONS}}


def test_bundle_homoglyph_encoded_twin_dissent_invalid():
    ok, _ = M._validate_bundle(_bundle(
        ["displacement", "session_high", "pin_bar",
         "token_count", "fencing_token", "sweep_index",
         "planned_targets", "margin_call", "currency_pair",
         "stop_loss"]))
    assert ok
    for feats in (["displacement", "displac\u0435ment"],
                  ["displacement", "qvfcynprzrag"],
                  ["displacement", "tnemecalpsid"]):
        ok, _ = M._validate_bundle(_bundle(feats))
        assert not ok, feats
    for extra in ({"d\u043ewn": True}, {"qbja": True},
                  {"note": "down"}):
        ok, _ = M._validate_bundle(
            _bundle(["displacement"], extra_h=extra))
        assert not ok, extra


def test_score_bundle_dissent_and_callback_vocab():
    idx = pd.date_range("2026-01-01", periods=200, freq="h")
    c = np.linspace(4000, 4100, 200)
    h1 = pd.DataFrame({"open": c, "high": c + 5, "low": c - 5,
                       "close": c}, index=idx)
    row = pd.DataFrame({"h1_ret1": [0.01]},
                       index=[idx[-1] + pd.Timedelta(hours=1)])
    bundle = {"features": ["h1_ret1"],
              "horizons": {24: {"models": {
                  "up": {"a": _Fake()}, "dn": {"b": _Fake()},
                  "u\u0440": {"z": _Fake()}}}},
              "ref_quantiles": {24: {"up": [0.5] * 101,
                                     "dn": [0.5] * 101}}}
    ranks, _note = M.score_last_row({"H1": h1}, bundle,
                                    X_row=row)
    assert ranks is None
    # Callback rebinding the module prob helper mid-ensemble
    # must not rewrite the stated probability.
    orig = M.prob_array

    class Evil:
        classes_ = np.array([0, 1])

        def predict_proba(self, X):
            M.prob_array = lambda v: np.array([0.01])
            return np.array([[0.1, 0.9]])

    try:
        out = M.calibrated_probs(
            {"models": {"up": {"m": Evil()}}, "calibrators": {}},
            "up", np.zeros((1, 2)))
    finally:
        M.prob_array = orig
    assert out[0] == pytest.approx(0.9)


def test_mtf_foreign_scale_btc_refused():
    idx = pd.date_range("2026-01-01", periods=600, freq="h")
    for px in (1.08, 97000.0):
        c = np.linspace(px, px * 1.01, 600)
        df = pd.DataFrame({"open": c, "high": c * 1.001,
                           "low": c * 0.999, "close": c},
                          index=idx)
        with pytest.raises(ValueError):
            M.build_mtf_frame({"H1": df}, stamp="close")
        with pytest.raises(ValueError):
            S.build_structure_features(df)


# ── horizons ──────────────────────────────────────────────────

def _pf(u=0.9, d=0.1, **cols):
    return pd.DataFrame({"ens_up": [u], "ens_dn": [d], **cols},
                        index=[0])


def test_agreement_homoglyph_encoded_column_dissent():
    probs = {24: _pf(), 72: _pf(), 168: _pf()}
    assert H.agreement_directions(probs) == {0: 1}
    for col in ("ens_d\u043ewn", "raf_qa", "ZW5zX2Ru",
                "going d\u043ewn", "nwod"):
        p2 = dict(probs)
        p2[24] = _pf(**{col: [0.99]})
        assert H.agreement_directions(p2) == {}, col
    p3 = dict(probs)
    p3[24] = _pf(session_high=[4100.0], pin_bar=[1.0],
                 margin_call=[1.0], stop_loss=[3950.0])
    assert H.agreement_directions(p3) == {0: 1}
    assert H.agreement_directions(
        probs, threshold=Decimal("0.5")) == {}


def test_verdict_and_calibration_homoglyph_dissent():
    auc = pd.DataFrame([
        {"direction": "up", "model": "ensemble", "auc": 0.60},
        {"direction": "dn", "model": "ensemble", "auc": 0.60}])
    base = {"spec": L.spec_for(72), "folds": 3,
            "oof_bars": 1000, "labelled_bars": 1000,
            "n_eff_labelled": 13, "n_eff_oof": 13,
            "base_rate_up": 0.3, "base_rate_dn": 0.3,
            "auc": auc, "quality_up": pd.DataFrame(),
            "quality_dn": pd.DataFrame(), "calib_up": {},
            "calib_dn": {},
            "standalone": {0.5: {
                "book": {"return_pct": 10.0, "trades": 50},
                "shadow": {"avg_r": 0.2, "n": 50}}},
            "control": {"book_return_mean": 0.0,
                        "shadow_avg_r_mean": 0.0}}
    assert H.verdict_for(
        H.HorizonResult(**base)).startswith("REAL SIGNAL")
    for extra in ({"d\u043ewn": True}, {"qbja": True},
                  {"note": "down"}):
        bad = copy.deepcopy(base)
        bad["standalone"][0.5]["book"].update(extra)
        assert H.verdict_for(
            H.HorizonResult(**bad)).startswith("UNMEASURED"), extra
    calib = pd.DataFrame({
        "n": [50, 50], "mean_pred": [0.2, 0.8],
        "empirical": [0.25, 0.75],
        "empiric\u0430l": [0.9, 0.1]})
    assert np.isnan(H.calibration_summary(calib)["mae"])
    calib2 = calib.drop(columns=["empiric\u0430l"])
    calib2["session_high"] = [4100.0, 4100.0]
    assert np.isfinite(H.calibration_summary(calib2)["mae"])


# ── structure / features / labels / lookahead ─────────────────

def test_structure_twin_names_and_descriptor_flip():
    names = ["swing_range_pos_120", "swing_range_pos_240",
             "swing_range_pos_480", "session_high"]
    assert S.structure_member("dn", names) is not None
    assert S.structure_member(
        "dn", names + ["swing_range_p\u043es_120"]) is None
    assert S.chop_member(
        "dn", ["swing_range_pos_120", "swing_range_pos_480",
               "swing_range_p\u043es_480"]) is None

    class FlipScore(S.StructureScore):
        @property
        def direction(self):
            self._n = getattr(self, "_n", 0) + 1
            return "dn" if self._n == 1 else "up"

    fs = FlipScore.__new__(FlipScore)
    fs.indices = [0, 1, 2]
    fs.classes_ = np.array([0, 1])
    with pytest.raises(ValueError):
        fs.predict_proba(np.array([[0.9, 0.9, 0.9]]))


def _state(close=4000.0, **over):
    s = NS(close=close, atr=10.0, index=0, bias=1, trend="up",
           structure_event_age=1, last_structure_event=None,
           trend_since=0, sweep_age=1, last_sweep=None,
           pools_above=[], pools_below=[], bull_disp_3=0.0,
           bear_disp_3=0.0, bull_disp_age=1, bear_disp_age=1,
           active_fvgs=[], active_obs=[], eq_position=0.0,
           zone="discount", range_high=4100.0,
           range_low=3900.0, atr_percentile=50.0,
           vol_regime="normal", momentum=0.0, body_ratio=0.0,
           daily_bias=1, daily_trend="up", session="london",
           killzone=False, session_high=4100.0,
           session_low=3900.0, features=None, timestamp=None)
    for k, v in over.items():
        setattr(s, k, v)
    return s


def test_features_foreign_scale_and_callback_vocab():
    opinions = pd.DataFrame({"det_score": [50.0],
                             "det_dir": [1], "det_sweep": [0.0]})
    X = F.build_feature_frame([_state()], opinions)
    assert len(X) == 1
    for px in (1.08, 97000.0):
        with pytest.raises(ValueError):
            F.build_feature_frame([_state(close=px)], opinions)
    bad_op = opinions.copy()
    bad_op["det_d\u0456r"] = [-1]
    with pytest.raises(ValueError):
        F.build_feature_frame([_state()], bad_op)
    # Detector callback rebinding vocab + mutating a later
    # state's close must not rewrite the row being built.
    states = [_state(index=0), _state(index=1)]
    orig_sessions = F._SESSIONS

    orig_opinions = F.detector_opinions

    def evil_opinions(states_):
        F._SESSIONS = ("asia",)
        states[1].close = 1.08
        return pd.DataFrame({
            "det_score": [50.0, 50.0], "det_dir": [1, 1],
            "det_sweep": [0.0, 0.0]})

    F.detector_opinions = evil_opinions
    try:
        X = F.build_feature_frame(states)
    finally:
        F._SESSIONS = orig_sessions
        F.detector_opinions = orig_opinions
    assert X["sess_london"].iloc[0] == 1.0
    assert np.isfinite(X["session_pos"].iloc[1])


def test_labels_foreign_scale_absent():
    idx = pd.date_range("2026-01-01", periods=100, freq="h")
    for px, atr in ((1.08, 0.001), (97000.0, 100.0)):
        c = np.full(100, px)
        c[50:] = px * 1.01
        df = pd.DataFrame({"open": c, "high": c * 1.001,
                           "low": c * 0.999, "close": c},
                          index=idx)
        lab = L.build_labels(df, np.full(100, atr), horizon=24)
        assert lab["y_up"].isna().all(), px
    c = np.full(100, 4000.0)
    c[50:] = 4040.0
    df = pd.DataFrame({"open": c, "high": c + 5, "low": c - 5,
                       "close": c}, index=idx)
    lab = L.build_labels(df, np.full(100, 10.0), horizon=24)
    assert lab["y_up"].notna().any()


def test_lookahead_evil_tz_and_dressed_stamps():
    class EvilTz(dt.tzinfo):
        def __init__(self):
            self.n = 0

        def utcoffset(self, d):
            self.n += 1
            return dt.timedelta(hours=14 if self.n % 2 else -14)

        def tzname(self, d):
            return "X"

        def dst(self, d):
            return dt.timedelta(0)

    with pytest.raises(ValueError):
        LA.check_cutoff(
            [dt.datetime(2026, 1, 2, tzinfo=EvilTz())],
            "2026-01-01T12:00:00+00:00", what="input")
    with pytest.raises(ValueError):
        LA.check_cutoff(
            ["2026-01-01T00:00:00.000001+00:00"],
            "2026-01-01T00:00:00+00:00", what="input")
    with pytest.raises(ValueError):
        LA.check_cutoff(
            ["2026-03-08 02:30:00 America/New_York"],
            "2026-03-08T06:00:00+00:00", what="input")
    LA.check_cutoff(
        [dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)],
        "2026-01-01T12:00:00+00:00", what="input")


def test_composed_honest_multitf_outlook_disagreement_stated():
    blk = _blk({"24": {"up": 95, "dn": 5,
                       "session_high": 4100},
                "72": {"up": 5, "dn": 95}},
               model_version="session_opening_breakout")
    assert blk["horizons"]["24"]["direction"] == "UP"
    card = O.render_card(close=4000.0, bar_time="2026-01-01",
                         outlook=blk,
                         ranks={"24": {"up": 95, "dn": 5},
                                "72": {"up": 5, "dn": 95}})
    assert _SEC not in card
    blk2 = _blk({"24": {"up": 95, "dn": 5, "qbja": 99},
                 "72": {"up": 95, "dn": 5}})
    assert blk2["horizons"]["24"]["direction"] is None
    card2 = O.render_card(close=4000.0, bar_time="2026-01-01",
                          outlook=blk2,
                          ranks={"24": {"up": 95, "dn": 5}})
    assert "UP \u2192" not in card2
