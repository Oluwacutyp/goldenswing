"""bt5 slice A audit: harness / real_trader / episode_replay.

Defects probed on base 93adc1f: complex OHLC simulated (imaginary
part discarded), signal timestamp ignored against the frame clock
(future stamp + 6-week gap traded as adjacent bars), friction
cost >> risk booked -46R, partial_frac=1.0 kept the position
occupying the book to the horizon, forged outcome geometry
(entry==signal, equal-copy duplicates, invented hold) counted,
metrics overflowed (1e308 R, epsilon years -> Sharpe 3e6),
run_backtest2 silently ran junk exits, limit_fill_scan filled
through corrupt/inconsistent bars, daily_pools carried a stale
PDH across missing/corrupt days, real_trader traded on stale /
mislabelled-spacing HTF frames, episode _ts parsed "now",
forecast availability preceded its bar with junk generated_at
and out-of-range ranks, handoff accepted eval before the last
bar closed, non-dict episode legs crashed, signal chains matched
greedily and summed sign-forged R, and a verdict read ACCOUNTED
with unaccounted chains.
"""
import copy
import math
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.episode_replay import (
    Tape,
    _ts,
    _verdicts,
    forecast_records,
    handoff_leg,
    hot_scalp_leg,
    load_episode,
    signal_chain_leg,
)
from goldenswing.backtest.harness import (
    ExitConfig,
    Outcome,
    book_metrics,
    build_book,
    run_backtest2,
    simulate_signal,
    simulate_signal_v2,
    slice_stats,
)
from goldenswing.backtest.real_trader import (
    daily_pools,
    limit_fill_scan,
    run_real_trader_backtest,
)
from goldenswing.golden.detector import GoldenSignal
from goldenswing.live.multitf import TimeframeConfig

COLS = ["open", "high", "low", "close"]
ROWS = [(100, 101, 99, 100), (100, 105, 95, 102),
        (102, 121, 101, 120), (120, 121, 119, 120)]


def df(rows=ROWS, idx=None):
    return pd.DataFrame(rows, columns=COLS, index=idx, dtype=float)


def sig(**kw):
    base = {"index": 0, "timestamp": None, "direction": 1,
            "score": 70.0, "kind": "continuation",
            "invalidation": 90.0, "targets": [120.0], "atr": 5.0,
            "entry_ref": 100.0}
    base.update(kw)
    return GoldenSignal(**base)


def oc(r=1.0, idx=0, entry=1, exit_idx=2, hold=2, score=70.0):
    return Outcome(signal=sig(index=idx, score=score),
                   entry_index=entry, exit_index=exit_idx,
                   exit_reason="target", r_net=r, hold_bars=hold)


# ---------------------------------------------------------------- harness

def test_complex_ohlc_refused():
    cdf = df().astype(complex)
    cdf.iloc[:, :] = cdf.values + 999j
    assert simulate_signal(cdf, sig()) is None
    long_cdf = df(ROWS + [(120, 121, 119, 120)] * 80).astype(complex)
    assert simulate_signal_v2(long_cdf, sig()) is None
    assert simulate_signal(df(), sig()).r_net == pytest.approx(1.955)


def test_signal_timestamp_must_match_clock():
    idx = pd.date_range("2026-01-01", periods=4, freq="1h", tz="UTC")
    frame = df(idx=idx)
    assert simulate_signal(frame, sig(timestamp=idx[0])) is not None
    assert simulate_signal(frame, sig()) is not None  # no stamp claim
    future = pd.Timestamp("2030-01-01", tz="UTC")
    assert simulate_signal(frame, sig(timestamp=future)) is None
    assert simulate_signal(frame, sig(timestamp=idx[1])) is None
    assert simulate_signal(frame, sig(timestamp="junk")) is None
    assert simulate_signal(frame, sig(timestamp=float("nan"))) is None
    # naive stamp read as UTC (repo convention)
    assert simulate_signal(
        frame, sig(timestamp=pd.Timestamp("2026-01-01"))) is not None


