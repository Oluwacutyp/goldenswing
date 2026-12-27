"""Terminal health alert delivery audit-watch / escalation audit.

The delivery organ (PR #23) audits one alert decision's
declared delivery/ack evidence and emits a hash-bound audit
receipt; it never sends.  This organ watches *successive*
delivery audit receipts: given the current receipt and the
previous receipt, what changed, and does the change itself
owe escalation?  It is read-only over receipts.  There is no
send, notify, page, ack, delete, rotate, or rewrite path
here at all -- an escalation is a named recommendation in a
hash-bound watch receipt, never an action.  ``sent`` /
``external_send`` / ``deleted`` are always False, as are
``live_allowed`` / ``promotion_authorized``.

Trust, stated exactly:

- Both receipts are **hash-verified, never trusted**: exact
  keys, schema, closed vocabularies, internal count/finding
  consistency, deleted/sent/delivery-proven/condition-fixed/
  live/promotion claims, and the ``delivery_audit_hash``
  recomputation are checked for the current *and* the
  previous receipt.  A tampered previous receipt is
  inconsistent by name and no diff is computed against it:
  a forged baseline cannot manufacture a recovery.
- Hash-verified is not recomputation-verified and not
  authenticity: this organ does not re-derive the delivery
  audit from the health chain (that is
  ``verify_health_alert_delivery``), and unkeyed hashes mean
  a forged live-shaped delivery receipt can watch clean --
  tested explicitly.  The watch proves change consistency
  over the receipts presented, nothing more.
- **Fixture is not live, still.**  A current receipt in
  ``fixture_only`` state (or carrying the fixture-is-not-live
  finding) raises ``fixture_as_live`` however it compares to
  the previous receipt; fixture records never count as
  delivery in any metric here.
- **Ack is not fixed, still.**  ``condition_fixed`` is
  always False; an appearing ack is named as not recovery
  and owes a fresh health score, and a disappearing ack on
  a still-required alert is an ``ack_rate_drop`` event, not
  a resolution.
- Dead letters are the valid owner-transport failed/bounced
  count (``failed_count``); growth at or past the sealed
  threshold is an event even if a later attempt delivered.

Closed event vocabulary: ``baseline`` (no comparable
previous receipt), ``no_change`` (no watch threshold
crossed and no finding change), ``new_finding``,
``finding_resolved``, ``dead_letter_growth``,
``ack_rate_drop``, ``fixture_as_live``, ``recovered``
(previous not complete, current complete), ``rung_down``
(status, delivery state, or escalation level worsened, or
the current receipt is stale past the sealed bound).
Thresholds are sealed: the normalized policy is bound into
the watch receipt hash, and ``verify`` recomputes under the
receipt's own policy unless the caller pins one, in which
case any difference is a mismatch -- thresholds cannot be
quietly loosened after the fact.  A fingerprint change
resets to ``baseline`` (a new condition is not a diff of
the old one) unless policy forbids it, when it is
inconsistent.  ``ok`` means no escalation is owed by the
change and the current audit is complete, not that the
terminal is healthy.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_health import STATUSES
from goldenswing.execution.terminal_health_alert import (
    ACTIONS, SEVERITIES)
from goldenswing.execution.terminal_health_alert_delivery import (
    ANCHOR_FINDING_CLASSES, DELIVERY_STATES,
    REMINT_FINDING_CLASSES, ROTATION_FINDING_CLASSES,
    SCHEMA as DELIVERY_SCHEMA, normalize_delivery_policy,
    rotation_finding_class)
from goldenswing.execution.terminal_snapshot_archive import (
    _scan_index, anchor_summary_coherent)

SCHEMA = "goldenswing-terminal-health-alert-delivery-watch/1"
VERIFY_SCHEMA = (
    "goldenswing-terminal-health-alert-delivery-watch-verify/1")
EVENTS = (
    "baseline", "no_change", "new_finding",
    "finding_resolved", "dead_letter_growth",
    "ack_rate_drop", "fixture_as_live", "recovered",
    "rung_down")
RECOMMENDED_ACTIONS = (
    "none", "monitor", "escalate_owner", "page_owner")
_ESCALATING_EVENTS = (
    "new_finding", "dead_letter_growth", "ack_rate_drop",
    "fixture_as_live", "rung_down")
_STATUS_RANK = {"complete": 0, "blocked": 1,
                "inconsistent": 2}
_STATE_RANK = {
    "not_required": 0, "suppressed_not_sent": 0,
    "delivered_declared": 0, "accepted_unconfirmed": 1,
    "fixture_only": 2, "undelivered": 2, "failed": 2,
    "inconsistent": 3}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_FINDING = re.compile(r"^[a-z0-9_:\[\].-]{1,160}$")
_POLICY_DEFAULTS = {
    "dead_letter_growth_threshold": 1,
    "dead_letter_page_threshold": 3,
    "ack_rate_drop_threshold_bps": 5000,
    "max_current_age_seconds": 86400,
    "require_previous": False,
    "allow_fingerprint_change_baseline": True,
}
_POLICY_RANGES = {
    "dead_letter_growth_threshold": (1, 1000),
    "dead_letter_page_threshold": (1, 1000),
    "ack_rate_drop_threshold_bps": (1, 10000),
    "max_current_age_seconds": (60, 7 * 86400),
}
_DELIVERY_RECEIPT_KEYS = {
    "schema", "status", "ok", "audited_at", "policy",
    "identity_key_present", "identity_key_id",
    "alert", "delivery", "acknowledgement", "reasons",
    "findings", "inconsistent_findings", "blocked_findings",
    "warnings", "owed", "deleted", "sent", "external_send",
    "execution", "claim_scope", "capture_authenticity_proven", "honesty_bound", "live_allowed",
    "promotion_authorized", "delivery_audit_hash"}
_RECEIPT_KEYS = {
    "schema", "status", "ok", "watched_at", "policy",
    "identity_key_present", "identity_key_id", "current", "previous",
    "comparable", "events", "primary_event", "metrics",
    "escalation", "reasons", "findings",
    "inconsistent_findings", "blocked_findings", "warnings",
    "owed", "deleted", "sent", "external_send", "execution",
    "claim_scope", "capture_authenticity_proven", "honesty_bound", "live_allowed", "promotion_authorized",
    "watch_hash"}
CLAIM_SCOPE = "consistency_only_not_capture_authenticity"
_HONESTY = ("Change consistency over the delivery audit "
            "receipts presented only: current and previous "
            "receipts are hash-verified (exact keys, closed "
            "vocabularies, internal consistency, hash "
            "recomputation), never recomputation-verified "
            "against the health chain and never proven "
            "authentic; a forged live-shaped receipt can "
            "watch clean. Fixture delivery is not live "
            "delivery; acknowledgement is not recovery and "
            "condition_fixed is always False; a resolved "
            "finding is not a fixed condition. Nothing is "
            "sent, paged, acknowledged, or deleted by this "
            "organ; escalation is a named recommendation "
            "owed to the owner transport. Live proof is "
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


def _is_digest(value) -> bool:
    return isinstance(value, str) and bool(_HEX64.match(value))

_KEY_ID = re.compile(r"^gsik1-[0-9a-f]{16}\Z")


def _identity_key_id(identity_key):
    """Generation label for a >=32-byte key, else None.

    Same gsik1 scheme as terminal evidence; the key value
    itself is never bound, only its generation.
    """
    if not isinstance(identity_key, str):
        return None
    raw = identity_key.encode("utf-8")
    if len(raw) < 32:
        return None
    digest = hashlib.sha256(
        b"gs-identity-key-id-v1:" + raw).hexdigest()
    return f"gsik1-{digest[:16]}"


def _key_id_shape_ok(value):
    return value is None or (isinstance(value, str)
                             and bool(_KEY_ID.match(value)))

def _upstream_key_blocked(upstream, identity_key):
    """Blocked names when upstream generation != own key.

    Upstream keyed + own missing/short owes the key;
    both keyed and differing is a generation mismatch.
    Keyless upstream is named by caller as warning/owed,
    never silently upgraded.
    """
    if isinstance(upstream, dict) \
            and "identity_key_id" not in upstream \
            and "identity_key_present" in upstream:
        # Legacy upstream receipt: named blocked, never
        # silently upgraded to the current generation.
        return ["receipt_legacy_identity_key_id_unbound"]
    upstream_id = upstream.get("identity_key_id") \
        if isinstance(upstream, dict) else None
    if not _key_id_shape_ok(upstream_id) \
            or upstream_id is None:
        return []
    own_id = _identity_key_id(identity_key)
    if own_id is None:
        return ["receipt_identity_key_owed"]
    if own_id != upstream_id:
        return ["receipt_identity_key_generation_mismatch"]
    return []



def _is_count(value) -> bool:
    return isinstance(value, int) \
        and not isinstance(value, bool) and 0 <= value <= 100000


def normalize_watch_policy(policy=None) -> dict:
    """Strictly validate watch thresholds; refuse, never guess.

    The normalized policy is sealed into the watch receipt,
    so these bounds are the whole space a later verify can
    recompute under.
    """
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
    if merged["dead_letter_page_threshold"] < \
            merged["dead_letter_growth_threshold"]:
        raise ValueError(
            "policy_dead_letter_page_threshold_below_growth")
    return merged


def _safe_findings(value):
    """Closed-shape finding strings only; never echo raw text."""
    if not isinstance(value, list):
        return None
    if any(not isinstance(item, str)
           or not _SAFE_FINDING.match(item) for item in value):
        return None
    return list(value)


_KNOWN_FINDINGS = {
    "alert_receipt_not_object", "alert_decision_inconsistent",
    "delivery_records_not_list", "delivery_records_too_many",
    "acknowledgements_not_list", "acknowledgements_too_many",
    "delivery_sent_when_not_required",
    "acknowledgement_without_delivery",
    "delivery_accepted_unconfirmed", "delivery_failed",
    "fixture_delivery_is_not_live_delivery",
    "required_delivery_missing", "acknowledgement_overdue"}
_RECORD_FINDING_SUFFIXES = {
    "not_object", "keys_mismatch", "schema_mismatch",
    "alert_hash_mismatch", "fingerprint_mismatch",
    "action_mismatch", "level_mismatch",
    "channel_outside_closed_vocab",
    "transport_source_outside_closed_vocab",
    "fixture_channel_source_disagree",
    "outcome_outside_closed_vocab", "sender_must_be_digest",
    "provider_message_must_be_digest",
    "sender_return_valid_not_bool", "attempted_at_invalid",
    "attempted_before_decision", "attempted_in_future",
    "deleted_claimed", "delivery_proven_claimed",
    "live_allowed_claimed", "promotion_claimed",
    "hash_mismatch", "duplicate_record_hash",
    "duplicate_provider_message_digest", "too_deep",
    "too_large", "fingerprint_invalid", "actor_must_be_digest",
    "time_invalid", "expires_not_after_acked",
    "duration_exceeds_max", "acked_in_future",
    "before_decision"}
_LABELLED_FINDING = re.compile(
    r"^(?:delivery|ack)_\d{1,4}_([a-z_]+)$")


_ROTATION_CLASSES = {klass for _, klass
                     in ROTATION_FINDING_CLASSES} \
    - ANCHOR_FINDING_CLASSES


def _sanitize_finding(item):
    """Map a delivery finding to closed vocabulary, or None.

    Nested alert-verify findings and structural scan
    findings (which can carry raw key names) collapse to a
    named class; anything outside the delivery organ's
    finding vocabulary is refused, so a forged receipt
    cannot echo arbitrary text through the watch receipt.
    """
    if not isinstance(item, str) or len(item) > 500:
        return None
    if item in _KNOWN_FINDINGS:
        return item
    _rotation = rotation_finding_class(item)
    if _rotation:
        return _rotation
    if item.startswith("alert_verify:"):
        return "alert_verify_finding"
    if item.startswith("alert_policy_invalid:"):
        return "alert_policy_invalid"
    if item.startswith(("nonfinite_value:", "secret_shaped_key:",
                        "raw_identity_in_", "non_string_key:")):
        return "scan_finding"
    match = _LABELLED_FINDING.match(item)
    if match and match.group(1) in _RECORD_FINDING_SUFFIXES:
        return item
    return None


def _sanitized_findings(value):
    if not isinstance(value, list):
        return None
    sanitized = [_sanitize_finding(item) for item in value]
    if any(item is None for item in sanitized):
        return None
    return sanitized

def _collapse_scan(scan, label):
    """Structural scan findings as classes; no raw key echo."""
    collapsed = []
    for finding in scan:
        prefix = finding.split(":", 1)[0]
        if prefix.startswith("raw_identity_in_"):
            prefix = "raw_identity_in_receipt"
        elif prefix.endswith("_too_deep"):
            prefix = "too_deep"
        elif prefix.endswith("_too_large"):
            prefix = "too_large"
        if prefix not in ("nonfinite_value", "secret_shaped_key",
                          "raw_identity_in_receipt",
                          "non_string_key", "too_deep",
                          "too_large"):
            prefix = "scan_finding"
        collapsed.append(f"{label}_{prefix}")
    return collapsed


def _receipt_summary(label, receipt, now):
    """Hash-verify one delivery receipt; summarize, never trust.

    Returns (inconsistent_findings, summary).  The summary
    carries only closed-vocabulary, digest, count, and
    validated-time fields, so garbage input cannot echo raw
    identity or secret material into the watch receipt.
    """
    inconsistent: list[str] = []
    summary = {
        "present": receipt is not None,
        "hash_verified": False,
        "delivery_audit_hash": None,
        "status": None,
        "audited_at": None,
        "fingerprint": None,
        "alert_hash": None,
        "action": None,
        "severity": None,
        "escalation_level": None,
        "delivery_required": None,
        "delivery_state": None,
        "delivery_proven": False,
        "record_count": None,
        "valid_record_count": None,
        "fixture_record_count": None,
        "delivered_count": None,
        "accepted_count": None,
        "failed_count": None,
        "dead_letter_count": None,
        "ack_present": None,
        "ack_active": None,
        "ack_rate_bps": None,
        "condition_fixed": False,
        "findings": [],
    }
    if receipt is None:
        return inconsistent, summary
    if not isinstance(receipt, dict):
        return [f"{label}_receipt_not_object"], summary
    scan: list[str] = []
    _scan_index(receipt, label, 0, [0], scan)
    inconsistent += _collapse_scan(scan, label)
    _legacy_upstream = set(receipt) == \
        _DELIVERY_RECEIPT_KEYS - {"identity_key_id"}
    if set(receipt) != _DELIVERY_RECEIPT_KEYS \
            and not _legacy_upstream:
        inconsistent.append(f"{label}_receipt_keys_mismatch")
    if (not isinstance(receipt.get("identity_key_present"), bool) \
            or not _key_id_shape_ok(receipt.get("identity_key_id")) \
            or (receipt.get("identity_key_present") is True) \
            != (receipt.get("identity_key_id") is not None)) \
            and not _legacy_upstream:
        inconsistent.append(
            f"{label}:receipt_identity_key_"
            "binding_incoherent")
    if receipt.get("schema") != DELIVERY_SCHEMA:
        inconsistent.append(f"{label}_receipt_schema_mismatch")
    status = receipt.get("status")
    if status not in STATUSES:
        inconsistent.append(
            f"{label}_receipt_status_outside_closed_vocab")
    else:
        summary["status"] = status
        if receipt.get("ok") is not (status == "complete"):
            inconsistent.append(f"{label}_receipt_ok_mismatch")
    audited_at = _parse_time(receipt.get("audited_at"))
    if audited_at is None:
        inconsistent.append(f"{label}_receipt_audited_at_invalid")
    else:
        summary["audited_at"] = _iso(audited_at)
        if (audited_at - now).total_seconds() > 60:
            inconsistent.append(
                f"{label}_receipt_audited_in_future")
    try:
        if normalize_delivery_policy(
                receipt.get("policy")) != receipt.get("policy"):
            inconsistent.append(
                f"{label}_receipt_policy_not_normalized")
    except ValueError:
        inconsistent.append(f"{label}_receipt_policy_invalid")
    alert = receipt.get("alert") \
        if isinstance(receipt.get("alert"), dict) else {}
    if alert.get("action") not in ACTIONS:
        inconsistent.append(
            f"{label}_receipt_action_outside_closed_vocab")
    else:
        summary["action"] = alert["action"]
    if alert.get("severity") not in SEVERITIES \
            and alert.get("severity") is not None:
        inconsistent.append(
            f"{label}_receipt_severity_outside_closed_vocab")
    else:
        summary["severity"] = alert.get("severity")
    level = alert.get("escalation_level")
    if not isinstance(level, int) or isinstance(level, bool) \
            or not 0 <= level <= 3:
        inconsistent.append(f"{label}_receipt_level_out_of_range")
    else:
        summary["escalation_level"] = level
    for field in ("fingerprint", "alert_hash"):
        value = alert.get(field)
        if value is not None and not _is_digest(value):
            inconsistent.append(
                f"{label}_receipt_{field}_must_be_digest")
        elif _is_digest(value):
            summary[field] = value
    # Per-role anchor summary bound into the delivery
    # receipt's alert subdict (recomputed upstream, never
    # a watch parameter): closed vocab via the shared
    # coherence check -- anchored True only with proven
    # externality/proven_at/anchor_hash riding along, a
    # swapped role or unknown scope/chain inconsistent.
    _anchors = alert.get("index_anchors")
    if _anchors is not None:
        _clean = {}
        _anchor_ok = isinstance(_anchors, dict) and bool(
            _anchors) and set(_anchors) <= {
                "current", "before", "audit", "retention"}
        if _anchor_ok:
            for _role, _verdict in _anchors.items():
                if not anchor_summary_coherent(
                        _role, _verdict,
                        not_after=audited_at + timedelta(
                            seconds=300)
                        if audited_at is not None
                        else None):
                    _anchor_ok = False
                    break
                _clean[_role] = dict(_verdict)
        if not _anchor_ok:
            inconsistent.append(
                f"{label}_receipt_index_anchors_invalid")
        else:
            summary["index_anchors"] = _clean
    delivery = receipt.get("delivery") \
        if isinstance(receipt.get("delivery"), dict) else {}
    if delivery.get("state") not in DELIVERY_STATES:
        inconsistent.append(
            f"{label}_receipt_delivery_state_outside_closed_vocab")
    else:
        summary["delivery_state"] = delivery["state"]
    if not isinstance(delivery.get("required"), bool):
        inconsistent.append(
            f"{label}_receipt_delivery_required_not_bool")
    else:
        summary["delivery_required"] = delivery["required"]
    if delivery.get("delivery_proven") is not False:
        inconsistent.append(
            f"{label}_receipt_delivery_proven_claimed")
    if delivery.get("trust") != "hash_bound_declared_not_proven":
        inconsistent.append(f"{label}_receipt_trust_mismatch")
    counts = {}
    for field in ("record_count", "valid_record_count",
                  "fixture_record_count", "delivered_count",
                  "accepted_count", "failed_count"):
        value = delivery.get(field)
        if not _is_count(value):
            inconsistent.append(
                f"{label}_receipt_{field}_invalid")
        else:
            counts[field] = value
            summary[field] = value
    if len(counts) == 6:
        summary["dead_letter_count"] = counts["failed_count"]
        if counts["valid_record_count"] > counts["record_count"] \
                or counts["fixture_record_count"] \
                + counts["delivered_count"] \
                + counts["accepted_count"] \
                + counts["failed_count"] \
                > counts["valid_record_count"]:
            inconsistent.append(
                f"{label}_receipt_counts_inconsistent")
        entries = delivery.get("entries")
        if not isinstance(entries, list) \
                or len(entries) != counts["valid_record_count"]:
            inconsistent.append(
                f"{label}_receipt_entries_mismatch")
        if summary["delivery_state"] == "fixture_only" \
                and (counts["fixture_record_count"] == 0
                     or counts["delivered_count"] > 0):
            inconsistent.append(
                f"{label}_receipt_fixture_state_inconsistent")
        if summary["delivery_state"] == "delivered_declared" \
                and counts["delivered_count"] == 0:
            inconsistent.append(
                f"{label}_receipt_delivered_state_inconsistent")
    ack = receipt.get("acknowledgement") \
        if isinstance(receipt.get("acknowledgement"), dict) \
        else {}
    for field in ("present", "active", "expired"):
        if not isinstance(ack.get(field), bool):
            inconsistent.append(
                f"{label}_receipt_ack_{field}_not_bool")
    if ack.get("condition_fixed") is not False:
        inconsistent.append(
            f"{label}_receipt_condition_fixed_claimed")
    if ack.get("ack_is_not_fixed") is not True:
        inconsistent.append(
            f"{label}_receipt_ack_is_not_fixed_missing")
    if isinstance(ack.get("present"), bool):
        summary["ack_present"] = ack["present"]
    if isinstance(ack.get("active"), bool):
        summary["ack_active"] = ack["active"]
    if summary["delivery_required"] is True \
            and summary["ack_present"] is not None:
        summary["ack_rate_bps"] = \
            10000 if summary["ack_present"] else 0
    findings = receipt.get("findings")
    inconsistent_findings = receipt.get("inconsistent_findings")
    blocked_findings = receipt.get("blocked_findings")
    sanitized = _sanitized_findings(findings)
    findings_valid = sanitized is not None \
        and _sanitized_findings(inconsistent_findings) is not None \
        and _sanitized_findings(blocked_findings) is not None
    if not findings_valid:
        inconsistent.append(
            f"{label}_receipt_findings_outside_closed_vocab")
    else:
        summary["findings"] = sorted(set(sanitized))
        if findings != sorted(set(findings)) \
                or findings != sorted(set(
                    inconsistent_findings + blocked_findings)):
            inconsistent.append(
                f"{label}_receipt_findings_inconsistent")
        if status == "complete" and findings:
            inconsistent.append(
                f"{label}_receipt_complete_with_findings")
        if status == "complete" and summary.get("delivery_state") in ("undelivered", "failed_retry_owed", "dead_letter", "fixture_only", "accepted_unconfirmed", "unauthorized", "stale", "inconsistent", "blocked"):
            inconsistent.append(f"{label}_receipt_complete_with_unresolved_delivery")
        if status == "complete" and summary.get("delivery_required") is True and summary.get("delivery_state") not in ("delivered_declared", "suppressed_not_sent", "not_required", None):
            inconsistent.append(f"{label}_receipt_complete_required_undelivered")
        if status == "blocked" and not blocked_findings:
            inconsistent.append(
                f"{label}_receipt_blocked_without_findings")
        if status == "inconsistent" \
                and not inconsistent_findings:
            inconsistent.append(
                f"{label}_receipt_inconsistent_without_findings")
    for field in ("reasons", "warnings", "owed"):
        if _safe_findings(receipt.get(field)) is None:
            inconsistent.append(
                f"{label}_receipt_{field}_outside_closed_shape")
    # Delivery names blocked-evidence rotation classes in
    # warnings (delivery itself may grade complete); the
    # watch summary carries exactly those closed classes
    # as findings so baseline/diff can declare rotation.
    # Arbitrary warning text never enters the summary.
    _warned = receipt.get("warnings")
    if isinstance(_warned, list):
        _rotation_warned = sorted({
            w for w in _warned
            if isinstance(w, str) and w in _ROTATION_CLASSES})
        if _rotation_warned:
            summary["findings"] = sorted(set(
                summary["findings"]) | set(_rotation_warned))
    if receipt.get("deleted") is not False:
        inconsistent.append(f"{label}_receipt_deleted_claimed")
    if receipt.get("sent") is not False \
            or receipt.get("external_send") is not False:
        inconsistent.append(f"{label}_receipt_send_claimed")
    execution = receipt.get("execution")
    if not isinstance(execution, dict) \
            or execution.get("deleted") is not False \
            or execution.get("executed") is not False \
            or execution.get("sent") is not False \
            or execution.get("external_send") is not False:
        inconsistent.append(f"{label}_receipt_execution_claimed")
    if receipt.get("claim_scope") != CLAIM_SCOPE:
        inconsistent.append("receipt_claim_scope_mismatch")
    if receipt.get("capture_authenticity_proven") is not False:
        inconsistent.append(
            "receipt_capture_authenticity_claimed")
    if receipt.get("live_allowed") is not False:
        inconsistent.append(f"{label}_receipt_live_allowed_claimed")
    if receipt.get("promotion_authorized") is not False:
        inconsistent.append(f"{label}_receipt_promotion_claimed")
    if not isinstance(receipt.get("honesty_bound"), str) \
            or not receipt["honesty_bound"]:
        inconsistent.append(
            f"{label}_receipt_honesty_bound_missing")
    if receipt.get("claim_scope") != CLAIM_SCOPE:
        inconsistent.append("predecessor_claim_scope_mismatch")
    if receipt.get("capture_authenticity_proven") is not False:
        inconsistent.append("predecessor_capture_authenticity_claimed")
    body = {k: v for k, v in receipt.items()
            if k != "delivery_audit_hash"}
    declared = receipt.get("delivery_audit_hash")
    if _is_digest(declared):
        summary["delivery_audit_hash"] = declared
    if not _is_digest(declared) or declared != _hash(body):
        inconsistent.append(
            f"{label}_delivery_audit_hash_mismatch")
    summary["hash_verified"] = not inconsistent \
        and not _legacy_upstream
    return sorted(set(inconsistent)), summary


def watch_health_alert_delivery(
        current_receipt, previous_receipt=None, *, now=None,
        policy=None, identity_key=None) -> dict:
    """Watch current vs previous delivery audit receipt.

    Read-only: nothing is sent, paged, acknowledged, or
    deleted, and no receipt is rewritten.  Garbage inputs
    never crash the watch: they are named inconsistent and
    no diff is computed against an unverified baseline.  An
    invalid policy raises ``ValueError``.  ``identity_key``
    is accepted so the CLI can prove env-only handling; only
    its presence is bound into the receipt, never its value.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if identity_key is not None \
            and not isinstance(identity_key, str):
        raise ValueError("identity_key_must_be_string_or_null")
    policy = normalize_watch_policy(policy)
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
    events: list[str] = []

    current_findings, current = _receipt_summary(
        "current", current_receipt, now)
    inconsistent += current_findings
    if current_receipt is None:
        inconsistent.append("current_receipt_missing")
    previous_findings, previous = _receipt_summary(
        "previous", previous_receipt, now)
    inconsistent += previous_findings
    blocked += _upstream_key_blocked(
        current_receipt, identity_key)
    if previous_receipt is not None:
        blocked += _upstream_key_blocked(
            previous_receipt, identity_key)

    current_at = _parse_time(current["audited_at"])
    previous_at = _parse_time(previous["audited_at"])
    comparable = False
    if previous_receipt is None:
        events.append("baseline")
        reasons.append("no_previous_receipt_baseline")
        if policy["require_previous"]:
            blocked.append("previous_receipt_required")
            owed.append("previous_delivery_audit_receipt")
    elif previous_findings or current_findings:
        # An unverified receipt on either side: no diff is
        # computed, so a forged baseline cannot manufacture
        # a recovery and a forged current cannot hide one.
        reasons.append("unverified_receipt_no_diff_computed")
        if not previous_findings and current_findings:
            events.append("rung_down")
            reasons.append("current_receipt_unverified")
    elif "receipt_legacy_identity_key_id_unbound" \
            in blocked:
        # Legacy either side: no diff, no recovered /
        # no_change manufactured from a legacy baseline.
        events.append("baseline")
        reasons.append("legacy_receipt_no_diff_computed")
    elif previous["delivery_audit_hash"] == \
            current["delivery_audit_hash"]:
        comparable = True
        events.append("no_change")
        reasons.append("identical_receipt_no_change")
    elif previous_at is None or current_at is None \
            or previous_at >= current_at:
        inconsistent.append("previous_receipt_not_before_current")
        reasons.append("receipt_chronology_inconsistent")
    elif previous["fingerprint"] != current["fingerprint"]:
        if policy["allow_fingerprint_change_baseline"]:
            events.append("baseline")
            warnings.append("fingerprint_changed_baseline_reset")
            reasons.append("new_condition_is_not_a_diff")
        else:
            inconsistent.append("fingerprint_changed")
            reasons.append("fingerprint_change_forbidden")
    else:
        comparable = True

    metrics = {
        "dead_letter_delta": None,
        "ack_rate_delta_bps": None,
        "new_findings": [],
        "resolved_findings": [],
        "current_age_seconds": None,
        "receipt_gap_seconds": None,
    }
    if current_at is not None:
        metrics["current_age_seconds"] = int(
            (now - current_at).total_seconds())
    if comparable and previous_at is not None \
            and current_at is not None:
        metrics["receipt_gap_seconds"] = int(
            (current_at - previous_at).total_seconds())

    if comparable and "no_change" not in events:
        new_findings = sorted(
            set(current["findings"]) - set(previous["findings"]))
        resolved = sorted(
            set(previous["findings"]) - set(current["findings"]))
        metrics["new_findings"] = new_findings
        metrics["resolved_findings"] = resolved
        if new_findings:
            events.append("new_finding")
            reasons.append("new_delivery_finding_appeared")
        if resolved:
            events.append("finding_resolved")
            reasons.append("delivery_finding_resolved")
        # Anchor regression: a role that declared-matched
        # exact/prefix before and no longer does (or fell
        # exact -> prefix) is a new finding, never silence
        # or dedupe fodder -- the watch hash binds the
        # summary, so the dedupe key moves with it.
        _prev_anchors = previous.get("index_anchors") or {}
        _cur_anchors = current.get("index_anchors") or {}
        _scope_rank = {"exact": 2, "prefix": 1, "none": 0}
        _regressed = sorted(
            role for role, verdict in _prev_anchors.items()
            if verdict.get("declared_match") and (
                role not in _cur_anchors
                or not _cur_anchors[role].get("declared_match")
                or _scope_rank.get(
                    _cur_anchors[role].get("scope"), 0)
                < _scope_rank.get(verdict.get("scope"), 0)))
        if _regressed:
            if "new_finding" not in events:
                events.append("new_finding")
            reasons.append(
                "index_anchor_regression:"
                + ",".join(_regressed))
            owed.append("external_index_anchor_owed")
        # Binding change/loss at constant scope: a role
        # that declared-bound one plan/audit and now binds
        # another (or none) is a regression event, never
        # silence -- the summary hashes move the watch
        # hash, so dedupe cannot swallow it.
        _binding_changed = sorted(
            role for role, verdict in _prev_anchors.items()
            if verdict.get("binding_status")
            == "declared_bound" and (
                role not in _cur_anchors
                or _cur_anchors[role].get("binding_status")
                != "declared_bound"
                or _cur_anchors[role].get(
                    "declared_bound_plan_hash")
                != verdict.get("declared_bound_plan_hash")
                or _cur_anchors[role].get(
                    "declared_bound_audit_hash")
                != verdict.get("declared_bound_audit_hash")))
        if _binding_changed:
            if "new_finding" not in events:
                events.append("new_finding")
            reasons.append(
                "index_anchor_binding_changed:"
                + ",".join(_binding_changed))
            owed.append("external_anchor_provenance_owed")
        # Proof regression: a role that was proven
        # anchored and no longer is (proof omitted,
        # invalid, or unpinned on recompute), or whose
        # proven anchor_hash changed, or whose proven_at
        # moved later (weaker deadline evidence), is a
        # new finding -- proven keeping never silently
        # downgrades to declared in the watch window.
        def _proof_regressed(_prev, _cur):
            if _prev.get("anchored") is not True:
                return False
            if _cur is None or _cur.get("anchored") is not True:
                return True
            if _cur.get("anchor_hash") != _prev.get(
                    "anchor_hash"):
                return True
            _prev_at = _parse_time(_prev.get("proven_at"))
            _cur_at = _parse_time(_cur.get("proven_at"))
            return _prev_at is not None and (
                _cur_at is None or _cur_at > _prev_at)
        _proof_regressed_roles = sorted(
            role for role, verdict in _prev_anchors.items()
            if _proof_regressed(
                verdict, _cur_anchors.get(role)))
        if _proof_regressed_roles:
            if "new_finding" not in events:
                events.append("new_finding")
            reasons.append(
                "index_anchor_proof_regression:"
                + ",".join(_proof_regressed_roles))
            owed.append("external_anchor_provenance_owed")
        if current["dead_letter_count"] is not None \
                and previous["dead_letter_count"] is not None:
            delta = current["dead_letter_count"] \
                - previous["dead_letter_count"]
            metrics["dead_letter_delta"] = delta
            if delta >= policy["dead_letter_growth_threshold"]:
                events.append("dead_letter_growth")
                reasons.append("dead_letters_grew")
        if current["ack_rate_bps"] is not None \
                and previous["ack_rate_bps"] is not None:
            delta_bps = current["ack_rate_bps"] \
                - previous["ack_rate_bps"]
            metrics["ack_rate_delta_bps"] = delta_bps
            if -delta_bps >= \
                    policy["ack_rate_drop_threshold_bps"]:
                events.append("ack_rate_drop")
                reasons.append("acknowledgement_rate_dropped")
        if previous["ack_present"] is False \
                and current["ack_present"] is True:
            warnings.append(
                "acknowledgement_appeared_not_recovery")
            owed.append("fresh_health_score_to_prove_recovery")
            reasons.append("acknowledgement_is_not_recovery")
        worsened = (
            _STATUS_RANK.get(current["status"], 3)
            > _STATUS_RANK.get(previous["status"], 3)
            or _STATE_RANK.get(current["delivery_state"], 3)
            > _STATE_RANK.get(previous["delivery_state"], 3)
            or (current["escalation_level"] or 0)
            > (previous["escalation_level"] or 0))
        if worsened:
            events.append("rung_down")
            reasons.append("delivery_posture_worsened")
        if previous["status"] != "complete" \
                and current["status"] == "complete":
            events.append("recovered")
            reasons.append("delivery_audit_recovered")
        if not events:
            events.append("no_change")
            reasons.append("no_watch_threshold_crossed")

    # Intrinsic current-receipt events fire with or without
    # a comparable baseline: fixture posing as the delivery
    # and a stale current receipt owe escalation by
    # themselves.
    if current["hash_verified"] and (
            current["delivery_state"] == "fixture_only"
            or "fixture_delivery_is_not_live_delivery"
            in current["findings"]):
        if "fixture_as_live" not in events:
            events.append("fixture_as_live")
        reasons.append("fixture_delivery_is_not_live_delivery")
        owed.append("owner_transport_delivery")
    stale = metrics["current_age_seconds"] is not None \
        and metrics["current_age_seconds"] > \
        policy["max_current_age_seconds"]
    if stale and current["hash_verified"]:
        blocked.append("current_receipt_stale")
        owed.append("fresh_delivery_audit")
        reasons.append("current_receipt_stale_past_bound")
        if comparable and "rung_down" not in events:
            events.append("rung_down")
            if "no_change" in events:
                events.remove("no_change")
    if current["ack_active"] is True \
            and current["delivery_required"] is True:
        owed.append("fresh_health_score_to_prove_recovery")
        reasons.append("acknowledgement_is_not_recovery")

    # Rotation baseline declaration: a baseline reset
    # (no previous receipt, or fingerprint change) must
    # not silently absorb a rotation finding in the
    # current receipt as a fresh start / recovery. The
    # rotation class is declared by name, a fresh
    # active-generation capture or rebind proof is owed,
    # and the watch blocks on it even at baseline.
    _rotation_now = sorted(
        set(current["findings"]) & _ROTATION_CLASSES) \
        if current["hash_verified"] else []
    if _rotation_now and "baseline" in events:
        reasons.append(
            "rotation_baseline_declared_not_recovery")
        warnings.append("rotation_at_baseline")
        if any(k in REMINT_FINDING_CLASSES
               for k in _rotation_now):
            owed.append("receipt_remint_owed")
        if any(k not in REMINT_FINDING_CLASSES
               for k in _rotation_now):
            owed.append(
                "active_generation_capture_or_rebind_proof")
        for _klass in _rotation_now:
            blocked.append(_klass)
        # Primary event must not read as a fresh start:
        # a rotation finding at baseline is a new finding
        # against no comparable baseline.
        if "new_finding" not in events:
            events.append("new_finding")
    _anchor_now = sorted(
        set(current["findings"]) & ANCHOR_FINDING_CLASSES) \
        if current["hash_verified"] else []
    if _anchor_now and "baseline" in events:
        reasons.append(
            "index_anchor_baseline_declared_not_recovery")
        warnings.append("index_anchor_at_baseline")
        owed.append("external_index_anchor_owed")
        for _klass in _anchor_now:
            blocked.append(_klass)
        if "new_finding" not in events:
            events.append("new_finding")
    elif _anchor_now and comparable:
        reasons.append("index_anchor_finding_in_watch_window")
        owed.append("external_index_anchor_owed")
    # A proven anchor appearing at baseline is declared,
    # never recovery: no comparable window proves it was
    # absent before, and the residual revocation /
    # consistency owed rides along by name.
    _proven_now = sorted(
        role for role, verdict in
        (current.get("index_anchors") or {}).items()
        if verdict.get("anchored") is True) \
        if current["hash_verified"] else []
    if _proven_now and "baseline" in events:
        reasons.append(
            "index_anchor_proof_baseline_declared_"
            "not_recovery:" + ",".join(_proven_now))
        warnings.append("index_anchor_proof_at_baseline")
    _rotation_prev = sorted(
        set(previous["findings"]) & _ROTATION_CLASSES) \
        if previous["hash_verified"] else []
    if _rotation_prev and not _rotation_now \
            and "baseline" in events:
        # Reverse absorption: rotation disappearing across
        # a baseline reset is declared, never recovery.
        reasons.append(
            "rotation_absent_at_baseline_not_recovery")
        warnings.append("rotation_resolved_unproven")
        owed.append("fresh_health_score_to_prove_recovery")
    elif _rotation_now and comparable:
        reasons.append("identity_key_rotation_in_watch_window")
        if any(k in REMINT_FINDING_CLASSES
               for k in _rotation_now):
            owed.append("receipt_remint_owed")
        if any(k not in REMINT_FINDING_CLASSES
               for k in _rotation_now):
            owed.append(
                "active_generation_capture_or_rebind_proof")

    for event in events:
        if event == "new_finding":
            blocked.append("new_delivery_finding")
            owed.append("owner_review_new_finding")
        elif event == "dead_letter_growth":
            blocked.append("dead_letter_growth")
            owed.append("owner_transport_retry")
        elif event == "ack_rate_drop":
            blocked.append("ack_rate_drop")
            owed.append("owner_acknowledgement")
        elif event == "fixture_as_live":
            blocked.append("fixture_as_live")
        elif event == "rung_down":
            blocked.append("delivery_rung_down")
            owed.append("owner_escalation_decision")
    if current["status"] == "blocked" \
            and current["hash_verified"]:
        blocked.append("current_delivery_audit_blocked")
        blocked += current["findings"]
    if current["status"] == "inconsistent" \
            and current["hash_verified"]:
        inconsistent.append("current_delivery_audit_inconsistent")
        inconsistent += current["findings"]

    events = [event for event in EVENTS if event in events]
    if not events:
        # Unverified previous receipt, broken chronology, or
        # a forbidden fingerprint change: never dress an
        # inconsistent watch as no_change.
        events = ["baseline"] if previous_receipt is None \
            else ["rung_down"]
    primary = next(
        (event for event in (
            "fixture_as_live", "rung_down", "ack_rate_drop",
            "dead_letter_growth", "new_finding", "recovered",
            "finding_resolved", "baseline", "no_change")
         if event in events), "no_change")

    level = current["escalation_level"] or 0
    dead_delta = metrics["dead_letter_delta"] or 0
    if "fixture_as_live" in events and level >= 3 \
            or dead_delta >= policy["dead_letter_page_threshold"] \
            and "dead_letter_growth" in events \
            or "ack_rate_drop" in events and level >= 3 \
            or "rung_down" in events \
            and current["status"] == "inconsistent":
        recommended = "page_owner"
    elif any(event in events for event in _ESCALATING_EVENTS) \
            or current["status"] in ("blocked", "inconsistent") \
            or stale:
        recommended = "escalate_owner"
    elif events in (["baseline"], ["no_change"]) \
            and current["status"] == "complete":
        recommended = "monitor" \
            if current["ack_active"] else "none"
    else:
        recommended = "monitor"
    if recommended in ("escalate_owner", "page_owner"):
        owed.append("owner_transport_to_send_escalation")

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
        "watched_at": _iso(now),
        "policy": policy,
        "identity_key_present": isinstance(identity_key, str) and len(identity_key.encode()) >= 32,
        "identity_key_id": _identity_key_id(identity_key),
        "current": current,
        "previous": previous,
        "comparable": comparable,
        "events": events,
        "primary_event": primary,
        "metrics": metrics,
        "escalation": {
            "recommended_action": recommended,
            "sent": False,
            "external_send": False,
            "condition_fixed": False,
            "delivery_proven": False,
            "refusal":
                "terminal_health_alert_delivery_watch_"
                "never_sends",
        },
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
                "terminal_health_alert_delivery_watch_"
                "never_sends",
        },
        "claim_scope": CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["watch_hash"] = _hash(receipt)
    return receipt


