"""Exec round6 slice C audit: manager/runner/paper/gates.

Fail-closed contract: degenerate/forged shapes never mint a
fill, partial, trail, gate pass or protected claim; protective
legs (stop close, time stop) survive junk elsewhere in the bar
or state.  Probes were red on base 1fe4668.
"""
import math
from decimal import Decimal

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution.entry_gates import EntryGate, EntryGateConfig
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import ExnessPaperExecutor, stop_out_price
from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.manager import ExitEvent, ExitStepper, _direction, _fin
from goldenswing.execution.paper import PaperExecutor
from goldenswing.execution.startup_gate import GateVerdict, _scan_journal_tail
from goldenswing.execution.tick_manager import (
    TickAction,
    TickConfig,
    TickManager,
    _clean_tiers,
)

NAN = float("nan")


def req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
                "stop_loss": 95.0, "entry_ref": 100.0, "targets": [110.0],
                "atr": 2.0, "bar_index": 0}
    base.update(kw)
    return OrderRequest(**base)


def stepped():
    st = ExitStepper(ExitConfig(partial_frac=0.5))
    return st, st.open(ticket=1, request=req(), fill_price=100.0,
                       entry_bar=0)


def bar(idx, o, h, l, c):
    return {"index": idx, "open": o, "high": h, "low": l, "close": c}


# ---------------------------------------------------------------- manager
def test_fin_refuses_hostile_float_and_decimal():
    class Evil:
        def __float__(self):
            return 100.0
    assert _fin(Evil()) is None
    # Exact Decimal is a producer number shape (exec9c);
    # a Decimal subclass with a lying __float__ refuses.
    assert _fin(Decimal(5)) == 5.0

    class LyingDecimal(Decimal):
        def __float__(self):
            return 1e9
    assert _fin(LyingDecimal(5)) is None
    assert _fin(5) == 5.0


def test_direction_refuses_lying_int_subclass():
    class D(int):
        def __eq__(self, other):
            return True
        __hash__ = int.__hash__
    assert _direction(D(2)) is None
    assert _direction(1) == 1 and _direction(-1) == -1


def test_stop_close_survives_fabricated_favourable_leg():
    st, pos = stepped()
    events = st.step(pos, bar(1, 100, 160, 90, 100), 1)
    assert [e.kind for e in events] == ["close"]
    assert events[0].reason == "stop" and pos.closed


def test_epsilon_risk_mints_no_trail_or_partial():
    st, pos = stepped()
    pos.risk_price = 0.001
    events = st.step(pos, bar(1, 100, 111, 99, 110), 1)
    assert events == []
    assert pos.best_r == 0.0 and pos.trail_level is None
    assert pos.partial_done is False


def test_fabricated_trail_beyond_best_excursion_dropped():
    st, pos = stepped()
    pos.trail_level = 140.0
    events = st.step(pos, bar(1, 100, 101, 99, 100), 1)
    assert events == [] and pos.trail_level is None
    assert not pos.closed


def test_apply_forged_partial_and_close_refused():
    st, pos = stepped()
    st.apply(pos, ExitEvent("partial", "partial", 0.05, None))
    assert pos.volume == 0.10
    st.apply(pos, ExitEvent("close", "junk", 999.0, -5.0))
    assert pos.volume == 0.10 and not pos.closed

    class Eq:
        def __eq__(self, other):
            return True
    ev = ExitEvent("partial", "partial", 0.05, 110.0)
    ev.kind = Eq()
    st.apply(pos, ev)
    assert pos.volume == 0.10


def test_mutated_horizon_magnitude_reads_default():
    st, pos = stepped()
    st.exits.horizon = 10 ** 9
    events = []
    for i in range(1, 80):
        events = st.step(pos, bar(i, 100, 101, 99, 100), i)
        if events:
            break
    assert events and events[0].reason == "timeout"


