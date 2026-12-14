"""Exec3 slice B audit: manager / paper / tick_manager hardening.

Probe-confirmed defects: numeric-string coercion in _fin, degenerate
opens booked unmanaged, corrupt tracked state fabricating/crashing
exits, paper fill-through-stop / corrupt bars / widening modify_sl /
wholesale-trusted import_state, tick guard ordering losing the
broker-stop safety net, one-shot burns in apply, duplicate-ticket
overwrites, and overflow geometry.
"""
import math

import pytest

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitStepper, TrackedPosition, _fin
from goldenswing.execution.paper import PaperExecutor
from goldenswing.execution.tick_manager import TickAction, TickManager

NAN = float("nan")
INF = float("inf")


def req(**kw):
    base = {"symbol": "XAUUSDm", "direction": 1, "volume": 0.1,
            "stop_loss": 95.0, "entry_ref": 100.0, "targets": [110.0],
            "atr": 2.0, "alert_id": "a1", "bar_index": 0}
    base.update(kw)
    return OrderRequest(**base)


def bar(idx, o, h, l, c):
    return {"index": idx, "time": None, "open": o, "high": h,
            "low": l, "close": c}


def tracked(**kw):
    base = {"ticket": 5, "symbol": "X", "direction": 1, "volume": 0.1,
            "orig_volume": 0.1, "entry_price": 100.0, "signal_bar": 0,
            "entry_bar": 0, "invalidation": 95.0, "stop0": 95.0,
            "risk_price": 5.0, "partial_price": 105.0, "atr": 2.0}
    base.update(kw)
    return TrackedPosition(**base)


def paper_filled(**kw):
    ex = PaperExecutor(**kw)
    res = ex.place_order(req())
    assert res.ok
    ex.advance(bar(1, 100.0, 101.0, 99.0, 100.5))
    return ex, res.ticket


def tick_open(tm=None, **kw):
    tm = tm or TickManager()
    pos = tm.open(ticket=kw.pop("ticket", 1), request=req(**kw),
                  fill_price=100.0, entry_bar=0, broker_sl=94.5)
    return tm, pos


# ------------------------------------------------------------------ root
@pytest.mark.parametrize("junk", ["95", b"95", True, None, NAN, INF, -INF])
def test_fin_rejects_strings_bool_nonfinite(junk):
    assert _fin(junk) is None
    assert _fin(95) == 95.0
    assert _fin(-2.5) == -2.5


# --------------------------------------------------------------- manager
@pytest.mark.parametrize("kw,fill", [
    ({"stop_loss": "95"}, 100.0),
    ({"stop_loss": None}, 100.0),
    ({"stop_loss": NAN}, 100.0),
    ({}, "100"),
    ({}, NAN),
    ({}, INF),
    ({"volume": "0.1"}, 100.0),
    ({"volume": True}, 100.0),
    ({"direction": True}, 100.0),
    ({"direction": 0}, 100.0),
    # wrong-side stop: fill 85, stop 89.5 -> risk -4.5, unmanaged
    ({"stop_loss": 89.5, "targets": []}, 85.0),
    ({"stop_loss": 100.5, "targets": []}, 100.0),   # at buffered stop
])
def test_stepper_open_degenerate_marked_never_raises(kw, fill):
    pos = ExitStepper().open(ticket=1, request=req(**kw),
                             fill_price=fill, entry_bar=0)
    assert pos.closed is True
    assert pos.volume == 0.0
    assert ExitStepper().step(pos, bar(1, 100, 101, 99, 100), 1) == []


def test_stepper_open_noniterable_targets_and_mutated_config():
    st = ExitStepper()
    pos = st.open(ticket=1, request=req(targets=123), fill_price=100.0,
                  entry_bar=0)
    assert not pos.closed and pos.targets == ()
    st.exits.partial_frac = "0.5"
    pos = st.open(ticket=2, request=req(), fill_price=100.0, entry_bar=0)
    assert not pos.closed and pos.partial_price is None


def test_stepper_step_corrupt_best_r_trail_partial_never_fabricates():
    st = ExitStepper()
    pos = tracked(best_r=INF, trail_level=INF, partial_price=INF)
    events = st.step(pos, bar(1, 100, 106, 99, 105), 1)
    for ev in events:
        assert ev.level is None or math.isfinite(ev.level)
        assert math.isfinite(ev.volume)
    assert pos.trail_level is None or math.isfinite(pos.trail_level)
    assert math.isfinite(pos.best_r)


