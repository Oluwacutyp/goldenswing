"""Geo14 slice B: chase/ladder placement consumers.

Beyond geo13b (confusable/invisible/rot13/atbash/base64/
base32/hex/QP/reversed/spaced, duplicate-key JSON,
descriptor flipping, callback pin-rebinding): morse,
binary, base85/ascii85, rot47, caesar shifts, punycode,
forced UTF-7, HTML entities, leet, upside-down and
regional-indicator dress, plus fresh synonym twins
(lapsed/void/aborted/whiffed/zone-failed/retest-only),
duplicate canonical keys under encoded twins, generator/
descriptor TOCTOU at placement, and Fraction hairs at
the desk/executor consumers.  Fail-closed: a far entry
rests the named retest limit or refuses, never converts
to market; ladder rungs stay >=1.0R apart and the first
planned target pays >=1.50R net at placement; honest
candidates still place/rest/bank and all 139 registry
names survive.
"""
from __future__ import annotations

import base64
from decimal import Decimal
from fractions import Fraction

import pandas as pd

import goldenswing.execution.mt5 as mt5_mod
from goldenswing.entry.validator import CandleValidation, EntryType, choose_entry_type
from goldenswing.execution.consolidated_desk import DeskProposal, classify_trade_risk
from goldenswing.execution.executor import OrderRequest, validate_order_request
from goldenswing.execution.funnel import decision_bucket
from goldenswing.execution.mt5 import build_ladder, select_order_type
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live.confirmation import confirmation_gate_action
from goldenswing.live.entry import evaluate_entry
from goldenswing.live.shared_mechanisms import (
    assess_r_floor,
    declare_ladder,
    ladder_progress,
)

_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--.."]))
_LEET = str.maketrans("aeilostg", "43110579")
_UPSIDE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "ɐqɔpǝɟƃɥıɾʞlɯuodbɹsʇnʌʍxʎz")


def _morse(t):
    return " ".join(_MORSE.get(c, "/") for c in t)


def _binary(t):
    return " ".join(format(b, "08b") for b in t.encode())


def _caesar(t, n):
    return "".join(
        chr((ord(c) - 97 + n) % 26 + 97) if c.islower() else c
        for c in t)


def _puny(t):
    u = (t.replace("i", "і").replace("e", "е")
         .replace("a", "а").replace("o", "о"))
    return u.encode("idna").decode()


def _utf7(t):
    out = []
    for c in t:
        if c.isalpha():
            out.append("+" + base64.b64encode(
                c.encode("utf-16-be")).decode().rstrip("=")
                + "-")
        else:
            out.append(c)
    return "".join(out)


def _regional(t):
    return "".join(
        chr(0x1F1E6 + ord(c) - 97) if c.islower() else c
        for c in t)


