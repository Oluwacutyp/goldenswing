"""Witness31: append/serial knob, bound alarm,
ancestry, pruned overlap and disarm trust naming
on every return; config never dressed, alarm
absence never clean, late values rename trust."""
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
ALLOW = "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_REQUIRE_GATES"
CONFIG = "operator_config_named_not_status_authenticity"
VOID = ("not_earned_junk_knob_or_blocked_"
        "named_not_authenticity")
CONFIG_TRUSTS = (
    "require_append_witness_trust",
    "require_append_domain_trust",
    "require_append_receipt_trust",
    "placement_serial_unavailable_attested_trust")
TRUSTS = CONFIG_TRUSTS + (
    "restore_scope_disarmed_explicit_trust",
    "restore_scope_bound_alarm_trust",
    "anchor_head_ancestry_trust",
    "pruned_segment_overlap_trust")


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)


def _setup(tmp_path, keyed=False, monkeypatch=None,
           extra=1):
    if keyed:
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    d = tmp_path / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    for i in range(extra):
        journal.publish_files(
            d, [(f"{chr(98 + i)}.json", b"v3")])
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


def test_append_knob_trust_unkeyed_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in CONFIG_TRUSTS:
        assert info[k] == CONFIG, k
    assert info["require_append_witness"] is False
    assert info["require_append_domain"] is False
    assert info["require_append_receipt"] is False
    assert info["placement_serial_unavailable_"
                "attested"] is False
    assert info["restore_scope_disarmed_explicit"] \
        is False
    # Not earning: bound downgraded, alarm present
    # carrying the unkeyed dimension.
    assert info["restore_scope_bound_alarm"] == \
        "ancestor_restore_unprotected_bound"
    assert info["restore_scope_bound_alarm_trust"] \
        .startswith("unkeyed_consistency")
    assert info["anchor_head_ancestry"].startswith(
        "verified_against_status")
    assert info["anchor_head_ancestry_trust"] \
        .startswith("unkeyed_consistency")
    assert info["pruned_segment_overlap"] is None
    assert info["pruned_segment_overlap_trust"] == (
        "pruned_segment_overlap_not_applicable_"
        "named_not_authenticity")
    assert info["restore_scope_disarmed_explicit_"
                "trust"] == CONFIG


def test_append_knob_trust_keyed_not_dressed(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    for k in CONFIG_TRUSTS:
        assert info[k] == CONFIG, k
    assert info["anchor_head_ancestry"] == "verified"
    assert info["anchor_head_ancestry_trust"] == \
        "hmac_keyed_generation"
    # Earning weak scope: alarm absent is weaker
    # bound, never clean, even keyed.
    assert info["restore_scope_bound_alarm"] is None
    assert info["restore_scope_bound_alarm_trust"] \
        .startswith(
            "restore_scope_bound_alarm_absent_"
            "weaker_bound_named_not_clean_")


def test_append_knob_trust_opt_in_not_dressed(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_"
        "UNAVAILABLE_ATTESTED", "1")
    fake = _forge(
        st, restore_scope="operator_configured_"
        "external")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in CONFIG_TRUSTS:
        assert info[k] == CONFIG, k
    assert info["placement_serial_unavailable_"
                "attested"] is True
    # Clean scope earns under opt-in: alarm present
    # (dir+parent bound only), trust names opt-in.
    assert info["restore_scope_bound_alarm"] == \
        "ancestor_restore_unprotected_bound"
    assert "operator_opt_in" in info[
        "restore_scope_bound_alarm_trust"]
    assert info["anchor_head_ancestry"] == "verified"
    assert "operator_opt_in" in info[
        "anchor_head_ancestry_trust"]
    assert "hmac_keyed" not in info[
        "anchor_head_ancestry_trust"]


def test_append_knob_armed_implies_witness(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    for env, dom, rec in (
            ("GS_PUBLISH_JOURNAL_REQUIRE_APPEND_"
             "DOMAIN", True, False),
            ("GS_PUBLISH_JOURNAL_REQUIRE_APPEND_"
             "RECEIPT", False, True),
            ("GS_PUBLISH_JOURNAL_REQUIRE_APPEND_"
             "WITNESS", False, False)):
        monkeypatch.setenv(env, "1")
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, st, keyed=False,
                authenticated=False)
        assert refusal, env
        assert info["require_append_witness"] is True
        assert info["require_append_domain"] is dom
        assert info["require_append_receipt"] is rec
        for k in CONFIG_TRUSTS:
            assert info[k] == CONFIG, (k, env)
        # Early gate refusal: late diagnostics
        # unknown named, never absent-as-clean.
        assert info["restore_scope_disarmed_"
                    "explicit"] is None
        assert info["restore_scope_disarmed_"
                    "explicit_trust"] == (
            "restore_scope_disarmed_explicit_"
            "missing_or_junk_named_"
            "not_authenticity")
        assert info["anchor_head_ancestry"] is None
        assert info["anchor_head_ancestry_trust"] == (
            "anchor_head_ancestry_missing_or_junk_"
            "named_not_authenticity")
        monkeypatch.delenv(env)


def test_append_knob_trust_junk_voids(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    for env in (
            "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_"
            "WITNESS",
            "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_"
            "DOMAIN",
            "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_"
            "RECEIPT",
            "GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_"
            "UNAVAILABLE_ATTESTED"):
        monkeypatch.setenv(env, "junk")
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, st, keyed=True,
                authenticated=True)
        assert refusal, env
        for k in TRUSTS:
            assert info[k] == VOID, (k, env)
        monkeypatch.delenv(env)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN",
        "junk")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st)
    assert info["require_append_witness"] is None
    assert info["require_append_domain"] is None
    assert info["require_append_receipt"] is False


