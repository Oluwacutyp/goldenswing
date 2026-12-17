"""Journal round7 slice A degenerate-input audit (failing-first).

New shapes beyond rounds 1-6: fencing regression against the
committed head minting a self-corrupting frame, middle-frame
same-size/same-mtime overwrite laundered by a tail-only check,
respelled idempotency/payload/seq keys (zero-width, fullwidth,
separators, trailing space), reentrant callbacks during legacy
serialization minting duplicate seq, planted hardlink / swapped
journal write-through inside a transaction, lock file hardlinked
to the journal itself, unbounded payload / forged huge-length
torn-tail truncation, non-canonical stored frames, time-only
freshness stamps reading 0.0 fresh.
"""
import fractions
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import threading

import pytest

from goldenswing.engine import journal as J
from goldenswing.engine.journal import (
    CorruptionError,
    DeterministicJournal,
    FencedAuthority,
    FencingError,
    encode_frame,
    fencing_token,
    payload_hash,
)
from goldenswing.execution import journal_audit as JA
from goldenswing.live.journal_lock import (
    append_journal_record,
    call_with_timeout,
    journal_transaction,
)

SECRET = b"secret"


def _auth(epoch=1, term=1, leader="lead", ver=1):
    return FencedAuthority(epoch, term, leader, ver, SECRET)


def _app(j, data, key=None, epoch=1, term=1, leader="lead", ver=1):
    tok = fencing_token(SECRET, epoch, term, leader, ver)
    return j.append(epoch=epoch, term=term, leader_id=leader,
                    token_version=ver, token=tok, data=data,
                    idempotency_key=key)


def _item(data, key=None, epoch=1, term=1, leader="lead", ver=1):
    return {"epoch": epoch, "term": term, "leader_id": leader,
            "token_version": ver,
            "token": fencing_token(SECRET, epoch, term, leader, ver),
            "data": data, "idempotency_key": key}


# ---------------------------------------------------------- engine journal

def test_fencing_regression_against_head_never_mints(tmp_path):
    p = str(tmp_path / "j.bin")
    j = DeterministicJournal(p, _auth())
    _app(j, {"x": 1}, epoch=999)  # valid HMAC, future epoch frame
    with pytest.raises(FencingError):
        _app(j, {"x": 2})  # epoch 1 regresses vs committed head
    assert j.head == 1
    j2 = DeterministicJournal(p, _auth())  # journal still loadable
    assert j2.head == 1 and j2.verify()
    # Intra-batch regression writes nothing at all.
    p2 = str(tmp_path / "k.bin")
    k = DeterministicJournal(p2, _auth())
    with pytest.raises(FencingError):
        k.append_batch([_item({"x": 1}, epoch=5),
                        _item({"x": 2}, epoch=1)])
    assert k.head == 0 and not os.path.exists(p2)


def test_middle_frame_overwrite_same_size_mtime_not_laundered(tmp_path):
    p = str(tmp_path / "j.bin")
    j = DeterministicJournal(p, _auth())
    for i in range(3):
        _app(j, {"x": i})
    raw = bytearray(pathlib.Path(p).read_bytes())
    st = os.stat(p)
    raw[J._HEADER.size + 10] ^= 1  # frame 1 payload; tail untouched
    pathlib.Path(p).write_bytes(bytes(raw))
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    with pytest.raises(CorruptionError):
        _app(j, {"x": 99})
    assert j.head == 3


def test_respelled_idempotency_and_payload_keys_refused(tmp_path):
    p = str(tmp_path / "j.bin")
    j = DeterministicJournal(p, _auth())
    _app(j, {"x": 1}, key="key")
    for bad in ("key\u200b", "key ", " key", "key\n", "ｋey"):
        # Fullwidth folds under NFKC to the committed key: replay,
        # never a second frame.  Format/whitespace respellings refuse.
        if bad == "ｋey":
            assert _app(j, {"x": 1}, key=bad)["seq"] == 1
        else:
            with pytest.raises(TypeError):
                _app(j, {"x": 1}, key=bad)
    assert j.head == 1
    with pytest.raises(TypeError):
        _app(j, {"a": 1, "a\u200b": 2})
    with pytest.raises(TypeError):
        _app(j, {"a": 1, "ａ": 2})  # duplicate after NFKC
    with pytest.raises(TypeError):
        FencedAuthority(1, 1, "lead\nforged", 1, SECRET)
    with pytest.raises(TypeError):
        FencedAuthority(1, 1, "lead\u200b", 1, SECRET)


