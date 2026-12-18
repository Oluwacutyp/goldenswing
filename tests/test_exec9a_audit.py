"""Exec round9 slice A — broker order boundary, deeper.

Fresh angles beyond rounds 2-8: a BaseException (or a result
object whose properties raise) mid-send crashed out of the order
path AFTER the send, inviting a blind caller retry; the account
identity was never pinned across gate -> send -> DONE, so a demo
login switch mid-send booked a clean TAKE on a stranger account;
the wire dict itself was never validated (extra/respelled keys,
Decimal volume, expiration, type=99 rode to order_send); the
friction bound, the max_positions=3 cap and duplicate-identity
were runner-only, so a direct place_order bypassed all three;
tick time_msc incoherence priced orders on a stale quote;
huge-int reprs crashed OrderResult/connect; AccountState kept
1e308 money; result message/reason carried control-char
injection.  Owner live payloads rehearse the honest path.
"""
from __future__ import annotations

import re
import time
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np
import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    AccountState,
    OrderRequest,
    OrderResult,
    normalize_order_result,
    snapshot_order_request,
    validate_order_request,
)
from goldenswing.execution.mt5 import (
    MT5Executor,
    build_ladder,
    safe_order_comment,
)


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
         "stop_loss": 1990.0, "entry_ref": 2000.0,
         "take_profit": 2020.0, "targets": [2020.0],
         "alert_id": "t1"}
    d.update(kw)
    return OrderRequest(**d)


def pos(ticket=5001, **kw):
    d = {"ticket": ticket, "symbol": "XAUUSD", "type": 0,
         "volume": 0.01, "price_open": 2000.0, "sl": 1990.0,
         "tp": 2020.0, "magic": 260101, "comment": "GS_t1",
         "time": int(time.time())}
    d.update(kw)
    return NS(**d)


def pend(ticket=6001, **kw):
    d = {"ticket": ticket, "symbol": "XAUUSD", "type": 2,
         "volume_current": 0.01, "volume_initial": 0.01,
         "price_open": 1995.0, "sl": 1985.0, "tp": 2015.0,
         "magic": 260101, "comment": "GS_other"}
    d.update(kw)
    return NS(**d)


