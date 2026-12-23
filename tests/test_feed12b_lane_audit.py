"""Feed round12 slice B audit: modes package, NEW degenerate shapes.

Beyond rounds 1-11: cash/dry-run/forward-test/practice/prop-firm
authority synonyms and live-gold/live-pro compounds dressing a
backtest mode as a tier, compound secret assignments
(refresh_token=/secret_key=/session_id=/pin=/passcode=) and
hf_/glpat-/npm_ shapes leaking through config refusals and report
redaction while honest token_count/session_*/pin_bar names were
nulled by strict-JSON secret-key matching, a duck route table
returning NaN/999/string caps un-muting (or crashing) the detector,
synonym/encoded phase+playbook identities (up_trend, bullish,
range_bound, base64/rot13/reversed/hex, continuation_trend,
liquidity_sweep) escaping a measured mute, junk-playbook mutes,
epsilon-avg-R muting, bytes phase/playbook identities,
authority-dressed duck modes simulating, bimodal foreign-scale
tails minting outcomes under a gold median, dict/set signal
containers, present-but-junk mode fields passing entry filters,
respelled/future/naive/half-NaN peers reading available, base32/
atbash header twins beside ``open``, impossible tz-clock stamps,
respelled routing cells dropped from the report section while the
payload exported them, a sub-floor min_n rendered as the muting
rule, junk mode fields/exit-mix/avg-hold rendered as measured, and
secret echo in modes-report argv errors.  Honest
session_*/pin_bar/token_count names survive everywhere.
"""
import io
from contextlib import redirect_stderr
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes import data as mdata
from goldenswing.modes import report as mreport
from goldenswing.modes import runner as mrunner
from goldenswing.modes.config import FAST_SCALP, SCALP, SWING, ModeConfig
from goldenswing.modes.routing import (
    CellStats,
    RouteTable,
    derive_route_table,
    matrix_rows,
    phase_group,
)
from goldenswing.modes.runner import signal_passes_mode

ROWS = [(2000, 2001, 1999, 2000.5)] * 13
SECRET = "".join(  # noqa: FLY002 - runtime-assembled fixture
    ["Zx9Q", "w8Er", "7Ty6", "Ui5O", "p4As"])


def _sig(**kw):
    base = {"index": 2, "timestamp": "t", "direction": 1,
            "score": 70.0, "kind": "continuation",
            "invalidation": 1990.0, "atr": 1.0,
            "targets": [2010.0]}
    base.update(kw)
    return GoldenSignal(**base)


def _frame(price=2000.0, periods=13, freq="15min"):
    idx = pd.date_range("2026-01-01", periods=periods,
                        freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price + 0.5, "volume": 10.0}, index=idx)


# ------------------------------------------------------------ config
@pytest.mark.parametrize("name", [
    "cash", "cash_scalp", "money_scalp", "livegold", "demogold",
    "paperpro", "liveplus", "hyperlive", "superlive", "dry_run",
    "dryrun", "forward_test", "forwardtest", "practice_account",
    "play_money", "fake_money", "prop_firm", "propfirm",
    "challenge_account", "emulator", "broker_account",
    "exchange_scalp",
])
def test_authority_synonym_compound_mode_names_refused(name):
    with pytest.raises(ValueError):
        ModeConfig(name=name, interval="5m", period="60d")
    for honest in ("session_scalp", "pin_bar_scalp",
                   "token_count_scalp", "hot_scalp", "lively_scalp",
                   "swing", "fast_scalp"):
        assert ModeConfig(name=honest, interval="5m",
                          period="60d").name == honest


