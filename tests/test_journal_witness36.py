"""Witness36: seen count/names, pruned
counts/partition/entries-heads, bloom
estimate, seq/head/auth and alarms/blocked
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
    "seen_count_seq_coherence_trust",
    "seen_names_length_coherence_trust",
    "pruned_counts_seq_coherence_trust",
    "pruned_seen_partition_coherence_trust",
    "pruned_segment_entries_heads_"
    "coherence_trust",
    "bloom_estimate_segments_coherence_trust",
    "seq_head_auth_coherence_trust",
    "alarms_blocked_coherence_trust")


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




def test_coherence36_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])
        assert "hmac" not in info[k], k


def test_coherence36_genuine_configured(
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


def _seg(upto=2, count=2, entries=True,
         bloom=None):
    seg = {"upto_seq": upto, "head": "b" * 64,
           "count": count, "name_hashes": None,
           "commit": "c" * 64,
           "heads": ["a" * 64, "b" * 64][:count]
           if count <= 2 else
           ["a" * 64] * (count - 1) + ["b" * 64]}
    if entries:
        seg["entries"] = [
            {"txid_sha256": chr(100 + i) * 64,
             "name_hashes": None}
            for i in range(count)]
    if bloom is not None:
        seg["txid_bloom"] = bloom
    return seg


def test_coherence36_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    bloom = "f" * 4096
    cases = (
        ({"seen_txids": st["seen_txids"] * 2},
         TRUSTS[0]),
        ({"seen_txids": ["a" * 64] * 3},
         TRUSTS[0]),
        ({"seen_name_hashes":
          st["seen_name_hashes"][:-1]}, TRUSTS[1]),
        ({"seen_name_hashes":
          [["z" * 64]] + st["seen_name_hashes"][1:]},
         TRUSTS[1]),
        ({"pruned_segments": [_seg(upto=99,
                                   count=99)]},
         TRUSTS[2]),
        ({"pruned_segments": [_seg(count=1)]},
         TRUSTS[2]),
        ({"alarms": ["clean"]}, TRUSTS[7]),
        ({"alarms": ["unauthenticated"] * 41},
         TRUSTS[7]),
        ({"pruned_segments": [
            dict(_seg(), commit="clean")]},
         TRUSTS[4]),
        ({"pruned_segments": [
            dict(_seg(), heads=["a" * 64])]},
         TRUSTS[4]),
        ({"pruned_segments": [
            dict(_seg(), entries=[
                {"txid_sha256": "clean",
                 "name_hashes": None}] * 2)]},
         TRUSTS[4]),
        ({"pruned_segments": [
            dict(_seg(), txid_bloom="zz")]},
         TRUSTS[4]),
        ({"pruned_bloom_fp_estimate": 0.5},
         TRUSTS[5]),
        ({"pruned_segments": [
            _seg(entries=False, bloom=bloom)],
          "pruned_bloom_fp_estimate": None},
         TRUSTS[5]),
        ({"pruned_segments": [
            _seg(entries=False, bloom=bloom)],
          "pruned_bloom_fp_estimate": 0.0},
         TRUSTS[5]),
        ({"head": None}, TRUSTS[6]),
        ({"state_auth": None}, TRUSTS[6]),
        ({"state_auth": "clean"}, TRUSTS[6]),
        ({"alarms": [""]}, TRUSTS[7]),
        ({"alarms": [123]}, TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])
    # Producer-coherent pruned/bloom combo
    # stays coherent named unkeyed.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, seq=99, pruned_segments=[
                _seg(entries=False, bloom=bloom)],
            pruned_bloom_fp_estimate=1.0),
        keyed=False, authenticated=False)
    for k in TRUSTS[2:6]:
        assert info[k].startswith(
            "coherent_named_unkeyed"), (k, info[k])
    # Entries-complete segment: estimate owed
    # None even with bloom present.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, pruned_segments=[
                _seg(bloom=bloom)],
            pruned_bloom_fp_estimate=None),
        keyed=False, authenticated=False)
    assert info[TRUSTS[5]].startswith(
        "coherent_named_unkeyed"), info[TRUSTS[5]]


def test_coherence36_junk_absent_blocked(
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
    for k in ("seq", "seen_name_hashes",
              "pruned_segments",
              "pruned_bloom_fp_estimate", "head",
              "alarms"):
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


def test_coherence36_keyed_hmac(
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


def test_coherence36_early_refusal(tmp_path):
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


def test_coherence36_breaker_regressions(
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
    for field in ("head", "state_auth",
                  "seen_txids", "pruned_segments",
                  "alarms"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    for k, bad in (
            ("seq", True), ("seq", -1),
            ("pruned_bloom_fp_estimate", True),
            ("pruned_bloom_fp_estimate",
             float("nan")),
            ("seen_txids", [True]),
            ("alarms", "clean")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **{k: bad}),
                keyed=False, authenticated=False)
        assert any("missing_or_junk" in info[t]
                   or "incoherent_named" in info[t]
                   for t in TRUSTS), (k, bad)


def test_coherence36_breaker_genuine_shapes(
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
    # Seq-0 state, legacy empty seen, seq
    # jump gap, and pruned partition shapes.
    pre, post, st, _tx = _setup(tmp_path / "m")
    for edit in (
            {"seq": 0, "seen_txids": [],
             "seen_name_hashes": []},
            {"seen_txids": [],
             "seen_name_hashes": []},
            {"seq": 99},
            {"seq": 99,
             "pruned_segments": [_seg()]}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k].startswith(
                "coherent_named_"), \
                (edit, k, info[k])


def test_coherence36_breaker2_regressions(
        tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    # Legacy /1-/2 seen offset: seq 0 with
    # kept seen is producer-genuine.
    for edit in (
            {"seq": 0},
            {"seq": 1, "seen_txids":
             st["seen_txids"][:2],
             "seen_name_hashes":
             st["seen_name_hashes"][:2]}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert info[TRUSTS[0]].startswith(
            "coherent_named_"), info[TRUSTS[0]]
        assert info[TRUSTS[3]].startswith(
            "coherent_named_"), info[TRUSTS[3]]
    # Nested/mixed name_hashes name, never crash.
    for bad in ([["z" * 64]], [1, "a" * 64],
                [{"a": 1}]):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(
                    st, seen_name_hashes=[bad] +
                    st["seen_name_hashes"][1:]),
                keyed=False, authenticated=False)
        assert "incoherent_named" in \
            info[TRUSTS[1]], info[TRUSTS[1]]
    # Pruned/seen overlap, duplicate entries,
    # extra segment key, union mismatch.
    overlap = _seg()
    overlap["entries"] = [
        {"txid_sha256": st["seen_txids"][0],
         "name_hashes": None},
        {"txid_sha256": "e" * 64,
         "name_hashes": None}]
    dup = _seg()
    dup["entries"] = [
        {"txid_sha256": "d" * 64,
         "name_hashes": None}] * 2
    extra = dict(_seg(), clean=True)
    union = _seg()
    union["entries"] = [
        {"txid_sha256": "d" * 64,
         "name_hashes":
         journal.name_hashes(["a.json"])},
        {"txid_sha256": "e" * 64,
         "name_hashes":
         journal.name_hashes(["b.json"])}]
    for seg, bad in ((overlap, TRUSTS[3]),
                     (dup, TRUSTS[3]),
                     (extra, TRUSTS[4]),
                     (union, TRUSTS[4])):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(
                    st, seq=99,
                    pruned_segments=[seg]),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (seg, info[bad])