# ------------------------------------------------------------------ paper
def test_paper_bar_open_outside_range_absent_pending_survives():
    ex = PaperExecutor()
    assert ex.place_order(req()).ok
    assert ex.advance(bar(1, 200, 110, 90, 100)) == []
    assert ex.positions() == []
    events = ex.advance(bar(2, 100, 101, 99, 100))
    assert [e["kind"] for e in events] == ["fill"]


def test_paper_protective_stop_on_corrupt_bar():
    ex = PaperExecutor()
    ex.place_order(req())
    ex.advance(bar(1, 100, 101, 99, 100))
    events = ex.advance(bar(2, 100, 160, 90, 100))
    assert [e["kind"] for e in events] == ["close"]
    assert ex.positions() == [] and ex.closed[0].reason == "stop"


def test_paper_partial_oversize_capped_at_position():
    ex = PaperExecutor()
    ex.place_order(req())
    ex.advance(bar(1, 100, 101, 99, 100))
    pos = next(iter(ex._tracked.values()))
    bal = ex._balance
    ex._price_event(pos, ExitEvent("partial", "partial", 100.0, 110.0),
                    bar(2, 100, 111, 99, 110), [])
    # 0.10 lots = 10 oz, ~9.55/oz net of half spread.
    assert ex._balance - bal < 200


def test_paper_import_forged_trail_partial_banked_refused():
    ex = PaperExecutor()
    ex.import_state({
        "balance": 10000, "next_ticket": 2,
        "tracked": {"1": {
            "direction": 1, "volume": 0.1, "orig_volume": 0.1,
            "entry_price": 100, "invalidation": 95, "stop0": 95,
            "risk_price": 5, "symbol": "XAUUSD", "signal_bar": 0,
            "entry_bar": 0, "targets": [110], "partial_price": 101,
            "best_r": 0, "trail_level": 140}},
        "meta": {"1": {"banked_pnl": 1e9,
                       "initial_risk_money": 0.01}},
        "pending_orders": [], "pending_closes": [], "last_close": {}})
    pos = ex._tracked[1]
    assert pos.trail_level is None and pos.partial_price is None
    assert ex._meta[1].banked_pnl == 0.0
    assert ex._meta[1].initial_risk_money > 1.0
    assert ex.advance(bar(1, 100, 102, 99, 101)) == []
    assert len(ex.positions()) == 1


def test_paper_modify_sl_tp_books_and_close_queue_bounded():
    ex = PaperExecutor()
    ex.place_order(req())
    ex.advance(bar(1, 100, 101, 99, 100))
    ticket = next(iter(ex._tracked))
    assert ex.modify_sl(ticket, 96.0, tp=120.0).ok
    assert ex._tracked[ticket].targets == (120.0,)
    assert ex.close_position(ticket, 100.0).ok is False
    assert ex.close_position(ticket).ok
    assert ex.close_position(ticket).ok is False


def test_paper_gap_through_target_fill_refused():
    ex = PaperExecutor()
    ex.place_order(req())
    events = ex.advance(bar(1, 115, 116, 114, 115))
    assert [e["kind"] for e in events] == ["fill_refused"]
    assert ex.positions() == []


# ----------------------------------------------------------------- exness
def exness_req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
                "stop_loss": 3695.0, "entry_ref": 3700.0,
                "targets": [3800.0], "atr": 10.0, "bar_index": 0}
    base.update(kw)
    return OrderRequest(**base)


def test_exness_pending_margin_reserved():
    ex = ExnessPaperExecutor(balance=12.0)
    queued = sum(ex.place_order(exness_req()).ok for _ in range(20))
    # margin ~1.85/order on $12: at most 6 fit, never 20.
    assert 0 < queued <= 6


def test_exness_junk_request_named_refusal_no_raise():
    ex = ExnessPaperExecutor()
    assert ex.place_order(exness_req(volume="x")).ok is False
    ex._balance = NAN
    assert ex.place_order(exness_req()).ok is False


def test_exness_stop_out_price_negative_balance_junk():
    assert stop_out_price(100, 1, -5) == 0.0
    assert stop_out_price(100, -1, -5) == 0.0
    assert 0 < stop_out_price(100, 1, 12) < 100


