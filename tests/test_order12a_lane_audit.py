"""Order round12 slice A — contract/result, deeper.

Beyond exec12a/order11a: compound/camel/plural/reversed and
plain-English dissent beside DONE/reject/pending, bytes and
slots-nested dissent, refusal fill facts laundered by
sanitizing a hair/absurd/string volume or price, snapshot
float conversion laundering Decimal/Fraction/longdouble
hairs across boundaries validate judged exact, plain-phrase
and encoded (base64/hex) secret dress, pin-dress comments,
and a callback inside order_send clearing detail vocab /
rebinding phrase, synonym or redaction triggers.  Honest
shapes (sweep_index, planned_targets, session_*, pin_bar,
token_count, fencing_token, <redacted>, all 139 registry
names, retry narration) must survive.
"""
from __future__ import annotations

import base64
import re
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

import goldenswing.execution.executor as ex_mod
from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.mt5 import MT5Executor, safe_order_comment
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

SEC = "S3cr3t" + "Value99"


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


class StrictFake(FakeMT5):
    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
        return super().order_send(request)


def scripted(result, **fake_kw):
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return result(request) if callable(result) else result
    return F(**fake_kw)


# ---------------- plain / compound / reversed phrase dissent
@pytest.mark.parametrize("msg", [
    "not successful", "fill failed", "order void",
    "wasn't filled", "never executed", "execution failure",
    "failed execution", "no execution", "rejected_by_broker",
    "orderRejected", "not_filled", "fill_rejected",
    "rejections occurred", "cancellation confirmed",
    "placement failed", "refusal from broker",
    "unable to fill", "could not fill", "cannot execute",
    "insufficient margin", "no money", "market is closed",
    "trading disabled", "invalid stops", "requote",
    "off quotes", "price changed", "zero fill",
    "order was cancelled by broker", "fills rejected",
])
def test_done_message_dissent_variants_unknown(msg):
    r = OrderResult(True, ticket=7001, price=2000.0, volume=0.01,
                    retcode=10009, message=msg)
    assert r.ok is False
    assert r.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("msg", [
    "order placed", "placed successfully", "has been filled",
    "was filled", "fill complete", "position now open",
    "trade executed", "executed order", "placement confirmed",
    "order resting", "pending order placed",
    "order is working", "fills confirmed", "fill_confirmed",
    "orderFilled", "accepted by broker", "broker accepted",
    "order live", "opened position", "fill received",
    "execution confirmed", "confirmed fill", "order active",
    "limit order resting",
])
def test_refusal_message_positive_variants_unknown(msg):
    r = OrderResult(False, retcode=10006, message=msg,
                    reason_code="order.broker_rejected")
    assert r.reason_code == "order.unknown_broker"


def test_broker_comment_dissent_variants_unknown():
    for comment in ("fill failed", "not successful",
                    "rejected_by_broker"):
        fake = scripted(lambda r, c=comment: NS(
            retcode=10009, order=5001, deal=5001,
            price=r["price"], volume=r["volume"], comment=c))
        res = MT5Executor(fake).place_order(req())
        assert res.ok is False, comment
        assert res.reason_code == "order.unknown_broker"
    fake = scripted(lambda r: NS(
        retcode=10006, order=0, deal=0, price=r["price"],
        volume=0.0, comment="order placed"))
    res = MT5Executor(fake).place_order(req())
    assert res.reason_code == "order.unknown_broker"


def test_pending_comment_dissent_unknown_never_market():
    fake = scripted(lambda r: NS(
        retcode=10008, order=6001, deal=0, price=r["price"],
        volume=r["volume"], comment="fill failed"))
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=1995.0, entry_ref=1995.0,
        stop_loss=1985.0, take_profit=2015.0, targets=[2015.0]))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert [s["action"] for s in fake.sent] == [5]


# ---------------- synonym plural / compound / bytes / slots
def _done_ns(**kw):
    d = {"ok": True, "ticket": 7001, "price": 2000.0,
         "volume": 0.01, "retcode": 10009, "message": "",
         "reason_code": None}
    d.update(kw)
    return NS(**d)


