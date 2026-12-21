"""Backtest-core lane audit: degenerate inputs, lookahead, gap fills.

Probe-confirmed on base bb741e8: negative signal index wrapped to the
last bar, inf high minted a target fill, NaN bar booked NaN R, entry
gapping past every pool was re-armed with a fresh 2R target, NaN
threshold/score admitted every trade to the book, real_trader queried
full-day Asia pools intraday, native HTF bars containing the trigger
bar were sliced into bias/zone windows, corrupt bars became PDH/HTF
highs, direction 0 read as short in stop_out/sweep.
"""
import math
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.ablation import ConfigResult, verdict_for
from goldenswing.backtest.data import _clean_ohlcv, load_peer_h1
from goldenswing.backtest.exness12 import (
    _summarize_dollar,
    leverage_label,
    margin_required,
    parse_leverage,
    stop_out_price,
)
from goldenswing.backtest.family_measurement import measure_outcome, summarize_family
from goldenswing.backtest.harness import (
    ExitConfig,
    Outcome,
    book_metrics,
    build_book,
    run_backtest,
    simulate_signal,
    simulate_signal_v2,
    slice_stats,
)
from goldenswing.backtest.mtf12 import (
    _closed_pos,
    _summarize,
    build_tf_frames,
    infer_tf,
    regime_of,
    resample_bars,
    session_of,
)
from goldenswing.backtest.mtf_hierarchy import _closed_slice, _latest_qm_touch
from goldenswing.backtest.real_trader import (
    causal_asia_arrays,
    daily_pools,
    detect_sweep,
    find_fvgs,
    killzone_of,
)
from goldenswing.backtest.validation import ValResult, pick_winner
from goldenswing.golden.detector import GoldenSignal
from goldenswing.live.multitf import TimeframeConfig


def df(rows, idx=None):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                        index=idx)


def sig(**kw):
    base = {"index": 0, "timestamp": None, "direction": 1, "score": 70.0,
            "kind": "continuation", "invalidation": 90.0,
            "targets": [120.0], "atr": 5.0, "entry_ref": 100.0}
    base.update(kw)
    return GoldenSignal(**base)


CLEAN = df([(100, 101, 99, 100), (100, 105, 95, 102),
            (102, 121, 101, 120), (120, 121, 119, 120)])
# CLEAN_LONG: same head, enough bars for the full 72-bar horizon
# (bt2: a horizon truncated by data end is unmeasured, never a
# booked timeout — v2 on 4-bar CLEAN now returns None).
CLEAN_LONG = df([(100, 101, 99, 100), (100, 105, 95, 102),
                 (102, 121, 101, 120)] + [(120, 121, 119, 120)] * 80)


def test_clean_parity_and_gap_fills():
    o = simulate_signal(CLEAN, sig())
    assert (o.exit_reason, o.r_net, o.exit_index) == ("target", 1.955, 2)
    assert simulate_signal_v2(CLEAN, sig()) is None  # truncated
    o2 = simulate_signal_v2(CLEAN_LONG, sig())
    assert o2.exit_reason == "timeout" and o2.partial_taken
    # bt2: partial exit leg charges half round-trip on banked frac
    assert o2.r_net == pytest.approx(1.7278, abs=1e-4)
    gap_stop = df([(100, 101, 99, 100), (100, 105, 95, 102),
                   (80, 85, 75, 82), (82, 83, 81, 82)])
    assert simulate_signal(gap_stop, sig()).r_net == pytest.approx(-2.045)
    gap_tgt = df([(100, 101, 99, 100), (100, 105, 95, 102),
                  (130, 135, 125, 132), (132, 133, 131, 132)])
    assert simulate_signal(gap_tgt, sig()).r_net == pytest.approx(2.955)


