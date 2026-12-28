"""Witness33: ancestry/disarm/scope/placement/
require-gate coherence trust naming on every
return; incoherent combinations name
incoherent, unevaluated missing named,
junk/blocked void."""
import copy
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import publish_journal as journal  # noqa: E402

KEY = b"k" * 40
ALLOW = "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_REQUIRE_GATES"
VOID = ("not_earned_junk_knob_or_blocked_"
        "named_not_authenticity")
TRUSTS = (
    "anchor_head_ancestry_seq_coherence_trust",
    "anchor_head_ancestry_head_coherence_trust",
    "restore_scope_disarm_gate_coherence_trust",
    "restore_scope_placement_coherence_trust",
    "ancestor_placement_attestation_"
    "coherence_trust",
    "restore_scope_bound_scope_coherence_trust",
    "require_external_scope_coherence_trust",
    "require_ancestor_placement_coherence_trust")


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)


def _setup(tmp_path, keyed=False, monkeypatch=None,
           extra=5):
    if keyed:
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    d = tmp_path / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    for i in range(extra):
        journal.publish_files(
            d, [(f"{chr(98 + i)}.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return pre, post, st, tx


def _forge(st, **edit):
    fake = dict(st, **edit)
    fake["status_generation"] = hashlib.sha256(
        json.dumps(
            {k: fake[k] for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    return fake


def test_coherence_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), k
    # Ancestry spans record+status; scope
    # relations status-only; disarm/require
    # operator-config composite, never clean.
    assert "record_unauthenticated" in info[
        TRUSTS[0]]
    assert "operator_config" in info[TRUSTS[2]]
    assert "operator_config_gate" in info[TRUSTS[6]]
    assert "hmac" not in info[TRUSTS[3]]


def test_coherence_forged_scope_placement(
        tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    cases = (
        ({"restore_scope": "witness_external",
          "restore_ancestor_placement":
              "none_weak_scope"}, TRUSTS[3]),
        ({"restore_ancestor_placement":
              "earned_separate_mount_domain",
          "ancestor_placement_attestation":
              "operator_attested_labels_not_"
              "restore_domain_proof"}, TRUSTS[3]),
        ({"restore_scope": "witness_external",
          "restore_ancestor_placement":
              "earned_separate_mount_domain",
          "ancestor_placement_attestation":
              "none_or_disclosure_only"}, TRUSTS[4]),
        ({"restore_ancestor_placement":
              "disclosure_only_same_tree"}, TRUSTS[3]),
        ({"restore_scope":
              "unverified_genesis_or_migration",
          "restore_ancestor_placement":
              "none_weak_scope"}, TRUSTS[3]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])
    # Producer-coherent forged combos stay
    # coherent named unkeyed, never dressed.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, restore_scope="witness_external",
            restore_ancestor_placement=
            "disclosure_only_same_tree"),
        keyed=False, authenticated=False)
    assert info[TRUSTS[3]].startswith(
        "coherent_named_unkeyed")
    assert info[TRUSTS[5]].startswith(
        "coherent_named_unkeyed")


def test_coherence_require_gates(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=False,
            authenticated=False,
            require_external_anchor=True)
    assert refusal
    assert "incoherent_named" in info[TRUSTS[6]]
    # Early refusal: ancestry/disarm unevaluated
    # missing named, never coherent.
    for k in TRUSTS[:3]:
        assert "missing_or_junk" in info[k], k
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=False,
            authenticated=False,
            require_ancestor_bound=True)
    assert refusal
    assert "incoherent_named" in info[TRUSTS[7]]
    # Earned placement satisfies the gate
    # relation (other gates still refuse).
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, restore_scope="witness_external",
            restore_ancestor_placement=
            "earned_separate_mount_domain",
            ancestor_placement_attestation=
            "operator_attested_labels_not_"
            "restore_domain_proof"),
        keyed=False, authenticated=False,
        require_ancestor_bound=True)
    assert info[TRUSTS[7]].startswith(
        "coherent_named_operator_config_gate")


def test_coherence_disarm(tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False, require_current=True,
        require_external_anchor=False)
    assert info["restore_scope_disarmed_"
                "explicit"] is True
    assert info[TRUSTS[2]].startswith(
        "coherent_named_operator_config_disarm_"
        "named_")
    # Armed weak scope without disarm refuses
    # before evaluation: missing, never False-
    # coherent.
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=False,
            authenticated=False,
            require_current=True)
    assert refusal
    assert info["restore_scope_disarmed_"
                "explicit"] is None
    assert "missing_or_junk" in info[TRUSTS[2]]


