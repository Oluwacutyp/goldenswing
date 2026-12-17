"""Journal round4 slice A audit: degenerate fail-closed.

Defects pinned (all reproduced pre-fix):
- TradeJournal chain forked after a torn tail / a >256KB last
  record across restart; non-str keys aliased on disk; strict
  JSON (NaN token, duplicate keys) read back as records; tail
  returned fewer than n records when blank/bad lines trailed
  and dropped a complete final record with no newline; index
  readers aliased live state and a non-str ts wedged the index.
- DeterministicJournal trusted a forged payload_hash / non-JSON
  payload (valid CRC+chain), replay meta carried the head chain
  instead of the committed frame's, verify() blessed an
  externally rolled-back prefix.
- Anchor: leaf_hash field-boundary aliasing, bool/NaN seq,
  garbage single-leaf merkle roots, empty epochs signed as
  success, verify_chain crashed (not False) on forged records
  and blessed a leaf_count lie, append glued onto a
  no-newline tail / corrupt prev, publisher path traversal via
  provider name / symlinked provider dir, NaN records.
- journal_lock: symlink spellings took different locks,
  append mutated the caller's record and aliased non-str keys,
  timeout/tick degenerate args crashed untyped.
- compact_journal dropped an open record whose NESTED type
  matched a bulky type and crashed on non-UTF8 type bytes.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest

from goldenswing.engine import journal as J
from goldenswing.execution import learning
from goldenswing.execution.learning import TradeJournal
from goldenswing.live import anchor as A
from goldenswing.live import journal_lock as JL


# ---------------------------------------------------------- TradeJournal
def test_chain_survives_torn_tail_and_huge_last_record(tmp_path):
    path = tmp_path / "j.jsonl"
    journal = TradeJournal(path)
    journal.append({"type": "open", "alert_id": "a"})
    with open(path, "ab") as fh:
        fh.write(b'{"type":"close","alert_id":"a"')  # torn
    TradeJournal(path).append({"type": "note", "text": "after"})
    ok, bad = TradeJournal(path).verify_chain()
    # The torn fragment is exactly one bad line; the record
    # after it must chain from the last COMPLETE record.
    assert not ok and bad == 1

    big = tmp_path / "big.jsonl"
    TradeJournal(big).append({"type": "note", "text": "x" * 300_000})
    learning._CHAIN_TAILS.clear()  # restart: tail cache cold
    TradeJournal(big).append({"type": "note", "text": "after"})
    assert TradeJournal(big).verify_chain() == (True, 0)


def test_append_rejects_non_str_keys_and_readers_are_strict(tmp_path):
    path = tmp_path / "j.jsonl"
    journal = TradeJournal(path)
    with pytest.raises(TypeError):
        journal.append({1: "a", "1": "b", "type": "note"})
    with pytest.raises(TypeError):
        journal.append({"type": "note", "nested": {2: "x"}})
    assert not path.exists() or path.read_text() == ""

    path.write_text(
        '{"type":"close","alert_id":"a","r_net":NaN}\n'
        '{"type":"close","alert_id":"b","r_net":1,"r_net":5}\n'
        '{"type":"note","text":"ok"}\n')
    records, bad = TradeJournal(path).records_with_health()
    assert [r["type"] for r in records] == ["note"]
    assert bad == 2


def test_tail_records_returns_last_n_records(tmp_path):
    path = tmp_path / "j.jsonl"
    lines = [json.dumps({"i": i}) for i in range(10)]
    path.write_text("\n".join(lines) + "\n\n\nBAD\n")
    tail = TradeJournal(path).tail_records(5)
    assert [r["i"] for r in tail] == [5, 6, 7, 8, 9]
    # Complete final record without trailing newline is a
    # record (iter_records yields it; tail must agree).
    path.write_text(json.dumps({"i": 1}) + "\n" + json.dumps({"i": 2}))
    assert [r["i"] for r in TradeJournal(path).tail_records(5)] == [1, 2]


def test_index_readers_do_not_alias_and_bad_ts_does_not_wedge(tmp_path):
    path = tmp_path / "j.jsonl"
    journal = TradeJournal(path)
    journal.append({"type": "open", "alert_id": "a", "ts": 123,
                    "playbook": "x"})
    journal.append({"type": "open", "alert_id": "b",
                    "ts": "2026-01-01", "playbook": "y"})
    assert journal.refresh_index() is True
    assert journal.index_record_count() == 2
    journal.index_last_record()["playbook"] = "POISON"
    journal.index_open_positions()[0]["playbook"] = "POISON"
    journal.index_opens()["a"]["playbook"] = "POISON"
    assert journal.index_last_record()["playbook"] == "y"
    assert {r["playbook"] for r in journal.index_open_positions()} \
        == {"x", "y"}


# ------------------------------------------------- deterministic journal
def _auth():
    return J.FencedAuthority(1, 1, "L", 1, b"s")


def _append(journal, data, key=None):
    return journal.append(
        epoch=1, term=1, leader_id="L", token_version=1,
        token=_auth().token(), data=data, idempotency_key=key)


def _forge(path, seq, payload, prev_chain):
    blob = J.encode_frame(seq, 1, 1, 1, payload, prev_chain)
    with open(path, "ab") as fh:
        fh.write(blob)
    return hashlib.sha256(
        prev_chain + blob[:J._HEADER.size + len(payload) + 4]).digest()


def test_deterministic_forged_payload_fails_closed(tmp_path):
    path = tmp_path / "d.bin"
    journal = J.DeterministicJournal(str(path), _auth())
    _append(journal, {"n": 1}, "k1")
    # Valid CRC + chain, but payload_hash lies about the data:
    # replaying {"n": 1} under k9 must not succeed.
    payload = json.dumps(
        {"data": {"n": 9}, "payload_hash": J.payload_hash({"n": 1}),
         "idempotency_key": "k9"}, sort_keys=True).encode()
    _forge(path, 2, payload, journal.head_chain)
    with pytest.raises(J.CorruptionError):
        J.DeterministicJournal(str(path), _auth())

    path2 = tmp_path / "d2.bin"
    path2.write_bytes(J.encode_frame(1, 1, 1, 1, b"not json",
                                     b"\x00" * 32))
    with pytest.raises(J.CorruptionError):
        J.DeterministicJournal(str(path2), _auth())


def test_deterministic_replay_meta_and_rollback_verify(tmp_path):
    path = tmp_path / "d.bin"
    journal = J.DeterministicJournal(str(path), _auth())
    first = _append(journal, {"n": 1}, "k1")
    _append(journal, {"n": 2})
    replay = _append(journal, {"n": 1}, "k1")
    assert replay["replayed"] is True
    assert replay["seq"] == 1
    assert replay["chain"] == first["chain"]
    # External rollback to a valid prefix is not "clean".
    frames = journal.frames()
    size = path.stat().st_size
    with open(path, "r+b") as fh:
        fh.truncate(size - (J._HEADER.size
                            + len(frames[-1]["payload"]) + 36))
    assert journal.verify() is False


# --------------------------------------------------------------- anchor
def test_anchor_leaf_and_merkle_validation():
    with pytest.raises((TypeError, ValueError)):
        A.leaf_hash(1, "a|b", "c")
    with pytest.raises((TypeError, ValueError)):
        A.leaf_hash(True, "x", "t")
    with pytest.raises((TypeError, ValueError)):
        A.leaf_hash(float("nan"), "x", "t")
    with pytest.raises((TypeError, ValueError)):
        A.leaf_hash(1, "", "t")
    with pytest.raises((TypeError, ValueError)):
        A.merkle_root(["abc"])
    with pytest.raises((TypeError, ValueError)):
        A.merkle_root("ab" * 32)
    with pytest.raises((TypeError, ValueError)):
        A.merkle_root([123])
    leaves = [A.leaf_hash(i + 1, f"head-{i}", "t") for i in range(3)]
    with pytest.raises((TypeError, ValueError)):
        A.merkle_proof(leaves, True)
    assert A.verify_proof(leaves[0], [("zz", "yes")],
                          A.merkle_root(leaves)) is False
    with pytest.raises((TypeError, ValueError)):
        A.leaves_from_entries([{"anchor_seq": "1",
                                "chain_head_hash": "x",
                                "timestamp": "t"}])


def test_anchor_signer_validation():
    with pytest.raises((TypeError, ValueError)):
        A.ThresholdSigner(seed=b"")
    with pytest.raises((TypeError, ValueError)):
        A.ThresholdSigner(n=True, m=True)
    with pytest.raises((TypeError, ValueError)):
        A.ThresholdSigner(signer_ids="abc")
    with pytest.raises((TypeError, ValueError)):
        A.ThresholdSigner(signer_ids=("a", "a", "b"))
    signer = A.ThresholdSigner()
    with pytest.raises((TypeError, ValueError)):
        signer.sign("not-bytes")
    assert signer.verify(b"m", {"signer-1": "é" * 64,
                                 "signer-2": "é" * 64}) is False


def test_anchor_empty_epoch_and_forged_log(tmp_path):
    store = A.AnchorStore(str(tmp_path / "a.jsonl"))
    with pytest.raises((TypeError, ValueError)):
        store.append_epoch([])
    with pytest.raises((TypeError, ValueError)):
        store.append_epoch(["aa" * 32], journal_from=5, journal_to=3)
    with pytest.raises((TypeError, ValueError)):
        store.append_epoch(["aa" * 32], journal_from=True,
                           journal_to=1)

    path = tmp_path / "forged.jsonl"
    path.write_text(json.dumps({
        "anchor_seq": True, "leaves": ["zz", "yy"],
        "merkle_root": "x", "prev_epoch_root": A.GENESIS_EPOCH_ROOT,
        "epoch_root": "y", "timestamp": "t", "leaf_count": 99,
        "signatures": {}}) + "\n")
    ok, _reason = A.AnchorStore(str(path)).verify_chain()
    assert ok is False
    path.write_text("[1, 2]\n")
    ok, _reason = A.AnchorStore(str(path)).verify_chain()
    assert ok is False
    # leaf_count lie must fail even structural verification.
    root = A.merkle_root(["aa" * 32])
    path.write_text(json.dumps({
        "anchor_seq": 1, "leaves": ["aa" * 32], "merkle_root": root,
        "prev_epoch_root": A.GENESIS_EPOCH_ROOT,
        "epoch_root": A.chain_epoch_root(A.GENESIS_EPOCH_ROOT, root),
        "timestamp": "t", "leaf_count": 99, "signatures": {}}) + "\n")
    ok, _reason = A.AnchorStore(str(path)).verify_chain(
        check_signatures=False)
    assert ok is False


def test_anchor_append_no_glue_and_corrupt_prev(tmp_path):
    path = tmp_path / "a.jsonl"
    store = A.AnchorStore(str(path))
    store.append_epoch(["aa" * 32])
    # Strip the trailing newline: the next append must not glue
    # two epoch records into one unparseable line.
    data = path.read_bytes().rstrip(b"\n")
    path.write_bytes(data)
    A.AnchorStore(str(path)).append_epoch(["bb" * 32])
    ok, _reason = A.AnchorStore(str(path)).verify_chain()
    assert ok is True

    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({"anchor_seq": "1",
                               "epoch_root": "zz"}) + "\n")
    with pytest.raises((TypeError, ValueError)):
        A.AnchorStore(str(bad)).append_epoch(["aa" * 32])


def test_anchor_publisher_traversal_and_nan(tmp_path):
    pub = A.AnchorPublisher(str(tmp_path / "pub"))
    for name in ("C:evil", "..", "a/b", "CON", "", 123):
        with pytest.raises((TypeError, ValueError)):
            pub.publish_to_provider(name, {"x": 1})
    with pytest.raises((TypeError, ValueError)):
        pub.publish({"x": float("nan")})
    with pytest.raises((TypeError, ValueError)):
        pub.publish({1: "a", "1": "b"})
    # Symlinked provider dir (scratch only) must not be written
    # through to outside the publisher base.
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "pub").mkdir(exist_ok=True)
    (tmp_path / "pub" / "link").symlink_to(outside,
                                           target_is_directory=True)
    with pytest.raises((TypeError, ValueError, OSError)):
        pub.publish_to_provider("link", {"x": 2})
    assert list(outside.iterdir()) == []


# ----------------------------------------------------------- journal_lock
def test_journal_lock_symlink_spelling_shares_lock(tmp_path):
    real = tmp_path / "j.jsonl"
    real.write_text("")
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    with JL.journal_transaction(str(real), blocking=False) as got:
        assert got is True
        # Same journal via symlink, another thread: contested,
        # not a second writer deriving duplicate seqs.
        import threading
        result = {}

        def contender():
            with JL.journal_transaction(str(link),
                                        blocking=False) as acquired:
                result["acquired"] = acquired

        thread = threading.Thread(target=contender)
        thread.start()
        thread.join(5)
        assert result["acquired"] is False


def test_journal_lock_append_and_degenerate_args(tmp_path):
    path = tmp_path / "j.jsonl"
    with pytest.raises(TypeError):
        JL.append_journal_record(str(path), {1: "a", "1": "b"})
    record = {"x": float("nan")}
    assert JL.append_journal_record(str(path), record) == 1
    assert json.loads(path.read_text()) == {"x": None, "seq": 1}
    with pytest.raises(ValueError):
        JL.call_with_timeout(lambda: 1, 10 ** 400)
    with pytest.raises(ValueError):
        JL.call_with_timeout(lambda: 1, True)
    with pytest.raises((TypeError, ValueError)):
        JL.run_tick_guarded(str(path), lambda p: 1, retry_attempts=2.5)
    with pytest.raises((TypeError, ValueError)):
        JL.run_tick_guarded(str(path), lambda p: 1,
                            retry_delay_s=float("nan"))


# -------------------------------------------------------- compact journal
def _compact_module():
    spec = importlib.util.spec_from_file_location(
        "compact_journal_audit",
        Path(__file__).resolve().parents[1]
        / "scripts" / "compact_journal.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_compact_nested_type_and_non_utf8(tmp_path):
    compact = _compact_module()
    src, dst = tmp_path / "src.jsonl", tmp_path / "dst.jsonl"
    keep = (b'{"x":{"type":"book_judgment"},"type":"open",'
            b'"ts":"2020-01-01","alert_id":"keepme"}\n')
    drop = (b'{"type":"book_judgment","ts":"2020-01-01",'
            b'"blob":"x"}\n')
    src.write_bytes(keep + drop)
    assert compact.main([str(src), str(dst),
                         "--cutoff", "2026-01-01"]) == 0
    # Round7: pads unconditional (seq derives from line count), so the
    # dropped seq-less bulky line leaves keep + in-position pad.
    lines = dst.read_bytes().splitlines(keepends=True)
    assert lines[0] == keep
    assert len(lines) == 2 and b'"compaction_pad"' in lines[1]

    # Non-UTF8 line beside a valid record: kept verbatim, no
    # crash.  (A garbage-ONLY source now refuses fail-closed —
    # an empty/record-free result renamed over the journal
    # would erase it under a "done" success; pinned below.)
    src2, dst2 = tmp_path / "src2.jsonl", tmp_path / "dst2.jsonl"
    bad = b'{"type":"\xff\xfe","ts":"2020-01-01"}\n'
    src2.write_bytes(bad + keep)
    assert compact.main([str(src2), str(dst2),
                         "--cutoff", "2026-01-01"]) == 0
    assert dst2.read_bytes() == bad + keep
    assert os.path.exists(src2)

    src3, dst3 = tmp_path / "src3.jsonl", tmp_path / "dst3.jsonl"
    src3.write_bytes(bad)
    assert compact.main([str(src3), str(dst3),
                         "--cutoff", "2026-01-01"]) == 2
    assert not dst3.exists()
    assert src3.read_bytes() == bad
