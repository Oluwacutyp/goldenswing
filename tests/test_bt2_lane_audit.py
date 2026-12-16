"""Backtest integrity audit (bt2 lane).

Defects pinned:
- horizon truncated by data end booked as a timeout outcome;
- family MFE/TP-reach counted the stop-exit bar's favourable
  excursion (sequence unknown — may post-date the stop);
- patient-limit fill booked at POI mid on mere band overlap,
  without price ever reaching the limit;
- godce pivots registered at the pivot bar, swing_len bars
  before confirmation (lookahead), mislabelled;
- partial/ladder exits charged one round-trip cost for two
  exit legs;
- mtf12/real_trader summaries carried no both-halves split.
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.family_measurement import measure_outcome
from goldenswing.backtest.harness import ExitConfig, simulate_signal, simulate_signal_v2
from goldenswing.backtest.real_trader import limit_fill_scan


def _frame(rows, freq="h"):
    idx = pd.date_range("2026-01-05", periods=len(rows), freq=freq,
                        tz="UTC")
    return pd.DataFrame(
        rows, columns=["open", "high", "low", "close", "volume"],
        index=idx)


def _sig(**kw):
    base = {"index": 5, "direction": 1, "invalidation": 95.0,
            "targets": [120.0], "atr": 2.0, "score": 70.0}
    base.update(kw)
    return SimpleNamespace(**base)


def test_truncated_horizon_is_unmeasured_not_timeout():
    df = _frame([(100, 101, 99, 100, 1)] * 10)
    assert simulate_signal(df, _sig(), horizon=72) is None
    assert simulate_signal_v2(
        df, _sig(), ExitConfig(horizon=72)) is None


def test_exit_before_data_end_still_booked_despite_horizon():
    rows = [(100, 101, 99, 100, 1)] * 6 + [(100, 101, 94, 95, 1)] \
        + [(95, 96, 94, 95, 1)] * 3
    o = simulate_signal(_frame(rows), _sig(), horizon=72)
    assert o is not None and o.exit_reason == "stop"


def test_family_stop_bar_favourable_excursion_excluded():
    df = _frame([(100, 101, 99, 100, 1), (100, 130, 94, 95, 1),
                 (95, 96, 94, 95, 1)])
    sig = _sig(index=0, targets=[120.0, 125.0], atr=0.04)
    oc = SimpleNamespace(signal=sig, entry_index=1, exit_index=1,
                         exit_reason="stop", r_net=-1.0)
    m = measure_outcome(df, SimpleNamespace(outcome=oc,
                                            playbook="x"))
    assert m["tp1_reached"] is False
    assert m["tp2_reached"] is False
    assert m["mfe_r"] == pytest.approx(0.0)
    assert m["mae_r"] > 1.0  # adverse excursion still counted


def test_limit_fill_requires_reaching_limit_price():
    # long limit 100 (POI 98-102): bar dips to 100.5 only — band
    # overlap, never reaches limit -> no fill that bar; next bar
    # reaches 99.9 -> fill there.
    opens = np.array([105.0, 102.0, 101.0])
    highs = np.array([106.0, 102.5, 101.5])
    lows = np.array([104.0, 100.5, 99.9])
    valid = np.array([True, True, True])
    filled, gap = limit_fill_scan(
        opens, highs, lows, valid, start=1, last=2, direction=1,
        limit=100.0, poi_top=102.0, poi_bottom=98.0)
    assert (filled, gap) == (2, False)
    # short mirror
    filled, gap = limit_fill_scan(
        opens, highs, lows, valid, start=1, last=2, direction=-1,
        limit=101.0, poi_top=102.0, poi_bottom=98.0)
    assert filled == 1  # high 102.5 reaches 101
    # gap through far edge: no assumed fill
    opens2 = np.array([105.0, 97.0])
    filled, gap = limit_fill_scan(
        opens2, highs[:2], lows[:2], valid[:2], start=1, last=1,
        direction=1, limit=100.0, poi_top=102.0, poi_bottom=98.0)
    assert (filled, gap) == (None, True)
    # corrupt bar cannot fill
    filled, gap = limit_fill_scan(
        opens, highs, lows, np.array([True, False, True]),
        start=1, last=1, direction=1, limit=100.0,
        poi_top=102.0, poi_bottom=98.0)
    assert filled is None and gap is False


def test_godce_hs_pivot_not_known_before_confirmation():
    from goldenswing.godce.stateful import _hs_detect
    # LS pivot high 105 at bar 5, HEAD 115 at bar 15, swing_len 3:
    # head confirmed at bar 18, so state must stay 0 through 17.
    n = 40
    h = np.full(n, 100.0)
    l = np.full(n, 99.0)
    c = np.full(n, 100.0)
    h[5] = 105.0
    h[15] = 115.0
    out = _hs_detect(h, l, c, swing_len=3, hs_atr_tol=1.0,
                     atr=np.full(n, 2.0), top=True)
    assert (out["state"][:18] == 0).all()
    assert out["state"][18] == 1


def test_partial_exit_charges_extra_exit_leg_cost():
    # partial banks at 105, rest times out at 100; risk 5.
    rows = [(100, 101, 99, 100, 1)] * 6 \
        + [(100, 106, 99, 105, 1)] \
        + [(100, 101, 99, 100, 1)] * 80
    df = _frame(rows)
    sig = _sig(targets=[106.0])
    o = simulate_signal_v2(df, sig, ExitConfig(horizon=72))
    assert o is not None and o.partial_taken
    # buffered stop 94.5, risk 5.5: banked 0.5*6/5.5 + rest 0
    # - cost 0.45/5.5*(1+0.5*0.5)
    assert o.r_net == pytest.approx(
        0.5 * 6 / 5.5 - 0.45 * 1.25 / 5.5)


def test_mtf12_summary_has_both_halves():
    from goldenswing.backtest.mtf12 import run_mtf12_backtest
    from goldenswing.live.multitf import TimeframeConfig
    idx = pd.date_range("2026-01-05", periods=200, freq="15min",
                        tz="UTC")
    flat = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0},
        index=idx)
    from goldenswing.backtest.mtf12 import build_tf_frames
    preset = TimeframeConfig("H4", "H1", "M15", swing_n=3)
    # True spacing: H1/H4 derived from the M15 frame, not the
    # same 15-minute bars relabelled.
    frames = build_tf_frames({"M15": flat}, preset)
    res = run_mtf12_backtest(frames, preset)
    assert set(res["by_half"]) == {"first", "second"}
    assert res["by_half"]["first"]["total_trades"] == 0
