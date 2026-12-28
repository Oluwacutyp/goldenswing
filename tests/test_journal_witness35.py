"""Witness35: append/witness migration stamp,
repair count/capacity/receipts/head/digest/
keys/chain and markers-present coherence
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
    "append_migration_stamp_witness_"
    "coherence_trust",
    "witness_migration_stamp_scope_"
    "coherence_trust",
    "repair_count_capacity_coherence_trust",
    "repair_receipts_count_capacity_"
    "coherence_trust",
    "repair_head_digest_coherence_trust",
    "repair_keys_hash_head_coherence_trust",
    "repair_chain_count_epoch_"
    "coherence_trust",
    "markers_present_values_coherence_trust")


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



def test_coherence35_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])
        assert "hmac" not in info[k], k


def test_coherence35_genuine_configured(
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


def test_coherence35_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    cases = (
        ({"append_witness_migration_at_seq": 1},
         TRUSTS[0]),
        ({"append_witness":
          "configured_migration_unverified",
          "append_witness_migration_at_seq": 99},
         TRUSTS[0]),
        ({"append_witness":
          "configured_genesis_unverified",
          "append_witness_migration_at_seq": None},
         TRUSTS[0]),
        ({"restore_scope":
          "witness_external_post_migration",
          "witness_migration_at_seq": None},
         TRUSTS[1]),
        ({"restore_scope": "witness_external",
          "witness_migration_at_seq": 1},
         TRUSTS[1]),
        ({"witness_migration_at_seq": 99},
         TRUSTS[1]),
        ({"repair_capacity_remaining": 321},
         TRUSTS[2]),
        ({"repair_count": 5,
          "repair_capacity_remaining": 320},
         TRUSTS[2]),
        ({"append_receipt_chain": "clean"},
         TRUSTS[7]),
        ({"bloom_repair_receipts": 65,
          "repair_count": 100,
          "repair_capacity_remaining": 200},
         TRUSTS[3]),
        ({"bloom_repair_receipts": 3,
          "repair_count": 2,
          "repair_capacity_remaining": 300},
         TRUSTS[3]),
        ({"bloom_repair_receipts": 3,
          "repair_count": 3,
          "repair_capacity_remaining": 320},
         TRUSTS[3]),
        ({"repair_head": None}, TRUSTS[4]),
        ({"repair_chain_digest": None},
         TRUSTS[4]),
        ({"repair_keys_hash": None}, TRUSTS[5]),
        ({"repair_chain":
          "recomputed_current_epoch"},
         TRUSTS[6]),
        ({"repair_count": 2}, TRUSTS[6]),
        ({"pre7_rotation_due": "clean"},
         TRUSTS[7]),
        ({"legacy_loc": "clean"}, TRUSTS[7]),
        ({"append_receipt": "clean"}, TRUSTS[7]))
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
            st, repair_count=3,
            repair_capacity_remaining=317,
            bloom_repair_receipts=3,
            repair_chain="recomputed_current_epoch"),
        keyed=False, authenticated=False)
    for k in TRUSTS[2:4] + TRUSTS[6:7]:
        assert info[k].startswith(
            "coherent_named_unkeyed"), (k, info[k])


def test_coherence35_junk_absent_blocked(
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
            assert "missing_or_junk" in info[k], \
                (k, info[k])
    fake = copy.deepcopy(st)
    for k in ("append_witness_migration_at_seq",
              "witness_migration_at_seq",
              "repair_capacity_remaining",
              "bloom_repair_receipts",
              "repair_head", "repair_keys_hash",
              "repair_chain", "legacy_loc"):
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


def test_coherence35_keyed_hmac(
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


def test_coherence35_early_refusal(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=False,
            authenticated=False,
            require_external_anchor=True)
    assert refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])


def test_coherence35_breaker_regressions(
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

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("append_witness",
                  "restore_scope", "repair_chain",
                  "repair_head",
                  "repair_chain_digest",
                  "repair_keys_hash", "legacy_loc",
                  "append_receipt"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    for k, bad in (
            ("repair_count", True),
            ("repair_capacity_remaining", -1),
            ("bloom_repair_receipts", True),
            ("append_witness_migration_at_seq",
             True),
            ("witness_migration_at_seq", -1)):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **{k: bad}),
                keyed=False, authenticated=False)
        assert any("missing_or_junk" in info[t]
                   or "incoherent_named" in info[t]
                   for t in TRUSTS), (k, bad)


def test_coherence35_breaker_genuine_shapes(
        tmp_path, monkeypatch):
    # Genesis, no state.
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
    # Migration status read (stamp owed), then
    # wired publish (stamp retained), then
    # after-seen unconfigure (stamp retained).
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
    for stage in range(3):
        if stage == 1:
            journal.publish_files(
                d2, [("z.json", b"v")])
        if stage == 2:
            monkeypatch.delenv(
                "GS_PUBLISH_JOURNAL_APPEND_"
                "WITNESS_PATH")
            monkeypatch.delenv(
                "GS_PUBLISH_JOURNAL_APPEND_"
                "RECEIPT_PATH")
        st = journal.anchor_status(d2)
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, st, keyed=False,
                authenticated=False)
        for k in TRUSTS:
            assert info[k].startswith(
                "coherent_named_"), \
                (stage, k, info[k], st)


def test_coherence35_breaker_genuine_shapes2(
        tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    # Union-overflow cap 0 at count 0, legacy
    # full capacity + legacy receipts, and
    # seq-0 state hashes are genuine shapes
    # (breaker NOT CLEAR incorporated).
    for edit in (
            {"repair_capacity_remaining": 0},
            {"repair_count": 5,
             "repair_chain":
             "legacy_base_unverified_named"},
            {"bloom_repair_receipts": 3,
             "repair_count": 3,
             "repair_capacity_remaining": 319,
             "repair_chain":
             "legacy_base_unverified_named"},
            {"seq": 0}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k].startswith(
                "coherent_named_"), (edit, k, info[k])
    # Mixed seq-0 head/digest stays incoherent.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, seq=0, repair_chain_digest=None),
        keyed=False, authenticated=False)
    assert "incoherent_named" in info[TRUSTS[4]]
