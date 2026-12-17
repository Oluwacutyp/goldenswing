"""bt9 slice B audit: backtest metrics/statistics/reporting.

Failing-first seams: drawdown must follow trade chronology, not
list order; type-dressed/respelled duplicate trades count once;
a junk first copy must not poison dedupe; lying containers read
as stored; zero-R trades beside wins (PF inf) must pass the
report checker that _summarize feeds; forged aggregates (extra
keys, missing wins, impossible drawdown/PF geometry, slices
that do not partition the book, secret-shaped labels) refuse;
research metrics bundles must be internally coherent and
render only revalidated plain values.  Honest composed runs
must still report."""
import copy
from datetime import datetime, timedelta, timezone

import pytest

from goldenswing.backtest import exness12, mtf12, real_trader
from goldenswing.backtest import mtf_hierarchy as mh
from goldenswing.backtest.family_measurement import summarize_family
from goldenswing.backtest.harness import (
    BacktestResult,
    _check_book_dict,
    _check_slice_dict,
    build_report,
)
from goldenswing.research.harness.metrics import BacktestMetrics, compute_backtest
from goldenswing.research.harness.samples import ExecutionAssumptions, TradeSample

SECRET = "sk-live-" + "A" * 24


def _summ(n=10, wins=5, total=5.0, pf=2.0, dd=1.0):
    return {"total_trades": n, "wins": wins,
            "win_rate": 100.0 * wins / n if n else 0.0,
            "total_R": total, "avg_R": total / n if n else 0.0,
            "max_drawdown_R": dd, "profit_factor": pf,
            "dollar_pnl": total * 0.12}


ZERO = _summ(0, 0, 0.0, 0.0, 0.0)


class _LyingList(list):
    def __iter__(self):
        return iter([{"signal_index": 0, "entry_index": 1,
                      "r_net": 5.0}])


# ------------------------------------------------------- mtf12 summarize
def test_summarize_drawdown_is_chronological_not_list_order():
    rs = [5.0, -4.0, 5.0, -4.0]
    trades = [{"signal_index": 2 * i, "entry_index": 2 * i + 1,
               "exit_index": 2 * i + 2, "r_net": r}
              for i, r in enumerate(rs)]
    chrono = mtf12._summarize(trades, 0.12)
    clustered = [trades[0], trades[2], trades[1], trades[3]]
    shuffled = mtf12._summarize(clustered, 0.12)
    assert chrono["max_drawdown_R"] == 4.0
    assert shuffled == chrono          # same book, same metrics


def test_summarize_duplicate_identity_type_dress_and_respelling():
    one = {"signal_index": 0, "entry_index": 1, "r_net": 1.0}
    dressed = {"signal_index": 0.0, "entry_index": 1.0,
               "r_net": 1.0}
    assert mtf12._summarize([one, dressed], 0.12)["total_trades"] == 1
    assert mtf12._summarize(
        [{"r_net": 1}, {"r_net": 1.0}], 0.12)["total_trades"] == 1
    homoglyph = {"r_net": 1.0, "r_nеt": 999.0}   # Cyrillic e
    assert mtf12._summarize(
        [{"r_net": 1.0}, homoglyph], 0.12)["total_trades"] == 1
    # A lying list yields trades it does not store: read stored.
    stored = [{"signal_index": 0, "entry_index": 1, "r_net": 1.0}]
    assert mtf12._summarize(
        _LyingList(stored), 0.12)["total_R"] == 1.0


def test_summarize_junk_first_copy_does_not_poison_dedupe():
    junk = {"signal_index": 0, "entry_index": 1,
            "r_net": float("nan")}
    honest = {"signal_index": 0, "entry_index": 1, "r_net": 1.0}
    assert mtf12._summarize([junk, honest], 0.12)["total_R"] == 1.0
    assert mtf12._summarize([honest, junk], 0.12)["total_R"] == 1.0


def test_zero_r_beside_wins_pf_inf_passes_own_checker():
    s = mtf12._summarize(
        [{"signal_index": 0, "entry_index": 1, "r_net": 1.0},
         {"signal_index": 2, "entry_index": 3, "r_net": 0.0}], 0.12)
    assert s["profit_factor"] == float("inf") and s["wins"] == 1
    mtf12._check_summary(s, 0.12)      # composed: must not refuse
    assert "inf" in mtf12._row("ALL", s)
    # ...but a forged inf-PF slice with no zero-R accounting and
    # losses it could be hiding still refuses (bt8b).
    with pytest.raises(ValueError):
        mtf12._check_summary(_summ(pf=float("inf")), 0.12)


