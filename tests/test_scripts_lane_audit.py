"""Scripts-lane audit: degenerate entrypoint inputs are refused or
fall back loudly, never fabricate / block forever / report success
for an action not taken."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

import autostart_watchdog as wd
import compact_journal
import replay_checkpoint as ckpt
import risk_reset

from goldenswing.execution.runner import RunnerConfig

NOW = 1_700_000_000.0


# --- watchdog: poisoned starts never block a restart forever -------
def test_watchdog_inf_and_future_starts_do_not_block():
    assert wd.backoff_wait_s([float("inf")] * 5, NOW) == 0.0
    assert wd.backoff_wait_s([NOW + 10**9] * 5, NOW) == 0.0
    assert wd.backoff_wait_s([float("nan")] * 5, NOW) == 0.0
    # Real recent crash loop still backs off.
    assert wd.backoff_wait_s([NOW - 10] * 6, NOW) > 0


def test_watchdog_load_starts_filters_degenerate(tmp_path):
    state = tmp_path / "starts.json"
    state.write_text("[1e999, true, \"x\", 1700000000.0]")
    assert wd._load_starts(state) == [1700000000.0]
    state.write_text('{"a": 1}')
    assert wd._load_starts(state) == []


# --- compact_journal: garbage cutoff drops nothing ------------------
def _journal(tmp_path):
    src = tmp_path / "j.jsonl"
    src.write_text(
        '{"type": "book_judgment", "ts": "2999-01-01T00:00:00"}\n'
        '{"type": "trade", "ts": "2020-01-01"}\n')
    return src


@pytest.mark.parametrize("extra", [["--cutoff", "abc"],
                                   ["--cutoff", "9999-99-99"],
                                   ["--keep-days", "-5"]])
def test_compact_degenerate_cutoff_refused(tmp_path, extra):
    src = _journal(tmp_path)
    dst = tmp_path / "out.jsonl"
    assert compact_journal.main([str(src), str(dst), *extra]) == 2
    assert not dst.exists()


def test_compact_missing_dst_parent_refused(tmp_path):
    src = _journal(tmp_path)
    assert compact_journal.main(
        [str(src), str(tmp_path / "nope" / "x.jsonl")]) == 2


def test_compact_valid_cutoff_still_works(tmp_path):
    src = _journal(tmp_path)
    dst = tmp_path / "out.jsonl"
    assert compact_journal.main(
        [str(src), str(dst), "--cutoff", "2026-01-01"]) == 0
    assert dst.read_text().count("\n") == 2


# --- risk_reset: kill honored, blank reason refused -----------------
def test_risk_reset_kill_honored_when_not_halted(tmp_path):
    state = tmp_path / "state.json"
    # Full writer-shaped unhalted state: {"halted": false}
    # alone is a partial object and latches state_corrupt
    # (risk9a) — not the not-halted shape under test.
    from goldenswing.execution.risk import RiskGuards
    RiskGuards(state)._save()
    kill = tmp_path / "KILL"
    kill.write_text("stop")
    rc = risk_reset.main(["--reason", "operator restart",
                          "--state", str(state),
                          "--journal", str(tmp_path / "jr.jsonl"),
                          "--kill-switch", "--kill-path", str(kill)])
    assert rc == 0
    assert not kill.exists()


def test_risk_reset_blank_reason_refused(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"halted": True, "halt_reason": "x"}))
    rc = risk_reset.main(["--reason", "   ", "--state", str(state),
                          "--journal", str(tmp_path / "jr.jsonl")])
    assert rc == 2


# --- RunnerConfig: env/override degenerate falls back ---------------
def test_runner_config_env_degenerate_falls_back(monkeypatch):
    monkeypatch.setenv("GS_RISK_PCT", "nan")
    monkeypatch.setenv("GS_PAPER_BALANCE", "-100")
    monkeypatch.setenv("GS_FIXED_LOTS", "inf")
    cfg = RunnerConfig.from_env()
    assert cfg.risk_pct == 0.01
    assert cfg.paper_balance == 10_000.0
    assert cfg.fixed_lots == 0.01


def test_runner_config_env_garbage_does_not_crash(monkeypatch):
    monkeypatch.setenv("GS_RISK_PCT", "abc")
    assert RunnerConfig.from_env().risk_pct == 0.01


def test_runner_config_unknown_override_refused():
    with pytest.raises(TypeError):
        RunnerConfig.from_env(bogus_field=1)


def test_runner_config_override_degenerate_falls_back():
    cfg = RunnerConfig.from_env(paper_balance=float("nan"),
                                min_score=-50.0)
    assert cfg.paper_balance == 10_000.0
    assert cfg.min_score == 60.0
    cfg = RunnerConfig.from_env(paper_balance=500.0, min_score=0.0)
    assert cfg.paper_balance == 500.0
    assert cfg.min_score == 0.0


# --- replay_checkpoint: degenerate manifest is absent, not a crash --
def test_checkpoint_manifest_list_is_absent(tmp_path):
    (tmp_path / "checkpoint.json").write_text("[1, 2, 3]")
    assert ckpt.read_checkpoint(tmp_path, {}) is None


def test_checkpoint_manifest_traversal_is_absent(tmp_path):
    (tmp_path / "checkpoint.json").write_text(json.dumps({
        "format": 1, "params": {}, "pickle_file": "../escape.pkl",
        "pickle_sha256": "x", "ckpt_dir": "ckpt_files_x"}))
    assert ckpt.read_checkpoint(tmp_path, {}) is None


# --- walkforward / measure: non-positive params refused -------------
def test_walkforward_nonpositive_step_refused():
    import walkforward
    with pytest.raises(ValueError):
        walkforward.walkforward(None, None, 12, 0)


def test_measure_degenerate_params_refused():
    import measure_evidence
    with pytest.raises(ValueError):
        measure_evidence.measure(None, None, window=100, step=0,
                                 horizon_bars=48, spread=0.3)
    with pytest.raises(ValueError):
        measure_evidence.measure(None, None, window=100, step=1,
                                 horizon_bars=48, spread=float("nan"))
    assert math.isfinite(0.3)
