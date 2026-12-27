"""Terminal health scorecard: one grade over the evidence chain.

The archive audit (planned PR #17) checks a kept set of
bundles, the retention planner (#18) names what may leave, the
retention audit (#19) checks an observed prune matched its
plan, and the continuity monitor (#20) measures cadence,
staleness, drift, demo-to-real chronology, and retention-chain
coherence against the present.  Each answers its own question
in its own vocabulary.  This module is the scorecard an owner
reads first: it consumes the continuity receipt, the archive
verdict, and the retention-audit receipt, recomputes every one
of them from the bundles actually presented, and grades six
named components -- archive integrity, cadence, staleness,
identity drift, demo-to-real chronology, retention chain --
in one closed vocabulary.

Closed vocabularies, never free text:

- ``status``: ``complete`` / ``blocked`` / ``inconsistent``
  (the evidence verdict, as in every predecessor organ).
- ``health_grade`` and every component ``grade``:
  ``healthy`` / ``degraded`` / ``critical`` / ``unknown``.
  ``ok`` means the evidence is complete; it does not mean
  healthy.  A complete-but-late stream grades ``degraded``
  with ``ok: True``; a blocked or inconsistent stream grades
  ``critical`` (or ``unknown`` when there is no timed capture
  to grade at all); ``healthy`` requires every component known
  and healthy *and no named owed item outstanding*, so an
  unsupplied retention chain, a gapless single capture, or a
  complete chain still owing an external index anchor /
  private snapshot storage / host live capture grades
  ``degraded`` by named owed, never silently healthy.

Component scores are named, not invented.  Every component
carries ``score_bps`` (0..10000, or ``None`` when unknown), a
``score_basis`` string naming the exact formula, and a
``basis`` object with the counted inputs the formula consumed
(gaps ok/late/exceeded, captures complete at capture, drift
checks passed, and so on).  There are no weights: the overall
``score_bps`` is the minimum known component score, with the
weakest component(s) named.  A score can always be traced to
the counts printed beside it.

Supplied verdicts are consumed, never trusted.  A supplied
continuity receipt or archive verdict must equal the
recomputation at ``scored_at`` field for field -- the
scorecard is a snapshot at one instant, so a stale or forged
verdict mismatches by name instead of being averaged in.  The
retention-audit receipt is historical, so it is consumed the
way continuity consumes it: recomputed over its audit-time
subset, or the owed input named.  ``require_continuity_receipt``
/ ``require_archive_verdict`` policy flags make a missing
verdict block by name.

``verify_terminal_health()`` recomputes the scorecard at its
own ``scored_at`` and compares field by field.  A re-hashed
promotion to complete, a forged ``healthy`` grade, an inflated
score, a forged consumed-verdict agreement, and deleted /
sent / live / promotion claims are inconsistent by name.  An
authentic blocked, inconsistent, or degraded receipt verifies
as exactly that.

The scorecard never deletes, rotates, rewrites, or sends:
there is no such code path, and every receipt carries
``deleted: False`` with the refusal named.

Honesty bound, inherited and unchanged: hashes are unkeyed and
``source`` is self-declared, so a hand-forged archive,
retention plan, prune, rebuilt index, audit receipt,
continuity receipt, and archive verdict of live-shaped
bundles can score complete at full marks without ever
touching a terminal -- tested explicitly.  Every receipt
therefore carries ``claim_scope:
consistency_only_not_capture_authenticity`` and
``capture_authenticity_proven: False`` (the #16 downgrade,
consumed here, never upgraded; a supplied verdict or receipt
claiming otherwise is inconsistent by name), and named owed
items from the archive/continuity verdicts degrade the grade
instead of being averaged away.  This proves consistency at
capture, chronology, continuity, cadence, drift location, and
chain coherence only, never capture authenticity and never
that a capture will happen next.  ``live_allowed`` /
``promotion_authorized`` are always False.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from goldenswing.execution.terminal_continuity import (
    LEGACY_POLICY_FINDING, SCHEMA as CONTINUITY_SCHEMA,
    legacy_policy_filled, monitor_continuity,
    normalize_continuity_policy)
from goldenswing.execution.terminal_retention_audit import (
    SCHEMA as AUDIT_SCHEMA)
from goldenswing.execution.terminal_snapshot_archive import (
    SCHEMA as ARCHIVE_SCHEMA, _scan_index, audit_archive)

SCHEMA = "goldenswing-terminal-health/1"
# Declared sane maximum for every policy seconds bound
# (cadence / max gap / stale-after): five leap years.  An
# unbounded positive int (10**18 and beyond) is refused by
# name here instead of overflowing timedelta arithmetic in
# the continuity recomputation, so a forged receipt carrying
# such a policy verifies inconsistent, never crashes.
MAX_POLICY_SECONDS = 5 * 366 * 86400
VERIFY_SCHEMA = "goldenswing-terminal-health-verify/1"
HEALTH_GRADES = ("healthy", "degraded", "critical", "unknown")
STATUSES = ("complete", "blocked", "inconsistent")
COMPONENT_NAMES = (
    "archive_integrity", "cadence", "staleness",
    "identity_drift", "demo_real_chronology",
    "retention_chain")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_EXTRA_POLICY_KEYS = {
    "require_continuity_receipt", "require_archive_verdict"}
_RECEIPT_KEYS = {
    "schema", "status", "ok", "health_grade", "score_bps",
    "weakest_components", "scored_at", "policy", "components",
    "consumed_verdicts", "continuity", "archive",
    "retention_audit", "findings", "inconsistent_findings",
    "blocked_findings", "warnings", "owed", "deleted",
    "execution", "claim_scope", "capture_authenticity_proven",
    "honesty_bound", "live_allowed",
    "promotion_authorized", "health_hash"}
CLAIM_SCOPE = "consistency_only_not_capture_authenticity"
_HONESTY = ("Consistency at capture, chronology, continuity, "
            "cadence, identity-drift location and retention-"
            "chain coherence only; unkeyed hashes and self-"
            "declared source cannot prove capture authenticity "
            "or that a capture will happen next. A forged "
            "live-shaped archive+plan+prune+index+audit+"
            "continuity+archive-verdict chain can score "
            "complete. Live proof is the host run, demo first, "
            "bundles kept.")


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str,
                      allow_nan=False)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _iso(moment):
    return moment.astimezone(timezone.utc).isoformat() \
        if moment is not None else None


def normalize_health_policy(policy=None) -> dict:
    """Strictly validate a health policy; refuse, never guess.

    The continuity policy keys keep their continuity meaning
    and validation; the two extra keys only say whether a
    supplied continuity receipt / archive verdict is required
    for the scorecard to be complete.  Unknown keys refuse.
    ``policy=None`` is the documented daily-capture default set
    with neither verdict required (supplying one still
    cross-checks it exactly).
    """
    if policy is None:
        policy = {}
    if not isinstance(policy, dict):
        raise ValueError("policy_must_be_object")
    for name in ("expected_cadence_seconds", "max_gap_seconds",
                 "stale_after_seconds"):
        value = policy.get(name)
        if isinstance(value, int) \
                and not isinstance(value, bool) \
                and value > MAX_POLICY_SECONDS:
            raise ValueError(
                f"policy_{name}_exceeds_max_seconds:"
                f"{MAX_POLICY_SECONDS}")
    extra = {k: policy[k] for k in _EXTRA_POLICY_KEYS
             if k in policy}
    continuity_policy = {
        k: v for k, v in policy.items()
        if k not in _EXTRA_POLICY_KEYS}
    merged = normalize_continuity_policy(continuity_policy)
    for name in ("expected_cadence_seconds", "max_gap_seconds",
                 "stale_after_seconds"):
        if merged[name] > MAX_POLICY_SECONDS:
            raise ValueError(
                f"policy_{name}_exceeds_max_seconds:"
                f"{MAX_POLICY_SECONDS}")
    for name in sorted(_EXTRA_POLICY_KEYS):
        value = extra.get(name, False)
        if not isinstance(value, bool):
            raise ValueError(f"policy_{name}_must_be_bool")
        merged[name] = value
    return merged


def _verdict_claim_findings(label, obj, schema, hash_field,
                            deleted_expected):
    """Forgery-shaped claims inside a supplied verdict itself."""
    inconsistent = []
    scan: list[str] = []
    _scan_index(obj, label, 0, [0], scan)
    inconsistent += [f.replace("index", label, 1) for f in scan]
    if obj.get("schema") != schema:
        inconsistent.append(f"{label}_schema_mismatch")
    if deleted_expected and obj.get("deleted") is not False:
        inconsistent.append(f"{label}_deleted_claimed")
    for field in ("deleted", "sent", "external_send"):
        if field in obj and obj.get(field) is not False:
            inconsistent.append(f"{label}_{field}_claimed")
    if "claim_scope" in obj and obj.get("claim_scope") != CLAIM_SCOPE:
        inconsistent.append(f"{label}_claim_scope_mismatch")
    if "capture_authenticity_proven" in obj and obj.get(
            "capture_authenticity_proven") is not False:
        inconsistent.append(
            f"{label}_capture_authenticity_claimed")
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


def _component(name, grade, score_bps, score_basis, basis,
               findings, warnings):
    assert grade in HEALTH_GRADES
    assert score_bps is None or 0 <= score_bps <= 10000
    return {
        "name": name,
        "grade": grade,
        "score_bps": score_bps,
        "score_basis": score_basis,
        "basis": basis,
        "findings": sorted(set(findings)),
        "warnings": sorted(set(warnings)),
    }


def _prefixed(findings, prefixes):
    return [f for f in findings if f.startswith(prefixes)]


def score_terminal_health(bundles, *, index=None,
                          retention_plan=None,
                          retention_audit=None,
                          before_bundles=None, before_index=None,
                          audit_index=None,
                          continuity_receipt=None,
                          archive_verdict=None,
                          now=None, policy=None,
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
    """Grade terminal evidence health at one instant.

    Read-only, send-free.  Continuity and archive verdicts are
    always recomputed from ``bundles`` at ``now``; supplied
    ``continuity_receipt`` / ``archive_verdict`` objects are
    consumed only if they equal that recomputation exactly
    (a verdict from another instant mismatches by name).
    ``retention_audit`` is the historical audit receipt,
    consumed through the continuity chain recomputation.
    Garbage bundles/verdicts never crash the scorecard: they
    grade blocked/inconsistent/unknown with the reason named.
    An invalid policy raises ``ValueError``.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    policy = normalize_health_policy(policy)
    continuity_policy = {
        k: v for k, v in policy.items()
        if k not in _EXTRA_POLICY_KEYS}
    inconsistent: list[str] = []
    blocked: list[str] = []
    owed: list[str] = []

    continuity = monitor_continuity(
        bundles, index=index, retention_plan=retention_plan,
        retention_audit=retention_audit,
        before_bundles=before_bundles, before_index=before_index,
        audit_index=audit_index, now=now,
        policy=continuity_policy, identity_key=identity_key,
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
    archive = audit_archive(
        bundles if isinstance(bundles, (list, tuple)) else [],
        index=index, now=now, identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs,
        expected_symbol=policy["expected_symbol"],
        require_index=policy["require_index"],
        require_live_demo=policy["require_live_demo"],
        allow_demo_identity_change=policy[
            "allow_demo_identity_change"],
        bundle_paths=bundle_paths,
        expected_index_hash=expected_index_hash,
        index_anchor=index_anchor,
        prev_index_anchor=prev_index_anchor,
        external_proof=index_external_proof,
        external_trust=external_trust
        if index_external_proof is not None else None)
    inconsistent += continuity["inconsistent_findings"]
    blocked += continuity["blocked_findings"]
    warnings = list(continuity["warnings"])
    owed += continuity["owed"]
    # Named owed from the archive verdict itself (external
    # index anchor, private snapshot storage, host live
    # capture, demo re-verify): consumed, never dropped.
    owed += archive.get("owed", [])

    # --- Consume supplied verdicts: exact agreement or named. ---
    def consume(label, supplied, recomputed, schema, hash_field,
                required, deleted_expected):
        summary = {
            "present": supplied is not None,
            "required": required,
            "supplied_hash": None,
            "recomputed_hash": recomputed[hash_field],
            "supplied_status": None,
            "recomputed_status": recomputed["status"],
            "agrees": None,
        }
        if supplied is None:
            if required:
                blocked.append(f"{label}_required_missing")
                owed.append(f"{label}_owed")
            return summary
        if not isinstance(supplied, dict):
            inconsistent.append(f"{label}_not_object")
            summary["agrees"] = False
            return summary
        summary["supplied_hash"] = supplied.get(hash_field) \
            if isinstance(supplied.get(hash_field), str) else None
        summary["supplied_status"] = supplied.get("status") \
            if isinstance(supplied.get("status"), str) else None
        inconsistent.extend(_verdict_claim_findings(
            label, supplied, schema, hash_field, deleted_expected))
        if label == "continuity_receipt":
            alert_plan = supplied.get("alert_plan") \
                if isinstance(supplied.get("alert_plan"), dict) \
                else {}
            if alert_plan.get("digest_only") is not True \
                    or alert_plan.get("external_send") is not False \
                    or alert_plan.get("sent") is not False:
                inconsistent.append(
                    "continuity_receipt_alert_send_claimed")
        agrees = supplied == recomputed
        summary["agrees"] = agrees
        # Legacy-exact supplied continuity receipt (pre
        # allow-key policy, otherwise exact vs recompute):
        # blocked by name, never complete over it and never
        # tamper for the missing key alone.  agrees stays
        # False -- the stored receipt does not equal the
        # current-shape recomputation.
        _legacy_continuity = False
        if label == "continuity_receipt" and not agrees:
            _filled = legacy_policy_filled(
                supplied.get("policy"))
            if _filled is not None \
                    and recomputed.get("policy") == _filled:
                _expected = dict(recomputed)
                _expected["policy"] = supplied["policy"]
                _legacy_continuity = all(
                    supplied.get(k) == _expected.get(k)
                    for k in set(supplied) | set(_expected)
                    if k != "continuity_hash")
        if _legacy_continuity:
            blocked.append(LEGACY_POLICY_FINDING)
            owed.append("continuity_receipt_remint_owed")
        elif not agrees:
            inconsistent.append(
                f"{label}_mismatch_recomputed_at_scored_at")
            if supplied.get("status") == "complete" \
                    and recomputed["status"] != "complete":
                inconsistent.append(
                    f"{label}_status_promoted_to_complete_over_"
                    f"{recomputed['status']}")
        return summary

    continuity_consumed = consume(
        "continuity_receipt", continuity_receipt, continuity,
        CONTINUITY_SCHEMA, "continuity_hash",
        policy["require_continuity_receipt"], True)
    archive_consumed = consume(
        "archive_verdict", archive_verdict, archive,
        ARCHIVE_SCHEMA, "verdict_hash",
        policy["require_archive_verdict"], False)
    chain = continuity["retention_chain"]
    audit_consumed = {
        "present": retention_audit is not None,
        "required": policy["require_retention_chain"],
        "supplied_hash": chain["audit_hash"],
        "supplied_status": chain["audit_status"],
        "supplied_phase": chain["audit_phase"],
        "recompute_status": chain["recompute_status"],
        "agrees": (
            chain["recompute_status"] == "verified_complete"
            if retention_audit is not None else None),
    }

    counts = continuity["counts"]
    all_findings = continuity["findings"]
    bundle_count = counts["bundles"]

    # --- Component 1: archive integrity. ---
    if bundle_count == 0:
        archive_component = _component(
            "archive_integrity", "unknown", None,
            "unknown_no_bundles_to_score", {
                "bundles": 0,
                "complete_at_capture": 0,
                "blocked_at_capture": 0,
                "inconsistent_at_capture": 0,
                "archive_status": archive["status"],
                "index_present": archive["index"]["present"],
                "index_ok": archive["index"]["ok"],
            },
            _prefixed(all_findings, ("archive:", "archive_empty")),
            [])
    else:
        score = counts["complete_at_capture"] * 10000 \
            // bundle_count
        archive_owed = sorted(set(archive.get("owed", [])))
        if archive["status"] == "inconsistent":
            grade, score = "critical", 0
        elif archive["status"] == "blocked":
            grade = "critical"
        elif archive_owed:
            # Complete consistency with named owed outstanding
            # (external index anchor, private snapshot
            # storage, host live capture) degrades by name;
            # it is never silently healthy.
            grade = "degraded"
        else:
            grade = "healthy"
        archive_component = _component(
            "archive_integrity", grade, score,
            "complete_at_capture*10000//bundles"
            " (0 if archive inconsistent; degraded while"
            " named owed outstanding)", {
                "bundles": bundle_count,
                "complete_at_capture":
                    counts["complete_at_capture"],
                "blocked_at_capture":
                    counts["blocked_at_capture"],
                "inconsistent_at_capture":
                    counts["inconsistent_at_capture"],
                "archive_status": archive["status"],
                "index_present": archive["index"]["present"],
                "index_ok": archive["index"]["ok"],
                "index_anchored": bool(
                    (archive.get("index_anchor") or {}).get(
                        "anchored")),
                "owed": archive_owed,
                "claim_scope": CLAIM_SCOPE,
                "capture_authenticity_proven": False,
            },
            _prefixed(all_findings, ("archive:",)),
            [f"owed:{item}" for item in archive_owed])

    # --- Component 2: cadence. ---
    gaps = counts["gaps"]
    if gaps == 0:
        cadence_component = _component(
            "cadence", "unknown", None,
            "unknown_no_inter_capture_gaps_to_score", {
                "gaps": 0, "gaps_ok": 0, "gaps_late": 0,
                "gaps_exceeded": 0,
                "gaps_explained_by_retention_prune": 0,
                "estimated_missing_captures":
                    counts["estimated_missing_captures"],
                "median_gap_seconds":
                    continuity["cadence"]["median_gap_seconds"],
            }, [], [])
    else:
        passing = counts["gaps_ok"] + counts[
            "gaps_explained_by_retention_prune"]
        score = passing * 10000 // gaps
        if counts["gaps_exceeded"] > 0:
            grade = "critical"
        elif counts["gaps_late"] > 0 or counts[
                "gaps_explained_by_retention_prune"] > 0:
            grade = "degraded"
        else:
            grade = "healthy"
        cadence_component = _component(
            "cadence", grade, score,
            "(gaps_ok+gaps_explained_by_retention_prune)"
            "*10000//gaps", {
                "gaps": gaps,
                "gaps_ok": counts["gaps_ok"],
                "gaps_late": counts["gaps_late"],
                "gaps_exceeded": counts["gaps_exceeded"],
                "gaps_explained_by_retention_prune": counts[
                    "gaps_explained_by_retention_prune"],
                "estimated_missing_captures":
                    counts["estimated_missing_captures"],
                "median_gap_seconds":
                    continuity["cadence"]["median_gap_seconds"],
            },
            _prefixed(all_findings, ("capture_gap_exceeded",)),
            _prefixed(warnings, ("capture_gap_",)))

    # --- Component 3: staleness. ---
    staleness = continuity["staleness"]
    expected = policy["expected_cadence_seconds"]
    stale_after = policy["stale_after_seconds"]
    age = staleness["last_capture_age_seconds"]
    if staleness["status"] == "no_timed_capture":
        grade, score = "unknown", None
        basis_name = "unknown_no_timed_capture_to_score"
    elif staleness["status"] == "stale":
        grade, score = "critical", 0
        basis_name = "0_when_age_past_stale_after_seconds"
    elif staleness["status"] == "late":
        window = stale_after - expected
        score = max(0, min(9999,
                           10000 * (stale_after - age) // window)) \
            if window > 0 else 0
        grade = "degraded"
        basis_name = ("10000*(stale_after_seconds-age_seconds)"
                      "//(stale_after_seconds"
                      "-expected_cadence_seconds) when late")
    else:
        grade, score = "healthy", 10000
        basis_name = "10000_when_age_within_expected_cadence"
    staleness_component = _component(
        "staleness", grade, score, basis_name, {
            "status": staleness["status"],
            "last_capture_age_seconds": age,
            "expected_cadence_seconds": expected,
            "stale_after_seconds": stale_after,
            "overdue_seconds": staleness["overdue_seconds"],
            "next_expected_capture_at":
                staleness["next_expected_capture_at"],
            "stale_deadline_at": staleness["stale_deadline_at"],
        },
        _prefixed(all_findings,
                  ("capture_stale", "no_timed_capture")),
        _prefixed(warnings, ("capture_late",)))

    # --- Component 4: identity drift. ---
    identity = continuity["identity"]
    login_transitions = sum(
        len(env["login_transitions"])
        for env in identity["environments"].values())
    server_transitions = sum(
        len(env["server_transitions"])
        for env in identity["environments"].values())
    # Terminal build is scored here, not only warned in
    # continuity: an upgrade (MT5 auto-update) is honest and
    # stays healthy with the transition named in the basis;
    # a downgrade (rollback / patched terminal) degrades; a
    # bundle with no bound build (legacy entry) degrades --
    # unknown never scores as known-stable.
    # Fail closed on shape drift: a missing build field
    # counts every bundle in that environment unknown,
    # never zero downgrades by default.
    build_transitions = 0
    build_downgrades = 0
    build_unknown = 0
    for env in identity["environments"].values():
        if type(env.get("terminal_build_downgrades")) is int \
                and type(env.get(
                    "terminal_build_unknown_bundles")) is int \
                and type(env.get(
                    "terminal_build_transitions")) is list:
            build_transitions += len(
                env["terminal_build_transitions"])
            build_downgrades += env[
                "terminal_build_downgrades"]
            build_unknown += env[
                "terminal_build_unknown_bundles"]
        else:
            build_unknown += env.get("bundles") or 0
    _envless = identity.get("environmentless") or {}
    build_unknown += _envless.get(
        "terminal_build_unknown_bundles") or 0
    build_basis = {
        env_name: {
            "terminal_builds": env.get("terminal_builds"),
            "latest_terminal_build":
                env.get("latest_terminal_build"),
            "terminal_build_transitions":
                env.get("terminal_build_transitions"),
            "terminal_build_downgrades":
                env.get("terminal_build_downgrades"),
            "terminal_build_unknown_bundles":
                env.get("terminal_build_unknown_bundles"),
            "latest_known_terminal_build":
                env.get("latest_known_terminal_build"),
            "latest_bundle_terminal_build":
                env.get("latest_bundle_terminal_build"),
        }
        for env_name, env in sorted(
            identity["environments"].items())}
    drift_checks = {
        "login_stable_all_environments": login_transitions == 0,
        "server_stable_all_environments": server_transitions == 0,
        "symbol_base_stable": len(identity["symbol_bases"]) <= 1,
        "symbol_variant_unchanged":
            len(identity["symbol_variants"]) <= 1,
        "terminal_build_no_downgrade_all_environments":
            build_downgrades == 0,
        "terminal_build_known_all_bundles":
            build_unknown == 0,
    }
    if bundle_count == 0:
        drift_component = _component(
            "identity_drift", "unknown", None,
            "unknown_no_bundles_to_score", {
                "checks": drift_checks,
                "login_transitions": login_transitions,
                "server_transitions": server_transitions,
                "symbol_bases": identity["symbol_bases"],
                "symbol_variants": identity["symbol_variants"],
                "terminal_build_transitions":
                    build_transitions,
                "terminal_build_downgrades": build_downgrades,
                "terminal_build_unknown_bundles":
                    build_unknown,
                "terminal_build_by_environment": build_basis,
            }, [], [])
    else:
        passed = sum(drift_checks.values())
        score = passed * 10000 // len(drift_checks)
        hard_drift = _prefixed(all_findings, (
            "account_identity_drift", "server_identity_drift",
            "symbol_base_drift", "symbol_variant_drift"))
        if hard_drift:
            grade = "critical"
        elif not drift_checks["symbol_variant_unchanged"] \
                or build_downgrades or build_unknown:
            # Variant change explicitly allowed; build
            # downgrade / unknown build degrade by name.
            # Upgrade-only stays healthy, transition named.
            grade = "degraded"
        else:
            grade = "healthy"
        drift_component = _component(
            "identity_drift", grade, score,
            "drift_checks_passed*10000//6_named_checks", {
                "checks": drift_checks,
                "login_transitions": login_transitions,
                "server_transitions": server_transitions,
                "symbol_bases": identity["symbol_bases"],
                "symbol_variants": identity["symbol_variants"],
                "terminal_build_transitions":
                    build_transitions,
                "terminal_build_downgrades": build_downgrades,
                "terminal_build_unknown_bundles":
                    build_unknown,
                "terminal_build_by_environment": build_basis,
            }, hard_drift,
            _prefixed(warnings, ("symbol_variant_",
                                 "terminal_build_")))

    # --- Component 5: demo-to-real chronology. ---
    chronology = continuity["chronology"]
    demo_checks = {
        "demo_first_satisfied_or_not_required":
            chronology["demo_first_satisfied"] is True,
        "no_proof_downgrade_after_live":
            not chronology["proof_downgrade_sequences"],
        "live_demo_present_when_required_or_real": bool(
            chronology["first_complete_live_demo_sequence"]
            is not None
            or not (chronology["demo_first_required"]
                    or policy["require_live_demo"])),
        "demo_bound_and_unexpired": bool(
            not chronology["demo_first_required"]
            or (chronology.get("demo_binding")
                and chronology.get("demo_age_seconds") is not None
                and chronology.get("max_demo_age_seconds")
                is not None
                and chronology["demo_age_seconds"]
                <= chronology["max_demo_age_seconds"])),
    }
    if bundle_count == 0:
        demo_component = _component(
            "demo_real_chronology", "unknown", None,
            "unknown_no_bundles_to_score", {
                "checks": demo_checks,
                "demo_first_required":
                    chronology["demo_first_required"],
                "demo_first_satisfied":
                    chronology["demo_first_satisfied"],
                "first_complete_live_demo_sequence": chronology[
                    "first_complete_live_demo_sequence"],
                "first_real_live_sequence":
                    chronology["first_real_live_sequence"],
                "demo_to_real_delta_seconds":
                    chronology["demo_to_real_delta_seconds"],
                "demo_bundles_before_first_real": chronology[
                    "demo_bundles_before_first_real"],
                "proof_downgrade_sequences":
                    chronology["proof_downgrade_sequences"],
                "demo_scope": chronology.get("demo_scope"),
                "demo_binding": chronology.get("demo_binding"),
                "demo_age_seconds":
                    chronology.get("demo_age_seconds"),
                "max_demo_age_seconds":
                    chronology.get("max_demo_age_seconds"),
            }, [], [])
    else:
        passed = sum(demo_checks.values())
        score = passed * 10000 // len(demo_checks)
        demo_findings = _prefixed(
            all_findings, ("demo_before_first_real",))
        if demo_findings:
            grade = "critical"
        elif not all(demo_checks.values()):
            grade = "degraded"
        else:
            grade = "healthy"
        demo_component = _component(
            "demo_real_chronology", grade, score,
            "chronology_checks_passed*10000//4_named_checks", {
                "checks": demo_checks,
                "demo_first_required":
                    chronology["demo_first_required"],
                "demo_first_satisfied":
                    chronology["demo_first_satisfied"],
                "first_complete_live_demo_sequence": chronology[
                    "first_complete_live_demo_sequence"],
                "first_real_live_sequence":
                    chronology["first_real_live_sequence"],
                "demo_to_real_delta_seconds":
                    chronology["demo_to_real_delta_seconds"],
                "demo_bundles_before_first_real": chronology[
                    "demo_bundles_before_first_real"],
                "proof_downgrade_sequences":
                    chronology["proof_downgrade_sequences"],
                "demo_scope": chronology.get("demo_scope"),
                "demo_binding": chronology.get("demo_binding"),
                "demo_age_seconds":
                    chronology.get("demo_age_seconds"),
                "max_demo_age_seconds":
                    chronology.get("max_demo_age_seconds"),
            }, demo_findings,
            _prefixed(warnings, ("proof_level_",)))

    # --- Component 6: retention chain. ---
    retention_findings = _prefixed(all_findings, (
        "retention_", "bundle_predates_audit"))
    if not chain["plan_present"] and not chain["audit_present"]:
        if policy["require_retention_chain"]:
            retention_component = _component(
                "retention_chain", "critical", 0,
                "0_when_required_chain_absent", {
                    "plan_present": False, "audit_present": False,
                    "recompute_status": chain["recompute_status"],
                    "checks": {},
                }, retention_findings, [])
        else:
            retention_component = _component(
                "retention_chain", "unknown", None,
                "unknown_no_retention_chain_supplied", {
                    "plan_present": False, "audit_present": False,
                    "recompute_status": chain["recompute_status"],
                    "checks": {},
                }, retention_findings, [])
    else:
        retention_checks = {
            "plan_present": chain["plan_present"] is True,
            "audit_present": chain["audit_present"] is True,
            "plan_audit_hash_agree":
                chain["plan_audit_hash_agree"] is True,
            "remaining_all_present":
                chain["remaining_all_present"] is True,
            "audit_recompute_verified_complete":
                chain["recompute_status"] == "verified_complete",
            "audit_status_complete":
                chain["audit_status"] == "complete",
        }
        passed = sum(retention_checks.values())
        score = passed * 10000 // len(retention_checks)
        grade = "healthy" if all(retention_checks.values()) \
            and not retention_findings else "critical"
        retention_component = _component(
            "retention_chain", grade, score,
            "retention_checks_passed*10000//6_named_checks", {
                "checks": retention_checks,
                "plan_present": chain["plan_present"],
                "audit_present": chain["audit_present"],
                "audit_status": chain["audit_status"],
                "audit_phase": chain["audit_phase"],
                "recompute_status": chain["recompute_status"],
                "added_since_retention_audit":
                    counts["added_since_retention_audit"],
                "chronology_preserved_post_prune": chain[
                    "chronology_preserved_post_prune"],
                "index_rebuild_verified":
                    chain["index_rebuild_verified"],
            }, retention_findings, [])

    components = [
        archive_component, cadence_component,
        staleness_component, drift_component, demo_component,
        retention_component]
    assert [c["name"] for c in components] == list(COMPONENT_NAMES)

    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
    owed = sorted(set(owed))
    warnings = sorted(set(
        warnings + [f"owed:{item}" for item in owed]))
    if inconsistent:
        status = "inconsistent"
    elif blocked:
        status = "blocked"
    else:
        status = "complete"

    known_scores = [c["score_bps"] for c in components
                    if c["score_bps"] is not None]
    score_bps = min(known_scores) if known_scores else None
    weakest = [c["name"] for c in components
               if c["score_bps"] is not None
               and c["score_bps"] == score_bps]
    if status == "inconsistent":
        health_grade = "critical"
    elif status == "blocked":
        health_grade = "unknown" \
            if staleness["status"] == "no_timed_capture" \
            else "critical"
    elif any(c["grade"] != "healthy" for c in components) \
            or [w for w in warnings if not w.startswith(
                "terminal_build_changed:")] or owed:
        # Upgrade-only build change is named in warnings
        # and the drift basis but does not degrade the
        # overall grade forever: MT5 auto-update is honest.
        # Downgrade/unknown degrade via the component.
        # Complete evidence with a degraded/unknown component
        # -- or a critical component continuity does not block
        # on, e.g. a retention plan supplied without its audit
        # -- grades degraded, never healthy.
        health_grade = "degraded"
    else:
        health_grade = "healthy"
    assert health_grade in HEALTH_GRADES

    receipt = {
        "schema": SCHEMA,
        "status": status,
        "ok": status == "complete",
        "health_grade": health_grade,
        "score_bps": score_bps,
        "weakest_components": weakest,
        "scored_at": _iso(now),
        "policy": policy,
        "components": components,
        "consumed_verdicts": {
            "continuity": continuity_consumed,
            "archive": archive_consumed,
            "retention_audit": audit_consumed,
        },
        "continuity": {
            "status": continuity["status"],
            "continuity_hash": continuity["continuity_hash"],
            "monitored_at": continuity["monitored_at"],
            "highest_severity":
                continuity["alert_plan"]["highest_severity"],
            "alert_count": continuity["alert_plan"]["alert_count"],
            "alert_sent": continuity["alert_plan"]["sent"],
            "external_send":
                continuity["alert_plan"]["external_send"],
        },
        "archive": {
            "status": archive["status"],
            "verdict_hash": archive["verdict_hash"],
            "audited_at": archive["audited_at"],
            "bundle_count": archive["bundle_count"],
            "demo_first": archive.get("demo_first"),
            "index_anchor": archive.get("index_anchor"),
            **({"index_anchors":
                continuity["archive"]["index_anchors"]}
               if isinstance(continuity.get("archive"), dict)
               and "index_anchors" in continuity["archive"]
               else {}),
            "owed": sorted(set(archive.get("owed", []))),
            "notes": archive.get("notes", []),
        },
        "retention_audit": {
            "present": chain["audit_present"],
            "audit_hash": chain["audit_hash"],
            "status": chain["audit_status"],
            "phase": chain["audit_phase"],
            "recompute_status": chain["recompute_status"],
        },
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "warnings": warnings,
        "owed": owed,
        "deleted": False,
        "execution": {
            "deleted": False,
            "executed": False,
            "sent": False,
            "external_send": False,
            "refusal": "terminal_health_never_deletes_or_sends",
        },
        "claim_scope": CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["health_hash"] = _hash(receipt)
    return receipt


def verify_terminal_health(receipt, bundles, *, index=None,
                           retention_plan=None,
                           retention_audit=None,
                           before_bundles=None, before_index=None,
                           audit_index=None,
                           continuity_receipt=None,
                           archive_verdict=None,
                           now=None, policy=None,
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
    """Recompute a health receipt; compare exact, never upgrade.

    Recomputation happens at the receipt's own ``scored_at``
    (a caller ``now`` only bounds future-dating).  ``policy``
    defaults to the receipt's declared policy, so a supplied
    policy that differs surfaces as a mismatch.  A matching
    blocked, inconsistent, or degraded receipt verifies as
    exactly that -- authentic, not healthy.  Any divergence is
    inconsistent by name, including a re-hashed promotion to
    complete, a forged healthy grade, an inflated score, a
    forged consumed-verdict agreement, a grade or component
    outside the closed vocabularies, and deleted/sent/live/
    promotion claims.
    """
    inconsistent: list[str] = []
    if not isinstance(receipt, dict):
        inconsistent.append("receipt_not_object")
        receipt = {}
    scan: list[str] = []
    _scan_index(receipt, "receipt", 0, [0], scan)
    inconsistent += [f.replace("index", "receipt", 1) for f in scan]
    if set(receipt) != _RECEIPT_KEYS:
        inconsistent.append("receipt_keys_mismatch")
    if receipt.get("schema") != SCHEMA:
        inconsistent.append("receipt_schema_mismatch")
    if receipt.get("status") not in STATUSES:
        inconsistent.append("receipt_status_outside_closed_vocab")
    if receipt.get("health_grade") not in HEALTH_GRADES:
        inconsistent.append(
            "receipt_health_grade_outside_closed_vocab")
    score = receipt.get("score_bps")
    if score is not None and (
            not isinstance(score, int) or isinstance(score, bool)
            or not 0 <= score <= 10000):
        inconsistent.append("receipt_score_bps_out_of_range")
    components = receipt.get("components")
    if not isinstance(components, list) or [
            c.get("name") if isinstance(c, dict) else None
            for c in components] != list(COMPONENT_NAMES):
        inconsistent.append(
            "receipt_components_outside_closed_vocab")
    elif any(c.get("grade") not in HEALTH_GRADES
             for c in components):
        inconsistent.append(
            "receipt_component_grade_outside_closed_vocab")
    if receipt.get("deleted") is not False:
        inconsistent.append("receipt_deleted_claimed")
    execution = receipt.get("execution")
    if not isinstance(execution, dict) \
            or execution.get("deleted") is not False \
            or execution.get("executed") is not False:
        inconsistent.append("receipt_execution_claimed")
    elif execution.get("sent") is not False \
            or execution.get("external_send") is not False:
        inconsistent.append("receipt_send_claimed")
    if receipt.get("live_allowed") is not False:
        inconsistent.append("receipt_live_allowed_claimed")
    if receipt.get("promotion_authorized") is not False:
        inconsistent.append("receipt_promotion_claimed")
    if receipt.get("claim_scope") != CLAIM_SCOPE:
        inconsistent.append("receipt_claim_scope_mismatch")
    if receipt.get("capture_authenticity_proven") is not False:
        inconsistent.append(
            "receipt_capture_authenticity_claimed")
    body = {k: v for k, v in receipt.items() if k != "health_hash"}
    try:
        claimed_hash_ok = isinstance(
            receipt.get("health_hash"), str) \
            and bool(_HEX64.match(receipt["health_hash"])) \
            and receipt["health_hash"] == _hash(body)
    except (RecursionError, ValueError, MemoryError):
        claimed_hash_ok = False
    if not claimed_hash_ok:
        inconsistent.append("health_hash_mismatch")

    scored_at = _parse_time(receipt.get("scored_at"))
    recomputed = None
    if scored_at is None:
        inconsistent.append("receipt_scored_at_invalid")
    else:
        if now is not None:
            if now.tzinfo is None:
                raise ValueError("now must be timezone-aware")
            if (scored_at - now).total_seconds() > 60:
                inconsistent.append("receipt_scored_in_future")
        try:
            recomputed = score_terminal_health(
                bundles, index=index,
                retention_plan=retention_plan,
                retention_audit=retention_audit,
                before_bundles=before_bundles,
                before_index=before_index,
                audit_index=audit_index,
                continuity_receipt=continuity_receipt,
                archive_verdict=archive_verdict, now=scored_at,
                policy=policy if policy is not None
                else receipt.get("policy"),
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
        except (ValueError, OverflowError, RecursionError,
                MemoryError) as exc:
            inconsistent.append(f"receipt_policy_invalid:{exc}")
    blocked: list[str] = []
    if recomputed is not None:
        # Legacy-exact health policy (pre-allow-key mint):
        # policy field excused by the filled False, the
        # embedded continuity hash excused (it was computed
        # under the old policy shape), and the consumed
        # continuity recomputed-hash/agrees pair excused
        # only in the honest direction (stored agrees True
        # under the old shape, recompute agrees False).
        # Every other field must match exactly.  Blocked,
        # never complete, never tamper for the missing key
        # alone; caller allow=true mismatches as before.
        _legacy_filled = legacy_policy_filled(
            receipt.get("policy"),
            extra_keys=_EXTRA_POLICY_KEYS)
        _legacy_policy = _legacy_filled is not None \
            and recomputed["policy"] == _legacy_filled
        if _legacy_policy:
            blocked.append(LEGACY_POLICY_FINDING)
        for key in sorted(_RECEIPT_KEYS - {"health_hash"}):
            if key == "policy" and _legacy_policy:
                continue
            if key == "continuity" and _legacy_policy:
                _stored = receipt.get(key) \
                    if isinstance(receipt.get(key), dict) \
                    else {}
                _fresh = recomputed[key]
                if all(_stored.get(k) == _fresh.get(k)
                       for k in set(_stored) | set(_fresh)
                       if k != "continuity_hash"):
                    continue
            if key == "consumed_verdicts" and _legacy_policy:
                _stored = receipt.get(key) \
                    if isinstance(receipt.get(key), dict) \
                    else {}
                _fresh = recomputed[key]
                _s_cont = _stored.get("continuity") \
                    if isinstance(_stored.get("continuity"),
                                  dict) else {}
                _f_cont = _fresh.get("continuity") or {}
                _cont_ok = all(
                    _s_cont.get(k) == _f_cont.get(k)
                    for k in set(_s_cont) | set(_f_cont)
                    if k not in ("recomputed_hash", "agrees")) \
                    and _s_cont.get("agrees") in (True, None) \
                    and _f_cont.get("agrees") in (False, None)
                _rest_ok = all(
                    _stored.get(k) == _fresh.get(k)
                    for k in set(_stored) | set(_fresh)
                    if k != "continuity")
                if _cont_ok and _rest_ok:
                    continue
            if receipt.get(key) != recomputed[key]:
                inconsistent.append(f"receipt_{key}_mismatch")
        if receipt.get("status") == "complete" \
                and recomputed["status"] != "complete":
            inconsistent.append(
                "health_status_promoted_to_complete_over_"
                f"{recomputed['status']}")
        if receipt.get("health_grade") == "healthy" \
                and recomputed["health_grade"] != "healthy":
            inconsistent.append(
                "health_grade_promoted_to_healthy_over_"
                f"{recomputed['health_grade']}")
        if isinstance(score, int) and not isinstance(score, bool) \
                and recomputed["score_bps"] is not None \
                and score > recomputed["score_bps"]:
            inconsistent.append("health_score_inflated")
        claimed = receipt.get("consumed_verdicts") \
            if isinstance(receipt.get("consumed_verdicts"), dict) \
            else {}
        for label in ("continuity", "archive",
                      "retention_audit"):
            claimed_agrees = claimed.get(label, {}).get("agrees") \
                if isinstance(claimed.get(label), dict) else None
            if claimed_agrees is True and recomputed[
                    "consumed_verdicts"][label]["agrees"] is not True:
                inconsistent.append(
                    f"consumed_{label}_agreement_forged")
        if not inconsistent and recomputed["status"] != "complete":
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
        "health_hash": receipt.get("health_hash")
        if isinstance(receipt.get("health_hash"), str) else None,
        "recomputed_health_hash":
            recomputed["health_hash"] if recomputed else None,
        "receipt_status": recomputed["status"]
        if recomputed else None,
        "health_grade": recomputed["health_grade"]
        if recomputed else None,
        "score_bps": recomputed["score_bps"]
        if recomputed else None,
        "weakest_components": recomputed["weakest_components"]
        if recomputed else [],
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
