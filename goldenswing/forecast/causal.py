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
  remeasure artifact (exact producer key sets at every
  level, status/live/blocks/causal/variant arithmetic,
  causal-audit shape with rows/diff/regime/method stated,
  source/frame/column provenance, null honesty at zero
  blocks, first-passing variant selection) and, when
  frames are supplied, exact recomputation comparison.
  Tampering with any load-bearing field -- or adding an
  unjudged claim beside it, ``promotion_authorized``
  included -- is a named finding, never silently absorbed
  and never a crash on unhashable tampering.
- ``verify_gate_verdict``: the committed gate-verdict
  artifact must state exactly its producer keys, the
  frozen p5-gates-v1 thresholds and a status its own
  measured values justify: live only when every gate is
  measured and passing; any failure or null (unmeasured)
  gate means blocked.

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
from .mtf import (
    MTF_TFS,
    _atr,
    build_mtf_frame,
    close_stamped_frames,
)
from .structure import STRUCTURE_FEATURES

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
# Exact producer shapes. An extra key is a claim the
# verifier never judged -- ``promotion_authorized: true``
# riding beside a passing artifact was ignored, not named.
# Every object below must carry exactly its producer keys
# (plus the optional self-hash), nothing more, nothing less.
_REMEASURE_KEYS = {
    "artifact", "gate_set_version", "fresh_start",
    "block_bars", "horizon", "threshold", "variant_order",
    "selection_rule", "sources", "provenance", "frames_used",
    "frames_missing_from_full_stack", "feature_rows",
    "feature_columns", "feature_span", "blocks_evaluated",
    "fresh_rows_graded", "variants", "live_variant",
    "live_allowed", "status", "causal_audit",
    "evidence_level", "limits", "friction_spread_source"}
_VERDICT_KEYS = {
    "artifact", "gate_set_version", "status", "live_allowed",
    "ruler", "thresholds", "measured", "reproducibility",
    "source"}
_VARIANT_KEYS = {
    "n_scored", "abstained", "auc_up", "auc_dn", "ece_up",
    "ece_dn", "fired", "hit_rate", "live_allowed",
    "blockers"}
_SOURCE_KEYS = {"timeframe", "path", "sha256", "rows",
                "start", "end"}
_MEASURED_KEYS = {"oos_auc_up", "oos_auc_dn",
                  "calibration_ece", "friction_hit_rate",
                  "stability", "note"}
# The remeasure producer's single-cut audit, its
# reason-shaped fail/inconclusive form, and this module's
# matrix form are the only causal_audit shapes there are.
_CAUSAL_SINGLE_KEYS = {
    "status", "cut", "rows_compared", "max_abs_diff",
    "regime_labels_unchanged", "method"}
_CAUSAL_REASON_KEYS = {"status", "rows_compared",
                       "max_abs_diff", "cut", "reason"}
_CAUSAL_MATRIX_KEYS = {"status", "feature_rows",
                       "cells_total", "cells_failed", "cells",
                       "method"}
_CAUSAL_MATRIX_INCONCLUSIVE_KEYS = {"status", "cells",
                                    "reason", "feature_rows"}
_CELL_KEYS = {"cut", "cut_fraction", "mutation", "status",
              "rows_compared", "max_abs_diff",
              "regime_labels_unchanged", "problem"}
# Producer method strings, verbatim: an invented method is
# not the audit that was run. The single-cut string mirrors
# remeasure.causal_audit; the matrix string is this
# module's own, shared with causal_audit_matrix below.
_SINGLE_CUT_METHOD = (
    "scale every bar opening after the cut by 1.05; past "
    "feature rows and regime labels must be identical")
_MATRIX_METHOD = (
    "at each cut, mutate every bar opening after it "
    "(scale/constant/reverse/truncate); past feature rows "
    "and regime labels must be identical")
# Per-timeframe feature suffixes, mirroring mtf._tf_features
# order, so feature_columns is derivable from frames_used.
_TF_FEATURE_SUFFIXES = (
    "ret1", "ret5", "ret20", "atr_n", "atr_pct", "trend",
    "pos", "range_pos", "body")
_EVIDENCE_ZERO_BLOCKS = (
    "repo-data causal audit + fresh block count; not a "
    "gate measurement until complete fresh blocks exist")
_EVIDENCE_BLOCKS = (
    "prequential fresh-window gate measurement on the "
    "frames named above")
_LIMITS = [
    "Unmeasured gate values are null, never invented.",
    "Zero complete fresh blocks measures nothing; the "
    "forecast stays blocked.",
    "Frames missing from the full MTF stack are named; a "
    "partial-stack verdict is not the live-stack "
    "measurement.",
    "Absent spread stays unknown and refuses at the "
    "friction gate; it is never read as zero friction.",
    "Absent, empty or unverified provenance is "
    "fixture_or_unverified and forces live_allowed "
    "false; only verified provenance may pass.",
    "A live statement expires with its cap and tape: "
    "an aged cap or stale last bar forces live_allowed "
    "false; historical numbers stay reproducible.",
]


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
        "method": _MATRIX_METHOD,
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

