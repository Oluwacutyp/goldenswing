"""Terminal snapshot bundle archive: index + audit.

PR #16 verifies one kept bundle and states the runbook.  A host
that follows it accumulates an archive: a demo bundle, later real
bundles, rehearsals in between.  Nothing checked that archive as
a whole -- that the demo really preceded the first real capture,
that the account identity did not silently change inside one
environment, that no bundle was duplicated, dropped, or swapped
after indexing, or that expired bundles are archived evidence
rather than failed evidence.  This module is that layer:

- ``build_archive_index()`` records every bundle in capture
  order (hashes and verdict-at-capture only, never raw snapshot,
  login, or server) as a hash-chained index: each entry binds
  the previous entry hash, so deleting, inserting, reordering,
  or editing an entry breaks the chain by name.
- ``audit_archive()`` re-verifies every bundle *at its own
  capture time* (an archived bundle is expected to be expired
  by audit time; expiry is counted and named, not treated as
  tampering), then checks the archive-level facts a single
  bundle cannot see: demo-before-first-real chronology (strictly
  earlier, re-verified at its capture), duplicate bundles and
  hash collisions, per-environment login/server HMAC continuity grouped by
  identity-key generation (``key_id`` on every index entry;
  rotation blocks by name, never as identity change),
  symbol continuity, capture gaps and retention bounds when the
  caller declares them, and -- when an index is supplied --
  exact index/bundle agreement (missing, unindexed, edited, or
  backdated index entries are inconsistent by name).

Verdicts keep the lane's three values: ``complete`` (every
bundle verified at capture and every archive gate held),
``blocked`` (honestly blocked/gated: no demo before real,
identity or symbol changed, gap/retention bound exceeded,
required index or live demo missing), and ``inconsistent``
(tampered bundle, broken index chain, index/bundle disagreement,
future-dated capture, any live/promotion claim).  The audit is
read-only: it never deletes, rotates, or rewrites a bundle or
index; retention findings are the owner's decision to act on.

Honesty bound, inherited and unchanged: hashes are unkeyed and
``source`` is self-declared, so a hand-forged archive of
live-shaped bundles can audit *consistent* without ever touching
a terminal -- tested explicitly.  This proves internal
consistency, chronology, continuity, and index agreement, never
capture authenticity.  Live proof remains the host run itself,
demo first, bundles kept.  ``live_allowed`` /
``promotion_authorized`` / ``sent`` / ``external_send`` /
``deleted`` are always False.

No-anchor bound: an index ``created_at`` is self-declared.
Without an external anchor (the head/index hash recorded
elsewhere, signed or timestamped by something the archive
writer cannot rewrite) a re-hashed index can backdate
``created_at`` to any instant at/after its last capture and
still agree with the bundles; the audit names that bound and
owes the anchor instead of claiming the date is proven.
Demo proof likewise expires: a demo only satisfies a real
capture within ``max_demo_age_seconds`` and bound to it by
symbol and, unless the caller explicitly declares the demo/real
identity change, server and login HMAC; absent binding fields
are named findings, never silently unbound proof.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone

from goldenswing.execution.terminal_evidence import (
    DEMO_REBIND_SCHEMA, DEMO_REBIND_SCHEMA_V2, KEY_ID_RE,
    MAX_AGE_SECONDS, REBIND_SCHEMA, REBIND_SCHEMA_V2,
    identity_key_bytes, identity_key_id, proof_adjacency,
    verify_demo_key_rebind_proof, verify_key_rebind_proof)
from goldenswing.execution.terminal_external_proof import (
    verify_external_proof)
from goldenswing.execution.terminal_snapshot_runbook import (
    _bundle_hash_of, _demo_rebind_match, verify_bundle)

SCHEMA = "goldenswing-terminal-snapshot-archive-audit/1"
INDEX_SCHEMA = "goldenswing-terminal-snapshot-archive-index/1"
ANCHOR_SCHEMA = "goldenswing-terminal-index-anchor/1"
ANCHOR_SCHEMA_V2 = "goldenswing-terminal-index-anchor/2"
ANCHOR_SCHEMA_V3 = "goldenswing-terminal-index-anchor/3"
# Retention plan/audit schema strings, named here so a
# bound hash can be checked against the document kind it
# claims to bind (bare canonical-JSON hashes carry no
# domain tag; a transplanted hash must fail by schema).
# The retention modules own these schemas and import
# this module, so the strings are duplicated, not
# imported, to avoid a cycle.
RETENTION_PLAN_SCHEMA = \
    "goldenswing-terminal-snapshot-retention-plan/1"
RETENTION_AUDIT_SCHEMA = \
    "goldenswing-terminal-retention-audit/1"
# Closed index-role vocabulary. ``current`` is the live
# archive index; ``before`` the pre-prune index a retention
# plan was made against; ``audit`` the index as it stood
# when a retention audit ran; ``retention`` the rebuilt
# post-prune index a retention audit verifies. A /2 anchor
# binds its role so a before/audit/retention anchor can
# never be presented as the current anchor (or vice versa)
# and silently discharge the wrong owed.
ANCHOR_ROLES = {"current", "before", "audit", "retention"}
ANCHOR_SOURCES = {"operator_record", "git",
                  "timestamp_service", "email", "chat",
                  "other_external"}
_ANCHOR_KEYS = {
    "schema", "index_hash", "head_entry_hash",
    "entry_count", "index_created_at", "anchored_at",
    "anchor_source", "honesty_bound", "anchor_hash",
    "live_allowed", "promotion_authorized", "sent",
    "external_send", "deleted"}
_ANCHOR_KEYS_V2 = _ANCHOR_KEYS | {"role", "prev_anchor_hash"}
# /3 binds the retention context the anchor was minted
# for, under a role matrix shaped by temporality: a
# before anchor predates the plan and binds neither
# hash; an audit anchor is minted after the plan and
# before the audit, binding plan_hash only; a retention
# anchor is minted after the audit receipt exists,
# binding plan_hash + audit_hash + the discontinuity
# descriptor recomputed from the before/rebuilt indexes
# and the audit's pruned/added/remaining sets; current
# binds neither. Anything else is circular or a
# downgrade lane, and blocks by name.
_ANCHOR_KEYS_V3 = _ANCHOR_KEYS_V2 | {
    "retention_plan_hash", "retention_audit_hash",
    "retention_discontinuity"}
DISCONTINUITY_KINDS = {"none", "rebuild_relabel",
                       "prune_rebuild"}
_DISCONTINUITY_KEYS = {
    "kind", "before_index_hash", "before_head_entry_hash",
    "before_entry_count", "retention_entry_count",
    "pruned_bundle_hashes_hash",
    "added_bundle_hashes_hash",
    "remaining_ordered_hashes_hash"}
_ANCHOR_HONESTY = (
    "Anchor record binds index_hash/head/entry_count/"
    "index_created_at for recording somewhere the "
    "archive writer cannot rewrite. The record itself "
    "is unkeyed and proves nothing about where it was "
    "kept; externality is operator-asserted when the "
    "record or its index_hash is presented from that "
    "external place. Capture authenticity unproven.")
_ANCHOR_HONESTY_V2 = (
    "Anchor record binds role/index_hash/head/entry_count/"
    "index_created_at/prev_anchor_hash for recording "
    "somewhere the archive writer cannot rewrite. The "
    "record itself is unkeyed and proves nothing about "
    "where it was kept; externality is operator-asserted "
    "when the record or its index_hash is presented from "
    "that external place. prev_anchor_hash chains this "
    "anchor to the previous anchor of the same role; a "
    "fork or omission in that chain is detectable only "
    "against the externally kept sequence. Capture "
    "authenticity unproven.")
_ANCHOR_HONESTY_V3 = (
    "Anchor record binds role/index_hash/head/entry_count/"
    "index_created_at/prev_anchor_hash plus the retention "
    "context its role allows (audit: plan_hash; "
    "retention: plan_hash, audit_hash, and the "
    "discontinuity descriptor recomputed from the "
    "before/rebuilt indexes and the audit sets; current "
    "and before: neither) for recording somewhere the "
    "archive writer cannot rewrite. The record itself is "
    "unkeyed and remintable: a binding match proves the "
    "presented anchor declares that plan/audit, never "
    "that it was kept externally or minted when "
    "anchored_at claims; externality is operator-asserted "
    "by presentation and the kept anchor_hash/chain head "
    "remains owed. Capture authenticity unproven.")
MAX_ARCHIVE_BUNDLES = 1000
MAX_DEMO_AGE_SECONDS = 7 * 86400
MAX_POLICY_SECONDS = 158112000  # 5 leap years; bounds never overflow
MAX_INDEX_NODES = 100_000
MAX_INDEX_STRING = 4096
_ENVIRONMENTS = {"demo", "real", "contest"}
_PROOF_LEVELS = {"live_terminal", "rehearsal", "blocked"}
_SOURCES = {"live_terminal", "fake_terminal", "rehearsal"}
_SYMBOL_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
_SECRET_VALUE = re.compile(
    r"(?i)(?:password|passwd|secret|token|api[_-]?key|credential|"
    r"private[_-]?key)\s*[:=]|\bbearer\s+\S+")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_INDEX_KEYS = {
    "schema", "created_at", "entry_count", "first_captured_at",
    "last_captured_at", "entries", "head_entry_hash",
    "index_hash", "honesty_bound", "live_allowed",
    "promotion_authorized", "sent", "external_send", "deleted"}
_ENTRY_KEYS = {
    "sequence", "captured_at", "environment", "proof_level",
    "source", "symbol", "symbol_digits", "symbol_point",
    "identity_binding_version",
    "demo_identity_binding_version",
    "bundle_path", "login_hmac",
    "server_hmac", "bundle_hash", "manifest_hash",
    "receipt_hash", "snapshot_hash", "has_snapshot",
    "status_at_capture", "key_id", "terminal_build",
    "prev_entry_hash", "entry_hash"}
# Legacy index entries predate key_id / terminal_build /
# symbol spec: unknown generation/version/spec,
# dual-accepted like legacy manifests/receipts; never
# relabelled with a build or quoting spec the entry did
# not record. The spec pair is both-or-neither: a lone
# digits or point field is no producer shape, legacy or
# current, and refuses as keys mismatch.
_SPEC_KEYS = {"symbol_digits", "symbol_point"}
# Binding generations likewise: the pair is
# both-or-neither, present only in the current full set
# (spec/key_id/terminal_build all predate it). Legacy
# entries state no generation either side and
# dual-accept with rebuild owed, never relabelled v3.
_BINDING_KEYS = {"identity_binding_version",
                 "demo_identity_binding_version"}
# Era-pinned entry shapes: spec-present is the current
# full set only (key_id/terminal_build predate spec, so
# spec without them is no producer era); spec-absent is
# the four historical key_id/terminal_build combinations.
# The spec pair is both-or-neither in every era.
_ENTRY_KEY_SETS = tuple(
    _ENTRY_KEYS - drop
    for drop in (
        set(), _BINDING_KEYS,
        _BINDING_KEYS | _SPEC_KEYS,
        _BINDING_KEYS | _SPEC_KEYS | {"key_id"},
        _BINDING_KEYS | _SPEC_KEYS | {"terminal_build"},
        _BINDING_KEYS | _SPEC_KEYS
        | {"key_id", "terminal_build"}))
_FALSE_FLAGS = ("live_allowed", "promotion_authorized", "sent",
                "external_send", "deleted")
_SECRET_KEY_PARTS = ("password", "passwd", "secret", "token",
                     "api_key", "apikey", "credential",
                     "private_key")
_HONESTY = ("Consistency at capture, chronology, continuity "
            "and index agreement only; unkeyed hashes and "
            "self-declared source cannot prove capture "
            "authenticity. Index created_at is self-declared: "
            "without an external anchor a re-hashed index can "
            "backdate it to any time at/after the last capture. "
            "Live proof is the host run, demo first, bundles "
            "kept.")


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _safe_hash(value):
    try:
        return _hash(value)
    except (RecursionError, ValueError, MemoryError, TypeError):
        return None


def _clean(value, allowed):
    return value if isinstance(value, str) and value in allowed \
        else None


def _clean_symbol(value):
    return value if isinstance(value, str) \
        and _SYMBOL_OK.match(value) else None


def _clean_digits(value):
    return value if type(value) is int \
        and 0 <= value <= 8 else None


def _clean_binding_version(value):
    return value if type(value) is int \
        and value in (0, 1, 2, 3) else None


def _clean_point(value):
    if type(value) not in (int, float) \
            or isinstance(value, bool):
        return None
    point = float(value)
    return point if math.isfinite(point) and point > 0 \
        else None


def _spec_coherent(digits, point):
    """Digits/point pair agreement, evidence tolerance.

    Both absent is the legacy/unknown spec (coherent as
    unknown, judged by the caller); one absent is no
    producer shape. Point is the measured value, stored
    as reported and tolerance-checked, never rewritten
    to 10**-digits.
    """
    if digits is None and point is None:
        return True
    if digits is None or point is None:
        return False
    expected = 10.0 ** -digits
    return abs(point - expected) <= 1e-6 * expected


def _record_spec(symbol_obj):
    """Coherent canonical spec, or unknown (None, None).

    Incoherent or half-known manifest spec is unknown,
    never bound verbatim into an index entry: the bundle
    verdict already blocks the incoherence by name, and
    unknown spec blocks continuity by its own name. The
    point canonicalises to exactly 10**-digits (the
    measured value was tolerance-validated in evidence),
    so tolerance neighbours are one spec and one hash.
    """
    digits = _clean_digits(symbol_obj.get("digits"))
    point = _clean_point(symbol_obj.get("point"))
    if not _spec_coherent(digits, point) \
            or digits is None:
        return {"symbol_digits": None,
                "symbol_point": None}
    return {"symbol_digits": digits,
            "symbol_point": 10.0 ** -digits}


def _clean_path(value):
    if not isinstance(value, str) or not value \
            or len(value) > 512 or _SECRET_VALUE.search(value) \
            or any(ord(c) < 32 for c in value):
        return None
    return value


def _redact_finding(finding):
    """Findings name the fault, never echo a secret-shaped value."""
    if not isinstance(finding, str):
        return "finding_not_string_redacted"
    if len(finding) > 160 or _SECRET_VALUE.search(finding):
        head = finding.split(":", 1)[0]
        head = re.sub(r"[^A-Za-z0-9_.-]", "_", head)[:80]
        return f"{head}:redacted"
    return finding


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


def _strict_positive_int(value, name):
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) \
            or value <= 0:
        raise ValueError(f"{name} must be a positive int or None")
    if value > MAX_POLICY_SECONDS:
        raise ValueError(
            f"{name}_exceeds_max_seconds:{MAX_POLICY_SECONDS}")
    return value


def _manifest(bundle):
    if isinstance(bundle, dict) \
            and isinstance(bundle.get("manifest"), dict):
        return bundle["manifest"]
    return {}


def _symbol_base(symbol):
    if not isinstance(symbol, str) or not symbol:
        return None
    return re.split(r"[._-]", symbol, maxsplit=1)[0].upper()


def _demo_binding(demo, record, max_demo_age_seconds,
                    allow_demo_identity_change,
                    demo_rebind_proofs=None, identity_keys=None,
                    active_key_id=None):
    """Reasons ``demo`` cannot prove ``record``; [] means bound.

    Symbol must match.  Server/login HMAC must match too unless
    the caller explicitly declares the (normal) demo/real
    account change, in which case the mismatch is named as a
    note by the caller, never silently accepted.  An absent
    binding field on either side is a named reason, not a pass.
    Rotation day: a demo under the retired generation bound
    to a real bundle under the active generation by an exact
    dual-signed demo rebind proof is bound for demo-first
    chronology (the core verifier names the scope/owed);
    archive current-evidence still blocks on the latest
    demo record until it is re-captured active-generation.
    """
    reasons = []
    # Generation mismatch is rotation, not identity change:
    # allow_demo_identity_change never covers it, and an
    # unlabelled side cannot prove its generation.
    rebind_accepted = False
    if (demo.get("key_id") is None
            or record.get("key_id") is None) and (
            demo.get("login_hmac") != record.get("login_hmac")
            or demo.get("server_hmac")
            != record.get("server_hmac")):
        # Matching HMACs already prove one generation;
        # differing HMACs under an unlabelled side cannot
        # distinguish account change from rotation.
        reasons.append("demo_proof_unbound:key_generation_absent")
    elif demo["key_id"] != record["key_id"]:
        match, _proof = _demo_rebind_match(
            demo_rebind_proofs, identity_keys,
            demo_key_id=demo["key_id"],
            real_key_id=record["key_id"],
            symbol=record.get("symbol")
            if demo.get("symbol") == record.get("symbol")
            else None,
            demo_login_hmac=demo.get("login_hmac"),
            demo_server_hmac=demo.get("server_hmac"),
            real_login_hmac=record.get("login_hmac"),
            real_server_hmac=record.get("server_hmac"),
            demo_bundle_hash=(demo.get("verdict") or {}).get(
                "bundle_hash"),
            real_bundle_hash=record.get("bundle_hash"),
            demo_captured=demo.get("captured"),
            real_captured=record.get("captured"),
            demo_receipt_key_id=demo.get(
                "receipt_key_id"),
            real_receipt_key_id=record.get(
                "receipt_key_id"))
        if match == "accepted" \
                and record["key_id"] == active_key_id \
                and allow_demo_identity_change:
            rebind_accepted = True
        else:
            reasons.append(
                "demo_proof_key_generation_mismatch")
            if match == "ambiguous":
                reasons.append("demo_rebind_proof_ambiguous")
            elif match == "accepted" and not \
                    allow_demo_identity_change:
                reasons.append(
                    "demo_rebind_identity_change_undeclared")
            elif demo_rebind_proofs:
                reasons.append(
                    "demo_rebind_proof_not_covering")
    _age_exact = (record["captured"] - demo["captured"]) \
        .total_seconds()
    age = math.ceil(_age_exact)
    if rebind_accepted and not 0 < _age_exact <= 86400:
        # Rebind path keeps the runbook demo window even
        # when the archive declares a wider demo age.
        reasons.append(
            f"demo_proof_expired:rebind_{age}s>86400s")
    if _age_exact > max_demo_age_seconds:
        reasons.append(
            f"demo_proof_expired:{age}s>{max_demo_age_seconds}s")
    for field, label in (("symbol", "symbol"),
                         ("server_hmac", "server"),
                         ("login_hmac", "login")):
        demo_value = demo.get(field)
        real_value = record.get(field)
        # Symbol binding is exact (#16): XAUUSD.m demo does not
        # prove an XAUUSD real bundle.
        if not demo_value or not real_value:
            reasons.append(f"demo_proof_unbound:{label}_absent")
        elif demo_value != real_value:
            if rebind_accepted and field in (
                    "server_hmac", "login_hmac"):
                pass  # pairing attested, named by core scope
            elif field == "symbol" \
                    or not allow_demo_identity_change:
                reasons.append(f"demo_proof_{label}_mismatch")
    # Symbol-spec binding, mirroring the runbook: name
    # equality alone let a demo on a different quoting
    # spec (same name, digits 3 vs real digits 2) prove
    # the real bundle at archive level. Digits exact,
    # measured point within tolerance, absent spec named
    # unbound; never waived by identity change or rebind
    # attestation (login/server only).
    if demo.get("symbol_digits") is None \
            or record.get("symbol_digits") is None:
        reasons.append(
            "demo_proof_unbound:symbol_digits_absent")
    elif demo["symbol_digits"] != record["symbol_digits"]:
        reasons.append("demo_proof_symbol_digits_mismatch")
    _demo_point = demo.get("symbol_point")
    _real_point = record.get("symbol_point")
    if _demo_point is None or _real_point is None:
        reasons.append(
            "demo_proof_unbound:symbol_point_absent")
    elif abs(_demo_point - _real_point) \
            > 1e-6 * _real_point:
        reasons.append("demo_proof_symbol_point_mismatch")
    # Terminal-version binding, mirroring the runbook:
    # demo build must equal real build, never waived by
    # identity change or rebind attestation.
    if demo.get("terminal_build") is None \
            or record.get("terminal_build") is None:
        reasons.append(
            "demo_proof_unbound:terminal_build_absent")
    elif demo["terminal_build"] != record["terminal_build"]:
        reasons.append("demo_proof_terminal_build_mismatch")
    return reasons


def rebind_covers(rebind_proofs, identity_keys, *,
                  environment, old_key_id, new_key_id,
                  old_login_hmac, old_server_hmac,
                  new_login_hmac, new_server_hmac,
                  symbol=None, old_symbol_digits=None,
                  old_symbol_point=None,
                  new_symbol_digits=None,
                  new_symbol_point=None,
                  old_bundle_hash=None,
                  new_bundle_hash=None, old_captured=None,
                  new_captured=None, used=None):
    """Valid dual-signed proof covering this exact rotation
    transition, else False. The proof's bundle hashes are
    authority, not decoration: they must equal the exact
    transition bundles either side, the symbol must match,
    and ``rebound_at`` must fall between the two captures.
    A proof covers at most one transition per audit --
    pass a shared ``used`` set and a replayed proof (or a
    byte-identical copy) refuses the second transition.
    Missing binding inputs fail closed. Operator
    attestation only; never capture authenticity. This
    same-environment proof never covers demo-first --
    that is the distinct demo rebind schema, judged in
    ``_demo_binding`` / the core verifier."""
    if not isinstance(rebind_proofs, (list, tuple)) \
            or not isinstance(identity_keys, dict) \
            or not isinstance(symbol, str) or not symbol \
            or not isinstance(old_bundle_hash, str) \
            or not _HEX64.match(old_bundle_hash) \
            or not isinstance(new_bundle_hash, str) \
            or not _HEX64.match(new_bundle_hash) \
            or old_bundle_hash == new_bundle_hash \
            or not isinstance(old_captured, datetime) \
            or not isinstance(new_captured, datetime) \
            or old_captured.tzinfo is None \
            or new_captured.tzinfo is None \
            or new_captured < old_captured \
            or _clean_digits(old_symbol_digits) \
            != old_symbol_digits \
            or _clean_digits(new_symbol_digits) \
            != new_symbol_digits \
            or old_symbol_digits is None \
            or new_symbol_digits is None \
            or not _spec_coherent(
                old_symbol_digits,
                _clean_point(old_symbol_point)) \
            or not _spec_coherent(
                new_symbol_digits,
                _clean_point(new_symbol_point)) \
            or old_symbol_digits != new_symbol_digits \
            or abs(float(old_symbol_point)
                   - float(new_symbol_point)) \
            > 1e-6 * float(new_symbol_point):
        # Spec continuity is part of the transition: the
        # proof binds the symbol name only, so unknown or
        # changed quoting spec never covers.
        return False
    for proof in rebind_proofs:
        if not isinstance(proof, dict):
            continue
        # Single-use identity is the signed body itself:
        # copies of one proof share both HMACs.
        proof_id = (proof.get("hmac_old"),
                    proof.get("hmac_new"))
        if used is not None and proof_id in used:
            continue
        rebound = _parse_time(proof.get("rebound_at"))
        if proof.get("environment") == environment \
                and proof.get("symbol") == symbol \
                and proof.get("old_key_id") == old_key_id \
                and proof.get("new_key_id") == new_key_id \
                and proof.get("old_login_hmac") == old_login_hmac \
                and proof.get("old_server_hmac") == old_server_hmac \
                and proof.get("new_login_hmac") == new_login_hmac \
                and proof.get("new_server_hmac") == new_server_hmac \
                and proof.get("old_bundle_hash") \
                == old_bundle_hash \
                and proof.get("new_bundle_hash") \
                == new_bundle_hash \
                and rebound is not None \
                and old_captured <= rebound <= new_captured \
                and verify_key_rebind_proof(proof, identity_keys):
            if used is not None:
                used.add(proof_id)
            return True
    return False


def _verify_all(bundles, *, identity_key, audit_now,
                identity_keys=None, rebind_proofs=None,
                bundle_paths=None,
                max_demo_age_seconds=MAX_DEMO_AGE_SECONDS,
                allow_demo_identity_change=False):
    """Verify each bundle at its capture time, in capture order.

    A real live bundle is verified with the actual latest
    preceding demo bundle that itself verified complete-live at
    its capture, is within the demo-proof age bound, and is
    bound to the real bundle (see ``_demo_binding``) -- never a
    demo hash alone, which the runbook verifier blocks.  The
    archive declares its demo window/identity-change policy to
    the runbook verifier by name (first real: the demo-age
    bound; later reals: continuity, gap declared as the actual
    demo age), and the audit verdict says so.
    """
    paths = list(bundle_paths) if bundle_paths is not None \
        else [None] * len(bundles)
    staged = []
    for position, bundle in enumerate(bundles):
        manifest = _manifest(bundle)
        captured = _parse_time(manifest.get("captured_at"))
        account = manifest.get("account") \
            if isinstance(manifest.get("account"), dict) else {}
        terminal = manifest.get("terminal") \
            if isinstance(manifest.get("terminal"), dict) else {}
        symbol_obj = manifest.get("symbol") \
            if isinstance(manifest.get("symbol"), dict) else {}
        staged.append({
            "position": position, "bundle": bundle,
            "manifest": manifest, "captured": captured,
            "bundle_path": _clean_path(paths[position])
            if position < len(paths) else None,
            "bundle_path_supplied": position < len(paths)
            and paths[position] is not None,
            "symbol": _clean_symbol(symbol_obj.get("name")),
            **_record_spec(symbol_obj),
            "login_hmac": account.get("login_hmac")
            if isinstance(account.get("login_hmac"), str)
            and _HEX64.match(account["login_hmac"]) else None,
            "server_hmac": terminal.get("server_hmac")
            if isinstance(terminal.get("server_hmac"), str)
            and _HEX64.match(terminal["server_hmac"]) else None,
            "terminal_build": terminal.get("build")
            if type(terminal.get("build")) is int
            and 0 < terminal["build"] <= 999_999_999
            else None,
            "key_id": manifest.get("key_id")
            if isinstance(manifest.get("key_id"), str)
            and KEY_ID_RE.match(manifest["key_id"]) else None,
            "receipt_key_id": (
                bundle.get("receipt") or {}).get("key_id")
            if isinstance(bundle, dict)
            and isinstance(bundle.get("receipt"), dict)
            and isinstance(
                bundle["receipt"].get("key_id"), str)
            and KEY_ID_RE.match(
                bundle["receipt"]["key_id"]) else None,
            "bundle_hash": _bundle_hash_of(
                manifest,
                bundle.get("receipt")
                if isinstance(bundle, dict) else None),
        })
    staged.sort(key=lambda r: (
        r["captured"] is None,
        r["captured"] or audit_now,
        str(r["manifest"].get("manifest_hash") or ""),
        r["position"]))
    records = []
    demos = []  # complete live demo records so far, in order
    seen_real_live = False
    # Demo rebind proofs ride the same operator-supplied
    # list as same-environment transition proofs; the
    # schemas are distinct and neither covers the other's
    # transition. Filter for the core verifier's cap.
    _demo_proofs = [
        p for p in (rebind_proofs or [])
        if isinstance(p, dict) and p.get("schema") in (
            DEMO_REBIND_SCHEMA,
            DEMO_REBIND_SCHEMA_V2)] or None
    _active_raw, _ = identity_key_bytes(identity_key) \
        if identity_key is not None else (None, None)
    _active_kid = identity_key_id(_active_raw) \
        if _active_raw is not None else None
    for sequence, record in enumerate(staged):
        manifest = record["manifest"]
        account = manifest.get("account") \
            if isinstance(manifest.get("account"), dict) else {}
        environment = account.get("environment")
        proof = manifest.get("proof_level")
        verify_now = record["captured"] or audit_now
        demo_used = None
        binding_reasons = []
        if proof == "live_terminal" and environment == "real" \
                and record["captured"] is not None:
            candidates = [
                d for d in demos
                if d["captured"] is not None
                and d["captured"] < record["captured"]
                and d["verdict"]["bundle_hash"]
                != manifest.get("manifest_hash")]
            for candidate in reversed(candidates):
                reasons = _demo_binding(
                    candidate, record, max_demo_age_seconds,
                    allow_demo_identity_change,
                    demo_rebind_proofs=_demo_proofs,
                    identity_keys=identity_keys,
                    active_key_id=_active_kid)
                if seen_real_live:
                    # Expiry gates demo -> first real; later
                    # reals are bound by identity/symbol
                    # continuity, not by re-proving the demo.
                    reasons = [r for r in reasons
                               if not r.startswith(
                                   "demo_proof_expired")]
                if not reasons:
                    demo_used = candidate
                    binding_reasons = []
                    break
                if not binding_reasons:
                    binding_reasons = reasons
        try:
            _demo_gap = max_demo_age_seconds
            if demo_used is not None and seen_real_live:
                # Continuity: demo expiry gated the first real;
                # declare the actual gap, named in the verdict.
                _demo_gap = max(
                    _demo_gap, int((record["captured"]
                                    - demo_used["captured"])
                                   .total_seconds()))
            verdict = verify_bundle(
                record["bundle"], now=verify_now,
                identity_key=identity_key,
                identity_keys=identity_keys,
                demo_bundle=demo_used["bundle"]
                if demo_used is not None else None,
                allow_demo_identity_change=
                allow_demo_identity_change,
                demo_rebind_proofs=_demo_proofs
                if demo_used is not None
                and demo_used.get("key_id")
                != record.get("key_id") else None,
                demo_max_gap_seconds=_demo_gap)
        except (TypeError, ValueError, KeyError, AttributeError,
                RecursionError, MemoryError) as exc:
            verdict = {
                "status": "inconsistent", "ok": False,
                "proof_level": _clean(proof, _PROOF_LEVELS),
                "proof_scope": "manifest_receipt_consistency_only",
                "source": None,
                "environment": _clean(environment, _ENVIRONMENTS),
                "symbol": None, "symbol_digits": None,
                "symbol_point": None,
                "terminal_build": None,
                "captured_at": None,
                "manifest_hash": None, "receipt_hash": None,
                "snapshot_hash": None,
                "bundle_hash": _hash({"unverifiable": sequence}),
                "demo_first": {"required": False,
                               "satisfied": False,
                               "scope": "missing"},
                "findings": [f"bundle_unverifiable:"
                             f"{type(exc).__name__}"],
                "inconsistent_findings": [
                    f"bundle_unverifiable:{type(exc).__name__}"],
                "blocked_findings": [], "owed": [],
            }
        for key in ("findings", "inconsistent_findings",
                    "blocked_findings"):
            verdict[key] = [_redact_finding(f)
                            for f in verdict.get(key, [])]
        record.update({
            "sequence": sequence,
            "verdict": verdict,
            "environment": _clean(verdict.get("environment"),
                                  _ENVIRONMENTS),
            "proof_level": _clean(verdict.get("proof_level"),
                                  _PROOF_LEVELS),
            "source": _clean(verdict.get("source"), _SOURCES),
            "has_snapshot": isinstance(record["bundle"], dict)
            and record["bundle"].get("snapshot") is not None,
            "demo_used_sequence": demo_used["sequence"]
            if demo_used is not None else None,
            "demo_bundle_hash": demo_used["verdict"].get(
                "bundle_hash")
            if demo_used is not None else None,
            "demo_captured_at": _iso(demo_used["captured"])
            if demo_used is not None else None,
            "demo_identity_binding_version":
                demo_used["verdict"].get(
                    "identity_binding_version")
                if demo_used is not None
                and type(demo_used["verdict"].get(
                    "identity_binding_version")) is int
                and demo_used["verdict"][
                    "identity_binding_version"]
                in (0, 1, 2, 3) else None,
            "demo_age_seconds": math.ceil(
                (record["captured"] - demo_used["captured"])
                .total_seconds())
            if demo_used is not None
            and record["captured"] is not None else None,
            "demo_binding_reasons": binding_reasons
            if demo_used is None else [],
            "demo_rebind_attested": verdict.get(
                "demo_first", {}).get("scope") ==
            "demo_bundle_reverified_rebind_attested",
            "demo_identity_change_declared": bool(
                demo_used is not None
                and allow_demo_identity_change
                and (demo_used["server_hmac"]
                     != record["server_hmac"]
                     or demo_used["login_hmac"]
                     != record["login_hmac"])),
        })
        records.append(record)
        if record["proof_level"] == "live_terminal" \
                and record["environment"] == "real":
            seen_real_live = True
        if verdict["status"] == "complete" \
                and record["proof_level"] == "live_terminal" \
                and record["environment"] == "demo":
            demos.append(record)
    return records



def _entry(record, prev_entry_hash):
    verdict = record["verdict"]
    entry = {
        "sequence": record["sequence"],
        "captured_at": _iso(record["captured"]),
        "environment": record["environment"],
        "proof_level": record["proof_level"],
        "source": record["source"],
        "symbol": record["symbol"],
        "symbol_digits": record.get("symbol_digits"),
        "symbol_point": record.get("symbol_point"),
        "identity_binding_version":
            _clean_binding_version(
                verdict.get("identity_binding_version")),
        "demo_identity_binding_version":
            _clean_binding_version(
                record.get("demo_identity_binding_version")),
        "bundle_path": record.get("bundle_path"),
        "login_hmac": record.get("login_hmac"),
        "server_hmac": record.get("server_hmac"),
        "bundle_hash": verdict.get("bundle_hash"),
        "manifest_hash": verdict.get("manifest_hash"),
        "receipt_hash": verdict.get("receipt_hash"),
        "snapshot_hash": verdict.get("snapshot_hash"),
        "has_snapshot": record["has_snapshot"],
        "status_at_capture": verdict["status"],
        "key_id": record.get("key_id"),
        "terminal_build": record.get("terminal_build"),
        "prev_entry_hash": prev_entry_hash,
    }
    entry["entry_hash"] = _hash(entry)
    return entry


def build_archive_index(bundles, *, created_at=None,
                        identity_key=None, identity_keys=None,
                        rebind_proofs=None, bundle_paths=None,
                        max_demo_age_seconds=MAX_DEMO_AGE_SECONDS,
                        allow_demo_identity_change=False) -> dict:
    """Hash-chained index of kept bundles, hashes only.

    Refuses to backdate: ``created_at`` before the last capture
    (beyond clock skew) raises, because an index that predates
    what it indexes is forged-shaped, not an archive record.
    Building an index blesses nothing -- entries record each
    bundle's verdict at capture, blocked and inconsistent
    included, so the audit can name them later.
    """
    if not isinstance(bundles, (list, tuple)):
        raise ValueError("bundles must be a list")
    if len(bundles) > MAX_ARCHIVE_BUNDLES:
        raise ValueError(
            f"archive_too_large:{len(bundles)}>{MAX_ARCHIVE_BUNDLES}")
    created_at = created_at or datetime.now(timezone.utc)
    if created_at.tzinfo is None:
        raise ValueError("created_at must be timezone-aware")
    max_demo_age_seconds = _strict_positive_int(
        max_demo_age_seconds, "max_demo_age_seconds") \
        or MAX_DEMO_AGE_SECONDS
    if bundle_paths is not None \
            and len(bundle_paths) != len(bundles):
        raise ValueError("bundle_paths must parallel bundles")
    records = _verify_all(
        list(bundles), identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs,
        audit_now=created_at, bundle_paths=bundle_paths,
        max_demo_age_seconds=max_demo_age_seconds,
        allow_demo_identity_change=allow_demo_identity_change)
    captured_times = [r["captured"] for r in records
                      if r["captured"] is not None]
    if captured_times and (max(captured_times) - created_at) \
            .total_seconds() > 60:
        raise ValueError("index_created_before_last_capture")
    entries = []
    prev = None
    for record in records:
        entry = _entry(record, prev)
        if identity_key is None and (
                entry.get("login_hmac")
                or entry.get("server_hmac")
                or entry.get("key_id")):
            # Keyless index never records complete:
            # HMACs unverified at build time.
            entry["status_at_capture"] = "blocked"
            entry["entry_hash"] = _hash({
                k: v for k, v in entry.items()
                if k != "entry_hash"})
        entries.append(entry)
        prev = entry["entry_hash"]
    index = {
        "schema": INDEX_SCHEMA,
        "created_at": _iso(created_at),
        "entry_count": len(entries),
        "first_captured_at": _iso(min(captured_times))
        if captured_times else None,
        "last_captured_at": _iso(max(captured_times))
        if captured_times else None,
        "entries": entries,
        "head_entry_hash": prev,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
        "sent": False,
        "external_send": False,
        "deleted": False,
    }
    index["index_hash"] = _hash(index)
    return index


def _scan_index(value, path, depth, counter, findings):
    """Scan keys AND string values; findings never echo values.

    Bounded: stops descending/iterating once a cap trips, so a
    hostile index cannot make the scan itself unbounded.
    """
    if len(findings) > 200:
        return
    counter[0] += 1
    if counter[0] > MAX_INDEX_NODES:
        if "index_too_large" not in findings:
            findings.append("index_too_large")
        return
    if depth > 20:
        if "index_too_deep" not in findings:
            findings.append("index_too_deep")
        return
    if isinstance(value, float) and not math.isfinite(value):
        findings.append(f"nonfinite_value:{path}")
    elif isinstance(value, str):
        if len(value) > MAX_INDEX_STRING:
            findings.append(f"index_value_too_large:{path}")
        elif _SECRET_VALUE.search(value):
            findings.append(f"secret_shaped_value:{path}")
    elif isinstance(value, dict):
        for key, item in value.items():
            if counter[0] > MAX_INDEX_NODES:
                break
            if not isinstance(key, str):
                findings.append(f"non_string_key:{path}")
                continue
            secret_key = any(part in key.lower()
                             for part in _SECRET_KEY_PARTS)
            # A secret-shaped or oversized key is named by
            # position only; the key itself is never echoed.
            label = "redacted_key" if secret_key \
                or len(key) > 64 or _SECRET_VALUE.search(key) \
                else key
            if key in ("login", "server"):
                findings.append(f"raw_identity_in_index:{path}.{key}")
            if secret_key:
                findings.append(f"secret_shaped_key:{path}.{label}")
            _scan_index(item, f"{path}.{label}", depth + 1,
                        counter, findings)
    elif isinstance(value, (list, tuple)):
        for position, item in enumerate(value):
            if counter[0] > MAX_INDEX_NODES:
                break
            _scan_index(item, f"{path}[{position}]", depth + 1,
                        counter, findings)



def _audit_index(index, records, audit_now):
    """Return (inconsistent, blocked, summary) for a supplied index."""
    inconsistent: list[str] = []
    blocked: list[str] = []
    summary = {"present": index is not None, "ok": False,
               "entry_count": None, "head_entry_hash": None,
               "index_hash": None,
               "symbol_spec_bound_entries": None,
               "identity_binding_bound_entries": None}
    if index is None:
        return inconsistent, blocked, summary
    if not isinstance(index, dict):
        return ["index_not_object"], blocked, summary
    entries_early = index.get("entries")
    if isinstance(entries_early, list) \
            and len(entries_early) > MAX_ARCHIVE_BUNDLES:
        # Cap before scan/hash/iteration: a >1000-entry index is
        # refused by name, never fully walked.
        summary["entry_count"] = len(entries_early)
        return ["index_too_many_entries"], blocked, summary
    scan: list[str] = []
    _scan_index(index, "index", 0, [0], scan)
    inconsistent += scan
    if set(index) != _INDEX_KEYS:
        inconsistent.append("index_keys_mismatch")
    if index.get("schema") != INDEX_SCHEMA:
        inconsistent.append("index_schema_mismatch")
    if index.get("honesty_bound") != _HONESTY:
        inconsistent.append("index_honesty_bound_mismatch")
    for flag in _FALSE_FLAGS:
        if index.get(flag) is not False:
            legacy = {"promotion_authorized": "promotion"}.get(
                flag, flag)
            inconsistent.append(f"index_{legacy}_claimed")
    body = {k: v for k, v in index.items() if k != "index_hash"}
    if any(f.startswith(("index_too_large", "index_too_deep",
                         "index_value_too_large"))
           for f in scan):
        inconsistent.append("index_hash_not_recomputed_oversized")
    elif not isinstance(index.get("index_hash"), str) \
            or not _HEX64.match(index["index_hash"]) \
            or index["index_hash"] != _safe_hash(body):
        inconsistent.append("index_hash_mismatch")
    summary["index_hash"] = index.get("index_hash") \
        if isinstance(index.get("index_hash"), str) else None
    created = _parse_time(index.get("created_at"))
    if created is None:
        inconsistent.append("index_created_at_invalid")
    elif (created - audit_now).total_seconds() > 60:
        inconsistent.append("index_created_in_future")
    entries = index.get("entries")
    if not isinstance(entries, list):
        inconsistent.append("index_entries_not_list")
        entries = []
    summary["entry_count"] = len(entries)
    if index.get("entry_count") != len(entries):
        inconsistent.append("index_entry_count_mismatch")
    summary["head_entry_hash"] = index.get("head_entry_hash") \
        if isinstance(index.get("head_entry_hash"), str) else None

    prev = None
    seen_bundle_hashes = {}
    entry_times = []
    for position, entry in enumerate(entries):
        label = f"index_entry_{position}"
        if not isinstance(entry, dict):
            inconsistent.append(f"{label}_not_object")
            continue
        if set(entry) not in _ENTRY_KEY_SETS:
            inconsistent.append(f"{label}_keys_mismatch")
        if "symbol_digits" in entry and (
                _clean_digits(entry["symbol_digits"])
                != entry["symbol_digits"]
                or type(entry.get("symbol_point"))
                is not float
                and entry.get("symbol_point") is not None
                or _clean_point(entry.get("symbol_point"))
                != entry.get("symbol_point")
                or not _spec_coherent(
                    entry["symbol_digits"],
                    entry.get("symbol_point"))):
            inconsistent.append(
                f"{label}_symbol_spec_malformed")
        if "identity_binding_version" in entry and (
                _clean_binding_version(
                    entry["identity_binding_version"])
                != entry["identity_binding_version"]
                or _clean_binding_version(
                    entry.get(
                        "demo_identity_binding_version"))
                != entry.get(
                    "demo_identity_binding_version")):
            inconsistent.append(
                f"{label}_identity_binding_malformed")
        if "key_id" in entry and entry["key_id"] is not None \
                and not (isinstance(entry["key_id"], str)
                         and KEY_ID_RE.match(entry["key_id"])):
            inconsistent.append(f"{label}_key_id_malformed")
        if entry.get("sequence") != position:
            inconsistent.append(f"{label}_sequence_mismatch")
        if entry.get("prev_entry_hash") != prev:
            inconsistent.append(f"{label}_chain_break")
        entry_body = {k: v for k, v in entry.items()
                       if k != "entry_hash"}
        if not isinstance(entry.get("entry_hash"), str) \
                or not _HEX64.match(entry["entry_hash"]) \
                or entry["entry_hash"] != _safe_hash(entry_body):
            inconsistent.append(f"{label}_hash_mismatch")
        prev = entry.get("entry_hash") \
            if isinstance(entry.get("entry_hash"), str) else None
        bundle_hash = entry.get("bundle_hash")
        if isinstance(bundle_hash, str):
            if bundle_hash in seen_bundle_hashes:
                inconsistent.append(
                    f"{label}_duplicate_bundle_hash")
            seen_bundle_hashes[bundle_hash] = entry
        captured = _parse_time(entry.get("captured_at"))
        if entry.get("captured_at") is not None and captured is None:
            inconsistent.append(f"{label}_captured_at_invalid")
        if captured is not None:
            entry_times.append(captured)
            if created is not None \
                    and (captured - created).total_seconds() > 60:
                inconsistent.append(
                    "index_created_before_last_capture")
    if index.get("head_entry_hash") != prev:
        inconsistent.append("index_head_entry_hash_mismatch")
    first = _iso(min(entry_times)) if entry_times else None
    last = _iso(max(entry_times)) if entry_times else None
    if index.get("first_captured_at") != first:
        inconsistent.append("index_first_captured_at_mismatch")
    if index.get("last_captured_at") != last:
        inconsistent.append("index_last_captured_at_mismatch")

    # Exact agreement with the bundles actually presented.
    record_by_hash = {}
    for record in records:
        bundle_hash = record["verdict"].get("bundle_hash")
        if isinstance(bundle_hash, str):
            record_by_hash.setdefault(bundle_hash, []).append(record)
    for bundle_hash, entry in seen_bundle_hashes.items():
        matches = record_by_hash.get(bundle_hash)
        if not matches:
            inconsistent.append(
                "index_entry_without_bundle:"
                f"{entry.get('sequence')}")
            continue
        record = matches[0]
        expected = _entry(record, entry.get("prev_entry_hash"))
        for field in ("captured_at", "environment", "proof_level",
                      "source", "symbol", "symbol_digits",
                      "symbol_point",
                      "identity_binding_version",
                      "demo_identity_binding_version",
                      "bundle_path",
                      "login_hmac", "server_hmac", "manifest_hash",
                      "receipt_hash", "snapshot_hash",
                      "has_snapshot", "status_at_capture",
                      "key_id", "terminal_build"):
            if field in ("key_id", "terminal_build",
                         "symbol_digits", "symbol_point",
                         "identity_binding_version",
                         "demo_identity_binding_version") \
                    and field not in entry:
                continue  # legacy: unknown gen/build/spec
            if field == "status_at_capture" \
                    and entry.get(field) == "blocked" \
                    and expected[field] == "complete" \
                    and record.get("demo_rebind_attested"):
                # Index built before the demo rebind proof
                # existed bakes blocked; audit with the
                # proof re-verifies complete. The upgrade
                # is proof-explained, never the reverse.
                continue
            if field == \
                    "demo_identity_binding_version" \
                    and entry.get(field) is None \
                    and expected[field] == 3 \
                    and record.get(
                        "demo_rebind_attested"):
                # Same proof-explained upgrade as status:
                # index built before the demo rebind proof
                # existed used no demo; audit with the
                # proof binds the v3 demo. Never reverse.
                continue
            if entry.get(field) != expected[field]:
                inconsistent.append(
                    f"index_entry_{entry.get('sequence')}"
                    f"_{field}_mismatch")
    for record in records:
        bundle_hash = record["verdict"].get("bundle_hash")
        if bundle_hash not in seen_bundle_hashes:
            inconsistent.append(
                f"unindexed_bundle:{record['sequence']}")
    _spec_bound = sum(
        1 for e in entries
        if isinstance(e, dict) and "symbol_digits" in e)
    summary["symbol_spec_bound_entries"] = _spec_bound
    # Bound means a generation is stated: null identity
    # version is unverified/mismatch (keyless build,
    # wrong-generation key), never bound -- presence
    # alone would let a keyless rebuild verify. Demo
    # version null stays legit (demo/no-demo entries).
    _binding_bound = sum(
        1 for e in entries
        if isinstance(e, dict)
        and _clean_binding_version(
            e.get("identity_binding_version"))
        is not None)
    summary["identity_binding_bound_entries"] = \
        _binding_bound
    owed = []
    if entries and _spec_bound < len(entries):
        # Legacy/mixed index: spec agreement was skipped
        # for the spec-less entries, never silently bound.
        owed.append("index_symbol_spec_unbound_legacy")
    if entries and _binding_bound < len(entries):
        # Legacy/mixed index: binding-generation
        # agreement was skipped for the generation-less
        # entries, never silently bound as v3.
        owed.append(
            "index_identity_binding_unbound_legacy")
    if owed:
        summary["owed"] = owed + [
            "archive_index_rebuild_owed"]
    summary["ok"] = not inconsistent
    return inconsistent, blocked, summary


def verified_index_entries(index, *, now=None):
    """Chain-verified index entries, or named ``ValueError``.

    Internal consistency only: schema/keys/flags, entry
    hash chain, index hash, counts, head, first/last
    captures, no duplicate bundle hashes, no future-dated
    index. The hashes are unkeyed, so a rehashed index
    omitting a bundle still verifies here -- adjacency
    judged against it is only as strong as the external
    anchor (``--expected-index-hash``) the operator kept.
    """
    if not isinstance(index, dict):
        raise ValueError("archive_index_not_object")
    entries = index.get("entries")
    if isinstance(entries, list) \
            and len(entries) > MAX_ARCHIVE_BUNDLES:
        raise ValueError("archive_index_too_many_entries")
    scan: list[str] = []
    _scan_index(index, "index", 0, [0], scan)
    if scan:
        raise ValueError("archive_index_scan_refused")
    if set(index) != _INDEX_KEYS \
            or index.get("schema") != INDEX_SCHEMA \
            or index.get("honesty_bound") != _HONESTY \
            or any(index.get(flag) is not False
                   for flag in _FALSE_FLAGS):
        raise ValueError("archive_index_shape_mismatch")
    body = {k: v for k, v in index.items() if k != "index_hash"}
    if not isinstance(index.get("index_hash"), str) \
            or not _HEX64.match(index["index_hash"]) \
            or index["index_hash"] != _safe_hash(body):
        raise ValueError("archive_index_hash_mismatch")
    created = _parse_time(index.get("created_at"))
    if created is None:
        raise ValueError("archive_index_created_at_invalid")
    audit_now = now or datetime.now(timezone.utc)
    if (created - audit_now).total_seconds() > 60:
        raise ValueError("archive_index_created_in_future")
    if not isinstance(entries, list) \
            or not isinstance(index.get("entry_count"), int) \
            or isinstance(index.get("entry_count"), bool) \
            or index.get("entry_count") != len(entries):
        raise ValueError("archive_index_entry_count_mismatch")
    if index.get("created_at") != _iso(created):
        raise ValueError("archive_index_created_at_noncanonical")
    prev = None
    seen = set()
    seen_paths = set()
    seen_manifest = set()
    seen_receipt = set()
    times = []
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict) \
                or set(entry) not in _ENTRY_KEY_SETS:
            raise ValueError(
                f"archive_index_entry_{position}_keys_mismatch")
        if not isinstance(entry.get("sequence"), int) \
                or isinstance(entry.get("sequence"), bool) \
                or entry.get("sequence") != position \
                or entry.get("prev_entry_hash") != prev:
            raise ValueError(
                f"archive_index_entry_{position}_chain_break")
        entry_body = {k: v for k, v in entry.items()
                      if k != "entry_hash"}
        if not isinstance(entry.get("entry_hash"), str) \
                or not _HEX64.match(entry["entry_hash"]) \
                or entry["entry_hash"] != _safe_hash(entry_body):
            raise ValueError(
                f"archive_index_entry_{position}_hash_mismatch")
        prev = entry["entry_hash"]
        bundle_hash = entry.get("bundle_hash")
        if bundle_hash is not None:
            if not isinstance(bundle_hash, str) \
                    or not _HEX64.match(bundle_hash):
                raise ValueError(
                    f"archive_index_entry_{position}"
                    "_bundle_hash_malformed")
            if bundle_hash in seen:
                raise ValueError(
                    "archive_index_duplicate_bundle_hash")
            seen.add(bundle_hash)
        key_id = entry.get("key_id")
        if key_id is not None and not (
                isinstance(key_id, str)
                and KEY_ID_RE.match(key_id)):
            raise ValueError(
                f"archive_index_entry_{position}"
                "_key_id_malformed")
        # Field shapes: a spoofed entry must at least be
        # well-typed; values are judged by the caller.
        if entry.get("environment") is not None \
                and entry["environment"] not in _ENVIRONMENTS \
                or entry.get("proof_level") is not None \
                and entry["proof_level"] not in _PROOF_LEVELS \
                or entry.get("source") is not None \
                and entry["source"] not in _SOURCES \
                or entry.get("status_at_capture") not in (
                    "complete", "blocked", "inconsistent") \
                or not isinstance(entry.get("has_snapshot"), bool) \
                or entry.get("symbol") is not None \
                and _clean_symbol(entry["symbol"]) is None \
                or "symbol_digits" in entry and (
                    _clean_digits(entry["symbol_digits"])
                    != entry["symbol_digits"]
                    or type(entry.get("symbol_point"))
                    is not float
                    and entry.get("symbol_point")
                    is not None
                    or _clean_point(
                        entry.get("symbol_point"))
                    != entry.get("symbol_point")
                    or not _spec_coherent(
                        entry["symbol_digits"],
                        entry.get("symbol_point"))) \
                or "identity_binding_version" in entry \
                and (_clean_binding_version(
                        entry["identity_binding_version"])
                     != entry["identity_binding_version"]
                     or _clean_binding_version(entry.get(
                         "demo_identity_binding_version"))
                     != entry.get(
                         "demo_identity_binding_version")) \
                or entry.get("bundle_path") is not None \
                and _clean_path(entry["bundle_path"]) is None:
            raise ValueError(
                f"archive_index_entry_{position}_field_malformed")
        for field in ("login_hmac", "server_hmac",
                      "manifest_hash", "receipt_hash",
                      "snapshot_hash"):
            value = entry.get(field)
            if value is not None and not (
                    isinstance(value, str)
                    and _HEX64.match(value)):
                raise ValueError(
                    f"archive_index_entry_{position}"
                    f"_{field}_malformed")
        for field, seen_set in (
                ("manifest_hash", seen_manifest),
                ("receipt_hash", seen_receipt)):
            value = entry.get(field)
            if value is not None:
                if value in seen_set:
                    raise ValueError(
                        f"archive_index_duplicate_{field}")
                seen_set.add(value)
        path = entry.get("bundle_path")
        if path is not None:
            if path in seen_paths:
                raise ValueError(
                    "archive_index_duplicate_bundle_path")
            seen_paths.add(path)
        captured = _parse_time(entry.get("captured_at"))
        if entry.get("captured_at") is not None \
                and captured is None:
            raise ValueError(
                f"archive_index_entry_{position}"
                "_captured_at_invalid")
        if captured is not None:
            if entry["captured_at"] != _iso(captured):
                raise ValueError(
                    f"archive_index_entry_{position}"
                    "_captured_at_noncanonical")
            if times and captured < times[-1]:
                raise ValueError(
                    "archive_index_capture_order_disorder")
            if (captured - audit_now).total_seconds() > 60:
                raise ValueError(
                    "archive_index_entry_captured_in_future")
            times.append(captured)
            if (captured - created).total_seconds() > 60:
                raise ValueError(
                    "archive_index_created_before_last_capture")
    if index.get("head_entry_hash") != prev:
        raise ValueError("archive_index_head_mismatch")
    if index.get("first_captured_at") != (
            _iso(min(times)) if times else None) \
            or index.get("last_captured_at") != (
                _iso(max(times)) if times else None):
        raise ValueError("archive_index_capture_bounds_mismatch")
    return entries


def _discontinuity_findings(descriptor):
    """Shape findings for one discontinuity descriptor."""
    if not isinstance(descriptor, dict) \
            or set(descriptor) != _DISCONTINUITY_KEYS:
        return ["index_anchor_discontinuity_keys_mismatch"]
    findings = []
    if descriptor.get("kind") not in DISCONTINUITY_KINDS:
        findings.append(
            "index_anchor_discontinuity_kind_outside_"
            "closed_vocab")
    for field in ("before_index_hash",
                  "before_head_entry_hash",
                  "pruned_bundle_hashes_hash",
                  "added_bundle_hashes_hash",
                  "remaining_ordered_hashes_hash"):
        if not isinstance(descriptor.get(field), str) \
                or not _HEX64.match(descriptor[field]):
            findings.append(
                f"index_anchor_discontinuity_{field}_"
                "malformed")
    for field in ("before_entry_count",
                  "retention_entry_count"):
        count = descriptor.get(field)
        if isinstance(count, bool) \
                or not isinstance(count, int) \
                or not 1 <= count <= MAX_ARCHIVE_BUNDLES:
            findings.append(
                f"index_anchor_discontinuity_{field}_"
                "malformed")
    return findings


def _hash_list(value):
    return isinstance(value, list) \
        and len(value) <= MAX_ARCHIVE_BUNDLES \
        and all(isinstance(item, str)
                and _HEX64.match(item) for item in value)


def retention_discontinuity_descriptor(before_index,
                                       retention_index,
                                       audit):
    """Recompute the discontinuity a retention anchor binds.

    Derived, never presenter-asserted: before/rebuilt
    index identity plus hashes of the audit's observed
    pruned and added bundle-hash multisets (sorted,
    multiplicity preserved) and its remaining set in
    order. ``kind`` is ``prune_rebuild`` when bundles
    were pruned, ``none`` only when the index identity
    is unchanged, else ``rebuild_relabel`` (same bundles,
    rebuilt/relabelled index -- still a discontinuity).
    Raises ``ValueError`` naming the refusal when the
    documents do not cohere.
    """
    if not isinstance(before_index, dict) \
            or not isinstance(retention_index, dict) \
            or not isinstance(audit, dict):
        raise ValueError("discontinuity_documents_not_object")
    for label, index in (("before", before_index),
                         ("retention", retention_index)):
        for field in ("index_hash", "head_entry_hash"):
            if not isinstance(index.get(field), str) \
                    or not _HEX64.match(index[field]):
                raise ValueError(
                    f"discontinuity_{label}_{field}_malformed")
        count = index.get("entry_count")
        if isinstance(count, bool) \
                or not isinstance(count, int) \
                or not 1 <= count <= MAX_ARCHIVE_BUNDLES:
            raise ValueError(
                f"discontinuity_{label}_entry_count_malformed")
    pruned = audit.get("observed_pruned_bundle_hashes")
    added = audit.get("added_bundle_hashes")
    remaining = audit.get("remaining_bundle_hashes")
    for label, value in (("pruned", pruned),
                         ("added", added),
                         ("remaining", remaining)):
        if not _hash_list(value):
            raise ValueError(
                f"discontinuity_audit_{label}_hashes_invalid")
    if pruned:
        kind = "prune_rebuild"
    elif before_index["index_hash"] \
            == retention_index["index_hash"] \
            and before_index["head_entry_hash"] \
            == retention_index["head_entry_hash"] \
            and before_index["entry_count"] \
            == retention_index["entry_count"]:
        kind = "none"
    else:
        kind = "rebuild_relabel"
    return {
        "kind": kind,
        "before_index_hash": before_index["index_hash"],
        "before_head_entry_hash":
            before_index["head_entry_hash"],
        "before_entry_count": before_index["entry_count"],
        "retention_entry_count":
            retention_index["entry_count"],
        "pruned_bundle_hashes_hash": _hash(sorted(pruned)),
        "added_bundle_hashes_hash": _hash(sorted(added)),
        "remaining_ordered_hashes_hash": _hash(remaining),
    }


def _bound_document_hash(document, *, schema, hash_field,
                         label):
    """Recomputed hash of a presented plan/audit document.

    Never trusts the claimed field: schema must match
    the slot and the hash must recompute from the body,
    so a transplanted or forged-hash document refuses.
    """
    if not isinstance(document, dict):
        raise ValueError(f"{label}_document_not_object")
    if document.get("schema") != schema:
        raise ValueError(f"{label}_schema_mismatch")
    claimed = document.get(hash_field)
    body = {k: v for k, v in document.items()
            if k != hash_field}
    if not isinstance(claimed, str) \
            or not _HEX64.match(claimed) \
            or claimed != _safe_hash(body):
        raise ValueError(f"{label}_hash_mismatch")
    if document.get("live_allowed") is not False \
            or document.get("promotion_authorized") is not False:
        raise ValueError(f"{label}_false_flags_claimed")
    return claimed


def _anchor_record_findings(anchor, *, now):
    """Shape/hash/vocab findings for one anchor record.

    Judges the record alone (no index): closed keys per
    schema, honesty bound, false flags, anchor_hash,
    field shapes, role/prev shapes on /2, times. Returns
    (findings, anchored_at, index_created)."""
    findings = []
    if not isinstance(anchor, dict):
        return ["index_anchor_not_object"], None, None
    scan: list[str] = []
    _scan_index(anchor, "anchor", 0, [0], scan)
    findings += [f.replace("index", "anchor", 1)
                 for f in scan]
    schema = anchor.get("schema")
    if schema == ANCHOR_SCHEMA:
        if set(anchor) != _ANCHOR_KEYS:
            findings.append("index_anchor_keys_mismatch")
        if anchor.get("honesty_bound") != _ANCHOR_HONESTY:
            findings.append(
                "index_anchor_honesty_bound_mismatch")
    elif schema == ANCHOR_SCHEMA_V2:
        if set(anchor) != _ANCHOR_KEYS_V2:
            findings.append("index_anchor_keys_mismatch")
        if anchor.get("honesty_bound") != _ANCHOR_HONESTY_V2:
            findings.append(
                "index_anchor_honesty_bound_mismatch")
        if anchor.get("role") not in ANCHOR_ROLES:
            findings.append(
                "index_anchor_role_outside_closed_vocab")
        prev_hash = anchor.get("prev_anchor_hash")
        if prev_hash is not None and not (
                isinstance(prev_hash, str)
                and _HEX64.match(prev_hash)):
            findings.append(
                "index_anchor_prev_anchor_hash_malformed")
        if prev_hash is not None and prev_hash == \
                anchor.get("anchor_hash"):
            findings.append("index_anchor_prev_is_self")
    elif schema == ANCHOR_SCHEMA_V3:
        if set(anchor) != _ANCHOR_KEYS_V3:
            findings.append("index_anchor_keys_mismatch")
        if anchor.get("honesty_bound") != _ANCHOR_HONESTY_V3:
            findings.append(
                "index_anchor_honesty_bound_mismatch")
        role = anchor.get("role")
        if role not in ANCHOR_ROLES:
            findings.append(
                "index_anchor_role_outside_closed_vocab")
        prev_hash = anchor.get("prev_anchor_hash")
        if prev_hash is not None and not (
                isinstance(prev_hash, str)
                and _HEX64.match(prev_hash)):
            findings.append(
                "index_anchor_prev_anchor_hash_malformed")
        if prev_hash is not None and prev_hash == \
                anchor.get("anchor_hash"):
            findings.append("index_anchor_prev_is_self")
        # Role-binding matrix: audit binds plan only,
        # retention binds plan + audit + discontinuity,
        # current/before bind neither. A hash where the
        # matrix requires null, or null where it requires
        # a hash, is a matrix violation -- never a
        # presenter-chosen weaker binding.
        plan_hash = anchor.get("retention_plan_hash")
        audit_hash = anchor.get("retention_audit_hash")
        discontinuity = anchor.get("retention_discontinuity")
        for field, value in (
                ("retention_plan_hash", plan_hash),
                ("retention_audit_hash", audit_hash)):
            if value is not None and not (
                    isinstance(value, str)
                    and _HEX64.match(value)):
                findings.append(
                    f"index_anchor_{field}_malformed")
        if role in ("current", "before"):
            if plan_hash is not None \
                    or audit_hash is not None \
                    or discontinuity is not None:
                findings.append(
                    "index_anchor_binding_role_matrix_"
                    "violation")
        elif role == "audit":
            if plan_hash is None:
                findings.append(
                    "index_anchor_plan_binding_owed_"
                    "not_actionable")
            if audit_hash is not None \
                    or discontinuity is not None:
                findings.append(
                    "index_anchor_binding_role_matrix_"
                    "violation")
        elif role == "retention":
            if plan_hash is None:
                findings.append(
                    "index_anchor_plan_binding_owed_"
                    "not_actionable")
            if audit_hash is None:
                findings.append(
                    "index_anchor_audit_binding_owed_"
                    "not_actionable")
            if discontinuity is None:
                findings.append(
                    "index_anchor_retention_discontinuity_"
                    "unbound")
            else:
                findings += _discontinuity_findings(
                    discontinuity)
                if isinstance(discontinuity, dict) \
                        and discontinuity.get(
                            "retention_entry_count") \
                        != anchor.get("entry_count"):
                    findings.append(
                        "index_anchor_discontinuity_"
                        "retention_count_mismatch")
    else:
        findings.append("index_anchor_schema_mismatch")
        if set(anchor) not in (_ANCHOR_KEYS, _ANCHOR_KEYS_V2,
                               _ANCHOR_KEYS_V3):
            findings.append("index_anchor_keys_mismatch")
    for flag in _FALSE_FLAGS:
        if anchor.get(flag) is not False:
            findings.append(f"index_anchor_{flag}_claimed")
    body = {k: v for k, v in anchor.items()
            if k != "anchor_hash"}
    if not isinstance(anchor.get("anchor_hash"), str) \
            or not _HEX64.match(anchor["anchor_hash"]) \
            or anchor["anchor_hash"] != _safe_hash(body):
        findings.append("index_anchor_hash_mismatch")
    for field in ("index_hash", "head_entry_hash"):
        if not isinstance(anchor.get(field), str) \
                or not _HEX64.match(anchor[field]):
            findings.append(f"index_anchor_{field}_malformed")
    count = anchor.get("entry_count")
    if isinstance(count, bool) or not isinstance(count, int) \
            or not 1 <= count <= MAX_ARCHIVE_BUNDLES:
        findings.append("index_anchor_entry_count_malformed")
    if anchor.get("anchor_source") not in ANCHOR_SOURCES:
        findings.append(
            "index_anchor_source_outside_closed_vocab")
    anchored_at = _parse_time(anchor.get("anchored_at"))
    index_created = _parse_time(anchor.get("index_created_at"))
    if anchored_at is None:
        findings.append("index_anchor_anchored_at_invalid")
    elif anchor.get("anchored_at") != _iso(anchored_at):
        findings.append("index_anchor_anchored_at_noncanonical")
    elif (anchored_at - now).total_seconds() > 60:
        findings.append("index_anchor_in_future")
    if index_created is None:
        findings.append("index_anchor_index_created_at_invalid")
    elif anchor.get("index_created_at") != _iso(index_created):
        findings.append(
            "index_anchor_index_created_at_noncanonical")
    elif anchored_at is not None \
            and anchored_at < index_created:
        findings.append("index_anchor_before_index_created")
    return sorted(set(findings)), anchored_at, index_created


def build_index_anchor(index, *, anchored_at=None,
                       anchor_source="operator_record",
                       role="current", prev_anchor=None,
                       prev_anchor_hash=None,
                       schema_v2=False, schema_v3=False,
                       retention_plan=None,
                       retention_audit=None,
                       before_index=None,
                       retention_plan_hash=None,
                       retention_audit_hash=None,
                       now=None) -> dict:
    """Anchor record for recording an index externally.

    The record binds index_hash/head/entry_count/
    index_created_at so the operator can publish or file
    it somewhere the archive writer cannot rewrite (git,
    timestamp service, email, chat, operator record).
    Minting refuses an unverifiable index, an unknown
    source, and an anchored_at before the index existed
    or in the future. The record is unkeyed: kept beside
    the archive it proves nothing; presented from the
    external place it makes omission/backdating of the
    anchored prefix detectable.

    ``role`` names which index this anchors (current /
    before / audit / retention). The default current
    role with no predecessor mints the legacy /1 record
    byte-identically; any other role, or a predecessor,
    mints /2 binding role + ``prev_anchor_hash`` (the
    previous same-role anchor's hash, or None for the
    genesis anchor of that role). ``prev_anchor`` is the
    predecessor record itself: it is shape/hash judged,
    must carry the same role (a /1 predecessor is the
    current role by definition), must not postdate this
    anchor, and must not anchor this same index state
    again -- re-anchoring an unchanged index is a replay,
    not a chain link. ``prev_anchor_hash`` alone binds a
    predecessor hash the operator kept externally; when
    both are supplied they must agree.

    Retention context binding (/3, role matrix): an
    ``audit`` anchor binds the retention plan it was
    minted after (``retention_plan`` document, hash
    recomputed, or a scalar ``retention_plan_hash``);
    a ``retention`` anchor binds plan + audit +
    discontinuity and therefore requires the documents
    themselves (``retention_plan``, ``retention_audit``,
    ``before_index``) so every bound value is derived,
    never presenter-typed -- scalar hashes alone refuse.
    Minting an unbound audit/retention anchor refuses:
    new /2 records in bound slots are a downgrade lane.
    ``current``/``before`` bind neither hash and refuse
    context inputs. Temporal floors: an audit anchor
    cannot predate the plan it binds, a retention anchor
    cannot predate the audit it binds.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    anchored_at = anchored_at or now
    if anchored_at.tzinfo is None:
        raise ValueError("anchored_at must be timezone-aware")
    if anchor_source not in ANCHOR_SOURCES:
        raise ValueError("anchor_source_outside_closed_vocab")
    if role not in ANCHOR_ROLES:
        raise ValueError("anchor_role_outside_closed_vocab")
    if prev_anchor_hash is not None and not (
            isinstance(prev_anchor_hash, str)
            and _HEX64.match(prev_anchor_hash)):
        raise ValueError("prev_anchor_hash_malformed")
    # Retention context derivation (role matrix).
    bound_plan_hash = None
    bound_audit_hash = None
    discontinuity = None
    context_supplied = any(value is not None for value in (
        retention_plan, retention_audit, before_index,
        retention_plan_hash, retention_audit_hash))
    if role in ("current", "before"):
        if context_supplied:
            raise ValueError(
                "anchor_binding_role_matrix_violation")
    elif role == "audit":
        if retention_audit is not None \
                or retention_audit_hash is not None \
                or before_index is not None:
            raise ValueError(
                "anchor_binding_role_matrix_violation")
        if retention_plan is not None:
            bound_plan_hash = _bound_document_hash(
                retention_plan, schema=RETENTION_PLAN_SCHEMA,
                hash_field="plan_hash",
                label="retention_plan")
            planned_at = _parse_time(
                retention_plan.get("planned_at"))
            if planned_at is None:
                raise ValueError(
                    "retention_plan_planned_at_invalid")
            if anchored_at < planned_at:
                raise ValueError(
                    "audit_anchor_predates_bound_plan")
            if retention_plan_hash is not None \
                    and retention_plan_hash != bound_plan_hash:
                raise ValueError(
                    "retention_plan_hash_disagreement")
        elif retention_plan_hash is not None:
            if not isinstance(retention_plan_hash, str) \
                    or not _HEX64.match(retention_plan_hash):
                raise ValueError(
                    "retention_plan_hash_malformed")
            bound_plan_hash = retention_plan_hash
        else:
            raise ValueError(
                "audit_anchor_plan_binding_owed_at_mint")
    else:  # retention
        if retention_plan is None or retention_audit is None \
                or before_index is None:
            raise ValueError(
                "retention_anchor_binding_documents_owed_"
                "at_mint")
        bound_plan_hash = _bound_document_hash(
            retention_plan, schema=RETENTION_PLAN_SCHEMA,
            hash_field="plan_hash", label="retention_plan")
        bound_audit_hash = _bound_document_hash(
            retention_audit, schema=RETENTION_AUDIT_SCHEMA,
            hash_field="audit_hash", label="retention_audit")
        if retention_plan_hash is not None \
                and retention_plan_hash != bound_plan_hash:
            raise ValueError(
                "retention_plan_hash_disagreement")
        if retention_audit_hash is not None \
                and retention_audit_hash != bound_audit_hash:
            raise ValueError(
                "retention_audit_hash_disagreement")
        if retention_audit.get("plan_hash") \
                != bound_plan_hash:
            raise ValueError(
                "retention_audit_plan_hash_mismatch")
        audited_at = _parse_time(
            retention_audit.get("audited_at"))
        if audited_at is None:
            raise ValueError(
                "retention_audit_audited_at_invalid")
        if anchored_at < audited_at:
            raise ValueError(
                "retention_anchor_predates_bound_audit")
        plan_index = retention_plan.get("index") \
            if isinstance(retention_plan.get("index"), dict) \
            else {}
        if plan_index.get("index_hash") != (
                before_index.get("index_hash")
                if isinstance(before_index, dict) else None):
            raise ValueError(
                "retention_plan_before_index_mismatch")
        audit_index = retention_audit.get("index") \
            if isinstance(retention_audit.get("index"), dict) \
            else {}
        audit_current = audit_index.get("current") \
            if isinstance(audit_index.get("current"), dict) \
            else {}
        if audit_current.get("index_hash") != (
                index.get("index_hash")
                if isinstance(index, dict) else None):
            raise ValueError(
                "retention_audit_index_mismatch")
        verified_index_entries(before_index, now=now)
        discontinuity = retention_discontinuity_descriptor(
            before_index, index, retention_audit)
    entries = verified_index_entries(index, now=now)
    created = _parse_time(index.get("created_at"))
    if created is None or anchored_at < created:
        raise ValueError("anchor_before_index_created")
    if (anchored_at - now).total_seconds() > 60:
        raise ValueError("anchor_in_future")
    if not entries:
        raise ValueError("anchor_empty_index_refused")
    if prev_anchor is not None:
        prev_findings, prev_anchored_at, _ = \
            _anchor_record_findings(prev_anchor, now=now)
        if prev_findings:
            raise ValueError(
                "prev_anchor_invalid:" + ",".join(prev_findings))
        prev_role = prev_anchor.get("role", "current") \
            if prev_anchor.get("schema") in (
                ANCHOR_SCHEMA_V2, ANCHOR_SCHEMA_V3) \
            else "current"
        if prev_role != role:
            raise ValueError("prev_anchor_role_mismatch")
        if prev_anchored_at is None \
                or prev_anchored_at > anchored_at:
            raise ValueError("prev_anchor_after_anchor")
        # Same index state re-anchored is a replay --
        # unless the bound retention context moved (a
        # re-audit of the same rebuilt index binds a new
        # audit_hash; that is a new binding, not a replay
        # of the old one). Same context still refuses.
        if prev_anchor.get("index_hash") == index["index_hash"] \
                and prev_anchor.get("head_entry_hash") \
                == index["head_entry_hash"] \
                and prev_anchor.get("entry_count") \
                == index["entry_count"] \
                and prev_anchor.get("retention_plan_hash") \
                == bound_plan_hash \
                and prev_anchor.get("retention_audit_hash") \
                == bound_audit_hash:
            raise ValueError("prev_anchor_same_index_replay")
        if role == "retention" \
                and prev_anchor.get("retention_audit_hash") \
                is not None \
                and prev_anchor.get("retention_audit_hash") \
                == bound_audit_hash:
            raise ValueError(
                "prev_anchor_bound_audit_replay")
        if prev_anchor_hash is not None and prev_anchor_hash \
                != prev_anchor["anchor_hash"]:
            raise ValueError("prev_anchor_hash_disagreement")
        # Lineage monotonicity: outside the retention
        # rebuild (a pruned index legitimately shrinks and
        # breaks prefix), a successor anchors an append-only
        # growth of the predecessor's index -- a divergent
        # fork omitting a bundle breaks the prefix head.
        if role != "retention":
            if index["entry_count"] \
                    < prev_anchor["entry_count"]:
                raise ValueError(
                    "prev_anchor_entry_count_regresses")
            if entries[prev_anchor["entry_count"] - 1][
                    "entry_hash"] \
                    != prev_anchor["head_entry_hash"]:
                raise ValueError(
                    "prev_anchor_not_prefix_of_index")
        prev_created = _parse_time(
            prev_anchor.get("index_created_at"))
        if prev_created is not None and created < prev_created:
            raise ValueError(
                "prev_anchor_index_created_regresses")
        prev_anchor_hash = prev_anchor["anchor_hash"]
    anchor = {
        "schema": ANCHOR_SCHEMA,
        "index_hash": index["index_hash"],
        "head_entry_hash": index["head_entry_hash"],
        "entry_count": index["entry_count"],
        "index_created_at": index["created_at"],
        "anchored_at": _iso(anchored_at),
        "anchor_source": anchor_source,
        "honesty_bound": _ANCHOR_HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
        "sent": False,
        "external_send": False,
        "deleted": False,
    }
    if schema_v3 or bound_plan_hash is not None \
            or bound_audit_hash is not None:
        anchor["schema"] = ANCHOR_SCHEMA_V3
        anchor["honesty_bound"] = _ANCHOR_HONESTY_V3
        anchor["role"] = role
        anchor["prev_anchor_hash"] = prev_anchor_hash
        anchor["retention_plan_hash"] = bound_plan_hash
        anchor["retention_audit_hash"] = bound_audit_hash
        anchor["retention_discontinuity"] = discontinuity
    elif schema_v2 or role != "current" \
            or prev_anchor_hash is not None \
            or prev_anchor is not None:
        anchor["schema"] = ANCHOR_SCHEMA_V2
        anchor["honesty_bound"] = _ANCHOR_HONESTY_V2
        anchor["role"] = role
        anchor["prev_anchor_hash"] = prev_anchor_hash
    anchor["anchor_hash"] = _hash(anchor)
    if prev_anchor_hash is not None and prev_anchor_hash \
            == anchor["anchor_hash"]:
        raise ValueError("prev_anchor_is_self")
    return anchor


