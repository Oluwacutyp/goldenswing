"""Causal matrix + verdict reproducibility.

One cut / one mutation (PR3) can miss a builder reading
future order or future existence. The matrix must pass every
cell on repo frames; tampered artifacts/verdicts must fail
with named findings; a passing audit still promotes nothing.
"""
import copy
import json
from pathlib import Path

import pytest

from goldenswing.forecast import causal as ca
from goldenswing.forecast import remeasure as rm

ROOT = Path(__file__).resolve().parents[1]


def _json(name):
    return json.loads(
        (ROOT / "docs" / name).read_text(encoding="utf-8"))


def test_causal_matrix_passes_every_cell_on_repo_frames():
    frames, _sources = rm.load_repo_frames(ROOT)
    matrix = ca.causal_audit_matrix(frames)
    assert matrix["status"] == "pass"
    assert matrix["cells_total"] == 15  # 3 cuts x 5 mutations
    assert matrix["cells_failed"] == 0
    for cell in matrix["cells"]:
        assert cell["max_abs_diff"] == 0.0, cell
        assert cell["regime_labels_unchanged"] is True, cell
        assert cell["rows_compared"] > 100, cell
    mutations = {c["mutation"] for c in matrix["cells"]}
    assert mutations == set(ca.MUTATIONS)


def test_matrix_refuses_unknown_mutation_and_bad_cut():
    frames, _sources = rm.load_repo_frames(ROOT)
    with pytest.raises(ValueError):
        ca.causal_audit_matrix(frames, mutations=("peek",))
    with pytest.raises(ValueError):
        ca.causal_audit_matrix(frames, cut_fractions=(1.5,))


def test_committed_artifacts_reproduce():
    frames, sources = rm.load_repo_frames(ROOT)
    repro = ca.verify_remeasure_artifact(
        _json("forecast-fresh-remeasure.json"), frames, sources)
    assert repro["status"] == "pass", repro["findings"]
    assert repro["live_claim_consistent"] is False
    verdict = ca.verify_gate_verdict(
        _json("forecast-gate-verdict.json"))
    assert verdict["status"] == "pass", verdict["findings"]
    # Friction 0.388 and stability fail, AUC/ECE unmeasured:
    # blocked is the only justified status.
    assert verdict["justified_live"] is False
    assert verdict["gates_from_measured"]["friction"] is False


def test_tampered_remeasure_artifact_fails_named():
    artifact = _json("forecast-fresh-remeasure.json")
    forged = copy.deepcopy(artifact)
    forged["live_allowed"] = True
    forged["status"] = "live"
    forged["live_variant"] = "expanding_all"
    out = ca.verify_remeasure_artifact(forged)
    assert out["status"] == "fail"
    assert any("zero blocks" in f for f in out["findings"])
    invented = copy.deepcopy(artifact)
    invented["variants"]["expanding_all"]["auc_up"] = 0.99
    out = ca.verify_remeasure_artifact(invented)
    assert out["status"] == "fail"
    assert any("zero blocks" in f for f in out["findings"])


def test_tampered_gate_verdict_fails_named():
    verdict = _json("forecast-gate-verdict.json")
    loosened = copy.deepcopy(verdict)
    loosened["thresholds"]["oos_auc_min_each_direction"] = 0.40
    out = ca.verify_gate_verdict(loosened)
    assert out["status"] == "fail"
    assert any("frozen" in f for f in out["findings"])
    promoted = copy.deepcopy(verdict)
    promoted["live_allowed"] = True
    promoted["status"] = "live"
    out = ca.verify_gate_verdict(promoted)
    assert out["status"] == "fail"
    assert any("do not all pass" in f for f in out["findings"])


def test_artifact_hash_is_content_identity():
    artifact = _json("forecast-fresh-remeasure.json")
    digest = ca.artifact_hash(artifact)
    assert digest == ca.artifact_hash(copy.deepcopy(artifact))
    stamped = dict(artifact, artifact_hash=digest)
    assert ca.artifact_hash(stamped) == digest
    assert ca.verify_remeasure_artifact(stamped)["status"] \
        == "pass"
    stamped["blocks_evaluated"] = 3
    out = ca.verify_remeasure_artifact(stamped)
    assert out["status"] == "fail"
    assert any("artifact_hash" in f for f in out["findings"])


