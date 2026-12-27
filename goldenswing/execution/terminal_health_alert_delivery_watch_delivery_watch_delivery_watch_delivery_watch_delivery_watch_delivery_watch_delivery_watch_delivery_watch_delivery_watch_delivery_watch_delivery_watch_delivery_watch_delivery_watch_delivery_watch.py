"""Terminal health alert delivery audit-watch escalation delivery audit-watch.

The audit-watch escalation delivery organ (PR #49) audits
one audit-watch escalation delivery/ack decision:
hash-verified audit-watch receipt, owner-injected sender
only under strict-bool authorization, dedupe/cooldown,
bounded retry/dead-letter, page-ack SLA, fixture is not
live, ack is not fixed, and a ``suppression_repeat`` watch
owes owner review with any further cooldown suppression
blocked.  This organ watches *successive* such delivery
audit receipts: given the current receipt and the previous
receipt, what changed, is a retry or a page acknowledgement
now overdue, is cooldown suppression repeating so it masks
an undelivered escalation, and does the change itself owe a
further escalation recommendation?

It is read-only over receipts.  There is no send, notify,
page, ack, retry, delete, rotate, or rewrite path here at
all -- an escalation is a named recommendation in a
hash-bound watch receipt, never an action, and the retry it
names is owed to the owner scheduler, never slept on or
performed.  ``sent`` / ``external_send`` / ``deleted`` are
always False, as are ``live_allowed`` /
``promotion_authorized`` / ``delivery_proven`` /
``condition_fixed``.  This organ has no sender, injected or
otherwise; the only dispatch seam in the chain remains the
delivery organ's owner-injected sender under strict-bool
``authorize=True``, dedupe/cooldown, and bounded retry.

Trust, stated exactly:

- Both receipts are **hash-verified, never trusted**: exact
  keys (receipt, watch summary incl. comparable/current
  watch-delivery-watch-delivery-watch-delivery-
  watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery binding and the bound
  ``suppression_repeat`` / ``dedupe_changed`` signals,
  delivery, acknowledgement), schema, closed
  state/action/event vocabularies, count and finding
  consistency, sealed delivery policy,
  deleted/sent/delivery-proven/condition-fixed/live/
  promotion claims, and the
  ``watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash``
  recomputation are checked for the current *and* the
  previous receipt.  A tampered previous receipt is
  inconsistent by name and no diff is computed against it:
  a forged baseline cannot manufacture a recovery, hide a
  dead-letter growth, or launder an overdue ack or a
  repeating suppression.  The bound ``suppression_repeat``
  flag must agree with the bound watch events; a forged
  flag that hides the repeat is inconsistent, not quiet.
- Hash-verified is not recomputation-verified and not
  authenticity: this organ does not re-derive the delivery
  audit from the watch receipt (that is the delivery
  organ's verify), and unkeyed hashes mean a forged
  live-shaped receipt can watch clean -- tested explicitly.
  Unkeyed sha256 is consistency, not authenticity.  The
  watch proves change consistency over the receipts
  presented, nothing more; declared delivery is never
  proven delivery and never proof a human saw anything.
- **Fixture is not live, still.**  A current receipt in
  ``fixture_only`` state (or carrying the fixture-is-not-live
  finding) raises ``fixture_as_live`` however it compares to
  the previous receipt; fixture records never count as
  delivery in any metric here, and fixture-count growth is
  bound as its own metric.
- **Ack is not fixed, still.**  ``condition_fixed`` is
  always False; an appearing ack is named as not recovery
  and owes a fresh health score, a disappearing ack is an
  ``ack_rate_drop``, and a page ack still overdue in the
  current receipt is ``ack_overdue`` -- named, not forgiven
  because time passed.
- Dead letters are the valid owner-transport failed/bounced/
  unknown count (``failed_count`` == ``dead_letter_count``);
  growth at or past the sealed threshold is an event even
  if a later attempt delivered, and a current ``dead_letter``
  state owes manual owner transport action however it
  compares.  A ``failed_retry_owed`` receipt whose sealed
  ``next_retry_at`` is past by more than the sealed grace
  is ``retry_overdue``: bounded retry is a promise with a
  time on it, and this watch is where a missed promise is
  named instead of silently ageing.
- **Bound dead-letter growth is present-or-null.**
  ``watch_dead_letter_growth_present`` is bound in the
  current/previous summaries and metrics exactly as the
  delivery receipt's embedded watch summary carries it:
  True/False only with a comparable dead-letter delta,
  null when there is none, never zero-filled; a malformed
  non-bool/non-null value, or a value disagreeing with the
  bound watch events, is inconsistent by name.  True on
  the current receipt owes owner review by name even on a
  baseline watch with no comparable previous receipt.
- **Suppression is not delivery.**  Two comparable
  successive receipts both in ``suppressed_cooldown`` for
  the same fingerprint raise ``suppression_repeat``, and so
  does a current receipt carrying the delivery organ's
  ``suppression_repeat_requires_owner_review`` block: a
  cooldown that keeps suppressing is masking whether the
  escalation ever landed, so it escalates for owner review
  instead of reading as quiet.  A delivered current receipt
  whose bound watch was a ``suppression_repeat`` still owes
  owner review by name -- delivering this layer does not
  retroactively deliver the suppressed one.  A dedupe-key
  change under an unchanged fingerprint, whether bound in
  the watch summary or across successive receipts, is
  warned by name; it never silently re-baselines.
- Dedupe identity is carried, not re-decided: summaries
  bind ``dedupe_key`` and condition ``fingerprint`` as
  digests only.  A fingerprint change resets to ``baseline``
  (a new condition is not a diff of the old one) unless
  policy forbids it, when it is inconsistent.  No raw
  login, server, address, or message body can enter a
  summary: findings are sanitized to the delivery organ's
  closed vocabulary and scan findings collapse to classes.

Closed event vocabulary: ``baseline`` (no comparable
previous receipt), ``no_change`` (no watch threshold
crossed and no finding change), ``new_finding``,
``finding_resolved``, ``dead_letter_growth``,
``ack_rate_drop``, ``ack_overdue``, ``retry_overdue``,
``fixture_as_live``, ``suppression_repeat``, ``recovered``
(previous not complete, current complete), ``rung_down``
(status, delivery state, recommended action, or escalation
level worsened, or the current receipt is stale past the
sealed bound).  Thresholds are sealed: the normalized
policy is bound into the watch receipt hash, and ``verify``
recomputes exact under the receipt's own policy unless the
caller pins one, in which case any difference is a mismatch
-- thresholds cannot be quietly loosened after the fact.
``ok`` means no further escalation is owed by the change
and the current audit is complete, not that the terminal
is healthy, not that delivery was proven, and not that any
condition is fixed; forecast stays blocked, and evidence is
never promotion or live.  Live proof is the real Windows
host run, demo first, bundles and receipts kept.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_health import STATUSES
from goldenswing.execution.terminal_health_alert_delivery_watch import (
    RECOMMENDED_ACTIONS, _collapse_scan)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery import (
    DELIVERY_STATES)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch import (
    EVENTS as WATCH_EVENTS)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery import (
    SCHEMA as WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_SCHEMA,
    normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy)
from goldenswing.execution.terminal_health_alert_delivery import (
    rotation_finding_class)
from goldenswing.execution.terminal_snapshot_archive import (
    _scan_index)

SCHEMA = ("goldenswing-terminal-health-alert-delivery-"
          "watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch/1")
VERIFY_SCHEMA = ("goldenswing-terminal-health-alert-delivery-"
                 "watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-verify/1")
EVENTS = (
    "baseline", "no_change", "new_finding",
    "finding_resolved", "dead_letter_growth",
    "ack_rate_drop", "ack_overdue", "retry_overdue",
    "fixture_as_live", "suppression_repeat", "recovered",
    "rung_down")
_ESCALATING_EVENTS = (
    "new_finding", "dead_letter_growth", "ack_rate_drop",
    "ack_overdue", "retry_overdue", "fixture_as_live",
    "suppression_repeat", "rung_down")
_STATUS_RANK = {"complete": 0, "blocked": 1,
                "inconsistent": 2}
_STATE_RANK = {
    "not_required": 0, "suppressed_cooldown": 0,
    "delivered_declared": 0, "accepted_unconfirmed": 1,
    "unauthorized_not_sent": 2, "stale_watch_not_sent": 2,
    "fixture_only": 2, "undelivered": 2,
    "failed_retry_owed": 2, "dead_letter": 3,
    "inconsistent": 4}
_ACTION_RANK = {name: rank for rank, name in
                enumerate(RECOMMENDED_ACTIONS)}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_FINDING = re.compile(r"^[a-z0-9_:\[\].-]{1,256}$")
_POLICY_DEFAULTS = {
    "dead_letter_growth_threshold": 1,
    "dead_letter_page_threshold": 3,
    "ack_rate_drop_threshold_bps": 5000,
    "max_current_age_seconds": 86400,
    "retry_grace_seconds": 3600,
    "require_previous": False,
    "allow_fingerprint_change_baseline": True,
}
_POLICY_RANGES = {
    "dead_letter_growth_threshold": (1, 1000),
    "dead_letter_page_threshold": (1, 1000),
    "ack_rate_drop_threshold_bps": (1, 10000),
    "max_current_age_seconds": (60, 7 * 86400),
    "retry_grace_seconds": (0, 7 * 86400),
}
_RECEIPT_KEYS = {
    "schema", "status", "ok", "audited_at", "policy",
    "identity_key_present", "identity_key_id", "watch", "dedupe_key",
    "delivery", "acknowledgement", "reasons", "findings",
    "inconsistent_findings", "blocked_findings", "warnings",
    "owed", "deleted", "sent", "external_send", "execution",
    "claim_scope", "capture_authenticity_proven", "honesty_bound", "live_allowed", "promotion_authorized",
    "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"}
_WATCH_KEYS = {
    "present", "hash_verified", "watch_hash", "watched_at",
    "status", "events", "primary_event", "recommended_action",
    "fingerprint", "escalation_level", "comparable",
    "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash", "current_delivery_state",
    "current_dead_letter_count", "condition_fixed",
    "delivery_proven", "suppression_repeat",
    "dedupe_changed", "dead_letter_growth_present"}
_DELIVERY_KEYS = {
    "required", "authorized", "state", "trust",
    "delivery_proven", "declared_delivery", "record_count",
    "valid_record_count", "fixture_record_count",
    "delivered_count", "accepted_count", "failed_count",
    "dead_letter_count", "attempt_count", "max_attempts",
    "next_retry_at", "cooldown_until", "first_delivered_at",
    "delivery_delay_seconds", "entries"}
_ACK_KEYS = {
    "present", "active", "expired", "actor_digest",
    "acked_at", "expires_at", "ack_delay_seconds",
    "condition_fixed", "ack_is_not_fixed"}
_WATCH_RECEIPT_KEYS = {
    "schema", "status", "ok", "watched_at", "policy",
    "identity_key_present", "identity_key_id", "current", "previous",
    "comparable", "events", "primary_event", "metrics",
    "escalation", "reasons", "findings",
    "inconsistent_findings", "blocked_findings", "warnings",
    "owed", "deleted", "sent", "external_send", "execution",
    "claim_scope", "capture_authenticity_proven", "honesty_bound", "live_allowed", "promotion_authorized",
    "watch_hash"}
CLAIM_SCOPE = "consistency_only_not_capture_authenticity"
_HONESTY = (
    "Change consistency over the watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-"
    "delivery audit "
    "receipts presented only: current and previous receipts "
    "are hash-verified (exact keys, closed vocabularies, "
    "internal consistency, hash recomputation), never "
    "recomputation-verified against the watch chain and "
    "never proven authentic; a forged live-shaped receipt "
    "can watch clean. Declared delivery is never "
    "delivery_proven and never proof a human saw it. "
    "Fixture delivery is not live delivery; acknowledgement "
    "is not recovery and condition_fixed is always False; "
    "a resolved finding is not a fixed condition and a "
    "suppressed duplicate is not a delivered escalation. "
    "Nothing is sent, paged, acknowledged, retried, or "
    "deleted by this organ; escalation is a named "
    "recommendation owed to the owner transport under "
    "strict-bool authorization, dedupe/cooldown, and "
    "bounded retry. Live proof is the host run, demo "
    "first, bundles and receipts kept.")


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


def normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_policy(policy=None) -> dict:
    """Strictly validate watch thresholds; refuse, never guess.

    The normalized policy is sealed into the watch receipt,
    so these bounds are the whole space a later verify can
    recompute under -- dead-letter, ack-drop, staleness, and
    retry-grace thresholds cannot be loosened after the fact.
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
    "acknowledgement_overdue",
    "acknowledgement_without_delivery",
    "acknowledgements_not_list", "acknowledgements_too_many",
    "attempt_after_delivered", "attempt_indices_not_sequential",
    "attempts_exceed_max_attempts",
    "dead_letter_inside_cooldown",
    "delivery_accepted_unconfirmed", "delivery_during_cooldown",
    "delivery_not_authorized", "delivery_records_not_list",
    "delivery_records_too_many",
    "delivery_sent_when_not_required",
    "delivery_without_authorization",
    "fixture_delivery_is_not_live_delivery",
    "prior_delivery_inside_cooldown",
    "prior_receipts_not_list", "prior_receipts_too_many",
    "required_watch_escalation_undelivered",
    "watch_escalation_dead_letter",
    "watch_escalation_delivery_failed",
    "watch_not_complete_not_escalated",
    "watch_receipt_condition_fixed_claimed",
    "watch_receipt_deleted_claimed",
    "watch_receipt_delivery_proven_claimed",
    "watch_receipt_escalation_keys_mismatch",
    "watch_receipt_escalation_send_claimed",
    "watch_receipt_events_outside_closed_vocab",
    "watch_receipt_execution_claimed",
    "watch_receipt_fingerprint_must_be_digest",
    "watch_receipt_findings_inconsistent",
    "watch_receipt_honesty_bound_missing",
    "watch_receipt_keys_mismatch",
    "watch_receipt_level_out_of_range",
    "watch_receipt_live_allowed_claimed",
    "required_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_escalation_undelivered",
    "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_escalation_dead_letter",
    "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_escalation_delivery_failed",
    "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_not_complete_not_escalated",
    "watch_receipt_comparable_not_bool",
    "watch_receipt_identity_key_present_not_bool",
    "watch_receipt_metrics_keys_mismatch",
    "watch_receipt_missing", "watch_receipt_not_object",
    "watch_receipt_ok_mismatch",
    "watch_receipt_policy_invalid",
    "watch_receipt_policy_not_normalized",
    "watch_receipt_primary_event_outside_closed_vocab",
    "watch_receipt_promotion_claimed",
    "watch_receipt_recommended_action_outside_closed_vocab",
    "watch_receipt_schema_mismatch",
    "watch_receipt_send_claimed", "watch_receipt_stale",
    "watch_receipt_status_outside_closed_vocab",
    "watch_receipt_watched_at_invalid",
    "watch_receipt_watched_in_future", "watch_hash_mismatch",
    "suppression_repeat_requires_owner_review"}
