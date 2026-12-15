"""QM checklist DST audit: session evidence follows exchange wall
clocks (winter-identical to the measured fixed-UTC buckets, summer
shifted), and the Friday entry cutoff is 15:00 ET year-round."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from goldenswing.execution.entry_gates import is_friday_close
from goldenswing.playbooks.qm_checklist import _session_of, checklist_evidence
from goldenswing.playbooks.qm_m5 import _Touch


def _old_bucket(hour):
    if 0 <= hour < 7:
        return "asia"
    if 7 <= hour < 12:
        return "london"
    if 12 <= hour < 16:
        return "overlap"
    if 16 <= hour < 21:
        return "ny"
    return "offhours"


def test_winter_identity_with_measured_buckets():
    # January (EST/GMT): DST-aware == fixed-UTC measured basis.
    for hour in range(24):
        ts = pd.Timestamp(2026, 1, 15, hour, tz="UTC")
        assert _session_of(ts) == _old_bucket(hour), hour


def test_summer_boundaries_follow_wall_clocks():
    # June (EDT/BST): London opens 06:00Z, NY opens 11:00Z,
    # London closes 15:00Z, NY closes 20:00Z.
    cases = {5: "asia", 6: "london", 10: "london", 11: "overlap",
             14: "overlap", 15: "ny", 19: "ny", 20: "offhours"}
    for hour, want in cases.items():
        ts = pd.Timestamp(2026, 6, 15, hour, tz="UTC")
        assert _session_of(ts) == want, hour


def test_gap_week_us_sprung_uk_not():
    # 2026-03-16: US on EDT, UK still GMT. NY opens 11:00Z,
    # London closes 16:00Z -> overlap 11:00-16:00Z.
    assert _session_of(pd.Timestamp(2026, 3, 16, 10, tz="UTC")) == "london"
    assert _session_of(pd.Timestamp(2026, 3, 16, 11, tz="UTC")) == "overlap"
    assert _session_of(pd.Timestamp(2026, 3, 16, 15, tz="UTC")) == "overlap"
    assert _session_of(pd.Timestamp(2026, 3, 16, 16, tz="UTC")) == "ny"


def test_degenerate_timestamp_abstains():
    assert _session_of(None) is None
    assert _session_of(pd.NaT) is None
    assert _session_of("2026-06-15") is None
    assert _session_of(12345) is None


def test_checklist_session_evidence_summer():
    touch = _Touch(direction=-1, touch_index=10, qm_level=100.0,
                   head=104.0, neckline=96.0, break_index=6,
                   p0_index=0, p1_index=2, p2_index=4, atr=2.0,
                   tags=["sweep_head"])
    o = np.full(12, 99.0)
    h = np.full(12, 99.5)
    low = np.full(12, 98.0)
    c = np.full(12, 98.5)
    # Summer 11:30Z is overlap (+0.5); fixed-UTC called it london.
    ev = checklist_evidence(
        touch, o, h, low, c,
        timestamp=pd.Timestamp("2026-06-15 11:30", tz="UTC"))
    assert ev["session"] == "overlap"
    assert ev["evidence"]["session_overlap_asia"] == 0.5
    # Naive timestamp is UTC by repo convention.
    ev2 = checklist_evidence(
        touch, o, h, low, c,
        timestamp=pd.Timestamp("2026-06-15 11:30"))
    assert ev2["session"] == "overlap"


def test_friday_cutoff_two_hours_before_close_year_round():
    # Weekly close 17:00 ET; cutoff 15:00 ET both seasons.
    assert is_friday_close(
        datetime(2026, 1, 9, 19, 59, tzinfo=timezone.utc)) is False
    assert is_friday_close(
        datetime(2026, 1, 9, 20, 0, tzinfo=timezone.utc)) is True
    assert is_friday_close(
        datetime(2026, 7, 10, 18, 59, tzinfo=timezone.utc)) is False
    assert is_friday_close(
        datetime(2026, 7, 10, 19, 0, tzinfo=timezone.utc)) is True
    # feed4: degenerate clock fails closed.
    assert is_friday_close(None) is True
    assert is_friday_close("friday") is True
