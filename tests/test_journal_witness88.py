"""Witness88 coherence trusts."""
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
    "checkpoint_receipt_seq_"
    "conjunction_coherence_trust",
    "receipt_chain_head_lag_window_"
    "conjunction_coherence_trust",
    "replay_witness_value_"
    "conjunction_coherence_trust",
    "windows_trio_receipt_"
    "conjunction_coherence_trust",
    "legacy_loc_pre7_tombstone_"
    "conjunction_coherence_trust",
    "repair_receipts_capacity_count_"
    "conjunction_coherence_trust",
    "ancestor_stamps_placement_"
    "conjunction_coherence_trust",
    "migration_stamps_witness_"
    "conjunction_coherence_trust")
FIELDS = (
    "append_witness",
    "append_witness_checkpoint_entries",
    "append_witness_log_entries",
    "append_witness_checkpoint_exact",
    "append_receipt", "append_receipt_chain",
    "append_receipt_head_hash",
    "append_receipt_anchored_lag",
    "append_receipt_writes",
    "append_receipt_writes_anchored",
    "append_receipt_migration_window",
    "coordinated_snapshot_replay",
    "identical_copy_window", "post_final_window",
    "receipt_rollback_window",
    "legacy_prefix_bound_entries", "legacy_loc",
    "pre7_rotation_due",
    "pre7_pruned_tombstone_keys",
    "pruned_segments", "repair_count",
    "bloom_repair_receipts",
    "repair_capacity_remaining", "repair_chain",
    "restore_ancestor_placement",
    "ancestor_placement_attestation",
    "ancestor_placement_at_seq",
    "ancestor_placement_weakened_at_seq",
    "restore_scope", "restore_scope_bound",
    "witness_migration_at_seq",
    "append_witness_migration_at_seq",
    "append_witness_domain_at_seq",
    "state_auth", "blocked", "seq")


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



def test_coherence88_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence88_genuine_configured(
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


def test_coherence88_genuine_configured_shapes(
        tmp_path, monkeypatch):
    # Configured genesis, migration wiring before the
    # anchoring publish, receipt unwired after seen:
    # genuine producer shapes (breaker witness88).
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    def _wire(base):
        log = base / "b" / "append.log"
        log.parent.mkdir(parents=True)
        os.chmod(log.parent, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
            str(log))
        rec = base / "c" / "receipts"
        rec.mkdir(parents=True)
        os.chmod(rec, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
            str(rec) + "/")
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1, "publish_head": "b" * 64}
    base = tmp_path / "cg"
    d = base / "a" / "pub"
    d.mkdir(parents=True)
    _wire(base)
    _check(pre, post, journal.anchor_status(d))
    base = tmp_path / "mig"
    d = base / "a" / "pub"
    d.mkdir(parents=True)
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH")
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("b.json", b"v2")])
    _wire(base)
    _check(pre, post, journal.anchor_status(d))
    base = tmp_path / "unwired"
    d = base / "a" / "pub"
    d.mkdir(parents=True)
    _wire(base)
    for i in range(3):
        journal.publish_files(d, [(f"f{i}.json", b"v")])
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH")
    _check(pre, post, journal.anchor_status(d))


def test_coherence88_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence88_genuine_pruned(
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


def test_coherence88_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"append_witness_checkpoint_entries": 99},
        {"append_receipt_chain": "x"},
        {"coordinated_snapshot_replay": "closed"},
        {"identical_copy_window": "closed"},
        {"legacy_loc": "prefix_only"},
        {"bloom_repair_receipts": 5},
        {"ancestor_placement_weakened_at_seq": 1},
        {"witness_migration_at_seq": 1,
         "append_witness_migration_at_seq": 2},
        {"append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed"},
        {"repair_capacity_remaining": 999})
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)


def test_coherence88_junk_absent_blocked(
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


def test_coherence88_keyed_and_early(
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


def test_coherence88_evil_eq(tmp_path):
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
