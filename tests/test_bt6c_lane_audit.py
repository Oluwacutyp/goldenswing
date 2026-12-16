"""bt6 slice C audit: ablation/aoc/context/family/mtf12/mtf_hierarchy/
mtf_data/exness12 degenerate seams.  Failing-first: legacy window
identity, forged sharpe/anchor params, disjoint peers, lying
containers, forged TP legs, respelled duplicates, stamp forgery
(future HTF in stack), partial HTF buckets, veto without a frame,
evaluated==0 as a result and forged reports must fail closed."""
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import (
    ablation,
    aoc_ablation,
    context_ablation,
    exness12,
    mtf12,
    mtf_data,
)
from goldenswing.backtest import mtf_hierarchy as mh
from goldenswing.backtest.ablation import (
    AblationResult,
    ConfigResult,
    build_features_report,
    check_anchor,
    check_peers,
    check_states,
    peers_available,
    verdict_for,
    window_key,
)
from goldenswing.backtest.family_measurement import (
    measure_outcome,
    summarize_family,
)
from goldenswing.backtest.validation import ValResult
from goldenswing.features import FAMILIES
from goldenswing.live.multitf import TimeframeConfig

W = ("2026-01-01 00:00:00+00:00", "2026-01-13 11:00:00+00:00", 300,
     "d" * 64)


def _df(n=300, start="2026-01-01", freq="1h", price=100.0):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price, "volume": 1.0}, index=idx)


