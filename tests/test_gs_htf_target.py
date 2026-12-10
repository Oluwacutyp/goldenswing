"""GoldenSwing hot_scalp targets from higher-timeframe structure.

Owner order 2026-12-08 (first live trade, ticket 646323819): the move had
~10 points in it and the planner grabbed the nearest 2.5-point M5 rung.
The c4e1d892 lane put a 1.50R floor under T1 and collapsed the M5 hierarchy
to distinct levels — but the ~10-point objective is an M15/H1 level that is
not in the M5 hierarchy at all. This lane designates it:

- at setup creation the hierarchy gains the HTF objective: the next
  confirmed M15/H1 swing beyond the zone edge in the trade's direction
  (nearest across both timeframes — no record settles which outranks
  which, so the nearest is the conservative pick), plus further HTF
  levels for the ladder;
- the planner anchors on it: the HTF objective is T1 when it clears the
  1.50R floor; M5 near legs never select while HTF structure exists
  (they price for audit only); a sub-floor anchor continues to the next
  HTF level that clears — never down to an M5 rung — and blocks when no
  HTF level clears;
- the ladder after the anchor is HTF levels only, >= 1.0R apart; with no
  further HTF level the ladder is short (anchor + open runner);
- with no HTF level at all the setup plans M5-only under the existing
  floor, and the plan says so.

These tests FAIL on base c4e1d892 (the new ``m15``/``h1`` hierarchy inputs
and ``leg_kinds``/``htf_objective`` planner inputs do not exist there) and
pass after the fix.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.mt5_runner import _hot_scalp_order_targets
from goldenswing.live.hot_scalp import (
    HotScalpConfig,
    HotScalpResearchEngine,
    _plan_targets,
    _target_hierarchy,
)
from goldenswing.live.setup_store import SetupStore

# ---------------------------------------------------------------- fixtures
# Ticket 646323819 geometry: SHORT, fill 3783.4, stop 3786.0 (risk 2.6),
# spread 0.20 (attainable entry for a short is mid - spread/2, so the
# tests drive entry_mid 3783.5).  The chart legs are 3780.9 / 3780.4 /
# 3780.0; the setup's real move ran ~10 points, to the M15 swing low
# at 3773.4.  A further H1 swing low sits at 3769.0.

def _swing_frame(*, lows, end="2026-12-07T00:45:00Z", freq="5min",
                 flat_high=3783.0, flat_low=3781.0):
    """Flat frame with confirmed window-3 swing lows at ``lows``.

    ``lows`` maps bar position -> low price; every other bar sits at
    ``flat_low``.  A dip is a confirmed swing low when it is strictly
    below every bar in [i-3, i+3] — the dips below are >= 7 bars apart
    and the flat is above them, so each dip is a swing.
    """
    n = 50
    high = np.full(n, flat_high)
    low = np.full(n, flat_low)
    close = np.full(n, 3782.0)
    for pos, price in lows.items():
        low[pos] = price
    idx = pd.date_range(end=end, periods=n, freq=freq)
    return pd.DataFrame(
        {"open": close - 0.1, "high": high, "low": low, "close": close,
         "volume": np.full(n, 100.0)}, index=idx)


def _m5_frame(end="2026-12-07T00:45:00Z"):
    return _swing_frame(lows={10: 3780.9, 20: 3780.4, 30: 3780.0,
                              40: 3778.0, 45: 3773.6}, end=end)


def _m15_frame():
    return _swing_frame(lows={10: 3773.4, 20: 3769.0},
                        end="2026-10-26T23:30:00Z", freq="15min")


def _h1_frame():
    frame = _swing_frame(lows={10: 3765.0}, end="2026-10-26T23:00:00Z",
                         freq="60min")
    return frame.iloc[:24]


# ---------------------------------------------------------------- hierarchy

def test_hierarchy_designates_htf_anchor_with_provenance():
    hierarchy = _target_hierarchy(
        _m5_frame(), -1, 3783.0, 3783.5, atr=2.0,
        min_separation_atr=1.0, m15=_m15_frame(), h1=_h1_frame())
    by_price = {o["price"]: o for o in hierarchy}
    # The anchor is the nearest HTF swing beyond the zone edge, with
    # its provenance on the record: which timeframe, which swing.
    anchor = by_price[3773.4]
    assert anchor["kind"] == "htf_anchor"
    assert anchor["role"] == "htf_objective"
    assert anchor["timeframe"] == "M15"
    assert anchor["source"] == "m15_swing_low"
    assert anchor["swing_ts"] is not None
    # Further HTF levels ride behind it, nearest first.
    assert by_price[3769.0]["kind"] == "htf"
    assert by_price[3769.0]["timeframe"] == "M15"
    assert by_price[3765.0]["kind"] == "htf"
    assert by_price[3765.0]["timeframe"] == "H1"
    assert by_price[3765.0]["source"] == "h1_swing_low"
    # The M5 near legs are still there, for audit — tagged as M5.
    assert by_price[3780.9]["kind"] == "m5"
    assert by_price[3780.9]["timeframe"] == "M5"
    assert by_price[3778.0]["kind"] == "m5"
    # One level re-priced is still one level: the M5 swing at 3773.6
    # sits 0.2 from the anchor (inside one M5 ATR) so the HTF entry
    # keeps the level and the M5 duplicate drops.
    assert 3773.6 not in by_price
    # Nearest first overall.
    prices = [o["price"] for o in hierarchy]
    assert prices == sorted(prices, reverse=True)


def test_hierarchy_without_htf_frames_is_m5_only():
    hierarchy = _target_hierarchy(_m5_frame(), -1, 3783.0, 3783.5,
                                  atr=2.0, min_separation_atr=1.0)
    assert [o["price"] for o in hierarchy] == [3780.9, 3778.0, 3773.6]
    assert all(o["kind"] == "m5" for o in hierarchy)
    assert all(o["timeframe"] == "M5" for o in hierarchy)


def test_hierarchy_anchor_prefers_nearest_across_timeframes():
    # An H1 swing nearer the edge (3776.0, 7.0 below it) than any
    # M15 swing (3773.4, 9.6 below it) is the anchor — nearest
    # across both wins, no timeframe outranks the other by fiat.
    # (3776.0 sits 2.6 from 3773.4, outside the 2.0 ATR collapse,
    # so both levels survive as distinct.)
    near_h1 = _swing_frame(lows={10: 3776.0}, end="2026-10-26T23:00:00Z",
                           freq="60min").iloc[:24]
    hierarchy = _target_hierarchy(
        _m5_frame(), -1, 3783.0, 3783.5, atr=2.0,
        min_separation_atr=1.0, m15=_m15_frame(), h1=near_h1)
    by_price = {o["price"]: o for o in hierarchy}
    assert by_price[3776.0]["kind"] == "htf_anchor"
    assert by_price[3776.0]["timeframe"] == "H1"
    assert by_price[3773.4]["kind"] == "htf"


# ---------------------------------------------------------------- planner

_TICKET_KINDS = ["m5", "m5", "m5", "m5", "htf_anchor", "m5", "htf", "htf"]
_TICKET_PRICES = [3780.9, 3780.4, 3780.0, 3778.0,
                 3773.4, 3770.0, 3769.0, 3767.0]
_TICKET_ANCHOR = {"price": 3773.4, "timeframe": "M15",
                  "source": "m15_swing_low",
                  "swing_ts": "2026-12-07T05:30:00+00:00"}


def test_ticket_646323819_plans_the_htf_objective_not_the_nearest_rung():
    plan = _plan_targets(
        hierarchy_prices=_TICKET_PRICES, direction=-1,
        entry_mid=3783.5, spread=0.20, stop=3786.0,
        cfg=HotScalpConfig(), leg_kinds=_TICKET_KINDS,
        htf_objective=_TICKET_ANCHOR)
    # Attainable entry 3783.4, risk 2.6.  The anchor pays 9.9 net —
    # 3.81R, the setup's real ~10-point objective.
    assert plan["risk"] == pytest.approx(2.6)
    assert plan["planned_objective"] == pytest.approx(3773.4)
    assert plan["plan_kind"] == "htf_objective"
    assert plan["htf_status"] == "anchored"
    assert plan["htf_objective"]["price"] == pytest.approx(3773.4)
    assert plan["htf_objective"]["timeframe"] == "M15"
    assert plan["htf_objective"]["source"] == "m15_swing_low"
    anchor_leg = plan["legs"][4]
    assert anchor_leg["verdict"] == "selected"
    assert anchor_leg["net_rr"] == pytest.approx(3.81, abs=0.01)
    # The M5 near legs price honestly but never select: they are the
    # rungs the old planner grabbed (3780.9 paid 0.92R; the nearest
    # M5 leg here pays 0.61R net).
    for leg in plan["legs"][:4]:
        assert leg["verdict"] == "m5_leg"
    assert plan["legs"][0]["net_rr"] == pytest.approx(0.92, abs=0.01)
    # The ladder after the anchor is HTF levels only, >= 1.0R apart:
    # 3769.0 is 4.4 from the anchor (1.69R) so it rides; the M5 leg
    # at 3770.0 between them never enters the ladder; 3767.0 is 2.0
    # from 3769.0 (0.77R) so it drops.
    assert plan["planned_targets"] == [3773.4, 3769.0]
    assert 3770.0 not in plan["planned_targets"]
    assert 3767.0 not in plan["planned_targets"]


def test_anchor_below_floor_continues_to_next_htf_level_never_to_m5():
    # Anchor 3779.5 pays 3.8 net on 2.6 risk — 1.46R, below the floor.
    # The plan continues to the next HTF level (3770.0, 5.12R); it
    # never falls back to an M5 rung, and the anchor's failure is on
    # the record.
    plan = _plan_targets(
        hierarchy_prices=[3780.9, 3780.0, 3779.5, 3770.0],
        direction=-1, entry_mid=3783.5, spread=0.20, stop=3786.0,
        cfg=HotScalpConfig(), leg_kinds=["m5", "m5", "htf_anchor", "htf"],
        htf_objective={"price": 3779.5, "timeframe": "M15",
                       "source": "m15_swing_low", "swing_ts": None})
    assert plan["legs"][2]["verdict"] == "rejected"
    assert plan["legs"][2]["net_rr"] == pytest.approx(1.46, abs=0.01)
    assert plan["legs"][3]["verdict"] == "selected"
    assert plan["planned_objective"] == pytest.approx(3770.0)
    assert plan["plan_kind"] == "continuation"
    assert plan["htf_status"] == "anchor_below_floor"
    assert plan["planned_targets"] == [3770.0]
    assert all(leg["verdict"] == "m5_leg" for leg in plan["legs"][:2])


def test_anchor_below_floor_with_no_further_htf_level_blocks():
    # Same sub-floor anchor, no further HTF level: the setup is
    # blocked — it does not trade at a nearer M5 rung.
    plan = _plan_targets(
        hierarchy_prices=[3780.9, 3780.0, 3779.5], direction=-1,
        entry_mid=3783.5, spread=0.20, stop=3786.0,
        cfg=HotScalpConfig(), leg_kinds=["m5", "m5", "htf_anchor"],
        htf_objective={"price": 3779.5, "timeframe": "M15",
                       "source": "m15_swing_low", "swing_ts": None})
    assert plan["planned_objective"] is None
    assert plan["plan_kind"] == "blocked"
    assert plan["htf_status"] == "anchor_below_floor"
    assert plan["planned_targets"] == []
    assert plan["legs"][2]["verdict"] == "rejected"


def test_no_htf_level_plans_m5_only_under_the_floor_with_reason():
    # No HTF structure at all: the old M5-only behaviour stands, and
    # the plan says so — the first M5 leg clearing the floor selects.
    plan = _plan_targets(
        hierarchy_prices=[3780.9, 3778.0, 3773.6], direction=-1,
        entry_mid=3783.5, spread=0.20, stop=3786.0,
        cfg=HotScalpConfig())
    assert plan["htf_objective"] is None
    assert plan["htf_status"] == "no_htf_level"
    assert "M5-only" in plan["htf_reason"]
    # 3780.9 pays 0.92R (rejected), 3778.0 pays 2.04R (selected).
    assert plan["legs"][0]["verdict"] == "rejected"
    assert plan["legs"][1]["verdict"] == "selected"
    assert plan["planned_objective"] == pytest.approx(3778.0)
    assert plan["plan_kind"] == "continuation"


def test_htf_ladder_is_short_when_no_further_htf_level_exists():
    # One HTF level only: the ladder is the anchor + an open runner —
    # never a dense M5 list behind it.
    plan = _plan_targets(
        hierarchy_prices=[3780.9, 3778.0, 3773.4], direction=-1,
        entry_mid=3783.5, spread=0.20, stop=3786.0,
        cfg=HotScalpConfig(), leg_kinds=["m5", "m5", "htf_anchor"],
        htf_objective=_TICKET_ANCHOR)
    assert plan["planned_objective"] == pytest.approx(3773.4)
    assert plan["planned_targets"] == [3773.4]
    assert plan["runner"] == "open"


# ---------------------------------------------------------------- engine

def _htf_frames():
    idx1 = pd.date_range("2026-10-27T00:00:00Z", periods=50, freq="1min")
    close1 = np.full(50, 3783.2)
    m1 = pd.DataFrame(
        {"open": close1.copy(), "high": close1 + 0.75,
         "low": close1 - 0.75, "close": close1,
         "volume": np.full(50, 100.0)}, index=idx1)
    idx15 = pd.date_range("2026-10-26T14:45:00Z", periods=40, freq="15min")
    high15 = np.full(40, 3783.0)
    low15 = np.full(40, 3781.0)
    low15[10] = 3773.4
    low15[20] = 3769.0
    close15 = np.full(40, 3782.0)
    m15 = pd.DataFrame(
        {"open": close15 - 0.1, "high": high15, "low": low15,
         "close": close15, "volume": np.full(40, 100.0)}, index=idx15)
    idxh = pd.date_range("2026-10-26T00:00:00Z", periods=24, freq="60min")
    highh = np.full(24, 3783.0)
    lowh = np.full(24, 3781.0)
    lowh[10] = 3765.0
    closeh = np.full(24, 3782.0)
    h1 = pd.DataFrame(
        {"open": closeh - 0.1, "high": highh, "low": lowh,
         "close": closeh, "volume": np.full(24, 100.0)}, index=idxh)
    return {"M1": m1, "M5": _m5_frame(end="2026-10-27T00:45:00Z"),
            "M15": m15, "H1": h1}


def _arm_htf_setup(store):
    hierarchy = _target_hierarchy(
        _htf_frames()["M5"], -1, 3783.0, 3783.5, atr=2.0,
        min_separation_atr=1.0, m15=_htf_frames()["M15"],
        h1=_htf_frames()["H1"])
    assert [o["price"] for o in hierarchy] == \
        [3780.9, 3778.0, 3773.4, 3769.0, 3765.0]
    setup = {
        "setup_id": "hs-htf-1", "symbol": "XAUUSD",
        "strategy": "breakout_retest", "direction": -1,
        "formation_ts": "2026-10-27T00:40:00+00:00",
        "armed_ts": "2026-10-27T00:50:00+00:00",
        "expires_at": "2026-10-27T01:25:00+00:00",
        "level": 3783.25, "zone_low": 3783.0, "zone_high": 3783.5,
        "stop": 3786.0, "structure_ts": "2026-10-27T00:40:00+00:00",
        "context_direction": -1, "atr_m5": 2.0,
        "description": "synthetic HTF-anchor fixture",
        "target_hierarchy": hierarchy,
    }
    store.arm(setup)
    return setup


def test_engine_candidate_anchors_on_htf_objective(tmp_path):
    store = SetupStore(tmp_path / "hs.sqlite")
    _arm_htf_setup(store)
    engine = HotScalpResearchEngine(store, HotScalpConfig(),
                                    instance_id="proc-htf")
    ticks = [
        {"time": "2026-10-27T00:50:10+00:00", "mid": 3783.3,
         "bid": 3783.2, "ask": 3783.4},
        {"time": "2026-10-27T00:50:20+00:00", "mid": 3783.0,
         "bid": 3782.9, "ask": 3783.1},
    ]
    events = []
    for tick in ticks:
        events.extend(engine.on_tick(symbol="XAUUSD", tick=tick,
                                     frames=_htf_frames(),
                                     now=tick["time"]))
    candidates = [e for e in events if e["event"] == "candidate"]
    assert len(candidates) == 1
    cand = candidates[0]
    plan = cand["target_plan"]
    # The candidate trades to the HTF objective, not the nearest M5
    # rung — and the journaled plan carries the provenance.
    assert cand["target_reference"] == pytest.approx(3773.4)
    assert plan["planned_objective"] == pytest.approx(3773.4)
    assert plan["plan_kind"] == "htf_objective"
    assert plan["htf_status"] == "anchored"
    assert plan["htf_objective"]["timeframe"] == "M15"
    assert plan["htf_objective"]["source"] == "m15_swing_low"
    assert plan["htf_objective"]["swing_ts"] is not None
    assert plan["htf_objective"]["price"] == pytest.approx(3773.4)
    assert cand["net_reward_risk"] > 1.50
    # The order path hands the broker the HTF-led ladder.
    assert cand["planned_targets"] == [3773.4, 3769.0, 3765.0]
    assert _hot_scalp_order_targets(cand) == [3773.4, 3769.0, 3765.0]
    # The staged tp1/tp2 pair still opens at the nearest M5 leg —
    # but the planned objective follows the plan (the anchor).
    assert cand["targets"]["tp1"] == pytest.approx(3780.9)
    assert cand["targets"]["planned_objective"] == \
        pytest.approx(3773.4)


def test_engine_recomputes_htf_at_touch_for_legacy_setup(tmp_path):
    # A setup armed BEFORE the hierarchy existed (no
    # target_hierarchy on the record) recomputes at the touch — and
    # the recompute must see the HTF frames too, not just M5.
    store = SetupStore(tmp_path / "hs.sqlite")
    setup = {
        "setup_id": "hs-htf-legacy", "symbol": "XAUUSD",
        "strategy": "breakout_retest", "direction": -1,
        "formation_ts": "2026-10-27T00:40:00+00:00",
        "armed_ts": "2026-10-27T00:50:00+00:00",
        "expires_at": "2026-10-27T01:25:00+00:00",
        "level": 3783.25, "zone_low": 3783.0, "zone_high": 3783.5,
        "stop": 3786.0, "structure_ts": "2026-10-27T00:40:00+00:00",
        "context_direction": -1, "atr_m5": 2.0,
        "description": "legacy setup, no stored hierarchy",
    }
    store.arm(setup)
    engine = HotScalpResearchEngine(store, HotScalpConfig(),
                                    instance_id="proc-htf-legacy")
    ticks = [
        {"time": "2026-10-27T00:50:10+00:00", "mid": 3783.3,
         "bid": 3783.2, "ask": 3783.4},
        {"time": "2026-10-27T00:50:20+00:00", "mid": 3783.0,
         "bid": 3782.9, "ask": 3783.1},
    ]
    events = []
    for tick in ticks:
        events.extend(engine.on_tick(symbol="XAUUSD", tick=tick,
                                     frames=_htf_frames(),
                                     now=tick["time"]))
    candidates = [e for e in events if e["event"] == "candidate"]
    assert len(candidates) == 1
    cand = candidates[0]
    assert cand["target_plan"]["hierarchy_source"] == "touch_recomputed"
    assert cand["target_plan"]["plan_kind"] == "htf_objective"
    assert cand["target_reference"] == pytest.approx(3773.4)
    assert cand["planned_targets"] == [3773.4, 3769.0, 3765.0]
