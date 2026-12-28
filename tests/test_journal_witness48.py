"""Witness48: receipt current/unconfigured,
witness unconfigured, lag arithmetic,
genesis alarm/mode, bloom fp segment,
domain stamp earned and migration window
conjunction coherence trust naming on
every return; incoherent name incoherent,
junk/absent missing, junk/blocked void."""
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
    "receipt_current_conjunction_"
    "coherence_trust",
    "receipt_unconfigured_conjunction_"
    "coherence_trust",
    "witness_unconfigured_conjunction_"
    "coherence_trust",
    "anchored_lag_arithmetic_"
    "coherence_trust",
    "genesis_alarm_mode_conjunction_"
    "coherence_trust",
    "bloom_fp_segment_conjunction_"
    "coherence_trust",
    "domain_stamp_earned_conjunction_"
    "coherence_trust",
    "receipt_migration_window_"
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


def test_coherence48_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence48_genuine_configured(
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


def test_coherence48_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence48_genuine_pruned(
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


def test_coherence48_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    pre_win = (
        "pre_anchor_migration_receipt_rollback_"
        "named_until_first_anchored_publish_"
        "not_closed")
    cases = (
        ({"append_receipt":
          "configured_current_keyed"},
         TRUSTS[0]),
        ({"append_receipt":
          "configured_current_keyed",
          "append_receipt_writes": 3,
          "append_receipt_writes_anchored": 3,
          "append_receipt_anchored_lag": 1,
          "append_receipt_at_seq": 1,
          "append_receipt_chain": "c" * 64,
          "append_receipt_head_hash": "d" * 64},
         TRUSTS[0]),
        ({"append_receipt_writes": 1}, TRUSTS[1]),
        ({"append_receipt_chain": "c" * 64},
         TRUSTS[1]),
        ({"append_receipt_writes_anchored": 1},
         TRUSTS[1]),
        ({"append_witness_checkpoint_entries": 1},
         TRUSTS[2]),
        ({"append_witness_log_entries": 1},
         TRUSTS[2]),
        ({"append_witness_migration_at_seq": 1},
         TRUSTS[2]),
        ({"append_receipt_writes": 2,
          "append_receipt_writes_anchored": 3,
          "append_receipt_anchored_lag": 0},
         TRUSTS[3]),
        ({"append_receipt_writes": 2,
          "append_receipt_writes_anchored": 1,
          "append_receipt_anchored_lag": 3},
         TRUSTS[3]),
        ({"append_receipt_anchored_lag": 1},
         TRUSTS[3]),
        ({"alarms": ["genesis_unverified"]},
         TRUSTS[4]),
        ({"seq": 0, "head": None}, TRUSTS[4]),
        ({"pruned_bloom_fp_estimate": 0.5},
         TRUSTS[5]),
        ({"pruned_segments": [{
            "txid_bloom": "ff" * 32,
            "count": 2, "entries": []}]},
         TRUSTS[5]),
        ({"append_witness_domain_at_seq": 1},
         TRUSTS[6]),
        ({"append_witness_domain":
          "earned_separate_mount_domain_"
          "attested_not_restore_domain_proof",
          "append_witness_domain_at_seq": 99},
         TRUSTS[6]),
        ({"append_receipt_migration_window":
          pre_win},
         TRUSTS[7]),
        ({"seq": 0, "head": None,
          "alarms": ["genesis_unverified"],
          "anchor_mode":
          "anchor_genesis_unverified"},
         TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence48_producer_shapes(tmp_path):
    # Current receipt at zero lag, bloom-only
    # segment with fp estimate, earned domain
    # stamp beside configured witness and
    # pre-anchor window at genesis stay
    # coherent.
    pre, post, st, _tx = _setup(tmp_path)
    earned_dom = (
        "earned_separate_mount_domain_"
        "attested_not_restore_domain_proof")
    pre_win = (
        "pre_anchor_migration_receipt_rollback_"
        "named_until_first_anchored_publish_"
        "not_closed")
    for edit in (
            {"append_receipt":
             "configured_current_keyed",
             "append_receipt_writes": 3,
             "append_receipt_writes_anchored": 3,
             "append_receipt_anchored_lag": 0,
             "append_receipt_at_seq": 1,
             "append_receipt_chain": "c" * 64,
             "append_receipt_head_hash": "d" * 64},
            {"append_receipt":
             "configured_behind_heal_owed",
             "append_receipt_writes": 3,
             "append_receipt_writes_anchored": 1,
             "append_receipt_anchored_lag": 2,
             "append_receipt_at_seq": 1,
             "append_receipt_chain": "c" * 64,
             "append_receipt_head_hash": "d" * 64},
            {"pruned_bloom_fp_estimate": 0.5,
             "pruned_segments": [{
                 "txid_bloom": "ff" * 32,
                 "count": 2, "entries": []}]},
            {"append_witness":
             "configured_current_keyed",
             "append_witness_domain": earned_dom,
             "append_witness_domain_at_seq": 1},
            {"seq": 0,
             "append_receipt_migration_window":
             pre_win},
            # Breaker: receipt owed beside
            # after-seen witness retains
            # anchored/head/stamp.
            {"append_witness":
             "unconfigured_after_seen_named",
             "append_receipt_writes_anchored": 3,
             "append_receipt_head_hash": "d" * 64,
             "append_receipt_at_seq": 1},
            # Breaker: legacy v1 receipt
            # current cell, no counters.
            {"append_receipt":
             "configured_current_"
             "unauthenticated_named",
             "append_receipt_chain":
             "legacy_v1_migration_named"}):
        _check(pre, post, _forge(st, **edit))


def test_coherence48_junk_absent_blocked(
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
    for k in ("append_receipt",
              "append_receipt_writes",
              "append_receipt_writes_anchored",
              "append_receipt_anchored_lag",
              "append_receipt_at_seq",
              "append_receipt_chain",
              "append_receipt_head_hash",
              "append_receipt_migration_window",
              "append_witness",
              "append_witness_log_entries",
              "append_witness_checkpoint_entries",
              "append_witness_checkpoint_tail",
              "append_witness_checkpoint_exact",
              "append_witness_domain",
              "append_witness_domain_at_seq",
              "append_witness_migration_at_seq",
              "seq", "alarms", "anchor_mode",
              "head", "pruned_bloom_fp_estimate",
              "pruned_segments"):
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


def test_coherence48_keyed_and_early(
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


def test_coherence48_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("append_receipt",
                  "append_receipt_chain",
                  "append_receipt_head_hash",
                  "append_receipt_migration_window",
                  "append_witness",
                  "append_witness_checkpoint_tail",
                  "append_witness_domain",
                  "anchor_mode", "head"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    for edit in (
            {"alarms": [Boom("x")]},
            {"pruned_segments": [Boom("x")]},
            {"pruned_segments": [{
                "txid_bloom": Boom("ff"),
                "count": 2, "entries": []}]},
            {"seq": Boom("x")},
            {"append_receipt_writes": Boom("x")},
            {"append_witness_domain_at_seq":
             Boom("x")}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k], (edit, k)


def test_coherence48_legacy_seq0_genesis(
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
