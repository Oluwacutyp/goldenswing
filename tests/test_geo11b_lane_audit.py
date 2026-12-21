"""Geo11 slice B audit: chase/entry, NEW degenerate shapes.

Beyond geo10 compound/synonym/plural/reversed/small-caps
protective vocab, direction/kind synonyms, callback TOCTOU
snapshot, Decimal/Fraction hair-over 0.5xATR, truncation /
dissent, secret dress, foreign-scale beside entry and
restore/config shapes: plain-English protective phrases,
nested-wrapper verdicts/flags/levels, direction dissent
under plain synonym keys (side/bias/...), synonym/nested
thickness and FVG/sweep/anchor evidence, corrupt huge-int
urgency, duplicate bar_index, unconfirmed-candle and
foreign entry/trigger/chase dissent on the attempt, bare /
word clock dress, and secret-synonym dress.  Honest
at-level fills, the owner killzone far rest, inversion and
manual-short adverse geometry stay.
"""
from __future__ import annotations

import pandas as pd

from goldenswing.execution.mt5 import select_order_type
from goldenswing.live.confirmation import (
    confirmation_gate_action,
    evaluate_confirmation,
)
from goldenswing.live.entry import evaluate_entry
from goldenswing.live.hot_scalp import HotScalpConfig, _plan_targets
from goldenswing.live.manipulation import _lookback_bars, chase_blocked
from goldenswing.live.nextbar import decide_m5_pair


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0, "entry_ref": 3700.0,
            "atr": 10.0, "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


# ------------------------------------------------- mt5 chase / selection
def test_owner_pins_and_synonym_thickness_and_zone_dissent():
    kind, level, why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="market")
    assert (kind, level) == ("limit", 3719.9)
    assert "chase cap" in why
    assert select_order_type(
        direction=-1, price=3668.0, entry_ref=3670.7, atr=10.0,
        intent_family="market")[0] == "market"
    assert _sel(price=3700.0)[0] == "market"
    # Manual SHORT ~3700, price adverse 3718: never a market
    # fill at the adverse price (resting stop geometry).
    kind, level, _why = select_order_type(
        direction=-1, price=3718.0, entry_ref=3700.0, atr=10.0,
        intent_family="market")
    assert (kind, level) == ("stop", 3700.0)
    # Thickness evidence under plain synonym / nested keys
    # binds the downgrade; far synonym evidence stays market.
    for profile in ({"poc_price": 3700.0, "high_vol_nodes": []},
                    {"point_of_control": 3700.0},
                    {"poc": 3900.0, "nodes": [3700.0]},
                    {"poc": 3900.0,
                     "high_volume_nodes": [3700.0]},
                    {"poc": 3900.0, "volume_nodes": [3700.0]},
                    {"profile": {"poc": 3700.0}},
                    {"poc": 3900.0, "retest_level": 3700.0}):
        assert _sel(price=3700.0, intent_family="limit",
                    urgency=50.0, profile=profile)[0] \
            == "limit", profile
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0,
                profile={"poc_price": 3900.0,
                         "nodes": [3800.0]})[0] == "market"
    # Corrupt / huge-int urgency cannot prove not-thick:
    # the thick level rests, never markets on junk urgency.
    for urgency in (10 ** 400, "50", {"urgency": 50.0}):
        assert _sel(price=3700.0, intent_family="limit",
                    urgency=urgency,
                    profile={"poc": 3700.0,
                             "high_vol_nodes": []})[0] \
            == "limit", urgency
    # Honest high urgency at the thick level still markets.
    assert _sel(price=3700.0, intent_family="limit",
                urgency=90.0,
                profile={"poc": 3700.0,
                         "high_vol_nodes": []})[0] == "market"
    # Zone carrying a dissenting plain-English entry level
    # beside the valid band is corrupt geometry, no order.
    for key in ("entry_price", "limit_price", "trigger_price",
                "retest_level"):
        zone = {"bottom": 3650.0, "top": 3710.0, key: 3800.0}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "invalid", key
    # A synonym level agreeing with entry_ref is honest.
    zone = {"bottom": 3650.0, "top": 3710.0,
            "entry_price": 3700.0}
    assert select_order_type(
        direction=1, price=3660.0, entry_ref=3700.0, atr=10.0,
        zone=zone)[0] == "stop"


