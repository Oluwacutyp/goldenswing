"""Offline verifiable external proof for an index anchor.

An anchor record (terminal_snapshot_archive) is unkeyed
and remintable: presenting it proves nothing about
external keeping, so ``anchored`` stayed False and
``externality`` stayed ``declared_not_proven``. This
module is the missing verifier for proof an archive
writer cannot mint alone:

- ``rfc3161``: an RFC 3161 TimeStampToken (CMS
  SignedData, eContentType id-ct-TSTInfo) whose
  messageImprint is SHA-256 over the domain-separated
  anchor_hash (``anchor_imprint``), signed by a TSA
  certificate carrying critical EKU timeStamping as its
  sole purpose, chaining to a trust-anchor certificate
  whose SHA-256 fingerprint the *operator pinned*
  out-of-band. The token may carry the chain including
  the root; the pin is what makes it proven -- a
  presenter-supplied root without a matching pin is
  declared, never proven.
- ``transparency``: an RFC 6962 Merkle inclusion proof
  for the domain-separated anchor leaf plus a signed
  tree head (RFC 6962 section 3.5 struct) verified
  against a log SPKI whose SHA-256 fingerprint (the CT
  log_id) the operator pinned out-of-band.

Pure standard library, offline: strict DER parsing,
RSA PKCS#1 v1.5 and ECDSA (P-256/384/521) and Ed25519
signature verification, X.509 chain building. No
network. Revocation: presenter-supplied CRLs
(``revocation_crls_b64``) are checked offline for
every non-root chain certificate at genTime -- a
revoked-at-genTime entry blocks, supplied-but-
incomplete coverage blocks, and the operator may
require CRLs in trust (``rfc3161_revocation_required``);
withholding a newer CRL is undetectable offline, so
freshness stays named owed even when checked. An
archival sequence claim (``revocation_crl_archive``)
is judged strictly -- consecutive CRL numbers,
gapless thisUpdate/nextUpdate coverage from genTime,
path-entry persistence -- and freshness is discharged
only when the operator pins the archival head per
issuer key in trust (``rfc3161_crl_archive_pins``:
AKI, issuer-name hash, CRL number, thisUpdate,
tbs hash), or
requires it (``rfc3161_crl_freshness_required``);
presenter-only sequence evidence never discharges.
Consistency: a supplied RFC 6962 consistency proof
against a prior signed tree head is verified; the
operator may pin that prior head in trust
(``transparency_prior_sth``) or require consistency
(``transparency_consistency_required``) -- an
unpinned prior head proves append-only between two
signed heads, never split-view freedom against the
operator's kept sequence, and that stays named owed.
Gossip evidence (``gossip_sths``: log-signed heads
with consistency paths to/from the presented head)
is cross-checked for split view -- same size with a
different root blocks by name -- and discharges only
when the operator pins a gossip head they observed
independently (``transparency_gossip_pin``) equal to
the presented head itself, or
requires gossip (``transparency_gossip_required``);
presenter-only gossip never discharges. Witness
countersignatures (``witness_cosignatures``) discharge
split-view only as a quorum of distinct operator-pinned
witness keys (``transparency_witness_pins`` +
``transparency_witness_quorum``;
``transparency_witness_required`` makes the quorum
mandatory) cosigning the exact presented head under a
domain-separated payload binding the log_id -- presenter
witness labels, the log key itself, or below-quorum
evidence never discharge. A whole-CRL archival claim
(``{"sequence": true, "whole_crl": true}``, or trust
``rfc3161_crl_whole_required`` forcing it) judges entry
monotonicity for every serial in the sequence, not only
path certificates. A pruning CA may claim
``expired_certs_on_crl_pruning`` with operator opt-in
``rfc3161_crl_expired_pruning_allowed``: every CRL must carry
the expiredCertsOnCRL extension (2.5.29.60, a low-water mark:
entries expired before it may be pruned), gates monotonic;
disappearance is excused only when the gate advanced, and for
the path certificate only when its known expiry precedes the
gate -- for non-path serials the excuse rests on the
CA-signed scope assertion, strictly weaker than strict scope,
and named so. That assertion is bound, not ambient: each
issuer's judged sequence yields an assertion hash over the
exact CRLs (numbers, this/next updates, gates, tbs hashes,
entry counts, IDP/coverage) and the exact pruned-entry
transitions excused under it (serials ride only inside the
hash; bounds expose hash + pruned_count only under operator
assertion trust). Presenter evidence never discharges the
assertion owed; only operator pins in trust
(``rfc3161_crl_expired_pruning_assertion_pins``: AKI, issuer
name hash, pinned interval/thisUpdates/gates, IDP hash,
assertion hash -- minted by
``crl_expired_pruning_assertion_pin`` from CRLs the
operator fetched themselves, never presenter data) exactly
matching every issuer assertion discharge
``external_proof_revocation_expired_pruning_assertion_owed``
(status ``checked_pinned``). A sequence extending beyond a
pin with a matching pinned subinterval verifies but keeps
the owed (``checked_unpinned_beyond_pin``); not covering a
pin, a covered subinterval that differs, missing/unmatched
pins, a pin without pruning opt-in, or a pin conflicting
with strict whole-required all block by name, and
``rfc3161_crl_expired_pruning_assertion_required`` makes
pins mandatory. Pinning proves the presented sequence is
the operator-archived sequence over exactly the pinned
interval with exactly the pinned pruned set; it never
proves a pruned serial was expired, never upgrades gated
scope to strict, and the scope name stays gated -- a
strict-requiring consumer checks scope, not owed alone.
Sequence CRLs must lie within path-cert validity and the
gate cannot exceed thisUpdate, so path-serial pruning is
never excused in a passing sequence (no relaxation). Witness cosignatures may carry a prior head +
consistency path bound into a v2 payload; a quorum of such
carriers proves append-only from each witness's own prior
head (witness-asserted; no prior log signature is carried),
not from the operator's sequence unless that prior
matches the operator pin. A quorum must share one prior.
SHA-1/MD5 anywhere refuse by name; RSASSA-PSS
refuses by name (not implemented, never silently
accepted). A verified proof proves the anchor_hash
existed by the proven time under the pinned trust
anchor -- never capture authenticity, never that the
index contents are true, never live/promotion.
``live_allowed`` / ``promotion_authorized`` / ``sent`` /
``external_send`` / ``deleted`` are always False.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from datetime import datetime, timezone

SCHEMA = "goldenswing-terminal-external-proof/1"
PROOF_KINDS = {"rfc3161", "transparency"}
MAX_TOKEN_BYTES = 65536
MAX_CERTS = 8
MAX_CHAIN_DEPTH = 6
MAX_INCLUSION_PATH = 64
MAX_CRLS = 32
MAX_CRL_TOTAL_BYTES = 8388608
MAX_CRL_BYTES = 1048576
MAX_CRL_ENTRIES = 50000
MAX_CONSISTENCY_PATH = 64
MAX_GOSSIP_STHS = 8
MAX_WITNESSES = 16
MAX_DER_DEPTH = 24
MAX_DER_NODES = 4096
CLOCK_SKEW_SECONDS = 300
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_DOMAIN = b"goldenswing-terminal-index-anchor\x00"
_FALSE_FLAGS = ("live_allowed", "promotion_authorized", "sent",
                "external_send", "deleted")
_HONESTY = (
    "Verified external proof binds this anchor_hash to "
    "a proven time under an operator-pinned trust "
    "anchor (RFC 3161 TSA chain or transparency log "
    "key). It proves the anchor record existed by then; "
    "it never proves capture authenticity, index truth, "
    "or live/promotion. CRL freshness (withheld newer "
    "CRLs) and split-view against an unpinned prior "
    "tree head remain owed where named.")

# OIDs
_OID_SIGNED_DATA = "1.2.840.113549.1.7.2"
_OID_TST_INFO = "1.2.840.113549.1.9.16.1.4"
_OID_CONTENT_TYPE = "1.2.840.113549.1.9.3"
_OID_MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
_OID_SIGNING_TIME = "1.2.840.113549.1.9.5"
_OID_SHA256 = "2.16.840.1.101.3.4.2.1"
_OID_SHA384 = "2.16.840.1.101.3.4.2.2"
_OID_SHA512 = "2.16.840.1.101.3.4.2.3"
_OID_SHA1 = "1.3.14.3.2.26"
_OID_MD5 = "1.2.840.113549.2.5"
_OID_RSA = "1.2.840.113549.1.1.1"
_OID_RSA_PSS = "1.2.840.113549.1.1.10"
_OID_EC = "1.2.840.10045.2.1"
_OID_ED25519 = "1.3.101.112"
_OID_ECDSA_SHA256 = "1.2.840.10045.4.3.2"
_OID_ECDSA_SHA384 = "1.2.840.10045.4.3.3"
_OID_ECDSA_SHA512 = "1.2.840.10045.4.3.4"
_OID_SHA256_RSA = "1.2.840.113549.1.1.11"
_OID_SHA384_RSA = "1.2.840.113549.1.1.12"
_OID_SHA512_RSA = "1.2.840.113549.1.1.13"
_OID_TIME_STAMPING = "1.3.6.1.5.5.7.3.8"
_OID_EKU = "2.5.29.37"
_OID_BASIC_CONSTRAINTS = "2.5.29.19"
_OID_KEY_USAGE = "2.5.29.15"
_OID_AKI = "2.5.29.35"
_OID_CRL_NUMBER = "2.5.29.20"
_OID_DELTA_CRL = "2.5.29.27"
_OID_ISSUING_DP = "2.5.29.28"
_OID_REASON_CODE = "2.5.29.21"
_OID_INVALIDITY_DATE = "2.5.29.24"
_OID_CERT_ISSUER = "2.5.29.29"
_OID_EXPIRED_CERTS_ON_CRL = "2.5.29.60"
_DIGEST_OIDS = {_OID_SHA256: "sha256", _OID_SHA384: "sha384",
                _OID_SHA512: "sha512"}
_DIGEST_INFO_PREFIX = {
    "sha256": bytes.fromhex(
        "3031300d060960864801650304020105000420"),
    "sha384": bytes.fromhex(
        "3041300d060960864801650304020205000430"),
    "sha512": bytes.fromhex(
        "3051300d060960864801650304020305000440")}
_SIG_ALG_DIGEST = {
    _OID_SHA256_RSA: "sha256", _OID_SHA384_RSA: "sha384",
    _OID_SHA512_RSA: "sha512",
    _OID_ECDSA_SHA256: "sha256",
    _OID_ECDSA_SHA384: "sha384",
    _OID_ECDSA_SHA512: "sha512"}
_CURVES = {
    "1.2.840.10045.3.1.7": (  # P-256
        int("ffffffff00000001000000000000000000000000"
            "ffffffffffffffffffffffff", 16),
        int("ffffffff00000001000000000000000000000000"
            "fffffffffffffffffffffffc", 16),
        int("5ac635d8aa3a93e7b3ebbd55769886bc651d06b0"
            "cc53b0f63bce3c3e27d2604b", 16),
        int("6b17d1f2e12c4247f8bce6e563a440f277037d81"
            "2deb33a0f4a13945d898c296", 16),
        int("4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce3357"
            "6b315ececbb6406837bf51f5", 16),
        int("ffffffff00000000ffffffffffffffffbce6faada"
            "7179e84f3b9cac2fc632551", 16)),
    "1.3.132.0.34": (  # P-384
        int("ffffffffffffffffffffffffffffffffffffffff"
            "fffffffffffffffffffffffeffffffff000000000"
            "0000000ffffffff", 16),
        int("ffffffffffffffffffffffffffffffffffffffff"
            "fffffffffffffffffffffffeffffffff000000000"
            "0000000fffffffc", 16),
        int("b3312fa7e23ee7e4988e056be3f82d19181d9c6e"
            "fe8141120314088f5013875ac656398d8a2ed19d2a"
            "85c8edd3ec2aef", 16),
        int("aa87ca22be8b05378eb1c71ef320ad746e1d3b628"
            "ba79b9859f741e082542a385502f25dbf55296c3a5"
            "45e3872760ab7", 16),
        int("3617de4a96262c6f5d9e98bf9292dc29f8f41dbd"
            "289a147ce9da3113b5f0b8c00a60b1ce1d7e819d7a"
            "431d7c90ea0e5f", 16),
        int("ffffffffffffffffffffffffffffffffffffffff"
            "ffffffffc7634d81f4372ddf581a0db248b0a77aece"
            "c196accc52973", 16)),
    "1.3.132.0.35": (  # P-521
        (1 << 521) - 1,
        (1 << 521) - 4,
        int("0051953eb9618e1c9a1f929a21a0b68540eea2da"
            "725b99b315f3b8b489918ef109e156193951ec7e93"
            "7b1652c0bd3bb1bf073573df883d2c34f1ef451fd46"
            "b503f00", 16),
        int("00c6858e06b70404e9cd9e3ecb662395b4429c648"
            "139053fb521f828af606b4d3dbaa14b5e77efe75928"
            "fe1dc127a2ffa8de3348b3c1856a429bf97e7e31c2e"
            "5bd66", 16),
        int("011839296a789a3bc0045c8a5fb42c7d1bd998f5"
            "442849b843f1539d97e72995ef42640c550b9013fad"
            "0761353c7086a272c24088be94769fd16650", 16),
        int("01ffffffffffffffffffffffffffffffffffffff"
            "fffffffffffffffffffffffffffffffffa51868783"
            "bf2f966b7fcc0148f709a5d03bb5c9b8899c47aebb6"
            "fb71e91386409", 16)),
}


def anchor_imprint(anchor_hash: str) -> str:
    """Digest to submit to a TSA / log leaf for an anchor."""
    if not isinstance(anchor_hash, str) \
            or not _HEX64.match(anchor_hash):
        raise ValueError("anchor_hash_malformed")
    return hashlib.sha256(
        _DOMAIN + bytes.fromhex(anchor_hash)).hexdigest()


def _leaf_hash(anchor_hash: str) -> bytes:
    data = _DOMAIN + bytes.fromhex(anchor_hash)
    return hashlib.sha256(b"\x00" + data).digest()


class _DerError(Exception):
    pass


class _Node:
    __slots__ = ("tag", "constructed", "content", "children",
                 "raw", "cls")

    def __init__(self, tag, constructed, content, raw, cls):
        self.tag = tag
        self.constructed = constructed
        self.content = content
        self.raw = raw
        self.cls = cls
        self.children = None


def _parse_der(data: bytes, *, _depth=0, _budget=None) -> _Node:
    """Strict DER: definite minimal lengths, no trailing."""
    if _budget is None:
        _budget = [MAX_DER_NODES]
    node, end = _parse_one(data, 0, _depth, _budget)
    if end != len(data):
        raise _DerError("trailing_bytes")
    return node


def _parse_one(data, offset, depth, budget):
    if depth > MAX_DER_DEPTH:
        raise _DerError("too_deep")
    budget[0] -= 1
    if budget[0] < 0:
        raise _DerError("too_many_nodes")
    if offset + 2 > len(data):
        raise _DerError("truncated")
    first = data[offset]
    cls = first >> 6
    constructed = bool(first & 0x20)
    tag = first & 0x1F
    pos = offset + 1
    if tag == 0x1F:
        tag = 0
        while True:
            if pos >= len(data):
                raise _DerError("truncated_tag")
            byte = data[pos]
            pos += 1
            if tag == 0 and byte == 0x80:
                raise _DerError("nonminimal_tag")
            tag = (tag << 7) | (byte & 0x7F)
            if tag > 0xFFFF:
                raise _DerError("tag_too_large")
            if not byte & 0x80:
                break
        if tag < 31:
            raise _DerError("nonminimal_tag")
    if pos >= len(data):
        raise _DerError("truncated_length")
    length_byte = data[pos]
    pos += 1
    if length_byte == 0x80:
        raise _DerError("indefinite_length")
    if length_byte & 0x80:
        count = length_byte & 0x7F
        if count == 0 or count > 4 or pos + count > len(data):
            raise _DerError("bad_length")
        if data[pos] == 0:
            raise _DerError("nonminimal_length")
        length = int.from_bytes(data[pos:pos + count], "big")
        if length < 128:
            raise _DerError("nonminimal_length")
        pos += count
    else:
        length = length_byte
    if pos + length > len(data):
        raise _DerError("truncated_content")
    content = data[pos:pos + length]
    raw = data[offset:pos + length]
    node = _Node(tag, constructed, content, raw, cls)
    if constructed:
        children = []
        inner = 0
        while inner < length:
            child, inner = _parse_one(
                content, inner, depth + 1, budget)
            children.append(child)
        node.children = children
    return node, pos + length


def _expect(node, tag, cls=0, constructed=None):
    if node.cls != cls or node.tag != tag:
        raise _DerError(f"unexpected_tag_{cls}_{tag}")
    if constructed is not None \
            and node.constructed != constructed:
        raise _DerError("constructed_mismatch")
    return node


def _oid(node) -> str:
    _expect(node, 6, constructed=False)
    content = node.content
    if not content:
        raise _DerError("empty_oid")
    parts = [content[0] // 40, content[0] % 40]
    if parts[0] > 2:
        parts = [2, content[0] - 80]
    value = 0
    pending = False
    for byte in content[1:]:
        if not pending and byte == 0x80:
            raise _DerError("nonminimal_oid")
        pending = True
        value = (value << 7) | (byte & 0x7F)
        if value > (1 << 63):
            raise _DerError("oid_too_large")
        if not byte & 0x80:
            parts.append(value)
            value = 0
            pending = False
    if pending:
        raise _DerError("truncated_oid")
    return ".".join(str(p) for p in parts)


def _int(node, max_bytes=66) -> int:
    _expect(node, 2, constructed=False)
    content = node.content
    if not content or len(content) > max_bytes:
        raise _DerError("bad_integer")
    if len(content) > 1 and (
            (content[0] == 0 and not content[1] & 0x80)
            or (content[0] == 0xFF and content[1] & 0x80)):
        raise _DerError("nonminimal_integer")
    return int.from_bytes(content, "big", signed=True)


def _octets(node) -> bytes:
    _expect(node, 4, constructed=False)
    return node.content


def _bit_string(node) -> bytes:
    _expect(node, 3, constructed=False)
    if not node.content or node.content[0] > 7:
        raise _DerError("bad_bit_string")
    if node.content[0] and len(node.content) == 1:
        raise _DerError("bad_bit_string")
    if node.content[0] and node.content[-1] & (
            (1 << node.content[0]) - 1):
        raise _DerError("bit_string_padding_nonzero")
    return node.content[1:]


def _alg_oid(node) -> str:
    """AlgorithmIdentifier -> OID (params judged by caller)."""
    _expect(node, 16, constructed=True)
    if not node.children or len(node.children) > 2:
        raise _DerError("bad_algorithm_identifier")
    return _oid(node.children[0])


def _parse_time_node(node) -> datetime:
    content = node.content
    try:
        text = content.decode("ascii")
    except UnicodeDecodeError as exc:
        raise _DerError("time_not_ascii") from exc
    if node.tag == 23:  # UTCTime
        match = re.fullmatch(
            r"(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})Z",
            text)
        if not match:
            raise _DerError("utctime_not_canonical_z")
        year = int(match.group(1))
        year += 2000 if year < 50 else 1900
        fields = [year] + [int(match.group(i))
                            for i in range(2, 7)]
    elif node.tag == 24:  # GeneralizedTime
        match = re.fullmatch(
            r"(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})"
            r"(\.\d+)?Z", text)
        if not match:
            raise _DerError("gentime_not_canonical_z")
        if match.group(7) and match.group(7).rstrip("0") \
                == ".":
            raise _DerError("gentime_fraction_trailing_zero")
        fields = [int(match.group(i)) for i in range(1, 7)]
    else:
        raise _DerError("not_a_time")
    try:
        return datetime(*fields, tzinfo=timezone.utc)
    except ValueError as exc:
        raise _DerError("time_out_of_range") from exc


def _rsa_verify(public, digest_name, message, signature):
    modulus, exponent = public
    size = (modulus.bit_length() + 7) // 8
    if modulus.bit_length() < 2048 or exponent < 3 \
            or exponent % 2 == 0 or len(signature) != size:
        return False
    value = int.from_bytes(signature, "big")
    if value >= modulus:
        return False
    encoded = pow(value, exponent, modulus).to_bytes(size, "big")
    digest = hashlib.new(digest_name, message).digest()
    expected_tail = _DIGEST_INFO_PREFIX[digest_name] + digest
    if size < len(expected_tail) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (
        size - len(expected_tail) - 3) + b"\x00" \
        + expected_tail
    return binascii.hexlify(encoded) == \
        binascii.hexlify(expected)


def _ec_add(curve, first, second):
    prime, a, _b, _gx, _gy, _n = curve
    if first is None:
        return second
    if second is None:
        return first
    x1, y1 = first
    x2, y2 = second
    if x1 == x2 and (y1 + y2) % prime == 0:
        return None
    if first == second:
        slope = (3 * x1 * x1 + a) * pow(
            2 * y1, -1, prime) % prime
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, prime) % prime
    x3 = (slope * slope - x1 - x2) % prime
    y3 = (slope * (x1 - x3) - y1) % prime
    return x3, y3


def _ec_mul(curve, scalar, point):
    result = None
    addend = point
    while scalar:
        if scalar & 1:
            result = _ec_add(curve, result, addend)
        addend = _ec_add(curve, addend, addend)
        scalar >>= 1
    return result


def _ecdsa_verify(curve_oid, public_bytes, digest_name,
                  message, signature_der):
    curve = _CURVES.get(curve_oid)
    if curve is None:
        return False
    prime, a, b, gx, gy, order = curve
    size = (prime.bit_length() + 7) // 8
    if len(public_bytes) != 1 + 2 * size \
            or public_bytes[0] != 0x04:
        return False
    qx = int.from_bytes(public_bytes[1:1 + size], "big")
    qy = int.from_bytes(public_bytes[1 + size:], "big")
    if qx >= prime or qy >= prime or (
            qy * qy - (qx * qx * qx + a * qx + b)) % prime:
        return False
    try:
        seq = _parse_der(signature_der)
        _expect(seq, 16, constructed=True)
        if len(seq.children) != 2:
            return False
        r_value = _int(seq.children[0])
        s_value = _int(seq.children[1])
    except _DerError:
        return False
    if not (1 <= r_value < order and 1 <= s_value < order):
        return False
    digest = hashlib.new(digest_name, message).digest()
    z_value = int.from_bytes(digest, "big")
    excess = len(digest) * 8 - order.bit_length()
    if excess > 0:
        z_value >>= excess
    w_value = pow(s_value, -1, order)
    point = _ec_add(
        curve,
        _ec_mul(curve, z_value * w_value % order, (gx, gy)),
        _ec_mul(curve, r_value * w_value % order, (qx, qy)))
    return point is not None and point[0] % order == r_value


_ED_P = (1 << 255) - 19
_ED_L = (1 << 252) + int(
    "14def9dea2f79cd65812631a5cf5d3ed", 16)
_ED_D = (-121665 * pow(121666, -1, _ED_P)) % _ED_P
_ED_I = pow(2, (_ED_P - 1) // 4, _ED_P)


def _ed_decode(data):
    if len(data) != 32:
        return None
    y_value = int.from_bytes(data, "little") & ((1 << 255) - 1)
    sign = data[31] >> 7
    if y_value >= _ED_P:
        return None
    u_value = (y_value * y_value - 1) % _ED_P
    v_value = (_ED_D * y_value * y_value + 1) % _ED_P
    x_value = u_value * pow(v_value, 3, _ED_P) * pow(
        u_value * pow(v_value, 7, _ED_P),
        (_ED_P - 5) // 8, _ED_P) % _ED_P
    check = v_value * x_value * x_value % _ED_P
    if check == (-u_value) % _ED_P:
        x_value = x_value * _ED_I % _ED_P
    elif check != u_value:
        return None
    if x_value == 0 and sign:
        return None
    if x_value & 1 != sign:
        x_value = _ED_P - x_value
    return x_value, y_value


def _ed_add(first, second):
    x1, y1 = first
    x2, y2 = second
    common = _ED_D * x1 * x2 * y1 * y2 % _ED_P
    x3 = (x1 * y2 + x2 * y1) * pow(
        1 + common, -1, _ED_P) % _ED_P
    y3 = (y1 * y2 + x1 * x2) * pow(
        1 - common, -1, _ED_P) % _ED_P
    return x3, y3


def _ed_mul(scalar, point):
    result = (0, 1)
    addend = point
    while scalar:
        if scalar & 1:
            result = _ed_add(result, addend)
        addend = _ed_add(addend, addend)
        scalar >>= 1
    return result


def _ed25519_verify(public_bytes, message, signature):
    if len(public_bytes) != 32 or len(signature) != 64:
        return False
    public_point = _ed_decode(public_bytes)
    r_bytes = signature[:32]
    r_point = _ed_decode(r_bytes)
    s_value = int.from_bytes(signature[32:], "little")
    if public_point is None or r_point is None \
            or s_value >= _ED_L:
        return False
    # Reject small-order public/R points: [8]P == identity.
    for point in (public_point, r_point):
        if _ed_mul(8, point) == (0, 1):
            return False
    base = _ed_decode(bytes([0x58]) + b"\x66" * 31)
    k_value = int.from_bytes(hashlib.sha512(
        r_bytes + public_bytes + message).digest(),
        "little")
    return _ed_mul(s_value, base) == _ed_add(
        r_point, _ed_mul(k_value, public_point))


class _Cert:
    __slots__ = ("raw", "tbs_raw", "serial", "issuer_raw",
                 "subject_raw", "not_before", "not_after",
                 "spki_raw", "key_kind", "key", "curve_oid",
                 "sig_alg", "signature", "eku", "eku_critical",
                 "is_ca", "path_len", "key_usage")


def _parse_spki(node):
    """(kind, key, curve_oid) or raise _DerError."""
    _expect(node, 16, constructed=True)
    if len(node.children) != 2:
        raise _DerError("bad_spki")
    alg_node, bits_node = node.children
    alg = _alg_oid(alg_node)
    key_bytes = _bit_string(bits_node)
    if alg == _OID_RSA:
        seq = _parse_der(key_bytes)
        _expect(seq, 16, constructed=True)
        if len(seq.children) != 2:
            raise _DerError("bad_rsa_key")
        modulus = _int(seq.children[0], max_bytes=1025)
        exponent = _int(seq.children[1], max_bytes=1025)
        if modulus <= 0 or exponent <= 0:
            raise _DerError("bad_rsa_key")
        return "rsa", (modulus, exponent), None
    if alg == _OID_EC:
        if len(alg_node.children) != 2:
            raise _DerError("ec_params_missing")
        curve_oid = _oid(alg_node.children[1])
        if curve_oid not in _CURVES:
            raise _DerError("ec_curve_unsupported")
        return "ec", key_bytes, curve_oid
    if alg == _OID_ED25519:
        if len(key_bytes) != 32:
            raise _DerError("bad_ed25519_key")
        return "ed25519", key_bytes, None
    if alg == _OID_RSA_PSS:
        raise _DerError("rsa_pss_unsupported")
    raise _DerError("spki_algorithm_unsupported")


def _verify_with_key(kind, key, curve_oid, sig_alg,
                     message, signature):
    """Verify signature; sig_alg OID or 'ed25519'/'rsa'."""
    if kind == "ed25519":
        return sig_alg in (_OID_ED25519, "ed25519") and \
            _ed25519_verify(key, message, signature)
    digest_name = _SIG_ALG_DIGEST.get(sig_alg)
    if digest_name is None:
        return False
    if kind == "rsa":
        if sig_alg not in (_OID_SHA256_RSA, _OID_SHA384_RSA,
                           _OID_SHA512_RSA):
            return False
        return _rsa_verify(key, digest_name, message, signature)
    if kind == "ec":
        if sig_alg not in (_OID_ECDSA_SHA256,
                           _OID_ECDSA_SHA384,
                           _OID_ECDSA_SHA512):
            return False
        return _ecdsa_verify(curve_oid, key, digest_name,
                             message, signature)
    return False


def _parse_cert(raw: bytes) -> _Cert:
    cert = _Cert()
    cert.raw = raw
    root = _parse_der(raw)
    _expect(root, 16, constructed=True)
    if len(root.children) != 3:
        raise _DerError("bad_certificate")
    tbs, alg_node, sig_node = root.children
    _expect(tbs, 16, constructed=True)
    cert.tbs_raw = tbs.raw
    cert.sig_alg = _alg_oid(alg_node)
    if cert.sig_alg in (_OID_SHA1, _OID_MD5) or \
            cert.sig_alg.startswith("1.2.840.113549.1.1.5") \
            or cert.sig_alg == "1.2.840.113549.1.1.4":
        raise _DerError("weak_signature_algorithm")
    if cert.sig_alg == _OID_RSA_PSS:
        raise _DerError("rsa_pss_unsupported")
    cert.signature = _bit_string(sig_node)
    fields = list(tbs.children)
    if fields and fields[0].cls == 2 and fields[0].tag == 0:
        version_node = fields.pop(0)
        if not version_node.children or \
                _int(version_node.children[0]) != 2:
            raise _DerError("certificate_not_v3")
    if len(fields) < 6:
        raise _DerError("bad_tbs_certificate")
    cert.serial = _int(fields[0])
    if cert.serial < 0:
        raise _DerError("negative_serial")
    if _alg_oid(fields[1]) != cert.sig_alg:
        raise _DerError("signature_algorithm_mismatch")
    cert.issuer_raw = fields[2].raw
    _expect(fields[3], 16, constructed=True)
    if len(fields[3].children) != 2:
        raise _DerError("bad_validity")
    cert.not_before = _parse_time_node(fields[3].children[0])
    cert.not_after = _parse_time_node(fields[3].children[1])
    if cert.not_after < cert.not_before:
        raise _DerError("validity_inverted")
    cert.subject_raw = fields[4].raw
    cert.spki_raw = fields[5].raw
    cert.key_kind, cert.key, cert.curve_oid = _parse_spki(
        fields[5])
    cert.eku = None
    cert.eku_critical = False
    cert.is_ca = False
    cert.path_len = None
    cert.key_usage = None
    for extra in fields[6:]:
        if extra.cls != 2 or extra.tag not in (1, 2, 3):
            raise _DerError("bad_tbs_trailing_field")
        if extra.tag == 3:
            if not extra.children or len(extra.children) != 1:
                raise _DerError("bad_extensions")
            seq = extra.children[0]
            _expect(seq, 16, constructed=True)
            seen = set()
            for ext in seq.children:
                _expect(ext, 16, constructed=True)
                if len(ext.children) not in (2, 3):
                    raise _DerError("bad_extension")
                ext_oid = _oid(ext.children[0])
                if ext_oid in seen:
                    raise _DerError("duplicate_extension")
                seen.add(ext_oid)
                critical = False
                value_node = ext.children[-1]
                if len(ext.children) == 3:
                    bool_node = ext.children[1]
                    _expect(bool_node, 1, constructed=False)
                    if bool_node.content not in (b"\x00",
                                                 b"\xff"):
                        raise _DerError("bad_boolean")
                    critical = bool_node.content == b"\xff"
                value = _octets(value_node)
                if ext_oid == _OID_EKU:
                    cert.eku_critical = critical
                    eku_seq = _parse_der(value)
                    _expect(eku_seq, 16, constructed=True)
                    cert.eku = [_oid(item)
                                for item in eku_seq.children]
                elif ext_oid == _OID_BASIC_CONSTRAINTS:
                    bc_seq = _parse_der(value)
                    _expect(bc_seq, 16, constructed=True)
                    for item in bc_seq.children:
                        if item.tag == 1 and item.cls == 0:
                            cert.is_ca = item.content == b"\xff"
                        elif item.tag == 2 and item.cls == 0:
                            cert.path_len = _int(item)
                            if cert.path_len < 0:
                                raise _DerError("bad_path_len")
                        else:
                            raise _DerError(
                                "bad_basic_constraints")
                elif ext_oid == _OID_KEY_USAGE:
                    usage_node = _parse_der(value)
                    _expect(usage_node, 3, constructed=False)
                    if not usage_node.content:
                        raise _DerError("bad_key_usage")
                    cert.key_usage = usage_node.content
                elif critical:
                    raise _DerError(
                        "unknown_critical_extension")
    return cert


_OID_ESS_CERT_ID_V2 = "1.2.840.113549.1.9.16.2.47"
_OID_ESS_CERT_ID_V1 = "1.2.840.113549.1.9.16.2.12"
MAX_ACCURACY_SECONDS = 3600
MAX_RSA_BITS = 8192


def _children(node, count=None):
    if not node.constructed or node.children is None:
        raise _DerError("expected_constructed")
    if count is not None and len(node.children) != count:
        raise _DerError("child_count_mismatch")
    return node.children


def _chain_to_pin(leaf, certs, pin_fingerprint, at_time):
    """Unique path leaf->pinned root, or named refusal.

    Name matching is DER byte equality; every link's
    signature verifies over the raw TBS bytes; validity
    is judged at ``at_time`` (genTime), never now.
    Returns (root_cert, findings, path leaf..root)."""
    findings = []
    by_subject = {}
    for cert in certs:
        by_subject.setdefault(cert.subject_raw, []).append(cert)
    path = [leaf]
    seen = {id(leaf)}
    current = leaf
    while True:
        fingerprint = hashlib.sha256(current.raw).hexdigest()
        self_signed = current.issuer_raw == current.subject_raw
        if fingerprint == pin_fingerprint:
            if not self_signed:
                findings.append(
                    "external_proof_trust_anchor_not_self_signed")
            elif not _verify_with_key(
                    current.key_kind, current.key,
                    current.curve_oid, current.sig_alg,
                    current.tbs_raw, current.signature):
                findings.append(
                    "external_proof_trust_anchor_signature_invalid")
            break
        if len(path) > MAX_CHAIN_DEPTH:
            findings.append("external_proof_chain_too_deep")
            break
        issuers = [c for c in by_subject.get(
            current.issuer_raw, []) if id(c) not in seen]
        verified = []
        for issuer in issuers:
            if _verify_with_key(
                    issuer.key_kind, issuer.key,
                    issuer.curve_oid, current.sig_alg,
                    current.tbs_raw, current.signature):
                verified.append(issuer)
        if not verified:
            findings.append(
                "external_proof_chain_unpinned_or_broken")
            break
        if len(verified) > 1:
            findings.append("external_proof_chain_ambiguous")
            break
        issuer = verified[0]
        if not issuer.is_ca:
            findings.append(
                "external_proof_issuer_not_ca")
            break
        if issuer.key_usage is not None:
            usage = issuer.key_usage
            # keyCertSign is bit 5 (0x04 in first byte).
            if len(usage) < 2 or not usage[1] & 0x04:
                findings.append(
                    "external_proof_issuer_key_usage_"
                    "no_key_cert_sign")
                break
        if issuer.eku is not None and \
                _OID_TIME_STAMPING not in issuer.eku:
            findings.append(
                "external_proof_intermediate_eku_"
                "no_time_stamping")
            break
        if issuer.path_len is not None and \
                len(path) - 1 > issuer.path_len:
            findings.append(
                "external_proof_path_len_exceeded")
            break
        seen.add(id(issuer))
        path.append(issuer)
        current = issuer
    for cert in path:
        if not cert.not_before <= at_time <= cert.not_after:
            findings.append(
                "external_proof_certificate_not_valid_at_"
                "proven_time")
            break
        if cert.key_kind == "rsa" and \
                cert.key[0].bit_length() > MAX_RSA_BITS:
            findings.append("external_proof_rsa_key_too_large")
            break
    return (path[-1] if not findings else None), findings, path


# --- CRL revocation (offline, supplied evidence) ---

class _Crl:
    __slots__ = ("issuer_raw", "this_update", "next_update",
                 "entries", "tbs_raw", "sig_alg", "signature",
                 "aki_key_id", "delta", "covers_user",
                 "covers_ca", "number", "reasons",
                 "entry_dates", "idp_raw", "raw_sha256",
                 "expired_certs_on_crl")


def _extension_fields(seq_node):
    """[(oid, critical, value_bytes)] or raise _DerError."""
    _expect(seq_node, 16, constructed=True)
    out = []
    seen = set()
    for ext in seq_node.children:
        _expect(ext, 16, constructed=True)
        if len(ext.children) not in (2, 3):
            raise _DerError("bad_extension")
        ext_oid = _oid(ext.children[0])
        if ext_oid in seen:
            raise _DerError("duplicate_extension")
        seen.add(ext_oid)
        critical = False
        if len(ext.children) == 3:
            bool_node = ext.children[1]
            _expect(bool_node, 1, constructed=False)
            if bool_node.content not in (b"\x00", b"\xff"):
                raise _DerError("bad_boolean")
            critical = bool_node.content == b"\xff"
        out.append((ext_oid, critical,
                    _octets(ext.children[-1])))
    return out


def _crl_time(node):
    """RFC 5280: UTCTime through 2049, else Generalized."""
    moment = _parse_time_node(node)
    if node.tag == 23 and moment.year >= 2050:
        raise _DerError("crl_utctime_year_out_of_range")
    if node.tag == 24 and moment.year < 2050:
        raise _DerError("crl_gentime_year_out_of_range")
    return moment


def _parse_crl(raw: bytes) -> _Crl:
    """RFC 5280 CertificateList, strict DER.

    Delta and indirect CRLs are refused by the caller /
    here: neither alone proves status. Entry effective
    time is invalidityDate when present (it may precede
    revocationDate), else revocationDate."""
    crl = _Crl()
    crl.aki_key_id = None
    crl.delta = False
    crl.covers_user = True
    crl.covers_ca = True
    crl.entries = {}
    crl.reasons = {}
    crl.entry_dates = {}
    crl.idp_raw = None
    crl.expired_certs_on_crl = None
    crl.number = None
    crl.next_update = None
    crl.raw_sha256 = hashlib.sha256(raw).hexdigest()
    root = _parse_der(raw, _budget=[MAX_CRL_ENTRIES * 8])
    _expect(root, 16, constructed=True)
    if len(root.children) != 3:
        raise _DerError("bad_certificate_list")
    tbs, alg_node, sig_node = root.children
    _expect(tbs, 16, constructed=True)
    crl.tbs_raw = tbs.raw
    crl.sig_alg = _alg_oid(alg_node)
    if crl.sig_alg in (_OID_SHA1, _OID_MD5) or \
            crl.sig_alg.startswith("1.2.840.113549.1.1.5") \
            or crl.sig_alg == "1.2.840.113549.1.1.4" \
            or crl.sig_alg == _OID_RSA_PSS:
        raise _DerError("weak_crl_signature_algorithm")
    crl.signature = _bit_string(sig_node)
    fields = list(tbs.children)
    pos = 0
    if pos < len(fields) and fields[pos].cls == 0 \
            and fields[pos].tag == 2:
        if _int(fields[pos]) != 1:  # v2
            raise _DerError("crl_version_not_v2")
        pos += 1
    if len(fields) - pos < 3:
        raise _DerError("bad_tbs_cert_list")
    if _alg_oid(fields[pos]) != crl.sig_alg:
        raise _DerError("crl_signature_algorithm_mismatch")
    pos += 1
    _expect(fields[pos], 16, constructed=True)
    crl.issuer_raw = fields[pos].raw
    pos += 1
    crl.this_update = _crl_time(fields[pos])
    pos += 1
    if pos < len(fields) and fields[pos].cls == 0 \
            and fields[pos].tag in (23, 24):
        crl.next_update = _crl_time(fields[pos])
        pos += 1
        if crl.next_update < crl.this_update:
            raise _DerError("crl_window_inverted")
    if pos < len(fields) and fields[pos].cls == 0 \
            and fields[pos].tag == 16:
        revoked = fields[pos]
        pos += 1
        if len(revoked.children) > MAX_CRL_ENTRIES:
            raise _DerError("crl_too_many_entries")
        for entry in revoked.children:
            _expect(entry, 16, constructed=True)
            if len(entry.children) not in (2, 3):
                raise _DerError("bad_crl_entry")
            serial = _int(entry.children[0])
            if serial < 0:
                raise _DerError("negative_crl_serial")
            revoked_at = _crl_time(entry.children[1])
            effective = revoked_at
            reason_code = None
            invalidity = None
            if len(entry.children) == 3:
                for ext_oid, critical, value in \
                        _extension_fields(entry.children[2]):
                    if ext_oid == _OID_INVALIDITY_DATE:
                        invalidity_node = _parse_der(value)
                        _expect(invalidity_node, 24,
                                constructed=False)
                        invalidity = _parse_time_node(
                            invalidity_node)
                        effective = invalidity
                    elif ext_oid == _OID_REASON_CODE:
                        reason = _parse_der(value)
                        _expect(reason, 10, constructed=False)
                        if len(reason.content) != 1:
                            raise _DerError("bad_reason_code")
                        reason_code = reason.content[0]
                        if reason_code == 8:
                            # removeFromCRL is delta-only.
                            raise _DerError(
                                "remove_from_crl_in_base")
                    elif ext_oid == _OID_CERT_ISSUER:
                        raise _DerError("indirect_crl_entry")
                    elif critical:
                        raise _DerError(
                            "unknown_critical_crl_entry_ext")
            if invalidity is not None \
                    and invalidity > revoked_at:
                raise _DerError(
                    "invalidity_after_revocation_date")
            if serial in crl.entries:
                raise _DerError("duplicate_crl_entry")
            crl.entries[serial] = effective
            crl.reasons[serial] = (reason_code, invalidity)
            crl.entry_dates[serial] = revoked_at
    if pos < len(fields):
        ext_node = fields[pos]
        pos += 1
        if ext_node.cls != 2 or ext_node.tag != 0 \
                or not ext_node.children \
                or len(ext_node.children) != 1:
            raise _DerError("bad_crl_extensions")
        for ext_oid, critical, value in _extension_fields(
                ext_node.children[0]):
            if ext_oid == _OID_DELTA_CRL:
                crl.delta = True
            elif ext_oid == _OID_AKI:
                aki = _parse_der(value)
                _expect(aki, 16, constructed=True)
                for item in aki.children:
                    if item.cls == 2 and item.tag == 0:
                        crl.aki_key_id = item.content
            elif ext_oid == _OID_CRL_NUMBER:
                crl.number = _int(_parse_der(value))
                if crl.number < 0:
                    raise _DerError("negative_crl_number")
            elif ext_oid == _OID_EXPIRED_CERTS_ON_CRL:
                if critical:
                    raise _DerError(
                        "unknown_critical_crl_extension")
                gate_node = _parse_der(value)
                _expect(gate_node, 24, constructed=False)
                if b"." in gate_node.content:
                    raise _DerError(
                        "expired_certs_on_crl_fraction")
                crl.expired_certs_on_crl = \
                    _parse_time_node(gate_node)
            elif ext_oid == _OID_ISSUING_DP:
                crl.idp_raw = value
                idp = _parse_der(value)
                _expect(idp, 16, constructed=True)
                for item in idp.children:
                    if item.cls != 2:
                        raise _DerError("bad_issuing_dp")
                    flag = item.content not in (b"", b"\x00")
                    if item.tag == 1 and flag:
                        crl.covers_ca = False
                    elif item.tag == 2 and flag:
                        crl.covers_user = False
                    elif item.tag == 3:
                        raise _DerError(
                            "crl_partial_reasons_unsupported")
                    elif item.tag == 4 and flag:
                        raise _DerError("indirect_crl")
                    elif item.tag == 5 and flag:
                        raise _DerError(
                            "crl_attribute_certs_only")
            elif critical:
                raise _DerError(
                    "unknown_critical_crl_extension")
    if pos != len(fields):
        raise _DerError("bad_tbs_cert_list_tail")
    return crl


_HEX40 = __import__("re").compile(r"^[0-9a-f]{40}$")


def _crl_archive_trust(trust):
    """(pins_by_aki, freshness_required, findings).

    Pins are operator configuration: the archival head
    (AKI + CRL number + SHA-256 of full CRL DER) the
    operator independently archived per issuer key.
    Presenter data can never mint a pin."""
    if not isinstance(trust, dict):
        return {}, False, []
    required = trust.get("rfc3161_crl_freshness_required")
    if required is not None and not isinstance(required, bool):
        return {}, False, [
            "external_proof_crl_freshness_requirement_"
            "malformed"]
    raw_pins = trust.get("rfc3161_crl_archive_pins")
    if raw_pins is None:
        return {}, bool(required), []
    if not isinstance(raw_pins, list) or not raw_pins \
            or len(raw_pins) > MAX_CRLS:
        return {}, bool(required), [
            "external_proof_crl_archive_pin_malformed"]
    pins = {}
    for pin in raw_pins:
        if not isinstance(pin, dict) or set(pin) != {
                "issuer_key_id", "issuer_name_sha256",
                "crl_number", "this_update",
                "tbs_sha256"} \
                or not isinstance(pin["issuer_key_id"], str) \
                or not _HEX40.match(pin["issuer_key_id"]) \
                or isinstance(pin["crl_number"], bool) \
                or not isinstance(pin["crl_number"], int) \
                or pin["crl_number"] < 0 \
                or not isinstance(
                    pin["issuer_name_sha256"], str) \
                or not _HEX64.match(
                    pin["issuer_name_sha256"]) \
                or not isinstance(pin["this_update"], str) \
                or not isinstance(pin["tbs_sha256"], str) \
                or not _HEX64.match(pin["tbs_sha256"]) \
                or pin["issuer_key_id"] in pins:
            return {}, bool(required), [
                "external_proof_crl_archive_pin_malformed"]
        pins[pin["issuer_key_id"]] = pin
    return pins, bool(required), []


_ASSERTION_PIN_KEYS = {
    "issuer_key_id", "issuer_name_sha256",
    "first_crl_number", "last_crl_number",
    "first_this_update", "last_this_update",
    "expired_certs_on_crl_first",
    "expired_certs_on_crl_last", "idp_sha256",
    "assertion_sha256"}


def _parse_iso_z(value):
    """Strict %Y-%m-%dT%H:%M:%SZ or None."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.strptime(
            value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    if moment.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        return None
    return moment.replace(tzinfo=timezone.utc)


