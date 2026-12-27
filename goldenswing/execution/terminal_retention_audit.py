"""Terminal snapshot retention audit: did the prune match the plan?

The retention planner (planned PR #18) names protected / keep /
prune_candidate bundles and refuses to delete anything; the
owner deletes named candidates personally and rebuilds the
archive index.  Nothing checked that second half -- that what
actually left the archive is exactly what the plan named, that
the protected anchors and legal holds survived, that the index
was really rebuilt over the remaining set, and that demo-first
chronology still holds after the prune.  A planner whose
execution is never audited is a suggestion; this module is the
audit, and it is read-only:

- ``audit_retention()`` takes the retention plan, the bundles
  as they were when the plan was made (``before_bundles``, with
  the exact ``before_index`` the plan was made against), and
  the bundles as they are now (``current_bundles``, with the
  ``current_index``).  It re-verifies the plan by recomputation
  (``verify_retention_plan``: plan hash, field-by-field
  comparison, protected-entry reclassification and actionable
  promotion named), derives the observed pruned set as the
  multiset difference before-minus-current by bundle hash, and
  compares it against the plan's candidate set exactly.
- Phases are named, never blurred: ``not_executed`` (every
  candidate still present; blocked, owner execution owed),
  ``partially_executed`` (a proper subset pruned; blocked),
  ``executed_exact`` (pruned set == candidate set), and
  ``no_candidates`` (the plan named nothing to prune and
  nothing left).  Pruning anything beyond the candidate set --
  a protected bundle, a keep bundle, a legal hold, or a bundle
  the plan never classified -- is inconsistent by hash.
  Pruning under a plan whose candidates were never actionable
  (blocked plan) is inconsistent.  Bundles added since the plan
  block by hash: the archive moved, a new plan is owed.
- Protected anchors are checked present in the current set:
  every protected and keep entry, the first complete live demo,
  the first real live bundle, and every legal hold.  A missing
  anchor is inconsistent, and a missing first demo while a
  first real bundle remains is named as broken demo-first
  chronology, not merely a missing file.
- The index rebuild is verified, not assumed: after an exact
  prune the current index must be present, must agree exactly
  with the remaining bundles (the archive audit's index gate),
  and must not predate the plan -- an index created before the
  plan cannot be the rebuild the plan owed.  A missing rebuilt
  index blocks (``index_rebuild_owed_after_prune``); a
  disagreeing one is inconsistent.
- The remaining set is re-audited at capture and compared with
  the plan's simulated after-prune set; demo-first chronology
  post-prune must match the simulation.
- ``verify_retention_audit()`` recomputes the receipt from the
  same inputs at its own ``audited_at`` and compares field by
  field.  A re-hashed forgery promoting a blocked receipt to
  complete, claiming an exact execution that did not happen,
  claiming a verified index rebuild, or claiming deleted /
  live / promotion is inconsistent by name.  An authentic
  blocked or inconsistent receipt verifies as exactly that.

The audit never deletes, rotates, or rewrites a bundle, index,
or plan: there is no such code path, every receipt carries
``deleted: False`` (the audit deleted nothing; the observed
pruned set is reported separately), and execution claims in a
plan or index are forgery findings, not instructions.

Honesty bound, inherited and unchanged: hashes are unkeyed and
``source`` is self-declared, so a hand-forged archive, plan,
prune, and rebuilt index can audit *complete* without ever
touching a terminal -- tested explicitly.  This proves
consistency at capture, chronology, continuity, index
agreement, policy selection, and that the observed prune
matches the named plan, never capture authenticity and never
that the owner personally performed the deletion.
``live_allowed`` / ``promotion_authorized`` are always False.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone

from goldenswing.execution.terminal_snapshot_archive import (
    ANCHOR_SCHEMA_V3, MAX_ARCHIVE_BUNDLES,
    MAX_DEMO_AGE_SECONDS, _scan_index, _verify_all,
    audit_archive, judge_role_anchor)
from goldenswing.execution.terminal_snapshot_retention import (
    SCHEMA as PLAN_SCHEMA, normalize_policy, plan_retention,
    verify_retention_plan)

SCHEMA = "goldenswing-terminal-retention-audit/1"
VERIFY_SCHEMA = "goldenswing-terminal-retention-audit-verify/1"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_AUDIT_KEYS = {
    "schema", "status", "ok", "audited_at", "phase",
    "plan_hash", "planned_at", "plan_status", "plan_verify",
    "counts", "expected_prune_bundle_hashes",
    "observed_pruned_bundle_hashes", "added_bundle_hashes",
    "remaining_bundle_hashes", "protected_anchors",
    "chronology", "index", "current_archive", "findings",
    "inconsistent_findings", "blocked_findings", "owed",
    "deleted", "execution", "claim_scope",
    "capture_authenticity_proven", "honesty_bound",
    "live_allowed", "promotion_authorized", "audit_hash"}
_HONESTY = ("Consistency at capture, chronology, continuity, "
            "index agreement, policy selection and "
            "prune-matches-plan only; self-declared source "
            "and a receipt binding HMAC from whoever holds "
            "the identity key (unverified when no key is "
            "supplied) cannot prove capture authenticity or "
            "who performed a deletion. Live "
            "proof is the host run, demo first, bundles kept.")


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


def _expanded(counter):
    """Counter -> sorted list with multiplicity (hashes only)."""
    return sorted(h for h, n in counter.items() for _ in range(n))


def _bundle_hashes(bundles, *, identity_key, audit_now,
                   identity_keys=None, rebind_proofs=None,
                   bundle_paths=None,
                   max_demo_age_seconds=MAX_DEMO_AGE_SECONDS,
                   allow_demo_identity_change=False):
    records = _verify_all(
        bundles, identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs, audit_now=audit_now,
        bundle_paths=bundle_paths if isinstance(
            bundle_paths, (list, tuple))
        and len(bundle_paths) == len(bundles) else None,
        max_demo_age_seconds=max_demo_age_seconds,
        allow_demo_identity_change=allow_demo_identity_change)
    return records, [r["verdict"].get("bundle_hash")
                     for r in records]


def _plan_claim_findings(plan):
    """Forgery-shaped claims in the plan itself, recompute or not."""
    inconsistent = []
    scan: list[str] = []
    _scan_index(plan, "plan", 0, [0], scan)
    inconsistent += [f.replace("index", "plan", 1) for f in scan]
    if plan.get("schema") != PLAN_SCHEMA:
        inconsistent.append("plan_schema_mismatch")
    if plan.get("deleted") is not False:
        inconsistent.append("plan_deleted_claimed")
    execution = plan.get("execution")
    if not isinstance(execution, dict) \
            or execution.get("deleted") is not False \
            or execution.get("executed") is not False:
        inconsistent.append("plan_execution_claimed")
    if plan.get("live_allowed") is not False:
        inconsistent.append("plan_live_allowed_claimed")
    if plan.get("promotion_authorized") is not False:
        inconsistent.append("plan_promotion_claimed")
    if plan.get("claim_scope") != \
            "consistency_only_not_capture_authenticity":
        inconsistent.append("plan_claim_scope_mismatch")
    if plan.get("capture_authenticity_proven") is not False:
        inconsistent.append(
            "plan_capture_authenticity_claimed")
    body = {k: v for k, v in plan.items() if k != "plan_hash"}
    try:
        claimed_hash_ok = isinstance(plan.get("plan_hash"), str) \
            and bool(_HEX64.match(plan["plan_hash"])) \
            and plan["plan_hash"] == _hash(body)
    except (RecursionError, ValueError, MemoryError):
        claimed_hash_ok = False
    if not claimed_hash_ok:
        inconsistent.append("plan_hash_mismatch")
    return inconsistent


def audit_retention(plan, before_bundles, current_bundles, *,
                    before_index=None, current_index=None,
                    now=None, policy=None,
                    identity_key=None, identity_keys=None,
                    rebind_proofs=None, before_bundle_paths=None,
                    current_bundle_paths=None,
                    max_demo_age_seconds=MAX_DEMO_AGE_SECONDS,
                    allow_demo_identity_change=False,
                    expected_before_index_hash=None,
                    before_index_anchor=None,
                    prev_before_index_anchor=None,
                    expected_retention_index_hash=None,
                    retention_index_anchor=None,
                    prev_retention_index_anchor=None,
                    before_index_external_proof=None,
                    retention_index_external_proof=None,
                    external_trust=None) -> dict:
    """Audit an observed prune against its retention plan.

    Read-only.  ``before_index`` must be the exact index the
    plan was made against (omit it only when the plan was made
    without one); without it a plan that used an index cannot
    be recomputed and the audit blocks rather than guessing.
    ``policy`` defaults to the plan's declared policy; a
    supplied policy that differs surfaces as a plan mismatch.
    Garbage plan/bundles/index never crash the audit: they
    audit blocked/inconsistent with the reason named.
    ``before_bundle_paths`` / ``current_bundle_paths`` are the
    archive-relative (or ``external:<basename>``) labels each
    index binds its bundles to, parallel to the bundle lists;
    omitting them against a path-bound index mismatches by
    name.  ``max_demo_age_seconds`` /
    ``allow_demo_identity_change`` carry the archive audit's
    demo-proof expiry/binding terms unchanged.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if policy is not None:
        policy = normalize_policy(policy)
    inconsistent: list[str] = []
    blocked: list[str] = []
    owed: list[str] = []

    if not isinstance(plan, dict):
        inconsistent.append("plan_not_object")
        plan = {}
    inconsistent += _plan_claim_findings(plan)
    planned_at = _parse_time(plan.get("planned_at"))
    if planned_at is None:
        inconsistent.append("plan_planned_at_invalid")
    elif (planned_at - now).total_seconds() > 60:
        inconsistent.append("audit_predates_plan")

    def _coerce(bundles, label):
        if not isinstance(bundles, (list, tuple)):
            blocked.append(f"{label}_archive_not_list")
            bundles = []
        bundles = list(bundles)
        if len(bundles) > MAX_ARCHIVE_BUNDLES:
            blocked.append(
                f"{label}_archive_too_large:"
                f"{len(bundles)}>{MAX_ARCHIVE_BUNDLES}")
            bundles = bundles[:MAX_ARCHIVE_BUNDLES]
        return bundles

    before_bundles = _coerce(before_bundles, "before")
    current_bundles = _coerce(current_bundles, "current")
    if not before_bundles:
        blocked.append("before_archive_empty")
    if not current_bundles:
        blocked.append("current_archive_empty")

    # Re-verify the plan by recomputation against the before set.
    plan_index = plan.get("index") \
        if isinstance(plan.get("index"), dict) else {}
    recomputed = None
    plan_verify = None
    if planned_at is not None and before_index is None \
            and plan_index.get("present") is True:
        blocked.append("before_index_missing_plan_recompute_owed")
        owed.append("before_index_owed")
        plan_verify = {"status": "blocked", "verdict_hash": None,
                       "plan_status": plan.get("status")
                       if isinstance(plan.get("status"), str)
                       else None,
                       "recomputed_plan_hash": None}
    elif planned_at is not None:
        plan_verify = verify_retention_plan(
            plan, before_bundles, index=before_index, now=now,
            policy=policy, identity_key=identity_key,
            identity_keys=identity_keys,
            rebind_proofs=rebind_proofs,
            bundle_paths=before_bundle_paths,
            max_demo_age_seconds=max_demo_age_seconds,
            allow_demo_identity_change=
            allow_demo_identity_change,
            expected_before_index_hash=
            expected_before_index_hash,
            before_index_anchor=before_index_anchor,
            prev_before_index_anchor=
            prev_before_index_anchor)
        for finding in plan_verify["inconsistent_findings"]:
            inconsistent.append(f"plan_verify:{finding}")
        if plan_verify["status"] == "blocked":
            for finding in plan_verify["blocked_findings"]:
                blocked.append(f"plan_verify:{finding}")
        try:
            recomputed = plan_retention(
                before_bundles, index=before_index, now=planned_at,
                policy=policy if policy is not None
                else plan.get("policy"),
                identity_key=identity_key,
                identity_keys=identity_keys,
                rebind_proofs=rebind_proofs,
                bundle_paths=before_bundle_paths,
                max_demo_age_seconds=max_demo_age_seconds,
                allow_demo_identity_change=
                allow_demo_identity_change,
                expected_before_index_hash=
                expected_before_index_hash,
                before_index_anchor=before_index_anchor,
                prev_before_index_anchor=
                prev_before_index_anchor)
        except (ValueError, OverflowError, RecursionError,
                MemoryError):
            recomputed = None  # named by plan_verify above
    if plan_verify is None:
        plan_verify = {"status": "inconsistent",
                       "verdict_hash": None,
                       "plan_status": None,
                       "recomputed_plan_hash": None}
    source_plan = recomputed if recomputed is not None else plan
    plan_status = source_plan.get("status") \
        if isinstance(source_plan.get("status"), str) else None

    # Expected sets from the (recomputed where possible) plan.
    expected = Counter()
    protected = Counter()
    keep = Counter()
    actionable = 0
    entries = source_plan.get("entries")
    if not isinstance(entries, list):
        inconsistent.append("plan_entries_not_list")
        entries = []
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict):
            inconsistent.append(f"plan_entry_{position}_not_object")
            continue
        bundle_hash = entry.get("bundle_hash")
        if not isinstance(bundle_hash, str) \
                or not _HEX64.match(bundle_hash):
            inconsistent.append(
                f"plan_entry_{position}_bundle_hash_invalid")
            continue
        classification = entry.get("classification")
        if classification == "prune_candidate":
            expected[bundle_hash] += 1
            if entry.get("actionable") is True:
                actionable += 1
        elif classification == "protected":
            protected[bundle_hash] += 1
        elif classification == "keep":
            keep[bundle_hash] += 1
        else:
            inconsistent.append(
                f"plan_entry_{position}_classification_invalid")
    after = source_plan.get("after_prune") \
        if isinstance(source_plan.get("after_prune"), dict) else {}
    demo_hash = after.get("first_complete_live_demo_hash")
    real_hash = after.get("first_real_live_bundle_hash")
    plan_policy = source_plan.get("policy") \
        if isinstance(source_plan.get("policy"), dict) else {}
    holds = [h for h in plan_policy.get(
        "legal_hold_bundle_hashes", [])
        if isinstance(h, str) and _HEX64.match(h)]

    # Observed sets: multiset difference by bundle hash.
    _, before_hashes = _bundle_hashes(
        before_bundles, identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs, audit_now=now,
        bundle_paths=before_bundle_paths,
        max_demo_age_seconds=max_demo_age_seconds,
        allow_demo_identity_change=allow_demo_identity_change)
    current_records, current_hashes = _bundle_hashes(
        current_bundles, identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs, audit_now=now,
        bundle_paths=current_bundle_paths,
        max_demo_age_seconds=max_demo_age_seconds,
        allow_demo_identity_change=allow_demo_identity_change)
    before_counter = Counter(
        h for h in before_hashes if isinstance(h, str))
    current_counter = Counter(
        h for h in current_hashes if isinstance(h, str))
    pruned = before_counter - current_counter
    added = current_counter - before_counter

    # Anything pruned beyond the candidate set is inconsistent,
    # named by the protection it violated.
    for bundle_hash in _expanded(pruned - expected):
        if bundle_hash in holds:
            inconsistent.append(f"legal_hold_missing:{bundle_hash}")
        if protected.get(bundle_hash):
            inconsistent.append(
                f"protected_bundle_missing:{bundle_hash}")
        elif keep.get(bundle_hash):
            inconsistent.append(
                f"keep_bundle_missing:{bundle_hash}")
        elif bundle_hash not in expected:
            inconsistent.append(
                f"unplanned_bundle_missing:{bundle_hash}")
    for bundle_hash in holds:
        if current_counter.get(bundle_hash, 0) < 1 \
                and f"legal_hold_missing:{bundle_hash}" \
                not in inconsistent:
            inconsistent.append(f"legal_hold_missing:{bundle_hash}")
    for bundle_hash in _expanded(added):
        blocked.append(
            f"unexpected_bundle_added_since_plan:{bundle_hash}")
    if added:
        owed.append("new_retention_plan_owed")

    # Phase: exact, partial, not executed, or nothing to prune.
    expected_count = sum(expected.values())
    pruned_count = sum(pruned.values())
    candidates_remaining = sum((expected - pruned).values())
    if expected_count == 0:
        phase = "no_candidates" if pruned_count == 0 \
            else "pruned_without_candidates"
        if pruned_count:
            inconsistent.append("prune_executed_without_candidates")
    elif pruned_count == 0:
        phase = "not_executed"
        blocked.append("prune_not_yet_executed")
        owed.append("owner_execution_owed")
        owed.append("index_rebuild_owed_after_prune")
    elif pruned == expected:
        phase = "executed_exact"
    elif not (pruned - expected):
        phase = "partially_executed"
        blocked.append(
            f"prune_partially_executed:"
            f"{pruned_count}/{expected_count}")
        owed.append("owner_execution_owed")
        owed.append("index_rebuild_owed_after_prune")
    else:
        phase = "pruned_beyond_plan"
        inconsistent.append("pruned_set_does_not_match_plan")
    if pruned_count and expected_count \
            and actionable < expected_count:
        # Candidates were named but never actionable (blocked
        # plan, missing/mismatched index): executing them is
        # inconsistent even when the set matches.
        inconsistent.append(
            "prune_executed_without_actionable_plan")

    # Protected anchors still present, chronology intact.
    demo_present = demo_hash is None \
        or current_counter.get(demo_hash, 0) >= 1
    real_present = real_hash is None \
        or current_counter.get(real_hash, 0) >= 1
    if demo_hash is not None and not demo_present:
        inconsistent.append(
            f"first_complete_live_demo_missing:{demo_hash}")
        if real_present and real_hash is not None:
            inconsistent.append(
                "demo_first_chronology_broken_post_prune")
    if real_hash is not None and not real_present:
        inconsistent.append(
            f"first_real_live_bundle_missing:{real_hash}")
    protected_all_present = all(
        current_counter.get(h, 0) >= n
        for h, n in protected.items())
    keep_all_present = all(
        current_counter.get(h, 0) >= n for h, n in keep.items())
    holds_all_present = all(
        current_counter.get(h, 0) >= 1 for h in holds)

    # Remaining set re-audited; index rebuild verified.
    current_audit = audit_archive(
        current_bundles, index=current_index, now=now,
        identity_key=identity_key, identity_keys=identity_keys,
        rebind_proofs=rebind_proofs,
        bundle_paths=current_bundle_paths,
        max_demo_age_seconds=max_demo_age_seconds,
        allow_demo_identity_change=allow_demo_identity_change)
    for finding in current_audit["inconsistent_findings"]:
        inconsistent.append(f"current_archive:{finding}")
    for finding in current_audit["blocked_findings"]:
        blocked.append(f"current_archive:{finding}")
    for item in current_audit["owed"]:
        if item != "archive_index_owed":
            owed.append(item)
    if current_index is not None \
            and not isinstance(current_index, dict):
        inconsistent.append("current_index_not_object")
    current_index_summary = current_audit["index"]
    rebuild_created = _parse_time(
        current_index.get("created_at")) \
        if isinstance(current_index, dict) else None
    created_after_plan = None
    if rebuild_created is not None and planned_at is not None:
        created_after_plan = \
            (planned_at - rebuild_created).total_seconds() <= 60
    rebuild_verified = False
    if phase in ("executed_exact", "no_candidates"):
        if current_index is None:
            blocked.append("index_rebuild_owed_after_prune"
                           if phase == "executed_exact"
                           else "current_index_missing")
            owed.append("index_rebuild_owed_after_prune"
                        if phase == "executed_exact"
                        else "archive_index_owed")
        elif not current_index_summary["ok"]:
            inconsistent.append(
                "current_index_does_not_agree_with_remaining")
        elif phase == "executed_exact" \
                and created_after_plan is not True:
            blocked.append("index_rebuild_predates_plan")
            owed.append("index_rebuild_owed_after_prune")
        elif current_index_summary.get(
                "symbol_spec_bound_entries") != \
                current_index_summary.get("entry_count"):
            # A rebuilt index that still does not record
            # quoting spec has not finished the rebuild:
            # legacy spec-less entries verify agreement but
            # never rebuild_verified.
            blocked.append(
                "index_rebuild_symbol_spec_unbound")
            owed.append("index_rebuild_owed_after_prune")
        elif current_index_summary.get(
                "identity_binding_bound_entries") != \
                current_index_summary.get("entry_count"):
            # Same for binding generation: a rebuilt index
            # still stating no generation either side has
            # not finished the rebuild.
            blocked.append(
                "index_rebuild_identity_binding_unbound")
            owed.append("index_rebuild_owed_after_prune")
        else:
            rebuild_verified = True
    elif current_index is None:
        blocked.append("current_index_missing")
        owed.append("archive_index_owed")
    elif not current_index_summary["ok"]:
        inconsistent.append(
            "current_index_does_not_agree_with_current")

    # Simulated after-prune set vs the observed remaining set.
    simulated_hashes = after.get("remaining_bundle_hashes")
    remaining_matches_simulation = None
    if isinstance(simulated_hashes, list) and all(
            isinstance(h, str) for h in simulated_hashes):
        remaining_matches_simulation = \
            Counter(simulated_hashes) == current_counter
        if phase == "executed_exact" \
                and not remaining_matches_simulation \
                and not added:
            inconsistent.append(
                "remaining_set_mismatch_after_prune")
    simulated_demo = None
    simulated_audit = after.get("simulated_audit") \
        if isinstance(after.get("simulated_audit"), dict) else {}
    if isinstance(simulated_audit.get("demo_first"), dict):
        simulated_demo = simulated_audit["demo_first"].get(
            "satisfied")
    demo_first = current_audit["demo_first"]
    chronology_preserved = bool(
        demo_present and real_present
        and (not demo_first["required"]
             or demo_first["satisfied"])
        and after.get("demo_first_chronology_preserved") is not False)
    if phase == "executed_exact" and not chronology_preserved \
            and "demo_first_chronology_broken_post_prune" \
            not in inconsistent:
        blocked.append("demo_first_chronology_not_preserved")

    # Per-role anchors: before (pre-prune, exact, must
    # not postdate the plan) is judged here; retention
    # is post-receipt only -- a /3 retention anchor
    # binds this receipt's audit_hash, so it cannot be
    # an input to minting it (self-reference, blocked
    # by name; present it to continuity), and an
    # unbound /2 or hash-only retention input blocks
    # rather than discharging the owed. Same anchor
    # object in both slots is aliasing, blocked by name.
    if isinstance(before_index_anchor, dict) \
            and isinstance(retention_index_anchor, dict) \
            and before_index_anchor.get("anchor_hash") \
            is not None \
            and before_index_anchor.get("anchor_hash") \
            == retention_index_anchor.get("anchor_hash"):
        blocked.append(
            "index_anchor_aliased_across_roles:"
            "before+retention")
    before_anchor_verdict, _b_blocked, _b_owed = \
        judge_role_anchor(
            before_index, role="before",
            expected_index_hash=expected_before_index_hash,
            index_anchor=before_index_anchor,
            prev_index_anchor=prev_before_index_anchor,
            external_proof=before_index_external_proof,
            external_trust=external_trust
            if before_index_external_proof is not None
            else None,
            now=now)
    _plan_hash = plan.get("plan_hash") \
        if isinstance(plan.get("plan_hash"), str) \
        and _HEX64.match(plan["plan_hash"]) else None
    retention_anchor_verdict, _r_blocked, _r_owed = \
        judge_role_anchor(
            current_index, role="retention",
            expected_index_hash=
            expected_retention_index_hash,
            index_anchor=retention_index_anchor,
            prev_index_anchor=prev_retention_index_anchor,
            expected_retention_plan_hash=_plan_hash,
            discontinuity_recompute_owed=
            retention_index_anchor is not None,
            external_proof=retention_index_external_proof,
            external_trust=external_trust
            if retention_index_external_proof is not None
            else None,
            now=now)
    if isinstance(retention_index_anchor, dict) \
            and retention_index_anchor.get("schema") \
            == ANCHOR_SCHEMA_V3:
        blocked.append(
            "retention_index_anchor_binds_audit_hash_"
            "self_reference")
        retention_anchor_verdict["declared_match"] = False
        retention_anchor_verdict["scope"] = "none"
        retention_anchor_verdict["anchored"] = False
        retention_anchor_verdict["findings"] = sorted(set(
            retention_anchor_verdict["findings"] + [
                "retention_index_anchor_binds_audit_hash_"
                "self_reference"]))
    _anchored_at = _parse_time(
        before_anchor_verdict.get("anchored_at"))
    if before_anchor_verdict["declared_match"] \
            and planned_at is not None \
            and _anchored_at is not None \
            and _anchored_at > planned_at:
        blocked.append("before_index_anchor_postdates_plan")
        before_anchor_verdict["declared_match"] = False
        before_anchor_verdict["scope"] = "none"
        before_anchor_verdict["anchored"] = False
    # proven_at is the trusted clock where proof
    # verified: late anchoring blocks even when the
    # declared anchored_at looks timely.
    _before_proven = _parse_time(
        before_anchor_verdict.get("proven_at")) \
        if before_anchor_verdict.get("anchored") is True \
        else None
    if before_anchor_verdict["declared_match"] \
            and planned_at is not None \
            and _before_proven is not None \
            and _before_proven > planned_at:
        blocked.append(
            "before_index_anchor_proven_after_plan")
        before_anchor_verdict["declared_match"] = False
        before_anchor_verdict["scope"] = "none"
        before_anchor_verdict["anchored"] = False
    if external_trust is not None and \
            before_index_external_proof is None and \
            retention_index_external_proof is None:
        blocked.append("external_proof_trust_without_proof")
    blocked += _b_blocked + _r_blocked
    if before_index is not None:
        owed += _b_owed
    if current_index is not None:
        owed += _r_owed
    _index_anchors = None
    if any(v is not None for v in (
            expected_before_index_hash, before_index_anchor,
            prev_before_index_anchor,
            expected_retention_index_hash,
            retention_index_anchor,
            prev_retention_index_anchor,
            before_index_external_proof,
            retention_index_external_proof,
            external_trust)):
        _index_anchors = {
            "before": before_anchor_verdict,
            "retention": retention_anchor_verdict}
    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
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
        "audited_at": _iso(now),
        "phase": phase,
        "plan_hash": plan.get("plan_hash")
        if isinstance(plan.get("plan_hash"), str) else None,
        "planned_at": _iso(planned_at),
        "plan_status": plan_status,
        "plan_verify": {
            "status": plan_verify["status"],
            "verdict_hash": plan_verify["verdict_hash"],
            "plan_status": plan_verify["plan_status"],
            "recomputed_plan_hash":
                plan_verify["recomputed_plan_hash"],
        },
        "counts": {
            "before": len(before_bundles),
            "current": len(current_bundles),
            "protected": sum(protected.values()),
            "keep": sum(keep.values()),
            "expected_prune": expected_count,
            "actionable_prune": actionable,
            "observed_pruned": pruned_count,
            "candidates_remaining": candidates_remaining,
            "added_since_plan": sum(added.values()),
            "protected_missing": sum(
                (protected - current_counter).values()),
            "keep_missing": sum(
                (keep - current_counter).values()),
            "legal_holds": len(holds),
            "legal_holds_missing": sum(
                1 for h in holds
                if current_counter.get(h, 0) < 1),
        },
        "expected_prune_bundle_hashes": _expanded(expected),
        "observed_pruned_bundle_hashes": _expanded(pruned),
        "added_bundle_hashes": _expanded(added),
        "remaining_bundle_hashes": [
            h for h in current_hashes if isinstance(h, str)],
        "protected_anchors": {
            "first_complete_live_demo_hash": demo_hash
            if isinstance(demo_hash, str) else None,
            "first_complete_live_demo_present": demo_present,
            "first_real_live_bundle_hash": real_hash
            if isinstance(real_hash, str) else None,
            "first_real_live_bundle_present": real_present,
            "protected_bundle_hashes": _expanded(protected),
            "protected_all_present": protected_all_present,
            "keep_all_present": keep_all_present,
            "legal_hold_bundle_hashes": sorted(holds),
            "legal_holds_all_present": holds_all_present,
        },
        "chronology": {
            "demo_first_required": demo_first["required"],
            "demo_first_satisfied": demo_first["satisfied"],
            "simulated_demo_first_satisfied": simulated_demo,
            "preserved_post_prune": chronology_preserved,
            "remaining_matches_simulation":
                remaining_matches_simulation,
        },
        "index": {
            "before": {
                "present": before_index is not None,
                "index_hash": before_index.get("index_hash")
                if isinstance(before_index, dict)
                and isinstance(before_index.get("index_hash"), str)
                else None,
                "plan_index_ok": plan_index.get("ok") is True,
            },
            "current": current_index_summary,
            **({"index_anchors": _index_anchors}
               if _index_anchors is not None else {}),
            "rebuild_verified": rebuild_verified,
            "rebuild_created_at": _iso(rebuild_created),
            "rebuild_created_after_plan": created_after_plan,
        },
        "current_archive": {
            "status": current_audit["status"],
            "verdict_hash": current_audit["verdict_hash"],
            "demo_first": demo_first,
            "findings": current_audit["findings"],
        },
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "owed": sorted(set(owed)
                       | {"capture_authenticity_owed"}),
        "deleted": False,
        "execution": {
            "deleted": False,
            "executed": False,
            "refusal": "retention_audit_never_deletes",
            "owner_action": (
                "owner_deletes_named_candidate_bundles_personally"
                "_then_rebuilds_index"
                if phase in ("not_executed",
                             "partially_executed") else None),
        },
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["audit_hash"] = _hash(receipt)
    return receipt


