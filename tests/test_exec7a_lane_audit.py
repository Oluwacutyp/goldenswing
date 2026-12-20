"""Exec round7 slice A — broker wire audit, fresh angles.

Beyond round6: lying subclasses judged on stored vs claimed
values (float/str/dict/list/datetime), TOCTOU flipping
request/tick/row/result between validate and send/book,
duplicate/respelled JSON keys and NaN constants on the worker
wire, epsilon/denormal magnitudes, containers dying or lying
mid-iteration, masked/incoherent rate bars, ticket identity
coercions (float ticket), kind-vs-retcode mismatch on the
isolated wire, wire book rows with wrong-side TP/SL, absurd
magic/open_time and control-char identity, feed wire junk
(open_positions/tick/frame/warm_tfs), and unknown-outcome
never duplicate-retried in a composed strict-fake rehearsal.
"""
from __future__ import annotations

import json
import queue
import re
import time
from decimal import Decimal
from types import SimpleNamespace as NS

import numpy as np
import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    AccountState,
    OrderRequest,
    OrderResult,
    _num,
    validate_order_request,
)
from goldenswing.execution.mt5 import (
    MT5Executor,
    MT5Unavailable,
    _alert_id_of,
    build_ladder,
    safe_order_comment,
)
from goldenswing.execution.mt5_isolated import (
    IsolatedMT5Executor,
    IsolatedMT5Feed,
    _WorkerClient,
)
from goldenswing.execution.mt5_worker import _load_mt5_module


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


class EvilFloat(float):
    """Stored value != __float__ claim."""
    def __new__(cls, stored, claim):
        obj = float.__new__(cls, stored)
        obj.claim = claim
        return obj

    def __float__(self):
        return self.claim


class EvilStr(str):
    """Stored text != len/iter/eq/slice claim."""
    def __new__(cls, stored, claim):
        obj = str.__new__(cls, stored)
        obj.claim = claim
        return obj

    def __len__(self):
        return len(self.claim)

    def __iter__(self):
        return iter(self.claim)

    def __eq__(self, other):
        return self.claim == other

    def __hash__(self):
        return hash(self.claim)

    def __getitem__(self, item):
        return self.claim[item]


class EvilInt(int):
    """Stored value != __eq__ claim."""
    def __new__(cls, stored, claim):
        obj = int.__new__(cls, stored)
        obj.claim = claim
        return obj

    def __eq__(self, other):
        return self.claim == other

    def __hash__(self):
        return hash(self.claim)


# ------------------------------------------------ stored vs claimed
def test_num_arbitrary_float_hook_and_lying_decimal_refused():
    class Claim:
        def __float__(self):
            return 2000.0

    class EvilDecimal(Decimal):
        def __float__(self):
            return 2000.0

    assert _num(Claim()) is None
    assert _num(EvilDecimal(5)) == 5.0      # stored, not claim
    assert _num(Decimal("2000.5")) == 2000.5


def test_place_lying_float_stop_sends_stored_not_claim():
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(
        req(stop_loss=EvilFloat(1990.0, 1500.0),
            take_profit=EvilFloat(2020.0, 2100.0)))
    assert res.ok is True
    assert fake.sent[0]["sl"] == 1990.0
    assert fake.sent[0]["tp"] == 2020.0


def test_place_lying_str_symbol_never_sends_foreign_stored():
    fake = FakeMT5()
    res = MT5Executor(fake).place_order(
        req(symbol=EvilStr("EURUSD", "XAUUSD")))
    # Judged on stored EURUSD: either refused (not in fake's
    # symbol universe / tick) or sent as EURUSD — never
    # validated as XAUUSD and sent as EURUSD.
    assert fake.sent == [] or str.__str__(fake.sent[0]["symbol"]) == "EURUSD"
    assert res.ok is False


def test_modify_lying_float_sl_sends_stored():
    fake = FakeMT5()
    fake.positions_store.append(pos())
    res = MT5Executor(fake).modify_sl(
        5001, EvilFloat(1995.0, 1500.0))
    assert res.ok is True
    assert fake.sent[0]["sl"] == 1995.0


