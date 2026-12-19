"""bt10 slice B audit: backtest metrics/statistics/reporting.

Fresh shapes beyond bt9b: incoherent signal/entry/exit geometry
minting PF-inf summaries, conflicting duplicates resolved by list
order (cherry-pick), nonce-dressed bare duplicates, epsilon wins
dressing as 100%/PF-inf, junk-first copies poisoning the harness
book, same-signal R-tweaks counting as new samples, epsilon
variance minting Sharpe 1e12, forged books whose return/drawdown/
Sharpe geometry no trade sequence can produce (DD below the
largest implied loss, return beyond the Jensen bound), family
rows whose TP/target/stop claims contradict MFE/MAE, epsilon
reference expectancy minting negative degradation, encoded
secret labels, and slice partitions that partition counts/total
while wins/dollars lie.  Honest composed runs must still report.
"""
from __future__ import annotations

import base64
import copy
from types import SimpleNamespace as NS

import pytest

from goldenswing.backtest import exness12, mtf12, real_trader
from goldenswing.backtest import mtf_hierarchy as mh
from goldenswing.backtest.ablation import book_consistent
from goldenswing.backtest.family_measurement import summarize_family
from goldenswing.backtest.harness import (
    _check_book_dict,
    book_metrics,
    build_book,
    slice_stats,
)
from goldenswing.research.harness.metrics import (
    BacktestMetrics,
    compute_relative_degradation,
)


def _t(sig=0, ent=1, exit_=2, r=1.0, **kw):
    d = {"signal_index": sig, "entry_index": ent,
         "exit_index": exit_, "r_net": r}
    d.update(kw)
    return d


def _o(idx=0, ent=1, exit_=2, r=1.0, score=70.0, **kw):
    sig = NS(index=idx, direction=1, score=score,
             kind="continuation")
    base = {"signal": sig, "entry_index": ent, "exit_index": exit_,
            "exit_reason": "target", "r_net": r, "hold_bars": 2,
            "partial_taken": False, "wicked_inv": False,
            "ladder": False, "tp1_taken": False,
            "tp2_taken": False, "tp1_price": None,
            "tp2_price": None}
    base.update(kw)
    return NS(**base)


# ------------------------------------------- mtf12/exness summarize
def test_summarize_incoherent_geometry_is_unmeasured():
    bad = [_t(10, 5, 3, 5.0),          # entry before signal, exit first
           _t(-5, -4, -3, 5.0),        # negative wraps to last bars
           _t(0, 1, 10 ** 9, 5.0),     # absurd hold / future exit
           _t(0, 0, 2, 5.0),           # entry ON signal bar: lookahead
           {"exit_index": 2, "r_net": 5.0}]  # exit with no identity
    s = mtf12._summarize(bad, 0.12)
    assert s["total_trades"] == 0 and s["total_R"] == 0.0
    honest = mtf12._summarize([_t(0, 1, 2, 5.0)], 0.12)
    assert honest["total_trades"] == 1 and honest["total_R"] == 5.0
    d = exness12._summarize_dollar([
        {"signal_index": 10, "entry_index": 5, "exit_index": 3,
         "pnl_net": -5.0, "exit_reason": "target"},
        {"signal_index": 0, "entry_index": 1, "exit_index": 2,
         "pnl_net": 9.8, "exit_reason": "target"}])
    assert d["total_trades"] == 1 and d["moves_caught"] == 1
    assert d["total_pnl"] == 9.8


def test_conflicting_duplicate_identity_is_not_order_cherry_pick():
    a, b = _t(0, 1, 2, -1.0), _t(0, 1, 2, 5.0)
    for rows in ([a, b], [b, a]):
        s = mtf12._summarize(rows, 0.12)
        assert s["total_trades"] == 0, rows  # conflict: unmeasured
    # Exact copies still count once; a distinct trade still counts.
    s = mtf12._summarize([a, dict(a), _t(2, 3, 4, 2.0)], 0.12)
    assert s["total_trades"] == 2 and s["total_R"] == 1.0
    x = {"signal_index": 0, "entry_index": 1, "exit_index": 2,
         "pnl_net": -5.0}
    y = dict(x, pnl_net=50.0)
    assert exness12._summarize_dollar([x, y])["total_trades"] == 0
    assert exness12._summarize_dollar([y, x])["total_trades"] == 0


