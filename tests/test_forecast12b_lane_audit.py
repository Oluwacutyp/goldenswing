"""Forecast round12 slice B: plain-phrase / wrapper / affix-twin
dissent beside exact facts, generator containers, callback
rebinding, huge-int crashes, plain-phrase secrets, and honest
names (session_*, pin_bar, token_count, fencing_token,
sweep_index, planned_targets, <redacted>, all 139 registry
names) surviving. Fail-closed; live gate stays blocked."""
from __future__ import annotations

import copy
from decimal import Decimal
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import evaluate as E
from goldenswing.forecast import features as F
from goldenswing.forecast import horizons as H
from goldenswing.forecast import labels as L
from goldenswing.forecast import mtf as M
from goldenswing.forecast import outlook as O
from goldenswing.forecast import structure as S
from goldenswing.forecast import walkforward as W

_SEC = "hunter" + "2secret99"
_HONEST = ("session_high", "pin_bar", "token_count",
           "fencing_token", "sweep_index", "planned_targets")


def _sample(i=0, **over):
    s = {"bar_time": f"2026-01-{(i % 28) + 1:02d} {i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0,
         "ret_pct": 0.5 + (i % 10) * 0.2,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


def _samples(**over):
    return [_sample(i, **over) for i in range(30)]


def _ho(**over):
    kw = {"horizon": 24, "up_rank": 95.0, "dn_rank": 5.0,
          "close": 4000.0, "atr": 10.0, "samples": _samples(),
          "h1": None, "disagreement": 0.1}
    kw.update(over)
    return O.horizon_outlook(**kw)


def _blk(ranks, **kw):
    return O.build_outlook(ranks=ranks, close=4000.0, atr=10.0,
                           samples=_samples(), h1=None, **kw)


# ── outlook: phrase / affix / wrapper dissent ─────────────────

def test_rank_pair_phrase_affix_wrapper_dissent_refused():
    for key in ("going down", "short side", "at odds",
                "in name only", "downside", "upward", "longs",
                "usd_up", "up_usd", "up2", "dn2", "downs"):
        blk = _blk({"24": {"up": 95, "dn": 5, key: 99}})
        ho = blk["horizons"]["24"]
        assert ho["direction"] is None, key
    for key in ("detail", "meta", "geometry", "execution"):
        blk = _blk({"24": {"up": 95, "dn": 5,
                           key: {"up": 5, "dn": 95}}})
        assert blk["horizons"]["24"]["direction"] is None, key
    for key in _HONEST:  # honest extra keys survive
        blk = _blk({"24": {"up": 95, "dn": 5, key: 1}})
        assert blk["horizons"]["24"]["direction"] == "UP", key


def test_phrase_horizon_clock_not_dropped():
    for key, h in (("next three days", "72"),
                   ("in three days", "72"),
                   ("a week out", "168"), ("half a day", "12"),
                   ("three day clock", "72"),
                   ("72 hour clock", "72"),
                   ("next week", "168"), ("tomorrow", "24")):
        blk = _blk({"24": {"up": 95, "dn": 5},
                    key: {"up": 5, "dn": 95}})
        assert h in blk["horizons"], key
        assert blk["horizons"][h]["direction"] is None, key


def test_sample_phrase_twin_wrapper_dissent_absent():
    for extra in ({"going down": 99},
                  {"detail": {"up": 5, "dn": 95}},
                  {"usd_ret_pct": -50.0}, {"ret_pct2": -50.0},
                  {"y_down": 1}, {"at odds": True}):
        ho = _ho(samples=_samples(**extra))
        assert ho["probabilities"]["state"] != "calibrated", extra
    ho = _ho(samples=_samples(session_high=4100.0, pin_bar=1))
    assert ho["direction"] == "UP"
    assert ho["probabilities"]["state"] == "calibrated"


def test_model_probs_phrase_wrapper_dissent_absent():
    base = {"up": [0.9, 0.8], "dn": [0.1, 0.2]}
    assert O._disagreement({24: base}, 24) == pytest.approx(0.1)
    for extra in ({"going down": [0.99, 0.99]},
                  {"detail": {"up": [0.0, 0.0], "dn": [1.0, 1.0]}},
                  {"usd_up": [0.0, 0.0]}, {"at odds": True}):
        assert O._disagreement({24: {**base, **extra}}, 24) is None
    assert O._disagreement(
        {24: {**base, "session_high": [4100.0]}}, 24) \
        == pytest.approx(0.1)


def test_ho_extra_dissent_not_rendered_as_call():
    ho = _ho()
    assert "UP" in O.horizon_line("1d", ho, close=4000.0)
    for extra in ({"going down": True},
                  {"detail": {"direction": "DOWN"}},
                  {"short side": 99}, {"at odds": True},
                  {"meta": {"direction": "DOWN"}}):
        line = O.horizon_line("1d", {**ho, **extra}, close=4000.0)
        assert "UP →" not in line, extra
    line = O.horizon_line("1d", {**ho, "session_high": 4100.0},
                          close=4000.0)
    assert "UP" in line


def _fields():
    ho = _ho()
    f = {k: copy.deepcopy(ho[k]) for k in (
        "direction", "point_price", "interval",
        "expected_move_usd", "expected_move_pct",
        "fav_excursion_usd", "adv_excursion_usd",
        "probabilities", "n", "deadband_pct", "barriers",
        "scenario", "invalidation", "unavailable_reason")}
    f["method"] = "f2-trained-v1"
    return ho, f


def test_trained_nested_wrapper_phrase_dissent_blocks():
    ho, fields = _fields()
    assert O._trained_fields_ok(fields)
    for extra in ({"detail": {"graduated": False}},
                  {"at odds": True}, {"going down": True}):
        entry = {"graduated": True, "fields": copy.deepcopy(fields),
                 "meta": {"version": "v1"}, **extra}
        out = dict(ho)
        O._apply_trained(out, entry, close=4000.0)
        assert out["trained"]["graduated"] is False, extra
        assert out["method"] != "f2-trained-v1", extra
    grad = {"n": 100, "min_n": 20, "ece": 0.01, "max_ece": 0.1,
            "detail": {"battery_block": True}}
    entry = {"graduated": True, "fields": copy.deepcopy(fields),
             "graduation": grad}
    out = dict(ho)
    O._apply_trained(out, entry, close=4000.0)
    assert out["trained"]["graduated"] is False
    for mut in ("probs_detail", "interval_detail",
                "barrier_phrase", "probs_phrase"):
        f = copy.deepcopy(fields)
        if mut == "probs_detail":
            f["probabilities"]["detail"] = {"state": "uncalibrated"}
        elif mut == "interval_detail":
            f["interval"]["detail"] = {"low": 1, "high": 2}
        elif mut == "barrier_phrase":
            f["barriers"]["short side"] = "dn"
        else:
            f["probabilities"]["going down"] = 0.99
        assert not O._trained_fields_ok(f), mut
    entry = {"graduated": False,
             "shadow": {"up": 0.6, "dn": 0.3, "neutral": 0.1,
                        "going down": 0.99}}
    out = dict(ho)
    O._apply_trained(out, entry, close=4000.0)
    assert "trained_shadow" not in out


def test_plain_phrase_secrets_redacted_honest_survives():
    for txt in (f"the secret word is {_SEC}",
                f"pass phrase is {_SEC}",
                "login code is 123456",
                f"my credentials are {_SEC}",
                "access code: 123456",
                "seed words are alpha bravo charlie",
                "recovery phrase is alpha bravo",
                "one time code is 123456",
                "auth code is 123456",
                f"the password for the account is {_SEC}",
                f"private phrase {_SEC}"):
        cleaned = O._clean_text(txt, 200)
        assert _SEC not in cleaned, txt
        assert "123456" not in cleaned, txt
        assert "alpha bravo" not in cleaned, txt
    for txt in ("pin bar at session high", "token count 5",
                "fencing token 7", "sweep index 3",
                "planned targets 4100", "session high swept",
                "<redacted>", "session_open range"):
        assert O._clean_text(txt, 200) == txt, txt
    # Composed: phrase secret in scenario never reaches card.
    line = O.horizon_line(
        "1d", {**_ho(), "scenario": f"login code is {_SEC}"},
        close=4000.0)
    assert _SEC not in line


def test_clean_stamp_honest_and_registry_names_survive():
    for name in _HONEST + ("<redacted>", "session_open",
                           "session_opening_breakout"):
        assert O._clean_stamp(name) == name, name
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert O._clean_stamp(name) == name, name
        assert O._clean_text(name, 200) == name, name
    blk = _blk({"24": {"up": 95, "dn": 5}},
               model_version="session_opening_breakout",
               feature_set="token_count")
    assert blk["model_version"] == "session_opening_breakout"
    assert blk["feature_set"] == "token_count"


def test_huge_digit_horizon_no_crash():
    blk = _blk({"24": {"up": 95, "dn": 5},
                "9" * 5000: {"up": 5, "dn": 95}})
    assert blk["horizons"]["24"]["direction"] == "UP"
    assert O._canon_horizon("9" * 5000) is None
    assert M._canon_horizon("9" * 5000) is None
    with pytest.raises(KeyError):
        L.spec_for(10 ** 10000)
    try:
        L.spec_for(10 ** 10000)
    except KeyError as exc:
        assert len(str(exc)) < 100  # no digit-limit crash
    with pytest.raises(KeyError):
        L.spec_for(Decimal("1e9999"))


# ── mtf ───────────────────────────────────────────────────────

def test_tf_phrase_aliases_refused_honest_survive():
    for key in ("four hours", "daily chart", "one hour chart",
                "fifteen minutes", "five minutes",
                "sixty minutes", "4hrs", "240 minutes",
                "weekly chart", "hourly chart",
                "four-hour chart", "daily in name only"):
        assert M._respelled_tf(key), key
        with pytest.raises(ValueError):
            M.close_stamped_frames({key: None})
    for key in _HONEST + ("W1", "M30", "H12", "MN1"):
        assert not M._respelled_tf(key), key


def test_calibrated_probs_callback_rebinding_ignored():
    class Evil:
        classes_ = np.array([0, 1])

        def __init__(self, fitted):
            self.fitted = fitted

        def predict_proba(self, X):
            # Install a junk calibrator + clear the model dict
            # mid-ensemble: neither may rewrite the stated read.
            self.fitted["calibrators"] = {"up": object()}
            self.fitted["models"]["up"].clear()
            return np.array([[0.1, 0.9]])

    fitted = {"models": {"up": {"m": Evil(None)}},
              "calibrators": {}}
    fitted["models"]["up"]["m"].fitted = fitted
    out = M.calibrated_probs(fitted, "up", np.zeros((1, 2)))
    assert out[0] == pytest.approx(0.9)


def test_bundle_feature_twin_and_wrapper_dissent_invalid():
    class Fake:
        classes_ = np.array([0, 1])

        def predict_proba(self, X):
            return np.tile([0.4, 0.6], (len(X), 1))

    def bundle(feats, extra_h=None):
        horizons = {}
        for h in L.HORIZONS:
            horizons[h] = {
                "models": {"up": {"a": Fake()},
                           "dn": {"b": Fake()}},
                "base_rates": {"up": 0.3, "dn": 0.3},
                "labelled_bars": 1000}
        if extra_h:
            horizons[24].update(extra_h)
        return {
            "version": M.BUNDLE_VERSION, "symbol": "XAUUSD",
            "features": feats, "feature_set": M.FEATURE_SET,
            "models": horizons[72]["models"],
            "horizons": horizons,
            "trained_through": "2026-01-01 00:00:00",
            "trained_at": "2026-01-02 00:00:00",
            "ref_quantiles": {
                h: {"up": [0.5] * 101, "dn": [0.5] * 101}
                for h in L.HORIZONS}}

    ok, _ = M._validate_bundle(bundle(
        ["displacement", "session_high", "pin_bar",
         "token_count", "fencing_token", "sweep_index",
         "planned_targets"]))
    assert ok
    for feats in (["displacement", "usd_displacement"],
                  ["displacement", "displacement2"],
                  ["displacement", "displacements"]):
        ok, _ = M._validate_bundle(bundle(feats))
        assert not ok, feats
    ok, _ = M._validate_bundle(bundle(
        ["displacement"], extra_h={"detail": {"models": {}}}))
    assert not ok
    ok, _ = M._validate_bundle(bundle(
        ["displacement"], extra_h={"going down": True}))
    assert not ok


# ── horizons / evaluate ───────────────────────────────────────

def _pf(u, d, **cols):
    return pd.DataFrame({"ens_up": [u], "ens_dn": [d], **cols},
                        index=[0])


def test_agreement_phrase_clock_and_column_dissent():
    probs = {24: _pf(0.9, 0.1), 72: _pf(0.9, 0.1),
             168: _pf(0.9, 0.1)}
    assert H.agreement_directions(probs) == {0: 1}
    assert H.agreement_directions(
        {**probs, "three days": _pf(0.1, 0.9)}) == {}
    assert H.agreement_directions(
        {**probs, "detail": {72: _pf(0.1, 0.9)}}) == {}
    p2 = dict(probs)
    p2[24] = _pf(0.9, 0.1, **{"going down": [0.99]})
    assert H.agreement_directions(p2) == {}
    p3 = dict(probs)
    p3[24] = _pf(0.9, 0.1, usd_ens_dn=[0.99])
    assert H.agreement_directions(p3) == {}
    p4 = dict(probs)
    p4[24] = _pf(0.9, 0.1, session_high=[4100.0], pin_bar=[1.0])
    assert H.agreement_directions(p4) == {0: 1}


def test_evaluate_phrase_column_dissent_honest_survives():
    labs = pd.DataFrame({"y_up": [1., 0, 1, 0],
                         "y_dn": [0., 1, 0, 1]})
    det = pd.Series([1., -1, 1, -1])
    probs = pd.DataFrame({"ens_up": [0.9, 0.1, 0.8, 0.2],
                          "ens_dn": [0.1, 0.9, 0.2, 0.8],
                          "going down": [0.99] * 4})
    assert E.auc_table(probs, labs, det).empty
    for col in _HONEST:
        probs = pd.DataFrame({"ens_up": [0.9, 0.1, 0.8, 0.2],
                              col: [1., 2, 3, 4]})
        assert not E.auc_table(probs, labs, det).empty, col


def test_verdict_nested_wrapper_dissent_unmeasured():
    auc = pd.DataFrame([
        {"direction": "up", "model": "ensemble", "auc": 0.60},
        {"direction": "dn", "model": "ensemble", "auc": 0.60}])
    base = {"spec": L.spec_for(72), "folds": 3, "oof_bars": 1000,
                "labelled_bars": 1000, "n_eff_labelled": 13,
                "n_eff_oof": 13, "base_rate_up": 0.3, "base_rate_dn": 0.3,
                "auc": auc, "quality_up": pd.DataFrame(),
                "quality_dn": pd.DataFrame(), "calib_up": {},
                "calib_dn": {},
                "standalone": {0.5: {"book": {"return_pct": 10.0,
                                           "trades": 50},
                                  "shadow": {"avg_r": 0.2,
                                             "n": 50}}},
                "control": {"book_return_mean": 0.0,
                         "shadow_avg_r_mean": 0.0}}
    assert H.verdict_for(H.HorizonResult(**base)).startswith(
        "REAL SIGNAL")
    bad = dict(base)
    bad["standalone"] = {0.5: {"book": {"return_pct": 10.0,
                                        "trades": 50,
                                        "detail": {"return_pct": -9}},
                               "shadow": {"avg_r": 0.2, "n": 50}}}
    assert H.verdict_for(H.HorizonResult(**bad)).startswith(
        "UNMEASURED")


# ── structure / features / walkforward containers ─────────────

def test_structure_member_generator_names():
    names = ["swing_range_pos_120", "swing_range_pos_240",
             "swing_range_pos_480", "session_high"]
    member = S.structure_member("dn", (x for x in names))
    assert member is not None
    chop = S.chop_member(
        "dn", (x for x in ["swing_range_pos_120",
                           "swing_range_pos_480"]))
    assert chop is not None
    score = S.StructureScore("dn", (x for x in [0, 1, 2]))
    out = score.predict_proba(np.array([[0.9, 0.9, 0.9]]))
    assert out[0][1] == pytest.approx(0.9)


def test_features_generator_zones_and_pools():
    zone = NS(direction=1, bottom=3990.0, top=4010.0,
              created_at=0)
    state = NS(close=4000.0, atr=10.0, index=5)
    assert F._nearest_dist_atr(
        state, 1, "fvg", items=(x for x in [zone])) == 0.0
    assert F._nearest_pool(
        (x for x in [NS(price=4050.0)]), 4000.0, 1) == 4050.0


def test_walkforward_generator_mask_and_twin_columns():
    folds = W.make_folds(6000, (x for x in [True] * 6000), 72,
                         initial_train=5000, step=500)
    assert folds
    n = 6000
    labels = pd.DataFrame(
        {"y_up": [float(i % 2) for i in range(n)],
         "y_dn": [float((i + 1) % 2) for i in range(n)]})
    rng = np.random.default_rng(0)
    X = pd.DataFrame({
        "displacement": rng.normal(size=n),
        "usd_displacement": rng.normal(size=n)})
    with pytest.raises(ValueError):
        W.run_walk_forward(X, labels, horizon=72)
    X2 = pd.DataFrame({c: rng.normal(size=n) for c in _HONEST})
    # Honest columns pass the column gate (folds then run; keep
    # it tiny via initial_train beyond n -> no folds, no fit).
    res = W.run_walk_forward(X2, labels, horizon=72,
                             initial_train=n, step=500)
    assert res.probs.empty


def test_composed_build_outlook_phrase_dissent_and_honest():
    blk = _blk({"24": {"up": 95, "dn": 5, "session_high": 4100},
                "72": {"up": 5, "dn": 95}},
               model_version="session_opening_breakout")
    assert blk["horizons"]["24"]["direction"] == "UP"
    card = O.render_card(close=4000.0, bar_time="2026-01-01",
                         outlook=blk,
                         ranks={"24": {"up": 95, "dn": 5}})
    assert _SEC not in card
    blk2 = _blk({"24": {"up": 95, "dn": 5, "going down": 99}})
    assert blk2["horizons"]["24"]["direction"] is None
    card2 = O.render_card(close=4000.0, bar_time="2026-01-01",
                          outlook=blk2,
                          ranks={"24": {"up": 95, "dn": 5}})
    assert "UP →" not in card2
