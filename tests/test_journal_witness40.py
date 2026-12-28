"""Witness40: checkpoint entries vs seq,
repair keys vs capacity, epoch anchor and
head distinctness, mode segment order,
segment/seen head chains and bloom vs
entries coherence trust naming on every
return; incoherent name incoherent,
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
    "checkpoint_entries_seq_coherence_trust",
    "repair_keys_capacity_coherence_trust",
    "repair_epoch_anchor_distinct_"
    "coherence_trust",
    "head_seen_pruned_distinct_coherence_"
    "trust",
    "mode_segment_order_coherence_trust",
    "pruned_segment_head_chain_coherence_"
    "trust",
    "seen_head_chain_coherence_trust",
    "pruned_bloom_entries_coherence_trust")
EMPTY_KEYS = hashlib.sha256(json.dumps(
    [[], [], []], separators=(",", ":")
).encode()).hexdigest()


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


def _seg(st, upto=None, head=None):
    upto = st["seq"] if upto is None else upto
    return {"upto_seq": upto,
            "head": st["head"] if head is None
            else head,
            "count": upto, "name_hashes": None,
            "commit": "d" * 64}


def test_coherence40_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
        assert "hmac" not in info[k], k


def test_coherence40_genuine_configured(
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


def test_coherence40_genuine_genesis(tmp_path):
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


def test_coherence40_genuine_pruned(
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
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)


def test_coherence40_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    mode = st["anchor_mode"]
    segs = mode.split("+")
    entry = {"txid_sha256": "e" * 64,
             "name_hashes": None}
    seg1 = dict(_seg(st, upto=1), count=1,
                entries=[entry],
                heads=["f" * 64],
                txid_bloom="0" * 4096)
    cases = (
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_checkpoint_entries": 0},
         TRUSTS[0]),
        ({"append_witness":
          "configured_current_keyed",
          "append_witness_checkpoint_entries": 1,
          "legacy_prefix_bound_entries": 1},
         TRUSTS[0]),
        ({"append_witness":
          "configured_blocked"}, TRUSTS[0]),
        ({"repair_keys_hash": "9" * 64,
          "repair_capacity_remaining":
          journal._REPAIR_CAP}, TRUSTS[1]),
        ({"repair_keys_hash": EMPTY_KEYS,
          "repair_capacity_remaining":
          journal._REPAIR_CAP - 1}, TRUSTS[1]),
        ({"repair_epoch": 1,
          "repair_epoch_anchor": st["head"]},
         TRUSTS[2]),
        ({"repair_epoch": 1,
          "repair_epoch_anchor":
          st["repair_head"]}, TRUSTS[2]),
        ({"seen_txids":
          st["seen_txids"] + [st["head"]]},
         TRUSTS[3]),
        ({"pruned_segments": [_seg(
            st, upto=st["seq"] - 1)]},
         TRUSTS[3]),
        ({"anchor_mode": "+".join(
            [segs[1], segs[0]] + segs[2:])},
         TRUSTS[4]),
        ({"anchor_mode": mode +
          "+allow_rollback_env_armed"
          "+segment_replay_proof_missing"},
         TRUSTS[4]),
        ({"anchor_mode": segs[0] + "+" + segs[0]
          + "+" + "+".join(segs[1:])}, TRUSTS[4]),
        ({"pruned_segments": [dict(
            seg1, upto_seq=2, count=2,
            entries=[entry, dict(
                entry, txid_sha256="1" * 64)],
            heads=["f" * 64, "2" * 64])]},
         TRUSTS[5]),
        ({"pruned_segments": [_seg(
            st, upto=st["seq"] - 1,
            head="3" * 64)],
          "seen_txids": st["seen_txids"][-1:]},
         TRUSTS[6]),
        ({"pruned_segments": [_seg(
            st, upto=st["seq"] - 1)],
          "seen_txids": []}, TRUSTS[6]),
        ({"pruned_segments": [seg1]}, TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence40_producer_shapes(tmp_path):
    # Producer-coherent combos stay coherent:
    # checkpoint at lag bound / shared-log
    # excess / migration owed, full capacity
    # empty keys, distinct epoch anchor,
    # boundary segment head, canonical mode
    # with markers armed last, bloom superset.
    pre, post, st, _tx = _setup(tmp_path)
    mode = st["anchor_mode"]
    entry = {"txid_sha256": "e" * 64,
             "name_hashes": None}
    bloom = journal._bloom_of([entry])
    seg1 = dict(_seg(st, upto=1), count=1,
                entries=[entry],
                heads=[st["head"]],
                txid_bloom=bloom)
    for edit in (
            {"append_witness":
             "configured_current_keyed",
             "append_witness_checkpoint_entries": 1,
             "append_witness_migration_at_seq": 0},
            {"append_witness":
             "configured_current_keyed",
             "append_witness_checkpoint_entries":
             st["seq"]},
            {"append_witness":
             "configured_current_keyed",
             "append_witness_checkpoint_entries":
             st["seq"] + 99},
            {"append_witness":
             "configured_migration_unverified",
             "append_witness_checkpoint_entries": 0,
             "legacy_prefix_bound_entries": 3},
            {"repair_keys_hash": EMPTY_KEYS,
             "repair_capacity_remaining":
             journal._REPAIR_CAP},
            {"repair_epoch": 1,
             "repair_epoch_anchor": "9" * 64},
            {"pruned_segments": [_seg(st)],
             "seen_txids": []},
            {"anchor_mode": mode +
             "+repair_legacy_base_unverified_named"
             "+pre7_pruned_keys_underivable_named"
             "+segment_replay_proof_missing"
             "+allow_rollback_env_armed"},
            {"pruned_segments": [dict(
                seg1, upto_seq=st["seq"],
                count=st["seq"],
                head=None, heads=None,
                entries=[dict(
                    entry,
                    txid_sha256=f"{i:064x}")
                    for i in range(st["seq"])],
                txid_bloom=journal._bloom_of(
                    [dict(entry,
                          txid_sha256=f"{i:064x}")
                     for i in range(
                         st["seq"])]))]}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k].startswith(
                "coherent_named_"), \
                (edit, k, info[k])


def test_coherence40_junk_absent_blocked(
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
    for k in ("append_witness_checkpoint_entries",
              "repair_keys_hash", "repair_epoch",
              "seen_txids", "anchor_mode",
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


def test_coherence40_keyed_and_early(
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


def test_coherence40_evil_eq(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("append_witness", "head",
                  "repair_keys_hash",
                  "repair_epoch_anchor",
                  "anchor_mode"):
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
    for k in TRUSTS[3:]:
        assert info[k], k


def test_coherence40_legacy_seq0_genesis(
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
