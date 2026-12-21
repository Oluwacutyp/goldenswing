"""bt11 slice B audit: backtest metrics/reporting, fresh shapes.

Beyond bt10b: forged books whose drawdown/return/Sharpe lie
outside the geometry their PF/win/avg imply (DD a hair above 0
or 90% beside a 5R gross loss, -99% return beside PF 2, Sharpe
100 on epsilon avg R, PF 1e12 on epsilon gross loss), epsilon
gross win/loss dressing PF-inf/finite summaries, moves_caught
minted by losing target exits, duplicate identities whose
copies disagree on slice facts (direction/reason/kind/flags)
resolved by list order, stop/target exits carrying impossible
R, family rows with respelled twin keys / secret playbooks /
epsilon TP reach, encoded secret labels (html/unicode-escape/
spaced/double-percent/rot13/reversed/split-base64), suite
bands truncated below n_signals or dissenting from shadow60,
secret suite labels, real-trader feasible/blocked slices
richer than the book, and report2 bands/exit-mix/gte60 slices
hiding dissent.  Honest composed runs must still report.
"""
from __future__ import annotations

import base64
import codecs
import copy
from types import SimpleNamespace as NS

import pytest

from goldenswing.backtest import exness12, mtf12, real_trader, validation
from goldenswing.backtest.ablation import (
    ConfigResult,
    book_consistent,
    check_report_row,
    verdict_for,
)
from goldenswing.backtest.family_measurement import summarize_family
from goldenswing.backtest.harness import (
    BacktestResult2,
    _check_book_dict,
    build_book,
    build_report2,
    slice_stats,
)
from goldenswing.backtest.validation import (
    CONFIGS,
    SuiteResult,
    ValResult,
)

_WIN = ("2024-01-01 00:00:00+00:00", "2025-01-01 00:00:00+00:00",
        10000, "a" * 64)
_BOOK = {"trades": 10, "win_rate": 50.0, "pf": 2.0,
         "return_pct": 5.0, "max_dd_pct": 4.0, "sharpe": 1.0,
         "avg_r": 0.5, "avg_hold": 2.0}


def _o(idx=0, ent=1, exit_=2, r=1.0, kind="continuation", **kw):
    sig = NS(index=idx, direction=1, score=70.0, kind=kind)
    base = {"signal": sig, "entry_index": ent, "exit_index": exit_,
            "exit_reason": "target", "r_net": r, "hold_bars": 2,
            "partial_taken": False, "wicked_inv": False,
            "ladder": False, "tp1_taken": False,
            "tp2_taken": False, "tp1_price": None,
            "tp2_price": None}
    base.update(kw)
    return NS(**base)


# ------------------------------------------------ forged book geometry
def test_book_dd_return_sharpe_pf_geometry_bounds():
    _check_book_dict(_BOOK, 100)
    assert book_consistent(_BOOK)
    # PF2/avg0.5/n10: gross loss 5R over 5 losses.  Largest loss
    # >= 1R (DD >= ~1%), DD cannot exceed the 5R gross loss
    # (~5%), return cannot be -99% (concentrated extremes give
    # 1.10 x 0.95), PF 1e12 needs epsilon gross loss.
    for mutate in ({"max_dd_pct": 0.001}, {"max_dd_pct": 90.0},
                   {"return_pct": -99.0, "max_dd_pct": 99.0},
                   {"pf": 1e12}, {"avg_hold": 1.0001},
                   {"sharpe": 1000.0}):
        forged = dict(_BOOK, **mutate)
        with pytest.raises(ValueError):
            _check_book_dict(forged, 100)
        assert not book_consistent(forged), mutate
    # Epsilon avg R cannot carry Sharpe 100 (std floor in
    # book_metrics reads it absent).
    eps = {"trades": 10, "win_rate": 100.0, "pf": float("inf"),
           "return_pct": 1e-8, "max_dd_pct": 0.0, "sharpe": 100.0,
           "avg_r": 2e-9, "avg_hold": 2.0}
    with pytest.raises(ValueError):
        _check_book_dict(eps, 100)
    assert not book_consistent(eps)
    # All-win return floor: one +5R and nine epsilon wins is the
    # worst concentration, ~+5%, never +0.001% at avg 0.5R.
    forged = dict(_BOOK, win_rate=100.0, pf=float("inf"),
                  return_pct=0.001, max_dd_pct=0.0)
    with pytest.raises(ValueError):
        _check_book_dict(forged, 100)
    assert not book_consistent(forged)
    # Synonym/secret extra keys beside the honest book: dissent
    # hidden in a second vocabulary is unmeasured.
    assert not book_consistent(dict(_BOOK, profit_factor=0.1))
    assert not book_consistent(dict(_BOOK, **{"sk-" + "a" * 24: 1}))


