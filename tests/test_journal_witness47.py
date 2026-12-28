"""Witness47: repair-head txid distinct,
migration stamp positive, behind log/
checkpoint, receipt pairing, earned
domain/placement, post-migration scope
and genesis witness conjunctions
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
    "witness_current_log_checkpoint_"
    "positive_coherence_trust",
    "append_migration_stamp_bound_"
    "coherence_trust",
    "witness_behind_log_checkpoint_"
    "positive_coherence_trust",
    "receipt_behind_migration_"
    "witness_pairing_coherence_trust",
    "earned_domain_configured_"
    "pairing_coherence_trust",
    "placement_earned_conjunction_"
    "coherence_trust",
    "scope_post_migration_"
    "conjunction_coherence_trust",
    "genesis_witness_conjunction_"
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


def _seg(upto=1, count=1, commit="d" * 64,
         head="e" * 64, heads=None, entries=None,
         name_hashes=None):
    seg = {"upto_seq": upto, "head": head,
           "count": count,
           "name_hashes": name_hashes,
           "commit": commit}
    if heads is not None:
        seg["heads"] = heads
    if entries is not None:
        seg["heads"] = heads or [head] * count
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


def test_coherence47_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence47_genuine_configured(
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


def test_coherence47_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence47_genuine_pruned(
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


def test_coherence47_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    earned_dom = (
        "earned_separate_mount_domain_"
        "attested_not_restore_domain_proof")
    cases = (
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_log_entries": 0,
          "append_witness_checkpoint_entries": 0},
         TRUSTS[0]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_log_entries": 2,
          "append_witness_checkpoint_entries": 3},
         TRUSTS[0]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_log_entries": 3,
          "append_witness_checkpoint_entries": 2,
          "append_witness_checkpoint_exact": True},
         TRUSTS[0]),
        ({"append_witness_migration_at_seq": 99},
         TRUSTS[1]),
        ({"append_witness":
          "configured_behind_heal_owed",
          "append_witness_log_entries": 0,
          "append_witness_checkpoint_entries": 0},
         TRUSTS[2]),
        ({"append_witness":
          "configured_behind_heal_owed",
          "append_witness_log_entries": 2,
          "append_witness_checkpoint_entries": 3},
         TRUSTS[2]),
        ({"append_receipt":
          "configured_behind_heal_owed"},
         TRUSTS[3]),
        ({"append_receipt":
          "configured_migration_unverified",
          "append_witness":
          "unconfigured_named_owed"},
         TRUSTS[3]),
        ({"append_witness_domain": earned_dom},
         TRUSTS[4]),
        ({"append_receipt_domain": earned_dom},
         TRUSTS[4]),
        ({"restore_ancestor_placement":
          "earned_separate_mount_domain"},
         TRUSTS[5]),
        ({"restore_scope":
          "witness_external_post_migration"},
         TRUSTS[6]),
        ({"append_witness":
          "configured_genesis_unverified"},
         TRUSTS[7]),
        ({"append_witness":
          "configured_genesis_unverified",
          "seq": 0,
          "legacy_prefix_bound_entries": 1},
         TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence47_producer_shapes(tmp_path):
    # Retained migration stamp, behind with
    # checkpoint inside log, earned domain
    # beside configured witness/receipt and
    # genesis witness at seq0 stay coherent.
    pre, post, st, _tx = _setup(tmp_path)
    earned_dom = (
        "earned_separate_mount_domain_"
        "attested_not_restore_domain_proof")
    for edit in (
            {"append_witness_migration_at_seq": 0},
            {"append_witness_migration_at_seq": 1},
            {"append_witness":
             "configured_behind_heal_owed",
             "append_witness_log_entries": 3,
             "append_witness_checkpoint_entries": 2,
             "append_receipt":
             "configured_behind_heal_owed"},
            {"append_witness":
             "configured_current_keyed",
             "append_witness_log_entries": 2,
             "append_witness_checkpoint_entries": 2,
             "append_witness_checkpoint_exact": True,
             "append_witness_domain": earned_dom,
             "append_receipt":
             "configured_current_keyed",
             "append_receipt_domain": earned_dom}):
        _check(pre, post, _forge(st, **edit))


def test_coherence47_junk_absent_blocked(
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
    for k in ("repair_head", "seen_txids",
              "pruned_segments", "seq",
              "append_witness_migration_at_seq",
              "append_witness",
              "append_witness_log_entries",
              "append_witness_checkpoint_entries",
              "append_receipt",
              "append_witness_domain",
              "append_receipt_domain",
              "restore_ancestor_placement",
              "restore_scope",
              "witness_migration_at_seq",
              "anchor_mode",
              "append_witness_checkpoint_exact"):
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


def test_coherence47_keyed_and_early(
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


def test_coherence47_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("repair_head",
                  "append_witness",
                  "append_receipt",
                  "append_witness_domain",
                  "append_receipt_domain",
                  "restore_ancestor_placement",
                  "restore_scope", "anchor_mode",
              "append_witness_checkpoint_exact"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    for edit in (
            {"seen_txids": [Boom("x")]},
            {"pruned_segments": [Boom("x")]},
            {"seq": Boom("x")},
            {"append_witness_migration_at_seq":
             Boom("x")},
            {"append_witness_log_entries":
             Boom("x")},
            {"witness_migration_at_seq":
             Boom("x")}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k], (edit, k)


def test_coherence47_legacy_seq0_genesis(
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