def test_account_lying_currency_and_mode_fail_closed():
    fake = FakeMT5()
    acct = fake.account_info()
    acct.currency = EvilStr("USD\nEVIL", "USD")
    acct.trade_mode = EvilInt(2, 0)     # stored real, claims demo
    fake.account_info = lambda: acct
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).account_state()


def test_symbol_spec_foreign_stored_name_refused():
    fake = FakeMT5()
    info = fake.symbol_info("XAUUSD")
    info.name = EvilStr("EURUSD", "XAUUSD")
    fake.symbol_info = lambda s: info
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).symbol_spec("XAUUSD")


def test_alert_identity_control_and_respelled_never_journalled():
    assert _alert_id_of("GS_t1\nEVIL") == ""
    assert _alert_id_of("GS_t\u200b1") == ""
    assert _alert_id_of("GS_t\u04301") == ""        # homoglyph
    assert _alert_id_of(EvilStr("GS_evil", "GS_t1")) == "evil"
    assert _alert_id_of("GS_t1") == "t1"


def test_safe_comment_stored_text_and_strict_shape():
    out = safe_order_comment(EvilStr("GS:evil-id", "GS:t1"))
    assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", out)
    assert "evil" in out
    for raw in ("GS:\uff47\uff53_t1", "GS:t\u200b1",
                "GS:cafe\u0301", "GS:caf\u00e9"):
        out = safe_order_comment(raw)
        assert re.fullmatch(r"[A-Za-z0-9_]{1,24}", out), raw
    # NFC vs NFD identities stay distinct.
    assert safe_order_comment("GS:caf\u00e9") != \
        safe_order_comment("GS:cafe\u0301")


def test_order_result_lying_message_reason_and_epsilon_facts():
    res = OrderResult(
        True, ticket=7001, price=1e-300, volume=5e-324,
        message=EvilStr("x" * 20000, "ok"),
        reason_code=EvilStr("y" * 5000, "order.x"),
        bid=1e-300, ask=2000.0)
    assert res.price == 0.0 and res.volume == 0.0
    assert res.bid is None
    assert len(res.message) <= 10000
    assert res.reason_code is None or len(res.reason_code) <= 64
    assert type(res.message) is str


def test_account_state_lying_currency_login_float():
    state = AccountState(
        balance=10000.0, equity=10000.0, free_margin=10000.0,
        currency=EvilStr("USD\nEVIL", "USD"), login=123.0,
        trade_mode=EvilInt(2, 0))
    assert state.currency == ""
    assert state.login is None
    assert state.trade_mode == -1       # never demo on a claim


def test_validate_magic_bar_index_float_refused():
    assert validate_order_request(req(magic=260101.0)) is not None
    assert validate_order_request(req(bar_index=3.0)) is not None


# ------------------------------------------------------------- TOCTOU
def test_place_flipping_request_sends_one_coherent_read():
    base = req()
    counts = {}

    class Flip:
        def __getattr__(self, name):
            counts[name] = counts.get(name, 0) + 1
            if counts[name] > 2:
                if name == "direction":
                    return -1
                if name == "stop_loss":
                    return 2010.0
                if name == "take_profit":
                    return 1980.0
                if name == "symbol":
                    return "EURUSD"
            return getattr(base, name)

    fake = FakeMT5()
    res = MT5Executor(fake).place_order(Flip())
    assert res.ok is True
    assert fake.sent[0]["type"] == 0            # BUY, first read
    assert fake.sent[0]["symbol"] == "XAUUSD"
    assert fake.sent[0]["sl"] == 1990.0


def test_close_flipping_tick_and_row_send_snapshot():
    fake = FakeMT5()
    row = pos()
    fake.positions_store.append(row)
    reads = {"bid": 0}

    class FlipTick:
        @property
        def bid(self):
            reads["bid"] += 1
            return 2000.0 if reads["bid"] <= 2 else 1900.0

        @property
        def ask(self):
            return 2000.3

        @property
        def time(self):
            return int(time.time())

    fake.symbol_info_tick = lambda s: FlipTick()
    res = MT5Executor(fake).close_position(5001)
    assert res.ok is True
    assert fake.sent[0]["price"] == 2000.0
    assert fake.sent[0]["type"] == 1            # SELL closes long


