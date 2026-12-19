"""Sizing round7 slice B — margin gates, deeper degenerate shapes.

Round6 added the placement margin gate, pending reservation and
the account identity.  This round goes after what still slipped:
epsilon/denormal broker margin (margin skipped in miniature),
flat margin that does not scale with volume, margin far below
the leverage/contract-implied number, TOCTOU flips between the
gate's reads and the send (account drains, a pending appears,
the login changes, account properties flip), respelled
duplicate account attributes, incoherent pending
volume_initial/volume_current, junk leverage shapes minting
zero margin in the Exness paper book (stored -inf, lying
__float__, mutated str leverage raising out of place_order),
duplicate pending tickets reserving/filling twice, acceptance
order_margin coercing junk, and sizing envelopes (balance /
price / volume-rule / tick-ratio forgeries) minting max lots.
Fail-closed throughout: named refusal, never unmargined; the
honest order still places and its reservation releases exactly
once (composed rehearsal at the end).
"""
from __future__ import annotations

import math
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.acceptance import _ReplayFeed
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import (
    ExnessPaperExecutor,
    margin_required,
)
from goldenswing.execution.mt5 import MT5Executor, MT5Unavailable
from goldenswing.execution.mt5_isolated import IsolatedMT5Feed
from goldenswing.execution.risk import SymbolSpec, gold_spec, size_position

NAN = float("nan")
INF = float("inf")


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


def pend_row(ticket=6001, **kw):
    d = {"ticket": ticket, "symbol": "XAUUSD", "type": 2,
         "volume_current": 0.01, "price_open": 1995.0,
         "sl": 1985.0, "tp": 2015.0, "magic": 260101,
         "comment": "GS_resting"}  # not the t1 thesis (exec9a duplicate gate)
    d.update(kw)
    return NS(**d)


def assert_margin_refused(fake, res):
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert "margin" in res.message
    assert fake.sent == []


# ------------------------------------- epsilon / flat / lying margin calc
@pytest.mark.parametrize("calc", [5e-324, 1e-12, 0.001, 0.009])
def test_epsilon_broker_margin_is_margin_skipped(calc):
    # Sub-cent margin for 0.01 lots @2000 on a $0.02 account
    # placed: zero margin in miniature is still skipped.
    fake = FakeMT5(balance=0.02)
    fake.order_calc_margin = lambda *a: calc
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_flat_margin_not_scaling_with_volume_refused():
    # $4 margin whether 0.01 or 1.0 lots: the calc is lying
    # about volume, so the 1-lot order was margined as 0.01.
    fake = FakeMT5(balance=5.0)
    fake.order_calc_margin = lambda *a: 4.0
    assert_margin_refused(
        fake, MT5Executor(fake).place_order(req(volume=1.0)))


def test_margin_far_below_leverage_implied_refused():
    # Contract 100, leverage 500, 0.01 @2000.30 implies ~$4.00;
    # a proportional-but-tiny calc ($0.02, scales cleanly) is
    # implied leverage 100k on a 1:500 account — unmargined.
    fake = FakeMT5(balance=100.0)
    info = fake.symbol_info("XAUUSD")
    info.name = "XAUUSD"
    info.trade_contract_size = 100.0
    info.margin_initial = 0.0
    fake.symbol_info = lambda s: info
    fake.order_calc_margin = lambda t, s, v, p: v * 2.0
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_margin_initial_fixed_rate_is_the_implied_number():
    # margin_initial > 0 is the broker's fixed per-lot margin:
    # $2/lot x 0.01 = $0.02 is honest there, not a lie.
    fake = FakeMT5(balance=100.0)
    info = fake.symbol_info("XAUUSD")
    info.name = "XAUUSD"
    info.trade_contract_size = 100.0
    info.margin_initial = 2.0
    fake.symbol_info = lambda s: info
    fake.order_calc_margin = lambda t, s, v, p: v * 2.0
    assert MT5Executor(fake).place_order(req()).ok is True


def test_foreign_symbol_info_pricing_margin_refused():
    # symbol_info answering EURUSD facts for XAUUSD: the
    # margin basis is a foreign symbol's, never trusted.
    fake = FakeMT5(balance=100.0)
    info = fake.symbol_info("XAUUSD")
    info.name = "EURUSD"
    info.trade_contract_size = 100.0
    info.margin_initial = 0.0
    fake.symbol_info = lambda s: info
    ex = MT5Executor(fake)
    assert ex._broker_margin("XAUUSD", 1, 0.01, 2000.0,
                             leverage=500) is None
    res = ex.place_order(req())
    assert res.ok is False and fake.sent == []