def _verify_index_anchor_declared(index, anchor, *, now=None,
                        role="current", prev_anchor=None,
                        expected_prev_anchor_hash=None,
                        expected_retention_plan_hash=None,
                        expected_retention_audit_hash=None,
                        expected_discontinuity=None,
                        discontinuity_recompute_owed=False
                        ) -> dict:
    """Judge an anchor record against a presented index.

    ``scope`` is ``exact`` (presented index is the
    anchored index), ``prefix`` (presented index grew
    append-only past the anchored head; omission inside
    the anchored prefix is detectable, entries after it
    are unanchored), or ``none`` with named findings.
    Externality of storage is operator-asserted by
    presentation, never proven here.

    ``role`` is the role the caller is judging (default
    current). A /2 anchor for another role mismatches by
    name; a legacy /1 anchor carries no role, so it is
    actionable only for the current role -- presented
    for before/audit/retention it blocks as role-unbound
    legacy (re-mint /2 owed), never silently discharges
    a per-role owed. ``chain_status`` is ``genesis``
    (no predecessor bound), ``verified`` (predecessor
    record presented and agrees: hash, same role, not
    after this anchor, not the same index state), or
    ``unbound`` (a prev_anchor_hash is bound but no
    predecessor was presented -- the chain link is owed
    presentation, named, never claimed verified). A
    presented predecessor that disagrees, or an
    ``expected_prev_anchor_hash`` that disagrees, is a
    finding and no declared match.

    Retention binding: when the caller supplies the
    expected plan/audit hash or discontinuity descriptor
    (derived from the presented plan/audit documents,
    never from the anchor), a /3 anchor must bind
    exactly those values; a /2 (or /1) record in the
    audit/retention slot is unbound legacy and blocks
    -- presenting it is not an opt-out from binding.
    ``discontinuity_recompute_owed`` names the case where
    the caller knows a discontinuity must be judged but
    lacks the before index to recompute it: blocked,
    never declared on the presenter's descriptor alone.
    The verdict exposes ``anchor_hash`` and the declared
    bound hashes so an external keeper can compare the
    exact record judged; ``binding_status`` is
    ``declared_bound`` (bound and judged against the
    expected context), ``declared_bound_unjudged``
    (bound, no context supplied), ``unbound``, or
    ``none`` (current/before, matrix-null).
    """
    now = now or datetime.now(timezone.utc)
    if role not in ANCHOR_ROLES:
        raise ValueError("anchor_role_outside_closed_vocab")
    result = {"anchored": False, "declared_match": False,
              "externality": "declared_not_proven",
              "scope": "none", "role": role,
              "anchor_role": None,
              "prev_anchor_hash": None,
              "chain_status": "none",
              "anchored_entry_count": None,
              "anchored_through_sequence": None,
              "anchor_source": None, "anchored_at": None,
              "anchor_hash": None,
              "declared_bound_plan_hash": None,
              "declared_bound_audit_hash": None,
              "binding_status": "none",
              "retention_discontinuity": None,
              "findings": []}
    findings, anchored_at, _created = \
        _anchor_record_findings(anchor, now=now)
    findings = list(findings)
    if not isinstance(anchor, dict):
        result["findings"] = sorted(set(findings))
        return result
    is_v2 = anchor.get("schema") == ANCHOR_SCHEMA_V2
    is_v3 = anchor.get("schema") == ANCHOR_SCHEMA_V3
    has_role = is_v2 or is_v3
    anchor_role = anchor.get("role") if has_role else "current"
    result["anchor_role"] = anchor_role \
        if anchor_role in ANCHOR_ROLES else None
    result["prev_anchor_hash"] = anchor.get(
        "prev_anchor_hash") if has_role else None
    result["anchor_hash"] = anchor.get("anchor_hash") \
        if isinstance(anchor.get("anchor_hash"), str) \
        and _HEX64.match(anchor["anchor_hash"]) else None
    if is_v3:
        result["declared_bound_plan_hash"] = anchor.get(
            "retention_plan_hash")
        result["declared_bound_audit_hash"] = anchor.get(
            "retention_audit_hash")
        result["retention_discontinuity"] = anchor.get(
            "retention_discontinuity")
    if not has_role and role != "current":
        findings.append(
            "index_anchor_role_unbound_legacy_not_actionable")
    elif has_role and anchor_role in ANCHOR_ROLES \
            and anchor_role != role:
        findings.append("index_anchor_role_mismatch")
    # Retention binding judgement.
    context_supplied = any(value is not None for value in (
        expected_retention_plan_hash,
        expected_retention_audit_hash,
        expected_discontinuity)) \
        or discontinuity_recompute_owed
    if role in ("audit", "retention"):
        if is_v3:
            result["binding_status"] = \
                "declared_bound" if context_supplied \
                else "declared_bound_unjudged"
            if expected_retention_plan_hash is not None \
                    and anchor.get("retention_plan_hash") \
                    != expected_retention_plan_hash:
                findings.append(
                    "index_anchor_retention_plan_hash_"
                    "mismatch")
            if role == "retention":
                if expected_retention_audit_hash is not None \
                        and anchor.get(
                            "retention_audit_hash") \
                        != expected_retention_audit_hash:
                    findings.append(
                        "index_anchor_retention_audit_hash_"
                        "mismatch")
                if discontinuity_recompute_owed:
                    findings.append(
                        "index_anchor_retention_"
                        "discontinuity_recompute_owed")
                elif expected_discontinuity is not None \
                        and anchor.get(
                            "retention_discontinuity") \
                        != expected_discontinuity:
                    findings.append(
                        "index_anchor_retention_"
                        "discontinuity_mismatch")
        else:
            result["binding_status"] = "unbound"
            if context_supplied:
                findings.append(
                    "index_anchor_retention_binding_"
                    "unbound_legacy")
    elif context_supplied:
        findings.append(
            "index_anchor_binding_role_matrix_violation")
    # Chain link judgement.
    bound_prev = anchor.get("prev_anchor_hash") if has_role \
        else None
    if expected_prev_anchor_hash is not None:
        if not isinstance(expected_prev_anchor_hash, str) \
                or not _HEX64.match(expected_prev_anchor_hash):
            findings.append(
                "index_anchor_prev_anchor_hash_malformed")
        elif bound_prev != expected_prev_anchor_hash:
            findings.append("index_anchor_prev_disagreement")
    if prev_anchor is not None:
        prev_findings, prev_anchored_at, _ = \
            _anchor_record_findings(prev_anchor, now=now)
        if prev_findings:
            findings.append("index_anchor_prev_invalid")
        prev_role = prev_anchor.get("role") \
            if isinstance(prev_anchor, dict) and \
            prev_anchor.get("schema") in (
                ANCHOR_SCHEMA_V2, ANCHOR_SCHEMA_V3) \
            else "current"
        if prev_role != role:
            findings.append("index_anchor_prev_role_mismatch")
        if not isinstance(prev_anchor, dict) \
                or prev_anchor.get("anchor_hash") != bound_prev:
            findings.append("index_anchor_prev_disagreement")
        if prev_anchored_at is not None \
                and anchored_at is not None \
                and prev_anchored_at > anchored_at:
            findings.append("index_anchor_prev_after_anchor")
        if isinstance(prev_anchor, dict) \
                and prev_anchor.get("index_hash") \
                == anchor.get("index_hash") \
                and prev_anchor.get("head_entry_hash") \
                == anchor.get("head_entry_hash") \
                and prev_anchor.get("entry_count") \
                == anchor.get("entry_count") \
                and prev_anchor.get("retention_plan_hash") \
                == anchor.get("retention_plan_hash") \
                and prev_anchor.get("retention_audit_hash") \
                == anchor.get("retention_audit_hash"):
            findings.append("index_anchor_prev_same_index_replay")
        if role == "retention" \
                and isinstance(prev_anchor, dict) \
                and prev_anchor.get("retention_audit_hash") \
                is not None \
                and prev_anchor.get("retention_audit_hash") \
                == anchor.get("retention_audit_hash"):
            findings.append(
                "index_anchor_prev_bound_audit_replay")
        if isinstance(prev_anchor, dict) \
                and isinstance(prev_anchor.get("entry_count"), int) \
                and isinstance(anchor.get("entry_count"), int) \
                and role != "retention" \
                and anchor["entry_count"] \
                < prev_anchor["entry_count"]:
            findings.append(
                "index_anchor_prev_entry_count_regresses")
        _prev_created = _parse_time(
            prev_anchor.get("index_created_at")) \
            if isinstance(prev_anchor, dict) else None
        _created = _parse_time(anchor.get("index_created_at"))
        if _prev_created is not None and _created is not None \
                and _created < _prev_created:
            findings.append(
                "index_anchor_prev_index_created_regresses")
        result["chain_status"] = "verified" \
            if not findings else "none"
    elif bound_prev is not None:
        # A bound prev hash with no predecessor record
        # presented proves no chain link: blocked by
        # name, never a declared match on hash alone.
        findings.append(
            "index_anchor_prev_presentation_owed")
        result["chain_status"] = "unbound"
    else:
        result["chain_status"] = "genesis"
    if findings:
        result["chain_status"] = "none" \
            if result["chain_status"] == "verified" \
            else result["chain_status"]
        result["findings"] = sorted(set(findings))
        return result
    count = anchor["entry_count"]
    try:
        entries = verified_index_entries(index, now=now)
    except (ValueError, TypeError):
        findings.append("index_anchor_index_unverifiable")
        result["findings"] = sorted(set(findings))
        return result
    exact = index.get("index_hash") == anchor["index_hash"] \
        and index.get("head_entry_hash") \
        == anchor["head_entry_hash"] \
        and index.get("entry_count") == count \
        and index.get("created_at") \
        == anchor["index_created_at"]
    # Prefix scope is current-role only, and only for a
    # genuinely grown index: an equal-count non-exact
    # index (rebuilt/relabelled, same head) mismatches,
    # and a historical before/audit/retention anchor
    # judges its exact index or nothing.
    prefix = role == "current" and len(entries) > count \
        and entries[count - 1]["entry_hash"] \
        == anchor["head_entry_hash"]
    if prev_anchor is not None and role != "retention" \
            and isinstance(prev_anchor, dict) \
            and isinstance(prev_anchor.get("entry_count"), int) \
            and 1 <= prev_anchor["entry_count"] <= len(entries) \
            and entries[prev_anchor["entry_count"] - 1][
                "entry_hash"] \
            != prev_anchor.get("head_entry_hash"):
        findings.append("index_anchor_prev_not_prefix_of_index")
        result["findings"] = sorted(set(findings))
        return result
    if not exact and not prefix:
        findings.append("index_anchor_mismatch")
        result["findings"] = sorted(set(findings))
        return result
    last_anchored = _parse_time(
        entries[count - 1].get("captured_at"))
    if last_anchored is not None \
            and anchored_at < last_anchored:
        findings.append("index_anchor_before_last_capture")
        result["findings"] = sorted(set(findings))
        return result
    result.update({
        "declared_match": True,
        "scope": "exact" if exact else "prefix",
        "anchored_entry_count": count,
        "anchored_through_sequence": count - 1,
        "anchor_source": anchor["anchor_source"],
        "anchored_at": anchor["anchored_at"],
        "findings": [],
    })
    return result


