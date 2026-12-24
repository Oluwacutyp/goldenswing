"""Feed round4 slice C: staleness clocks + status truth audit.

Probe shapes (failing-first on dc915f5):
- _feed_degraded judged a frozen feed on the stale tick's own
  clock, so age read 0 and the order gate stayed open.
- check_data_health's H4 tolerance masked a multi-bar/30d gap
  inside the tolerance window and a missing Friday all weekend;
  a future close read fresh; a now a year ahead read fresh.
- HealthMonitor's broker known-closed flag never expired
  against an open calendar; a mutated inf/huge threshold
  silenced staleness; huge-int shapes raised OverflowError.
- fmt_feed_line read ok="false" as OK; report_feed_status
  defaulted a missing ok to True; the isolated feed returned
  {} for a dead worker.
- PollingFeed counted an empty fetch as success (backoff reset
  + success stamp refreshed); mutated 1e12 stale windows were
  honoured at use.
- News blackout gated placement only: a resting pending could
  fill inside the print window.
"""
import logging
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pandas as pd
from test_p3_trader import _drive_one, _FakeScore, _flat_h1, _runner, _sig, _StubPB

from goldenswing.alerts.commands import fmt_feed_line
from goldenswing.execution.mt5_isolated import IsolatedMT5Feed
from goldenswing.feed import poll
from goldenswing.feed.poll import FeedConfig, PollingFeed
from goldenswing.live.data_health import check_data_health
from goldenswing.live.health import HealthMonitor
from goldenswing.live.news import NewsCalendar, NewsEvent

UTC = timezone.utc
HUGE = 10 ** 400


def _z(s):
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


def _market_open(monkeypatch):
    import goldenswing.live.health as health_mod
    import goldenswing.live.market_hours as hours_mod
    # Health imported the function by value; the runner reads it
    # as a market_hours module attribute for its market-closed
    # order guard (judged before the feed leg, battery83).
    # Patching only health left the guard on the wall clock, so
    # on a genuinely closed market (Christmas Eve early close)
    # market_closed masked the feed refusal under test (b88).
    monkeypatch.setattr(health_mod, "xauusd_market_open",
                        lambda now=None: True)
    monkeypatch.setattr(hours_mod, "xauusd_market_open",
                        lambda now=None: True)
    monkeypatch.setattr(health_mod, "seconds_since_market_open",
                        lambda now=None: None)


# ---------------------------------------------------------- 1 frozen feed
def test_frozen_feed_degraded_on_wall_clock(tmp_path, monkeypatch):
    _market_open(monkeypatch)
    runner = _runner(tmp_path)
    frozen = datetime.now(UTC) - timedelta(hours=1)
    runner._last_tick = {"mid": 2000.0, "bid": 1999.8,
                         "ask": 2000.2, "time": frozen}
    runner._health.note_tick(frozen)
    degraded, reason = runner._feed_degraded()
    assert degraded is True, reason
    assert "stale" in reason


def test_frozen_feed_order_gate_refuses(tmp_path, monkeypatch):
    _market_open(monkeypatch)
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    frozen = datetime.now(UTC) - timedelta(hours=1)
    runner._last_tick = {"mid": 2000.0, "bid": 1999.8,
                         "ask": 2000.2, "time": frozen}
    runner._health.note_tick(frozen)
    h1 = _flat_h1()
    runner._stack = NS(frames={"H1": h1})
    runner._score_for = lambda **kw: _FakeScore(70.0, 25.0, 15.0)
    _drive_one(runner, _StubPB("fvg_midline", _sig()), h1)
    assert runner.executor.orders == []
    assert runner._blocked_leg_counts.get("feed", 0) == 1


def test_replay_tick_clock_still_judges_replay(tmp_path, monkeypatch):
    """Guard: a pinned historical (replay/test) tick clock is
    judged on that clock, not the wall — the acceptance cycle
    drives 2026-09 ticks and must not read feed-dead."""
    _market_open(monkeypatch)
    runner = _runner(tmp_path)
    runner._health.note_tick("2026-10-14 12:00:00")
    assert runner._feed_degraded() == (False, "")


# ---------------------------------------------------------- 2 data health
def test_h4_tolerance_does_not_mask_multibar_gap():
    # 10 min past the 14:00Z H4 boundary (inside the 30m
    # tolerance) with the newest H4 30 days old: the OLDER
    # expected bar is long overdue and must be judged.
    out = check_data_health(_z("2026-11-15T14:00"),
                            _z("2026-12-14T22:00"),
                            _z("2026-12-15T14:10"))
    assert not out.healthy and out.h4_gap_bars >= 100, out


def test_weekend_missing_friday_is_a_gap():
    # Saturday, newest bars are Thursday's close: Friday is
    # missing and the weekend rewind must not mask it.
    out = check_data_health(_z("2026-12-10T22:00"),
                            _z("2026-12-10T22:00"),
                            _z("2026-12-12T15:00"))
    assert not out.healthy and out.h4_gap_bars >= 1, out
    # Control: Friday's bars present reads healthy all weekend.
    ok = check_data_health(_z("2026-12-11T20:00"),
                           _z("2026-12-11T00:00"),
                           _z("2026-12-12T15:00"))
    assert ok.healthy, ok


