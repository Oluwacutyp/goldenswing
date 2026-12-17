"""Take-path reproduction: the 2026-12-04 08:04 MST live signal.

Ground truth (owner's pasted signal card, verbatim):
  XAUUSDm · sweep_reversal · H1 · Score 65 · O 3,708.0 H 3,735.7
  L 3,706.3 C 3,725.5 · last bar 12-04 14:00 · data healthy.
  ENTRY ZONE 3,718.9-3,733.8 · STOP 3,733.8 (structural) ·
  ENTRY 3,725.5 (planned) · T1 3,630.5 · T2 3,570.7.
  Decision: "MT5 [MT5] sweep_reversal -1 entry~3725.5 stop~3733.8
  conf=69 — TAKE".  Alignment D1_Only.  Urgency 100/100.
  Footer: "plan — no fill yet · broker SL pending at placement".

Market shape (owner's MT5 chart, XAUUSDm M15, demo 81800936):
  price spiked to ~3728-3736, rejected, pulled back to ~3721.
  The short entry 3725 was traded THROUGH on the way down
  (3728 -> 3721) with nothing in the book.

The judgment said TAKE and the plan was built — so the break is
AFTER the take decision, inside _place_live_order or at the
broker.  These tests drive the REAL _place_live_order with the
card's numbers under live-shaped state (equity 50.34, fresh
process, news outside the NFP window) and under each live-only
hypothesis that can kill it, so the gate that fires is named by
the test, not guessed.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.execution.executor import OrderResult
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.live.market_hours import trading_day, xauusd_market_open
from goldenswing.live.news import NewsCalendar, NewsExecution

# --- the card ------------------------------------------------------
ENTRY = 3725.5
STOP = 3733.8
ZONE_TOP = 3733.8
ZONE_BOTTOM = 3718.9
TARGETS = [3630.5, 3570.7]
SCORE = 65.0
ATR = 12.0  # H1 ATR: the 14:00 bar ranged 29.4, volatility p74
TICK_TIME = datetime(2026, 12, 4, 15, 4, tzinfo=timezone.utc)  # Fri
TICK_MID = 3720.0
EQUITY = 50.34  # live demo 81800936 at the 07:47 MST restart


class LiveFeed:
    """Live-shaped feed: $50.34 account, broker margin math."""

    def __init__(self, leverage: float = 500.0,
                 trade_mode_open: bool = True):
        self.leverage = float(leverage)
        self.trade_mode_open = trade_mode_open

    def account_state(self):
        return {"equity": EQUITY, "balance": EQUITY,
                "free_margin": EQUITY, "trade_mode": 0}

    def order_margin(self, *, volume, price, direction):
        return float(volume) * 100.0 * float(price) / self.leverage

    def market_open(self):
        if self.trade_mode_open:
            return True, ""
        return False, ("symbol trade_mode=3 (not FULL — market "
                       "closed or close-only)")


class RecordingExecutor:
    """Accepts everything, records the request (the broker's YES)."""

    def __init__(self, refuse=None):
        self.orders: list = []
        self.refuse = refuse  # OrderResult(False, ...) or None
        self._ticket = 7000

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return []

    def pending_orders(self, symbol=None):
        return []

    def place_order(self, request):
        self.orders.append(request)
        if self.refuse is not None:
            return self.refuse
        self._ticket += 1
        return OrderResult(True, ticket=self._ticket,
                           price=float(request.order_price or 0.0),
                           volume=float(request.volume))


class NormalNews:
    """News calendar at the signal time: NFP window closed 14:15 UTC."""

    def execution_state(self, now=None):
        return NewsExecution(paused=False, regime="NORMAL")

    def reaction_state(self, now=None):
        return None


def _sig(**kw):
    base = dict(direction=-1, entry_ref=ENTRY, invalidation=STOP,
                targets=list(TARGETS), atr=ATR, score=SCORE, index=5000,
                factors=[], kind="sweep_reversal",
                setup_key="sweep_reversal@H1:2026-12-04T14:00",
                trigger_key="sweep_reversal@H1:2026-12-04T14:00#1")
    base.update(kw)
    return SimpleNamespace(**base)


def _verdict(**kw):
    base = {"zone": {"bottom": ZONE_BOTTOM, "top": ZONE_TOP,
                     "kind": "resistance"},
            "entry": TICK_MID, "regime": "trend"}
    base.update(kw)
    return base


class RecordingSender:
    """A Telegram-shaped sender that keeps what it was sent."""

    def __init__(self):
        self.texts: list[str] = []

    def send_text(self, text, reply_markup=None):
        self.texts.append(text)
        return SimpleNamespace(delivered=True)


def _runner(tmp_path, feed=None, executor=None, news=None,
            halted_state: dict | None = None,
            kill_switch: bool = False, senders=None, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=True,  # LIVE default (replay disables it)
        **cfg_kw)
    if halted_state is not None:
        (tmp_path / "mt5_risk.json").write_text(
            json.dumps(halted_state))
    if kill_switch:
        (tmp_path / "mt5_KILL").write_text("stop")
    runner = MT5Runner(cfg, feed=feed or LiveFeed(),
                       executor=executor or RecordingExecutor(),
                       news_calendar=news or NormalNews(),
                       senders=senders or [])
    # Live-shaped tick at the signal: Fri 2026-12-04 15:04 UTC,
    # mid 3720, spread 0.30 — the market the card fired into.
    runner._last_tick = {
        "time": pd.Timestamp(TICK_TIME).to_pydatetime(),
        "mid": TICK_MID, "bid": TICK_MID - 0.15,
        "ask": TICK_MID + 0.15, "spread": 0.30}
    # The live _market_open reads the WALL clock for the calendar
    # leg; freeze that leg at the signal time so the test does not
    # depend on the day it runs, while the feed leg stays real.
    _feed_open = runner.feed.market_open
    runner._market_open = lambda: (
        _market_open_frozen(_feed_open()))
    return runner


def _market_open_frozen(feed_result):
    ok, reason = feed_result
    if ok and not xauusd_market_open(TICK_TIME):
        return False, ("calendar disagreement: broker says open, "
                       "calendar says weekly close")
    return ok, reason


def _journal(tmp_path) -> str:
    path = tmp_path / "mt5_journal.jsonl"
    return path.read_text() if path.exists() else ""


def _place(tmp_path, **runner_kw):
    runner = _runner(tmp_path, **runner_kw)
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="sweep_reversal"), _sig(), stats,
        verdict=_verdict(), entry_bar=5000)
    return runner, stats