_LABELLED_SUFFIXES = {
    # delivery record findings
    "not_object", "keys_mismatch", "schema_mismatch",
    "watch_hash_mismatch", "dedupe_key_mismatch",
    "fingerprint_mismatch", "recommended_action_mismatch",
    "primary_event_mismatch", "attempt_index_out_of_range",
    "channel_outside_closed_vocab",
    "transport_source_outside_closed_vocab",
    "fixture_channel_source_disagree",
    "outcome_outside_closed_vocab", "sender_must_be_digest",
    "provider_message_must_be_digest",
    "sender_return_valid_not_bool", "attempted_at_invalid",
    "attempted_before_watch", "attempt_on_stale_watch",
    "attempted_in_future", "deleted_claimed",
    "delivery_proven_claimed", "live_allowed_claimed",
    "promotion_claimed", "hash_mismatch",
    "duplicate_record_hash",
    "duplicate_provider_message_digest",
    # ack findings
    "dedupe_key_invalid", "actor_must_be_digest",
    "time_invalid", "expires_not_after_acked",
    "duration_exceeds_max", "acked_in_future",
    "before_watch",
    # prior receipt findings
    "receipt_not_object", "receipt_keys_mismatch",
    "receipt_schema_mismatch",
    "receipt_status_outside_closed_vocab",
    "receipt_audited_at_invalid",
    "receipt_audited_in_future", "receipt_policy_invalid",
    "receipt_policy_not_normalized",
    "receipt_state_outside_closed_vocab",
    "receipt_delivery_proven_claimed", "receipt_send_claimed",
    "receipt_live_allowed_claimed",
    "receipt_promotion_claimed",
    "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash_mismatch",
    "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash_mismatch",
    # structural scan classes
    "nonfinite_value", "secret_shaped_key",
    "raw_identity_in_receipt", "non_string_key",
    "too_deep", "too_large", "scan_finding"}
