"""Witness34: append domain/receipt stamp,
checkpoint, repair epoch, pre7/legacy marker
and checkpoint-ancestry coherence trust naming
on every return; incoherent name incoherent,
junk/absent missing, junk/blocked void."""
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
    "append_witness_domain_stamp_"
    "coherence_trust",
    "append_witness_checkpoint_"
    "coherence_trust",
    "append_receipt_domain_stamp_"
    "coherence_trust",
    "append_receipt_writes_chain_"
    "coherence_trust",
    "repair_chain_epoch_anchor_"
    "coherence_trust",
    "pre7_marker_rotation_coherence_trust",
    "legacy_loc_bound_coherence_trust",
    "checkpoint_ancestry_segments_"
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


def test_coherence34_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])
        assert "hmac" not in info[k], k
    assert "record_unauthenticated" in info[
        TRUSTS[7]]


def test_coherence34_genuine_configured(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, monkeypatch=monkeypatch,
        configured=True)
    assert st["append_witness"] == \
        "configured_current_keyed"
    assert st["append_receipt"] == \
        "configured_current_keyed"
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None, refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])


def test_coherence34_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    earned = ("earned_separate_mount_domain_"
              "attested_not_restore_domain_proof")
    cases = (
        ({"append_witness_domain": earned,
          "append_witness_domain_at_seq": 1},
         TRUSTS[0]),
        ({"append_witness":
          "configured_genesis_unverified",
          "append_witness_domain": earned,
          "append_witness_domain_at_seq": 1},
         TRUSTS[0]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_domain": earned,
          "append_witness_domain_at_seq": 99},
         TRUSTS[0]),
        ({"append_witness_checkpoint_entries": 3,
          "append_witness_checkpoint_exact": True,
          "append_witness_log_entries": 3,
          "append_witness_checkpoint_tail":
              "b" * 64}, TRUSTS[1]),
        ({"append_receipt_domain": earned,
          "append_receipt_at_seq": 1}, TRUSTS[2]),
        ({"append_receipt":
          "configured_current_keyed",
          "append_receipt_domain": earned,
          "append_receipt_at_seq": None},
         TRUSTS[2]),
        ({"append_receipt_writes": 5,
          "append_receipt_writes_anchored": 5,
          "append_receipt_anchored_lag": 0,
          "append_receipt_chain": "c" * 64,
          "append_receipt_head_hash": "c" * 64},
         TRUSTS[3]),
        ({"repair_epoch": 2,
          "repair_epoch_anchor": None}, TRUSTS[4]),
        ({"repair_epoch": 0,
          "repair_epoch_anchor": "d" * 64},
         TRUSTS[4]),
        ({"pre7_pruned_tombstone_keys":
          "underivable_named",
          "pre7_rotation_due": False}, TRUSTS[5]),
        ({"legacy_prefix_bound_entries": 2,
          "legacy_loc": "no_legacy_prefix"},
         TRUSTS[6]),
        ({"legacy_prefix_bound_entries": 0,
          "legacy_loc":
              "loc_unproven_named_bound_"
              "prefix_only"}, TRUSTS[6]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])
    # Producer-coherent forged combos stay
    # coherent named unkeyed, never dressed.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, repair_epoch=2,
            repair_epoch_anchor="d" * 64,
            pre7_pruned_tombstone_keys=
            "underivable_named",
            pre7_rotation_due=True,
            legacy_prefix_bound_entries=2,
            legacy_loc=
            "loc_unproven_named_bound_prefix_only"),
        keyed=False, authenticated=False)
    for k in TRUSTS[4:7]:
        assert info[k].startswith(
            "coherent_named_unkeyed"), (k, info[k])


def test_coherence34_receipt_writes_lag(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, monkeypatch=monkeypatch,
        configured=True)
    for edit in (
            {"append_receipt_anchored_lag": 99},
            {"append_receipt_writes": None},
            {"append_receipt_head_hash": None},
            {"append_receipt_migration_window":
             "pre_anchor_migration_receipt_"
             "rollback_named_until_first_"
             "anchored_publish_not_closed"}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=True, authenticated=True)
        assert "incoherent_named" in info[
            TRUSTS[3]], (edit, info[TRUSTS[3]])
    # Checkpoint exact arithmetic.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, append_witness_checkpoint_exact=False),
        keyed=True, authenticated=True)
    assert "incoherent_named" in info[TRUSTS[1]]


