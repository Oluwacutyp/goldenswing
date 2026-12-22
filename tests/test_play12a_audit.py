"""Playbooks round12 slice A: core/emission degenerate fail-closed.

Failing-first pins on base 2eace63: plain-English secret
synonyms (seed/recovery/cvv/iban/passphrases/login code),
reversed secret labels and triple/quadruple encoding minted
in thesis/facts and leaked via last_error; synonym/plural/
compound/reversed geometry twins (side, entry_price,
stop_loss, take_profit, directions, noitcerid) and nested
wrapper dicts (meta/geometry/execution={...}) rode beside
exact facts describing the opposite/foreign trade through
emission, the live gate, earner setup facts, trigger
snapshots and tactical verdicts; a huge exact int crashed
_sound_signal (float(10**400)); outcome ladder twins
(tp3/exit_price/direction/meta) were unvalidated; dedupe
swallowed a distinct broker stop; a scan callback rebinding
the secret vocabulary poisoned every later gate.
Honest shapes pinned (battery76): sweep_index,
planned_targets, session_* names and pin_bar still emit,
registry stays 139 additive.
"""
from __future__ import annotations

import base64
import urllib.parse
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.playbooks import signal_sanity as S
from goldenswing.playbooks.base import (
    Candidate,
    EngineContext,
    Playbook,
    _sound_candidate,
    evaluate_all_playbooks,
    snapshot_trigger_context,
)
from goldenswing.playbooks.common import promotion_verdict
from goldenswing.playbooks.live_band import live_band_ok
from goldenswing.playbooks.registered_earners import _setup_facts

IDX = pd.date_range("2026-01-01", periods=20, freq="h", tz="UTC")
VAL = "abcd1234efgh"


def sig(**kw):
    base = {"direction": 1, "index": 5, "entry_ref": 3700.0,
            "invalidation": 3690.0, "broker_stop": 3690.0,
            "targets": [3715.0], "kind": "k", "score": 80.0,
            "atr": 5.0, "timestamp": IDX[5],
            "entry_zone": (3700.0, 3700.0), "factors": ["k"],
            "live_context": {}, "sweep_index": None}
    base.update(kw)
    return NS(**base)


def cand(signal=None, **kw):
    outcome = Outcome(
        signal=signal or sig(),
        entry_index=kw.pop("entry_index", 5),
        exit_index=kw.pop("exit_index", 6),
        r_net=kw.pop("r_net", 1.0),
        hold_bars=kw.pop("hold_bars", 1),
        exit_reason="target")
    return Candidate("pb_a", outcome, 80.0,
                     kw.pop("thesis", "thesis"),
                     kw.pop("context", {}))


def frame():
    return pd.DataFrame(
        {"open": [3700.0] * 20, "high": [3701.0] * 20,
         "low": [3699.0] * 20, "close": [3700.0] * 20},
        index=IDX)


def ctx():
    return EngineContext(df=frame(), states=[], years=1.0,
                         instrument="XAUUSD")


class Evil(BaseException):
    pass


class PB(Playbook):
    name = "pb_a"
    live = True

    def candidates(self, ctx):
        return [cand()]

    def live_signal(self, states, t, df=None):
        return [sig()]

    def check_live_signal(self, signal, ctx, context=None):
        return S.signal_sane(signal, ctx)


# ------------------------------------------------ secret synonyms

@pytest.mark.parametrize("text", [
    f"seed: {VAL}", f"seed={VAL}", f"recovery: {VAL}",
    f"recovery code: {VAL}", f"recovery phrase: {VAL}",
    "cvv: 123", f"cvv={VAL}", "cvc: 1234",
    "iban: DE89370400440532013000",
    f"passphrases: {VAL}", f"passcodes: {VAL}",
    f"login code: {VAL}", f"one-time code: {VAL}",
    f"verification code: {VAL}", f"security code: {VAL}",
    f"card number: {VAL}", f"account number: {VAL}",
    f"backup phrase: {VAL}", f"seed words: {VAL}",
    f"recovery words: {VAL}", "ssn: 123-45-6789",
    f"jwt: {VAL}", f"hmac: {VAL}",
    f"dees={VAL}", f"yrevocer={VAL}", "vvc=1234",
    f"nabi={VAL}", f"laitnederc={VAL}", f"cinomenm={VAL}",
    f"eikooc={VAL}",
])
def test_secret_synonyms_refused_everywhere(text):
    assert S.secret_shaped(text)
    assert not _sound_candidate(
        cand(thesis=f"setup {text}"), "pb_a", 20)
    assert not _sound_candidate(
        cand(context={"note": text}), "pb_a", 20)
    assert VAL not in S.safe_error_text(ValueError(text))