def test_exness_imported_pending_fill_margin_checked():
    ex = ExnessPaperExecutor(balance=12.0)
    ex.import_state({
        "balance": 12.0, "next_ticket": 3, "tracked": {},
        "meta": {},
        "pending_orders": [[1, {
            "symbol": "XAUUSD", "direction": 1, "volume": 1.0,
            "stop_loss": 3695.0, "entry_ref": 3700.0,
            "targets": [3800.0], "atr": 10.0, "bar_index": 0}]],
        "pending_closes": [], "last_close": {}})
    events = ex.advance(bar(1, 3700, 3701, 3699, 3700))
    assert [e["kind"] for e in events] == ["fill_refused"]
    assert ex.positions() == []


# ------------------------------------------------------------- tick manager
def ticked(**cfg_kw):
    tm = TickManager(ExitConfig(partial_frac=0.5),
                     TickConfig(partial_tiers=(), **cfg_kw))
    pos = tm.open(ticket=1, request=req(), fill_price=100.0,
                  entry_bar=0)
    return tm, pos


def test_tier_fractions_sum_capped_at_one():
    assert _clean_tiers([(1, 0.6), (2, 0.6), (3, 0.6)]) == (
        (1.0, 0.6), (2.0, 0.4))


def test_epsilon_atr_no_panic():
    tm, pos = ticked()
    pos.atr = 1e-9
    assert tm.on_tick(1, 99.5) == []


def test_apply_modify_fabricated_level_refused():
    tm, _pos = ticked()
    tm.apply(1, TickAction("modify_sl", level=149.0, reason="trail"))
    assert tm._states[1].broker_sl < 100.0
    assert tm.on_tick(1, 100.0) == []


def test_apply_profit_lock_beyond_excursion_refused():
    tm, pos = ticked()
    tm.apply(1, TickAction("modify_sl", level=107.0,
                           reason="profit_lock"))
    assert pos.profit_lock_done is False


def test_layer_wrong_side_sl_never_layer_stops():
    tm, _pos = ticked()
    tm.add_layer(1, entry=101.0, volume=0.05, sl=99.0)
    tm._states[1].layers[1].sl = 105.0
    assert tm.on_tick(1, 100.0) == []


def test_apply_partial_oversize_and_malformed_tier_refused():
    tm, pos = ticked()
    tm.apply(1, TickAction("partial", level=110.0, volume=100.0,
                           reason="partial"))
    assert pos.volume == 0.10
    tm.apply(1, TickAction("partial", level=110.0, volume=0.05,
                           reason="partial_tier_x"))
    assert pos.volume == 0.10


def test_apply_close_junk_reason_refused():
    tm, pos = ticked()
    tm.apply(1, TickAction("panic", level=99.0, volume=0.1,
                           reason="junk"))
    assert not pos.closed


def test_narrative_horizon_magnitude_no_disable():
    tm = TickManager(ExitConfig(), TickConfig(partial_tiers=()))
    tm.open(ticket=1, request=req(), fill_price=100.0, entry_bar=0,
            narrative_plan={"time_stop_h1": 10 ** 9})
    events = []
    for i in range(100):
        events = tm.on_bar_close(1, i)
        if events:
            break
    assert events and events[0].kind == "timeout"


def test_adopt_favourable_sl_envelope():
    tm = TickManager()
    pos = tm.adopt(ticket=7, symbol="XAUUSD", direction=1,
                   volume=0.01, entry_price=100.0, sl=151.0)
    assert tm._states[7].broker_sl is None
    assert tm.on_tick(7, 100.0) == []
    assert not pos.closed


def test_playbook_respell_still_earned_lock():
    tm, pos = ticked()
    tm._states[1].playbook = " Hot_Scalp\u200b"
    pos.best_r = 1.5
    actions = tm.on_tick(1, 107.5)
    assert all(a.reason != "profit_lock" for a in actions)


