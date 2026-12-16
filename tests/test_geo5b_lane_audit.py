"""Geo5 slice B audit: chase caps / entry-distance geometry.

Degenerate ATR / price / entry_ref / direction / declared skip /
mutated cap constants must never make a chase cap vanish, flip
its side, or fabricate an at-level fill.  Unmeasurable chase
refuses or rests a named retest limit — never a silent market.
"""
from __future__ import annotations

import pandas as pd
import pytest

import goldenswing.execution.mt5 as mt5_mod
import goldenswing.live.confirmation as conf_mod
import goldenswing.live.entry as entry_mod
import goldenswing.live.manipulation as manip_mod
import goldenswing.live.nextbar as nextbar_mod
from goldenswing.execution.mt5 import select_order_type
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live.confirmation import (
    confirmation_gate_action,
    evaluate_confirmation,
)
from goldenswing.live.entry import evaluate_entry
from goldenswing.live.manipulation import chase_blocked
from goldenswing.live.nextbar import decide_next_bar

NAN, INF = float("nan"), float("inf")


class _LyingInt(int):
    """Value 999/-999 whose == claims +/-1 (direction flip)."""

    def __eq__(self, other):
        return other in (1, -1)

    __hash__ = int.__hash__


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0,
                "entry_ref": 3700.0, "atr": 10.0,
                "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


# ---------------------------------------------------------- mt5 chase cap
def test_fast_market_ran_away_rests_retest_at_level_fills():
    # Composed rehearsal leg 1: >0.5 ATR past -> retest limit.
    kind, level, why = _sel()
    assert (kind, level) == ("limit", 3700.0)
    assert "chase cap" in why
    kind, level, _ = _sel(direction=-1, price=3600.0)
    assert (kind, level) == ("limit", 3700.0)
    # At level / inside the cap: market fills.
    assert _sel(price=3700.0)[0] == "market"
    assert _sel(price=3705.0)[0] == "market"      # == cap boundary
    assert _sel(price=3705.01)[0] == "limit"      # just beyond
    assert _sel(direction=-1, price=3695.0)[0] == "market"
    assert _sel(direction=-1, price=3694.99)[0] == "limit"
    # Junk ATR: named unmeasurable refusal-to-chase, rests limit.
    kind, level, why = _sel(atr=NAN)
    assert (kind, level) == ("limit", 3700.0)
    assert "unmeasurable" in why


@pytest.mark.parametrize("atr", [3700.0, 3800.0, 2000.0, 0.001,
                                 0.0001, "10", True, -10.0])
def test_chase_huge_or_epsilon_atr_unmeasurable(atr):
    # ATR at/above half the price (or inside quote precision)
    # is corrupt evidence: the cap must not stretch to license
    # a 100-point chase, nor shrink to a fabricated unit.
    kind, level, why = _sel(atr=atr)
    assert (kind, level) == ("limit", 3700.0)
    assert "unmeasurable" in why


def test_chase_lying_direction_never_flips_side():
    assert _sel(direction=_LyingInt(999))[0] == "invalid"
    # -999 claimed short: QM bucket measured on the flipped
    # side read at-or-better and marketed past the level.
    kind, _, _ = _sel(direction=_LyingInt(-999), price=3702.0,
                      intent_family="limit", chase_skip_atr=0.25)
    assert kind == "invalid"
    for direction in (0, 2, 1.0, True, "1", None):
        assert _sel(direction=direction)[0] == "invalid"


@pytest.mark.parametrize("skip", [NAN, INF, -0.25, "0.25", True,
                                  2.5, 1e308, None])
def test_qm_chase_skip_declaration_corrupt_refused(skip):
    # A declared-but-corrupt skip silently disabled the QM
    # adverse-selection bucket and rested the measured loser.
    kind, level, why = _sel(price=3702.0, intent_family="limit",
                            chase_skip_atr=skip)
    assert (kind, level) == ("invalid", 0.0)
    assert "chase skip" in why and "corrupt" in why


def test_qm_bucket_boundaries_unchanged():
    # == 0.25 ATR is inside the skip bucket; beyond rests.
    assert _sel(price=3702.5, intent_family="limit",
                chase_skip_atr=0.25)[0] == "invalid"
    assert _sel(price=3702.51, intent_family="limit",
                chase_skip_atr=0.25)[0] == "limit"
    assert _sel(price=3700.0, intent_family="limit",
                chase_skip_atr=0.25)[0] == "market"
    assert len(PLAYBOOK_REGISTRY) == 139


