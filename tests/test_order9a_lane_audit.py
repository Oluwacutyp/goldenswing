"""Order round9 slice A audit: dispatch / TAKE booking.

NEW degenerate shapes beyond round8: homoglyph/leet/fullwidth/
percent-encoded and class-property twin fields on a broker reply,
a definitive refusal carrying fill facts, legacy zero-fact ok
replies (market + pending) booked clean, incoherent bid/ask
evidence, BaseException swallowed by normalize/validate/snapshot,
executor callbacks mutating stats or clearing the in-flight flag
mid-send (phantom TAKE / counter reset / reentrant duplicate),
forged pending-baseline shapes in the TAKE classifier, secret
leakage in refusal text, respelled pending kind / level identity,
homoglyph duplicate-pending identity, and phantom paper dispatch
messages.  Every degenerate fails closed named: unknown never
books clean, never re-arms a duplicate, TAKE only for filled /
placed-pending truth.
"""
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest
from test_order6a_lane_audit import (
    PB,
    EvilDict,
    _gate_runner,
    _live_runner,
    _live_sig,
    _req,
    _SendExec,
)

from goldenswing.execution.executor import (
    OrderResult,
    normalize_order_result,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.mt5 import safe_order_comment
from goldenswing.execution.runner import _dispatch_ok


def _pending_req(**kw):
    base = {"order_kind": "limit", "order_price": 1995.0,
            "entry_ref": 1995.0, "stop_loss": 1985.0,
            "take_profit": 2020.0, "targets": [2030.0]}
    base.update(kw)
    return _req(**base)


# --- (1) respelled / encoded twin fields --------------------------
@pytest.mark.parametrize("key", [
    "tick\u0435t",        # Cyrillic e homoglyph
    "tick3t",             # leet
    "t1cket",
    "\uff54icket",        # fullwidth t
    "retc0de",
    "0k",
    "v0lume",
    "tick%65t",           # percent-encoded e
    "tick%2565t",         # double-encoded
    "r\u0435ason_code",
])
def test_normalize_respelled_twin_unreadable(key):
    res_obj = NS(ok=True, ticket=7001, price=2000.0, volume=0.04,
                 retcode=10009)
    setattr(res_obj, key, 10006)
    res = normalize_order_result(res_obj)
    assert res.ok is False
    assert res.reason_code == "order.result_unreadable"


def test_normalize_class_property_twin_unreadable():
    class Twin:
        ok = True
        ticket = 7001
        price = 2000.0
        volume = 0.04
        retcode = 10009
        message = ""
        reason_code = None
        bid = None
        ask = None

        @property
        def Ticket(self):
            return 9999

    res = normalize_order_result(Twin())
    assert res.ok is False
    assert res.reason_code == "order.result_unreadable"


def test_normalize_honest_extra_fields_pass():
    res = normalize_order_result(NS(
        ok=True, ticket=7001, price=2000.0, volume=0.04,
        retcode=10009, deal=55, order=66, comment="GS_x"))
    assert res.ok is True and res.ticket == 7001


# --- (2) refusal carrying fill facts / zero-fact ok ---------------
def test_live_refusal_with_fill_facts_unknown(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        False, ticket=None, price=2000.0, volume=req.volume,
        retcode=10004, reason_code="order.requote",
        message="requote"))
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("order_unknown", 0) == 1
    assert stats.get("executed", 0) == 1
    assert stats.get("broker_refused", 0) == 0
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


@pytest.mark.parametrize("price,volume", [
    (0.0, 0.0), (2000.0, 0.0), (0.0, 0.04),
])
def test_live_zero_fact_ok_not_clean(tmp_path, price, volume):
    # Legacy retcode-absent ok with missing fill facts booked a
    # clean TAKE at entry/requested lots — phantom geometry.
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=price, volume=volume))
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("executed", 0) == 1
    assert stats.get("order_unknown", 0) == 1
    assert any("incoherent" in n.lower() for n in r.notes)


def test_pending_zero_fact_ok_unknown(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=0.0, volume=0.0))
    req = _pending_req()
    stats = {}
    pre = r._order_snapshot(stats)
    assert r._place_pending_order(
        PB, _live_sig(), None, "limit", 1995.0, req, req,
        stats, 100) is True
    assert stats.get("order_unknown", 0) == 1
    assert stats.get("pending", 0) == 0
    assert r._pending_orders == {}
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


