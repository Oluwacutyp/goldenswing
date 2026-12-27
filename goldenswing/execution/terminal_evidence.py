"""Terminal evidence manifest: consistency-checked, honestly scoped.

Fake-terminal rehearsal proves request *shape*.  It can never prove a
real terminal was connected, what broker symbol spec it quoted, or
what positions/orders it held.  This module classifies a captured
terminal snapshot and binds it into a manifest:

- ``live_terminal`` only when the snapshot declares a live-terminal
  source, a connected terminal, a fresh capture, a fresh tick with a
  sane spread, a named account environment (demo/real/contest, never
  blurred), a bound account/server identity, reconciled account
  amounts, a *valid, tradable* symbol spec (digits/point and volume
  grid consistent), and well-shaped positions/orders with unique
  tickets -- with zero findings.
- ``rehearsal`` only for a complete, finding-free fake-terminal
  capture.  A fake capture that is stale, disconnected, or incomplete
  is ``blocked``, not rehearsal.
- ``blocked`` with named findings otherwise.

Honesty bound (Striker Breaker, PR #9): the manifest hash is an
unkeyed SHA-256 checksum and ``source`` is self-declared -- nothing
in this repo captures a snapshot from a real terminal yet, so a
hand-written snapshot can classify ``live_terminal`` by construction.
``verify_manifest`` therefore proves *internal consistency and
freshness*, never authenticity of capture: exact key sets, proof vs
source/findings/connected/environment agreement, spec/account/tick/
book field validity re-derived with the same helpers build uses,
``age_seconds`` bound to ``built_at - captured_at``, embedded
sanitised book rows bound to their counts and hashes, tick bound +
fresh, and age at verify time.  A ``blocked`` manifest verifies ok
only when it is honestly blocked: every field problem re-derived at
verify time must already be named in its declared findings, so
garbage fields hiding behind unrelated findings fail named.  Live
proof stays owed until a real snapshot producer runs against a
demo/real terminal.  ``terminal_snapshot.py`` is the capture
producer (read-only, attach-only; injected fakes can only
rehearse): a ``live_terminal`` manifest must carry its
``producer_receipt_hash`` (bound both ways and checked pairwise by
``terminal_snapshot.verify_pair``), so a hand-written live snapshot
built directly here blocks as ``producer_receipt_unbound``.  That
binding is not downstream authentication on its own -- the receipt
hash is unkeyed, so a fabricated matching receipt+manifest pair is
only caught when ``verify_pair`` checks the identity-key HMAC.
Account login and server spelling canonicalises first
(identity_canon, same rules as export identity) and are
HMAC-bound with a caller-supplied
identity key of at least 32 bytes (never echoed, not
dictionary-reversible without the key); a missing, empty, short, or
wrong-typed key leaves identity unbound and blocks by name.  Findings never
echo raw snapshot values.  ``promotion_authorized`` and
``live_allowed`` are always False -- forecast/execution gates own
that decision.

Identity HMACs are labelled with ``key_id`` (non-secret
key-generation fingerprint, same scheme as forecast
provenance): rotation reads as a named generation change,
never an identity change. Legacy unlabelled manifests
verify as unknown generation. Schema /2 embeds the sanitised book rows and ``built_at`` so counts,
hashes, and age are bindable at verify time, and carries
``producer_receipt_hash``; /1 manifests fail named (schema/keys
mismatch) rather than verifying on trust.  Books over
``MAX_BOOK_ROWS`` block named, never truncated.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from datetime import datetime, timezone

from ..identity_canon import canonical_login, canonical_server

SCHEMA = "goldenswing-terminal-evidence/2"
MAX_AGE_SECONDS = 900
MAX_TICK_AGE_SECONDS = 900
# A spread wider than 10% of bid is a broken/illiquid quote, not
# terminal evidence (probe leg: bid 100 / ask 10000).
MAX_SPREAD_FRACTION = 0.10
MIN_IDENTITY_KEY_BYTES = 32
MAX_BOOK_ROWS = 10_000
_SOURCES = {"live_terminal", "fake_terminal", "rehearsal"}
_ENVIRONMENTS = {"demo", "real", "contest"}
_SYMBOL_FIELDS = ("digits", "point", "volume_min", "volume_max",
                  "volume_step", "trade_mode", "filling_mode",
                  "trade_stops_level", "trade_freeze_level")
_INT_SYMBOL_FIELDS = ("digits", "trade_mode", "filling_mode",
                      "trade_stops_level", "trade_freeze_level")
# MT5 SYMBOL_TRADE_MODE: 0 disabled, 1 long-only, 2 short-only,
# 3 close-only, 4 full.  Only modes that can open a position are
# tradable evidence; disabled/close-only block named.
_TRADE_MODES = {0, 1, 2, 3, 4}
_TRADABLE_MODES = {1, 2, 4}
_TOP_KEYS = {"schema", "proof_level", "source", "captured_at",
             "built_at", "age_seconds", "terminal", "account",
             "symbol", "tick", "positions", "orders",
             "positions_count", "orders_count", "positions_hash",
             "orders_hash", "findings", "live_allowed",
             "promotion_authorized", "producer_receipt_hash",
             "key_id", "identity_binding_hmac",
             "manifest_hash"}
# Legacy manifests (pre-key_id) verify as unknown
# generation: consistency proof loses/gains nothing, and
# stripping the label only demotes a bundle to legacy.
_LEGACY_TOP_KEYS = _TOP_KEYS - {"key_id",
                                "identity_binding_hmac"}
# Intermediate legacy: key_id labelled, pre-binding.
_LEGACY_BINDING_TOP_KEYS = _TOP_KEYS - {
    "identity_binding_hmac"}
KEY_ID_RE = re.compile(r"^gsik1-[0-9a-f]{16}\Z")
_HEX64 = re.compile(r"^[0-9a-f]{64}\Z")
# Declared build findings that explain an unbound identity at verify
# time (the manifest carries only HMACs, never the cause).
_IDENTITY_CAUSES = {"identity_key_missing", "account_login_missing",
                    "terminal_server_missing"}
_IDENTITY_CAUSE_PREFIXES = ("identity_key_too_short",
                            "identity_key_invalid_type")
# Book row schema.  ticket/symbol are required; every other known
# field is validated when present.  Unknown fields block named and
# are dropped from the embedded sanitised rows (never echoed).
_ROW_FIELDS = {
    "ticket", "symbol", "type", "volume", "volume_initial",
    "volume_current", "price_open", "price_current",
    "price_stoplimit", "sl", "tp", "profit", "swap", "commission",
    "magic", "comment", "external_id", "time", "time_setup",
    "state", "position_id", "identifier", "reason"}
_POSITION_TYPES = {0, 1}
_ORDER_TYPES = {0, 1, 2, 3, 4, 5, 6, 7}
_POSITION_TYPE_NAMES = {"buy", "sell"}
_ORDER_TYPE_NAMES = {"buy", "sell", "buy_limit", "sell_limit",
                     "buy_stop", "sell_stop", "buy_stop_limit",
                     "sell_stop_limit"}
# Fields dropped from embedded rows even when valid: free text can
# carry anything and is not evidence.
_ROW_DROPPED = {"comment", "external_id"}


def _safe(value, depth=0):
    """JSON-safe form for hashing: never bare NaN/Inf, never crash.

    Valid JSON values pass through unchanged (hashes of genuine
    manifests are stable); non-finite floats, non-string dict keys,
    exotic objects and pathological nesting become named markers so
    a forged/garbage claim hashes to a mismatch, not a crash or a
    bare ``NaN`` token.
    """
    if depth > 50:
        return {"__too_deep__": True}
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        return {"__non_finite__":
                "nan" if math.isnan(value)
                else "inf" if value > 0 else "-inf"}
    if isinstance(value, dict):
        return {(k if isinstance(k, str)
                 else f"__key__:{type(k).__name__}"):
                _safe(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(v, depth + 1) for v in value]
    return {"__type__": type(value).__name__}


def _canonical(value) -> str:
    return json.dumps(_safe(value), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False)


def _hash(value) -> str:
    """Checksum that never crashes on hostile nesting/key types.

    Unserialisable values hash to a fixed sentinel; the manifest
    carrying them is blocked by its field findings regardless.
    """
    try:
        return hashlib.sha256(_canonical(value).encode()).hexdigest()
    except (RecursionError, TypeError, ValueError):
        return hashlib.sha256(b"unhashable-value").hexdigest()


def identity_key_bytes(key):
    """(key_bytes, finding): validated identity key or named refusal.

    ``None``/empty/whitespace-only is missing; a non-str/bytes key
    is invalid by type (never fed to HMAC, where it crashed);
    fewer than ``MIN_IDENTITY_KEY_BYTES`` bytes is too short to
    bind a small-space login against dictionary reversal.
    """
    if key is None or (isinstance(key, str) and not key.strip()) \
            or (isinstance(key, (bytes, bytearray)) and not key):
        return None, "identity_key_missing"
    if isinstance(key, str):
        raw = key.encode("utf-8")
    elif isinstance(key, (bytes, bytearray)):
        raw = bytes(key)
    else:
        return None, f"identity_key_invalid_type:{type(key).__name__}"
    if len(raw) < MIN_IDENTITY_KEY_BYTES:
        return None, (f"identity_key_too_short:{len(raw)}"
                      f"<{MIN_IDENTITY_KEY_BYTES}")
    return raw, None


def identity_key_id(key_bytes):
    """Non-secret fingerprint naming the key generation.

    Identical scheme/domain to forecast provenance
    (``gsik1-`` + 16 hex of SHA-256 over a labelled
    domain string and the key) so export and terminal
    identities name the same generation. Duplicated
    here, not imported: execution must not pull the
    forecast stack. A cross-test pins equality.
    """
    if not isinstance(key_bytes, (bytes, bytearray)) \
            or len(key_bytes) < MIN_IDENTITY_KEY_BYTES:
        return None
    digest = hashlib.sha256(
        b"gs-identity-key-id-v1:" + key_bytes).hexdigest()
    return f"gsik1-{digest[:16]}"


def identity_key_map(active_key, *previous_keys):
    """{key_id: key_bytes} verify map; active first.

    Operator-pinned only: labels are derived from the keys
    themselves, never caller-asserted, so a map entry cannot
    relabel an attacker key as a retired generation. Short
    keys and two different keys colliding on one 64-bit
    key_id fingerprint raise ValueError (fail closed, never
    silently shadow). Retired keys verify old bundles only;
    signing/minting stays active-key-only everywhere.
    """
    result = {}
    for key in (active_key, *previous_keys):
        raw, finding = identity_key_bytes(key)
        if raw is None:
            raise ValueError(f"identity_key_map:{finding}")
        kid = identity_key_id(raw)
        if kid in result and result[kid] != raw:
            raise ValueError("identity_key_map:key_id_collision")
        result[kid] = raw
    return result


REBIND_SCHEMA = "goldenswing-identity-key-rebind/1"
# /2 additionally dual-signs the archive adjacency the
# mint was checked against (index_hash/head/sequences/
# entry_count), so the archive audit -- the consumer --
# can require the matching index instead of trusting a
# mint-time stderr line. /1 carries no adjacency claim:
# archive-blocked by name, never adjacency-proven.
REBIND_SCHEMA_V2 = "goldenswing-identity-key-rebind/2"
_REBIND_FIELDS = {
    "schema", "old_key_id", "new_key_id", "environment",
    "symbol", "old_login_hmac", "old_server_hmac",
    "new_login_hmac", "new_server_hmac", "old_bundle_hash",
    "new_bundle_hash", "rebound_at", "claim_scope",
    "capture_authenticity_proven", "live_allowed",
    "promotion_authorized", "hmac_old", "hmac_new"}
_REBIND_FIELDS_V2 = _REBIND_FIELDS | {"adjacency"}
_ADJACENCY_FIELDS = {
    "index_hash", "head_entry_hash", "old_sequence",
    "new_sequence", "entry_count"}


def valid_adjacency_binding(value) -> bool:
    """Exact shape of a signed adjacency binding."""
    if not isinstance(value, dict) \
            or set(value) != _ADJACENCY_FIELDS:
        return False
    hex64 = re.compile(r"[0-9a-f]{64}\Z")
    seqs = (value.get("old_sequence"),
            value.get("new_sequence"),
            value.get("entry_count"))
    return isinstance(value.get("index_hash"), str) \
        and bool(hex64.match(value["index_hash"])) \
        and isinstance(value.get("head_entry_hash"), str) \
        and bool(hex64.match(value["head_entry_hash"])) \
        and all(isinstance(v, int)
                and not isinstance(v, bool) for v in seqs) \
        and 0 <= seqs[0] < seqs[1] < seqs[2] <= 1000


def proof_adjacency(proof):
    """Signed adjacency binding of a /2 proof, else None.

    Shape only -- callers must still verify the proof
    HMACs; an unverified adjacency dict is decoration."""
    if isinstance(proof, dict) \
            and proof.get("schema") in (
                REBIND_SCHEMA_V2, DEMO_REBIND_SCHEMA_V2) \
            and valid_adjacency_binding(
                proof.get("adjacency")):
        return proof["adjacency"]
    return None


def _rebind_hmac(raw, side, body):
    version = "v2" if body.get("schema") == \
        REBIND_SCHEMA_V2 else "v1"
    return hmac.new(
        raw,
        f"gs-identity-key-rebind-{version}:{side}:".encode()
        + _canonical(body).encode(),
        hashlib.sha256).hexdigest()


def make_key_rebind_proof(*, old_key, new_key, environment,
                          symbol, old_login_hmac,
                          old_server_hmac, new_login_hmac,
                          new_server_hmac, old_bundle_hash,
                          new_bundle_hash, rebound_at,
                          adjacency=None):
    """Dual-signed rotation attestation (operator-held keys).

    Proves one operator held both keys and attests the
    login/server HMAC pairing across the rotation; it does
    not prove same-login from HMACs alone and never proves
    capture authenticity. Raises ValueError on junk input.
    """
    old_raw, f1 = identity_key_bytes(old_key)
    new_raw, f2 = identity_key_bytes(new_key)
    if old_raw is None or new_raw is None:
        raise ValueError(f"rebind_key:{f1 or f2}")
    if old_raw == new_raw:
        raise ValueError("rebind_same_key")
    hexes = (old_login_hmac, old_server_hmac, new_login_hmac,
             new_server_hmac, old_bundle_hash, new_bundle_hash)
    if environment not in ("demo", "real", "contest") \
            or not isinstance(symbol, str) or not symbol \
            or len(symbol) > 32 \
            or not isinstance(rebound_at, str) \
            or _parse_time(rebound_at) is None \
            or adjacency is not None \
            and not valid_adjacency_binding(adjacency) \
            or any(not isinstance(h, str)
                   or not re.fullmatch(r"[0-9a-f]{64}", h)
                   for h in hexes):
        raise ValueError("rebind_fields_invalid")
    body = {
        "schema": REBIND_SCHEMA_V2 if adjacency is not None
        else REBIND_SCHEMA,
        "old_key_id": identity_key_id(old_raw),
        "new_key_id": identity_key_id(new_raw),
        "environment": environment, "symbol": symbol,
        "old_login_hmac": old_login_hmac,
        "old_server_hmac": old_server_hmac,
        "new_login_hmac": new_login_hmac,
        "new_server_hmac": new_server_hmac,
        "old_bundle_hash": old_bundle_hash,
        "new_bundle_hash": new_bundle_hash,
        "rebound_at": rebound_at,
        "claim_scope":
            "operator_attested_rotation_consistency_only_"
            "not_capture_authenticity",
        "capture_authenticity_proven": False,
        "live_allowed": False, "promotion_authorized": False}
    if adjacency is not None:
        body["adjacency"] = dict(adjacency)
    _hmac_old = _rebind_hmac(old_raw, "old", body)
    _hmac_new = _rebind_hmac(new_raw, "new", body)
    body["hmac_old"] = _hmac_old
    body["hmac_new"] = _hmac_new
    return body


def verify_key_rebind_proof(proof, key_map) -> bool:
    """True only if both generations in the operator map
    dual-signed this exact body. Labels select keys; the
    HMACs are the authority. Unknown generation, transplant,
    replay under other labels, or any extra/missing field
    refuses."""
    if not isinstance(proof, dict) \
            or proof.get("schema") not in (
                REBIND_SCHEMA, REBIND_SCHEMA_V2) \
            or set(proof) != (
                _REBIND_FIELDS_V2
                if proof.get("schema") == REBIND_SCHEMA_V2
                else _REBIND_FIELDS) \
            or proof.get("schema") == REBIND_SCHEMA_V2 \
            and not valid_adjacency_binding(
                proof.get("adjacency")) \
            or proof.get("capture_authenticity_proven") is not False \
            or proof.get("live_allowed") is not False \
            or proof.get("promotion_authorized") is not False \
            or proof.get("claim_scope") != (
                "operator_attested_rotation_consistency_only_"
                "not_capture_authenticity") \
            or not isinstance(key_map, dict):
        return False
    # Signed-but-malformed fails closed: every field must
    # carry the shape make_key_rebind_proof emits, so a
    # garbage rebound_at/symbol/hash can never verify and
    # then silently disable expiry or transition binding.
    _hex64 = re.compile(r"[0-9a-f]{64}\Z")
    if proof.get("environment") not in (
            "demo", "real", "contest") \
            or not isinstance(proof.get("symbol"), str) \
            or not proof["symbol"] \
            or len(proof["symbol"]) > 32 \
            or not isinstance(proof.get("old_key_id"), str) \
            or not KEY_ID_RE.match(proof["old_key_id"]) \
            or not isinstance(proof.get("new_key_id"), str) \
            or not KEY_ID_RE.match(proof["new_key_id"]) \
            or _parse_time(proof.get("rebound_at")) is None \
            or any(not isinstance(proof.get(f), str)
                   or not _hex64.match(proof[f])
                   for f in ("old_login_hmac", "old_server_hmac",
                             "new_login_hmac", "new_server_hmac",
                             "old_bundle_hash", "new_bundle_hash",
                             "hmac_old", "hmac_new")):
        return False
    old_raw = key_map.get(proof.get("old_key_id"))
    new_raw = key_map.get(proof.get("new_key_id"))
    if old_raw is None or new_raw is None \
            or identity_key_id(old_raw) != proof["old_key_id"] \
            or identity_key_id(new_raw) != proof["new_key_id"] \
            or proof["old_key_id"] == proof["new_key_id"]:
        return False
    body = {k: v for k, v in proof.items()
            if k not in ("hmac_old", "hmac_new")}
    try:
        return hmac.compare_digest(
            _rebind_hmac(old_raw, "old", body),
            proof["hmac_old"]) and hmac.compare_digest(
            _rebind_hmac(new_raw, "new", body),
            proof["hmac_new"])
    except (TypeError, ValueError, RecursionError):
        return False


# Demo-first rotation proof: a demo bundle captured under
# the retired generation and the first real bundle captured
# under the active generation. This is deliberately NOT
# the same-environment rebind schema above -- that proof
# carries one environment, so reusing it demo->real would
# mislabel one side's login/server HMACs. This schema
# names both environments, binds the exact demo and real
# bundle hashes, and is dual-signed under both keys. It
# attests the operator held both keys and pairs the demo
# identity HMACs to the real identity HMACs across the
# rotation; it never proves capture authenticity, never
# proves same-login (demo/real logins normally differ),
# and never substitutes for re-capturing the demo under
# the active generation for archive current-evidence.
DEMO_REBIND_SCHEMA = "goldenswing-demo-identity-key-rebind/1"
DEMO_REBIND_SCHEMA_V2 = \
    "goldenswing-demo-identity-key-rebind/2"
_DEMO_REBIND_FIELDS = {
    "schema", "old_key_id", "new_key_id",
    "old_environment", "new_environment", "symbol",
    "old_login_hmac", "old_server_hmac",
    "new_login_hmac", "new_server_hmac", "old_bundle_hash",
    "new_bundle_hash", "rebound_at", "claim_scope",
    "capture_authenticity_proven", "live_allowed",
    "promotion_authorized", "hmac_old", "hmac_new"}
_DEMO_REBIND_FIELDS_V2 = _DEMO_REBIND_FIELDS | {"adjacency"}
_DEMO_REBIND_CLAIM_SCOPE = (
    "operator_attested_demo_first_rotation_"
    "consistency_only_not_capture_authenticity")


def _demo_rebind_hmac(raw, side, body):
    version = "v2" if body.get("schema") == \
        DEMO_REBIND_SCHEMA_V2 else "v1"
    return hmac.new(
        raw,
        f"gs-demo-identity-key-rebind-{version}:{side}:"
        .encode() + _canonical(body).encode(),
        hashlib.sha256).hexdigest()


def make_demo_key_rebind_proof(
        *, old_key, new_key, symbol, old_login_hmac,
        old_server_hmac, new_login_hmac, new_server_hmac,
        old_bundle_hash, new_bundle_hash, rebound_at,
        adjacency=None):
    """Dual-signed demo(old gen) -> real(new gen) attestation.

    ``old_bundle_hash`` is the demo bundle hash and
    ``new_bundle_hash`` the real bundle hash (the runbook
    verdict ``bundle_hash`` definition); both are authority,
    not decoration -- a proof minted for any other pair of
    bundles covers nothing. Raises ValueError on junk.
    """
    old_raw, f1 = identity_key_bytes(old_key)
    new_raw, f2 = identity_key_bytes(new_key)
    if old_raw is None or new_raw is None:
        raise ValueError(f"demo_rebind_key:{f1 or f2}")
    if old_raw == new_raw:
        raise ValueError("demo_rebind_same_key")
    hexes = (old_login_hmac, old_server_hmac, new_login_hmac,
             new_server_hmac, old_bundle_hash, new_bundle_hash)
    if not isinstance(symbol, str) or not symbol \
            or len(symbol) > 32 \
            or not isinstance(rebound_at, str) \
            or _parse_time(rebound_at) is None \
            or adjacency is not None \
            and not valid_adjacency_binding(adjacency) \
            or old_bundle_hash == new_bundle_hash \
            or any(not isinstance(h, str)
                   or not re.fullmatch(r"[0-9a-f]{64}", h)
                   for h in hexes):
        raise ValueError("demo_rebind_fields_invalid")
    body = {
        "schema": DEMO_REBIND_SCHEMA_V2
        if adjacency is not None else DEMO_REBIND_SCHEMA,
        "old_key_id": identity_key_id(old_raw),
        "new_key_id": identity_key_id(new_raw),
        "old_environment": "demo",
        "new_environment": "real",
        "symbol": symbol,
        "old_login_hmac": old_login_hmac,
        "old_server_hmac": old_server_hmac,
        "new_login_hmac": new_login_hmac,
        "new_server_hmac": new_server_hmac,
        "old_bundle_hash": old_bundle_hash,
        "new_bundle_hash": new_bundle_hash,
        "rebound_at": rebound_at,
        "claim_scope": _DEMO_REBIND_CLAIM_SCOPE,
        "capture_authenticity_proven": False,
        "live_allowed": False, "promotion_authorized": False}
    if adjacency is not None:
        body["adjacency"] = dict(adjacency)
    _hmac_old = _demo_rebind_hmac(old_raw, "old", body)
    _hmac_new = _demo_rebind_hmac(new_raw, "new", body)
    body["hmac_old"] = _hmac_old
    body["hmac_new"] = _hmac_new
    return body


def verify_demo_key_rebind_proof(proof, key_map) -> bool:
    """True only if both generations in the operator map
    dual-signed this exact demo->real body. Same fail-closed
    shape discipline as the same-environment proof: exact
    field set, environments pinned demo->real, malformed
    signed fields refuse, labels select keys and the HMACs
    are the authority."""
    if not isinstance(proof, dict) \
            or proof.get("schema") not in (
                DEMO_REBIND_SCHEMA, DEMO_REBIND_SCHEMA_V2) \
            or set(proof) != (
                _DEMO_REBIND_FIELDS_V2
                if proof.get("schema")
                == DEMO_REBIND_SCHEMA_V2
                else _DEMO_REBIND_FIELDS) \
            or proof.get("schema") == DEMO_REBIND_SCHEMA_V2 \
            and not valid_adjacency_binding(
                proof.get("adjacency")) \
            or proof.get("old_environment") != "demo" \
            or proof.get("new_environment") != "real" \
            or proof.get("capture_authenticity_proven") is not False \
            or proof.get("live_allowed") is not False \
            or proof.get("promotion_authorized") is not False \
            or proof.get("claim_scope") != _DEMO_REBIND_CLAIM_SCOPE \
            or not isinstance(key_map, dict):
        return False
    _hex64 = re.compile(r"[0-9a-f]{64}\Z")
    if not isinstance(proof.get("symbol"), str) \
            or not proof["symbol"] \
            or len(proof["symbol"]) > 32 \
            or not isinstance(proof.get("old_key_id"), str) \
            or not KEY_ID_RE.match(proof["old_key_id"]) \
            or not isinstance(proof.get("new_key_id"), str) \
            or not KEY_ID_RE.match(proof["new_key_id"]) \
            or proof["old_key_id"] == proof["new_key_id"] \
            or proof.get("old_bundle_hash") \
            == proof.get("new_bundle_hash") \
            or _parse_time(proof.get("rebound_at")) is None \
            or any(not isinstance(proof.get(f), str)
                   or not _hex64.match(proof[f])
                   for f in ("old_login_hmac", "old_server_hmac",
                             "new_login_hmac", "new_server_hmac",
                             "old_bundle_hash", "new_bundle_hash",
                             "hmac_old", "hmac_new")):
        return False
    old_raw = key_map.get(proof.get("old_key_id"))
    new_raw = key_map.get(proof.get("new_key_id"))
    if old_raw is None or new_raw is None \
            or identity_key_id(old_raw) != proof["old_key_id"] \
            or identity_key_id(new_raw) != proof["new_key_id"]:
        return False
    body = {k: v for k, v in proof.items()
            if k not in ("hmac_old", "hmac_new")}
    try:
        return hmac.compare_digest(
            _demo_rebind_hmac(old_raw, "old", body),
            proof["hmac_old"]) and hmac.compare_digest(
            _demo_rebind_hmac(new_raw, "new", body),
            proof["hmac_new"])
    except (TypeError, ValueError, RecursionError):
        return False


def _identity_hmac(key_bytes, label, value):
    if key_bytes is None:
        return None
    return hmac.new(key_bytes, f"{label}:{value}".encode(),
                    hashlib.sha256).hexdigest()


_SPEC_UNSET = object()


def canonical_symbol_spec(digits, point):
    """(digits, point) quoting spec, coherent or unknown.

    Exactly the archive index rule: int digits 0..8 and a
    finite positive point within 1e-6 relative of
    10**-digits canonicalise to (digits, 10**-digits) --
    tolerance neighbours and int/float point spellings are
    one spec, one HMAC. Anything else (bool/float digits,
    incoherent pair, missing) is unknown (None, None),
    never incoherent verbatim.
    """
    if type(digits) is not int or not 0 <= digits <= 8:
        return None, None
    # Bound before float(): a huge-int point (10**5000)
    # must read unknown, never OverflowError. Digits
    # 0..8 => coherent point <= 1, so int point > 1 is
    # incoherent by construction.
    if type(point) is int and not 0 < point <= 1:
        return None, None
    if type(point) not in (int, float) \
            or not math.isfinite(float(point)) \
            or float(point) <= 0:
        return None, None
    expected = 10.0 ** -digits
    if abs(float(point) - expected) > 1e-6 * expected:
        return None, None
    return digits, expected


def identity_binding_hmac(key_bytes, *, environment, symbol,
                          login_hmac, server_hmac, key_id,
                          currency=None, terminal_build=None,
                          source=None, captured_at=None,
                          producer_receipt_hash=None,
                          symbol_digits=_SPEC_UNSET,
                          symbol_point=_SPEC_UNSET):
    """Bind identity HMACs to this bundle's context.

    login/server HMACs alone are context-free: a demo
    identity block transplanted into a real manifest (or
    another symbol/capture) rehashes clean. This HMAC
    ties them to environment+symbol+currency+build+
    generation under the identity key, so a
    transplant without the key fails by name. Legacy
    manifests without it dual-accept as unbound/owed.

    v2 (any of source/captured_at/producer_receipt_hash
    supplied) also binds the capture context, so a
    same-environment identity splice across captures,
    sources, or producer receipts fails by name too.
    v1 bindings dual-accept at verify as owed, never as
    capture-bound proof.

    v3 (symbol_digits/symbol_point supplied, as
    build_manifest always does) also binds the canonical
    quoting spec: name alone let an identity block minted
    at digits 2/point 0.01 transplant into a same-name
    digits 3/point 0.001 manifest (10x friction
    repricing) and recompute clean. v2 bindings
    dual-accept at verify as owed, never as spec-bound
    proof. Omitting both spec args reproduces the legacy
    v1/v2 HMACs exactly, for verify-side dual-accept only.
    """
    if key_bytes is None:
        return None
    # Bounded-or-None, exactly as build_manifest
    # normalises source/capture: an unbounded digit-string
    # build must mismatch named, never crash the HMAC
    # canonicalisation (int->str digit limit).
    if type(terminal_build) is not int \
            or not 0 < terminal_build <= 999_999_999:
        terminal_build = None
    body = {
        "environment": environment, "symbol": symbol,
        "login_hmac": login_hmac,
        "server_hmac": server_hmac, "key_id": key_id,
        "currency": currency,
        "terminal_build": terminal_build}
    if symbol_digits is not _SPEC_UNSET \
            or symbol_point is not _SPEC_UNSET:
        _digits, _point = canonical_symbol_spec(
            None if symbol_digits is _SPEC_UNSET
            else symbol_digits,
            None if symbol_point is _SPEC_UNSET
            else symbol_point)
        body.update({
            "symbol_digits": _digits,
            "symbol_point": _point,
            "source": source, "captured_at": captured_at,
            "producer_receipt_hash": producer_receipt_hash})
        return hmac.new(
            key_bytes,
            b"gs-identity-binding-v3:"
            + _canonical(body).encode(),
            hashlib.sha256).hexdigest()
    if source is None and captured_at is None \
            and producer_receipt_hash is None:
        return hmac.new(
            key_bytes,
            b"gs-identity-binding-v1:"
            + _canonical(body).encode(),
            hashlib.sha256).hexdigest()
    body.update({
        "source": source, "captured_at": captured_at,
        "producer_receipt_hash": producer_receipt_hash})
    return hmac.new(
        key_bytes,
        b"gs-identity-binding-v2:"
        + _canonical(body).encode(),
        hashlib.sha256).hexdigest()


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _parse_time(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    return None


def _account_amount_findings(balance, equity, margin_free):
    """Shared build/verify account reconciliation bounds."""
    findings = []
    amounts = {"balance": _num(balance), "equity": _num(equity),
               "margin_free": _num(margin_free)}
    for field, value in amounts.items():
        if value is None:
            findings.append(f"account_{field}_missing")
    if amounts["balance"] is not None and amounts["balance"] < 0:
        findings.append("account_balance_negative")
    if amounts["equity"] is not None and amounts["equity"] < 0:
        findings.append("account_equity_negative")
    if amounts["margin_free"] is not None \
            and amounts["margin_free"] < 0:
        findings.append("account_margin_free_negative")
    # margin_free = equity - margin_used, margin_used >= 0.
    if amounts["margin_free"] is not None \
            and amounts["equity"] is not None:
        tolerance = max(0.01, abs(amounts["equity"]) * 1e-9)
        if amounts["margin_free"] > amounts["equity"] + tolerance:
            findings.append("account_margin_free_above_equity")
    return findings


def _on_grid(value, step) -> bool:
    ratio = value / step
    return abs(ratio - round(ratio)) <= 1e-6 * max(1.0, abs(ratio))


def _symbol_findings(symbol) -> list[str]:
    findings = []
    if not isinstance(symbol, dict):
        return ["symbol_not_object"]
    name = symbol.get("name")
    if not isinstance(name, str) or not name.strip() \
            or len(name) > 32 or not name.isprintable():
        findings.append("symbol_name_missing")
    for field in _SYMBOL_FIELDS:
        if _num(symbol.get(field)) is None:
            findings.append(f"symbol_{field}_missing")
    for field in _INT_SYMBOL_FIELDS:
        if symbol.get(field) is not None \
                and _int(symbol.get(field)) is None:
            findings.append(f"symbol_{field}_not_int")
    digits = _int(symbol.get("digits"))
    if digits is not None and not 0 <= digits <= 8:
        findings.append("symbol_digits_out_of_range")
    point = _num(symbol.get("point"))
    if point is not None and point <= 0:
        findings.append("symbol_point_not_positive")
    if digits is not None and 0 <= digits <= 8 \
            and point is not None and point > 0:
        expected = 10.0 ** -digits
        if abs(point - expected) > 1e-6 * expected:
            findings.append("symbol_digits_point_mismatch")
    vmin = _num(symbol.get("volume_min"))
    vmax = _num(symbol.get("volume_max"))
    vstep = _num(symbol.get("volume_step"))
    if vmin is not None and vmin <= 0:
        findings.append("symbol_volume_min_not_positive")
    if vmax is not None and vmin is not None and vmax < vmin:
        findings.append("symbol_volume_max_below_min")
    if vstep is not None and vstep <= 0:
        findings.append("symbol_volume_step_not_positive")
    if vstep is not None and vmax is not None and vstep > vmax:
        findings.append("symbol_volume_step_above_max")
    # The attainable volumes are step multiples; min/max off that
    # grid (e.g. step 10 over a 0.01 min) is a nonsense spec.
    if vstep is not None and vstep > 0:
        if vmin is not None and vmin > 0 and not _on_grid(vmin, vstep):
            findings.append("symbol_volume_min_off_step_grid")
        if vmax is not None and vmax > 0 and not _on_grid(vmax, vstep):
            findings.append("symbol_volume_max_off_step_grid")
    trade_mode = _int(symbol.get("trade_mode"))
    if trade_mode is not None:
        if trade_mode not in _TRADE_MODES:
            findings.append("symbol_trade_mode_unknown")
        elif trade_mode == 0:
            findings.append("symbol_trade_mode_disabled")
        elif trade_mode not in _TRADABLE_MODES:
            findings.append("symbol_trade_mode_close_only")
    filling = _int(symbol.get("filling_mode"))
    if filling is not None and not 0 <= filling <= 7:
        findings.append("symbol_filling_mode_out_of_range")
    for field in ("trade_stops_level", "trade_freeze_level"):
        level = _int(symbol.get(field))
        if level is not None and level < 0:
            findings.append(f"symbol_{field}_negative")
    return findings


def _tick_findings(bid, ask) -> list[str]:
    bid, ask = _num(bid), _num(ask)
    if bid is None or ask is None or bid <= 0 or ask < bid:
        return ["tick_invalid"]
    if ask - bid > MAX_SPREAD_FRACTION * bid:
        return ["tick_spread_too_wide"]
    return []


def _row_field_valid(label, field, value) -> bool:
    if field == "type":
        if label == "positions":
            return _int(value) in _POSITION_TYPES \
                or (isinstance(value, str)
                    and value in _POSITION_TYPE_NAMES)
        return _int(value) in _ORDER_TYPES \
            or (isinstance(value, str)
                and value in _ORDER_TYPE_NAMES)
    if field in ("volume", "volume_initial", "volume_current",
                 "price_open", "price_current"):
        number = _num(value)
        return number is not None and number > 0
    if field in ("price_stoplimit", "sl", "tp"):
        number = _num(value)
        return number is not None and number >= 0
    if field in ("profit", "swap", "commission"):
        return _num(value) is not None
    if field in ("magic", "state", "reason"):
        number = _int(value)
        return number is not None and number >= 0
    if field in ("position_id", "identifier"):
        number = _int(value)
        return number is not None and number > 0
    if field in ("time", "time_setup"):
        number = _int(value)
        return (number is not None and number >= 0) \
            or _parse_time(value) is not None
    if field in ("comment", "external_id"):
        return isinstance(value, str)
    return False


def _book_findings(label, rows) -> list[str]:
    if not isinstance(rows, list):
        return [f"{label}_not_list"]
    if len(rows) > MAX_BOOK_ROWS:
        return [f"{label}_oversized:{len(rows)}>{MAX_BOOK_ROWS}"]
    findings = []
    seen_tickets = set()
    duplicate = False
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            findings.append(f"{label}_shape_invalid:{index}")
            continue
        ticket = _int(row.get("ticket"))
        symbol = row.get("symbol")
        if ticket is None or ticket <= 0 \
                or not isinstance(symbol, str) \
                or not symbol.strip() or len(symbol) > 32 \
                or not symbol.isprintable():
            findings.append(f"{label}_shape_invalid:{index}")
        if ticket is not None and ticket > 0:
            if ticket in seen_tickets:
                duplicate = True
            seen_tickets.add(ticket)
        if set(row) - _ROW_FIELDS:
            findings.append(f"{label}_row_unknown_fields:{index}")
        for field in sorted(set(row) & _ROW_FIELDS
                            - {"ticket", "symbol"}):
            if not _row_field_valid(label, field, row[field]):
                findings.append(f"{label}_row_invalid:{index}:{field}")
    if duplicate:
        findings.append(f"{label}_duplicate_ticket")
    return findings


def _cross_book_findings(positions, orders) -> list[str]:
    def tickets(rows):
        if not isinstance(rows, list):
            return set()
        return {row["ticket"] for row in rows
                if isinstance(row, dict)
                and _int(row.get("ticket")) is not None
                and row["ticket"] > 0}
    if tickets(positions) & tickets(orders):
        return ["book_duplicate_ticket"]
    return []


def _sanitise_row(label, row) -> dict:
    """Known scalar fields only; invalid values become None markers
    so verify re-derives the same named finding without raw echo."""
    if not isinstance(row, dict):
        return {}
    clean = {}
    for field, value in row.items():
        if field not in _ROW_FIELDS or field in _ROW_DROPPED:
            continue
        if field == "ticket":
            clean[field] = _int(value)
        elif field == "symbol":
            clean[field] = value if isinstance(value, str) \
                and value.strip() and len(value) <= 32 \
                and value.isprintable() else None
        elif _row_field_valid(label, field, value):
            clean[field] = value
        else:
            clean[field] = None
    return clean


def build_manifest(snapshot, *, now=None, identity_key=None,
                   producer_receipt_hash=None) -> dict:
    """Classify + checksum-bind one captured terminal snapshot.

    ``producer_receipt_hash`` is the capturing producer's receipt
    hash (see ``terminal_snapshot.produce_manifest``); a
    live-terminal source without a well-formed one blocks as
    ``producer_receipt_unbound`` -- live proof is never minted
    from a hand-written snapshot alone.
    """
    findings: list[str] = []
    if not isinstance(snapshot, dict):
        snapshot = {}
        findings.append("snapshot_not_object")
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    source = snapshot.get("source")
    if not isinstance(source, str) or source not in _SOURCES:
        findings.append("source_unknown")
        source = None
    receipt_hash_valid = isinstance(producer_receipt_hash, str) \
        and bool(_HEX64.match(producer_receipt_hash))
    if producer_receipt_hash is not None and not receipt_hash_valid:
        findings.append("producer_receipt_hash_invalid")
    if source == "live_terminal" and not receipt_hash_valid:
        findings.append("producer_receipt_unbound")
    captured = _parse_time(snapshot.get("captured_at"))
    age = None
    if captured is None:
        findings.append("captured_at_missing_or_naive")
    else:
        age = (now - captured).total_seconds()
        if age < -60:
            findings.append("captured_at_in_future")
        elif age > MAX_AGE_SECONDS:
            findings.append(f"snapshot_stale:{int(age)}s")

    terminal = snapshot.get("terminal") or {}
    if not isinstance(terminal, dict):
        terminal, findings = {}, findings + ["terminal_not_object"]
    if terminal.get("connected") is not True:
        findings.append("terminal_not_connected")
    build = terminal.get("build")
    if _int(build) is None or not 0 < build <= 999_999_999:
        findings.append("terminal_build_missing")
    # Canonical spelling (identity_canon), same rules the
    # export identity binds under: stray whitespace in either
    # claim must not split one server into two HMACs.
    server = canonical_server(terminal.get("server"))
    if server is None:
        findings.append("terminal_server_missing")

    account = snapshot.get("account") or {}
    if not isinstance(account, dict):
        account, findings = {}, findings + ["account_not_object"]
    environment = account.get("environment")
    if not isinstance(environment, str) \
            or environment not in _ENVIRONMENTS:
        findings.append("account_environment_unknown")
        environment = None
    login = canonical_login(account.get("login"))
    if login is None:
        findings.append("account_login_missing")
    findings += _account_amount_findings(
        account.get("balance"), account.get("equity"),
        account.get("margin_free"))
    currency = account.get("currency")
    if not isinstance(currency, str) \
            or not re.fullmatch(r"[A-Z]{3}", currency or ""):
        findings.append("account_currency_missing")
        currency = None
    key_bytes, key_finding = identity_key_bytes(identity_key)
    if key_finding:
        findings.append(key_finding)

    symbol = snapshot.get("symbol") or {}
    findings += _symbol_findings(symbol)
    if not isinstance(symbol, dict):
        symbol = {}
    tick = snapshot.get("tick") or {}
    if not isinstance(tick, dict):
        tick, findings = {}, findings + ["tick_not_object"]
    bid, ask = _num(tick.get("bid")), _num(tick.get("ask"))
    findings += _tick_findings(bid, ask)
    tick_time = _parse_time(tick.get("time"))
    tick_age = None
    if tick_time is None:
        findings.append("tick_time_missing")
    elif captured is not None:
        tick_age = (captured - tick_time).total_seconds()
        if tick_age < -60:
            findings.append("tick_time_in_future")
        elif tick_age > MAX_TICK_AGE_SECONDS:
            findings.append(f"tick_stale:{int(tick_age)}s")

    positions = snapshot.get("positions")
    orders = snapshot.get("orders")
    findings += _book_findings("positions", positions)
    findings += _book_findings("orders", orders)
    findings += _cross_book_findings(positions, orders)
    clean_positions = [_sanitise_row("positions", row)
                       for row in positions] \
        if isinstance(positions, list) else []
    clean_orders = [_sanitise_row("orders", row) for row in orders] \
        if isinstance(orders, list) else []

    findings = sorted(set(findings))
    if findings:
        proof_level = "blocked"
    elif source in ("fake_terminal", "rehearsal"):
        proof_level = "rehearsal"
    else:
        proof_level = "live_terminal"

    symbol_name = symbol.get("name")
    body = {
        "schema": SCHEMA,
        "proof_level": proof_level,
        "source": source,
        "captured_at": captured.isoformat() if captured else None,
        "built_at": now.isoformat(),
        "age_seconds": int(age) if age is not None else None,
        "terminal": {
            "connected": terminal.get("connected") is True,
            "build": build if _int(build) is not None
            and 0 < build <= 999_999_999 else None,
            "server_hmac": _identity_hmac(key_bytes, "server", server)
            if server else None},
        "account": {
            "environment": environment,
            "currency": currency,
            "login_hmac": _identity_hmac(key_bytes, "login", login)
            if login is not None else None,
            "balance": _num(account.get("balance")),
            "equity": _num(account.get("equity")),
            "margin_free": _num(account.get("margin_free"))},
        "symbol": dict(
            {"name": symbol_name if isinstance(symbol_name, str)
             and symbol_name.strip() and len(symbol_name) <= 32
             and symbol_name.isprintable() else None},
            **{field: (_int(symbol.get(field))
                       if _int(symbol.get(field)) is not None
                       else _num(symbol.get(field)))
               for field in _SYMBOL_FIELDS}),
        "tick": {"bid": bid, "ask": ask,
                 "spread": round(ask - bid, 10)
                 if bid is not None and ask is not None else None,
                 "time": tick_time.isoformat() if tick_time else None,
                 "age_at_capture_seconds":
                     int(tick_age) if tick_age is not None else None},
        "positions": clean_positions,
        "orders": clean_orders,
        "positions_count": len(clean_positions),
        "orders_count": len(clean_orders),
        "positions_hash": _hash(clean_positions),
        "orders_hash": _hash(clean_orders),
        "findings": findings,
        "live_allowed": False,
        "promotion_authorized": False,
        "producer_receipt_hash":
            producer_receipt_hash if receipt_hash_valid else None,
        # Generation label for both identity HMACs: set
        # whenever the key is valid (even if login/server
        # missing), None iff the key itself was refused.
        "key_id": identity_key_id(key_bytes),
        "identity_binding_hmac": identity_binding_hmac(
            key_bytes, environment=environment,
            symbol=symbol_name if isinstance(symbol_name, str)
            and symbol_name.strip() and len(symbol_name) <= 32
            and symbol_name.isprintable() else None,
            login_hmac=_identity_hmac(key_bytes, "login", login)
            if login is not None else None,
            server_hmac=_identity_hmac(
                key_bytes, "server", server) if server else None,
            key_id=identity_key_id(key_bytes),
            currency=currency,
            terminal_build=build
            if _int(build) is not None
            and 0 < build <= 999_999_999 else None,
            source=source,
            captured_at=captured.isoformat()
            if captured else None,
            producer_receipt_hash=producer_receipt_hash
            if receipt_hash_valid else None,
            symbol_digits=symbol.get("digits"),
            symbol_point=symbol.get("point")),
    }
    body["manifest_hash"] = _hash(body)
    return body


def _covered(finding, declared) -> bool:
    """Blocked-manifest coverage: declared findings (or a build-only
    cause that explains the re-derived one) already name it."""
    if finding in declared:
        return True
    if finding in ("login_identity_unbound",
                   "server_identity_unbound"):
        return bool(declared & _IDENTITY_CAUSES) or any(
            f.startswith(_IDENTITY_CAUSE_PREFIXES) for f in declared)
    if finding.startswith("symbol_"):
        return "symbol_not_object" in declared
    if finding.startswith("tick_"):
        return "tick_not_object" in declared
    return False


def verify_manifest(manifest, *, now=None) -> dict:
    """Re-derive consistency + freshness; checksum alone never passes.

    Proves the manifest is internally consistent and still fresh at
    verify time.  It cannot prove the snapshot was really captured
    from a live terminal (self-declared source, unkeyed checksum).
    A blocked manifest is ok only as an honest block: every field
    problem re-derived here must already be named in its findings.
    """
    if not isinstance(manifest, dict):
        return {"ok": False, "findings": ["manifest_not_object"],
                "proof_level": None, "key_id": None}
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    findings: list[str] = []       # structural, never coverable
    field: list[str] = []          # re-derived field problems
    if set(manifest) not in (_TOP_KEYS, _LEGACY_TOP_KEYS,
                             _LEGACY_BINDING_TOP_KEYS):
        findings.append("manifest_keys_mismatch")
    key_id = manifest.get("key_id")
    if key_id is not None and not (
            isinstance(key_id, str)
            and KEY_ID_RE.match(key_id)):
        field.append("identity_key_id_malformed")
    _binding = manifest.get("identity_binding_hmac")
    if _binding is not None and not (
            isinstance(_binding, str)
            and _HEX64.match(_binding)):
        field.append("identity_binding_hmac_malformed")
    if manifest.get("schema") != SCHEMA:
        findings.append("schema_mismatch")
    if manifest.get("promotion_authorized") is not False:
        findings.append("promotion_claimed")
    if manifest.get("live_allowed") is not False:
        findings.append("live_allowed_claimed")
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    if not isinstance(manifest.get("manifest_hash"), str) \
            or not _HEX64.match(manifest["manifest_hash"]) \
            or manifest["manifest_hash"] != _hash(body):
        findings.append("manifest_hash_mismatch")

    proof = manifest.get("proof_level")
    source = manifest.get("source")
    declared = manifest.get("findings")
    if not isinstance(proof, str) or proof not in (
            "live_terminal", "rehearsal", "blocked"):
        findings.append("proof_level_unknown")
        proof = None
    if not isinstance(source, str) or source not in _SOURCES:
        field.append("source_unknown")
        source = None
    if not isinstance(declared, list) \
            or not all(isinstance(f, str) for f in declared) \
            or declared != sorted(set(declared)):
        findings.append("findings_malformed")
        declared = [f for f in declared if isinstance(f, str)] \
            if isinstance(declared, list) else []
    declared_set = set(declared)
    if proof in ("live_terminal", "rehearsal") and declared:
        findings.append("proof_with_findings")
    if proof == "blocked" and not declared:
        findings.append("blocked_without_findings")
    if proof == "live_terminal" and source != "live_terminal":
        findings.append("live_proof_from_non_live_source")
    if proof == "rehearsal" \
            and source not in ("fake_terminal", "rehearsal"):
        findings.append("rehearsal_proof_from_non_fake_source")
    receipt_hash = manifest.get("producer_receipt_hash")
    receipt_hash_valid = isinstance(receipt_hash, str) \
        and bool(_HEX64.match(receipt_hash))
    if receipt_hash is not None and not receipt_hash_valid:
        field.append("producer_receipt_hash_invalid")
    if source == "live_terminal" and not receipt_hash_valid:
        # A live claim with no capturing-producer receipt bound in
        # is hand-written, however consistent its checksum.  As a
        # declared finding it honestly blocks; as live proof it is
        # structural and never coverable.
        if proof == "live_terminal":
            findings.append("producer_receipt_unbound")
        else:
            field.append("producer_receipt_unbound")

    captured = _parse_time(manifest.get("captured_at")) \
        if isinstance(manifest.get("captured_at"), str) else None
    built = _parse_time(manifest.get("built_at")) \
        if isinstance(manifest.get("built_at"), str) else None
    if captured is None:
        field.append("captured_at_missing_or_naive")
    if built is None:
        field.append("built_at_malformed")
    elif (built - now).total_seconds() > 60:
        findings.append("built_at_in_future")
    age_seconds = manifest.get("age_seconds")
    if captured is not None and built is not None:
        build_age = (built - captured).total_seconds()
        if build_age < -60:
            field.append("captured_at_in_future")
        elif build_age > MAX_AGE_SECONDS:
            field.append(f"snapshot_stale:{int(build_age)}s")
        if _int(age_seconds) is None \
                or abs(age_seconds - int(build_age)) > 1:
            field.append("age_seconds_inconsistent")
    elif age_seconds is not None:
        field.append("age_seconds_inconsistent")
    if proof in ("live_terminal", "rehearsal") \
            and captured is not None:
        age_now = (now - captured).total_seconds()
        if age_now < -60:
            findings.append("captured_at_in_future")
        elif age_now > MAX_AGE_SECONDS:
            findings.append(f"manifest_expired:{int(age_now)}s")

    terminal = manifest.get("terminal")
    if not isinstance(terminal, dict) \
            or set(terminal) != {"connected", "build", "server_hmac"}:
        findings.append("terminal_malformed")
        terminal = terminal if isinstance(terminal, dict) else {}
    account = manifest.get("account")
    if not isinstance(account, dict) or set(account) != {
            "environment", "currency", "login_hmac", "balance",
            "equity", "margin_free"}:
        findings.append("account_malformed")
        account = account if isinstance(account, dict) else {}
    symbol = manifest.get("symbol")
    if not isinstance(symbol, dict) \
            or set(symbol) != {"name"} | set(_SYMBOL_FIELDS):
        findings.append("symbol_malformed")
        symbol = symbol if isinstance(symbol, dict) else {}
    tick = manifest.get("tick")
    if not isinstance(tick, dict) or set(tick) != {
            "bid", "ask", "spread", "time", "age_at_capture_seconds"}:
        findings.append("tick_malformed")
        tick = tick if isinstance(tick, dict) else {}

    if terminal.get("connected") is not True:
        field.append("terminal_not_connected")
    if _int(terminal.get("build")) is None \
            or not 0 < terminal["build"] <= 999_999_999:
        field.append("terminal_build_missing")
    if not isinstance(terminal.get("server_hmac"), str) \
            or not _HEX64.match(terminal["server_hmac"]):
        field.append("server_identity_unbound")
    environment = account.get("environment")
    if not isinstance(environment, str) \
            or environment not in _ENVIRONMENTS:
        field.append("account_environment_unknown")
    if not isinstance(account.get("login_hmac"), str) \
            or not _HEX64.match(account["login_hmac"]):
        field.append("login_identity_unbound")
    currency = account.get("currency")
    if not isinstance(currency, str) \
            or not re.fullmatch(r"[A-Z]{3}", currency or ""):
        field.append("account_currency_missing")
    field += _account_amount_findings(
        account.get("balance"), account.get("equity"),
        account.get("margin_free"))
    field += _symbol_findings(symbol)
    bid, ask = _num(tick.get("bid")), _num(tick.get("ask"))
    field += _tick_findings(bid, ask)
    expected_spread = round(ask - bid, 10) \
        if bid is not None and ask is not None else None
    if tick.get("spread") != expected_spread:
        field.append("tick_spread_inconsistent")
    tick_time = _parse_time(tick.get("time")) \
        if isinstance(tick.get("time"), str) else None
    if tick_time is None:
        field.append("tick_time_missing")
    elif captured is not None:
        tick_age = (captured - tick_time).total_seconds()
        if tick_age < -60:
            field.append("tick_time_in_future")
        elif tick_age > MAX_TICK_AGE_SECONDS:
            field.append(f"tick_stale:{int(tick_age)}s")
        if tick.get("age_at_capture_seconds") != int(tick_age):
            field.append("tick_age_inconsistent")
    if (tick_time is None or captured is None) \
            and tick.get("age_at_capture_seconds") is not None:
        field.append("tick_age_inconsistent")

    for label in ("positions", "orders"):
        rows = manifest.get(label)
        field += _book_findings(label, rows)
        count = manifest.get(f"{label}_count")
        if _int(count) is None or count < 0 \
                or count > MAX_BOOK_ROWS:
            field.append(f"{label}_count_invalid")
        elif isinstance(rows, list) and count != len(rows):
            field.append(f"{label}_count_inconsistent")
        digest = manifest.get(f"{label}_hash")
        if not isinstance(digest, str) or not _HEX64.match(digest):
            field.append(f"{label}_hash_invalid")
        elif isinstance(rows, list) and digest != _hash(rows):
            field.append(f"{label}_hash_inconsistent")
    field += _cross_book_findings(manifest.get("positions"),
                                  manifest.get("orders"))

    if proof == "blocked":
        findings += [f for f in field
                     if not _covered(f, declared_set)]
    else:
        findings += field
    findings = sorted(set(findings))
    return {"ok": not findings, "findings": findings,
            "proof_level": proof,
            "key_id": key_id if isinstance(key_id, str)
            and KEY_ID_RE.match(key_id) else None}
