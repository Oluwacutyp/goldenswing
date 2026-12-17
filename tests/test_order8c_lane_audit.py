"""Orderpath round8 slice C: layer / pool / trim degenerate audit.

New composed shapes beyond round7c: size8c widened the tick
layer_identity (any separator run, leading zeros, unicode
digits, integral ".00") but the RiskPool key and the stacking
identity never followed — one trigger booked a second pool leg
and the parent replayed as its own trigger under a separator
respelling.  A duplicate-alert layer booked as ``same#dup2``
released the BASE pool leg on trim/layer-stop (the release
matcher looked for a literal "#dup" inside the folded identity,
which spells it "-dup"), minting the base risk as headroom
under a still-open base.  An off-grid DONE_PARTIAL trim banked
P&L while the layer book never reduced, so the retry refused
on broker/track divergence forever.  A pool release raising
after the broker trim close propagated, and the retry closed
the NEXT layer.  An opposite-direction remainder/partial fill
booked as an added long layer.  A stale trim action re-applied
popped the next identical-geometry layer.
"""
from types import SimpleNamespace

import pytest
from test_mt5_layering import _layer_sig
from test_order5c_lane_audit import _fresh, _stack_args, _tm
from test_order7c_lane_audit import _trim_ready

from goldenswing.execution.executor import OrderResult
from goldenswing.execution.mt5_runner import PendingOrderState
from goldenswing.execution.risk import gold_spec
from goldenswing.live.sizing import RiskPool
from goldenswing.live.stacking import child_entry_id, evaluate_layer_add


# ------------------------------------------------- identity alignment
@pytest.mark.parametrize("respelled", [
    "t/1", "t:1", "t+1", "t--1", "-t-1-", "t-01", "t-1.00",
    "t-\u0661", "t.01", "t|1", "t=1",
])
def test_pool_separator_respell_is_one_identity(respelled):
    pool = RiskPool(10000)
    assert pool.authorize("t-1", 0.01, 2000.0, 1987.5, 1,
                          gold_spec())
    # layer_identity folds every one of these into "t-1"; the
    # pool booked a SECOND leg and the honest key could never
    # release the respelled one.
    assert pool.authorize(respelled, 0.01, 2000.0, 1987.5, 1,
                          gold_spec()) is False
    assert pool.book_filled(respelled, 0.01, 2000.0, 1987.5, 1,
                            gold_spec()) is False
    assert float(pool.consumption()) == pytest.approx(12.5)
    assert float(pool.remove(respelled)) == pytest.approx(12.5)
    assert pool.layer_ids() == []


@pytest.mark.parametrize("trigger", ["p/1", "p:1", "p-01", "p.01"])
def test_stacking_parent_replay_separator_respell(trigger):
    out = evaluate_layer_add(**_stack_args(
        parent_setup_id="p-1", trigger_id=trigger))
    assert out["eligible"] is False
    assert out["reason_code"] == "stack.correlated_trigger"
    assert child_entry_id("p-1", "pyramid", trigger) == \
        child_entry_id("p-1", "pyramid", "p-1")