_LABELLED_FINDING = re.compile(
    r"^(?:delivery|ack|prior|watch)_\d{1,4}_([a-z_]+)$")


def _sanitize_finding(item):
    """Map a watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery finding to closed vocabulary.

    Structural scan findings (which can carry raw key names)
    collapse to a named class; anything outside the delivery
    organ's finding vocabulary is refused, so a forged
    receipt cannot echo arbitrary text (a raw login, server,
    or address) through the watch receipt.
    """
    if not isinstance(item, str) or len(item) > 500:
        return None
    if item in _KNOWN_FINDINGS:
        return item
    _rotation = rotation_finding_class(item)
    if _rotation is not None:
        return _rotation
    if item.startswith(("nonfinite_value:", "secret_shaped_key:",
                        "raw_identity_in_", "non_string_key:")):
        return "scan_finding"
    if re.match(
            r"^watch_receipt_(?:current|previous)_[a-z_]+$",
            item) or re.match(
            r"^watch_receipt_metrics_[a-z_]+$", item):
        return item
    match = _LABELLED_FINDING.match(item)
    if match and match.group(1) in _LABELLED_SUFFIXES:
        return item
    return None


def _sanitized_findings(value):
    if not isinstance(value, list):
        return None
    sanitized = [_sanitize_finding(item) for item in value]
    if any(item is None for item in sanitized):
        return None
    return sanitized


