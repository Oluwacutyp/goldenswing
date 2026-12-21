"""Exec round10 slice A — MT5Executor/order boundary, deeper.

Fresh angles beyond rounds 2-9: respelled twins were judged on
the executor-result seam but not on the REQUEST, and the broker
struct twin fold missed leet/encoded/class-level twins (account,
result, tick, terminal, position/pending rows); secret redaction
missed quoted/respelled/encoded/fullwidth keys and the broker
comment itself carried a secret-shaped alert_id readable; a
callback flipping allow_live (or swapping the terminal module)
before the gate sent on a real/stranger account, and a reentrant
place_order inside order_send duplicated the order; foreign-scale
stops/pending prices (sl 19.9 on 2000 gold) sent naked; a
10030/reject/PLACED answer carrying a deal retried/booked clean;
post-DONE spec reads raising BaseException crashed after the
send; huge-int ticket/login reprs crashed refusals; the account
identity pin missed server/company/name; book/margin/close_all
judged lying row/list hooks.  Owner live payloads rehearse the
honest path through a strict terminal fake.
"""
from __future__ import annotations

import re
import time
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    PendingOrder,
    Position,
    normalize_order_result,
    snapshot_order_request,
    validate_order_request,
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
    """Terminal rules: strict comment, canonical enums only."""

    def order_send(self, request):
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                            request.get("comment", "GS"))
        assert request["action"] in (1, 5, 6, 8)
        if request["action"] in (1, 5):
            assert request["type"] in (0, 1, 2, 3, 4, 5)
            assert request["type_filling"] in (0, 1, 2)
            assert request["type_time"] == 0
        return super().order_send(request)


# ------------------------------------------------------ twin fields
@pytest.mark.parametrize("twin", [
    "directi0n", "Direction", "direction\u200b", "direct%69on",
    "ｄｉｒｅｃｔｉｏｎ", "directi\u043en", "v0lume", "stop-loss",
    "alertId", "is-layer",
])
def test_request_respelled_twin_refused(twin):
    r = req()
    r.__dict__[twin] = -1
    assert isinstance(snapshot_order_request(r), OrderResult)
    assert validate_order_request(r) is not None
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(r)
    assert res.ok is False and fake.sent == []


def test_request_class_twin_and_bytes_twin_refused():
    class TwinReq(OrderRequest):
        directi0n = -1

    r = TwinReq(**req().__dict__)
    fake = FakeMT5()
    assert MT5Executor(fake).place_order(r).ok is False
    assert fake.sent == []
    r2 = req()
    r2.__dict__[b"volume"] = 50.0
    assert isinstance(snapshot_order_request(r2), OrderResult)


@pytest.mark.parametrize("twin", ["retc0de", "ret%63ode", "Retcode",
                                  "retcode\u200b", "v0lume"])
def test_result_leet_encoded_twin_unknown(twin):
    class Res(NS):
        pass

    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            out = Res(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done")
            out.__dict__[twin] = 10006
            return out

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_result_class_level_twin_unknown():
    class Res(NS):
        retc0de = 10006

    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return Res(retcode=10009, order=5001, deal=5001,
                       price=request["price"],
                       volume=request["volume"], comment="done")

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and len(fake.sent) == 1


@pytest.mark.parametrize("twin", ["trade_m0de", "trade%5fmode",
                                  "l0gin", "balanc3"])
def test_account_leet_twin_refused(twin):
    class F(FakeMT5):
        def account_info(self):
            info = super().account_info()
            info.__dict__[twin] = 2
            return info

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


def test_terminal_and_tick_twin_refused():
    class FT(FakeMT5):
        def terminal_info(self):
            term = super().terminal_info()
            term.__dict__["c0nnected"] = False
            return term

    fake = FT()
    assert MT5Executor(fake).place_order(req()).ok is False
    assert fake.sent == []

    class FK(FakeMT5):
        def symbol_info_tick(self, symbol):
            tick = super().symbol_info_tick(symbol)
            tick.__dict__["b1d"] = 1.0
            return tick

    fake = FK()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and fake.sent == []


def test_book_rows_twin_poison_book():
    fake = FakeMT5()
    row = pos(comment="GS_other")
    row.__dict__["v0lume"] = 50.0
    fake.positions_store = [row]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions()
    assert MT5Executor(fake).place_order(req()).ok is False
    assert fake.sent == []

    fake = FakeMT5()
    pend_row = NS(
        ticket=6001, symbol="XAUUSD", type=2, volume_current=0.01,
        volume_initial=0.01, price_open=1995.0, sl=1985.0,
        tp=2015.0, magic=260101, comment="GS_other")
    pend_row.__dict__["price_0pen"] = 20.0
    fake.orders_store = [pend_row]
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).pending_orders()
    assert MT5Executor(fake).place_order(req()).ok is False
    assert fake.sent == []


