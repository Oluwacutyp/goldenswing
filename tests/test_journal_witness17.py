"""Witness17: HMAC-keyed status_generation."""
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


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())


def _setup(tmp_path):
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return d, pre, post, st


def _sha_forge(st, **edit):
    fake = dict(st, **edit)
    fake["status_generation"] = hashlib.sha256(
        json.dumps(
            {k: fake[k] for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    return fake


def test_keyed_status_hmac_auth(tmp_path):
    _d, _pre, _post, st = _setup(tmp_path)
    assert st["status_generation_auth"] == \
        "hmac-sha256"
    assert "hmac_key_holder" in \
        st["status_generation_window"]
    assert journal._status_generation_ok(st)


def test_sha_recompute_forgery_refuses(tmp_path):
    _d, pre, post, st = _setup(tmp_path)
    fake = _sha_forge(st, alarms=[])
    assert not journal._status_generation_ok(fake)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True, require_current=True)
    assert refusal and "generation" in refusal
    assert info["status_generation_verified"] is False
    # Witness19: claimed hmac auth over unverified
    # generation names claimed, never clean.
    assert info["status_generation_auth"] == (
        "hmac_sha256_claimed_generation_"
        "unverified_named")


def test_unkeyed_downgrade_refuses_with_key(
        tmp_path):
    _d, _pre, _post, st = _setup(tmp_path)
    fake = _sha_forge(
        st, alarms=[],
        status_generation_auth=(
            "unkeyed_consistency_named_"
            "not_authenticity"),
        status_generation_window=(
            "field_binding_consistency_"
            "recompute_forgery_named_not_"
            "authenticity"))
    # Checker holds env key: downgrade refuses.
    assert not journal._status_generation_ok(fake)


def test_keyed_status_no_checker_key_refuses(
        tmp_path, monkeypatch):
    _d, _pre, _post, st = _setup(tmp_path)
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    assert not journal._status_generation_ok(st)
    # Explicit key verifies.
    assert journal._status_generation_ok(st, KEY)


def test_wrong_key_refuses(tmp_path):
    _d, _pre, _post, st = _setup(tmp_path)
    assert not journal._status_generation_ok(
        st, b"x" * 40)


def test_unkeyed_status_consistency_named(
        tmp_path, monkeypatch):
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    d = tmp_path / "u" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["status_generation_auth"].startswith(
        "unkeyed_consistency_named")
    assert journal._status_generation_ok(st)
    # Sha recompute still passes unkeyed: named.
    assert journal._status_generation_ok(
        _sha_forge(st, alarms=[]))


def test_auth_window_mismatch_refuses(tmp_path):
    _d, _pre, _post, st = _setup(tmp_path)
    for edit in (
            {"status_generation_auth": "hmac-sha256",
             "status_generation_window": (
                 "field_binding_consistency_"
                 "recompute_forgery_named_not_"
                 "authenticity")},
            {"status_generation_auth": "proof"},
            {"status_generation_auth": None}):
        assert not journal._status_generation_ok(
            dict(st, **edit))


def test_genuine_keyed_require_current_passes_gen(
        tmp_path):
    _d, pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True, max_seq_lag=5)
    assert info["status_generation_verified"] is True


def test_breaker_alarm_only_unverified_named(tmp_path):
    _d, pre, post, st = _setup(tmp_path)
    fake = _sha_forge(st, alarms=[])
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["anchor_seq_status"].endswith(
        "_generation_unverified")
    assert info["status_generation_verified"] is False


def test_breaker_junk_key_doc_never_verifies(
        tmp_path, monkeypatch):
    d, _pre, _post, _st = _setup(tmp_path)
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY", "x")
    st = journal.anchor_status(d)
    assert st["blocked"]
    assert st["status_generation_auth"].startswith(
        "junk_key_refused")
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    assert not journal._status_generation_ok(st)


def test_breaker_recheck_mutated_refuses(tmp_path):
    d, _pre, _post, st = _setup(tmp_path)
    with journal.reader_lock(d) as held:
        assert held
        assert journal.reader_status_recheck(
            held, st, d) is None
        for edit in ({"alarms": []},
                     {"status_generation_window":
                      "proof"},
                     {"append_receipt":
                      "configured_current_keyed"}):
            mut = dict(st, **edit)
            assert journal.reader_status_recheck(
                held, mut, d) is not None


def test_breaker_tuple_seen_refuses(tmp_path):
    _d, _pre, _post, st = _setup(tmp_path)
    mut = dict(st, seen_txids=tuple(st["seen_txids"]))
    assert not journal._status_generation_ok(mut)


def test_breaker_info_pair_mismatch_none(tmp_path):
    _d, pre, post, st = _setup(tmp_path)
    mut = dict(
        st, status_generation_window=(
            "field_binding_consistency_"
            "recompute_forgery_named_not_"
            "authenticity"))
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, mut, keyed=True,
        authenticated=True)
    assert info["status_generation_auth"] is None
    assert info["status_generation_window"] is None
