"""Terminal continuity monitor: is the evidence stream still alive?

The archive audit (planned PR #17) checks a kept set of bundles,
the retention planner (#18) names what may leave, and the
retention audit (#19) checks an observed prune matched its
plan.  None of them answers the ongoing question an owner
actually asks between captures: is capture still happening on
cadence, has it gone stale, did the account/server/symbol
identity drift, does demo-before-real chronology still hold as
new bundles land, and does the retention chain still cohere
with the archive as it exists *now* (including captures added
after the last retention audit)?  This module is that monitor,
and it is read-only and send-free:

- ``monitor_continuity()`` re-audits the current archive at
  capture (index agreement included), then measures cadence:
  every inter-capture gap classified ok / late / exceeded
  against the caller's declared expected cadence and maximum
  gap, with an estimated missing-capture count per gap.  A gap
  that exceeds the maximum is blocked *unless* a recomputation-
  verified retention audit explains it: captures the owner
  pruned under the plan, whose before-archive timestamps
  subdivide the gap into sub-gaps within the maximum, mark the
  gap ``explained_by_retention_prune`` instead of blaming the
  capture stream for the owner's own retention.
- Staleness is named, never blurred: age of the newest capture
  past the expected cadence is a late-capture warning; past
  ``stale_after_seconds`` it blocks as stale.  The receipt
  carries a digest-only alert plan (next expected capture,
  stale deadline, overdue seconds, per-alert severity) with
  ``external_send: False`` / ``sent: False`` -- the monitor
  composes the digest, it never sends it anywhere.
- Identity continuity drift is located, not just counted:
  per-environment login/server HMAC transitions and symbol
  base/variant transitions are named by entry sequence (hashes
  and sequences only, never raw login/server).  Demo-to-real
  chronology continuity reports the first complete live demo,
  the first real live bundle, their delta, environment runs,
  and blocks a real bundle with no strictly earlier complete
  live demo.
- The retention chain is checked against the present, not
  just its own moment: plan/audit hash and claim coherence,
  audit remaining set must still be present (a remaining
  bundle missing now is inconsistent -- the archive shrank
  after the audit with no new plan), captures added after the
  audit are counted as continuity progress, and the audit is
  recomputed over its audit-time subset when the before
  archive and audit-time index are supplied.  Missing
  recomputation inputs block by name; nothing is guessed.
- ``verify_continuity()`` recomputes the receipt at its own
  ``monitored_at`` and compares field by field.  A re-hashed
  promotion of a blocked receipt to complete, a forged
  explained-gap or alert-sent claim, and deleted/live/
  promotion claims are inconsistent by name.  An authentic
  blocked or inconsistent receipt verifies as exactly that.

The monitor never deletes, rotates, rewrites, or sends: there
is no such code path, and every receipt carries
``deleted: False`` with the refusal named.

Honesty bound, inherited and unchanged: hashes are unkeyed and
``source`` is self-declared, so a hand-forged archive, plan,
prune, rebuilt index, and audit receipt of live-shaped bundles
can monitor *complete* without ever touching a terminal --
tested explicitly.  Every receipt therefore carries
``claim_scope: consistency_only_not_capture_authenticity`` and
``capture_authenticity_proven: False`` (the #16 downgrade,
consumed here, never upgraded), the archive's named ``owed``
items (external index anchor, private snapshot storage, host
live capture) are propagated by name, and the demo-first
binding/expiry the archive re-verified is reported, not
assumed.  This proves consistency at capture, chronology,
continuity, cadence, and chain coherence only, never capture
authenticity and never that a capture will happen next.
``live_allowed`` / ``promotion_authorized`` are always False.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_retention_audit import (
    SCHEMA as AUDIT_SCHEMA, verify_retention_audit)
from goldenswing.execution.terminal_snapshot_archive import (
    MAX_ARCHIVE_BUNDLES, _clean_digits, _clean_point,
    _scan_index, _spec_coherent, _symbol_base,
    _verify_all, audit_archive,
    gate_rebind_proofs, judge_role_anchor, rebind_covers,
    retention_discontinuity_descriptor,
    verified_index_entries)
from goldenswing.execution.terminal_snapshot_retention import (
    SCHEMA as PLAN_SCHEMA, verify_retention_plan)

SCHEMA = "goldenswing-terminal-continuity/1"
# Declared sane maximum for every policy seconds bound
# (cadence / max gap / stale-after): five leap years.  An
# unbounded positive int (10**18 and beyond) is refused by
# name here instead of overflowing timedelta arithmetic
# downstream, so a forged receipt carrying such a policy
# verifies inconsistent, never crashes.
MAX_POLICY_SECONDS = 5 * 366 * 86400
VERIFY_SCHEMA = "goldenswing-terminal-continuity-verify/1"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_POLICY_KEYS = {
    "expected_cadence_seconds", "max_gap_seconds",
    "stale_after_seconds", "require_index",
    "require_live_demo", "require_retention_chain",
    "allow_symbol_variant_change", "expected_symbol",
    "expected_symbol_digits", "expected_symbol_point",
    "allow_demo_identity_change"}
_POLICY_DEFAULTS = {
    "expected_cadence_seconds": 86400,
    "max_gap_seconds": 172800,
    "stale_after_seconds": 172800,
    "require_index": True,
    "require_live_demo": False,
    "require_retention_chain": False,
    "allow_symbol_variant_change": False,
    "allow_demo_identity_change": False,
    "expected_symbol": None,
    "expected_symbol_digits": None,
    "expected_symbol_point": None}
_RECEIPT_KEYS = {
    "schema", "status", "ok", "monitored_at", "policy",
    "counts", "timeline", "cadence", "staleness", "identity",
    "chronology", "retention_chain", "archive", "alert_plan",
    "findings", "inconsistent_findings", "blocked_findings",
    "warnings", "owed", "deleted", "execution",
    "claim_scope", "capture_authenticity_proven",
    "honesty_bound", "live_allowed", "promotion_authorized",
    "continuity_hash"}
CLAIM_SCOPE = "consistency_only_not_capture_authenticity"
_HONESTY = ("Consistency at capture, chronology, continuity, "
            "cadence, identity-drift location and retention-"
            "chain coherence only; unkeyed hashes and self-"
            "declared source cannot prove capture authenticity "
            "or that a capture will happen next. Live proof is "
            "the host run, demo first, bundles kept.")
_SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
# Archive findings the monitor re-derives with locations; the
# archive's unlocated duplicates are dropped, not double-named.
_ARCHIVE_SUPERSEDED_PREFIXES = (
    "account_identity_changed_in_archive",
    "server_identity_changed_in_archive",
    "identity_key_generation_changed_in_archive",
    "identity_key_generation_unknown_in_archive",
    "symbol_changed_in_archive",
    "demo_before_first_real_missing",
    "demo_not_strictly_before_first_real")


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


def _plus_seconds(moment, seconds):
    """moment + seconds, or None past the datetime range.

    Policy seconds are capped, but a forged capture near
    year 9999 plus even a capped bound overflows timedelta
    arithmetic; the deadline is then unnameable, not a crash.
    """
    if moment is None:
        return None
    try:
        return moment + timedelta(seconds=seconds)
    except OverflowError:
        return None


def normalize_continuity_policy(policy=None) -> dict:
    """Strictly validate a continuity policy; refuse, never guess.

    Bounds are caller-declared: a maximum gap below the expected
    cadence would block an on-cadence stream, so it refuses as
    incoherent rather than monitoring under a bound nobody can
    satisfy.  Unknown keys refuse.  ``policy=None`` is the
    documented daily-capture default set.
    """
    if policy is None:
        policy = {}
    if not isinstance(policy, dict):
        raise ValueError("policy_must_be_object")
    unknown = [k for k in policy if k not in _POLICY_KEYS]
    if unknown:
        # Count only: key names are caller input and are
        # never echoed (secret-shaped / unbounded echo).
        raise ValueError(
            f"policy_unknown_keys:{len(unknown)}")
    for name in ("expected_cadence_seconds", "max_gap_seconds",
                 "stale_after_seconds"):
        value = policy.get(name)
        if isinstance(value, int) \
                and not isinstance(value, bool) \
                and value > MAX_POLICY_SECONDS:
            raise ValueError(
                f"policy_{name}_exceeds_max_seconds:"
                f"{MAX_POLICY_SECONDS}")
    merged = dict(_POLICY_DEFAULTS)
    merged.update(policy)
    for name in ("expected_cadence_seconds", "max_gap_seconds",
                 "stale_after_seconds"):
        value = merged[name]
        if not isinstance(value, int) or isinstance(value, bool) \
                or value <= 0:
            raise ValueError(f"policy_{name}_must_be_positive_int")
        if value > MAX_POLICY_SECONDS:
            raise ValueError(
                f"policy_{name}_exceeds_max_seconds:"
                f"{MAX_POLICY_SECONDS}")
    if merged["max_gap_seconds"] < merged["expected_cadence_seconds"]:
        raise ValueError(
            "policy_max_gap_must_be_at_least_expected_cadence")
    for name in ("require_index", "require_live_demo",
                 "require_retention_chain",
                 "allow_symbol_variant_change",
                 "allow_demo_identity_change"):
        if not isinstance(merged[name], bool):
            raise ValueError(f"policy_{name}_must_be_bool")
    symbol = merged["expected_symbol"]
    if symbol is not None and (
            not isinstance(symbol, str) or not symbol
            or len(symbol) > 32
            or any(ch.isspace() or ord(ch) < 32 for ch in symbol)):
        raise ValueError("policy_expected_symbol_invalid")
    digits = merged["expected_symbol_digits"]
    point = merged["expected_symbol_point"]
    if (digits is None) != (point is None):
        raise ValueError(
            "policy_expected_symbol_spec_pair_required")
    if digits is not None and (
            _clean_digits(digits) != digits
            or type(point) is not float
            or _clean_point(point) != point
            or not _spec_coherent(digits, point)):
        raise ValueError(
            "policy_expected_symbol_spec_incoherent")
    return merged


LEGACY_POLICY_FINDING = (
    "receipt_legacy_policy_allow_demo_identity_change_unbound")
# Continuity receipts minted before identity named per-
# environment terminal-build downgrades/unknown/latest-known/
# latest-bundle plus environmentless bundles carry the exact
# old identity shape.  Blocked remint class, never complete,
# never tamper for the old shape alone.
LEGACY_IDENTITY_FINDING = (
    "receipt_legacy_continuity_identity_unbound")
_LEGACY_IDENTITY_ENV_KEYS = (
    "terminal_build_downgrades",
    "terminal_build_unknown_bundles",
    "latest_known_terminal_build",
    "latest_bundle_terminal_build")


def legacy_identity_expected(recomputed):
    """Old identity-shape reconstruction of a continuity receipt."""
    expected = copy.deepcopy(recomputed)
    identity = expected.get("identity")
    if not isinstance(identity, dict):
        return None
    environments = identity.get("environments")
    if not isinstance(environments, dict):
        return None
    for env in environments.values():
        if isinstance(env, dict):
            for key in _LEGACY_IDENTITY_ENV_KEYS:
                env.pop(key, None)
    identity.pop("environmentless", None)
    return expected


def _stored_identity_is_legacy(receipt):
    identity = receipt.get("identity")
    if not isinstance(identity, dict) \
            or "environmentless" in identity:
        return False
    environments = identity.get("environments")
    if not isinstance(environments, dict):
        return False
    return all(
        isinstance(env, dict)
        and not any(key in env
                    for key in _LEGACY_IDENTITY_ENV_KEYS)
        for env in environments.values())


def legacy_policy_filled(policy, extra_keys=()):
    """Filled policy for an exact pre-allow-key policy, or None.

    Receipts minted before ``allow_demo_identity_change``
    joined the continuity policy carry the exact old key set
    (continuity keys minus that key, plus any caller layer's
    extra keys).  Pre-key semantics had no demo identity
    waiver at all, so filling ``False`` is semantically
    exact, not an approximation.  Anything else -- a missing
    second key, an unknown key, an invalid value -- is not
    the legacy shape and returns None.  The legacy shape
    verifies blocked, never complete and never tamper for
    the missing key alone (the legacy identity_key_id
    receipt decision): a new receipt stripped of the key
    and rehashed is indistinguishable and lands in the same
    blocked class, so acceptance cannot launder; where
    ``allow=true`` mattered, recompute under ``False``
    diverges and stays inconsistent.
    """
    if not isinstance(policy, dict):
        return None
    # Garbage extra_keys is not the legacy shape: refuse by
    # returning None, never crash and never echo the value.
    # Extra keys are the caller layer's bool policy keys
    # (health require_*); a non-bool extra value is invalid.
    if isinstance(extra_keys, (str, bytes)) \
            or not hasattr(extra_keys, "__iter__"):
        return None
    try:
        extra = set(extra_keys)
    except TypeError:
        return None
    if any(not isinstance(k, str) or not k for k in extra) \
            or extra & _POLICY_KEYS:
        return None
    _legacy_drops = (
        {"allow_demo_identity_change"},
        {"expected_symbol_digits",
         "expected_symbol_point"},
        {"allow_demo_identity_change",
         "expected_symbol_digits",
         "expected_symbol_point"})
    if not any(set(policy) == (_POLICY_KEYS - drop) | extra
               for drop in _legacy_drops):
        return None
    if any(not isinstance(policy[k], bool) for k in extra):
        return None
    filled = dict(policy)
    # Pre-key semantics: no demo waiver, no expected spec.
    # Filling those defaults is semantically exact.
    filled.setdefault("allow_demo_identity_change", False)
    filled.setdefault("expected_symbol_digits", None)
    filled.setdefault("expected_symbol_point", None)
    # Validate, do not merely fill: an exact key set carrying
    # an invalid value is not the legacy shape.  The filled
    # continuity policy must normalize to itself exactly --
    # no defaulting, clamping, or coercion launders it.
    continuity = {k: v for k, v in filled.items()
                  if k not in extra}
    try:
        normalized = normalize_continuity_policy(continuity)
    except (ValueError, OverflowError, RecursionError,
            MemoryError):
        return None
    if normalized != continuity:
        return None
    return filled


def _claim_findings(label, obj, schema, hash_field):
    """Forgery-shaped claims in a plan/audit receipt itself."""
    inconsistent = []
    scan: list[str] = []
    _scan_index(obj, label, 0, [0], scan)
    inconsistent += [f.replace("index", label, 1) for f in scan]
    if obj.get("schema") != schema:
        inconsistent.append(f"{label}_schema_mismatch")
    if obj.get("deleted") is not False:
        inconsistent.append(f"{label}_deleted_claimed")
    execution = obj.get("execution")
    if not isinstance(execution, dict) \
            or execution.get("deleted") is not False \
            or execution.get("executed") is not False:
        inconsistent.append(f"{label}_execution_claimed")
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


def _transitions(records, field):
    """Sequences where a non-None field value changes."""
    changes = []
    previous = None
    previous_sequence = None
    for record in records:
        value = record.get(field)
        if value is None:
            continue
        if previous is not None and value != previous:
            changes.append({
                "from_sequence": previous_sequence,
                "to_sequence": record["sequence"]})
        previous = value
        previous_sequence = record["sequence"]
    return changes


def _parallel_paths(paths, bundles):
    """Labels only when they parallel ``bundles`` exactly.

    A non-parallel label list is passed to ``audit_archive``
    (which blocks it by name) but never zipped onto records
    here, where a shifted label would bind the wrong bundle.
    """
    if isinstance(paths, (list, tuple)) \
            and isinstance(bundles, (list, tuple)) \
            and len(paths) == len(bundles):
        return list(paths)
    return None


def monitor_continuity(bundles, *, index=None,
                       retention_plan=None,
                       retention_audit=None,
                       before_bundles=None, before_index=None,
                       audit_index=None, now=None, policy=None,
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
    """Monitor capture continuity over archive + retention chain.

    Read-only, send-free.  ``index`` is the current archive
    index; ``audit_index`` is the index as it stood when the
    retention audit ran (omit it only when no capture has been
    added since that audit, so the current index is the audit
    index).  ``before_bundles``/``before_index`` are the exact
    archive the retention plan was made against; without them a
    supplied plan/audit cannot be recomputed and the monitor
    blocks by name rather than trusting the receipt.
    ``bundle_paths`` / ``before_bundle_paths`` are the
    archive-relative (or ``external:<basename>``) labels the
    #17 index binds per entry; without them an index built
    with labels mismatches by name, never silently passes.
    Garbage
    bundles/receipts never crash the monitor: they monitor
    blocked/inconsistent with the reason named.  An invalid
    policy raises ``ValueError``.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    policy = normalize_continuity_policy(policy)
    inconsistent: list[str] = []
    blocked: list[str] = []
    warnings: list[str] = []
    owed: list[str] = []
    alerts: list[dict] = []

    def alert(severity, code, sequences=(), seconds=None):
        alerts.append({"severity": severity, "code": code,
                       "sequences": list(sequences),
                       "seconds": seconds})

    if not isinstance(bundles, (list, tuple)):
        blocked.append("archive_not_list")
        bundles = []
    bundles = list(bundles)
    if len(bundles) > MAX_ARCHIVE_BUNDLES:
        blocked.append(
            f"archive_too_large:{len(bundles)}>{MAX_ARCHIVE_BUNDLES}")
        bundles = bundles[:MAX_ARCHIVE_BUNDLES]
    if not bundles:
        blocked.append("archive_empty")
        owed.append("host_capture_owed")
    if before_bundles is not None:
        if not isinstance(before_bundles, (list, tuple)):
            blocked.append("before_archive_not_list")
            before_bundles = []
        before_bundles = list(before_bundles)
        if len(before_bundles) > MAX_ARCHIVE_BUNDLES:
            blocked.append(
                "before_archive_too_large:"
                f"{len(before_bundles)}>{MAX_ARCHIVE_BUNDLES}")
            before_bundles = before_bundles[:MAX_ARCHIVE_BUNDLES]

    # /2 adjacency proofs judge only against the matching
    # presented index, here and in the archive audit below.
    _all_rebind_proofs = rebind_proofs
    rebind_proofs, _gate_blocked, _gate_owed, _gate_notes \
        = gate_rebind_proofs(
            rebind_proofs, index, identity_keys, now=now)
    blocked += _gate_blocked
    owed += _gate_owed
    warnings += _gate_notes
    records = _verify_all(
        bundles, identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs, audit_now=now,
        allow_demo_identity_change=policy[
            "allow_demo_identity_change"],
        bundle_paths=_parallel_paths(bundle_paths, bundles))
    current_hashes = [r["verdict"].get("bundle_hash")
                      for r in records]
    current_counter = Counter(
        h for h in current_hashes if isinstance(h, str))

    archive = audit_archive(
        bundles, index=index, now=now, identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs,
        expected_symbol=policy["expected_symbol"],
        expected_symbol_digits=policy[
            "expected_symbol_digits"],
        expected_symbol_point=policy[
            "expected_symbol_point"],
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
    for finding in archive["inconsistent_findings"]:
        inconsistent.append(f"archive:{finding}")
    for finding in archive["blocked_findings"]:
        if finding.startswith(_ARCHIVE_SUPERSEDED_PREFIXES):
            continue
        blocked.append(f"archive:{finding}")
    for item in archive["owed"]:
        if item != "archive_index_owed" \
                or not policy["require_index"]:
            owed.append(item)
    if (archive.get("index_anchor") or {}).get(
            "declared_match"):
        # Adjacency gate owed the anchor; the archive
        # audit just judged it exact/prefix -- discharged,
        # not re-owed by the gate that ran before it.
        owed = [item for item in owed
                if item != "external_index_anchor_owed"]
    if index is None and policy["require_index"]:
        owed.append("archive_index_owed")
        alert("critical", "archive_index_missing")

    # --- Retention chain coherence against the present. ---
    plan = retention_plan if isinstance(retention_plan, dict) \
        else None
    if retention_plan is not None and plan is None:
        inconsistent.append("retention_plan_not_object")
    audit = retention_audit if isinstance(retention_audit, dict) \
        else None
    if retention_audit is not None and audit is None:
        inconsistent.append("retention_audit_not_object")
    if policy["require_retention_chain"]:
        for label, present in (
                ("retention_plan", plan is not None),
                ("retention_audit", audit is not None),
                ("before_archive", before_bundles is not None)):
            if not present:
                blocked.append(
                    f"retention_chain_required_missing:{label}")
                owed.append(f"{label}_owed")
    planned_at = audited_at = None
    if plan is not None:
        inconsistent += _claim_findings(
            "retention_plan", plan, PLAN_SCHEMA, "plan_hash")
        planned_at = _parse_time(plan.get("planned_at"))
        if planned_at is None:
            inconsistent.append("retention_plan_planned_at_invalid")
        elif (planned_at - now).total_seconds() > 60:
            inconsistent.append("retention_plan_in_future")
    remaining = None
    if audit is not None:
        inconsistent += _claim_findings(
            "retention_audit", audit, AUDIT_SCHEMA, "audit_hash")
        audited_at = _parse_time(audit.get("audited_at"))
        if audited_at is None:
            inconsistent.append("retention_audit_audited_at_invalid")
        elif (audited_at - now).total_seconds() > 60:
            inconsistent.append("retention_audit_in_future")
        phase = audit.get("phase")
        if audit.get("status") == "complete" and phase not in (
                "executed_exact", "no_candidates"):
            inconsistent.append(
                "retention_audit_status_phase_incoherent:"
                f"{phase}")
        if audit.get("ok") is not (audit.get("status") == "complete"):
            inconsistent.append("retention_audit_ok_incoherent")
        raw_remaining = audit.get("remaining_bundle_hashes")
        if isinstance(raw_remaining, list) and all(
                isinstance(h, str) and _HEX64.match(h)
                for h in raw_remaining):
            remaining = Counter(raw_remaining)
        else:
            inconsistent.append(
                "retention_audit_remaining_hashes_invalid")
        if plan is not None:
            if audit.get("plan_hash") != plan.get("plan_hash"):
                inconsistent.append(
                    "retention_audit_plan_hash_mismatch")
            if planned_at is not None and audited_at is not None \
                    and audited_at < planned_at:
                inconsistent.append(
                    "retention_audit_predates_plan")
    # --- Per-role anchors: before/audit indexes judged
    # in their own slots, exact scope, role-bound /2.
    # The current anchor's declared match discharges only
    # the current owed; before/audit owed are per-role.
    _role_anchor_inputs = {
        "current": index_anchor,
        "before": before_index_anchor,
        "audit": audit_index_anchor,
        "retention": retention_index_anchor}
    _seen_anchor_hashes = {}
    for _role, _anchor in _role_anchor_inputs.items():
        if isinstance(_anchor, dict) and isinstance(
                _anchor.get("anchor_hash"), str):
            if _anchor["anchor_hash"] in _seen_anchor_hashes:
                blocked.append(
                    "index_anchor_aliased_across_roles:"
                    + _seen_anchor_hashes[
                        _anchor["anchor_hash"]]
                    + "+" + _role)
            else:
                _seen_anchor_hashes[
                    _anchor["anchor_hash"]] = _role
    # Proof aliasing: the same proof (one anchor_hash)
    # presented for two roles blocks like anchor
    # aliasing; the judge mismatch alone would leave
    # one role proven on a transplanted presentation.
    _role_proof_inputs = {
        "current": index_external_proof,
        "before": before_index_external_proof,
        "audit": audit_index_external_proof,
        "retention": retention_index_external_proof}
    _seen_proof_hashes = {}
    for _role, _proof in _role_proof_inputs.items():
        if isinstance(_proof, dict) and isinstance(
                _proof.get("anchor_hash"), str):
            if _proof["anchor_hash"] in _seen_proof_hashes:
                blocked.append(
                    "index_anchor_proof_aliased_across_roles:"
                    + _seen_proof_hashes[
                        _proof["anchor_hash"]]
                    + "+" + _role)
            else:
                _seen_proof_hashes[
                    _proof["anchor_hash"]] = _role
    # Hash-only aliasing: the same bare index hash
    # presented for two roles discharges neither.
    _hash_only_inputs = {
        "before": expected_before_index_hash
        if before_index_anchor is None else None,
        "audit": expected_audit_index_hash
        if audit_index_anchor is None else None,
        "retention": expected_retention_index_hash
        if retention_index_anchor is None else None}
    _seen_hash_only = {}
    for _role, _hash_only in _hash_only_inputs.items():
        if isinstance(_hash_only, str):
            if _hash_only in _seen_hash_only:
                blocked.append(
                    "index_anchor_aliased_across_roles:"
                    + _seen_hash_only[_hash_only]
                    + "+" + _role)
            else:
                _seen_hash_only[_hash_only] = _role
    # Retention binding context, derived from the
    # presented plan/audit documents (claim-checked
    # above), never from the anchors themselves. Audit
    # anchor binds plan_hash; retention anchor binds
    # plan_hash + audit_hash + the discontinuity
    # descriptor recomputed from the before/rebuilt
    # indexes and the audit sets. Without the before
    # index the descriptor cannot be recomputed and a
    # presented retention anchor blocks by name rather
    # than declaring on its own descriptor.
    _expected_plan_hash = None
    if plan is not None and isinstance(
            plan.get("plan_hash"), str) \
            and _HEX64.match(plan["plan_hash"]):
        _expected_plan_hash = plan["plan_hash"]
    elif audit is not None and isinstance(
            audit.get("plan_hash"), str) \
            and _HEX64.match(audit["plan_hash"]):
        _expected_plan_hash = audit["plan_hash"]
    _expected_audit_hash = None
    if audit is not None and isinstance(
            audit.get("audit_hash"), str) \
            and _HEX64.match(audit["audit_hash"]):
        _expected_audit_hash = audit["audit_hash"]
    _retention_index = audit_index \
        if audit_index is not None else index
    _expected_discontinuity = None
    _discontinuity_owed = False
    if audit is not None and retention_index_anchor \
            is not None:
        if before_index is None \
                or _retention_index is None:
            _discontinuity_owed = True
        else:
            try:
                _expected_discontinuity = \
                    retention_discontinuity_descriptor(
                        before_index, _retention_index,
                        audit)
            except ValueError:
                _discontinuity_owed = True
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
    audit_anchor_verdict, _a_blocked, _a_owed = \
        judge_role_anchor(
            audit_index if audit_index is not None else index,
            role="audit",
            expected_index_hash=expected_audit_index_hash,
            index_anchor=audit_index_anchor,
            prev_index_anchor=prev_audit_index_anchor,
            expected_retention_plan_hash=
            _expected_plan_hash,
            external_proof=audit_index_external_proof,
            external_trust=external_trust
            if audit_index_external_proof is not None
            else None,
            now=now)
    # Temporal binding: a before anchor minted after the
    # plan, or an audit anchor minted after the audit,
    # proves nothing about the state at that moment.
    # Floors: an audit anchor binding the plan cannot
    # predate it; a retention anchor binding the audit
    # cannot predate it (knowledge-impossible bindings).
    # anchored_at is self-declared; where an external
    # proof verified, proven_at is the only trusted
    # clock and the deadline is judged on it: a before
    # anchor proven only after the plan, or an audit
    # anchor proven only after the audit, is late
    # anchoring and blocks by name even when the
    # declared anchored_at looks timely. A bound anchor
    # proven before the document it binds existed is
    # knowledge-impossible and blocks likewise. Every
    # demotion also clears anchored: a blocked verdict
    # never carries proven keeping.
    def _demote(_verdict):
        _verdict["declared_match"] = False
        _verdict["scope"] = "none"
        _verdict["anchored"] = False
        if str(_verdict.get("externality", "")).startswith(
                "proven_"):
            _verdict["externality"] = "declared_not_proven"
        owed.append("external_anchor_provenance_owed")

    def _proven_at(_verdict):
        if _verdict.get("anchored") is not True:
            return None
        return _parse_time(_verdict.get("proven_at"))

    if external_trust is not None and all(
            proof is None for proof in (
                index_external_proof,
                before_index_external_proof,
                audit_index_external_proof,
                retention_index_external_proof)):
        blocked.append("external_proof_trust_without_proof")
    for _verdict, _bound, _name in (
            (before_anchor_verdict, planned_at,
             "before_index_anchor_postdates_plan"),
            (audit_anchor_verdict, audited_at,
             "audit_index_anchor_postdates_audit")):
        _anchored_at = _parse_time(_verdict.get("anchored_at"))
        if _verdict["declared_match"] and _bound is not None \
                and _anchored_at is not None \
                and _anchored_at > _bound:
            blocked.append(_name)
            _demote(_verdict)
    for _verdict, _bound, _name in (
            (before_anchor_verdict, planned_at,
             "before_index_anchor_proven_after_plan"),
            (audit_anchor_verdict, audited_at,
             "audit_index_anchor_proven_after_audit")):
        _proven = _proven_at(_verdict)
        if _verdict["declared_match"] and _bound is not None \
                and _proven is not None and _proven > _bound:
            blocked.append(_name)
            _demote(_verdict)
    _audit_anchored_at = _parse_time(
        audit_anchor_verdict.get("anchored_at"))
    if audit_anchor_verdict["declared_match"] \
            and planned_at is not None \
            and _audit_anchored_at is not None \
            and _audit_anchored_at < planned_at:
        blocked.append("audit_index_anchor_predates_plan")
        _demote(audit_anchor_verdict)
    _audit_proven = _proven_at(audit_anchor_verdict)
    if audit_anchor_verdict["declared_match"] \
            and audit_anchor_verdict.get(
                "binding_status") == "declared_bound" \
            and planned_at is not None \
            and _audit_proven is not None \
            and _audit_proven < planned_at:
        blocked.append(
            "audit_index_anchor_proven_before_plan")
        _demote(audit_anchor_verdict)
    retention_anchor_verdict, _r_blocked, _r_owed = \
        judge_role_anchor(
            _retention_index,
            role="retention",
            expected_index_hash=
            expected_retention_index_hash,
            index_anchor=retention_index_anchor,
            prev_index_anchor=prev_retention_index_anchor,
            expected_retention_plan_hash=
            _expected_plan_hash,
            expected_retention_audit_hash=
            _expected_audit_hash,
            expected_discontinuity=
            _expected_discontinuity,
            discontinuity_recompute_owed=
            _discontinuity_owed,
            external_proof=retention_index_external_proof,
            external_trust=external_trust
            if retention_index_external_proof is not None
            else None,
            now=now)
    _retention_anchored_at = _parse_time(
        retention_anchor_verdict.get("anchored_at"))
    if retention_anchor_verdict["declared_match"] \
            and audited_at is not None \
            and _retention_anchored_at is not None \
            and _retention_anchored_at < audited_at:
        blocked.append(
            "retention_index_anchor_predates_audit")
        _demote(retention_anchor_verdict)
    _retention_proven = _proven_at(retention_anchor_verdict)
    if retention_anchor_verdict["declared_match"] \
            and retention_anchor_verdict.get(
                "binding_status") == "declared_bound" \
            and audited_at is not None \
            and _retention_proven is not None \
            and _retention_proven < audited_at:
        blocked.append(
            "retention_index_anchor_proven_before_audit")
        _demote(retention_anchor_verdict)
    # Descriptor/phase coherence: a prune discontinuity
    # bound to a no-candidates audit (or a none/relabel
    # bound to an executed prune) is incoherent even
    # when every hash agrees.
    if retention_anchor_verdict["declared_match"] \
            and _expected_discontinuity is not None \
            and audit is not None:
        _kind = _expected_discontinuity["kind"]
        _phase = audit.get("phase")
        if (_kind == "prune_rebuild") != (
                _phase in ("executed_exact",
                           "partially_executed",
                           "pruned_beyond_plan")):
            blocked.append(
                "index_anchor_discontinuity_phase_"
                "incoherent")
            _demote(retention_anchor_verdict)
    # Chain gap: a prev retention anchor whose index is
    # neither the descriptor's before index nor an
    # append-only prefix of it leaves an intermediate
    # rebuild explained by neither link.
    if retention_anchor_verdict["declared_match"] \
            and isinstance(prev_retention_index_anchor, dict) \
            and _expected_discontinuity is not None \
            and before_index is not None \
            and prev_retention_index_anchor.get("index_hash") \
            != _expected_discontinuity["before_index_hash"]:
        _prev_count = prev_retention_index_anchor.get(
            "entry_count")
        _gap = True
        if isinstance(_prev_count, int) \
                and not isinstance(_prev_count, bool) \
                and 1 <= _prev_count:
            try:
                _before_entries = verified_index_entries(
                    before_index, now=now)
            except (ValueError, TypeError):
                _before_entries = []
            if _prev_count <= len(_before_entries) \
                    and _before_entries[_prev_count - 1][
                        "entry_hash"] \
                    == prev_retention_index_anchor.get(
                        "head_entry_hash"):
                _gap = False
        if _gap:
            blocked.append(
                "index_anchor_retention_chain_gap_"
                "unexplained")
            _demote(retention_anchor_verdict)
    blocked += _b_blocked + _a_blocked
    if any(v is not None for v in (
            expected_retention_index_hash,
            retention_index_anchor,
            prev_retention_index_anchor,
            retention_index_external_proof)):
        blocked += _r_blocked
        owed += _r_owed
    # Per-role owed only where the role index is in play:
    # before index supplied, or audit index supplied /
    # retention audit present (audit-time index is then
    # the current index by the documented fallback).
    if before_index is not None:
        owed += _b_owed
    if audit_index is not None or audit is not None:
        owed += _a_owed
    _index_anchors = None
    if any(v is not None for v in (
            expected_index_hash, index_anchor,
            prev_index_anchor, expected_before_index_hash,
            before_index_anchor, prev_before_index_anchor,
            expected_audit_index_hash, audit_index_anchor,
            prev_audit_index_anchor,
            expected_retention_index_hash,
            retention_index_anchor,
            prev_retention_index_anchor,
            index_external_proof,
            before_index_external_proof,
            audit_index_external_proof,
            retention_index_external_proof,
            external_trust)):
        _index_anchors = {
            "current": archive.get("index_anchor"),
            "before": before_anchor_verdict,
            "audit": audit_anchor_verdict,
            "retention": retention_anchor_verdict}
    added_since_audit: list[str] = []
    if remaining is not None:
        for bundle_hash in sorted((remaining - current_counter)
                                  .elements()):
            inconsistent.append(
                "retention_audit_remaining_missing_from_current:"
                f"{bundle_hash}")
            alert("critical", "remaining_bundle_missing")
        captured_by_hash = {}
        for record in records:
            bundle_hash = record["verdict"].get("bundle_hash")
            if isinstance(bundle_hash, str):
                captured_by_hash.setdefault(
                    bundle_hash, []).append(record["captured"])
        for bundle_hash in sorted((current_counter - remaining)
                                  .elements()):
            added_since_audit.append(bundle_hash)
            times = captured_by_hash.get(bundle_hash) or []
            if audited_at is not None and any(
                    t is not None
                    and (t - audited_at).total_seconds() <= 60
                    for t in times):
                inconsistent.append(
                    "bundle_predates_audit_not_in_remaining:"
                    f"{bundle_hash}")

    # Recompute the chain where the inputs allow it; name the
    # owed input where they do not.  Never trust a receipt that
    # could have been recomputed but was not.
    recompute_status = "not_supplied"
    audit_verified_complete = False
    if audit is not None and plan is not None:
        if before_bundles is None:
            recompute_status = "owed_before_archive"
            blocked.append(
                "retention_audit_recompute_owed_before_archive")
            owed.append("before_archive_owed")
            alert("critical", "retention_chain_recompute_owed")
        elif remaining is None:
            recompute_status = "owed_remaining_hashes"
        else:
            # Audit-time subset of the current archive, selected
            # by the audit's remaining hashes with multiplicity.
            wanted = Counter(remaining)
            audit_time_bundles = []
            audit_time_paths = []
            for record in records:
                bundle_hash = record["verdict"].get("bundle_hash")
                if wanted.get(bundle_hash, 0) > 0:
                    audit_time_bundles.append(record["bundle"])
                    audit_time_paths.append(
                        record.get("bundle_path"))
                    wanted[bundle_hash] -= 1
            effective_audit_index = audit_index
            if effective_audit_index is None \
                    and not added_since_audit:
                effective_audit_index = index
            if effective_audit_index is None:
                recompute_status = "owed_audit_index"
                blocked.append(
                    "retention_audit_recompute_owed_audit_index")
                owed.append("audit_index_owed")
                alert("critical", "retention_chain_recompute_owed")
            else:
                # Recompute split: retention anchor
                # inputs are post-receipt layer only -- a
                # /3 retention anchor binds this audit's
                # hash, so it was minted after the
                # receipt and cannot be an input to
                # recomputing it; unbound legacy/hash-only
                # inputs block by name above. None of
                # them enter the audit recompute. A
                # pre-/3 receipt that embedded a
                # retention verdict therefore mismatches
                # here by name, remint owed, never
                # silently excused.
                verdict = verify_retention_audit(
                    audit, plan, before_bundles, audit_time_bundles,
                    before_index=before_index,
                    current_index=effective_audit_index, now=now,
                    identity_key=identity_key,
                    identity_keys=identity_keys,
                    rebind_proofs=_all_rebind_proofs,
                    before_bundle_paths=before_bundle_paths,
                    current_bundle_paths=audit_time_paths
                    if bundle_paths is not None else None,
                    expected_before_index_hash=
                    expected_before_index_hash,
                    before_index_anchor=before_index_anchor,
                    prev_before_index_anchor=
                    prev_before_index_anchor,
                    # External proofs are judged at this
                    # layer only: the historical audit
                    # receipt was minted proof-free, and
                    # injecting later proof into its
                    # recompute would mismatch by
                    # construction. Deadline consumption
                    # above is where proven_at binds.
                    before_index_external_proof=None,
                    expected_retention_index_hash=None,
                    retention_index_anchor=None,
                    prev_retention_index_anchor=None,
                    retention_index_external_proof=None,
                    external_trust=None)
                recompute_status = f"verified_{verdict['status']}"
                audit_verified_complete = \
                    verdict["status"] == "complete"
                for finding in verdict["inconsistent_findings"]:
                    inconsistent.append(
                        f"retention_audit_verify:{finding}")
                if verdict["status"] == "blocked":
                    for finding in verdict["blocked_findings"]:
                        blocked.append(
                            f"retention_audit_verify:{finding}")
                    alert("critical", "retention_chain_blocked")
    elif plan is not None:
        if before_bundles is None:
            recompute_status = "owed_before_archive"
            blocked.append(
                "retention_plan_recompute_owed_before_archive")
            owed.append("before_archive_owed")
            alert("critical", "retention_chain_recompute_owed")
        else:
            verdict = verify_retention_plan(
                plan, before_bundles, index=before_index, now=now,
                identity_key=identity_key,
                identity_keys=identity_keys,
                rebind_proofs=rebind_proofs,
                bundle_paths=before_bundle_paths,
                expected_before_index_hash=
                expected_before_index_hash,
                before_index_anchor=before_index_anchor,
                prev_before_index_anchor=
                prev_before_index_anchor)
            recompute_status = f"plan_verified_{verdict['status']}"
            for finding in verdict["inconsistent_findings"]:
                inconsistent.append(
                    f"retention_plan_verify:{finding}")
            if verdict["status"] == "blocked":
                for finding in verdict["blocked_findings"]:
                    blocked.append(
                        f"retention_plan_verify:{finding}")
                alert("critical", "retention_chain_blocked")
    elif audit is not None:
        recompute_status = "owed_retention_plan"
        blocked.append("retention_audit_recompute_owed_plan")
        owed.append("retention_plan_owed")
        alert("critical", "retention_chain_recompute_owed")

    # Before-archive capture times, for explained-gap evidence.
    before_records = []
    if before_bundles is not None:
        before_records = _verify_all(
            before_bundles, identity_key=identity_key,
            identity_keys=identity_keys,
            rebind_proofs=gate_rebind_proofs(
                _all_rebind_proofs, before_index,
                identity_keys, now=now)[0],
            audit_now=now,
            allow_demo_identity_change=policy[
                "allow_demo_identity_change"],
            bundle_paths=_parallel_paths(
                before_bundle_paths, before_bundles))
    pruned_hashes = set()
    if audit is not None and isinstance(
            audit.get("observed_pruned_bundle_hashes"), list):
        pruned_hashes = {
            h for h in audit["observed_pruned_bundle_hashes"]
            if isinstance(h, str)}

    # --- Cadence and gaps. ---
    timed = [r for r in records if r["captured"] is not None]
    expected = policy["expected_cadence_seconds"]
    max_gap = policy["max_gap_seconds"]
    late_threshold = expected + expected // 2
    gaps = []
    for earlier, later in zip(timed, timed[1:]):
        seconds = int((later["captured"] - earlier["captured"])
                      .total_seconds())
        interior = sorted(
            r["captured"] for r in before_records
            if r["captured"] is not None
            and earlier["captured"] < r["captured"]
            < later["captured"]
            and r["verdict"].get("bundle_hash") in pruned_hashes)
        explained = False
        max_subgap = None
        if interior:
            points = [earlier["captured"], *interior,
                      later["captured"]]
            max_subgap = max(
                int((b - a).total_seconds())
                for a, b in zip(points, points[1:]))
            explained = bool(
                audit_verified_complete
                and seconds > max_gap
                and max_subgap <= max_gap)
        if seconds > max_gap and explained:
            classification = "explained_by_retention_prune"
        elif seconds > max_gap:
            classification = "exceeded"
        elif seconds > late_threshold:
            classification = "late"
        else:
            classification = "ok"
        missing = max(0, (seconds + expected // 2) // expected - 1)
        gaps.append({
            "from_sequence": earlier["sequence"],
            "to_sequence": later["sequence"],
            "seconds": seconds,
            "classification": classification,
            "estimated_missing_captures": missing,
            "pruned_captures_inside": len(interior),
            "max_subgap_seconds": max_subgap,
            "explained_by_retention_prune": explained})
        pair = (earlier["sequence"], later["sequence"])
        if classification == "exceeded":
            blocked.append(
                f"capture_gap_exceeded:entry_{pair[0]}"
                f"->entry_{pair[1]}:{seconds}s>{max_gap}s")
            owed.append("capture_gap_explanation_owed")
            alert("critical", "capture_gap_exceeded", pair, seconds)
        elif classification == "late":
            warnings.append(
                f"capture_gap_late:entry_{pair[0]}"
                f"->entry_{pair[1]}:{seconds}s")
            alert("warning", "capture_gap_late", pair, seconds)
        elif classification == "explained_by_retention_prune":
            warnings.append(
                f"capture_gap_explained_by_retention_prune:"
                f"entry_{pair[0]}->entry_{pair[1]}:{seconds}s")
            alert("info", "capture_gap_explained_by_prune",
                  pair, seconds)
    gap_seconds = [g["seconds"] for g in gaps]

    # --- Staleness and the digest-only alert plan. ---
    last_captured = timed[-1]["captured"] if timed else None
    first_captured = timed[0]["captured"] if timed else None
    age = int((now - last_captured).total_seconds()) \
        if last_captured is not None else None
    stale_after = policy["stale_after_seconds"]
    if age is None:
        staleness_status = "no_timed_capture"
        blocked.append("no_timed_capture_staleness_unknown")
        alert("critical", "no_timed_capture")
    elif age > stale_after:
        staleness_status = "stale"
        blocked.append(
            f"capture_stale:last_capture_age_{age}s"
            f">{stale_after}s")
        owed.append("fresh_host_capture_owed")
        alert("critical", "capture_stale",
              (timed[-1]["sequence"],), age)
    elif age > expected:
        staleness_status = "late"
        warnings.append(
            f"capture_late:last_capture_age_{age}s>{expected}s")
        alert("warning", "capture_late",
              (timed[-1]["sequence"],), age)
    else:
        staleness_status = "fresh"

    # --- Identity drift, located by sequence. ---
    identity = {}
    _used_rebind_proofs = set()
    for environment in sorted({r["environment"] for r in records
                               if isinstance(r["environment"], str)}):
        scoped = [r for r in records
                  if r["environment"] == environment]
        generations = sorted({r["key_id"] for r in scoped
                              if r.get("key_id")})
        unlabelled = sum(1 for r in scoped
                         if not r.get("key_id"))
        generation_changes = _transitions(scoped, "key_id")
        # HMAC drift only within one generation: rotation
        # rewrites every HMAC and is located as a generation
        # transition, never as account/server drift.
        login_changes = []
        server_changes = []
        for generation in generations or [None]:
            gen = [r for r in scoped
                   if r.get("key_id") == generation]
            login_changes += _transitions(gen, "login_hmac")
            server_changes += _transitions(gen, "server_hmac")
        login_changes.sort(key=lambda c: c["to_sequence"])
        server_changes.sort(key=lambda c: c["to_sequence"])
        # Terminal-version drift, located by sequence:
        # a build change (upgrade, rollback, patched
        # terminal) was invisible longitudinally although
        # every bundle binds its build. Warning, not
        # blocked: upgrades are honest, downgrades named.
        build_changes = _transitions(scoped,
                                     "terminal_build")
        _builds = [r["terminal_build"] for r in scoped
                   if type(r.get("terminal_build")) is int]
        _seq_build_all = {r["sequence"]: r.get(
            "terminal_build") for r in scoped}
        _build_downgrades = sum(
            1 for change in build_changes
            if type(_seq_build_all.get(
                change["from_sequence"])) is int
            and type(_seq_build_all.get(
                change["to_sequence"])) is int
            and _seq_build_all[change["to_sequence"]]
            < _seq_build_all[change["from_sequence"]])
        _build_unknown = sum(
            1 for r in scoped
            if type(r.get("terminal_build")) is not int)
        identity[environment] = {
            "bundles": len(scoped),
            "terminal_builds": sorted(set(_builds)),
            "latest_terminal_build": _builds[-1]
            if _builds else None,
            "latest_known_terminal_build": _builds[-1]
            if _builds else None,
            "latest_bundle_terminal_build":
                scoped[-1].get("terminal_build")
                if scoped and type(scoped[-1].get(
                    "terminal_build")) is int else None,
            "terminal_build_transitions": build_changes,
            "terminal_build_downgrades": _build_downgrades,
            "terminal_build_unknown_bundles": _build_unknown,
            "distinct_login_hmacs": len(
                {r["login_hmac"] for r in scoped if r["login_hmac"]}),
            "distinct_server_hmacs": len(
                {r["server_hmac"] for r in scoped
                 if r["server_hmac"]}),
            "key_ids": generations,
            "distinct_key_ids": len(generations),
            "unlabelled_key_id_bundles": unlabelled,
            "key_id_transitions": generation_changes,
            "login_transitions": login_changes,
            "server_transitions": server_changes}
        _by_seq = {r["sequence"]: r for r in scoped}
        for change in generation_changes:
            _from = _by_seq.get(change["from_sequence"], {})
            _to = _by_seq.get(change["to_sequence"], {})
            if rebind_covers(
                    rebind_proofs, identity_keys,
                    environment=environment,
                    old_key_id=_from.get("key_id"),
                    new_key_id=_to.get("key_id"),
                    old_login_hmac=_from.get("login_hmac"),
                    old_server_hmac=_from.get("server_hmac"),
                    new_login_hmac=_to.get("login_hmac"),
                    new_server_hmac=_to.get("server_hmac"),
                    symbol=_from.get("symbol")
                    if _from.get("symbol")
                    == _to.get("symbol") else None,
                    old_symbol_digits=_from.get(
                        "symbol_digits"),
                    old_symbol_point=_from.get(
                        "symbol_point"),
                    new_symbol_digits=_to.get(
                        "symbol_digits"),
                    new_symbol_point=_to.get(
                        "symbol_point"),
                    old_bundle_hash=(_from.get("verdict") or {})
                    .get("bundle_hash"),
                    new_bundle_hash=(_to.get("verdict") or {})
                    .get("bundle_hash"),
                    old_captured=_from.get("captured"),
                    new_captured=_to.get("captured"),
                    used=_used_rebind_proofs):
                warnings.append(
                    "identity_key_rotation_rebind_attested:"
                    f"{environment}:entry_"
                    f"{change['from_sequence']}->entry_"
                    f"{change['to_sequence']}")
                continue
            blocked.append(
                "identity_key_generation_transition:"
                f"{environment}:entry_{change['from_sequence']}"
                f"->entry_{change['to_sequence']}")
            alert("critical",
                  "identity_key_generation_transition",
                  (change["from_sequence"],
                   change["to_sequence"]))
        if generations and unlabelled:
            blocked.append(
                "identity_key_generation_unknown:"
                f"{environment}")
            alert("critical",
                  "identity_key_generation_unknown")
        for change in login_changes:
            blocked.append(
                "account_identity_drift:"
                f"{environment}:entry_{change['from_sequence']}"
                f"->entry_{change['to_sequence']}")
            alert("critical", "account_identity_drift",
                  (change["from_sequence"], change["to_sequence"]))
        for change in server_changes:
            blocked.append(
                "server_identity_drift:"
                f"{environment}:entry_{change['from_sequence']}"
                f"->entry_{change['to_sequence']}")
            alert("critical", "server_identity_drift",
                  (change["from_sequence"], change["to_sequence"]))
        _seq_build = {r["sequence"]: r.get("terminal_build")
                      for r in scoped}
        for change in build_changes:
            _from_b = _seq_build.get(
                change["from_sequence"])
            _to_b = _seq_build.get(change["to_sequence"])
            _kind = ("terminal_build_downgrade"
                     if type(_from_b) is int
                     and type(_to_b) is int
                     and _to_b < _from_b
                     else "terminal_build_changed")
            warnings.append(
                f"{_kind}:{environment}:"
                f"entry_{change['from_sequence']}"
                f"->entry_{change['to_sequence']}")
            alert("warning", _kind,
                  (change["from_sequence"],
                   change["to_sequence"]))
    # Environment-less records (unverifiable/fixture) are
    # counted, never invisible to build scoring.
    _envless = [r for r in records
                if not isinstance(r["environment"], str)]
    environmentless = {
        "bundles": len(_envless),
        "terminal_build_unknown_bundles": sum(
            1 for r in _envless
            if type(r.get("terminal_build")) is not int),
    }
    symbol_changes = _transitions(records, "symbol")
    symbol_bases = sorted({base for base in
                           (_symbol_base(r["symbol"])
                            for r in records) if base})
    symbol_variants = sorted({r["symbol"] for r in records
                              if isinstance(r["symbol"], str)})
    if len(symbol_bases) > 1:
        blocked.append(
            "symbol_base_drift:" + ",".join(symbol_bases))
        alert("critical", "symbol_base_drift")
    elif len(symbol_variants) > 1:
        if policy["allow_symbol_variant_change"]:
            warnings.append(
                "symbol_variant_changed_allowed:"
                + ",".join(symbol_variants))
            alert("warning", "symbol_variant_changed")
        else:
            blocked.append(
                "symbol_variant_drift:"
                + ",".join(symbol_variants))
            alert("critical", "symbol_variant_drift")

    # --- Demo-to-real chronology continuity. ---
    first_demo = next(
        (r for r in records
         if r["verdict"]["status"] == "complete"
         and r["proof_level"] == "live_terminal"
         and r["environment"] == "demo"), None)
    first_real = next(
        (r for r in records
         if r["proof_level"] == "live_terminal"
         and r["environment"] == "real"), None)
    demo_first_satisfied = True
    if first_real is not None:
        demo_first_satisfied = bool(
            first_demo is not None
            and first_demo["captured"] is not None
            and first_real["captured"] is not None
            and first_demo["captured"] < first_real["captured"]
            and first_real["demo_used_sequence"] is not None)
        if not demo_first_satisfied:
            blocked.append(
                "demo_before_first_real_continuity_broken:"
                f"entry_{first_real['sequence']}")
            owed.append("live_demo_capture_owed")
            alert("critical", "demo_before_first_real_broken",
                  (first_real["sequence"],))
    runs = []
    for record in records:
        environment = record["environment"]
        if runs and runs[-1]["environment"] == environment:
            runs[-1]["to_sequence"] = record["sequence"]
            runs[-1]["bundles"] += 1
        else:
            runs.append({"environment": environment,
                         "from_sequence": record["sequence"],
                         "to_sequence": record["sequence"],
                         "bundles": 1})
    proof_downgrades = []
    seen_live = False
    for record in records:
        if record["proof_level"] == "live_terminal" \
                and record["verdict"]["status"] == "complete":
            seen_live = True
        elif seen_live and record["proof_level"] != "live_terminal":
            proof_downgrades.append(record["sequence"])
    if proof_downgrades:
        warnings.append(
            "proof_level_below_live_after_live:entry_"
            + ",entry_".join(map(str, proof_downgrades)))
        alert("warning", "proof_level_downgrade",
              proof_downgrades)

    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
    warnings = sorted(set(warnings))
    if inconsistent:
        status = "inconsistent"
    elif blocked:
        status = "blocked"
    else:
        status = "complete"
    alerts_sorted = sorted(
        alerts,
        key=lambda a: (-_SEVERITY_RANK[a["severity"]], a["code"],
                       a["sequences"]))
    highest = max((a["severity"] for a in alerts_sorted),
                  key=lambda s: _SEVERITY_RANK[s], default="none")
    audit_chronology = audit.get("chronology") \
        if audit is not None and isinstance(
            audit.get("chronology"), dict) else {}
    audit_index_summary = audit.get("index") \
        if audit is not None and isinstance(
            audit.get("index"), dict) else {}
    receipt = {
        "schema": SCHEMA,
        "status": status,
        "ok": status == "complete",
        "monitored_at": _iso(now),
        "policy": policy,
        "counts": {
            "bundles": len(records),
            "timed_bundles": len(timed),
            "complete_at_capture": archive["complete_at_capture"],
            "blocked_at_capture": archive["blocked_at_capture"],
            "inconsistent_at_capture":
                archive["inconsistent_at_capture"],
            "gaps": len(gaps),
            "gaps_ok": sum(1 for g in gaps
                           if g["classification"] == "ok"),
            "gaps_late": sum(1 for g in gaps
                             if g["classification"] == "late"),
            "gaps_exceeded": sum(
                1 for g in gaps
                if g["classification"] == "exceeded"),
            "gaps_explained_by_retention_prune": sum(
                1 for g in gaps if g["explained_by_retention_prune"]),
            "estimated_missing_captures": sum(
                g["estimated_missing_captures"] for g in gaps
                if g["classification"] in ("late", "exceeded")),
            "added_since_retention_audit": len(added_since_audit),
            "alerts": len(alerts_sorted),
        },
        "timeline": {
            "first_captured_at": _iso(first_captured),
            "last_captured_at": _iso(last_captured),
            "span_seconds": int(
                (last_captured - first_captured).total_seconds())
            if first_captured is not None
            and last_captured is not None else None,
            "environments": archive["environments"],
            "proof_levels": archive["proof_levels"],
            "environment_runs": runs,
        },
        "cadence": {
            "expected_cadence_seconds": expected,
            "max_gap_seconds": max_gap,
            "late_threshold_seconds": late_threshold,
            "min_gap_seconds": min(gap_seconds)
            if gap_seconds else None,
            "max_gap_observed_seconds": max(gap_seconds)
            if gap_seconds else None,
            "median_gap_seconds": int(statistics.median(gap_seconds))
            if gap_seconds else None,
            "mean_gap_seconds": int(statistics.fmean(gap_seconds))
            if gap_seconds else None,
            "gaps": gaps,
        },
        "staleness": {
            "status": staleness_status,
            "last_capture_age_seconds": age,
            "stale_after_seconds": stale_after,
            "next_expected_capture_at": _iso(_plus_seconds(last_captured, expected)),
            "stale_deadline_at": _iso(_plus_seconds(last_captured, stale_after)),
            "overdue_seconds": max(0, age - expected)
            if age is not None else None,
        },
        "identity": {
            "environments": identity,
            "environmentless": environmentless,
            "symbol_bases": symbol_bases,
            "symbol_variants": symbol_variants,
            "symbol_transitions": symbol_changes,
        },
        "chronology": {
            "demo_first_required": first_real is not None,
            "demo_first_satisfied": demo_first_satisfied,
            "first_complete_live_demo_sequence":
                first_demo["sequence"] if first_demo else None,
            "first_real_live_sequence":
                first_real["sequence"] if first_real else None,
            "demo_to_real_delta_seconds": int(
                (first_real["captured"]
                 - first_demo["captured"]).total_seconds())
            if first_demo is not None and first_real is not None
            and first_demo["captured"] is not None
            and first_real["captured"] is not None else None,
            "demo_bundles_before_first_real": sum(
                1 for r in records
                if first_real is not None
                and r["sequence"] < first_real["sequence"]
                and r["environment"] == "demo"),
            "proof_downgrade_sequences": proof_downgrades,
            "demo_scope": archive["demo_first"].get("scope"),
            "demo_binding": archive["demo_first"].get("binding"),
            "demo_identity_binding_version":
                archive["demo_first"].get(
                    "demo_identity_binding_version")
                if type(archive["demo_first"].get(
                    "demo_identity_binding_version")) is int
                and archive["demo_first"][
                    "demo_identity_binding_version"]
                in (0, 1, 2, 3) else None,
            "demo_age_seconds":
                archive["demo_first"].get("demo_age_seconds"),
            "max_demo_age_seconds":
                archive["demo_first"].get("max_demo_age_seconds"),
        },
        "retention_chain": {
            "plan_present": plan is not None,
            "plan_hash": plan.get("plan_hash")
            if plan is not None and isinstance(
                plan.get("plan_hash"), str) else None,
            "plan_status": plan.get("status")
            if plan is not None and isinstance(
                plan.get("status"), str) else None,
            "planned_at": _iso(planned_at),
            "audit_present": audit is not None,
            "audit_hash": audit.get("audit_hash")
            if audit is not None and isinstance(
                audit.get("audit_hash"), str) else None,
            "audit_status": audit.get("status")
            if audit is not None and isinstance(
                audit.get("status"), str) else None,
            "audit_phase": audit.get("phase")
            if audit is not None and isinstance(
                audit.get("phase"), str) else None,
            "audited_at": _iso(audited_at),
            "before_archive_present": before_bundles is not None,
            "before_index_present": before_index is not None,
            "audit_index_present": audit_index is not None,
            "recompute_status": recompute_status,
            "plan_audit_hash_agree": bool(
                plan is not None and audit is not None
                and audit.get("plan_hash") == plan.get("plan_hash"))
            if plan is not None and audit is not None else None,
            "remaining_all_present": bool(
                remaining is not None
                and not (remaining - current_counter))
            if remaining is not None else None,
            "added_since_audit_bundle_hashes":
                sorted(added_since_audit),
            "chronology_preserved_post_prune":
                audit_chronology.get("preserved_post_prune")
                if isinstance(audit_chronology.get(
                    "preserved_post_prune"), bool) else None,
            "index_rebuild_verified":
                audit_index_summary.get("rebuild_verified")
                if isinstance(audit_index_summary.get(
                    "rebuild_verified"), bool) else None,
        },
        "archive": {
            "status": archive["status"],
            "verdict_hash": archive["verdict_hash"],
            "index": archive["index"],
            "index_anchor": archive.get("index_anchor"),
            **({"index_anchors": _index_anchors}
               if _index_anchors is not None else {}),
            "demo_first": archive["demo_first"],
            "findings": archive["findings"],
            "notes": archive.get("notes", []),
            "owed": archive.get("owed", []),
        },
        "alert_plan": {
            "digest_only": True,
            "channel": "local_digest_only",
            "external_send": False,
            "sent": False,
            "highest_severity": highest,
            "alert_count": len(alerts_sorted),
            "alerts": alerts_sorted,
            "next_expected_capture_at": _iso(_plus_seconds(last_captured, expected)),
            "stale_deadline_at": _iso(_plus_seconds(last_captured, stale_after)),
        },
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "warnings": warnings,
        "owed": sorted(set(owed)),
        "deleted": False,
        "execution": {
            "deleted": False,
            "executed": False,
            "sent": False,
            "external_send": False,
            "refusal": "continuity_monitor_never_deletes_or_sends",
        },
        "claim_scope": CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    receipt["continuity_hash"] = _hash(receipt)
    return receipt


def verify_continuity(receipt, bundles, *, index=None,
                      retention_plan=None, retention_audit=None,
                      before_bundles=None, before_index=None,
                      audit_index=None, now=None, policy=None,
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
    """Recompute a continuity receipt; compare exact, never upgrade.

    Recomputation happens at the receipt's own ``monitored_at``
    (a caller ``now`` only bounds future-dating).  ``policy``
    defaults to the receipt's declared policy, so a supplied
    policy that differs surfaces as a mismatch.  A matching
    blocked or inconsistent receipt verifies as exactly that --
    authentic, not complete.  Any divergence is inconsistent by
    name, including a re-hashed promotion to complete, a forged
    explained-gap claim, an alert-sent claim, and deleted/live/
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
    if receipt.get("deleted") is not False:
        inconsistent.append("receipt_deleted_claimed")
    execution = receipt.get("execution")
    if not isinstance(execution, dict) \
            or execution.get("deleted") is not False \
            or execution.get("executed") is not False:
        inconsistent.append("receipt_execution_claimed")
    elif execution.get("sent") is not False \
            or execution.get("external_send") is not False:
        inconsistent.append("receipt_alert_send_claimed")
    alert_plan = receipt.get("alert_plan") \
        if isinstance(receipt.get("alert_plan"), dict) else {}
    if alert_plan.get("digest_only") is not True \
            or alert_plan.get("external_send") is not False \
            or alert_plan.get("sent") is not False:
        inconsistent.append("receipt_alert_plan_send_claimed")
    if receipt.get("live_allowed") is not False:
        inconsistent.append("receipt_live_allowed_claimed")
    if receipt.get("promotion_authorized") is not False:
        inconsistent.append("receipt_promotion_claimed")
    if receipt.get("claim_scope") != CLAIM_SCOPE:
        inconsistent.append("receipt_claim_scope_mismatch")
    if receipt.get("capture_authenticity_proven") is not False:
        inconsistent.append(
            "receipt_capture_authenticity_claimed")
    body = {k: v for k, v in receipt.items()
            if k != "continuity_hash"}
    try:
        claimed_hash_ok = isinstance(
            receipt.get("continuity_hash"), str) \
            and bool(_HEX64.match(receipt["continuity_hash"])) \
            and receipt["continuity_hash"] == _hash(body)
    except (RecursionError, ValueError, MemoryError):
        claimed_hash_ok = False
    if not claimed_hash_ok:
        inconsistent.append("continuity_hash_mismatch")

    monitored_at = _parse_time(receipt.get("monitored_at"))
    recomputed = None
    if monitored_at is None:
        inconsistent.append("receipt_monitored_at_invalid")
    else:
        if now is not None:
            if now.tzinfo is None:
                raise ValueError("now must be timezone-aware")
            if (monitored_at - now).total_seconds() > 60:
                inconsistent.append("receipt_monitored_in_future")
        try:
            recomputed = monitor_continuity(
                bundles, index=index,
                retention_plan=retention_plan,
                retention_audit=retention_audit,
                before_bundles=before_bundles,
                before_index=before_index,
                audit_index=audit_index, now=monitored_at,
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
        # Legacy-exact policy (pre-allow-key mint): the policy
        # field alone may differ by the filled False; every
        # other field must still match recompute exactly.
        # Blocked, never complete, never tamper for the
        # missing key alone; a caller declaring allow=true
        # against a legacy receipt mismatches as before
        # (recomputed policy then differs from the fill).
        _legacy_filled = legacy_policy_filled(
            receipt.get("policy"))
        _legacy_policy = _legacy_filled is not None \
            and recomputed["policy"] == _legacy_filled
        if _legacy_policy:
            blocked.append(LEGACY_POLICY_FINDING)
        _legacy_identity = _stored_identity_is_legacy(receipt)
        _expected = legacy_identity_expected(recomputed) \
            if _legacy_identity else None
        if _expected is None:
            _legacy_identity = False
            _expected = recomputed
        _pre_inconsistent = bool(inconsistent)
        _mismatches = []
        for key in sorted(_RECEIPT_KEYS - {"continuity_hash"}):
            if key == "policy" and _legacy_policy:
                continue
            if receipt.get(key) != _expected[key]:
                _mismatches.append(f"receipt_{key}_mismatch")
        inconsistent += _mismatches
        _legacy_identity_exact = _legacy_identity \
            and not _mismatches and not _pre_inconsistent
        if _legacy_identity_exact:
            blocked.append(LEGACY_IDENTITY_FINDING)
        if receipt.get("status") == "complete" \
                and recomputed["status"] != "complete" \
                and not _legacy_identity_exact:
            inconsistent.append(
                "continuity_status_promoted_to_complete_over_"
                f"{recomputed['status']}")
        claimed_gaps = (receipt.get("cadence") or {}).get("gaps") \
            if isinstance(receipt.get("cadence"), dict) else None
        if isinstance(claimed_gaps, list) and any(
                isinstance(g, dict)
                and g.get("explained_by_retention_prune") is True
                for g in claimed_gaps) and not any(
                g["explained_by_retention_prune"]
                for g in recomputed["cadence"]["gaps"]):
            inconsistent.append("explained_gap_claim_forged")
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
        "continuity_hash": receipt.get("continuity_hash")
        if isinstance(receipt.get("continuity_hash"), str) else None,
        "recomputed_continuity_hash":
            recomputed["continuity_hash"] if recomputed else None,
        "receipt_status": recomputed["status"]
        if recomputed else None,
        "highest_severity": recomputed["alert_plan"]
        ["highest_severity"] if recomputed else None,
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