def test_check_summary_forged_geometry_refused():
    mtf12._check_summary(_summ(), 0.12)
    forged = []
    extra = _summ(); extra[SECRET] = 1.0; forged.append(extra)
    no_wins = _summ(); del no_wins["wins"]; forged.append(no_wins)
    granular = _summ(n=3, wins=1, total=1.5)
    granular["win_rate"] = 50.0; forged.append(granular)
    forged.append(_summ(wins=0, total=-5.0, pf=0.0, dd=0.0))
    forged.append(_summ(wins=10, total=5.0, pf=float("inf"), dd=2.0))
    forged.append(_summ(n=0, wins=0, total=0.0, pf=0.0, dd=999.0))
    # PF a hair above 1 on a huge total implies gross wins far
    # beyond wins x MAX_R: impossible geometry.
    forged.append(_summ(total=5e6, pf=1.0000001, dd=1.0))
    # Drawdown beyond the gross loss PF/total imply.
    forged.append(_summ(total=5.0, pf=2.0, dd=999.0))
    for s in forged:
        with pytest.raises(ValueError):
            mtf12._check_summary(s, 0.12)


def _mtf12_result():
    return {
        "preset": {"bias_tf": "D1", "zone_tf": "H4",
                   "trigger_tf": "H1", "swing_n": 1},
        "n_trigger_bars": 200, "evaluated_bars": 100,
        "skipped_gap_out_of_poi": 0, "skipped_bad_stop": 0,
        "veto_blocked": 0, "veto_enabled": False,
        "veto_available": False, "start_balance": 12.0,
        "risk_pct": 0.01, "risk_money": 0.12, "cost_per_oz": 0.45,
        "slippage_per_oz": 0.0, "summary": _summ(),
        "feasible_1unit": dict(ZERO),
        "by_direction": {"long": _summ(), "short": dict(ZERO)},
        "by_half": {"first": _summ(), "second": dict(ZERO)},
        "by_session": {k: (_summ() if k == "Asia" else dict(ZERO))
                       for k in ("Asia", "London", "Overlap", "NY")},
        "by_regime": {"trend": _summ(), "range": dict(ZERO)}}


def test_mtf12_report_slices_must_partition_the_book():
    assert "ALL" in mtf12.format_report(_mtf12_result())
    bad = _mtf12_result()   # counts partition, total_R does not
    bad["by_direction"] = {
        "long": _summ(5, 1, -5.0, pf=0.2),
        "short": _summ(5, 1, -5.0, pf=0.2)}
    with pytest.raises(ValueError):
        mtf12.format_report(bad)
    bad = _mtf12_result()   # wins do not partition
    bad["by_half"] = {"first": _summ(10, 9, 5.0), "second": dict(ZERO)}
    with pytest.raises(ValueError):
        mtf12.format_report(bad)
    bad = _mtf12_result()   # feasible subset with more wins than the book
    bad["feasible_1unit"] = _summ(6, 6, 50.0, pf=float("inf"), dd=0.0)
    with pytest.raises(ValueError):
        mtf12.format_report(bad)


# ------------------------------------------------------------ hierarchy
def _hier_result():
    return {"hierarchy": "D1 bias -> H4 zones -> H1 trigger",
            "swing_n": 3, "veto_enabled": False, "n_h1_bars": 200,
            "evaluated_bars": 100, "skipped_gap_out_of_poi": 0,
            "skipped_bad_stop": 0, "start_balance": 12.0,
            "risk_pct": 0.01, "risk_money": 0.12, "cost_per_oz": 0.45,
            "summary": _summ(), "feasible_1unit": dict(ZERO),
            "qm_confirmed": dict(ZERO), "qm_confirmed_trades": 0,
            "candle_confirmed": dict(ZERO),
            "candle_confirmed_trades": 0,
            "gate_counts": {"passed": 100},
            "gate_block_rate": {"passed": 100.0},
            "by_entry_clock": {"M15": _summ(), "M30": dict(ZERO)},
            "by_direction": {"long": _summ(), "short": dict(ZERO)}}


