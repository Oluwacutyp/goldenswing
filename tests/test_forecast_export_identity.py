"""Export identity binding: terminal/account/symbol/point.

A fit bundle must name where it came from. Login/server reach
the manifest only as HMACs under the identity key; absent,
misshapen, unkeyed or mismatched identity blocks by name and
never fits/mints. Identity binding is an operator-attested
claim, not capture proof; forecast stays BLOCKED.
"""
import copy
import hashlib
import json

import pytest

from goldenswing.forecast import ingest
from goldenswing.forecast.provenance import (
    attest_export_report,
    bind_export_identity,
    export_identity_block_valid,
    frame_sources,
    identity_key_id,
    mint_export_provenance,
    verify_export_identity,
)

KEY = "i" * 40
IDENTITY = {
    "terminal_build": 4755, "server": "FixtureServer-Demo",
    "login": 12345678, "environment": "demo",
    "currency": "USD", "symbol": "XAUUSDm",
    "digits": 3, "point": 0.001}


def test_bind_hmacs_login_server_never_echoes_raw():
    block, blockers = bind_export_identity(IDENTITY, KEY)
    assert blockers == []
    assert block["identity_bound"] is True
    assert export_identity_block_valid(block) is True
    text = json.dumps(block)
    assert "12345678" not in text
    assert "FixtureServer" not in text
    assert block["symbol"] == {
        "name": "XAUUSDm", "digits": 3, "point": 0.001}
    assert block["capture_authenticity_owed"] is True
    assert "not_capture_authenticity" in block["claim_scope"]
    assert block["account"]["environment"] == "demo"


def test_absent_and_unkeyed_identity_block_by_name():
    block, blockers = bind_export_identity(None, KEY)
    assert blockers == ["export_identity_absent"]
    assert block["identity_bound"] is False
    block, blockers = bind_export_identity(IDENTITY, "short")
    assert "identity_key_missing_or_short" in blockers
    assert block["identity_bound"] is False
    assert block["account"]["login_hmac"] is None


def test_misshapen_identity_blocks_each_field_by_name():
    bad = dict(IDENTITY, environment="live", currency="usd",
               symbol="EURUSD", digits=3, point=0.01,
               terminal_build=0, extra="claim")
    block, blockers = bind_export_identity(bad, KEY)
    assert block["identity_bound"] is False
    for name in ("account_environment_unknown",
                 "account_currency_invalid",
                 "symbol_not_allowlisted",
                 "symbol_digits_point_mismatch",
                 "terminal_build_invalid",
                 "export_identity_extra_key:extra"):
        assert name in blockers, blockers
    missing = {k: v for k, v in IDENTITY.items() if k != "login"}
    _, blockers = bind_export_identity(missing, KEY)
    assert "export_identity_missing:login" in blockers


def test_verify_requires_raw_identity_and_exact_rebind():
    block, _ = bind_export_identity(IDENTITY, KEY)
    assert verify_export_identity(block, IDENTITY, KEY) == []
    assert verify_export_identity(block, None, KEY) == [
        "export_identity_unverified"]
    other = dict(IDENTITY, login=87654321)
    assert verify_export_identity(block, other, KEY) == [
        "export_identity_mismatch"]
    assert verify_export_identity(block, IDENTITY, "x" * 40) == [
        "export_identity_mismatch"]
    forged = copy.deepcopy(block)
    forged["symbol"]["name"] = "XAUUSD"
    assert verify_export_identity(forged, IDENTITY, KEY) == [
        "export_identity_mismatch"]


def _fit_report(block, bound=True):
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
        "export_identity": block, "identity_bound": bound,
        "frame_sources": frame_sources(_frames())}
    report["verification_hash"] = hashlib.sha256(
        json.dumps(report, sort_keys=True, default=str,
                   allow_nan=False).encode()).hexdigest()
    report["key_id"] = identity_key_id(KEY)
    report["report_attestation_hmac"] = attest_export_report(
        report, KEY)
    return report


def _frames():
    import pandas as pd
    idx = pd.date_range("2026-12-01", periods=10, freq="h",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": 1.0, "high": 2.0, "low": 0.5,
         "close": 1.5, "spread": 20.0}, index=idx)
    return {tf: frame.copy()
            for tf in ("M5", "M15", "H1", "H4", "D1")}


@pytest.fixture(autouse=True)
def _identity_env(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)


def test_mint_requires_bound_identity():
    block, _ = bind_export_identity(IDENTITY, KEY)
    token = mint_export_provenance(_fit_report(block),
                                   _frames())
    assert token is not None
    assert token.export_identity["symbol"]["name"] == "XAUUSDm"
    assert mint_export_provenance(
        _fit_report(block, bound=False), _frames()) is None
    empty, _ = bind_export_identity(None, KEY)
    assert mint_export_provenance(
        _fit_report(empty), _frames()) is None
    # Bound identity but no frames: nothing mints.
    assert mint_export_provenance(_fit_report(block)) is None
    report = _fit_report(block)
    del report["export_identity"], report["identity_bound"]
    report["verification_hash"] = hashlib.sha256(
        json.dumps({k: v for k, v in report.items()
                    if k not in ("verification_hash",
                                 "report_attestation_hmac",
                                 "key_id")},
                   sort_keys=True, default=str,
                   allow_nan=False).encode()).hexdigest()
    report["report_attestation_hmac"] = attest_export_report(
        report, KEY)
    assert mint_export_provenance(report, _frames()) is None


def test_load_export_identity_no_follow_capped(tmp_path):
    path = tmp_path / "identity.json"
    path.write_text(json.dumps(IDENTITY))
    path.chmod(0o600)
    assert ingest.load_export_identity(path) == IDENTITY
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises((OSError, ValueError)):
        ingest.load_export_identity(link)
    big = tmp_path / "big.json"
    big.write_text(json.dumps({"x": "y" * 70000}))
    big.chmod(0o600)
    with pytest.raises(ValueError):
        ingest.load_export_identity(big)
    not_obj = tmp_path / "list.json"
    not_obj.write_text("[1, 2]")
    not_obj.chmod(0o600)
    with pytest.raises(ValueError):
        ingest.load_export_identity(not_obj)