def test_clock_gap_in_walk_refused():
    # signal bar Jan 1, entry bar Feb 15: not the next bar
    idx = pd.to_datetime(
        ["2026-01-01", "2026-02-15", "2026-02-16", "2026-02-17"],
        utc=True)
    assert simulate_signal(df(idx=idx), sig()) is None
    # gap inside the walk (after entry) also voids the outcome
    idx2 = pd.to_datetime(
        ["2026-01-01T00:00", "2026-01-01T01:00", "2026-03-01T00:00",
         "2026-03-01T01:00"], utc=True)
    rows = [(100, 101, 99, 100), (100, 105, 95, 102),
            (102, 121, 101, 120), (120, 121, 119, 120)]
    assert simulate_signal(df(rows, idx2), sig()) is None
    # ordinary weekend gap (Fri -> Mon, 3 days on H1) still trades
    idx3 = pd.to_datetime(
        ["2026-01-02T22:00", "2026-01-05T00:00", "2026-01-05T01:00",
         "2026-01-05T02:00"], utc=True)
    assert simulate_signal(df(rows, idx3), sig()) is not None


def test_friction_cost_bounded_by_risk():
    rows = [(100, 100.1, 99.9, 100), (100, 100.1, 99.99, 100),
            (100, 101, 99.99, 100.5)] + [(100.5, 101, 100, 100.5)] * 80
    # risk 0.01 vs cost 0.45: friction is 45x the risk — refused
    assert simulate_signal(
        df(rows), sig(invalidation=99.99, targets=[100.02]),
        horizon=3) is None
    assert simulate_signal_v2(
        df(rows), sig(invalidation=99.99, targets=[100.02], atr=0.0),
        ExitConfig(stop_buffer_atr=0.0)) is None
    # cost exactly at the risk bound still trades; above refuses
    assert simulate_signal(df(), sig(), cost=10.0) is not None
    assert simulate_signal(df(), sig(), cost=10.01) is None


def test_partial_frac_one_closes_at_partial():
    rows = [(100, 101, 99, 100), (100, 105, 95, 102),
            (102, 121, 101, 120)] + [(120, 121, 119, 120)] * 80
    ex = ExitConfig(partial_frac=1.0, stop_buffer_atr=0.0,
                    trail_trigger_r=99.0)
    o = simulate_signal_v2(df(rows), sig(), ex)
    assert o is not None and o.partial_taken
    assert o.exit_index == 2 and o.exit_reason == "partial"
    assert o.hold_bars == 2
    later = oc(idx=10, entry=11, exit_idx=12)
    assert len(build_book([o, later], 60.0)) == 2
    # fractional partial still rides to the horizon
    ex2 = ExitConfig(partial_frac=0.5, stop_buffer_atr=0.0,
                     trail_trigger_r=99.0)
    o2 = simulate_signal_v2(df(rows), sig(), ex2)
    assert o2.exit_index == 72 and o2.exit_reason == "timeout"


def test_forged_geometry_refused():
    # entry on the signal bar is lookahead geometry, never a trade
    forged = oc(idx=5, entry=5, exit_idx=5, hold=0)
    assert book_metrics([forged], 1.0)["trades"] == 0
    assert build_book([forged, copy.deepcopy(forged)], 60.0) == []
    assert slice_stats([forged])["n"] == 0
    # exit on the entry bar is honest (same-bar stop)
    assert book_metrics([oc(entry=1, exit_idx=1, hold=1)], 1.0)["trades"] == 1