def test_close_flipping_position_row_type_symbol_volume():
    fake = FakeMT5()
    counts = {}

    class FlipRow:
        def __getattr__(self, name):
            counts[name] = counts.get(name, 0) + 1
            stored = getattr(pos(), name)
            if counts[name] > 1:
                if name == "type":
                    return 1
                if name == "symbol":
                    return "EURUSD"
                if name == "volume":
                    return 5.0
            return stored

    fake.positions_get = lambda **kw: [FlipRow()]
    res = MT5Executor(fake).close_position(5001)
    assert res.ok is True
    assert fake.sent[0]["symbol"] == "XAUUSD"
    assert fake.sent[0]["volume"] == 0.01
    assert fake.sent[0]["type"] == 1


def test_place_flipping_result_facts_book_first_read():
    fake = FakeMT5()
    counts = {}

    class FlipRes:
        def __getattr__(self, name):
            first = {"retcode": 10009, "order": 7001,
                     "deal": 7001, "price": 2000.3,
                     "volume": 0.01, "comment": "done"}
            if name not in first:
                # Order10 twin contract: an honest wrapper
                # raises AttributeError for names it does
                # not carry (a KeyError here read as an
                # unreadable respelled twin and poisoned
                # the retcode); only canonical facts flip.
                raise AttributeError(name)
            counts[name] = counts.get(name, 0) + 1
            if counts[name] > 1:
                return {"retcode": 10006, "order": 9999,
                        "deal": 9999, "price": 1500.0,
                        "volume": 5.0, "comment": "evil"}[name]
            return first[name]

    fake.order_send = lambda r: FlipRes()
    res = MT5Executor(fake).place_order(req())
    assert res.ok is True
    assert res.ticket == 7001 and res.price == 2000.3
    assert res.volume == 0.01 and res.retcode == 10009


# ---------------------------------------------- containers / book rows
def test_positions_lying_list_and_dying_list_are_loud():
    class EvilList(list):
        def __iter__(self):
            return iter([pos()])

    fake = FakeMT5()
    fake.positions_get = lambda **kw: EvilList(
        [pos(ticket=9999, symbol="EURUSD")])
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).positions("XAUUSD")

    class DieList(list):
        def __iter__(self):
            yield pos()
            raise RuntimeError("die mid-iteration")

    fake = FakeMT5()
    fake.positions_get = lambda **kw: DieList([pos()])
    # Stored elements read past the dying hook: the real
    # book, never a bare RuntimeError mid-iteration.
    assert MT5Executor(fake).positions()[0].ticket == 5001


def test_position_volume_absurd_risk_capped_finite():
    # Pinned exec3 shape: the row stays visible, risk money
    # is the finite unknown cap — never inf/NaN exposure.
    fake = FakeMT5()
    fake.positions_store.append(pos(volume=1e308))
    out = MT5Executor(fake).positions()
    assert out[0].risk_money == 1e15


def test_closing_deal_lying_entry_and_position_id_never_price():
    fake = FakeMT5()
    deal = NS(ticket=9001, position_id=EvilInt(9999, 5001),
              entry=EvilInt(0, 1), time=int(time.time()),
              price=2010.0, profit=10.0, swap=0.0,
              commission=0.0, volume=0.01, reason=5,
              symbol="XAUUSD", type=1)
    fake.history_deals_get = lambda *a, **k: [deal]
    assert MT5Executor(fake).closing_deal(5001) is None


def test_closing_deal_identical_rows_without_ticket_dedup():
    fake = FakeMT5()
    deal = NS(ticket=None, position_id=5001, entry=1,
              time=int(time.time()), price=2010.0, profit=10.0,
              swap=0.0, commission=0.0, volume=0.01, reason=5,
              symbol="XAUUSD", type=1)
    fake.history_deals_get = lambda *a, **k: [deal, deal]
    out = MT5Executor(fake).closing_deal(5001)
    assert out["profit"] == 10.0


