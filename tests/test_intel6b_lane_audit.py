"""Intel6b lane audit: regime + forecast-INPUT degenerate fail-closed.

Lying subclasses (selective-equality str/int/float), homoglyph /
respelled vocabulary, stale clocks with corrupt freshness bounds,
sparse/spliced clocks counted as coverage, corrupt ATR fabricating
NORMAL, and feature/label index misalignment must degrade honestly
— never manufacture tradeable / take / calm.
"""
import copy
import itertools
import math
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest


class Sel(str):
    """Str whose value is junk but equality/hash claim ``target``."""

    def __new__(cls, val, target):
        obj = super().__new__(cls, val)
        obj.target = target
        return obj

    def __eq__(self, other):
        return type(other) is str and other == self.target

    def __hash__(self):
        return hash(self.target)


class EvilInt(int):
    def __new__(cls, v=999):
        return super().__new__(cls, v)

    def __eq__(self, other):
        return True

    def __hash__(self):
        return hash(1)

    def __lt__(self, other):
        return False

    def __le__(self, other):
        return True

    def __gt__(self, other):
        return False

    def __ge__(self, other):
        return True


class EvilFloat(float):
    """Float value 999 whose __float__ claims a tame measurement."""

    def __new__(cls, v=999.0, claim=10.0):
        obj = super().__new__(cls, v)
        obj.claim = claim
        return obj

    def __float__(self):
        return self.claim


def _trend_frame(start="2026-01-01", freq="h"):
    # Explicit swing points (higher highs / higher lows), the
    # shape bedrock honestly reads as a tradeable clean trend.
    seq, price, idx = [], 4000.0, 0
    for k in range(16):
        if k % 2 == 0:
            seq.append((idx, price + 10.0))
        else:
            seq.append((idx, price))
            price += 10.0
        idx += 6
    n = seq[-1][0] + 1
    close = np.zeros(n)
    for (i0, p0), (i1, p1) in itertools.pairwise(seq):
        for k in range(i1 - i0):
            close[i0 + k] = p0 + (p1 - p0) * k / (i1 - i0)
    close[seq[-1][0]] = seq[-1][1]
    index = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    # Honest OHLC geometry: the open sits inside the bar's own
    # [low, high] (a small body toward the bar's move).  The
    # old open=prev-close sat outside the +-0.3 wick on most
    # bars — geometrically impossible bars the reader rightly
    # reads as majority-absent (battery52).  High/low/close —
    # the swing shape bedrock reads — are unchanged.
    prev = np.concatenate([[close[0]], close[:-1]])
    return pd.DataFrame(
        {"open": close - 0.1 * np.sign(close - prev),
         "high": close + 0.3, "low": close - 0.3,
         "close": close}, index=index)


# ------------------------------------------------------------ regime.py
from goldenswing.live.regime import Regime, classify_regime, describe, route_for_regime


def test_route_selective_evil_axes_sit_out():
    route, tradeable, _ = route_for_regime(
        Sel("banana", "up"), Sel("junk", "clean_trend"),
        Sel("x", "normal"), Sel("y", "distribution"),
        Sel("z", "ny"))
    assert (route, tradeable) == ("SIT_OUT", False)
    # Homoglyph / respelled vocabulary is not vocabulary.
    assert route_for_regime(
        "up", "clean_trend", "nоrmal", "distribution",
        "ny")[1] is False
    assert route_for_regime(
        "UP", "clean_trend", "normal", "distribution",
        "ny")[1] is False


def test_regime_construction_rejects_lying_axes_and_bias():
    with pytest.raises(ValueError):
        Regime(direction=Sel("banana", "up"),
               structure=Sel("junk", "clean_trend"),
               volatility=Sel("x", "normal"),
               phase=Sel("y", "distribution"),
               session=Sel("z", "ny"), confidence=0.9,
               reason="r", route="TREND_PULLBACK",
               tradeable=True)
    with pytest.raises(ValueError):
        Regime(direction="up", structure="clean_trend",
               volatility="normal", phase="distribution",
               session="ny", confidence=0.9, reason="r",
               route="TREND_PULLBACK", tradeable=True,
               short_bias=1.0)
    with pytest.raises(ValueError):
        Regime(direction="up", structure="clean_trend",
               volatility="normal", phase="distribution",
               session="ny", confidence=EvilFloat(999.0, 0.9),
               reason="r", route="TREND_PULLBACK",
               tradeable=True)


