"""Demo-first precondition binding: scope label is not proof.

A signed verdict whose demo_first block is legacy-shaped,
caller-widened, same-instant, hash/key/gap-inconsistent, or
owed-inconsistent must not mint live provenance, however
genuine its HMAC. Forecast stays BLOCKED; live_allowed false.
"""
import hashlib
import hmac
import json

import pandas as pd
import pytest

from goldenswing.forecast.provenance import (
    frame_sources, identity_key_id, mint_live_provenance)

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


def _demo(**over):
    demo = {
        "required": True, "satisfied": True,
        "scope": "demo_bundle_reverified_bound",
        "gap_seconds": 3600, "max_gap_seconds": 86400,
        "demo_bundle_hash": "1" * 64,
        "demo_captured_at": (
            CAPTURED - pd.Timedelta(seconds=3600)).isoformat(),
        "demo_key_id": identity_key_id(KEY),
        "demo_identity_binding_version": 3,
        "demo_rebind_proof_hash": None,
        "demo_rebound_at": None}
    demo.update(over)
    return demo


def _verdict(demo=None, owed=None):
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
        "demo_first": demo if demo is not None else _demo(),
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
    return verdict


def _mint(verdict):
    return mint_live_provenance(
        verdict, _frames(), symbol="XAUUSD")


def test_bound_demo_first_mints_and_legacy_refuses():
    assert _mint(_verdict()) is not None
    legacy = _demo()
    for key in ("demo_bundle_hash", "demo_captured_at",
                "demo_key_id", "demo_rebind_proof_hash",
                "demo_rebound_at"):
        del legacy[key]
    assert _mint(_verdict(demo=legacy)) is None
    extra = _demo(operator_says_demo_first=True)
    assert _mint(_verdict(demo=extra)) is None


def test_caller_widened_window_and_gap_lies_refuse():
    # Archive 7-day / continuity windows are archive
    # evidence, never live provenance.
    wide = _demo(
        gap_seconds=90000, max_gap_seconds=7 * 86400,
        demo_captured_at=(
            CAPTURED - pd.Timedelta(seconds=90000)
            ).isoformat())
    assert _mint(_verdict(demo=wide)) is None
    for demo in (
            _demo(gap_seconds=0, demo_captured_at=
                  CAPTURED.isoformat()),
            _demo(gap_seconds=True),
            _demo(gap_seconds=3600.0),
            _demo(max_gap_seconds=3599),
            _demo(max_gap_seconds="86400"),
            # Stated gap does not recompute from captures.
            _demo(demo_captured_at=(
                CAPTURED - pd.Timedelta(seconds=60)
                ).isoformat()),
            _demo(demo_captured_at="2026-12-26T05:00:00"),
            _demo(demo_captured_at=None)):
        assert _mint(_verdict(demo=demo)) is None, demo


def test_demo_identity_hash_key_rebind_fields_bound():
    for demo in (
            _demo(demo_bundle_hash=None),
            _demo(demo_bundle_hash="0" * 64),  # real bundle
            _demo(demo_bundle_hash="z" * 64),
            _demo(demo_key_id="gsik1-" + "2" * 16),
            _demo(demo_key_id=None),
            _demo(demo_rebind_proof_hash="3" * 64),
            _demo(demo_rebound_at=CAPTURED.isoformat())):
        assert _mint(_verdict(demo=demo)) is None, demo


def test_declared_identity_change_owed_scope_agree():
    declared = _demo(
        scope="demo_bundle_reverified_"
              "identity_change_declared")
    owed = ["capture_authenticity_owed",
            "demo_identity_change_declared:login_hmac"]
    assert _mint(_verdict(demo=declared, owed=owed)) \
        is not None
    # Declared scope without the named owed, bound scope
    # carrying it, and invented/duplicate declarations all
    # refuse: the waiver is never silent or free-form.
    assert _mint(_verdict(demo=declared)) is None
    assert _mint(_verdict(owed=owed)) is None
    assert _mint(_verdict(
        demo=declared,
        owed=["capture_authenticity_owed",
              "demo_identity_change_declared:symbol"])) is None
    assert _mint(_verdict(
        demo=declared, owed=owed + owed[1:])) is None
    assert _mint(_verdict(owed="capture_authenticity_owed")) \
        is None


def test_identity_binding_owed_refuses_mint():
    for owed in (
            ["capture_authenticity_owed",
             "identity_binding_unbound_legacy"],
            ["capture_authenticity_owed",
             "identity_binding_v1_source_capture_"
             "receipt_unbound"],
            ["capture_authenticity_owed",
             "identity_binding_hmac_unverified"]):
        assert _mint(_verdict(owed=owed)) is None, owed
