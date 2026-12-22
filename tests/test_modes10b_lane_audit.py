"""Modes round10 slice B audit: modes package, NEW degenerate shapes.

Beyond rounds 1-9: authority mode names in compound/plural/reversed/
doubled dress (livetrading, lives, evil, liive, mainnet), typo
allowed_kinds blocking every kind while reading configured, an
interval longer than its whole period window, secret values in
``token is <v>`` dress leaking through config refusals, respelled
phase/playbook identities escaping a measured mute (Trend_Up,
trend-up, Breakout, muted entries in respelled dress), a lowered
min_n sample floor muting on n=1, present-but-corrupt win/total
aggregates minting a mute, bimodal foreign+gold tape passing a
median scale check, gold-scale/wrong-spacing peers reading
available at the runner seam, junk kind/score/timestamp signals
minting scalp outcomes or passing mode filters, and report rows
whose counts contradict each other (stats without a trade count,
Sharpe sign against avg R, scanned > bars, zero-cost book smaller
than the real-cost book, @50 book smaller than @60, naive window
stamps localized by guess).  Honest controls still pass.
"""
import sys
from types import SimpleNamespace as NS

import pandas as pd
import pytest
from conftest import make_df

from goldenswing.features.state import FeatureSet, PhaseState
from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes import data as mdata
from goldenswing.modes import report as mreport
from goldenswing.modes import runner as mrunner
from goldenswing.modes.config import FAST_SCALP, SCALP, SWING, ModeConfig
from goldenswing.modes.routing import (
    CellStats,
    RouteTable,
    build_matrix,
    derive_route_table,
    phase_group,
)
from goldenswing.modes.runner import ModeRun, RoutingStudy, signal_passes_mode
from goldenswing.modes.simulate import simulate_scalp
from goldenswing.reader.state import MarketState

ROWS = [(100, 100.5, 99.5, 100)] * 3 + [(100, 100.4, 99.6, 100.2)] * 10
SECRET = "HUNTER" + "2SECRET" + "VALUE"


def _sig(**kw):
    base = {"index": 2, "timestamp": "t", "direction": 1, "score": 70.0,
            "kind": "continuation", "invalidation": 99.0, "atr": 1.0,
            "targets": [102.0]}
    base.update(kw)
    return GoldenSignal(**base)


def _state(i=10, **kw):
    base = {"index": i, "timestamp": "t", "close": 100.0, "atr": 1.0,
            "trend": "up", "bias": 1, "killzone": True,
            "bull_disp_3": 1.3, "bear_disp_3": 0.0}
    base.update(kw)
    return MarketState(**base)


def _run(**kw):
    base = {"mode": SWING, "bars": 1000,
            "start": "2024-01-01 00:00:00+00:00",
            "end": "2025-01-01 00:00:00+00:00", "years": 1.0,
            "peers_available": {}, "n_scanned": 100, "n_filtered": 100,
            "n_simulated": 100,
            "book": {"trades": 10, "win_rate": 60.0, "pf": 1.5,
                     "return_pct": 10.0, "max_dd_pct": 5.0,
                     "sharpe": 1.0, "avg_r": 0.2, "avg_hold": 10},
            "book_zero_cost": {"trades": 10, "win_rate": 60.0,
                               "pf": 1.5, "return_pct": 10.0,
                               "max_dd_pct": 5.0, "sharpe": 1.0,
                               "avg_r": 0.2, "avg_hold": 10},
            "shadow": {"n": 100, "win_rate": 50.0,
                       "avg_r": 0.1, "pf": 1.2},
            "shadow60": {"n": 50, "avg_r": 0.2}}
    base.update(kw)
    return ModeRun(**base)


def _frame(price, periods=150, freq="15min"):
    return pd.DataFrame(
        {"open": price, "high": price * 1.001, "low": price * 0.999,
         "close": price, "volume": 10.0},
        index=pd.date_range("2026-01-01", periods=periods,
                            freq=freq, tz="UTC"))


# ------------------------------------------------------------ config
@pytest.mark.parametrize("name", [
    "livetrading", "papertrade", "demomode", "prodmode",
    "realmoney", "lives", "demos", "evil", "evil_scalp", "liive",
    "mainnet", "testnet", "dem0mode", "live_account", "x_live",
])
def test_authority_compound_mode_names_refused(name):
    with pytest.raises(ValueError):
        ModeConfig(name=name, interval="5m", period="60d")
    for honest in ("lively_scalp", "alive_scalp", "delivery_scalp",
                   "swing", "fast_scalp"):
        assert ModeConfig(name=honest, interval="5m",
                          period="60d").name == honest


