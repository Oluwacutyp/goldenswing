"""Orderpath round6 slice C: layer / pool / trim degenerate audit.

New shapes beyond round5c: repeated same-stop sync evaporating
the pool friction reserve, lying containers (dict/list/set/float/
str subclasses, mutating properties), respelled layer/trigger/
funding identities re-arming, a stale pool reused for a different
base on a reused ticket, a lying spec money_for_move minting
budget/headroom, an unbooked filled leg leaving spendable
headroom, add_layer returning the live book object, trim against
broker truth that no longer holds the leg (closing the whole
broker position), trim overfill replies leaving a phantom book,
and trim interleaving inside a layer-fill booking.
"""
import threading
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_mt5_layering import _layer_sig
from test_order5c_lane_audit import _fresh, _gate, _stack_args

from goldenswing.execution.executor import OrderResult, Position
from goldenswing.execution.risk import gold_spec
from goldenswing.live.sizing import RiskPool
from goldenswing.live.stacking import child_entry_id, evaluate_layer_add

NAN = float("nan")


def _pool(runner):
    return runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")


# ------------------------------------------------------------- pool
def test_repeat_same_stop_sync_never_evaporates_reserve(tmp_path):
    runner = _fresh(tmp_path)
    pool = _pool(runner)
    for _ in range(4):
        assert runner._pool_sync_stop(101, "base", 2000.0)
        # Breakeven refund keeps the 5% friction reserve: the
        # second/third sync of the SAME stop refunded it
        # geometrically (62.5 -> 3.125 -> 0.156) and minted the
        # reserve as spendable headroom.
        assert float(pool.consumption()) == pytest.approx(62.5)
        assert float(pool.headroom()) == pytest.approx(1287.5)
    # A profit-side epsilon tighten (raw risk already 0) is not
    # a new refund either.
    assert runner._pool_sync_stop(101, "base", 2000.01)
    assert float(pool.consumption()) == pytest.approx(62.5)


