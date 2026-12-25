"""Exec round14 slice B: runner dispatch audit.

NEW shapes beyond round13: stored-container lies (a list/
deque/set/tuple/Counter subclass whose __iter__ answers the
agreeing claim while its stored elements dissent),
generator/iterator extra fields flipping the judged
identity mid-scan, fresh dissent phrases (authorization
revoked / owner vetoed / must not execute / never got
filled), separator dress (outcome->rejected, hex-entity
and double-percent equals), number-word and Fraction
claims, forged-authority synonyms (permission/consent/
mandate/owner_approved), callback rebinding of helper
code/defaults and in-place vocabulary clearing past the
census snapshot, and secret tails (JWT/sk-/seed-phrase/
spaced card).  Every degenerate fails closed; honest
owner payloads still place.  Scratch only.
"""
from collections import Counter, deque
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5
from test_order6a_lane_audit import PB, _gate_runner, _live_runner, _live_sig, _req

import goldenswing.execution.funnel as fn
import goldenswing.execution.mt5_runner as mr
import goldenswing.execution.runner as rn
import goldenswing.execution.validity as va
from goldenswing.execution import funnel, validity
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import (
    _candidate_dissent,
    _feed_dissent,
    _safe_refusal_text,
    _tick_dissent,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.execution.runner import _signal_ok


def _cand(**kw):
    sig = NS(direction=1, score=80.0, entry_ref=2000.0,
             invalidation=1990.0, targets=[2030.0], atr=10.0,
             index=100, **kw)
    return _candidate_dissent(
        sig, 1, "XAUUSD", 260101, 2000.0, 1990.0)


def _sig_ok(**kw):
    return _signal_ok(
        NS(direction=1, score=80.0, index=100, **kw),
        bar_t=100, n_bars=200)


def _bucket(**kw):
    return funnel.decision_bucket(
        {"result": "accepted", "order_result": "filled",
         **kw})


def _alive(**kw):
    ctx = {"direction": 1, "level": 2000.0,
           "invalidation": 1990.0, "price": 2000.0,
           "atr": 10.0, **kw}
    return validity.rejudge(
        validity.ValidityState(prior=0.8),
        validity.gather_evidence(ctx),
        validity.EvidenceWeights()).alive


def _place(tmp_path, mutate=None):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    if mutate:
        mutate(r, sig)
    stats = {}
    r._place_live_order(PB, sig, stats)
    return r, stats


# --------------------------------------- container lies
class _EvilList(list):
    def __iter__(self):
        return iter(["buy"])


class _EvilNested(list):
    def __iter__(self):
        return iter([{"direction": 1}])


class _EvilDeque(deque):
    def __iter__(self):
        return iter(["buy"])


class _EvilSet(set):
    def __iter__(self):
        return iter(["buy"])


class _EvilTuple(tuple):
    def __iter__(self):
        return iter(["buy"])


class _SubCounter(Counter):
    pass


@pytest.mark.parametrize("kw", [
    {"side": _EvilList(["sell"])},
    {"nested": _EvilNested([{"direction": -1}])},
    {"side": _EvilDeque(["sell"])},
    {"side": _EvilSet(["sell"])},
    {"side": _EvilTuple(("sell",))},
    {"side": _SubCounter(["sell"])},
    {"eligible": type("EL", (list,), {
        "__iter__": lambda s: iter([True])})([False])},
    {"environment": type("EL", (list,), {
        "__iter__": lambda s: iter(["demo"])})(["live"])},
])
def test_container_lies_refused_everywhere(kw):
    assert _cand(**kw) is not None
    assert _sig_ok(**kw) is False
    assert _alive(**kw) is False
    # Funnel has no direction context (a filled sell is an
    # honest short); eligibility/environment container
    # lies beside a fill still mint no order.
    if set(kw) & {"eligible", "environment"}:
        assert _bucket(**kw) != "ordered"


def test_container_lie_feed_tick_refused():
    feed = NS(environment=type("EL", (list,), {
        "__iter__": lambda s: iter(["demo"])})(["live"]))
    assert _feed_dissent(feed, "XAUUSD") is not None
    tick = {"symbol": type("EL", (list,), {
        "__iter__": lambda s: iter(["XAUUSD"])})(
            ["EURUSD"])}
    assert _tick_dissent(tick, "XAUUSD") is not None


def test_container_lie_live_place_refused(tmp_path):
    r, stats = _place(
        tmp_path,
        lambda r, s: setattr(s, "side", _EvilList(["sell"])))
    assert r.executor.orders == []
    assert stats.get("executed", 0) == 0


def test_stored_agreeing_container_still_passes():
    # Stored elements are the claim: stored buy under a
    # lying sell iterator is agreement, not dissent.
    class SellIter(list):
        def __iter__(self):
            return iter(["sell"])

    assert _cand(side=SellIter(["buy"])) is None
    assert _sig_ok(side=["buy"]) is True
    assert _bucket(side=["buy"]) == "ordered"
    assert _alive(side=["buy"]) is True


# --------------------------------- generator TOCTOU flips
def test_generator_extra_field_flip_refused():
    sig = NS(direction=1, score=80.0, entry_ref=2000.0,
             invalidation=1990.0, targets=[2030.0],
             atr=10.0, index=100)

    def gen():
        yield "buy"
        sig.direction = -1

    sig.side = gen()
    assert _candidate_dissent(
        sig, 1, "XAUUSD", 260101, 2000.0, 1990.0) is not None


def test_generator_flip_live_place_refused(tmp_path):
    def mut(r, s):
        def gen():
            yield "buy"
            s.direction = -1

        s.side = gen()

    r, _stats = _place(tmp_path, mut)
    assert r.executor.orders == []


def test_generator_flip_signal_funnel_validity():
    sig = NS(direction=1, score=80.0, index=100)

    def gen():
        yield "buy"
        sig.direction = -1

    sig.side = gen()
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False

    dec = {"result": "accepted", "order_result": "filled"}

    def gen2():
        yield "ok"
        dec["order_result"] = "unfilled"

    dec["flags"] = gen2()
    assert funnel.decision_bucket(dec) != "ordered"

    ctx = {"direction": 1, "level": 2000.0,
           "invalidation": 1990.0, "price": 2000.0,
           "atr": 10.0}

    def gen3():
        yield "buy"
        ctx["direction"] = -1

    ctx["side"] = gen3()
    assert validity.rejudge(
        validity.ValidityState(prior=0.8),
        validity.gather_evidence(ctx),
        validity.EvidenceWeights()).alive is False


def test_account_generator_flip_refused(tmp_path):
    r = _gate_runner(tmp_path)
    acct = {"trade_mode": 0, "equity": 67500.0,
            "balance": 67500.0, "free_margin": 67500.0,
            "margin": 0.0}

    def gen():
        yield "ok"
        acct["trade_mode"] = 2

    acct["flags"] = gen()
    r.feed = NS(account_state=lambda: acct)
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


# -------------------------------------- fresh dissent phrases
@pytest.mark.parametrize("phrase", [
    "authorization revoked", "owner vetoed",
    "must not execute", "never got filled",
    "permission withdrawn", "consent revoked",
    "execution forbidden", "approval rescinded",
    "not authorized to trade", "do not place this order",
])
def test_fresh_phrase_dissent_everywhere(phrase):
    assert _cand(note=phrase) is not None
    assert _sig_ok(note=phrase) is False
    assert _bucket(note=phrase) != "ordered"
    assert _alive(note=phrase) is False


def test_honest_phrases_still_pass():
    for phrase in ("authorization granted", "owner approved",
                   "filled at market", "execution confirmed"):
        assert _cand(note=phrase) is None, phrase
        assert _sig_ok(note=phrase) is True, phrase


# ---------------------------------------- separator dress
@pytest.mark.parametrize("note", [
    "outcome->rejected", "outcome=>rejected",
    "side->sell", "eligible->false", "magic->999999",
    "direction->-1", "outcome&#x3d;rejected",
    "outcome%253Drejected", "side&#x3D;sell",
])
def test_separator_dress_note_refused(note):
    assert _cand(note=note) is not None
    assert _sig_ok(note=note) is False
    assert _alive(note=note) is False


def test_separator_honest_note_still_passes():
    assert _cand(note="outcome->accepted") is None
    assert _cand(note="side->buy") is None


# --------------------------- number words / Fraction claims
@pytest.mark.parametrize("kw", [
    {"side": "minus one"}, {"side": "negative one"},
    {"side": Fraction(-1, 1)},
    {"eligible": "zero"}, {"eligible": Fraction(0, 1)},
    {"can_trade": "zero"}, {"halted": "one"},
    {"live": "one"}, {"vetoed": "one"},
])
def test_number_word_fraction_claims_refused(kw):
    assert _cand(**kw) is not None
    assert _sig_ok(**kw) is False
    assert _alive(**kw) is False


def test_number_word_agreement_still_passes():
    assert _cand(side="plus one") is None
    assert _cand(eligible="one") is None
    assert _sig_ok(eligible="one") is True


def test_fraction_hair_caps_still_refused(tmp_path):
    for extra in (
            {"leverage": Fraction(100000000000001, 10 ** 10)},
            {"margin_level": Fraction(
                10000000000000001, 10 ** 9)}):
        r = _gate_runner(tmp_path)
        acct = {"trade_mode": 0, "equity": 67500.0,
                "balance": 67500.0, "free_margin": 67500.0,
                "margin": 0.0, **extra}
        r.feed = NS(account_state=lambda a=acct: a)
        res = r._place_order_gated(r.executor, _req())
        assert res.ok is False and r.executor.orders == []


# --------------------------------- forged-authority synonyms
@pytest.mark.parametrize("kw", [
    {"permission": False}, {"permission": "denied"},
    {"consent": False}, {"consent": "revoked"},
    {"mandate": "revoked"}, {"owner_approved": False},
    {"owner_approval": "denied"}, {"go_ahead": False},
    {"green_light": False}, {"sign_off": False},
    {"ratified": False}, {"endorsed": False},
    {"verdict": "refused"}, {"ruling": "refused"},
    {"authority": "vetoed"},
])
def test_authority_synonym_dissent_everywhere(kw):
    assert _cand(**kw) is not None
    assert _sig_ok(**kw) is False
    assert _bucket(**kw) != "ordered"
    assert _alive(**kw) is False


def test_authority_agreement_still_passes():
    assert _cand(permission=True) is None
    assert _cand(permission="granted") is None
    assert _cand(owner_approved=True) is None
    assert _sig_ok(permission=True) is True
    assert _bucket(permission=True) == "ordered"
    assert _alive(permission=True) is True


# --------------------------- callback vocab/code/defaults pin
def _restore_after(mutate):
    snap = mr._census12_vocab_snapshot()
    try:
        mutate()
    finally:
        mr._census12_vocab_restore(snap)


def test_callback_helper_code_defaults_pinned():
    helpers = [
        (mr, "_identity_dissent"), (mr, "_claim_scalars"),
        (mr, "_candidate_dissent"),
        (mr, "_phrase_dissent_text"),
        (mr, "_acct_plain_dissent"),
        (mr, "_decoded_note_fields"),
        (mr, "_feed_dissent_fields"), (mr, "_tick_dissent"),
        (rn, "_signal_ok"), (rn, "_plain_dissent"),
        (va, "gather_evidence"), (va, "_claim_scalars13"),
    ]
    for mod, name in helpers:
        fn_obj = getattr(mod, name)
        code, defaults = fn_obj.__code__, fn_obj.__defaults__
        kwdefaults = fn_obj.__kwdefaults__

        def mutate(f=fn_obj):
            f.__code__ = (lambda *a, **k: None).__code__
            if f.__defaults__:
                f.__defaults__ = tuple(
                    99 if isinstance(x, int) else x
                    for x in f.__defaults__)
            if f.__kwdefaults__:
                f.__kwdefaults__ = {
                    k: None for k in f.__kwdefaults__}

        _restore_after(mutate)
        assert fn_obj.__code__ is code, name
        assert fn_obj.__defaults__ == defaults, name
        assert fn_obj.__kwdefaults__ == kwdefaults, name
    assert _cand(side="sell") is not None
    assert _sig_ok(side="sell") is False
    assert _alive(side="sell") is False


def test_callback_vocab_cleared_in_place_restored():
    _restore_after(lambda: mr._KEY_CONFUSABLES.clear())
    sig = NS(direction=1, score=80.0, index=100)
    _twin = "m\u0251gic"
    setattr(sig, _twin, 999999)
    assert mr._respelled_twin_fields(
        sig, ("direction", "score", "index", "magic"))
    _restore_after(lambda: fn._HOMOGLYPHS.clear())
    assert _bucket(note="refus\u0435d") != "ordered"


def test_callback_class_method_rebind_pinned():
    orig = mr.MT5Runner._place_order_gated
    _restore_after(lambda: setattr(
        mr.MT5Runner, "_place_order_gated",
        lambda s, e, r: None))
    assert mr.MT5Runner._place_order_gated is orig


# --------------------------------------------------- secrets
def test_secret_tails_redacted():
    jwt = _safe_refusal_text(
        "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0"
        ".signaturepart done")
    assert "eyJzdWIiOiIxIn0" not in jwt
    assert "signaturepart" not in jwt
    sk = _safe_refusal_text("key sk-proj-abcdefgh12345678")
    assert "abcdefgh12345678" not in sk
    seed = _safe_refusal_text(
        "seed: abandon ability able about above absent done")
    assert "ability" not in seed
    card = _safe_refusal_text(
        "card 4111 1111 1111 1111 done")
    assert "4111" not in card


def test_honest_identifiers_not_redacted():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert _safe_refusal_text(
            f"{name} refused") == f"{name} refused", name
    assert _safe_refusal_text("token_count=3") == \
        "token_count=3"


# ------------------------------------------- composed honest
def test_composed_honest_candidate_places(tmp_path):
    def mut(r, s):
        s.session_label = "london"
        s.session_score = 80
        s.session_direction = 1
        s.pin_bar = True
        s.sweep_index = 90
        s.planned_targets = [2030.0]
        s.token_count = 3
        s.fencing_token = 12345
        s.permission = True
        s.note = "authorization granted"

    r, stats = _place(tmp_path, mut)
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1


def test_honest_strict_fake_places(tmp_path):
    fake = FakeMT5(base_price=2000.0, stops_level_points=50,
                   balance=67500.0)
    executor = MT5Executor(mt5_module=fake, magic=260101)
    r = _gate_runner(tmp_path)
    res = r._place_order_gated(executor, _req())
    assert res.ok is True and res.ticket
    assert fake.positions_store[0].volume == \
        pytest.approx(0.04)
