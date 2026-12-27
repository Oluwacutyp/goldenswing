"""Account-environment surfacing in provenance label.

The bound export identity names demo/real/contest, but
the persisted 25-key label dropped it: a demo-account fit
export and a real-account one were indistinguishable
downstream except via one-way hashes. The label is now
29 keys with account_environment inside the attestation
(export: bound value; live: real, explicit slot; fixture:
null). Legacy 25-key refuses even re-signed, never
relabelled. Surfacing is record-keeping, not a gate
change: forecast BLOCKED, live_allowed=false throughout.
Synthetic fixtures only.
"""
import copy
import hashlib
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast.fresh_pipeline import (
    _evaluate_fresh_core, _payload_clean,
    _provenance_state, _provenance_verified_state,
    check_provenance_artifact)
from goldenswing.forecast.provenance import (
    attest_export_report, bind_export_identity,
    frame_sources, identity_key_id,
    mint_export_provenance, sign_payload,
    verify_payload_attestation)

ROOT = Path(__file__).resolve().parent.parent
KEY = "t" * 40


def _payload(monkeypatch, environment):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    block, blockers = bind_export_identity({
        "terminal_build": 4755,
        "server": "FixtureServer", "login": 12345678,
        "environment": environment, "currency": "USD",
        "symbol": "XAUUSDm", "digits": 3, "point": 0.001},
        KEY)
    assert not blockers
    idx = pd.date_range("2026-12-01", periods=10, freq="h",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": 1.0, "high": 2.0, "low": 0.5,
         "close": 1.5, "spread": 20.0}, index=idx)
    frames = {tf: frame.copy()
              for tf in ("M5", "M15", "H1", "H4", "D1")}
    report = {
        "fit_for_remeasure": True, "live_allowed": False,
        "promotion_authorized": False, "blockers": [],
        "export_files": [
            {"timeframe": tf, "sha256": c * 64}
            for tf, c in zip(
                ("M5", "M15", "H1", "H4", "D1"), "abcde")],
        "manifest_claims": {
            "manifest_hash": "f" * 64,
            "manifest_hash_valid": True},
        "export_identity": block, "identity_bound": True,
        "frame_sources": frame_sources(frames)}
    report["verification_hash"] = hashlib.sha256(
        json.dumps(report, sort_keys=True, default=str,
                   allow_nan=False).encode()).hexdigest()
    report["key_id"] = identity_key_id(KEY)
    report["report_attestation_hmac"] = \
        attest_export_report(report, KEY)
    token = mint_export_provenance(report, frames)
    assert token is not None
    assert token.account_environment == environment
    now = datetime.now(timezone.utc).isoformat()
    evaluated = {
        "cap_timestamp": now,
        "evaluated_frame_sources_sha256":
            token.frame_source_hashes,
        "evaluated_rows": [10000, 5000, 1000, 300, 100],
        "evaluated_last_bar_close": [now] * 5,
        "evaluated_first_bar_open":
            ["2020-01-01T00:00:00+00:00"] * 5}
    times = pd.date_range("2026-11-01", periods=100,
                          freq="h", tz="UTC")
    payload = _evaluate_fresh_core(
        pd.DataFrame({"f": np.zeros(100)}, index=times),
        pd.Series(np.zeros(100), index=times),
        pd.Series(np.zeros(100), index=times),
        np.full(100, 10.0), np.full(100, 0.24),
        provenance=token, evaluated=evaluated)
    assert payload["live_allowed"] is False
    return payload


@pytest.mark.parametrize(
    "environment", ["demo", "real", "contest"])
def test_export_environment_bound_and_checked(
        monkeypatch, environment):
    payload = _payload(monkeypatch, environment)
    prov = payload["provenance"]
    assert len(prov) == 33
    assert prov["account_environment"] == environment
    assert _provenance_verified_state(prov) is True
    assert _payload_clean(payload) is True
    assert verify_payload_attestation(payload)
    verdict = check_provenance_artifact(payload)
    assert verdict["classification"] == "verified_current"
    assert verdict["account_environment"] == environment
    assert verdict["gate_live"] is False
    # Tampered environment breaks the attestation; a
    # respelled/invented one refuses verified state.
    for mutant_env in ("demo" if environment != "demo"
                       else "real", "Demo", "live",
                       "production", None):
        mutant = copy.deepcopy(payload)
        mutant["provenance"]["account_environment"] = \
            mutant_env
        assert not verify_payload_attestation(mutant)
        if mutant_env not in ("demo", "real", "contest"):
            assert _provenance_verified_state(
                mutant["provenance"]) is False
            if mutant_env is not None:
                assert _payload_clean(mutant) is False


def test_legacy_25key_refused_even_resigned(monkeypatch):
    payload = _payload(monkeypatch, "demo")
    legacy = copy.deepcopy(payload)
    for _k in ("account_environment", "symbol_name",
               "symbol_digits", "symbol_point",
               "terminal_build", "identity_binding_version",
               "demo_identity_binding_version",
               "evaluated_first_bar_open"):
        del legacy["provenance"][_k]
    assert len(legacy["provenance"]) == 25
    legacy["provenance"]["attestation_hmac"] = \
        sign_payload(legacy)
    assert verify_payload_attestation(legacy)
    verdict = check_provenance_artifact(legacy)
    assert verdict["classification"] == \
        "legacy_25key_refused"
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "legacy_25key_no_account_environment"]
    assert "33key" in verdict["remedy"]
    assert "never_relabel" in verdict["remedy"]


def test_live_real_fixture_null_dressed_refuses():
    # Fixture constructors state null.
    zeroed = _provenance_state(None)
    assert len(zeroed) == 33
    assert zeroed["account_environment"] is None
    spec = importlib.util.spec_from_file_location(
        "forecast_fresh_pipeline_acctenv",
        ROOT / "scripts" / "forecast_fresh_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module._unverified_provenance()[
        "account_environment"] is None
    # Live label: exactly real; demo/contest/null refuse.
    # (Live state shape borrowed from token-demo tests via
    # a dressed export label is not enough -- use the
    # verified-state kind logic directly on a synthetic
    # live-shaped block is covered there; here pin the
    # fixture-dressed and summary doors.)
    dressed = copy.deepcopy(
        module._artifact_payload({}, None))
    dressed["provenance"]["account_environment"] = "real"
    verdict = check_provenance_artifact(dressed)
    assert verdict["verified"] is False
    assert verdict["classification"] == \
        "unverified_or_inconsistent"
    assert "fixture_block_not_canonical" in \
        verdict["findings"]
    # Out-of-vocab environment is never echoed.
    dressed["provenance"]["account_environment"] = \
        "secret-ish"
    verdict = check_provenance_artifact(dressed)
    assert verdict["account_environment"] is None
    assert "secret" not in json.dumps(verdict)


def test_summaries_and_docs_name_environment():
    pipeline = (ROOT / "scripts"
                / "forecast_fresh_pipeline.py").read_text()
    remeasure = (ROOT / "scripts"
                 / "forecast_fresh_remeasure.py").read_text()
    verify = (ROOT / "scripts"
              / "forecast_export_verify.py").read_text()
    ingest = (ROOT / "scripts"
              / "forecast_fresh_ingest.py").read_text()
    for text in (pipeline, remeasure, verify, ingest):
        assert "account_environment=" in text
    docs = (ROOT / "docs"
            / "FORECAST_FIT_BUNDLE_RUNBOOK.md").read_text()
    assert "account_environment" in docs
    assert "33-key" in docs
    terminal = (ROOT / "docs"
                / "TERMINAL_SNAPSHOT_RUNBOOK.md").read_text()
    assert "account_environment" in terminal