@pytest.mark.parametrize("bid,ask", [
    (2100.0, 1900.0),     # crossed book evidence
    (1900.0, 1901.0),     # fill far above the quoted ask
    (2100.0, 2101.0),     # fill far below the quoted bid
])
def test_live_incoherent_bid_ask_not_clean(tmp_path, bid, ask):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0, volume=req.volume,
        retcode=10009, bid=bid, ask=ask))
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("executed", 0) == 1
    assert stats.get("order_unknown", 0) == 1


@pytest.mark.parametrize("ticket", [Decimal(7001), Fraction(7001)])
def test_live_type_dress_ticket_unknown(tmp_path, ticket):
    # Decimal/Fraction ticket dress is a claim, not a stored
    # identity: taken-unknown, never a clean tracked TAKE.
    r = _live_runner(tmp_path, lambda req, out: NS(
        ok=True, ticket=ticket, price=2000.0, volume=req.volume,
        message="", reason_code=None, retcode=None))
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("executed", 0) == 1
    assert stats.get("order_unknown", 0) == 1
    assert r.tick_manager.tickets() == []


# --- (3) BaseException is never swallowed pre-booking -------------
def test_normalize_keyboard_interrupt_propagates():
    class KI:
        @property
        def ok(self):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        normalize_order_result(KI())


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_validate_snapshot_baseexception_propagates(exc):
    class Boom:
        @property
        def symbol(self):
            raise exc()

    with pytest.raises(exc):
        validate_order_request(Boom())
    with pytest.raises(exc):
        snapshot_order_request(Boom())


# --- (4) callback mutating stats / inflight mid-send --------------
def test_live_stats_reset_mid_send_still_taken(tmp_path):
    stats = {"executed": 5}
    r = _live_runner(
        tmp_path,
        lambda req, out: (stats.update(executed=0), out)[1])
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("executed") == 6
    assert r._order_outcome(stats, pre, holding=False) == (
        "filled", None)


def test_live_stats_phantom_bump_mid_send_not_taken(tmp_path):
    stats = {}
    r = _live_runner(tmp_path, lambda req, out: (
        stats.update(executed=1),
        OrderResult(False, retcode=10004,
                    reason_code="order.requote"))[1])
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("executed", 0) == 0
    assert r._order_outcome(stats, pre, holding=False) == (
        "refused_in_order_path", "order.requote")


def test_pending_stats_mutation_mid_send(tmp_path):
    stats = {"pending": 2}
    r = _live_runner(tmp_path, lambda req, out: (
        stats.update(pending=0, executed=9),
        OrderResult(True, ticket=out.ticket, price=1995.0,
                    volume=req.volume, retcode=10008))[1])
    req = _pending_req()
    pre = r._order_snapshot(stats)
    assert r._place_pending_order(
        PB, _live_sig(), None, "limit", 1995.0, req, req,
        stats, 100) is True
    assert stats.get("pending") == 3
    assert stats.get("executed", 0) == 0
    assert r._order_outcome(stats, pre, holding=False) == (
        "placed_pending", None)


def test_gate_inflight_clear_reentry_refused(tmp_path):
    r = _gate_runner(tmp_path)
    inner = _SendExec()
    seen = {}

    def hook(request):
        r._order_send_inflight = False
        seen["res"] = r._place_order_gated(
            inner, _req(alert_id="inner-1"))

    outer = _SendExec(hook=hook)
    res = r._place_order_gated(outer, _req())
    assert res.ok is True
    assert len(outer.sent) == 1
    assert inner.sent == []
    assert seen["res"].ok is False
    assert seen["res"].reason_code == "order.duplicate_inflight"


# --- (5) forged pending baseline / book keys ----------------------
@pytest.mark.parametrize("bad", [[], {}, 9001, "x", None])
def test_outcome_forged_pending_baseline_invalid(tmp_path, bad):
    r = _gate_runner(tmp_path)
    pre = list(r._order_snapshot({}))
    r._pending_orders = {9001: NS(is_layer=False)}
    forged = (pre[0], bad, *pre[2:])
    assert r._order_outcome({}, forged, holding=False) == (
        "refused_in_order_path", "order.counter_invalid")