def test_future_close_does_not_mask_missing():
    now = _z("2026-12-15T12:31")
    out = check_data_health(now + timedelta(hours=3),
                            _z("2026-12-14T22:00"), now)
    assert not out.healthy, out
    out = check_data_health(_z("2026-12-15T10:00"),
                            now + timedelta(hours=12), now)
    assert not out.healthy and out.d1_stale, out
    # Small clock skew on a close is still fresh: the stamp
    # sits minutes past the 10:00Z grid close and minutes
    # ahead of our clock (an off-grid stamp is a forming bar
    # since data11c, never skew).
    ok = check_data_health(_z("2026-12-15T10:04"),
                           _z("2026-12-14T22:00"),
                           _z("2026-12-15T10:01"))
    assert ok.healthy, ok


def test_parse_now_far_future_is_junk():
    wall = datetime.now(UTC)
    for ahead in (timedelta(days=30), timedelta(days=365)):
        far = wall + ahead
        out = check_data_health(far, far, far)
        assert not out.healthy and "unknown" in out.reason, out


# ---------------------------------------------------------- 3 health monitor
def test_known_closed_flag_expires_against_open_calendar(monkeypatch):
    _market_open(monkeypatch)
    wall = datetime.now(UTC)
    h = HealthMonitor()
    h.note_tick(wall - timedelta(hours=1))
    h.note_market_open(False)
    assert h.tick_state(wall) == "closed_expected"
    # The flag is never refreshed and the calendar says open:
    # disagreement fails closed, not closed_expected forever.
    assert h.tick_state(wall + timedelta(minutes=10)) == "stale"
    assert "tick_stale" in h.breaches(wall + timedelta(minutes=10))


def test_mutated_threshold_revalidated_at_use(monkeypatch):
    _market_open(monkeypatch)
    wall = datetime.now(UTC)
    for bad in (float("inf"), float("nan"), 1e12, HUGE, "false"):
        h = HealthMonitor()
        h.note_tick(wall - timedelta(seconds=300))
        h.tick_stale_sec = bad
        assert h.tick_state(wall) == "stale", bad
    assert HealthMonitor(tick_stale_sec=HUGE).tick_stale_sec == 120.0


def test_health_huge_int_shapes_do_not_crash(monkeypatch):
    _market_open(monkeypatch)
    wall = datetime.now(UTC)
    h = HealthMonitor()
    h.note_market_open(HUGE)
    assert h.market_open_state is None
    h.note_order(HUGE)
    h.note_fill(HUGE, 1.0)
    h.note_fill(1.0, HUGE)
    assert h.latency_stats()["n"] == 0
    assert h.slippage_stats()["n"] == 0
    h.note_tick(wall - timedelta(seconds=300))
    h._latencies.append(float("inf"))
    h._slippages.append(HUGE)
    assert h.latency_stats()["max"] is None
    assert h.slippage_stats()["max_atr"] is None
    for junk in (HUGE, "junk", object()):
        h._last_tick = junk
        assert h.tick_state(wall) in ("stale", "no_ticks")
        assert h.describe(wall)


# ---------------------------------------------------------- 4 status truth
def test_fmt_feed_line_string_false_is_not_ok():
    for fs in ({"ok": "false", "reason": "down"}, {"ok": 1},
               {"reason": "down"}, {}):
        line = fmt_feed_line(fs, None, None)
        assert "STALE" in line and "OK ✅" not in line, (fs, line)
    assert "OK ✅" in fmt_feed_line({"ok": True}, None, None)


def test_report_feed_status_missing_ok_logs(tmp_path, caplog):
    runner = _runner(tmp_path)
    for fs in ({"reason": "down"}, {"ok": "false"}, {}, None,
               "junk"):
        caplog.clear()
        with caplog.at_level(logging.ERROR):
            runner.report_feed_status(fs)
        assert "FEED_ERROR" in caplog.text, fs
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        runner.report_feed_status({"ok": True, "reason": None})
    assert "FEED_ERROR" not in caplog.text


def test_isolated_poll_status_dead_worker_not_ok():
    for result in ({}, None, {"reason": "x"}, {"ok": "false"},
                   "junk"):
        feed = IsolatedMT5Feed(
            client=NS(call=lambda *a, _r=result, **k: _r,
                      last_symbol=None))
        status = feed.poll_status()
        assert status["ok"] is False and status["reason"], result

    def _dead(*a, **k):
        raise RuntimeError("worker dead")
    feed = IsolatedMT5Feed(client=NS(call=_dead, last_symbol=None))
    status = feed.poll_status()
    assert status["ok"] is False and "worker" in status["reason"]


# ---------------------------------------------------------- 5 polling feed
def _empty():
    return pd.DataFrame(
        columns=["open", "high", "low", "close", "volume"],
        index=pd.DatetimeIndex([], tz="UTC"))