def _halted_state():
    """Latched daily-drawdown halt dated TODAY: a drawdown halt
    belongs to its day and the day roll clears it (owner
    correction 2026-11-09), so a fixed 2026-12-04 state stops
    being halted the next morning."""
    today = trading_day() or datetime.now(timezone.utc).date()
    return {"day": today.isoformat(), "day_start_balance": 59.28,
            "day_realized": 0.0,
            "week": today.strftime("%G-W%V"),
            "week_start_balance": 59.28, "week_realized": 0.0,
            "peak_balance": 59.28, "consecutive_losses": 0,
            "halted": True, "halt_reason": "drawdown 15.1% "
            "from day start", "halt_causes": ["drawdown"],
            "trades_today": 0}


# ------------------------------------------------------- control
def test_live_shaped_take_places_limit_at_3725(tmp_path):
    """CONTROL (failing-first): the card's TAKE becomes a resting
    SELL_LIMIT at 3725.5 through the real order path, on the live
    account size, at live leverage, outside the news window."""
    runner, stats = _place(tmp_path)
    assert len(runner.executor.orders) == 1
    req = runner.executor.orders[0]
    assert req.order_kind == "limit"
    assert req.order_price == pytest.approx(ENTRY)
    assert req.direction == -1
    assert req.volume == pytest.approx(0.01)
    assert req.stop_loss == pytest.approx(STOP + 0.25 * ATR)
    assert stats.get("pending") == 1
    assert len(runner._pending_orders) == 1
    assert "mt5 pending: LIMIT sweep_reversal -1" in _journal(tmp_path)


