"""Witness42: epoch chain value, receipt
domain/stamp order, migration/domain stamp
order, segment union vs entries, seen name
shape, bloom popcount vs count, log entries
vs witness value, attestation vs weakened
coherence trust naming on every return;
incoherent name incoherent, junk/absent
missing, junk/blocked void."""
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
    "repair_epoch_chain_value_coherence_trust",
    "receipt_domain_stamp_order_coherence_"
    "trust",
    "witness_migration_domain_stamp_order_"
    "coherence_trust",
    "segment_name_hashes_union_entries_"
    "coherence_trust",
    "seen_name_hashes_shape_coherence_trust",
    "segment_bloom_popcount_count_coherence_"
    "trust",
    "append_log_entries_witness_value_"
    "coherence_trust",
    "ancestor_attestation_weakened_"
    "coherence_trust")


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


def _seg(st, upto=1, count=1, commit="d" * 64,
         union=None, entries=None, bloom=None):
    seg = {"upto_seq": upto, "head": st["head"],
           "count": count, "name_hashes": union,
           "commit": commit}
    if entries is not None:
        seg["heads"] = [st["head"]] * count
        seg["entries"] = entries
    if bloom is not None:
        seg["heads"] = [st["head"]] * count
        seg["entries"] = entries or []
        seg["txid_bloom"] = bloom
    return seg


def _check(pre, post, st, trusts=TRUSTS):
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in trusts:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    return info


