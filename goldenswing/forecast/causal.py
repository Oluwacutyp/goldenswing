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
import math

import numpy as np

from .fresh_pipeline import (
    BLOCK_BARS,
    FRESH_START,
    HORIZON,
    THRESHOLD,
    VARIANTS,
    regime_labels,
)
from .governance import GATE_SET_VERSION, GATES
from .mtf import _atr, build_mtf_frame, close_stamped_frames

AUDIT_SCHEMA = "forecast-causal-audit-v1"
DEFAULT_CUT_FRACTIONS = (0.25, 0.5, 0.75)
MUTATIONS = ("scale_up", "scale_down", "constant_future",
             "reversed_future", "truncated_future")
_OHLC = ("open", "high", "low", "close")
_GATE_VALUE_KEYS = ("auc_up", "auc_dn", "ece_up", "ece_dn",
                    "hit_rate")
_BLOCKER_VOCAB = {"out_of_sample", "calibration", "friction",
                  "stability"}
_REMEASURE_STATUSES = {"inconclusive_zero_blocks", "blocked",
                       "blocked_causal_audit", "live"}
_VERDICT_STATUSES = {"blocked", "live"}
_SELECTION_RULE = ("first predeclared variant passing all "
                   "gates; never best score, never flipped")


def _is_number(value) -> bool:
    """A measured number: int/float, never bool, finite.

    JSON ``true``/``false`` compare as 1/0 in Python, so an
    unchecked ``True >= 0.55`` would certify a live claim
    with no measured numbers at all. Booleans are claims,
    not measurements, and are refused here."""
    return type(value) in (int, float) \
        and math.isfinite(float(value))


def _is_unit(value) -> bool:
    return _is_number(value) and 0.0 <= float(value) <= 1.0


def _is_count(value) -> bool:
    return type(value) is int and value >= 0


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
    base_past = base_X.index[base_X.index <= cut]
    mutated_past = mutated_X.index[mutated_X.index <= cut]
    if len(base_past) == 0:
        return 0, None, "no past rows in common"
    # Row-set equality, not survivor comparison: a builder
    # that drops (or invents) past rows when the future
    # changes has read the future, however identical the
    # surviving rows are.
    if len(base_past) != len(mutated_past) or \
            not base_past.equals(mutated_past):
        missing = len(base_past.difference(mutated_past))
        extra = len(mutated_past.difference(base_past))
        return int(len(base_past)), None, (
            f"past row set changed under future mutation "
            f"(missing {missing}, extra {extra})")
    common = base_past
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
    past = reg.index[reg.index <= cut]
    past2 = reg2.index[reg2.index <= cut]
    if len(past) == 0:
        return None
    if len(past) != len(past2) or not past.equals(past2):
        return False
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
    if isinstance(cut_fractions, (str, bytes)) or \
            isinstance(mutations, (str, bytes)):
        raise ValueError("cut_fractions and mutations must "
                         "be sequences, not strings")
    cut_fractions = tuple(cut_fractions)
    mutations = tuple(mutations)
    if not cut_fractions or not mutations:
        raise ValueError("empty cut/mutation config audits "
                         "nothing; a vacuous matrix never "
                         "reads pass")
    if len(set(mutations)) != len(mutations):
        raise ValueError("duplicate mutations in config")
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
        if not _is_number(frac) or \
                not 0.0 < float(frac) < 1.0:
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


def _safe_hash(artifact, findings, label):
    """Hash, or a named finding: tampered types (NaN, inf,
    unserialisable values) must fail named, never crash the
    verifier whose contract is named findings."""
    try:
        return artifact_hash(artifact)
    except (ValueError, TypeError) as exc:
        findings.append(
            f"{label} is not canonically hashable: {exc}")
        return None