def test_hierarchy_report_partition_and_secret_labels():
    assert "ALL" in mh.format_report(_hier_result())
    bad = _hier_result()
    bad["by_direction"] = {"long": _summ(5, 1, -5.0, pf=0.2),
                           "short": _summ(5, 1, -5.0, pf=0.2)}
    with pytest.raises(ValueError):
        mh.format_report(bad)
    for mutate in (
            lambda r: r.update(hierarchy=SECRET),
            lambda r: r.update(gate_counts={SECRET: 100},
                               gate_block_rate={SECRET: 100.0})):
        bad = _hier_result()
        mutate(bad)
        with pytest.raises(ValueError):
            mh.format_report(bad)


# --------------------------------------------------------------- exness
def test_exness_summarize_dedupe_order_and_junk_first():
    dup = [{"pnl_net": 10.0}, {"pnl_net": 10.0}]
    assert exness12._summarize_dollar(dup)["total_trades"] == 1
    junk = {"signal_index": 0, "entry_index": 1,
            "pnl_net": float("nan")}
    honest = {"signal_index": 0, "entry_index": 1, "pnl_net": 10.0}
    assert exness12._summarize_dollar(
        [junk, honest])["total_pnl"] == 10.0
    rs = [50.0, -40.0, 50.0, -40.0]
    trades = [{"signal_index": 2 * i, "entry_index": 2 * i + 1,
               "exit_index": 2 * i + 2, "pnl_net": r}
              for i, r in enumerate(rs)]
    chrono = exness12._summarize_dollar(trades)
    clustered = [trades[0], trades[2], trades[1], trades[3]]
    assert exness12._summarize_dollar(clustered) == chrono
    assert chrono["max_drawdown_dollar"] == 40.0


def test_exness_check_dollar_summary_bounds_and_dd():
    honest = exness12._summarize_dollar(
        [{"signal_index": 0, "entry_index": 1, "pnl_net": 9.8}])
    exness12._check_dollar_summary(honest)
    huge = dict(honest, total_pnl=1e308, avg_pnl=1e308,
                avg_win=1e308, max_drawdown_dollar=999.0)
    with pytest.raises(ValueError):
        exness12._check_dollar_summary(huge)
    dd_forged = {"total_trades": 2, "wins": 0, "win_rate": 0.0,
                 "total_pnl": -10.0, "avg_pnl": -5.0, "avg_win": 0.0,
                 "avg_loss": -5.0, "profit_factor": 0.0,
                 "max_drawdown_dollar": 0.0, "moves_caught": 0}
    with pytest.raises(ValueError):
        exness12._check_dollar_summary(dd_forged)


def _exness_result():
    trade = {"signal_index": 0, "entry_index": 1, "exit_index": 2,
             "exit_reason": "target", "direction": 1, "entry": 100.0,
             "stop": 90.0, "target": 110.0, "exit_price": 110.0,
             "pnl_net": 9.8, "balance_before": 12.0,
             "balance_after": 21.8, "killzone": "Asia",
             "session": "Asia", "is_blowup": False}
    summary = exness12._summarize_dollar([trade])
    zero = exness12._summarize_dollar([])
    return {
        "preset": {"bias_tf": "D1", "zone_tf": "H4",
                   "trigger_tf": "M15", "swing_n": 2},
        "engine": "exness12_timing_v1", "variant": "base",
        "godce_filter": False, "start_balance": 12.0,
        "final_balance": 21.8, "growth_multiple": 21.8 / 12.0,
        "peak_balance": 21.8, "max_drawdown_dollar": 0.0,
        "leverage": 2000.0, "lot_oz": 1.0, "spread_per_oz": 0.2,
        "commission_per_trade": 0.0, "slippage_per_oz": 0.0,
        "n_trigger_bars": 100, "evaluated_bars": 50, "rejects": {},
        "veto_blocked": 0, "veto_enabled": False,
        "veto_available": False, "veto_blocked_by_direction": {},
        "blocked_trades": [], "blocked_summary": dict(zero),
        "blocked_by_direction": {"long": dict(zero),
                                 "short": dict(zero)},
        "blocked_blowups": 0, "trades": [trade],
        "equity_curve": [12.0, 21.8], "summary": summary,
        "blowups": 0, "cannot_open": False,
        "by_killzone": {k: (dict(summary) if k == "Asia"
                            else dict(zero))
                        for k in ("Asia", "London KZ", "NY KZ",
                                  "Off-KZ")},
        "by_session": {k: (dict(summary) if k == "Asia"
                           else dict(zero))
                       for k in ("Asia", "London", "Overlap", "NY")},
        "by_direction": {"long": dict(summary), "short": dict(zero)}}


