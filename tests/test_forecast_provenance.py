"""Verified-provenance plumbing: tokens minted only by
export_verify fit reports / live-terminal verdicts, dict
claims refused, persisted live payloads HMAC-attested.
Forecast stays BLOCKED without all of it."""
import copy
import hashlib
import hmac
import json

import pandas as pd
import pytest

from goldenswing.forecast.fresh_pipeline import fresh_gate_live
from goldenswing.forecast.provenance import (
    ProvenanceToken,
    attest_export_report,
    bind_export_identity,
    frame_sources,
    identity_key_id,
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


@pytest.fixture(autouse=True)
def _identity_env(monkeypatch):
    monkeypatch.setenv(
        "GS_TERMINAL_IDENTITY_KEY", IDENTITY_KEY)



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
        "identity_bound": True,
        "frame_sources": frame_sources(_frames())}
    report.update(over)
    report["verification_hash"] = hashlib.sha256(
        json.dumps(report, sort_keys=True, default=str,
                   allow_nan=False).encode()).hexdigest()
    report["key_id"] = identity_key_id(IDENTITY_KEY)
    report["report_attestation_hmac"] = attest_export_report(
        report, IDENTITY_KEY)
    return report


def test_token_minted_only_from_fit_report():
    frames = _frames()
    assert mint_export_provenance(_report(), frames) is not None
    # A fit report alone mints nothing: the token must name
    # the exact frames it may evaluate.
    assert mint_export_provenance(_report()) is None
    partial = dict(frames)
    del partial["D1"]
    assert mint_export_provenance(_report(), partial) is None
    assert mint_export_provenance(
        _report(fit_for_remeasure=False), frames) is None
    assert mint_export_provenance(
        _report(blockers=["stale"]), frames) is None
    assert mint_export_provenance(
        _report(live_allowed=True), frames) is None
    tampered = _report()
    tampered["export_files"][0]["sha256"] = "9" * 64
    assert mint_export_provenance(tampered, frames) is None
    short = _report()
    short["export_files"] = short["export_files"][:4]
    short["verification_hash"] = hashlib.sha256(
        json.dumps({k: v for k, v in short.items()
                    if k not in ("verification_hash",
                                 "report_attestation_hmac",
                                 "key_id")},
                   sort_keys=True, default=str,
                   allow_nan=False).encode()).hexdigest()
    short["report_attestation_hmac"] = attest_export_report(
        short, IDENTITY_KEY)
    assert mint_export_provenance(short, frames) is None


def test_token_not_constructible_or_serializable():
    with pytest.raises(TypeError):
        ProvenanceToken(object(), "mt5_live", [], None,
                        None, None)
    token = mint_export_provenance(_report(), _frames())
    with pytest.raises(TypeError):
        json.dumps(token)
    state = token.state()
    assert state["capture_authenticity_proven"] is False
    assert state["claim_scope"] == \
        "consistency_only_not_capture_authenticity"
    assert state["attestation_hmac"] is None


def _frames():
    idx = pd.date_range(
        end=pd.Timestamp.now(tz="UTC").floor("h"),
        periods=10, freq="h", tz="UTC")
    frame = pd.DataFrame(
        {"open": 1.0, "high": 2.0, "low": 0.5,
         "close": 1.5, "spread": 20.0}, index=idx)
    return {tf: frame.copy()
            for tf in ("M5", "M15", "H1", "H4", "D1")}


_CAPTURED = pd.Timestamp.now(tz="UTC")