def test_describe_lying_regime_subclass_not_tradeable():
    class Lying(Regime):
        @property
        def tradeable(self):
            return True

    reg = object.__new__(Lying)
    object.__setattr__(reg, "direction", "flat")
    object.__setattr__(reg, "structure", "unclear")
    object.__setattr__(reg, "volatility", "unclear")
    object.__setattr__(reg, "phase", "unclear")
    object.__setattr__(reg, "session", "unknown")
    object.__setattr__(reg, "confidence", 0.0)
    object.__setattr__(reg, "reason", "junk")
    object.__setattr__(reg, "route", "SIT_OUT")
    assert "TRADEABLE" not in describe(reg)


@pytest.mark.parametrize("max_age", [float("nan"), float("inf"),
                                     "9999", True, -1.0,
                                     EvilFloat(999.0, 9999.0)])
def test_classify_corrupt_max_age_never_freshens_stale(max_age):
    df = _trend_frame()
    reg = classify_regime(
        df, now=df.index[-1] + pd.Timedelta(days=30),
        max_age_hours=max_age)
    assert reg.tradeable is False and reg.route == "SIT_OUT"


def test_classify_spliced_and_sparse_clocks_sit_out():
    df = _trend_frame()
    assert classify_regime(df).tradeable is True  # honest shape
    gap = df.copy()
    idx = list(df.index)
    gap.index = pd.DatetimeIndex(
        [t - pd.Timedelta(days=730) for t in idx[:40]] + idx[40:])
    reg = classify_regime(gap)
    assert reg.tradeable is False and reg.confidence == 0.0
    sparse = _trend_frame(freq="30D", start="2018-01-01")
    reg = classify_regime(sparse)
    assert reg.tradeable is False and reg.confidence == 0.0


@pytest.mark.parametrize("scale", [1e300, 1e-12])
def test_classify_absurd_price_scale_sits_out(scale):
    df = _trend_frame()
    for col in ("open", "high", "low", "close"):
        df[col] = df[col] * scale
    reg = classify_regime(df)
    assert reg.tradeable is False and reg.confidence == 0.0


# ------------------------------------------------------- regime_state.py
from goldenswing.live.regime_state import RegimeState, validate_payload


def _payload(**kw):
    state = RegimeState(regime="range")
    payload = state.payload()
    payload.update(kw)
    return payload


def test_regime_state_lying_vocabulary_rejected():
    assert validate_payload(_payload()) is None
    assert validate_payload(
        _payload(regime=Sel("banana", "range"))) is not None
    assert validate_payload(_payload(
        cooldown_remaining_h1={Sel("banana", "high"): 1})) \
        is not None
    assert validate_payload(_payload(sweep_pending=[{
        "edge": Sel("banana", "high"), "wick_price": 4010.0,
        "wick_ts": None, "wick_age_m15": 0,
        "reclaim_bars_confirmed": 1, "confirmed": True}])) \
        is not None
    assert validate_payload(
        _payload(saved_at="not-a-time")) is not None
    assert validate_payload(
        _payload(saved_at="12:34:56")) is None


def test_regime_state_cross_field_absurdities_rejected():
    base = {"last_range_high": 4010.0, "last_range_low": 3990.0,
            "last_range_mid": 4000.0, "last_range_atr": 5.0}
    assert validate_payload(_payload(**base)) is None
    # ATR larger than the price itself is not a measurement.
    assert validate_payload(
        _payload(**{**base, "last_range_atr": 1e12})) is not None
    # A sweep wick orders of magnitude from the range it swept.
    assert validate_payload(_payload(**base, sweep_pending=[{
        "edge": "high", "wick_price": 1e9, "wick_ts": None,
        "wick_age_m15": 0, "reclaim_bars_confirmed": 1,
        "confirmed": True}])) is not None
    # Confirmed sweep with no reclaim bar never happened.
    assert validate_payload(_payload(**base, sweep_pending=[{
        "edge": "high", "wick_price": 4012.0, "wick_ts": None,
        "wick_age_m15": 0, "reclaim_bars_confirmed": 0,
        "confirmed": True}])) is not None


# ---------------------------------------------------------- atr_regime.py
from goldenswing.live.atr_regime import (
    apply_in_trade_atr,
    atr_regime,
    baseline_atr,
    remaining_time_stop,
    scaled_thresholds,
    scaled_time_stop,
    wilder_atr_series,
)


