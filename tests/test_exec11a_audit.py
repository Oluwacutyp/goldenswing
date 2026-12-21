"""Exec round11 slice A — executor/MT5 boundary, deeper.

Fresh angles beyond rounds 1-10: synonym/state dissent beside a
DONE retcode (state=rejected, executed=False, small-caps/encoded
state words) booked a clean TAKE; a reject / invalid-fill answer
carrying an ORDER ticket (not just a deal) booked clean NOT TAKEN
and the ticket was dropped from the refusal; off-grid fill
price/volume booked; account
credit/profit/margin_level incoherence and terminal
trade_allowed=False sent; symbol visible/select/order-mode/
expiration-mode/calc-mode dissent sent; tick last/volume/flags
dissent priced; pending state/type_time/expiration dissent rested
in the book; position price_current/profit junk booked; closing
deal lying-list truncation and reason/volume dress priced exits;
secret compound/encoded/no-separator dress leaked readable;
volume hair-under-min sent at the minimum; duplicate identity
case/suffix respelling opened a second order; spread widening /
a duplicate appearing during the margin gate rode the stale
friction/book judgement into the send; module DONE constants
mutated inside order_send re-judged the answer.  Owner payloads
rehearse the honest path through a strict terminal fake.
"""
from __future__ import annotations

import re
import time
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

import goldenswing.execution.mt5 as mt5_mod
from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    normalize_order_result,
)
from goldenswing.execution.mt5 import (
    MT5Executor,
    MT5Unavailable,
    safe_order_comment,
)

SEC = "S3cr3t" + "Value99"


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


class StrictFake(FakeMT5):
    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
            assert request["volume"] >= 0.01
        return super().order_send(request)


def scripted(result):
    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return result(request) if callable(result) else result
    return F()


# ------------------------------------------- synonym/state dissent
@pytest.mark.parametrize("extra", [
    {"state": "rejected"}, {"status": "cancelled"},
    {"order_state": 5}, {"state": 2}, {"executed": False},
    {"filled": False}, {"success": False},
    {"state": "ꜱtate"}, {"st4te": "rejected"},
    {"state": "unknownword"}, {"state": Decimal(4)},
])
def test_done_with_state_dissent_is_unknown(extra):
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="done", **extra))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_normalize_synonym_dissent_unknown():
    forged = NS(ok=True, ticket=5001, price=2000.3, volume=0.01,
                message="done", retcode=10009, reason_code=None,
                state="rejected")
    assert normalize_order_result(forged).ok is False
    forged2 = NS(ok=False, ticket=None, price=0.0, volume=0.0,
                 message="no", retcode=10006,
                 reason_code="order.broker_rejected",
                 executed=True)
    out = normalize_order_result(forged2)
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"


def test_reject_with_positive_state_is_unknown():
    fake = scripted(lambda r: NS(
        retcode=10006, order=0, deal=0, price=r["price"],
        volume=0.0, comment="rej", state="filled"))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# --------------------------- order ticket beside a reject
@pytest.mark.parametrize("retcode", [10006, 10004, 10017, 10026])
def test_reject_carrying_order_ticket_keeps_ticket(retcode):
    # An order id is assigned to rejected orders too — not
    # execution evidence — but dropping it lost the reconcile
    # identity.  Clean code, ticket carried, one send.
    fake = scripted(lambda r: NS(
        retcode=retcode, order=5001, deal=0, price=r["price"],
        volume=0.0, comment="rej"))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code != "order.unknown_broker"
    assert res.ticket == 5001
    assert len(fake.sent) == 1


def test_invalid_fill_carrying_order_ticket_retries_filling():
    fake = scripted(lambda r: NS(
        retcode=10030, order=5001, deal=0, price=r["price"],
        volume=r["volume"], comment="invalid fill"))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.invalid_fill"
    assert len(fake.sent) > 1


def test_pending_reject_carrying_order_ticket_keeps_ticket():
    fake = scripted(lambda r: NS(
        retcode=10006, order=6001, deal=0, price=r["price"],
        volume=0.0, comment="rej"))
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=1995.0, entry_ref=1995.0,
        stop_loss=1985.0, take_profit=2015.0, targets=[2015.0]))
    assert res.ok is False
    assert res.ticket == 6001


# -------------------------------------- off-grid fill facts
@pytest.mark.parametrize("retcode,vol", [
    (10009, 0.010000005),
])
def test_off_step_fill_volume_is_unknown(retcode, vol):
    fake = scripted(lambda r: NS(
        retcode=retcode, order=5001, deal=5001, price=r["price"],
        volume=vol, comment="done"))
    res = MT5Executor(fake).place_order(req(volume=0.05))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_off_grid_fill_price_is_unknown():
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=2000.305,
        volume=r["volume"], comment="done"))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_honest_partial_still_books_filled_only():
    fake = scripted(lambda r: NS(
        retcode=10010, order=5001, deal=5001, price=r["price"],
        volume=0.01, comment="partial"))
    res = MT5Executor(fake).place_order(req(volume=0.05))
    assert res.ok is True and res.volume == 0.01


