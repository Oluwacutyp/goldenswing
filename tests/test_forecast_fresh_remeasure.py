"""Fresh-window remeasurement: causal honesty + artifact truth.

The repo data ends before FRESH_START, so the committed artifact
must say inconclusive_zero_blocks with null gate values — a
remeasurement that invents numbers, or reads zero blocks as a
measurement, fails here. The causal audit must pass on real repo
frames and fail closed if it ever does not.
"""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.forecast import remeasure as rm
from goldenswing.forecast.fresh_pipeline import FRESH_START

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "forecast-fresh-remeasure.json"


def _artifact():
    return json.loads(ARTIFACT.read_text(encoding="utf-8"))


def test_committed_artifact_is_zero_block_honest():
    a = _artifact()
    assert a["artifact"] == "forecast-fresh-remeasure-v1"
    assert a["gate_set_version"] == "p5-gates-v1"
    assert a["fresh_start"] == str(FRESH_START)
    assert a["blocks_evaluated"] == 0
    assert a["fresh_rows_graded"] == 0
    assert a["status"] == "inconclusive_zero_blocks"
    assert a["live_allowed"] is False
    assert a["live_variant"] is None
    for entry in a["variants"].values():
        assert entry["n_scored"] == 0
        assert entry["auc_up"] is None
        assert entry["auc_dn"] is None
        assert entry["ece_up"] is None
        assert entry["hit_rate"] is None
        assert entry["live_allowed"] is False
    assert a["variant_order"] == [
        "expanding_all", "trend_matched", "vol_matched",
        "trend_vol_matched"]
    assert a["frames_missing_from_full_stack"] == ["H4", "D1"]


def test_artifact_provenance_hashes_match_repo_data():
    a = _artifact()
    assert a["sources"], "provenance must name its data"
    for source in a["sources"]:
        raw = (ROOT / source["path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == source["sha256"]
        # Every source ends before the fresh window opens: that
        # is why zero blocks is the honest result today.
        assert pd.Timestamp(source["end"]) < FRESH_START


def test_causal_audit_passes_on_repo_frames():
    frames, _sources = rm.load_repo_frames(ROOT)
    audit = rm.causal_audit(frames)
    assert audit["status"] == "pass"
    assert audit["max_abs_diff"] == 0.0
    assert audit["rows_compared"] > 1000
    assert audit["regime_labels_unchanged"] is True


def test_remeasure_reproduces_committed_artifact():
    frames, sources = rm.load_repo_frames(ROOT)
    fresh = rm.remeasure(frames, sources)
    committed = _artifact()
    for key in ("status", "blocks_evaluated", "live_allowed",
                "frames_used", "frames_missing_from_full_stack",
                "feature_rows", "feature_span", "variants",
                "causal_audit"):
        assert fresh[key] == committed[key], key


def test_failed_causal_audit_forces_blocked(monkeypatch):
    frames, sources = rm.load_repo_frames(ROOT)
    monkeypatch.setattr(
        rm, "causal_audit",
        lambda _frames: {"status": "fail", "rows_compared": 1,
                         "max_abs_diff": 1.0, "cut": None})
    out = rm.remeasure(frames, sources)
    assert out["live_allowed"] is False
    assert out["live_variant"] is None


def test_future_mutation_cannot_move_past_features():
    # Direct truncation invariance, independent of the audit
    # wrapper: scale the future, past rows identical.
    frames, _sources = rm.load_repo_frames(ROOT)
    from goldenswing.forecast.mtf import build_mtf_frame
    X = build_mtf_frame(frames)
    cut = X.index[len(X) // 3]
    mutated = {}
    for tf, frame in frames.items():
        copy = frame.copy()
        future = copy.index > cut
        for col in ("open", "high", "low", "close"):
            copy.loc[future, col] = copy.loc[future, col] * 0.9
        mutated[tf] = copy
    X2 = build_mtf_frame(mutated)
    common = X.index[X.index <= cut].intersection(X2.index)
    assert len(common) > 500
    assert np.array_equal(
        X.loc[common].to_numpy(dtype=float),
        X2.loc[common].to_numpy(dtype=float),
        equal_nan=True)
