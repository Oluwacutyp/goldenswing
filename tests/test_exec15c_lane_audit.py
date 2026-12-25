"""Exec round15 slice C: executor / funnel / callbacks.

Failing-first on base c9e1152: chunked base64/hex/base32/
base32hex, embedded NATO and braille dissent/authority in
extras/notes/reasons minted ordered in the funnel, booked a
clean TAKE in the executor and placed through the callback
dispatch (alert extras/factors were dropped unread); forged
authority/halt/live extras on a request or account validated
clean; pass/pwd/passwd secret dress leaked through the
executor/funnel scrubbers (chunked tails through callbacks)
while honest pwd_changed_at was eaten; a friction ratio past
the exact 0.10 bar ordered; and a place_order callback
rebinding the phrase judges disarmed later dispatches.
Honest pass_rate / pwd_changed_at, all 139 registry names,
the exact demo/halt/friction boundaries and exactly-once
duplicate/unknown handling must survive.  Scratch only.
"""
from __future__ import annotations

import base64
from types import SimpleNamespace as NS

import pytest

import goldenswing.execution.callbacks as cb
import goldenswing.execution.executor as exmod
from goldenswing.alerts.callbacks import AlertAction
from goldenswing.execution import funnel as fn
from goldenswing.execution.callbacks import (
    ExecutionCallbackHandler,
)
from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    gold_spec,
)

SEC = "S3cr3t" + "Value99"
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu",
}
_BRAILLE = {
    "a": "⠁", "b": "⠃", "c": "⠉", "d": "⠙", "e": "⠑",
    "f": "⠋", "g": "⠛", "h": "⠓", "i": "⠊", "j": "⠚",
    "k": "⠅", "l": "⠇", "m": "⠍", "n": "⠝", "o": "⠕",
    "p": "⠏", "q": "⠟", "r": "⠗", "s": "⠎", "t": "⠞",
    "u": "⠥", "v": "⠧", "w": "⠺", "x": "⠭", "y": "⠽",
    "z": "⠵", " ": " ",
}


def _chunk(text, sep=" ", size=4):
    return sep.join(
        text[i:i + size]
        for i in range(0, len(text), size))


def _dress(phrase):
    """Every exec15c costume of one dissent phrase."""
    return [
        _chunk(base64.b64encode(
            phrase.encode()).decode()),
        _chunk(base64.b64encode(
            phrase.encode()).decode(), "-", 3),
        _chunk(phrase.encode().hex()),
        _chunk(phrase.encode().hex(), ":", 2),
        _chunk(base64.b32encode(
            phrase.encode()).decode()),
        _chunk(base64.b32hexencode(
            phrase.encode()).decode(), "-"),
        base64.b32hexencode(phrase.encode()).decode(),
        " ".join(_NATO[c] for c in phrase if c in _NATO),
        "note " + " ".join(
            _NATO[c] for c in phrase if c in _NATO)
        + " today",
        "".join(_BRAILLE[c] for c in phrase),
        "note " + "".join(
            _BRAILLE[c] for c in phrase) + " today",
    ]


_PHRASES = ["rejected", "owner vetoed", "not taken",
            "halted", "live account",
            "authorization revoked"]


def _bucket(**kw):
    dec = {"result": "accepted", "order_result": "filled"}
    dec.update(kw)
    return fn.decision_bucket(dec)


def _req(**kw):
    req = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.01,
        stop_loss=1990.0, entry_ref=2000.0,
        targets=[2020.0], alert_id="a1")
    for key, value in kw.items():
        setattr(req, key, value)
    return req


# ------------------------------------------------- funnel
@pytest.mark.parametrize("phrase", _PHRASES)
def test_funnel_dressed_dissent_never_ordered(phrase):
    for shape in _dress(phrase):
        assert _bucket(note=shape) != "ordered", shape
        assert _bucket(reason=shape) != "ordered", shape
        assert _bucket(
            detail={"note": shape}) != "ordered", shape
        assert _bucket(
            note=[shape]) != "ordered", shape


