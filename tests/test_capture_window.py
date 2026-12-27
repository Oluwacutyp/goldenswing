"""Capture-window / tape-age surfacing in provenance label.

The 29-key label named evaluated rows and last bar closes
but not where the tape starts: rows x TF minutes is only
the nominal span, so a dense tape and a gappy one spanning
years were indistinguishable downstream except via hashes,
and remeasure source start/end sat beside the attested
label unbound. The label is now 30 keys with
evaluated_first_bar_open inside the attestation (explicit
token slot from both minters, cap-invariant); live
captured-minus-close recency recomputes in verified
state; legacy 29-key refuses even re-signed, never
relabelled. No stored span/lag ints (derivable), export
captured_at stays null (no capture instant to bind).
Forecast BLOCKED, live_allowed=false. Synthetic only.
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
    _evaluate_fresh_core, _evaluated_record, _payload_clean,
    _provenance_state, _provenance_verified_state,
    cap_frames, check_provenance_artifact)
from goldenswing.forecast.provenance import (
    attest_export_report, bind_export_identity,
    frame_first_opens, frame_last_closes, frame_sources,
    identity_key_id, mint_export_provenance,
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


def _export_payload(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    block, blockers = bind_export_identity({
        "terminal_build": 4755,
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
            token.tape_window["first_bar_open"]}
    times = pd.date_range("2026-11-01", periods=100,
                          freq="h", tz="UTC")
    payload = _evaluate_fresh_core(
        pd.DataFrame({"f": np.zeros(100)}, index=times),
        pd.Series(np.zeros(100), index=times),
        pd.Series(np.zeros(100), index=times),
        np.full(100, 10.0), np.full(100, 0.24),
        provenance=token, evaluated=evaluated)
    assert payload["live_allowed"] is False
    return payload, token, frames


def test_export_window_bound_and_checked(monkeypatch):
    payload, token, frames = _export_payload(monkeypatch)
    prov = payload["provenance"]
    assert len(prov) == 33
    assert prov["evaluated_first_bar_open"] == \
        frame_first_opens(frames)
    assert token.tape_window["first_bar_open"] == \
        frame_first_opens(frames)
    assert token.tape_window["last_bar_close"] == \
        frame_last_closes(frames)
    # Export captured_at stays null: no capture instant.
    assert prov["captured_at"] is None
    assert _provenance_verified_state(prov) is True
    assert _payload_clean(payload) is True
    assert verify_payload_attestation(payload)
    verdict = check_provenance_artifact(payload)
    assert verdict["classification"] == "verified_current"
    assert verdict["gate_live"] is False
    # Window mutants refuse verified state + attestation:
    # open after close, respelled, naive, empty, dressed
    # single-row equality beside many rows.
    now = prov["evaluated_last_bar_close"][0]
    for over in (
            {"evaluated_first_bar_open": [now] * 5},
            {"evaluated_first_bar_open":
                ["2020-01-01 00:00:00+00:00"] * 5},
            {"evaluated_first_bar_open":
                ["2020-01-01T00:00:00"] * 5},
            {"evaluated_first_bar_open": []},
            {"evaluated_first_bar_open": None},
            {"evaluated_first_bar_open":
                ["secret-ish"] * 5}):
        mutant = copy.deepcopy(payload)
        mutant["provenance"].update(over)
        assert not verify_payload_attestation(mutant)
        assert _provenance_verified_state(
            mutant["provenance"]) is False, over
        assert "secret" not in json.dumps(
            check_provenance_artifact(mutant))


def test_legacy_29key_refused_even_resigned(monkeypatch):
    payload, _token, _frames_ = _export_payload(monkeypatch)
    legacy = copy.deepcopy(payload)
    del legacy["provenance"]["evaluated_first_bar_open"]
    del legacy["provenance"]["terminal_build"]
    del legacy["provenance"]["identity_binding_version"]
    del legacy["provenance"][
        "demo_identity_binding_version"]
    assert len(legacy["provenance"]) == 29
    legacy["provenance"]["attestation_hmac"] = \
        sign_payload(legacy)
    assert verify_payload_attestation(legacy)
    verdict = check_provenance_artifact(legacy)
    assert verdict["classification"] == \
        "legacy_29key_refused"
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "legacy_29key_no_tape_window"]
    assert "33key" in verdict["remedy"]
    assert "never_relabel" in verdict["remedy"]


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


def test_live_window_and_captured_recency(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    frames = _frames()
    token, reason = mint_live_provenance_diagnosed(
        _live_verdict(), frames, symbol="XAUUSD")
    assert reason is None and token is not None
    now = CAPTURED.isoformat()
    state = token.state(evaluated={
        "cap_timestamp": now,
        "evaluated_frame_sources_sha256":
            token.frame_source_hashes,
        "evaluated_rows": [10000, 5000, 1000, 300, 100],
        "evaluated_last_bar_close": [now] * 5,
        "evaluated_first_bar_open":
            frame_first_opens(frames)})
    assert len(state) == 33
    assert state["evaluated_first_bar_open"] == \
        frame_first_opens(frames)
    state["attestation_hmac"] = "a" * 64
    assert _provenance_verified_state(state) is True
    # Re-signed-style capture years before its tape: mint
    # bounds it, and now verified state recomputes it.
    stale = copy.deepcopy(state)
    old = CAPTURED - pd.Timedelta(days=365)
    stale["captured_at"] = old.isoformat()
    stale["demo_captured_at"] = (
        old - pd.Timedelta(seconds=3600)).isoformat()
    assert _provenance_verified_state(stale) is False
    # Capture after closes beyond skew also refuses.
    future = copy.deepcopy(state)
    ahead = CAPTURED + pd.Timedelta(days=30)
    future["captured_at"] = ahead.isoformat()
    future["demo_captured_at"] = (
        ahead - pd.Timedelta(seconds=3600)).isoformat()
    assert _provenance_verified_state(future) is False


def test_cap_invariant_first_opens_and_partial():
    frames = _frames()
    capped, cap = cap_frames(
        frames, CAPTURED - pd.Timedelta(days=2))
    record = _evaluated_record(capped, cap)
    assert record["evaluated_first_bar_open"] == \
        frame_first_opens(frames)
    assert record["evaluated_rows"] != \
        [len(frames[tf]) for tf in TFS]
    partial = dict(frames)
    partial["D1"] = frames["D1"].iloc[0:0]
    record = _evaluated_record(partial, cap)
    assert record["evaluated_first_bar_open"] == []
    assert record["evaluated_last_bar_close"] == []
    assert record["evaluated_rows"] == []


def test_fixture_window_named_not_verified():
    zeroed = _provenance_state(None)
    assert len(zeroed) == 33
    assert zeroed["evaluated_first_bar_open"] == []
    spec = importlib.util.spec_from_file_location(
        "forecast_fresh_pipeline_window",
        ROOT / "scripts" / "forecast_fresh_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert len(module._unverified_provenance()) == 33
    assert module._unverified_provenance()[
        "evaluated_first_bar_open"] == []
    # Fixture dressed with firsts but no hashes refuses
    # canonical (length coupling).
    dressed = copy.deepcopy(
        module._artifact_payload({}, None))
    dressed["provenance"]["evaluated_first_bar_open"] = \
        ["2020-01-01T00:00:00+00:00"] * 5
    verdict = check_provenance_artifact(dressed)
    assert verdict["verified"] is False
    assert "fixture_block_not_canonical" in \
        verdict["findings"]


def test_summaries_and_docs_name_window():
    for name in ("forecast_fresh_pipeline.py",
                 "forecast_fresh_remeasure.py"):
        text = (ROOT / "scripts" / name).read_text()
        assert "tape_first_bar_open=" in text, name
        assert "tape_last_bar_close=" in text, name
    docs = (ROOT / "docs"
            / "FORECAST_FIT_BUNDLE_RUNBOOK.md").read_text()
    assert "evaluated_first_bar_open" in docs
    assert "legacy_29key_no_tape_window" in docs
    assert "33-key" in docs
    terminal = (ROOT / "docs"
                / "TERMINAL_SNAPSHOT_RUNBOOK.md").read_text()
    assert "evaluated_first_bar_open" in terminal