def _variant_gate_state(name, entry, findings):
    """Validate one variant entry; return True only when its
    own measured values clear every frozen gate with no
    blockers and a live claim. A live claim whose entry
    fails its own gates is a named finding, never a pass
    because some other field says live."""
    if not isinstance(entry, dict):
        findings.append(f"variant {name} is not an object")
        return False
    for key in ("n_scored", "abstained", "fired"):
        if not _is_count(entry.get(key)):
            findings.append(
                f"{name}.{key} is not a non-negative count: "
                f"{entry.get(key)!r}")
    for key in _GATE_VALUE_KEYS:
        value = entry.get(key)
        if value is not None and not _is_unit(value):
            findings.append(
                f"{name}.{key} is not a measured unit value: "
                f"{value!r}")
    blockers = entry.get("blockers")
    if not isinstance(blockers, list) or \
            any(b not in _BLOCKER_VOCAB for b in blockers) or \
            len(set(blockers)) != len(blockers):
        findings.append(
            f"{name}.blockers is not a blocker list: "
            f"{blockers!r}")
        blockers = []
    if type(entry.get("live_allowed")) is not bool:
        findings.append(
            f"{name}.live_allowed is not a boolean: "
            f"{entry.get('live_allowed')!r}")
    values_pass = (
        _is_unit(entry.get("auc_up"))
        and entry["auc_up"] >= GATES.oos_min_auc
        and _is_unit(entry.get("auc_dn"))
        and entry["auc_dn"] >= GATES.oos_min_auc
        and _is_unit(entry.get("ece_up"))
        and entry["ece_up"] <= GATES.cal_max_ece
        and _is_unit(entry.get("ece_dn"))
        and entry["ece_dn"] <= GATES.cal_max_ece
        and _is_unit(entry.get("hit_rate"))
        and entry["hit_rate"] > 0.50)
    if entry.get("live_allowed") is True and not values_pass:
        findings.append(
            f"{name} claims live but its own gate values do "
            "not clear the frozen thresholds")
    if entry.get("live_allowed") is True and blockers:
        findings.append(
            f"{name} claims live with blockers {blockers}")
    if values_pass and not blockers and \
            entry.get("live_allowed") is not True:
        findings.append(
            f"{name} clears every gate with no blockers but "
            "does not claim live")
    return bool(values_pass and not blockers
                and entry.get("live_allowed") is True)


