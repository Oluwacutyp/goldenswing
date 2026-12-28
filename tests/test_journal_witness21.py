"""Witness21: at_seq stamps and receipt rollback
window read unknown when generation does not
earn; gates read raw stamps (specificity kept);
bool stamps never dress as int."""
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
STAMPS = (
    "ancestor_placement_at_seq",
    "witness_migration_at_seq",
    "append_witness_migration_at_seq",
    "append_witness_domain_at_seq",
    "append_receipt_at_seq")
ROLLBACK = (
    "anchored_writes_head_in_state_anchor_"
    "coordinated_restore_incl_receipt_and_"
    "pre_anchor_migration_rollback_named_"
    "not_closed")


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


def _stamped(st):
    return _forge(
        st, receipt_rollback_window=ROLLBACK,
        **{k: 1 for k in STAMPS})


def test_forged_stamps_unknown(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _stamped(st), keyed=True,
            authenticated=True)
    assert refusal is None
    for name in STAMPS:
        assert info[name] is None, name
    assert info["receipt_rollback_window"] is None


def test_genuine_unkeyed_stamps_unknown(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _stamped(st), keyed=False,
        authenticated=False)
    for name in STAMPS:
        assert info[name] is None, name
    assert info["receipt_rollback_window"] is None


def test_unverified_stamps_unknown(tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = dict(st, receipt_rollback_window=ROLLBACK,
                **{k: 1 for k in STAMPS})
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    for name in STAMPS:
        assert info[name] is None, name
    assert info["receipt_rollback_window"] is None


def test_opt_in_stamps_retained_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _stamped(st), keyed=True,
            authenticated=True, max_seq_lag=5,
            require_external_anchor=False)
    assert refusal is None
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"
    for name in STAMPS:
        assert info[name] == 1, name
    assert info["receipt_rollback_window"] == ROLLBACK


def test_keyed_stamps_retained(tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    fake = dict(st, receipt_rollback_window=ROLLBACK,
                **{k: 1 for k in STAMPS})
    # Keyed generation over edited status does not
    # verify; genuine keyed status earns its own
    # stamps (None here) and clean status.
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["anchor_seq_status"] == "current"
    assert info["status_info_trust"].startswith(
        "hmac_keyed")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    for name in STAMPS:
        assert info[name] is None, name


def test_bool_stamp_never_int(tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = _forge(
        st, witness_migration_at_seq=True,
        ancestor_placement_at_seq=True)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True, max_seq_lag=5,
        require_external_anchor=False)
    assert info["witness_migration_at_seq"] is None
    assert info["ancestor_placement_at_seq"] is None


def test_require_refusal_specificity_kept(
        tmp_path, monkeypatch):
    # Raw stamps still drive gate refusal order:
    # append require refuses on generation, info
    # stamps unknown, never clean.
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "1")
    fake = _forge(
        st, append_witness="configured_current_keyed",
        state_auth="hmac-sha256",
        receipt_rollback_window=ROLLBACK,
        **{k: 1 for k in STAMPS})
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True)
    assert refusal and "generation" in refusal
    for name in STAMPS:
        assert info[name] is None, name
    assert info["receipt_rollback_window"] is None


def test_opt_in_junk_stamps_downgrade(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _stamped(st), keyed=True,
            authenticated=True)
    assert refusal
    for name in STAMPS:
        assert info[name] is None, name
    assert info["receipt_rollback_window"] is None


def test_breaker_serial_junk_downgrades_refuses(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_"
        "UNAVAILABLE_ATTESTED", "junk")
    for kwargs in ({}, {"require_ancestor_bound": True}):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, _stamped(st), keyed=True,
                authenticated=True, **kwargs)
        assert refusal and "SERIAL" in refusal
        for name in STAMPS:
            assert info[name] is None, name
        assert info["receipt_rollback_window"] is None
