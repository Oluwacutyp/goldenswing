"""Terminal health alert/escalation decision: decide, never send.

The health scorecard (PR #21) grades one instant.  This organ
answers the next question an owner actually acts on: given the
current grade *and the run of grades before it*, how loud
should this be -- record only, notify, escalate, or page --
and is it a duplicate or an acknowledged condition that
should not re-notify yet?  It emits a hash-bound *decision*
receipt.  There is no send path: no transport, no webhook, no
mail, ``sent`` / ``external_send`` are always False, and the
receipt names the transport as owed to the owner.  A decision
to page is a decision, not a page.

Trust, stated exactly:

- The **current** (last) health receipt is recomputation-
  verified against the bundles presented, the same way
  ``verify_terminal_health`` does: the grade, score, weakest
  components, and fingerprint that drive the decision come
  from the recomputation, never from the claim.  A tampered
  or re-hashed current receipt is inconsistent and pages:
  evidence forgery is the loudest condition there is.
- **Prior** health receipts are historical; the bundles and
  index as they stood at each prior ``scored_at`` are not
  presented, so priors are consumed as hash-bound declared
  history: schema, closed vocabularies, hash, chronology,
  duplicate-hash, and deleted/sent/live/promotion claims are
  checked, and an invalid prior is named inconsistent and
  excluded from every count.  History can only escalate --
  persistence and score-drop raise the level -- and can
  never lower the level below what the recomputed current
  grade alone demands.  A forged healthy prior therefore
  cannot silence a critical present; a forged degraded
  prior with a valid unkeyed hash can only make the decision
  louder, which is the fail-safe direction.
- A **prior alert** receipt and **acknowledgements** are
  likewise declared, hash/field-checked inputs.  They can
  suppress *re-notification* inside the renotify window or
  an unexpired ack, but they never change severity or
  escalation level, an ack never suppresses a page unless
  policy explicitly allows it, and a level increase breaks
  through both.  The owner transport that eventually sends
  must authenticate who acked; this organ records only an
  opaque actor digest and refuses raw actor strings.

Closed vocabularies: ``status`` complete/blocked/
inconsistent; ``severity`` none/info/warning/critical;
``escalation_level`` 0..3; ``action`` no_action/
record_recovery/notify_owner/escalate_owner/page_owner/
suppressed_duplicate/acknowledged_suppressed.  ``ok`` means
the evidence is complete, not that nothing is wrong: a
complete decision can still page.

Honesty bound, inherited: unkeyed hashes and self-declared
source mean a forged live-shaped chain can grade healthy
and decide no_action -- tested explicitly.  This proves
decision consistency over the evidence presented, never
capture authenticity, never that anyone was notified, and
never that a capture will happen next.  ``live_allowed`` /
``promotion_authorized`` are always False.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_health import (
    COMPONENT_NAMES, HEALTH_GRADES,
    SCHEMA as HEALTH_SCHEMA, STATUSES,
    score_terminal_health, verify_terminal_health)
from goldenswing.execution.terminal_snapshot_archive import (
    _scan_index)

SCHEMA = "goldenswing-terminal-health-alert/1"
VERIFY_SCHEMA = "goldenswing-terminal-health-alert-verify/1"
SEVERITIES = ("none", "info", "warning", "critical")
ACTIONS = (
    "no_action", "record_recovery", "notify_owner",
    "escalate_owner", "page_owner", "suppressed_duplicate",
    "acknowledged_suppressed")
_LEVEL_ACTION = {
    0: "no_action", 1: "notify_owner",
    2: "escalate_owner", 3: "page_owner"}
_LEVEL_SEVERITY = {
    0: "none", 1: "warning", 2: "critical", 3: "critical"}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_MAX_HISTORY = 1000
_POLICY_DEFAULTS = {
    "degraded_escalate_after": 3,
    "critical_escalate_after": 2,
    "unknown_escalate_after": 2,
    "score_drop_escalate_bps": 2500,
    "renotify_after_seconds": 3600,
    "max_current_receipt_age_seconds": 86400,
    "ack_max_seconds": 86400,
    "ack_can_suppress_page": False,
    "require_history": False,
}
_POLICY_RANGES = {
    "degraded_escalate_after": (2, 100),
    "critical_escalate_after": (2, 100),
    "unknown_escalate_after": (2, 100),
    "score_drop_escalate_bps": (1, 10000),
    "renotify_after_seconds": (0, 30 * 86400),
    "max_current_receipt_age_seconds": (60, 30 * 86400),
    "ack_max_seconds": (60, 7 * 86400),
}
_RECEIPT_KEYS = {
    "schema", "status", "ok", "decided_at", "policy",
    "current", "history", "severity", "escalation_level",
    "action", "notification", "recovery", "reasons",
    "findings", "inconsistent_findings", "blocked_findings",
    "warnings", "owed", "deleted", "sent", "external_send",
    "execution", "claim_scope", "capture_authenticity_proven", "honesty_bound", "live_allowed",
    "promotion_authorized", "alert_hash"}
_ACK_KEYS = {"fingerprint", "acked_at", "expires_at",
             "actor_digest"}
CLAIM_SCOPE = "consistency_only_not_capture_authenticity"
_HONESTY = ("Decision consistency over the evidence "
            "presented only: the current health receipt is "
            "recomputation-verified, prior receipts / prior "
            "alert / acknowledgements are hash-bound "
            "declared inputs that can only escalate or "
            "suppress re-notification, never lower severity. "
            "Unkeyed hashes and self-declared source cannot "
            "prove capture authenticity; a forged live-shaped "
            "chain can grade healthy and decide no_action. "
            "Nothing is sent by this organ; owner transport "
            "and ack authentication are owed. Live proof is "
            "the host run, demo first, bundles kept.")


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True,
                      separators=(",", ":"),
                      ensure_ascii=True, default=str, allow_nan=False)


def _hash(value) -> str:
    try:
        return hashlib.sha256(_canonical(value).encode()).hexdigest()
    except (ValueError, RecursionError, MemoryError, TypeError):
        return hashlib.sha256(b"unhashable_declared_input").hexdigest()


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(
            value.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:
        return None


def _iso(moment):
    return moment.astimezone(timezone.utc).isoformat() \
        if moment is not None else None


def normalize_alert_policy(policy=None) -> dict:
    """Strictly validate an alert policy; refuse, never guess."""
    if policy is None:
        policy = {}
    if not isinstance(policy, dict):
        raise ValueError("policy_must_be_object")
    unknown = [k for k in policy if k not in _POLICY_DEFAULTS]
    if unknown:
        raise ValueError("policy_unknown_keys")
    merged = dict(_POLICY_DEFAULTS)
    for name, value in policy.items():
        if name in _POLICY_RANGES:
            low, high = _POLICY_RANGES[name]
            if not isinstance(value, int) \
                    or isinstance(value, bool) \
                    or not low <= value <= high:
                raise ValueError(
                    f"policy_{name}_must_be_int_{low}_to_{high}")
        elif not isinstance(value, bool):
            raise ValueError(f"policy_{name}_must_be_bool")
        merged[name] = value
    return merged


def _claim_findings(label, obj, schema, hash_field):
    """Forgery-shaped claims inside a declared receipt itself."""
    inconsistent = []
    scan: list[str] = []
    _scan_index(obj, label, 0, [0], scan)
    inconsistent += [f"{label}_scan_finding"] * len(scan)
    if obj.get("schema") != schema:
        inconsistent.append(f"{label}_schema_mismatch")
    if obj.get("deleted") is not False:
        inconsistent.append(f"{label}_deleted_claimed")
    execution = obj.get("execution")
    if isinstance(execution, dict):
        if execution.get("deleted") is True or execution.get("executed") is True or execution.get("sent") is not False \
                or execution.get("external_send") is not False:
            inconsistent.append(f"{label}_send_claimed")
    if "sent" in obj and obj.get("sent") is not False:
        inconsistent.append(f"{label}_sent_claimed")
    if "external_send" in obj \
            and obj.get("external_send") is not False:
        inconsistent.append(f"{label}_external_send_claimed")
    if obj.get("live_allowed") is not False:
        inconsistent.append(f"{label}_live_allowed_claimed")
    if obj.get("promotion_authorized") is not False:
        inconsistent.append(f"{label}_promotion_claimed")
    body = {k: v for k, v in obj.items() if k != hash_field}
    try:
        claimed_hash_ok = isinstance(obj.get(hash_field), str) \
            and bool(_HEX64.match(obj[hash_field])) \
            and obj[hash_field] == _hash(body)
    except (RecursionError, ValueError, MemoryError):
        claimed_hash_ok = False
    if not claimed_hash_ok:
        inconsistent.append(f"{label}_hash_mismatch")
    return inconsistent


def _legacy_drift_shape(receipt):
    components = receipt.get("components") \
        if isinstance(receipt, dict) else None
    if not isinstance(components, list):
        return False
    for component in components:
        if isinstance(component, dict) and component.get(
                "name") == "identity_drift":
            basis = component.get("basis")
            checks = basis.get("checks") \
                if isinstance(basis, dict) else None
            return isinstance(checks, dict) and set(checks) == {
                "login_stable_all_environments",
                "server_stable_all_environments",
                "symbol_base_stable",
                "symbol_variant_unchanged"}
    return False


def _history_entry(receipt):
    entry = {
        "health_hash": receipt.get("health_hash")
        if isinstance(receipt.get("health_hash"), str) else None,
        "scored_at": receipt.get("scored_at")
        if isinstance(receipt.get("scored_at"), str) else None,
        "status": receipt.get("status")
        if receipt.get("status") in STATUSES else None,
        "health_grade": receipt.get("health_grade")
        if receipt.get("health_grade") in HEALTH_GRADES else None,
        "score_bps": receipt.get("score_bps")
        if isinstance(receipt.get("score_bps"), int)
        and not isinstance(receipt.get("score_bps"), bool)
        else None,
        "weakest_components": [
            c for c in receipt.get("weakest_components", [])
            if c in COMPONENT_NAMES]
        if isinstance(receipt.get("weakest_components"), list)
        else [],
    }
    if _legacy_drift_shape(receipt):
        entry["legacy_drift_shape"] = True
    return entry


def evaluate_health_alert(health_receipts, bundles, *,
                          index=None, retention_plan=None,
                          retention_audit=None,
                          before_bundles=None,
                          before_index=None, audit_index=None,
                          continuity_receipt=None,
                          archive_verdict=None,
                          prior_alert=None,
                          acknowledgements=None,
                          now=None, policy=None,
                          health_policy=None,
                          identity_key=None, identity_keys=None,
                          rebind_proofs=None, bundle_paths=None,
                          before_bundle_paths=None,
                       expected_index_hash=None,
                       index_anchor=None,
                       prev_index_anchor=None,
                       expected_before_index_hash=None,
                       before_index_anchor=None,
                       prev_before_index_anchor=None,
                       expected_audit_index_hash=None,
                       audit_index_anchor=None,
                       prev_audit_index_anchor=None,
                       expected_retention_index_hash=None,
                       retention_index_anchor=None,
                       prev_retention_index_anchor=None,
                       index_external_proof=None,
                       before_index_external_proof=None,
                       audit_index_external_proof=None,
                       retention_index_external_proof=None,
                       external_trust=None) -> dict:
    """Decide alert severity/escalation; send nothing, ever.

    ``health_receipts`` is oldest-to-latest; the last is the
    current receipt and is recomputation-verified against
    ``bundles`` plus the same chain inputs the health
    scorecard takes.  Garbage inputs never crash the
    decision: they page as inconsistent with the reason
    named.  An invalid policy raises ``ValueError``.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    policy = normalize_alert_policy(policy)
    inconsistent: list[str] = []
    blocked: list[str] = []
    warnings: list[str] = []
    owed: list[str] = []
    for _pred_name in ("current", "watch_receipt",
                       "alert_receipt", "decision",
                       "current_receipt", "current_claimed"):
        _pred = locals().get(_pred_name)
        if isinstance(_pred, dict) and isinstance(
                _pred.get("owed"), list):
            owed += [_item
                     for _item in _pred["owed"]
                     if isinstance(_item, str) and _item]
    reasons: list[str] = []

    if not isinstance(health_receipts, (list, tuple)) \
            or not health_receipts:
        inconsistent.append("health_receipts_missing")
        health_receipts = []
    if len(health_receipts) > _MAX_HISTORY:
        inconsistent.append("health_history_too_large")
        health_receipts = list(health_receipts)[-_MAX_HISTORY:]
    receipts = [r if isinstance(r, dict) else {}
                for r in health_receipts]
    for position, receipt in enumerate(receipts):
        if not isinstance(health_receipts[position], dict):
            inconsistent.append(
                f"history_{position}_not_object")

    # --- Prior history: hash-bound declared, checked, and
    # excluded from every count when invalid. ---
    valid_priors = []
    seen_hashes = set()
    previous_scored = None
    for position, receipt in enumerate(receipts[:-1]):
        label = f"history_{position}"
        findings = _claim_findings(
            label, receipt, HEALTH_SCHEMA, "health_hash")
        if receipt.get("status") not in STATUSES:
            findings.append(f"{label}_status_outside_closed_vocab")
        if receipt.get("health_grade") not in HEALTH_GRADES:
            findings.append(f"{label}_grade_outside_closed_vocab")
        score = receipt.get("score_bps")
        if score is not None and (
                not isinstance(score, int)
                or isinstance(score, bool)
                or not 0 <= score <= 10000):
            findings.append(f"{label}_score_bps_out_of_range")
        scored = _parse_time(receipt.get("scored_at"))
        if scored is None:
            findings.append(f"{label}_scored_at_invalid")
        else:
            if previous_scored is not None \
                    and scored <= previous_scored:
                findings.append(
                    f"{label}_scored_at_not_increasing")
            if (scored - now).total_seconds() > 60:
                findings.append(f"{label}_scored_in_future")
            previous_scored = scored
        health_hash = receipt.get("health_hash")
        if isinstance(health_hash, str):
            if health_hash in seen_hashes:
                findings.append(f"{label}_duplicate_health_hash")
            seen_hashes.add(health_hash)
        if findings:
            inconsistent += findings
        else:
            valid_priors.append(receipt)

    # --- Current receipt: recomputed, never trusted. ---
    current_claimed = receipts[-1] if receipts else {}
    current_scored = _parse_time(current_claimed.get("scored_at"))
    if receipts and previous_scored is not None \
            and current_scored is not None \
            and current_scored <= previous_scored:
        inconsistent.append(
            "current_scored_at_not_after_history")
    if isinstance(current_claimed.get("health_hash"), str) \
            and current_claimed["health_hash"] in seen_hashes:
        inconsistent.append("current_duplicate_health_hash")
    chain = dict(
        index=index, retention_plan=retention_plan,
        retention_audit=retention_audit,
        before_bundles=before_bundles,
        before_index=before_index, audit_index=audit_index,
        continuity_receipt=continuity_receipt,
        archive_verdict=archive_verdict,
        identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs, bundle_paths=bundle_paths,
        before_bundle_paths=before_bundle_paths,
        expected_index_hash=expected_index_hash,
        index_anchor=index_anchor,
        prev_index_anchor=prev_index_anchor,
        expected_before_index_hash=expected_before_index_hash,
        before_index_anchor=before_index_anchor,
        prev_before_index_anchor=prev_before_index_anchor,
        expected_audit_index_hash=expected_audit_index_hash,
        audit_index_anchor=audit_index_anchor,
        prev_audit_index_anchor=prev_audit_index_anchor,
        expected_retention_index_hash=
        expected_retention_index_hash,
        retention_index_anchor=retention_index_anchor,
        prev_retention_index_anchor=
        prev_retention_index_anchor,
        index_external_proof=index_external_proof,
        before_index_external_proof=
        before_index_external_proof,
        audit_index_external_proof=
        audit_index_external_proof,
        retention_index_external_proof=
        retention_index_external_proof,
        external_trust=external_trust)
    recomputed = None
    verify_status = None
    if receipts:
        verdict = verify_terminal_health(
            current_claimed, bundles, now=now,
            policy=health_policy, **chain)
        verify_status = verdict["status"]
        if current_scored is not None:
            try:
                recomputed = score_terminal_health(
                    bundles, now=current_scored,
                    policy=health_policy
                    if health_policy is not None
                    else current_claimed.get("policy"), **chain)
            except ValueError as exc:
                inconsistent.append(
                    f"current_health_policy_invalid:{exc}")
        if verify_status == "inconsistent":
            inconsistent.append("current_health_receipt_inconsistent")
            inconsistent += [
                f"current_verify:{f}"
                for f in verdict["inconsistent_findings"]]
            reasons.append("evidence_inconsistent_pages")
        elif verify_status == "blocked":
            blocked.append("current_health_receipt_blocked")
            blocked += [
                f"current_verify:{f}"
                for f in verdict["blocked_findings"]]
            _legacy_policy_receipt = any(
                "receipt_legacy_policy_" in f
                for f in verdict["blocked_findings"])
            _legacy_drift_receipt = any(
                "receipt_legacy_health_identity_drift_" in f
                for f in verdict["blocked_findings"])
            if _legacy_policy_receipt \
                    or _legacy_drift_receipt:
                # Legacy current receipt (pre-allow-key
                # policy and/or pre-build-scoring drift):
                # evidence recomputes, but the stored
                # receipt is blocked-class -- never a
                # quiet level 0, never ack/dedupe quiet.
                owed.append("health_receipt_remint_owed")
                if _legacy_policy_receipt:
                    reasons.append(
                        "legacy_policy_receipt_not_quiet")
                if _legacy_drift_receipt:
                    reasons.append(
                        "legacy_health_receipt_not_quiet")
    grade = recomputed["health_grade"] if recomputed else "unknown"
    current_status = recomputed["status"] if recomputed else None
    score_bps = recomputed["score_bps"] if recomputed else None
    weakest = recomputed["weakest_components"] \
        if recomputed else []
    receipt_age = None
    if current_scored is not None:
        receipt_age = int((now - current_scored).total_seconds())
        if receipt_age > policy["max_current_receipt_age_seconds"]:
            blocked.append("current_health_receipt_stale")
            owed.append("fresh_health_score")
            reasons.append("stale_current_receipt_escalates")
    _fingerprint_body = {
        "status": current_status, "health_grade": grade,
        "weakest_components": weakest,
        "findings": recomputed["findings"] if recomputed else [],
        "warnings": recomputed["warnings"] if recomputed else [],
    }
    if "health_receipt_remint_owed" in owed:
        # Legacy blocked current breaks ack/dedupe
        # matching against the unstripped receipt: the
        # fingerprint itself carries the legacy class.
        # (Keys absent otherwise: non-legacy fingerprints
        # are byte-identical to before.)
        if any("receipt_legacy_policy_" in f
               for f in blocked):
            _fingerprint_body["legacy_policy_receipt"] = True
        if any("receipt_legacy_health_identity_drift_" in f
               for f in blocked):
            _fingerprint_body["legacy_health_receipt"] = True
    fingerprint = _hash(_fingerprint_body)

    if policy["require_history"] and not valid_priors:
        blocked.append("prior_health_history_required_missing")
        owed.append("prior_health_history")

    # --- Persistence over valid priors + recomputed current.
    # History can only raise the level, never lower it. ---
    # Legacy-drift priors scored under the old 4-check rule:
    # crossing that boundary, grade/score/weakest are not
    # comparable -- break persistence, null the delta, and
    # never call it recovery.  Historical: no remint owed.
    _legacy_boundary = bool(valid_priors) and (
        _legacy_drift_shape(valid_priors[-1])
        != _legacy_drift_shape(current_claimed))
    if _legacy_boundary:
        reasons.append(
            "legacy_drift_rule_boundary_not_comparable")
    trailing = {g: 0 for g in HEALTH_GRADES}
    run = []
    for receipt in reversed(valid_priors):
        if _legacy_boundary and not run:
            break
        if receipt["health_grade"] != grade:
            break
        if _legacy_drift_shape(receipt) != \
                _legacy_drift_shape(current_claimed):
            break
        run.append(receipt)
    trailing[grade] = len(run) + (1 if receipts else 0)
    persistent_weakest = sorted(
        set(weakest).intersection(*[
            set(r.get("weakest_components", []))
            for r in run])) if run and weakest else []
    previous_score = valid_priors[-1].get("score_bps") \
        if valid_priors else None
    score_delta = score_bps - previous_score \
        if isinstance(score_bps, int) \
        and isinstance(previous_score, int) \
        and not _legacy_boundary else None

    if inconsistent:
        level = 3
    elif grade == "healthy" and current_status == "complete":
        level = 0
        reasons.append("current_healthy_complete")
    elif grade == "degraded":
        level = 1
        reasons.append("current_degraded_notifies")
        if trailing["degraded"] \
                >= policy["degraded_escalate_after"]:
            level = 2
            reasons.append("degraded_persistence_escalates")
    elif grade == "unknown":
        level = 2
        reasons.append("current_unknown_escalates")
        if trailing["unknown"] \
                >= policy["unknown_escalate_after"]:
            level = 3
            reasons.append("unknown_persistence_pages")
    else:  # critical, or blocked evidence graded critical
        level = 2
        reasons.append("current_critical_escalates")
        if trailing["critical"] \
                >= policy["critical_escalate_after"]:
            level = 3
            reasons.append("critical_persistence_pages")
    if "health_receipt_remint_owed" in owed and level < 1 \
            and not inconsistent:
        level = 1
    if score_delta is not None and grade != "healthy" \
            and -score_delta >= policy["score_drop_escalate_bps"] \
            and level < 3:
        level += 1
        reasons.append("score_drop_escalates")
    if "current_health_receipt_stale" in blocked \
            and level < 2:
        level = 2
    if blocked and grade == "healthy":
        # Authentic blocked evidence never decides no_action.
        level = max(level, 2)
        reasons.append("blocked_evidence_escalates")

    recovery = bool(
        level == 0 and valid_priors
        and not _legacy_boundary
        and valid_priors[-1]["health_grade"] != "healthy")
    if recovery:
        reasons.append("recovery_from_prior_non_healthy")
    severity = "info" if recovery else _LEVEL_SEVERITY[level]
    action = "record_recovery" if recovery \
        else _LEVEL_ACTION[level]

    # --- Duplicate suppression: prior alert, declared and
    # hash-checked; suppresses re-notification only, and a
    # level increase breaks through. ---
    suppressed = False
    suppression_reason = None
    next_renotify_at = None
    prior_summary = None
    if prior_alert is not None:
        if not isinstance(prior_alert, dict):
            inconsistent.append("prior_alert_not_object")
            prior_alert = {}
        findings = _claim_findings(
            "prior_alert", prior_alert, SCHEMA, "alert_hash")
        if prior_alert.get("severity") not in SEVERITIES:
            findings.append(
                "prior_alert_severity_outside_closed_vocab")
        if prior_alert.get("action") not in ACTIONS:
            findings.append(
                "prior_alert_action_outside_closed_vocab")
        prior_level = prior_alert.get("escalation_level")
        if not isinstance(prior_level, int) \
                or isinstance(prior_level, bool) \
                or not 0 <= prior_level <= 3:
            findings.append("prior_alert_level_out_of_range")
        prior_decided = _parse_time(
            prior_alert.get("decided_at"))
        if prior_decided is None:
            findings.append("prior_alert_decided_at_invalid")
        elif (prior_decided - now).total_seconds() > 60:
            findings.append("prior_alert_decided_in_future")
        prior_current = prior_alert.get("current") \
            if isinstance(prior_alert.get("current"), dict) \
            else {}
        prior_fingerprint = prior_current.get("fingerprint")
        if not isinstance(prior_fingerprint, str) \
                or not _HEX64.match(prior_fingerprint):
            findings.append("prior_alert_fingerprint_invalid")
        prior_summary = {
            "alert_hash": prior_alert.get("alert_hash")
            if isinstance(prior_alert.get("alert_hash"), str)
            else None,
            "decided_at": prior_alert.get("decided_at")
            if isinstance(prior_alert.get("decided_at"), str)
            else None,
            "escalation_level": prior_level
            if isinstance(prior_level, int)
            and not isinstance(prior_level, bool) else None,
            "fingerprint": prior_fingerprint
            if isinstance(prior_fingerprint, str) else None,
            "valid": not findings,
        }
        if findings:
            inconsistent += findings
            if level < 3:
                level = 3
                severity = _LEVEL_SEVERITY[level]
                action = _LEVEL_ACTION[level]
                recovery = False
            reasons.append("prior_alert_invalid_pages")
        elif level >= 1 and not recovery \
                and "health_receipt_remint_owed" not in owed \
                and prior_fingerprint == fingerprint \
                and level <= prior_level \
                and policy["renotify_after_seconds"] > 0:
            renotify_at = prior_decided + timedelta(
                seconds=policy["renotify_after_seconds"])
            if now < renotify_at:
                suppressed = True
                suppression_reason = "duplicate_within_renotify_window"
                next_renotify_at = _iso(renotify_at)
                action = "suppressed_duplicate"
                reasons.append(
                    "duplicate_fingerprint_suppressed")
            else:
                reasons.append("renotify_window_elapsed")

    # --- Acknowledgements: declared, digest-only actor,
    # bounded duration; suppress notification, never
    # severity/level, and never a page unless policy says. ---
    ack_summary = {"present": False, "active": False,
                   "expires_at": None, "actor_digest": None}
    if acknowledgements is not None:
        if not isinstance(acknowledgements, (list, tuple)):
            inconsistent.append("acknowledgements_not_list")
            acknowledgements = []
        for position, ack in enumerate(acknowledgements):
            label = f"ack_{position}"
            if not isinstance(ack, dict) \
                    or set(ack) != _ACK_KEYS:
                inconsistent.append(f"{label}_keys_mismatch")
                continue
            acked = _parse_time(ack.get("acked_at"))
            expires = _parse_time(ack.get("expires_at"))
            findings = []
            if not isinstance(ack.get("fingerprint"), str) \
                    or not _HEX64.match(ack["fingerprint"]):
                findings.append(f"{label}_fingerprint_invalid")
            if not isinstance(ack.get("actor_digest"), str) \
                    or not _HEX64.match(ack["actor_digest"]):
                findings.append(
                    f"{label}_actor_must_be_digest")
            if acked is None or expires is None:
                findings.append(f"{label}_time_invalid")
            else:
                if expires <= acked:
                    findings.append(
                        f"{label}_expires_not_after_acked")
                if (expires - acked).total_seconds() \
                        > policy["ack_max_seconds"]:
                    findings.append(f"{label}_duration_exceeds_max")
                if (acked - now).total_seconds() > 60:
                    findings.append(f"{label}_acked_in_future")
            if findings:
                inconsistent += findings
                continue
            if ack["fingerprint"] != fingerprint:
                continue
            ack_summary["present"] = True
            if now >= expires:
                warnings.append("acknowledgement_expired")
                continue
            if acked <= now < expires:
                ack_summary.update({
                    "active": True,
                    "expires_at": _iso(expires),
                    "actor_digest": ack["actor_digest"],
                })
        if ack_summary["active"] and level >= 1 \
                and not suppressed:
            if "health_receipt_remint_owed" in owed:
                # Legacy current never ack-suppresses,
                # even against its own fingerprint.
                if any("receipt_legacy_health_identity_"
                       "drift_" in f for f in blocked):
                    warnings.append(
                        "acknowledgement_cannot_suppress_"
                        "legacy_health_receipt")
                    reasons.append(
                        "legacy_health_breaks_through_ack")
                if any("receipt_legacy_policy_" in f
                       for f in blocked):
                    warnings.append(
                        "acknowledgement_cannot_suppress_"
                        "legacy_policy_receipt")
                    reasons.append(
                        "legacy_policy_breaks_through_ack")
            elif level == 3 \
                    and not policy["ack_can_suppress_page"]:
                warnings.append(
                    "acknowledgement_cannot_suppress_page")
                reasons.append("page_breaks_through_ack")
            else:
                suppressed = True
                suppression_reason = "acknowledged"
                next_renotify_at = ack_summary["expires_at"]
                action = "acknowledged_suppressed"
                reasons.append("acknowledged_suppressed")
        if any(f.startswith("ack_") for f in inconsistent) \
                and level < 3:
            level = 3
            severity = _LEVEL_SEVERITY[level]
            action = _LEVEL_ACTION[level]
            suppressed = False
            suppression_reason = None
            next_renotify_at = None
            recovery = False
            reasons.append("invalid_acknowledgement_pages")

    if level >= 1 and not suppressed:
        owed.append("owner_transport_to_send_decision")
    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
    if locals().get("action") in ("suppressed_duplicate", "acknowledged_suppressed", "suppressed_cooldown") or locals().get("state") in ("suppressed_cooldown", "suppressed_duplicate"):
        owed.append("suppression_authentication")
    warnings += ["owed_outstanding"] if owed else []
    warnings = sorted(set(warnings))
    if inconsistent:
        status = "inconsistent"
    elif blocked:
        status = "blocked"
    else:
        status = "complete"
    receipt = {
        "schema": SCHEMA,
        "status": status,
        "ok": status == "complete",
        "decided_at": _iso(now),
        "policy": policy,
        "current": {
            "health_hash": current_claimed.get("health_hash")
            if isinstance(
                current_claimed.get("health_hash"), str) else None,
            "recomputed_health_hash":
                recomputed["health_hash"] if recomputed else None,
            "scored_at": current_claimed.get("scored_at")
            if isinstance(
                current_claimed.get("scored_at"), str) else None,
            "receipt_age_seconds": receipt_age,
            "verify_status": verify_status,
            "status": current_status,
            "health_grade": grade,
            "score_bps": score_bps,
            "weakest_components": weakest,
            "fingerprint": fingerprint,
            **({"index_anchors": {
                role: {
                    # anchored only where the recomputed
                    # verdict verified an external proof
                    # against operator-pinned trust; the
                    # proven keys ride along only then,
                    # so legacy summaries keep the exact
                    # 4/7-key shapes and a summary claiming
                    # anchored without them is incoherent
                    # downstream by construction.
                    "anchored": bool(
                        (verdict or {}).get("anchored") is True
                        and (verdict or {}).get("declared_match")),
                    "declared_match": bool(
                        (verdict or {}).get("declared_match")),
                    "scope": (verdict or {}).get("scope")
                    if (verdict or {}).get("scope") in (
                        "exact", "prefix", "none") else "none",
                    "chain_status":
                    (verdict or {}).get("chain_status")
                    if (verdict or {}).get("chain_status") in (
                        "genesis", "verified", "unbound",
                        "none") else "none",
                    # Binding summary rides along only
                    # when the verdict carries it, so a
                    # plan/audit swap at constant scope is
                    # visible downstream; legacy summaries
                    # keep the exact 4-key shape.
                    **({
                        "binding_status":
                        verdict.get("binding_status")
                        if verdict.get("binding_status") in (
                            "declared_bound",
                            "declared_bound_unjudged",
                            "unbound", "none") else "unbound",
                        "declared_bound_plan_hash":
                        verdict.get("declared_bound_plan_hash")
                        if isinstance(verdict.get(
                            "declared_bound_plan_hash"), str)
                        and _HEX64.match(verdict[
                            "declared_bound_plan_hash"])
                        else None,
                        "declared_bound_audit_hash":
                        verdict.get("declared_bound_audit_hash")
                        if isinstance(verdict.get(
                            "declared_bound_audit_hash"), str)
                        and _HEX64.match(verdict[
                            "declared_bound_audit_hash"])
                        else None}
                       if isinstance(verdict, dict)
                       and "binding_status" in verdict
                       else {}),
                    **({
                        "externality":
                        verdict.get("externality")
                        if verdict.get("externality") in (
                            "none", "declared_not_proven",
                            "proven_rfc3161",
                            "proven_transparency")
                        else "none",
                        "proven_at":
                        verdict.get("proven_at")
                        if isinstance(
                            verdict.get("proven_at"), str)
                        else None,
                        "anchor_hash":
                        verdict.get("anchor_hash")
                        if isinstance(
                            verdict.get("anchor_hash"), str)
                        and _HEX64.match(
                            verdict["anchor_hash"])
                        else None,
                        "trust_pin":
                        (verdict.get("external_proof")
                         or {}).get("trust_pin")
                        if isinstance(
                            (verdict.get("external_proof")
                             or {}).get("trust_pin"), str)
                        and _HEX64.match(
                            (verdict.get("external_proof")
                             or {})["trust_pin"])
                        else None}
                       if isinstance(verdict, dict)
                       and "external_proof" in verdict
                       else {})}
                for role, verdict in
                recomputed["archive"]["index_anchors"].items()}}
               if recomputed and isinstance(
                   recomputed.get("archive"), dict)
               and isinstance(
                   recomputed["archive"].get("index_anchors"),
                   dict) else {}),
        },
        "history": {
            "supplied_count": len(receipts),
            "valid_prior_count": len(valid_priors),
            "trust": "hash_bound_declared_not_recomputed",
            "trailing_consecutive": trailing,
            "persistent_weakest_components":
                persistent_weakest,
            "previous_score_bps": previous_score,
            "score_delta_bps": score_delta,
            "entries": [_history_entry(r)
                        for r in valid_priors],
        },
        "severity": severity,
        "escalation_level": level,
        "action": action,
        "notification": {
            "decision_only": True,
            "suppressed": suppressed,
            "suppression_reason": suppression_reason,
            "next_renotify_at": next_renotify_at,
            "prior_alert": prior_summary,
            "acknowledgement": ack_summary,
        },
        "recovery": recovery,
        "reasons": sorted(set(reasons)),
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "warnings": warnings,
        "owed": sorted(set(owed)),
        "deleted": False,
        "sent": False,
        "external_send": False,
        "execution": {
            "deleted": False,
            "executed": False,
            "sent": False,
            "external_send": False,
            "refusal":
                "terminal_health_alert_decides_never_sends",
        },
        "claim_scope": CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["alert_hash"] = _hash(receipt)
    return receipt


def verify_health_alert(receipt, health_receipts, bundles, *,
                        index=None, retention_plan=None,
                        retention_audit=None,
                        before_bundles=None, before_index=None,
                        audit_index=None,
                        continuity_receipt=None,
                        archive_verdict=None,
                        prior_alert=None,
                        acknowledgements=None,
                        now=None, policy=None,
                        health_policy=None,
                        identity_key=None, identity_keys=None,
                          rebind_proofs=None, bundle_paths=None,
                          before_bundle_paths=None,
                       expected_index_hash=None,
                       index_anchor=None,
                       prev_index_anchor=None,
                       expected_before_index_hash=None,
                       before_index_anchor=None,
                       prev_before_index_anchor=None,
                       expected_audit_index_hash=None,
                       audit_index_anchor=None,
                       prev_audit_index_anchor=None,
                       expected_retention_index_hash=None,
                       retention_index_anchor=None,
                       prev_retention_index_anchor=None,
                       index_external_proof=None,
                       before_index_external_proof=None,
                       audit_index_external_proof=None,
                       retention_index_external_proof=None,
                       external_trust=None) -> dict:
    """Recompute an alert decision; compare exact, never soften.

    Recomputation happens at the receipt's own ``decided_at``
    (a caller ``now`` only bounds future-dating).  A forged
    downgrade of severity, level, or action, a forged
    suppression, and deleted/sent/live/promotion claims are
    inconsistent by name.  An authentic blocked, inconsistent,
    or paging decision verifies as exactly that.
    """
    inconsistent: list[str] = []
    if not isinstance(receipt, dict):
        inconsistent.append("receipt_not_object")
        receipt = {}
    scan: list[str] = []
    _scan_index(receipt, "receipt", 0, [0], scan)
    inconsistent += [f.replace("index", "receipt", 1)
                     for f in scan]
    if set(receipt) != _RECEIPT_KEYS:
        inconsistent.append("receipt_keys_mismatch")
    if receipt.get("schema") != SCHEMA:
        inconsistent.append("receipt_schema_mismatch")
    if receipt.get("status") not in STATUSES:
        inconsistent.append("receipt_status_outside_closed_vocab")
    if receipt.get("severity") not in SEVERITIES:
        inconsistent.append(
            "receipt_severity_outside_closed_vocab")
    if receipt.get("action") not in ACTIONS:
        inconsistent.append("receipt_action_outside_closed_vocab")
    level = receipt.get("escalation_level")
    if not isinstance(level, int) or isinstance(level, bool) \
            or not 0 <= level <= 3:
        inconsistent.append("receipt_level_out_of_range")
    if receipt.get("deleted") is not False:
        inconsistent.append("receipt_deleted_claimed")
    if receipt.get("sent") is not False \
            or receipt.get("external_send") is not False:
        inconsistent.append("receipt_send_claimed")
    execution = receipt.get("execution")
    if not isinstance(execution, dict) \
            or execution.get("deleted") is not False \
            or execution.get("executed") is not False \
            or execution.get("sent") is not False \
            or execution.get("external_send") is not False:
        inconsistent.append("receipt_execution_claimed")
    if receipt.get("claim_scope") != CLAIM_SCOPE:
        inconsistent.append("receipt_claim_scope_mismatch")
    if receipt.get("capture_authenticity_proven") is not False:
        inconsistent.append(
            "receipt_capture_authenticity_claimed")
    if receipt.get("live_allowed") is not False:
        inconsistent.append("receipt_live_allowed_claimed")
    if receipt.get("promotion_authorized") is not False:
        inconsistent.append("receipt_promotion_claimed")
    body = {k: v for k, v in receipt.items()
            if k != "alert_hash"}
    if not isinstance(receipt.get("alert_hash"), str) \
            or not _HEX64.match(receipt["alert_hash"]) \
            or receipt["alert_hash"] != _hash(body):
        inconsistent.append("alert_hash_mismatch")

    decided_at = _parse_time(receipt.get("decided_at"))
    recomputed = None
    if decided_at is None:
        inconsistent.append("receipt_decided_at_invalid")
    else:
        if now is not None:
            if now.tzinfo is None:
                raise ValueError("now must be timezone-aware")
            if (decided_at - now).total_seconds() > 60:
                inconsistent.append("receipt_decided_in_future")
        try:
            recomputed = evaluate_health_alert(
                health_receipts, bundles, index=index,
                retention_plan=retention_plan,
                retention_audit=retention_audit,
                before_bundles=before_bundles,
                before_index=before_index,
                audit_index=audit_index,
                continuity_receipt=continuity_receipt,
                archive_verdict=archive_verdict,
                prior_alert=prior_alert,
                acknowledgements=acknowledgements,
                now=decided_at,
                policy=policy if policy is not None
                else receipt.get("policy"),
                health_policy=health_policy,
                identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs, bundle_paths=bundle_paths,
                before_bundle_paths=before_bundle_paths,
        expected_index_hash=expected_index_hash,
        index_anchor=index_anchor,
        prev_index_anchor=prev_index_anchor,
        expected_before_index_hash=expected_before_index_hash,
        before_index_anchor=before_index_anchor,
        prev_before_index_anchor=prev_before_index_anchor,
        expected_audit_index_hash=expected_audit_index_hash,
        audit_index_anchor=audit_index_anchor,
        prev_audit_index_anchor=prev_audit_index_anchor,
        expected_retention_index_hash=
        expected_retention_index_hash,
        retention_index_anchor=retention_index_anchor,
        prev_retention_index_anchor=
        prev_retention_index_anchor,
        index_external_proof=index_external_proof,
        before_index_external_proof=
        before_index_external_proof,
        audit_index_external_proof=
        audit_index_external_proof,
        retention_index_external_proof=
        retention_index_external_proof,
        external_trust=external_trust)
        except (ValueError, OverflowError, RecursionError, MemoryError) as exc:
            inconsistent.append(f"receipt_policy_invalid")
    blocked: list[str] = []
    if recomputed is not None:
        for key in sorted(_RECEIPT_KEYS - {"alert_hash"}):
            if receipt.get(key) != recomputed[key]:
                inconsistent.append(f"receipt_{key}_mismatch")
        if isinstance(level, int) \
                and not isinstance(level, bool) \
                and level < recomputed["escalation_level"]:
            inconsistent.append(
                "escalation_level_downgraded_below_"
                f"{recomputed['escalation_level']}")
        claimed_notification = receipt.get("notification") \
            if isinstance(receipt.get("notification"), dict) \
            else {}
        if claimed_notification.get("suppressed") is True \
                and recomputed["notification"]["suppressed"] \
                is not True:
            inconsistent.append("suppression_forged")
        if receipt.get("action") in (
                "no_action", "record_recovery",
                "suppressed_duplicate",
                "acknowledged_suppressed") \
                and recomputed["action"] in (
                    "notify_owner", "escalate_owner",
                    "page_owner"):
            inconsistent.append(
                "alert_action_softened_below_"
                f"{recomputed['action']}")
        if not inconsistent \
                and recomputed["status"] != "complete":
            blocked.append(
                f"receipt_authentic_but_{recomputed['status']}")
            blocked += recomputed["blocked_findings"]
            inconsistent += recomputed["inconsistent_findings"]
    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
    if inconsistent:
        status = "inconsistent"
    elif blocked:
        status = "blocked"
    else:
        status = "complete"
    verdict = {
        "schema": VERIFY_SCHEMA,
        "status": status,
        "ok": status == "complete",
        "alert_hash": receipt.get("alert_hash")
        if isinstance(receipt.get("alert_hash"), str) else None,
        "recomputed_alert_hash":
            recomputed["alert_hash"] if recomputed else None,
        "receipt_status": recomputed["status"]
        if recomputed else None,
        "severity": recomputed["severity"]
        if recomputed else None,
        "escalation_level": recomputed["escalation_level"]
        if recomputed else None,
        "action": recomputed["action"] if recomputed else None,
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "deleted": False,
        "sent": False,
        "external_send": False,
        "claim_scope": CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    verdict["verdict_hash"] = _hash(verdict)
    return verdict