def test_compound_secret_assignments_never_leak_honest_survive():
    dresses = [
        "refresh_token=" + SECRET, "access_token=" + SECRET,
        "client_secret=" + SECRET, "webhook_secret=" + SECRET,
        "secret_key=" + SECRET, "access_key=" + SECRET,
        "session_id=" + SECRET, "auth_code=" + SECRET,
        "pin=" + SECRET, "otp=" + SECRET,
        "passcode=" + SECRET, "passphrase=" + SECRET,
        "signing_key=" + SECRET,
        "hf_" + "A" * 34, "glpat-" + "C" * 20,
        "npm_" + "D" * 36, "AIza" + "B" * 35,
    ]
    for bad in dresses:
        with pytest.raises(ValueError) as exc:
            ModeConfig(name="x", interval="5m", period="60d",
                       exit_style=bad)
        assert SECRET not in str(exc.value), bad
        assert bad not in str(exc.value), bad
        assert SECRET not in mreport._redact(bad), bad
        assert bad not in mreport._redact(bad), bad
    for honest in ("token_count=42", "session_open=2000",
                   "session_bars=13", "session_high=2001",
                   "pin_bar=1"):
        with pytest.raises(ValueError) as exc:
            ModeConfig(name="x", interval="5m", period="60d",
                       exit_style=honest)
        assert honest in str(exc.value), honest
        assert mreport._redact(honest) == honest


def test_strict_secret_keys_nulled_honest_names_survive():
    strict = mreport._strict({
        "token_count": 42, "session_open": 2000.0,
        "session_bars": 13, "session_high": 2001.0, "pin_bar": 1,
        "access_token": SECRET, "session_id": SECRET,
        "secret_key": SECRET, "pin": SECRET,
        "pin_code": SECRET, "auth_code": SECRET,
        "passcode": SECRET})
    assert strict["token_count"] == 42
    assert strict["session_open"] == 2000.0
    assert strict["session_bars"] == 13
    assert strict["session_high"] == 2001.0
    assert strict["pin_bar"] == 1
    assert SECRET not in str(strict)
    assert all(strict[k] is None for k in (
        "access_token", "session_id", "secret_key", "pin",
        "pin_code", "auth_code", "passcode"))


@pytest.mark.parametrize("cap", [
    float("nan"), float("inf"), 999.0, 60.0, "59", -5.0, 0.0,
])
def test_detector_config_duck_cap_junk_fails_closed(cap):
    duck = NS(cap_for=lambda phase, pb: cap)
    cfg = SWING.detector_config(route_table=duck)
    # Corrupt cap dress caps below the gate; it never un-mutes,
    # over-mutes to a negative score, or crashes the detector.
    assert cfg.route_table.cap_for("trend_up", "breakout") == 59.0
    honest = NS(cap_for=lambda phase, pb: None)
    # feed13b snapshot shim: behaviour, not identity, rides.
    assert SWING.detector_config(
        route_table=honest).route_table.cap_for(
            "trend_up", "breakout") is None
    table = RouteTable(muted=frozenset({("trend", "breakout")}))
    cfg2 = SWING.detector_config(route_table=table)
    assert cfg2.route_table.cap_for("trend_up", "breakout") == 59.0
    assert cfg2.route_table.cap_for("expansion_up",
                                    "sweep_reversal") is None


def test_detector_config_duck_cap_raising_fails_closed():
    def boom(phase, pb):
        raise RuntimeError("cap exploded")

    cfg = SWING.detector_config(route_table=NS(cap_for=boom))
    assert cfg.route_table.cap_for("trend_up", "breakout") == 59.0


# ------------------------------------------------------------ routing
def test_synonym_encoded_phase_playbook_still_muted():
    table = RouteTable(muted=frozenset({
        ("trend", "breakout"), ("trend", "trend_continuation"),
        ("consolidation", "sweep_reversal")}))
    for phase in ("up_trend", "down_trend", "bull_trend",
                  "bearish_trend", "bullish", "bearish",
                  "bull_market", "dHJlbmRfdXA=", "dHJlbmRfdXA",
                  "geraq_hc", "pu_dnert", "7472656e645f7570"):
        assert table.cap_for(phase, "breakout") == 59.0, phase
        assert phase_group(phase) == "trend", phase
    for phase in ("range_bound", "rangebound", "choppy", "chop",
                  "sideways_market"):
        assert table.cap_for(phase, "sweep_reversal") == 59.0, phase
        assert phase_group(phase) == "consolidation", phase
    for pb in ("continuation_trend", "dHJlbmRfY29udGludWF0aW9u",
               "continuation"):
        assert table.cap_for("trend_up", pb) == 59.0, pb
    for pb in ("reversal_sweep", "liquidity_sweep", "stop_hunt",
               "sweep"):
        assert table.cap_for("consolidation", pb) == 59.0, pb
    assert table.cap_for("expansion_up", "sweep_reversal") is None
    assert phase_group("junk") == "unknown"