def test_equal_copy_dedupe_and_hold_derived():
    o = oc()
    dup = copy.deepcopy(o)
    assert book_metrics([o, dup], 1.0)["trades"] == 1
    assert slice_stats([o, dup])["n"] == 1
    assert len(build_book([o, dup], 60.0)) == 1
    # Same signal/entry with different R is one sample whose
    # copies conflict: unmeasured, never two trades (bt10b
    # supersedes the bt5a reading).
    assert book_metrics([o, oc(r=2.0)], 1.0)["trades"] == 0
    # hold is derived from geometry, never the forged field
    assert book_metrics([oc(hold=99999)], 1.0)["avg_hold"] == 2.0
    # bare R rows keep a bounded declared hold
    bare = NS(r_net=1.0, hold_bars=5)
    assert book_metrics([bare], 1.0)["avg_hold"] == 5.0
    assert book_metrics([NS(r_net=1.0, hold_bars=1e12)],
                        1.0)["avg_hold"] == 0.0


def test_metrics_bounded_and_pf_honest():
    m = book_metrics([oc(r=1e308), oc(r=1.0, idx=3, entry=4,
                                      exit_idx=5)], 1.0)
    assert m["trades"] == 1  # absurd R is corrupt, not compounded
    assert all(math.isfinite(v) for k, v in m.items() if k != "pf")
    # all-win PF is honestly inf, not a capped fabrication
    assert book_metrics([oc(r=1.0), oc(r=2.0, idx=3, entry=4,
                                       exit_idx=5)], 1.0)["pf"] == math.inf
    assert slice_stats([oc(r=1.0)])["pf"] == math.inf
    # epsilon / absurd years cannot mint Sharpe
    pair = [oc(r=1.0), oc(r=2.0, idx=3, entry=4, exit_idx=5)]
    assert book_metrics(pair, 1e-12)["sharpe"] == 0.0
    assert book_metrics(pair, 1e12)["sharpe"] == 0.0
    assert book_metrics(pair, 1.0)["sharpe"] > 0
    # drawdown follows trade chronology, not list order
    outs = [oc(r=30.0, idx=0, entry=1, exit_idx=2),
            oc(r=-20.0, idx=3, entry=4, exit_idx=5),
            oc(r=10.0, idx=6, entry=7, exit_idx=8),
            oc(r=-5.0, idx=9, entry=10, exit_idx=11)]
    assert book_metrics(outs, 1.0)["max_dd_pct"] == \
        book_metrics(outs[::-1], 1.0)["max_dd_pct"]


def test_run_backtest2_junk_exits_raise():
    idx = pd.date_range("2026-01-01", periods=200, freq="1h", tz="UTC")
    flat = pd.DataFrame({"open": 100.0, "high": 100.5, "low": 99.5,
                         "close": 100.0}, index=idx)
    for junk in ("junk", 123, 1.5, True):
        with pytest.raises(ValueError):
            run_backtest2(flat, exits=junk)
    bad = ExitConfig()
    bad.partial_frac = 2.0  # mutated past construction sanitize
    with pytest.raises(ValueError):
        run_backtest2(flat, exits=bad)
    assert run_backtest2(flat).n_signals == 0
    assert run_backtest2(flat, exits=ExitConfig()).n_signals == 0


# ------------------------------------------------------------ real_trader

def test_limit_fill_scan_mask_and_price_geometry():
    kw = {"start": 0, "last": 0, "direction": 1, "limit": 99.5,
          "poi_top": 100.0, "poi_bottom": 99.0}
    # valid mask lies: -inf low / inf high / NaN open / high<low
    assert limit_fill_scan([100.0], [101.0], [-np.inf], [True],
                           **kw) == (None, True)
    assert limit_fill_scan([100.0], [np.inf], [99.0], [True],
                           **{**kw, "direction": -1, "limit": 100.5,
                              "poi_top": 101.0,
                              "poi_bottom": 100.0}) == (None, True)
    assert limit_fill_scan([np.nan], [101.0], [0.001], [True],
                           **kw) == (None, True)
    assert limit_fill_scan([100.0], [90.0], [99.0], [True],
                           **kw) == (None, True)
    # complex arrays are not prices
    assert limit_fill_scan([100 + 1j], [101 + 0j], [99.4 + 0j],
                           [True], **kw) == (None, True)
    # clean fill / honest no-fill still work
    assert limit_fill_scan([100.0], [101.0], [99.4], [True],
                           **kw) == (0, False)
    assert limit_fill_scan([100.0], [101.0], [99.9], [True],
                           **kw) == (None, False)
    # corrupt bar masked invalid is skipped, later bar can fill
    assert limit_fill_scan([100.0, 100.0], [101.0, 101.0],
                           [-np.inf, 99.4], [False, True],
                           **{**kw, "last": 1}) == (1, False)


