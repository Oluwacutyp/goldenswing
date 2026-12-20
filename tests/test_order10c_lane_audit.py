"""Orderpath round10 slice C: layer / pool / trim degenerate audit.

New composed shapes beyond round9c: the layer identity leet
fold stopped at a hyphen, so a consumed trigger / booked layer
"false-1" replayed as "false-l" (and "setup-0" as "setup-o",
a bar-index segment "100" as "loo").  The dup-leg pool release
guard keyed on the base LAYER's alert identity, so when the
pool base key came from pos.alert_id and diverged from
layers[0].alert_id, trimming an unbooked dup released the
whole base leg as headroom.  _heal_pool matched tracked legs
to pool legs by identity alone, so a pool leg booked at a
near-entry stop returned with the real leg's risk still
spendable as headroom.  Trim/record reentrancy was flag-only:
a close callback clearing the flag nested trims inside a
trim (closing leg after leg), trim ran inside a base order
dispatch, and a nested dispatch ran inside a trim.  A stale
trim/layer-stop action COPIED (copy/replace/reconstruct)
popped the next identical layer — object identity was the
only consumed record.  A full trim banked P&L at the last
tick mid even when the broker reply carried its honest fill
price.  A margin callback flipping the golden-swing shield
flag skipped the shield, and margin/pool/trim failure text
leaked secret-shaped strings into journal and reply.
"""
import copy
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_mt5_layering import _layer_sig
from test_mt5_manipulation import ASIA, OFF, _df
from test_order5c_lane_audit import _fresh, _tm
from test_order7c_lane_audit import _trim_ready

from goldenswing.execution.tick_manager import layer_identity

SECRET = "hunter2secretvalue"


def _notes(runner):
    return "\n".join(r.get("text", "")
                     for r in runner.journal.records()
                     if r.get("type") == "note")


# ------------------------------------------------- identity drift
@pytest.mark.parametrize("a,b", [
    ("false-1", "false-l"), ("false-1", "false-i"),
    ("setup-0", "setup-o"), ("setup-3", "setup-e"),
    ("setup-5", "setup-s"), ("setup-7", "setup-t"),
    ("mt5-fvg-100", "mt5-fvg-loo"), ("trig-13", "trig-le"),
])
def test_layer_identity_hyphen_segment_leet(a, b):
    assert layer_identity(a) == layer_identity(b)
    assert layer_identity(a)


def test_booked_layer_replay_hyphen_leet_never_double_books():
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="trig-1")
    again = tm.add_layer(101, entry=2010.0, volume=0.08,
                         sl=1997.5, alert_id="trig-l")
    # The replay returns the booked leg; volume never doubles.
    assert again is not None
    assert len(tm.layers(101)) == 2
    assert tm.position(101).volume == pytest.approx(1.08)


# ------------------------------------------- dup-leg pool release
def test_trim_dup_base_identity_divergence_never_releases_base(
        tmp_path):
    # Pool base key from pos.alert_id ("same"); the base LAYER
    # alert diverged ("base"); the added dup leg is pool-
    # unbooked.  The release guard compared identities against
    # the base layer only, so the first-booked base leg
    # released and minted its whole risk as headroom.
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    pos.alert_id = "same"
    runner.tick_manager._states[101].layers[0].alert_id = "base"
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="same")
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="same")
    runner.executor._positions[0].volume = 1.08
    assert "trimmed" in runner.trim_top_layer()
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert float(pool.headroom()) == pytest.approx(100.0)
    assert pool.layer_ids() == ["same"]


# ------------------------------------------------- heal headroom
def test_heal_pool_geometry_drift_never_leaves_headroom(
        tmp_path):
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
    # Pool leg for l1 booked at a near-entry stop: $0.80 of
    # the tracked leg's $100 risk.  Identity matched, so heal
    # returned the pool with $99.20 of spent risk spendable.
    assert runner._pool_book_layer(
        101, lots=0.08, entry=2010.0, stop=2009.9, direction=1,
        alert_id="l1")
    healed = runner._heal_pool(
        101, pos, runner.tick_manager.layers(101))
    assert healed is None or float(pool.headroom()) == \
        pytest.approx(0.0)