@pytest.mark.parametrize("lev", [0, -500, INF, "2000", True, 10 ** 9])
def test_junk_leverage_with_tiny_margin_refused(lev):
    # Junk leverage degrades to None in account_state (pinned),
    # but it must not license a tiny calc margin at placement.
    fake = FakeMT5(balance=0.02)
    acct = fake.account_info()
    acct.leverage = lev
    fake.account_info = lambda: acct
    fake.order_calc_margin = lambda *a: 0.001
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


# ---------------------------------------------------------- TOCTOU flips
def test_account_draining_during_gate_refused():
    # Equity/free were $100 at the gate's account read and
    # $0.50 by the pending-book read: the stale snapshot sent.
    fake = FakeMT5(balance=100.0)
    orig = fake.orders_get

    def draining(symbol=None, ticket=None):
        fake.balance = fake.equity = 0.5
        return orig(symbol=symbol, ticket=ticket)
    fake.orders_get = draining
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_pending_appearing_during_gate_refused():
    # A 0.02 pending appears while the resting book's margin
    # is being priced; free $10 cannot carry it + the new $4.
    fake = FakeMT5(balance=10.0)
    fake.orders_store.append(pend_row())
    orig = fake.order_calc_margin
    calls = [0]

    def sneaky(*a):
        calls[0] += 1
        if calls[0] == 2:
            fake.orders_store.append(
                pend_row(ticket=6002, volume_current=0.02))
        return orig(*a)
    fake.order_calc_margin = sneaky
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_login_flip_during_gate_refused():
    # The account judged is not the account that would send.
    fake = FakeMT5(balance=100.0)
    state = {"login": 111}

    def acct():
        return NS(balance=100.0, equity=100.0, margin=0.0,
                  margin_free=100.0, currency="USD",
                  login=state["login"], leverage=500,
                  trade_mode=0)
    fake.account_info = acct
    orig = fake.orders_get

    def flip(symbol=None, ticket=None):
        state["login"] = 222
        return orig(symbol=symbol, ticket=ticket)
    fake.orders_get = flip
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_flipping_account_property_refused():
    # equity/margin_free alternate $100 / $0.50 per read; the
    # first coherent-looking snapshot must not be the verdict.
    class Flip:
        def __init__(self):
            self.n = 0
            self.balance = 100.0
            self.margin = 0.0
            self.currency = "USD"
            self.login = 1
            self.leverage = 500
            self.trade_mode = 0

        @property
        def equity(self):
            self.n += 1
            return 100.0 if self.n % 2 else 0.5

        @property
        def margin_free(self):
            return 100.0 if self.n % 2 else 0.5
    fake = FakeMT5()
    fake.account_info = lambda: Flip()
    # One Flip per call would reset the alternation; share it.
    flip = Flip()
    fake.account_info = lambda: flip
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_margin_calc_flipping_between_reads_refused():
    # First calc says $0.02 (scales), later calcs say the
    # honest $4.00 the $1 account cannot carry.
    fake = FakeMT5(balance=1.0)
    orig = fake.order_calc_margin
    calls = [0]

    def flip(t, s, v, p):
        calls[0] += 1
        return v * 2.0 if calls[0] <= 2 else orig(t, s, v, p)
    fake.order_calc_margin = flip
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


# ------------------------------------------- account object / pending book
@pytest.mark.parametrize("alias", ["free_margin", "Margin_Free",
                                   "margin-free", "equity\u200b",
                                   "\uff45quity", "Leverage"])
def test_respelled_duplicate_account_attr_refused(alias):
    # A second spelling of a money/identity field beside the
    # canonical one is ambiguous account money (wire dicts
    # already refuse this; the struct object did not).
    fake = FakeMT5(balance=100.0)
    acct = fake.account_info()
    setattr(acct, alias, 999999.0)
    fake.account_info = lambda: acct
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).account_state()


@pytest.mark.parametrize("initial,current", [(0.01, 0.02),
                                             (-1.0, 0.01),
                                             (NAN, 0.01),
                                             ("5", 0.01),
                                             (0.0, 0.01)])