def test_coherence42_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence42_genuine_configured(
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


def test_coherence42_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence42_genuine_pruned(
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


def test_coherence42_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    seq = st["seq"]
    nh = journal.name_hashes(["a.json"])
    entry = {"txid_sha256": "1" * 64,
             "name_hashes": nh}
    bloom_full = "f" * (journal._BLOOM_BITS // 4)
    cases = (
        ({"repair_chain": "genesis_or_epoch_base",
          "bloom_repair_receipts": 1}, TRUSTS[0]),
        ({"repair_chain":
          "recomputed_current_epoch",
          "repair_count": 1,
          "repair_capacity_remaining": 320},
         TRUSTS[0]),
        ({"repair_epoch": 2,
          "repair_chain":
          "recomputed_current_epoch",
          "repair_count": 0,
          "repair_capacity_remaining": 319},
         TRUSTS[0]),
        ({"append_receipt":
          "configured_current_keyed",
          "append_receipt_domain":
          "unconfigured_named_owed",
          "append_receipt_at_seq": None},
         TRUSTS[1]),
        ({"append_receipt_at_seq": seq + 1},
         TRUSTS[1]),
        ({"append_receipt_domain":
          "unconfigured_after_seen_named"},
         TRUSTS[1]),
        ({"append_receipt_at_seq": 1}, TRUSTS[1]),
        ({"append_witness_migration_at_seq":
          seq + 1}, TRUSTS[2]),
        ({"append_witness_migration_at_seq": 1},
         TRUSTS[2]),
        ({"append_witness_domain_at_seq":
          seq + 1}, TRUSTS[2]),
        ({"pruned_segments": [_seg(
            st, union=journal.name_hashes(
                ["b.json"]), entries=[entry])]},
         TRUSTS[3]),
        ({"pruned_segments": [_seg(
            st, union=nh, entries=[
                {"txid_sha256": "1" * 64,
                 "name_hashes": None}])]},
         TRUSTS[3]),
        ({"pruned_segments": [_seg(
            st, union=["z" * 64])]}, TRUSTS[3]),
        ({"seen_name_hashes":
          st["seen_name_hashes"][:-1]}, TRUSTS[4]),
        ({"seen_name_hashes":
          [["z" * 64]] + st["seen_name_hashes"][1:]},
         TRUSTS[4]),
        ({"seen_name_hashes":
          [nh + nh] + st["seen_name_hashes"][1:]},
         TRUSTS[4]),
        ({"pruned_segments": [_seg(
            st, entries=[entry],
            bloom=bloom_full)]}, TRUSTS[5]),
        ({"pruned_segments": [_seg(
            st, entries=[entry],
            bloom="0" * (journal._BLOOM_BITS
                         // 4))]}, TRUSTS[5]),
        ({"append_witness_log_entries": 3},
         TRUSTS[6]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_log_entries": None},
         TRUSTS[6]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_log_entries": 0},
         TRUSTS[6]),
        ({"ancestor_placement_attestation":
          "operator_attested_labels_not_"
          "restore_domain_proof"}, TRUSTS[7]),
        ({"ancestor_placement_attestation":
          "serial_unavailable_attested_only_"
          "not_restore_domain_proof",
          "restore_ancestor_placement":
          "earned_separate_mount_domain",
          "ancestor_placement_weakened_at_seq": 1},
         TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence42_producer_shapes(tmp_path):
    # Producer-coherent combos stay coherent:
    # legacy epoch>0, recomputed consumed
    # capacity, blocked after-seen receipt
    # stamp, migration/domain stamp either
    # order, exact segment union, owed union,
    # legacy seen names, merged bloom bound,
    # blocked truncated log, attested earned.
    pre, post, st, _tx = _setup(tmp_path)
    nh = journal.name_hashes(["a.json"])
    entry = {"txid_sha256": "1" * 64,
             "name_hashes": nh}
    for edit in (
            {"repair_epoch": 3,
             "repair_chain":
             "legacy_base_unverified_named",
             "repair_count": 0,
             "bloom_repair_receipts": 2},
            {"repair_epoch": 1,
             "repair_chain":
             "recomputed_current_epoch",
             "repair_count": 1,
             "repair_capacity_remaining": 319,
             "bloom_repair_receipts": 0},
            {"append_receipt": "configured_blocked",
             "append_receipt_domain":
             "unconfigured_after_seen_named",
             "append_receipt_at_seq": 1},
            {"append_witness":
             "configured_current_keyed",
             "append_witness_migration_at_seq": 2,
             "append_witness_domain_at_seq": 1,
             "append_witness_log_entries": 3,
             "append_witness_checkpoint_entries":
             3},
            {"append_witness":
             "unconfigured_after_seen_named",
             "append_witness_migration_at_seq": 2,
             "append_witness_domain_at_seq": 0},
            {"pruned_segments": [_seg(
                st, union=nh, entries=[entry])]},
            {"pruned_segments": [_seg(
                st, union=None, entries=[
                    {"txid_sha256": "1" * 64,
                     "name_hashes": None}])]},
            {"seen_name_hashes":
             [None] * len(st["seen_txids"])},
            {"pruned_segments": [_seg(
                st, upto=2, count=2,
                entries=[entry, entry],
                bloom="f" * 2 + "0" * (
                    journal._BLOOM_BITS // 4 - 2))]},
            {"append_witness": "configured_blocked",
             "append_witness_log_entries": 1,
             "append_witness_checkpoint_entries":
             5},
            {"ancestor_placement_attestation":
             "operator_attested_labels_not_"
             "restore_domain_proof",
             "restore_ancestor_placement":
             "earned_separate_mount_domain"},
            {"append_receipt":
             "configured_current_keyed",
             "append_receipt_domain":
             "disclosure_same_tree_"
             "named_not_proof",
             "append_receipt_at_seq": 0},
            {"append_witness":
             "configured_migration_unverified",
             "append_witness_migration_at_seq": 0,
             "append_witness_log_entries": None,
             "append_witness_checkpoint_entries":
             6},
            {"ancestor_placement_attestation":
             "operator_attested_labels_not_"
             "restore_domain_proof",
             "restore_ancestor_placement":
             "earned_separate_mount_domain",
             "ancestor_placement_at_seq": 3,
             "ancestor_placement_weakened_at_seq":
             1}):
        _check(pre, post, _forge(st, **edit))


def test_coherence42_junk_absent_blocked(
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
    for k in ("repair_epoch", "append_receipt",
              "append_witness", "pruned_segments",
              "seen_name_hashes",
              "append_witness_log_entries",
              "ancestor_placement_attestation"):
        fake.pop(k, None)
    # pruned_segments feeds two trusts; both
    # missing, every trust missing here.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(fake), keyed=False,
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


def test_coherence42_keyed_and_early(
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


def test_coherence42_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("repair_chain", "append_receipt",
                  "append_witness",
                  "ancestor_placement_attestation",
                  "restore_ancestor_placement"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    for edit in (
            {"pruned_segments": [Boom("x")]},
            {"pruned_segments": [
                {"name_hashes": Boom("x"),
                 "entries": Boom("y"),
                 "txid_bloom": Boom("z"),
                 "count": 1}]},
            {"seen_name_hashes": [Boom("x")]}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k], (edit, k)


def test_coherence42_legacy_seq0_genesis(
        tmp_path, monkeypatch):
    d = tmp_path / "g1" / "pub"
    d.mkdir(parents=True)
    (d / journal.STATE_NAME).write_text(json.dumps(
        {"schema": "publish-journal-state/1",
         "dir_id": "ab" * 16, "seen": []}))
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
