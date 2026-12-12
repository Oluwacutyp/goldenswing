"""SMC reference detectors (vendored pyvsmc) + cross-check harness.

Adapted from upstream pyvsmc tests (MIT): causality is the bar —
output at bar t must not change when bars after t are removed.
Mitigation/IFVG/OB-mitigation are lifecycle facts indexed by the
future bar that caused them, so causality is asserted on formation
and on events known by t, exactly as upstream does.
"""
from __future__ import annotations

import numpy as np
import pytest

from goldenswing.smc_reference import (
    detect_fvg,
    detect_liquidity,
    detect_order_blocks,
    detect_structure,
    detect_swings,
    detect_zones,
)
from goldenswing.smc_reference import fvg as fvg_mod
from goldenswing.smc_reference.crosscheck import crosscheck


def _ohlc(n=300, seed=7):
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0, 1, n))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + rng.uniform(0, 1, n)
    low = np.minimum(open_, close) - rng.uniform(0, 1, n)
    return open_, high, low, close


# ------------------------------------------------------------- causality
@pytest.mark.parametrize("window", [1, 2, 3])
def test_structure_is_causal(window):
    _, h, lo, c = _ohlc()
    full = detect_structure(h, lo, c, window_size=window)
    for t in range(2 * window + 1, len(c), 7):
        part = detect_structure(h[:t + 1], lo[:t + 1], c[:t + 1],
                                window_size=window)
        for f in ("bos_bullish", "bos_bearish", "choch_bullish",
                  "choch_bearish", "bos_level", "choch_level", "trend"):
            a, b = getattr(full, f)[t], getattr(part, f)[t]
            assert (a == b) or (np.isnan(a) and np.isnan(b)), (f, t)


def test_zones_and_liquidity_are_causal():
    _, h, lo, c = _ohlc()
    full_z = detect_zones(h, lo, c, window_size=2)
    full_l = detect_liquidity(h, lo, c, window_size=2,
                              equal_threshold=0.01)
    for t in range(10, len(c), 7):
        pz = detect_zones(h[:t + 1], lo[:t + 1], c[:t + 1], window_size=2)
        pl = detect_liquidity(h[:t + 1], lo[:t + 1], c[:t + 1],
                              window_size=2, equal_threshold=0.01)
        for f in ("premium", "discount", "equilibrium", "range_high",
                  "range_low", "in_ote"):
            a, b = getattr(full_z, f)[t], getattr(pz, f)[t]
            assert (a == b) or (np.isnan(a) and np.isnan(b)), (f, t)
        for f in ("equal_swing_high", "equal_swing_low",
                  "sweep_high", "sweep_low"):
            assert getattr(full_l, f)[t] == getattr(pl, f)[t], (f, t)


def test_fvg_formation_and_ob_anchors_are_causal():
    o, h, lo, c = _ohlc()
    full_f = detect_fvg(h, lo)
    full_ob = detect_order_blocks(o, h, lo, c, lookback=5)
    for t in range(10, len(c), 7):
        pf = detect_fvg(h[:t + 1], lo[:t + 1])
        assert np.array_equal(full_f.bullish[:t + 1], pf.bullish)
        assert np.array_equal(full_f.bearish[:t + 1], pf.bearish)
        po = detect_order_blocks(o[:t + 1], h[:t + 1], lo[:t + 1],
                                 c[:t + 1], lookback=5)
        # OBs known by t (validated <= t) must already exist in prefix.
        known = full_ob.bullish_ob[:t + 1] & \
            (full_ob.validated_index[:t + 1] <= t) & \
            (full_ob.validated_index[:t + 1] >= 0)
        assert np.array_equal(known & po.bullish_ob, known)


# ------------------------------------------------------------------- FVG
def test_fvg_known_gap_mitigation_ifvg():
    # Bullish FVG at bar 2: low 11 > high[0] 10, zone [10, 11], CE 10.5.
    high = np.array([10., 12., 13., 12., 10.4, 10.2])
    low = np.array([9., 10., 11., 10.8, 9.9, 8.0])
    close = np.array([9.5, 11.5, 12.5, 11., 10.1, 8.5])
    r = detect_fvg(high, low, compute_mitigation=True, close=close)
    assert r.bullish[2]  # a bearish gap also forms later at bar 5
    assert (r.bullish_lower[2], r.bullish_upper[2], r.ce_level[2]) == \
        (10., 11., 10.5)
    assert r.mitigated_index[2] == 3        # low 10.8 touches zone
    assert r.mitigated_50_index[2] == 4     # low 9.9 <= CE
    assert r.mitigated_full_index[2] == 4   # low 9.9 <= lower
    assert not r.inverted[2]                # close at full bar 10.1 > 10


def test_fvg_inverted_requires_close_through():
    high = np.array([10., 12., 13., 10.4])
    low = np.array([9., 10., 11., 9.9])
    close = np.array([9.5, 11.5, 12.5, 9.95])   # close below lower 10
    r = detect_fvg(high, low, compute_mitigation=True, close=close)
    assert r.inverted[2]
    # No closes supplied: IFVG is unmeasured, never claimed (both paths).
    r2 = detect_fvg(high, low, compute_mitigation=True)
    assert r2.mitigated_full[2] and not r2.inverted[2]