def test_bare_nonce_dressed_duplicates_count_once():
    s = mtf12._summarize(
        [{"r_net": 2.0, "nonce": 1}, {"r_net": 2.0, "nonce": 2},
         {"r_net": 2.0, "note": "again"}], 0.12)
    assert s["total_trades"] == 1 and s["total_R"] == 2.0
    d = exness12._summarize_dollar(
        [{"pnl_net": 10.0, "nonce": 1},
         {"pnl_net": 10.0, "nonce": 2}])
    assert d["total_trades"] == 1


def test_epsilon_wins_are_zero_r_not_pf_inf():
    s = mtf12._summarize([_t(0, 1, 2, 1e-15), _t(2, 3, 4, 1e-15)],
                         0.12)
    assert s["wins"] == 0 and s["zero_r"] == 2
    assert s["profit_factor"] == 0.0 and s["win_rate"] == 0.0
    mtf12._check_summary(s, 0.12)      # own checker still accepts
    # A forged all-win slice on epsilon total refuses.
    forged = dict(s, wins=2, zero_r=0, win_rate=100.0,
                  profit_factor=float("inf"))
    with pytest.raises(ValueError):
        mtf12._check_summary(forged, 0.12)
    d = exness12._summarize_dollar([
        {"signal_index": 0, "entry_index": 1, "exit_index": 2,
         "pnl_net": 1e-15, "exit_reason": "target"}])
    assert d["wins"] == 0 and d["profit_factor"] == 0.0
    assert slice_stats([_o(r=1e-15)])["win_rate"] == 0.0
    assert slice_stats([_o(r=1e-15)])["pf"] == 0.0


def test_summary_drawdown_below_implied_largest_loss_refused():
    # n=10 wins=5 total +5 PF2 => gross loss 5 over 5 losses, so
    # some loss >= 1R and peak-to-trough DD >= that loss: DD 0
    # (and DD 0.5) are geometry no sequence produces.
    base = {"total_trades": 10, "wins": 5, "zero_r": 0,
            "win_rate": 50.0, "total_R": 5.0, "avg_R": 0.5,
            "max_drawdown_R": 0.0, "profit_factor": 2.0,
            "dollar_pnl": 0.6}
    for dd in (0.0, 0.5):
        with pytest.raises(ValueError):
            mtf12._check_summary(dict(base, max_drawdown_R=dd), 0.12)
        with pytest.raises(ValueError):
            real_trader._report_slice(dict(base, max_drawdown_R=dd))
    mtf12._check_summary(dict(base, max_drawdown_R=1.0), 0.12)
    dollar = {"total_trades": 10, "wins": 5, "win_rate": 50.0,
              "total_pnl": 50.0, "avg_pnl": 5.0, "avg_win": 20.0,
              "avg_loss": -10.0, "profit_factor": 2.0,
              "max_drawdown_dollar": 0.0, "moves_caught": 5}
    with pytest.raises(ValueError):
        exness12._check_dollar_summary(dollar)
    exness12._check_dollar_summary(
        dict(dollar, max_drawdown_dollar=10.0))
    with pytest.raises(ValueError):
        BacktestMetrics(10, 5, 0.5, 5.0, 0.5, 2.0, 0.0, 6.0, 1.0)
    BacktestMetrics(10, 5, 0.5, 5.0, 0.5, 2.0, 1.0, 6.0, 1.0)


def test_encoded_secret_labels_refused():
    secret = "sk-" + "a" * 24
    encodings = [
        "ｓｋ-" + "a" * 24,                    # fullwidth
        "s\u200bk-" + "a" * 24,               # zero-width split
        base64.b64encode(secret.encode()).decode(),
        "sk%2D" + "a" * 24,                   # percent-encoded
    ]
    for label in encodings:
        assert mtf12._secret_shaped(label), label
    assert not mtf12._secret_shaped("D1 bias -> H4 zones")
    assert not mtf12._secret_shaped("hard_veto")