def test_coherence_junk_and_blocked_void(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    for status in ("junk", None):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status)
        assert refusal
        for k in TRUSTS:
            assert info[k], k
            assert info[k] != "hmac_keyed_generation"
        # Fallback values never manufacture
        # scope/placement/attestation/bound
        # coherence from junk status.
        for k in TRUSTS[3:7]:
            assert "missing_or_junk" in info[k], k
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal
    for k in TRUSTS:
        assert info[k] == VOID, k
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN")
    for bad in ("x", "", [], 0):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, blocked=bad),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k] == VOID, (k, bad)


def test_coherence_keyed_hmac(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    assert info["anchor_head_ancestry"] == \
        "verified"
    for k in TRUSTS[:2]:
        assert info[k] == (
            "coherent_named_hmac_keyed_"
            "generation"), k
    for k in TRUSTS[3:6]:
        assert info[k] == (
            "coherent_named_hmac_keyed_"
            "generation"), k
    # Require-gate coherence stays config
    # composite even keyed, never pure hmac.
    assert info[TRUSTS[6]].startswith(
        "coherent_named_operator_config_gate_"
        "named_hmac")


def test_coherence_ancestry_mismatch(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _forge(st, head="b" * 64),
            keyed=False, authenticated=False)
    assert refusal and "ancestry mismatch" in refusal
    assert info["anchor_head_ancestry"] == \
        "unverified"
    # Warning ancestry with coherent seq/head
    # relations named, dimension carried.
    for k in TRUSTS[:2]:
        assert info[k].startswith(
            "coherent_named_unkeyed"), k
    # Sibling-downgraded scope keeps clean
    # placement relation coherent.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, restore_scope=
            "configured_sibling_parent_restore_"
            "unprotected",
            restore_ancestor_placement=
            "disclosure_only_same_tree"),
        keyed=False, authenticated=False)
    assert info[TRUSTS[3]].startswith(
        "coherent_named_")


def test_coherence_breaker_regressions(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)
    # Evil/subclass blocked never crashes, voids.
    class BS(str):
        def __bool__(self):
            raise RuntimeError("boom")
    for bad in (BS("x"), BS("")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, {"blocked": bad})
        for k in TRUSTS:
            assert info[k] == VOID, k
    # Junk placement/attestation in status:
    # attestation coherence missing named,
    # never fallback-coherent.
    fake = copy.deepcopy(st)
    fake["restore_ancestor_placement"] = "clean"
    fake["ancestor_placement_attestation"] = \
        "attested"
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(fake), keyed=False,
        authenticated=False)
    assert "missing_or_junk" in info[TRUSTS[4]]
    # Junk scope: scope relations missing named.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        _forge(st, restore_scope="clean_external"),
        keyed=False, authenticated=False)
    for k in (TRUSTS[3], TRUSTS[5], TRUSTS[6]):
        assert "missing_or_junk" in info[k], k

    # Breaker: junk/absent placement never
    # manufactures scope/require coherence via
    # fallback unverified.
    for bad_place in ("junk_clean", None, 123, []):
        fake = copy.deepcopy(st)
        fake["restore_scope"] = \
            "unverified_genesis_or_migration"
        if bad_place is not None:
            fake["restore_ancestor_placement"] = \
                bad_place
        fake = _forge(fake)
        if bad_place is None:
            fake.pop("restore_ancestor_placement",
                     None)
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, fake,
                keyed=False, authenticated=False)
        assert "missing_or_junk" in info[TRUSTS[3]]
        assert "missing_or_junk" in info[TRUSTS[7]]
    # Breaker: post-migration scope under
    # require-external coherent only past stamp.
    for stamp, want in ((None, "incoherent"),
                        (99, "incoherent"),
                        (1, "coherent")):
        fake = _forge(
            st, restore_scope=
            "witness_external_post_migration",
            restore_ancestor_placement=
            "disclosure_only_same_tree",
            witness_migration_at_seq=stamp)
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, fake, keyed=False,
                authenticated=False,
                require_external_anchor=True)
        assert want in info[TRUSTS[6]], (stamp, info[TRUSTS[6]])
    # Breaker: armed disarm-configured with
    # clean scope: disarm False carries status
    # dimension, never pure config.
    monkeypatch.setenv(ALLOW, "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, restore_scope="witness_external",
            restore_ancestor_placement=
            "disclosure_only_same_tree"),
        keyed=False, authenticated=False,
        require_current=True,
        require_external_anchor=False)
    assert info["restore_scope_disarmed_"
                "explicit"] is False
    assert "operator_config_disarm_named_" in \
        info[TRUSTS[2]]
    monkeypatch.delenv(ALLOW)
    # Breaker: head None at seq > 0 ancestry
    # head coherence incoherent, never coherent.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(st, head=None),
        keyed=False, authenticated=False)
    assert info["anchor_head_ancestry"] == \
        "unverified"
    assert "incoherent_named" in info[TRUSTS[1]]
