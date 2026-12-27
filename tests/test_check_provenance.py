"""Legacy/current --check-provenance validator door.

A persisted artifact could only be judged by re-running
the pipeline or reading consumer internals: legacy 17-key
labels, rotated keys and fixture blocks all failed
silently inside fresh_gate_live. The standalone checker
names the classification with closed findings, never
echoes artifact strings, never dual-accepts legacy (a
recomputing legacy attestation does not upgrade the
shape), and never mints/evaluates. Synthetic fixtures
only; forecast BLOCKED, live_allowed=false.
"""
import copy
import hashlib
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.forecast.fresh_pipeline import (
    PROVENANCE_CHECK_FINDINGS, check_provenance_artifact,
    _evaluate_fresh_core)
from goldenswing.forecast.provenance import (
    attest_export_report, bind_export_identity,
    frame_sources, identity_key_id,
    mint_export_provenance, sign_payload,
    verify_payload_attestation)

ROOT = Path(__file__).resolve().parent.parent
KEY = "t" * 40
DEMO_KEYS = (
    "captured_at", "demo_scope", "demo_bundle_hash",
    "demo_captured_at", "demo_key_id", "demo_gap_seconds",
    "demo_max_gap_seconds", "demo_identity_change_declared",
    "account_environment", "symbol_name", "symbol_digits",
    "symbol_point", "terminal_build",
    "identity_binding_version",
    "demo_identity_binding_version",
    "evaluated_first_bar_open")


def _script():
    spec = importlib.util.spec_from_file_location(
        "forecast_fresh_pipeline_checkprov",
        ROOT / "scripts" / "forecast_fresh_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _verified_blocked(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    block, blockers = bind_export_identity({
        "terminal_build": 4755,
        "server": "FixtureServer-Demo", "login": 12345678,
        "environment": "demo", "currency": "USD",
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
    assert payload["provenance"]["verified"] is True
    assert len(payload["provenance"]) == 33
    assert verify_payload_attestation(payload)
    return payload


def _write(tmp_path, payload, name="artifact.json"):
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_verified_current_and_cli_exit0(
        monkeypatch, tmp_path, capsys):
    payload = _verified_blocked(monkeypatch)
    verdict = check_provenance_artifact(payload)
    assert verdict["classification"] == "verified_current"
    assert verdict["verified"] is True
    assert verdict["findings"] == []
    assert verdict["stated_live_claim"] is False
    assert verdict["gate_live"] is False
    assert verdict["kind"] == "mt5_export_verified"
    assert verdict["capture_authenticity_proven"] is False
    # Runner persisted shape: trigger_blocks stamp stands.
    stamped = {**payload, "trigger_blocks": 0}
    assert check_provenance_artifact(
        stamped)["verified"] is True
    module = _script()
    path = _write(tmp_path, payload)
    assert module.main(
        ["--check-provenance", str(path)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["classification"] == "verified_current"


def test_legacy_17key_refused_even_resigned(
        monkeypatch, tmp_path, capsys):
    payload = _verified_blocked(monkeypatch)
    legacy = copy.deepcopy(payload)
    for key in DEMO_KEYS:
        del legacy["provenance"][key]
    assert len(legacy["provenance"]) == 17
    # Re-signed by the key holder: the attestation
    # recomputes over the legacy shape and still refuses.
    legacy["provenance"]["attestation_hmac"] = \
        sign_payload(legacy)
    assert verify_payload_attestation(legacy)
    verdict = check_provenance_artifact(legacy)
    assert verdict["classification"] == "legacy_17key_refused"
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "legacy_17key_no_demo_binding"]
    assert "never_relabel" in verdict["remedy"]
    legacy["live_allowed"] = True
    legacy["status"] = "live"
    legacy["live_variant"] = "expanding_all"
    verdict = check_provenance_artifact(legacy)
    assert "live_claim_gate_refused" in verdict["findings"]
    module = _script()
    path = _write(tmp_path, legacy)
    assert module.main(
        ["--check-provenance", str(path)]) == 3
    assert json.loads(
        capsys.readouterr().out)["verified"] is False
    # Partial (pre-fullblock) label refuses by name too.
    partial = copy.deepcopy(payload)
    partial["provenance"] = {
        k: partial["provenance"][k] for k in (
            "verified", "kind", "label", "key_id",
            "manifest_hash", "verification_hash",
            "attestation_hmac")}
    verdict = check_provenance_artifact(partial)
    assert verdict["classification"] == \
        "legacy_partial_label_refused"
    assert verdict["verified"] is False


def test_fixture_honest_and_dressed(monkeypatch):
    module = _script()
    payload = module._artifact_payload({}, None)
    verdict = check_provenance_artifact(payload)
    assert verdict["classification"] == \
        "fixture_or_unverified"
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "provenance_not_verified_fixture"]
    dressed = copy.deepcopy(payload)
    dressed["live_allowed"] = True
    dressed["status"] = "live"
    verdict = check_provenance_artifact(dressed)
    assert verdict["classification"] == \
        "unverified_or_inconsistent"
    assert "fixture_claims_live" in verdict["findings"]
    assert verdict["verified"] is False


def test_key_absent_rotated_and_tampered(monkeypatch):
    payload = _verified_blocked(monkeypatch)
    monkeypatch.delenv("GS_TERMINAL_IDENTITY_KEY",
                      raising=False)
    verdict = check_provenance_artifact(payload)
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "attestation_key_absent"]
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", "r" * 40)
    verdict = check_provenance_artifact(payload)
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "attestation_key_generation_mismatch"]
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    tampered = copy.deepcopy(payload)
    tampered["blocks_evaluated"] += 1
    verdict = check_provenance_artifact(tampered)
    assert verdict["verified"] is False
    assert "attestation_mismatch" in verdict["findings"]


