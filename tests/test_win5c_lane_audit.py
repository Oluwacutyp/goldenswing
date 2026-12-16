"""Windows5 slice C: atomic state persistence / file races.

Failing-first audit: torn/corrupt state must never read as valid
or silently reset a halt, predictable tmp names must never be
written through, FIFO/device shapes must refuse promptly rather
than block, and junk shapes must fail closed with a named error
instead of crashing far from the seam or silently succeeding.
All probes are scratch-only (tmp_path).
"""
from __future__ import annotations

import json
import os
import threading

import pytest


def _run_promptly(fn, timeout=5.0):
    """Run fn in a daemon thread; a blocking open (FIFO) is a
    failure, not a hung suite."""
    box = {}

    def target():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - test probe
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    assert not thread.is_alive(), "operation blocked (FIFO/device?)"
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _plant_tmp_symlink(tmp_path, victim_name="victim.txt"):
    victim = tmp_path / victim_name
    victim.write_text("VICTIM-ORIGINAL", encoding="utf-8")
    return victim


# --------------------------------------------------------------- state_io

def test_validate_refuses_com0_lpt0_and_device_namespace():
    from goldenswing.state_io import validate_state_path

    for bad in ("COM0.json", "LPT0", "a/COM0/b.json",
                r"\\.\pipe\evil", r"\\?\C:\data\j.jsonl",
                "//./pipe/evil"):
        with pytest.raises(ValueError):
            validate_state_path(bad)
    # Legitimate shapes still pass.
    validate_state_path(r"C:\data\j.jsonl")
    validate_state_path(r"\\srv\share\j.jsonl")
    validate_state_path("data/journal.jsonl")


def test_sanitize_name_fallback_cannot_traverse():
    from goldenswing.state_io import sanitize_name_component

    for fallback in ("../evil", "..\\evil", "CON", "", "a/b"):
        out = sanitize_name_component("", fallback=fallback)
        assert "/" not in out and "\\" not in out
        assert out not in ("", ".", "..", "CON")
    assert sanitize_name_component("ok-name") == "ok-name"


def test_replace_with_retry_degenerate_attempts_never_silent(
        tmp_path, monkeypatch):
    from goldenswing import state_io

    src = tmp_path / "a.tmp"
    dst = tmp_path / "b.json"
    src.write_text("x", encoding="utf-8")
    for junk in (0, -3, 1.5, True, "3"):
        with pytest.raises((TypeError, ValueError)):
            state_io.replace_with_retry(src, dst, attempts=junk)
        assert src.exists() and not dst.exists()


def test_atomic_write_text_refuses_bytes_and_preserves_old(tmp_path):
    from goldenswing.state_io import atomic_write_text

    path = tmp_path / "state.json"
    path.write_text("OLD-GOOD", encoding="utf-8")
    with pytest.raises(TypeError):
        atomic_write_text(path, b"hello")  # type: ignore[arg-type]
    assert path.read_text(encoding="utf-8") == "OLD-GOOD"


def test_atomic_and_append_refuse_duplicate_wire_keys(tmp_path):
    from goldenswing.state_io import append_jsonl, atomic_write_json

    path = tmp_path / "state.json"
    path.write_text('{"halted": true}', encoding="utf-8")
    # {1: .., "1": ..} serializes to duplicate JSON keys; a
    # lenient reader keeps only the second value.
    with pytest.raises((TypeError, ValueError)):
        atomic_write_json(path, {1: "a", "1": "b"})
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "halted": True}
    journal = tmp_path / "j.jsonl"
    with pytest.raises((TypeError, ValueError)):
        append_jsonl(journal, {"nested": {True: 1, "true": 2}})
    assert not journal.exists()


def test_append_jsonl_fifo_refuses_promptly(tmp_path):
    from goldenswing.state_io import append_jsonl

    fifo = tmp_path / "journal.jsonl"
    os.mkfifo(fifo)
    with pytest.raises(OSError):
        _run_promptly(lambda: append_jsonl(fifo, {"a": 1}))


def test_fsync_dir_fifo_and_file_return_promptly(tmp_path):
    from goldenswing.state_io import fsync_dir

    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    _run_promptly(lambda: fsync_dir(fifo))
    plain = tmp_path / "plain"
    plain.write_text("x", encoding="utf-8")
    _run_promptly(lambda: fsync_dir(plain))


