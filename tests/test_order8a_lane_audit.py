"""Order round8 slice A audit: dispatch / TAKE / NOT-TAKEN booking.

NEW composed shapes beyond rounds 1-7: bare/unnamed and
ambiguous-retcode broker replies booked clean NOT TAKEN,
retcode-kind incoherence (PLACED on a market send, DONE on a
pending send, DONE/PARTIAL with zero fill facts), fill facts
that cannot be clean (through-stop / beyond-TP / off-grid /
below-minimum volume), ticket identity collisions overwriting
the tracked book, ancillary + BaseException failures between
send and booking, signal mutation during the send flipping the
booking, generator/iterator candidate targets crashing unnamed,
and counter keys/values outside the exact shape (bytes keys,
astronomical counters, bool pending-ticket baseline).  Every
degenerate must fail closed named: unknown never books clean,
never re-arms a duplicate against a possible fill, TAKE only
for filled / placed-pending truth.
"""
from types import SimpleNamespace as NS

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
)


def _boom(*_a, **_k):
    raise RuntimeError("ancillary died after fill")


# --- (1) bare / unreadable / twin broker replies ------------------
@pytest.mark.parametrize("result", [
    NS(), NS(ok=None), NS(ok="yes"), object(), set(),
    (x for x in []),
])
def test_normalize_bare_result_is_unreadable(result):
    res = normalize_order_result(result)
    assert res.ok is False
    assert res.reason_code == "order.result_unreadable"


def test_normalize_respelled_twin_field_unreadable():
    # A respelled retcode twin beside the canonical DONE claim
    # is ambiguous evidence, never a clean TAKE.
    res = normalize_order_result(NS(
        ok=True, ticket=7001, price=2000.0, volume=0.04,
        retcode=10009, **{"retcode\u200b": 10006}))
    assert res.ok is False
    assert res.reason_code == "order.result_unreadable"
    twin = NS(ok=True, ticket=7001, price=2000.0, volume=0.04)
    twin.Ticket = 7002
    res = normalize_order_result(twin)
    assert res.ok is False
    assert res.reason_code == "order.result_unreadable"


@pytest.mark.parametrize("result", [
    lambda req, out: NS(ok=False),          # unnamed refusal
    lambda req, out: OrderResult(False),    # bare refusal
    lambda req, out: NS(),                  # no claim at all
])
def test_live_unnamed_refusal_is_unknown(tmp_path, result):
    r = _live_runner(tmp_path, result)
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    assert stats.get("order_unknown", 0) == 1
    assert stats.get("executed", 0) == 1
    assert stats.get("broker_refused", 0) == 0
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


# --- (2) ambiguous retcode families -------------------------------
@pytest.mark.parametrize("retcode,code", [
    (10011, "order.broker_error"),
    (10012, "order.timeout"),
    (10023, "order.order_changed"),
    (10028, "order.locked"),
    (10029, "order.frozen"),
    (10031, "order.no_connection"),
])
def test_live_ambiguous_retcode_is_unknown(tmp_path, retcode, code):
    # Timeout / no-connection / broker-error / locked / frozen /
    # state-changed do not prove the order never executed:
    # booking them NOT TAKEN re-arms a duplicate against a
    # possible live fill.
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        False, retcode=retcode, reason_code=code,
        message="ambiguous"))
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("order_unknown", 0) == 1
    assert stats.get("executed", 0) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"
    assert r.tick_manager.tickets() == []


def test_live_definitive_requote_stays_not_taken(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        False, retcode=10004, reason_code="order.requote",
        message="requote"))
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("executed", 0) == 0
    assert stats.get("order_unknown", 0) == 0
    assert r._order_outcome(stats, pre, holding=False)[0] \
        == "refused_in_order_path"


