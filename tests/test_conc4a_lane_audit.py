"""Concurrency round4 slice A: locks / state_io / journal state files.

Degenerate concurrency probes: concurrent writers, torn reads,
lock contention/stale lock files, reentrancy, exception release,
corrupt/partial state under race. Scratch dirs only (tmp_path).
"""
from __future__ import annotations

import errno
import json
import os
import threading

import pytest


def _run_threads(fns, timeout=20):
    errors = []

    def wrap(fn):
        try:
            fn()
        except BaseException as exc:  # noqa: BLE001 - collected
            errors.append(exc)

    threads = [threading.Thread(target=wrap, args=(f,), daemon=True)
               for f in fns]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout)
    assert not any(t.is_alive() for t in threads), "thread wedged"
    return errors


# --------------------------------------------------------------- state_io

def test_append_jsonl_zero_write_fails_closed_not_hangs(tmp_path,
                                                        monkeypatch):
    """os.write returning 0 (full/degenerate fd) must raise, not
    spin forever holding the per-path append lock."""
    from goldenswing import state_io

    monkeypatch.setattr(state_io.os, "write", lambda fd, data: 0)
    done = []

    def attempt():
        try:
            state_io.append_jsonl(tmp_path / "j.jsonl", {"a": 1})
        except OSError as exc:
            done.append(exc)

    t = threading.Thread(target=attempt, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive(), "append_jsonl spun on zero-length write"
    assert done, "zero-length write was not reported"


def test_quarantine_does_not_unlink_fresh_replacement(tmp_path,
                                                      monkeypatch):
    """Race: corrupt file quarantined (link), a writer replaces the
    path with fresh good state, then quarantine unlinks the path —
    deleting the FRESH state. The fresh file must survive."""
    from goldenswing import state_io

    path = tmp_path / "state.json"
    path.write_text("{corrupt", encoding="utf-8")
    real_link = os.link

    def link_then_writer_replaces(src, dst):
        real_link(src, dst)
        # Concurrent writer lands fresh state at the same path
        # between quarantine's link and its unlink.
        tmp = tmp_path / "fresh.tmp"
        tmp.write_text('{"fresh": true}', encoding="utf-8")
        os.replace(tmp, path)

    monkeypatch.setattr(state_io.os, "link", link_then_writer_replaces)
    kept = state_io.quarantine(path)
    assert kept is not None and kept.exists()
    assert path.exists(), "quarantine deleted the fresh replacement"
    assert json.loads(path.read_text(encoding="utf-8")) == {"fresh": True}


def test_concurrent_atomic_writers_readers_never_torn(tmp_path):
    from goldenswing.state_io import atomic_write_json

    path = tmp_path / "state.json"
    atomic_write_json(path, {"writer": -1, "pad": "x" * 5000})
    stop = threading.Event()
    torn = []

    def writer(w):
        for i in range(30):
            atomic_write_json(path, {"writer": w, "i": i,
                                     "pad": "x" * 5000})

    def reader():
        while not stop.is_set():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError) as exc:
                torn.append(exc)
                return
            if len(data.get("pad", "")) != 5000:
                torn.append(data)
                return

    readers = [threading.Thread(target=reader, daemon=True)
               for _ in range(3)]
    for r in readers:
        r.start()
    errors = _run_threads([lambda w=w: writer(w) for w in range(4)])
    stop.set()
    for r in readers:
        r.join(5)
    assert errors == []
    assert torn == []
    # No tmp litter left behind.
    assert [p.name for p in tmp_path.iterdir()
            if p.name.endswith(".tmp")] == []


