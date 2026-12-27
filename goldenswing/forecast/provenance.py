"""Verified-provenance tokens for the fresh forecast gate.

A plain dict claiming ``verified: True`` is not provenance:
any caller could mint it over a synthetic tape. Provenance
is now an opaque in-process capability minted only by

- ``mint_export_provenance`` -- from an export_verify report
  whose ``fit_for_remeasure`` is True, whose verification
  hash recomputes, and whose export files are exactly the
  five MTF timeframes with SHA-256 hashes; or
- ``mint_live_provenance`` -- from a terminal runbook
  verdict that is complete / live_terminal / require_live,
  with capture authenticity honestly unproven (owed, never
  relabelled), bound to canonical hashes of the exact
  frames that will be evaluated.

Persisted verdicts carry an HMAC attestation over the whole
payload, keyed by GS_TERMINAL_IDENTITY_KEY (>=32 bytes).
Without that key a verdict cannot go live in persisted
form: ``fresh_gate_live`` fails closed. The HMAC proves the
payload was produced by a holder of the identity key; it
does not prove capture authenticity, which stays owed.

Export identity binding: a fit export bundle must name the
terminal/account/symbol it came from. ``bind_export_identity``
turns the operator-supplied raw identity (terminal build,
server, account login/environment/currency, symbol
name/digits/point) into the sanitised block stored in the
ingest manifest: login and server appear only as HMACs under
the identity key (same ``login:``/``server:`` labels terminal
evidence uses, so an export identity can be matched against a
terminal snapshot identity without revealing either), symbol
digits/point must agree (point == 10**-digits). Absent,
misshapen or unkeyed identity blocks by name and the bundle
is never ready/fit. This binds an operator-attested claim to
the bundle under the key; it does not prove the export was
captured from that terminal -- capture authenticity stays
owed, and the forecast stays BLOCKED until the gate passes
on fresh blocks.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re

import numpy as np
import pandas as pd

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
MTF_TFS = ("M5", "M15", "H1", "H4", "D1")
IDENTITY_KEY_ENV = "GS_TERMINAL_IDENTITY_KEY"
MIN_KEY_BYTES = 32
_SENTINEL = object()


def identity_key_bytes(key=None):
    """Identity key bytes or None; never raises, never echoes."""
    if key is None:
        key = os.environ.get(IDENTITY_KEY_ENV)
    if isinstance(key, str):
        raw = key.encode()
    elif isinstance(key, (bytes, bytearray)):
        raw = bytes(key)
    else:
        return None
    return raw if len(raw) >= MIN_KEY_BYTES else None


# Raw export identity claim (operator-supplied, private file;
# never committed, never echoed in blockers/reports).
EXPORT_IDENTITY_KEYS = {
    "terminal_build", "server", "login", "environment",
    "currency", "symbol", "digits", "point"}
_ENVIRONMENTS = {"demo", "real", "contest"}
# The forecast stack is gold-only and friction pricing is
# point-denominated: symbol/digits pairing is exact, never a
# free claim (XAUUSDm quotes 3 decimals, XAUUSD 2).
SYMBOL_DIGITS = {"XAUUSD": 2, "XAUUSDm": 3}
IDENTITY_CLAIM_SCOPE = (
    "operator_attested_identity_consistency_only_"
    "not_capture_authenticity")
_SYMBOL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
_CURRENCY_RE = re.compile(r"[A-Z]{3}")


def _identity_hmac(raw_key, label, value):
    # Same labels as terminal evidence ("login:"/"server:") so
    # export and terminal-snapshot identities are matchable
    # under the key without revealing login or server.
    return hmac.new(raw_key, f"{label}:{value}".encode(),
                    hashlib.sha256).hexdigest()


def empty_export_identity() -> dict:
    """Sanitised identity block with nothing bound."""
    return {
        "terminal": {"build": None, "server_hmac": None},
        "account": {"environment": None, "currency": None,
                    "login_hmac": None},
        "symbol": {"name": None, "digits": None, "point": None},
        "identity_bound": False,
        "claim_scope": IDENTITY_CLAIM_SCOPE,
        "capture_authenticity_owed": True,
    }


def bind_export_identity(identity, key=None):
    """(sanitised block, blockers) for a raw identity claim.

    Every defect is a named blocker; raw login/server values
    never appear in the block or the blockers. ``identity_bound``
    is True only with zero blockers: complete terminal/account/
    symbol fields, digits/point agreement, and login+server
    HMAC-bound under a >=32-byte identity key.
    """
    block = empty_export_identity()
    if identity is None:
        return block, ["export_identity_absent"]
    if type(identity) is not dict:
        return block, ["export_identity_not_object"]
    blockers = []
    for field in sorted(set(identity) - EXPORT_IDENTITY_KEYS,
                        key=repr):
        blockers.append(f"export_identity_extra_key:{field}")
    for field in sorted(EXPORT_IDENTITY_KEYS - set(identity)):
        blockers.append(f"export_identity_missing:{field}")
    build = identity.get("terminal_build")
    if type(build) is int and build > 0:
        block["terminal"]["build"] = build
    elif "terminal_build" in identity:
        blockers.append("terminal_build_invalid")
    server = identity.get("server")
    server_ok = type(server) is str and bool(server.strip()) \
        and len(server) <= 128 and server.isprintable()
    if "server" in identity and not server_ok:
        blockers.append("terminal_server_invalid")
    login = identity.get("login")
    login_ok = (type(login) is int and login > 0) or (
        type(login) is str and bool(login.strip())
        and len(login) <= 64 and login.isprintable())
    if "login" in identity and not login_ok:
        blockers.append("account_login_invalid")
    environment = identity.get("environment")
    if environment in _ENVIRONMENTS:
        block["account"]["environment"] = environment
    elif "environment" in identity:
        blockers.append("account_environment_unknown")
    currency = identity.get("currency")
    if type(currency) is str and _CURRENCY_RE.fullmatch(currency):
        block["account"]["currency"] = currency
    elif "currency" in identity:
        blockers.append("account_currency_invalid")
    symbol = identity.get("symbol")
    if type(symbol) is str and symbol in SYMBOL_DIGITS:
        block["symbol"]["name"] = symbol
    elif "symbol" in identity:
        blockers.append("symbol_not_allowlisted")
    digits = identity.get("digits")
    digits_ok = type(digits) is int and 0 <= digits <= 8
    if digits_ok:
        block["symbol"]["digits"] = digits
    elif "digits" in identity:
        blockers.append("symbol_digits_invalid")
    point = identity.get("point")
    point_ok = type(point) in (int, float) \
        and math.isfinite(float(point)) and float(point) > 0
    if point_ok:
        block["symbol"]["point"] = float(point)
    elif "point" in identity:
        blockers.append("symbol_point_invalid")
    if digits_ok and point_ok:
        expected = 10.0 ** -digits
        if abs(float(point) - expected) > 1e-6 * expected:
            blockers.append("symbol_digits_point_mismatch")
    if block["symbol"]["name"] is not None and digits_ok \
            and SYMBOL_DIGITS[block["symbol"]["name"]] != digits:
        blockers.append("symbol_digits_pairing_mismatch")
    raw_key = identity_key_bytes(key)
    if raw_key is None:
        blockers.append("identity_key_missing_or_short")
    else:
        if server_ok:
            block["terminal"]["server_hmac"] = _identity_hmac(
                raw_key, "server", server)
        if login_ok:
            block["account"]["login_hmac"] = _identity_hmac(
                raw_key, "login", login)
    blockers = sorted(set(blockers))
    block["identity_bound"] = not blockers
    return block, blockers


def export_identity_block_valid(block) -> bool:
    """Sanitised block shape + bound fields, no raw values."""
    if type(block) is not dict or set(block) != {
            "terminal", "account", "symbol", "identity_bound",
            "claim_scope", "capture_authenticity_owed"}:
        return False
    terminal, account, symbol = (block.get("terminal"),
                                 block.get("account"),
                                 block.get("symbol"))
    if type(terminal) is not dict or set(terminal) != {
            "build", "server_hmac"} \
            or type(account) is not dict or set(account) != {
            "environment", "currency", "login_hmac"} \
            or type(symbol) is not dict or set(symbol) != {
            "name", "digits", "point"}:
        return False
    if block.get("identity_bound") is not True \
            or block.get("claim_scope") != IDENTITY_CLAIM_SCOPE \
            or block.get("capture_authenticity_owed") is not True:
        return False
    digits, point = symbol.get("digits"), symbol.get("point")
    return type(terminal.get("build")) is int \
        and terminal["build"] > 0 \
        and _hex(terminal.get("server_hmac")) is not None \
        and account.get("environment") in _ENVIRONMENTS \
        and type(account.get("currency")) is str \
        and bool(_CURRENCY_RE.fullmatch(account["currency"])) \
        and _hex(account.get("login_hmac")) is not None \
        and symbol.get("name") in SYMBOL_DIGITS \
        and type(digits) is int \
        and SYMBOL_DIGITS[symbol["name"]] == digits \
        and type(point) in (int, float) \
        and math.isfinite(float(point)) and float(point) > 0 \
        and abs(float(point) - 10.0 ** -digits) \
        <= 1e-6 * 10.0 ** -digits


def verify_export_identity(block, identity, key=None):
    """Blockers for a claimed block vs raw identity + key.

    Rebinding the raw identity must reproduce the claimed
    block exactly; without the raw identity or the key the
    claim is unverified and blocks -- a manifest alone, however
    well-shaped, never verifies its own identity.
    """
    if identity is None:
        return ["export_identity_unverified"]
    rebound, blockers = bind_export_identity(identity, key)
    if blockers:
        return blockers
    if rebound != block:
        return ["export_identity_mismatch"]
    return []


def frame_sha256(tf, frame) -> str:
    """Canonical SHA-256 of one OHLC frame's consumed values."""
    h = hashlib.sha256()
    h.update(f"frame:{tf}\n".encode())
    idx = frame.index
    aware = idx if idx.tz is not None else idx.tz_localize("UTC")
    h.update(np.asarray(aware.asi8, dtype="<i8").tobytes())
    for col in sorted(str(c) for c in frame.columns):
        h.update(f"\n{col}:".encode())
        values = pd.to_numeric(frame[col], errors="coerce")
        h.update(np.asarray(values, dtype="<f8").tobytes())
    return h.hexdigest()


