"""Lane 29 — every order-path refusal carries a code.

Two layers: (A) the broker layer maps MT5 retcodes (and the
pre-send refusals) to stable reason codes on OrderResult;
(B) the runner classifies every order-path refusal through the
shared _order_outcome — broker failures, duplicate working
orders, a closed market, a failed margin/guard check, and the
sizing-mode veto — and the code rides the funnel record.

Failing-first: on the base tree OrderResult carries no
reason_code and _order_outcome returns None for every path
below except friction / sizing_declined, so every test here
fails there and passes on the lane tree.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import OrderRequest, OrderResult
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.live.hierarchy import TimeframeStack

# A Tuesday noon tick: the Friday-close gate never fires, and the
# mid pins the price the order selector reads.
TUESDAY_NOON = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
TICK = {"time": TUESDAY_NOON, "mid": 2000.0, "bid": 1999.9,
        "ask": 2000.1, "spread": 0.2}


# ------------------------------------------------------------------
# (A) Broker layer: retcode -> reason_code (real MT5Executor)
# ------------------------------------------------------------------
class RejectingMT5(FakeMT5):
    """FakeMT5 whose order_send answers with one retcode."""

    def __init__(self, retcode=10006, comment="rejected", send_none=False):
        super().__init__()
        self.retcode = retcode
        self.comment = comment
        self.send_none = send_none

    def order_send(self, request):
        self.sent.append(dict(request))
        if self.send_none:
            return None
        return SimpleNamespace(retcode=self.retcode,
                               comment=self.comment, order=0, deal=0,
                               price=0.0, volume=0.0)


def _market_request(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
            "stop_loss": 1990.0, "entry_ref": 2000.15, "targets": [2030.0],
            "atr": 10.0, "risk_money": 103.0, "alert_id": "T1", "bar_index": 7,
            "magic": 260101}
    base.update(kw)
    return OrderRequest(**base)


@pytest.mark.parametrize("retcode,code", [
    (10006, "order.broker_rejected"),   # dealer / bridge reject
    (10019, "order.no_money"),          # margin
    (10020, "order.price_changed"),     # price moved
    (10016, "order.invalid_stops"),     # stop invalid
    (10017, "order.trade_disabled"),    # symbol disabled
    (10012, "order.timeout"),           # timed out
    (10004, "order.requote"),
    (10021, "order.price_off"),
    (10031, "order.no_connection"),
])
def test_broker_retcode_maps_to_reason_code(retcode, code):
    res = MT5Executor(mt5_module=RejectingMT5(retcode),
                      magic=260101).place_order(_market_request())
    assert not res.ok
    assert res.retcode == retcode
    assert res.reason_code == code


def test_broker_unknown_retcode_is_generic_rejection():
    res = MT5Executor(mt5_module=RejectingMT5(19999),
                      magic=260101).place_order(_market_request())
    assert not res.ok
    assert res.reason_code == "order.broker_rejected"


def test_broker_no_response_is_unknown_broker():
    res = MT5Executor(mt5_module=RejectingMT5(send_none=True),
                      magic=260101).place_order(_market_request())
    assert not res.ok
    assert res.retcode is None
    assert res.reason_code == "order.unknown_broker"


def test_pending_wrong_sided_price_carries_code():
    fake = RejectingMT5()
    # BUY_LIMIT at/above the ask is refused before it is sent.
    res = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _market_request(order_kind="limit", order_price=2000.50))
    assert not res.ok
    assert res.reason_code == "order.wrong_sided_price"
    assert fake.sent == []  # never sent to the broker


def test_pending_symbol_select_failure_carries_code():
    class NoSymbolMT5(RejectingMT5):
        def symbol_select(self, symbol, flag):
            return False

    res = MT5Executor(mt5_module=NoSymbolMT5(),
                      magic=260101).place_order(
        _market_request(order_kind="limit", order_price=1995.0))
    assert not res.ok
    assert res.reason_code == "order.symbol_unavailable"


def test_market_no_tick_carries_code():
    class NoTickMT5(RejectingMT5):
        def symbol_info_tick(self, symbol):
            return None

    res = MT5Executor(mt5_module=NoTickMT5(),
                      magic=260101).place_order(_market_request())
    assert not res.ok
    assert res.reason_code == "order.no_tick"


# ------------------------------------------------------------------
# (B) Runner: the shared classifier names every refusal
# ------------------------------------------------------------------
class RefusingExecutor:
    """Fake executor that fails every placement with one result."""

    def __init__(self, result=None, spec_raises=False):
        self.result = result if result is not None else OrderResult(
            False, retcode=10019, message="retcode 10019: no money",
            reason_code="order.no_money")
        self.spec_raises = spec_raises
        self.orders: list[dict] = []
        self._positions: list = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        if self.spec_raises:
            raise RuntimeError("no spec")
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def place_order(self, request):
        self.orders.append({"symbol": request.symbol,
                            "direction": request.direction,
                            "volume": request.volume})
        return self.result

    def modify_sl(self, ticket, sl, tp=None):
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        return OrderResult(True, ticket=ticket)


class WorkingExecutor(RefusingExecutor):
    """Fake executor that places everything (for the duplicate test)."""

    def __init__(self):
        super().__init__(result=OrderResult(True))
        self._ticket = 9000
        self._pending: dict = {}

    def place_order(self, request):
        self._ticket += 1
        self.orders.append({"ticket": self._ticket,
                            "symbol": request.symbol,
                            "direction": request.direction,
                            "volume": request.volume})
        from goldenswing.execution.executor import PendingOrder
        if request.order_kind != "market":
            self._pending[self._ticket] = PendingOrder(
                ticket=self._ticket, symbol=request.symbol,
                kind=request.order_kind, direction=request.direction,
                price=float(request.order_price),
                volume=request.volume, sl=request.stop_loss,
                tp=request.take_profit, magic=request.magic,
                alert_id=request.alert_id)
        else:
            from goldenswing.execution.executor import Position
            self._positions.append(Position(
                ticket=self._ticket, symbol=request.symbol,
                direction=request.direction, volume=request.volume,
                entry_price=request.entry_ref, sl=request.stop_loss,
                tp=request.take_profit, magic=request.magic,
                alert_id=request.alert_id))
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref or request.order_price,
                           volume=request.volume)

    def pending_orders(self, symbol=None):
        return list(self._pending.values())


class FakeFeed:
    """Feed with a controllable market-open flag and margin."""

    def __init__(self, market_open=True, margin_raises=False,
                 margin_none=False):
        self._market_open = market_open
        self._margin_raises = margin_raises
        self._margin_none = margin_none

    def market_open(self):
        return self._market_open, ("" if self._market_open
                                   else "weekend")

    def account_state(self):
        # Proven demo (exec8c): unknown account refuses at send.
        return {"equity": 10000.0, "balance": 10000.0,
                "free_margin": 10000.0, "trade_mode": 0,
                "login": 123456, "connected": True}

    def order_margin(self, *, volume, price, direction):
        if self._margin_raises:
            raise RuntimeError("terminal busy")
        if self._margin_none:
            return None
        return float(volume) * 100.0 * float(price) / 500.0


def _runner(tmp_path, *, feed=None, executor=None, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=False,
        **cfg_kw)
    runner = MT5Runner(cfg, feed=feed, executor=executor)
    runner._last_tick = dict(TICK)
    return runner


def _sig(**kw):
    base = {"direction": 1, "score": 80.0, "entry_ref": 2000.0,
            "invalidation": 1990.0, "targets": [2030.0], "atr": 10.0,
            "index": 100}
    base.update(kw)
    return SimpleNamespace(**base)


def _journal_text(tmp_path):
    path = tmp_path / "mt5_journal.jsonl"
    return path.read_text() if path.exists() else ""


def _minimal_stack(runner):
    """Two closed H1 bars — enough for the fill branch's bar math."""
    h1 = pd.DataFrame(
        {"open": [2000.0, 2000.5], "high": [2001.0, 2001.5],
         "low": [1999.0, 1999.5], "close": [2000.5, 2000.8],
         "volume": [100, 110], "real_volume": [0, 0],
         "spread": [30, 30]},
        index=pd.DatetimeIndex(
            [datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
             datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc)]))
    runner._stack = TimeframeStack.from_frames({"H1": h1})