@pytest.mark.parametrize("intent", ["MARKET", "market ", True, 1,
                                    object()])
def test_intent_family_junk_refused_named(intent):
    kind, _, why = _sel(intent_family=intent)
    assert kind == "invalid"
    assert "intent" in why


@pytest.mark.parametrize("name,value", [
    ("_MARKET_CHASE_CAP_ATR", INF), ("_MARKET_CHASE_CAP_ATR", NAN),
    ("_MARKET_CHASE_CAP_ATR", 2.0), ("_MARKET_CHASE_CAP_ATR", "x"),
    ("_AT_LEVEL_ATR", INF), ("_AT_LEVEL_ATR", NAN),
    ("_AT_LEVEL_ATR", 0.9), ("_AT_LEVEL_ATR", "x"),
])
def test_mutated_chase_cap_constants_cannot_license_chase(
        monkeypatch, name, value):
    monkeypatch.setattr(mt5_mod, name, value)
    kind, level, _ = _sel()
    assert (kind, level) == ("limit", 3700.0)


# ------------------------------------------------------- manipulation leg
def _manip_df():
    off = [(100.0, 100.5, 99.5, 100.0)] * 7
    asia = [(101.0, 102.0, 100.0, 101.0)] * 7
    rows = off + asia + [(101.0, 103.5, 101.0, 101.5),
                         (101.5, 102.0, 101.0, 101.8)]
    idx = pd.date_range("2026-01-04 17:00", periods=len(rows),
                        freq="h", tz="UTC")
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])},
        index=idx)


def test_manipulation_chase_still_blocks_and_retest_passes():
    df = _manip_df()
    blocked, why = chase_blocked(df, 1, 103.0, 1.0)
    assert blocked is True and "manipulation" in why
    assert chase_blocked(df, 1, 102.0, 1.0)[0] is False
    assert chase_blocked(df, -1, 99.0, 1.0)[0] is False
    # Exactly at level + tolerance: not a chase (boundary).
    assert chase_blocked(df, 1, 102.25, 1.0)[0] is False
    assert chase_blocked(df, 1, 102.26, 1.0)[0] is True


@pytest.mark.parametrize("kw", [
    {"atr_value": INF}, {"atr_value": 1e308}, {"atr_value": "1"},
    {"atr_value": True}, {"atr_value": NAN}, {"atr_value": 0.0},
    {"direction": "1"}, {"direction": 0}, {"direction": True},
    {"direction": 1.0}, {"entry_ref": NAN}, {"entry_ref": INF},
    {"entry_ref": "103"}, {"entry_ref": True},
])
def test_manipulation_degenerate_inputs_block_named(kw):
    base = {"direction": 1, "entry_ref": 103.0,
            "atr_value": 1.0}
    base.update(kw)
    blocked, why = chase_blocked(_manip_df(), **base)
    assert blocked is True
    assert why  # named, never a silent pass or a crash


@pytest.mark.parametrize("name,value", [
    ("CHASE_TOLERANCE_ATR", INF), ("CHASE_TOLERANCE_ATR", NAN),
    ("CHASE_TOLERANCE_ATR", 5.0), ("SWEEP_MARGIN_ATR", INF),
    ("SWEEP_MARGIN_ATR", 5.0), ("LOOKBACK_BARS", NAN),
    ("LOOKBACK_BARS", 0), ("LOOKBACK_BARS", "8"),
])
def test_manipulation_mutated_constants_cannot_unblock(
        monkeypatch, name, value):
    monkeypatch.setattr(manip_mod, name, value)
    blocked, _ = chase_blocked(_manip_df(), 1, 103.0, 1.0)
    assert blocked is True


def test_manipulation_corrupt_frame_blocks_not_crashes():
    df = _manip_df()
    for bad in (df.assign(close=NAN), df.astype(str),
                df.assign(high=INF),
                pd.DataFrame({"x": [1.0, 2.0]}, index=df.index[:2])):
        blocked, why = chase_blocked(bad, 1, 103.0, 1.0)
        assert blocked is True and why
    # Pinned: no frame at all is no levels, not a block.
    assert chase_blocked(None, 1, 103.0, 1.0) == (False, "")


# ------------------------------------------------------------- live entry
def _entry_frame(close):
    rows = [(100.0, 101.0, 99.0, 100.0)] * 9 + [
        (close, close + 0.5, close - 0.5, close)]
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})


