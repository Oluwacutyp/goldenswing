"""Witness30: policy/generation/knob trust
naming on every return; operator config never
dressed as status authenticity; junk named."""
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
CONFIG = "operator_config_named_not_status_authenticity"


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


CONFIG_TRUSTS = (
    "stale_policy_trust",
    "stale_policy_source_trust",
    "allow_unkeyed_require_gates_trust",
    "require_external_anchor_trust",
    "require_ancestor_bound_trust")
GEN_TRUSTS = (
    "status_generation_verified_trust",
    "status_generation_keyed_trust",
    "status_generation_gate_trust")
TRUSTS = CONFIG_TRUSTS + GEN_TRUSTS


def test_policy_knob_trust_unkeyed_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in CONFIG_TRUSTS:
        assert info[k] == CONFIG, k
    for k in GEN_TRUSTS:
        assert info[k].startswith(
            "unkeyed_consistency"), k
        assert "hmac_keyed" not in info[k]
    assert info["require_external_anchor"] is False
    assert info["require_ancestor_bound"] is False
    assert info["allow_unkeyed_require_gates"] \
        is False


def test_policy_knob_trust_keyed_config_not_dressed(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True,
            require_current=True)
    assert info["stale_policy"] == "require_current"
    assert info["stale_policy_source"] == "explicit"
    for k in CONFIG_TRUSTS:
        assert info[k] == CONFIG, k
    for k in GEN_TRUSTS:
        assert info[k] == "hmac_keyed_generation", k


def test_policy_knob_trust_opt_in_config_not_dressed(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(st), keyed=False,
        authenticated=False, max_seq_lag=5)
    assert info["stale_policy"] == "max_seq_lag_5"
    assert info["allow_unkeyed_require_gates"] is True
    for k in CONFIG_TRUSTS:
        assert info[k] == CONFIG, k
    for k in GEN_TRUSTS:
        assert "operator_opt_in" in info[k], k


def test_policy_knob_trust_unverified_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        dict(st, status_generation="0" * 64),
        keyed=True, authenticated=True)
    for k in GEN_TRUSTS:
        assert info[k].startswith(
            "generation_unverified"), k
    for k in CONFIG_TRUSTS:
        assert info[k] == CONFIG, k
    assert info["status_generation_verified"] is False
    assert info["status_generation_keyed"] is False


def test_policy_knob_trust_junk_source_named(
        tmp_path, monkeypatch):
    class Sub(str):
        pass

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    for bad in ("clean_explicit", "explicit_clean",
                "", 0, [], Sub("explicit"),
                Boom("explicit"), 1, True):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, st, keyed=True,
                authenticated=True,
                _stale_source=bad)
        assert info["stale_policy_source_trust"] == (
            "stale_policy_source_missing_or_junk_"
            "named_not_authenticity"), bad


def test_policy_knob_trust_junk_knobs_void(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    cases = (
        ({"require_current": "yes"}, {}),
        ({"max_seq_lag": -1}, {}),
        ({"max_seq_lag": 1000001}, {}),
        ({"require_external_anchor": "yes"}, {}),
        ({"require_ancestor_bound": 1}, {}),
        ({}, {ALLOW: "junk"}),
        ({}, {"GS_PUBLISH_JOURNAL_REQUIRE_CURRENT":
              "junk"}),
        ({}, {"GS_PUBLISH_JOURNAL_MAX_SEQ_LAG":
              "9999999"}),
        ({}, {"GS_PUBLISH_JOURNAL_REQUIRE_"
              "EXTERNAL_ANCHOR": "junk"}),
        ({}, {"GS_PUBLISH_JOURNAL_REQUIRE_"
              "ANCESTOR_BOUND": "junk"}))
    for kwargs, env in cases:
        for name, val in env.items():
            monkeypatch.setenv(name, val)
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, st, keyed=True,
                authenticated=True, **kwargs)
        assert refusal, (kwargs, env)
        for k in TRUSTS:
            assert info[k].startswith(
                "not_earned_junk_knob_or_blocked"), \
                (k, kwargs, env)
        for name in env:
            monkeypatch.delenv(name)


