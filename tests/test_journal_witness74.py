"""Witness74: checkpoint exact/entries/log, receipt at/head/chain, ancestor placement stamps/attestation, pre7 rotation/tombstone, coordinated snapshot/witness, receipt migration window/writes, restore scope/bound exact and generation/state auth conjunction coherence trust naming on every return; incoherent name incoherent, junk/absent missing, junk/blocked void."""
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
VOID = ("not_earned_junk_knob_or_blocked_"
        "named_not_authenticity")
TRUSTS = (
    "checkpoint_exact_entries_log_"
    "conjunction_coherence_trust",
    "receipt_at_head_chain_"
    "conjunction_coherence_trust",
    "ancestor_placement_stamps_"
    "attestation_conjunction_"
    "coherence_trust",
    "pre7_rotation_tombstone_keys_"
    "conjunction_coherence_trust",
    "coordinated_snapshot_witness_"
    "conjunction_coherence_trust",
    "receipt_migration_window_writes_"
    "conjunction_coherence_trust",
    "restore_scope_bound_exact_"
    "conjunction_coherence_trust",
    "generation_state_auth_"
    "conjunction_coherence_trust")
FIELDS = (
    "append_witness_checkpoint_entries",
    "append_witness_checkpoint_exact",
    "append_witness_log_entries",
    "append_receipt", "append_receipt_at_seq",
    "append_receipt_head_hash",
    "append_receipt_chain",
    "ancestor_placement_at_seq",
    "ancestor_placement_weakened_at_seq",
    "ancestor_placement_attestation",
    "restore_ancestor_placement",
    "pre7_rotation_due",
    "pre7_pruned_tombstone_keys",
    "append_witness",
    "coordinated_snapshot_replay",
    "append_receipt_migration_window",
    "append_receipt_writes_anchored",
    "restore_scope", "restore_scope_bound",
    "status_generation_auth", "state_auth",
    "blocked", "seq")


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)


def _setup(tmp_path, keyed=False, monkeypatch=None,
           configured=False):
    if keyed or configured:
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    if configured:
        log = tmp_path / "b" / "append.log"
        log.parent.mkdir(parents=True)
        os.chmod(log.parent, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
            str(log))
        rec = tmp_path / "c" / "receipts"
        rec.mkdir(parents=True)
        os.chmod(rec, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
            str(rec) + "/")
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    for i in range(5):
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
            {k: fake.get(k) for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    return fake


def _check(pre, post, st, trusts=TRUSTS):
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in trusts:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    return info



def test_coherence74_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence74_genuine_configured(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, monkeypatch=monkeypatch,
        configured=True)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None, refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)


def test_coherence74_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence74_genuine_pruned(
        tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "p" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    st = journal.anchor_status(d)
    assert st["pruned_segments"], st
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence74_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"append_witness_checkpoint_entries": 2,
         "append_witness_log_entries": 3,
         "append_witness_checkpoint_exact": True},
        {"append_receipt_at_seq": 1},
        {"ancestor_placement_attestation":
         "operator_attested_labels_"
         "not_restore_domain_proof"},
        {"pre7_rotation_due": True},
        {"coordinated_snapshot_replay":
         "append_witness_configured_current_"
         "keyed_snapshot_replay_refused"},
        {"append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed"},
        {"restore_scope_bound":
         "dir_and_parent_only_ancestor_"
         "restore_unprotected"},
        {"status_generation_auth":
         "hmac-sha256"})
    for edit, bad in zip(edits, TRUSTS):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False,
                authenticated=False)
        assert "incoherent" in info[bad], \
            (edit, info[bad], st)
    primaries = (
        "append_witness_checkpoint_exact",
        "append_receipt",
        "ancestor_placement_attestation",
        "pre7_rotation_due", "append_witness",
        "append_receipt_migration_window",
        "restore_scope",
        "status_generation_auth")
    for field, bad in zip(primaries, TRUSTS):
        for junk in ("junk", "", [], {}):
            _a, _r, info = \
                journal.anchor_record_seq_check(
                    pre, post,
                    _forge(st, **{field: junk}),
                    keyed=False,
                    authenticated=False)
            assert "incoherent" in info[bad] or \
                "missing_or_junk" in info[bad] or \
                info[bad] == VOID, \
                (field, junk, info[bad])


