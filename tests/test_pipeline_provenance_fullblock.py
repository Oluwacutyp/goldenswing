"""Pipeline --out full 30-key provenance fidelity.

The landed 10-key label could not pass fresh_gate_live /
verify_payload_attestation as written: no sources/frame/
evaluated hashes, cap, or attestation. The artifact now
copies the signed producer payload verbatim only when the
original passes exact key-set + _payload_clean +
_provenance_verified_state + verify_payload_attestation
and binds to the minted token; absent/rotated key,
crafted, transplanted, secret-bearing or shallow payloads
zero to the canonical unverified block. Synthetic
fixtures only; forecast BLOCKED, live_allowed=false
unless the deep gate itself passes the original.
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
    _evaluate_fresh_core, fresh_gate_live)
from goldenswing.forecast.provenance import (
    attest_export_report, bind_export_identity,
    frame_sources, identity_key_id,
    mint_export_provenance, sign_payload,
    verify_payload_attestation)

ROOT = Path(__file__).resolve().parent.parent
KEY = "t" * 40
SECRET = "s3cr3t-token-value-never-in-artifact"


def _script():
    spec = importlib.util.spec_from_file_location(
        "forecast_fresh_pipeline_fullblock",
        ROOT / "scripts" / "forecast_fresh_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _token(monkeypatch):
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
    return token


def _evaluated(token):
    now = datetime.now(timezone.utc).isoformat()
    return {"cap_timestamp": now,
            "evaluated_frame_sources_sha256":
                token.frame_source_hashes,
            "evaluated_rows": [10000, 5000, 1000, 300, 100],
            "evaluated_last_bar_close": [now] * 5,
        "evaluated_first_bar_open":
            ["2020-01-01T00:00:00+00:00"] * 5}


def _live_payload(token):
    times = pd.date_range("2026-11-01", periods=1400,
                          freq="h", tz="UTC")
    rng = np.random.default_rng(7)
    X = pd.DataFrame({"f": rng.normal(size=1400)},
                     index=times)
    y_up = pd.Series((X["f"] > 0).astype(float),
                     index=times)
    y_dn = 1.0 - y_up

    def perfect(Xv, yu, yd, train_mask, rows):
        p_up = (Xv[rows, 0] > 0).astype(float) * 0.9 + 0.05
        return p_up, 1.0 - p_up, p_up

    out = _evaluate_fresh_core(
        X, y_up, y_dn, np.full(1400, 10.0),
        np.full(1400, 0.24), fit_predict=perfect,
        provenance=token, evaluated=_evaluated(token))
    assert out["live_allowed"] is True
    assert len(out["provenance"]) == 30
    return out


def _zeroed(module, payload):
    assert payload["provenance"] == \
        module._unverified_provenance()
    assert len(payload["provenance"]) == 30
    assert payload["evidence_level"].startswith(
        "fixture_or_unverified")
    assert payload["live_allowed"] is False
    assert payload["live_variant"] is None
    assert payload["status"] == "blocked"
    assert SECRET not in json.dumps(payload)


def test_verified_payload_copied_verbatim_full_block(
        monkeypatch):
    module = _script()
    token = _token(monkeypatch)
    original = _live_payload(token)
    artifact = module._artifact_payload(original, token)
    # Verbatim: sanitising would orphan the attestation.
    assert artifact == original
    assert len(artifact["provenance"]) == 30
    for key in ("sources_sha256",
                "frame_sources_sha256", "cap_timestamp",
                "evaluated_frame_sources_sha256",
                "evaluated_rows",
                "evaluated_last_bar_close",
                "attestation_hmac"):
        assert artifact["provenance"][key] == \
            original["provenance"][key]
    assert verify_payload_attestation(artifact)
    # Live triple stands exactly when the deep gate does.
    assert artifact["live_allowed"] is \
        fresh_gate_live(original)


def test_zero_block_verified_payload_stays_verified(
        monkeypatch):
    module = _script()
    token = _token(monkeypatch)
    times = pd.date_range("2026-11-01", periods=100,
                          freq="h", tz="UTC")
    X = pd.DataFrame({"f": np.zeros(100)}, index=times)
    y = pd.Series(np.zeros(100), index=times)
    original = _evaluate_fresh_core(
        X, y, y, np.full(100, 10.0), np.full(100, 0.24),
        provenance=token, evaluated=_evaluated(token))
    assert original["blocks_evaluated"] == 0
    assert original["live_allowed"] is False
    artifact = module._artifact_payload(original, token)
    assert artifact == original
    assert artifact["provenance"]["verified"] is True
    assert verify_payload_attestation(artifact)
    assert fresh_gate_live(artifact) is False


def test_key_absent_and_rotated_zero(monkeypatch):
    module = _script()
    token = _token(monkeypatch)
    original = _live_payload(token)
    # Rotated key: attestation no longer verifies.
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", "r" * 40)
    _zeroed(module, module._artifact_payload(
        original, token))
    # Absent key at production: attestation is None, the
    # verified-state check refuses, label zeroes.
    monkeypatch.delenv("GS_TERMINAL_IDENTITY_KEY",
                      raising=False)
    unsigned = _evaluate_fresh_core(
        pd.DataFrame(
            {"f": np.zeros(100)},
            index=pd.date_range("2026-11-01", periods=100,
                                freq="h", tz="UTC")),
        pd.Series(np.zeros(100),
                  index=pd.date_range(
                      "2026-11-01", periods=100, freq="h",
                      tz="UTC")),
        pd.Series(np.zeros(100),
                  index=pd.date_range(
                      "2026-11-01", periods=100, freq="h",
                      tz="UTC")),
        np.full(100, 10.0), np.full(100, 0.24),
        provenance=token, evaluated=_evaluated(token))
    assert unsigned["provenance"]["attestation_hmac"] \
        is None
    _zeroed(module, module._artifact_payload(
        unsigned, token))


def test_crafted_transplanted_secret_shallow_zero(
        monkeypatch):
    module = _script()
    token = _token(monkeypatch)
    original = _live_payload(token)

    # Crafted dict claim, no token.
    crafted = {
        "live_allowed": True, "status": "live",
        "live_variant": "expanding_all",
        "provenance": {"verified": True,
                       "kind": "mt5_export_verified",
                       "manifest_hash": SECRET},
        "evidence_level": "verified_provenance",
        "variants": {"expanding_all": {"verdict": {
            "live_allowed": True, "status": "live",
            "blockers": []}}}}
    artifact = module._artifact_payload(crafted, None)
    _zeroed(module, artifact)
    assert artifact["variants"]["expanding_all"][
        "verdict"]["live_allowed"] is False

    # Whole signed payload beside no token: transplant.
    _zeroed(module, module._artifact_payload(
        original, None))

    # Provenance block transplanted into another result:
    # attestation covers the whole payload, so it fails.
    moved = copy.deepcopy(original)
    moved["blocks_evaluated"] += 1
    moved["fresh_rows_graded"] += 168
    _zeroed(module, module._artifact_payload(moved, token))

    # Secret in a hash field, even re-signed by the key
    # holder: verified-state/payload-clean refuse the
    # shape, and the secret never reaches the artifact.
    secret = copy.deepcopy(original)
    secret["provenance"]["manifest_hash"] = SECRET
    secret["provenance"]["attestation_hmac"] = \
        sign_payload(secret)
    _zeroed(module, module._artifact_payload(secret, token))

    # Extra root key carrying a secret, re-signed: exact
    # key-set refuses.
    extra = copy.deepcopy(original)
    extra["note"] = SECRET
    extra["provenance"]["attestation_hmac"] = \
        sign_payload(extra)
    _zeroed(module, module._artifact_payload(extra, token))

    # Shallow live claim.
    shallow = {"live_allowed": True, "status": "live",
               "live_variant": "expanding_all"}
    _zeroed(module, module._artifact_payload(
        shallow, token))


def test_verified_live_refused_by_gate_is_downgraded(
        monkeypatch):
    module = _script()
    token = _token(monkeypatch)
    original = _live_payload(token)
    # Stale tape: cap is this run's, last closes are old.
    # Root+nested claim live, deep gate refuses freshness:
    # triple and nested verdicts downgrade, full provenance
    # stands, attestation covers the downgraded artifact.
    stale = copy.deepcopy(original)
    old = "2026-12-20T00:00:00+00:00"
    stale["provenance"]["evaluated_last_bar_close"] = \
        [old] * 5
    stale["provenance"]["attestation_hmac"] = \
        sign_payload(stale)
    assert fresh_gate_live(stale) is False
    artifact = module._artifact_payload(stale, token)
    assert artifact["live_allowed"] is False
    assert artifact["live_variant"] is None
    assert artifact["status"] == "blocked"
    for entry in artifact["variants"].values():
        assert entry["verdict"]["live_allowed"] is False
        assert entry["verdict"]["status"] == "blocked"
    assert artifact["provenance"]["verified"] is True
    assert len(artifact["provenance"]) == 30
    assert verify_payload_attestation(artifact)
    assert fresh_gate_live(artifact) is False
    # Root already blocked, nested live (honest stale-tape
    # producer shape): nested still downgrades.
    root_blocked = copy.deepcopy(stale)
    root_blocked["live_allowed"] = False
    root_blocked["live_variant"] = None
    root_blocked["status"] = "blocked"
    root_blocked["provenance"]["attestation_hmac"] = \
        sign_payload(root_blocked)
    artifact = module._artifact_payload(root_blocked, token)
    assert artifact["provenance"]["verified"] is True
    for entry in artifact["variants"].values():
        assert entry["verdict"]["live_allowed"] is False
    assert verify_payload_attestation(artifact)


def test_impossible_resigned_payloads_zero(monkeypatch):
    module = _script()
    token = _token(monkeypatch)
    original = _live_payload(token)

    def resigned(mutant):
        mutant["provenance"]["attestation_hmac"] = \
            sign_payload(mutant)
        return module._artifact_payload(mutant, token)

    # Nested honest-extra secret at every level.
    for place in ("entry", "measured", "chunk",
                  "variants"):
        mutant = copy.deepcopy(original)
        if place == "entry":
            mutant["variants"]["expanding_all"]["note"] = \
                SECRET
        elif place == "measured":
            mutant["variants"]["expanding_all"]["verdict"][
                "gates"]["friction"]["measured"][
                "session"] = SECRET
        elif place == "chunk":
            mutant["variants"]["expanding_all"]["verdict"][
                "gates"]["stability"]["measured"][
                "chunks"][0]["note"] = SECRET
        else:
            mutant["variants"]["extra_variant"] = \
                copy.deepcopy(
                    mutant["variants"]["expanding_all"])
        _zeroed(module, resigned(mutant))
    # Impossible counts/shape re-signed: zero, never
    # attested into verified form.
    for mutate in (
            lambda m: m.update(blocks_evaluated=10 ** 6),
            lambda m: m.update(block_bars=999),
            lambda m: m.update(fresh_rows_graded=1),
            lambda m: m.update(live_allowed=1),
            lambda m: m.update(
                fresh_start="2020-01-01 00:00:00+00:00")):
        mutant = copy.deepcopy(original)
        mutate(mutant)
        _zeroed(module, resigned(mutant))
    # Huge count crashes nothing; shallow/non-dict input
    # writes the canonical blocked skeleton.
    huge = copy.deepcopy(original)
    huge["blocks_evaluated"] = 10 ** 400
    _zeroed(module, module._artifact_payload(huge, token))
    for shallow in ({"live_allowed": True}, None, "x", []):
        artifact = module._artifact_payload(shallow, token)
        _zeroed(module, artifact)
        for key in ("fresh_start", "block_bars",
                    "blocks_evaluated", "fresh_rows_graded",
                    "variants", "live_variant",
                    "live_allowed", "status", "provenance",
                    "evidence_level"):
            assert key in artifact


def test_cap_replay_and_evaluated_binding(monkeypatch):
    module = _script()
    token = _token(monkeypatch)
    original = _live_payload(token)
    # Matching evaluated record: verbatim.
    exact = {key: original["provenance"][key] for key in (
        "cap_timestamp",
        "evaluated_frame_sources_sha256", "evaluated_rows",
        "evaluated_last_bar_close",
        "evaluated_first_bar_open")}
    assert module._artifact_payload(
        original, token, evaluated=exact) == original
    # Evaluated mismatch (hex secret in evaluated hashes
    # beside this run's record): zero.
    moved = copy.deepcopy(original)
    moved["provenance"][
        "evaluated_frame_sources_sha256"] = \
        ["a" * 64] * 5
    moved["provenance"]["attestation_hmac"] = \
        sign_payload(moved)
    _zeroed(module, module._artifact_payload(
        moved, token, evaluated=exact))
    # Same-token replay with an old cap: zero.
    replay = copy.deepcopy(original)
    replay["provenance"]["cap_timestamp"] = \
        "2026-12-26T00:00:00+00:00"
    replay["provenance"]["attestation_hmac"] = \
        sign_payload(replay)
    _zeroed(module, module._artifact_payload(
        replay, token))
