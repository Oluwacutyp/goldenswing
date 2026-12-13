"""Dayroll lane audit (2026-12-13): every day/week rollover keys
on the NY trading day (18:00 ET open), never the UTC calendar
date.  UTC midnight falls mid-session — one hour after the
Sunday open in winter — so UTC-keyed caps refunded mid-day,
recaps split Sunday evening across two days/weeks, the desk
card mixed a UTC-day P&L with a trading-day drawdown anchor,
and data-health read stale every weekday daytime.
"""
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.backtest.fx_ingest import validate_frame
from goldenswing.execution.entry_gates import EntryGate, EntryGateConfig
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.reporting import (
    build_daily_recap,
    build_weekly_recap,
    daily_recap_image_stats,
    monthly_target_progress,
    report_bundle,
    trade_book_scan,
)
from goldenswing.feed.mt5 import MT5Feed
from goldenswing.live.data_health import check_data_health
from goldenswing.live.market_hours import (
    trading_day_window,
    trading_month_window,
    trading_week_window,
)

UTC = timezone.utc


def _z(s):
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


def _ep(s):
    return _z(s).timestamp()


# ------------------------------------------------------------ windows
def test_trading_windows_winter_and_summer():
    # Monday 2026-12-14 opens Sun 18:00 EST = 23:00Z.
    start, end = trading_day_window(date(2026, 12, 14))
    assert start == _z("2026-12-13T23:00")
    assert end == _z("2026-12-14T23:00")
    # Summer: 18:00 EDT = 22:00Z.
    start, end = trading_day_window(date(2026, 7, 13))
    assert start == _z("2026-07-12T22:00")
    assert end == _z("2026-07-13T22:00")
    # Week: Sunday open to Friday 18:00 ET.
    start, end = trading_week_window(date(2026, 12, 14))
    assert start == _z("2026-12-13T23:00")
    assert end == _z("2026-12-18T23:00")
    # Month to date: first trading day of Dec opens Nov 30 18:00 ET.
    start, end = trading_month_window(date(2026, 12, 14))
    assert start == _z("2026-11-30T23:00")
    assert end == _z("2026-12-14T23:00")


# ------------------------------------------------------------ entry cap
def test_daily_cap_not_refunded_at_utc_midnight():
    gate = EntryGate(EntryGateConfig(max_daily_trades=1,
                                     loss_cooldown_sec=0))
    # Sunday 23:30Z = 18:30 EST: Monday's trading day.
    gate.record_open(_ep("2026-12-13T23:30"), "a")
    # UTC midnight is mid-session: no refund.
    assert gate.check_new_entry(
        _ep("2026-12-14T00:30"), "b") == (False, "cap_daily")
    # Monday 23:30Z opens Tuesday's trading day: cap rolls.
    assert gate.check_new_entry(_ep("2026-12-14T23:30"), "b")[0]


def test_daily_cap_weekday_evening_same_trading_day():
    gate = EntryGate(EntryGateConfig(max_daily_trades=1,
                                     loss_cooldown_sec=0))
    # Monday 23:30Z is Tuesday's trading day; Tue 12:00Z same day.
    gate.record_open(_ep("2026-12-14T23:30"), "a")
    assert gate.check_new_entry(
        _ep("2026-12-15T12:00"), "b") == (False, "cap_daily")


# ------------------------------------------------------------ summary
def test_summary_buckets_sunday_evening_into_monday():
    recs = [{"type": "close", "ts": "2026-12-13T23:30:00+00:00",
             "pnl_money": 10.0, "r_net": 1.0}]
    assert "Trades closed: 1" in build_daily_summary(
        day="2026-12-14", records=recs)
    assert "Trades closed: 0" in build_daily_summary(
        day="2026-12-13", records=recs)
    # Junk stamps are absent, never a guessed day.
    junk = [{"type": "close", "ts": "not-a-time",
             "pnl_money": 10.0, "r_net": 1.0}]
    assert "Trades closed: 0" in build_daily_summary(
        day="2026-12-14", records=junk)


# ------------------------------------------------------------ reporting
def _journal(tmp_path):
    journal = TradeJournal(Path(tmp_path) / "j.jsonl")
    # a1 closes Sunday evening (Monday trading day), a2 Monday
    # evening (Tuesday trading day), a3 the prior Friday
    # afternoon (prior trading week).
    for aid, ts, r in (
            ("a1", "2026-12-13T23:30:00+00:00", 1.0),
            ("a2", "2026-12-14T23:30:00+00:00", -1.0),
            ("a3", "2026-12-11T20:00:00+00:00", 2.0)):
        journal.append({"type": "open", "alert_id": aid,
                        "instrument": "XAUUSD",
                        "playbook": "fvg_limit", "direction": 1,
                        "entry": 2005.0, "stop": 1990.0,
                        "volume": 0.01, "risk_money": 17.5,
                        "ts": ts})
        journal.append({"type": "close", "alert_id": aid,
                        "ticket": 1, "exit": 2031.0,
                        "reason": "target", "pnl_money": r * 17.5,
                        "r_net": r, "hold_bars": 3, "ts": ts})
    return journal


