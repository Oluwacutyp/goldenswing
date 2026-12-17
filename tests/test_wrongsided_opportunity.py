"""Wrong-sided pending refusal: the opportunity transitions state
and is re-evaluated under the strategy's own entry contract
(owner correction 2026-12-11).

A pending placement refused as order.wrong_sided_price is NEVER
automatically converted into a market order, and never silently
dropped.  The opportunity transitions into
ENTRY_LEVEL_ALREADY_CROSSED and is re-evaluated under the
strategy's own rules: is the setup still valid, has the entry
opportunity expired, or is a different entry configuration
justified by the strategy's own rules (a NEW, independently
validated entry — never a conversion of the refused order)?

The states: entry-passed (ENTRY_LEVEL_ALREADY_CROSSED),
awaiting-confirmation, expired.  P0 evidence on every refusal:
the exact Bid/Ask snapshot, the order type, the candidate's age
and its validity at execution time.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from mt5_fakes import FakeMT5

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    PendingOrder,
    Position,
)
from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.opportunity import (
    OPP_AWAITING_CONFIRMATION,
    OPP_ENTRY_CROSSED,
    OPP_EXPIRED,
    OpportunityTracker,
)
from goldenswing.execution.risk import gold_spec
from goldenswing.golden.detector import GoldenSignal
from goldenswing.live.hierarchy import TimeframeStack

ENTRY = 2005.0
ATR = 10.0
NOW = datetime(2026, 12, 11, 17, 0, tzinfo=timezone.utc)
WINDOW_S = 6 * 15 * 60  # 6 M15 bars


def _request(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
            "stop_loss": 1995.0, "entry_ref": ENTRY,
            "targets": [2015.0], "atr": ATR, "risk_money": 103.0,
            "alert_id": "T1", "bar_index": 7, "magic": 260101,
            "order_kind": "limit", "order_price": ENTRY}
    base.update(kw)
    return OrderRequest(**base)


# ------------------------------------------------- executor: P0 evidence
def test_wrongsided_refusal_carries_bid_ask_snapshot():
    # BUY_LIMIT at the ask is refused before it is sent — and the
    # refusal carries the exact tick snapshot, both sides.
    fake = FakeMT5(tick_script=[(2004.90, 2005.00, 0)])
    res = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _request())
    assert not res.ok
    assert res.reason_code == "order.wrong_sided_price"
    assert res.bid == pytest.approx(2004.90)
    assert res.ask == pytest.approx(2005.00)
    assert "bid 2004.90" in res.message
    assert "ask 2005.00" in res.message
    assert "BUY_LIMIT" in res.message
    assert fake.sent == []  # the backstop never sends a wrong side


def test_wrongsided_short_refusal_carries_snapshot():
    # Mirror: SELL_LIMIT at the bid is refused, snapshot carried.
    fake = FakeMT5(tick_script=[(2005.00, 2005.10, 0)])
    res = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _request(direction=-1, stop_loss=2015.0, targets=[1995.0]))
    assert not res.ok
    assert res.reason_code == "order.wrong_sided_price"
    assert res.bid == pytest.approx(2005.00)
    assert res.ask == pytest.approx(2005.10)
    assert "SELL_LIMIT" in res.message
    assert fake.sent == []


def test_placed_pending_is_not_a_refusal():
    # Control: a correctly-sided limit places — no refusal, no
    # snapshot fields on the success result.
    fake = FakeMT5(tick_script=[(2004.90, 2005.10, 0)])
    res = MT5Executor(mt5_module=fake, magic=260101).place_order(
        _request())
    assert res.ok
    assert res.reason_code is None


# ------------------------------------------------------- tracker: states
def _refusal(**kw):
    base = {"key": "levels_h4_sup_buy:+1:3720.80",
            "playbook": "levels_h4_sup_buy", "direction": 1,
            "entry_ref": 3720.80, "invalidation": 3714.36,
            "targets": [3730.46, 3733.69], "atr": 12.0,
            "trigger_tf": "M15", "alert_id": "MT5-x-100",
            "setup_key": "levels_h4_sup_buy:+1:3720.80@16:45",
            "bid": 3720.30, "ask": 3720.55,
            "order_type": "BUY_LIMIT", "age_s": 0.0,
            "validity_window_s": WINDOW_S, "now": NOW}
    base.update(kw)
    return base


def test_refusal_crossed_then_awaiting_when_valid():
    tracker = OpportunityTracker()
    opp = tracker.record_refusal(**_refusal())
    assert opp.state == OPP_AWAITING_CONFIRMATION
    assert [h["state"] for h in opp.history] == [
        OPP_ENTRY_CROSSED, OPP_AWAITING_CONFIRMATION]
    # Owner 2026-12-12: no expiry is anchored — conviction
    # re-judgment governs, never a window.
    assert opp.expires_at is None
    assert opp.valid_at_execution is True
    assert opp.re_evaluations == 0


def test_refusal_expires_when_invalidation_breached():
    # Long, live bid at/below the invalidation: the setup is dead.
    tracker = OpportunityTracker()
    opp = tracker.record_refusal(**_refusal(bid=3714.00))
    assert opp.state == OPP_EXPIRED
    assert opp.valid_at_execution is False
    assert "breach" in opp.validity_reason


def test_refusal_never_expires_by_age():
    # Owner 2026-12-12: age is evidence, never a kill — a
    # candidate older than the old window still awaits while
    # conviction holds.
    tracker = OpportunityTracker()
    opp = tracker.record_refusal(**_refusal(age_s=WINDOW_S * 100))
    assert opp.state == OPP_AWAITING_CONFIRMATION


def test_repeated_refusals_erode_conviction_not_a_cap():
    # Owner 2026-12-12: no re-evaluation cap.  Each refusal at
    # the level is consumption evidence; conviction falls
    # monotonically and the opportunity dies only when it
    # collapses — not on the fourth refusal by count.
    tracker = OpportunityTracker()
    convictions = []
    for _ in range(4):
        opp = tracker.record_refusal(**_refusal())
        convictions.append(opp.validity.conviction)
    assert convictions == sorted(convictions, reverse=True)
    assert convictions[-1] < convictions[0]
    opp = tracker.get("levels_h4_sup_buy:+1:3720.80")
    assert opp.re_evaluations == 3
    # Sustained oscillation eventually collapses conviction.
    for _ in range(30):
        opp = tracker.record_refusal(**_refusal())
        if opp.state == OPP_EXPIRED:
            break
    assert opp.state == OPP_EXPIRED
    assert "conviction" in opp.validity_reason


def test_reentry_never_anchors_an_expiry():
    tracker = OpportunityTracker()
    first = tracker.record_refusal(**_refusal())
    second = tracker.record_refusal(**_refusal(
        now=NOW + timedelta(days=3)))
    assert first.expires_at is None
    assert second.expires_at is None
    assert second.re_evaluations == 1


def test_sweep_never_expires_by_clock():
    # Owner 2026-12-12: a sweep with no re-judgment expires
    # nothing, however much time passed; conviction collapse
    # under re-judgment expires, once.
    tracker = OpportunityTracker()
    tracker.record_refusal(**_refusal())
    assert tracker.sweep(NOW + timedelta(days=30)) == []
    expired = tracker.sweep(
        NOW + timedelta(days=30),
        rejudge=lambda opp: (0.2, "conviction collapsed: test"))
    assert len(expired) == 1
    assert expired[0].state == OPP_EXPIRED
    assert tracker.sweep(
        NOW + timedelta(days=31),
        rejudge=lambda opp: (0.2, "again")) == []


def test_link_candidate_matches_awaiting():
    tracker = OpportunityTracker()
    tracker.record_refusal(**_refusal())
    assert tracker.link_candidate(
        "levels_h4_sup_buy:+1:3720.80") is not None
    assert tracker.link_candidate("other:+1:1.00") is None
    tracker.sweep(NOW + timedelta(days=3))
    # Still awaiting after three days: age never expires it.
    assert tracker.link_candidate(
        "levels_h4_sup_buy:+1:3720.80") is not None
    tracker.sweep(NOW + timedelta(days=3),
                  rejudge=lambda opp: (0.1, "collapsed"))
    assert tracker.link_candidate(
        "levels_h4_sup_buy:+1:3720.80") is None


def test_expired_opportunity_reopens_on_new_refusal():
    # A new refusal after expiry is a new cycle (a fresh
    # candidate, freshly emitted by the playbook), not a
    # resurrection of the dead one.
    tracker = OpportunityTracker()
    tracker.record_refusal(**_refusal())
    tracker.sweep(NOW + timedelta(days=1),
                  rejudge=lambda opp: (0.1, "collapsed"))
    opp = tracker.record_refusal(**_refusal(
        now=NOW + timedelta(days=1, seconds=10)))
    assert opp.state == OPP_AWAITING_CONFIRMATION
    assert opp.re_evaluations == 0


# ------------------------------------------- runner: transition + suffix
def _bare_runner():
    runner = MT5Runner.__new__(MT5Runner)
    runner._last_broker_refusal = None
    return runner


def test_broker_refusal_suffix_carries_live_prices():
    runner = _bare_runner()
    runner._last_broker_refusal = {
        "code": "order.wrong_sided_price",
        "message": "BUY_LIMIT price 3720.80 not below ask 3720.55"}
    assert runner._broker_refusal_suffix(
        "order.wrong_sided_price") == (
        " — BUY_LIMIT price 3720.80 not below ask 3720.55")


def test_broker_refusal_suffix_empty_without_match():
    runner = _bare_runner()
    runner._last_broker_refusal = {
        "code": "order.wrong_sided_price",
        "message": "BUY_LIMIT price 3720.80 not below ask 3720.55"}
    # A different code (a gate, not this broker refusal): no suffix.
    assert runner._broker_refusal_suffix("gate.solvency") == ""
    assert runner._broker_refusal_suffix(None) == ""
    # No refusal recorded at all: no suffix.
    runner._last_broker_refusal = None
    assert runner._broker_refusal_suffix(
        "order.wrong_sided_price") == ""


class _Journal:
    def __init__(self):
        self.notes: list[str] = []

    def log_note(self, msg):
        self.notes.append(str(msg))


def _transition_runner():
    runner = _bare_runner()
    runner._opportunities = OpportunityTracker()
    runner.journal = _Journal()
    runner._evaluation_now = lambda: NOW
    runner._last_tick = {"bid": 3720.30, "ask": 3720.55,
                         "mid": 3720.42}
    return runner


def _transition_sig(**kw):
    base = {"direction": 1, "entry_ref": 3720.80,
            "invalidation": 3714.36, "atr": 12.0, "index": 100,
            "timestamp": NOW, "setup_key": "k-1",
            "targets": [3730.46, 3733.69]}
    base.update(kw)
    return SimpleNamespace(**base)


def test_runner_transition_records_crossed_and_awaiting():
    runner = _transition_runner()
    res = SimpleNamespace(
        ok=False, reason_code="order.wrong_sided_price",
        message="BUY_LIMIT price 3720.80 not below ask 3720.55",
        bid=3720.30, ask=3720.55)
    opp = runner._transition_refused_opportunity(
        SimpleNamespace(name="levels_h4_sup_buy"),
        _transition_sig(), {"entry_clock": "M15"},
        "limit", 3720.80, res, {})
    assert opp.state == OPP_AWAITING_CONFIRMATION
    assert opp.age_s == pytest.approx(0.0)
    assert opp.valid_at_execution is True
    assert opp.bid == pytest.approx(3720.30)
    assert opp.ask == pytest.approx(3720.55)
    assert opp.order_type == "BUY_LIMIT"
    assert any("ENTRY_LEVEL_ALREADY_CROSSED" in n
               for n in runner.journal.notes)
    assert any("3720.55" in n for n in runner.journal.notes)


def test_runner_transition_uses_registry_trigger_tf():
    # No entry clock on the verdict: the strategy's OWN trigger
    # clock comes from the registry — levels_h4_sup_buy is
    # M15-native, never a generic H1.
    runner = _transition_runner()
    res = SimpleNamespace(
        ok=False, reason_code="order.wrong_sided_price",
        message="BUY_LIMIT price 3720.80 not below ask 3720.55",
        bid=3720.70, ask=3720.55)
    opp = runner._transition_refused_opportunity(
        SimpleNamespace(name="levels_h4_sup_buy"),
        _transition_sig(), None, "limit", 3720.80, res, {})
    assert opp is not None
    assert opp.trigger_tf == "M15"
    assert opp.expires_at is None  # no window, ever
    assert opp.state == OPP_AWAITING_CONFIRMATION


def test_runner_transition_expires_on_breach():
    runner = _transition_runner()
    res = SimpleNamespace(
        ok=False, reason_code="order.wrong_sided_price",
        message="BUY_LIMIT price 3720.80 not below ask 3720.55",
        bid=3714.00, ask=3714.10)
    opp = runner._transition_refused_opportunity(
        SimpleNamespace(name="levels_h4_sup_buy"),
        _transition_sig(), {"entry_clock": "M15"},
        "limit", 3720.80, res, {})
    assert opp.state == OPP_EXPIRED
    assert opp.valid_at_execution is False


# ------------------------------------------- end to end: the order path
# The harness mirrors tests/test_mt5_order_selection.py (_runner /
# _place / _sig / _verdict): a real MT5Runner with a fake feed and a
# fake executor, so the refusal flows through _place_live_order ->
# _place_pending_order exactly as live.
_E2E_ZONE = {"bottom": 2000.0, "top": 2010.0, "kind": "support",
             "level": 2005.0}


class _E2EFeed:
    def account_state(self):
        return {"equity": 10000.0, "balance": 10000.0,
                "free_margin": 10000.0, "trade_mode": 0}

    def order_margin(self, *, volume, price, direction):
        return float(volume) * 100.0 * float(price) / 500.0


class _WrongSidedExecutor:
    """Market fills at once; every pending is refused wrong-sided
    with the P0 snapshot — as the real MT5Executor's backstop
    would refuse it when the placement tick sits on the level.
    The stub models the flicker: the selection tick (mid 2030)
    chose the limit; the placement tick sat on the level."""

    def __init__(self):
        self._ticket = 9000
        self._positions: list[Position] = []
        self._pendings: list[PendingOrder] = []
        self.sent_kinds: list[str] = []

    def connect(self, **kw):
        return True, "fake connected"

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return list(self._pendings)

    def place_order(self, request):
        self._ticket += 1
        self.sent_kinds.append(request.order_kind)
        if request.order_kind in ("limit", "stop"):
            return OrderResult(
                False,
                message="BUY_LIMIT price 2005.00 not below ask "
                        "2005.00 (bid 2004.90, ask 2005.00)",
                reason_code="order.wrong_sided_price",
                bid=2004.90, ask=2005.00)
        self._positions.append(Position(
            ticket=self._ticket, symbol=request.symbol,
            direction=request.direction, volume=request.volume,
            entry_price=request.entry_ref, sl=request.stop_loss,
            tp=request.take_profit, magic=request.magic,
            alert_id=request.alert_id))
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref,
                           volume=request.volume)

    def cancel_pending(self, ticket):
        return OrderResult(False, message="order not found")


def _e2e_frames():
    idx = pd.date_range("2026-10-14 00:00", periods=30, freq="h",
                        tz="UTC")
    base = pd.DataFrame(
        {"open": [2000.0] * 30, "high": [2001.0] * 30,
         "low": [1999.0] * 30, "close": [2000.0] * 30,
         "volume": [100] * 30, "real_volume": [0] * 30,
         "spread": [30] * 30}, index=idx)
    return {"D1": base.copy(), "H4": base.copy(), "H1": base.copy(),
            "M15": base.copy(), "M30": base.copy(), "M5": base.copy()}


def _e2e_runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=False)
    runner = MT5Runner(cfg, feed=_E2EFeed(),
                       executor=_WrongSidedExecutor())
    runner._stack = TimeframeStack.from_frames(_e2e_frames())
    return runner


def _e2e_sig(**kw):
    base = {"index": 29,
            "timestamp": pd.Timestamp(
                "2026-10-14 11:45", tz="UTC").to_pydatetime(),
            "direction": 1, "score": 80.0, "kind": "fvg_midline",
            "factors": [], "entry_zone": (2000.0, 2010.0),
            "entry_ref": 2005.0, "invalidation": 1990.0,
            "targets": [2040.0], "atr": 10.0}
    base.update(kw)
    return GoldenSignal(**base)


def _e2e_verdict(**kw):
    base = {"allowed": True, "blocked_leg": "", "legs": {},
            "bias_d1": 1, "bias_h4": 1, "direction": 1,
            "zone": _E2E_ZONE, "trigger": "BOS_bull",
            "entry": 2030.0, "stop": 1990.0, "target": 2040.0,
            "risk": 40.0, "session": {}, "entry_clock": "M15",
            "amd_phase": "unknown", "qm": {"status": "qm_absent"},
            "veto_enabled": False,
            "asof": "2026-10-14T00:00:00+00:00", "volume": {}}
    base.update(kw)
    return base


def _e2e_place(runner, sig, verdict, stats, price):
    runner._last_tick = {
        "time": pd.Timestamp("2026-10-14 12:00",
                             tz="UTC").to_pydatetime(),
        "mid": price, "bid": price, "ask": price + 0.3,
        "tick_volume": 1, "real_volume": 0, "spread": 30}
    runner._place_live_order(SimpleNamespace(name="fvg_midline"), sig,
                             stats, verdict=verdict, entry_bar=29)


def _e2e_journal(tmp_path):
    path = tmp_path / "mt5_journal.jsonl"
    return path.read_text() if path.exists() else ""


def test_end_to_end_refusal_transitions_opportunity(tmp_path):
    runner = _e2e_runner(tmp_path)
    stats: dict = {}
    _e2e_place(runner, _e2e_sig(), _e2e_verdict(), stats, price=2030.0)
    # NO market conversion: the only attempt was the refused limit,
    # and nothing was placed or filled.
    assert runner.executor.sent_kinds == ["limit"]
    assert runner._pending_orders == {}
    assert stats.get("executed", 0) == 0
    # The opportunity transitioned: crossed -> awaiting, with the
    # P0 evidence on the refusal record.
    opp = runner._opportunities.get("fvg_midline:+1:2005.00")
    assert opp is not None
    assert opp.state == OPP_AWAITING_CONFIRMATION
    assert opp.order_type == "BUY_LIMIT"
    assert opp.bid == pytest.approx(2004.90)
    assert opp.ask == pytest.approx(2005.00)
    assert opp.age_s == pytest.approx(900.0)
    assert opp.valid_at_execution is True
    det = runner._last_broker_refusal or {}
    assert det.get("code") == "order.wrong_sided_price"
    assert det.get("order_type") == "BUY_LIMIT"
    assert det.get("bid") == pytest.approx(2004.90)
    assert det.get("ask") == pytest.approx(2005.00)
    assert det.get("candidate_age_s") == pytest.approx(900.0)
    assert det.get("valid_at_execution") is True
    assert "ENTRY_LEVEL_ALREADY_CROSSED" in _e2e_journal(tmp_path)


def test_end_to_end_fresh_candidate_links_to_refused(tmp_path):
    runner = _e2e_runner(tmp_path)
    stats: dict = {}
    _e2e_place(runner, _e2e_sig(), _e2e_verdict(), stats, price=2030.0)
    # The strategy's own next evaluation emits a fresh candidate
    # for the same setup: it links to the refused opportunity and
    # is evaluated on its own merits — then refused again, a
    # bounded re-entry (not a conversion, not a drop).
    _e2e_place(runner, _e2e_sig(), _e2e_verdict(), stats, price=2030.0)
    assert runner.executor.sent_kinds == ["limit", "limit"]
    assert runner._pending_orders == {}
    opp = runner._opportunities.get("fvg_midline:+1:2005.00")
    assert opp is not None
    assert opp.state == OPP_AWAITING_CONFIRMATION
    assert opp.re_evaluations == 1
    assert "re-evaluation" in _e2e_journal(tmp_path)