# ------------------------------------------------------- harness book
def test_harness_junk_first_and_conflicting_duplicates():
    junk = _o(exit_reason="bogus")
    assert slice_stats([junk, _o()])["n"] == 1
    assert len(build_book([junk, _o()], 60.0)) == 1
    # Same signal/entry, R or score tweaked: one sample, and a
    # conflicting pair is unmeasured in either order.
    for rows in ([_o(r=-1.0), _o(r=5.0)], [_o(r=5.0), _o(r=-1.0)],
                 [_o(r=2.0), _o(r=2.0, score=71.0)]):
        assert slice_stats(rows)["n"] == 0, rows
        assert build_book(rows, 60.0) == []
    o = _o(r=2.0)
    assert slice_stats([o, copy.deepcopy(o)])["n"] == 1
    assert slice_stats([o, _o(idx=2, ent=3, exit_=4, r=2.0)])["n"] == 2


def test_epsilon_variance_cannot_mint_sharpe():
    rows = [_o(idx=2 * i, ent=2 * i + 1, exit_=2 * i + 2,
               r=1.0 + (1e-12 if i % 2 else 0.0))
            for i in range(10)]
    m = book_metrics(rows, 1.0)
    assert m["sharpe"] == 0.0          # variance is dust: absent
    honest = [_o(idx=0, ent=1, exit_=2, r=1.0),
              _o(idx=2, ent=3, exit_=4, r=2.0),
              _o(idx=4, ent=5, exit_=6, r=-1.0)]
    assert book_metrics(honest, 1.0)["sharpe"] > 0


def test_forged_book_geometry_refused():
    base = {"trades": 10, "win_rate": 50.0, "pf": 2.0,
            "return_pct": 5.0, "max_dd_pct": 4.0, "sharpe": 1.0,
            "avg_r": 0.5, "avg_hold": 2.0}
    _check_book_dict(base, 100)
    assert book_consistent(base)
    for mutate in (
            {"return_pct": 1e15},     # beyond Jensen bound for avg/n
            {"sharpe": 1e12},         # epsilon-variance dressing
            {"max_dd_pct": 0.0},      # losses exist: curve fell
            {"avg_hold": 0.0}):       # identified trades hold >= 1
        forged = dict(base, **mutate)
        with pytest.raises(ValueError):
            _check_book_dict(forged, 100)
        assert not book_consistent(forged), mutate


# ------------------------------------------------------------- family
def _fam(**kw):
    d = {"playbook": "pb", "signal_index": 0, "entry_index": 1,
         "exit_index": 2, "exit_reason": "target", "risk": 10.0,
         "mfe_r": 2.0, "mae_r": 0.5, "realized_r": 2.0,
         "potential_r": 2.0, "tp1_reached": True,
         "tp2_reached": False}
    d.update(kw)
    return d


def test_family_claims_must_match_excursions():
    assert summarize_family([_fam()])["n"] == 1
    bad = [
        _fam(mfe_r=0.0, potential_r=0.0, realized_r=-1.4,
             tp2_reached=True),               # TPs on zero MFE
        _fam(exit_reason="stop", realized_r=5.0, mfe_r=5.0,
             potential_r=5.0, mae_r=0.0),     # stop that never fell
        _fam(realized_r=-1.4),                # target exit at -1.4R
    ]
    for row in bad:
        assert summarize_family([row])["n"] == 0, row
    # Conflicting duplicate identity: unmeasured either order.
    a, b = _fam(), _fam(realized_r=1.0)
    assert summarize_family([a, b])["n"] == 0
    assert summarize_family([b, a])["n"] == 0
    assert summarize_family([a, dict(a)])["n"] == 1


# ---------------------------------------------------- research metrics
def test_degradation_epsilon_reference_is_unmeasured():
    assert compute_relative_degradation(1e-15, 1.0) == 1.0
    assert compute_relative_degradation(1e-15, -1.0) == 1.0
    assert compute_relative_degradation(0.5, 0.25) == 0.5
    assert compute_relative_degradation(0.5, -0.5) == 2.0


def test_metrics_magnitude_and_epsilon_geometry():
    with pytest.raises(ValueError):
        BacktestMetrics(2, 1, 0.5, 1e6, 5e5, 2.0, 0.0, 1e6, 0.0)
    with pytest.raises(ValueError):
        # all-win on epsilon total is zero-R dressing
        BacktestMetrics(2, 2, 1.0, 2e-15, 1e-15, None, 0.0,
                        2e-15, 0.0)


