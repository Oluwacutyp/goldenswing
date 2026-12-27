"""Stored-token identity-binding version field.

identity_binding_hmac v3 binds the quoting spec, but the
persisted provenance label named no binding generation:
a token minted before v3 (when a v2 spec-unbound binding
still read complete) grandfathered downstream,
indistinguishable from a v3 one except via hashes nobody
can recompute from the artifact. The runbook verdict now
surfaces identity_binding_version (3/2/1/0, null
unverified/mismatch), live minting requires exactly 3
(identity_binding_version_unbound), and the label is
32 keys with the version inside the attestation (live
exactly 3, export/fixture null -- no binding HMAC on
those lanes). Legacy 31-key refuses even re-signed,
never relabelled. Forecast BLOCKED, live_allowed=false.
Synthetic only.
"""
import copy
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.forecast.fresh_pipeline import (
    _payload_clean, _provenance_state,
    _provenance_verified_state, check_provenance_artifact)
from goldenswing.forecast.provenance import (
    frame_sources, identity_key_id,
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


def _live_state(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    token, reason = mint_live_provenance_diagnosed(
        _live_verdict(), _frames(), symbol="XAUUSD")
    assert reason is None and token is not None
    now = CAPTURED.isoformat()
    state = token.state(
        attestation_hmac="a" * 64,
        evaluated={
            "cap_timestamp": now,
            "evaluated_frame_sources_sha256":
                token.frame_source_hashes,
            "evaluated_rows": [10000, 5000, 1000, 300, 100],
            "evaluated_last_bar_close": [now] * 5,
            "evaluated_first_bar_open":
                ["2020-01-01T00:00:00+00:00"] * 5})
    return token, state


def test_live_v3_mints_and_label_names_it(monkeypatch):
    token, state = _live_state(monkeypatch)
    assert token.identity_binding_version == 3
    assert len(state) == 33
    assert state["identity_binding_version"] == 3
    assert _provenance_verified_state(state) is True
    assert _payload_clean({"provenance": state}) is True
    # Legacy/respelled generations refuse verified state
    # and payload-clean; null is fixture shape only.
    for bad in (None, 0, 1, 2, 4, True, 3.0, "3",
                10 ** 12):
        mutant = copy.deepcopy(state)
        mutant["identity_binding_version"] = bad
        assert _provenance_verified_state(mutant) is False, bad
        assert _payload_clean(
            {"provenance": mutant}) is (bad is None), bad


def test_legacy_verdict_version_refuses_mint(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    # Signed verdicts naming no version (pre-v3 shape,
    # field absent) or a legacy/respelled generation
    # refuse by name -- owed already refuses v1/v2
    # bundles, this closes the signed omission.
    absent = _live_verdict()
    del absent["identity_binding_version"]
    del absent["verdict_hash"]
    body = {k: v for k, v in absent.items()
            if k not in ("verdict_hash", "verdict_hmac")}
    absent["verdict_hmac"] = hmac.new(
        KEY.encode(),
        b"terminal-runbook-verdict-v1:" + json.dumps(
            body, sort_keys=True, separators=(",", ":"),
            ensure_ascii=True, default=str).encode(),
        hashlib.sha256).hexdigest()
    absent["verdict_hash"] = hashlib.sha256(json.dumps(
        absent, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()
    for verdict in (absent,) + tuple(
            _live_verdict(identity_binding_version=bad)
            for bad in (None, 0, 1, 2, 4, True, 3.0, "3")):
        token, reason = mint_live_provenance_diagnosed(
            verdict, _frames(), symbol="XAUUSD")
        assert token is None
        assert reason == \
            "identity_binding_version_unbound"


def test_legacy_31key_refused_even_resigned(monkeypatch):
    _token, state = _live_state(monkeypatch)
    payload = {
        "fresh_start": "2026-12-12 00:00:00+00:00",
        "block_bars": 168, "blocks_evaluated": 0,
        "fresh_rows_graded": 0, "variants": {},
        "live_variant": None, "live_allowed": False,
        "status": "blocked", "provenance": state,
        "evidence_level": "verified_provenance",
        "friction_spread_source":
            "h1_bar_spread_points_x_bound_symbol_point"}
    legacy = copy.deepcopy(payload)
    del legacy["provenance"]["identity_binding_version"]
    del legacy["provenance"][
        "demo_identity_binding_version"]
    assert len(legacy["provenance"]) == 31
    legacy["provenance"]["attestation_hmac"] = \
        sign_payload(legacy)
    assert verify_payload_attestation(legacy)
    verdict = check_provenance_artifact(legacy)
    assert verdict["classification"] == \
        "legacy_31key_refused"
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "legacy_31key_no_identity_binding_version"]
    assert "33key" in verdict["remedy"]
    assert "never_relabel" in verdict["remedy"]
    assert verdict["identity_binding_version"] is None
    # Current shape echoes exact 3 only.
    payload["provenance"]["attestation_hmac"] = \
        sign_payload(payload)
    checked = check_provenance_artifact(payload)
    assert checked["identity_binding_version"] == 3


def test_export_and_fixture_null(monkeypatch):
    _token, state = _live_state(monkeypatch)
    export = {**copy.deepcopy(state),
              "kind": "mt5_export_verified",
              "verification_hash": "0" * 64,
              "bundle_hash": None}
    for key in ("captured_at", "demo_scope",
                "demo_bundle_hash", "demo_captured_at",
                "demo_key_id", "demo_gap_seconds",
                "demo_max_gap_seconds",
                "identity_binding_version",
                "demo_identity_binding_version"):
        export[key] = None
    export["demo_identity_change_declared"] = []
    assert _provenance_verified_state(export) is True
    # A dressed 3 on the export lane refuses: no binding
    # HMAC exists there to be version 3 of.
    export["identity_binding_version"] = 3
    assert _provenance_verified_state(export) is False
    zeroed = _provenance_state(None)
    assert len(zeroed) == 33
    assert zeroed["identity_binding_version"] is None
    spec = importlib.util.spec_from_file_location(
        "forecast_fresh_pipeline_bindver",
        ROOT / "scripts" / "forecast_fresh_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert len(module._unverified_provenance()) == 33
    assert module._unverified_provenance()[
        "identity_binding_version"] is None
    dressed = copy.deepcopy(
        module._artifact_payload({}, None))
    dressed["provenance"]["identity_binding_version"] = 3
    verdict = check_provenance_artifact(dressed)
    assert verdict["verified"] is False
    assert "fixture_block_not_canonical" in \
        verdict["findings"]


def test_verdict_surfaces_binding_version():
    # verify_bundle names the generation that recomputed:
    # unbound legacy 0, unverified/mismatch null -- never
    # guessed. (v3/v2/v1 recompute paths are covered by
    # the identity-binding spec battery.)
    from goldenswing.execution.terminal_snapshot_runbook \
        import verify_bundle
    verdict = verify_bundle(
        {"manifest": {}, "receipt": {"x": 1}},
        now=CAPTURED.to_pydatetime())
    assert verdict["identity_binding_version"] == 0
    verdict = verify_bundle({}, now=CAPTURED.to_pydatetime())
    assert verdict["identity_binding_version"] is None
    verdict = verify_bundle(
        {"manifest": {"identity_binding_hmac": "a" * 64}},
        now=CAPTURED.to_pydatetime())
    assert verdict["identity_binding_version"] is None


def test_summaries_and_docs_name_binding_version():
    for name in ("forecast_fresh_pipeline.py",
                 "forecast_fresh_remeasure.py",
                 "terminal_snapshot_runbook.py"):
        text = (ROOT / "scripts" / name).read_text()
        assert "identity_binding_version=" in text, name
    docs = (ROOT / "docs"
            / "FORECAST_FIT_BUNDLE_RUNBOOK.md").read_text()
    assert "identity_binding_version" in docs
    assert "legacy_31key_no_identity_binding_version" \
        in docs
    assert "33-key" in docs
    terminal = (ROOT / "docs"
                / "TERMINAL_SNAPSHOT_RUNBOOK.md").read_text()
    assert "identity_binding_version_unbound" in terminal


def test_breaker_echo_demo_and_v3_unknown(monkeypatch):
    # Dressed 3 on fixture/export never echoes as bound.
    dressed = {"provenance": {
        **_provenance_state(None),
        "identity_binding_version": 3},
        "live_allowed": False, "status": "blocked"}
    verdict = check_provenance_artifact(dressed)
    assert verdict["verified"] is False
    assert verdict["identity_binding_version"] is None
    # Demo-side v2 (owed propagation) refuses mint even
    # beside a v3 real verdict.
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    token, reason = mint_live_provenance_diagnosed(
        _live_verdict(owed=[
            "capture_authenticity_owed",
            "identity_binding_v2_symbol_spec_unbound"]),
        _frames(), symbol="XAUUSD")
    assert token is None
    assert reason == "identity_binding_owed"
    # v3-unknown-spec owed maps in health delivery.
    from goldenswing.execution. \
        terminal_health_alert_delivery import (
            rotation_finding_class)
    assert rotation_finding_class(
        "identity_binding_v3_symbol_spec_unknown") == \
        "identity_binding_v3_symbol_spec_unknown_" \
        "not_actionable"
