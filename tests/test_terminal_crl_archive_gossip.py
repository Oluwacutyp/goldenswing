"""CRL archival sequence + split-view gossip door.

Presenter-only sequence/gossip evidence detects and
binds; only operator-pinned heads discharge owed.
"""
import base64
import copy
import hashlib
from datetime import timedelta

from goldenswing.execution.terminal_external_proof import (
    _parse_crl, verify_external_proof)
from test_terminal_external_proof import _anchor, _transparency
from test_terminal_revocation_consistency import (
    _chain, _crl, _mth, _subproof, _with_crls)
from test_terminal_snapshot_archive import NOW

VERIFY_NOW = NOW + timedelta(hours=8)


def _sequence(root_key, *, numbers=(7, 8, 9), entries=None,
              gates=None):
    entries = entries or {}
    crls = []
    for offset, number in enumerate(numbers):
        crls.append(_crl(
            root_key, number=number,
            this_update=NOW + timedelta(
                hours=6, minutes=30 * offset),
            entries=entries.get(number, ()),
            expired_certs_on_crl=(gates or {}).get(number)))
    return crls


def _pin(crl):
    parsed = _parse_crl(crl)
    return {
        "issuer_key_id": parsed.aki_key_id.hex(),
        "issuer_name_sha256": hashlib.sha256(
            parsed.issuer_raw).hexdigest(),
        "crl_number": parsed.number,
        "this_update": parsed.this_update.strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "tbs_sha256": hashlib.sha256(
            parsed.tbs_raw).hexdigest()}


def _archive_proof(anchor, root, leaf, leaf_key, crls):
    proof = _with_crls(anchor, root, leaf, leaf_key, crls)
    proof["revocation_crl_archive"] = {"sequence": True}
    return proof


