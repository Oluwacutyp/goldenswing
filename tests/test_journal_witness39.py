"""Witness39: raw scope bound, mode segment
multiplicity/configuration, receipt head vs
chain/writes, append log and receipt writes
vs seq, and pruned head boundary coherence
trust naming on every return; incoherent
name incoherent, junk/absent missing,
junk/blocked void."""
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
    "scope_bound_raw_scope_coherence_trust",
    "mode_segment_duplicate_coherence_trust",
    "witness_segment_configuration_"
    "coherence_trust",
    "external_segment_configuration_"
    "coherence_trust",
    "receipt_head_chain_writes_coherence_"
    "trust",
    "append_log_entries_seq_coherence_trust",
    "receipt_writes_seq_coherence_trust",
    "pruned_head_seq_boundary_coherence_"
    "trust")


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


def test_coherence39_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
        assert "hmac" not in info[k], k


def test_coherence39_genuine_configured(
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


def test_coherence39_genuine_genesis(tmp_path):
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


def test_coherence39_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    mode = st["anchor_mode"]
    seg = {"upto_seq": st["seq"],
           "head": "c" * 64, "count": st["seq"],
           "name_hashes": None,
           "commit": "d" * 64}
    cases = (
        ({"restore_scope_bound": (
            "dir_and_parent_only_ancestor_"
            "restore_unprotected")}, TRUSTS[0]),
        ({"restore_scope":
          "operator_configured_external"},
         TRUSTS[0]),
        ({"anchor_mode": mode + "+" +
          mode.split("+")[0]}, TRUSTS[1]),
        ({"anchor_mode": mode +
          "+witness_anchored[hmac-sha256]"},
         TRUSTS[2]),
        ({"anchor_mode": mode +
          "+witness_configured_env"
          "+witness_configured_xdg"}, TRUSTS[2]),
        ({"anchor_mode": mode +
          "+external_configured_env"}, TRUSTS[3]),
        ({"append_receipt_chain": "e" * 64,
          "append_receipt_head_hash": "f" * 64,
          "append_receipt_writes": 3,
          "append_receipt_writes_anchored": 3,
          "append_receipt":
          "configured_current_keyed"}, TRUSTS[4]),
        ({"append_receipt_chain": "e" * 64,
          "append_receipt_head_hash": "e" * 64,
          "append_receipt_writes": 3,
          "append_receipt_writes_anchored": 2,
          "append_receipt":
          "configured_current_keyed"}, TRUSTS[4]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_log_entries": 1,
          "legacy_prefix_bound_entries": 2,
          "legacy_loc": (
              "loc_unproven_named_bound_"
              "prefix_only")}, TRUSTS[5]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_log_entries": None},
         TRUSTS[5]),
        ({"append_witness_log_entries": 3},
         TRUSTS[5]),
        ({"append_receipt":
          "configured_current_keyed",
          "append_receipt_writes":
          st["seq"] + 2}, TRUSTS[6]),
        ({"append_receipt_writes": 3}, TRUSTS[6]),
        ({"pruned_segments": [seg]}, TRUSTS[7]),
        ({"pruned_segments": [dict(
            seg, upto_seq=st["seq"] - 1,
            count=st["seq"] - 1,
            head=st["head"])],
          "seen_txids": [],
          "seen_name_hashes": []}, TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence39_producer_shapes(tmp_path):
    # Producer-coherent combos stay coherent:
    # witness anchored beside its configured
    # source, external anchored beside the
    # default sibling suffix, receipt head
    # behind chain, log/receipt at seq+1,
    # pruned boundary head equal.
    pre, post, st, _tx = _setup(tmp_path)
    mode = st["anchor_mode"]
    seg = {"upto_seq": st["seq"],
           "head": st["head"], "count": st["seq"],
           "name_hashes": None,
           "commit": "d" * 64}
    for edit in (
            {"anchor_mode": mode +
             "+witness_configured_env"
             "+witness_anchored[hmac-sha256]"},
            {"anchor_mode": mode +
             "+witness_missing_genesis_unverified"
             "+witness_configured_xdg"},
            {"append_receipt_chain": "e" * 64,
             "append_receipt_head_hash": "f" * 64,
             "append_receipt_writes": 3,
             "append_receipt_writes_anchored": 2,
             "append_receipt":
             "configured_current_keyed"},
            {"append_receipt_chain": "e" * 64,
             "append_receipt_head_hash": None,
             "append_receipt_writes": 1,
             "append_receipt_writes_anchored": 0,
             "append_receipt":
             "configured_migration_unverified"},
            {"append_witness":
             "configured_current_keyed",
             "append_witness_log_entries":
             st["seq"] + 99},
            {"append_witness":
             "configured_genesis_unverified",
             "append_witness_log_entries": None,
             "seq": 0},
            {"append_witness":
             "configured_migration_unverified",
             "append_witness_log_entries": None},
            {"append_receipt":
             "configured_current_keyed",
             "append_receipt_writes":
             st["seq"] + 2,
             "repair_epoch": 1},
            {"append_receipt":
             "configured_current_keyed",
             "append_receipt_writes":
             st["seq"] + 1},
            {"pruned_segments": [seg]}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k].startswith(
                "coherent_named_"), \
                (edit, k, info[k])


def test_coherence39_junk_absent_blocked(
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
    for k in ("restore_scope_bound", "anchor_mode",
              "append_receipt_chain",
              "append_witness_log_entries",
              "append_receipt_writes",
              "pruned_segments"):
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


def test_coherence39_keyed_and_early(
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


def test_coherence39_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("restore_scope",
                  "restore_scope_bound",
                  "anchor_mode",
                  "append_receipt_chain",
                  "append_witness",
                  "append_receipt", "head"):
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
    assert "incoherent_named" in info[TRUSTS[7]]


def test_coherence39_legacy_seq0_genesis(
        tmp_path, monkeypatch):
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
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