def test_funnel_not_taken_honest_label_refused():
    # The plain NOT TAKEN card is a refusal, never an order;
    # dressed, it must not mint one either.
    assert _bucket(result="not_taken",
                   order_result=None) == "refused"
    assert _bucket(note="not taken") != "ordered"
    dec = fn.terminal_decision(
        {"result": "accepted", "order_result": "filled",
         "note": _dress("not taken")[0]})
    assert dec["result"] is None
    assert dec["order_result"] is None


def test_funnel_friction_exact_boundary():
    assert _bucket(friction_ratio=0.10) == "ordered"
    assert _bucket(friction_ratio=0.11) != "ordered"
    assert _bucket(
        note="spread/stop=0.10") == "ordered"
    assert _bucket(
        note="spread/stop=0.11") != "ordered"
    assert fn.classify_reason(
        "spread/stop=0.11") == "gate.friction"
    assert fn.classify_reason(
        "spread/stop=0.10") != "gate.friction"
    for shape in _dress("friction"):
        assert fn.classify_reason(
            shape) == "gate.friction", shape


def test_funnel_honest_fields_ordered():
    assert _bucket(note="pass_rate=0.83") == "ordered"
    assert _bucket(
        note="pwd_changed_at=2026-12-01") == "ordered"
    assert _bucket(pass_rate=0.83,
                   pwd_changed_at="2026-12-01",
                   authority=True, halted=False,
                   environment="demo") == "ordered"


# ----------------------------------------------- executor
@pytest.mark.parametrize("phrase", _PHRASES)
def test_executor_dressed_detail_unknown(phrase):
    for shape in _dress(phrase):
        res = normalize_order_result(NS(
            ok=True, ticket=5001, price=2000.0,
            volume=0.01, message="done", retcode=10009,
            detail=shape))
        assert res.ok is False, shape
        assert res.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("kw", [
    {"note": "owner vetoed"},
    {"authority": False},
    {"authority": "vetoed"},
    {"owner_approved": False},
    {"mandate": "revoked"},
    {"halted": True},
    {"environment": "live"},
    {"is_demo": False},
    {"note": ["owner vetoed"]},
    {"detail": {"authority": False}},
    {"comment": "owner vetoed"},
    {"comment": "halted"},
])
def test_executor_forged_authority_extra_refused(kw):
    assert validate_order_request(_req(**kw)) is not None
    snap = snapshot_order_request(_req(**kw))
    assert isinstance(snap, OrderResult)
    assert snap.ok is False


def test_executor_dressed_extra_refused():
    for shape in _dress("owner vetoed"):
        assert validate_order_request(
            _req(note=shape)) is not None, shape
        assert validate_order_request(
            _req(comment=shape)) is not None, shape


def test_executor_honest_request_stands():
    req = _req(comment="GS_sweep_reversal",
               pass_rate=0.83,
               pwd_changed_at="2026-12-01",
               authority=True, halted=False,
               environment="demo")
    assert validate_order_request(req) is None
    assert isinstance(
        snapshot_order_request(req), OrderRequest)


# ---------------------------------------------- callbacks
class _Ex:
    def __init__(self, acct=None, result=None, on_place=None):
        self.orders = []
        self.acct = acct
        self.result = result
        self.on_place = on_place

    def account_state(self):
        return self.acct or NS(
            balance=67500.0, equity=67500.0,
            free_margin=67500.0, margin=0.0,
            currency="USD", trade_mode=0,
            trade_allowed=True, leverage=500)

    def open_risk(self, spec):
        return (0.0, 0)

    def positions(self):
        return []

    def pending_orders(self):
        return []

    def place_order(self, req):
        self.orders.append(req)
        if self.on_place is not None:
            self.on_place()
        return self.result or OrderResult(
            True, ticket=5001, price=2000.0,
            volume=req.volume, message="done",
            retcode=10009)