def _exact_keys(obj, required, label, findings,
                optional=()):
    """Name every extra/missing key. Extra keys are claims
    nobody judged (``promotion_authorized`` beside a pass);
    missing keys are evidence nobody stated. Keys are
    compared by membership in the allowed set only after
    the type check, so a non-string key is a finding,
    never a crash."""
    allowed = set(required) | set(optional)
    for key in obj:
        if type(key) is not str or key not in allowed:
            findings.append(
                f"{label} carries unexpected key {key!r}")
    for key in sorted(required):
        if key not in obj:
            findings.append(f"{label} is missing key {key!r}")


def _sources_agree(fresh, stated) -> bool:
    """Bound source fields match exactly; optional `bytes`
    must match when both sides state it."""
    if not isinstance(fresh, list) \
            or not isinstance(stated, list) \
            or len(fresh) != len(stated):
        return False
    for a, b in zip(fresh, stated):
        if not isinstance(a, dict) \
                or not isinstance(b, dict):
            return False
        for key in _SOURCE_KEYS:
            if a.get(key) != b.get(key):
                return False
        if "bytes" in a and "bytes" in b \
                and a["bytes"] != b["bytes"]:
            return False
        if set(a) - _SOURCE_KEYS - {"bytes"} \
                or set(b) - _SOURCE_KEYS - {"bytes"}:
            return False
    return True


def _nonempty_str(value) -> bool:
    return type(value) is str and bool(value.strip())


def _expected_columns(frames_used):
    columns = []
    for tf in MTF_TFS:
        if tf in frames_used:
            prefix = tf.lower()
            columns.extend(
                f"{prefix}_{suffix}"
                for suffix in _TF_FEATURE_SUFFIXES)
    columns.extend(STRUCTURE_FEATURES)
    columns.append("x_trend_agree")
    return columns


def _causal_pass_fields(rows, diff, regime) -> bool:
    return _is_count(rows) and rows > 0 \
        and _is_number(diff) and float(diff) == 0.0 \
        and regime is True


