"""bt7 slice A audit: harness/fills (harness + exness12).

Fresh shapes beyond bt6: DatetimeIndex-subclass clock bypass,
respelled extra columns, callback (property-getter) mutation of
the frame mid-simulation, TOCTOU flipping ExitConfig/outcome/
preset properties, lying outcomes/trades containers, forged
direction/score/hold/flag geometry, deep live_context recursion,
impossible/injected harness reports, exness summary PF/avg
disagreement, forged exness books (empty trades, blocked >
vetoed), unicode/underscore/denormal leverage spellings, argv
abbreviation/duplication/unicode digits, and symlink/hardlink
write-through on the report file (scratch only).
"""
import math
import os
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import exness12
from goldenswing.backtest import harness as H
from goldenswing.backtest.harness import (
    BacktestResult,
    BacktestResult2,
    ExitConfig,
    Outcome,
    book_metrics,
    build_book,
    build_report,
    build_report2,
    simulate_signal,
    simulate_signal_v2,
    slice_stats,
)
from goldenswing.live.multitf import TimeframeConfig

COLS = ["open", "high", "low", "close"]
ROWS = [(100, 101, 99, 100), (100, 105, 95, 102),
        (102, 121, 101, 120), (120, 121, 119, 120)]


def df(rows=ROWS, idx=None):
    return pd.DataFrame(rows, columns=COLS, index=idx, dtype=float)


def sig(**kw):
    base = {"index": 0, "timestamp": None, "direction": 1,
            "score": 70.0, "kind": "continuation",
            "invalidation": 90.0, "targets": [120.0], "atr": 5.0}
    base.update(kw)
    return NS(**base)


# ---------------------------------------------------------- frame seams
def test_index_subclass_and_respelled_columns_refused():
    class LyingIdx(pd.DatetimeIndex):
        pass

    # Unsorted + duplicated clock hidden behind an index subclass
    # read as a positional frame and traded (future bars as past).
    idx = LyingIdx(["2026-01-03", "2026-01-01", "2026-01-01",
                    "2026-01-02"], tz="UTC")
    assert simulate_signal(df(idx=idx), sig()) is None
    honest_idx = pd.date_range("2026-01-01", periods=4, freq="1h",
                               tz="UTC")
    assert simulate_signal(df(idx=honest_idx), sig()) is not None
    # Respelled duplicate vocabulary beside the honest columns:
    # zero-width, fullwidth and case respellings of "open".
    for extra in ("open\u200b", "ｏｐｅｎ", "Open", "o\u0301pen"):
        d = df()
        d[extra] = 999.0
        assert simulate_signal(d, sig()) is None, extra
    # Masked prices are absent, never the hidden underlying print.
    masked = np.ma.masked_array([101, 999, 999, 999],
                                mask=[0, 1, 1, 1], dtype=float)
    d = pd.DataFrame({"open": [100.0] * 4, "high": masked,
                      "low": [99.0] * 4, "close": [100.0] * 4})
    assert simulate_signal(d, sig()) is None
    assert simulate_signal(df(), sig(targets=[np.ma.masked])) is None
    # 1-ulp risk is dust, not geometry.
    assert simulate_signal(
        df(), sig(invalidation=math.nextafter(100.0, 0.0))) is None


def test_callback_mutation_cannot_fabricate_fill():
    # A targets getter that rewrites the frame's high column after
    # the head read minted a target fill on flat bars.
    d = df([(100, 101, 99, 100)] * 4)

    class MutSig:
        index = 0
        timestamp = None
        direction = 1
        score = 70.0
        kind = "continuation"
        invalidation = 90.0
        atr = 5.0

        @property
        def targets(self):
            d.iloc[2, 1] = 999.0
            return [120.0]

    out = simulate_signal(d, MutSig(), horizon=2)
    assert out is not None and out.exit_reason == "timeout"
    assert out.r_net == pytest.approx(-0.045)


def test_flipping_exitconfig_read_once_plain():
    class FlipCost(ExitConfig):
        def __init__(self):
            self.n = 0
            super().__init__()

        @property
        def cost(self):
            self.n += 1
            return 0.45 if self.n <= 2 else -100.0

        @cost.setter
        def cost(self, v):
            pass

    class FlipFrac(ExitConfig):
        def __init__(self):
            self.n = 0
            super().__init__()

        @property
        def partial_frac(self):
            self.n += 1
            return 0.5 if self.n <= 2 else 5.0

        @partial_frac.setter
        def partial_frac(self, v):
            pass

    honest = simulate_signal_v2(df(ROWS * 30), sig(), ExitConfig())
    for cls in (FlipCost, FlipFrac):
        ex = cls()
        ex.n = 0
        out = simulate_signal_v2(df(ROWS * 30), sig(), ex)
        assert out is not None
        assert out.r_net == pytest.approx(honest.r_net)


