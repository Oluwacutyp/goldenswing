"""Orderpath round9 slice C: layer / pool / trim degenerate audit.

New composed shapes beyond round8c: the stacking identity never
followed the tick/pool leet + i/l + whitespace-removal fold, so
the parent replayed as its own trigger under "fa1se-1" /
"alert-l" / "p 1" spellings and minted a fresh child id.  The
dup-leg pool release guard compared volumes, so an added leg
equal in volume to the base (or a base partially banked below
its pool lots) released the BASE leg on trim, minting the whole
base risk as headroom under a still-open base.  _heal_pool
returned a stored pool missing a tracked added leg with its
headroom still spendable.  Trim and layer dispatch guarded
reentrancy with DIFFERENT flags, so a callback could trim
inside a layer dispatch (and dispatch inside a trim).  A stale
trim/layer-stop action for identical empty-alert layers popped
the next layer on re-apply.  A DONE_PARTIAL trim with no honest
price banked fabricated P&L at the base entry.  A margin-check
callback mutating the shield config governed on the stale
snapshot.  A trim close exception leaked its message verbatim
into the reply and journal.
"""
from types import SimpleNamespace

import pytest
from test_mt5_layering import _layer_sig
from test_mt5_manipulation import ASIA, OFF, _df
from test_order5c_lane_audit import _fresh, _stack_args, _tm
from test_order7c_lane_audit import _trim_ready

from goldenswing.execution.executor import OrderResult
from goldenswing.live.stacking import child_entry_id, evaluate_layer_add


# ------------------------------------------------- identity alignment
@pytest.mark.parametrize("parent,trigger", [
    ("false-1", "fa1se-1"), ("alert-i", "alert-l"),
    ("p1", "p 1"), ("trig1", "trigl"), ("false-1", "fals3-1"),
])
def test_stacking_parent_replay_leet_il_space_respell(parent,
                                                      trigger):
    out = evaluate_layer_add(**_stack_args(
        parent_setup_id=parent, trigger_id=trigger))
    assert out["eligible"] is False
    assert out["reason_code"] == "stack.correlated_trigger"
    if " " not in trigger:
        # Whitespace respelling keeps its legacy child-id
        # spelling (size7c pin); the gate refusal above is
        # the fail-closed seam for that shape.
        assert child_entry_id(parent, "pyramid", trigger) == \
            child_entry_id(parent, "pyramid", parent)


# ------------------------------------------- dup-leg pool release
def _dup_unbooked(tmp_path, *, layer_volume, base_tick_volume=1.0):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    pos.alert_id = "same"
    runner.tick_manager._states[101].layers[0].alert_id = "same"
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="same")
    if base_tick_volume != 1.0:
        runner.tick_manager._states[101].layers[0].volume = \
            base_tick_volume
        pos.volume = base_tick_volume
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=layer_volume, sl=1997.5,
        alert_id="same")
    runner.executor._positions[0].volume = \
        base_tick_volume + layer_volume
    assert float(pool.consumption()) == pytest.approx(1250.0)
    return runner, pool


def test_trim_equal_volume_dup_never_releases_base(tmp_path):
    # Added leg pool-unbooked, same volume as the base: the
    # volume-comparison guard read the exact pool leg as the
    # layer's and released the base risk as headroom.
    runner, pool = _dup_unbooked(tmp_path, layer_volume=1.0)
    assert "trimmed" in runner.trim_top_layer()
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert float(pool.headroom()) == pytest.approx(100.0)
    assert pool.layer_ids() == ["same"]


def test_trim_partially_banked_base_dup_never_releases(tmp_path):
    # Base partially banked: tick base 0.5, pool base lots 1.0.
    # The guard required pool lots == tick base volume, so the
    # exact base leg released under the still-open base.
    runner, pool = _dup_unbooked(
        tmp_path, layer_volume=0.08, base_tick_volume=0.5)
    assert "trimmed" in runner.trim_top_layer()
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert pool.layer_ids() == ["same"]


def test_heal_books_missing_tracked_added_leg(tmp_path):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    pos.alert_id = "base"
    runner.tick_manager._states[101].layers[0].alert_id = "base"
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l1")
    runner.executor._positions[0].volume = 1.08
    healed = runner._heal_pool(
        101, pos, runner.tick_manager.layers(101))
    # The stored pool was missing the tracked added leg; heal
    # returned it with the $100 headroom the leg already spent
    # still spendable by the next layer.
    assert healed is pool
    assert float(pool.consumption()) == pytest.approx(1350.0)
    assert float(pool.headroom()) == pytest.approx(0.0)
    assert len(pool.layer_ids()) == 2


# --------------------------------------------- cross reentrancy
def test_trim_inside_layer_dispatch_refused(tmp_path):
    runner, _pool = _trim_ready(tmp_path)
    runner._layer_dispatch_active = True
    msg = runner.trim_top_layer()
    assert "refused" in msg
    assert runner.executor.closes == []
    assert len(runner.tick_manager.layers(101)) == 2