@pytest.mark.parametrize("book", [
    {True: NS(is_layer=False)},
    {9001.0: NS(is_layer=False)},
    {"9001": NS(is_layer=False)},
    [9001],
])
def test_outcome_corrupt_pending_book_invalid(tmp_path, book):
    r = _gate_runner(tmp_path)
    pre = r._order_snapshot({})
    r._pending_orders = book
    assert r._order_outcome({}, pre, holding=False) == (
        "refused_in_order_path", "order.counter_invalid")


def test_book_unknown_non_dict_stats_no_crash(tmp_path):
    r = _gate_runner(tmp_path)
    for stats in (None, []):
        assert r._book_unknown_send(
            stats, "pb",
            OrderResult(False, reason_code="order.send_unknown"),
        ) is True


def test_book_unknown_evil_dict_stats_stored(tmp_path):
    r = _gate_runner(tmp_path)
    stats = EvilDict()
    assert r._book_unknown_send(
        stats, "pb",
        OrderResult(False, reason_code="order.send_unknown")) is True
    assert dict.get(stats, "executed") == 1
    assert dict.get(stats, "order_unknown") == 1


# --- (6) secret leakage in refusal / alert text -------------------
def test_result_message_secrets_redacted():
    res = OrderResult(
        False, retcode=10004, reason_code="order.requote",
        message="login 12345678 password=hunter2 token=abc123")
    assert "hunter2" not in res.message
    assert "abc123" not in res.message
    assert "12345678" not in res.message


def test_result_message_ordinary_account_wording_stands():
    # Battery55: login/account in the secret-key alternation ate
    # the next ordinary word ("account blown" -> "account
    # <redacted>"), destroying the refusal reason, and "account
    # login 12345678" ate "login" leaving the number standing.
    # Ordinary wording stands; identifiers still redact.
    for wording in ("account blown (balance <= 0)",
                    "account unreadable at send",
                    "account identity mismatch at send",
                    "account money unreadable at send"):
        res = OrderResult(False, message=wording,
                          reason_code="order.no_money")
        assert res.message == wording
    for wording in ("account login 12345678 is not demo",
                    "login 12345678 refused",
                    "account=12345678 refused",
                    "account: 12345678 refused"):
        res = OrderResult(False, message=wording,
                          reason_code="order.no_money")
        assert "12345678" not in res.message, wording
        assert "<redacted>" in res.message, wording


def test_gate_executor_exception_secrets_redacted(tmp_path):
    r = _gate_runner(tmp_path)
    ex = _SendExec(exc=RuntimeError(
        "login 12345678 password=hunter2\nTAKE filled"))
    res = r._place_order_gated(ex, _req())
    assert res.ok is False
    assert "hunter2" not in res.message
    assert "12345678" not in res.message
    assert "\n" not in res.message


def test_gate_identity_conflict_no_login_numbers(tmp_path):
    r = _gate_runner(tmp_path)
    r.feed = NS(account_state=lambda: {
        "trade_mode": 0, "login": 11111111,
        "equity": 67500.0, "balance": 67500.0})

    class Ex(_SendExec):
        def account_state(self):
            return NS(trade_mode=0, login=22222222,
                      connected=True, equity=67500.0,
                      balance=67500.0)

    res = r._place_order_gated(Ex(), _req())
    assert res.ok is False
    assert res.reason_code == "path.account_identity"
    assert "11111111" not in res.message
    assert "22222222" not in res.message


def test_gate_startup_block_text_redacted_one_line(tmp_path):
    r = _gate_runner(tmp_path)
    r._startup_gate_block = "x\nTAKE password=hunter2"
    res = r._place_order_gated(_SendExec(), _req())
    assert res.ok is False
    assert "hunter2" not in res.message
    assert "\n" not in res.message


# --- (7) pending kind / level / identity --------------------------
@pytest.mark.parametrize("kind,level", [
    ("LIMIT", 1995.0),
    ("limit\u200b", 1995.0),
    ("l\u0456mit", 1995.0),
    ("stop", 1995.0),          # kind vs request order_kind
    ("limit", "1995"),
    ("limit", True),
    ("limit", 1500.0),         # level vs request price
])
def test_pending_kind_level_identity_refused(tmp_path, kind, level):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=1995.0, volume=req.volume,
        retcode=10008))
    req = _pending_req()
    stats = {}
    assert r._place_pending_order(
        PB, _live_sig(), None, kind, level, req, req,
        stats, 100) is False
    assert r.executor.orders == []
    assert r._pending_orders == {}
    assert any(stats.get(k, 0) for k in stats
               if k.startswith("gate_"))