def test_full_audit_promotes_nothing():
    frames, sources = rm.load_repo_frames(ROOT)
    audit = ca.causal_audit(
        frames, sources,
        _json("forecast-fresh-remeasure.json"),
        _json("forecast-gate-verdict.json"))
    assert audit["status"] == "pass"
    assert audit["promotion_authorized"] is False


def test_boolean_measured_values_never_justify_live():
    # Striker F1: True >= 0.55 / False <= 0.10 in Python;
    # booleans are claims, not measurements.
    verdict = _json("forecast-gate-verdict.json")
    forged = copy.deepcopy(verdict)
    forged["measured"] = {
        "oos_auc_up": True, "oos_auc_dn": True,
        "calibration_ece": False, "friction_hit_rate": True,
        "stability": "pass"}
    forged["live_allowed"] = True
    forged["status"] = "live"
    out = ca.verify_gate_verdict(forged)
    assert out["status"] == "fail"
    assert out["justified_live"] is False
    assert any("not a measured unit value" in f
               for f in out["findings"])


def test_negative_blocks_and_failing_variant_not_live():
    # Striker F2: blocks must be a count, and the live
    # variant's own values must clear the frozen gates.
    artifact = _json("forecast-fresh-remeasure.json")
    forged = copy.deepcopy(artifact)
    forged["blocks_evaluated"] = -1
    forged["live_allowed"] = True
    forged["status"] = "live"
    forged["live_variant"] = "expanding_all"
    forged["variants"]["expanding_all"].update(
        live_allowed=True, auc_up=0.10, auc_dn=None,
        ece_up=9.9, ece_dn=None, hit_rate=0.0, blockers=[])
    out = ca.verify_remeasure_artifact(forged)
    assert out["status"] == "fail"
    assert out["live_claim_consistent"] is False
    assert any("blocks_evaluated" in f for f in out["findings"])
    assert any("own gate values" in f for f in out["findings"])


def test_recomputation_compares_every_key(monkeypatch):
    # Striker F3: provenance keys are load-bearing; exact
    # recomputation compares all of them, not a subset.
    artifact = _json("forecast-fresh-remeasure.json")
    monkeypatch.setattr(
        rm, "remeasure",
        lambda frames, sources=None, now=None,
        provenance=None: copy.deepcopy(artifact))
    for tamper in (
            lambda a: a.update(threshold=0.1),
            lambda a: a.update(
                fresh_start="2020-01-01 00:00:00+00:00"),
            lambda a: a["sources"][0].update(sha256="0" * 64),
            lambda a: a.update(feature_columns=["x"]),
            lambda a: a.update(fresh_rows_graded=999)):
        forged = copy.deepcopy(artifact)
        tamper(forged)
        out = ca.verify_remeasure_artifact(forged, frames={})
        assert out["status"] == "fail", out
        assert any("recomputation disagrees" in f
                   or "frozen value" in f
                   for f in out["findings"]), out["findings"]


def test_zero_block_ece_dn_is_invented_measurement():
    # Striker F4: ece_dn is a gate value like the others.
    artifact = _json("forecast-fresh-remeasure.json")
    forged = copy.deepcopy(artifact)
    forged["variants"]["expanding_all"]["ece_dn"] = 0.01
    out = ca.verify_remeasure_artifact(forged)
    assert out["status"] == "fail"
    assert any("ece_dn measured at zero blocks" in f
               for f in out["findings"])


def test_vacuous_matrix_never_passes():
    # Striker F5: zero cells audited is not a pass.
    frames, _sources = rm.load_repo_frames(ROOT)
    with pytest.raises(ValueError):
        ca.causal_audit_matrix(frames, cut_fractions=())
    with pytest.raises(ValueError):
        ca.causal_audit_matrix(frames, mutations=())


def test_dropped_past_rows_fail_the_cell():
    # Striker F6: survivor comparison would pass a builder
    # that drops past rows when the future changes.
    import pandas as pd
    index = pd.date_range("2026-01-01", periods=200,
                          freq="h", tz="UTC")
    base = pd.DataFrame({"x": range(200)}, index=index,
                        dtype=float)
    dropped = base.iloc[::2]
    rows, diff, problem = ca._past_equal(
        base, dropped, index[100])
    assert diff is None
    assert "past row set changed" in problem
    assert rows == 101


