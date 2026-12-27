"""Demo-side identity-binding version in verdict + label.

The label stated the real binding generation (v3) but the
demo generation was implied-by-complete, not stated: a
token whose demo binding was spec-unbound read exactly
like a v3-demo one downstream. The signed verdict
demo_first now names demo_identity_binding_version (from
the demo verdict, 0-3 or null), live minting requires
exactly 3 (demo_identity_binding_version_unbound), and
the label is 33 keys with the demo version inside the
attestation (live exactly 3, export/fixture null).
Legacy 32-key refuses even re-signed, never relabelled.
Forecast BLOCKED, live_allowed=false. Synthetic only.
"""
import copy
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path

from goldenswing.forecast.fresh_pipeline import (
    _payload_clean, _provenance_state,
    _provenance_verified_state, check_provenance_artifact)
from goldenswing.forecast.provenance import (
    mint_live_provenance_diagnosed, sign_payload,
    verify_payload_attestation)
from tests.test_stored_token_binding_version import (
    KEY, _frames, _live_state, _live_verdict)

ROOT = Path(__file__).resolve().parent.parent


def _resign(verdict):
    verdict.pop("verdict_hash", None)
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


def test_live_demo_v3_mints_and_label_names_it(monkeypatch):
    token, state = _live_state(monkeypatch)
    assert token.demo_identity_binding_version == 3
    assert token.demo_first[
        "demo_identity_binding_version"] == 3
    assert len(state) == 33
    assert state["demo_identity_binding_version"] == 3
    assert _provenance_verified_state(state) is True
    assert _payload_clean({"provenance": state}) is True
    for bad in (None, 0, 1, 2, 4, True, 3.0, "3",
                10 ** 12):
        mutant = copy.deepcopy(state)
        mutant["demo_identity_binding_version"] = bad
        assert _provenance_verified_state(mutant) is False, bad
        assert _payload_clean(
            {"provenance": mutant}) is (bad is None), bad


def test_legacy_demo_version_refuses_mint(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    # Signed verdicts naming no demo version (exact
    # legacy shape, demo generation implied-by-complete)
    # or a legacy/respelled generation refuse by the
    # distinct name -- including an honest v2 demo whose
    # owed propagated (generation judged before owed).
    absent = _live_verdict()
    del absent["demo_first"][
        "demo_identity_binding_version"]
    absent = _resign(absent)
    token, reason = mint_live_provenance_diagnosed(
        absent, _frames(), symbol="XAUUSD")
    assert token is None and reason == \
        "demo_identity_binding_version_unbound"
    for bad in (None, 0, 1, 2, 4, True, 3.0, "3"):
        verdict = _live_verdict()
        verdict["demo_first"][
            "demo_identity_binding_version"] = bad
        verdict = _resign(verdict)
        token, reason = mint_live_provenance_diagnosed(
            verdict, _frames(), symbol="XAUUSD")
        assert token is None, bad
        assert reason == \
            "demo_identity_binding_version_unbound", bad


def test_v2_demo_with_owed_refuses_by_generation(monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", KEY)
    verdict = _live_verdict(owed=[
        "capture_authenticity_owed",
        "identity_binding_v2_symbol_spec_unbound"])
    verdict["demo_first"][
        "demo_identity_binding_version"] = 2
    verdict = _resign(verdict)
    token, reason = mint_live_provenance_diagnosed(
        verdict, _frames(), symbol="XAUUSD")
    assert token is None
    assert reason == \
        "demo_identity_binding_version_unbound"


def test_legacy_32key_refused_even_resigned(monkeypatch):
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
    del legacy["provenance"][
        "demo_identity_binding_version"]
    assert len(legacy["provenance"]) == 32
    legacy["provenance"]["attestation_hmac"] = \
        sign_payload(legacy)
    assert verify_payload_attestation(legacy)
    verdict = check_provenance_artifact(legacy)
    assert verdict["classification"] == \
        "legacy_32key_refused"
    assert verdict["verified"] is False
    assert verdict["findings"] == [
        "legacy_32key_no_demo_identity_binding_version"]
    assert "33key" in verdict["remedy"]
    assert "never_relabel" in verdict["remedy"]
    assert verdict["demo_identity_binding_version"] is None
    # Current shape echoes exact 3 only, both generations.
    payload["provenance"]["attestation_hmac"] = \
        sign_payload(payload)
    checked = check_provenance_artifact(payload)
    assert checked["identity_binding_version"] == 3
    assert checked["demo_identity_binding_version"] == 3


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
    # A dressed demo 3 on the export lane refuses: no
    # demo precondition exists there to be version 3 of.
    export["demo_identity_binding_version"] = 3
    assert _provenance_verified_state(export) is False
    zeroed = _provenance_state(None)
    assert len(zeroed) == 33
    assert zeroed["demo_identity_binding_version"] is None
    spec = importlib.util.spec_from_file_location(
        "forecast_fresh_pipeline_demobindver",
        ROOT / "scripts" / "forecast_fresh_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert len(module._unverified_provenance()) == 33
    assert module._unverified_provenance()[
        "demo_identity_binding_version"] is None
    # Script token-binding covers the demo version: a
    # transplanted demo generation beside the token
    # refuses.
    token, _state = _live_state(monkeypatch)
    assert module._token_binds(token, token.state()) is True
    transplanted = {**token.state(),
                    "demo_identity_binding_version": None}
    assert module._token_binds(
        token, transplanted) is False
    dressed = copy.deepcopy(
        module._artifact_payload({}, None))
    dressed["provenance"][
        "demo_identity_binding_version"] = 3
    verdict = check_provenance_artifact(dressed)
    assert verdict["verified"] is False
    assert "fixture_block_not_canonical" in \
        verdict["findings"]
    assert verdict["demo_identity_binding_version"] is None


def test_verdict_demo_first_surfaces_version():
    # verify_bundle demo_first always names the field:
    # null when no demo was judged, never guessed.
    from goldenswing.execution.terminal_snapshot_runbook \
        import verify_bundle
    import pandas as pd
    now = pd.Timestamp.now(tz="UTC").to_pydatetime()
    verdict = verify_bundle({}, now=now)
    assert verdict["demo_first"][
        "demo_identity_binding_version"] is None


def test_summaries_and_docs_name_demo_version():
    for name in ("forecast_fresh_pipeline.py",
                 "forecast_fresh_remeasure.py",
                 "terminal_snapshot_runbook.py"):
        text = (ROOT / "scripts" / name).read_text()
        assert "demo_identity_binding_version=" in text, name
    docs = (ROOT / "docs"
            / "FORECAST_FIT_BUNDLE_RUNBOOK.md").read_text()
    assert "demo_identity_binding_version" in docs
    assert "legacy_32key_no_demo_identity_" \
        "binding_version" in docs
    assert "33-key" in docs
    terminal = (ROOT / "docs"
                / "TERMINAL_SNAPSHOT_RUNBOOK.md").read_text()
    assert "demo_identity_binding_version_unbound" \
        in terminal
    runner = (ROOT / "goldenswing" / "execution"
              / "mt5_runner.py").read_text()
    assert "demo_identity_binding_" in runner
