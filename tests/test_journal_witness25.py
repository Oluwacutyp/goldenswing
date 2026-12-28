"""Witness25: witness/receipt numeric trust naming
on every return; missing/junk named."""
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
    "append_receipt_anchored_lag_trust",
    "append_receipt_head_hash_trust",
    "append_receipt_writes_anchored_trust",
    "append_witness_checkpoint_entries_trust",
    "append_witness_log_entries_trust",
    "legacy_prefix_bound_entries_trust")


def test_numeric_trust_unkeyed_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k]
        assert "hmac_keyed" not in info[k]
    # present clean-looking counts named unkeyed
    assert info[
        "append_witness_checkpoint_entries_trust"
    ].startswith("unkeyed_consistency")
    # absent receipt values named missing, not clean
    assert "missing_or_junk" in info[
        "append_receipt_anchored_lag_trust"]
    assert "missing_or_junk" in info[
        "append_receipt_head_hash_trust"]


def test_numeric_trust_forged_clean_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = _forge(
        st, append_receipt_anchored_lag=0,
        append_receipt_head_hash="d" * 64,
        append_receipt_writes_anchored=99,
        append_witness_checkpoint_entries=99,
        append_witness_log_entries=99,
        legacy_prefix_bound_entries=99)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "unkeyed_consistency"), k
    # witness21 nulling still applies unearned
    assert info["append_receipt_anchored_lag"] \
        is None
    assert info["append_receipt_head_hash"] is None


def test_numeric_trust_unverified_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        dict(st, append_receipt_anchored_lag=0),
        keyed=True, authenticated=True)
    assert info[
        "append_receipt_anchored_lag_trust"
    ].startswith("generation_unverified")


def test_numeric_trust_opt_in_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert "operator_opt_in" in info[
        "append_witness_checkpoint_entries_trust"]
    assert "missing_or_junk" in info[
        "append_receipt_head_hash_trust"]


def test_numeric_trust_keyed_clean_present(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info[
        "append_witness_checkpoint_entries_trust"
    ] == "hmac_keyed_generation"
    assert info[
        "legacy_prefix_bound_entries_trust"
    ] == "hmac_keyed_generation"
    # unconfigured receipt never dresses keyed
    assert "missing_or_junk" in info[
        "append_receipt_anchored_lag_trust"]
    assert "missing_or_junk" in info[
        "append_receipt_head_hash_trust"]


def test_numeric_trust_junk_values_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    for edit in (
            {"append_receipt_anchored_lag": True},
            {"append_receipt_anchored_lag": -1},
            {"append_receipt_head_hash": ""},
            {"append_receipt_head_hash": 7},
            {"append_witness_log_entries": "3"}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, dict(st, **edit),
                keyed=True, authenticated=True)
        k = [x for x in TRUSTS
             if x.startswith(
                 list(edit)[0])][0]
        assert "hmac_keyed_generation" != info[k]
        assert info[k]


def test_numeric_trust_early_junk_refusal(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "not_earned_junk_knob_or_blocked"), k


def test_numeric_trust_blocked_and_junk(
        tmp_path):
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


def test_numeric_trust_junk_head_hash_named(
        tmp_path, monkeypatch):
    # Breaker: non-empty junk hash strings must
    # name missing_or_junk, never keyed/opt-in.
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    for bad in ("x", " ", "clean", "G" * 64,
                "a" * 63, "A" * 64, "d" * 64 + "\n"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st,
                       append_receipt_head_hash=bad),
                keyed=True, authenticated=True)
        assert info[
            "append_receipt_head_hash_trust"
        ] == ("append_receipt_head_hash_missing_"
              "or_junk_named_not_authenticity"), bad
