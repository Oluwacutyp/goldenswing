"""Order round10 slice A audit: dispatch / TAKE booking.

NEW degenerate shapes beyond order9a/exec10a-b: small-caps /
dotless-i / HTML-entity / literal-escape and dynamic
``__getattr__`` twin fields on a broker reply; secret text with
a filler word ("password is ..."), an account-number phrase,
Basic auth, session/cookie keys and HTML-entity separators;
login/account/session identity readable in the broker comment;
a PENDING (and cancel) refusal carrying a deal booked as a
clean refusal; an ok=False result riding a DONE retcode with
fill facts; executor callbacks swapping the allow_live / halt
/ terminal / open-lock pins mid-dispatch (real-account send,
halt-riding retry, stranger terminal, recursive duplicate);
and phantom paper dispatch messages (ticket ?, zero/negative/
huge lots+price, rejected/cancelled/not-placed wording, twin
handled/message).  Every degenerate fails closed named:
unknown never books clean, never re-arms a duplicate, TAKE
only for filled / placed-pending truth.  Owner killzone
3719.9 vs tick 3668 never books a clean market TAKE.
"""
from __future__ import annotations

import re
import threading
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.mt5 import MT5Executor, safe_order_comment
from goldenswing.execution.runner import _dispatch_ok

SEC = "S3cr3t" + "Value99"
LOGIN = "1234" + "5678"


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


def pend_req(**kw):
    return req(order_kind="limit", order_price=1995.0,
               entry_ref=1995.0, stop_loss=1985.0,
               take_profit=2015.0, targets=[2015.0], **kw)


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


# --- (1) twin encodings beyond exec10a ----------------------------
@pytest.mark.parametrize("key", [
    "\u1d1bicket",            # small-caps T
    "t\u0131cket",            # dotless i
    "tick&#101;t",            # HTML entity e
    "tick\\u0065t",           # literal unicode escape
    "tick\\x65t",             # literal hex escape
    "\u0280etcode",           # small-caps R
    "retc\u1d0fde",           # small-caps O
])
def test_normalize_encoded_twin_unreadable(key):
    res_obj = NS(ok=True, ticket=7001, price=2000.0,
                 volume=0.04, retcode=10009)
    setattr(res_obj, key, 10006)
    res = normalize_order_result(res_obj)
    assert res.ok is False
    assert res.reason_code == "order.result_unreadable"


def test_normalize_dynamic_getattr_twin_unreadable():
    class Dyn:
        ok = True
        ticket = 7001
        price = 2000.0
        volume = 0.04
        retcode = 10009
        message = ""
        reason_code = None
        bid = None
        ask = None

        def __getattr__(self, name):
            if name in ("Ticket", "retc0de"):
                return 10006
            raise AttributeError(name)

    res = normalize_order_result(Dyn())
    assert res.ok is False
    assert res.reason_code == "order.result_unreadable"


def test_mt5_done_dynamic_getattr_twin_unknown():
    class Dyn:
        retcode = 10009
        order = 5001
        deal = 5002
        price = 2000.3
        volume = 0.01
        comment = "done"

        def __getattr__(self, name):
            if name in ("Retcode", "retc0de"):
                return 10006
            raise AttributeError(name)

    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return Dyn()

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_request_dynamic_getattr_twin_refused():
    class DynReq(OrderRequest):
        def __getattr__(self, name):
            if name in ("Direction", "directi0n"):
                return -1
            raise AttributeError(name)

    r = DynReq(**req().__dict__)
    assert validate_order_request(r) is not None
    assert isinstance(snapshot_order_request(r), OrderResult)
    fake = StrictFake()
    assert MT5Executor(fake).place_order(r).ok is False
    assert fake.sent == []


def test_normalize_honest_extra_fields_still_pass():
    res = normalize_order_result(NS(
        ok=True, ticket=7001, price=2000.0, volume=0.04,
        retcode=10009, deal=55, order=66, comment="GS_x"))
    assert res.ok is True and res.ticket == 7001


