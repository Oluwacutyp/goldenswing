"""Verified-provenance tokens for the fresh forecast gate.

A plain dict claiming ``verified: True`` is not provenance:
any caller could mint it over a synthetic tape. Provenance
is now an opaque in-process capability minted only by

- ``mint_export_provenance`` -- from an export_verify report
  whose ``fit_for_remeasure`` is True, whose verification
  hash recomputes, whose export files are exactly the five
  MTF timeframes with SHA-256 hashes, AND bound to canonical
  hashes of the exact frames that will be evaluated (file
  hashes alone let a fit bundle bless a swapped tape); or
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
digits/point must agree (point == 10**-digits). Login/server
spelling canonicalises first (identity_canon: numeric login,
server whitespace collapsed, case exact) so the operator-typed
claim HMAC-matches the terminal snapshot identity. Absent,
misshapen or unkeyed identity blocks by name and the bundle
is never ready/fit. This binds an operator-attested claim to
the bundle under the key; it does not prove the export was
captured from that terminal -- capture authenticity stays
owed, and the forecast stays BLOCKED until the gate passes
on fresh blocks.

Key rotation labelling: every HMAC this module makes is
labelled with ``key_id`` -- a non-secret fingerprint
(``gsik1-<16 hex>``) of the identity key -- in the sanitised
identity block and in the persisted provenance label.
Rotating the key changes the key_id, so a bundle bound
under the old key is recognisable by name, re-derivation
under the new key mismatches, and an attestation signed
under the old key refuses verification under the new one
even before the HMAC comparison. The fingerprint proves
nothing by itself; it only names which key generation made
a claim, so rotation is auditable instead of silent.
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

from ..identity_canon import canonical_login, canonical_server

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


KEY_ID_RE = re.compile(r"^gsik1-[0-9a-f]{16}$")


def identity_key_id(key=None):
    """Non-secret fingerprint naming the key generation.

    ``gsik1-`` + first 16 hex of SHA-256 over a labelled
    domain string and the key. None without a valid key.
    The fingerprint is a rotation label, never authority:
    possession is still proven only by the HMACs.
    """
    raw = identity_key_bytes(key)
    if raw is None:
        return None
    digest = hashlib.sha256(
        b"gs-identity-key-id-v1:" + raw).hexdigest()
    return f"gsik1-{digest[:16]}"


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
        "key_id": None,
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
    if type(build) is int and 0 < build <= 999_999_999:
        block["terminal"]["build"] = build
    elif "terminal_build" in identity:
        blockers.append("terminal_build_invalid")
    # Canonical spelling before HMAC (identity_canon): the
    # operator-typed login/server must bind to the same HMAC
    # the terminal snapshot derives from MT5's own values,
    # so int/digit-string/leading-zero logins and stray
    # server whitespace are one identity, not several.
    server = canonical_server(identity.get("server"))
    server_ok = server is not None
    if "server" in identity and not server_ok:
        blockers.append("terminal_server_invalid")
    login = canonical_login(identity.get("login"))
    login_ok = login is not None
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
        block["key_id"] = identity_key_id(raw_key)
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
            "key_id", "claim_scope",
            "capture_authenticity_owed"}:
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
            or type(block.get("key_id")) is not str \
            or not KEY_ID_RE.match(block["key_id"]) \
            or block.get("claim_scope") != IDENTITY_CLAIM_SCOPE \
            or block.get("capture_authenticity_owed") is not True:
        return False
    digits, point = symbol.get("digits"), symbol.get("point")
    return type(terminal.get("build")) is int \
        and 0 < terminal["build"] <= 999_999_999 \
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
    # Resolution-canonical: same instants at s/ms/us/ns hash
    # identically, whichever parser produced the frame.
    aware = aware.tz_convert("UTC").as_unit("ns")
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


def frame_last_closes(frames) -> list[str] | None:
    """Canonical UTC close of last bar per MTF TF, or None.

    Bars are open-stamped: close = open + TF minutes. This
    names how fresh the tape itself is, beside the cap --
    a fresh cap over a stale tape must not read live."""
    if type(frames) is not dict:
        return None
    from .mtf import TF_MINUTES
    out = []
    for tf in MTF_TFS:
        frame = frames.get(tf)
        if frame is None or not len(frame):
            return None
        try:
            idx = frame.index
            last = idx.max()
            if last.tzinfo is None:
                last = last.tz_localize("UTC")
            close = last.tz_convert("UTC") + pd.Timedelta(
                minutes=TF_MINUTES[tf])
        except Exception:  # noqa: BLE001
            return None
        out.append(close.isoformat())
    return out


def frame_first_opens(frames) -> list[str] | None:
    """Canonical UTC open of first bar per MTF TF, or None.

    The label named rows and last closes but not where the
    tape starts: rows x TF minutes is only the nominal span,
    so a dense 600-bar H1 tape and a gappy one spanning
    years were indistinguishable downstream except via
    hashes nobody can recompute from the artifact. First
    opens beside last closes make the capture window (and
    its true span) recomputable from the label itself."""
    if type(frames) is not dict:
        return None
    out = []
    for tf in MTF_TFS:
        frame = frames.get(tf)
        if frame is None or not len(frame):
            return None
        try:
            idx = frame.index
            first = idx.min()
            if first.tzinfo is None:
                first = first.tz_localize("UTC")
            out.append(first.tz_convert("UTC").isoformat())
        except Exception:  # noqa: BLE001
            return None
    return out


class ProvenanceToken:
    """Opaque capability; constructible only via the minters."""

    __slots__ = ("_kind", "_sources", "_frame_sources",
                 "_frame_rows", "_frame_last_closes",
                 "_frame_first_opens",
                 "_manifest_hash", "_verification_hash",
                 "_bundle_hash", "_export_identity", "_key_id",
                 "_captured_at", "_demo_scope",
                 "_demo_bundle_hash", "_demo_captured_at",
                 "_demo_key_id", "_demo_gap_seconds",
                 "_demo_max_gap_seconds",
                 "_demo_identity_change_declared",
                 "_account_environment", "_symbol_name",
                 "_symbol_digits", "_symbol_point",
                 "_terminal_build", "_identity_binding_version",
                 "_demo_identity_binding_version",
                 "_frozen")

    def __init__(self, sentinel, kind, sources, manifest_hash,
                 verification_hash, bundle_hash,
                 export_identity=None, frame_sources=None,
                 key_id=None, frame_rows=None,
                 frame_last_closes=None, frame_first_opens=None,
                 captured_at=None,
                 demo_scope=None, demo_bundle_hash=None,
                 demo_captured_at=None, demo_key_id=None,
                 demo_gap_seconds=None,
                 demo_max_gap_seconds=None,
                 demo_identity_change_declared=(),
                 account_environment=None, symbol_name=None,
                 symbol_digits=None, symbol_point=None,
                 terminal_build=None,
                 identity_binding_version=None,
                 demo_identity_binding_version=None):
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
        # Canonical hashes of the exact frames this token may
        # evaluate; evaluate_frames rechecks them for every
        # kind, so a token minted over one tape cannot bless
        # a swapped one.
        self._frame_sources = tuple(
            (s["timeframe"], s["sha256"])
            for s in (frame_sources or ()))
        self._frame_rows = tuple(frame_rows or ())
        self._frame_last_closes = tuple(
            frame_last_closes or ())
        # Fail-closed slot: only a len-5 canonical UTC
        # first-open list binds; anything else empties and
        # the persisted state refuses verified shape.
        _opens = tuple(frame_first_opens or ())
        def _canonical_open(v):
            if type(v) is not str:
                return False
            try:
                ts = pd.Timestamp(v)
            except Exception:  # noqa: BLE001
                return False
            return ts.tzinfo is not None and \
                ts.tz_convert("UTC").isoformat() == v
        self._frame_first_opens = _opens if (
            len(_opens) == len(MTF_TFS)
            and all(_canonical_open(v) for v in _opens)
        ) else ()
        self._key_id = key_id
        # Demo-first precondition (mt5_live only; export
        # tokens carry nulls/empty): which exact demo bundle
        # proved the gate, when it and the real bundle were
        # captured, under which key generation, inside which
        # window, and whether an identity change was declared
        # rather than bound. Without these in the token and
        # its persisted state, a live label named the real
        # bundle but not the demo that authorised it -- a
        # declared-change waiver was invisible downstream and
        # two live tokens differing only in their demo were
        # indistinguishable in the record.
        self._captured_at = captured_at
        self._demo_scope = demo_scope
        self._demo_bundle_hash = demo_bundle_hash
        self._demo_captured_at = demo_captured_at
        self._demo_key_id = demo_key_id
        self._demo_gap_seconds = demo_gap_seconds
        self._demo_max_gap_seconds = demo_max_gap_seconds
        self._demo_identity_change_declared = tuple(
            demo_identity_change_declared or ())
        # Account environment, explicit slot from each
        # minter (export: bound identity demo/real/contest;
        # live: verdict environment after the real pin;
        # never derived from kind -- a loosened mint gate
        # must fail closed, not mislabel). The persisted
        # label dropped it, so a demo-account fit export
        # and a real-account one were indistinguishable
        # downstream except via hashes nobody can recompute
        # from the artifact. Inside the attestation it is
        # auditable without echoing login/server.
        self._account_environment = account_environment \
            if account_environment in _ENVIRONMENTS else None
        # Symbol/point, explicit slots from each minter
        # (export: bound identity symbol block; live:
        # verdict symbol fields; never kind-derived).
        # The persisted label dropped them, so XAUUSD
        # (digits 2, point 0.01) and XAUUSDm (digits 3,
        # point 0.001) were indistinguishable downstream
        # -- and friction pricing read the point only
        # from the export identity, so a live XAUUSD tape
        # priced bar spread at the XAUUSDm point, 10x
        # too low. Only the exact allowlisted pairing
        # binds; the measured point is stored as
        # reported (within 1e-6 relative of 10**-digits,
        # the tolerance both lanes admit) -- it is the
        # audit evidence, tolerance-checked everywhere,
        # never silently derived.
        if symbol_name in SYMBOL_DIGITS \
                and type(symbol_digits) is int \
                and SYMBOL_DIGITS[symbol_name] \
                == symbol_digits \
                and type(symbol_point) in (int, float) \
                and math.isfinite(float(symbol_point)) \
                and abs(float(symbol_point)
                        - 10.0 ** -symbol_digits) \
                <= 1e-6 * 10.0 ** -symbol_digits:
            self._symbol_name = symbol_name
            self._symbol_digits = symbol_digits
            self._symbol_point = float(symbol_point)
        else:
            self._symbol_name = None
            self._symbol_digits = None
            self._symbol_point = None
        # Terminal build, explicit slot from each minter
        # (export: bound identity terminal block; live:
        # verdict terminal_build surfaced from the manifest
        # terminal object; never kind-derived, never the
        # producer build_sha -- that names our code, this
        # names the MT5 terminal version that produced the
        # tape). The persisted label dropped it, so a tape
        # from an old/patched terminal build and one from
        # the current build were indistinguishable
        # downstream except via hashes nobody can recompute
        # from the artifact, although identity_binding_hmac
        # already bound it inside the bundle. Only an exact
        # positive int binds (bool/float/str respellings
        # empty the slot and verified state refuses).
        self._terminal_build = terminal_build \
            if type(terminal_build) is int \
            and 0 < terminal_build <= 999_999_999 else None
        # Identity-binding version, explicit slot from each
        # minter (live: verdict identity_binding_version,
        # mint requires exactly 3 -- the spec-bound v3;
        # export: None, the export identity block carries
        # no identity_binding_hmac and exact rebind is its
        # guard). The persisted label dropped it, so a
        # token minted before v3 (when a v2 spec-unbound
        # binding still read complete) grandfathered as
        # indistinguishable from a v3 one downstream.
        # Only exact int 3 binds; bool/float/str/legacy
        # versions empty the slot and verified live state
        # refuses -- re-verify/re-mint, never relabel.
        self._identity_binding_version = \
            identity_binding_version \
            if type(identity_binding_version) is int \
            and identity_binding_version == 3 else None
        # Demo-side identity-binding version, explicit slot
        # from the live minter (verdict demo_first
        # demo_identity_binding_version, mint requires
        # exactly 3; export: None, no demo precondition on
        # that lane). The label stated only the real
        # generation, so the demo generation was
        # implied-by-complete, not label-recomputable -- a
        # token whose demo was spec-unbound read exactly
        # like a v3-demo one downstream. Only exact int 3
        # binds; respellings/legacy empty the slot and
        # verified live state refuses.
        self._demo_identity_binding_version = \
            demo_identity_binding_version \
            if type(demo_identity_binding_version) is int \
            and demo_identity_binding_version == 3 else None
        object.__setattr__(self, "_frozen", True)

    def __setattr__(self, name, value):
        if getattr(self, "_frozen", False):
            raise AttributeError(
                "provenance tokens are immutable")
        object.__setattr__(self, name, value)

    @property
    def kind(self):
        return self._kind

    @property
    def export_identity(self):
        """Sanitised bound identity block (export tokens).

        A copy: mutating the returned dict (e.g. symbol
        point, 10x friction) must not move the token."""
        import copy
        return copy.deepcopy(self._export_identity)

    @property
    def sources(self):
        return [{"timeframe": tf, "sha256": sha}
                for tf, sha in self._sources]

    @property
    def source_hashes(self):
        return [sha for _tf, sha in self._sources]

    @property
    def frame_source_hashes(self):
        return [sha for _tf, sha in self._frame_sources]

    @property
    def key_id(self):
        """Key generation that bound this token, or None."""
        return self._key_id

    @property
    def account_environment(self):
        """Bound account environment or None.

        demo/real/contest for export tokens, real for live
        tokens (explicit slot, not kind-derived)."""
        return self._account_environment

    @property
    def symbol(self):
        """Bound symbol {name, digits, point} or None.

        A copy; only the exact allowlisted pairing
        (XAUUSD/2/0.01, XAUUSDm/3/0.001) ever binds."""
        if self._symbol_name is None:
            return None
        return {"name": self._symbol_name,
                "digits": self._symbol_digits,
                "point": self._symbol_point}

    @property
    def terminal_build(self):
        """Bound MT5 terminal build (positive int) or None.

        The terminal version, not the producer build_sha."""
        return self._terminal_build

    @property
    def identity_binding_version(self):
        """Bound identity-binding version: 3 live, None export."""
        return self._identity_binding_version

    @property
    def demo_identity_binding_version(self):
        """Demo binding version: 3 live, None export."""
        return self._demo_identity_binding_version

    @property
    def symbol_point(self):
        """Canonical point for friction pricing, or None."""
        return self._symbol_point

    @property
    def tape_window(self):
        """Bound capture window per MTF TF (copies).

        First bar open beside last bar close: the true span
        the gate graded, gaps included -- rows alone state
        only the nominal span."""
        return {
            "first_bar_open": list(self._frame_first_opens),
            "last_bar_close": list(self._frame_last_closes),
        }

    @property
    def demo_first(self):
        """Bound demo-first precondition (live tokens).

        A copy; export tokens state nulls/empty -- no demo
        precondition exists on the fit-export lane and none
        may be dressed onto it."""
        return {
            "captured_at": self._captured_at,
            "demo_scope": self._demo_scope,
            "demo_bundle_hash": self._demo_bundle_hash,
            "demo_captured_at": self._demo_captured_at,
            "demo_key_id": self._demo_key_id,
            "demo_gap_seconds": self._demo_gap_seconds,
            "demo_max_gap_seconds":
                self._demo_max_gap_seconds,
            "demo_identity_change_declared": list(
                self._demo_identity_change_declared),
            "demo_identity_binding_version":
                self._demo_identity_binding_version,
        }

    def frames_bound(self, frames) -> bool:
        """Exact evaluated frames match the minted binding."""
        bound = frame_sources(frames)
        return bound is not None and \
            [b["sha256"] for b in bound] == \
            self.frame_source_hashes

    def state(self, attestation_hmac=None,
              evaluated=None) -> dict:
        """Persisted provenance label (unsigned unless HMAC).

        ``evaluated`` names the tape actually graded after
        the decision-clock cap (cap timestamp, per-TF
        hashes, per-TF rows); absent it, the bound uncapped
        frames are named with a null cap. The label is
        inside the attestation HMAC, so cap/hashes/rows
        cannot be restated after signing.
        """
        ev = evaluated if type(evaluated) is dict else None
        return {
            "verified": True,
            "kind": self._kind,
            "label": "verified",
            "source_count": len(self._sources),
            "sources_sha256": self.source_hashes,
            "frame_sources_sha256": self.frame_source_hashes,
            "cap_timestamp":
                ev.get("cap_timestamp") if ev else None,
            "evaluated_frame_sources_sha256": list(
                ev.get("evaluated_frame_sources_sha256") or []
                if ev else self.frame_source_hashes),
            "evaluated_rows": list(
                ev.get("evaluated_rows") or []
                if ev else self._frame_rows),
            "evaluated_last_bar_close": list(
                ev.get("evaluated_last_bar_close") or []
                if ev else self._frame_last_closes),
            # Capture window start, inside the attestation:
            # first bar open per TF beside the last close,
            # so the graded span (gaps included) recomputes
            # from the label -- rows x TF minutes is only
            # the nominal span and a gappy tape read exactly
            # like a dense one. Evaluated (post-cap) opens;
            # the cap truncates the tail, never the head.
            "evaluated_first_bar_open": list(
                ev.get("evaluated_first_bar_open") or []
                if ev else self._frame_first_opens),
            # Never stamp the current generation onto an
            # unlabelled token: rotation must not relabel.
            "key_id": self._key_id,
            "manifest_hash": self._manifest_hash,
            "verification_hash": self._verification_hash,
            "bundle_hash": self._bundle_hash,
            # Demo-first binding, inside the attestation:
            # the exact demo (hash/capture/key/scope/window/
            # declared-change fields) beside the real capture
            # it preceded, so the persisted label recomputes
            # the precondition instead of trusting the mint.
            # Export tokens: nulls/empty, never a dressed demo.
            "captured_at": self._captured_at,
            "demo_scope": self._demo_scope,
            "demo_bundle_hash": self._demo_bundle_hash,
            "demo_captured_at": self._demo_captured_at,
            "demo_key_id": self._demo_key_id,
            "demo_gap_seconds": self._demo_gap_seconds,
            "demo_max_gap_seconds":
                self._demo_max_gap_seconds,
            "demo_identity_change_declared": list(
                self._demo_identity_change_declared),
            "account_environment": self._account_environment,
            "symbol_name": self._symbol_name,
            "symbol_digits": self._symbol_digits,
            "symbol_point": self._symbol_point,
            "terminal_build": self._terminal_build,
            "identity_binding_version":
                self._identity_binding_version,
            "demo_identity_binding_version":
                self._demo_identity_binding_version,
            "capture_authenticity_proven": False,
            "claim_scope":
                "consistency_only_not_capture_authenticity",
            "attestation_hmac": attestation_hmac,
        }


def _hex(value):
    return value if type(value) is str and _HEX64.match(value) \
        else None


def attest_export_report(report, key=None):
    """HMAC attestation over a verify report, or None.

    The unkeyed verification_hash only proves internal
    consistency -- anyone can recompute it over a fabricated
    fit report. The attestation proves the report was
    produced by a holder of the identity key (the verify
    step), which is the same authority that bound the
    export identity. It does not prove capture."""
    raw = identity_key_bytes(key)
    if raw is None or type(report) is not dict:
        return None
    body = {k: v for k, v in report.items()
            if k != "report_attestation_hmac"}
    canonical = _canonical_payload(body)
    if canonical is None:
        return None
    return hmac.new(
        raw, b"forecast-export-verify-v1:" + canonical,
        hashlib.sha256).hexdigest()


def mint_export_provenance(report, frames=None) \
        -> ProvenanceToken | None:
    """Token only from a fit, hash-recomputing verify report
    bound to the exact frames that will be evaluated.

    ``frames`` is required: file hashes name the bundle, but
    only canonical frame hashes name the tape the gate will
    grade. Without frames (or with a partial/unhashable
    stack) nothing mints -- a fit report alone must never
    bless whatever frames a caller later supplies."""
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
            if k not in ("verification_hash", "key_id",
                         "report_attestation_hmac")}
    try:
        canonical = json.dumps(body, sort_keys=True,
                               default=str, allow_nan=False)
    except (TypeError, ValueError):
        return None
    if not hmac.compare_digest(
            hashlib.sha256(canonical.encode()).hexdigest(),
            stated):
        return None
    # Forged-report closure: the report must be attested by
    # the identity key holder, under the current key
    # generation. A fabricated report with a recomputed
    # unkeyed hash and a copied key_id mints nothing.
    if report.get("key_id") != identity_key_id() \
            or identity_key_id() is None:
        return None
    stated_attestation = _hex(
        report.get("report_attestation_hmac"))
    expected_attestation = attest_export_report(report)
    if stated_attestation is None \
            or expected_attestation is None \
            or not hmac.compare_digest(
                expected_attestation, stated_attestation):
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
    bound_frames = frame_sources(frames)
    if bound_frames is None \
            or frame_first_opens(frames) is None:
        return None
    # Mint-time swap closure: the frames must be exactly the
    # frames verify_export_bundle parsed from the hashed
    # bundle bytes, per timeframe -- not merely some frames
    # the caller supplied beside a genuine report.
    stated_frames = report.get("frame_sources")
    if type(stated_frames) is not list \
            or len(stated_frames) != len(MTF_TFS):
        return None
    stated_by_tf = {}
    for entry in stated_frames:
        if type(entry) is not dict \
                or entry.get("timeframe") not in MTF_TFS \
                or entry["timeframe"] in stated_by_tf \
                or _hex(entry.get("sha256")) is None:
            return None
        stated_by_tf[entry["timeframe"]] = entry["sha256"]
    if stated_by_tf != {b["timeframe"]: b["sha256"]
                         for b in bound_frames}:
        return None
    if identity_block["key_id"] != identity_key_id():
        return None
    return ProvenanceToken(
        _SENTINEL, "mt5_export_verified", sources,
        manifest_hash, stated, None,
        export_identity=identity_block,
        account_environment=identity_block["account"]
        ["environment"],
        symbol_name=identity_block["symbol"]["name"],
        symbol_digits=identity_block["symbol"]["digits"],
        symbol_point=identity_block["symbol"]["point"],
        terminal_build=identity_block["terminal"]["build"],
        frame_sources=bound_frames,
        key_id=identity_block["key_id"],
        frame_rows=[len(frames[tf]) for tf in MTF_TFS],
        frame_last_closes=frame_last_closes(frames),
        frame_first_opens=frame_first_opens(frames))


MINT_REFUSAL_REASONS = frozenset({
    "verdict_shape",
    "environment_or_demo_unsatisfied",
    "demo_scope_not_mint_eligible",
    "demo_shape",
    "demo_gap_or_binding",
    "owed_shape",
    "identity_binding_owed",
    "declared_on_bound_scope",
    "declared_scope_mismatch",
    "capture_unparseable",
    "capture_naive",
    "gap_recompute",
    "bundle_age_outside_900s",
    "key_generation",
    "verdict_hmac_key",
    "verdict_canonicalisation",
    "verdict_hmac_mismatch",
    "verdict_owed_unverified",
    "verdict_hash_canonicalisation",
    "verdict_hash",
    "frame_binding_shape",
    "frame_entry",
    "frame_mismatch",
    "frame_closes",
    "frame_first_opens",
    "tape_recency",
    "tape_head_gap",
    "tape_check_exception",
    "manifest_or_bundle_hash",
    "symbol_point_unbound",
    "terminal_build_unbound",
    "identity_binding_version_unbound",
    "demo_identity_binding_version_unbound",
})


def mint_live_provenance_diagnosed(verdict, frames, *, symbol):
    """(token, None) or (None, reason), reason in the closed
    MINT_REFUSAL_REASONS enum (no identity values): the exact
    refusal, not a silent fixture downgrade."""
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
            or type(verdict.get("owed")) is not list \
            or "capture_authenticity_owed" not in (
                verdict.get("owed") or []) \
            or "receipt_binding_hmac_unverified" in (
                verdict.get("owed") or []) \
            or verdict.get("schema") != \
            "goldenswing-terminal-snapshot-runbook-verdict/1" \
            or verdict.get("live_allowed") is not False \
            or verdict.get("promotion_authorized") is not False \
            or verdict.get("sent") is not False \
            or verdict.get("external_send") is not False \
            or verdict.get("deleted") is not False \
            or verdict.get("findings") not in ([], None) \
            or verdict.get("inconsistent_findings") \
            not in ([], None) \
            or verdict.get("blocked_findings") not in ([], None):
        return None, "verdict_shape"
    # Environment/source/demo/age: a signed demo or
    # expired verdict is not live provenance, however
    # genuine its HMAC. Age is wall-clock, never caller.
    _demo = verdict.get("demo_first")
    if verdict.get("environment") != "real" \
            or verdict.get("source") != "live_terminal" \
            or type(_demo) is not dict \
            or _demo.get("required") is not True \
            or _demo.get("satisfied") is not True:
        return None, "environment_or_demo_unsatisfied"
    # Scope allowlist: a demo-first verdict satisfied only
    # by a dual-signed demo rebind proof (demo captured
    # under the retired generation, never re-captured
    # under the active one) is core consistency evidence,
    # never live provenance. Minting requires the demo
    # re-captured under the active generation, exactly as
    # the archive latest-record gate demands.
    if _demo.get("scope") not in (
            "demo_bundle_reverified_bound",
            "demo_bundle_reverified_"
            "identity_change_declared") \
            or "active_generation_demo_capture_owed" in (
                verdict.get("owed") or []):
        return None, "demo_scope_not_mint_eligible"
    # Demo-first precondition binding: the scope label alone
    # is operator attestation. Minting requires the exact
    # demo_first shape verify_bundle now emits, the runbook
    # window (a caller-widened demo_max_gap_seconds -- the
    # archive's 7-day/continuity declarations included --
    # is archive evidence, never live provenance), a
    # strictly-earlier demo whose capture instant recomputes
    # the stated gap against the real capture, the exact
    # demo bundle hash (distinct from the real bundle), the
    # demo on the same active key generation, no rebind
    # fields riding a bound/declared scope, and owed/scope
    # agreement on any declared identity change. Legacy
    # verdicts without the bound demo fields refuse; the
    # remedy is re-verify, never relabel.
    if set(_demo) == {
            "required", "satisfied", "scope", "gap_seconds",
            "max_gap_seconds", "demo_bundle_hash",
            "demo_captured_at", "demo_key_id",
            "demo_rebind_proof_hash", "demo_rebound_at"}:
        # Exact legacy shape missing only the demo
        # generation: distinct refusal, not demo_shape --
        # the demo generation was implied-by-complete.
        return None, \
            "demo_identity_binding_version_unbound"
    if set(_demo) != {
            "required", "satisfied", "scope", "gap_seconds",
            "max_gap_seconds", "demo_bundle_hash",
            "demo_captured_at", "demo_key_id",
            "demo_identity_binding_version",
            "demo_rebind_proof_hash", "demo_rebound_at"}:
        return None, "demo_shape"
    # Demo-side generation stated, not implied: exactly 3.
    # Judged here, before owed, so an honest legacy demo
    # (v0/v1/v2 with propagated owed) refuses by its
    # generation name, not only identity_binding_owed.
    _demo_binding_version = _demo.get(
        "demo_identity_binding_version")
    if type(_demo_binding_version) is not int \
            or _demo_binding_version != 3:
        return None, \
            "demo_identity_binding_version_unbound"
    _gap = _demo.get("gap_seconds")
    _max_gap = _demo.get("max_gap_seconds")
    if type(_gap) is not int or type(_max_gap) is not int \
            or not 1 <= _gap <= 86_400 \
            or not _gap <= _max_gap <= 86_400 \
            or _hex(_demo.get("demo_bundle_hash")) is None \
            or _demo.get("demo_bundle_hash") == \
            verdict.get("bundle_hash") \
            or _demo.get("demo_key_id") != \
            verdict.get("key_id") \
            or _demo.get("demo_rebind_proof_hash") is not None \
            or _demo.get("demo_rebound_at") is not None:
        return None, "demo_gap_or_binding"
    _owed = verdict.get("owed")
    if type(_owed) is not list or any(
            type(_item) is not str for _item in _owed):
        return None, "owed_shape"
    if any(o.startswith("identity_binding")
           for o in _owed):
        # Legacy/v1/unbound identity binding (demo or real)
        # is not live provenance; rebind parity.
        return None, "identity_binding_owed"
    _declared = [o for o in _owed if o.startswith(
        "demo_identity_change_declared:")]
    if _demo.get("scope") == "demo_bundle_reverified_bound" \
            and _declared:
        return None, "declared_on_bound_scope"
    if _demo.get("scope") == (
            "demo_bundle_reverified_"
            "identity_change_declared") and (
            not _declared or any(
                o not in (
                    "demo_identity_change_declared:login_hmac",
                    "demo_identity_change_declared:server_hmac")
                for o in _declared)
            or len(set(_declared)) != len(_declared)):
        return None, "declared_scope_mismatch"
    try:
        _demo_captured = pd.Timestamp(
            _demo.get("demo_captured_at"))
        _real_captured = pd.Timestamp(
            verdict.get("captured_at"))
    except Exception:  # noqa: BLE001
        return None, "capture_unparseable"
    if pd.isna(_demo_captured) or pd.isna(_real_captured) \
            or _demo_captured.tzinfo is None \
            or _real_captured.tzinfo is None:
        return None, "capture_naive"
    _recomputed_gap = (_real_captured.tz_convert("UTC")
                       - _demo_captured.tz_convert("UTC")
                       ).total_seconds()
    # verify_bundle ceils the gap to whole seconds.
    if not _gap - 1 < _recomputed_gap <= _gap:
        return None, "gap_recompute"
    try:
        _captured = pd.Timestamp(verdict.get("captured_at"))
    except Exception:  # noqa: BLE001
        return None, "capture_unparseable"
    if pd.isna(_captured) or _captured.tzinfo is None:
        return None, "capture_naive"
    _age = (pd.Timestamp.now(tz="UTC")
            - _captured.tz_convert("UTC")).total_seconds()
    if not -60 <= _age <= 900:
        return None, "bundle_age_outside_900s"
    # Generation: a verdict captured under a rotated-out
    # key must refuse, never mint relabelled with the
    # current env key. Unlabelled verdicts cannot prove
    # their generation and refuse too.
    if verdict.get("key_id") is None \
            or verdict.get("key_id") != identity_key_id():
        return None, "key_generation"
    # Verdict HMAC: shape + public key_id label are
    # copyable; only the key holder who ran verify_bundle
    # can sign the verdict body (own domain, canonical
    # form identical to terminal_snapshot_runbook).
    _raw = identity_key_bytes()
    _claimed = _hex(verdict.get("verdict_hmac"))
    if _raw is None or _claimed is None:
        return None, "verdict_hmac_key"
    _body = {k: v for k, v in verdict.items()
             if k not in ("verdict_hash", "verdict_hmac")}
    try:
        _canonical = json.dumps(
            _body, sort_keys=True, separators=(",", ":"),
            ensure_ascii=True, default=str).encode()
    except (TypeError, ValueError, RecursionError,
            MemoryError, OverflowError):
        return None, "verdict_canonicalisation"
    _expected = hmac.new(
        _raw, b"terminal-runbook-verdict-v1:" + _canonical,
        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(_expected, _claimed):
        return None, "verdict_hmac_mismatch"
    if "verdict_hmac_unverified" in (verdict.get("owed")
                                     or []) \
            or "verdict_frames_unbound" in (
                verdict.get("owed") or []):
        return None, "verdict_owed_unverified"
    # verdict_hash is excluded from the HMAC; recompute it
    # so per-replay mutation cannot defeat dedupe.
    _vh = _hex(verdict.get("verdict_hash"))
    # runbook hashes the verdict with verdict_hash absent
    # (assigned after); recompute over that exact shape.
    _vbody = {k: v for k, v in verdict.items()
              if k != "verdict_hash"}
    try:
        _vcanon = json.dumps(
            _vbody, sort_keys=True, separators=(",", ":"),
            ensure_ascii=True, default=str).encode()
    except (TypeError, ValueError, RecursionError,
            MemoryError, OverflowError):
        return None, "verdict_hash_canonicalisation"
    if _vh is None or hashlib.sha256(
            _vcanon).hexdigest() != _vh:
        return None, "verdict_hash"
    sources = frame_sources(frames)
    # Frame binding: the signed verdict must name exactly
    # these frames per timeframe (export-lane parity). A
    # genuine verdict beside swapped/doctored tape refuses.
    _stated = verdict.get("frame_sources")
    if sources is None or type(_stated) is not list \
            or len(_stated) != len(MTF_TFS):
        return None, "frame_binding_shape"
    _stated_by_tf = {}
    for _entry in _stated:
        if type(_entry) is not dict \
                or set(_entry) != {"timeframe", "sha256"} \
                or _entry.get("timeframe") not in MTF_TFS \
                or _entry["timeframe"] in _stated_by_tf \
                or _hex(_entry.get("sha256")) is None:
            return None, "frame_entry"
        _stated_by_tf[_entry["timeframe"]] = _entry["sha256"]
    if _stated_by_tf != {s["timeframe"]: s["sha256"]
                         for s in sources}:
        return None, "frame_mismatch"
    closes = frame_last_closes(frames)
    if closes is None:
        return None, "frame_closes"
    if frame_first_opens(frames) is None:
        return None, "frame_first_opens"
    try:
        captured = pd.Timestamp(verdict.get("captured_at"))
        if captured.tzinfo is None:
            return None, "capture_naive"
        captured = captured.tz_convert("UTC")
        # Tape recency vs capture: a fresh verdict must not
        # bless a stale/Franken tape (all TFs, head gap).
        from .mtf import TF_MINUTES as _TFM
        if any(not (-_TFM[tf] * 60 - 60 <= (captured
                            - pd.Timestamp(c)).total_seconds()
                    <= 96 * 3600)
               for tf, c in zip(MTF_TFS, closes)):
            return None, "tape_recency"
        _h1idx = frames["H1"].index
        if _h1idx.tz is None:
            _h1idx = _h1idx.tz_localize("UTC")
        if len(_h1idx) >= 2 and (
                _h1idx.max() - _h1idx.sort_values()[-2]
        ).total_seconds() > 96 * 3600:
            return None, "tape_head_gap"
    except Exception:  # noqa: BLE001
        return None, "tape_check_exception"
    # Symbol/point binding: the verdict must name the
    # exact digits/point beside the symbol (verify_bundle
    # surfaces them from the manifest symbol object).
    # Legacy verdicts naming only the symbol refuse --
    # friction cannot price a live tape from a name
    # alone, and guessing the XAUUSDm point underpriced
    # XAUUSD spread 10x. Re-verify, never relabel.
    _digits = verdict.get("symbol_digits")
    _point = verdict.get("symbol_point")
    if verdict.get("symbol") not in SYMBOL_DIGITS \
            or type(_digits) is not int \
            or SYMBOL_DIGITS[verdict["symbol"]] != _digits \
            or type(_point) not in (int, float) \
            or not math.isfinite(float(_point)) \
            or abs(float(_point) - 10.0 ** -_digits) \
            > 1e-6 * 10.0 ** -_digits:
        return None, "symbol_point_unbound"
    # Terminal-build binding: the verdict must name the
    # exact MT5 build beside the symbol (verify_bundle
    # surfaces it from the manifest terminal object, where
    # identity_binding_hmac already binds it). Legacy
    # verdicts naming no build refuse -- the label cannot
    # state which terminal version produced the tape, and
    # guessing from build_sha (our producer code) would
    # dress a different version as the terminal's.
    # Re-verify, never relabel.
    _build = verdict.get("terminal_build")
    if type(_build) is not int or not 0 < _build <= 999_999_999:
        return None, "terminal_build_unbound"
    # Identity-binding version: the verdict must name the
    # exact binding generation that recomputed (verify_
    # bundle surfaces it). Only v3 binds the quoting spec;
    # a legacy verdict naming no version (minted when v2
    # still read complete) or naming 0/1/2 refuses --
    # the persisted token must state its binding
    # generation, never grandfather a spec-unbound one.
    # Re-verify, never relabel. (Owed identity_binding*
    # already refused above; this closes the signed
    # verdict that simply omits the field.)
    _binding_version = verdict.get(
        "identity_binding_version")
    if type(_binding_version) is not int \
            or _binding_version != 3:
        return None, "identity_binding_version_unbound"
    manifest_hash = _hex(verdict.get("manifest_hash"))
    bundle_hash = _hex(verdict.get("bundle_hash"))
    if sources is None or manifest_hash is None \
            or bundle_hash is None:
        return None, "manifest_or_bundle_hash"
    return (ProvenanceToken(
        _SENTINEL, "mt5_live", sources, manifest_hash, None,
        bundle_hash, frame_sources=sources,
        key_id=verdict["key_id"],
        frame_rows=[len(frames[tf]) for tf in MTF_TFS],
        frame_last_closes=frame_last_closes(frames),
        frame_first_opens=frame_first_opens(frames),
        # Canonical UTC spellings: a respelled capture
        # instant is the same instant, and the persisted
        # label must not carry twin spellings of it.
        captured_at=_real_captured.tz_convert(
            "UTC").isoformat(),
        demo_scope=_demo["scope"],
        demo_bundle_hash=_demo["demo_bundle_hash"],
        demo_captured_at=_demo_captured.tz_convert(
            "UTC").isoformat(),
        demo_key_id=_demo["demo_key_id"],
        demo_gap_seconds=_gap,
        demo_max_gap_seconds=_max_gap,
        demo_identity_change_declared=sorted(
            o.split(":", 1)[1] for o in _declared),
        account_environment=verdict["environment"],
        symbol_name=verdict["symbol"],
        symbol_digits=_digits,
        symbol_point=_point,
        terminal_build=_build,
        identity_binding_version=_binding_version,
        demo_identity_binding_version=
        _demo_binding_version), None)

def mint_live_provenance(verdict, frames, *, symbol):
    token, _reason = mint_live_provenance_diagnosed(
        verdict, frames, symbol=symbol)
    return token
def _canonical_payload(payload) -> bytes | None:
    try:
        return json.dumps(payload, sort_keys=True, default=str,
                          allow_nan=False).encode()
    except (TypeError, ValueError):
        return None


def sign_payload(payload, key=None):
    """HMAC over payload with attestation_hmac blanked.

    Returns hex digest or None without a valid identity key.
    Signs any shape with a matching key_id, legacy labels
    included: attestation alone proves key-holder
    production, never provenance -- consumers must gate on
    verified-state/check first (a re-signed legacy 31-key
    label still refuses there).
    """
    raw = identity_key_bytes(key)
    if raw is None or type(payload) is not dict:
        return None
    body = json.loads(json.dumps(payload, default=str))
    prov = body.get("provenance")
    if type(prov) is not dict:
        return None
    # Rotation: a label bound under another key generation
    # is not signed under this one. Re-bind/re-verify first.
    if prov.get("key_id") != identity_key_id(raw):
        return None
    prov["attestation_hmac"] = None
    body.pop("trigger_blocks", None)
    # Optional content-identity stamp added after signing
    # must not break the attestation it sits beside.
    body.pop("artifact_hash", None)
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
    # A rotated key refuses by label first: the attestation
    # names the generation that signed it, and only that
    # generation verifies it.
    if prov.get("key_id") != identity_key_id(raw):
        return False
    expected = sign_payload(payload, key=raw)
    return expected is not None and hmac.compare_digest(
        expected, stated)
