"""Terminal health alert delivery audit-watch escalation delivery+ack audit.

The audit-watch organ (PR #48) watches successive
audit-watch escalation delivery audit receipts and names an
escalation recommendation (``none`` / ``monitor`` /
``escalate_owner`` / ``page_owner``) for the change itself --
dead-letter growth, ack-rate drop, overdue page ack, overdue
bounded retry, fixture posing as live, repeating cooldown
suppression (``suppression_repeat``: suppression is not
delivery), rung-down posture; it never sends.  This organ is
the delivery seam for *that* recommendation: given a
hash-verified audit-watch receipt, was the recommended
escalation actually handed to the owner transport, bounded
and deduplicated, and was a page acknowledged inside its
SLA?

There is still no transport here.  The only dispatch path is
an owner-injected sender callable, called with digests and
closed-vocabulary fields only (no address, no raw identity,
no login/server, no message body), only when the watch
recommends ``escalate_owner``/``page_owner``, only under
strict-bool ``authorize=True``, only inside the sealed
watch-age bound, and never inside a dedupe cooldown.
Retries are bounded by the sealed ``max_attempts``;
exhausting them is a dead letter, not a silent drop and not
an unbounded retry loop (this organ never sleeps -- the next
retry time is named, owed to the owner scheduler).  The CLI
has no sender at all: it audits declared records and
verifies receipts, and never sends.

Trust, stated exactly:

- The watch receipt is **hash-verified, never trusted**:
  exact keys (receipt, current/previous summaries incl.
  comparable/current binding and the bound
  ``watch_suppression_repeat`` / ``watch_dedupe_changed`` /
   ``dead_letter_growth_present`` (present-or-null: null
  when the watch has no comparable dead-letter delta,
   never zero-filled) signals, metrics incl. attempt/fixture/dedupe deltas,
  escalation), schema, closed event/action/state
  vocabularies, finding consistency, sanitized summary
  findings, deleted/sent/delivery-proven/condition-fixed/
  live/promotion claims, sealed watch policy, and the
  ``watch_hash`` recomputation.  An unverified watch receipt
  is inconsistent by name and the sender is never touched
  for it: a tampered watch cannot manufacture a page, and a
  forged recovered/no-change watch cannot suppress one --
  it fails verification instead of reading clean.
- Hash-verified is not authenticity and declared delivery is
  not proven delivery: unkeyed hashes mean a forged
  live-shaped watch receipt plus forged delivered records
  can audit clean -- tested explicitly.  ``delivery_proven``
  is always False; this proves consistency over the
  evidence presented, never that a human saw anything.
- **Fixture is not live.**  A fixture channel/source record
  never counts as delivery; fixture-only evidence is
  ``fixture_only`` and blocked however clean its hashes
  are, and a ``fixture_as_live`` watch event delivered only
  to a fixture channel stays blocked, not laundered.
- **Suppression is not delivery.**  A ``suppression_repeat``
  watch owes owner review by name; delivering this layer's
  escalation does not retroactively deliver the suppressed
  one, and a further cooldown suppression at this layer
  stays blocked, never laundered into ok, with the hidden
  suppression block named by ``verify``.  A dedupe-key
  rotation bound in the watch metrics is warned by name,
  never a silent re-baseline.
- **Ack is not fixed.**  ``condition_fixed`` is always
  False; an active ack owes a fresh health score, and a
  page acked late or unacked past the sealed SLA is named,
  not forgiven.  An ack bound to an earlier layer's dedupe
  key does not ack this escalation: dedupe identity is
  domain-separated by schema and bound to the watch hash
  and the current delivery receipt hash.
- Dedupe is by ``dedupe_key`` (schema + watch hash +
  recommended action + condition fingerprint + current
  delivery receipt hash).  A prior hash-verified delivery
  receipt for the same key inside the sealed cooldown
  suppresses a second send; records presented anyway are
  inconsistent (duplicate send), a tampered prior receipt
  cannot suppress a needed send, and a prior dead letter
  inside cooldown stays blocked owing manual owner action
  -- cooldown never launders a dead letter into ok.
- ``sent`` / ``external_send`` / ``deleted`` are always
  False in every output of this organ, as are
  ``live_allowed`` / ``promotion_authorized`` /
  ``delivery_proven`` / ``condition_fixed``: the organ
  itself sends nothing externally, deletes nothing, and
  authorizes no live or promotion claim.  Attempts are
  recorded as declared injected-sender records, hash-bound,
  digest-only.  Thresholds are sealed into the receipt;
  ``verify`` recomputes exact under the sealed policy and
  authorization, so attempts/cooldown/SLA cannot be
  loosened after the fact.  Forecast stays blocked;
  readiness/causal/evidence is never promotion or live.
  Live proof is the real Windows host run, demo first,
  bundles and receipts kept.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_health import STATUSES
from goldenswing.execution.terminal_health_alert_delivery import (
    CHANNELS, OUTCOMES, TRANSPORT_SOURCES)
from goldenswing.execution.terminal_health_alert_delivery_watch import (
    RECOMMENDED_ACTIONS, _collapse_scan)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery import (
    DELIVERY_STATES)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch import (
    EVENTS as PRIOR_WATCH_EVENTS)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch import (
    EVENTS, SCHEMA as WATCH_SCHEMA, _sanitized_findings,
    normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_policy)
from goldenswing.execution.terminal_snapshot_archive import (
    _scan_index)

SCHEMA = ("goldenswing-terminal-health-alert-delivery-"
          "watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery/1")
VERIFY_SCHEMA = ("goldenswing-terminal-health-alert-delivery-"
                 "watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-verify/1")
RECORD_SCHEMA = ("goldenswing-terminal-health-alert-delivery-"
                 "watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-record/1")
_REQUIRED_ACTIONS = ("escalate_owner", "page_owner")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_FINDING = re.compile(r"^[a-z0-9_:\[\].-]{1,256}$")
_MAX_RECORDS = 1000
_POLICY_DEFAULTS = {
    "max_attempts": 3,
    "cooldown_seconds": 3600,
    "retry_backoff_seconds": 300,
    "max_watch_age_seconds": 86400,
    "max_delivery_delay_seconds": 900,
    "page_ack_sla_seconds": 1800,
    "escalate_ack_sla_seconds": 3600,
    "ack_max_seconds": 86400,
    "require_ack_for_escalate": False,
    "allow_accepted_as_delivered": False,
}
_POLICY_RANGES = {
    "max_attempts": (1, 5),
    "cooldown_seconds": (0, 7 * 86400),
    "retry_backoff_seconds": (10, 86400),
    "max_watch_age_seconds": (60, 7 * 86400),
    "max_delivery_delay_seconds": (60, 7 * 86400),
    "page_ack_sla_seconds": (60, 7 * 86400),
    "escalate_ack_sla_seconds": (60, 7 * 86400),
    "ack_max_seconds": (60, 7 * 86400),
}
_WATCH_KEYS = {
    "schema", "status", "ok", "watched_at", "policy",
    "identity_key_present", "current", "previous",
    "comparable", "events", "primary_event", "metrics",
    "escalation", "reasons", "findings",
    "inconsistent_findings", "blocked_findings", "warnings",
    "owed", "deleted", "sent", "external_send", "execution",
    "claim_scope", "capture_authenticity_proven", "honesty_bound", "live_allowed", "promotion_authorized",
    "watch_hash"}
_SUMMARY_KEYS = {
    "present", "hash_verified",
    "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash", "status",
    "audited_at", "dedupe_key", "watch_hash", "fingerprint",
    "recommended_action", "primary_event", "escalation_level",
    "watch_comparable", "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash",
    "current_delivery_state", "current_dead_letter_count",
    "watch_suppression_repeat", "watch_dedupe_changed",
    "delivery_required", "delivery_authorized",
    "delivery_state", "delivery_proven", "record_count",
    "valid_record_count", "fixture_record_count",
    "delivered_count", "accepted_count", "failed_count",
    "dead_letter_count", "attempt_count", "next_retry_at",
    "cooldown_until", "ack_present", "ack_active",
    "ack_rate_bps", "condition_fixed", "findings"}
_METRICS_KEYS = {
    "dead_letter_delta", "ack_rate_delta_bps",
    "new_findings", "resolved_findings",
    "current_age_seconds", "receipt_gap_seconds",
    "retry_overdue_seconds", "attempt_delta",
    "fixture_delta", "dedupe_changed"}
_RECORD_KEYS = {
    "schema", "watch_hash", "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash",
    "dedupe_key", "fingerprint",
    "recommended_action", "primary_event", "attempt_index",
    "channel", "transport_source", "sender_digest",
    "attempted_at", "outcome", "provider_message_digest",
    "sender_return_valid", "deleted", "delivery_proven",
    "live_allowed", "promotion_authorized", "record_hash"}
_ACK_KEYS = {"dedupe_key", "acked_at", "expires_at",
             "actor_digest"}
_RECEIPT_KEYS = {
    "schema", "status", "ok", "audited_at", "policy",
    "identity_key_present", "watch", "dedupe_key",
    "delivery", "acknowledgement", "reasons", "findings",
    "inconsistent_findings", "blocked_findings", "warnings",
    "owed", "deleted", "sent", "external_send", "execution",
    "claim_scope", "capture_authenticity_proven", "honesty_bound", "live_allowed", "promotion_authorized",
    "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"}
CLAIM_SCOPE = "consistency_only_not_capture_authenticity"
_HONESTY = (
    "Watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-"
    "watch-delivery-watch-delivery-watch escalation "
    "delivery consistency "
    "over the evidence "
    "presented only: the watch receipt and any prior delivery "
    "receipts are hash-verified (exact keys, closed "
    "vocabularies, internal consistency, hash recomputation), "
    "never proven authentic; a forged live-shaped watch "
    "receipt plus forged delivered records can audit clean. "
    "Declared or injected-sender delivery is hash-bound, "
    "never delivery_proven and never proof a human saw it. "
    "Fixture delivery is not live delivery; acknowledgement "
    "is not recovery and condition_fixed is always False. "
    "This organ sends nothing externally, deletes nothing, "
    "and authorizes no live or promotion claim; the only "
    "dispatch path is an owner-injected sender under "
    "strict-bool authorization, dedupe/cooldown, and bounded "
    "retry. Live proof is the host run, demo first, bundles "
    "and receipts kept.")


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


def normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy(policy=None) -> dict:
    """Strictly validate delivery thresholds; refuse, never guess.

    The normalized policy is sealed into the delivery receipt,
    so these bounds are the whole space a later verify can
    recompute under -- attempts, cooldown, and ack SLA cannot
    be loosened after the fact.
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
    return merged


