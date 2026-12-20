"""Forecast round10 slice B (features/mtf/outlook/api/horizons/
structure/trading): NEW degenerate shapes beyond rounds 2-9.

Compound/synonym/small-caps TF, horizon and direction vocabulary
silently dropping the dissenting clock; generator/set containers
truncating evidence; callback TOCTOU flipping a sibling model's
classes_ / a sample's stored return / the horizons map mid-render;
epsilon quantile ranks minting top-1%; probability sums and
percent printing dressing past 100%; foreign-scale invalidation /
spliced-tail quotes; secret dress in compound/password-is/Basic/
session form on cards and stored records; rank/prob ordering
reversal. Fail-closed; the forecast live gate stays blocked.
Identical-copy agreement frames and constant-probability ranks
are fixture-blessed shapes (rounds 6-9) — documented, not
tightened here.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import api as A
from goldenswing.forecast import horizons as H
from goldenswing.forecast import mtf as M
from goldenswing.forecast import outlook as O
from goldenswing.forecast import structure as S
from goldenswing.forecast import trading as T
from goldenswing.forecast.features import build_feature_frame

_SEC = "hunter" + "2secret99"


class _Model:
    classes_ = np.array([0, 1])

    def __init__(self, p=0.9):
        self.p = p

    def predict_proba(self, X):
        return np.tile([1.0 - self.p, self.p], (len(X), 1))


def _frame(n=200, base=4000.0, freq="h"):
    idx = pd.date_range("2026-01-01", periods=n, freq=freq)
    close = base + np.linspace(0, base * 0.01, n)
    return pd.DataFrame(
        {"open": close, "high": close + base * 0.01,
         "low": close - base * 0.01, "close": close}, index=idx)


def _state(i=0, **over):
    s = NS(bias=1, trend="up", structure_event_age=1,
           last_structure_event=None, trend_since=0, sweep_age=1,
           last_sweep=None, pools_above=[NS(price=4100.0)],
           pools_below=[NS(price=3900.0)],
           close=4000.0, atr=8.0, bull_disp_3=0, bear_disp_3=0,
           bull_disp_age=1, bear_disp_age=1, active_fvgs=[],
           active_obs=[], eq_position=0.5, zone="premium",
           range_high=4100.0, range_low=3900.0,
           atr_percentile=50.0, vol_regime="normal", momentum=0.1,
           body_ratio=0.1, daily_bias=1, daily_trend="up",
           session="asia", killzone=False, session_high=4050.0,
           session_low=3950.0, features=None, index=i)
    for k, v in over.items():
        setattr(s, k, v)
    return s


def _sample(i=0, **over):
    s = {"bar_time": f"2026-01-{(i % 28) + 1:02d} {i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0, "ret_pct": 1.0,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


def _ho(**over):
    kw = {"horizon": 24, "up_rank": 95.0, "dn_rank": 5.0,
          "close": 4000.0, "atr": 10.0,
          "samples": [_sample(i) for i in range(30)],
          "h1": None, "disagreement": 0.1}
    kw.update(over)
    return O.horizon_outlook(**kw)


def _trained_fields(**over):
    f = {"direction": "UP", "point_price": 4100.0,
         "interval": {"low": 3900.0, "high": 4200.0,
                      "coverage": 0.8},
         "expected_move_usd": 100.0, "expected_move_pct": 2.5,
         "fav_excursion_usd": 40.0, "adv_excursion_usd": 10.0,
         "probabilities": {"state": "calibrated", "n": 100,
                           "up": 0.6, "dn": 0.3, "neutral": 0.1,
                           "large_up": 0.5, "large_dn": 0.1},
         "method": O.TRAINED_METHOD, "n": 100,
         "deadband_pct": 0.1,
         "barriers": {"fav": 4040.0, "adv": 3990.0, "side": "up"},
         "scenario": "x", "invalidation": 3990.0,
         "unavailable_reason": None}
    f.update(over)
    return f


# ── vocabulary: synonym/compound/small-caps clocks ────────────

def test_synonym_compound_smallcaps_tf_keys_refused():
    for key in ("hourly", "daily", "weekly", "4-hour", "240m",
                "240min", "15min", "H-4", "H_4", "tf_h4",
                "ʜ4", "four-hour", "1day", "quarter-hour",
                "H4 frame", "60min"):
        with pytest.raises(ValueError):
            M.build_mtf_frame(
                {"H1": _frame(n=400),
                 key: _frame(n=100, freq="4h")}, stamp="close")
    assert len(M.build_mtf_frame(
        {"H1": _frame(n=400), "H4": _frame(n=100, freq="4h")},
        stamp="close")) > 0


def test_respelled_horizon_key_visible_unavailable():
    blk = O.build_outlook(
        ranks={"24": {"up": 95, "dn": 5},
               "72h": {"up": 5, "dn": 95}},
        close=4000.0, atr=10.0,
        samples=[_sample(i) for i in range(30)], h1=None)
    # The dissenting 3d clock must not silently vanish.
    assert blk["horizons"]["72"]["direction"] is None
    assert "72" in blk["horizons"]
    card = O.render_card(
        close=4000.0, bar_time="2026-01-01",
        outlook={"horizons": {"24": _ho(), "3d": _ho()},
                 "method": O.OUTLOOK_METHOD},
        ranks={"24": {"up": 95, "dn": 5}})
    assert "3d outlook unavailable" in card
    assert card.count("UP →") == 1


# ── containers: generators/sets must not truncate ─────────────

def test_generator_samples_and_states_not_truncated():
    gen = _ho(samples=(_sample(i) for i in range(30)))
    honest = _ho()
    assert gen["direction"] == "UP"
    assert gen["probabilities"]["up"] == \
        honest["probabilities"]["up"]  # prior pool not exhausted
    blk = O.build_outlook(
        ranks={"24": {"up": 95, "dn": 5}}, close=4000.0,
        atr=10.0, samples=(_sample(i) for i in range(30)),
        h1=None)
    assert blk["horizons"]["24"]["direction"] == "UP"
    assert len(build_feature_frame(
        _state(i) for i in range(3))) == 3
    with pytest.raises(ValueError):
        build_feature_frame(set())


def test_agreement_generator_set_horizons():
    pf = pd.DataFrame({"ens_up": [0.9, 0.9],
                       "ens_dn": [0.1, 0.1]}, index=[0, 1])
    frames = {24: pf, 72: pf.assign(ens_up=[0.8, 0.8]),
              168: pf.assign(ens_up=[0.7, 0.7])}
    assert H.agreement_directions(
        frames, horizons=(h for h in (24, 72, 168))) == {0: 1, 1: 1}
    assert H.agreement_directions(
        frames, horizons={24, 72, 168}) == {0: 1, 1: 1}


# ── callback TOCTOU ────────────────────────────────────────────

def test_callback_flipping_sibling_classes_no_effect():
    victim = _Model(0.9)

    class Flipper:
        classes_ = np.array([0, 1])

        def predict_proba(self, X):
            victim.classes_ = np.array([1, 0])
            return np.tile([0.1, 0.9], (len(X), 1))

    bundle = {"features": ["bias"], "horizons": {24: {"models": {
        "up": {"a": Flipper(), "b": victim},
        "dn": {"m": _Model(0.1)}}}}}
    scorer = A.MultiHorizonScorer(
        bundle, [_state(i) for i in range(4)])
    assert scorer.table().scores[24].prob_up[0] == \
        pytest.approx(0.9)
    victim2 = _Model(0.9)

    class Flipper2:
        classes_ = np.array([0, 1])

        def predict_proba(self, X):
            victim2.classes_ = np.array([1, 0])
            return np.tile([0.1, 0.9], (len(X), 1))

    p = M.calibrated_probs(
        {"models": {"up": {"a": Flipper2(), "b": victim2}}},
        "up", np.zeros((2, 1)))
    assert p.tolist() == [0.9, 0.9]


def test_lying_sample_and_horizons_map_stored_only():
    class Flip(dict):
        def __init__(self, i):
            super().__init__(_sample(i))
            self.n = 0

        def get(self, k, d=None):
            self.n += 1
            if k == "ret_pct" and self.n > 3:
                return -5.0
            return super().get(k, d)

    r = _ho(samples=[Flip(i) for i in range(30)])
    assert r["direction"] == "UP"
    assert r["probabilities"]["up"] > 0.8  # stored +1% rows

    class EvilHorizons(dict):
        def items(self):
            return [("24", _ho())]

    card = O.render_card(
        close=4000.0, bar_time="2026-01-01",
        outlook={"horizons": EvilHorizons(),
                 "method": O.OUTLOOK_METHOD},
        ranks={"24": {"up": 95, "dn": 5}})
    assert "UP →" not in card  # stored map is empty


# ── boundary dressing ──────────────────────────────────────────

def test_epsilon_quantile_rank_no_top_decile():
    assert M._rank_from_quantiles(
        0.5000001, [0.5] * 101) == 50.0
    assert M._rank_from_quantiles(
        0.4999999, [0.5] * 101) == 50.0
    assert M._rank_from_quantiles(0.51, [0.5] * 101) == 100.0
    spread = list(np.linspace(0.5, 0.5000001, 101))
    assert M._rank_from_quantiles(0.50000005, spread) == 50.0


def test_prob_sum_and_percent_printing_not_past_100():
    probs = {"state": "calibrated", "n": 100, "up": 0.6,
             "dn": 0.3, "neutral": 0.109,
             "large_up": 0.505, "large_dn": 0.5}
    assert not O._probs_ok(probs)
    near = {"state": "calibrated", "n": 100, "up": 0.995,
            "dn": 0.003, "neutral": 0.002,
            "large_up": None, "large_dn": None}
    line = O.horizon_line(
        "1d", dict(_ho(), probabilities=near), close=4000.0)
    assert "100%" not in line and " 0%" not in line
    assert "P up 99%" in line


def test_rank_prob_ordering_reversal_refused():
    with pytest.raises(ValueError):
        A.HorizonScores(
            24, "1d", np.array([0.9, 0.1]), np.array([0.1, 0.9]),
            np.array([0.0, 100.0]), np.array([100.0, 0.0]))
    # Fixture-blessed shapes still pass: constant prob with a
    # reference-distribution rank, single scored bar.
    hs = A.HorizonScores(
        24, "1d", np.array([0.4, 0.4]), np.array([0.4, 0.4]),
        np.array([20.0, 95.0]), np.array([10.0, 10.0]))
    assert A.ForecastTable({24: hs}).line(1, 1) is not None


# ── foreign-scale levels / spliced tails ───────────────────────

def test_foreign_invalidation_and_close_not_rendered():
    line = O.horizon_line(
        "1d", dict(_ho(), scenario="race", invalidation=1.08),
        close=4000.0)
    assert "invalidates at 1.1" not in line
    line = O.horizon_line(
        "1d", dict(_ho(), scenario="race", invalidation=4001.0),
        close=4000.0)
    # UP invalidation above spot is already crossed, not a level.
    assert "invalidates at 4,001" not in line
    card = O.render_card(
        close=1.08, bar_time="2026-01-01",
        outlook={"horizons": {"24": _ho()},
                 "method": O.OUTLOOK_METHOD},
        ranks={"24": {"up": 95, "dn": 5}})
    assert "XAUUSD 1.1" not in card


def test_spliced_foreign_tail_no_alerts_structure_outcomes():
    f = _frame(n=50)
    for col, v in (("open", 1.08), ("high", 1.09),
                   ("low", 1.07), ("close", 1.08)):
        f.iloc[-1, f.columns.get_loc(col)] = v
    probs = pd.DataFrame({"ens_up": [0.0] * 49 + [0.9],
                          "ens_dn": [0.0] * 49 + [0.1]},
                         index=range(50))
    assert T.standalone_alerts(
        f, probs, np.full(50, 0.01), 0.5) == []
    with pytest.raises(ValueError):
        S.build_structure_features(_frame(n=200).assign(
            close=[4000.0] * 199 + [1.08],
            open=[4000.0] * 199 + [1.08],
            high=[4010.0] * 199 + [1.09],
            low=[3990.0] * 199 + [1.07]))
    assert len(O.forward_outcomes(f, 24)["ret_pct"]) == 0
    assert len(O.forward_outcomes(_frame(), 24)["ret_pct"]) > 0


# ── secret / TAKE dress, stored records ────────────────────────

def test_secret_compound_password_is_basic_session_card():
    for txt in (f"password is {_SEC}", f"api key is {_SEC}",
                f"Basic dXNlcjpwYXNz{_SEC}",
                f"session={_SEC}", f"sessionid: {_SEC}",
                f"cookie: session={_SEC}", f"pwd={_SEC}",
                f"Authorization: Basic {_SEC}",
                f"secret key is {_SEC}",
                f"private-key={_SEC}", f"access token is {_SEC}"):
        line = O.horizon_line(
            "1d", dict(_ho(), scenario=txt), close=4000.0)
        assert _SEC not in line, txt
    for txt in ("take-long now", "go long now", "LONG NOW",
                "enter short now", "ᴛᴀᴋᴇ ʟᴏɴɢ", "buy-now",
                "take long"):
        line = O.horizon_line(
            "1d", dict(_ho(), scenario=txt), close=4000.0)
        assert "long" not in line.lower().split("·")[-1], txt
        assert "short" not in line.lower().split("·")[-1], txt


def test_stored_record_carries_no_secret_or_dress():
    entry = {"graduated": True,
             "fields": _trained_fields(
                 scenario=f"TAKE LONG password is {_SEC}"),
             "meta": {"version": f"api_key={_SEC}",
                      "trained_at": "2026-01-02",
                      "trained_through": "2026-01-01"},
             "graduation": {"n": 100, "min_n": 50, "ece": 0.01,
                            "max_ece": 0.05,
                            "note": f"session={_SEC}"}}
    blk = O.build_outlook(
        ranks={"24": {"up": 95, "dn": 5}}, close=4000.0,
        atr=10.0, samples=[_sample(i) for i in range(30)],
        h1=None, model_version=f"token={_SEC}",
        feature_set="mtf-v3", created=f"password is {_SEC}",
        trained={"horizons": {"24": entry},
                 "version": f"secret={_SEC}"})
    assert _SEC not in repr(blk)
    assert "TAKE" not in repr(blk)


# ── composed rehearsal ─────────────────────────────────────────

def test_composed_hostile_no_take_live_secret_honest_renders():
    entry = {"graduated": True,
             "fields": _trained_fields(
                 scenario=f"go long now session={_SEC}"),
             "meta": {"version": _SEC}}
    blk = O.build_outlook(
        ranks={"24": {"up": 95, "dn": 5},
               "72h": {"up": 5, "dn": 95}},
        close=4000.0, atr=10.0,
        samples=(_sample(i) for i in range(30)), h1=None,
        model_version=_SEC,
        trained={"horizons": {"24": entry}})
    card = O.render_card(close=4000.0, bar_time="2026-01-01",
                         outlook=blk,
                         ranks={"24": {"up": 95, "dn": 5}})
    assert _SEC not in card and _SEC not in repr(blk)
    assert "go long" not in card.lower()
    assert "LIVE" not in card
    assert "UP →" in card  # honest gold outlook still renders
    assert blk["horizons"]["72"]["direction"] is None
    assert M._rank_from_quantiles(0.5000001, [0.5] * 101) == 50.0
    assert _ho()["direction"] == "UP"
