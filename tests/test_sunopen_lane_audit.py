"""Sunday-open readiness lane audit (2026-12-13): cold start
before the 18:00 ET Sunday open, simulated on the prior Sunday
(2026-12-06) export slice + subsystem probes.

Defect: the rollover recap clock (_last_tick_date) is process
memory only.  The owner's pull + full restart before the open —
the exact instructed sequence — makes the Sunday-open tick the
process's FIRST tick, prev=None, and Friday's daily + the
week's weekly recap are silently never sent.  A persisted
recap marker + journal-activity gate makes the cold start send
what is owed exactly once, and a first-ever run send nothing.
"""
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from goldenswing.alerts.telegram import mirror_worthy
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.risk import RiskGuards
from goldenswing.live.market_hours import (
    last_market_close,
    trading_day,
    xauusd_market_open,
)

UTC = timezone.utc


def _z(s):
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


def _journal(tmp_path, friday_trade=True):
    journal = TradeJournal(Path(tmp_path) / "j.jsonl")
    if friday_trade:
        ts = "2026-12-11T20:00:00+00:00"  # Friday afternoon ET
        journal.append({"type": "open", "alert_id": "f1",
                        "instrument": "XAUUSD", "playbook": "fvg_limit",
                        "direction": 1, "entry": 2005.0, "stop": 1990.0,
                        "volume": 0.01, "risk_money": 17.5, "ts": ts})
        journal.append({"type": "close", "alert_id": "f1", "ticket": 1,
                        "exit": 2031.0, "reason": "target",
                        "pnl_money": 35.0, "r_net": 2.0,
                        "hold_bars": 3, "ts": ts})
    return journal


def _cold_runner(tmp_path, friday_trade=True):
    runner = object.__new__(MT5Runner)
    runner.senders = [object()]
    runner.journal = _journal(tmp_path, friday_trade)
    runner.cfg = SimpleNamespace(monthly_target=None)
    runner._last_tick_date = None  # cold start: no tick seen yet
    runner.texts = []
    runner._send_alert = lambda text, chart_png=None: \
        runner.texts.append(text)
    runner._daily_recap_png = lambda day: None
    runner._swallow_note = lambda *a: None
    return runner


def test_cold_start_sunday_open_sends_friday_and_weekly_recap(tmp_path):
    runner = _cold_runner(tmp_path)
    # First tick of the process: Sunday 18:00 ET open (23:00Z).
    runner._maybe_send_rollover_recap(
        {"time": pd.Timestamp("2026-12-13 23:00", tz="UTC")})
    assert len(runner.texts) == 2, runner.texts
    assert "daily — 2026-12-11" in runner.texts[0]
    assert "weekly — 2026-12-07" in runner.texts[1]
    assert runner._last_tick_date == date(2026, 12, 14)
    # UTC midnight mid-session: nothing more.
    runner._maybe_send_rollover_recap(
        {"time": pd.Timestamp("2026-12-14 00:30", tz="UTC")})
    assert len(runner.texts) == 2


def test_second_cold_start_never_resends_recap(tmp_path):
    first = _cold_runner(tmp_path)
    first._maybe_send_rollover_recap(
        {"time": pd.Timestamp("2026-12-13 23:30", tz="UTC")})
    assert len(first.texts) == 2
    # Restart again Sunday evening: marker says already sent.
    second = _cold_runner(tmp_path)
    second._maybe_send_rollover_recap(
        {"time": pd.Timestamp("2026-12-14 01:00", tz="UTC")})
    assert second.texts == []


def test_first_ever_run_empty_journal_sends_no_recap(tmp_path):
    runner = _cold_runner(tmp_path, friday_trade=False)
    runner._maybe_send_rollover_recap(
        {"time": pd.Timestamp("2026-12-13 23:00", tz="UTC")})
    assert runner.texts == []
    # Baseline established: the NEXT rollover recaps normally
    # even with zero trades (honest zero, system has run).
    runner._maybe_send_rollover_recap(
        {"time": pd.Timestamp("2026-12-14 23:30", tz="UTC")})
    assert len(runner.texts) == 1
    assert "daily — 2026-12-14" in runner.texts[0]


def test_calendar_matches_prior_sunday_export():
    # Export 2026-12-06: first M15 bar 23:00Z, Fri last 21:45Z.
    assert not xauusd_market_open(_z("2026-12-06T22:59"))
    assert xauusd_market_open(_z("2026-12-06T23:00"))
    assert trading_day(_z("2026-12-06T23:00")) == date(2026, 12, 7)
    assert trading_day(_z("2026-12-07T00:30")) == date(2026, 12, 7)
    assert last_market_close(_z("2026-12-06T20:00")) == \
        _z("2026-12-04T22:00")


def test_friday_drawdown_halt_clears_at_open_not_midnight(tmp_path):
    clock = {"now": _z("2026-12-04T20:00")}  # Friday
    path = Path(tmp_path) / "risk.json"
    guards = RiskGuards(path, today_fn=lambda: clock["now"])
    assert guards.check_new_trade(
        balance=1000.0, open_risk_money=0.0, new_risk_money=10.0,
        open_count=0).allowed
    assert not guards.check_new_trade(
        balance=800.0, open_risk_money=0.0, new_risk_money=10.0,
        open_count=0).allowed
    assert guards.state["halted"]
    # Sunday open: new trading day, halt cleared, anchor fresh.
    clock["now"] = _z("2026-12-06T23:05")
    guards = RiskGuards(path, today_fn=lambda: clock["now"])
    assert guards.state["day"] == "2026-12-07"
    assert not guards.state["halted"]
    assert guards.state["day_start_balance"] is None
    # Breach Sunday evening; UTC midnight must not clear it.
    assert guards.check_new_trade(
        balance=800.0, open_risk_money=0.0, new_risk_money=10.0,
        open_count=0).allowed
    assert not guards.check_new_trade(
        balance=660.0, open_risk_money=0.0, new_risk_money=10.0,
        open_count=0).allowed
    clock["now"] = _z("2026-12-07T05:00")
    guards = RiskGuards(path, today_fn=lambda: clock["now"])
    assert guards.state["halted"]


def test_mirror_scoping_at_open():
    assert mirror_worthy("GOLD · BUY setup")
    assert mirror_worthy("✅ TAKE — ob LONG")
    assert mirror_worthy("MT5 FILL ticket 1")
    assert not mirror_worthy("MT5 engine started\nsymbol: XAUUSD")
    assert not mirror_worthy("📅 daily recap", has_chart=True)
    assert not mirror_worthy("⚠️ feed stale")
