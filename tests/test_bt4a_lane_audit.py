"""bt4 slice A audit: harness / real_trader / episode_replay.

Defects probed on base d42593a: string-priced and clock-corrupt
frames simulated, corrupt signal bar traded, epsilon risk booked
-4.5e8 R, aliased/impossible outcomes counted in metrics, ladder
R-floor assessed gross of cost, Asia pools read in local tz,
duplicate-clock bars visible same-timestamp, FVG minted across a
corrupt middle bar, limit scan wrapped negative starts / crashed
out-of-range, nearest-pool <1.5R jumped to a farther pool, Tape
admitted NaT/epoch records and aliased caller dicts, forecast
records passed inf/string facts and a hardcoded claim, thesis
gate probes ran on future keeper state, signal chains matched
NaN entries / pre-signal fills / inf R.
"""
import copy
import math

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.episode_replay import (
    Tape,
    _flat_frame,
    _m1_frame,
    _tape_bar,
    forecast_leg,
    forecast_records,
    load_episode,
    signal_chain_leg,
    thesis_leg,
)
from goldenswing.backtest.harness import (
    ExitConfig,
    Outcome,
    book_metrics,
    build_book,
    simulate_signal,
    simulate_signal_v2,
    slice_stats,
)
from goldenswing.backtest.real_trader import (
    causal_asia_arrays,
    daily_pools,
    find_fvgs,
    killzone_of,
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


# ---------------------------------------------------------------- harness

def test_string_and_bool_prices_refused():
    assert simulate_signal(df().astype(str), sig()) is None
    bool_df = pd.DataFrame([(True, True, True, True)] * 4, columns=COLS)
    assert simulate_signal(bool_df, sig(invalidation=0.5,
                                        targets=[2.0]), horizon=1) is None
    assert simulate_signal(df(), sig()).r_net == pytest.approx(1.955)


def test_clock_corrupt_frames_refused():
    idx = pd.date_range("2026-01-01", periods=4, freq="1h", tz="UTC")
    assert simulate_signal(df(idx=idx), sig()) is not None
    assert simulate_signal(df(idx=idx[::-1]), sig()) is None
    dup = [idx[0], idx[1], idx[1], idx[3]]
    assert simulate_signal(df(idx=dup), sig()) is None
    nat = [idx[0], pd.NaT, idx[2], idx[3]]
    assert simulate_signal(df(idx=nat), sig()) is None


def test_corrupt_signal_bar_refused():
    bad = df()
    bad.iloc[0] = [np.nan] * 4
    assert simulate_signal(bad, sig()) is None
    long_df = df(ROWS + [(120, 121, 119, 120)] * 80)
    bad2 = long_df.copy()
    bad2.iloc[0] = [np.inf] * 4
    assert simulate_signal_v2(bad2, sig()) is None


def test_epsilon_risk_refused():
    assert simulate_signal(df(), sig(invalidation=99.999999999)) is None
    long_df = df(ROWS + [(120, 121, 119, 120)] * 80)
    assert simulate_signal_v2(
        long_df, sig(invalidation=99.999999999, atr=0.0)) is None


def _oc(r=1.0, idx=0, entry=1, exit_idx=2, hold=2, score=70.0):
    return Outcome(signal=sig(index=idx, score=score),
                   entry_index=entry, exit_index=exit_idx,
                   exit_reason="target", r_net=r, hold_bars=hold)


def test_metrics_alias_and_impossible_geometry():
    o = _oc()
    assert book_metrics([o, o], 1.0)["trades"] == 1
    assert slice_stats([o, o])["n"] == 1
    impossible = _oc(r=5.0, entry=10, exit_idx=2, hold=-8)
    assert book_metrics([impossible], 1.0)["trades"] == 0
    assert build_book([impossible], 60.0) == []
    nan_r = _oc(r=float("nan"))
    assert build_book([nan_r, _oc(idx=3, entry=4, exit_idx=5)], 60.0) \
        == [build_book([_oc(idx=3, entry=4, exit_idx=5)], 60.0)[0]] \
        or len(build_book([nan_r, _oc(idx=3, entry=4, exit_idx=5)],
                          60.0)) == 1


def test_ladder_floor_net_of_cost():
    # Target at exactly 1.50R gross; cost 0.45 on risk 10 makes it
    # 1.455R net — below the 1.50R planned floor, must refuse.
    rows = [(100, 101, 99, 100), (100, 105, 95, 102)] + \
        [(102, 103, 101, 102)] * 80
    ex = ExitConfig(nina_ladder=True, stop_buffer_atr=0.0)
    assert simulate_signal_v2(df(rows), sig(targets=[115.0]), ex) is None
    # A target clearing the floor net of cost still trades.
    assert simulate_signal_v2(df(rows), sig(targets=[116.0]), ex) \
        is not None


# ------------------------------------------------------------ real_trader

def test_killzone_degenerates():
    assert killzone_of(0) == "unknown"
    assert killzone_of(True) == "unknown"
    assert killzone_of(pd.Timestamp("2026-01-05 08:00", tz="UTC")) \
        == "London KZ"


def test_pools_read_utc_not_local_tz():
    idx = pd.date_range("2026-01-05", periods=48, freq="1h",
                        tz="America/New_York")
    frame = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
        index=idx)
    frame.iloc[5, frame.columns.get_loc("high")] = 200.0  # 05 EST=10 UTC
    pools = daily_pools(frame)
    assert all(p["asia_high"] != 200.0 for p in pools.values())
    highs, _ = causal_asia_arrays(frame)
    assert 200.0 not in [h for h in highs if h is not None]


