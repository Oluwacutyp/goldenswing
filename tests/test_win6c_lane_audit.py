"""Windows6 slice C: atomic state / windows filesystem paths.

Failing-first audit for NEW degenerate variants beyond win5c:
overflow-exponent JSON reading back as inf, dangling-symlink
state reading as fresh, symlink write-through on append/journal,
degenerate store directories (''/'.'/'/' naming cwd/root),
corrupt-manifest writes destroying the retained snapshot, and
respelt (case/unicode/escape) duplicates.  Scratch-only probes;
blocking shapes run under a timeout thread.
"""
from __future__ import annotations

import json
import os
import threading

import pytest


def _promptly(fn, timeout=5.0):
    box = {}

    def target():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - probe
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    assert not thread.is_alive(), "operation blocked (FIFO/device?)"
    if "error" in box:
        raise box["error"]
    return box.get("value")


# ------------------------------------------------------------ state_io

def test_loads_overflow_exponent_is_not_inf():
    from goldenswing.state_io import loads_state_json

    for text in ('{"halted": false, "peak": 1e999}',
                 '{"x": -1e999}', "[1e400]"):
        with pytest.raises(ValueError):
            loads_state_json(text)
    assert loads_state_json('{"x": 1e308}')["x"] == 1e308


def test_loads_deep_nesting_is_value_error_not_recursion():
    from goldenswing.state_io import loads_state_json

    with pytest.raises(ValueError):
        loads_state_json("[" * 5000 + "]" * 5000)


def test_loads_respelled_duplicate_keys_refused():
    from goldenswing.state_io import loads_state_json

    with pytest.raises(ValueError):
        loads_state_json(
            '{"halted": true, "\\u0068alted": false}')


def test_validate_unc_without_share_or_file_refused():
    from goldenswing.state_io import validate_state_path

    for bad in (r"\\server", r"\\server\share", "//server",
                r"\\GLOBALROOT\Device\HarddiskVolume1\j.jsonl",
                r"\\globalroot\device\j.jsonl"):
        with pytest.raises(ValueError):
            validate_state_path(bad)
    validate_state_path(r"\\server\share\j.jsonl")
    validate_state_path(r"\\server\share", allow_dir=True)


def test_validate_unexpanded_home_and_env_spellings_refused():
    from goldenswing.state_io import validate_state_path

    for bad in ("~operator/j.jsonl", "$HOME/j.jsonl",
                "${HOME}/j.jsonl", "data/$STATE_DIR/j.jsonl",
                "data/\u202eevil.jsonl"):
        with pytest.raises(ValueError):
            validate_state_path(bad)
    validate_state_path("data/price$5.jsonl")
    validate_state_path("data/~backup.jsonl")


def test_sanitize_reserved_branch_fallback_cannot_traverse():
    from goldenswing.state_io import sanitize_name_component

    for fallback in ("../../evil", "..\\evil", "a/b", "x:y"):
        out = sanitize_name_component("CON", fallback=fallback)
        assert "/" not in out and "\\" not in out and ":" not in out
        assert out.split(".", 1)[0].upper() not in ("CON", "..")


def test_sanitize_max_len_bounded_to_component_limit():
    from goldenswing.state_io import sanitize_name_component

    out = sanitize_name_component("x" * 400, max_len=400)
    assert len(out.encode("utf-8")) <= 255
    out = sanitize_name_component("\u6c49" * 200, max_len=200)
    assert len(out.encode("utf-8")) <= 255


def test_replace_refuses_non_regular_src(tmp_path):
    from goldenswing.state_io import replace_with_retry

    dst = tmp_path / "state.json"
    dst.write_text("ORIGINAL", encoding="utf-8")
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM", encoding="utf-8")
    link = tmp_path / "link.tmp"
    link.symlink_to(victim)
    with pytest.raises(OSError):
        replace_with_retry(link, dst)
    assert dst.read_text(encoding="utf-8") == "ORIGINAL"
    assert victim.read_text(encoding="utf-8") == "VICTIM"
    if hasattr(os, "mkfifo"):
        fifo = tmp_path / "fifo.tmp"
        os.mkfifo(fifo)
        with pytest.raises(OSError):
            replace_with_retry(fifo, dst)
        assert dst.read_text(encoding="utf-8") == "ORIGINAL"


def test_replace_same_file_respelled_refused(tmp_path):
    from goldenswing.state_io import replace_with_retry

    src = tmp_path / "state.json"
    src.write_text("ORIGINAL", encoding="utf-8")
    with pytest.raises(OSError):
        replace_with_retry(src, tmp_path / "." / "state.json")
    assert src.read_text(encoding="utf-8") == "ORIGINAL"
    alias = tmp_path / "alias.json"
    os.link(src, alias)
    with pytest.raises(OSError):
        replace_with_retry(alias, src)
    assert src.read_text(encoding="utf-8") == "ORIGINAL"
    assert alias.read_text(encoding="utf-8") == "ORIGINAL"