def verify_remeasure_artifact(artifact: dict, frames=None,
                              sources=None) -> dict:
    """Consistency + optional exact recomputation check.

    Findings name every load-bearing inconsistency. A live
    claim needs a positive complete-block count, a passing
    causal audit, and the live variant to be the first
    predeclared variant whose own measured values clear
    every frozen gate; zero blocks must carry null gate
    values (ece_dn included) and inconclusive status.
    Status is a closed vocabulary: a promotion-flavoured
    status outside it is a finding, not a pass. With frames
    supplied, recomputation compares every key, load-bearing
    provenance included.
    """
    findings = []
    if not isinstance(artifact, dict):
        return {"status": "fail",
                "findings": ["artifact is not an object"],
                "artifact_hash": None,
                "recomputed_hash": None,
                "live_claim_consistent": False}
    if artifact.get("artifact") != \
            "forecast-fresh-remeasure-v1":
        findings.append("artifact schema is not "
                        "forecast-fresh-remeasure-v1")
    if artifact.get("gate_set_version") != GATE_SET_VERSION:
        findings.append("gate_set_version is not "
                        f"{GATE_SET_VERSION}")
    # Load-bearing measurement constants are frozen by the
    # pipeline; tampering with what was measured is named
    # even without frames to recompute from.
    for key, want in (
            ("fresh_start", str(FRESH_START)),
            ("block_bars", BLOCK_BARS),
            ("horizon", HORIZON),
            ("selection_rule", _SELECTION_RULE)):
        if artifact.get(key) != want:
            findings.append(
                f"{key} is {artifact.get(key)!r}, frozen "
                f"value is {want!r}")
    if not _is_number(artifact.get("threshold")) or \
            float(artifact["threshold"]) != float(THRESHOLD):
        findings.append(
            f"threshold is {artifact.get('threshold')!r}, "
            f"frozen value is {THRESHOLD!r}")
    blocks = artifact.get("blocks_evaluated")
    if not _is_count(blocks):
        findings.append(
            f"blocks_evaluated is not a non-negative count: "
            f"{blocks!r}")
        blocks = None
    if not _is_count(artifact.get("fresh_rows_graded")):
        findings.append(
            "fresh_rows_graded is not a non-negative count: "
            f"{artifact.get('fresh_rows_graded')!r}")
    if not _is_count(artifact.get("feature_rows")):
        findings.append(
            "feature_rows is not a non-negative count: "
            f"{artifact.get('feature_rows')!r}")
    columns = artifact.get("feature_columns")
    if not isinstance(columns, list) or not columns or \
            any(not isinstance(c, str) for c in columns) or \
            len(set(columns)) != len(columns):
        findings.append("feature_columns is not a list of "
                        "unique column names")
    sources_stated = artifact.get("sources")
    if not isinstance(sources_stated, list):
        findings.append("sources is not a list")
    else:
        for entry in sources_stated:
            digest = entry.get("sha256") \
                if isinstance(entry, dict) else None
            if not isinstance(entry, dict) or \
                    not isinstance(entry.get("timeframe"), str) \
                    or not isinstance(entry.get("path"), str) \
                    or not _is_count(entry.get("rows")) \
                    or not isinstance(digest, str) \
                    or len(digest) != 64 \
                    or any(c not in "0123456789abcdef"
                           for c in digest):
                findings.append(
                    f"source entry is malformed: {entry!r}")
    live = artifact.get("live_allowed")
    if type(live) is not bool:
        findings.append(
            f"live_allowed is not a boolean: {live!r}")
    status = artifact.get("status")
    if status not in _REMEASURE_STATUSES:
        findings.append(
            f"status {status!r} is not in the closed "
            f"vocabulary {sorted(_REMEASURE_STATUSES)}")
    variants = artifact.get("variants")
    if not isinstance(variants, dict):
        findings.append("variants is not an object")
        variants = {}
    order = [s["name"] for s in VARIANTS]
    if artifact.get("variant_order") != order:
        findings.append("variant_order is not the predeclared "
                        "order")
    if set(variants) != set(order):
        findings.append("variants do not match the predeclared "
                        "set")
    passing = [name for name in order
               if _variant_gate_state(
                   name, variants.get(name), findings)]
    causal = artifact.get("causal_audit")
    causal_status = causal.get("status") \
        if isinstance(causal, dict) else None
    if causal_status not in ("pass", "fail", "inconclusive"):
        findings.append(
            f"causal_audit.status {causal_status!r} is not "
            "pass/fail/inconclusive")
    if blocks == 0:
        if status != "inconclusive_zero_blocks":
            findings.append("zero blocks but status is not "
                            "inconclusive_zero_blocks")
        if live is not False or \
                artifact.get("live_variant") is not None:
            findings.append("zero blocks but a live claim is "
                            "stated")
        if artifact.get("fresh_rows_graded") != 0:
            findings.append("zero blocks but fresh rows are "
                            "stated graded")
        for name, entry in variants.items():
            if not isinstance(entry, dict):
                continue
            for key in _GATE_VALUE_KEYS:
                if entry.get(key) is not None:
                    findings.append(
                        f"{name}.{key} measured at zero blocks")
            for key in ("n_scored", "abstained", "fired"):
                if entry.get(key) != 0:
                    findings.append(
                        f"{name}.{key} nonzero at zero blocks")
            if entry.get("live_allowed") is not False:
                findings.append(
                    f"{name} claims live at zero blocks")
    elif blocks:
        expected_status = (
            "live" if live is True else
            "blocked_causal_audit"
            if causal_status != "pass" else "blocked")
        if status in _REMEASURE_STATUSES and \
                status != expected_status:
            findings.append(
                f"status {status!r} inconsistent with "
                f"blocks/live/causal state; expected "
                f"{expected_status!r}")
        if passing and causal_status == "pass" and \
                live is not True:
            findings.append(
                "a variant clears every gate and the causal "
                "audit passes, but the artifact does not "
                "state live")
    if live is True:
        if not blocks:
            findings.append("live with no complete blocks")
        if causal_status != "pass":
            findings.append("live without a passing causal "
                            "audit")
        if not passing or \
                artifact.get("live_variant") != passing[0]:
            findings.append("live_variant is not the first "
                            "gate-clearing predeclared variant")
        if status != "live":
            findings.append("live_allowed true but status is "
                            "not live")
    else:
        if status == "live":
            findings.append("status live but live_allowed is "
                            "not true")
        if artifact.get("live_variant") is not None:
            findings.append("live_variant stated without a "
                            "live claim")
    digest = _safe_hash(artifact, findings, "artifact")
    if "artifact_hash" in artifact and digest is not None \
            and artifact["artifact_hash"] != digest:
        findings.append("artifact_hash does not match content")
    recomputed = None
    if frames is not None:
        from .remeasure import remeasure
        fresh = remeasure(frames, sources)
        recomputed = _safe_hash(fresh, findings,
                                "recomputed artifact")
        # Exact means every key: fresh_start, threshold,
        # sources (hashes included), feature_columns and
        # fresh_rows_graded are load-bearing provenance, not
        # decoration outside the comparison.
        for key in sorted(set(fresh) | set(artifact)):
            if key == "artifact_hash":
                continue
            if key not in fresh:
                findings.append(
                    f"recomputation has no {key}; artifact "
                    "states it")
            elif key not in artifact:
                findings.append(
                    f"recomputation disagrees on {key}: "
                    "missing from artifact")
            elif fresh[key] != artifact[key]:
                findings.append(
                    f"recomputation disagrees on {key}")
    return {
        "status": "pass" if not findings else "fail",
        "findings": findings,
        "artifact_hash": digest,
        "recomputed_hash": recomputed,
        "live_claim_consistent": live is True and not findings,
    }