def test_entry_gapped_past_every_pool_is_spent():
    # Entry open already beyond the only pool: no fresh 2R target.
    gap_entry = df([(100, 101, 99, 100), (130, 135, 125, 132),
                    (132, 133, 131, 132)])
    assert simulate_signal(gap_entry, sig()) is None
    # No pools at all still gets the declared 2R floor target.
    assert simulate_signal(CLEAN, sig(targets=[])) is not None


def test_signal_degenerates_refused():
    for ix in (-1, -3, True, 0.0, 1.5, "0", None, float("nan"), 3, 99):
        assert simulate_signal(CLEAN, sig(index=ix)) is None, ix
        assert simulate_signal_v2(CLEAN, sig(index=ix)) is None, ix
    for d in (0, 2, -5, True, 1.0, "1", None, float("nan")):
        assert simulate_signal(CLEAN, sig(direction=d)) is None, d
    for h in (0, -1, -72, 1.5, float("nan"), float("inf"), "72", True):
        assert simulate_signal(CLEAN, sig(), horizon=h) is None, h
    for c in (-1, float("nan"), float("inf"), "x", True, None):
        assert simulate_signal(CLEAN, sig(), cost=c) is None, c
    for inv in (0.0, -10.0, float("inf"), "90", None, True):
        assert simulate_signal(CLEAN, sig(invalidation=inv)) is None, inv
    # junk targets/atr refuse, never silently dropped (geo4)
    assert simulate_signal(CLEAN, sig(targets=["120", None])) is None
    assert simulate_signal(CLEAN, sig(targets=None)) is not None
    assert simulate_signal_v2(CLEAN_LONG, sig(atr="5")) is None
    assert simulate_signal(None, sig()) is None
    assert simulate_signal(CLEAN.drop(columns=["low"]), sig()) is None


def test_corrupt_bar_in_walk_voids_outcome():
    inf_h = df([(100, 101, 99, 100), (100, 105, 95, 102),
                (102, float("inf"), 101, 120), (120, 121, 119, 120)])
    assert simulate_signal(inf_h, sig()) is None
    assert simulate_signal_v2(inf_h, sig()) is None
    assert simulate_signal_v2(
        inf_h, sig(), ExitConfig(nina_ladder=True)) is None
    nan_b = df([(100, 101, 99, 100), (100, 105, 95, 102),
                (102, float("nan"), float("nan"), float("nan")),
                (102, 103, 101, 102)])
    assert simulate_signal(nan_b, sig(), horizon=3) is None
    inv_b = df([(100, 101, 99, 100), (100, 105, 95, 102),
                (102, 80, 130, 102), (102, 103, 101, 102)])
    assert simulate_signal(inv_b, sig()) is None
    # exit determined BEFORE the corrupt bar still books
    early = df([(100, 101, 99, 100), (100, 121, 95, 120),
                (102, float("inf"), 101, 120)])
    o = simulate_signal(early, sig())
    assert o is not None and o.exit_reason == "target"


def test_exit_config_sanitized_and_mutation_refused():
    ex = ExitConfig(horizon=-5, cost=-1, stop_buffer_atr=-1.0,
                    partial_frac=2.0, partial_min_r=-1.0,
                    trail_trigger_r=float("nan"), trail_dist_r=-1.0,
                    nina_ladder="false")
    assert ex.horizon == 72 and ex.cost == 0.45
    assert ex.stop_buffer_atr == 0.0 and ex.partial_frac == 1.0
    assert ex.partial_min_r == 0.0 and ex.trail_trigger_r == 1.5
    assert ex.trail_dist_r == 1.0 and ex.nina_ladder is False
    assert simulate_signal_v2(CLEAN_LONG, sig(), ex) is not None
    ex2 = ExitConfig()
    ex2.partial_frac = 5.0  # mutated after construction
    assert simulate_signal_v2(CLEAN, sig(), ex2) is None
    ex3 = ExitConfig()
    ex3.cost = float("nan")
    assert simulate_signal_v2(CLEAN, sig(), ex3) is None
    assert simulate_signal_v2(CLEAN, sig(), exits="junk") is None