@pytest.mark.parametrize("kinds", [
    {"moon"}, {"continuationn"}, {"live"}, {"sweep"},
    {"continuation", "moon"},
])
def test_typo_allowed_kinds_refused(kinds):
    # A kind the detector never emits blocks every signal while
    # reading as a configured filter (empty set in typo dress).
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="5m", period="60d",
                   allowed_kinds=kinds)
    ok = ModeConfig(name="x", interval="5m", period="60d",
                    allowed_kinds={"continuation", "sweep_reversal"})
    assert ok.allowed_kinds == frozenset(
        {"continuation", "sweep_reversal"})


@pytest.mark.parametrize("interval,period", [
    ("999d", "1d"), ("2d", "1d"), ("90d", "60d"), ("1441m", "1d"),
])
def test_interval_longer_than_period_refused(interval, period):
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval=interval, period=period)
    for iv, per in (("1d", "60d"), ("15m", "60d"), ("1h", "2y"),
                    ("5m", "max")):
        assert ModeConfig(name="x", interval=iv, period=per)


def test_config_refusal_never_leaks_secret_value():
    for bad in ("token is " + SECRET, "password is " + SECRET,
                "sk-" + SECRET + "abcdefgh"):
        with pytest.raises(ValueError) as exc:
            ModeConfig(name="x", interval="5m", period="60d",
                       exit_style=bad)
        assert SECRET not in str(exc.value)


# ------------------------------------------------------------ routing
def test_respelled_phase_playbook_still_muted():
    table = RouteTable(muted=frozenset({("trend", "breakout")}))
    for phase in ("trend_up", "Trend_Up", "trend-up", " trend_up ",
                  "trendup"):
        assert table.cap_for(phase, "breakout") == 59.0, phase
    for pb in ("Breakout", "breakout ", "BREAKOUT"):
        assert table.cap_for("trend_up", pb) == 59.0, pb
    assert table.cap_for("expansion_up", "sweep_reversal") is None
    assert phase_group("Trend_Up") == "trend"
    assert phase_group("junk") == "unknown"
    assert phase_group(None) == "unknown"
    # Muted entries in respelled dress are the same mute, not a
    # silently dropped rule.
    respelled = RouteTable(muted=frozenset({("Trend", "Breakout")}))
    assert respelled.cap_for("trend_up", "breakout") == 59.0
    cells = {("Trend", "Breakout"): CellStats(
        n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0)}
    assert derive_route_table(cells).cap_for(
        "trend_up", "breakout") == 59.0


def test_min_n_floor_never_lowered():
    loser = {("trend", "breakout"): CellStats(
        n=10, win_rate=0.0, avg_r=-1.0, total_r=-10.0)}
    assert derive_route_table(loser, min_n=1).muted == frozenset()
    assert derive_route_table(loser, min_n=1).min_n >= 30
    assert RouteTable(min_n=1).min_n >= 30
    big = {("trend", "breakout"): CellStats(
        n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0)}
    assert derive_route_table(big).muted == frozenset(
        {("trend", "breakout")})


@pytest.mark.parametrize("cell", [
    CellStats(n=40, win_rate=float("nan"), avg_r=-1.0, total_r=-40.0),
    CellStats(n=40, win_rate=0.0, avg_r=-1.0, total_r=float("inf")),
    NS(n=40, win_rate="0", avg_r=-1.0, total_r=-40.0),
    NS(n=40, win_rate=0.0, avg_r=-1.0, total_r="junk"),
])
def test_present_corrupt_aggregates_mint_no_mute(cell):
    cells = {("trend", "breakout"): cell}
    assert derive_route_table(cells).muted == frozenset()
    # Absent win/total (hand-built cell) still mutes on avg alone.
    absent = {("trend", "breakout"): NS(n=40, avg_r=-1.0)}
    assert derive_route_table(absent).muted == frozenset(
        {("trend", "breakout")})


