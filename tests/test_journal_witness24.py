"""Witness24: current_head / anchor_seq_status /
record_publish_seq trust naming on every return."""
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


def test_head_trust_unkeyed_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert info["current_head"]
    assert info["current_head_trust"] == (
        "unkeyed_consistency_named_not_authenticity")
    assert info["anchor_seq_status_trust"] == \
        info["seq_lag_trust"]
    assert info["record_publish_seq_trust"].startswith(
        "record_unauthenticated")


def test_head_trust_forged_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(st, head="b" * 64),
        keyed=True, authenticated=True)
    assert info["current_head_trust"].startswith(
        "unkeyed_consistency")
    assert info["anchor_seq_status"] != "current"


def test_head_trust_unverified_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, dict(st, head="c" * 64),
        keyed=True, authenticated=True)
    assert info["current_head_trust"].startswith(
        "generation_unverified")
    assert info["anchor_seq_status_trust"].startswith(
        "generation_unverified")


def test_head_trust_opt_in_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert "operator_opt_in" in \
        info["current_head_trust"]
    assert "record_unauthenticated" in \
        info["anchor_seq_status_trust"]


def test_head_trust_keyed_clean(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["current_head_trust"] == \
        "hmac_keyed_generation"
    assert info["anchor_seq_status_trust"] == \
        "hmac_keyed_generation"
    assert info["record_publish_seq_trust"] == \
        "record_authenticated_keyed_named"


def test_head_trust_keyed_record_unauth(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert info["current_head_trust"] == \
        "hmac_keyed_generation"
    assert info["anchor_seq_status_trust"] == (
        "hmac_keyed_generation_record_"
        "unauthenticated_named")


def test_head_trust_early_junk_refusal(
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
    for k in ("current_head_trust",
              "anchor_seq_status_trust",
              "record_publish_seq_trust"):
        assert info[k].startswith(
            "not_earned_junk_knob_or_blocked")


def test_head_trust_blocked_and_junk_flags(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    for status, kwargs in (
            (_forge(st, blocked="x"), {}),
            (st, {"keyed": "yes"}),
            (st, {"authenticated": 1}),
            ("junk", {}),
            (None, {})):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status, **kwargs)
        assert refusal
        for k in ("current_head_trust",
                  "anchor_seq_status_trust",
                  "record_publish_seq_trust"):
            assert info[k]
            assert "hmac_keyed" not in info[k]
            assert info[k] != \
                "record_authenticated_keyed_named"


def test_record_trust_authenticated_unkeyed(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=True)
    assert info["record_publish_seq_trust"] == (
        "record_authenticated_unkeyed_named_"
        "not_status_authenticity")
    assert info["current_head_trust"].startswith(
        "unkeyed_consistency")


def test_record_trust_junk_seq_never_dresses(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    for bad in (None, {}, {"publish_seq": "2"},
                {"publish_seq": 0},
                {"publish_seq": True}):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, bad, st, keyed=True,
                authenticated=True)
        assert info["record_publish_seq_trust"] == (
            "record_seq_missing_or_junk_named_"
            "not_authenticity")
