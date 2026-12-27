"""Per-role external proof threading + proven_at deadline.

Proofs verify only against operator-pinned trust; a
proven role discharges provenance owed, keeps the
revocation/consistency residual, and never flips live.
proven_at is the trusted clock for plan/audit deadlines:
late anchoring blocks even when declared anchored_at
looks timely. Alert/delivery/watch summaries carry
anchored only with proven keys riding along.
"""
import copy
import hashlib
import json
from datetime import timedelta

from goldenswing.execution.terminal_continuity import (
    monitor_continuity, verify_continuity)
from goldenswing.execution.terminal_health import (
    score_terminal_health)
from goldenswing.execution.terminal_health_alert import (
    evaluate_health_alert)
from goldenswing.execution.terminal_health_alert_delivery \
    import audit_health_alert_delivery, rotation_finding_class
from goldenswing.execution.terminal_health_alert_delivery_watch \
    import watch_health_alert_delivery
from goldenswing.execution.terminal_retention_audit import (
    audit_retention)
from goldenswing.execution.terminal_snapshot_archive import (
    anchor_summary_coherent, build_archive_index,
    build_index_anchor)
from goldenswing.execution.terminal_snapshot_retention import (
    plan_retention)
from test_terminal_continuity import (
    AUDIT_NOW, KEY, NOW, PLAN_NOW, POLICY, demo_real_middle)
from test_terminal_external_proof import _EdKey, _transparency

HOUR = timedelta(hours=1)


def _scenario(*, before_sth=None, audit_sth=None,
              retention_sth=None):
    bundles = demo_real_middle()
    before_index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=4),
        identity_key=KEY)
    before_anchor = build_index_anchor(
        before_index, anchored_at=NOW + timedelta(hours=5),
        role="before", schema_v3=True, now=PLAN_NOW)
    plan = plan_retention(
        bundles, index=before_index, now=PLAN_NOW,
        policy=POLICY, identity_key=KEY,
        before_index_anchor=before_anchor)
    remaining = [bundles[0], bundles[2], bundles[3]]
    rebuilt = build_archive_index(
        remaining, created_at=PLAN_NOW + HOUR,
        identity_key=KEY)
    audit_anchor = build_index_anchor(
        rebuilt, anchored_at=PLAN_NOW + 2 * HOUR,
        role="audit", retention_plan=plan, schema_v3=True,
        now=AUDIT_NOW)
    audit = audit_retention(
        plan, bundles, remaining, before_index=before_index,
        current_index=rebuilt, now=AUDIT_NOW,
        identity_key=KEY, before_index_anchor=before_anchor)
    retention_anchor = build_index_anchor(
        rebuilt, anchored_at=AUDIT_NOW + timedelta(minutes=30),
        role="retention", retention_plan=plan,
        retention_audit=audit, before_index=before_index,
        schema_v3=True, now=AUDIT_NOW + HOUR)
    current_anchor = build_index_anchor(
        rebuilt, anchored_at=AUDIT_NOW + timedelta(minutes=50),
        role="current", schema_v3=True,
        now=AUDIT_NOW + HOUR)
    log_key = _EdKey()
    proofs = {}
    trust = None
    for role, anchor, sth in (
            ("current", current_anchor,
             AUDIT_NOW + timedelta(minutes=55)),
            ("before", before_anchor,
             before_sth or NOW + timedelta(hours=5,
                                           minutes=30)),
            ("audit", audit_anchor,
             audit_sth or PLAN_NOW + timedelta(hours=2,
                                               minutes=30)),
            ("retention", retention_anchor,
             retention_sth
             or AUDIT_NOW + timedelta(minutes=40))):
        proof, trust, _ = _transparency(
            anchor, log_key=log_key, sth_time=sth)
        proofs[role] = proof
    chain = dict(
        index=rebuilt, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, audit_index=rebuilt,
        identity_key=KEY,
        index_anchor=current_anchor,
        before_index_anchor=before_anchor,
        audit_index_anchor=audit_anchor,
        retention_index_anchor=retention_anchor,
        index_external_proof=proofs["current"],
        before_index_external_proof=proofs["before"],
        audit_index_external_proof=proofs["audit"],
        retention_index_external_proof=proofs["retention"],
        external_trust=trust)
    return remaining, chain, proofs, trust


