"""Geo10 slice B audit: chase/entry, NEW degenerate shapes.

Beyond geo9 leet/encoded/homoglyph protective vocab,
aliased bars, duplicate index, foreign-scale, secret
labels, mutation mid-scan and cap dress: compound /
synonym / plural / reversed / small-caps / double-encoded
protective vocabulary, synonym direction/kind words,
callback TOCTOU flipping price/entry/atr/direction and
chase-cap constants mid-select, Decimal/Fraction hair-over
0.5xATR chase, generator/set truncation hiding dissent,
compound/session/cookie/Basic/password-is secret dress,
foreign-scale stop/target beside entry, and restore /
config shapes the writer cannot produce.  Honest at-level
fills, the owner killzone far rest and inversion stay.
"""
from __future__ import annotations

import base64
from decimal import Decimal
from fractions import Fraction

import pandas as pd

import goldenswing.execution.mt5 as mt5_mod
import goldenswing.live.entry as entry_mod
from goldenswing.execution.mt5 import select_order_type
from goldenswing.live.confirmation import (
    confirmation_gate_action,
    evaluate_confirmation,
)
from goldenswing.live.entry import evaluate_entry
from goldenswing.live.hot_scalp import HotScalpConfig, _plan_targets
from goldenswing.live.manipulation import _lookback_bars, chase_blocked
from goldenswing.live.nextbar import decide_m5_pair, is_high_vol

BS = chr(92)


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0, "entry_ref": 3700.0,
            "atr": 10.0, "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


# ------------------------------------------------- mt5 chase / selection
def test_owner_payloads_hair_over_chase_and_cap_flips():
    kind, level, why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="market")
    assert (kind, level) == ("limit", 3719.9)
    assert "chase cap" in why
    assert select_order_type(
        direction=-1, price=3668.0, entry_ref=3670.7, atr=10.0,
        intent_family="market")[0] == "market"
    assert _sel(price=3700.0)[0] == "market"  # honest at-level
    assert _sel(price=3705.0)[0] == "market"  # exactly 0.5xATR
    # Hair over 0.5xATR in any dress combination rests.
    assert _sel(price=Fraction(37050000000000001, 10 ** 13))[0] \
        == "limit"
    assert _sel(price=3705.0,
                entry_ref=Decimal("3699.999999999999999"))[0] \
        == "limit"
    assert _sel(price=Decimal("3705.000000000000001"),
                atr=Fraction(10, 1))[0] == "limit"
    assert _sel(price=3705.0,
                atr=Fraction(9999999999999999, 10 ** 15))[0] \
        == "limit"
    # Cap constant dress a hair over canonical never widens;
    # a hair under binds tighter (geo9 pin, Fraction dress).
    orig = mt5_mod._MARKET_CHASE_CAP_ATR
    try:
        mt5_mod._MARKET_CHASE_CAP_ATR = Fraction(
            50000000000000001, 10 ** 17)
        assert _sel(price=3705.0)[0] == "market"
        assert _sel(
            price=Decimal("3705.000000000000001"))[0] == "limit"
        mt5_mod._MARKET_CHASE_CAP_ATR = Fraction(
            49999999999999999, 10 ** 17)
        assert _sel(price=3705.0)[0] == "limit"
    finally:
        mt5_mod._MARKET_CHASE_CAP_ATR = orig
    # Synonym/plural/reversed/small-caps intent never
    # canonicalizes into a thesis (geo6 pin): corrupt, and
    # never a market chase on the far owner payload.
    for intent in ("markets", "market_entry", "entry_market",
                   "tekram", "ᴍᴀʀᴋᴇᴛ", "limits", "limit_order",
                   "pending_limit", "timit", "long", "buy"):
        assert select_order_type(
            direction=-1, price=3668.0, entry_ref=3719.9,
            atr=10.0, intent_family=intent)[0] == "invalid", intent
    # Direction words are not a side on the order path.
    for direction in ("long", "short", "buy", "sell", 1.0, True):
        assert _sel(direction=direction, price=3700.0)[0] \
            == "invalid", direction