# ------------------------------------------------------------ data
def test_bimodal_foreign_tape_never_served_as_gold(tmp_path,
                                                   monkeypatch):
    bimodal = _frame(2600.0)
    bimodal.iloc[:74] = 1.08  # half EURUSD, median still gold
    p = tmp_path / "bimodal.csv"
    bimodal.to_csv(p)
    assert mdata._load_cached(p, "15m", symbol="GC=F") is None
    fake = NS(download=lambda *a, **k: bimodal.rename(
        columns=str.capitalize))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    cache = tmp_path / "fetched.csv"
    assert mdata.fetch_intraday("GC=F", "15m", "60d", cache) is None
    assert not cache.exists()
    honest = tmp_path / "gold.csv"
    _frame(2600.0).to_csv(honest)
    assert mdata._load_cached(honest, "15m", symbol="GC=F") is not None
    silver = tmp_path / "silver.csv"
    _frame(30.0).to_csv(silver)
    assert mdata._load_cached(silver, "15m", symbol="SI=F") is not None


# ------------------------------------------------------------ runner
def test_peer_scale_and_spacing_identity_at_runner_seam():
    gold = _frame(2600.0)
    own, available = mrunner._own_peers(
        {"silver": _frame(2600.0), "dollar": _frame(100.0)}, gold)
    assert available == {"silver": False, "dollar": True}
    assert own["silver"] is None
    # Right scale, wrong clock: hourly peer under 15m gold.
    _own, available = mrunner._own_peers(
        {"silver": _frame(30.0, freq="1h")}, gold)
    assert available == {"silver": False}
    _own, available = mrunner._own_peers(
        {"silver": _frame(30.0), "dollar": _frame(100.0)}, gold)
    assert available == {"silver": True, "dollar": True}


def test_signal_passes_junk_kind_score_timestamp_refused():
    honest_state = NS(index=10, timestamp="t", killzone=True,
                      bull_disp_3=1.3, bear_disp_3=0.0)
    assert signal_passes_mode(FAST_SCALP, honest_state, _sig(index=10))
    assert not signal_passes_mode(SWING, _state(10),
                                  _sig(index=10, kind="moon"))
    assert not signal_passes_mode(
        SWING, _state(10), _sig(index=10, score=float("nan")))
    assert not signal_passes_mode(
        SWING, _state(10), _sig(index=10, score=101.0))
    # Parseable signal stamp from another bar: misattributed read.
    assert not signal_passes_mode(
        SWING, _state(10, timestamp=pd.Timestamp("2024-01-01T10:00:00+00:00")),
        _sig(index=10, timestamp="1999-01-01T00:00:00+00:00"))
    assert signal_passes_mode(
        SWING, _state(10, timestamp=pd.Timestamp("2024-01-01T10:00:00+00:00")),
        _sig(index=10, timestamp="2024-01-01T10:00:00+00:00"))


# ------------------------------------------------------------ simulate
def test_simulate_junk_kind_and_score_refused():
    df = make_df(ROWS)
    assert simulate_scalp(df, _sig(), horizon=8) is not None
    assert simulate_scalp(df, _sig(kind="moon"), horizon=8) is None
    assert simulate_scalp(df, _sig(score=float("nan")),
                          horizon=8) is None
    assert simulate_scalp(df, _sig(score=101.0), horizon=8) is None
    assert simulate_scalp(df, _sig(score=-1.0), horizon=8) is None
    # Cost/buffer outside the config vocabulary refuse too.
    assert simulate_scalp(df, _sig(), horizon=8,
                          cost=10001.0) is None
    assert simulate_scalp(df, _sig(), horizon=8,
                          stop_buffer_atr=101.0) is None


# ------------------------------------------------------------ report
def test_report_book_stats_without_trade_count_withheld():
    row = mreport._book_row("x", {
        "win_rate": 60.0, "pf": 1.5, "return_pct": 10.0,
        "avg_r": 0.2, "sharpe": 1.0})
    assert "60.0" not in row and "1.50" not in row
    row = mreport._book_row("x", {
        "trades": 10.5, "win_rate": 60.0, "pf": 1.5,
        "return_pct": 10.0, "avg_r": 0.2})
    assert "60.0" not in row
    honest = mreport._book_row("x", {
        "trades": 10, "win_rate": 60.0, "pf": 1.5,
        "return_pct": 10.0, "max_dd_pct": 5.0, "sharpe": 1.0,
        "avg_r": 0.2, "avg_hold": 10})
    assert "60.0" in honest and "1.50" in honest


def test_report_sharpe_sign_contradiction_withheld():
    row = mreport._book_row("x", {
        "trades": 10, "win_rate": 60.0, "pf": 1.5,
        "return_pct": 10.0, "max_dd_pct": 5.0, "sharpe": -5.0,
        "avg_r": 0.2, "avg_hold": 10})
    assert "-5.00" not in row
    row = mreport._book_row("x", {
        "trades": 10, "win_rate": 40.0, "pf": 0.5,
        "return_pct": -10.0, "max_dd_pct": 15.0, "sharpe": 5.0,
        "avg_r": -0.2, "avg_hold": 10})
    assert "| 5.00 |" not in row