def test_per_role_proofs_thread_continuity_health_alert():
    remaining, chain, _proofs, _trust = _scenario()
    receipt = monitor_continuity(
        remaining, now=AUDIT_NOW + 2 * HOUR, **chain)
    anchors = receipt["archive"]["index_anchors"]
    for role in ("current", "before", "audit", "retention"):
        assert anchors[role]["anchored"] is True, (
            role, anchors[role])
        assert anchors[role]["externality"] == \
            "proven_transparency"
        assert anchors[role]["proven_at"]
    assert "external_anchor_provenance_owed" \
        not in receipt["owed"]
    assert "external_proof_log_consistency_owed" \
        in receipt["owed"]
    assert receipt["live_allowed"] is False
    # Verify recompute needs the same proof inputs.
    verdict = verify_continuity(
        receipt, remaining, now=AUDIT_NOW + 2 * HOUR, **chain)
    assert "receipt_archive_mismatch" not in \
        verdict["inconsistent_findings"], verdict
    stripped = dict(chain)
    for key in list(stripped):
        if "external_proof" in key or key == "external_trust":
            stripped[key] = None
    verdict = verify_continuity(
        receipt, remaining, now=AUDIT_NOW + 2 * HOUR,
        **stripped)
    assert verdict["status"] == "inconsistent"
    # Health + alert + delivery summaries carry proven.
    health = score_terminal_health(
        remaining, now=AUDIT_NOW + 2 * HOUR, **chain)
    assert health["archive"]["index_anchors"]["before"][
        "anchored"] is True
    alert = evaluate_health_alert(
        [health], remaining, now=AUDIT_NOW + 2 * HOUR,
        **chain)
    summary = alert["current"]["index_anchors"]
    for role in ("current", "before", "audit", "retention"):
        assert summary[role]["anchored"] is True, summary
        assert summary[role]["externality"] == \
            "proven_transparency"
        assert summary[role]["trust_pin"]
        assert anchor_summary_coherent(role, summary[role])
    delivery = audit_health_alert_delivery(
        alert, [health], remaining, [], [],
        now=AUDIT_NOW + 2 * HOUR, **chain)
    assert delivery["alert"]["index_anchors"] == summary
    assert delivery["live_allowed"] is False


def test_proven_at_deadline_blocks_late_anchoring():
    # Before proof obtained after the plan: declared
    # anchored_at is timely, proven_at is not.
    remaining, chain, _p, _t = _scenario(
        before_sth=PLAN_NOW + HOUR)
    receipt = monitor_continuity(
        remaining, now=AUDIT_NOW + 2 * HOUR, **chain)
    assert receipt["status"] == "blocked"
    assert "before_index_anchor_proven_after_plan" \
        in receipt["findings"]
    before = receipt["archive"]["index_anchors"]["before"]
    assert before["anchored"] is False
    assert before["declared_match"] is False
    assert not str(before["externality"]).startswith(
        "proven_")
    assert rotation_finding_class(
        "before_index_anchor_proven_after_plan") == \
        "index_anchor_proven_after_bound"
    # Audit proof after the audit instant.
    remaining, chain, _p, _t = _scenario(
        audit_sth=AUDIT_NOW + timedelta(minutes=30))
    receipt = monitor_continuity(
        remaining, now=AUDIT_NOW + 2 * HOUR, **chain)
    assert "audit_index_anchor_proven_after_audit" \
        in receipt["findings"]
    assert receipt["archive"]["index_anchors"]["audit"][
        "anchored"] is False
    # Retention proof before the audit it binds.
    remaining, chain, _p, _t = _scenario(
        retention_sth=AUDIT_NOW - timedelta(minutes=30))
    receipt = monitor_continuity(
        remaining, now=AUDIT_NOW + 2 * HOUR, **chain)
    assert "retention_index_anchor_proven_before_audit" \
        in receipt["findings"] or any(
            "before_anchored_at" in f
            for f in receipt["findings"])