def test_mt5_profile_generator_toctou_snapshot():
    # Node yielded AT the price (thick dissent) then mutated
    # far mid-generator: the snapshot at yield judges, the
    # downgrade to a resting limit stands.
    node = Fraction(3700, 1)

    def gen():
        yield node
        object.__setattr__(node, "_numerator", 3900)

    kind, _level, _why = select_order_type(
        direction=1, price=3700.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit", urgency=50.0,
        profile={"poc": 3900.0, "high_vol_nodes": gen()})
    assert kind == "limit"
    # POC at the price mutated far by the nodes generator.
    poc = Fraction(3700, 1)

    def gen2():
        object.__setattr__(poc, "_numerator", 3900)
        yield 3900.0

    kind, _level, _why = select_order_type(
        direction=1, price=3700.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit", urgency=50.0,
        profile={"poc": poc, "high_vol_nodes": gen2()})
    assert kind == "limit"
    # Generator flipping price/entry/atr Fractions and the
    # chase-cap constants mid-select changes nothing judged:
    # honest at-level market on the snapshot values.
    price, entry, atr = Fraction(3700, 1), Fraction(3700, 1), \
        Fraction(10, 1)
    orig_cap = mt5_mod._MARKET_CHASE_CAP_ATR
    orig_at = mt5_mod._AT_LEVEL_ATR

    def gen3():
        object.__setattr__(price, "_numerator", 3900)
        object.__setattr__(entry, "_numerator", 3900)
        object.__setattr__(atr, "_numerator", 10000)
        mt5_mod._MARKET_CHASE_CAP_ATR = 99.0
        mt5_mod._AT_LEVEL_ATR = 99.0
        yield 3900.0

    try:
        kind, level, _why = select_order_type(
            direction=1, price=price, entry_ref=entry, atr=atr,
            intent_family="limit", urgency=50.0,
            profile={"poc": 3900.0, "high_vol_nodes": gen3()})
    finally:
        mt5_mod._MARKET_CHASE_CAP_ATR = orig_cap
        mt5_mod._AT_LEVEL_ATR = orig_at
    assert (kind, level) == ("market", 3700.0)
    # Foreign-scale POC/node beside the entry is corrupt
    # thickness evidence, never a proven not-thick market.
    for profile in ({"poc": 37.0, "high_vol_nodes": []},
                    {"poc": 3900.0, "high_vol_nodes": [37.0]},
                    {"poc": 370000.0, "high_vol_nodes": []}):
        kind, _level, _why = select_order_type(
            direction=1, price=3700.0, entry_ref=3700.0,
            atr=10.0, intent_family="limit", urgency=50.0,
            profile=profile)
        assert kind == "limit", profile
    # Honest far POC/nodes still market at the level.
    assert select_order_type(
        direction=1, price=3700.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit", urgency=50.0,
        profile={"poc": 3900.0,
                 "high_vol_nodes": [3800.0]})[0] == "market"
    # Set container: near node among far dissent still binds;
    # truncation past the bound is corrupt thickness.
    assert select_order_type(
        direction=1, price=3700.0, entry_ref=3700.0, atr=10.0,
        intent_family="limit", urgency=50.0,
        profile={"poc": 3900.0,
                 "high_vol_nodes": {3900.0, 3700.0}})[0] \
        == "limit"


