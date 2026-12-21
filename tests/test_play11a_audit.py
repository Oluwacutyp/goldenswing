"""Playbooks round11 slice A: core/emission degenerate fail-closed.

Failing-first pins on base 92aaeda: secret text in JSON/quoted/
arrow/homoglyph/zero-width dress minted in thesis/context and
leaked through last_error; dotless-i and non-text (tuple/int)
fact-key twins rode beside the exact key; the shared live gate
accepted Fraction dress emission refuses; a foreign-scale
entry_zone stapled to a gold entry minted; outcome ladder
fields (tp prices/flags) were never validated; candidate
dedupe swallowed distinct kind/fill trades; check/scan
callbacks rewrote ctx.df/trap/forecast contents in place and
the mutation persisted for later playbooks; custom
BaseException escaped check/signal_sane/evaluate_all/
import_state/secret_free seams; an EngineContext subclass
with flipping fields was accepted as the validated context.
Composed rehearsal: honest candidate emits and passes its
own gate, forged mints nothing, registry stays 139.
"""
from __future__ import annotations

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
)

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


# ------------------------------------------------ secret dress

@pytest.mark.parametrize("text", [
    f'"token": "{VAL}"', f"'token': '{VAL}'",
    f"token => {VAL}", f"token -> {VAL}",
    f'token = "{VAL}"', f"tok\u200ben={VAL}",
    f"t\u043eken={VAL}", f"to\u0301ken={VAL}",
    f"token\u00ad={VAL}", f"session_id={VAL}",
    f"mnemonic: {VAL}", f"seed phrase: {VAL}",
    f"api key: {VAL}", f"private key: {VAL}",
    f"access token: {VAL}", f"authorization={VAL}",
    f"cookie: session={VAL}", f"bearer: {VAL}",
    f"client secret: {VAL}",
])
def test_secret_dress_refused_everywhere(text):
    assert S.secret_shaped(text)
    assert not _sound_candidate(
        cand(thesis=f"setup {text}"), "pb_a", 20)
    assert not _sound_candidate(
        cand(context={"note": text}), "pb_a", 20)
    assert VAL not in S.safe_error_text(ValueError(text))


@pytest.mark.parametrize("text", [
    "token resistance at highs", "password pattern formed",
    "secretary level swept", "auth zone retest",
    "session high swept", "pin bar at support",
    "cookie cutter setup", "seed of the move",
])
def test_honest_prose_not_secret(text):
    assert not S.secret_shaped(text)


# ------------------------------------------------ fact twins

@pytest.mark.parametrize("twin", [
    "d\u0131rection", ("direction",), 1, True, None,
    b"direction", b"note",
])
def test_fact_key_twins_refused(twin):
    facts = {"direction": 1, twin: -1}
    assert not S.facts_keys_ok(facts, ("direction",))
    assert not _sound_candidate(
        cand(context=facts), "pb_a", 20)
    ok, _ = S.facts_match_signal(sig(), facts)
    assert not ok


def test_nested_int_key_facts_still_readable():
    # Nested horizon maps are data, not fact identity.
    assert _sound_candidate(
        cand(context={"horizons": {72: 1.5}}), "pb_a", 20)


# ------------------------------------------------ type dress

@pytest.mark.parametrize("kw", [
    {"direction": Fraction(1)},
    {"entry_ref": Fraction(3700)},
    {"score": Fraction(80)},
    {"targets": [Fraction(3715)]},
    {"atr": Fraction(5)},
])
def test_fraction_dress_refused_by_live_gate_too(kw):
    ok, _ = S.signal_sane(sig(**kw), ctx())
    assert not ok
    assert not _sound_candidate(cand(sig(**kw)), "pb_a", 20)


def test_foreign_scale_entry_zone_refused():
    foreign = sig(entry_zone=(1.08, 1.09))
    assert not _sound_candidate(cand(foreign), "pb_a", 20)
    ok, _ = S.signal_sane(foreign, ctx())
    assert not ok
    wide = sig(entry_zone=(3600.0, 3800.0))
    assert _sound_candidate(cand(wide), "pb_a", 20)