def _oc(score=70.0, r=1.0, idx=0, exit_idx=5, hold=5,
        reason="target"):
    return Outcome(signal=sig(index=idx, score=score), entry_index=idx + 1,
                   exit_index=exit_idx, exit_reason=reason, r_net=r,
                   hold_bars=hold)


def test_book_and_metrics_degenerates():
    assert build_book([_oc(10.0)], float("nan")) == []
    assert build_book([_oc(float("nan"))], 60.0) == []
    assert build_book([_oc()], "60") == []
    assert len(build_book([_oc(idx=10, exit_idx=3),
                           _oc(idx=4, exit_idx=9)], 60.0)) == 1
    m = book_metrics([_oc(r=-150.0, reason="stop"),
                      _oc(r=1.0, idx=9)], 1.0)
    assert m["return_pct"] == -100.0 and m["max_dd_pct"] == 100.0
    assert book_metrics([NS(r_net="x", hold_bars=1)], 1.0)["trades"] == 0
    assert book_metrics([_oc()], "2")["sharpe"] == 0.0
    assert slice_stats([_oc(r=float("inf"))])["n"] == 0
    assert slice_stats([_oc(r=2.0)])["pf"] == float("inf")


def test_run_backtest_frame_refusals():
    idx = pd.date_range("2026-01-01", periods=4, freq="1h", tz="UTC")
    flat = df([(100, 101, 99, 100)] * 4, idx=idx)
    with pytest.raises(ValueError):
        run_backtest(flat.iloc[0:0])
    with pytest.raises(ValueError):
        run_backtest(flat.reset_index(drop=True))
    with pytest.raises(ValueError):
        run_backtest(flat.iloc[::-1])
    with pytest.raises(ValueError):
        run_backtest(flat, primary_threshold=float("nan"))


def test_loader_seam():
    idx = pd.date_range("2026-01-01", periods=4, freq="1h", tz="UTC")
    raw = pd.DataFrame(
        {"open": [100.0, 100.0, -5.0, 102.0],
         "high": [101.0, float("inf"), 101.0, 103.0],
         "low": [99.0, 99.0, 99.0, 101.0],
         "close": [100.0, 100.0, 100.0, 102.0],
         "volume": [1.0, 1.0, 1.0, -3.0]},
        index=[idx[1], idx[0], idx[2], idx[3]])
    clean = _clean_ohlcv(raw)
    assert len(clean) == 2 and clean.index.is_monotonic_increasing
    assert math.isnan(clean["volume"].iloc[-1])
    with pytest.raises(ValueError):
        _clean_ohlcv(raw.drop(columns=["low"]))
    assert load_peer_h1("nope") is None


def test_family_measurement_degenerates():
    # True R: fill 100, buffered risk 11.25, target 120 ->
    # 20/11.25 gross - 0.45/11.25 cost = 1.738R (MFE 21/11.25).
    oc = Outcome(signal=sig(), entry_index=1, exit_index=2,
                 exit_reason="target", r_net=1.738, hold_bars=2)
    cand = NS(outcome=oc, playbook="p")
    clean = df([(100., 101., 99., 100.), (100., 105., 95., 102.),
                (102., 121., 101., 120.)])
    m = measure_outcome(clean, cand)
    assert m is not None and m["tp1_reached"] is True
    bad = clean.copy()
    bad.iloc[2, bad.columns.get_loc("high")] = np.inf
    assert measure_outcome(bad, cand) is None
    oc_nan = Outcome(signal=sig(), entry_index=1, exit_index=2,
                     exit_reason="t", r_net=float("nan"), hold_bars=2)
    assert measure_outcome(clean, NS(outcome=oc_nan, playbook="p")) is None
    s = summarize_family([
        {"mfe_r": float("nan"), "mae_r": 1, "tp1_reached": True,
         "tp2_reached": False, "realized_r": 1, "potential_r": 2},
        {"playbook": "p", "signal_index": 1, "entry_index": 2,
         "exit_index": 3, "exit_reason": "target", "risk": 1.25,
         "mfe_r": 2.0, "mae_r": 0.5, "tp1_reached": True,
         "tp2_reached": False, "realized_r": 1.0, "potential_r": 2.0},
        "junk"])
    assert s["n"] == 1 and s["mean_mfe_r"] == 2.0


