"""Witness20: assuring status-asserted info
downgrades to unknown when generation does not
earn; checkpoint ancestry and current alarms
carry explicit trust naming."""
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
ASSURING = {
    "append_witness_checkpoint_exact": True,
    "pre7_rotation_due": False,
    "legacy_loc": "no_legacy_prefix",
    "append_receipt_migration_window": (
        "anchored_or_unconfigured_"
        "no_migration_window"),
    "pre7_pruned_tombstone_keys":
        "none_or_searchable",
}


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


def test_forged_assuring_info_unknown(tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = _forge(st, alarms=[], **ASSURING)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True)
    assert refusal is None
    for name in ASSURING:
        assert info[name] is None, name
    assert info["append_witness_markers_present"] \
        is None
    assert info["current_alarms"] == []
    assert info["current_alarms_trust"].startswith(
        "unkeyed_consistency_named")


def test_warning_direction_retained(tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = _forge(
        st, pre7_rotation_due=True,
        legacy_loc="loc_unproven_named_bound_"
                   "prefix_only",
        append_receipt_migration_window=(
            "pre_anchor_migration_receipt_"
            "rollback_named_until_first_"
            "anchored_publish_not_closed"),
        pre7_pruned_tombstone_keys=
        "underivable_named",
        append_witness_checkpoint_exact=False)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    assert info["pre7_rotation_due"] is True
    assert "loc_unproven" in info["legacy_loc"]
    assert "rollback_named" in info[
        "append_receipt_migration_window"]
    assert info["pre7_pruned_tombstone_keys"] == \
        "underivable_named"
    assert info["append_witness_checkpoint_exact"] \
        is False


def test_genuine_unkeyed_alarms_trust_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=False,
            authenticated=False)
    assert refusal is None
    assert info["current_alarms_trust"] == (
        "unkeyed_consistency_named_"
        "not_authenticity")
    assert info["pre7_rotation_due"] is None
    assert info["legacy_loc"] is None


def test_unverified_alarms_trust_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = dict(st, alarms=[], **ASSURING)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    assert info["current_alarms_trust"].startswith(
        "generation_unverified_named")
    for name in ASSURING:
        assert info[name] is None, name


def test_opt_in_retains_but_names_trust(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = _forge(st, alarms=[], **ASSURING)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True, max_seq_lag=5,
            require_external_anchor=False)
    assert refusal is None
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"
    assert "operator_opt_in" in \
        info["current_alarms_trust"]
    assert info["legacy_loc"] == "no_legacy_prefix"


def test_keyed_assuring_retained(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    assert info["anchor_seq_status"] == "current"
    assert info["pre7_rotation_due"] is False
    assert info["legacy_loc"] == "no_legacy_prefix"
    assert info["append_witness_markers_present"] \
        is True
    assert info["current_alarms_trust"] == \
        "hmac_keyed_generation"


def test_checkpoint_ancestry_named_unkeyed(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setattr(
        journal, "_checkpoint_ancestry",
        lambda *a, **k: True)
    fake = _forge(st, seen_txids=[])
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    assert info["anchor_head_ancestry"] == (
        "verified_checkpoint_segment_against_"
        "status_not_keyed_generation_named")


def test_require_refusal_specificity_kept(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    fake = _forge(
        st, append_witness="configured_current_keyed",
        state_auth="hmac-sha256",
        **ASSURING)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True)
    assert refusal and "generation" in refusal
    assert info["legacy_loc"] is None
    assert info["append_witness"] == (
        "configured_current_"
        "unauthenticated_named")


def test_breaker_junk_types_no_crash(tmp_path):
    pre, post, st = _setup(tmp_path)
    for edit in ({"restore_scope": 123},
                 {"restore_scope": ["x"]},
                 {"anchor_mode": 123},
                 {"state_auth": {"x": 1}},
                 {"alarms": "all_clear"}):
        fake = _forge(st, **edit)
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, fake, keyed=True,
                authenticated=True)
        assert type(info["restore_scope"]) is str
    fake = _forge(st, alarms="all_clear")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    assert info["current_alarms"] == [
        "status_alarms_junk_unverified_named"]


def test_breaker_arbitrary_clean_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = _forge(
        st,
        restore_scope=(
            "operator_configured_external_"
            "verified_clean"),
        anchor_mode=(
            "external_configured+external_"
            "anchored+witness_anchored"),
        state_auth="hmac-sha256-verified",
        append_witness_domain=(
            "separate_mount_domain_verified"),
        repair_chain="genesis_or_epoch_base",
        pruned_bloom_fp_estimate=0.0,
        append_receipt_anchored_lag=0,
        append_witness_checkpoint_entries=999,
        legacy_prefix_bound_entries=0,
        append_witness=(
            "configured_current_keyed_"
            "shared_writable_named"))
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    for name in ("restore_scope",
                 "current_anchor_mode", "state_auth",
                 "append_witness_domain",
                 "repair_chain"):
        assert info[name].endswith(
            "_unauthenticated_named"), name
    assert info["pruned_bloom_fp_estimate"] is None
    assert info["append_receipt_anchored_lag"] \
        is None
    assert info[
        "append_witness_checkpoint_entries"] is None
    assert info["legacy_prefix_bound_entries"] \
        is None
    assert "shared_writable" in \
        info["append_witness"]
    assert info["restore_scope_bound_alarm"] == \
        "ancestor_restore_unprotected_bound"


def test_breaker_segment_junk_no_crash(tmp_path):
    pre, post, st = _setup(tmp_path)
    for segs in ([{}], [{"upto_seq": 4}],
                 [{"upto_seq": 4, "count": 4,
                   "head": "c" * 64,
                   "name_hashes": [1]}],
                 [{"upto_seq": 4, "count": 4,
                   "head": "c" * 64,
                   "heads": [1, 2]}]):
        fake = _forge(
            st, seen_txids=["d" * 64],
            pruned_segments=segs)
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, fake, keyed=True,
                authenticated=True)
        assert info.get("anchor_head_ancestry") \
            in (None, "unverified")


def test_breaker_opt_in_junk_downgrades(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "junk")
    fake = _forge(st, alarms=[], **ASSURING)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, fake, keyed=True,
            authenticated=True)
    assert refusal
    assert info["legacy_loc"] is None
    assert info["append_witness_checkpoint_exact"] \
        is None