def test_pending_volume_initial_incoherent_refused(initial, current):
    # volume_current is what reservation prices; a row whose
    # initial/current disagree (or initial is junk) is a
    # corrupt book — reserve must not price the small number.
    fake = FakeMT5(balance=100.0)
    fake.orders_store.append(pend_row(
        volume_current=current, volume_initial=initial))
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_pending_partially_filled_reserves_remaining():
    # initial 0.02, current 0.01 (half filled, filled part's
    # margin already out of free): reserve prices remaining.
    fake = FakeMT5(balance=10.0)
    fake.orders_store.append(pend_row(
        volume_current=0.01, volume_initial=0.02))
    assert MT5Executor(fake).place_order(req()).ok is True


def test_opposite_pending_reserves_full_hedging():
    # Hedging: a resting SELL pending does not net against a
    # new BUY — both carry margin.  Free $10, reserve ~$8,
    # new ~$4: refused, never netted to a free pass.
    fake = FakeMT5(balance=10.0)
    fake.orders_store.append(pend_row(
        type=3, price_open=2005.0, sl=2015.0, tp=1985.0,
        volume_current=0.02))
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_margin_calc_prices_exact_symbols_sent():
    # The calc must price the symbol that will be sent, and a
    # resting XAUUSDm pending under its own name — never a
    # respelled/foreign stand-in.
    fake = FakeMT5(balance=100.0, symbols=["XAUUSD", "XAUUSDm"])
    fake.orders_store.append(pend_row(symbol="XAUUSDm"))
    seen = []
    orig = fake.order_calc_margin

    def spy(t, s, v, p):
        seen.append(s)
        return orig(t, s, v, p)
    fake.order_calc_margin = spy
    res = MT5Executor(fake).place_order(req(symbol="XAUUSDm"))
    assert res.ok is True
    assert fake.sent[0]["symbol"] == "XAUUSDm"
    assert set(seen) == {"XAUUSDm"}


def test_mt5_margin_boundary_nextafter():
    # Margin at ask 2000.30 is $4.0006; free exactly that
    # places, one ulp below refuses.
    margin = 0.01 * 100.0 * 2000.30 / 500.0
    fake = FakeMT5(balance=margin)
    assert MT5Executor(fake).place_order(req()).ok is True
    fake = FakeMT5(balance=math.nextafter(margin, 0.0))
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


# ------------------------------------------------------------- isolated
class _Client:
    last_symbol = "XAUUSD"

    def __init__(self, result):
        self.result = result
        self._executor_kwargs = {}

    def call(self, method, args=None, timeout=None, feed_cfg=None):
        if callable(self.result):
            return self.result(args)
        return self.result


@pytest.mark.parametrize("result,kw", [
    (5e-324, {}), (1e-12, {}), (0.009, {}),
    (4.0, {"volume": 5e-324}), (4.0, {"volume": 1e-12}),
])
def test_isolated_order_margin_epsilon_is_none(result, kw):
    feed = IsolatedMT5Feed(client=_Client(result))
    args = {"volume": 0.01, "price": 2000.0, "direction": 1}
    args.update(kw)
    assert feed.order_margin(**args) is None


def test_isolated_order_margin_flat_not_scaling_is_none():
    feed = IsolatedMT5Feed(client=_Client(4.0))
    assert feed.order_margin(volume=0.01, price=2000.0,
                             direction=1) is None


def test_isolated_order_margin_honest_scaling_passes():
    feed = IsolatedMT5Feed(client=_Client(
        lambda a: a["volume"] * 100.0 * a["price"] / 500.0))
    assert feed.order_margin(volume=0.01, price=2000.0,
                             direction=1) == pytest.approx(4.0)


def test_isolated_order_margin_raising_worker_is_none():
    def boom(args):
        raise RuntimeError("worker gone")
    feed = IsolatedMT5Feed(client=_Client(boom))
    assert feed.order_margin(volume=0.01, price=2000.0,
                             direction=1) is None