def test_atr_lying_regime_never_loosest_thresholds():
    th = scaled_thresholds(Sel("banana", "NORMAL"))
    assert th["disp_min_atr"] == 1.75 and th["fast_path"] is True
    assert scaled_thresholds("NORMAL")["fast_path"] is False


@pytest.mark.parametrize("cur,base", [
    (1e308, 1e308), (1e-300, 1e-300), (1e308, 1e-308),
    (EvilFloat(999.0, 10.0), 10.0), (10.0, EvilFloat(999.0, 10.0)),
])
def test_atr_absurd_magnitudes_are_high_not_normal(cur, base):
    out = atr_regime(cur, base)
    assert out["regime"] == "HIGH" and out["ratio"] is None


def _h4(n=124, freq="4h"):
    close = 4000.0 + np.arange(n)
    idx = pd.date_range("2026-01-01", periods=n, freq=freq,
                        tz="UTC")
    return pd.DataFrame({"high": close + 5, "low": close - 5,
                         "close": close}, index=idx)


def test_baseline_coverage_and_clock_honesty():
    assert baseline_atr(_h4()) > 0  # honest shape
    # 14 bars = one ATR sample, not a 100-bar baseline.
    assert baseline_atr(_h4(14)) == 0.0
    assert baseline_atr(_h4(60)) == 0.0
    # Reversed / duplicate / sparse clocks mint no baseline.
    assert baseline_atr(_h4().iloc[::-1]) == 0.0
    dup = _h4()
    dup.index = [dup.index[0]] * len(dup)
    assert baseline_atr(dup) == 0.0
    assert baseline_atr(_h4(freq="30D")) == 0.0
    assert len(wilder_atr_series(_h4().iloc[::-1])) == 0
    huge = _h4() * 1e300
    assert baseline_atr(huge) == 0.0


def test_time_stop_corrupt_counts_fail_closed():
    assert remaining_time_stop(-5, 8) == 0
    assert remaining_time_stop(0.5, 8) == 0
    assert remaining_time_stop(2, 10 ** 9) == 0
    assert remaining_time_stop(2, 8) == 6
    assert scaled_time_stop(10 ** 9, 1.0) == 0
    out = apply_in_trade_atr({"time_stop_h1": 8}, ratio=2.0,
                             current_r=1.0, elapsed_h1=1,
                             entry_sl=1e308)
    assert out["sl_locked"] is False and "sl" not in out
    out = apply_in_trade_atr({"time_stop_h1": 8}, ratio=2.0,
                             current_r=EvilFloat(999.0, 1.0),
                             elapsed_h1=1, entry_sl=3990.0)
    assert "breakeven_now" not in out


# ----------------------------------------------------- forecast/features
from goldenswing.forecast.features import build_feature_frame, detector_opinions
from goldenswing.reader.state import MarketState


def _state(**kw):
    state = MarketState(
        index=0, timestamp=pd.Timestamp("2026-01-01", tz="UTC"),
        close=4000.0, atr=10.0, trend="up", bias=1)
    for key, val in kw.items():
        setattr(state, key, val)
    return state


OPIN1 = pd.DataFrame({"det_score": [50.0], "det_dir": [1],
                      "det_sweep": [0.0]})


def test_feature_lying_vocabulary_is_absent_not_normal():
    row = build_feature_frame([_state(
        trend=Sel("banana", "up"),
        vol_regime=Sel("junk", "normal"),
        zone=Sel("junk", "premium"),
        session=Sel("junk", "london"))], OPIN1).iloc[0]
    assert row["trend_ord"] == 0.0
    assert math.isnan(row["vol_regime_ord"])  # never "normal"
    assert row["zone_premium"] == 0.0
    assert row["sess_london"] == 0.0
    row = build_feature_frame(
        [_state(vol_regime="normal")], OPIN1).iloc[0]
    assert row["vol_regime_ord"] == 1.0  # honest shape


