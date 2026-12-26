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
        lambda frames, sources=None: copy.deepcopy(artifact))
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