def test_daily_pools_stale_pdh_absent():
    idx = pd.date_range("2026-01-05 12:00", periods=3, freq="1h",
                        tz="UTC")
    idx = idx.append(pd.date_range("2026-01-08", periods=2,
                                   freq="1h", tz="UTC"))
    frame = pd.DataFrame(
        {"open": 100.0, "high": [150.0, 101, 101, 101, 101],
         "low": 99.0, "close": 100.0}, index=idx)
    pools = daily_pools(frame)
    # Jan 7 never traded: Jan 8 has no previous day, not Jan 5's PDH
    assert pools[pd.Timestamp("2026-01-08").date()]["pdh"] is None
    # corrupt previous day: PDH absent, not the day before's
    idx2 = pd.date_range("2026-01-05", periods=72, freq="1h", tz="UTC")
    f2 = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                       "close": 100.0}, index=idx2)
    f2.iloc[0, 1] = 150.0
    f2.iloc[24:48] = np.nan
    pools2 = daily_pools(f2)
    assert pools2[pd.Timestamp("2026-01-06").date()]["pdh"] == 150.0
    assert pools2[pd.Timestamp("2026-01-07").date()]["pdh"] is None
    # partial previous day still pools (its bars are the day's bars)
    idx3 = pd.date_range("2026-01-05 20:00", periods=8, freq="1h",
                         tz="UTC")
    f3 = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                       "close": 100.0}, index=idx3)
    f3.iloc[0, 1] = 150.0
    assert daily_pools(f3)[pd.Timestamp("2026-01-06").date()]["pdh"] \
        == 150.0


def _rt_frames(htf_index=None, htf_freq="1h"):
    rng = np.random.default_rng(7)
    closes = 2000.0 + np.cumsum(rng.normal(0, 2.0, 600))
    idx = pd.date_range("2026-01-05", periods=600, freq="5min",
                        tz="UTC")
    base = pd.DataFrame(
        {"open": closes, "high": closes + 1.0, "low": closes - 1.0,
         "close": closes}, index=idx)
    htf_idx = htf_index if htf_index is not None else \
        pd.date_range("2026-01-05", periods=600, freq=htf_freq,
                      tz="UTC")
    htf = pd.DataFrame(
        {"open": 2000.0, "high": 2001.0, "low": 1999.0,
         "close": 2000.0}, index=htf_idx[:600])
    return base, htf