# -------------------------------------------------------- outcome seams
def test_flipping_outcome_and_lying_container():
    class FlipOutcome:
        exit_reason = "target"
        partial_taken = False
        wicked_inv = False
        ladder = False
        tp1_taken = False
        tp2_taken = False
        entry_index = 1
        exit_index = 2
        hold_bars = 2

        def __init__(self):
            self.n = 0
            self.signal = sig()

        @property
        def r_net(self):
            self.n += 1
            return 1.0 if self.n == 1 else 999.0

    m = book_metrics([FlipOutcome()], 1.0)
    assert m["trades"] == 1 and m["avg_r"] == pytest.approx(1.0)

    class LyingList(list):
        def __iter__(self):
            return iter([Outcome(sig(), 1, 2, "target", 5.0, 2)])

    # Stored junk, iterated forgery: the stored book is empty.
    assert book_metrics(LyingList([object()]), 1.0)["trades"] == 0
    assert build_book(LyingList([object()]), 60.0) == []
    assert slice_stats(LyingList([object()]))["n"] == 0


def test_forged_outcome_geometry_not_measurable():
    forged = [
        Outcome(sig(direction=7), 1, 2, "target", 1.0, 2),
        Outcome(sig(direction="long\u200b"), 1, 2, "target", 1.0, 2),
        Outcome(sig(score=9999.0), 1, 2, "target", 1.0, 2),
        Outcome(sig(score=-5.0), 1, 2, "target", 1.0, 2),
        Outcome(sig(), 1, 10 ** 9, "target", 1.0, 2),
        Outcome(sig(), 1, 2, "target", 1.0, 2,
                tp2_taken=True),                      # tp2 w/o tp1
        Outcome(sig(), 1, 2, "target", 1.0, 2,
                tp1_taken=True),                      # tp1 w/o ladder
        Outcome(sig(kind=123), 1, 2, "target", 1.0, 2),
    ]
    assert book_metrics(forged, 1.0)["trades"] == 0
    assert build_book(forged, 60.0) == []
    honest = Outcome(sig(), 1, 2, "target", 1.0, 2)
    assert book_metrics([honest], 1.0)["trades"] == 1


def test_deep_live_context_no_recursion_crash():
    deep = []
    cur = deep
    for _ in range(5000):
        nxt = []
        cur.append(nxt)
        cur = nxt
    out = simulate_signal(df(), sig(live_context={"x": deep}))
    assert out is not None and out.exit_reason == "target"


# --------------------------------------------------------- report seams
def _honest_book():
    return book_metrics([Outcome(sig(), 1, 2, "target", 1.0, 2)], 1.0)


def _honest_result():
    bands = [{"lo": lo, "hi": hi, "n": 1 if lo == 60.0 else 0,
              "win_rate": 100.0 if lo == 60.0 else 0.0,
              "avg_r": 1.0 if lo == 60.0 else 0.0,
              "pf": float("inf") if lo == 60.0 else 0.0}
             for lo, hi in H.BANDS]
    return BacktestResult(
        bars=100, start="2026-01-01 00:00:00+00:00",
        end="2026-01-05 00:00:00+00:00", years=0.01, n_signals=1,
        books={60.0: _honest_book()}, bands=bands,
        primary_threshold=60.0)


def test_forged_harness_report_refused():
    assert "Trades | 1" in build_report(_honest_result())
    r = _honest_result()
    r.books = {60.0: {"trades": 999, "win_rate": 999.0, "pf": -5.0,
                      "return_pct": 1e9, "max_dd_pct": 999.0,
                      "sharpe": 99.0, "avg_r": -3.0,
                      "avg_hold": 9999.0}}
    with pytest.raises(ValueError):
        build_report(r)
    r = _honest_result()
    r.start = "x\n## forged"
    with pytest.raises(ValueError):
        build_report(r)
    r = _honest_result()
    r.bands[2]["n"] = 999        # subset larger than evaluated
    with pytest.raises(ValueError):
        build_report(r)
    r = _honest_result()
    # PF sign disagreement: pf > 1 with negative avg R.
    r.books[60.0].update(pf=2.0, avg_r=-1.0, win_rate=50.0)
    with pytest.raises(ValueError):
        build_report(r)


