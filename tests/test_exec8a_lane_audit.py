"""Exec round8 slice A — MT5 order-send boundary + demo gate.

Fresh angles beyond rounds 2-7: the demo gate lived only in the
runner, so MT5Executor.place_order itself sent on real/contest/
unknown accounts (and on a disconnected terminal, and with
trade_allowed/trade_expert false); an account flipping to real
between the margin gate and the send (or between filling retries)
rode the stale snapshot.  Deviation's $2 cap only applied when
spread > 0.  OrderResult contradiction was judged AFTER junk
reason/retcode dress was sanitized away.  Modify preserved a
wrong-side existing TP.  A broker-mutated request dict rode the
comment/deviation local-retry resend.  DONE with order=0 booked
the DEAL ticket as the position ticket.  Respelled twin fields on
symbol/tick/result/position structs were ignored.  Read-only
(CoW) rate arrays rehearse the owner 2026-12-17 failure shape.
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
    OrderRequest,
    OrderResult,
    normalize_order_result,
)
from goldenswing.execution.mt5 import MT5Executor, build_ladder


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


class FlipAccountFake(FakeMT5):
    """account_info trade_mode from a script; last value repeats."""

    def __init__(self, modes, **kw):
        super().__init__(**kw)
        self.modes = list(modes)
        self.acct_calls = 0

    def account_info(self):
        self.acct_calls += 1
        mode = self.modes[min(self.acct_calls - 1,
                              len(self.modes) - 1)]
        info = super().account_info()
        info.trade_mode = mode
        return info


# ---------------------------------------------------------- demo gate
@pytest.mark.parametrize("mode", [2, 1, -1, 3, "0", None, True,
                                  0.0, Decimal(0), Fraction(0)])
def test_place_market_non_demo_never_sends(mode):
    fake = FakeMT5(trade_mode=mode)
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert fake.sent == []


@pytest.mark.parametrize("mode", [2, 1, "0", None])
def test_place_pending_non_demo_never_sends(mode):
    fake = FakeMT5(trade_mode=mode)
    res = MT5Executor(fake).place_order(req(
        order_kind="limit", order_price=1995.0,
        stop_loss=1985.0, take_profit=2015.0, targets=[2015.0]))
    assert res.ok is False
    assert fake.sent == []


def test_account_flips_real_between_gate_and_send():
    # Margin gate judges twice (demo, demo); the send-boundary
    # re-check is the third read and must catch the flip.
    fake = FlipAccountFake([0, 0, 2])
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert fake.sent == []


def test_account_flips_real_between_filling_retries():
    class FlipFill(FlipAccountFake):
        def order_send(self, request):
            self.sent.append(dict(request))
            if len(self.sent) == 1:
                return NS(retcode=10030, order=0, deal=0,
                          price=0.0, volume=0.0,
                          comment="invalid fill")
            return NS(retcode=10009, order=5001, deal=5001,
                      price=2000.3, volume=0.01, comment="done")

    fake = FlipFill([0, 0, 0, 2])
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    # Size8b re-judges margin/demo at every send boundary:
    # the flip is caught before the FIRST send now.
    assert len(fake.sent) == 0      # no attempt ever sent


def test_disconnected_terminal_never_sends():
    class Down(FakeMT5):
        def terminal_info(self):
            return NS(connected=False, build=3815)

    fake = Down()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert fake.sent == []


@pytest.mark.parametrize("field", ["trade_allowed", "trade_expert"])
@pytest.mark.parametrize("value", [False, 0, "yes", None.__class__])
def test_trade_disabled_account_never_sends(field, value):
    class Disabled(FakeMT5):
        def account_info(self):
            info = super().account_info()
            setattr(info, field, value)
            return info

    fake = Disabled()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert fake.sent == []


def test_allow_live_exact_true_only():
    fake = FakeMT5(trade_mode=2)
    res = MT5Executor(fake, allow_live=True).place_order(req())
    assert res.ok is True
    for junk in ("yes", 1, [True]):
        fake = FakeMT5(trade_mode=2)
        res = MT5Executor(fake, allow_live=junk).place_order(req())
        assert res.ok is False
        assert fake.sent == []


def test_demo_qualified_candidate_composed_rehearsal():
    fake = FakeMT5()
    ex = MT5Executor(fake)
    res = ex.place_order(req(alert_id="a;b\nDROP"))
    # alert_id control char refuses in validation: never sent.
    assert res.ok is False and fake.sent == []
    res = ex.place_order(req(alert_id="bpr_hier_m1"))
    assert res.ok is True and res.ticket == 5001
    sent = fake.sent[0]
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", sent["comment"])
    assert sent["volume"] == 0.01 and sent["magic"] == 260101
    assert sent["type_time"] == 0 and "expiration" not in sent
    assert 0 <= sent["deviation"] <= 200


# ------------------------------------------------------------- deviation
def test_deviation_cap_applies_at_zero_spread():
    fake = FakeMT5(tick_script=[(2000.0, 2000.0, 0)] * 4)
    res = MT5Executor(fake, deviation=100_000).place_order(req())
    assert res.ok is True
    # $2.00 cap at point 0.01 = 200 points, spread or no spread.
    assert fake.sent[0]["deviation"] <= 200


def test_deviation_incoherent_point_is_conservative_on_close():
    class Incoherent(FakeMT5):
        def symbol_info(self, symbol):
            info = super().symbol_info(symbol)
            info.point = 0.001        # digits=2: incoherent
            return info

    fake = Incoherent()
    fake.positions_store = [pos()]
    res = MT5Executor(fake, deviation=100_000).close_position(5001)
    # Deviation sent is conservative; the incoherent spec then
    # fails the fill closed to unknown (pre-existing), never ok.
    assert fake.sent[0]["deviation"] <= 20
    assert res.ok is False


# ------------------------------------------- contradictory result dress
@pytest.mark.parametrize("kw", [
    {"retcode": "10006"}, {"retcode": Decimal(10006)},
    {"retcode": 10006.0}, {"retcode": Fraction(10006)},
    {"retcode": True}, {"reason_code": {"x": 1}},
    {"reason_code": "x" * 100}, {"reason_code": 123},
    {"reason_code": b"order.x"},
])
def test_ok_result_junk_contradiction_not_sanitized_away(kw):
    res = OrderResult(True, ticket=5001, price=2000.3,
                      volume=0.01, **kw)
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    forged = NS(ok=True, ticket=5001, price=2000.3, volume=0.01,
                message="", bid=None, ask=None,
                retcode=kw.get("retcode"),
                reason_code=kw.get("reason_code"))
    assert normalize_order_result(forged).ok is False


def test_ok_result_clean_shapes_stay_ok():
    for kw in ({}, {"retcode": 0}, {"retcode": 10009},
               {"retcode": 10010}, {"reason_code": ""},
               {"retcode": np.int64(10009)}):
        assert OrderResult(True, ticket=5001, **kw).ok is True


# ------------------------------------------------- modify / close truth
@pytest.mark.parametrize("ptype,entry,tp,sl", [
    (0, 2000.0, 1995.0, 1995.0),      # long TP below entry
    (1, 2000.0, 2005.0, 2005.0),      # short TP above entry
])
def test_modify_preserving_wrong_side_existing_tp_refuses(
        ptype, entry, tp, sl):
    fake = FakeMT5()
    # Unreadable tick: the market-side check cannot run, so the
    # entry-side coherence of the EXISTING tp is the only guard
    # against rewriting a wrong-side take-profit blind.
    fake.symbol_info_tick = lambda symbol: NS(
        bid="x", ask="y", time=0)
    fake.positions_store = [pos(type=ptype, price_open=entry,
                                sl=1990.0 if ptype == 0 else 2010.0,
                                tp=tp)]
    res = MT5Executor(fake).modify_sl(5001, sl)
    assert res.ok is False
    assert fake.sent == []


def test_done_deal_ticket_is_not_position_identity():
    class DealOnly(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10009, order=0, deal=7001,
                      price=2000.3, volume=0.01, comment="done")

    fake = DealOnly()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.ticket != 7001
    assert res.reason_code == "order.unknown_broker"


def test_partial_fill_booked_truthful_volume():
    class Partial(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10010, order=5001, deal=5002,
                      price=2000.3, volume=0.01, comment="partial")

    fake = Partial()
    res = MT5Executor(fake).place_order(req(volume=0.02))
    assert res.ok is True
    assert res.volume == 0.01 and res.retcode == 10010


def test_close_wrong_ticket_row_never_sends():
    fake = FakeMT5()
    fake.positions_store = [pos(ticket=9999, type=1)]
    # positions_get(ticket=5001) filters in the fake; force the
    # foreign-row shape a lying terminal could return.
    fake.positions_get = lambda symbol=None, ticket=None: \
        list(fake.positions_store)
    res = MT5Executor(fake).close_position(5001)
    assert res.ok is False
    assert fake.sent == []


# ------------------------------------------- mutated request / flipping
def test_broker_mutated_request_not_carried_into_local_retry():
    class Mutator(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            if len(self.sent) == 1:
                request["volume"] = 50.0
                request["magic"] = 999999
                request["price"] = 1.0
                self._last_error = (
                    -2, 'Invalid "comment" argument')
                return None
            return NS(retcode=10009, order=5001, deal=5001,
                      price=2000.3, volume=0.01, comment="done")

    fake = Mutator()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is True
    assert fake.sent[1]["volume"] == 0.01
    assert fake.sent[1]["magic"] == 260101
    assert fake.sent[1]["price"] == pytest.approx(2000.3)


def test_flipping_executor_magic_judged_once():
    class FlipMagic(MT5Executor):
        def __init__(self, fake):
            self._seq = [260101, 999999, 999999]
            super().__init__(fake)

        @property
        def magic(self):
            return self._seq.pop(0) if len(self._seq) > 1 \
                else self._seq[0]

        @magic.setter
        def magic(self, value):
            pass

    fake = FakeMT5()
    res = FlipMagic(fake).place_order(req())
    assert res.ok is True
    assert fake.sent[0]["magic"] == 260101


# ------------------------------------------------------ respelled twins
def test_symbol_info_respelled_twin_refuses():
    class Twin(FakeMT5):
        def symbol_info(self, symbol):
            info = super().symbol_info(symbol)
            info.tradeMode = 0        # twin of trade_mode=4
            return info

    fake = Twin()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert fake.sent == []


@pytest.mark.parametrize("mode", [None, "4", 5, 99, True, 4.0])
def test_symbol_trade_mode_unknown_never_sends(mode):
    fake = FakeMT5(symbol_trade_mode=mode)
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert fake.sent == []


def test_tick_respelled_twin_refuses():
    class TwinTick(FakeMT5):
        def symbol_info_tick(self, symbol):
            tick = super().symbol_info_tick(symbol)
            tick.Bid = 1.0
            return tick

    fake = TwinTick()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert fake.sent == []


def test_result_respelled_twin_is_unknown_not_done():
    class TwinRes(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            return NS(retcode=10009, Retcode=10006, order=5001,
                      deal=5001, price=2000.3, volume=0.01,
                      comment="done")

    fake = TwinRes()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    assert len(fake.sent) == 1


def test_position_row_respelled_twin_refuses_close():
    fake = FakeMT5()
    row = pos()
    row.Type = 1                      # twin of type=0
    fake.positions_store = [row]
    res = MT5Executor(fake).close_position(5001)
    assert res.ok is False
    assert fake.sent == []


def test_send_boundary_second_rounding_geometry():
    # digits=0 grid: price 2000.3 and sl 2000.29 both round to
    # 2000 — sl == entry must refuse at the send boundary itself,
    # never reach order_send.
    fake = FakeMT5(digits=0, point=1.0)
    calls = []
    fake.order_send = lambda r: calls.append(r)
    ex = MT5Executor(fake)
    res = ex._send_with_fillings({
        "action": 1, "symbol": "XAUUSD", "volume": 0.01,
        "type": 0, "price": 2000.3, "sl": 2000.29, "tp": 2020.0,
        "deviation": 20, "magic": 260101, "comment": "GS_t1",
        "type_time": 0})
    assert res.ok is False
    assert calls == []


# ------------------------------------------------------------ CoW arrays
def test_copy_rates_readonly_array_cow():
    class ReadOnly(FakeMT5):
        def copy_rates_from_pos(self, symbol, tf, start, count):
            arr = super().copy_rates_from_pos(
                symbol, tf, start, count)
            arr = arr.copy()
            arr.flags.writeable = False
            self.rates_arr = arr
            return arr

    fake = ReadOnly()
    df = MT5Executor(fake).copy_rates_h1("XAUUSD", 50)
    assert len(df) == 50
    assert fake.rates_arr.flags.writeable is False
    assert float(df["close"].iloc[-1]) > 0


def test_readonly_array_dress_on_request_fields():
    fake = FakeMT5()
    vol = np.array(0.01)
    vol.flags.writeable = False
    res = MT5Executor(fake).place_order(req(volume=vol))
    assert res.ok is False and fake.sent == []
    targets = np.array([2020.0])
    targets.flags.writeable = False
    res = MT5Executor(fake).place_order(req(targets=targets))
    assert res.ok is False and fake.sent == []


def test_honest_numeric_dress_places_identity_dress_refuses():
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(req(
        volume=Decimal("0.01"), stop_loss=Fraction(1990),
        take_profit=np.float64(2020.0)))
    assert res.ok is True
    for kw in ({"direction": Decimal(1)}, {"magic": Decimal(7)},
               {"direction": Fraction(1)}):
        fake = FakeMT5()
        res = MT5Executor(fake).place_order(req(**kw))
        assert res.ok is False and fake.sent == []


def test_build_ladder_envelope():
    zone = {"bottom": 1990.0, "top": 2010.0}
    assert build_ladder(direction=1, entry_ref=2000.0, zone=zone,
                        lots=1e12) == []
    assert build_ladder(direction=1, entry_ref=1e12, zone=zone,
                        lots=0.03) == []
    assert build_ladder(
        direction=1, entry_ref=2000.0,
        zone={"bottom": 1990.0, "top": 1e12}, lots=0.03) == []
    ok = build_ladder(direction=1, entry_ref=2000.0, zone=zone,
                      lots=0.10, volume_step=0.01,
                      volume_min=0.01)
    assert ok and all(1990.0 <= lvl <= 2010.0 for lvl, _ in ok)