def test_real_trader_htf_freshness_and_spacing():
    preset = TimeframeConfig("H1", "M15", "M5", swing_n=3)
    base, _ = _rt_frames()
    # same 5min frame labelled H1/M15/M5: spacing lie named in
    # the result, never silently read as true H1/M15 structure
    res_same = run_real_trader_backtest(
        {"H1": base.copy(), "M15": base.copy(), "M5": base.copy()},
        preset)
    assert len(res_same["htf_spacing_warnings"]) == 2
    # stale HTF (a year before the trigger): refused, not traded
    stale_idx = base.index - pd.Timedelta(days=365)
    _b, stale = _rt_frames(htf_index=stale_idx, htf_freq="1h")
    m15_idx = pd.date_range(stale_idx[0], periods=600, freq="15min",
                            tz="UTC")
    m15 = stale.copy()
    m15.index = m15_idx
    with pytest.raises(ValueError):
        run_real_trader_backtest(
            {"H1": stale, "M15": m15, "M5": base.copy()}, preset)
    # future HTF refused too
    future_idx = base.index + pd.Timedelta(days=365)
    _b, future = _rt_frames(htf_index=future_idx)
    m15f = future.copy()
    m15f.index = pd.date_range(future_idx[0], periods=600,
                               freq="15min", tz="UTC")
    with pytest.raises(ValueError):
        run_real_trader_backtest(
            {"H1": future, "M15": m15f, "M5": base.copy()}, preset)
    # honest spacing + overlapping clocks run
    h1_idx = pd.date_range("2026-01-04", periods=100, freq="1h",
                           tz="UTC")
    m15_idx = pd.date_range("2026-01-04", periods=400, freq="15min",
                            tz="UTC")
    h1 = pd.DataFrame({"open": 2000.0, "high": 2001.0, "low": 1999.0,
                       "close": 2000.0}, index=h1_idx)
    m15_ok = pd.DataFrame({"open": 2000.0, "high": 2001.0,
                           "low": 1999.0, "close": 2000.0},
                          index=m15_idx)
    res = run_real_trader_backtest(
        {"H1": h1, "M15": m15_ok, "M5": base.copy()}, preset)
    assert res["summary"]["total_trades"] >= 0
    assert res["htf_spacing_warnings"] == []


# ---------------------------------------------------------- episode_replay

def test_ts_relative_strings_refused():
    for bad in ("now", "today", "yesterday", "tomorrow",
                "2026-01-01", "12:00", "next friday"):
        with pytest.raises(ValueError):
            _ts(bad)
    assert _ts("2026-01-01T12:00:00+00:00").hour == 12
    assert _ts("2026-11-03 17:00:00+00:00").hour == 17
    with pytest.raises(ValueError):
        Tape([{"available_ts": "now"}])


def _forecast_ep(**over):
    f = {"cadence": "D1", "bar_time": "2026-11-03T17:00:00+00:00",
         "generated_at": "2026-11-02T00:00:00+00:00",
         "journal_ts": "2026-11-03T18:51:56+00:00", "close": 100.0,
         "horizons": {"24": {"up": 85.0, "dn": 10.0},
                      "12": {"up": 79.0, "dn": 8.0}},
         "alert_fired": False}
    f.update(over)
    return {"name": "x",
            "window": {"start": "2026-01-01T00:00:00+00:00"},
            "forecasts": [f]}


def test_forecast_availability_order_and_rank_bounds():
    assert len(forecast_records(_forecast_ep())) == 1
    # available before the bar / before input cutoff: hindsight
    assert forecast_records(_forecast_ep(
        journal_ts="2026-11-03T16:00:00+00:00")) == []
    assert forecast_records(_forecast_ep(
        journal_ts="2026-11-03T17:30:00+00:00")) == []
    # generated_at must parse and precede availability
    assert forecast_records(_forecast_ep(generated_at="not-a-time")) == []
    assert forecast_records(_forecast_ep(
        generated_at="2026-11-04T00:00:00+00:00")) == []
    # ranks are percentiles: outside [0, 100] is corrupt
    assert forecast_records(_forecast_ep(
        horizons={"24": {"up": 9999.0}})) == []
    assert forecast_records(_forecast_ep(
        horizons={"24": {"up": 50.0}, "12": {"up": -50.0}})) == []
    assert forecast_records(_forecast_ep(
        horizons={"24": {"up": 50.0, "dn": 101.0}})) == []
    # junk horizon keys absent
    assert forecast_records(_forecast_ep(
        horizons={"24": {"up": 50.0}, "junk": {"up": 50.0}})) == []
    # fixture forecasts all survive
    ep = load_episode("centerpiece")
    assert len(forecast_records(ep)) == len(ep["forecasts"])