def test_quarantine_refuses_directory_and_fifo(tmp_path):
    from goldenswing.state_io import quarantine

    directory = tmp_path / "state.json"
    directory.mkdir()
    (directory / "inner.txt").write_text("keep", encoding="utf-8")
    assert quarantine(directory) is None
    assert (directory / "inner.txt").read_text(
        encoding="utf-8") == "keep"

    fifo = tmp_path / "other.json"
    os.mkfifo(fifo)
    assert _run_promptly(lambda: quarantine(fifo)) is None
    assert fifo.exists()


# --------------------------------------------------------------- risk halt

def test_risk_duplicate_halted_keys_never_clear_halt(tmp_path):
    from goldenswing.execution.risk import RiskGuards

    path = tmp_path / "risk.json"
    path.write_text(
        '{"halted": true, "halt_causes": ["consecutive_losses"],'
        ' "halt_reason": "streak", "halted": false}',
        encoding="utf-8")
    guards = RiskGuards(path)
    assert guards.state["halted"] is True
    assert guards.load_error


def test_risk_fifo_state_halts_fail_closed_promptly(tmp_path):
    from goldenswing.execution.risk import RiskGuards

    path = tmp_path / "risk.json"
    os.mkfifo(path)
    guards = _run_promptly(lambda: RiskGuards(path))
    assert guards.state["halted"] is True
    assert guards.load_error


def test_crash_mid_write_torn_tmp_restart_keeps_halt(tmp_path):
    """Composed rehearsal: halt latched + saved, a crash leaves
    a torn tmp sibling (never replaced), restart reads the last
    good state and the halt latch survives."""
    from goldenswing.execution.risk import RiskGuards

    path = tmp_path / "risk.json"
    guards = RiskGuards(path)
    guards.record_outcome(-10.0, 10000.0)
    # Latch a consecutive-losses halt through the public seam.
    for _ in range(8):
        guards.record_outcome(-10.0, 10000.0)
    if not guards.state["halted"]:
        # Fall back to a directly persisted latched state.
        state = dict(guards.state)
        state.update(halted=True,
                     halt_causes=["consecutive_losses"],
                     halt_reason="streak")
        path.write_text(json.dumps(state), encoding="utf-8")
    assert RiskGuards(path).state["halted"] is True
    # Crash mid-write: torn tmp beside the good file.
    (tmp_path / ".risk.json.deadbeef.tmp").write_text(
        '{"halted": fal', encoding="utf-8")
    restarted = RiskGuards(path)
    assert restarted.state["halted"] is True
    assert restarted.load_error is None


# --------------------------------------------------------------- state_store

def test_playbook_reserved_huge_and_case_names(tmp_path):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    store.save_playbook("CON", {"name": "CON"})
    assert store.load_playbook("CON") == {"name": "CON"}
    store.save_playbook("x" * 300, {"name": "huge"})
    assert store.load_playbook("x" * 300) == {"name": "huge"}
    # Case-only difference must not merge on a case-insensitive
    # filesystem (the MT5 box): distinct files, distinct state.
    store.save_playbook("Alpha", {"name": "Alpha"})
    store.save_playbook("alpha", {"name": "alpha"})
    assert store.load_playbook("Alpha") == {"name": "Alpha"}
    assert store.load_playbook("alpha") == {"name": "alpha"}
    files = {p.name for p in
             (tmp_path / "store" / "playbooks").glob("*.json")}
    assert len(files) == 4


def test_playbook_legacy_file_still_loads(tmp_path):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    legacy = tmp_path / "store" / "playbooks" / "Alpha.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text('{"pending": [1]}', encoding="utf-8")
    assert store.load_playbook("Alpha") == {"pending": [1]}


def test_state_store_strict_json_loads(tmp_path):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    store.save_meta({"ok": 1})
    meta = tmp_path / "store" / "meta.json"
    for junk in ('{"a": NaN}', '{"a": 1, "a": 2}',
                 '{"a": Infinity}'):
        meta.write_text(junk, encoding="utf-8")
        assert store.load_meta() == {}
        assert store.load_error


