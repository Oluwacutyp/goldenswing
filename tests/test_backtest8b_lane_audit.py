"""bt8 slice B audit: causal degenerate fail-closed seams in
mtf_hierarchy / mtf_data / mtf12 / family_measurement /
episode_replay.  Failing-first: sub-label spacing leaking a
forming bar, close-stamped resample composition shift, candle
context reading the next entry bar, window views aliasing the
run snapshot, forged summary metrics, sub-second cache-window
collision, window-end forming bars, forged hold geometry, and
hot-scalp exhibits consuming bars that had not closed by the
tick must all fail closed.  CoW read-only composed rehearsals
must still run."""
import copy
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import episode_replay as er
from goldenswing.backtest import mtf12, mtf_data
from goldenswing.backtest import mtf_hierarchy as mh
from goldenswing.backtest.family_measurement import measure_outcome, summarize_family
from goldenswing.live.multitf import TimeframeConfig


def _df(n=300, freq="1h", start="2026-01-05", price=4000.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 2, "low": price - 2,
         "close": price + 1, "volume": 100.0}, index=idx)


def _ro_df(n, freq):
    idx = pd.date_range("2026-01-05", periods=n, freq=freq, tz="UTC")
    cols = {}
    for name, val in (("open", 4000.0), ("high", 4002.0),
                      ("low", 3998.0), ("close", 4001.0),
                      ("volume", 100.0)):
        arr = np.full(n, val)
        arr.flags.writeable = False
        cols[name] = arr
    return pd.DataFrame(cols, index=idx)


# ---------------------------------------------------------- mtf12 causal
def test_sub_label_spacing_is_not_the_timeframe():
    # 59-minute bars overlap the H1 period: the bar labelled H1
    # is still forming when the next opens.  Spacing tolerance
    # must not admit a clock finer than its label.
    idx = pd.date_range("2026-01-05", periods=100, freq="59min",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": 4000.0, "high": 4002.0, "low": 3998.0,
         "close": 4001.0}, index=idx)
    assert mtf12._spacing_ok(frame, "H1") is False
    with pytest.raises(ValueError, match="spacing"):
        mtf12.build_tf_frames(
            {"H1": frame},
            TimeframeConfig("D1", "H4", "H1", swing_n=1))
    # Exact and gapped (weekend) clocks still prove the label.
    assert mtf12._spacing_ok(_df(100), "H1") is True
    gapped = _df(100).drop(_df(100).index[50:74])
    assert mtf12._spacing_ok(gapped, "H1") is True


def test_resample_refuses_close_stamped_source():
    # A close-stamped H4 frame re-resampled as if open-stamped
    # shifts composition a full H4 period: the D1 close read
    # 4019 where the honest D1 close is 4023.
    h1 = _df(96)
    h1["close"] = np.arange(96.0) + 4000.0
    h1["open"] = h1["close"] - 1
    h1["high"] = h1["close"] + 1
    h1["low"] = h1["close"] - 2
    h4 = mtf12.resample_bars(h1, "H4")
    assert h4.attrs["stamp"] == "close"
    with pytest.raises(ValueError, match="close-stamped"):
        mtf12.resample_bars(h4, "D1")
    junk = _df(96)
    junk.attrs["stamp"] = "sideways"
    with pytest.raises(ValueError, match="stamp"):
        mtf12.resample_bars(junk, "H4")
    # Open-stamped composition still works and is exact.
    assert mtf12.resample_bars(h1, "D1")["close"].iloc[0] == 4023.0


def test_aliased_frame_object_two_timeframes_refused():
    frame = _df(200)
    with pytest.raises(ValueError):
        mtf12.build_tf_frames(
            {"H1": frame, "H4": frame},
            TimeframeConfig("D1", "H4", "H1", swing_n=1))
    with pytest.raises(ValueError):
        mh.build_hierarchy_frames(frame, frame)