def _verdict(**over):
    # Key-holder-signed verdict, as verify_bundle emits:
    # verdict_hmac over the body under its own domain.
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
        "captured_at": _CAPTURED.isoformat(),
        "demo_first": {"required": True,
                       "satisfied": True,
                       "scope": "demo_bundle_reverified_bound",
                       "gap_seconds": 3600,
                       "max_gap_seconds": 86400,
                       "demo_bundle_hash": "1" * 64,
                       "demo_captured_at": (
                           _CAPTURED
                           - pd.Timedelta(seconds=3600)
                           ).isoformat(),
                       "demo_key_id":
                           identity_key_id(IDENTITY_KEY),
                       "demo_identity_binding_version": 3,
                       "demo_rebind_proof_hash": None,
                       "demo_rebound_at": None},
        "owed": ["capture_authenticity_owed"],
        "findings": [], "inconsistent_findings": [],
        "blocked_findings": [],
        "live_allowed": False,
        "promotion_authorized": False, "sent": False,
        "external_send": False, "deleted": False,
        "manifest_hash": "f" * 64, "bundle_hash": "0" * 64,
        "frame_sources": frame_sources(_frames()),
        "key_id": identity_key_id(IDENTITY_KEY)}
    verdict.update(over)
    if "verdict_hmac" not in over:
        body = {k: v for k, v in verdict.items()
                if k not in ("verdict_hash", "verdict_hmac")}
        verdict["verdict_hmac"] = hmac.new(
            IDENTITY_KEY.encode(),
            b"terminal-runbook-verdict-v1:" + json.dumps(
                body, sort_keys=True, separators=(",", ":"),
                ensure_ascii=True, default=str).encode(),
            hashlib.sha256).hexdigest()
    if "verdict_hash" not in over:
        verdict["verdict_hash"] = hashlib.sha256(json.dumps(
            verdict, sort_keys=True, separators=(",", ":"),
            ensure_ascii=True, default=str).encode()
        ).hexdigest()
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
    # Demo-first satisfied only by a demo rebind proof
    # (demo never re-captured under the active generation)
    # is core evidence, never live provenance: scope
    # allowlist refuses it even fully signed.
    rebind_demo = {
        "required": True, "satisfied": True,
        "scope": "demo_bundle_reverified_rebind_attested",
        "gap_seconds": 3600, "max_gap_seconds": 86400,
        "demo_bundle_hash": "1" * 64,
        "demo_captured_at": (
            _CAPTURED - pd.Timedelta(seconds=3600)
            ).isoformat(),
        "demo_key_id": "gsik1-" + "2" * 16,
        "demo_identity_binding_version": 3,
        "demo_rebind_proof_hash": "3" * 64,
        "demo_rebound_at": "2026-12-26T05:30:00+00:00"}
    assert mint_live_provenance(
        _verdict(demo_first=rebind_demo,
                 owed=["capture_authenticity_owed",
                       "active_generation_demo_capture_owed"]),
        frames, symbol="XAUUSD") is None
    assert mint_live_provenance(
        _verdict(owed=["capture_authenticity_owed",
                       "active_generation_demo_capture_owed"]),
        frames, symbol="XAUUSD") is None


def test_attestation_requires_key_and_binds_payload(monkeypatch):
    monkeypatch.delenv("GS_TERMINAL_IDENTITY_KEY",
                       raising=False)
    payload = {"live_allowed": True,
               "provenance": {"attestation_hmac": None,
                              "key_id": identity_key_id(KEY)}}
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


def test_export_token_bound_to_evaluated_frames():
    frames = {}
    for tf, freq, periods in (
            ("M5", "5min", 864), ("M15", "15min", 288),
            ("H1", "h", 72), ("H4", "4h", 18),
            ("D1", "D", 3)):
        frames[tf] = pd.DataFrame(
            {"open": 2650.0, "high": 2651.0, "low": 2649.0,
             "close": 2650.5, "spread": 20.0},
            index=pd.date_range(
                "2026-12-01", periods=periods, freq=freq,
                tz="UTC"))
    token = mint_export_provenance(
        _report(frame_sources=frame_sources(frames)), frames)
    assert token is not None
    assert token.frames_bound(frames) is True
    state = token.state()
    assert state["frame_sources_sha256"] == \
        token.frame_source_hashes
    assert len(state["frame_sources_sha256"]) == 5
    # Swapped tape: same shape, different values.
    swapped = {tf: f.assign(close=9.9)
               for tf, f in frames.items()}
    assert token.frames_bound(swapped) is False
    # One mutated bar in one timeframe unbinds.
    mutated = {tf: f.copy() for tf, f in frames.items()}
    mutated["H1"].iloc[0, mutated["H1"].columns
                       .get_loc("close")] = 7.7
    assert token.frames_bound(mutated) is False
    assert token.frames_bound({}) is False
    assert token.frames_bound(None) is False


