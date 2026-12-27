"""Terminal snapshot runbook + bundle verifier.

PR #9 built the evidence manifest, PR #15 built the read-only
capture producer.  Neither told the host owner the exact sequence
to run, nor checked that a kept bundle (manifest + producer
receipt, optionally the private raw snapshot) still agrees with
itself when it is read back later.  This module is that runbook
and its verifier:

- ``runbook()`` is the ordered host sequence: demo first, identity
  key from the environment only, broker-server UTC offset declared
  by the owner, attach-only read-only capture, verify before
  keeping, real environment only after a complete live demo
  bundle, and expiry -- a bundle is evidence for 15 minutes, not
  a standing permission.
- ``verify_bundle()`` re-derives everything a bundle claims:
  manifest consistency/freshness (via ``terminal_evidence``),
  receipt hash and exact key set, source/captured-at/count/symbol
  agreement between manifest and receipt, the read-only call list
  (allowlist, order, no trade call, ``trade_calls_made == 0``),
  producer-findings honesty (findings force ``blocked``), raw
  identity / secret-shaped keys outside the private snapshot, and
  -- when the snapshot and identity key are supplied -- full
  recomputation of the snapshot hash and the manifest itself.

Verdicts are three-valued and never blurred: ``complete``
(consistency only: the bundle is internally consistent and its
proof level is ``rehearsal`` or ``live_terminal`` -- it does
NOT prove a snapshot was captured), ``blocked`` (honestly
blocked/stale/gated, with named findings), and ``inconsistent``
(tampered, forged-shaped, or self-contradicting).  A real-
environment live bundle is runbook-blocked until a complete live
demo bundle (re-verified here; a hash alone blocks) precedes it
in time, within the demo gap window, bound to the same exact
symbol and the same server/login identity hashes.

Honesty bound: manifest/receipt hashes are unkeyed checksums and
``source`` is self-declared, so a hand-forged bundle can be
*consistent* without ever touching a terminal.  The pair is bound
both ways (manifest ``producer_receipt_hash``, receipt
``manifest_hash``/``manifest_binding_hash``) and, when a valid
>=32-byte identity key is supplied, ``receipt_binding_hmac`` is
checked and the verdict itself is HMAC-signed
(``verdict_hmac``, own domain) so a copied public
``key_id`` label cannot mint live provenance -- a forger without the key fails that check, while a
forger holding the key (or a verifier given no key, named owed)
is still only consistency, never capture authenticity.  This verifier
proves consistency, freshness, read-only call shape, demo-first
ordering, and (with snapshot + key) recomputation -- never
capture authenticity.  Live proof remains the host run itself:
demo first, on the Windows terminal, bundle kept.
``live_allowed``/``promotion_authorized`` are always False.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_evidence import (
    KEY_ID_RE, MAX_AGE_SECONDS, build_manifest,
    identity_binding_hmac, identity_key_bytes,
    identity_key_id, verify_demo_key_rebind_proof,
    verify_manifest)
from goldenswing.execution.terminal_snapshot import (
    MAX_BOOK_ROWS, MAX_OFFSET_SECONDS, SCHEMA as RECEIPT_SCHEMA,
    receipt_binding_version_ok, validate_build_sha)

SCHEMA = "goldenswing-terminal-snapshot-runbook-verdict/1"
RUNBOOK_SCHEMA = "goldenswing-terminal-snapshot-runbook/1"
_ENVIRONMENTS = {"demo", "contest", "real"}
_HEX64 = re.compile(r"^[0-9a-f]{64}\Z")
_READ_ONLY_CALLS = {"initialize", "shutdown", "terminal_info",
                    "account_info", "symbol_info", "symbol_select",
                    "symbol_info_tick", "positions_get",
                    "orders_get", "last_error"}
_REQUIRED_CAPTURE_CALLS = {"terminal_info", "account_info",
                           "symbol_info", "symbol_info_tick",
                           "positions_get", "orders_get"}
_RECEIPT_KEYS = {
    "schema", "source", "symbol", "captured_at",
    "server_utc_offset_seconds", "initialize_requested",
    "initialized_here", "terminal_path_pinned",
    "select_symbol_requested", "select_symbol_used", "calls_made",
    "read_only", "trade_calls_made", "producer_findings",
    "positions_count", "orders_count", "snapshot_hash",
    "live_allowed", "promotion_authorized", "receipt_hash",
    "manifest_hash", "manifest_binding_hash",
    "receipt_binding_hmac", "key_id",
    "receipt_binding_version"}
# Pair-binding fields (#15): required receipt keys, excluded
# from receipt_hash (which binds the core receipt; no circular
# hash), cross-checked both ways against the manifest.
_BINDING_KEYS = {"manifest_hash", "manifest_binding_hash",
                 "receipt_binding_hmac", "key_id",
                 "receipt_binding_version"}
# Legacy receipts predate key_id and the version field:
# unknown generation, dual-accepted exactly like legacy
# manifests. A labelled receipt must state version 2.
_LEGACY_RECEIPT_KEYS = _RECEIPT_KEYS - {
    "key_id", "receipt_binding_version"}
_INVARIANT_KEYS = {"sent", "external_send", "deleted"}
_OPTIONAL_RECEIPT_KEYS = _INVARIANT_KEYS | {
    "build_sha", "build_identity_status"}
_SNAPSHOT_KEYS = {"source", "captured_at", "terminal", "account",
                  "symbol", "tick", "positions", "orders"}
_OPTIONAL_SNAPSHOT_KEYS = set()
_BUNDLE_KEYS = {"manifest", "receipt", "snapshot"}
_SECRET_KEY_PARTS = ("password", "passwd", "secret", "token",
                     "api_key", "apikey", "credential",
                     "private_key")
_MAX_NODES = 200_000
_MAX_DEPTH = 20
MAX_FINDINGS = 50
_MAX_CALLS = 32
_MAX_STRING = 10_000
# A demo bundle must precede the real capture, but not by more
# than a day: freshness is judged demo-to-real, not demo-to-
# verify-time, so a legit older demo is not failed for the
# 900s bundle expiry while an ancient one cannot be recycled.
DEMO_MAX_GAP_SECONDS = 86_400
_PROOF_LEVELS = {"live_terminal", "rehearsal", "blocked"}
_SOURCES = {"live_terminal", "fake_terminal", "rehearsal"}
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
# Finding bases this verifier may echo.  Anything else from a
# bundle (producer/manifest finding text) is reported by count
# only, so a finding string can never echo a secret/identity.
_KNOWN_FINDING_BASES = {
    "manifest_expired", "captured_at_in_future",
    "manifest_keys_mismatch", "schema_mismatch",
    "promotion_claimed", "live_allowed_claimed",
    "manifest_hash_mismatch", "proof_level_unknown",
    "source_unknown", "findings_malformed", "proof_with_findings",
    "blocked_without_findings", "live_proof_from_non_live_source",
    "rehearsal_proof_from_non_fake_source",
    "captured_at_missing_or_naive", "age_seconds_inconsistent",
    "terminal_malformed", "account_malformed", "tick_malformed",
    "terminal_not_connected", "terminal_build_missing",
    "server_identity_unbound", "account_environment_unknown",
    "login_identity_unbound", "account_currency_missing",
    "account_balance_missing", "account_equity_missing",
    "account_margin_free_missing", "account_margin_free_negative",
    "tick_invalid", "tick_spread_inconsistent",
    "tick_time_missing", "tick_time_in_future", "tick_stale",
    "tick_age_inconsistent", "positions_count_invalid",
    "orders_count_invalid", "positions_hash_invalid",
    "orders_hash_invalid", "snapshot_not_object",
    "snapshot_stale", "terminal_not_object",
    "terminal_server_missing", "account_not_object",
    "account_login_missing", "identity_key_missing",
    "symbol_not_object", "symbol_name_missing",
    "symbol_digits_out_of_range", "symbol_point_not_positive",
    "symbol_volume_min_not_positive",
    "symbol_volume_max_below_min", "symbol_volume_step_not_positive",
    "symbol_volume_step_above_max", "symbol_trade_mode_unknown",
    "symbol_filling_mode_out_of_range", "tick_not_object",
    "positions_shape_invalid", "orders_shape_invalid",
    "mt5_package_unavailable", "mt5_call_missing",
    "mt5_call_raised", "mt5_initialize_refused",
    "terminal_info_unavailable", "account_info_unavailable",
    "symbol_info_unavailable",
    "symbol_info_tick_unavailable", "account_trade_mode_unknown",
    "tick_time_unconvertible", "positions_unavailable",
    "positions_not_iterable", "positions_oversized",
    "orders_unavailable", "orders_not_iterable",
    "orders_oversized", "producer_receipt_unbound",
    "producer_receipt_hash_invalid", "identity_key_too_short",
    "identity_key_invalid_type", "symbol_name_mismatch",
    "symbol_select_refused", "terminal_field_raised",
    "account_field_raised", "symbol_field_raised",
    "tick_field_raised", "positions_field_raised",
    "orders_field_raised", "positions_iteration_raised",
    "orders_iteration_raised", "identity_key_id_malformed"}


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)


def _hash(value):
    """Unkeyed checksum, or None for cyclic/deep/huge garbage."""
    try:
        return hashlib.sha256(
            _canonical(value).encode()).hexdigest()
    except (TypeError, ValueError, RecursionError, MemoryError,
            OverflowError):
        return None


VERDICT_HMAC_DOMAIN = b"terminal-runbook-verdict-v1:"


def verdict_hmac(verdict, key_bytes):
    """Key-holder HMAC over the whole verdict body.

    Excludes ``verdict_hash`` (unkeyed checksum) and
    ``verdict_hmac`` itself. A hand-built verdict dict
    copying the public ``key_id`` label cannot forge
    this without the identity key; forecast
    ``mint_live_provenance`` re-derives it under the
    same domain (cross-test pinned). Still consistency
    only: the signer is the verifier, not the terminal.
    """
    if not isinstance(verdict, dict) or not key_bytes:
        return None
    body = {k: v for k, v in verdict.items()
            if k not in ("verdict_hash", "verdict_hmac")}
    try:
        canonical = _canonical(body).encode()
    except (TypeError, ValueError, RecursionError,
            MemoryError, OverflowError):
        return None
    return hmac.new(key_bytes, VERDICT_HMAC_DOMAIN + canonical,
                    hashlib.sha256).hexdigest()


def _cap(findings):
    unique = sorted(set(findings))
    if len(unique) <= MAX_FINDINGS:
        return unique
    return unique[:MAX_FINDINGS - 1] + [
        f"findings_truncated:{len(unique)}"]


def _sanitize_finding(finding, prefix):
    """Echo only known finding bases; never bundle-supplied text."""
    if not isinstance(finding, str):
        return f"{prefix}_finding_unrecognized"
    text = finding
    if text.startswith("producer:"):
        text = text[len("producer:"):]
        prefix = "producer"
    base = text.split(":", 1)[0]
    if base in _KNOWN_FINDING_BASES or re.match(
            r"^(positions|orders)_(ticket|symbol|type|volume|"
            r"volume_initial|price_open|sl|tp|magic)_"
            r"(invalid|duplicate|non_finite)$", base):
        return f"{prefix}:{base}" if prefix else base
    return f"{prefix}_finding_unrecognized"


def _parse_time(value):
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _strict_int(value):
    return value if isinstance(value, int) \
        and not isinstance(value, bool) else None


def _bundle_hash_of(manifest, receipt):
    """The verdict ``bundle_hash`` definition, shared so a
    demo rebind proof binds exactly what verdicts name."""
    manifest = manifest if isinstance(manifest, dict) else {}
    receipt = receipt if isinstance(receipt, dict) else {}
    return _hash({
        "manifest_hash": manifest.get("manifest_hash")
        if isinstance(manifest.get("manifest_hash"), str)
        else None,
        "receipt_hash": receipt.get("receipt_hash")
        if isinstance(receipt.get("receipt_hash"), str)
        else None,
        "snapshot_hash": receipt.get("snapshot_hash")
        if isinstance(receipt.get("snapshot_hash"), str)
        and _HEX64.match(receipt["snapshot_hash"]) else None})


def _demo_rebind_match(proofs, identity_keys, *,
                       demo_key_id, real_key_id, symbol,
                       demo_login_hmac, demo_server_hmac,
                       real_login_hmac, real_server_hmac,
                       demo_bundle_hash, real_bundle_hash,
                       demo_captured, real_captured,
                       demo_receipt_key_id=None,
                       real_receipt_key_id=None):
    """(``accepted`` / ``ambiguous`` / ``uncovered``, proof).

    A demo(old generation) -> real(active generation)
    transition is covered only by a dual-signed demo
    rebind proof naming these exact generations, symbol,
    identity HMACs either side, and bundle hashes either
    side, with ``rebound_at`` between the two captures.
    Missing binding inputs fail closed; byte-identical
    copies are one proof, two distinct covering proofs
    are ambiguous and refuse. Operator attestation only.
    """
    if not isinstance(proofs, (list, tuple)) or not proofs \
            or not isinstance(identity_keys, dict) \
            or not isinstance(symbol, str) or not symbol \
            or demo_captured is None or real_captured is None \
            or real_captured < demo_captured \
            or not isinstance(demo_bundle_hash, str) \
            or not _HEX64.match(demo_bundle_hash) \
            or not isinstance(real_bundle_hash, str) \
            or not _HEX64.match(real_bundle_hash) \
            or demo_bundle_hash == real_bundle_hash:
        return "uncovered", None
    covering = {}
    for proof in proofs:
        if not isinstance(proof, dict):
            continue
        rebound = _parse_time(proof.get("rebound_at"))
        if proof.get("old_key_id") == demo_key_id \
                and proof.get("new_key_id") == real_key_id \
                and proof.get("old_key_id") \
                == demo_receipt_key_id \
                and proof.get("new_key_id") \
                == real_receipt_key_id \
                and proof.get("symbol") == symbol \
                and proof.get("old_login_hmac") \
                == demo_login_hmac \
                and proof.get("old_server_hmac") \
                == demo_server_hmac \
                and proof.get("new_login_hmac") \
                == real_login_hmac \
                and proof.get("new_server_hmac") \
                == real_server_hmac \
                and proof.get("old_bundle_hash") \
                == demo_bundle_hash \
                and proof.get("new_bundle_hash") \
                == real_bundle_hash \
                and rebound is not None \
                and demo_captured < rebound < real_captured \
                and verify_demo_key_rebind_proof(
                    proof, identity_keys):
            covering[(proof.get("hmac_old"),
                      proof.get("hmac_new"))] = proof
    if len(covering) == 1:
        return "accepted", next(iter(covering.values()))
    if len(covering) > 1:
        return "ambiguous", None
    return "uncovered", None


def runbook() -> dict:
    """The ordered host sequence; evidence named per step."""
    steps = [
        {"id": "host_preflight", "order": 1,
         "title": "Windows host, terminal logged in by hand",
         "instruction": "On the Windows host, open the MT5 "
         "terminal and log in manually (demo first). No script in "
         "this lane takes, asks for, or sends credentials; "
         "capture attaches to the already logged-in terminal.",
         "evidence": "account environment in the manifest "
         "derives from trade_mode (0 demo / 1 contest / 2 real)",
         "blocks_if": "terminal disconnected or environment "
         "unknown"},
        {"id": "demo_first", "order": 2,
         "title": "Complete a live demo bundle before any real one",
         "instruction": "Run capture + verify against the demo "
         "account and keep that bundle. A real-environment live "
         "bundle is runbook-blocked until a complete live demo "
         "bundle is supplied and re-verified: a demo hash alone "
         "blocks, the demo must precede the real capture by at "
         f"most {DEMO_MAX_GAP_SECONDS}s, and symbol (exact), "
         "server_hmac and login_hmac must match the real bundle. "
         "Rotation day only: a demo captured under the retired "
         "identity-key generation may prove a real bundle under "
         "the active generation with a dual-signed demo rebind "
         "proof binding both exact bundles (--rebind-proof); "
         "the scope is named rebind-attested and re-capturing "
         "the demo under the active generation stays owed.",
         "evidence": "demo bundle verdict status=complete, "
         "proof_level=live_terminal, environment=demo",
         "blocks_if": "demo bundle missing, blocked, stale, or "
         "not demo"},
        {"id": "identity_key_env", "order": 3,
         "title": "Identity key from the environment only",
         "instruction": "Set GS_TERMINAL_IDENTITY_KEY (the only "
         "accepted shape is GS_*_IDENTITY_KEY) to a long "
         "(>=32-byte) "
         "random secret in the host environment. It HMAC-binds "
         "login/server in the manifest; it is never an argv "
         "value and never written into the bundle.",
         "evidence": "login_hmac/server_hmac present (64 hex); "
         "no raw login/server outside the private snapshot",
         "blocks_if": "identity_key_missing"},
        {"id": "server_offset_declared", "order": 4,
         "title": "Declare the broker-server UTC offset",
         "instruction": "Pass --server-utc-offset-seconds with "
         "the broker server's offset from UTC. MT5 tick times "
         "are server wall time; a wrong offset blocks as tick "
         "stale/future instead of passing silently.",
         "evidence": "receipt server_utc_offset_seconds, "
         "tick age at capture within bounds",
         "blocks_if": "tick_stale / tick_time_in_future"},
        {"id": "read_only_capture", "order": 5,
         "title": "Attach-only, read-only capture",
         "instruction": "Run scripts/terminal_snapshot.py with "
         "--initialize --require-live and explicit --out / "
         "--receipt-out paths. Only read-only MT5 calls are "
         "reachable; the receipt lists every call made. Write "
         "the raw snapshot only with explicit --snapshot-out "
         "and keep it private (it carries login/server).",
         "evidence": "receipt calls_made within the read-only "
         "allowlist, trade_calls_made=0, producer_findings=[]",
         "blocks_if": "any producer finding, forbidden call, or "
         "trade call"},
        {"id": "verify_bundle", "order": 6,
         "title": "Verify the kept bundle before trusting it",
         "instruction": "Run scripts/terminal_snapshot_runbook.py "
         "on the manifest + receipt (and snapshot + identity "
         "key for full recomputation). Require status=complete "
         "(consistency only, never proof of capture); "
         "for a live claim also --require-live and the expected "
         "environment. --out refuses to overwrite any input or "
         "any existing non-verdict file.",
         "evidence": "verdict status/proof_level/environment, "
         "bundle_hash, checks per runbook step",
         "blocks_if": "status blocked or inconsistent, or "
         "require-live unmet"},
        {"id": "expiry_and_no_promotion", "order": 7,
         "title": "Evidence expires; it never promotes",
         "instruction": f"A bundle is fresh for "
         f"{MAX_AGE_SECONDS}s. Re-capture instead of reusing a "
         "stale bundle. A complete live bundle is terminal "
         "evidence only: live_allowed and promotion_authorized "
         "stay False; forecast/execution gates own any trading "
         "decision.",
         "evidence": "age_seconds_at_verify within bounds; "
         "live_allowed=false, promotion_authorized=false",
         "blocks_if": "manifest_expired or any promotion claim"},
        {"id": "demo_field_check", "order": 8,
         "title": "Check the bound demo fields before minting",
         "instruction": "Hand combined bundle files to the "
         "runner via GS_FORECAST_TERMINAL_BUNDLE (real) and "
         "GS_FORECAST_TERMINAL_DEMO_BUNDLE (demo), each "
         "{manifest, receipt}; a declared demo/real identity "
         "change also needs "
         "GS_FORECAST_ALLOW_DEMO_IDENTITY_CHANGE=1 exactly. "
         "Compare the verdict demo_first fields (scope, "
         "demo_bundle_hash, demo_captured_at, demo_key_id, "
         "demo_identity_binding_version, "
         "gap/max-gap) with the journaled 33-key provenance "
         "demo_* fields, and symbol_name/symbol_digits/"
         "symbol_point with the verdict symbol fields "
         "(exact XAUUSD/2/0.01 or XAUUSDm/3/0.001 pairing; "
         "symbol-only verdicts refuse symbol_point_unbound), "
         "and terminal_build with the verdict terminal_build "
         "(exact MT5 version from the manifest terminal "
         "object; no-build verdicts refuse "
         "terminal_build_unbound, never build_sha); "
         "evaluated_first_bar_open/evaluated_last_bar_close "
         "name the graded capture window per timeframe "
         "(first opens are cap-invariant; span/lag derive "
         "from the label, never stored); "
         "a declared scope must name its "
         "declared fields. Legacy 17-key labels refuse: "
         "re-verify and re-mint, never relabel. Mint refusal "
         "logs reason=<MINT_REFUSAL_REASONS enum>. To "
         "re-evaluate without waiting for a new block "
         "(env fix / recapture inside 900s), set "
         "GS_FORECAST_FORCE_FRESH_GATE to a fresh nonce "
         "before runner start; consumed once, bump to "
         "retry.",
         "evidence": "demo_first scope/gap/hash/key in the "
         "verdict and CLI summary; demo_* fields in the "
         "persisted provenance label",
         "blocks_if": "demo fields absent, mismatched, or a "
         "declared-change waiver with no declared fields"},
    ]
    return {
        "schema": RUNBOOK_SCHEMA,
        "steps": steps,
        "commands": {
            "capture_demo": "python scripts/terminal_snapshot.py "
            "--symbol XAUUSD --initialize "
            "--server-utc-offset-seconds <declared-offset> "
            "--out terminal-manifest-demo.json "
            "--receipt-out terminal-receipt-demo.json "
            "--build-sha <exact-head-sha> "
            "--expected-build-sha <exact-head-sha> "
            "--require-live",
            "verify_demo": "python "
            "scripts/terminal_snapshot_runbook.py "
            "--manifest terminal-manifest-demo.json "
            "--receipt terminal-receipt-demo.json "
            "--expected-environment demo --require-live "
            "--expected-build-sha <exact-head-sha>",
            "verify_real_after_demo": "python "
            "scripts/terminal_snapshot_runbook.py "
            "--manifest terminal-manifest-real.json "
            "--receipt terminal-receipt-real.json "
            "--demo-manifest terminal-manifest-demo.json "
            "--demo-receipt terminal-receipt-demo.json "
            "--expected-environment real --require-live "
            "--expected-build-sha <exact-head-sha>",
        },
        "exit_codes": {"0": "complete (and live, if required)",
                       "3": "blocked or inconsistent",
                       "2": "usage / unreadable input"},
        "honesty_bound": "Consistency, freshness, read-only "
        "shape, demo-first ordering and recomputation are "
        "verifiable from a bundle; capture authenticity is not. "
        "A rehashed forgery can be complete. Live proof is the "
        "host run itself, demo first.",
        "claim_scope": "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "demo_max_gap_seconds": DEMO_MAX_GAP_SECONDS,
        "platform_scope": "input files opened O_NOFOLLOW where "
        "the platform supports it (POSIX); elsewhere (Windows) "
        "a symlink check is applied before open and a narrow "
        "swap race remains -- keep evidence in a private dir",
        "live_allowed": False,
        "green": False,
        "promotion_authorized": False,
        "sent": False,
        "external_send": False,
        "deleted": False,
    }


_SAFE_PATH_KEYS = {
    "manifest", "receipt", "snapshot", "terminal", "account",
    "symbol", "tick", "positions", "orders", "findings",
    "calls_made", "producer_findings", "key_id"}


def _safe_segment(key):
    return key if key in _SAFE_PATH_KEYS else "<key>"


def _scan_bundle(bundle, findings):
    """Iterative bounded scan: cycles/deep/huge garbage named.

    Finding paths use only known-safe key names, so a
    secret-shaped or identity-bearing key is never echoed.
    """
    stack = [(bundle, "bundle", 0, frozenset())]
    nodes = 0
    while stack:
        if len(findings) >= MAX_FINDINGS:
            findings.append("scan_findings_truncated")
            return
        value, path, depth, ancestors = stack.pop()
        nodes += 1
        if nodes > _MAX_NODES:
            findings.append("bundle_too_large")
            return
        if depth > _MAX_DEPTH:
            findings.append("bundle_too_deep")
            continue
        if isinstance(value, float):
            if not math.isfinite(value):
                findings.append(f"nonfinite_value:{path}")
        elif isinstance(value, bool) or value is None:
            continue
        elif isinstance(value, int):
            if value.bit_length() > 256:
                findings.append(f"integer_too_large:{path}")
        elif isinstance(value, str):
            if len(value) > _MAX_STRING:
                findings.append(f"string_too_long:{path}")
        elif isinstance(value, dict):
            if id(value) in ancestors:
                findings.append(f"cyclic_structure:{path}")
                continue
            ancestors = ancestors | {id(value)}
            for key, item in value.items():
                if not isinstance(key, str):
                    findings.append(f"non_string_key:{path}")
                    continue
                if any(part in key.lower()
                       for part in _SECRET_KEY_PARTS):
                    findings.append(f"secret_shaped_key:{path}")
                stack.append((item,
                              f"{path}.{_safe_segment(key)}",
                              depth + 1, ancestors))
        elif isinstance(value, (list, tuple)):
            if id(value) in ancestors:
                findings.append(f"cyclic_structure:{path}")
                continue
            ancestors = ancestors | {id(value)}
            if len(value) > _MAX_NODES:
                findings.append("bundle_too_large")
                continue
            for item in value:
                stack.append((item, f"{path}[]", depth + 1,
                              ancestors))
        else:
            findings.append(f"unsupported_value_type:{path}")


def _raw_identity_findings(label, obj):
    """Case-insensitive raw login/server keys, iterative, no echo."""
    findings = []
    stack = [(obj, label, 0, frozenset())]
    nodes = 0
    while stack and len(findings) < MAX_FINDINGS:
        value, path, depth, ancestors = stack.pop()
        nodes += 1
        if nodes > _MAX_NODES or depth > _MAX_DEPTH:
            break
        if isinstance(value, dict):
            if id(value) in ancestors:
                continue
            ancestors = ancestors | {id(value)}
            for key, item in value.items():
                if isinstance(key, str) \
                        and key.lower() in ("login", "server"):
                    findings.append(
                        f"raw_identity_outside_snapshot:{path}")
                if isinstance(key, str):
                    stack.append(
                        (item, f"{path}.{_safe_segment(key)}",
                         depth + 1, ancestors))
        elif isinstance(value, (list, tuple)):
            if id(value) in ancestors:
                continue
            ancestors = ancestors | {id(value)}
            for item in value:
                stack.append((item, f"{path}[]", depth + 1,
                              ancestors))
    return findings


def _symbol_agrees(receipt_symbol, manifest_symbol):
    """Exact symbol only: XAUUSD is not XAUUSD-USD / XAUUSD.m."""
    return isinstance(receipt_symbol, str) \
        and isinstance(manifest_symbol, str) \
        and receipt_symbol == manifest_symbol


_FRAME_TFS = ("M5", "M15", "H1", "H4", "D1")


def _clean_frame_sources(value):
    """Canonical [{timeframe, sha256}] for exactly the MTF
    stack, or None. Caller-precomputed hashes only: this
    module never imports the forecast stack."""
    if not isinstance(value, (list, tuple)) \
            or len(value) != len(_FRAME_TFS):
        return None
    by_tf = {}
    for entry in value:
        if not isinstance(entry, dict) \
                or set(entry) != {"timeframe", "sha256"} \
                or entry.get("timeframe") not in _FRAME_TFS \
                or entry["timeframe"] in by_tf \
                or not isinstance(entry.get("sha256"), str) \
                or not _HEX64.match(entry["sha256"]):
            return None
        by_tf[entry["timeframe"]] = entry["sha256"]
    if set(by_tf) != set(_FRAME_TFS):
        return None
    return [{"timeframe": tf, "sha256": by_tf[tf]}
            for tf in _FRAME_TFS]


def verify_bundle(bundle, *, now=None, identity_key=None,
                  expected_environment=None, require_live=False,
                  expected_build_sha=None,
                  demo_bundle=None, demo_proof_hash=None,
                  allow_demo_identity_change=False,
                  demo_max_gap_seconds=DEMO_MAX_GAP_SECONDS,
                  frame_sources=None, identity_keys=None,
                  demo_rebind_proofs=None,
                  _demo_recursion=False) -> dict:
    """Verify one kept bundle against the runbook.

    ``bundle`` is ``{"manifest": ..., "receipt": ...}`` with an
    optional private ``"snapshot"``.  ``demo_bundle`` (same shape)
    is re-verified for the demo-first gate on a real-environment
    live bundle and must precede it, bound to the same exact
    symbol and server/login hashes; ``demo_proof_hash`` alone
    blocks -- a hash is never proof.  The one declared allowance:
    ``allow_demo_identity_change=True`` (the archive layer's
    normal demo/real account change) lets server/login hashes
    differ, named in ``owed`` and in the demo scope, never
    silent; exact symbol, chronology, and present binding
    fields are still enforced.  ``demo_max_gap_seconds`` is the
    declared demo-to-real window (runbook default
    ``DEMO_MAX_GAP_SECONDS``; the archive layer declares its
    own demo-age/continuity window), echoed in the verdict.
    Rotation-day exception, named never silent: a demo
    captured under the retired generation proving a real
    bundle under the active generation is accepted only
    with a dual-signed ``demo_rebind_proofs`` entry binding
    the exact demo/real bundle hashes and identity HMACs
    (``make_demo_key_rebind_proof``), the demo re-verified
    complete-live under the retired key via
    ``identity_keys``, chronology/gap still enforced, and
    the real generation equal to the active key generation.
    The scope then reads
    ``demo_bundle_reverified_rebind_attested`` and an
    active-generation demo capture stays owed -- archive
    current-evidence still requires the re-capture. Without
    a covering proof the generation mismatch blocks by
    name exactly as before; ``allow_demo_identity_change``
    alone never covers rotation.
    Garbage-typed arguments raise a named ``ValueError``;
    garbage bundle content blocks or is inconsistent by name,
    never crashes or echoes.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime")
    if expected_environment is not None and (
            not isinstance(expected_environment, str)
            or expected_environment not in _ENVIRONMENTS):
        raise ValueError("expected_environment must be one of "
                         f"{sorted(_ENVIRONMENTS)}")
    if not isinstance(require_live, bool):
        raise ValueError("require_live must be a bool")
    # Exact-head demand: garbage (incl. secret-shaped) raises
    # named, never echoed; mismatch/unconfigured block below.
    _expected_build_sha = validate_build_sha(
        expected_build_sha, "expected_build_sha")
    if _expected_build_sha is not None \
            and len(_expected_build_sha) != 40:
        raise ValueError("bad_input:expected_build_sha")
    if identity_key is not None and not isinstance(
            identity_key, (str, bytes, bytearray)):
        raise ValueError(
            "identity_key must be str, bytes or None")
    if isinstance(identity_key, bytearray):
        identity_key = bytes(identity_key)
    # Frame binding: hashes of the exact tape that will be
    # evaluated ride inside the signed verdict body, so a
    # genuine verdict cannot later bless swapped frames.
    # Absent/misshapen binds nothing and is owed by name;
    # mint_live_provenance refuses unbound verdicts.
    _frame_sources = _clean_frame_sources(frame_sources)
    # Key map (verify-old, sign-current): identity_keys is
    # an operator-pinned {key_id: key} map; the bundle's
    # generation selects its verification key, labels are
    # never authority (HMAC recompute decides), and the
    # verdict is signed only under the active identity_key
    # generation. Unknown generation keeps the active key
    # and blocks generation_mismatch as before.
    _active_key = identity_key
    if identity_keys is not None:
        if not isinstance(identity_keys, dict) or any(
                not isinstance(k, str)
                or not isinstance(v, (str, bytes, bytearray))
                for k, v in identity_keys.items()):
            raise ValueError(
                "identity_keys must be {key_id: key} or None")
        _manifest_peek = bundle.get("manifest") \
            if isinstance(bundle, dict) else None
        _kid_peek = _manifest_peek.get("key_id") \
            if isinstance(_manifest_peek, dict) else None
        if isinstance(_kid_peek, str) \
                and _kid_peek in identity_keys:
            identity_key = identity_keys[_kid_peek]
            if isinstance(identity_key, bytearray):
                identity_key = bytes(identity_key)
    if demo_rebind_proofs is not None and (
            not isinstance(demo_rebind_proofs, (list, tuple))
            or len(demo_rebind_proofs) > 16
            or any(not isinstance(p, dict)
                   for p in demo_rebind_proofs)):
        raise ValueError(
            "demo_rebind_proofs must be a list of at most "
            "16 proof objects or None")
    if not isinstance(allow_demo_identity_change, bool):
        raise ValueError(
            "allow_demo_identity_change must be a bool")
    if isinstance(demo_max_gap_seconds, bool) or not isinstance(
            demo_max_gap_seconds, int) \
            or not 0 < demo_max_gap_seconds <= 3_155_760_000:
        raise ValueError(
            "demo_max_gap_seconds must be a positive int "
            "<= 3155760000")
    inconsistent: list[str] = []
    blocked: list[str] = []
    owed: list[str] = []
    checks: dict[str, str] = {}

    if not isinstance(bundle, dict):
        bundle = {}
        blocked.append("bundle_not_object")
    unknown = [k for k in bundle if k not in _BUNDLE_KEYS]
    if unknown:
        inconsistent.append(
            f"bundle_unknown_keys:{len(unknown)}")
    manifest = bundle.get("manifest")
    receipt = bundle.get("receipt")
    snapshot = bundle.get("snapshot")
    if manifest is None:
        blocked.append("bundle_missing_manifest")
        manifest = {}
    elif not isinstance(manifest, dict):
        inconsistent.append("manifest_not_object")
        manifest = {}
    if receipt is None:
        blocked.append("bundle_missing_receipt")
        receipt = {}
    elif not isinstance(receipt, dict):
        inconsistent.append("receipt_not_object")
        receipt = {}
    if snapshot is not None and not isinstance(snapshot, dict):
        inconsistent.append("snapshot_not_object")
        snapshot = None

    scan_findings: list[str] = []
    _scan_bundle(bundle, scan_findings)
    inconsistent += scan_findings
    inconsistent += _raw_identity_findings("manifest", manifest)
    inconsistent += _raw_identity_findings("receipt", receipt)

    proof = manifest.get("proof_level")
    source = manifest.get("source")
    account = manifest.get("account") \
        if isinstance(manifest.get("account"), dict) else {}
    environment = account.get("environment")
    symbol_obj = manifest.get("symbol") \
        if isinstance(manifest.get("symbol"), dict) else {}
    manifest_symbol = symbol_obj.get("name")
    captured = _parse_time(manifest.get("captured_at"))
    age_at_verify = int((now - captured).total_seconds()) \
        if captured is not None else None
    _binding_version = None

    # --- manifest consistency / freshness ---------------------
    if manifest:
        try:
            verification = verify_manifest(manifest, now=now)
            if not isinstance(verification, dict) or not isinstance(
                    verification.get("findings"), list):
                raise TypeError("verification_shape")
        except (TypeError, ValueError, RecursionError, MemoryError,
                OverflowError, KeyError, AttributeError) as exc:
            # Garbage-typed fields (dict/list where a scalar
            # belongs) must block named, never crash the verifier.
            inconsistent.append(
                f"manifest_unverifiable:{type(exc).__name__}")
            verification = {"ok": False, "findings": [],
                            "proof_level": None}
    else:
        verification = {"ok": False, "findings": [],
                        "proof_level": None}
    for finding in verification["findings"][:1000]:
        clean = _sanitize_finding(finding, "manifest")
        if clean in ("manifest:manifest_expired",
                     "manifest:captured_at_in_future"):
            blocked.append(clean.split(":", 1)[1])
        else:
            inconsistent.append(clean)
    if len(verification["findings"]) > 1000:
        inconsistent.append("manifest_findings_truncated")
    if proof == "blocked":
        declared = manifest.get("findings")
        if isinstance(declared, list):
            blocked += [_sanitize_finding(f, "manifest_finding")
                        for f in declared[:1000]]
            if len(declared) > 1000:
                blocked.append("manifest_findings_truncated")
    checks["verify_bundle"] = "pass" if verification["ok"] \
        else "blocked"
    checks["expiry_and_no_promotion"] = "pass" \
        if age_at_verify is not None \
        and -60 <= age_at_verify <= MAX_AGE_SECONDS \
        and manifest.get("live_allowed") is False \
        and manifest.get("promotion_authorized") is False \
        else "blocked"
    if manifest.get("live_allowed") is not False \
            and manifest:
        inconsistent.append("manifest_live_allowed_claimed")
    if manifest.get("promotion_authorized") is not False \
            and manifest:
        inconsistent.append("manifest_promotion_claimed")
    for flag in sorted(_INVARIANT_KEYS):
        if flag in manifest and manifest[flag] is not False:
            inconsistent.append(f"manifest_{flag}_claimed")

    # --- receipt binding --------------------------------------
    if receipt:
        # Canonical legacy/unkeyed shapes agree with
        # verify_pair: key_id absent-or-None with version
        # absent-or-1 needs only the legacy key set;
        # labelled/v2 receipts need the full set.
        _legacy_shape = receipt.get("key_id") is None and \
            receipt_binding_version_ok(
                receipt.get("receipt_binding_version"), None)
        missing_keys = _LEGACY_RECEIPT_KEYS - set(receipt) \
            if _legacy_shape else \
            _RECEIPT_KEYS - set(receipt)
        unknown_keys = [k for k in receipt
                        if k not in _RECEIPT_KEYS
                        and k not in _OPTIONAL_RECEIPT_KEYS]
        if missing_keys:
            inconsistent.append(
                f"receipt_keys_missing:{len(missing_keys)}")
        if unknown_keys:
            inconsistent.append(
                f"receipt_unknown_keys:{len(unknown_keys)}")
        # Exact pair binding (#15), both directions: manifest
        # carries producer_receipt_hash, receipt carries the
        # final manifest_hash + binding hash, and -- with a
        # valid identity key -- the binding HMAC is checked.
        # No key: named owed, consistency only.  Short/invalid
        # key: blocked named, never silently downgraded.
        if manifest.get("producer_receipt_hash") != \
                receipt.get("receipt_hash"):
            inconsistent.append("manifest_receipt_unbound")
        if receipt.get("manifest_hash") != \
                manifest.get("manifest_hash"):
            inconsistent.append(
                "receipt_binding_mismatch:manifest_hash")
        elif receipt.get("manifest_binding_hash") != _hash({
                "receipt_hash": receipt.get("receipt_hash"),
                "manifest_hash": manifest.get("manifest_hash")}):
            inconsistent.append(
                "receipt_binding_mismatch:manifest_binding_hash")
        _labels = (receipt.get("key_id"),
                   manifest.get("key_id"))
        if _labels[0] != _labels[1] or (
                _labels[0] is not None and not (
                    isinstance(_labels[0], str)
                    and KEY_ID_RE.match(_labels[0]))):
            inconsistent.append(
                "identity_key_id_label_mismatch")
        if not receipt_binding_version_ok(
                receipt.get("receipt_binding_version"),
                receipt.get("key_id")) or (
                "receipt_binding_version" in receipt
                and receipt.get(
                    "receipt_binding_version") is None):
            inconsistent.append(
                "receipt_binding_version_mismatch")
        if identity_key is None:
            owed.append("receipt_binding_hmac_unverified")
        else:
            _key_bytes, _key_finding = identity_key_bytes(
                identity_key)
            if _key_finding is not None:
                blocked.append(_key_finding.split(":", 1)[0])
            elif any(label is not None and label
                     != identity_key_id(_key_bytes)
                     for label in (receipt.get("key_id"),
                                   manifest.get("key_id"))):
                # Rotation: blocked named generation
                # change, never inconsistent/tamper.
                blocked.append(
                    "identity_key_generation_mismatch")
            else:
                from goldenswing.execution.terminal_snapshot \
                    import receipt_binding_hmac
                try:
                    _expected_hmac = receipt_binding_hmac(
                        _key_bytes, receipt.get("receipt_hash"),
                        manifest.get("manifest_hash"),
                        receipt.get("key_id"),
                        receipt.get("receipt_binding_version")
                        if "receipt_binding_version" in receipt
                        else (1 if receipt.get("key_id")
                              is None else -1))
                except ValueError:
                    _expected_hmac = None
                _claimed_hmac = receipt.get(
                    "receipt_binding_hmac")
                if _expected_hmac is None or not isinstance(
                        _claimed_hmac, str) or not \
                        _HEX64.match(_claimed_hmac) or not \
                        hmac.compare_digest(_claimed_hmac,
                                            _expected_hmac):
                    inconsistent.append(
                        "receipt_binding_mismatch:"
                        "receipt_binding_hmac")
        # Identity transplant guard: identity HMACs are
        # bound to environment/symbol/source/capture/
        # receipt/generation. Legacy unbound manifests
        # dual-accept owed; a present binding that does
        # not recompute is inconsistent (transplant).
        if identity_key is None and (
                manifest.get("key_id") is not None
                or account.get("login_hmac") is not None):
            # Keyless bundle verdict is never complete:
            # every HMAC is unverified, owed-only laundered.
            blocked.append("identity_key_required")
            owed.append("identity_key_owed")
        _claimed_binding = manifest.get(
            "identity_binding_hmac")
        _binding_v1_ok = False
        _binding_v2_ok = False
        # Which binding generation recomputed, surfaced in
        # the verdict so live minting can require v3 by
        # name and the persisted token states it: 3 spec-
        # bound, 2 capture-bound/spec-unbound, 1 context-
        # only, 0 unbound legacy, None unverified/mismatch
        # (no generation proved -- never guessed).
        if _claimed_binding is None:
            _binding_version = 0
            owed.append("identity_binding_unbound_legacy")
            if manifest.get("key_id") is not None \
                    or account.get("login_hmac") is not None:
                # Identity present but unbound is
                # transplant-shaped: owed dual-accept for
                # historical reading, never complete.
                blocked.append(
                    "identity_binding_unbound_legacy_"
                    "not_actionable")
        elif identity_key is None:
            owed.append(
                "identity_binding_hmac_unverified")
        else:
            _bk, _bf = identity_key_bytes(identity_key)
            if _bf is None and not (
                    manifest.get("key_id") is not None
                    and manifest.get("key_id")
                    != identity_key_id(_bk)):
                _terminal = manifest.get("terminal") \
                    if isinstance(manifest.get("terminal"),
                                  dict) else {}
                _binding_ctx = dict(
                    environment=environment,
                    symbol=manifest_symbol,
                    login_hmac=account.get("login_hmac"),
                    server_hmac=_terminal.get("server_hmac"),
                    key_id=manifest.get("key_id"),
                    currency=account.get("currency"),
                    terminal_build=_terminal.get("build"))
                # Normalize exactly as build_manifest does:
                # invalid source/capture/receipt bind as
                # None, so an honestly blocked bundle is
                # blocked-with-findings, never tamper-class.
                _capture_ctx = dict(
                    source=source if source in (
                        "live_terminal", "fake_terminal",
                        "rehearsal") else None,
                    captured_at=captured.isoformat()
                    if captured is not None else None,
                    producer_receipt_hash=manifest.get(
                        "producer_receipt_hash")
                    if isinstance(manifest.get(
                        "producer_receipt_hash"), str)
                    and _HEX64.match(manifest[
                        "producer_receipt_hash"]) else None)
                _symbol_obj = manifest.get("symbol") \
                    if isinstance(manifest.get("symbol"),
                                  dict) else {}
                _expected_binding = identity_binding_hmac(
                    _bk, **_binding_ctx, **_capture_ctx,
                    symbol_digits=_symbol_obj.get("digits"),
                    symbol_point=_symbol_obj.get("point"))
                _claimed_ok = isinstance(
                    _claimed_binding, str) and bool(
                    _HEX64.match(_claimed_binding))
                if _claimed_ok and hmac.compare_digest(
                        _claimed_binding,
                        _expected_binding or ""):
                    _binding_version = 3
                    # v3 spec+capture-bound binding. An
                    # unknown canonical spec binds
                    # (None, None): named owed so no
                    # consumer reads v3 alone as
                    # spec-bound (symbol findings already
                    # block completeness there).
                    from goldenswing.execution.\
                        terminal_evidence import (
                            canonical_symbol_spec)
                    if canonical_symbol_spec(
                            _symbol_obj.get("digits"),
                            _symbol_obj.get("point")) \
                            == (None, None):
                        owed.append(
                            "identity_binding_v3_"
                            "symbol_spec_unknown")
                elif _claimed_ok and hmac.compare_digest(
                        _claimed_binding,
                        identity_binding_hmac(
                            _bk, **_binding_ctx,
                            **_capture_ctx) or ""):
                    # v2 binding: identity bound to capture
                    # but not the quoting spec -- a same-name
                    # digits/point transplant recomputes
                    # clean. Dual-accept owed, never
                    # spec-bound proof.
                    _binding_v2_ok = True
                    _binding_version = 2
                    owed.append(
                        "identity_binding_v2_"
                        "symbol_spec_unbound")
                    blocked.append(
                        "identity_binding_v2_not_actionable")
                elif _claimed_ok and hmac.compare_digest(
                        _claimed_binding,
                        identity_binding_hmac(
                            _bk, **_binding_ctx) or ""):
                    # v1 binding: identity bound to context
                    # but not source/capture/receipt.
                    # Dual-accept owed, never capture proof.
                    _binding_v1_ok = True
                    _binding_version = 1
                    owed.append(
                        "identity_binding_v1_"
                        "source_capture_receipt_unbound")
                    blocked.append(
                        "identity_binding_v1_not_actionable")
                else:
                    inconsistent.append(
                        "identity_binding_mismatch:"
                        "identity_binding_hmac")
        for flag in sorted(_INVARIANT_KEYS & set(receipt)):
            if receipt[flag] is not False:
                inconsistent.append(f"receipt_{flag}_claimed")
        if receipt.get("schema") != RECEIPT_SCHEMA:
            inconsistent.append("receipt_schema_mismatch")
        _bsha = receipt.get("build_sha")
        _bstatus = receipt.get("build_identity_status")
        if ("build_sha" in receipt
                or "build_identity_status" in receipt) and not (
                (_bsha is None and _bstatus == "unconfigured")
                or (_bstatus == "configured"
                    and isinstance(_bsha, str)
                    and re.match(r"^[0-9a-f]{40}\Z", _bsha))):
            inconsistent.append(
                "receipt_build_identity_invalid")
        if _expected_build_sha is not None:
            if _bsha is None:
                blocked.append("build_sha_unconfigured")
            elif _bsha != _expected_build_sha:
                blocked.append("build_sha_mismatch")
        body = {k: v for k, v in receipt.items()
                if k != "receipt_hash" and k not in _BINDING_KEYS}
        if not isinstance(receipt.get("receipt_hash"), str) \
                or not _HEX64.match(receipt["receipt_hash"]) \
                or receipt["receipt_hash"] != _hash(body):
            inconsistent.append("receipt_hash_mismatch")
        if receipt.get("source") != source:
            inconsistent.append("source_mismatch_manifest_receipt")
        receipt_captured = _parse_time(receipt.get("captured_at"))
        if receipt_captured is None or captured is None \
                or receipt_captured != captured:
            inconsistent.append("captured_at_mismatch_manifest_receipt")
        if not _symbol_agrees(receipt.get("symbol"),
                              manifest_symbol):
            inconsistent.append("symbol_mismatch_manifest_receipt")
        for label in ("positions", "orders"):
            count = _strict_int(receipt.get(f"{label}_count"))
            if count is None or not 0 <= count <= MAX_BOOK_ROWS:
                inconsistent.append(f"receipt_{label}_count_invalid")
            elif manifest.get(f"{label}_count") != count:
                inconsistent.append(
                    f"{label}_count_mismatch_manifest_receipt")
        if not isinstance(receipt.get("snapshot_hash"), str) \
                or not _HEX64.match(receipt["snapshot_hash"]):
            inconsistent.append("receipt_snapshot_hash_invalid")
        offset = _strict_int(
            receipt.get("server_utc_offset_seconds"))
        if offset is None or abs(offset) > MAX_OFFSET_SECONDS:
            inconsistent.append("server_utc_offset_invalid")
            checks["server_offset_declared"] = "blocked"
        else:
            checks["server_offset_declared"] = "pass"
        for flag in ("initialize_requested", "initialized_here",
                     "terminal_path_pinned",
                     "select_symbol_requested",
                     "select_symbol_used"):
            if not isinstance(receipt.get(flag), bool):
                inconsistent.append(f"receipt_{flag}_not_bool")
        if receipt.get("read_only") is not True:
            inconsistent.append("receipt_read_only_not_true")
        if _strict_int(receipt.get("trade_calls_made")) != 0:
            inconsistent.append("receipt_trade_calls_not_zero")
        if receipt.get("live_allowed") is not False:
            inconsistent.append("receipt_live_allowed_claimed")
        if receipt.get("promotion_authorized") is not False:
            inconsistent.append("receipt_promotion_claimed")
        producer_findings = receipt.get("producer_findings")
        if not isinstance(producer_findings, list) \
                or len(producer_findings) > MAX_FINDINGS \
                or not all(isinstance(f, str) and len(f) <= 200
                           for f in producer_findings) \
                or producer_findings != sorted(set(producer_findings)):
            inconsistent.append("producer_findings_malformed")
            producer_findings = []
        if producer_findings:
            blocked += [_sanitize_finding(f, "producer")
                        for f in producer_findings]
            if proof in ("live_terminal", "rehearsal"):
                inconsistent.append("proof_with_producer_findings")

        calls = receipt.get("calls_made")
        if not isinstance(calls, list) or len(calls) > _MAX_CALLS \
                or not all(isinstance(c, str) and len(c) <= 32
                           for c in calls):
            inconsistent.append("calls_made_malformed")
            calls = []
        forbidden = [c for c in calls if c not in _READ_ONLY_CALLS]
        if forbidden:
            inconsistent.append(
                f"forbidden_calls:{len(set(forbidden))}")
        if "initialize" in calls and calls.index("initialize") != 0:
            inconsistent.append("initialize_not_first_call")
        if "shutdown" in calls and calls[-1] != "shutdown":
            inconsistent.append("shutdown_not_last_call")
        if "shutdown" in calls and "initialize" not in calls:
            inconsistent.append("shutdown_without_initialize")
        _repeat_caps = {"initialize": 1, "shutdown": 1,
                        "terminal_info": 1, "account_info": 1,
                        "symbol_info": 2, "symbol_select": 1,
                        "symbol_info_tick": 1, "positions_get": 1,
                        "orders_get": 1, "last_error": 4}
        for call, cap in _repeat_caps.items():
            if calls.count(call) > cap:
                inconsistent.append(f"call_repeated:{call}")
        # Producer order is a fixed sequence (skips allowed for
        # honestly blocked captures, backwards/repeat is not):
        # initialize, terminal, account, symbol_info,
        # [symbol_select, symbol_info], tick, positions, orders,
        # shutdown.  last_error may follow a failed call but
        # never leads and never follows shutdown.
        _rank = {"initialize": 0, "terminal_info": 1,
                 "account_info": 2, "symbol_select": 4,
                 "symbol_info_tick": 6, "positions_get": 7,
                 "orders_get": 8, "shutdown": 9}
        _stage = -1
        _symbol_infos = 0
        for index, call in enumerate(calls):
            if call == "last_error":
                if index == 0 or _stage >= 9:
                    inconsistent.append("call_order_invalid:last_error")
                continue
            if call == "symbol_info":
                _symbol_infos += 1
                rank = 3 if _symbol_infos == 1 else 5
                if _symbol_infos == 2 and "symbol_select" not in calls[:index]:
                    inconsistent.append(
                        "call_order_invalid:symbol_info")
            elif call in _rank:
                rank = _rank[call]
            else:
                continue
            if rank <= _stage:
                inconsistent.append(f"call_order_invalid:{call}")
            else:
                _stage = rank
        if receipt.get("initialized_here") is True and not (
                receipt.get("initialize_requested") is True
                and "initialize" in calls and "shutdown" in calls):
            inconsistent.append("initialized_here_inconsistent")
        if "initialize" in calls \
                and receipt.get("initialize_requested") is not True:
            inconsistent.append("initialize_call_not_requested")
        if "symbol_select" in calls:
            if receipt.get("select_symbol_requested") is not True:
                inconsistent.append("symbol_select_not_requested")
            if receipt.get("select_symbol_used") is not True:
                inconsistent.append(
                    "symbol_select_without_used_flag")
        elif receipt.get("select_symbol_used") is True:
            inconsistent.append("select_symbol_used_without_call")
        if proof in ("live_terminal", "rehearsal"):
            missing_calls = _REQUIRED_CAPTURE_CALLS - set(calls)
            if missing_calls:
                inconsistent.append(
                    "capture_calls_missing:"
                    + ",".join(sorted(missing_calls)))
            if "initialize" in calls \
                    and receipt.get("initialized_here") is not True:
                inconsistent.append(
                    "initialize_not_completed_but_proof_claimed")
        checks["read_only_capture"] = "pass" if not forbidden \
            and receipt.get("trade_calls_made") == 0 \
            and receipt.get("read_only") is True else "blocked"
    else:
        producer_findings = []
        checks["server_offset_declared"] = "blocked"
        checks["read_only_capture"] = "blocked"

    terminal = manifest.get("terminal") \
        if isinstance(manifest.get("terminal"), dict) else {}
    identity_bound = all(
        isinstance(v, str) and _HEX64.match(v)
        for v in (terminal.get("server_hmac"),
                  account.get("login_hmac")))
    checks["identity_key_env"] = "pass" if identity_bound \
        else "blocked"
    if proof in ("live_terminal", "rehearsal") \
            and not identity_bound:
        inconsistent.append("identity_unbound_but_proof_claimed")
    checks["host_preflight"] = "pass" \
        if terminal.get("connected") is True \
        and environment in ("demo", "contest", "real") \
        else "blocked"

    # --- snapshot recomputation -------------------------------
    proof_scope = "manifest_receipt_consistency_only"
    if snapshot is None:
        owed.append("snapshot_recompute_owed")
    else:
        owed.append("private_snapshot_storage_owed")
        missing_snap = _SNAPSHOT_KEYS - set(snapshot)
        unknown_snap = [k for k in snapshot
                        if k not in _SNAPSHOT_KEYS
                        and k not in _OPTIONAL_SNAPSHOT_KEYS]
        if missing_snap:
            inconsistent.append(
                f"snapshot_keys_missing:{len(missing_snap)}")
        if unknown_snap:
            inconsistent.append(
                f"snapshot_unknown_keys:{len(unknown_snap)}")
        if receipt.get("snapshot_hash") != _hash(snapshot):
            inconsistent.append("snapshot_hash_mismatch_receipt")
        if snapshot.get("source") != source:
            inconsistent.append("snapshot_source_mismatch")
        if _parse_time(snapshot.get("captured_at")) != captured \
                or captured is None:
            inconsistent.append("snapshot_captured_at_mismatch")
        for label in ("positions", "orders"):
            rows = snapshot.get(label)
            if not isinstance(rows, list) \
                    or len(rows) != manifest.get(f"{label}_count"):
                inconsistent.append(f"snapshot_{label}_count_mismatch")
        _recompute_key, _recompute_finding = (None, None) \
            if identity_key is None else identity_key_bytes(
                identity_key)
        if identity_key is None or _recompute_key is None:
            # A refused (short/invalid) key blocks named;
            # recomputing with it would misread the
            # divergence as tamper-class inconsistency.
            owed.append("identity_recompute_owed")
            if _recompute_finding is not None:
                _base = _recompute_finding.split(":", 1)[0]
                if _base not in blocked:
                    blocked.append(_base)
        elif captured is not None:
            try:
                rebuilt = build_manifest(
                    snapshot, now=captured,
                    identity_key=identity_key,
                    producer_receipt_hash=receipt.get(
                        "receipt_hash"))
            except (TypeError, ValueError, RecursionError,
                    MemoryError, OverflowError, KeyError,
                    AttributeError) as exc:
                inconsistent.append(
                    f"snapshot_unverifiable:{type(exc).__name__}")
                rebuilt = None
            if rebuilt is not None and not isinstance(rebuilt, dict):
                inconsistent.append("snapshot_unverifiable:shape")
                rebuilt = None
            if rebuilt is not None and producer_findings \
                    and rebuilt.get("proof_level") != "blocked":
                rebuilt = dict(rebuilt)
                rebuilt["findings"] = sorted(set(
                    (rebuilt.get("findings") or [])
                    + [f"producer:{f}" for f in producer_findings]))
                rebuilt["proof_level"] = "blocked"
                rebuilt_body = {k: v for k, v in rebuilt.items()
                                if k != "manifest_hash"}
                rebuilt["manifest_hash"] = _hash(rebuilt_body)
            if rebuilt is None:
                pass
            elif rebuilt != manifest:
                differing = [k for k in set(rebuilt) | set(manifest)
                             if rebuilt.get(k) != manifest.get(k)]
                if manifest.get("identity_binding_hmac") is None \
                        or _binding_v1_ok or _binding_v2_ok:
                    # Legacy pre-binding / v1 / v2 manifest:
                    # rebuilt adds/upgrades the binding;
                    # absence/v1/v2 is owed legacy above,
                    # never recompute tamper.
                    differing = [k for k in differing if k not in
                                 ("identity_binding_hmac",
                                  "manifest_hash")]
                _manifest_label = manifest.get("key_id")
                _gen_mismatch = _manifest_label is not None \
                    and isinstance(_manifest_label, str) \
                    and KEY_ID_RE.match(_manifest_label) \
                    and rebuilt.get("key_id") \
                    != _manifest_label
                _legacy = manifest.get("key_id") is None
                # Recompute expiry normalization: rebuilt is
                # built at captured_at, the manifest may
                # legitimately be built up to MAX_AGE later.
                # Excuse ONLY built_at/age_seconds (and the
                # hash they move) when the stated build
                # timing is itself valid and consistent;
                # a stale/future/inconsistent build time, or
                # any findings difference, is never excused.
                _built = _parse_time(manifest.get("built_at"))
                _age = manifest.get("age_seconds")
                _timing_ok = _built is not None and \
                    captured is not None and \
                    -60 <= (_built - captured).total_seconds() \
                    <= MAX_AGE_SECONDS and type(_age) is int \
                    and abs(_age - int(
                        (_built - captured).total_seconds())) <= 1
                if _timing_ok and set(differing) & {
                        "built_at", "age_seconds"}:
                    differing = [k for k in differing if k not in
                                 ("built_at", "age_seconds",
                                  "manifest_hash")]
                    owed.append(
                        "recompute_built_at_normalized")
                if not differing:
                    proof_scope = "snapshot_recomputed"
                    if _legacy:
                        owed.append(
                            "identity_key_generation_"
                            "unknown_legacy")
                elif _gen_mismatch or _legacy:
                    # Excuse ONLY identity subfields + label
                    # + hash: balance/environment/build or
                    # any other terminal/account field
                    # differing is tamper, never rotation.
                    # Legacy: rebuilt adds the label; its
                    # identity HMACs must still equal the
                    # manifest's (same key, unknown label).
                    _rest = []
                    for k in differing:
                        if k in ("key_id", "manifest_hash"):
                            continue
                        if k in ("terminal", "account"):
                            _sub = "server_hmac" \
                                if k == "terminal" \
                                else "login_hmac"
                            _a = rebuilt.get(k) \
                                if isinstance(
                                    rebuilt.get(k), dict) \
                                else {}
                            _b = manifest.get(k) \
                                if isinstance(
                                    manifest.get(k), dict) \
                                else {}
                            _diff_sub = [
                                s for s in set(_a) | set(_b)
                                if _a.get(s) != _b.get(s)]
                            if _legacy:
                                _diff_sub = [
                                    s for s in _diff_sub]
                            else:
                                _diff_sub = [
                                    s for s in _diff_sub
                                    if s != _sub]
                            if _diff_sub:
                                _rest.append(k)
                            continue
                        _rest.append(k)
                    if _rest:
                        inconsistent.append(
                            "manifest_recompute_mismatch:"
                            f"{len(_rest)}")
                    elif _gen_mismatch and \
                            "identity_key_generation_mismatch" \
                            not in blocked:
                        blocked.append(
                            "identity_key_generation_"
                            "mismatch")
                    elif _legacy and not _rest:
                        proof_scope = "snapshot_recomputed"
                        owed.append(
                            "identity_key_generation_"
                            "unknown_legacy")
                else:
                    inconsistent.append(
                        "manifest_recompute_mismatch:"
                        f"{len(differing)}")
            else:
                proof_scope = "snapshot_recomputed"

    # --- environment / live / demo-first gates ----------------
    if expected_environment is not None \
            and environment != expected_environment:
        blocked.append(
            f"environment_mismatch:expected_{expected_environment}")
    if require_live and proof != "live_terminal":
        blocked.append("require_live_not_met")
    if proof != "live_terminal":
        owed.append("host_live_capture_owed")
    # Always owed, live proof included: consistency checks
    # cannot prove capture authenticity, so a forged-live
    # bundle that verifies complete still names this owed.
    owed.append("capture_authenticity_owed")
    if _expected_build_sha is None:
        # Complete/ok without an exact-head demand cannot
        # prove which head captured the bundle; name the
        # demand (and unstamped build) as owed, never
        # silently exact.
        owed.append("exact_build_sha_demand_owed")
        if receipt.get("build_sha") is None:
            owed.append("build_sha_unconfigured_owed")

    demo_required = proof == "live_terminal" \
        and environment == "real" and not _demo_recursion
    if demo_rebind_proofs and not demo_required:
        # A supplied proof must never look silently
        # accepted where no demo binding is judged.
        blocked.append("demo_rebind_proof_not_applicable")
    demo_satisfied = not demo_required
    demo_scope = "not_required"
    demo_gap_seconds = None
    _demo_rebind_info = {"demo_bundle_hash": None,
                         "demo_captured_at": None,
                         "demo_key_id": None,
                         "demo_identity_binding_version": None,
                         "demo_rebind_proof_hash": None,
                         "demo_rebound_at": None}
    if demo_required:
        demo_scope = "missing"
        if demo_bundle is not None:
            demo_manifest = demo_bundle.get("manifest") \
                if isinstance(demo_bundle, dict) else None
            demo_manifest = demo_manifest \
                if isinstance(demo_manifest, dict) else {}
            demo_captured = _parse_time(
                demo_manifest.get("captured_at"))
            # Chronology + gap-window freshness: the demo is
            # re-verified as of its own freshness window, so a
            # legit demo captured before the real bundle is not
            # failed by the 900s expiry at verify time, while a
            # demo after the real capture or older than the gap
            # window blocks by name.
            chronology_ok = True
            if demo_captured is None or captured is None:
                blocked.append("demo_chronology_unverifiable")
                chronology_ok = False
            else:
                _gap_exact = (
                    captured - demo_captured).total_seconds()
                # Ceil, never truncate: a demo 0.9s after the
                # real capture is after, and an 86400.9s gap
                # exceeds an 86400s window.
                demo_gap_seconds = math.ceil(_gap_exact)
                if _gap_exact < 0:
                    blocked.append("demo_captured_after_real")
                    chronology_ok = False
                elif _gap_exact == 0:
                    # Demo-first means strictly earlier: a
                    # same-instant demo cannot prove the demo
                    # run preceded the real capture (archive
                    # candidate selection already requires <).
                    blocked.append(
                        "demo_not_strictly_before_real")
                    chronology_ok = False
                elif _gap_exact > demo_max_gap_seconds:
                    blocked.append("demo_too_old_before_real")
                    chronology_ok = False
                if (demo_captured - now).total_seconds() > 60:
                    blocked.append("demo_captured_in_future")
                    chronology_ok = False
            # Binding: same exact symbol, same server/login
            # identity hashes.  Absent fields block by name
            # (tolerant of predecessor shape, never assumed).
            demo_account = demo_manifest.get("account") \
                if isinstance(demo_manifest.get("account"), dict) \
                else {}
            demo_terminal = demo_manifest.get("terminal") \
                if isinstance(demo_manifest.get("terminal"), dict) \
                else {}
            demo_symbol = demo_manifest.get("symbol") \
                if isinstance(demo_manifest.get("symbol"), dict) \
                else {}
            binding_ok = True
            _demo_key_id = demo_manifest.get("key_id")
            _real_key_id = manifest.get("key_id")
            _demo_gen_mismatch = _demo_key_id is not None \
                and _real_key_id is not None \
                and _demo_key_id != _real_key_id
            _demo_rebind_accepted = False
            if _demo_gen_mismatch:
                # Key change is not account change:
                # allow_demo_identity_change never covers
                # it. The one covering shape is a dual-signed
                # demo rebind proof binding these exact demo
                # and real bundles/HMACs, with the real
                # bundle on the active generation (a retired
                # key presented as active cannot launder a
                # rotation pair into current evidence).
                _active_raw, _ = identity_key_bytes(
                    _active_key) \
                    if _active_key is not None else (None, None)
                _active_kid = identity_key_id(_active_raw) \
                    if _active_raw is not None else None
                _demo_receipt = demo_bundle.get("receipt") \
                    if isinstance(demo_bundle, dict) else None
                _match, _proof = _demo_rebind_match(
                    demo_rebind_proofs, identity_keys,
                    demo_key_id=_demo_key_id,
                    real_key_id=_real_key_id,
                    symbol=manifest_symbol
                    if demo_symbol.get("name")
                    == manifest_symbol else None,
                    demo_login_hmac=demo_account.get(
                        "login_hmac"),
                    demo_server_hmac=demo_terminal.get(
                        "server_hmac"),
                    real_login_hmac=account.get("login_hmac"),
                    real_server_hmac=terminal.get(
                        "server_hmac"),
                    demo_bundle_hash=_bundle_hash_of(
                        demo_manifest, _demo_receipt),
                    real_bundle_hash=_bundle_hash_of(
                        manifest, receipt),
                    demo_captured=demo_captured,
                    real_captured=captured,
                    demo_receipt_key_id=_demo_receipt.get(
                        "key_id") if isinstance(
                            _demo_receipt, dict) else None,
                    real_receipt_key_id=receipt.get(
                        "key_id") if isinstance(
                            receipt, dict) else None)
                # Both waivers named separately: the proof
                # covers rotation, never the demo/real
                # account change -- that declaration stays
                # the caller's explicit flag. Strict
                # chronology and the runbook gap cap apply
                # on this path regardless of any wider
                # declared demo window.
                if _match == "accepted" \
                        and _real_key_id == _active_kid \
                        and allow_demo_identity_change \
                        and demo_captured is not None \
                        and captured is not None \
                        and demo_captured < captured \
                        and (captured - demo_captured) \
                        .total_seconds() \
                        <= DEMO_MAX_GAP_SECONDS:
                    _demo_rebind_accepted = True
                    _demo_rebind_info = {
                        "demo_bundle_hash": _proof[
                            "old_bundle_hash"],
                        "demo_captured_at":
                            demo_manifest.get("captured_at")
                            if demo_captured is not None
                            else None,
                        "demo_key_id": _demo_key_id,
                        # Filled from the demo verdict below:
                        # the demo binding generation is
                        # stated, never implied-by-complete.
                        "demo_identity_binding_version": None,
                        "demo_rebind_proof_hash": _hash(_proof),
                        "demo_rebound_at": _proof[
                            "rebound_at"]}
                    owed.append(
                        "demo_rebind_operator_attested")
                    owed.append(
                        "active_generation_demo_capture_owed")
                    if _proof.get("schema") == (
                            "goldenswing-demo-identity-"
                            "key-rebind/2"):
                        # Single-bundle verify cannot
                        # consumer-check the signed
                        # adjacency; the archive audit
                        # against the matching index can.
                        owed.append(
                            "rebind_adjacency_"
                            "matching_index_owed")
                else:
                    blocked.append(
                        "demo_binding_key_generation_mismatch")
                    if _match == "ambiguous":
                        blocked.append(
                            "demo_rebind_proof_ambiguous")
                    elif _match == "accepted" and not \
                            allow_demo_identity_change:
                        blocked.append(
                            "demo_rebind_identity_change_"
                            "undeclared")
                    elif _match == "accepted":
                        blocked.append(
                            "demo_rebind_gap_or_active_"
                            "generation_refused")
                    elif demo_rebind_proofs:
                        blocked.append(
                            "demo_rebind_proof_not_covering")
                    owed.append(
                        "active_generation_demo_capture_owed")
                    binding_ok = False
            if (_demo_key_id is None
                    or _real_key_id is None) and (
                    demo_terminal.get("server_hmac")
                    != terminal.get("server_hmac")
                    or demo_account.get("login_hmac")
                    != account.get("login_hmac")):
                # Archive parity: differing identity HMACs
                # under an unlabelled generation cannot
                # distinguish account change from rotation;
                # stripping the label must not convert a
                # rotation into a declared account change.
                blocked.append(
                    "demo_binding_key_generation_absent")
                binding_ok = False
            if demo_rebind_proofs \
                    and not _demo_gen_mismatch:
                blocked.append(
                    "demo_rebind_proof_not_applicable")
                binding_ok = False
            for field, demo_value, real_value in (
                    ("symbol", demo_symbol.get("name"),
                     manifest_symbol),
                    ("server_hmac", demo_terminal.get("server_hmac"),
                     terminal.get("server_hmac")),
                    ("login_hmac", demo_account.get("login_hmac"),
                     account.get("login_hmac"))):
                if not isinstance(demo_value, str) \
                        or not isinstance(real_value, str) \
                        or (field != "symbol" and not (
                            _HEX64.match(demo_value)
                            and _HEX64.match(real_value))):
                    blocked.append(
                        f"demo_binding_field_absent:{field}")
                    binding_ok = False
                elif demo_value != real_value:
                    if _demo_rebind_accepted and field in (
                            "server_hmac", "login_hmac"):
                        # Pairing attested by the dual-signed
                        # proof, named in owed/scope; rotation
                        # rewrites every identity HMAC, so
                        # equality cannot be the test here.
                        owed.append(
                            "demo_identity_change_declared:"
                            f"{field}")
                    elif _demo_gen_mismatch and field in (
                            "server_hmac", "login_hmac"):
                        pass  # named above, not identity
                    elif allow_demo_identity_change and field in (
                            "server_hmac", "login_hmac"):
                        owed.append(
                            "demo_identity_change_declared:"
                            f"{field}")
                    else:
                        blocked.append(
                            f"demo_binding_mismatch:{field}")
                        binding_ok = False
            # Demo spec binding: name equality alone let a
            # demo on a different quoting spec (same name,
            # digits 3 vs real digits 2) satisfy demo-first
            # silently. Digits must match exactly and the
            # measured point within tolerance; absent spec
            # blocks by name, never waived by identity
            # change (that covers login/server only).
            _demo_digits = demo_symbol.get("digits")
            _real_digits = symbol_obj.get("digits")
            _demo_point = demo_symbol.get("point")
            _real_point = symbol_obj.get("point")
            if type(_demo_digits) is not int \
                    or type(_real_digits) is not int:
                blocked.append(
                    "demo_binding_field_absent:symbol_digits")
                binding_ok = False
            elif _demo_digits != _real_digits:
                blocked.append(
                    "demo_binding_mismatch:symbol_digits")
                binding_ok = False
            if type(_demo_point) not in (int, float) \
                    or type(_real_point) not in (int, float) \
                    or _demo_point != _demo_point \
                    or _real_point != _real_point \
                    or abs(_demo_point) == float("inf") \
                    or abs(_real_point) == float("inf") \
                    or _demo_point <= 0 or _real_point <= 0:
                blocked.append(
                    "demo_binding_field_absent:symbol_point")
                binding_ok = False
            elif abs(float(_demo_point)
                     - float(_real_point)) \
                    > 1e-6 * float(_real_point):
                blocked.append(
                    "demo_binding_mismatch:symbol_point")
                binding_ok = False
            # Demo terminal-version binding: a demo on
            # build X authorising real on build Y proves a
            # different terminal than the one that goes
            # live (and is a different-install signal even
            # when login/server match). Equality, mirroring
            # digits/point, never waived by identity change
            # (login/server only); an MT5 auto-update inside
            # the window means re-capture the demo.
            _demo_build = demo_terminal.get("build")
            _real_build = terminal.get("build")
            if type(_demo_build) is not int \
                    or type(_real_build) is not int \
                    or not 0 < _demo_build <= 999_999_999 \
                    or not 0 < _real_build <= 999_999_999:
                blocked.append(
                    "demo_binding_field_absent:"
                    "terminal_build")
                binding_ok = False
            elif _demo_build != _real_build:
                blocked.append(
                    "demo_binding_mismatch:terminal_build")
                binding_ok = False
            if demo_captured is not None:
                demo_now = demo_captured + timedelta(seconds=min(
                    MAX_AGE_SECONDS,
                    max(0, int((now - demo_captured)
                               .total_seconds()))))
            else:
                demo_now = now
            demo_verdict = verify_bundle(
                demo_bundle, now=demo_now,
                identity_key=_active_key,
                identity_keys=identity_keys,
                expected_environment="demo", require_live=True,
                expected_build_sha=_expected_build_sha,
                _demo_recursion=True)
            if not _demo_rebind_accepted:
                # Bind which demo satisfied (or failed) the
                # gate into the signed verdict for every
                # scope, not only rebind-attested: hash,
                # capture instant and generation. Without
                # these, mint-side consumers could only trust
                # the scope label.
                _demo_rebind_info = {
                    "demo_bundle_hash":
                        demo_verdict.get("bundle_hash"),
                    "demo_captured_at":
                        demo_manifest.get("captured_at")
                        if demo_captured is not None else None,
                    "demo_key_id": _demo_key_id
                    if isinstance(_demo_key_id, str)
                    and KEY_ID_RE.match(_demo_key_id)
                    else None,
                    "demo_identity_binding_version":
                        demo_verdict.get(
                            "identity_binding_version")
                        if type(demo_verdict.get(
                            "identity_binding_version")) is int
                        and demo_verdict[
                            "identity_binding_version"]
                        in (0, 1, 2, 3) else None,
                    "demo_rebind_proof_hash": None,
                    "demo_rebound_at": None}
            if _demo_rebind_accepted:
                _demo_rebind_info[
                    "demo_identity_binding_version"] = \
                    demo_verdict.get(
                        "identity_binding_version") \
                    if type(demo_verdict.get(
                        "identity_binding_version")) is int \
                    and demo_verdict[
                        "identity_binding_version"] \
                    in (0, 1, 2, 3) else None
            # Demo owed that bears on identity binding
            # propagates; it never vanishes into the real
            # verdict. Rebind acceptance additionally
            # requires v3 (spec+source/capture/receipt-
            # bound) identity on both sides: a transplant-
            # shaped v1/v2/unbound demo cannot be attested
            # across a rotation into demo-first proof.
            for _item in demo_verdict.get("owed") or []:
                if _item.startswith("identity_binding"):
                    owed.append(_item)
            if _demo_rebind_accepted and (
                    demo_manifest.get(
                        "identity_binding_hmac") is None
                    or manifest.get(
                        "identity_binding_hmac") is None
                    or any(_i.startswith(
                        ("identity_binding_v1",
                         "identity_binding_v2"))
                        for _i in (demo_verdict.get("owed")
                                   or []) + owed)):
                _demo_rebind_accepted = False
                binding_ok = False
                blocked.append(
                    "demo_rebind_identity_binding_unbound")
                _demo_rebind_info = {
                    "demo_captured_at":
                        demo_manifest.get("captured_at")
                        if demo_captured is not None else None,
                    "demo_bundle_hash": None,
                    "demo_key_id": None,
                    # Version still stated: it is the
                    # evidence for the refusal, never
                    # acceptance (scope stays unsatisfied).
                    "demo_identity_binding_version":
                        demo_verdict.get(
                            "identity_binding_version")
                        if type(demo_verdict.get(
                            "identity_binding_version")) is int
                        and demo_verdict[
                            "identity_binding_version"]
                        in (0, 1, 2, 3) else None,
                    "demo_rebind_proof_hash": None,
                    "demo_rebound_at": None}
            if demo_verdict["status"] == "complete" \
                    and demo_verdict["proof_level"] == "live_terminal" \
                    and demo_verdict["environment"] == "demo" \
                    and chronology_ok and binding_ok:
                demo_satisfied = True
                demo_scope = (
                    "demo_bundle_reverified_rebind_attested"
                    if _demo_rebind_accepted
                    else "demo_bundle_reverified_"
                    "identity_change_declared"
                    if allow_demo_identity_change and any(
                        f.startswith(
                            "demo_identity_change_declared")
                        for f in owed)
                    else "demo_bundle_reverified_bound")
                if demo_proof_hash is not None \
                        and demo_proof_hash != demo_verdict["bundle_hash"]:
                    demo_satisfied = False
                    demo_scope = "demo_proof_hash_mismatch"
                    blocked.append(
                        "demo_proof_hash_mismatch_demo_bundle")
            else:
                if demo_verdict["status"] != "complete":
                    blocked.append(
                        "demo_bundle_not_complete_live_demo:"
                        + demo_verdict["status"])
                demo_scope = "demo_bundle_not_satisfying"
        elif demo_proof_hash is not None:
            # A random 64-hex string is not a demo.  Hash-only
            # blocks (exit 3); it never satisfies demo-first.
            demo_scope = "demo_proof_hash_only_blocked"
            owed.append("demo_bundle_reverify_owed")
            if isinstance(demo_proof_hash, str) \
                    and _HEX64.match(demo_proof_hash):
                blocked.append("demo_proof_hash_only_not_proof")
            else:
                blocked.append("demo_proof_hash_malformed")
        else:
            blocked.append("demo_first_proof_missing")
            if demo_rebind_proofs:
                blocked.append(
                    "demo_rebind_proof_not_applicable")
    checks["demo_first"] = "pass" if demo_satisfied else "blocked"
    checks["demo_field_check"] = (
        "pass" if demo_satisfied or not demo_required
        else "blocked")

    inconsistent = _cap(inconsistent)
    blocked = _cap(blocked)
    if inconsistent:
        status = "inconsistent"
    elif blocked or proof not in ("live_terminal", "rehearsal"):
        status = "blocked"
        if proof not in ("live_terminal", "rehearsal") \
                and not blocked:
            blocked.append("proof_level_not_complete")
            blocked = _cap(blocked)
    else:
        status = "complete"
    bundle_hash = _bundle_hash_of(manifest, receipt)
    verdict = {
        "schema": SCHEMA,
        "status": status,
        "ok": status == "complete"
        and (not require_live or proof == "live_terminal"),
        "require_live": require_live is True,
        "proof_level": proof if isinstance(proof, str)
        and proof in _PROOF_LEVELS else None,
        "proof_scope": proof_scope,
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "capture_authenticity_proven": False,
        "source": source if isinstance(source, str)
        and source in _SOURCES else None,
        "environment": environment
        if isinstance(environment, str)
        and environment in _ENVIRONMENTS else None,
        "symbol": manifest_symbol
        if isinstance(manifest_symbol, str)
        and _SYMBOL_RE.match(manifest_symbol) else None,
        # Digits/point beside the name, from the manifest
        # symbol object (validated there: agreement
        # point == 10**-digits). Minting live provenance
        # requires the exact allowlisted pairing; a
        # verdict naming only the symbol cannot price
        # friction and refuses (symbol_point_unbound).
        "symbol_digits": symbol_obj.get("digits")
        if type(symbol_obj.get("digits")) is int
        and 0 <= symbol_obj["digits"] <= 8 else None,
        "symbol_point": float(symbol_obj["point"])
        if type(symbol_obj.get("point")) in (int, float)
        and symbol_obj["point"] == symbol_obj["point"]
        and abs(symbol_obj["point"]) != float("inf")
        and 0 < symbol_obj["point"] <= 1 else None,
        # MT5 terminal build beside the symbol, from the
        # manifest terminal object (identity_binding_hmac
        # already binds it there). Minting live provenance
        # requires the exact positive int; a verdict naming
        # no build cannot state which terminal version
        # produced the tape and refuses
        # (terminal_build_unbound). Never build_sha: that
        # names our producer code, not the terminal.
        "terminal_build": terminal.get("build")
        if type(terminal.get("build")) is int
        and 0 < terminal["build"] <= 999_999_999
        else None,
        # Identity-binding generation that recomputed
        # (3/2/1/0, None unverified/mismatch), inside the
        # verdict HMAC. Minting live provenance requires
        # exactly 3; a verdict naming no version cannot
        # prove its binding was spec-bound.
        "identity_binding_version": _binding_version,
        "captured_at": manifest.get("captured_at")
        if captured is not None else None,
        "age_seconds_at_verify": age_at_verify,
        "manifest_hash": manifest.get("manifest_hash")
        if isinstance(manifest.get("manifest_hash"), str)
        and _HEX64.match(manifest["manifest_hash"]) else None,
        "receipt_hash": receipt.get("receipt_hash")
        if isinstance(receipt.get("receipt_hash"), str)
        and _HEX64.match(receipt["receipt_hash"]) else None,
        "snapshot_hash": receipt.get("snapshot_hash")
        if isinstance(receipt.get("snapshot_hash"), str)
        and _HEX64.match(receipt["snapshot_hash"]) else None,
        "bundle_hash": bundle_hash,
        "frame_sources": _frame_sources,
        "key_id": manifest.get("key_id")
        if isinstance(manifest.get("key_id"), str)
        and KEY_ID_RE.match(manifest["key_id"]) else None,
        "build_sha": receipt.get("build_sha")
        if isinstance(receipt.get("build_sha"), str)
        and re.match(r"^[0-9a-f]{40}\Z",
                     receipt["build_sha"]) else None,
        "build_identity_status": (
            "configured"
            if isinstance(receipt.get("build_sha"), str)
            and re.match(r"^[0-9a-f]{40}\Z",
                         receipt["build_sha"])
            and receipt.get("build_identity_status")
            == "configured"
            else "unconfigured"
            if receipt.get("build_sha") is None
            and receipt.get("build_identity_status")
            in (None, "unconfigured")
            else "invalid"),
        "expected_build_sha": _expected_build_sha,
        "build_sha_match": (
            None if _expected_build_sha is None
            else receipt.get("build_sha")
            == _expected_build_sha),
        "demo_first": {"required": demo_required,
                       "satisfied": demo_satisfied,
                       "scope": demo_scope,
                       "gap_seconds": demo_gap_seconds,
                       "max_gap_seconds": demo_max_gap_seconds,
                       **_demo_rebind_info},
        "checks": [{"id": step["id"],
                    "status": checks.get(step["id"], "blocked")}
                   for step in runbook()["steps"]],
        "findings": _cap(inconsistent + blocked),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "owed": _cap(owed),
        "honesty_bound": "Consistency only: freshness, read-only "
        "shape, demo-first ordering/binding and recomputation; "
        "unkeyed hashes and self-declared source cannot prove "
        "capture authenticity, and a rehashed forgery can be "
        "complete. Live proof is the host run, demo first.",
        "platform_scope": "input files opened O_NOFOLLOW where "
        "supported (POSIX); elsewhere (Windows) a pre-open "
        "symlink check applies and a narrow swap race remains",
        "live_allowed": False,
        "green": False,
        "promotion_authorized": False,
        "sent": False,
        "external_send": False,
        "deleted": False,
        "verdict_hmac": None,
    }
    if _frame_sources is None:
        verdict["owed"] = _cap(
            verdict["owed"] + ["verdict_frames_unbound"])
    # Sign-current only: a retired-generation bundle verified
    # via the key map is never signed under the active key.
    _sign_key, _sign_finding = (None, "identity_key_missing") \
        if _active_key is None else identity_key_bytes(
            _active_key)
    if _sign_key is None or verdict["key_id"] != \
            identity_key_id(_sign_key):
        # No key, or a rotated/unlabelled bundle: the
        # verdict is not signed under a generation it
        # does not name.
        _sign_key = None
        verdict["owed"] = _cap(
            verdict["owed"] + ["verdict_hmac_unverified"])
    verdict["verdict_hmac"] = verdict_hmac(verdict, _sign_key)
    verdict["verdict_hash"] = _hash(verdict)
    return verdict