def test_live_claim_gate_refused_and_secret_no_echo(
        monkeypatch, tmp_path, capsys):
    payload = _verified_blocked(monkeypatch)
    claimed = copy.deepcopy(payload)
    claimed["live_allowed"] = True
    claimed["status"] = "live"
    claimed["live_variant"] = "expanding_all"
    claimed["provenance"]["attestation_hmac"] = \
        sign_payload(claimed)
    verdict = check_provenance_artifact(claimed)
    assert verdict["verified"] is False
    assert verdict["gate_live"] is False
    assert "live_claim_gate_refused" in verdict["findings"]
    secret = "s3cr3t-value-never-echo"
    extra = copy.deepcopy(payload)
    extra[secret] = secret
    verdict = check_provenance_artifact(extra)
    assert verdict["verified"] is False
    assert "root_key_set" in verdict["findings"]
    assert secret not in json.dumps(verdict)
    assert set(verdict["findings"]) <= \
        PROVENANCE_CHECK_FINDINGS
    # Duplicate JSON keys refuse as unparseable (exit 2),
    # combined/abbreviated flags refuse (exit 2).
    module = _script()
    dup = tmp_path / "dup.json"
    dup.write_text(
        '{"live_allowed": false, "live_allowed": true}',
        encoding="utf-8")
    assert module.main(
        ["--check-provenance", str(dup)]) == 2
    path = _write(tmp_path, payload)
    assert module.main(
        ["--check-provenance", str(path),
         "--export", str(tmp_path)]) == 2
    try:
        module.main(["--check-prov", str(path)])
        raise AssertionError("abbreviated flag accepted")
    except SystemExit as exc:
        assert exc.code == 2
    assert module.main(
        ["--check-provenance", str(path),
         "--check-provenance", str(path)]) == 2
    link = tmp_path / "link.json"
    link.symlink_to(path)
    assert module.main(
        ["--check-provenance", str(link)]) == 2
    capsys.readouterr()