def verify_index_anchor(index, anchor, *, now=None,
                        role="current", prev_anchor=None,
                        expected_prev_anchor_hash=None,
                        expected_retention_plan_hash=None,
                        expected_retention_audit_hash=None,
                        expected_discontinuity=None,
                        discontinuity_recompute_owed=False,
                        external_proof=None,
                        external_trust=None) -> dict:
    """Declared anchor judgement plus optional proof.

    Without ``external_proof`` the verdict is exactly
    the declared-match verdict (anchored False,
    externality declared_not_proven, legacy shape).
    With proof supplied, the verdict gains
    ``external_proof`` and ``proven_at`` keys; only a
    proof verified against operator-pinned trust
    (``external_trust``, never proof data) flips
    ``anchored`` True and ``externality`` to
    ``proven_rfc3161`` / ``proven_transparency``.
    Invalid or unpinned proof blocks by name -- it
    never falls back to declared-match acceptance.
    ``proven_at`` (genTime+accuracy or STH time) is
    the only time deadline consumers may trust;
    ``anchored_at`` stays self-declared.
    """
    result = _verify_index_anchor_declared(
        index, anchor, now=now, role=role,
        prev_anchor=prev_anchor,
        expected_prev_anchor_hash=expected_prev_anchor_hash,
        expected_retention_plan_hash=
        expected_retention_plan_hash,
        expected_retention_audit_hash=
        expected_retention_audit_hash,
        expected_discontinuity=expected_discontinuity,
        discontinuity_recompute_owed=
        discontinuity_recompute_owed)
    if external_proof is None:
        if external_trust is not None:
            result["external_proof"] = None
            result["proven_at"] = None
            result["findings"] = sorted(set(
                result["findings"] + [
                    "external_proof_trust_without_proof"]))
            result["declared_match"] = False
            result["scope"] = "none"
        return result
    proof_verdict = verify_external_proof(
        anchor, external_proof, external_trust,
        now=now or datetime.now(timezone.utc))
    result["external_proof"] = proof_verdict
    result["proven_at"] = proof_verdict["proven_at"]
    if proof_verdict["verified"] and result["declared_match"] \
            and result.get("binding_status") \
            == "declared_bound_unjudged":
        # Proven keeping of an unjudged bound record
        # would launder the binding context owed.
        result["findings"] = sorted(set(
            result["findings"] + [
                "external_proof_binding_unjudged_"
                "not_actionable"]))
        result["declared_match"] = False
        result["scope"] = "none"
    elif proof_verdict["verified"] \
            and result["declared_match"]:
        proven_at = _parse_time(proof_verdict["proven_at"])
        index_created = _parse_time(
            anchor.get("index_created_at")
            if isinstance(anchor, dict) else None)
        if proven_at is not None and index_created is not None \
                and proven_at < index_created:
            result["findings"] = sorted(set(
                result["findings"] + [
                    "external_proof_before_index_created"]))
            result["declared_match"] = False
            result["scope"] = "none"
            return result
        result["anchored"] = True
        result["externality"] = \
            f"proven_{proof_verdict['kind']}"
    elif not proof_verdict["verified"]:
        result["findings"] = sorted(set(
            result["findings"] + proof_verdict["findings"]))
        result["declared_match"] = False
        result["scope"] = "none"
    return result


