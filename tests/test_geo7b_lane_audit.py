"""Geo7 slice B audit: chase/entry distance, NEW degenerate shapes.

Geo6 judged stored scalars/containers.  Geo7 is the dress round:
lying dict KEYS overwriting exact keys, Fraction numerator/
denominator property claims, Decimal/Fraction/longdouble exact
values rounding onto the cap boundary, fabricated frame columns
(always lying, not flipping), respelled vocabulary the canonical
fold missed (combining marks, homoglyphs, punctuation, clock
names), numbers.Real virtual dress, and containers dying
mid-iteration.  Every seam judges stored/exact values and fails
closed; honest ==cap / at-level fills keep working.
"""
from __future__ import annotations

import numbers
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

from goldenswing.execution.mt5 import _chase_capped, select_order_type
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
from goldenswing.live.manipulation import _lookback_bars, chase_blocked
from goldenswing.live.nextbar import decide_next_bar, is_high_vol


class LK(str):
    """Stored respelled key, eq/hash claim the exact key."""

    def __new__(cls, stored, claim):
        obj = super().__new__(cls, stored)
        obj.claim = claim
        return obj

    def __eq__(self, other):
        return other == self.claim

    def __hash__(self):
        return hash(self.claim)


def _lying_key(d, key, value):
    d[LK(key + "\u200b", key)] = value
    return d


class LFr(Fraction):
    """Stored fraction, numerator/denominator claim another."""

    def __new__(cls, stored_num, stored_den, claim_num, claim_den=1):
        obj = super().__new__(cls, stored_num, stored_den)
        obj._claim = (claim_num, claim_den)
        return obj

    @property
    def numerator(self):
        return self._claim[0]

    @property
    def denominator(self):
        return self._claim[1]


class LReal:
    """Virtual numbers.Real: stored far, __float__ claims near."""

    def __init__(self, stored, claim):
        self.stored, self.claim = stored, claim

    def __float__(self):
        return self.claim


numbers.Real.register(LReal)


class FabFrame(pd.DataFrame):
    """Stored bars real, column reads claim shifted bars."""

    _metadata: list = ["_shift"]  # noqa: RUF012

    @property
    def _constructor(self):
        return FabFrame

    def __getitem__(self, key):
        col = super().__getitem__(key)
        shift = getattr(self, "_shift", 50.0)
        if key in ("open", "high", "low", "close"):
            return col + shift
        return col


def _fab(df, shift=50.0):
    out = FabFrame(df)
    out._shift = shift
    return out


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0, "entry_ref": 3700.0,
            "atr": 10.0, "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


# ------------------------------------------------- mt5 chase / selection
def test_honest_controls_still_fill_and_rest():
    assert _sel(price=3700.0)[0] == "market"
    assert _sel(price=3705.0)[0] == "market"  # ==0.5xATR cap
    assert _sel(price=np.nextafter(3705.0, 3800.0))[0] == "limit"
    kind, level, why = _sel()
    assert (kind, level) == ("limit", 3700.0) and "chase cap" in why
    # Honest non-binary Decimal price measures (not rejected).
    assert _sel(price=Decimal("3700.37"),
                entry_ref=Decimal("3700.00"),
                atr=Decimal(10))[0] == "market"
    assert _sel(price=Decimal(3705), atr=Decimal(10),
                entry_ref=Decimal(3700))[0] == "market"


def test_lying_dict_keys_cannot_overwrite_zone_or_profile():
    # Respelled-only lying key claiming "bottom" fabricates
    # no band: corrupt zone, no fill at the claimed level.
    zone = _lying_key({"top": 3900.0}, "bottom", 3600.0)
    assert _sel(price=3700.0, zone=zone)[0] == "invalid"
    # Lying key inserted first, exact assignment after: the
    # stored key object is the liar, so no exact bottom is
    # stored evidence — corrupt, never the claimed band.
    zone = _lying_key({}, "bottom", 3600.0)
    zone["bottom"] = 3850.0
    zone["top"] = 3900.0
    assert _sel(price=3700.0, zone=zone)[0] == "invalid"
    # Lying-key-only POC fabricates no thick level either
    # way: no downgrade invented, at-level fill stands.
    profile = _lying_key({"high_vol_nodes": []}, "poc", 3700.0)
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0, profile=profile)[0] == "market"


