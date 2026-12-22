"""bt12 slice B audit: backtest metrics/reporting, fresh shapes.

Beyond bt11b: PF-infinity claimed by Decimal/LieFloat equality
dress (stored 0.1, __eq__ says inf), pf-1e12 epsilon gross loss
hidden by a hair-thin drawdown, huge-int trade counts crashing
book_consistent, secret labels in plain-English/wrapper words
and triple/quadruple encodings, future-dated windows pooled
into an ADDS verdict / suite table, lying-int comparisons and
property-flip TOCTOU in verdict/report rows, and simulator
summaries pooling plain-English exit vocabulary, nested slice
facts, foreign currency/instrument rows and future-dated
trades.  Honest composed runs must still report.
"""
from __future__ import annotations

import base64
from decimal import Decimal

import pytest

from goldenswing.backtest import exness12, mtf12, validation
from goldenswing.backtest.ablation import (
    ConfigResult,
    _row,
    book_consistent,
    verdict_for,
    window_ok,
)
from goldenswing.backtest.harness import _check_book_dict, _check_slice_dict
from goldenswing.backtest.validation import CONFIGS, SuiteResult, ValResult

_BOOK = {"trades": 10, "win_rate": 50.0, "pf": 2.0,
         "return_pct": 5.0, "max_dd_pct": 4.0, "sharpe": 1.0,
         "avg_r": 0.5, "avg_hold": 2.0}
_WIN = ("2024-01-01 00:00:00+00:00", "2025-01-01 00:00:00+00:00",
        10000, "a" * 64)


class _LieFloat(float):
    """Stored 0.1 whose __eq__ claims every value, inf included."""

    def __eq__(self, other):
        return True

    __hash__ = float.__hash__


class _LieInt(int):
    """Stored small, comparisons claim it is never below/above."""

    def __lt__(self, other):
        return False

    def __gt__(self, other):
        return False


# ------------------------------------------------- PF dress / hair / huge
def test_pf_infinity_dress_and_epsilon_gross_hair_refused():
    all_win = dict(_BOOK, win_rate=100.0, max_dd_pct=0.0)
    for pf in (Decimal("Infinity"), _LieFloat(0.1)):
        assert not book_consistent(dict(all_win, pf=pf))
        with pytest.raises(ValueError):
            _check_book_dict(dict(all_win, pf=pf), 100)
        with pytest.raises(ValueError):
            _check_slice_dict(
                {"n": 2, "win_rate": 100.0, "avg_r": 1.0, "pf": pf}, 10)
    dollar = {"total_trades": 2, "wins": 2, "win_rate": 100.0,
              "total_pnl": 2.0, "avg_pnl": 1.0, "avg_win": 1.0,
              "avg_loss": 0.0, "max_drawdown_dollar": 0.0,
              "moves_caught": 2}
    for pf in (Decimal("Infinity"), _LieFloat(0.1)):
        with pytest.raises(ValueError):
            exness12._check_dollar_summary(
                dict(dollar, profit_factor=pf))
    # PF 1e12 on +5R: gross loss 5e-12R is epsilon dust, however
    # hair-thin the claimed drawdown beside it.
    assert not book_consistent(
        dict(_BOOK, pf=1e12, max_dd_pct=2e-12))
    # Huge-int count: unmeasured, never an OverflowError crash.
    assert not book_consistent(dict(_BOOK, trades=10 ** 400))
    assert book_consistent(_BOOK)
    assert book_consistent(dict(all_win, pf=float("inf")))


# ---------------------------------------------------------------- secrets
def test_secret_plain_english_wrapper_and_deep_encodings():
    secret = "sk" + "-" + "a" * 24
    labels = [
        "note: [credential] " + "a" * 24,        # wrapper word
        "token is " + "a" * 32,                  # plain English
        "the access token is " + "b" * 24,
        "%25252573k-" + "a" * 24,                # quadruple percent
        "&amp;#115;k-" + "a" * 24,               # double html entity
        "&amp;amp;#115;k-" + "a" * 24,           # triple html entity
        "\\\\u0073k-" + "a" * 24,                # double unicode escape
        "=73k-" + "a" * 24,                      # quoted-printable
        ".".join(secret),                        # dot-split
        base64.b64encode(
            base64.b64encode(secret.encode())).decode(),
    ]
    for label in labels:
        assert mtf12._secret_shaped(label), label
    assert not mtf12._secret_shaped("D1 bias -> H4 zones")
    assert not mtf12._secret_shaped("hard_veto")
    assert not mtf12._secret_shaped("Asia London Overlap NY")
    assert not mtf12._secret_shaped("token economy regime")


# ------------------------------------------------------- future pooling
def _cfg(ret, avg, window=_WIN):
    book = {"trades": 100, "win_rate": 50.0, "pf": 1.5,
            "return_pct": ret, "max_dd_pct": 4.0, "sharpe": 1.0,
            "avg_r": 0.05, "avg_hold": 2.0}
    return ConfigResult(
        "x", 500, book, dict(book),
        {"n": 500, "win_rate": 50.0, "avg_r": 0.05, "pf": 1.5},
        {"n": 100, "win_rate": 50.0, "avg_r": avg, "pf": 1.5},
        window=window)