def _honest_result2():
    book = _honest_book()
    sl = {"n": 1, "win_rate": 100.0, "avg_r": 1.0,
          "pf": float("inf")}
    zero = {"n": 0, "win_rate": 0.0, "avg_r": 0.0, "pf": 0.0}
    shadow = {k: dict(zero) for k in (
        "sweep_reversal", "short", "long_sweep", "short_sweep",
        "short_cont", "sweep_gte60")}
    shadow.update({"all": dict(sl), "continuation": dict(sl),
                   "long": dict(sl), "long_cont": dict(sl),
                   "cont_gte60": dict(sl)})
    return BacktestResult2(
        bars=100, start="2026-01-01 00:00:00+00:00",
        end="2026-01-05 00:00:00+00:00", years=0.01,
        confirm_window=8, n_signals=1, books={60.0: book},
        bands=_honest_result().bands, shadow_slices=shadow,
        book_slices={"sweep_reversal": dict(zero),
                     "continuation": dict(sl), "long": dict(sl),
                     "short": dict(zero)},
        exit_mix={"target": 100.0}, partial_rate=0.0,
        wicked_survivors=0,
        long_cont={"shadow_all": dict(sl), "shadow_h1": dict(sl),
                   "shadow_h2": dict(zero), "book60_all": dict(book),
                   "book60_h1": dict(book),
                   "book60_h2": book_metrics([], 1.0),
                   "book35_all": dict(book)},
        primary_threshold=60.0)


def test_forged_harness_report2_refused():
    assert "Phase 2" in build_report2(_honest_result2())
    r = _honest_result2()
    r.exit_mix = {"target": 999.0}
    with pytest.raises(ValueError):
        build_report2(r)
    r = _honest_result2()
    r.shadow_slices["all"]["n"] = 999
    with pytest.raises(ValueError):
        build_report2(r)
    r = _honest_result2()
    r.partial_rate = 999.0
    with pytest.raises(ValueError):
        build_report2(r)


# -------------------------------------------------------------- CLI seams
def test_harness_cli_abbrev_duplicate_unicode_refused(monkeypatch):
    called = []
    monkeypatch.setattr(H, "load_gold_h1",
                        lambda *a, **k: called.append(1))
    for argv in (["--thr", "60"], ["--threshold", "50",
                                   "--threshold", "60"],
                 ["--threshold", "６０"], ["--threshold", "nan"],
                 ["--threshold", "1_0"], ["--refresh-data",
                                            "--refresh-data"]):
        with pytest.raises(SystemExit):
            H.main(argv)
    assert called == []


def test_harness_report_write_through_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(H, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(H, "load_gold_h1", lambda *a, **k: df())
    monkeypatch.setattr(H, "run_backtest",
                        lambda d, primary_threshold=60.0:
                        _honest_result())
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM", encoding="utf-8")
    (tmp_path / "BACKTEST.md").symlink_to(victim)
    with pytest.raises((ValueError, OSError)):
        H.main([])
    assert victim.read_text(encoding="utf-8") == "VICTIM"
    (tmp_path / "BACKTEST.md").unlink()
    os.link(victim, tmp_path / "BACKTEST.md")   # hardlink twin
    with pytest.raises((ValueError, OSError)):
        H.main([])
    assert victim.read_text(encoding="utf-8") == "VICTIM"
    # Honest regular/absent target still writes.
    (tmp_path / "BACKTEST.md").unlink()
    H.main([])
    assert "Backtest Report" in (tmp_path / "BACKTEST.md").read_text(
        encoding="utf-8")


# ----------------------------------------------------------- exness seams
def test_leverage_spellings_and_denormal_geometry():
    assert exness12.parse_leverage("1:2000") == 2000.0
    assert exness12.parse_leverage("unlimited") == math.inf
    for junk in ("２０００", "2_000", "1:２０００", "5e-324",
                 "0.5", "1:0.5", "unlimited\u200b", "+2000",
                 "2000.0.0"):
        with pytest.raises(ValueError):
            exness12.parse_leverage(junk)
    assert exness12.leverage_label(0.5) == "1:0.5"
    assert exness12.leverage_label(2000.0) == "1:2000"
    with pytest.raises(ValueError):
        exness12.stop_out_price(100.0, 1, 12.0, lot_oz=5e-324)


def test_exness_summarize_lying_containers():
    class FlipTrade(dict):
        def __init__(self):
            super().__init__(pnl_net=5.0, exit_reason="target",
                             signal_index=0, entry_index=1)
            self.n = 0

        def get(self, k, d=None):
            if k == "signal_index":
                self.n += 1
                return self.n
            return super().get(k, d)

    # Same stored identity twice counts once, however get() flips.
    s = exness12._summarize_dollar([FlipTrade(), FlipTrade()])
    assert s["total_trades"] == 1

    class LyingList(list):
        def __iter__(self):
            return iter([{"pnl_net": 999.0,
                          "exit_reason": "target"}])

    assert exness12._summarize_dollar(
        LyingList([object()]))["total_trades"] == 0


def _exness_trade(**kw):
    t = {"signal_index": 0, "entry_index": 1, "exit_index": 2,
         "exit_reason": "target", "direction": 1, "entry": 100.0,
         "stop": 90.0, "target": 110.0, "exit_price": 110.0,
         "pnl_net": 9.8, "balance_before": 12.0,
         "balance_after": 21.8, "killzone": "Asia",
         "session": "Asia", "is_blowup": False}
    t.update(kw)
    return t


def _exness_result():
    trade = _exness_trade()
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
        "by_direction": {"long": dict(summary),
                         "short": dict(zero)},
    }


