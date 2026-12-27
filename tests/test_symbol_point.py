"""Symbol/point surfacing in provenance label + friction.

The bound identity names the symbol/digits/point, but the
persisted 26-key label dropped them: XAUUSD (digits 2,
point 0.01) and XAUUSDm (digits 3, point 0.001) tapes were
indistinguishable downstream, and friction pricing read
the point only from the export identity -- a live XAUUSD
tape priced bar spread at the XAUUSDm point, 10x too low.
The label is now 29 keys with symbol_name/digits/point
inside the attestation (explicit token slots from both
minters, exact pairing only); legacy 26-key refuses even
re-signed, never relabelled; a verdict naming only the
symbol refuses minting (symbol_point_unbound). Forecast
BLOCKED, live_allowed=false throughout. Synthetic only.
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
import pytest

import goldenswing.forecast.fresh_pipeline as fp
from goldenswing.forecast.fresh_pipeline import (
    _evaluate_fresh_core, _payload_clean,
    _provenance_state, _provenance_verified_state,
    check_provenance_artifact, evaluate_frames)
from goldenswing.forecast.provenance import (
    attest_export_report, bind_export_identity,
    frame_sources, identity_key_id,
    mint_export_provenance, mint_live_provenance_diagnosed,
    sign_payload, verify_payload_attestation)

ROOT = Path(__file__).resolve().parent.parent
KEY = "s" * 40
CAPTURED = pd.Timestamp.now(tz="UTC")


def _frames(spread=20.0):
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
             "spread": spread}, index=idx)
    return frames


def _export_payload(monkeypatch, symbol, digits, point):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    block, blockers = bind_export_identity({
        "terminal_build": 4755,
        "server": "FixtureServer", "login": 12345678,
        "environment": "demo", "currency": "USD",
        "symbol": symbol, "digits": digits,
        "point": point}, KEY)
    assert not blockers
    frames = _frames()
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
    assert token.symbol == {"name": symbol,
                            "digits": digits,
                            "point": point}
    assert token.symbol_point == point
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


@pytest.mark.parametrize("symbol,digits,point", [
    ("XAUUSD", 2, 0.01), ("XAUUSDm", 3, 0.001)])
def test_export_symbol_bound_and_checked(
        monkeypatch, symbol, digits, point):
    payload = _export_payload(
        monkeypatch, symbol, digits, point)
    prov = payload["provenance"]
    assert len(prov) == 33
    assert prov["symbol_name"] == symbol
    assert prov["symbol_digits"] == digits
    assert prov["symbol_point"] == point
    assert _provenance_verified_state(prov) is True
    assert _payload_clean(payload) is True
    assert verify_payload_attestation(payload)
    verdict = check_provenance_artifact(payload)
    assert verdict["classification"] == "verified_current"
    assert verdict["symbol_name"] == symbol
    assert verdict["symbol_digits"] == digits
    assert verdict["symbol_point"] == point
    assert verdict["gate_live"] is False
    # Swapped digits / 10x point / respelled symbol refuse
    # verified state and break the attestation.
    other = "XAUUSDm" if symbol == "XAUUSD" else "XAUUSD"
    for over in ({"symbol_name": other},
                 {"symbol_digits": digits + 1},
                 {"symbol_digits": float(digits)},
                 {"symbol_point": point * 10},
                 {"symbol_point": point / 10},
                 {"symbol_name": symbol.lower()},
                 {"symbol_name": None},
                 {"symbol_point": None}):
        mutant = copy.deepcopy(payload)
        mutant["provenance"].update(over)
        assert not verify_payload_attestation(mutant)
        assert _provenance_verified_state(
            mutant["provenance"]) is False, over


def test_legacy_26key_refused_even_resigned(monkeypatch):
    payload = _export_payload(monkeypatch, "XAUUSDm", 3,
                              0.001)
    legacy = copy.deepcopy(payload)
    for key in ("symbol_name", "symbol_digits",
                "symbol_point", "terminal_build",
                "identity_binding_version",
                "demo_identity_binding_version",
                "evaluated_first_bar_open"):
        del legacy["provenance"][key]
    assert len(legacy["provenance"]) == 26
    legacy["provenance"]["attestation_hmac"] = \
        sign_payload(legacy)
    assert verify_payload_attestation(legacy)
    verdict = check_provenance_artifact(legacy)
    assert verdict["classification"] == \
        "legacy_26key_refused"
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "legacy_26key_no_symbol_point"]
    assert "33key" in verdict["remedy"]
    assert "never_relabel" in verdict["remedy"]
    assert verdict["symbol_name"] is None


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


def test_live_symbol_point_mints_and_legacy_refuses(
        monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    token, reason = mint_live_provenance_diagnosed(
        _live_verdict(), _frames(), symbol="XAUUSD")
    assert reason is None and token is not None
    assert token.symbol == {"name": "XAUUSD", "digits": 2,
                            "point": 0.01}
    state = token.state()
    assert len(state) == 33
    assert state["symbol_name"] == "XAUUSD"
    assert state["symbol_point"] == 0.01
    # Symbol-only legacy verdict, swapped pairing, 10x
    # point, respelled symbol: named refusal, no mint.
    legacy = _live_verdict()
    del legacy["symbol_digits"], legacy["symbol_point"]
    # Re-sign the legacy shape honestly.
    legacy = _live_verdict(symbol_digits=None,
                           symbol_point=None)
    for over in ({"symbol_digits": None,
                  "symbol_point": None},
                 {"symbol_digits": 3},
                 {"symbol_point": 0.001},
                 {"symbol_point": 0.1},
                 {"symbol_digits": 2.0},
                 {"symbol": "XAUUSDm"},
                 {"symbol": "xauusd"}):
        verdict = _live_verdict(**over)
        symbol = over.get("symbol", "XAUUSD")
        token, reason = mint_live_provenance_diagnosed(
            verdict, _frames(), symbol=symbol)
        assert token is None, over
        assert reason == "symbol_point_unbound", over


def test_live_friction_prices_bound_point(monkeypatch):
    # The gate-affecting hole: live XAUUSD spread points
    # priced at 0.01, not the XAUUSDm default 0.001.
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    token, _ = mint_live_provenance_diagnosed(
        _live_verdict(), _frames(), symbol="XAUUSD")
    assert token is not None
    captured = {}

    def _capture(X, yu, yd, atr_row, spread_row, **kw):
        captured["spread"] = spread_row
        captured["provenance"] = kw.get("provenance")
        return {"live_allowed": False}

    monkeypatch.setattr(fp, "_evaluate_fresh_core",
                        _capture)
    evaluate_frames(_frames(spread=20.0),
                    now=CAPTURED, provenance=token)
    assert captured["provenance"] is token
    finite = captured["spread"][
        np.isfinite(captured["spread"])]
    assert len(finite) and np.allclose(finite, 0.2)


def test_fixture_null_dressed_refuses():
    zeroed = _provenance_state(None)
    assert len(zeroed) == 33
    assert zeroed["symbol_name"] is None
    assert zeroed["symbol_digits"] is None
    assert zeroed["symbol_point"] is None
    spec = importlib.util.spec_from_file_location(
        "forecast_fresh_pipeline_sympoint",
        ROOT / "scripts" / "forecast_fresh_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module._unverified_provenance()[
        "symbol_point"] is None
    dressed = copy.deepcopy(
        module._artifact_payload({}, None))
    dressed["provenance"]["symbol_name"] = "XAUUSD"
    dressed["provenance"]["symbol_digits"] = 2
    dressed["provenance"]["symbol_point"] = 0.01
    verdict = check_provenance_artifact(dressed)
    assert verdict["verified"] is False
    assert "fixture_block_not_canonical" in \
        verdict["findings"]
    # Out-of-vocab symbol is never echoed.
    dressed["provenance"]["symbol_name"] = "secret-ish"
    verdict = check_provenance_artifact(dressed)
    assert verdict["symbol_name"] is None
    assert "secret" not in json.dumps(verdict)


def test_ingest_filename_symbol_mismatch_named(monkeypatch):
    # Regression: audit_frames read symbol["symbol"] (the
    # block key is "name") and crashed KeyError on a
    # bound identity beside mt5-<TF>-<symbol>.csv names.
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    from goldenswing.forecast.ingest import audit_frames
    frames = _frames()
    paths = {tf: Path(f"/tmp/mt5-{tf}-EURUSD.csv")
             for tf in frames}
    manifest = audit_frames(
        frames, [], source_paths=paths, identity={
            "terminal_build": 4755,
            "server": "FixtureServer", "login": 12345678,
            "environment": "demo", "currency": "USD",
            "symbol": "XAUUSDm", "digits": 3,
            "point": 0.001})
    assert any(b.startswith("filename_symbol_mismatch:")
               for b in manifest["blockers"])


def test_summaries_and_docs_name_symbol_point():
    for name in ("forecast_fresh_pipeline.py",
                 "forecast_fresh_remeasure.py",
                 "forecast_export_verify.py",
                 "forecast_fresh_ingest.py"):
        text = (ROOT / "scripts" / name).read_text()
        assert "symbol_point=" in text, name
    docs = (ROOT / "docs"
            / "FORECAST_FIT_BUNDLE_RUNBOOK.md").read_text()
    assert "symbol_point" in docs
    assert "33-key" in docs
    terminal = (ROOT / "docs"
                / "TERMINAL_SNAPSHOT_RUNBOOK.md").read_text()
    assert "symbol_point_unbound" in terminal