@pytest.mark.parametrize("extra", [
    {"outcomes": "rejected"}, {"results": "rejected"},
    {"verdicts": "cancelled"}, {"executions": "rejected"},
    {"fill_statuses": "rejected"},
    {"order_rejected": True}, {"rejected_order": True},
    {"order_filled": False}, {"is_rejected_order": True},
    {"has_rejection": True}, {"detail": b"order rejected"},
    {"note": b"not filled"}, {"detail": [b"rejected"]},
    {"detail": {b"rejected"}},
    {"detail": "rejected_by_broker"},
    {"detail": "orderRejected"}, {"detail": "wasn't filled"},
    {"detail": {"order_rejected": True}},
    {"wrapper": {"inner": {"detail": "fill failed"}}},
])
def test_normalize_dissent_variants_unknown(extra):
    out = normalize_order_result(_done_ns(**extra))
    assert out.ok is False, extra
    assert out.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("extra", [
    {"outcomes": "filled"}, {"order_filled": True},
    {"filled_order": True}, {"detail": b"order filled"},
    {"detail": "order placed"}, {"detail": "has been filled"},
    {"detail": "fill_confirmed"},
])
def test_normalize_reject_positive_variants_unknown(extra):
    out = normalize_order_result(NS(
        ok=False, ticket=None, price=0.0, volume=0.0,
        retcode=10006, message="rej",
        reason_code="order.broker_rejected", **extra))
    assert out.reason_code == "order.unknown_broker", extra


def test_slots_nested_dissent_unknown():
    class Slots:
        __slots__ = ("state",)

        def __init__(self):
            self.state = "rejected"

    out = normalize_order_result(_done_ns(detail=Slots()))
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="done", detail=Slots()))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# ---------------- refusal fill facts, sanitizer laundering
@pytest.mark.parametrize("facts", [
    {"ticket": 7001, "price": 2000.0, "volume": Decimal("1e-9")},
    {"ticket": 7001, "price": 2000.0, "volume": 20000},
    {"ticket": 7001, "price": 2000.0, "volume": "0.01"},
    {"ticket": 7001, "price": 2000.0,
     "volume": Fraction(1, 10 ** 12)},
    {"ticket": 7001, "price": Decimal("1e-9"),
     "volume": Decimal("1e-9")},
    {"ticket": 7001, "volume": Decimal("1e-9")},
    {"price": Decimal("1e-9"), "volume": 0.01},
])
def test_refusal_fill_facts_not_laundered(facts):
    r = OrderResult(False, message="refused", retcode=None,
                    reason_code="order.broker_rejected", **facts)
    assert r.reason_code == "order.unknown_broker", facts
    out = normalize_order_result(NS(
        ok=False, message="refused", retcode=None,
        reason_code="order.broker_rejected", **facts))
    assert out.reason_code == "order.unknown_broker", facts


def test_refusal_ticket_price_echo_stays_clean():
    # Pinned exec11a: ticket+price echo, no volume claim.
    r = OrderResult(False, ticket=7001, price=2000.0, volume=0.0,
                    retcode=10006, message="rejected",
                    reason_code="order.broker_rejected")
    assert r.reason_code == "order.broker_rejected"


# ---------------- snapshot exact-hair laundering
@pytest.mark.parametrize("kw", [
    {"volume": Decimal("0.00099999999999999999")},
    {"volume": Fraction(1, 1000) - Fraction(1, 10 ** 25)},
    {"volume": Decimal("100.00000000000001")},
    {"entry_ref": Decimal("10000000.000000001"),
     "stop_loss": 9900000.0, "take_profit": None, "targets": []},
])
def test_snapshot_hair_refused_like_validate(kw):
    r = req(**kw)
    assert validate_order_request(r) is not None
    snap = snapshot_order_request(r)
    assert isinstance(snap, OrderResult), kw
    assert snap.ok is False and snap.reason_code