# --- (3) retcode-kind / fill-fact incoherence, market -------------
@pytest.mark.parametrize("result", [
    # PLACED (resting pending) answering a market send.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0, volume=req.volume,
        retcode=10008),
    # DONE with zero fill facts.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=0.0, volume=0.0,
        retcode=10009),
    # DONE_PARTIAL with zero filled volume.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0, volume=0.0,
        retcode=10010),
    # DONE_PARTIAL below the broker minimum lot.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0, volume=0.0009,
        retcode=10010),
])
def test_live_incoherent_market_reply_unknown(tmp_path, result):
    r = _live_runner(tmp_path, result)
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    assert stats.get("order_unknown", 0) == 1
    assert stats.get("executed", 0) == 1
    assert r.tick_manager.tickets() == []
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


@pytest.mark.parametrize("result", [
    # Partial claim carrying the full requested volume.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0, volume=req.volume,
        retcode=10010),
    # Fill through the broker stop.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=1980.0, volume=req.volume,
        retcode=10009),
    # Fill beyond the take-profit / far from the entry.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2100.0, volume=req.volume,
        retcode=10009),
    # Off-step fill volume (step 0.01) and below-minimum volume.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0, volume=0.015,
        retcode=10010),
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0, volume=0.005,
        retcode=10010),
    # Off-grid fill price (point 0.001).
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0005,
        volume=req.volume, retcode=10009),
])
def test_live_incoherent_fill_facts_not_clean(tmp_path, result):
    # The fill may be live, so it is tracked — but never booked
    # as a clean TAKE: order_unknown + a critical named note.
    r = _live_runner(tmp_path, result)
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    assert stats.get("executed", 0) == 1
    assert stats.get("order_unknown", 0) == 1
    assert len(r.tick_manager.tickets()) == 1
    assert any("incoherent" in n.lower() or "unknown" in n.lower()
               for n in r.notes)


def test_live_owner_inversion_far_entry_not_clean_take(tmp_path):
    # Owner live payload: inversion SHORT 3670.7 / 3699.4 /
    # 3621.0.  A PLACED reply on that send is a resting order,
    # never a filled TAKE dressed at the far entry.
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=3670.7, volume=req.volume,
        retcode=10008))
    # Keep _live_runner's weekend clock pin (battery58).
    r._last_tick = {**(r._last_tick or {}), "mid": 3670.7,
                    "bid": 3670.55, "ask": 3670.85}
    sig = NS(direction=-1, score=80.0, entry_ref=3670.7,
             invalidation=3699.4, targets=[3621.0], atr=10.0,
             index=100)
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, sig, stats)
    assert stats.get("order_unknown", 0) == 1
    assert r.tick_manager.tickets() == []
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


def test_live_owner_killzone_clean_fill_still_taken(tmp_path):
    # Owner live payload: killzone SHORT 3719.9 / 3730.6 /
    # 3696.2 with a coherent DONE reply stays a clean TAKE.
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=3719.9, volume=req.volume,
        retcode=10009))
    # Keep _live_runner's weekend clock pin (battery58).
    r._last_tick = {**(r._last_tick or {}), "mid": 3719.9,
                    "bid": 3719.75, "ask": 3720.05}
    sig = NS(direction=-1, score=80.0, entry_ref=3719.9,
             invalidation=3730.6, targets=[3696.2], atr=10.0,
             index=100)
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, sig, stats)
    assert stats.get("executed", 0) == 1
    assert stats.get("order_unknown", 0) == 0
    assert len(r.tick_manager.tickets()) == 1
    assert r._order_outcome(stats, pre, holding=False) == (
        "filled", None)


# --- (4) retcode-kind / placed-fact incoherence, pending ----------
def _pending(r, stats):
    req = _req(order_kind="limit", order_price=1995.0,
               entry_ref=1995.0, stop_loss=1985.0,
               take_profit=2020.0, targets=[2030.0])
    return r._place_pending_order(
        PB, _live_sig(), None, "limit", 1995.0, req, req, stats,
        100)