def test_mtf12_window_views_do_not_alias_run_snapshot(monkeypatch):
    frames = {"D1": _df(40, freq="1D", start="2025-12-01"),
              "H4": _df(200, freq="4h", start="2025-12-20"),
              "H1": _df(200)}
    seen_closes = []

    def fake_evaluate(eval_frames, preset, enable_veto=True):
        trig = eval_frames[preset.trigger_tf]
        seen_closes.extend(float(v) for v in trig["close"])
        trig["close"].to_numpy()[-1] = 9999.0
        return {"signal": False, "reason": "none"}

    monkeypatch.setattr(mtf12, "evaluate", fake_evaluate)
    out = mtf12.run_mtf12_backtest(
        frames, TimeframeConfig("D1", "H4", "H1", swing_n=1))
    assert out["evaluated_bars"] > 0
    # The mutation through the window view must not rewrite the
    # snapshot bars later evaluations read, nor the caller's.
    assert 9999.0 not in seen_closes
    assert float(frames["H1"]["close"].iloc[30]) == 4001.0


# ------------------------------------------------------- forged metrics
def _summary(**kw):
    s = {"total_trades": 10, "wins": 5, "win_rate": 50.0,
         "total_R": 5.0, "avg_R": 0.5, "max_drawdown_R": 1.0,
         "profit_factor": 2.0, "dollar_pnl": 0.6}
    s.update(kw)
    return s


def test_check_summary_forged_metrics_refused():
    mtf12._check_summary(_summary())          # honest slice passes
    for forged in (
            _summary(wins=None),               # explicit junk wins
            _summary(profit_factor=float("inf")),  # inf PF, 50% wins
            _summary(total_R=2e7, avg_R=2e6),  # beyond per-trade MAX_R
            _summary(max_drawdown_R=2e7),
            _summary(wins=10, win_rate=100.0,
                     profit_factor=2.0),       # no losses => PF inf
            _summary(wins=0, win_rate=0.0, total_R=-5.0, avg_R=-0.5,
                     profit_factor=2.0, dollar_pnl=-0.6)):
        with pytest.raises(ValueError):
            mtf12._check_summary(forged)


def test_report_dollar_pnl_must_tie_to_risk_money():
    z = {"total_trades": 0, "wins": 0, "win_rate": 0.0,
         "total_R": 0.0, "avg_R": 0.0, "max_drawdown_R": 0.0,
         "profit_factor": 0.0, "dollar_pnl": 0.0}
    result = {
        "preset": {"bias_tf": "D1", "zone_tf": "H4",
                   "trigger_tf": "H1", "swing_n": 1},
        "n_trigger_bars": 200, "evaluated_bars": 100,
        "skipped_gap_out_of_poi": 0, "skipped_bad_stop": 0,
        "veto_blocked": 0, "veto_enabled": False,
        "veto_available": False, "start_balance": 12.0,
        "risk_pct": 0.01, "risk_money": 0.12, "cost_per_oz": 0.45,
        "slippage_per_oz": 0.0, "summary": _summary(),
        "feasible_1unit": dict(z),
        "by_direction": {"long": _summary(), "short": dict(z)},
        "by_half": {"first": _summary(), "second": dict(z)},
        "by_session": {k: (dict(_summary()) if k == "Asia"
                           else dict(z))
                       for k in ("Asia", "London", "Overlap", "NY")},
        "by_regime": {"trend": _summary(), "range": dict(z)}}
    assert "ALL" in mtf12.format_report(copy.deepcopy(result))
    forged = copy.deepcopy(result)
    forged["summary"]["dollar_pnl"] = 999999.0   # not total_R x risk
    with pytest.raises(ValueError):
        mtf12.format_report(forged)


# ------------------------------------------------------------- hierarchy
def _hier_frames():
    frames = mh.build_hierarchy_frames(
        _df(200), _df(800, freq="15min"))
    frames["M5"] = _df(0, freq="5min")
    return frames