# ------------------------------------------------------- verdict spelling
def test_gate_plain_english_and_nested_wrappers():
    dead = ["price ran away", "too late", "chase", "run away",
            "entry gone", "gone", "no confirmation",
            "unconfirmed", "confirmation failed",
            "failed confirmation", "confirmation_candle failed",
            "do not enter", "no entry"]
    for verdict in dead:
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "dead", verdict
    wait = ["wait for retest", "awaiting retest",
            "retest pending", "wait", "hold", "pending",
            "retest", "wait for pullback",
            "awaiting confirmation candle"]
    for verdict in wait:
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "wait", verdict
    # Nested wrappers carry the verdict they wrap.
    for verdict in (["missed"], ("missed",), {"missed"},
                    {"decision": "missed"},
                    {"verdict": "too late"},
                    {"status": "wait for retest"},
                    {"confirmation": {"decision": "missed"}},
                    [["missed"]]):
        want = "wait" if "retest" in str(verdict) else "dead"
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == want, verdict
    # Honest confirm / genuinely unknown still proceed.
    for verdict in ("confirm", "something_new", ["confirm"]):
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "proceed", verdict


def _entry_frame(close=102.2):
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


def _plan(conf=None, **kw):
    base = {"confirmation": conf if conf is not None else _conf(),
            "displacement": {}, "sweep": {"wick": 95.0},
            "direction": 1, "atr": 10.0}
    base.update(kw)
    return evaluate_entry(_entry_frame(), **base)


def test_entry_synonym_direction_and_nested_dissent():
    assert _plan().valid and _plan().entry_type == "market"
    # Direction dissent under plain synonym keys, everywhere
    # direction evidence rides.
    for key in ("side", "bias", "trade_direction",
                "signal_direction", "order_side"):
        assert not _plan(conf=_conf(**{key: -1})).valid, key
        assert not _plan(displacement={key: -1}).valid, key
        assert not _plan(
            sweep={"wick": 95.0, key: -1}).valid, key
        fvg = {"top": 102.0, "bottom": 98.0, "ce": 100.0,
               key: -1}
        assert not _plan(conf=_conf(fvg=fvg)).valid, key
        assert not _plan(zone={"tier": "MAJOR", "tf": "H1",
                               "level": 100.0,
                               key: -1}).valid, key
    # Same-side synonym evidence still plans.
    assert _plan(conf=_conf(side=1),
                 displacement={"bias": "long"},
                 sweep={"wick": 95.0, "side": 1}).valid
    # Verdict dissent beside the decision / in the kind /
    # nested in flags / as bare flag text binds.
    assert not _plan(conf=_conf(decision="confirm",
                                verdict="missed")).valid
    assert not _plan(conf=_conf(status="too late")).valid
    assert not _plan(conf=_conf(kind="missed")).valid
    assert not _plan(
        displacement={"decision": "missed"}).valid
    for flags in ([["missed"]], [{"flag": "missed"}],
                  {"missed"}, "missed", [["complex_pullback"]]):
        plan = _plan(conf=_conf(flags=flags))
        if "complex" in str(flags):
            assert plan.valid and plan.size_mult == 0.9, flags
        else:
            assert not plan.valid, flags
    # Plain-English decision binds as its verdict.
    assert not _plan(conf=_conf(decision="too late")).valid
    assert not _plan(
        conf=_conf(decision="wait for retest")).valid