def _book(ret=5.0, pf=1.2, avg=0.1, trades=200):
    return {"trades": trades, "win_rate": 100.0 * (trades // 2) / trades,
            "pf": pf, "return_pct": ret, "max_dd_pct": 10.0,
            "sharpe": 1.0 if avg > 0 else 0.0, "avg_r": avg,
            "avg_hold": 5.0}


def _shadow(avg=0.1, n=200):
    return {"n": n, "win_rate": 100.0 * (n // 2) / n, "avg_r": avg,
            "pf": 1.2 if avg > 0 else 1.0}


def _cr(ret=5.0, avg=0.1, trades=200, window=W, n_signals=200, book=None):
    return ConfigResult(
        name="x", n_signals=n_signals,
        book60=book if book is not None else _book(ret, avg=avg,
                                                   trades=trades),
        book50=_book(ret, avg=avg, trades=trades),
        shadow=_shadow(avg, trades), shadow60=_shadow(avg, trades),
        window=window)


def _vr(ret=25.0, pf=1.22, avg=0.1, trades=199, window=W):
    return ValResult(
        name="x", n_signals=trades, book60=_book(ret, pf, avg, trades),
        book50=_book(ret, pf, avg, trades),
        shadow60=_shadow(avg, trades), window=window)


# ------------------------------------------------------- window identity
def test_legacy_or_junk_window_unmeasured():
    base = _cr(0.0, 0.0, book=_book(0.0, pf=1.0, avg=0.0))
    # Legacy 3-tuple (no price digest): same clock, unknown prices —
    # a cross-instrument comparison must not verdict.
    legacy = ("2026-01-01 00:00:00+00:00",
              "2026-01-13 11:00:00+00:00", 300)
    assert verdict_for(_cr(0.0, 0.0, window=legacy,
                           book=_book(0.0, pf=1.0, avg=0.0)),
                       _cr(window=legacy)) == "UNMEASURED"
    for junk in (W[:3] + ("",), W[:3] + ("not-hex!",),
                 ("b", "a", 300, "d" * 64),          # end before start
                 W[:2] + (1, "d" * 64)):             # bars < counts
        assert verdict_for(_cr(0.0, 0.0, window=junk,
                               book=_book(0.0, pf=1.0, avg=0.0)),
                           _cr(window=junk)) == "UNMEASURED", junk
    assert verdict_for(base, _cr()) == "ADDS"        # clean still works


def test_sharpe_and_anchor_params_forged():
    base = _cr(0.0, 0.0, book=_book(0.0, pf=1.0, avg=0.0))
    for bad in ({"sharpe": float("nan")}, {"sharpe": float("inf")},
                {"avg_hold": float("nan")}, {"avg_hold": -1.0}):
        assert verdict_for(base, _cr(book=_book() | bad)) == "UNMEASURED"
    anchor = _cr(18.17, 0.08, trades=199, n_signals=199,
                 book=_book(18.17, pf=1.16, avg=0.08, trades=199))
    check_anchor(anchor, 18.17, 1.16)                # clean anchor
    for args in ((float("nan"), 1.16), (18.17, float("nan")),
                 (18.17, -1.0), (-101.0, 1.16)):
        with pytest.raises(ValueError):              # NaN params passed
            check_anchor(anchor, *args)
    with pytest.raises(ValueError):
        check_anchor(anchor, 18.17, 1.16, trades=True)


# ------------------------------------------------------------ peers
def test_peers_disjoint_sparse_naive_unavailable():
    df = _df(300)
    future = _df(200, start="2030-01-01")            # no overlap at all
    sparse = _df(101, freq="30D")                    # not an H1 peer tape
    naive = _df(200)
    naive.index = naive.index.tz_localize(None)      # tz mismatch
    for peer in (future, sparse, naive):
        assert peers_available({"silver": peer}, df)["silver"] is False
    assert peers_available({"silver": _df(200)}, df)["silver"] is True

    class LyingDict(dict):                           # get() lies, [] raises
        def get(self, k, d=None):
            return _df(200) if k == "silver" else None

    assert peers_available(LyingDict(), df) == {
        "silver": False, "dollar": False}            # never a crash
    check_peers(LyingDict())                         # empty snapshot: ok


def test_check_states_lying_timestamp_and_atr():
    from goldenswing.reader.reader import MarketReader
    df = _df()
    states = MarketReader().read(df)
    check_states(df, states)

    class Eq:                                        # __eq__ always True
        def __eq__(self, other):
            return True

        __hash__ = object.__hash__

    states[10].timestamp = Eq()
    with pytest.raises(ValueError):
        check_states(df, states)
    states = MarketReader().read(df)
    states[10].atr = float("nan")
    with pytest.raises(ValueError):
        check_states(df, states)


# ------------------------------------------------------- report identity
def _features_result():
    base = _cr(18.17, 0.08, trades=199, n_signals=199,
               book=_book(18.17, pf=1.16, avg=0.08, trades=199))
    fams = {fam: _cr() for fam in FAMILIES}
    return AblationResult(
        bars=300, start=W[0], end=W[1], years=12.458 / 365.25,
        peers_available={"silver": True, "dollar": False},
        base=base, families=fams, all_features=_cr())


def test_features_report_identity_and_window_tie():
    r = _features_result()
    assert "| relstr |" in build_features_report(r)
    r.bars, r.start, r.years = 999999, "1900", 99.0   # header lies
    with pytest.raises(ValueError):
        build_features_report(r)
    r = _features_result()
    r.families = {fam: r.base for fam in FAMILIES}   # same object x N
    r.all_features = r.base
    with pytest.raises(ValueError):
        build_features_report(r)
    r = _features_result()
    r.families["relstr"] = _cr(window=W[:2] + (300, "e" * 64))
    with pytest.raises(ValueError):                  # other data's row
        build_features_report(r)


def test_context_aoc_report_identity_and_df_tie():
    df = _df(300)
    wk = window_key(df)
    results = {"phase2": _vr(18.17, 1.16, 0.08, window=wk),
               "combo_a": _vr(25.62, 1.22, 0.1, window=wk),
               "full_stack": _vr(window=wk)}
    for name in context_ablation.ADDITIONS:
        results[name] = _vr(window=wk)
    text = context_ablation.build_context_report(
        results, df, {"silver": False, "dollar": False})
    assert "UNAVAILABLE" in text
    dup = dict(results, full_stack=results["combo_a"])
    with pytest.raises(ValueError):                  # duplicate config
        context_ablation.build_context_report(dup, df, {})
    with pytest.raises(ValueError):                  # df is not the window
        context_ablation.build_context_report(results, _df(10), {})
    bundle = {"results": {"phase2": _vr(18.17, 1.16, 0.08, window=wk),
                          "combo_a": _vr(25.62, 1.22, 0.1, window=wk),
                          "aoc": _vr(window=wk),
                          "patterns_ctx": _vr(window=wk),
                          "patterns_ctx+aoc": _vr(window=wk)},
              "diag": {"aoc_gate_hits": 1, "n_signals": 3,
                       "patterns_gate_hits": 2,
                       "patterns_n_signals": 3},
              "peers_available": {"silver": False, "dollar": True}}
    with pytest.raises(ValueError):
        # diag emitted count below the config's own signal count
        aoc_ablation.build_aoc_report(bundle, df)
    bundle["diag"].update(n_signals=250, patterns_n_signals=250)
    assert "UNAVAILABLE" in aoc_ablation.build_aoc_report(bundle, df)


# ------------------------------------------------------------- family
def _measure(**kw):
    df = _df(5)
    df["high"] = kw.pop("highs", [101, 110, 110, 110, 110])
    sig = NS(index=0, direction=1, invalidation=99.0, atr=1.0,
             targets=[105.0, 108.0],
             timestamp=kw.pop("timestamp", df.index[0]))
    oc = NS(signal=sig, entry_index=1, exit_index=2,
            exit_reason=kw.pop("reason", "target"),
            r_net=kw.pop("r", 1.0),
            tp1_taken=kw.pop("tp1", False),
            tp2_taken=kw.pop("tp2", False), **kw)
    return measure_outcome(df, NS(outcome=oc, playbook="p"))


def test_family_forged_leg_and_identity():
    assert _measure() is not None
    # Banked-leg flag corroborated only by a forged leg price a tick
    # past the fill (planned TP1 at 105 never touched).
    assert _measure(highs=[101] * 5, reason="timeout", r=0.0, tp1=True,
                    tp1_price=100.001) is None
    assert _measure(tp1=True, tp1_price=105.0) is not None
    # Signal stamp from another window / junk playbook identity.
    assert _measure(timestamp=pd.Timestamp("2030-01-01",
                                           tz="UTC")) is None
    df = _df(5)
    sig = NS(index=0, direction=1, invalidation=99.0, atr=1.0,
             targets=[105.0])
    oc = NS(signal=sig, entry_index=1, exit_index=2,
            exit_reason="target", r_net=1.0, tp1_taken=False,
            tp2_taken=False)
    assert measure_outcome(df, NS(outcome=oc, playbook=None)) is None
    assert measure_outcome(df, NS(outcome=oc, playbook="  ")) is None


def test_summarize_family_identity_required():
    row = {"playbook": "p", "signal_index": 1, "entry_index": 2,
           "exit_index": 3, "exit_reason": "target", "risk": 1.25,
           "mfe_r": 2.0, "mae_r": 0.5, "realized_r": 1.0,
           "potential_r": 2.0, "tp1_reached": True,
           "tp2_reached": False}
    assert summarize_family([row])["n"] == 1
    assert summarize_family([dict(row), dict(row)])["n"] == 1
    # Respelled duplicate (case/space) is one trade, not two.
    assert summarize_family(
        [dict(row), dict(row, playbook=" P ")])["n"] == 1
    no_id = {k: v for k, v in row.items()
             if k not in ("playbook", "signal_index", "entry_index")}
    assert summarize_family([no_id, dict(no_id)])["n"] == 0
    for bad in (dict(row, signal_index="1"), dict(row, entry_index=5),
                dict(row, exit_index=1), dict(row, risk=1e-12),
                dict(row, exit_reason="moon")):
        assert summarize_family([bad])["n"] == 0, bad


# --------------------------------------------------------------- mtf12
def _mtf_frames(n=200):
    return {"D1": _df(30, freq="1D"), "H4": _df(100, freq="4h"),
            "H1": _df(n)}


def test_mtf12_stamp_forgery_and_spacing():
    preset = TimeframeConfig("D1", "H4", "H1", swing_n=3)
    frames = _mtf_frames()
    frames["H4"].attrs["stamp"] = "close"   # native open bars, relabelled
    built = mtf12.build_tf_frames(frames, preset)
    # Supplied frames are native/open-stamped by provenance: the forged
    # close stamp (future HTF bar in the stack) is not honoured.
    assert built["H4"].attrs["stamp"] == "open"
    pos = mtf12._closed_pos(built["H4"], built["H4"].index[10],
                            pd.Timedelta(hours=4))
    assert pos == 10                        # bar 10 not yet closed
    # 66-minute bars are not H1 however regular.
    idx = pd.date_range("2026-01-01", periods=100, freq="66min",
                        tz="UTC")
    f66 = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0,
                        "close": 100.0}, index=idx)
    assert mtf12._spacing_ok(f66, "H1") is False
    assert mtf_data._spacing_proves(f66, "H1") is False
    with pytest.raises(ValueError):         # respelled instrument
        mtf_data.fetch_oanda_range("XAUUSD", "H1",
                                   "2026-01-01", "2026-01-02")