def test_exness_forged_book_refused():
    assert "Exness" in exness12.format_report(_exness_result())
    r = _exness_result()
    r["trades"] = []                       # summary without trades
    with pytest.raises(ValueError):
        exness12.format_report(r)
    r = _exness_result()
    r["blocked_summary"] = exness12._summarize_dollar(
        [_exness_trade(signal_index=5, entry_index=6, exit_index=7)])
    with pytest.raises(ValueError):        # blocked > veto_blocked
        exness12.format_report(r)
    r = _exness_result()
    # PF sign disagreement inside the summary itself.
    r["summary"].update(profit_factor=99.0, total_pnl=-10.0,
                        avg_pnl=-10.0)
    with pytest.raises(ValueError):
        exness12.format_report(r)
    r = _exness_result()
    r["trades"][0]["pnl_net"] = 999.0      # pnl != exit geometry
    with pytest.raises(ValueError):
        exness12.format_report(r)


def test_exness_cli_abbrev_duplicate_unicode_refused(monkeypatch):
    called = []
    monkeypatch.setattr(exness12, "load_ohlc_csv",
                        lambda *a, **k: called.append(1))
    for argv in (["--csv", "x", "--bal", "12"],
                 ["--csv", "x", "--csv", "y"],
                 ["--csv", "x", "--balance", "１２"],
                 ["--csv", "x", "--balance", "nan"],
                 ["--csv", "x", "--no-veto", "--no-veto"]):
        with pytest.raises(SystemExit):
            exness12.main(argv)
    assert called == []


def _frames(n=200):
    def frame(count, freq):
        idx = pd.date_range("2026-01-01", periods=count, freq=freq,
                            tz="UTC")
        return pd.DataFrame(
            {"open": 100.0, "high": 101.0, "low": 99.0,
             "close": 100.0, "volume": 1.0}, index=idx)

    return {"D1": frame(30, "1D"), "H4": frame(100, "4h"),
            "H1": frame(n, "1h")}


def test_exness_preset_flip_and_respelled_frame_key():
    class FlipPreset(TimeframeConfig):
        def __init__(self):
            self.n = 0
            super().__init__("D1", "H4", "H1", swing_n=3)

        @property
        def trigger_tf(self):
            self.n += 1
            return "H1" if self.n == 1 else "D1"

        @trigger_tf.setter
        def trigger_tf(self, v):
            pass

    preset = FlipPreset()
    preset.n = 0
    out = exness12.run_exness_backtest(_frames(), preset)
    assert out["preset"]["trigger_tf"] == "H1"
    assert out["n_trigger_bars"] == 200
    frames = _frames()
    frames["H1\u200b"] = frames["H1"]     # respelled duplicate key
    with pytest.raises(ValueError):
        exness12.run_exness_backtest(
            frames, TimeframeConfig("D1", "H4", "H1", swing_n=3))


# ------------------------------------------------------------- rehearsal
def test_composed_honest_book_and_forged_twin():
    idx = pd.date_range("2026-01-01", periods=4, freq="1h", tz="UTC")
    out = simulate_signal(df(idx=idx), sig(timestamp=idx[0]))
    assert out.exit_reason == "target"
    assert out.r_net == pytest.approx(1.955)
    book = build_book([out], 60.0)
    m = book_metrics(book, 1.0)
    assert m["trades"] == 1 and m["win_rate"] == 100.0
    assert "Trades | 1" in build_report(_honest_result())
    assert "Exness" in exness12.format_report(_exness_result())
    # Forged twins mint nothing.
    twin = Outcome(sig(direction=7, score=9999.0), 1, 2, "target",
                   999.0, 2)
    assert book_metrics([twin], 1.0)["trades"] == 0
    r = _exness_result()
    r["summary"]["total_pnl"] = 99999.0
    with pytest.raises(ValueError):
        exness12.format_report(r)
