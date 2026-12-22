"""Exec round12 slice A — executor/MT5 boundary, deeper.

Fresh angles beyond rounds 1-11: dissent nested/wrapped in a
dict/object/list/set/generator under an innocent extra field
(detail/info/extra) beside DONE booked a clean TAKE, and the
same nesting at account (real-account claim), symbol
(disabled claim), tick (stale claim) and book seams sent /
booked; plain-English message dissent ("not executed", "no
position opened", "fill confirmed" beside a refusal) booked
clean either way; plain demo dissent (is_demo=False,
account_type="real") sent on a proven-demo trade_mode;
present-but-junk canonical symbol/account/position extras
(spread/currency/swap/session, reason/external_id) were
ignored; a callback inside order_send clearing/rebinding the
synonym+confuse vocabularies, the retcode map, _MAX_ID or the
canonical enum table re-judged the answer it had just
produced; a huge-int (10**5000) wire volume/price crashed
OverflowError instead of refusing pre-send; plain-phrase
secret dress (recovery phrase / passcode / auth code / iban)
leaked readable.  Honest extras (sweep_index,
planned_targets, session_*, pin_bar, is_demo=True,
account_type="demo", status="open") must keep working —
battery76: every honest candidate refused is its own defect.
Owner payloads rehearse through a strict terminal fake.
"""
from __future__ import annotations

import re
import time
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

import goldenswing.execution.executor as ex_mod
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
         "tp": 2020.0, "magic": 260101, "comment": "GS_other",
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


def done(extra):
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="done", **extra))
    return fake, MT5Executor(fake).place_order(req())


# ---------------- nested / wrapped / set / generator dissent
@pytest.mark.parametrize("extra", [
    {"detail": {"state": "rejected"}},
    {"info": NS(executed=False)},
    {"extra": [{"status": "cancelled"}]},
    {"extra": {"rejected"}},
    {"extra": (x for x in ["rejected"])},
    {"detail": "order was rejected by broker"},
    {"note": "not executed"},
    {"meta": {"flags": {"is_filled": False}}},
    {"detail": {"rejected": True}},
])
def test_done_with_nested_dissent_is_unknown(extra):
    fake, res = done(extra)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


@pytest.mark.parametrize("extra", [
    {"detail": {"state": "filled"}},
    {"info": NS(executed=True)},
    {"extra": {"filled"}},
    {"note": "position opened"},
])
def test_reject_with_nested_positive_is_unknown(extra):
    fake = scripted(lambda r: NS(
        retcode=10006, order=0, deal=0, price=r["price"],
        volume=0.0, comment="rej", **extra))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_normalize_nested_dissent_unknown():
    forged = NS(ok=True, ticket=5001, price=2000.3, volume=0.01,
                message="done", retcode=10009, reason_code=None,
                detail={"state": "rejected"})
    out = normalize_order_result(forged)
    assert out.ok is False
    assert out.reason_code == "order.unknown_broker"


def test_pending_nested_dissent_unknown_never_market():
    fake = scripted(lambda r: NS(
        retcode=10008, order=6001, deal=0, price=r["price"],
        volume=r["volume"], comment="placed",
        detail={"state": "rejected"}))
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=1995.0, entry_ref=1995.0,
        stop_loss=1985.0, take_profit=2015.0, targets=[2015.0]))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert [s["action"] for s in fake.sent] == [5]


def test_rejected_limit_never_converts_to_market():
    fake = scripted(lambda r: NS(
        retcode=10006, order=6001, deal=0, price=r["price"],
        volume=0.0, comment="rej"))
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=1995.0, entry_ref=1995.0,
        stop_loss=1985.0, take_profit=2015.0, targets=[2015.0]))
    assert res.ok is False
    assert [s["action"] for s in fake.sent] == [5]


# -------------------------------- plain-English dissent
@pytest.mark.parametrize("msg", [
    "order was not executed", "no position opened",
    "trade did not go through", "nothing was filled",
    "execution unsuccessful", "not placed",
    "no trade was opened", "order failed to execute",
])
def test_ok_with_plain_english_negation_unknown(msg):
    r = OrderResult(True, ticket=5001, price=2000.3, volume=0.01,
                    message=msg, retcode=10009)
    assert r.ok is False
    assert r.reason_code == "order.unknown_broker"


@pytest.mark.parametrize("msg", [
    "position opened", "fill confirmed",
    "successfully placed", "order accepted",
    "trade is open", "successfully filled",
])
def test_refusal_with_plain_english_positive_unknown(msg):
    r = OrderResult(False, message=msg, retcode=10006,
                    reason_code="order.broker_rejected")
    assert r.ok is False
    assert r.reason_code == "order.unknown_broker"


