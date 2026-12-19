"""Exec round6 slice B audit: mt5_runner close/modify/cancel/
reconcile/protection/pending management, fail-closed.

Each test asserts the SAFE behaviour; failures on base 1fe4668 are
confirmed defects.  Scratch only: in-memory stub executors and the
strict FakeMT5 terminal; no real paths, no broker.
"""
import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    PendingOrder,
    Position,
)
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    MT5RunnerConfig,
    PendingOrderState,
)
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.tick_manager import TickAction

NAN = float("nan")


class _Exec:
    """Scriptable executor: close/modify/cancel replies are set per
    test; positions/pending lists are the broker truth."""

    def __init__(self):
        self._positions = []
        self._pending = []
        self.modifies = []
        self.closes = []
        self.cancels = []
        self.close_res = None        # callable(ticket, volume)
        self.modify_res = None
        self.cancel_res = None
        self.pending_exc = None
        self.positions_exc = None
        self.spec = gold_spec()

    def symbol_spec(self, symbol):
        return self.spec

    def positions(self, symbol=None):
        if self.positions_exc is not None:
            raise self.positions_exc
        return list(self._positions)

    def pending_orders(self, symbol=None):
        if self.pending_exc is not None:
            raise self.pending_exc
        return list(self._pending)

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        if self.modify_res is not None:
            return self.modify_res(ticket, sl, tp)
        return OrderResult(True, ticket=ticket, message="ok")

    def close_position(self, ticket, volume=None):
        self.closes.append((ticket, volume))
        if self.close_res is not None:
            return self.close_res(ticket, volume)
        return OrderResult(True, ticket=ticket, price=2010.0,
                           volume=volume or 0.0, message="ok")

    def cancel_pending(self, ticket):
        self.cancels.append(ticket)
        if self.cancel_res is not None:
            return self.cancel_res(ticket)
        return OrderResult(True, ticket=ticket, message="removed")


def _runner(tmp_path, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=cfg_kw.pop("news_pause_enabled", False),
        **cfg_kw)
    feed = NS(account_state=lambda: {"equity": 10000.0,
                                     "balance": 10000.0,
                                     "trade_mode": 0},
              order_margin=lambda **k: 1.0)
    runner = MT5Runner(cfg, feed=feed, executor=_Exec())
    runner._last_tick = {"mid": 2000.0, "bid": 1999.85,
                         "ask": 2000.15, "spread": 0.30}
    runner.notes = []
    runner.journal.log_note = runner.notes.append
    runner.closed_records = []
    runner.journal.log_close = (
        lambda **k: runner.closed_records.append(k))
    runner._send_alert = lambda *a, **k: None
    return runner


def _hold(runner, ticket=101, direction=1, entry=2000.0, vol=0.04,
          alert="base-alert", sl=None):
    stop = sl if sl is not None else entry - direction * 10.0
    req = OrderRequest(symbol=runner.cfg.symbol, direction=direction,
                       volume=vol, stop_loss=stop, entry_ref=entry,
                       targets=[entry + direction * 20.0], atr=5.0,
                       bar_index=5, alert_id=alert)
    runner.tick_manager.open(ticket=ticket, request=req,
                             fill_price=entry, entry_bar=6,
                             broker_sl=stop)
    runner.executor._positions.append(Position(
        ticket=ticket, symbol=runner.cfg.symbol, direction=direction,
        volume=vol, entry_price=entry, sl=stop, tp=None,
        magic=runner.cfg.magic, alert_id=alert))
    return runner.tick_manager.position(ticket)


def _pending_state(runner, ticket=201, alert="pend-alert", vol=0.04,
                   **kw):
    state = PendingOrderState(
        ticket=ticket, kind="limit", direction=1, level=1990.0,
        volume=vol, sl=1980.0, tp=2020.0, alert_id=alert,
        playbook="", zone=None, invalidation=1980.0, placed_bar=1,
        expiry_bar=99, **kw)
    runner._pending_orders[ticket] = state
    return state


def _partial_fill_res(filled):
    return lambda ticket, volume=None: OrderResult(
        True, ticket=ticket, price=2010.0, volume=filled,
        retcode=10010, message="done partial")


