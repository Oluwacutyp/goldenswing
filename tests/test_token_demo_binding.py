"""Token demo-field binding: the persisted live label
names the exact demo that authorised it.

Before this, mint_live_provenance validated demo_first
and then dropped it: token state (17 keys) named the real
bundle but not the demo hash/capture/key/scope/window, so
a declared identity-change waiver was invisible in every
downstream record and two live tokens differing only in
their demo were indistinguishable. State is now 26 keys;
export/fixture labels carry nulls/empty and a demo dressed
onto them, a legacy 17-key label, or a gap/scope/key-
inconsistent live label refuses verified state.
Forecast BLOCKED, live_allowed=false throughout.
"""
import copy
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

from goldenswing.forecast.fresh_pipeline import (
    _payload_clean, _provenance_state,
    _provenance_verified_state)
from goldenswing.forecast.provenance import (
    frame_sources, identity_key_id, mint_live_provenance)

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


def _token(scope="demo_bundle_reverified_bound", owed=None):
    demo = {
        "required": True, "satisfied": True, "scope": scope,
        "gap_seconds": 3600, "max_gap_seconds": 86400,
        "demo_bundle_hash": "1" * 64,
        "demo_captured_at": (
            CAPTURED - pd.Timedelta(seconds=3600)).isoformat(),
        "demo_key_id": identity_key_id(KEY),
        "demo_identity_binding_version": 3,
        "demo_rebind_proof_hash": None,
        "demo_rebound_at": None}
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
        "demo_first": demo,
        "owed": owed if owed is not None
        else ["capture_authenticity_owed"],
        "findings": [], "inconsistent_findings": [],
        "blocked_findings": [], "live_allowed": False,
        "promotion_authorized": False, "sent": False,
        "external_send": False, "deleted": False,
        "manifest_hash": "f" * 64, "bundle_hash": "0" * 64,
        "frame_sources": frame_sources(_frames()),
        "key_id": identity_key_id(KEY)}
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
    token = mint_live_provenance(
        verdict, _frames(), symbol="XAUUSD")
    assert token is not None
    return token


def _state(token=None):
    token = token or _token()
    now = pd.Timestamp.now(tz="UTC").isoformat()
    return token.state(
        attestation_hmac="a" * 64,
        evaluated={
            "cap_timestamp": now,
            "evaluated_frame_sources_sha256":
                token.frame_source_hashes,
            "evaluated_rows": [10000, 5000, 1000, 300, 100],
            "evaluated_last_bar_close": [now] * 5,
        "evaluated_first_bar_open":
            ["2020-01-01T00:00:00+00:00"] * 5})


def test_live_token_state_binds_exact_demo():
    token = _token()
    state = _state(token)
    assert len(state) == 33
    assert state["captured_at"] == CAPTURED.isoformat()
    assert state["demo_scope"] == \
        "demo_bundle_reverified_bound"
    assert state["demo_bundle_hash"] == "1" * 64
    assert state["demo_bundle_hash"] != state["bundle_hash"]
    assert state["demo_captured_at"] == (
        CAPTURED - pd.Timedelta(seconds=3600)).isoformat()
    assert state["demo_key_id"] == state["key_id"]
    assert state["demo_gap_seconds"] == 3600
    assert state["demo_max_gap_seconds"] == 86400
    assert state["demo_identity_change_declared"] == []
    assert state["account_environment"] == "real"
    assert _provenance_verified_state(state) is True
    for env in ("demo", "contest", None):
        mutant = {**copy.deepcopy(state),
                  "account_environment": env}
        assert _provenance_verified_state(mutant) is False
    assert _payload_clean({"provenance": state}) is True
    # demo_first property is a copy: mutating it must not
    # move the token.
    bound = token.demo_first
    bound["demo_bundle_hash"] = "9" * 64
    bound["demo_identity_change_declared"].append(
        "login_hmac")
    assert token.state()["demo_bundle_hash"] == "1" * 64
    assert token.state()[
        "demo_identity_change_declared"] == []


def test_declared_change_visible_in_state():
    token = _token(
        scope="demo_bundle_reverified_"
              "identity_change_declared",
        owed=["capture_authenticity_owed",
              "demo_identity_change_declared:server_hmac",
              "demo_identity_change_declared:login_hmac"])
    state = _state(token)
    assert state["demo_scope"].endswith(
        "identity_change_declared")
    assert state["demo_identity_change_declared"] == [
        "login_hmac", "server_hmac"]
    assert _provenance_verified_state(state) is True
    # Waiver erased or scope relabelled bound: refuse.
    for mutate in (
            lambda s: s.update(
                demo_identity_change_declared=[]),
            lambda s: s.update(
                demo_scope="demo_bundle_reverified_bound")):
        mutant = copy.deepcopy(state)
        mutate(mutant)
        assert _provenance_verified_state(mutant) is False


