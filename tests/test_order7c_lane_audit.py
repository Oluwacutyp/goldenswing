"""Orderpath round7 slice C: layer / pool / trim degenerate audit.

New shapes beyond round6c: pool keys respelled past whitespace
(case/homoglyph/fullwidth/separator/word-joiner) booking a second
leg for one identity, epsilon/sub-tick and far-profit-side pool
geometry booking zero-risk legs at full headroom, a spec getter
reentering pool booking and overwriting the leg it was pricing,
Decimal/Fraction/numpy dress crashing or loosening layer seams
(numpy ints crashed _finite_float; Decimal(1) max_positions read
as the default 3), a spec flipping tick economics between layer
sizing and the policy gate, dying broker/layer containers
crashing the layer decision unnamed, trim replies in Decimal
dress or DONE_PARTIAL-at-zero popping a layer nobody closed, a
trim reentering a layer-fill booking (pool leg booked for a leg
already trimmed away), and the composed 7-qualified-SHORT
rehearsal after a hot-scalp fill (room -> base, cap -> layer,
every skip named).
"""
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest
from test_mt5_layering import _layer_sig
from test_order5c_lane_audit import _fresh, _gate, _stack_args

from goldenswing.execution.executor import OrderRequest, OrderResult, Position
from goldenswing.execution.risk import gold_spec
from goldenswing.live.sizing import RiskPool
from goldenswing.live.stacking import evaluate_layer_add


def _pool(runner):
    return runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")


def _trim_ready(tmp_path):
    runner = _fresh(tmp_path)
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l1")
    runner.executor._positions[0].volume = 1.08
    pool = _pool(runner)
    runner._pool_book_layer(
        101, lots=0.08, entry=2010.0, stop=1997.5, direction=1,
        alert_id="l1")
    return runner, pool