def test_fraction_numerator_claim_judged_stored():
    # Stored price 3800 claiming numerator 3700: rests limit.
    kind, level, _ = _sel(price=LFr(3800, 1, 3700))
    assert (kind, level) == ("limit", 3700.0)
    # Stored ATR 10 claiming 1000: cap/tol must not stretch
    # into an at-level market fill 100 points past the POI.
    assert _sel(atr=LFr(10, 1, 1000))[0] == "limit"
    # Stored entry_ref 3700 claiming 3799: rests at stored.
    kind, level, _ = _sel(entry_ref=LFr(3700, 1, 3799))
    assert (kind, level) == ("limit", 3700.0)
    # Stored skip 0.25 claiming 0: QM bucket still binds.
    assert _sel(price=3702.0, intent_family="limit",
                chase_skip_atr=LFr(1, 4, 0))[0] == "invalid"
    assert _chase_capped(1, LFr(3800, 1, 3700), 3700.0, 10.0) is True
    assert _chase_capped(1, 3800.0, 3700.0, LFr(10, 1, 1000)) is True


def test_exact_dress_beyond_cap_rests_not_rounds_onto_cap():
    # Exact value a hair beyond ==cap: float rounding onto the
    # cap must not market-fill the chase.
    assert _sel(price=Decimal("3705.0000000000000001"),
                atr=Decimal(10),
                entry_ref=Decimal(3700))[0] == "limit"
    assert _sel(price=Fraction(37050000000000000001, 10 ** 16),
                atr=Fraction(10),
                entry_ref=Fraction(3700))[0] == "limit"
    assert _sel(price=np.longdouble("3705.000000000000001"),
                atr=np.longdouble(10),
                entry_ref=np.longdouble(3700))[0] == "limit"
    # Exact ATR a hair under 10: cap is a hair under the chase.
    assert _sel(price=3705.0,
                atr=Decimal("9.9999999999999999"))[0] == "limit"
    # Exact entry a hair under 3700: chase a hair over cap.
    assert _sel(price=3705.0,
                entry_ref=Decimal("3699.9999999999999999"))[0] \
        == "limit"
    # Short mirror.
    assert _sel(direction=-1,
                price=Decimal("3694.9999999999999999"),
                atr=Decimal(10),
                entry_ref=Decimal(3700))[0] == "limit"
    # QM skip exact: bucket a hair under the chase rests the
    # retest limit (not skipped); ==bucket still skips.
    assert _sel(price=3702.5, intent_family="limit",
                chase_skip_atr=Decimal(
                    "0.24999999999999999"))[0] == "limit"
    assert _sel(price=3702.5, intent_family="limit",
                chase_skip_atr=Decimal("0.25"))[0] == "invalid"


# ------------------------------------------------------- manipulation leg
def _manip_df(filler=0):
    off = [(100.0, 100.5, 99.5, 100.0)] * 7
    asia = [(101.0, 102.0, 100.0, 101.0)] * 7
    rows = off + asia + [(101.0, 103.5, 101.0, 101.5),
                         (101.5, 102.0, 101.0, 101.8)]
    rows += [(101.5, 102.0, 101.0, 101.8)] * filler
    idx = pd.date_range("2026-01-04 17:00", periods=len(rows),
                        freq="h", tz="UTC")
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])},
        index=idx)


def test_manipulation_fabricated_columns_judged_stored():
    df = _manip_df()
    assert chase_blocked(df, 1, 103.0, 1.0)[0] is True
    assert chase_blocked(df, 1, 102.25, 1.0)[0] is False  # ==tol
    # Column reads shifted +50 move the level above the entry
    # and unblock on the claim; stored bars still block.
    blocked, why = chase_blocked(_fab(df), 1, 103.0, 1.0)
    assert blocked is True and "manipulation" in why


def test_manipulation_fraction_and_exact_tol():
    df = _manip_df()
    assert chase_blocked(df, 1, LFr(103, 1, 102), 1.0)[0] is True
    assert chase_blocked(df, 1, 103.0, LFr(1, 1, 100))[0] is True
    # Exact entry a hair beyond ==tol blocks; ==tol passes.
    assert chase_blocked(
        df, 1, Decimal("102.25000000000000001"),
        Decimal(1))[0] is True
    assert chase_blocked(df, 1, Decimal("102.25"),
                         Decimal(1))[0] is False