def _safe_findings(value):
    if not isinstance(value, list):
        return None
    if any(not isinstance(item, str)
           or not _SAFE_FINDING.match(item) for item in value):
        return None
    return list(value)


def _watch_summary(watch_receipt, now):
    """Hash-verify an audit-watch (PR #48) receipt; summarize."""
    inconsistent: list[str] = []
    summary = {
        "present": watch_receipt is not None,
        "hash_verified": False,
        "watch_hash": None,
        "watched_at": None,
        "status": None,
        "events": [],
        "primary_event": None,
        "recommended_action": None,
        "fingerprint": None,
        "escalation_level": None,
        "comparable": None,
        "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash": None,
        "current_delivery_state": None,
        "current_dead_letter_count": None,
        "condition_fixed": False,
        "delivery_proven": False,
        "suppression_repeat": False,
        "dedupe_changed": None,
        "dead_letter_growth_present": None,
    }
    if watch_receipt is None:
        return ["watch_receipt_missing"], summary
    if not isinstance(watch_receipt, dict):
        return ["watch_receipt_not_object"], summary
    scan: list[str] = []
    _scan_index(watch_receipt, "watch", 0, [0], scan)
    inconsistent += _collapse_scan(scan, "watch")
    if set(watch_receipt) != _WATCH_KEYS:
        inconsistent.append("watch_receipt_keys_mismatch")
    if watch_receipt.get("schema") != WATCH_SCHEMA:
        inconsistent.append("watch_receipt_schema_mismatch")
    status = watch_receipt.get("status")
    if status not in STATUSES:
        inconsistent.append(
            "watch_receipt_status_outside_closed_vocab")
    else:
        summary["status"] = status
        if watch_receipt.get("ok") is not (status == "complete"):
            inconsistent.append("watch_receipt_ok_mismatch")
    watched_at = _parse_time(watch_receipt.get("watched_at"))
    if watched_at is None:
        inconsistent.append("watch_receipt_watched_at_invalid")
    else:
        summary["watched_at"] = _iso(watched_at)
        if (watched_at - now).total_seconds() > 60:
            inconsistent.append("watch_receipt_watched_in_future")
    try:
        if normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_policy(
                watch_receipt.get("policy")) != \
                watch_receipt.get("policy"):
            inconsistent.append(
                "watch_receipt_policy_not_normalized")
    except ValueError:
        inconsistent.append("watch_receipt_policy_invalid")
    events = watch_receipt.get("events")
    if not isinstance(events, list) or not events \
            or any(event not in EVENTS for event in events) \
            or events != [e for e in EVENTS if e in events]:
        inconsistent.append(
            "watch_receipt_events_outside_closed_vocab")
    else:
        summary["events"] = list(events)
        summary["suppression_repeat"] = \
            "suppression_repeat" in events
    primary = watch_receipt.get("primary_event")
    if primary not in EVENTS or (
            summary["events"] and primary not in summary["events"]):
        inconsistent.append(
            "watch_receipt_primary_event_outside_closed_vocab")
    else:
        summary["primary_event"] = primary
    escalation = watch_receipt.get("escalation") \
        if isinstance(watch_receipt.get("escalation"), dict) \
        else {}
    if set(escalation) != {
            "recommended_action", "sent", "external_send",
            "condition_fixed", "delivery_proven", "refusal"}:
        inconsistent.append("watch_receipt_escalation_keys_mismatch")
    action = escalation.get("recommended_action")
    if action not in RECOMMENDED_ACTIONS:
        inconsistent.append(
            "watch_receipt_recommended_action_outside_closed_vocab")
    else:
        summary["recommended_action"] = action
    if escalation.get("condition_fixed") is not False:
        inconsistent.append("watch_receipt_condition_fixed_claimed")
    if escalation.get("delivery_proven") is not False:
        inconsistent.append("watch_receipt_delivery_proven_claimed")
    if escalation.get("sent") is not False \
            or escalation.get("external_send") is not False:
        inconsistent.append("watch_receipt_escalation_send_claimed")
    if not isinstance(watch_receipt.get("identity_key_present"),
                      bool):
        inconsistent.append(
            "watch_receipt_identity_key_present_not_bool")
    if not isinstance(watch_receipt.get("comparable"), bool):
        inconsistent.append("watch_receipt_comparable_not_bool")
    else:
        summary["comparable"] = watch_receipt["comparable"]
    metrics = watch_receipt.get("metrics") \
        if isinstance(watch_receipt.get("metrics"), dict) else {}
    if set(metrics) != _METRICS_KEYS:
        inconsistent.append("watch_receipt_metrics_keys_mismatch")
    for field in ("new_findings", "resolved_findings"):
        if _sanitized_findings(metrics.get(field)) is None:
            inconsistent.append(
                f"watch_receipt_metrics_{field}_outside_"
                "closed_vocab")
    for field in ("dead_letter_delta", "ack_rate_delta_bps",
                  "current_age_seconds", "receipt_gap_seconds",
                  "retry_overdue_seconds", "attempt_delta",
                  "fixture_delta"):
        value = metrics.get(field)
        if value is not None and (not isinstance(value, int)
                                  or isinstance(value, bool)):
            inconsistent.append(
                f"watch_receipt_metrics_{field}_invalid")
    if metrics.get("dedupe_changed") is not None and not \
            isinstance(metrics.get("dedupe_changed"), bool):
        inconsistent.append(
            "watch_receipt_metrics_dedupe_changed_invalid")
    else:
        summary["dedupe_changed"] = metrics.get("dedupe_changed")
    dead_delta = metrics.get("dead_letter_delta")
    if isinstance(dead_delta, int) and \
            not isinstance(dead_delta, bool):
        summary["dead_letter_growth_present"] = dead_delta > 0
        if ("dead_letter_growth" in summary["events"]) != \
                (dead_delta > 0):
            inconsistent.append(
                "watch_receipt_dead_letter_growth_"
                "event_delta_mismatch")
    elif "dead_letter_growth" in summary["events"]:
        inconsistent.append(
            "watch_receipt_dead_letter_growth_"
            "event_without_delta")
    for label in ("current", "previous"):
        side = watch_receipt.get(label) \
            if isinstance(watch_receipt.get(label), dict) else {}
        if set(side) != _SUMMARY_KEYS:
            inconsistent.append(
                f"watch_receipt_{label}_keys_mismatch")
        if not isinstance(side.get("present"), bool) \
                or not isinstance(side.get("hash_verified"),
                                  bool):
            inconsistent.append(
                f"watch_receipt_{label}_flags_not_bool")
        if side.get("status") is not None \
                and side.get("status") not in STATUSES:
            inconsistent.append(
                f"watch_receipt_{label}_status_outside_"
                "closed_vocab")
        if side.get("delivery_state") is not None \
                and side.get("delivery_state") \
                not in DELIVERY_STATES:
            inconsistent.append(
                f"watch_receipt_{label}_delivery_state_"
                "outside_closed_vocab")
        if side.get("condition_fixed") is not False:
            inconsistent.append(
                f"watch_receipt_{label}_condition_fixed_claimed")
        if side.get("delivery_proven") is not False:
            inconsistent.append(
                f"watch_receipt_{label}_delivery_proven_claimed")
        if _sanitized_findings(side.get("findings")) is None:
            inconsistent.append(
                f"watch_receipt_{label}_findings_outside_"
                "closed_vocab")
        for field in ("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash",
                      "dedupe_key", "watch_hash", "fingerprint",
                      "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"):
            value = side.get(field)
            if value is not None and not _is_digest(value):
                inconsistent.append(
                    f"watch_receipt_{label}_{field}_must_be_"
                    "digest")
        if side.get("recommended_action") is not None \
                and side.get("recommended_action") \
                not in RECOMMENDED_ACTIONS:
            inconsistent.append(
                f"watch_receipt_{label}_recommended_action_"
                "outside_closed_vocab")
        if side.get("primary_event") is not None \
                and side.get("primary_event") \
                not in PRIOR_WATCH_EVENTS:
            inconsistent.append(
                f"watch_receipt_{label}_primary_event_"
                "outside_closed_vocab")
        if side.get("watch_comparable") is not None and not \
                isinstance(side.get("watch_comparable"), bool):
            inconsistent.append(
                f"watch_receipt_{label}_watch_comparable_"
                "not_bool")
        if side.get("current_delivery_state") is not None \
                and side.get("current_delivery_state") \
                not in DELIVERY_STATES:
            inconsistent.append(
                f"watch_receipt_{label}_current_delivery_"
                "state_outside_closed_vocab")
        bound_dead = side.get("current_dead_letter_count")
        if bound_dead is not None and (
                not isinstance(bound_dead, int)
                or isinstance(bound_dead, bool)
                or bound_dead < 0):
            inconsistent.append(
                f"watch_receipt_{label}_current_dead_letter_"
                "count_invalid")
        if not isinstance(side.get("watch_suppression_repeat"),
                          bool):
            inconsistent.append(
                f"watch_receipt_{label}_watch_suppression_"
                "repeat_not_bool")
        if side.get("watch_dedupe_changed") is not None and \
                not isinstance(
                    side.get("watch_dedupe_changed"), bool):
            inconsistent.append(
                f"watch_receipt_{label}_watch_dedupe_changed_"
                "not_bool")
        for field in ("record_count", "valid_record_count",
                      "fixture_record_count", "delivered_count",
                      "accepted_count", "failed_count",
                      "dead_letter_count", "attempt_count",
                      "ack_rate_bps"):
            value = side.get(field)
            if value is not None and (
                    not isinstance(value, int)
                    or isinstance(value, bool) or value < 0):
                inconsistent.append(
                    f"watch_receipt_{label}_{field}_invalid")
    current = watch_receipt.get("current") \
        if isinstance(watch_receipt.get("current"), dict) else {}
    fingerprint = current.get("fingerprint")
    if fingerprint is not None and not _is_digest(fingerprint):
        inconsistent.append(
            "watch_receipt_fingerprint_must_be_digest")
    elif _is_digest(fingerprint):
        summary["fingerprint"] = fingerprint
    if _is_digest(current.get("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash")):
        summary["current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"] = \
            current["watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"]
    if current.get("delivery_state") in DELIVERY_STATES:
        summary["current_delivery_state"] = \
            current["delivery_state"]
    if isinstance(current.get("dead_letter_count"), int) \
            and not isinstance(
                current.get("dead_letter_count"), bool):
        summary["current_dead_letter_count"] = \
            current["dead_letter_count"]
    level = current.get("escalation_level")
    if level is not None and (not isinstance(level, int)
                              or isinstance(level, bool)
                              or not 0 <= level <= 3):
        inconsistent.append("watch_receipt_level_out_of_range")
    else:
        summary["escalation_level"] = level
    findings = watch_receipt.get("findings")
    inc = watch_receipt.get("inconsistent_findings")
    blk = watch_receipt.get("blocked_findings")
    if _safe_findings(findings) is None \
            or _safe_findings(inc) is None \
            or _safe_findings(blk) is None \
            or findings != sorted(set(inc + blk)) \
            or (status == "complete" and findings) \
            or (status == "blocked" and not blk) \
            or (status == "inconsistent" and not inc):
        inconsistent.append("watch_receipt_findings_inconsistent")
    for field in ("reasons", "warnings", "owed"):
        if _safe_findings(watch_receipt.get(field)) is None:
            inconsistent.append(
                f"watch_receipt_{field}_outside_closed_shape")
    if watch_receipt.get("deleted") is not False:
        inconsistent.append("watch_receipt_deleted_claimed")
    if watch_receipt.get("sent") is not False \
            or watch_receipt.get("external_send") is not False:
        inconsistent.append("watch_receipt_send_claimed")
    execution = watch_receipt.get("execution")
    if not isinstance(execution, dict) \
            or execution.get("deleted") is not False \
            or execution.get("executed") is not False \
            or execution.get("sent") is not False \
            or execution.get("external_send") is not False:
        inconsistent.append("watch_receipt_execution_claimed")
    if watch_receipt.get("live_allowed") is not False:
        inconsistent.append("watch_receipt_live_allowed_claimed")
    if watch_receipt.get("promotion_authorized") is not False:
        inconsistent.append("watch_receipt_promotion_claimed")
    if not isinstance(watch_receipt.get("honesty_bound"), str) \
            or not watch_receipt["honesty_bound"]:
        inconsistent.append("watch_receipt_honesty_bound_missing")
    if watch_receipt.get("claim_scope") != CLAIM_SCOPE:
        inconsistent.append("predecessor_claim_scope_mismatch")
    if watch_receipt.get("capture_authenticity_proven") is not False:
        inconsistent.append("predecessor_capture_authenticity_claimed")
    body = {k: v for k, v in watch_receipt.items()
            if k != "watch_hash"}
    declared = watch_receipt.get("watch_hash")
    if _is_digest(declared):
        summary["watch_hash"] = declared
    if not _is_digest(declared) or declared != _hash(body):
        inconsistent.append("watch_hash_mismatch")
    summary["hash_verified"] = not inconsistent
    return sorted(set(inconsistent)), summary


