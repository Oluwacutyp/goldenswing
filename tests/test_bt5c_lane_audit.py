"""bt5 slice C audit: ablation/validation/context/aoc/family/mtf12/
mtf_hierarchy degenerate seams.  Failing-first: absent counts/window,
forged books, mislabelled TF spacing, epsilon risk, partial HTF
buckets and report forgery must fail closed, never verdict/trade."""
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import (
    ablation,
    aoc_ablation,
    context_ablation,
    mtf12,
    validation,
)
from goldenswing.backtest import mtf_hierarchy as mh
from goldenswing.backtest.ablation import (
    AblationResult,
    ConfigResult,
    build_features_report,
    check_peers,
    check_states,
    verdict_for,
    window_key,
)
from goldenswing.backtest.family_measurement import (
    measure_outcome,
    summarize_family,
)
from goldenswing.backtest.validation import ValResult, pick_winner
from goldenswing.features import FAMILIES
from goldenswing.live.multitf import TimeframeConfig

W = ("2026-01-01 00:00:00+00:00", "2026-01-13 11:00:00+00:00", 300,
     "d" * 64)


def _df(n=300, start="2026-01-01", freq="1h", price=100.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price, "volume": 1.0}, index=idx)


def _book(ret=5.0, pf=1.2, avg=0.1, trades=200, dd=10.0, wins=100):
    return {"trades": trades, "win_rate": 100.0 * wins / trades,
            "pf": pf, "return_pct": ret, "max_dd_pct": dd,
            "sharpe": 1.0 if avg > 0 else -1.0 if avg < 0 else 0.0,
            "avg_r": avg, "avg_hold": 5.0}


