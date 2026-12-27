"""Runbook demo-field operator walk.

The 25-key provenance label names the authorising demo,
but the operator walk could not see it: CLI summaries
printed kind/verified only, the runner's bundle env vars
were undocumented, a declared identity-change waiver had
no runner door, and mint refusal downgraded silently to
fixture. These pins keep the walk checkable end to end.
Forecast BLOCKED, live_allowed=false throughout.
"""
import json
import subprocess
import sys
from pathlib import Path

from goldenswing.execution.terminal_snapshot_runbook import (
    runbook, verify_bundle)

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_runbook_step8_demo_field_check():
    book = runbook()
    steps = {s["id"]: s for s in book["steps"]}
    assert steps["demo_field_check"]["order"] == 8
    text = steps["demo_field_check"]["instruction"]
    for name in ("GS_FORECAST_TERMINAL_BUNDLE",
                 "GS_FORECAST_TERMINAL_DEMO_BUNDLE",
                 "GS_FORECAST_ALLOW_DEMO_IDENTITY_CHANGE=1",
                 "demo_bundle_hash", "17-key"):
        assert name in text
    assert book["live_allowed"] is False


def test_verify_checks_include_demo_field_check():
    verdict = verify_bundle({}, identity_key="x" * 40)
    checks = {c["id"]: c["status"] for c in verdict["checks"]}
    assert "demo_field_check" in checks
    assert verdict["live_allowed"] is False


def test_cli_runbook_prints_demo_field_step():
    out = subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_snapshot_runbook.py"),
         "--runbook"], capture_output=True, text=True,
        timeout=60)
    assert out.returncode == 0
    book = json.loads(out.stdout)
    assert book["steps"][-1]["id"] == "demo_field_check"


def test_cli_summaries_surface_demo_fields():
    terminal = _read("scripts/terminal_snapshot_runbook.py")
    for name in ("demo_scope=", "demo_gap_seconds=",
                 "demo_bundle_hash=", "demo_key_id="):
        assert name in terminal
    pipeline = _read("scripts/forecast_fresh_pipeline.py")
    assert "demo_identity_change_declared=" in pipeline
    assert "demo_scope=" in pipeline
    remeasure = _read("scripts/forecast_fresh_remeasure.py")
    assert "demo_identity_change_declared=" in remeasure
    assert "provenance=" in remeasure


def test_runner_declared_change_door_and_named_refusal():
    runner = _read("goldenswing/execution/mt5_runner.py")
    assert "GS_FORECAST_ALLOW_DEMO_" in runner
    assert "allow_demo_identity_change_" in runner
    assert "env_must_be_0_or_1" in runner
    assert 'expected_environment="real"' in runner
    assert "forecast live provenance " in runner
    assert "refused: reason=%s " in runner
    docs = _read("docs/TERMINAL_SNAPSHOT_RUNBOOK.md")
    assert "GS_FORECAST_TERMINAL_DEMO_BUNDLE" in docs
    assert "demo_identity_change_declared" in docs
    fit = _read("docs/FORECAST_FIT_BUNDLE_RUNBOOK.md")
    assert "Operator demo-field check" in fit


def test_capture_cli_build_sha_flags_walkable():
    out = subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_snapshot.py"),
         "--help"], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0
    assert "--build-sha" in out.stdout
    assert "--expected-build-sha" in out.stdout
    for command in runbook()["commands"].values():
        assert "password" not in command


def test_terminal_clis_refuse_abbreviated_flags():
    for script, flag in (
            ("terminal_snapshot_runbook.py", "--runb"),
            ("terminal_snapshot.py", "--sym")):
        out = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script),
             flag], capture_output=True, text=True, timeout=60)
        assert out.returncode == 2, script


def test_terminal_cli_refuses_duplicate_demo_flag():
    out = subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_snapshot_runbook.py"),
         "--demo-manifest", "a.json",
         "--demo-manifest", "b.json"],
        capture_output=True, text=True, timeout=60)
    assert out.returncode == 2
    assert "duplicate flag" in out.stderr