def verify_health_alert_delivery_watch(
        receipt, current_receipt, previous_receipt=None, *,
        now=None, policy=None, identity_key=None) -> dict:
    """Recompute a watch receipt; compare exact, never soften.

    Recomputation happens at the receipt's own ``watched_at``
    under its sealed policy (a caller ``now`` only bounds
    future-dating; a caller ``policy`` that differs from the
    sealed one is a mismatch, so thresholds cannot be
    loosened after the fact).  A forged recovered/no-change
    event, a forged baseline, and deleted/sent/live/
    promotion/condition-fixed claims are inconsistent by
    name.  An authentic blocked or inconsistent watch
    verifies as exactly that.
    """
    inconsistent: list[str] = []
    if not isinstance(receipt, dict):
        inconsistent.append("receipt_not_object")
        receipt = {}
    scan: list[str] = []
    _scan_index(receipt, "receipt", 0, [0], scan)
    inconsistent += _collapse_scan(scan, "receipt")
    # Legacy stored receipt decision: exact pre-key_id
    # key set verifies as named blocked (recapture owed),
    # never complete and never tamper-class. A new receipt
    # stripped of identity_key_id and rehashed is
    # indistinguishable, so it lands in the same blocked
    # class -- legacy acceptance can never launder.
    _legacy_receipt = set(receipt) == _RECEIPT_KEYS - {
        "identity_key_id"}
    if set(receipt) != _RECEIPT_KEYS and not _legacy_receipt:
        inconsistent.append("receipt_keys_mismatch")
    if (not isinstance(receipt.get("identity_key_present"), bool) \
            or not _key_id_shape_ok(receipt.get("identity_key_id")) \
            or (receipt.get("identity_key_present") is True) \
            != (receipt.get("identity_key_id") is not None)) and not _legacy_receipt:
        inconsistent.append(
            "receipt_identity_key_binding_incoherent")
    if receipt.get("schema") != SCHEMA:
        inconsistent.append("receipt_schema_mismatch")
    if receipt.get("status") not in STATUSES:
        inconsistent.append(
            "receipt_status_outside_closed_vocab")
    events = receipt.get("events")
    if not isinstance(events, list) or not events \
            or any(event not in EVENTS for event in events):
        inconsistent.append("receipt_events_outside_closed_vocab")
        events = []
    if receipt.get("primary_event") not in EVENTS:
        inconsistent.append(
            "receipt_primary_event_outside_closed_vocab")
    escalation = receipt.get("escalation") \
        if isinstance(receipt.get("escalation"), dict) else {}
    if escalation.get("recommended_action") \
            not in RECOMMENDED_ACTIONS:
        inconsistent.append(
            "receipt_recommended_action_outside_closed_vocab")
    if escalation.get("condition_fixed") is not False:
        inconsistent.append("receipt_condition_fixed_claimed")
    if escalation.get("delivery_proven") is not False:
        inconsistent.append("receipt_delivery_proven_claimed")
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
    if receipt.get("live_allowed") is not False:
        inconsistent.append("receipt_live_allowed_claimed")
    if receipt.get("promotion_authorized") is not False:
        inconsistent.append("receipt_promotion_claimed")
    body = {k: v for k, v in receipt.items()
            if k != "watch_hash"}
    if not _is_digest(receipt.get("watch_hash")) \
            or receipt["watch_hash"] != _hash(body):
        inconsistent.append("watch_hash_mismatch")

    watched_at = _parse_time(receipt.get("watched_at"))
    recomputed = None
    if watched_at is None:
        inconsistent.append("receipt_watched_at_invalid")
    else:
        if now is not None:
            if now.tzinfo is None:
                raise ValueError("now must be timezone-aware")
            if (watched_at - now).total_seconds() > 60:
                inconsistent.append("receipt_watched_in_future")
        try:
            sealed = normalize_watch_policy(receipt.get("policy"))
            if sealed != receipt.get("policy"):
                inconsistent.append(
                    "receipt_policy_not_normalized")
            if policy is not None and \
                    normalize_watch_policy(policy) != sealed:
                inconsistent.append(
                    "receipt_policy_differs_from_sealed")
            recomputed = watch_health_alert_delivery(
                current_receipt, previous_receipt,
                now=watched_at, policy=sealed,
                identity_key=identity_key)
        except (ValueError, OverflowError, RecursionError, MemoryError) as exc:
            inconsistent.append(f"receipt_policy_invalid")
    blocked: list[str] = []
    if _legacy_receipt:
        blocked.append("receipt_legacy_identity_key_id_unbound")
    _key_blocked = recomputed is not None and (
        (receipt.get("identity_key_id") is not None
         and recomputed.get("identity_key_id") is None)
        or (receipt.get("identity_key_id") is not None
            and recomputed.get("identity_key_id") is not None
            and receipt.get("identity_key_id")
            != recomputed.get("identity_key_id")))
    if recomputed is not None:
        for key in sorted(_RECEIPT_KEYS - {"watch_hash"}):
            if receipt.get(key) != recomputed[key]:
                if key == "identity_key_id" \
                        and _legacy_receipt:
                    blocked.append("receipt_legacy_identity_key_id_unbound")
                    continue
                if key == "identity_key_present" \
                        and receipt.get(key) is True \
                        and recomputed[key] is False:
                    # Missing/short env key at verify is
                    # owed by name, never receipt tampering.
                    blocked.append("receipt_identity_key_owed")
                    continue
                if key == "identity_key_id" \
                        and receipt.get(key) is not None \
                        and recomputed[key] is None:
                    blocked.append("receipt_identity_key_owed")
                    continue
                if key == "identity_key_id" \
                        and receipt.get(key) is not None \
                        and recomputed[key] is not None:
                    # Bound generation differs from the
                    # verify key: rotation, named blocked,
                    # never silently complete/tamper.
                    blocked.append(
                        "receipt_identity_key_"
                        "generation_mismatch")
                    continue
                if not _key_blocked:
                    inconsistent.append(
                        f"receipt_{key}_mismatch")
        for event in ("recovered", "no_change", "baseline",
                      "finding_resolved"):
            if event in events \
                    and event not in recomputed["events"]:
                inconsistent.append(f"event_forged_{event}")
        for event in _ESCALATING_EVENTS:
            if event in recomputed["events"] \
                    and event not in events:
                inconsistent.append(f"event_hidden_{event}")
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
        "watch_hash": receipt.get("watch_hash")
        if isinstance(receipt.get("watch_hash"), str) else None,
        "recomputed_watch_hash": recomputed["watch_hash"]
        if recomputed else None,
        "receipt_status": recomputed["status"]
        if recomputed else None,
        "events": recomputed["events"] if recomputed else [],
        "primary_event": recomputed["primary_event"]
        if recomputed else None,
        "recommended_action":
            recomputed["escalation"]["recommended_action"]
            if recomputed else None,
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