def test_pool_missing_key_value_error_not_keyerror():
    pool = RiskPool(10000)
    assert pool.authorize("base", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    for call in (lambda: pool.move_stop("nope", 2000.0),
                 lambda: pool.book_external_stop("nope", 2000.0),
                 lambda: pool.resize_stop_distance("nope")):
        with pytest.raises(ValueError):
            call()
    # Double-release releases nothing the second time and the
    # pool never goes negative / over-releases.
    assert float(pool.remove("base")) == pytest.approx(1250.0)
    assert float(pool.remove("base")) == 0.0
    assert float(pool.consumption()) == 0.0
    assert float(pool.headroom()) == pytest.approx(10000.0)


def test_pool_opposite_direction_leg_refused():
    pool = RiskPool(10000)
    assert pool.authorize("base", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    # A short leg inside a long position's pool is a netting
    # trap, never a layer: it booked and consumed headroom
    # against a position it actually reduces.
    assert pool.authorize("hedge", 1.0, 2000.0, 2012.5, -1,
                          gold_spec()) is False
    assert pool.book_filled("hedge", 1.0, 2000.0, 2012.5, -1,
                            gold_spec()) is False
    assert float(pool.consumption()) == pytest.approx(1250.0)


# ------------------------------------------- dup-leg pool release
def _dup_ready(tmp_path, alert="same"):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    pos.alert_id = alert
    runner.tick_manager._states[101].layers[0].alert_id = alert
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id=alert)
    runner.executor._positions[0].volume = 1.08
    pool = runner._heal_pool(
        101, pos, runner.tick_manager.layers(101))
    assert pool is not None
    assert float(pool.consumption()) == pytest.approx(1350.0)
    return runner, pool


@pytest.mark.parametrize("alert", ["same", ""])
def test_trim_dup_booked_layer_releases_layer_not_base(
        tmp_path, alert):
    runner, pool = _dup_ready(tmp_path, alert)
    assert "trimmed" in runner.trim_top_layer()
    # The dup layer leg ($100) releases; the base leg ($1250)
    # stays booked under the still-open base.  Releasing the
    # base minted $1250 of headroom for the next layer.
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert float(pool.headroom()) == pytest.approx(100.0)
    assert len(pool.layer_ids()) == 1


def test_layer_stop_dup_booked_releases_layer_not_base(tmp_path):
    runner, pool = _dup_ready(tmp_path)
    # Tighten the layer stop above the base stop so the tick
    # layer-stops only the added leg.
    runner.tick_manager._states[101].layers[1].sl = 2002.5
    stats = {"tick_actions": 0}
    runner._manage_tick(2002.0, stats)
    assert len(runner.tick_manager.layers(101)) == 1
    assert float(pool.consumption()) == pytest.approx(1250.0)


def test_trim_two_dup_layers_release_in_order(tmp_path):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    pos.alert_id = "same"
    runner.tick_manager._states[101].layers[0].alert_id = "same"
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="same")
    # Second added leg under a distinct alert, booked into the
    # pool as another dup of the base identity by heal shape:
    # book it directly as the heal would.
    runner.tick_manager._states[101].layers.append(
        runner.tick_manager.layers(101)[1].__class__(
            entry=2015.0, volume=0.04, sl=2002.5,
            alert_id="same"))
    runner.tick_manager.position(101).volume = 1.12
    runner.tick_manager.position(101).orig_volume = 1.12
    runner.executor._positions[0].volume = 1.12
    pool = runner._heal_pool(
        101, pos, runner.tick_manager.layers(101))
    assert pool is not None
    before = float(pool.consumption())
    assert "trimmed" in runner.trim_top_layer()
    # Top leg 0.04 @ 2015 stop 2002.5 = $50 released, no more.
    assert float(pool.consumption()) == pytest.approx(before - 50.0)
    assert "trimmed" in runner.trim_top_layer()
    assert float(pool.consumption()) == pytest.approx(1250.0)


# ------------------------------------------------- trim degenerates
def test_trim_offgrid_done_partial_books_nothing(tmp_path):
    runner, pool = _trim_ready(tmp_path)

    def close(ticket, requested=None):
        runner.executor._positions[0].volume -= 0.005
        result = OrderResult(True, ticket=ticket, volume=0.005)
        result.retcode = 10010
        result.price = 2010.0
        return result

    runner.executor.close_position = close
    msg = runner.trim_top_layer()
    # An off-grid filled volume is a corrupt reply: banking
    # its P&L while the book never reduced left tracked 1.08
    # vs broker 1.075 and every retry refused on divergence.
    assert "PARTIAL" not in msg
    assert "reconcile" in msg
    assert runner.tick_manager.position(101).banked_legs == []
    assert float(pool.consumption()) == pytest.approx(1350.0)


def test_trim_pool_release_exception_never_recloses(tmp_path):
    runner, pool = _trim_ready(tmp_path)
    runner.tick_manager.add_layer(
        101, entry=2015.0, volume=0.08, sl=2002.5,
        alert_id="l2")
    runner.executor._positions[0].volume = 1.16
    runner._pool_book_layer(
        101, lots=0.08, entry=2015.0, stop=2002.5, direction=1,
        alert_id="l2")

    def boom(key):
        raise RuntimeError("pool die")

    pool.remove = boom
    # The broker close landed and the book popped; a dying
    # pool release must not propagate as a failed trim whose
    # retry closes the next layer.
    msg = runner.trim_top_layer()
    assert "trimmed" in msg
    assert len(runner.executor.closes) == 1
    assert len(runner.tick_manager.layers(101)) == 2