def _alert(**kw):
    alert = {
        "alert_id": "a1", "instrument": "XAUUSD",
        "mode": "live", "kind": "sweep_reversal",
        "direction": 1, "direction_label": "BUY",
        "score": 80.0, "entry_ref": 2000.0,
        "invalidation": 1990.0, "targets": [2030.0],
        "atr": 10.0, "bar_index": 1, "factors": {}}
    alert.update(kw)
    return NS(**alert)


def _handler(tmp_path, ex=None):
    ex = ex or _Ex()
    handler = ExecutionCallbackHandler(
        executor=ex, paper_executor=_Ex(),
        guards=RiskGuards(
            str(tmp_path / "r.json"), RiskConfig()),
        journal=TradeJournal(str(tmp_path / "j.jsonl")),
        spec=gold_spec(), risk_pct=0.01)
    return handler, ex


@pytest.mark.parametrize("kw", [
    {"note": "owner vetoed"},
    {"authority": False},
    {"halted": True},
    {"environment": "live"},
    {"factors": {"note": "owner vetoed"}},
    {"factors": {"authority": False}},
    {"factors": {"halted": True}},
])
def test_callback_alert_dissent_never_places(tmp_path, kw):
    handler, ex = _handler(tmp_path)
    text = handler.handle(
        AlertAction.EXECUTE, _alert(**kw))
    assert ex.orders == []
    assert "refused" in text


def test_callback_dressed_alert_never_places(tmp_path):
    for shape in _dress("owner vetoed"):
        handler, ex = _handler(tmp_path)
        handler.handle(
            AlertAction.EXECUTE, _alert(note=shape))
        assert ex.orders == [], shape
        handler, ex = _handler(tmp_path)
        handler.handle(
            AlertAction.EXECUTE,
            _alert(factors={"note": shape}))
        assert ex.orders == [], shape


def test_callback_dressed_account_never_places(tmp_path):
    for shape in _dress("halted") + _dress("live account"):
        acct = NS(
            balance=67500.0, equity=67500.0,
            free_margin=67500.0, margin=0.0,
            currency="USD", trade_mode=0,
            trade_allowed=True, leverage=500, note=shape)
        handler, ex = _handler(tmp_path, _Ex(acct=acct))
        handler.handle(AlertAction.EXECUTE, _alert())
        assert ex.orders == [], shape
    acct = NS(
        balance=67500.0, equity=67500.0,
        free_margin=67500.0, margin=0.0, currency="USD",
        trade_mode=0, trade_allowed=True, leverage=500,
        authority=False)
    handler, ex = _handler(tmp_path, _Ex(acct=acct))
    handler.handle(AlertAction.EXECUTE, _alert())
    assert ex.orders == []


def test_callback_demo_halt_exact(tmp_path):
    handler, ex = _handler(tmp_path)
    text = handler.handle(AlertAction.EXECUTE, _alert())
    assert len(ex.orders) == 1 and "EXECUTE" in text
    acct = NS(
        balance=67500.0, equity=67500.0,
        free_margin=67500.0, margin=0.0, currency="USD",
        trade_mode=2, trade_allowed=True, leverage=500)
    handler, ex = _handler(tmp_path, _Ex(acct=acct))
    handler.handle(AlertAction.EXECUTE, _alert())
    assert ex.orders == []
    handler, ex = _handler(tmp_path)
    handler.guards._state.update(
        halted=True, halt_reason="x",
        halt_causes=["consecutive_losses"],
        consecutive_losses=6)
    handler.handle(AlertAction.EXECUTE, _alert())
    assert ex.orders == []


