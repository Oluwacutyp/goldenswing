"""Geo9 slice B audit: chase/entry, NEW degenerate shapes.

Beyond geo8 dress: leet/homoglyph/encoded flag+kind+clock
respellings (uppercase confusables, percent/html/unicode
escapes, base64 verdicts), aliased/duplicated bars minting
confirmation, duplicate/non-monotonic frame index, foreign-
scale entry/stop/edge/hierarchy, secret-shaped labels echoed
into reasons/logs, mutation mid-scan through generator
containers, cap-constant dress a hair inside the boundary,
and exact body/wick + zone-band boundaries.  Honest at-level
fills, the owner killzone far rest and inversion stay.
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import numpy as np
import pandas as pd

import goldenswing.execution.mt5 as mt5_mod
from goldenswing.execution.mt5 import select_order_type
from goldenswing.live.confirmation import (
    confirmation_gate_action,
    evaluate_confirmation,
)
from goldenswing.live.entry import evaluate_entry, evaluate_smt
from goldenswing.live.hot_scalp import HotScalpConfig, _plan_targets
from goldenswing.live.manipulation import _lookback_bars, chase_blocked
from goldenswing.live.nextbar import (
    decide_m5_pair,
    decide_next_bar,
    is_high_vol,
)

SECRET = "sk-" + "live-" + "1234567890abcdef"


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0, "entry_ref": 3700.0,
            "atr": 10.0, "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


# ------------------------------------------------- mt5 chase / selection
def test_owner_payloads_and_epsilon_chase_boundary():
    # Killzone far entry: short POI 3719.9 vs price ~3668
    # rests a NAMED retest limit, never a market fill.
    kind, level, why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="market")
    assert (kind, level) == ("limit", 3719.9)
    assert "chase cap" in why
    # Inversion level 3670.7, chase inside the cap: honest
    # continuation market stands.
    kind, _level, _why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3670.7, atr=10.0,
        intent_family="market")
    assert kind == "market"
    # Exactly 0.5xATR markets; a hair beyond in dress rests.
    assert _sel(price=3705.0)[0] == "market"
    assert _sel(price=Decimal("3705.000000000000001"))[0] \
        == "limit"
    assert _sel(price=3705.0,
                atr=Decimal("9.999999999999999"))[0] == "limit"


def test_intent_leet_never_canonicalized_geo6_pin():
    # Geo6 pin kept: respelled intent — leet/encoded/
    # homoglyph, limit or market — never canonicalizes
    # into a thesis; it is corrupt, never a market chase.
    for intent in ("l1mit", "lim1t", "l%69mit", "LIMIT",
                   "lіmit", "m4rket", "mark3t", "m%61rket",
                   "MARKET"):
        kind, _level, _why = select_order_type(
            direction=-1, price=3668.0, entry_ref=3719.9,
            atr=10.0, intent_family=intent)
        assert kind == "invalid", intent
    assert _sel(price=3700.0)[0] == "market"  # honest exact
    kind, level, _ = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9,
        atr=10.0, intent_family="limit")
    assert (kind, level) == ("limit", 3719.9)


def test_foreign_scale_entry_and_zone_refused_named():
    # Entry a factor-100 off the price scale rests no absurd
    # limit/stop; it is corrupt scale, named.
    kind, level, why = _sel(price=3668.0, entry_ref=37.199)
    assert (kind, level) == ("invalid", 0.0)
    assert "scale" in why
    kind, level, why = _sel(price=3668.0, entry_ref=371990.0,
                            intent_family="limit")
    assert (kind, level) == ("invalid", 0.0) and "scale" in why
    # Foreign-scale zone band cannot vacate the zone-failed
    # check into an at-level market.
    kind, _level, why = _sel(
        price=3700.0, intent_family="limit",
        zone={"bottom": 36.0, "top": 37.0})
    assert kind == "invalid" and "scale" in why
    # Honest zone still markets at the level.
    assert _sel(price=3700.0, intent_family="limit",
                zone={"bottom": 3690.0, "top": 3710.0})[0] \
        == "market"


def test_cap_constant_dress_hair_inside_boundary():
    # Cap constant mutated to dress a hair UNDER 0.50: float
    # rounding restored 0.50 and marketed at exactly 0.5xATR.
    orig = mt5_mod._MARKET_CHASE_CAP_ATR
    try:
        mt5_mod._MARKET_CHASE_CAP_ATR = Decimal(
            "0.49999999999999999")
        assert _sel(price=3705.0)[0] == "limit"
        mt5_mod._MARKET_CHASE_CAP_ATR = Decimal(
            "0.50000000000000001")  # looser dress: canonical
        assert _sel(price=3705.0)[0] == "market"
        assert _sel(price=3705.1)[0] == "limit"
    finally:
        mt5_mod._MARKET_CHASE_CAP_ATR = orig
    # At-level tolerance dress a hair under 0.25: price a
    # hair outside the stored tolerance is a stop, not an
    # at-level market rounded onto the tolerance.
    orig = mt5_mod._AT_LEVEL_ATR
    try:
        mt5_mod._AT_LEVEL_ATR = Decimal("0.24999999999999999")
        assert _sel(price=3697.5, intent_family="limit")[0] \
            == "stop"
    finally:
        mt5_mod._AT_LEVEL_ATR = orig
    assert _sel(price=3697.5, intent_family="limit")[0] \
        == "market"


def test_secret_shaped_labels_never_echoed_mt5():
    _kind, _level, why = _sel(price=3700.0, chase_skip_atr=SECRET)
    assert SECRET not in why
    _kind, _level, why = _sel(direction=SECRET, price=3700.0)
    assert SECRET not in why


# ------------------------------------------------------- verdict spelling
def test_gate_leet_encoded_homoglyph_verdicts_bind():
    for verdict in ("m1ssed", "miss3d", "mi$$ed", "miss%65d",
                    "miss&#101;d", r"miss\u0065d", "bWlzc2Vk",
                    "MISSЕD",  # Cyrillic capital IE
                    "inv4l1d", "st4l3", "m1t1g4t3d"):
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "dead", verdict
    for verdict in ("w41t_r3tr4c3m3nt", "wait%5fstructure",
                    "c0mpl3x_pullb4ck"):
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "wait", verdict
    # Honest confirm / unknown still proceed.
    assert confirmation_gate_action(
        "confirm", direction=1, verdict_direction=1)[0] \
        == "proceed"
    assert confirmation_gate_action(
        "something_new", direction=1, verdict_direction=1)[0] \
        == "proceed"


def _entry_frame(close, index=None):
    rows = [(100.0, 101.0, 99.0, 100.0)] * 9 + [
        (close, close + 0.5, close - 0.5, close)]
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])},
        index=index)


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
        frame if frame is not None else _entry_frame(close),
        **base)


def test_entry_leet_flag_tier_and_decision_bind():
    assert _plan().size_mult == 1.0
    plan = _plan(conf=_conf(flags=["c0mpl3x_pullb4ck"]))
    assert plan.valid and plan.size_mult == 0.9
    plan = _plan(zone={"tier": "M1N0R", "tf": "H1",
                       "level": 100.0})
    assert plan.valid and plan.size_mult == 0.5
    plan = _plan(risk_tier="R3D")
    assert plan.valid and plan.size_mult == 0.5
    plan = _plan(conf=_conf(decision="m1ssed"))
    assert not plan.valid and "missed" in plan.invalid_reason


def test_entry_secret_labels_never_echoed():
    plan = _plan(zone={"tier": "MAJOR", "tf": SECRET,
                       "level": 100.0})
    assert plan.valid and SECRET not in plan.log
    plan = _plan(conf=_conf(kind=SECRET))
    assert SECRET not in plan.log
    plan = _plan(displacement={"strength": SECRET,
                               "move_atr": 1.0})
    assert SECRET not in plan.log


def test_entry_flags_generator_mutation_mid_scan():
    # Flags generator mutates the shared FVG-top Fraction
    # pair mid-scan: geometry judged is the snapshot taken
    # before the container ran, never the mutated claim.
    top = Fraction(200, 1)

    def flag_gen():
        object.__setattr__(top, "_numerator", 102)
        yield "x"

    conf = _conf(flags=flag_gen(),
                 fvg={"top": top, "bottom": 98.0, "ce": 100.0})
    plan = _plan(conf=conf)
    # Snapshot top=200: close 102.2 is >0.25 ATR from both
    # edges -> resting limit, never the mutated market.
    assert plan.valid and plan.entry_type == "limit"


def test_duplicate_and_future_bar_index_refused():
    # Duplicated last-bar timestamp: one bar counted twice
    # mints the market confirm-close.
    idx = list(range(10))
    idx[-1] = idx[-2]
    plan = _plan(frame=_entry_frame(102.2, index=idx))
    assert not plan.valid and plan.entry_type != "market"
    # Non-monotonic index (a future bar spliced in) likewise.
    idx = list(range(10))
    idx[-1] = 99
    idx[-2] = 100
    plan = _plan(frame=_entry_frame(102.2, index=idx))
    assert not plan.valid
    # Honest monotonic frame still plans market.
    assert _plan().entry_type == "market"
    # Confirmation on a duplicated-index frame is invalid,
    # never a confirm minted by the doubled bar.
    rows = [(100.0, 100.5, 99.5, 100.0)] * 30
    idx = list(range(30))
    idx[-1] = idx[-2]
    frame = pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])},
        index=idx)
    verdict = evaluate_confirmation(
        frame,
        displacement={"fvg": {"top": 102.0, "bottom": 98.0,
                              "bar_pos": 10}},
        direction=1, atr=10.0)
    assert verdict.decision == "invalid"
    # Foreign-scale FVG vs the frame closes is invalid.
    verdict = evaluate_confirmation(
        _entry_frame(100.0),
        displacement={"fvg": {"top": 1.02, "bottom": 0.98,
                              "bar_pos": 5}},
        direction=1, atr=0.1)
    assert verdict.decision == "invalid"


def test_smt_aliased_frame_counts_once():
    pts = [100, 102, 101, 104, 102, 106, 103, 108, 104, 110, 105]
    closes = []
    for a, b in zip(pts, pts[1:]):  # noqa: RUF007
        closes += [a + (b - a) * i / 5 for i in range(5)]
    closes.append(pts[-1])
    rows = [(c, c + 0.05, c - 0.05, c) for c in closes]
    df = pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})
    # Same frame object as DXY and silver: one identity,
    # counted once — the DXY fail is not cancelled by its
    # own alias passing as silver.
    out = evaluate_smt(1, dxy_frame=df, silver_frame=df)
    assert out["status"] == "fail" and out["score_adj"] == -10.0
    assert evaluate_smt(1, silver_frame=df)["score_adj"] == 10.0


# ------------------------------------------------------------- next bar
def _next_bar(bar=None, **kw):
    bar = bar if bar is not None else {
        "open": 103.0, "high": 105.2, "low": 102.8,
        "close": 105.0, "volume_ratio": 2.0}
    base = {"edge": 102.0, "breakout_dir": 1, "atr": 10.0,
            "fvg": {"top": 102.0, "bottom": 98.0}}
    base.update(kw)
    return decide_next_bar({"score": 55.0}, bar, **base)


def test_nextbar_aliased_pair_and_foreign_scale():
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0}
    # The same bar object twice is ONE bar: it cannot agree
    # with itself into institutional.
    out = decide_m5_pair({"score": 55.0}, bar, bar, edge=102.0,
                         breakout_dir=1, atr=10.0,
                         fvg={"top": 102.0, "bottom": 98.0})
    assert out.decision != "institutional"
    # Two distinct honest bars still agree.
    out = decide_m5_pair({"score": 55.0}, dict(bar), dict(bar),
                         edge=102.0, breakout_dir=1, atr=10.0,
                         fvg={"top": 102.0, "bottom": 98.0})
    assert out.decision == "institutional"
    # Same timestamp on both bars: duplicated bar, no pair.
    stamped = dict(bar, ts="2026-01-04T17:00:00Z")
    out = decide_m5_pair({"score": 55.0}, stamped, dict(stamped),
                         edge=102.0, breakout_dir=1, atr=10.0,
                         fvg={"top": 102.0, "bottom": 98.0})
    assert out.decision != "institutional"
    # Foreign-scale edge mints no institutional close-beyond.
    out = decide_next_bar(
        {"score": 55.0},
        {"open": 3660.0, "high": 3672.0, "low": 3659.0,
         "close": 3670.0, "volume_ratio": 2.0},
        edge=36.68, breakout_dir=1, atr=10.0)
    assert out.decision == "invalidate"
    assert _next_bar().decision == "institutional"


def test_nextbar_exact_body_wick_and_high_vol():
    # Exact body/wick a hair under 1.2 in dress at gold
    # scale: float wick arithmetic rounds it onto the
    # confirm floor into institutional.
    bar = {"open": Decimal(3703),
           "high": Decimal("3706.4666666666666666667"),
           "low": Decimal("3702.8"), "close": Decimal(3705),
           "volume_ratio": 2.0}
    out = decide_next_bar({"score": 55.0}, bar, edge=3702.0,
                          breakout_dir=1, atr=10.0)
    assert out.decision != "institutional"
    # High-vol exact boundary: ==1.5x honest False, a hair
    # over in dress True, leet killzone binds.
    assert is_high_vol(15.0, 10.0) is False
    assert is_high_vol(Decimal("15.000000000000001"), 10.0) \
        is True
    # Geo6 pin kept: respelled killzone is not the killzone.
    assert is_high_vol(10.0, 10.0,
                       session_killzone="ny_killz0ne") is False
    assert is_high_vol(10.0, 10.0,
                       session_killzone="ny_killzone") is True
    assert is_high_vol(10.0, 10.0,
                       session_killzone="london") is False


# ---------------------------------------------------------- manipulation
def _manip_df(rows, filler=0):
    rows = rows + [(101.5, 102.0, 101.0, 101.8)] * filler
    idx = pd.date_range("2026-01-04 17:00", periods=len(rows),
                        freq="h", tz="UTC")
    return pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])},
        index=idx), idx


def test_manipulation_clock_leet_homoglyph_encoded():
    for tf, bars in (("Ml5", 32), ("M1S", 32), ("М15", 32),
                     ("M%31%35", 32), ("Hl", 8), ("M5", 96),
                     ("15m", 32)):
        assert _lookback_bars(tf) == bars, tf
    off = [(100.0, 100.5, 99.5, 100.0)] * 7
    asia = [(101.0, 102.0, 100.0, 101.0)] * 7
    rows = off + asia + [(101.0, 103.5, 101.0, 101.5),
                         (101.5, 102.0, 101.0, 101.8)]
    df, _idx = _manip_df(rows, filler=20)
    # Leet clock must not shrink the M5 lookback and age
    # out the failed test.
    assert chase_blocked(df, 1, 103.0, 1.0, tf="Ml5")[0] is True
    # Foreign-scale entry cannot slip the chase check.
    blocked, why = chase_blocked(df, 1, 1.03, 1.0, tf="M5")
    assert blocked is True and "scale" in why


def test_manipulation_duplicated_break_bar_no_hold():
    off = [(100.0, 100.5, 99.5, 100.0)] * 7
    asia = [(101.0, 102.0, 100.0, 101.0)] * 7
    sweep = (101.0, 103.5, 101.0, 101.5)   # sweep-fail asia high
    brk = (102.5, 103.6, 102.4, 103.5)     # break close, body 1.0
    rows = off + asia + [sweep, brk, brk]
    df, idx = _manip_df(rows)
    # Honest distinct hold bar: confirmed break lifts block.
    assert chase_blocked(df, 1, 103.8, 1.0, tf="M5")[0] is False
    # The hold bar is the break bar duplicated (same
    # timestamp): one bar cannot hold itself — block stands.
    idx2 = list(idx)
    idx2[-1] = idx2[-2]
    df2 = df.copy()
    df2.index = idx2
    assert chase_blocked(df2, 1, 103.8, 1.0, tf="M5")[0] is True


# ------------------------------------------------------------- hot scalp
def _hs_plan(**kw):
    base = {"hierarchy_prices": [3731.0, 3800.0], "direction": 1,
            "entry_mid": 3700.0, "spread": 0.4, "stop": 3680.0,
            "cfg": HotScalpConfig()}
    base.update(kw)
    return _plan_targets(**base)


def test_hot_kind_leet_anchor_and_foreign_hierarchy():
    anchor = {"price": 3800.0, "timeframe": "M15",
              "source": "m15_swing_high", "swing_ts": None}
    # Leet kind binds as the anchor: M5 leg never selects.
    plan = _hs_plan(leg_kinds=["m5", "htf_anch0r"],
                    htf_objective=anchor)
    assert plan["planned_objective"] == 3800.0
    # Leet timeframe/source provenance binds the same way.
    plan = _hs_plan(
        leg_kinds=["m5", "htf_anchor"],
        htf_objective={"price": 3800.0, "timeframe": "Ml5",
                       "source": "m15_sw1ng_h1gh",
                       "swing_ts": None})
    assert plan["planned_objective"] == 3800.0
    # Foreign-scale hierarchy objective never selects.
    plan = _hs_plan(hierarchy_prices=[371990.0])
    assert plan["planned_objective"] is None
    plan = _hs_plan(hierarchy_prices=[37.31])
    assert plan["planned_objective"] is None
    # Secret-shaped swing_ts never rides out on the anchor.
    plan = _hs_plan(leg_kinds=["m5", "htf_anchor"],
                    htf_objective=dict(anchor, swing_ts=SECRET))
    assert SECRET not in str(plan)


def test_hot_hierarchy_generator_mutation_mid_scan():
    # Hierarchy generator mutates the shared stop Fraction
    # pair mid-scan: risk judged is the snapshot stop.
    stop = Fraction(3680, 1)

    def hier_gen():
        yield 3710.0
        object.__setattr__(stop, "_numerator", 3699)

    plan = _hs_plan(hierarchy_prices=hier_gen(), stop=stop)
    # Snapshot stop 3680: risk 20.2, the 3710 leg pays
    # ~0.48R net, below the 1.50R floor — blocked.  The
    # mutated stop 3699 (risk 1.2) would mint it selected.
    assert plan["planned_objective"] is None
    assert abs(plan["risk"] - 20.2) < 1e-9


# ------------------------------------------------------- composed rehearsal
def test_composed_honest_vs_forged_twin_geo9():
    # Honest: at-level fill + far rest + entry market plan.
    assert _sel(price=3700.0)[0] == "market"
    kind, level, _why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="limit")
    assert (kind, level) == ("limit", 3719.9)
    assert _plan().valid and _plan().entry_type == "market"
    # Forged twin: leet missed + aliased M5 bar + foreign
    # edge + duplicated index cannot mint any fill.
    assert confirmation_gate_action(
        "m1ssed", direction=1, verdict_direction=1)[0] == "dead"
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0}
    assert decide_m5_pair(
        {"score": 55.0}, bar, bar, edge=102.0, breakout_dir=1,
        atr=10.0, fvg={"top": 102.0, "bottom": 98.0}
    ).decision != "institutional"
    idx = list(range(10))
    idx[-1] = idx[-2]
    plan = _plan(conf=_conf(decision="m1ssed"),
                 frame=_entry_frame(102.2, index=idx))
    assert not plan.valid and plan.entry_type != "market"
    assert np.True_ is not None  # numpy dress import pin