def test_append_knob_trust_blocked_and_early(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    for bad in ("x", "", [], 0):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, blocked=bad),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k] == VOID, (k, bad)
    # Falsy blocked: late ancestry value lands but
    # trust stays void, never hmac-dressed.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(st, blocked=""),
        keyed=True, authenticated=True)
    assert info["anchor_head_ancestry"] != "verified"
    assert info["anchor_head_ancestry_trust"] == VOID
    for status in ("junk", None):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status)
        assert refusal
        for k in TRUSTS:
            assert info[k], k
            assert info[k] != "hmac_keyed_generation"
        assert info["anchor_head_ancestry"] is None
        assert info["pruned_segment_overlap"] is None


def test_disarm_and_pruned_overlap_trust(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    alarms, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True, require_current=True,
            require_external_anchor=False)
    assert info["restore_scope_disarmed_explicit"] \
        is True
    assert info["restore_scope_disarmed_explicit_"
                "trust"] == (
        "operator_config_disarm_named_"
        "hmac_keyed_generation")
    assert "restore_scope_disarmed_explicit" in alarms
    # Pruned overlap: no-overlap False downgrades
    # unknown unkeyed, stays False named opt-in;
    # overlap True warning carries dimension.
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_KEY", raising=False)
    pre, post, st = _setup(tmp_path / "p", extra=5)
    for names, opt, want, trust_part in (
            (["b.json"], False, None, "missing_or_junk"),
            (["b.json"], True, False, "operator_opt_in"),
            (["a.json"], False, True,
             "unkeyed_consistency"),
            (["a.json"], True, True, "operator_opt_in")):
        if opt:
            monkeypatch.setenv(ALLOW, "1")
        else:
            monkeypatch.delenv(ALLOW, raising=False)
        fake = copy.deepcopy(st)
        upto = st["seq"] - 1
        fake["seen_name_hashes"] = \
            st["seen_name_hashes"][-1:]
        fake["pruned_segments"] = [{
            "upto_seq": upto,
            "entries": [{"name_hashes":
                         journal.name_hashes(names)}
                        for _ in range(upto)]}]
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(fake),
                keyed=False, authenticated=False)
        assert info["pruned_segment_overlap"] is want, \
            (names, opt)
        assert trust_part in info[
            "pruned_segment_overlap_trust"], (names, opt)
        assert info["lag_basis"].startswith(
            "stream_names_pruned_segment")