# --- (2) secret leakage: filler / phrase / scheme / entity -------
@pytest.mark.parametrize("msg", [
    "password is " + SEC,
    "token is " + SEC,
    "api key is " + SEC,
    "secret is " + SEC,
    "account number " + LOGIN + " refused",
    "login id " + LOGIN,
    "account no " + LOGIN,
    "account no. " + LOGIN,
    "Authorization: Basic " + SEC,
    "session=" + SEC,
    "cookie: sessionid=" + SEC,
    "password&#61;" + SEC,
    "password&equals;" + SEC,
])
def test_result_message_secret_shapes_redacted(msg):
    out = OrderResult(False, message=msg).message
    assert SEC not in out
    assert LOGIN not in out


def test_result_message_ordinary_wording_still_stands():
    for wording in ("account blown (balance <= 0)",
                    "account identity mismatch at send",
                    "session closed by broker",
                    "basic margin check failed"):
        res = OrderResult(False, message=wording,
                          reason_code="order.no_money")
        assert res.message == wording


@pytest.mark.parametrize("raw", [
    "GS:login_" + LOGIN,
    "GS:account_" + LOGIN,
    "GS:session_" + SEC,
    "GS:cookie_" + SEC,
])
def test_comment_identity_never_readable(raw):
    comment = safe_order_comment(raw)
    assert LOGIN not in comment
    assert SEC not in comment
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)


def test_wire_comment_login_shape_refused():
    fake = StrictFake()
    wire = {"action": 1, "symbol": "XAUUSD", "volume": 0.01,
            "type": 0, "price": 2000.3, "sl": 1990.0,
            "tp": 2020.0, "deviation": 20, "magic": 260101,
            "comment": "GS_login_" + LOGIN, "type_time": 0,
            "type_filling": 1}
    with pytest.raises(Exception) as caught:
        MT5Executor(fake)._order_send(fake, wire)
    assert caught.value.result.ok is False
    assert fake.sent == []


@pytest.mark.parametrize("raw", [
    "GS:MT5-bpr_hier_m1-20-8b598a",
    "GS:killzone_short_3719_9",
    "GS:" + "x" * 200,
    "GS:\u00e9\u00e9\u00e9-identity",
    "",
    "GS:login_" + LOGIN,
    "GS:password is " + SEC,
])
def test_comment_shape_always_strict(raw):
    comment = safe_order_comment(raw)
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)


def test_owner_comment_shape_pinned():
    comment = safe_order_comment("GS:MT5-bpr_hier_m1-20-8b598a")
    assert len(comment) <= 24
    assert all(c.isascii() and (c.isalnum() or c == "_")
               for c in comment)
    assert comment.startswith("GS_bpr_hier_m1")


# --- (3) refusal carrying fill / deal facts -----------------------
@pytest.mark.parametrize("retcode", [10006, 10004, 10030])
def test_pending_refusal_carrying_deal_unknown(retcode):
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=retcode, order=6001, deal=6002,
                      price=request["price"],
                      volume=request["volume"],
                      comment="rejected")

    fake = F()
    res = MT5Executor(fake).place_order(pend_req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_pending_honest_refusal_stays_clean():
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10004, order=0, deal=0,
                      price=request["price"], volume=0.0,
                      comment="requote")

    res = MT5Executor(F()).place_order(pend_req())
    assert res.ok is False
    assert res.reason_code == "order.requote"


def test_cancel_refusal_carrying_deal_unknown():
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10006, order=6001, deal=6002,
                      price=1995.0, volume=0.01,
                      comment="rejected")

    res = MT5Executor(F()).cancel_pending(6001)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_result_refusal_riding_done_fill_unknown():
    res = OrderResult(
        False, ticket=7001, price=2000.0, volume=0.04,
        retcode=10009, reason_code="order.broker_rejected",
        message="rejected")
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert res.ticket == 7001