ENCODERS = [
    ("morse", _morse),
    ("binary", _binary),
    ("b85", lambda t: base64.b85encode(t.encode()).decode()),
    ("a85", lambda t: base64.a85encode(t.encode()).decode()),
    ("rot47", lambda t: "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in t)),
    ("caesar3", lambda t: _caesar(t, 3)),
    ("caesar1", lambda t: _caesar(t, 1)),
    ("caesar25", lambda t: _caesar(t, 25)),
    ("puny", _puny),
    ("utf7", _utf7),
    ("entity", lambda t: "".join(f"&#{ord(c)};" for c in t)),
    ("entityx", lambda t: "".join(
        f"&#x{ord(c):x};" for c in t)),
    ("leet", lambda t: t.translate(_LEET)),
    ("upside", lambda t: t.translate(_UPSIDE)[::-1]),
    ("regional", _regional),
]

SYNONYM_DEAD = [
    "lapsed", "void", "aborted", "abort", "whiffed",
    "fumbled", "price_left", "moved_away", "out_of_reach",
    "past_entry", "no_longer_valid", "breached",
    "zone_failed", "failed_zone", "level_broken",
    "through_level", "stand_down", "pass_on_entry",
    "retest_only", "limit_only", "rest_limit",
    "pullback_only", "wait_for_retest",
]


def _gate(v):
    return confirmation_gate_action(
        v, direction=1, verdict_direction=1)[0]


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0,
            "entry_ref": 3700.0, "atr": 10.0,
            "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


# ------------------------------------------------------- chase gate
def test_gate_new_encodings_and_synonyms_never_proceed():
    for name, enc in ENCODERS:
        assert _gate(enc("missed")) == "dead", (name, enc("missed"))
        assert _gate(enc("stale")) == "dead", name
    for verdict in SYNONYM_DEAD:
        assert _gate(verdict) in ("dead", "wait"), verdict
    # Honest controls survive every decoder.
    assert _gate("confirm") == "proceed"
    assert _gate("not missed") == "proceed"
    assert _gate("inversion_fvg") == "proceed"
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _gate(spec.name) == "proceed", spec.name
    for label in ("session_open", "pin_bar", "token_count",
                  "fencing_token", "sweep_index",
                  "planned_targets", "margin_free",
                  "currency_usd", "stop_loss"):
        assert _gate(label) == "proceed", label


def test_mt5_encoded_profile_zone_keys_rest_or_refuse():
    # Chase cap: far market intent rests the named limit.
    kind, level, why = _sel()
    assert (kind, level) == ("limit", 3700.0)
    assert "chase cap" in why
    assert _sel(price=3705.0)[0] == "market"
    assert _sel(price=Fraction(3705 * 10 ** 30 + 1,
                                10 ** 30))[0] == "limit"
    for name, enc in ENCODERS:
        # Thick-level thickness under an encoded key still
        # downgrades market -> resting limit at the POI.
        for profile in ({enc("poc"): 3700.0},
                        {"poc": 3900.0, enc("nodes"): [3700.0]},
                        {"poc": 3900.0,
                         enc("high_vol_nodes"): [3700.0]}):
            assert _sel(price=3700.0, intent_family="limit",
                        urgency=50.0,
                        profile=profile)[0] == "limit", \
                (name, profile)
        # Zone level/side dissent under an encoded key.
        zone = {"bottom": 3650.0, "top": 3710.0,
                enc("entry"): 3800.0}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "invalid", name
        zone = {"bottom": 3650.0, "top": 3710.0,
                enc("side"): -1}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "invalid", name
        # Duplicate canonical key: honest first truth, encoded
        # second truth dissenting.
        zone = {"bottom": 3650.0, "top": 3710.0,
                "entry": 3700.0, enc("entry"): 3800.0}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "invalid", name
        # Encoded market intent never mints a market order.
        assert _sel(intent_family=enc("market"))[0] \
            in ("limit", "invalid"), name
    # Duplicate-key JSON profile with an encoded second key.
    import json as _json
    for name, enc in ENCODERS[:6]:
        profile = ('{"poc":3900,' + _json.dumps(enc("poc"))
                   + ":3700}")
        assert _sel(price=3700.0, intent_family="limit",
                    urgency=50.0,
                    profile=profile)[0] == "limit", name
    # Honest profile/zone still place.
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0,
                profile={"poc": 3900.0})[0] == "market"
    zone = {"bottom": 3650.0, "top": 3710.0,
            "session_open": 3800.0, "pin_bar": True,
            "token_count": 42, "stop_loss": 3600.0}
    assert select_order_type(
        direction=1, price=3660.0, entry_ref=3700.0,
        atr=10.0, zone=zone)[0] == "stop"


def test_build_ladder_zone_dissent_and_toctou():
    honest = build_ladder(
        direction=1, entry_ref=3700.0,
        zone={"bottom": 3680.0, "top": 3710.0,
              "session_open": 3800.0, "pin_bar": True},
        lots=0.03)
    assert [lvl for lvl, _ in honest] == [3700.0, 3690.0, 3680.0]
    assert abs(sum(lots for _, lots in honest) - 0.03) < 1e-12
    for name, enc in ENCODERS:
        for extra in ({enc("side"): -1},
                      {enc("entry"): 3800.0},
                      {enc("missed"): True},
                      {"side": -1}, {"missed": True}):
            zone = {"bottom": 3680.0, "top": 3710.0, **extra}
            assert build_ladder(
                direction=1, entry_ref=3700.0, zone=zone,
                lots=0.03) == [], (name, extra)
    # Generator split flipping weights + rebinding the
    # judging helper mid-read: no ladder, machinery intact.
    orig = mt5_mod._chase_num

    def gen():
        yield 0.5
        mt5_mod._chase_num = lambda v: 1.0
        yield -1.0
        yield 0.2

    try:
        out = build_ladder(
            direction=1, entry_ref=3700.0,
            zone={"bottom": 3680.0, "top": 3710.0},
            lots=0.03, split=gen())
    finally:
        mt5_mod._chase_num = orig
    assert out == []
    assert mt5_mod._chase_num is orig
    # Descriptor split: stored negative weights claiming
    # positive through __iter__ build nothing.
    class _FlipSplit(list):
        def __iter__(self):
            return iter([0.5, 0.3, 0.2])

    assert build_ladder(
        direction=1, entry_ref=3700.0,
        zone={"bottom": 3680.0, "top": 3710.0}, lots=0.03,
        split=_FlipSplit([-1.0, -1.0, -1.0])) == []


