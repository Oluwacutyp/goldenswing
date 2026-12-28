"""Witness38: window conjunction, receipt
migration window, domain geometry, state
auth vs generation and mode-segment
coherence trust naming on every return;
incoherent name incoherent, junk/absent
missing, junk/blocked void."""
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
VOID = ("not_earned_junk_knob_or_blocked_"
        "named_not_authenticity")
TRUSTS = (
    "window_conjunction_coherence_trust",
    "receipt_migration_window_anchor_"
    "coherence_trust",
    "append_receipt_domain_geometry_"
    "coherence_trust",
    "state_auth_generation_coherence_trust",
    "pre7_mode_segment_due_coherence_trust",
    "repair_legacy_mode_segment_chain_"
    "coherence_trust",
    "segment_replay_mode_segments_"
    "coherence_trust",
    "legacy_schema_mode_seq_auth_"
    "coherence_trust")


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)


def _setup(tmp_path, keyed=False, monkeypatch=None,
           configured=False):
    if keyed or configured:
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    if configured:
        log = tmp_path / "b" / "append.log"
        log.parent.mkdir(parents=True)
        os.chmod(log.parent, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
            str(log))
        rec = tmp_path / "c" / "receipts"
        rec.mkdir(parents=True)
        os.chmod(rec, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
            str(rec) + "/")
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    for i in range(5):
        journal.publish_files(
            d, [(f"{chr(98 + i)}.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return pre, post, st, tx


def _forge(st, **edit):
    fake = dict(st, **edit)
    fake["status_generation"] = hashlib.sha256(
        json.dumps(
            {k: fake.get(k) for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    return fake



def test_coherence38_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])
        assert "hmac" not in info[k], k


def test_coherence38_genuine_configured(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, monkeypatch=monkeypatch,
        configured=True)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None, refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])


def test_coherence38_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)


def test_coherence38_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    mode = st["anchor_mode"]
    cases = (
        ({"identical_copy_window": "closed"},
         TRUSTS[0]),
        ({"post_final_window": "closed"},
         TRUSTS[0]),
        ({"receipt_rollback_window": "closed"},
         TRUSTS[0]),
        ({"append_receipt_migration_window": (
            "pre_anchor_migration_receipt_"
            "rollback_named_until_first_"
            "anchored_publish_not_closed")},
         TRUSTS[1]),
        ({"append_receipt":
          "configured_migration_unverified"},
         TRUSTS[1]),
        ({"append_receipt":
          "configured_current_keyed"},
         TRUSTS[2]),
        ({"append_witness_domain": (
            "disclosure_same_tree_named_"
            "not_proof")}, TRUSTS[2]),
        ({"append_receipt_domain": (
            "disclosure_same_domain_as_log_"
            "named_not_proof")}, TRUSTS[2]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_domain": (
              "disclosure_same_domain_as_log_"
              "named_not_proof"),
          "append_receipt":
          "configured_current_keyed",
          "append_receipt_domain": (
              "disclosure_same_tree_named_"
              "not_proof")}, TRUSTS[2]),
        ({"status_generation_auth": "hmac-sha256"},
         TRUSTS[3]),
        ({"state_auth":
          "unauthenticated_downgrade_override"},
         TRUSTS[3]),
        ({"state_auth": None}, TRUSTS[3]),
        ({"anchor_mode": mode +
          "+pre7_pruned_keys_underivable_named"
          "+pre7_pruned_keys_underivable_named",
          "pre7_rotation_due": True}, TRUSTS[4]),
        ({"anchor_mode": mode +
          "+segment_replay_proof_missing"},
         TRUSTS[6]),
        ({"pruned_segments": [{"upto_seq": 1}]},
         TRUSTS[6]),
        ({"anchor_mode": mode +
          "+legacy_schema_migration_unverified",
          "state_auth": "hmac-sha256"}, TRUSTS[7]),
        ({"anchor_mode": mode +
          "+legacy_schema_migration_unverified",
          "seq": 0}, TRUSTS[7]),
        ({"status_generation_auth": (
            "junk_key_refused_generation_"
            "never_verifies")}, TRUSTS[3]),
        ({"state_auth": (
            "hmac-sha256+legacy_fields_"
            "unauthenticated"),
          "status_generation_auth":
          "hmac-sha256"}, TRUSTS[7]),
        ({"anchor_mode": mode +
          "+repair_legacy_base_unverified_named"
          "+repair_legacy_base_unverified_named"},
         TRUSTS[5]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence38_producer_shapes(tmp_path):
    # Producer-coherent combos stay coherent:
    # due without segment (anchor union),
    # legacy chain without segment, segment
    # replay with missing-proof segment,
    # legacy segment with legacy-fields auth,
    # configured receipt pre-anchor window,
    # same-domain receipt beside configured log.
    pre, post, st, _tx = _setup(tmp_path)
    mode = st["anchor_mode"]
    for edit in (
            {"pre7_rotation_due": True,
             "pre7_pruned_tombstone_keys":
             "underivable_named"},
            {"anchor_mode": mode +
             "+pre7_pruned_keys_underivable_named",
             "pre7_rotation_due": True},
            {"repair_chain":
             "legacy_base_unverified_named"},
            {"anchor_mode": mode +
             "+repair_legacy_base_unverified_named",
             "repair_chain":
             "legacy_base_unverified_named"},
            {"anchor_mode": mode +
             "+segment_replay_proof_missing",
             "pruned_segments": [{"upto_seq": 1}]},
            {"anchor_mode": mode +
             "+legacy_schema_migration_unverified",
             "state_auth": (
                 "hmac-sha256+legacy_fields_"
                 "unauthenticated"),
             "status_generation_auth":
             "hmac-sha256"},
            {"anchor_mode": mode +
             "+pre7_pruned_keys_underivable_named"},
            {"anchor_mode": mode +
             "+repair_legacy_base_unverified_named"},
            {"append_receipt":
             "configured_current_keyed",
             "append_receipt_writes_anchored": 3,
             "append_receipt_migration_window": (
                 "pre_anchor_migration_receipt_"
                 "rollback_named_until_first_"
                 "anchored_publish_not_closed"),
             "append_witness":
             "configured_current_keyed",
             "append_witness_domain": (
                 "disclosure_same_tree_named_"
                 "not_proof"),
             "append_receipt_domain": (
                 "disclosure_same_tree_named_"
                 "not_proof")},
            {"append_witness":
             "configured_current_keyed",
             "append_witness_domain": (
                 "disclosure_same_tree_named_"
                 "not_proof"),
             "append_receipt":
             "configured_current_keyed",
             "append_receipt_domain": (
                 "disclosure_same_domain_as_log_"
                 "named_not_proof"),
             "append_receipt_migration_window": (
                 "pre_anchor_migration_receipt_"
                 "rollback_named_until_first_"
                 "anchored_publish_not_closed")}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k].startswith(
                "coherent_named_"), \
                (edit, k, info[k])


def test_coherence38_junk_absent_blocked(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    for status in ("junk", None):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status)
        assert refusal
        for k in TRUSTS:
            assert "missing_or_junk" in info[k], \
                (k, info[k])
    fake = copy.deepcopy(st)
    for k in ("identical_copy_window",
              "append_receipt_migration_window",
              "append_witness_domain",
              "state_auth", "anchor_mode",
              "repair_chain", "pruned_segments"):
        fake.pop(k, None)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(fake), keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "missing_or_junk" in info[k], \
            (k, info[k])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal
    for k in TRUSTS:
        assert info[k] == VOID, k
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN")
    for bad in ("x", "", [], 0):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, blocked=bad),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k] == VOID, (k, bad)