def test_result_honest_refusal_and_done_stand():
    refused = OrderResult(False, retcode=10004,
                          reason_code="order.requote")
    assert refused.reason_code == "order.requote"
    done = OrderResult(True, ticket=7001, price=2000.0,
                       volume=0.04, retcode=10009)
    assert done.ok is True and done.reason_code is None


# --- (4) callback swapping the pins mid-dispatch ------------------
def test_allow_live_pin_swap_never_arms_real():
    fake = StrictFake(trade_mode=2)   # real account
    ex = MT5Executor(fake)
    orig = fake.account_info

    def account_info():
        ex._allow_live_pinned = True
        ex.allow_live = True
        return orig()

    fake.account_info = account_info
    res = ex.place_order(req())
    assert res.ok is False
    assert fake.sent == []


def test_halt_pin_clear_between_retries_refused():
    fake = StrictFake()
    ex = MT5Executor(fake)
    state = {"halt": False, "n": 0}
    ex.halt_check = lambda: state["halt"]

    def order_send(request):
        fake.sent.append(dict(request))
        state["n"] += 1
        if state["n"] == 1:
            state["halt"] = True
            ex._halt_pin_active = False
            ex._halt_pinned = None
            ex.halt_check = lambda: False
            return NS(retcode=10030, order=0, deal=0,
                      price=request["price"],
                      volume=request["volume"],
                      comment="invalid fill")
        return NS(retcode=10009, order=5001, deal=5002,
                  price=request["price"],
                  volume=request["volume"], comment="done")

    fake.order_send = order_send
    res = ex.place_order(req())
    assert res.ok is False
    assert len(fake.sent) == 1


def test_lib_pin_swap_never_switches_terminal():
    fake = StrictFake()
    stranger = StrictFake()
    ex = MT5Executor(fake)
    orig = fake.account_info
    done = []

    def account_info():
        if not done:
            done.append(True)
            ex._lib_pinned = stranger
            ex._mt5 = stranger
            ex._injected = stranger
        return orig()

    fake.account_info = account_info
    res = ex.place_order(req())
    assert res.ok is True
    assert len(fake.sent) == 1
    assert stranger.sent == []


def test_open_lock_swap_reentry_never_duplicates():
    fake = StrictFake()
    ex = MT5Executor(fake)
    inner = {}

    def order_send(request):
        fake.sent.append(dict(request))
        ex._open_depth = 0
        ex._open_lock = threading.Lock()
        inner["res"] = ex.place_order(req(alert_id="inner"))
        return NS(retcode=10009, order=5001, deal=5002,
                  price=request["price"],
                  volume=request["volume"], comment="done")

    fake.order_send = order_send
    res = ex.place_order(req())
    assert res.ok is True
    assert len(fake.sent) == 1
    assert inner["res"].ok is False
    assert inner["res"].reason_code == "order.duplicate_trigger"


# --- (5) paper dispatch phantom messages --------------------------
@pytest.mark.parametrize("message", [
    ("\u2705 Execute LONG XAUUSD: 0.04 lots @ ~2000.0, "
     "stop 1990.0, risk 40 USD (ticket ?)."),
    ("\u2705 Execute LONG XAUUSD: 0.00 lots @ ~0.0, "
     "stop 0, risk 0 USD (ticket 7001)."),
    "\u2705 rejected 0.04 lots @ 2000.00 (ticket 7001)",
    "\u2705 cancelled 0.04 lots @ 2000.00 (ticket 7001)",
    "\u2705 not placed 0.04 lots @ 2000.00 (ticket 7001)",
    "\u2705 unfilled 0.04 lots @ 2000.00 (ticket 7001)",
    "\u2705 denied 0.04 lots @ 2000.00 (ticket 7001)",
    "\u2705 0.04 lots @ 2000.00 (ticket 0)",
    "\u2705 -0.04 lots @ -2000.00 (ticket 7001)",
    "\u2705 99999 lots @ 99999999 (ticket 7001)",
])
def test_dispatch_ok_phantom_message(message):
    assert _dispatch_ok(NS(handled=True, message=message)) is False


