"""Witness57: witness migration checkpoint exact, receipt anchored/head dichotomy across current/behind/blocked/owed/migration/genesis cells conjunction coherence trust naming on every return; incoherent name incoherent, junk/absent missing, junk/blocked void."""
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
    "witness_migration_checkpoint_"
    "exact_conjunction_coherence_trust",
    "receipt_current_anchored_head_"
    "conjunction_coherence_trust",
    "receipt_behind_anchored_head_"
    "conjunction_coherence_trust",
    "receipt_blocked_anchored_head_"
    "conjunction_coherence_trust",
    "receipt_owed_unconfigured_"
    "anchored_head_conjunction_"
    "coherence_trust",
    "receipt_owed_after_seen_"
    "anchored_head_conjunction_"
    "coherence_trust",
    "receipt_migration_anchored_"
    "head_conjunction_coherence_trust",
    "witness_genesis_anchored_head_"
    "conjunction_coherence_trust")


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



def test_coherence57_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence57_genuine_configured(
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


def test_coherence57_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence57_genuine_pruned(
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


def test_coherence57_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    cases = (
        ({"append_witness":
          "configured_migration_unverified",
          "append_witness_log_entries": 2,
          "append_witness_checkpoint_entries": 5,
          "append_witness_checkpoint_tail":
          "a" * 64,
          "append_witness_checkpoint_exact":
          True},
         TRUSTS[0]),
        ({"append_receipt":
          "configured_current_keyed",
          "append_receipt_writes": 5,
          "append_receipt_anchored_lag": 0,
          "append_receipt_chain": "a" * 64,
          "append_receipt_writes_anchored": 0,
          "append_receipt_head_hash":
          "b" * 64},
         TRUSTS[1]),
        ({"append_receipt":
          "configured_behind_heal_owed",
          "append_receipt_writes": 5,
          "append_receipt_anchored_lag": 2,
          "append_receipt_chain": "a" * 64,
          "append_receipt_writes_anchored": 3,
          "append_receipt_head_hash": None},
         TRUSTS[2]),
        ({"append_receipt":
          "configured_blocked",
          "append_receipt_writes": None,
          "append_receipt_anchored_lag": None,
          "append_receipt_chain":
          "unconfigured_named_owed",
          "append_receipt_writes_anchored": 0,
          "append_receipt_head_hash":
          "b" * 64},
         TRUSTS[3]),
        ({"append_witness":
          "unconfigured_named_owed",
          "append_receipt":
          "unconfigured_named_owed",
          "append_receipt_writes": None,
          "append_receipt_anchored_lag": None,
          "append_receipt_chain":
          "unconfigured_named_owed",
          "append_receipt_at_seq": None,
          "append_receipt_domain":
          "unconfigured_named_owed",
          "append_receipt_writes_anchored": 3,
          "append_receipt_head_hash": None},
         TRUSTS[4]),
        ({"append_witness":
          "unconfigured_after_seen_named",
          "append_receipt":
          "unconfigured_named_owed",
          "append_receipt_writes": None,
          "append_receipt_anchored_lag": None,
          "append_receipt_chain":
          "unconfigured_named_owed",
          "append_receipt_at_seq": None,
          "append_receipt_domain":
          "unconfigured_named_owed",
          "append_receipt_writes_anchored": 0,
          "append_receipt_head_hash":
          "b" * 64},
         TRUSTS[5]),
        ({"append_receipt":
          "configured_migration_unverified",
          "append_receipt_writes": None,
          "append_receipt_anchored_lag": None,
          "append_receipt_chain":
          "unconfigured_named_owed",
          "append_receipt_writes_anchored": 2,
          "append_receipt_head_hash":
          "b" * 64,
          "append_receipt_at_seq": None},
         TRUSTS[6]),
        ({"append_witness":
          "configured_genesis_unverified",
          "append_receipt":
          "unconfigured_named_owed",
          "append_receipt_writes": None,
          "append_receipt_anchored_lag": None,
          "append_receipt_chain":
          "unconfigured_named_owed",
          "append_receipt_writes_anchored": 0,
          "append_receipt_head_hash":
          "b" * 64,
          "append_receipt_at_seq": None},
         TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence57_producer_shapes(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    for edit in (
            {"append_witness":
             "configured_migration_unverified",
             "append_witness_log_entries": 6,
             "append_witness_checkpoint_entries": 6,
             "append_witness_checkpoint_tail":
             "a" * 64,
             "append_witness_checkpoint_exact":
             True},
            {"append_witness":
             "configured_migration_unverified",
             "append_witness_log_entries": None,
             "append_witness_checkpoint_entries": 0,
             "append_witness_checkpoint_tail":
             None,
             "append_witness_checkpoint_exact":
             False},
            {"append_receipt":
             "configured_current_keyed",
             "append_receipt_writes": 7,
             "append_receipt_anchored_lag": 1,
             "append_receipt_chain": "a" * 64,
             "append_receipt_writes_anchored": 7,
             "append_receipt_head_hash":
             "a" * 64},
            {"append_receipt":
             "configured_behind_heal_owed",
             "append_receipt_writes": None,
             "append_receipt_anchored_lag": None,
             "append_receipt_chain":
             "legacy_v1_migration_named",
             "append_receipt_writes_anchored": 0,
             "append_receipt_head_hash": None},
            {"append_receipt":
             "configured_blocked",
             "append_receipt_writes": None,
             "append_receipt_anchored_lag": None,
             "append_receipt_chain":
             "unconfigured_named_owed",
             "append_receipt_writes_anchored": 3,
             "append_receipt_head_hash":
             "b" * 64},
            {"append_witness":
             "unconfigured_after_seen_named",
             "append_receipt":
             "unconfigured_named_owed",
             "append_receipt_writes": None,
             "append_receipt_anchored_lag": None,
             "append_receipt_chain":
             "unconfigured_named_owed",
             "append_receipt_at_seq": None,
             "append_receipt_domain":
             "unconfigured_named_owed",
             "append_receipt_writes_anchored": 3,
             "append_receipt_head_hash":
             "b" * 64},
            {"append_witness":
             "configured_genesis_unverified",
             "append_receipt":
             "configured_migration_unverified",
             "append_receipt_writes": None,
             "append_receipt_anchored_lag": None,
             "append_receipt_chain":
             "unconfigured_named_owed",
             "append_receipt_writes_anchored": 0,
             "append_receipt_head_hash": None,
             "append_receipt_at_seq": None}):
        _check(pre, post, _forge(st, **edit))


def test_coherence57_junk_absent_blocked(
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
    for k in ("append_witness",
              "append_receipt",
              "append_receipt_writes",
              "append_witness_checkpoint_tail"):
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


def test_coherence57_keyed_and_early(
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


def test_coherence57_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("append_witness",
                  "append_receipt"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    for edit in (
            {"append_receipt_domain":
             Boom("x")},
            {"append_receipt_chain":
             Boom("x")},
            {"append_witness_checkpoint_tail":
             Boom("x")},
            {"append_receipt_writes":
             Boom("x")}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k], (edit, k)


def test_coherence57_legacy_seq0_genesis(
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