def test_summary_epsilon_gross_pf_refused():
    # One epsilon win beside nine zero-R: PF-inf dressing.
    s = {"total_trades": 10, "wins": 1, "zero_r": 9,
         "win_rate": 10.0, "total_R": 1e-12, "avg_R": 1e-13,
         "max_drawdown_R": 0.0, "profit_factor": float("inf"),
         "dollar_pnl": 1.2e-13}
    with pytest.raises(ValueError):
        mtf12._check_summary(s, 0.12)
    with pytest.raises(ValueError):
        real_trader._report_slice(s)
    # PF 1e12 on +5R: gross loss is epsilon, no loss trade exists.
    s2 = dict(s, wins=5, zero_r=0, win_rate=50.0, total_R=5.0,
              avg_R=0.5, max_drawdown_R=1e-12,
              profit_factor=1e12, dollar_pnl=0.6)
    with pytest.raises(ValueError):
        mtf12._check_summary(s2, 0.12)
    with pytest.raises(ValueError):
        real_trader._report_slice(s2)
    # Dollar twin: avg_loss epsilon beside PF 5e9, and PF-inf
    # beside a real average loss.
    d = {"total_trades": 10, "wins": 5, "win_rate": 50.0,
         "total_pnl": 5.0, "avg_pnl": 0.5,
         "avg_win": 1.0000000002, "avg_loss": -2e-10,
         "profit_factor": 5e9, "max_drawdown_dollar": 2e-10,
         "moves_caught": 5}
    with pytest.raises(ValueError):
        exness12._check_dollar_summary(d)
    d2 = dict(d, avg_win=1.001, avg_loss=-0.001,
              profit_factor=float("inf"),
              max_drawdown_dollar=0.001)
    with pytest.raises(ValueError):
        exness12._check_dollar_summary(d2)


def test_moves_caught_needs_a_winning_target():
    d = {"total_trades": 10, "wins": 0, "win_rate": 0.0,
         "total_pnl": -50.0, "avg_pnl": -5.0, "avg_win": 0.0,
         "avg_loss": -5.0, "profit_factor": 0.0,
         "max_drawdown_dollar": 50.0, "moves_caught": 10}
    with pytest.raises(ValueError):
        exness12._check_dollar_summary(d)
    s = exness12._summarize_dollar([
        {"signal_index": 0, "entry_index": 1, "exit_index": 2,
         "pnl_net": -5.0, "exit_reason": "target"},
        {"signal_index": 2, "entry_index": 3, "exit_index": 4,
         "pnl_net": 9.8, "exit_reason": "target"}])
    assert s["moves_caught"] == 1 and s["wins"] == 1


