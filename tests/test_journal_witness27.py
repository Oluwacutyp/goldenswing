"""Witness27: bool/enum diagnostic trust naming
on every return; missing/junk named, never
dressed by keyed/opt-in trust."""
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
    "append_witness_checkpoint_exact_trust",
    "pre7_rotation_due_trust",
    "append_witness_markers_present_trust",
    "legacy_loc_trust",
    "append_receipt_migration_window_trust",
    "pre7_pruned_tombstone_keys_trust",
    "repair_chain_trust",
    "coordinated_snapshot_replay_trust")

CLEAN = {
    "append_witness_checkpoint_exact": True,
    "pre7_rotation_due": False,
    "legacy_loc": "no_legacy_prefix",
    "append_receipt_migration_window":
        "anchored_or_unconfigured_"
        "no_migration_window",
    "pre7_pruned_tombstone_keys":
        "none_or_searchable",
    "repair_chain": "genesis_or_epoch_base",
    "coordinated_snapshot_replay":
        "append_witness_configured_current_"
        "keyed_snapshot_replay_refused"}


def test_bool_enum_trust_unkeyed_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "unkeyed_consistency"), k
        assert "hmac_keyed" not in info[k]
    # witness20 assuring nulling still applies
    assert info["pre7_rotation_due"] is None
    assert info["legacy_loc"] is None
    assert info[
        "append_witness_markers_present"] is None


def test_bool_enum_trust_forged_clean_named(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = _forge(st, **CLEAN)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "unkeyed_consistency"), k
    assert info[
        "append_witness_checkpoint_exact"] is None
    assert info["coordinated_snapshot_replay"] == (
        "append_witness_configured_"
        "unauthenticated_named_not_proof")


def test_bool_enum_trust_unverified_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        dict(st, legacy_loc="no_legacy_prefix",
             repair_chain="genesis_or_epoch_base"),
        keyed=True, authenticated=True)
    # edited status: generation does not verify
    # (genuine values re-asserted still unverified
    # only if generation was keyed/absent; here
    # unkeyed genuine generation verifies, so
    # break it explicitly)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        dict(st, status_generation="0" * 64),
        keyed=True, authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "generation_unverified"), k


def test_bool_enum_trust_opt_in_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = _forge(st, **CLEAN)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "operator_opt_in" in info[k], k
    assert info[
        "append_witness_checkpoint_exact"] is True


def test_bool_enum_trust_keyed_genuine(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    # trust names the generation dimension only;
    # checkpoint False / replay named stay named
    # in their values, never dressed clean.
    for k in TRUSTS:
        assert info[k] == "hmac_keyed_generation", k
    assert info[
        "append_witness_checkpoint_exact"] is False
    assert "named_not_closed" in info[
        "coordinated_snapshot_replay"]


def test_bool_enum_trust_junk_values_named(
        tmp_path, monkeypatch):
    class Sub(str):
        pass
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    for field, bad in (
            ("append_witness_checkpoint_exact",
             "yes"),
            ("append_witness_checkpoint_exact", 1),
            ("pre7_rotation_due", 0),
            ("pre7_rotation_due", "no"),
            ("legacy_loc", "clean"),
            ("legacy_loc", Sub("no_legacy_prefix")),
            ("append_receipt_migration_window",
             "none"),
            ("append_receipt_migration_window",
             Sub("anchored_or_unconfigured_"
                 "no_migration_window")),
            ("pre7_pruned_tombstone_keys",
             "searchable"),
            ("pre7_pruned_tombstone_keys",
             Sub("none_or_searchable")),
            ("repair_chain", "clean"),
            ("repair_chain",
             Sub("genesis_or_epoch_base")),
            ("coordinated_snapshot_replay",
             "refused"),
            ("coordinated_snapshot_replay",
             Sub("append_witness_configured_"
                 "current_keyed_snapshot_"
                 "replay_refused"))):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: bad}),
                keyed=True, authenticated=True)
        assert info[field + "_trust"] == (
            field + "_missing_or_junk_named_"
            "not_authenticity"), (field, bad)
        if isinstance(bad, Sub):
            # subclass enum reads unknown
            assert info[field] is None, field


def test_bool_enum_trust_blocked_and_junk(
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


def test_bool_enum_warning_values_present(
        tmp_path, monkeypatch):
    # Warning-direction values are present, not
    # missing: they carry the trust dimension.
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = _forge(
        st,
        append_witness_checkpoint_exact=False,
        pre7_rotation_due=True,
        legacy_loc="loc_unproven_named_bound_"
                   "prefix_only",
        append_receipt_migration_window=
        "pre_anchor_migration_receipt_rollback_"
        "named_until_first_anchored_publish_"
        "not_closed",
        pre7_pruned_tombstone_keys=
        "underivable_named",
        repair_chain="legacy_base_unverified_named",
        coordinated_snapshot_replay=
        "named_not_closed_external_append_only_"
        "witness_owed")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "operator_opt_in" in info[k], k
        assert "missing_or_junk" not in info[k], k


def test_markers_missing_named_not_dressed(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = dict(st)
    del fake["append_receipt_chain"]
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    assert info[
        "append_witness_markers_present"] is False
    assert info[
        "append_witness_markers_present_trust"
    ] == ("append_witness_markers_present_"
          "missing_or_junk_named_not_authenticity")
