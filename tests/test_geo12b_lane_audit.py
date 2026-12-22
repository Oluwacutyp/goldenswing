"""Geo12 slice B audit: chase/entry, NEW degenerate shapes.

Beyond geo11 plain-English/synonym/nested dissent: fuller
plain-English PHRASE dissent (chasing the move, entry too
far, missing confirmation candle, negations, stand-aside),
affix/currency twins (usd_entry, entry_usd, chase2,
xau_chase) carrying direction/level/thickness dissent,
generator/set containers carrying dissent, callback
REBINDING of module globals/helpers/constants
mid-judgement, Decimal/Fraction hairs at the 0.5xATR
chase cap, plain-phrase secrets (recovery phrase,
passcode, iban, cvv, otp) leaking, and huge-int crashes
failing closed.  Honest names (session_*, pin_bar,
token_count, fencing_token, sweep_index, planned_targets,
margin_*, currency_*, stop_loss, <redacted>, all 139
registry names), the owner killzone far rest, inversion
and at-level fills survive.
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import pandas as pd

import goldenswing.execution.mt5 as mt5_mod
import goldenswing.live.entry as entry_mod
import goldenswing.live.hot_scalp as hs_mod
from goldenswing.execution.mt5 import select_order_type
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_REGISTRY,
)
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


DEAD_PHRASES = [
    "chasing the move", "entry is too far", "never chase",
    "don't chase", "not confirmed", "no confirm candle",
    "confirmation candle missing", "missing confirmation candle",
    "entry too far", "too far to enter", "chasing price",
    "chase the move", "do not enter now", "never enter",
    "already ran", "already moved", "ran too far",
    "no trigger candle", "trigger missing",
    "no signal candle", "confirmation is missing",
    "without confirmation", "lacking confirmation",
    "left without us", "no confirmation candle",
    "too late to enter", "do not chase",
]
WAIT_PHRASES = [
    "waiting for retest", "needs retest", "need a retest",
    "retest needed", "waiting for confirmation",
    "hold for retest", "stand aside", "sit out", "no trade",
    "skip this", "stay out", "no retest yet",
    "confirmation pending",
]


# ------------------------------------------------- mt5 chase / selection
def test_owner_pins_chase_hairs_and_affix_zone_profile():
    kind, level, why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="market")
    assert (kind, level) == ("limit", 3719.9)
    assert "chase cap" in why
    assert select_order_type(
        direction=-1, price=3668.0, entry_ref=3670.7, atr=10.0,
        intent_family="market")[0] == "market"
    assert _sel(price=3700.0)[0] == "market"
    # Decimal/Fraction hairs at exactly 0.5xATR: a hair over
    # rests the named retest limit, exactly at cap markets.
    for price in (Decimal("3705.0000000000000001"),
                  Fraction(37050000000000000001, 10 ** 16)):
        assert _sel(price=price)[0] == "limit", price
    for price in (Decimal(3705), Fraction(3705),
                  Decimal("3704.9999999999999999")):
        assert _sel(price=price)[0] == "market", price
    assert _sel(price=3705.0,
                atr=Decimal("9.9999999999999999"))[0] == "limit"
    assert _sel(price=3705.0,
                entry_ref=Decimal("3699.9999999999999999"))[0] \
        == "limit"
    # Affix/currency twins in the zone dissent like the plain
    # synonym level; agreeing twins are honest.
    for key in ("usd_entry", "entry_usd", "chase2", "xau_chase",
                "usd_chase", "entry2", "xau_entry", "gold_entry"):
        zone = {"bottom": 3650.0, "top": 3710.0, key: 3800.0}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "invalid", key
        zone = {"bottom": 3650.0, "top": 3710.0, key: 3700.0}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "stop", key
    # Affix thickness evidence binds the downgrade.
    for profile in ({"usd_poc": 3700.0}, {"poc_usd": 3700.0},
                    {"poc2": 3700.0}, {"usd_entry": 3700.0},
                    {"entry_usd": 3700.0},
                    {"poc": 3900.0, "nodes2": [3700.0]},
                    {"poc": 3900.0, "usd_nodes": [3700.0]},
                    {"poc": 3900.0,
                     "high_vol_nodes2": (x for x in [3700.0])},
                    {"poc": 3900.0, "nodes": {3700.0}}):
        assert _sel(price=3700.0, intent_family="limit",
                    urgency=50.0, profile=profile)[0] \
            == "limit", profile
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0,
                profile={"usd_poc": 3900.0})[0] == "market"
    # Honest telemetry keys in zone/profile never dissent.
    zone = {"bottom": 3650.0, "top": 3710.0,
            "session_open": 3800.0, "pin_bar": True,
            "token_count": 42, "sweep_index": 3,
            "currency_usd": "USD", "margin_free": 100.0,
            "stop_loss": 3600.0}
    assert select_order_type(
        direction=1, price=3660.0, entry_ref=3700.0, atr=10.0,
        zone=zone)[0] == "stop"


def test_mt5_nodes_generator_rebinding_helpers():
    orig_num = mt5_mod._chase_num
    orig_exact = mt5_mod._chase_exact
    orig_cap = mt5_mod._MARKET_CHASE_CAP_ATR

    def gen():
        yield 3900.0
        mt5_mod._chase_num = lambda v: 3900.0
        mt5_mod._chase_exact = lambda v: Fraction(3900)
        mt5_mod._MARKET_CHASE_CAP_ATR = 100.0
        yield 3700.0

    try:
        out = _sel(price=3700.0, intent_family="limit",
                   urgency=50.0,
                   profile={"poc": 3900.0,
                            "high_vol_nodes": gen()})
    finally:
        mt5_mod._chase_num = orig_num
        mt5_mod._chase_exact = orig_exact
        mt5_mod._MARKET_CHASE_CAP_ATR = orig_cap
    assert out[0] == "limit"
    assert mt5_mod._chase_num is orig_num


# ------------------------------------------------------- verdict spelling
def test_gate_phrase_negation_and_generator_containers():
    for verdict in DEAD_PHRASES:
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "dead", verdict
    for verdict in WAIT_PHRASES:
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "wait", verdict
    # Generator/set containers carry the dissent they wrap.
    assert confirmation_gate_action(
        (x for x in ["missed"]), direction=1,
        verdict_direction=1)[0] == "dead"
    assert confirmation_gate_action(
        (x for x in ["chasing the move"]), direction=1,
        verdict_direction=1)[0] == "dead"
    assert confirmation_gate_action(
        {"decision": (x for x in ["too late to enter"])},
        direction=1, verdict_direction=1)[0] == "dead"
    assert confirmation_gate_action(
        {"waiting for retest"}, direction=1,
        verdict_direction=1)[0] == "wait"
    # Honest / negated-protective / registry names proceed.
    for verdict in ("confirm", "confirmed",
                    "confirmation candle present", "retest done",
                    "not missed", "not too late", "session_open",
                    "pin_bar", "token_count", "something_new"):
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "proceed", verdict
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert confirmation_gate_action(
            spec.name, direction=1, verdict_direction=1)[0] \
            == "proceed", spec.name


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


def test_entry_phrase_affix_and_containers():
    assert _plan().valid and _plan().entry_type == "market"
    for phrase in DEAD_PHRASES + WAIT_PHRASES:
        assert not _plan(conf=_conf(flags=[phrase])).valid, phrase
        assert not _plan(
            conf=_conf(verdict=phrase)).valid, phrase
    # Affix direction/level twins dissent everywhere plain
    # synonym keys do; agreeing twins plan.
    for key in ("usd_side", "side_usd", "xau_side", "bias2",
                "usd_bias"):
        assert not _plan(conf=_conf(**{key: -1})).valid, key
        assert not _plan(displacement={key: -1}).valid, key
        assert not _plan(
            sweep={"wick": 95.0, key: -1}).valid, key
    for key in ("usd_entry", "entry_usd", "chase2", "xau_chase"):
        fvg = {"top": 102.0, "bottom": 98.0, "ce": 100.0,
               key: 9999.0}
        assert not _plan(conf=_conf(fvg=fvg)).valid, key
        assert not _plan(conf=_conf(**{key: 9999.0})).valid, key
    assert _plan(conf=_conf(usd_side=1),
                 displacement={"bias2": "long"}).valid
    # Generator/set verdict + opposite containers bind.
    assert not _plan(conf=_conf(
        verdict=(x for x in ["chasing the move"]))).valid
    assert not _plan(conf=_conf(flags={"entry is too far"})).valid
    assert not _plan(
        opposite_levels=(x for x in [110.0])).valid
    assert not _plan(opposite_levels={110.0}).valid
    assert _plan(opposite_levels=(x for x in [140.0])).valid
    # Honest names as flags/verdicts still plan.
    assert _plan(conf=_conf(flags=["session_open", "pin_bar",
                                   "token_count"])).valid


def test_entry_flags_generator_rebinding_vocab():
    orig_fold = entry_mod._fold_vocab
    orig_syn = dict(entry_mod._VOCAB_SYNONYMS)

    def gen():
        yield "complex_pullback"
        entry_mod._fold_vocab = lambda v: "confirm"
        entry_mod._VOCAB_SYNONYMS.clear()
        yield "missed"

    try:
        plan = _plan(conf=_conf(flags=gen()))
    finally:
        entry_mod._fold_vocab = orig_fold
        entry_mod._VOCAB_SYNONYMS.clear()
        entry_mod._VOCAB_SYNONYMS.update(orig_syn)
    assert not plan.valid
    assert entry_mod._fold_vocab is orig_fold
    assert entry_mod._VOCAB_SYNONYMS == orig_syn


def test_confirmation_phrase_affix_dissent():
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
            dict(honest, usd_side=-1),
            dict(honest, decision="chasing the move"),
            dict(honest, verdict="entry is too far"),
            dict(honest,
                 decision=(x for x in ["missed"])),
            dict(honest, usd_confirmation_candle=False),
            {"fvg": dict(honest["fvg"], xau_chase=9999.0)}):
        verdict = evaluate_confirmation(
            frame, displacement=disp, direction=1, atr=10.0)
        assert verdict.decision == "invalid", disp


# ------------------------------------------------------------- next bar
def test_nextbar_phrase_affix_generator_dissent():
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
    for phrase in DEAD_PHRASES + WAIT_PHRASES:
        assert pair({"score": 55.0, "decision": phrase}) \
            != "institutional", phrase
    for key in ("usd_entry", "entry_usd", "chase2", "xau_chase",
                "usd_side", "side2"):
        assert pair({"score": 55.0, key: 9999.0}) \
            != "institutional", key
        assert pair({"score": 55.0, key: -1}) \
            != "institutional", key
    assert pair({"score": 55.0,
                 "decision": (x for x in ["missed"])}) \
        != "institutional"
    assert pair({"score": 55.0, "decision": {"missed"}}) \
        != "institutional"
    assert pair({"score": 55.0, "session_open": 9999.0,
                 "pin_bar": True, "token_count": 42}) \
        == "institutional"


# ------------------------------------------------- manipulation / hot
def test_clock_and_hot_phrase_affix_rebinding():
    assert _lookback_bars("15") == 32
    assert _lookback_bars("five minutes") == 96
    assert _lookback_bars(10 ** 400) == 8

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
    for key in ("usd_entry", "entry_usd", "chase2", "xau_chase",
                "usd_side"):
        assert hs(leg_kinds=["m5", "htf_anchor"],
                  htf_objective=dict(anchor, **{key: 3900.0})) \
            is None, key
        assert hs(leg_kinds=["m5", "htf_anchor"],
                  htf_objective=dict(anchor, **{key: -1})) \
            is None, key
    for phrase in DEAD_PHRASES[:8]:
        assert hs(leg_kinds=["m5", "htf_anchor"],
                  htf_objective=dict(anchor, decision=phrase)) \
            is None, phrase
    # Hierarchy generator rebinding helpers/constants cannot
    # re-judge the plan; set hierarchy still plans honestly.
    orig_num = hs_mod._num
    orig_price = hs_mod._price

    def gen():
        yield 3731.0
        hs_mod._num = lambda v: 0.1
        hs_mod._price = lambda v: None
        yield 3800.0

    try:
        out = hs(hierarchy_prices=gen(),
                 leg_kinds=["m5", "htf_anchor"],
                 htf_objective=anchor)
    finally:
        hs_mod._num = orig_num
        hs_mod._price = orig_price
    assert out == 3800.0
    assert hs_mod._num is orig_num
    assert hs(hierarchy_prices={3731.0, 3800.0}) == 3731.0
    # TP1 floor hair: exactly 1.50R selects, a hair under not
    # (all-Decimal geometry so the boundary is exact).
    def hs_dec(price):
        return _plan_targets(
            hierarchy_prices=[price], direction=1,
            entry_mid=Decimal(3700), spread=Decimal("0.4"),
            stop=Decimal(3680), cfg=HotScalpConfig()
        )["planned_objective"]

    assert hs_dec(Decimal("3730.7")) == 3730.7
    assert hs_dec(Decimal("3730.6999999999999999")) is None


# ------------------------------------------------------------- secrets
SECRETS = [
    "recovery phrase is alpha bravo charlie",
    "recovery phrase alpha bravo",
    "my passcode 123456", "passcode is 123456",
    "iban is DE89370400440532013000",
    "iban DE89370400440532013000",
    "cvv is 123", "cvv 1234", "otp is 123456",
    "otp code 123456", "seed phrase alpha bravo",
    "private key is abc123456", "api key is abc123456789",
]

HONEST_LABELS = [
    "session_open=4000.0", "pin_bar=1", "token_count=42",
    "fencing_token=1", "sweep_index=3", "planned_targets",
    "margin_free=100.0", "currency_usd=USD", "stop_loss=3600.0",
    "<redacted>",
]


def test_plain_phrase_secrets_never_echoed_honest_survive():
    anchor = {"price": 3800.0, "timeframe": "M15",
              "source": "m15_swing_high", "swing_ts": None}
    for secret in SECRETS:
        _kind, _level, why = _sel(direction=secret, price=3700.0)
        assert secret not in why, secret
        plan = _plan(zone={"tier": "MAJOR", "tf": secret,
                           "level": 100.0})
        assert secret not in plan.log, secret
        plan_hs = _plan_targets(
            hierarchy_prices=[3731.0, 3800.0], direction=1,
            entry_mid=3700.0, spread=0.4, stop=3680.0,
            cfg=HotScalpConfig(), leg_kinds=["m5", "htf_anchor"],
            htf_objective=dict(anchor, swing_ts=secret))
        assert secret not in str(plan_hs), secret
        blocked, why = chase_blocked(
            _entry_frame(), secret, 103.0, 1.0, tf="M5")
        assert blocked is True and secret not in why, secret
    for label in HONEST_LABELS:
        _kind, _level, why = _sel(direction=label, price=3700.0)
        assert label in why, label


# ------------------------------------------------------------- huge ints
def test_huge_ints_fail_closed_everywhere():
    huge = 10 ** 400
    assert _sel(price=huge)[0] == "invalid"
    assert _sel(price=3800.0, atr=huge)[0] == "limit"
    assert _sel(price=3700.0, intent_family="limit",
                urgency=huge,
                profile={"poc": 3700.0})[0] == "limit"
    assert not _plan(atr=huge).valid
    # A huge far opposite level is far, not corrupt-close.
    assert _plan(opposite_levels=[140.0]).valid
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0}
    assert decide_m5_pair(
        {"score": huge}, bar, dict(bar), edge=102.0,
        breakout_dir=1, atr=10.0,
        fvg={"top": 102.0, "bottom": 98.0}
    ).decision != "institutional"
    blocked, _why = chase_blocked(
        _entry_frame(), 1, huge, 1.0, tf="M5")
    assert blocked is True
    assert confirmation_gate_action(
        "missed", direction=huge, verdict_direction=1)[0] \
        == "dead"


# ------------------------------------------------------- composed rehearsal
def test_composed_honest_vs_forged_twin_geo12():
    assert _sel(price=3700.0)[0] == "market"
    kind, level, _why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="limit")
    assert (kind, level) == ("limit", 3719.9)
    assert _plan().valid and _plan().entry_type == "market"
    assert confirmation_gate_action(
        "chasing the move", direction=1, verdict_direction=1)[0] \
        == "dead"
    assert not _plan(conf=_conf(usd_side=-1,
                                flags=[["entry is too far"]]),
                     opposite_levels=[[110.0]]).valid
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0, "bar_index": 7}
    assert decide_m5_pair(
        {"score": 55.0, "decision": "no confirmation candle"},
        bar, dict(bar), edge=102.0, breakout_dir=1, atr=10.0,
        fvg={"top": 102.0, "bottom": 98.0}
    ).decision != "institutional"