def dedupe_key_for(summary):
    """Stable dedupe identity for one watch escalation.

    Domain-separated by schema and bound to the current
    delivery receipt, so an ack or prior receipt from
    an earlier layer never acks or suppresses this one.
    """
    if not _is_digest(summary.get("watch_hash")) \
            or summary.get("recommended_action") \
            not in RECOMMENDED_ACTIONS:
        return None
    return _hash({
        "schema": SCHEMA,
        "watch_hash": summary["watch_hash"],
        "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash":
            summary.get("current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"),
        "recommended_action": summary["recommended_action"],
        "fingerprint": summary.get("fingerprint"),
    })


def watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_dedupe_key(watch_receipt, *, now=None):
    """Dedupe key for a hash-verified watch receipt, or None.

    Owner ack tooling uses this to bind an acknowledgement to
    exactly one watch escalation without echoing raw identity.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    inconsistent, summary = _watch_summary(watch_receipt, now)
    if inconsistent:
        return None
    return dedupe_key_for(summary)


def _decision_fields(watch_receipt, now):
    inconsistent, summary = _watch_summary(watch_receipt, now)
    if inconsistent:
        raise ValueError(
            "watch_receipt_not_hash_verified:"
            + ",".join(inconsistent))
    return summary


def build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record(
        watch_receipt, *, channel, sender_digest, outcome,
        attempted_at, attempt_index=1,
        provider_message_digest=None,
        transport_source="owner_declared",
        sender_return_valid=True) -> dict:
    """Hash-bound declared attempt record; digest-only sender.

    Refuses anything outside the closed vocabularies, a raw
    sender string, or a fixture channel/source disagreement.
    Building a record sends nothing.
    """
    if not isinstance(attempted_at, datetime) \
            or attempted_at.tzinfo is None:
        raise ValueError("attempted_at_must_be_aware_datetime")
    summary = _decision_fields(watch_receipt, attempted_at)
    if channel not in CHANNELS:
        raise ValueError("channel_outside_closed_vocab")
    if transport_source not in TRANSPORT_SOURCES:
        raise ValueError(
            "transport_source_outside_closed_vocab")
    if (channel == "fixture") != \
            (transport_source == "fixture"):
        raise ValueError(
            "fixture_channel_and_source_must_agree")
    if outcome not in OUTCOMES:
        raise ValueError("outcome_outside_closed_vocab")
    if not _is_digest(sender_digest):
        raise ValueError("sender_must_be_digest")
    if provider_message_digest is not None \
            and not _is_digest(provider_message_digest):
        raise ValueError(
            "provider_message_must_be_digest_or_null")
    if not isinstance(attempt_index, int) \
            or isinstance(attempt_index, bool) \
            or not 1 <= attempt_index <= 5:
        raise ValueError("attempt_index_must_be_int_1_to_5")
    if not isinstance(sender_return_valid, bool):
        raise ValueError("sender_return_valid_must_be_bool")
    record = {
        "schema": RECORD_SCHEMA,
        "watch_hash": summary["watch_hash"],
        "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash":
            summary["current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"],
        "dedupe_key": dedupe_key_for(summary),
        "fingerprint": summary["fingerprint"],
        "recommended_action": summary["recommended_action"],
        "primary_event": summary["primary_event"],
        "attempt_index": attempt_index,
        "channel": channel,
        "transport_source": transport_source,
        "sender_digest": sender_digest,
        "attempted_at": _iso(attempted_at),
        "outcome": outcome,
        "provider_message_digest": provider_message_digest,
        "sender_return_valid": sender_return_valid,
        "deleted": False,
        "delivery_proven": False,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    record["record_hash"] = _hash(record)
    return record


def _prior_summaries(prior_receipts, dedupe_key, now):
    """Hash-verify prior delivery receipts for dedupe/cooldown.

    Returns (inconsistent, matching) where matching holds only
    hash-verified receipts for this dedupe key, newest last.
    A tampered prior receipt cannot suppress a needed send:
    it is inconsistent by name and ignored for cooldown.
    """
    inconsistent: list[str] = []
    matching = []
    if prior_receipts is None:
        return inconsistent, matching
    if not isinstance(prior_receipts, (list, tuple)):
        return ["prior_receipts_not_list"], matching
    if len(prior_receipts) > _MAX_RECORDS:
        inconsistent.append("prior_receipts_too_many")
        prior_receipts = list(prior_receipts)[:_MAX_RECORDS]
    for position, receipt in enumerate(prior_receipts):
        label = f"prior_{position}"
        if not isinstance(receipt, dict):
            inconsistent.append(f"{label}_receipt_not_object")
            continue
        findings = []
        scan: list[str] = []
        _scan_index(receipt, label, 0, [0], scan)
        findings += _collapse_scan(scan, label)
        if set(receipt) != _RECEIPT_KEYS:
            findings.append(f"{label}_receipt_keys_mismatch")
        if receipt.get("schema") != SCHEMA:
            findings.append(f"{label}_receipt_schema_mismatch")
        if receipt.get("status") not in STATUSES:
            findings.append(
                f"{label}_receipt_status_outside_closed_vocab")
        audited_at = _parse_time(receipt.get("audited_at"))
        if audited_at is None:
            findings.append(f"{label}_receipt_audited_at_invalid")
        elif (audited_at - now).total_seconds() > 60:
            findings.append(f"{label}_receipt_audited_in_future")
        try:
            if normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy(
                    receipt.get("policy")) != receipt.get("policy"):
                findings.append(
                    f"{label}_receipt_policy_not_normalized")
        except (ValueError, OverflowError, RecursionError, MemoryError):
            findings.append(f"{label}_receipt_policy_invalid")
        delivery = receipt.get("delivery") \
            if isinstance(receipt.get("delivery"), dict) else {}
        state = delivery.get("state")
        if state not in DELIVERY_STATES:
            findings.append(
                f"{label}_receipt_state_outside_closed_vocab")
        if delivery.get("delivery_proven") is not False:
            findings.append(
                f"{label}_receipt_delivery_proven_claimed")
        if receipt.get("deleted") is not False \
                or receipt.get("sent") is not False \
                or receipt.get("external_send") is not False:
            findings.append(f"{label}_receipt_send_claimed")
        if receipt.get("live_allowed") is not False:
            findings.append(f"{label}_receipt_live_allowed_claimed")
        if receipt.get("promotion_authorized") is not False:
            findings.append(f"{label}_receipt_promotion_claimed")
        body = {k: v for k, v in receipt.items()
                if k != "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"}
        declared = receipt.get("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash")
        if not _is_digest(declared) or declared != _hash(body):
            findings.append(f"{label}_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash_mismatch")
        if findings:
            inconsistent += findings
            continue
        if dedupe_key is not None \
                and receipt.get("dedupe_key") == dedupe_key:
            matching.append({
                "audited_at": audited_at,
                "state": state,
                "status": receipt.get("status"),
                "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash": declared,
            })
    matching.sort(key=lambda item: item["audited_at"])
    return sorted(set(inconsistent)), matching


def _cooldown(prior_matching, now, policy):
    """Newest matching prior inside cooldown, or None."""
    if not prior_matching or policy["cooldown_seconds"] == 0:
        return None
    newest = prior_matching[-1]
    age = (now - newest["audited_at"]).total_seconds()
    if 0 <= age < policy["cooldown_seconds"]:
        return newest
    return None


def _record_findings(label, record, *, summary, dedupe_key,
                     watched_at, now, policy,
                     seen_record_hashes, seen_provider):
    findings = []
    scan: list[str] = []
    _scan_index(record, label, 0, [0], scan)
    findings += _collapse_scan(scan, label)
    if set(record) != _RECORD_KEYS:
        findings.append(f"{label}_keys_mismatch")
    if record.get("schema") != RECORD_SCHEMA:
        findings.append(f"{label}_schema_mismatch")
    if record.get("watch_hash") != summary["watch_hash"]:
        findings.append(f"{label}_watch_hash_mismatch")
    if record.get("current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash") != \
            summary["current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"]:
        findings.append(
            f"{label}_current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash_mismatch")
    if record.get("dedupe_key") != dedupe_key:
        findings.append(f"{label}_dedupe_key_mismatch")
    if record.get("fingerprint") != summary["fingerprint"]:
        findings.append(f"{label}_fingerprint_mismatch")
    if record.get("recommended_action") != \
            summary["recommended_action"]:
        findings.append(f"{label}_recommended_action_mismatch")
    if record.get("primary_event") != summary["primary_event"]:
        findings.append(f"{label}_primary_event_mismatch")
    index = record.get("attempt_index")
    if not isinstance(index, int) or isinstance(index, bool) \
            or not 1 <= index <= policy["max_attempts"]:
        findings.append(f"{label}_attempt_index_out_of_range")
    channel = record.get("channel")
    source = record.get("transport_source")
    if channel not in CHANNELS:
        findings.append(f"{label}_channel_outside_closed_vocab")
    if source not in TRANSPORT_SOURCES:
        findings.append(
            f"{label}_transport_source_outside_closed_vocab")
    if channel in CHANNELS and source in TRANSPORT_SOURCES \
            and (channel == "fixture") != (source == "fixture"):
        findings.append(f"{label}_fixture_channel_source_disagree")
    if record.get("outcome") not in OUTCOMES:
        findings.append(f"{label}_outcome_outside_closed_vocab")
    if not _is_digest(record.get("sender_digest")):
        findings.append(f"{label}_sender_must_be_digest")
    provider = record.get("provider_message_digest")
    if provider is not None and not _is_digest(provider):
        findings.append(
            f"{label}_provider_message_must_be_digest")
    if not isinstance(record.get("sender_return_valid"), bool):
        findings.append(f"{label}_sender_return_valid_not_bool")
    attempted = _parse_time(record.get("attempted_at"))
    if attempted is None:
        findings.append(f"{label}_attempted_at_invalid")
    else:
        if watched_at is not None and attempted < watched_at:
            findings.append(f"{label}_attempted_before_watch")
        if watched_at is not None and (
                attempted - watched_at).total_seconds() > \
                policy["max_watch_age_seconds"]:
            findings.append(f"{label}_attempt_on_stale_watch")
        if (attempted - now).total_seconds() > 60:
            findings.append(f"{label}_attempted_in_future")
    if record.get("deleted") is not False:
        findings.append(f"{label}_deleted_claimed")
    if record.get("delivery_proven") is not False:
        findings.append(f"{label}_delivery_proven_claimed")
    if record.get("live_allowed") is not False:
        findings.append(f"{label}_live_allowed_claimed")
    if record.get("promotion_authorized") is not False:
        findings.append(f"{label}_promotion_claimed")
    body = {k: v for k, v in record.items()
            if k != "record_hash"}
    if not _is_digest(record.get("record_hash")) \
            or record["record_hash"] != _hash(body):
        findings.append(f"{label}_hash_mismatch")
    record_hash = record.get("record_hash")
    if isinstance(record_hash, str):
        if record_hash in seen_record_hashes:
            findings.append(f"{label}_duplicate_record_hash")
        seen_record_hashes.add(record_hash)
    if isinstance(provider, str) and _is_digest(provider):
        if provider in seen_provider:
            findings.append(
                f"{label}_duplicate_provider_message_digest")
        seen_provider.add(provider)
    return findings


def _record_entry(record):
    """Full hash-bound record, sealed into the receipt.

    Entries are the complete declared records so a receipt is
    a self-contained evidence bundle a verify can recompute
    from; supplying external records at verify cross-checks
    them exact instead.
    """
    return dict(record)

def audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
        watch_receipt, delivery_records=None,
        acknowledgements=None, prior_receipts=None, *,
        authorize=False, now=None, policy=None,
        identity_key=None) -> dict:
    """Audit declared audit-watch escalation delivery/ack evidence.

    Pure and read-only: nothing is sent, paged, acknowledged,
    or deleted.  ``authorize`` must be a strict bool; records
    presented without authorization, inside a dedupe cooldown,
    on a stale watch, or when no escalation was recommended
    are inconsistent by name, never delivered.  An invalid
    policy or non-bool ``authorize`` raises ``ValueError``.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not isinstance(authorize, bool):
        raise ValueError("authorize_must_be_strict_bool")
    if identity_key is not None \
            and not isinstance(identity_key, str):
        raise ValueError("identity_key_must_be_string_or_null")
    policy = normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy(policy)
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

    watch_findings, summary = _watch_summary(watch_receipt, now)
    inconsistent += watch_findings
    watched_at = _parse_time(summary["watched_at"])
    dedupe_key = dedupe_key_for(summary) \
        if summary["hash_verified"] else None
    required = summary["hash_verified"] and \
        summary["recommended_action"] in _REQUIRED_ACTIONS
    stale = required and watched_at is not None and \
        (now - watched_at).total_seconds() > \
        policy["max_watch_age_seconds"]

    prior_findings, prior_matching = _prior_summaries(
        prior_receipts, dedupe_key, now)
    inconsistent += prior_findings
    cooldown_prior = _cooldown(prior_matching, now, policy) \
        if required else None
    cooldown_until = None
    if cooldown_prior is not None:
        cooldown_until = _iso(
            cooldown_prior["audited_at"]
            + timedelta(seconds=policy["cooldown_seconds"]))

    if delivery_records is None:
        delivery_records = []
    if not isinstance(delivery_records, (list, tuple)):
        inconsistent.append("delivery_records_not_list")
        delivery_records = []
    if len(delivery_records) > _MAX_RECORDS:
        inconsistent.append("delivery_records_too_many")
        delivery_records = list(delivery_records)[:_MAX_RECORDS]
    valid_records = []
    seen_hashes: set = set()
    seen_provider: set = set()
    for position, record in enumerate(delivery_records):
        label = f"delivery_{position}"
        if not isinstance(record, dict):
            inconsistent.append(f"{label}_not_object")
            continue
        findings = _record_findings(
            label, record, summary=summary,
            dedupe_key=dedupe_key, watched_at=watched_at,
            now=now, policy=policy,
            seen_record_hashes=seen_hashes,
            seen_provider=seen_provider)
        if findings:
            inconsistent += findings
        else:
            valid_records.append(record)
    valid_records.sort(key=lambda r: r["attempt_index"])
    indices = [r["attempt_index"] for r in valid_records]
    if indices != list(range(1, len(indices) + 1)):
        inconsistent.append("attempt_indices_not_sequential")
    owner_records = [r for r in valid_records
                     if r["transport_source"] == "owner_declared"]
    fixture_records = [r for r in valid_records
                       if r["channel"] == "fixture"]
    delivered = [r for r in owner_records
                 if r["outcome"] == "delivered"]
    accepted = [r for r in owner_records
                if r["outcome"] == "accepted"]
    failed = [r for r in owner_records
              if r["outcome"] in ("failed", "bounced",
                                  "unknown")]
    if delivered and any(
            r["attempt_index"] > delivered[0]["attempt_index"]
            for r in valid_records):
        inconsistent.append("attempt_after_delivered")
    if len(valid_records) > policy["max_attempts"]:
        inconsistent.append("attempts_exceed_max_attempts")

    # --- State: suppression/authorization/staleness first;
    # forged or unauthorized evidence never reads delivered.
    state = "inconsistent"
    next_retry_at = None
    if watch_findings:
        reasons.append("watch_receipt_unverified_no_delivery")
        owed.append("hash_verified_watch_receipt")
    elif not required:
        if delivery_records:
            inconsistent.append(
                "delivery_sent_when_not_required")
            reasons.append("no_escalation_was_recommended")
        else:
            state = "not_required"
            reasons.append("no_escalation_recommended")
            if summary["status"] != "complete":
                blocked.append("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_not_complete_not_escalated")
                owed.append("owner_escalation_decision")
    elif not authorize:
        if delivery_records:
            inconsistent.append(
                "delivery_without_authorization")
            reasons.append("authorize_was_not_true")
        else:
            state = "unauthorized_not_sent"
            blocked.append("delivery_not_authorized")
            owed.append("owner_authorization_to_send_escalation")
            reasons.append("authorize_was_not_true")
    elif cooldown_prior is not None:
        if delivery_records:
            inconsistent.append("delivery_during_cooldown")
            reasons.append("duplicate_send_inside_cooldown")
        elif cooldown_prior["state"] in (
                "delivered_declared", "accepted_unconfirmed"):
            state = "suppressed_cooldown"
            warnings.append("duplicate_escalation_suppressed")
            reasons.append("same_dedupe_key_inside_cooldown")
        elif cooldown_prior["state"] == "dead_letter":
            state = "suppressed_cooldown"
            blocked.append("dead_letter_inside_cooldown")
            owed.append("manual_owner_transport_action")
            reasons.append("prior_dead_letter_inside_cooldown")
        else:
            state = "suppressed_cooldown"
            blocked.append("prior_delivery_inside_cooldown")
            owed.append("owner_transport_retry_after_cooldown")
            reasons.append("same_dedupe_key_inside_cooldown")
    elif stale and not delivery_records:
        state = "stale_watch_not_sent"
        blocked.append("watch_receipt_stale")
        owed.append("fresh_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch")
        reasons.append("watch_older_than_sealed_age_bound")
    elif delivered:
        state = "delivered_declared"
        reasons.append("owner_transport_declared_delivered")
        if failed:
            warnings.append("delivered_after_dead_letters")
    elif accepted:
        state = "accepted_unconfirmed"
        reasons.append("owner_transport_accepted_unconfirmed")
        if not policy["allow_accepted_as_delivered"]:
            blocked.append("delivery_accepted_unconfirmed")
            owed.append("owner_transport_delivery_confirmation")
    elif fixture_records and not owner_records:
        state = "fixture_only"
        blocked.append("fixture_delivery_is_not_live_delivery")
        owed.append("owner_transport_delivery")
        reasons.append("fixture_delivery_is_not_live_delivery")
    elif failed:
        if len(valid_records) >= policy["max_attempts"]:
            state = "dead_letter"
            blocked.append("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_escalation_dead_letter")
            owed.append("manual_owner_transport_action")
            reasons.append("bounded_retries_exhausted")
        else:
            state = "failed_retry_owed"
            blocked.append("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_escalation_delivery_failed")
            owed.append("owner_transport_retry")
            reasons.append("attempt_failed_retry_bounded")
            last = max(_parse_time(r["attempted_at"])
                       for r in valid_records)
            backoff = policy["retry_backoff_seconds"] * (
                2 ** (len(valid_records) - 1))
            next_retry_at = _iso(
                last + timedelta(seconds=min(backoff, 86400)))
    elif not delivery_records:
        state = "undelivered"
        blocked.append("required_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_escalation_undelivered")
        owed.append("owner_transport_delivery")
        reasons.append("escalation_recommended_not_delivered")
    first_delivered_at = None
    delivery_delay = None
    if delivered:
        first = min(_parse_time(r["attempted_at"])
                    for r in delivered)
        first_delivered_at = _iso(first)
        if watched_at is not None:
            delivery_delay = int(
                (first - watched_at).total_seconds())
            if delivery_delay > \
                    policy["max_delivery_delay_seconds"]:
                warnings.append("delivery_exceeded_sla")
                reasons.append("delivered_late")

    # --- Acknowledgements: ack is not fixed, ever. ---
    if acknowledgements is None:
        acknowledgements = []
    if not isinstance(acknowledgements, (list, tuple)):
        inconsistent.append("acknowledgements_not_list")
        acknowledgements = []
    if len(acknowledgements) > _MAX_RECORDS:
        inconsistent.append("acknowledgements_too_many")
        acknowledgements = list(acknowledgements)[:_MAX_RECORDS]
    ack_summary = {
        "present": False, "active": False, "expired": False,
        "actor_digest": None, "acked_at": None,
        "expires_at": None, "ack_delay_seconds": None,
        "condition_fixed": False, "ack_is_not_fixed": True,
    }
    earliest_ack = None
    for position, ack in enumerate(acknowledgements):
        label = f"ack_{position}"
        if not isinstance(ack, dict) or set(ack) != _ACK_KEYS:
            inconsistent.append(f"{label}_keys_mismatch")
            continue
        scan: list[str] = []
        _scan_index(ack, label, 0, [0], scan)
        ack_findings = _collapse_scan(scan, label)
        if not _is_digest(ack.get("dedupe_key")):
            ack_findings.append(f"{label}_dedupe_key_invalid")
        if not _is_digest(ack.get("actor_digest")):
            ack_findings.append(f"{label}_actor_must_be_digest")
        acked = _parse_time(ack.get("acked_at"))
        expires = _parse_time(ack.get("expires_at"))
        if acked is None or expires is None:
            ack_findings.append(f"{label}_time_invalid")
        else:
            if expires <= acked:
                ack_findings.append(
                    f"{label}_expires_not_after_acked")
            if (expires - acked).total_seconds() > \
                    policy["ack_max_seconds"]:
                ack_findings.append(
                    f"{label}_duration_exceeds_max")
            if (acked - now).total_seconds() > 60:
                ack_findings.append(f"{label}_acked_in_future")
            if watched_at is not None and acked < watched_at:
                ack_findings.append(f"{label}_before_watch")
        if ack_findings:
            inconsistent += ack_findings
            continue
        if ack["dedupe_key"] != dedupe_key:
            warnings.append(
                "acknowledgement_dedupe_mismatch_ignored")
            continue
        ack_summary["present"] = True
        if earliest_ack is None or acked < earliest_ack[0]:
            earliest_ack = (acked, expires, ack)
        if acked <= now < expires:
            ack_summary.update({
                "active": True,
                "actor_digest": ack["actor_digest"],
                "acked_at": _iso(acked),
                "expires_at": _iso(expires)})
        elif expires <= now:
            ack_summary["expired"] = True
    ack_anchor = None
    if delivered:
        ack_anchor = min(_parse_time(r["attempted_at"])
                         for r in delivered)
    elif state == "suppressed_cooldown" \
            and cooldown_prior is not None \
            and cooldown_prior["state"] == "delivered_declared":
        ack_anchor = cooldown_prior["audited_at"]
    if earliest_ack is not None and ack_anchor is not None:
        ack_summary["ack_delay_seconds"] = int(
            (earliest_ack[0] - ack_anchor).total_seconds())
        if not ack_summary["active"]:
            ack_summary["acked_at"] = _iso(earliest_ack[0])
            ack_summary["expires_at"] = _iso(earliest_ack[1])
            ack_summary["actor_digest"] = \
                earliest_ack[2]["actor_digest"]
    if ack_summary["present"] and required \
            and ack_anchor is None:
        inconsistent.append("acknowledgement_without_delivery")
        reasons.append("cannot_ack_undelivered_escalation")
        state = "inconsistent"
    if ack_summary["active"] and required:
        warnings.append("acknowledgement_is_not_recovery")
        owed.append("fresh_health_score_to_prove_recovery")
        reasons.append("acknowledgement_is_not_recovery")
    if ack_summary["expired"] and not ack_summary["active"] \
            and state == "delivered_declared":
        warnings.append("acknowledgement_expired")

    # --- Suppression is not delivery; dedupe rotation named.
    if summary.get("suppression_repeat") and required:
        warnings.append("suppression_repeat_is_not_delivery")
        owed.append("owner_review_suppression_repeat")
        reasons.append(
            "cooldown_suppression_repeated_masks_delivery")
        if state == "suppressed_cooldown":
            blocked.append(
                "suppression_repeat_requires_owner_review")
    if summary.get("dedupe_changed") is True:
        warnings.append("dedupe_key_changed_same_fingerprint")
        reasons.append(
            "dedupe_rotation_is_not_a_new_condition")
    if summary.get("dead_letter_growth_present") is True \
            and required:
        warnings.append("dead_letter_growth_is_not_delivery")
        owed.append("owner_review_dead_letter_growth")
        reasons.append(
            "dead_letter_growth_masks_delivery")
        if state == "suppressed_cooldown":
            blocked.append(
                "dead_letter_growth_requires_owner_review")

    # --- Page/escalate ack SLA, sealed. ---
    ack_sla = None
    if required and summary["recommended_action"] == "page_owner":
        ack_sla = policy["page_ack_sla_seconds"]
    elif required and policy["require_ack_for_escalate"]:
        ack_sla = policy["escalate_ack_sla_seconds"]
    if ack_sla is not None and ack_anchor is not None:
        delay = ack_summary["ack_delay_seconds"]
        if delay is not None and delay > ack_sla:
            warnings.append("acknowledgement_exceeded_sla")
            reasons.append("acked_late")
        elif delay is None and \
                (now - ack_anchor).total_seconds() > ack_sla:
            blocked.append("acknowledgement_overdue")
            owed.append("owner_acknowledgement")
            reasons.append("page_unacknowledged_past_sla")

    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
    if locals().get("action") in ("suppressed_duplicate", "acknowledged_suppressed", "suppressed_cooldown") or locals().get("state") in ("suppressed_cooldown", "suppressed_duplicate"):
        owed.append("suppression_authentication")
    warnings += ["owed_outstanding"] if owed else []
    warnings = sorted(set(warnings))
    if inconsistent:
        status = "inconsistent"
        if required and state not in (
                "inconsistent", "unauthorized_not_sent",
                "suppressed_cooldown", "stale_watch_not_sent"):
            # Forged/invalid evidence never reads delivered.
            state = "inconsistent"
    elif blocked:
        status = "blocked"
    else:
        status = "complete"
    receipt = {
        "schema": SCHEMA,
        "status": status,
        "ok": status == "complete",
        "audited_at": _iso(now),
        "policy": policy,
        "identity_key_present": isinstance(identity_key, str) and len(identity_key.encode()) >= 32,
        "watch": summary,
        "dedupe_key": dedupe_key,
        "delivery": {
            "required": required,
            "authorized": authorize,
            "state": state,
            "trust": "hash_bound_declared_not_proven",
            "delivery_proven": False,
            "declared_delivery": bool(delivered),
            "record_count": len(delivery_records),
            "valid_record_count": len(valid_records),
            "fixture_record_count": len(fixture_records),
            "delivered_count": len(delivered),
            "accepted_count": len(accepted),
            "failed_count": len(failed),
            "dead_letter_count": len(failed),
            "attempt_count": len(valid_records),
            "max_attempts": policy["max_attempts"],
            "next_retry_at": next_retry_at,
            "cooldown_until": cooldown_until,
            "first_delivered_at": first_delivered_at,
            "delivery_delay_seconds": delivery_delay,
            "entries": [_record_entry(r)
                        for r in valid_records],
        },
        "acknowledgement": ack_summary,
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
            "refusal": ("terminal_health_alert_delivery_"
                        "watch_delivery_watch_delivery_watch_delivery_watch_delivery_"
                        "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_never_sends_externally"),
        },
        "claim_scope": CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"] = _hash(receipt)
    return receipt