# ------------------------------------------------------- verdict spelling
def test_gate_compound_synonym_plural_reversed_smallcaps():
    dead = [
        "missed_entry", "entry_missed", "missed_retracement",
        "retracement_missed", "missed_setup", "setup_missed",
        "missed_entries", "stale_fvg", "fvg_stale",
        "mitigated_fvg", "fvg_mitigated", "invalid_setup",
        "setup_invalid", "misseds", "stales", "mitigateds",
        "invalids", "dessim", "detagitim", "elats", "dilavni",
        "ᴍɪꜱꜱᴇᴅ", "ꜱᴛᴀʟᴇ", "left_behind", "runaway",
        "no_chase", "do_not_chase", "expired", "invalidated",
        "dead", "cancelled", "canceled", "filled",
        "mitigation", "miss" + BS + BS + "u0065d",
        base64.b64encode(
            base64.b64encode(b"missed")).decode(),
        base64.b64encode(b"missed_entry").decode(),
        base64.b64encode(b"entry_missed").decode(),
    ]
    for verdict in dead:
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "dead", verdict
    wait = [
        "complex_setup", "complex_pullback_setup",
        "setup_complex_pullback", "pullback_complex",
        "complex_pullbacks", "complex_correction",
        "abc_pullback", "multi_leg_pullback",
        "wait_for_retracement", "awaiting_retracement",
        "retracement_wait", "await_retracement",
        "pending_retracement", "retracement_pending",
        "wait_retracements", "wait_for_structure",
        "awaiting_structure", "structure_wait",
        "wait_for_fvg", "fvg_wait", "kcabllup_xelpmoc",
        "tnemecarter_tiaw", "ᴄᴏᴍᴘʟᴇx_ᴘᴜʟʟʙᴀᴄᴋ",
        base64.b64encode(b"complex_setup").decode(),
    ]
    for verdict in wait:
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "wait", verdict
    # Honest confirm / genuinely unknown still proceed.
    for verdict in ("confirm", "something_new", "confirmed"):
        assert confirmation_gate_action(
            verdict, direction=1, verdict_direction=1)[0] \
            == "proceed", verdict
    # Synonym direction words speak to their own side only:
    # a short-side missed verdict does not kill a long, a
    # long-side one binds however the side is spelled.
    for word in ("short", "sell", "bearish", "shorts", "trohs"):
        assert confirmation_gate_action(
            "missed", direction=1, verdict_direction=word)[0] \
            == "proceed", word
    for word in ("long", "buy", "bullish", "longs", "gnol"):
        assert confirmation_gate_action(
            "missed_entry", direction=word,
            verdict_direction=1)[0] == "dead", word
    # Junk direction still cannot prove other-side: binds.
    assert confirmation_gate_action(
        "missed", direction=1, verdict_direction="banana")[0] \
        == "dead"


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


def test_entry_vocab_synonyms_and_direction_dissent():
    assert _plan().valid and _plan().size_mult == 1.0
    for flags in (["complex_setup"], ["complex_pullbacks"],
                  ["abc_pullback"], ["kcabllup_xelpmoc"],
                  ["ᴄᴏᴍᴘʟᴇx_ᴘᴜʟʟʙᴀᴄᴋ"]):
        plan = _plan(conf=_conf(flags=flags))
        assert plan.valid and plan.size_mult == 0.9, flags
    for tier in ("minor_zone", "minors", "ᴍɪɴᴏʀ", "ronim",
                 "small_zone"):
        plan = _plan(zone={"tier": tier, "tf": "H1",
                           "level": 100.0})
        assert plan.valid and plan.size_mult == 0.5, tier
    for risk_tier in ("red_zone", "reds", "ʀᴇᴅ", "der",
                      "high_risk"):
        plan = _plan(risk_tier=risk_tier)
        assert plan.valid and plan.size_mult == 0.5, risk_tier
    for decision in ("missed_entry", "entry_missed", "dessim",
                     "left_behind"):
        plan = _plan(conf=_conf(decision=decision))
        assert not plan.valid, decision
        assert plan.entry_type != "market", decision
    # Opposite-direction dissent riding the confirmation /
    # displacement / sweep / FVG never mints the plan,
    # however the side is spelled.
    assert not _plan(conf=_conf(direction=-1)).valid
    assert not _plan(conf=_conf(direction="short")).valid
    assert not _plan(displacement={"direction": -1}).valid
    assert not _plan(displacement={"direction": "sell"}).valid
    assert not _plan(sweep={"wick": 95.0,
                            "direction": -1}).valid
    fvg = {"top": 102.0, "bottom": 98.0, "ce": 100.0,
           "direction": -1}
    assert not _plan(conf=_conf(fvg=fvg)).valid
    # Same-direction evidence (the honest producer shape)
    # still plans.
    fvg = dict(fvg, direction=1)
    assert _plan(conf=_conf(fvg=fvg, direction=1),
                 displacement={"direction": 1},
                 sweep={"wick": 95.0, "direction": 1}).valid