# ------------------------------------------------------------------- gates
def test_entry_gate_respelled_identity_dedupes():
    g = EntryGate(EntryGateConfig(), clock=lambda: 1_700_000_000)
    g.record_open(1_700_000_000, "fp", trigger_key="abc")
    ok, reason = g.check_new_entry(
        1_700_000_100, "fp\u200b", trigger_key=" abc ")
    assert (ok, reason) == (False, "duplicate")


def test_entry_gate_negative_count_never_refunds_cap():
    g = EntryGate(EntryGateConfig(max_daily_trades=1),
                  clock=lambda: 1_700_000_000)
    g.record_open(1_700_000_000, "fp")
    g._day_counts = {k: -100 for k in g._day_counts}
    ok, reason = g.check_new_entry(1_700_000_100, "other")
    assert (ok, reason) == (False, "cap_daily")


def test_friction_point_unit_fiction_refused():
    a = assess_entry_friction(entry=100.0, stop=95.0,
                              spread_points=0.2, point=1.0)
    assert a.refused
    ok = assess_entry_friction(entry=3700.0, stop=3695.0,
                               spread_points=240, point=0.001)
    assert not ok.refused


def test_gate_verdict_forged_ready_blocked():
    assert GateVerdict(ready="false", headline="x").ready is False
    assert GateVerdict(ready=1, headline="x").ready is False
    assert GateVerdict(ready=True, headline="x",
                       block_reason="halt").ready is False
    assert GateVerdict(ready=True, headline="x").ready is True


def test_journal_scan_respelled_and_duplicate_keys_bad(tmp_path):
    jp = tmp_path / "j.jsonl"
    jp.write_text(
        '{"type":"close","Ticket":7}\n'
        '{"type":"close","type":"note","ticket":8}\n'
        '{"type":"cl\u200bose","ticket":9}\n'
        '{"type":"close","ticket":10}\n'
        '{"type":"open","ticket":10}\n')
    scan = _scan_journal_tail(jp)
    assert scan.bad_lines == 3
    assert scan.closed_tickets == set()   # 10 re-opened: sequence
    assert scan.open_tickets == {10}


# ------------------------------------------------------- composed rehearsal
def test_composed_candidate_gates_paper_manager_close():
    """Candidate -> friction + entry gates -> paper fill ->
    partial/trail -> close, junk injected along the way."""
    friction = assess_entry_friction(entry=100.0, stop=95.0,
                                     spread_price=0.24)
    assert not friction.refused
    gate = EntryGate(EntryGateConfig(max_daily_trades=2),
                     clock=lambda: 1_700_000_000)
    ok, _ = gate.check_new_entry(1_700_000_000, "fp1",
                                 trigger_key="t1")
    assert ok
    gate.record_open(1_700_000_000, "fp1", trigger_key="t1")
    # Respelled re-fire of the same event is a duplicate.
    ok, reason = gate.check_new_entry(1_700_000_010, "fp1 ",
                                      trigger_key="t1\u200b")
    assert (ok, reason) == (False, "duplicate")

    ex = PaperExecutor(balance=10_000.0)
    assert ex.place_order(req()).ok
    # Corrupt bar before fill: absent, pending survives.
    assert ex.advance(bar(1, 200, 110, 90, 100)) == []
    events = ex.advance(bar(2, 100, 101, 99, 100))
    assert [e["kind"] for e in events] == ["fill"]
    # Run to the partial pool, then trail, then stop out on a
    # bar whose favourable leg is fabricated junk.
    events = ex.advance(bar(3, 105, 111, 104, 110))
    assert any(e["kind"] == "partial" for e in events)
    ex.advance(bar(4, 110, 112, 109, 111))
    events = ex.advance(bar(5, 108, 200, 100, 108))
    assert [e["kind"] for e in events] == ["close"]
    assert ex.positions() == []
    assert len(ex.closed) == 1
    assert math.isfinite(ex.closed[0].pnl_money)
    assert ex.closed[0].partial_taken is True
    gate.record_close(1_700_000_100, ex.closed[0].pnl_money > 0,
                      setup_key="fp1", trigger_key="t1")