def _crl_assertion_trust(trust):
    """(pins_by_aki, required, findings) for gated scope.

    An assertion pin is operator configuration: the
    exact CA completeness assertion (issuer key/name,
    pinned interval and gates, IDP, assertion hash
    over the judged sequence and its excused pruned
    set) the operator accepted out-of-band, minted
    from CRLs the operator fetched themselves (see
    crl_expired_pruning_assertion_pin). Presenter data
    can never mint a pin, and a pin is never silently
    ignored: unmatched, missing, not-reached, or
    mismatched pins block."""
    if not isinstance(trust, dict):
        return {}, False, []
    required = trust.get(
        "rfc3161_crl_expired_pruning_assertion_required")
    if required is not None and not isinstance(required, bool):
        return {}, False, [
            "external_proof_crl_expired_pruning_assertion_"
            "requirement_malformed"]
    raw_pins = trust.get(
        "rfc3161_crl_expired_pruning_assertion_pins")
    if raw_pins is None:
        return {}, bool(required), []
    malformed = (({}, bool(required), [
        "external_proof_crl_expired_pruning_assertion_"
        "pin_malformed"]))
    if not isinstance(raw_pins, list) or not raw_pins \
            or len(raw_pins) > MAX_CRLS:
        return malformed
    pins = {}
    for pin in raw_pins:
        if not isinstance(pin, dict) \
                or set(pin) != _ASSERTION_PIN_KEYS:
            return malformed
        numbers = (pin["first_crl_number"],
                   pin["last_crl_number"])
        times = [_parse_iso_z(pin[field]) for field in (
            "first_this_update", "last_this_update",
            "expired_certs_on_crl_first",
            "expired_certs_on_crl_last")]
        if not isinstance(pin["issuer_key_id"], str) \
                or not _HEX40.match(pin["issuer_key_id"]) \
                or pin["issuer_key_id"] in pins \
                or any(isinstance(number, bool)
                       or not isinstance(number, int)
                       or number < 0 for number in numbers) \
                or numbers[0] > numbers[1] \
                or any(moment is None for moment in times) \
                or times[0] > times[1] \
                or times[2] > times[3] \
                or times[3] > times[1] \
                or not isinstance(
                    pin["issuer_name_sha256"], str) \
                or not _HEX64.match(
                    pin["issuer_name_sha256"]) \
                or not isinstance(pin["assertion_sha256"], str) \
                or not _HEX64.match(pin["assertion_sha256"]) \
                or not (pin["idp_sha256"] is None
                        or (isinstance(pin["idp_sha256"], str)
                            and _HEX64.match(
                                pin["idp_sha256"]))):
            return malformed
        pins[pin["issuer_key_id"]] = pin
    return pins, bool(required), []


