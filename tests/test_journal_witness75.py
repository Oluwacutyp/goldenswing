"""Witness75: generation window/auth pair, legacy loc/bound iff, windows trio exact, receipt writes/lag bound, repair capacity cap/count/epoch, anchor_mode genesis order, alarms genesis/seq and bloom estimate/empty segments conjunction coherence trust naming on every return; incoherent name incoherent, junk/absent missing, junk/blocked void."""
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
    "generation_window_auth_pair_"
    "conjunction_coherence_trust",
    "legacy_loc_bound_iff_"
    "conjunction_coherence_trust",
    "windows_trio_exact_"
    "conjunction_coherence_trust",
    "receipt_writes_lag_bound_"
    "conjunction_coherence_trust",
    "repair_capacity_cap_count_epoch_"
    "conjunction_coherence_trust",
    "anchor_mode_genesis_order_"
    "conjunction_coherence_trust",
    "alarms_genesis_seq_"
    "conjunction_coherence_trust",
    "bloom_estimate_empty_segments_"
    "conjunction_coherence_trust")
FIELDS = (
    "status_generation_auth",
    "status_generation_window",
    "legacy_loc", "legacy_prefix_bound_entries",
    "identical_copy_window", "post_final_window",
    "receipt_rollback_window",
    "append_receipt_writes",
    "append_receipt_anchored_lag",
    "append_receipt_writes_anchored",
    "repair_count", "repair_epoch",
    "repair_capacity_remaining",
    "bloom_repair_receipts",
    "anchor_mode", "head", "alarms",
    "pruned_segments",
    "pruned_bloom_fp_estimate",
    "blocked", "seq")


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



def test_coherence75_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence75_genuine_configured(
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


def test_coherence75_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence75_genuine_pruned(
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


def test_coherence75_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        {"status_generation_window":
         "hmac_key_holder_authenticity_"
         "unkeyed_recompute_forgery_named"},
        {"legacy_prefix_bound_entries": 3},
        {"post_final_window": "closed"},
        {"append_receipt_writes": 2,
         "append_receipt_anchored_lag": 5},
        {"repair_capacity_remaining": 321},
        {"anchor_mode":
         "external_anchored+"
         "anchor_genesis_unverified"},
        {"alarms": ["genesis_unverified"]},
        {"pruned_bloom_fp_estimate": 0.5})
    for edit, bad in zip(edits, TRUSTS):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False,
                authenticated=False)
        assert "incoherent" in info[bad], \
            (edit, info[bad], st)
    primaries = (
        "status_generation_auth", "legacy_loc",
        "identical_copy_window",
        "append_receipt_writes", "repair_count",
        "anchor_mode", "alarms",
        "pruned_segments")
    for field, bad in zip(primaries, TRUSTS):
        for junk in ("junk", "", [], {}):
            if field in ("alarms", "pruned_segments") and junk == []:
                continue  # empty alarms genuine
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


def test_coherence75_producer_shapes(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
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
        {"legacy_loc":
         "loc_unproven_named_bound_prefix_only",
         "legacy_prefix_bound_entries": 2},
        {"append_receipt_writes": 5,
         "append_receipt_anchored_lag": 2,
         "append_receipt_writes_anchored": 3},
        {"append_receipt_writes": 0,
         "append_receipt_anchored_lag": 0},
        {"repair_count": 400, "repair_epoch": 2,
         "repair_capacity_remaining": 0,
         "bloom_repair_receipts": 9},
        {"anchor_mode":
         "anchor_genesis_unverified+"
         "external_default_sibling",
         "seq": 0, "head": None,
         "alarms": ["genesis_unverified"]},
        {"pruned_segments": [{"x": 1}],
         "pruned_bloom_fp_estimate": 0.25},
        {"pruned_segments": [{"x": 1}],
         "pruned_bloom_fp_estimate": None},
        {"alarms": ["unauthenticated",
                    "unauthenticated"]})
    for edit in edits:
        _check(pre, post, _forge(st, **edit))


def test_coherence75_junk_absent_blocked(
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


def test_coherence75_keyed_and_early(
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


def test_coherence75_evil_eq(tmp_path):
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
