"""Terminal build/version surfacing in provenance label.

Export identity and the terminal manifest both bind the
MT5 terminal_build (identity_binding_hmac covers it), but
the runbook verdict dropped it and the 30-key provenance
label dropped it: mint_live could not even see which
terminal version produced the tape, and an old/patched-
build tape read exactly like a current one downstream
except via hashes nobody can recompute from the artifact.
The verdict now surfaces terminal_build from the manifest
terminal object, mint requires the exact bounded positive
int (terminal_build_unbound, never build_sha -- that names
our producer code), and the label is 31 keys with
terminal_build inside the attestation (explicit token slot
from both minters). Legacy 30-key refuses even re-signed,
never relabelled. Forecast BLOCKED, live_allowed=false.
Synthetic only.
"""
import copy
import hashlib
import hmac
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.forecast.fresh_pipeline import (
    _evaluate_fresh_core, _payload_clean,
    _provenance_state, _provenance_verified_state,
    check_provenance_artifact)
from goldenswing.forecast.provenance import (
    attest_export_report, bind_export_identity,
    frame_first_opens, frame_sources, identity_key_id,
    mint_export_provenance,
    mint_live_provenance_diagnosed, sign_payload,
    verify_payload_attestation)

ROOT = Path(__file__).resolve().parent.parent
KEY = "s" * 40
CAPTURED = pd.Timestamp.now(tz="UTC")
TFS = ("M5", "M15", "H1", "H4", "D1")


def _frames():
    frames = {}
    for tf, freq, periods in (
            ("M5", "5min", 7200), ("M15", "15min", 2400),
            ("H1", "h", 600), ("H4", "4h", 200),
            ("D1", "D", 100)):
        idx = pd.date_range(end=CAPTURED.floor("h"),
                            periods=periods, freq=freq,
                            tz="UTC")
        wave = 2400.0 + 10.0 * np.sin(
            np.arange(periods) / 7.0)
        frames[tf] = pd.DataFrame(
            {"open": wave, "high": wave + 5.0,
             "low": wave - 5.0, "close": wave + 1.0,
             "spread": 20.0}, index=idx)
    return frames


def _export_payload(monkeypatch, build=4755):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    block, blockers = bind_export_identity({
        "terminal_build": build,
        "server": "FixtureServer", "login": 12345678,
        "environment": "demo", "currency": "USD",
        "symbol": "XAUUSDm", "digits": 3,
        "point": 0.001}, KEY)
    assert not blockers
    frames = _frames()
    report = {
        "fit_for_remeasure": True, "live_allowed": False,
        "promotion_authorized": False, "blockers": [],
        "export_files": [
            {"timeframe": tf, "sha256": c * 64}
            for tf, c in zip(TFS, "abcde")],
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
            frame_first_opens(frames)}
    times = pd.date_range("2026-11-01", periods=100,
                          freq="h", tz="UTC")
    payload = _evaluate_fresh_core(
        pd.DataFrame({"f": np.zeros(100)}, index=times),
        pd.Series(np.zeros(100), index=times),
        pd.Series(np.zeros(100), index=times),
        np.full(100, 10.0), np.full(100, 0.24),
        provenance=token, evaluated=evaluated)
    assert payload["live_allowed"] is False
    return payload, token


def test_export_build_bound_and_checked(monkeypatch):
    payload, token = _export_payload(monkeypatch)
    prov = payload["provenance"]
    assert len(prov) == 33
    assert prov["terminal_build"] == 4755
    assert token.terminal_build == 4755
    assert _provenance_verified_state(prov) is True
    assert _payload_clean(payload) is True
    assert verify_payload_attestation(payload)
    verdict = check_provenance_artifact(payload)
    assert verdict["classification"] == "verified_current"
    assert verdict["terminal_build"] == 4755
    assert verdict["gate_live"] is False
    # A different bound build is a different label, not a
    # respelling of this one.
    other, _ = _export_payload(monkeypatch, build=3815)
    assert other["provenance"]["terminal_build"] == 3815
    assert other["provenance"]["attestation_hmac"] != \
        prov["attestation_hmac"]
    # Build mutants refuse verified state + attestation:
    # null, zero, negative, bool, float, string, huge int
    # (a digit-string login dressed as a build included).
    for bad in (None, 0, -4755, True, 4755.0, "4755",
                10 ** 12, 12345678 * 10 ** 6):
        mutant = copy.deepcopy(payload)
        mutant["provenance"]["terminal_build"] = bad
        assert not verify_payload_attestation(mutant), bad
        assert _provenance_verified_state(
            mutant["provenance"]) is False, bad
        # None is fixture shape for payload-clean;
        # verified state above is what refuses it.
        assert _payload_clean(mutant) is (bad is None), bad
        checked = check_provenance_artifact(mutant)
        assert checked["verified"] is False, bad
        # Unbounded digit strings are never echoed back.
        if type(bad) is int and bad > 999_999_999:
            assert checked["terminal_build"] is None
            assert str(bad) not in json.dumps(checked)


