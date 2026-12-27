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
"""
from __future__ import annotations

import hashlib
import hmac
import json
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
                 "_verification_hash", "_bundle_hash")

    def __init__(self, sentinel, kind, sources, manifest_hash,
                 verification_hash, bundle_hash):
        if sentinel is not _SENTINEL:
            raise TypeError("provenance tokens are minted, "
                            "not constructed")
        self._kind = kind
        self._sources = tuple(
            (s["timeframe"], s["sha256"]) for s in sources)
        self._manifest_hash = manifest_hash
        self._verification_hash = verification_hash
        self._bundle_hash = bundle_hash

    @property
    def kind(self):
        return self._kind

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
    return ProvenanceToken(_SENTINEL, "mt5_export_verified",
                           sources, manifest_hash, stated, None)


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