@pytest.mark.parametrize("field,junk", [
    ("trail_level", "105"), ("partial_price", "105"),
    ("orig_volume", "0.1"), ("volume", "0.1"), ("best_r", "2"),
    ("bars_held", "3"), ("signal_bar", "0"), ("direction", True),
])
def test_stepper_step_corrupt_fields_no_crash_no_mutation_burn(field, junk):
    st = ExitStepper(ExitConfig(horizon=1))
    pos = tracked()
    setattr(pos, field, junk)
    events = st.step(pos, bar(1, 100, 106, 99, 105), 1)
    for ev in events:
        assert isinstance(ev.volume, float) and math.isfinite(ev.volume)
        assert ev.level is None or math.isfinite(ev.level)
    if field == "direction":
        assert events == [] and pos.partial_done is False


def test_stepper_step_mutated_trail_config_str():
    st = ExitStepper()
    st.exits.trail_trigger_r = "1.5"
    st.exits.trail_dist_r = "1.0"
    pos = tracked()
    events = st.step(pos, bar(1, 100, 110, 99, 109), 1)
    assert pos.trail_level is None or math.isfinite(pos.trail_level)
    assert all(ev.level is None or math.isfinite(ev.level)
               for ev in events)


def test_stepper_apply_corrupt_volume_no_crash():
    from goldenswing.execution.manager import ExitEvent
    pos = tracked(volume="0.1")
    ExitStepper.apply(pos, ExitEvent("partial", "partial", 0.05, 105.0))
    ExitStepper.apply(pos, ExitEvent("close", "stop", "x", 95.0))
    assert pos.volume == 0.0


# ----------------------------------------------------------------- paper
def test_paper_fill_through_stop_closes_immediately():
    ex = PaperExecutor()
    res = ex.place_order(req(stop_loss=90.0, targets=[110.0]))
    assert res.ok
    events = ex.advance(bar(1, 85.0, 86.0, 84.0, 85.5))
    assert ex.positions() == []
    assert [e["kind"] for e in events] == ["fill", "close"]
    assert len(ex.closed) == 1 and ex.closed[0].reason == "stop"
    assert math.isfinite(ex.account_state().balance)
    # nothing unmanaged left to step
    assert ex.advance(bar(2, 200.0, 201.0, 199.0, 200.0)) == []


@pytest.mark.parametrize("bad", [
    {"index": 2, "open": NAN, "high": 101, "low": 99, "close": 100},
    {"index": 2, "open": -100, "high": 101, "low": 99, "close": 100},
    {"index": 2, "open": 100, "high": INF, "low": 99, "close": 100},
    {"index": 2, "open": 100, "high": 98, "low": 102, "close": 100},
    {"index": 2, "open": 100, "high": 101, "low": 99},          # no close
    {"index": 2, "open": "100", "high": 101, "low": 99, "close": 100},
    {"index": NAN, "open": 100, "high": 101, "low": 99, "close": 100},
    {"index": "2", "open": 100, "high": 101, "low": 99, "close": 100},
    {"index": True, "open": 100, "high": 101, "low": 99, "close": 100},
    None, "bar", {},
])
def test_paper_corrupt_bar_absent(bad):
    ex = PaperExecutor()
    ex.place_order(req())
    bal = ex.account_state().balance
    assert ex.advance(bad) == []
    assert ex.positions() == []
    assert ex.account_state().balance == bal
    # pending order survives the corrupt bar and fills on a sane one
    events = ex.advance(bar(1, 100.0, 101.0, 99.0, 100.5))
    assert [e["kind"] for e in events] == ["fill"]


def test_paper_modify_sl_never_widens_wrong_side_or_lies():
    ex, ticket = paper_filled()
    stop = ex.positions()[0].sl
    assert ex.modify_sl(ticket, 50.0).ok is False          # widen
    assert ex.positions()[0].sl == stop
    assert ex.modify_sl(ticket, 150.0).ok is False         # wrong side
    assert ex.modify_sl(ticket, 97.0, tp=NAN).ok is False  # junk tp
    assert ex.positions()[0].sl == stop
    assert ex.modify_sl(True, 97.0).ok is False            # ticket True
    assert ex.close_position(True).ok is False
    assert ex.modify_sl(ticket, 97.0).ok is True           # tighten
    assert ex.positions()[0].sl == 97.0