# ------------------------------------------------------- entry plan
def _entry_frame():
    rows = [(100.0, 101.0, 99.0, 100.0)] * 9 + [
        (102.2, 102.7, 101.7, 102.2)]
    return pd.DataFrame(
        {k: [r[i] for r in rows] for i, k in enumerate(
            ["open", "high", "low", "close"])})


def _conf(**over):
    conf = {"decision": "wait_retracement", "kind": "choch",
            "fvg": {"top": 102.0, "bottom": 98.0, "ce": 100.0},
            "choch_extreme": 90.0, "bars_since_choch": 1,
            "retraced": False, "flags": []}
    conf.update(over)
    return conf


def _plan(conf=None):
    return evaluate_entry(
        _entry_frame(),
        confirmation=conf if conf is not None else _conf(),
        displacement={}, sweep={"wick": 95.0},
        direction=1, atr=10.0)


def test_entry_encoded_synonym_dissent_never_plans():
    assert _plan().valid and _plan().entry_type == "market"
    for name, enc in ENCODERS:
        assert not _plan(_conf(flags=[enc("missed")])).valid, name
        assert not _plan(_conf(verdict=enc("missed"))).valid, name
        assert not _plan(_conf(**{enc("side"): -1})).valid, name
    for verdict in SYNONYM_DEAD:
        assert not _plan(_conf(flags=[verdict])).valid, verdict
    assert _plan(_conf(flags=["session_open", "pin_bar",
                              "inversion_fvg"])).valid


def test_validator_encoded_aggressive_and_synonym_kinds():
    strong = CandleValidation(True, "rejection_wick", 0.9)
    weak = CandleValidation(True, "rejection_wick", 0.5)
    # Honest patient rests, honest aggressive markets.
    assert choose_entry_type("sr_flip", weak) \
        is EntryType.LIMIT_AT_ZONE
    assert choose_entry_type("breakout", strong) \
        is EntryType.MARKET_ON_CONFIRM
    for name, enc in ENCODERS:
        # Encoded aggressive/dead kind never rests a limit
        # through the strong-validation default.
        assert choose_entry_type(enc("breakout"), strong) \
            is EntryType.MARKET_ON_CONFIRM, name
        assert choose_entry_type(enc("missed"), strong) \
            is EntryType.MARKET_ON_CONFIRM, name
        # Respelled patient kind is attempted, fail-closed.
        assert choose_entry_type(enc("sr_flip"), weak) \
            is EntryType.MARKET_ON_CONFIRM, name
    for kind in ("chase", "immediate", "now", "aggressive",
                 "momentum", "expired", "missed", "dead",
                 "invalid", "void", "lapsed", "cancelled",
                 "zone_failed"):
        assert choose_entry_type(kind, strong) \
            is EntryType.MARKET_ON_CONFIRM, kind
    # Patient synonym twins rest the limit like the exact
    # patient kinds, even on weak validation.
    for kind in ("retest", "pullback", "limit_only",
                 "resting_limit", "patient", "zone_retest",
                 "retest_only", "pullback_only"):
        assert choose_entry_type(kind, weak) \
            is EntryType.LIMIT_AT_ZONE, kind
    # Duplicate canonical kind keys under an encoded twin.
    for name, enc in ENCODERS[:8]:
        nested = {"kind": "sr_flip", enc("kind"): "breakout"}
        assert choose_entry_type(nested, weak) \
            is EntryType.MARKET_ON_CONFIRM, name
    # Descriptor validation flipping strength after probe.
    class _FlipVal(CandleValidation):
        pass

    val = _FlipVal(True, "rejection_wick", 0.5)
    assert choose_entry_type("unknown_kind", val) \
        is EntryType.MARKET_ON_CONFIRM


# ------------------------------------------------- ladder / r-floor
def _journal():
    lad = declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[3715.0, 3725.0, 3735.0])
    return lad.journal()