def test_done_comment_plain_english_dissent_unknown():
    fake = scripted(lambda r: NS(
        retcode=10009, order=5001, deal=5001, price=r["price"],
        volume=r["volume"], comment="not executed"))
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# --------------------------- account plain / nested dissent
@pytest.mark.parametrize("extra", [
    {"is_demo": False}, {"demo": False},
    {"account_type": "real"}, {"account_type": "live"},
    {"detail": {"trade_mode": 2}},
    {"flags": {"trade_allowed": False}},
    {"is_demo": "yes"},
])
def test_account_plain_dissent_refused(extra):
    class F(FakeMT5):
        def account_info(self):
            info = super().account_info()
            for k, v in extra.items():
                setattr(info, k, v)
            return info

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


@pytest.mark.parametrize("extra", [
    {"currency_digits": "junk"}, {"fifo_close": "junk"},
    {"margin_so_mode": 99}, {"assets": "junk"},
    {"commission_blocked": "junk"},
])
def test_account_canonical_extras_junk_refused(extra):
    class F(FakeMT5):
        def account_info(self):
            info = super().account_info()
            for k, v in extra.items():
                setattr(info, k, v)
            return info

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


# ---------------------------- symbol / tick dissent extras
@pytest.mark.parametrize("extra", [
    {"spread": "junk"}, {"spread": -1},
    {"currency_base": 123}, {"currency_profit": "US"},
    {"swap_long": "junk"}, {"session_deals": "junk"},
    {"session_buy_orders": -1},
    {"trade_status": "disabled"},
    {"modes": {"trade_mode": 0}},
    {"spread_float": "junk"},
])
def test_symbol_extras_dissent_refused(extra):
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
    {"stale": True}, {"quote": {"bid": 100.0, "ask": 101.0}},
    {"detail": {"state": "closed"}},
])
def test_tick_plain_nested_dissent_refused(extra):
    class F(FakeMT5):
        def symbol_info_tick(self, symbol):
            tick = super().symbol_info_tick(symbol)
            for k, v in extra.items():
                setattr(tick, k, v)
            return tick

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


# ------------------------------------------ book dissent
@pytest.mark.parametrize("extra", [
    {"status": "closed"}, {"detail": {"state": "closed"}},
    {"reason": "junk"}, {"external_id": {"x": 1}},
    {"state": "rejected"},
])
def test_position_row_dissent_poisons_book(extra):
    fake = FakeMT5()
    fake.positions_store = [pos(**extra)]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()


def test_pending_row_nested_dissent_poisons_book():
    fake = FakeMT5()
    fake.orders_store = [NS(
        ticket=6001, symbol="XAUUSD", type=2,
        volume_current=0.01, volume_initial=0.01,
        price_open=1995.0, sl=1985.0, tp=2015.0,
        magic=260101, comment="GS_other",
        detail={"state": "rejected"})]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders()


def _deal(**kw):
    d = {"ticket": 9, "position_id": 5001, "entry": 1,
         "price": 2010.0, "profit": 10.0, "swap": 0.0,
         "commission": 0.0, "volume": 0.01, "symbol": "XAUUSD",
         "type": 1, "reason": 5, "time": int(time.time())}
    d.update(kw)
    return NS(**d)


def test_closing_deal_nested_dissent_never_prices():
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: [
        _deal(detail={"state": "rejected"})]
    assert MT5Executor(fake).closing_deal(5001) is None


def test_closing_deal_generator_rows_never_price():
    fake = FakeMT5()
    fake.history_deals_get = lambda *a, **k: (
        x for x in [_deal()])
    assert MT5Executor(fake).closing_deal(5001) is None


# ----------------------- callback vocabulary/constant TOCTOU
def test_vocab_mutation_inside_send_ignored():
    saved = {k: getattr(ex_mod, k) for k in (
        "_SYNONYM_FIELDS", "_SYNONYM_WORD_FIELDS",
        "_SYNONYM_NEG_WORDS", "_CONFUSE")}
    copies = {k: (set(v) if isinstance(v, set) else dict(v))
              for k, v in saved.items()}

    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            ex_mod._SYNONYM_FIELDS = set()
            ex_mod._SYNONYM_WORD_FIELDS.clear()
            ex_mod._SYNONYM_NEG_WORDS.clear()
            ex_mod._CONFUSE.clear()
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done",
                      st4te="rejected")

    fake = F()
    try:
        res = MT5Executor(fake).place_order(req())
    finally:
        for k, v in saved.items():
            setattr(ex_mod, k, v)
            if isinstance(v, set):
                v.clear()
                v.update(copies[k])
            else:
                v.clear()
                v.update(copies[k])
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_retcode_map_and_max_id_mutation_inside_send_ignored():
    saved_map = dict(mt5_mod._RETCODE_TO_REASON)
    saved_max = mt5_mod._MAX_ID
    saved_canon = dict(mt5_mod._CANONICAL_CONSTS)

    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            mt5_mod._RETCODE_TO_REASON[10006] = "order.done_ok"
            mt5_mod._MAX_ID = 2 ** 80
            mt5_mod._CANONICAL_CONSTS["ORDER_TYPE_BUY"] = 99
            return NS(retcode=10006, order=0, deal=0,
                      price=request["price"], volume=0.0,
                      comment="rej")

    fake = F()
    try:
        res = MT5Executor(fake).place_order(req())
    finally:
        mt5_mod._RETCODE_TO_REASON.clear()
        mt5_mod._RETCODE_TO_REASON.update(saved_map)
        mt5_mod._MAX_ID = saved_max
        mt5_mod._CANONICAL_CONSTS.clear()
        mt5_mod._CANONICAL_CONSTS.update(saved_canon)
    assert res.ok is False
    assert res.reason_code == "order.broker_rejected"