def test_entry_foreign_scale_stop_target_beside_entry():
    # Foreign-scale stop anchors beside the entry are corrupt
    # geometry, never silently ignored by min/max into a
    # valid plan on the other anchor.
    assert not _plan(sweep={"wick": 9500.0}).valid
    assert not _plan(sweep={"wick": 0.95}).valid
    assert not _plan(conf=_conf(choch_extreme=9000.0)).valid
    assert not _plan(conf=_conf(choch_extreme=0.9)).valid
    # Foreign-scale opposite target beside the entry.
    assert not _plan(opposite_levels=[10200.0]).valid
    assert not _plan(opposite_levels=[1.02]).valid
    assert not _plan(opposite_levels=[130.0, 10200.0]).valid
    # Foreign-scale zone level beside the entry.
    assert not _plan(zone={"tier": "MAJOR", "tf": "H1",
                           "level": 1.0}).valid
    assert not _plan(zone={"tier": "MAJOR", "tf": "H1",
                           "level": 10000.0}).valid
    # Honest anchors/targets/zone still plan market.
    plan = _plan(opposite_levels=[140.0],
                 zone={"tier": "MAJOR", "tf": "H1",
                       "level": 100.0})
    assert plan.valid and plan.entry_type == "market"


def test_entry_callback_toctou_snapshot():
    # Flags generator mutating the breakout edge Fraction:
    # geometry judged is the snapshot edge, never the claim.
    edge = Fraction(110, 1)

    def flag_gen():
        object.__setattr__(edge, "_numerator", 103)
        yield "x"

    plan = _plan(conf=_conf(flags=flag_gen()), breakout_edge=edge)
    assert plan.valid and plan.entry_type == "stop"
    assert abs(plan.entry_price - 111.0) < 1e-9
    # Flags generator rewriting the frame's last bar from a
    # runaway close to a near close mints no market.
    frame = _entry_frame(120.0)

    def flag_gen2():
        for col, val in (("open", 102.2), ("high", 102.7),
                         ("low", 101.7), ("close", 102.2)):
            frame.iloc[-1, frame.columns.get_loc(col)] = val
        yield "x"

    plan = _plan(conf=_conf(flags=flag_gen2()), frame=frame)
    # Snapshot runaway close: resting limit at the FVG CE,
    # never the mutated near-close market.
    assert plan.entry_type == "limit"
    assert plan.entry_price == 100.0
    # Flags generator mutating risk_amount / equity Fractions
    # and the shared tier table sizes nothing up.
    risk_amount = Fraction(10, 1)
    orig = dict(entry_mod.TIER_SPECS["RED"])

    def flag_gen3():
        object.__setattr__(risk_amount, "_numerator", 100000)
        entry_mod.TIER_SPECS["RED"]["size_mult"] = 1.0
        yield "x"

    try:
        plan = _plan(conf=_conf(flags=flag_gen3()),
                     risk_amount=risk_amount, risk_tier="RED")
    finally:
        entry_mod.TIER_SPECS["RED"].update(orig)
    assert plan.valid and plan.size_mult == 0.5
    assert plan.lots is not None and plan.lots < 1.0
    # Opposite-levels generator dissent: a near level hiding
    # behind far levels still caps the R:R; truncation past
    # the bound invalidates (geo8 pin, generator dress).
    def opp_gen():
        yield 200.0
        yield 110.0  # inside 2R of the honest plan

    assert not _plan(opposite_levels=opp_gen()).valid

    def opp_trunc():
        for _ in range(10001):
            yield 200.0

    assert not _plan(opposite_levels=opp_trunc()).valid
    # Flags set dissent binds; a truncated flags set sizes
    # down, never up.
    plan = _plan(conf=_conf(flags={"complex_setup", "x"}))
    assert plan.valid and plan.size_mult == 0.9