def test_mtf12_partial_bucket_and_summarize_dup():
    src = _df(8, freq="15min").iloc[[0, 1, 4, 5, 6, 7]]   # 2/4 then 4/4
    out = mtf12.resample_bars(src, "H1")
    assert len(out) == 1                    # half bucket is not an H1 bar
    trade = {"r_net": 1.0, "signal_index": 10, "entry_index": 11}
    assert mtf12._summarize([trade, trade], 0.12)["total_trades"] == 1
    assert mtf12._summarize(
        [dict(trade), dict(trade)], 0.12)["total_trades"] == 1


def _zero_summary():
    return {"total_trades": 0, "wins": 0, "win_rate": 0.0,
            "total_R": 0.0, "avg_R": 0.0, "max_drawdown_R": 0.0,
            "profit_factor": 0.0, "dollar_pnl": 0.0}


def _mtf_result():
    z = _zero_summary()
    return {"preset": {"bias_tf": "D1", "zone_tf": "H4",
                       "trigger_tf": "H1", "swing_n": 3},
            "n_trigger_bars": 200, "evaluated_bars": 100,
            "skipped_gap_out_of_poi": 0, "skipped_bad_stop": 0,
            "veto_blocked": 0, "veto_enabled": False,
            "veto_available": False,
            "start_balance": 12.0, "risk_pct": 0.01, "risk_money": 0.12,
            "cost_per_oz": 0.45, "slippage_per_oz": 0.0,
            "summary": dict(z), "feasible_1unit": dict(z),
            "by_direction": {"long": dict(z), "short": dict(z)},
            "by_half": {"first": dict(z), "second": dict(z)},
            "by_session": {k: dict(z) for k in
                           ("Asia", "London", "Overlap", "NY")},
            "by_regime": {"trend": dict(z), "range": dict(z)}}