def test_duplicate_clock_pools_absent():
    idx = pd.date_range("2026-01-05", periods=3, freq="1h", tz="UTC")
    frame = pd.DataFrame(
        {"open": 100.0, "high": [101.0, 200.0, 101.0],
         "low": 99.0, "close": 100.0},
        index=[idx[0], idx[0], idx[1]])
    assert daily_pools(frame) == {}
    assert causal_asia_arrays(frame)[0] == [None] * 3


def test_fvg_corrupt_middle_bar_mints_nothing():
    bars = df([(100, 101, 99, 100), (np.inf, np.inf, np.inf, np.inf),
               (102, 103, 102, 102.5)])
    assert find_fvgs(bars) == []


def test_limit_fill_scan_degenerates():
    o, h, l = [100.0, 100.0, 50.0], [101.0] * 3, [99.0, 99.0, 49.0]
    v = [True] * 3
    # negative start must not wrap to the last (future) bar
    assert limit_fill_scan(o, h, l, v, start=-1, last=2, direction=1,
                           limit=99.5, poi_top=100.0,
                           poi_bottom=99.0) == (None, True)
    # out-of-range last: refusal, not IndexError / phantom fill
    assert limit_fill_scan(o, h, l, v, start=0, last=99, direction=1,
                           limit=98.0, poi_top=100.0,
                           poi_bottom=97.0) == (None, True)
    for kw in ({"direction": 0}, {"direction": True},
               {"limit": float("nan")}, {"limit": "99.5"},
               {"poi_top": 99.0, "poi_bottom": 100.0},
               {"limit": 90.0}):  # limit outside the POI band
        args = {"start": 0, "last": 0, "direction": 1, "limit": 99.5,
                "poi_top": 100.0, "poi_bottom": 99.0}
        args.update(kw)
        assert limit_fill_scan(o, h, l, v, **args) == (None, True), kw
    assert limit_fill_scan(["100"], ["101"], ["99"], [True], start=0,
                           last=0, direction=1, limit=99.5,
                           poi_top=100.0, poi_bottom=99.0) == (None, True)
    # clean fill still fills
    assert limit_fill_scan(o, h, [99.4, 99.0, 49.0], v, start=0, last=0,
                           direction=1, limit=99.5, poi_top=100.0,
                           poi_bottom=99.0) == (0, False)


