"""Witness67: append witness, append receipt, receipt rollback window, append receipt migration window, identical copy window, post final window, coordinated snapshot replay and status generation window shape conjunction coherence trust naming on every return; incoherent name incoherent, junk/absent missing, junk/blocked void."""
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
    "append_witness_shape_"
    "conjunction_coherence_trust",
    "append_receipt_shape_"
    "conjunction_coherence_trust",
    "receipt_rollback_window_"
    "shape_conjunction_"
    "coherence_trust",
    "append_receipt_migration_"
    "window_shape_conjunction_"
    "coherence_trust",
    "identical_copy_window_"
    "shape_conjunction_"
    "coherence_trust",
    "post_final_window_shape_"
    "conjunction_coherence_trust",
    "coordinated_snapshot_replay_"
    "shape_conjunction_"
    "coherence_trust",
    "status_generation_window_"
    "shape_conjunction_"
    "coherence_trust")
FIELDS = (
    "append_witness", "append_receipt",
    "receipt_rollback_window",
    "append_receipt_migration_window",
    "identical_copy_window",
    "post_final_window",
    "coordinated_snapshot_replay",
    "status_generation_window")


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


def _check(pre, post, st, trusts=TRUSTS):
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in trusts:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    return info


def test_coherence67_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    info = _check(pre, post, st)
    for k in TRUSTS:
        assert "hmac" not in info[k], k


def test_coherence67_genuine_configured(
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
            "coherent_named_"), (k, info[k], st)


def test_coherence67_genuine_genesis(tmp_path):
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence67_genuine_pruned(
        tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "p" / "pub"
    d.mkdir(parents=True)
    for i in range(21):
        journal.publish_files(
            d, [(f"f{i}.json", b"v")])
    st = journal.anchor_status(d)
    assert st["pruned_segments"], st
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)


def test_coherence67_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    for field, bad in zip(FIELDS, TRUSTS):
        for junk in ("junk", "", "x" + str(st[field]),
                     str(st[field]) + "x", None, 0,
                     [], {}):
            _a, _r, info = \
                journal.anchor_record_seq_check(
                    pre, post,
                    _forge(st, **{field: junk}),
                    keyed=False,
                    authenticated=False)
            assert "incoherent" in info[bad], \
                (field, junk, info[bad])
            for k in TRUSTS:
                if k != bad:
                    assert info[k].startswith(
                        "coherent_named_"), \
                        (field, junk, k, info[k])


def test_coherence67_producer_shapes(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    edits = (
        [{"append_witness": v}
         for v in journal._APPEND_VALUES]
        + [{"append_receipt": v}
           for v in journal._RECEIPT_VALUES]
        + [{"receipt_rollback_window":
            "anchored_writes_head_in_state_"
            "anchor_coordinated_restore_incl_"
            "receipt_and_pre_anchor_migration_"
            "rollback_named_not_closed"},
           {"append_receipt_migration_window":
            "pre_anchor_migration_receipt_"
            "rollback_named_until_first_"
            "anchored_publish_not_closed"},
           {"append_receipt_migration_window":
            "anchored_or_unconfigured_"
            "no_migration_window"},
           {"identical_copy_window":
            "same_inode_same_tick_identical_"
            "content_named_not_closed"},
           {"post_final_window":
            "swap_after_final_recheck_named_"
            "caller_window_not_closed"},
           {"coordinated_snapshot_replay":
            "append_witness_configured_current_"
            "keyed_snapshot_replay_refused"},
           {"coordinated_snapshot_replay":
            "append_witness_configured_"
            "unauthenticated_named_not_proof"},
           {"coordinated_snapshot_replay":
            "named_not_closed_external_"
            "append_only_witness_owed"},
           {"status_generation_window":
            "hmac_key_holder_authenticity_"
            "unkeyed_recompute_forgery_named"},
           {"status_generation_window":
            "junk_key_blocked_generation_"
            "named_never_verifies"},
           {"status_generation_window":
            "field_binding_consistency_"
            "recompute_forgery_named_not_"
            "authenticity"}])
    for edit in edits:
        _check(pre, post, _forge(st, **edit))


def test_coherence67_junk_absent_blocked(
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
    for k in FIELDS:
        fake.pop(k, None)
    fake = _forge(fake)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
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


def test_coherence67_keyed_and_early(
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


def test_coherence67_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in FIELDS:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k], (field, k)


def test_coherence67_legacy_seq0_genesis(
        tmp_path, monkeypatch):
    d = tmp_path / "g1" / "pub"
    d.mkdir(parents=True)
    (d / journal.STATE_NAME).write_text(json.dumps(
        {"schema": "publish-journal-state/1",
         "dir_id": "ab" * 16,
         "seen": [{"txid_sha256": "1" * 64,
                   "at": 1},
                  {"txid_sha256": "2" * 64,
                   "at": 2}]}))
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
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _check(pre, post, st)