def test_paper_modify_sl_below_trail_refused_not_lie():
    ex, ticket = paper_filled()
    pos = ex._tracked[ticket]
    pos.trail_level = 105.0
    assert ex.positions()[0].sl == 105.0
    assert ex.modify_sl(ticket, 95.0).ok is False
    assert ex.positions()[0].sl == 105.0


def test_paper_constructor_junk_balance_spread():
    ex = PaperExecutor(balance=NAN, spread_cost=NAN)
    assert math.isfinite(ex.account_state().balance)
    ex = PaperExecutor(balance="10000", spread_cost=-10.0)
    assert math.isfinite(ex.account_state().balance)
    ex.place_order(req())
    events = ex.advance(bar(1, 100.0, 101.0, 99.0, 100.5))
    # negative spread must not fabricate an edge: fill >= open (long)
    assert events[0]["price"] >= 100.0
    ex = PaperExecutor(spread_cost=INF)
    ex.place_order(req())
    events = ex.advance(bar(1, 100.0, 101.0, 99.0, 100.5))
    assert math.isfinite(events[0]["price"])


def test_paper_on_fill_raising_does_not_double_fill():
    calls = []

    def boom(pos):
        calls.append(pos.ticket)
        raise RuntimeError("callback died")

    ex = PaperExecutor(on_fill=boom)
    ex.place_order(req())
    with pytest.raises(RuntimeError):
        ex.advance(bar(1, 100.0, 101.0, 99.0, 100.5))
    assert len(ex.positions()) == 1
    ex.on_fill = None
    assert ex.advance(bar(2, 100.0, 101.0, 99.0, 100.5)) == []
    assert len(ex.positions()) == 1 and len(calls) == 1


def test_paper_import_state_sanitizes_wholesale_junk():
    ex, _ticket = paper_filled()
    state = ex.export_state()
    ex2 = PaperExecutor()
    ex2.import_state("junk")
    ex2.import_state(None)
    ex2.import_state(state)
    assert len(ex2.positions()) == 1
    assert math.isfinite(ex2.account_state().equity)


def test_paper_import_state_corrupt_fields_skip_entries_rest_intact():
    ex, ticket = paper_filled()
    state = ex.export_state()
    state["balance"] = "lots"
    state["next_ticket"] = ticket            # collision with live pos
    state["tracked"][str(ticket)]["extra_field"] = 1
    state["tracked"]["99"] = {"direction": 1}          # missing core
    state["tracked"]["98"] = "junk"
    state["meta"] = {}                                  # missing meta
    state["pending_closes"] = [[ticket, -0.05], [ticket, NAN],
                                ["x", 0.05], [777, 0.05]]
    state["pending_orders"] = [[ticket, {"symbol": "X"}], "junk",
                               [50, {"symbol": "XAUUSDm", "direction": 1,
                                     "volume": 0.1, "stop_loss": NAN}]]
    state["last_close"] = {"XAUUSDm": "100", "Y": NAN}
    ex2 = PaperExecutor()
    ex2.import_state(state)
    assert len(ex2.positions()) == 1
    assert math.isfinite(ex2.account_state().balance)
    assert math.isfinite(ex2.account_state().equity)
    # next placed order must not overwrite the live position
    res = ex2.place_order(req())
    assert res.ok and res.ticket != ticket
    events = ex2.advance(bar(2, 100.0, 101.0, 99.0, 100.5))
    assert len(ex2.positions()) == 2
    assert all(math.isfinite(e.get("pnl", 0.0)) for e in events)


def test_paper_import_state_nan_volume_and_junk_pending():
    ex, ticket = paper_filled()
    state = ex.export_state()
    state["tracked"][str(ticket)]["volume"] = NAN
    state["pending_orders"] = [[60, {"symbol": "XAUUSDm", "direction": 1,
                                     "volume": 0.1, "stop_loss": 90.0,
                                     "targets": [110.0]}]]
    ex2 = PaperExecutor()
    ex2.import_state(state)
    assert ex2.positions() == []        # corrupt tracked entry skipped
    events = ex2.advance(bar(2, 100.0, 101.0, 99.0, 100.5))
    assert [e["kind"] for e in events] == ["fill"]
    assert math.isfinite(ex2.account_state().balance)


