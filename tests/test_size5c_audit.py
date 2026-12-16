"""Sizing round5 slice C: position management degenerate audit.

Fail-closed contract: corrupt bars/ticks/flags/geometry never
fabricate a trail, partial or close, never leave a position
unmanaged, and never book volume/money the broker did not confirm.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution.candidate_lifecycle import provenance_block
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitEvent, ExitStepper
from goldenswing.execution.setup_lifecycle import (
    STAGE_ARMED,
    STAGE_EVALUATED,
    STAGE_FILLED,
    STAGE_SUBMITTED,
    STAGE_TRIGGER_FIRED,
    SetupLifecycleStore,
    TrackedSetup,
)
from goldenswing.execution.tick_manager import (
    TickAction,
    TickConfig,
    TickManager,
)

NAN = float("nan")
INF = float("inf")


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
         "stop_loss": 95.0, "entry_ref": 100.0, "targets": [110.0],
         "atr": 2.0, "alert_id": "a1", "bar_index": 0}
    d.update(kw)
    return OrderRequest(**d)


def stepper_pos(**kw):
    st = ExitStepper(ExitConfig(partial_frac=0.5))
    return st, st.open(ticket=1, request=req(**kw), fill_price=100.0,
                       entry_bar=0)


def tick_pos(cfg=None, **open_kw):
    tm = TickManager(ExitConfig(partial_frac=0.5),
                     cfg or TickConfig(partial_tiers=()))
    pos = tm.open(ticket=1, request=req(**open_kw.pop("req", {})),
                  fill_price=open_kw.pop("fill", 100.0), entry_bar=0,
                  **open_kw)
    return tm, pos


BAR = {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}


# ---------------------------------------------------------------- manager
def test_manager_open_degenerate_geometry_refused():
    for kw in ({"volume": 0.0001}, {"volume": 1000.0},
               {"stop_loss": 99.9999}, {"stop_loss": 10.0},
               {"atr": NAN}, {"atr": INF}, {"atr": -2.0},
               {"atr": 200.0}):
        _, pos = stepper_pos(**kw)
        assert pos.closed is True and pos.volume == 0.0, kw


def test_manager_open_wrong_side_targets_dropped():
    _, pos = stepper_pos(targets=[90.0, 110.0])
    assert pos.targets == (110.0,)


def test_manager_corrupt_bar_is_absent():
    st, pos = stepper_pos()
    # open/close outside [low, high]: the high is fabricated.
    assert st.step(pos, {"open": 100.0, "high": 130.0, "low": 129.0,
                         "close": 100.0}, 1) == []
    assert pos.best_r == 0.0 and pos.trail_level is None
    assert pos.bars_held == 0 and not pos.partial_done
    # a >50%-of-entry excursion bar is corrupt, not a trail mint
    assert st.step(pos, {"open": 100.0, "high": 200.0, "low": 99.0,
                         "close": 199.0}, 1) == []
    assert pos.best_r == 0.0


def test_manager_junk_flags_and_wrong_side_partial_price():
    st, pos = stepper_pos()
    pos.partial_done = "false"          # truthy junk blocked the bank
    ev = st.step(pos, {"open": 100.0, "high": 111.0, "low": 99.0,
                       "close": 110.0}, 1)
    assert [e.kind for e in ev] == ["partial"]

    st, pos = stepper_pos()
    pos.partial_price = 90.0            # wrong side: crossed at entry
    assert st.step(pos, {**BAR}, 1) == []
    assert not pos.partial_done


def test_manager_fabricated_trail_and_best_r_ignored():
    st, pos = stepper_pos()
    pos.best_r = 1e6
    pos.trail_level = 1000.0
    assert st.step(pos, {**BAR}, 1) == []
    assert pos.trail_level is None or pos.trail_level < 200.0
    assert pos.best_r < 100.0


def test_manager_apply_partial_idempotent_and_guarded():
    st, pos = stepper_pos()
    ev = ExitEvent("partial", "partial", 0.05, 110.0)
    st.apply(pos, ev)
    st.apply(pos, ExitEvent("partial", "partial", 0.05, 110.0))
    assert pos.volume == pytest.approx(0.05)
    assert pos.partial_done is True

    st, pos = stepper_pos()
    pos.no_partial = True
    st.apply(pos, ExitEvent("partial", "partial", 0.05, 110.0))
    assert pos.volume == pytest.approx(0.10)

    st, pos = stepper_pos()
    st.apply(pos, ExitEvent("partial", "partial", 0.05, 90.0))
    assert pos.volume == pytest.approx(0.10)   # wrong-side level


def test_manager_partial_frac_edges():
    for frac, expect in ((0.0, []), (-1.0, []), (NAN, [])):
        ex = ExitConfig(partial_frac=0.5)
        ex.partial_frac = frac
        st = ExitStepper(ex)
        pos = st.open(ticket=1, request=req(), fill_price=100.0,
                      entry_bar=0)
        ev = st.step(pos, {"open": 100.0, "high": 111.0, "low": 99.0,
                           "close": 110.0}, 1)
        assert [e.kind for e in ev] == expect, frac
        assert not pos.partial_done


# ---------------------------------------------------------------- tick mgr
def test_tick_closed_false_string_still_managed():
    tm, pos = tick_pos()
    pos.closed = "false"
    acts = tm.on_tick(1, 90.0)
    assert [a.kind for a in acts] == ["stop_hit"]
    assert acts[0].volume == pytest.approx(0.10)


def test_tick_junk_flags_do_not_block_management():
    tm, pos = tick_pos()
    pos.no_partial = "false"
    pos.profit_lock_done = "false"
    st = tm._states[1]
    st.breakeven_done = "false"
    st.sl_gone = "false"
    kinds = [a.kind for a in tm.on_tick(1, 111.0)]
    assert "partial" in kinds


def test_tick_corrupt_price_is_absent():
    for price in (1e9, 1e-9, NAN, INF, "110", True, 200.0):
        tm, pos = tick_pos()
        assert tm.on_tick(1, price) == [], price
        assert pos.best_r == 0.0


def test_tick_open_oversize_and_wrong_side_broker_sl():
    tm, pos = tick_pos(req={"volume": 1000.0})
    assert tm.tickets() == [] or pos.volume <= 100.0
    assert all(a.volume <= 100.0 for a in tm.on_tick(1, 90.0))

    tm, pos = tick_pos(req={"volume": 0.0001})
    assert pos.risk_price == 0.0            # safety net only
    assert tm.on_tick(1, 111.0) == []

    tm, pos = tick_pos(broker_sl=110.0)     # wrong side at fill
    assert tm.effective_stop(1) < 100.0
    assert tm.on_tick(1, 100.0) == [] or all(
        a.kind != "stop_hit" for a in tm.on_tick(1, 100.0))

    tm, pos = tick_pos(broker_sl=1.0)       # 99% away: corrupt
    assert tm.effective_stop(1) > 50.0


def test_tick_nan_atr_safety_net_only():
    tm, pos = tick_pos(req={"atr": NAN}, broker_sl=94.5)
    assert pos.risk_price == 0.0            # no R basis minted
    assert tm.on_tick(1, 111.0) == []       # no partial/lock/trail
    acts = tm.on_tick(1, 94.0)              # broker stop still nets
    assert [a.kind for a in acts] == ["stop_hit"]


def test_tick_volume_capped_at_orig_and_layers_capped():
    tm, pos = tick_pos()
    pos.volume = 10.0
    acts = tm.on_tick(1, 90.0)
    assert acts[0].volume == pytest.approx(0.10)


def test_tick_wrong_side_partial_and_fabricated_trail():
    tm, pos = tick_pos()
    pos.partial_price = 90.0
    assert all(a.kind != "partial" for a in tm.on_tick(1, 100.0))

    tm, pos = tick_pos()
    pos.trail_level = 1000.0
    assert tm.on_tick(1, 100.0) == [] or all(
        a.kind != "stop_hit" for a in tm.on_tick(1, 100.0))


def test_tick_apply_forged_actions_refused():
    tm, pos = tick_pos()
    tm.apply(1, TickAction("modify_sl", level=96.0,
                           reason="profit_lock"))
    assert not pos.profit_lock_done         # below entry: no profit

    tm, pos = tick_pos()
    pos.no_partial = True
    tm.apply(1, TickAction("partial", level=110.0, volume=0.05,
                           reason="partial"))
    assert pos.volume == pytest.approx(0.10)

    tm, pos = tick_pos()
    tm.apply(1, TickAction("partial", level=90.0, volume=0.05,
                           reason="partial"))
    assert pos.volume == pytest.approx(0.10)

    tm, pos = tick_pos()
    tm.apply(1, TickAction("partial", level=110.0, volume=0.05,
                           reason="junk"))
    assert pos.volume == pytest.approx(0.10)

    tm, pos = tick_pos()
    tm.mark_broker_gone(1)
    tm.apply(1, TickAction("partial", level=110.0, volume=0.05,
                           reason="partial"))
    assert pos.volume == pytest.approx(0.10)


def test_tick_tier_zero_and_breakeven_zero_do_not_fire_at_entry():
    tm, _pos = tick_pos(cfg=TickConfig(partial_tiers=((0.0, 1.0),)))
    assert all(a.kind != "partial" for a in tm.on_tick(1, 100.0))

    tm, _pos = tick_pos(cfg=TickConfig(partial_tiers=(),
                                      breakeven_trigger_r=0.0))
    assert all(a.reason != "breakeven" for a in tm.on_tick(1, 99.0))


def test_manual_profit_lock_only_at_1r():
    tm = TickManager(ExitConfig(), TickConfig(
        partial_tiers=(), profit_lock_trigger_r=0.1))
    pos = tm.adopt(ticket=1, symbol="XAUUSD", direction=1, volume=0.10,
                   entry_price=100.0, sl=95.0, playbook="manual")
    assert pos is not None
    assert all(a.reason != "profit_lock" for a in tm.on_tick(1, 103.0))
    acts = tm.on_tick(1, 105.0)             # +1R: lock may fire
    assert any(a.reason == "profit_lock" for a in acts)


def test_bank_leg_and_external_partial_bounds():
    tm, pos = tick_pos()
    assert tm.bank_leg(1, volume=99.0, price=110.0, entry=100.0,
                       stop=95.0, pnl_money=10.0) is False
    assert pos.banked_legs == []
    assert tm.bank_leg(1, volume=0.05, price=110.0, entry=100.0,
                       stop=95.0, pnl_money=1e308) is True
    assert pos.banked_pnl is None           # unknown, never spent

    tm, pos = tick_pos()
    assert tm.book_external_partial(1, 99.0) is False
    assert pos.volume == pytest.approx(0.10) and not pos.closed


def test_owner_stop_never_widened_and_external_widen_keeps_trail():
    tm, _pos = tick_pos()
    assert tm.set_protection(1, sl=90.0) is False   # widen refused
    assert tm.protection_refusal(1)
    # earn + apply a profit-lock, then an external widen record
    acts = tm.on_tick(1, 111.0)
    lock = [a for a in acts if a.kind == "modify_sl"]
    assert lock
    tm.apply(1, lock[0])
    tight = tm.effective_stop(1)
    assert tight > 100.0
    tm.note_external_stop(1, 90.0)
    assert tm.effective_stop(1) == pytest.approx(tight)


def test_adopt_junk_symbol_refused():
    tm = TickManager()
    with pytest.raises(ValueError):
        tm.adopt(ticket=1, symbol="!!!", direction=1, volume=0.1,
                 entry_price=100.0, sl=95.0)


# ---------------------------------------------------------------- lifecycle
def test_setup_transition_ticket_zero_refused(tmp_path):
    store = SetupLifecycleStore(tmp_path / "s.json")
    su = TrackedSetup(setup_id="s1", parent_setup_id="p", playbook="pb",
                      route="r", direction=1, entry_ref=100.0,
                      invalidation=95.0, targets=[110.0])
    assert store.register(su, ts="t")
    for stage in (STAGE_ARMED, STAGE_TRIGGER_FIRED, STAGE_EVALUATED):
        assert store.transition("s1", stage, ts="t")
    assert store.transition("s1", STAGE_FILLED, ts="t", ticket=0) is None
    assert store.get("s1").stage == STAGE_EVALUATED
    assert store.by_ticket(0) is None


def test_setup_duplicate_active_ticket_on_load_refused(tmp_path):
    path = tmp_path / "s.json"
    rows = []
    for sid in ("a", "b"):
        rows.append(TrackedSetup(
            setup_id=sid, parent_setup_id="p", playbook="pb", route="r",
            direction=1, entry_ref=100.0, invalidation=95.0,
            targets=[110.0], ticket=7, stage=STAGE_SUBMITTED).to_dict())
    path.write_text(json.dumps({"setups": rows}))
    with pytest.raises(ValueError):
        SetupLifecycleStore(path)


def test_provenance_empty_timestamps_ineligible():
    block = provenance_block(
        key="k", formation_ts="", touch_ts=" ", created_ts="",
        evaluated_bar_ts="", evaluation_ts="", source="live_close",
        touch_age_bars=0, validity_window_bars=1, eligible=True,
        eligibility_code=None)
    assert block["execution_eligible"] is False
    assert block["eligibility_code"]


# ---------------------------------------------------------------- runner
class _Journal:
    def __init__(self):
        self.notes, self.closes = [], []

    def log_note(self, *a, **k):
        self.notes.append((a, k))

    def log_close(self, **k):
        self.closes.append(k)


def _live_manager(close_results):
    from goldenswing.execution.runner import _LiveManager

    journal = _Journal()
    outcomes = []

    class MT5:
        magic = 1

        def positions(self):
            return [SimpleNamespace(
                ticket=1, magic=1, symbol="XAUUSD", direction=1,
                volume=0.10, entry_price=100.0, alert_id="a1")]

        def close_position(self, ticket, volume=None):
            return close_results.pop(0)

        def modify_sl(self, ticket, level):
            return SimpleNamespace(ok=True)

        def account_state(self):
            return SimpleNamespace(balance=1000.0)

    runner = SimpleNamespace(
        _alerts={"a1": SimpleNamespace(
            invalidation=95.0, entry_ref=100.0, targets=[110.0], atr=2.0,
            alert_id="a1", bar_index=0)},
        journal=journal,
        spec=SimpleNamespace(
            tick_size=0.01, tick_value=1.0,
            money_for_move=lambda move, vol: move * vol * 100.0),
        guards=SimpleNamespace(
            record_outcome=lambda pnl, bal: outcomes.append(pnl)))
    return _LiveManager(runner, MT5()), journal, outcomes


def test_runner_partial_unknown_fill_not_banked():
    lm, journal, _ = _live_manager([
        SimpleNamespace(ok=True, volume=0.0, price=110.0)])
    lm.on_bar({"index": 1, "open": 100.0, "high": 111.0, "low": 99.0,
               "close": 110.0}, None)
    assert lm.tracked[1].volume == pytest.approx(0.10)
    assert lm._banked.get(1, 0.0) == 0.0
    assert journal.notes


def test_runner_failed_partial_does_not_fall_through_to_timeout():
    lm, journal, outcomes = _live_manager([
        SimpleNamespace(ok=False, volume=0.0, price=0.0,
                        reason_code="x")])
    lm.stepper.exits.horizon = 1
    lm.on_bar({"index": 1, "open": 100.0, "high": 111.0, "low": 99.0,
               "close": 110.0}, None)
    assert 1 in lm.tracked                  # nothing closed/journaled
    assert journal.closes == [] and outcomes == []


def test_runner_junk_bar_and_duplicate_positions():
    lm, _journal, _ = _live_manager([])
    lm.on_bar({"open": 1.0}, None)          # no crash, no management
    assert lm.tracked == {}


# ---------------------------------------------------------------- rehearsal
def test_manual_adopted_tick_managed_partial_close_honest():
    tm = TickManager(ExitConfig(), TickConfig(partial_tiers=()))
    pos = tm.adopt(ticket=42, symbol="XAUUSD", direction=1, volume=0.10,
                   entry_price=4000.0, sl=None, playbook="manual")
    assert pos.no_partial and pos.risk_price == 0.0
    # naked: no fabricated management before protection is placed
    assert tm.on_tick(42, 4100.0) == []
    # adoption SL structure floor: adverse stop books the R basis
    assert tm.set_protection(42, sl=3950.0) is True
    assert pos.risk_price == pytest.approx(50.0)
    # owner stop never widened by the engine
    assert tm.set_protection(42, sl=3900.0) is False
    # below +1R: no profit-lock on a manual trade
    assert all(a.reason != "profit_lock"
               for a in tm.on_tick(42, 4040.0))
    # at/above +1R the lock fires and applies exactly once
    acts = tm.on_tick(42, 4060.0)
    lock = [a for a in acts if a.reason == "profit_lock"]
    assert lock and lock[0].level >= 4000.0
    tm.apply(42, lock[0])
    assert pos.profit_lock_done is True
    # a layer rides the same position (no new slot consumed)
    layer = tm.add_layer(42, entry=4060.0, volume=0.01, sl=4030.0,
                         alert_id="layer1")
    assert layer is not None and tm.tickets() == [42]
    assert pos.volume == pytest.approx(0.11)
    # external partial banks honestly, leg money recorded
    assert tm.book_external_partial(42, 0.01) is True
    assert tm.bank_leg(42, volume=0.01, price=4060.0, entry=4060.0,
                       stop=4030.0, pnl_money=0.0) is True
    assert pos.volume == pytest.approx(0.10)
    # price through the locked stop: close action, apply once
    stop = tm.effective_stop(42)
    acts = tm.on_tick(42, stop - 1.0)
    assert [a.kind for a in acts] == ["stop_hit"]
    assert acts[0].volume == pytest.approx(0.10)
    tm.apply(42, acts[0])
    assert pos.closed is True
    assert tm.on_tick(42, stop - 10.0) == []