def test_crossed_entry_would_have_filled(tmp_path):
    """The market shape: with the limit resting at 3725.5, price
    trading through it (3728 -> 3721) is a fill, not a miss — the
    pending's level is the entry the market crossed."""
    runner, stats = _place(tmp_path)
    assert len(runner._pending_orders) == 1
    state = next(iter(runner._pending_orders.values()))
    assert state.level == pytest.approx(ENTRY)
    # The owner's chart: high 3728, low 3721 — the level 3725.5
    # sits inside the traded range, so a resting SELL_LIMIT there
    # is filled by the move.  No order in the book = no fill.
    assert 3721.0 < state.level < 3728.0


def test_real_news_calendar_is_open_at_1504_utc(tmp_path):
    """NFP (first Friday, 13:30 UTC) pauses [13:15, 14:15]; the
    15:04 UTC signal is 49 minutes past the window — the real
    calendar, on its fetch-failure fallback, says NORMAL."""
    cal = NewsCalendar(cache_path=tmp_path / "news.json",
                       fetcher=lambda url, timeout: (_ for _ in ()
                                                    ).throw(
                           RuntimeError("no network")),
                       clock=lambda: TICK_TIME)
    assert cal.execution_state(TICK_TIME).paused is False


# ------------------------------------------------- live-only killers
def test_halted_risk_state_refuses_the_take(tmp_path):
    """A latched halt on the live risk-state file refuses every
    take inside the order path — after the TAKE alert was sent."""
    halted = _halted_state()
    runner, stats = _place(tmp_path, halted_state=halted)
    assert runner.executor.orders == []
    assert stats.get("pending", 0) == 0
    assert "risk halt latched" in _journal(tmp_path)


def test_kill_switch_refuses_the_take(tmp_path):
    runner, stats = _place(tmp_path, kill_switch=True)
    assert runner.executor.orders == []
    assert "kill switch active" in _journal(tmp_path)


def test_close_only_symbol_refuses_the_take(tmp_path):
    runner, stats = _place(tmp_path,
                           feed=LiveFeed(trade_mode_open=False))
    assert runner.executor.orders == []
    assert "market closed" in _journal(tmp_path)


def test_wide_spread_refuses_the_take(tmp_path):
    """NFP-aftershock spread: spread / stop > 0.10 is a hard
    refusal (friction gate)."""
    runner = _runner(tmp_path)
    runner._last_tick["bid"] = TICK_MID - 0.75
    runner._last_tick["ask"] = TICK_MID + 0.75
    stats: dict = {}
    runner._place_live_order(
        SimpleNamespace(name="sweep_reversal"), _sig(), stats,
        verdict=_verdict(), entry_bar=5000)
    assert runner.executor.orders == []
    assert stats.get("gate_friction") == 1
    assert "risk.friction" in _journal(tmp_path)


def test_broker_refusal_leaves_no_order(tmp_path):
    """The broker says no (e.g. stops level / trade disabled):
    no pending, no alert, the retcode is journaled."""
    refuse = OrderResult(False, message="retcode 10016: invalid stops",
                         retcode=10016,
                         reason_code="order.invalid_stops")
    runner, stats = _place(
        tmp_path, executor=RecordingExecutor(refuse=refuse))
    assert runner.executor.orders[0].order_kind == "limit"
    assert stats.get("pending", 0) == 0
    assert len(runner._pending_orders) == 0
    assert "pending limit FAILED" in _journal(tmp_path)


def test_low_leverage_margin_refuses_the_take(tmp_path):
    """A 1:50 account cannot carry the buffered margin on $50.34:
    required 78.24 > free 50.34."""
    runner, stats = _place(tmp_path, feed=LiveFeed(leverage=50.0))
    assert runner.executor.orders == []
    assert "margin" in _journal(tmp_path)


def test_news_pause_refuses_the_take(tmp_path):
    """Inside a high-impact window the news pause refuses."""
    class PausedNews:
        def execution_state(self, now=None):
            return NewsExecution(paused=True, regime="EXTREME_NEWS",
                                 event_title="NFP")

        def reaction_state(self, now=None):
            return None

    runner, stats = _place(tmp_path, news=PausedNews())
    assert runner.executor.orders == []
    assert stats.get("gate_news") == 1
    assert "news pause" in _journal(tmp_path)