# ------------------------------------------- duplicate slice-fact twins
def test_duplicate_slice_facts_are_not_order_cherry_pick():
    # Same identity/value, copies disagree on direction/reason:
    # neither counts, in either order (slice assignment was
    # first-copy-wins).
    for rows in (
            [{"signal_index": 0, "entry_index": 1, "exit_index": 2,
              "r_net": 2.0, "direction": d} for d in (1, -1)],
            [{"signal_index": 0, "entry_index": 1, "exit_index": 2,
              "r_net": 2.0, "direction": d} for d in (-1, 1)],
            [{"signal_index": 0, "entry_index": 1, "exit_index": 2,
              "r_net": 2.0, "exit_reason": r}
             for r in ("target", "stop")]):
        assert mtf12._summarize(rows, 0.12)["total_trades"] == 0
    for order in (("target", "stop"), ("stop", "target")):
        rows = [{"signal_index": 0, "entry_index": 1,
                 "exit_index": 2, "pnl_net": 5.0,
                 "exit_reason": r} for r in order]
        assert exness12._summarize_dollar(rows)["total_trades"] == 0
    # Harness copies disagreeing on kind/flags: book_slices and
    # exit-mix facts were first-copy-wins.
    for rows in ([_o(kind="continuation"),
                  _o(kind="sweep_reversal")],
                 [_o(kind="sweep_reversal"),
                  _o(kind="continuation")],
                 [_o(partial_taken=True), _o(partial_taken=False)],
                 [_o(partial_taken=False), _o(partial_taken=True)]):
        assert build_book(rows, 60.0) == []
        assert slice_stats(rows)["n"] == 0
    honest = _o()
    assert len(build_book([honest, copy.deepcopy(honest)], 60.0)) == 1


def test_exit_reason_r_geometry():
    # A stop exit at +5R and a target exit at -5R are geometry
    # no simulator here produces (family_measurement parity).
    assert slice_stats([_o(exit_reason="stop", r=5.0)])["n"] == 0
    assert slice_stats([_o(r=-5.0)])["n"] == 0
    assert slice_stats([_o(exit_reason="stop", r=-1.0)])["n"] == 1
    assert slice_stats([_o(r=2.0)])["n"] == 1
    assert slice_stats([_o(exit_reason="trail", r=5.0)])["n"] == 1


# ---------------------------------------------------------------- family
def _fam(**kw):
    d = {"playbook": "pb", "signal_index": 0, "entry_index": 1,
         "exit_index": 2, "exit_reason": "target", "risk": 10.0,
         "mfe_r": 2.0, "mae_r": 0.5, "realized_r": 2.0,
         "potential_r": 2.0, "tp1_reached": True,
         "tp2_reached": False}
    d.update(kw)
    return d


def test_family_twin_keys_secret_and_epsilon_tp():
    assert summarize_family([_fam()])["n"] == 1
    twin = _fam()
    twin["rеalized_r"] = -5.0          # Cyrillic e respelling
    assert summarize_family([twin])["n"] == 0
    assert summarize_family(
        [_fam(playbook="sk-" + "a" * 24)])["n"] == 0
    eps = _fam(mfe_r=2e-9, potential_r=2e-9, realized_r=2e-9,
               mae_r=0.0)
    assert summarize_family([eps])["n"] == 0


# ---------------------------------------------------------------- secrets
def test_encoded_secret_labels_refused_more_encodings():
    secret = "sk-" + "a" * 24
    b64 = base64.b64encode(secret.encode()).decode()
    encodings = [
        "&#115;k-" + "a" * 24,                 # html entity
        "\\u0073k-" + "a" * 24,                # unicode escape
        "s k - " + "a" * 24,                   # spaced out
        "%2573k-" + "a" * 24,                  # double percent
        secret[::-1],                          # reversed
        codecs.encode(secret, "rot_13"),       # rot13
        b64[:10] + " " + b64[10:],             # split base64
    ]
    for label in encodings:
        assert mtf12._secret_shaped(label), label
    assert not mtf12._secret_shaped("D1 bias -> H4 zones")
    assert not mtf12._secret_shaped("hard_veto")
    assert not mtf12._secret_shaped("Asia London Overlap NY")


# ------------------------------------------------------- verdict relations
def _cfg(ret, avg, shadow_n=100, trades=100, book50=None):
    book = {"trades": trades, "win_rate": 50.0, "pf": 1.5,
            "return_pct": ret, "max_dd_pct": 4.0, "sharpe": 1.0,
            "avg_r": 0.05, "avg_hold": 2.0}
    return ConfigResult(
        "x", 500, book, book50 if book50 is not None else dict(book),
        {"n": 500, "win_rate": 50.0, "avg_r": 0.05, "pf": 1.5},
        {"n": shadow_n, "win_rate": 50.0, "avg_r": avg, "pf": 1.5},
        window=_WIN)


