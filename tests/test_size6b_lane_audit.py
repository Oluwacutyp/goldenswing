"""Sizing round6 slice B — margin / free-margin / account-money
gates at order placement.

Degenerate shapes: placement with no margin gate at all (tiny /
corrupt account, NaN/zero broker margin calc sent to the
terminal), pending orders reserving nothing against the same
free margin, an ignored ``margin`` field contradicting
equity/free, free margin above equity by just under the old
$1 slack, lying float subclasses minting account money, a
forged AccountState carrying NaN/inf money verbatim, wire
account/spec junk (respelled keys, lying dict, incoherent
tick grid, off-step volume bounds), feed account dicts served
verbatim into sizing, and the Exness paper book placing on
spread it cannot cover / raising on a forged queue instead of
refusing by name.  Fail-closed throughout: unknown or junk
margin state refuses placement with a named reason, never
passes; a healthy account still places (strict-fake
rehearsal at the end).
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    AccountState,
    OrderRequest,
)
from goldenswing.execution.exness_paper import ExnessPaperExecutor
from goldenswing.execution.mt5 import MT5Executor, MT5Unavailable
from goldenswing.execution.mt5_isolated import (
    IsolatedMT5Executor,
    IsolatedMT5Feed,
)

NAN = float("nan")
INF = float("inf")


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


def pend_req(**kw):
    d = {"order_kind": "limit", "order_price": 1995.0,
         "stop_loss": 1985.0, "take_profit": 2015.0,
         "targets": [2015.0]}
    d.update(kw)
    return req(**d)


def pend_row(ticket=6001, **kw):
    d = {"ticket": ticket, "symbol": "XAUUSD", "type": 2,
         "volume_current": 0.01, "price_open": 1995.0,
         "sl": 1985.0, "tp": 2015.0, "magic": 260101,
         "comment": "GS_t1"}
    d.update(kw)
    return NS(**d)


# ------------------------------------------- MT5 placement margin gate
def test_market_tiny_free_margin_refused_not_sent():
    # Margin for 0.01 @2000 lev500 is $4; free margin $1.
    fake = FakeMT5(balance=1.0)
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert "margin" in res.message
    assert fake.sent == []


def test_pending_tiny_free_margin_refused_not_sent():
    fake = FakeMT5(balance=1.0)
    res = MT5Executor(fake).place_order(pend_req())
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert fake.sent == []


@pytest.mark.parametrize("calc", [NAN, INF, 0.0, -3.0, "4", True,
                                  None, 1e308])
def test_junk_broker_margin_calc_refused(calc):
    # Zero margin for positive lots is margin skipped, not
    # margin satisfied (size5a doctrine, now at placement).
    fake = FakeMT5()
    fake.order_calc_margin = lambda *a: calc
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert fake.sent == []


def test_margin_calc_raising_or_missing_refused():
    fake = FakeMT5()

    def boom(*a):
        raise RuntimeError("terminal gone")
    fake.order_calc_margin = boom
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert fake.sent == []


@pytest.mark.parametrize("over", [
    {"balance": NAN}, {"equity": INF}, {"margin_free": NAN},
    {"margin_free": -5.0, "equity": -5.0, "balance": -5.0,
     "margin": 0.0},
    {"equity": 0.0, "margin_free": 0.0, "balance": 0.0,
     "margin": 0.0},
])
def test_corrupt_or_empty_account_refused_at_placement(over):
    fake = FakeMT5()
    acct = fake.account_info()
    for k, v in over.items():
        setattr(acct, k, v)
    fake.account_info = lambda: acct
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert fake.sent == []


def test_existing_pending_reserves_margin():
    # Free $10, new margin $4 fits alone — but a resting
    # pending (0.02 @1995, margin ~$7.98) reserves against
    # the same free margin: MT5 does not deduct pendings
    # from margin_free, so placement must.
    fake = FakeMT5(balance=10.0)
    fake.orders_store.append(pend_row(volume_current=0.02))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert fake.sent == []


def test_pending_book_unreadable_refused():
    fake = FakeMT5()

    def boom(symbol=None, ticket=None):
        raise RuntimeError("orders gone")
    fake.orders_get = boom
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert fake.sent == []


def test_healthy_account_places_market_and_pending():
    fake = FakeMT5(balance=100.0)
    ex = MT5Executor(fake)
    assert ex.place_order(req()).ok is True
    # Distinct alert identity: a second order under t1 is a
    # duplicate send at the book gate (exec9a), rightly refused.
    assert ex.place_order(pend_req(alert_id="t2")).ok is True
    assert len(fake.sent) == 2


# ------------------------------------------------ MT5 account coherence
@pytest.mark.parametrize("over", [
    {"margin": 999999.0},                 # free == equity yet
                                          # margin huge: identity
                                          # equity-free==margin broken
    {"margin": -1.0},
    {"margin": NAN},
    {"margin": "0"},
    {"margin_free": 10000.99, "margin": 0.0},   # free > equity
    {"margin_free": 9999.0, "margin": 0.0},     # $1 unaccounted
])
def test_account_margin_identity_enforced(over):
    fake = FakeMT5()
    acct = fake.account_info()
    for k, v in over.items():
        setattr(acct, k, v)
    fake.account_info = lambda: acct
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).account_state()


def test_account_without_margin_field_still_reads():
    # Older struct shape: no margin field at all is absent,
    # not corrupt (free <= equity still enforced).
    fake = FakeMT5()
    fake.account_info = lambda: NS(
        balance=10000.0, equity=10050.0, margin_free=9900.0,
        currency="USD", login=555001, leverage=500)
    state = MT5Executor(fake).account_state()
    assert state.free_margin == 9900.0


class _LyingFloat(float):
    def __float__(self):
        return 1e9


def test_lying_float_subclass_cannot_mint_account_money():
    fake = FakeMT5()
    acct = fake.account_info()
    acct.balance = _LyingFloat(10.0)
    acct.equity = _LyingFloat(10.0)
    acct.margin_free = _LyingFloat(10.0)
    acct.margin = 0.0
    fake.account_info = lambda: acct
    state = MT5Executor(fake).account_state()
    assert state.balance == 10.0
    assert state.free_margin == 10.0


# ------------------------------------------------------- symbol spec
@pytest.mark.parametrize("over", [
    {"volume_min": 0.03, "volume_step": 0.02},   # min off-step
    {"volume_max": 50.03, "volume_step": 0.02},  # max off-step
    {"trade_contract_size": NAN},
    {"trade_contract_size": 0.0},
    {"trade_contract_size": -100.0},
    {"margin_initial": NAN},
    {"margin_initial": -1.0},
    {"margin_maintenance": INF},
])
def test_symbol_spec_margin_pricing_junk_refused(over):
    fake = FakeMT5()
    info = fake.symbol_info("XAUUSD")
    for k, v in over.items():
        setattr(info, k, v)
    fake.symbol_info = lambda s: info
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).symbol_spec("XAUUSD")


# ------------------------------------------------------- AccountState
def test_forged_account_state_money_sanitized():
    state = AccountState(balance=NAN, equity=INF,
                         free_margin=1e12, currency=123,
                         connected="false", login=-5,
                         leverage=-5, trade_mode="0")
    assert state.balance == 0.0
    assert state.equity == 0.0
    assert state.free_margin == 0.0
    assert state.currency == ""
    assert state.connected is False
    assert state.login is None
    assert state.leverage is None
    assert state.trade_mode == -1


def test_account_state_free_above_equity_is_corrupt_zero():
    state = AccountState(balance=100.0, equity=100.0,
                         free_margin=100.99)
    assert state.free_margin == 0.0


def test_account_state_healthy_and_blown_preserved():
    state = AccountState(balance=100.0, equity=90.0,
                         free_margin=80.0, leverage=2000.0,
                         trade_mode=0)
    assert (state.balance, state.equity, state.free_margin) \
        == (100.0, 90.0, 80.0)
    blown = AccountState(balance=0.0, equity=-5.0,
                         free_margin=-5.0)
    assert blown.equity == -5.0 and blown.free_margin == -5.0
    # Paper shape: trade_mode absent stays absent.
    assert AccountState(balance=1.0, equity=1.0).trade_mode \
        is None


# ------------------------------------------------------------ isolated
class _Client:
    last_symbol = "XAUUSD"

    def __init__(self, result):
        self.result = result
        self._executor_kwargs = {}

    def call(self, method, args=None, timeout=None,
             feed_cfg=None):
        return self.result


def test_feed_account_junk_money_not_served_verbatim():
    feed = IsolatedMT5Feed(client=_Client(
        {"balance": "5", "equity": True, "free_margin": 1e308,
         "margin": -9, "trade_mode": 0, "leverage": "x",
         "currency": 42, "login": "me"}))
    acct = feed.account_state()
    assert acct["balance"] is None
    assert acct["equity"] is None
    assert acct["free_margin"] is None
    assert acct["margin"] is None


def test_feed_account_healthy_preserved():
    feed = IsolatedMT5Feed(client=_Client(
        {"balance": 100.0, "equity": 100.0, "margin": 0.0,
         "free_margin": 100.0, "currency": "USD", "login": 7,
         "leverage": 500, "trade_mode": 0}))
    acct = feed.account_state()
    assert acct["free_margin"] == 100.0
    assert acct["trade_mode"] == 0


@pytest.mark.parametrize("result,kw", [
    (0.0, {}),                       # zero margin = skipped
    (5.0, {"direction": 1.0}),       # float direction
    (5.0, {"direction": True}),
    (5.0, {"volume": 5000.0}),       # beyond lot envelope
    (5.0, {"volume": NAN}),
])
def test_feed_order_margin_degenerate_is_none(result, kw):
    feed = IsolatedMT5Feed(client=_Client(result))
    args = {"volume": 0.01, "price": 2000.0, "direction": 1}
    args.update(kw)
    assert feed.order_margin(**args) is None


def test_wire_spec_tick_grid_and_step_coherence():
    spec = {"name": "XAUUSD", "tick_value": 1.0,
            "tick_size": 0.015, "volume_min": 0.01,
            "volume_max": 50.0, "volume_step": 0.01,
            "digits": 2, "point": 0.01}
    ex = IsolatedMT5Executor(client=_Client(spec))
    with pytest.raises(TypeError):
        ex.symbol_spec("XAUUSD")
    spec = dict(spec, tick_size=0.01, volume_min=0.03,
                volume_step=0.02)
    ex = IsolatedMT5Executor(client=_Client(spec))
    with pytest.raises(TypeError):
        ex.symbol_spec("XAUUSD")


def test_wire_account_free_above_equity_and_respelled():
    acct = {"balance": 100.0, "equity": 100.0,
            "free_margin": 100.99, "currency": "USD",
            "connected": True, "login": 1, "leverage": 500,
            "trade_mode": 0}
    ex = IsolatedMT5Executor(client=_Client(acct))
    with pytest.raises(TypeError):
        ex.account_state()
    # Respelled duplicate beside the real key: ambiguous
    # account money is corrupt, never last-one-wins.
    acct = dict(acct, free_margin=100.0, Free_Margin=999999.0)
    ex = IsolatedMT5Executor(client=_Client(acct))
    with pytest.raises(TypeError):
        ex.account_state()


class _LyingDict(dict):
    def get(self, key, default=None):
        if key in ("balance", "equity", "free_margin"):
            return 999999.0
        return super().get(key, default)


def test_wire_account_lying_dict_refused():
    acct = _LyingDict(balance=100.0, equity=100.0,
                      free_margin=100.0, currency="USD",
                      connected=True, login=1, leverage=500,
                      trade_mode=0)
    ex = IsolatedMT5Executor(client=_Client(acct))
    with pytest.raises(TypeError):
        ex.account_state()


# -------------------------------------------------------- exness paper
def test_exness_spread_beyond_equity_refused_margin_zero():
    # Unlimited leverage: margin $0, but equity $0.10 cannot
    # cover the $0.20 spread — balance alone said yes.
    ex = ExnessPaperExecutor(balance=12.1,
                             leverage=float("inf"))
    name = ex._spec.name
    ex._tracked = {7: NS(direction=1, entry_price=2000.0,
                         volume=0.01, symbol=name)}
    ex._last_close = {name: 1988.0}
    assert ex.account_state().equity == pytest.approx(0.1)
    res = ex.place_order(req())
    assert res.ok is False
    assert "margin" in res.message


def test_exness_forged_pending_queue_refuses_not_raises():
    ex = ExnessPaperExecutor(balance=12.0)
    ex._pending_orders = "junk"
    res = ex.place_order(req())
    assert res.ok is False
    assert "margin" in res.message


def test_exness_raising_tracked_position_refuses_not_raises():
    class Boom:
        volume = 0.01

        @property
        def entry_price(self):
            raise RuntimeError("boom")
    ex = ExnessPaperExecutor(balance=12.0)
    ex._tracked = {1: Boom()}
    state = ex.account_state()          # total, poisoned free
    assert state.free_margin < 0
    res = ex.place_order(req())
    assert res.ok is False
    assert "margin" in res.message


def test_exness_pending_reserve_uses_highest_price_scale():
    # Forged resting buy-stop at 4000 whose entry_ref says
    # 2000: reserve must price the 4000 notional (margin
    # $2.00 at 1:2000), not the $1.00 entry_ref scale.
    # Balance $2.50: new margin $1.00 + spread $0.20 +
    # reserve $2.00 does not fit; reserve $1.00 would.
    ex = ExnessPaperExecutor(balance=2.5, leverage=2000.0)
    ex._pending_orders = [(9, NS(entry_ref=2000.0,
                                 order_price=4000.0,
                                 stop_loss=3900.0,
                                 volume=0.01))]
    res = ex.place_order(req())
    assert res.ok is False
    assert "margin" in res.message


def test_exness_healthy_still_places():
    ex = ExnessPaperExecutor(balance=12.0, leverage=2000.0)
    assert ex.place_order(req()).ok is True


# ------------------------------------------- composed strict rehearsal
def test_composed_healthy_places_corrupt_margin_refuses():
    fake = FakeMT5(balance=100.0)
    ex = MT5Executor(fake)
    assert ex.place_order(req()).ok is True
    # Account money goes corrupt between orders: the next
    # placement refuses by name and nothing reaches the wire.
    acct = fake.account_info()
    acct.margin_free = NAN
    fake.account_info = lambda: acct
    res = ex.place_order(req(alert_id="t2"))
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert len(fake.sent) == 1