def test_report_scanned_beyond_bars_withheld():
    run = _run(n_scanned=5000, n_filtered=5000, n_simulated=100)
    text = "\n".join(mreport._mode_section(run))
    assert "5000 scanned" not in text
    honest = "\n".join(mreport._mode_section(_run()))
    assert "100 scanned" in honest


def test_report_zero_cost_book_smaller_than_real_withheld():
    run = _run(book_zero_cost={"trades": 3, "win_rate": 60.0,
                               "pf": 1.5, "return_pct": 10.0,
                               "max_dd_pct": 5.0, "sharpe": 1.0,
                               "avg_r": 0.2, "avg_hold": 10})
    text = "\n".join(mreport._mode_section(run))
    zero_row = next(ln for ln in text.splitlines()
                    if "zero cost" in ln)
    assert "| 3 |" not in zero_row
    honest = "\n".join(mreport._mode_section(_run()))
    assert "| 10 |" in next(ln for ln in honest.splitlines()
                            if "zero cost" in ln)


def test_report_routing_50_book_smaller_than_60_withheld():
    book = {"trades": 50, "win_rate": 60.0, "pf": 1.5,
            "return_pct": 10.0, "max_dd_pct": 5.0, "sharpe": 1.0,
            "avg_r": 0.2, "avg_hold": 10}
    small = dict(book, trades=5)
    study = RoutingStudy(
        bars=100, start="2024-01-01 00:00:00+00:00",
        end="2025-01-01 00:00:00+00:00", years=1.0,
        table=RouteTable(), n_signals_off=100, n_signals_on=100,
        off_book60=dict(book), off_book50=dict(small),
        on_book60=dict(book), on_book50=dict(book),
        off_shadow60={"n": 60, "avg_r": 0.1},
        on_shadow60={"n": 60, "avg_r": 0.1})
    text = "\n".join(mreport._routing_section(study))
    off50 = next(ln for ln in text.splitlines()
                 if "Routing OFF @ ≥50" in ln)
    assert "| 5 |" not in off50
    on50 = next(ln for ln in text.splitlines()
                if "Routing ON @ ≥50" in ln)
    assert "| 50 |" in on50


def test_report_naive_window_stamp_not_localized_by_guess():
    assert mreport._window("2024-01-01", "2025-01-01", 1.0)[:2] == (
        "n/a", "n/a")
    start, _end, years = mreport._window(
        "2024-01-01 00:00:00+00:00", "2025-01-01 00:00:00+00:00", 1.0)
    assert start.startswith("2024-01-01") and years == 1.0


# ------------------------------------------------------------ composed
def test_composed_honest_routes_hostile_refused_named(tmp_path):
    # Hostile identities refuse by name at their seams.
    with pytest.raises(ValueError):
        ModeConfig(name="livetrading", interval="5m", period="60d")
    bimodal = _frame(2600.0)
    bimodal.iloc[:74] = 1.08
    p = tmp_path / "bimodal.csv"
    bimodal.to_csv(p)
    assert mdata._load_cached(p, "15m", symbol="GC=F") is None
    # Honest composed path: scalp outcomes -> matrix -> mute ->
    # respelled cap lookup -> report, frame byte-identical (CoW).
    with pd.option_context("mode.copy_on_write", True):
        df = make_df(ROWS * 5)
        before = df.copy(deep=True)
        sigs = [_sig(index=i, timestamp=df.index[i].isoformat(),
                     kind="sweep_reversal")
                for i in range(2, 42)]
        outcomes = mrunner._simulate(SCALP, df, sigs,
                                     SCALP.cost_per_oz)
        pd.testing.assert_frame_equal(df, before)
    states = [_state(i, features=FeatureSet(
                index=i, phase=PhaseState(phase="trend_up")))
              for i in range(len(df))]
    table = derive_route_table(build_matrix(outcomes, states))
    assert table.cap_for("Trend-Up", "Sweep_Reversal") == 59.0
    study = RoutingStudy(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        years=0.01, cells=build_matrix(outcomes, states), table=table,
        n_signals_off=len(outcomes), n_signals_on=len(outcomes))
    assert "MUTED" in "\n".join(mreport._routing_section(study))
