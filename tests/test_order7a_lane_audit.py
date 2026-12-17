"""Order round7 slice A audit: dispatch / TAKE / send identity.

NEW shapes beyond rounds 1-6: Decimal/Fraction/numpy-float dress
on identity integers, contradictory broker results (ok riding a
reject retcode / refusal reason), unknown-outcome sends booked
NOT TAKEN (duplicate re-arm against a possible live fill),
exceptions in ancillary booking AFTER a fill (health/journal/
chart/alert/tick-manager/pool), control/surrogate text in the
alert/comment identity, duplicate/unsorted/epsilon-spaced
targets, and respelled duplicate counter keys beside the exact
key.  Every degenerate must fail closed named — never place the
wrong thing, never claim a phantom TAKE, never announce NOT
TAKEN against a possible fill, never crash unnamed after one.
"""
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pytest
from test_order6a_lane_audit import (
    PB,
    _gate_runner,
    _live_runner,
    _live_sig,
    _req,
    _SendExec,
)

from goldenswing.execution.executor import (
    OrderResult,
    normalize_order_result,
    validate_order_request,
)
from goldenswing.execution.mt5 import safe_order_comment


def _boom(*_a, **_k):
    raise RuntimeError("ancillary died after fill")


# --- (1) identity integers in Decimal/Fraction/float dress -------
@pytest.mark.parametrize("kw", [
    {"direction": Decimal(1)},
    {"direction": Fraction(1, 1)},
    {"direction": np.float32(1)},
    {"direction": np.float16(1)},
    {"magic": Decimal(260101)},
    {"magic": Fraction(260101, 1)},
    {"magic": np.float32(260101)},
    {"bar_index": Decimal(5)},
    {"bar_index": np.float32(5)},
])
def test_validate_identity_dress_refused(kw):
    assert validate_order_request(_req(**kw)) is not None


def test_validate_honest_identity_shapes_pass():
    assert validate_order_request(_req(
        direction=np.int64(1), magic=np.int64(260101),
        bar_index=np.int32(5))) is None
    # Decimal/Fraction PRICES stay honest producer numbers.
    assert validate_order_request(_req(
        volume=Decimal("0.04"), stop_loss=Fraction(1990, 1))) is None


@pytest.mark.parametrize("ticket", [
    Decimal(7001), Fraction(7001, 1), np.float32(7001),
    np.float64(7001),
])
def test_result_ticket_dress_is_absent_not_coerced(ticket):
    res = normalize_order_result(NS(
        ok=True, ticket=ticket, price=2000.0, volume=0.04))
    # ok stays (fill may be live) but the dressed ticket is not
    # an identity: absent, so the caller books ticketless-unknown
    # instead of tracking a coerced stranger.
    assert res.ok is True and res.ticket is None
    assert OrderResult(True, ticket=ticket).ticket is None


# --- (2) contradictory broker results ----------------------------
@pytest.mark.parametrize("kw", [
    {"retcode": 10006},                    # reject
    {"retcode": 10016},                    # invalid stops
    {"retcode": 10030},                    # invalid filling
    {"reason_code": "order.unknown_broker"},
    {"reason_code": "order.invalid_stops"},
])
def test_ok_riding_refusal_is_unknown_not_filled(kw):
    res = normalize_order_result(NS(
        ok=True, ticket=7001, price=2000.0, volume=0.04, **kw))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert res.ticket == 7001  # kept for reconcile
    direct = OrderResult(True, ticket=7001, price=2000.0,
                         volume=0.04, **kw)
    assert direct.ok is False
    assert direct.reason_code == "order.unknown_broker"


def test_ok_done_retcodes_stay_ok():
    for rc in (10008, 10009, 10010, None):
        res = normalize_order_result(NS(
            ok=True, ticket=7001, price=2000.0, volume=0.04,
            retcode=rc))
        assert res.ok is True and res.ticket == 7001


def test_live_ok_reject_retcode_not_phantom_take(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0, volume=req.volume,
        retcode=10006))
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    # Contradiction = unknown outcome: taken-unknown (executed +
    # order_unknown), never a clean tracked fill on a reject.
    assert stats.get("order_unknown", 0) == 1
    assert r.tick_manager.tickets() == []
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


# --- (3) unknown outcome is never NOT TAKEN ----------------------
@pytest.mark.parametrize("result", [
    lambda req, out: OrderResult(
        False, ticket=out.ticket, price=2000.0, volume=req.volume,
        retcode=10009, reason_code="order.unknown_broker"),
    lambda req, out: OrderResult(
        False, reason_code="order.send_unknown"),
    lambda req, out: OrderResult(
        False, reason_code="order.result_unreadable"),
    lambda req, out: OrderResult(
        False, reason_code="native.killed"),
    # not-ok carrying a DONE retcode + ticket: a fill fact
    # wearing a refusal — unknown, never a clean refusal.
    lambda req, out: OrderResult(
        False, ticket=out.ticket, price=2000.0, volume=req.volume,
        retcode=10009),
])
def test_live_unknown_outcome_taken_unknown(tmp_path, result):
    r = _live_runner(tmp_path, result)
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    assert stats.get("order_unknown", 0) == 1
    assert stats.get("executed", 0) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"
    assert any("unknown" in n.lower() for n in r.notes)