def test_trust_without_proof_and_proof_transplant_block():
    remaining, chain, proofs, trust = _scenario()
    trust_only = dict(chain)
    for key in list(trust_only):
        if "external_proof" in key:
            trust_only[key] = None
    receipt = monitor_continuity(
        remaining, now=AUDIT_NOW + 2 * HOUR, **trust_only)
    assert "external_proof_trust_without_proof" \
        in receipt["findings"]
    assert receipt["status"] == "blocked"
    # Same proof presented for two roles: aliasing.
    aliased = dict(chain)
    aliased["before_index_external_proof"] = proofs["audit"]
    receipt = monitor_continuity(
        remaining, now=AUDIT_NOW + 2 * HOUR, **aliased)
    assert any("proof_aliased_across_roles" in f
               for f in receipt["findings"])
    assert receipt["archive"]["index_anchors"]["before"][
        "anchored"] is False
    # Claimed-flag findings are classified downstream.
    for flag in ("live_allowed", "promotion_authorized",
                 "sent", "external_send", "deleted"):
        assert rotation_finding_class(
            f"external_proof_{flag}_claimed") is not None


def _delivery_receipt(at, anchors):
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            normalize_delivery_policy)
    body = {
        "schema":
            "goldenswing-terminal-health-alert-delivery/1",
        "status": "complete", "ok": True,
        "audited_at": at.isoformat(),
        "policy": normalize_delivery_policy(),
        "identity_key_present": False,
        "identity_key_id": None,
        "alert": {"action": "notify_owner",
                  "severity": "warning",
                  "escalation_level": 1,
                  "fingerprint": "a" * 64,
                  "alert_hash": "b" * 64,
                  "index_anchors": anchors},
        "delivery": {"state": "not_required",
                     "required": False,
                     "delivery_proven": False,
                     "trust":
                         "hash_bound_declared_not_proven",
                     "record_count": 0,
                     "valid_record_count": 0,
                     "fixture_record_count": 0,
                     "delivered_count": 0,
                     "accepted_count": 0,
                     "failed_count": 0,
                     "entries": []},
        "acknowledgement": {"present": False,
                            "active": False,
                            "expired": False,
                            "condition_fixed": False,
                            "ack_is_not_fixed": True},
        "reasons": [], "findings": [],
        "inconsistent_findings": [],
        "blocked_findings": [],
        "warnings": [], "owed": [],
        "deleted": False, "sent": False,
        "external_send": False,
        "execution": {"deleted": False,
                      "executed": False,
                      "sent": False,
                      "external_send": False},
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "honesty_bound": "consistency only",
        "live_allowed": False,
        "promotion_authorized": False,
    }
    body["delivery_audit_hash"] = hashlib.sha256(
        json.dumps(body, sort_keys=True,
                   separators=(",", ":")).encode()
    ).hexdigest()
    return body


def test_watch_proven_summary_and_proof_regression():
    proven = {"current": {
        "anchored": True, "declared_match": True,
        "scope": "exact", "chain_status": "genesis",
        "externality": "proven_transparency",
        "proven_at": "2026-12-26T11:00:00Z",
        "anchor_hash": "c" * 64, "trust_pin": "d" * 64}}
    declared = {"current": {
        "anchored": False, "declared_match": True,
        "scope": "exact", "chain_status": "genesis"}}
    previous = _delivery_receipt(NOW + 7 * HOUR, proven)
    current = _delivery_receipt(NOW + 8 * HOUR, declared)
    watch = watch_health_alert_delivery(
        current, previous, now=NOW + 9 * HOUR)
    assert watch["previous"]["index_anchors"] == proven
    assert "new_finding" in watch["events"], watch
    assert any(r.startswith("index_anchor_proof_regression")
               for r in watch["reasons"])
    assert watch["live_allowed"] is False
    # Anchored False claiming proven externality: forged.
    forged = copy.deepcopy(proven)
    forged["current"]["anchored"] = False
    watch = watch_health_alert_delivery(
        _delivery_receipt(NOW + 8 * HOUR, forged), None,
        now=NOW + 9 * HOUR)
    assert watch["status"] == "inconsistent"
    assert any("index_anchors_invalid" in f
               for f in watch["findings"])
    # Anchored True without proven keys: forged (legacy).
    legacy_forged = {"current": {
        "anchored": True, "declared_match": True,
        "scope": "exact", "chain_status": "genesis"}}
    watch = watch_health_alert_delivery(
        _delivery_receipt(NOW + 8 * HOUR, legacy_forged),
        None, now=NOW + 9 * HOUR)
    assert watch["status"] == "inconsistent"