# ------------------------------------------------------------- pool
@pytest.mark.parametrize("respelled", [
    "BASE", "ｂａｓｅ", "b\u0430se", "base\u2060", "base\u00ad",
])
def test_pool_respelled_key_is_one_identity(respelled):
    pool = RiskPool(10000)
    assert pool.authorize("base", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    # The tick book / trigger ledger fold these spellings into
    # one identity (layer_identity); the pool booked a SECOND
    # leg for the same fill and could never release it by the
    # honest key.
    assert pool.authorize(respelled, 1.0, 2000.0, 1987.5, 1,
                          gold_spec()) is False
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert pool.move_stop(respelled, 2000.0) > 0
    assert float(pool.remove(respelled)) == pytest.approx(62.5)
    assert pool.layer_ids() == []


def test_pool_separator_respell_is_one_identity():
    pool = RiskPool(10000)
    assert pool.authorize("base-1", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    assert pool.authorize("base_1", 1.0, 2000.0, 1987.5, 1,
                          gold_spec()) is False
    assert float(pool.consumption()) == pytest.approx(1250.0)
    pool2 = RiskPool(10000)
    assert pool2.authorize("mt5-fvg-100", 1.0, 2000.0, 1987.5,
                           1, gold_spec())
    assert pool2.authorize("mt5-fvg-100.0", 1.0, 2000.0,
                           1987.5, 1, gold_spec()) is False


@pytest.mark.parametrize("lots,entry,stop,direction", [
    (1.0, 2000.0, 1999.999, 1),      # sub-tick epsilon stop
    (1.0, 2000.0, 10000.0, 1),       # far profit-side stop
    (1.0, 2000.0, 10.0, -1),         # far profit-side, short
    (5e-324, 2000.0, 1987.5, 1),     # denormal lots
    (1.0, 5e-324, 1e-320, 1),        # denormal entry price
])
def test_pool_degenerate_geometry_books_nothing(
        lots, entry, stop, direction):
    pool = RiskPool(1350)
    assert pool.authorize("a", lots, entry, stop, direction,
                          gold_spec()) is False
    assert pool.book_filled("a", lots, entry, stop, direction,
                            gold_spec()) is False
    assert pool.layer_ids() == []
    assert float(pool.headroom()) == pytest.approx(1350.0)


def test_pool_move_stop_far_profit_refused():
    pool = RiskPool(1350)
    assert pool.authorize("base", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())
    with pytest.raises(ValueError):
        pool.move_stop("base", 10000.0)
    assert float(pool.consumption()) == pytest.approx(1250.0)
    # A genuine profit lock inside the envelope still refunds.
    assert pool.move_stop("base", 2010.0) > 0
    assert float(pool.consumption()) == pytest.approx(62.5)


def test_pool_spec_getter_reentry_never_overwrites():
    pool = RiskPool(10000)

    class EvilSpec:
        tick_value = 1.0

        @property
        def tick_size(self):
            if not getattr(self, "done", False):
                self.done = True
                pool.authorize("a", 1.0, 2000.0, 1987.5, 1,
                               gold_spec())
            return 0.01

    # The inner booking landed the real 1.0-lot leg; the outer
    # authorize then OVERWROTE it with a 0.01-lot leg —
    # consumption fell 1250 -> 12.5 under a still-open base.
    assert pool.authorize("a", 0.01, 2010.0, 1997.5, 1,
                          EvilSpec()) is False
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert pool.state()["layers"]["a"]["lots"] == \
        pytest.approx(1.0)


def test_pool_book_filled_reentry_never_overwrites():
    pool = RiskPool(10000)

    class EvilSpec:
        tick_value = 1.0

        @property
        def tick_size(self):
            if not getattr(self, "done", False):
                self.done = True
                pool.book_filled("a", 1.0, 2000.0, 1987.5, 1,
                                 gold_spec())
            return 0.01

    assert pool.book_filled("a", 0.01, 2010.0, 1997.5, 1,
                            EvilSpec()) is False
    assert float(pool.consumption()) == pytest.approx(1250.0)


def test_pool_reentry_booking_other_key_survives_restore():
    # Battery54: the size9a atomicity restore erased a leg the
    # spec getter had BOOKED mid-pricing (inner authorize
    # returned True, consumption 1250 -> 0 under the open fill).
    # Restore rolls back erasures/mutations/budget, never a
    # completed booking; the outer call refuses and a retry
    # prices against the true ledger.
    pool = RiskPool(10000)

    class EvilSpec:
        tick_value = 1.0

        @property
        def tick_size(self):
            if not getattr(self, "done", False):
                self.done = True
                assert pool.authorize(
                    "inner", 1.0, 2000.0, 1987.5, 1, gold_spec())
            return 0.01

    assert pool.authorize("outer", 0.01, 2010.0, 1997.5, 1,
                          EvilSpec()) is False
    assert pool.layer_ids() == ["lnner"]  # canonical i/l fold
    assert float(pool.consumption()) == pytest.approx(1250.0)
    # Retry against the true ledger books normally.
    assert pool.authorize("outer", 0.01, 2010.0, 1997.5, 1,
                          gold_spec())
    assert float(pool.consumption()) == pytest.approx(1262.5)


def test_pool_reentry_erase_and_book_both_stand():
    # One callback erases a booked leg AND books a new one:
    # the erasure rolls back, the booking stands — both fills
    # stay consumed, neither direction mints headroom.
    pool = RiskPool(10000)
    assert pool.authorize("base", 1.0, 2000.0, 1987.5, 1,
                          gold_spec())

    class EvilSpec:
        tick_value = 1.0

        @property
        def tick_size(self):
            if not getattr(self, "done", False):
                self.done = True
                pool.remove("base")
                assert pool.book_filled(
                    "added", 0.08, 2010.0, 1997.5, 1, gold_spec())
                pool.budget = 10 ** 9
            return 0.01

    assert pool.authorize("outer", 0.01, 2010.0, 1997.5, 1,
                          EvilSpec()) is False
    assert pool.layer_ids() == ["base", "added"]
    assert float(pool.consumption()) == pytest.approx(1350.0)
    assert float(pool.headroom()) == pytest.approx(8650.0)


def test_pool_direction_dress_reads_stored():
    for direction in (Decimal(1), Fraction(1, 1)):
        pool = RiskPool(1350)
        assert pool.authorize("a", 1.0, 2000.0, 1987.5,
                              direction, gold_spec())
        assert float(pool.consumption()) == pytest.approx(1250.0)
    for direction in (Decimal(2), Fraction(3, 2), True):
        pool = RiskPool(1350)
        assert pool.authorize("a", 1.0, 2000.0, 1987.5,
                              direction, gold_spec()) is False


# ---------------------------------------------------------- stacking
def test_stacking_dress_reads_stored_not_refused():
    out = evaluate_layer_add(**_stack_args(
        risk_budget_money=Decimal(10),
        existing_worst_case_risk_money=Fraction(5, 1),
        proposed_worst_case_risk_money=Decimal(2),
        parent_unrealized_r=Decimal("0.8"),
        active_layers=Decimal(1), max_layers=Fraction(3, 1),
        parent_direction=Decimal(1),
        trigger_direction=Fraction(1, 1)))
    assert out["eligible"] is True

    class LyingDecimal(Decimal):
        def __float__(self):
            return 1e12

    out = evaluate_layer_add(**_stack_args(
        risk_budget_money=LyingDecimal(1)))
    assert out["eligible"] is False

    class LyingInt(int):
        def __index__(self):
            return 1

    # Stored 3 at a 3 ceiling refuses; the __index__ lie is 1.
    out = evaluate_layer_add(**_stack_args(
        active_layers=LyingInt(3), max_layers=3))
    assert out["eligible"] is False


def test_stacking_epsilon_over_budget_refuses():
    out = evaluate_layer_add(**_stack_args(
        existing_worst_case_risk_money=8.0,
        proposed_worst_case_risk_money=2.0000005,
        risk_budget_money=10.0))
    assert out["eligible"] is False


def test_stacking_numpy_dress():
    np = pytest.importorskip("numpy")
    out = evaluate_layer_add(**_stack_args(
        risk_budget_money=np.float64(10.0),
        active_layers=np.int64(1),
        parent_direction=np.int64(1),
        trigger_direction=np.int64(1),
        parent_open=np.bool_(True)))
    assert out["eligible"] is True
    out = evaluate_layer_add(**_stack_args(
        parent_open=np.bool_(False)))
    assert out["eligible"] is False


# ------------------------------------------------- dress at runner
def test_max_positions_dress_never_loosens(tmp_path):
    # Dress reads stored on a fresh runner each (battery89:
    # risk13b cap min-pin ratchets a tightened cap for the
    # life of the guards object, so raising 1 -> 2 on ONE
    # runner now correctly stays 1 — cap raise requires
    # restart by design; the dress-parse verdicts are
    # pinned fresh, the ratchet pinned below).
    for value, want in ((Decimal(1), 1), (Fraction(2, 1), 2),
                        (Decimal(99), 3)):
        runner = _fresh(tmp_path)
        runner.guards.cfg.max_positions = value
        assert runner._max_positions() == want
    runner = _fresh(tmp_path)
    runner.guards.cfg.max_positions = Decimal(1)
    assert runner._max_positions() == 1
    runner.guards.cfg.max_positions = Fraction(2, 1)
    assert runner._max_positions() == 1  # ratchet: never loosens
    runner.guards.cfg.max_positions = Decimal(99)
    assert runner._max_positions() == 1

    class LyingInt(int):
        def __float__(self):
            return 3.0

    runner.guards.cfg.max_positions = LyingInt(1)
    assert runner._max_positions() == 1
    # One tracked slot at a dressed cap of 1: no room.
    runner.guards.cfg.max_positions = Decimal(1)
    assert runner._order_room() is False


def test_numpy_int_never_crashes_layer_seams(tmp_path):
    np = pytest.importorskip("numpy")
    runner = _fresh(tmp_path)
    runner.guards.cfg.max_positions = np.int64(1)
    assert runner._max_positions() == 1
    assert runner._order_room() is False
    runner.guards.cfg.max_positions = 3
    # Broker volume in numpy-int dress reads as its stored lot.
    runner.executor._positions[0].volume = np.int64(1)
    assert _gate(runner) is True
    # Signal ATR in numpy-int dress reaches the layer
    # decision without crashing it (the dispatch geometry
    # seam downstream refuses it by name — slice A shape).
    stats = {}
    runner._try_layer(SimpleNamespace(name="fvg"),
                      _layer_sig(atr=np.int64(10)), stats)
    assert stats.get("layers", 0) == 0
    assert stats.get("gate_geometry") == 1
    assert runner.executor.orders == []
    # Battery75: that counter only stands on a market-open
    # clock — _fresh pins the tick midweek.  On a closed
    # clock the exec11b calendar leg refuses FIRST, named
    # market_closed in the journal, still no layer/order:
    # fail-closed either way, never a crash or a send.
    runner._last_tick = {"time": "2026-10-17T12:00:00+00:00",
                         "mid": 2010.0, "bid": 2009.8,
                         "ask": 2010.2}
    stats = {}
    runner._try_layer(SimpleNamespace(name="fvg"),
                      _layer_sig(atr=np.int64(10)), stats)
    assert stats.get("layers", 0) == 0
    assert runner.executor.orders == []
    notes = "\n".join(r.get("text", "")
                      for r in runner.journal.records()
                      if r.get("type") == "note")
    assert "market closed" in notes
    assert "weekly close" in notes


def test_gate_spec_flip_never_mints_proposed_risk(tmp_path):
    runner = _fresh(tmp_path)

    class FlipSpec:
        def __init__(self):
            self.tick_size = 0.01
            self.tick_value = 1.0
            self.calls = 0

        def money_for_move(self, distance, volume):
            self.calls += 1
            out = abs(distance) / self.tick_size \
                * self.tick_value * volume
            if self.calls == 1:
                # Existing leg priced honestly; the proposed
                # leg then prices at 1/1000 of its real risk.
                self.tick_value = 0.001
            return out

    assert _gate(runner, spec=FlipSpec(), lots=1.0,
                 budget=1350.0) is False


def test_try_layer_spec_flip_between_sizing_and_gate(tmp_path):
    runner = _fresh(tmp_path)

    class FlipSpec:
        volume_min = 0.01
        volume_max = 50.0
        volume_step = 0.01
        tick_size = 0.01
        point = 0.001

        def __init__(self):
            self.reads = 0

        @property
        def tick_value(self):
            self.reads += 1
            # Honest through sizing, flipped for the gate.
            return 1.0 if self.reads <= 6 else 0.001

        def money_for_move(self, distance, volume):
            return abs(distance) / 0.01 * self.tick_value \
                * volume

    runner.executor.symbol_spec = lambda symbol: FlipSpec()
    # One spec object per fetch would hide the flip; pin it.
    spec = FlipSpec()
    runner.executor.symbol_spec = lambda symbol: spec
    stats = {}
    runner._try_layer(SimpleNamespace(name="fvg"),
                      _layer_sig(), stats)
    assert stats.get("layers", 0) == 0
    assert runner.executor.orders == []


# ------------------------------------------------ dying containers
def test_broker_state_dying_row_named_refusal(tmp_path):
    runner = _fresh(tmp_path)

    class Dying:
        @property
        def ticket(self):
            raise RuntimeError("boom")

    runner.executor._positions.append(Dying())
    snapshot, fail = runner._layer_broker_state(
        101, runner.tick_manager.position(101))
    assert snapshot is None
    assert fail and "malformed" in fail


def test_heal_dying_layer_refuses_no_crash(tmp_path):
    runner = _fresh(tmp_path)

    class DyingLayer:
        @property
        def entry(self):
            raise RuntimeError("boom")

    pool = runner._heal_pool(
        101, runner.tick_manager.position(101), [DyingLayer()])
    assert pool is None
    assert 101 not in runner._pools


def test_tick_layer_book_dying_container_refuses(tmp_path):
    runner = _fresh(tmp_path)
    tm = runner.tick_manager

    class DyingList(list):
        def __iter__(self):
            yield list.__getitem__(self, 0)
            raise RuntimeError("die mid-iteration")

    tm._states[101].layers = DyingList(tm._states[101].layers)
    assert tm.layers(101) == []
    assert tm.add_layer(101, entry=2010.0, volume=0.08,
                        sl=1997.5, alert_id="x") is None
    assert tm.close_top_layer(101) is None


def test_slot_count_dying_pending_is_full(tmp_path):
    runner = _fresh(tmp_path)

    class Dying:
        @property
        def is_layer(self):
            raise RuntimeError("boom")

    runner._pending_orders = {1: Dying()}
    assert runner._open_slot_count() >= 3
    assert runner._order_room() is False


# ------------------------------------------------------------- trim
@pytest.mark.parametrize("volume", [
    Decimal("0.08"), Fraction(2, 25)])
def test_trim_reply_dress_books_the_close(tmp_path, volume):
    runner, pool = _trim_ready(tmp_path)
    original = runner.executor.close_position

    def close(ticket, requested=None):
        result = original(ticket, requested)
        result.volume = volume
        return result

    runner.executor.close_position = close
    # Decimal/Fraction dress read unreadable: the broker close
    # landed but the book kept the layer, so a retry would
    # close into the base.
    assert "trimmed" in runner.trim_top_layer()
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.0)
    assert float(pool.consumption()) == pytest.approx(1250.0)


@pytest.mark.parametrize("volume,retcode", [
    (0.0, 10010),        # DONE_PARTIAL that filled nothing
    (1e-12, 10010),      # denormal partial dust
    (1e-12, 10009),      # denormal fill, done retcode
])
def test_trim_contradictory_reply_never_pops(
        tmp_path, volume, retcode):
    runner, pool = _trim_ready(tmp_path)

    def close(ticket, requested=None):
        result = OrderResult(True, ticket=ticket, volume=0.08)
        result.volume = volume
        result.retcode = retcode
        return result

    runner.executor.close_position = close
    msg = runner.trim_top_layer()
    assert "trimmed" not in msg and "PARTIAL" not in msg
    assert len(runner.tick_manager.layers(101)) == 2
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.08)
    assert float(pool.consumption()) == pytest.approx(1350.0)