def test_broker_market_refusal_carries_code_and_journals_it(tmp_path):
    feed = FakeFeed()
    runner = _runner(tmp_path, feed=feed,
                     executor=RefusingExecutor())
    stats: dict = {"executed": 0}
    pre = runner._order_snapshot(stats)
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             _sig(), stats)
    assert runner.executor.orders, "the broker was called"
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert ores == "refused_in_order_path"
    assert code == "order.no_money"
    assert "order FAILED" in _journal_text(tmp_path)


def test_broker_pending_refusal_carries_code(tmp_path):
    # Entry behind price for a long -> LIMIT at the POI.
    feed = FakeFeed()
    runner = _runner(tmp_path, feed=feed,
                     executor=RefusingExecutor())
    stats: dict = {"executed": 0}
    pre = runner._order_snapshot(stats)
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             _sig(entry_ref=1995.0), stats)
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert ores == "refused_in_order_path"
    assert code == "order.no_money"


def test_broker_refusal_detail_rides_the_runner(tmp_path):
    # The resting-limit route reads this detail — a refused
    # placement must carry the broker's code, not the generic one.
    runner = _runner(tmp_path, feed=FakeFeed(),
                     executor=RefusingExecutor())
    stats: dict = {}
    runner._record_broker_refusal(
        stats, OrderResult(False, retcode=10016,
                           message="retcode 10016: invalid stops",
                           reason_code="order.invalid_stops"))
    assert stats["broker_refused"] == 1
    assert runner._last_broker_refusal["code"] == "order.invalid_stops"
    assert runner._last_broker_refusal["retcode"] == 10016