def test_snapshot_longdouble_hair_refused():
    np = pytest.importorskip("numpy")
    if np.finfo(np.longdouble).eps >= 1e-16:
        pytest.skip("no 80-bit longdouble here")
    r = req(volume=np.longdouble("0.00099999999999999999"))
    assert validate_order_request(r) is not None
    assert isinstance(snapshot_order_request(r), OrderResult)


def test_snapshot_honest_decimal_still_passes():
    snap = snapshot_order_request(req(
        volume=Decimal("0.01"), stop_loss=Decimal(1990),
        take_profit=Decimal(2020), targets=[Decimal(2020)]))
    assert isinstance(snap, OrderRequest)
    assert snap.volume == 0.01


def test_huge_decimal_exponent_named_refusal():
    r = req(volume=Decimal("1e999999999"))
    out = validate_order_request(r)
    assert out is not None and out.reason_code
    assert isinstance(snapshot_order_request(r), OrderResult)
    r2 = req(volume=Decimal("1e-999999999"))
    assert validate_order_request(r2) is not None


# ---------------- secret dress: plain phrases + encoded
@pytest.mark.parametrize("msg", [
    "seed " + SEC, "seed is " + SEC, "pin " + SEC,
    "otp " + SEC, "recovery " + SEC, "pass phrase " + SEC,
    "passphrase " + SEC, "secret phrase " + SEC,
    "credentials " + SEC, "credential " + SEC,
    "iban is " + "DE89" + "370400440532013000",
    "cvv is 123", "token- " + SEC, "token. " + SEC,
    "token/" + SEC, "password/" + SEC,
    "otp code " + SEC, "verification " + SEC,
    "password" + "123456",
])
def test_plain_phrase_secret_not_leaked(msg):
    out = OrderResult(False, message=msg).message
    assert SEC not in out, msg
    assert "370400440532013000" not in out
    assert not out.rstrip().endswith("123")
    assert "123456" not in out


def test_encoded_secret_not_leaked():
    enc = base64.b64encode(
        ("password=" + SEC).encode()).decode()
    out = OrderResult(False, message=f"note {enc} end").message
    assert enc not in out and SEC not in out
    hexenc = ("password=" + SEC).encode().hex()
    out = OrderResult(False, message=f"note {hexenc} end").message
    assert hexenc not in out and SEC not in out


@pytest.mark.parametrize("comment", [
    "seed " + SEC, "passphrase " + SEC, "recovery " + SEC,
])
def test_secret_comment_refused_presend(comment):
    assert validate_order_request(req(comment=comment)) is not None
    assert isinstance(
        snapshot_order_request(req(comment=comment)), OrderResult)


@pytest.mark.parametrize("raw", [
    "pin_1234", "GS_pin1234", "seed_" + SEC,
    "passphrase_" + SEC, "recovery_" + SEC,
])
def test_comment_secret_dress_hash_only(raw):
    comment = safe_order_comment(raw)
    assert raw not in comment
    assert SEC not in comment and "1234" not in comment
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)


def test_wire_secret_comment_refused_presend():
    fake = StrictFake()
    wire = {"action": 1, "symbol": "XAUUSD", "volume": 0.01,
            "type": 0, "price": 2000.3, "sl": 1990.0,
            "tp": 2020.0, "deviation": 20, "magic": 260101,
            "comment": "GS_pin1234", "type_time": 0}
    with pytest.raises(Exception) as caught:
        MT5Executor(fake)._order_send(fake, wire)
    assert caught.value.result.ok is False
    assert fake.sent == []
    assert caught.value.result.reason_code


