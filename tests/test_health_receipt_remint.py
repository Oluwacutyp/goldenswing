"""Legacy health-receipt remint class (pre-build-scoring).

Receipts minted before terminal build joined identity_drift
verify blocked named, never complete, never tamper for the
old shape alone; the verdict grade/score are the recomputed
current values, so a legacy healthy over a build downgrade
never reads as current healthy.  Re-mint from the bundles.
"""
import copy
from datetime import timedelta

import test_terminal_health as h
import test_terminal_health_alert as a
from goldenswing.execution.terminal_health import (
    LEGACY_DRIFT_FINDING, verify_terminal_health)

OLD_CHECKS = (
    "login_stable_all_environments",
    "server_stable_all_environments",
    "symbol_base_stable",
    "symbol_variant_unchanged")


def _bundles(builds):
    bundles = []
    for i, build in enumerate(builds):
        fake = h.FakeMT5(
            h.NOW + i * h.HOUR,
            account=h.Account(123456, "Broker", 10000.0,
                              10010.0, 9990.0, "USD", 0),
            terminal=h.Terminal(True, build))
        kept = h.bundle(h.NOW + i * h.HOUR, fake,
                        with_snapshot=True)
        kept["snapshot"]["source"] = "live_terminal"
        kept["manifest"]["source"] = "live_terminal"
        kept["manifest"]["proof_level"] = "live_terminal"
        kept["receipt"]["source"] = "live_terminal"
        bundles.append(h.rehash(kept))
    fake = h.FakeMT5(
        h.NOW + len(builds) * h.HOUR,
        account=h.Account(123456, "Broker", 10000.0,
                          10010.0, 9990.0, "USD", 2),
        terminal=h.Terminal(True, builds[-1]))
    kept = h.bundle(h.NOW + len(builds) * h.HOUR, fake,
                    with_snapshot=True)
    kept["snapshot"]["source"] = "live_terminal"
    kept["manifest"]["source"] = "live_terminal"
    kept["manifest"]["proof_level"] = "live_terminal"
    kept["receipt"]["source"] = "live_terminal"
    bundles.append(h.rehash(kept))
    return bundles


