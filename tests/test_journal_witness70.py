"""Witness70: repair epoch/count/capacity, repair receipts/epoch/capacity, repair chain/digest/keys/head, witness/append migration stamps, receipt migration window/receipt/anchored, legacy loc/bound entries, bloom estimate/segments/receipts and head/seq/seen conjunction coherence trust naming on every return; incoherent name incoherent, junk/absent missing, junk/blocked void."""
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
    "repair_epoch_count_capacity_"
    "conjunction_coherence_trust",
    "repair_receipts_epoch_capacity_"
    "conjunction_coherence_trust",
    "repair_chain_digest_keys_head_"
    "conjunction_coherence_trust",
    "witness_append_migration_stamps_"
    "conjunction_coherence_trust",
    "receipt_migration_window_receipt_"
    "anchored_conjunction_coherence_trust",
    "legacy_loc_bound_entries_"
    "conjunction_coherence_trust",
    "bloom_estimate_segments_receipts_"
    "conjunction_coherence_trust",
    "head_seq_seen_conjunction_"
    "coherence_trust")
FIELDS = (
    "repair_epoch", "repair_count",
    "repair_capacity_remaining", "repair_chain",
    "bloom_repair_receipts",
    "repair_chain_digest", "repair_keys_hash",
    "repair_head", "witness_migration_at_seq",
    "append_witness_migration_at_seq",
    "append_receipt_migration_window",
    "append_receipt",
    "append_receipt_writes_anchored",
    "legacy_loc",
    "legacy_prefix_bound_entries",
    "append_witness_log_entries",
    "pruned_bloom_fp_estimate",
    "pruned_segments", "head", "seen_txids",
    "seen_name_hashes")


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




def test_coherence70_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence70_genuine_configured(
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


def test_coherence70_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence70_genuine_pruned(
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


def test_coherence70_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"repair_count": 5},
        {"bloom_repair_receipts": 3},
        {"repair_keys_hash": None},
        {"witness_migration_at_seq": 99},
        {"append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed"},
        {"legacy_prefix_bound_entries": 2},
        {"pruned_bloom_fp_estimate": 0.5},
        {"seen_txids": st["seen_txids"][:-1],
         "seen_name_hashes":
         st["seen_name_hashes"][:-1],
         "seq": 1})
    for edit, bad in zip(edits, TRUSTS):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False,
                authenticated=False)
        assert "incoherent" in info[bad], \
            (edit, info[bad], st)
    primaries = (
        "repair_count",
        "bloom_repair_receipts",
        "repair_chain_digest",
        "witness_migration_at_seq",
        "append_receipt_migration_window",
        "legacy_loc",
        "pruned_bloom_fp_estimate",
        "head")
    for field, bad in zip(primaries, TRUSTS):
        for junk in ("junk", "", [], {}):
            _a, _r, info = \
                journal.anchor_record_seq_check(
                    pre, post,
                    _forge(st, **{field: junk}),
                    keyed=False,
                    authenticated=False)
            assert "incoherent" in info[bad], \
                (field, junk, info[bad])


def test_coherence70_producer_shapes(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    seq = st["seq"]
    edits = (
        {"repair_epoch": 2, "repair_count": 0,
         "repair_capacity_remaining": 320,
         "repair_chain": "genesis_or_epoch_base"},
        {"repair_count": 3,
         "repair_capacity_remaining": 317,
         "repair_chain":
         "recomputed_current_epoch",
         "bloom_repair_receipts": 3},
        {"repair_chain":
         "legacy_base_unverified_named",
         "repair_count": 9,
         "repair_capacity_remaining": 320,
         "bloom_repair_receipts": 64},
        {"witness_migration_at_seq": seq,
         "append_witness_migration_at_seq": 1},
        {"append_receipt":
         "configured_current_keyed",
         "append_receipt_writes_anchored": 0,
         "append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed"},
        {"append_receipt":
         "configured_current_keyed",
         "append_receipt_writes_anchored": 2},
        {"legacy_loc":
         "loc_unproven_named_bound_prefix_only",
         "legacy_prefix_bound_entries": 2,
         "append_witness_log_entries": 5},
        {"pruned_segments": [{
            "txid_bloom": "ff", "count": 3,
            "entries": []}],
         "pruned_bloom_fp_estimate": 0.25},
        {"pruned_segments": [{
            "txid_bloom": "ff", "count": 1,
            "entries": ["a" * 64]}],
         "pruned_bloom_fp_estimate": None},
        {"seq": 0, "head": "a" * 64,
         "seen_txids": [], "seen_name_hashes": [],
         "witness_migration_at_seq": 0,
         "append_witness_migration_at_seq": 0,
         "legacy_loc":
         "loc_unproven_named_bound_prefix_only",
         "legacy_prefix_bound_entries": 2,
         "append_witness_log_entries": None},
        {"append_receipt":
         "configured_current_"
         "unauthenticated_named",
         "append_receipt_writes_anchored": 1,
         "append_receipt_migration_window":
         "pre_anchor_migration_receipt_"
         "rollback_named_until_first_"
         "anchored_publish_not_closed"},
        {"seen_txids": [], "seen_name_hashes": []},
        {"pruned_segments": [{
            "txid_bloom": "zz", "count": 3,
            "entries": []}],
         "pruned_bloom_fp_estimate": None})
    for edit in edits:
        _check(pre, post, _forge(st, **edit))


def test_coherence70_junk_absent_blocked(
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


def test_coherence70_keyed_and_early(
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


def test_coherence70_evil_eq(tmp_path):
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