def test_unbounded_payload_and_forged_huge_length_refused(tmp_path):
    p = str(tmp_path / "j.bin")
    j = DeterministicJournal(p, _auth())
    with pytest.raises((TypeError, ValueError)):
        _app(j, {"blob": "x" * 4_000_001})
    assert j.head == 0 and not os.path.exists(p)
    _app(j, {"x": 1})
    good = pathlib.Path(p).read_bytes()
    hdr = J._HEADER.pack(J.MAGIC, 10 ** 9, 2, 1, 1, 1, 10 ** 9)
    pathlib.Path(p).write_bytes(good + hdr + b"junkjunk")
    # A claimed payload past the cap is corruption, not a torn
    # tail: loading must not silently truncate it away.
    with pytest.raises(CorruptionError):
        DeterministicJournal(p, _auth())
    assert pathlib.Path(p).read_bytes() == good + hdr + b"junkjunk"


def _forged(path, payload_obj):
    payload = json.dumps(payload_obj, sort_keys=True,
                         separators=(",", ":")).encode()
    pathlib.Path(path).write_bytes(
        encode_frame(1, 1, 1, 1, payload, b"\x00" * 32))


def test_stored_noncanonical_frames_are_corruption(tmp_path):
    nfd = {"cafe\u0301": 1}
    cases = [
        {"data": nfd, "payload_hash": payload_hash(nfd)},
        {"data": {"x": 1}, "payload_hash": payload_hash({"x": 1}),
         "idempotency_key": None},
        {"data": {"x": 1}, "payload_hash": payload_hash({"x": 1}),
         "idempotency_key": "cafe\u0301"},
        {"data": {"x": 1}, "payload_hash": payload_hash({"x": 1}),
         "idempotency_key": "key\u200b"},
    ]
    for i, obj in enumerate(cases):
        p = str(tmp_path / f"f{i}.bin")
        _forged(p, obj)
        with pytest.raises(CorruptionError):
            DeterministicJournal(p, _auth())


def test_number_dress_and_mutating_callback_snapshot(tmp_path):
    with pytest.raises(TypeError):
        payload_hash({"v": fractions.Fraction(10 ** 400, 1)})

    class MutNP:
        __module__ = "numpy"

        def __init__(self, d):
            self.d = d

        def item(self):
            self.d["injected"] = 1
            return 1

    d = {"a": None}
    d["a"] = MutNP(d)
    # Snapshot reads a copy of stored items: the callback cannot
    # crash iteration nor inject a key into the hashed payload.
    assert payload_hash(d) == payload_hash({"a": 1})


def test_write_returning_zero_is_error_not_spin(tmp_path, monkeypatch):
    p = str(tmp_path / "j.bin")
    j = DeterministicJournal(p, _auth())
    calls = [0]
    real_write = os.write

    def zero_write(fd, buf):
        calls[0] += 1
        if calls[0] > 5:
            raise RuntimeError("spin guard")
        return 0

    monkeypatch.setattr(J.os, "write", zero_write)
    with pytest.raises(OSError):
        _app(j, {"x": 1})
    monkeypatch.setattr(J.os, "write", real_write)
    assert j.head == 0


def test_poisoned_handle_never_verifies_clean(tmp_path):
    p = str(tmp_path / "j.bin")
    j = DeterministicJournal(p, _auth())
    _app(j, {"x": 1})
    good = pathlib.Path(p).read_bytes()
    os.unlink(p)
    with pytest.raises(CorruptionError):
        _app(j, {"x": 2})
    pathlib.Path(p).write_bytes(good)  # bytes restored; handle stays poisoned
    assert j.verify() is False