def test_concurrent_append_jsonl_alias_paths_no_torn_lines(tmp_path):
    """Relative/absolute/symlink spellings of one journal share one
    append lock; every line stays a whole record."""
    from goldenswing.state_io import append_jsonl

    path = tmp_path / "j.jsonl"
    path.write_text('{"seed": 0}', encoding="utf-8")  # torn tail
    alias = tmp_path / "alias.jsonl"
    alias.symlink_to(path)

    def make(p, w):
        def go():
            for i in range(40):
                append_jsonl(p, {"w": w, "i": i, "pad": "y" * 200})
        return go

    errors = _run_threads([make(path, 0), make(alias, 1),
                           make(tmp_path / "./j.jsonl", 2)])
    assert errors == []
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == '{"seed": 0}'  # fragment quarantined as own line
    records = [json.loads(ln) for ln in lines[1:] if ln.strip()]
    assert len(records) == 120
    assert {(r["w"], r["i"]) for r in records} == {
        (w, i) for w in range(3) for i in range(40)}


# ------------------------------------------------------------ journal_lock

def test_skip_state_concurrent_records_no_loss_no_crash(tmp_path):
    """Contention-skip accounting is a read-modify-write on a fixed
    tmp name: concurrent tick processes/threads lost counts and
    crashed on the shared tmp."""
    from goldenswing.live import journal_lock as jl

    journal = str(tmp_path / "j.jsonl")
    alerts = []

    def make():
        def go():
            for _ in range(25):
                jl._record_contention_skip(journal, 10 ** 9,
                                           alerts.append)
        return go

    errors = _run_threads([make() for _ in range(8)])
    assert errors == []
    state = jl._load_skip_state(jl._skip_state_path(journal))
    assert state["total_contention_skips"] == 200
    assert state["consecutive_contention_skips"] == 200


def test_skip_state_corrupt_counts_do_not_crash_tick(tmp_path):
    from goldenswing.live import journal_lock as jl

    journal = str(tmp_path / "j.jsonl")
    with open(jl._skip_state_path(journal), "w", encoding="utf-8") as fh:
        json.dump({"consecutive_contention_skips": "many",
                   "total_contention_skips": None,
                   "alerted_for_streak": "yes"}, fh)
    jl._record_contention_skip(journal, 3, None)
    state = jl._load_skip_state(jl._skip_state_path(journal))
    assert state["total_contention_skips"] == 1
    assert state["consecutive_contention_skips"] == 1