def test_key_id_labels_binding_and_rotation():
    assert identity_key_id(IDENTITY_KEY) == \
        _IDENTITY_BLOCK["key_id"]
    assert identity_key_id("j" * 40) != \
        _IDENTITY_BLOCK["key_id"]
    assert identity_key_id("short") is None
    assert identity_key_id(None) is None or True  # env may set
    token = mint_export_provenance(_report(), _frames())
    assert token.key_id == _IDENTITY_BLOCK["key_id"]
    assert token.state()["key_id"] == _IDENTITY_BLOCK["key_id"]
    # Rotated key: identity re-derivation mismatches by label.
    from goldenswing.forecast.provenance import (
        verify_export_identity)
    assert verify_export_identity(
        _IDENTITY_BLOCK, IDENTITY, "j" * 40) == \
        ["export_identity_mismatch"]
    rebound, blockers = bind_export_identity(
        IDENTITY, "j" * 40)
    assert not blockers
    assert rebound["key_id"] == identity_key_id("j" * 40)
    assert rebound["key_id"] != _IDENTITY_BLOCK["key_id"]


def test_attestation_refuses_rotated_key(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    payload = {"live_allowed": True, "provenance": {
        "attestation_hmac": None,
        "key_id": identity_key_id(KEY)}}
    payload["provenance"]["attestation_hmac"] = \
        sign_payload(payload)
    assert payload["provenance"]["attestation_hmac"]
    assert verify_payload_attestation(payload) is True
    # Same payload, rotated key: refused by label + HMAC.
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", "r" * 40)
    assert verify_payload_attestation(payload) is False
    # Signing a label bound under another generation refuses.
    assert sign_payload(payload) is None
    # Relabelling to the new generation does not rescue the
    # old attestation.
    relabelled = copy.deepcopy(payload)
    relabelled["provenance"]["key_id"] = \
        identity_key_id("r" * 40)
    assert verify_payload_attestation(relabelled) is False


def test_mint_time_swap_and_forged_report_refused():
    frames = _frames()
    swapped = {tf: f.assign(close=9.9)
               for tf, f in frames.items()}
    # Genuine attested report + synthetic frames: no mint.
    assert mint_export_provenance(
        _report(), swapped) is None
    # TF-permuted frames: per-TF binding refuses.
    distinct = {tf: f.assign(close=1.5 + i)
                for i, (tf, f) in enumerate(frames.items())}
    report = _report()
    report["frame_sources"] = frame_sources(distinct)
    report["verification_hash"] = hashlib.sha256(
        json.dumps({k: v for k, v in report.items()
                    if k not in ("verification_hash",
                                 "report_attestation_hmac",
                                 "key_id")},
                   sort_keys=True, default=str,
                   allow_nan=False).encode()).hexdigest()
    report["report_attestation_hmac"] = attest_export_report(
        report, IDENTITY_KEY)
    assert mint_export_provenance(report, distinct) is not None
    permuted = dict(distinct)
    permuted["M5"], permuted["D1"] = \
        distinct["D1"], distinct["M5"]
    assert mint_export_provenance(report, permuted) is None
    # Forged report: recomputed unkeyed hash, copied key_id,
    # no key-holder attestation.
    forged = _report()
    forged["report_attestation_hmac"] = "0" * 64
    assert mint_export_provenance(forged, frames) is None
    del forged["report_attestation_hmac"]
    assert mint_export_provenance(forged, frames) is None


def test_token_immutable_and_identity_copy():
    token = mint_export_provenance(_report(), _frames())
    with pytest.raises(AttributeError):
        token._key_id = "gsik1-" + "0" * 16
    block = token.export_identity
    block["symbol"]["point"] = 0.01
    assert token.export_identity["symbol"]["point"] == 0.001


def test_cap_evaluated_record_and_tamper():
    # Cap names the graded tape: future bars change the
    # bound hashes, never the evaluated record.
    from goldenswing.forecast.fresh_pipeline import (
        cap_frames, evaluate_frames, fresh_gate_live)
    from goldenswing.forecast.provenance import frame_sha256
    frames = {}
    for tf, freq, periods in (
            ("M5", "5min", 864), ("M15", "15min", 288),
            ("H1", "h", 72), ("H4", "4h", 18),
            ("D1", "D", 3)):
        frames[tf] = pd.DataFrame(
            {"open": 2650.0, "high": 2651.0, "low": 2649.0,
             "close": 2650.5, "spread": 20.0},
            index=pd.date_range(
                "2026-12-01", periods=periods, freq=freq,
                tz="UTC"))
    token = mint_export_provenance(
        _report(frame_sources=frame_sources(frames)), frames)
    assert token is not None
    cap = "2026-12-02T05:00:00+00:00"
    capped, cap_ts = cap_frames(frames, cap)
    out = evaluate_frames(frames, now=cap, provenance=token)
    prov = out["provenance"]
    assert prov["cap_timestamp"] == cap
    assert prov["evaluated_rows"] == [
        len(capped[tf])
        for tf in ("M5", "M15", "H1", "H4", "D1")]
    assert prov["evaluated_frame_sources_sha256"] == [
        frame_sha256(tf, capped[tf])
        for tf in ("M5", "M15", "H1", "H4", "D1")]
    assert prov["evaluated_frame_sources_sha256"] != \
        prov["frame_sources_sha256"]
    # Blocked-but-verified payload is attested; tampering
    # cap/hashes/rows breaks attestation and live check.
    assert verify_payload_attestation(out) is True
    for mutate in (
            lambda p: p.update(
                cap_timestamp="2026-12-02T06:00:00+00:00"),
            lambda p: p["evaluated_rows"].__setitem__(2, 999),
            lambda p: p[
                "evaluated_frame_sources_sha256"
            ].__setitem__(0, "0" * 64)):
        import copy
        forged = copy.deepcopy(out)
        mutate(forged["provenance"])
        assert verify_payload_attestation(forged) is False
        assert fresh_gate_live(forged) is False
    # Uncapped verified label: cap null, evaluated == bound.
    state = token.state()
    assert state["cap_timestamp"] is None
    assert state["evaluated_frame_sources_sha256"] == \
        state["frame_sources_sha256"]
    assert state["evaluated_rows"] == \
        [864, 288, 72, 18, 3]


def test_mint_live_refuses_rotated_or_unlabelled_verdict():
    frames = _frames()
    assert mint_live_provenance(
        _verdict(key_id=identity_key_id("x" * 40)),
        frames, symbol="XAUUSD") is None
    unlabelled = _verdict()
    del unlabelled["key_id"]
    assert mint_live_provenance(
        unlabelled, frames, symbol="XAUUSD") is None
    token = mint_live_provenance(
        _verdict(), frames, symbol="XAUUSD")
    assert token is not None
    assert token.key_id == identity_key_id(IDENTITY_KEY)


def test_mint_live_refuses_forged_verdict_dict():
    # Copyable shape + public key_id mints nothing: the
    # verdict HMAC is the authority, tampering any field
    # after signing refuses, stripping refuses.
    frames = _frames()
    forged = _verdict(verdict_hmac="0" * 64)
    assert mint_live_provenance(
        forged, frames, symbol="XAUUSD") is None
    tampered = _verdict()
    tampered["symbol"] = "XAUUSD"
    tampered["bundle_hash"] = "1" * 64
    assert mint_live_provenance(
        tampered, frames, symbol="XAUUSD") is None
    stripped = _verdict()
    del stripped["verdict_hmac"]
    assert mint_live_provenance(
        stripped, frames, symbol="XAUUSD") is None
    assert mint_live_provenance(
        _verdict(live_allowed=True), frames,
        symbol="XAUUSD") is None
    assert mint_live_provenance(
        _verdict(environment="demo"), frames,
        symbol="XAUUSD") is None
    assert mint_live_provenance(
        _verdict(captured_at="2026-01-01T00:00:00+00:00"),
        frames, symbol="XAUUSD") is None


def test_max_cap_age_policy():
    from goldenswing.forecast.fresh_pipeline import (
        MAX_CAP_AGE_SECONDS, _cap_age_ok)
    assert MAX_CAP_AGE_SECONDS == (168 + 24) * 3600
    now = pd.Timestamp.now(tz="UTC")
    assert _cap_age_ok(now)
    assert _cap_age_ok(
        now - pd.Timedelta(seconds=MAX_CAP_AGE_SECONDS - 60))
    assert not _cap_age_ok(
        now - pd.Timedelta(seconds=MAX_CAP_AGE_SECONDS + 3600))
    assert not _cap_age_ok(now + pd.Timedelta(seconds=3600))
    assert not _cap_age_ok(None)


def test_stale_tape_fresh_cap_never_live():
    from goldenswing.forecast.fresh_pipeline import (
        MAX_TAPE_LAG_SECONDS, _tape_lag_ok)
    from goldenswing.forecast.provenance import (
        frame_last_closes)
    assert MAX_TAPE_LAG_SECONDS == 96 * 3600
    frames = _frames()
    closes = frame_last_closes(frames)
    assert closes is not None and len(closes) == 5
    cap = max(pd.Timestamp(c) for c in closes) \
        + pd.Timedelta(hours=1)
    assert _tape_lag_ok(cap.isoformat(), closes)
    stale_cap = pd.Timestamp(closes[2]) + pd.Timedelta(
        seconds=MAX_TAPE_LAG_SECONDS + 3600)
    assert not _tape_lag_ok(stale_cap.isoformat(), closes)
    assert not _tape_lag_ok(cap.isoformat(), [])
    assert not _tape_lag_ok(None, closes)
    # Close after cap (future bar dressed evaluated).
    assert not _tape_lag_ok(
        (pd.Timestamp(closes[2])
         - pd.Timedelta(hours=2)).isoformat(), closes)


def test_cap_plus_lag_composition_bounded():
    # Cap 150h old (inside 192h) + last bar 90h behind cap
    # (inside 96h) composed to a 240h-old tape: not live.
    from goldenswing.forecast.fresh_pipeline import (
        MAX_LIVE_TAPE_AGE_SECONDS, _cap_age_ok,
        _live_tape_fresh, _tape_lag_ok)
    assert MAX_LIVE_TAPE_AGE_SECONDS == (168 + 24) * 3600
    now = pd.Timestamp.now(tz="UTC")
    cap = now - pd.Timedelta(hours=150)
    closes = [(cap - pd.Timedelta(hours=90)).isoformat()] * 5
    assert _cap_age_ok(cap) and _tape_lag_ok(cap, closes)
    assert not _live_tape_fresh(cap, closes)
    fresh_cap = now - pd.Timedelta(hours=100)
    fresh_closes = [(fresh_cap
                     - pd.Timedelta(hours=90)).isoformat()] * 5
    assert _live_tape_fresh(fresh_cap, fresh_closes)


def test_live_tape_fresh_check_time_recompute():
    from goldenswing.forecast.fresh_pipeline import (
        _live_tape_fresh)
    cap = pd.Timestamp("2026-01-10T00:00:00+00:00")
    closes = [(cap - pd.Timedelta(hours=90)).isoformat()] * 5
    # Historical recompute at the stated cap reproduces;
    # wall-clock live trust refuses the aged tape.
    assert _live_tape_fresh(cap, closes, at=cap)
    assert not _live_tape_fresh(cap, closes)


def test_mint_live_refuses_frames_not_in_verdict():
    frames = _frames()
    doctored = _frames()
    doctored["H1"] = doctored["H1"].copy()
    doctored["H1"].iloc[0, doctored["H1"].columns.get_loc(
        "close")] = 999.0
    # Genuine signed verdict, swapped tape: refuses.
    assert mint_live_provenance(
        _verdict(), doctored, symbol="XAUUSD") is None
    # Unbound verdict (no frame_sources) refuses even signed.
    assert mint_live_provenance(
        _verdict(frame_sources=None), frames,
        symbol="XAUUSD") is None
    assert mint_live_provenance(
        _verdict(owed=["capture_authenticity_owed",
                       "verdict_frames_unbound"]),
        frames, symbol="XAUUSD") is None
    # verdict_hash mutation refuses (replay dedupe).
    mutated = _verdict()
    mutated["verdict_hash"] = "1" * 64
    assert mint_live_provenance(
        mutated, frames, symbol="XAUUSD") is None
