"""Health lane audit: degenerate inputs must fail loud, never open.

Probe-confirmed on base: NaN thresholds silenced latency/slippage
breaches, note_tick(None/NaN) overwrote a good tick and read live,
out-of-order ticks regressed freshness, NaN heat delayed gap
escalation past 24h, corrupt GapTracker state crashed, future/NaT
bar closes read healthy, zone freshness armed on NaN ATR.
"""
import json
import math
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from goldenswing.live.data_health import DataHealth, GapTracker, check_data_health
from goldenswing.live.freshness import evaluate_zone_freshness, scan_state1
from goldenswing.live.health import HealthMonitor

NOW = datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc)  # Friday
NAN = float("nan")
INF = float("inf")


# ---------------------------------------------------------- HealthMonitor

def test_nan_thresholds_fall_back_to_defaults_and_breach():
    h = HealthMonitor(tick_stale_sec=NAN, latency_warn_sec=NAN,
                      slippage_warn_atr=INF)
    h.note_tick(NOW - timedelta(seconds=300))
    h.note_order(99.0)
    h.note_fill(99.0, 1.0)
    assert h.breaches(NOW) == {"tick_stale", "latency", "slippage"}


def test_bad_threshold_types_do_not_crash_startup():
    h = HealthMonitor(tick_stale_sec=None, latency_warn_sec="abc",
                      slippage_warn_atr=-1)
    h.note_tick(NOW - timedelta(seconds=30))
    assert h.tick_state(NOW) == "live"


def test_note_tick_none_nan_garbage_never_overwrites_good_tick():
    h = HealthMonitor()
    h.note_tick(NOW - timedelta(seconds=300))
    for bad in (None, NAN, INF, "garbage", 0, pd.NaT):
        h.note_tick(bad)
        assert h.tick_state(NOW) == "stale", bad


def test_out_of_order_tick_does_not_regress_freshness():
    h = HealthMonitor()
    h.note_tick(NOW)
    h.note_tick(NOW - timedelta(hours=2))
    assert h.tick_state(NOW) == "live"


def test_far_future_tick_rejected_not_poisoning():
    h = HealthMonitor()
    h.note_tick(datetime.now(timezone.utc) + timedelta(days=1))
    assert h.tick_age_sec() is None


def test_naive_now_is_utc_not_crash():
    h = HealthMonitor()
    h.note_tick(NOW)
    assert h.tick_age_sec(datetime(2026, 1, 2, 12, 1)) == \
        pytest.approx(60.0)


def test_note_order_and_fill_degenerate_dropped_not_crash():
    h = HealthMonitor()
    h.note_order(None)
    h.note_order(-5.0)
    h.note_order("x")
    assert h.latency_stats()["n"] == 0
    h.note_fill(None, 10.0)
    h.note_fill(5.0, "x")
    h.note_fill(1e308, 1e-308)  # ratio overflows to inf
    assert h.slippage_stats()["n"] == 0
    assert "inf" not in h.describe(NOW)


def test_note_market_open_string_false_is_closed():
    h = HealthMonitor()
    h.note_market_open("false")
    assert h.market_open_state is False
    h.note_market_open("banana")
    assert h.market_open_state is None


# ------------------------------------------------------------ data_health

def test_future_and_nat_closes_are_not_healthy():
    far = NOW + timedelta(days=2)
    assert not check_data_health(far, far, NOW).healthy
    assert not check_data_health(pd.NaT, pd.NaT, NOW).healthy


def test_naive_and_string_closes_normalized():
    # Naive = UTC (the feed's convention), ISO strings parse.
    out = check_data_health(datetime(2026, 1, 2, 12),
                            "2026-01-02T00:00:00+00:00", NOW)
    assert out.healthy


def test_gap_heat_nan_escalates_at_holding_threshold(tmp_path):
    g = GapTracker(str(tmp_path))
    g.update(DataHealth(False, "gap", 3), NOW, NAN)
    state = json.loads((tmp_path / "gap_state.json").read_text())
    assert math.isfinite(state["open_gap"]["heat_at_start_pct"])
    event = g.update(DataHealth(False, "gap", 3),
                     NOW + timedelta(hours=30), NAN)
    assert event is not None and event.kind == "escalated"


def test_gap_corrupt_state_quarantined_not_crash(tmp_path):
    (tmp_path / "gap_state.json").write_text("[1, 2]")
    g = GapTracker(str(tmp_path))
    assert g.update(DataHealth(True, "ok"), NOW, 0.0) is None
    assert list(tmp_path.glob("gap_state.corrupt*"))


def test_gap_open_gap_missing_keys_repaired(tmp_path):
    (tmp_path / "gap_state.json").write_text(json.dumps(
        {"open_gap": {"started_at": "2026-01-01T00:00:00+00:00"}}))
    g = GapTracker(str(tmp_path))
    event = g.update(DataHealth(True, "ok"), NOW, 0.0)
    assert event is not None and event.kind == "ended"
    assert event.duration >= timedelta(0)


def test_gap_future_started_at_clamped(tmp_path):
    g = GapTracker(str(tmp_path))
    g.update(DataHealth(False, "gap", 1), NOW, 1.0,
             started_at=NOW + timedelta(days=10))
    event = g.update(DataHealth(True, "ok"),
                     NOW + timedelta(hours=1), 0.0)
    assert event.duration == timedelta(hours=1)


def test_gap_naive_now_and_string_heat(tmp_path):
    g = GapTracker(str(tmp_path))
    g.update(DataHealth(False, "gap", 1), NOW, "hot")
    event = g.update(DataHealth(False, "gap", 1),
                     datetime(2026, 1, 3, 18), "hot")
    assert event is not None and event.kind == "escalated"


# --------------------------------------------------------------- freshness

def _frame():
    return pd.DataFrame(
        {"open": [2000.0] * 30, "high": [2001.0] * 30,
         "low": [1999.0] * 30, "close": [2000.5] * 30,
         "volume": [100] * 30},
        index=pd.date_range("2026-01-01", periods=30, freq="h",
                            tz="UTC"))


def _zone(frame):
    return {"tf": "H1", "level": 2000.0, "top": 2005.0,
            "bottom": 1995.0, "side": "support",
            "status": "active", "score": 80, "touches": 1,
            "swing_ts": frame.index[0]}


def test_freshness_nan_inf_atr_never_arms():
    frame = _frame()
    for atr in (NAN, INF, -1.0, None):
        v = evaluate_zone_freshness(_zone(frame), frame, atr)
        assert not v.arms, atr


def test_scan_nan_price_and_inf_radius_arm_nothing_far():
    frame = _frame()
    assert scan_state1([_zone(frame)], {"H1": frame},
                       NAN, 10.0).armed is None
    assert scan_state1([_zone(frame)], {"H1": frame}, 9999.0,
                       10.0, radius_atr=INF).armed is None