# ------------------------------------------------------------------ A
# DONE_PARTIAL (retcode 10010, filled < requested) ignored outside
# _runner_partial: phantom full closes / over-booked partial legs.
def test_a1_tick_partial_done_partial_books_filled_only(tmp_path):
    r = _runner(tmp_path)
    pos = _hold(r, vol=0.04)
    r.executor.close_res = _partial_fill_res(0.01)
    r.tick_manager.on_tick = lambda t, p: [
        TickAction("partial", volume=0.02, reason="partial_tier_1")]
    r._manage_tick(2010.0, {"tick_actions": 0})
    assert pos.volume == pytest.approx(0.03)     # only 0.01 left book
    assert pos.partial_done is False             # tier not burned
    assert sum(leg["volume"] for leg in pos.banked_legs) == \
        pytest.approx(0.01)


def test_a2_stop_hit_done_partial_is_not_a_full_close(tmp_path):
    r = _runner(tmp_path)
    pos = _hold(r, vol=0.04)
    r.executor.close_res = _partial_fill_res(0.01)
    r.tick_manager.on_tick = lambda t, p: [
        TickAction("stop_hit", volume=0.04, reason="stop")]
    r._manage_tick(1990.0, {"tick_actions": 0})
    assert r.tick_manager.position(101) is not None
    assert pos.volume == pytest.approx(0.03)
    assert r.closed_records == []                # no phantom close
    assert any("partial" in n.lower() for n in r.notes)


def test_a3_trim_done_partial_keeps_layer_book(tmp_path):
    r = _runner(tmp_path)
    pos = _hold(r, vol=0.04)
    r.tick_manager.add_layer(101, entry=2005.0, volume=0.02,
                             sl=1995.0, alert_id="layer-1",
                             playbook="")
    pos.volume = 0.06
    r.executor._positions[0].volume = 0.06
    r.executor.close_res = _partial_fill_res(0.01)
    out = r.trim_top_layer()
    assert "trimmed" not in out
    assert len(r.tick_manager.layers(101)) == 2  # layer not popped
    assert pos.volume == pytest.approx(0.05)


def test_a4_friday_batch_partial_failures_not_claimed_done(tmp_path):
    r = _runner(tmp_path, friday_close_action="close")
    _hold(r, ticket=101, vol=0.04)
    _hold(r, ticket=102, vol=0.02, alert="second")
    _pending_state(r, ticket=201)
    # 101 closes DONE_PARTIAL half; 102 closes full; cancel fails.
    r.executor.close_res = (
        lambda ticket, volume=None: OrderResult(
            True, ticket=ticket, price=2000.0,
            volume=0.02,
            retcode=10010 if ticket == 101 else 10009))
    r.executor.cancel_res = lambda ticket: OrderResult(
        False, ticket=ticket, message="requote")
    friday = datetime(2026, 12, 18, 21, 30, tzinfo=timezone.utc)
    assert friday.weekday() == 4
    r._maybe_friday_close({"mid": 2000.0, "time": friday}, {})
    assert r._friday_close_done_date is None     # NOT complete
    assert r.tick_manager.position(101) is not None
    assert r.tick_manager.position(102) is None
    assert 201 in r._pending_orders              # cancel retry kept
    assert len(r.closed_records) == 1            # only the true close


# ------------------------------------------------------------------ B
# Stop widening judged by |entry-stop|: a profit-locked stop above
# entry could be moved back DOWN to breakeven (risk re-opened).
def test_b1_profit_lock_stop_never_moves_back(tmp_path):
    assert MT5Runner._stop_is_widening(
        direction=1, entry=2000.0, old_stop=2010.0,
        new_stop=2000.0) is True
    assert MT5Runner._stop_is_widening(
        direction=-1, entry=2000.0, old_stop=1990.0,
        new_stop=2000.0) is True
    assert MT5Runner._stop_is_widening(
        direction=1, entry=2000.0, old_stop=2010.0,
        new_stop=2015.0) is False
    r = _runner(tmp_path)
    _hold(r, sl=2010.0)
    res = r._guarded_modify_sl(101, 2000.0)
    assert res.ok is False and r.executor.modifies == []