def test_msvcrt_lock_real_error_not_masked_as_contention():
    """A real msvcrt locking failure (EINVAL etc.) is not
    contention: blocking acquisition must raise, not poll forever;
    non-blocking must raise, not report a phantom holder."""
    from goldenswing.live import journal_lock as jl

    class FakeMsvcrt:
        LK_NBLCK = 2

        @staticmethod
        def locking(fd, mode, nbytes):
            raise OSError(errno.EINVAL, "invalid argument")

    class FakeFile:
        def seek(self, pos):
            pass

        def fileno(self):
            return 3

    with pytest.raises(OSError):
        jl._lock_exclusive(FakeFile(), blocking=False,
                           _msvcrt=FakeMsvcrt)
    # Blocking: run in a thread so a poll-forever regression fails
    # the test instead of hanging the suite.
    outcome = []

    def attempt():
        try:
            jl._lock_exclusive(FakeFile(), blocking=True,
                               _msvcrt=FakeMsvcrt)
        except OSError as exc:
            outcome.append(exc)

    t = threading.Thread(target=attempt, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive(), "blocking msvcrt lock polled a real error"
    assert outcome

    class ContendedMsvcrt:
        LK_NBLCK = 2

        @staticmethod
        def locking(fd, mode, nbytes):
            raise OSError(errno.EACCES, "locked")

    assert jl._lock_exclusive(FakeFile(), blocking=False,
                              _msvcrt=ContendedMsvcrt) is False


def test_journal_transaction_exception_releases_and_reentrancy(tmp_path):
    from goldenswing.live.journal_lock import journal_transaction

    journal = str(tmp_path / "j.jsonl")
    # Stale lock FILE left by a dead holder is not a stale lock.
    with open(journal + ".lock", "w", encoding="utf-8") as fh:
        fh.write("pid=999999 garbage")
    with journal_transaction(journal, blocking=False) as got:
        assert got is True
        # Same-thread reentrancy, even non-blocking.
        with journal_transaction(journal, blocking=False) as inner:
            assert inner is True
        # Another thread sees contention, not reentrancy.
        seen = []
        t = threading.Thread(
            target=lambda: seen.append(
                _try_acquire(journal)), daemon=True)
        t.start()
        t.join(5)
        assert seen == [False]
    with pytest.raises(RuntimeError, match="boom"), journal_transaction(journal):
        raise RuntimeError("boom")
    # Exception released the lock.
    assert _try_acquire(journal) is True


def _try_acquire(journal):
    from goldenswing.live.journal_lock import journal_transaction

    with journal_transaction(journal, blocking=False) as got:
        return got


def test_journal_unlock_failure_does_not_mask_body(tmp_path,
                                                   monkeypatch):
    """Unlock raising in the finally must not replace the body's
    exception (or turn a successful transaction into a failure):
    closing the fd releases the OS lock regardless."""
    from goldenswing.live import journal_lock as jl

    journal = str(tmp_path / "j.jsonl")

    def bad_unlock(f):
        raise OSError(errno.EINVAL, "unlock failed")

    monkeypatch.setattr(jl, "_unlock", bad_unlock)
    with jl.journal_transaction(journal) as got:  # success stays success
        assert got is True
    with pytest.raises(RuntimeError, match="body"), jl.journal_transaction(journal):
        raise RuntimeError("body")


def test_append_journal_record_concurrent_unique_seq_strict_json(tmp_path):
    from goldenswing.live.journal_lock import append_journal_record

    journal = str(tmp_path / "j.jsonl")
    seqs = []
    seqs_lock = threading.Lock()

    def make(w):
        def go():
            for i in range(25):
                seq = append_journal_record(
                    journal, {"w": w, "i": i, "bad": float("nan")})
                with seqs_lock:
                    seqs.append(seq)
        return go

    errors = _run_threads([make(w) for w in range(4)])
    assert errors == []
    assert sorted(seqs) == list(range(1, 101))
    raw = (tmp_path / "j.jsonl").read_text(encoding="utf-8")
    assert "NaN" not in raw  # strict JSON, never bare NaN
    records = [json.loads(ln) for ln in raw.splitlines() if ln.strip()]
    assert [r["seq"] for r in records] == list(range(1, 101))
    assert all(r["bad"] is None for r in records)


def test_append_journal_record_rejects_non_dict(tmp_path):
    from goldenswing.live.journal_lock import append_journal_record

    with pytest.raises(TypeError):
        append_journal_record(str(tmp_path / "j.jsonl"), ["not", "dict"])


# --------------------------------------------------------- learning chain

def test_trade_journal_chain_lock_alias_paths_share_one_lock(tmp_path,
                                                            monkeypatch):
    """Relative vs absolute vs symlink spellings of one journal
    must share the chain lock, or concurrent instances fork the
    hash chain (state_io already canonicalizes; learning didn't)."""
    from goldenswing.execution import learning

    path = tmp_path / "j.jsonl"
    path.touch()
    alias = tmp_path / "alias.jsonl"
    alias.symlink_to(path)
    monkeypatch.chdir(tmp_path)
    locks = {id(learning._chain_lock_for(p)) for p in
             (path, alias, type(path)("j.jsonl"),
              tmp_path / "./j.jsonl")}
    assert len(locks) == 1


def test_trade_journal_concurrent_alias_instances_chain_intact(tmp_path):
    from goldenswing.execution.learning import TradeJournal

    path = tmp_path / "j.jsonl"
    alias = tmp_path / "alias.jsonl"
    journals = [TradeJournal(path)]
    path.touch()
    alias.symlink_to(path)
    journals.append(TradeJournal(alias))

    def make(journal, w):
        def go():
            for i in range(30):
                journal.append({"type": "note", "w": w, "i": i})
        return go

    errors = _run_threads([make(journals[0], 0), make(journals[1], 1)])
    assert errors == []
    ok, bad = journals[0].verify_chain()
    assert (ok, bad) == (True, 0)


def test_trade_journal_same_size_external_replacement_rechains(tmp_path):
    """Tail cache keyed on size alone: an external same-size
    replacement (quarantine+recreate, restore) left a stale prev,
    forking the chain from a record that no longer exists."""
    from goldenswing.execution.learning import TradeJournal

    path = tmp_path / "j.jsonl"
    journal = TradeJournal(path)
    journal.append({"type": "note", "text": "aaaa"})
    original = path.read_bytes()
    # Same-size foreign journal: one chained record, different ch.
    foreign = TradeJournal(tmp_path / "foreign.jsonl")
    foreign.append({"type": "note", "text": "bbbb"})
    foreign_bytes = (tmp_path / "foreign.jsonl").read_bytes()
    assert len(foreign_bytes) == len(original)
    replacement = tmp_path / "replacement.jsonl"
    replacement.write_bytes(foreign_bytes)
    os.replace(replacement, path)
    journal.append({"type": "note", "text": "cccc"})
    ok, bad = journal.verify_chain()
    assert (ok, bad) == (True, 0)


# ----------------------------------------------------- deterministic journal

def _auth():
    from goldenswing.engine.journal import FencedAuthority

    return FencedAuthority(epoch=1, term=1, leader_id="leader",
                           token_version=1, secret=b"s" * 32)


def _append(journal, auth, data):
    return journal.append(epoch=1, term=1, leader_id="leader",
                          token_version=1, token=auth.token(), data=data)


def test_deterministic_journal_same_size_foreign_file_fails_closed(tmp_path):
    """Size-only external-change check: replacing the journal with
    a same-size foreign chain was invisible, and the next append
    forked onto it. Divergence must poison, never build on it."""
    from goldenswing.engine.journal import CorruptionError, DeterministicJournal

    auth = _auth()
    path = tmp_path / "det.journal"
    journal = DeterministicJournal(str(path), auth)
    _append(journal, auth, {"x": "aaaa"})
    foreign_path = tmp_path / "foreign.journal"
    foreign = DeterministicJournal(str(foreign_path), auth)
    _append(foreign, auth, {"x": "bbbb"})
    assert foreign_path.stat().st_size == path.stat().st_size
    os.replace(foreign_path, path)
    with pytest.raises(CorruptionError):
        _append(journal, auth, {"x": "cccc"})


def test_deterministic_journal_concurrent_instances_no_fork(tmp_path):
    from goldenswing.engine.journal import DeterministicJournal

    auth = _auth()
    path = str(tmp_path / "det.journal")
    journals = [DeterministicJournal(path, auth),
                DeterministicJournal(path, auth)]

    def make(journal, w):
        def go():
            for i in range(20):
                _append(journal, auth, {"w": w, "i": i})
        return go

    errors = _run_threads([make(journals[0], 0), make(journals[1], 1)])
    assert errors == []
    fresh = DeterministicJournal(path, auth)
    assert fresh.head == 40
    assert fresh.verify() is True


# ------------------------------------------------------------ snapshot store

def test_snapshot_store_concurrent_writers_manifest_not_lost(tmp_path,
                                                             monkeypatch):
    """Manifest read-modify-write was unlocked: two writers both
    read the same manifest and one snapshot silently vanished
    from retention."""
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path)
    barrier = threading.Barrier(2)
    real_read = SnapshotStore.read_manifest
    calls = []
    calls_lock = threading.Lock()

    def rendezvous_read(self):
        with calls_lock:
            calls.append(1)
            n = len(calls)
        if n <= 2:
            try:
                barrier.wait(timeout=2)
            except threading.BrokenBarrierError:
                pass
        return real_read(self)

    monkeypatch.setattr(SnapshotStore, "read_manifest", rendezvous_read)
    errors = _run_threads([
        lambda: store.write_snapshot(10, b"\x01" * 32, [b"A" * 4096]),
        lambda: store.write_snapshot(11, b"\x02" * 32, [b"B" * 4096]),
    ])
    assert errors == []
    manifest = real_read(store)
    assert sorted(s["watermark"] for s in manifest["snapshots"]) == [10, 11]