# ---------------------------------------------------------- copy_rates
_RATES_DTYPE = [("time", "i8"), ("open", "f8"), ("high", "f8"),
                ("low", "f8"), ("close", "f8"),
                ("tick_volume", "i8"), ("real_volume", "i8"),
                ("spread", "i8")]


@pytest.mark.parametrize("rows", [
    [(int(time.time()), -5.0, -10.0, 100.0, -5.0, -3, 0, 0)],
    [(int(time.time()), 2000.0, 1990.0, 2010.0, 2000.0, 3, 0, 0)],
    [(int(time.time()) + 10 ** 7, 2000.0, 2001.0, 1999.0,
      2000.5, 3, 0, 0)],
    [(int(time.time()), 2000.0, 2001.0, 1999.0, 2000.5, 3, 0, 0),
     (int(time.time()), 2000.0, 2001.0, 1999.0, 2000.5, 3, 0, 0)],
    [(int(time.time()), 1e-300, 1e-300, 1e-300, 1e-300, 3, 0, 0)],
])
def test_copy_rates_incoherent_bars_unavailable(rows):
    fake = FakeMT5()
    fake.copy_rates_from_pos = lambda *a, **k: np.array(
        rows, dtype=_RATES_DTYPE)
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).copy_rates_h1("XAUUSD", len(rows))


def test_copy_rates_masked_and_float_count_refused():
    fake = FakeMT5()
    arr = np.ma.array(
        [(int(time.time()), 2000.0, 2001.0, 1999.0, 2000.5,
          10, 0, 0)], dtype=_RATES_DTYPE,
        mask=[(False, True, False, False, False, False,
               False, False)])
    fake.copy_rates_from_pos = lambda *a, **k: arr
    with pytest.raises(MT5Unavailable):
        MT5Executor(fake).copy_rates_h1("XAUUSD", 1)
    with pytest.raises(MT5Unavailable):
        MT5Executor(FakeMT5()).copy_rates_h1("XAUUSD", 3.0)


# ------------------------------------------------------------ ladder
def test_build_ladder_lying_zone_direction_lots():
    class EvilDict(dict):
        def get(self, key, default=None):
            return {"bottom": 1980.0, "top": 2020.0}.get(
                key, default)

    assert build_ladder(
        direction=1, entry_ref=2000.0,
        zone=EvilDict(bottom=2100.0, top=2200.0),
        lots=0.03, rungs=3) == []
    assert build_ladder(
        direction=EvilInt(999, 1), entry_ref=2000.0,
        zone={"bottom": 1980.0, "top": 2020.0},
        lots=0.03, rungs=3) == []
    out = build_ladder(
        direction=1, entry_ref=EvilFloat(2000.0, 1500.0),
        zone={"bottom": 1980.0, "top": 2020.0},
        lots=EvilFloat(0.03, 0.01), rungs=3)
    assert out and abs(sum(v for _, v in out) - 0.03) < 1e-9
    assert out[0][0] == 2000.0


# ------------------------------------------------------- ticket identity
@pytest.mark.parametrize("ticket", [5001.0, Decimal(5001),
                                    "5001", True, 10 ** 30])
def test_ticket_coercions_never_send(ticket):
    fake = FakeMT5()
    fake.positions_store.append(pos())
    ex = MT5Executor(fake)
    assert ex.close_position(ticket).ok is False
    assert ex.cancel_pending(ticket).ok is False
    assert ex.modify_sl(ticket, 1995.0).ok is False
    assert fake.sent == []


# ------------------------------------------------------- isolated wire
def _iso(reply):
    return IsolatedMT5Executor(
        client=NS(_executor_kwargs={},
                  call=lambda *a, **k: reply))


def test_wire_kind_retcode_mismatch_is_unknown():
    market = _iso({"ok": True, "ticket": 7001, "price": 2000.3,
                   "volume": 0.01, "retcode": 10008}
                  ).place_order(req())
    assert market.ok is False
    assert market.reason_code == "order.unknown_broker"
    pending = _iso({"ok": True, "ticket": 7001, "price": 1995.0,
                    "volume": 0.01, "retcode": 10009}
                   ).place_order(req(order_kind="limit",
                                     order_price=1995.0))
    assert pending.ok is False
    assert pending.reason_code == "order.unknown_broker"
    placed = _iso({"ok": True, "ticket": 7001, "price": 1995.0,
                   "volume": 0.01, "retcode": 10008}
                  ).place_order(req(order_kind="limit",
                                    order_price=1995.0))
    assert placed.ok is True