def _plan(close=102.2, conf_kw=None, **kw):
    conf = {"decision": "wait_retracement", "kind": "choch",
            "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
            "choch_extreme": 90.0, "bars_since_choch": 1,
            "retraced": False, "flags": []}
    conf.update(conf_kw or {})
    base = {"confirmation": conf, "displacement": {},
            "sweep": {"wick": 95.0}, "direction": 1, "atr": 10.0}
    base.update(kw)
    return evaluate_entry(_entry_frame(close), **base)


def test_entry_market_at_edge_limit_when_ran_away():
    plan = _plan()
    assert plan.valid and plan.entry_type == "market"
    plan = _plan(close=130.0)  # ran >1 ATR from FVG: rest, no chase
    assert plan.valid and plan.entry_type == "limit"
    assert plan.entry_price == 100.0


@pytest.mark.parametrize("name,value", [
    ("MARKET_EDGE_MAX_ATR", INF), ("MARKET_EDGE_MAX_ATR", 5.0),
    ("NO_CHASE_ATR", INF), ("NO_CHASE_ATR", NAN),
])
def test_entry_mutated_no_chase_constants(monkeypatch, name, value):
    monkeypatch.setattr(entry_mod, name, value)
    if name == "MARKET_EDGE_MAX_ATR":
        monkeypatch.setattr(entry_mod, "NO_CHASE_ATR", INF)
    plan = _plan(close=130.0)
    assert plan.entry_type != "market"


@pytest.mark.parametrize("kw", [
    {"atr": 1000.0}, {"atr": 60.0}, {"atr": 0.0005},
    {"atr": "10"}, {"atr": True},
])
def test_entry_degenerate_atr_no_market_plan(kw):
    plan = _plan(**kw)
    assert not plan.valid and plan.entry_type == "none"


@pytest.mark.parametrize("bars", ["1", NAN, True, -1, 1.5, None])
def test_entry_bars_since_junk_invalid_not_crash(bars):
    plan = _plan(conf_kw={"bars_since_choch": bars})
    assert not plan.valid


def test_entry_retraced_junk_string_is_not_retraced():
    # "false" read truthy: it suppressed the market confirm
    # AND bypassed the no-chase guard's retraced leg.
    plan = _plan(conf_kw={"retraced": "false"})
    assert plan.valid and plan.entry_type == "market"


def test_entry_breakout_stop_already_through_refused():
    # Long stop-entry below price fills instantly at market:
    # planned geometry is fiction, the chase already happened.
    plan = _plan(close=100.0, breakout_edge=99.0)
    assert not plan.valid and "through" in plan.invalid_reason
    plan = _plan(close=100.0, breakout_edge=101.0)
    assert plan.valid and plan.entry_type == "stop"


# ----------------------------------------------------------- confirmation
def test_confirmation_gate_dead_never_proceeds_on_junk():
    assert confirmation_gate_action(
        "missed", direction=1, verdict_direction=1)[0] == "dead"
    assert confirmation_gate_action(
        " MISSED ", direction=1, verdict_direction=1)[0] == "dead"
    assert confirmation_gate_action(
        "wait_retracement", direction=1,
        verdict_direction=1)[0] == "wait"
    for direction in ("1", NAN, True, None, 0):
        action, _ = confirmation_gate_action(
            "missed", direction=direction, verdict_direction=1)
        assert action == "dead"
    # Other-direction verdict still does not speak; confirm passes.
    assert confirmation_gate_action(
        "missed", direction=-1, verdict_direction=1)[0] == "proceed"
    assert confirmation_gate_action(
        "confirm", direction=1, verdict_direction=1)[0] == "proceed"
    assert confirmation_gate_action(
        "", direction=1, verdict_direction=1)[0] == "proceed"


@pytest.mark.parametrize("kw", [
    {"atr": "10"}, {"atr": True}, {"atr": INF}, {"direction": 0},
    {"direction": "1"},
    {"displacement": {"fvg": {"top": NAN, "bottom": 98.0,
                              "bar_pos": 5}}},
    {"displacement": {"fvg": {"top": 98.0, "bottom": 102.0,
                              "bar_pos": 5}}},
    {"displacement": {"fvg": {"top": 102.0, "bottom": 98.0,
                              "bar_pos": "x"}}},
    {"displacement": {"fvg": {"top": 102.0, "bottom": 98.0,
                              "bar_pos": 999}}},
    {"displacement": {"fvg": {"top": 102.0, "bottom": 98.0,
                              "bar_pos": -5}}},
])
def test_confirmation_degenerate_inputs_invalid(kw):
    base = {
        "displacement": {"fvg": {"top": 102.0, "bottom": 98.0,
                                 "ce": 100.0, "bar_pos": 5}},
        "direction": 1, "atr": 10.0}
    base.update(kw)
    verdict = evaluate_confirmation(_entry_frame(100.0), **base)
    assert verdict.decision == "invalid"