def test_trim_dying_reply_outcome_unknown(tmp_path):
    runner, _pool_obj = _trim_ready(tmp_path)

    class DyingReply:
        ok = True
        ticket = 101
        retcode = 10009

        @property
        def volume(self):
            raise RuntimeError("boom")

    runner.executor.close_position = (
        lambda ticket, volume=None: DyingReply())
    msg = runner.trim_top_layer()
    assert "trimmed" not in msg
    assert len(runner.tick_manager.layers(101)) == 2


def test_record_fill_trim_reentry_books_no_phantom(tmp_path):
    runner = _fresh(tmp_path)
    pool = _pool(runner)

    class EvilSpec:
        tick_value = 1.0

        @property
        def tick_size(self):
            if not getattr(self, "done", False):
                self.done = True
                # Broker volume already includes the layer;
                # a /trim reentering the fill booking closed
                # the half-booked leg, then the booking landed
                # its pool leg anyway (phantom consumption).
                runner.executor._positions[0].volume = 1.08
                runner.trim_top_layer()
            return 0.01

    runner.executor.symbol_spec = lambda symbol: EvilSpec()
    stats = {}
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=2010.0, lots=0.08,
        stop0=1997.5, stats=stats)
    assert len(runner.tick_manager.layers(101)) == 2
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.08)
    assert runner.executor.closes == []
    assert float(pool.consumption()) == pytest.approx(162.5)