def test_coherence38_keyed_and_early(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k] == (
            "coherent_named_hmac_keyed_"
            "generation"), (k, info[k])
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True,
            require_external_anchor=True)
    assert refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])


def test_coherence38_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("identical_copy_window",
                  "append_receipt",
                  "append_witness_domain",
                  "state_auth", "anchor_mode",
                  "repair_chain"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        _forge(st, pruned_segments=[Boom("x")]),
        keyed=False, authenticated=False)
    assert "missing_or_junk" in info[TRUSTS[6]]


def test_coherence38_legacy_seq0_genesis(
        tmp_path, monkeypatch):
    # Present legacy seq0 state, witness +
    # receipt newly configured: genesis witness
    # pairs with migration receipt and read-time
    # domain geometry, never owed domains.
    d = tmp_path / "g1" / "pub"
    d.mkdir(parents=True)
    (d / journal.STATE_NAME).write_text(json.dumps(
        {"schema": "publish-journal-state/1",
         "dir_id": "ab" * 16, "seen": []}))
    log = tmp_path / "g1b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
        str(log))
    rec = tmp_path / "g1c" / "receipts"
    rec.mkdir(parents=True)
    os.chmod(rec, 0o700)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
        str(rec) + "/")
    st = journal.anchor_status(d)
    assert st["append_witness"] == (
        "configured_genesis_unverified")
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