def verify_gate_verdict(verdict: dict) -> dict:
    """The committed verdict must justify its own status
    under the frozen thresholds it states.

    Measured values must be measured numbers: booleans,
    NaN, strings and out-of-unit values are named findings
    and clear no gate. Status is the closed vocabulary
    blocked/live, exactly matching what the measured
    values justify.
    """
    findings = []
    if not isinstance(verdict, dict):
        return {"status": "fail",
                "findings": ["verdict is not an object"],
                "gates_from_measured": {},
                "justified_live": False,
                "verdict_hash": None}
    if verdict.get("artifact") != "forecast-gate-verdict":
        findings.append("artifact schema is not "
                        "forecast-gate-verdict")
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
    thresholds = verdict.get("thresholds")
    if not isinstance(thresholds, dict):
        findings.append("thresholds is not an object")
        thresholds = {}
    for key, want in expected.items():
        stated = thresholds.get(key)
        if not _is_number(stated) or stated != want:
            findings.append(
                f"threshold {key} is {stated!r}, "
                f"frozen value is {want!r}")
    measured = verdict.get("measured")
    if not isinstance(measured, dict):
        findings.append("measured is not an object")
        measured = {}
    for key in ("oos_auc_up", "oos_auc_dn",
                "calibration_ece", "friction_hit_rate"):
        value = measured.get(key)
        if value is not None and not _is_unit(value):
            findings.append(
                f"measured.{key} is not a measured unit "
                f"value: {value!r}")
    if measured.get("stability") not in ("pass", "fail", None):
        findings.append(
            "measured.stability is not pass/fail/null: "
            f"{measured.get('stability')!r}")
    gates = {
        "out_of_sample": (
            _is_unit(measured.get("oos_auc_up"))
            and _is_unit(measured.get("oos_auc_dn"))
            and measured["oos_auc_up"] >= GATES.oos_min_auc
            and measured["oos_auc_dn"] >= GATES.oos_min_auc),
        "calibration": (
            _is_unit(measured.get("calibration_ece"))
            and measured["calibration_ece"]
            <= GATES.cal_max_ece),
        "friction": (
            _is_unit(measured.get("friction_hit_rate"))
            and measured["friction_hit_rate"] > 0.50),
        "stability": measured.get("stability") == "pass",
    }
    justified_live = all(gates.values())
    live = verdict.get("live_allowed")
    if type(live) is not bool:
        findings.append(
            f"live_allowed is not a boolean: {live!r}")
    status = verdict.get("status")
    if status not in _VERDICT_STATUSES:
        findings.append(
            f"status {status!r} is not in the closed "
            f"vocabulary {sorted(_VERDICT_STATUSES)}")
    if live is True and not justified_live:
        findings.append("live_allowed true but measured gates "
                        f"do not all pass: {gates}")
    if justified_live and live is not True:
        findings.append("all measured gates pass but verdict "
                        "does not state live")
    expected_status = "live" if justified_live else "blocked"
    if status in _VERDICT_STATUSES and \
            status != expected_status:
        findings.append(
            f"status {status!r} inconsistent with measured "
            f"gates; expected {expected_status!r}")
    if live is True and status != "live":
        findings.append("live_allowed true but status is not "
                        "live")
    if live is not True and status == "live":
        findings.append("status live but live_allowed is not "
                        "true")
    digest = _safe_hash(verdict, findings, "verdict")
    for hash_key in ("artifact_hash", "verdict_hash"):
        if hash_key in verdict and digest is not None and \
                verdict[hash_key] != digest:
            findings.append(
                f"{hash_key} does not match content")
    return {
        "status": "pass" if not findings else "fail",
        "findings": findings,
        "gates_from_measured": gates,
        "justified_live": justified_live,
        "verdict_hash": digest,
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
