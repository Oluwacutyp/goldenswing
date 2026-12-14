"""Candle-hier earners: registry, set_frames contract, fail-closed
without threaded frames (candle-hier lane 2026-12-12)."""
import pandas as pd

from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.hierarchy import (
    _F,
    BearishEngulfingM15HierM1Playbook,
    HangingManM15HierM1Playbook,
    TweezerTopH1HierPlaybook,
    candle_setups,
)

NEW = (
    "bearish_engulfing_h1_hier_m1", "tweezer_top_h1_hier",
    "bearish_engulfing_m15_hier_m1", "bearish_harami_m15_hier_m1",
    "bullish_engulfing_m15_ha_hier", "dark_cloud_m15_hier_m1",
    "hanging_man_m15_hier_m1", "marubozu_bearish_m15_hier_m1",
    "shooting_star_m15_hier_m1", "tweezer_top_m15_hier_m1",
    "ha_three_black_crows_h1_ha_hier",
    "ha_bearish_harami_m15_hier_m1", "ha_hanging_man_m15_hier_m1",
    "ha_inverted_hammer_m15_ha_hier",
    "ha_three_black_crows_m15_hier_m1",
    "ha_three_white_soldiers_m15_ha_hier",
    "ha_tweezer_top_m15_hier_m1",
)


def test_registered():
    for name in NEW:
        assert name in PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 129  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # Paul setups lane +4 additive = 129


def test_no_frames_no_candidates():
    df = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=400,
                              freq="5min", tz="UTC"),
        "open": 3700.0, "high": 3701.0, "low": 3699.0,
        "close": 3700.5})
    ctx = EngineContext(df=df, states=[], years=1.0)
    for cls in (BearishEngulfingM15HierM1Playbook,
                HangingManM15HierM1Playbook,
                TweezerTopH1HierPlaybook):
        pb = cls()
        assert hasattr(pb, "set_frames")
        assert pb.candidates(ctx) == []


def test_candle_setups_direction_and_stop():
    n = 260
    df = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n,
                              freq="15min", tz="UTC"),
        "open": [3700.0] * n, "high": [3702.0] * n,
        "low": [3698.0] * n, "close": [3701.0] * n})
    # bearish engulfing at the end: big down bar swallowing prior
    df.loc[n - 2, ["open", "high", "low", "close"]] = \
        [3700.0, 3701.0, 3699.5, 3700.8]
    df.loc[n - 1, ["open", "high", "low", "close"]] = \
        [3701.2, 3701.4, 3697.0, 3697.5]
    rows = candle_setups(_F("M15", df), "bearish_engulfing")
    assert rows and rows[-1][1] == -1
    assert rows[-1][2] > rows[-1][3]  # stop above close