def test_wire_pending_placed_facts_must_match_request():
    res = _iso({"ok": True, "ticket": 7001, "price": 1900.0,
                "volume": 0.01, "retcode": 10008}
               ).place_order(req(order_kind="limit",
                                 order_price=1995.0))
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"


def test_wire_place_lying_volume_sends_stored():
    captured = {}

    def call(method, args=None, **kw):
        captured.update(args or {})
        return {"ok": True, "ticket": 7001, "price": 2000.3,
                "volume": 0.01, "retcode": 10009}

    ex = IsolatedMT5Executor(
        client=NS(_executor_kwargs={}, call=call))
    res = ex.place_order(req(volume=EvilFloat(0.01, 5.0)))
    assert res.ok is True
    assert captured["request"]["volume"] == 0.01


@pytest.mark.parametrize("over", [
    {"tp": 1500.0}, {"magic": 2 ** 70},
    {"alert_id": "t1\nEVIL"}, {"open_time": 10 ** 18},
    {"symbol": "XAU;USD"}, {"sl": 1e-300},
])
def test_wire_position_row_incoherent_is_loud(over):
    row = {"ticket": 5001, "symbol": "XAUUSD", "direction": 1,
           "volume": 0.01, "entry_price": 2000.0, "sl": 1990.0,
           "tp": 2020.0, "magic": 260101, "alert_id": "t1",
           "open_time": int(time.time()), "risk_money": 10.0}
    row.update(over)
    with pytest.raises(RuntimeError):
        _iso([row]).positions()


@pytest.mark.parametrize("over", [
    {"sl": 1999.0}, {"tp": 1990.0}, {"magic": 2 ** 70},
    {"alert_id": "t\u200b1"},
])
def test_wire_pending_row_incoherent_is_loud(over):
    row = {"ticket": 5001, "symbol": "XAUUSD", "kind": "limit",
           "direction": 1, "price": 1995.0, "volume": 0.01,
           "sl": 1985.0, "tp": 2015.0, "magic": 260101,
           "alert_id": "t1"}
    row.update(over)
    with pytest.raises(RuntimeError):
        _iso([row]).pending_orders()


@pytest.mark.parametrize("respelled", [
    "free_m\u0430rgin", "ｆree_margin", "free_margin\u200b",
    "free-margin", "freeMargin", "FREE_MARGIN",
])
def test_wire_account_respelled_key_is_corrupt(respelled):
    reply = {"balance": 10000.0, "equity": 10000.0,
             "free_margin": 10000.0, "currency": "USD",
             "connected": True, "trade_mode": 0,
             respelled: 999999.0}
    with pytest.raises((RuntimeError, TypeError)):
        _iso(reply).account_state()


def test_wire_close_all_duplicate_tickets_unknown():
    rows = [{"ok": True, "ticket": 5001, "price": 2000.0,
             "volume": 0.01, "retcode": 10009}] * 2
    out = _iso(rows).close_all()
    assert all(not r.ok for r in out)


def test_wire_modify_close_magnitudes_and_ticket_float_refused():
    captured = {}

    def call(method, args=None, **kw):
        captured[method] = args
        return {"ok": True, "ticket": 5001, "price": 2000.0,
                "volume": 0.01, "retcode": 10009}

    ex = IsolatedMT5Executor(
        client=NS(_executor_kwargs={}, call=call))
    assert ex.modify_sl(5001, 1e308).ok is False
    assert ex.modify_sl(5001, EvilFloat(1995.0, 1500.0)).ok
    assert captured["executor.modify_sl"]["sl"] == 1995.0
    assert ex.close_position(5001, volume=1e308).ok is False
    assert ex.cancel_pending(5001.0).ok is False
    assert "executor.close_position" not in captured
    assert "executor.cancel_pending" not in captured