def test_snapshot_cleanup_orphans_keeps_referenced(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path)
    store.write_snapshot(10, b"\x01" * 32, [b"A" * 4096])
    (tmp_path / "stale.tmp").write_bytes(b"x")
    removed = store.cleanup_orphans()
    assert "stale.tmp" in removed
    assert (tmp_path / "snapshot-10.json").exists()
    assert (tmp_path / "manifest.json").exists()


# --------------------------------------------------------------- state store

def test_state_store_concurrent_clear_save_load_no_crash(tmp_path,
                                                        monkeypatch):
    """clear() rmtree racing save/load on another instance of the
    same store: ops must serialize, never crash mid-replace or
    leave a torn pickle a later load chokes on. Deterministic:
    the saver is parked after its tmp exists while clear() runs —
    pre-fix clear deletes the tmp/dir under it and the replace
    crashes; post-fix clear waits for the save."""
    import time

    import pandas as pd

    from goldenswing.execution import state_store
    from goldenswing.execution.state_store import StateStore

    store_a = StateStore(tmp_path / "store")
    store_b = StateStore(tmp_path / "store")
    frame = pd.DataFrame({"close": [1.0, 2.0, 3.0]})
    store_a.save_bars(frame)

    parked = threading.Event()
    release = threading.Event()
    real_mkstemp = state_store.tempfile.mkstemp

    def parking_mkstemp(*args, **kwargs):
        result = real_mkstemp(*args, **kwargs)
        parked.set()
        release.wait(timeout=5)
        return result

    monkeypatch.setattr(state_store.tempfile, "mkstemp", parking_mkstemp)
    errors = []

    def saver():
        try:
            store_a.save_bars(frame)
        except BaseException as exc:  # noqa: BLE001 - collected
            errors.append(exc)

    def clearer():
        try:
            store_b.clear()
            store_b.load_bars()
            store_b.load_meta()
        except BaseException as exc:  # noqa: BLE001 - collected
            errors.append(exc)

    save_thread = threading.Thread(target=saver, daemon=True)
    save_thread.start()
    assert parked.wait(timeout=5)
    clear_thread = threading.Thread(target=clearer, daemon=True)
    clear_thread.start()
    time.sleep(0.5)  # pre-fix: clear finishes here, under the saver
    release.set()
    save_thread.join(10)
    clear_thread.join(10)
    assert not save_thread.is_alive() and not clear_thread.is_alive()
    assert errors == []
    monkeypatch.undo()
    store_a.save_bars(frame)
    loaded = store_a.load_bars()
    assert loaded is not None and len(loaded) == 3


def test_divergence_try_lock_real_error_not_masked(tmp_path, monkeypatch):
    """Same shape as journal_lock: a real msvcrt locking failure
    reported as "held elsewhere" wedges the claim protocol in a
    phantom-contention retry instead of failing closed."""
    import goldenswing.live.divergence_api as div

    class BadMsvcrt:
        LK_NBLCK = 2

        @staticmethod
        def locking(fd, mode, nbytes):
            raise OSError(errno.EINVAL, "invalid argument")

    monkeypatch.setattr(div, "fcntl", None)
    monkeypatch.setattr(div, "msvcrt", BadMsvcrt, raising=False)
    fd = os.open(str(tmp_path / "claim.lock"), os.O_CREAT | os.O_RDWR)
    try:
        with pytest.raises(OSError):
            div._try_lock(fd)
    finally:
        os.close(fd)
