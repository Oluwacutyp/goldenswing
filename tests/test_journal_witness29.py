"""Witness29: mode/auth/basis/window diagnostic
trust naming on every return; missing/junk
named, never dressed by keyed/opt-in trust."""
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
    "current_anchor_mode_trust",
    "state_auth_trust",
    "lag_basis_trust",
    "receipt_rollback_window_trust",
    "status_generation_auth_trust",
    "status_generation_window_trust",
    "identical_copy_window_trust",
    "post_final_window_trust")

CLEAN = {
    "anchor_mode":
        "external_anchored[hmac-sha256]+"
        "external_configured_env",
    "state_auth": "hmac-sha256"}


def test_mode_window_trust_unkeyed_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "unkeyed_consistency"), k
        assert "hmac_keyed" not in info[k]


def test_mode_window_trust_forged_clean_named(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = _forge(st, **CLEAN)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "unkeyed_consistency"), k
    # witness19/20 downgrade still applies
    assert info["state_auth"].endswith(
        "_unauthenticated_named") or \
        "claimed" in info["state_auth"]


def test_mode_window_trust_unverified_named(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        dict(st, status_generation="0" * 64),
        keyed=True, authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "generation_unverified"), k


def test_mode_window_trust_opt_in_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = _forge(st, **CLEAN)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "operator_opt_in" in info[k], k
    assert info["state_auth"] == "hmac-sha256"


def test_mode_window_trust_keyed_genuine(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    for k in TRUSTS:
        assert info[k] == "hmac_keyed_generation", k
    # warning windows stay named in their values
    assert "not_closed" in \
        info["identical_copy_window"]
    assert "not_closed" in info["post_final_window"]


def test_mode_window_trust_junk_values_named(
        tmp_path, monkeypatch):
    class Sub(str):
        pass
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    for field, info_field, bad in (
            ("anchor_mode", "current_anchor_mode",
             "clean_external"),
            ("anchor_mode", "current_anchor_mode",
             "external_clean"),
            ("anchor_mode", "current_anchor_mode",
             None),
            ("anchor_mode", "current_anchor_mode", 0),
            ("anchor_mode", "current_anchor_mode",
             Sub("external_anchored[hmac-sha256]")),
            ("anchor_mode", "current_anchor_mode",
             "external_anchored[hmac-sha256]+clean"),
            ("state_auth", "state_auth", "hmac_clean"),
            ("state_auth", "state_auth", None),
            ("state_auth", "state_auth",
             Sub("hmac-sha256")),
            ("state_auth", "state_auth",
             "hmac-sha256+clean"),
            ("receipt_rollback_window",
             "receipt_rollback_window", "closed"),
            ("receipt_rollback_window",
             "receipt_rollback_window", None),
            ("status_generation_auth",
             "status_generation_auth", "hmac_clean"),
            ("status_generation_window",
             "status_generation_window", "closed"),
            ("status_generation_auth",
             "status_generation_auth",
             Sub("hmac-sha256"))):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: bad}),
                keyed=True, authenticated=True)
        assert info[info_field + "_trust"] == (
            info_field + "_missing_or_junk_named_"
            "not_authenticity"), (field, bad)


def test_mode_window_trust_blocked_and_junk(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _forge(st, **CLEAN),
            keyed=True, authenticated=True)
    assert refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "not_earned_junk_knob_or_blocked"), k
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS")
    # falsy junk blocked voids trust (no refusal:
    # falsy blocked never refused)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(st, blocked=[]),
        keyed=True, authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "not_earned_junk_knob_or_blocked"), k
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


def test_mode_window_breaker_cases(
        tmp_path, monkeypatch):
    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    # evil-eq never crashes info construction
    for field, info_field in (
            ("anchor_mode", "current_anchor_mode"),
            ("state_auth", "state_auth"),
            ("receipt_rollback_window",
             "receipt_rollback_window"),
            ("status_generation_auth",
             "status_generation_auth"),
            ("status_generation_window",
             "status_generation_window")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        assert "missing_or_junk" in \
            info[info_field + "_trust"], field
    # warning values are present, not missing
    fake = _forge(
        st,
        anchor_mode="anchor_genesis_unverified+"
                    "external_optout_in_dir_only",
        state_auth="unauthenticated_no_key")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "missing_or_junk" not in info[k], k


def test_mode_window_missing_not_masked(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    for field, info_field in (
            ("anchor_mode", "current_anchor_mode"),
            ("state_auth", "state_auth"),
            ("receipt_rollback_window",
             "receipt_rollback_window"),
            ("status_generation_auth",
             "status_generation_auth"),
            ("status_generation_window",
             "status_generation_window")):
        fake = dict(st)
        del fake[field]
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, fake, keyed=True,
                authenticated=True)
        assert info[info_field + "_trust"] == (
            info_field + "_missing_or_junk_named_"
            "not_authenticity"), field


def test_mode_window_breaker_regressions(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    # Arbitrary clean segments are junk even when
    # they contain a producer token substring.
    for bad in ("anchored_clean", "xanchoredx",
                "not_unanchored_clean",
                "anchored[evil]", "hmac-sha256",
                "fork_clean", "cleanmissingclean",
                "dir_and_clean", "home_clean",
                "external_anchored[hmac-sha256]+"
                "anchored_totally_clean"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, anchor_mode=bad,
                       state_auth="hmac-sha256"),
                keyed=True, authenticated=True)
        assert info["current_anchor_mode_trust"] == (
            "current_anchor_mode_missing_or_junk_"
            "named_not_authenticity"), bad
    # Genuine producer segment is present, not junk.
    fake = _forge(
        st, anchor_mode=st["anchor_mode"] +
        "+pre7_pruned_keys_underivable_named")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    assert "operator_opt_in" in \
        info["current_anchor_mode_trust"]
    # Empty blocked is falsy junk: voids witness29
    # and witness28 trusts alike.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        _forge(st, blocked="", **CLEAN),
        keyed=True, authenticated=True)
    for k in TRUSTS + (
            "restore_scope_trust",
            "append_witness_trust",
            "append_receipt_domain_trust"):
        assert info[k].startswith(
            "not_earned_junk_knob_or_blocked"), k