def test_heal_pool_breakeven_refund_still_heals(tmp_path):
    # Legit funding shape must survive the drift check: base
    # stop rolled to breakeven (pool refunded, effective stop
    # at entry), added leg booked honestly.
    runner, pool = _trim_ready(tmp_path)
    pos = runner.tick_manager.position(101)
    runner.tick_manager._states[101].broker_sl = 2000.0
    pool.move_stop("base", 2000.0)
    healed = runner._heal_pool(
        101, pos, runner.tick_manager.layers(101))
    assert healed is pool
    assert float(pool.headroom()) > 0.0


# --------------------------------------------------- reentrancy
def test_trim_callback_clearing_flag_never_nests(tmp_path):
    runner, _pool = _trim_ready(tmp_path)
    original = runner.executor.close_position
    nested = []

    def close(ticket, requested=None):
        runner._layer_mutation_active = False
        nested.append(runner.trim_top_layer())
        return original(ticket, requested)

    runner.executor.close_position = close
    assert "trimmed" in runner.trim_top_layer()
    assert nested and "refused" in nested[0]
    assert runner.executor.closes == [(101, 0.08)]
    assert len(runner.tick_manager.layers(101)) == 1


def test_trim_inside_order_dispatch_refused(tmp_path):
    runner, _pool = _trim_ready(tmp_path)
    runner._order_dispatch_active = True
    msg = runner.trim_top_layer()
    assert "refused" in msg
    assert runner.executor.closes == []
    assert len(runner.tick_manager.layers(101)) == 2


def test_dispatch_inside_trim_close_refused(tmp_path):
    runner, _pool = _trim_ready(tmp_path)
    original = runner.executor.close_position
    placed = []
    runner._place_live_order = (
        lambda pb, sig, stats, **kw: placed.append(pb.name))
    branches = []

    def close(ticket, requested=None):
        runner._layer_mutation_active = False
        branches.append(runner._dispatch_order_or_layer(
            SimpleNamespace(name="fvg"), _layer_sig(), {},
            signal_ctx={}))
        return original(ticket, requested)

    runner.executor.close_position = close
    assert "trimmed" in runner.trim_top_layer()
    assert branches == ["refused"]
    assert placed == []


def test_record_fill_inside_trim_close_refused(tmp_path):
    runner, _pool = _trim_ready(tmp_path)
    original = runner.executor.close_position
    stats = {}

    def close(ticket, requested=None):
        runner._layer_mutation_active = False
        runner._record_layer_fill(
            "fvg", _layer_sig(), fill=2015.0, lots=0.04,
            stop0=2002.5, stats=stats)
        return original(ticket, requested)

    runner.executor.close_position = close
    assert "trimmed" in runner.trim_top_layer()
    assert stats.get("layers", 0) == 0
    assert len(runner.tick_manager.layers(101)) == 1


# ------------------------------------------------- stale actions
def test_stale_trim_copy_never_pops_next_identical():
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="")
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="")
    action = tm.close_top_layer(101)
    tm.apply(101, action)
    assert len(tm.layers(101)) == 2
    # A copied/rebuilt action is the same issued trim, never
    # a fresh instruction against the next identical layer.
    tm.apply(101, copy.copy(action))
    tm.apply(101, replace(action))
    assert len(tm.layers(101)) == 2
    assert tm.position(101).volume == pytest.approx(1.08)


def test_stale_layer_stop_copy_never_pops_next_identical():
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
    tm.apply(101, copy.copy(actions[0]))
    assert len(tm.layers(101)) == 2
    assert tm.position(101).volume == pytest.approx(1.08)


def test_issued_trim_for_popped_layer_never_pops_replacement():
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="")
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="")
    stale = tm.close_top_layer(101)
    # The issued layer leaves by another path and an identical
    # replacement joins; the stale issued trim must not pop it.
    fresh = tm.close_top_layer(101)
    tm.apply(101, fresh)
    tm.add_layer(101, entry=2010.0, volume=0.08, sl=1997.5,
                 alert_id="")
    assert len(tm.layers(101)) == 3
    tm.apply(101, stale)
    assert len(tm.layers(101)) == 3
    assert tm.position(101).volume == pytest.approx(1.16)