def test_replace_attempts_and_sleep_bounded(tmp_path):
    from goldenswing.state_io import replace_with_retry

    src = tmp_path / "a.tmp"
    dst = tmp_path / "b.json"
    src.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        replace_with_retry(src, dst, attempts=10 ** 9)
    with pytest.raises((TypeError, ValueError)):
        replace_with_retry(src, dst, _sleep=None)
    assert src.exists() and not dst.exists()


def test_append_symlink_write_through_refused(tmp_path):
    from goldenswing.state_io import append_jsonl

    # Alias to an existing regular journal is pinned (conc4a);
    # a dangling link creating its target is not.
    dangling_target = tmp_path / "created-by-append.txt"
    dangling = tmp_path / "dangling.jsonl"
    dangling.symlink_to(dangling_target)
    with pytest.raises(OSError):
        append_jsonl(dangling, {"type": "open"})
    assert not dangling_target.exists()


def test_append_directory_refused_uniformly(tmp_path):
    from goldenswing.state_io import append_jsonl

    with pytest.raises(OSError):
        append_jsonl(tmp_path, {"type": "open"})


def test_atomic_write_final_symlink_replaces_link_not_victim(tmp_path):
    from goldenswing.state_io import atomic_write_text

    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM-ORIGINAL", encoding="utf-8")
    state = tmp_path / "state.json"
    state.symlink_to(victim)
    atomic_write_text(state, "fresh")
    assert victim.read_text(encoding="utf-8") == "VICTIM-ORIGINAL"
    assert not state.is_symlink()
    assert state.read_text(encoding="utf-8") == "fresh"


def test_lock_key_case_and_unicode_respellings_share(tmp_path):
    from goldenswing import state_io

    a = state_io._lock_for(tmp_path / "State.json")
    b = state_io._lock_for(tmp_path / "state.json")
    assert a is b
    c = state_io._lock_for(tmp_path / "caf\u00e9.json")
    d = state_io._lock_for(tmp_path / "cafe\u0301.json")
    assert c is d


def test_atomic_write_symlink_loop_parent_typed_error(tmp_path):
    from goldenswing.state_io import atomic_write_text

    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    with pytest.raises((OSError, ValueError)):
        atomic_write_text(tmp_path / "a" / "state.json", "x")


def test_read_state_bytes_oversized_refused(tmp_path):
    from goldenswing.state_io import read_state_bytes

    big = tmp_path / "big.json"
    with open(big, "wb") as fh:
        fh.truncate(65 * 1024 * 1024)
    with pytest.raises(OSError):
        read_state_bytes(big)


def test_atomic_write_json_deep_nesting_no_recursion_crash(tmp_path):
    from goldenswing.state_io import atomic_write_json, loads_state_json

    obj = cur = {}
    for _ in range(5000):
        cur["n"] = {}
        cur = cur["n"]
    path = tmp_path / "deep.json"
    atomic_write_json(path, obj)
    assert isinstance(loads_state_json(path.read_text()), dict)


def test_secret_past_depth_64_still_refused(tmp_path):
    # battery77: depth alone is not secret-bearing (the clean
    # 5000-deep nest above writes), but a secret buried past
    # the old depth-64 blanket is found by the iterative scan
    # and still refuses — no depth blind spot either way.
    from goldenswing.state_io import atomic_write_json, secret_bearing

    obj = cur = {}
    for _ in range(500):
        cur["n"] = {}
        cur = cur["n"]
    cur["api_key"] = "hunter2secretvalue"
    assert secret_bearing(obj) is True
    path = tmp_path / "deep_secret.json"
    with pytest.raises(ValueError):
        atomic_write_json(path, obj)
    assert not path.exists()


def test_risk_overflow_and_torn_state_never_clears_halt(tmp_path):
    from goldenswing.execution.risk import RiskGuards

    path = tmp_path / "risk.json"
    path.write_text(
        '{"halted": true, "halt_causes": ["consecutive_losses"],'
        ' "peak_balance": 1e999}', encoding="utf-8")
    guards = RiskGuards(path)
    assert guards._state["halted"] is True
    assert guards.load_error


# ----------------------------------------------------------- state_store

def test_state_store_degenerate_directory_refused(tmp_path, monkeypatch):
    from goldenswing.execution.state_store import StateStore

    monkeypatch.chdir(tmp_path)
    for bad in ("", ".", "..", "/", "~", "CON", "store.",
                "store:ads", "C:store"):
        with pytest.raises((ValueError, OSError)):
            StateStore(bad)


