"""Witness18: require gates earn only on HMAC-keyed
status_generation; unkeyed consistency refuses
unless explicit named operator opt-in."""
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


def _unkeyed(tmp_path):
    d = tmp_path / "u" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    assert st["status_generation_auth"].startswith(
        "unkeyed_consistency")
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return d, pre, post, st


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


def test_unkeyed_genuine_require_current_refuses(
        tmp_path):
    _d, pre, post, st = _unkeyed(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, require_current=True)
    assert refusal and "unkeyed" in refusal
    assert info["status_generation_verified"] is True
    assert info["status_generation_keyed"] is False
    assert info["allow_unkeyed_require_gates"] is False


def test_unkeyed_forged_external_refuses(tmp_path):
    _d, pre, post, st = _unkeyed(tmp_path)
    fake = _forge(
        st, alarms=[],
        restore_scope="operator_configured_external",
        restore_scope_bound="dir_and_parent_only")
    assert journal._status_generation_ok(fake)
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, fake, require_external_anchor=True)
    assert refusal and "unkeyed" in refusal


def test_unkeyed_max_lag_and_append_refuse(
        tmp_path, monkeypatch):
    _d, pre, post, st = _unkeyed(tmp_path)
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, max_seq_lag=5)
    assert refusal and "unkeyed" in refusal
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "1")
    fake = _forge(
        st, alarms=[],
        append_witness="configured_current_keyed",
        state_auth="hmac-sha256")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    # Witness19: forged append value downgrades in
    # info, so refusal names unauthenticated.
    assert refusal and ("unkeyed" in refusal or
                        "unauthenticated" in refusal)


def test_opt_in_named_passes(tmp_path, monkeypatch):
    _d, pre, post, st = _unkeyed(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, max_seq_lag=5,
            require_external_anchor=False)
    assert refusal is None
    assert info["allow_unkeyed_require_gates"] is True
    assert info["status_generation_keyed"] is False
    assert info["anchor_seq_status"].endswith(
        "_unauthenticated")


def test_junk_opt_in_refuses_armed(
        tmp_path, monkeypatch):
    _d, pre, post, st = _unkeyed(tmp_path)
    monkeypatch.setenv(ALLOW, "yes")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, require_current=True)
    assert refusal and "junk" in refusal
    assert info["allow_unkeyed_require_gates"] is None


def test_alarm_only_unkeyed_named(tmp_path):
    _d, pre, post, st = _unkeyed(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(pre, post, st)
    assert refusal is None
    assert info["anchor_seq_status"].endswith(
        "_unauthenticated")
    assert info["status_generation_gate"].startswith(
        "alarm_only_named_not_gated")


def test_keyed_genuine_require_passes(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    d = tmp_path / "k" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True, max_seq_lag=5,
            require_external_anchor=False)
    assert refusal is None
    assert info["status_generation_keyed"] is True


def test_keyed_explicit_key_no_env_passes(tmp_path,
                                          monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    d = tmp_path / "k" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True, max_seq_lag=5,
            require_external_anchor=False, key=KEY)
    assert refusal is None
    assert info["status_generation_keyed"] is True


def test_breaker_junk_knob_gate_naming(
        tmp_path, monkeypatch):
    _d, pre, post, st = _unkeyed(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR",
        "yes")
    _a, refusal, info = \
        journal.anchor_record_seq_check(pre, post, st)
    assert refusal and "junk" in refusal
    assert info["status_generation_gate"].startswith(
        "junk_require_knob")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, require_ancestor_bound=1)
    assert refusal and "junk" in refusal
    assert info["status_generation_gate"].startswith(
        "junk_require_knob")


def test_breaker_early_refusal_info_named(
        tmp_path, monkeypatch):
    _d, pre, post, st = _unkeyed(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, require_current=True,
            require_external_anchor=False)
    assert refusal and "unkeyed" in refusal
    assert info["anchor_seq_status"] == (
        "not_evaluated_generation_require_refused")
    assert info["current_seq"] == st["seq"]
    assert info["require_append_witness"] is True
    assert info["require_append_domain"] is False
    assert info["require_append_receipt"] is False


def test_breaker_junk_opt_in_alarm_only_refuses(
        tmp_path, monkeypatch):
    _d, pre, post, st = _unkeyed(tmp_path)
    monkeypatch.setenv(ALLOW, "yes")
    _a, refusal, info = \
        journal.anchor_record_seq_check(pre, post, st)
    assert refusal and "junk" in refusal
    assert info["status_generation_gate"].startswith(
        "junk_require_knob")


def test_breaker_truthy_flags_refuse(tmp_path):
    _d, pre, post, st = _unkeyed(tmp_path)
    for kw in ({"keyed": 1, "authenticated": True},
               {"keyed": True,
                "authenticated": "yes"}):
        _a, refusal, _i = \
            journal.anchor_record_seq_check(
                pre, post, st, **kw)
        assert refusal and "exact bool" in refusal
