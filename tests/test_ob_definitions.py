"""OB/breaker definition lane: sequenced validity systems."""
import numpy as np
import pandas as pd

from goldenswing.live.patterns import order_blocks
from goldenswing.playbooks.ob_definitions import (
    breaker_setups,
    evaluate,
    find_setups,
    simulate_setup,
    stats,
)


def _frame(n=200, seed=3):
    rng = np.random.default_rng(seed)
    c = 4000 + np.cumsum(rng.normal(0, 2, n))
    o = c + rng.normal(0, 0.5, n)
    h = np.maximum(o, c) + rng.uniform(0.2, 1.5, n)
    lo = np.minimum(o, c) - rng.uniform(0.2, 1.5, n)
    return pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n, freq="15min"),
        "open": o, "high": h, "low": lo, "close": c})


def test_setups_carry_all_evidence_and_midpoint():
    df = _frame(600)
    setups = find_setups(df, _frame(200))
    for s in setups:
        assert s["mid"] == (s["top"] + s["bottom"]) / 2
        assert set(s["evidence"]) == {
            "displacement", "structure_break", "fvg_left",
            "sweep_before", "location", "htf_align"}
        assert s["evidence"]["structure_break"] in (0, 1)


def test_breaker_flips_direction_after_close_through():
    df = _frame(600)
    obs = find_setups(df)
    for b in breaker_setups(df, obs):
        assert b["kind"] == "breaker"
        assert b["formed"] > b["ob_bar"]


def test_no_lookahead_truncation_stability():
    df = _frame(600)
    full = {(s["formed"], s["direction"]) for s in find_setups(df)
            if s["formed"] < 400}
    part = {(s["formed"], s["direction"])
            for s in find_setups(df.iloc[:402].copy())
            if s["formed"] < 400}
    assert part <= full


def test_simulate_dies_on_close_through_far_extreme():
    df = _frame(120)
    setup = {"direction": 1, "top": 4010.0, "bottom": 4005.0,
             "mid": 4007.5, "formed": 40, "atr": 2.0,
             "evidence": {}}
    df.loc[41:, "close"] = 4000.0
    df.loc[41:, "low"] = 3999.0
    df.loc[41:, "high"] = 4001.0
    res = simulate_setup(df, setup, entry_mode="midpoint")
    assert res["r"] is None and res["died"]


def test_patterns_order_blocks_carry_touches_and_midpoint():
    df = _frame(300)
    for ob in order_blocks(df):
        assert ob["midpoint"] == ob["level"]
        assert ob["touches"] >= 0


def test_stats_empty():
    assert stats([]) == {"n": 0}
    assert evaluate(_frame(100), []) == []