def test_b2_modify_reply_for_other_ticket_not_booked(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    r.executor.modify_res = lambda t, sl, tp=None: OrderResult(
        True, ticket=999, message="done")
    res = r._guarded_modify_sl(101, 1995.0)
    assert res.ok is False
    assert any("unknown" in n.lower() or "mismatch" in n.lower()
               for n in r.notes)


# ------------------------------------------------------------------ C
# Cancel-failure fill matching: empty alert / foreign symbol /
# already-accounted base read as "filled", pending dropped while
# the order still rests at the broker.
def test_c1_cancel_fail_empty_alert_is_not_a_fill(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r, alert="")
    r.executor._positions.append(Position(
        ticket=777, symbol=r.cfg.symbol, direction=1, volume=0.04,
        entry_price=1990.0, sl=1980.0, magic=r.cfg.magic,
        alert_id=""))
    r.executor.cancel_res = lambda t: OrderResult(
        False, ticket=t, message="requote")
    assert r._cancel_pending(201, "test", {}) is False
    assert 201 in r._pending_orders


def test_c2_cancel_fail_foreign_symbol_is_not_a_fill(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r, alert="pend-alert")
    r.executor._positions.append(Position(
        ticket=777, symbol="EURUSD", direction=1, volume=0.04,
        entry_price=1.08, sl=1.07, magic=r.cfg.magic,
        alert_id="pend-alert"))
    r.executor.cancel_res = lambda t: OrderResult(
        False, ticket=t, message="requote")
    assert r._cancel_pending(201, "test", {}) is False
    assert 201 in r._pending_orders


def test_c3_cancel_fail_accounted_base_keeps_remainder(tmp_path):
    # Partial fill already booked (base 0.02 held); remainder 0.02
    # still rests.  Cancel fails: zero NEW volume is not a fill —
    # the remainder must stay tracked, not dropped as filled.
    r = _runner(tmp_path)
    _hold(r, vol=0.02, alert="pend-alert")
    _pending_state(r, vol=0.02, alert="pend-alert")
    r.executor.cancel_res = lambda t: OrderResult(
        False, ticket=t, message="requote")
    assert r._cancel_pending(201, "test", {}) is False
    assert 201 in r._pending_orders


def test_c4_cancel_reply_other_ticket_keeps_pending(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r)
    r.executor.cancel_res = lambda t: OrderResult(
        True, ticket=999, message="removed")
    assert r._cancel_pending(201, "test", {}) is False
    assert 201 in r._pending_orders


# ------------------------------------------------------------------ D
# Pending audit: a failed live fetch read as "nothing resting" and
# deleted every recorded pending as broker-cancelled.
def test_d1_audit_fetch_failure_keeps_pendings(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r)
    r.executor.pending_exc = RuntimeError("terminal down")
    r.executor.cancel_res = lambda t: OrderResult(
        False, ticket=t, message="terminal down")
    summary = r._audit_pending_orders({})
    assert 201 in r._pending_orders
    assert summary["cancelled"].get("broker_cancelled", 0) == 0


def test_d2_audit_empty_alert_not_filled_by_stranger(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r, alert="")
    r.executor._pending.append(PendingOrder(
        ticket=201, symbol=r.cfg.symbol, kind="limit", direction=1,
        price=1990.0, volume=0.04, sl=1980.0, tp=2020.0,
        magic=r.cfg.magic, alert_id=""))
    r.executor._positions.append(Position(
        ticket=777, symbol=r.cfg.symbol, direction=1, volume=0.04,
        entry_price=1990.0, sl=1980.0, magic=r.cfg.magic,
        alert_id=""))
    summary = r._audit_pending_orders({})
    assert summary["filled"] == 0


# ------------------------------------------------------------------ E
# One-shot management flags burned before the broker answer: a
# failed bank/trim/breakeven never retries.
def test_e1_preprint_failed_be_retries_and_is_journaled(tmp_path):
    from goldenswing.live.news import NewsEvent
    now = datetime(2026, 1, 6, 13, 0, tzinfo=timezone.utc)
    r = _runner(tmp_path, news_pause_enabled=True)
    r.cfg.news_preprint_action = "be"
    r.news = NS(next_extreme_event=lambda when: (
        NewsEvent("NFP", now + timedelta(minutes=20)), 20.0),
        PREPRINT_LEAD_MIN=30.0)
    r._tick_datetime = lambda: now
    pos = _hold(r, vol=0.10)
    ctx = {"style_key": "intraday", "invalidation": 1990.0}
    r.executor.modify_res = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="invalid stops")
    assert r._preprint_for_position(101, pos, ctx, 2000.0, 5.0,
                                    {}) is False
    assert any("pre-print" in n and "FAILED" in n for n in r.notes)
    # Broker recovers: the same print must be retried, not burned.
    r.executor.modify_res = None
    assert r._preprint_for_position(101, pos, ctx, 2000.0, 5.0,
                                    {}) is True
    assert (101, 2000.0, None) in r.executor.modifies