def test_promotion_flavoured_status_is_named():
    # Striker F7: status is a closed vocabulary in both
    # verifiers; only blocked/live (remeasure adds its two
    # blocked spellings) may be stated.
    verdict = _json("forecast-gate-verdict.json")
    forged = copy.deepcopy(verdict)
    forged["status"] = "ready_to_trade"
    out = ca.verify_gate_verdict(forged)
    assert out["status"] == "fail"
    assert any("closed vocabulary" in f
               for f in out["findings"])
    artifact = _json("forecast-fresh-remeasure.json")
    forged = copy.deepcopy(artifact)
    forged["blocks_evaluated"] = 3
    forged["status"] = "ready_to_trade"
    out = ca.verify_remeasure_artifact(forged)
    assert out["status"] == "fail"
    assert any("closed vocabulary" in f
               for f in out["findings"])


def test_nan_tamper_is_named_not_a_crash():
    # Striker F8: non-finite tampering is a finding.
    artifact = _json("forecast-fresh-remeasure.json")
    forged = copy.deepcopy(artifact)
    forged["threshold"] = float("nan")
    out = ca.verify_remeasure_artifact(forged)
    assert out["status"] == "fail"
    assert out["artifact_hash"] is None
    assert any("not canonically hashable" in f
               for f in out["findings"])
    verdict = _json("forecast-gate-verdict.json")
    forged = copy.deepcopy(verdict)
    forged["measured"]["friction_hit_rate"] = float("nan")
    out = ca.verify_gate_verdict(forged)
    assert out["status"] == "fail"
    assert any("not a measured unit value" in f
               for f in out["findings"])


def _consistent_live():
    """A live claim that is internally consistent in every
    field the verifier can judge without frames. This is
    the honesty bound (consistency is not recomputation);
    each residual test below breaks exactly one leg of it
    and must fail named."""
    artifact = _json("forecast-fresh-remeasure.json")
    artifact["blocks_evaluated"] = 1
    artifact["fresh_rows_graded"] = 168
    artifact["evidence_level"] = (
        "prequential fresh-window gate measurement on the "
        "frames named above")
    hashes = [c * 64 for c in "abcde"]
    artifact["sources"] = [
        {"timeframe": tf, "path": f"export:{tf}",
         "sha256": h, "bytes": 1, "rows": 100000,
         "start": "2026-12-12", "end": "2026-12-13"}
        for tf, h in zip(
            ("M5", "M15", "H1", "H4", "D1"), hashes)]
    artifact["provenance"] = {
        "verified": True, "kind": "mt5_export_verified",
        "label": "verified", "source_count": 5,
        "sources_sha256": hashes,
        "frame_sources_sha256": [c * 64 for c in "12345"],
        "cap_timestamp": __import__(
            "datetime").datetime.now(
            __import__("datetime").timezone.utc).isoformat(),
        "evaluated_frame_sources_sha256":
            [c * 64 for c in "6789a"],
        "evaluated_rows": [100000, 50000, 10000, 3000, 1000],
        "evaluated_last_bar_close": [
            __import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            ).isoformat()] * 5,
        "evaluated_first_bar_open": [
            "2020-01-01T00:00:00+00:00"] * 5,
        "key_id": __import__(
            "goldenswing.forecast.provenance",
            fromlist=["identity_key_id"]
        ).identity_key_id("t" * 40),
        "manifest_hash": "f" * 64,
        "verification_hash": "0" * 64, "bundle_hash": None,
        "captured_at": None, "demo_scope": None,
        "demo_bundle_hash": None, "demo_captured_at": None,
        "demo_key_id": None, "demo_gap_seconds": None,
        "demo_max_gap_seconds": None,
        "demo_identity_change_declared": [],
        "account_environment": "demo",
                "symbol_name": "XAUUSDm",
                "symbol_digits": 3, "symbol_point": 0.001,
                "terminal_build": 4755,
        "identity_binding_version": None,
        "demo_identity_binding_version": None,
        "capture_authenticity_proven": False,
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "attestation_hmac": None}
    _now = __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc)
    artifact["friction_spread_source"] = (
        "h1_bar_spread_points_x_bound_symbol_point")
    artifact["feature_span"] = [
        (_now - __import__("datetime").timedelta(
            days=30)).isoformat(), _now.isoformat()]
    artifact["frames_used"] = ["M5", "M15", "H1", "H4", "D1"]
    artifact["frames_missing_from_full_stack"] = []
    artifact["feature_columns"] = ca._expected_columns(
        artifact["frames_used"])
    artifact["status"] = "live"
    artifact["live_allowed"] = True
    artifact["live_variant"] = "expanding_all"
    for name, entry in artifact["variants"].items():
        entry["n_scored"] = 168
        entry["abstained"] = 0
    artifact["variants"]["expanding_all"].update(
        fired=100, auc_up=0.99, auc_dn=0.99, ece_up=0.0,
        ece_dn=0.0, hit_rate=0.99, blockers=[],
        live_allowed=True)
    # Honesty bound is a key holder's consistent claim:
    # attestation must really verify over the artifact.
    import os
    os.environ["GS_TERMINAL_IDENTITY_KEY"] = "t" * 40
    from goldenswing.forecast.provenance import sign_payload
    artifact["provenance"]["attestation_hmac"] = \
        sign_payload(artifact)
    assert artifact["provenance"]["attestation_hmac"]
    return artifact