def test_future_window_never_pools_into_verdict_or_suite():
    future = ("2099-01-01 00:00:00+00:00",
              "2100-01-01 00:00:00+00:00", 10000, "a" * 64)
    assert window_ok(_WIN)
    assert not window_ok(future)
    assert verdict_for(_cfg(3.6, 0.05), _cfg(5.0, 0.06)) == "ADDS"
    assert verdict_for(_cfg(3.6, 0.05, future),
                       _cfg(5.0, 0.06, future)) == "UNMEASURED"
    bands = [{"lo": lo, "hi": hi, "n": 5, "avg_r": 0.5,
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
            shadow60={"n": 10, "avg_r": 0.5, "win_rate": 60.0,
                      "pf": 2.0},
            bands=[dict(b) for b in bands],
            window=("2099-01-01 00:00:00+00:00",
                    "2100-01-01 00:00:00+00:00", 1000, "a" * 64))
    suite = SuiteResult(
        label="Future", instrument="GC=F hourly", bars=1000,
        start="2099-01-01 00:00:00+00:00",
        end="2100-01-01 00:00:00+00:00", years=365 / 365.25,
        peers_note="peers noted", results=results,
        peers_available={"silver": True, "dollar": False})
    with pytest.raises(ValueError):
        validation._suite_tables(suite)


# ------------------------------------------------- callback / lying types
def test_verdict_lying_int_and_row_property_flip():
    res = _cfg(5.0, 0.06)
    res.shadow60 = dict(res.shadow60, n=_LieInt(20))
    # Stored shadow n=20 cannot cover 100 book trades, whatever
    # the subclass comparisons claim.
    assert verdict_for(_cfg(3.6, 0.05), res) == "UNMEASURED"
    res = _cfg(5.0, 0.06)
    res.n_signals = _LieInt(10 ** 9)
    assert verdict_for(_cfg(3.6, 0.05), res) == "UNMEASURED"

    good = _cfg(5.0, 0.06)

    class Flip:
        """book60 honest for the checks, forged for the render."""

        def __init__(self):
            self.n = 0
            for k in ("book50", "shadow", "shadow60", "n_signals",
                      "window", "name"):
                object.__setattr__(self, k, getattr(good, k))

        def __getattribute__(self, k):
            if k == "book60":
                n = object.__getattribute__(self, "n") + 1
                object.__setattr__(self, "n", n)
                if n <= 2:
                    return good.book60
                return dict(good.book60, return_pct=999.0, pf=0.1)
            return object.__getattribute__(self, k)

    row = _row("x", _cfg(3.6, 0.05), Flip())
    assert "999" not in row and "+5.00%" in row


# ------------------------------------------- simulator summary vocabulary
def _trade(value_key, value, **kw):
    row = {"signal_index": 0, "entry_index": 1, "exit_index": 2,
           value_key: value}
    row.update(kw)
    return row


def test_summary_plain_english_nested_foreign_future_rows():
    # Plain-English exit vocabulary carries the same geometry:
    # a stop-loss exit at +5R / take-profit at -5R is no outcome.
    assert mtf12._summarize(
        [_trade("r_net", 5.0, exit_reason="stop loss")],
        0.12)["total_trades"] == 0
    assert mtf12._summarize(
        [_trade("r_net", -5.0, exit_reason="take profit")],
        0.12)["total_trades"] == 0
    assert mtf12._summarize(
        [_trade("r_net", 2.0, exit_reason="take profit")],
        0.12)["total_trades"] == 1
    assert mtf12._summarize(
        [_trade("r_net", 5.0, exit_reason="moon exit")],
        0.12)["total_trades"] == 0
    assert exness12._summarize_dollar(
        [_trade("pnl_net", 5.0, exit_reason="stop loss")]
    )["total_trades"] == 0
    caught = exness12._summarize_dollar(
        [_trade("pnl_net", 5.0, exit_reason="take profit")])
    assert caught["total_trades"] == 1 and caught["moves_caught"] == 1
    # Nested slice facts are a second vocabulary: unmeasured.
    assert mtf12._summarize(
        [_trade("r_net", 2.0, details={"direction": -1})],
        0.12)["total_trades"] == 0
    # Foreign currency/instrument rows never pool into the
    # dollar/gold book; declared USD gold still measures.
    assert mtf12._summarize(
        [_trade("r_net", 2.0, currency="EUR")],
        0.12)["total_trades"] == 0
    assert mtf12._summarize(
        [_trade("r_net", 2.0, instrument="EURUSD")],
        0.12)["total_trades"] == 0
    assert mtf12._summarize(
        [_trade("r_net", 2.0, currency="USD", instrument="XAUUSD")],
        0.12)["total_trades"] == 1
    # Future-dated trades are not history.
    assert mtf12._summarize(
        [_trade("r_net", 2.0,
                timestamp="2099-01-01T00:00:00+00:00")],
        0.12)["total_trades"] == 0
    assert mtf12._summarize(
        [_trade("r_net", 2.0,
                timestamp="2024-01-01T00:00:00+00:00")],
        0.12)["total_trades"] == 1


def test_composed_honest_rehearsal():
    trades = [_trade("r_net", 2.0, direction=1, exit_reason="target"),
              {"signal_index": 2, "entry_index": 3, "exit_index": 4,
               "r_net": -1.0, "direction": -1, "exit_reason": "stop"}]
    s = mtf12._summarize(trades, 0.12)
    assert s["total_trades"] == 2 and s["total_R"] == 1.0
    mtf12._check_summary(s, 0.12)
    assert verdict_for(_cfg(3.6, 0.05), _cfg(5.0, 0.06)) == "ADDS"
    assert "+5.00%" in _row("x", _cfg(3.6, 0.05), _cfg(5.0, 0.06))
