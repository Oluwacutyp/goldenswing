"""Spread-source naming + health terminal-build scoring.

Friction pricing basis was unnamed: tick-median vs bar
points, bound point vs fixture/hardcoded default, absent
column, caller-supplied array all read alike downstream,
and zero/epsilon spread survived as free execution in the
fresh lanes. Health identity_drift warned build changes in
continuity but never scored them. Synthetic only;
forecast BLOCKED, live_allowed=false.
"""
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))

from goldenswing.forecast.friction import (  # noqa: E402
    measure_friction, merge_spread_coverage_sourced)
from goldenswing.forecast.fresh_pipeline import (  # noqa: E402
    check_provenance_artifact, evaluate_frames)
from goldenswing.forecast.governance import (  # noqa: E402
    evaluate_gates)


def _hours(n=4):
    return pd.date_range("2026-12-01", periods=n, freq="h",
                         tz="UTC")


def test_mixed_tick_bar_fired_mix_named():
    idx = _hours()
    tick = pd.Series([0.20, 0.21], index=idx[:2])
    bar = pd.Series([0.24, 0.25, 0.26, 0.27], index=idx)
    spreads, sources = merge_spread_coverage_sourced(tick, bar)
    assert list(sources) == ["tick_median", "tick_median",
                             "bar_spread", "bar_spread"]
    out = measure_friction(
        idx, [0.9] * 4, [0.1] * 4, [1, 1, 1, 0],
        [0, 0, 0, 1], [10.0] * 4, spreads, threshold=0.6,
        spread_sources=sources)
    assert out["n_signals"] == 4
    assert out["n_tick_median"] == 2
    assert out["n_bar_spread"] == 2
    assert out["spread_source"].startswith("mixed_tick_median")
    # Tick hours covering zero fired signals price nothing:
    # fire only the bar hours.
    out2 = measure_friction(
        idx, [0.1, 0.1, 0.9, 0.9], [0.2, 0.2, 0.1, 0.1],
        [0, 0, 1, 1], [1, 1, 0, 0], [10.0] * 4, spreads,
        threshold=0.6, spread_sources=sources)
    assert out2["n_tick_median"] == 0
    assert out2["spread_source"] == (
        "h1_bar_spread_points_x_hardcoded_xauusdm_point")


def _gates(friction):
    return evaluate_gates(
        system="forecast-test",
        oos={"n_holdout": 100, "auc_up": 0.7, "auc_dn": 0.7,
             "horizon": 24},
        calibration={"n": 100, "ece": 0.01},
        friction=friction,
        stability={"chunks": [{"n": 34, "auc": 0.7},
                              {"n": 33, "auc": 0.7},
                              {"n": 33, "auc": 0.7}],
                   "pooled_auc": 0.7})


def test_governance_preserves_and_judges_source():
    ok = _gates({"n_signals": 20, "n_refused": 0,
                 "hit_rate": 0.65,
                 "spread_source":
                     "tick_median_hourly_price_spread",
                 "n_tick_median": 20, "n_bar_spread": 0})
    measured = ok["gates"]["friction"]["measured"]
    assert measured["spread_source"] == (
        "tick_median_hourly_price_spread")
    assert measured["n_tick_median"] == 20
    bad = _gates({"n_signals": 20, "n_refused": 0,
                  "hit_rate": 0.65,
                  "spread_source": "made_up_source"})
    assert bad["gates"]["friction"]["verdict"] == "FAIL"
    mixed_bad = _gates({
        "n_signals": 20, "n_refused": 0, "hit_rate": 0.65,
        "spread_source":
            "mixed_tick_median_and_h1_bar_spread_points_"
            "x_hardcoded_xauusdm_point",
        "n_tick_median": 20, "n_bar_spread": 0})
    assert mixed_bad["gates"]["friction"]["verdict"] == "FAIL"
    legacy = _gates({"n_signals": 20, "n_refused": 0,
                     "hit_rate": 0.65})
    assert legacy["gates"]["friction"]["measured"][
        "spread_source"] == "unbound_legacy"