def test_hierarchy_candle_context_is_causal(monkeypatch):
    frames = _hier_frames()
    captured = {}

    def fake_confirm(composing, direction, bottom, top, context=None):
        captured.setdefault("composing_max", composing.index.max())
        captured.setdefault("ctx_max", context.index.max())
        return NS(confirmed=True, shape="engulfing",
                  shapes=["engulfing"])

    def fake_evaluate(stack, asof=None, **kw):
        return {"allowed": True, "blocked_leg": None,
                "direction": 1, "stop": 3990.0, "target": 4030.0,
                "zone": {"bottom": 3995.0, "top": 4005.0,
                         "level": 4000.0},
                "entry_clock": "M15", "session": {},
                "qm": {}, "amd_phase": "unknown",
                "trigger": "test"}

    monkeypatch.setattr(mh, "evaluate_hierarchy", fake_evaluate)
    monkeypatch.setattr(mh, "confirm_at_poi", fake_confirm)
    monkeypatch.setattr(mh, "_amd_phases",
                        lambda h1: ["unknown"] * len(h1))
    out = mh.run_hierarchy_backtest(frames)
    assert out["trades"], "allowed verdict must book the rehearsal"
    signal_open = frames["H1"].index[out["trades"][0]["signal_index"]]
    h1_close = signal_open + pd.Timedelta(hours=1)
    # Open-stamped M15: the bar opening AT h1_close is the next
    # H1 bar's first M15 bar — forming/future at decision time.
    assert captured["ctx_max"] < h1_close
    assert captured["composing_max"] < h1_close


def test_hierarchy_stack_windows_causal_and_isolated(monkeypatch):
    frames = _hier_frames()
    stamps = {"H4": "close", "D1": "close", "M30": "close"}
    minutes = {"D1": 1440, "H4": 240, "H1": 60, "M15": 15,
               "M30": 30, "M5": 5}
    violations = []
    seen_h1_close = []

    def fake_evaluate(stack, asof=None, **kw):
        h1_close = asof + pd.Timedelta(hours=1)
        for tf, frame in stack.frames.items():
            if not len(frame):
                continue
            last = frame.index[-1]
            bar_close = last if stamps.get(tf) == "close" \
                else last + pd.Timedelta(minutes=minutes[tf])
            if bar_close > h1_close:
                violations.append((tf, str(bar_close), str(h1_close)))
        seen_h1_close.extend(
            float(v) for v in stack.frames["H1"]["close"])
        stack.frames["H1"]["close"].to_numpy()[-1] = 9999.0
        return {"allowed": False, "blocked_leg": "test",
                "direction": 0}

    monkeypatch.setattr(mh, "evaluate_hierarchy", fake_evaluate)
    monkeypatch.setattr(mh, "_amd_phases",
                        lambda h1: ["unknown"] * len(h1))
    out = mh.run_hierarchy_backtest(frames, stamps=stamps)
    assert out["evaluated_bars"] > 0
    assert violations == []          # no forming bar in any TF leg
    assert 9999.0 not in seen_h1_close   # window mutation isolated
    assert float(frames["H1"]["close"].iloc[60]) == 4001.0


# -------------------------------------------------------------- mtf_data
def test_cache_path_subsecond_windows_do_not_collide():
    a = mtf_data._cache_path(
        "H1", "2026-01-01T00:00:00.100000Z", "2026-02-01")
    b = mtf_data._cache_path(
        "H1", "2026-01-01T00:00:00.900000Z", "2026-02-01")
    c = mtf_data._cache_path("H1", "2026-01-01T00:00:00Z",
                             "2026-02-01")
    assert len({a, b, c}) == 3


def test_fetch_range_excludes_window_end_forming_bar(monkeypatch):
    # H1 bar opening 00:00 closes 01:00: a window ending 00:30
    # must not serve it — its close is post-window information.
    frame = _df(30, start="2026-01-01")
    monkeypatch.setattr(mtf_data, "_get", lambda *a, **k: {})
    monkeypatch.setattr(mtf_data, "normalize_oanda_candles",
                        lambda payload: frame)
    out = mtf_data.fetch_oanda_range(
        "XAU_USD", "H1", "2026-01-01", "2026-01-02T00:30:00Z")
    assert out.index.max() == pd.Timestamp("2026-01-01 23:00",
                                           tz="UTC")