def test_state_store_fifo_loads_refuse_promptly(tmp_path):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    (tmp_path / "store").mkdir(parents=True)
    os.mkfifo(tmp_path / "store" / "meta.json")
    assert _run_promptly(store.load_meta) == {}
    assert store.load_error
    os.mkfifo(tmp_path / "store" / "bars.pkl")
    assert _run_promptly(store.load_bars) is None
    assert store.load_error


def test_state_store_key_symlink_and_race(tmp_path, monkeypatch):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    key_path = tmp_path / "store.hmac-key"
    foreign = tmp_path / "foreign-key"
    foreign.write_bytes(b"K" * 32)
    key_path.symlink_to(foreign)
    # A planted key symlink means the signing key is attacker-
    # known: refuse it rather than sign/verify with it.
    assert store._sign_key() is None
    assert store._sign_key(create=True) is None
    key_path.unlink()

    # Race: another process creates the key between our exists
    # check and our O_EXCL create — read the winner, don't fail.
    real_open = os.open
    winner = b"W" * 32

    def racing_open(path, flags, mode=0o777, **kw):
        if str(path) == str(key_path) and flags & os.O_EXCL:
            fd = real_open(path, flags, mode)
            os.write(fd, winner)
            os.close(fd)
            raise FileExistsError(str(path))
        return real_open(path, flags, mode, **kw)

    monkeypatch.setattr(os, "open", racing_open)
    assert store._sign_key(create=True) == winner


def test_state_store_clear_dangling_and_symlinked_playbooks(tmp_path):
    from goldenswing.execution.state_store import StateStore

    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("keep", encoding="utf-8")
    root = tmp_path / "store"
    root.mkdir()
    os.symlink(foreign, root / "playbooks")
    os.symlink(tmp_path / "nowhere", root / "meta.json")
    StateStore(root).clear()
    # Foreign target untouched; the links themselves are gone.
    assert (foreign / "keep.txt").read_text(
        encoding="utf-8") == "keep"
    assert not os.path.lexists(root / "playbooks")
    assert not os.path.lexists(root / "meta.json")


# --------------------------------------------------------------- snapshot