def _frames(spread=240.0):
    frames = {}
    end = pd.Timestamp.now(tz="UTC").floor("h")
    for tf, freq, periods in (
            ("M5", "5min", 7200), ("M15", "15min", 2400),
            ("H1", "h", 600), ("H4", "4h", 200),
            ("D1", "D", 100)):
        idx = pd.date_range(end=end, periods=periods,
                            freq=freq, tz="UTC")
        wave = 2400.0 + 10.0 * np.sin(
            np.arange(periods) / 7.0)
        frame = pd.DataFrame(
            {"open": wave, "high": wave + 5.0,
             "low": wave - 5.0, "close": wave + 1.0,
             "volume": 100.0}, index=idx)
        if spread is not None:
            frame["spread"] = spread
        frames[tf] = frame
    return frames


def test_fresh_payload_names_fixture_and_absent_source():
    payload = evaluate_frames(_frames())
    assert payload["friction_spread_source"] == (
        "h1_bar_spread_points_x_fixture_default_point")
    assert payload["live_allowed"] is False
    measured = payload["variants"]["expanding_all"][
        "verdict"]["gates"]["friction"]["measured"]
    assert measured["spread_source"] == (
        "h1_bar_spread_points_x_fixture_default_point")
    absent = evaluate_frames(_frames(spread=None))
    assert absent["friction_spread_source"] == (
        "h1_bar_spread_absent_refused_at_friction_gate")
    # Legacy root without the source refuses by name.
    legacy = dict(payload)
    del legacy["friction_spread_source"]
    checked = check_provenance_artifact(legacy)
    assert "legacy_no_friction_spread_source" in (
        checked["findings"])
    assert checked["verified"] is False
    # Bound source dressed onto fixture provenance refuses.
    dressed = dict(payload)
    dressed["friction_spread_source"] = (
        "h1_bar_spread_points_x_bound_symbol_point")
    checked2 = check_provenance_artifact(dressed)
    assert "friction_spread_source_inconsistent" in (
        checked2["findings"])


def test_zero_spread_refused_not_free():
    payload = evaluate_frames(_frames(spread=0.0))
    entry = payload["variants"]["expanding_all"]
    measured = entry["verdict"]["gates"]["friction"]["measured"]
    # Every fired signal refused: zero spread is corrupt,
    # never surviving friction-free.
    assert measured["n_bar_spread"] == 0
    if entry["fired"]:
        assert measured["n_refused"] == entry["fired"]


def _health(builds):
    import test_terminal_health as h
    bundles = []
    for i, build in enumerate(builds):
        fake = h.FakeMT5(
            h.NOW + i * h.HOUR,
            terminal=h.Terminal(True, build))
        kept = h.bundle(h.NOW + i * h.HOUR, fake,
                        with_snapshot=True)
        kept["snapshot"]["source"] = "live_terminal"
        kept["manifest"]["source"] = "live_terminal"
        kept["manifest"]["proof_level"] = "live_terminal"
        kept["receipt"]["source"] = "live_terminal"
        bundles.append(h.rehash(kept))
    # Real bundle last for demo-first chronology.
    fake = h.FakeMT5(
        h.NOW + len(builds) * h.HOUR,
        account=h.Account(123456, "Broker", 10000.0,
                          10010.0, 9990.0, "USD", 2),
        terminal=h.Terminal(True, builds[-1]))
    kept = h.bundle(h.NOW + len(builds) * h.HOUR, fake,
                    with_snapshot=True)
    kept["snapshot"]["source"] = "live_terminal"
    kept["manifest"]["source"] = "live_terminal"
    kept["manifest"]["proof_level"] = "live_terminal"
    kept["receipt"]["source"] = "live_terminal"
    bundles.append(h.rehash(kept))
    receipt = h.score(
        bundles, now=h.NOW + (len(builds) + 1) * h.HOUR)
    return h.component(receipt, "identity_drift"), receipt


def test_health_build_upgrade_healthy_downgrade_degraded():
    drift, receipt = _health([4755, 4800])
    assert drift["basis"]["checks"][
        "terminal_build_no_downgrade_all_environments"]
    assert drift["basis"]["terminal_build_transitions"] >= 1
    assert drift["grade"] == "healthy"
    assert drift["score_bps"] == 10000
    drift2, _ = _health([4800, 4755])
    assert not drift2["basis"]["checks"][
        "terminal_build_no_downgrade_all_environments"]
    assert drift2["basis"]["terminal_build_downgrades"] >= 1
    assert drift2["grade"] == "degraded"
    assert drift2["score_bps"] == 8333
    assert any(w.startswith("terminal_build_downgrade")
               for w in drift2["warnings"])