# ------------------------------------------------- partition / labels
def _slice(n=2, wins=1, total=1.0):
    return {"total_trades": n, "wins": wins, "zero_r": 0,
            "win_rate": 100.0 * wins / n if n else 0.0,
            "total_R": total, "avg_R": total / n if n else 0.0,
            "max_drawdown_R": 1.0 if n else 0.0,
            "profit_factor": 2.0 if n else 0.0,
            "dollar_pnl": total * 0.12}


def test_real_partition_wins_and_dollars_must_partition():
    # Counts and total_R partition, wins/dollars do not.
    summary = _slice(n=4, wins=2, total=2.0)
    long_ = _slice(n=2, wins=2, total=1.0)
    long_.update(win_rate=100.0, profit_factor=float("inf"),
                 max_drawdown_R=0.0)
    short = _slice(n=2, wins=2, total=1.0)
    short.update(win_rate=100.0, profit_factor=float("inf"),
                 max_drawdown_R=0.0)
    zero = _slice(n=0, wins=0, total=0.0)
    result = {
        "preset": {"bias_tf": "D1", "zone_tf": "H4",
                   "trigger_tf": "M15", "swing_n": 2},
        "summary": summary, "feasible_1unit": zero,
        "by_direction": {"long": long_, "short": short},
        "by_killzone": {"Asia": summary, "London KZ": zero,
                        "NY KZ": zero, "Off-KZ": zero},
        "by_session": {"Asia": summary, "London": zero,
                       "Overlap": zero, "NY": zero},
        "by_regime": {"trend": summary, "range": zero},
        "by_amd": {"manipulation_to_distribution": summary},
        "rejects": {"hard_veto": 0}, "n_trigger_bars": 100,
        "evaluated_bars": 100, "veto_blocked": 0,
        "start_balance": 12.0, "risk_pct": 0.01,
        "risk_money": 0.12, "cost_per_oz": 0.45,
        "slippage_per_oz": 0.0,
    }
    with pytest.raises(ValueError):
        real_trader.format_report(result)
    honest = copy.deepcopy(result)
    honest["by_direction"] = {"long": _slice(), "short": _slice()}
    assert "ALL" in real_trader.format_report(honest) or \
        real_trader.format_report(honest)


def test_hierarchy_respelled_gate_keys_refused():
    summary = _slice()
    zero = _slice(n=0, wins=0, total=0.0)
    result = {
        "hierarchy": "D1 bias -> H4 zones -> H1 trigger",
        "swing_n": 2, "veto_enabled": False, "n_h1_bars": 100,
        "evaluated_bars": 10, "skipped_gap_out_of_poi": 0,
        "skipped_bad_stop": 0, "start_balance": 12.0,
        "risk_pct": 0.01, "risk_money": 0.12, "cost_per_oz": 0.45,
        "summary": summary, "feasible_1unit": zero,
        "qm_confirmed": zero,
        "gate_counts": {"passed": 5, "passеd": 5},  # Cyrillic e
        "gate_block_rate": {"passed": 50.0, "passеd": 50.0},
        "by_entry_clock": {"M15": summary, "M30": zero},
        "by_direction": {"long": summary, "short": zero},
    }
    with pytest.raises(ValueError):
        mh.format_report(result)
    result["gate_counts"] = {"passed": 10}
    result["gate_block_rate"] = {"passed": 100.0}
    assert "Hierarchy" in mh.format_report(result)


def test_composed_honest_rehearsal():
    trades = [_t(0, 1, 2, 2.0), _t(2, 3, 4, -1.0),
              _t(4, 5, 6, 0.0), _t(6, 7, 8, 3.0)]
    s = mtf12._summarize(trades, 0.12)
    assert s["total_trades"] == 4 and s["wins"] == 2
    assert s["zero_r"] == 1 and s["total_R"] == 4.0
    mtf12._check_summary(s, 0.12)
    assert "ALL" in mtf12._row("ALL", s)
    outs = [_o(idx=0, ent=1, exit_=2, r=2.0),
            _o(idx=2, ent=3, exit_=4, r=-1.0),
            _o(idx=4, ent=5, exit_=6, r=3.0)]
    book = build_book(outs, 60.0)
    m = book_metrics(book, 1.0)
    _check_book_dict(m, 100)
    assert book_consistent(m)
    assert summarize_family([_fam()])["tp1_reach"] == 1.0