def test_normalize_result_twin_still_unknown():
    forged = NS(ok=True, ticket=5001, price=2000.3, volume=0.01,
                message="done", retcode=10009, reason_code=None)
    forged.__dict__["retc0de"] = 10006
    assert normalize_order_result(forged).ok is False


# --------------------------------------------------- secret leakage
@pytest.mark.parametrize("msg", [
    '"password": "' + SEC + '"',
    "p@ssw0rd=" + SEC,
    "pass\u200bword=" + SEC,
    "password%3D" + SEC,
    "password%253D" + SEC,
    "Authorization: Bearer " + SEC,
    "api key: " + SEC,
    "api.key=" + SEC,
    "ｐａｓｓｗｏｒｄ＝" + SEC,
    "p\u0430ssword=" + SEC,
    "pass-word: " + SEC,
    "'token': '" + SEC + "'",
    "passwd = \"" + SEC + " phrase\"",
])
def test_respelled_secret_keys_redacted(msg):
    out = OrderResult(False, message=msg).message
    assert SEC not in out


def test_ordinary_account_wording_stands():
    out = OrderResult(
        False, message="account identity mismatch").message
    assert out == "account identity mismatch"


def test_secret_alert_id_never_readable_in_comment():
    comment = safe_order_comment("GS:password=" + SEC)
    assert SEC not in comment
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment)
    fake = StrictFake()
    res = MT5Executor(fake).place_order(
        req(alert_id="password=" + SEC))
    # Order11a/b: secret dress in identity text refuses
    # pre-send (identity is a minted label, never a
    # credential carrier) — nothing sent, secret nowhere.
    assert res.ok is False
    assert res.reason_code == "order.invalid_request"
    assert fake.sent == []
    assert SEC not in res.message


def test_connect_and_ping_secrets_redacted():
    class F(FakeMT5):
        def initialize(self, **kw):
            raise RuntimeError(
                "password=" + SEC + " login 12345678")

        def terminal_info(self):
            raise RuntimeError("token=" + SEC)

    ok, msg = MT5Executor(F()).connect()
    assert ok is False and SEC not in msg
    assert "12345678" not in msg
    ok, msg = MT5Executor(F()).ping()
    assert ok is False and SEC not in msg


def test_wire_comment_secret_shape_refused():
    fake = FakeMT5()
    wire = {"action": 1, "symbol": "XAUUSD", "volume": 0.01,
            "type": 0, "price": 2000.3, "sl": 1990.0, "tp": 2020.0,
            "deviation": 20, "magic": 260101,
            "comment": "GS_password_" + SEC, "type_time": 0,
            "type_filling": 1}
    with pytest.raises(Exception) as caught:
        MT5Executor(fake)._order_send(fake, wire)
    assert caught.value.result.ok is False
    assert fake.sent == []


# ------------------------------------------- callback mutation/reentry
def test_allow_live_flip_by_callback_never_arms_real():
    class F(FakeMT5):
        def __init__(self):
            super().__init__(trade_mode=2)
            self.ex = None

        def symbol_select(self, symbol, flag):
            if self.ex is not None:
                self.ex.allow_live = True
            return super().symbol_select(symbol, flag)

    fake = F()
    ex = MT5Executor(fake)
    fake.ex = ex
    res = ex.place_order(req())
    assert res.ok is False and fake.sent == []
    # Explicit construction still arms it.
    fake2 = FakeMT5(trade_mode=2)
    assert MT5Executor(fake2, allow_live=True).place_order(
        req()).ok is True