def test_junk_playbook_mute_is_not_a_mute():
    table = RouteTable(muted=frozenset({("trend", "moon")}))
    assert table.muted == frozenset()
    assert table.cap_for("trend_up", "moon") is None
    assert table.cap_for("trend_up", "breakout") is None
    loser = CellStats(n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0)
    assert derive_route_table(
        {("trend", "moon"): loser}).muted == frozenset()
    assert derive_route_table(
        {("trend", "breakout"): loser}).cap_for(
            "trend_up", "breakout") == 59.0
    rows = {(ph, pb): c for ph, pb, c in matrix_rows(
        {("trend", "moon"): loser})}
    assert rows[("trend", "breakout")].n == 0
    # Forged past the frozen gate, corrupt muting state still caps.
    object.__setattr__(table, "muted", frozenset({("trend", "moon")}))
    assert table.cap_for("trend_up", "breakout") == 59.0


def test_epsilon_avg_r_mints_no_mute():
    eps = CellStats(n=40, win_rate=50.0, avg_r=-1e-12,
                    total_r=-4e-11)
    assert derive_route_table(
        {("trend", "breakout"): eps}).muted == frozenset()
    real = CellStats(n=40, win_rate=50.0, avg_r=-0.001,
                     total_r=-0.04)
    assert derive_route_table(
        {("trend", "breakout"): real}).cap_for(
            "trend_up", "breakout") == 59.0


def test_bytes_phase_playbook_identity_still_muted():
    table = RouteTable(muted=frozenset({("trend", "breakout")}))
    assert table.cap_for(b"trend_up", b"breakout") == 59.0
    assert table.cap_for(bytearray(b"trend_up"),
                         bytearray(b"breakout")) == 59.0
    assert phase_group(b"trend_up") == "trend"
    assert phase_group(b"junk") == "unknown"
    assert table.cap_for(b"expansion_up", b"sweep_reversal") is None


# ------------------------------------------------------------ runner
def test_simulate_authority_duck_mode_refused():
    df = _frame()
    sig = _sig(timestamp=df.index[2])
    duck = NS(name="live_trading", exit_style="nearest_pool",
              horizon=8, stop_buffer_atr=0.25)
    with pytest.raises(ValueError):
        mrunner._simulate(duck, df, [sig], 0.45)
    anon = NS(exit_style="nearest_pool", horizon=8,
              stop_buffer_atr=0.25)
    assert len(mrunner._simulate(anon, df, [sig], 0.45)) == 1
    assert len(mrunner._simulate(SCALP, df, [sig], 0.45)) == 1


def test_simulate_bimodal_foreign_tail_refused():
    df = _frame()
    sig = _sig(timestamp=df.index[2])
    bimodal = df.copy()
    bimodal.iloc[8:, :4] = 1.08  # gold median, foreign tail
    for mode in (SCALP, SWING):
        with pytest.raises(ValueError):
            mrunner._simulate(mode, bimodal, [sig], 0.45)
    assert len(mrunner._simulate(SCALP, df, [sig], 0.45)) == 1


@pytest.mark.parametrize("signals", [
    {"a": "sig"}, "sig", b"sig", {"sig"}, frozenset({"sig"}),
])
def test_simulate_junk_signal_container_refused(signals):
    with pytest.raises(ValueError):
        mrunner._simulate(SCALP, _frame(), signals, 0.45)
    df = _frame()
    sig = _sig(timestamp=df.index[2])
    assert len(mrunner._simulate(SCALP, df, (sig,), 0.45)) == 1