def test_snapshot_manifest_junk_shapes_fail_named(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    for junk in ("[]", '{"snapshots": {}}',
                 '{"snapshots": [{"path": "x"}]}',
                 ('{"snapshots": [{"watermark": "1",'
                  ' "path": "x"}]}'),
                 '{"snapshots": [], "cold_ranges": {}}'):
        store.manifest_path.write_text(junk, encoding="utf-8")
        with pytest.raises(ValueError):
            store.read_manifest()


def test_snapshot_write_manifest_strict_json(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    store.write_manifest({"snapshots": [], "cold_ranges": [],
                          "x": float("nan")})
    text = store.manifest_path.read_text(encoding="utf-8")
    assert "NaN" not in text
    assert store.read_manifest()["x"] is None


def test_snapshot_verify_junk_is_false_not_crash():
    from goldenswing.engine.snapshot import verify_snapshot

    for meta in ({}, {"page_count": 1},
                 {"page_count": "x", "page_hashes": [],
                  "chain_n": "zz", "watermark": -1,
                  "merkle_root": "x", "snapshot_root": "y"},
                 {"page_count": 1, "page_hashes": [],
                  "chain_n": "00" * 32, "watermark": 1,
                  "merkle_root": "x", "snapshot_root": "y"},
                 None, []):
        assert verify_snapshot(meta, [b"a" * 4096]) is False


def test_snapshot_watermark_junk_refused(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    for junk in (1.9, True, -1, "10", float("nan"), 2 ** 70):
        with pytest.raises((TypeError, ValueError)):
            store.write_snapshot(junk, b"\x00" * 32, [b"a" * 4096])
    assert not list((tmp_path / "snap").glob("snapshot-*.json"))


def test_snapshot_load_refuses_outside_and_mismatched(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    store.write_snapshot(10, b"\x01" * 32, [b"A" * 4096])
    assert store.load_snapshot(10)["watermark"] == 10
    # Manifest pointing outside the store dir is not followed.
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(
        {"watermark": 10, "snapshot_root": "x"}), encoding="utf-8")
    manifest = store.read_manifest()
    manifest["snapshots"][0]["path"] = str(outside)
    store.write_manifest(manifest)
    with pytest.raises((ValueError, OSError)):
        store.load_snapshot(10)
    # A snapshot whose root disagrees with the manifest is
    # corrupt, never trusted as-is.
    store.write_snapshot(11, b"\x02" * 32, [b"B" * 4096])
    snap = tmp_path / "snap" / "snapshot-11.json"
    meta = json.loads(snap.read_text(encoding="utf-8"))
    meta["snapshot_root"] = "0" * 64
    snap.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises((ValueError, OSError)):
        store.load_snapshot(11)


def test_snapshot_cleanup_skips_directories(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    (tmp_path / "snap" / "dir.tmp").mkdir()
    (tmp_path / "snap" / "orphan.tmp").write_text(
        "x", encoding="utf-8")
    removed = store.cleanup_orphans()
    assert removed == ["orphan.tmp"]
    assert (tmp_path / "snap" / "dir.tmp").is_dir()


# ------------------------------------------------- fixed-tmp state writers

def test_scenario_book_tmp_symlink_not_written_through(tmp_path):
    from goldenswing.execution.scenario_book import (
        STATE_KIND,
        STATE_VERSION,
        ScenarioBookStore,
    )

    victim = _plant_tmp_symlink(tmp_path)
    path = tmp_path / "book.json"
    os.symlink(victim, tmp_path / "book.json.tmp")
    store = ScenarioBookStore(path)
    state = {"kind": STATE_KIND, "version": STATE_VERSION}
    # Fill required keys generically if the envelope grows.
    from goldenswing.execution import scenario_book as sb
    for key in getattr(sb, "STATE_KEYS", ()):
        state.setdefault(key, {})
    store.save(state)
    assert victim.read_text(encoding="utf-8") == "VICTIM-ORIGINAL"
    assert not path.is_symlink()
    assert store.load()["kind"] == STATE_KIND


def test_narrative_tmp_symlink_not_written_through(tmp_path):
    from goldenswing.live.narrative import (
        NarrativeState,
        load_narrative_state,
        save_narrative_state,
    )

    victim = _plant_tmp_symlink(tmp_path)
    path = tmp_path / "narrative.json"
    os.symlink(victim, tmp_path / "narrative.json.tmp")
    save_narrative_state(path, NarrativeState())
    assert victim.read_text(encoding="utf-8") == "VICTIM-ORIGINAL"
    assert not path.is_symlink()
    state, status, _msg = load_narrative_state(path)
    assert status == "ok" and state is not None


def test_regime_tmp_symlink_not_written_through(tmp_path):
    from goldenswing.live.regime_state import (
        RegimeState,
        load_regime_state,
        save_regime_state,
    )

    victim = _plant_tmp_symlink(tmp_path)
    path = tmp_path / "regime.json"
    os.symlink(victim, tmp_path / "regime.json.tmp")
    save_regime_state(path, RegimeState())
    assert victim.read_text(encoding="utf-8") == "VICTIM-ORIGINAL"
    assert not path.is_symlink()
    state, status, _msg = load_regime_state(path)
    assert status == "ok" and state is not None


def test_monitor_tmp_symlinks_not_written_through(tmp_path):
    from goldenswing.live.monitor import DivergenceMonitor, LiveStats, write_snapshot

    victim = _plant_tmp_symlink(tmp_path)
    snap = tmp_path / "snapshot.json"
    os.symlink(victim, tmp_path / "snapshot.json.tmp")
    write_snapshot(str(snap), LiveStats(), 0)
    assert victim.read_text(encoding="utf-8") == "VICTIM-ORIGINAL"
    assert not snap.is_symlink()

    monitor = DivergenceMonitor(state_dir=str(tmp_path / "mon"))
    streaks = tmp_path / "mon" / "segment_streaks.json"
    os.symlink(victim, tmp_path / "mon" / "segment_streaks.json.tmp")
    monitor._save_segment_streaks({"a": {"streak": 1, "last_n": 2}})
    assert victim.read_text(encoding="utf-8") == "VICTIM-ORIGINAL"
    assert not streaks.is_symlink()
    assert monitor._load_segment_streaks()["a"]["streak"] == 1


def test_situation_latest_tmp_symlink_not_written_through(tmp_path):
    from goldenswing.live.situation import SituationKeeper

    keeper = SituationKeeper(tmp_path / "sit")
    victim = _plant_tmp_symlink(tmp_path)
    planted = keeper.latest_path.with_suffix(
        keeper.latest_path.suffix + ".tmp")
    os.symlink(victim, planted)
    keeper._write_latest_file({"version": 1, "x": float("nan")})
    assert victim.read_text(encoding="utf-8") == "VICTIM-ORIGINAL"
    assert not keeper.latest_path.is_symlink()
    payload = json.loads(
        keeper.latest_path.read_text(encoding="utf-8"))
    assert payload["situation"]["x"] is None


# --------------------------------------------------------------- journal lock

def test_journal_lock_long_name_and_fifo_lock(tmp_path):
    from goldenswing.live.journal_lock import journal_transaction

    journal = tmp_path / ("j" * 245 + ".jsonl")
    with journal_transaction(str(journal)) as acquired:
        assert acquired is True
    # A FIFO planted at the lock path must refuse, not lock a
    # pipe while another writer locks the real file.
    journal2 = tmp_path / "journal.jsonl"
    os.mkfifo(tmp_path / "journal.jsonl.lock")
    with pytest.raises(OSError):
        _run_promptly(
            lambda: journal_transaction(str(journal2)).__enter__())


def test_journal_lock_replaced_lock_file_reacquires(tmp_path,
                                                      monkeypatch):
    """Lock-file identity: if the lock file is unlinked and
    recreated while we wait, flocking the old inode must not
    count as holding the journal lock."""
    from goldenswing.live import journal_lock

    journal = tmp_path / "journal.jsonl"
    journal.write_text("{}\n", encoding="utf-8")
    real_lock = journal_lock._lock_exclusive
    swapped = []

    def swapping_lock(f, blocking, _msvcrt=None):
        ok = real_lock(f, blocking, _msvcrt=_msvcrt)
        if ok and not swapped:
            swapped.append(True)
            lock_path = tmp_path / "journal.jsonl.lock"
            lock_path.unlink()
            lock_path.write_text("", encoding="utf-8")
        return ok

    monkeypatch.setattr(journal_lock, "_lock_exclusive",
                        swapping_lock)
    with journal_lock.journal_transaction(str(journal)) as ok:
        assert ok is True
        # The lock we hold is the lock file now on disk: a
        # second (non-blocking, other-thread) acquirer is
        # contested, proving both name the same inode.
        result = {}

        def contender():
            with journal_lock.journal_transaction(
                    str(journal), blocking=False) as got:
                result["got"] = got

        thread = threading.Thread(target=contender, daemon=True)
        thread.start()
        thread.join(5)
        assert not thread.is_alive()
        assert result["got"] is False


# --------------------------------------------------------------- storage/memory

def test_read_cold_blocks_junk_and_fifo(tmp_path):
    from goldenswing.engine.storage import read_cold_blocks

    path = tmp_path / "cold.bin"
    path.write_bytes(b"A" * 8192)
    assert read_cold_blocks(str(path), 10, 100) == b"A" * 100
    for offset, length in ((-1, 10), (0, -5), (1.5, 10),
                           (0, 2 ** 62), (True, 10)):
        with pytest.raises((TypeError, ValueError, OSError)):
            read_cold_blocks(str(path), offset, length)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    with pytest.raises(OSError):
        _run_promptly(lambda: read_cold_blocks(str(fifo), 0, 10))


def test_ring_submit_junk_never_corrupts():
    from goldenswing.engine.storage import Ring

    ring = Ring(sq_capacity=2, cq_capacity=2)
    with pytest.raises((TypeError, ValueError, KeyError)):
        ring.submit({"no_user_data": 1})
    assert ring.sq == [] and ring.outstanding == {}
    ring.submit({"user_data": 1})
    with pytest.raises((TypeError, ValueError)):
        ring.submit({"user_data": 1})
    assert len(ring.sq) == 1


def test_memory_watch_interval_junk_is_bounded():
    from goldenswing.execution.gs_memory import MemoryWatch

    for junk in (float("inf"), float("nan"), "300", None, -5):
        watch = MemoryWatch(log_fn=lambda line: None,
                            interval_s=junk)
        assert 1.0 <= watch._interval <= 86400.0