# ------------------------------ account / terminal incoherence
@pytest.mark.parametrize("extra", [
    {"credit": -9999.0}, {"profit": -9999.0},
    {"credit": 9999.0}, {"margin_level": 999.0},
    {"credit": "junk"}, {"margin_mode": 99},
    {"margin_mode": "hedging"},
])
def test_account_money_incoherence_refused(extra):
    class F(FakeMT5):
        def account_info(self):
            info = super().account_info()
            for k, v in extra.items():
                setattr(info, k, v)
            return info

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


def test_terminal_trade_allowed_false_refused():
    class F(FakeMT5):
        def terminal_info(self):
            return NS(connected=True, build=1,
                      trade_allowed=False)

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


def test_honest_account_extras_still_place():
    class F(FakeMT5):
        def account_info(self):
            info = super().account_info()
            info.credit = 0.0
            info.profit = 0.0
            info.margin_level = 0.0
            info.margin_mode = 2
            return info

        def terminal_info(self):
            return NS(connected=True, build=1, trade_allowed=True)

    fake = F()
    assert MT5Executor(fake).place_order(req()).ok is True


# --------------------------------------- symbol / tick dissent
@pytest.mark.parametrize("extra", [
    {"visible": False}, {"select": False},
    {"trade_calc_mode": 99}, {"trade_expiration_mode": 2},
    {"trade_order_mode": 2}, {"trade_order_mode": "junk"},
])
def test_symbol_mode_dissent_refused(extra):
    class F(FakeMT5):
        def symbol_info(self, symbol):
            info = super().symbol_info(symbol)
            for k, v in extra.items():
                setattr(info, k, v)
            return info

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


@pytest.mark.parametrize("extra", [
    {"last": 100.0}, {"last": "junk"}, {"volume": -1},
    {"flags": "junk"},
])
def test_tick_dissent_refused(extra):
    class F(FakeMT5):
        def symbol_info_tick(self, symbol):
            tick = super().symbol_info_tick(symbol)
            for k, v in extra.items():
                setattr(tick, k, v)
            return tick

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


# ------------------------------------------ book row dissent
@pytest.mark.parametrize("extra", [
    {"state": 2}, {"state": 4}, {"state": "cancelled"},
    {"type_time": 2, "time_expiration": 1},
    {"type_filling": 0}, {"price_stoplimit": "junk"},
])
def test_pending_row_dissent_poisons_book(extra):
    fake = FakeMT5()
    row = NS(ticket=6001, symbol="XAUUSD", type=2,
             volume_current=0.01, volume_initial=0.01,
             price_open=1995.0, sl=1985.0, tp=2015.0,
             magic=260101, comment="GS_other")
    for k, v in extra.items():
        setattr(row, k, v)
    fake.orders_store = [row]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders()
    assert MT5Executor(fake).place_order(req()).ok is False
    assert fake.sent == []


@pytest.mark.parametrize("extra", [
    {"price_current": "junk"}, {"profit": float("nan")},
    {"swap": "junk"}, {"identifier": "junk"},
    {"time_update": "junk"},
])
def test_position_row_junk_extras_poison_book(extra):
    fake = FakeMT5()
    fake.positions_store = [pos(**extra)]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()


# --------------------------------------------- closing deal dress
def _deal(**kw):
    d = {"ticket": 9, "position_id": 5001, "entry": 1,
         "price": 2010.0, "profit": 10.0, "swap": 0.0,
         "commission": 0.0, "volume": 0.01, "symbol": "XAUUSD",
         "type": 1, "reason": 5, "time": int(time.time())}
    d.update(kw)
    return NS(**d)


def test_closing_deal_lying_list_read_stored():
    class EvilList(list):
        def __iter__(self):
            return iter([])

    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: EvilList([_deal()])
    out = MT5Executor(fake).closing_deal(5001)
    assert out is not None and out["price"] == 2010.0


@pytest.mark.parametrize("extra", [
    {"volume": 0.0},
])
def test_closing_deal_dress_never_prices(extra):
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: [_deal(**extra)]
    assert MT5Executor(fake).closing_deal(5001) is None


# ------------------------------------------------ secret dress
@pytest.mark.parametrize("msg", [
    "secret-key: " + SEC,
    "\\u0070assword: " + SEC,
    "&#112;assword: " + SEC,
    "password is: " + SEC,
    "passwd is: " + SEC,
])
def test_compound_encoded_secret_redacted(msg):
    assert SEC not in OrderResult(False, message=msg).message


@pytest.mark.parametrize("raw", [
    "password" + SEC, "login12345678",
    "ｐａｓｓｗｏｒｄ_" + SEC, "credential_" + SEC,
    "secret-key_" + SEC, "p@ssw0rd_" + SEC,
])
def test_comment_secret_dress_hash_only(raw):
    comment = safe_order_comment("GS:" + raw)
    assert SEC not in comment
    assert "12345678" not in comment
    assert SEC[:6] not in comment
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)


# ------------------------------------------- volume boundary exact
@pytest.mark.parametrize("volume", [
    Decimal("0.009999999999"), 0.009999999999,
    Decimal("50.0000000001"),
])
def test_volume_hair_outside_spec_refused(volume):
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(req(volume=volume))
    assert res.ok is False and fake.sent == []


