"""Pinned-witness quorum + whole-CRL monotonicity.

Witness discharge needs a quorum of distinct
operator-pinned keys cosigning the exact presented
head; whole-CRL scope judges every serial, not only
the path certificate.
"""
import base64
import copy
import hashlib
from datetime import timedelta

from goldenswing.execution.terminal_external_proof import (
    verify_external_proof, witness_cosignature_payload)
from test_terminal_crl_archive_gossip import (
    VERIFY_NOW, _archive_proof, _gossip_proof, _pin,
    _sequence)
from test_terminal_external_proof import (
    _EcKey, _anchor, _transparency)
from test_terminal_revocation_consistency import (
    _chain, _crl, _with_crls)
from test_terminal_snapshot_archive import NOW


def _whole_proof(anchor, root, leaf, leaf_key, crls):
    proof = _with_crls(anchor, root, leaf, leaf_key, crls)
    proof["revocation_crl_archive"] = {
        "sequence": True, "whole_crl": True}
    return proof


def test_whole_crl_scope_and_trust_forcing():
    _bundles, _index, anchor = _anchor()
    root, leaf, root_key, leaf_key, pin = _chain()
    trust = {"rfc3161_trust_anchor_fingerprint": pin}
    # Non-path serial 99 persists unchanged: whole scope
    # named, freshness still owed unpinned.
    crls = _sequence(root_key, numbers=(7, 8), entries={
        7: [(99, NOW + timedelta(hours=5), 3, None)],
        8: [(99, NOW + timedelta(hours=5), 3, None)]})
    proof = _whole_proof(anchor, root, leaf, leaf_key, crls)
    verdict = verify_external_proof(
        anchor, proof, trust, now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict
    assert verdict["revocation_archive_scope"] == \
        "whole_crl_entries_strict_no_pruning"
    bounds = verdict["revocation_archive_bounds"]
    assert len(bounds) == 1
    assert bounds[0]["first_crl_number"] == 7
    assert bounds[0]["last_crl_number"] == 8
    assert "external_proof_revocation_freshness_owed" \
        in verdict["owed"]
    # Pinned + whole discharges freshness entirely.
    pinned = {**trust,
              "rfc3161_crl_archive_pins": [_pin(crls[1])],
              "rfc3161_crl_freshness_required": True}
    verdict = verify_external_proof(
        anchor, proof, pinned, now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict
    assert verdict["owed"] == []
    # Trust whole-required forces whole judging even on
    # a path-scope claim (no presenter downgrade): the
    # disappearing non-path entry now blocks.
    vanishing = _sequence(root_key, numbers=(7, 8), entries={
        7: [(99, NOW + timedelta(hours=5), 3, None)]})
    path_proof = _archive_proof(
        anchor, root, leaf, leaf_key, vanishing)
    verdict = verify_external_proof(
        anchor, path_proof, trust, now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict
    assert verdict["revocation_archive_scope"] == \
        "path_certificates"
    verdict = verify_external_proof(
        anchor, path_proof,
        {**trust, "rfc3161_crl_whole_required": True},
        now=VERIFY_NOW)
    assert "external_proof_crl_archive_whole_entry_" \
        "disappeared" in verdict["findings"]
    # Malformed whole claim / requirement block.
    bad = copy.deepcopy(proof)
    bad["revocation_crl_archive"] = {
        "sequence": True, "whole_crl": False}
    verdict = verify_external_proof(
        anchor, bad, trust, now=VERIFY_NOW)
    assert "external_proof_crl_archive_claim_malformed" \
        in verdict["findings"]
    verdict = verify_external_proof(
        anchor, proof,
        {**trust, "rfc3161_crl_whole_required": "yes"},
        now=VERIFY_NOW)
    assert "external_proof_crl_whole_requirement_" \
        "malformed" in verdict["findings"]


def test_whole_crl_mutation_backdated_future_hold():
    _bundles, _index, anchor = _anchor()
    root, leaf, root_key, leaf_key, pin = _chain()
    trust = {"rfc3161_trust_anchor_fingerprint": pin}
    cases = [
        # Non-path entry mutation.
        ({7: [(99, NOW + timedelta(hours=5), 3, None)],
          8: [(99, NOW + timedelta(hours=5, minutes=30), 3, None)]},
         "external_proof_crl_archive_whole_entry_mutated"),
        # Entry appears in #8 revoked before #7 issued:
        # omitted then, or backdated now.
        ({8: [(99, NOW + timedelta(hours=5), 3, None)]},
         "external_proof_crl_archive_whole_entry_backdated"),
        # Entry revoked after its CRL was issued.
        ({7: [(99, NOW + timedelta(hours=5), 3, None)],
          8: [(99, NOW + timedelta(hours=5), 3, None),
              (98, NOW + timedelta(days=40), 3, None)]},
         "external_proof_crl_archive_whole_entry_future"),
    ]
    for entries, finding in cases:
        proof = _whole_proof(
            anchor, root, leaf, leaf_key,
            _sequence(root_key, numbers=(7, 8),
                      entries=entries))
        verdict = verify_external_proof(
            anchor, proof, trust, now=VERIFY_NOW)
        assert verdict["verified"] is False, finding
        assert finding in verdict["findings"], verdict
    # certificateHold release may disappear, whole too.
    proof = _whole_proof(
        anchor, root, leaf, leaf_key,
        _sequence(root_key, numbers=(7, 8), entries={
            7: [(99, NOW + timedelta(hours=5), 6, None)]}))
    verdict = verify_external_proof(
        anchor, proof, trust, now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict


def _witnesses(proof, trust, count=3):
    keys = [_EcKey() for _ in range(count)]
    pins = []
    cosigs = []
    for position, key in enumerate(keys):
        wid = f"witness-{position}"
        pins.append({
            "witness_id": wid,
            "spki_b64": base64.b64encode(
                key.spki).decode(),
            "spki_sha256": hashlib.sha256(
                key.spki).hexdigest()})
        payload = witness_cosignature_payload(
            trust["transparency_log_key_fingerprint"],
            proof["sth_timestamp_ms"], proof["tree_size"],
            proof["root_hash"], wid)
        cosigs.append({
            "witness_id": wid,
            "tree_size": proof["tree_size"],
            "root_hash": proof["root_hash"],
            "sth_timestamp_ms": proof["sth_timestamp_ms"],
            "signature_b64": base64.b64encode(
                key.sign(payload)).decode()})
    return keys, pins, cosigs


def test_witness_quorum_discharges_split_view():
    _bundles, _index, anchor = _anchor()
    proof, trust, _log_key, _leaves = _gossip_proof(anchor)
    _keys, pins, cosigs = _witnesses(proof, trust)
    proof["witness_cosignatures"] = cosigs[:2]
    quorum_trust = {
        **trust, "transparency_witness_pins": pins,
        "transparency_witness_quorum": 2,
        "transparency_witness_required": True}
    verdict = verify_external_proof(
        anchor, proof, quorum_trust, now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict
    assert verdict["witness_status"] == "checked_quorum"
    assert verdict["witness_count"] == 2
    assert verdict["witness_quorum"] == 2
    # Split-view discharged by quorum; gossip itself is
    # still unpinned and stays named owed.
    assert "external_proof_log_split_view_owed" \
        not in verdict["owed"]
    assert "external_proof_log_gossip_unpinned_owed" \
        in verdict["owed"]
    # Below quorum: owed when voluntary, blocks when
    # required.
    proof["witness_cosignatures"] = cosigs[:1]
    verdict = verify_external_proof(
        anchor, proof,
        {**quorum_trust,
         "transparency_witness_required": False},
        now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict
    assert verdict["witness_status"] == \
        "checked_below_quorum"
    assert "external_proof_witness_quorum_owed" \
        in verdict["owed"]
    assert "external_proof_log_split_view_owed" \
        in verdict["owed"]
    verdict = verify_external_proof(
        anchor, proof, quorum_trust, now=VERIFY_NOW)
    assert "external_proof_witness_quorum_not_met" \
        in verdict["findings"]
    # Presenter labels without pinned keys: no discharge.
    verdict = verify_external_proof(
        anchor, proof, trust, now=VERIFY_NOW)
    assert verdict["verified"] is True, verdict
    assert verdict["witness_status"] == \
        "presented_unpinned"
    assert verdict["witness_count"] == 0
    assert "external_proof_witness_unpinned_owed" \
        in verdict["owed"]
    # Legacy shape: no witness keys without inputs.
    bare, bare_trust, _k = _transparency(anchor)
    legacy = verify_external_proof(
        anchor, bare, bare_trust, now=VERIFY_NOW)
    assert "witness_status" not in legacy


def test_witness_theatre_fork_and_pin_abuse_block():
    _bundles, _index, anchor = _anchor()
    proof, trust, _log_key, _leaves = _gossip_proof(anchor)
    keys, pins, cosigs = _witnesses(proof, trust)
    quorum_trust = {
        **trust, "transparency_witness_pins": pins,
        "transparency_witness_quorum": 2}
    # Unknown witness, duplicate conflict, bad signature.
    proof["witness_cosignatures"] = cosigs[:2] + [{
        **cosigs[2], "witness_id": "witness-x"}]
    verdict = verify_external_proof(
        anchor, proof, quorum_trust, now=VERIFY_NOW)
    assert "external_proof_witness_unknown" \
        in verdict["findings"]
    proof["witness_cosignatures"] = cosigs[:2] + [{
        **cosigs[0],
        "signature_b64": cosigs[1]["signature_b64"]}]
    verdict = verify_external_proof(
        anchor, proof, quorum_trust, now=VERIFY_NOW)
    assert "external_proof_witness_duplicate_conflict" \
        in verdict["findings"]
    # Signature over another log_id does not transplant.
    payload = witness_cosignature_payload(
        "0" * 64, proof["sth_timestamp_ms"],
        proof["tree_size"], proof["root_hash"],
        "witness-1")
    proof["witness_cosignatures"] = [cosigs[0], {
        **cosigs[1],
        "signature_b64": base64.b64encode(
            keys[1].sign(payload)).decode()}]
    verdict = verify_external_proof(
        anchor, proof, quorum_trust, now=VERIFY_NOW)
    assert "external_proof_witness_signature_invalid" \
        in verdict["findings"]
    # Cosigned fork: split view detected, no voting.
    fork_root = hashlib.sha256(b"fork").hexdigest()
    payload = witness_cosignature_payload(
        trust["transparency_log_key_fingerprint"],
        proof["sth_timestamp_ms"], proof["tree_size"],
        fork_root, "witness-2")
    proof["witness_cosignatures"] = cosigs[:2] + [{
        "witness_id": "witness-2",
        "tree_size": proof["tree_size"],
        "root_hash": fork_root,
        "sth_timestamp_ms": proof["sth_timestamp_ms"],
        "signature_b64": base64.b64encode(
            keys[2].sign(payload)).decode()}]
    verdict = verify_external_proof(
        anchor, proof, quorum_trust, now=VERIFY_NOW)
    assert "external_proof_log_split_view_detected" \
        in verdict["findings"]
    # Log key pinned as witness, same key under two ids,
    # pins without quorum, quorum without pins: block.
    log_pin = {
        "witness_id": "witness-log",
        "spki_b64": trust["transparency_log_spki_b64"],
        "spki_sha256":
            trust["transparency_log_key_fingerprint"]}
    proof["witness_cosignatures"] = cosigs[:2]
    for bad_trust, finding in (
            ({**trust,
              "transparency_witness_pins": [log_pin],
              "transparency_witness_quorum": 1},
             "external_proof_witness_pin_log_key"),
            ({**trust,
              "transparency_witness_pins":
                  [pins[0], {**pins[0],
                             "witness_id": "witness-dup"}],
              "transparency_witness_quorum": 2},
             "external_proof_witness_pin_malformed"),
            ({**trust, "transparency_witness_pins": pins},
             "external_proof_witness_quorum_missing"),
            ({**trust, "transparency_witness_quorum": 2},
             "external_proof_witness_quorum_malformed"),
            ({**trust,
              "transparency_witness_required": True},
             "external_proof_witness_required_missing")):
        verdict = verify_external_proof(
            anchor, proof, bad_trust, now=VERIFY_NOW)
        assert finding in verdict["findings"], (
            finding, verdict)
    # Quorum must intersect: 1-of-3 disjoint quorums
    # could cosign conflicting heads and both discharge.
    verdict = verify_external_proof(
        anchor, proof,
        {**trust, "transparency_witness_pins": pins,
         "transparency_witness_quorum": 1},
        now=VERIFY_NOW)
    assert "external_proof_witness_quorum_malformed" \
        in verdict["findings"]
    # Cross-kind: witness mandate does not evaporate on
    # an RFC 3161 proof, whole mandate not on transparency.
    root, leaf, root_key, leaf_key, pin = _chain()
    rfc_proof = _with_crls(
        anchor, root, leaf, leaf_key, [_crl(root_key)])
    verdict = verify_external_proof(
        anchor, rfc_proof,
        {"rfc3161_trust_anchor_fingerprint": pin,
         "transparency_witness_required": True},
        now=VERIFY_NOW)
    assert "external_proof_witness_requirement_" \
        "kind_mismatch" in verdict["findings"]
    verdict = verify_external_proof(
        anchor, proof,
        {**trust, "rfc3161_crl_whole_required": True},
        now=VERIFY_NOW)
    assert "external_proof_crl_whole_requirement_" \
        "kind_mismatch" in verdict["findings"]
    # New findings rotation-classified.
    from goldenswing.execution. \
        terminal_health_alert_delivery import (
            rotation_finding_class)
    for finding in (
            "external_proof_witness_quorum_not_met",
            "external_proof_witness_pin_log_key",
            "external_proof_crl_archive_whole_entry_"
            "disappeared",
            "external_proof_crl_whole_requirement_"
            "malformed"):
        assert rotation_finding_class(finding) is not None