def test_archive_unpinned_keeps_freshness_pinned_discharges():
    _bundles, _index, anchor = _anchor()
    root, leaf, root_key, leaf_key, pin = _chain()
    trust = {"rfc3161_trust_anchor_fingerprint": pin}
    crls = _sequence(root_key)
    proof = _archive_proof(anchor, root, leaf, leaf_key, crls)
    verdict = verify_external_proof(
        anchor, proof, trust, now=VERIFY_NOW)
    assert verdict["verified"] is True
    assert verdict["revocation_status"] == \
        "checked_archival_sequence_unpinned"
    assert verdict["revocation_archive_scope"] == \
        "path_certificates"
    # Tail truncation attack: consecutive presenter
    # sequence never discharges freshness.
    assert "external_proof_revocation_freshness_owed" \
        in verdict["owed"]
    assert "external_proof_revocation_archive_unpinned_owed" \
        in verdict["owed"]
    # Operator-pinned archival head (#8) discharges;
    # tail #9 judged but checked_as_of stays at pin.
    pinned_trust = {**trust,
                    "rfc3161_crl_archive_pins": [_pin(crls[1])],
                    "rfc3161_crl_freshness_required": True}
    verdict = verify_external_proof(
        anchor, proof, pinned_trust, now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict
    assert verdict["revocation_status"] == \
        "checked_archival_pinned"
    assert verdict["owed"] == []
    assert verdict["revocation_checked_as_of"].endswith(
        ":30:00Z")
    # Pins force archival judging even without the
    # presenter claim (no downgrade lane).
    bare = _with_crls(anchor, root, leaf, leaf_key, crls)
    verdict = verify_external_proof(
        anchor, bare, pinned_trust, now=VERIFY_NOW)
    assert verdict["revocation_status"] == \
        "checked_archival_pinned"
    # Freshness required without pins blocks; malformed
    # pin/claim block, never ignored.
    verdict = verify_external_proof(
        anchor, proof,
        {**trust, "rfc3161_crl_freshness_required": True},
        now=VERIFY_NOW)
    assert "external_proof_crl_freshness_required_missing" \
        in verdict["findings"]
    bad_pin = _pin(crls[1])
    bad_pin["tbs_sha256"] = "0" * 64
    verdict = verify_external_proof(
        anchor, proof,
        {**trust, "rfc3161_crl_archive_pins": [bad_pin]},
        now=VERIFY_NOW)
    assert "external_proof_crl_archive_pin_mismatch" \
        in verdict["findings"]
    verdict = verify_external_proof(
        anchor, proof,
        {**trust, "rfc3161_crl_archive_pins": [{"x": 1}]},
        now=VERIFY_NOW)
    assert "external_proof_crl_archive_pin_malformed" \
        in verdict["findings"]
    malformed = copy.deepcopy(proof)
    malformed["revocation_crl_archive"] = {"sequence": False}
    verdict = verify_external_proof(
        anchor, malformed, trust, now=VERIFY_NOW)
    assert "external_proof_crl_archive_claim_malformed" \
        in verdict["findings"]


def test_archive_sequence_gap_entry_and_future_block():
    _bundles, _index, anchor = _anchor()
    root, leaf, root_key, leaf_key, pin = _chain()
    trust = {"rfc3161_trust_anchor_fingerprint": pin}
    # Number gap: withheld middle CRL is known.
    proof = _archive_proof(
        anchor, root, leaf, leaf_key,
        _sequence(root_key, numbers=(7, 9)))
    verdict = verify_external_proof(
        anchor, proof, trust, now=VERIFY_NOW)
    assert "external_proof_crl_archive_sequence_gap" \
        in verdict["findings"]
    # Path entry disappears before expiry.
    proof = _archive_proof(
        anchor, root, leaf, leaf_key,
        _sequence(root_key, numbers=(7, 8), entries={
            7: [(2, NOW + timedelta(days=2), 3, None)]}))
    verdict = verify_external_proof(
        anchor, proof, trust, now=VERIFY_NOW)
    assert "external_proof_crl_archive_entry_disappeared" \
        in verdict["findings"]
    # Entry mutation (effective time moves) blocks.
    proof = _archive_proof(
        anchor, root, leaf, leaf_key,
        _sequence(root_key, numbers=(7, 8), entries={
            7: [(2, NOW + timedelta(days=2), 3, None)],
            8: [(2, NOW + timedelta(days=3), 3, None)]}))
    verdict = verify_external_proof(
        anchor, proof, trust, now=VERIFY_NOW)
    assert "external_proof_crl_archive_entry_mutated" \
        in verdict["findings"]
    # Future CRL padding blocks in sequence mode.
    future = _crl(root_key, number=8,
                  this_update=NOW + timedelta(hours=20))
    proof = _archive_proof(
        anchor, root, leaf, leaf_key,
        [_sequence(root_key, numbers=(7,))[0], future])
    verdict = verify_external_proof(
        anchor, proof, trust, now=VERIFY_NOW)
    assert "external_proof_crl_archive_future_crl" \
        in verdict["findings"]
    # Sequence ending before pinned head blocks.
    crls = _sequence(root_key, numbers=(7, 8, 9))
    proof = _archive_proof(
        anchor, root, leaf, leaf_key, crls[:2])
    verdict = verify_external_proof(
        anchor, proof,
        {**trust, "rfc3161_crl_archive_pins": [_pin(crls[2])]},
        now=VERIFY_NOW)
    assert "external_proof_crl_archive_pin_not_reached" \
        in verdict["findings"]


def _leaves(anchor, count):
    domain = b"goldenswing-terminal-index-anchor\x00"
    leaf_data = domain + bytes.fromhex(anchor["anchor_hash"])
    leaves = []
    for position in range(count):
        data = leaf_data if position == 2 \
            else b"other-leaf-%d" % position
        leaves.append(hashlib.sha256(b"\x00" + data).digest())
    return leaves


def _gossip_head(log_key, size, root_hex, ts_ms, path=()):
    payload = b"\x00\x01" + ts_ms.to_bytes(8, "big") \
        + size.to_bytes(8, "big") + bytes.fromhex(root_hex)
    head = {"tree_size": size, "root_hash": root_hex,
            "sth_timestamp_ms": ts_ms,
            "sth_signature_b64": base64.b64encode(
                log_key.sign(payload)).decode()}
    if path:
        head["consistency_path"] = [node.hex() for node in path]
    return head


def _gossip_proof(anchor):
    proof, trust, log_key = _transparency(
        anchor, tree_size=8, leaf_index=2)
    leaves = _leaves(anchor, 12)
    assert _mth(leaves[:8]).hex() == proof["root_hash"]
    ts = proof["sth_timestamp_ms"]
    smaller = _gossip_head(
        log_key, 3, _mth(leaves[:3]).hex(), ts - 3600_000,
        _subproof(3, leaves[:8]))
    larger = _gossip_head(
        log_key, 12, _mth(leaves).hex(), ts + 3600_000,
        _subproof(8, leaves))
    presented = _gossip_head(
        log_key, 8, proof["root_hash"], ts)
    proof["gossip_sths"] = [smaller, larger, presented]
    return proof, trust, log_key, leaves


def test_gossip_unpinned_keeps_owed_pinned_presented_clears():
    _bundles, _index, anchor = _anchor()
    proof, trust, _key, _leaves12 = _gossip_proof(anchor)
    verdict = verify_external_proof(
        anchor, proof, trust, now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict
    assert verdict["gossip_status"] == "checked_unpinned"
    assert verdict["gossip_count"] == 3
    # Curated gossip never discharges split-view.
    assert "external_proof_log_gossip_unpinned_owed" \
        in verdict["owed"]
    assert "external_proof_log_split_view_owed" \
        in verdict["owed"]
    # Operator pin of the presented head discharges.
    pinned = {**trust, "transparency_gossip_pin": {
        "tree_size": proof["tree_size"],
        "root_hash": proof["root_hash"]},
        "transparency_gossip_required": True}
    verdict = verify_external_proof(
        anchor, proof, pinned, now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict
    assert verdict["gossip_status"] == "checked_pinned"
    assert "external_proof_log_split_view_owed" \
        not in verdict["owed"]
    assert "external_proof_log_gossip_unpinned_owed" \
        not in verdict["owed"]
    # Pin of a larger gossip head does not discharge:
    # only the presented head itself does.
    larger_pin = {**trust, "transparency_gossip_pin": {
        "tree_size": 12,
        "root_hash": proof["gossip_sths"][1]["root_hash"]}}
    verdict = verify_external_proof(
        anchor, proof, larger_pin, now=VERIFY_NOW)
    assert "external_proof_gossip_pin_mismatch" \
        in verdict["findings"]
    # Required gossip absent blocks; legacy shape has
    # no gossip keys.
    bare, bare_trust, _k = _transparency(anchor)
    legacy = verify_external_proof(
        anchor, bare, bare_trust, now=VERIFY_NOW)
    assert "gossip_status" not in legacy
    verdict = verify_external_proof(
        anchor, bare,
        {**bare_trust, "transparency_gossip_required": True},
        now=VERIFY_NOW)
    assert "external_proof_gossip_required_missing" \
        in verdict["findings"]


def test_gossip_split_view_and_bad_evidence_block():
    _bundles, _index, anchor = _anchor()
    proof, trust, log_key, leaves = _gossip_proof(anchor)
    ts = proof["sth_timestamp_ms"]
    # Same size, different root, both log-signed:
    # equivocation proof blocks, no voting.
    fork_root = hashlib.sha256(b"fork").hexdigest()
    forked = copy.deepcopy(proof)
    forked["gossip_sths"].append(
        _gossip_head(log_key, 8, fork_root, ts))
    verdict = verify_external_proof(
        anchor, forked, trust, now=VERIFY_NOW)
    assert verdict["verified"] is False
    assert "external_proof_log_split_view_detected" \
        in verdict["findings"]
    # Missing consistency path for smaller head blocks.
    missing = copy.deepcopy(proof)
    del missing["gossip_sths"][0]["consistency_path"]
    verdict = verify_external_proof(
        anchor, missing, trust, now=VERIFY_NOW)
    assert "external_proof_gossip_consistency_missing" \
        in verdict["findings"]
    # Tampered larger-head path blocks.
    tampered = copy.deepcopy(proof)
    tampered["gossip_sths"][1]["consistency_path"][0] = \
        "0" * 64
    verdict = verify_external_proof(
        anchor, tampered, trust, now=VERIFY_NOW)
    assert "external_proof_gossip_root_mismatch" \
        in verdict["findings"]
    # Witness theatre: extra witness field refuses.
    theatre = copy.deepcopy(proof)
    theatre["gossip_sths"][0]["witness"] = "someone"
    verdict = verify_external_proof(
        anchor, theatre, trust, now=VERIFY_NOW)
    assert "external_proof_gossip_malformed" \
        in verdict["findings"]
    # New findings rotation-classified.
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            rotation_finding_class)
    for finding in (
            "external_proof_log_split_view_detected",
            "external_proof_crl_archive_sequence_gap",
            "external_proof_crl_archive_pin_mismatch",
            "external_proof_gossip_consistency_missing"):
        assert rotation_finding_class(finding) is not None