def _verify_causal_audit(causal, feature_rows, findings):
    """Validate the causal_audit shape and its own
    arithmetic; return its status (or None when unstated).

    ``{"status": "pass"}`` alone once verified: no cut, no
    rows, no diff, no regime claim -- a pass with no audit
    behind it. A pass must state rows>0 compared at
    exactly zero diff with regime labels unchanged, under
    the producer method at a stated cut; a matrix must
    recount its own cells. Fail/inconclusive shapes must
    be shapes the producers actually emit, and must not
    contradict their own fields."""
    if not isinstance(causal, dict):
        findings.append("causal_audit is not an object")
        return None
    status = causal.get("status")
    if type(status) is not str or status not in (
            "pass", "fail", "inconclusive"):
        findings.append(
            f"causal_audit.status {status!r} is not "
            "pass/fail/inconclusive")
        status = None
    keys = set(causal)
    if keys == _CAUSAL_SINGLE_KEYS:
        rows = causal.get("rows_compared")
        diff = causal.get("max_abs_diff")
        regime = causal.get("regime_labels_unchanged")
        if not _is_count(rows):
            findings.append(
                "causal_audit.rows_compared is not a "
                f"non-negative count: {rows!r}")
        elif _is_count(feature_rows) \
                and rows > feature_rows:
            findings.append(
                "causal_audit.rows_compared exceeds "
                "feature_rows")
        if diff is not None and not (
                _is_number(diff) and float(diff) >= 0.0):
            findings.append(
                "causal_audit.max_abs_diff is not a "
                f"non-negative measured number: {diff!r}")
        if type(regime) is not bool:
            findings.append(
                "causal_audit.regime_labels_unchanged is "
                f"not a boolean: {regime!r}")
        if not _nonempty_str(causal.get("cut")):
            findings.append(
                "causal_audit.cut is not a stated cut: "
                f"{causal.get('cut')!r}")
        if causal.get("method") != _SINGLE_CUT_METHOD:
            findings.append(
                "causal_audit.method is not the producer "
                "single-cut method")
        passed = _causal_pass_fields(rows, diff, regime)
        if status == "pass" and not passed:
            findings.append(
                "causal_audit claims pass without rows>0, "
                "max_abs_diff exactly 0.0 and unchanged "
                "regime labels")
        if status == "fail" and passed:
            findings.append(
                "causal_audit claims fail but its fields "
                "state a pass")
        if status == "inconclusive":
            findings.append(
                "causal_audit inconclusive does not carry "
                "the producer reason shape")
    elif keys == _CAUSAL_REASON_KEYS:
        rows = causal.get("rows_compared")
        if not _is_count(rows):
            findings.append(
                "causal_audit.rows_compared is not a "
                f"non-negative count: {rows!r}")
        if causal.get("max_abs_diff") is not None:
            findings.append(
                "causal_audit reason shape states a "
                "max_abs_diff")
        if not _nonempty_str(causal.get("reason")):
            findings.append(
                "causal_audit.reason is not stated")
        if status == "pass":
            findings.append(
                "causal_audit claims pass in the producer "
                "fail/inconclusive reason shape")
        if status == "inconclusive" and (
                rows != 0 or causal.get("cut") is not None):
            findings.append(
                "causal_audit inconclusive must state zero "
                "rows compared and no cut")
        if status == "fail" and not _nonempty_str(
                causal.get("cut")):
            findings.append(
                "causal_audit fail states no cut")
    elif keys == _CAUSAL_MATRIX_KEYS:
        cells = causal.get("cells")
        if causal.get("method") != _MATRIX_METHOD:
            findings.append(
                "causal_audit.method is not the producer "
                "matrix method")
        matrix_rows = causal.get("feature_rows")
        if not _is_count(matrix_rows) or matrix_rows < 100:
            findings.append(
                "causal_audit.feature_rows is not the "
                f"audited row count: {matrix_rows!r}")
        elif _is_count(feature_rows) \
                and matrix_rows != feature_rows:
            findings.append(
                "causal_audit.feature_rows does not match "
                "the artifact feature_rows it audits")
        if not isinstance(cells, list) or not cells:
            findings.append(
                "causal_audit.cells is not a non-empty list")
            cells = []
        seen = set()
        failed = 0
        for cell in cells:
            if not isinstance(cell, dict):
                findings.append(
                    f"causal cell is not an object: {cell!r}")
                failed += 1
                continue
            _exact_keys(cell, _CELL_KEYS, "causal cell",
                        findings)
            cell_status = cell.get("status")
            if type(cell_status) is not str or \
                    cell_status not in ("pass", "fail"):
                findings.append(
                    "causal cell status is not pass/fail: "
                    f"{cell_status!r}")
            mutation = cell.get("mutation")
            if type(mutation) is not str or \
                    mutation not in MUTATIONS:
                findings.append(
                    "causal cell mutation is not a producer "
                    f"mutation: {mutation!r}")
            frac = cell.get("cut_fraction")
            if not _is_number(frac) or \
                    not 0.0 < float(frac) < 1.0:
                findings.append(
                    "causal cell cut_fraction is outside "
                    f"(0,1): {frac!r}")
            if not _nonempty_str(cell.get("cut")):
                findings.append(
                    "causal cell states no cut")
            problem = cell.get("problem")
            if problem is not None and \
                    not _nonempty_str(problem):
                findings.append(
                    "causal cell problem is not stated "
                    f"text: {problem!r}")
            passed = problem is None and _causal_pass_fields(
                cell.get("rows_compared"),
                cell.get("max_abs_diff"),
                cell.get("regime_labels_unchanged"))
            if cell_status == "pass" and not passed:
                findings.append(
                    "causal cell claims pass without rows>0, "
                    "max_abs_diff exactly 0.0, unchanged "
                    "regime labels and no problem")
            if cell_status == "fail" and passed:
                findings.append(
                    "causal cell claims fail but its fields "
                    "state a pass")
            if cell_status != "pass":
                failed += 1
            pair = (frac if _is_number(frac) else None,
                    mutation if type(mutation) is str
                    else None)
            if pair in seen:
                findings.append(
                    "causal matrix repeats a cut/mutation "
                    f"cell: {pair!r}")
            seen.add(pair)
        if not _is_count(causal.get("cells_total")) or \
                causal.get("cells_total") != len(cells):
            findings.append(
                "causal_audit.cells_total does not recount "
                "its cells")
        if not _is_count(causal.get("cells_failed")) or \
                causal.get("cells_failed") != failed:
            findings.append(
                "causal_audit.cells_failed does not recount "
                "its failing cells")
        if status == "pass" and failed:
            findings.append(
                "causal_audit claims pass with failing "
                "cells")
        if status == "fail" and cells and not failed:
            findings.append(
                "causal_audit claims fail but every cell "
                "passes")
        if status == "inconclusive":
            findings.append(
                "causal_audit inconclusive does not carry "
                "the producer reason shape")
    elif keys == _CAUSAL_MATRIX_INCONCLUSIVE_KEYS:
        if status != "inconclusive":
            findings.append(
                "causal_audit matrix reason shape is not "
                "inconclusive")
        if causal.get("cells") != []:
            findings.append(
                "causal_audit inconclusive states cells")
        if not _nonempty_str(causal.get("reason")):
            findings.append(
                "causal_audit.reason is not stated")
        matrix_rows = causal.get("feature_rows")
        if not _is_count(matrix_rows) or matrix_rows >= 100:
            findings.append(
                "causal_audit inconclusive feature_rows is "
                f"not below the audit floor: {matrix_rows!r}")
    else:
        _exact_keys(
            causal, _CAUSAL_SINGLE_KEYS, "causal_audit",
            findings,
            optional=(_CAUSAL_REASON_KEYS
                      | _CAUSAL_MATRIX_KEYS
                      | _CAUSAL_MATRIX_INCONCLUSIVE_KEYS)
            - _CAUSAL_SINGLE_KEYS)
        findings.append(
            "causal_audit is not a producer shape "
            "(single-cut, reason, or matrix)")
    return status