def _fails_with(out, needle):
    assert out["status"] == "fail", out
    assert any(needle in f for f in out["findings"]), \
        out["findings"]


def test_consistent_live_claim_is_the_honesty_bound():
    out = ca.verify_remeasure_artifact(_consistent_live())
    assert out["status"] == "pass", out["findings"]
    assert out["live_claim_consistent"] is True


def test_forged_causal_audit_shape_never_passes_live():
    # Residual 1a: {"status": "pass"} alone -- no cut, rows,
    # diff, regime or method -- verified live.
    forged = _consistent_live()
    forged["causal_audit"] = {"status": "pass"}
    _fails_with(ca.verify_remeasure_artifact(forged),
                "causal_audit")
    for mutate in (
            lambda c: c.update(rows_compared=0),
            lambda c: c.update(max_abs_diff=0.1),
            lambda c: c.update(
                regime_labels_unchanged=False),
            lambda c: c.update(method="trust me"),
            lambda c: c.update(cut=""),
            lambda c: c.update(cut=None),
            lambda c: c.update(rows_compared=10 ** 9),
            lambda c: c.update(promotion_authorized=True)):
        forged = _consistent_live()
        mutate(forged["causal_audit"])
        _fails_with(ca.verify_remeasure_artifact(forged),
                    "causal_audit")


def test_matrix_causal_audit_recounts_its_cells():
    # Residual 1b: cells_failed=15 with failing cells but
    # status pass verified at zero blocks.
    artifact = _json("forecast-fresh-remeasure.json")
    cells = [{
        "cut": "2026-07-07 19:00:00+00:00",
        "cut_fraction": frac, "mutation": mutation,
        "status": "fail", "rows_compared": 100,
        "max_abs_diff": None,
        "regime_labels_unchanged": False,
        "problem": "past row set changed",
    } for frac in (0.25, 0.5, 0.75)
        for mutation in ca.MUTATIONS]
    artifact["causal_audit"] = {
        "status": "pass",
        "feature_rows": artifact["feature_rows"],
        "cells_total": 15, "cells_failed": 15,
        "cells": cells,
        "method": "at each cut, mutate every bar opening "
                  "after it (scale/constant/reverse/"
                  "truncate); past feature rows and regime "
                  "labels must be identical"}
    _fails_with(ca.verify_remeasure_artifact(artifact),
                "failing cells")
    artifact["causal_audit"]["cells_failed"] = 0
    _fails_with(ca.verify_remeasure_artifact(artifact),
                "cells_failed does not recount")


def test_forged_sources_and_features_never_pass_live():
    # Residual 1c: sources=[], feature_rows=0 and
    # feature_columns=["x"] beside blocks>0 verified live.
    for mutate, needle in (
            (lambda a: a.update(sources=[]), "sources"),
            (lambda a: a.update(
                sources=a["sources"][:2]), "sources"),
            (lambda a: a["sources"][3].update(
                timeframe="H1"), "sources"),
            (lambda a: a["sources"][0].update(
                timeframe="M1"), "source entry"),
            (lambda a: a["sources"][0].update(rows=0),
             "source entry"),
            (lambda a: a.update(frames_used=["H1"]),
             "frames_missing"),
            (lambda a: a.update(feature_columns=["x"]),
             "feature_columns")):
        forged = _consistent_live()
        mutate(forged)
        _fails_with(ca.verify_remeasure_artifact(forged),
                    needle)
    forged = _consistent_live()
    forged["feature_rows"] = 0
    forged["feature_span"] = [None, None]
    _fails_with(ca.verify_remeasure_artifact(forged),
                "feature_rows")