def test_pool_move_stop_refund_only_on_raw_tightening():
    pool = RiskPool(1350)
    assert pool.authorize("base", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    assert pool.move_stop("base", 1993.75) == Decimal("593.75")
    assert float(pool.consumption()) == pytest.approx(656.25)
    assert pool.move_stop("base", 1993.75) == Decimal(0)
    assert float(pool.consumption()) == pytest.approx(656.25)


def test_pool_lying_layers_container_never_overwrites():
    class LyingDict(dict):
        def __contains__(self, key):
            return False

    pool = RiskPool(10000)
    assert pool.authorize("base", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    pool._layers = LyingDict(pool._layers)
    # __contains__ lying False let a duplicate authorize
    # OVERWRITE the base leg: consumption fell 1250 -> 12.5
    # under a still-open 1.0-lot base.
    assert pool.authorize("base", 0.01, 2010.0, 1997.5, 1,
                          gold_spec()) is False
    assert pool.book_filled("base", 0.01, 2010.0, 1997.5, 1,
                            gold_spec()) is False
    assert float(pool.consumption()) == pytest.approx(10000.0)
    assert float(pool.headroom()) == pytest.approx(0.0)


def test_pool_aliased_layer_object_is_unreadable():
    pool = RiskPool(10000)
    assert pool.authorize("a", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    pool._layers["b"] = pool._layers["a"]  # one leg, two keys
    # Counted twice, and one move_stop refunded both keys.
    assert float(pool.consumption()) == pytest.approx(10000.0)
    assert float(pool.headroom()) == pytest.approx(0.0)
    with pytest.raises(ValueError):
        pool.move_stop("a", 2000.0)


def test_pool_respelled_keys_are_one_identity():
    pool = RiskPool(10000)
    assert pool.authorize(" base ", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    assert pool.authorize("base\u200b", 1.0, 2000.0, 1987.5, 1,
                          gold_spec()) is False
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert pool.move_stop(" base\u200b", 2000.0) > 0
    assert float(pool.remove("base ")) == pytest.approx(62.5)
    assert pool.layer_ids() == []


def test_pool_and_stacking_cap_boundary_exact():
    pool = RiskPool(1250)
    assert pool.authorize("base", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    assert float(pool.headroom()) == pytest.approx(0.0)
    assert pool.authorize("dust", 0.01, 2010.0, 2009.0, 1,
                          gold_spec()) is False
    exact = evaluate_layer_add(**_stack_args(
        existing_worst_case_risk_money=8.0,
        proposed_worst_case_risk_money=2.0,
        risk_budget_money=10.0))
    assert exact["eligible"] is True
    over = evaluate_layer_add(**_stack_args(
        existing_worst_case_risk_money=8.0,
        proposed_worst_case_risk_money=2.01,
        risk_budget_money=10.0))
    assert over["eligible"] is False
    at_ceiling = evaluate_layer_add(**_stack_args(
        active_layers=3, max_layers=3))
    assert at_ceiling["eligible"] is False


def test_stacking_lying_scalars_and_mutating_config_refuse():
    class LyingFloat(float):
        def __float__(self):
            return 1e12

    out = evaluate_layer_add(**_stack_args(
        risk_budget_money=LyingFloat(1.0)))
    assert out["eligible"] is False

    class LyingInt(int):
        def __index__(self):
            return 1

    out = evaluate_layer_add(**_stack_args(
        active_layers=LyingInt(3), max_layers=3))
    assert out["eligible"] is False

    class LyingStr(str):
        def strip(self, *args):
            return "other-trigger"

    assert child_entry_id("p1", "same_setup",
                          LyingStr(" t1\u200b")) == \
        child_entry_id("p1", "same_setup", "t1")

    class MutatingConfig:
        max_layers = 3
        same_setup_min_parent_r = 0.0

        def __init__(self):
            self.reads = 0

        @property
        def pyramid_min_favourable_r(self):
            self.reads += 1
            return 0.5 if self.reads == 1 else -100.0

    out = evaluate_layer_add(**_stack_args(
        mode="pyramid", parent_unrealized_r=-5.0,
        config=MutatingConfig()))
    assert out["eligible"] is False


# ------------------------------------------------- stale pool / spec
def test_create_pool_empty_stale_rebuilds_books_base(tmp_path):
    runner = _fresh(tmp_path)
    runner._pools[101] = RiskPool(1350)  # stale empty ledger
    pool = _pool(runner)
    assert pool is not None
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert float(pool.headroom()) == pytest.approx(100.0)
    assert pool.layer_ids() == ["base"]


def test_create_pool_stale_other_base_never_returned(tmp_path):
    runner = _fresh(tmp_path)
    pool = _pool(runner)
    # Ticket reused by a different base (close path missed the
    # pool pop): the old ledger must not book/authorize the new
    # position, and must not be silently overwritten either.
    again = runner._pool_for_open(
        101, lots=0.01, entry=3000.0, stop=2900.0, direction=-1,
        alert_id="newbase")
    assert again is None
    assert runner._pools[101] is pool
    assert float(pool.consumption()) == pytest.approx(1250.0)
    # The same base re-created idempotently returns its ledger.
    assert _pool(runner) is pool


def test_heal_stale_disjoint_pool_rebuilds_from_tracked(tmp_path):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    pos.alert_id = "newbase"
    runner.tick_manager._states[101].layers[0].alert_id = \
        "newbase"
    stale = RiskPool(99999)
    assert stale.authorize("oldbase", 0.01, 2000.0, 1987.5, 1,
                           gold_spec())
    runner._pools[101] = stale
    pool = runner._heal_pool(
        101, pos, runner.tick_manager.layers(101))
    assert pool is not None and pool is not stale
    assert pool.layer_ids() == ["newbase"]
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert float(pool.headroom()) == pytest.approx(100.0)


def test_lying_spec_money_never_mints_pool_budget(tmp_path):
    runner = _fresh(tmp_path)
    spec = gold_spec()

    class LyingSpec:
        tick_size = spec.tick_size
        tick_value = spec.tick_value

        def money_for_move(self, distance, volume):
            return 1e9

    runner.executor.symbol_spec = lambda symbol: LyingSpec()
    # Base risk 2500 over the 1350 envelope: the widen path
    # trusted money_for_move and minted a $1e9 budget.
    pool = runner._create_pool(
        101, lots=2.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    assert pool is None
    assert 101 not in runner._pools


def test_gate_lying_spec_money_refuses(tmp_path):
    runner = _fresh(tmp_path)
    spec = gold_spec()

    class TinySpec:
        tick_size = spec.tick_size
        tick_value = spec.tick_value

        def money_for_move(self, distance, volume):
            return 0.01

    # Existing risk read $0.01 against a $10 budget: eligible.
    assert _gate(runner, spec=TinySpec(), budget=10.0) is False


# ------------------------------------------------------------- gate
def test_gate_mutating_parent_volume_refuses_not_raises(tmp_path):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    snapshot, _fail = runner._layer_broker_state(101, pos)
    parent = snapshot["parent"]

    class Mutating:
        def __init__(self, row):
            self._row = row
            self.reads = 0

        @property
        def volume(self):
            self.reads += 1
            return 1.0 if self.reads == 1 else "junk"

        def __getattr__(self, name):
            return getattr(self._row, name)

    forged = dict(snapshot)
    forged["parent"] = Mutating(parent)
    assert _gate(runner, snapshot=forged) is False


def test_gate_lying_containers_refuse(tmp_path):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    snapshot, _fail = runner._layer_broker_state(101, pos)

    class LyingDict(dict):
        def get(self, key, default=None):
            if key == "broker_sl":
                return 1999.0
            return super().get(key, default)

    assert _gate(runner, snapshot=LyingDict(snapshot)) is False

    class LyingList(list):
        def __iter__(self):
            return iter([])

    assert _gate(
        runner,
        layers=LyingList(runner.tick_manager.layers(101))) \
        is False


@pytest.mark.parametrize("ledger,trigger", [
    ({"trig1"}, "TRIG1"),
    ({"trig1"}, "trig1\u200b"),
    ({" trig1 "}, "trig1"),
    ({"MT5-fvg-100"}, "mt5-fvg-100.0"),
])
def test_gate_trigger_respell_is_already_used(
        tmp_path, ledger, trigger):
    runner = _fresh(tmp_path)
    runner._layer_trigger_ids = {101: ledger}
    assert _gate(runner, trigger_key=trigger) is False


def test_gate_lying_trigger_ledger_refuses(tmp_path):
    class LyingSet(set):
        def __contains__(self, key):
            return False

    runner = _fresh(tmp_path)
    runner._layer_trigger_ids = {101: LyingSet({"trig1"})}
    assert _gate(runner, trigger_key="trig1") is False


# ------------------------------------------------------- try/record
def test_funding_respelled_key_never_refunds(tmp_path):
    runner = _fresh(tmp_path)
    # Stop at breakeven, parent +0.56R under a 2R legacy
    # gate: only a fresh
    # funding event can release the layer.
    runner.tick_manager._states[101].broker_sl = 2000.0
    runner.executor._positions[0].sl = 2000.0
    runner.cfg.layer_min_profit_r = 2.0
    runner._last_tick = {"mid": 2007.0, "bid": 2006.8,
                         "ask": 2007.2}
    runner._funded_events = {101: {"e1"}}
    funding = SimpleNamespace(events=[SimpleNamespace(
        key=" E1\u200b ", invalidation=2000.0, kind="fvg")])
    stats = {}
    runner._try_layer(SimpleNamespace(name="fvg"),
                      _layer_sig(), stats, funding=funding)
    assert stats.get("layers", 0) == 0
    assert runner.executor.orders == []
    assert len(runner._pending_orders) == 0
    assert len(runner.tick_manager.layers(101)) == 1


def test_record_unbooked_fill_drains_pool_headroom(tmp_path):
    runner = _fresh(tmp_path)
    pool = _pool(runner)
    assert float(pool.headroom()) == pytest.approx(100.0)
    stats = {}
    # Fill slipped through its own stop: add_layer refuses, the
    # broker volume is real and unbooked — the $100 headroom
    # must not stay spendable by the next layer.
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=1990.0, lots=0.08,
        stop0=1997.5, stats=stats)
    assert stats.get("layer_fill_unbooked") == 1
    assert float(pool.headroom()) == pytest.approx(0.0)


def test_record_duplicate_respell_not_rearmed(tmp_path):
    runner = _fresh(tmp_path)
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=2010.0, lots=0.08,
        stop0=1997.5, stats={})
    stats = {}
    runner._record_layer_fill(
        " FVG\u200b", _layer_sig(index=100.0), fill=2010.0,
        lots=0.08, stop0=1997.5, stats=stats)
    assert len(runner.tick_manager.layers(101)) == 2
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.08)
    assert stats.get("layer_fill_duplicate") == 1


def test_add_layer_returns_copy_not_live_book(tmp_path):
    runner = _fresh(tmp_path)
    layer = runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l1")
    layer.volume = 50.0
    layer.sl = 1.0
    again = runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id=" l1 ")
    again.volume = 50.0
    booked = runner.tick_manager.layers(101)[-1]
    assert booked.volume == pytest.approx(0.08)
    assert booked.sl == pytest.approx(1997.5)


def test_trim_waits_for_layer_fill_booking(tmp_path):
    runner = _fresh(tmp_path)
    pool = _pool(runner)
    entered = threading.Event()
    release = threading.Event()
    original = runner._pool_book_layer

    def slow_book(*args, **kwargs):
        entered.set()
        release.wait(10)
        return original(*args, **kwargs)

    runner._pool_book_layer = slow_book
    record = threading.Thread(
        target=runner._record_layer_fill,
        args=("fvg", _layer_sig()),
        kwargs={"fill": 2010.0, "lots": 0.08,
                "stop0": 1997.5, "stats": {}})
    record.start()
    assert entered.wait(10)
    runner.executor._positions[0].volume = 1.08
    trim_result = []
    trim = threading.Thread(
        target=lambda: trim_result.append(
            runner.trim_top_layer()))
    trim.start()
    trim.join(0.5)
    # Trim must not close the half-booked layer (pool leg not
    # yet booked) out from under the fill booking.
    assert trim.is_alive()
    assert runner.executor.closes == []
    release.set()
    record.join(10)
    trim.join(10)
    assert not record.is_alive() and not trim.is_alive()
    assert "trimmed" in trim_result[0]
    assert len(runner.tick_manager.layers(101)) == 1
    assert float(pool.consumption()) == pytest.approx(62.5)


# ------------------------------------------------------------- trim
def _trim_ready(tmp_path):
    runner = _fresh(tmp_path)
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l1")
    runner.executor._positions[0].volume = 1.08
    return runner


def test_trim_broker_holds_less_than_leg_refuses(tmp_path):
    runner = _trim_ready(tmp_path)
    # External partial already took the broker to 0.05: closing
    # the 0.08 leg would close the WHOLE broker position while
    # the book kept a phantom 1.0-lot base.
    runner.executor._positions[0].volume = 0.05
    msg = runner.trim_top_layer()
    assert "trimmed" not in msg
    assert runner.executor.closes == []
    assert len(runner.tick_manager.layers(101)) == 2


@pytest.mark.parametrize("mut", [
    lambda r: r.executor._positions.clear(),
    lambda r: r.executor._positions.append(Position(
        ticket=101, symbol="XAUUSD", direction=1, volume=1.08,
        entry_price=2000.0, sl=1987.5, tp=0.0,
        magic=r.cfg.magic, alert_id="")),
    lambda r: setattr(r.executor._positions[0], "direction", -1),
    lambda r: setattr(r.executor._positions[0], "symbol",
                      "EURUSD"),
    lambda r: setattr(r.executor._positions[0], "volume", 0.58),
    lambda r: setattr(r.executor._positions[0], "volume", "1.08"),
])
def test_trim_broker_truth_disagreement_refuses(tmp_path, mut):
    runner = _trim_ready(tmp_path)
    mut(runner)
    msg = runner.trim_top_layer()
    assert "trimmed" not in msg
    assert runner.executor.closes == []
    assert len(runner.tick_manager.layers(101)) == 2


def test_trim_overfill_whole_books_closed_not_phantom(tmp_path):
    runner = _trim_ready(tmp_path)
    pool = _pool(runner)
    runner._pool_book_layer(
        101, lots=0.08, entry=2010.0, stop=1997.5, direction=1,
        alert_id="l1")
    original = runner.executor.close_position

    def overfill(ticket, volume=None):
        result = original(ticket, 1.08)  # broker closed all
        result.volume = 1.08
        return result

    runner.executor.close_position = overfill
    msg = runner.trim_top_layer()
    assert "over" in msg.lower()
    pos = runner.tick_manager.position(101)
    assert pos.volume == pytest.approx(0.0)
    assert pos.closed is True
    assert 101 not in runner._pools
    assert float(pool.headroom()) >= 0.0


def test_trim_overfill_partial_excess_books_truth(tmp_path):
    runner = _trim_ready(tmp_path)
    pool = _pool(runner)
    runner._pool_book_layer(
        101, lots=0.08, entry=2010.0, stop=1997.5, direction=1,
        alert_id="l1")
    original = runner.executor.close_position

    def overfill(ticket, volume=None):
        result = original(ticket, 0.58)
        result.volume = 0.58
        return result

    runner.executor.close_position = overfill
    msg = runner.trim_top_layer()
    assert "over" in msg.lower()
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(0.5)
    assert float(pool.headroom()) == pytest.approx(0.0)


@pytest.mark.parametrize("volume", [NAN, -0.08, "0.08", True,
                                    5.0])
def test_trim_junk_reply_volume_outcome_unknown(tmp_path, volume):
    runner = _trim_ready(tmp_path)
    runner.executor.close_position = (
        lambda ticket, volume=None: OrderResult(
            True, ticket=ticket, volume=0.08))
    # Mutate after construction: OrderResult sanitizes at birth,
    # a lying wire reply mutates after.
    def close(ticket, requested=None, _reply=volume):
        result = OrderResult(True, ticket=ticket, volume=0.08)
        result.volume = _reply
        return result

    runner.executor.close_position = close
    msg = runner.trim_top_layer()
    assert "trimmed" not in msg
    assert len(runner.tick_manager.layers(101)) == 2
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.08)


def test_heal_whitespace_keys_sync_and_trim_release(tmp_path):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    runner.tick_manager._states[101].layers[0].alert_id = \
        " base "
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l1")
    runner.tick_manager._states[101].layers[-1].alert_id = \
        " l1\u200b"
    runner.executor._positions[0].volume = 1.08
    pool = runner._heal_pool(
        101, pos, runner.tick_manager.layers(101))
    assert pool is not None
    assert runner._pool_sync_stop(101, "base", 2000.0)
    assert float(pool.consumption()) == pytest.approx(162.5)
    assert "trimmed" in runner.trim_top_layer()
    assert float(pool.consumption()) == pytest.approx(62.5)


# -------------------------------------------------- composed strict
def test_composed_layer_repeat_sync_trim_agree(tmp_path):
    runner = _fresh(tmp_path)
    stats = {}
    runner._try_layer(SimpleNamespace(name="fvg"),
                      _layer_sig(), stats)
    assert stats.get("layers") == 1
    assert len(runner.tick_manager.layers(101)) == 2
    assert runner.executor._positions[0].volume == \
        pytest.approx(1.08)
    pool = runner._pools[101]
    booked = float(pool.consumption())
    for _ in range(3):
        runner._pool_sync_stop(
            101, runner.tick_manager.position(101).alert_id,
            2000.0)
    assert float(pool.consumption()) == pytest.approx(booked)
    assert "trimmed" in runner.trim_top_layer()
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.0)
    assert runner.executor._positions[0].volume == \
        pytest.approx(1.0)
    assert float(pool.consumption()) == pytest.approx(62.5)


def test_composed_concurrent_pool_authorize_one_fits():
    pool = RiskPool(1350)
    assert pool.authorize("base", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    results = []

    def authorize(i):
        results.append(pool.authorize(
            f"l{i}", 0.08, 2010.0, 1997.5, 1, gold_spec()))

    threads = [threading.Thread(target=authorize, args=(i,))
               for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sum(1 for ok in results if ok) == 1
    assert float(pool.consumption()) == pytest.approx(1350.0)