def verify_anchor_chain(anchors, *, role="current",
                        now=None) -> dict:
    """Judge an ordered same-role anchor sequence.

    The chain the operator kept externally, presented in
    order: genesis first (prev_anchor_hash None; a legacy
    /1 record may open only the current-role chain),
    every later anchor binding its predecessor's hash,
    anchored_at non-decreasing, no duplicate anchor, no
    fork (two anchors binding the same predecessor), no
    same-index replay link. Fork/omission against the
    *kept* sequence stays operator-asserted -- this
    proves the presented sequence is one coherent chain,
    never that it is the whole kept sequence.
    """
    now = now or datetime.now(timezone.utc)
    if role not in ANCHOR_ROLES:
        raise ValueError("anchor_role_outside_closed_vocab")
    result = {"anchored": False, "declared_match": False,
              "externality": "declared_not_proven",
              "role": role, "chain_length": 0,
              "head_anchor_hash": None,
              "genesis_anchor_hash": None, "findings": []}
    findings = result["findings"]
    if not isinstance(anchors, (list, tuple)) or not anchors:
        findings.append("anchor_chain_empty")
        return result
    if len(anchors) > MAX_ARCHIVE_BUNDLES:
        findings.append("anchor_chain_too_large")
        return result
    seen_hashes = set()
    seen_prevs = set()
    seen_bound_audits = set()
    owed = []
    prev = None
    prev_anchored_at = None
    for position, anchor in enumerate(anchors):
        record_findings, anchored_at, _ = \
            _anchor_record_findings(anchor, now=now)
        findings += [f"anchor_{position}:{f}"
                     for f in record_findings]
        if not isinstance(anchor, dict):
            continue
        is_v2 = anchor.get("schema") == ANCHOR_SCHEMA_V2
        is_v3 = anchor.get("schema") == ANCHOR_SCHEMA_V3
        has_role = is_v2 or is_v3
        anchor_role = anchor.get("role") if has_role \
            else "current"
        if not has_role and role != "current":
            findings.append(
                f"anchor_{position}:index_anchor_role_"
                "unbound_legacy_not_actionable")
        elif anchor_role != role:
            findings.append(
                f"anchor_{position}:index_anchor_role_mismatch")
        if role in ("audit", "retention") and is_v2:
            owed.append("external_anchor_remint_v3_owed")
        bound_audit = anchor.get("retention_audit_hash") \
            if is_v3 else None
        if bound_audit is not None:
            if bound_audit in seen_bound_audits:
                findings.append(
                    f"anchor_{position}:anchor_chain_"
                    "bound_audit_replay")
            seen_bound_audits.add(bound_audit)
        bound_prev = anchor.get("prev_anchor_hash") \
            if has_role else None
        if position == 0:
            if bound_prev is not None:
                findings.append(
                    "anchor_chain_genesis_prev_bound")
        else:
            if bound_prev != prev.get("anchor_hash"):
                findings.append(
                    f"anchor_{position}:anchor_chain_link_break")
            if bound_prev in seen_prevs:
                findings.append(
                    f"anchor_{position}:anchor_chain_fork")
            if prev_anchored_at is not None \
                    and anchored_at is not None \
                    and anchored_at < prev_anchored_at:
                findings.append(
                    f"anchor_{position}:anchor_chain_"
                    "anchored_at_regresses")
            if anchor.get("index_hash") \
                    == prev.get("index_hash") \
                    and anchor.get("head_entry_hash") \
                    == prev.get("head_entry_hash") \
                    and anchor.get("entry_count") \
                    == prev.get("entry_count") \
                    and anchor.get("retention_plan_hash") \
                    == prev.get("retention_plan_hash") \
                    and anchor.get("retention_audit_hash") \
                    == prev.get("retention_audit_hash"):
                findings.append(
                    f"anchor_{position}:anchor_chain_"
                    "same_index_replay")
            # A retention link whose entry count regresses
            # is a visible discontinuity: on an unbound
            # /2 record nothing ties the break to the
            # audit that verified the rebuild.
            if role == "retention" and not is_v3 \
                    and isinstance(
                        anchor.get("entry_count"), int) \
                    and isinstance(
                        prev.get("entry_count"), int) \
                    and anchor["entry_count"] \
                    < prev["entry_count"]:
                findings.append(
                    f"anchor_{position}:anchor_chain_"
                    "retention_discontinuity_unbound")
            # Chain gap: the descriptor's before index is
            # neither the predecessor's index nor a growth
            # of it (count alone cannot prove prefix --
            # continuity recomputes that from entries --
            # but a non-growing different before index is
            # an unexplained intermediate rebuild).
            descriptor = anchor.get(
                "retention_discontinuity") if is_v3 else None
            if role == "retention" \
                    and isinstance(descriptor, dict) \
                    and descriptor.get("before_index_hash") \
                    != prev.get("index_hash") \
                    and isinstance(descriptor.get(
                        "before_entry_count"), int) \
                    and isinstance(
                        prev.get("entry_count"), int) \
                    and descriptor["before_entry_count"] \
                    <= prev["entry_count"]:
                findings.append(
                    f"anchor_{position}:anchor_chain_"
                    "retention_gap_unexplained")
        if bound_prev is not None:
            seen_prevs.add(bound_prev)
        anchor_hash = anchor.get("anchor_hash")
        if isinstance(anchor_hash, str):
            if anchor_hash in seen_hashes:
                findings.append(
                    f"anchor_{position}:anchor_chain_duplicate")
            seen_hashes.add(anchor_hash)
        prev = anchor
        prev_anchored_at = anchored_at
    result["chain_length"] = len(anchors)
    if isinstance(anchors[0], dict):
        result["genesis_anchor_hash"] = \
            anchors[0].get("anchor_hash")
    if isinstance(anchors[-1], dict):
        result["head_anchor_hash"] = \
            anchors[-1].get("anchor_hash")
    result["findings"] = sorted(set(findings))
    result["declared_match"] = not result["findings"]
    if owed:
        result["owed"] = sorted(set(owed))
    return result


