"""Witness19: clean current/stale naming earns only
authenticated + HMAC-keyed generation; unkeyed or
unverified status names unauthenticated and
earning-looking info values downgrade."""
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
    journal.publish_files(d, [("b.json", b"v3")])
    st = journal.anchor_status(d)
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


def test_authenticated_unkeyed_not_clean(tmp_path):
    _d, pre, post, st = _unkeyed(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"
    assert info["status_info_trust"].startswith(
        "unkeyed_consistency_named")


def test_authenticated_forged_not_clean(tmp_path):
    _d, pre, post, st = _unkeyed(tmp_path)
    fake = _forge(
        st, alarms=[], state_auth="hmac-sha256",
        restore_scope="operator_configured_external",
        restore_scope_bound="dir_and_parent_only",
        restore_ancestor_placement=(
            "earned_separate_mount_domain"),
        ancestor_placement_attestation=(
            "operator_attested_labels_"
            "not_restore_domain_proof"),
        append_witness="configured_current_keyed",
        append_receipt="configured_current_keyed")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"
    assert info["restore_scope_bound"].startswith(
        "none_parent_restore_unprotected")
    assert info["restore_ancestor_placement"] == \
        "unverified"
    assert info["ancestor_placement_attestation"] == \
        "none_or_disclosure_only"
    assert info["append_witness"] == \
        "configured_current_unauthenticated_named"
    assert info["append_receipt"] == \
        "configured_current_unauthenticated_named"


def test_unverified_authenticated_named(tmp_path):
    _d, pre, post, st = _unkeyed(tmp_path)
    fake = dict(st, alarms=[])  # stale generation
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["anchor_seq_status"] == (
        "current_unauthenticated_"
        "generation_unverified")
    assert info["status_info_trust"].startswith(
        "generation_unverified_named")


def test_opt_in_still_unauthenticated(
        tmp_path, monkeypatch):
    _d, pre, post, st = _unkeyed(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True, max_seq_lag=5,
            require_external_anchor=False)
    assert refusal is None
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"
    assert "operator_opt_in" in \
        info["status_info_trust"]


def test_keyed_authenticated_clean(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    d = tmp_path / "k" / "pub"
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
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["anchor_seq_status"] == "current"
    assert info["status_info_trust"] == \
        "hmac_keyed_generation_authenticated"


def test_keyed_unauthenticated_not_clean(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    d = tmp_path / "k" / "pub"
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
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=False)
    assert refusal is None
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"


def test_stale_unkeyed_authenticated_named(tmp_path):
    _d, pre, post, st = _unkeyed(tmp_path)
    journal.publish_files(_d, [("a.json", b"v4")])
    st = journal.anchor_status(_d)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["anchor_seq_status"] == \
        "stale_seq_unauthenticated"


def test_downgrade_keeps_refusal_specific(
        tmp_path, monkeypatch):
    # Info downgrade is display-only: gates read raw
    # values so require-append refusal names the
    # generation failure, not the downgraded label,
    # and still refuses (never earns).
    _d, pre, post, st = _unkeyed(tmp_path)
    fake = _forge(
        st, append_witness="configured_current_keyed",
        append_witness_migration_at_seq=None)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True)
    assert refusal and (
        "unauthenticated" in refusal
        or "generation" in refusal)
    assert "configured_current_unauthenticated" \
        not in refusal
    assert info["append_witness"] == \
        "configured_current_unauthenticated_named"


def test_trust_authenticated_wording_earned(
        tmp_path, monkeypatch):
    # Breaker: keyed generation alone never names
    # trust authenticated; record flag must be True.
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    d = tmp_path / "k" / "pub"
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
    for auth in (False, 1, "yes", None):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, st, keyed=True,
                authenticated=auth)
        assert info["status_info_trust"] == (
            "hmac_keyed_generation_record_"
            "unauthenticated_named"), auth


def test_retained_earning_info_downgrades(tmp_path):
    # Breaker: forged earning scope/state/domains/
    # replay/repair/generation-auth all name
    # unauthenticated without keyed generation.
    _d, pre, post, st = _unkeyed(tmp_path)
    fake = _forge(
        st, state_auth="hmac-sha256",
        anchor_mode=(
            "external_configured+external_"
            "anchored[hmac-sha256]"),
        restore_scope="operator_configured_external",
        append_witness_domain=(
            "earned_separate_mount_domain_"
            "attested_not_restore_domain_proof"),
        append_receipt_domain=(
            "earned_separate_mount_domain_"
            "attested_not_restore_domain_proof"),
        coordinated_snapshot_replay=(
            "append_witness_configured_current_"
            "keyed_snapshot_replay_refused"),
        repair_chain="recomputed_current_epoch",
        status_generation_auth="hmac-sha256",
        status_generation_window=(
            "hmac_key_holder_authenticity_"
            "unkeyed_recompute_forgery_named"))
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["restore_scope"].endswith(
        "_unauthenticated_named")
    assert "claimed" in info["state_auth"]
    assert info["current_anchor_mode"].endswith(
        "_unauthenticated_named")
    assert info["append_witness_domain"].endswith(
        "_unauthenticated_named")
    assert info["append_receipt_domain"].endswith(
        "_unauthenticated_named")
    assert info["coordinated_snapshot_replay"] == (
        "append_witness_configured_"
        "unauthenticated_named_not_proof")
    assert info["repair_chain"].endswith(
        "_unauthenticated_named")
    assert "claimed" in \
        info["status_generation_auth"]
    assert "unverified" in \
        info["status_generation_window"]
    assert info["anchor_head_ancestry"] != "verified"
