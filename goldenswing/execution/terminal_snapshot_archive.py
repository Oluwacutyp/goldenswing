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
  hash collisions, per-environment login/server HMAC continuity,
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
``promotion_authorized`` are always False.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone

from goldenswing.execution.terminal_evidence import MAX_AGE_SECONDS
from goldenswing.execution.terminal_snapshot_runbook import (
    verify_bundle)

SCHEMA = "goldenswing-terminal-snapshot-archive-audit/1"
INDEX_SCHEMA = "goldenswing-terminal-snapshot-archive-index/1"
MAX_ARCHIVE_BUNDLES = 1000
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_INDEX_KEYS = {
    "schema", "created_at", "entry_count", "first_captured_at",
    "last_captured_at", "entries", "head_entry_hash",
    "index_hash", "honesty_bound", "live_allowed",
    "promotion_authorized"}
_ENTRY_KEYS = {
    "sequence", "captured_at", "environment", "proof_level",
    "source", "symbol", "bundle_hash", "manifest_hash",
    "receipt_hash", "snapshot_hash", "has_snapshot",
    "status_at_capture", "prev_entry_hash", "entry_hash"}
_SECRET_KEY_PARTS = ("password", "passwd", "secret", "token",
                     "api_key", "apikey", "credential",
                     "private_key")
_HONESTY = ("Consistency at capture, chronology, continuity "
            "and index agreement only; unkeyed hashes and "
            "self-declared source cannot prove capture "
            "authenticity. Live proof is the host run, demo "
            "first, bundles kept.")


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)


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


def _strict_positive_int(value, name):
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) \
            or value <= 0:
        raise ValueError(f"{name} must be a positive int or None")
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


def _verify_all(bundles, *, identity_key, audit_now):
    """Verify each bundle at its capture time, in capture order.

    A real live bundle is verified with the hash of the earliest
    preceding demo bundle that itself verified complete-live at
    its capture; the archive layer, not the hash, carries the
    demo re-verification, and the audit verdict says so.
    """
    staged = []
    for position, bundle in enumerate(bundles):
        manifest = _manifest(bundle)
        captured = _parse_time(manifest.get("captured_at"))
        staged.append({"position": position, "bundle": bundle,
                       "manifest": manifest, "captured": captured})
    staged.sort(key=lambda r: (
        r["captured"] is None,
        r["captured"] or audit_now,
        str(r["manifest"].get("manifest_hash") or ""),
        r["position"]))
    records = []
    demo = None  # earliest complete live demo record so far
    for sequence, record in enumerate(staged):
        manifest = record["manifest"]
        account = manifest.get("account") \
            if isinstance(manifest.get("account"), dict) else {}
        terminal = manifest.get("terminal") \
            if isinstance(manifest.get("terminal"), dict) else {}
        symbol_obj = manifest.get("symbol") \
            if isinstance(manifest.get("symbol"), dict) else {}
        environment = account.get("environment")
        proof = manifest.get("proof_level")
        verify_now = record["captured"] or audit_now
        demo_hash = None
        demo_used = None
        if proof == "live_terminal" and environment == "real" \
                and demo is not None \
                and record["captured"] is not None \
                and demo["captured"] is not None \
                and demo["captured"] < record["captured"] \
                and demo["verdict"]["bundle_hash"] \
                != manifest.get("manifest_hash"):
            demo_hash = demo["verdict"]["bundle_hash"]
            demo_used = demo
        try:
            verdict = verify_bundle(
                record["bundle"], now=verify_now,
                identity_key=identity_key,
                demo_proof_hash=demo_hash)
        except (TypeError, ValueError, KeyError,
                AttributeError) as exc:
            verdict = {
                "status": "inconsistent", "ok": False,
                "proof_level": proof if isinstance(proof, str)
                else None,
                "proof_scope": "manifest_receipt_consistency_only",
                "source": None,
                "environment": environment
                if isinstance(environment, str) else None,
                "symbol": None, "captured_at": None,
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
        record.update({
            "sequence": sequence,
            "verdict": verdict,
            "environment": verdict.get("environment"),
            "proof_level": verdict.get("proof_level"),
            "source": verdict.get("source"),
            "symbol": symbol_obj.get("name")
            if isinstance(symbol_obj.get("name"), str) else None,
            "login_hmac": account.get("login_hmac")
            if isinstance(account.get("login_hmac"), str)
            and _HEX64.match(account["login_hmac"]) else None,
            "server_hmac": terminal.get("server_hmac")
            if isinstance(terminal.get("server_hmac"), str)
            and _HEX64.match(terminal["server_hmac"]) else None,
            "has_snapshot": isinstance(record["bundle"], dict)
            and record["bundle"].get("snapshot") is not None,
            "demo_used_sequence": demo_used["sequence"]
            if demo_used is not None else None,
        })
        records.append(record)
        if demo is None and verdict["status"] == "complete" \
                and verdict.get("proof_level") == "live_terminal" \
                and verdict.get("environment") == "demo":
            demo = record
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
        "bundle_hash": verdict.get("bundle_hash"),
        "manifest_hash": verdict.get("manifest_hash"),
        "receipt_hash": verdict.get("receipt_hash"),
        "snapshot_hash": verdict.get("snapshot_hash"),
        "has_snapshot": record["has_snapshot"],
        "status_at_capture": verdict["status"],
        "prev_entry_hash": prev_entry_hash,
    }
    entry["entry_hash"] = _hash(entry)
    return entry