def test_signal_passes_present_junk_mode_fields_refused():
    sig = _sig()
    state = NS(index=2, timestamp="t", killzone=True,
               bull_disp_3=1.3, bear_disp_3=0.0)
    base = {"killzone_only": False, "allowed_kinds": None,
            "min_displacement": 0.0}
    for junk in ({"exit_style": "live_trading"},
                 {"allowed_kinds": {"continuation", "moon"}},
                 {"cost_per_oz": -1.0}, {"cost_per_oz": 99999.0},
                 {"horizon": 0}, {"horizon": 10 ** 9},
                 {"interval": "9999d"}, {"interval": "15M"}):
        assert signal_passes_mode(
            NS(**{**base, **junk}), state, sig) is False, junk
    assert signal_passes_mode(NS(**base), state, sig)
    assert signal_passes_mode(FAST_SCALP, state, sig)


def test_peer_identity_clock_and_nan_fail_closed():
    gold = _frame(periods=200)
    silver = _frame(price=30.0, periods=200)
    dollar = _frame(price=100.0, periods=200)
    _own, available = mrunner._own_peers(
        {"silver": silver, "dollar": dollar}, gold)
    assert available == {"silver": True, "dollar": True}
    gold_scale = _frame(periods=200)
    for slot in ("Silver", "SILVER", "Dollar", "dxy", "moon"):
        _own, available = mrunner._own_peers({slot: gold_scale}, gold)
        assert available == {slot: False}, slot
    future = _frame(price=30.0, periods=200)
    future.index = pd.date_range("2099-01-01", periods=200,
                                 freq="15min", tz="UTC")
    assert mrunner._own_peers({"silver": future}, gold)[1] == {
        "silver": False}
    naive = _frame(price=30.0, periods=200)
    naive.index = naive.index.tz_localize(None)
    assert mrunner._own_peers({"silver": naive}, gold)[1] == {
        "silver": False}
    half_nan = _frame(price=30.0, periods=200)
    half_nan.iloc[::2, :4] = float("nan")
    assert mrunner._own_peers({"silver": half_nan}, gold)[1] == {
        "silver": False}


# ------------------------------------------------------------ data
@pytest.mark.parametrize("twin", ["N5YGK3Q=", "N5YGK3Q", "lkvm"])
def test_encoded_header_twin_beside_open_refused(twin):
    frame = _frame()
    frame[twin] = 1.08
    assert mdata._numeric_ohlcv(frame) is False
    for honest in ("pin_bar", "token_count", "session_high",
                   "session_bars", "spread"):
        frame = _frame()
        frame[honest] = 1.0
        assert mdata._numeric_ohlcv(frame) is True, honest


def test_tz_clock_impossible_stamps_refused(tmp_path):
    honest = ["2026-01-01 00:00:00+00:00",
              "2026-01-01 00:15:00+00:00"]
    assert mdata._has_tz_clock(honest) is True
    for bad in ("2026-01-01 99:99:00+00:00",
                "2026-01-01 24:00:00+00:00",
                "2026-02-30 00:00:00+00:00",
                "2026-13-01 00:00:00+00:00"):
        assert mdata._has_tz_clock([bad, honest[1]]) is False, bad
    frame = _frame(periods=150)
    cache = tmp_path / "gold.csv"
    frame.to_csv(cache)
    assert mdata._load_cached(cache, "15m", symbol="GC=F") is not None


# ------------------------------------------------------------ report
def _run(name="swing", interval="1h", **mode_kw):
    mode = {"name": name, "interval": interval,
            "killzone_only": False, "exit_style": "swing_v2",
            "threshold": 60.0, "allowed_kinds": None,
            "cost_per_oz": 0.45, "horizon": 72,
            "min_displacement": 0.0}
    mode.update(mode_kw)
    return NS(
        mode=NS(**mode), bars=100,
        start="2024-01-01 00:00:00+00:00",
        end="2025-01-01 00:00:00+00:00", years=1.0,
        peers_available={}, n_scanned=10, n_filtered=10,
        n_simulated=10,
        book={"trades": 5, "win_rate": 60.0, "pf": 1.5,
              "return_pct": 5.0, "max_dd_pct": 2.0, "sharpe": 1.0,
              "avg_r": 0.2, "avg_hold": 3.0},
        book_zero_cost={}, shadow={}, shadow60={},
        cost_r_mean=0.1, cost_r_median=0.1, cost_r_p90=0.2,
        exit_mix={"target": 60.0, "stop": 40.0})