_ANCHOR_SUMMARY_BASE_KEYS = {
    "anchored", "declared_match", "scope", "chain_status"}
_ANCHOR_SUMMARY_BINDING_KEYS = {
    "binding_status", "declared_bound_plan_hash",
    "declared_bound_audit_hash"}
_ANCHOR_SUMMARY_PROVEN_KEYS = {
    "externality", "proven_at", "anchor_hash",
    "trust_pin"}


def anchor_summary_coherent(role, verdict,
                            not_after=None) -> bool:
    """Closed-shape coherence for a per-role anchor summary.

    The summary is what alert/delivery/watch receipts
    carry downstream; it is hash-bound declared, never
    recomputed there. ``anchored`` True is coherent only
    with the proven keys riding along -- externality a
    proven kind, proven_at a real time, anchor_hash a
    digest, declared_match exact/prefix -- because the
    alert layer emits them only from a recomputed
    verdict whose external proof verified against
    operator-pinned trust. Anchored False carrying
    proven keys, or True without them, is a forged or
    laundered summary and incoherent. Legacy 4-key and
    binding 7-key shapes stay exact.
    """
    if role not in ANCHOR_ROLES \
            or not isinstance(verdict, dict):
        return False
    keys = set(verdict)
    if keys not in (
            _ANCHOR_SUMMARY_BASE_KEYS,
            _ANCHOR_SUMMARY_BASE_KEYS
            | _ANCHOR_SUMMARY_BINDING_KEYS,
            _ANCHOR_SUMMARY_BASE_KEYS
            | _ANCHOR_SUMMARY_PROVEN_KEYS,
            _ANCHOR_SUMMARY_BASE_KEYS
            | _ANCHOR_SUMMARY_BINDING_KEYS
            | _ANCHOR_SUMMARY_PROVEN_KEYS):
        return False
    if not isinstance(verdict.get("anchored"), bool) \
            or not isinstance(
                verdict.get("declared_match"), bool) \
            or verdict.get("scope") not in (
                "exact", "prefix", "none") \
            or verdict.get("chain_status") not in (
                "genesis", "verified", "unbound", "none") \
            or (verdict["declared_match"]
                and verdict["scope"] == "none") \
            or (not verdict["declared_match"]
                and verdict["scope"] != "none"):
        return False
    proven_keys = _ANCHOR_SUMMARY_PROVEN_KEYS <= keys
    if verdict["anchored"] and not proven_keys:
        return False
    if proven_keys:
        # Proof was supplied for this role. Anchored True
        # requires the full proven coherence; anchored
        # False must not claim a proven externality.
        if verdict.get("externality") not in (
                "none", "declared_not_proven",
                "proven_rfc3161", "proven_transparency"):
            return False
        for field in ("anchor_hash", "trust_pin"):
            value = verdict.get(field)
            if value is not None and (
                    not isinstance(value, str)
                    or not _HEX64.match(value)):
                return False
        if verdict.get("proven_at") is not None and \
                _parse_time(verdict["proven_at"]) is None:
            return False
        if verdict["anchored"] and (
                verdict.get("externality") not in (
                    "proven_rfc3161",
                    "proven_transparency")
                or not verdict["declared_match"]
                or _parse_time(
                    verdict.get("proven_at")) is None
                or not isinstance(
                    verdict.get("anchor_hash"), str)
                or not _HEX64.match(verdict["anchor_hash"])
                or not isinstance(
                    verdict.get("trust_pin"), str)
                or not _HEX64.match(verdict["trust_pin"])):
            return False
        if not verdict["anchored"] and str(
                verdict.get("externality", "")).startswith(
                "proven_"):
            return False
        if not_after is not None and verdict.get(
                "proven_at") is not None:
            _proven = _parse_time(verdict["proven_at"])
            if _proven is None or _proven > not_after:
                return False
    if "binding_status" in verdict:
        if verdict.get("binding_status") not in (
                "declared_bound", "declared_bound_unjudged",
                "unbound", "none"):
            return False
        for field in ("declared_bound_plan_hash",
                      "declared_bound_audit_hash"):
            value = verdict.get(field)
            if value is not None and (
                    not isinstance(value, str)
                    or not _HEX64.match(value)):
                return False
        if verdict["binding_status"] == "declared_bound" \
                and role == "retention" and (
                    verdict.get("declared_bound_plan_hash")
                    is None
                    or verdict.get(
                        "declared_bound_audit_hash") is None):
            return False
        if verdict["binding_status"] == "declared_bound" \
                and role == "audit" and verdict.get(
                    "declared_bound_plan_hash") is None:
            return False
    return True