def test_exness_report_secret_rejects_engine_and_cannot_open():
    assert "Exness" in exness12.format_report(_exness_result())
    for mutate in (
            lambda r: r.update(rejects={SECRET + "\n## FORGED": 3}),
            lambda r: r.update(engine=SECRET),
            # cannot_open with no insufficient-margin/spread reject
            # anywhere is a claim the run never made.
            lambda r: r.update(cannot_open=True)):
        bad = _exness_result()
        mutate(bad)
        with pytest.raises(ValueError):
            exness12.format_report(bad)


# ----------------------------------------------------------- real trader
def test_real_trader_slice_geometry_and_epsilon():
    honest = {"total_trades": 2, "wins": 1, "win_rate": 50.0,
              "total_R": 1.0, "avg_R": 0.5, "max_drawdown_R": 0.5,
              "profit_factor": 2.0, "dollar_pnl": 0.12}
    real_trader._report_slice(honest)
    for forged in (
            dict(honest, total_R=1e308, avg_R=5e307,
                 profit_factor=float("inf"), dollar_pnl=1.2e307),
            # epsilon total dressing a PF-0 all-win slice
            {"total_trades": 1, "wins": 1, "win_rate": 100.0,
             "total_R": 5e-13, "avg_R": 5e-13, "max_drawdown_R": 0.0,
             "profit_factor": 0.0, "dollar_pnl": 6e-14},
            dict(honest, max_drawdown_R=999.0),
            dict(honest, wins=2, win_rate=100.0,
                 profit_factor=2.0)):
        with pytest.raises(ValueError):
            real_trader._report_slice(forged)


def _real_result():
    s, z = _summ(2, 1, 1.0), dict(ZERO)
    return {
        "preset": {"bias_tf": "D1", "zone_tf": "H4",
                   "trigger_tf": "H1", "swing_n": 1},
        "engine": "real_trader_v1", "start_balance": 12.0,
        "risk_pct": 0.01, "risk_money": 0.12, "cost_per_oz": 0.45,
        "slippage_per_oz": 0.0, "n_trigger_bars": 200,
        "evaluated_bars": 100, "veto_blocked": 0,
        "veto_enabled": True, "veto_blocked_by_direction": {},
        "rejects": {}, "summary": dict(s),
        "feasible_1unit": dict(z), "blocked_summary": dict(z),
        "blocked_by_direction": {"long": dict(z), "short": dict(z)},
        "by_direction": {"long": dict(s), "short": dict(z)},
        "by_killzone": {"Asia": dict(s), "London KZ": dict(z),
                        "NY KZ": dict(z), "Off-KZ": dict(z)},
        "by_session": {"Asia": dict(s), "London": dict(z),
                       "Overlap": dict(z), "NY": dict(z)},
        "by_regime": {"trend": dict(s), "range": dict(z)},
        "by_amd": {"manipulation_to_distribution": dict(s)},
        "by_half": {"first": dict(s), "second": dict(z)}}


def test_real_trader_report_group_keys_and_secret_labels():
    assert "ALL" in real_trader.format_report(_real_result())
    bad = _real_result()      # homoglyph key beside the honest one
    bad["by_direction"] = {"long": _summ(2, 1, 1.0),
                           "shоrt": dict(ZERO)}
    with pytest.raises(ValueError):     # never a bare KeyError
        real_trader.format_report(bad)
    for mutate in (lambda r: r.update(engine=SECRET),
                   lambda r: r.update(rejects={SECRET: 3})):
        bad = _real_result()
        mutate(bad)
        with pytest.raises(ValueError):
            real_trader.format_report(bad)


# --------------------------------------------------------------- harness
def test_harness_book_and_slice_coherence():
    honest = {"trades": 10, "win_rate": 50.0, "pf": 2.0,
              "return_pct": 5.0, "max_dd_pct": 1.0, "sharpe": 1.0,
              "avg_r": 0.5, "avg_hold": 5.0}
    _check_book_dict(honest, 100)
    for forged in (
            # Sharpe sign against avg R, return against avg R
            dict(honest, pf=0.5, avg_r=-0.5, return_pct=1e15,
                 max_dd_pct=0.0, sharpe=999.0),
            # no losing trade (PF inf) but a drawdown
            dict(honest, pf=float("inf"), max_dd_pct=50.0),
            # wiped out but drawdown under 100%
            dict(honest, return_pct=-100.0, max_dd_pct=1.0)):
        with pytest.raises(ValueError):
            _check_book_dict(forged, 100)
    with pytest.raises(ValueError):     # gross-win geometry
        _check_slice_dict({"n": 10, "win_rate": 50.0,
                           "avg_r": 5e5, "pf": 1.0000001}, 100)