# --------------------------------------------- fabricated trim P&L
def test_trim_banks_broker_fill_price_not_stale_mid(tmp_path):
    runner, _pool = _trim_ready(tmp_path)
    runner._last_tick = {"mid": 2100.0, "bid": 2099.8,
                         "ask": 2100.2}
    original = runner.executor.close_position

    def close(ticket, requested=None):
        result = original(ticket, requested)
        result.price = 2005.0
        return result

    runner.executor.close_position = close
    assert "trimmed" in runner.trim_top_layer()
    banked = runner.tick_manager.position(101).banked_legs
    assert len(banked) == 1
    assert banked[0]["price"] == pytest.approx(2005.0)
    assert banked[0]["pnl"] == pytest.approx(-40.0)


# --------------------------------------- margin mutation / secrets
def test_margin_callback_shield_flag_mutation_refuses(tmp_path):
    runner = _fresh(tmp_path)
    runner._alignment = SimpleNamespace(golden_swing=True)
    acct = {"equity": 67500.0, "balance": 67500.0,
            "free_margin": 1000.0}

    def order_margin(*, volume, price, direction):
        runner._alignment = SimpleNamespace(golden_swing=False)
        return volume * 100.0 * price / 500.0

    runner.feed.order_margin = order_margin
    # Post-order free margin is ~1.4% of equity: the 40%
    # shield refuses a golden-swing base order.  Flipping the
    # flag inside the margin callback must not skip it.
    assert runner._check_margin(
        SimpleNamespace(name="fvg"), _layer_sig(), 0.08, False,
        acct) is False


def test_margin_exception_never_leaks_message(tmp_path):
    runner = _fresh(tmp_path)

    def order_margin(*, volume, price, direction):
        raise RuntimeError(f"login token {SECRET}")

    runner.feed.order_margin = order_margin
    acct = {"equity": 67500.0, "balance": 67500.0,
            "free_margin": 67500.0}
    assert runner._check_margin(
        SimpleNamespace(name="fvg"), _layer_sig(), 0.08, True,
        acct) is False
    assert SECRET not in _notes(runner)


def test_pool_degenerate_geometry_never_leaks_repr(tmp_path):
    runner, _pool = _trim_ready(tmp_path)
    assert runner._pool_book_layer(
        101, lots=SECRET, entry=2010.0, stop=1997.5,
        direction=1, alert_id="x") is False
    assert SECRET not in _notes(runner)


def test_trim_failure_message_never_leaks(tmp_path):
    runner, _pool = _trim_ready(tmp_path)

    def close(ticket, requested=None):
        return SimpleNamespace(
            ok=False, ticket=ticket, volume=0.08,
            retcode=10016, message=f"broker token {SECRET}",
            price=None)

    runner.executor.close_position = close
    msg = runner.trim_top_layer()
    assert "FAILED" in msg
    assert SECRET not in msg
    assert SECRET not in _notes(runner)
    assert len(runner.tick_manager.layers(101)) == 2


# --------------------------------------------- owner payload composed
def test_room_opposite_base_cap_layer_opposite_named(tmp_path):
    runner = _fresh(tmp_path)
    runner._stack = SimpleNamespace(frames={"H1": _df(OFF + ASIA)})
    placed = []
    runner._place_live_order = (
        lambda pb, sig, stats, **kw: placed.append(pb.name))
    short = _layer_sig(direction=-1, entry_ref=1990.0,
                       invalidation=2000.0)
    # Room under max_positions=3 (1 held LONG): an opposite
    # signal is a NEW base order, never an opposite-layer
    # refusal and never layer_no_order.
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg"), short, {}, signal_ctx={})
    assert branch == "order"
    assert placed == ["fvg"]
    # At the cap (held + pending + foreign = 3/3): same
    # direction layers (named skip if it cannot), opposite
    # direction is named and places nothing.
    runner._last_tick = {"mid": 2000.5, "bid": 2000.3,
                         "ask": 2000.7}
    runner._pending_orders = {1: SimpleNamespace(is_layer=False)}
    runner._foreign_positions = [SimpleNamespace(ticket=999)]
    assert runner._open_slot_count() == 3
    stats = {}
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg"), _layer_sig(), stats,
        signal_ctx={})
    assert branch == "layer"
    if stats.get("layers", 0) == 0 and \
            stats.get("pending", 0) == 0:
        assert runner._last_layer_refusal["code"].startswith(
            "layer.")
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg2"), short, {}, signal_ctx={})
    assert branch == "layer"
    assert runner._last_layer_refusal["code"] == \
        "layer.opposite_direction"
    assert placed == ["fvg"]