def test_verdict_and_winner_unmeasured():
    win = ("2026-01-01 00:00:00+00:00",
           "2026-01-13 11:00:00+00:00", 300, "a" * 64)

    def vr(ret, dd):
        return ValResult(name="x", n_signals=199,
                         book60={"return_pct": ret, "max_dd_pct": dd,
                                 "trades": 199},
                         book50={}, shadow60={}, window=win)
    assert pick_winner(vr(float("nan"), 5), vr(10, 5)).book60[
        "return_pct"] == 10
    assert pick_winner(vr(20.0, 12.0), vr(25.0, 15.0)).book60[
        "return_pct"] == 25.0

    def cr(ret, avg):
        return ConfigResult(
            name="x", n_signals=199,
            book60={"return_pct": ret, "trades": 199}, book50={},
            shadow={}, shadow60={"avg_r": avg, "n": 199},
            window=win)
    assert verdict_for(cr(0, 0), cr(float("nan"), 0)) == "UNMEASURED"
    assert verdict_for(cr(0, 0), cr(float("inf"), 0)) == "UNMEASURED"
    assert verdict_for(cr(0, 0), cr(5, 0)) == "ADDS"


def test_exness_helpers():
    assert margin_required(4000.0) == pytest.approx(2.0)
    assert margin_required(4000.0, leverage=float("inf")) == 0.0
    for args in [(0, 100, 2000), (-4000, 100, 2000), (4000, -100, 2000),
                 (4000, 100, True)]:
        with pytest.raises(ValueError):
            margin_required(*args)
    assert stop_out_price(4000.0, 1, 12.0) == pytest.approx(3988.2)
    for d in (0, 2, True):
        with pytest.raises(ValueError):
            stop_out_price(4000.0, d, 12.0)
    assert parse_leverage("1:2000") == 2000.0
    for v in (0, -5, float("nan"), "1:0", True):
        with pytest.raises(ValueError):
            parse_leverage(v)
    assert leverage_label(float("nan")) == "1:unknown"
    assert _summarize_dollar([{"pnl_net": float("nan"),
                               "exit_reason": "target"}])[
        "total_trades"] == 0


def test_session_regime_labels():
    assert session_of(None) == "unknown"
    assert session_of(pd.NaT) == "unknown"
    assert regime_of(2) == "unknown" and regime_of(0) == "range"
    assert killzone_of(None) == "unknown"


def test_resample_corrupt_and_clock():
    m15 = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
         "volume": 1.0},
        index=pd.date_range("2026-01-05", periods=16, freq="15min",
                            tz="UTC"))
    bad = m15.copy()
    bad.iloc[1, bad.columns.get_loc("high")] = np.inf
    out = resample_bars(bad, "H1")
    assert out["high"].max() == 101.0 and out.attrs["stamp"] == "close"
    assert len(resample_bars(m15.iloc[::-1], "H1")) == 4
    with pytest.raises(ValueError):
        resample_bars(m15, "M5")  # finer than input spacing
    with pytest.raises(ValueError):
        infer_tf(m15.iloc[:1])