def test_coherence34_junk_absent_blocked(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    for status in ("junk", None):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status)
        assert refusal
        for k in TRUSTS:
            assert info[k], k
            assert info[k] != "hmac_keyed_generation"
        for k in TRUSTS[:7]:
            assert "missing_or_junk" in info[k], k
    # Absent/junk raw fields: fallback display
    # values never manufacture coherence.
    fake = copy.deepcopy(st)
    for k in ("append_witness_domain",
              "append_receipt_domain",
              "repair_epoch_anchor",
              "legacy_loc"):
        fake.pop(k, None)
    fake["pre7_rotation_due"] = "clean"
    fake["append_witness_checkpoint_tail"] = \
        "clean"
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(fake), keyed=False,
        authenticated=False)
    for k in (TRUSTS[0], TRUSTS[2], TRUSTS[4],
              TRUSTS[5], TRUSTS[6]):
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


def test_coherence34_keyed_hmac(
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


def test_coherence34_early_refusal_and_ancestry(
        tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    # Early require refusal: status relations
    # still resolved, ancestry unevaluated
    # missing named, never coherent.
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=False,
            authenticated=False,
            require_external_anchor=True)
    assert refusal
    for k in TRUSTS[:7]:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])
    assert "missing_or_junk" in info[TRUSTS[7]]
    # Ancestry mismatch return still names all.
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _forge(st, head="b" * 64),
            keyed=False, authenticated=False)
    assert refusal and "ancestry mismatch" in refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])


def test_coherence34_breaker_regressions(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)

    class BS(str):
        def __bool__(self):
            raise RuntimeError("boom")
    for bad in (BS("x"), BS("")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, {"blocked": bad})
        for k in TRUSTS:
            assert info[k] == VOID, k
    # Evil-eq subclass never crashes finalize.
    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("append_witness",
                  "append_receipt", "repair_chain",
                  "legacy_loc",
                  "pre7_pruned_tombstone_keys",
                  "append_receipt_migration_window",
                  "append_receipt_chain",
                  "append_witness_domain",
                  "append_receipt_domain"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    # Subclass/junk producer values missing
    # named, never fallback-coherent.
    for k, bad in (
            ("append_witness_domain",
             BS("unconfigured_named_owed")),
            ("append_receipt", BS(
                "unconfigured_named_owed")),
            ("repair_chain", "clean"),
            ("append_witness_checkpoint_entries",
             True),
            ("repair_epoch", True),
            ("legacy_prefix_bound_entries", -1)):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **{k: bad}),
                keyed=False, authenticated=False)
        assert any("missing_or_junk" in info[t]
                   for t in TRUSTS), (k, bad)


def test_coherence34_breaker_genuine_shapes(
        tmp_path, monkeypatch):
    # Genesis, no state, unconfigured.
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS[:7]:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])
    # Migration: publish unconfigured, then wire
    # witness+receipt and read status.
    pre, post, st, _tx = _setup(tmp_path / "m")
    log = tmp_path / "m" / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    rec = tmp_path / "m" / "c" / "receipts"
    rec.mkdir(parents=True)
    os.chmod(rec, 0o700)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
        str(log))
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
        str(rec) + "/")
    d2 = tmp_path / "m" / "a" / "pub"
    st = journal.anchor_status(d2)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS[:7]:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    # After-seen: configured publishes, then drop
    # witness+receipt env and read status.
    pre, post, st, _tx = _setup(
        tmp_path / "s", monkeypatch=monkeypatch,
        configured=True)
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH")
    st = journal.anchor_status(
        tmp_path / "s" / "a" / "pub")
    assert st["append_witness"] == \
        "unconfigured_after_seen_named", st
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    for k in TRUSTS[:7]:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    # Lag adoption producer shape coherent;
    # anchored>writes and legacy anchored forged
    # incoherent.
    pre, post, st, _tx = _setup(
        tmp_path / "l", monkeypatch=monkeypatch,
        configured=True)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, append_receipt_anchored_lag=1),
        keyed=True, authenticated=True)
    assert info[TRUSTS[3]].startswith(
        "coherent_named_"), info[TRUSTS[3]]
    for edit in (
            {"append_receipt_writes_anchored": 99},
            {"append_receipt_chain":
             "legacy_v1_migration_named",
             "append_receipt_writes": None,
             "append_receipt_anchored_lag": None},
            {"append_witness_checkpoint_entries": 0,
             "append_witness_checkpoint_exact": False,
             "append_witness_checkpoint_tail": None}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=True, authenticated=True)
        assert any("incoherent_named" in info[t]
                   for t in TRUSTS), edit
