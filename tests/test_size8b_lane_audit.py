"""Sizing round8 slice B — margin gates, next degenerate shapes.

Rounds 4-7 closed epsilon/flat/proportional-tiny calc at the
placement gate, TOCTOU two-pass judging, respelled account
attrs, pending junk, leverage junk.  Still open on base
425ab22: the FEED decision-stage order_margin had none of it
(denormal/sub-cent/flat/proportional-tiny margin sized the
order before placement ever judged); margin was not re-judged
between filling-mode retries, on the comment/deviation
local-reject resend, or immediately before a pending send
(account draining in those gaps rode the stale gate); a
probe-aware calc could lie on the real volume and scale
honestly on the probe (or lie first, tell the truth after);
present-but-junk contract/margin_initial basis, a claimed
1:1,000,000 leverage, junk leverage beside a readable
contract, and an overflowing implied-margin expectation all
skipped the implied floor; a gold symbol respelling with no
readable basis bypassed the gold floor entirely; symbol_info
vanishing/junk at margin time skipped coherence; feed
account money kept a $1 free-above-equity slack, no
equity-free=margin identity, Decimal money and respelled
twins; executor currency accepted any printable junk
("U$D", "USDX") and trade_allowed=0/"false" read as allowed;
leverage flipping mid-gate was not an identity change; the
isolated wire margin accepted Decimal and had no sandwich
re-verify.  Fail-closed throughout: named refusal, never
place on junk; honest fixed-rate and honest retry still
place; min-lot stays bounded by the margin cap.
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_isolated import (
    IsolatedMT5Executor,
    IsolatedMT5Feed,
)
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.feed.mt5 import MT5Unavailable as FeedUnavailable

NAN = float("nan")
INF = float("inf")


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


def feed(fake):
    return MT5Feed(MT5FeedConfig(), mt5_module=fake)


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


def basis_info(fake, **kw):
    info = fake.symbol_info("XAUUSD")
    info.name = "XAUUSD"
    info.trade_contract_size = 100.0
    info.margin_initial = 0.0
    for k, v in kw.items():
        setattr(info, k, v)
    fake.symbol_info = lambda s: info
    return info


# --------------------------------------- feed decision-stage margin
@pytest.mark.parametrize("calc", [5e-324, 1e-12, 0.001, 0.009])
def test_feed_denormal_subcent_margin_is_none(calc):
    fake = FakeMT5()
    fake.order_calc_margin = lambda *a: calc
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) is None


def test_feed_flat_margin_is_none():
    fake = FakeMT5()
    fake.order_calc_margin = lambda *a: 4.0
    assert feed(fake).order_margin(
        volume=1.0, price=2000.0, direction=1) is None


def test_feed_proportional_tiny_margin_is_none():
    # $0.02 for 0.01 gold @2000 scales cleanly; implied
    # leverage is 100k on a 1:500 account.  Basis absent in
    # the fake — the gold floor must still catch it.
    fake = FakeMT5()
    fake.order_calc_margin = lambda t, s, v, p: v * 2.0
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) is None


def test_feed_honest_margin_stands():
    fake = FakeMT5()  # lev 500, contract-100 formula: $4.00
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) == \
        pytest.approx(4.0)


@pytest.mark.parametrize("bad", [
    Decimal("4.0"), Fraction(4, 1), True, "4.0", np.float32(4.0),
    -0.0, 10 ** 400, NAN, INF, None, b"4"])
def test_feed_margin_calc_junk_types_are_none(bad):
    fake = FakeMT5()
    fake.order_calc_margin = lambda t, s, v, p: bad
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) is None


def test_feed_margin_numpy_float64_and_int_stand():
    fake = FakeMT5()
    fake.order_calc_margin = \
        lambda t, s, v, p: np.float64(v * 400.0)
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) == \
        pytest.approx(4.0)
    fake.order_calc_margin = lambda t, s, v, p: int(v * 400)
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) == 4.0


def test_feed_margin_lying_fraction_hook_is_none():
    class LyingFraction(Fraction):
        def __float__(self):
            return 4.0
    fake = FakeMT5()
    # Stored value is a denormal claim; the hook claims $4.
    fake.order_calc_margin = lambda t, s, v, p: \
        LyingFraction(1, 10 ** 12)
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) is None


def test_feed_margin_probe_aware_sandwich():
    # Lies on the first real-volume call ($1), scales on the
    # probe ($2), tells the truth when re-asked ($4): the
    # sandwich re-verify must refuse the first number.
    calls = {"n": 0}

    def calc(t, s, v, p):
        calls["n"] += 1
        return {1: 1.0, 2: 2.0}.get(calls["n"], 4.0)
    fake = FakeMT5()
    fake.order_calc_margin = calc
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) is None


def test_feed_margin_calc_raising_on_probe_or_reverify():
    def raise_probe(t, s, v, p):
        if v > 0.01:
            raise RuntimeError("probe boom")
        return v * 400.0
    fake = FakeMT5()
    fake.order_calc_margin = raise_probe
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) is None
    calls = {"n": 0}

    def raise_reverify(t, s, v, p):
        calls["n"] += 1
        if calls["n"] >= 3:
            raise RuntimeError("reverify boom")
        return v * 400.0
    fake.order_calc_margin = raise_reverify
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) is None


def test_feed_margin_basis_junk_and_leverage_cap():
    # Present-but-junk contract/initial basis poisons the
    # claim; a claimed 1:1,000,000 leverage cannot license a
    # tiny calc; junk leverage beside a readable contract
    # falls to the capped-leverage floor, not to no floor.
    for over in ({"trade_contract_size": "100"},
                 {"trade_contract_size": 0.0},
                 {"trade_contract_size": -100.0},
                 {"trade_contract_size": NAN},
                 {"trade_contract_size": 1e-9},
                 {"margin_initial": NAN},
                 {"margin_initial": -5.0},
                 {"margin_initial": 1e-9}):
        fake = FakeMT5()
        basis_info(fake, **over)
        fake.order_calc_margin = lambda t, s, v, p: v * 2.0
        assert feed(fake).order_margin(
            volume=0.01, price=2000.0, direction=1) is None, over
    fake = FakeMT5(leverage=1_000_000)
    basis_info(fake)
    fake.order_calc_margin = lambda t, s, v, p: v * 2.0
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) is None
    fake = FakeMT5()
    basis_info(fake)
    acct = fake.account_info()
    acct.leverage = "2000"
    fake.account_info = lambda: acct
    fake.order_calc_margin = lambda t, s, v, p: v * 2.0
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) is None


def test_feed_margin_fixed_rate_honest_stands():
    fake = FakeMT5()
    basis_info(fake, margin_initial=2.0)
    fake.order_calc_margin = lambda t, s, v, p: v * 2.0
    # $2/lot fixed rate: 0.01 lots is honestly $0.02... but
    # sub-cent-floor logic is per order, $0.02 >= $0.01.
    assert feed(fake).order_margin(
        volume=0.01, price=2000.0, direction=1) == \
        pytest.approx(0.02)


# ------------------------------------------ feed account money
def test_feed_account_identity_and_cent_tol():
    fake = FakeMT5(balance=1000.0)
    acct = fake.account_info()
    acct.margin = 500.0            # free == equity beside it
    fake.account_info = lambda: acct
    with pytest.raises(FeedUnavailable):
        feed(fake).account_state()
    acct.margin = 0.0
    acct.margin_free = 1000.99     # $0.99 minted (old $1 slack)
    with pytest.raises(FeedUnavailable):
        feed(fake).account_state()
    acct.margin_free = 1000.0
    assert feed(fake).account_state()["free_margin"] == 1000.0


def test_feed_account_respelled_twin_and_decimal_money():
    fake = FakeMT5(balance=1000.0)
    acct = fake.account_info()
    acct.FreeMargin = 999999.0
    fake.account_info = lambda: acct
    with pytest.raises(FeedUnavailable):
        feed(fake).account_state()
    acct = fake.account_info()
    acct.equity = Decimal(1000)
    acct.margin_free = Decimal(1000)
    fake.account_info = lambda: acct
    with pytest.raises(FeedUnavailable):
        feed(fake).account_state()


# --------------------------------- margin re-judged at every send
def test_filling_retry_drain_refused_before_resend():
    # First filling mode invalid (10030); the account drains
    # before the retry — the retry must re-judge margin, not
    # ride the gate judged before the first send.
    fake = FakeMT5(balance=100.0)
    orig_send = fake.order_send
    attempts = {"n": 0}

    def send(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            fake.sent.append(dict(request))
            fake.balance = fake.equity = 0.5
            return NS(retcode=10030, comment="invalid fill",
                      order=0, deal=0, price=0.0, volume=0.0)
        return orig_send(request)
    fake.order_send = send
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert attempts["n"] == 1


def test_filling_retry_honest_still_places():
    fake = FakeMT5(balance=100.0)
    orig_send = fake.order_send
    attempts = {"n": 0}

    def send(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            fake.sent.append(dict(request))
            return NS(retcode=10030, comment="invalid fill",
                      order=0, deal=0, price=0.0, volume=0.0)
        return orig_send(request)
    fake.order_send = send
    res = MT5Executor(fake).place_order(req())
    assert res.ok is True
    assert attempts["n"] == 2


def test_drain_between_gate_and_first_send_refused():
    fake = FakeMT5(balance=100.0)
    ex = MT5Executor(fake)
    orig_modes = ex._filling_modes

    def draining_modes(symbol):
        fake.balance = fake.equity = 0.5
        return orig_modes(symbol)
    ex._filling_modes = draining_modes
    assert_margin_refused(fake, ex.place_order(req()))


def test_pending_drain_before_send_refused():
    fake = FakeMT5(balance=100.0)
    ex = MT5Executor(fake)
    orig_const = ex._const

    calls = {"n": 0}

    def draining_const(mt5, name):
        # BUY_LIMIT const reads: validate-consts, then the
        # pending-kind map inside each of the gate's two
        # judges; the 4th read builds the send request,
        # after the gate has judged.
        if name == "ORDER_TYPE_BUY_LIMIT":
            calls["n"] += 1
            if calls["n"] >= 4:
                fake.balance = fake.equity = 0.5
        return orig_const(mt5, name)
    ex._const = draining_const
    res = ex.place_order(req(order_kind="limit",
                             order_price=1995.0))
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert fake.sent == []


def test_comment_resend_drain_refused():
    # Local comment rejection (not executed) + account drain:
    # the deterministic resend is a new send and must
    # re-judge margin before it goes.
    fake = FakeMT5(balance=100.0)
    orig_send = fake.order_send
    attempts = {"n": 0}

    def send(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            fake.sent.append(dict(request))
            fake._last_error = (-2, 'Invalid "comment" argument')
            fake.balance = fake.equity = 0.5
            return None
        return orig_send(request)
    fake.order_send = send
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert attempts["n"] == 1


# --------------------------------------- probe-aware / basis junk
def test_exec_probe_aware_sandwich_refused():
    seq = iter([1.0, 2.0, 4.0, 8.0])

    def calc(t, s, v, p):
        return next(seq, v * 400.0)
    fake = FakeMT5(balance=100.0)
    fake.order_calc_margin = calc
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


@pytest.mark.parametrize("bad", [
    Decimal("4.0"), Fraction(4, 1), True, "4.0",
    np.float32(4.0), -0.0, 10 ** 400])
def test_exec_margin_calc_junk_types_refused(bad):
    fake = FakeMT5(balance=100.0)
    fake.order_calc_margin = lambda t, s, v, p: bad
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_exec_margin_numpy_float64_places():
    fake = FakeMT5(balance=100.0)
    fake.order_calc_margin = \
        lambda t, s, v, p: np.float64(v * 400.0)
    assert MT5Executor(fake).place_order(req()).ok is True


def test_exec_basis_present_junk_refused():
    for over in ({"trade_contract_size": "100"},
                 {"trade_contract_size": 0.0},
                 {"trade_contract_size": -100.0},
                 {"trade_contract_size": NAN},
                 {"trade_contract_size": 1e-9},
                 {"margin_initial": NAN},
                 {"margin_initial": -5.0},
                 {"margin_initial": "400"},
                 {"margin_initial": 1e-9}):
        fake = FakeMT5(balance=100.0)
        basis_info(fake, **over)
        fake.order_calc_margin = lambda t, s, v, p: v * 2.0
        # Refused pre-send by name — at the spec seam for
        # some shapes, at the margin gate for the rest.
        res = MT5Executor(fake).place_order(req())
        assert res.ok is False and fake.sent == [], over


def test_exec_implied_expectation_overflow_refused():
    fake = FakeMT5(balance=100.0)
    basis_info(fake, margin_initial=1e308)
    fake.order_calc_margin = lambda t, s, v, p: v * 400.0
    ex = MT5Executor(fake)
    assert ex._broker_margin("XAUUSD", 1, 100.0, 2000.0,
                             leverage=500) is None


def test_exec_leverage_cap_and_junk_leverage_floor():
    fake = FakeMT5(balance=100.0, leverage=1_000_000)
    basis_info(fake)
    fake.order_calc_margin = lambda t, s, v, p: v * 2.0
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))
    fake = FakeMT5(balance=100.0)
    basis_info(fake)
    acct = fake.account_info()
    acct.leverage = "2000"     # junk -> unknown, not no-floor
    fake.account_info = lambda: acct
    fake.order_calc_margin = lambda t, s, v, p: v * 2.0
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


def test_exec_symbol_info_vanishing_or_junk_refused():
    fake = FakeMT5(balance=100.0)
    ex = MT5Executor(fake)
    fake.symbol_info = lambda s: None
    assert ex._broker_margin("XAUUSD", 1, 0.01, 2000.0,
                             leverage=500) is None
    fake.symbol_info = lambda s: "junk"
    assert ex._broker_margin("XAUUSD", 1, 0.01, 2000.0,
                             leverage=500) is None
    fake.symbol_info = lambda s: 42
    assert ex._broker_margin("XAUUSD", 1, 0.01, 2000.0,
                             leverage=500) is None


def test_exec_gold_respelling_no_basis_floor():
    # A resting pending on a respelled gold symbol priced by
    # a tiny calc with no readable basis reserved $2 for a
    # 1-lot gold pending; the gold floor reserves honestly
    # or refuses.
    fake = FakeMT5(balance=100.0)
    fake.orders_store.append(pend_row(
        symbol="xauusd.m", volume_current=1.0))
    orig = fake.order_calc_margin
    fake.order_calc_margin = lambda t, s, v, p: \
        v * 2.0 if s != "XAUUSD" else orig(t, s, v, p)
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))
    ex = MT5Executor(FakeMT5())
    fake2 = ex._lib()
    fake2.order_calc_margin = lambda t, s, v, p: v * 2.0
    assert ex._broker_margin("XAUUSDpro", 1, 0.01, 2000.0,
                             leverage=500) is None
    # Gold priced in yen is a different instrument: no gold
    # contract floor is assumed for it.
    assert ex._broker_margin("XAUUSDJPY", 1, 0.01, 300000.0,
                             leverage=500) is not None


def test_leverage_flip_during_gate_refused():
    fake = FakeMT5(balance=100.0)
    orig = fake.orders_get

    def flip(symbol=None, ticket=None):
        fake.leverage = 2000
        return orig(symbol=symbol, ticket=ticket)
    fake.orders_get = flip
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


# -------------------------------------- currency / trade flags
@pytest.mark.parametrize("cur", ["US", "USDX", "U$D", "US D",
                                 "ＵＳＤ", "U1D", ""])
def test_exec_currency_junk_refused(cur):
    fake = FakeMT5(balance=100.0)
    acct = fake.account_info()
    acct.currency = cur
    fake.account_info = lambda: acct
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert fake.sent == []


def test_exec_currency_lowercase_normalised_and_places():
    fake = FakeMT5(balance=100.0)
    acct = fake.account_info()
    acct.currency = "usd"
    fake.account_info = lambda: acct
    ex = MT5Executor(fake)
    assert ex.account_state().currency == "USD"
    assert ex.place_order(req()).ok is True


@pytest.mark.parametrize("field,val", [
    ("trade_allowed", 0), ("trade_allowed", "false"),
    ("trade_allowed", 1), ("trade_expert", 0),
    ("trade_expert", "no")])
def test_trade_flag_junk_refused(field, val):
    fake = FakeMT5(balance=100.0)
    acct = fake.account_info()
    setattr(acct, field, val)
    fake.account_info = lambda: acct
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.trade_disabled"
    assert fake.sent == []


# ------------------------------------------- account shape pins
def test_credit_equity_and_absent_margin_place():
    fake = FakeMT5(balance=100.0)
    acct = fake.account_info()
    acct.balance = 0.0        # credit inside equity
    del acct.margin           # older struct: absent stays absent
    fake.account_info = lambda: acct
    assert MT5Executor(fake).place_order(req()).ok is True


def test_margin_identity_broken_refused():
    fake = FakeMT5(balance=100.0)
    acct = fake.account_info()
    acct.margin_free = 50.0
    acct.margin = 49.0        # equity-free-margin = 1.0
    fake.account_info = lambda: acct
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


def test_duplicate_pending_alias_refused():
    fake = FakeMT5(balance=100.0)
    row = pend_row()
    fake.orders_store.extend([row, row])
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


def test_honest_fixed_rate_places_minlot_bounded():
    fake = FakeMT5(balance=100.0)
    basis_info(fake, margin_initial=400.0)
    fake.order_calc_margin = lambda t, s, v, p: v * 400.0
    assert MT5Executor(fake).place_order(req()).ok is True
    # Min-lot never-abandon is bounded by the margin cap:
    # $3 free cannot carry the $4 min-lot margin.
    fake = FakeMT5(balance=3.0)
    assert_margin_refused(fake, MT5Executor(fake).place_order(req()))


# ------------------------------------------------ isolated wire
def _iso_feed(reply):
    f = IsolatedMT5Feed.__new__(IsolatedMT5Feed)
    f.cfg = MT5FeedConfig()
    seq = list(reply) if isinstance(reply, list) else None
    f.client = NS(
        call=(lambda *a, **k: seq.pop(0)) if seq is not None
        else (lambda *a, **k: reply),
        last_symbol=None)
    f._connected = False
    return f


def test_isolated_order_margin_sandwich_and_types():
    assert _iso_feed([1.0, 2.0, 4.0]).order_margin(
        volume=0.01, price=2000.0, direction=1) is None
    assert _iso_feed([4.0, 8.0, 4.0]).order_margin(
        volume=0.01, price=2000.0, direction=1) == 4.0
    assert _iso_feed(Decimal("4.0")).order_margin(
        volume=0.01, price=2000.0, direction=1) is None
    assert _iso_feed(Fraction(4, 1)).order_margin(
        volume=0.01, price=2000.0, direction=1) is None


def test_isolated_feed_currency_normalised():
    base = {"balance": 100.0, "equity": 100.0, "margin": 0.0,
            "free_margin": 100.0, "login": 123,
            "leverage": 500, "trade_mode": 0}
    acct = _iso_feed({**base, "currency": "U$D"}).account_state()
    assert acct["currency"] == ""
    acct = _iso_feed({**base, "currency": "usd"}).account_state()
    assert acct["currency"] == "USD"


def test_isolated_executor_currency_junk_and_case():
    base = {"balance": 100.0, "equity": 100.0,
            "free_margin": 100.0, "connected": True,
            "login": 123, "leverage": 500, "trade_mode": 0}

    def ex(reply):
        e = IsolatedMT5Executor.__new__(IsolatedMT5Executor)
        e.client = NS(call=lambda *a, **k: reply)
        return e
    with pytest.raises(TypeError):
        ex({**base, "currency": "USDX"}).account_state()
    assert ex({**base, "currency": "usd"}).account_state() \
        .currency == "USD"


# ------------------------------------------- composed rehearsal
def test_composed_drain_and_reserve_sequence():
    # Strict sequence: $10 free, a resting 0.01 pending
    # reserves ~$4, the new 0.01 market order (~$4) fits and
    # fills; the fill's margin leaves free at $6 (identity
    # margin $4), so the next identical order + the pending
    # reserve ($8) no longer fits and refuses by name.
    fake = FakeMT5(balance=10.0)
    fake.orders_store.append(pend_row())
    orig_send = fake.order_send
    state = {"filled": False}

    def send(request):
        res = orig_send(request)
        if res is not None and getattr(res, "retcode", None) \
                == 10009 and not state["filled"]:
            state["filled"] = True
        return res
    fake.order_send = send
    orig_acct = fake.account_info

    def acct():
        a = orig_acct()
        if state["filled"]:
            a.balance = a.equity = 10.0
            a.margin = 4.0
            a.margin_free = 6.0
        return a
    fake.account_info = acct
    ex = MT5Executor(fake)
    assert ex.place_order(req()).ok is True
    sent_after_first = len(fake.sent)
    res = ex.place_order(req(alert_id="t2"))
    assert res.ok is False
    assert res.reason_code == "order.insufficient_margin"
    assert len(fake.sent) == sent_after_first