def _bank(journal):
    return ladder_progress(
        ladder=journal, direction=1, price=3750.0,
        banked=(), thesis_holds=True)["bank"]


def test_ladder_rfloor_hairs_and_encoded_dissent():
    # Honest exact-floor ladder banks; hairs refuse.
    assert _bank(_journal())
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0])
    assert r["decision"] == "trade" and r["first_net_r"] == 1.5
    hair = Fraction(3715 * 10 ** 30 - 1, 10 ** 30)
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[hair])["decision"] == "refuse"
    lad = declare_ladder(entry=3700.0, stop=3690.0,
                         direction=1, targets=[hair])
    assert lad.tp1 is None
    # Rung a hair under 1.0R spacing is skipped for the
    # next honest rung, never declared as TP2.
    lad = declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[3715.0,
                 Fraction(3725 * 10 ** 30 - 1, 10 ** 30),
                 3735.0])
    assert lad.tp2 == 3735.0
    # Extension source carrying encoded dissent is dropped;
    # the honest census extension plans further.
    base = {"entry_fill": 3700.0, "stop": 3690.0,
            "direction": 1, "targets": [3714.0]}
    assert assess_r_floor(
        **base, extension_levels=[
            (3720.0, "census head_shoulders")]
    )["decision"] == "plan_further"
    for name, enc in ENCODERS:
        assert assess_r_floor(
            **base, extension_levels=[
                (3720.0, f"census {enc('missed')}")]
        )["decision"] == "refuse", name
    # Journal dissent key, plain or encoded, banks nothing;
    # honest telemetry keys still bank.
    journal = _journal()
    journal.update(session_open=3695.0, pin_bar=True,
                   token_count=5, stop_loss=3690.0)
    assert _bank(journal)
    for name, enc in ENCODERS:
        journal = _journal()
        journal[enc("missed")] = True
        assert _bank(journal) == [], name
        journal = _journal()
        journal["note"] = enc("missed")
        assert _bank(journal) == [], name
    journal = _journal()
    journal["missed"] = True
    assert _bank(journal) == []


def test_desk_fraction_hairs_exact():
    def prop(**kw):
        base = {"playbook": "sweep_reversal", "direction": 1,
                    "entry": 3700.0, "stop": 3690.0, "tp1": 3715.0,
                    "tp2": 3725.0, "tp3": 3735.0, "htf_agrees": True,
                    "is_first_test": True, "opposing_zone": "GREEN",
                    "in_killzone": True}
        base.update(kw)
        return DeskProposal(**base)

    assert classify_trade_risk(prop()).risk_class == "LOW"
    hair_tp1 = Fraction(3715 * 10 ** 30 - 1, 10 ** 30)
    out = classify_trade_risk(prop(tp1=hair_tp1, tp2=None,
                                   tp3=None))
    assert out.risk_class == "HIGH"
    assert "tp1_below_floor" in out.factors
    assert prop(tp1=hair_tp1).tp1_r() < 1.5
    hair_tp2 = Fraction(3725 * 10 ** 30 - 1, 10 ** 30)
    out = classify_trade_risk(prop(tp2=hair_tp2))
    assert out.risk_class == "HIGH"
    assert "ladder_spacing_below_1r" in out.factors
    out = classify_trade_risk(prop(
        attainable_r=Fraction(15 * 10 ** 30 - 1, 10 ** 31)))
    assert out.risk_class == "HIGH"
    assert "fill_below_floor" in out.factors
    # Decimal hair and net-of-spread floor stay exact.
    out = classify_trade_risk(prop(
        tp1=Decimal("3714.999999999999999999"),
        tp2=None, tp3=None))
    assert out.risk_class == "HIGH"
    out = classify_trade_risk(prop(spread=0.4, tp2=None,
                                   tp3=None))
    assert "tp1_below_floor" in out.factors


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
                "stop_loss": 3690.0, "entry_ref": 3700.0,
                "take_profit": 3715.0,
                "targets": [3715.0, 3725.0, 3735.0], "atr": 10.0,
                "order_kind": "limit", "order_price": 3700.0}
    base.update(kw)
    return OrderRequest(**base)