def test_state_store_dangling_symlink_loads_named_not_fresh(tmp_path):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    (tmp_path / "store").mkdir()
    (tmp_path / "store" / "meta.json").symlink_to(
        tmp_path / "gone.json")
    assert store.load_meta() == {}
    assert store.load_error
    store2 = StateStore(tmp_path / "store")
    (tmp_path / "store" / "paper.json").symlink_to(
        tmp_path / "gone2.json")
    assert store2.load_paper() == {}
    assert store2.load_error
    store3 = StateStore(tmp_path / "store")
    (tmp_path / "store" / "bars.pkl").symlink_to(
        tmp_path / "gone3.pkl")
    assert store3.load_bars() is None
    assert store3.load_error


def test_state_store_playbooks_ancestor_symlink_refused(tmp_path):
    from goldenswing.execution.state_store import StateStore

    victim_dir = tmp_path / "victim"
    victim_dir.mkdir()
    store = StateStore(tmp_path / "store")
    (tmp_path / "store").mkdir()
    (tmp_path / "store" / "playbooks").symlink_to(
        victim_dir, target_is_directory=True)
    with pytest.raises(OSError):
        store.save_playbook("alpha", {"x": 1})
    assert list(victim_dir.iterdir()) == []


def test_state_store_clear_swapped_symlink_victim_intact(tmp_path):
    from goldenswing.execution.state_store import StateStore

    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "meta.json").write_text("VICTIM", encoding="utf-8")
    (victim / "playbooks").mkdir()
    (victim / "playbooks" / "a.json").write_text(
        "VICTIM", encoding="utf-8")
    store = StateStore(tmp_path / "store")
    (tmp_path / "store").symlink_to(victim, target_is_directory=True)
    store.clear()
    assert (victim / "meta.json").read_text() == "VICTIM"
    assert (victim / "playbooks" / "a.json").read_text() == "VICTIM"


def test_state_store_legacy_surrogate_and_device_names(tmp_path):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    assert store.load_playbook("bad\ud800name") == {}
    assert store.load_playbook("CON") == {}


def test_state_store_huge_key_file_refused(tmp_path):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    key = tmp_path / "store.hmac-key"
    with open(key, "wb") as fh:
        fh.truncate(1024 * 1024)
    assert store._read_sign_key() is None


# -------------------------------------------------------------- snapshot

def test_snapshot_store_degenerate_directory_refused(
        tmp_path, monkeypatch):
    from goldenswing.engine.snapshot import SnapshotStore

    monkeypatch.chdir(tmp_path)
    for bad in ("", ".", "..", "/", "~", "CON", "snap."):
        with pytest.raises((ValueError, OSError)):
            SnapshotStore(bad)