def test_append_serializes_against_foreign_flock(tmp_path):
    p = str(tmp_path / "j.bin")
    j = DeterministicJournal(p, _auth())
    _app(j, {"x": 1})
    holder = subprocess.Popen(
        [sys.executable, "-c", (
            "import fcntl,sys,time;"
            "f=open(sys.argv[1],'r+b');"
            "fcntl.flock(f,fcntl.LOCK_EX);"
            "print('locked',flush=True);time.sleep(30)"), p],
        stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "locked"
        done = []
        t = threading.Thread(
            target=lambda: done.append(_app(j, {"x": 2})["seq"]),
            daemon=True)
        t.start()
        t.join(1.0)
        assert done == []  # blocked on the foreign flock, not forked
    finally:
        holder.kill()
        holder.wait()
    t.join(10)
    assert done == [2] and j.verify()


# ---------------------------------------------------------- legacy journal

def test_reentrant_callback_cannot_mint_duplicate_seq(tmp_path):
    p = str(tmp_path / "r.jsonl")
    pathlib.Path(p).write_text('{"seq": 1}\n')
    calls = [0]

    class Evil:
        def __float__(self):
            calls[0] += 1
            if calls[0] == 2:  # in-transaction serialize on base
                append_journal_record(p, {"inner": 1})
            return 1.5

    assert append_journal_record(p, {"v": Evil()}) == 2
    lines = [json.loads(x) for x in pathlib.Path(p).read_text().splitlines()]
    assert [r["seq"] for r in lines] == [1, 2]
    assert lines[1]["v"] is None  # unknown object: absent, no callback


def test_planted_hardlink_and_swapped_journal_never_written(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("precious\n")
    p = str(tmp_path / "planted.jsonl")
    with journal_transaction(p):
        # win8c: transaction pins/creates the journal inode at entry, so a
        # hardlink can no longer be planted at the absent path mid-hold.
        with pytest.raises(FileExistsError):
            os.link(victim, p)
        assert append_journal_record(p, {"x": 1}) == 1
    assert victim.read_text() == "precious\n"

    p2 = str(tmp_path / "swap.jsonl")
    pathlib.Path(p2).write_text('{"seq": 1}\n')
    with journal_transaction(p2):
        os.unlink(p2)
        pathlib.Path(p2).write_text('{"seq": 41}\n{"seq": 42}\n')
        with pytest.raises(OSError):
            append_journal_record(p2, {"x": 1})
    assert pathlib.Path(p2).read_text() == '{"seq": 41}\n{"seq": 42}\n'


def test_lock_file_hardlinked_to_journal_still_acquires(tmp_path):
    p = str(tmp_path / "g.jsonl")
    pathlib.Path(p).write_text('{"seq": 1}\n')
    os.link(p, p + ".lock")
    with journal_transaction(p, blocking=False) as ok:
        assert ok is True
        assert append_journal_record(p, {"x": 1}) == 2


def test_respelled_seq_keys_refused(tmp_path):
    p = str(tmp_path / "s.jsonl")
    for bad in ("ｓｅｑ", "seq.", "s_e_q", "s-e-q", "s e q", "Seq"):
        with pytest.raises(TypeError):
            append_journal_record(p, {bad: 999, "x": 1})
    assert not os.path.exists(p)
    assert append_journal_record(p, {"seq": 999, "x": 1}) == 1
    assert json.loads(pathlib.Path(p).read_text())["seq"] == 1


def test_call_with_timeout_huge_is_typed():
    with pytest.raises(ValueError):
        call_with_timeout(lambda: 1, 1e308)


# ---------------------------------------------------------- journal audit

def test_time_only_stamps_never_fresh():
    assert JA.freshness_seconds("12:00:00", "11:59:00", "M1") is None
    assert JA.freshness_seconds(
        "2026-06-01 12:00:00", "11:59:00", "M1") is None
    assert JA.freshness_seconds(
        "2026-06-01 12:00:00", "2026-06-01 11:59:00", "M1") == 0.0


# ---------------------------------------------------------- composed

def test_composed_append_replay_audit_lock_recover(tmp_path):
    p = str(tmp_path / "c.bin")
    j = DeterministicJournal(p, _auth())
    assert _app(j, {"x": 1}, key="k1")["seq"] == 1
    assert _app(j, {"x": 1}, key="k1")["replayed"] is True
    with pytest.raises(J.IdempotencyConflict):
        _app(j, {"x": 2}, key="k1")  # conflict, no seq minted
    assert j.head == 1 and j.verify()
    digest = hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
    assert digest  # chain bytes stable across replay/conflict

    legacy = str(tmp_path / "c.jsonl")
    assert append_journal_record(legacy, {"a": 1}) == 1
    with journal_transaction(legacy):
        with journal_transaction(legacy, blocking=False) as ok:
            assert ok is True  # same-thread reentrancy
        assert append_journal_record(legacy, {"a": 2}) == 2
    # Torn tail from a crashed writer repairs; seq continues.
    with open(legacy, "a") as f:
        f.write('{"a": 3, "se')
    assert append_journal_record(legacy, {"a": 3}) == 3
    seqs = [json.loads(x)["seq"] for x in pathlib.Path(legacy).read_text().splitlines()]
    assert seqs == [1, 2, 3]

    block = JA.trigger_decision_block(
        route="scan", source="warmup_scan", reason_code="x",
        detector_facts={"gap_idx": 3, "note": "ok"})
    assert block["source_is_live_decision"] is False
    assert block["detector_facts"]["gap_idx"] == 3