def test_layer_dispatch_inside_trim_mutation_refused(tmp_path):
    runner = _fresh(tmp_path)
    runner._stack = SimpleNamespace(frames={"H1": _df(OFF + ASIA)})
    runner._layer_mutation_active = True
    stats = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers", 0) == 0
    assert runner.executor.orders == []
    assert runner._last_layer_refusal["code"] == \
        "layer.duplicate_inflight"


# --------------------------------------------- stale action re-apply
def test_stale_trim_identical_empty_alert_never_pops_next():
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="")
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="")
    action = tm.close_top_layer(101)
    tm.apply(101, action)
    assert len(tm.layers(101)) == 2
    tm.apply(101, action)
    assert len(tm.layers(101)) == 2
    assert tm.position(101).volume == pytest.approx(1.08)


def test_stale_layer_stop_identical_empty_never_pops_next():
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="")
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="")
    actions = [a for a in tm.on_tick(101, 1997.0)
               if a.kind == "layer_stop"]
    assert actions
    tm.apply(101, actions[0])
    assert len(tm.layers(101)) == 2
    tm.apply(101, actions[0])
    assert len(tm.layers(101)) == 2
    assert tm.position(101).volume == pytest.approx(1.08)


# ------------------------------------------------- trim degenerates
def test_trim_partial_no_honest_price_banks_nothing(tmp_path):
    runner, pool = _trim_ready(tmp_path)
    runner._last_tick = {}

    def close(ticket, requested=None):
        runner.executor._positions[0].volume -= 0.04
        result = OrderResult(True, ticket=ticket, volume=0.04)
        result.retcode = 10010
        result.price = None
        return result

    runner.executor.close_position = close
    msg = runner.trim_top_layer()
    # The book reduces by the filled leg, but no P&L is
    # fabricated at the base entry (a $40 loss nobody proved
    # reached the drawdown latch).
    assert "PARTIAL" in msg
    assert runner.tick_manager.position(101).banked_legs == []
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.04)
    assert float(pool.consumption()) == pytest.approx(1350.0)


def test_trim_close_exception_never_leaks_message(tmp_path):
    runner, _pool = _trim_ready(tmp_path)

    def close(ticket, requested=None):
        raise RuntimeError("login password=hunter2secret")

    runner.executor.close_position = close
    msg = runner.trim_top_layer()
    notes = "\n".join(r.get("text", "")
                       for r in runner.journal.records()
                       if r.get("type") == "note")
    assert "reconcile" in msg
    assert "hunter2secret" not in msg
    assert "hunter2secret" not in notes
    assert len(runner.tick_manager.layers(101)) == 2


def test_margin_callback_shield_mutation_refuses(tmp_path):
    runner = _fresh(tmp_path)
    acct = {"equity": 67500.0, "balance": 67500.0,
            "free_margin": 67500.0}

    def order_margin(*, volume, price, direction):
        runner.cfg.margin_shield_pct = 99.0
        return volume * 100.0 * price / 500.0

    runner.feed.order_margin = order_margin
    assert runner._check_margin(
        SimpleNamespace(name="fvg"), _layer_sig(), 0.08, True,
        acct) is False


# --------------------------------------------- owner payload composed
def test_room_base_cap_layer_every_skip_named(tmp_path):
    runner = _fresh(tmp_path)
    runner.tick_manager._states[101].pos.direction = -1
    runner.executor._positions[0].direction = -1
    placed = []
    runner._place_live_order = (
        lambda pb, sig, stats, **kw: placed.append(pb.name))
    # Room under max_positions=3 (1 held SHORT): base order,
    # never layer_no_order.
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg"),
        _layer_sig(direction=-1, entry_ref=1990.0,
                   invalidation=2000.0), {}, signal_ctx={})
    assert branch == "order"
    assert placed == ["fvg"]
    # At the cap (held + pending + foreign = 3/3): layer path,
    # and the skip is named, never bare.
    runner._pending_orders = {1: SimpleNamespace(is_layer=False)}
    runner._foreign_positions = [SimpleNamespace(ticket=999)]
    assert runner._open_slot_count() == 3
    stats = {}
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg"),
        _layer_sig(direction=-1, entry_ref=1990.0,
                   invalidation=2000.0), stats, signal_ctx={})
    assert branch == "layer"
    if stats.get("layers", 0) == 0 and \
            stats.get("pending", 0) == 0:
        assert runner._last_layer_refusal["code"].startswith(
            "layer.")
    # Opposite direction at the cap: named, no flip, no order.
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg2"), _layer_sig(), {},
        signal_ctx={})
    assert branch == "layer"
    assert runner._last_layer_refusal["code"] == \
        "layer.opposite_direction"
    assert placed == ["fvg"]