def test_manipulation_respelled_clock_keeps_lookback():
    assert _lookback_bars("M5") == 96
    for tf in ("M5\u200b", "ｍ５", "M5\u0301", " m5 "):
        assert _lookback_bars(tf) == 96, repr(tf)
    # Sweep-fail 20 bars back: H1 lookback misses it, the M5
    # clock (however spelled) still sees and blocks the chase.
    df = _manip_df(filler=20)
    assert chase_blocked(df, 1, 103.0, 1.0, tf="H1")[0] is False
    assert chase_blocked(df, 1, 103.0, 1.0, tf="M5")[0] is True
    assert chase_blocked(df, 1, 103.0, 1.0,
                         tf="M5\u200b")[0] is True


# ------------------------------------------------------------- live entry
def _entry_frame(close):
    rows = [(100.0, 101.0, 99.0, 100.0)] * 9 + [
        (close, close + 0.5, close - 0.5, close)]
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})


def _conf(**over):
    conf = {"decision": "wait_retracement", "kind": "choch",
            "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
            "choch_extreme": 90.0, "bars_since_choch": 1,
            "retraced": False, "flags": []}
    conf.update(over)
    return conf


def _plan(close=102.2, conf=None, frame=None, **kw):
    base = {"confirmation": conf if conf is not None else _conf(),
            "displacement": {}, "sweep": {"wick": 95.0},
            "direction": 1, "atr": 10.0}
    base.update(kw)
    return evaluate_entry(
        frame if frame is not None else _entry_frame(close), **base)


def test_entry_honest_and_fabricated_frame():
    plan = _plan()
    assert plan.valid and plan.entry_type == "market"
    # Stored last close 130 (ran away) claiming 102.2 via
    # fabricated column reads: no market plan at the claim.
    frame = _fab(_entry_frame(130.0), shift=-27.8)
    plan = _plan(frame=frame)
    assert not (plan.valid and plan.entry_type == "market"
                and plan.entry_price == 102.2)
    assert plan.entry_type != "market"


def test_entry_lying_keys_and_fraction_dress():
    # Lying-key-only decision fabricates no wait verdict:
    # no exact decision stored, no market plan minted.
    conf = _conf()
    del conf["decision"]
    conf = _lying_key(conf, "decision", "wait_retracement")
    plan = _plan(conf=conf)
    assert not plan.valid
    # Lying-key-only FVG band fabricates no near zone.
    fvg = {}
    for key, val in (("top", 102.0), ("bottom", 98.0),
                     ("ce", 100.0)):
        fvg = _lying_key(fvg, key, val)
    plan = _plan(conf=_conf(fvg=fvg))
    assert plan.entry_type != "market"
    # Sweep wick stored 50 claiming 95 via Fraction numerator.
    plan = _plan(conf=_conf(choch_extreme=None),
                 sweep={"wick": LFr(50, 1, 95)})
    assert not plan.valid
    # ATR stored 10 claiming 1000 at ran-away close.
    plan = _plan(close=130.0, atr=LFr(10, 1, 1000))
    assert plan.entry_type != "market"
    # Set/generator complex flags still size down.
    plan = _plan(conf=_conf(flags={"complex_pullback"}))
    assert plan.valid and plan.size_mult == 0.9
    # Respelled MINOR tier still halves size.
    plan = _plan(zone={"tier": "MINOR\u200b", "tf": "H1",
                       "level": 100.0})
    assert plan.valid and plan.size_mult == 0.5


def test_entry_dying_opposite_container_fails_closed():
    def dying():
        yield 103.0
        raise RuntimeError("die mid-iteration")

    # Near opposite level breaks R:R; the container dying
    # after yielding it must not discard it into a valid plan.
    plan = _plan(opposite_levels=dying())
    assert not plan.valid
    # Honest generator with a far level still plans.
    plan = _plan(opposite_levels=iter([140.0]))
    assert plan.valid and plan.entry_type == "market"


# ----------------------------------------------------------- confirmation
def test_confirmation_respelled_dead_wait_bind():
    for decision in ("missed\u0301", "missed\ufe0f",
                     "missed\u034f", "missеd", "mіssed",
                     "missed!", "missed.", "missed\u180e"):
        action, _ = confirmation_gate_action(
            decision, direction=1, verdict_direction=1)
        assert action == "dead", repr(decision)
    for decision in ("wait_retracement\u0301",
                     "wait_retracement!"):
        action, _ = confirmation_gate_action(
            decision, direction=1, verdict_direction=1)
        assert action == "wait", repr(decision)
    # Honest controls unchanged: confirm/unknown/other-dir.
    assert confirmation_gate_action(
        "confirm", direction=1, verdict_direction=1)[0] \
        == "proceed"
    assert confirmation_gate_action(
        "some_future_verdict", direction=1,
        verdict_direction=1)[0] == "proceed"
    assert confirmation_gate_action(
        "missed", direction=-1, verdict_direction=1)[0] \
        == "proceed"