def test_harness_report_dates_years_threshold_and_bands():
    book = {"trades": 1, "win_rate": 100.0, "pf": float("inf"),
            "return_pct": 1.0, "max_dd_pct": 0.0, "sharpe": 0.0,
            "avg_r": 1.0, "avg_hold": 2.0}
    bands = [{"lo": lo, "hi": hi, "n": 1 if lo == 60.0 else 0,
              "win_rate": 100.0 if lo == 60.0 else 0.0,
              "avg_r": 1.0 if lo == 60.0 else 0.0,
              "pf": float("inf") if lo == 60.0 else 0.0}
             for lo, hi in ((35, 50), (50, 60), (60, 75), (75, 101))]
    honest = BacktestResult(
        bars=100, start="2026-01-01 00:00:00+00:00",
        end="2026-01-05 00:00:00+00:00", years=0.01, n_signals=1,
        books={60.0: dict(book)}, bands=copy.deepcopy(bands),
        primary_threshold=60.0)
    assert "Trades | 1" in build_report(honest)
    # 59.6 must render as 59.6, never dressed up to >=60.
    dressed = copy.deepcopy(honest)
    dressed.books = {59.6: dict(book)}
    dressed.primary_threshold = 59.6
    out = build_report(dressed)
    assert "59.6" in out and "score ≥ 60" not in out
    for mutate in (
            lambda r: setattr(r, "start", SECRET),
            lambda r: setattr(r, "years", 10000.0),
            lambda r: setattr(r, "bands", [
                dict(b, n=0, win_rate=0.0, avg_r=0.0, pf=0.0)
                for b in bands])):
        bad = copy.deepcopy(honest)
        mutate(bad)
        with pytest.raises(ValueError):
            build_report(bad)


# ---------------------------------------------------------------- family
def _family_row(**kw):
    row = {"playbook": "x", "signal_index": 0, "entry_index": 1,
           "exit_index": 3, "exit_reason": "target", "risk": 10.0,
           "mfe_r": 1.0, "mae_r": 0.5, "realized_r": 1.0,
           "potential_r": 1.0, "tp1_reached": True,
           "tp2_reached": False}
    row.update(kw)
    return row


def test_family_summarize_lying_container_and_junk_first():
    assert summarize_family([_family_row()])["n"] == 1

    class LyingFamily(list):
        def __iter__(self):
            return iter([_family_row()])

    assert summarize_family(LyingFamily([]))["n"] == 0
    junk = _family_row(mfe_r=float("nan"))
    assert summarize_family([junk, _family_row()])["n"] == 1
    # Distinct playbooks are distinct trades (bt7c semantics).
    mixed = [_family_row(),
             _family_row(playbook="y", signal_index=10,
                         entry_index=11, exit_index=13)]
    assert summarize_family(mixed)["n"] == 2


# -------------------------------------------------------------- research
def test_research_metrics_bundle_coherence():
    honest = BacktestMetrics(10, 5, 0.5, 5.0, 0.5, 2.0, 1.0, 6.0, 1.0)
    assert "PF=2.00" in honest.summary()
    for forged in (
            (0, 0, 0.0, 0.0, 0.0, None, 999.0, 999.0, 999.0),
            (10, 5, 0.5, 5.0, 0.5, 0.5, 1.0, 6.0, 1.0),    # PF sign
            (10, 5, 0.5, -5.0, -0.5, None, 5.0, -4.0, 1.0),
            (10, 10, 1.0, 5.0, 0.5, None, 999.0, 6.0, 1.0),
            (10, 0, 0.0, -5.0, -0.5, 0.0, 0.0, -4.0, 1.0)):
        with pytest.raises(ValueError):
            BacktestMetrics(*forged)
    mutated = BacktestMetrics(2, 1, 0.5, 1.0, 0.5, 2.0, 0.5, 1.2, 0.2)
    object.__setattr__(mutated, "total_r", 999999.0)
    with pytest.raises(ValueError):     # render revalidates
        mutated.summary()