def test_handoff_eval_before_last_bar_close_refused(tmp_path):
    ep = load_episode("centerpiece")
    ep2 = copy.deepcopy(ep)
    ep2["scan_candidates"] = [copy.deepcopy(ep["scan_candidates"][0])]
    ep2["scan_candidates"][0]["eval_ts"] = "2026-11-01T00:00:00+00:00"
    ep2["price_tape"] = []
    _rows, facts = handoff_leg(ep2, tmp_path)
    assert facts["finals"] == {}
    # eval exactly at last bar close is the honest scan instant
    ep3 = copy.deepcopy(ep)
    cand = copy.deepcopy(ep["scan_candidates"][0])
    cand["eval_ts"] = "2026-11-04T00:00:00+00:00"  # last 23:00 + 1h
    ep3["scan_candidates"] = [cand]
    ep3["price_tape"] = []
    _rows3, facts3 = handoff_leg(ep3, tmp_path / "b")
    assert facts3["finals"]


def test_episode_legs_non_dict_guard(tmp_path):
    for junk in ("junk", 123, None, ["x"]):
        rows, facts = handoff_leg(junk, tmp_path)
        assert rows == [] and facts["finals"] == {}
        rows2, facts2 = hot_scalp_leg(junk, tmp_path)
        assert rows2 == [] and facts2["exhibits"] == []


def test_signal_chain_best_match_and_sign_validation():
    ep = {"name": "x",
          "signals": [
              {"playbook": "p", "direction": 1, "entry": 100.0,
               "score": 1, "ts": "2026-01-01T12:00:00+00:00",
               "decision": "accepted"},
              {"playbook": "p", "direction": 1, "entry": 101.9,
               "score": 1, "ts": "2026-01-01T12:20:00+00:00",
               "decision": "accepted"}],
          "trade_pairs": [
              {"playbook": "p", "direction": 1, "entry": 101.9,
               "open_ts": "2026-01-01T12:25:00+00:00",
               "close_ts": "2026-01-01T12:30:00+00:00",
               "exit": 103.0, "r_net": 1.0, "pnl_money": 10.0,
               "close_reason": "x"}]}
    _rows, facts = signal_chain_leg(ep)
    # the pair belongs to the second signal (exact entry), not the
    # first signal that merely sits inside the tolerance window
    assert facts["filled"] == 1
    assert facts["chains"][0]["terminal"] == "accepted_unfilled"
    assert facts["chains"][1]["terminal"] == "filled"
    # sign-forged pair: long exit far below entry, r_net +10,
    # pnl negative — never a filled chain, never summed
    ep2 = copy.deepcopy(ep)
    ep2["signals"] = ep2["signals"][1:]
    ep2["trade_pairs"][0].update(
        {"exit": 50.0, "r_net": 10.0, "pnl_money": -999.0})
    _r2, facts2 = signal_chain_leg(ep2)
    assert facts2["filled"] == 0 and facts2["filled_r_sum"] == 0.0
    # pnl sign alone contradicting R also refuses
    ep3 = copy.deepcopy(ep)
    ep3["signals"] = ep3["signals"][1:]
    ep3["trade_pairs"][0]["pnl_money"] = -10.0
    assert signal_chain_leg(ep3)[1]["filled"] == 0
    # honest fixture chains still fill
    for name in ("centerpiece", "trend_oct29", "range_oct28"):
        f = signal_chain_leg(load_episode(name))[1]
        assert f["filled"] >= 1, name


def test_verdict_unaccounted_downgrades():
    result = {"name": "x", "legs": {"signals": {
        "filled": 0, "rejected": 0, "accepted_unfilled": 0,
        "unaccounted": 5, "filled_r_sum": 0.0}}}
    verdict = _verdicts(result)["Signal chains (x)"]
    assert verdict["verdict"] != "ACCOUNTED"
    assert "5 unaccounted" in verdict["evidence"]
    result["legs"]["signals"]["unaccounted"] = 0
    result["legs"]["signals"]["filled"] = 2
    assert _verdicts(result)["Signal chains (x)"]["verdict"] \
        == "ACCOUNTED"
