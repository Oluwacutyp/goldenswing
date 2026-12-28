"""Harness/QM reruns name their populations.

The harness proof ran only qm_m15 + levels_qm while citing
harness numbers after every other producer was stamped —
newly stamped populations never entered the proof, and the
QM rerun scripts dropped filtered/sim-none/overlap touches
silently, so rerun numbers carried no denominator.  Every
population is now named with role/frame, excluded producers
are named with reasons, failures are named data, and QM
accounting reconciles touches = filtered + censored + rows.
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


proof = _load("research_harness_proof")
checklist = _load("qm_checklist_replay")
validity = _load("qm_validity_replay")
candles = _load("candles_replay")


def _bars(n=6, freq="15min"):
    idx = pd.date_range("2026-01-05", periods=n, freq=freq,
                        tz="UTC")
    df = pd.DataFrame({
        "open": [4000.0] * n, "high": [4001.0] * n,
        "low": [3999.0] * n, "close": [4000.0] * n,
        "spread_usd": [0.24] * n}, index=idx)
    df.attrs["symbol"] = "XAUUSD"
    return df


def _cand():
    sig = SimpleNamespace(direction=1, entry_ref=4000.0,
                          invalidation=3990.0, index=0)
    outcome = SimpleNamespace(
        signal=sig, entry_index=1, exit_index=3,
        exit_reason="target", r_net=1.976, r_gross=2.0,
        r_risk_usd=10.0, precharged_spread_usd=0.24)
    return SimpleNamespace(outcome=outcome, playbook="x")


def test_population_registry_names_roles_and_frames():
    names = [n for n, _r, _f, _m, _c in proof.POPULATIONS]
    assert len(names) == len(set(names))
    core = {n for n, r, _f, _m, _c in proof.POPULATIONS
            if r == "core"}
    assert core == {"qm_m15", "levels_qm"}
    frames = {n: f for n, _r, f, _m, _c in proof.POPULATIONS}
    # H1 producers must not scan on M15 (spacing gate zeroes
    # them, which read as a wiped population).
    for name in ("inversion", "judas_swing", "killzone_open",
                 "order_block", "retracement_trap",
                 "turtle_soup", "v_reversal", "fvg_limit"):
        assert frames[name] == "H1", name
    assert frames["fvg_edge_m15"] == "M15"
    assert frames["fvg_limit_h4"] == "H4"
    # Stamped producers the proof cannot run are named
    # excluded, never implied covered.
    for name in ("fvg_midline", "macd_momentum", "narrative",
                 "range_regime", "registered_earners",
                 "trend_following", "experiments"):
        assert name in proof.EXCLUDED_POPULATIONS, name
        assert name not in names, name


def test_collect_names_frame_unavailable_and_scan_failure():
    frames = {"M15": _bars(), "H4": _bars(freq="4h"),
              "H1": None}
    factories = {
        "qm_m15": lambda ctx, fr: [_cand()],
        "levels_qm": lambda ctx, fr: [],
        "fvg_edge_m15": lambda ctx, fr: 1 / 0,
        "fvg_limit_h4": lambda ctx, fr: "not-a-list",
    }
    populations, failures = proof.collect_populations(
        frames, 1.0, factories=factories)
    assert populations["qm_m15"][2] == 1
    assert len(populations["qm_m15"][0]) == 1
    assert populations["levels_qm"][2] == 0
    # Every H1 population named unavailable, none zeroed.
    for name, _r, frame, _m, _c in proof.POPULATIONS:
        if frame == "H1":
            assert failures[name] == "frame_unavailable:H1"
            assert name not in populations
    assert failures["fvg_edge_m15"].startswith(
        "scan_failed:ZeroDivisionError")
    assert failures["fvg_limit_h4"].startswith(
        "scan_failed:TypeError")


def test_collect_scans_extended_on_own_frame():
    seen = {}

    def factory(ctx, fr):
        seen["bars"] = len(ctx.df)
        return [_cand()]

    frames = {"M15": _bars(6), "H4": _bars(6, "4h"),
              "H1": _bars(9, "1h")}
    populations, failures = proof.collect_populations(
        frames, 1.0, factories={
            "qm_m15": lambda c, f: [],
            "levels_qm": lambda c, f: [],
            "inversion": factory,
            "judas_swing": lambda c, f: [],
            "killzone_open": lambda c, f: [],
            "order_block": lambda c, f: [],
            "retracement_trap": lambda c, f: [],
            "turtle_soup": lambda c, f: [],
            "v_reversal": lambda c, f: [],
            "fvg_limit": lambda c, f: [],
            "fvg_limit_h4": lambda c, f: [],
            "fvg_edge_m15": lambda c, f: []})
    assert failures == {}
    assert seen["bars"] == 9  # H1 frame, not M15
    samples, reasons, n, role, frame = populations["inversion"]
    assert (n, role, frame) == (1, "extended", "H1")
    assert len(samples) + sum(reasons.values()) == n


def test_qm_rerun_bases_name_charge_and_staleness():
    for basis in (checklist.POPULATION_BASIS,
                  validity.POPULATION_BASIS):
        assert "charged once" in basis
        assert "counted" in basis
    src = (ROOT / "scripts" / "candles_replay.py").read_text()
    assert "population_basis" in src
    assert "rerun supersedes" in src


def test_validity_stats_accounting_reconciles():
    trades = [
        {"touch": 0, "exit": 5, "r": 1.0, "reason": "tp"},
        {"touch": 3, "exit": 8, "r": -1.0, "reason": "sl"},
        {"touch": 9, "exit": 12, "r": 0.5, "reason": "tp"},
        {"touch": "junk", "exit": 1, "r": 9.0},
        "not-a-dict",
    ]
    out = validity.stats(trades, 100)
    assert out["valid_trades"] == 3
    assert out["invalid_rows_dropped"] == 2
    assert out["kept_nonoverlap"] == 2
    assert out["overlap_dropped"] == 1
    assert out["valid_trades"] == (
        out["kept_nonoverlap"] + out["overlap_dropped"])


def test_frame_problem_names_wrong_clock_and_disjoint_era():
    m15 = _bars(200, "15min")
    h1 = _bars(100, "1h")
    assert proof.frame_problem("M15", m15, m15) is None
    assert proof.frame_problem("H1", h1, m15) is None
    # H4 bars in the H1 file: loader-divisible, wrong clock.
    wrong = _bars(100, "4h")
    problem = proof.frame_problem("H1", wrong, m15)
    assert problem and "wrong-frame" in problem
    # Disjoint era H1.
    idx = pd.date_range("2020-01-01", periods=100, freq="1h",
                        tz="UTC")
    old = h1.copy()
    old.index = idx
    problem = proof.frame_problem("H1", old, m15)
    assert problem and "disjoint" in problem


def test_checklist_empty_population_has_columns():
    # Zero rows must reach INCONCLUSIVE stats, not crash on
    # R.wait in main (breaker blocker).
    import pandas as _pd
    R = _pd.DataFrame([], columns=[
        "touch", "dir", "time", "r", "wait", "qm_level",
        "_tc", "conviction", "rej"])
    assert checklist.stats(R, "empty") == 0
    assert len(R[R.wait <= 4]) == 0