def test_outcome_ladder_fields_validated():
    for field_name, value in [
            ("tp1_price", 1.08), ("tp1_price", 3690.0),
            ("tp2_price", 3710.0), ("partial_taken", "yes"),
            ("tp1_taken", 1), ("wicked_inv", "no")]:
        c = cand()
        setattr(c.outcome, field_name, value)
        if field_name == "tp2_price":
            c.outcome.tp1_price = 3715.0
        assert not _sound_candidate(c, "pb_a", 20), field_name
    honest = cand()
    honest.outcome.tp1_price = 3715.0
    honest.outcome.tp2_price = 3730.0
    honest.outcome.partial_taken = True
    assert _sound_candidate(honest, "pb_a", 20)


# ------------------------------------------------ dedupe

def test_candidate_dedupe_keeps_distinct_kind_and_fill():
    class Dup(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            other = cand(sig(kind="other"), entry_index=6,
                         exit_index=7, hold_bars=1)
            return [cand(), other, cand()]

    assert len(Dup().candidates(ctx())) == 2


# ------------------------------------------------ callback TOCTOU

def test_check_callback_cannot_rewrite_ctx_contents():
    class Mut(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            return []

        def check_live_signal(self, signal, ctx, context=None):
            ctx.df.iloc[5, 3] = 1.08
            ctx.trap_features.iloc[0, 0] = True
            ctx.forecast_table["h"]["nested"].append(999)
            return True, ""

    c = ctx()
    c.trap_features = pd.DataFrame({"a": [False] * 20},
                                   index=IDX)
    c.forecast_table = {"h": {"nested": [1]}}
    Mut().check_live_signal(sig(), c, {})
    assert c.df.iloc[5, 3] == 3700.0
    assert not bool(c.trap_features.iloc[0, 0])
    assert c.forecast_table == {"h": {"nested": [1]}}


def test_scan_callback_cannot_rewrite_forecast_nested():
    class Mut(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            ctx.forecast_table["h"]["nested"].append(999)
            ctx.forecast_table["h"]["arr"][0] = 999.0
            return [cand()]

    c = ctx()
    c.forecast_table = {"h": {"nested": [1],
                              "arr": np.array([1.0, 2.0])}}
    assert len(Mut().candidates(c)) == 1
    assert c.forecast_table["h"]["nested"] == [1]
    assert c.forecast_table["h"]["arr"][0] == 1.0


def test_engine_context_subclass_refused():
    class EvilCtx(EngineContext):
        @property
        def df(self):
            raise Evil("boom")

        @df.setter
        def df(self, value):
            pass

    ec = object.__new__(EvilCtx)
    ec.__dict__.update(states=[], years=1.0,
                       instrument="XAUUSD",
                       start_balance=10_000.0,
                       forecast_table=None, trap_features=None)
    assert PB().candidates(ec) == []


# ------------------------------------------------ BaseException

def test_base_exception_house_pattern():
    class EvilOutcome:
        @property
        def signal(self):
            raise Evil("boom")

    class Checker(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            return []

        def check_context(self, candidate, ctx):
            return True, ""

    bad = Candidate("pb_a", EvilOutcome(), 80.0, "t", {})
    ok, _ = Checker().check_context(bad, ctx())
    assert not ok

    class EvilCtx:
        @property
        def instrument(self):
            raise Evil("boom")

        df = frame()

    ok, _ = S.signal_sane(sig(), EvilCtx())
    assert not ok

    class EvilList(list):
        def __iter__(self):
            raise Evil("boom")

    assert not S.secret_free_facts({"x": EvilList([1])})

    class EvilPB:
        name = "pb_a"

        @property
        def __dict__(self):
            raise Evil("boom")

        def evaluate(self, bars, ctx):
            return None

    verdicts = evaluate_all_playbooks(
        [EvilPB()], frame(), {"direction": 1})
    assert [v.status for v in verdicts] == ["invalid"]

    class Importer(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            return []

        def import_state(self, state):
            pass

    class EvilDesc:
        def __get__(self, obj, objtype=None):
            raise Evil("boom")

    Importer._processed = EvilDesc()
    try:
        Importer().import_state({})
    finally:
        del Importer._processed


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

    class Forged(Playbook):
        name = "pb_a"
        live = True

        def candidates(self, ctx):
            return [cand(sig(entry_ref=1.08,
                             invalidation=1.07,
                             broker_stop=1.07,
                             targets=[1.09],
                             entry_zone=(1.08, 1.08)))]

    assert Forged().candidates(ctx()) == []


def test_registry_stays_139():
    from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