def _variant_gate_state(name, entry, findings, graded=None,
                        demoted=False):
    """Validate one variant entry; return True only when its
    own measured values clear every frozen gate with no
    blockers and a live claim. A live claim whose entry
    fails its own gates is a named finding, never a pass
    because some other field says live."""
    if not isinstance(entry, dict):
        findings.append(f"variant {name} is not an object")
        return False
    before = len(findings)
    _exact_keys(entry, _VARIANT_KEYS, f"variant {name}",
                findings)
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
    # Count arithmetic the producer guarantees: every graded
    # row is scored or abstained, fired is a subset of
    # scored, and a stated gate value needs rows behind it.
    # Invented 0.99/0.0 values on n_scored=0, fired=0 once
    # certified a live variant that scored nothing.
    n_scored = entry.get("n_scored")
    abstained = entry.get("abstained")
    fired = entry.get("fired")
    if _is_count(n_scored) and _is_count(abstained) \
            and _is_count(graded) \
            and n_scored + abstained != graded:
        findings.append(
            f"{name}.n_scored + abstained does not recount "
            "fresh_rows_graded")
    if _is_count(fired) and _is_count(n_scored) \
            and fired > n_scored:
        findings.append(
            f"{name}.fired exceeds n_scored")
    if n_scored == 0:
        for key in _GATE_VALUE_KEYS:
            if entry.get(key) is not None:
                findings.append(
                    f"{name}.{key} measured with no rows "
                    "scored")
    if fired == 0 and entry.get("hit_rate") is not None:
        findings.append(
            f"{name}.hit_rate measured with no signals "
            "fired")
    blockers = entry.get("blockers")
    # Type-check before set membership: an unhashable
    # blocker is a named finding, never a TypeError.
    if not isinstance(blockers, list) or \
            any(type(b) is not str
                or b not in _BLOCKER_VOCAB
                for b in blockers) or \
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
    if entry.get("live_allowed") is True and not (
            _is_count(n_scored) and n_scored > 0
            and _is_count(fired) and fired > 0):
        findings.append(
            f"{name} claims live without scored rows and "
            "fired signals behind its gate values")
    if values_pass and not blockers and not demoted and \
            entry.get("live_allowed") is not True:
        findings.append(
            f"{name} clears every gate with no blockers but "
            "does not claim live")
    return bool(values_pass and not blockers
                and entry.get("live_allowed") is True
                and len(findings) == before)