def judge_role_anchor(index, *, role="current",
                      expected_index_hash=None,
                      index_anchor=None, prev_index_anchor=None,
                      expected_retention_plan_hash=None,
                      expected_retention_audit_hash=None,
                      expected_discontinuity=None,
                      discontinuity_recompute_owed=False,
                      external_proof=None,
                      external_trust=None,
                      now=None):
    """Judge one role's anchor inputs against its index.

    Returns (verdict, blocked_findings, owed). ``verdict``
    is the receipt-ready summary (anchored False unless
    an external proof verifies against operator-pinned
    trust; declared match alone is not proven keeping).
    Supplying an anchor/expected-hash for a role whose
    index is absent blocks by name -- an anchor input is
    never silently dropped. A declared match owes
    provenance (and refresh on prefix tail, chain
    presentation on an unbound prev link); no anchor
    input owes the external anchor for that role.

    Retention binding context (expected plan/audit hash,
    expected discontinuity) is supplied by consumers
    that hold the plan/audit documents. In a bound slot
    (audit/retention) with context supplied, hash-only
    input blocks -- a bare index hash binds no plan or
    audit and must not discharge the role owed -- and an
    unbound /2 record blocks in ``verify_index_anchor``.
    Standalone (no context) a /2 audit/retention record
    still declares, owing the /3 remint. The verdict
    gains ``anchor_hash``/declared bound hashes/
    ``binding_status``/descriptor only when the anchor
    is /3 or binding context was supplied, preserving
    legacy receipt shapes otherwise.
    """
    now = now or datetime.now(timezone.utc)
    if role not in ANCHOR_ROLES:
        raise ValueError("anchor_role_outside_closed_vocab")
    verdict = {"anchored": False, "declared_match": False,
               "externality": "none", "scope": "none",
               "role": role, "anchor_role": None,
               "prev_anchor_hash": None,
               "chain_status": "none",
               "anchored_entry_count": None,
               "anchored_through_sequence": None,
               "tail_unanchored_count": None,
               "anchor_source": None, "anchored_at": None,
               "expected_index_hash": expected_index_hash,
               "actual_index_hash":
                   index.get("index_hash")
                   if isinstance(index, dict)
                   and isinstance(index.get("index_hash"), str)
                   else None,
               "findings": []}
    blocked: list[str] = []
    owed: list[str] = []
    supplied = expected_index_hash is not None \
        or index_anchor is not None \
        or prev_index_anchor is not None \
        or external_proof is not None \
        or external_trust is not None
    if not supplied:
        if index is not None:
            owed.append(
                "external_index_anchor_owed"
                if role == "current" else
                f"external_{role}_index_anchor_owed")
        verdict["externality"] = "none"
        return verdict, blocked, owed
    if index is None:
        blocked.append(
            "index_anchor_without_index"
            if role == "current" else
            f"{role}_index_anchor_without_index")
        verdict["findings"] = list(blocked)
        if external_proof is not None \
                or external_trust is not None:
            verdict["external_proof"] = None
            verdict["proven_at"] = None
        return verdict, blocked, owed
    if external_trust is not None \
            and external_proof is None \
            and index_anchor is None:
        # Trust pins supplied with no proof and no anchor
        # record: never silently dropped into the
        # hash-only path.
        blocked.append(
            "external_proof_trust_without_proof"
            if role == "current" else
            f"{role}_external_proof_trust_without_proof")
        verdict["findings"] = list(blocked)
        verdict["external_proof"] = None
        verdict["proven_at"] = None
        return verdict, blocked, owed
    if expected_index_hash is not None and (
            not isinstance(expected_index_hash, str)
            or not _HEX64.match(expected_index_hash)):
        blocked.append(
            "index_anchor_malformed"
            if role == "current" else
            f"{role}_index_anchor_malformed")
        verdict["findings"] = list(blocked)
        return verdict, blocked, owed
    binding_context = any(value is not None for value in (
        expected_retention_plan_hash,
        expected_retention_audit_hash,
        expected_discontinuity)) \
        or discontinuity_recompute_owed
    if external_proof is not None and index_anchor is None:
        blocked.append(
            "external_proof_without_anchor"
            if role == "current" else
            f"{role}_external_proof_without_anchor")
        verdict["findings"] = list(blocked)
        verdict["external_proof"] = None
        verdict["proven_at"] = None
        return verdict, blocked, owed
    if index_anchor is not None:
        anchor_verdict = verify_index_anchor(
            index, index_anchor, now=now, role=role,
            prev_anchor=prev_index_anchor,
            expected_retention_plan_hash=
            expected_retention_plan_hash,
            expected_retention_audit_hash=
            expected_retention_audit_hash,
            expected_discontinuity=expected_discontinuity,
            discontinuity_recompute_owed=
            discontinuity_recompute_owed,
            external_proof=external_proof,
            external_trust=external_trust)
        if external_proof is not None \
                or external_trust is not None:
            verdict["anchored"] = anchor_verdict["anchored"]
            verdict["external_proof"] = \
                anchor_verdict.get("external_proof")
            verdict["proven_at"] = \
                anchor_verdict.get("proven_at")
            verdict["anchor_hash"] = \
                anchor_verdict.get("anchor_hash")
        verdict.update({
            k: anchor_verdict[k] for k in (
                "declared_match", "externality", "scope",
                "anchor_role", "prev_anchor_hash",
                "chain_status", "anchored_entry_count",
                "anchored_through_sequence", "anchor_source",
                "anchored_at", "findings")})
        if binding_context or (
                isinstance(index_anchor, dict)
                and index_anchor.get("schema")
                == ANCHOR_SCHEMA_V3):
            verdict.update({
                k: anchor_verdict[k] for k in (
                    "anchor_hash",
                    "declared_bound_plan_hash",
                    "declared_bound_audit_hash",
                    "binding_status",
                    "retention_discontinuity")})
        if expected_index_hash is not None and (
                not isinstance(index_anchor, dict)
                or index_anchor.get("index_hash")
                != expected_index_hash):
            blocked.append(
                "index_anchor_disagreement"
                if role == "current" else
                f"{role}_index_anchor_disagreement")
            verdict["declared_match"] = False
            verdict["scope"] = "none"
            verdict["anchored"] = False
            if str(verdict.get("externality", "")).startswith(
                    "proven_"):
                verdict["externality"] = \
                    "declared_not_proven"
        elif not anchor_verdict["declared_match"]:
            blocked += [
                f if role == "current" else f"{role}:{f}"
                for f in anchor_verdict["findings"]] or [
                "index_anchor_mismatch"
                if role == "current" else
                f"{role}_index_anchor_mismatch"]
    elif prev_index_anchor is not None:
        # A predecessor presented without its anchor: the
        # chain input is never silently dropped.
        blocked.append(
            "index_anchor_prev_without_anchor"
            if role == "current" else
            f"{role}_index_anchor_prev_without_anchor")
        verdict["findings"] = list(blocked)
        return verdict, blocked, owed
    elif binding_context and role in ("audit", "retention"):
        # Hash-only in a bound slot: a bare index hash
        # binds no plan/audit/discontinuity and must not
        # discharge the role owed where binding is in
        # play.
        blocked.append(
            f"{role}:index_anchor_retention_binding_"
            "unbound_hash_only")
        verdict["findings"] = [
            "index_anchor_retention_binding_"
            "unbound_hash_only"]
        verdict["anchor_hash"] = None
        verdict["declared_bound_plan_hash"] = None
        verdict["declared_bound_audit_hash"] = None
        verdict["binding_status"] = "unbound"
        verdict["retention_discontinuity"] = None
        return verdict, sorted(set(blocked)), owed
    else:
        # Expected hash only: exact agreement or mismatch.
        try:
            entries = verified_index_entries(index, now=now)
        except (ValueError, TypeError):
            entries = None
        if entries is None:
            blocked.append(
                "index_anchor_index_unverifiable"
                if role == "current" else
                f"{role}_index_anchor_index_unverifiable")
        elif index.get("index_hash") != expected_index_hash:
            blocked.append(
                "index_anchor_mismatch"
                if role == "current" else
                f"{role}_index_anchor_mismatch")
        else:
            verdict.update({
                "declared_match": True,
                "externality": "declared_not_proven",
                "scope": "exact", "anchor_role": role,
                "chain_status": "genesis",
                "anchored_entry_count": len(entries),
                "anchored_through_sequence":
                    len(entries) - 1 if entries else None,
                "anchor_source": "operator_record"
                if role == "current"
                else "declared_hash_only"})
    if verdict["declared_match"]:
        entry_count = index.get("entry_count") \
            if isinstance(index, dict) else None
        if isinstance(entry_count, int) \
                and verdict["anchored_entry_count"] is not None:
            verdict["tail_unanchored_count"] = \
                entry_count - verdict["anchored_entry_count"]
        if verdict.get("anchored"):
            # Proven keeping discharges provenance; the
            # proof's own residual (revocation /
            # consistency) stays owed by name.
            proof_verdict = verdict.get("external_proof") \
                or {}
            owed += proof_verdict.get("owed") or []
        else:
            owed.append("external_anchor_provenance_owed")
        if index_anchor is None and role != "current":
            # Hash-only per-role input carries no role/
            # prev/source/time binding: named weaker.
            owed.append(
                f"external_{role}_anchor_record_owed")
        if isinstance(index_anchor, dict) and \
                index_anchor.get("schema") == ANCHOR_SCHEMA:
            owed.append("external_anchor_remint_v2_owed")
        if isinstance(index_anchor, dict) and \
                index_anchor.get("schema") \
                == ANCHOR_SCHEMA_V2 \
                and role in ("audit", "retention"):
            # Standalone unbound record in a bound slot:
            # declares, but the /3 bound remint is owed;
            # with context supplied it would have blocked.
            owed.append("external_anchor_remint_v3_owed")
        if verdict.get("binding_status") \
                == "declared_bound_unjudged":
            owed.append(
                "external_anchor_binding_context_owed")
        if verdict["scope"] == "prefix":
            owed.append(
                "external_index_anchor_refresh_owed"
                if role == "current" else
                f"external_{role}_index_anchor_refresh_owed")
        if verdict["chain_status"] == "unbound":
            owed.append(
                "external_anchor_chain_presentation_owed"
                if role == "current" else
                f"external_{role}_anchor_chain_"
                "presentation_owed")
    elif index is not None and not blocked:
        owed.append(
            "external_index_anchor_owed"
            if role == "current" else
            f"external_{role}_index_anchor_owed")
    if any("retention_binding_unbound" in finding
           for finding in blocked):
        owed.append("external_anchor_remint_v3_owed")
    verdict["findings"] = sorted(set(
        verdict["findings"] + blocked)) \
        if role == "current" else verdict["findings"]
    return verdict, sorted(set(blocked)), sorted(set(owed))