def test_record_fill_dress_books(tmp_path):
    runner = _fresh(tmp_path)
    pool = _pool(runner)
    stats = {}
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=Decimal(2010),
        lots=Fraction(2, 25), stop0=Decimal("1997.5"),
        stats=stats)
    assert stats.get("layers") == 1
    assert len(runner.tick_manager.layers(101)) == 2
    assert float(pool.consumption()) == pytest.approx(162.5)


# -------------------------------------------------- composed strict
class _StrictFake:
    """Broker-real dispatch fake: a base order needs a free
    slot, a fresh ticket and protective geometry; a layer order
    nets onto its parent ticket only.  Violations raise, the
    way a strict broker fake should."""

    def __init__(self, runner):
        self.runner = runner
        self.base_orders = []
        self.next_ticket = 200

    def place_base(self, pb, sig, stats, **kw):
        runner = self.runner
        assert sig.direction in (-1, 1)
        assert (sig.entry_ref - sig.invalidation) \
            * sig.direction > 0
        assert runner._open_slot_count() < 3, "base over cap"
        self.next_ticket += 1
        ticket = self.next_ticket
        req = OrderRequest(
            symbol=runner.cfg.symbol, direction=sig.direction,
            volume=0.01, stop_loss=sig.invalidation,
            entry_ref=sig.entry_ref,
            targets=list(sig.targets), atr=sig.atr, bar_index=5)
        runner.tick_manager.open(
            ticket=ticket, request=req,
            fill_price=sig.entry_ref, entry_bar=6,
            broker_sl=sig.invalidation)
        runner.executor._positions.append(Position(
            ticket=ticket, symbol=runner.cfg.symbol,
            direction=sig.direction, volume=0.01,
            entry_price=sig.entry_ref, sl=sig.invalidation,
            tp=0.0, magic=runner.cfg.magic, alert_id=""))
        self.base_orders.append((pb.name, ticket))
        stats["executed"] = stats.get("executed", 0) + 1


