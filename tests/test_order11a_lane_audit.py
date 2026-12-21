"""Order round11 slice A audit: contract/result normalization.

NEW degenerate shapes beyond order10a/exec11a: plural /
compound / outcome synonym fields beside a DONE claim, a
broker message dissenting from its ok claim, a clean refusal
carrying fill facts with NO retcode, Greek/Coptic twin respellings, small-caps /
percent-encoded / filler-verb secret dress, JWT/PEM shapes,
spaced login digits, secret dress in the request identity
fields, and Decimal/Fraction/longdouble hairs rounding across
the volume / price / geometry boundaries in float64.  Every
degenerate fails closed named; honest shapes still pass.
"""
from __future__ import annotations

import re
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    AccountState,
    OrderRequest,
    OrderResult,
    normalize_order_result,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.mt5 import MT5Executor

SEC = "S3cr3t" + "Value99"
LOGIN = "1234" + "5678"


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


def done(**kw):
    d = {"ok": True, "ticket": 7001, "price": 2000.0,
         "volume": 0.04, "retcode": 10009, "message": "",
         "reason_code": None}
    d.update(kw)
    return NS(**d)


class StrictFake(FakeMT5):
    """Terminal rules: strict comment, canonical enums only."""

    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
        return super().order_send(request)


# --- (1) plural / compound / outcome synonym dissent -----------
@pytest.mark.parametrize("key,value", [
    ("states", "rejected"), ("statuses", "rejected"),
    ("order_status", "rejected"),
    ("execution_state", "rejected"),
    ("fill_state", "unfilled"), ("is_filled", False),
    ("has_filled", False), ("was_rejected", True),
    ("outcome", "rejected"), ("result", "rejected"),
    ("disposition", "cancelled"),
    ("deal_status", "rejected"),
    ("trade_state", "rejected"), ("order_state", 5),
    ("deal_state", 5), ("fill_status", "cancelled"),
    ("is_executed", False), ("was_filled", False),
    ("rejection", True), ("cancellation", True),
])
def test_normalize_compound_synonym_dissent(key, value):
    obj = done()
    setattr(obj, key, value)
    res = normalize_order_result(obj)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_normalize_compound_synonym_agreeing_passes():
    obj = done()
    obj.order_status = "filled"
    obj.is_filled = True
    assert normalize_order_result(obj).ok is True


def test_normalize_plural_synonym_generator_dissent():
    obj = done()
    obj.states = (x for x in ["rejected"])
    res = normalize_order_result(obj)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    obj2 = done()
    obj2.outcome = {"rejected"}
    assert normalize_order_result(obj2).ok is False


# --- (2) broker message dissenting from the ok claim ------------
@pytest.mark.parametrize("msg", [
    "order rejected by broker", "not filled",
    "request cancelled", "execution failed",
    "order expired unfilled", "trade denied",
])
def test_normalize_message_dissent_beside_done(msg):
    res = normalize_order_result(done(message=msg))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("msg", [
    "filled successfully", "order executed",
    "done", "partially filled",
])
def test_normalize_message_fill_beside_refusal(msg):
    res = normalize_order_result(NS(
        ok=False, ticket=7001, price=2000.0, volume=0.04,
        retcode=10006, message=msg,
        reason_code="order.rejected"))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_normalize_message_agreeing_still_passes():
    assert normalize_order_result(
        done(message="done")).ok is True
    res = normalize_order_result(NS(
        ok=False, ticket=None, price=0.0, volume=0.0,
        retcode=10006, message="order rejected",
        reason_code="order.rejected"))
    assert res.ok is False
    assert res.reason_code == "order.rejected"
    # Battery73: own deterministic retry narration riding a
    # DONE fill is not dissent (first send proven not
    # executed); dissent outside that clause still flips.
    assert normalize_order_result(done(
        message="done | comment 'GS_T1' invalid locally "
                "(Invalid \"comment\" argument); resent once "
                "with minimal comment 'GS'")).ok is True
    assert normalize_order_result(done(
        message="done | deviation 201 rejected "
                "(Invalid \"deviation\" argument); resent "
                "once with conservative deviation 20")
    ).ok is True
    res = normalize_order_result(done(
        message="order rejected by broker | comment 'GS_T1' "
                "invalid locally (x); resent once with "
                "minimal comment 'GS'"))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# --- (3) fill facts / bid-ask contradictions --------------------
def test_refusal_fill_facts_no_retcode_unknown():
    res = OrderResult(False, ticket=7001, price=2000.0,
                      volume=0.04, reason_code="order.rejected")
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert res.ticket == 7001


def test_refusal_ticket_only_still_clean():
    res = OrderResult(False, ticket=7001,
                      reason_code="order.rejected")
    assert res.reason_code == "order.rejected"


def test_crossed_bid_ask_evidence_preserved_for_runner():
    # The runner judges incoherent tick evidence as
    # outcome-unknown (order9a); the contract must not quietly
    # drop it and launder the fill clean.
    res = OrderResult(True, ticket=7001, price=2000.0,
                      volume=0.04, retcode=10009,
                      bid=2100.0, ask=1900.0)
    assert res.bid == 2100.0 and res.ask == 1900.0


# --- (4) Greek / Coptic twin respellings ------------------------
@pytest.mark.parametrize("key", [
    "\u03c4icket",        # Greek tau
    "tick\u03b5t",        # Greek epsilon
    "r\u03b5tcode",       # Greek epsilon
    "\u2ca6icket",        # Coptic capital ti
    "tick\u0435t",        # Cyrillic e (control: already folds)
    "\u03bfk",            # Greek omicron + k twins "ok"
])
def test_normalize_greek_twin_unreadable(key):
    obj = done()
    setattr(obj, key, 10006)
    res = normalize_order_result(obj)
    assert res.ok is False
    assert res.reason_code == "order.result_unreadable"


