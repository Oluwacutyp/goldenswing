"""Order4 slice C audit: outcome classification, adoption/tick
protection, layer booking, slot counting, lifecycle identity."""
from types import SimpleNamespace

import pytest

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution import candidate_lifecycle as cand
from goldenswing.execution import setup_lifecycle as slc
from goldenswing.execution.executor import OrderRequest, OrderResult, Position
from goldenswing.execution.manager import ExitStepper
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    MT5RunnerConfig,
    PendingOrderState,
)
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.tick_manager import TickAction, TickManager

NAN = float("nan")


class _Exec:
    def __init__(self):
        self.orders = []
        self._positions = []
        self.modifies = []
        self.closes = []
        self.close_ok = True

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        return OrderResult(True, ticket=ticket, message="ok")

    def close_position(self, ticket, volume=None):
        self.closes.append((ticket, volume))
        return OrderResult(self.close_ok, ticket=ticket,
                           message="ok" if self.close_ok else "rejected")


def _runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    feed = SimpleNamespace(
        account_state=lambda: {"equity": 1000.0, "balance": 1000.0,
                               "free_margin": 1000.0},
        order_margin=lambda *, volume, price, direction: 1.0)
    runner = MT5Runner(cfg, feed=feed, executor=_Exec())
    runner._last_tick = {"mid": 100.0, "bid": 99.9, "ask": 100.1,
                         "spread": 0.2}
    runner.notes = []
    runner.journal.log_note = runner.notes.append
    runner._send_alert = lambda *a, **k: None
    runner.calls = []
    runner._place_live_order = (
        lambda pb, sig, stats, **kw: runner.calls.append(
            ("order", pb.name)))
    return runner


def _hold(runner, ticket=101, direction=1, entry=100.0, vol=0.02):
    req = OrderRequest(symbol=runner.cfg.symbol, direction=direction,
                       volume=vol, stop_loss=entry - direction * 5.0,
                       entry_ref=entry,
                       targets=[entry + direction * 10], atr=2.0,
                       bar_index=5, alert_id="base-alert")
    runner.tick_manager.open(ticket=ticket, request=req,
                             fill_price=entry, entry_bar=6,
                             broker_sl=req.stop_loss)
    runner.executor._positions.append(Position(
        ticket=ticket, symbol=runner.cfg.symbol, direction=direction,
        volume=vol, entry_price=entry, sl=req.stop_loss, tp=0.0,
        magic=0, alert_id="base-alert"))
    return runner.tick_manager.position(ticket)


def _sig(direction=1, **kw):
    base = {"direction": direction, "score": 80.0, "entry_ref": 100.0,
                "invalidation": 95.0, "targets": [110.0], "atr": 2.0, "index": 100,
                "timestamp": "2026-01-05 00:00:00"}
    base.update(kw)
    return SimpleNamespace(**base)