def build_archive_index(bundles, *, created_at=None,
                        identity_key=None) -> dict:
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
    records = _verify_all(list(bundles), identity_key=identity_key,
                          audit_now=created_at)
    captured_times = [r["captured"] for r in records
                      if r["captured"] is not None]
    if captured_times and (max(captured_times) - created_at) \
            .total_seconds() > 60:
        raise ValueError("index_created_before_last_capture")
    entries = []
    prev = None
    for record in records:
        entry = _entry(record, prev)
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
    }
    index["index_hash"] = _hash(index)
    return index


def _scan_index(value, path, depth, counter, findings):
    counter[0] += 1
    if counter[0] > 200_000:
        findings.append("index_too_large")
        return
    if depth > 20:
        findings.append("index_too_deep")
        return
    if isinstance(value, float) and not math.isfinite(value):
        findings.append(f"nonfinite_value:{path}")
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                findings.append(f"non_string_key:{path}")
                continue
            if key in ("login", "server"):
                findings.append(f"raw_identity_in_index:{path}.{key}")
            if any(part in key.lower()
                   for part in _SECRET_KEY_PARTS):
                findings.append(f"secret_shaped_key:{path}.{key}")
            _scan_index(item, f"{path}.{key}", depth + 1,
                        counter, findings)
    elif isinstance(value, (list, tuple)):
        for position, item in enumerate(value):
            _scan_index(item, f"{path}[{position}]", depth + 1,
                        counter, findings)


def _audit_index(index, records, audit_now):
    """Return (inconsistent, blocked, summary) for a supplied index."""
    inconsistent: list[str] = []
    blocked: list[str] = []
    summary = {"present": index is not None, "ok": False,
               "entry_count": None, "head_entry_hash": None,
               "index_hash": None}
    if index is None:
        return inconsistent, blocked, summary
    if not isinstance(index, dict):
        return ["index_not_object"], blocked, summary
    scan: list[str] = []
    _scan_index(index, "index", 0, [0], scan)
    inconsistent += scan
    if set(index) != _INDEX_KEYS:
        inconsistent.append("index_keys_mismatch")
    if index.get("schema") != INDEX_SCHEMA:
        inconsistent.append("index_schema_mismatch")
    if index.get("live_allowed") is not False:
        inconsistent.append("index_live_allowed_claimed")
    if index.get("promotion_authorized") is not False:
        inconsistent.append("index_promotion_claimed")
    body = {k: v for k, v in index.items() if k != "index_hash"}
    if not isinstance(index.get("index_hash"), str) \
            or not _HEX64.match(index["index_hash"]) \
            or index["index_hash"] != _hash(body):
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
    if len(entries) > MAX_ARCHIVE_BUNDLES:
        inconsistent.append("index_too_many_entries")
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
        if set(entry) != _ENTRY_KEYS:
            inconsistent.append(f"{label}_keys_mismatch")
        if entry.get("sequence") != position:
            inconsistent.append(f"{label}_sequence_mismatch")
        if entry.get("prev_entry_hash") != prev:
            inconsistent.append(f"{label}_chain_break")
        entry_body = {k: v for k, v in entry.items()
                       if k != "entry_hash"}
        if not isinstance(entry.get("entry_hash"), str) \
                or not _HEX64.match(entry["entry_hash"]) \
                or entry["entry_hash"] != _hash(entry_body):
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
                      "source", "symbol", "manifest_hash",
                      "receipt_hash", "snapshot_hash",
                      "has_snapshot", "status_at_capture"):
            if entry.get(field) != expected[field]:
                inconsistent.append(
                    f"index_entry_{entry.get('sequence')}"
                    f"_{field}_mismatch")
    for record in records:
        bundle_hash = record["verdict"].get("bundle_hash")
        if bundle_hash not in seen_bundle_hashes:
            inconsistent.append(
                f"unindexed_bundle:{record['sequence']}")
    summary["ok"] = not inconsistent
    return inconsistent, blocked, summary


