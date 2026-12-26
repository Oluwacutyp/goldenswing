"""Placement rehearsal expansion: full pending lifecycle (fake scope).

Live-shapes proved entry shapes + refusal classes.  Unrehearsed:
pending_orders mapping for every kind, pending -> fill -> modify ->
partial close -> full close as one lifecycle, and scripted refusals
on cancel/modify/close leaving state untouched (no phantom moves).
Fake-terminal scope named; not live proof -- terminal_evidence owns
that classification and rehearsal can never claim it.
"""
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor

_ENTRY = 3733.88


def _fake(send_script=()):
    return FakeMT5(symbols=["XAUUSDm"], digits=3, point=0.001,
                   leverage=2000, base_price=_ENTRY,
                   tick_script=[(_ENTRY - 0.12, _ENTRY + 0.12, 0)],
                   send_script=list(send_script))


def _req(**kw):
    base = dict(symbol="XAUUSDm", direction=-1, volume=0.02,
                stop_loss=3741.01, entry_ref=_ENTRY - 0.12,
                targets=[3707.33], take_profit=3707.33, atr=5.0,
                alert_id="lifecycle", magic=260101)
    base.update(kw)
    return OrderRequest(**base)


def test_pending_orders_maps_every_kind():
    # Book cap is max_positions=3 (production gate, exec9a), so the
    # four kinds map in two resting batches of two -- never by
    # gaming the layer exemption.  Sell-stop trigger 3730 pays
    # (3730-3707.33)/(3741.01-3730) = 2.06R, clearing the 1.50R
    # floor (3720 paid 0.60R and was rightly refused, Striker PR9).
    fake = _fake()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    batches = [
        [_req(order_kind="limit", order_price=3738.0,
              entry_ref=3738.0),
         _req(order_kind="stop", order_price=3730.0,
              entry_ref=3730.0)],
        [_req(direction=1, order_kind="limit", order_price=3730.0,
              entry_ref=3730.0, stop_loss=3727.05,
              take_profit=3748.96, targets=[3748.96]),
         _req(direction=1, order_kind="stop", order_price=3745.0,
              entry_ref=3745.0, stop_loss=3738.0,
              take_profit=3770.0, targets=[3770.0])],
    ]
    kinds = set()
    for batch in batches:
        placed = [ex.place_order(req) for req in batch]
        assert all(r.ok for r in placed), [r.message for r in placed]
        pending = ex.pending_orders("XAUUSDm")
        assert len(pending) == 2
        kinds |= {(p.kind, p.direction) for p in pending}
        for result in placed:
            cancelled = ex.cancel_pending(result.ticket)
            assert cancelled.ok, cancelled.message
        assert ex.pending_orders("XAUUSDm") == []
    assert kinds == {("limit", -1), ("stop", -1),
                     ("limit", 1), ("stop", 1)}


def test_pending_fill_modify_partial_full_close_lifecycle():
    fake = _fake()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    placed = ex.place_order(_req(order_kind="limit",
                                 order_price=3738.0,
                                 entry_ref=3738.0))
    assert placed.ok, placed.message
    assert len(fake.orders_store) == 1
    assert fake.fill_pending(placed.ticket, 3738.0)
    assert fake.orders_store == [] and len(fake.positions_store) == 1
    # Price favourable for the short before breakeven modify.
    fake.tick_script.append((3736.76, 3737.0, 60))
    fake._tick_calls = len(fake.tick_script) - 1
    modified = ex.modify_sl(placed.ticket, 3738.0, tp=3707.33)
    assert modified.ok, modified.message
    assert fake.positions_store[0].sl == 3738.0
    partial = ex.close_position(placed.ticket, volume=0.01)
    assert partial.ok, partial.message
    assert fake.positions_store[0].volume == 0.01
    full = ex.close_position(placed.ticket)
    assert full.ok, full.message
    assert fake.positions_store == []


def test_cancel_refusal_leaves_pending_resting():
    fake = _fake()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    placed = ex.place_order(_req(order_kind="limit",
                                 order_price=3738.0,
                                 entry_ref=3738.0))
    assert placed.ok, placed.message
    fake.send_script.append(10018)
    refused = ex.cancel_pending(placed.ticket)
    assert not refused.ok and refused.retcode == 10018
    assert len(fake.orders_store) == 1
    cancelled = ex.cancel_pending(placed.ticket)
    assert cancelled.ok, cancelled.message
    assert fake.orders_store == []


def test_modify_and_close_refusals_leave_state_untouched():
    fake = _fake()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    placed = ex.place_order(_req())
    assert placed.ok, placed.message
    ticket = fake.positions_store[0].ticket
    sl_before = fake.positions_store[0].sl
    fake.send_script.append(10004)
    refused = ex.modify_sl(ticket, 3735.0, tp=3707.33)
    assert not refused.ok
    assert fake.positions_store[0].sl == sl_before
    fake.send_script.append(10019)
    refused_close = ex.close_position(ticket)
    assert not refused_close.ok
    assert len(fake.positions_store) == 1
    closed = ex.close_position(ticket)
    assert closed.ok, closed.message
    assert fake.positions_store == []