def test_research_compute_drawdown_follows_outcome_order():
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def sample(i, decision_h, outcome_h, r):
        return TradeSample(
            sample_id=f"s{i}", playbook="x", direction=1,
            decision_ts=t0 + timedelta(hours=decision_h),
            outcome_ts=t0 + timedelta(hours=outcome_h),
            r_gross=r, risk_usd=10.0)

    # Decision order +5,-4,+5,-4 (DD 4R); outcome order clusters
    # the wins first (DD 8R): equity realizes at exit.
    samples = [sample(0, 0, 10, 5.0), sample(1, 1, 30, -4.0),
               sample(2, 2, 11, 5.0), sample(3, 3, 31, -4.0)]
    m = compute_backtest(
        samples, ExecutionAssumptions(spread_usd=0.0,
                                      slippage_usd=0.0))
    assert m.max_drawdown_r == pytest.approx(8.0)
    assert m.n == 4 and m.wins == 2


def test_harness_report2_weighted_slices_and_exit_counts():
    from goldenswing.backtest.harness import BacktestResult2, build_report2
    book = {"trades": 2, "win_rate": 50.0, "pf": 2.0,
            "return_pct": 1.0, "max_dd_pct": 0.5, "sharpe": 0.5,
            "avg_r": 0.5, "avg_hold": 5.0}
    sl = {"n": 2, "win_rate": 50.0, "avg_r": 0.5, "pf": 2.0}
    one = {"n": 1, "win_rate": 100.0, "avg_r": 1.0,
           "pf": float("inf")}
    neg = {"n": 1, "win_rate": 0.0, "avg_r": 0.0, "pf": 0.0}
    zero = {"n": 0, "win_rate": 0.0, "avg_r": 0.0, "pf": 0.0}
    shadow = {"all": dict(sl), "sweep_reversal": dict(one),
              "continuation": dict(neg), "long": dict(one),
              "short": dict(neg), "long_sweep": dict(one),
              "short_sweep": dict(zero), "long_cont": dict(zero),
              "short_cont": dict(neg), "sweep_gte60": dict(one),
              "cont_gte60": dict(zero)}
    bands = [{"lo": lo, "hi": hi, "n": 2 if lo == 60.0 else 0,
              "win_rate": 50.0 if lo == 60.0 else 0.0,
              "avg_r": 0.5 if lo == 60.0 else 0.0,
              "pf": 2.0 if lo == 60.0 else 0.0}
             for lo, hi in ((35, 50), (50, 60), (60, 75), (75, 101))]
    empty_book = {"trades": 0, "win_rate": 0.0, "pf": 0.0,
                  "return_pct": 0.0, "max_dd_pct": 0.0,
                  "sharpe": 0.0, "avg_r": 0.0, "avg_hold": 0.0}
    honest = BacktestResult2(
        bars=100, start="2026-01-01 00:00:00+00:00",
        end="2026-01-05 00:00:00+00:00", years=0.01,
        confirm_window=8, n_signals=2, books={60.0: dict(book)},
        bands=bands, shadow_slices=shadow,
        book_slices={"sweep_reversal": dict(one),
                     "continuation": dict(neg), "long": dict(one),
                     "short": dict(neg)},
        exit_mix={"target": 50.0, "timeout": 50.0},
        partial_rate=50.0, wicked_survivors=0,
        long_cont={"shadow_all": dict(zero),
                   "shadow_h1": dict(zero), "shadow_h2": dict(zero),
                   "book60_all": dict(empty_book),
                   "book60_h1": dict(empty_book),
                   "book60_h2": dict(empty_book),
                   "book35_all": dict(empty_book)},
        primary_threshold=60.0)
    assert "Phase 2" in build_report2(copy.deepcopy(honest))
    bad = copy.deepcopy(honest)   # long avg forged, counts intact
    bad.shadow_slices["long"] = {"n": 1, "win_rate": 100.0,
                                 "avg_r": 10.0, "pf": float("inf")}
    with pytest.raises(ValueError):
        build_report2(bad)
    bad = copy.deepcopy(honest)   # 33.3% of 2 trades is no count
    bad.exit_mix = {"target": 33.3}
    with pytest.raises(ValueError):
        build_report2(bad)
