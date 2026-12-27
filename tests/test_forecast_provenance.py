"""Verified-provenance plumbing: tokens minted only by
export_verify fit reports / live-terminal verdicts, dict
claims refused, persisted live payloads HMAC-attested.
Forecast stays BLOCKED without all of it."""
import copy
import hashlib
import json

import pandas as pd
import pytest

from goldenswing.forecast.fresh_pipeline import fresh_gate_live
from goldenswing.forecast.provenance import (
    ProvenanceToken,
    bind_export_identity,
    mint_export_provenance,
    mint_live_provenance,
    sign_payload,
    verify_payload_attestation,
)

KEY = "k" * 40
IDENTITY = {
    "terminal_build": 4755, "server": "FixtureServer-Demo",
    "login": 12345678, "environment": "demo",
    "currency": "USD", "symbol": "XAUUSDm",
    "digits": 3, "point": 0.001}
IDENTITY_KEY = "i" * 40
_IDENTITY_BLOCK, _b = bind_export_identity(IDENTITY, IDENTITY_KEY)
assert not _b



def _report(**over):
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
        "export_identity": _IDENTITY_BLOCK,
        "identity_bound": True}
    report.update(over)
    report["verification_hash"] = hashlib.sha256(
        json.dumps(report, sort_keys=True, default=str,
                   allow_nan=False).encode()).hexdigest()
    return report


def test_token_minted_only_from_fit_report():
    assert mint_export_provenance(_report()) is not None
    assert mint_export_provenance(
        _report(fit_for_remeasure=False)) is None
    assert mint_export_provenance(
        _report(blockers=["stale"])) is None
    assert mint_export_provenance(
        _report(live_allowed=True)) is None
    tampered = _report()
    tampered["export_files"][0]["sha256"] = "9" * 64
    assert mint_export_provenance(tampered) is None
    short = _report()
    short["export_files"] = short["export_files"][:4]
    short["verification_hash"] = hashlib.sha256(
        json.dumps({k: v for k, v in short.items()
                    if k != "verification_hash"},
                   sort_keys=True, default=str,
                   allow_nan=False).encode()).hexdigest()
    assert mint_export_provenance(short) is None


def test_token_not_constructible_or_serializable():
    with pytest.raises(TypeError):
        ProvenanceToken(object(), "mt5_live", [], None,
                        None, None)
    token = mint_export_provenance(_report())
    with pytest.raises(TypeError):
        json.dumps(token)
    state = token.state()
    assert state["capture_authenticity_proven"] is False
    assert state["claim_scope"] == \
        "consistency_only_not_capture_authenticity"
    assert state["attestation_hmac"] is None


def _frames():
    idx = pd.date_range("2026-12-01", periods=10, freq="h",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": 1.0, "high": 2.0, "low": 0.5,
         "close": 1.5, "spread": 20.0}, index=idx)
    return {tf: frame.copy()
            for tf in ("M5", "M15", "H1", "H4", "D1")}


def _verdict(**over):
    verdict = {
        "status": "complete", "ok": True,
        "require_live": True, "proof_level": "live_terminal",
        "capture_authenticity_proven": False,
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "symbol": "XAUUSD",
        "owed": ["capture_authenticity_owed"],
        "manifest_hash": "f" * 64, "bundle_hash": "0" * 64}
    verdict.update(over)
    return verdict


def test_live_token_bound_to_frames_and_honesty():
    frames = _frames()
    token = mint_live_provenance(
        _verdict(), frames, symbol="XAUUSD")
    assert token is not None and token.kind == "mt5_live"
    assert mint_live_provenance(
        _verdict(capture_authenticity_proven=True),
        frames, symbol="XAUUSD") is None
    assert mint_live_provenance(
        _verdict(owed=["capture_authenticity_owed",
                       "receipt_binding_hmac_unverified"]),
        frames, symbol="XAUUSD") is None
    assert mint_live_provenance(
        _verdict(), frames, symbol="EURUSD") is None
    partial = dict(frames)
    del partial["D1"]
    assert mint_live_provenance(
        _verdict(), partial, symbol="XAUUSD") is None


def test_attestation_requires_key_and_binds_payload(monkeypatch):
    monkeypatch.delenv("GS_TERMINAL_IDENTITY_KEY",
                       raising=False)
    payload = {"live_allowed": True,
               "provenance": {"attestation_hmac": None}}
    assert sign_payload(payload) is None
    assert verify_payload_attestation(payload) is False
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    payload["provenance"]["attestation_hmac"] = \
        sign_payload(payload)
    assert verify_payload_attestation(payload) is True
    forged = copy.deepcopy(payload)
    forged["live_allowed"] = False
    assert verify_payload_attestation(forged) is False
    stripped = copy.deepcopy(payload)
    stripped["provenance"]["attestation_hmac"] = None
    assert verify_payload_attestation(stripped) is False
    assert fresh_gate_live(payload) is False  # shape still fails