def audit_archive(bundles, *, index=None, now=None,
                  identity_key=None, expected_symbol=None,
                  max_gap_seconds=None, max_retention_seconds=None,
                  require_index=False, require_live_demo=False,
                  require_snapshot_recompute=False) -> dict:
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
    inconsistent: list[str] = []
    blocked: list[str] = []
    notes: list[str] = []
    owed: list[str] = []
    if not isinstance(bundles, (list, tuple)):
        bundles = []
        blocked.append("archive_not_list")
    bundles = list(bundles)
    if len(bundles) > MAX_ARCHIVE_BUNDLES:
        blocked.append(
            f"archive_too_large:{len(bundles)}>{MAX_ARCHIVE_BUNDLES}")
        bundles = bundles[:MAX_ARCHIVE_BUNDLES]
    if not bundles:
        blocked.append("archive_empty")

    records = _verify_all(bundles, identity_key=identity_key,
                          audit_now=now)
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
        if require_snapshot_recompute \
                and verdict["status"] == "complete" \
                and verdict.get("proof_scope") \
                != "snapshot_recomputed":
            blocked.append(f"{label}:snapshot_recompute_required")
        for item in verdict.get("owed", []):
            if item == "demo_bundle_reverify_owed" \
                    and record["demo_used_sequence"] is not None:
                # The archive re-verified that demo at its own
                # capture; the hash-only scope is resolved here.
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
    continuity = {}
    for environment in sorted({r["environment"] for r in records
                               if isinstance(r["environment"], str)}):
        scoped = [r for r in records
                  if r["environment"] == environment]
        logins = {r["login_hmac"] for r in scoped if r["login_hmac"]}
        servers = {r["server_hmac"] for r in scoped
                   if r["server_hmac"]}
        continuity[environment] = {
            "bundles": len(scoped),
            "distinct_login_hmacs": len(logins),
            "distinct_server_hmacs": len(servers)}
        if len(logins) > 1:
            blocked.append(
                f"account_identity_changed_in_archive:{environment}")
        if len(servers) > 1:
            blocked.append(
                f"server_identity_changed_in_archive:{environment}")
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
    if index is None:
        if require_index:
            blocked.append("archive_index_required_missing")
        else:
            owed.append("archive_index_owed")

    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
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
            "status_at_capture": record["verdict"]["status"],
            "proof_scope": record["verdict"].get("proof_scope"),
            "bundle_hash": record["verdict"].get("bundle_hash"),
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
        "bundle_count": len(records),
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
            "scope": "demo_reverified_at_capture_by_archive"
            if first_real is not None and demo_satisfied
            else ("not_required" if first_real is None
                  else "missing"),
        },
        "continuity": continuity,
        "symbols": symbols,
        "index": index_summary,
        "entries": entries,
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "notes": sorted(set(notes)),
        "owed": sorted(set(owed)),
        "honesty_bound": _HONESTY,
        "live_allowed": False,
        "promotion_authorized": False,
    }
    verdict["verdict_hash"] = _hash(verdict)
    return verdict