# ------------------------------------------------------------------ F
# Ladder rung popped before the cancel answer: failed cancel ate
# the rung while the old order still rests.
def test_f1_ladder_rung_survives_failed_cancel(tmp_path):
    r = _runner(tmp_path)
    state = _pending_state(r, ladder_levels=[1985.0],
                           ladder_lots=[0.04])
    # Force conviction collapse with level-dead + thesis-alive.
    import goldenswing.execution.mt5_runner as mr
    verdict = NS(alive=False, conviction=0.1, detail="dead",
                 weakest=lambda: "level",
                 movers=[{"name": "level_integrity",
                          "contribution": -0.9},
                         {"name": "bias_alignment",
                          "contribution": 0.5}],
                 kill_detail=lambda: "level consumed")
    orig_gather, orig_rejudge = (mr._validity.gather_evidence,
                                 mr._validity.rejudge)
    mr._validity.gather_evidence = lambda ctx: []
    mr._validity.rejudge = lambda s, e, w: verdict
    def _empty(**_k):
        return {}
    r._validity_ctx = _empty
    r._weights = _empty
    r._save_pending_validity = lambda: None
    r.executor.cancel_res = lambda t: OrderResult(
        False, ticket=t, message="requote")
    try:
        r._rejudge_pending(state, clock="H1", stats={}, frame=None)
    finally:
        mr._validity.gather_evidence = orig_gather
        mr._validity.rejudge = orig_rejudge
    assert state.ladder_levels == [1985.0]
    assert state.ladder_lots == [0.04]
    assert 201 in r._pending_orders


# ------------------------------------------------------------------ G
# Reconcile identity: ticket reused by a foreign-symbol / opposite
# position read as our tracked position still open.
def test_g1_ticket_reuse_foreign_symbol_closes_tracked(tmp_path):
    r = _runner(tmp_path)
    _hold(r, vol=0.04)
    r.executor._positions = [Position(
        ticket=101, symbol="EURUSD", direction=1, volume=0.10,
        entry_price=1.08, sl=1.07, tp=1.10, magic=0, alert_id="")]
    r._reconcile(2000.0, {})
    assert r.tick_manager.position(101) is None
    assert len(r.closed_records) == 1
    assert any("reuse" in n.lower() or "identity" in n.lower()
               for n in r.notes)


def test_g2_ticket_reuse_opposite_direction_closes_tracked(tmp_path):
    r = _runner(tmp_path)
    _hold(r, vol=0.04)
    r.executor._positions = [Position(
        ticket=101, symbol=r.cfg.symbol, direction=-1, volume=0.04,
        entry_price=2001.0, sl=2011.0, tp=None,
        magic=r.cfg.magic, alert_id="base-alert")]
    r._reconcile(2000.0, {})
    # Tracked long booked closed; the stranger short is adopted
    # fresh on its own identity, never managed as the long.
    assert len(r.closed_records) == 1
    fresh = r.tick_manager.position(101)
    assert fresh is not None and fresh.direction == -1


def test_g3_duplicate_broker_rows_named_first_kept(tmp_path):
    r = _runner(tmp_path)
    pos = _hold(r, vol=0.04)
    dup = Position(ticket=101, symbol=r.cfg.symbol, direction=1,
                   volume=0.40, entry_price=2000.0, sl=1900.0,
                   magic=r.cfg.magic, alert_id="base-alert")
    r.executor._positions.append(dup)
    r._reconcile(2000.0, {})
    assert r.tick_manager.position(101) is pos
    assert pos.volume == pytest.approx(0.04)
    assert any("duplicate" in n.lower() for n in r.notes)


def test_g4_drift_junk_broker_stop_never_synced(tmp_path):
    r = _runner(tmp_path)
    _hold(r, vol=0.04)
    r.executor._positions[0].sl = "junk-stop"
    r.executor._positions[0].volume = NAN
    r._reconcile(2000.0, {})          # must not crash / sync inf
    stop = r.tick_manager.effective_stop(101)
    assert stop is not None and math.isfinite(stop)
    assert any("drift" in n.lower() for n in r.notes)


