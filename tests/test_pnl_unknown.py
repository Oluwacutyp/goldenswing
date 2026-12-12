"""Unknown-PnL marker (round 5): a leg/close whose money cannot be
computed books None (unknown), never a lying $0, and every aggregate
excludes it from sums while counting it.

Before this, _signed_leg_pnl and the close-remainder path booked
0.0 on a spec failure (alerted, but still $0), and the journal
reader coerced a missing pnl_money to 0.0 — so day/week totals,
recaps, the performance book and the daily summary all silently
treated unknown money as exactly zero.
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.learning import PerformanceBook, TradeJournal
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.reporting import paper_book_stats, render_recap_markdown
from goldenswing.execution.risk import RiskGuards, gold_spec


class _SpecBoomExecutor:
    def symbol_spec(self, symbol):
        raise RuntimeError("spec unreadable")

    def modify_sl(self, ticket, sl, tp=None):
        return SimpleNamespace(ok=True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        return SimpleNamespace(ok=True, ticket=ticket)

    def positions(self, symbol=None):
        return []


class _GoodExecutor(_SpecBoomExecutor):
    def symbol_spec(self, symbol):
        return gold_spec()


def _runner(tmp_path, executor):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL")
    runner = MT5Runner(cfg, executor=executor)
    runner.feed = SimpleNamespace(
        account_state=lambda: {"balance": 10000.0})
    return runner


def _open_long(runner, ticket=7):
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=0.02,
                       stop_loss=3990.0, entry_ref=4000.0,
                       targets=[4020.0], atr=0.0,
                       alert_id="MT5-test-1", bar_index=10,
                       magic=260101)
    return runner.tick_manager.open(ticket=ticket, request=req,
                                    fill_price=4000.0, entry_bar=10,
                                    broker_sl=3990.0)


def _closes(runner):
    return [r for r in runner.journal.records()
            if r.get("type") == "close"]


# ------------------------------------------------------------ booking

def test_signed_leg_pnl_unknown_is_none_not_zero(tmp_path):
    runner = _runner(tmp_path, _SpecBoomExecutor())
    leg = runner._signed_leg_pnl(direction=1, price=4020.0,
                                 entry=4000.0, volume=0.01)
    assert leg is None
    notes = [r.get("text", "") for r in runner.journal.records()]
    assert any("unknown" in n for n in notes)
    assert not any("booked $0" in n for n in notes)


def test_signed_leg_pnl_known_unchanged(tmp_path):
    runner = _runner(tmp_path, _GoodExecutor())
    assert runner._signed_leg_pnl(direction=1, price=4020.0,
                                  entry=4000.0,
                                  volume=0.01) == pytest.approx(20.0)
    assert runner._signed_leg_pnl(direction=1, price=3990.0,
                                  entry=4000.0,
                                  volume=0.01) == pytest.approx(-10.0)


def test_unknown_partial_leg_books_unknown_everywhere(tmp_path):
    runner = _runner(tmp_path, _SpecBoomExecutor())
    pos = _open_long(runner)
    leg = runner._book_partial_leg(7, pos, volume=0.01, price=4020.0,
                                   entry=4000.0, stop=3990.0)
    assert leg is None
    # Position book: banked total is unknown, leg pnl is unknown.
    assert pos.banked_pnl is None
    assert pos.banked_legs[0]["pnl"] is None
    # RiskGuards: day/week NOT moved by a fake zero — counted instead.
    st = runner.guards.state
    assert st["day_realized"] == 0.0
    assert st["week_realized"] == 0.0
    assert st["day_pnl_unknown"] == 1
    assert st["week_pnl_unknown"] == 1
    assert st["trades_today"] == 0


def test_close_with_unknown_banked_leg_total_unknown(tmp_path):
    runner = _runner(tmp_path, _SpecBoomExecutor())
    pos = _open_long(runner)
    runner._book_partial_leg(7, pos, volume=0.01, price=4020.0,
                             entry=4000.0, stop=3990.0)
    pos.volume = 0.01
    # Spec recovers for the remainder: remainder money is known,
    # but the trade TOTAL is still unknown (banked leg unknown).
    runner.executor = _GoodExecutor()
    runner._record_close(7, 4010.0, "target", {})
    closes = _closes(runner)
    assert len(closes) == 1
    assert closes[0]["pnl_money"] is None
    # Remainder (+$10) still booked to day/week; unknown leg counted.
    st = runner.guards.state
    assert st["day_realized"] == pytest.approx(10.0)
    assert st["day_pnl_unknown"] == 1
    assert st["trades_today"] == 1


def test_close_remainder_unknown_books_none(tmp_path):
    runner = _runner(tmp_path, _SpecBoomExecutor())
    _open_long(runner)
    runner._record_close(7, 3990.0, "stop", {})
    closes = _closes(runner)
    assert closes[0]["pnl_money"] is None
    st = runner.guards.state
    assert st["day_realized"] == 0.0
    assert st["day_pnl_unknown"] == 1
    # The close still counts as a trade; the loss streak is NOT
    # moved by unknown money (sign unknown to the guards).
    assert st["trades_today"] == 1
    assert st["consecutive_losses"] == 0


def test_known_close_unchanged(tmp_path):
    runner = _runner(tmp_path, _GoodExecutor())
    _open_long(runner)
    runner._record_close(7, 4010.0, "target", {})
    closes = _closes(runner)
    assert closes[0]["pnl_money"] == pytest.approx(20.0)
    st = runner.guards.state
    assert st["day_realized"] == pytest.approx(20.0)
    assert st["day_pnl_unknown"] == 0


# ------------------------------------------------------------- guards

def test_guards_unknown_partial_and_outcome(tmp_path):
    guards = RiskGuards(state_path=tmp_path / "risk.json")
    guards.record_partial(None, 10000.0)
    guards.record_outcome(None, 10000.0)
    st = guards.state
    assert st["day_realized"] == 0.0
    assert st["week_realized"] == 0.0
    assert st["day_pnl_unknown"] == 2
    assert st["week_pnl_unknown"] == 2
    assert st["trades_today"] == 1
    assert st["consecutive_losses"] == 0
    # Known money still books exactly, counters untouched.
    guards.record_outcome(-5.0, 10000.0)
    st = guards.state
    assert st["day_realized"] == pytest.approx(-5.0)
    assert st["day_pnl_unknown"] == 2
    assert st["consecutive_losses"] == 1


def test_guards_unknown_counters_roll_with_periods(tmp_path):
    today = [date(2026, 12, 12)]  # Saturday
    guards = RiskGuards(state_path=tmp_path / "risk.json",
                        today_fn=lambda: today[0])
    guards.record_partial(None, 10000.0)
    assert guards.state["day_pnl_unknown"] == 1
    # Next day (Sunday, same ISO week): day counter resets, week keeps.
    today[0] = date(2026, 12, 13)
    guards2 = RiskGuards(state_path=tmp_path / "risk.json",
                         today_fn=lambda: today[0])
    assert guards2.state["day_pnl_unknown"] == 0
    assert guards2.state["week_pnl_unknown"] == 1
    # Next week (Monday): both reset.
    today[0] = date(2026, 12, 14)
    guards3 = RiskGuards(state_path=tmp_path / "risk.json",
                         today_fn=lambda: today[0])
    assert guards3.state["day_pnl_unknown"] == 0
    assert guards3.state["week_pnl_unknown"] == 0


# ------------------------------------------------------------ readers

def _journal_with_closes(tmp_path):
    journal = TradeJournal(tmp_path / "journal.jsonl")
    for i, pnl in enumerate((20.0, None, -5.0)):
        journal.log_open(alert_id=f"a{i}", instrument="XAUUSD",
                         mode="paper", playbook="levels_h4",
                         phase="london", direction=1, score=0.5,
                         source="test", ticket=i, entry=4000.0,
                         stop=3990.0, volume=0.01, risk_money=10.0)
        journal.log_close(alert_id=f"a{i}", ticket=i,
                          exit_price=4010.0, reason="target",
                          pnl_money=pnl, r_net=1.0 if pnl != -5.0
                          else -0.5)
    return journal


def test_journal_reader_preserves_unknown(tmp_path):
    from goldenswing.execution.reporting import iter_paper_trades
    journal = _journal_with_closes(tmp_path)
    trades = iter_paper_trades(journal)
    pnls = [t["pnl_money"] for t in trades]
    assert pnls[0] == pytest.approx(20.0)
    assert pnls[1] is None
    assert pnls[2] == pytest.approx(-5.0)


def test_paper_book_stats_exclude_and_count_unknown(tmp_path):
    journal = _journal_with_closes(tmp_path)
    stats = paper_book_stats(journal)
    book = stats["book"]
    assert book["trades"] == 3
    assert book["total_pnl"] == pytest.approx(15.0)
    assert book["pnl_unknown"] == 1
    assert stats["per_playbook"]["levels_h4"]["pnl_unknown"] == 1


def test_performance_book_excludes_and_counts_unknown(tmp_path):
    journal = _journal_with_closes(tmp_path)
    agg = PerformanceBook(journal.records()).aggregate()
    assert agg["overall"]["total_pnl"] == pytest.approx(15.0)
    assert agg["overall"]["pnl_unknown"] == 1


def test_recap_renders_unknown_not_zero(tmp_path):
    journal = _journal_with_closes(tmp_path)
    from goldenswing.execution.reporting import iter_paper_trades
    text = render_recap_markdown(iter_paper_trades(journal),
                                 title="t", window_label="w")
    assert "pnl unknown" in text
    assert "1" in text and "unknown" in text.lower()
    assert "PnL: +15.00" in text


def test_daily_summary_excludes_and_counts_unknown():
    day = "2026-12-12"
    records = [
        {"type": "close", "ts": f"{day}T10:00:00+00:00",
         "pnl_money": 20.0, "r_net": 1.0},
        {"type": "close", "ts": f"{day}T11:00:00+00:00",
         "pnl_money": None, "r_net": -1.0},
        {"type": "close", "ts": f"{day}T12:00:00+00:00",
         "pnl_money": -5.0, "r_net": -0.5},
    ]
    text = build_daily_summary(day=day, records=records)
    assert "Net: +15.00" in text
    assert "unknown" in text.lower()
    # Unknown close is neither a win nor a loss in the W/L line.
    assert "(1W / 1L" in text