def test_verdict_shadow_must_cover_book_and_book50_checked():
    assert verdict_for(_cfg(3.6, 0.05), _cfg(5.0, 0.06)) == "ADDS"
    # Book trades are a subset of promoted shadow60 signals:
    # 50 book trades beside 20 promoted is forged.
    assert verdict_for(_cfg(3.6, 0.05),
                       _cfg(5.0, 0.06, shadow_n=20)) == "UNMEASURED"
    with pytest.raises(ValueError):
        check_report_row(_cfg(5.0, 0.06, shadow_n=20))
    forged50 = dict(_cfg(5.0, 0.06).book60, pf=0.1)
    with pytest.raises(ValueError):
        check_report_row(_cfg(5.0, 0.06, book50=forged50))
    check_report_row(_cfg(5.0, 0.06))


# ------------------------------------------------------------------ suite
def _suite(band_n=5, shadow_n=10, label="Test 1"):
    bands = [{"lo": lo, "hi": hi, "n": band_n, "avg_r": 0.5,
              "win_rate": 60.0, "pf": 2.0}
             for lo, hi in ((35.0, 50.0), (50.0, 60.0),
                            (60.0, 75.0), (75.0, 101.0))]
    results = {}
    for name, _ in CONFIGS:
        book = {"trades": 10, "win_rate": 50.0, "pf": 2.0,
                "return_pct": 5.0, "max_dd_pct": 4.0,
                "sharpe": 1.0, "avg_r": 0.5, "avg_hold": 2.0}
        results[name] = ValResult(
            name=name, n_signals=20, book60=dict(book),
            book50=dict(book),
            shadow60={"n": shadow_n, "avg_r": 0.5,
                      "win_rate": 60.0, "pf": 2.0},
            bands=[dict(b) for b in bands],
            window=("2024-01-01 00:00:00+00:00",
                    "2025-01-01 00:00:00+00:00", 1000, "a" * 64))
    return SuiteResult(
        label=label, instrument="GC=F hourly", bars=1000,
        start="2024-01-01 00:00:00+00:00",
        end="2025-01-01 00:00:00+00:00", years=366 / 365.25,
        peers_note="peers noted", results=results,
        peers_available={"silver": True, "dollar": False})


def test_suite_bands_partition_shadow_and_secret_label():
    assert "Test 1" in "\n".join(validation._suite_tables(_suite()))
    # Bands truncated to 8 of 20 signals hide the dissenting
    # remainder; shadow60 dissenting from bands>=60 likewise.
    with pytest.raises(ValueError):
        validation._suite_tables(_suite(band_n=2, shadow_n=4))
    with pytest.raises(ValueError):
        validation._suite_tables(_suite(shadow_n=20))
    with pytest.raises(ValueError):
        validation._suite_tables(_suite(label="sk-" + "a" * 24))
    with pytest.raises(ValueError):
        validation.suite_to_json(_suite(label="sk-" + "a" * 24))


# ------------------------------------------------------------- real slices
def _slice(n=2, wins=1, total=1.0):
    return {"total_trades": n, "wins": wins, "zero_r": 0,
            "win_rate": 100.0 * wins / n if n else 0.0,
            "total_R": total, "avg_R": total / n if n else 0.0,
            "max_drawdown_R": 1.0 if n else 0.0,
            "profit_factor": 2.0 if n else 0.0,
            "dollar_pnl": total * 0.12}