def test_dispatch_ok_twin_fields_never_placed():
    placed = "\u2705 placed 0.04 lots @ 2000.00 (ticket 7001)"
    res = NS(handled=True, message=placed)
    res.__dict__["handl3d"] = False
    assert _dispatch_ok(res) is False
    res2 = NS(handled=True, message=placed)
    res2.__dict__["m3ssage"] = "refused"
    assert _dispatch_ok(res2) is False


def test_dispatch_ok_honest_placed_still_true():
    assert _dispatch_ok(NS(
        handled=True,
        message="\u2705 Execute LONG XAUUSD: 0.04 lots @ "
                "~2,000.0, stop 1,990.0, risk 40 USD "
                "(ticket 7001).")) is True
    # Journal-failure suffix rides an honestly placed order.
    assert _dispatch_ok(NS(
        handled=True,
        message="\u2705 placed 0.04 lots @ 2000.00 "
                "(ticket 7001) journal log_open failed "
                "\u2014 order IS placed")) is True


# --- (6) owner killzone far entry / inversion ---------------------
def test_killzone_far_market_never_clean_take():
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10009, order=7001, deal=7002,
                      price=3719.9, volume=request["volume"],
                      comment="done")

    fake = F(base_price=3668.0)
    res = MT5Executor(fake).place_order(req(
        direction=-1, entry_ref=3719.9, stop_loss=3730.6,
        take_profit=3696.2, targets=[3696.2],
        alert_id="killzone"))
    assert res.ok is False
    assert fake.sent == []


def test_killzone_far_sell_limit_rests_not_fills():
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10008, order=7001, deal=0,
                      price=request["price"],
                      volume=request["volume"], comment="placed")

    fake = F(base_price=3668.0)
    res = MT5Executor(fake).place_order(req(
        direction=-1, order_kind="limit", order_price=3719.9,
        entry_ref=3719.9, stop_loss=3730.6,
        take_profit=3696.2, targets=[3696.2],
        alert_id="killzone"))
    assert res.ok is True
    assert res.retcode == 10008
    assert res.price == 3719.9
    assert fake.sent[0]["type"] == 3    # SELL_LIMIT resting


def test_done_dressed_far_price_taken_unknown():
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10009, order=7001, deal=7002,
                      price=3719.9, volume=request["volume"],
                      comment="done")

    fake = F(base_price=3668.0)
    res = MT5Executor(fake).place_order(req(
        entry_ref=3668.0, stop_loss=3657.0,
        take_profit=3696.2, targets=[3696.2]))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert res.ticket == 7001


def test_done_inverted_below_stop_taken_unknown():
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10009, order=5001, deal=5002,
                      price=1989.0, volume=request["volume"],
                      comment="done")

    res = MT5Executor(F()).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# --- (7) composed rehearsal: healthy / degenerate / restore -------
def test_composed_healthy_degenerate_restore():
    # Healthy market + pending through the strict terminal.
    fake = StrictFake()
    ex = MT5Executor(fake)
    assert ex.place_order(req()).ok is True
    assert ex.place_order(pend_req(alert_id="t2")).ok is True
    assert len(fake.sent) == 2
    # Degenerate: pending refusal carrying a deal.
    class F(StrictFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10006, order=6001, deal=6002,
                      price=request["price"],
                      volume=request["volume"],
                      comment="rejected")

    bad = MT5Executor(F()).place_order(pend_req())
    assert bad.ok is False
    assert bad.reason_code == "order.unknown_broker"
    # Restore: healthy again on a fresh strict terminal.
    fake2 = StrictFake()
    assert MT5Executor(fake2).place_order(req()).ok is True
    assert len(fake2.sent) == 1