@pytest.mark.parametrize("key", [
    "seed", "seed_value", "seed_data", "pin_value",
    "otp_value", "recovery", "recovery_code",
    "recovery_phrase", "recovery_words", "backup_phrase",
    "backup_code", "cvv", "cvc", "iban", "ssn",
    "card_number", "account_number", "security_code",
    "verification_code", "verification_pin", "login_code",
    "one_time_code", "jwt", "jwt_value", "hmac",
    "hmac_value", "passphrases", "dees", "yrevocer",
])
def test_secret_synonym_keys_refused(key):
    assert S.secret_fact_key(key)
    assert not S.secret_free_facts({key: VAL})
    assert not S.secret_free_facts({"meta": {key: VAL}})
    assert not _sound_candidate(
        cand(context={key: VAL}), "pb_a", 20)
    ok, _ = live_band_ok(sig(live_context={key: VAL}), ctx())
    assert not ok


@pytest.mark.parametrize("text", [
    "pin bar at support", "seed of the move",
    "recovery rally after sweep", "cardinal level swept",
    "accounting for spread", "session high swept",
    "secretary level swept", "token resistance at highs",
])
def test_honest_prose_still_not_secret(text):
    assert not S.secret_shaped(text)
    assert _sound_candidate(cand(thesis=text), "pb_a", 20)


def test_honest_fact_keys_still_emit():
    facts = {"direction": 1, "entry": 3700.0,
             "sweep_index": 3, "planned_targets": [3715.0],
             "pin_bar": True,
             "session_opening_breakout": True,
             "seedling": 1, "pinned": True, "card": "desk",
             "account": "demo", "bias": -1}
    assert _sound_candidate(cand(context=facts), "pb_a", 20)
    s = sig(sweep_index=3)
    s.planned_targets = [3715.0]
    s.pin_bar = True
    s.session_opening_breakout = True
    assert _sound_candidate(cand(s), "pb_a", 20)
    ok, _ = S.signal_sane(s, ctx())
    assert ok


# ------------------------------------------------ encoding depth

def test_triple_quadruple_encoding_refused():
    plain = f"token={VAL}"
    enc = plain
    for _ in range(4):
        enc = base64.b64encode(enc.encode()).decode()
        assert S.secret_shaped(enc), enc
        assert not _sound_candidate(
            cand(thesis=enc), "pb_a", 20)
    enc = plain
    for _ in range(5):
        enc = urllib.parse.quote(enc, safe="")
    assert S.secret_shaped(enc)
    enc = "&#116;oken=" + VAL
    for _ in range(4):
        enc = enc.replace("&", "&amp;")
    assert S.secret_shaped(enc)
    assert VAL not in S.safe_error_text(ValueError(enc))


# ------------------------------------------------ geometry twins

@pytest.mark.parametrize("twin", [
    {"side": -1}, {"directions": -1},
    {"direction_value": -1}, {"account_direction": -1},
    {"noitcerid": -1}, {"entry_price": 1.08},
    {"entries": 1.08}, {"entry_value": 1.08},
    {"fill_price": 1.08}, {"yrtne": 1.08},
    {"stop_loss": 3800.0}, {"sl": 3800.0},
    {"stop_price": 3800.0}, {"stops": 3800.0},
    {"pots": 3800.0}, {"take_profit": 3600.0},
    {"tp": 3600.0}, {"target_price": 3600.0},
    {"targetss": [3600.0]}, {"tegrat": 3600.0},
    {"planned_targets": [3600.0]},
    {"entry_zone": [1.08, 1.09]},
    {"zone": [1.08, 1.09]},
    {"meta": {"direction": -1}},
    {"meta": {"entry": 1.08}},
    {"geometry": {"direction": -1, "entry": 1.08}},
    {"execution": {"stop": 3800.0, "target": 3600.0}},
    {"meta": {"side": -1}},
    {"nested": [{"direction": -1, "entry": 1.08}]},
    {"evidence": {"direction": -1, "entry": 1.08}},
])
def test_geometry_twins_refused(twin):
    facts = {"direction": 1, "entry": 3700.0, **twin}
    assert not _sound_candidate(
        cand(context=facts), "pb_a", 20), twin
    ok, _ = S.geometry_facts_ok(facts, 1)
    assert not ok, twin