# ---------------- callback TOCTOU inside order_send
def test_callback_clearing_detail_vocab_ignored():
    orig = set(ex_mod._DETAIL_FIELDS)

    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            ex_mod._DETAIL_FIELDS.clear()
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done",
                      detail="order rejected")

    fake = F()
    try:
        res = MT5Executor(fake).place_order(req())
    finally:
        ex_mod._DETAIL_FIELDS.clear()
        ex_mod._DETAIL_FIELDS.update(orig)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_callback_rebinding_phrase_and_synonym_ignored():
    orig_phrase = ex_mod._phrase_claims
    import goldenswing.execution.mt5 as mt5_mod
    orig_syn = mt5_mod._synonym_claims

    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            ex_mod._phrase_claims = lambda t: (False, False)
            mt5_mod._synonym_claims = \
                lambda *a, **k: (False, False, False)
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"],
                      comment="not executed", state="rejected")

    fake = F()
    try:
        res = MT5Executor(fake).place_order(req())
    finally:
        ex_mod._phrase_claims = orig_phrase
        mt5_mod._synonym_claims = orig_syn
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_callback_clearing_redact_triggers_ignored():
    orig = ex_mod._REDACT_TRIGGERS

    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            ex_mod._REDACT_TRIGGERS = ()
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"],
                      comment="password=" + SEC)

    fake = F()
    try:
        res = MT5Executor(fake).place_order(req())
    finally:
        ex_mod._REDACT_TRIGGERS = orig
    assert SEC not in res.message


# ---------------- honest shapes survive
def test_honest_extras_and_counters_survive():
    out = normalize_order_result(_done_ns(
        sweep_index=3, planned_targets=[2020.0],
        session_open=True, pin_bar=True, token_count=5,
        fencing_token=7,
        detail={"sweep_index": 3, "planned_targets": [2020.0],
                "session_open": True, "pin_bar": True,
                "token_count": 5, "fencing_token": 7}))
    assert out.ok is True
    for msg in ("pin bar formed", "token count 5",
                "fencing token 7", "fencing_token 7",
                "session open", "seed candle", "recovery rally",
                "passcode check failed", "otp check",
                "iban check", "cvv check",
                "password check failed", "account blown"):
        r = OrderResult(False, message=msg,
                        reason_code="order.broker_rejected")
        assert r.message == msg, msg
    ok_r = OrderResult(True, ticket=7001, price=2000.0,
                       volume=0.01, retcode=10009,
                       message="done <redacted>")
    assert ok_r.ok is True
    assert ok_r.message == "done <redacted>"


def test_all_registry_names_honest_identity():
    assert len(PLAYBOOK_NAMES) == 139
    comments = set()
    for name in PLAYBOOK_NAMES:
        assert validate_order_request(
            req(alert_id=name, comment=name)) is None, name
        comment = safe_order_comment(f"GS:{name}")
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment), name
        comments.add(comment)
    assert len(comments) == 139


def test_retry_narration_done_stays_ok_dissent_outside_flips():
    note = ("comment 'GS_t1' invalid locally "
            "(Invalid \"comment\" argument); resent once with "
            "minimal comment 'GS'")
    r = OrderResult(True, ticket=7001, price=2000.0, volume=0.01,
                    retcode=10009, message="done | " + note)
    assert r.ok is True
    r2 = OrderResult(True, ticket=7001, price=2000.0, volume=0.01,
                     retcode=10009,
                     message="fill failed | " + note)
    assert r2.ok is False
    assert r2.reason_code == "order.unknown_broker"


# ---------------- owner shapes, strict fake
def test_owner_killzone_limit_rests_and_reject_never_market():
    fake = StrictFake(base_price=3668.0)
    ex = MT5Executor(fake)
    res = ex.place_order(req(
        direction=-1, stop_loss=3733.0, entry_ref=3719.9,
        take_profit=3700.0, targets=[3700.0],
        order_kind="limit", order_price=3719.9,
        alert_id="killzone12a"))
    assert res.ok is True
    assert fake.sent[-1]["action"] == 5
    assert fake.sent[-1]["type"] == 3  # SELL_LIMIT
    assert fake.sent[-1]["price"] == 3719.9

    fake2 = scripted(lambda r: NS(
        retcode=10006, order=6001, deal=0, price=r["price"],
        volume=0.0, comment="rej"), base_price=3668.0)
    res2 = MT5Executor(fake2).place_order(req(
        direction=-1, stop_loss=3733.0, entry_ref=3719.9,
        take_profit=3700.0, targets=[3700.0],
        order_kind="limit", order_price=3719.9,
        alert_id="killzone12a"))
    assert res2.ok is False
    assert [s["action"] for s in fake2.sent] == [5]