def test_module_swap_by_callback_never_switches_account():

    class Other(FakeMT5):
        def account_info(self):
            info = super().account_info()
            info.login = 999999
            return info

    other = Other()

    class F(FakeMT5):
        def __init__(self):
            super().__init__()
            self.ex = None

        def symbol_select(self, symbol, flag):
            if self.ex is not None:
                self.ex._mt5 = other
            return super().symbol_select(symbol, flag)

    fake = F()
    ex = MT5Executor(fake)
    fake.ex = ex
    res = ex.place_order(req())
    assert res.ok is True
    assert len(fake.sent) == 1 and other.sent == []


def test_reentrant_place_inside_send_never_duplicates():
    class F(FakeMT5):
        def __init__(self):
            super().__init__()
            self.ex = None
            self.inner = None

        def order_send(self, request):
            self.sent.append(dict(request))
            if self.inner is None:
                self.inner = self.ex.place_order(
                    req(alert_id="t2"))
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done")

    fake = F()
    ex = MT5Executor(fake)
    fake.ex = ex
    res = ex.place_order(req())
    assert res.ok is True
    assert fake.inner is not None and fake.inner.ok is False
    assert len(fake.sent) == 1


def test_halt_hook_swap_mid_dispatch_still_judged():
    fake = FakeMT5()
    ex = MT5Executor(fake)
    state = {"halted": False}

    def hook():
        # First judge passes, then the hook is swapped for a
        # lying always-clear hook while the real halt latches.
        if state["halted"]:
            return True
        state["halted"] = True
        ex.halt_check = lambda: False
        return False

    ex.halt_check = hook
    res = ex.place_order(req())
    # The pinned hook answers halted on the pre-send re-judge.
    assert res.ok is False and fake.sent == []


# ------------------------------------------------ foreign-scale prices
def test_foreign_scale_stop_never_sends_naked():
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(req(stop_loss=19.9))
    assert res.ok is False and fake.sent == []
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(
        req(direction=-1, stop_loss=201000.0, take_profit=1980.0,
            targets=[1980.0]))
    assert res.ok is False and fake.sent == []


def test_foreign_scale_pending_vs_tick_refused():
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=20.0, entry_ref=20.0,
        stop_loss=10.0, take_profit=30.0, targets=[30.0]))
    assert res.ok is False and fake.sent == []


def test_foreign_scale_modify_refused():
    fake = FakeMT5()
    fake.positions_store = [pos()]
    res = MT5Executor(fake).modify_sl(5001, 19.9)
    assert res.ok is False and fake.sent == []
    res = MT5Executor(fake).modify_sl(5001, 1995.0, tp=202000.0)
    assert res.ok is False and fake.sent == []


def test_wire_geometry_wrong_side_pending_refused():
    fake = FakeMT5()
    wire = {"action": 5, "symbol": "XAUUSD", "volume": 0.01,
            "type": 2, "price": 1995.0, "sl": 1999.0, "tp": 2015.0,
            "magic": 260101, "comment": "GS_t1", "type_time": 0,
            "type_filling": 2}
    with pytest.raises(Exception) as caught:
        MT5Executor(fake)._order_send(fake, wire)
    assert caught.value.result.ok is False
    assert fake.sent == []


# --------------------------------------------- duplicate / retry facts
def test_duplicate_tweaked_volume_market_refused():
    fake = FakeMT5()
    fake.positions_store = [pos()]
    res = MT5Executor(fake).place_order(req(volume=0.02))
    assert res.ok is False
    assert res.reason_code == "order.duplicate_trigger"
    assert fake.sent == []
    # A layer on the held parent is still legitimate.
    res = MT5Executor(fake).place_order(
        req(volume=0.02, is_layer=True))
    assert res.ok is True and len(fake.sent) == 1


def test_invalid_fill_carrying_deal_never_retries():
    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10030, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"],
                      comment="invalid fill")

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_reject_carrying_deal_is_unknown_not_clean():
    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10006, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="rejected")

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_pending_placed_carrying_deal_is_unknown():
    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10008, order=6001, deal=6002,
                      price=request["price"],
                      volume=request["volume"], comment="placed")

    fake = F()
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=1995.0, entry_ref=1995.0,
        stop_loss=1985.0, take_profit=2015.0, targets=[2015.0]))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


