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
