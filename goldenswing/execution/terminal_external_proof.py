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
network, no revocation check (named owed: CRL/OCSP
status of the TSA chain at genTime is unchecked), no
consistency proof against a prior tree head (named
owed: split-view detection needs the kept STH
sequence). SHA-1/MD5 anywhere refuse by name; RSASSA-PSS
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
import re
from datetime import datetime, timezone

SCHEMA = "goldenswing-terminal-external-proof/1"
PROOF_KINDS = {"rfc3161", "transparency"}
MAX_TOKEN_BYTES = 65536
MAX_CERTS = 8
MAX_CHAIN_DEPTH = 6
MAX_INCLUSION_PATH = 64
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
    "or live/promotion. Revocation (RFC 3161) and "
    "tree-head consistency (transparency) remain owed.")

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
    Returns (root_cert, findings)."""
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
    return (path[-1] if not findings else None), findings


def _verify_rfc3161(anchor_hash, token_der, trust, now):
    findings = []
    detail = {"policy_oid": None, "gen_time": None,
              "accuracy_seconds": None, "serial": None}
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
        _root, chain_findings = _chain_to_pin(
            leaf, certs, pin, gen_time)
        findings += chain_findings
    except _DerError as exc:
        findings.append(
            f"external_proof_token_invalid:{exc}")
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


def _verify_transparency(anchor_hash, proof, trust, now):
    findings = []
    detail = {"log_id": None, "leaf_index": None,
              "tree_size": None, "sth_time": None}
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
    if not isinstance(signature_b64, str):
        findings.append("external_proof_sth_signature_missing")
        return sorted(set(findings)), detail
    try:
        signature = base64.b64decode(
            signature_b64, validate=True)
    except (binascii.Error, ValueError):
        findings.append(
            "external_proof_sth_signature_malformed")
        return sorted(set(findings)), detail
    if len(signature) > 4096:
        findings.append(
            "external_proof_sth_signature_malformed")
        return sorted(set(findings)), detail
    # RFC 6962 section 3.5 signed struct: version(0),
    # signature_type tree_hash(1), timestamp, tree_size,
    # root_hash. Any other domain refuses by construction.
    payload = b"\x00\x01" \
        + timestamp_ms.to_bytes(8, "big") \
        + tree_size.to_bytes(8, "big") \
        + bytes.fromhex(root_hex)
    try:
        kind, key, curve_oid = _parse_spki(
            _parse_der(spki_der))
    except _DerError:
        findings.append("external_proof_log_key_malformed")
        return sorted(set(findings)), detail
    if kind == "rsa":
        verified = _rsa_verify(key, "sha256", payload,
                               signature)
    elif kind == "ec":
        verified = _ecdsa_verify(
            curve_oid, key, "sha256", payload, signature)
    elif kind == "ed25519":
        verified = _ed25519_verify(key, payload, signature)
    else:
        verified = False
    if not verified:
        findings.append("external_proof_sth_signature_invalid")
    return sorted(set(findings)), detail


_RFC3161_KEYS = {"schema", "kind", "anchor_hash",
                 "token_b64"} | set(_FALSE_FLAGS)
_TRANSPARENCY_KEYS = {
    "schema", "kind", "anchor_hash", "log_id",
    "leaf_index", "tree_size", "inclusion_path",
    "root_hash", "sth_timestamp_ms",
    "sth_signature_b64"} | set(_FALSE_FLAGS)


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
    declared, never verified. ``proven_at`` is genTime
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
    if anchor.get("schema") not in (
            "goldenswing-terminal-index-anchor/2",
            "goldenswing-terminal-index-anchor/3"):
        # /1 binds no role/context: a proven /1 record
        # could transplant across roles. Proven external
        # keeping requires a role-bound record.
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
    if set(proof) != expected_keys:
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
            anchor_hash, token_der, trust, now)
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
        result["owed"] = [
            "external_proof_revocation_unchecked_owed"]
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
        result["owed"] = [
            "external_proof_log_consistency_owed"]
    result["findings"] = sorted(set(findings))
    result["verified"] = not result["findings"] \
        and result["proven_at"] is not None
    if not result["verified"]:
        result["owed"] = []
    return result