def frame_sources(frames) -> list[dict] | None:
    """[{timeframe, sha256}] for exactly the MTF stack."""
    if type(frames) is not dict:
        return None
    out = []
    for tf in MTF_TFS:
        frame = frames.get(tf)
        if frame is None or not len(frame):
            return None
        try:
            out.append({"timeframe": tf,
                        "sha256": frame_sha256(tf, frame)})
        except Exception:  # noqa: BLE001 - unhashable = unbound
            return None
    return out


class ProvenanceToken:
    """Opaque capability; constructible only via the minters."""

    __slots__ = ("_kind", "_sources", "_manifest_hash",
                 "_verification_hash", "_bundle_hash",
                 "_export_identity")

    def __init__(self, sentinel, kind, sources, manifest_hash,
                 verification_hash, bundle_hash,
                 export_identity=None):
        if sentinel is not _SENTINEL:
            raise TypeError("provenance tokens are minted, "
                            "not constructed")
        self._kind = kind
        self._sources = tuple(
            (s["timeframe"], s["sha256"]) for s in sources)
        self._manifest_hash = manifest_hash
        self._verification_hash = verification_hash
        self._bundle_hash = bundle_hash
        self._export_identity = export_identity

    @property
    def kind(self):
        return self._kind

    @property
    def export_identity(self):
        """Sanitised bound identity block (export tokens)."""
        return self._export_identity

    @property
    def sources(self):
        return [{"timeframe": tf, "sha256": sha}
                for tf, sha in self._sources]

    @property
    def source_hashes(self):
        return [sha for _tf, sha in self._sources]

    def state(self, attestation_hmac=None) -> dict:
        """Persisted provenance label (unsigned unless HMAC)."""
        return {
            "verified": True,
            "kind": self._kind,
            "label": "verified",
            "source_count": len(self._sources),
            "sources_sha256": self.source_hashes,
            "manifest_hash": self._manifest_hash,
            "verification_hash": self._verification_hash,
            "bundle_hash": self._bundle_hash,
            "capture_authenticity_proven": False,
            "claim_scope":
                "consistency_only_not_capture_authenticity",
            "attestation_hmac": attestation_hmac,
        }