@pytest.mark.parametrize("result", [
    # DONE / DONE_PARTIAL answering a pending send: filled or
    # partly filled, never resting placed-pending truth.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=1995.0, volume=req.volume,
        retcode=10009),
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=1995.0, volume=0.01,
        retcode=10010),
    # PLACED at a far price / wrong volume / zero facts: the
    # resting order is not the one that was asked for.
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=1500.0, volume=5.0,
        retcode=10008),
    lambda req, out: OrderResult(
        True, ticket=out.ticket, price=0.0, volume=0.0,
        retcode=10008),
])
def test_pending_incoherent_reply_unknown(tmp_path, result):
    r = _live_runner(tmp_path, result)
    stats = {}
    pre = r._order_snapshot(stats)
    assert _pending(r, stats) is True  # taken-unknown, no re-arm
    assert stats.get("order_unknown", 0) == 1
    assert stats.get("executed", 0) == 1
    assert stats.get("pending", 0) == 0
    assert r._pending_orders == {}
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


def test_pending_coherent_placed_still_pending(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=1995.0, volume=req.volume,
        retcode=10008))
    stats = {}
    pre = r._order_snapshot(stats)
    assert _pending(r, stats) is True
    assert stats.get("pending", 0) == 1
    assert stats.get("order_unknown", 0) == 0
    assert r._order_outcome(stats, pre, holding=False) == (
        "placed_pending", None)