def test_daily_recap_window_is_trading_day(tmp_path):
    journal = _journal(tmp_path)
    text = build_daily_recap(journal, date(2026, 12, 14))
    assert "Trades: 1" in text and "+1.00R" in text
    assert "trading day" in text
    stats = daily_recap_image_stats(journal, date(2026, 12, 14))
    assert stats["trades"] == 1 and stats["r_net"] == 1.0
    # Tuesday's recap holds the Monday-evening loss.
    text = build_daily_recap(journal, date(2026, 12, 15))
    assert "Trades: 1" in text and "-1.00R" in text


def test_weekly_recap_window_is_trading_week(tmp_path):
    journal = _journal(tmp_path)
    text = build_weekly_recap(journal, date(2026, 12, 14))
    # a1 + a2 inside; a3 (prior week Friday) outside.
    assert "Trades: 2" in text
    assert "trading week" in text


def test_monthly_progress_includes_first_evening(tmp_path):
    journal = TradeJournal(Path(tmp_path) / "j.jsonl")
    # Nov 30 23:30Z = Dec 1 trading day's evening session.
    ts = "2026-11-30T23:30:00+00:00"
    journal.append({"type": "open", "alert_id": "m1",
                    "instrument": "XAUUSD", "playbook": "fvg_limit",
                    "direction": 1, "entry": 2005.0, "stop": 1990.0,
                    "volume": 0.01, "risk_money": 17.5, "ts": ts})
    journal.append({"type": "close", "alert_id": "m1", "ticket": 1,
                    "exit": 2031.0, "reason": "target",
                    "pnl_money": 100.0, "r_net": 1.0,
                    "hold_bars": 3, "ts": ts})
    prog = monthly_target_progress(
        journal, date(2026, 12, 1), target=1000.0)
    assert prog["month_trades"] == 1
    assert prog["month_pnl"] == 100.0


def test_trade_book_scan_today_is_trading_day(tmp_path):
    journal = _journal(tmp_path)
    todays, _opens, _bad = trade_book_scan(journal, "2026-12-14")
    assert [t["alert_id"] for t in todays] == ["a1"]
    bundle = report_bundle(journal, "2026-12-14")
    assert [t["alert_id"] for t in bundle["todays"]] == ["a1"]


# ------------------------------------------------------------ rollover
def _rollover_runner(tmp_path):
    runner = object.__new__(MT5Runner)
    runner.senders = [object()]
    runner.journal = _journal(tmp_path)
    runner.cfg = SimpleNamespace(monthly_target=None)
    runner._last_tick_date = None
    runner.texts = []
    runner._send_alert = lambda text, chart_png=None: \
        runner.texts.append(text)
    runner._daily_recap_png = lambda day: None
    runner._swallow_note = lambda *a: None
    return runner


def test_rollover_fires_at_sunday_open_not_utc_midnight(tmp_path):
    runner = _rollover_runner(tmp_path)
    runner._last_tick_date = date(2026, 12, 11)  # Friday
    # Sunday 23:30Z: Monday's trading day just opened — daily
    # (Friday) + weekly (week of Dec 7) recaps.
    runner._maybe_send_rollover_recap(
        {"time": pd.Timestamp("2026-12-13 23:30", tz="UTC")})
    assert len(runner.texts) == 2
    assert "daily — 2026-12-11" in runner.texts[0]
    assert "weekly — 2026-12-07" in runner.texts[1]
    assert runner._last_tick_date == date(2026, 12, 14)
    # UTC midnight mid-session: nothing.
    runner._maybe_send_rollover_recap(
        {"time": pd.Timestamp("2026-12-14 00:30", tz="UTC")})
    assert len(runner.texts) == 2
    # Monday 23:30Z opens Tuesday: Monday's daily recap (a1).
    runner._maybe_send_rollover_recap(
        {"time": pd.Timestamp("2026-12-14 23:30", tz="UTC")})
    assert len(runner.texts) == 3
    assert "daily — 2026-12-14" in runner.texts[2]
    assert "Trades: 1" in runner.texts[2]