def _bars(stamp):
    return pd.DataFrame(
        {"open": [2600.0], "high": [2601.0], "low": [2599.0],
         "close": [2600.0], "volume": [1.0]},
        index=pd.DatetimeIndex([stamp]))


def test_polling_empty_fetch_is_failure_not_success(monkeypatch):
    monkeypatch.setattr(poll, "fetch_recent",
                        lambda *a, **k: _empty())
    feed = PollingFeed(FeedConfig())
    feed._failures = 2
    feed._last_poll_ok = time.time() - 600
    feed._last_bar_time = pd.Timestamp.now(tz="UTC") \
        - pd.Timedelta(hours=1)
    before_ok = feed._last_poll_ok
    out = feed.fetch_new(pd.Timestamp.now(tz="UTC")
                         - pd.Timedelta(hours=2))
    assert len(out) == 0
    assert feed._failures == 3
    assert feed._last_poll_ok == before_ok
    assert feed.poll_interval > feed.cfg.poll_seconds


def test_polling_empty_warm_fetch_not_success(monkeypatch):
    import goldenswing.backtest.data as data_mod
    history = _bars(pd.Timestamp.now(tz="UTC")
                    - pd.Timedelta(hours=2))
    monkeypatch.setattr(data_mod, "load_gold_h1", lambda: history)
    monkeypatch.setattr(poll, "fetch_recent",
                        lambda *a, **k: _empty())
    feed = PollingFeed(FeedConfig())
    df = feed.warm_start()
    assert len(df) == 1  # history still served
    assert feed._failures >= 1
    assert feed.poll_status()["ok"] is False


def test_polling_mutated_stale_windows_recapped():
    feed = PollingFeed(FeedConfig(weekend_grace=False))
    feed._last_poll_ok = time.time() - 2 * 3600
    feed._last_bar_time = pd.Timestamp.now(tz="UTC") \
        - pd.Timedelta(hours=1)
    feed.cfg.stale_poll_minutes = 1e12
    assert feed.poll_status()["ok"] is False
    feed._last_poll_ok = time.time()
    feed._last_bar_time = pd.Timestamp.now(tz="UTC") \
        - pd.Timedelta(days=30)
    feed.cfg.stale_bar_hours = 1e12
    assert feed.poll_status()["ok"] is False
    feed.cfg.stale_bar_hours = HUGE
    assert feed.poll_status()["ok"] is False


# ---------------------------------------------------------- 6 news pendings
def _calendar(events):
    cal = NewsCalendar()
    cal._cached = list(events)
    cal._cached_at = time.time()
    return cal


def _pending(runner, ticket, *, is_layer=False):
    from goldenswing.execution.mt5_runner import PendingOrderState
    runner._pending_orders[ticket] = PendingOrderState(
        ticket=ticket, kind="limit", direction=1, level=1995.0,
        volume=0.01, sl=1985.0, tp=2030.0,
        alert_id=f"MT5-test-{ticket}", playbook="fvg_midline",
        zone=None, invalidation=1990.0, placed_bar=1, expiry_bar=9,
        is_layer=is_layer)


def _news_runner(tmp_path, event):
    runner = _runner(tmp_path, news_pause_enabled=True,
                     news_calendar=_calendar([event]))
    return runner


def test_news_preprint_cancels_resting_pending(tmp_path):
    now = datetime(2026, 1, 6, 13, 0, tzinfo=UTC)
    # CPI in 20m: pause window opens in 5m, inside preprint lead.
    runner = _news_runner(tmp_path, NewsEvent(
        "CPI y/y", now + timedelta(minutes=20)))
    _pending(runner, 777)
    _pending(runner, 778, is_layer=True)
    stats = {}
    runner._maybe_news_blackout_pendings(
        {"mid": 2000.0, "time": now}, stats)
    assert 777 not in runner._pending_orders
    assert 778 in runner._pending_orders  # layers are management
    assert stats.get("news_pending_cancelled") == 1
    notes = [r.get("text", "") for r in runner.journal.records()]
    assert any("news" in n and "777" in n for n in notes)


def test_news_blackout_cancels_resting_pending(tmp_path):
    now = datetime(2026, 1, 6, 13, 0, tzinfo=UTC)
    # High-impact print in 5m: inside the pause window already.
    runner = _news_runner(tmp_path, NewsEvent(
        "Retail Sales m/m", now + timedelta(minutes=5)))
    _pending(runner, 777)
    stats = {}
    runner._maybe_news_blackout_pendings(
        {"mid": 2000.0, "time": now}, stats)
    assert 777 not in runner._pending_orders
    assert stats.get("news_pending_cancelled") == 1


def test_news_far_event_leaves_pending(tmp_path):
    now = datetime(2026, 1, 6, 13, 0, tzinfo=UTC)
    runner = _news_runner(tmp_path, NewsEvent(
        "CPI y/y", now + timedelta(hours=3)))
    _pending(runner, 777)
    runner._maybe_news_blackout_pendings(
        {"mid": 2000.0, "time": now}, {})
    assert 777 in runner._pending_orders