def test_g5_reconcile_pending_junk_row_isolated(tmp_path):
    r = _runner(tmp_path)
    r.executor._pending = [
        NS(ticket="junk", symbol=r.cfg.symbol, kind="limit",
           direction=1, price=1990.0, volume=0.04, sl=1980.0,
           tp=None, magic=r.cfg.magic, alert_id="x"),
        PendingOrder(ticket=202, symbol=r.cfg.symbol, kind="limit",
                     direction=1, price=1990.0, volume=0.04,
                     sl=1980.0, tp=2020.0, magic=r.cfg.magic,
                     alert_id="good"),
    ]
    r._reconcile(2000.0, {})          # junk row must not kill pass
    assert 202 in r._pending_orders


# ------------------------------------------------------------------ H
# _record_close booked junk prices and dropped tracking.
@pytest.mark.parametrize("price", [0.0, -5.0, NAN, float("inf"),
                                   "2000"])
def test_h1_record_close_junk_price_keeps_tracking(tmp_path, price):
    r = _runner(tmp_path)
    _hold(r)
    r._record_close(101, price, "stop", {})
    assert r.tick_manager.position(101) is not None
    assert r.closed_records == []


def test_h2_broker_close_price_junk_deal_falls_back(tmp_path):
    r = _runner(tmp_path)
    r.executor.closing_deal = lambda t: {"price": NAN,
                                         "reason": "sl"}
    price, _note = r._broker_close_price(101, 1990.0)
    assert price == 1990.0


# ------------------------------------------------------------------ I
# Protection backoff keyed by ticket alone: a reused ticket's naked
# position inherited the dead position's backoff + alerted flag.
def test_i1_protect_state_not_inherited_on_ticket_reuse(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 5.0
    naked = Position(ticket=101, symbol=r.cfg.symbol, direction=1,
                     volume=0.04, entry_price=2000.0, sl=None,
                     tp=None, magic=0, alert_id="")
    r.executor.modify_res = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="requote")
    assert r._protect_broker_position(naked, 2000.0, "test") is False
    # Ticket reused by a DIFFERENT naked position (new entry).
    reused = Position(ticket=101, symbol=r.cfg.symbol, direction=1,
                      volume=0.04, entry_price=2100.0, sl=None,
                      tp=None, magic=0, alert_id="")
    r.executor.modify_res = None
    assert r._protect_broker_position(reused, 2100.0, "test") is True
    assert r.executor.modifies[-1][0] == 101


