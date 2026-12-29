"""Witness73: anchor_mode segment distinct, witness domain/value/at_seq, receipt domain/value/blocked, checkpoint tail/entries exact, receipt lag/writes/anchored, seen name-hash element sorted, pruned count/upto/seen/seq and generation auth/window exact conjunction coherence trust naming on every return; incoherent name incoherent, junk/absent missing, junk/blocked void."""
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
    "anchor_mode_segment_distinct_"
    "conjunction_coherence_trust",
    "witness_domain_value_at_seq_"
    "conjunction_coherence_trust",
    "receipt_domain_value_blocked_"
    "conjunction_coherence_trust",
    "checkpoint_tail_entries_exact_"
    "conjunction_coherence_trust",
    "receipt_lag_writes_anchored_"
    "conjunction_coherence_trust",
    "seen_name_hash_element_sorted_"
    "conjunction_coherence_trust",
    "pruned_count_upto_seen_seq_"
    "conjunction_coherence_trust",
    "generation_auth_window_exact_"
    "conjunction_coherence_trust")
FIELDS = (
    "anchor_mode", "append_witness",
    "append_witness_domain",
    "append_witness_domain_at_seq",
    "append_receipt", "append_receipt_domain",
    "append_witness_checkpoint_entries",
    "append_witness_checkpoint_tail",
    "append_receipt_writes",
    "append_receipt_writes_anchored",
    "append_receipt_anchored_lag",
    "seen_txids", "seen_name_hashes",
    "pruned_segments",
    "status_generation_auth",
    "status_generation_window", "blocked", "seq")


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


def test_coherence73_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence73_genuine_configured(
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


def test_coherence73_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence73_genuine_pruned(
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


def test_coherence73_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    seg = st["anchor_mode"].split("+")[0]
    edits = (
        {"anchor_mode":
         st["anchor_mode"] + "+" + seg},
        {"append_witness_domain":
         "disclosure_same_tree_"
         "named_not_proof"},
        {"append_receipt_domain":
         "disclosure_same_tree_"
         "named_not_proof"},
        {"append_witness_checkpoint_entries": 0,
         "append_witness_checkpoint_tail":
         "a" * 64},
        {"append_receipt_writes": 2,
         "append_receipt_writes_anchored": 3,
         "append_receipt_anchored_lag": 0},
        {"seen_name_hashes":
         [["b" * 64, "a" * 64]] +
         st["seen_name_hashes"][1:]},
        {"pruned_segments": [{
            "upto_seq": 1, "count": 2,
            "entries": [{
                "txid_sha256": "d" * 64}]}]},
        {"status_generation_window":
         "hmac_key_holder_authenticity_"
         "unkeyed_recompute_forgery_named"})
    for edit, bad in zip(edits, TRUSTS):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False,
                authenticated=False)
        assert "incoherent" in info[bad], \
            (edit, info[bad], st)
    primaries = (
        "anchor_mode", "append_witness",
        "append_receipt",
        "append_witness_checkpoint_entries",
        "append_receipt_writes",
        "seen_name_hashes", "pruned_segments",
        "status_generation_auth")
    for field, bad in zip(primaries, TRUSTS):
        for junk in ("junk", "", [], {}):
            if field == "pruned_segments" and \
                    junk == []:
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


def test_coherence73_producer_shapes(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"append_witness":
         "configured_current_keyed",
         "append_witness_domain":
         "disclosure_same_tree_"
         "named_not_proof"},
        {"append_witness":
         "unconfigured_after_seen_named",
         "alarms": st["alarms"] + [
             "append_witness_unconfigured_"
             "after_seen"]},
        {"append_receipt":
         "configured_current_keyed",
         "append_receipt_domain":
         "earned_separate_mount_domain_"
         "attested_not_restore_domain_proof",
         "append_receipt_writes": 3,
         "append_receipt_writes_anchored": 2,
         "append_receipt_anchored_lag": 1},
        {"append_receipt": "configured_blocked",
         "append_receipt_domain":
         "unconfigured_after_seen_named"},
        {"append_witness_checkpoint_entries": 2,
         "append_witness_checkpoint_tail":
         "a" * 64},
        {"seen_name_hashes":
         [None] + st["seen_name_hashes"][1:]},
        {"pruned_segments": [{
            "upto_seq": 2, "count": 1,
            "heads": ["a" * 64],
            "entries": [{
                "txid_sha256": "d" * 64,
                "name_hashes": ["c" * 64]}]}],
         "seen_txids": st["seen_txids"][:2],
         "seen_name_hashes":
         st["seen_name_hashes"][:2]},
        {"status_generation_auth": "hmac-sha256",
         "status_generation_window":
         "hmac_key_holder_authenticity_"
         "unkeyed_recompute_forgery_named"},
        {"status_generation_auth":
         "junk_key_refused_generation_"
         "never_verifies",
         "status_generation_window":
         "junk_key_blocked_generation_"
         "named_never_verifies"},
        {"append_witness":
         "configured_genesis_unverified"},
        {"append_receipt_writes": 1,
         "append_receipt_writes_anchored": 1,
         "append_receipt_anchored_lag": 1},
        {"seq": 0, "seen_txids": [],
         "seen_name_hashes": [],
         "pruned_segments": []})
    for edit in edits:
        _check(pre, post, _forge(st, **edit))


def test_coherence73_junk_absent_blocked(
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


def test_coherence73_keyed_and_early(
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


def test_coherence73_evil_eq(tmp_path):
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
