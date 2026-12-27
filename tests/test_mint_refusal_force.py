"""Mint refusal enum + force re-evaluation.

Mint refusal was a bare None (silent fixture downgrade) and
the fresh gate re-ran only on a new complete block, which
can outlive the 900s bundle window. Diagnosed mint returns
a closed-enum reason; GS_FORECAST_FORCE_FRESH_GATE nonce
forces one re-evaluation. BLOCKED, live_allowed=false.
"""
import hashlib
import hmac
import json
from pathlib import Path

import pandas as pd
import pytest

from goldenswing.forecast.fresh_pipeline import (
    force_reeval_due, valid_force_nonce)
from goldenswing.forecast.provenance import (
    MINT_REFUSAL_REASONS, frame_sources, identity_key_id,
    mint_live_provenance, mint_live_provenance_diagnosed)

ROOT = Path(__file__).resolve().parent.parent
KEY = "i" * 40
CAPTURED = pd.Timestamp.now(tz="UTC")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)


def _frames():
    idx = pd.date_range(end=CAPTURED.floor("h"), periods=10,
                        freq="h", tz="UTC")
    frame = pd.DataFrame(
        {"open": 1.0, "high": 2.0, "low": 0.5,
         "close": 1.5, "spread": 20.0}, index=idx)
    return {tf: frame.copy()
            for tf in ("M5", "M15", "H1", "H4", "D1")}


def _verdict(**over):
    verdict = {
        "schema":
            "goldenswing-terminal-snapshot-runbook-verdict/1",
        "status": "complete", "ok": True,
        "require_live": True, "proof_level": "live_terminal",
        "capture_authenticity_proven": False,
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "symbol": "XAUUSD", "symbol_digits": 2,
        "symbol_point": 0.01, "terminal_build": 4755,
        "identity_binding_version": 3,
        "environment": "real",
        "source": "live_terminal",
        "captured_at": CAPTURED.isoformat(),
        "demo_first": {
            "required": True, "satisfied": True,
            "scope": "demo_bundle_reverified_bound",
            "gap_seconds": 3600, "max_gap_seconds": 86400,
            "demo_bundle_hash": "1" * 64,
            "demo_captured_at": (
                CAPTURED
                - pd.Timedelta(seconds=3600)).isoformat(),
            "demo_key_id": identity_key_id(KEY),
            "demo_identity_binding_version": 3,
            "demo_rebind_proof_hash": None,
            "demo_rebound_at": None},
        "owed": ["capture_authenticity_owed"],
        "findings": [], "inconsistent_findings": [],
        "blocked_findings": [], "live_allowed": False,
        "promotion_authorized": False, "sent": False,
        "external_send": False, "deleted": False,
        "manifest_hash": "f" * 64, "bundle_hash": "0" * 64,
        "frame_sources": frame_sources(_frames()),
        "key_id": identity_key_id(KEY)}
    verdict.update(over)
    body = {k: v for k, v in verdict.items()
            if k not in ("verdict_hash", "verdict_hmac")}
    verdict["verdict_hmac"] = hmac.new(
        KEY.encode(),
        b"terminal-runbook-verdict-v1:" + json.dumps(
            body, sort_keys=True, separators=(",", ":"),
            ensure_ascii=True, default=str).encode(),
        hashlib.sha256).hexdigest()
    verdict["verdict_hash"] = hashlib.sha256(json.dumps(
        verdict, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()
    return verdict


def _diag(verdict):
    return mint_live_provenance_diagnosed(
        verdict, _frames(), symbol="XAUUSD")


def test_mint_success_reason_none_and_wrapper_parity():
    token, reason = _diag(_verdict())
    assert token is not None and reason is None
    assert mint_live_provenance(
        _verdict(), _frames(), symbol="XAUUSD") is not None
    assert mint_live_provenance(
        {}, _frames(), symbol="XAUUSD") is None


def test_refusal_reasons_exact_and_closed():
    assert _diag({}) == (None, "verdict_shape")
    assert _diag(_verdict(environment="demo")) == (
        None, "environment_or_demo_unsatisfied")
    demo = dict(_verdict()["demo_first"],
                scope="demo_rebind_attested")
    assert _diag(_verdict(demo_first=demo)) == (
        None, "demo_scope_not_mint_eligible")
    old = CAPTURED - pd.Timedelta(seconds=3600)
    demo = dict(_verdict()["demo_first"],
                demo_captured_at=(
                    old - pd.Timedelta(seconds=3600)
                ).isoformat())
    assert _diag(_verdict(
        captured_at=old.isoformat(),
        demo_first=demo)) == (
            None, "bundle_age_outside_900s")
    forged = _verdict()
    forged["verdict_hmac"] = "a" * 64
    assert _diag(forged) == (None, "verdict_hmac_mismatch")
    for reason in ("verdict_shape",
                   "bundle_age_outside_900s"):
        assert reason in MINT_REFUSAL_REASONS
    assert all(type(r) is str and r.islower()
               for r in MINT_REFUSAL_REASONS)


def test_force_nonce_once_per_distinct_value():
    assert force_reeval_due({}, "retry-1") is True
    state = {"fresh_gate_force_nonce": "retry-1"}
    assert force_reeval_due(state, "retry-1") is False
    assert force_reeval_due(state, "retry-2") is True
    assert force_reeval_due(None, "retry-1") is True
    seen = {"fresh_gate_force_nonces": ["a-1", "b-2"]}
    assert force_reeval_due(seen, "a-1") is False
    assert _diag(_verdict(owed=123)) == (
        None, "verdict_shape")
    for bad in (None, "", "has space", "x" * 65, "0", "false", "a" * 64,
                "tab\there", 123, True):
        assert valid_force_nonce(bad) is False
        assert force_reeval_due({}, bad) is False


def test_runner_and_docs_wire_force_and_reason():
    runner = (ROOT / "goldenswing/execution/mt5_runner.py"
              ).read_text(encoding="utf-8")
    assert "GS_FORECAST_FORCE_FRESH_GATE" in runner
    assert "mint_live_provenance_diagnosed" in runner
    assert "refused: reason=%s " in runner
    assert "fresh_gate_force_nonce" in runner
    docs = (ROOT / "docs/TERMINAL_SNAPSHOT_RUNBOOK.md"
            ).read_text(encoding="utf-8")
    assert "GS_FORECAST_FORCE_FRESH_GATE" in docs
    assert "MINT_REFUSAL_REASONS" in docs
    from goldenswing.execution.terminal_snapshot_runbook \
        import runbook
    book = runbook()
    step8 = {s["id"]: s for s in book["steps"]}[
        "demo_field_check"]["instruction"]
    assert "GS_FORECAST_FORCE_FRESH_GATE" in step8
    assert book["live_allowed"] is False