def _adjacency_consumer_check(proof, index, *, now):
    """None if the /2 proof's signed adjacency holds in
    ``index``; else the named refusal. The consumer
    re-derives adjacency from the presented index --
    binding hash/head/entry_count, endpoint entries at
    the signed sequences, and no intervening
    transition-environment entry (capture window or
    sequence), third generation, or generation-order
    flap vs rebound_at. The index is unkeyed: omission
    stays detectable only against an external anchor,
    named owed by the caller, never claimed here."""
    binding = proof_adjacency(proof)
    if binding is None:
        return "rebind_adjacency_binding_invalid"
    if index is None:
        return "rebind_adjacency_index_required_missing"
    try:
        entries = verified_index_entries(index, now=now)
    except ValueError:
        return "rebind_adjacency_index_unverifiable"
    exact = index.get("index_hash") \
        == binding["index_hash"] \
        and index.get("head_entry_hash") \
        == binding["head_entry_hash"] \
        and index.get("entry_count") \
        == binding["entry_count"]
    # Append-only growth: a presented index whose first
    # entry_count entries chain to the signed head is the
    # mint index extended, not swapped -- the hash chain
    # makes prefix identity exact. Prune/rebuild/relabel
    # breaks the prefix and mismatches by name; re-mint
    # against the rebuilt index (keys kept) is owed then.
    prefix = len(entries) >= binding["entry_count"] \
        and entries[binding["entry_count"] - 1][
            "entry_hash"] == binding["head_entry_hash"]
    if not exact and not prefix:
        return "rebind_adjacency_index_mismatch"
    demo = proof.get("schema") == DEMO_REBIND_SCHEMA_V2
    old_entry = entries[binding["old_sequence"]]
    new_entry = entries[binding["new_sequence"]]
    for entry, side in ((old_entry, "old"),
                        (new_entry, "new")):
        env = ("demo" if side == "old" else "real") \
            if demo else proof.get("environment")
        if entry.get("bundle_hash") \
                != proof.get(f"{side}_bundle_hash") \
                or entry.get("key_id") \
                != proof.get(f"{side}_key_id") \
                or entry.get("environment") != env \
                or entry.get("symbol") != proof.get("symbol") \
                or entry.get("login_hmac") \
                != proof.get(f"{side}_login_hmac") \
                or entry.get("server_hmac") \
                != proof.get(f"{side}_server_hmac") \
                or entry.get("status_at_capture") \
                == "inconsistent" \
                or entry.get("proof_level") \
                != "live_terminal" \
                or entry.get("source") != "live_terminal" \
                or not isinstance(
                    entry.get("manifest_hash"), str) \
                or not _HEX64.match(
                    entry["manifest_hash"]) \
                or not isinstance(
                    entry.get("receipt_hash"), str) \
                or not _HEX64.match(entry["receipt_hash"]):
            return "rebind_adjacency_index_mismatch"
    # Symbol-spec binding across the transition: the
    # proof binds the symbol name only, so a quoting-spec
    # change under the same name (digits 2 -> 3) across a
    # rotation was invisible to the adjacency consumer.
    # Legacy entries without the spec pair cannot prove
    # spec continuity and refuse by name; present spec
    # must be known, coherent, and equal either side.
    if "symbol_digits" not in old_entry \
            or "symbol_digits" not in new_entry:
        return "rebind_adjacency_symbol_spec_unbound"
    if not _spec_coherent(old_entry.get("symbol_digits"),
                          old_entry.get("symbol_point")) \
            or not _spec_coherent(
                new_entry.get("symbol_digits"),
                new_entry.get("symbol_point")) \
            or old_entry.get("symbol_digits") is None \
            or new_entry.get("symbol_digits") is None:
        return "rebind_adjacency_symbol_spec_unbound"
    if old_entry["symbol_digits"] \
            != new_entry["symbol_digits"] \
            or abs(old_entry["symbol_point"]
                   - new_entry["symbol_point"]) \
            > 1e-6 * new_entry["symbol_point"]:
        return "rebind_adjacency_symbol_spec_mismatch"
    # Binding-generation binding across the transition:
    # a spec-unbound generation (v2 or older, or legacy
    # entry stating none) either side cannot prove the
    # identity was spec-bound at capture.
    if old_entry.get("identity_binding_version") != 3 \
            or new_entry.get(
                "identity_binding_version") != 3 \
            or (_clean_binding_version(old_entry.get(
                    "demo_identity_binding_version"))
                in (0, 1, 2)) \
            or (_clean_binding_version(new_entry.get(
                    "demo_identity_binding_version"))
                in (0, 1, 2)):
        return "rebind_adjacency_identity_binding_unbound"
    old_captured = _parse_time(old_entry.get("captured_at"))
    new_captured = _parse_time(new_entry.get("captured_at"))
    rebound = _parse_time(proof.get("rebound_at"))
    if old_captured is None or new_captured is None \
            or rebound is None \
            or demo and not \
            old_captured < rebound < new_captured \
            or not demo and not \
            old_captured <= rebound <= new_captured:
        return "rebind_adjacency_index_mismatch"
    envs = {"demo", "real"} if demo \
        else {proof.get("environment")}
    for entry in entries:
        if entry["bundle_hash"] in (
                proof["old_bundle_hash"],
                proof["new_bundle_hash"]):
            continue
        captured = _parse_time(entry.get("captured_at"))
        in_window = captured is not None \
            and old_captured < captured < new_captured
        if captured is None:
            if entry.get("environment") in envs \
                    or entry.get("environment") is None:
                return "rebind_not_adjacent_in_index"
            continue
        if entry.get("environment") is None and in_window:
            return "rebind_not_adjacent_in_index"
        if entry.get("key_id") is None and (
                in_window
                or entry.get("environment") in envs):
            return "rebind_not_adjacent_in_index"
        if (in_window or entry.get("environment") in envs) \
                and ("symbol_digits" not in entry
                     or entry.get("symbol_digits") is None
                     or entry.get("symbol_point") is None
                     or not _spec_coherent(
                         entry.get("symbol_digits"),
                         entry.get("symbol_point"))):
            # Relevant intervening capture with unknown
            # spec could hide a spec flip-flop between
            # the endpoints.
            return "rebind_adjacency_symbol_spec_unbound"
        if (in_window or entry.get("environment") in envs) \
                and (entry.get("symbol_digits")
                     != old_entry.get("symbol_digits")
                     or abs(entry["symbol_point"]
                            - old_entry["symbol_point"])
                     > 1e-6 * old_entry["symbol_point"]):
            return "rebind_adjacency_symbol_spec_mismatch"
        # Binding generation is per-bundle, not a
        # continuity property: only intervening entries
        # judge it, never a later capture retroactively.
        if (in_window
                or binding["old_sequence"]
                < entry["sequence"]
                < binding["new_sequence"]) \
                and (entry.get(
                    "identity_binding_version") != 3
                     or _clean_binding_version(entry.get(
                         "demo_identity_binding_version"))
                     in (0, 1, 2)):
            return \
                "rebind_adjacency_identity_binding_unbound"
        if captured == rebound \
                or entry.get("key_id") \
                == proof["old_key_id"] \
                and captured > rebound \
                or entry.get("key_id") \
                == proof["new_key_id"] \
                and captured < rebound:
            return "rebind_not_adjacent_in_index"
        if in_window and entry.get("key_id") not in (
                proof["old_key_id"], proof["new_key_id"],
                None):
            return "rebind_not_adjacent_in_index"
        if entry.get("environment") not in envs:
            continue
        if in_window or captured in (
                old_captured, new_captured) or \
                binding["old_sequence"] \
                < entry["sequence"] \
                < binding["new_sequence"]:
            return "rebind_not_adjacent_in_index"
    return None


def gate_rebind_proofs(rebind_proofs, index, identity_keys,
                       *, now):
    """(gated_proofs, blocked, owed, notes).

    Consumer-checked adjacency, shared by every layer
    that judges a transition (archive, continuity,
    retention): a verified /2 proof is kept only when
    its signed adjacency re-derives from the presented
    matching index; otherwise it is excluded and blocks
    by name, never downgraded to /1. Verified /1 proofs
    block by name (no permanent opt-out). Unverified
    proofs pass through untouched -- they cover nothing
    anywhere and existing applicability findings judge
    them."""
    blocked, owed, notes = [], [], []
    if not isinstance(rebind_proofs, (list, tuple)):
        return rebind_proofs, blocked, owed, notes
    if not isinstance(identity_keys, dict):
        # A /2 claim with no key map to verify it against
        # is never silently ignored.
        kept = []
        for proof in rebind_proofs:
            if isinstance(proof, dict) \
                    and proof.get("schema") in (
                        REBIND_SCHEMA_V2,
                        DEMO_REBIND_SCHEMA_V2):
                blocked.append(
                    "rebind_adjacency_identity_keys_required")
                owed.append("matching_archive_index_owed")
            else:
                kept.append(proof)
        return kept, blocked, owed, notes
    gated = []
    for proof in rebind_proofs:
        if not isinstance(proof, dict) or not (
                verify_key_rebind_proof(proof, identity_keys)
                or verify_demo_key_rebind_proof(
                    proof, identity_keys)):
            gated.append(proof)
            continue
        if proof.get("schema") in (
                REBIND_SCHEMA, DEMO_REBIND_SCHEMA):
            # /1 carries no adjacency claim and minting
            # one stays possible without an index, so
            # owed-only would be a permanent opt-out from
            # consumer-checked adjacency. Fail-closed at
            # the consumer (v1-identity / legacy-receipt
            # precedent): excluded, blocked by name,
            # re-mint /2 against the kept index owed.
            # Per-proof HMAC verification and retired-
            # generation expiry still judge /1 honestly.
            blocked.append(
                "rebind_adjacency_unbound_not_actionable")
            owed.append("rebind_adjacency_remint_owed")
            continue
        refusal = _adjacency_consumer_check(
            proof, index, now=now)
        if refusal is None:
            notes.append(
                "rebind_adjacency_consumer_checked")
            owed.append("external_index_anchor_owed")
            gated.append(proof)
        else:
            blocked.append(refusal)
            owed.append("matching_archive_index_owed")
    return gated, blocked, owed, notes