def test_confirmation_and_manipulation_callback_toctou():
    # Index comparison callback mutating the FVG-top Fraction
    # from foreign scale to near: judged on the snapshot.
    top = Fraction(10000, 1)

    class EvilInt(int):
        def __lt__(self, other):
            object.__setattr__(top, "_numerator", 102)
            return int.__lt__(self, other)

    rows = [(100.0, 100.5, 99.5, 100.0)] * 30
    frame = pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])},
        index=pd.Index([EvilInt(i) for i in range(30)],
                       dtype=object))
    verdict = evaluate_confirmation(
        frame,
        displacement={"fvg": {"top": top, "bottom": 98.0,
                              "bar_pos": 10}},
        direction=1, atr=10.0)
    assert verdict.decision == "invalid"
    # Opposite-direction displacement/FVG dissent is invalid.
    rows = [(100.0, 100.5, 99.5, 100.0)] * 30
    frame = pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])})
    for disp in ({"fvg": {"top": 102.0, "bottom": 98.0,
                          "bar_pos": 10}, "direction": -1},
                 {"fvg": {"top": 102.0, "bottom": 98.0,
                          "bar_pos": 10, "direction": "short"}}):
        verdict = evaluate_confirmation(
            frame, displacement=disp, direction=1, atr=10.0)
        assert verdict.decision == "invalid", disp
    # Manipulation: index callback flipping the ATR Fraction
    # stretches no chase tolerance; the failed swing test
    # still blocks on the snapshot ATR.
    atr = Fraction(1, 1)

    class EvilInt2(int):
        def __lt__(self, other):
            object.__setattr__(atr, "_numerator", 100)
            return int.__lt__(self, other)

    rows = [(100.0, 100.5, 99.5, 100.0)] * 20
    rows[10] = (101.0, 102.0, 100.0, 101.0)   # swing high 102
    rows += [(101.0, 103.5, 101.0, 101.5),    # sweep-fail
             (101.5, 102.0, 101.0, 101.8)]
    frame = pd.DataFrame(
        {k: [r[i] for r in rows]
         for i, k in enumerate(["open", "high", "low", "close"])},
        index=pd.Index([EvilInt2(i) for i in range(len(rows))],
                       dtype=object))
    blocked, _why = chase_blocked(frame, 1, 103.0, atr, tf="M5")
    assert blocked is True
    # Clock synonyms measure the clock they spell: the M15
    # lookback never shrinks to H1 and ages out the test.
    for tf in ("quarter_hour", "fifteen_minutes", "min15",
               "15-minute", "ᴍ15", "15ᴍ"):
        assert _lookback_bars(tf) == 32, tf
    for tf in ("five_minutes", "min5", "5-minute"):
        assert _lookback_bars(tf) == 96, tf
    assert _lookback_bars("hour") == 8
    assert _lookback_bars("sixty_minutes") == 8


# ------------------------------------------------------------- next bar
def test_nextbar_duplicate_ts_synonyms_and_callback():
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0}
    kwargs = {"edge": 102.0, "breakout_dir": 1, "atr": 10.0,
              "fvg": {"top": 102.0, "bottom": 98.0}}
    for key in ("bar_time", "open_time", "datetime", "date",
                "ts_ms", "epoch", "bar_ts", "close_time"):
        b1 = dict(bar, **{key: "2026-01-04T17:00:00Z"})
        b2 = dict(bar, **{key: "2026-01-04T17:00:00Z"})
        out = decide_m5_pair({"score": 55.0}, b1, b2, **kwargs)
        assert out.decision != "institutional", key
    # Same instant in different dress is one bar.
    b1 = dict(bar, ts=1700000000)
    b2 = dict(bar, ts=1700000000.0)
    assert decide_m5_pair(
        {"score": 55.0}, b1, b2, **kwargs).decision \
        != "institutional"
    b1 = dict(bar, ts="2026-01-04T17:00:00Z")
    b2 = dict(bar, ts="2026-01-04T18:00:00+01:00")
    assert decide_m5_pair(
        {"score": 55.0}, b1, b2, **kwargs).decision \
        != "institutional"
    # Distinct honest bars still agree.
    b1 = dict(bar, ts="2026-01-04T17:00:00Z")
    b2 = dict(bar, ts="2026-01-04T17:05:00Z")
    assert decide_m5_pair(
        {"score": 55.0}, b1, b2, **kwargs).decision \
        == "institutional"
    # Timestamp __eq__ callback mutating the second bar's
    # close Fraction mints no agreement: judged snapshot.
    close2 = Fraction(90, 1)

    class EvilStamp:
        def __eq__(self, other):
            object.__setattr__(close2, "_numerator", 105)
            return False

        def __hash__(self):
            return 2

    b1 = dict(bar, ts=EvilStamp())
    b2 = dict(bar, close=close2, ts=EvilStamp())
    out = decide_m5_pair({"score": 55.0}, b1, b2, **kwargs)
    assert out.decision != "institutional"
    # Attempt carrying a protective decision dissent never
    # institutionalises over it.
    out = decide_m5_pair(
        {"score": 55.0, "decision": "missed_entry"},
        dict(bar), dict(bar), **kwargs)
    assert out.decision != "institutional"
    # Killzone synonyms are not the writer's killzone: the
    # fast path never widens on respelled session text
    # (geo6 pin kept); the exact writer word still binds.
    for session in ("new_york_killzone", "ny_open",
                    "killzone_ny", "ny_killzones"):
        assert is_high_vol(10.0, 10.0,
                           session_killzone=session) is False
    assert is_high_vol(10.0, 10.0,
                       session_killzone="ny_killzone") is True