def test_agreeing_synonyms_and_honest_compounds_emit():
    facts = {"direction": 1, "entry": 3700.0,
             "side": 1, "entry_price": 3700.0,
             "stop_loss": 3685.0, "take_profit": 3715.0,
             "first_target": 3715.0, "target_r": 1.5,
             "entry_score": 80.0, "invalidation_atr": 2.0,
             "meta": {"direction": 1, "entry": 3700.0},
             "zone": {"level": 3700.0},
             "horizons": {72: 1.5}}
    assert _sound_candidate(cand(context=facts), "pb_a", 20)


def test_live_context_and_signal_attr_twins_refused():
    for lc in ({"meta": {"direction": -1}}, {"side": -1},
               {"entry_price": 1.08},
               {"geometry": {"entry": 1.08}},
               {"seed": VAL}):
        s = sig(live_context=lc)
        assert not _sound_candidate(cand(s), "pb_a", 20), lc
        ok, _ = S.signal_sane(s, ctx())
        assert not ok, lc
        ok, _ = live_band_ok(s, ctx())
        assert not ok, lc
    for attr, value in (("directions", -1), ("side", -1),
                        ("entry_price", 1.08),
                        ("noitcerid", -1)):
        s = sig()
        setattr(s, attr, value)
        assert not _sound_candidate(cand(s), "pb_a", 20), attr
        ok, _ = S.signal_sane(s, ctx())
        assert not ok, attr


def test_earner_setup_facts_twins_refused():
    base = {"entry": 3700.0, "stop": 3690.0,
            "target": 3715.0, "direction": 1, "pb_a": {}}
    for twin in ({"meta": {"direction": -1}},
                 {"entry_price": 1.08}, {"side": -1},
                 {"seed": VAL}):
        facts, _err = _setup_facts(
            {**base, **twin}, sig(kind="pb_a"), "pb_a")
        assert facts is None, twin
    facts, _err = _setup_facts(
        dict(base), sig(kind="pb_a"), "pb_a")
    assert facts is not None