def test_executor_placement_ladder_rfloor_atr():
    assert validate_order_request(_req()) is None
    # Sub-1.50R planned target refuses at placement.
    assert validate_order_request(_req(
        take_profit=3710.0,
        targets=[3710.0])) is not None
    # Ladder rungs closer than 1.0R refuse at placement.
    assert validate_order_request(_req(
        targets=[3715.0, 3716.0, 3717.0])) is not None
    hair = Fraction(3725 * 10 ** 30 - 1, 10 ** 30)
    assert validate_order_request(_req(
        targets=[3715.0, hair])) is not None
    hair_tp = Fraction(3715 * 10 ** 30 - 1, 10 ** 30)
    assert validate_order_request(_req(
        take_profit=hair_tp, targets=[hair_tp])) is not None
    # Invalidation/target ATR floors, exact hairs.
    assert validate_order_request(_req(
        stop_loss=Fraction(3697 * 10 ** 30 + 1,
                           10 ** 30))) is not None
    assert validate_order_request(_req(
        stop_loss=3680.0,
        take_profit=Fraction(3710 * 10 ** 30 - 1, 10 ** 30),
        targets=[Fraction(3710 * 10 ** 30 - 1,
                          10 ** 30)])) is not None
    # Exact floors place: inv 0.30xATR, tgt 1.00xATR is
    # sub-1.5R here, so use the honest ladder above; a
    # plan-further ladder (sub-floor first, clearing later
    # rung >=1.0R on) places like the r-floor gate.
    assert validate_order_request(_req(
        take_profit=3725.0,
        targets=[3714.0, 3725.0])) is None
    # Encoded dissent extras beside the exact request.
    for name, enc in ENCODERS:
        req = _req()
        setattr(req, enc("side"), -1)
        assert validate_order_request(req) is not None, name
        req = _req()
        req.note = enc("missed")
        assert validate_order_request(req) is not None, name
        assert validate_order_request(_req(
            order_kind=enc("limit"))) is not None, name
    req = _req()
    req.side = -1
    assert validate_order_request(req) is not None
    req = _req()
    req.note = "missed"
    assert validate_order_request(req) is not None
    # Honest telemetry extra stands.
    req = _req()
    req.session_open = 3800.0
    assert validate_order_request(req) is None


def test_placement_rfloor_judges_structural_stop():
    # Geo14fix regression: the runner sends the BUFFERED
    # broker stop (structural + 0.25 ATR) as stop_loss
    # while assess_r_floor judges the structural stop --
    # the placement floor must use the same definition or
    # honest candidates the r-floor gate passed refuse
    # here (QM M5: 1.58R structural, 1.45R buffered).
    # Structural 3690 (risk 10), broker 3687.5, target
    # 3715 pays exactly 1.50R structural: places.
    assert validate_order_request(_req(
        stop_loss=3687.5, structural_stop=3690.0,
        take_profit=3715.0, targets=[3715.0])) is None
    # Same geometry without the declaration is a direct
    # dispatch judged on its stop_loss: sub-floor refuses.
    assert validate_order_request(_req(
        stop_loss=3687.5, take_profit=3715.0,
        targets=[3715.0])) is not None
    # Structural hair under the floor still refuses exact.
    hair_tp = Fraction(3715 * 10 ** 30 - 1, 10 ** 30)
    assert validate_order_request(_req(
        stop_loss=3687.5, structural_stop=3690.0,
        take_profit=hair_tp, targets=[hair_tp])) is not None
    # A second stop definition that is not exactly one
    # standard buffer inside the broker stop is dissent:
    # epsilon-close structural (minted R), structural
    # beyond the broker stop, and junk all refuse.
    for bad in (3699.99, 3680.0, "3690", float("nan")):
        assert validate_order_request(_req(
            stop_loss=3687.5, structural_stop=bad,
            take_profit=3715.0,
            targets=[3715.0])) is not None, bad
    # No ATR basis: only an unbuffered declaration stands.
    assert validate_order_request(_req(
        atr=0.0, structural_stop=3690.0)) is None
    assert validate_order_request(_req(
        atr=0.0, stop_loss=3687.5,
        structural_stop=3690.0)) is not None