# ------------------------------------------------------------- hot scalp
def _hs_plan(**kw):
    base = {"hierarchy_prices": [3731.0, 3800.0], "direction": 1,
            "entry_mid": 3700.0, "spread": 0.4, "stop": 3680.0,
            "cfg": HotScalpConfig()}
    base.update(kw)
    return _plan_targets(**base)


def test_hot_kind_source_clock_synonyms_bind_anchor():
    anchor = {"price": 3800.0, "timeframe": "M15",
              "source": "m15_swing_high", "swing_ts": None}
    assert _hs_plan()["planned_objective"] == 3731.0
    for kinds in (["m5", "htf_anchors"], ["m5", "anchor_htf"],
                  ["m5", "anchor"], ["m5", "htf_objective"],
                  ["m5_leg", "htf_anchor"], ["m5s", "htf_anchor"],
                  ["m5", "rohcna_fth"],
                  ["m5", base64.b64encode(
                      b"htf_anchor").decode()]):
        plan = _hs_plan(leg_kinds=kinds, htf_objective=anchor)
        assert plan["planned_objective"] == 3800.0, kinds
    for source in ("m15_swing_highs", "swing_high_m15",
                   "m15_high_swing"):
        plan = _hs_plan(leg_kinds=["m5", "htf_anchor"],
                        htf_objective=dict(anchor, source=source))
        assert plan["planned_objective"] == 3800.0, source
    for tf in ("quarter_hour", "fifteen_minutes", "ᴍ15", "15m"):
        plan = _hs_plan(leg_kinds=["m5", "htf_anchor"],
                        htf_objective=dict(anchor, timeframe=tf))
        assert plan["planned_objective"] == 3800.0, tf
    # Kinds generator: the anchor dissent inside it binds,
    # the M5 leg never selects over it; truncation blocks.
    def kind_gen():
        yield "m5"
        yield "htf_anchor"

    plan = _hs_plan(leg_kinds=kind_gen(), htf_objective=anchor)
    assert plan["planned_objective"] == 3800.0

    def kind_trunc():
        for _ in range(10001):
            yield "m5"

    plan = _hs_plan(leg_kinds=kind_trunc(), htf_objective=anchor)
    assert plan["planned_objective"] is None
    # Kinds set cannot pair with prices: corrupt, blocked.
    plan = _hs_plan(leg_kinds={"m5", "htf_anchor"},
                    htf_objective=anchor)
    assert plan["planned_objective"] is None


def test_hot_callback_toctou_and_config_restore():
    # Hierarchy element yielded sub-floor then mutated to a
    # clearing price mid-generator: snapshot judges.
    leg = Fraction(3710, 1)

    def hier_gen():
        yield leg
        object.__setattr__(leg, "_numerator", 3800)

    plan = _hs_plan(hierarchy_prices=hier_gen())
    assert plan["planned_objective"] is None
    # Anchor price mutated to match the hierarchy mid-scan.
    anchor_price = Fraction(3900, 1)
    anchor = {"price": anchor_price, "timeframe": "M15",
              "source": "m15_swing_high", "swing_ts": None}

    def hier_gen2():
        yield 3731.0
        object.__setattr__(anchor_price, "_numerator", 3800)
        yield 3800.0

    plan = _hs_plan(hierarchy_prices=hier_gen2(),
                    leg_kinds=["m5", "htf_anchor"],
                    htf_objective=anchor)
    assert plan["planned_objective"] is None
    # Config shapes the writer cannot produce never plan:
    # enabled must be exactly True, floor/step exact dress
    # judged, bool/string floors corrupt (geo4 pin kept).
    for field, value in (("enabled", "false"), ("enabled", 1),
                         ("enabled", False),
                         ("min_planned_net_rr", True),
                         ("min_planned_net_rr", "1.5")):
        cfg = HotScalpConfig()
        object.__setattr__(cfg, field, value)
        assert _hs_plan(cfg=cfg)["planned_objective"] is None, \
            (field, value)
    # Foreign-scale stop/target beside the entry stays
    # blocked (geo9 pin); honest plan stands.
    assert _hs_plan(stop=36.8)["planned_objective"] is None
    assert _hs_plan(
        hierarchy_prices=[371990.0])["planned_objective"] is None
    assert _hs_plan()["planned_objective"] == 3731.0


