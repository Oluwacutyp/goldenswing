"""Geo6 slice B audit: chase caps / entry distance, lying shapes.

Round5 closed fabricated prices, degenerate ATR and mutated cap
constants.  Round6 is the stored-vs-claimed round: float/int/str
subclasses whose hooks claim a small chase / flipped side / benign
vocabulary while the STORED value is far, dict/list containers
whose get/iter lie or flip between check and use (TOCTOU),
respelled decision vocabulary, masked/object bars, and honest
numpy/Decimal/Fraction controls.  Every seam must judge the
stored value, snapshot read-once, and fail closed — a far price
with lying inputs rests a named retest limit or refuses, never
market-fills; honest at-level / ==cap fills and the QM
==0.25xATR skip keep working.
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from goldenswing.execution.mt5 import _chase_capped, select_order_type
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live.confirmation import (
    confirmation_gate_action,
    evaluate_confirmation,
)
from goldenswing.live.entry import evaluate_entry
from goldenswing.live.hot_scalp import (
    HotScalpConfig,
    _plan_targets,
    _target_hierarchy,
)
from goldenswing.live.manipulation import chase_blocked
from goldenswing.live.nextbar import (
    decide_m5_pair,
    decide_next_bar,
    is_high_vol,
    tick_reclaim,
)

NAN, INF = float("nan"), float("inf")


class LF(float):
    """Stored value far, __float__ claims near (or vice versa)."""

    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj.claim = claim
        return obj

    def __float__(self):
        return self.claim


class LI(int):
    """Stored 999, __int__/__index__/__eq__ claim +/-1."""

    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj.claim = claim
        return obj

    def __int__(self):
        return self.claim

    def __index__(self):
        return self.claim

    def __eq__(self, other):
        return other in (1, -1)

    __hash__ = int.__hash__


class LS(str):
    """Stored text one thing, hooks claim another."""

    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj.claim = claim
        return obj

    def __eq__(self, other):
        return other == self.claim

    __hash__ = str.__hash__

    def strip(self, *args):
        return self.claim

    def lower(self):
        return self.claim


class LDict(dict):
    """Stored items real, .get claims a benign dict."""

    def __init__(self, stored, claims):
        super().__init__(stored)
        self._claims = claims

    def get(self, key, default=None):
        if key in self._claims:
            return self._claims[key]
        return super().get(key, default)


class FlipDict(dict):
    """First .get per key sane, later reads far (TOCTOU)."""

    def __init__(self, stored, first):
        super().__init__(stored)
        self._first = first
        self._seen = set()

    def get(self, key, default=None):
        if key in self._first and key not in self._seen:
            self._seen.add(key)
            return self._first[key]
        return super().get(key, default)


class LList(list):
    """Stored items real, iteration/len claim a benign list."""

    def __init__(self, stored, claim):
        super().__init__(stored)
        self._claim = claim

    def __iter__(self):
        return iter(self._claim)

    def __len__(self):
        return len(self._claim)


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0, "entry_ref": 3700.0,
            "atr": 10.0, "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


# ------------------------------------------------- mt5 chase / selection
def test_honest_controls_cap_boundaries_and_qm_skip():
    # >0.5xATR chase rests retest limit both sides, named.
    kind, level, why = _sel()
    assert (kind, level) == ("limit", 3700.0) and "chase cap" in why
    kind, level, why = _sel(direction=-1, price=3600.0)
    assert (kind, level) == ("limit", 3700.0) and "chase cap" in why
    # At level and exactly ==cap fill; cap+epsilon rests.
    assert _sel(price=3700.0)[0] == "market"
    assert _sel(price=3705.0)[0] == "market"
    assert _sel(price=np.nextafter(3705.0, 3800.0))[0] == "limit"
    assert _sel(direction=-1, price=3695.0)[0] == "market"
    assert _sel(direction=-1,
                price=np.nextafter(3695.0, 3600.0))[0] == "limit"
    # QM ==0.25xATR skips; just beyond rests the retest limit.
    assert _sel(price=3702.5, intent_family="limit",
                chase_skip_atr=0.25)[0] == "invalid"
    assert _sel(price=3702.51, intent_family="limit",
                chase_skip_atr=0.25)[0] == "limit"
    assert len(PLAYBOOK_REGISTRY) == 139


def test_honest_numpy_decimal_fraction_numbers_work():
    assert _sel(price=np.float64(3705.0), atr=np.float32(10.0),
                entry_ref=np.int64(3700))[0] == "market"
    assert _sel(price=Decimal(3705), atr=Decimal(10),
                entry_ref=Decimal(3700))[0] == "market"
    assert _sel(price=Fraction(7410, 2), atr=Fraction(10, 1),
                entry_ref=Fraction(3700, 1))[0] == "market"
    assert _sel(price=Decimal(3800), atr=Decimal(10))[0] \
        == "limit"
    # Denormal / epsilon ATR measures nothing: rests, named.
    kind, _, why = _sel(atr=5e-324)
    assert kind == "limit" and "unmeasurable" in why
    # ATR exactly 0.5x price is measurable; just above is not.
    assert _sel(price=3700.0, atr=1850.0)[0] == "market"
    kind, _, why = _sel(atr=1900.1)
    assert kind == "limit" and "unmeasurable" in why


def test_lying_float_price_atr_entry_ref_judged_stored():
    # Stored price 3800 (100 past, cap 5) claiming at-level 3700.
    kind, level, _ = _sel(price=LF(3800.0, 3700.0))
    assert (kind, level) == ("limit", 3700.0)
    # Stored ATR 10 claiming 1000: cap must not stretch.
    assert _sel(atr=LF(10.0, 1000.0))[0] == "limit"
    # Stored entry_ref 3700 claiming 3799 (at price): chase is
    # measured from the stored level, rests at the stored level.
    kind, level, _ = _sel(entry_ref=LF(3700.0, 3799.0))
    assert (kind, level) == ("limit", 3700.0)
    # Stored entry_ref 0 claiming 3700: no legacy market sanction
    # for a market thesis, and no fabricated level for limit.
    assert _sel(entry_ref=LF(0.0, 3700.0))[0] == "invalid"
    assert _sel(entry_ref=LF(0.0, 3700.0),
                intent_family="limit", price=3800.0)[0] == "market"
    # Short mirror: stored price far below claiming at-level.
    kind, level, _ = _sel(direction=-1, price=LF(3600.0, 3700.0))
    assert (kind, level) == ("limit", 3700.0)


def test_lying_int_direction_and_str_intent_judged_stored():
    assert _sel(direction=LI(999, 1))[0] == "invalid"
    assert _sel(direction=LI(-999, -1), price=3600.0)[0] == "invalid"
    # Stored junk intent claiming "market" grants no market thesis.
    assert _sel(intent_family=LS("junk", "market"))[0] == "invalid"
    # Stored "limit" claiming "market": limit geometry (rest).
    kind, level, _ = _sel(intent_family=LS("limit", "market"))
    assert (kind, level) == ("limit", 3700.0)
    # Respelled intent vocabulary never canonicalizes into market.
    for intent in ("market\u200b", "ｍａｒｋｅｔ", "Market",
                   " market", "limit\ufeff"):
        assert _sel(intent_family=intent)[0] == "invalid"


def test_lying_chase_skip_declaration_judged_stored():
    # Stored 0.25 claiming 0: the QM skip bucket still binds.
    assert _sel(price=3702.0, intent_family="limit",
                chase_skip_atr=LF(0.25, 0.0))[0] == "invalid"
    # Stored 0 claiming 0.25: no skip was declared, limit rests.
    assert _sel(price=3702.0, intent_family="limit",
                chase_skip_atr=LF(0.0, 0.25))[0] == "limit"
    # Honest Decimal skip declaration binds at ==0.25xATR.
    assert _sel(price=3702.5, intent_family="limit",
                chase_skip_atr=Decimal("0.25"))[0] == "invalid"


def test_zone_profile_dicts_snapshot_stored_read_once():
    # Stored zone bottom above price (zone failed, long) while
    # .get claims a sane bottom below price.
    zone = LDict({"bottom": 3850.0, "top": 3900.0},
                 {"bottom": 3600.0, "top": 3900.0})
    assert _sel(zone=zone)[0] == "invalid"
    # Flip zone: envelope reads sane, geometry read far.
    zone = FlipDict({"bottom": 3850.0, "top": 3900.0},
                    {"bottom": 3600.0})
    assert _sel(zone=zone)[0] == "invalid"
    # Duplicate/respelled keys: only the exact stored key counts;
    # a respelled-only zone is corrupt, never a fabricated band.
    assert _sel(zone={"bottom\u200b": 3600.0,
                      "top": 3900.0})[0] == "invalid"
    kind, level, _ = _sel(
        zone={"bottom": 3600.0, "bottom\u200b": 3750.0,
              "top": 3900.0})
    assert (kind, level) == ("limit", 3700.0)
    # Lying profile poc claiming far: thick-level downgrade must
    # judge the stored poc at price and rest the limit.
    profile = LDict({"poc": 3700.0, "high_vol_nodes": []},
                    {"poc": 3000.0, "high_vol_nodes": []})
    kind, level, _ = _sel(price=3700.0, intent_family="limit",
                          urgency=50.0, profile=profile)
    assert (kind, level) == ("limit", 3700.0)
    # Lying urgency stored 50 claiming 90: downgrade still binds.
    kind, _, _ = _sel(price=3700.0, intent_family="limit",
                      urgency=LF(50.0, 90.0),
                      profile={"poc": 3700.0,
                               "high_vol_nodes": []})
    assert kind == "limit"


def test_chase_capped_direct_lying_inputs_fail_closed():
    assert _chase_capped(1, 3800.0, 3700.0, 10.0) is True
    assert _chase_capped(1, 3705.0, 3700.0, 10.0) is False
    assert _chase_capped(LI(999, 1), 3800.0, 3700.0, 10.0) is True
    assert _chase_capped(1, LF(3800.0, 3700.0), 3700.0, 10.0) is True
    assert _chase_capped(1, 3800.0, 3700.0, LF(10.0, 1000.0)) is True
    assert _chase_capped("1", 3800.0, 3700.0, 10.0) is True
    assert _chase_capped(1, "3800", 3700.0, 10.0) is True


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


def test_manipulation_lying_direction_entry_atr_judged_stored():
    df = _manip_df()
    blocked, why = chase_blocked(df, 1, 103.0, 1.0)
    assert blocked is True and "manipulation" in why
    assert chase_blocked(df, 1, 102.25, 1.0)[0] is False  # ==tol
    # Stored direction 999 claiming long: unmeasurable, blocked.
    blocked, why = chase_blocked(df, LI(999, 1), 103.0, 1.0)
    assert blocked is True and "unmeasurable" in why
    # Stored entry 103 claiming at-level 102: chase still blocks.
    assert chase_blocked(df, 1, LF(103.0, 102.0), 1.0)[0] is True
    # Stored ATR 1 claiming 100: tolerance must not stretch.
    assert chase_blocked(df, 1, 103.0, LF(1.0, 100.0))[0] is True
    # Honest Decimal/Fraction/numpy inputs measure the same.
    assert chase_blocked(df, np.int64(1), Decimal(103),
                         Fraction(1, 1))[0] is True
    assert chase_blocked(df, 1, Decimal("102.25"),
                         Decimal(1))[0] is False


def test_manipulation_masked_object_frame_blocks_not_crashes():
    df = _manip_df()
    masked = df.copy()
    masked["close"] = pd.array([101.8] * len(df), dtype="Float64")
    masked.loc[masked.index[-1], "close"] = pd.NA
    blocked, why = chase_blocked(masked, 1, 103.0, 1.0)
    assert blocked is True and why
    obj = df.astype(object)
    obj.iloc[-1, obj.columns.get_loc("close")] = LF(101.8, 50.0)
    blocked, why = chase_blocked(obj, 1, 103.0, 1.0)
    assert blocked is True and why


class _FlipFrame(pd.DataFrame):
    """First column reads honest, later reads shifted far."""

    _metadata: list = ["_reads"]  # noqa: RUF012 - pandas subclass contract

    @property
    def _constructor(self):
        return _FlipFrame

    def __getitem__(self, key):
        self._reads = getattr(self, "_reads", 0) + 1
        col = super().__getitem__(key)
        if self._reads > 6 and key in ("open", "high", "low",
                                       "close"):
            return col + 50.0
        return col


def test_manipulation_frame_snapshot_no_toctou():
    # Validation reads the honest frame; level/test reads must
    # judge the same snapshot, not a shifted second read that
    # moves the level above the entry and unblocks the chase.
    df = _FlipFrame(_manip_df())
    blocked, why = chase_blocked(df, 1, 103.0, 1.0)
    assert blocked is True and "manipulation" in why


# ------------------------------------------------------------- live entry
def _entry_frame(close):
    rows = [(100.0, 101.0, 99.0, 100.0)] * 9 + [
        (close, close + 0.5, close - 0.5, close)]
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})


def _plan(close=102.2, conf=None, **kw):
    conf = conf if conf is not None else {
        "decision": "wait_retracement", "kind": "choch",
        "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
        "choch_extreme": 90.0, "bars_since_choch": 1,
        "retraced": False, "flags": []}
    base = {"confirmation": conf, "displacement": {},
            "sweep": {"wick": 95.0}, "direction": 1, "atr": 10.0}
    base.update(kw)
    return evaluate_entry(_entry_frame(close), **base)


def test_entry_honest_market_and_ran_away_limit():
    plan = _plan()
    assert plan.valid and plan.entry_type == "market"
    plan = _plan(close=130.0)
    assert plan.valid and plan.entry_type == "limit"
    assert plan.entry_price == 100.0
    # Honest Decimal ATR / numpy direction measure the same.
    plan = _plan(atr=Decimal(10), direction=np.int64(1))
    assert plan.valid and plan.entry_type == "market"


def test_entry_lying_decision_direction_atr_judged_stored():
    # Stored "missed" claiming "wait_retracement": no market plan
    # is minted from a do-not-chase verdict.
    conf = {"decision": LS("missed", "wait_retracement"),
            "kind": "choch",
            "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
            "choch_extreme": 90.0, "bars_since_choch": 1,
            "retraced": False, "flags": []}
    plan = _plan(conf=conf)
    assert not plan.valid and "missed" in plan.invalid_reason
    # Respelled missed binds as missed, named.
    for decision in ("missed\u200b", "ｍｉｓｓｅｄ", " MISSED "):
        plan = _plan(conf=dict(conf, decision=decision))
        assert not plan.valid
        assert "missed" in plan.invalid_reason
    # Stored direction 999 claiming long: invalid.
    assert not _plan(direction=LI(999, 1)).valid
    # Stored ATR 10 claiming 1000 at ran-away close: the
    # no-chase distance unit must not stretch into a market.
    plan = _plan(close=130.0, atr=LF(10.0, 1000.0))
    assert plan.entry_type != "market"
    # Conf dict .get claiming confirm over stored missed.
    conf2 = LDict(dict(conf, decision="missed"),
                  {"decision": "wait_retracement"})
    plan = _plan(conf=conf2)
    assert not plan.valid and "missed" in plan.invalid_reason
    # FVG dict .get claiming a near band over a stored far band.
    fvg = LDict({"top": 130.0, "bottom": 128.0, "ce": 129.0},
                {"top": 102.0, "bottom": 98.0, "ce": 100.0})
    plan = _plan(conf=dict(conf, decision="wait_retracement",
                           fvg=fvg))
    assert plan.entry_type != "market"


def test_entry_lying_containers_and_sizing_judged_stored():
    # Opposite levels: stored near level breaks R:R, iteration
    # claims a far level that would validate the plan.
    plan = _plan(opposite_levels=LList([103.0], [130.0]))
    assert not plan.valid
    # Sweep wick flip: first read sane, stored wick far below
    # makes the SL >3 ATR wide — invalid, never planned on
    # the claimed wick.
    sweep = FlipDict({"wick": 50.0}, {"wick": 95.0})
    conf = {"decision": "wait_retracement", "kind": "choch",
            "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
            "choch_extreme": None, "bars_since_choch": 1,
            "retraced": False, "flags": []}
    plan = _plan(conf=conf, sweep=sweep)
    assert not plan.valid
    # Lying risk_amount stored small claiming huge must not
    # crash or mint lots from the claim.
    plan = _plan(risk_amount=LF(10.0, 1e9))
    assert plan.valid and (plan.lots is None or plan.lots <= 1.0)
    plan = _plan(risk_amount="lots")
    assert plan.lots is None


# ----------------------------------------------------------- confirmation
def test_confirmation_gate_respelled_and_lying_decision_binds():
    for decision in ("missed", "missed\u200b", "ｍｉｓｓｅｄ",
                     " MISSED ", "missed\ufeff"):
        action, _ = confirmation_gate_action(
            decision, direction=1, verdict_direction=1)
        assert action == "dead", decision
    for decision in ("wait_retracement\u200b",
                     "ｗａｉｔ＿ｒｅｔｒａｃｅｍｅｎｔ"):
        action, _ = confirmation_gate_action(
            decision, direction=1, verdict_direction=1)
        assert action == "wait", decision
    # Stored missed whose strip/lower claim confirm: dead.
    action, _ = confirmation_gate_action(
        LS("missed", "confirm"), direction=1, verdict_direction=1)
    assert action == "dead"
    # Lying directions cannot prove other-direction proceed.
    action, _ = confirmation_gate_action(
        "missed", direction=LI(999, -1), verdict_direction=1)
    assert action == "dead"
    action, _ = confirmation_gate_action(
        "missed", direction=-1, verdict_direction=LI(999, -1))
    assert action == "dead"
    # Honest controls: confirm proceeds, other direction silent.
    assert confirmation_gate_action(
        "confirm", direction=1, verdict_direction=1)[0] == "proceed"
    assert confirmation_gate_action(
        "missed", direction=-1, verdict_direction=1)[0] == "proceed"


def test_confirmation_lying_inputs_invalid_not_confirm():
    frame = _entry_frame(100.0)
    base = {"displacement": {"fvg": {"top": 102.0, "bottom": 98.0,
                                     "ce": 100.0, "bar_pos": 5}},
            "direction": 1, "atr": 10.0}
    verdict = evaluate_confirmation(
        frame, **dict(base, direction=LI(999, 1)))
    assert verdict.decision == "invalid"
    verdict = evaluate_confirmation(
        frame, **dict(base, atr=LF(10.0, 1000.0)))
    assert verdict.decision != "confirm"
    # FVG dict .get claiming sane band over stored inverted band.
    fvg = LDict({"top": 98.0, "bottom": 102.0, "ce": 100.0,
                 "bar_pos": 5},
                {"top": 102.0, "bottom": 98.0, "ce": 100.0,
                 "bar_pos": 5})
    verdict = evaluate_confirmation(
        frame, displacement={"fvg": fvg}, direction=1, atr=10.0)
    assert verdict.decision == "invalid"
    # bar_pos stored 999 claiming 5: invalid, never re-anchored.
    fvg2 = {"top": 102.0, "bottom": 98.0, "ce": 100.0,
            "bar_pos": LI(999, 5)}
    verdict = evaluate_confirmation(
        frame, displacement={"fvg": fvg2}, direction=1, atr=10.0)
    assert verdict.decision == "invalid"
    # Masked close column: invalid, never a crash or confirm.
    masked = frame.copy()
    masked["close"] = pd.array([100.0] * len(frame),
                               dtype="Float64")
    masked.loc[masked.index[-1], "close"] = pd.NA
    verdict = evaluate_confirmation(masked, **base)
    assert verdict.decision == "invalid"


# --------------------------------------------------------------- next bar
def _next_bar(bar=None, **kw):
    bar = bar if bar is not None else {
        "open": 103.0, "high": 105.2, "low": 102.8,
        "close": 105.0, "volume_ratio": 2.0}
    base = {"edge": 102.0, "breakout_dir": 1, "atr": 10.0,
            "fvg": {"top": 102.0, "bottom": 98.0}}
    base.update(kw)
    return decide_next_bar({"score": 55.0}, bar, **base)


def test_nextbar_lying_inputs_invalidate_not_institutional():
    assert _next_bar().decision == "institutional"
    # Bar dict .get claiming near close over stored runaway.
    bar = LDict({"open": 115.0, "high": 116.0, "low": 114.0,
                 "close": 115.5, "volume_ratio": 2.0},
                {"open": 103.0, "high": 105.2, "low": 102.8,
                 "close": 105.0, "volume_ratio": 2.0})
    verdict = _next_bar(bar=bar)
    assert verdict.decision == "invalidate"
    assert verdict.reason == "missed"
    # Lying direction / waits / atr / edge judged stored.
    assert _next_bar(breakout_dir=LI(999, 1)).decision \
        == "invalidate"
    assert _next_bar(waits_used=LI(-5, 0)).decision == "invalidate"
    runaway = {"open": 115.0, "high": 116.0, "low": 114.0,
               "close": 115.5, "volume_ratio": 2.0}
    assert _next_bar(bar=runaway,
                     atr=LF(10.0, 1000.0)).decision == "invalidate"
    assert _next_bar(edge=LF(105.0, 102.0)).decision \
        != "institutional"
    # Honest Decimal/Fraction/numpy measure the same.
    assert _next_bar(atr=Decimal(10), edge=Fraction(102, 1),
                     breakout_dir=np.int64(1)).decision \
        == "institutional"
    # Volume ratio flip: stored junk, first read sane.
    bar = FlipDict({"open": 103.0, "high": 105.2, "low": 102.8,
                    "close": 105.0, "volume_ratio": "junk"},
                   {"volume_ratio": 2.0})
    assert _next_bar(bar=bar).decision == "invalidate"


def test_nextbar_high_vol_and_tick_reclaim_lying_shapes():
    assert is_high_vol(20.0, 10.0) is True
    assert is_high_vol(10.0, 10.0,
                       session_killzone="ny_killzone") is True
    # Stored junk session claiming ny_killzone: no fast path.
    assert is_high_vol(10.0, 10.0,
                       session_killzone=LS("junk",
                                           "ny_killzone")) is False
    assert is_high_vol(10.0, 10.0,
                       session_killzone="ny_killzone\u200b") is False
    assert is_high_vol(10.0, 10.0, news="false") is False
    assert is_high_vol(LF(10.0, 100.0), 10.0) is False
    out = tick_reclaim(101.0, edge=102.0, breakout_dir=1,
                       swing_level=101.5)
    assert out["early_retail"] is True
    out = tick_reclaim(LF(103.0, 101.0), edge=102.0,
                       breakout_dir=1, swing_level=101.5)
    assert out["early_retail"] is False
    out = tick_reclaim(101.0, edge=102.0,
                       breakout_dir=LI(999, 1), swing_level=101.5)
    assert out["early_retail"] is False


def test_nextbar_m5_pair_snapshot_no_flip_between_bars():
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0}
    verdict = decide_m5_pair({"score": 55.0}, bar, dict(bar),
                             edge=102.0, breakout_dir=1, atr=10.0,
                             fvg={"top": 102.0, "bottom": 98.0})
    assert verdict.decision == "institutional"
    lying = LDict({"open": 115.0, "high": 116.0, "low": 114.0,
                   "close": 115.5, "volume_ratio": 2.0},
                  {"open": 103.0, "high": 105.2, "low": 102.8,
                   "close": 105.0, "volume_ratio": 2.0})
    verdict = decide_m5_pair({"score": 55.0}, lying, dict(bar),
                             edge=102.0, breakout_dir=1, atr=10.0,
                             fvg={"top": 102.0, "bottom": 98.0})
    assert verdict.decision != "institutional"


# ------------------------------------------------------------- hot scalp
def _hs_plan(**kw):
    base = {"hierarchy_prices": [3800.0, 3850.0], "direction": 1,
            "entry_mid": 3700.0, "spread": 0.4, "stop": 3680.0,
            "cfg": HotScalpConfig()}
    base.update(kw)
    return _plan_targets(**base)


def test_hot_scalp_honest_target_plan():
    plan = _hs_plan()
    assert plan["plan_kind"] == "standard"
    assert plan["planned_objective"] == 3800.0
    plan = _hs_plan(direction=np.int64(1),
                    entry_mid=Decimal(3700),
                    hierarchy_prices=[Decimal(3800),
                                      Fraction(3850, 1)])
    assert plan["planned_objective"] == 3800.0


def test_hot_scalp_lying_plan_inputs_blocked():
    # Stored hierarchy near/sub-floor, iteration claims far.
    plan = _hs_plan(hierarchy_prices=LList([3710.0], [3800.0]))
    assert plan["planned_objective"] is None
    assert plan["plan_kind"] == "blocked"
    # Lying direction stored 999 claiming long.
    plan = _hs_plan(direction=LI(999, 1))
    assert plan["planned_objective"] is None
    # Stored entry_mid far claiming at zone: risk geometry from
    # the stored mid cannot select the near objective.
    plan = _hs_plan(entry_mid=LF(3790.0, 3700.0))
    assert plan["planned_objective"] != 3800.0
    # Stored spread huge claiming tiny.
    plan = _hs_plan(spread=LF(500.0, 0.4))
    assert plan["planned_objective"] is None
    # leg_kinds iteration claiming an HTF anchor over stored m5,
    # with a forged anchor dict claiming provenance.
    plan = _hs_plan(
        leg_kinds=LList(["m5", "m5"], ["htf_anchor", "htf"]),
        htf_objective={"price": 3800.0, "timeframe": "M15",
                       "source": "m15_swing_high",
                       "swing_ts": None})
    assert plan["plan_kind"] != "htf_objective"
    assert plan["htf_status"] == "no_htf_level"
    # Anchor dict .get claiming provenance over stored junk.
    anchor = LDict(
        {"price": 3800.0, "timeframe": "junk",
         "source": "junk", "swing_ts": None},
        {"price": 3800.0, "timeframe": "M15",
         "source": "m15_swing_high", "swing_ts": None})
    plan = _hs_plan(leg_kinds=["htf_anchor", "htf"],
                    htf_objective=anchor)
    assert plan["planned_objective"] is None


def test_hot_scalp_hierarchy_lying_direction_atr():
    rows = [(100.0, 101.0, 99.0, 100.0)] * 20
    frame = pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})
    assert _target_hierarchy(frame, LI(999, 1), 98.0, 102.0,
                             atr=1.0) == []
    assert _target_hierarchy(frame, 1, LF(98.0, 0.0),
                             LF(102.0, 0.0), atr=1.0) == []


# ------------------------------------------------------- composed rehearsal
def test_composed_far_price_lying_inputs_never_market_fill():
    # Far price + every lying/respelled input at once: rests a
    # named retest limit or refuses — never a market fill.
    kind, level, why = select_order_type(
        direction=1, price=LF(3800.0, 3700.0),
        entry_ref=LF(3700.0, 3799.0), atr=LF(10.0, 1000.0),
        intent_family=LS("market", "market"),
        zone=LDict({"bottom": 3600.0, "top": 3900.0},
                   {"bottom": 3790.0, "top": 3900.0}))
    assert kind == "limit" and level == 3700.0 and "chase" in why
    # The do-not-chase verdict respelled still binds the gate.
    assert confirmation_gate_action(
        "missed\u200b", direction=1, verdict_direction=1)[0] \
        == "dead"
    # Honest at-level fills; honest far rests limit named.
    assert _sel(price=3700.0)[0] == "market"
    kind, level, why = _sel()
    assert (kind, level) == ("limit", 3700.0) and "chase cap" in why
