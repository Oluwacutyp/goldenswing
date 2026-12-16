"""Intel2 lane audit: gating/footprints/sound_bars/regime/confluence
degenerate seams must fail closed, never fabricate."""
import types

import numpy as np
import pandas as pd

from goldenswing.features import gating
from goldenswing.features.config import FeatureConfig
from goldenswing.features.footprints import compute as fp_compute
from goldenswing.intelligence.data import sound_bars
from goldenswing.live.atr_regime import (
    apply_in_trade_atr,
    atr_regime,
    remaining_time_stop,
    scaled_time_stop,
)


def _frame(n=3, **over):
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    data = {"open": [100.0] * n, "high": [101.0] * n,
            "low": [99.0] * n, "close": [100.5] * n,
            "volume": [10.0] * n}
    data.update(over)
    return pd.DataFrame(data, index=idx)


# ------------------------------------------------------------- regime
def test_scaled_time_stop_never_above_baseline():
    assert scaled_time_stop(2, 2.0) <= 2
    assert scaled_time_stop(1, 5.0) <= 1
    assert scaled_time_stop(8, 1.67) == 5
    assert scaled_time_stop(True, 2.0) == 0
    assert scaled_time_stop("8", 2.0) == 0
    # Unmeasured ratio gets the shortest stop, never the full
    # baseline as if calm were proven (intel5b).
    assert scaled_time_stop(8, float("inf")) == 3


def test_remaining_time_stop_clamped():
    # intel6b tightened the contract: negative elapsed is
    # corrupt, not zero elapsed handing back the full stop —
    # the stop is treated as already passed (exit now),
    # matching apply_in_trade_atr's elapsed<0 branch.
    assert remaining_time_stop(-5, 8) == 0
    assert remaining_time_stop(0, -3) == 0
    assert remaining_time_stop(3, 8) == 5


def test_atr_regime_corrupt_reads_absent():
    # Corrupt ATR is unmeasured: HIGH with no fabricated
    # current/ratio sentinel (intel5b), never NORMAL/0.0.
    r = atr_regime(-5, 10)
    assert r["current"] is None and r["ratio"] is None
    assert r["regime"] == "HIGH"
    r = atr_regime(True, 1)
    assert r["current"] is None and r["regime"] == "HIGH"
    out = apply_in_trade_atr({"time_stop_h1": 2}, ratio=2.0,
                             current_r=0.0, elapsed_h1=-4,
                             entry_sl=1.0)
    assert out["time_stop_h1"] <= 2
    assert out["time_stop_remaining_h1"] <= 2


# ---------------------------------------------------------- sound_bars
def test_sound_bars_bool_and_str_columns_absent():
    assert len(sound_bars(_frame(open=[True] * 3))) == 0
    assert len(sound_bars(_frame(volume=[True, False, True]))) == 0
    assert len(sound_bars(_frame(volume=["5", "6", "7"]))) == 0
    assert len(sound_bars(_frame())) == 3


def test_sound_bars_duplicate_columns_absent_not_raise():
    idx = pd.date_range("2026-01-01", periods=2, freq="h", tz="UTC")
    df = pd.DataFrame(
        [[1, 9, 2, .5, 1.5, 1], [1, 9, 2, .5, 1.5, 1]],
        columns=["open", "open", "high", "low", "close", "volume"],
        index=idx)
    assert len(sound_bars(df)) == 0


# -------------------------------------------------------------- gating
def test_zones_gate_negative_distance_silent():
    s = types.SimpleNamespace(daily_bias=1, momentum=0.0,
                              body_ratio=0.0, bear_disp_3=0.0,
                              bull_disp_3=0.0)
    z = types.SimpleNamespace(
        nearest_demand=types.SimpleNamespace(freshness="fresh"),
        in_demand=False, demand_dist_atr=-5.0,
        nearest_supply=None, in_supply=False, supply_dist_atr=9.0)
    fs = types.SimpleNamespace(zones=z)
    assert gating.zones_gate(s, fs, 1, "x") == []


def test_patterns_gate_inf_displacement_silent():
    s = types.SimpleNamespace(
        bull_disp_3=float("inf"), bear_disp_3=0.0,
        last_structure_event=None, structure_event_age=None,
        range_high=100.0, range_low=0.0, atr=1.0)
    fs = types.SimpleNamespace(
        patterns=types.SimpleNamespace(active=[types.SimpleNamespace(
            status="broken", extreme=50.0, neckline=40.0,
            direction=1, kind="hs")]),
        aoc=types.SimpleNamespace(major_at=lambda p, t: object()))
    assert gating.patterns_gate(s, fs, 1, "x") == []


def test_footprints_gate_corrupt_read_silent():
    s = types.SimpleNamespace(
        atr=float("nan"), close=float("nan"),
        eq_position=float("nan"),
        nearest_ob=lambda d: None, nearest_fvg=lambda d: None,
        last_sweep=None)
    fs = types.SimpleNamespace(
        footprints=types.SimpleNamespace(
            institutional_dir=-1, retail_chase=0, retail_trap=1),
        volume=types.SimpleNamespace(climax=True))
    assert gating.footprints_gate(s, fs, 1, "x") == []


# ----------------------------------------------------------- footprints
def _fp_states(n):
    return [types.SimpleNamespace(
        atr=1.0, last_sweep=None, sweep_age=None,
        bull_disp_age=None, bear_disp_age=None, bias=1,
        daily_bias=1, body_ratio=0.0, eq_position=0.5,
        momentum=0.0) for _ in range(n)]


def test_footprints_short_vwap_no_raise_no_cta():
    n = 30
    out = fp_compute(_frame(n), _fp_states(n), FeatureConfig(),
                     np.ones(n), np.ones(5) * 99.0)
    assert out[-1].cta_trend == 0


def test_footprints_junk_cta_cfg_no_fabrication():
    n = 30
    cfg = FeatureConfig()
    cfg.fp_cta_lookback = 0
    cfg.fp_cta_min_side = 0
    out = fp_compute(_frame(n), _fp_states(n), cfg,
                     np.ones(n), np.ones(n) * 99.0)
    assert out[-1].cta_trend == 0


# ---------------------------------------------------- confluence stale
def test_confluence_stale_reads_do_not_vote():
    from goldenswing.live.tf_reader import TFReader
    n = 80
    idx = pd.date_range("2026-01-01", periods=n, freq="15min",
                        tz="UTC")
    base = np.linspace(100, 110, n)
    frame = pd.DataFrame(
        {"open": base, "high": base + 1, "low": base - 1,
         "close": base + 0.5, "volume": np.ones(n) * 10},
        index=idx)
    reader = TFReader({"M15": frame})
    reads = reader.read_all(direction=1, level=105.0, stop=100.0)
    assert reads["M15"] is not None
    assert reads["M15"].last_bar_time is not None
    zone = {"top": 106.0, "bottom": 104.0, "tf": "M15",
            "status": "active", "touches": 0}
    fresh_now = idx[-1] + pd.Timedelta(minutes=15)
    fresh = reader.confluence_read(reads, direction=1, zone=zone,
                                   now=fresh_now)
    stale = reader.confluence_read(
        reads, direction=1, zone=zone,
        now=fresh_now + pd.Timedelta(days=3))
    assert "M15" in stale["stale"]
    assert stale["score"] < fresh["score"] or stale["direction"] == 0
    assert not any(p.endswith(":M15") or ":M15@" in p
                   for p in stale["pieces"])