def test_mtf12_report_evaluated_veto_forgery():
    assert "veto OFF" in mtf12.format_report(_mtf_result())
    for mutate in (
            lambda r: r.update(evaluated_bars=0),
            lambda r: r.pop("veto_enabled"),        # absent != ON
            lambda r: r.update(risk_money=999.0),   # != balance x pct
            lambda r: r["preset"].update(swing_n="x"),
            lambda r: r["summary"].update(total_trades=999),
            lambda r: r["summary"].update(wins=999)):
        res = _mtf_result()
        mutate(res)
        with pytest.raises(ValueError):
            mtf12.format_report(res)


def test_mtf12_veto_frame_too_short():
    preset = TimeframeConfig("D1", "H4", "H1", swing_n=3, veto_tf="W1")
    frames = _mtf_frames()
    frames["W1"] = _df(2, freq="7D")        # cannot judge a veto
    out = mtf12.run_mtf12_backtest(frames, preset)
    assert out["veto_enabled"] is False
    assert out["veto_available"] is False


# ----------------------------------------------------------- hierarchy
def _hier_frames(n=200):
    frames = mh.build_hierarchy_frames(_df(n), _df(n * 4, freq="15min"))
    frames["M5"] = _df(0, freq="5min")
    return frames


def test_hierarchy_native_stamp_forgery():
    h1, m15 = _df(200), _df(800, freq="15min")
    h1.attrs["stamp"] = "close"             # native bars relabelled
    m15.attrs["stamp"] = "close"
    frames = mh.build_hierarchy_frames(h1, m15)
    assert frames["H1"].attrs["stamp"] == "open"
    assert frames["M15"].attrs["stamp"] == "open"
    assert frames["H4"].attrs["stamp"] == "close"   # resampled: honest


def test_hierarchy_report_forgery():
    z = _zero_summary()
    res = {"hierarchy": "x", "swing_n": 3, "veto_enabled": False,
           "n_h1_bars": 200, "evaluated_bars": 100,
           "skipped_gap_out_of_poi": 0, "skipped_bad_stop": 0,
           "start_balance": 12.0, "risk_pct": 0.01, "risk_money": 0.12,
           "cost_per_oz": 0.45, "summary": dict(z),
           "feasible_1unit": dict(z), "qm_confirmed": dict(z),
           "candle_confirmed": dict(z),
           "gate_counts": {"x": 100}, "gate_block_rate": {"x": 100.0},
           "by_entry_clock": {"M15": dict(z), "M30": dict(z)},
           "by_direction": {"long": dict(z), "short": dict(z)}}
    assert "evaluated: 100" in mh.format_report(res)
    for mutate in (
            lambda r: r.update(evaluated_bars=0),
            lambda r: r.update(veto_enabled=True),
            lambda r: r.update(gate_counts={"x": 999}),
            lambda r: r.update(gate_block_rate={"x": 9999.0}),
            lambda r: r["by_entry_clock"].pop("M30"),
            lambda r: r.update(start_balance=float("nan")),
            lambda r: r["summary"].update(total_trades=999)):
        bad = {**res, "summary": dict(z),
               "by_entry_clock": {"M15": dict(z), "M30": dict(z)}}
        mutate(bad)
        with pytest.raises(ValueError):
            mh.format_report(bad)


