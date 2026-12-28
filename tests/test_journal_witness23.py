"""Witness23: lag/current-seq numeric trust
naming on every return."""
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


def test_lag_trust_unkeyed_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert info["seq_lag"] == 0
    assert info["seq_lag_trust"] == (
        "unkeyed_consistency_named_not_authenticity")
    assert info["current_seq_trust"] == \
        info["seq_lag_trust"]


def test_lag_trust_forged_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(st), keyed=True,
        authenticated=True)
    assert info["seq_lag_trust"].startswith(
        "unkeyed_consistency")
    assert info["current_seq_trust"].startswith(
        "unkeyed_consistency")


def test_lag_trust_unverified_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    edited = dict(st, seq=99)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, edited, keyed=True,
        authenticated=True)
    assert info["seq_lag_trust"].startswith(
        "generation_unverified")
    assert info["current_seq_trust"].startswith(
        "generation_unverified")


def test_lag_trust_opt_in_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert "operator_opt_in" in info["seq_lag_trust"]
    assert "operator_opt_in" in \
        info["current_seq_trust"]


def test_lag_trust_keyed_clean(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["seq_lag_trust"] == \
        "hmac_keyed_generation"
    assert info["current_seq_trust"] == \
        "hmac_keyed_generation"


def test_lag_trust_early_junk_refusal(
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
    assert info["seq_lag_trust"].startswith(
        "not_earned_junk_knob_or_blocked")
    assert info["current_seq_trust"] == \
        info["seq_lag_trust"]
    assert info["stream_seq_lag_trust"] == \
        info["seq_lag_trust"]


def test_lag_trust_blocked_and_junk_flags(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    for status, kwargs in (
            (_forge(st, blocked="x"), {}),
            (st, {"keyed": "yes"}),
            (st, {"max_seq_lag": "junk"}),
            ("junk", {}),
            (None, {})):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status, **kwargs)
        assert refusal
        assert info["seq_lag_trust"]
        assert info["current_seq_trust"] == \
            info["seq_lag_trust"]
        assert "hmac_keyed" not in \
            info["seq_lag_trust"]


def test_lag_trust_matches_alarms_trust(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert info["seq_lag_trust"] == \
        info["current_alarms_trust"]
    assert info["current_seq_trust"] == \
        info["current_alarms_trust"]


def test_lag_trust_keyed_junk_knob_downgrades(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal
    assert info["seq_lag_trust"].startswith(
        "not_earned_junk_knob_or_blocked")
    assert info["current_seq_trust"] == \
        info["seq_lag_trust"]


def test_lag_trust_keyed_blocked_downgrades(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    blocked = dict(st, blocked="recovery owed")
    blocked["status_generation"] = \
        journal._status_generation_value(
            blocked, journal._gen_key_or_none())
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, blocked, keyed=True,
            authenticated=True)
    assert refusal
    assert info["seq_lag_trust"].startswith(
        "not_earned_junk_knob_or_blocked")


def test_lag_trust_record_unauthenticated(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert info["current_seq_trust"] == \
        "hmac_keyed_generation"
    assert info["seq_lag_trust"] == (
        "hmac_keyed_generation_record_"
        "unauthenticated_named")
    assert info["stream_seq_lag_trust"] == \
        info["seq_lag_trust"]