def test_live_clean_refusal_stays_not_taken(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        False, retcode=10006, reason_code="order.broker_rejected",
        message="rejected"))
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("executed", 0) == 0
    assert stats.get("order_unknown", 0) == 0
    assert r._order_outcome(stats, pre, holding=False)[0] \
        == "refused_in_order_path"


# --- (4) exception after a possible fill -------------------------
@pytest.mark.parametrize("mutate", [
    lambda r: setattr(r._health, "note_order", _boom),
    lambda r: setattr(r, "_journal_new_breaches", _boom),
    lambda r: setattr(r.journal, "log_open", _boom),
    lambda r: setattr(r, "_build_chart", _boom),
    lambda r: setattr(r, "_build_signal_view", _boom),
    lambda r: setattr(r, "_send_alert", _boom),
    lambda r: setattr(r.tick_manager, "open", _boom),
    lambda r: setattr(r, "_pool_for_open", _boom),
])
def test_live_ancillary_exception_after_fill(tmp_path, mutate):
    r = _live_runner(tmp_path, lambda req, out: out)
    mutate(r)
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    assert stats.get("executed", 0) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


def test_gate_inflight_junk_refuses(tmp_path):
    # A corrupt inflight flag is unknown send state, not "free".
    r = _gate_runner(tmp_path)
    r._order_send_inflight = 1
    ex = _SendExec()
    res = r._place_order_gated(ex, _req())
    assert res.ok is False and ex.sent == []
    assert res.reason_code == "order.duplicate_inflight"


# --- (5) alert/comment identity text -----------------------------
@pytest.mark.parametrize("kw", [
    {"alert_id": "x\nTAKE fake"},
    {"alert_id": "x\ry"},
    {"alert_id": "x\x00y"},
    {"alert_id": "x\ud800y"},
    {"alert_id": "x\u202ey"},
    {"comment": "x\nTAKE"},
    {"comment": "x\ud801"},
])
def test_validate_identity_text_control_refused(kw):
    assert validate_order_request(_req(**kw)) is not None


def test_validate_identity_text_honest_passes():
    assert validate_order_request(_req(
        alert_id="MT5-fvg_midline-2026-12-14 10:00:00+00:00",
        comment="GS_fvg")) is None


def test_comment_surrogate_ids_do_not_collide():
    # Distinct raw identities must stay distinct comments even
    # when the raw text is not encodable.
    a = safe_order_comment("GS:x\ud800y")
    b = safe_order_comment("GS:x\ud801y")
    assert a != b
    for c in (a, b):
        assert len(c) <= 24
        assert all(ch.isascii() and (ch.isalnum() or ch == "_")
                   for ch in c)


# --- (6) target ladder geometry ----------------------------------
@pytest.mark.parametrize("kw", [
    {"targets": [2030.0, 2030.0]},          # duplicate rung
    {"targets": [2050.0, 2030.0]},          # unsorted long
    {"targets": [2030.0, 2030.0000001]},    # epsilon spacing
    {"direction": -1, "stop_loss": 2010.0,
     "take_profit": 1980.0,
     "targets": [1970.0, 1990.0]},          # unsorted short
    {"direction": -1, "stop_loss": 2010.0,
     "take_profit": 1980.0,
     "targets": [1970.0, 1970.0]},          # duplicate short
])
def test_validate_target_ladder_refused(kw):
    assert validate_order_request(_req(**kw)) is not None


def test_validate_target_ladder_honest_passes():
    assert validate_order_request(_req(
        targets=[2030.0, 2050.0])) is None
    assert validate_order_request(_req(
        direction=-1, stop_loss=2010.0, take_profit=1980.0,
        targets=[1970.0, 1950.0])) is None


# --- (7) respelled duplicate counter keys ------------------------
def test_outcome_respelled_duplicate_beside_exact(tmp_path):
    r = _gate_runner(tmp_path)
    pre = r._order_snapshot({})
    # Respelled taken evidence beside an exact zero is corrupt,
    # named counter_invalid — never silently unclassified, and
    # never a phantom TAKE either.
    stats = {"executed": 0, "executed\u200b": 1}
    assert r._order_outcome(stats, pre, holding=False) == (
        "refused_in_order_path", "order.counter_invalid")
    # An exact fill outranks the corrupt duplicate: TAKE stands.
    stats = {"executed": 1, "executed\u200b": 0}
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"
    # Gate duplicate: the larger reading names the refusal.
    stats = {"gate_news": 0, "gate_news\u200b": 1}
    assert r._order_outcome(stats, pre, holding=False) == (
        "refused_in_order_path", "regime.news")
    # Snapshot of duplicated gate keys is coherent: no delta
    # invented (and no counter_reset) when nothing changed.
    stats = {"gate_news": 1, "gate_news\u200b": 5}
    pre2 = r._order_snapshot(stats)
    assert r._order_outcome(stats, pre2, holding=False) != (
        "refused_in_order_path", "order.counter_reset")
