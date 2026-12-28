"""Witness44: head name hashes distinct,
segment heads/commit distinct, checkpoint
exact log/tail, behind/genesis receipt
writes log, legacy bound checkpoint/
witness, generation/epoch-anchor hash
distinct, alarms duplicate epoch coherence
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
    "head_name_hashes_distinct_coherence_trust",
    "segment_heads_commit_distinct_coherence_"
    "trust",
    "checkpoint_exact_log_tail_coherence_"
    "trust",
    "receipt_writes_behind_genesis_log_"
    "coherence_trust",
    "legacy_bound_checkpoint_witness_"
    "coherence_trust",
    "generation_hash_distinct_coherence_trust",
    "epoch_anchor_hash_distinct_coherence_"
    "trust",
    "alarms_duplicate_epoch_coherence_trust")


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
         head=None, heads=None, entries=None):
    seg = {"upto_seq": upto,
           "head": head or "e" * 64,
           "count": count, "name_hashes": None,
           "commit": commit}
    if heads is not None:
        seg["heads"] = heads
    if entries is not None:
        seg["heads"] = heads or ["e" * 64] * count
        seg["entries"] = entries
    return seg


def _check(pre, post, st, trusts=TRUSTS):
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in trusts:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    return info


def test_coherence44_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence44_genuine_configured(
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
    assert st["append_witness_checkpoint_exact"]


def test_coherence44_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence44_genuine_pruned(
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


def test_coherence44_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    seq = st["seq"]
    nh = journal.name_hashes(["a.json"])
    entry = {"txid_sha256": "1" * 64,
             "name_hashes": nh}
    cases = (
        ({"head": nh[0]}, TRUSTS[0]),
        ({"repair_head": nh[0]}, TRUSTS[0]),
        ({"pruned_segments": [_seg(
            st, head="e" * 64, count=2,
            heads=["e" * 64, "e" * 64])]},
         TRUSTS[1]),
        ({"pruned_segments": [
            _seg(st),
            _seg(st, upto=2, commit="c" * 64,
                 head="e" * 64)]}, TRUSTS[1]),
        ({"pruned_segments": [_seg(
            st, commit="e" * 64)]}, TRUSTS[1]),
        ({"pruned_segments": [
            _seg(st),
            _seg(st, upto=2, commit="d" * 64,
                 head="f" * 64)]}, TRUSTS[1]),
        ({"pruned_segments": [_seg(
            st, entries=[{
                "txid_sha256": "e" * 64,
                "name_hashes": nh}])]},
         TRUSTS[1]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_checkpoint_entries": 3,
          "append_witness_log_entries": 5,
          "append_witness_checkpoint_exact": True,
          "append_witness_checkpoint_tail":
          "8" * 64}, TRUSTS[2]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_checkpoint_entries": 5,
          "append_witness_log_entries": 5,
          "append_witness_checkpoint_exact": False,
          "append_witness_checkpoint_tail":
          "8" * 64}, TRUSTS[2]),
        ({"append_witness":
          "unconfigured_named_owed",
          "append_witness_checkpoint_exact": True,
          "append_witness_checkpoint_entries": 5,
          "append_witness_log_entries": 5,
          "append_witness_checkpoint_tail":
          "8" * 64}, TRUSTS[2]),
        ({"append_witness":
          "configured_behind_heal_owed",
          "append_receipt_writes": seq + 1,
          "append_witness_log_entries": 1,
          "append_witness_checkpoint_entries": 1,
          "append_witness_checkpoint_exact": True,
          "append_witness_checkpoint_tail":
          "8" * 64,
          "alarms": st["alarms"] + [
              "append_witness_behind_heal_owed"]},
         TRUSTS[3]),
        ({"append_receipt_writes": 3}, TRUSTS[3]),
        ({"append_witness":
          "configured_current_keyed",
          "legacy_prefix_bound_entries": 999999,
          "append_witness_checkpoint_entries": 5,
          "append_witness_log_entries": 5,
          "append_witness_checkpoint_exact": True,
          "append_witness_checkpoint_tail":
          "8" * 64}, TRUSTS[4]),
        ({"legacy_prefix_bound_entries": 2},
         TRUSTS[4]),
        ({"status_generation": st["head"]},
         TRUSTS[5]),
        ({"seen_txids": [st["status_generation"]]
          + st["seen_txids"][1:]}, TRUSTS[5]),
        ({"repair_epoch": 1,
          "repair_epoch_anchor":
          st["status_generation"]}, TRUSTS[6]),
        ({"repair_epoch": 0,
          "repair_epoch_anchor": "7" * 64},
         TRUSTS[6]),
        ({"alarms": st["alarms"] + st["alarms"][:1]},
         TRUSTS[7]),
        ({"alarms": st["alarms"] + [
            "unauthenticated_anchor_fork_named"] * 5},
         TRUSTS[7]))
    for edit, bad in cases:
        fake = _forge(st, **edit)
        if bad in (TRUSTS[5], TRUSTS[6]):
            fake = dict(st, **edit)
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, fake,
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence44_producer_shapes(tmp_path):
    # Producer-coherent combos stay coherent:
    # legacy excess with owed names, distinct
    # segment heads/commit, migration exact,
    # migration retained writes past switched
    # log, bound legacy prefix under
    # checkpoint, epoch anchor distinct,
    # per-anchor epoch alarm repeats.
    pre, post, st, _tx = _setup(tmp_path)
    seq = st["seq"]
    nh = journal.name_hashes(["a.json"])
    entry = {"txid_sha256": "1" * 64,
             "name_hashes": nh}
    for edit in (
            {"seen_txids": st["seen_txids"]
             + ["9" * 64],
             "seen_name_hashes":
             st["seen_name_hashes"] + [None]},
            {"pruned_segments": [_seg(
                st, entries=[entry])],
             "seen_txids": st["seen_txids"][:-1],
             "seen_name_hashes":
             st["seen_name_hashes"][:-1]},
            {"append_witness":
             "configured_migration_unverified",
             "append_witness_checkpoint_entries": 5,
             "append_witness_log_entries": 5,
             "append_witness_checkpoint_exact": True,
             "append_witness_checkpoint_tail":
             "8" * 64,
             "append_receipt":
             "configured_current_keyed",
             "append_receipt_writes": seq + 1,
             "legacy_prefix_bound_entries": 2,
             "alarms": st["alarms"] + [
                 "append_witness_migration_"
                 "unverified"]},
            {"append_witness":
             "configured_migration_unverified",
             "append_witness_checkpoint_entries": 0,
             "append_witness_log_entries": 5,
             "append_witness_checkpoint_exact": False,
             "append_witness_checkpoint_tail": None,
             "legacy_prefix_bound_entries": 2,
             "alarms": st["alarms"] + [
                 "append_witness_migration_"
                 "unverified"]},
            {"append_witness":
             "configured_behind_heal_owed",
             "append_receipt_writes": seq,
             "append_witness_log_entries": seq,
             "append_witness_checkpoint_entries": seq,
             "append_witness_checkpoint_exact": True,
             "append_witness_checkpoint_tail":
             "8" * 64,
             "legacy_prefix_bound_entries": 2,
             "alarms": st["alarms"] + [
                 "append_witness_behind_heal_owed"]},
            {"repair_epoch": 1,
             "repair_epoch_anchor": "7" * 64},
            {"alarms": st["alarms"] + [
                "unauthenticated_anchor_fork_named",
                "unauthenticated_anchor_fork_named",
                "pre_rotation_predecessor_verified"]}):
        _check(pre, post, _forge(st, **edit))


def test_coherence44_junk_absent_blocked(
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
    for k in ("seen_name_hashes",
              "pruned_segments",
              "append_witness_checkpoint_exact",
              "append_receipt_writes",
              "legacy_prefix_bound_entries",
              "status_generation",
              "repair_epoch_anchor",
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


def test_coherence44_keyed_and_early(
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


def test_coherence44_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("append_witness",
                  "status_generation",
                  "repair_epoch_anchor",
                  "append_witness_checkpoint_tail"):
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
                {"heads": [Boom("y")],
                 "commit": Boom("z"),
                 "head": Boom("w"),
                 "count": 1, "upto_seq": 1}]},
            {"seen_name_hashes": [Boom("x")]},
            {"alarms": [Boom("x"), Boom("x")]}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k], (edit, k)


def test_coherence44_legacy_seq0_genesis(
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