def deliver_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch(
        watch_receipt, sender=None, *, authorize=False,
        channel="owner_chat", sender_digest=None,
        transport_source="owner_declared",
        acknowledgements=None, prior_receipts=None,
        now=None, policy=None, identity_key=None) -> dict:
    """Dispatch an audit-watch escalation via an
    injected sender, then audit.

    The sender is owner code, called only when the watch is
    hash-verified, recommends escalate/page, ``authorize`` is
    strict ``True``, the watch is inside its sealed age bound,
    and no dedupe cooldown suppresses it.  Payloads carry
    digests and closed-vocabulary fields only.  Each return
    must be exactly ``{"outcome", "provider_message_digest"}``;
    a raise becomes a failed attempt and a malformed return an
    unknown attempt, exception/return text never echoed.
    Retries stop on delivered/accepted/fixture and are bounded
    by ``max_attempts``; exhaustion audits as ``dead_letter``.
    With no sender, a required escalation audits undelivered --
    this organ contains no transport of its own.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not isinstance(authorize, bool):
        raise ValueError("authorize_must_be_strict_bool")
    policy = normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy(policy)
    watch_findings, summary = _watch_summary(watch_receipt, now)
    required = not watch_findings and \
        summary["recommended_action"] in _REQUIRED_ACTIONS
    watched_at = _parse_time(summary["watched_at"])
    stale = required and watched_at is not None and \
        (now - watched_at).total_seconds() > \
        policy["max_watch_age_seconds"]
    dedupe_key = dedupe_key_for(summary) \
        if summary["hash_verified"] else None
    _, prior_matching = _prior_summaries(
        prior_receipts, dedupe_key, now)
    cooldown_prior = _cooldown(prior_matching, now, policy) \
        if required else None
    records = []
    if required and authorize and not stale \
            and cooldown_prior is None and sender is not None:
        if not callable(sender):
            raise ValueError("sender_must_be_injected_callable")
        if not _is_digest(sender_digest):
            raise ValueError("sender_must_be_digest")
        if channel not in CHANNELS:
            raise ValueError("channel_outside_closed_vocab")
        if transport_source not in TRANSPORT_SOURCES:
            raise ValueError(
                "transport_source_outside_closed_vocab")
        if (channel == "fixture") != \
                (transport_source == "fixture"):
            raise ValueError(
                "fixture_channel_and_source_must_agree")
        for attempt in range(1, policy["max_attempts"] + 1):
            payload = {
                "schema": RECORD_SCHEMA,
                "watch_hash": summary["watch_hash"],
                "dedupe_key": dedupe_key,
                "fingerprint": summary["fingerprint"],
                "recommended_action":
                    summary["recommended_action"],
                "primary_event": summary["primary_event"],
                "events": summary["events"],
                "escalation_level": summary["escalation_level"],
                "comparable": summary["comparable"],
                "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash":
                    summary["current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"],
                "current_delivery_state":
                    summary["current_delivery_state"],
                "watched_at": summary["watched_at"],
                "attempt_index": attempt,
            }
            payload["payload_digest"] = _hash(payload)
            outcome = "unknown"
            provider_digest = None
            return_valid = True
            try:
                result = sender(payload)
            except Exception:
                outcome = "failed"
                return_valid = False
            else:
                if isinstance(result, dict) and set(result) == {
                        "outcome", "provider_message_digest"} \
                        and result.get("outcome") in OUTCOMES \
                        and (result.get(
                            "provider_message_digest") is None
                             or _is_digest(result[
                                 "provider_message_digest"])):
                    outcome = result["outcome"]
                    provider_digest = result[
                        "provider_message_digest"]
                else:
                    return_valid = False
            records.append(build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record(
                watch_receipt, channel=channel,
                sender_digest=sender_digest, outcome=outcome,
                attempted_at=now, attempt_index=attempt,
                provider_message_digest=provider_digest,
                transport_source=transport_source,
                sender_return_valid=return_valid))
            if outcome in ("delivered", "accepted") \
                    or channel == "fixture":
                break
    return audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
        watch_receipt, records, acknowledgements,
        prior_receipts, authorize=authorize, now=now,
        policy=policy, identity_key=identity_key)


def verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
        receipt, watch_receipt, delivery_records=None,
        acknowledgements=None, prior_receipts=None, *,
        authorize=None, now=None, policy=None,
        identity_key=None) -> dict:
    """Recompute an audit-watch delivery receipt;
    compare exact.

    Recomputation happens at the receipt's own ``audited_at``
    under its sealed policy and sealed authorization (a caller
    ``policy``/``authorize`` pin that differs is a mismatch, so
    attempts/cooldown/SLA cannot be loosened after the fact).
    A forged delivered/suppressed/not-required state, a hidden
    dead letter or overdue ack, and deleted/sent/live/
    promotion/condition-fixed claims are inconsistent by name.
    An authentic blocked or inconsistent receipt verifies as
    exactly that.
    """
    inconsistent: list[str] = []
    if not isinstance(receipt, dict):
        inconsistent.append("receipt_not_object")
        receipt = {}
    scan: list[str] = []
    _scan_index(receipt, "receipt", 0, [0], scan)
    inconsistent += _collapse_scan(scan, "receipt")
    if set(receipt) != _RECEIPT_KEYS:
        inconsistent.append("receipt_keys_mismatch")
    if receipt.get("schema") != SCHEMA:
        inconsistent.append("receipt_schema_mismatch")
    if receipt.get("status") not in STATUSES:
        inconsistent.append(
            "receipt_status_outside_closed_vocab")
    delivery = receipt.get("delivery") \
        if isinstance(receipt.get("delivery"), dict) else {}
    state = delivery.get("state")
    if state not in DELIVERY_STATES:
        inconsistent.append(
            "receipt_state_outside_closed_vocab")
    if delivery.get("delivery_proven") is not False:
        inconsistent.append("receipt_delivery_proven_claimed")
    ack = receipt.get("acknowledgement") \
        if isinstance(receipt.get("acknowledgement"), dict) \
        else {}
    if ack.get("condition_fixed") is not False:
        inconsistent.append("receipt_condition_fixed_claimed")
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
            if k != "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"}
    if not _is_digest(receipt.get("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash")) \
            or receipt["watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"] != _hash(body):
        inconsistent.append("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash_mismatch")

    audited_at = _parse_time(receipt.get("audited_at"))
    recomputed = None
    if audited_at is None:
        inconsistent.append("receipt_audited_at_invalid")
    else:
        if now is not None:
            if now.tzinfo is None:
                raise ValueError("now must be timezone-aware")
            if (audited_at - now).total_seconds() > 60:
                inconsistent.append("receipt_audited_in_future")
        sealed_authorize = delivery.get("authorized")
        if not isinstance(sealed_authorize, bool):
            inconsistent.append(
                "receipt_authorized_not_strict_bool")
            sealed_authorize = False
        if authorize is not None:
            if not isinstance(authorize, bool):
                raise ValueError(
                    "authorize_must_be_strict_bool")
            if authorize != sealed_authorize:
                inconsistent.append(
                    "receipt_authorize_differs_from_sealed")
        try:
            sealed = normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy(
                receipt.get("policy"))
            if sealed != receipt.get("policy"):
                inconsistent.append(
                    "receipt_policy_not_normalized")
            if policy is not None and \
                    normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy(policy) \
                    != sealed:
                inconsistent.append(
                    "receipt_policy_differs_from_sealed")
            records = delivery_records
            if records is None:
                entries = delivery.get("entries")
                records = entries if isinstance(
                    entries, list) else []
            recomputed = \
                audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
                    watch_receipt, records,
                    acknowledgements, prior_receipts,
                    authorize=sealed_authorize, now=audited_at,
                    policy=sealed, identity_key=identity_key)
        except (ValueError, OverflowError, RecursionError, MemoryError) as exc:
            inconsistent.append(f"receipt_policy_invalid")
    blocked: list[str] = []
    if recomputed is not None:
        for key in sorted(_RECEIPT_KEYS
                          - {"watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"}):
            if receipt.get(key) != recomputed[key]:
                inconsistent.append(f"receipt_{key}_mismatch")
        recomputed_state = recomputed["delivery"]["state"]
        if state in ("delivered_declared",
                     "suppressed_cooldown", "not_required") \
                and state != recomputed_state:
            inconsistent.append(f"state_forged_{state}")
        if recomputed_state in ("dead_letter", "fixture_only",
                                "undelivered") \
                and state != recomputed_state:
            inconsistent.append(
                f"state_hidden_{recomputed_state}")
        if "acknowledgement_overdue" in \
                recomputed["blocked_findings"] and \
                "acknowledgement_overdue" not in \
                (receipt.get("blocked_findings") or []):
            inconsistent.append(
                "finding_hidden_acknowledgement_overdue")
        if "suppression_repeat_requires_owner_review" in \
                recomputed["blocked_findings"] and \
                "suppression_repeat_requires_owner_review" \
                not in (receipt.get("blocked_findings") or []):
            inconsistent.append(
                "finding_hidden_suppression_repeat")
        if "dead_letter_growth_requires_owner_review" in \
                recomputed["blocked_findings"] and \
                "dead_letter_growth_requires_owner_review" \
                not in (receipt.get("blocked_findings") or []):
            inconsistent.append(
                "finding_hidden_dead_letter_growth")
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
        "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash": receipt.get("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash")
        if isinstance(receipt.get("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"), str)
        else None,
        "recomputed_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash":
            recomputed["watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"]
            if recomputed else None,
        "receipt_status": recomputed["status"]
        if recomputed else None,
        "state": recomputed["delivery"]["state"]
        if recomputed else None,
        "dedupe_key": recomputed["dedupe_key"]
        if recomputed else None,
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "deleted": False,
        "sent": False,
        "external_send": False,
        "condition_fixed": False,
        "delivery_proven": False,
        "claim_scope": CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    verdict["verdict_hash"] = _hash(verdict)
    return verdict