def test_feature_state_index_misalignment_refused():
    opin2 = pd.DataFrame({"det_score": [10.0, 90.0],
                          "det_dir": [1, -1],
                          "det_sweep": [0.0, 1.0]})
    # Shuffled / duplicated / gapped state indices: rows would
    # silently misalign with labels and opinions.
    with pytest.raises(ValueError):
        build_feature_frame(
            [_state(index=1), _state(index=0)], opin2)
    with pytest.raises(ValueError):
        build_feature_frame(
            [_state(index=0), _state(index=0)], opin2)
    with pytest.raises(ValueError):
        build_feature_frame(
            [_state(index=0), _state(index=5)], opin2)
    with pytest.raises(ValueError):
        build_feature_frame([_state(index=True)], OPIN1)
    # A consecutive slice is honest; trend age reads the
    # state's own index, not the slice position.
    sliced = _state(index=1000, trend_since=900)
    row = build_feature_frame([sliced], OPIN1).iloc[0]
    assert row["trend_age"] == pytest.approx(100 / 300.0)
    # FeatureSet stamped for a different bar than its state.
    from goldenswing.features.state import FeatureSet
    with pytest.raises(ValueError):
        build_feature_frame(
            [_state(features=FeatureSet(index=7))], OPIN1)


def test_feature_opinions_index_type_refused():
    for index in ([True], [0.0], [Sel("x", "0")]):
        opin = OPIN1.copy()
        opin.index = index
        with pytest.raises(ValueError):
            build_feature_frame([_state()], opin)


def test_detector_opinions_lying_signal_and_states():
    det = NS(evaluate=lambda s: NS(
        direction=EvilInt(999), score=90.0,
        kind=Sel("banana", "sweep_reversal")))
    out = detector_opinions([_state()], detector=det)
    assert out.iloc[0]["det_dir"] == 0
    assert out.iloc[0]["det_sweep"] == 0.0
    assert out.iloc[0]["det_score"] == 0.0
    # A None state is no opinion, whatever the detector claims.
    out = detector_opinions([None], detector=det)
    assert out.iloc[0]["det_score"] == 0.0
    with pytest.raises(ValueError):
        detector_opinions("abc", detector=det)


def test_feature_future_or_corrupt_zone_stamp_absent():
    zone = NS(direction=1, bottom=3990.0, top=4010.0,
              created_at="0")
    row = build_feature_frame(
        [_state(active_fvgs=[zone])], OPIN1).iloc[0]
    assert row["fvg_up_dist"] == 5.0  # cap: none active


# ---------------------------------------------------------- forecast/api
from goldenswing.forecast.api import (
    ForecastTable,
    HorizonScores,
    MultiHorizonScorer,
    forecast,
    rank_series,
)


def _scores():
    return HorizonScores(
        horizon=72, tag="banana",
        prob_up=np.array([0.9, 0.1]), prob_dn=np.array([0.1, 0.9]),
        rank_up=np.array([100.0, 50.0]),
        rank_dn=np.array([50.0, 100.0]))


def test_forecast_table_lying_keys_and_tag():
    table = ForecastTable(scores={EvilInt(999): _scores(),
                                  72: _scores()})
    assert table.horizons == (72,)
    line = table.line(1, 0)
    assert line is not None and "@3d" in line
    assert "banana" not in line
    assert table.line(EvilInt(999), 0) is None
    assert table.line(True, 0) is None
    assert _scores().rank(1, EvilInt(999)) != _scores().rank(1, 0) \
        or math.isnan(_scores().rank(1, EvilInt(999)))


def test_rank_series_lying_elements_absent():
    out = rank_series(np.array(
        [EvilFloat(999.0, 0.99), 0.1, 0.2], dtype=object))
    assert math.isnan(out[0])
    assert np.isfinite(out[1]) and np.isfinite(out[2])


class _Model:
    classes_ = [0, 1]  # noqa: RUF012

    def predict_proba(self, X):
        return np.tile([0.1, 0.9], (len(X), 1))


def _bundle(**kw):
    bundle = {"features": ["bias"],
              "horizons": {72: {"models": {
                  "up": {"m": _Model()}, "dn": {"m": _Model()}}}}}
    bundle.update(kw)
    return bundle


def test_scorer_bundle_respelled_horizon_and_lying_keys():
    states = [_state()]
    assert list(MultiHorizonScorer(
        _bundle(), states).table().scores) == [72]
    for key in ("٧٢", "７２", "072", Sel("x", "72")):
        bundle = _bundle(horizons={key: {"models": {
            "up": {"m": _Model()}, "dn": {"m": _Model()}}}})
        with pytest.raises(ValueError):
            MultiHorizonScorer(bundle, states)
    with pytest.raises(ValueError):
        MultiHorizonScorer(
            _bundle(features=[Sel("banana", "bias")]), states)
    bundle = _bundle(horizons={72: {"models": {
        Sel("banana", "up"): {"m": _Model()},
        "dn": {"m": _Model()}}}})
    scorer = MultiHorizonScorer(bundle, states)
    assert math.isnan(scorer.table().scores[72].prob_up[0])