def test_stale_trim_action_never_pops_identical_next():
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="l1")
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="l2")
    action = tm.close_top_layer(101)
    tm.apply(101, action)
    assert len(tm.layers(101)) == 2
    # Re-applying the SAME action (identical volume/stop to the
    # next layer) popped l1 although the broker closed once.
    tm.apply(101, action)
    assert len(tm.layers(101)) == 2
    assert tm.position(101).volume == pytest.approx(1.08)


# --------------------------------------- opposite-direction fills
def _pending(direction, alert, is_layer):
    return PendingOrderState(
        ticket=555, kind="limit", direction=direction,
        level=2010.0, volume=0.08, sl=1997.5, tp=None,
        alert_id=alert, playbook="fvg", zone=None,
        invalidation=2000.0, placed_bar=5, expiry_bar=9,
        sig=_layer_sig(direction=direction), is_layer=is_layer)


def test_opposite_remainder_fill_never_books_layer(tmp_path):
    runner = _fresh(tmp_path)
    runner.tick_manager.position(101).alert_id = "baseA"
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="baseA")
    state = _pending(-1, "baseA", False)
    runner._pending_orders = {555: state}
    stats = {}
    runner._record_pending_fill(
        state, SimpleNamespace(ticket=102, entry_price=2010.0,
                               volume=0.08), stats)
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.0)
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert stats.get("pending_fill_unbooked") == 1


def test_opposite_partial_layer_fill_never_books(tmp_path):
    runner = _fresh(tmp_path)
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    state = _pending(-1, "opp-layer", True)
    runner._pending_orders = {555: state}
    stats = {}
    # Broker position grew to 1.04: a 0.04 partial fill claim.
    runner._record_pending_fill(
        state, SimpleNamespace(ticket=101, entry_price=2010.0,
                               volume=1.04), stats)
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.0)
    assert state.volume == pytest.approx(0.08)
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert stats.get("pending_fill_unbooked") == 1


# --------------------------------------------- cap counting composed
def test_cap_with_pending_and_foreign_named_layer_skip(tmp_path):
    runner = _fresh(tmp_path)
    # 1 held SHORT + 1 resting pending + 1 foreign = 3/3 cap.
    runner.tick_manager._states[101].pos.direction = -1
    runner.executor._positions[0].direction = -1
    runner._pending_orders = {
        1: SimpleNamespace(is_layer=False)}
    runner._foreign_positions = [SimpleNamespace(ticket=999)]
    assert runner._open_slot_count() == 3
    assert runner._order_room() is False
    stats = {}
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg"),
        _layer_sig(direction=-1, entry_ref=1990.0,
                   invalidation=2000.0),
        stats, signal_ctx={})
    assert branch == "layer"
    # Whatever the layer verdict, it is named — never bare.
    refusal = getattr(runner, "_last_layer_refusal", None)
    if stats.get("layers", 0) == 0 and \
            stats.get("pending", 0) == 0:
        assert refusal and refusal["code"].startswith("layer.")
    # Opposite direction at the cap: named, no flip, no order.
    stats2 = {}
    branch2 = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg2"), _layer_sig(), stats2,
        signal_ctx={})
    assert branch2 == "layer"
    assert runner._last_layer_refusal["code"] == \
        "layer.opposite_direction"
    assert runner.executor.orders == [] or \
        all(o["direction"] == -1 for o in runner.executor.orders)


def test_room_with_pending_is_base_order(tmp_path):
    runner = _fresh(tmp_path)
    runner._pending_orders = {
        1: SimpleNamespace(is_layer=False)}
    assert runner._open_slot_count() == 2
    placed = []
    runner._place_live_order = (
        lambda pb, sig, stats, **kw: placed.append(pb.name))
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg"), _layer_sig(), {},
        signal_ctx={})
    assert branch == "order"
    assert placed == ["fvg"]
