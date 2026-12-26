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

Verdicts are three-valued and never blurred: ``complete`` (the
bundle is internally consistent and its proof level is
``rehearsal`` or ``live_terminal``), ``blocked`` (honestly
blocked/stale/gated, with named findings), and ``inconsistent``
(tampered, forged-shaped, or self-contradicting).  A real-
environment live bundle is runbook-blocked until a complete live
demo bundle (re-verified here, not just its hash) precedes it.

Honesty bound: manifest/receipt hashes are unkeyed checksums and
``source`` is self-declared, so a hand-forged bundle can be
*consistent* without ever touching a terminal.  This verifier
proves consistency, freshness, read-only call shape, demo-first
ordering, and (with snapshot + key) recomputation -- never
capture authenticity.  Live proof remains the host run itself:
demo first, on the Windows terminal, bundle kept.
``live_allowed``/``promotion_authorized`` are always False.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone

from goldenswing.execution.terminal_evidence import (
    MAX_AGE_SECONDS, build_manifest, verify_manifest)
from goldenswing.execution.terminal_snapshot import (
    MAX_BOOK_ROWS, MAX_OFFSET_SECONDS, SCHEMA as RECEIPT_SCHEMA)

SCHEMA = "goldenswing-terminal-snapshot-runbook-verdict/1"
RUNBOOK_SCHEMA = "goldenswing-terminal-snapshot-runbook/1"
_ENVIRONMENTS = {"demo", "contest", "real"}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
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
    "initialized_here", "select_symbol_requested", "calls_made",
    "read_only", "trade_calls_made", "producer_findings",
    "positions_count", "orders_count", "snapshot_hash",
    "live_allowed", "promotion_authorized", "receipt_hash"}
_SNAPSHOT_KEYS = {"source", "captured_at", "terminal", "account",
                  "symbol", "tick", "positions", "orders"}
_BUNDLE_KEYS = {"manifest", "receipt", "snapshot"}
_SECRET_KEY_PARTS = ("password", "passwd", "secret", "token",
                     "api_key", "apikey", "credential",
                     "private_key")
_MAX_NODES = 500_000
_MAX_DEPTH = 20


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


def _strict_int(value):
    return value if isinstance(value, int) \
        and not isinstance(value, bool) else None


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
         "bundle is supplied to the verifier and re-verified.",
         "evidence": "demo bundle verdict status=complete, "
         "proof_level=live_terminal, environment=demo",
         "blocks_if": "demo bundle missing, blocked, stale, or "
         "not demo"},
        {"id": "identity_key_env", "order": 3,
         "title": "Identity key from the environment only",
         "instruction": "Set GS_TERMINAL_IDENTITY_KEY to a long "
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
         "key for full recomputation). Require status=complete; "
         "for a live claim also --require-live and the expected "
         "environment.",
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
            "--require-live",
            "verify_demo": "python "
            "scripts/terminal_snapshot_runbook.py "
            "--manifest terminal-manifest-demo.json "
            "--receipt terminal-receipt-demo.json "
            "--expected-environment demo --require-live",
            "verify_real_after_demo": "python "
            "scripts/terminal_snapshot_runbook.py "
            "--manifest terminal-manifest-real.json "
            "--receipt terminal-receipt-real.json "
            "--demo-manifest terminal-manifest-demo.json "
            "--demo-receipt terminal-receipt-demo.json "
            "--expected-environment real --require-live",
        },
        "exit_codes": {"0": "complete (and live, if required)",
                       "3": "blocked or inconsistent",
                       "2": "usage / unreadable input"},
        "honesty_bound": "Consistency, freshness, read-only "
        "shape, demo-first ordering and recomputation are "
        "verifiable from a bundle; capture authenticity is not. "
        "Live proof is the host run itself, demo first.",
        "live_allowed": False,
        "promotion_authorized": False,
    }