def test_i2_protect_reply_other_ticket_not_protected(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 5.0
    naked = Position(ticket=101, symbol=r.cfg.symbol, direction=1,
                     volume=0.04, entry_price=2000.0, sl=None,
                     tp=None, magic=0, alert_id="")
    r.executor.modify_res = lambda t, sl, tp=None: OrderResult(
        True, ticket=999, message="done")
    assert r._protect_broker_position(naked, 2000.0, "test") is False
    assert naked.sl is None
    assert not any("PROTECTED ticket" in n for n in r.notes)


# ------------------------------------------------------------------ J
# Volume arithmetic: float dust under-banked a partial; junk spec
# step/min sent an unquantized volume.
def test_j1_runner_partial_volume_dust_quantizes_exact(tmp_path):
    r = _runner(tmp_path)
    pos = _hold(r, vol=0.58)
    sent = []
    r.executor.close_res = lambda t, volume=None: (
        sent.append(volume) or OrderResult(
            True, ticket=t, price=2010.0, volume=volume))
    assert r._runner_partial(101, pos, 0.5, "tp_zone", {},
                             2010.0) is True
    assert sent == [pytest.approx(0.29)]


def test_j2_runner_partial_junk_spec_refused(tmp_path):
    r = _runner(tmp_path)
    pos = _hold(r, vol=0.04)
    r.executor.spec = NS(volume_step=NAN, min_volume=NAN,
                         money_for_move=lambda d, v: abs(d) * v)
    assert r._runner_partial(101, pos, 0.5, "tp_zone", {},
                             2010.0) is False
    assert r.executor.closes == []


# ------------------------------------------------------------------ K
# Duplicate pending for the same setup placed twice.
def test_k1_duplicate_pending_same_alert_refused(tmp_path):
    r = _runner(tmp_path)
    _pending_state(r, alert="dup-alert")
    sig = NS(direction=1, atr=5.0, invalidation=1980.0,
             alert_id="dup-alert", score=80.0)
    pb = NS(name="test_pb")
    # entry_ref is the resting level on every live pending
    # request (exec10b coherence); without it the identity
    # refusal fires before the duplicate check.
    request = OrderRequest(
        symbol=r.cfg.symbol, direction=1, volume=0.04,
        order_kind="limit", order_price=1990.0, entry_ref=1990.0,
        stop_loss=1980.0, take_profit=2020.0, magic=r.cfg.magic,
        alert_id="dup-alert")
    placed = []
    r._place_order_gated = lambda ex, req: placed.append(req) or \
        OrderResult(True, ticket=555, price=1990.0, volume=0.04)
    ok = r._place_pending_order(pb, sig, {}, "limit", 1990.0,
                                request, request, {}, 1)
    assert ok is False and placed == []
    assert any("duplicate" in n.lower() for n in r.notes)


# ------------------------------------------------------------------ L
# positions() raising inside a tick close seam killed the whole
# management pass (other tickets unmanaged).
def test_l1_stop_hit_positions_raise_is_named_skip(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    r.executor.positions_exc = RuntimeError("terminal down")
    r.tick_manager.on_tick = lambda t, p: [
        TickAction("stop_hit", volume=0.04, reason="stop")]
    r._manage_tick(1990.0, {"tick_actions": 0})   # must not raise
    assert r.tick_manager.position(101) is not None
    assert r.closed_records == []
    assert any("stop" in n.lower() for n in r.notes)


# ------------------------------------------------------- composed
def test_composed_live_shape_rehearsal(tmp_path):
    """Qualified candidate -> place -> modify SL (failure injected,
    named, retried) -> partial close DONE_PARTIAL -> close rest,
    against the strict FakeMT5 terminal (comment charset/length,
    filling, volume step, stops level, retcodes)."""
    fake = FakeMT5(base_price=2000.0, stops_level_points=50)
    executor = MT5Executor(mt5_module=fake, magic=260101)
    r = _runner(tmp_path)
    r.executor = executor
    r.cfg.magic = 260101
    # Place: demo gate at send + strict comment/filling validation.
    request = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.04, stop_loss=1990.0,
        take_profit=2020.0, entry_ref=2000.0, atr=5.0,
        alert_id="MT5-test_pb-2026-12-16", magic=260101)
    res = r._place_order_gated(executor, request)
    assert res.ok, res.message
    ticket = res.ticket
    assert fake.positions_store[0].volume == pytest.approx(0.04)
    pos_req = OrderRequest(
        symbol="XAUUSD", direction=1, volume=0.04, stop_loss=1990.0,
        entry_ref=res.price, targets=[2020.0], atr=5.0,
        alert_id="MT5-test_pb-2026-12-16")
    r.tick_manager.open(ticket=ticket, request=pos_req,
                        fill_price=res.price, entry_bar=6,
                        broker_sl=1990.0)
    pos = r.tick_manager.position(ticket)
    # Failure injected: breakeven modify inside the stops level is
    # refused by the terminal; named, stop unchanged, retryable.
    fake.base_price = 2000.10
    bad = r._guarded_modify_sl(ticket, 2000.05)
    assert bad.ok is False
    assert fake.positions_store[0].sl == pytest.approx(1990.0)
    # Price recovers: breakeven lands.
    fake.base_price = 2010.0
    good = r._guarded_modify_sl(ticket, res.price)
    assert good.ok, good.message
    assert fake.positions_store[0].sl == pytest.approx(res.price)
    # Partial close: broker DONE_PARTIAL fills half the request.
    orig_send = fake.order_send

    def partial_send(req):
        out = orig_send(dict(req, volume=0.01)) \
            if req.get("action") == fake.TRADE_ACTION_DEAL \
            and "position" in req else orig_send(req)
        if out is not None and req.get("action") == \
                fake.TRADE_ACTION_DEAL and "position" in req:
            out.retcode = 10010
        return out
    fake.order_send = partial_send
    assert r._runner_partial(ticket, pos, 0.5, "tp_zone", {},
                             2010.0) is True
    assert pos.volume == pytest.approx(0.03)   # filled 0.01 only
    fake.order_send = orig_send
    # Close the rest in full; journal close exactly once.
    res2 = executor.close_position(ticket)
    assert res2.ok and res2.volume == pytest.approx(0.03)
    r._record_close(ticket, res2.price, "manual", {})
    assert r.tick_manager.position(ticket) is None
    assert len(r.closed_records) == 1
    assert fake.positions_store == []
