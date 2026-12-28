"""Witness41: domain stamp vs scope, epoch
anchor vs chain base, seen/pruned vs repair
markers, receipt stamp vs writes, checkpoint
tail distinctness, weakened stamp order,
segment commit chain, head vs repair head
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
    "domain_stamp_scope_coherence_trust",
    "repair_epoch_anchor_chain_base_"
    "coherence_trust",
    "seen_pruned_repair_markers_coherence_"
    "trust",
    "receipt_stamp_writes_coherence_trust",
    "checkpoint_tail_distinct_coherence_"
    "trust",
    "ancestor_weakened_stamp_order_"
    "coherence_trust",
    "pruned_segment_commit_chain_coherence_"
    "trust",
    "head_repair_head_distinct_coherence_"
    "trust")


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


def _seg(st, upto=1, count=1, commit="d" * 64):
    return {"upto_seq": upto, "head": st["head"],
            "count": count, "name_hashes": None,
            "commit": commit}


def test_coherence41_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
        assert "hmac" not in info[k], k


def test_coherence41_genuine_configured(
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


def test_coherence41_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)


def test_coherence41_genuine_pruned(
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
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)


def test_coherence41_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    seq = st["seq"]
    cases = (
        ({"append_witness_domain_at_seq": seq + 1,
          "append_witness":
          "configured_current_keyed",
          "append_witness_domain":
          "disclosure_not_root_separated_"
          "named_not_proof"}, TRUSTS[0]),
        ({"append_witness_domain_at_seq": 1},
         TRUSTS[0]),
        ({"restore_scope": "unknown_unverified"},
         TRUSTS[0]),
        ({"repair_epoch": 0,
          "repair_epoch_anchor": "9" * 64},
         TRUSTS[1]),
        ({"repair_epoch": 0,
          "repair_chain": "genesis_or_epoch_base",
          "repair_count": 3}, TRUSTS[1]),
        ({"repair_epoch": 1,
          "repair_epoch_anchor": None},
         TRUSTS[1]),
        ({"pre7_rotation_due": True}, TRUSTS[2]),
        ({"pre7_pruned_tombstone_keys":
          "underivable_named"}, TRUSTS[2]),
        ({"bloom_repair_receipts": 65}, TRUSTS[2]),
        ({"append_receipt_at_seq": 1}, TRUSTS[3]),
        ({"append_receipt":
          "configured_current_keyed",
          "append_receipt_at_seq": None,
          "append_receipt_writes": 2,
          "append_receipt_writes_anchored": 2,
          "append_receipt_anchored_lag": 0},
         TRUSTS[3]),
        ({"append_receipt":
          "configured_current_keyed",
          "append_receipt_at_seq": seq + 1,
          "append_receipt_writes": 2,
          "append_receipt_writes_anchored": 2,
          "append_receipt_anchored_lag": 0},
         TRUSTS[3]),
        ({"append_receipt":
          "configured_current_keyed",
          "append_receipt_at_seq": 1,
          "append_receipt_writes": 1,
          "append_receipt_writes_anchored": 1,
          "append_receipt_anchored_lag": 2},
         TRUSTS[3]),
        ({"append_witness_checkpoint_entries": 1,
          "append_witness_checkpoint_tail":
          st["head"]}, TRUSTS[4]),
        ({"append_witness_checkpoint_entries": 0,
          "append_witness_checkpoint_tail":
          "8" * 64}, TRUSTS[4]),
        ({"append_witness_checkpoint_entries": 2,
          "append_witness_checkpoint_tail": None},
         TRUSTS[4]),
        ({"ancestor_placement_weakened_at_seq": 1},
         TRUSTS[5]),
        ({"ancestor_placement_at_seq": 3,
          "ancestor_placement_weakened_at_seq": 2},
         TRUSTS[5]),
        ({"ancestor_placement_at_seq": 1,
          "ancestor_placement_weakened_at_seq":
          seq + 1}, TRUSTS[5]),
        ({"pruned_segments": [_seg(st)]},
         TRUSTS[6]),
        ({"pruned_segments": [
            {k: v for k, v in _seg(st).items()
             if k != "commit"}]}, TRUSTS[6]),
        ({"repair_head": st["head"]}, TRUSTS[7]),
        ({"repair_head": st["seen_txids"][0]},
         TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence41_producer_shapes(tmp_path):
    # Producer-coherent combos stay coherent:
    # retained domain stamp beside weakened
    # disclosure, legacy chain epoch0 repairs,
    # rotated epoch base, due+underivable,
    # shared receipt writes excess, retained
    # checkpoint tail, weakened after stamp,
    # recommitted segment, seq0 shared head.
    pre, post, st, _tx = _setup(tmp_path)
    seg = _seg(st)
    seg["commit"] = journal._segment_commit(
        None, seg)
    for edit in (
            {"append_witness":
             "configured_current_keyed",
             "append_witness_domain":
             "disclosure_not_root_separated_"
             "named_not_proof",
             "append_witness_domain_at_seq": 1},
            {"repair_chain":
             "legacy_base_unverified_named",
             "repair_count": 3},
            {"repair_epoch": 2,
             "repair_epoch_anchor": "9" * 64,
             "repair_chain":
             "genesis_or_epoch_base",
             "repair_count": 3},
            {"pre7_rotation_due": True,
             "pre7_pruned_tombstone_keys":
             "underivable_named",
             "pruned_segments": [seg],
             "bloom_repair_receipts": 2},
            {"append_receipt":
             "configured_current_keyed",
             "append_receipt_at_seq": 1,
             "append_receipt_writes": 99,
             "append_receipt_writes_anchored": 2,
             "append_receipt_anchored_lag": 97},
            {"append_witness_checkpoint_entries": 3,
             "append_witness_checkpoint_tail":
             "7" * 64},
            {"ancestor_placement_at_seq": 1,
             "ancestor_placement_weakened_at_seq":
             2},
            {"pruned_segments": [seg]},
            {"restore_scope":
             "unverified_genesis_or_migration"},
            {"repair_epoch": 5,
             "repair_epoch_anchor": "9" * 64,
             "repair_chain":
             "genesis_or_epoch_base",
             "repair_count": 0},
            {"bloom_repair_receipts": 1},
            {"append_receipt":
             "configured_current_keyed",
             "append_receipt_at_seq": 2,
             "append_receipt_writes": None,
             "append_receipt_writes_anchored": 0,
             "append_receipt_anchored_lag": None}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k].startswith(
                "coherent_named_"), \
                (edit, k, info[k])


def test_coherence41_junk_absent_blocked(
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
    for k in ("append_witness_domain_at_seq",
              "repair_epoch", "seen_txids",
              "append_receipt_at_seq",
              "append_witness_checkpoint_tail",
              "ancestor_placement_at_seq",
              "pruned_segments", "repair_head"):
        fake.pop(k, None)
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


def test_coherence41_keyed_and_early(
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


def test_coherence41_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("append_witness_domain",
                  "restore_scope", "repair_chain",
                  "append_receipt",
                  "append_witness_checkpoint_tail",
                  "restore_ancestor_placement",
                  "repair_head"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        _forge(st, pruned_segments=[Boom("x")]),
        keyed=False, authenticated=False)
    for k in TRUSTS:
        assert info[k], k


def test_coherence41_legacy_seq0_genesis(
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
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
