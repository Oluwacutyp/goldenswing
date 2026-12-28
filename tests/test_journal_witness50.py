"""Witness50: witness current/unconfigured
receipt pairing, witness/receipt keyed
and unauthenticated auth pairing,
witness behind/migration receipt and
after-seen log conjunction coherence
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
    "witness_current_receipt_pairing_"
    "conjunction_coherence_trust",
    "witness_unconfigured_receipt_"
    "pairing_conjunction_coherence_trust",
    "witness_keyed_receipt_auth_"
    "conjunction_coherence_trust",
    "witness_unauthenticated_receipt_"
    "auth_conjunction_coherence_trust",
    "receipt_keyed_witness_auth_"
    "conjunction_coherence_trust",
    "receipt_unauthenticated_witness_"
    "auth_conjunction_coherence_trust",
    "witness_behind_migration_receipt_"
    "conjunction_coherence_trust",
    "witness_after_seen_log_conjunction_"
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


def _check(pre, post, st, trusts=TRUSTS):
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in trusts:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    return info


def test_coherence50_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence50_genuine_configured(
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


def test_coherence50_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence50_genuine_pruned(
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


def test_coherence50_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    cases = (
        ({"append_witness":
          "configured_current_keyed",
          "append_receipt":
          "configured_behind_heal_owed"},
         TRUSTS[0]),
        ({"append_witness":
          "configured_current_"
          "unauthenticated_named",
          "append_receipt":
          "configured_migration_unverified"},
         TRUSTS[0]),
        ({"append_receipt":
          "configured_current_keyed"},
         TRUSTS[1]),
        ({"append_witness":
          "unconfigured_after_seen_named",
          "append_receipt":
          "configured_migration_unverified"},
         TRUSTS[1]),
        ({"append_witness":
          "configured_current_keyed",
          "append_receipt":
          "configured_current_"
          "unauthenticated_named"},
         TRUSTS[2]),
        ({"append_witness":
          "configured_current_keyed_shared_"
          "writable_named",
          "append_receipt":
          "configured_current_"
          "unauthenticated_named"},
         TRUSTS[2]),
        ({"append_witness":
          "configured_current_"
          "unauthenticated_named",
          "append_receipt":
          "configured_current_keyed"},
         TRUSTS[3]),
        ({"append_witness":
          "configured_current_"
          "unauthenticated_named",
          "append_receipt":
          "configured_current_keyed_shared_"
          "writable_named"},
         TRUSTS[4]),
        ({"append_witness":
          "configured_current_keyed",
          "append_receipt":
          "configured_current_"
          "unauthenticated_named"},
         TRUSTS[5]),
        ({"append_witness":
          "configured_behind_heal_owed",
          "append_receipt": "configured_blocked"},
         TRUSTS[6]),
        ({"append_witness":
          "configured_migration_unverified",
          "append_receipt": "configured_blocked"},
         TRUSTS[6]),
        ({"append_witness":
          "unconfigured_after_seen_named",
          "append_witness_log_entries": 1},
         TRUSTS[7]),
        ({"append_witness":
          "unconfigured_after_seen_named",
          "append_witness_checkpoint_exact":
          True},
         TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])



def test_coherence50_producer_shapes(tmp_path):
    # Witness-only current beside owed
    # receipt, keyed/unauthenticated auth
    # pairing, behind/migration beside
    # current receipt, blocked witness
    # beside current receipt (ahead/fork),
    # and after-seen unread log stay
    # coherent.
    pre, post, st, _tx = _setup(tmp_path)
    for edit in (
            {"append_witness":
             "configured_current_keyed"},
            {"append_witness":
             "configured_current_keyed_shared_"
             "writable_named",
             "append_receipt":
             "configured_current_keyed"},
            {"append_witness":
             "configured_current_"
             "unauthenticated_named"},
            {"append_witness":
             "configured_behind_heal_owed",
             "append_receipt":
             "configured_current_keyed"},
            {"append_witness":
             "configured_migration_unverified",
             "append_receipt":
             "configured_current_keyed_shared_"
             "writable_named"},
            {"append_witness":
             "configured_blocked",
             "append_receipt":
             "configured_current_"
             "unauthenticated_named"},
            {"append_witness":
             "configured_genesis_unverified",
             "append_receipt":
             "configured_current_keyed"},
            {"append_witness":
             "unconfigured_after_seen_named"}):
        _check(pre, post, _forge(st, **edit))



def test_coherence50_junk_absent_blocked(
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
    for k in ("append_witness", "append_receipt",
              "append_witness_log_entries",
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


def test_coherence50_keyed_and_early(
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


def test_coherence50_evil_eq(tmp_path):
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
            {"append_witness_log_entries":
             Boom("x")},
            {"append_witness_checkpoint_exact":
             Boom("x")}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k], (edit, k)


def test_coherence50_legacy_seq0_genesis(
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