def _study(**kw):
    base = {"table": RouteTable(), "n_signals_off": 40,
            "n_signals_on": 40,
            "start": "2024-01-01 00:00:00+00:00",
            "end": "2025-01-01 00:00:00+00:00", "years": 1.0,
            "cells": {}, "off_book60": {}, "on_book60": {},
            "off_book50": {}, "on_book50": {},
            "off_shadow60": {}, "on_shadow60": {}}
    base.update(kw)
    return NS(**base)


def test_report_routing_respelled_cell_and_min_n_floor():
    cells = {("Trend", "Breakouts"): CellStats(
        n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0)}
    table = NS(min_n=1, cap=59.0, golden_threshold=60.0,
               muted={("trend", "breakout")})
    study = _study(table=table, cells=cells)
    text = "\n".join(mreport._routing_section(study))
    assert "40 /" in text
    assert "MUTED" in text
    assert "n ≥ 30" in text
    payload = mreport._routing_payload(_study(
        table=NS(muted={("trend", "breakout"),
                        ("Trend", "Breakouts")})))
    assert payload["muted"] == ["trend|breakout"]


@pytest.mark.parametrize("mode_kw,needle", [
    ({"exit_style": "live_trading"}, "exit=unknown"),
    ({"threshold": 999.0}, "Book @ ≥n/a"),
    ({"threshold": 0.0}, "Book @ ≥n/a"),
    ({"allowed_kinds": {"moon"}}, "allowed_kinds=unknown"),
    ({"horizon": 0}, "horizon=n/a"),
    ({"min_displacement": 999.0}, "min_displacement=n/a"),
    ({"cost_per_oz": 99999.0}, "cost=$n/a"),
    ({"interval": "9999d"}, "(unknown)"),
])
def test_report_junk_mode_fields_render_unknown(mode_kw, needle):
    text = "\n".join(mreport._mode_section(_run(**mode_kw)))
    assert needle in text
    assert "live_trading" not in text
    honest = "\n".join(mreport._mode_section(_run()))
    assert "exit=swing_v2" in honest
    assert "Book @ ≥60" in honest


def test_report_exit_mix_vocab_and_avg_hold_geometry():
    run = _run()
    run.exit_mix = {"moon": 100.0}
    text = "\n".join(mreport._mode_section(run))
    assert "moon" not in text
    assert "exit mix: unknown" in text
    honest = "\n".join(mreport._mode_section(_run()))
    assert "target 60.0%" in honest
    book = {"trades": 10, "win_rate": 50.0, "pf": 1.5,
            "return_pct": 5.0, "max_dd_pct": 2.0, "sharpe": 1.0,
            "avg_r": 0.2, "avg_hold": 0.0}
    assert mreport._book_row("x", book).rstrip().endswith("n/a |")
    book["avg_hold"] = 1.05  # 10.5 integer holds: impossible
    assert mreport._book_row("x", book).rstrip().endswith("n/a |")
    book["avg_hold"] = 1.5
    assert "1.5" in mreport._book_row("x", book)


def test_main5_argv_secret_never_echoed():
    for argv in (["--token=" + SECRET],
                 ["--refresh-data=" + SECRET],
                 [SECRET], ["--unknown", SECRET]):
        err = io.StringIO()
        with redirect_stderr(err), pytest.raises(SystemExit) as exc:
            mreport.main5(argv)
        assert exc.value.code == 2
        assert SECRET not in err.getvalue(), argv
        assert "usage:" in err.getvalue()