def test_coherence74_producer_shapes(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"append_witness_checkpoint_entries": 2,
         "append_witness_log_entries": 2,
         "append_witness_checkpoint_exact": True},
        {"append_witness_checkpoint_entries": 2,
         "append_witness_log_entries": 5,
         "append_witness_checkpoint_exact": False},
        {"append_receipt":
         "configured_current_keyed",
         "append_receipt_at_seq": 1,
         "append_receipt_head_hash": "a" * 64,
         "append_receipt_chain": "b" * 64},
        {"append_receipt": "configured_blocked",
         "append_receipt_at_seq": None,
         "append_receipt_head_hash": None,
         "append_receipt_chain":
         "legacy_v1_migration_named"},
        {"ancestor_placement_at_seq": 1,
         "ancestor_placement_weakened_at_seq": 2,
         "restore_ancestor_placement":
         "earned_separate_mount_domain",
         "ancestor_placement_attestation":
         "operator_attested_labels_"
         "not_restore_domain_proof"},
        {"pre7_rotation_due": True,
         "pre7_pruned_tombstone_keys":
         "underivable_named"},
        {"append_witness":
         "configured_current_keyed",
         "coordinated_snapshot_replay":
         "append_witness_configured_current_"
         "keyed_snapshot_replay_refused"},
        {"append_witness":
         "configured_current_"
         "unauthenticated_named",
         "coordinated_snapshot_replay":
         "append_witness_configured_"
         "unauthenticated_named_not_proof"},
        {"append_receipt":
         "configured_migration_unverified",
         "append_receipt_at_seq": 0,
         "append_receipt_head_hash": "a" * 64,
         "append_receipt_chain":
         "legacy_v1_migration_named",
         "append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed",
         "append_receipt_writes_anchored": 0},
        {"restore_scope": "witness_external",
         "restore_scope_bound":
         "dir_and_parent_only_ancestor_"
         "restore_unprotected"},
        {"restore_scope":
         "witness_external_post_migration",
         "restore_scope_bound":
         "dir_and_parent_only_post_migration_"
         "ancestor_restore_unprotected"},
        {"restore_scope":
         "unverified_genesis_or_migration",
         "restore_scope_bound":
         "unverified_no_restore_bound"},
        {"status_generation_auth":
         "hmac-sha256",
         "state_auth": "hmac-sha256"},
        {"append_receipt":
         "configured_migration_unverified",
         "append_receipt_at_seq": None,
         "append_receipt_head_hash": None,
         "append_receipt_chain":
         "unconfigured_named_owed"},
        {"append_receipt":
         "configured_current_"
         "unauthenticated_named",
         "append_receipt_at_seq": 2,
         "append_receipt_head_hash": None,
         "append_receipt_chain":
         "legacy_v1_migration_named"},
        {"status_generation_auth":
         "hmac-sha256", "state_auth": None,
         "seq": 0},
        {"status_generation_auth":
         "hmac-sha256",
         "state_auth":
         "authenticated_unverified_override"},
        {"append_receipt":
         "unconfigured_named_owed",
         "append_receipt_at_seq": None,
         "append_receipt_head_hash": "a" * 64,
         "append_receipt_chain":
         "unconfigured_named_owed"},
        {"ancestor_placement_at_seq": None,
         "ancestor_placement_weakened_at_seq": 2},
        {"append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed",
         "append_receipt":
         "configured_current_keyed",
         "append_receipt_at_seq": 1,
         "append_receipt_head_hash": "a" * 64,
         "append_receipt_chain": "b" * 64,
         "append_receipt_writes_anchored": 3},
        {"append_witness_checkpoint_entries": 3,
         "append_witness_log_entries": 3,
         "append_witness_checkpoint_exact":
         False})
    for edit in edits:
        _check(pre, post, _forge(st, **edit))


def test_coherence74_junk_absent_blocked(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    for status in ("junk", None):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status)
        assert refusal
        for k in TRUSTS:
            assert "missing_or_junk" in info[k], \
                (k, info[k])
    fake = copy.deepcopy(st)
    for k in FIELDS:
        fake.pop(k, None)
    fake = _forge(fake)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "missing_or_junk" in info[k], \
            (k, info[k])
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


def test_coherence74_keyed_and_early(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k] == (
            "coherent_named_hmac_keyed_"
            "generation"), (k, info[k])
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True,
            require_external_anchor=True)
    assert refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])


def test_coherence74_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__

    class BoomBool(int):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = int.__hash__

    for field in FIELDS:
        for junk in (Boom("junk"), BoomBool(1),
                     True):
            _a, _r, info = \
                journal.anchor_record_seq_check(
                    pre, post,
                    _forge(st, **{field: junk}),
                    keyed=False,
                    authenticated=False)
            for k in TRUSTS:
                assert info[k], (field, k)