# --------------------------------------------------------------- next bar
def _next_bar(**kw):
    bar = {"open": 103.0, "high": 104.0, "low": 102.5,
           "close": 103.8, "volume_ratio": 2.0}
    base = {"edge": 102.0, "breakout_dir": 1, "atr": 10.0,
            "fvg": {"top": 102.0, "bottom": 98.0}}
    base.update(kw)
    return decide_next_bar({"score": 55.0}, bar, **base)


def test_nextbar_missed_is_invalidate_no_chase():
    bar = {"open": 115.0, "high": 116.0, "low": 114.0,
           "close": 115.5}
    verdict = decide_next_bar(
        {"score": 55.0}, bar, edge=102.0, breakout_dir=1, atr=10.0,
        fvg={"top": 102.0, "bottom": 98.0})
    assert verdict.decision == "invalidate"
    assert verdict.reason == "missed"


def test_nextbar_short_missed_measured_from_near_edge():
    # Short: chase distance is past the FVG BOTTOM (near edge),
    # not the top — FVG width must not inflate the distance.
    bar = {"open": 96.0, "high": 96.5, "low": 95.5,
           "close": 96.0, "volume_ratio": 2.0}
    verdict = decide_next_bar(
        {"score": 55.0}, bar, edge=98.0, breakout_dir=-1, atr=10.0,
        fvg={"top": 102.0, "bottom": 98.0})
    assert verdict.reason != "missed"


@pytest.mark.parametrize("kw", [
    {"atr": INF}, {"atr": NAN}, {"atr": 0.0}, {"atr": "10"},
    {"atr": True}, {"breakout_dir": 0}, {"breakout_dir": "1"},
    {"edge": NAN}, {"edge": "102"},
    {"fvg": {"top": NAN, "bottom": 98.0}},
    {"fvg": {"top": 98.0, "bottom": 102.0}},
    {"fvg": {"top": 102.0}},
    {"waits_used": -5}, {"waits_used": "1"}, {"waits_used": NAN},
    {"zone_low": NAN, "zone_high": 102.0},
    {"swing_level": "101"},
])
def test_nextbar_degenerate_inputs_invalidate(kw):
    verdict = _next_bar(**kw)
    assert verdict.decision == "invalidate"
    assert verdict.reason


@pytest.mark.parametrize("name,value", [
    ("MISSED_FVG_ATR", INF), ("MISSED_FVG_ATR", NAN),
    ("MISSED_FVG_ATR", 5.0), ("NEXT_CLOSE_BEYOND_ATR", -1.0),
    ("NEXT_CLOSE_BEYOND_ATR", NAN),
])
def test_nextbar_mutated_caps_cannot_license_chase(
        monkeypatch, name, value):
    monkeypatch.setattr(nextbar_mod, name, value)
    bar = {"open": 115.0, "high": 116.0, "low": 114.0,
           "close": 115.5}
    verdict = decide_next_bar(
        {"score": 55.0}, bar, edge=102.0, breakout_dir=1, atr=10.0,
        fvg={"top": 102.0, "bottom": 98.0})
    assert verdict.decision == "invalidate"


# ------------------------------------------------- runner selection price
def test_runner_selection_price_never_fabricates_at_level():
    from goldenswing.execution.mt5_runner import _selection_price

    assert _selection_price({"mid": 3800.0}) == 3800.0
    # Mid missing/junk: derive from the real bid/ask, never
    # fall back to entry_ref (fabricated at-level market fill).
    assert _selection_price(
        {"bid": 3799.0, "ask": 3801.0}) == 3800.0
    assert _selection_price(
        {"mid": NAN, "bid": 3799.0, "ask": 3801.0}) == 3800.0
    for tick in (None, {}, {"mid": 0.0}, {"mid": "3800"},
                 {"mid": True}, {"bid": 3801.0, "ask": 3799.0}):
        assert _selection_price(tick) == 0.0
    # Composed: no honest tick -> selection invalid, no order;
    # honest tick past the cap -> retest limit.
    kind, _, _ = _sel(price=_selection_price(None))
    assert kind == "invalid"
    kind, level, _ = _sel(price=_selection_price({"mid": 3800.0}))
    assert (kind, level) == ("limit", 3700.0)
    assert conf_mod.MISSED_RUNAWAY_ATR == 1.0