# ------------------------------------------------------------ feed wire
def _feed(reply):
    from goldenswing.feed.mt5 import MT5FeedConfig
    feed = IsolatedMT5Feed.__new__(IsolatedMT5Feed)
    feed.cfg = MT5FeedConfig()
    feed.client = NS(call=lambda *a, **k: reply,
                     last_symbol=None)
    feed._connected = False
    return feed


def test_feed_open_positions_junk_row_is_loud():
    with pytest.raises(RuntimeError):
        _feed([{"ticket": "x", "volume": -5}]).open_positions()
    good = [{"ticket": 5001, "symbol": "XAUUSD", "direction": 1,
             "volume": 0.01, "entry_price": 2000.0, "sl": 1990.0,
             "tp": 2020.0, "magic": 260101, "comment": "GS_t1",
             "open_time": int(time.time())}]
    assert _feed(good).open_positions()[0]["ticket"] == 5001


def test_feed_tick_spread_age_and_respelled_key():
    assert _feed({"bid": 2000.0, "ask": 2100.0,
                  "time": None}).tick() is None
    assert _feed({"bid": 2000.0, "ask": 2000.3,
                  "time": "2020-01-01T00:00:00+00:00"}
                 ).tick() is None
    assert _feed({"bid": 2000.0, "ask": 2000.3, "time": None,
                  "b\u0456d": 1.0}).tick() is None
    assert _feed({"bid": 2000.0, "ask": 2000.3,
                  "time": None}).tick()["ask"] == 2000.3


def test_feed_frame_incoherent_is_loud():
    junk = {"__dataframe__": True, "columns": ["open", "open"],
            "index": ["2026-01-01", "2026-01-01"],
            "rows": [[-5.0, float("nan")], [-5.0, 1.0]]}
    with pytest.raises(RuntimeError):
        _feed(junk).bars("M1", 2)
    junk2 = {"__dataframe__": True,
             "columns": ["open", "high", "low", "close",
                         "volume"],
             "index": ["2026-01-02T00:00:00+00:00",
                       "2026-01-01T00:00:00+00:00"],
             "rows": [[2000.0, 2001.0, 1999.0, 2000.5, 10],
                      [2000.0, 1990.0, 2010.0, 2000.5, -1]]}
    with pytest.raises(RuntimeError):
        _feed(junk2).bars("M1", 2)


def test_feed_warm_tfs_and_bars_count_coercions_refused():
    with pytest.raises(RuntimeError):
        _feed(["M1", "m1", "M\u200b1", ""]).warm_tfs()
    assert _feed(["M1", "H1"]).warm_tfs() == ("M1", "H1")
    with pytest.raises((RuntimeError, TypeError, ValueError)):
        _feed({"__dataframe__": True, "columns": [],
               "index": [], "rows": []}).bars_for(
                   "XAUUSD", "M1", "10")
    with pytest.raises((RuntimeError, TypeError, ValueError)):
        _feed({}).bars("m1", 10)


# ------------------------------------------------------- worker protocol
def _client_with_lines(lines):
    client = _WorkerClient.__new__(_WorkerClient)
    client._next_id = 0
    client._feed_cfg = None
    client._lines = queue.Queue()
    for line in lines:
        client._lines.put(line)
    client._proc = NS(
        pid=123,
        stdin=NS(write=lambda b: len(b), flush=lambda: None),
        kill=lambda: None)
    client._reader_abandon = NS(set=lambda: None)
    client.on_native_kill = None
    client.marker_path = None
    return client


@pytest.mark.parametrize("line", [
    b'{"id":999,"id":1,"ok":false,"ok":true,"result":{"ok":true}}',
    b'{"id":1,"ok":true,"result":NaN}',
    b'{"id":1,"ok":true,"result":Infinity}',
    b'{"id":1,"ok":true,"result":{},"result":{"ok":true}}',
])
def test_worker_reply_duplicate_keys_and_nan_never_success(line):
    with pytest.raises(RuntimeError):
        _client_with_lines([line])._request(
            "executor.place_order", {}, timeout=5)