# ------------------------------------------------------- family measure
def _cand(hold_bars=3):
    sig = NS(index=0, direction=1, invalidation=3990.0, atr=4.0,
             targets=[4001.5], timestamp=None)
    oc = NS(signal=sig, entry_index=1, exit_index=3,
            exit_reason="target", r_net=0.1, hold_bars=hold_bars,
            tp1_taken=False, tp2_taken=False,
            tp1_price=None, tp2_price=None)
    return NS(playbook="probe", outcome=oc)


def test_family_forged_hold_geometry_unmeasured():
    frame = _df(10)
    assert measure_outcome(frame, _cand()) is not None
    # hold_bars is exit - signal in the harness construction; a
    # forged hold disagrees with the measured window.
    assert measure_outcome(frame, _cand(hold_bars=99999)) is None
    row = {"playbook": "x", "signal_index": 0, "entry_index": 1,
           "exit_index": 10 ** 9, "exit_reason": "target",
           "risk": 10.0, "mfe_r": 5.0, "mae_r": 0.0,
           "realized_r": 5.0, "potential_r": 5.0,
           "tp1_reached": True, "tp2_reached": True}
    assert summarize_family([row])["n"] == 0


# --------------------------------------------------------- episode replay
def test_hot_scalp_exhibit_future_bars_absent(tmp_path):
    ep = er.load_episode("centerpiece")
    exhibit = copy.deepcopy(ep["hot_scalp_exhibits"][0])
    # M1 frame ending two hours after the first tick: bars that
    # had not closed (had not even opened) at decision time.
    exhibit["frames"]["M1"]["end"] = "2026-11-04T03:57:00Z"
    facts = er.hot_scalp_leg(
        {"hot_scalp_exhibits": [exhibit]}, tmp_path)[1]
    assert facts["exhibits"] == []
    # Creation tape running past arming: target hierarchy priced
    # from highs that did not exist when the setup armed.
    exhibit2 = copy.deepcopy(ep["hot_scalp_exhibits"][0])
    exhibit2["creation_end"] = "2026-11-04T02:20:00Z"
    facts2 = er.hot_scalp_leg(
        {"hot_scalp_exhibits": [exhibit2]}, tmp_path)[1]
    assert facts2["exhibits"] == []
    # Tick before the setup armed: no disposition can predate it.
    exhibit3 = copy.deepcopy(ep["hot_scalp_exhibits"][0])
    exhibit3["ticks"] = [{"time": "2026-11-04T01:00:00+00:00",
                          "bid": 3945.0, "ask": 3945.2}]
    facts3 = er.hot_scalp_leg(
        {"hot_scalp_exhibits": [exhibit3]}, tmp_path)[1]
    assert facts3["exhibits"] == []


# ------------------------------------------- CoW read-only composed runs
def test_cow_readonly_composed_multi_tf():
    with pd.option_context("mode.copy_on_write", True):
        built = mtf12.build_tf_frames(
            {"H1": _ro_df(400, "1h")},
            TimeframeConfig("D1", "H4", "H1", swing_n=1))
        assert set(built) == {"H1", "H4", "D1"}
        out = mtf12.run_mtf12_backtest(
            built, TimeframeConfig("D1", "H4", "H1", swing_n=1))
        assert out["evaluated_bars"] > 0
        assert "ALL" in mtf12.format_report(out)
        frames = mh.build_hierarchy_frames(
            _ro_df(400, "1h"), _ro_df(1600, "15min"),
            _ro_df(4800, "5min"))
        assert all(len(f) for f in frames.values())
        row = measure_outcome(_ro_df(10, "1h"), _cand())
        assert row is not None and row["entry_index"] == 1
