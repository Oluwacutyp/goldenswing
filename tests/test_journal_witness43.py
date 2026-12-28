"""Witness43: seen+pruned seq magnitude,
segment bloom entries exactness, receipt
writes log magnitude, legacy prefix current
log, attestation generation keyed, repair
hashes distinct, checkpoint tail segment
distinct, alarms witness value coherence
trust naming on every return; incoherent
name incoherent, junk/absent missing,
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
VOID = ("not_earned_junk_knob_or_blocked_"
        "named_not_authenticity")
TRUSTS = (
    "seen_pruned_seq_magnitude_coherence_"
    "trust",
    "segment_bloom_entries_exact_coherence_"
    "trust",
    "receipt_writes_log_magnitude_coherence_"
    "trust",
    "legacy_prefix_current_log_coherence_"
    "trust",
    "attestation_generation_keyed_coherence_"
    "trust",
    "repair_hashes_distinct_coherence_trust",
    "checkpoint_tail_segment_coherence_"
    "trust",
    "alarms_witness_value_coherence_trust")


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


def test_coherence43_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence43_genuine_configured(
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


def test_coherence43_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence43_genuine_pruned(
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


def test_coherence43_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    seq = st["seq"]
    nh = journal.name_hashes(["a.json"])
    entry = {"txid_sha256": "1" * 64,
             "name_hashes": nh}
    bloom_exact = journal._bloom_of([entry])
    bloom_extra = (
        "f" + bloom_exact[1:]
        if bloom_exact[0] != "f"
        else "e" + bloom_exact[1:])
    cases = (
        ({"pruned_segments": [_seg(st)]},
         TRUSTS[0]),
        ({"seen_txids": st["seen_txids"]
          + ["9" * 64],
          "pruned_segments": [_seg(st)]},
         TRUSTS[0]),
        ({"pruned_segments": [_seg(
            st, entries=[entry],
            bloom=bloom_extra)]}, TRUSTS[1]),
        ({"pruned_segments": [_seg(
            st, entries=[entry],
            bloom="0" * (journal._BLOOM_BITS
                         // 4))]}, TRUSTS[1]),
        ({"append_witness":
          "configured_current_keyed",
          "append_receipt":
          "configured_current_keyed",
          "append_receipt_writes": seq + 1,
          "append_witness_log_entries": 1},
         TRUSTS[2]),
        ({"append_receipt_writes": 3},
         TRUSTS[2]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_log_entries": 3,
          "legacy_prefix_bound_entries": 3},
         TRUSTS[3]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_log_entries": None},
         TRUSTS[3]),
        ({"ancestor_placement_attestation":
          "operator_attested_labels_not_"
          "restore_domain_proof",
          "restore_ancestor_placement":
          "earned_separate_mount_domain"},
         TRUSTS[4]),
        ({"restore_ancestor_placement":
          "earned_separate_mount_domain",
          "status_generation_auth":
          "hmac-sha256"}, TRUSTS[4]),
        ({"repair_chain_digest":
          st["repair_head"]}, TRUSTS[5]),
        ({"repair_keys_hash": st["head"]},
         TRUSTS[5]),
        ({"repair_head": st["head"]},
         TRUSTS[5]),
        ({"append_witness_checkpoint_tail":
          st["head"],
          "pruned_segments": [_seg(st)]},
         TRUSTS[6]),
        ({"append_witness_checkpoint_tail":
          nh[0]}, TRUSTS[6]),
        ({"alarms": st["alarms"] + [
            "append_witness_migration_"
            "unverified"]}, TRUSTS[7]),
        ({"append_witness":
          "configured_behind_heal_owed"},
         TRUSTS[7]),
        ({"alarms": st["alarms"] + [
            "append_witness_blocked"]},
         TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence43_producer_shapes(tmp_path):
    # Producer-coherent combos stay coherent:
    # legacy seen past seq without segments,
    # exact segment bloom, bloom/entries
    # alone, current receipt writes at log+1,
    # migration retained writes past a
    # switched log, all-legacy migration log,
    # attested earned keyed, none beside
    # weakened disclosure, seq0 shared
    # genesis head, tail beside segments,
    # witness extra alarm exactly once.
    pre, post, st, _tx = _setup(tmp_path)
    seq = st["seq"]
    nh = journal.name_hashes(["a.json"])
    entry = {"txid_sha256": "1" * 64,
             "name_hashes": nh}
    bloom_exact = journal._bloom_of([entry])
    for edit in (
            {"seen_txids": st["seen_txids"]
             + ["9" * 64],
             "seen_name_hashes":
             st["seen_name_hashes"] + [None]},
            {"pruned_segments": [_seg(
                st, entries=[entry],
                bloom=bloom_exact)],
             "seen_txids": st["seen_txids"][:-1],
             "seen_name_hashes":
             st["seen_name_hashes"][:-1]},
            {"pruned_segments": [{
                "upto_seq": 1, "head": st["head"],
                "count": 1, "name_hashes": None,
                "commit": "d" * 64,
                "heads": [st["head"]],
                "txid_bloom": "f" * 2 + "0" * (
                    journal._BLOOM_BITS // 4 - 2)}],
             "seen_txids": st["seen_txids"][:-1],
             "seen_name_hashes":
             st["seen_name_hashes"][:-1]},
            {"append_witness":
             "configured_current_keyed",
             "append_receipt":
             "configured_current_keyed",
             "append_receipt_writes": seq + 1,
             "append_witness_log_entries": seq,
             "legacy_prefix_bound_entries": 2},
            {"append_witness":
             "configured_migration_unverified",
             "append_receipt":
             "configured_current_keyed",
             "append_receipt_writes": seq + 1,
             "append_witness_log_entries": 1,
             "legacy_prefix_bound_entries": 1,
             "alarms": st["alarms"] + [
                 "append_witness_migration_"
                 "unverified"]},
            {"ancestor_placement_attestation":
             "operator_attested_labels_not_"
             "restore_domain_proof",
             "restore_ancestor_placement":
             "earned_separate_mount_domain",
             "status_generation_auth":
             "hmac-sha256"},
            {"ancestor_placement_weakened_"
             "at_seq": 1},
            {"seq": 0,
             "repair_head": st["head"],
             "seen_txids": [],
             "seen_name_hashes": []},
            {"append_witness_checkpoint_tail":
             "8" * 64,
             "pruned_segments": [_seg(st)],
             "seen_txids": st["seen_txids"][:-1],
             "seen_name_hashes":
             st["seen_name_hashes"][:-1]},
            {"append_witness":
             "unconfigured_after_seen_named",
             "alarms": st["alarms"] + [
                 "append_witness_unconfigured_"
                 "after_seen"]},
            {"append_witness":
             "configured_current_"
             "unauthenticated_named",
             "append_witness_log_entries": seq,
             "alarms": st["alarms"] + [
                 "append_witness_"
                 "unauthenticated"]}):
        _check(pre, post, _forge(st, **edit))


def test_coherence43_junk_absent_blocked(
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
    for k in ("seen_txids", "pruned_segments",
              "append_receipt_writes",
              "legacy_prefix_bound_entries",
              "ancestor_placement_attestation",
              "repair_head",
              "append_witness_checkpoint_tail",
              "alarms"):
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


def test_coherence43_keyed_and_early(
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


def test_coherence43_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("append_witness",
                  "append_receipt",
                  "ancestor_placement_attestation",
                  "restore_ancestor_placement",
                  "status_generation_auth",
                  "anchor_mode"):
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
                {"entries": Boom("y"),
                 "txid_bloom": Boom("z"),
                 "count": 1, "upto_seq": 1}]},
            {"seen_name_hashes": [Boom("x")]},
            {"alarms": [Boom("x")]}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k], (edit, k)


def test_coherence43_legacy_seq0_genesis(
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