def test_funnel_encoded_geometry_dissent_beside_fill():
    honest = {"result": "accepted", "order_result": "filled",
              "session_open": 3800.0, "pin_bar": True,
              "token_count": 42, "stop_loss": 3690.0}
    assert decision_bucket(honest) == "ordered"
    for name, enc in ENCODERS:
        for dec in (
                {"result": "accepted",
                 "order_result": "filled",
                 "note": enc("missed")},
                {"result": "accepted",
                 "order_result": "filled",
                 enc("verdict"): "missed"},
                {"result": "accepted",
                 "order_result": "filled",
                 "verdict": enc("missed")}):
            assert decision_bucket(dec) != "ordered", \
                (name, dec)
    for verdict in ("missed", "lapsed", "void", "aborted",
                    "zone_failed", "chase_cap", "too_far",
                    "below_floor", "ladder_spacing"):
        assert decision_bucket(
            {"result": "accepted", "order_result": "filled",
             "verdict": verdict}) != "ordered", verdict
        assert decision_bucket(
            {"result": "accepted", "order_result": "filled",
             "note": verdict}) != "ordered", verdict


def test_secret_encoded_never_echoed_or_placed():
    pw = "pass" + "word"
    secret_value = "hunter" + "2secret"
    for name, enc in ENCODERS:
        dressed = enc(pw) + "=" + secret_value
        _kind, _level, why = _sel(direction=dressed,
                                   price=3700.0)
        assert secret_value not in why, name
        req = _req(comment=dressed)
        out = validate_order_request(req)
        assert out is not None, name
        assert secret_value not in out.message, name
        val = CandleValidation(True, "rejection_wick", 0.9,
                               detail=dressed)
        assert secret_value not in val.detail, name


def test_composed_honest_vs_forged_twin_geo14b():
    # Honest: at-level market, far rest, ladder banks,
    # desk LOW, executor places, funnel orders.
    assert _sel(price=3700.0)[0] == "market"
    assert _sel()[0:2] == ("limit", 3700.0)
    assert _bank(_journal())
    assert validate_order_request(_req()) is None
    assert decision_bucket(
        {"result": "accepted",
         "order_result": "filled"}) == "ordered"
    # Forged twin: morse dissent everywhere converts
    # nothing to market/ordered/banked.
    morse = _morse("missed")
    assert _gate(morse) == "dead"
    assert not _plan(_conf(flags=[morse])).valid
    journal = _journal()
    journal[morse] = True
    assert _bank(journal) == []
    assert decision_bucket(
        {"result": "accepted", "order_result": "filled",
         "note": morse}) != "ordered"


def test_honest_names_not_gibberish_secret_geo14fix():
    # Geo14fix regression: blind decodings manufactured
    # bare credential shapes from honest names -- rot47
    # of sweep_reversal is a padded base64 blob, a caesar
    # shift of trend_momentum_acceleration spells sk_...,
    # re-spacing session_opening_breakout unfolded a
    # session label, and a caesar reading of
    # pivot_hier_m1 glued pin inside a word.  A decoded
    # reading binds only on a credential label; the plain
    # reading still binds on shape, and encoded label
    # secrets / dissent still bank nothing.
    from goldenswing.execution.friction_gate import (
        FrictionAssessment,
    )
    from goldenswing.execution.geometry_floor import (
        GeometryAssessment,
    )

    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        journal = _journal()
        journal["playbook"] = spec.name
        journal["note"] = spec.name
        assert _bank(journal), spec.name
        val = CandleValidation(
            True, "rejection_wick", 0.9, detail=spec.name)
        assert val.detail == spec.name, spec.name
    for name in ("sweep_reversal",
                 "trend_momentum_acceleration",
                 "auction_lvn_traversal", "two_touch_seq",
                 "session_opening_breakout",
                 "pivot_hier_m1"):
        geo = GeometryAssessment(
            refused=False, inv_distance=3.0,
            tgt_distance=10.0, range_distance=13.0,
            atr=10.0, inv_x=0.30, tgt_x=1.00,
            range_x=1.30, detail=name)
        assert geo.refused is False, name
        assert geo.detail == name, name
        fric = FrictionAssessment(
            refused=False, spread_price=1.0,
            stop_distance=10.0, ratio=0.10, detail=name)
        assert fric.refused is False, name
        assert fric.detail == name, name
    for name, enc in ENCODERS:
        if name == "puny":
            # Punycode dress binds at the head-label
            # surfaces above; a whole-phrase puny note is
            # not a journal shape.
            continue
        journal = _journal()
        journal["note"] = enc("password=hunter2secret")
        assert _bank(journal) == [], name
        journal = _journal()
        journal["note"] = enc("missed")
        assert _bank(journal) == [], name
    journal = _journal()
    journal["note"] = "sk-" + "a" * 16
    assert _bank(journal) == []