def test_legacy_30key_refused_even_resigned(monkeypatch):
    payload, _token = _export_payload(monkeypatch)
    legacy = copy.deepcopy(payload)
    del legacy["provenance"]["terminal_build"]
    del legacy["provenance"]["identity_binding_version"]
    del legacy["provenance"][
        "demo_identity_binding_version"]
    assert len(legacy["provenance"]) == 30
    legacy["provenance"]["attestation_hmac"] = \
        sign_payload(legacy)
    assert verify_payload_attestation(legacy)
    verdict = check_provenance_artifact(legacy)
    assert verdict["classification"] == \
        "legacy_30key_refused"
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "legacy_30key_no_terminal_build"]
    assert "33key" in verdict["remedy"]
    assert "never_relabel" in verdict["remedy"]
    assert verdict["terminal_build"] is None


def _live_verdict(**over):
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


def test_live_build_mints_and_unbound_refuses(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    token, reason = mint_live_provenance_diagnosed(
        _live_verdict(), _frames(), symbol="XAUUSD")
    assert reason is None and token is not None
    assert token.terminal_build == 4755
    state = token.state()
    assert len(state) == 33
    assert state["terminal_build"] == 4755
    # No-build legacy verdict and respelled builds refuse
    # by name; build_sha beside it never substitutes.
    for over in ({"terminal_build": None},
                 {"terminal_build": 0},
                 {"terminal_build": -1},
                 {"terminal_build": True},
                 {"terminal_build": 4755.0},
                 {"terminal_build": "4755"},
                 {"terminal_build": 10 ** 12},
                 {"terminal_build": None,
                  "build_sha": "a" * 40}):
        token, reason = mint_live_provenance_diagnosed(
            _live_verdict(**over), _frames(),
            symbol="XAUUSD")
        assert token is None, over
        assert reason == "terminal_build_unbound", over


def test_fixture_null_dressed_refuses():
    zeroed = _provenance_state(None)
    assert len(zeroed) == 33
    assert zeroed["terminal_build"] is None
    spec = importlib.util.spec_from_file_location(
        "forecast_fresh_pipeline_termbuild",
        ROOT / "scripts" / "forecast_fresh_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert len(module._unverified_provenance()) == 33
    assert module._unverified_provenance()[
        "terminal_build"] is None
    dressed = copy.deepcopy(
        module._artifact_payload({}, None))
    dressed["provenance"]["terminal_build"] = 4755
    verdict = check_provenance_artifact(dressed)
    assert verdict["verified"] is False
    assert "fixture_block_not_canonical" in \
        verdict["findings"]


def test_summaries_and_docs_name_terminal_build():
    for name in ("forecast_fresh_pipeline.py",
                 "forecast_fresh_remeasure.py",
                 "forecast_export_verify.py",
                 "forecast_fresh_ingest.py"):
        text = (ROOT / "scripts" / name).read_text()
        assert "terminal_build=" in text, name
    docs = (ROOT / "docs"
            / "FORECAST_FIT_BUNDLE_RUNBOOK.md").read_text()
    assert "terminal_build" in docs
    assert "legacy_30key_no_terminal_build" in docs
    assert "33-key" in docs
    terminal = (ROOT / "docs"
                / "TERMINAL_SNAPSHOT_RUNBOOK.md").read_text()
    assert "terminal_build_unbound" in terminal


def test_breaker_demo_build_and_bound_everywhere(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    # Bound at export bind: no silent fixture downgrade.
    _block, blockers = bind_export_identity({
        "terminal_build": 10 ** 9,
        "server": "FixtureServer", "login": 12345678,
        "environment": "demo", "currency": "USD",
        "symbol": "XAUUSDm", "digits": 3,
        "point": 0.001}, KEY)
    assert "terminal_build_invalid" in blockers
    # Huge build never crashes identity binding.
    from goldenswing.execution.terminal_evidence import (
        identity_binding_hmac)
    assert identity_binding_hmac(
        KEY.encode(), environment="real", symbol="XAUUSD",
        login_hmac="a" * 64, server_hmac="b" * 64,
        key_id=identity_key_id(KEY),
        terminal_build=10 ** 5000) is not None
    # Archive demo binding: build mismatch/absent named,
    # never waived by identity change.
    from goldenswing.execution.terminal_snapshot_archive \
        import _demo_binding
    demo = {"captured": CAPTURED - pd.Timedelta(hours=1),
            "symbol": "XAUUSD", "symbol_digits": 2,
            "symbol_point": 0.01, "server_hmac": "b" * 64,
            "login_hmac": "a" * 64, "terminal_build": 3815,
            "key_id": identity_key_id(KEY),
            "receipt_key_id": identity_key_id(KEY),
            "verdict": {"bundle_hash": "1" * 64}}
    record = {"captured": CAPTURED, "symbol": "XAUUSD",
              "symbol_digits": 2, "symbol_point": 0.01,
              "server_hmac": "b" * 64,
              "login_hmac": "a" * 64,
              "terminal_build": 4755,
              "key_id": identity_key_id(KEY),
              "receipt_key_id": identity_key_id(KEY),
              "bundle_hash": "0" * 64}
    reasons = _demo_binding(
        demo, record, 86400, True)
    assert "demo_proof_terminal_build_mismatch" in reasons
    demo["terminal_build"] = None
    reasons = _demo_binding(demo, record, 86400, True)
    assert "demo_proof_unbound:terminal_build_absent" \
        in reasons
    demo["terminal_build"] = 4755
    assert _demo_binding(demo, record, 86400, True) == []