def _hex(value):
    return value if type(value) is str and _HEX64.match(value) \
        else None


def mint_export_provenance(report) -> ProvenanceToken | None:
    """Token only from a fit, hash-recomputing verify report."""
    if type(report) is not dict \
            or report.get("fit_for_remeasure") is not True \
            or report.get("live_allowed") is not False \
            or report.get("promotion_authorized") is not False \
            or report.get("blockers") != []:
        return None
    stated = _hex(report.get("verification_hash"))
    if stated is None:
        return None
    body = {k: v for k, v in report.items()
            if k != "verification_hash"}
    try:
        canonical = json.dumps(body, sort_keys=True,
                               default=str, allow_nan=False)
    except (TypeError, ValueError):
        return None
    if not hmac.compare_digest(
            hashlib.sha256(canonical.encode()).hexdigest(),
            stated):
        return None
    files = report.get("export_files")
    if type(files) is not list or len(files) != len(MTF_TFS):
        return None
    sources = []
    seen = set()
    for entry in files:
        if type(entry) is not dict:
            return None
        tf, sha = entry.get("timeframe"), _hex(entry.get("sha256"))
        if tf not in MTF_TFS or tf in seen or sha is None:
            return None
        seen.add(tf)
        sources.append({"timeframe": tf, "sha256": sha})
    if seen != set(MTF_TFS):
        return None
    sources.sort(key=lambda s: MTF_TFS.index(s["timeframe"]))
    claims = report.get("manifest_claims")
    manifest_hash = _hex(claims.get("manifest_hash")) \
        if type(claims) is dict else None
    if manifest_hash is None \
            or claims.get("manifest_hash_valid") is not True:
        return None
    # Identity binding is part of fit: a report without a bound
    # terminal/account/symbol/point block mints nothing, even
    # if every hash recomputes. The persisted state label binds
    # the identity transitively via manifest+verification hash.
    identity_block = report.get("export_identity")
    if report.get("identity_bound") is not True \
            or not export_identity_block_valid(identity_block):
        return None
    return ProvenanceToken(_SENTINEL, "mt5_export_verified",
                           sources, manifest_hash, stated, None,
                           export_identity=identity_block)