def test_snapshot_dangling_manifest_not_empty(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    store.manifest_path.symlink_to(tmp_path / "gone.json")
    with pytest.raises(ValueError):
        store.read_manifest()


def test_snapshot_corrupt_manifest_write_preserves_snapshot(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    store.write_snapshot(1, b"\x01" * 32, [b"a" * 4096])
    snap = tmp_path / "snap" / "snapshot-1.json"
    original = snap.read_text(encoding="utf-8")
    store.manifest_path.write_text("{torn", encoding="utf-8")
    with pytest.raises(ValueError):
        store.write_snapshot(1, b"\x02" * 32, [b"b" * 4096])
    assert snap.read_text(encoding="utf-8") == original


def test_snapshot_write_manifest_junk_shape_refused(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    for junk in ({"snapshots": "junk"}, {"snapshots": [{"x": 1}]},
                 {"snapshots": [
                     {"watermark": 1, "path": "a.json"},
                     {"watermark": 1, "path": "b.json"}]}):
        with pytest.raises((TypeError, ValueError)):
            store.write_manifest(junk)
    assert not store.manifest_path.exists()


def test_snapshot_duplicate_watermark_manifest_refused(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    store.manifest_path.write_text(json.dumps({"snapshots": [
        {"watermark": 1, "path": str(tmp_path / "snap" / "a.json")},
        {"watermark": 1, "path": str(tmp_path / "snap" / "b.json")}],
        "cold_ranges": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        store.read_manifest()


def test_snapshot_prune_junk_truthy_gates_refused(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    assert store.prune_hot_copy(
        1, cold_verified="false", grace_passed="no",
        readers_drained=1) is False
    assert store.prune_hot_copy(
        1, cold_verified=True, grace_passed=True,
        readers_drained=True) is True


def test_snapshot_cleanup_case_respelled_referenced_kept(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    keep = tmp_path / "snap" / "Keep.tmp"
    keep.write_text("referenced", encoding="utf-8")
    store.manifest_path.write_text(json.dumps({"snapshots": [
        {"watermark": 1,
         "path": str(tmp_path / "snap" / "keep.tmp")}],
        "cold_ranges": []}), encoding="utf-8")
    removed = store.cleanup_orphans()
    assert keep.exists()
    assert "Keep.tmp" not in removed


# --------------------------------------------------------------- journal

def _authority():
    from goldenswing.engine.journal import FencedAuthority

    return FencedAuthority(1, 1, "leader", 1, b"s" * 32)


def test_journal_dangling_symlink_never_creates_victim(tmp_path):
    from goldenswing.engine.journal import CorruptionError, DeterministicJournal

    victim = tmp_path / "victim.bin"
    link = tmp_path / "journal.bin"
    link.symlink_to(victim)
    with pytest.raises(CorruptionError):
        DeterministicJournal(str(link), _authority())
    assert not victim.exists()


def test_journal_symlink_to_fifo_refused(tmp_path):
    from goldenswing.engine.journal import CorruptionError, DeterministicJournal

    if not hasattr(os, "mkfifo"):
        pytest.skip("no FIFO")
    fifo = tmp_path / "fifo.bin"
    os.mkfifo(fifo)
    link = tmp_path / "journal.bin"
    link.symlink_to(fifo)
    with pytest.raises(CorruptionError):
        _promptly(lambda: DeterministicJournal(
            str(link), _authority()))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFO")
def test_journal_verify_fifo_prompt_false(tmp_path):
    from goldenswing.engine.journal import DeterministicJournal

    path = tmp_path / "journal.bin"
    journal = DeterministicJournal(str(path), _authority())
    path.unlink(missing_ok=True)
    os.mkfifo(path)
    assert _promptly(journal.verify) is False


# ------------------------------------------------- unrouted state stores

def test_setup_lifecycle_duplicate_and_dangling(tmp_path):
    from goldenswing.execution.setup_lifecycle import SetupLifecycleStore

    path = tmp_path / "setups.json"
    path.write_text(
        '{"setups": [], "setups": []}', encoding="utf-8")
    with pytest.raises(ValueError):
        SetupLifecycleStore(path)
    path.unlink()
    path.symlink_to(tmp_path / "gone.json")
    with pytest.raises((ValueError, OSError)):
        SetupLifecycleStore(path)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFO")
def test_setup_lifecycle_fifo_prompt(tmp_path):
    from goldenswing.execution.setup_lifecycle import SetupLifecycleStore

    path = tmp_path / "setups.json"
    os.mkfifo(path)
    with pytest.raises((ValueError, OSError)):
        _promptly(lambda: SetupLifecycleStore(path))


def test_thesis_duplicate_keys_and_dangling(tmp_path):
    from goldenswing.execution.judgment_thesis import (
        STATE_KEYS,
        STATE_KIND,
        STATE_VERSION,
        ThesisStateError,
        ThesisStateStore,
    )

    path = tmp_path / "thesis.json"
    payload = {k: None for k in STATE_KEYS}
    payload.update(kind=STATE_KIND, version=STATE_VERSION)
    text = json.dumps(payload)
    dup = text[:-1] + f', "version": {STATE_VERSION}' + "}"
    path.write_text(dup, encoding="utf-8")
    store = ThesisStateStore(path)
    with pytest.raises(ThesisStateError):
        store.load()
    path.unlink()
    path.symlink_to(tmp_path / "gone.json")
    assert store.exists() is True
    with pytest.raises(ThesisStateError):
        store.load()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFO")
def test_thesis_fifo_prompt(tmp_path):
    from goldenswing.execution.judgment_thesis import ThesisStateError, ThesisStateStore

    path = tmp_path / "thesis.json"
    os.mkfifo(path)
    with pytest.raises(ThesisStateError):
        _promptly(lambda: ThesisStateStore(path).load())


def test_calibration_duplicate_dangling_and_overflow(tmp_path):
    from goldenswing.forecast.calibration import load_state

    path = tmp_path / "cal.json"
    path.write_text(
        '{"resolved_total": 5, "resolved_total": 0}',
        encoding="utf-8")
    state, quarantined = load_state(path)
    assert quarantined is True
    assert state["resolved_total"] == 0
    path.write_text('{"resolved_total": 1e999}', encoding="utf-8")
    state, quarantined = load_state(path)
    # Field-poison degrades per-field, never as inf.
    assert quarantined is False
    assert state["resolved_total"] == 0
    dangling = tmp_path / "dangling.json"
    dangling.symlink_to(tmp_path / "gone.json")
    state, quarantined = load_state(dangling)
    assert quarantined is True


def test_learning_record_overflow_and_deep_refused():
    from goldenswing.execution.learning import _loads_record

    with pytest.raises(ValueError):
        _loads_record(b'{"r_net": 1e999}')
    with pytest.raises(ValueError):
        _loads_record(b"[" * 5000 + b"]" * 5000)