def _receipt_summary(label, receipt, now):
    """Hash-verify one watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery receipt.

    Returns (inconsistent_findings, summary).  The summary
    carries only closed-vocabulary, digest, count, and
    validated-time fields, so garbage input cannot echo raw
    identity or secret material into the watch receipt.
    """
    inconsistent: list[str] = []
    summary = {
        "present": receipt is not None,
        "hash_verified": False,
        "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash": None,
        "status": None,
        "audited_at": None,
        "dedupe_key": None,
        "watch_hash": None,
        "fingerprint": None,
        "recommended_action": None,
        "primary_event": None,
        "escalation_level": None,
        "watch_comparable": None,
        "current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash": None,
        "current_delivery_state": None,
        "current_dead_letter_count": None,
        "watch_suppression_repeat": False,
        "watch_dedupe_changed": None,
        "watch_dead_letter_growth_present": None,
        "delivery_required": None,
        "delivery_authorized": None,
        "delivery_state": None,
        "delivery_proven": False,
        "record_count": None,
        "valid_record_count": None,
        "fixture_record_count": None,
        "delivered_count": None,
        "accepted_count": None,
        "failed_count": None,
        "dead_letter_count": None,
        "attempt_count": None,
        "next_retry_at": None,
        "cooldown_until": None,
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
    if set(receipt) != _RECEIPT_KEYS:
        inconsistent.append(f"{label}_receipt_keys_mismatch")
    if receipt.get("schema") != \
            WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_WATCH_DELIVERY_SCHEMA:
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
        inconsistent.append(
            f"{label}_receipt_audited_at_invalid")
    else:
        summary["audited_at"] = _iso(audited_at)
        if (audited_at - now).total_seconds() > 60:
            inconsistent.append(
                f"{label}_receipt_audited_in_future")
    sealed_policy = None
    try:
        sealed_policy = \
            normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy(
            receipt.get("policy"))
        if sealed_policy != receipt.get("policy"):
            inconsistent.append(
                f"{label}_receipt_policy_not_normalized")
    except ValueError:
        inconsistent.append(f"{label}_receipt_policy_invalid")
    if not isinstance(receipt.get("identity_key_present"),
                      bool):
        inconsistent.append(
            f"{label}_receipt_identity_key_present_not_bool")
    if not isinstance(receipt.get("identity_key_present"), bool) \
            or not _key_id_shape_ok(receipt.get("identity_key_id")) \
            or (receipt.get("identity_key_present") is True) \
            != (receipt.get("identity_key_id") is not None):
        inconsistent.append(
            f"{label}:receipt_identity_key_"
            "binding_incoherent")
    dedupe = receipt.get("dedupe_key")
    if dedupe is not None and not _is_digest(dedupe):
        inconsistent.append(
            f"{label}_receipt_dedupe_key_must_be_digest")
    elif _is_digest(dedupe):
        summary["dedupe_key"] = dedupe

    watch = receipt.get("watch") \
        if isinstance(receipt.get("watch"), dict) else {}
    if set(watch) != _WATCH_KEYS:
        inconsistent.append(
            f"{label}_receipt_watch_keys_mismatch")
    if not isinstance(watch.get("present"), bool) \
            or not isinstance(watch.get("hash_verified"), bool):
        inconsistent.append(
            f"{label}_receipt_watch_flags_not_bool")
    for field in ("watch_hash", "fingerprint"):
        value = watch.get(field)
        if value is not None and not _is_digest(value):
            inconsistent.append(
                f"{label}_receipt_{field}_must_be_digest")
        elif _is_digest(value):
            summary[field] = value
    if watch.get("status") is not None \
            and watch.get("status") not in STATUSES:
        inconsistent.append(
            f"{label}_receipt_watch_status_outside_closed_vocab")
    events = watch.get("events")
    if not isinstance(events, list) or any(
            event not in WATCH_EVENTS for event in events):
        inconsistent.append(
            f"{label}_receipt_watch_events_outside_closed_vocab")
    primary = watch.get("primary_event")
    if primary is not None and primary not in WATCH_EVENTS:
        inconsistent.append(
            f"{label}_receipt_primary_event_outside_closed_vocab")
    else:
        summary["primary_event"] = primary
    action = watch.get("recommended_action")
    if action is not None and action not in RECOMMENDED_ACTIONS:
        inconsistent.append(
            f"{label}_receipt_recommended_action_"
            "outside_closed_vocab")
    else:
        summary["recommended_action"] = action
    level = watch.get("escalation_level")
    if level is not None and (not isinstance(level, int)
                              or isinstance(level, bool)
                              or not 0 <= level <= 3):
        inconsistent.append(
            f"{label}_receipt_level_out_of_range")
    else:
        summary["escalation_level"] = level
    if watch.get("comparable") is not None and not isinstance(
            watch.get("comparable"), bool):
        inconsistent.append(
            f"{label}_receipt_watch_comparable_not_bool")
    else:
        summary["watch_comparable"] = watch.get("comparable")
    bound = watch.get("current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash")
    if bound is not None and not _is_digest(bound):
        inconsistent.append(
            f"{label}_receipt_current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash_"
            "must_be_digest")
    elif _is_digest(bound):
        summary["current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"] = bound
    bound_state = watch.get("current_delivery_state")
    if bound_state is not None and bound_state not in \
            DELIVERY_STATES:
        inconsistent.append(
            f"{label}_receipt_current_delivery_state_"
            "outside_closed_vocab")
    else:
        summary["current_delivery_state"] = bound_state
    bound_dead = watch.get("current_dead_letter_count")
    if bound_dead is not None and not _is_count(bound_dead):
        inconsistent.append(
            f"{label}_receipt_current_dead_letter_count_invalid")
    else:
        summary["current_dead_letter_count"] = bound_dead
    suppression = watch.get("suppression_repeat")
    if not isinstance(suppression, bool):
        inconsistent.append(
            f"{label}_receipt_watch_suppression_repeat_"
            "not_bool")
    else:
        summary["watch_suppression_repeat"] = suppression
        if isinstance(events, list) and all(
                event in WATCH_EVENTS for event in events) \
                and suppression is not (
                    "suppression_repeat" in events):
            inconsistent.append(
                f"{label}_receipt_watch_suppression_repeat_"
                "inconsistent")
    dedupe_changed = watch.get("dedupe_changed")
    if dedupe_changed is not None and not isinstance(
            dedupe_changed, bool):
        inconsistent.append(
            f"{label}_receipt_watch_dedupe_changed_not_bool")
    else:
        summary["watch_dedupe_changed"] = dedupe_changed
    growth_present = watch.get("dead_letter_growth_present")
    if growth_present is not None and not isinstance(
            growth_present, bool):
        inconsistent.append(
            f"{label}_receipt_watch_dead_letter_growth_"
            "present_not_bool_or_null")
    else:
        summary["watch_dead_letter_growth_present"] = \
            growth_present
        if isinstance(events, list) and all(
                event in WATCH_EVENTS for event in events) \
                and growth_present is not None and \
                growth_present is not (
                    "dead_letter_growth" in events):
            inconsistent.append(
                f"{label}_receipt_watch_dead_letter_growth_"
                "present_inconsistent")
    watched = watch.get("watched_at")
    if watched is not None and _parse_time(watched) is None:
        inconsistent.append(
            f"{label}_receipt_watch_watched_at_invalid")
    if watch.get("condition_fixed") is not False:
        inconsistent.append(
            f"{label}_receipt_watch_condition_fixed_claimed")
    if watch.get("delivery_proven") is not False:
        inconsistent.append(
            f"{label}_receipt_watch_delivery_proven_claimed")

    delivery = receipt.get("delivery") \
        if isinstance(receipt.get("delivery"), dict) else {}
    if set(delivery) != _DELIVERY_KEYS:
        inconsistent.append(
            f"{label}_receipt_delivery_keys_mismatch")
    if delivery.get("state") not in DELIVERY_STATES:
        inconsistent.append(
            f"{label}_receipt_delivery_state_outside_closed_vocab")
    else:
        summary["delivery_state"] = delivery["state"]
    for field, summary_field in (
            ("required", "delivery_required"),
            ("authorized", "delivery_authorized")):
        if not isinstance(delivery.get(field), bool):
            inconsistent.append(
                f"{label}_receipt_delivery_{field}_not_bool")
        else:
            summary[summary_field] = delivery[field]
    if delivery.get("delivery_proven") is not False:
        inconsistent.append(
            f"{label}_receipt_delivery_proven_claimed")
    if delivery.get("trust") != "hash_bound_declared_not_proven":
        inconsistent.append(f"{label}_receipt_trust_mismatch")
    if not isinstance(delivery.get("declared_delivery"), bool):
        inconsistent.append(
            f"{label}_receipt_declared_delivery_not_bool")
    counts = {}
    for field in ("record_count", "valid_record_count",
                  "fixture_record_count", "delivered_count",
                  "accepted_count", "failed_count",
                  "dead_letter_count", "attempt_count"):
        value = delivery.get(field)
        if not _is_count(value):
            inconsistent.append(
                f"{label}_receipt_{field}_invalid")
        else:
            counts[field] = value
            summary[field] = value
    for field in ("next_retry_at", "cooldown_until",
                  "first_delivered_at"):
        value = delivery.get(field)
        if value is not None and _parse_time(value) is None:
            inconsistent.append(
                f"{label}_receipt_{field}_invalid")
        elif value is not None and field in summary:
            summary[field] = _iso(_parse_time(value))
    delay = delivery.get("delivery_delay_seconds")
    if delay is not None and (not isinstance(delay, int)
                              or isinstance(delay, bool)
                              or delay < 0):
        inconsistent.append(
            f"{label}_receipt_delivery_delay_invalid")
    if len(counts) == 8:
        if counts["valid_record_count"] > counts["record_count"] \
                or counts["fixture_record_count"] \
                + counts["delivered_count"] \
                + counts["accepted_count"] \
                + counts["failed_count"] \
                > counts["valid_record_count"] \
                or counts["dead_letter_count"] \
                != counts["failed_count"] \
                or counts["attempt_count"] \
                != counts["valid_record_count"]:
            inconsistent.append(
                f"{label}_receipt_counts_inconsistent")
        entries = delivery.get("entries")
        if not isinstance(entries, list) \
                or len(entries) != counts["valid_record_count"]:
            inconsistent.append(
                f"{label}_receipt_entries_mismatch")
        if delivery.get("declared_delivery") is not \
                (counts["delivered_count"] > 0):
            inconsistent.append(
                f"{label}_receipt_declared_delivery_inconsistent")
        state = summary["delivery_state"]
        if state == "delivered_declared" \
                and counts["delivered_count"] == 0:
            inconsistent.append(
                f"{label}_receipt_delivered_state_inconsistent")
        if state == "fixture_only" and (
                counts["fixture_record_count"] == 0
                or counts["delivered_count"] > 0):
            inconsistent.append(
                f"{label}_receipt_fixture_state_inconsistent")
        if state in ("dead_letter", "failed_retry_owed") \
                and counts["failed_count"] == 0:
            inconsistent.append(
                f"{label}_receipt_failed_state_inconsistent")
        if state == "failed_retry_owed" \
                and summary["next_retry_at"] is None:
            inconsistent.append(
                f"{label}_receipt_retry_time_missing")
        if state == "not_required" \
                and summary["delivery_required"] is True:
            inconsistent.append(
                f"{label}_receipt_not_required_inconsistent")
        if state == "unauthorized_not_sent" \
                and summary["delivery_authorized"] is True:
            inconsistent.append(
                f"{label}_receipt_unauthorized_inconsistent")
    if sealed_policy is not None and delivery.get(
            "max_attempts") != sealed_policy["max_attempts"]:
        inconsistent.append(
            f"{label}_receipt_max_attempts_mismatch")

    ack = receipt.get("acknowledgement") \
        if isinstance(receipt.get("acknowledgement"), dict) \
        else {}
    if set(ack) != _ACK_KEYS:
        inconsistent.append(f"{label}_receipt_ack_keys_mismatch")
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
    if ack.get("actor_digest") is not None \
            and not _is_digest(ack.get("actor_digest")):
        inconsistent.append(
            f"{label}_receipt_actor_must_be_digest")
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
        if status == "complete" and summary.get("delivery_required") is True and summary.get("delivery_state") not in ("delivered_declared", "suppressed_cooldown",
             "suppressed_not_sent", "not_required", None):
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
        inconsistent.append(
            f"{label}_receipt_execution_claimed")
    if receipt.get("claim_scope") != CLAIM_SCOPE:
        inconsistent.append("receipt_claim_scope_mismatch")
    if receipt.get("capture_authenticity_proven") is not False:
        inconsistent.append(
            "receipt_capture_authenticity_claimed")
    if receipt.get("live_allowed") is not False:
        inconsistent.append(
            f"{label}_receipt_live_allowed_claimed")
    if receipt.get("promotion_authorized") is not False:
        inconsistent.append(
            f"{label}_receipt_promotion_claimed")
    if not isinstance(receipt.get("honesty_bound"), str) \
            or not receipt["honesty_bound"]:
        inconsistent.append(
            f"{label}_receipt_honesty_bound_missing")
    if receipt.get("claim_scope") != CLAIM_SCOPE:
        inconsistent.append("predecessor_claim_scope_mismatch")
    if receipt.get("capture_authenticity_proven") is not False:
        inconsistent.append("predecessor_capture_authenticity_claimed")
    body = {k: v for k, v in receipt.items()
            if k != "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"}
    declared = receipt.get(
        "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash")
    if _is_digest(declared):
        summary["watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"] = declared
    if not _is_digest(declared) or declared != _hash(body):
        inconsistent.append(
            f"{label}_watch_delivery_watch_delivery_watch_delivery_"
            "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash_mismatch")
    summary["hash_verified"] = not inconsistent
    return sorted(set(inconsistent)), summary


def watch_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
        current_receipt, previous_receipt=None, *, now=None,
        policy=None, identity_key=None) -> dict:
    """Watch current vs previous delivery audit receipt.

    Read-only: nothing is sent, paged, acknowledged,
    retried, or deleted, and no receipt is rewritten.
    Garbage inputs never crash the watch: they are named
    inconsistent and no diff is computed against an
    unverified baseline.  An invalid policy raises
    ``ValueError``.  ``identity_key`` is accepted so the CLI
    can prove env-only handling; only its presence is bound
    into the receipt, never its value.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if identity_key is not None \
            and not isinstance(identity_key, str):
        raise ValueError("identity_key_must_be_string_or_null")
    policy = normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_policy(policy)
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
        _cur_id = current_receipt.get("identity_key_id") \
            if isinstance(current_receipt, dict) else None
        _prev_id = previous_receipt.get("identity_key_id") \
            if isinstance(previous_receipt, dict) else None
        if _cur_id is not None and _prev_id is not None \
                and _cur_id != _prev_id:
            blocked.append(
                "receipt_identity_key_generation_mismatch")
            reasons.append(
                "identity_key_generation_changed_in_watch")

    current_at = _parse_time(current["audited_at"])
    previous_at = _parse_time(previous["audited_at"])
    comparable = False
    if previous_receipt is None:
        events.append("baseline")
        reasons.append("no_previous_receipt_baseline")
        if policy["require_previous"]:
            blocked.append("previous_receipt_required")
            owed.append(
                "previous_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_"
                "receipt")
    elif previous_findings or current_findings:
        # An unverified receipt on either side: no diff is
        # computed, so a forged baseline cannot manufacture
        # a recovery and a forged current cannot hide one.
        reasons.append("unverified_receipt_no_diff_computed")
        if not previous_findings and current_findings:
            events.append("rung_down")
            reasons.append("current_receipt_unverified")
    elif previous["watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"] == \
            current["watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"]:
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
        "retry_overdue_seconds": None,
        "attempt_delta": None,
        "fixture_delta": None,
        "dedupe_changed": None,
        "watch_dead_letter_growth_present":
            current["watch_dead_letter_growth_present"],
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
            warnings.append(
                "finding_resolved_is_not_condition_fixed")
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
        if current["attempt_count"] is not None \
                and previous["attempt_count"] is not None:
            metrics["attempt_delta"] = \
                current["attempt_count"] \
                - previous["attempt_count"]
        if current["fixture_record_count"] is not None \
                and previous["fixture_record_count"] is not None:
            metrics["fixture_delta"] = \
                current["fixture_record_count"] \
                - previous["fixture_record_count"]
            if metrics["fixture_delta"] > 0:
                warnings.append("fixture_record_count_grew")
                reasons.append(
                    "fixture_records_grew_not_live_delivery")
        metrics["dedupe_changed"] = \
            current["dedupe_key"] != previous["dedupe_key"]
        if metrics["dedupe_changed"]:
            warnings.append(
                "dedupe_key_changed_same_fingerprint")
            reasons.append(
                "dedupe_rotation_is_not_a_new_condition")
        if current["delivery_state"] == "suppressed_cooldown" \
                and previous["delivery_state"] == \
                "suppressed_cooldown":
            events.append("suppression_repeat")
            reasons.append(
                "cooldown_suppression_repeated_masks_delivery")
            owed.append("owner_review_suppression_repeat")
        worsened = (
            _STATUS_RANK.get(current["status"], 3)
            > _STATUS_RANK.get(previous["status"], 3)
            or _STATE_RANK.get(current["delivery_state"], 4)
            > _STATE_RANK.get(previous["delivery_state"], 4)
            or _ACTION_RANK.get(current["recommended_action"], 0)
            > _ACTION_RANK.get(previous["recommended_action"], 0)
            or (current["escalation_level"] or 0)
            > (previous["escalation_level"] or 0))
        if worsened:
            events.append("rung_down")
            reasons.append("delivery_posture_worsened")
        if previous["status"] != "complete" \
                and current["status"] == "complete":
            events.append("recovered")
            reasons.append("delivery_audit_recovered")
            warnings.append("recovered_is_not_condition_fixed")
        if not events:
            events.append("no_change")
            reasons.append("no_watch_threshold_crossed")

    # Intrinsic current-receipt events fire with or without
    # a comparable baseline: fixture posing as delivery, an
    # overdue page ack, an overdue bounded retry, and a
    # stale current receipt owe escalation by themselves.
    if current["hash_verified"] and (
            current["delivery_state"] == "fixture_only"
            or "fixture_delivery_is_not_live_delivery"
            in current["findings"]):
        if "fixture_as_live" not in events:
            events.append("fixture_as_live")
        if "baseline" in events and comparable is False \
                and previous_receipt is not None:
            pass  # baseline + fixture: both named, fixture wins
        reasons.append("fixture_delivery_is_not_live_delivery")
        owed.append("owner_transport_delivery")
    if current["hash_verified"] \
            and "acknowledgement_overdue" in current["findings"]:
        if "ack_overdue" not in events:
            events.append("ack_overdue")
        reasons.append("page_unacknowledged_past_sla")
        owed.append("owner_acknowledgement")
    if current["hash_verified"] and (
            "suppression_repeat_requires_owner_review"
            in current["findings"]):
        if "suppression_repeat" not in events:
            events.append("suppression_repeat")
        reasons.append(
            "cooldown_suppression_repeated_masks_delivery")
        owed.append("owner_review_suppression_repeat")
    if current["hash_verified"] and \
            current["watch_suppression_repeat"]:
        warnings.append("suppression_repeat_is_not_delivery")
        owed.append("owner_review_suppression_repeat")
        reasons.append(
            "cooldown_suppression_repeated_masks_delivery")
    if current["hash_verified"] and \
            current["watch_dead_letter_growth_present"] \
            is True:
        warnings.append(
            "watch_dead_letter_growth_requires_owner_review")
        owed.append("owner_review_watch_dead_letter_growth")
        reasons.append(
            "bound_watch_dead_letter_growth_present")
    if current["hash_verified"] and \
            current["watch_dedupe_changed"] is True:
        warnings.append("dedupe_key_changed_same_fingerprint")
        reasons.append(
            "dedupe_rotation_is_not_a_new_condition")
    retry_at = _parse_time(current["next_retry_at"])
    if current["hash_verified"] \
            and current["delivery_state"] == "failed_retry_owed" \
            and retry_at is not None:
        overdue = int((now - retry_at).total_seconds()) \
            - policy["retry_grace_seconds"]
        if overdue > 0:
            metrics["retry_overdue_seconds"] = overdue
            if "retry_overdue" not in events:
                events.append("retry_overdue")
            reasons.append("bounded_retry_past_sealed_time")
            owed.append("owner_transport_retry")
    stale = metrics["current_age_seconds"] is not None \
        and metrics["current_age_seconds"] > \
        policy["max_current_age_seconds"]
    if stale and current["hash_verified"]:
        blocked.append("current_receipt_stale")
        owed.append("fresh_delivery_audit")
        reasons.append("current_receipt_stale_past_bound")
        if "rung_down" not in events:
            events.append("rung_down")
        if "no_change" in events:
            events.remove("no_change")
    if current["ack_active"] is True \
            and current["delivery_required"] is True:
        owed.append("fresh_health_score_to_prove_recovery")
        reasons.append("acknowledgement_is_not_recovery")
    if current["delivery_state"] == "dead_letter" \
            and current["hash_verified"]:
        owed.append("manual_owner_transport_action")
        reasons.append("bounded_retries_exhausted")
    if current["delivery_state"] == "suppressed_cooldown" \
            and current["hash_verified"]:
        warnings.append(
            "suppressed_duplicate_is_not_delivered_escalation")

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
        elif event == "ack_overdue":
            blocked.append("acknowledgement_overdue")
        elif event == "retry_overdue":
            blocked.append("retry_overdue")
        elif event == "fixture_as_live":
            blocked.append("fixture_as_live")
        elif event == "suppression_repeat":
            blocked.append("suppression_repeat")
        elif event == "rung_down":
            blocked.append("delivery_rung_down")
            owed.append("owner_escalation_decision")
    if current["status"] == "blocked" \
            and current["hash_verified"]:
        blocked.append("current_delivery_audit_blocked")
        blocked += current["findings"]
    if current["status"] == "inconsistent" \
            and current["hash_verified"]:
        inconsistent.append(
            "current_delivery_audit_inconsistent")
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
            "fixture_as_live", "ack_overdue", "retry_overdue",
            "suppression_repeat",
            "rung_down", "dead_letter_growth", "ack_rate_drop",
            "new_finding", "recovered", "finding_resolved",
            "baseline", "no_change")
         if event in events), "no_change")

    level = current["escalation_level"] or 0
    dead_delta = metrics["dead_letter_delta"] or 0
    page = (
        "fixture_as_live" in events and level >= 3
        or dead_delta >= policy["dead_letter_page_threshold"]
        and "dead_letter_growth" in events
        or current["delivery_state"] == "dead_letter"
        and current["recommended_action"] == "page_owner"
        or "ack_overdue" in events
        and current["recommended_action"] == "page_owner"
        or "ack_rate_drop" in events and level >= 3
        or "rung_down" in events
        and current["status"] == "inconsistent")
    if page:
        recommended = "page_owner"
    elif any(event in events for event in _ESCALATING_EVENTS) \
            or current["status"] in ("blocked", "inconsistent") \
            or stale:
        recommended = "escalate_owner"
    elif events in (["baseline"], ["no_change"],
                    ["recovered"], ["finding_resolved"],
                    ["recovered", "finding_resolved"]) \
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
                "delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_never_sends",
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
                "delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_never_sends",
        },
        "claim_scope": CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["watch_hash"] = _hash(receipt)
    return receipt


# Short alias following the chain's audit/watch naming.
audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch = \
    watch_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery


def verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch(
        receipt, current_receipt, previous_receipt=None, *,
        now=None, policy=None, identity_key=None) -> dict:
    """Recompute a watch receipt; compare exact, never soften.

    Recomputation happens at the receipt's own ``watched_at``
    under its sealed policy (a caller ``now`` only bounds
    future-dating; a caller ``policy`` that differs from the
    sealed one is a mismatch, so thresholds cannot be
    loosened after the fact).  A forged recovered/no-change/
    baseline event, a hidden dead-letter growth, overdue
    ack, overdue retry, or fixture-as-live event, and
    deleted/sent/live/promotion/condition-fixed claims are
    inconsistent by name.  An authentic blocked or
    inconsistent watch verifies as exactly that.
    """
    inconsistent: list[str] = []
    if not isinstance(receipt, dict):
        inconsistent.append("receipt_not_object")
        receipt = {}
    scan: list[str] = []
    _scan_index(receipt, "receipt", 0, [0], scan)
    inconsistent += _collapse_scan(scan, "receipt")
    if set(receipt) != _WATCH_RECEIPT_KEYS:
        inconsistent.append("receipt_keys_mismatch")
    if not isinstance(receipt.get("identity_key_present"), bool) \
            or not _key_id_shape_ok(receipt.get("identity_key_id")) \
            or (receipt.get("identity_key_present") is True) \
            != (receipt.get("identity_key_id") is not None):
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
    if escalation.get("sent") is not False \
            or escalation.get("external_send") is not False:
        inconsistent.append("receipt_escalation_send_claimed")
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
            sealed = normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_policy(
                receipt.get("policy"))
            if sealed != receipt.get("policy"):
                inconsistent.append(
                    "receipt_policy_not_normalized")
            if policy is not None and \
                    normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_policy(policy) \
                    != sealed:
                inconsistent.append(
                    "receipt_policy_differs_from_sealed")
            recomputed = \
                watch_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
                    current_receipt, previous_receipt,
                    now=watched_at, policy=sealed,
                    identity_key=identity_key)
        except (ValueError, OverflowError, RecursionError, MemoryError) as exc:
            inconsistent.append(f"receipt_policy_invalid")
    blocked: list[str] = []
    _key_blocked = recomputed is not None and (
        (receipt.get("identity_key_id") is not None
         and recomputed.get("identity_key_id") is None)
        or (receipt.get("identity_key_id") is not None
            and recomputed.get("identity_key_id") is not None
            and receipt.get("identity_key_id")
            != recomputed.get("identity_key_id")))
    if recomputed is not None:
        for key in sorted(_WATCH_RECEIPT_KEYS - {"watch_hash"}):
            if receipt.get(key) != recomputed[key]:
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
        for event in ("recovered", "no_change", "baseline"):
            if event in events \
                    and event not in recomputed["events"]:
                inconsistent.append(f"event_forged_{event}")
        for event in ("dead_letter_growth", "ack_overdue",
                      "retry_overdue", "fixture_as_live",
                      "suppression_repeat",
                      "ack_rate_drop", "rung_down"):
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
        "recomputed_watch_hash":
            recomputed["watch_hash"] if recomputed else None,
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