# ------------------------------------------------------------ acceptance
@pytest.mark.parametrize("kw", [
    {"volume": -0.01, "price": 2000.0, "direction": 1},
    {"volume": "0.01", "price": 2000.0, "direction": 1},
    {"volume": True, "price": 2000.0, "direction": 0},
    {"volume": 0.01, "price": NAN, "direction": 1},
    {"volume": 1e308, "price": 1e308, "direction": 1},
    {"volume": 5e-324, "price": 2000.0, "direction": 1},
    {"volume": 0.01, "price": 2000.0, "direction": True},
    {"volume": 0.01, "price": -2000.0, "direction": -1},
])
def test_acceptance_order_margin_junk_is_none(kw):
    assert _ReplayFeed({}, {}).order_margin(**kw) is None


def test_acceptance_order_margin_honest():
    assert _ReplayFeed({}, {}).order_margin(
        volume=0.01, price=2000.0, direction=1) == pytest.approx(4.0)


# ---------------------------------------------------------------- exness
class _LyingFloat(float):
    def __float__(self):
        return INF


def test_margin_required_lying_or_negative_inf_leverage():
    # Stored 2000 claiming inf minted $0 margin; stored -inf
    # read as unlimited.  Only stored +inf is unlimited.
    assert margin_required(2000.0, 1.0,
                           leverage=_LyingFloat(2000.0)) \
        == pytest.approx(1.0)
    assert margin_required(2000.0, 1.0, leverage=-INF) >= 1e18
    assert margin_required(2000.0, 1.0, leverage=INF) == 0.0


@pytest.mark.parametrize("entry,oz", [(5e-324, 1.0), (2000.0, 5e-324),
                                      (1e308, 1.0), (2000.0, 1e308)])
def test_margin_required_epsilon_or_absurd_inputs(entry, oz):
    assert margin_required(entry, oz, leverage=2000.0) >= 1e18


@pytest.mark.parametrize("lev", [-INF, -2000.0, 0.0, "2000", True,
                                 NAN])
def test_exness_mutated_junk_leverage_refuses_named(lev):
    ex = ExnessPaperExecutor(balance=12.0, leverage=2000.0)
    ex._leverage = lev
    res = ex.place_order(req())          # must not raise
    assert res.ok is False
    assert "margin" in res.message


def test_exness_margin_spread_boundary_nextafter():
    # Margin $1.00 + spread $0.20: free exactly $1.20 places,
    # one ulp below refuses.
    ex = ExnessPaperExecutor(balance=1.2, leverage=2000.0)
    assert ex.place_order(req()).ok is True
    ex = ExnessPaperExecutor(
        balance=math.nextafter(1.2, 0.0), leverage=2000.0)
    res = ex.place_order(req())
    assert res.ok is False
    assert "margin" in res.message


def test_exness_duplicate_pending_ticket_reserves_once():
    # Same ticket twice in the queue is one order: reserve
    # once (max of the copies), not double-counted.
    ex = ExnessPaperExecutor(balance=2.5, leverage=2000.0)
    # Paper never rests limit orders (exec9b); a market
    # order queues pending until the next bar — the same
    # reservation/fill book these tests judge.
    pend = req(stop_loss=1985.0, take_profit=2015.0,
               targets=[2015.0])
    assert ex.place_order(pend).ok is True
    ex._pending_orders.append(ex._pending_orders[0])
    # Free 2.5 - reserve 1.0 = 1.5 >= margin 1.0 + spread 0.2.
    assert ex.place_order(req(alert_id="t2")).ok is True


def test_exness_duplicate_pending_fills_once():
    ex = ExnessPaperExecutor(balance=12.0, leverage=2000.0)
    # Paper never rests limit orders (exec9b); a market
    # order queues pending until the next bar — the same
    # reservation/fill book these tests judge.
    pend = req(stop_loss=1985.0, take_profit=2015.0,
               targets=[2015.0])
    assert ex.place_order(pend).ok is True
    ex._pending_orders.append(ex._pending_orders[0])
    events = ex.advance({"index": 1, "open": 2000.0,
                         "high": 2001.0, "low": 1999.0,
                         "close": 2000.0})
    fills = [e for e in events if e.get("kind") == "fill"]
    assert len(fills) == 1
    assert len(ex._tracked) == 1


def test_exness_junk_pending_ticket_refuses_named():
    ex = ExnessPaperExecutor(balance=12.0, leverage=2000.0)
    ex._pending_orders = [("x", req())]
    res = ex.place_order(req(alert_id="t2"))
    assert res.ok is False
    assert "margin" in res.message