def test_max_id_growth_inside_send_huge_ticket_unknown():
    saved_max = mt5_mod._MAX_ID

    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            mt5_mod._MAX_ID = 2 ** 80
            return NS(retcode=10009, order=2 ** 70, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done")

    fake = F()
    try:
        res = MT5Executor(fake).place_order(req())
    finally:
        mt5_mod._MAX_ID = saved_max
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# -------------------------------------- huge-int wire crash
@pytest.mark.parametrize("field", ["volume", "price", "sl", "tp"])
def test_huge_int_wire_refused_presend_not_crash(field):
    fake = FakeMT5()
    wire = {"action": 1, "symbol": "XAUUSD", "volume": 0.01,
            "type": 0, "price": 2000.3, "sl": 1990.0,
            "tp": 2020.0, "deviation": 20, "magic": 260101,
            "comment": "GS_t1", "type_time": 0}
    wire[field] = 10 ** 5000
    res = MT5Executor(fake)._send_with_fillings(wire)
    assert res.ok is False and fake.sent == []


# --------------------------------- plain-phrase secret dress
@pytest.mark.parametrize("msg", [
    "recovery phrase: " + SEC,
    "seed phrase is " + SEC,
    "passcode: " + SEC,
    "auth code: 123456",
    "mnemonic words: " + SEC,
    "iban: " + "DE89" + "370400440532013000",
    "cvv: 123",
])
def test_plain_phrase_secret_redacted(msg):
    out = OrderResult(False, message=msg).message
    assert SEC not in out
    assert "123456" not in out
    assert "370400440532013000" not in out
    assert not out.rstrip().endswith("123")


@pytest.mark.parametrize("raw", [
    "cvv123", "otp123456", "iban_DE89",
])
def test_comment_plain_secret_hash_only(raw):
    comment = safe_order_comment("GS:" + raw)
    assert raw not in comment
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)


# ---------------- honest extras keep working (battery76)
def test_honest_extras_every_seam_still_place():
    class F(StrictFake):
        def account_info(self):
            info = super().account_info()
            info.is_demo = True
            info.account_type = "demo"
            info.currency_digits = 2
            info.fifo_close = False
            info.margin_so_mode = 0
            info.session_deals = 3
            return info

        def symbol_info(self, symbol):
            info = super().symbol_info(symbol)
            info.spread = 30
            info.spread_float = True
            info.currency_base = "XAU"
            info.currency_profit = "USD"
            info.swap_long = -1.5
            info.session_deals = 3
            info.session_buy_orders = 1
            info.session_sell_orders = 2
            return info

        def symbol_info_tick(self, symbol):
            tick = super().symbol_info_tick(symbol)
            tick.session_open = True
            tick.sweep_index = 3
            tick.pin_bar = True
            return tick

    fake = F()
    fake.positions_store = [pos(
        ticket=7001, comment="GS_other", status="open",
        reason=3, external_id="ext1", pin_bar=True,
        sweep_index=2, session_open=True)]
    request = req()
    request.sweep_index = 3
    request.planned_targets = [2020.0]
    request.session_open = True
    request.pin_bar = True
    res = MT5Executor(fake).place_order(request)
    assert res.ok is True
    assert len(MT5Executor(fake).positions()) == 2


def test_honest_nested_extras_result_still_books():
    fake, res = done({"detail": {
        "sweep_index": 3, "planned_targets": [2020.0],
        "session_open": True, "pin_bar": True}})
    assert res.ok is True
    assert len(fake.sent) == 1


# ------------------------------------------------ owner rehearsal
def test_owner_payloads_strict_fake_and_cow_frame():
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

    fake2 = StrictFake(base_price=3717.7)
    fake2.positions_store = [pos(
        ticket=7001, type=1, price_open=3700.0, sl=3733.0,
        tp=3650.0, magic=0, comment="manual")]
    ex2 = MT5Executor(fake2)
    res = ex2.modify_sl(7001, 3733.0, tp=3650.0)
    assert res.ok is True
    assert fake2.sent[-1]["sl"] == 3733.0
    assert (3700.0 - 3650.0) >= 1.50 * (3733.0 - 3700.0)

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