def _iso_z(moment):
    if moment is None:
        return None
    return (f"{moment.year:04d}-{moment.month:02d}-"
            f"{moment.day:02d}T{moment.hour:02d}:"
            f"{moment.minute:02d}:{moment.second:02d}Z")


def _expired_pruning_assertion(sequence, pruned):
    """Hash binding one issuer's gated completeness claim.

    The record names the issuer, every judged CRL
    (number, this/next update, gate, tbs hash, entry
    count, IDP/coverage), and every entry whose
    disappearance the gate excused (serial as decimal
    string, reason, revocation/effective dates, the
    CRL pair and gates it vanished under). Any change
    -- tail extension, different excused set, spliced
    partition -- changes the hash. Serials ride only
    inside the hash; bounds expose hash + count."""
    record = {
        "schema":
            "goldenswing-crl-expired-pruning-assertion/1",
        "issuer_key_id": sequence[0].aki_key_id.hex()
            if sequence[0].aki_key_id else None,
        "issuer_name_sha256": hashlib.sha256(
            sequence[0].issuer_raw).hexdigest(),
        "crls": [{
            "number": crl.number,
            "this_update": _iso_z(crl.this_update),
            "next_update": _iso_z(crl.next_update),
            "expired_certs_on_crl":
                _iso_z(crl.expired_certs_on_crl),
            "tbs_sha256": hashlib.sha256(
                crl.tbs_raw).hexdigest(),
            "entry_count": len(crl.entries),
            "idp_sha256": hashlib.sha256(
                crl.idp_raw).hexdigest()
                if crl.idp_raw is not None else None,
            "covers_ca": crl.covers_ca,
            "covers_user": crl.covers_user,
        } for crl in sequence],
        "pruned": sorted(
            pruned,
            key=lambda item: (
                item["disappeared_in_crl_number"],
                int(item["serial"]))),
        "pruned_count": len(pruned),
        "total_entry_count": sum(
            len(crl.entries) for crl in sequence),
    }
    canonical = json.dumps(
        record, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True).encode()
    digest = hashlib.sha256(
        b"goldenswing-crl-expired-pruning-assertion/1\x00"
        + canonical).hexdigest()
    return digest, record["issuer_name_sha256"]

def _pruned_transitions(sequence):
    """Excused pruned transitions, or raise ValueError.

    Shared shape with _judge_crl_archive's gated excuse
    (non-hold disappearance only on an advancing gate;
    hold releases are not prunes), without a path
    serial: a pin minted here still cannot excuse the
    path certificate at verify time."""
    pruned = []
    pruned_serials = set()
    first_seen = {}
    for crl in sequence:
        for serial in crl.entries:
            first_seen.setdefault(serial, (
                crl.entries[serial],
                crl.reasons.get(serial),
                crl.entry_dates.get(serial)))
    present = [set(crl.entries) for crl in sequence]
    for serial, seen in first_seen.items():
        seen_present = False
        absent_after = False
        for crl, here in zip(sequence, present):
            if serial in here:
                if absent_after and (
                        crl.entries[serial],
                        crl.reasons.get(serial),
                        crl.entry_dates.get(serial)) != seen:
                    raise ValueError("entry_mutated")
                seen_present = True
            elif seen_present:
                absent_after = True
    for prev, cur in zip(sequence, sequence[1:]):
        for serial in cur.entries:
            if serial in pruned_serials:
                raise ValueError("pruned_entry_reappeared")
        for serial, prev_entry in prev.entries.items():
            cur_entry = cur.entries.get(serial)
            if cur_entry is None:
                if prev.reasons.get(
                        serial, (None, None))[0] == 6:
                    continue
                if not (cur.expired_certs_on_crl
                        > prev.expired_certs_on_crl):
                    raise ValueError(
                        "entry_disappeared_without_gate_"
                        "advance")
                pruned_serials.add(serial)
                pruned.append({
                    "serial": str(serial),
                    "reason_code": prev.reasons.get(
                        serial, (None, None))[0],
                    "revoked_at": _iso_z(
                        prev.entry_dates.get(serial)),
                    "effective_at": _iso_z(prev_entry),
                    "last_seen_crl_number": prev.number,
                    "disappeared_in_crl_number": cur.number,
                    "gate_before": _iso_z(
                        prev.expired_certs_on_crl),
                    "gate_at_disappearance": _iso_z(
                        cur.expired_certs_on_crl)})
            elif prev_entry != cur_entry \
                    or prev.reasons.get(serial) \
                    != cur.reasons.get(serial) \
                    or prev.entry_dates.get(serial) \
                    != cur.entry_dates.get(serial):
                prev_reason, prev_inv = prev.reasons.get(
                    serial, (None, None))
                cur_reason, cur_inv = cur.reasons.get(
                    serial, (None, None))
                same_revoked = prev.entry_dates.get(
                    serial) == cur.entry_dates.get(serial)
                if cur_reason == 6 and prev_reason != 6:
                    raise ValueError("entry_mutated")
                allowed = same_revoked and (
                    prev_reason == 6
                    or (prev_inv is None
                        and cur_inv is not None
                        and cur_entry <= prev_entry
                        and (cur_reason or 0)
                        == (prev_reason or 0))
                    or ((prev_reason or 0) == 0
                        and prev_entry == cur_entry
                        and prev_inv == cur_inv))
                if not allowed:
                    raise ValueError("entry_mutated")
        for serial in cur.entries:
            if serial not in prev.entries and min(
                    cur.entry_dates[serial],
                    cur.entries[serial]) <= prev.this_update:
                raise ValueError("entry_backdated")
    return pruned