def test_fvg_numba_fallback_parity(monkeypatch):
    _, h, lo, c = _ohlc()
    a = detect_fvg(h, lo, compute_mitigation=True, close=c)
    monkeypatch.setattr(fvg_mod, "_HAS_NUMBA", False)
    b = detect_fvg(h, lo, compute_mitigation=True, close=c)
    for f in ("bullish", "bearish", "mitigated", "mitigated_index",
              "mitigated_50_index", "mitigated_full_index", "inverted"):
        assert np.array_equal(getattr(a, f), getattr(b, f)), f
    b2 = detect_fvg(h, lo, compute_mitigation=True)  # fallback, no close
    assert not b2.inverted.any()


def test_fvg_min_gap_filter_and_nan():
    high = np.array([10., 12., 13., np.nan, 13.])
    low = np.array([9., 10., 11., 11., 12.])
    assert detect_fvg(high, low).bullish[2]
    assert not detect_fvg(high, low, min_gap_size=2.0).bullish.any()
    assert not detect_fvg(high, low).bullish[3]  # NaN triplet invalid


# ---------------------------------------------------------------- swings
def test_swings_tie_modes():
    high = np.array([1., 5., 5., 5., 1.])
    low = np.array([0., 1., 1., 1., 0.])
    first = detect_swings(high, low, window_size=1, tie="first")
    assert list(np.where(first.swing_high)[0]) == [1]
    strict = detect_swings(high, low, window_size=1, tie="strict")
    assert not strict.swing_high.any()
    flat = detect_swings(np.ones(7), np.ones(7), window_size=2, tie="first")
    assert not flat.swing_high.any() and not flat.swing_low.any()
    with pytest.raises(ValueError):
        detect_swings(high, low, tie="bogus")


# ------------------------------------------------------- structure / OB
def test_structure_bos_then_choch():
    # Swing high 10 (bar2), close through it (BOS), swing low 8 (bar6),
    # close below it after uptrend (CHOCH bearish).
    high = np.array([9., 9.5, 10., 9.6, 9.7, 10.6, 10.4, 9.0, 8.6, 8.5, 8.4])
    low = np.array([8.5, 9., 9.4, 9.2, 9.3, 10.0, 9.8, 8.0, 8.2, 8.1, 7.6])
    close = np.array([9.2, 9.4, 9.8, 9.5, 9.6, 10.5, 10.2, 8.4, 8.3, 8.2, 7.8])
    r = detect_structure(high, low, close, window_size=2, tie="first")
    assert r.bos_bullish[5] and r.bos_level[5] == 10.
    assert r.trend[5] == 1
    assert r.choch_bearish[10] and r.choch_level[10] == 8.0
    assert r.trend[-1] == -1


def test_order_block_anchor_is_last_opposing_candle():
    o, h, lo, c = _ohlc(200, seed=3)
    r = detect_order_blocks(o, h, lo, c, compute_mitigation=True)
    assert r.bullish_ob.any() or r.bearish_ob.any()
    for i in np.where(r.bullish_ob)[0]:
        assert c[i] < o[i]                      # bearish candle
        assert r.validated_index[i] > i         # impulse after anchor
        assert r.ob_low[i] == lo[i] and r.ob_high[i] == h[i]
    for i in np.where(r.bearish_ob & ~r.bullish_ob)[0]:
        assert c[i] > o[i]


def test_liquidity_sweep_and_zones():
    _, h, lo, c = _ohlc()
    liq = detect_liquidity(h, lo, c, window_size=2)
    for i in np.where(liq.sweep_high)[0]:
        assert h[i] > liq.sweep_level[i] > c[i] or c[i] < liq.sweep_level[i]
    z = detect_zones(h, lo, c, window_size=2)
    both = z.premium & z.discount
    assert not both.any()
    valid = ~np.isnan(z.equilibrium_level)
    assert np.allclose(z.equilibrium_level[valid],
                       (z.range_high[valid] + z.range_low[valid]) / 2)


# ------------------------------------------------------------ cross-check
def test_crosscheck_fvg_formation_agrees_exactly_on_synthetic():
    o, h, lo, c = _ohlc(400, seed=11)
    bars = {"ts": [f"2026-01-01T{i // 60:02d}:{i % 60:02d}:00+00:00"
                   for i in range(len(c))],
            "open": o, "high": h, "low": lo, "close": c, "path": "synth"}
    r = crosscheck(bars)
    f = r["fvg"]
    assert f["reference_gaps"] == f["gs_tracker_gaps"] == \
        f["formation_agree"] > 0
    assert f["reference_only"] == [] and f["gs_only"] == []
    assert f["boundary_mismatches"] == 0
    assert f["mitigation_index_disagree"] == 0
    assert r["fvg_chart"]["chart_gaps_in_reference"] == \
        r["fvg_chart"]["chart_gaps_returned"]
    # Every GS OB setup is a reference OB or explicitly listed.
    ob = r["order_blocks"]
    assert ob["gs_ob_in_reference_same_direction"] + \
        len(ob["gs_ob_not_in_reference_examples"]) >= \
        min(ob["gs_retested_setups"], 8)


def test_no_polars_needed_to_import():
    import goldenswing.smc_reference as ref
    assert ref.UPSTREAM.startswith("pyvsmc")
    assert not hasattr(ref, "add_smc_columns")