def _short_sig(index):
    return SimpleNamespace(
        direction=-1, score=80.0, entry_ref=1990.0,
        invalidation=2000.0, targets=[1960.0], atr=10.0,
        index=index)


def test_composed_seven_shorts_after_hot_scalp(tmp_path):
    runner = _fresh(tmp_path)
    # _fresh holds a LONG base; rebuild as the owner's shape:
    # one hot-scalp SHORT filled, slots 1/3.
    runner.tick_manager._states.clear()
    runner.executor._positions.clear()
    req = OrderRequest(
        symbol=runner.cfg.symbol, direction=-1, volume=0.01,
        stop_loss=2012.5, entry_ref=2000.0, targets=[1970.0],
        atr=10.0, bar_index=5)
    runner.tick_manager.open(
        ticket=101, request=req, fill_price=2000.0, entry_bar=6,
        broker_sl=2012.5)
    runner.executor._positions.append(Position(
        ticket=101, symbol=runner.cfg.symbol, direction=-1,
        volume=0.01, entry_price=2000.0, sl=2012.5, tp=1970.0,
        magic=runner.cfg.magic, alert_id="hot_scalp"))
    runner._last_tick = {"mid": 1990.0, "bid": 1989.8,
                         "ask": 1990.2}
    fake = _StrictFake(runner)
    runner._place_live_order = fake.place_base

    branches, outcomes = [], []
    for i in range(7):
        stats = {}
        pre = runner._order_snapshot(stats)
        branch = runner._dispatch_order_or_layer(
            SimpleNamespace(name=f"pb{i}"), _short_sig(100 + i),
            stats, signal_ctx={})
        branches.append(branch)
        outcomes.append(runner._order_outcome(
            stats, pre, holding=True))
    # Room under max_positions=3: base orders.  At the cap:
    # the layer route, and every skip named with its guard —
    # never a bare layer_no_order.
    assert branches == ["order", "order"] + ["layer"] * 5
    assert [name for name, _t in fake.base_orders] == \
        ["pb0", "pb1"]
    assert runner._open_slot_count() == 3
    for result, code in outcomes[:2]:
        assert result != "layer_no_order"
    for result, code in outcomes[2:]:
        assert result == "layer_no_order"
        assert code == "layer.max_positions"
        assert "3/3" in runner._refusal_suffix(code)


