"""Terminal snapshot archive retention planning: never deletes.

PR #17 audits a kept archive and names retention bounds when
exceeded, but the owner still has to decide, bundle by bundle,
what may eventually go -- and the dangerous mistakes are all
silent: pruning the first complete live demo that makes the
first real bundle legitimate, pruning the only copy that shows
tampering, pruning the latest bundle of an environment, or
pruning against an index that no longer agrees with the
bundles on disk.  This module is that decision layer, and it
is a planner only:

- ``plan_retention()`` classifies every bundle ``protected``,
  ``keep``, or ``prune_candidate`` with named reasons under a
  strictly validated caller policy (``max_age_seconds``,
  ``keep_minimum_per_environment``,
  ``keep_minimum_per_proof_level``, caller-declared
  ``legal_hold_bundle_hashes``; unknown keys, bools, and
  non-positive ints are refused).  Hard protections: the first
  complete live demo, the first real live bundle, the latest
  bundle per environment, any inconsistent bundle (evidence of
  tampering is retained, never tidied away), legal holds, the
  keep-minimum newest per environment and per proof level, and
  anything within ``max_age_seconds`` (or future/unparseable).
  Honestly blocked or unclassifiable bundles are ``keep`` --
  owner review, not a prune candidate.  Only an old, complete,
  unprotected bundle is a candidate.
- A candidate is *actionable* only when the supplied archive
  index agrees exactly with the bundles and the archive audit
  is complete.  A missing or mismatched index, or a blocked /
  inconsistent archive, leaves candidates named but not
  actionable and the plan blocked/inconsistent by name.
- The plan simulates its own consequences before anyone acts:
  the remaining set is re-audited at capture, demo-first
  chronology preservation is proved or named broken, continuity
  anchors of the remaining set are recorded, and the owed
  owner actions (execute the deletion personally, then rebuild
  the index) are stated.  If pruning the named candidates
  would break a complete archive, actionability is withdrawn.
- ``verify_retention_plan()`` recomputes the plan from the
  bundles, index, and policy and compares it field by field.
  A re-hashed forgery that reclassifies a protected bundle,
  promotes a candidate to actionable, or claims deletion,
  live, or promotion is inconsistent by name.

Execution is refused by construction: there is no delete path
in this module, every plan and entry carries ``deleted:
False``, and the named owner action is the only route from
plan to pruned archive.

Honesty bound, inherited and unchanged: hashes are unkeyed and
``source`` is self-declared, so a hand-forged archive of
live-shaped bundles can plan *complete* without ever touching
a terminal -- tested explicitly.  This proves consistency at
capture, chronology, continuity, index agreement, and that the
named candidates are the ones the policy selects, never
capture authenticity.  ``live_allowed`` /
``promotion_authorized`` are always False.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from goldenswing.execution.terminal_snapshot_archive import (
    MAX_ARCHIVE_BUNDLES, MAX_DEMO_AGE_SECONDS, _scan_index,
    _verify_all, audit_archive, gate_rebind_proofs,
    judge_role_anchor)

SCHEMA = "goldenswing-terminal-snapshot-retention-plan/1"
VERIFY_SCHEMA = "goldenswing-terminal-snapshot-retention-verify/1"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_POLICY_KEYS = {
    "max_age_seconds", "keep_minimum_per_environment",
    "keep_minimum_per_proof_level", "legal_hold_bundle_hashes"}
_PLAN_KEYS = {
    "schema", "status", "ok", "planned_at", "policy",
    "bundle_count", "counts", "entries", "index",
    "archive_audit", "after_prune", "findings",
    "inconsistent_findings", "blocked_findings", "owed",
    "deleted", "execution", "claim_scope",
    "capture_authenticity_proven", "honesty_bound",
    "live_allowed", "promotion_authorized", "plan_hash"}
_ENVIRONMENTS = ("demo", "contest", "real")
_PROOF_LEVELS = ("live_terminal", "rehearsal", "blocked")
_HONESTY = ("Consistency at capture, chronology, continuity, "
            "index agreement and policy selection only; "
            "self-declared source and a receipt binding HMAC "
            "from whoever holds the identity key (unverified "
            "when no key is supplied) cannot prove capture "
            "authenticity. Live proof is the host run, "
            "demo first, bundles kept.")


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


def _positive_int(value, name):
    if not isinstance(value, int) or isinstance(value, bool) \
            or value <= 0:
        raise ValueError(f"policy_{name}_must_be_positive_int")
    return value


def normalize_policy(policy) -> dict:
    """Strictly validate a retention policy; refuse, never guess.

    ``max_age_seconds`` is required -- a planner that invents
    its own age bound would name candidates nobody declared.
    Keep-minimums default to 1.  Legal holds are bundle hashes
    the caller declares; duplicates and non-hash values refuse.
    """
    if not isinstance(policy, dict):
        raise ValueError("policy_must_be_object")
    unknown = [k for k in policy if k not in _POLICY_KEYS]
    if unknown:
        # Count only: key names are caller input and are
        # never echoed (secret-shaped / unbounded echo).
        raise ValueError(
            f"policy_unknown_keys:{len(unknown)}")
    if "max_age_seconds" not in policy:
        raise ValueError("policy_max_age_seconds_required")
    holds = policy.get("legal_hold_bundle_hashes", [])
    if not isinstance(holds, (list, tuple)):
        raise ValueError(
            "policy_legal_hold_bundle_hashes_must_be_list")
    if len(holds) > MAX_ARCHIVE_BUNDLES:
        raise ValueError("policy_legal_hold_bundle_hashes_too_many")
    for hold in holds:
        if not isinstance(hold, str) or not _HEX64.match(hold):
            raise ValueError(
                "policy_legal_hold_bundle_hash_must_be_hex64")
    if len(set(holds)) != len(holds):
        raise ValueError("policy_legal_hold_bundle_hashes_duplicate")
    return {
        "max_age_seconds": _positive_int(
            policy["max_age_seconds"], "max_age_seconds"),
        "keep_minimum_per_environment": _positive_int(
            policy.get("keep_minimum_per_environment", 1),
            "keep_minimum_per_environment"),
        "keep_minimum_per_proof_level": _positive_int(
            policy.get("keep_minimum_per_proof_level", 1),
            "keep_minimum_per_proof_level"),
        "legal_hold_bundle_hashes": sorted(holds),
    }


def _protections(records, policy, now):
    """Map sequence -> sorted hard-protection reasons."""
    reasons = {r["sequence"]: [] for r in records}

    def protect(record, reason):
        if record is not None:
            reasons[record["sequence"]].append(reason)

    first_demo = next(
        (r for r in records
         if r["verdict"]["status"] == "complete"
         and r["proof_level"] == "live_terminal"
         and r["environment"] == "demo"), None)
    protect(first_demo, "first_complete_live_demo")
    first_real = next(
        (r for r in records
         if r["proof_level"] == "live_terminal"
         and r["environment"] == "real"), None)
    protect(first_real, "first_real_live_bundle")

    for field, minimum, reason in (
            ("environment",
             policy["keep_minimum_per_environment"],
             "keep_minimum_per_environment"),
            ("proof_level",
             policy["keep_minimum_per_proof_level"],
             "keep_minimum_per_proof_level")):
        groups = {}
        for record in records:
            if isinstance(record[field], str):
                groups.setdefault(record[field], []).append(record)
        for group in groups.values():
            # Records are capture-ordered; newest are last.
            for record in group[-minimum:]:
                protect(record, reason)
    latest_by_env = {}
    for record in records:
        if isinstance(record["environment"], str):
            latest_by_env[record["environment"]] = record
    for record in latest_by_env.values():
        protect(record, "latest_per_environment")

    holds = set(policy["legal_hold_bundle_hashes"])
    for record in records:
        if record["verdict"]["status"] == "inconsistent":
            protect(record, "inconsistent_evidence_retained")
        if record["verdict"].get("bundle_hash") in holds:
            protect(record, "legal_hold")
        captured = record["captured"]
        if captured is None:
            protect(record, "captured_at_unparseable")
        elif (captured - now).total_seconds() > 60:
            protect(record, "captured_in_future")
        elif (now - captured).total_seconds() \
                <= policy["max_age_seconds"]:
            protect(record, "within_max_age")
    return {seq: sorted(set(items))
            for seq, items in reasons.items()}


def plan_retention(bundles, *, index=None, now=None, policy=None,
                   identity_key=None, identity_keys=None,
                   rebind_proofs=None, bundle_paths=None,
                   max_demo_age_seconds=MAX_DEMO_AGE_SECONDS,
                   allow_demo_identity_change=False,
                   expected_before_index_hash=None,
                   before_index_anchor=None,
                   prev_before_index_anchor=None) -> dict:
    """Plan retention for a kept archive.  Deletes nothing.

    ``policy`` is required and strictly validated (see
    ``normalize_policy``); an invalid policy raises
    ``ValueError`` rather than planning under a guessed bound.
    Garbage bundles/index never crash the planner: they plan
    blocked/inconsistent with candidates not actionable.
    ``bundle_paths`` are the archive-relative (or
    ``external:<basename>``) labels the index binds each bundle
    to, parallel to ``bundles``; omitting them against a
    path-bound index mismatches by name, never silently.
    ``max_demo_age_seconds`` / ``allow_demo_identity_change``
    carry the archive audit's demo-proof expiry/binding terms
    unchanged (demo bound to first real by symbol + server/
    login HMAC unless an identity change is declared).
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    policy = normalize_policy(policy)
    inconsistent: list[str] = []
    blocked: list[str] = []
    owed: list[str] = []
    if not isinstance(bundles, (list, tuple)):
        bundles = []
        blocked.append("archive_not_list")
    bundles = list(bundles)
    bundle_count = len(bundles)
    if bundle_count > MAX_ARCHIVE_BUNDLES:
        blocked.append(
            f"archive_too_large:{bundle_count}>{MAX_ARCHIVE_BUNDLES}")
        bundles = bundles[:MAX_ARCHIVE_BUNDLES]
    if not bundles:
        blocked.append("archive_empty")

    # Non-parallel labels are named by the audit; records then
    # carry no path rather than a misaligned one.
    record_paths = list(bundle_paths) if isinstance(
        bundle_paths, (list, tuple)) \
        and len(bundle_paths) == len(bundles) else None
    rebind_proofs, _gate_blocked, _gate_owed, _gate_notes \
        = gate_rebind_proofs(
            rebind_proofs, index, identity_keys, now=now)
    blocked += _gate_blocked
    owed += _gate_owed
    audit = audit_archive(
        bundles, index=index, now=now,
        identity_key=identity_key, identity_keys=identity_keys,
        rebind_proofs=rebind_proofs, bundle_paths=bundle_paths,
        max_demo_age_seconds=max_demo_age_seconds,
        allow_demo_identity_change=allow_demo_identity_change)
    records = _verify_all(
        bundles, identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs, audit_now=now,
        bundle_paths=record_paths,
        max_demo_age_seconds=max_demo_age_seconds,
        allow_demo_identity_change=allow_demo_identity_change)
    if any(isinstance(r.get("manifest"), dict)
           and r["manifest"].get("identity_binding_hmac")
           is None
           and (r.get("login_hmac") or r.get("key_id"))
           for r in records):
        # Legacy unbound identity is transplant-shaped:
        # archive blocks by the same name; prune never
        # actionable (defense in depth).
        blocked.append(
            "identity_binding_unbound_legacy_not_actionable")
        owed.append("identity_binding_rebind_owed")
    if any("identity_binding_v1_"
           "source_capture_receipt_unbound"
           in (r.get("verdict", {}).get("owed") or [])
           or r.get("verdict", {}).get(
               "identity_binding_version") == 1
           for r in records):
        # v1 binding does not bind source/capture/receipt:
        # archive blocks by the same name; prune never
        # actionable (defense in depth).
        blocked.append(
            "identity_binding_v1_not_actionable")
        owed.append("identity_binding_rebind_owed")
    if any("identity_binding_v2_"
           "symbol_spec_unbound"
           in (r.get("verdict", {}).get("owed") or [])
           or r.get("verdict", {}).get(
               "identity_binding_version") == 2
           for r in records):
        # v2 binding does not bind quoting spec: prune
        # never actionable (defense in depth).
        blocked.append(
            "identity_binding_v2_not_actionable")
        owed.append("identity_binding_rebind_owed")
    if any("identity_binding_v3_"
           "symbol_spec_unknown"
           in (r.get("verdict", {}).get("owed") or [])
           for r in records):
        # v3 HMAC over unknown (None, None) spec: version
        # alone is not spec-bound proof, never actionable.
        blocked.append(
            "identity_binding_v3_symbol_spec_unknown_"
            "not_actionable")
        owed.append("identity_binding_rebind_owed")
    protections = _protections(records, policy, now)

    present_hashes = {r["verdict"].get("bundle_hash")
                      for r in records}
    for hold in policy["legal_hold_bundle_hashes"]:
        if hold not in present_hashes:
            blocked.append(f"legal_hold_hash_not_in_archive:{hold}")

    # Index gate: no exact index agreement, no actionable plan.
    index_summary = audit["index"]
    if index is None:
        blocked.append("index_missing_candidates_not_actionable")
        owed.append("archive_index_owed")
    elif not index_summary["ok"]:
        blocked.append("index_mismatch_candidates_not_actionable")
    # Before-role anchor for the planning index: exact,
    # role-bound; supplied inputs never silently dropped.
    before_anchor_verdict, _b_blocked, _b_owed = \
        judge_role_anchor(
            index, role="before",
            expected_index_hash=expected_before_index_hash,
            index_anchor=before_index_anchor,
            prev_index_anchor=prev_before_index_anchor,
            now=now)
    if any(v is not None for v in (
            expected_before_index_hash, before_index_anchor,
            prev_before_index_anchor)):
        blocked += _b_blocked
        owed += _b_owed
    if audit["status"] == "inconsistent":
        inconsistent.append("archive_audit_inconsistent")
    elif audit["status"] == "blocked":
        blocked.append("archive_audit_blocked")
    for item in audit["owed"]:
        owed.append(item)

    seen_hashes = set()
    entries = []
    for record in records:
        verdict = record["verdict"]
        bundle_hash = verdict.get("bundle_hash")
        duplicate = bundle_hash in seen_hashes
        seen_hashes.add(bundle_hash)
        captured = record["captured"]
        age = int((now - captured).total_seconds()) \
            if captured is not None else None
        hard = protections[record["sequence"]]
        if hard:
            classification = "protected"
            reasons = list(hard)
            if age is not None \
                    and age > policy["max_age_seconds"]:
                reasons.append("older_than_max_age_but_protected")
        elif verdict["status"] != "complete" and not duplicate:
            classification = "keep"
            reasons = [f"{verdict['status']}_at_capture_owner_review"]
        elif record["environment"] not in _ENVIRONMENTS \
                or record["proof_level"] not in _PROOF_LEVELS:
            classification = "keep"
            reasons = ["unclassifiable_environment_or_proof"]
        else:
            classification = "prune_candidate"
            reasons = ["older_than_max_age", "complete_at_capture",
                       "no_protection_applies"]
            if duplicate:
                reasons.append("duplicate_bundle_copy")
        entries.append({
            "sequence": record["sequence"],
            "captured_at": _iso(captured),
            "environment": record["environment"],
            "proof_level": record["proof_level"],
            "symbol": record["symbol"],
            "symbol_digits": record.get("symbol_digits"),
            "symbol_point": record.get("symbol_point"),
            "status_at_capture": verdict["status"],
            "bundle_hash": bundle_hash,
            "bundle_path": record.get("bundle_path"),
            "age_seconds_at_plan": age,
            "classification": classification,
            "reasons": sorted(set(reasons)),
            "actionable": False,
            "deleted": False,
        })

    candidates = [e for e in entries
                  if e["classification"] == "prune_candidate"]
    remaining_records = [
        r for r, e in zip(records, entries)
        if e["classification"] != "prune_candidate"]
    remaining_bundles = [r["bundle"] for r in remaining_records]
    simulated = audit_archive(
        remaining_bundles, now=now, identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs,
        bundle_paths=[r.get("bundle_path")
                      for r in remaining_records]
        if record_paths is not None else None,
        max_demo_age_seconds=max_demo_age_seconds,
        allow_demo_identity_change=allow_demo_identity_change) \
        if remaining_bundles else None

    def anchor_hash(status, proof, environment, pool):
        for record in pool:
            if (status is None
                    or record["verdict"]["status"] == status) \
                    and record["proof_level"] == proof \
                    and record["environment"] == environment:
                return record["verdict"].get("bundle_hash")
        return None

    demo_hash = anchor_hash("complete", "live_terminal", "demo",
                            records)
    real_hash = anchor_hash(None, "live_terminal", "real", records)
    remaining_hashes = [r["verdict"].get("bundle_hash")
                        for r in remaining_records]
    chronology_preserved = (
        (demo_hash is None or demo_hash in remaining_hashes)
        and (real_hash is None or real_hash in remaining_hashes)
        and (simulated is None
             or simulated["demo_first"]["satisfied"]
             == audit["demo_first"]["satisfied"]))
    if candidates and not chronology_preserved:
        blocked.append("prune_would_break_demo_first_chronology")
    if candidates and audit["status"] == "complete" \
            and (simulated is None
                 or simulated["status"] != "complete"):
        blocked.append("prune_would_break_remaining_archive:"
                       + (simulated["status"] if simulated
                          else "empty"))

    anchors = {}
    for environment in sorted({r["environment"]
                               for r in remaining_records
                               if isinstance(r["environment"], str)}):
        scoped = [r for r in remaining_records
                  if r["environment"] == environment]
        anchors[environment] = {
            "remaining": len(scoped),
            "first_bundle_hash":
                scoped[0]["verdict"].get("bundle_hash"),
            "latest_bundle_hash":
                scoped[-1]["verdict"].get("bundle_hash"),
        }
    after_prune = {
        "simulated": bool(candidates),
        "remaining_count": len(remaining_records),
        "remaining_bundle_hashes": remaining_hashes,
        "candidate_bundle_hashes":
            [e["bundle_hash"] for e in candidates],
        "simulated_audit": {
            "status": simulated["status"] if simulated else None,
            "bundle_count": simulated["bundle_count"]
            if simulated else 0,
            "demo_first": simulated["demo_first"]
            if simulated else None,
            "continuity": simulated["continuity"]
            if simulated else {},
            "symbols": simulated["symbols"] if simulated else [],
            "symbol_specs": simulated.get("symbol_specs", [])
            if simulated else [],
            "findings": simulated["findings"] if simulated else [],
            "verdict_hash": simulated["verdict_hash"]
            if simulated else None,
        },
        "demo_first_chronology_preserved": chronology_preserved,
        "first_complete_live_demo_hash": demo_hash,
        "first_real_live_bundle_hash": real_hash,
        "continuity_anchors": anchors,
        "index_rebuild_owed": bool(candidates),
        "owner_actions": (
            ["owner_deletes_named_candidate_bundles_personally",
             "rebuild_archive_index_after_prune",
             "reaudit_archive_against_rebuilt_index"]
            if candidates else []),
    }
    if candidates:
        owed.append("index_rebuild_owed_after_prune")
        owed.append("owner_execution_owed")

    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
    actionable = bool(candidates) and not inconsistent \
        and not blocked and audit["status"] == "complete" \
        and index_summary["ok"]
    if actionable:
        for entry in candidates:
            entry["actionable"] = True
    if inconsistent:
        status = "inconsistent"
    elif blocked:
        status = "blocked"
    else:
        status = "complete"
    plan = {
        "schema": SCHEMA,
        "status": status,
        "ok": status == "complete",
        "planned_at": _iso(now),
        "policy": policy,
        "bundle_count": bundle_count,
        "counts": {
            "protected": sum(1 for e in entries
                             if e["classification"] == "protected"),
            "keep": sum(1 for e in entries
                        if e["classification"] == "keep"),
            "prune_candidate": len(candidates),
            "actionable_prune_candidate": sum(
                1 for e in candidates if e["actionable"]),
        },
        "entries": entries,
        "index": ({**index_summary,
                   "index_anchor": before_anchor_verdict}
                  if any(v is not None for v in (
                      expected_before_index_hash,
                      before_index_anchor,
                      prev_before_index_anchor))
                  else index_summary),
        "archive_audit": {
            "status": audit["status"],
            "verdict_hash": audit["verdict_hash"],
            "demo_first": audit["demo_first"],
            "findings": audit["findings"],
        },
        "after_prune": after_prune,
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "owed": sorted(set(owed)
                       | {"capture_authenticity_owed"}),
        "deleted": False,
        "execution": {
            "deleted": False,
            "executed": False,
            "refusal": "retention_planner_never_deletes",
            "owner_action":
                "owner_deletes_named_candidate_bundles_personally"
                "_then_rebuilds_index" if candidates else None,
        },
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    plan["plan_hash"] = _hash(plan)
    return plan


def verify_retention_plan(plan, bundles, *, index=None, now=None,
                          policy=None, identity_key=None,
                          identity_keys=None, rebind_proofs=None,
                          bundle_paths=None,
                          max_demo_age_seconds=MAX_DEMO_AGE_SECONDS,
                          allow_demo_identity_change=False,
                          expected_before_index_hash=None,
                          before_index_anchor=None,
                          prev_before_index_anchor=None) -> dict:
    """Recompute a plan from bundles/index/policy; compare exact.

    Recomputation happens at the plan's own ``planned_at`` (a
    caller ``now`` only bounds how stale that may be named);
    ``policy`` defaults to the plan's declared policy, so a
    supplied policy that differs surfaces as a mismatch.  A
    matching but blocked plan verifies blocked -- authentic,
    not actionable.  Any divergence is inconsistent by name.
    """
    inconsistent: list[str] = []
    blocked: list[str] = []
    recomputed = None
    if not isinstance(plan, dict):
        inconsistent.append("plan_not_object")
        plan = {}
    scan: list[str] = []
    _scan_index(plan, "plan", 0, [0], scan)
    inconsistent += [f.replace("index", "plan", 1) for f in scan]
    if set(plan) != _PLAN_KEYS:
        inconsistent.append("plan_keys_mismatch")
    if plan.get("schema") != SCHEMA:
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

    planned_at = _parse_time(plan.get("planned_at"))
    if planned_at is None:
        inconsistent.append("plan_planned_at_invalid")
    else:
        if now is not None:
            if now.tzinfo is None:
                raise ValueError("now must be timezone-aware")
            if (planned_at - now).total_seconds() > 60:
                inconsistent.append("plan_planned_in_future")
        try:
            recomputed = plan_retention(
                bundles, index=index, now=planned_at,
                policy=policy if policy is not None
                else plan.get("policy"),
                identity_key=identity_key,
                identity_keys=identity_keys,
                rebind_proofs=rebind_proofs,
                bundle_paths=bundle_paths,
                max_demo_age_seconds=max_demo_age_seconds,
                allow_demo_identity_change=
                allow_demo_identity_change,
                expected_before_index_hash=
                expected_before_index_hash,
                before_index_anchor=before_index_anchor,
                prev_before_index_anchor=
                prev_before_index_anchor)
        except (ValueError, OverflowError, RecursionError,
                MemoryError) as exc:
            inconsistent.append(f"plan_policy_invalid:{exc}")
    if recomputed is not None:
        for key in sorted(_PLAN_KEYS - {"plan_hash"}):
            if plan.get(key) != recomputed[key]:
                inconsistent.append(f"plan_{key}_mismatch")
        planned_entries = plan.get("entries")
        if isinstance(planned_entries, list):
            for claimed, actual in zip(planned_entries,
                                       recomputed["entries"]):
                if not isinstance(claimed, dict):
                    continue
                sequence = actual["sequence"]
                if actual["classification"] == "protected" \
                        and claimed.get("classification") \
                        != "protected":
                    inconsistent.append(
                        "protected_entry_reclassified:"
                        f"entry_{sequence}")
                if claimed.get("actionable") is True \
                        and actual["actionable"] is not True:
                    inconsistent.append(
                        "prune_candidate_promoted_to_actionable:"
                        f"entry_{sequence}")
                if claimed.get("deleted") is not False:
                    inconsistent.append(
                        f"entry_{sequence}_deleted_claimed")
        if not inconsistent and recomputed["status"] != "complete":
            blocked.append(
                f"plan_authentic_but_{recomputed['status']}")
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
        "plan_hash": plan.get("plan_hash")
        if isinstance(plan.get("plan_hash"), str) else None,
        "recomputed_plan_hash": recomputed["plan_hash"]
        if recomputed else None,
        "plan_status": recomputed["status"] if recomputed else None,
        "actionable_prune_candidate":
            recomputed["counts"]["actionable_prune_candidate"]
            if recomputed else None,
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