# (1) outcome classification -------------------------------------------
def test_order_outcome_layer_fill_is_filled(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    stats = {}
    pre = r._order_snapshot(stats)
    stats["layer_fills"] = 1
    assert r._order_outcome(stats, pre, holding=True) == (
        "layer_filled", None)


def test_order_outcome_pending_ticket_swap_not_net_fooled(tmp_path):
    r = _runner(tmp_path)
    r._pending_orders = {1: SimpleNamespace(is_layer=False)}
    stats = {}
    pre = r._order_snapshot(stats)
    # old pending left, new one placed: net count unchanged
    r._pending_orders = {2: SimpleNamespace(is_layer=False)}
    assert r._order_outcome(stats, pre, holding=False) == (
        "placed_pending", None)
    r._pending_orders = {3: SimpleNamespace(is_layer=True)}
    assert r._order_outcome(stats, pre, holding=True) == (
        "layer_pending", None)


def test_inline_classifiers_use_shared_outcome():
    import pathlib
    src = pathlib.Path(
        "goldenswing/execution/mt5_runner.py").read_text()
    assert "len(self._pending_orders) > _pre_order[1]" not in src
    assert "len(self._pending_orders) > _pend_before" not in src
    assert '_taken = _ores in ("filled", "placed_pending", ' \
           '"layer_filled")' in src


# (2) adoption protection ----------------------------------------------
def _protect_pos(**kw):
    base = {"ticket": 7, "symbol": "XAUUSD", "direction": 1,
                "entry_price": 100.0, "sl": None, "tp": None, "magic": 0,
                "volume": 0.01, "alert_id": ""}
    base.update(kw)
    return SimpleNamespace(**base)


def test_wrong_side_tp_does_not_block_sl(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 2.0
    pos = _protect_pos(tp=90.0)  # long TP below entry
    assert r._protect_broker_position(pos, 100.0, "test") is True
    assert len(r.executor.modifies) == 1
    _t, sl, tp = r.executor.modifies[0]
    assert sl < 100.0 and tp > 100.0


def test_wrong_side_sl_never_sent(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 2.0
    pos = _protect_pos(sl=110.0)  # long SL above live price
    assert r._protect_broker_position(pos, 100.0, "test") is True
    _t, sl, tp = r.executor.modifies[0]
    assert sl < 100.0 and tp > 100.0
    assert any("wrong-side" in n for n in r.notes)


def test_protect_refusal_journaled_named(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 1e9  # geometry impossible
    pos = _protect_pos()
    assert r._protect_broker_position(pos, 100.0, "test") is False
    assert r.executor.modifies == []
    assert any("REFUSED" in n for n in r.notes)


def test_set_protection_refusal_journaled_by_runner(tmp_path):
    r = _runner(tmp_path)
    r.tick_manager.adopt(ticket=7, symbol=r.cfg.symbol, direction=1,
                         volume=0.01, entry_price=100.0, sl=105.0)
    r._adoption_atr = lambda symbol: 2.0
    pos = _protect_pos(sl=95.0)  # stale snapshot, would widen 105
    assert r._protect_broker_position(pos, 100.0, "test") is True
    assert any("set_protection REFUSED" in n for n in r.notes)
    assert r.tick_manager.effective_stop(7) == 105.0


# (3)+(4)+(11) tick manager --------------------------------------------
def _tm_open(vol=0.04):
    tm = TickManager()
    req = OrderRequest(symbol="X", direction=1, volume=vol,
                       stop_loss=95.0, entry_ref=100.0,
                       targets=[110.0], atr=2.0, bar_index=1,
                       alert_id="base")
    tm.open(ticket=1, request=req, fill_price=100.0, entry_bar=1,
            broker_sl=95.0)
    return tm


def test_set_protection_never_widens_vs_trail_and_keeps_layers():
    tm = _tm_open()
    tm.add_layer(1, entry=102.0, volume=0.02, sl=98.0,
                 alert_id="layer-1")
    tm.apply(1, TickAction("modify_sl", level=105.0,
                           reason="profit_lock"))
    # broker record externally loosened; trail still governs
    tm.note_external_stop(1, 96.0)
    assert tm.set_protection(1, sl=100.0) is False
    assert "widen" in tm.protection_refusal(1)
    assert tm.set_protection(1, sl=106.0) is True
    layers = tm.layers(1)
    assert layers[0].sl == 106.0
    assert layers[1].sl == 98.0  # added layer stop untouched


def test_set_protection_wrong_side_tp_named_not_silent():
    tm = TickManager()
    tm.adopt(ticket=1, symbol="X", direction=1, volume=0.1,
             entry_price=100.0, sl=None)
    assert tm.set_protection(1, sl=95.0, tp=90.0) is True
    assert tm.effective_stop(1) == 95.0
    assert tm.position(1).targets == ()
    assert "tp" in tm.protection_refusal(1)


def test_layer_volume_reduced_by_partials_and_dedupe():
    tm = _tm_open(vol=0.04)
    layer = tm.add_layer(1, entry=102.0, volume=0.02, sl=98.0,
                         alert_id="layer-1")
    assert layer is not None
    again = tm.add_layer(1, entry=102.0, volume=0.02, sl=98.0,
                         alert_id="layer-1")
    # Order6c premise correction: dedupe returns an equal
    # COPY, never the live book object (mutating the returned
    # layer rewrote the booked volume/stop).
    assert again == layer
    assert again is not layer
    assert tm.position(1).volume == pytest.approx(0.06)
    assert len(tm.layers(1)) == 2
    tm.apply(1, TickAction("partial", level=110.0, volume=0.03,
                           reason="partial_tier_1"))
    assert tm.position(1).volume == pytest.approx(0.03)
    assert sum(ly.volume for ly in tm.layers(1)) == pytest.approx(0.03)
    # external partial also reduces layer book
    assert tm.book_external_partial(1, 0.01) is True
    assert sum(ly.volume for ly in tm.layers(1)) == pytest.approx(0.02)


def test_apply_idempotent_partial_and_trim():
    tm = _tm_open(vol=0.04)
    tm.add_layer(1, entry=102.0, volume=0.02, sl=98.0,
                 alert_id="layer-1")
    act = TickAction("partial", level=110.0, volume=0.01,
                     reason="partial_tier_1")
    tm.apply(1, act)
    vol = tm.position(1).volume
    tm.apply(1, act)  # same tier again: no-op
    assert tm.position(1).volume == vol
    assert tm.position(1).tiers_done == 1
    trim = tm.close_top_layer(1)
    tm.apply(1, trim)
    vol = tm.position(1).volume
    tm.apply(1, trim)  # stale trim: no second pop
    assert tm.position(1).volume == vol


def test_tick_open_duplicate_named_remove_bool_layers_copy():
    tm = _tm_open()
    req = OrderRequest(symbol="X", direction=1, volume=0.01,
                       stop_loss=95.0, entry_ref=100.0, bar_index=1)
    pos = tm.open(ticket=1, request=req, fill_price=100.0, entry_bar=1)
    assert pos is tm.position(1)
    assert tm.last_duplicate_open["ticket"] == 1
    assert "duplicate" in tm.last_duplicate_open["reason"]
    layers = tm.layers(1)
    layers[0].sl = 1.0
    assert tm.layers(1)[0].sl == 95.0
    tm.remove(True)
    assert tm.tickets() == [1]
    tm.remove(1)
    assert tm.tickets() == []


# (5) pending-fill booking ---------------------------------------------
def _pending(**kw):
    base = {"ticket": 55, "kind": "limit", "direction": 1, "level": 100.0,
                "volume": 0.02, "sl": 95.0, "tp": 110.0, "alert_id": "pend-1",
                "playbook": "pb", "zone": None, "invalidation": 95.0,
                "placed_bar": 1, "expiry_bar": 9}
    base.update(kw)
    return PendingOrderState(**base)


def test_pending_partial_layer_add_failure_tracked(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    r._current_h1_bar = lambda: 10
    state = _pending(is_layer=True, sl=110.0)  # wrong-side layer SL
    r._pending_orders = {55: state}
    pos = SimpleNamespace(ticket=101, volume=0.03, entry_price=100.0)
    stats = {}
    r._record_pending_fill(state, pos, stats)
    assert state.volume == 0.02  # not consumed
    assert 55 in r._pending_orders
    assert "pending_partial" not in stats
    assert any("add_layer FAILED" in n for n in r.notes)


@pytest.mark.parametrize("vol", [NAN, -0.01, 0.05])
def test_pending_filled_vol_unknown_refused(tmp_path, vol):
    r = _runner(tmp_path)
    r._current_h1_bar = lambda: 10
    state = _pending()
    r._pending_orders = {55: state}
    pos = SimpleNamespace(ticket=201, volume=vol, entry_price=100.0)
    stats = {}
    r._record_pending_fill(state, pos, stats)
    assert 55 in r._pending_orders
    assert r.tick_manager.tickets() == []
    assert stats.get("pending_fill_unknown") == 1
    assert any("UNKNOWN" in n for n in r.notes)


def test_record_layer_fill_failure_journaled_tracked(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    stats = {}
    r._record_layer_fill("pb", _sig(), fill=100.0, lots=0.01,
                         stop0=110.0, stats=stats)  # wrong-side SL
    assert "layer_fills" not in stats
    assert any("layer fill FAILED" in n for n in r.notes)
    assert len(r._unbooked_layer_fills) == 1
    # duplicate fill of the same layer alert books once
    r._record_layer_fill("pb", _sig(), fill=101.0, lots=0.01,
                         stop0=98.0, stats=stats)
    r._record_layer_fill("pb", _sig(), fill=101.0, lots=0.01,
                         stop0=98.0, stats=stats)
    assert stats["layer_fills"] == 1
    assert len(r.tick_manager.layers(101)) == 2
    assert any("duplicate" in n for n in r.notes)


# (6) execution eligibility --------------------------------------------
@pytest.mark.parametrize("junk", [False, None, 0, 1, "false", "true"])
def test_execution_eligible_only_exact_true(tmp_path, junk):
    r = _runner(tmp_path)
    blocked = []
    r._record_blocked = lambda msg, name: blocked.append(msg)
    sig = _sig(execution_eligible=junk,
               ineligible_reason_code="path.warmup_ineligible")
    r._place_live_order_inner(SimpleNamespace(name="pb"), sig, {})
    assert blocked and "execution-ineligible" in blocked[0]


def test_provenance_bool_coercion_gone():
    import pathlib
    src = pathlib.Path(
        "goldenswing/execution/mt5_runner.py").read_text()
    assert 'bool((provenance or {}).get(' not in src
    assert 'bool(\n                        prov.get(' not in src


# (7) _try_layer NaN mid ------------------------------------------------
def test_try_layer_nan_mid_profit_gate_refuses(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    r._pending_orders = {1: SimpleNamespace(is_layer=False),
                         2: SimpleNamespace(is_layer=False)}
    r._layer_broker_state = lambda ticket, pos: ({}, None)
    r._last_tick = {"mid": NAN}
    r._try_layer(SimpleNamespace(name="pb"), _sig(), {},
                 verdict={"entry": NAN})
    assert r.calls == []
    assert r._last_layer_refusal["code"] in (
        "layer.profit_gate", "layer.no_price")


# (8) slot counting ------------------------------------------------------
def test_slot_counting_exact_bool_and_max_sanitized(tmp_path):
    r = _runner(tmp_path)
    r._pending_orders = {
        1: SimpleNamespace(is_layer=True),
        2: SimpleNamespace(is_layer="false"),
        3: SimpleNamespace(is_layer=1),
        4: SimpleNamespace(is_layer=False)}
    # Exact True only is a layer; "false"/1/False count slots.
    # The one true layer is an ORPHAN (no parent held), so it
    # counts a slot too (Size8c) — 4, never a free ride.
    assert r._open_slot_count() == 4
    # With a parent held, that layer rides free: held 1 +
    # the 3 non-layer pendings = still 4.
    _hold(r)
    assert r._open_slot_count() == 4
    r.tick_manager.remove(101)  # parent gone: back to orphan
    assert r._open_slot_count() == 4
    for junk in ("3", NAN, 0, True):
        r.guards.cfg.max_positions = junk
        r._pending_orders = {}
        assert r._order_room() is True, junk
    # 99 clamps to the owner's 3: full slots = no room
    r.guards.cfg.max_positions = 99
    r._pending_orders = {i: SimpleNamespace(is_layer=False)
                         for i in (1, 2, 3)}
    assert r._order_room() is False


def test_at_cap_zero_tracked_not_base(tmp_path):
    r = _runner(tmp_path)
    r._pending_orders = {i: SimpleNamespace(is_layer=False)
                         for i in (1, 2, 3)}
    stats = {}
    pre = r._order_snapshot(stats)
    branch = r._dispatch_order_or_layer(
        SimpleNamespace(name="pb"), _sig(), stats, signal_ctx={})
    assert branch == "layer"
    assert r.calls == []
    assert r._order_outcome(stats, pre, holding=True) == (
        "layer_no_order", "layer.max_positions")


# (9) setup lifecycle ----------------------------------------------------
def _setup(**kw):
    base = {"setup_id": "s1", "parent_setup_id": "s1", "playbook": "pb",
                "route": "pb", "direction": 1}
    base.update(kw)
    return slc.TrackedSetup(**base)


def test_setup_transition_ordering_and_active_stages(tmp_path):
    assert slc.STAGE_TRIGGER_FIRED in slc.ACTIVE_STAGES
    assert slc.STAGE_EVALUATED in slc.ACTIVE_STAGES
    store = slc.SetupLifecycleStore(tmp_path / "s.json")
    assert store.register(_setup(), ts="t0") is True
    # cannot skip armed/trigger/evaluated straight to filled
    assert store.transition("s1", slc.STAGE_FILLED, ts="t1") is None
    assert store.transition("s1", slc.STAGE_SUBMITTED, ts="t1") is None
    assert store.get("s1").stage == slc.STAGE_DETECTED
    for stage in (slc.STAGE_ARMED, slc.STAGE_TRIGGER_FIRED,
                  slc.STAGE_EVALUATED, slc.STAGE_ARMED,  # re-arm legit
                  slc.STAGE_TRIGGER_FIRED, slc.STAGE_EVALUATED,
                  slc.STAGE_SUBMITTED, slc.STAGE_ARMED,  # cancel re-arm
                  slc.STAGE_TRIGGER_FIRED, slc.STAGE_EVALUATED,
                  slc.STAGE_FILLED):
        # exec5: filled requires a ticket/alert identity
        assert store.transition(
            "s1", stage, ts="t",
            ticket=555 if stage in (slc.STAGE_SUBMITTED,
                                    slc.STAGE_FILLED) else None
        ) is not None, stage
    assert store.transition("s1", slc.STAGE_ARMED, ts="t") is None


def test_setup_register_copy_no_aliasing(tmp_path):
    store = slc.SetupLifecycleStore(tmp_path / "s.json")
    setup = _setup(targets=[110.0], live_context={"a": [1]})
    assert store.register(setup, ts="t0") is True
    setup.targets.append(999.0)
    setup.live_context["a"].append(2)
    setup.stage = slc.STAGE_FILLED
    stored = store.get("s1")
    assert stored.targets == [110.0]
    assert stored.live_context == {"a": [1]}
    assert stored.stage == slc.STAGE_DETECTED


@pytest.mark.parametrize("kw", [
    {"targets": [NAN]}, {"targets": ["110"]},
    {"entry_zone": [110.0, 100.0]}, {"entry_zone": [100.0]},
    {"factors": [1]}, {"kind": 3}, {"atr": -1.0},
    {"conviction_prior": 2.0}, {"conviction_log_odds": NAN},
    {"conviction_bars_judged": -1}, {"sweep_index": -1},
    {"thesis_version": True}, {"alert_id": ""},
    {"trigger_tf": "H 1", "trigger_kind": "x"},
])
def test_tracked_setup_validation(kw):
    with pytest.raises((ValueError, TypeError)):
        _setup(**kw)


# (10) candidate identity / provenance -----------------------------------
def test_instance_key_no_rounding_or_colon_collisions():
    a = cand.instance_key("pb", pattern_ts="t", direction=1,
                          level=2000.001)
    b = cand.instance_key("pb", pattern_ts="t", direction=1,
                          level=2000.004)
    assert a != b
    c = cand.instance_key("a:b", pattern_ts="c", direction=1,
                          level=2000.0)
    d = cand.instance_key("a", pattern_ts="b:c", direction=1,
                          level=2000.0)
    assert c != d
    # same instance, same key (int/float level agree)
    assert cand.instance_key("pb", pattern_ts="t", direction=1,
                             level=2000) == cand.instance_key(
        "pb", pattern_ts="t", direction=1, level=2000.0)


def test_provenance_stamp_consistent():
    kw = {"key": "k", "formation_ts": "f", "touch_ts": "t", "created_ts": "c",
              "evaluated_bar_ts": "b", "evaluation_ts": "e",
              "touch_age_bars": 0, "validity_window_bars": 1}
    # warmup source can never stamp eligible
    p = cand.provenance_block(source="warmup_scan", eligible=True,
                              eligibility_code=None, **kw)
    assert p["execution_eligible"] is False
    assert p["eligibility_code"] == cand.CODE_WARMUP_INELIGIBLE
    # ineligible always carries a code
    p = cand.provenance_block(source="live_close", eligible=False,
                              eligibility_code=None, **kw)
    assert p["execution_eligible"] is False
    assert p["eligibility_code"] is not None
    # junk eligible never upgrades; stale age never eligible
    p = cand.provenance_block(source="live_close", eligible="true",
                              eligibility_code=None, **kw)
    assert p["execution_eligible"] is False
    p = cand.provenance_block(
        source="live_close", eligible=True, eligibility_code=None,
        **{**kw, "touch_age_bars": 5})
    assert p["execution_eligible"] is False
    assert p["eligibility_code"] == cand.CODE_STALE_CANDIDATE
    # legit live stamp unchanged
    p = cand.provenance_block(source="live_close", eligible=True,
                              eligibility_code=None, **kw)
    assert p["execution_eligible"] is True
    assert p["eligibility_code"] is None


# (11) manager close volume ----------------------------------------------
def test_manager_timeout_volume_reduced_after_partial_same_bar():
    ex = ExitConfig(partial_frac=0.5, partial_min_r=1.0, horizon=1,
                    trail_trigger_r=99.0)
    stepper = ExitStepper(ex)
    req = OrderRequest(symbol="X", direction=1, volume=0.04,
                       stop_loss=95.0, entry_ref=100.0,
                       targets=[110.0], atr=0.0, bar_index=0)
    pos = stepper.open(ticket=1, request=req, fill_price=100.0,
                       entry_bar=0)
    bar = {"open": 100.0, "high": 111.0, "low": 99.0, "close": 110.0}
    events = stepper.step(pos, bar, bar_index=1)
    kinds = [(e.kind, e.volume) for e in events]
    assert kinds[0] == ("partial", pytest.approx(0.02))
    assert kinds[1][0] == "close"
    assert kinds[1][1] == pytest.approx(0.02)  # remainder, not 0.04


# (12) silent close failure + guarded modify ------------------------------
def test_runner_partial_full_close_failure_journaled(tmp_path):
    r = _runner(tmp_path)
    pos = _hold(r, vol=0.01)
    r.executor.close_ok = False
    assert r._runner_partial(101, pos, 0.5, "drift", {}, 100.0) is False
    assert any("FAILED" in n for n in r.notes)


@pytest.mark.parametrize("ticket,level", [
    (True, 96.0), (0, 96.0), ("7", 96.0), (7, NAN),
    (7, float("inf")), (7, "96"), (7, -5.0), (7, None)])
def test_guarded_modify_sl_validates(tmp_path, ticket, level):
    r = _runner(tmp_path)
    res = r._guarded_modify_sl(ticket, level)
    assert res.ok is False
    assert r.executor.modifies == []
    assert any("REFUSED" in n for n in r.notes)


def test_guarded_modify_sl_legit_still_passes(tmp_path):
    r = _runner(tmp_path)
    _hold(r)
    res = r._guarded_modify_sl(101, 96.0)
    assert res.ok is True
    assert r.executor.modifies == [(101, 96.0, None)]