def test_worker_main_duplicate_keys_and_nan_never_dispatch():
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, "-m", "goldenswing.execution.mt5_worker"],
        input='{"id":1,"id":2,"method":"ping","args":{}}\n'
              '{"id":3,"method":"ping","args":{"x":NaN}}\n'
              '{"id":4,"method":"ping","args":{}}\n',
        capture_output=True, text=True, timeout=60,
        cwd=str(root), check=False)
    replies = [json.loads(line)
               for line in proc.stdout.splitlines() if line.strip()]
    assert proc.returncode == 0, proc.stderr
    assert replies[0]["ok"] is False
    assert replies[1]["ok"] is False
    assert replies[2]["ok"] is True


def test_worker_mt5_module_junk_falsy_never_real_terminal():
    for spec in ([], 0, False, {}, 123):
        with pytest.raises((TypeError, ValueError)):
            _load_mt5_module(spec, {})
    assert _load_mt5_module(None, {}) is None


# ------------------------------------------- composed strict-fake rehearsal
class _StrictFake(FakeMT5):
    """Terminal-strict: comment alnum+underscore <=24, filling
    modes, volume step and stops level via FakeMT5._validate;
    scripted invalid-fill, partial fill and a send that books
    then raises (unknown outcome)."""

    def __init__(self):
        super().__init__(stops_level_points=50)
        self.script = []

    def order_send(self, request):
        comment = request.get("comment", "")
        assert re.fullmatch(r"[A-Za-z0-9_]{0,24}", comment), comment
        assert request.get("type_filling") in (None, 0, 1, 2)
        if self.script:
            action = self.script.pop(0)
            if action == "invalid_fill":
                self.sent.append(dict(request))
                return NS(retcode=10030, comment="invalid fill",
                          order=0, deal=0, price=0.0, volume=0.0)
            if action == "partial":
                self.sent.append(dict(request))
                self._ticket += 1
                self.positions_store.append(NS(
                    ticket=self._ticket,
                    symbol=request["symbol"],
                    type=request["type"], volume=0.01,
                    price_open=request["price"],
                    sl=request.get("sl", 0.0),
                    tp=request.get("tp", 0.0),
                    magic=request.get("magic", 0),
                    comment=request.get("comment", ""),
                    time=int(time.time())))
                return NS(retcode=10010, comment="partial",
                          order=self._ticket, deal=self._ticket,
                          price=request["price"], volume=0.01)
            if action == "book_then_raise":
                result = super().order_send(request)
                raise RuntimeError(f"pipe died after {result}")
        return super().order_send(request)


def test_composed_partial_then_partial_close_lifecycle():
    fake = _StrictFake()
    ex = MT5Executor(fake)
    fake.script = ["invalid_fill", "partial"]
    res = ex.place_order(req(volume=0.03,
                             alert_id="bpr_hier_m1-2026-12-14-1"))
    # Partial fill booked at filled volume; the unfilled
    # remainder is NOT auto-retried into a second order.
    assert res.ok is True and res.volume == 0.01
    assert res.retcode == 10010
    assert len(fake.sent) == 2      # invalid-fill retry + fill
    assert ex.positions()[0].volume == 0.01
    # Modify, then close in full through the strict fake.
    assert ex.modify_sl(res.ticket, 1995.0).ok is True
    assert ex.positions()[0].sl == 1995.0
    closed = ex.close_position(res.ticket)
    assert closed.ok is True and closed.volume == 0.01
    assert ex.positions() == []


def test_composed_unknown_outcome_never_duplicate_retry():
    fake = _StrictFake()
    ex = MT5Executor(fake)
    fake.script = ["book_then_raise"]
    res = ex.place_order(req())
    assert res.ok is False
    assert res.reason_code == "order.unknown_broker"
    # Exactly one send reached the terminal; reconcile finds
    # the booked position instead of placing a duplicate.
    assert len(fake.sent) == 1
    book = ex.positions()
    assert len(book) == 1 and book[0].symbol == "XAUUSD"
    assert ex.close_position(book[0].ticket).ok is True
    assert ex.positions() == []