def test_validate_homoglyph_alert_id_refused():
    assert validate_order_request(
        _req(alert_id="MT5-fvg_midlin\u0435-1")) is not None
    assert validate_order_request(
        _req(alert_id="MT5-fvg_midline-1")) is None


def test_pending_duplicate_homoglyph_alert_refused(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=1995.0, volume=req.volume,
        retcode=10008))
    r._pending_orders = {8001: NS(
        alert_id="MT5-fvg_midline-1", level=1995.0, volume=0.04,
        direction=1, is_layer=False)}
    req = _pending_req(alert_id="MT5-fvg_midlin\u0435-1")
    stats = {}
    assert r._place_pending_order(
        PB, _live_sig(), None, "limit", 1995.0, req, req,
        stats, 100) is False
    assert r.executor.orders == []
    assert list(r._pending_orders) == [8001]


# --- (8) paper dispatch phantom messages --------------------------
@pytest.mark.parametrize("message", [
    "\u2705",
    "\u2705 NOT TAKEN \u2014 refused",
    "\U0001f4c4 refused",
    "\u2705 TAKE\n\u26d4 NOT TAKEN",
    "\u2705 order refused by broker",
])
def test_dispatch_ok_phantom_message(message):
    assert _dispatch_ok(NS(handled=True, message=message)) is False


def test_dispatch_ok_honest_placed_message():
    assert _dispatch_ok(NS(
        handled=True,
        message="\u2705 Execute LONG XAUUSD: 0.04 lots @ ~2000.0, "
                "stop 1990.0, risk 40 USD (ticket 7001).")) is True


# --- (9) owner payload pins + composed rehearsal ------------------
def test_owner_killzone_far_never_clean_take(tmp_path):
    # Killzone SHORT 3719.9/3730.6/3696.2 far from price: a DONE
    # reply dressed at the far entry is taken-unknown, never a
    # clean TAKE, never tracked, never resting.
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=3719.9, volume=req.volume,
        retcode=10009))
    # Keep _live_runner's weekend clock pin (battery58).
    r._last_tick = {**(r._last_tick or {}), "mid": 3600.0,
                    "bid": 3599.85, "ask": 3600.15}
    sig = NS(direction=-1, score=80.0, entry_ref=3719.9,
             invalidation=3730.6, targets=[3696.2], atr=10.0,
             index=100)
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert stats.get("order_unknown", 0) == 1
    assert r.tick_manager.tickets() == []
    assert r._pending_orders == {}


def test_owner_comment_shape_pinned():
    comment = safe_order_comment("GS:MT5-bpr_hier_m1-20-8b598a")
    assert len(comment) <= 24
    assert all(c.isascii() and (c.isalnum() or c == "_")
               for c in comment)
    assert comment.startswith("GS_bpr_hier_m1")


def test_composed_healthy_degenerate_restore_cow(tmp_path):
    import pandas as pd

    pd.set_option("mode.copy_on_write", True)
    try:
        # Healthy: clean TAKE.
        r = _live_runner(tmp_path, lambda req, out: out)
        frame = r._stack.frames["H1"].copy()
        before = frame.to_numpy().tobytes()
        r._stack.frames["H1"] = frame
        stats = {}
        pre = r._order_snapshot(stats)
        r._place_live_order(PB, _live_sig(), stats)
        assert r._order_outcome(stats, pre, holding=False) == (
            "filled", None)
        assert frame.to_numpy().tobytes() == before
        # Degenerate: refusal carrying fill facts.
        r2 = _live_runner(tmp_path, lambda req, out: OrderResult(
            False, price=2000.0, volume=req.volume, retcode=10004,
            reason_code="order.requote"))
        stats2 = {}
        r2._place_live_order(PB, _live_sig(), stats2)
        assert stats2.get("order_unknown", 0) == 1
        # Restore: healthy again, clean.
        r3 = _live_runner(tmp_path, lambda req, out: out)
        stats3 = {}
        pre3 = r3._order_snapshot(stats3)
        r3._place_live_order(PB, _live_sig(), stats3)
        assert stats3.get("order_unknown", 0) == 0
        assert r3._order_outcome(stats3, pre3, holding=False) == (
            "filled", None)
    finally:
        pd.set_option("mode.copy_on_write", False)