def test_callback_exactly_once_duplicate_unknown(tmp_path):
    handler, ex = _handler(tmp_path)
    alert = _alert()
    handler.handle(AlertAction.EXECUTE, alert)
    text = handler.handle(AlertAction.EXECUTE, alert)
    assert len(ex.orders) == 1
    assert "duplicate" in text
    handler, ex = _handler(tmp_path)
    text = handler.handle("bogus", _alert())
    assert ex.orders == [] and "unknown" in text
    text = handler.handle(
        AlertAction.EXECUTE, NS(alert_id=None))
    assert ex.orders == [] and "unknown" in text
    # Unknown outcome (dissent beside DONE) keeps the claim:
    # a re-tap never places a second order.
    handler, ex = _handler(tmp_path, _Ex(result=NS(
        ok=True, ticket=5001, price=2000.0, volume=0.01,
        message="done", retcode=10009,
        detail="owner vetoed")))
    alert = _alert()
    handler.handle(AlertAction.EXECUTE, alert)
    handler.handle(AlertAction.EXECUTE, alert)
    assert len(ex.orders) == 1


def test_callback_rebinding_never_disarms(tmp_path):
    saved = (cb._phrase_dissent_text,
             exmod._phrase_claims, fn._phrase_dissent)

    def rebind():
        cb._phrase_dissent_text = lambda value: False
        exmod._phrase_claims = lambda *a, **k: (False, False)
        fn._phrase_dissent = lambda value: False

    try:
        handler, ex = _handler(
            tmp_path, _Ex(on_place=rebind))
        handler.handle(AlertAction.EXECUTE, _alert())
        assert len(ex.orders) == 1
        # The next dispatch still judges dissent, and the
        # request/funnel judges still refuse it.
        handler2, ex2 = _handler(tmp_path)
        handler2.handle(
            AlertAction.EXECUTE,
            _alert(alert_id="a2", note="owner vetoed"))
        assert ex2.orders == []
        assert validate_order_request(
            _req(note="rejected")) is not None
        assert _bucket(note="owner vetoed") != "ordered"
    finally:
        (cb._phrase_dissent_text, exmod._phrase_claims,
         fn._phrase_dissent) = saved


def test_callback_honest_alert_places(tmp_path):
    handler, ex = _handler(tmp_path)
    handler.handle(AlertAction.EXECUTE, _alert(
        factors={"pass_rate": 0.83,
                 "pwd_changed_at": "2026-12-01",
                 "authority": True, "halted": False}))
    assert len(ex.orders) == 1


# ------------------------------------------------ secrets
def test_pass_pwd_secret_dress_redacted():
    shapes = [
        f"pass={SEC}", f"pass: {SEC}",
        f"the pass is {SEC}", f"pwd={SEC}",
        f"pwd is {SEC}", f"passwd={SEC}",
        f"passwd: {SEC}",
        f"pass={SEC[:4]} {SEC[4:]}",
        "password=" + _chunk(
            base64.b64encode(SEC.encode()).decode()),
    ]
    for shape in shapes:
        assert SEC not in OrderResult(
            False, message=shape).message, shape
        assert SEC not in fn._redact_secrets(shape), shape
        assert SEC not in cb._redact_secret_dress(shape), shape
    assert SEC[4:] not in cb._redact_secret_dress(shape)


@pytest.mark.parametrize("shape", [
    "pass_rate=0.83", "pass_rate: 83%",
    "pwd_changed_at=2026-12-01",
    "pwd_changed_at: 2026-12-01T00:00:00Z",
])
def test_honest_pass_pwd_fields_survive(shape):
    assert OrderResult(
        False, message=shape).message == shape
    assert fn._redact_secrets(shape) == shape
    assert cb._redact_secret_dress(shape) == shape


def test_registry_names_survive():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert OrderResult(
            True, ticket=5001, price=2000.0, volume=0.01,
            message=name, retcode=10009).message == name
        assert fn._redact_secrets(name) == name, name
        assert cb._redact_secret_dress(name) == name, name
        assert _bucket(note=name) == "ordered", name