def _scan_bundle(value, path, depth, counter, findings):
    """Bound size/depth; name non-finite and secret-shaped keys."""
    counter[0] += 1
    if counter[0] > _MAX_NODES:
        findings.append("bundle_too_large")
        return
    if depth > _MAX_DEPTH:
        findings.append("bundle_too_deep")
        return
    if isinstance(value, float) and not math.isfinite(value):
        findings.append(f"nonfinite_value:{path}")
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                findings.append(f"non_string_key:{path}")
                continue
            lowered = key.lower()
            if any(part in lowered for part in _SECRET_KEY_PARTS):
                findings.append(f"secret_shaped_key:{path}.{key}")
            _scan_bundle(item, f"{path}.{key}", depth + 1,
                         counter, findings)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _scan_bundle(item, f"{path}[{index}]", depth + 1,
                         counter, findings)


def _raw_identity_findings(label, obj):
    findings = []
    if isinstance(obj, dict):
        for key, item in obj.items():
            if key in ("login", "server"):
                findings.append(
                    f"raw_identity_outside_snapshot:{label}.{key}")
            findings += _raw_identity_findings(
                f"{label}.{key}", item)
    elif isinstance(obj, list):
        for index, item in enumerate(obj):
            findings += _raw_identity_findings(
                f"{label}[{index}]", item)
    return findings


def _symbol_agrees(receipt_symbol, manifest_symbol):
    if not isinstance(receipt_symbol, str) \
            or not isinstance(manifest_symbol, str):
        return False
    if receipt_symbol == manifest_symbol:
        return True
    # Broker suffixes (XAUUSD.m / XAUUSD_raw / XAUUSD-pro) name
    # the same instrument the owner asked for.
    for longer, shorter in ((manifest_symbol, receipt_symbol),
                            (receipt_symbol, manifest_symbol)):
        if longer.startswith(shorter) and len(longer) > len(shorter) \
                and longer[len(shorter)] in "._-":
            return True
    return False