def verify_remeasure_artifact(artifact: dict, frames=None,
                              sources=None,
                              provenance=None) -> dict:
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
    _exact_keys(artifact, _REMEASURE_KEYS, "artifact",
                findings, optional=("artifact_hash",))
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
    graded = artifact.get("fresh_rows_graded")
    if not _is_count(graded):
        findings.append(
            "fresh_rows_graded is not a non-negative count: "
            f"{graded!r}")
        graded = None
    feature_rows = artifact.get("feature_rows")
    if not _is_count(feature_rows):
        findings.append(
            "feature_rows is not a non-negative count: "
            f"{feature_rows!r}")
        feature_rows = None
    # Block arithmetic: a complete block grades exactly
    # BLOCK_BARS rows, graded rows are feature rows, and
    # blocks over zero feature rows measured nothing --
    # feature_rows=0 beside blocks>0 once verified live.
    if blocks:
        if graded is not None \
                and graded != blocks * BLOCK_BARS:
            findings.append(
                "fresh_rows_graded does not recount "
                "blocks_evaluated x block_bars")
        if feature_rows is not None and feature_rows == 0:
            findings.append(
                "blocks evaluated over zero feature_rows")
        if feature_rows is not None and graded is not None \
                and feature_rows < graded:
            findings.append(
                "feature_rows is fewer than the fresh rows "
                "stated graded")
    if artifact.get("limits") != _LIMITS:
        findings.append(
            "limits are not the producer limits")
    prov = artifact.get("provenance")
    from .fresh_pipeline import (
        _cap_age_ok, _cap_timestamp_valid,
        _live_tape_fresh, _provenance_verified_state,
        _tape_lag_ok)
    prov_verified = _provenance_verified_state(prov)
    # Friction pricing basis must name itself and match
    # provenance kind: bound-point source beside fixture
    # provenance (or fixture-default beside verified) is
    # a pricing claim the artifact never earned. Live
    # additionally requires the bound source below.
    from .fresh_pipeline import (
        SPREAD_SOURCE_BOUND, _spread_source_consistent)
    if not _spread_source_consistent(
            artifact.get("friction_spread_source"), prov):
        findings.append(
            "friction_spread_source is missing or "
            "inconsistent with provenance kind")
    # Unverified label: exact closed shape, but the cap /
    # evaluated record names whatever tape was graded
    # (5 hashes/rows for a full stack, empty for partial).
    def _unverified_shape(value) -> bool:
        if type(value) is not dict or set(value) != {
                "verified", "kind", "label", "source_count",
                "sources_sha256", "frame_sources_sha256",
                "cap_timestamp",
                "evaluated_frame_sources_sha256",
                "evaluated_rows",
                "evaluated_last_bar_close",
                "evaluated_first_bar_open",
                "key_id", "manifest_hash",
                "verification_hash", "bundle_hash",
                "captured_at", "demo_scope",
                "demo_bundle_hash", "demo_captured_at",
                "demo_key_id", "demo_gap_seconds",
                "demo_max_gap_seconds",
                "demo_identity_change_declared",
                "account_environment",
                "symbol_name", "symbol_digits",
                "symbol_point", "terminal_build",
                "identity_binding_version",
                "demo_identity_binding_version",
                "capture_authenticity_proven", "claim_scope",
                "attestation_hmac"}:
            return False
        eval_hashes = value["evaluated_frame_sources_sha256"]
        eval_rows = value["evaluated_rows"]
        eval_closes = value["evaluated_last_bar_close"]
        eval_opens = value["evaluated_first_bar_open"]
        return value["verified"] is False \
            and value["kind"] == "fixture_or_unverified" \
            and value["label"] == "fixture_or_unverified" \
            and value["source_count"] == 0 \
            and value["sources_sha256"] == [] \
            and value["frame_sources_sha256"] == [] \
            and _cap_timestamp_valid(value["cap_timestamp"]) \
            and type(eval_hashes) is list \
            and len(eval_hashes) in (0, 5) \
            and len(set(eval_hashes)) == len(eval_hashes) \
            and all(type(h) is str and len(h) == 64 and all(
                c in "0123456789abcdef" for c in h)
                for h in eval_hashes) \
            and type(eval_rows) is list \
            and len(eval_rows) == len(eval_hashes) \
            and all(type(r) is int and r > 0
                    for r in eval_rows) \
            and type(eval_closes) is list \
            and len(eval_closes) == len(eval_hashes) \
            and all(type(c) is str
                    and _cap_timestamp_valid(c)
                    and c is not None for c in eval_closes) \
            and type(eval_opens) is list \
            and len(eval_opens) == len(eval_hashes) \
            and all(type(o) is str
                    and _cap_timestamp_valid(o)
                    and o is not None for o in eval_opens) \
            and value["key_id"] is None \
            and value["manifest_hash"] is None \
            and value["verification_hash"] is None \
            and value["bundle_hash"] is None \
            and value["captured_at"] is None \
            and value["demo_scope"] is None \
            and value["demo_bundle_hash"] is None \
            and value["demo_captured_at"] is None \
            and value["demo_key_id"] is None \
            and value["demo_gap_seconds"] is None \
            and value["demo_max_gap_seconds"] is None \
            and value["demo_identity_change_declared"] == [] \
            and value["account_environment"] is None \
            and value["symbol_name"] is None \
            and value["symbol_digits"] is None \
            and value["symbol_point"] is None \
            and value["terminal_build"] is None \
            and value["identity_binding_version"] is None \
            and value["demo_identity_binding_version"] \
            is None \
            and value["capture_authenticity_proven"] is False \
            and value["claim_scope"] == \
            "consistency_only_not_capture_authenticity" \
            and value["attestation_hmac"] is None
    if not prov_verified and not _unverified_shape(prov):
        findings.append(
            "provenance is not the producer provenance label")
    if prov_verified:
        # Shape alone never verified a forged label here:
        # the attestation (covering cap/evaluated record)
        # must verify under the identity key.
        from .provenance import verify_payload_attestation
        if not verify_payload_attestation(artifact):
            findings.append(
                "provenance attestation does not verify")
    if prov_verified:
        stated = sorted(
            src.get("sha256") for src in artifact.get("sources")
            or [] if isinstance(src, dict)
            and src.get("timeframe") in
            ("M5", "M15", "H1", "H4", "D1"))
        if stated != sorted(prov["sources_sha256"]):
            findings.append(
                "provenance sources hashes do not match the "
                "stated MTF sources")
    if prov_verified:
        # Capture window agreement: stated source start/end
        # are second statements of the label's first opens /
        # last closes (cap truncates the tail, so source end
        # may run past the evaluated close, never before it;
        # the head is never truncated). A source window
        # dressed beside a verified label is a finding, not
        # decoration -- start/end were nonempty-checked only.
        _opens = prov.get("evaluated_first_bar_open")
        _closes = prov.get("evaluated_last_bar_close")
        _tf_min = {"M5": 5, "M15": 15, "H1": 60,
                   "H4": 240, "D1": 1440}
        if type(_opens) is list and len(_opens) == 5 \
                and type(_closes) is list \
                and len(_closes) == 5:
            for _i, _tf in enumerate(
                    ("M5", "M15", "H1", "H4", "D1")):
                for _src in artifact.get("sources") or []:
                    if not isinstance(_src, dict) \
                            or _src.get("timeframe") != _tf:
                        continue
                    try:
                        import pandas as _pd3
                        _start = _pd3.Timestamp(
                            _src.get("start"))
                        _end = _pd3.Timestamp(
                            _src.get("end"))
                        if _start.tzinfo is None:
                            _start = _start.tz_localize("UTC")
                        if _end.tzinfo is None:
                            _end = _end.tz_localize("UTC")
                        _open = _pd3.Timestamp(_opens[_i])
                        _close = _pd3.Timestamp(_closes[_i])
                        if _start.tz_convert("UTC") != _open \
                                or _end.tz_convert("UTC") \
                                + _pd3.Timedelta(
                                    minutes=_tf_min[_tf]) \
                                < _close:
                            findings.append(
                                "source capture window "
                                f"disagrees with provenance "
                                f"label for {_tf}")
                    except Exception:  # noqa: BLE001
                        findings.append(
                            "source capture window is not "
                            f"a timestamp for {_tf}")
    # Cap/evaluated bounds, mirroring fresh_gate_live:
    # signed nonsense (cap before blocks close, evaluated
    # rows below graded+horizon) is not live-consistent,
    # and an unverified evaluated record must fit inside
    # the stated sources / feature span it claims.
    if type(prov) is dict:
        _eval_rows = prov.get("evaluated_rows")
        _cap_raw = prov.get("cap_timestamp")
        if artifact.get("live_allowed") is True \
                and _cap_raw is None:
            findings.append(
                "live claim without a cap timestamp")
        if artifact.get("live_allowed") is True \
                and _cap_raw is not None \
                and not _cap_age_ok(_cap_raw):
            findings.append(
                "live claim on an aged cap timestamp")
        if artifact.get("live_allowed") is True and not \
                _tape_lag_ok(_cap_raw, prov.get(
                    "evaluated_last_bar_close")):
            findings.append(
                "live claim over a stale tape "
                "(last bar lag)")
        if artifact.get("live_allowed") is True and \
                _cap_age_ok(_cap_raw) and _tape_lag_ok(
                    _cap_raw, prov.get(
                        "evaluated_last_bar_close")) and not \
                _live_tape_fresh(_cap_raw, prov.get(
                    "evaluated_last_bar_close")):
            findings.append(
                "live claim over an aged tape "
                "(cap+lag composition)")
        if blocks and type(_eval_rows) is list \
                and len(_eval_rows) == 5:
            if _eval_rows[2] < blocks * BLOCK_BARS + HORIZON:
                findings.append(
                    "evaluated H1 rows do not cover graded "
                    "rows plus horizon")
            if _cap_raw is not None:
                try:
                    import pandas as _pd
                    _cap = _pd.Timestamp(_cap_raw)
                    if _cap < FRESH_START + _pd.Timedelta(
                            hours=blocks * BLOCK_BARS
                            + HORIZON):
                        findings.append(
                            "cap timestamp precedes graded "
                            "block label close")
                except Exception:  # noqa: BLE001
                    findings.append(
                        "cap timestamp is not a timestamp")
        if type(_eval_rows) is list and len(_eval_rows) == 5:
            _src_rows = {
                s.get("timeframe"): s.get("rows")
                for s in artifact.get("sources") or []
                if isinstance(s, dict)}
            for _tf, _rows in zip(
                    ("M5", "M15", "H1", "H4", "D1"),
                    _eval_rows):
                if _tf in _src_rows and type(
                        _src_rows[_tf]) is int and \
                        _rows > _src_rows[_tf]:
                    findings.append(
                        "evaluated rows exceed stated "
                        f"{_tf} source rows")
            if set(_src_rows) != {
                    "M5", "M15", "H1", "H4", "D1"} and \
                    not prov_verified:
                findings.append(
                    "evaluated record stated over a "
                    "partial-stack source set")
    if blocks is not None:
        want_evidence = (
            "" if prov_verified else "fixture_or_unverified: ") \
            + (_EVIDENCE_ZERO_BLOCKS
               if blocks == 0 else _EVIDENCE_BLOCKS)
        if artifact.get("evidence_level") != want_evidence:
            findings.append(
                "evidence_level is not the producer "
                "statement for this block count")
    span = artifact.get("feature_span")
    if feature_rows == 0:
        if span != [None, None]:
            findings.append(
                "feature_span stated over zero feature_rows")
    elif feature_rows:
        if not isinstance(span, list) or len(span) != 2 \
                or not all(_nonempty_str(s) for s in span):
            findings.append(
                "feature_span is not a stated start/end "
                f"pair: {span!r}")
    # Frames used/missing partition the full MTF stack in
    # stack order, H1 always present (the feature frame is
    # one row per H1 bar); sources state exactly those
    # timeframes, non-empty, each with rows behind it.
    # sources=[] beside a live claim once verified.
    if artifact.get("live_allowed") is True and \
            type(prov) is dict and isinstance(span, list) \
            and len(span) == 2:
        try:
            import pandas as _pd2
            _span_end = _pd2.Timestamp(span[1])
            _h1_close = _pd2.Timestamp(
                prov["evaluated_last_bar_close"][2])
            if _span_end.tzinfo is None:
                _span_end = _span_end.tz_localize("UTC")
            if abs((_h1_close - _span_end.tz_convert("UTC"))
                   .total_seconds()) > 48 * 3600:
                findings.append(
                    "feature_span end disagrees with "
                    "evaluated H1 last bar close")
        except Exception:  # noqa: BLE001
            findings.append(
                "feature_span end is not a timestamp")
    if prov_verified and isinstance(span, list) \
            and len(span) == 2 and feature_rows:
        _opens = prov.get("evaluated_first_bar_open") \
            if type(prov) is dict else None
        if type(_opens) is list and len(_opens) == 5:
            try:
                import pandas as _pd4
                _span_start = _pd4.Timestamp(span[0])
                if _span_start.tzinfo is None:
                    _span_start = _span_start.tz_localize(
                        "UTC")
                if _span_start.tz_convert("UTC") \
                        < _pd4.Timestamp(_opens[2]):
                    findings.append(
                        "feature_span start precedes "
                        "evaluated H1 first bar open")
            except Exception:  # noqa: BLE001
                findings.append(
                    "feature_span start is not a timestamp")
    frames_used = artifact.get("frames_used")
    frames_missing = artifact.get(
        "frames_missing_from_full_stack")
    used_ok = isinstance(frames_used, list) \
        and all(type(tf) is str for tf in frames_used) \
        and frames_used == [tf for tf in MTF_TFS
                            if tf in frames_used] \
        and "H1" in frames_used
    if not used_ok:
        findings.append(
            "frames_used is not an H1-bearing slice of the "
            f"MTF stack in stack order: {frames_used!r}")
        frames_used = []
    if frames_missing != [tf for tf in MTF_TFS
                           if tf not in frames_used]:
        findings.append(
            "frames_missing_from_full_stack does not "
            "complement frames_used")
    columns = artifact.get("feature_columns")
    if columns != _expected_columns(frames_used):
        findings.append(
            "feature_columns are not the producer columns "
            "for frames_used")
    sources_stated = artifact.get("sources")
    if not isinstance(sources_stated, list) \
            or not sources_stated:
        findings.append("sources is not a non-empty list")
    else:
        stated_tfs = []
        for entry in sources_stated:
            if not isinstance(entry, dict):
                findings.append(
                    f"source entry is malformed: {entry!r}")
                continue
            _exact_keys(entry, _SOURCE_KEYS, "source entry",
                        findings, optional=("bytes",))
            digest = entry.get("sha256")
            if type(entry.get("timeframe")) is not str \
                    or entry.get("timeframe") not in MTF_TFS \
                    or not _nonempty_str(entry.get("path")) \
                    or not _is_count(entry.get("rows")) \
                    or entry.get("rows") == 0 \
                    or not _nonempty_str(entry.get("start")) \
                    or not _nonempty_str(entry.get("end")) \
                    or ("bytes" in entry and not (
                        _is_count(entry.get("bytes"))
                        and entry.get("bytes") > 0)) \
                    or type(digest) is not str \
                    or len(digest) != 64 \
                    or any(c not in "0123456789abcdef"
                           for c in digest):
                findings.append(
                    f"source entry is malformed: {entry!r}")
            else:
                stated_tfs.append(entry["timeframe"])
                if entry["timeframe"] == "H1" \
                        and feature_rows is not None \
                        and entry["rows"] < feature_rows:
                    findings.append(
                        "H1 source rows are fewer than "
                        "feature_rows")
        if sorted(stated_tfs) != sorted(frames_used):
            findings.append(
                "sources do not state exactly the "
                "frames_used timeframes")
    live = artifact.get("live_allowed")
    if type(live) is not bool:
        findings.append(
            f"live_allowed is not a boolean: {live!r}")
    status = artifact.get("status")
    # Type-check before set membership: an unhashable
    # status is a named finding, never a TypeError.
    if type(status) is not str \
            or status not in _REMEASURE_STATUSES:
        findings.append(
            f"status {status!r} is not in the closed "
            f"vocabulary {sorted(_REMEASURE_STATUSES)}")
        status = None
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
    _demoted = type(prov) is dict and not _live_tape_fresh(
        prov.get("cap_timestamp"),
        prov.get("evaluated_last_bar_close"))
    if _demoted:
        for _n, _e in variants.items():
            if isinstance(_e, dict) and \
                    _e.get("live_allowed") is True:
                findings.append(
                    f"{_n} claims live in an aged/stale "
                    "artifact")
    passing = [name for name in order
               if _variant_gate_state(
                   name, variants.get(name), findings,
                   graded, demoted=_demoted)]
    causal_status = _verify_causal_audit(
        artifact.get("causal_audit"), feature_rows,
        findings)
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
        if live is True and not prov_verified:
            findings.append(
                "live claim without verified provenance; "
                "fixture_or_unverified forces blocked")
        if live is True and artifact.get(
                "friction_spread_source") != SPREAD_SOURCE_BOUND:
            findings.append(
                "live claim without bound-point friction "
                "spread source")
        if status in _REMEASURE_STATUSES and \
                status != expected_status:
            findings.append(
                f"status {status!r} inconsistent with "
                f"blocks/live/causal state; expected "
                f"{expected_status!r}")
        if passing and causal_status == "pass" \
                and prov_verified and live is not True \
                and not _demoted:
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
        _cap = prov.get("cap_timestamp") \
            if type(prov) is dict else None
        fresh = remeasure(frames, sources, now=_cap,
                          provenance=provenance) \
            if provenance is not None else \
            remeasure(frames, sources, now=_cap)
        recomputed = _safe_hash(fresh, findings,
                                "recomputed artifact")
        # Exact means every key: fresh_start, threshold,
        # sources (hashes included), feature_columns and
        # fresh_rows_graded are load-bearing provenance, not
        # decoration outside the comparison.
        for key in sorted(set(fresh) | set(artifact),
                          key=repr):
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
            elif key == "sources" and _sources_agree(
                    fresh[key], artifact[key]):
                # `bytes` is optional provenance (added by
                # the #6 source manifest after the committed
                # artifact): bound fields must match exactly,
                # bytes must match when both sides state it.
                continue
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
    _exact_keys(verdict, _VERDICT_KEYS, "verdict", findings,
                optional=("artifact_hash", "verdict_hash"))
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
    for key in ("ruler", "reproducibility", "source"):
        if not _nonempty_str(verdict.get(key)):
            findings.append(
                f"{key} is not a stated provenance string: "
                f"{verdict.get(key)!r}")
    thresholds = verdict.get("thresholds")
    if not isinstance(thresholds, dict):
        findings.append("thresholds is not an object")
        thresholds = {}
    else:
        _exact_keys(thresholds, set(expected), "thresholds",
                    findings)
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
    else:
        _exact_keys(measured, _MEASURED_KEYS, "measured",
                    findings)
    for key in ("oos_auc_up", "oos_auc_dn",
                "calibration_ece", "friction_hit_rate"):
        value = measured.get(key)
        if value is not None and not _is_unit(value):
            findings.append(
                f"measured.{key} is not a measured unit "
                f"value: {value!r}")
    stability = measured.get("stability")
    if stability is not None and (
            type(stability) is not str
            or stability not in ("pass", "fail")):
        findings.append(
            "measured.stability is not pass/fail/null: "
            f"{stability!r}")
    if not _nonempty_str(measured.get("note")):
        findings.append(
            "measured.note is not a stated provenance "
            f"string: {measured.get('note')!r}")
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
    # Type-check before set membership: an unhashable
    # status is a named finding, never a TypeError.
    if type(status) is not str \
            or status not in _VERDICT_STATUSES:
        findings.append(
            f"status {status!r} is not in the closed "
            f"vocabulary {sorted(_VERDICT_STATUSES)}")
        status = None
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