# -------------------------------------------------------------- exness
def test_exness_evaluated_veto_frames_flags():
    preset = TimeframeConfig("D1", "H4", "H1", swing_n=3, veto_tf="W1")
    with pytest.raises(ValueError):         # evaluated == 0 is no result
        exness12.run_exness_backtest(_mtf_frames(20), preset)
    out = exness12.run_exness_backtest(_mtf_frames(), preset)
    assert out["veto_enabled"] is False     # no W1 frame: never ON
    assert out["veto_available"] is False
    assert "Hard veto:** OFF" in exness12.format_report(out)
    for kwargs in ({"enable_veto": "false"}, {"reset_on_blowup": "false"},
                   {"godce_filter": "false"}):
        with pytest.raises(ValueError):
            exness12.run_exness_backtest(_mtf_frames(), preset, **kwargs)
    frames = _mtf_frames()
    frames["D1"] = _df(2000, freq="15min")  # mislabelled bias clock
    with pytest.raises(ValueError):
        exness12.run_exness_backtest(frames, preset)
    frames = _mtf_frames()
    frames["D1"].iloc[5] = [np.inf] * 5     # corrupt bias bar
    with pytest.raises(ValueError):
        exness12.run_exness_backtest(frames, preset)
    # Unlimited leverage spellings that are not unlimited are refused;
    # None is the documented unlimited and must not crash the result.
    for junk in ("-inf", "1e400", "1:2000:3000"):
        with pytest.raises(ValueError):
            exness12.parse_leverage(junk)
    out = exness12.run_exness_backtest(_mtf_frames(), preset,
                                       leverage=None)
    assert out["leverage"] == float("inf")


def test_exness_summarize_and_report_forgery():
    s = exness12._summarize_dollar(
        [{"pnl_net": 1e308, "exit_reason": "target"}] * 2)
    assert np.isfinite(s["total_pnl"]) and s["total_trades"] == 0
    trade = {"pnl_net": 1.0, "exit_reason": "target",
             "signal_index": 1, "entry_index": 2}
    assert exness12._summarize_dollar(
        [trade, dict(trade)])["total_trades"] == 1
    preset = TimeframeConfig("D1", "H4", "H1", swing_n=3)
    out = exness12.run_exness_backtest(_mtf_frames(), preset)
    for mutate in (lambda r: r.update(evaluated_bars=0),
                   lambda r: r.pop("veto_enabled"),
                   lambda r: r.update(final_balance=float("nan")),
                   lambda r: r.update(growth_multiple=999.0),
                   lambda r: r["summary"].update(total_trades=999)):
        bad = dict(out)
        bad["summary"] = dict(out["summary"])
        mutate(bad)
        with pytest.raises(ValueError):
            exness12.format_report(bad)


# ------------------------------------------------- composed rehearsal
def test_composed_synthetic_rehearsal():
    """Real-shaped synthetic tape through every engine: results are
    measured (evaluated > 0), veto labels honest, reports render,
    and caller frames are not mutated."""
    rng = np.random.default_rng(7)
    n = 600
    close = 4000.0 + np.cumsum(rng.normal(0, 2.0, n))
    idx = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    h1 = pd.DataFrame(
        {"open": close, "high": close + 1.5, "low": close - 1.5,
         "close": close, "volume": 10.0}, index=idx)
    m15 = mtf12.resample_bars(
        pd.DataFrame(
            {"open": np.repeat(close, 4), "high": np.repeat(close, 4) + 1,
             "low": np.repeat(close, 4) - 1,
             "close": np.repeat(close, 4), "volume": 1.0},
            index=pd.date_range("2026-01-01", periods=n * 4,
                                freq="15min", tz="UTC")), "M15")
    m15.attrs["stamp"] = "open"
    snap = h1.copy(deep=True)
    preset = TimeframeConfig("D1", "H4", "H1", swing_n=3, veto_tf="W1")
    frames = mtf12.build_tf_frames({"H1": h1}, preset)
    out = mtf12.run_mtf12_backtest(frames, preset)
    assert out["evaluated_bars"] > 0 and out["veto_enabled"] is False
    assert "evaluated:" in mtf12.format_report(out)
    ex = exness12.run_exness_backtest(frames, preset)
    assert ex["evaluated_bars"] > 0 and ex["veto_enabled"] is False
    assert "Exness" in exness12.format_report(ex)
    hier = mh.build_hierarchy_frames(h1, _df(n * 4, freq="15min",
                                             price=4000.0))
    hier["M5"] = _df(0, freq="5min")
    hout = mh.run_hierarchy_backtest(hier)
    assert hout["evaluated_bars"] > 0
    assert "evaluated:" in mh.format_report(hout)
    assert h1.equals(snap)                  # caller frame untouched
    assert ablation.peers_available(
        {"silver": _df(200, price=30.0)}, h1)["silver"] is True
    assert m15 is not None
