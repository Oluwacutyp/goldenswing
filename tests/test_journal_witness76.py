"""Witness76: head/seq/state_auth hex, seen txids distinct seq bound, seen name hashes parallel hex, alarms/anchor_mode unauthenticated iff, repair chain head/digest/keys, append witness bundle exact, append receipt bundle exact and restore scope/placement/bound conjunction coherence trust naming on every return; incoherent name incoherent, junk/absent missing, junk/blocked void."""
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
    "head_seq_state_auth_hex_"
    "conjunction_coherence_trust",
    "seen_txids_distinct_seq_bound_"
    "conjunction_coherence_trust",
    "seen_name_hashes_parallel_hex_"
    "conjunction_coherence_trust",
    "alarms_anchor_mode_unauthenticated_"
    "iff_conjunction_coherence_trust",
    "repair_chain_head_digest_keys_"
    "conjunction_coherence_trust",
    "append_witness_bundle_exact_"
    "conjunction_coherence_trust",
    "append_receipt_bundle_exact_"
    "conjunction_coherence_trust",
    "restore_scope_placement_bound_"
    "conjunction_coherence_trust")
FIELDS = (
    "head", "state_auth", "seen_txids",
    "seen_name_hashes", "alarms", "anchor_mode",
    "repair_chain", "repair_head",
    "repair_epoch_anchor", "repair_chain_digest",
    "repair_keys_hash", "append_witness",
    "append_witness_migration_at_seq",
    "append_witness_checkpoint_entries",
    "append_witness_domain",
    "append_witness_domain_at_seq",
    "append_witness_log_entries",
    "append_witness_checkpoint_exact",
    "append_witness_checkpoint_tail",
    "append_receipt", "append_receipt_at_seq",
    "append_receipt_domain",
    "append_receipt_writes", "append_receipt_chain",
    "append_receipt_writes_anchored",
    "append_receipt_head_hash",
    "append_receipt_anchored_lag",
    "restore_scope", "restore_ancestor_placement",
    "restore_scope_bound", "blocked", "seq")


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



def test_coherence76_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence76_genuine_configured(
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


def test_coherence76_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence76_genuine_pruned(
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


def test_coherence76_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"head": "zz" * 32},
        {"seen_txids": st["seen_txids"] +
         [st["seen_txids"][0]]},
        {"seen_name_hashes":
         st["seen_name_hashes"][:-1]},
        {"alarms": []},
        {"repair_chain_digest": None},
        {"append_witness_domain": "earned"},
        {"append_receipt_writes": 3},
        {"restore_scope_bound":
         "dir_and_parent_only_ancestor_"
         "restore_unprotected"})
    for edit, bad in zip(edits, TRUSTS):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False,
                authenticated=False)
        assert "incoherent" in info[bad], \
            (edit, info[bad], st)
    primaries = (
        "head", "seen_txids", "seen_name_hashes",
        "alarms", "repair_chain", "append_witness",
        "append_receipt", "restore_scope")
    for field, bad in zip(primaries, TRUSTS):
        for junk in ("junk", "", [], {}):
            if field in ("alarms", "seen_txids") \
                    and junk == []:
                continue
            _a, _r, info = \
                journal.anchor_record_seq_check(
                    pre, post,
                    _forge(st, **{field: junk}),
                    keyed=False,
                    authenticated=False)
            assert "incoherent" in info[bad] or \
                "missing_or_junk" in info[bad] or \
                info[bad] == VOID, \
                (field, junk, info[bad])


def test_coherence76_producer_shapes(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"state_auth": "hmac-sha256"},
        {"seen_txids": st["seen_txids"][:2],
         "seen_name_hashes":
         st["seen_name_hashes"][:2]},
        {"seen_name_hashes":
         [None] * len(st["seen_txids"])},
        {"repair_chain":
         "legacy_base_unverified_named",
         "repair_epoch_anchor": "a" * 64},
        {"append_witness":
         "configured_blocked",
         "append_witness_domain":
         "disclosure_not_root_separated_"
         "named_not_proof",
         "append_witness_checkpoint_entries": 4,
         "append_witness_log_entries": 4,
         "append_witness_checkpoint_exact": True,
         "append_witness_checkpoint_tail":
         "b" * 64},
        {"append_receipt":
         "configured_blocked",
         "append_receipt_at_seq": 1,
         "append_receipt_domain":
         "disclosure_not_root_separated_"
         "named_not_proof",
         "append_receipt_writes": 4,
         "append_receipt_chain": "c" * 64,
         "append_receipt_writes_anchored": 4,
         "append_receipt_head_hash": "c" * 64,
         "append_receipt_anchored_lag": 0},
        {"restore_scope": "witness_external",
         "restore_ancestor_placement":
         "earned_separate_mount_domain",
         "restore_scope_bound":
         "dir_and_parent_only_ancestor_"
         "restore_unprotected"},
        {"state_auth":
         "unauthenticated_downgrade_override"},
        {"state_auth":
         "hmac-sha256+legacy_fields_"
         "unauthenticated"},
        {"seq": 0, "seen_txids":
         st["seen_txids"][:2],
         "seen_name_hashes":
         st["seen_name_hashes"][:2]},
        {"append_witness":
         "configured_genesis_unverified",
         "append_witness_domain":
         "unconfigured_named_owed",
         "append_witness_checkpoint_entries": 0,
         "append_witness_log_entries": None,
         "append_witness_checkpoint_exact": False,
         "append_witness_checkpoint_tail": None},
        {"append_witness":
         "unconfigured_after_seen_named",
         "append_witness_domain":
         "unconfigured_named_owed",
         "append_witness_checkpoint_entries": 2,
         "append_witness_log_entries": None,
         "append_witness_checkpoint_exact": False,
         "append_witness_checkpoint_tail":
         "d" * 64,
         "append_receipt_writes_anchored": 2,
         "append_receipt_head_hash": "e" * 64},
        {"restore_scope":
         "unverified_genesis_or_migration",
         "restore_ancestor_placement":
         "unverified",
         "restore_scope_bound":
         "unverified_no_restore_bound"})
    for edit in edits:
        _check(pre, post, _forge(st, **edit))


def test_coherence76_junk_absent_blocked(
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


def test_coherence76_keyed_and_early(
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


def test_coherence76_evil_eq(tmp_path):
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