def audit_archive(bundles, *, index=None, now=None,
                  identity_key=None, identity_keys=None,
                  rebind_proofs=None, expected_symbol=None,
                  expected_symbol_digits=None,
                  expected_symbol_point=None,
                  max_gap_seconds=None, max_retention_seconds=None,
                  require_index=False, require_live_demo=False,
                  require_snapshot_recompute=False,
                  bundle_paths=None,
                  max_demo_age_seconds=MAX_DEMO_AGE_SECONDS,
                  allow_demo_identity_change=False,
                  expected_index_hash=None,
                  index_anchor=None,
                  prev_index_anchor=None,
                  external_proof=None,
                  external_trust=None) -> dict:
    """Audit a kept archive of terminal snapshot bundles.

    Read-only.  ``max_gap_seconds`` / ``max_retention_seconds``
    are caller-declared bounds; exceeding one blocks by name and
    deletes nothing.  ``require_snapshot_recompute`` demands
    every complete bundle carry its private snapshot and verify
    by recomputation (identity key required for that scope).
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    max_gap_seconds = _strict_positive_int(
        max_gap_seconds, "max_gap_seconds")
    max_retention_seconds = _strict_positive_int(
        max_retention_seconds, "max_retention_seconds")
    max_demo_age_seconds = _strict_positive_int(
        max_demo_age_seconds, "max_demo_age_seconds") \
        or MAX_DEMO_AGE_SECONDS
    if expected_symbol_digits is not None and \
            _clean_digits(expected_symbol_digits) \
            != expected_symbol_digits:
        raise ValueError(
            "expected_symbol_digits_out_of_range")
    if expected_symbol_point is not None and \
            _clean_point(expected_symbol_point) \
            != expected_symbol_point:
        raise ValueError(
            "expected_symbol_point_not_positive")
    if (expected_symbol_digits is None) != \
            (expected_symbol_point is None):
        raise ValueError(
            "expected_symbol_spec_pair_required")
    if expected_symbol_digits is not None and \
            not _spec_coherent(expected_symbol_digits,
                               float(expected_symbol_point)):
        raise ValueError("expected_symbol_spec_incoherent")
    inconsistent: list[str] = []
    blocked: list[str] = []
    notes: list[str] = []
    owed: list[str] = []
    if not isinstance(bundles, (list, tuple)):
        bundles = []
        blocked.append("archive_not_list")
    bundles = list(bundles)
    declared_bundle_count = len(bundles)
    too_large = len(bundles) > MAX_ARCHIVE_BUNDLES
    if too_large:
        # Cap before verification: an oversized archive is
        # refused by name, never partially verified as complete.
        blocked.append(
            f"archive_too_large:{len(bundles)}>{MAX_ARCHIVE_BUNDLES}")
        bundles = []
    if not bundles and not too_large:
        blocked.append("archive_empty")
    if bundle_paths is not None \
            and len(bundle_paths) != declared_bundle_count:
        blocked.append("bundle_paths_not_parallel_to_bundles")
        bundle_paths = None

    _all_rebind_proofs = rebind_proofs
    rebind_proofs, _gate_blocked, _gate_owed, \
        _gate_notes = gate_rebind_proofs(
            rebind_proofs, index, identity_keys, now=now)
    blocked += _gate_blocked
    owed += _gate_owed
    notes += _gate_notes
    records = _verify_all(
        bundles, identity_key=identity_key,
        identity_keys=identity_keys,
        rebind_proofs=rebind_proofs, audit_now=now,
        bundle_paths=bundle_paths,
        max_demo_age_seconds=max_demo_age_seconds,
        allow_demo_identity_change=allow_demo_identity_change)
    for record in records:
        if record.get("bundle_path_supplied") \
                and record.get("bundle_path") is None:
            blocked.append(
                f"entry_{record['sequence']}"
                ":bundle_path_unbound_redacted")
        path = record.get("bundle_path")
        if isinstance(path, str) and path.startswith("external:"):
            notes.append(
                f"explicit_bundle_outside_archive:{path}")
    # Keyless archive audit is never complete when bundles
    # carry identity HMACs: receipt/identity/binding HMACs
    # are unverified, so a rehashed forgery would read
    # complete. Blocked by name, owed the key.
    if identity_key is None and any(
            r.get("login_hmac") or r.get("server_hmac")
            or r.get("key_id") for r in records):
        blocked.append("archive_identity_key_required")
        owed.append("identity_key_owed")
    # v1/v2/legacy binding decision (fail-closed at archive):
    # per-bundle verify dual-accepts v1/unbound identity as
    # owed for historical verification, but an archive --
    # and therefore continuity/health/alert above it --
    # never completes on transplant-shaped identity that
    # does not bind source/capture/receipt. Retention
    # already blocked prune on these shapes; archive now
    # names the same consequence so status/ok consumers
    # cannot launder owed-only identity into complete.
    if any(isinstance(r.get("manifest"), dict)
           and r["manifest"].get("identity_binding_hmac")
           is None
           and (r.get("login_hmac") or r.get("key_id"))
           for r in records):
        blocked.append(
            "identity_binding_unbound_legacy_not_actionable")
        owed.append("identity_binding_rebind_owed")
    if any("identity_binding_v1_"
           "source_capture_receipt_unbound"
           in (r.get("verdict", {}).get("owed") or [])
           or r.get("verdict", {}).get(
               "identity_binding_version") == 1
           for r in records):
        blocked.append("identity_binding_v1_not_actionable")
        owed.append("identity_binding_rebind_owed")
    if any("identity_binding_v2_"
           "symbol_spec_unbound"
           in (r.get("verdict", {}).get("owed") or [])
           or r.get("verdict", {}).get(
               "identity_binding_version") == 2
           for r in records):
        # v2 binds capture but not quoting spec: same-name
        # digits/point transplant shape, never complete.
        blocked.append("identity_binding_v2_not_actionable")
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
    # All-prev-generation archive never completes: labelled
    # bundles exist but none carries the active generation,
    # so the archive proves only retired-key history (even
    # captured before rebound_at). A current-generation
    # capture is owed; historical verification stays
    # available per bundle, never as a complete archive.
    _active_raw, _ = identity_key_bytes(identity_key) \
        if identity_key is not None else (None, None)
    _active_kid = identity_key_id(_active_raw) \
        if _active_raw is not None else None
    _labelled_kids = {r["key_id"] for r in records
                      if r.get("key_id")}
    if _active_kid is not None and _labelled_kids \
            and _active_kid not in _labelled_kids:
        blocked.append("archive_no_active_generation_bundle")
        owed.append("active_generation_capture_owed")
    # Latest-record gate (stronger than any-active): an
    # archive that once reached the active generation but
    # whose latest labelled record in an environment fell
    # back to a retired generation (flap new -> old, or a
    # demo left behind at rotation while real moved on)
    # proves stale current evidence for that environment,
    # even if a rebind proof covers the forward transition.
    # Records are capture-ordered; unparseable captures sort
    # last and already block by name, so they still count
    # as latest rather than being skipped past. Where an
    # environment has live-terminal records, latest is
    # judged among those: a rehearsal/fake record under
    # the active key cannot mask a stale live flap. A
    # same-instant tie across generations blocks (hash
    # order is not chronology), and an unlabelled latest
    # record in any environment blocks by its own name
    # once labelled generations exist anywhere.
    if _active_kid is not None and _labelled_kids:
        _by_env = {}
        for _r in records:
            _by_env.setdefault(
                _r.get("environment") or "unknown",
                []).append(_r)
        for _env in sorted(_by_env):
            _scoped = _by_env[_env]
            _labelled = [_r for _r in _scoped
                         if _r.get("key_id")]
            if _scoped and not _scoped[-1].get("key_id"):
                blocked.append(
                    "archive_latest_record_generation_"
                    f"unknown:{_env}")
                owed.append(
                    "active_generation_capture_owed")
            if not _labelled \
                    or _active_kid not in _labelled_kids:
                continue
            _live = [_r for _r in _labelled
                     if _r.get("proof_level")
                     == "live_terminal"]
            _pool = _live or _labelled
            # A relabelled clone (active key_id label, bumped
            # capture, rehashed checksums) verifies
            # inconsistent on the binding HMACs; it must not
            # clear the latest-record naming by becoming
            # latest.  Inconsistent-verdict records never
            # count as latest current evidence.
            _consistent_pool = [
                _r for _r in _pool
                if (_r.get("verdict") or {}).get("status")
                != "inconsistent"]
            if _consistent_pool:
                _pool = _consistent_pool
            _latest = _pool[-1]
            _tied_kids = {
                _r["key_id"] for _r in _pool
                if _r.get("captured") is not None
                and _latest.get("captured") is not None
                and _r["captured"] == _latest["captured"]}
            if _latest["key_id"] != _active_kid \
                    or len(_tied_kids) > 1:
                blocked.append(
                    "archive_latest_record_not_active_"
                    f"generation:{_env}")
                owed.append(
                    "active_generation_capture_owed")
    input_times = [r["captured"] for r in
                   sorted(records, key=lambda r: r["position"])
                   if r["captured"] is not None]
    if input_times != sorted(input_times):
        notes.append("input_not_chronological_sorted_for_audit")

    # Per-bundle verdicts at capture + archive chronology.
    first_real = None
    preceding_demo = None
    demo_satisfied = True
    for record in records:
        verdict = record["verdict"]
        label = f"entry_{record['sequence']}"
        for finding in verdict.get("inconsistent_findings", []):
            inconsistent.append(f"{label}:{finding}")
        for finding in verdict.get("blocked_findings", []):
            blocked.append(f"{label}:{finding}")
        if record["captured"] is None:
            blocked.append(f"{label}:captured_at_unparseable")
        elif (record["captured"] - now).total_seconds() > 60:
            inconsistent.append(f"{label}:captured_in_future")
        if verdict["status"] == "complete" \
                and record["proof_level"] == "live_terminal" \
                and record["environment"] == "demo" \
                and preceding_demo is None:
            preceding_demo = record
        if record["proof_level"] == "live_terminal" \
                and record["environment"] == "real":
            if first_real is None:
                first_real = record
                demo_satisfied = \
                    record["demo_used_sequence"] is not None
                if not demo_satisfied:
                    if preceding_demo is not None:
                        blocked.append(
                            "demo_not_strictly_before_first_real")
                    else:
                        blocked.append(
                            "demo_before_first_real_missing")
            elif record["demo_used_sequence"] is None:
                blocked.append(
                    f"{label}:demo_before_real_missing")
        for reason in record.get("demo_binding_reasons", []):
            blocked.append(f"{label}:{reason}")
        if record.get("demo_identity_change_declared"):
            notes.append(
                f"{label}:demo_identity_change_declared_by_caller")
        if require_snapshot_recompute \
                and verdict["status"] == "complete" \
                and verdict.get("proof_scope") \
                != "snapshot_recomputed":
            blocked.append(f"{label}:snapshot_recompute_required")
        for item in verdict.get("owed", []):
            if item == "active_generation_demo_capture_owed" \
                    and _active_kid is not None and any(
                        r.get("environment") == "demo"
                        and r.get("proof_level")
                        == "live_terminal"
                        and r.get("key_id") == _active_kid
                        for r in records) and not any(
                        f == "archive_latest_record_not_"
                        "active_generation:demo"
                        for f in blocked):
                # Demo re-captured under the active
                # generation: the real bundle's stale owed
                # is discharged, named as a note so cleared
                # is distinguishable from still-owed.
                notes.append(
                    f"{label}:active_generation_demo_"
                    "recapture_discharges_owed")
            elif item == "demo_bundle_reverify_owed" \
                    and record["demo_used_sequence"] is not None:
                # The archive re-verified that demo at its own
                # capture and supplied the bundle itself.
                notes.append(
                    f"{label}:demo_reverified_at_capture_by_archive")
            elif item not in ("host_live_capture_owed",):
                owed.append(item)
    if first_real is None:
        demo_satisfied = True
    has_live_demo = any(
        r["verdict"]["status"] == "complete"
        and r["proof_level"] == "live_terminal"
        and r["environment"] == "demo" for r in records)
    has_live = any(r["proof_level"] == "live_terminal"
                   and r["verdict"]["status"] == "complete"
                   for r in records)
    if not has_live:
        owed.append("host_live_capture_owed")
    owed.append("capture_authenticity_owed")
    if require_live_demo and not has_live_demo:
        blocked.append("live_demo_required_missing")
    if any(r["has_snapshot"] for r in records):
        owed.append("private_snapshot_storage_owed")

    # Duplicates and hash collisions.
    for field, kind in (("bundle_hash", "duplicate"),
                        ("manifest_hash", "collision"),
                        ("receipt_hash", "collision")):
        seen = {}
        for record in records:
            value = record["verdict"].get(field)
            if not isinstance(value, str):
                continue
            if value in seen:
                other = seen[value]
                if kind == "duplicate":
                    blocked.append(
                        f"duplicate_bundle_in_archive:"
                        f"entry_{other['sequence']}"
                        f"+entry_{record['sequence']}")
                elif other["verdict"].get("bundle_hash") \
                        != record["verdict"].get("bundle_hash"):
                    inconsistent.append(
                        f"{field}_collision:"
                        f"entry_{other['sequence']}"
                        f"+entry_{record['sequence']}")
            else:
                seen[value] = record

    # Continuity: identity within an environment, symbol overall.
    # One rebind proof covers at most one transition in the
    # whole audit, across environments: replay refuses.
    _used_rebind_proofs = set()
    continuity = {}
    for environment in sorted({r["environment"] for r in records
                               if isinstance(r["environment"], str)}):
        scoped = [r for r in records
                  if r["environment"] == environment]
        logins = {r["login_hmac"] for r in scoped if r["login_hmac"]}
        servers = {r["server_hmac"] for r in scoped
                   if r["server_hmac"]}
        generations = sorted({r["key_id"] for r in scoped
                              if r.get("key_id")})
        unlabelled = sum(1 for r in scoped
                         if not r.get("key_id"))
        continuity[environment] = {
            "bundles": len(scoped),
            "distinct_login_hmacs": len(logins),
            "distinct_server_hmacs": len(servers),
            "key_ids": generations,
            "distinct_key_ids": len(generations),
            "unlabelled_key_id_bundles": unlabelled}
        # Identity HMACs are generation-scoped: rotation
        # changes every HMAC without changing the account.
        # Drift is judged within a generation; spanning
        # generations (or mixing unlabelled) blocks by its
        # own name, never as identity change.
        if len(generations) > 1:
            # Accepted only if every adjacent generation
            # transition in capture order is covered by a
            # valid dual-signed rebind proof matching the
            # identity HMACs either side.
            _covered = True
            _prev = None
            for _r in scoped:
                if not _r.get("key_id"):
                    continue
                if _prev is not None \
                        and _r["key_id"] != _prev["key_id"] \
                        and not rebind_covers(
                            rebind_proofs, identity_keys,
                            environment=environment,
                            old_key_id=_prev["key_id"],
                            new_key_id=_r["key_id"],
                            old_login_hmac=_prev["login_hmac"],
                            old_server_hmac=_prev["server_hmac"],
                            new_login_hmac=_r["login_hmac"],
                            new_server_hmac=_r["server_hmac"],
                            symbol=_prev.get("symbol")
                            if _prev.get("symbol")
                            == _r.get("symbol") else None,
                            old_symbol_digits=_prev.get(
                                "symbol_digits"),
                            old_symbol_point=_prev.get(
                                "symbol_point"),
                            new_symbol_digits=_r.get(
                                "symbol_digits"),
                            new_symbol_point=_r.get(
                                "symbol_point"),
                            old_bundle_hash=_prev["verdict"]
                            .get("bundle_hash"),
                            new_bundle_hash=_r["verdict"]
                            .get("bundle_hash"),
                            old_captured=_prev.get("captured"),
                            new_captured=_r.get("captured"),
                            used=_used_rebind_proofs):
                    _covered = False
                _prev = _r
            if _covered:
                notes.append(
                    "identity_key_rotation_rebind_attested:"
                    f"{environment}")
                owed.append(
                    "capture_authenticity_owed")
            else:
                blocked.append(
                    "identity_key_generation_changed_in_archive:"
                    f"{environment}")
        if generations and unlabelled:
            blocked.append(
                "identity_key_generation_unknown_in_archive:"
                f"{environment}")
        for field in ("login_hmac", "server_hmac"):
            by_hmac = {}
            for r in scoped:
                if r[field] and r.get("key_id"):
                    by_hmac.setdefault(
                        r[field], set()).add(r["key_id"])
            if any(len(g) > 1 for g in by_hmac.values()):
                # Same HMAC under two generations is
                # transplanted/forged-shaped: rotation
                # rewrites every identity HMAC.
                inconsistent.append(
                    "identity_hmac_transplanted_across_"
                    f"generations:{environment}:{field}")
        for generation in generations or [None]:
            gen = [r for r in scoped
                   if r.get("key_id") == generation]
            if len({r["login_hmac"] for r in gen
                    if r["login_hmac"]}) > 1:
                blocked.append(
                    "account_identity_changed_in_archive:"
                    f"{environment}")
            if len({r["server_hmac"] for r in gen
                    if r["server_hmac"]}) > 1:
                blocked.append(
                    "server_identity_changed_in_archive:"
                    f"{environment}")
    # Retired generation expiry: a valid rebind proof
    # retires its old generation at rebound_at. Old-gen
    # bundles captured after that are fresh mints under a
    # retired key, never complete rotation evidence.
    # Expiry judges the dual-signed rebound_at itself,
    # independent of adjacency gating: a /2 excluded for
    # index mismatch still retires its old generation.
    if isinstance(_all_rebind_proofs, (list, tuple)) \
            and isinstance(identity_keys, dict):
        for proof in _all_rebind_proofs:
            if not isinstance(proof, dict) or not (
                    verify_key_rebind_proof(
                        proof, identity_keys)
                    or verify_demo_key_rebind_proof(
                        proof, identity_keys)):
                continue
            _rebound = _parse_time(proof.get("rebound_at"))
            if _rebound is None:
                continue
            for record in records:
                if record.get("key_id") == proof.get(
                        "old_key_id") \
                        and record.get("captured") is not None \
                        and record["captured"] > _rebound:
                    blocked.append(
                        "prev_generation_captured_after_rebind:"
                        f"entry_{record['sequence']}")
    symbols = sorted({base for base in
                      (_symbol_base(r["symbol"]) for r in records)
                      if base})
    if len(symbols) > 1:
        blocked.append("symbol_changed_in_archive:"
                       + ",".join(symbols))
    if expected_symbol is not None:
        expected_base = _symbol_base(expected_symbol)
        for record in records:
            if _symbol_base(record["symbol"]) != expected_base:
                blocked.append(
                    f"entry_{record['sequence']}"
                    ":symbol_mismatch_expected")
    # Symbol-spec continuity, judged per base instrument:
    # a quoting-spec change under one exact name (XAUUSD
    # digits 2/point 0.01 -> digits 3/point 0.001, a 10x
    # friction repricing) or laundered through a variant
    # spelling (XAUUSD -> XAUUSD.m at digits 3, which the
    # variant-allow policy would otherwise downgrade to a
    # warning) is not the same instrument spec. Distinct
    # known specs for one base block; any unknown spec in
    # a named record blocks by name, whatever its
    # neighbours (drift could hide in the spec-less
    # capture; owed-only would be a permanent opt-out).
    # XAUUSDm is a different base and blocks as a symbol
    # change above, by design.
    _specs_by_base = {}
    _unknown_spec_bases = set()
    for record in records:
        if not record.get("symbol"):
            continue
        base = _symbol_base(record["symbol"])
        if record.get("symbol_digits") is None \
                or record.get("symbol_point") is None:
            _unknown_spec_bases.add(base)
        else:
            _specs_by_base.setdefault(base, set()).add(
                (record["symbol_digits"],
                 record["symbol_point"]))
    symbol_specs = [
        {"symbol_base": base, "symbol_digits": digits,
         "symbol_point": point}
        for base in sorted(_specs_by_base)
        for digits, point in sorted(_specs_by_base[base])]
    for base in sorted(_specs_by_base):
        if len(_specs_by_base[base]) > 1:
            blocked.append(
                f"symbol_spec_changed_in_archive:{base}")
    for base in sorted(_unknown_spec_bases):
        blocked.append(
            f"symbol_spec_unknown_in_archive:{base}")
        owed.append("symbol_spec_owed")
    if expected_symbol_digits is not None:
        for record in records:
            if record.get("symbol_digits") \
                    != expected_symbol_digits \
                    or record.get("symbol_point") is None \
                    or abs(record["symbol_point"]
                           - float(expected_symbol_point)) \
                    > 1e-6 * float(expected_symbol_point):
                blocked.append(
                    f"entry_{record['sequence']}"
                    ":symbol_spec_mismatch_expected")

    # Gaps and retention (declared bounds; nothing deleted).
    timed = [r for r in records if r["captured"] is not None]
    gaps = []
    for earlier, later in zip(timed, timed[1:]):
        gap = int((later["captured"] - earlier["captured"])
                  .total_seconds())
        gaps.append(gap)
        if max_gap_seconds is not None and gap > max_gap_seconds:
            blocked.append(
                f"capture_gap_exceeded:entry_{earlier['sequence']}"
                f"->entry_{later['sequence']}:{gap}s")
    if max_retention_seconds is not None:
        for record in timed:
            age = int((now - record["captured"]).total_seconds())
            if age > max_retention_seconds:
                blocked.append(
                    f"retention_exceeded:entry_{record['sequence']}"
                    f":{age}s")

    index_inconsistent, index_blocked, index_summary = \
        _audit_index(index, records, now)
    inconsistent += index_inconsistent
    blocked += index_blocked
    owed += index_summary.pop("owed", [])
    # External anchor: operator presents either the
    # externally recorded index_hash or the anchor record
    # retrieved from that external place. Externality is
    # operator-asserted (a hash computed from the presented
    # index and handed back is indistinguishable -- same
    # bound as every expected-hash check); what the audit
    # proves is exact/prefix agreement, and only then is
    # the anchor owed discharged. A mismatch blocks by
    # name; it never silently degrades to unanchored.
    anchor_verdict, _anchor_blocked, _anchor_owed = \
        judge_role_anchor(
            index, role="current",
            expected_index_hash=expected_index_hash,
            index_anchor=index_anchor,
            prev_index_anchor=prev_index_anchor,
            external_proof=external_proof,
            external_trust=external_trust, now=now)
    blocked += _anchor_blocked
    if anchor_verdict["declared_match"] \
            and index_inconsistent:
        # Anchor agreement with an index that disagrees
        # with the bundles anchors nothing usable.
        blocked.append("index_anchor_index_inconsistent")
        anchor_verdict = dict(anchor_verdict,
                              declared_match=False,
                              scope="none", anchored=False)
    if index is None:
        if require_index:
            blocked.append("archive_index_required_missing")
        else:
            owed.append("archive_index_owed")
    elif anchor_verdict["declared_match"]:
        # Declared match is progress, not proof: the
        # presenter could have computed the hash from a
        # forged index. Owed becomes provenance, health
        # stays degraded, anchored stays False until a
        # verifiable external proof exists.
        notes.append(
            "index_anchor_externality_proven:"
            + anchor_verdict["externality"] + ":"
            + anchor_verdict["scope"]
            if anchor_verdict.get("anchored") else
            "index_anchor_declared_match_externality_"
            "not_proven:" + anchor_verdict["scope"])
        owed += _anchor_owed
    else:
        owed.append("external_index_anchor_owed")
        notes.append("index_created_at_self_declared_no_anchor")
    if anchor_verdict["declared_match"]:
        owed = [item for item in owed
                if item != "external_index_anchor_owed"]

    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
    if inconsistent:
        demo_satisfied = False
    if inconsistent:
        status = "inconsistent"
    elif blocked:
        status = "blocked"
    else:
        status = "complete"
    captured_times = [r["captured"] for r in timed]
    entries = []
    for record in records:
        age = int((now - record["captured"]).total_seconds()) \
            if record["captured"] is not None else None
        entries.append({
            "sequence": record["sequence"],
            "captured_at": _iso(record["captured"]),
            "environment": record["environment"],
            "proof_level": record["proof_level"],
            "symbol": record["symbol"],
            "symbol_digits": record.get("symbol_digits"),
            "symbol_point": record.get("symbol_point"),
            "status_at_capture": record["verdict"]["status"],
            "proof_scope": record["verdict"].get("proof_scope"),
            "key_id": record.get("key_id"),
            "bundle_hash": record["verdict"].get("bundle_hash"),
            "bundle_path": record.get("bundle_path"),
            "has_snapshot": record["has_snapshot"],
            "age_seconds_at_audit": age,
            "expired_at_audit": age is not None
            and age > MAX_AGE_SECONDS,
            "findings": record["verdict"].get("findings", []),
        })
    verdict = {
        "schema": SCHEMA,
        "status": status,
        "ok": status == "complete",
        "audited_at": _iso(now),
        "bundle_count": declared_bundle_count,
        "complete_at_capture": sum(
            1 for r in records
            if r["verdict"]["status"] == "complete"),
        "blocked_at_capture": sum(
            1 for r in records
            if r["verdict"]["status"] == "blocked"),
        "inconsistent_at_capture": sum(
            1 for r in records
            if r["verdict"]["status"] == "inconsistent"),
        "environments": {env: continuity[env]["bundles"]
                         for env in sorted(continuity)},
        "proof_levels": {
            proof: sum(1 for r in records
                       if r["proof_level"] == proof)
            for proof in sorted({r["proof_level"] for r in records
                                 if isinstance(r["proof_level"],
                                               str)})},
        "first_captured_at": _iso(min(captured_times))
        if captured_times else None,
        "last_captured_at": _iso(max(captured_times))
        if captured_times else None,
        "max_capture_gap_seconds": max(gaps) if gaps else None,
        "fresh_at_audit": sum(
            1 for e in entries if e["expired_at_audit"] is False),
        "expired_at_audit": sum(
            1 for e in entries if e["expired_at_audit"] is True),
        "demo_first": {
            "required": first_real is not None,
            "satisfied": demo_satisfied,
            "first_real_sequence": first_real["sequence"]
            if first_real is not None else None,
            "preceding_demo_sequence":
                first_real["demo_used_sequence"]
                if first_real is not None else None,
            "scope": (
                "demo_reverified_rebind_attested_by_archive"
                if first_real is not None and demo_satisfied
                and first_real.get("demo_rebind_attested")
                else "demo_reverified_at_capture_by_archive"
                if first_real is not None and demo_satisfied
                else ("not_required" if first_real is None
                      else "missing")),
            "max_demo_age_seconds": max_demo_age_seconds,
            "demo_age_seconds": first_real["demo_age_seconds"]
            if first_real is not None else None,
            "demo_bundle_hash": first_real.get(
                "demo_bundle_hash")
            if first_real is not None else None,
            "demo_captured_at": first_real.get(
                "demo_captured_at")
            if first_real is not None else None,
            "demo_identity_binding_version": first_real.get(
                "demo_identity_binding_version")
            if first_real is not None else None,
            "binding": (
                "symbol+symbol_spec+demo_rebind_attested"
                "+declared_identity_change"
                if first_real is not None
                and first_real.get("demo_rebind_attested")
                else "symbol+symbol_spec+server_hmac+login_hmac"
                if not allow_demo_identity_change
                else "symbol+symbol_spec+declared_identity_change"),
        },
        "index_anchor": (
            {
                "anchored": False,
                "bound": "index created_at is self-declared; "
                         "without an external anchor a "
                         "re-hashed index can backdate it to "
                         "any time at/after the last capture",
            } if expected_index_hash is None
            and index_anchor is None
            and prev_index_anchor is None
            and external_proof is None
            and external_trust is None else {
                "anchored": bool(
                    anchor_verdict.get("anchored")),
                "declared_match":
                    anchor_verdict["declared_match"],
                "externality": anchor_verdict["externality"],
                "scope": anchor_verdict["scope"],
                "anchored_entry_count":
                    anchor_verdict["anchored_entry_count"],
                "anchored_through_sequence":
                    anchor_verdict[
                        "anchored_through_sequence"],
                "tail_unanchored_count": (
                    index_summary["entry_count"]
                    - anchor_verdict["anchored_entry_count"]
                    if anchor_verdict["declared_match"]
                    and index_summary.get("entry_count")
                    is not None else None),
                "anchor_source":
                    anchor_verdict["anchor_source"],
                "anchored_at": anchor_verdict["anchored_at"],
                "role": anchor_verdict["role"],
                "anchor_role": anchor_verdict["anchor_role"],
                "prev_anchor_hash":
                    anchor_verdict["prev_anchor_hash"],
                "chain_status": anchor_verdict["chain_status"],
                "expected_index_hash": expected_index_hash,
                "actual_index_hash":
                    index_summary.get("index_hash"),
                **({
                    "anchor_hash":
                        anchor_verdict.get("anchor_hash"),
                    "proven_at":
                        anchor_verdict.get("proven_at"),
                    "external_proof":
                        anchor_verdict.get(
                            "external_proof")}
                   if external_proof is not None
                   or external_trust is not None else {}),
                "bound": (
                    "external proof verified against "
                    "operator-pinned trust: anchor_hash "
                    "existed by proven_at; capture "
                    "authenticity still unproven"
                    if anchor_verdict.get("anchored") else
                    "declared match proves the "
                    "presented index equals a hash/"
                    "record the caller supplied; it "
                    "does not prove external keeping. "
                    "created_at remains self-declared; "
                    "anchored stays false until "
                    "verifiable external proof"),
            }),
        "continuity": continuity,
        "symbols": symbols,
        "symbol_specs": symbol_specs,
        "index": index_summary,
        "entries": entries,
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "notes": sorted(set(notes)),
        "owed": sorted(set(owed)),
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
        "sent": False,
        "external_send": False,
        "deleted": False,
    }
    verdict["verdict_hash"] = _hash(verdict)
    return verdict