def test_duplicate_working_order_carries_code(tmp_path):
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    runner = _runner(tmp_path, feed=feed,
                     executor=WorkingExecutor())
    runner._stack = TimeframeStack.from_frames(feed.warm_start_all())
    sig = _sig(entry_ref=1995.0)
    stats: dict = {"executed": 0}
    # First placement rests a LIMIT at the POI.
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             sig, stats)
    assert len(runner._pending_orders) == 1
    # Second take, same direction at the same level: refused.
    pre = runner._order_snapshot(stats)
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             sig, stats)
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert ores == "refused_in_order_path"
    assert code == "order.duplicate_working"


def test_market_closed_carries_code(tmp_path):
    runner = _runner(tmp_path, feed=FakeFeed(market_open=False),
                     executor=RefusingExecutor())
    stats: dict = {"executed": 0}
    pre = runner._order_snapshot(stats)
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             _sig(), stats)
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert ores == "refused_in_order_path"
    assert code == "path.market_closed"


def test_margin_check_failure_carries_code(tmp_path):
    runner = _runner(tmp_path, feed=FakeFeed(margin_raises=True),
                     executor=RefusingExecutor())
    stats: dict = {"executed": 0}
    pre = runner._order_snapshot(stats)
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             _sig(), stats)
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert ores == "refused_in_order_path"
    assert code == "gate.solvency"


def test_margin_uncomputable_carries_code(tmp_path):
    runner = _runner(tmp_path, feed=FakeFeed(margin_none=True),
                     executor=RefusingExecutor())
    stats: dict = {"executed": 0}
    pre = runner._order_snapshot(stats)
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             _sig(), stats)
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert ores == "refused_in_order_path"
    assert code == "gate.solvency"


def test_risk_guard_spec_failure_carries_code(tmp_path):
    # The guard's own spec call is the failure point: the sizing
    # block's symbol_spec runs first in _place_live_order and
    # would raise instead, so the guard is driven directly.
    runner = _runner(tmp_path, feed=FakeFeed(),
                     executor=RefusingExecutor(spec_raises=True))
    stats: dict = {"executed": 0}
    pre = runner._order_snapshot(stats)
    assert runner._check_risk_guards(
        SimpleNamespace(name="fvg_midline"), _sig(), 0.10, 1987.5,
        {"balance": 10000.0}) is False
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert ores == "refused_in_order_path"
    assert code == "gate.solvency"


def test_sizing_mode_veto_carries_code(tmp_path):
    runner = _runner(tmp_path, feed=FakeFeed(),
                     executor=RefusingExecutor(),
                     sizing_mode="legacy")
    stats: dict = {"executed": 0}
    pre = runner._order_snapshot(stats)
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             _sig(), stats)
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert ores == "refused_in_order_path"
    assert code == "order.sizing_mode"


def test_entry_gate_duplicate_carries_code(tmp_path):
    # Two takes in a row: the second hits the entry-gate
    # fingerprint dedup (the first recorded the fingerprint on
    # its fill).  The gate scan codes it — the roster route's
    # old inline classifier left it unclassified.
    feed = FakeFeed()
    runner = _runner(tmp_path, feed=feed,
                     executor=WorkingExecutor())
    _minimal_stack(runner)
    sig = _sig()
    stats: dict = {"executed": 0}
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             sig, stats)
    assert stats["executed"] == 1
    pre = runner._order_snapshot(stats)
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             sig, stats)
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert ores == "refused_in_order_path"
    assert code is not None
    assert code != "order.unclassified"


def test_nothing_moved_is_unclassified_never_silent(tmp_path):
    # The backstop: an order path that refused without moving
    # any counter still carries a code — one that names the
    # failure to classify.  The replay proves it is never
    # reached there (prove.py asserts zero).
    runner = _runner(tmp_path, feed=FakeFeed(),
                     executor=RefusingExecutor())
    stats: dict = {"executed": 0}
    pre = runner._order_snapshot(stats)
    ores, code = runner._order_outcome(stats, pre, holding=False)
    assert (ores, code) == ("refused_in_order_path",
                            "order.unclassified")


def test_layer_no_order_without_attempt_carries_no_code(tmp_path):
    # Layer lane 2026-12-14: a bare layer_no_order sat the
    # owner out unnamed — even the no-attempt fallthrough now
    # names itself layer.unclassified, never silent None.
    runner = _runner(tmp_path, feed=FakeFeed(),
                     executor=RefusingExecutor())
    stats: dict = {"executed": 0}
    pre = runner._order_snapshot(stats)
    ores, code = runner._order_outcome(stats, pre, holding=True)
    assert (ores, code) == ("layer_no_order",
                            "layer.unclassified")


def test_codes_are_in_the_taxonomy():
    from goldenswing.execution.funnel import _CODE_TO_CATEGORY
    for code in ("order.broker_rejected", "order.no_money",
                 "order.price_changed", "order.invalid_stops",
                 "order.trade_disabled", "order.timeout",
                 "order.unknown_broker", "order.duplicate_working",
                 "order.sizing_mode", "order.unclassified",
                 "order.symbol_unavailable", "order.no_tick",
                 "order.wrong_sided_price", "path.market_closed"):
        assert code in _CODE_TO_CATEGORY, code