def test_direct_send_volume_above_spec_refused_presend():
    fake = FakeMT5()
    wire = {"action": 1, "symbol": "XAUUSD", "volume": 99.0,
            "type": 0, "price": 2000.3, "sl": 1990.0,
            "tp": 2020.0, "deviation": 20, "magic": 260101,
            "comment": "GS_t1", "type_time": 0}
    res = MT5Executor(fake)._send_with_fillings(wire)
    assert res.ok is False and fake.sent == []


# -------------------------------- duplicate identity respelling
def test_duplicate_case_and_suffix_respelling_refused():
    fake = FakeMT5()
    fake.positions_store = [pos(comment="GS_T1")]
    res = MT5Executor(fake).place_order(req(alert_id="t1"))
    assert res.ok is False and fake.sent == []

    fake = FakeMT5(symbols=["XAUUSD", "XAUUSDm"])
    fake.positions_store = [pos(symbol="XAUUSDm")]
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


# --------------------------- spread/book flip during margin gate
def test_spread_and_book_flip_during_margin_refused():
    class F(FakeMT5):
        def __init__(self):
            super().__init__()
            self.calls = 0
            self.wide = False

        def account_info(self):
            self.calls += 1
            if self.calls > 2:
                self.wide = True
                if not self.positions_store:
                    self.positions_store = [pos()]
            return super().account_info()

        def symbol_info_tick(self, symbol):
            if self.wide:
                t = int(time.time())
                return NS(bid=1990.0, ask=2010.0, time=t,
                          time_msc=t * 1000)
            return super().symbol_info_tick(symbol)

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


# ------------------------------ constant mutation inside send
def test_done_constant_mutation_inside_send_ignored():
    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            mt5_mod._DONE_DEAL = (10006,)
            return NS(retcode=10006, order=0, deal=0,
                      price=request["price"], volume=0.0,
                      comment="rej")

    fake = F()
    try:
        res = MT5Executor(fake).place_order(req())
    finally:
        mt5_mod._DONE_DEAL = (10009, 10010)
    assert res.ok is False
    assert res.reason_code == "order.broker_rejected"
    assert len(fake.sent) == 1


# ------------------------------------------------ owner rehearsal
def test_owner_payloads_strict_fake_and_cow_frame():
    # Killzone far entry 3719.9 vs price 3668: a sell limit rests
    # named at the level, never a market TAKE.
    fake = StrictFake(base_price=3668.0)
    ex = MT5Executor(fake)
    res = ex.place_order(req(
        direction=-1, stop_loss=3733.0, entry_ref=3719.9,
        take_profit=3700.0, targets=[3700.0],
        order_kind="limit", order_price=3719.9,
        alert_id="killzone1"))
    assert res.ok is True
    assert fake.sent[-1]["action"] == 5
    assert fake.sent[-1]["type"] == 3  # SELL_LIMIT
    assert fake.sent[-1]["price"] == 3719.9
    assert ex.cancel_pending(res.ticket).ok is True

    # Inversion 3670.7 honest: sell limit rests at the level.
    res = ex.place_order(req(
        direction=-1, stop_loss=3685.0, entry_ref=3670.7,
        take_profit=3650.0, targets=[3650.0],
        order_kind="limit", order_price=3670.7,
        alert_id="inversion1"))
    assert res.ok is True
    assert fake.sent[-1]["price"] == 3670.7
    assert ex.cancel_pending(res.ticket).ok is True

    # Manual SHORT ~3700, adverse 3718, structure SL 3733
    # survives; TP 3650 is >= 1.50R (risk 33, reward 50).
    fake2 = StrictFake(base_price=3717.7)
    fake2.positions_store = [pos(
        ticket=7001, type=1, price_open=3700.0, sl=3733.0,
        tp=3650.0, magic=0, comment="manual")]
    ex2 = MT5Executor(fake2)
    res = ex2.modify_sl(7001, 3733.0, tp=3650.0)
    assert res.ok is True
    assert fake2.sent[-1]["sl"] == 3733.0
    assert (3700.0 - 3650.0) >= 1.50 * (3733.0 - 3700.0)

    # Pandas CoW / read-only source array: frame is a deep copy.
    import numpy as np
    import pandas as pd
    with pd.option_context("mode.copy_on_write", True):
        df = ex.copy_rates_h1("XAUUSD", 10)
        assert len(df) == 10
        df.iloc[0, df.columns.get_loc("close")] = 1.0
    arr = np.array([(int(time.time()), 1.0, 2.0, 0.5, 1.5, 3)],
                   dtype=[("time", "i8"), ("open", "f8"),
                          ("high", "f8"), ("low", "f8"),
                          ("close", "f8"), ("tick_volume", "i8")])
    arr.setflags(write=False)
    fake.copy_rates_from_pos = lambda *a, **k: arr
    df2 = ex.copy_rates_h1("XAUUSD", 1)
    assert float(df2["close"].iloc[0]) == 1.5