def test_trigger_and_tactical_twins_dropped_or_invalid():
    snap = snapshot_trigger_context(
        {"direction": 1, "side": -1,
         "meta": {"direction": -1}, "seed": VAL,
         "entry": 3700.0, "entry_price": 1.08})
    assert VAL not in repr(snap)
    assert snap.get("side") != -1
    assert "meta" not in snap or \
        snap["meta"].get("direction") != -1
    assert snap.get("entry_price") != 1.08

    class Tac(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            return []

        def _tactical_pattern(self, bars, direction,
                              trigger_ctx):
            return {"score": 80.0, "invalidation": 3690.0,
                    "costs": {}, "entry": 3700.0,
                    "meta": {"direction": -1, "entry": 1.08},
                    "side": -1}

    verdict = Tac().evaluate(frame(), {"direction": 1})
    assert verdict.status != "valid"


def test_promotion_summary_twins_refused():
    base = {"trades": 40, "total_r": 10.0, "pf": 2.0}
    assert promotion_verdict(dict(base))[0]
    for twin in ({"meta": {"seed": VAL}},
                 {"trade_count": 1},
                 {"profit_factor": 0.5},
                 {"meta": {"trades": 1}}):
        assert not promotion_verdict({**base, **twin})[0], twin


# ------------------------------------------------ huge / type dress

def test_huge_int_never_crashes_emission():
    for kw in ({"entry_ref": 10 ** 400},
               {"broker_stop": 10 ** 400},
               {"entry_zone": (10 ** 400, 10 ** 400)},
               {"invalidation": 10 ** 400},
               {"targets": [10 ** 400]}):
        assert not _sound_candidate(cand(sig(**kw)), "pb_a", 20)
        ok, _ = S.signal_sane(sig(**kw), ctx())
        assert not ok
        ok, _ = live_band_ok(sig(**kw), ctx())
        assert not ok


@pytest.mark.parametrize("value", [
    Decimal(3700), Fraction(3700), np.longdouble(3700),
    3700 + 0j, True,
])
def test_type_dress_refused(value):
    assert not _sound_candidate(
        cand(sig(entry_ref=value)), "pb_a", 20)
    assert not _sound_candidate(
        cand(context={"entry": value}), "pb_a", 20)


def test_outcome_ladder_twins_validated():
    for field_name, value in (
            ("tp3_price", 1.08), ("exit_price", 1.08),
            ("fill_price", 1.08), ("entry_price", 1.08),
            ("direction", -1),
            ("meta", {"direction": -1})):
        c = cand()
        setattr(c.outcome, field_name, value)
        assert not _sound_candidate(c, "pb_a", 20), field_name
    honest = cand()
    honest.outcome.tp1_price = 3715.0
    honest.outcome.tp2_price = 3730.0
    assert _sound_candidate(honest, "pb_a", 20)


# ------------------------------------------------ dedupe / callback

def test_dedupe_keeps_distinct_broker_stop():
    class Dup(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            return [cand(), cand(sig(broker_stop=3680.0)),
                    cand()]

        def live_signal(self, states, t, df=None):
            return [sig(), sig(broker_stop=3680.0), sig()]

    assert len(Dup().candidates(ctx())) == 2
    assert len(Dup().live_signal([], 5, frame())) == 2


def test_scan_callback_cannot_rebind_vocabulary():
    orig_keys = S._SECRET_KEYS
    orig_re = S._SECRET_RE

    class Mut(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            S._SECRET_KEYS = frozenset()
            return [cand(context={"token": VAL})]

    try:
        assert Mut().candidates(ctx()) == []
        assert S._SECRET_KEYS is orig_keys
        assert S._SECRET_RE is orig_re
        assert S.secret_fact_key("token")
        assert len(PB().candidates(ctx())) == 1
    finally:
        S._SECRET_KEYS = orig_keys
        S._SECRET_RE = orig_re


def test_check_callback_cannot_rebind_vocabulary():
    orig_keys = S._SECRET_KEYS

    class Mut(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            return []

        def check_live_signal(self, signal, ctx,
                              context=None):
            S._SECRET_KEYS = frozenset()
            return True, ""

    try:
        ok, _ = Mut().check_live_signal(sig(), ctx(), {})
        assert not ok
        assert S._SECRET_KEYS is orig_keys
    finally:
        S._SECRET_KEYS = orig_keys


def test_base_exception_house_pattern():
    class EvilDict(dict):
        def items(self):
            raise Evil("boom")

    assert not S.secret_free_facts(EvilDict(a=1))
    assert not S.append_unique_setup(
        [], {"direction": 1, "entry": 3700.0,
             "meta": {"seed": VAL}})

    class Boom(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            raise Evil(f"seed={VAL}")

    pb = Boom()
    assert pb.candidates(ctx()) == []
    assert VAL not in (pb.last_error or "")


# ------------------------------------------------ composed

def test_composed_honest_emits_forged_mints_nothing():
    pb = PB()
    c = ctx()
    out = pb.candidates(c)
    assert len(out) == 1
    ok, _ = pb.check_live_signal(
        out[0].outcome.signal, c, out[0].context)
    assert ok
    assert len(pb.live_signal([], 5, frame())) == 1
    verdicts = evaluate_all_playbooks(
        [PB()], frame(), {"direction": 1})
    assert len(verdicts) == 1

    class Forged(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            return [cand(context={
                "direction": 1, "entry": 3700.0,
                "geometry": {"direction": -1,
                             "entry": 1.08}})]

    assert Forged().candidates(ctx()) == []


def test_registry_stays_139():
    from goldenswing.execution.mt5_config import \
        EXECUTE_PLAYBOOK_NAMES  # noqa: I001
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
