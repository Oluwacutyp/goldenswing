"""Forecast slice C lane audit: corrupt/absent, never fabricated.

_apply_trained field/prob/interval/graduation validation,
score_last_row timestamp/columns/NaN/stale, build_mtf stale
tolerance + duplicate index, forward_outcomes negative-excursion
clip + pool reason, probabilities impossible returns,
atr/disagreement bounds, data_cutoff enforcement, api and
trading bool/string coercion, threshold-0 tie, overflow.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast.api import MultiHorizonScorer, rank_series
from goldenswing.forecast.mtf import build_mtf_frame, score_last_row
from goldenswing.forecast.outlook import (
    TRAINED_METHOD,
    _apply_trained,
    _probabilities,
    build_outlook,
    forward_outcomes,
    horizon_outlook,
)
from goldenswing.forecast.trading import standalone_alerts

CLOSE = 4000.0


def _frame(n=240, start="2026-01-01", freq="h", base=4000.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    close = base + np.cumsum(np.sin(np.arange(n) / 9.0) * 3)
    return pd.DataFrame(
        {"open": close, "high": close + 4.0, "low": close - 4.0,
         "close": close}, index=idx)


def _samples(n=40, ret=0.8, **kw):
    out = []
    for i in range(n):
        s = {"horizon": 24, "up": 85.0, "dn": 10.0,
             "ret_pct": ret + (0.1 if i % 2 else -0.1),
             "run_up": 60.0, "run_dn": 25.0, "y_up": 1, "y_dn": 0}
        s.update(kw)
        out.append(s)
    return out


def _valid_fields():
    return {
        "direction": "UP", "point_price": 4040.0,
        "interval": {"low": 3980.0, "high": 4100.0, "coverage": 0.8},
        "expected_move_usd": 40.0, "expected_move_pct": 1.0,
        "fav_excursion_usd": 60.0, "adv_excursion_usd": 25.0,
        "probabilities": {"state": "calibrated", "n": 80, "up": 0.6,
                          "dn": 0.25, "neutral": 0.15,
                          "large_up": 0.3, "large_dn": None,
                          "basis": "x"},
        "method": TRAINED_METHOD, "n": 500, "deadband_pct": 0.1,
        "barriers": None, "scenario": None, "invalidation": None,
        "unavailable_reason": None}


def _f1_out():
    return horizon_outlook(
        horizon=24, up_rank=85.0, dn_rank=10.0, close=CLOSE, atr=8.0,
        samples=_samples(), h1=None, disagreement=0.2)


# ── _apply_trained ──────────────────────────────────────────────

def test_apply_trained_valid_fields_substitute():
    out = _f1_out()
    _apply_trained(out, {"graduated": True, "fields": _valid_fields(),
                         "meta": {"version": "v"}})
    assert out["method"] == TRAINED_METHOD
    assert out["point_price"] == 4040.0
    assert out["disagreement"] == 0.2
    assert out["trained"]["graduated"] is True


@pytest.mark.parametrize("mutate", [
    lambda f: f.update(point_price=-5.0),
    lambda f: f.update(point_price="4040"),
    lambda f: f.update(point_price=True),
    lambda f: f.update(point_price=float("nan")),
    lambda f: f.update(direction="SIDEWAYS"),
    lambda f: f.update(direction="DOWN"),          # vs +1% move
    lambda f: f.update(expected_move_pct=-150.0),
    lambda f: f.update(fav_excursion_usd=-1.0),
    lambda f: f.update(method="f1-empirical-v1"),
    lambda f: f.update(n=True),
    lambda f: f.update(deadband_pct=-0.1),
    lambda f: f.update(unavailable_reason="thin"),
    lambda f: f.update(interval={"low": 4100.0, "high": 3980.0,
                                 "coverage": 0.8}),
    lambda f: f.update(interval={"low": 3980.0, "high": 4100.0,
                                 "coverage": 1.5}),
    lambda f: f.update(interval={"low": -1.0, "high": 4100.0,
                                 "coverage": 0.8}),
    lambda f: f["probabilities"].update(up=1.4),
    lambda f: f["probabilities"].update(up=0.9, dn=0.9, neutral=0.9),
    lambda f: f["probabilities"].update(up="0.6"),
    lambda f: f["probabilities"].update(state="certain"),
    lambda f: f.update(evil_key=1),
    lambda f: f.pop("interval"),
])
def test_apply_trained_corrupt_fields_never_substitute(mutate):
    out = _f1_out()
    f1_point, f1_method = out["point_price"], out["method"]
    fields = _valid_fields()
    mutate(fields)
    _apply_trained(out, {"graduated": True, "fields": fields,
                         "meta": {"version": "v"}})
    assert out["point_price"] == f1_point
    assert out["method"] == f1_method
    assert out["trained"]["graduated"] is False
    assert "evil_key" not in out


def test_apply_trained_graduation_evidence_contradiction_blocks():
    out = _f1_out()
    _apply_trained(out, {
        "graduated": True, "fields": _valid_fields(),
        "graduation": {"n": 3, "ece": 0.5, "min_n": 60,
                       "max_ece": 0.10},
        "meta": {"version": "v"}})
    assert out["method"] != TRAINED_METHOD
    assert out["trained"]["graduated"] is False


def test_apply_trained_junk_meta_and_shadow():
    out = _f1_out()
    _apply_trained(out, {"graduated": False, "meta": ["junk"],
                         "shadow": {"state": "shadow", "up": 2.0,
                                    "dn": 0.0, "neutral": 0.0}})
    assert "trained_shadow" not in out
    out2 = _f1_out()
    _apply_trained(out2, {"graduated": "yes",
                          "fields": _valid_fields(), "meta": {}})
    assert out2["method"] != TRAINED_METHOD


# ── forward outcomes / pool / probabilities ─────────────────────

def test_forward_outcomes_excursions_clip_at_zero():
    idx = pd.date_range("2026-06-01", periods=4, freq="h")
    df = pd.DataFrame(
        {"open": [100.0, 90.0, 90.0, 90.0],
         "high": [101.0, 95.0, 96.0, 95.0],   # gap down: never above 100
         "low": [99.0, 88.0, 89.0, 88.0],
         "close": [100.0, 92.0, 93.0, 92.0]}, index=idx)
    out = forward_outcomes(df, 2)
    assert out["run_up"][0] == 0.0
    assert (out["run_up"] >= 0).all() and (out["run_dn"] >= 0).all()


def test_pool_reason_names_valid_count():
    bad = _samples(n=40, run_up=-5.0)   # every row invalid
    ho = horizon_outlook(horizon=24, up_rank=85.0, dn_rank=10.0,
                         close=CLOSE, atr=None, samples=bad, h1=None,
                         disagreement=None)
    assert ho["direction"] is None
    assert "0 valid" in ho["unavailable_reason"]


def test_probabilities_impossible_returns_absent():
    pool = _samples(n=25, ret=-150.0)   # below -100%: impossible
    probs = _probabilities(pool, 0.1, pool)
    assert probs["state"] == "uncalibrated"
    mixed = _samples(n=25) + _samples(n=25, ret=-150.0)
    probs2 = _probabilities(mixed, 0.1, mixed)
    assert probs2["state"] == "calibrated"
    assert probs2["n"] == 25            # impossible rows excluded


def test_probabilities_overflow_returns_absent():
    pool = _samples(n=25, ret=1e308)
    probs = _probabilities(pool, None, pool)
    assert probs["state"] == "uncalibrated"


# ── atr / disagreement bounds ───────────────────────────────────

@pytest.mark.parametrize("bad_dis", [-0.1, 1.5, 5.0, True, "0.2"])
def test_disagreement_bounds(bad_dis):
    ho = horizon_outlook(horizon=24, up_rank=85.0, dn_rank=10.0,
                         close=CLOSE, atr=None, samples=_samples(),
                         h1=None, disagreement=bad_dis)
    assert ho["disagreement"] is None


@pytest.mark.parametrize("bad_atr", [1e308, 1e9, CLOSE, True, "8"])
def test_atr_bounds_no_impossible_barriers(bad_atr):
    ho = horizon_outlook(horizon=24, up_rank=85.0, dn_rank=10.0,
                         close=CLOSE, atr=bad_atr, samples=_samples(),
                         h1=None, disagreement=None)
    if ho["barriers"] is not None:
        assert 0 < ho["barriers"]["adv"] < ho["barriers"]["fav"]
        assert np.isfinite(ho["barriers"]["fav"])
    assert ho["invalidation"] is None or ho["invalidation"] > 0


# ── data_cutoff enforced ────────────────────────────────────────

def test_data_cutoff_truncates_future_h1():
    h1 = _frame(n=240)
    cutoff = str(h1.index[100])
    # Poisoned future: a violent drift after the cutoff must not
    # move the unconditional distribution.
    poisoned = h1.copy()
    poisoned.iloc[101:] = poisoned.iloc[101:] * 3.0
    kw = {"ranks": {"12": {"up": 88.0, "dn": 5.0}}, "close": CLOSE,
          "atr": None, "samples": [], "data_cutoff": cutoff}
    clean = build_outlook(h1=h1, **kw)["horizons"]["12"]
    dirty = build_outlook(h1=poisoned, **kw)["horizons"]["12"]
    assert dirty["n"] == clean["n"]
    assert dirty["point_price"] == clean["point_price"]


def test_data_cutoff_excludes_unresolved_samples():
    samples = _samples(n=40, bar_time="2026-01-10 00:00:00")
    block = build_outlook(
        ranks={"24": {"up": 85.0, "dn": 10.0}}, close=CLOSE, atr=None,
        samples=samples, h1=None,
        data_cutoff="2026-01-10 12:00:00")   # resolves +24h: future
    ho = block["horizons"]["24"]
    assert ho["method"] != "band_conditional"
    assert ho["probabilities"]["state"] == "uncalibrated"


@pytest.mark.parametrize("bad_cutoff", ["not-a-time", True, 12345,
                                        "NaT"])
def test_data_cutoff_invalid_is_unavailable_not_ignored(bad_cutoff):
    block = build_outlook(
        ranks={"24": {"up": 85.0, "dn": 10.0}}, close=CLOSE, atr=None,
        samples=_samples(), h1=_frame(), data_cutoff=bad_cutoff)
    ho = block["horizons"]["24"]
    assert ho["direction"] is None
    assert "cutoff" in ho["unavailable_reason"]
    assert block["expiry"]["24"] is None


# ── build_mtf stale tolerance / dup index ───────────────────────

def test_build_mtf_duplicate_index_refused():
    h1 = _frame(n=200)
    dup = pd.concat([h1, h1.iloc[[-1]]]).sort_index()
    with pytest.raises(ValueError, match="duplicate"):
        build_mtf_frame({"H1": dup})


def test_build_mtf_stale_tf_does_not_fill_forever():
    h1 = _frame(n=24 * 120)
    d1 = _frame(n=80, freq="D")          # ends ~40 days before H1
    X = build_mtf_frame({"H1": h1, "D1": d1})
    # Rows long after the last D1 close carry no D1 read: dropped,
    # never scored on a 20-day-old daily bar.
    assert len(X) == 0 or X.index.max() <= d1.index.max() \
        + pd.Timedelta(days=5)


# ── score_last_row ──────────────────────────────────────────────

class _Model:
    classes_ = (0, 1)

    def predict_proba(self, X):
        return np.tile([0.3, 0.7], (len(X), 1))


def _bundle(features):
    entry = {"models": {"up": {"m": _Model()}, "dn": {"m": _Model()}}}
    q = {"up": list(np.linspace(0, 1, 101)),
         "dn": list(np.linspace(0, 1, 101))}
    return {"features": features, "horizons": {24: entry},
            "ref_quantiles": {24: q}}


def _scored():
    frames = {"H1": _frame(n=200)}
    X = build_mtf_frame(frames)
    return frames, X, _bundle(list(X.columns))


def test_score_last_row_happy_and_timestamp():
    frames, X, bundle = _scored()
    ranks, note = score_last_row(frames, bundle, X_row=X.iloc[[-1]])
    assert ranks is not None, note
    assert ranks.bar_time == X.index[-1]


def test_score_last_row_stale_row_refused():
    frames, X, bundle = _scored()
    ranks, note = score_last_row(frames, bundle, X_row=X.iloc[[0]])
    assert ranks is None and "stale" in note or "match" in note


def test_score_last_row_missing_or_nan_columns_refused():
    frames, X, bundle = _scored()
    row = X.iloc[[-1]].drop(columns=[X.columns[0]])
    ranks, _ = score_last_row(frames, bundle, X_row=row)
    assert ranks is None
    nan_row = X.iloc[[-1]].copy()
    nan_row.iloc[0, 0] = np.nan
    ranks, _ = score_last_row(frames, bundle, X_row=nan_row)
    assert ranks is None
    bool_row = X.iloc[[-1]].astype(object)
    bool_row.iloc[0, 0] = True
    ranks, _ = score_last_row(frames, bundle, X_row=bool_row)
    assert ranks is None


def test_score_last_row_as_of_stale_refused():
    frames, X, bundle = _scored()
    ranks, note = score_last_row(
        frames, bundle, X_row=X.iloc[[-1]],
        as_of=X.index[-1] + pd.Timedelta(days=30))
    assert ranks is None and "stale" in note


def test_score_last_row_junk_bundle_no_crash():
    frames, X, bundle = _scored()
    bundle["features"] = list(X.columns) + [X.columns[0]]  # dup
    ranks, _ = score_last_row(frames, bundle, X_row=X.iloc[[-1]])
    assert ranks is None
    bundle2 = _bundle(list(X.columns))
    bundle2["horizons"][24] = {"models": "junk"}
    ranks, _ = score_last_row(frames, bundle2, X_row=X.iloc[[-1]])
    assert ranks is None


# ── api bool/string coercion ────────────────────────────────────

def test_api_rank_series_bool_string_absent():
    out = rank_series(np.array([True, "0.9", 0.5, 0.1], dtype=object))
    assert np.isnan(out[0]) and np.isnan(out[1])
    assert np.isfinite(out[2]) and np.isfinite(out[3])


class _StatesModel:
    classes_ = (0, 1)

    def predict_proba(self, X):
        return np.tile([True, False], (len(X), 1))


def test_api_scorer_bool_proba_and_dup_features(monkeypatch):
    import goldenswing.forecast.features as feat
    monkeypatch.setattr(
        feat, "build_feature_frame",
        lambda states: pd.DataFrame({"a": [1.0, 2.0, 3.0]}))
    bundle = {"features": ["a", "a"],
              "models": {"up": {"m": _Model()}, "dn": {"m": _Model()}}}
    with pytest.raises(ValueError):
        MultiHorizonScorer(bundle, states=[])
    bundle = {"features": ["a"],
              "models": {"up": {"m": _StatesModel()},
                         "dn": {"m": _StatesModel()}}}
    scorer = MultiHorizonScorer(bundle, states=[])
    assert np.isnan(scorer.table().scores[72].prob_up).all()


# ── trading bool/string/threshold0 tie/overflow ─────────────────

def _trade_frames(probs, atr=None, close=None):
    n = len(probs)
    df = pd.DataFrame(
        {"close": close if close is not None else [4000.0] * n},
        index=pd.date_range("2026-01-01", periods=n, freq="h"))
    return df, probs, (atr if atr is not None else np.full(n, 8.0))


def test_trading_threshold_zero_tie_no_alert():
    probs = pd.DataFrame({"ens_up": [0.0], "ens_dn": [0.0]}, index=[0])
    df, probs, atr = _trade_frames(probs)
    assert standalone_alerts(df, probs, atr, 0.0) == []
    tie = pd.DataFrame({"ens_up": [0.7], "ens_dn": [0.7]}, index=[0])
    df, tie, atr = _trade_frames(tie)
    assert standalone_alerts(df, tie, atr, 0.5) == []


def test_trading_bool_string_probs_absent():
    probs = pd.DataFrame({"ens_up": [True], "ens_dn": [0.1]}, index=[0])
    df, probs, atr = _trade_frames(probs)
    assert standalone_alerts(df, probs, atr, 0.5) == []
    probs = pd.DataFrame({"ens_up": ["0.9"], "ens_dn": [0.1]}, index=[0])
    df, probs, atr = _trade_frames(probs)
    assert standalone_alerts(df, probs, atr, 0.5) == []


def test_trading_overflow_geometry_no_alert():
    probs = pd.DataFrame({"ens_up": [0.9], "ens_dn": [0.1]}, index=[0])
    df, probs, atr = _trade_frames(probs, atr=np.array([1e308]))
    assert standalone_alerts(df, probs, atr, 0.5) == []
    df, probs, atr = _trade_frames(
        probs, atr=np.array([8.0]), close=[1e308])
    sigs = standalone_alerts(df, probs, atr, 0.5, fav_mult=1e308)
    assert sigs == []
    # ATR wider than price: invalidation below zero is impossible.
    df, probs, atr = _trade_frames(probs, atr=np.array([9000.0]))
    assert standalone_alerts(df, probs, atr, 0.5) == []
