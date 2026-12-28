"""Witness26: at_seq stamp / receipt writes-chain /
bloom trust naming on every return; junk named."""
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
ALLOW = "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_REQUIRE_GATES"


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)


def _setup(tmp_path, keyed=False, monkeypatch=None):
    if keyed:
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    d = tmp_path / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("b.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return pre, post, st


def _forge(st, **edit):
    fake = dict(st, **edit)
    fake["status_generation"] = hashlib.sha256(
        json.dumps(
            {k: fake[k] for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    return fake


TRUSTS = (
    "ancestor_placement_at_seq_trust",
    "witness_migration_at_seq_trust",
    "append_witness_migration_at_seq_trust",
    "append_witness_domain_at_seq_trust",
    "append_receipt_at_seq_trust",
    "append_receipt_writes_trust",
    "append_receipt_chain_trust",
    "pruned_bloom_fp_estimate_trust")

CLEAN = {
    "ancestor_placement_at_seq": 1,
    "witness_migration_at_seq": 1,
    "append_witness_migration_at_seq": 1,
    "append_witness_domain_at_seq": 1,
    "append_receipt_at_seq": 1,
    "append_receipt_writes": 99,
    "append_receipt_chain": "d" * 64,
    "pruned_bloom_fp_estimate": 0.0}


def test_stamp_trust_unkeyed_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k]
        assert "hmac_keyed" not in info[k]
        # absent/unconfigured never reads clean
        assert "missing_or_junk" in info[k], k


def test_stamp_trust_forged_clean_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = _forge(st, **CLEAN)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "unkeyed_consistency"), k
    # witness21 nulling still applies unearned
    assert info["append_receipt_at_seq"] is None
    assert info["append_receipt_chain"] is None
    assert info["pruned_bloom_fp_estimate"] is None


def test_stamp_trust_unverified_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        dict(st, append_receipt_at_seq=1),
        keyed=True, authenticated=True)
    assert info[
        "append_receipt_at_seq_trust"
    ].startswith("generation_unverified")


def test_stamp_trust_opt_in_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = _forge(st, **CLEAN)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "operator_opt_in" in info[k], k


def test_stamp_trust_keyed_unconfigured_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    # genuine absent stamps/receipt/bloom never
    # dress keyed-clean
    for k in TRUSTS:
        assert "missing_or_junk" in info[k], k


def test_stamp_trust_junk_values_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    for field, bad in (
            ("ancestor_placement_at_seq", True),
            ("witness_migration_at_seq", -1),
            ("append_receipt_writes", "99"),
            ("append_receipt_chain", "clean"),
            ("append_receipt_chain", "G" * 64),
            ("append_receipt_chain", "d" * 64 + "\n"),
            ("pruned_bloom_fp_estimate", 0),
            ("pruned_bloom_fp_estimate", 1),
            ("pruned_bloom_fp_estimate", -0.1),
            ("pruned_bloom_fp_estimate", 1.1),
            ("pruned_bloom_fp_estimate",
             float("nan")),
            ("pruned_bloom_fp_estimate",
             float("inf")),
            ("pruned_bloom_fp_estimate", "0.0")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: bad}),
                keyed=True, authenticated=True)
        assert info[field + "_trust"] == (
            field + "_missing_or_junk_named_"
            "not_authenticity"), (field, bad)


def test_junk_bloom_unknown_early_return(
        tmp_path, monkeypatch):
    # Junk bloom reads unknown even on the early
    # junk-knob refusal, not only late returns.
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "junk")
    for bad in ("clean", 99, -1.0, float("nan")):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post,
                dict(st,
                     pruned_bloom_fp_estimate=bad),
                keyed=True, authenticated=True)
        assert refusal
        assert info[
            "pruned_bloom_fp_estimate"] is None
        for k in TRUSTS:
            assert info[k].startswith(
                "not_earned_junk_knob_or_blocked"), k


def test_stamp_trust_blocked_and_junk(tmp_path):
    pre, post, st = _setup(tmp_path)
    for status, kwargs in (
            (_forge(st, blocked="x"), {}),
            (st, {"keyed": "yes"}),
            ("junk", {}), (None, {})):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status, **kwargs)
        assert refusal
        for k in TRUSTS:
            assert info[k]
            assert info[k] != \
                "hmac_keyed_generation"


def test_stamp_trust_zero_stamp_present(
        tmp_path, monkeypatch):
    # Zero is a present stamp, named by trust
    # dimension, not missing.
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = _forge(
        st, witness_migration_at_seq=0,
        pruned_bloom_fp_estimate=1.0)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    assert "operator_opt_in" in info[
        "witness_migration_at_seq_trust"]
    assert "operator_opt_in" in info[
        "pruned_bloom_fp_estimate_trust"]