# ------------------------------------------- refused take: announced
def _refused_terminal_record(tmp_path, sender, halted_state):
    """The card's TAKE refused in the order path, carried to its
    terminal record the way _run_signal_path does it: snapshot
    before, _place_live_order, classify the outcome, emit the
    record with source trigger_path."""
    from goldenswing.execution.funnel import verdict_blocks

    runner = _runner(tmp_path, halted_state=halted_state,
                     senders=[sender])
    stats: dict = {}
    pre = runner._order_snapshot(stats)
    runner._place_live_order(
        SimpleNamespace(name="sweep_reversal"), _sig(), stats,
        verdict=_verdict(), entry_bar=5000)
    ores, ocode = runner._order_outcome(stats, pre, holding=False)
    dec = {"result": "accepted", "reason_code": ocode,
           "reason": ("accepted on INTRADAY_CONTINUATION; "
                      f"order outcome: {ores}"),
           "order_result": ores}
    dec.update(verdict_blocks(
        analytical="qualified", analytical_code=None,
        eligible=False, execution_code=ocode, outcome=ores))
    record = runner._emit_eval(
        playbook="sweep_reversal",
        evaluation_clock="h1_trigger", intended_tf="H1",
        actual_input_tf="H1",
        last_bar_ts=pd.Timestamp("2026-12-04 14:00", tz="UTC"),
        outcome="candidate_emitted", reason_code=ocode or "",
        reason=dec["reason"],
        candidate={"direction": -1, "score": SCORE},
        decision=dec, evidence={}, source="trigger_path")
    return runner, record, ores, ocode


def test_refused_take_reaches_owner_with_reason(tmp_path):
    """FAILING-FIRST (the 2026-12-04 defect): the card's TAKE,
    refused in the order path, must reach the owner WITH the
    gate named.  On main the terminal record renders verdict
    "rejected" and _announce_assessment drops it — the owner
    sees the TAKE alert and then silence, and the reason sits
    only in the EC2 journal."""
    halted = _halted_state()
    sender = RecordingSender()
    runner, record, ores, ocode = _refused_terminal_record(
        tmp_path, sender, halted)
    assert ores == "refused_in_order_path"
    assert ocode == "gate.solvency"
    # The verdict mapping that drops it on main.
    assert record["assessment"]["verdict"] == "rejected"
    runner._announce_assessment(record)
    assert len(sender.texts) == 1
    assert "refused_in_order_path" in sender.texts[0]
    assert "gate.solvency" in sender.texts[0]


def test_rejected_record_without_order_refusal_stays_quiet(tmp_path):
    """The guard still holds for every other rejected record: a
    rejection that is NOT an accepted signal refused in the
    order path stays journal-only."""
    sender = RecordingSender()
    runner = _runner(tmp_path, senders=[sender])
    dec = {"result": "refused", "reason_code": "direction.flip",
           "reason": "premise invalidation",
           "order_result": "rejected"}
    record = runner._emit_eval(
        playbook="sweep_reversal",
        evaluation_clock="h1_trigger", intended_tf="H1",
        actual_input_tf="H1",
        last_bar_ts=pd.Timestamp("2026-12-04 14:00", tz="UTC"),
        outcome="candidate_emitted", reason_code="direction.flip",
        reason=dec["reason"],
        candidate={"direction": -1, "score": SCORE},
        decision=dec, evidence={}, source="trigger_path")
    assert record["assessment"]["verdict"] == "rejected"
    runner._announce_assessment(record)
    assert sender.texts == []


def test_signal_verdict_still_announced(tmp_path):
    """The normal path is untouched: a signal verdict announces."""
    sender = RecordingSender()
    runner = _runner(tmp_path, senders=[sender])
    dec = {"result": "accepted", "reason_code": None,
           "reason": "accepted; order outcome: placed_pending",
           "order_result": "placed_pending"}
    record = runner._emit_eval(
        playbook="sweep_reversal",
        evaluation_clock="h1_trigger", intended_tf="H1",
        actual_input_tf="H1",
        last_bar_ts=pd.Timestamp("2026-12-04 14:00", tz="UTC"),
        outcome="candidate_emitted", reason_code="",
        reason=dec["reason"],
        candidate={"direction": -1, "score": SCORE},
        decision=dec, evidence={}, source="trigger_path")
    assert record["assessment"]["verdict"] == "signal"
    runner._announce_assessment(record)
    assert len(sender.texts) == 1
    assert "placed_pending" in sender.texts[0]