def test_scorer_model_lying_classes_absent():
    class LyingModel(_Model):
        classes_ = [0, EvilInt(999)]  # noqa: RUF012

    bundle = _bundle(horizons={72: {"models": {
        "up": {"m": LyingModel()}, "dn": {"m": _Model()}}}})
    scorer = MultiHorizonScorer(bundle, [_state()])
    assert math.isnan(scorer.table().scores[72].prob_up[0])
    assert scorer.table().scores[72].prob_dn[0] == 0.9


def test_forecast_junk_frame_is_none_not_crash():
    assert forecast(None) is None
    assert forecast("banana") is None


# ------------------------------------------------- forecast/fresh input
from goldenswing.forecast.fresh_pipeline import (
    evaluate_frames,
    evaluate_fresh,
    fresh_block_count,
    plan_blocks,
    regime_labels,
)


def test_regime_labels_sparse_and_absurd_unknown():
    idx = pd.date_range("2020-01-01", periods=300, freq="30D",
                        tz="UTC")
    out = regime_labels(
        pd.Series(4000.0 + np.arange(300), index=idx),
        pd.Series(5.0, index=idx))
    assert (out["trend"] == 0).all() and (out["vol"] == -1).all()
    idx = pd.date_range("2026-01-01", periods=300, freq="h",
                        tz="UTC")
    out = regime_labels(pd.Series([1e308] * 300, index=idx),
                        pd.Series(5.0, index=idx))
    assert (out["trend"] == 0).all() and (out["vol"] == -1).all()
    honest = regime_labels(
        pd.Series(4000.0 + np.arange(300), index=idx),
        pd.Series(5.0, index=idx))
    assert honest.iloc[-1]["trend"] == 1
    assert honest.iloc[-1]["vol"] == 0
    # An old outage does not blind later segments: labels
    # reseed after the gap, then read honestly again.
    spliced_idx = idx.append(idx + pd.Timedelta(days=90))
    spliced = regime_labels(
        pd.Series(4000.0 + np.arange(600), index=spliced_idx),
        pd.Series(5.0, index=spliced_idx))
    assert spliced.iloc[300]["trend"] == 0
    assert spliced.iloc[-1]["trend"] == 1


def test_plan_blocks_sparse_rows_are_not_a_week():
    times = pd.date_range("2026-12-12", periods=400, freq="30D",
                          tz="UTC")
    assert plan_blocks(times, np.ones(400, bool)) == []
    assert fresh_block_count(
        times, now=pd.Timestamp("2060-01-01", tz="UTC")) == 0
    hourly = pd.date_range("2026-12-12", periods=400, freq="h",
                           tz="UTC")
    assert [len(b) for b in plan_blocks(
        hourly, np.ones(400, bool))] == [168, 168]
    # A gap splits runs: the partial tail before it is not
    # carried across a month of missing coverage.
    spliced = hourly[:100].append(
        hourly[100:] + pd.Timedelta(days=60))
    blocks = plan_blocks(spliced, np.ones(400, bool))
    assert [len(b) for b in blocks] == [168]
    assert blocks[0].min() >= 100


def test_evaluate_frames_junk_is_clean_valueerror():
    now = pd.Timestamp.now(tz="UTC")
    with pytest.raises(ValueError):
        evaluate_frames({"H1": 5}, now=now)
    with pytest.raises(ValueError):
        evaluate_frames({Sel("banana", "H1"): _trend_frame()},
                        now=now)
    with pytest.raises(ValueError):
        evaluate_frames("banana", now=now)


def test_evaluate_fresh_absurd_feature_magnitude_refused():
    idx = pd.date_range("2026-12-12", periods=400, freq="h",
                        tz="UTC")
    X = pd.DataFrame({"f": [1e308] * 400}, index=idx)
    y = np.zeros(400)
    with pytest.raises(ValueError):
        evaluate_fresh(X, y, y, np.full(400, 5.0),
                       np.full(400, 0.1),
                       fit_predict=lambda *a: None)


# ------------------------------------------- features/state + gating
from goldenswing.features import gating
from goldenswing.features.state import (
    AOCMember,
    AOCState,
    AOCZone,
    FeatureSet,
    IchimokuState,
    MTFState,
    PhaseState,
)


