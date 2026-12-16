"""Census/evidence-map degenerate audit (census2 lane).

Corrupt is absent, never fabricated: one bad section is its own
unavailable (not the whole snapshot silently swallowed), a
corrupt frame records no zone/direction, junk detector returns
are total, and the runner's shared census cache cannot be
poisoned by one record's mutation.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.execution.census_reads import census_reads
from goldenswing.live import census_evidence as ce


def _frame(n=80):
    idx = pd.date_range("2026-12-01", periods=n, freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.5, "volume": 10.0}, index=idx)


def test_clean_snapshot_recorded():
    snap = ce.census_snapshot(frame=_frame(), tf="H1")
    assert snap["status"] == "recorded"
    assert snap["premium_discount"]["status"] == "recorded"


def test_corrupt_frame_unavailable_not_fabricated():
    frame = _frame().assign(close=np.nan, high=np.inf, low=-5.0)
    snap = ce.census_snapshot(frame=frame, tf="H1")
    assert snap["status"] == "unavailable"


def test_missing_column_and_junk_frames_total():
    for frame in (_frame().drop(columns=["close"]),
                  _frame().assign(close="x"), [1, 2], "junk",
                  _frame().reset_index(drop=True),
                  _frame().iloc[::-1]):
        snap = ce.census_snapshot(frame=frame, tf="H1")
        assert snap["status"] == "unavailable", frame


def test_junk_h1_dxy_only_kills_rs_section():
    snap = ce.census_snapshot(frame=_frame(), tf="H1",
                              h1_frame="junk", dxy_frame="junk")
    assert snap["status"] == "recorded"
    assert snap["relative_strength"]["status"] == "unavailable"
    assert snap["candles"]["status"] == "recorded"


def test_section_crash_is_own_unavailable(monkeypatch):
    def boom(frame):
        raise RuntimeError("detector died")
    monkeypatch.setattr(ce, "premium_discount_snapshot", boom)
    snap = ce.census_snapshot(frame=_frame(), tf="H1")
    assert snap["status"] == "recorded"
    assert snap["premium_discount"]["status"] == "unavailable"
    assert "RuntimeError" in snap["premium_discount"]["reason"]


def test_premium_discount_junk_returns(monkeypatch):
    monkeypatch.setattr(ce._live_patterns, "premium_discount",
                        lambda f: "junk")
    assert ce.premium_discount_snapshot(
        _frame())["status"] == "unavailable"
    monkeypatch.setattr(
        ce._live_patterns, "premium_discount",
        lambda f: {"eq": float("inf"), "zone": "discount",
                   "allowed_direction": 1})
    assert ce.premium_discount_snapshot(
        _frame())["status"] == "unavailable"
    monkeypatch.setattr(
        ce._live_patterns, "premium_discount",
        lambda f: {"eq": 100.0, "ote": "junk",
                   "range_high": 101.0, "range_low": 99.0,
                   "zone": "premium",
                   "allowed_direction": "false"})
    out = ce.premium_discount_snapshot(_frame())
    # census5a: zone without a sound allowed_direction is no
    # read (the pair is one fact); auxiliary OTE junk alone
    # still nulls rather than killing the section.
    assert out["status"] == "unavailable"


def test_blocks_junk_rows(monkeypatch):
    monkeypatch.setattr(
        ce._live_patterns, "breaker_blocks",
        lambda f: ["junk", {"bar_index": "x", "top": True,
                            "direction": 5}])
    breakers, _ = ce.blocks_snapshot(_frame())
    # census3: a block with no sound top/bottom is absent,
    # never a counted freshest row.
    assert breakers["count"] == 0
    assert breakers["freshest"] == []


def test_num_and_exact_int_refuse_bool_string():
    assert ce._num(True) is None
    assert ce._num("3.5") is None
    assert ce._exact_int(True) is None
    assert ce._exact_int(1.9) is None
    assert ce._exact_int(float("nan")) is None


def test_candles_one_bar_unavailable():
    assert ce.candles_snapshot(
        _frame().iloc[:1])["status"] == "unavailable"


def test_reads_junk_reason_not_fabricated():
    _, block = census_reads({"status": "x", "reason": 123}, 1)
    assert block["reason"] == "census unavailable"
    reads, block = census_reads({"status": "recorded"}, "junk")
    assert reads == [] and block["voted"] == []


def test_unavailable_reason_sanitized():
    assert ce.census_unavailable(None)["reason"]
    assert ce.census_unavailable("why")["reason"] == "why"
