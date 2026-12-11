"""Geometry floor (execution/geometry_floor.py) — unit tests.

The live 2026-12-11 inversion signal (entry 3683.44 /
invalidation 3682.53 / target 3689.64, ATR 12.89) must be
refused at decision time; healthy geometry must pass; bad
inputs fail closed, never crash.
"""
import pytest

from goldenswing.execution.geometry_floor import (
    GEOMETRY_REASON_CODE,
    MIN_INVALIDATION_ATR,
    MIN_TARGET_ATR,
    assess_geometry,
)

# The exact live signal, from its recorded numbers.
LIVE = {"entry": 3683.44, "invalidation": 3682.53,
        "targets": [3689.64], "direction": 1, "atr": 12.89}


def test_live_signal_refused_on_invalidation_floor():
    g = assess_geometry(**LIVE)
    assert g.refused
    assert g.reason_code == GEOMETRY_REASON_CODE == "risk.geometry"
    assert g.inv_x == pytest.approx(0.91 / 12.89, abs=1e-9)
    assert g.inv_x < MIN_INVALIDATION_ATR
    assert "0.07x ATR" in g.detail


def test_target_floor_fires_when_invalidation_passes():
    # Invalidation 1.0x ATR (passes) but target 0.5x ATR (fails).
    g = assess_geometry(entry=100.0, invalidation=90.0,
                        targets=[105.0], direction=1, atr=10.0)
    assert g.refused
    assert g.reason_code == "risk.geometry"
    assert g.tgt_x == 0.5
    assert g.tgt_x < MIN_TARGET_ATR
    assert "target distance" in g.detail


def test_healthy_geometry_passes():
    g = assess_geometry(entry=100.0, invalidation=90.0,
                        targets=[115.0], direction=1, atr=10.0)
    assert not g.refused
    assert g.reason_code is None
    assert g.inv_x == 1.0 and g.tgt_x == 1.5 and g.range_x == 2.5


def test_short_direction_mirrors():
    g = assess_geometry(entry=100.0, invalidation=110.0,
                        targets=[85.0], direction=-1, atr=10.0)
    assert not g.refused
    assert g.inv_x == 1.0 and g.tgt_x == 1.5


def test_no_target_skips_target_check():
    g = assess_geometry(entry=100.0, invalidation=90.0,
                        targets=None, direction=1, atr=10.0)
    assert not g.refused
    assert "no declared target" in g.detail


def test_zero_atr_fails_closed():
    g = assess_geometry(entry=100.0, invalidation=90.0,
                        targets=[115.0], direction=1, atr=0.0)
    assert g.refused
    assert "ATR not positive" in g.detail


def test_missing_inputs_fail_closed():
    g = assess_geometry(entry=None, invalidation=90.0,
                        targets=[115.0], direction=1, atr=10.0)
    assert g.refused
    assert "not measurable" in g.detail


def test_wrong_side_invalidation_refused():
    # Long with invalidation ABOVE entry: thesis already dead.
    g = assess_geometry(entry=100.0, invalidation=105.0,
                        targets=[115.0], direction=1, atr=10.0)
    assert g.refused
    assert "wrong side" in g.detail


def test_wrong_side_target_refused():
    g = assess_geometry(entry=100.0, invalidation=90.0,
                        targets=[95.0], direction=1, atr=10.0)
    assert g.refused
    assert "does not pay" in g.detail


def test_degenerate_zero_distance_refused():
    g = assess_geometry(entry=100.0, invalidation=100.0,
                        targets=[115.0], direction=1, atr=10.0)
    assert g.refused