def crl_expired_pruning_assertion_pin(crl_ders):
    """Mint an operator assertion pin from archived CRLs.

    Operator tooling only: call this on CRL DER bytes
    the operator fetched/archived themselves, then
    place the returned pin in trust under
    ``rfc3161_crl_expired_pruning_assertion_pins``.
    A presenter-computed pin in proof data is never
    read. Raises ValueError naming why the sequence
    is not gated-claimable. The pin binds the exact
    interval/gates/IDP and assertion hash; it accepts
    that excused set as operator-bound, never proves
    a pruned serial was expired, and never upgrades
    gated scope to strict. The helper cannot check
    signature validity, path-serial pruning (never
    excused at verify), cert-validity windows, or
    genTime coverage; a minted pin over a sequence
    failing those still blocks at verify by name."""
    if not isinstance(crl_ders, (list, tuple)) \
            or not crl_ders or len(crl_ders) > MAX_CRLS:
        raise ValueError("crl_sequence_malformed")
    by_number = {}
    for raw in crl_ders:
        if not isinstance(raw, (bytes, bytearray)) \
                or not raw or len(raw) > MAX_CRL_BYTES:
            raise ValueError("crl_malformed")
        try:
            crl = _parse_crl(bytes(raw))
        except _DerError:
            raise ValueError("crl_malformed") from None
        if crl.delta:
            raise ValueError("crl_delta_unsupported")
        if crl.number is None:
            raise ValueError("crl_number_missing")
        if crl.aki_key_id is None:
            raise ValueError("crl_aki_missing")
        if len(crl.aki_key_id) != 20:
            raise ValueError("crl_aki_malformed")
        if crl.expired_certs_on_crl is None:
            raise ValueError("pruning_gate_missing")
        if crl.expired_certs_on_crl > crl.this_update:
            raise ValueError("pruning_gate_future")
        if crl.next_update is None:
            raise ValueError("crl_next_update_missing")
        if any(reason not in (None, 0, 1, 2, 3, 4, 5, 6,
                              9, 10)
               for reason, _inv in crl.reasons.values()):
            raise ValueError("entry_reason_unknown")
        if any(revoked_at > crl.this_update
               for revoked_at in crl.entry_dates.values()):
            raise ValueError("entry_future")
        existing = by_number.get(crl.number)
        if existing is not None:
            if existing.tbs_raw != crl.tbs_raw:
                raise ValueError("crl_conflicting")
            continue  # duplicate padding is inert
        by_number[crl.number] = crl
    sequence = [by_number[number]
                for number in sorted(by_number)]
    if len({crl.issuer_raw for crl in sequence}) != 1 \
            or len({crl.aki_key_id for crl in sequence}) != 1:
        raise ValueError("crl_issuer_mismatch")
    if len({crl.idp_raw for crl in sequence}) != 1:
        raise ValueError("crl_partition_mismatch")
    for prev, cur in zip(sequence, sequence[1:]):
        if cur.number != prev.number + 1:
            raise ValueError("crl_sequence_gap")
        if cur.this_update <= prev.this_update:
            raise ValueError("crl_time_regression")
        if prev.next_update < cur.this_update:
            raise ValueError("crl_next_update_gap")
        if cur.expired_certs_on_crl \
                < prev.expired_certs_on_crl:
            raise ValueError("pruning_gate_regression")
    pruned = _pruned_transitions(sequence)
    digest, name_hash = _expired_pruning_assertion(
        sequence, pruned)
    return {
        "issuer_key_id": sequence[0].aki_key_id.hex(),
        "issuer_name_sha256": name_hash,
        "first_crl_number": sequence[0].number,
        "last_crl_number": sequence[-1].number,
        "first_this_update": _iso_z(
            sequence[0].this_update),
        "last_this_update": _iso_z(
            sequence[-1].this_update),
        "expired_certs_on_crl_first": _iso_z(
            sequence[0].expired_certs_on_crl),
        "expired_certs_on_crl_last": _iso_z(
            sequence[-1].expired_certs_on_crl),
        "idp_sha256": hashlib.sha256(
            sequence[0].idp_raw).hexdigest()
            if sequence[0].idp_raw is not None else None,
        "assertion_sha256": digest}


def _judge_crl_archive(cert, validated, pins, gen_time, now,
                       whole=False, expired_gated=False,
                       assertion_bound=False):
    """Strict archival sequence for one path cert.

    Default scope is the path certificate serial only;
    ``whole`` judges entry monotonicity for every serial
    (disappearance except certificateHold release,
    mutation, backdated/future additions). Returns
    (findings, pinned_head_time, bounds, assertion):
    the operator-pinned head's thisUpdate when a pin
    binds this issuer, else None. A tail beyond the
    pin is judged but never upgrades the discharge.
    ``assertion`` carries the gated sequence + pruned
    transitions for operator assertion-pin judging;
    bounds gain assertion fields only when the
    operator supplied assertion trust, preserving
    gated-unpinned verdict shapes."""
    from datetime import timedelta
    findings = []
    # Duplicate padding dedupes by (number, tbs): a
    # re-signed copy of the same CRL is the same
    # assertion; same number with different tbs
    # already blocked as conflicting.
    by_sha = {}
    for crl in validated:
        by_sha.setdefault(
            (crl.number,
             hashlib.sha256(crl.tbs_raw).digest()), crl)
    sequence = sorted(by_sha.values(),
                      key=lambda crl: crl.number)
    if not sequence:
        return ["external_proof_crl_archive_sequence_"
                "missing"], None, None, None
    bounds = {
        "issuer_key_id": sequence[0].aki_key_id.hex()
            if sequence[0].aki_key_id else None,
        "first_crl_number": sequence[0].number,
        "last_crl_number": sequence[-1].number,
        "first_this_update": sequence[0].this_update
            .strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_this_update": sequence[-1].this_update
            .strftime("%Y-%m-%dT%H:%M:%SZ")}
    if expired_gated:
        gates = [crl.expired_certs_on_crl
                 for crl in sequence]
        if any(gate is None for gate in gates):
            findings.append(
                "external_proof_crl_archive_whole_"
                "pruning_gate_missing")
        else:
            bounds["expired_certs_on_crl_first"] = \
                gates[0].strftime("%Y-%m-%dT%H:%M:%SZ")
            bounds["expired_certs_on_crl_last"] = \
                gates[-1].strftime("%Y-%m-%dT%H:%M:%SZ")
            for crl in sequence:
                if crl.expired_certs_on_crl \
                        > crl.this_update:
                    findings.append(
                        "external_proof_crl_archive_whole_"
                        "pruning_gate_future")
            for prev, cur in zip(sequence, sequence[1:]):
                if cur.expired_certs_on_crl \
                        < prev.expired_certs_on_crl:
                    findings.append(
                        "external_proof_crl_archive_whole_"
                        "pruning_gate_regression")
    if whole and len({crl.idp_raw for crl in sequence}) > 1:
        # CRL numbers may be per-partition: splicing
        # partitions could hide a disappearance.
        findings.append(
            "external_proof_crl_archive_whole_partition_"
            "mismatch")
    for crl in sequence:
        if cert.is_ca and not crl.covers_ca:
            findings.append(
                "external_proof_crl_archive_scope_mismatch")
        if not cert.is_ca and not crl.covers_user:
            findings.append(
                "external_proof_crl_archive_scope_mismatch")
        if crl.next_update is None:
            findings.append(
                "external_proof_crl_archive_next_update_"
                "missing")
        if crl.this_update > now + timedelta(
                seconds=CLOCK_SKEW_SECONDS):
            findings.append(
                "external_proof_crl_archive_future_crl")
        if crl.this_update < cert.not_before \
                or crl.this_update > cert.not_after:
            findings.append(
                "external_proof_crl_archive_outside_"
                "validity")
        if whole and any(
                reason not in (None, 0, 1, 2, 3, 4, 5, 6,
                               9, 10)
                for reason, _inv in crl.reasons.values()):
            findings.append(
                "external_proof_crl_archive_whole_entry_"
                "reason_unknown")
        if whole and any(
                revoked_at > crl.this_update
                for revoked_at in crl.entry_dates.values()):
            findings.append(
                "external_proof_crl_archive_whole_entry_"
                "future")
    first_seen = {}
    if whole:
        for crl in sequence:
            for serial in crl.entries:
                seen = (crl.entries[serial],
                        crl.reasons.get(serial),
                        crl.entry_dates.get(serial))
                # Reappearance after absence must match
                # first-seen exactly (checked below).
                first_seen.setdefault(serial, seen)
        # Absence-then-reappearance check:
        present = [set(crl.entries) for crl in sequence]
        for serial, seen in first_seen.items():
            seen_present = False
            absent_after = False
            for crl, here in zip(sequence, present):
                if serial in here:
                    if absent_after:
                        now_seen = (
                            crl.entries[serial],
                            crl.reasons.get(serial),
                            crl.entry_dates.get(serial))
                        if now_seen != seen:
                            findings.append(
                                "external_proof_crl_archive_"
                                "whole_entry_mutated")
                    seen_present = True
                elif seen_present:
                    absent_after = True
    pruned_serials = set()
    pruned = []
    for prev, cur in zip(sequence, sequence[1:]):
        if cur.number != prev.number + 1:
            findings.append(
                "external_proof_crl_archive_sequence_gap")
        if cur.this_update <= prev.this_update:
            findings.append(
                "external_proof_crl_archive_time_"
                "regression")
        if expired_gated and prev.next_update is not None \
                and prev.next_update < cur.this_update:
            findings.append(
                "external_proof_crl_archive_next_update_gap")
        if whole:
            for serial in cur.entries:
                if serial in pruned_serials:
                    findings.append(
                        "external_proof_crl_archive_whole_"
                        "pruned_entry_reappeared")
            for serial, prev_entry in prev.entries.items():
                cur_entry = cur.entries.get(serial)
                if cur_entry is None:
                    if prev.reasons.get(
                            serial, (None, None))[0] != 6:
                        excused = expired_gated and \
                            prev.expired_certs_on_crl \
                            is not None and \
                            cur.expired_certs_on_crl \
                            is not None and \
                            cur.expired_certs_on_crl > \
                            prev.expired_certs_on_crl and \
                            (serial != cert.serial or
                             cert.not_after <
                             cur.expired_certs_on_crl)
                        if excused:
                            pruned_serials.add(serial)
                            pruned.append({
                                "serial": str(serial),
                                "reason_code":
                                    prev.reasons.get(
                                        serial,
                                        (None, None))[0],
                                "revoked_at": _iso_z(
                                    prev.entry_dates.get(
                                        serial)),
                                "effective_at":
                                    _iso_z(prev_entry),
                                "last_seen_crl_number":
                                    prev.number,
                                "disappeared_in_crl_number":
                                    cur.number,
                                "gate_before": _iso_z(
                                    prev.expired_certs_on_crl),
                                "gate_at_disappearance":
                                    _iso_z(
                                        cur.expired_certs_on_crl),
                            })
                        else:
                            findings.append(
                                "external_proof_crl_archive_"
                                "whole_entry_disappeared")
                elif prev_entry != cur_entry or \
                        prev.reasons.get(serial) != \
                        cur.reasons.get(serial) or \
                        prev.entry_dates.get(serial) != \
                        cur.entry_dates.get(serial):
                    prev_reason, prev_inv = prev.reasons.get(
                        serial, (None, None))
                    cur_reason, cur_inv = cur.reasons.get(
                        serial, (None, None))
                    same_revoked = prev.entry_dates.get(
                        serial) == cur.entry_dates.get(serial)
                    # Legitimate transitions, not mutation:
                    # hold -> final reason; invalidityDate
                    # added later (effective only earlier);
                    # unspecified -> specific reason. Parsed
                    # fields only -- unknown non-critical
                    # entry extensions are not judged.
                    if cur_reason == 6 and prev_reason != 6:
                        # Hold laundering: finally-revoked
                        # -> hold -> disappearance would
                        # bypass every gate.
                        findings.append(
                            "external_proof_crl_archive_"
                            "whole_entry_mutated")
                    allowed = same_revoked and (
                        prev_reason == 6
                        or (prev_inv is None
                            and cur_inv is not None
                            and cur_entry <= prev_entry
                            and (cur_reason or 0)
                            == (prev_reason or 0))
                        or ((prev_reason or 0) == 0
                            and prev_entry == cur_entry
                            and prev_inv == cur_inv))
                    if not allowed:
                        findings.append(
                            "external_proof_crl_archive_"
                            "whole_entry_mutated")
            for serial in cur.entries:
                if serial not in prev.entries and \
                        min(cur.entry_dates[serial],
                            cur.entries[serial]) <= \
                        prev.this_update:
                    # Appearing now with a revocation date
                    # before the previous CRL was issued:
                    # the previous CRL omitted it or the
                    # entry was backdated.
                    findings.append(
                        "external_proof_crl_archive_whole_"
                        "entry_backdated")
            continue
        # Path-serial entry persistence: disappearance
        # before expiry blocks (certificateHold release
        # excepted); any mutation of effective time or
        # reason blocks.
        prev_entry = prev.entries.get(cert.serial)
        cur_entry = cur.entries.get(cert.serial)
        if prev_entry is not None and cur_entry is None:
            prev_reason = prev.reasons.get(
                cert.serial, (None, None))[0]
            if prev_reason != 6:
                findings.append(
                    "external_proof_crl_archive_entry_"
                    "disappeared")
        elif prev_entry is not None and cur_entry is not None:
            if prev_entry != cur_entry or prev.reasons.get(
                    cert.serial) != cur.reasons.get(
                        cert.serial):
                findings.append(
                    "external_proof_crl_archive_entry_"
                    "mutated")
    if not any(crl.this_update <= gen_time
               and crl.next_update is not None
               and crl.next_update >= gen_time
               for crl in sequence):
        findings.append(
            "external_proof_crl_archive_no_covering_crl")
    pinned_time = None
    if pins:
        aki_hex = sequence[0].aki_key_id.hex() \
            if sequence[0].aki_key_id else None
        pin = pins.get(aki_hex)
        if pin is None:
            findings.append(
                "external_proof_crl_archive_pin_missing")
        else:
            head = [crl for crl in sequence
                    if crl.number == pin["crl_number"]]
            if not head:
                # Sequence ends before the pinned head:
                # withholding is now known, not owed.
                findings.append(
                    "external_proof_crl_archive_pin_"
                    "not_reached")
            else:
                crl = head[0]
                if hashlib.sha256(
                        crl.issuer_raw).hexdigest() \
                        != pin["issuer_name_sha256"] \
                        or hashlib.sha256(
                            crl.tbs_raw).hexdigest() \
                        != pin["tbs_sha256"] \
                        or crl.this_update.strftime(
                            "%Y-%m-%dT%H:%M:%SZ") \
                        != pin["this_update"]:
                    findings.append(
                        "external_proof_crl_archive_pin_"
                        "mismatch")
                elif crl.this_update < gen_time:
                    findings.append(
                        "external_proof_crl_archive_pin_"
                        "stale_before_gen_time")
                else:
                    pinned_time = crl.this_update
    assertion = None
    if expired_gated:
        digest, name_hash = _expired_pruning_assertion(
            sequence, pruned)
        assertion = {
            "issuer_key_id": bounds["issuer_key_id"],
            "issuer_name_sha256": name_hash,
            "sequence": sequence, "pruned": pruned,
            "assertion_sha256": digest}
        if assertion_bound:
            bounds["pruned_count"] = len(pruned)
            bounds["assertion_sha256"] = digest
    return sorted(set(findings)), pinned_time, bounds, \
        assertion