def test_append_knob_breaker_regressions(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    # Junk scope earning under opt-in: alarm absent
    # is junk-named, never weaker-bound dressed.
    monkeypatch.setenv(ALLOW, "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        _forge(st, restore_scope="clean_external"),
        keyed=False, authenticated=False)
    assert info["restore_scope_bound_alarm"] is None
    assert info["restore_scope_bound_alarm_trust"] == (
        "restore_scope_bound_alarm_missing_or_junk_"
        "named_not_authenticity")
    monkeypatch.delenv(ALLOW)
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
            assert info[k] == VOID, k
    # Single-read knob env: mutation mid-call via
    # evil status key cannot desync append gate.
    class K:
        def __hash__(self):
            return hash("blocked")

        def __eq__(self, other):
            if other == "blocked":
                os.environ[
                    "GS_PUBLISH_JOURNAL_REQUIRE_"
                    "APPEND_DOMAIN"] = "0"
            return False
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            None, None, {K(): 1})
    assert refusal and "junk" in refusal
    assert info["require_append_domain"] is None
    for k in TRUSTS:
        assert info[k] == VOID, k
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN",
        raising=False)

    # Evil status key flipping non-snapshot env
    # (ALLOW / journal key) mid-call never dresses
    # generation as opt-in or HMAC: snapshot first.
    class EvilKey:
        armed = False
        env = {}
        def __hash__(self):
            return hash("blocked")
        def __eq__(self, other):
            if other == "blocked" and EvilKey.armed:
                os.environ.update(EvilKey.env)
            return other == "blocked"
    def _evil_status(base):
        fake = {k: v for k, v in base.items()
                if k != "blocked"}
        fake[EvilKey()] = base.get("blocked")
        return fake
    fake = _evil_status(_forge(
        st, restore_scope="operator_configured_"
        "external"))
    EvilKey.env = {ALLOW: "1"}
    EvilKey.armed = True
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    EvilKey.armed = False
    assert info["allow_unkeyed_require_gates"] is False
    assert info["anchor_head_ancestry"] != "verified"
    assert "operator_opt_in" not in info[
        "anchor_head_ancestry_trust"]
    assert info["restore_scope_bound_alarm"] == \
        "ancestor_restore_unprotected_bound"
    monkeypatch.delenv(ALLOW, raising=False)
    fake = _evil_status(dict(
        st, status_generation_auth="hmac-sha256",
        status_generation_window=journal.
        _GEN_WINDOW_KEYED))
    fake["status_generation"] = journal.\
        _status_generation_value(
            fake, journal._journal_key(b"A" * 40)[0])
    EvilKey.env = {"GS_PUBLISH_JOURNAL_KEY": "A" * 40}
    EvilKey.armed = True
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    EvilKey.armed = False
    assert info["status_generation_keyed"] is False
    assert info["anchor_head_ancestry"] != "verified"
    assert info["anchor_head_ancestry_trust"] != \
        "hmac_keyed_generation"
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_KEY", raising=False)
    # Falsy blocked opt-in: display downgrades,
    # clean values never land beside void trust.
    monkeypatch.setenv(ALLOW, "1")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        _forge(st, blocked="",
               restore_scope="operator_configured_"
               "external"),
        keyed=False, authenticated=False)
    assert info["anchor_head_ancestry"] != "verified"
    assert info["restore_scope_bound_alarm"] == \
        "ancestor_restore_unprotected_bound"
    for k in TRUSTS:
        assert info[k] == VOID, k
    monkeypatch.delenv(ALLOW)
    # Junk scope not earning: alarm trust junk.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        _forge(st, restore_scope="clean_external"),
        keyed=False, authenticated=False)
    assert info["restore_scope_bound_alarm_trust"] == (
        "restore_scope_bound_alarm_missing_or_junk_"
        "named_not_authenticity")
    # Disarm given but not evaluated: None named.
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=False,
            authenticated=False, require_current=True,
            require_external_anchor=False)
    assert refusal
    assert info["restore_scope_disarmed_explicit"] \
        is None
