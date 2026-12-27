"""Verifiable external proof: RFC 3161 + transparency.

Fixtures are minted locally with pure-Python EC/Ed25519
signing (no network, no TSA): a self-signed root CA, a
TSA leaf with critical sole EKU timeStamping, and a CMS
TimeStampToken over the domain-separated anchor imprint.
Proven only against an operator-pinned fingerprint.
"""
import base64
import copy
import hashlib
import secrets
from datetime import timedelta

from goldenswing.execution.terminal_external_proof import (
    SCHEMA, anchor_imprint, verify_external_proof)
from goldenswing.execution.terminal_snapshot_archive import (
    audit_archive, build_archive_index, build_index_anchor,
    judge_role_anchor, verify_index_anchor)
from test_terminal_snapshot_archive import (
    KEY, NOW, demo_real_archive)

# --- minimal DER encoder (test fixtures only) ---

def _len(data):
    if len(data) < 128:
        return bytes([len(data)])
    raw = len(data).to_bytes(
        (len(data).bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _tlv(tag, content):
    return bytes([tag]) + _len(content) + content


def _seq(*items):
    return _tlv(0x30, b"".join(items))


def _set(*items):
    return _tlv(0x31, b"".join(sorted(items)))


def _int(value):
    raw = value.to_bytes(
        max(1, (value.bit_length() + 8) // 8), "big")
    return _tlv(0x02, raw)


def _oid(text):
    parts = [int(p) for p in text.split(".")]
    out = bytes([parts[0] * 40 + parts[1]])
    for part in parts[2:]:
        chunks = [part & 0x7F]
        part >>= 7
        while part:
            chunks.append(0x80 | (part & 0x7F))
            part >>= 7
        out += bytes(reversed(chunks))
    return _tlv(0x06, out)


def _octets(data):
    return _tlv(0x04, data)


def _bits(data):
    return _tlv(0x03, b"\x00" + data)


def _utf8(text):
    return _tlv(0x0C, text.encode())


def _utctime(moment):
    return _tlv(0x17, moment.strftime(
        "%y%m%d%H%M%SZ").encode())


def _gentime(moment):
    return _tlv(0x18, moment.strftime(
        "%Y%m%d%H%M%SZ").encode())


def _explicit(number, inner):
    return _tlv(0xA0 + number, inner)


def _implicit(number, content):
    return _tlv(0x80 + number, content)


def _name(common):
    return _seq(_set(_seq(_oid("2.5.4.3"), _utf8(common))))


# --- P-256 signing ---

_P = int("ffffffff00000001000000000000000000000000"
         "ffffffffffffffffffffffff", 16)
_A = _P - 3
_G = (int("6b17d1f2e12c4247f8bce6e563a440f277037d81"
          "2deb33a0f4a13945d898c296", 16),
      int("4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce3357"
          "6b315ececbb6406837bf51f5", 16))
_N = int("ffffffff00000000ffffffffffffffffbce6faada"
         "7179e84f3b9cac2fc632551", 16)


def _add(first, second):
    if first is None:
        return second
    if second is None:
        return first
    x1, y1 = first
    x2, y2 = second
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if first == second:
        slope = (3 * x1 * x1 + _A) * pow(
            2 * y1, -1, _P) % _P
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (slope * slope - x1 - x2) % _P
    return x3, (slope * (x1 - x3) - y1) % _P


def _mul(scalar, point):
    result = None
    addend = point
    while scalar:
        if scalar & 1:
            result = _add(result, addend)
        addend = _add(addend, addend)
        scalar >>= 1
    return result


class _EcKey:
    def __init__(self):
        self.private = secrets.randbelow(_N - 1) + 1
        self.public = _mul(self.private, _G)

    @property
    def spki(self):
        point = b"\x04" + self.public[0].to_bytes(32, "big") \
            + self.public[1].to_bytes(32, "big")
        return _seq(
            _seq(_oid("1.2.840.10045.2.1"),
                 _oid("1.2.840.10045.3.1.7")),
            _bits(point))

    def sign(self, message):
        digest = hashlib.sha256(message).digest()
        z_value = int.from_bytes(digest, "big")
        while True:
            k_value = secrets.randbelow(_N - 1) + 1
            r_value = _mul(k_value, _G)[0] % _N
            if not r_value:
                continue
            s_value = pow(k_value, -1, _N) * (
                z_value + r_value * self.private) % _N
            if s_value:
                return _seq(_int(r_value), _int(s_value))


_ECDSA_SHA256 = _seq(_oid("1.2.840.10045.4.3.2"))
_SHA256_ALG = _seq(_oid("2.16.840.1.101.3.4.2.1"),
                   _tlv(0x05, b""))


def _extension(oid, value_der, critical=False):
    parts = [_oid(oid)]
    if critical:
        parts.append(_tlv(0x01, b"\xff"))
    parts.append(_octets(value_der))
    return _seq(*parts)


def _cert(*, subject, issuer, subject_key, issuer_key,
          serial, is_ca, eku=None, eku_critical=True,
          not_before=None, not_after=None):
    extensions = []
    if is_ca:
        extensions.append(_extension(
            "2.5.29.19",
            _seq(_tlv(0x01, b"\xff"), _int(0)),
            critical=True))
        extensions.append(_extension(
            "2.5.29.15", _tlv(0x03, b"\x01\x06"),
            critical=True))
    else:
        extensions.append(_extension(
            "2.5.29.19", _seq(), critical=True))
        extensions.append(_extension(
            "2.5.29.15", _tlv(0x03, b"\x07\x80"),
            critical=True))
    if eku is not None:
        extensions.append(_extension(
            "2.5.29.37", _seq(*[_oid(item) for item in eku]),
            critical=eku_critical))
    tbs = _seq(
        _explicit(0, _int(2)), _int(serial), _ECDSA_SHA256,
        _name(issuer),
        _seq(_utctime(not_before or NOW - timedelta(days=1)),
             _utctime(not_after or NOW + timedelta(days=30))),
        _name(subject), subject_key.spki,
        _explicit(3, _seq(*extensions)))
    return _seq(tbs, _ECDSA_SHA256,
                _bits(issuer_key.sign(tbs)))


def _tsa_chain(eku=("1.3.6.1.5.5.7.3.8",),
               eku_critical=True, leaf_after=None):
    root_key, leaf_key = _EcKey(), _EcKey()
    root = _cert(subject="Test Root", issuer="Test Root",
                 subject_key=root_key, issuer_key=root_key,
                 serial=1, is_ca=True)
    leaf = _cert(subject="Test TSA", issuer="Test Root",
                 subject_key=leaf_key, issuer_key=root_key,
                 serial=2, is_ca=False, eku=list(eku),
                 eku_critical=eku_critical,
                 not_after=leaf_after)
    pin = hashlib.sha256(root).hexdigest()
    return root, leaf, leaf_key, pin


def _token(anchor, leaf, leaf_key, root, *,
           gen_time=None, imprint=None, accuracy=1,
           extra_certs=()):
    gen_time = gen_time or NOW + timedelta(hours=6, minutes=5)
    hashed = bytes.fromhex(
        imprint or anchor_imprint(anchor["anchor_hash"]))
    tst = _seq(
        _int(1), _oid("1.2.3.4.1"),
        _seq(_SHA256_ALG, _octets(hashed)),
        _int(42), _gentime(gen_time),
        _seq(_int(accuracy)))
    ess = _seq(_seq(_seq(
        _octets(hashlib.sha256(leaf).digest()))))
    attrs = [
        _seq(_oid("1.2.840.113549.1.9.3"),
             _set(_oid("1.2.840.113549.1.9.16.1.4"))),
        _seq(_oid("1.2.840.113549.1.9.4"),
             _set(_octets(hashlib.sha256(tst).digest()))),
        _seq(_oid("1.2.840.113549.1.9.16.2.47"),
             _set(ess)),
    ]
    signed_attrs_set = _set(*attrs)
    signature = leaf_key.sign(signed_attrs_set)
    signer_info = _seq(
        _int(1),
        _seq(_name("Test Root"), _int(2)),
        _SHA256_ALG,
        _tlv(0xA0, signed_attrs_set[2:]
             if signed_attrs_set[1] < 128
             else signed_attrs_set[3:]),
        _ECDSA_SHA256, _octets(signature))
    signed_data = _seq(
        _int(3), _set(_SHA256_ALG),
        _seq(_oid("1.2.840.113549.1.9.16.1.4"),
             _explicit(0, _octets(tst))),
        _tlv(0xA0, leaf + root + b"".join(extra_certs)),
        _set(signer_info))
    return _seq(_oid("1.2.840.113549.1.7.2"),
                _explicit(0, signed_data))


def _anchor():
    bundles = demo_real_archive()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=6),
        identity_key=KEY)
    anchor = build_index_anchor(
        index, anchored_at=NOW + timedelta(hours=6),
        anchor_source="git", schema_v3=True,
        now=NOW + timedelta(hours=7))
    return bundles, index, anchor


def _proof(anchor, token):
    return {"schema": SCHEMA, "kind": "rfc3161",
            "anchor_hash": anchor["anchor_hash"],
            "token_b64": base64.b64encode(token).decode(),
            "live_allowed": False,
            "promotion_authorized": False, "sent": False,
            "external_send": False, "deleted": False}


def test_rfc3161_proven_only_with_operator_pin():
    bundles, index, anchor = _anchor()
    root, leaf, leaf_key, pin = _tsa_chain()
    proof = _proof(anchor, _token(anchor, leaf, leaf_key,
                                  root))
    trust = {"rfc3161_trust_anchor_fingerprint": pin}
    verdict = verify_index_anchor(
        index, anchor, now=NOW + timedelta(hours=7),
        external_proof=proof, external_trust=trust)
    assert verdict["anchored"] is True
    assert verdict["externality"] == "proven_rfc3161"
    assert verdict["declared_match"] is True
    # genTime 06:05 + accuracy 1s, existence *by* then.
    assert verdict["proven_at"].endswith(":05:01Z")
    assert verdict["external_proof"]["verified"] is True
    assert "external_proof_revocation_unchecked_owed" \
        in verdict["external_proof"]["owed"]
    # No pin: presenter chain alone is declared, blocks.
    unpinned = verify_index_anchor(
        index, anchor, now=NOW + timedelta(hours=7),
        external_proof=proof, external_trust={})
    assert unpinned["anchored"] is False
    assert unpinned["declared_match"] is False
    assert "external_proof_trust_anchor_unpinned" \
        in unpinned["findings"]
    # Wrong pin (self-minted root substitution) refuses.
    _r2, _l2, _k2, other_pin = _tsa_chain()
    swapped = verify_index_anchor(
        index, anchor, now=NOW + timedelta(hours=7),
        external_proof=proof,
        external_trust={
            "rfc3161_trust_anchor_fingerprint": other_pin})
    assert swapped["anchored"] is False
    assert any("chain_unpinned" in finding
               for finding in swapped["findings"])
    # Audit discharges provenance, keeps revocation owed.
    audit = audit_archive(
        bundles, index=index, now=NOW + timedelta(hours=7),
        identity_key=KEY, require_index=True,
        require_live_demo=True, index_anchor=anchor,
        external_proof=proof, external_trust=trust)
    assert audit["index_anchor"]["anchored"] is True
    assert "external_anchor_provenance_owed" \
        not in audit["owed"]
    assert "external_proof_revocation_unchecked_owed" \
        in audit["owed"]
    assert audit["live_allowed"] is False


def test_rfc3161_transplant_and_eku_refusals():
    _bundles, index, anchor = _anchor()
    root, leaf, leaf_key, pin = _tsa_chain()
    trust = {"rfc3161_trust_anchor_fingerprint": pin}
    # Imprint over index_hash (alternate preimage) refuses.
    bad = _proof(anchor, _token(
        anchor, leaf, leaf_key, root,
        imprint=hashlib.sha256(
            bytes.fromhex(index["index_hash"])).hexdigest()))
    verdict = verify_external_proof(
        anchor, bad, trust, now=NOW + timedelta(hours=7))
    assert verdict["verified"] is False
    assert "external_proof_imprint_mismatch" \
        in verdict["findings"]
    # Proof for another anchor_hash refuses pairing.
    other = copy.deepcopy(bad)
    other["anchor_hash"] = "0" * 64
    verdict = verify_external_proof(
        anchor, other, trust, now=NOW + timedelta(hours=7))
    assert "external_proof_anchor_hash_mismatch" \
        in verdict["findings"]
    # EKU not sole-critical timeStamping refuses.
    for eku, critical in (
            (("1.3.6.1.5.5.7.3.1",), True),
            (("1.3.6.1.5.5.7.3.8", "1.3.6.1.5.5.7.3.1"),
             True),
            (("1.3.6.1.5.5.7.3.8",), False)):
        root2, leaf2, key2, pin2 = _tsa_chain(
            eku=eku, eku_critical=critical)
        proof = _proof(anchor, _token(
            anchor, leaf2, key2, root2))
        verdict = verify_external_proof(
            anchor, proof,
            {"rfc3161_trust_anchor_fingerprint": pin2},
            now=NOW + timedelta(hours=7))
        assert verdict["verified"] is False
        assert any("eku_not_sole" in finding
                   for finding in verdict["findings"])
    # genTime before anchored_at: record claims mint
    # after it provably existed -- impossible, refuses.
    early = _proof(anchor, _token(
        anchor, leaf, leaf_key, root,
        gen_time=NOW + timedelta(hours=5)))
    verdict = verify_external_proof(
        anchor, early, trust, now=NOW + timedelta(hours=7))
    assert "external_proof_before_anchored_at" \
        in verdict["findings"]
    # Tampered token bytes refuse, never fall back.
    token = bytearray(_token(anchor, leaf, leaf_key, root))
    token[-5] ^= 1
    verdict = verify_index_anchor(
        index, anchor, now=NOW + timedelta(hours=7),
        external_proof=_proof(anchor, bytes(token)),
        external_trust=trust)
    assert verdict["anchored"] is False
    assert verdict["declared_match"] is False


# --- transparency (Ed25519 log) ---

_ED_P = (1 << 255) - 19
_ED_L = (1 << 252) + int(
    "14def9dea2f79cd65812631a5cf5d3ed", 16)
_ED_D = (-121665 * pow(121666, -1, _ED_P)) % _ED_P


def _ed_point(scalar):
    # Base point multiplication via the verifier's curve
    # math re-derived here for fixture signing.
    from goldenswing.execution.terminal_external_proof \
        import _ed_decode, _ed_mul
    base = _ed_decode(bytes([0x58]) + b"\x66" * 31)
    return _ed_mul(scalar, base)


def _ed_encode(point):
    x_value, y_value = point
    raw = bytearray(y_value.to_bytes(32, "little"))
    if x_value & 1:
        raw[31] |= 0x80
    return bytes(raw)


class _EdKey:
    def __init__(self):
        self.seed = secrets.token_bytes(32)
        digest = hashlib.sha512(self.seed).digest()
        self.scalar = int.from_bytes(
            digest[:32], "little") & ((1 << 254) - 8) \
            | (1 << 254)
        self.prefix = digest[32:]
        self.public = _ed_encode(_ed_point(self.scalar))

    @property
    def spki(self):
        return _seq(_seq(_oid("1.3.101.112")),
                    _bits(self.public))

    def sign(self, message):
        r_value = int.from_bytes(hashlib.sha512(
            self.prefix + message).digest(), "little") % _ED_L
        r_bytes = _ed_encode(_ed_point(r_value))
        k_value = int.from_bytes(hashlib.sha512(
            r_bytes + self.public + message).digest(),
            "little")
        s_value = (r_value + k_value * self.scalar) % _ED_L
        return r_bytes + s_value.to_bytes(32, "little")


def _transparency(anchor, *, tree_size=4, leaf_index=2,
                  log_key=None, sth_time=None):
    log_key = log_key or _EdKey()
    domain = b"goldenswing-terminal-index-anchor\x00"
    leaf_data = domain + bytes.fromhex(anchor["anchor_hash"])
    leaves = []
    for position in range(tree_size):
        data = leaf_data if position == leaf_index \
            else b"other-leaf-%d" % position
        leaves.append(hashlib.sha256(b"\x00" + data).digest())
    # Build tree + inclusion path (power-of-two sizes in
    # fixtures keep the path construction simple).
    level = leaves
    path = []
    index = leaf_index
    while len(level) > 1:
        sibling = index ^ 1
        path.append(level[sibling].hex())
        level = [hashlib.sha256(
            b"\x01" + level[i] + level[i + 1]).digest()
            for i in range(0, len(level), 2)]
        index //= 2
    root_hash = level[0].hex()
    sth_time = sth_time or NOW + timedelta(
        hours=6, minutes=10)
    timestamp_ms = int(sth_time.timestamp() * 1000)
    payload = b"\x00\x01" \
        + timestamp_ms.to_bytes(8, "big") \
        + tree_size.to_bytes(8, "big") \
        + bytes.fromhex(root_hash)
    spki = log_key.spki
    pin = hashlib.sha256(spki).hexdigest()
    proof = {"schema": SCHEMA, "kind": "transparency",
             "anchor_hash": anchor["anchor_hash"],
             "log_id": pin, "leaf_index": leaf_index,
             "tree_size": tree_size,
             "inclusion_path": path,
             "root_hash": root_hash,
             "sth_timestamp_ms": timestamp_ms,
             "sth_signature_b64": base64.b64encode(
                 log_key.sign(payload)).decode(),
             "live_allowed": False,
             "promotion_authorized": False, "sent": False,
             "external_send": False, "deleted": False}
    trust = {"transparency_log_key_fingerprint": pin,
             "transparency_log_spki_b64":
                 base64.b64encode(spki).decode()}
    return proof, trust, log_key


def test_transparency_proven_only_with_pinned_log_key():
    _bundles, index, anchor = _anchor()
    proof, trust, _key = _transparency(anchor)
    verdict = verify_index_anchor(
        index, anchor, now=NOW + timedelta(hours=7),
        external_proof=proof, external_trust=trust)
    assert verdict["anchored"] is True
    assert verdict["externality"] == "proven_transparency"
    assert "external_proof_log_consistency_owed" \
        in verdict["external_proof"]["owed"]
    # Self-minted log without pin: declared, blocks.
    unpinned = verify_index_anchor(
        index, anchor, now=NOW + timedelta(hours=7),
        external_proof=proof, external_trust={})
    assert unpinned["anchored"] is False
    assert "external_proof_log_key_unpinned" \
        in unpinned["findings"]
    # Presenter swaps SPKI under the operator pin.
    _p2, trust2, _k2 = _transparency(anchor)
    swapped = verify_external_proof(
        anchor, proof, trust2,
        now=NOW + timedelta(hours=7))
    assert swapped["verified"] is False
    # Inclusion path tamper / wrong index refuse.
    tampered = copy.deepcopy(proof)
    tampered["inclusion_path"][0] = "0" * 64
    verdict = verify_external_proof(
        anchor, tampered, trust,
        now=NOW + timedelta(hours=7))
    assert "external_proof_inclusion_root_mismatch" \
        in verdict["findings"]
    wrong_index = copy.deepcopy(proof)
    wrong_index["leaf_index"] = 3
    verdict = verify_external_proof(
        anchor, wrong_index, trust,
        now=NOW + timedelta(hours=7))
    assert verdict["verified"] is False
    # Judge: provenance discharged, consistency owed.
    judged, blocked, owed = judge_role_anchor(
        index, role="current", index_anchor=anchor,
        external_proof=proof, external_trust=trust,
        now=NOW + timedelta(hours=7))
    assert judged["anchored"] is True
    assert blocked == []
    assert "external_anchor_provenance_owed" not in owed
    assert "external_proof_log_consistency_owed" in owed


def test_no_proof_legacy_shape_and_proof_without_anchor():
    _bundles, index, anchor = _anchor()
    verdict = verify_index_anchor(
        index, anchor, now=NOW + timedelta(hours=7))
    assert "external_proof" not in verdict
    assert "proven_at" not in verdict
    assert verdict["anchored"] is False
    proof, trust, _key = _transparency(anchor)
    judged, blocked, _owed = judge_role_anchor(
        index, role="current", external_proof=proof,
        external_trust=trust, now=NOW + timedelta(hours=7))
    assert "external_proof_without_anchor" in blocked
    assert judged["anchored"] is False


def test_proof_findings_classified_and_v2_refused():
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            rotation_finding_class)
    for finding in (
            "external_proof_trust_anchor_unpinned",
            "audit:external_proof_imprint_mismatch",
            "external_proof_inclusion_root_mismatch",
            "external_proof_binding_unjudged_not_actionable"):
        assert rotation_finding_class(finding) is not None
    _bundles, index, anchor = _anchor()
    proof, trust, _key = _transparency(anchor)
    v2 = build_index_anchor(
        index, anchored_at=NOW + timedelta(hours=6),
        schema_v2=True, now=NOW + timedelta(hours=7))
    proof_v2, trust_v2, _k = _transparency(v2)
    verdict = verify_external_proof(
        v2, proof_v2, trust_v2,
        now=NOW + timedelta(hours=7))
    assert verdict["verified"] is False
    assert "external_proof_anchor_schema_unbound_legacy" \
        in verdict["findings"]