def test_composed_cap_layers_then_named_skips(tmp_path):
    runner = _fresh(tmp_path)
    # One SHORT parent at the cap via two resting pendings:
    # the qualified SHORT layers onto the parent; repeats are
    # named skips, never silent re-arms.
    runner.tick_manager._states.clear()
    runner.executor._positions.clear()
    req = OrderRequest(
        symbol=runner.cfg.symbol, direction=-1, volume=1.0,
        stop_loss=2010.0, entry_ref=2000.0, targets=[1970.0],
        atr=10.0, bar_index=5)
    runner.tick_manager.open(
        ticket=101, request=req, fill_price=2000.0, entry_bar=6,
        broker_sl=2012.5)
    runner.executor._positions.append(Position(
        ticket=101, symbol=runner.cfg.symbol, direction=-1,
        volume=1.0, entry_price=2000.0, sl=2012.5, tp=1970.0,
        magic=runner.cfg.magic, alert_id="base"))
    runner._pending_orders = {
        1: SimpleNamespace(is_layer=False),
        2: SimpleNamespace(is_layer=False)}
    runner._last_tick = {"mid": 1990.0, "bid": 1989.8,
                         "ask": 1990.2}
    assert runner._order_room() is False
    stats = {}
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg"), _short_sig(100), stats,
        signal_ctx={})
    assert branch == "layer"
    # The layer order placed (pending or filled onto parent);
    # a second qualified SHORT is a named skip either way.
    placed = len(runner.executor.orders) \
        + len(runner._pending_orders)
    stats2 = {}
    pre = runner._order_snapshot(stats2)
    branch2 = runner._dispatch_order_or_layer(
        SimpleNamespace(name="fvg2"), _short_sig(101), stats2,
        signal_ctx={})
    assert branch2 == "layer"
    result, code = runner._order_outcome(
        stats2, pre, holding=True)
    if result == "layer_no_order":
        assert code and code.startswith("layer.")
        assert runner._refusal_suffix(code)
    assert placed >= 2