def verify_bundle(bundle, *, now=None, identity_key=None,
                  expected_environment=None, require_live=False,
                  demo_bundle=None, demo_proof_hash=None,
                  _demo_recursion=False) -> dict:
    """Verify one kept bundle against the runbook.

    ``bundle`` is ``{"manifest": ..., "receipt": ...}`` with an
    optional private ``"snapshot"``.  ``demo_bundle`` (same shape)
    is re-verified for the demo-first gate on a real-environment
    live bundle; ``demo_proof_hash`` alone only names a hash and
    is reported as owed re-verification, never as proof.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if expected_environment is not None \
            and expected_environment not in _ENVIRONMENTS:
        raise ValueError("expected_environment must be one of "
                         f"{sorted(_ENVIRONMENTS)}")
    inconsistent: list[str] = []
    blocked: list[str] = []
    owed: list[str] = []
    checks: dict[str, str] = {}

    if not isinstance(bundle, dict):
        bundle = {}
        blocked.append("bundle_not_object")
    unknown = set(bundle) - _BUNDLE_KEYS
    if unknown:
        inconsistent.append(
            "bundle_unknown_keys:" + ",".join(sorted(map(str, unknown))))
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
    _scan_bundle(bundle, "bundle", 0, [0], scan_findings)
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

    # --- manifest consistency / freshness ---------------------
    if manifest:
        try:
            verification = verify_manifest(manifest, now=now)
        except (TypeError, ValueError) as exc:
            # Garbage-typed fields (dict/list where a scalar
            # belongs) must block named, never crash the verifier.
            inconsistent.append(
                f"manifest_unverifiable:{type(exc).__name__}")
            verification = {"ok": False, "findings": [],
                            "proof_level": None}
    else:
        verification = {"ok": False, "findings": [],
                        "proof_level": None}
    for finding in verification["findings"]:
        if finding.startswith(("manifest_expired",
                               "captured_at_in_future")):
            blocked.append(finding)
        else:
            inconsistent.append(f"manifest:{finding}")
    if proof == "blocked":
        blocked += [f"manifest_finding:{f}"
                    for f in manifest.get("findings", [])
                    if isinstance(f, str)]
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

    # --- receipt binding --------------------------------------
    if receipt:
        if set(receipt) != _RECEIPT_KEYS:
            inconsistent.append("receipt_keys_mismatch")
        if receipt.get("schema") != RECEIPT_SCHEMA:
            inconsistent.append("receipt_schema_mismatch")
        body = {k: v for k, v in receipt.items()
                if k != "receipt_hash"}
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
                     "select_symbol_requested"):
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
                or not all(isinstance(f, str) and len(f) <= 200
                           for f in producer_findings) \
                or producer_findings != sorted(set(producer_findings)):
            inconsistent.append("producer_findings_malformed")
            producer_findings = []
        if producer_findings:
            blocked += [f"producer:{f}" for f in producer_findings]
            if proof in ("live_terminal", "rehearsal"):
                inconsistent.append("proof_with_producer_findings")

        calls = receipt.get("calls_made")
        if not isinstance(calls, list) \
                or not all(isinstance(c, str) for c in calls):
            inconsistent.append("calls_made_malformed")
            calls = []
        forbidden = [c for c in calls if c not in _READ_ONLY_CALLS]
        if forbidden:
            inconsistent.append(
                "forbidden_calls:" + ",".join(sorted(set(forbidden))))
        if "initialize" in calls and calls.index("initialize") != 0:
            inconsistent.append("initialize_not_first_call")
        if "shutdown" in calls and calls[-1] != "shutdown":
            inconsistent.append("shutdown_not_last_call")
        for call in ("initialize", "shutdown", "terminal_info",
                     "account_info", "symbol_info_tick",
                     "positions_get", "orders_get"):
            if calls.count(call) > 1:
                inconsistent.append(f"call_repeated:{call}")
        if calls.count("symbol_info") > 2:
            inconsistent.append("call_repeated:symbol_info")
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
            if "symbol_select_used" not in producer_findings:
                inconsistent.append(
                    "symbol_select_without_producer_finding")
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
        if set(snapshot) != _SNAPSHOT_KEYS:
            inconsistent.append("snapshot_keys_mismatch")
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
        if identity_key is None:
            owed.append("identity_recompute_owed")
        elif captured is not None:
            try:
                rebuilt = build_manifest(
                    snapshot, now=captured,
                    identity_key=identity_key)
            except (TypeError, ValueError) as exc:
                inconsistent.append(
                    f"snapshot_unverifiable:{type(exc).__name__}")
                rebuilt = None
            if rebuilt is not None and producer_findings \
                    and rebuilt["proof_level"] != "blocked":
                rebuilt = dict(rebuilt)
                rebuilt["findings"] = sorted(set(
                    rebuilt["findings"]
                    + [f"producer:{f}" for f in producer_findings]))
                rebuilt["proof_level"] = "blocked"
                rebuilt_body = {k: v for k, v in rebuilt.items()
                                if k != "manifest_hash"}
                rebuilt["manifest_hash"] = _hash(rebuilt_body)
            if rebuilt is None:
                pass
            elif rebuilt != manifest:
                differing = sorted(
                    k for k in set(rebuilt) | set(manifest)
                    if rebuilt.get(k) != manifest.get(k))
                inconsistent.append(
                    "manifest_recompute_mismatch:"
                    + ",".join(differing))
            else:
                proof_scope = "snapshot_recomputed"

    # --- environment / live / demo-first gates ----------------
    if expected_environment is not None \
            and environment != expected_environment:
        blocked.append(
            f"environment_mismatch:expected_{expected_environment}"
            f"_got_{environment}")
    if require_live and proof != "live_terminal":
        blocked.append(f"require_live_not_met:{proof}")
    if proof != "live_terminal":
        owed.append("host_live_capture_owed")

    demo_required = proof == "live_terminal" \
        and environment == "real" and not _demo_recursion
    demo_satisfied = not demo_required
    demo_scope = "not_required"
    if demo_required:
        demo_scope = "missing"
        if demo_bundle is not None:
            demo_verdict = verify_bundle(
                demo_bundle, now=now, identity_key=identity_key,
                expected_environment="demo", require_live=True,
                _demo_recursion=True)
            if demo_verdict["status"] == "complete" \
                    and demo_verdict["proof_level"] == "live_terminal" \
                    and demo_verdict["environment"] == "demo":
                demo_satisfied = True
                demo_scope = "demo_bundle_reverified"
                if demo_proof_hash is not None \
                        and demo_proof_hash != demo_verdict["bundle_hash"]:
                    demo_satisfied = False
                    blocked.append("demo_proof_hash_mismatch_demo_bundle")
            else:
                blocked.append(
                    "demo_bundle_not_complete_live_demo:"
                    + demo_verdict["status"])
        elif demo_proof_hash is not None:
            if isinstance(demo_proof_hash, str) \
                    and _HEX64.match(demo_proof_hash) \
                    and demo_proof_hash != manifest.get("manifest_hash"):
                demo_satisfied = True
                demo_scope = "demo_proof_hash_only_not_reverified"
                owed.append("demo_bundle_reverify_owed")
            else:
                blocked.append("demo_proof_hash_malformed")
        else:
            blocked.append("demo_first_proof_missing")
    checks["demo_first"] = "pass" if demo_satisfied else "blocked"

    inconsistent = sorted(set(inconsistent))
    blocked = sorted(set(blocked))
    if inconsistent:
        status = "inconsistent"
    elif blocked or proof not in ("live_terminal", "rehearsal"):
        status = "blocked"
        if proof not in ("live_terminal", "rehearsal") \
                and not blocked:
            blocked.append(f"proof_level_not_complete:{proof}")
    else:
        status = "complete"
    bundle_hash = _hash({
        "manifest_hash": manifest.get("manifest_hash")
        if isinstance(manifest.get("manifest_hash"), str) else None,
        "receipt_hash": receipt.get("receipt_hash")
        if isinstance(receipt.get("receipt_hash"), str) else None,
        "snapshot_hash": receipt.get("snapshot_hash")})
    verdict = {
        "schema": SCHEMA,
        "status": status,
        "ok": status == "complete"
        and (not require_live or proof == "live_terminal"),
        "require_live": require_live is True,
        "proof_level": proof if isinstance(proof, str) else None,
        "proof_scope": proof_scope,
        "source": source if isinstance(source, str) else None,
        "environment": environment
        if isinstance(environment, str) else None,
        "symbol": manifest_symbol
        if isinstance(manifest_symbol, str) else None,
        "captured_at": manifest.get("captured_at")
        if isinstance(manifest.get("captured_at"), str) else None,
        "age_seconds_at_verify": age_at_verify,
        "manifest_hash": manifest.get("manifest_hash")
        if isinstance(manifest.get("manifest_hash"), str) else None,
        "receipt_hash": receipt.get("receipt_hash")
        if isinstance(receipt.get("receipt_hash"), str) else None,
        "snapshot_hash": receipt.get("snapshot_hash")
        if isinstance(receipt.get("snapshot_hash"), str) else None,
        "bundle_hash": bundle_hash,
        "demo_first": {"required": demo_required,
                       "satisfied": demo_satisfied,
                       "scope": demo_scope},
        "checks": [{"id": step["id"],
                    "status": checks.get(step["id"], "blocked")}
                   for step in runbook()["steps"]],
        "findings": sorted(set(inconsistent + blocked)),
        "inconsistent_findings": inconsistent,
        "blocked_findings": blocked,
        "owed": sorted(set(owed)),
        "honesty_bound": "Consistency, freshness, read-only "
        "shape, demo-first ordering and recomputation only; "
        "unkeyed hashes and self-declared source cannot prove "
        "capture authenticity. Live proof is the host run.",
        "live_allowed": False,
        "promotion_authorized": False,
    }
    verdict["verdict_hash"] = _hash(verdict)
    return verdict