def _shadow(avg=0.1, n=200):
    return {"n": n, "win_rate": 100.0 * (n // 2) / n, "avg_r": avg,
            "pf": 1.2 if avg > 0 else 0.8 if avg < 0 else 1.0}


def _cr(ret=5.0, avg=0.1, trades=200, n=200, window=W, n_signals=200,
        book=None):
    return ConfigResult(
        name="x", n_signals=n_signals,
        book60=book if book is not None else _book(ret, avg=avg,
                                                   trades=trades),
        book50=_book(ret, avg=avg, trades=trades), shadow=_shadow(avg, n),
        shadow60=_shadow(avg, n), window=window)


def _vr(ret=25.0, dd=5.0, trades=200, window=W, n_signals=200, book=None):
    return ValResult(
        name="x", n_signals=n_signals,
        book60=book if book is not None else _book(ret, dd=dd, avg=0.15,
                                                   trades=trades),
        book50=_book(ret, dd=dd, avg=0.15, trades=trades),
        shadow60=_shadow(0.1, trades), window=window)


# ------------------------------------------------ verdicts / winner
def test_absent_counts_or_window_unmeasured():
    base = _cr(0.0, 0.0, book=_book(0.0, pf=1.0, avg=0.0))
    # Absent trades/n/window on the candidate: legacy bypass is closed.
    absent = ConfigResult("r", 1, {"return_pct": 50.0}, {}, {},
                          {"avg_r": 2.0})
    assert verdict_for(base, absent) == "UNMEASURED"
    assert verdict_for(base, _cr(window=None)) == "UNMEASURED"
    assert verdict_for(_cr(window=None), _cr()) == "UNMEASURED"
    no_trades = _cr(book={"return_pct": 50.0, "pf": 2.0,
                          "win_rate": 50.0, "avg_r": 0.5})
    assert verdict_for(base, no_trades) == "UNMEASURED"
    # pick_winner: absent trades/window cannot win; absent window on
    # either side is no comparison (keeps a).
    a = _vr(25.0, 5.0)
    b = ValResult("b", 1, {"return_pct": 50.0, "max_dd_pct": 1.0},
                  {}, {})
    assert pick_winner(a, b) is a
    assert pick_winner(b, a) is b
    assert pick_winner(a, _vr(50.0, 1.0, window=None)) is a
    # Clean measured comparison still verdicts / wins.
    assert verdict_for(base, _cr()) == "ADDS"
    assert pick_winner(_vr(20.0, 12.0), _vr(25.0, 15.0)).book60[
        "return_pct"] == 25.0


def test_n_signals_and_book_consistency():
    base = _cr(0.0, 0.0, book=_book(0.0, pf=1.0, avg=0.0))
    # n_signals below the book/shadow counts is forged.
    assert verdict_for(base, _cr(n_signals=0)) == "UNMEASURED"
    assert verdict_for(base, _cr(n_signals=199)) == "UNMEASURED"
    assert pick_winner(_vr(25.0, 5.0),
                       _vr(50.0, 1.0, n_signals=0)).book60[
        "return_pct"] == 25.0
    # pf/win/avg/return that cannot coexist (probe: pf0 win0 avg-10
    # yet +5% return) is unmeasured, never ADDS.
    forged = _book(5.0, pf=0.0, avg=-10.0, wins=0)
    assert verdict_for(base, _cr(book=forged)) == "UNMEASURED"
    for bad in (_book(5.0, pf=0.5, avg=0.1),      # pf<1 but avg>0
                _book(5.0, pf=2.0, avg=-0.1),     # pf>1 but avg<0
                _book(-5.0, pf=1.0, avg=0.1),     # pf=1 but avg!=0
                _book(5.0, pf=float("inf"), avg=0.1),  # inf pf, win 50
                _book(5.0, pf=1.2, avg=0.1, wins=100) | {
                    "win_rate": 33.3},            # win not k/trades
                _book(5.0, pf=1.2, avg=-0.1)):    # avg<0 but return>0
        assert verdict_for(base, _cr(book=bad)) == "UNMEASURED", bad
        assert pick_winner(_vr(25.0, 5.0),
                           _vr(book=bad)).book60["return_pct"] == 25.0
    # Verdict never crashes on forged containers.
    assert verdict_for(NS(book60="x"), _cr()) == "UNMEASURED"
    assert verdict_for(None, None) == "UNMEASURED"


# ------------------------------------------- window / states / peers
def test_window_key_hashes_prices():
    assert window_key(_df(price=100.0)) != window_key(_df(price=9999.0))
    assert window_key(_df()) == window_key(_df())
    moved = _df()
    moved.iloc[150, moved.columns.get_loc("close")] = 101.0
    assert window_key(moved) != window_key(_df())


def test_check_states_identity_and_features():
    df = _df()
    with pytest.raises(ValueError):
        check_states(df, [NS()] * len(df))          # bare aliased NS
    from goldenswing.reader.reader import MarketReader
    states = MarketReader().read(df)
    check_states(df, states)                        # plain: identity ok
    with pytest.raises(ValueError):                 # features absent
        check_states(df, states, families=frozenset({"relstr"}))
    with pytest.raises(ValueError):                 # combo on plain
        validation.run_config(df, states,
                              frozenset({"relstr", "volume", "phases"}),
                              "combo")
    other = MarketReader().read(_df(price=9999.0))
    with pytest.raises(ValueError):                 # same len, diff data
        check_states(df, other)
    from goldenswing.features import FeatureEngine
    featured = MarketReader().read(df)
    FeatureEngine().attach(df, featured, None)
    check_states(df, featured, families=frozenset({"relstr"}))


def test_check_peers_and_availability():
    for junk in ({"silver": "x" * 200, "dollar": 123},
                 {"bogus": None}, {"silver": _df(200).drop(
                     columns=["close"])}, "junk", 42):
        with pytest.raises(ValueError):
            check_peers(junk)
    check_peers(None)
    check_peers({"silver": None, "dollar": _df(200)})
    with pytest.raises(ValueError):     # junk peers never "available"
        ablation.run_ablation(_df(), {"silver": "x" * 200,
                                      "dollar": None})


def test_years_derived_from_frame(monkeypatch):
    from goldenswing.reader.reader import MarketReader
    df = _df()
    states = MarketReader().read(df)

    class FakeDet:
        def __init__(self, cfg):
            pass

        def scan(self, states):
            return [NS(index=i * 10, score=70.0) for i in range(20)]

    monkeypatch.setattr(ablation, "GoldenSwingDetector", FakeDet)
    monkeypatch.setattr(
        ablation, "simulate_signal_v2",
        lambda df_, sig: NS(
            signal=sig, r_net=1.0 if sig.index % 20 == 0 else 0.5,
            entry_index=sig.index + 1, exit_index=sig.index + 2,
            hold_bars=1, exit_reason="target", direction=1,
            tp1_taken=False, tp2_taken=False))
    derived = ablation._run_config(df, states, 300 / 24 / 365.25,
                                   None, "x")
    forged = ablation._run_config(df, states, 1e-9, None, "x")
    assert forged.book60["sharpe"] == derived.book60["sharpe"]


def test_usable_h1_sound_and_spacing():
    assert validation._usable_h1(_df(1500)) is True
    assert validation._usable_h1(_df(1500, freq="1D")) is False
    assert validation._usable_h1(_df(1500, freq="1min")) is False
    assert validation._usable_h1(_df(1500, freq="30D")) is False
    inf = _df(1500)
    inf["open"] = np.inf
    assert validation._usable_h1(inf) is False
    nocol = pd.DataFrame({"x": 1.0}, index=_df(1500).index)
    assert validation._usable_h1(nocol) is False
    geo = _df(1500)
    geo.iloc[10, geo.columns.get_loc("low")] = 1000.0
    assert validation._usable_h1(geo) is False


def test_suite_peers_threaded():
    suite = validation.run_suite(_df(), {"silver": None, "dollar": None},
                                 "l", "GC=F", "RS peers: silver + dollar")
    assert suite.peers_available == {"silver": False, "dollar": False}
    text = "\n".join(validation._suite_tables(suite))
    assert "UNAVAILABLE" in text
    assert validation.suite_to_json(suite)["peers_available"] == {
        "silver": False, "dollar": False}
    with pytest.raises(ValueError):     # tiny frame is not a suite
        validation.run_suite(_df(10), None, "l", "i", "n")


# ------------------------------------------------------- family rows
def _measure(sig_idx=0, entry=1, exit_=2, inv=99.0, atr=1.0, r=1.0,
             tp1=False, tp2=False, reason="target",
             targets=(105.0, 108.0), highs=None, lows=None):
    df = _df(5)
    df["high"] = [101, 110, 110, 110, 110] if highs is None else highs
    df["low"] = [99, 99, 99, 99, 99] if lows is None else lows
    df["close"] = 100.0
    sig = NS(index=sig_idx, direction=1, invalidation=inv, atr=atr,
             targets=list(targets), score=70.0)
    oc = NS(signal=sig, entry_index=entry, exit_index=exit_,
            exit_reason=reason, r_net=r, tp1_taken=tp1, tp2_taken=tp2)
    return measure_outcome(df, NS(outcome=oc, playbook="p"))


def test_family_index_stale_epsilon_forged():
    assert _measure() is not None
    assert _measure(sig_idx=-2, entry=-1) is None     # negative wrap
    assert _measure(sig_idx=0, entry=4, exit_=4) is None  # stale fill
    assert _measure(inv=100 - 1e-9, atr=1e-9) is None    # epsilon risk
    assert _measure(r=999.0) is None                  # realized > MFE
    assert _measure(tp1=True, tp2=True,
                    highs=[101] * 5) is None          # forged TP flags
    assert _measure(targets=(90.0, 108.0)) is None    # pool behind fill
    # Target-exit MAE excludes the exit bar (crash may post-date TP).
    m = _measure(highs=[101, 102, 110, 110, 110],
                 lows=[99, 99.5, 50, 99, 99])
    assert m is not None and m["mae_r"] < 1.0


def test_summarize_family_dedupe_bounds_overflow():
    row = {"playbook": "p", "signal_index": 1, "entry_index": 2,
           "exit_index": 3, "exit_reason": "target", "risk": 1.25,
           "mfe_r": 2.0, "mae_r": 0.5, "realized_r": 1.0,
           "potential_r": 2.0, "tp1_reached": True,
           "tp2_reached": False}
    assert summarize_family([row, row, row])["n"] == 1   # alias dedupe
    # bt6: same playbook/signal identity is one trade, respelled
    # or copied; a different signal is a second trade.
    assert summarize_family([dict(row), dict(row)])["n"] == 1
    assert summarize_family(
        [dict(row), dict(row, signal_index=5, entry_index=6,
                         exit_index=7)])["n"] == 2
    forged = {**row, "realized_r": 100.0}                # realized > MFE
    assert summarize_family([forged])["n"] == 0
    huge = {"mfe_r": 1e308, "mae_r": 0.0, "realized_r": 1e308,
            "potential_r": 1e308, "tp1_reached": False,
            "tp2_reached": False}
    s = summarize_family([huge, dict(huge)])
    assert s["n"] == 0 or np.isfinite(s["realized_r"])


# ------------------------------------------------------------ mtf12
def _mtf_frames(n=200):
    return {"D1": _df(30, freq="1D"), "H4": _df(100, freq="4h"),
            "H1": _df(n)}


SIG = {"signal": True, "reason": "x",
       "zone": {"bottom": 99.0, "top": 101.0, "level": 100.0},
       "stop": 99.0, "direction": 1, "target": 110.0, "bias": 1,
       "trigger": "t"}


def test_mtf12_resample_partial_buckets_dropped():
    m15 = _df(4, freq="15min").iloc[3:]        # only the 00:45 bar
    src = pd.concat([m15, _df(4, start="2026-01-01 01:00",
                              freq="15min")])
    out = mtf12.resample_bars(src, "H1")
    assert len(out) == 1                        # 1/4 bucket dropped
    gappy = _df(8, freq="15min").iloc[[0, 4, 5, 6, 7]]
    assert len(mtf12.resample_bars(gappy, "H1")) == 1
    full = mtf12.resample_bars(_df(8, freq="15min"), "H1")
    assert len(full) == 2
    with pytest.raises(ValueError):
        mtf12.build_tf_frames({"H1": None},
                              NS(bias_tf="D1", zone_tf="H4",
                                 trigger_tf="H1", veto_tf=None,
                                 veto_tf2=None))


def test_mtf12_summarize_and_report_integrity():
    s = mtf12._summarize([{"r_net": 1e308}, {"r_net": 1e308}], 0.12)
    assert np.isfinite(s["total_R"]) and np.isfinite(s["dollar_pnl"])
    preset = TimeframeConfig("D1", "H4", "H1", swing_n=3)
    res = {"preset": {"bias_tf": "D1", "zone_tf": "H4",
                      "trigger_tf": "H1", "swing_n": 3},
           "n_trigger_bars": 10, "evaluated_bars": 5,
           "skipped_gap_out_of_poi": 0, "skipped_bad_stop": 0,
           "veto_blocked": 0, "veto_enabled": True,
           "start_balance": 12.0, "risk_pct": 0.01, "risk_money": 0.12,
           "cost_per_oz": 0.45, "slippage_per_oz": 0.0,
           "summary": {"total_trades": 1, "win_rate": float("nan"),
                       "total_R": float("nan"), "avg_R": float("inf"),
                       "max_drawdown_R": 0.0,
                       "profit_factor": float("nan"),
                       "dollar_pnl": float("nan")}}
    zero = {"total_trades": 0, "wins": 0, "win_rate": 0.0,
            "total_R": 0.0, "avg_R": 0.0, "max_drawdown_R": 0.0,
            "profit_factor": 0.0, "dollar_pnl": 0.0}
    res["feasible_1unit"] = zero
    res["by_direction"] = {"long": zero, "short": zero}
    res["by_half"] = {"first": zero, "second": zero}
    res["by_session"] = {k: zero for k in
                         ("Asia", "London", "Overlap", "NY")}
    res["by_regime"] = {"trend": zero, "range": zero}
    with pytest.raises(ValueError):
        mtf12.format_report(res)
    with pytest.raises(ValueError):
        mtf12.format_report("junk")
    assert preset is not None


def test_mtf12_veto_spacing_tz_evaluated(monkeypatch):
    preset = TimeframeConfig("D1", "H4", "H1", swing_n=3, veto_tf="W1")
    monkeypatch.setattr(mtf12, "evaluate", lambda *a, **k: dict(SIG))
    out = mtf12.run_mtf12_backtest(_mtf_frames(), preset)
    assert out["veto_enabled"] is False       # no W1 frame: not ON
    with pytest.raises(ValueError):
        mtf12.run_mtf12_backtest(_mtf_frames(), preset,
                                 enable_veto="false")
    fr = _mtf_frames()
    fr["H4"] = fr["H4"].tz_localize(None)
    with pytest.raises(ValueError):           # tz mismatch refused
        mtf12.run_mtf12_backtest(fr, preset)
    fr = {"D1": _df(2000, freq="15min"), "H4": _df(5000, freq="5min"),
          "H1": _df(200)}
    with pytest.raises(ValueError):           # mislabelled spacing
        mtf12.run_mtf12_backtest(fr, preset)
    with pytest.raises(ValueError):           # evaluated == 0 refused
        mtf12.run_mtf12_backtest(
            {"D1": _df(30, freq="1D"), "H4": _df(100, freq="4h"),
             "H1": _df(31)}, preset)
    fr = _mtf_frames()
    fr["H1"].iloc[30] = [100.0, 90.0, 110.0, 100.0, 1.0]  # corrupt bar
    with pytest.raises(ValueError):
        mtf12.run_mtf12_backtest(fr, preset)


def test_mtf12_epsilon_pool_band(monkeypatch):
    preset = TimeframeConfig("D1", "H4", "H1", swing_n=3)
    for sig in ({**SIG, "stop": 100 - 1e-9, "target": 90.0},
                {**SIG, "target": 90.0},                 # pool behind
                {**SIG, "zone": {"bottom": 0.001, "top": 1e9,
                                 "level": 5e8}}):       # absurd band
        monkeypatch.setattr(mtf12, "evaluate",
                            lambda *a, _s=sig, **k: dict(_s))
        out = mtf12.run_mtf12_backtest(_mtf_frames(), preset,
                                       cost_per_oz=0.0)
        assert out["trades"] == [], sig


# -------------------------------------------------------- hierarchy
def _hier_frames(n=200):
    frames = mh.build_hierarchy_frames(_df(n), _df(n * 4, freq="15min"))
    frames["M5"] = _df(0, freq="5min")
    return frames


VERDICT = {"allowed": True, "blocked_leg": None, "direction": 1,
           "entry_clock": "M15",
           "session": {"session": "london", "killzone": None},
           "amd_phase": "x", "qm": {"status": "qm_absent"},
           "trigger": "t",
           "zone": {"bottom": 99.0, "top": 101.0, "level": 100.0},
           "stop": 99.0, "target": 110.0}


def test_hierarchy_spacing_tz_geometry_evaluated(monkeypatch):
    monkeypatch.setattr(
        mh, "evaluate_hierarchy",
        lambda *a, **k: {"allowed": False, "blocked_leg": "x",
                         "direction": 0, "session": {}, "qm": {}})
    frames = {"D1": _df(10, freq="1D"), "H4": _df(50, freq="4h"),
              "H1": _df(200, freq="1min"), "M15": _df(800, freq="15min"),
              "M30": _df(400, freq="30min"), "M5": _df(0, freq="5min")}
    with pytest.raises(ValueError):           # H1 frame is 1min bars
        mh.run_hierarchy_backtest(frames)
    f = _hier_frames()
    f["M15"] = f["M15"].tz_localize(None)
    with pytest.raises(ValueError):
        mh.run_hierarchy_backtest(f)
    f = _hier_frames()
    h1 = f["H1"].copy()
    h1.iloc[61] = [100.0, 120.0, 110.0, 115.0, 1.0]   # low > open
    f["H1"] = h1
    with pytest.raises(ValueError):           # impossible geometry
        mh.run_hierarchy_backtest(f)
    with pytest.raises(ValueError):           # evaluated == 0
        mh.run_hierarchy_backtest(_hier_frames(61))


def test_hierarchy_epsilon_pool_band_timeout(monkeypatch):
    f = _hier_frames()
    v = {**VERDICT, "stop": 100 - 1e-9, "target": 90.0,
         "zone": {"bottom": 0.001, "top": 1e9, "level": 5e8}}
    monkeypatch.setattr(mh, "evaluate_hierarchy",
                        lambda *a, **k: dict(v))
    assert mh.run_hierarchy_backtest(f, cost_per_oz=0.0)["trades"] == []
    v = {**VERDICT, "target": 90.0}           # pool behind fill
    monkeypatch.setattr(mh, "evaluate_hierarchy",
                        lambda *a, **k: dict(v))
    assert mh.run_hierarchy_backtest(f)["trades"] == []
    # Truncated timeout near data end is unmeasured, never booked.
    f = _hier_frames()
    for tf in f:
        if len(f[tf]):
            f[tf] = f[tf].assign(low=99.5, high=100.5)
    n = len(f["H1"])

    def late(stack, asof=None, **k):
        if asof == f["H1"].index[n - 6]:
            return dict(VERDICT)
        return {"allowed": False, "blocked_leg": "x", "direction": 0,
                "session": {}, "qm": {}}

    monkeypatch.setattr(mh, "evaluate_hierarchy", late)
    assert mh.run_hierarchy_backtest(f)["trades"] == []


def test_hierarchy_stamps_from_attrs_and_verdict_guard(monkeypatch):
    f = _hier_frames()
    seen = []

    def cap(stack, asof=None, **k):
        seen.append({tf: len(x) for tf, x in stack.frames.items()})
        return {"allowed": False, "blocked_leg": "x", "direction": 0,
                "session": {}, "qm": {}}

    monkeypatch.setattr(mh, "evaluate_hierarchy", cap)
    mh.run_hierarchy_backtest(f)              # attrs carry close stamps
    default_first = seen[0]
    seen.clear()
    mh.run_hierarchy_backtest(f, stamps=mh.PRODUCTION_STAMPS)
    assert default_first == seen[0]
    # Forged verdict shapes never crash the loop.
    for v in ({**VERDICT, "session": "london"},
              {**VERDICT, "qm": None},
              {"allowed": False, "blocked_leg": ["x"], "direction": 0,
               "session": {}, "qm": {}}):
        monkeypatch.setattr(mh, "evaluate_hierarchy",
                            lambda *a, _v=v, **k: dict(_v))
        out = mh.run_hierarchy_backtest(_hier_frames())
        assert isinstance(out["gate_counts"], dict)


# ---------------------------------------------------------- reports
def _anchor(ret, pf, avg, window=W):
    return _vr(ret, 10.0, trades=199, n_signals=199, window=window,
               book=_book(ret, pf=pf, avg=avg, trades=199, wins=100))


def test_features_report_completeness_and_anchor():
    base = _cr(18.17, 0.1, trades=199, n=199, n_signals=199,
               book=_book(18.17, pf=1.16, avg=0.1, trades=199,
                          wins=100))
    fams = {fam: _cr() for fam in FAMILIES}
    r = AblationResult(bars=300, start=W[0], end=W[1],
                       years=12.458 / 365.25,
                       peers_available={"silver": True,
                                        "dollar": False},
                       base=base, families=fams, all_features=_cr())
    text = build_features_report(r)
    assert "| relstr |" in text and "UNAVAILABLE" in text
    r.families = {}
    with pytest.raises(ValueError):           # families omitted
        build_features_report(r)
    r.families = fams
    r.base = _cr(-50.0, -0.1, trades=3, n=3, n_signals=3,
                 book=_book(-50.0, pf=0.5, avg=-0.1, trades=3, wins=1))
    with pytest.raises(ValueError):           # anchor drift
        build_features_report(r)
    with pytest.raises(ValueError):
        build_features_report("junk")


def test_context_aoc_report_peers_anchors_diag():
    wk = window_key(_df())
    results = {"phase2": _anchor(18.17, 1.16, 0.1, window=wk),
               "combo_a": _anchor(25.62, 1.22, 0.15, window=wk),
               "full_stack": _vr(window=wk)}
    for name in context_ablation.ADDITIONS:
        results[name] = _vr(window=wk)
    text = context_ablation.build_context_report(
        results, _df(), {"silver": False, "dollar": False})
    assert "UNAVAILABLE" in text
    drift = dict(results, phase2=_anchor(-50.0, 0.5, -0.1, window=wk))
    with pytest.raises(ValueError):
        context_ablation.build_context_report(
            drift, _df(), {"silver": True, "dollar": True})
    bundle = {"results": {"phase2": _anchor(18.17, 1.16, 0.1, window=wk),
                          "combo_a": _anchor(25.62, 1.22, 0.15, window=wk),
                          "aoc": _vr(window=wk),
                          "patterns_ctx": _vr(window=wk),
                          "patterns_ctx+aoc": _vr(window=wk)},
              "diag": {"aoc_gate_hits": 1, "n_signals": 250,
                       "patterns_gate_hits": 999999,
                       "patterns_n_signals": 250},
              "peers_available": {"silver": False, "dollar": True}}
    with pytest.raises(ValueError):           # patterns hits unchecked
        aoc_ablation.build_aoc_report(bundle, _df())
    bundle["diag"]["patterns_gate_hits"] = 2
    text = aoc_ablation.build_aoc_report(bundle, _df())
    assert "UNAVAILABLE" in text
    bundle["results"]["phase2"] = _anchor(-50.0, 0.5, -0.1, window=wk)
    with pytest.raises(ValueError):           # anchor drift
        aoc_ablation.build_aoc_report(bundle, _df())