def test_paper_shift_bar_indices_junk_noop():
    ex, ticket = paper_filled()
    before = ex._tracked[ticket].signal_bar
    for junk in ("5", NAN, INF, True, 1.5):
        ex.shift_bar_indices(junk)
    assert ex._tracked[ticket].signal_bar == before
    ex.shift_bar_indices(-1)
    assert ex._tracked[ticket].signal_bar == before - 1


# ------------------------------------------------------------------ tick
def test_tick_corrupt_excursion_never_fabricates():
    tm, pos = tick_open()
    pos.best_r = INF
    acts = tm.on_tick(1, 101.0)
    assert all(a.level is None or math.isfinite(a.level) for a in acts)
    assert not [a for a in acts if a.kind == "partial"]
    pos.worst_r = INF
    acts = tm.on_tick(1, 99.0)
    assert not [a for a in acts if a.kind == "panic"]
    pos.best_r = NAN
    tm.on_tick(1, 110.0)   # NaN best_r must not disable tiers forever
    assert math.isfinite(pos.best_r) and pos.best_r > 0
    pos.best_r = "2"
    pos.worst_r = "1"
    pos.atr = "2"
    pos.targets = ("110",)
    acts = tm.on_tick(1, 101.0)
    assert all(a.level is None or math.isfinite(a.level) for a in acts)


def test_tick_broker_stop_safety_net_before_geometry_guard():
    tm, pos = tick_open()
    pos.entry_price = NAN
    acts = tm.on_tick(1, 80.0)     # through broker_sl 94.5
    assert [a.kind for a in acts] == ["stop_hit"]
    assert acts[0].level == 94.5
    for junk in (NAN, True, "94.5"):
        tm2, _pos2 = tick_open()
        tm2._states[1].broker_sl = junk
        acts = tm2.on_tick(1, 80.0)   # falls back to structural stop
        assert [a.kind for a in acts] == ["stop_hit"]
        assert math.isfinite(acts[0].level)


@pytest.mark.parametrize("junk", [-1, 0.5, "1", NAN, True])
def test_tick_tiers_done_corrupt_never_fires_wrong_tier(junk):
    tm, pos = tick_open(volume=0.1)
    pos.tiers_done = junk
    acts = tm.on_tick(1, 120.0)
    assert not [a for a in acts if a.kind == "partial"]


def test_tick_set_protection_never_loosens_profit_lock():
    tm, _pos = tick_open()
    tm.apply(1, TickAction("modify_sl", level=105.0, reason="profit_lock"))
    assert tm.note_external_stop(1, None) is True
    assert tm.set_protection(1, sl=96.0) is False
    assert tm.effective_stop(1) == 105.0
    for junk in (None, True, "96", NAN):
        assert tm.set_protection(1, sl=junk) is False
    assert tm.effective_stop(1) == 105.0


def test_tick_set_protection_naked_adoption_still_works():
    tm = TickManager()
    tm.adopt(ticket=1, symbol="X", direction=1, volume=0.1,
             entry_price=100.0, sl=None)
    assert tm.set_protection(1, sl=95.0) is True
    assert tm.effective_stop(1) == 95.0
    assert tm.set_protection(1, sl=90.0) is False


def test_tick_apply_equal_modify_does_not_burn_one_shots():
    tm, pos = tick_open()
    tm.apply(1, TickAction("modify_sl", level=94.5, reason="profit_lock"))
    assert pos.profit_lock_done is False
    tm.apply(1, TickAction("modify_sl", level=94.5, reason="breakeven"))
    assert tm.be_state(1)["done"] is False


def test_tick_apply_validates_before_mutation_and_closed_noop():
    tm, pos = tick_open()
    pos.tiers_done = 0
    tm.apply(1, TickAction("partial", level="105", volume="0.05",
                           reason="partial_tier_1"))
    assert pos.tiers_done == 0 and pos.partial_done is False
    assert pos.volume == 0.1
    tm.apply(1, TickAction("stop_hit", level=94.5, volume=0.1,
                           reason="stop"))
    assert pos.closed is True
    tm.apply(1, TickAction("modify_sl", level=99.0, reason="trail"))
    assert tm.effective_stop(1) == 94.5