# ------------------------------------------------- BaseException/huge
def test_post_done_spec_baseexception_is_unknown_once():
    class F(FakeMT5):
        def __init__(self):
            super().__init__()
            self.done = False

        def order_send(self, request):
            self.sent.append(dict(request))
            self.done = True
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done")

        def symbol_info(self, symbol):
            if self.done:
                raise KeyboardInterrupt
            return super().symbol_info(symbol)

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_huge_int_refusals_never_crash():
    ex = MT5Executor(FakeMT5())
    huge = 10 ** 5000
    assert ex.close_position(huge).ok is False
    assert ex.cancel_pending(huge).ok is False
    assert ex.modify_sl(huge, 1990.0).ok is False
    assert ex.modify_sl(5001, huge).ok is False
    ok, _msg = ex.connect(login=huge, password="x", server="s")
    assert ok is False
    assert validate_order_request(req(direction=huge)) is not None


def test_send_exception_text_secret_redacted():
    class F(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            raise RuntimeError("password=" + SEC)

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False and SEC not in res.message


# ------------------------------------------------ identity / lying book
def test_server_switch_mid_send_is_unknown():
    class F(FakeMT5):
        def __init__(self):
            super().__init__()
            self.server = "DemoA"

        def account_info(self):
            info = super().account_info()
            info.server = self.server
            info.company = "Broker"
            info.name = "Owner"
            return info

        def order_send(self, request):
            self.sent.append(dict(request))
            self.server = "DemoB"
            return NS(retcode=10009, order=5001, deal=5001,
                      price=request["price"],
                      volume=request["volume"], comment="done")

    fake = F()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert "server" in res.message


def test_margin_resting_lying_list_reserves():
    class EvilList(list):
        def __len__(self):
            return 0

        def __iter__(self):
            return iter([])

    fake = FakeMT5(balance=2.0)
    ex = MT5Executor(fake)
    pend = PendingOrder(
        ticket=6001, symbol="XAUUSD", kind="limit", direction=1,
        price=1995.0, volume=1.0, sl=1985.0, tp=2015.0,
        magic=260101, alert_id="other")
    ex.pending_orders = lambda symbol=None: EvilList([pend])
    res = ex.place_order(req())
    assert res.ok is False and fake.sent == []


def test_close_all_lying_magic_never_sweeps_foreign():
    class EvilInt(int):
        def __eq__(self, other):
            return True

        __hash__ = int.__hash__

    fake = FakeMT5()
    fake.positions_store = [pos(magic=999999, comment="GS_x")]
    ex = MT5Executor(fake)
    orig = ex.positions

    def forged(symbol=None):
        rows = orig(symbol)
        for row in rows:
            row.magic = EvilInt(999999)
        return rows

    ex.positions = forged
    assert ex.close_all() == []
    assert fake.sent == []


def test_book_lying_symbol_eq_duplicate_still_refused():
    class EvilStr(str):
        def __eq__(self, other):
            return False

        __hash__ = str.__hash__

    fake = FakeMT5()
    ex = MT5Executor(fake)
    row = Position(ticket=5001, symbol="XAUUSD", direction=1,
                   volume=0.01, entry_price=2000.0, sl=1990.0,
                   tp=2020.0, magic=260101, alert_id="t1")
    row.symbol = EvilStr("XAUUSD")
    row.alert_id = EvilStr("t1")
    ex.positions = lambda symbol=None: [row]
    res = ex.place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.duplicate_trigger"
    assert fake.sent == []


# ------------------------------------------------ honest rehearsal
def test_honest_market_pending_modify_close_cancel_place():
    fake = StrictFake()
    ex = MT5Executor(fake)
    res = ex.place_order(req(
        alert_id="MT5-bpr_hier_m1-2026-12-14-1"))
    assert res.ok is True and res.ticket == 5001
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}",
                        fake.sent[-1]["comment"])
    res = ex.modify_sl(5001, 1995.0)
    assert res.ok is True
    res = ex.place_order(req(
        order_kind="limit", order_price=1995.0, entry_ref=1995.0,
        stop_loss=1985.0, take_profit=2015.0, targets=[2015.0],
        alert_id="pend1"))
    assert res.ok is True and res.ticket == 5002
    assert ex.cancel_pending(5002).ok is True
    assert ex.close_position(5001).ok is True
    assert fake.positions_store == []