def _real_result():
    summary = _slice(n=4, wins=2, total=2.0)
    zero = _slice(n=0, wins=0, total=0.0)
    return {
        "preset": {"bias_tf": "D1", "zone_tf": "H4",
                   "trigger_tf": "M15", "swing_n": 2},
        "summary": summary, "feasible_1unit": _slice(),
        "by_direction": {"long": _slice(), "short": _slice()},
        "by_killzone": {"Asia": summary, "London KZ": zero,
                        "NY KZ": zero, "Off-KZ": zero},
        "by_session": {"Asia": summary, "London": zero,
                       "Overlap": zero, "NY": zero},
        "by_regime": {"trend": summary, "range": zero},
        "by_amd": {"manipulation_to_distribution": summary},
        "rejects": {"hard_veto": 4}, "n_trigger_bars": 100,
        "evaluated_bars": 100, "veto_blocked": 4,
        "veto_blocked_by_direction": {"long": 2, "short": 2},
        "blocked_summary": _slice(n=4, wins=2, total=2.0),
        "blocked_by_direction": {"long": _slice(),
                                 "short": _slice()},
        "start_balance": 12.0, "risk_pct": 0.01,
        "risk_money": 0.12, "cost_per_oz": 0.45,
        "slippage_per_oz": 0.0,
    }


def test_real_feasible_and_blocked_must_be_subsets():
    assert real_trader.format_report(_real_result())
    # Feasible subset richer than the whole book.
    bad = _real_result()
    rich = _slice(n=2, wins=2, total=100.0)
    rich.update(win_rate=100.0, profit_factor=float("inf"),
                max_drawdown_R=0.0)
    bad["feasible_1unit"] = rich
    with pytest.raises(ValueError):
        real_trader.format_report(bad)
    # Blocked direction slices partition counts/total but not
    # wins/dollars.
    bad = _real_result()
    for side in ("long", "short"):
        s = _slice(n=2, wins=2, total=1.0)
        s.update(win_rate=100.0, profit_factor=float("inf"),
                 max_drawdown_R=0.0)
        bad["blocked_by_direction"][side] = s
    with pytest.raises(ValueError):
        real_trader.format_report(bad)


# ---------------------------------------------------------------- report2
def _report2():
    book = {"trades": 2, "win_rate": 50.0, "pf": 2.0,
            "return_pct": 1.0, "max_dd_pct": 1.0, "sharpe": 0.5,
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
             for lo, hi in ((35, 50), (50, 60), (60, 75),
                            (75, 101))]
    empty = {"trades": 0, "win_rate": 0.0, "pf": 0.0,
             "return_pct": 0.0, "max_dd_pct": 0.0, "sharpe": 0.0,
             "avg_r": 0.0, "avg_hold": 0.0}
    return BacktestResult2(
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
                   "book60_all": dict(empty),
                   "book60_h1": dict(empty),
                   "book60_h2": dict(empty),
                   "book35_all": dict(empty)},
        primary_threshold=60.0)


def test_report2_bands_exitmix_gte60_dissent():
    assert "Phase 2" in build_report2(_report2())
    bad = _report2()      # bands claim +10R beside shadow +0.5R
    bad.bands[2].update(avg_r=10.0, win_rate=100.0,
                        pf=float("inf"))
    with pytest.raises(ValueError):
        build_report2(bad)
    bad = _report2()      # exit mix truncated: half the exits hid
    bad.exit_mix = {"target": 50.0}
    with pytest.raises(ValueError):
        build_report2(bad)
    bad = _report2()      # gte60 subset richer than its whole
    bad.shadow_slices["sweep_gte60"] = {
        "n": 1, "win_rate": 100.0, "avg_r": 100.0,
        "pf": float("inf")}
    # sweep whole is n=1 avg 1.0: subset total cannot exceed it
    # beyond the (zero) remainder's capacity.
    with pytest.raises(ValueError):
        build_report2(bad)


def test_composed_honest_rehearsal():
    trades = [{"signal_index": 0, "entry_index": 1,
               "exit_index": 2, "r_net": 2.0, "direction": 1,
               "exit_reason": "target"},
              {"signal_index": 2, "entry_index": 3,
               "exit_index": 4, "r_net": -1.0, "direction": -1,
               "exit_reason": "stop"}]
    s = mtf12._summarize(trades, 0.12)
    assert s["total_trades"] == 2 and s["total_R"] == 1.0
    mtf12._check_summary(s, 0.12)
    assert summarize_family([_fam()])["tp1_reach"] == 1.0
    assert "Test 1" in "\n".join(validation._suite_tables(_suite()))
    assert real_trader.format_report(_real_result())
    assert "Phase 2" in build_report2(_report2())