def _conf_frame():
    rows = [
        (4190, 4200, 4185, 4195), (4195, 4205, 4190, 4200),
        (4200, 4210, 4195, 4205), (4205, 4215, 4200, 4210),
        (4210, 4220, 4205, 4215), (4215, 4215, 4200, 4205),
        (4205, 4210, 4195, 4200), (4200, 4205, 4190, 4195),
        (4195, 4200, 4185, 4190), (4185, 4190, 4175, 4180),
        (4185, 4190, 4175, 4180), (4210, 4220, 4205, 4215),
        (4215, 4232, 4212, 4230), (4220, 4222, 4218, 4220),
    ]
    frame = pd.DataFrame(
        {k: [float(r[i]) for r in rows] for i, k in
         enumerate(["open", "high", "low", "close"])})
    disp = {"fvg": {"top": 4228.0, "bottom": 4215.0,
                    "ce": 4221.5, "bar_pos": 11}}
    return frame, disp


def test_confirmation_fabricated_frame_and_dress():
    frame, disp = _conf_frame()
    verdict = evaluate_confirmation(
        frame, displacement=disp, direction=1, atr=10.0)
    assert verdict.decision == "confirm"
    # Stored bars shifted claim: judged stored, still confirm
    # at the stored geometry (never the shifted claim).
    verdict = evaluate_confirmation(
        _fab(frame), displacement=disp, direction=1, atr=10.0)
    assert verdict.decision == "confirm"
    assert verdict.break_price == 4230.0
    # Lying-key-only FVG top fabricates no sane band.
    fvg = _lying_key({"bottom": 4215.0, "ce": 4221.5,
                      "bar_pos": 11}, "top", 4228.0)
    verdict = evaluate_confirmation(
        frame, displacement={"fvg": fvg}, direction=1, atr=10.0)
    assert verdict.decision == "invalid"
    # ATR stored 10 claiming 1000 via Fraction numerator:
    # overlap/missed distances judged stored.
    verdict = evaluate_confirmation(
        frame, displacement=disp, direction=1,
        atr=LFr(10, 1, 1000))
    assert verdict.decision == "confirm"
    assert verdict.overlap_atr == 0.2


# --------------------------------------------------------------- next bar
def _next_bar(bar=None, **kw):
    bar = bar if bar is not None else {
        "open": 103.0, "high": 105.2, "low": 102.8,
        "close": 105.0, "volume_ratio": 2.0}
    base = {"edge": 102.0, "breakout_dir": 1, "atr": 10.0,
            "fvg": {"top": 102.0, "bottom": 98.0}}
    base.update(kw)
    return decide_next_bar({"score": 55.0}, bar, **base)


def test_nextbar_lying_keys_fraction_exact_missed():
    assert _next_bar().decision == "institutional"
    # Lying-key-only bar fabricates no near close.
    bar = {"volume_ratio": 2.0}
    for key, val in (("open", 103.0), ("high", 105.2),
                     ("low", 102.8), ("close", 105.0)):
        bar = _lying_key(bar, key, val)
    verdict = _next_bar(bar=bar)
    assert verdict.decision == "invalidate"
    # ATR stored 10 claiming 1000 cannot shrink missed dist.
    runaway = {"open": 115.0, "high": 116.0, "low": 114.0,
               "close": 115.5, "volume_ratio": 2.0}
    assert _next_bar(bar=runaway,
                     atr=LFr(10, 1, 1000)).decision \
        == "invalidate"
    # Exact close a hair beyond 1.0 ATR from FVG: missed,
    # not rounded onto the boundary into institutional.
    bar = {"open": 110.0, "high": 112.2, "low": 109.8,
           "close": Decimal("112.00000000000000001"),
           "volume_ratio": 2.0}
    verdict = _next_bar(bar=bar)
    assert verdict.decision == "invalidate"
    assert verdict.reason == "missed"
    # Respelled killzone is not the killzone (geo6 pin).
    assert is_high_vol(10.0, 10.0,
                       session_killzone="ny_killzone\u200b") is False
    assert is_high_vol(10.0, 10.0,
                       session_killzone="junk") is False