def verify_retention_audit(receipt, plan, before_bundles,
                           current_bundles, *,
                           before_index=None, current_index=None,
                           now=None, policy=None,
                           identity_key=None, identity_keys=None,
                           rebind_proofs=None,
                           before_bundle_paths=None,
                           current_bundle_paths=None,
                           max_demo_age_seconds=
                           MAX_DEMO_AGE_SECONDS,
                           allow_demo_identity_change=False,
                           expected_before_index_hash=None,
                           before_index_anchor=None,
                           prev_before_index_anchor=None,
                           expected_retention_index_hash=None,
                           retention_index_anchor=None,
                           prev_retention_index_anchor=None,
                           before_index_external_proof=None,
                           retention_index_external_proof=None,
                           external_trust=None) -> dict:
    """Recompute an audit receipt; compare exact, never upgrade.

    Recomputation happens at the receipt's own ``audited_at``
    (a caller ``now`` only bounds future-dating).  A matching
    blocked or inconsistent receipt verifies as exactly that --
    authentic, not complete.  Any divergence is inconsistent
    by name, including a re-hashed promotion to complete, a
    forged exact-execution phase, a forged index-rebuild
    claim, and deleted/live/promotion claims.
    """
    inconsistent: list[str] = []
    if not isinstance(receipt, dict):
        inconsistent.append("receipt_not_object")
        receipt = {}
    scan: list[str] = []
    _scan_index(receipt, "receipt", 0, [0], scan)
    inconsistent += [f.replace("index", "receipt", 1)
                     for f in scan]
    if set(receipt) != _AUDIT_KEYS:
        inconsistent.append("receipt_keys_mismatch")
    if receipt.get("schema") != SCHEMA:
        inconsistent.append("receipt_schema_mismatch")
    if receipt.get("deleted") is not False:
        inconsistent.append("receipt_deleted_claimed")
    execution = receipt.get("execution")
    if not isinstance(execution, dict) \
            or execution.get("deleted") is not False \
            or execution.get("executed") is not False:
        inconsistent.append("receipt_execution_claimed")
    if receipt.get("live_allowed") is not False:
        inconsistent.append("receipt_live_allowed_claimed")
    if receipt.get("promotion_authorized") is not False:
        inconsistent.append("receipt_promotion_claimed")
    if receipt.get("claim_scope") != \
            "consistency_only_not_capture_authenticity":
        inconsistent.append("receipt_claim_scope_mismatch")
    if receipt.get("capture_authenticity_proven") is not False:
        inconsistent.append(
            "receipt_capture_authenticity_claimed")
    body = {k: v for k, v in receipt.items()
            if k != "audit_hash"}
    try:
        claimed_hash_ok = isinstance(
            receipt.get("audit_hash"), str) \
            and bool(_HEX64.match(receipt["audit_hash"])) \
            and receipt["audit_hash"] == _hash(body)
    except (RecursionError, ValueError, MemoryError):
        claimed_hash_ok = False
    if not claimed_hash_ok:
        inconsistent.append("audit_hash_mismatch")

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
            recomputed = audit_retention(
                plan, before_bundles, current_bundles,
                before_index=before_index,
                current_index=current_index, now=audited_at,
                policy=policy, identity_key=identity_key,
                identity_keys=identity_keys,
                rebind_proofs=rebind_proofs,
                before_bundle_paths=before_bundle_paths,
                current_bundle_paths=current_bundle_paths,
                max_demo_age_seconds=max_demo_age_seconds,
                allow_demo_identity_change=
                allow_demo_identity_change,
                expected_before_index_hash=
                expected_before_index_hash,
                before_index_anchor=before_index_anchor,
                prev_before_index_anchor=
                prev_before_index_anchor,
                expected_retention_index_hash=
                expected_retention_index_hash,
                retention_index_anchor=retention_index_anchor,
                prev_retention_index_anchor=
                prev_retention_index_anchor,
                before_index_external_proof=
                before_index_external_proof,
                retention_index_external_proof=
                retention_index_external_proof,
                external_trust=external_trust)
        except (ValueError, OverflowError, RecursionError,
                MemoryError) as exc:
            inconsistent.append(f"receipt_policy_invalid:{exc}")
    blocked: list[str] = []
    if recomputed is not None:
        for key in sorted(_AUDIT_KEYS - {"audit_hash"}):
            if receipt.get(key) != recomputed[key]:
                inconsistent.append(f"receipt_{key}_mismatch")
        if receipt.get("status") == "complete" \
                and recomputed["status"] != "complete":
            inconsistent.append(
                "audit_status_promoted_to_complete_over_"
                f"{recomputed['status']}")
        if receipt.get("phase") == "executed_exact" \
                and recomputed["phase"] != "executed_exact":
            inconsistent.append(
                f"audit_phase_forged:executed_exact_over_"
                f"{recomputed['phase']}")
        claimed_index = receipt.get("index") \
            if isinstance(receipt.get("index"), dict) else {}
        if claimed_index.get("rebuild_verified") is True \
                and recomputed["index"]["rebuild_verified"] \
                is not True:
            inconsistent.append("index_rebuild_claim_forged")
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
        "audit_hash": receipt.get("audit_hash")
        if isinstance(receipt.get("audit_hash"), str) else None,
        "recomputed_audit_hash": recomputed["audit_hash"]
        if recomputed else None,
        "receipt_status": recomputed["status"]
        if recomputed else None,
        "phase": recomputed["phase"] if recomputed else None,
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "owed": ["capture_authenticity_owed"],
        "deleted": False,
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    verdict["verdict_hash"] = _hash(verdict)
    return verdict