# ------------------------------------------------------------ health
def test_data_health_real_closes_weekday_and_monday():
    # Tuesday daytime, real winter closes: D1 Mon 22:00Z,
    # H4 Tue 10:00Z.  The UTC-floor read invented both a
    # missing H4 and a stale D1 here.
    health = check_data_health(
        _z("2026-12-15T10:00"), _z("2026-12-14T22:00"),
        _z("2026-12-15T12:31"))
    assert health.healthy, health.reason
    # Monday daytime: newest closed D1 is Friday's 22:00Z.
    health = check_data_health(
        _z("2026-12-14T10:00"), _z("2026-12-11T22:00"),
        _z("2026-12-14T12:31"))
    assert health.healthy, health.reason


def test_data_health_genuine_stale_still_fails():
    # D1 stuck at Friday's close on Wednesday: stale.
    health = check_data_health(
        _z("2026-12-16T10:00"), _z("2026-12-11T22:00"),
        _z("2026-12-16T12:31"))
    assert not health.healthy and health.d1_stale
    # H4 stuck two grid steps back in winter: gap named.
    health = check_data_health(
        _z("2026-12-15T02:00"), _z("2026-12-14T22:00"),
        _z("2026-12-15T12:31"))
    assert not health.healthy and health.h4_gap_bars >= 1


# ------------------------------------------------------------ bar close
def test_closed_bar_close_et_boundaries():
    cbc = MT5Feed.closed_bar_close
    # Winter Monday daytime: latest closed D1 is Friday 17:00 EST.
    assert cbc("D1", pd.Timestamp("2026-12-14 12:00", tz="UTC")) \
        == pd.Timestamp("2026-12-11 22:00", tz="UTC")
    # W1 period ends Sunday 17:00 ET.
    assert cbc("W1", pd.Timestamp("2026-12-14 12:00", tz="UTC")) \
        == pd.Timestamp("2026-12-13 22:00", tz="UTC")
    # MN1 ends 17:00 ET on the month's last calendar day.
    assert cbc("MN1", pd.Timestamp("2026-12-14 12:00", tz="UTC")) \
        == pd.Timestamp("2026-11-30 22:00", tz="UTC")
    # H4 closes on the 17:00 ET grid (10:00Z winter).
    assert cbc("H4", pd.Timestamp("2026-12-15 12:31", tz="UTC")) \
        == pd.Timestamp("2026-12-15 10:00", tz="UTC")
    # Summer D1 close 17:00 EDT = 21:00Z.
    assert cbc("D1", pd.Timestamp("2026-07-14 12:00", tz="UTC")) \
        == pd.Timestamp("2026-07-13 21:00", tz="UTC")
    # Derived H2 keeps its UTC alignment.
    assert cbc("H2", pd.Timestamp("2026-12-15 12:31", tz="UTC")) \
        == pd.Timestamp("2026-12-15 12:00", tz="UTC")


# ------------------------------------------------------------ fx ingest
def test_fx_validate_winter_break_is_calendar():
    # H1 bars Mon 20:00,21:00Z then Tue 23:00Z is a real gap;
    # the winter daily break (22:00-23:00Z) alone is not.
    idx = pd.DatetimeIndex([
        "2026-12-14 20:00", "2026-12-14 21:00",
        "2026-12-14 23:00", "2026-12-15 00:00"], tz="UTC")
    df = pd.DataFrame(
        {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0},
        index=idx)
    report = validate_frame(df, "H1")
    assert report["intraweek_gaps_over_2bars"] == 0
    # Sunday-evening bars count into Monday's trading day.
    idx = pd.DatetimeIndex([
        "2026-12-13 23:00", "2026-12-14 00:00",
        "2026-12-14 01:00", "2026-12-14 23:00",
        "2026-12-15 00:00", "2026-12-15 01:00"], tz="UTC")
    df = pd.DataFrame(
        {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0},
        index=idx)
    report = validate_frame(df, "H1")
    assert report["median_bars_per_trading_day"] == 3.0


def test_chart_session_levels_trading_day():
    from goldenswing.charts.structure import session_levels
    # Sunday evening bars (23:00Z) are Monday's session; the
    # completed prior session is Friday, not a Sunday stub.
    idx = pd.DatetimeIndex([
        "2026-12-11 20:00", "2026-12-11 21:00",
        "2026-12-13 23:00", "2026-12-14 00:00"], tz="UTC")
    df = pd.DataFrame(
        {"open": [1.0, 2.0, 5.0, 4.0],
         "high": [1.5, 2.5, 5.5, 4.5],
         "low": [0.5, 1.5, 4.5, 3.5],
         "close": [1.0, 2.0, 5.0, 4.0]}, index=idx)
    levels = session_levels(df, count=2)
    assert [lvl["date"] for lvl in levels] == ["2026-12-11"]
    assert levels[0]["weekday"] == "Friday"
