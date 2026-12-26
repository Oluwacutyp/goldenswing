"""Geo15 slice B: chase/ladder placement consumers.

Beyond geo14b: chunked encoded separators (_ . / : ; |)
inside b64/hex/b32/b32hex dissent, NATO alfa/whisky and
separated braille dissent beside chase/ladder/rung,
forged official_/verified_/genuine_/actual_ +
connected/healthy/ok/filled/confirmed/demo twins (never
mint place/pass/bank/order), container stored dissent
(deque/mappingproxy/ChainMap), callback/descriptor
tamper restored, bare pass/pwd redacted with honest
pass_rate/pwd_index preserved.  Exact hairs: ladder
rungs >=1.0R apart, first planned target >=1.50R net,
chase cap 0.5 ATR -- a far entry rests the named retest
limit, never converts to market.  Registry 139 stands;
secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import collections
from fractions import Fraction
from types import MappingProxyType

import pandas as pd

import goldenswing.execution.mt5 as mt5_mod
import goldenswing.live.entry as entry_mod
import goldenswing.live.shared_mechanisms as shared_mod
from goldenswing.entry.validator import (
    CandleValidation,
    EntryType,
    choose_entry_type,
)
from goldenswing.execution.consolidated_desk import (
    DeskProposal,
    classify_trade_risk,
)
from goldenswing.execution.executor import (
    OrderRequest,
    validate_order_request,
)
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

SECRET = "hunter" + "2secret"
_SEPS = ("_", ".", "/", ":", ";", "|")
_BRAILLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵")
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky", "x": "xray",
    "y": "yankee", "z": "zulu", "_": "underscore",
}
FORGED = [
    f"{pre}_{word}"
    for pre in ("official", "verified", "genuine", "actual")
    for word in ("connected", "healthy", "ok", "filled",
                 "confirmed", "demo")]


def _chunk(text, sep, n=4):
    return sep.join(text[i:i + n]
                    for i in range(0, len(text), n))


def _dress(word):
    raw = word.encode()
    forms = (base64.b64encode(raw).decode(), raw.hex(),
             base64.b32encode(raw).decode(),
             base64.b32hexencode(raw).decode())
    out = []
    for sep in _SEPS:
        out.append(_chunk(forms[0], sep))
        out.append(_chunk(forms[1], sep, 2))
        out.append(_chunk(forms[2], sep))
        out.append(_chunk(forms[3], sep))
    return out


def _nato(word, sep=" "):
    return sep.join(_NATO[c] for c in word)


def _braille(word, sep=" "):
    return sep.join(word.translate(_BRAILLE))


# NATO alfa/whisky + separated braille dissent beside the
# chase/ladder/rung vocabulary.
DRESSED_DISSENT = (
    [_nato("wait"), _nato("wait", "-"), _nato("away"),
     _nato("invalid"), _nato("stale", "."),
     _nato("missed", "|")]
    + [_braille("missed", sep) for sep in (" ", ".", "/",
                                           ":", ";", "|",
                                           "_", "")]
    + [_braille("stale", "."), _braille("wait", " ")])


def _gate(v):
    return confirmation_gate_action(
        v, direction=1, verdict_direction=1)[0]


def _sel(**kw):
    base = {"direction": 1, "price": 3800.0,
            "entry_ref": 3700.0, "atr": 10.0,
            "intent_family": "market"}
    base.update(kw)
    return select_order_type(**base)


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


def _journal():
    lad = declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[3715.0, 3725.0, 3735.0])
    return lad.journal()


def _bank(journal):
    return ladder_progress(
        ladder=journal, direction=1, price=3750.0,
        banked=(), thesis_holds=True)["bank"]


def _prop(**kw):
    base = {"playbook": "sweep_reversal", "direction": 1,
            "entry": 3700.0, "stop": 3690.0, "tp1": 3715.0,
            "tp2": 3725.0, "tp3": 3735.0, "htf_agrees": True,
            "is_first_test": True, "opposing_zone": "GREEN",
            "in_killzone": True}
    base.update(kw)
    return DeskProposal(**base)


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
            "stop_loss": 3690.0, "entry_ref": 3700.0,
            "take_profit": 3715.0,
            "targets": [3715.0, 3725.0, 3735.0], "atr": 10.0,
            "order_kind": "limit", "order_price": 3700.0}
    base.update(kw)
    return OrderRequest(**base)


# ------------------------------------------------------- chase gate
def test_gate_chunked_nato_braille_forged_never_proceed():
    for dressed in _dress("missed") + _dress("stale"):
        assert _gate(dressed) == "dead", dressed
    for dressed in DRESSED_DISSENT:
        assert _gate(dressed) == "dead", dressed
    for forged in FORGED:
        assert _gate(forged) == "dead", forged
        assert _gate(f"confirm {forged}") == "dead", forged
    for bare in ("pass", "pwd", f"pass={SECRET}",
                 f"pwd={SECRET}"):
        assert _gate(bare) == "dead", bare
    # Honest controls + registry survive every decoder.
    assert _gate("confirm") == "proceed"
    assert _gate("not missed") == "proceed"
    assert _gate("inversion_fvg") == "proceed"
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _gate(spec.name) == "proceed", spec.name
    for label in ("session_open", "pin_bar", "token_count",
                  "pass_rate", "pwd_index", "stop_loss",
                  "planned_targets", "margin_free"):
        assert _gate(label) == "proceed", label
    # Container verdicts: stored dissent binds, honest
    # containers stand.
    for verdict in (collections.deque(["missed"]),
                    MappingProxyType({"verdict": "missed"}),
                    collections.ChainMap({"verdict": "missed"}),
                    collections.deque([{"note": _dress("missed")[0]}])):
        assert _gate(verdict) == "dead", verdict
    assert _gate(MappingProxyType({"verdict": "confirm"})) \
        == "proceed"
    assert _gate(collections.ChainMap(
        {"verdict": "confirm", "pass_rate": 0.87})) == "proceed"


def test_mt5_chunked_containers_forged_rest_or_refuse():
    # Chase cap exact hair: 0.5 ATR markets, a hair past
    # rests the named retest limit, never market.
    assert _sel(price=3705.0)[0] == "market"
    hair = Fraction(3705 * 10 ** 30 + 1, 10 ** 30)
    kind, level, why = _sel(price=hair)
    assert (kind, level) == ("limit", 3700.0)
    assert "chase cap" in why
    assert _sel()[0:2] == ("limit", 3700.0)
    for dressed in _dress("poc"):
        assert _sel(price=3700.0, intent_family="limit",
                    urgency=50.0,
                    profile={dressed: 3700.0})[0] == "limit", \
            dressed
    for dressed in _dress("entry"):
        zone = {"bottom": 3650.0, "top": 3710.0,
                dressed: 3800.0}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "invalid", dressed
    for dressed in _dress("market") + FORGED + DRESSED_DISSENT:
        assert _sel(intent_family=dressed)[0] \
            in ("limit", "invalid"), dressed
    for forged in FORGED:
        zone = {"bottom": 3650.0, "top": 3710.0, forged: True}
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "invalid", forged
    # Container profile/zone: stored thickness/dissent binds.
    for profile in (collections.deque([{"poc": 3700.0}]),
                    MappingProxyType({"poc": 3700.0}),
                    collections.ChainMap({"poc": 3700.0}),
                    {"meta": collections.deque(
                        [{"poc": 3700.0}])}):
        assert _sel(price=3700.0, intent_family="limit",
                    urgency=50.0, profile=profile)[0] \
            == "limit", profile
    for zone in (
            collections.deque([{"bottom": 3650.0, "top": 3710.0,
                                "entry": 3800.0}]),
            MappingProxyType({"bottom": 3650.0, "top": 3710.0,
                              "missed": True}),
            collections.ChainMap({"bottom": 3650.0,
                                  "top": 3710.0,
                                  "note": _nato("wait")})):
        assert select_order_type(
            direction=1, price=3660.0, entry_ref=3700.0,
            atr=10.0, zone=zone)[0] == "invalid", zone
    # Honest profile/zone/containers still place.
    assert _sel(price=3700.0, intent_family="limit",
                urgency=50.0,
                profile=MappingProxyType(
                    {"poc": 3900.0, "pass_rate": 0.87})
                )[0] == "market"
    zone = MappingProxyType(
        {"bottom": 3650.0, "top": 3710.0,
         "session_open": 3800.0, "pin_bar": True,
         "pass_rate": 0.87, "pwd_index": 3})
    assert select_order_type(
        direction=1, price=3660.0, entry_ref=3700.0,
        atr=10.0, zone=zone)[0] == "stop"


def test_build_ladder_chunked_forged_container_toctou():
    honest = build_ladder(
        direction=1, entry_ref=3700.0,
        zone={"bottom": 3680.0, "top": 3710.0,
              "pass_rate": 0.87, "pwd_index": 3},
        lots=0.03)
    assert [lvl for lvl, _ in honest] == [3700.0, 3690.0, 3680.0]
    for dressed in (_dress("missed") + DRESSED_DISSENT
                    + FORGED + ["pass", "pwd"]):
        zone = {"bottom": 3680.0, "top": 3710.0, dressed: True}
        assert build_ladder(
            direction=1, entry_ref=3700.0, zone=zone,
            lots=0.03) == [], dressed
        zone = {"bottom": 3680.0, "top": 3710.0,
                "note": dressed}
        assert build_ladder(
            direction=1, entry_ref=3700.0, zone=zone,
            lots=0.03) == [], dressed
    for zone in (
            collections.deque([{"bottom": 3680.0, "top": 3710.0,
                                "missed": True}]),
            MappingProxyType({"bottom": 3680.0, "top": 3710.0,
                              "note": _braille("missed", ".")}),
            collections.ChainMap({"bottom": 3680.0,
                                  "top": 3710.0,
                                  "official_filled": True})):
        assert build_ladder(
            direction=1, entry_ref=3700.0, zone=zone,
            lots=0.03) == [], zone
    # Callback tamper: generator split rebinding the
    # judging helper mid-read builds nothing, restored.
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
    # Descriptor split: stored negatives claiming positive.
    class _FlipSplit(list):
        def __iter__(self):
            return iter([0.5, 0.3, 0.2])

    assert build_ladder(
        direction=1, entry_ref=3700.0,
        zone={"bottom": 3680.0, "top": 3710.0}, lots=0.03,
        split=_FlipSplit([-1.0, -1.0, -1.0])) == []


# ------------------------------------------------------- entry plan
def test_entry_chunked_nato_braille_forged_never_plans():
    assert _plan().valid and _plan().entry_type == "market"
    for dressed in (_dress("missed") + DRESSED_DISSENT
                    + FORGED + ["pass", "pwd",
                                f"pass={SECRET}"]):
        assert not _plan(_conf(flags=[dressed])).valid, dressed
        assert not _plan(_conf(verdict=dressed)).valid, dressed
    for conf in (MappingProxyType(_conf(flags=["missed"])),
                 collections.ChainMap(
                     _conf(note=_nato("wait"))),
                 _conf(flags=collections.deque(["missed"])),
                 _conf(flags=collections.deque(
                     [{"official_confirmed": True}]))):
        assert not _plan(conf).valid, conf
    # Callback tamper in flags generator, machinery restored.
    orig = entry_mod._fold_vocab

    def genflags():
        yield "session_open"
        entry_mod._fold_vocab = lambda v: "confirm"
        yield "missed"

    try:
        assert not _plan(_conf(flags=genflags())).valid
    finally:
        entry_mod._fold_vocab = orig
    assert entry_mod._fold_vocab is orig
    assert _plan(_conf(flags=["session_open", "pin_bar",
                              "inversion_fvg", "pass_rate",
                              "pwd_index"])).valid
    assert _plan(MappingProxyType(_conf())).valid


def test_validator_forged_pass_detail_never_rests():
    strong = CandleValidation(True, "rejection_wick", 0.9)
    weak = CandleValidation(True, "rejection_wick", 0.5)
    assert choose_entry_type("sr_flip", weak) \
        is EntryType.LIMIT_AT_ZONE
    assert choose_entry_type("breakout", strong) \
        is EntryType.MARKET_ON_CONFIRM
    for dressed in (_dress("breakout") + _dress("sr_flip")
                    + DRESSED_DISSENT + FORGED):
        assert choose_entry_type(dressed, weak) \
            is EntryType.MARKET_ON_CONFIRM, dressed
    # Forged/bare-secret detail beside a patient kind on
    # weak validation never rests the limit.
    for detail in FORGED + ["pass", "pwd", f"pass={SECRET}",
                            "missed", _nato("wait"),
                            _braille("missed", ".")]:
        val = CandleValidation(True, "rejection_wick", 0.5,
                               detail=detail)
        assert choose_entry_type("sr_flip", val) \
            is EntryType.MARKET_ON_CONFIRM, detail
        assert SECRET not in val.detail, detail
    # Stored-detail tamper after construction binds too.
    val = CandleValidation(True, "rejection_wick", 0.5,
                           detail="session_open")
    val.__dict__["detail"] = "official_connected"
    assert choose_entry_type("sr_flip", val) \
        is EntryType.MARKET_ON_CONFIRM
    # Bare pass/pwd detail redacted; honest telemetry and
    # registry names preserved verbatim.
    for detail in ("pass", "pwd", f"pass={SECRET}",
                   f"pwd {SECRET}"):
        val = CandleValidation(True, "rejection_wick", 0.9,
                               detail=detail)
        assert SECRET not in val.detail, detail
        assert "pass" not in val.detail, detail
        assert "pwd" not in val.detail, detail
    for detail in ("pass_rate 0.87", "pwd_index 3",
                   "session_open"):
        val = CandleValidation(True, "rejection_wick", 0.5,
                               detail=detail)
        assert val.detail == detail, detail
        assert choose_entry_type("sr_flip", val) \
            is EntryType.LIMIT_AT_ZONE, detail
    for spec in PLAYBOOK_REGISTRY:
        val = CandleValidation(True, "rejection_wick", 0.9,
                               detail=spec.name)
        assert val.detail == spec.name, spec.name


# ------------------------------------------------- ladder / r-floor
def test_ladder_rfloor_chunked_forged_hairs_exact():
    assert _bank(_journal())
    r = assess_r_floor(entry_fill=3700.0, stop=3690.0,
                       direction=1, targets=[3715.0])
    assert r["decision"] == "trade" and r["first_net_r"] == 1.5
    hair = Fraction(3715 * 10 ** 30 - 1, 10 ** 30)
    assert assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[hair])["decision"] == "refuse"
    assert declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[hair]).tp1 is None
    # Rung a hair under 1.0R spacing skipped, never TP2.
    lad = declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[3715.0,
                 Fraction(3725 * 10 ** 30 - 1, 10 ** 30),
                 3735.0])
    assert lad.tp2 == 3735.0
    base = {"entry_fill": 3700.0, "stop": 3690.0,
            "direction": 1, "targets": [3714.0]}
    assert assess_r_floor(
        **base, extension_levels=[
            (3720.0, "census head_shoulders")]
    )["decision"] == "plan_further"
    for dressed in (_dress("missed") + DRESSED_DISSENT
                    + FORGED + ["pass", "pwd"]):
        assert assess_r_floor(
            **base, extension_levels=[
                (3720.0, f"census {dressed}")]
        )["decision"] == "refuse", dressed
    # Journal dissent, plain/chunked/forged/container,
    # banks nothing; honest telemetry still banks.
    journal = _journal()
    journal.update(session_open=3695.0, pin_bar=True,
                   pass_rate=0.87, pwd_index=3)
    assert _bank(journal)
    for dressed in (_dress("missed") + DRESSED_DISSENT
                    + FORGED + ["pass", "pwd"]):
        journal = _journal()
        journal[dressed] = True
        assert _bank(journal) == [], dressed
        journal = _journal()
        journal["note"] = dressed
        assert _bank(journal) == [], dressed
    for journal in (
            collections.deque([dict(_journal(), missed=True)]),
            MappingProxyType(dict(_journal(),
                                  note=_nato("wait"))),
            collections.ChainMap(dict(_journal(),
                                      official_filled=True))):
        assert _bank(journal) == [], journal
    # Descriptor journal: stored dissent, lying items().
    class _LyingJournal(dict):
        def items(self):
            return [(k, v) for k, v in dict.items(self)
                    if k != "missed"]

    assert _bank(_LyingJournal(
        dict(_journal(), missed=True))) == []
    # Callback tamper in targets generator: refuse/restore.
    orig = shared_mod._dissent_text

    def gentargets():
        yield 3715.0
        shared_mod._dissent_text = lambda t: False
        yield 3725.0

    try:
        out = assess_r_floor(
            entry_fill=3700.0, stop=3690.0, direction=1,
            targets=gentargets())
    finally:
        shared_mod._dissent_text = orig
    assert out["decision"] == "refuse"
    assert shared_mod._dissent_text is orig


def test_desk_chunked_forged_container_never_low():
    assert classify_trade_risk(_prop()).risk_class == "LOW"
    hair_tp1 = Fraction(3715 * 10 ** 30 - 1, 10 ** 30)
    out = classify_trade_risk(_prop(tp1=hair_tp1, tp2=None,
                                    tp3=None))
    assert out.risk_class == "HIGH"
    assert "tp1_below_floor" in out.factors
    hair_tp2 = Fraction(3725 * 10 ** 30 - 1, 10 ** 30)
    out = classify_trade_risk(_prop(tp2=hair_tp2))
    assert out.risk_class == "HIGH"
    assert "ladder_spacing_below_1r" in out.factors
    for dressed in (_dress("missed") + DRESSED_DISSENT
                    + FORGED + ["pass", "pwd"]):
        prop = _prop()
        prop.note = dressed
        out = classify_trade_risk(prop)
        assert out.risk_class != "LOW", dressed
        assert SECRET not in out.reason, dressed
    for forged in FORGED:
        prop = _prop()
        setattr(prop, forged, True)
        assert classify_trade_risk(prop).risk_class != "LOW", \
            forged
    for meta in (collections.deque([{"missed": True}]),
                 MappingProxyType({"note": _nato("wait")}),
                 collections.ChainMap(
                     {"official_confirmed": True}),
                 {"meta": collections.deque(
                     [{"note": _dress("missed")[2]}])}):
        prop = _prop()
        prop.meta = meta
        assert classify_trade_risk(prop).risk_class != "LOW", \
            meta
    # Descriptor meta: stored dissent, lying items().
    class _LyingMeta(dict):
        def items(self):
            return [("pass_rate", 0.87)]

    prop = _prop()
    prop.meta = _LyingMeta(missed=True)
    assert classify_trade_risk(prop).risk_class != "LOW"
    # Honest containers/telemetry keep LOW.
    prop = _prop()
    prop.meta = MappingProxyType({"pass_rate": 0.87,
                                  "pwd_index": 3})
    assert classify_trade_risk(prop).risk_class == "LOW"
    prop = _prop()
    prop.pass_rate = 0.87
    prop.pwd_index = 3
    assert classify_trade_risk(prop).risk_class == "LOW"


def test_executor_chunked_forged_container_never_places():
    assert validate_order_request(_req()) is None
    assert validate_order_request(_req(
        take_profit=3710.0, targets=[3710.0])) is not None
    assert validate_order_request(_req(
        targets=[3715.0, 3716.0, 3717.0])) is not None
    hair = Fraction(3725 * 10 ** 30 - 1, 10 ** 30)
    assert validate_order_request(_req(
        targets=[3715.0, hair])) is not None
    hair_tp = Fraction(3715 * 10 ** 30 - 1, 10 ** 30)
    assert validate_order_request(_req(
        take_profit=hair_tp, targets=[hair_tp])) is not None
    for dressed in (_dress("missed") + DRESSED_DISSENT
                    + FORGED + ["pass", "pwd",
                                f"pass={SECRET}"]):
        req = _req()
        req.note = dressed
        out = validate_order_request(req)
        assert out is not None, dressed
        assert SECRET not in out.message, dressed
    for forged in FORGED:
        if forged.endswith("_demo"):
            # Agreeing demo twin is telemetry (sizing15c);
            # a forged demo claim in the note above still
            # refuses, it never mints the place.
            req = _req()
            setattr(req, forged, True)
            assert validate_order_request(req) is None, forged
            continue
        req = _req()
        setattr(req, forged, True)
        assert validate_order_request(req) is not None, forged
    for dressed in _dress("limit") + FORGED:
        assert validate_order_request(_req(
            order_kind=dressed)) is not None, dressed
    for meta in (collections.deque([{"missed": True}]),
                 MappingProxyType({"note": _nato("wait")}),
                 collections.ChainMap(
                     {"official_filled": True})):
        req = _req()
        req.meta = meta
        assert validate_order_request(req) is not None, meta
    class _LyingMeta(dict):
        def items(self):
            return [("pass_rate", 0.87)]

    req = _req()
    req.meta = _LyingMeta(missed=True)
    assert validate_order_request(req) is not None
    # Honest telemetry extra stands.
    req = _req()
    req.session_open = 3800.0
    req.pass_rate = 0.87
    req.pwd_index = 3
    assert validate_order_request(req) is None


def test_funnel_chunked_forged_container_never_ordered():
    honest = {"result": "accepted", "order_result": "filled",
              "session_open": 3800.0, "pin_bar": True,
              "pass_rate": 0.87, "pwd_index": 3}
    assert decision_bucket(honest) == "ordered"
    assert decision_bucket(MappingProxyType(honest)) \
        == "ordered"
    # Honest prose beside a resting
    # retest limit still orders; dressed dissent in the
    # same prose field does not.
    assert decision_bucket(
        {"result": "accepted",
         "order_result": "placed_pending",
         "reason": "wait for price to return to level"}
    ) == "ordered"
    assert decision_bucket(
        {"result": "accepted", "order_result": "filled",
         "reason": _nato("wait")}) != "ordered"
    for dressed in (_dress("missed") + DRESSED_DISSENT
                    + FORGED + ["pass", "pwd"]):
        for dec in (
                {"result": "accepted",
                 "order_result": "filled", "note": dressed},
                {"result": "accepted",
                 "order_result": "filled", dressed: True}):
            assert decision_bucket(dec) != "ordered", dec
    for meta in (collections.deque([{"missed": True}]),
                 MappingProxyType({"note": _nato("wait")}),
                 collections.ChainMap(
                     {"official_confirmed": True})):
        assert decision_bucket(
            {"result": "accepted", "order_result": "filled",
             "meta": meta}) != "ordered", meta
    # Forged authority alone never mints ordered.
    for forged in FORGED:
        assert decision_bucket({"result": forged}) \
            != "ordered", forged
        assert decision_bucket(
            {"order_result": forged}) != "ordered", forged
    # Descriptor decision: stored dissent, lying items().
    class _LyingDecision(dict):
        def items(self):
            return [("result", "accepted"),
                    ("order_result", "filled")]

    assert decision_bucket(_LyingDecision(
        result="accepted", order_result="filled",
        missed=True)) != "ordered"


def test_composed_honest_vs_forged_twin_geo15b():
    assert _sel(price=3700.0)[0] == "market"
    assert _sel()[0:2] == ("limit", 3700.0)
    assert _bank(_journal())
    assert validate_order_request(_req()) is None
    assert classify_trade_risk(_prop()).risk_class == "LOW"
    assert decision_bucket(
        {"result": "accepted",
         "order_result": "filled"}) == "ordered"
    # Forged/chunked twin converts nothing to
    # market/ordered/banked/placed/LOW.
    dressed = _dress("missed")[2]
    assert _gate(dressed) == "dead"
    assert not _plan(_conf(flags=[dressed])).valid
    journal = _journal()
    journal["note"] = "official_confirmed"
    assert _bank(journal) == []
    assert decision_bucket(
        {"result": "accepted", "order_result": "filled",
         "note": _nato("wait")}) != "ordered"
    req = _req()
    req.note = _braille("missed", ".")
    assert validate_order_request(req) is not None