def test_exness_blown_or_negative_equity_refused():
    for bal in (0.0, -5.0):
        ex = ExnessPaperExecutor(balance=12.0, leverage=2000.0)
        ex._balance = bal
        assert ex.place_order(req()).ok is False


# ------------------------------------------------------------------ risk
def test_size_position_balance_and_price_envelopes():
    spec = gold_spec()
    for kw in ({"balance": 1e16}, {"balance": 1e308},
               {"entry": 1e12, "stop": 1e12 - 10.0}):
        args = {"balance": 10000.0, "risk_pct": 0.01,
                "entry": 2000.0, "stop": 1990.0, "spec": spec}
        args.update(kw)
        out = size_position(**args)
        assert out.lots == 0.0 and out.reason


def test_size_position_volume_rule_forgery():
    tiny = SymbolSpec(name="X", tick_value=1.0, tick_size=0.01,
                      volume_min=1e-12, volume_max=50.0,
                      volume_step=1e-12)
    out = size_position(balance=10000.0, risk_pct=0.01,
                        entry=2000.0, stop=1990.0, spec=tiny)
    assert out.lots == 0.0 and out.reason
    huge = SymbolSpec(name="X", tick_value=1.0, tick_size=0.01,
                      volume_min=0.01, volume_max=1e9,
                      volume_step=0.01)
    out = size_position(balance=1e12, risk_pct=0.25,
                        entry=2000.0, stop=1990.0, spec=huge)
    assert out.lots == 0.0 and out.reason


def test_size_position_tick_ratio_forgery():
    # tick_value epsilon: per-lot risk ~0, raw size capped at
    # volume_max on forged tick economics.
    spec = SymbolSpec(name="X", tick_value=1e-12, tick_size=0.01,
                      volume_min=0.01, volume_max=50.0,
                      volume_step=0.01)
    out = size_position(balance=10000.0, risk_pct=0.01,
                        entry=2000.0, stop=1990.0, spec=spec)
    assert out.lots == 0.0 and out.reason
    assert spec.risk_per_lot(10.0) == 0.0


def test_risk_per_lot_subtick_and_honest():
    spec = gold_spec()
    assert spec.risk_per_lot(0.001) == 0.0    # below one tick
    assert spec.risk_per_lot(10.0) == pytest.approx(1000.0)


# ------------------------------------------------- composed strict rehearsal
def test_composed_honest_places_forged_twin_refused():
    fake = FakeMT5(balance=100.0)
    ex = MT5Executor(fake)
    assert ex.place_order(req()).ok is True
    # Forged twin: same order, calc margin collapses to
    # epsilon — refused by name, nothing reaches the wire.
    fake.order_calc_margin = lambda *a: 5e-324
    res = ex.place_order(req(alert_id="t2"))
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert len(fake.sent) == 1


def test_composed_reservation_released_exactly_once():
    # Exness: pending reserves, blocks the twin, fills on the
    # bar, and the reservation is gone exactly once — the
    # next order is judged against free margin alone.
    ex = ExnessPaperExecutor(balance=2.5, leverage=2000.0)
    # Paper never rests limit orders (exec9b); a market
    # order queues pending until the next bar — the same
    # reservation/fill book these tests judge.
    pend = req(stop_loss=1985.0, take_profit=2015.0,
               targets=[2015.0])
    assert ex.place_order(pend).ok is True
    twin = req(alert_id="t2", stop_loss=1985.0,
               take_profit=2015.0, targets=[2015.0])
    # Reserve $1.00 + new margin $1.00 + spread $0.20 > $2.50?
    # No: 2.20 <= 2.50 — use a third to prove the block.
    assert ex.place_order(twin).ok is True
    third = req(alert_id="t3")
    res = ex.place_order(third)
    assert res.ok is False
    assert "margin" in res.message
    events = ex.advance({"index": 1, "open": 2000.0,
                         "high": 2001.0, "low": 1999.0,
                         "close": 2000.0})
    assert len([e for e in events
                if e.get("kind") == "fill"]) == 2
    assert ex._pending_orders == []
    # Both filled: used margin 2 x $1.00 against ~$2.30 equity
    # (spread paid) — a further order still refuses, now on
    # used margin, proving release did not mint free margin.
    res = ex.place_order(req(alert_id="t4"))
    assert res.ok is False
    assert "margin" in res.message
