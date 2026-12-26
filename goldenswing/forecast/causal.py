"""Causal-invariance matrix + live-gate verdict reproducibility.

PR3's ``causal_audit`` proved one claim at one cut with one
mutation (scale the future +5%). One cut can sit in a quiet
regime and one mutation can miss a builder that reads future
*order* or future *existence* rather than future magnitude.
This module widens the proof and closes the reproducibility
loop around the committed verdict artifacts:

- ``causal_audit_matrix``: several cuts x several future
  mutations (scale up, scale down, constant future, reversed
  future order, truncated future). Past feature rows and
  regime labels must be identical under every one. A builder
  using full-sample ranks, centred windows, bfill, or
  whole-frame normalisation fails at least one cell.
- ``artifact_hash``: canonical SHA-256 of an artifact dict,
  so a committed verdict can be re-identified byte-for-byte
  in content terms regardless of JSON formatting.
- ``verify_remeasure_artifact``: internal consistency of a
  remeasure artifact (status/live/blocks/causal/variant
  arithmetic, null honesty at zero blocks, first-passing
  variant selection) and, when frames are supplied, exact
  recomputation comparison. Tampering with any load-bearing
  field is a named finding, never silently absorbed.
- ``verify_gate_verdict``: the committed gate-verdict
  artifact must state the frozen p5-gates-v1 thresholds and
  a status its own measured values justify: live only when
  every gate is measured and passing; any failure or null
  (unmeasured) gate means blocked.

Nothing here promotes: ``promotion_authorized`` is always
False. A passing audit means the evidence is reproducible
and causal, not that the forecast may trade.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np

from .fresh_pipeline import VARIANTS, regime_labels
from .governance import GATE_SET_VERSION, GATES
from .mtf import _atr, build_mtf_frame, close_stamped_frames

AUDIT_SCHEMA = "forecast-causal-audit-v1"
DEFAULT_CUT_FRACTIONS = (0.25, 0.5, 0.75)
MUTATIONS = ("scale_up", "scale_down", "constant_future",
             "reversed_future", "truncated_future")
_OHLC = ("open", "high", "low", "close")


def _aware(index):
    return index if index.tz is not None \
        else index.tz_localize("UTC")


def _mutate(frames, cut, mutation):
    out = {}
    for tf, frame in frames.items():
        if frame is None or len(frame) == 0:
            out[tf] = frame
            continue
        future = np.asarray(_aware(frame.index) > cut)
        if mutation == "truncated_future":
            out[tf] = frame.loc[~future].copy()
            continue
        copy = frame.copy()
        cols = [c for c in _OHLC if c in copy.columns]
        if not future.any() or not cols:
            out[tf] = copy
            continue
        if mutation == "scale_up":
            copy.loc[future, cols] = \
                copy.loc[future, cols].astype(float) * 1.05
        elif mutation == "scale_down":
            copy.loc[future, cols] = \
                copy.loc[future, cols].astype(float) * 0.90
        elif mutation == "constant_future":
            past = copy.loc[~future, "close"] \
                if "close" in copy.columns else None
            anchor = float(past.iloc[-1]) if past is not None \
                and len(past) else 1.0
            copy.loc[future, cols] = anchor
        elif mutation == "reversed_future":
            block = copy.loc[future, cols].to_numpy(dtype=float)
            copy.loc[future, cols] = block[::-1]
        else:  # pragma: no cover - guarded by caller
            raise ValueError(f"unknown mutation {mutation!r}")
        out[tf] = copy
    return out


def _past_equal(base_X, mutated_X, cut):
    if list(base_X.columns) != list(mutated_X.columns):
        return 0, None, "feature columns changed"
    common = base_X.index[base_X.index <= cut].intersection(
        mutated_X.index)
    if len(common) == 0:
        return 0, None, "no past rows in common"
    a = base_X.loc[common].to_numpy(dtype=float)
    b = mutated_X.loc[common].to_numpy(dtype=float)
    if a.shape != b.shape:
        return int(len(common)), None, "feature shape changed"
    both_nan = np.isnan(a) & np.isnan(b)
    diff = np.where(both_nan, 0.0, np.abs(a - b))
    if np.isnan(diff).any():
        return int(len(common)), None, \
            "NaN pattern changed in past rows"
    return int(len(common)), float(diff.max()), None


def _regime_equal(frames, mutated, cut):
    try:
        h1 = close_stamped_frames(frames)["H1"]
        h1m = close_stamped_frames(mutated)["H1"]
    except Exception:  # noqa: BLE001 - named, not hidden
        return None
    reg = regime_labels(h1["close"], _atr(h1))
    reg2 = regime_labels(h1m["close"], _atr(h1m))
    past = reg.index[reg.index <= cut].intersection(reg2.index)
    if len(past) == 0:
        return None
    return bool((reg.loc[past].to_numpy()
                 == reg2.loc[past].to_numpy()).all())


def causal_audit_matrix(frames: dict,
                        cut_fractions=DEFAULT_CUT_FRACTIONS,
                        mutations=MUTATIONS) -> dict:
    """Future-mutation invariance across cuts and mutations.

    Every cell must leave past feature rows bit-identical
    (max_abs_diff exactly 0.0, NaN pattern included) and past
    regime labels unchanged. Any cell failing, or too few
    rows to audit, is named; inconclusive never reads pass.
    """
    unknown = [m for m in mutations if m not in MUTATIONS]
    if unknown:
        raise ValueError(f"unknown mutations {unknown!r}")
    base_X = build_mtf_frame(frames)
    if len(base_X) < 100:
        return {"status": "inconclusive", "cells": [],
                "reason": "too few feature rows to audit",
                "feature_rows": int(len(base_X))}
    cells = []
    for frac in cut_fractions:
        if not 0.0 < float(frac) < 1.0:
            raise ValueError(f"cut fraction {frac!r} outside (0,1)")
        cut = base_X.index[int(len(base_X) * float(frac))]
        for mutation in mutations:
            mutated = _mutate(frames, cut, mutation)
            rows, diff, problem = _past_equal(
                base_X, build_mtf_frame(mutated), cut)
            regime = _regime_equal(frames, mutated, cut)
            ok = problem is None and diff == 0.0 \
                and regime is True
            cells.append({
                "cut": str(cut), "cut_fraction": float(frac),
                "mutation": mutation,
                "status": "pass" if ok else "fail",
                "rows_compared": rows, "max_abs_diff": diff,
                "regime_labels_unchanged": regime,
                "problem": problem,
            })
    failed = [c for c in cells if c["status"] != "pass"]
    return {
        "status": "pass" if not failed else "fail",
        "feature_rows": int(len(base_X)),
        "cells_total": len(cells),
        "cells_failed": len(failed),
        "cells": cells,
        "method": "at each cut, mutate every bar opening "
                  "after it (scale/constant/reverse/truncate); "
                  "past feature rows and regime labels must "
                  "be identical",
    }


def artifact_hash(artifact: dict) -> str:
    """Canonical content hash; formatting-independent and
    blind to a top-level ``artifact_hash`` field itself."""
    body = {k: v for k, v in artifact.items()
            if k != "artifact_hash"}
    canonical = json.dumps(body, sort_keys=True,
                           separators=(",", ":"),
                           allow_nan=False, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def verify_remeasure_artifact(artifact: dict, frames=None,
                              sources=None) -> dict:
    """Consistency + optional exact recomputation check.

    Findings name every load-bearing inconsistency. A live
    claim needs blocks > 0, a passing causal audit, and the
    live variant to be the first predeclared variant whose
    own entry says live; zero blocks must carry null gate
    values and inconclusive status.
    """
    findings = []
    if not isinstance(artifact, dict):
        return {"status": "fail",
                "findings": ["artifact is not an object"]}
    if artifact.get("gate_set_version") != GATE_SET_VERSION:
        findings.append("gate_set_version is not "
                        f"{GATE_SET_VERSION}")
    blocks = artifact.get("blocks_evaluated")
    live = artifact.get("live_allowed")
    status = artifact.get("status")
    variants = artifact.get("variants") or {}
    order = [s["name"] for s in VARIANTS]
    if artifact.get("variant_order") != order:
        findings.append("variant_order is not the predeclared "
                        "order")
    if set(variants) != set(order):
        findings.append("variants do not match the predeclared "
                        "set")
    causal_status = (artifact.get("causal_audit") or {}).get(
        "status")
    if blocks == 0:
        if status != "inconclusive_zero_blocks":
            findings.append("zero blocks but status is not "
                            "inconclusive_zero_blocks")
        if live is not False or \
                artifact.get("live_variant") is not None:
            findings.append("zero blocks but a live claim is "
                            "stated")
        for name, entry in variants.items():
            for key in ("auc_up", "auc_dn", "ece_up",
                        "hit_rate"):
                if entry.get(key) is not None:
                    findings.append(
                        f"{name}.{key} measured at zero blocks")
    if live is True:
        if not blocks:
            findings.append("live with no complete blocks")
        if causal_status != "pass":
            findings.append("live without a passing causal "
                            "audit")
        passing = [n for n in order
                   if (variants.get(n) or {}).get(
                       "live_allowed") is True]
        if not passing or \
                artifact.get("live_variant") != passing[0]:
            findings.append("live_variant is not the first "
                            "passing predeclared variant")
        if status != "live":
            findings.append("live_allowed true but status is "
                            "not live")
    elif status == "live":
        findings.append("status live but live_allowed is not "
                        "true")
    if "artifact_hash" in artifact and \
            artifact["artifact_hash"] != artifact_hash(artifact):
        findings.append("artifact_hash does not match content")
    recomputed = None
    if frames is not None:
        from .remeasure import remeasure
        fresh = remeasure(frames, sources)
        recomputed = artifact_hash(fresh)
        for key in ("status", "blocks_evaluated",
                    "live_allowed", "live_variant",
                    "frames_used",
                    "frames_missing_from_full_stack",
                    "feature_rows", "feature_span", "variants",
                    "causal_audit"):
            if fresh.get(key) != artifact.get(key):
                findings.append(
                    f"recomputation disagrees on {key}")
    return {
        "status": "pass" if not findings else "fail",
        "findings": findings,
        "artifact_hash": artifact_hash(artifact),
        "recomputed_hash": recomputed,
        "live_claim_consistent": live is True and not findings,
    }


def verify_gate_verdict(verdict: dict) -> dict:
    """The committed verdict must justify its own status
    under the frozen thresholds it states."""
    findings = []
    if not isinstance(verdict, dict):
        return {"status": "fail",
                "findings": ["verdict is not an object"]}
    if verdict.get("gate_set_version") != GATE_SET_VERSION:
        findings.append("gate_set_version is not "
                        f"{GATE_SET_VERSION}")
    expected = {
        "oos_auc_min_each_direction": GATES.oos_min_auc,
        "oos_horizon": GATES.oos_horizon,
        "calibration_ece_max": GATES.cal_max_ece,
        "friction_hit_rate_gt": 0.50,
        "stability_chunk_auc_min": GATES.stability_min_auc,
        "stability_chunks": GATES.stability_chunks,
    }
    thresholds = verdict.get("thresholds") or {}
    for key, want in expected.items():
        if thresholds.get(key) != want:
            findings.append(
                f"threshold {key} is {thresholds.get(key)!r}, "
                f"frozen value is {want!r}")
    measured = verdict.get("measured") or {}
    gates = {
        "out_of_sample": (
            measured.get("oos_auc_up") is not None
            and measured.get("oos_auc_dn") is not None
            and measured["oos_auc_up"] >= GATES.oos_min_auc
            and measured["oos_auc_dn"] >= GATES.oos_min_auc),
        "calibration": (
            measured.get("calibration_ece") is not None
            and measured["calibration_ece"]
            <= GATES.cal_max_ece),
        "friction": (
            measured.get("friction_hit_rate") is not None
            and measured["friction_hit_rate"] > 0.50),
        "stability": measured.get("stability") == "pass",
    }
    justified_live = all(gates.values())
    if verdict.get("live_allowed") is True and not justified_live:
        findings.append("live_allowed true but measured gates "
                        f"do not all pass: {gates}")
    if justified_live and verdict.get("live_allowed") is not True:
        findings.append("all measured gates pass but verdict "
                        "does not state live")
    if verdict.get("live_allowed") is True and \
            verdict.get("status") != "live":
        findings.append("live_allowed true but status is not "
                        "live")
    if verdict.get("live_allowed") is not True and \
            verdict.get("status") == "live":
        findings.append("status live but live_allowed is not "
                        "true")
    return {
        "status": "pass" if not findings else "fail",
        "findings": findings,
        "gates_from_measured": gates,
        "justified_live": justified_live,
        "verdict_hash": artifact_hash(verdict),
    }


def causal_audit(frames: dict, sources=None,
                 remeasure_artifact=None,
                 gate_verdict=None) -> dict:
    """Full audit bundle. Promotes nothing, ever."""
    matrix = causal_audit_matrix(frames)
    repro = verify_remeasure_artifact(
        remeasure_artifact, frames, sources) \
        if remeasure_artifact is not None else None
    verdict = verify_gate_verdict(gate_verdict) \
        if gate_verdict is not None else None
    ok = matrix["status"] == "pass" \
        and (repro is None or repro["status"] == "pass") \
        and (verdict is None or verdict["status"] == "pass")
    return {
        "artifact": AUDIT_SCHEMA,
        "gate_set_version": GATE_SET_VERSION,
        "status": "pass" if ok else "fail",
        "causal_matrix": matrix,
        "remeasure_reproducibility": repro,
        "gate_verdict_reproducibility": verdict,
        "promotion_authorized": False,
        "evidence_level": (
            "causal invariance across cuts/mutations plus "
            "artifact/verdict reproducibility; not a gate "
            "measurement and never a promotion"),
    }