def test_entry_synonym_geometry_and_nested_levels():
    # FVG spelled with synonym/nested keys only is corrupt
    # geometry, never a degenerate band at the close.
    for fvg in ({"high": 102.0, "low": 98.0, "mid": 100.0},
                {"upper": 102.0, "lower": 98.0, "ce": 100.0},
                {"fvg": {"top": 102.0, "bottom": 98.0,
                         "ce": 100.0}},
                {"top": 102.0, "bottom": 98.0,
                 "entry_price": 9999.0},
                {"top": 102.0, "bottom": 98.0, "ce": 100.0,
                 "retest_level": 9999.0}):
        assert not _plan(conf=_conf(fvg=fvg)).valid, fvg
    # Sweep synonym extreme foreign beside the wick, and a
    # sweep with only synonym anchors, never plan blind.
    assert not _plan(
        sweep={"wick": 95.0, "extreme": 1000.0}).valid
    assert not _plan(sweep={"wick": 95.0, "low": 1000.0}).valid
    assert not _plan(sweep={"low": 95.0}).valid
    assert not _plan(sweep={"sweep": {"wick": 95.0}}).valid
    # Nested opposite levels bind the R:R cap.
    assert not _plan(opposite_levels=[[110.0]]).valid
    assert not _plan(
        opposite_levels=[{"price": 110.0}]).valid
    assert not _plan(
        opposite_levels=[{"level": 110.0}]).valid
    # Honest far nested level still plans.
    assert _plan(opposite_levels=[[140.0]]).valid


def test_confirmation_synonym_dissent():
    rows = [(100.0, 100.5, 99.5, 100.0)] * 30
    frame = pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})
    honest = {"fvg": {"top": 102.0, "bottom": 98.0,
                      "bar_pos": 10}}
    assert evaluate_confirmation(
        frame, displacement=honest, direction=1,
        atr=10.0).decision == "wait_structure"
    for disp in (
            dict(honest, side=-1),
            dict(honest, bias="short"),
            {"fvg": dict(honest["fvg"], side=-1)},
            dict(honest, decision="missed"),
            dict(honest, verdict="too late"),
            dict(honest, confirmation_candle=False)):
        verdict = evaluate_confirmation(
            frame, displacement=disp, direction=1, atr=10.0)
        assert verdict.decision == "invalid", disp


# ------------------------------------------------------------- next bar
def test_nextbar_synonym_nested_dissent_and_duplicate_index():
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0}
    kwargs = {"edge": 102.0, "breakout_dir": 1, "atr": 10.0,
              "fvg": {"top": 102.0, "bottom": 98.0}}

    def pair(attempt, b1=None, b2=None):
        return decide_m5_pair(
            attempt, b1 if b1 is not None else dict(bar),
            b2 if b2 is not None else dict(bar),
            **kwargs).decision

    assert pair({"score": 55.0}) == "institutional"
    for attempt in ({"score": 55.0, "side": -1},
                    {"score": 55.0, "bias": "short"},
                    {"score": 55.0, "decision": ["missed"]},
                    {"score": 55.0, "state": "too late"},
                    {"score": 55.0,
                     "confirmation_candle": False},
                    {"score": 55.0, "confirmed": False},
                    {"score": 55.0, "entry_price": 9999.0},
                    {"score": 55.0, "trigger_price": 9999.0},
                    {"score": 55.0, "chase_distance": 9999.0},
                    {"score": 55.0, "retest_level": 9999.0}):
        assert pair(attempt) != "institutional", attempt
    # Bar-carried dissent: synonym side / close spelling
    # disagreeing with the judged close.
    assert pair({"score": 55.0},
                b2=dict(bar, side=-1)) != "institutional"
    assert pair({"score": 55.0},
                b2=dict(bar, close_price=90.0)) \
        != "institutional"
    # Same bar_index is one bar counted twice.
    dup = dict(bar, bar_index=5)
    assert pair({"score": 55.0}, b1=dict(dup),
                b2=dict(dup)) != "institutional"
    # Distinct indices still agree.
    assert pair({"score": 55.0}, b1=dict(bar, bar_index=5),
                b2=dict(bar, bar_index=6)) == "institutional"