def test_tick_planned_stop_overflow_never_placeable():
    from goldenswing.execution.tick_manager import TickManager as TM
    assert TM.planned_stop(req(atr=1e308)) == 0.0
    assert TM.planned_stop(req(stop_loss="95")) == 0.0
    assert TM.planned_stop(req(direction=0)) == 0.0
    ex = ExitConfig()
    ex.stop_buffer_atr = 1e308
    assert TM.planned_stop(req(), exits=ex) == 0.0
    assert TM.planned_stop(req()) == pytest.approx(94.5)


@pytest.mark.parametrize("junk", [INF, NAN, "3", True, 1.5])
def test_tick_adopt_entry_bar_junk_value_error(junk):
    with pytest.raises(ValueError):
        TickManager().adopt(ticket=1, symbol="X", direction=1,
                            volume=0.1, entry_price=100.0, sl=95.0,
                            entry_bar=junk)


def test_tick_duplicate_ticket_refused_no_overwrite():
    tm, pos = tick_open()
    again = tm.open(ticket=1, request=req(stop_loss=50.0),
                    fill_price=200.0, entry_bar=9, broker_sl=49.0)
    assert again is pos
    assert tm.position(1).entry_price == 100.0
    adopted = tm.adopt(ticket=1, symbol="X", direction=-1, volume=9.0,
                       entry_price=200.0, sl=210.0)
    assert adopted is pos
    assert tm.position(1).direction == 1


def test_tick_open_degenerate_fill_volume_still_safety_nets():
    tm = TickManager()
    tm.open(ticket=1, request=req(), fill_price=NAN, entry_bar=0,
                  broker_sl=94.5)
    acts = tm.on_tick(1, 80.0)
    assert [a.kind for a in acts] == ["stop_hit"]
    tm2 = TickManager()
    tm2.open(ticket=1, request=req(volume="0.1"), fill_price=100.0,
             entry_bar=0, broker_sl=94.5)
    assert tm2.position(1) is None or tm2.position(1).closed


def test_tick_layer_volume_overflow_refused():
    tm, pos = tick_open(volume=1e308)
    layer = tm.add_layer(1, entry=101.0, volume=1e308, sl=96.0)
    assert layer is None
    assert math.isfinite(pos.volume)
    assert tm.add_layer(1, entry=101.0, volume=NAN, sl=96.0) is None
    assert tm.add_layer(1, entry=101.0, volume=0.05, sl="96") is None
    acts = tm.on_tick(1, 80.0)
    assert [a.kind for a in acts] == ["stop_hit"]


def test_tick_on_bar_close_corrupt_inputs():
    tm, pos = tick_open()
    pos.signal_bar = NAN
    assert tm.on_bar_close(1, 10, regime_structure=["range"]) == []
    pos.signal_bar = "0"
    pos.bars_held = "3"
    assert tm.on_bar_close(1, 10) == []
    assert isinstance(pos.bars_held, int)


def test_tick_on_bar_close_mutated_exits_str():
    tm, _pos = tick_open()
    tm.exits.horizon = "72"
    tm.exits.trail_trigger_r = "1.5"
    assert tm.on_bar_close(1, 1) == []
    acts = tm.on_tick(1, 110.0)
    assert all(a.level is None or math.isfinite(a.level) for a in acts)


def test_exness_corrupt_bar_absent_and_fill_through_stop():
    from goldenswing.execution.executor import OrderRequest
    from goldenswing.execution.exness_paper import ExnessPaperExecutor
    ex = ExnessPaperExecutor(balance=10_000.0)
    req = OrderRequest(symbol="XAUUSDm", direction=1, volume=0.01,
                       stop_loss=90.0, entry_ref=100.0,
                       take_profit=120.0)
    assert ex.place_order(req).ok
    nan_bar = {"index": 1, "open": NAN, "high": NAN, "low": NAN,
               "close": NAN}
    assert ex.advance(nan_bar) == []
    assert ex.positions() == []          # pending intact, no fill
    gap = {"index": 2, "open": 85.0, "high": 86.0, "low": 84.0,
           "close": 85.0}
    events = ex.advance(gap)             # fill through the stop
    assert [e["kind"] for e in events] == ["fill", "close"]
    assert ex.positions() == []          # never booked naked
    assert len(ex.closed) == 1 and ex.closed[0].reason == "stop"