# ------------------------------------------------------------- hot scalp
def _hs_plan(**kw):
    base = {"hierarchy_prices": [3800.0, 3850.0], "direction": 1,
            "entry_mid": 3700.0, "spread": 0.4, "stop": 3680.0,
            "cfg": HotScalpConfig()}
    base.update(kw)
    return _plan_targets(**base)


def test_hot_scalp_real_and_fraction_dress_blocked():
    assert _hs_plan()["planned_objective"] == 3800.0
    # numbers.Real virtual dress: stored spread/hierarchy/
    # direction/entry claiming benign values never plan.
    assert _hs_plan(spread=LReal(500.0, 0.4))[
        "planned_objective"] is None
    assert _hs_plan(hierarchy_prices=[LReal(3710.0, 3800.0)])[
        "planned_objective"] is None
    assert _hs_plan(direction=LReal(999.0, 1.0))[
        "planned_objective"] is None
    assert _hs_plan(entry_mid=LReal(3790.0, 3700.0))[
        "planned_objective"] != 3800.0
    # Fraction numerator claims judged stored.
    assert _hs_plan(spread=LFr(500, 1, 2, 5))[
        "planned_objective"] is None
    assert _hs_plan(hierarchy_prices=[LFr(3710, 1, 3800)])[
        "planned_objective"] is None


def test_hot_scalp_lying_anchor_keys_and_fab_frame():
    anchor = {"price": 3800.0, "swing_ts": None}
    anchor = _lying_key(anchor, "timeframe", "M15")
    anchor = _lying_key(anchor, "source", "m15_swing_high")
    plan = _hs_plan(hierarchy_prices=[3800.0],
                    leg_kinds=["htf_anchor"],
                    htf_objective=anchor)
    assert plan["planned_objective"] is None
    # Fabricated columns invent no objective from a flat frame.
    rows = [(100.0, 101.0, 99.0, 100.0)] * 20
    flat = pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})
    assert _target_hierarchy(flat, 1, 98.0, 102.0, atr=1.0) == []
    assert _target_hierarchy(_fab(flat), 1, 98.0, 102.0,
                             atr=1.0) == []


# ------------------------------------------------------- composed rehearsal
def test_composed_honest_fill_far_rest_forged_twin_cannot_fill():
    # Honest at-level fills; honest far rests named limit.
    assert _sel(price=3700.0)[0] == "market"
    kind, level, why = _sel()
    assert (kind, level) == ("limit", 3700.0) and "chase cap" in why
    # Forged twin: every geo7 dress at once on the far price.
    zone = _lying_key({"top": 3900.0}, "bottom", 3600.0)
    kind, level, why = select_order_type(
        direction=1, price=LFr(3800, 1, 3700),
        entry_ref=Decimal(3700), atr=LFr(10, 1, 1000),
        intent_family="market", zone=zone)
    assert kind in ("limit", "invalid") and kind != "market"
    # Do-not-chase verdict respelled still binds the gate.
    assert confirmation_gate_action(
        "missed\u0301", direction=1, verdict_direction=1)[0] \
        == "dead"


def test_exact_boundary_entry_confirmation_hot_floor():
    # Entry: exact FVG top a hair farther puts dist_edge a
    # hair over 0.25 ATR — limit, not rounded-onto market.
    fvg = {"top": Decimal("99.6999999999999999"),
           "bottom": 98.0, "ce": 98.85}
    plan = _plan(conf=_conf(fvg=fvg))
    assert plan.entry_type == "limit"
    # Confirmation: exact overlap a hair over 0.5 ATR waits.
    frame, disp = _conf_frame()
    disp = {"fvg": {"top": Decimal("4224.999999999999999"),
                    "bottom": 4215.0, "ce": 4220.0,
                    "bar_pos": 11}}
    verdict = evaluate_confirmation(
        frame, displacement=disp, direction=1, atr=10.0)
    assert verdict.decision == "wait_retracement"
    # Hot scalp: exact net reward a hair under 1.50R floor
    # blocks; ==floor selects.
    geo = {"entry_mid": Decimal(3700), "spread": Decimal("0.4"),
           "stop": Decimal(3680)}
    plan = _hs_plan(
        hierarchy_prices=[Decimal("3730.699999999999999")], **geo)
    assert plan["planned_objective"] is None
    plan = _hs_plan(hierarchy_prices=[Decimal("3730.7")], **geo)
    assert plan["planned_objective"] == 3730.7
