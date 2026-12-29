"""Witness81 coherence trusts."""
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
    "coordinated_restore_receipt_"
    "conjunction_coherence_trust",
    "receipt_at_seq_bound_"
    "conjunction_coherence_trust",
    "seen_names_parallel_"
    "conjunction_coherence_trust",
    "bloom_estimate_recompute_"
    "conjunction_coherence_trust",
    "repair_receipts_epoch_"
    "conjunction_coherence_trust",
    "head_distinct_seen_"
    "conjunction_coherence_trust",
    "placement_scope_bound_"
    "conjunction_coherence_trust",
    "state_auth_alarms_mode_"
    "conjunction_coherence_trust")
FIELDS = (
    "append_witness", "append_receipt",
    "append_witness_checkpoint_entries",
    "append_witness_log_entries",
    "append_witness_checkpoint_exact",
    "append_witness_checkpoint_tail",
    "append_receipt_writes",
    "append_receipt_writes_anchored",
    "append_receipt_anchored_lag",
    "append_receipt_chain",
    "append_receipt_head_hash",
    "append_receipt_at_seq", "seen_txids",
    "seen_name_hashes", "pruned_segments",
    "pruned_bloom_fp_estimate",
    "bloom_repair_receipts", "repair_count",
    "repair_epoch", "repair_epoch_anchor",
    "repair_capacity_remaining", "repair_chain",
    "repair_head", "repair_chain_digest",
    "repair_keys_hash", "head", "status_generation",
    "restore_ancestor_placement", "restore_scope",
    "restore_scope_bound",
    "ancestor_placement_attestation",
    "ancestor_placement_at_seq",
    "ancestor_placement_weakened_at_seq",
    "state_auth", "alarms", "anchor_mode",
    "status_generation_auth", "blocked", "seq")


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



def test_coherence81_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence81_genuine_configured(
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


def test_coherence81_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence81_genuine_pruned(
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


def test_coherence81_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"append_receipt_at_seq": 3},
        {"seen_name_hashes": st["seen_name_hashes"][:-1]},
        {"pruned_bloom_fp_estimate": 0.5},
        {"bloom_repair_receipts": 1},
        {"head": st["seen_txids"][0]},
        {"restore_ancestor_placement":
         "earned_separate_mount_domain"},
        {"state_auth": "hmac-sha256"},
        {"alarms": [a for a in st["alarms"]
                    if a != "unauthenticated"]})
    for edit in edits:
        _a, _r, info = journal.anchor_record_seq_check(
            pre, post, _forge(st, **edit),
            keyed=False, authenticated=False)
        assert any("incoherent" in info[k]
                   for k in TRUSTS), (edit, info)


def test_coherence81_junk_absent_blocked(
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


def test_coherence81_keyed_and_early(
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


def test_coherence81_evil_eq(tmp_path):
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