def _check_revocation(path, crls_b64, trust, gen_time, now,
                      archive_claim=None):
    """Judge supplied CRLs for path[:-1] at gen_time.

    The pinned root is the operator's trust decision and
    is not CRL-checked. Supplied evidence must cover
    every non-root certificate or it blocks; absent
    evidence blocks only when the operator required it.
    Archival claim / operator archive pins / freshness
    requirement force strict sequence judging (see
    module docstring); status then distinguishes
    pinned from presenter-only sequence evidence.
    Returns (findings, status, checked_as_of, scope,
    bounds, assertion_status); assertion_status is
    None unless operator assertion trust was supplied."""
    required = trust.get("rfc3161_revocation_required") \
        if isinstance(trust, dict) else None
    if required is not None and not isinstance(required, bool):
        return ["external_proof_revocation_requirement_"
                "malformed"], "invalid", None, \
            "path_certificates", [], None
    whole_required = trust.get("rfc3161_crl_whole_required") \
        if isinstance(trust, dict) else None
    if whole_required is not None and not isinstance(
            whole_required, bool):
        return ["external_proof_crl_whole_requirement_"
                "malformed"], "invalid", None, \
            "path_certificates", [], None
    pruning_allowed = trust.get(
        "rfc3161_crl_expired_pruning_allowed") \
        if isinstance(trust, dict) else None
    if pruning_allowed is not None and not isinstance(
            pruning_allowed, bool):
        return ["external_proof_crl_expired_pruning_"
                "requirement_malformed"], "invalid", None, \
            "path_certificates", [], None
    pins, freshness_required, pin_findings = \
        _crl_archive_trust(trust)
    if pin_findings:
        return pin_findings, "invalid", None, \
            "path_certificates", [], None
    assertion_pins, assertion_required, \
        assertion_findings = _crl_assertion_trust(trust)
    if assertion_findings:
        return assertion_findings, "invalid", None, \
            "path_certificates", [], "invalid"
    whole_claim = False
    pruning_claim = False
    if archive_claim is not None:
        if not isinstance(archive_claim, dict) or \
                archive_claim.get("sequence") is not True or \
                not set(archive_claim) <= {
                    "sequence", "whole_crl",
                    "expired_certs_on_crl_pruning"} or \
                archive_claim.get("whole_crl", True) is not True \
                or archive_claim.get(
                    "expired_certs_on_crl_pruning",
                    True) is not True or (
                    archive_claim.get(
                        "expired_certs_on_crl_pruning")
                    is True and archive_claim.get(
                        "whole_crl") is not True):
            return ["external_proof_crl_archive_claim_"
                    "malformed"], "invalid", None, \
                "path_certificates", [], \
                "invalid" if (assertion_pins
                              or assertion_required) \
                else None
        whole_claim = archive_claim.get("whole_crl") is True
        pruning_claim = archive_claim.get(
            "expired_certs_on_crl_pruning") is True
    # Operator whole-CRL requirement forces whole-entry
    # judging: no presenter downgrade to path scope.
    whole = whole_claim or bool(whole_required)
    # Strict no-pruning scope: disappearance of any
    # non-hold entry blocks, including expiry pruning a
    # real CA may legitimately do -- whole scope is only
    # claimable over sequences that retain entries.
    # Gated scope only with presenter claim AND operator
    # opt-in; an operator whole requirement is strict and
    # a presenter claim can never downgrade it.
    expired_gated = pruning_claim and bool(pruning_allowed) \
        and not whole_required
    scope = ("whole_crl_entries_expired_certs_on_crl_gated"
             if expired_gated else
             "whole_crl_entries_strict_no_pruning" if whole
             else "path_certificates")
    # Operator pins/requirement force archival judging:
    # no presenter downgrade to supplied-only checking.
    assertion_inputs = bool(
        assertion_pins or assertion_required)
    archive_judged = archive_claim is not None \
        or bool(pins) or freshness_required or whole \
        or assertion_inputs
    if assertion_required and not assertion_pins:
        return ["external_proof_crl_expired_pruning_"
                "assertion_required_missing"], "invalid", \
            None, scope, [], "invalid"
    if assertion_pins and whole_required:
        # Contradictory operator config, named: strict
        # whole scope is never downgraded to gated.
        return ["external_proof_crl_expired_pruning_"
                "assertion_pin_conflicts_whole_required"], \
            "invalid", None, scope, [], "invalid"
    if assertion_pins and not pruning_allowed:
        # A pin never silently enables weaker scope;
        # opt-in stays a separate deliberate act.
        return ["external_proof_crl_expired_pruning_"
                "assertion_pin_unallowed"], "invalid", \
            None, scope, [], "invalid"
    if freshness_required and not pins:
        return ["external_proof_crl_freshness_required_"
                "missing"], "invalid", None, scope, [], \
            "invalid" if assertion_inputs else None
    if crls_b64 is None:
        assertion_status = "unchecked" \
            if assertion_inputs else None
        if archive_judged:
            return ["external_proof_crl_archive_required_"
                    "missing"], "unchecked", None, scope, \
                [], assertion_status
        if required:
            return ["external_proof_revocation_required_"
                    "missing"], "unchecked", None, scope, \
                [], assertion_status
        return [], "unchecked", None, scope, [], \
            assertion_status
    if assertion_inputs and not expired_gated:
        # Pin present, gated claim dropped: presenter
        # cannot evaporate operator config.
        return ["external_proof_crl_expired_pruning_"
                "assertion_required_missing"], "invalid", \
            None, scope, [], "invalid"
    if not isinstance(crls_b64, list) or not crls_b64 \
            or len(crls_b64) > MAX_CRLS:
        return ["external_proof_crl_malformed"], "invalid", \
            None, scope, [], \
            "invalid" if assertion_inputs else None
    findings = []
    crls = []
    total_bytes = 0
    for item in crls_b64:
        if not isinstance(item, str):
            findings.append("external_proof_crl_malformed")
            continue
        try:
            raw = base64.b64decode(item, validate=True)
        except (binascii.Error, ValueError):
            findings.append("external_proof_crl_malformed")
            continue
        total_bytes += len(raw)
        if not raw or len(raw) > MAX_CRL_BYTES \
                or total_bytes > MAX_CRL_TOTAL_BYTES:
            findings.append("external_proof_crl_malformed")
            continue
        try:
            crl = _parse_crl(raw)
        except _DerError:
            findings.append("external_proof_crl_malformed")
            continue
        if crl.delta:
            findings.append(
                "external_proof_crl_delta_unsupported")
            continue
        crls.append(crl)
    if findings:
        return sorted(set(findings)), "invalid", None, \
            scope, [], \
            "invalid" if assertion_inputs else None
    # Same issuer + CRL number, different bytes: the
    # presenter may not choose between conflicting CRLs.
    seen_numbers = {}
    for crl in crls:
        if crl.number is None:
            continue
        key = (crl.issuer_raw, crl.number)
        fingerprint = hashlib.sha256(crl.tbs_raw).digest()
        if key in seen_numbers \
                and seen_numbers[key] != fingerprint:
            findings.append(
                "external_proof_crl_conflicting")
        seen_numbers[key] = fingerprint
    if findings:
        return sorted(set(findings)), "invalid", None, \
            scope, [], \
            "invalid" if assertion_inputs else None
    from datetime import timedelta
    checked_as_of = None
    validated_ids = set()
    path_akis = set()
    pinned_times = []
    bounds = []
    assertions = []
    for index, cert in enumerate(path[:-1]):
        issuer = path[index + 1]
        usable = []
        validated = []
        matched_issuer = False
        for crl in crls:
            if crl.issuer_raw != cert.issuer_raw:
                continue
            matched_issuer = True
            if not _verify_with_key(
                    issuer.key_kind, issuer.key,
                    issuer.curve_oid, crl.sig_alg,
                    crl.tbs_raw, crl.signature):
                findings.append(
                    "external_proof_crl_signature_invalid")
                continue
            if crl.number is None:
                findings.append(
                    "external_proof_crl_number_missing")
                continue
            if issuer.key_usage is not None:
                usage = issuer.key_usage
                # cRLSign is bit 6 (0x02 in first byte).
                if len(usage) < 2 or not usage[1] & 0x02:
                    findings.append(
                        "external_proof_crl_issuer_key_usage_"
                        "no_crl_sign")
                    continue
            ski = hashlib.sha1(_bit_string(_children(
                _parse_der(issuer.spki_raw), 2)[1])).digest()
            if crl.aki_key_id != ski:
                # Absent AKI cannot bind this CRL to the
                # exact issuer key in the validated path.
                findings.append(
                    "external_proof_crl_aki_mismatch")
                continue
            validated.append(crl)
            validated_ids.add(id(crl))
            path_akis.add(ski.hex())
            if cert.is_ca and not crl.covers_ca:
                continue
            if not cert.is_ca and not crl.covers_user:
                continue
            # Coverage: CRL current at genTime, or issued
            # after genTime but before cert expiry (entry
            # removal happens only after expiry, so absence
            # still speaks for genTime). Future-dated and
            # nextUpdate-less CRLs never cover.
            if crl.next_update is None \
                    or crl.next_update < gen_time \
                    or crl.this_update < cert.not_before \
                    or crl.this_update > cert.not_after \
                    or crl.this_update > now + timedelta(
                        seconds=CLOCK_SKEW_SECONDS):
                continue
            usable.append(crl)
        if not matched_issuer:
            findings.append(
                "external_proof_crl_issuer_unmatched")
        if archive_judged:
            archive_findings, pinned_time, seq_bounds, \
                assertion = _judge_crl_archive(
                    cert, validated, pins, gen_time, now,
                    whole=whole,
                    expired_gated=expired_gated,
                    assertion_bound=assertion_inputs)
            if assertion is not None:
                assertions.append(assertion)
            findings += archive_findings
            if seq_bounds is not None and seq_bounds \
                    not in bounds:
                bounds.append(seq_bounds)
            if pinned_time is not None:
                pinned_times.append(pinned_time)
        if not usable:
            findings.append(
                "external_proof_revocation_coverage_"
                "incomplete")
            continue
        for crl in usable:
            if checked_as_of is None \
                    or crl.this_update < checked_as_of:
                checked_as_of = crl.this_update
            effective = crl.entries.get(cert.serial)
            if effective is None:
                continue
            if effective <= gen_time:
                findings.append(
                    "external_proof_certificate_revoked_at_"
                    "proven_time")
            else:
                reason_code, invalidity = crl.reasons.get(
                    cert.serial, (None, None))
                if reason_code in (1, 2) \
                        and invalidity is None:
                    # keyCompromise/cACompromise with no
                    # invalidityDate: compromise may predate
                    # genTime; revocationDate alone cannot
                    # clear a historically valid token.
                    findings.append(
                        "external_proof_certificate_"
                        "compromise_time_unknown")
    if archive_judged:
        if any(id(crl) not in validated_ids for crl in crls):
            findings.append(
                "external_proof_crl_archive_unmatched_crl")
        if pins and set(pins) - path_akis:
            findings.append(
                "external_proof_crl_archive_pin_unmatched")
    assertion_status = None
    if assertion_pins:
        # Judge each issuer assertion against its pin.
        # Exact interval + hash discharges; a presented
        # sequence extending beyond the pinned interval
        # with a matching pinned subinterval verifies
        # but never discharges (unbound transitions);
        # not covering the pin, or a covered subinterval
        # that differs, blocks by name.
        by_aki = {}
        for assertion in assertions:
            aki = assertion["issuer_key_id"]
            if aki in by_aki and by_aki[aki][
                    "assertion_sha256"] != assertion[
                    "assertion_sha256"]:
                findings.append(
                    "external_proof_crl_expired_pruning_"
                    "assertion_conflicting")
            by_aki[aki] = assertion
        beyond_pin = False
        for aki, assertion in by_aki.items():
            pin = assertion_pins.get(aki)
            if pin is None:
                findings.append(
                    "external_proof_crl_expired_pruning_"
                    "assertion_pin_missing")
                continue
            for bound in bounds:
                if bound.get("issuer_key_id") == aki:
                    bound["pinned_first_crl_number"] = \
                        pin["first_crl_number"]
                    bound["pinned_last_crl_number"] = \
                        pin["last_crl_number"]
            sequence = assertion["sequence"]
            first = sequence[0].number
            last = sequence[-1].number
            if first > pin["first_crl_number"] \
                    or last < pin["last_crl_number"]:
                findings.append(
                    "external_proof_crl_expired_pruning_"
                    "assertion_pin_not_reached")
                continue
            sub = [crl for crl in sequence
                   if pin["first_crl_number"]
                   <= crl.number
                   <= pin["last_crl_number"]]
            if not sub:
                # Gapped sequence straddling the pinned
                # interval covers none of it.
                findings.append(
                    "external_proof_crl_expired_pruning_"
                    "assertion_pin_not_reached")
                continue
            sub_pruned = [
                item for item in assertion["pruned"]
                if pin["first_crl_number"]
                <= item["last_seen_crl_number"]
                and item["disappeared_in_crl_number"]
                <= pin["last_crl_number"]]
            digest, name_hash = \
                _expired_pruning_assertion(sub, sub_pruned)
            idp_hash = hashlib.sha256(
                sub[0].idp_raw).hexdigest() \
                if sub[0].idp_raw is not None else None
            if name_hash != pin["issuer_name_sha256"] \
                    or digest != pin["assertion_sha256"] \
                    or idp_hash != pin["idp_sha256"] \
                    or _iso_z(sub[0].this_update) \
                    != pin["first_this_update"] \
                    or _iso_z(sub[-1].this_update) \
                    != pin["last_this_update"] \
                    or _iso_z(sub[0].expired_certs_on_crl) \
                    != pin["expired_certs_on_crl_first"] \
                    or _iso_z(sub[-1].expired_certs_on_crl) \
                    != pin["expired_certs_on_crl_last"]:
                findings.append(
                    "external_proof_crl_expired_pruning_"
                    "assertion_pin_mismatch")
            elif first < pin["first_crl_number"] \
                    or last > pin["last_crl_number"]:
                beyond_pin = True
        if set(assertion_pins) - set(by_aki):
            findings.append(
                "external_proof_crl_expired_pruning_"
                "assertion_pin_unmatched")
        assertion_status = (
            "invalid" if findings else
            "checked_unpinned_beyond_pin" if beyond_pin
            else "checked_pinned")
    elif assertion_inputs:
        assertion_status = "invalid" if findings \
            else "checked_unpinned_beyond_pin"
    if findings:
        return sorted(set(findings)), "invalid", None, \
            scope, bounds, assertion_status
    if archive_judged:
        if pins:
            # Discharge anchored at the pinned heads:
            # earliest pinned thisUpdate, never a tail.
            return [], "checked_archival_pinned", \
                min(pinned_times) if pinned_times \
                else checked_as_of, scope, bounds, \
                assertion_status
        return [], "checked_archival_sequence_" \
            "unpinned", checked_as_of, scope, bounds, \
            assertion_status
    return [], "checked_supplied_crls", checked_as_of, \
        scope, [], assertion_status

