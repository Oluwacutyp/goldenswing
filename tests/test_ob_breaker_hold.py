"""OB vs breaker hold construction + census breaker polarity.

Measurement: scripts/ob_breaker_hold.py, record
~/workspace/gs-ob-breaker-verify/LANE_RECORD.md (2026-12-12).
These tests pin the trade construction and the corrected
breaker polarity in live/patterns.py (a bullish OB breaks on a
close BELOW its bottom, not above its top).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.live.patterns import breaker_blocks, order_blocks

_spec = importlib.util.spec_from_file_location(
    "ob_breaker_hold",
    Path(__file__).resolve().parents[1]
    / "scripts/ob_breaker_hold.py")
_mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _mod
_spec.loader.exec_module(_mod)
Zone, zone_test = _mod.Zone, _mod.zone_test


def _bars(rows):
    o = np.array([r[0] for r in rows], float)
    h = np.array([r[1] for r in rows], float)
    l = np.array([r[2] for r in rows], float)
    c = np.array([r[3] for r in rows], float)
    atr = np.full(len(rows), 2.0)
    return o, h, l, c, atr


def test_zone_hold_target_before_stop():
    # Bullish zone 97-100, validated bar 0, depart, return, rally.
    # Zone wide enough that risk clears the friction cap
    # (spread/risk <= 0.10, scripts8b): risk 3.5, ratio 0.069.
    rows = [(100, 100.5, 99.5, 100.2),      # valid_from
            (101, 102, 100.8, 101.5),       # depart (>100+1)
            (101, 101.2, 99.9, 100.8),      # return touch 100
            (100.8, 106, 100.5, 105.5)]     # target 105.25
    o, h, l, c, atr = _bars(rows)
    r = zone_test(o, h, l, c, atr, Zone(1, 100.0, 97.0, 0, "ob", 0))
    assert r["tested"] and r["outcome"] == "target"
    # risk = 100 - (97 - 0.5) = 3.5; net = 1.5 - 0.24/3.5
    assert abs(r["r_net"] - (1.5 - 0.24 / 3.5)) < 1e-9


def test_zone_stop_first_same_bar():
    rows = [(100, 100.5, 99.5, 100.2),
            (101, 102, 100.8, 101.5),
            (101, 106, 96.0, 103.0),        # both hit: stop wins
            (103, 103.5, 102.5, 103.2)]     # bar after the test
    o, h, l, c, atr = _bars(rows)
    # Same 97-100 zone as above (friction cap, scripts8b):
    # stop 96.5 and target 105.25 both inside bar 2's range.
    r = zone_test(o, h, l, c, atr, Zone(1, 100.0, 97.0, 0, "ob", 0))
    assert r["tested"] and r["outcome"] == "stop"
    assert r["r_net"] < -1.0


def test_zone_closed_through_before_departure_untested():
    rows = [(100, 100.5, 99.5, 100.2),
            (99.5, 99.6, 98.0, 98.5)]       # close below bottom
    o, h, l, c, atr = _bars(rows)
    r = zone_test(o, h, l, c, atr, Zone(1, 100.0, 99.0, 0, "ob", 0))
    assert not r["tested"] and r["why"] == "closed_through_first"


def _df(tail_rows):
    # 40 quiet bars, bearish OB candle, bullish displacement,
    # then caller-supplied tail.
    rows = [(100.0, 100.1, 99.9, 100.05)] * 40
    rows.append((100.0, 100.1, 99.8, 99.9))    # bearish OB candle
    rows.append((99.9, 103.2, 99.85, 103.0))   # displacement up
    rows.extend(tail_rows)
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="15min")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                        index=idx)


def test_breaker_requires_close_through_far_edge():
    # Price closes above the OB top (continuation) but never
    # below its bottom: NOT a breaker (the old code said it was).
    df = _df([(103.0, 104.0, 102.5, 103.8)] * 5)
    assert order_blocks(df), "fixture must form an OB"
    assert breaker_blocks(df) == []


def test_breaker_flips_when_ob_closed_through():
    df = _df([(103.0, 103.4, 102.5, 103.2),
              (102.0, 102.2, 99.0, 99.5),     # close < bottom 99.8
              (99.5, 99.9, 98.8, 99.2)])
    brk = breaker_blocks(df)
    assert len(brk) == 1
    assert brk[0]["kind"] == "breaker"
    assert brk[0]["direction"] == -1          # flipped bearish
    assert abs(brk[0]["bottom"] - 99.8) < 1e-9