# --- (5) ticket identity collisions -------------------------------
def test_pending_ticket_collision_preserves_old(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    old = NS(alert_id="old-setup", level=1900.0, volume=0.01,
             direction=-1, is_layer=False)
    r._pending_orders = {9001: old}
    stats = {}
    pre = r._order_snapshot(stats)
    assert _pending(r, stats) is True
    # The old resting order is never overwritten, and the new
    # acceptance books taken-unknown, never NOT TAKEN.
    assert r._pending_orders[9001] is old
    assert stats.get("order_unknown", 0) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


def test_market_ticket_collision_with_pending_unknown(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    old = NS(alert_id="old-setup", level=1900.0, volume=0.01,
             direction=-1, is_layer=False)
    r._pending_orders = {9001: old}
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)
    assert r._pending_orders[9001] is old
    assert r.tick_manager.tickets() == []
    assert stats.get("order_unknown", 0) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


# --- (6) ancillary / BaseException between send and booking -------
@pytest.mark.parametrize("mutate", [
    lambda r: setattr(r.entry_gate, "record_open", _boom),
    lambda r: setattr(r, "_record_open_identity", _boom),
])
def test_live_fingerprint_ancillary_after_fill(tmp_path, mutate):
    r = _live_runner(tmp_path, lambda req, out: out)
    mutate(r)
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    assert stats.get("executed", 0) == 1
    assert len(r.tick_manager.tickets()) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_live_executor_baseexception_books_unknown(tmp_path, exc):
    def result(req, out):
        raise exc()
    r = _live_runner(tmp_path, result)
    stats = {}
    pre = r._order_snapshot(stats)
    with pytest.raises(exc):
        r._place_live_order(PB, _live_sig(), stats)
    # The interrupt still propagates, but the possible fill is
    # booked taken-unknown first — never NOT TAKEN.
    assert stats.get("order_unknown", 0) == 1
    assert stats.get("executed", 0) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"
    assert r._order_send_inflight is False


def test_live_health_baseexception_books_unknown(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)

    def ki(*_a, **_k):
        raise KeyboardInterrupt
    r._health.note_order = ki
    stats = {}
    pre = r._order_snapshot(stats)
    with pytest.raises(KeyboardInterrupt):
        r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("executed", 0) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"


# --- (7) signal mutation during the send --------------------------
def test_live_signal_mutation_during_send(tmp_path):
    sig = _live_sig()

    def mutate(req, out):
        sig.direction = -1
        sig.entry_ref = 1500.0
        sig.invalidation = 2100.0
        sig.targets = [1400.0]
        return out

    r = _live_runner(tmp_path, mutate)
    stats = {}
    r._place_live_order(PB, sig, stats)  # must not raise
    assert stats.get("executed", 0) == 1
    tickets = r.tick_manager.tickets()
    assert len(tickets) == 1
    pos = r.tick_manager.position(tickets[0])
    assert pos.direction == 1 and pos.entry_price == 2000.0
    # Booking identity is the judged candidate, not the mutated
    # signal: no SELL card for a long fill.
    assert not any("SELL" in a or "-1" in a for a in r.alerts)
    assert any("+1" in n for n in r.notes if "fill" in n)


def test_pending_signal_mutation_during_send(tmp_path):
    sig = _live_sig()

    def mutate(req, out):
        sig.direction = -1
        sig.invalidation = 2100.0
        return OrderResult(True, ticket=out.ticket, price=1995.0,
                           volume=req.volume, retcode=10008)

    r = _live_runner(tmp_path, mutate)
    req = _req(order_kind="limit", order_price=1995.0,
               entry_ref=1995.0, stop_loss=1985.0,
               take_profit=2020.0, targets=[2030.0])
    stats = {}
    assert r._place_pending_order(
        PB, sig, None, "limit", 1995.0, req, req, stats, 100)
    states = list(r._pending_orders.values())
    assert len(states) == 1
    assert states[0].direction == 1
    assert states[0].invalidation == 1985.0


# --- (8) generator / corrupt candidate targets --------------------
@pytest.mark.parametrize("targets", [
    (x for x in [2030.0]),
    iter([2030.0]),
    [float("nan")],
    [2030.0, "junk"],
    {"tp1": float("inf")},
])
def test_live_corrupt_targets_refused_named(tmp_path, targets):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    sig.targets = targets
    stats = {}
    r._place_live_order(PB, sig, stats)  # must not raise
    assert r.executor.orders == []
    assert stats.get("executed", 0) == 0
    assert any(stats.get(k, 0) for k in stats
               if k.startswith(("gate_", "sizing", "invalidated")))


# --- (9) counter identity / magnitude -----------------------------
def test_outcome_bytes_counter_keys(tmp_path):
    r = _gate_runner(tmp_path)
    pre = r._order_snapshot({})
    # A bytes respelling of a taken counter is corrupt, named —
    # never silently unclassified.
    assert r._order_outcome({b"executed": 1}, pre, holding=False) \
        == ("refused_in_order_path", "order.counter_invalid")
    # A bytes respelling of a gate counter still names it.
    assert r._order_outcome({b"gate_news": 1}, pre, holding=False) \
        == ("refused_in_order_path", "regime.news")


def test_outcome_astronomical_counter_invalid(tmp_path):
    r = _gate_runner(tmp_path)
    pre = r._order_snapshot({})
    assert r._order_outcome(
        {"executed": 10 ** 400}, pre, holding=False) == (
        "refused_in_order_path", "order.counter_invalid")
    assert r._order_outcome(
        {"gate_news": 10 ** 400}, pre, holding=False) == (
        "refused_in_order_path", "order.counter_invalid")


def test_outcome_bool_pending_baseline_invalid(tmp_path):
    r = _gate_runner(tmp_path)
    pre = r._order_snapshot({})
    # True == 1 hid a genuinely new pending ticket 1 behind a
    # forged baseline: corrupt baseline, named, never a silent
    # NOT TAKEN and never a phantom placed-pending either.
    forged = (pre[0], {True}, *pre[2:])
    r._pending_orders = {1: NS(is_layer=False)}
    assert r._order_outcome({}, forged, holding=False) == (
        "refused_in_order_path", "order.counter_invalid")


# --- (10) empty alert identity at the send seam -------------------
def test_gate_empty_alert_id_refused(tmp_path):
    # An empty alert identity mints the bare "GS" comment every
    # other identity-less order carries — reconcile cannot tell
    # them apart.  Refused named before the broker.
    r = _gate_runner(tmp_path)
    ex = _SendExec()
    res = r._place_order_gated(ex, _req(alert_id=""))
    assert res.ok is False and ex.sent == []
    assert res.reason_code == "order.identity_mismatch"


def test_live_corrupt_pending_book_refused_named(tmp_path):
    # A resting-book entry with no direction/level crashed the
    # duplicate guard unnamed; unreadable book = cannot prove
    # no thesis twin, so the candidate refuses named.
    r = _live_runner(tmp_path, lambda req, out: out)
    r._pending_orders = {9001: NS(alert_id="old-setup")}
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    assert r.executor.orders == []
    assert stats.get("duplicate_working_order", 0) == 1
    assert r._order_outcome(stats, pre, holding=False) == (
        "refused_in_order_path", "order.duplicate_working")