# ------------------------------------------------- manipulation / hot
def test_clock_plain_dress_and_hot_anchor_dissent():
    assert _lookback_bars("15") == 32
    assert _lookback_bars("5") == 96
    assert _lookback_bars("five-min") == 96
    assert _lookback_bars("fifteen-min") == 32
    assert _lookback_bars("M15") == 32
    assert _lookback_bars("H1") == 8

    def hs(**kw):
        base = {"hierarchy_prices": [3731.0, 3800.0],
                "direction": 1, "entry_mid": 3700.0,
                "spread": 0.4, "stop": 3680.0,
                "cfg": HotScalpConfig()}
        base.update(kw)
        return _plan_targets(**base)["planned_objective"]

    anchor = {"price": 3800.0, "timeframe": "M15",
              "source": "m15_swing_high", "swing_ts": None}
    assert hs(leg_kinds=["m5", "htf_anchor"],
              htf_objective=anchor) == 3800.0
    for bad in (dict(anchor, side=-1), dict(anchor, bias=-1),
                dict(anchor, entry_price=3900.0),
                dict(anchor, trigger_price=3900.0),
                dict(anchor, confirmation_candle=False)):
        assert hs(leg_kinds=["m5", "htf_anchor"],
                  htf_objective=bad) is None, bad


# ------------------------------------------------------------- secret dress
SECRETS = [
    "passphrase is hunter2secret", "otp=123456789",
    "pin=123456", "mnemonic=alpha bravo charlie",
    "seed phrase is alpha bravo", "ssh_key=abc123456789",
    "login_code=123456789", "jwt=eyJhbGciOiJIUzI1NiJ9.x.y",
    "passcode is 123456789", "recovery_code=abc123456789",
]


def test_secret_synonyms_never_echoed():
    for secret in SECRETS:
        _kind, _level, why = _sel(direction=secret,
                                  price=3700.0)
        assert secret not in why, secret
        plan = _plan(zone={"tier": "MAJOR", "tf": secret,
                           "level": 100.0})
        assert secret not in plan.log, secret
        anchor = {"price": 3800.0, "timeframe": "M15",
                  "source": "m15_swing_high",
                  "swing_ts": secret}
        plan_hs = _plan_targets(
            hierarchy_prices=[3731.0, 3800.0], direction=1,
            entry_mid=3700.0, spread=0.4, stop=3680.0,
            cfg=HotScalpConfig(), leg_kinds=["m5", "htf_anchor"],
            htf_objective=anchor)
        assert secret not in str(plan_hs), secret
        blocked, why = chase_blocked(
            _entry_frame(), secret, 103.0, 1.0, tf="M5")
        assert blocked is True and secret not in why, secret


# ------------------------------------------------------- composed rehearsal
def test_composed_honest_vs_forged_twin_geo11():
    assert _sel(price=3700.0)[0] == "market"
    kind, level, _why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="limit")
    assert (kind, level) == ("limit", 3719.9)
    assert _plan().valid and _plan().entry_type == "market"
    # Forged twin: plain-English dead verdict + synonym-side
    # dissent + nested opposite level mints no fill anywhere.
    assert confirmation_gate_action(
        "too late", direction=1, verdict_direction=1)[0] \
        == "dead"
    assert not _plan(conf=_conf(side=-1, flags=[["missed"]]),
                     opposite_levels=[[110.0]]).valid
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0, "bar_index": 7}
    assert decide_m5_pair(
        {"score": 55.0, "confirmation_candle": False},
        bar, dict(bar), edge=102.0, breakout_dir=1, atr=10.0,
        fvg={"top": 102.0, "bottom": 98.0}
    ).decision != "institutional"