def test_real_trader_input_refusals():
    idx = pd.date_range("2026-01-05", periods=200, freq="15min", tz="UTC")
    flat = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0},
        index=idx)
    frames = {"H4": flat.copy(), "H1": flat.copy(), "M15": flat.copy()}
    preset = TimeframeConfig("H4", "H1", "M15", swing_n=3)
    with pytest.raises(ValueError):
        run_real_trader_backtest(frames, preset, enable_veto="false")
    dup = flat.copy()
    dup.index = [idx[0]] * len(idx)
    with pytest.raises(ValueError):
        run_real_trader_backtest(
            {"H4": flat.copy(), "H1": flat.copy(), "M15": dup}, preset)
    with pytest.raises(ValueError):
        run_real_trader_backtest("junk", preset)


def test_nearest_pool_below_floor_skips_not_jumps():
    from goldenswing.backtest.real_trader import _select_target
    # nearest opposing pool 1.0R away caps the trade: SKIP, never
    # jump over it to the 3R pool behind it (docstring rule).
    assert _select_target([110.0, 130.0], entry=100.0, direction=1,
                          stop_dist=10.0) is None
    assert _select_target([90.0, 70.0], entry=100.0, direction=-1,
                          stop_dist=10.0) is None
    assert _select_target([120.0, 130.0], entry=100.0, direction=1,
                          stop_dist=10.0) == 120.0
    # pools behind entry are not opposing pools
    assert _select_target([95.0, 120.0], entry=100.0, direction=1,
                          stop_dist=10.0) == 120.0
    for bad in ([float("nan")], ["120"], [True]):
        assert _select_target(bad, entry=100.0, direction=1,
                              stop_dist=10.0) is None


# ---------------------------------------------------------- episode_replay

def test_tape_degenerates_and_aliasing():
    for bad in (None, 0, True, float("nan"), "junk"):
        with pytest.raises((ValueError, TypeError)):
            Tape([{"available_ts": bad}])
    rec = {"available_ts": "2026-01-02T00:00:00+00:00", "x": 1}
    tape = Tape([rec])
    rec["available_ts"] = "2020-01-01T00:00:00+00:00"
    rec["x"] = 99
    assert tape.view("2021-01-01T00:00:00+00:00") == []
    view = tape.view("2027-01-01T00:00:00+00:00")
    view[0]["x"] = 42
    assert tape.view("2027-01-01T00:00:00+00:00")[0]["x"] == 1
    with pytest.raises((ValueError, TypeError)):
        tape.require({"available_ts": None}, "2020-01-01T00:00:00+00:00")
    with pytest.raises(ValueError):
        load_episode("../centerpiece")
    with pytest.raises(ValueError):
        load_episode(None)


def test_forecast_records_corrupt_absent_and_claim_derived():
    ep = {"name": "x", "window": {"start": "2026-01-01T00:00:00+00:00"},
          "forecasts": [
              {"cadence": "D1", "bar_time": "2026-11-03T17:00:00+00:00",
               "generated_at": "2026-11-03T17:00:00+00:00",
               "journal_ts": "2026-11-03T18:00:00+00:00",
               "close": "bad", "horizons": {"24": {"up": float("inf")}},
               "alert_fired": "false"},
              {"cadence": "D1", "bar_time": "2026-11-03T17:00:00+00:00",
               "generated_at": "2026-11-03T17:00:00+00:00",
               "journal_ts": "2026-11-03T18:00:00+00:00",
               "close": 100.0,
               "horizons": {"24": {"up": 61.5}, "12": {"up": 55.25}},
               "alert_fired": False}]}
    recs = forecast_records(ep)
    assert len(recs) == 1 and recs[0]["close"] == 100.0
    _rows, facts = forecast_leg(copy.deepcopy(ep))
    assert "61.5" in facts["as_of_bar"]["claim"]
    assert "85.1485" not in facts["as_of_bar"]["claim"]


