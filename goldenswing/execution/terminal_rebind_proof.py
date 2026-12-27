"""Mint rebind proofs from the exact bundles they cover.

The proof fields are derived from the two kept bundles --
environment, symbol, login/server HMACs, bundle hashes --
never typed by the operator, so a proof cannot silently
name a different transition than the bundles in hand.
Both identity keys stay operator-held (the CLI reads them
from pinned environment variables only). Minting attests
the operator held both keys and pairs the identity HMACs
across the rotation; it never proves capture authenticity,
never proves same-login, and ``live_allowed`` stays False.

Refusals are named ``ValueError``\\ s: legacy unlabelled
bundles (no ``key_id``) cannot be generation-pinned and
refuse; manifest/receipt ``key_id`` must agree with each
other and with the generation of the key supplied for
that side; symbol must match exactly; same-environment
proofs require equal environments, demo proofs require
demo -> real; ``rebound_at`` is operator-declared and
must fall strictly between the two captures (stricter
than the same-environment cover check, which allows the
endpoints). The minted proof is self-verified against
the key map before it is returned.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from goldenswing.execution.terminal_evidence import (
    KEY_ID_RE, identity_key_bytes, identity_key_id,
    identity_key_map, make_demo_key_rebind_proof,
    make_key_rebind_proof, verify_demo_key_rebind_proof,
    verify_key_rebind_proof)
from goldenswing.execution.terminal_snapshot_archive import (
    rebind_covers)
from goldenswing.execution.terminal_snapshot_runbook import (
    verify_bundle)

_HEX64 = re.compile(r"^[0-9a-f]{64}\Z")
_ENVIRONMENTS = ("demo", "real", "contest")
_SYMBOL_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}\Z")
# The demo-first gate is judged by the archive/core
# verifier with the proof in hand; minting must not
# circularly require it. Every other blocked/inconsistent
# finding at capture refuses the mint.
_MINT_EXCUSED_BLOCKED = {"demo_first_proof_missing"}


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(
            value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _bundle_hash(manifest, receipt):
    # The verdict bundle_hash definition, shared with the
    # runbook/archive cover checks.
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


def _side(bundle, side, key):
    """Derived proof fields for one bundle, or named refusal."""
    if not isinstance(bundle, dict) \
            or not isinstance(bundle.get("manifest"), dict) \
            or not isinstance(bundle.get("receipt"), dict):
        raise ValueError(f"{side}_bundle_not_object")
    manifest, receipt = bundle["manifest"], bundle["receipt"]
    account = manifest.get("account") \
        if isinstance(manifest.get("account"), dict) else {}
    terminal = manifest.get("terminal") \
        if isinstance(manifest.get("terminal"), dict) else {}
    symbol_obj = manifest.get("symbol") \
        if isinstance(manifest.get("symbol"), dict) else {}
    raw, finding = identity_key_bytes(key)
    if raw is None:
        raise ValueError(f"{side}_key:{finding}")
    key_id = manifest.get("key_id")
    if not isinstance(key_id, str) \
            or not KEY_ID_RE.match(key_id):
        raise ValueError(f"{side}_bundle_key_id_unlabelled")
    if receipt.get("key_id") != key_id:
        raise ValueError(f"{side}_receipt_key_id_mismatch")
    if identity_key_id(raw) != key_id:
        raise ValueError(f"{side}_key_generation_mismatch")
    environment = account.get("environment")
    symbol = symbol_obj.get("name")
    login_hmac = account.get("login_hmac")
    server_hmac = terminal.get("server_hmac")
    captured = _parse_time(manifest.get("captured_at"))
    if environment not in _ENVIRONMENTS:
        raise ValueError(f"{side}_environment_unknown")
    if not isinstance(symbol, str) \
            or not _SYMBOL_OK.match(symbol):
        raise ValueError(f"{side}_symbol_invalid")
    if not isinstance(login_hmac, str) \
            or not _HEX64.match(login_hmac) \
            or not isinstance(server_hmac, str) \
            or not _HEX64.match(server_hmac):
        raise ValueError(f"{side}_identity_hmac_unbound")
    if captured is None:
        raise ValueError(f"{side}_captured_at_invalid")
    for field, value in (
            ("manifest_hash", manifest.get("manifest_hash")),
            ("receipt_hash", receipt.get("receipt_hash"))):
        if not isinstance(value, str) \
                or not _HEX64.match(value):
            raise ValueError(f"{side}_{field}_invalid")
    # Dual-signing unverified JSON would launder spliced
    # identity blocks: the bundle must verify complete at
    # its own capture under its own key (pair binding,
    # receipt HMAC, v2 identity binding, hashes), with
    # only the demo-first gate excused as circular.
    verdict = verify_bundle(bundle, now=captured,
                            identity_key=key)
    blocked = set(verdict.get("blocked_findings") or [])
    if verdict.get("inconsistent_findings") \
            or blocked - _MINT_EXCUSED_BLOCKED \
            or verdict.get("proof_level") != "live_terminal":
        raise ValueError(f"{side}_bundle_not_verified_at_capture")
    return {
        "environment": environment, "symbol": symbol,
        "login_hmac": login_hmac, "server_hmac": server_hmac,
        "captured": captured, "key_id": key_id,
        "bundle_hash": _bundle_hash(manifest, receipt)}


def mint_rebind_proof(old_bundle, new_bundle, *, old_key,
                      new_key, rebound_at, demo=False,
                      now=None):
    """Dual-signed proof covering old -> new, or refusal.

    ``demo=True`` mints the distinct demo(old generation)
    -> real(active generation) schema; without it the two
    bundles must share one environment. ``rebound_at`` is
    the operator-declared rotation instant (ISO, tz-aware)
    strictly between the captures.
    """
    old = _side(old_bundle, "old", old_key)
    new = _side(new_bundle, "new", new_key)
    if old["key_id"] == new["key_id"]:
        raise ValueError("rebind_same_generation")
    if old["symbol"] != new["symbol"]:
        raise ValueError("rebind_symbol_mismatch")
    if old["bundle_hash"] == new["bundle_hash"]:
        raise ValueError("rebind_same_bundle")
    if old["login_hmac"] == new["login_hmac"] \
            or old["server_hmac"] == new["server_hmac"]:
        # HMACs under different keys cannot honestly be
        # equal; equality is a copied/spliced identity.
        raise ValueError("rebind_identity_hmac_copied")
    if demo:
        if old["environment"] != "demo" \
                or new["environment"] != "real":
            raise ValueError(
                "demo_rebind_requires_demo_to_real")
    elif old["environment"] != new["environment"]:
        raise ValueError(
            "rebind_environment_mismatch_use_demo")
    if demo and (new["captured"] - old["captured"]
                 ).total_seconds() > 86400:
        raise ValueError("demo_rebind_gap_exceeds_86400")
    rebound = _parse_time(rebound_at)
    if rebound is None:
        raise ValueError("rebound_at_invalid")
    mint_now = now or datetime.now(timezone.utc)
    if (rebound - mint_now).total_seconds() > 300:
        raise ValueError("rebound_at_in_future")
    if old["captured"] >= new["captured"]:
        raise ValueError("rebind_captures_not_ordered")
    if (new["captured"] - mint_now).total_seconds() > 60:
        raise ValueError("new_capture_in_future")
    # Consumer-exact bounds: demo strict, same-environment
    # inclusive (rebind_covers; the two-proof recap
    # sequence mints rebound_at == demo_recap capture).
    if demo:
        inside = old["captured"] < rebound < new["captured"]
    else:
        inside = old["captured"] <= rebound <= new["captured"]
    if not inside:
        raise ValueError(
            "rebound_at_not_between_captures")
    fields = dict(
        old_key=old_key, new_key=new_key,
        symbol=old["symbol"],
        old_login_hmac=old["login_hmac"],
        old_server_hmac=old["server_hmac"],
        new_login_hmac=new["login_hmac"],
        new_server_hmac=new["server_hmac"],
        old_bundle_hash=old["bundle_hash"],
        new_bundle_hash=new["bundle_hash"],
        rebound_at=rebound.isoformat())
    if demo:
        proof = make_demo_key_rebind_proof(**fields)
        verify = verify_demo_key_rebind_proof
    else:
        proof = make_key_rebind_proof(
            environment=old["environment"], **fields)
        verify = verify_key_rebind_proof
    key_map = identity_key_map(new_key, old_key)
    if not verify(proof, key_map):
        raise ValueError("minted_proof_self_verify_failed")
    # Mint-then-verify-cover: a proof that does not cover
    # this exact transition is decorative; refuse it here
    # instead of blocking by name at audit time.
    if demo:
        verdict = verify_bundle(
            new_bundle, now=new["captured"],
            identity_key=new_key, identity_keys=key_map,
            demo_bundle=old_bundle,
            allow_demo_identity_change=True,
            demo_rebind_proofs=[proof])
        if verdict.get("demo_first", {}).get("scope") != \
                "demo_bundle_reverified_rebind_attested":
            raise ValueError("minted_proof_does_not_cover")
    elif not rebind_covers(
            [proof], key_map,
            environment=old["environment"],
            old_key_id=old["key_id"],
            new_key_id=new["key_id"],
            old_login_hmac=old["login_hmac"],
            old_server_hmac=old["server_hmac"],
            new_login_hmac=new["login_hmac"],
            new_server_hmac=new["server_hmac"],
            symbol=old["symbol"],
            old_bundle_hash=old["bundle_hash"],
            new_bundle_hash=new["bundle_hash"],
            old_captured=old["captured"],
            new_captured=new["captured"]):
        raise ValueError("minted_proof_does_not_cover")
    return proof