def test_live_variant_count_arithmetic_is_judged():
    # Residual 1d: a live variant with n_scored=0, fired=0
    # and invented gate values verified live.
    forged = _consistent_live()
    forged["variants"]["expanding_all"].update(
        n_scored=0, abstained=3 * 168, fired=0)
    out = ca.verify_remeasure_artifact(forged)
    _fails_with(out, "no rows scored")
    assert out["live_claim_consistent"] is False
    for mutate, needle in (
            (lambda e: e.update(fired=3 * 168 + 1),
             "fired exceeds"),
            (lambda e: e.update(abstained=1),
             "does not recount"),
            (lambda e: e.update(fired=0),
             "no signals fired")):
        forged = _consistent_live()
        mutate(forged["variants"]["expanding_all"])
        _fails_with(ca.verify_remeasure_artifact(forged),
                    needle)
    forged = _consistent_live()
    forged["fresh_rows_graded"] = 999
    _fails_with(ca.verify_remeasure_artifact(forged),
                "fresh_rows_graded does not recount")


def test_extra_promotion_keys_are_named_in_both_verifiers():
    # Residual 2: promotion_authorized/live_now riding
    # beside either artifact verified pass, unjudged.
    forged = _consistent_live()
    forged["promotion_authorized"] = True
    forged["live_now"] = True
    out = ca.verify_remeasure_artifact(forged)
    _fails_with(out, "unexpected key 'promotion_authorized'")
    _fails_with(out, "unexpected key 'live_now'")
    verdict = _json("forecast-gate-verdict.json")
    verdict["promotion_authorized"] = True
    verdict["live_now"] = True
    out = ca.verify_gate_verdict(verdict)
    _fails_with(out, "unexpected key 'promotion_authorized'")
    _fails_with(out, "unexpected key 'live_now'")
    # Exact key sets are nested too, and missing keys are
    # named, not defaulted.
    forged = _consistent_live()
    forged["variants"]["expanding_all"][
        "promotion_authorized"] = True
    _fails_with(ca.verify_remeasure_artifact(forged),
                "unexpected key 'promotion_authorized'")
    forged = _consistent_live()
    del forged["limits"]
    _fails_with(ca.verify_remeasure_artifact(forged),
                "missing key 'limits'")
    verdict = _json("forecast-gate-verdict.json")
    verdict["measured"]["promotion_authorized"] = True
    _fails_with(ca.verify_gate_verdict(verdict),
                "unexpected key 'promotion_authorized'")
    verdict = _json("forecast-gate-verdict.json")
    verdict["thresholds"]["live_now"] = True
    _fails_with(ca.verify_gate_verdict(verdict),
                "unexpected key 'live_now'")
    verdict = _json("forecast-gate-verdict.json")
    del verdict["ruler"]
    _fails_with(ca.verify_gate_verdict(verdict),
                "missing key 'ruler'")


def test_unhashable_tampering_is_named_not_a_crash():
    # Residual 3: unhashable blockers/status raised
    # TypeError out of both verifiers.
    forged = _consistent_live()
    forged["variants"]["expanding_all"]["blockers"] = [
        {"x": 1}]
    _fails_with(ca.verify_remeasure_artifact(forged),
                "blockers is not a blocker list")
    forged = _consistent_live()
    forged["status"] = {"x": 1}
    _fails_with(ca.verify_remeasure_artifact(forged),
                "closed vocabulary")
    forged = _consistent_live()
    forged["causal_audit"]["status"] = ["pass"]
    _fails_with(ca.verify_remeasure_artifact(forged),
                "causal_audit.status")
    forged = _consistent_live()
    forged["frames_used"] = [{"x": 1}]
    _fails_with(ca.verify_remeasure_artifact(forged),
                "frames_used")
    forged = _consistent_live()
    forged[1] = "zzz"
    _fails_with(ca.verify_remeasure_artifact(forged),
                "unexpected key 1")
    verdict = _json("forecast-gate-verdict.json")
    verdict["status"] = ["live"]
    _fails_with(ca.verify_gate_verdict(verdict),
                "closed vocabulary")
    verdict = _json("forecast-gate-verdict.json")
    verdict["measured"]["stability"] = ["pass"]
    _fails_with(ca.verify_gate_verdict(verdict),
                "measured.stability")