def test_signal_chain_no_fabricated_fill():
    ep = {"name": "x",
          "signals": [{"playbook": "p", "direction": 1,
                       "entry": float("nan"), "score": 1,
                       "ts": "2026-01-01T12:00:00+00:00",
                       "decision": "accepted"}],
          "trade_pairs": [{"playbook": "p", "direction": 1,
                           "entry": 9999.0,
                           "open_ts": "2026-01-01T11:40:00+00:00",
                           "close_ts": "2026-01-01T11:50:00+00:00",
                           "exit": 1.0, "r_net": float("inf"),
                           "pnl_money": 1.0, "close_reason": "x"}]}
    _rows, facts = signal_chain_leg(ep)
    assert facts["filled"] == 0
    assert math.isfinite(facts["filled_r_sum"])
    # pre-signal fill + close-before-open + bool R never match
    ep2 = {"name": "x",
           "signals": [{"playbook": "p", "direction": 1, "entry": 100.0,
                        "score": 1, "ts": "2026-01-01T12:00:00+00:00",
                        "decision": "accepted"}],
           "trade_pairs": [{"playbook": "p", "direction": 1,
                            "entry": 100.0,
                            "open_ts": "2026-01-01T11:50:00+00:00",
                            "close_ts": "2026-01-01T12:10:00+00:00",
                            "exit": 101.0, "r_net": 1.0,
                            "pnl_money": 1.0, "close_reason": "x"}]}
    assert signal_chain_leg(ep2)[1]["filled"] == 0
    # unknown decision is unaccounted, never a fabricated rejection
    ep3 = {"name": "x",
           "signals": [{"playbook": "p", "direction": 1, "entry": 100.0,
                        "score": 1, "ts": "2026-01-01T12:00:00+00:00",
                        "decision": "mystery"}],
           "trade_pairs": []}
    facts3 = signal_chain_leg(ep3)[1]
    assert facts3["rejected"] == 0 and facts3["unaccounted"] == 1


def test_episode_frame_builders_degenerates():
    with pytest.raises(ValueError):
        _flat_frame(float("nan"), "2026-01-01T00:00:00+00:00", 100.0)
    with pytest.raises(ValueError):
        _flat_frame(-100.0, "2026-01-01T00:00:00+00:00", -90.0)
    with pytest.raises(ValueError):
        _tape_bar({"ts": "2026-01-01T01:30:00+00:00", "close": True})
    with pytest.raises(ValueError):
        _m1_frame("2026-01-01T00:00:00+00:00", 2, base=100.0, rng=-10.0)
    assert len(_flat_frame(100.0, "2026-01-01T00:00:00+00:00",
                           100.5)) == 35


def test_thesis_gate_probe_uses_contemporaneous_state():
    ep = load_episode("centerpiece")
    # A probe BEFORE every assessment cycle must see an empty
    # keeper, not the final thesis state (hindsight).
    ep = copy.deepcopy(ep)
    ep["gate_probes"] = [{
        "ts": "2026-11-01T00:00:00+00:00", "playbook": "order_block",
        "direction": -1, "entry": 3972.506, "note": "early probe"}]
    _rows, facts = thesis_leg(ep)
    assert facts["gates"][0]["verdict"].get("thesis_id") is None
    # unsorted cycles replay in tape order, same events as sorted
    ep2 = load_episode("centerpiece")
    ep2 = copy.deepcopy(ep2)
    ep2["thesis_cycles"] = list(reversed(ep2["thesis_cycles"]))
    kinds = [e["event"] for e in thesis_leg(ep2)[1]["events"]]
    assert kinds[0] == "thesis_created"
    assert "thesis_invalidated" in kinds