def test_demo_mutants_and_legacy_refuse_verified_state():
    state = _state()
    mutants = [
        # Demo is the real bundle / another generation.
        {"demo_bundle_hash": "0" * 64},
        {"demo_key_id": "gsik1-" + "2" * 16},
        {"demo_key_id": None},
        # Caller-widened window / gap lies.
        {"demo_gap_seconds": 90000,
         "demo_max_gap_seconds": 7 * 86400},
        {"demo_gap_seconds": 60},
        {"demo_gap_seconds": True},
        {"demo_max_gap_seconds": 3599},
        # Same-instant and respelled demo capture.
        {"demo_captured_at": CAPTURED.isoformat(),
         "demo_gap_seconds": 1},
        {"demo_captured_at": (
            CAPTURED - pd.Timedelta(seconds=3600)
            ).tz_convert("Europe/Berlin").isoformat()},
        {"demo_captured_at": None},
        {"captured_at": None},
        # Scope/declared disagreement, invented fields.
        {"demo_identity_change_declared": ["login_hmac"]},
        {"demo_scope": "demo_first_satisfied"},
        {"demo_bundle_hash": "not-a-hash"},
    ]
    for over in mutants:
        mutant = {**copy.deepcopy(state), **over}
        assert _provenance_verified_state(mutant) is False, \
            over
    # Legacy 17-key label: no demo fields at all refuses;
    # re-mint, never relabel.
    legacy = {k: v for k, v in state.items() if k not in (
        "captured_at", "demo_scope", "demo_bundle_hash",
        "demo_captured_at", "demo_key_id",
        "demo_gap_seconds", "demo_max_gap_seconds",
        "demo_identity_change_declared",
        "account_environment", "symbol_name",
        "symbol_digits", "symbol_point",
        "terminal_build", "identity_binding_version",
                "demo_identity_binding_version",
            "evaluated_first_bar_open")}
    assert len(legacy) == 17
    assert _provenance_verified_state(legacy) is False
    # Payload-clean: invented scope/declared/hash strings
    # are not producer vocabulary.
    for over in ({"demo_scope": "operator_says_ok"},
                 {"demo_identity_change_declared":
                  ["symbol"]},
                 {"demo_bundle_hash": "secret-ish"}):
        mutant = {**copy.deepcopy(state), **over}
        assert _payload_clean(
            {"provenance": mutant}) is False, over


def test_export_and_fixture_carry_no_demo():
    zeroed = _provenance_state(None)
    assert len(zeroed) == 33
    assert zeroed["demo_scope"] is None
    assert zeroed["demo_bundle_hash"] is None
    assert zeroed["demo_identity_change_declared"] == []
    # A demo dressed onto an export label refuses.
    state = _state()
    export = {**copy.deepcopy(state),
              "kind": "mt5_export_verified",
              "verification_hash": "0" * 64,
              "bundle_hash": None}
    assert _provenance_verified_state(export) is False
    for key in ("captured_at", "demo_scope",
                "demo_bundle_hash", "demo_captured_at",
                "demo_key_id", "demo_gap_seconds",
                "demo_max_gap_seconds",
                    "identity_binding_version",
                    "demo_identity_binding_version"):
        export[key] = None
    export["demo_identity_change_declared"] = []
    assert _provenance_verified_state(export) is True


def test_script_token_binds_demo_fields():
    spec = importlib.util.spec_from_file_location(
        "forecast_fresh_pipeline_token_demo",
        ROOT / "scripts" / "forecast_fresh_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    token = _token()
    assert len(module._unverified_provenance()) == 33
    assert module._token_binds(token, token.state()) is True
    # Transplanted demo beside the same token refuses.
    transplanted = {**token.state(),
                    "demo_bundle_hash": "9" * 64}
    assert module._token_binds(
        token, transplanted) is False
    declared = {**token.state(),
                "demo_scope":
                    "demo_bundle_reverified_"
                    "identity_change_declared",
                "demo_identity_change_declared":
                    ["login_hmac"]}
    assert module._token_binds(token, declared) is False


def test_demo_mutation_breaks_attestation():
    from goldenswing.forecast.provenance import (
        sign_payload, verify_payload_attestation)
    payload = {"provenance": _state(), "live_allowed": False}
    payload["provenance"]["attestation_hmac"] = \
        sign_payload(payload)
    assert verify_payload_attestation(payload) is True
    for over in ({"demo_bundle_hash": "9" * 64},
                 {"demo_scope":
                      "demo_bundle_reverified_"
                      "identity_change_declared"},
                 {"demo_gap_seconds": 60}):
        mutant = copy.deepcopy(payload)
        mutant["provenance"].update(over)
        assert verify_payload_attestation(mutant) is False