def _legacy(receipt):
    """Faithful pre-build-scoring mint of a current receipt."""
    legacy = copy.deepcopy(receipt)
    drift = h.component(legacy, "identity_drift")
    checks = {name: drift["basis"]["checks"][name]
              for name in OLD_CHECKS}
    drift["basis"] = {
        k: v for k, v in drift["basis"].items()
        if not k.startswith("terminal_build")}
    drift["basis"]["checks"] = checks
    if drift["score_basis"] != "unknown_no_bundles_to_score":
        drift["score_bps"] = (
            sum(1 for v in checks.values() if v) * 10000 // 4)
        drift["score_basis"] = (
            "drift_checks_passed*10000//4_named_checks")
        drift["grade"] = (
            "critical" if drift["findings"]
            else "degraded"
            if not checks["symbol_variant_unchanged"]
            else "healthy")
        drift["warnings"] = [
            w for w in drift["warnings"]
            if w.startswith("symbol_variant_")]
    known = [c["score_bps"] for c in legacy["components"]
             if c["score_bps"] is not None]
    legacy["score_bps"] = min(known) if known else None
    legacy["weakest_components"] = [
        c["name"] for c in legacy["components"]
        if c["score_bps"] is not None
        and c["score_bps"] == legacy["score_bps"]]
    if legacy["status"] == "inconsistent":
        legacy["health_grade"] = "critical"
    elif legacy["status"] == "blocked":
        staleness = h.component(legacy, "staleness")
        legacy["health_grade"] = (
            "unknown" if staleness["basis"].get("status")
            == "no_timed_capture" else "critical")
    elif any(c["grade"] != "healthy"
             for c in legacy["components"]) \
            or legacy["warnings"] or legacy["owed"]:
        legacy["health_grade"] = "degraded"
    else:
        legacy["health_grade"] = "healthy"
    # Continuity hash under the old identity shape: any
    # well-formed hash the old mint could have carried.
    legacy["continuity"]["continuity_hash"] = "b" * 64
    legacy["consumed_verdicts"]["continuity"][
        "recomputed_hash"] = "b" * 64
    return h._rehash_health(legacy)


def _verify(legacy, bundles, index):
    return verify_terminal_health(
        legacy, bundles, index=index, identity_key=h.KEY)


def test_legacy_health_blocked_never_complete_or_tamper():
    bundles = _bundles([4755, 4755])
    index = h.indexed_archive(
        bundles, h.NOW + 2 * h.HOUR + timedelta(minutes=30))
    receipt = h.score(bundles, index=index,
                      now=h.NOW + 3 * h.HOUR)
    assert receipt["status"] == "complete", receipt["findings"]
    verdict = _verify(_legacy(receipt), bundles, index)
    assert verdict["status"] == "blocked", verdict
    assert verdict["ok"] is False
    assert verdict["blocked_findings"] == [LEGACY_DRIFT_FINDING]
    assert verdict["inconsistent_findings"] == []
    assert verdict["live_allowed"] is False


def test_legacy_healthy_over_downgrade_reads_recomputed():
    bundles = _bundles([4800, 4755])
    index = h.indexed_archive(
        bundles, h.NOW + 2 * h.HOUR + timedelta(minutes=30))
    receipt = h.score(bundles, index=index,
                      now=h.NOW + 3 * h.HOUR)
    assert receipt["health_grade"] == "degraded"
    assert receipt["score_bps"] == 8333
    legacy = _legacy(receipt)
    # Legacy drift read healthy at full marks; overall grade
    # still degraded by named owed, as then.
    assert h.component(legacy, "identity_drift")["grade"] \
        == "healthy"
    assert legacy["score_bps"] == 10000
    verdict = _verify(legacy, bundles, index)
    # Blocked remint class, not promoted/inflated tamper;
    # verdict carries the current degraded truth.
    assert verdict["status"] == "blocked", verdict
    assert verdict["blocked_findings"] == [LEGACY_DRIFT_FINDING]
    assert verdict["inconsistent_findings"] == []
    assert verdict["health_grade"] == "degraded"
    assert verdict["score_bps"] == 8333


def test_legacy_upgrade_degraded_grade_blocked():
    bundles = _bundles([4755, 4800])
    index = h.indexed_archive(
        bundles, h.NOW + 2 * h.HOUR + timedelta(minutes=30))
    receipt = h.score(bundles, index=index,
                      now=h.NOW + 3 * h.HOUR)
    assert h.component(receipt, "identity_drift")["grade"] \
        == "healthy"
    legacy = _legacy(receipt)
    # Old rule: the upgrade warning degraded the grade
    # (named owed degrades both shapes here; the exact-match
    # legacy reconstruction is what this proves).
    assert legacy["health_grade"] == "degraded"
    verdict = _verify(legacy, bundles, index)
    assert verdict["status"] == "blocked", verdict
    assert verdict["blocked_findings"] == [LEGACY_DRIFT_FINDING]
    assert verdict["inconsistent_findings"] == []


def test_legacy_shape_tamper_still_inconsistent():
    bundles = _bundles([4800, 4755])
    index = h.indexed_archive(
        bundles, h.NOW + 2 * h.HOUR + timedelta(minutes=30))
    receipt = h.score(bundles, index=index,
                      now=h.NOW + 3 * h.HOUR)
    legacy = _legacy(receipt)
    legacy["score_bps"] = 9999
    verdict = _verify(h._rehash_health(legacy), bundles, index)
    assert verdict["status"] == "inconsistent", verdict
    assert "receipt_score_bps_mismatch" in \
        verdict["inconsistent_findings"]
    assert LEGACY_DRIFT_FINDING not in verdict["blocked_findings"]
    # Stripping only the build checks off a current receipt
    # (keeping //6 score/grade) is not the legacy shape.
    stripped = copy.deepcopy(receipt)
    drift = h.component(stripped, "identity_drift")
    drift["basis"]["checks"] = {
        name: drift["basis"]["checks"][name]
        for name in OLD_CHECKS}
    verdict = _verify(h._rehash_health(stripped), bundles, index)
    assert verdict["status"] == "inconsistent", verdict
    assert LEGACY_DRIFT_FINDING not in verdict["blocked_findings"]


def test_legacy_drift_plus_legacy_policy_both_named():
    bundles = _bundles([4755, 4755])
    index = h.indexed_archive(
        bundles, h.NOW + 2 * h.HOUR + timedelta(minutes=30))
    receipt = h.score(bundles, index=index,
                      now=h.NOW + 3 * h.HOUR)
    legacy = _legacy(receipt)
    del legacy["policy"]["allow_demo_identity_change"]
    verdict = _verify(h._rehash_health(legacy), bundles, index)
    assert verdict["status"] == "blocked", verdict
    assert LEGACY_DRIFT_FINDING in verdict["blocked_findings"]
    assert any(f.startswith("receipt_legacy_policy_")
               for f in verdict["blocked_findings"])
    assert verdict["inconsistent_findings"] == []


def test_legacy_health_alert_not_quiet_ack_dedupe():
    bundles = a.hourly_bundles()
    receipt = a.score(bundles)
    legacy = _legacy(receipt)
    decided = a.evaluate([legacy], bundles)
    assert decided["status"] == "blocked", decided["findings"]
    assert f"current_verify:{LEGACY_DRIFT_FINDING}" in \
        decided["blocked_findings"]
    assert "health_receipt_remint_owed" in decided["owed"]
    assert "legacy_health_receipt_not_quiet" in \
        decided["reasons"]
    assert decided["escalation_level"] >= 1
    assert decided["action"] != "no_action"
    plain = a.evaluate([receipt], bundles)
    assert decided["current"]["fingerprint"] != \
        plain["current"]["fingerprint"]
    now = a.NOW + timedelta(hours=3, minutes=5)
    ack = {"fingerprint": decided["current"]["fingerprint"],
           "actor_digest": "a" * 64,
           "acked_at": (now - timedelta(minutes=1)).isoformat(),
           "expires_at": (now + timedelta(hours=1)).isoformat()}
    acked = a.evaluate([legacy], bundles,
                       acknowledgements=[ack])
    assert acked["action"] != "acknowledged_suppressed"
    assert acked["notification"]["suppressed"] is False
    assert "legacy_health_breaks_through_ack" in \
        acked["reasons"]
    again = a.evaluate([legacy], bundles, prior_alert=decided)
    assert again["action"] != "suppressed_duplicate"
    assert again["notification"]["suppressed"] is False


def _legacy_continuity(bundles, index, now):
    from goldenswing.execution.terminal_continuity import (
        monitor_continuity)
    continuity = monitor_continuity(
        bundles, index=index, now=now, policy=h.HOURLY,
        identity_key=h.KEY)
    legacy = copy.deepcopy(continuity)
    for env in legacy["identity"]["environments"].values():
        for key in ("terminal_build_downgrades",
                    "terminal_build_unknown_bundles",
                    "latest_known_terminal_build",
                    "latest_bundle_terminal_build"):
            env.pop(key, None)
    legacy["identity"].pop("environmentless", None)
    legacy["continuity_hash"] = h._hash({
        k: v for k, v in legacy.items()
        if k != "continuity_hash"})
    return legacy


def test_legacy_continuity_supplied_everywhere_blocked():
    from goldenswing.execution.terminal_continuity import (
        LEGACY_IDENTITY_FINDING, verify_continuity)
    bundles = _bundles([4800, 4755])
    index = h.indexed_archive(
        bundles, h.NOW + 2 * h.HOUR + timedelta(minutes=30))
    now = h.NOW + 3 * h.HOUR
    legacy_cont = _legacy_continuity(bundles, index, now)
    verdict = verify_continuity(
        legacy_cont, bundles, index=index,
        identity_key=h.KEY)
    assert verdict["status"] == "blocked", verdict
    assert verdict["blocked_findings"] == [
        LEGACY_IDENTITY_FINDING]
    assert verdict["inconsistent_findings"] == []
    # Fresh score consuming it: blocked, agrees False.
    scored = h.score(bundles, index=index, now=now,
                     continuity_receipt=legacy_cont)
    assert scored["status"] == "blocked", scored["findings"]
    assert LEGACY_IDENTITY_FINDING in scored["blocked_findings"]
    assert "continuity_receipt_remint_owed" in scored["owed"]
    assert scored["consumed_verdicts"]["continuity"][
        "agrees"] is False
    # Legacy health receipt verified with its mint-time
    # continuity supplied: blocked remint class, not tamper.
    receipt = h.score(bundles, index=index, now=now)
    legacy = _legacy(receipt)
    legacy["continuity"]["continuity_hash"] = \
        legacy_cont["continuity_hash"]
    legacy["consumed_verdicts"]["continuity"][
        "recomputed_hash"] = legacy_cont["continuity_hash"]
    legacy["consumed_verdicts"]["continuity"][
        "supplied_hash"] = legacy_cont["continuity_hash"]
    legacy["consumed_verdicts"]["continuity"]["present"] = True
    legacy["consumed_verdicts"]["continuity"][
        "supplied_status"] = legacy_cont["status"]
    legacy["consumed_verdicts"]["continuity"]["agrees"] = True
    verdict = verify_terminal_health(
        h._rehash_health(legacy), bundles, index=index,
        identity_key=h.KEY, continuity_receipt=legacy_cont)
    assert verdict["status"] == "blocked", verdict
    assert LEGACY_DRIFT_FINDING in verdict["blocked_findings"]
    assert verdict["inconsistent_findings"] == []
    # Recomputed with the legacy continuity supplied:
    # blocked evidence grades critical, score current.
    assert verdict["health_grade"] == "critical"
    assert verdict["score_bps"] == 8333


def test_legacy_hash_incoherence_inconsistent():
    bundles = _bundles([4755, 4755])
    index = h.indexed_archive(
        bundles, h.NOW + 2 * h.HOUR + timedelta(minutes=30))
    receipt = h.score(bundles, index=index,
                      now=h.NOW + 3 * h.HOUR)
    legacy = _legacy(receipt)
    legacy["continuity"]["continuity_hash"] = "c" * 64
    verdict = _verify(h._rehash_health(legacy), bundles, index)
    assert verdict["status"] == "inconsistent", verdict
    assert LEGACY_DRIFT_FINDING not in verdict["blocked_findings"]


def test_legacy_unknown_build_and_empty_blocked():
    bundles = _bundles([None, None])
    index = h.indexed_archive(
        bundles, h.NOW + 2 * h.HOUR + timedelta(minutes=30))
    receipt = h.score(bundles, index=index,
                      now=h.NOW + 3 * h.HOUR)
    drift = h.component(receipt, "identity_drift")
    assert drift["grade"] == "degraded", drift
    verdict = _verify(_legacy(receipt), bundles, index)
    # Unknown-build bundles are themselves inconsistent
    # evidence; the legacy shape is still named blocked,
    # with no receipt-shape mismatch tamper names.
    assert LEGACY_DRIFT_FINDING in verdict["blocked_findings"]
    assert not any(f.startswith("receipt_")
                   and f.endswith("_mismatch")
                   for f in verdict["inconsistent_findings"])
    empty = h.score([], now=h.NOW)
    verdict = verify_terminal_health(
        _legacy(empty), [], identity_key=h.KEY)
    assert verdict["status"] == "blocked", verdict
    assert LEGACY_DRIFT_FINDING in verdict["blocked_findings"]
    assert verdict["inconsistent_findings"] == []
    assert verdict["health_grade"] == "unknown"
    assert verdict["score_bps"] is None


def test_legacy_drift_watch_baseline_owed_exact():
    from goldenswing.execution.terminal_health_alert_delivery \
        import normalize_delivery_policy, rotation_finding_class
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            _sanitize_finding, watch_health_alert_delivery)
    assert rotation_finding_class(
        f"alert_verify:current_verify:{LEGACY_DRIFT_FINDING}") \
        == LEGACY_DRIFT_FINDING
    assert _sanitize_finding(LEGACY_DRIFT_FINDING) == \
        LEGACY_DRIFT_FINDING
    receipt = {
        "schema":
            "goldenswing-terminal-health-alert-delivery/1",
        "status": "blocked", "ok": False,
        "audited_at": h.NOW.isoformat(),
        "policy": normalize_delivery_policy(),
        "identity_key_present": False,
        "identity_key_id": None,
        "alert": {"action": "notify_owner",
                  "severity": "warning",
                  "escalation_level": 1,
                  "fingerprint": "a" * 64,
                  "alert_hash": "b" * 64},
        "delivery": {"state": "undelivered",
                     "required": True,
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
        "reasons": [], "findings": [LEGACY_DRIFT_FINDING],
        "inconsistent_findings": [],
        "blocked_findings": [LEGACY_DRIFT_FINDING],
        "warnings": [LEGACY_DRIFT_FINDING],
        "owed": ["receipt_remint_owed"],
        "deleted": False, "sent": False,
        "external_send": False,
        "execution": {"deleted": False, "executed": False,
                      "sent": False,
                      "external_send": False},
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "honesty_bound": "consistency only",
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["delivery_audit_hash"] = h._hash(receipt)
    watch = watch_health_alert_delivery(
        receipt, None, now=h.NOW + timedelta(minutes=5))
    assert watch["status"] == "blocked", watch
    assert watch["primary_event"] == "new_finding", watch
    assert LEGACY_DRIFT_FINDING in watch["blocked_findings"]
    assert "receipt_remint_owed" in watch["owed"]
    assert "active_generation_capture_or_rebind_proof" \
        not in watch["owed"]


def test_legacy_prior_boundary_not_comparable():
    bundles = a.hourly_bundles()
    receipt = a.score(bundles)
    prior = _legacy(receipt)
    prior["scored_at"] = (
        a.NOW + timedelta(hours=2)).isoformat()
    prior = h._rehash_health(prior)
    decided = a.evaluate([prior, receipt], bundles)
    assert "legacy_drift_rule_boundary_not_comparable" in \
        decided["reasons"]
    assert decided["history"]["score_delta_bps"] is None
    assert decided["history"]["entries"][0][
        "legacy_drift_shape"] is True
    assert "health_receipt_remint_owed" not in decided["owed"]
