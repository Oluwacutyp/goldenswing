import math
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence.charts import build_chart_spec, visual_qa
from goldenswing.intelligence.data import _aggregate, sound_bars, to_utc
from goldenswing.intelligence.relationships import explain_relationships
from goldenswing.intelligence.roles import TimeframeRoleMap
from goldenswing.intelligence.setup import Setup
from goldenswing.intelligence.simulate import simulate_setup
from goldenswing.intelligence.situation import situation_from_slice
from goldenswing.intelligence.timeframe import get_timeframe_snapshot

AS_OF = pd.Timestamp("2026-12-01 05:00", tz="UTC")
def frame(n=60, corrupt=None):
    idx = pd.date_range("2026-12-01", periods=n, freq="5min", tz="UTC")
    c = 4000 + np.arange(n) * 0.5
    df = pd.DataFrame({"open": c, "high": c+1, "low": c-1,
                       "close": c+0.2, "volume": 10.0}, index=idx)
    if corrupt: corrupt(df)
    return df
def snap(df): return get_timeframe_snapshot("X", "M5", AS_OF, {"M5": df})
def test_corrupt_bars_absent_no_inf_swing():
    s = snap(frame(corrupt=lambda d: d.__setitem__(
        "high", np.where(np.arange(len(d)) == 30, np.inf, d["high"]))))
    assert all(math.isfinite(x["price"]) for x in s.swings)
    assert math.isfinite(s.atr) and math.isfinite(s.last_close)
def test_empty_missing_unsorted_missing_state():
    for df in (frame(0), frame().drop(columns=["close"]),
               frame().iloc[::-1]):
        s = snap(df)
        assert s.data_quality == "missing" and s.structure == "unclear"
def test_future_bars_excluded_not_read():
    s = snap(frame(500))
    assert s.last_close_ts <= AS_OF and s.n_bars == 60
def test_unknown_tf_named():
    with pytest.raises(ValueError): get_timeframe_snapshot("X", "W1", AS_OF, {})
def test_relationships_empty_and_missing():
    assert explain_relationships({}).relationships == []
    miss = snap(frame(0)); ok = snap(frame())
    import dataclasses
    rel = explain_relationships(
        {"M15": dataclasses.replace(miss, timeframe="M15"),
         "M5": ok}).relationships
    assert rel[0].kind == "stale_or_missing" and "nan" not in rel[0].evidence
RM = TimeframeRoleMap("H4","M5","M15","M5","M5","M5","M5","x")
def setup(direction=1, entry=4010., stop=4000., targets=None):
    return Setup("s","p","v",direction,entry,stop,
                 [4020.] if targets is None else targets, RM,
                 pd.Timestamp("2026-12-01", tz="UTC"))
def test_setup_geometry_validated():
    for kw in ({"direction": 0}, {"entry": float("nan")},
               {"stop": 4010.}, {"stop": 4020.},
               {"targets": [4000.]}):
        with pytest.raises(ValueError): setup(**kw)
def test_terminal_transition_illegal():
    s = setup(); s.transition("rejected", "x")
    with pytest.raises(ValueError): s.transition("rejected", "y")
def test_sim_gap_exit_at_open_worse_than_stop():
    df = frame()
    df.iloc[30, df.columns.get_loc("open")] = 4030.
    df.iloc[30, df.columns.get_loc("low")] = 4029.
    df.iloc[30, df.columns.get_loc("high")] = 4031.
    df.iloc[30, df.columns.get_loc("close")] = 4030.2
    out = simulate_setup(setup(direction=-1, entry=4010., stop=4020., targets=[3990.]), AS_OF, {"M5": df},
                         forward=frame(0))
    assert out.exit == "stop" and out.exit_price == 4030. and out.r_net < -1
def test_sim_degenerate_max_bars():
    with pytest.raises(ValueError):
        simulate_setup(setup(), AS_OF, {"M5": frame()},
                       forward=frame(0), max_bars=0)
def test_situation_future_excluded_and_corrupt_absent():
    r = situation_from_slice({}, {"M5": frame(500)}, AS_OF)
    assert r["per_tf"]["M5"]["volatility"]["atr_state"] == "normal"
    r = situation_from_slice({}, {"M5": frame(corrupt=lambda d:
        d.__setitem__("high", np.inf))}, AS_OF)
    assert r["per_tf"]["M5"]["volatility"]["atr"] == 0.0
def test_aggregate_corrupt_absent_and_clock_rules():
    agg = _aggregate(frame(corrupt=lambda d: d.__setitem__(
        "high", np.where(np.arange(len(d)) == 3, np.inf, d["high"]))),
        "30min", 30, AS_OF)
    assert math.isfinite(agg.iloc[0]["high"])
    assert len(sound_bars(frame().iloc[::-1])) == 0
    with pytest.raises(ValueError): to_utc(pd.NaT)
def test_chart_corrupt_candle_dropped_qa_empty_fails():
    st = snap(frame())
    spec = build_chart_spec("X", "M5", AS_OF, frame(corrupt=lambda d:
        d.__setitem__("close", np.where(np.arange(len(d)) == 59,
                                        np.nan, d["close"]))), st)
    assert all(math.isfinite(c["close"]) for c in spec.candles)
    qa = visual_qa(SimpleNamespace(
        as_of=AS_OF, setup=None,
        charts={"M5": SimpleNamespace(candles=[], overlays=[])},
        frames={"M5": frame()}))
    assert not qa.passed
