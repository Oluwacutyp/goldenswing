"""Witness68: coordinated replay/append witness, generation auth/window, receipt migration window/receipt, restore scope bound/scope, legacy loc/entries, pre7 tombstone/rotation due, attestation/placement and receipt lag/writes cross-context conjunction coherence trust naming on every return; incoherent name incoherent, junk/absent missing, junk/blocked void."""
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
    "coordinated_snapshot_replay_"
    "append_witness_conjunction_"
    "coherence_trust",
    "status_generation_auth_"
    "window_conjunction_"
    "coherence_trust",
    "append_receipt_migration_"
    "window_receipt_conjunction_"
    "coherence_trust",
    "restore_scope_bound_scope_"
    "conjunction_coherence_trust",
    "legacy_loc_entries_"
    "conjunction_coherence_trust",
    "pre7_tombstone_rotation_due_"
    "conjunction_coherence_trust",
    "ancestor_attestation_"
    "placement_conjunction_"
    "coherence_trust",
    "append_receipt_anchored_lag_"
    "writes_conjunction_"
    "coherence_trust")
FIELDS = (
    "append_witness",
    "coordinated_snapshot_replay",
    "status_generation_auth",
    "status_generation_window",
    "append_receipt_migration_window",
    "append_receipt",
    "append_receipt_writes_anchored",
    "head",
    "restore_scope", "restore_scope_bound",
    "legacy_loc",
    "legacy_prefix_bound_entries",
    "pre7_pruned_tombstone_keys",
    "pre7_rotation_due",
    "ancestor_placement_attestation",
    "restore_ancestor_placement",
    "append_receipt_writes",
    "append_receipt_anchored_lag")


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


def test_coherence68_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence68_genuine_configured(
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


def test_coherence68_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence68_genuine_pruned(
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


def test_coherence68_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"coordinated_snapshot_replay":
         "append_witness_configured_current_"
         "keyed_snapshot_replay_refused"},
        {"status_generation_window":
         "hmac_key_holder_authenticity_"
         "unkeyed_recompute_forgery_named"},
        {"append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed"},
        {"restore_scope_bound":
         "dir_and_parent_only_ancestor_"
         "restore_unprotected"},
        {"legacy_loc":
         "loc_unproven_named_bound_"
         "prefix_only"},
        {"pre7_rotation_due": True},
        {"ancestor_placement_attestation":
         "operator_attested_labels_"
         "not_restore_domain_proof"},
        {"append_receipt_anchored_lag": 0})
    for edit, bad in zip(edits, TRUSTS):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False,
                authenticated=False)
        assert "incoherent" in info[bad], \
            (edit, info[bad], st)
        for k in TRUSTS:
            if k != bad:
                assert info[k].startswith(
                    "coherent_named_"), \
                    (edit, k, info[k])
    primaries = (
        "coordinated_snapshot_replay",
        "status_generation_window",
        "append_receipt_migration_window",
        "restore_scope_bound", "legacy_loc",
        "pre7_rotation_due",
        "ancestor_placement_attestation",
        "append_receipt_anchored_lag")
    for field, bad in zip(primaries, TRUSTS):
        for junk in ("junk", "", None, 0,
                     [], {}):
            if field == \
                    "append_receipt_anchored_lag" \
                    and junk is None:
                continue  # genuine: writes None
            _a, _r, info = \
                journal.anchor_record_seq_check(
                    pre, post,
                    _forge(st, **{field: junk}),
                    keyed=False,
                    authenticated=False)
            assert "incoherent" in info[bad], \
                (field, junk, info[bad])


def test_coherence68_producer_shapes(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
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
        {"append_witness":
         "configured_current_keyed_"
         "shared_writable_named",
         "coordinated_snapshot_replay":
         "named_not_closed_external_"
         "append_only_witness_owed"},
        {"status_generation_auth": "hmac-sha256",
         "status_generation_window":
         "hmac_key_holder_authenticity_"
         "unkeyed_recompute_forgery_named"},
        {"status_generation_auth":
         "junk_key_refused_generation_"
         "never_verifies",
         "status_generation_window":
         "junk_key_blocked_generation_"
         "named_never_verifies"},
        {"append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed",
         "append_receipt":
         "configured_current_keyed"},
        {"append_receipt":
         "configured_current_keyed",
         "append_receipt_writes_anchored": 1},
        {"append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed",
         "head": None},
        {"restore_scope":
         "operator_configured_external",
         "restore_scope_bound":
         "dir_and_parent_only_ancestor_"
         "restore_unprotected"},
        {"restore_scope":
         "witness_external_post_migration",
         "restore_scope_bound":
         "dir_and_parent_only_post_"
         "migration_ancestor_restore_"
         "unprotected"},
        {"restore_scope":
         "unverified_genesis_or_migration",
         "restore_scope_bound":
         "unverified_no_restore_bound"},
        {"restore_scope": "unknown_unverified",
         "restore_scope_bound":
         "none_parent_restore_unprotected"},
        {"legacy_prefix_bound_entries": 3,
         "legacy_loc":
         "loc_unproven_named_bound_"
         "prefix_only"},
        {"pre7_pruned_tombstone_keys":
         "underivable_named",
         "pre7_rotation_due": True},
        {"ancestor_placement_attestation":
         "operator_attested_labels_"
         "not_restore_domain_proof",
         "restore_ancestor_placement":
         "earned_separate_mount_domain"},
        {"ancestor_placement_attestation":
         "serial_unavailable_attested_"
         "only_not_restore_domain_proof",
         "restore_ancestor_placement":
         "earned_separate_mount_domain"},
        {"append_receipt_writes": 5,
         "append_receipt_anchored_lag": 2,
         "append_receipt_writes_anchored": 4},
        {"append_receipt_writes": 5,
         "append_receipt_anchored_lag": 5,
         "append_receipt_writes_anchored": 0},
        {"append_receipt_writes": 5,
         "append_receipt_anchored_lag": 0,
         "append_receipt_writes_anchored": 5})
    for edit in edits:
        _check(pre, post, _forge(st, **edit))


def test_coherence68_junk_absent_blocked(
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


def test_coherence68_keyed_and_early(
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


def test_coherence68_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in FIELDS:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k], (field, k)


def test_coherence68_legacy_seq0_genesis(
        tmp_path, monkeypatch):
    d = tmp_path / "g1" / "pub"
    d.mkdir(parents=True)
    (d / journal.STATE_NAME).write_text(json.dumps(
        {"schema": "publish-journal-state/1",
         "dir_id": "ab" * 16,
         "seen": [{"txid_sha256": "1" * 64,
                   "at": 1},
                  {"txid_sha256": "2" * 64,
                   "at": 2}]}))
    log = tmp_path / "g1b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
        str(log))
    rec = tmp_path / "g1c" / "receipts"
    rec.mkdir(parents=True)
    os.chmod(rec, 0o700)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
        str(rec) + "/")
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)