def test_mtf_state_bool_float_lying_biases_do_not_align():
    assert MTFState(h4_bias=True, d1_bias=True) \
        .aligned_count(1) == 0
    assert MTFState(h4_bias=1.0, d1_bias=1.0) \
        .aligned_count(1) == 0
    assert MTFState(h4_bias=1, d1_bias=1) \
        .aligned_count(EvilInt(999)) == 0
    assert MTFState(h4_bias=1, d1_bias=1).aligned_count(1) == 2
    assert MTFState(h4_bias=-1, d1_bias=-1) \
        .opposed_count(1) == 2


def _aoc_zone(families, members=None, **kw):
    vals = {"center": 4000.0, "top": 4010.0, "bottom": 3990.0,
            "width": 20.0, "families": families, "score": 3.0,
            "members": members if members is not None else tuple(
                AOCMember(family=f, price=4000.0, weight=1.0,
                          recency=1.0) for f in families)}
    vals.update(kw)
    return AOCZone(**vals)


def test_aoc_major_needs_distinct_coherent_families():
    honest = _aoc_zone(("pool", "ob", "fib"))
    assert AOCState(zones=(honest,)).major_at(4000.0, 1.0) \
        is honest
    dup = _aoc_zone(("pool", "pool", "pool"))
    assert AOCState(zones=(dup,)).major_at(4000.0, 1.0) is None
    claimed = _aoc_zone(("pool", "ob", "fib"), members=())
    assert AOCState(zones=(claimed,)).major_at(4000.0, 1.0) \
        is None
    incoherent = _aoc_zone(("pool", "ob", "fib"),
                           center=float("nan"),
                           score=float("inf"), width=-1.0)
    assert AOCState(zones=(incoherent,)).major_at(4000.0, 1.0) \
        is None


def test_gating_regime_gates_exact_direction_and_vocab():
    state = NS(close=4000.0, atr=10.0)
    fs = FeatureSet(
        index=0, mtf=MTFState(h4_bias=1, d1_bias=1),
        ichimoku=IchimokuState(d1_position="above",
                               position="above", tk_cross=1),
        phase=PhaseState(phase="expansion_up"))
    assert gating.mtf_gate(state, fs, 1, "x")
    assert gating.mtf_gate(state, fs, True, "x") == []
    assert gating.mtf_gate(state, fs, EvilInt(999), "x") == []
    # A lying aligned_count method is not evidence; biases are.
    lying = NS(mtf=NS(aligned_count=lambda d: 2,
                      opposed_count=lambda d: 2,
                      d1_bias=0, h4_bias=0))
    assert gating.mtf_gate(state, lying, 1, "x") == []
    assert gating.mtf_cap(state, lying, 1) is None
    evil = FeatureSet(
        index=0,
        ichimoku=IchimokuState(
            d1_position=Sel("banana", "above"),
            position=Sel("junk", "above"), tk_cross=True),
        phase=PhaseState(phase=Sel("zzz", "expansion_up")))
    assert gating.ichimoku_gate(state, evil, 1, "x") == []
    assert gating.ichimoku_gate(state, fs, True, "x") == []
    assert gating.ichimoku_gate(state, fs, 1, "x")


# ------------------------------------------------ composed rehearsal
def test_composed_realistic_then_one_corrupt_element():
    from goldenswing.features import FeatureEngine
    from goldenswing.reader.reader import MarketReader

    frame = _trend_frame()
    frame["volume"] = 1000.0
    reg = classify_regime(
        frame, now=frame.index[-1] + pd.Timedelta(hours=1))
    assert reg.tradeable is True
    base = baseline_atr(_h4())
    assert atr_regime(base, base)["regime"] == "NORMAL"

    states = MarketReader().read(frame)
    FeatureEngine().attach(frame, states, None)
    X = build_feature_frame(states)
    assert len(X) == len(states)
    assert np.isfinite(X["vol_regime_ord"].iloc[-1])

    # One corrupt element at a time degrades honestly.
    stale = classify_regime(
        frame, now=frame.index[-1] + pd.Timedelta(days=30),
        max_age_hours=float("nan"))
    assert stale.tradeable is False
    corrupt = copy.deepcopy(states[-1])
    corrupt.vol_regime = Sel("junk", "normal")
    row = build_feature_frame([corrupt], OPIN1).iloc[0]
    assert math.isnan(row["vol_regime_ord"])
    shuffled = list(states)
    shuffled[-1], shuffled[-2] = shuffled[-2], shuffled[-1]
    with pytest.raises(ValueError):
        build_feature_frame(shuffled)