def _verify_rfc3161(anchor_hash, token_der, trust, now,
                    crls_b64=None, archive_claim=None):
    findings = []
    detail = {"policy_oid": None, "gen_time": None,
              "accuracy_seconds": None, "serial": None,
              "revocation_status": "unchecked",
              "revocation_checked_as_of": None,
              "revocation_archive_scope":
                  "path_certificates",
              "revocation_archive_bounds": [],
              "revocation_expired_pruning_assertion_"
              "status": None}
    pin = trust.get("rfc3161_trust_anchor_fingerprint") \
        if isinstance(trust, dict) else None
    if not isinstance(pin, str) or not _HEX64.match(pin):
        return ["external_proof_trust_anchor_unpinned"], detail
    allowed_policies = trust.get("rfc3161_policy_oids")
    try:
        root = _parse_der(token_der)
        _expect(root, 16, constructed=True)
        content_type_node, explicit = _children(root, 2)
        if _oid(content_type_node) != _OID_SIGNED_DATA:
            raise _DerError("not_signed_data")
        _expect(explicit, 0, cls=2, constructed=True)
        signed_data = _children(explicit, 1)[0]
        _expect(signed_data, 16, constructed=True)
        fields = _children(signed_data)
        if len(fields) < 4:
            raise _DerError("bad_signed_data")
        _int(fields[0])  # version
        digest_algs = _children(_expect(
            fields[1], 17, constructed=True))
        declared_digests = {_alg_oid(item)
                            for item in digest_algs}
        if declared_digests & {_OID_SHA1, _OID_MD5}:
            raise _DerError("weak_digest_declared")
        encap = _children(_expect(
            fields[2], 16, constructed=True))
        if len(encap) != 2 or _oid(encap[0]) != _OID_TST_INFO:
            raise _DerError("econtent_not_tst_info")
        _expect(encap[1], 0, cls=2, constructed=True)
        econtent = _octets(_children(encap[1], 1)[0])
        rest = fields[3:]
        certs = []
        signer_infos = None
        for item in rest:
            if item.cls == 2 and item.tag == 0:
                if certs:
                    raise _DerError("duplicate_certificates")
                raw_certs = [child.raw
                             for child in _children(item)]
                if len(raw_certs) > MAX_CERTS:
                    raise _DerError("too_many_certificates")
                certs = [_parse_cert(raw) for raw in raw_certs]
            elif item.cls == 2 and item.tag == 1:
                raise _DerError("crls_unsupported")
            elif item.cls == 0 and item.tag == 17:
                if signer_infos is not None:
                    raise _DerError("duplicate_signer_infos")
                signer_infos = _children(item)
            else:
                raise _DerError("bad_signed_data_field")
        if not certs:
            raise _DerError("no_certificates")
        if signer_infos is None or len(signer_infos) != 1:
            raise _DerError("signer_count_not_one")
        # --- TSTInfo ---
        tst = _parse_der(econtent)
        _expect(tst, 16, constructed=True)
        tst_fields = _children(tst)
        if len(tst_fields) < 5:
            raise _DerError("bad_tst_info")
        if _int(tst_fields[0]) != 1:
            raise _DerError("tst_version_not_one")
        detail["policy_oid"] = _oid(tst_fields[1])
        if allowed_policies is not None and (
                not isinstance(allowed_policies, (list, tuple))
                or detail["policy_oid"]
                not in allowed_policies):
            findings.append(
                "external_proof_policy_not_allowlisted")
        imprint = _children(_expect(
            tst_fields[2], 16, constructed=True), 2)
        if _alg_oid(imprint[0]) != _OID_SHA256:
            raise _DerError("imprint_not_sha256")
        hashed = _octets(imprint[1])
        expected = bytes.fromhex(anchor_imprint(anchor_hash))
        if hashed != expected:
            findings.append(
                "external_proof_imprint_mismatch")
        serial = _int(tst_fields[3])
        if serial < 0:
            raise _DerError("negative_tst_serial")
        detail["serial"] = str(serial)
        gen_time = _parse_time_node(tst_fields[4])
        detail["gen_time"] = gen_time
        accuracy = 0
        for extra in tst_fields[5:]:
            if extra.cls == 0 and extra.tag == 16:
                acc_fields = _children(extra)
                if not acc_fields or len(acc_fields) > 3:
                    raise _DerError("bad_accuracy")
                accuracy = _int(acc_fields[0])
                if accuracy < 0 or \
                        accuracy > MAX_ACCURACY_SECONDS:
                    raise _DerError("accuracy_out_of_bound")
                for sub in acc_fields[1:]:
                    _expect(sub, sub.tag, cls=2,
                            constructed=False)
                    if sub.tag not in (0, 1):
                        raise _DerError("bad_accuracy_field")
                    sub_value = _int(_Node(
                        2, False, sub.content, sub.raw, 0))
                    if not 1 <= sub_value <= 999:
                        raise _DerError("bad_accuracy_field")
            elif extra.cls == 0 and extra.tag == 1:
                if extra.content not in (b"\x00", b"\xff"):
                    raise _DerError("bad_boolean")
            elif extra.cls == 0 and extra.tag == 2:
                _int(extra)  # nonce: binds request, not judged
            elif extra.cls == 2 and extra.tag == 0:
                pass  # tsa GeneralName: informational only
            elif extra.cls == 2 and extra.tag == 1:
                raise _DerError("tst_extensions_unsupported")
            else:
                raise _DerError("bad_tst_field")
        detail["accuracy_seconds"] = accuracy
        if (gen_time - now).total_seconds() \
                > CLOCK_SKEW_SECONDS:
            findings.append("external_proof_in_future")
        # --- SignerInfo ---
        signer = _children(_expect(
            signer_infos[0], 16, constructed=True))
        if len(signer) < 5:
            raise _DerError("bad_signer_info")
        version = _int(signer[0])
        sid = signer[1]
        digest_alg = _alg_oid(signer[2])
        if digest_alg in (_OID_SHA1, _OID_MD5):
            raise _DerError("weak_signer_digest")
        digest_name = _DIGEST_OIDS.get(digest_alg)
        if digest_name is None:
            raise _DerError("signer_digest_unsupported")
        if digest_alg not in declared_digests:
            raise _DerError("signer_digest_undeclared")
        position = 3
        if position >= len(signer) or signer[position].cls != 2 \
                or signer[position].tag != 0:
            raise _DerError("signed_attrs_required")
        attrs_node = signer[position]
        position += 1
        attrs = _children(attrs_node)
        attr_raws = [attr.raw for attr in attrs]
        if attr_raws != sorted(attr_raws) or \
                len(set(attr_raws)) != len(attr_raws):
            raise _DerError("signed_attrs_not_der_set")
        attr_map = {}
        for attr in attrs:
            attr_fields = _children(_expect(
                attr, 16, constructed=True), 2)
            attr_oid = _oid(attr_fields[0])
            if attr_oid in attr_map:
                raise _DerError("duplicate_signed_attr")
            values = _children(_expect(
                attr_fields[1], 17, constructed=True))
            if len(values) != 1:
                raise _DerError("signed_attr_multi_valued")
            attr_map[attr_oid] = values[0]
        if _OID_ESS_CERT_ID_V1 in attr_map:
            raise _DerError("ess_cert_id_v1_weak")
        content_type_attr = attr_map.get(_OID_CONTENT_TYPE)
        if content_type_attr is None or \
                _oid(content_type_attr) != _OID_TST_INFO:
            raise _DerError("signed_attr_content_type_mismatch")
        digest_attr = attr_map.get(_OID_MESSAGE_DIGEST)
        if digest_attr is None or _octets(digest_attr) != \
                hashlib.new(digest_name, econtent).digest():
            raise _DerError("signed_attr_message_digest_mismatch")
        signing_time_attr = attr_map.get(_OID_SIGNING_TIME)
        if signing_time_attr is not None:
            signing_time = _parse_time_node(signing_time_attr)
            if abs((signing_time - gen_time).total_seconds()) \
                    > CLOCK_SKEW_SECONDS + accuracy:
                findings.append(
                    "external_proof_signing_time_disagrees_"
                    "gen_time")
        if position + 1 >= len(signer):
            raise _DerError("bad_signer_info_tail")
        sig_alg = _alg_oid(signer[position])
        if sig_alg == _OID_RSA_PSS:
            raise _DerError("rsa_pss_unsupported")
        signature = _octets(signer[position + 1])
        if position + 2 != len(signer):
            raise _DerError("unsigned_attrs_unsupported")
        # Signer identification: issuer+serial or SKI.
        leaf = None
        if version == 1:
            sid_fields = _children(_expect(
                sid, 16, constructed=True), 2)
            issuer_raw = sid_fields[0].raw
            sid_serial = _int(sid_fields[1])
            matches = [c for c in certs
                       if c.issuer_raw == issuer_raw
                       and c.serial == sid_serial]
        elif version == 3:
            _expect(sid, 0, cls=2, constructed=False)
            ski = sid.content
            matches = []
            for cert in certs:
                digest = hashlib.sha1(
                    _bit_string(_children(_parse_der(
                        cert.spki_raw), 2)[1])).digest()
                if digest == ski:
                    matches.append(cert)
        else:
            raise _DerError("signer_version_unsupported")
        if len(matches) != 1:
            raise _DerError("signer_certificate_not_unique")
        leaf = matches[0]
        ess = attr_map.get(_OID_ESS_CERT_ID_V2)
        if ess is None:
            raise _DerError("ess_cert_id_v2_required")
        # SigningCertificateV2 ::= SEQUENCE { certs
        # SEQUENCE OF ESSCertIDv2, policies OPTIONAL };
        # ESSCertIDv2 ::= SEQUENCE { hashAlgorithm
        # DEFAULT sha256, certHash, issuerSerial OPTIONAL }
        ess_certs = _children(_expect(
            ess, 16, constructed=True))
        if not ess_certs or len(ess_certs) > 2:
            raise _DerError("bad_ess_cert_id_v2")
        ess_list = _children(_expect(
            ess_certs[0], 16, constructed=True))
        if len(ess_list) != 1:
            raise _DerError("ess_cert_id_v2_not_single")
        ess_fields = _children(_expect(
            ess_list[0], 16, constructed=True))
        if len(ess_fields) == 1:
            ess_hash = _octets(ess_fields[0])
        elif len(ess_fields) in (2, 3):
            if _alg_oid(ess_fields[0]) != _OID_SHA256:
                raise _DerError("ess_cert_id_v2_not_sha256")
            ess_hash = _octets(ess_fields[1])
            if len(ess_fields) == 3:
                issuer_serial = _children(_expect(
                    ess_fields[2], 16, constructed=True), 2)
                if _int(issuer_serial[1]) != leaf.serial:
                    raise _DerError(
                        "ess_cert_id_v2_issuer_mismatch")
        else:
            raise _DerError("bad_ess_cert_id_v2")
        if ess_hash != hashlib.sha256(leaf.raw).digest():
            raise _DerError("ess_cert_id_v2_mismatch")
        if leaf.eku != [_OID_TIME_STAMPING] \
                or not leaf.eku_critical:
            findings.append(
                "external_proof_leaf_eku_not_sole_critical_"
                "time_stamping")
        if leaf.is_ca:
            findings.append("external_proof_leaf_is_ca")
        if leaf.key_usage is not None:
            usage = leaf.key_usage
            if len(usage) < 2 or not usage[1] & 0x80:
                findings.append(
                    "external_proof_leaf_key_usage_no_"
                    "digital_signature")
        # Signature over DER SET OF signedAttrs (0x31),
        # built from the original content bytes.
        signed_bytes = b"\x31" + attrs_node.raw[
            len(attrs_node.raw) - len(attrs_node.content)
            - _length_prefix_len(attrs_node):]
        if sig_alg == _OID_RSA:
            sig_alg = {_OID_SHA256: _OID_SHA256_RSA,
                       _OID_SHA384: _OID_SHA384_RSA,
                       _OID_SHA512: _OID_SHA512_RSA}[digest_alg]
        if _SIG_ALG_DIGEST.get(sig_alg) != digest_name:
            raise _DerError("signature_digest_mismatch")
        if not _verify_with_key(
                leaf.key_kind, leaf.key, leaf.curve_oid,
                sig_alg, signed_bytes, signature):
            findings.append(
                "external_proof_token_signature_invalid")
        _root, chain_findings, chain_path = _chain_to_pin(
            leaf, certs, pin, gen_time)
        findings += chain_findings
        if not chain_findings:
            rev_findings, rev_status, rev_as_of, \
                rev_scope, rev_bounds, rev_assertion = \
                _check_revocation(
                    chain_path, crls_b64, trust, gen_time, now,
                    archive_claim=archive_claim)
            findings += rev_findings
            detail["revocation_status"] = rev_status
            detail["revocation_archive_scope"] = rev_scope
            detail["revocation_archive_bounds"] = rev_bounds
            detail["revocation_expired_pruning_"
                   "assertion_status"] = rev_assertion
            detail["revocation_checked_as_of"] = (
                rev_as_of.strftime("%Y-%m-%dT%H:%M:%SZ")
                if rev_as_of is not None else None)
    except _DerError:
        findings.append("external_proof_token_invalid")
    except (ValueError, OverflowError, RecursionError,
            MemoryError):
        findings.append("external_proof_token_invalid")
    return sorted(set(findings)), detail


def _length_prefix_len(node) -> int:
    content_len = len(node.content)
    raw_len = len(node.raw)
    # tag bytes = raw - length bytes - content; length
    # bytes are 1 (short) or 1+count (long).
    if content_len < 128:
        return 1
    count = (content_len.bit_length() + 7) // 8
    return 1 + count


def _inclusion_root(leaf_hash, leaf_index, tree_size, path):
    """RFC 6962 audit path; None on shape violation."""
    if tree_size < 1 or not 0 <= leaf_index < tree_size:
        return None
    fn = leaf_index
    sn = tree_size - 1
    root = leaf_hash
    for node_hash in path:
        if sn == 0:
            return None
        if fn % 2 == 1 or fn == sn:
            root = hashlib.sha256(
                b"\x01" + node_hash + root).digest()
            while fn % 2 == 0 and fn != 0:
                fn //= 2
                sn //= 2
        else:
            root = hashlib.sha256(
                b"\x01" + root + node_hash).digest()
        fn //= 2
        sn //= 2
    if sn != 0:
        return None
    return root


def _expected_path_len(leaf_index, tree_size):
    length = 0
    fn, sn = leaf_index, tree_size - 1
    while sn > 0:
        length += 1
        fn //= 2
        sn //= 2
    return length



def _consistency_roots(first, second, first_hash, path):
    """RFC 6962 section 2.1.2 verification.

    Returns (computed_first, computed_second) or None.
    ``path`` is the consistency_path node list; when
    ``first`` is an exact power of two the first root
    itself is prepended per the RFC."""
    if first == 0 or first > second:
        return None
    nodes = list(path)
    if first & (first - 1) == 0:
        nodes = [first_hash] + nodes
    if not nodes:
        return None
    fn = first - 1
    sn = second - 1
    while fn & 1:
        fn >>= 1
        sn >>= 1
    fr = sr = nodes[0]
    for node in nodes[1:]:
        if sn == 0:
            return None
        if fn & 1 or fn == sn:
            fr = hashlib.sha256(b"\x01" + node + fr).digest()
            sr = hashlib.sha256(b"\x01" + node + sr).digest()
            while not fn & 1 and fn != 0:
                fn >>= 1
                sn >>= 1
        else:
            sr = hashlib.sha256(b"\x01" + sr + node).digest()
        fn >>= 1
        sn >>= 1
    if sn != 0:
        return None
    return fr, sr


_CONSISTENCY_KEYS = {
    "prior_tree_size", "prior_root_hash",
    "prior_sth_timestamp_ms", "prior_sth_signature_b64",
    "consistency_path"}
_EMPTY_ROOT = hashlib.sha256(b"").hexdigest()


def _check_consistency(proof, trust, tree_size, root_hex,
                       sth_timestamp_ms, verify_sth,
                       now_ms=None):
    """Judge supplied consistency vs a prior signed head.

    ``verify_sth(ts_ms, size, root_hex, sig_b64)`` returns
    a finding name or None. Returns (findings, status):
    unchecked / checked_unpinned / checked_pinned /
    invalid. Absent evidence blocks only when the
    operator required it or pinned a prior head."""
    required = trust.get("transparency_consistency_required") \
        if isinstance(trust, dict) else None
    if required is not None and not isinstance(required, bool):
        return ["external_proof_consistency_requirement_"
                "malformed"], "invalid"
    pin = trust.get("transparency_prior_sth") \
        if isinstance(trust, dict) else None
    if pin is not None and (
            not isinstance(pin, dict)
            or set(pin) != {"tree_size", "root_hash"}
            or isinstance(pin.get("tree_size"), bool)
            or not isinstance(pin.get("tree_size"), int)
            or pin["tree_size"] < 0
            or not isinstance(pin.get("root_hash"), str)
            or not _HEX64.match(pin["root_hash"])):
        return ["external_proof_consistency_pin_malformed"], \
            "invalid"
    consistency = proof.get("consistency")
    if consistency is None:
        if required or pin is not None:
            return ["external_proof_consistency_required_"
                    "missing"], "unchecked"
        return [], "unchecked"
    if not isinstance(consistency, dict) \
            or set(consistency) != _CONSISTENCY_KEYS:
        return ["external_proof_consistency_malformed"], \
            "invalid"
    prior_size = consistency["prior_tree_size"]
    prior_root = consistency["prior_root_hash"]
    prior_ts = consistency["prior_sth_timestamp_ms"]
    path_hex = consistency["consistency_path"]
    if isinstance(prior_size, bool) \
            or not isinstance(prior_size, int) \
            or prior_size < 0 or prior_size > (1 << 63) \
            or not isinstance(prior_root, str) \
            or not _HEX64.match(prior_root) \
            or isinstance(prior_ts, bool) \
            or not isinstance(prior_ts, int) or prior_ts < 0 \
            or not isinstance(path_hex, list) \
            or len(path_hex) > MAX_CONSISTENCY_PATH \
            or any(not isinstance(item, str)
                   or not _HEX64.match(item)
                   for item in path_hex):
        return ["external_proof_consistency_malformed"], \
            "invalid"
    findings = []
    if pin is not None and (
            pin["tree_size"] != prior_size
            or pin["root_hash"] != prior_root):
        findings.append(
            "external_proof_consistency_prior_pin_mismatch")
    if prior_size > tree_size:
        findings.append(
            "external_proof_consistency_prior_larger")
    if prior_ts > sth_timestamp_ms + CLOCK_SKEW_SECONDS * 1000:
        findings.append(
            "external_proof_consistency_time_regression")
    if now_ms is not None \
            and prior_ts > now_ms + CLOCK_SKEW_SECONDS * 1000:
        findings.append("external_proof_in_future")
    sig_finding = verify_sth(
        prior_ts, prior_size, prior_root,
        consistency["prior_sth_signature_b64"])
    if sig_finding:
        findings.append(sig_finding)
    path = [bytes.fromhex(item) for item in path_hex]
    if prior_size == 0:
        if prior_root != _EMPTY_ROOT or path:
            findings.append(
                "external_proof_consistency_root_mismatch")
    elif prior_size == tree_size:
        if prior_root != root_hex or path:
            findings.append(
                "external_proof_consistency_root_mismatch")
    elif prior_size < tree_size:
        computed = _consistency_roots(
            prior_size, tree_size,
            bytes.fromhex(prior_root), path)
        if computed is None \
                or computed[0].hex() != prior_root \
                or computed[1].hex() != root_hex:
            findings.append(
                "external_proof_consistency_root_mismatch")
    if findings:
        return sorted(set(findings)), "invalid"
    # Consistency with the empty tree proves nothing and
    # never discharges the owed, pinned or not.
    return [], ("checked_pinned"
                if pin is not None and prior_size > 0
                else "checked_unpinned")


_GOSSIP_KEYS = {"tree_size", "root_hash",
                "sth_timestamp_ms", "sth_signature_b64"}
_GOSSIP_OPTIONAL = {"consistency_path"}


def _check_gossip(proof, trust, tree_size, root_hex,
                  sth_timestamp_ms, verify_sth, now_ms=None):
    """Judge log-signed gossip heads vs presented head.

    Gossip STHs carry only the log signature -- no
    witness identity/countersignature is claimed or
    read. Presenter gossip can detect equivocation
    (same size, different root blocks) but never
    discharge split-view: only an operator pin equal
    to the presented head itself does. Returns
    (findings, status, distinct_count)."""
    required = trust.get("transparency_gossip_required") \
        if isinstance(trust, dict) else None
    if required is not None and not isinstance(required, bool):
        return ["external_proof_gossip_requirement_"
                "malformed"], "invalid", 0
    pin = trust.get("transparency_gossip_pin") \
        if isinstance(trust, dict) else None
    if pin is not None and (
            not isinstance(pin, dict)
            or set(pin) != {"tree_size", "root_hash"}
            or isinstance(pin.get("tree_size"), bool)
            or not isinstance(pin.get("tree_size"), int)
            or pin["tree_size"] < 0
            or not isinstance(pin.get("root_hash"), str)
            or not _HEX64.match(pin["root_hash"])):
        return ["external_proof_gossip_pin_malformed"], \
            "invalid", 0
    gossip = proof.get("gossip_sths")
    if gossip is None:
        if required or pin is not None:
            return ["external_proof_gossip_required_"
                    "missing"], "unchecked", 0
        return [], "unchecked", 0
    if not isinstance(gossip, list) or not gossip \
            or len(gossip) > MAX_GOSSIP_STHS:
        return ["external_proof_gossip_malformed"], \
            "invalid", 0
    findings = []
    heads = []
    seen = set()
    for item in gossip:
        if not isinstance(item, dict) \
                or not _GOSSIP_KEYS <= set(item) \
                or not set(item) <= _GOSSIP_KEYS \
                | _GOSSIP_OPTIONAL:
            findings.append("external_proof_gossip_malformed")
            continue
        size = item["tree_size"]
        root = item["root_hash"]
        ts = item["sth_timestamp_ms"]
        path_hex = item.get("consistency_path", [])
        if isinstance(size, bool) or not isinstance(size, int) \
                or size < 0 or size > (1 << 63) \
                or not isinstance(root, str) \
                or not _HEX64.match(root) \
                or isinstance(ts, bool) \
                or not isinstance(ts, int) or ts < 0 \
                or not isinstance(path_hex, list) \
                or len(path_hex) > MAX_CONSISTENCY_PATH \
                or any(not isinstance(node, str)
                       or not _HEX64.match(node)
                       for node in path_hex):
            findings.append("external_proof_gossip_malformed")
            continue
        key = (size, root, ts)
        if key in seen:
            continue
        seen.add(key)
        heads.append((size, root, ts, path_hex,
                      item["sth_signature_b64"]))
    if findings:
        return sorted(set(findings)), "invalid", len(heads)
    # Split view: same size, different root, among
    # gossip heads and the presented head. No voting.
    by_size = {tree_size: root_hex}
    for size, root, _ts, _path, _sig in heads:
        if size in by_size and by_size[size] != root:
            findings.append(
                "external_proof_log_split_view_detected")
        by_size.setdefault(size, root)
    skew_ms = CLOCK_SKEW_SECONDS * 1000
    ordered = sorted(
        heads + [(tree_size, root_hex, sth_timestamp_ms,
                  [], None)],
        key=lambda head: (head[0], head[2]))
    for (size_a, _r, ts_a, _p, _s), \
            (size_b, _r2, ts_b, _p2, _s2) in zip(
                ordered, ordered[1:]):
        if size_a < size_b and ts_a > ts_b + skew_ms:
            findings.append(
                "external_proof_gossip_time_regression")
    for size, root, ts, path_hex, sig in heads:
        if now_ms is not None and ts > now_ms + skew_ms:
            findings.append("external_proof_in_future")
        sig_finding = verify_sth(ts, size, root, sig)
        if sig_finding:
            findings.append(sig_finding)
        path = [bytes.fromhex(node) for node in path_hex]
        if size == 0:
            if root != _EMPTY_ROOT or path:
                findings.append(
                    "external_proof_gossip_root_mismatch")
        elif size == tree_size:
            if path:
                findings.append(
                    "external_proof_gossip_root_mismatch")
            # root equality judged as split-view above
        elif size < tree_size:
            if not path:
                findings.append(
                    "external_proof_gossip_consistency_"
                    "missing")
            else:
                computed = _consistency_roots(
                    size, tree_size, bytes.fromhex(root),
                    path)
                if computed is None \
                        or computed[0].hex() != root \
                        or computed[1].hex() != root_hex:
                    findings.append(
                        "external_proof_gossip_root_"
                        "mismatch")
        else:  # size > tree_size: presented -> gossip
            if not path:
                findings.append(
                    "external_proof_gossip_consistency_"
                    "missing")
            else:
                computed = _consistency_roots(
                    tree_size, size,
                    bytes.fromhex(root_hex), path)
                if computed is None \
                        or computed[0].hex() != root_hex \
                        or computed[1].hex() != root:
                    findings.append(
                        "external_proof_gossip_root_"
                        "mismatch")
    pinned = False
    if pin is not None:
        if pin["tree_size"] != tree_size \
                or pin["root_hash"] != root_hex \
                or tree_size == 0:
            findings.append(
                "external_proof_gossip_pin_mismatch")
        elif not any(size == tree_size and root == root_hex
                     for size, root, _t, _p, _s in heads):
            findings.append(
                "external_proof_gossip_pin_not_presented")
        else:
            pinned = True
    if findings:
        return sorted(set(findings)), "invalid", len(heads)
    return [], ("checked_pinned" if pinned
                else "checked_unpinned"), len(heads)