def test_policy_knob_trust_blocked_and_early(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    for status, kwargs in (
            (_forge(st, blocked="x"), {}),
            (_forge(st, blocked=""), {}),
            (_forge(st, blocked=[]), {}),
            (_forge(st, blocked=0), {}),
            (st, {"keyed": "yes"}),
            ("junk", {}), (None, {})):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status, **kwargs)
        for k in TRUSTS:
            assert info[k], k
            assert info[k] != \
                "hmac_keyed_generation", k
            assert info[k] != CONFIG or \
                status in ("junk", None), k
    # require values resolved on early scope refusal:
    # ancestor knob known before its late gate.
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=False,
            authenticated=False,
            require_external_anchor=True,
            require_ancestor_bound=True)
    assert refusal
    assert info["require_external_anchor"] is True
    assert info["require_ancestor_bound"] is True
    for k in CONFIG_TRUSTS:
        assert info[k] == CONFIG, k


def test_policy_knob_breaker_regressions(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    # Genuine producer policy/source pairs only:
    # incoherent pairs and "env" are junk-named.
    for kwargs, src in (
            ({}, "default_alarm"), ({}, "env_off"),
            ({}, "explicit_veto_env"),
            ({"require_current": True}, "explicit"),
            ({"require_current": True},
             "env_persistent"),
            ({"max_seq_lag": 5}, "explicit"),
            ({"max_seq_lag": 5}, "env_persistent"),
            ({"max_seq_lag": 5},
             "explicit_veto_env")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, st, keyed=False,
                authenticated=False,
                _stale_source=src, **kwargs)
        assert info["stale_policy_source_trust"] \
            == CONFIG, (kwargs, src)
    for kwargs, src in (
            ({}, "env"), ({}, "explicit"),
            ({}, "env_persistent"),
            ({"require_current": True},
             "default_alarm"),
            ({"require_current": True},
             "explicit_veto_env"),
            ({"max_seq_lag": 5}, "env_off"),
            ({"max_seq_lag": 5}, "default_alarm")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, st, keyed=False,
                authenticated=False,
                _stale_source=src, **kwargs)
        assert info["stale_policy_source_trust"] == (
            "stale_policy_source_missing_or_junk_"
            "named_not_authenticity"), (kwargs, src)
    # Lag bounds: 0 and 1000000 genuine policies.
    for lag in (0, 1000000):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, st, keyed=False,
                authenticated=False, max_seq_lag=lag)
        assert info["stale_policy"] == \
            f"max_seq_lag_{lag}"
        assert info["stale_policy_trust"] == CONFIG
    # Empty blocked voids witness30 and prior trusts.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(st, blocked=""),
        keyed=True, authenticated=True)
    for k in TRUSTS + (
            "current_anchor_mode_trust",
            "restore_scope_trust"):
        assert info[k].startswith(
            "not_earned_junk_knob_or_blocked"), k
    # Evil/subclass blocked never crashes, voids.
    class BS(str):
        def __bool__(self):
            raise RuntimeError("boom")

    class Evil:
        def __bool__(self):
            raise RuntimeError("boom")
    for bad in (BS("x"), BS(""), Evil(), [Evil()]):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, {"blocked": bad})
        for k in TRUSTS:
            assert info[k].startswith(
                "not_earned_junk_knob_or_blocked"), k
    # Single-read knob env: mutation mid-call via
    # evil status key cannot desync gate/refusal.
    class K:
        def __hash__(self):
            return hash("blocked")

        def __eq__(self, other):
            if other == "blocked":
                os.environ[
                    "GS_PUBLISH_JOURNAL_REQUIRE_"
                    "EXTERNAL_ANCHOR"] = "0"
            return False
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            None, None, {K(): 1})
    assert refusal and "junk" in refusal
    assert info["require_external_anchor"] is None
    for k in TRUSTS:
        assert info[k].startswith(
            "not_earned_junk_knob_or_blocked"), k
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR",
        raising=False)