def test_closed_pos_stamp_conventions():
    # Native open-stamped H4 bars: at decision 05:00 (H1 bar 04:00
    # close) only the 00:00 H4 bar has closed; the 04:00 bar
    # containing the trigger bar must NOT be sliced in.
    h4 = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
        index=pd.date_range("2026-01-05", periods=4, freq="4h", tz="UTC"))
    decision = pd.Timestamp("2026-01-05 05:00", tz="UTC")
    assert _closed_pos(h4, decision) == 1
    # Close-stamped twin (resampled): stamp IS the close.
    h4c = h4.copy()
    h4c.index = h4.index + pd.Timedelta(hours=4)
    h4c.attrs["stamp"] = "close"
    assert _closed_pos(h4c, decision) == 1
    assert _closed_pos(h4c, pd.Timestamp("2026-01-05 08:00", tz="UTC")) == 2
    # build_tf_frames marks supplied open / resampled close
    h1 = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
         "volume": 1.0},
        index=pd.date_range("2026-01-05", periods=96, freq="1h", tz="UTC"))
    frames = build_tf_frames({"H1": h1},
                             TimeframeConfig("D1", "H4", "H1", swing_n=3))
    assert frames["H1"].attrs["stamp"] == "open"
    assert frames["H4"].attrs["stamp"] == "close"


def test_causal_asia_and_pools():
    idx = pd.date_range("2026-01-05", periods=48, freq="1h", tz="UTC")
    frame = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
        index=idx)
    frame.iloc[5, frame.columns.get_loc("high")] = 200.0  # 05:00 bar
    highs, _lows = causal_asia_arrays(frame)
    # At 02:00 the 05:00 Asia extreme is future: invisible.
    assert highs[2] == 101.0 and highs[5] == 200.0
    assert highs[10] == 200.0  # after Asia, today's range stands
    pools = daily_pools(frame)
    assert pools[idx[0].date()]["asia_high"] == 200.0  # full-day fact
    bad = frame.copy()
    bad.iloc[0, bad.columns.get_loc("high")] = np.inf
    assert daily_pools(bad)[idx[24].date()]["pdh"] == 200.0
    assert causal_asia_arrays(frame.iloc[::-1])[0] == [None] * 48
    assert daily_pools(frame.reset_index(drop=True)) == {}


def test_detect_and_fvg_degenerates():
    bars = df([(100, 101, 99.5, 100)] * 19 + [(100, 101, 98.0, 100.5)])
    assert detect_sweep(bars, [99.0], direction=1, atr=1.0) is not None
    assert detect_sweep(bars, [99.0], direction=0, atr=1.0) is None
    assert detect_sweep(bars, [float("nan")], direction=1, atr=1.0) is None
    assert detect_sweep(bars, [99.0], direction=1, atr=float("nan")) is None
    fvg = df([(100, 101, 99, 100), (100, 101, 99, 100),
              (102, 103, 102, 102.5)])
    assert len(find_fvgs(fvg)) == 1
    assert find_fvgs(fvg.drop(columns=["low"])) == []


def test_summarize_and_hierarchy_helpers():
    assert _summarize([{"r_net": float("nan")}], 10.0)["total_trades"] == 0
    assert _summarize([{"r_net": 1.0}], -5.0)["dollar_pnl"] == 0.0
    h1 = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
        index=pd.date_range("2026-01-05", periods=12, freq="1h", tz="UTC"))
    out = _closed_slice(h1, "H1",
                        pd.Timestamp("2026-01-05 05:30", tz="UTC"))
    assert out.index[-1] == pd.Timestamp("2026-01-05 04:00", tz="UTC")
    with pytest.raises(ValueError):
        _closed_slice(h1, "X9", pd.Timestamp("2026-01-05", tz="UTC"))
    with pytest.raises(ValueError):
        _closed_slice(h1, "H1", pd.Timestamp("2026-01-05", tz="UTC"),
                      stamp="sideways")
    touches = [{"touch_ts": pd.Timestamp("2026-01-05 10:00", tz="UTC"),
                "direction": 1},
               {"touch_ts": pd.Timestamp("2026-01-05 08:00", tz="UTC"),
                "direction": -1},
               {"touch_ts": "junk", "direction": 1}]
    latest = _latest_qm_touch(
        touches, pd.Timestamp("2026-01-05 09:00", tz="UTC"))
    assert latest["direction"] == -1  # future touch invisible, unsorted ok