_WITNESS_KEYS = {"witness_id", "tree_size", "root_hash",
                 "sth_timestamp_ms", "signature_b64"}
_WITNESS_OPTIONAL = {"prior_tree_size", "prior_root_hash",
                     "prior_sth_timestamp_ms",
                     "consistency_path"}
_WITNESS_ID = __import__("re").compile(
    r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_WITNESS_DOMAIN = b"goldenswing-witness-cosignature/1\x00"
_WITNESS_DOMAIN_V2 = b"goldenswing-witness-cosignature/2\x00"


def witness_cosignature_payload(log_id, ts_ms, size, root,
                               witness_id):
    """Domain-separated payload a witness countersigns.

    Binds the log_id (no transplant across logs), the
    witness_id (no transplant across pin renames), and
    the exact presented head (timestamp, size, root).
    Distinct domain from the RFC 6962 STH struct, so log
    and witness signatures cannot transplant."""
    wid = witness_id.encode()
    return _WITNESS_DOMAIN + bytes.fromhex(log_id) \
        + len(wid).to_bytes(2, "big") + wid \
        + ts_ms.to_bytes(8, "big") \
        + size.to_bytes(8, "big") + bytes.fromhex(root)


def witness_cosignature_payload_v2(
        log_id, ts_ms, size, root, witness_id,
        prior_ts_ms, prior_size, prior_root,
        consistency_path=()):
    """V2 payload binding prior head and path.

    Without binding them into the signature a presenter
    could graft any prior+path onto a cosignature the
    witness never attested.
    """
    wid = witness_id.encode()
    payload = _WITNESS_DOMAIN_V2 + bytes.fromhex(log_id) \
        + len(wid).to_bytes(2, "big") + wid \
        + ts_ms.to_bytes(8, "big") \
        + size.to_bytes(8, "big") + bytes.fromhex(root) \
        + prior_ts_ms.to_bytes(8, "big") \
        + prior_size.to_bytes(8, "big") \
        + bytes.fromhex(prior_root) \
        + len(consistency_path).to_bytes(2, "big")
    for node in consistency_path:
        payload += bytes.fromhex(node)
    return payload


def _check_witness(proof, trust, tree_size, root_hex,
                   sth_timestamp_ms, log_id):
    """Judge witness countersignatures of the presented head.

    Returns (findings, status, verified_count, quorum,
    consistency_count, consistency_pinned): unchecked /
    presented_unpinned / checked_below_quorum /
    checked_quorum / checked_quorum_consistency /
    invalid. Split-view discharges
    only at a quorum of distinct operator-pinned witness
    keys -- never presenter labels, never the log key,
    never one witness under two ids."""
    required = trust.get("transparency_witness_required") \
        if isinstance(trust, dict) else None
    if required is not None and not isinstance(required, bool):
        return ["external_proof_witness_requirement_"
                "malformed"], "invalid", 0, None, 0, False
    consistency_required = trust.get(
        "transparency_witness_consistency_required") \
        if isinstance(trust, dict) else None
    if consistency_required is not None and not isinstance(
            consistency_required, bool):
        return ["external_proof_witness_consistency_"
                "requirement_malformed"], "invalid", 0, \
            None, 0, False
    raw_pins = trust.get("transparency_witness_pins") \
        if isinstance(trust, dict) else None
    quorum = trust.get("transparency_witness_quorum") \
        if isinstance(trust, dict) else None
    pins = {}
    if raw_pins is not None:
        if not isinstance(raw_pins, list) or not raw_pins \
                or len(raw_pins) > MAX_WITNESSES:
            return ["external_proof_witness_pin_malformed"], \
                "invalid", 0, None, 0, False
        seen_keys = set()
        for pin in raw_pins:
            if not isinstance(pin, dict) or set(pin) != {
                    "witness_id", "spki_b64", "spki_sha256"} \
                    or not isinstance(pin["witness_id"], str) \
                    or not _WITNESS_ID.match(pin["witness_id"]) \
                    or pin["witness_id"] in pins \
                    or not isinstance(pin["spki_b64"], str) \
                    or not isinstance(pin["spki_sha256"], str) \
                    or not _HEX64.match(pin["spki_sha256"]):
                return ["external_proof_witness_pin_"
                        "malformed"], "invalid", 0, None, 0, False
            if pin["spki_sha256"] == log_id:
                # The log countersigning itself is theatre.
                return ["external_proof_witness_pin_log_key"], \
                    "invalid", 0, None, 0, False
            if pin["spki_sha256"] in seen_keys:
                return ["external_proof_witness_pin_"
                        "malformed"], "invalid", 0, None, 0, False
            seen_keys.add(pin["spki_sha256"])
            try:
                spki_der = base64.b64decode(
                    pin["spki_b64"], validate=True)
            except (binascii.Error, ValueError):
                return ["external_proof_witness_pin_"
                        "malformed"], "invalid", 0, None, 0, False
            if not spki_der or len(spki_der) > 4096 or \
                    hashlib.sha256(spki_der).hexdigest() \
                    != pin["spki_sha256"]:
                return ["external_proof_witness_pin_"
                        "mismatch"], "invalid", 0, None, 0, False
            try:
                kind, key, curve_oid = _parse_spki(
                    _parse_der(spki_der))
            except _DerError:
                return ["external_proof_witness_pin_"
                        "malformed"], "invalid", 0, None, 0, False
            if kind == "rsa" and key[0].bit_length() \
                    > MAX_RSA_BITS:
                return ["external_proof_witness_pin_"
                        "malformed"], "invalid", 0, None, 0, False
            pins[pin["witness_id"]] = (kind, key, curve_oid)
    if quorum is not None and (
            isinstance(quorum, bool)
            or not isinstance(quorum, int)
            or quorum < 1 or quorum > MAX_WITNESSES):
        return ["external_proof_witness_quorum_malformed"], \
            "invalid", 0, None, 0, False
    if pins and quorum is None:
        return ["external_proof_witness_quorum_missing"], \
            "invalid", 0, None, 0, False
    if quorum is not None and not pins:
        return ["external_proof_witness_quorum_malformed"], \
            "invalid", 0, None, 0, False
    if pins and quorum > len(pins):
        return ["external_proof_witness_quorum_malformed"], \
            "invalid", 0, None, 0, False
    if pins and quorum * 2 <= len(pins):
        # Disjoint quorums could cosign conflicting split
        # heads and both discharge: quorum must intersect.
        return ["external_proof_witness_quorum_malformed"], \
            "invalid", 0, None, 0, False
    cosigs = proof.get("witness_cosignatures")
    if cosigs is None:
        if consistency_required:
            return ["external_proof_witness_consistency_"
                    "required_missing"], "unchecked", 0, \
                quorum, 0, False
        if required or pins:
            return ["external_proof_witness_required_"
                    "missing"], "unchecked", 0, quorum, 0, False
        return [], "unchecked", 0, None, 0, False
    if not isinstance(cosigs, list) or not cosigs \
            or len(cosigs) > MAX_WITNESSES:
        return ["external_proof_witness_malformed"], \
            "invalid", 0, quorum, 0, False
    findings = []
    entries = {}
    seen_prior_roots = {}
    for item in cosigs:
        if not isinstance(item, dict) \
                or not _WITNESS_KEYS <= set(item) \
                or not set(item) <= _WITNESS_KEYS \
                | _WITNESS_OPTIONAL \
                or bool(set(item) & _WITNESS_OPTIONAL) \
                != (_WITNESS_OPTIONAL <= set(item)):
            findings.append(
                "external_proof_witness_malformed")
            continue
        wid = item["witness_id"]
        size = item["tree_size"]
        root = item["root_hash"]
        ts = item["sth_timestamp_ms"]
        prior = None
        if _WITNESS_OPTIONAL <= set(item):
            prior = (item["prior_sth_timestamp_ms"],
                     item["prior_tree_size"],
                     item["prior_root_hash"],
                     tuple(item["consistency_path"])
                     if isinstance(
                         item["consistency_path"], list)
                     else None)
        if not isinstance(wid, str) \
                or not _WITNESS_ID.match(wid) \
                or isinstance(size, bool) \
                or not isinstance(size, int) or size < 0 \
                or size > (1 << 63) \
                or not isinstance(root, str) \
                or not _HEX64.match(root) \
                or isinstance(ts, bool) \
                or not isinstance(ts, int) or ts < 0 \
                or not isinstance(item["signature_b64"], str):
            findings.append(
                "external_proof_witness_malformed")
            continue
        if prior is not None:
            prior_ts, prior_size, prior_root, path = prior
            if isinstance(prior_size, bool) \
                    or not isinstance(prior_size, int) \
                    or prior_size < 0 \
                    or prior_size > (1 << 63) \
                    or not isinstance(prior_root, str) \
                    or not _HEX64.match(prior_root) \
                    or isinstance(prior_ts, bool) \
                    or not isinstance(prior_ts, int) \
                    or prior_ts <= 0 \
                    or path is None \
                    or len(path) > MAX_CONSISTENCY_PATH \
                    or any(not isinstance(node, str)
                           or not _HEX64.match(node)
                           for node in path):
                findings.append(
                    "external_proof_witness_consistency_"
                    "malformed")
                continue
            if prior_size > tree_size:
                findings.append(
                    "external_proof_witness_consistency_"
                    "prior_larger")
                continue
            if prior_size == 0 or prior_size == tree_size \
                    or prior_ts > sth_timestamp_ms \
                    + CLOCK_SKEW_SECONDS * 1000:
                # Empty/equal prior proves nothing; a
                # future prior is not a prior.
                findings.append(
                    "external_proof_witness_consistency_"
                    "malformed")
                continue
            if prior_size in seen_prior_roots and \
                    seen_prior_roots[prior_size] \
                    != prior_root:
                findings.append(
                    "external_proof_log_split_view_"
                    "detected")
            seen_prior_roots.setdefault(
                prior_size, prior_root)
            computed = _consistency_roots(
                prior_size, tree_size,
                bytes.fromhex(prior_root),
                [bytes.fromhex(node) for node in path])
            if computed is None \
                    or computed[0].hex() != prior_root \
                    or computed[1].hex() != root_hex:
                findings.append(
                    "external_proof_witness_consistency_"
                    "root_mismatch")
                continue
        fingerprint = (size, root, ts,
                       item["signature_b64"], prior)
        if wid in entries:
            if entries[wid] != fingerprint:
                findings.append(
                    "external_proof_witness_duplicate_"
                    "conflict")
            continue
        entries[wid] = fingerprint
    if findings:
        return sorted(set(findings)), "invalid", 0, quorum, 0, False
    # A cosigned fork is equivocation evidence, whoever
    # signed it; a cosignature of any other head simply
    # does not discharge the presented head.
    for size, root, ts, _sig, _prior in entries.values():
        if size == tree_size and root != root_hex:
            findings.append(
                "external_proof_log_split_view_detected")
        elif (size, root, ts) != (tree_size, root_hex,
                                  sth_timestamp_ms):
            findings.append(
                "external_proof_witness_head_mismatch")
    prior_by_size = {}
    for _s, _r, _t, _sig, prior in entries.values():
        if prior is None:
            continue
        if prior[1] in prior_by_size \
                and prior_by_size[prior[1]] != prior[2]:
            findings.append(
                "external_proof_log_split_view_detected")
        prior_by_size.setdefault(prior[1], prior[2])
    if not pins:
        if consistency_required:
            findings.append(
                "external_proof_witness_consistency_"
                "required_missing")
        if required:
            findings.append(
                "external_proof_witness_required_missing")
        if findings:
            return sorted(set(findings)), "invalid", 0, None, 0, False
        # Labels without pinned keys prove nothing.
        return [], "presented_unpinned", 0, None, 0, False
    verified = 0
    consistency_count = 0
    carrier_priors = []
    for wid, (size, root, ts, sig_b64, prior) in entries.items():
        if wid not in pins:
            findings.append(
                "external_proof_witness_unknown")
            continue
        if (size, root, ts) != (tree_size, root_hex,
                                sth_timestamp_ms):
            continue
        try:
            sig = base64.b64decode(sig_b64, validate=True)
        except (binascii.Error, ValueError):
            findings.append(
                "external_proof_witness_signature_"
                "malformed")
            continue
        if not sig or len(sig) > 4096:
            findings.append(
                "external_proof_witness_signature_"
                "malformed")
            continue
        if prior is None:
            payload = witness_cosignature_payload(
                log_id, sth_timestamp_ms, tree_size,
                root_hex, wid)
        else:
            payload = witness_cosignature_payload_v2(
                log_id, sth_timestamp_ms, tree_size,
                root_hex, wid, prior[0], prior[1],
                prior[2], prior[3])
        kind, key, curve_oid = pins[wid]
        if kind == "rsa":
            ok = _rsa_verify(key, "sha256", payload, sig)
        elif kind == "ec":
            ok = _ecdsa_verify(
                curve_oid, key, "sha256", payload, sig)
        elif kind == "ed25519":
            ok = _ed25519_verify(key, payload, sig)
        else:
            ok = False
        if ok:
            verified += 1
            if prior is not None:
                consistency_count += 1
                carrier_priors.append(
                    (prior[1], prior[2]))
        else:
            findings.append(
                "external_proof_witness_signature_invalid")
    if tree_size == 0:
        # Empty-tree head never discharges split-view.
        verified = 0
        consistency_count = 0
        carrier_priors = []
    if verified < quorum:
        # Pinned witnesses+quorum force judging: below
        # quorum blocks, never verified+owed theatre.
        findings.append(
            "external_proof_witness_quorum_not_met")
    _per_prior = {}
    for _prior in carrier_priors:
        _per_prior[_prior] = _per_prior.get(_prior, 0) + 1
    if consistency_required and max(
            _per_prior.values(), default=0) < quorum:
        findings.append(
            "external_proof_witness_consistency_"
            "required_missing")
    if findings:
        return sorted(set(findings)), "invalid", verified, \
            quorum, max(_per_prior.values(), default=0), \
            False
    pin = trust.get("transparency_prior_sth") \
        if isinstance(trust, dict) else None
    # A quorum must share one prior; extra carriers with
    # other priors neither discharge nor block.
    per_prior = {}
    for prior in carrier_priors:
        per_prior[prior] = per_prior.get(prior, 0) + 1
    consistency_count = max(per_prior.values(), default=0)
    consistency_pinned = bool(
        isinstance(pin, dict)
        and per_prior.get((pin.get("tree_size"),
                           pin.get("root_hash")), 0)
        >= quorum)
    status = ("checked_quorum_consistency"
              if consistency_count >= quorum else
              "checked_quorum" if verified >= quorum
              else "checked_below_quorum")
    return [], status, verified, quorum, \
        consistency_count, consistency_pinned



def _verify_transparency(anchor_hash, proof, trust, now):
    findings = []
    detail = {"log_id": None, "leaf_index": None,
              "tree_size": None, "sth_time": None,
              "consistency_status": "unchecked",
              "prior_tree_size": None,
              "gossip_status": "unchecked",
              "gossip_count": 0,
              "witness_status": "unchecked",
              "witness_count": 0,
              "witness_quorum": None,
              "witness_consistency_count": 0,
              "witness_consistency_pinned": False}
    pin = trust.get("transparency_log_key_fingerprint") \
        if isinstance(trust, dict) else None
    spki_b64 = trust.get("transparency_log_spki_b64") \
        if isinstance(trust, dict) else None
    if not isinstance(pin, str) or not _HEX64.match(pin) \
            or not isinstance(spki_b64, str):
        return ["external_proof_log_key_unpinned"], detail
    try:
        spki_der = base64.b64decode(spki_b64, validate=True)
    except (binascii.Error, ValueError):
        return ["external_proof_log_key_malformed"], detail
    if len(spki_der) > 4096 or hashlib.sha256(
            spki_der).hexdigest() != pin:
        return ["external_proof_log_key_pin_mismatch"], detail
    detail["log_id"] = pin
    if proof.get("log_id") != pin:
        findings.append("external_proof_log_id_mismatch")
    leaf_index = proof.get("leaf_index")
    tree_size = proof.get("tree_size")
    for value, name in ((leaf_index, "leaf_index"),
                        (tree_size, "tree_size")):
        if isinstance(value, bool) \
                or not isinstance(value, int) \
                or value < 0 or value > (1 << 63):
            findings.append(
                f"external_proof_{name}_malformed")
    if findings:
        return sorted(set(findings)), detail
    detail["leaf_index"] = leaf_index
    detail["tree_size"] = tree_size
    path_hex = proof.get("inclusion_path")
    if not isinstance(path_hex, list) \
            or len(path_hex) > MAX_INCLUSION_PATH \
            or any(not isinstance(item, str)
                   or not _HEX64.match(item)
                   for item in path_hex):
        return ["external_proof_inclusion_path_malformed"], \
            detail
    if len(path_hex) != _expected_path_len(
            leaf_index, tree_size):
        findings.append(
            "external_proof_inclusion_path_length_mismatch")
    root_hex = proof.get("root_hash")
    if not isinstance(root_hex, str) \
            or not _HEX64.match(root_hex):
        findings.append("external_proof_root_hash_malformed")
        return sorted(set(findings)), detail
    computed = _inclusion_root(
        _leaf_hash(anchor_hash), leaf_index, tree_size,
        [bytes.fromhex(item) for item in path_hex])
    if computed is None or computed.hex() != root_hex:
        findings.append(
            "external_proof_inclusion_root_mismatch")
    timestamp_ms = proof.get("sth_timestamp_ms")
    if isinstance(timestamp_ms, bool) \
            or not isinstance(timestamp_ms, int) \
            or timestamp_ms < 0:
        findings.append("external_proof_sth_time_malformed")
        return sorted(set(findings)), detail
    try:
        sth_time = datetime.fromtimestamp(
            timestamp_ms / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        findings.append("external_proof_sth_time_malformed")
        return sorted(set(findings)), detail
    detail["sth_time"] = sth_time
    if (sth_time - now).total_seconds() > CLOCK_SKEW_SECONDS:
        findings.append("external_proof_in_future")
    signature_b64 = proof.get("sth_signature_b64")
    # RFC 6962 section 3.5 signed struct: version(0),
    # signature_type tree_hash(1), timestamp, tree_size,
    # root_hash. Any other domain refuses by construction.
    try:
        kind, key, curve_oid = _parse_spki(
            _parse_der(spki_der))
    except _DerError:
        findings.append("external_proof_log_key_malformed")
        return sorted(set(findings)), detail

    def verify_sth(ts_ms, size, root, sig_b64):
        if not isinstance(sig_b64, str):
            return "external_proof_sth_signature_missing"
        try:
            sig = base64.b64decode(sig_b64, validate=True)
        except (binascii.Error, ValueError):
            return "external_proof_sth_signature_malformed"
        if len(sig) > 4096:
            return "external_proof_sth_signature_malformed"
        payload = b"\x00\x01" + ts_ms.to_bytes(8, "big") \
            + size.to_bytes(8, "big") + bytes.fromhex(root)
        if kind == "rsa":
            ok = _rsa_verify(key, "sha256", payload, sig)
        elif kind == "ec":
            ok = _ecdsa_verify(
                curve_oid, key, "sha256", payload, sig)
        elif kind == "ed25519":
            ok = _ed25519_verify(key, payload, sig)
        else:
            ok = False
        return None if ok else \
            "external_proof_sth_signature_invalid"

    sig_finding = verify_sth(
        timestamp_ms, tree_size, root_hex, signature_b64)
    if sig_finding:
        findings.append(sig_finding)
    cons_findings, cons_status = _check_consistency(
        proof, trust, tree_size, root_hex, timestamp_ms,
        verify_sth,
        now_ms=int(now.timestamp() * 1000))
    findings += cons_findings
    detail["consistency_status"] = cons_status
    consistency = proof.get("consistency")
    if isinstance(consistency, dict) and isinstance(
            consistency.get("prior_tree_size"), int) \
            and not isinstance(
                consistency.get("prior_tree_size"), bool):
        detail["prior_tree_size"] = \
            consistency["prior_tree_size"]
    gossip_findings, gossip_status, gossip_count = \
        _check_gossip(
            proof, trust, tree_size, root_hex,
            timestamp_ms, verify_sth,
            now_ms=int(now.timestamp() * 1000))
    findings += gossip_findings
    detail["gossip_status"] = gossip_status
    detail["gossip_count"] = gossip_count
    wit_findings, wit_status, wit_count, wit_quorum, \
        wit_cons_count, wit_cons_pinned = _check_witness(
            proof, trust, tree_size, root_hex,
            timestamp_ms, pin)
    findings += wit_findings
    detail["witness_status"] = wit_status
    detail["witness_count"] = wit_count
    detail["witness_quorum"] = wit_quorum
    detail["witness_consistency_count"] = wit_cons_count
    detail["witness_consistency_pinned"] = wit_cons_pinned
    if wit_cons_pinned and \
            "external_proof_consistency_required_missing" \
            in findings:
        # Quorum carriers bound to the operator-pinned
        # prior head satisfy pinned consistency; a
        # mismatched log consistency proof still blocks.
        findings = [item for item in findings if item !=
                    "external_proof_consistency_required_"
                    "missing"]
        if detail["consistency_status"] == "unchecked":
            detail["consistency_status"] = \
                "checked_pinned"
            pin = trust.get("transparency_prior_sth")
            if isinstance(pin, dict):
                detail["prior_tree_size"] = \
                    pin.get("tree_size")
    return sorted(set(findings)), detail


_RFC3161_KEYS = {"schema", "kind", "anchor_hash",
                 "token_b64"} | set(_FALSE_FLAGS)
_RFC3161_OPTIONAL = {"revocation_crls_b64",
                     "revocation_crl_archive"}
_TRANSPARENCY_KEYS = {
    "schema", "kind", "anchor_hash", "log_id",
    "leaf_index", "tree_size", "inclusion_path",
    "root_hash", "sth_timestamp_ms",
    "sth_signature_b64"} | set(_FALSE_FLAGS)
_TRANSPARENCY_OPTIONAL = {"consistency", "gossip_sths",
                         "witness_cosignatures"}


def verify_external_proof(anchor, proof, trust, *,
                          now=None) -> dict:
    """Judge external proof for one anchor record.

    ``anchor`` is the presented record (its anchor_hash
    is recomputed by the caller in verify_index_anchor;
    here the claimed hash must match the proof's).
    ``trust`` is operator-pinned configuration, never
    proof data: ``rfc3161_trust_anchor_fingerprint``
    (SHA-256 of the root certificate DER) and/or
    ``transparency_log_key_fingerprint`` +
    ``transparency_log_spki_b64`` (pin = SHA-256 of the
    SPKI DER, the CT log_id). Without a pin the proof is
    declared, never verified. Optional proof evidence:
    ``revocation_crls_b64`` + ``revocation_crl_archive``
    (RFC 3161) and ``consistency`` + ``gossip_sths``
    (transparency); optional trust requirements:
    ``rfc3161_revocation_required``,
    ``rfc3161_crl_archive_pins`` /
    ``rfc3161_crl_freshness_required``,
    ``transparency_consistency_required``,
    ``transparency_prior_sth`` (pinned prior head),
    ``transparency_gossip_required`` /
    ``transparency_gossip_pin`` (pinned presented
    head), ``transparency_witness_pins`` +
    ``transparency_witness_quorum`` /
    ``transparency_witness_required`` (pinned witness
    quorum), ``rfc3161_crl_whole_required`` (whole-CRL
    entry monotonicity),
    ``rfc3161_crl_expired_pruning_allowed`` +
    ``rfc3161_crl_expired_pruning_assertion_pins`` /
    ``rfc3161_crl_expired_pruning_assertion_required``
    (gated pruning + operator-bound completeness
    assertion). Presenter-only archive/gossip/
    witness/assertion evidence
    never discharges an owed. ``proven_at`` is genTime
    plus accuracy (RFC 3161) or the STH time
    (transparency): existence *by* that time, and the
    only time deadline consumers may trust.
    """
    now = now or datetime.now(timezone.utc)
    result = {"verified": False, "kind": None,
              "anchor_hash": None, "proven_at": None,
              "trust_pin": None, "findings": [],
              "owed": [], "honesty_bound": _HONESTY}
    for flag in _FALSE_FLAGS:
        result[flag] = False
    findings = []
    if not isinstance(anchor, dict) \
            or not isinstance(proof, dict):
        result["findings"] = ["external_proof_not_object"]
        return result
    anchor_hash = anchor.get("anchor_hash")
    if not isinstance(anchor_hash, str) \
            or not _HEX64.match(anchor_hash):
        result["findings"] = [
            "external_proof_anchor_hash_malformed"]
        return result
    result["anchor_hash"] = anchor_hash
    if anchor.get("schema") != \
            "goldenswing-terminal-index-anchor/3":
        # /1 binds no role/context and /2 binds no
        # retention context: proven external keeping
        # requires the /3 record (CLI mint always /3).
        findings.append(
            "external_proof_anchor_schema_unbound_legacy")
    kind = proof.get("kind")
    if proof.get("schema") != SCHEMA or kind not in PROOF_KINDS:
        findings.append("external_proof_schema_mismatch")
        result["findings"] = sorted(set(findings))
        return result
    result["kind"] = kind
    expected_keys = _RFC3161_KEYS if kind == "rfc3161" \
        else _TRANSPARENCY_KEYS
    optional_keys = _RFC3161_OPTIONAL if kind == "rfc3161" \
        else _TRANSPARENCY_OPTIONAL
    if not expected_keys <= set(proof) \
            or not set(proof) <= expected_keys | optional_keys:
        findings.append("external_proof_keys_mismatch")
    for flag in _FALSE_FLAGS:
        if proof.get(flag) is not False:
            findings.append(
                f"external_proof_{flag}_claimed")
    if proof.get("anchor_hash") != anchor_hash:
        findings.append("external_proof_anchor_hash_mismatch")
    if findings:
        result["findings"] = sorted(set(findings))
        return result
    anchored_at = None
    raw_anchored = anchor.get("anchored_at")
    if isinstance(raw_anchored, str):
        try:
            anchored_at = datetime.fromisoformat(
                raw_anchored.replace("Z", "+00:00"))
            if anchored_at.tzinfo is None:
                anchored_at = None
        except ValueError:
            anchored_at = None
    if kind == "rfc3161":
        token_b64 = proof.get("token_b64")
        if not isinstance(token_b64, str):
            findings.append("external_proof_token_missing")
            result["findings"] = findings
            return result
        try:
            token_der = base64.b64decode(
                token_b64, validate=True)
        except (binascii.Error, ValueError):
            findings.append("external_proof_token_malformed")
            result["findings"] = findings
            return result
        if not token_der or len(token_der) > MAX_TOKEN_BYTES:
            findings.append("external_proof_token_too_large")
            result["findings"] = findings
            return result
        proof_findings, detail = _verify_rfc3161(
            anchor_hash, token_der, trust, now,
            crls_b64=proof.get("revocation_crls_b64"),
            archive_claim=proof.get(
                "revocation_crl_archive"))
        findings += proof_findings
        result["policy_oid"] = detail["policy_oid"]
        result["accuracy_seconds"] = \
            detail["accuracy_seconds"]
        result["trust_pin"] = trust.get(
            "rfc3161_trust_anchor_fingerprint") \
            if isinstance(trust, dict) else None
        if detail["gen_time"] is not None:
            from datetime import timedelta
            proven_at = detail["gen_time"] + timedelta(
                seconds=detail["accuracy_seconds"] or 0)
            result["proven_at"] = proven_at.strftime(
                "%Y-%m-%dT%H:%M:%SZ")
            if anchored_at is not None and (
                    anchored_at - proven_at).total_seconds() \
                    > CLOCK_SKEW_SECONDS:
                findings.append(
                    "external_proof_before_anchored_at")
        # Conditional keys only: legacy proof verdicts
        # stay byte-identical for receipt recompute.
        archive_inputs = (
            proof.get("revocation_crl_archive") is not None
            or (isinstance(trust, dict) and (
                trust.get("rfc3161_crl_archive_pins")
                is not None
                or trust.get(
                    "rfc3161_crl_freshness_required")
                is not None
                or trust.get("rfc3161_crl_whole_required")
                is not None
                or trust.get(
                    "rfc3161_crl_expired_pruning_allowed")
                is not None
                or trust.get(
                    "rfc3161_crl_expired_pruning_"
                    "assertion_pins") is not None
                or trust.get(
                    "rfc3161_crl_expired_pruning_"
                    "assertion_required")
                not in (None, False))))
        if proof.get("revocation_crls_b64") is not None \
                or archive_inputs \
                or (isinstance(trust, dict) and trust.get(
                    "rfc3161_revocation_required")
                    is not None):
            result["revocation_status"] = \
                detail["revocation_status"]
            result["revocation_checked_as_of"] = \
                detail["revocation_checked_as_of"]
        if archive_inputs:
            result["revocation_archive_scope"] = \
                detail["revocation_archive_scope"]
            # Judged interval per issuer: a head-truncated
            # sequence cannot read as whole-history.
            result["revocation_archive_bounds"] = \
                detail["revocation_archive_bounds"]
        result["owed"] = {
            "checked_archival_pinned": [],
            "checked_archival_sequence_unpinned": [
                "external_proof_revocation_freshness_owed",
                "external_proof_revocation_archive_"
                "unpinned_owed"],
            "checked_supplied_crls": [
                "external_proof_revocation_freshness_owed"],
        }.get(detail["revocation_status"],
              ["external_proof_revocation_unchecked_owed"])
        # Explicit required=False is no assertion
        # trust, matching _check_revocation.
        assertion_inputs = isinstance(trust, dict) and (
            trust.get("rfc3161_crl_expired_pruning_"
                      "assertion_pins") is not None
            or trust.get("rfc3161_crl_expired_pruning_"
                         "assertion_required")
            not in (None, False))
        if assertion_inputs:
            # Conditional key only under operator
            # assertion trust: gated-unpinned verdicts
            # stay byte-identical to the prior lane.
            result["revocation_expired_pruning_"
                   "assertion_status"] = detail[
                "revocation_expired_pruning_"
                "assertion_status"] or "invalid"
        if detail["revocation_archive_scope"] == \
                "whole_crl_entries_expired_certs_on_crl_" \
                "gated" and detail[
                "revocation_expired_pruning_"
                "assertion_status"] != "checked_pinned":
            # CA-asserted pruning scope discharges the
            # assertion owed only against operator pins
            # exactly matching every issuer assertion;
            # scope stays gated, never strict-equivalent.
            result["owed"] = list(result["owed"]) + [
                "external_proof_revocation_expired_"
                "pruning_assertion_owed"]
    else:
        proof_findings, detail = _verify_transparency(
            anchor_hash, proof, trust, now)
        findings += proof_findings
        result["log_id"] = detail["log_id"]
        result["leaf_index"] = detail["leaf_index"]
        result["tree_size"] = detail["tree_size"]
        result["trust_pin"] = trust.get(
            "transparency_log_key_fingerprint") \
            if isinstance(trust, dict) else None
        if detail["sth_time"] is not None:
            result["proven_at"] = detail["sth_time"].strftime(
                "%Y-%m-%dT%H:%M:%SZ")
            if anchored_at is not None and (
                    anchored_at - detail["sth_time"]
                    ).total_seconds() > CLOCK_SKEW_SECONDS:
                findings.append(
                    "external_proof_before_anchored_at")
        if proof.get("consistency") is not None \
                or (isinstance(trust, dict) and (
                    trust.get(
                        "transparency_consistency_required")
                    is not None
                    or trust.get("transparency_prior_sth")
                    is not None)):
            result["consistency_status"] = \
                detail["consistency_status"]
            result["prior_tree_size"] = \
                detail["prior_tree_size"]
        # Pinned prior head proves append-only from the
        # operator sequence; fork after the pin remains
        # split-view owed (deliberate verdict change
        # from owed=[] for that lane only).
        owed = {
            "checked_pinned": [
                "external_proof_log_split_view_owed"],
            "checked_unpinned": [
                "external_proof_log_consistency_"
                "unpinned_owed"],
        }.get(detail["consistency_status"],
              ["external_proof_log_consistency_owed"])
        gossip_inputs = (
            proof.get("gossip_sths") is not None
            or (isinstance(trust, dict) and (
                trust.get("transparency_gossip_required")
                is not None
                or trust.get("transparency_gossip_pin")
                is not None)))
        if gossip_inputs:
            result["gossip_status"] = detail["gossip_status"]
            result["gossip_count"] = detail["gossip_count"]
            if detail["gossip_status"] == "checked_pinned":
                owed = [item for item in owed if item
                        != "external_proof_log_split_view_"
                        "owed"]
            elif detail["gossip_status"] \
                    == "checked_unpinned":
                for item in (
                        "external_proof_log_gossip_"
                        "unpinned_owed",
                        "external_proof_log_split_view_owed"):
                    if item not in owed:
                        owed.append(item)
        witness_inputs = (
            proof.get("witness_cosignatures") is not None
            or (isinstance(trust, dict) and (
                trust.get("transparency_witness_pins")
                is not None
                or trust.get("transparency_witness_quorum")
                is not None
                or trust.get("transparency_witness_required")
                is not None
                or trust.get(
                    "transparency_witness_consistency_"
                    "required") is not None)))
        if witness_inputs:
            result["witness_status"] = \
                detail["witness_status"]
            result["witness_count"] = detail["witness_count"]
            result["witness_quorum"] = \
                detail["witness_quorum"]
            if detail["witness_consistency_count"] \
                    or (isinstance(trust, dict) and trust.get(
                        "transparency_witness_consistency_"
                        "required") is not None):
                result["witness_consistency_count"] = \
                    detail["witness_consistency_count"]
            if detail["witness_status"] == \
                    "checked_quorum_consistency":
                owed = [item for item in owed if item
                        != "external_proof_log_split_view_"
                        "owed"]
                if detail["witness_consistency_pinned"]:
                    owed = [item for item in owed if item
                            not in (
                                "external_proof_log_"
                                "consistency_owed",
                                "external_proof_log_"
                                "consistency_unpinned_owed")]
                elif detail["consistency_status"] \
                        != "checked_pinned":
                    owed.append(
                        "external_proof_witness_"
                        "consistency_unpinned_owed")
            elif detail["witness_status"] == "checked_quorum":
                # Quorum discharges split-view only;
                # consistency/gossip owed stand on their
                # own evidence.
                owed = [item for item in owed if item
                        != "external_proof_log_split_view_"
                        "owed"]
            elif detail["witness_status"] == \
                    "presented_unpinned":
                for item in (
                        "external_proof_witness_unpinned_"
                        "owed",
                        "external_proof_log_split_view_owed"):
                    if item not in owed:
                        owed.append(item)
            elif detail["witness_status"] == \
                    "checked_below_quorum":
                for item in (
                        "external_proof_witness_quorum_owed",
                        "external_proof_log_split_view_owed"):
                    if item not in owed:
                        owed.append(item)
        result["owed"] = owed
    # Trust is shared across kinds/roles: the other
    # kind's mandate keys are ignored here, never
    # evaporated -- consumers check kind + owed.
    result["findings"] = sorted(set(findings))
    result["verified"] = not result["findings"] \
        and result["proven_at"] is not None
    if not result["verified"]:
        result["owed"] = []
        if result.get("revocation_archive_scope", \
                "").startswith("whole_crl_entries"):
            result["revocation_archive_scope"] = \
                "whole_crl_entries_unverified"
        if result.get("revocation_expired_pruning_"
                      "assertion_status", "").startswith(
                "checked_"):
            # Blocked verdicts never carry a checked
            # assertion status, whatever blocked them.
            result["revocation_expired_pruning_"
                   "assertion_status"] = "invalid"
    return result