def mint_live_provenance(verdict, frames, *, symbol):
    """Token only from a complete live-terminal verdict bound
    to the exact frames. Capture authenticity stays unproven
    and owed; a verdict claiming otherwise is refused."""
    if type(verdict) is not dict \
            or verdict.get("status") != "complete" \
            or verdict.get("ok") is not True \
            or verdict.get("require_live") is not True \
            or verdict.get("proof_level") != "live_terminal" \
            or verdict.get("capture_authenticity_proven") \
            is not False \
            or verdict.get("claim_scope") != \
            "consistency_only_not_capture_authenticity" \
            or verdict.get("symbol") != symbol \
            or "capture_authenticity_owed" not in (
                verdict.get("owed") or []) \
            or "receipt_binding_hmac_unverified" in (
                verdict.get("owed") or []):
        return None
    sources = frame_sources(frames)
    manifest_hash = _hex(verdict.get("manifest_hash"))
    bundle_hash = _hex(verdict.get("bundle_hash"))
    if sources is None or manifest_hash is None \
            or bundle_hash is None:
        return None
    return ProvenanceToken(_SENTINEL, "mt5_live", sources,
                           manifest_hash, None, bundle_hash)


def _canonical_payload(payload) -> bytes | None:
    try:
        return json.dumps(payload, sort_keys=True, default=str,
                          allow_nan=False).encode()
    except (TypeError, ValueError):
        return None


def sign_payload(payload, key=None):
    """HMAC over payload with attestation_hmac blanked.

    Returns hex digest or None without a valid identity key.
    """
    raw = identity_key_bytes(key)
    if raw is None or type(payload) is not dict:
        return None
    body = json.loads(json.dumps(payload, default=str))
    prov = body.get("provenance")
    if type(prov) is not dict:
        return None
    prov["attestation_hmac"] = None
    body.pop("trigger_blocks", None)
    canonical = _canonical_payload(body)
    if canonical is None:
        return None
    return hmac.new(raw, b"forecast-fresh-gate-v1:" + canonical,
                    hashlib.sha256).hexdigest()


def verify_payload_attestation(payload, key=None) -> bool:
    raw = identity_key_bytes(key)
    if raw is None or type(payload) is not dict:
        return False
    prov = payload.get("provenance")
    stated = _hex(prov.get("attestation_hmac")) \
        if type(prov) is dict else None
    if stated is None:
        return False
    expected = sign_payload(payload, key=raw)
    return expected is not None and hmac.compare_digest(
        expected, stated)
