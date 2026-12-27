"""Terminal health alert delivery/ack audit: prove the page landed.

The alert organ (PR #22) decides; it never sends, and it names
``owner_transport_to_send_decision`` as owed.  This organ audits
what happened next: given the alert decision receipt, the same
health chain it was decided from, and the owner transport's
declared delivery records and acknowledgements, was a required
notification actually delivered, how late, and was a page
acknowledged in time?  It emits a hash-bound *audit* receipt.
There is no send path here either: the only way a delivery
record is produced by this module is
``dispatch_via_injected_sender``, which hands a digest-only
payload to a sender callable the owner injects -- this module
opens no socket, speaks no protocol, and knows no address.
``sent`` / ``external_send`` (by this organ) are always False.

Trust, stated exactly:

- The alert decision is **recomputed**, never trusted:
  ``verify_health_alert`` re-derives it from the health
  receipts and bundles, and the action / level / fingerprint
  that decide whether delivery was required come from that
  recomputation.  A tampered decision receipt is inconsistent
  and no delivery record can satisfy it.
- Delivery records and acknowledgements are hash-bound
  *declared* inputs from the owner transport.  Schema, closed
  vocabularies, hash, chronology, duplicate, digest-only
  sender/actor, and deleted/sent/live/promotion claims are
  checked; an invalid record is named inconsistent and
  excluded from every count.  A declared ``delivered`` is
  consistency over the records presented, never proof a human
  saw anything: ``delivery_proven`` is always False.
- **Fixture is not live.**  A record on the ``fixture``
  channel / ``fixture`` transport source can never satisfy a
  required delivery, however green its outcome.  Fixture-only
  delivery of a required alert is blocked by name.
- **Ack is not fixed.**  An acknowledgement records that an
  opaque actor digest claimed the condition; it never clears
  it.  ``condition_fixed`` is always False and an active ack
  on a live condition owes a fresh health score to prove
  recovery.  An ack of an alert with no declared delivery is
  an evidence conflict, and a page acked after its SLA -- or
  not acked at all once the SLA passes -- is named.
- Delivery declared for a decision that required none
  (``no_action`` / recovery / suppressed) is inconsistent:
  the transport sent what the decision said not to send.
  A fixture record there is only a warning, because a
  fixture send reaches nobody.

Closed vocabularies: ``status`` complete/blocked/inconsistent;
``delivery_state`` not_required/suppressed_not_sent/
delivered_declared/accepted_unconfirmed/failed/undelivered/
fixture_only/inconsistent; ``channel`` owner_email/owner_sms/
owner_push/owner_chat/fixture; ``transport_source`` fixture/
owner_declared/unknown; ``outcome`` delivered/accepted/
failed/bounced/unknown.  ``ok`` means the delivery evidence
is complete, not that the terminal is healthy.

Honesty bound, inherited: unkeyed hashes and self-declared
source mean a forged live-shaped chain can decide no_action
and a forged owner-declared record can claim delivered --
tested explicitly.  This proves delivery consistency over
the evidence presented, never capture authenticity, never
that a human read the alert, and never that the condition
is fixed.  ``live_allowed`` / ``promotion_authorized`` are
always False.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from goldenswing.execution.terminal_health import STATUSES
from goldenswing.execution.terminal_health_alert import (
    ACTIONS, SEVERITIES, evaluate_health_alert,
    verify_health_alert)
from goldenswing.execution.terminal_snapshot_archive import (
    _scan_index)

SCHEMA = "goldenswing-terminal-health-alert-delivery/1"
VERIFY_SCHEMA = "goldenswing-terminal-health-alert-delivery-verify/1"
RECORD_SCHEMA = "goldenswing-terminal-health-alert-delivery-record/1"
CHANNELS = ("owner_email", "owner_sms", "owner_push",
            "owner_chat", "fixture")
TRANSPORT_SOURCES = ("fixture", "owner_declared", "unknown")
OUTCOMES = ("delivered", "accepted", "failed", "bounced",
            "unknown")
DELIVERY_STATES = (
    "not_required", "suppressed_not_sent",
    "delivered_declared", "accepted_unconfirmed", "failed",
    "undelivered", "fixture_only", "inconsistent")
_REQUIRED_ACTIONS = ("notify_owner", "escalate_owner",
                     "page_owner")
_SUPPRESSED_ACTIONS = ("suppressed_duplicate",
                       "acknowledged_suppressed")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_MAX_RECORDS = 1000
_POLICY_DEFAULTS = {
    "max_delivery_delay_seconds": 900,
    "page_ack_sla_seconds": 1800,
    "escalate_ack_sla_seconds": 3600,
    "ack_max_seconds": 86400,
    "require_ack_for_escalate": False,
    "allow_accepted_as_delivered": False,
}
_POLICY_RANGES = {
    "max_delivery_delay_seconds": (60, 7 * 86400),
    "page_ack_sla_seconds": (60, 7 * 86400),
    "escalate_ack_sla_seconds": (60, 7 * 86400),
    "ack_max_seconds": (60, 7 * 86400),
}
_RECORD_KEYS = {
    "schema", "alert_hash", "fingerprint", "action",
    "escalation_level", "channel", "transport_source",
    "sender_digest", "attempted_at", "outcome",
    "provider_message_digest", "sender_return_valid",
    "deleted", "delivery_proven", "live_allowed",
    "promotion_authorized", "record_hash"}
_RECEIPT_KEYS = {
    "schema", "status", "ok", "audited_at", "policy",
    "identity_key_present", "identity_key_id",
    "alert", "delivery", "acknowledgement", "reasons",
    "findings", "inconsistent_findings", "blocked_findings",
    "warnings", "owed", "deleted", "sent", "external_send",
    "execution", "claim_scope", "capture_authenticity_proven", "honesty_bound", "live_allowed",
    "promotion_authorized", "delivery_audit_hash"}
_ACK_KEYS = {"fingerprint", "acked_at", "expires_at",
             "actor_digest"}
CLAIM_SCOPE = "consistency_only_not_capture_authenticity"
_HONESTY = ("Delivery consistency over the evidence "
            "presented only: the alert decision is "
            "recomputation-verified, delivery records and "
            "acknowledgements are hash-bound declared inputs "
            "that can satisfy or fail a required delivery, "
            "never prove a human saw it. Fixture delivery "
            "is not live delivery; acknowledgement is not "
            "recovery and condition_fixed is always False. "
            "Unkeyed hashes and self-declared source cannot "
            "prove capture or transport authenticity; a "
            "forged live-shaped chain can decide no_action "
            "and a forged record can claim delivered. "
            "Nothing is sent by this organ; an owner-"
            "injected sender and ack authentication are "
            "owed. Live proof is the host run, demo first, "
            "bundles kept.")



_KEY_ID_RE = re.compile(r"^gsik1-[0-9a-f]{16}\Z")


def _identity_key_id(identity_key):
    if not isinstance(identity_key, str):
        return None
    raw = identity_key.encode("utf-8")
    if len(raw) < 32:
        return None
    digest = hashlib.sha256(
        b"gs-identity-key-id-v1:" + raw).hexdigest()
    return f"gsik1-{digest[:16]}"


# Closed identity-key rotation finding classes. The chain
# wraps findings at each layer (archive: -> current_verify:
# -> alert_verify:, entry_N: locations, env suffixes);
# stripping only those known wrappers before matching
# keeps the rotation class visible end-to-end without
# ever echoing arbitrary nested text.
ROTATION_FINDING_CLASSES = (
    ("identity_key_generation_changed_in_archive",
     "identity_key_rotation_unattested"),
    ("identity_key_generation_transition",
     "identity_key_rotation_unattested"),
    ("identity_key_generation_unknown_in_archive",
     "identity_key_generation_unknown"),
    ("identity_key_generation_unknown",
     "identity_key_generation_unknown"),
    ("archive_no_active_generation_bundle",
     "archive_no_active_generation_bundle"),
    ("archive_latest_record_not_active_generation",
     "archive_latest_record_not_active_generation"),
    ("archive_latest_record_generation_unknown",
     "archive_latest_record_generation_unknown"),
    ("prev_generation_captured_after_rebind",
     "prev_generation_captured_after_rebind"),
    ("archive_identity_key_required",
     "archive_identity_key_required"),
    ("receipt_identity_key_owed",
     "receipt_identity_key_owed"),
    ("receipt_legacy_identity_key_id_unbound", "receipt_legacy_identity_key_id_unbound"),
    ("receipt_identity_key_generation_mismatch",
     "receipt_identity_key_generation_mismatch"),
    ("receipt_identity_key_binding_incoherent",
     "receipt_identity_key_binding_incoherent"),
    ("watch_receipt_identity_key_binding_incoherent",
     "receipt_identity_key_binding_incoherent"),
    ("identity_binding_v1_not_actionable",
     "identity_binding_v1_not_actionable"),
    ("identity_binding_unbound_legacy_not_actionable",
     "identity_binding_unbound_legacy_not_actionable"),
    ("identity_binding_v1_source_capture_receipt_unbound",
     "identity_binding_v1_not_actionable"),
    ("identity_binding_v2_not_actionable",
     "identity_binding_v2_not_actionable"),
    ("identity_binding_v2_symbol_spec_unbound",
     "identity_binding_v2_not_actionable"),
    ("identity_binding_v3_symbol_spec_unknown_not_actionable",
     "identity_binding_v3_symbol_spec_unknown_not_actionable"),
    ("identity_binding_v3_symbol_spec_unknown",
     "identity_binding_v3_symbol_spec_unknown_not_actionable"),
    ("identity_binding_unbound_legacy",
     "identity_binding_unbound_legacy_not_actionable"),
    ("demo_proof_key_generation_mismatch",
     "demo_proof_key_generation_mismatch"),
    ("demo_proof_unbound",
     "demo_proof_key_generation_unbound"),
    ("identity_hmac_transplanted_across_generations",
     "identity_hmac_transplanted_across_generations"),
    ("identity_key_generation_mismatch",
     "identity_key_generation_mismatch"),
    ("demo_binding_key_generation_mismatch",
     "demo_proof_key_generation_mismatch"),
    ("demo_rebind_proof_not_covering",
     "demo_proof_key_generation_mismatch"),
    ("demo_rebind_proof_ambiguous",
     "demo_proof_key_generation_mismatch"),
    ("demo_rebind_identity_change_undeclared",
     "demo_proof_key_generation_mismatch"),
    ("demo_rebind_gap_or_active_generation_refused",
     "demo_proof_key_generation_mismatch"),
    ("demo_rebind_identity_binding_unbound",
     "identity_binding_unbound_legacy_not_actionable"),
    ("receipt_legacy_policy_allow_demo_identity_change_"
     "unbound",
     "receipt_legacy_policy_allow_demo_identity_change_"
     "unbound"),
    ("receipt_legacy_health_identity_drift_unbound",
     "receipt_legacy_health_identity_drift_unbound"),
    ("receipt_legacy_continuity_identity_unbound",
     "receipt_legacy_continuity_identity_unbound"),
    ("rebind_adjacency_index_required_missing",
     "rebind_adjacency_index_required_missing"),
    ("rebind_adjacency_index_mismatch",
     "rebind_adjacency_index_mismatch"),
    ("rebind_adjacency_index_unverifiable",
     "rebind_adjacency_index_unverifiable"),
    ("rebind_adjacency_identity_keys_required",
     "rebind_adjacency_identity_keys_required"),
    ("rebind_not_adjacent_in_index",
     "rebind_not_adjacent_in_index"),
    ("index_anchor_mismatch", "index_anchor_mismatch"),
    ("index_anchor_role_mismatch",
     "index_anchor_role_mismatch"),
    ("index_anchor_role_unbound_legacy_not_actionable",
     "index_anchor_role_unbound_legacy_not_actionable"),
    ("index_anchor_prev_disagreement",
     "index_anchor_prev_disagreement"),
    ("index_anchor_prev_presentation_owed",
     "index_anchor_prev_presentation_owed"),
    ("index_anchor_prev_without_anchor",
     "index_anchor_prev_without_anchor"),
    ("index_anchor_without_index",
     "index_anchor_without_index"),
    ("index_anchor_disagreement",
     "index_anchor_disagreement"),
    ("index_anchor_malformed", "index_anchor_malformed"),
    ("index_anchor_aliased_across_roles",
     "index_anchor_aliased_across_roles"),
    ("before_index_anchor_postdates_plan",
     "index_anchor_postdates_bound"),
    ("audit_index_anchor_postdates_audit",
     "index_anchor_postdates_bound"),
    ("retention_index_anchor_postdates_audit",
     "index_anchor_postdates_bound"),
    ("audit_index_anchor_predates_plan",
     "index_anchor_predates_bound"),
    ("retention_index_anchor_predates_audit",
     "index_anchor_predates_bound"),
    ("before_index_anchor_proven_after_plan",
     "index_anchor_proven_after_bound"),
    ("audit_index_anchor_proven_after_audit",
     "index_anchor_proven_after_bound"),
    ("audit_index_anchor_proven_before_plan",
     "index_anchor_proven_before_bound"),
    ("retention_index_anchor_proven_before_audit",
     "index_anchor_proven_before_bound"),
    ("index_anchor_retention_binding_unbound_legacy",
     "index_anchor_retention_binding_unbound_legacy"),
    ("index_anchor_retention_binding_unbound_hash_only",
     "index_anchor_retention_binding_unbound_hash_only"),
    ("index_anchor_retention_plan_hash_mismatch",
     "index_anchor_retention_plan_hash_mismatch"),
    ("index_anchor_retention_audit_hash_mismatch",
     "index_anchor_retention_audit_hash_mismatch"),
    ("index_anchor_retention_discontinuity_mismatch",
     "index_anchor_retention_discontinuity_mismatch"),
    ("index_anchor_retention_discontinuity_unbound",
     "index_anchor_retention_discontinuity_unbound"),
    ("index_anchor_retention_discontinuity_recompute_owed",
     "index_anchor_retention_discontinuity_recompute_owed"),
    ("index_anchor_discontinuity_phase_incoherent",
     "index_anchor_discontinuity_phase_incoherent"),
    ("index_anchor_retention_chain_gap_unexplained",
     "index_anchor_retention_chain_gap_unexplained"),
    ("index_anchor_binding_role_matrix_violation",
     "index_anchor_binding_role_matrix_violation"),
    ("index_anchor_plan_binding_owed_not_actionable",
     "index_anchor_plan_binding_owed_not_actionable"),
    ("index_anchor_audit_binding_owed_not_actionable",
     "index_anchor_audit_binding_owed_not_actionable"),
    ("retention_index_anchor_binds_audit_hash_"
     "self_reference",
     "retention_index_anchor_binds_audit_hash_"
     "self_reference"),
    ("index_anchor_prev_bound_audit_replay",
     "index_anchor_prev_bound_audit_replay"),
    ("external_proof_anchor_hash_malformed", "external_proof_anchor_hash_malformed"),
    ("external_proof_anchor_hash_mismatch", "external_proof_anchor_hash_mismatch"),
    ("external_proof_anchor_schema_unbound_legacy", "external_proof_anchor_schema_unbound_legacy"),
    ("external_proof_before_anchored_at", "external_proof_before_anchored_at"),
    ("external_proof_before_index_created", "external_proof_before_index_created"),
    ("external_proof_binding_unjudged_not_actionable", "external_proof_binding_unjudged_not_actionable"),
    ("external_proof_certificate_not_valid_at_proven_time", "external_proof_certificate_not_valid_at_proven_time"),
    ("external_proof_chain_ambiguous", "external_proof_chain_ambiguous"),
    ("external_proof_chain_too_deep", "external_proof_chain_too_deep"),
    ("external_proof_chain_unpinned_or_broken", "external_proof_chain_unpinned_or_broken"),
    ("external_proof_imprint_mismatch", "external_proof_imprint_mismatch"),
    ("external_proof_in_future", "external_proof_in_future"),
    ("external_proof_inclusion_path_length_mismatch", "external_proof_inclusion_path_length_mismatch"),
    ("external_proof_inclusion_path_malformed", "external_proof_inclusion_path_malformed"),
    ("external_proof_inclusion_root_mismatch", "external_proof_inclusion_root_mismatch"),
    ("external_proof_intermediate_eku_no_time_stamping", "external_proof_intermediate_eku_no_time_stamping"),
    ("external_proof_issuer_key_usage_no_key_cert_sign", "external_proof_issuer_key_usage_no_key_cert_sign"),
    ("external_proof_issuer_not_ca", "external_proof_issuer_not_ca"),
    ("external_proof_keys_mismatch", "external_proof_keys_mismatch"),
    ("external_proof_leaf_eku_not_sole_critical_time_stamping", "external_proof_leaf_eku_not_sole_critical_time_stamping"),
    ("external_proof_leaf_is_ca", "external_proof_leaf_is_ca"),
    ("external_proof_leaf_key_usage_no_digital_signature", "external_proof_leaf_key_usage_no_digital_signature"),
    ("external_proof_leaf_index_malformed", "external_proof_leaf_index_malformed"),
    ("external_proof_log_id_mismatch", "external_proof_log_id_mismatch"),
    ("external_proof_log_key_malformed", "external_proof_log_key_malformed"),
    ("external_proof_log_key_pin_mismatch", "external_proof_log_key_pin_mismatch"),
    ("external_proof_log_key_unpinned", "external_proof_log_key_unpinned"),
    ("external_proof_not_object", "external_proof_not_object"),
    ("external_proof_path_len_exceeded", "external_proof_path_len_exceeded"),
    ("external_proof_policy_not_allowlisted", "external_proof_policy_not_allowlisted"),
    ("external_proof_root_hash_malformed", "external_proof_root_hash_malformed"),
    ("external_proof_rsa_key_too_large", "external_proof_rsa_key_too_large"),
    ("external_proof_schema_mismatch", "external_proof_schema_mismatch"),
    ("external_proof_signing_time_disagrees_gen_time", "external_proof_signing_time_disagrees_gen_time"),
    ("external_proof_sth_signature_invalid", "external_proof_sth_signature_invalid"),
    ("external_proof_sth_signature_malformed", "external_proof_sth_signature_malformed"),
    ("external_proof_sth_signature_missing", "external_proof_sth_signature_missing"),
    ("external_proof_sth_time_malformed", "external_proof_sth_time_malformed"),
    ("external_proof_token_invalid", "external_proof_token_invalid"),
    ("external_proof_token_malformed", "external_proof_token_malformed"),
    ("external_proof_token_missing", "external_proof_token_missing"),
    ("external_proof_token_signature_invalid", "external_proof_token_signature_invalid"),
    ("external_proof_token_too_large", "external_proof_token_too_large"),
    ("external_proof_tree_size_malformed", "external_proof_tree_size_malformed"),
    ("external_proof_trust_anchor_not_self_signed", "external_proof_trust_anchor_not_self_signed"),
    ("external_proof_trust_anchor_signature_invalid", "external_proof_trust_anchor_signature_invalid"),
    ("external_proof_trust_anchor_unpinned", "external_proof_trust_anchor_unpinned"),
    ("external_proof_trust_without_proof", "external_proof_trust_without_proof"),
    ("external_proof_without_anchor", "external_proof_without_anchor"),
    ("external_proof_certificate_revoked_at_proven_time", "external_proof_certificate_revoked_at_proven_time"),
    ("external_proof_consistency_malformed", "external_proof_consistency_malformed"),
    ("external_proof_consistency_pin_malformed", "external_proof_consistency_pin_malformed"),
    ("external_proof_consistency_prior_larger", "external_proof_consistency_prior_larger"),
    ("external_proof_consistency_prior_pin_mismatch", "external_proof_consistency_prior_pin_mismatch"),
    ("external_proof_consistency_required_missing", "external_proof_consistency_required_missing"),
    ("external_proof_consistency_requirement_malformed", "external_proof_consistency_requirement_malformed"),
    ("external_proof_consistency_root_mismatch", "external_proof_consistency_root_mismatch"),
    ("external_proof_consistency_time_regression", "external_proof_consistency_time_regression"),
    ("external_proof_crl_aki_mismatch", "external_proof_crl_aki_mismatch"),
    ("external_proof_crl_delta_unsupported", "external_proof_crl_delta_unsupported"),
    ("external_proof_crl_issuer_unmatched", "external_proof_crl_issuer_unmatched"),
    ("external_proof_crl_malformed", "external_proof_crl_malformed"),
    ("external_proof_crl_signature_invalid", "external_proof_crl_signature_invalid"),
    ("external_proof_revocation_coverage_incomplete", "external_proof_revocation_coverage_incomplete"),
    ("external_proof_revocation_required_missing", "external_proof_revocation_required_missing"),
    ("external_proof_revocation_requirement_malformed", "external_proof_revocation_requirement_malformed"),
    ("external_proof_certificate_compromise_time_unknown", "external_proof_certificate_compromise_time_unknown"),
    ("external_proof_crl_conflicting", "external_proof_crl_conflicting"),
    ("external_proof_crl_issuer_key_usage_no_crl_sign", "external_proof_crl_issuer_key_usage_no_crl_sign"),
    ("external_proof_crl_number_missing", "external_proof_crl_number_missing"),
    ("external_proof_crl_archive_claim_malformed", "external_proof_crl_archive_claim_malformed"),
    ("external_proof_crl_archive_entry_disappeared", "external_proof_crl_archive_entry_disappeared"),
    ("external_proof_crl_archive_entry_mutated", "external_proof_crl_archive_entry_mutated"),
    ("external_proof_crl_archive_future_crl", "external_proof_crl_archive_future_crl"),
    ("external_proof_crl_archive_next_update_missing", "external_proof_crl_archive_next_update_missing"),
    ("external_proof_crl_archive_no_covering_crl", "external_proof_crl_archive_no_covering_crl"),
    ("external_proof_crl_archive_outside_validity", "external_proof_crl_archive_outside_validity"),
    ("external_proof_crl_archive_pin_malformed", "external_proof_crl_archive_pin_malformed"),
    ("external_proof_crl_archive_pin_missing", "external_proof_crl_archive_pin_missing"),
    ("external_proof_crl_archive_pin_mismatch", "external_proof_crl_archive_pin_mismatch"),
    ("external_proof_crl_archive_pin_not_reached", "external_proof_crl_archive_pin_not_reached"),
    ("external_proof_crl_archive_pin_stale_before_gen_time", "external_proof_crl_archive_pin_stale_before_gen_time"),
    ("external_proof_crl_archive_pin_unmatched", "external_proof_crl_archive_pin_unmatched"),
    ("external_proof_crl_archive_required_missing", "external_proof_crl_archive_required_missing"),
    ("external_proof_crl_archive_scope_mismatch", "external_proof_crl_archive_scope_mismatch"),
    ("external_proof_crl_archive_sequence_gap", "external_proof_crl_archive_sequence_gap"),
    ("external_proof_crl_archive_sequence_missing", "external_proof_crl_archive_sequence_missing"),
    ("external_proof_crl_archive_time_regression", "external_proof_crl_archive_time_regression"),
    ("external_proof_crl_archive_unmatched_crl", "external_proof_crl_archive_unmatched_crl"),
    ("external_proof_crl_freshness_required_missing", "external_proof_crl_freshness_required_missing"),
    ("external_proof_crl_freshness_requirement_malformed", "external_proof_crl_freshness_requirement_malformed"),
    ("external_proof_gossip_consistency_missing", "external_proof_gossip_consistency_missing"),
    ("external_proof_gossip_malformed", "external_proof_gossip_malformed"),
    ("external_proof_gossip_pin_malformed", "external_proof_gossip_pin_malformed"),
    ("external_proof_gossip_pin_mismatch", "external_proof_gossip_pin_mismatch"),
    ("external_proof_gossip_pin_not_presented", "external_proof_gossip_pin_not_presented"),
    ("external_proof_gossip_required_missing", "external_proof_gossip_required_missing"),
    ("external_proof_gossip_requirement_malformed", "external_proof_gossip_requirement_malformed"),
    ("external_proof_gossip_root_mismatch", "external_proof_gossip_root_mismatch"),
    ("external_proof_gossip_time_regression", "external_proof_gossip_time_regression"),
    ("external_proof_log_split_view_detected", "external_proof_log_split_view_detected"),
    ("external_proof_witness_requirement_kind_mismatch", "external_proof_witness_requirement_kind_mismatch"),
    ("external_proof_crl_whole_requirement_kind_mismatch", "external_proof_crl_whole_requirement_kind_mismatch"),
    ("external_proof_crl_archive_whole_partition_mismatch", "external_proof_crl_archive_whole_partition_mismatch"),
    ("external_proof_crl_archive_whole_entry_backdated", "external_proof_crl_archive_whole_entry_backdated"),
    ("external_proof_crl_archive_whole_entry_disappeared", "external_proof_crl_archive_whole_entry_disappeared"),
    ("external_proof_crl_archive_whole_entry_future", "external_proof_crl_archive_whole_entry_future"),
    ("external_proof_crl_archive_whole_entry_mutated", "external_proof_crl_archive_whole_entry_mutated"),
    ("external_proof_crl_whole_requirement_malformed", "external_proof_crl_whole_requirement_malformed"),
    ("external_proof_witness_duplicate_conflict", "external_proof_witness_duplicate_conflict"),
    ("external_proof_witness_head_mismatch", "external_proof_witness_head_mismatch"),
    ("external_proof_witness_malformed", "external_proof_witness_malformed"),
    ("external_proof_witness_pin_log_key", "external_proof_witness_pin_log_key"),
    ("external_proof_witness_pin_malformed", "external_proof_witness_pin_malformed"),
    ("external_proof_witness_pin_mismatch", "external_proof_witness_pin_mismatch"),
    ("external_proof_witness_quorum_malformed", "external_proof_witness_quorum_malformed"),
    ("external_proof_witness_quorum_missing", "external_proof_witness_quorum_missing"),
    ("external_proof_witness_quorum_not_met", "external_proof_witness_quorum_not_met"),
    ("external_proof_witness_required_missing", "external_proof_witness_required_missing"),
    ("external_proof_witness_requirement_malformed", "external_proof_witness_requirement_malformed"),
    ("external_proof_witness_signature_invalid", "external_proof_witness_signature_invalid"),
    ("external_proof_witness_signature_malformed", "external_proof_witness_signature_malformed"),
    ("external_proof_witness_unknown", "external_proof_witness_unknown"),
    ("external_proof_crl_archive_whole_entry_reason_unknown", "external_proof_crl_archive_whole_entry_reason_unknown"),
    ("external_proof_crl_archive_next_update_gap", "external_proof_crl_archive_next_update_gap"),
    ("external_proof_crl_archive_whole_pruning_gate_missing", "external_proof_crl_archive_whole_pruning_gate_missing"),
    ("external_proof_crl_archive_whole_pruning_gate_future", "external_proof_crl_archive_whole_pruning_gate_future"),
    ("external_proof_crl_archive_whole_pruning_gate_regression", "external_proof_crl_archive_whole_pruning_gate_regression"),
    ("external_proof_crl_archive_whole_pruned_entry_reappeared", "external_proof_crl_archive_whole_pruned_entry_reappeared"),
    ("external_proof_crl_expired_pruning_requirement_malformed", "external_proof_crl_expired_pruning_requirement_malformed"),
    ("external_proof_crl_expired_pruning_assertion_pin_malformed", "external_proof_crl_expired_pruning_assertion_pin_malformed"),
    ("external_proof_crl_expired_pruning_assertion_requirement_malformed", "external_proof_crl_expired_pruning_assertion_requirement_malformed"),
    ("external_proof_crl_expired_pruning_assertion_required_missing", "external_proof_crl_expired_pruning_assertion_required_missing"),
    ("external_proof_crl_expired_pruning_assertion_pin_missing", "external_proof_crl_expired_pruning_assertion_pin_missing"),
    ("external_proof_crl_expired_pruning_assertion_pin_unmatched", "external_proof_crl_expired_pruning_assertion_pin_unmatched"),
    ("external_proof_crl_expired_pruning_assertion_pin_mismatch", "external_proof_crl_expired_pruning_assertion_pin_mismatch"),
    ("external_proof_crl_expired_pruning_assertion_pin_not_reached", "external_proof_crl_expired_pruning_assertion_pin_not_reached"),
    ("external_proof_crl_expired_pruning_assertion_pin_unallowed", "external_proof_crl_expired_pruning_assertion_pin_unallowed"),
    ("external_proof_crl_expired_pruning_assertion_pin_conflicts_whole_required", "external_proof_crl_expired_pruning_assertion_pin_conflicts_whole_required"),
    ("external_proof_crl_expired_pruning_assertion_conflicting", "external_proof_crl_expired_pruning_assertion_conflicting"),
    ("external_proof_witness_consistency_malformed", "external_proof_witness_consistency_malformed"),
    ("external_proof_witness_consistency_prior_larger", "external_proof_witness_consistency_prior_larger"),
    ("external_proof_witness_consistency_required_missing", "external_proof_witness_consistency_required_missing"),
    ("external_proof_witness_consistency_requirement_malformed", "external_proof_witness_consistency_requirement_malformed"),
    ("external_proof_witness_consistency_root_mismatch", "external_proof_witness_consistency_root_mismatch"),
    ("external_proof_live_allowed_claimed",
     "external_proof_live_allowed_claimed"),
    ("external_proof_promotion_authorized_claimed",
     "external_proof_promotion_authorized_claimed"),
    ("external_proof_sent_claimed",
     "external_proof_sent_claimed"),
    ("external_proof_external_send_claimed",
     "external_proof_external_send_claimed"),
    ("external_proof_deleted_claimed",
     "external_proof_deleted_claimed"),
    ("index_anchor_proof_aliased_across_roles",
     "index_anchor_proof_aliased_across_roles"),
)
ANCHOR_FINDING_CLASSES = {
    klass for prefix, klass in ROTATION_FINDING_CLASSES
    if prefix.startswith(("index_anchor", "before_index_anchor",
                          "audit_index_anchor",
                          "retention_index_anchor",
                          "external_proof"))}
# Legacy receipt shapes whose remedy is re-minting from the
# bundles, enumerated exactly: other receipt_legacy_* classes
# (identity_key_id) keep their active-generation remedy.
REMINT_FINDING_CLASSES = {
    "receipt_legacy_policy_allow_demo_identity_change_unbound",
    "receipt_legacy_health_identity_drift_unbound",
    "receipt_legacy_continuity_identity_unbound"}
# Closed suffix grammar after a rotation prefix: env /
# entry location / field names only. Arbitrary suffix
# text (even secret-shaped) is not collapse-accepted.
_ROTATION_SUFFIX = re.compile(
    r"^(?::(?:demo|real|contest|unknown|current|before|audit|retention|login_hmac|"
    r"server_hmac|key_generation_absent|"
    r"entry_\d{1,6}(?:->entry_\d{1,6})?))*$")
_ROTATION_WRAPPERS = (
    "alert_verify:", "current_verify:", "archive:",
    "current:", "previous:", "before:", "audit:",
    "retention:", "retention_audit_verify:",
    "retention_plan_verify:",
    "health:", "continuity:", "receipt_authentic_but_blocked:",
    "receipt_authentic_but_inconsistent:")
_ENTRY_WRAPPER = re.compile(r"^entry_\d{1,6}:")


def rotation_finding_class(item):
    """Closed rotation class for a (wrapped) finding, or None."""
    if not isinstance(item, str) or len(item) > 500:
        return None
    nested = item
    for _ in range(8):
        stripped = nested
        for wrapper in _ROTATION_WRAPPERS:
            if stripped.startswith(wrapper):
                stripped = stripped[len(wrapper):]
                break
        match = _ENTRY_WRAPPER.match(stripped)
        if match:
            stripped = stripped[match.end():]
        if stripped == nested:
            break
        nested = stripped
    if nested in {k for _, k in ROTATION_FINDING_CLASSES}:
        return nested
    for prefix, klass in ROTATION_FINDING_CLASSES:
        if nested == prefix:
            return klass
        if nested.startswith(prefix + ":") and \
                _ROTATION_SUFFIX.match(nested[len(prefix):]):
            return klass
    return None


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


def normalize_delivery_policy(policy=None) -> dict:
    """Strictly validate a delivery policy; refuse, never guess."""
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


def _decision_fields(alert_receipt):
    """Digest/closed-vocab fields of a decision, or refuse."""
    if not isinstance(alert_receipt, dict):
        raise ValueError("alert_receipt_must_be_object")
    alert_hash = alert_receipt.get("alert_hash")
    current = alert_receipt.get("current") \
        if isinstance(alert_receipt.get("current"), dict) else {}
    fingerprint = current.get("fingerprint")
    action = alert_receipt.get("action")
    level = alert_receipt.get("escalation_level")
    if not _is_digest(alert_hash):
        raise ValueError("alert_hash_must_be_digest")
    if not _is_digest(fingerprint):
        raise ValueError("alert_fingerprint_must_be_digest")
    if action not in ACTIONS:
        raise ValueError("alert_action_outside_closed_vocab")
    if not isinstance(level, int) or isinstance(level, bool) \
            or not 0 <= level <= 3:
        raise ValueError("alert_level_out_of_range")
    return alert_hash, fingerprint, action, level


def build_delivery_record(alert_receipt, *, channel,
                          sender_digest, outcome,
                          attempted_at,
                          provider_message_digest=None,
                          transport_source="owner_declared",
                          sender_return_valid=True) -> dict:
    """Hash-bound declared delivery record; digest-only sender.

    Refuses (``ValueError``) anything outside the closed
    vocabularies, a raw sender string, or a channel/source
    pair that would let a fixture pose as owner transport.
    Building a record sends nothing.
    """
    alert_hash, fingerprint, action, level = \
        _decision_fields(alert_receipt)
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
    if provider_message_digest is not None and \
            not _is_digest(provider_message_digest):
        raise ValueError(
            "provider_message_must_be_digest_or_null")
    if not isinstance(attempted_at, datetime) \
            or attempted_at.tzinfo is None:
        raise ValueError("attempted_at_must_be_aware_datetime")
    if not isinstance(sender_return_valid, bool):
        raise ValueError("sender_return_valid_must_be_bool")
    record = {
        "schema": RECORD_SCHEMA,
        "alert_hash": alert_hash,
        "fingerprint": fingerprint,
        "action": action,
        "escalation_level": level,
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


def dispatch_via_injected_sender(alert_receipt, sender, *,
                                 channel, sender_digest,
                                 now=None,
                                 transport_source="owner_declared"
                                 ) -> dict:
    """Hand a digest-only payload to an owner-injected sender.

    This is the only dispatch path and it contains no
    transport: ``sender`` is owner code, called once with
    digests and closed-vocab fields only (no address, no raw
    identity, no message body).  It must return exactly
    ``{"outcome": ..., "provider_message_digest": ...}``;
    a raise becomes a ``failed`` record and a malformed
    return an ``unknown`` record, both named in the record
    via ``sender_return_valid`` -- the exception text is
    never echoed.  Dispatch for a decision that required no
    delivery is refused before the sender is touched.
    """
    alert_hash, fingerprint, action, level = \
        _decision_fields(alert_receipt)
    if action not in _REQUIRED_ACTIONS:
        raise ValueError(
            f"delivery_not_required_for_action:{action}")
    if not callable(sender):
        raise ValueError("sender_must_be_injected_callable")
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    payload = {
        "schema": RECORD_SCHEMA,
        "alert_hash": alert_hash,
        "fingerprint": fingerprint,
        "severity": alert_receipt.get("severity")
        if alert_receipt.get("severity") in SEVERITIES
        else None,
        "escalation_level": level,
        "action": action,
        "decided_at": alert_receipt.get("decided_at")
        if isinstance(alert_receipt.get("decided_at"), str)
        else None,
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
                and (result.get("provider_message_digest")
                     is None or _is_digest(
                         result["provider_message_digest"])):
            outcome = result["outcome"]
            provider_digest = result[
                "provider_message_digest"]
        else:
            return_valid = False
    return build_delivery_record(
        alert_receipt, channel=channel,
        sender_digest=sender_digest, outcome=outcome,
        attempted_at=now,
        provider_message_digest=provider_digest,
        transport_source=transport_source,
        sender_return_valid=return_valid)


def _record_findings(label, record, *, alert_hash, fingerprint,
                     action, level, decided_at, now,
                     seen_record_hashes, seen_provider):
    """Structural/claim findings for one declared record."""
    findings = []
    scan: list[str] = []
    _scan_index(record, label, 0, [0], scan)
    findings += [f.replace("index", label, 1) for f in scan]
    if set(record) != _RECORD_KEYS:
        findings.append(f"{label}_keys_mismatch")
    if record.get("schema") != RECORD_SCHEMA:
        findings.append(f"{label}_schema_mismatch")
    if record.get("alert_hash") != alert_hash:
        findings.append(f"{label}_alert_hash_mismatch")
    if record.get("fingerprint") != fingerprint:
        findings.append(f"{label}_fingerprint_mismatch")
    if record.get("action") != action:
        findings.append(f"{label}_action_mismatch")
    if record.get("escalation_level") != level:
        findings.append(f"{label}_level_mismatch")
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
        if decided_at is not None and attempted < decided_at:
            findings.append(f"{label}_attempted_before_decision")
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
    return {
        "record_hash": record.get("record_hash")
        if isinstance(record.get("record_hash"), str) else None,
        "channel": record.get("channel")
        if record.get("channel") in CHANNELS else None,
        "transport_source": record.get("transport_source")
        if record.get("transport_source") in TRANSPORT_SOURCES
        else None,
        "outcome": record.get("outcome")
        if record.get("outcome") in OUTCOMES else None,
        "attempted_at": record.get("attempted_at")
        if isinstance(record.get("attempted_at"), str) else None,
        "sender_digest": record.get("sender_digest")
        if _is_digest(record.get("sender_digest")) else None,
    }


def audit_health_alert_delivery(
        alert_receipt, health_receipts, bundles,
        delivery_records=None, acknowledgements=None, *,
        index=None, retention_plan=None, retention_audit=None,
        before_bundles=None, before_index=None,
        audit_index=None, continuity_receipt=None,
        archive_verdict=None, prior_alert=None,
        alert_acknowledgements=None,
        now=None, policy=None, alert_policy=None,
        health_policy=None, identity_key=None, identity_keys=None,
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
    """Audit declared delivery/ack against the recomputed decision.

    ``alert_acknowledgements`` are the acks the *decision* was
    made with (recomputation inputs); ``acknowledgements``
    are the acks declared after delivery, audited here.
    Garbage inputs never crash the audit: they are named
    inconsistent and excluded.  An invalid policy raises
    ``ValueError``.  Nothing is sent, ever.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    policy = normalize_delivery_policy(policy)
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

    chain = dict(
        index=index, retention_plan=retention_plan,
        retention_audit=retention_audit,
        before_bundles=before_bundles,
        before_index=before_index, audit_index=audit_index,
        continuity_receipt=continuity_receipt,
        archive_verdict=archive_verdict,
        prior_alert=prior_alert,
        acknowledgements=alert_acknowledgements,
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
    if not isinstance(alert_receipt, dict):
        inconsistent.append("alert_receipt_not_object")
        alert_receipt = {}
    verdict = verify_health_alert(
        alert_receipt, health_receipts, bundles, now=now,
        policy=alert_policy, **chain)
    decided_at = _parse_time(alert_receipt.get("decided_at"))
    recomputed = None
    if decided_at is not None:
        try:
            recomputed = evaluate_health_alert(
                health_receipts, bundles, now=decided_at,
                policy=alert_policy
                if alert_policy is not None
                else alert_receipt.get("policy"), **chain)
        except (ValueError, OverflowError, RecursionError, MemoryError) as exc:
            inconsistent.append(
                f"alert_policy_invalid:{exc}")
    if verdict["status"] == "inconsistent":
        inconsistent.append("alert_decision_inconsistent")
        inconsistent += [
            f"alert_verify:{f}"
            for f in verdict["inconsistent_findings"]]
        reasons.append("tampered_decision_cannot_be_delivered")
    elif verdict["status"] == "blocked":
        # Authentic blocked decision: delivery is still owed
        # exactly as decided.  The decision's own block is
        # named as a warning, not propagated: this audit's
        # status grades delivery evidence, and a page decided
        # from blocked evidence can still be delivered and
        # acked completely.  (An inconsistent decision above
        # does block: its requirement cannot be trusted.)
        warnings.append("alert_decision_blocked_authentic")
        reasons.append("blocked_decision_still_owes_delivery")
        # Rotation classes are the one blocked-evidence
        # class named through delivery (as warnings, so a
        # delivered page still grades delivery complete):
        # otherwise a rotation-blocked archive reaches the
        # watch with no rotation finding at all and a
        # fingerprint baseline silently absorbs it.
        _rotation = sorted({
            klass for klass in (
                rotation_finding_class(f) for f in
                verdict.get("blocked_findings", [])
                + verdict.get("inconsistent_findings", []))
            if klass})
        warnings += _rotation
        if any(k in REMINT_FINDING_CLASSES
               for k in _rotation):
            owed.append("receipt_remint_owed")
        if any(k in ANCHOR_FINDING_CLASSES
               for k in _rotation):
            owed.append("external_index_anchor_owed")
        if any(k not in REMINT_FINDING_CLASSES
               and k not in ANCHOR_FINDING_CLASSES
               for k in _rotation):
            owed.append(
                "active_generation_capture_or_rebind_proof")
            if any(k.startswith("identity_binding_")
                   for k in _rotation):
                owed.append("identity_binding_rebind_owed")

    truth = recomputed or {}
    alert_hash = truth.get("alert_hash")
    fingerprint = (truth.get("current") or {}).get(
        "fingerprint")
    action = truth.get("action")
    level = truth.get("escalation_level")
    severity = truth.get("severity")
    required = action in _REQUIRED_ACTIONS

    # --- Declared delivery records: checked, and excluded
    # from every count when invalid. ---
    if delivery_records is None:
        delivery_records = []
    if not isinstance(delivery_records, (list, tuple)):
        inconsistent.append("delivery_records_not_list")
        delivery_records = []
    if len(delivery_records) > _MAX_RECORDS:
        inconsistent.append("delivery_records_too_many")
        delivery_records = list(delivery_records)[:_MAX_RECORDS]
    valid_records = []
    seen_record_hashes: set = set()
    seen_provider: set = set()
    for position, record in enumerate(delivery_records):
        label = f"delivery_{position}"
        if not isinstance(record, dict):
            inconsistent.append(f"{label}_not_object")
            continue
        findings = _record_findings(
            label, record, alert_hash=alert_hash,
            fingerprint=fingerprint, action=action,
            level=level, decided_at=decided_at, now=now,
            seen_record_hashes=seen_record_hashes,
            seen_provider=seen_provider)
        if findings:
            inconsistent += findings
        else:
            valid_records.append(record)
    fixture_records = [
        r for r in valid_records
        if r["transport_source"] == "fixture"]
    owner_records = [
        r for r in valid_records
        if r["transport_source"] != "fixture"]
    delivered = [r for r in owner_records
                 if r["outcome"] == "delivered"]
    accepted = [r for r in owner_records
                if r["outcome"] in ("accepted", "unknown")]
    failed = [r for r in owner_records
              if r["outcome"] in ("failed", "bounced")]
    first_delivered_at = None
    delivery_delay = None
    if delivered and decided_at is not None:
        first = min(
            delivered,
            key=lambda r: _parse_time(r["attempted_at"]))
        first_delivered_at = first["attempted_at"]
        delivery_delay = int((
            _parse_time(first["attempted_at"])
            - decided_at).total_seconds())

    if verdict["status"] == "inconsistent" \
            or recomputed is None:
        state = "inconsistent"
    elif not required:
        sent_anyway = [r for r in owner_records
                       if r["outcome"] in
                       ("delivered", "accepted")]
        if sent_anyway:
            inconsistent.append(
                "delivery_sent_when_not_required")
            reasons.append(
                "transport_sent_what_decision_forbade")
            state = "inconsistent"
        else:
            if fixture_records:
                warnings.append(
                    "fixture_delivery_for_not_required_decision")
            state = "suppressed_not_sent" \
                if action in _SUPPRESSED_ACTIONS \
                else "not_required"
            reasons.append("no_delivery_required")
    elif delivered:
        state = "delivered_declared"
        reasons.append("required_delivery_declared")
        if delivery_delay is not None and delivery_delay > \
                policy["max_delivery_delay_seconds"]:
            warnings.append("delivery_exceeded_sla")
            reasons.append("delivered_late")
        if fixture_records:
            warnings.append(
                "fixture_records_present_not_counted")
    elif accepted:
        state = "accepted_unconfirmed"
        if policy["allow_accepted_as_delivered"] and any(
                r["outcome"] == "accepted" for r in accepted):
            warnings.append(
                "accepted_counted_as_delivered_by_policy")
            reasons.append("accepted_unconfirmed_by_policy")
        else:
            blocked.append("delivery_accepted_unconfirmed")
            owed.append("delivery_confirmation")
            reasons.append("accepted_is_not_delivered")
    elif failed:
        state = "failed"
        blocked.append("delivery_failed")
        owed.append("owner_transport_retry")
        reasons.append("all_delivery_attempts_failed")
    elif fixture_records:
        state = "fixture_only"
        blocked.append("fixture_delivery_is_not_live_delivery")
        owed.append("owner_transport_delivery")
        reasons.append("fixture_never_satisfies_delivery")
    else:
        state = "undelivered"
        blocked.append("required_delivery_missing")
        owed.append("owner_transport_delivery")
        reasons.append("decided_alert_not_delivered")

    # --- Acknowledgements: declared, digest-only actor,
    # bounded; ack is not fixed, ever. ---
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
        if not isinstance(ack, dict) \
                or set(ack) != _ACK_KEYS:
            inconsistent.append(f"{label}_keys_mismatch")
            continue
        findings = []
        if not _is_digest(ack.get("fingerprint")):
            findings.append(f"{label}_fingerprint_invalid")
        if not _is_digest(ack.get("actor_digest")):
            findings.append(f"{label}_actor_must_be_digest")
        acked = _parse_time(ack.get("acked_at"))
        expires = _parse_time(ack.get("expires_at"))
        if acked is None or expires is None:
            findings.append(f"{label}_time_invalid")
        else:
            if expires <= acked:
                findings.append(
                    f"{label}_expires_not_after_acked")
            if (expires - acked).total_seconds() > \
                    policy["ack_max_seconds"]:
                findings.append(
                    f"{label}_duration_exceeds_max")
            if (acked - now).total_seconds() > 60:
                findings.append(f"{label}_acked_in_future")
            if decided_at is not None and acked < decided_at:
                findings.append(f"{label}_before_decision")
        if findings:
            inconsistent += findings
            continue
        if ack["fingerprint"] != fingerprint:
            warnings.append(
                "acknowledgement_fingerprint_mismatch_ignored")
            continue
        ack_summary["present"] = True
        if earliest_ack is None or acked < earliest_ack[0]:
            earliest_ack = (acked, expires, ack)
        if acked <= now < expires:
            ack_summary.update({
                "active": True,
                "actor_digest": ack["actor_digest"],
                "acked_at": _iso(acked),
                "expires_at": _iso(expires),
            })
        elif now >= expires:
            ack_summary["expired"] = True
    if earliest_ack is not None and decided_at is not None:
        ack_summary["ack_delay_seconds"] = int(
            (earliest_ack[0] - decided_at).total_seconds())
        if not ack_summary["active"]:
            ack_summary["acked_at"] = _iso(earliest_ack[0])
            ack_summary["expires_at"] = _iso(earliest_ack[1])
            ack_summary["actor_digest"] = \
                earliest_ack[2]["actor_digest"]
    if ack_summary["present"] and required \
            and state not in ("delivered_declared",
                              "accepted_unconfirmed"):
        inconsistent.append("acknowledgement_without_delivery")
        reasons.append("cannot_ack_undelivered_alert")
        if state != "inconsistent":
            state = "inconsistent"
    if ack_summary["active"] and required:
        owed.append("fresh_health_score_to_prove_recovery")
        reasons.append("acknowledgement_is_not_recovery")
    if ack_summary["expired"] and not ack_summary["active"] \
            and required \
            and state == "delivered_declared":
        warnings.append("acknowledgement_expired")
        owed.append("owner_renotification_decision")

    # --- Ack SLA: a page unacked past its SLA is blocked,
    # however green the delivery record. ---
    ack_sla = None
    if required and level == 3:
        ack_sla = policy["page_ack_sla_seconds"]
    elif required and level == 2 \
            and policy["require_ack_for_escalate"]:
        ack_sla = policy["escalate_ack_sla_seconds"]
    if ack_sla is not None and decided_at is not None \
            and state == "delivered_declared":
        delay = ack_summary["ack_delay_seconds"]
        if delay is not None and delay > ack_sla:
            warnings.append("acknowledgement_exceeded_sla")
            reasons.append("acked_late")
        elif delay is None and \
                (now - decided_at).total_seconds() > ack_sla:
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
        if state != "inconsistent" and required:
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
        "identity_key_present": isinstance(
            identity_key, str)
        and len(identity_key.encode()) >= 32,
        "identity_key_id": _identity_key_id(identity_key),
        "alert": {
            "alert_hash": alert_receipt.get("alert_hash")
            if isinstance(
                alert_receipt.get("alert_hash"), str) else None,
            "recomputed_alert_hash": alert_hash,
            "decided_at": alert_receipt.get("decided_at")
            if isinstance(
                alert_receipt.get("decided_at"), str) else None,
            "verify_status": verdict["status"],
            "severity": severity,
            "escalation_level": level,
            "action": action,
            "fingerprint": fingerprint,
            **({"index_anchors":
                recomputed["current"]["index_anchors"]}
               if recomputed and isinstance(
                   recomputed.get("current"), dict)
               and isinstance(
                   recomputed["current"].get("index_anchors"),
                   dict) else {}),
        },
        "delivery": {
            "required": required,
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
            "refusal":
                "terminal_health_alert_delivery_audit_"
                "never_sends",
        },
        "claim_scope": CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["delivery_audit_hash"] = _hash(receipt)
    return receipt


def verify_health_alert_delivery(
        receipt, alert_receipt, health_receipts, bundles,
        delivery_records=None, acknowledgements=None, *,
        index=None, retention_plan=None, retention_audit=None,
        before_bundles=None, before_index=None,
        audit_index=None, continuity_receipt=None,
        archive_verdict=None, prior_alert=None,
        alert_acknowledgements=None,
        now=None, policy=None, alert_policy=None,
        health_policy=None, identity_key=None, identity_keys=None,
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
    """Recompute a delivery audit; compare exact, never soften.

    Recomputation happens at the receipt's own ``audited_at``
    (a caller ``now`` only bounds future-dating).  A forged
    delivered state, a forged acknowledgement, a
    condition-fixed claim, and deleted/sent/live/promotion
    claims are inconsistent by name.  An authentic blocked or
    inconsistent audit verifies as exactly that.
    """
    inconsistent: list[str] = []
    if not isinstance(receipt, dict):
        inconsistent.append("receipt_not_object")
        receipt = {}
    scan: list[str] = []
    _scan_index(receipt, "receipt", 0, [0], scan)
    inconsistent += [f.replace("index", "receipt", 1)
                     for f in scan]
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
            or not (receipt.get("identity_key_id") is None
                    or (isinstance(
                        receipt.get("identity_key_id"), str)
                        and _KEY_ID_RE.match(
                            receipt["identity_key_id"]))) \
            or (receipt.get("identity_key_present") is True) \
            != (receipt.get("identity_key_id") is not None)) and not _legacy_receipt:
        inconsistent.append(
            "receipt_identity_key_binding_incoherent")
    if receipt.get("schema") != SCHEMA:
        inconsistent.append("receipt_schema_mismatch")
    if receipt.get("status") not in STATUSES:
        inconsistent.append("receipt_status_outside_closed_vocab")
    delivery = receipt.get("delivery") \
        if isinstance(receipt.get("delivery"), dict) else {}
    if delivery.get("state") not in DELIVERY_STATES:
        inconsistent.append(
            "receipt_delivery_state_outside_closed_vocab")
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
            if k != "delivery_audit_hash"}
    if not _is_digest(receipt.get("delivery_audit_hash")) \
            or receipt["delivery_audit_hash"] != _hash(body):
        inconsistent.append("delivery_audit_hash_mismatch")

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
        try:
            recomputed = audit_health_alert_delivery(
                alert_receipt, health_receipts, bundles,
                delivery_records, acknowledgements,
                index=index, retention_plan=retention_plan,
                retention_audit=retention_audit,
                before_bundles=before_bundles,
                before_index=before_index,
                audit_index=audit_index,
                continuity_receipt=continuity_receipt,
                archive_verdict=archive_verdict,
                prior_alert=prior_alert,
                alert_acknowledgements=alert_acknowledgements,
                now=audited_at,
                policy=policy if policy is not None
                else receipt.get("policy"),
                alert_policy=alert_policy,
                health_policy=health_policy,
                identity_key=identity_key,
                identity_keys=identity_keys,
                rebind_proofs=rebind_proofs,
                bundle_paths=bundle_paths,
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
        for key in sorted(_RECEIPT_KEYS
                          - {"delivery_audit_hash"}):
            if receipt.get(key) != recomputed[key]:
                if key == "identity_key_id" \
                        and _legacy_receipt:
                    blocked.append("receipt_legacy_identity_key_id_unbound")
                    continue
                if key == "identity_key_present" \
                        and receipt.get(key) is True \
                        and recomputed[key] is False:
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
                    blocked.append(
                        "receipt_identity_key_"
                        "generation_mismatch")
                    continue
                if not _key_blocked:
                    inconsistent.append(
                        f"receipt_{key}_mismatch")
        if delivery.get("state") == "delivered_declared" \
                and recomputed["delivery"]["state"] != \
                "delivered_declared":
            inconsistent.append(
                "delivery_state_forged_delivered_below_"
                f"{recomputed['delivery']['state']}")
        if ack.get("active") is True \
                and recomputed["acknowledgement"]["active"] \
                is not True:
            inconsistent.append("acknowledgement_forged")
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
        "delivery_audit_hash":
            receipt.get("delivery_audit_hash")
            if isinstance(
                receipt.get("delivery_audit_hash"), str)
            else None,
        "recomputed_delivery_audit_hash":
            recomputed["delivery_audit_hash"]
            if recomputed else None,
        "receipt_status": recomputed["status"]
        if recomputed else None,
        "delivery_state": recomputed["delivery"]["state"]
        if recomputed else None,
        "escalation_level":
            recomputed["alert"]["escalation_level"]
            if recomputed else None,
        "action": recomputed["alert"]["action"]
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