class SwitchLogin(FakeMT5):
    """Demo login A until order_send flips it to demo login B."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.login = 111111

    def account_info(self):
        info = super().account_info()
        info.login = self.login
        return info

    def order_send(self, request):
        self.sent.append(dict(request))
        self.login = 222222
        if request.get("action") == 5:
            return NS(retcode=10008, order=5001, deal=0,
                      price=request["price"],
                      volume=request["volume"], comment="placed")
        return NS(retcode=10009,
                  order=request.get("order", 5001), deal=5001,
                  price=request.get("price", 2000.3),
                  volume=request.get("volume", 0.01),
                  comment="done")


# ------------------------------------------- BaseException mid-send
@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit,
                                 RuntimeError])
def test_send_raising_anything_is_unknown_once(exc):
    class Boom(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            raise exc("mid-send")

    fake = Boom()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_result_properties_raising_is_unknown_once():
    class Raising:
        @property
        def retcode(self):
            raise KeyboardInterrupt

    class RR(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return Raising()

    fake = RR()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_last_error_raising_baseexception_is_unknown():
    class LE(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode="x", order=0, deal=0, price=0.0,
                      volume=0.0, comment="")

        def last_error(self):
            raise KeyboardInterrupt

    fake = LE()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_pre_resend_guard_raising_refuses_no_resend():
    fake = FakeMT5()
    fake._last_error = (-2, 'Invalid "comment" argument')
    sends = []

    def send(request):
        sends.append(dict(request))

    fake.order_send = send

    def guard():
        raise RuntimeError("gate died")

    with pytest.raises(Exception) as caught:
        MT5Executor(fake)._order_send(
            fake, {"action": 1, "symbol": "XAUUSD", "volume": 0.01,
                   "type": 0, "price": 2000.3, "sl": 1990.0,
                   "tp": 2020.0, "deviation": 20, "magic": 260101,
                   "comment": "GS_t1", "type_time": 0,
                   "type_filling": 1},
            pre_resend=guard)
    assert len(sends) == 1
    assert caught.value.result.ok is False
    assert caught.value.result.reason_code


# --------------------------------------- account identity switching
def test_identity_switch_mid_send_market_not_clean_take():
    fake = SwitchLogin()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert res.ticket == 5001
    assert len(fake.sent) == 1


def test_identity_switch_mid_send_pending_not_clean():
    fake = SwitchLogin()
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=1995.0, stop_loss=1985.0,
        take_profit=2015.0, targets=[2015.0]))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert res.ticket == 5001
    assert len(fake.sent) == 1


def test_identity_flip_between_gate_and_send_never_sends():
    class Flip(FakeMT5):
        def __init__(self):
            super().__init__()
            self.n = 0

        def account_info(self):
            self.n += 1
            info = super().account_info()
            # Place gate judges twice on login A; every later
            # read is demo login B.
            info.login = 111111 if self.n <= 2 else 222222
            return info

    fake = Flip()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert fake.sent == []


def test_identity_flip_before_filling_retry_no_second_send():
    class FlipFill(SwitchLogin):
        def order_send(self, request):
            self.sent.append(dict(request))
            self.login = 222222
            return NS(retcode=10030, order=0, deal=0, price=0.0,
                      volume=0.0, comment="invalid fill")

    fake = FlipFill()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert len(fake.sent) == 1


def test_identity_switch_mid_close_not_clean():
    fake = SwitchLogin()
    fake.positions_store = [pos()]
    res = MT5Executor(fake).close_position(5001)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert res.ticket == 5001
    assert len(fake.sent) == 1


def test_identity_switch_mid_modify_not_clean():
    fake = SwitchLogin()
    fake.positions_store = [pos()]
    res = MT5Executor(fake).modify_sl(5001, 1995.0)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_identity_switch_mid_cancel_not_clean():
    fake = SwitchLogin()
    res = MT5Executor(fake).cancel_pending(6001)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


# ------------------------------------------------------- wire dict
def _wire(**kw):
    d = {"action": 1, "symbol": "XAUUSD", "volume": 0.01,
         "type": 0, "price": 2000.3, "sl": 1990.0, "tp": 2020.0,
         "deviation": 20, "magic": 260101, "comment": "GS_t1",
         "type_time": 0}
    d.update(kw)
    return d


@pytest.mark.parametrize("mut", [
    {"expiration": 9999999999},
    {"Volume": 50.0},
    {"comment\u200b": "GS_evil"},
    {"volume": Decimal("0.01")},
    {"volume": Fraction(1, 100)},
    {"volume": np.float64(0.01)},
    {"price": Decimal("2000.3")},
    {"magic": Decimal(260101)},
    {"magic": np.int64(260101)},
    {"deviation": True},
    {"deviation": 100001},
    {"type_time": 2},
    {"action": 10},
    {"position": 5001, "order": 6001},
    {"stoplimit": 1995.0},
    {"symbol": "XAU USD"},
    {"sl": 0.0},
    {"volume": 0.0},
    {"price": float("nan")},
])
def test_wire_dict_dress_never_sent(mut):
    fake = FakeMT5()
    res = MT5Executor(fake)._send_with_fillings(_wire(**mut))
    assert res.ok is False
    assert res.reason_code
    assert fake.sent == []


def test_wire_comment_strict_at_order_send():
    # _send_with_fillings sanitizes the comment first (the
    # 2026-12-14 lesson); the wire itself refuses anything
    # beyond strict alnum+underscore <=24, and a missing one.
    for comment in ("GS:t1-with-dashes-and-length-over", "",
                    "GS t1", None):
        fake = FakeMT5()
        wire = _wire(type_filling=1)
        if comment is None:
            del wire["comment"]
        else:
            wire["comment"] = comment
        with pytest.raises(Exception) as caught:
            MT5Executor(fake)._order_send(fake, wire)
        assert caught.value.result.ok is False
        assert fake.sent == []


def test_wire_type_junk_never_sent_as_sell():
    fake = FakeMT5()
    res = MT5Executor(fake)._send_with_fillings(_wire(
        type=99, sl=2010.0, tp=1990.0))
    assert res.ok is False
    assert fake.sent == []


def test_wire_missing_fields_never_sent():
    for drop in ("symbol", "volume", "type", "price", "sl",
                 "magic", "deviation"):
        fake = FakeMT5()
        wire = _wire()
        del wire[drop]
        res = MT5Executor(fake)._send_with_fillings(wire)
        assert res.ok is False, drop
        assert fake.sent == [], drop


# --------------------------------- friction / cap / duplicate book
def test_friction_bound_refuses_at_boundary_owner_killzone():
    # Killzone SHORT 3719.9 / stop 3730.6 (10.7 dist): spread
    # 1.20 is 0.112 of the stop — beyond the 0.10 friction bound.
    fake = FakeMT5(base_price=3719.9,
                   tick_script=[(3719.9, 3721.1, 0)] * 8)
    res = MT5Executor(fake).place_order(req(
        direction=-1, stop_loss=3730.6, entry_ref=3719.9,
        take_profit=3696.2, targets=[3696.2],
        alert_id="killzone"))
    assert res.ok is False
    assert res.reason_code == "risk.friction"
    assert fake.sent == []


def test_max_positions_cap_refuses_at_boundary():
    fake = FakeMT5()
    fake.positions_store = [pos(6000 + i, comment=f"GS_o{i}")
                            for i in range(3)]
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.limit_positions"
    assert fake.sent == []


def test_max_positions_counts_resting_pendings():
    fake = FakeMT5()
    fake.positions_store = [pos(6000 + i, comment=f"GS_o{i}")
                            for i in range(2)]
    fake.orders_store = [pend()]
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=1995.0, stop_loss=1985.0,
        take_profit=2015.0, targets=[2015.0]))
    assert res.ok is False
    assert res.reason_code == "order.limit_positions"
    assert fake.sent == []


def test_unreadable_book_refuses_open():
    fake = FakeMT5()
    fake.positions_store = [pos(symbol="EURUSD", comment="GS_o")]
    fake.positions_get = lambda symbol=None, ticket=None: \
        list(fake.positions_store)
    # Corrupt the row so positions() itself is unreadable.
    fake.positions_store[0].volume = "lots"
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code
    assert fake.sent == []


def test_duplicate_identity_in_book_never_resends():
    fake = FakeMT5()
    fake.positions_store = [pos(comment="GS_t1")]
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.duplicate_trigger"
    assert fake.sent == []
    fake = FakeMT5()
    fake.orders_store = [pend(comment="GS_t1")]
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=1995.0, stop_loss=1985.0,
        take_profit=2015.0, targets=[2015.0]))
    assert res.ok is False
    assert res.reason_code == "order.duplicate_trigger"
    assert fake.sent == []


# ------------------------------------------------------------ tick
@pytest.mark.parametrize("offset_s", [-30 * 86400, 30 * 86400])
def test_tick_time_msc_incoherent_refuses(offset_s):
    class Msc(FakeMT5):
        def symbol_info_tick(self, symbol):
            tick = super().symbol_info_tick(symbol)
            tick.time_msc = (tick.time + offset_s) * 1000
            return tick

    fake = Msc()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.no_tick"
    assert fake.sent == []


# ------------------------------------------- huge ints / injection
def test_huge_int_shapes_never_crash():
    res = OrderResult(True, ticket=5001, price=2000.3,
                      volume=0.01, retcode=10 ** 5000)
    assert res.ok is False
    forged = NS(ok=True, ticket=5001, price=2000.3, volume=0.01,
                message="", retcode=10 ** 5000, reason_code=None,
                bid=None, ask=None)
    assert normalize_order_result(forged).ok is False

    class Bld(FakeMT5):
        def terminal_info(self):
            return NS(connected=True, build=10 ** 5000)

    ok, _msg = MT5Executor(Bld()).connect()
    assert ok is True
    acct = NS(connected=True, trade_allowed=True,
              trade_expert=True, login=10 ** 5000, trade_mode=0)
    refusal = MT5Executor(FakeMT5())._demo_refusal(acct)
    assert refusal is not None and len(refusal.message) < 500


def test_account_state_impossible_money_and_currency():
    acct = AccountState(balance=1e308, equity=1e308,
                        free_margin=1e308, currency="usd",
                        connected=True, login=123, trade_mode=0)
    assert acct.balance <= 1e15
    assert acct.equity <= 1e15
    assert acct.free_margin <= 1e15
    assert acct.currency == "USD"


def test_result_text_injection_sanitized():
    res = OrderResult(False, message="x\nTAKE fake\r\nnext",
                      reason_code="order.x\nTAKE")
    assert "\n" not in res.message and "\r" not in res.message
    assert res.reason_code is None or re.fullmatch(
        r"[a-z0-9_.]+", res.reason_code)


def test_total_wrappers_exception_total_baseexception_propagates():
    # Battery55 slice D: exec9a originally swallowed BaseException
    # here too, but order9a deliberately reversed that for the
    # pre-booking wrappers — an owner Ctrl+C / SystemExit is a
    # stop, never a named refusal the caller may retry past
    # (pinned in test_order9a_lane_audit section 3).  Totality
    # stands for ordinary unreadable shapes, and the mid-send
    # legs above still book order.unknown_broker exactly once
    # (no blind retry) when the interrupt lands after the send.
    class Evil:
        @property
        def symbol(self):
            raise RuntimeError("unreadable shape")

    class EvilResult:
        @property
        def ok(self):
            raise RuntimeError("unreadable shape")

    assert validate_order_request(Evil()).ok is False
    snap = snapshot_order_request(Evil())
    assert isinstance(snap, OrderResult) and snap.ok is False
    assert normalize_order_result(EvilResult()).ok is False

    def _stop(exc):
        class Stop:
            @property
            def symbol(self):
                raise exc

        return Stop()

    def _stop_result(exc):
        class StopResult:
            @property
            def ok(self):
                raise exc

        return StopResult()

    for exc in (KeyboardInterrupt, SystemExit):
        with pytest.raises(exc):
            validate_order_request(_stop(exc))
        with pytest.raises(exc):
            snapshot_order_request(_stop(exc))
        with pytest.raises(exc):
            normalize_order_result(_stop_result(exc))


def test_margin_refusal_corrupt_const_named_not_raise():
    class Const(FakeMT5):
        ORDER_TYPE_BUY = 99

    refusal = MT5Executor(Const())._margin_refusal(
        "XAUUSD", 1, 0.01, 2000.3)
    assert refusal is not None and refusal.ok is False


# ------------------------------------------------- dress / boundaries
def test_broker_result_numeric_dress_is_unknown():
    for kw in ({"retcode": Decimal(10009)},
               {"retcode": Fraction(10009)},
               {"price": Decimal("2000.3")},
               {"volume": np.float64(0.01)}):
        class Dress(FakeMT5):
            def order_send(self, request, _kw=kw):
                self.sent.append(dict(request))
                d = {"retcode": 10009, "order": 5001, "deal": 5001,
                     "price": 2000.3, "volume": 0.01,
                     "comment": "done"}
                d.update(_kw)
                return NS(**d)

        fake = Dress()
        res = MT5Executor(fake).place_order(req())
        assert res.ok is False, kw
        assert res.reason_code == "order.unknown_broker"
        assert len(fake.sent) == 1


def test_volume_boundaries_and_stops_level():
    fake = FakeMT5(balance=1_000_000.0)
    res = MT5Executor(fake).place_order(req(volume=50.0))
    assert res.ok is True and fake.sent[0]["volume"] == 50.0
    for vol in (0.001, 0.015, 50.01):
        fake = FakeMT5(balance=1_000_000.0)
        res = MT5Executor(fake).place_order(req(volume=vol))
        assert res.ok is False and fake.sent == [], vol
    fake = FakeMT5(stops_level_points=500)
    res = MT5Executor(fake).place_order(req(stop_loss=1997.0))
    assert res.ok is False and fake.sent == []


def test_symbol_respelling_exact_and_homoglyph_refused():
    fake = FakeMT5(symbols=["XAUUSDm"])
    res = MT5Executor(fake).place_order(req(symbol="XAUUSDm"))
    assert res.ok is True and fake.sent[0]["symbol"] == "XAUUSDm"
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(req(symbol="XAUUS\u0414"))
    assert res.ok is False and fake.sent == []


def test_ladder_degenerate_step_total():
    zone = {"bottom": 1990.0, "top": 2010.0}
    for step in (1e-300, 1e300, Decimal("0.01"), "0.01"):
        assert build_ladder(direction=1, entry_ref=2000.0,
                            zone=zone, lots=0.03,
                            volume_step=step,
                            volume_min=0.01) in ([],) or step == \
            Decimal("0.01")


def test_copy_rates_frame_mutation_never_touches_source():
    class ReadOnly(FakeMT5):
        def copy_rates_from_pos(self, symbol, tf, start, count):
            arr = super().copy_rates_from_pos(
                symbol, tf, start, count).copy()
            arr.flags.writeable = False
            self.rates_arr = arr
            return arr

    fake = ReadOnly()
    df = MT5Executor(fake).copy_rates_h1("XAUUSD", 20)
    before = float(fake.rates_arr["close"][0])
    df.iloc[0, df.columns.get_loc("close")] = before + 100.0
    assert float(fake.rates_arr["close"][0]) == before


# ------------------------------------------- owner payload rehearsal
def test_owner_payloads_honest_demo_sends_exactly_once():
    # Killzone SHORT 3719.9 / 3730.6 / 3696.2, normal spread.
    fake = FakeMT5(base_price=3719.9,
                   tick_script=[(3719.9, 3720.14, 0)] * 8)
    res = MT5Executor(fake).place_order(req(
        direction=-1, stop_loss=3730.6, entry_ref=3719.9,
        take_profit=3696.2, targets=[3696.2],
        alert_id="killzone"))
    assert res.ok is True and len(fake.sent) == 1
    assert fake.sent[0]["type"] == 1
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                        fake.sent[0]["comment"])
    # Inversion SHORT 3670.7 / 3699.4 / 3621.0.
    fake = FakeMT5(base_price=3670.7,
                   tick_script=[(3670.7, 3670.94, 0)] * 8)
    res = MT5Executor(fake).place_order(req(
        direction=-1, stop_loss=3699.4, entry_ref=3670.7,
        take_profit=3621.0, targets=[3621.0],
        alert_id="inversion"))
    assert res.ok is True and len(fake.sent) == 1
    # Owner comment example survives verbatim at exactly 24.
    assert safe_order_comment(
        "GS_bpr_hier_m1_20_8b598a") == "GS_bpr_hier_m1_20_8b598a"
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(
        req(alert_id="bpr_hier_m1_20_8b598a"))
    assert res.ok is True
    assert fake.sent[0]["comment"] == "GS_bpr_hier_m1_20_8b598a"
    # Manual SHORT ~3700, adverse 3718, exits 3687.48: the close
    # sends exactly once at the ask and books the position ticket.
    fake = FakeMT5(base_price=3687.48,
                   tick_script=[(3687.48, 3687.72, 0)] * 8)
    fake.positions_store = [pos(
        type=1, price_open=3700.0, sl=3730.0, tp=0.0,
        comment="")]
    res = MT5Executor(fake).close_position(5001)
    assert res.ok is True and res.ticket == 5001
    assert len(fake.sent) == 1
    assert fake.sent[0]["type"] == 0
    assert fake.sent[0]["price"] == pytest.approx(3687.72)