# ------------------------------------------------------------- secret dress
SECRETS = [
    "session=abc123456789", "session_id=abc123456789",
    "cookie=abc123456789", "Cookie: session=abc123456",
    "set-cookie: id=abc123456",
    "Authorization: Basic dXNlcjpwYXNzd29yZA==",
    "Basic dXNlcjpwYXNzd29yZA==",
    "password is hunter2secret", "passwd is hunter2secret",
    "my password is hunter2secret",
    "api_key is abc123456789", "token is abc123456789",
    "secret is abc123456789", "private_key=abc123456789",
    "aws_secret_access_key=abc123456789",
    "Bearer abc123456789token", "pwd=hunter2secret",
    "credential=abc123456789", "client_secret=abc123456789",
]


def test_secret_dress_never_echoed_anywhere():
    for secret in SECRETS:
        _kind, _level, why = _sel(direction=secret, price=3700.0)
        assert secret not in why, secret
        _kind, _level, why = _sel(price=3700.0,
                                  chase_skip_atr=secret)
        assert secret not in why, secret
        plan = _plan(zone={"tier": "MAJOR", "tf": secret,
                           "level": 100.0})
        assert secret not in plan.log, secret
        plan = _plan(conf=_conf(kind=secret))
        assert secret not in plan.log, secret
        anchor = {"price": 3800.0, "timeframe": "M15",
                  "source": "m15_swing_high", "swing_ts": secret}
        plan = _hs_plan(leg_kinds=["m5", "htf_anchor"],
                        htf_objective=anchor)
        assert secret not in str(plan), secret
        blocked, why = chase_blocked(
            _entry_frame(100.0), secret, 103.0, 1.0, tf="M5")
        assert blocked is True and secret not in why, secret
        blocked, why = chase_blocked(
            _entry_frame(100.0), 1, secret, 1.0, tf="M5")
        assert blocked is True and secret not in why, secret


# ------------------------------------------------------- composed rehearsal
def test_composed_honest_vs_forged_twin_geo10():
    # Honest: at-level fill + far rest + entry market plan
    # + anchored hot plan.
    assert _sel(price=3700.0)[0] == "market"
    kind, level, _why = select_order_type(
        direction=-1, price=3668.0, entry_ref=3719.9, atr=10.0,
        intent_family="limit")
    assert (kind, level) == ("limit", 3719.9)
    assert _plan().valid and _plan().entry_type == "market"
    anchor = {"price": 3800.0, "timeframe": "M15",
              "source": "m15_swing_high", "swing_ts": None}
    assert _hs_plan(leg_kinds=["m5", "htf_anchor"],
                    htf_objective=anchor)["planned_objective"] \
        == 3800.0
    # Forged twin: compound missed + synonym anchor + foreign
    # stop anchor + duplicate-ts pair mints no fill anywhere.
    assert confirmation_gate_action(
        "missed_entry", direction="long",
        verdict_direction="buy")[0] == "dead"
    assert not _plan(conf=_conf(decision="entry_missed"),
                     sweep={"wick": 9500.0}).valid
    bar = {"open": 103.0, "high": 105.2, "low": 102.8,
           "close": 105.0, "volume_ratio": 2.0,
           "bar_time": "2026-01-04T17:00:00Z"}
    assert decide_m5_pair(
        {"score": 55.0}, bar, dict(bar), edge=102.0,
        breakout_dir=1, atr=10.0,
        fvg={"top": 102.0, "bottom": 98.0}
    ).decision != "institutional"