# --- (5) secret dress beyond order10a ---------------------------
@pytest.mark.parametrize("msg", [
    "\u1d18assword=" + SEC,          # small-caps P
    "\u1d1boken=" + SEC,             # small-caps T
    "\ua731ecret=" + SEC,            # small-caps S
    "p%61ssword=" + SEC,             # percent-encoded key
    "password%25253D" + SEC,         # triple-encoded =
    "password was " + SEC,
    "password -> " + SEC,
    "password|" + SEC,
    "(password) " + SEC,
    "login: 1234 5678",
    "account: 1234 5678 9012",
    "Basic abcd-efgh" + SEC,
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0."
     "signaturepart99"),
    "-----BEGIN PRIVATE KEY----- " + SEC,
])
def test_result_message_secret_dress_redacted(msg):
    out = OrderResult(False, message=msg).message
    assert SEC not in out
    assert LOGIN not in out.replace(" ", "")
    assert "5678" not in out
    assert "signaturepart99" not in out


def test_result_message_ordinary_wording_stands():
    for wording in ("password check failed at terminal",
                    "basic margin check failed",
                    "login refused by broker",
                    "token bucket empty, retry later"):
        res = OrderResult(False, message=wording,
                          reason_code="order.rejected")
        assert res.message == wording


# --- (6) secret dress in request identity / account name --------
@pytest.mark.parametrize("field", ["comment", "alert_id"])
def test_request_identity_secret_dress_refused(field):
    refusal = validate_order_request(
        req(**{field: "password=" + SEC}))
    assert refusal is not None and refusal.ok is False
    assert SEC not in refusal.message
    snap = snapshot_order_request(
        req(**{field: "token=" + SEC}))
    assert isinstance(snap, OrderResult) and snap.ok is False


def test_account_identity_secret_dress_redacted():
    state = AccountState(balance=100.0, equity=100.0,
                         server="password=" + SEC,
                         name="token=" + SEC,
                         company="secret=" + SEC)
    for value in (state.server, state.name, state.company):
        assert value is None or SEC not in value


# --- (7) exact hairs across float64 boundaries ------------------
def test_volume_decimal_hair_below_min_refused():
    refusal = validate_order_request(
        req(volume=Decimal("0.00099999999999999999")))
    assert refusal is not None and refusal.ok is False
    assert validate_order_request(
        req(volume=Decimal("0.001"))) is None


def test_volume_fraction_hair_above_max_refused():
    refusal = validate_order_request(
        req(volume=Fraction(10000000000000001, 100000000000000)))
    assert refusal is not None and refusal.ok is False


def test_volume_longdouble_hair_below_min_refused():
    np = pytest.importorskip("numpy")
    if np.finfo(np.longdouble).eps >= 1e-16:
        pytest.skip("longdouble is float64 here")
    refusal = validate_order_request(req(
        volume=np.longdouble("0.00099999999999999999")))
    assert refusal is not None and refusal.ok is False


def test_stop_decimal_hair_inside_epsilon_floor_refused():
    # Exact distance 0.0199999999999999999 < floor 0.02, but
    # float64 rounds the stop onto the floor boundary.
    refusal = validate_order_request(req(
        stop_loss=Decimal("1999.9800000000000001"),
        take_profit=2020.0, targets=[2020.0]))
    assert refusal is not None and refusal.ok is False
    # A hair beyond the floor is a real (if thin) stop: passes.
    assert validate_order_request(req(
        stop_loss=Decimal("1999.9799999999999999"))) is None


def test_price_decimal_hair_above_cap_refused():
    refusal = validate_order_request(req(
        entry_ref=Decimal("10000000.0000000001"),
        stop_loss=9990000.0, take_profit=None, targets=[]))
    assert refusal is not None and refusal.ok is False


def test_target_spacing_fraction_hair_refused():
    # Spacing exactly at/below the relative epsilon floor in
    # exact arithmetic; float64 rounds the rungs apart.
    a = Fraction(2020)
    b = a + Fraction(2020, 100000) - Fraction(1, 10 ** 15)
    refusal = validate_order_request(req(
        take_profit=None, targets=[a, b]))
    assert refusal is not None and refusal.ok is False


# --- (8) composed rehearsals through the strict fake ------------
def test_composed_sane_request_sends_strict():
    fake = StrictFake()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is True
    assert len(fake.sent) == 1
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                        fake.sent[0]["comment"])


@pytest.mark.parametrize("kw", [
    {"volume": Decimal("0.00099999999999999999")},
    {"comment": "password=" + SEC},
    {"stop_loss": Decimal("1999.9800000000000001")},
])
def test_composed_degenerate_request_never_sent(kw):
    fake = StrictFake()
    res = MT5Executor(fake).place_order(req(**kw))
    assert res.ok is False
    assert fake.sent == []
    assert SEC not in res.message


def test_composed_killzone_geometry_never_clean_take():
    # Owner killzone: short at 3719.9 vs tick 3668 — a DONE
    # claim dissented by its own state field never books.
    obj = NS(ok=True, ticket=7001, price=3719.9, volume=0.01,
             retcode=10009, message="done", reason_code=None,
             order_status="rejected")
    res = normalize_order_result(obj)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
