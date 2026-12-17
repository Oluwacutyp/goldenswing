"""Windows round7 slice C audit: atomic state / windows paths.

NEW degenerate shapes beyond win4c-win6c: underflow-to-zero and
float-representability numerics, NFC/format-char key respellings,
sanitize-key collisions, hardlink write-through (append + HMAC
key), store-dir symlink swap after construction, lowercase
reserved playbook names, manifest respelled duplicates, torn
manifest flip destroying the retained snapshot, unbounded writes
past the reader cap.  Scratch-only probes (tmp_path).
"""
from __future__ import annotations

import json
import os
from decimal import Decimal

import pytest

# --------------------------------------------------------------- state_io

def test_validate_new_env_bidi_c1_surrogate_long_shapes():
    from goldenswing.state_io import validate_state_path

    for bad in ("~+/x.json", "!HOME!/x.json", "$(HOME)/x.json",
                "a\u200e.json", "a\u061c.json", "a\u0085.json",
                "a\u200b.json", "a\u2060.json",
                "store/\ud800.json", "a/" * 3000 + "x.json"):
        with pytest.raises(ValueError):
            validate_state_path(bad)
    # Honest unicode (incl. ZWJ in a name) still passes.
    validate_state_path("caf\u00e9.json")
    validate_state_path("a\u200d.json")


def test_sanitize_reserved_space_stem_nfc_and_format_chars():
    from goldenswing.state_io import sanitize_name_component

    for raw in ("con .json", "CON .json", "nul .log"):
        out = sanitize_name_component(raw)
        assert out.split(".", 1)[0].rstrip(". ").upper() not in (
            "CON", "NUL")
    out = sanitize_name_component("", fallback="nul .log")
    assert out.split(".", 1)[0].rstrip(". ").upper() != "NUL"
    # NFC/NFD spellings of one name mint one component.
    assert sanitize_name_component("cafe\u0301") == \
        sanitize_name_component("caf\u00e9")
    assert "\u200e" not in sanitize_name_component("a\u200eb")


def test_loads_underflow_to_zero_is_corruption_not_zero():
    from goldenswing.state_io import loads_state_json

    for text in ('{"peak": 1e-999}', '{"peak": -1e-999}',
                 '{"peak": 0.' + "0" * 400 + "1}"):
        with pytest.raises(ValueError):
            loads_state_json(text)
    assert loads_state_json('{"peak": 1e-999}',
                            nonfinite_as_none=True) == {"peak": None}
    # Honest tiny/zero values still load.
    assert loads_state_json('{"peak": 0.0}') == {"peak": 0.0}
    assert loads_state_json('{"peak": 5e-324}')["peak"] > 0
    assert loads_state_json('{"peak": 1e-320}')["peak"] > 0


def test_loads_huge_int_and_long_float_token_refused():
    from goldenswing.state_io import loads_state_json

    with pytest.raises(ValueError):
        loads_state_json(f'{{"x": {2 ** 2000}}}')
    with pytest.raises(ValueError):
        loads_state_json('{"x": 1.' + "0" * 500 + "}")
    assert loads_state_json(f'{{"x": {2 ** 200}}}')["x"] == 2 ** 200


def test_loads_junk_type_bom_memoryview_and_size_bound(monkeypatch):
    import goldenswing.state_io as sio

    for junk in (None, 5, {"a": 1}, ["x"]):
        with pytest.raises(ValueError):
            sio.loads_state_json(junk)
    assert sio.loads_state_json(memoryview(b'{"a": 1}')) == {"a": 1}
    assert sio.loads_state_json("\ufeff{\"a\": 1}") == {"a": 1}
    monkeypatch.setattr(sio, "MAX_STATE_BYTES", 10)
    with pytest.raises(ValueError, match="oversized|too large"):
        sio.loads_state_json('{"a": 123456}')


def test_loads_surrogate_and_respelled_duplicate_keys_refused():
    from goldenswing.state_io import loads_state_json

    for text in (r'{"halted": true, "x": "\ud800"}',
                 r'{"halted": true, "halted": false}',
                 '{"caf\\u00e9": 1, "cafe\\u0301": 2}',
                 '{"halted": true, "halted\\u200b": false}'):
        with pytest.raises(ValueError):
            loads_state_json(text)
    assert loads_state_json('{"caf\\u00e9": 1}') == {"caf\u00e9": 1}


def test_read_state_bytes_max_bytes_capped(tmp_path):
    from goldenswing.state_io import MAX_STATE_BYTES, read_state_bytes

    path = tmp_path / "state.json"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        read_state_bytes(path, max_bytes=MAX_STATE_BYTES + 1)
    with pytest.raises(ValueError):
        read_state_bytes(path, max_bytes=10 ** 18)
    assert read_state_bytes(path, max_bytes=16) == b"{}"


def test_canonical_lock_key_trailing_dot_space_respellings():
    from goldenswing.state_io import canonical_lock_key

    base = canonical_lock_key("/tmp/a/state.json")
    assert canonical_lock_key("/tmp/a/state.json.") == base
    assert canonical_lock_key("/tmp/a/state.json ") == base
    assert canonical_lock_key("/tmp/a./state.json") == base
    with pytest.raises(OSError):
        canonical_lock_key(None)


def test_wire_keys_sanitize_collisions_refused_old_preserved(tmp_path):
    from goldenswing.state_io import atomic_write_json

    path = tmp_path / "state.json"
    path.write_text('{"old": 1}', encoding="utf-8")
    for obj in ({None: 1, "None": 2}, {True: 1, "True": 2},
                {Decimal(1): 1, "1": 2},
                {"caf\u00e9": 1, "cafe\u0301": 2},
                dict((("\ud800", 1), ("\ud801", 2))),  # noqa: C406
                {"halted\u200b": False},
                {"x": 2 ** 2000}):
        with pytest.raises(ValueError):
            atomic_write_json(path, obj)
        assert path.read_text(encoding="utf-8") == '{"old": 1}'
    atomic_write_json(path, {"halted": True, "peak": 100.0})
    assert json.loads(path.read_text(encoding="utf-8"))["halted"] is True


def test_atomic_and_append_writes_capped_at_reader_bound(
        tmp_path, monkeypatch):
    import goldenswing.state_io as sio

    path = tmp_path / "state.json"
    path.write_text('{"old": 1}', encoding="utf-8")
    monkeypatch.setattr(sio, "MAX_STATE_BYTES", 16)
    with pytest.raises((ValueError, OSError)):
        sio.atomic_write_text(path, "x" * 64)
    assert path.read_text(encoding="utf-8") == '{"old": 1}'
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"a": 1}\n', encoding="utf-8")
    with pytest.raises((ValueError, OSError)):
        sio.append_jsonl(journal, {"x": "y" * 64})
    assert journal.read_text(encoding="utf-8") == '{"a": 1}\n'


def test_append_hardlink_write_through_refused(tmp_path):
    from goldenswing.state_io import append_jsonl

    victim = tmp_path / "victim.jsonl"
    victim.write_text('{"victim": 1}\n', encoding="utf-8")
    journal = tmp_path / "journal.jsonl"
    os.link(victim, journal)
    with pytest.raises(OSError):
        append_jsonl(journal, {"a": 1})
    assert victim.read_text(encoding="utf-8") == '{"victim": 1}\n'


def test_risk_underflow_respelled_surrogate_never_clear_halt(tmp_path):
    from goldenswing.execution.risk import RiskGuards
    from goldenswing.state_io import atomic_write_json

    variants = (
        ('{"halted": true, "halt_causes": ["x"],'
         ' "peak_balance": 1e-999}'),
        '{"halted": true, "halted\\u200b": false}',
        r'{"halted": true, "note": "\ud800"}',
    )
    for i, text in enumerate(variants):
        path = tmp_path / f"risk{i}.json"
        path.write_text(text, encoding="utf-8")
        guards = RiskGuards(path)
        assert guards._state["halted"] is True
        assert guards.load_error
    # Honest latched state round-trips through the seam.
    path = tmp_path / "risk-honest.json"
    atomic_write_json(path, {"halted": True,
                             "halt_causes": ["consecutive_losses"],
                             "peak_balance": 100.0})
    guards = RiskGuards(path)
    assert guards._state["halted"] is True


# ------------------------------------------------------------- state_store

def test_state_store_existing_file_or_fifo_dir_refused(tmp_path):
    from goldenswing.execution.state_store import StateStore

    f = tmp_path / "store-file"
    f.write_text("x", encoding="utf-8")
    with pytest.raises((ValueError, OSError)):
        StateStore(f)
    fifo = tmp_path / "store-fifo"
    os.mkfifo(fifo)
    with pytest.raises((ValueError, OSError)):
        StateStore(fifo)


def test_state_store_swapped_symlink_dir_victim_intact(tmp_path):
    from goldenswing.execution.state_store import StateStore

    root = tmp_path / "store"
    store = StateStore(root)
    store.save_meta({"mine": 1})
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "meta.json").write_text('{"victim": 1}',
                                      encoding="utf-8")
    root.rename(tmp_path / "store-real")
    root.symlink_to(victim, target_is_directory=True)
    assert store.load_meta() == {}
    assert store.load_error
    with pytest.raises(OSError):
        store.save_meta({"evil": 1})
    assert (victim / "meta.json").read_text(
        encoding="utf-8") == '{"victim": 1}'


def test_playbook_lowercase_reserved_names_round_trip(tmp_path):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    for name in ("con", "nul", "com1", "lpt9", "aux"):
        store.save_playbook(name, {"name": name})
    for name in ("con", "nul", "com1", "lpt9", "aux"):
        assert store.load_playbook(name) == {"name": name}
    files = {p.name for p in
             (tmp_path / "store" / "playbooks").iterdir()}
    assert not files & {"con.json", "nul.json", "com1.json",
                        "lpt9.json", "aux.json"}


def test_load_playbook_ancestor_symlink_not_read_through(tmp_path):
    from goldenswing.execution.state_store import StateStore

    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "alpha.json").write_text('{"victim": 1}',
                                       encoding="utf-8")
    root = tmp_path / "store"
    root.mkdir()
    (root / "playbooks").symlink_to(victim, target_is_directory=True)
    store = StateStore(root)
    assert store.load_playbook("alpha") == {}
    assert store.load_error


def test_state_store_key_hardlink_refused(tmp_path):
    from goldenswing.execution.state_store import StateStore

    store = StateStore(tmp_path / "store")
    foreign = tmp_path / "foreign-key"
    foreign.write_bytes(b"K" * 32)
    os.link(foreign, tmp_path / "store.hmac-key")
    # A hardlinked key is attacker-known key material, exactly
    # like the planted symlink win5c refused.
    assert store._sign_key() is None
    assert store._sign_key(create=True) is None


def test_state_store_pickle_write_capped_old_preserved(
        tmp_path, monkeypatch):
    import pandas as pd

    import goldenswing.execution.state_store as ss

    store = ss.StateStore(tmp_path / "store")
    frame = pd.DataFrame({"close": [1.0, 2.0]})
    store.save_bars(frame)
    before = (tmp_path / "store" / "bars.pkl").read_bytes()
    monkeypatch.setattr(ss, "MAX_STATE_BYTES", 16, raising=False)
    with pytest.raises((ValueError, OSError)):
        store.save_bars(frame)
    assert (tmp_path / "store" / "bars.pkl").read_bytes() == before


def test_state_store_clear_empty_dir_known_file(tmp_path):
    from goldenswing.execution.state_store import StateStore

    root = tmp_path / "store"
    (root / "meta.json").mkdir(parents=True)
    (root / "paper.json").mkdir()
    (root / "paper.json" / "keep.txt").write_text(
        "keep", encoding="utf-8")
    StateStore(root).clear()
    assert not (root / "meta.json").exists()
    assert (root / "paper.json" / "keep.txt").read_text(
        encoding="utf-8") == "keep"


# ---------------------------------------------------------------- snapshot

def test_snapshot_swapped_symlink_dir_victim_intact(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    root = tmp_path / "snap"
    store = SnapshotStore(root)
    store.write_snapshot(1, b"\x01" * 32, [b"a" * 4096])
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "stale.tmp").write_text("victim", encoding="utf-8")
    (victim / "manifest.json").write_text(
        '{"snapshots": [], "cold_ranges": []}', encoding="utf-8")
    root.rename(tmp_path / "snap-real")
    root.symlink_to(victim, target_is_directory=True)
    with pytest.raises((ValueError, OSError)):
        store.cleanup_orphans()
    with pytest.raises((ValueError, OSError)):
        store.write_snapshot(2, b"\x02" * 32, [b"b" * 4096])
    assert (victim / "stale.tmp").read_text(
        encoding="utf-8") == "victim"


def test_snapshot_manifest_respelled_duplicates_and_junk_refused(
        tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    junk_manifests = (
        {"snapshots": [
            {"watermark": 1, "path": "snapshot-1.json"},
            {"watermark": 2, "path": "./snapshot-1.json"}],
         "cold_ranges": []},
        {"snapshots": [
            {"watermark": 1, "path": "caf\u00e9.json"},
            {"watermark": 2, "path": "cafe\u0301.json"}],
         "cold_ranges": []},
        {"snapshots": [], "cold_ranges": ["junk", 5]},
        {"snapshots": [
            {"watermark": 1, "path": "snapshot-1.json",
             "snapshot_root": "zz"}],
         "cold_ranges": []},
        {"snapshots": [
            {"watermark": i, "path": f"s{i}.json"}
            for i in range(10001)],
         "cold_ranges": []},
    )
    for junk in junk_manifests:
        with pytest.raises((TypeError, ValueError)):
            store.write_manifest(junk)
    assert not store.manifest_path.exists()


def test_snapshot_load_fifo_meta_is_value_error(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    store.write_snapshot(1, b"\x01" * 32, [b"a" * 4096])
    snap = tmp_path / "snap" / "snapshot-1.json"
    snap.unlink()
    os.mkfifo(snap)
    with pytest.raises(ValueError):
        store.load_snapshot(1)


def test_snapshot_cleanup_uppercase_orphan_suffix(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    keep = tmp_path / "snap" / "Keep.TMP"
    keep.write_text("referenced", encoding="utf-8")
    stale = tmp_path / "snap" / "stale.TMP"
    stale.write_text("orphan", encoding="utf-8")
    store.manifest_path.write_text(json.dumps({"snapshots": [
        {"watermark": 1,
         "path": str(tmp_path / "snap" / "keep.tmp")}],
        "cold_ranges": []}), encoding="utf-8")
    removed = store.cleanup_orphans()
    assert keep.exists()
    assert not stale.exists()
    assert "stale.TMP" in removed


def test_snapshot_atomic_write_type_and_cap_preserve_old(
        tmp_path, monkeypatch):
    import goldenswing.engine.snapshot as snap_mod

    path = tmp_path / "snap" / "snapshot-1.json"
    path.parent.mkdir(parents=True)
    path.write_text("old", encoding="utf-8")
    with pytest.raises(TypeError):
        snap_mod.atomic_write(path, "text-not-bytes")
    assert path.read_text(encoding="utf-8") == "old"
    monkeypatch.setattr(snap_mod, "MAX_STATE_BYTES", 4,
                        raising=False)
    with pytest.raises((ValueError, OSError)):
        snap_mod.atomic_write(path, b"x" * 64)
    assert path.read_text(encoding="utf-8") == "old"


def test_snapshot_page_size_and_hash_helper_junk():
    from goldenswing.engine.snapshot import (
        build_snapshot,
        merkle_root,
        page_hash,
        snapshot_root,
        verify_snapshot,
    )

    with pytest.raises((TypeError, ValueError)):
        build_snapshot([b"short"], 1, b"\x01" * 32)
    with pytest.raises((TypeError, ValueError)):
        build_snapshot([b"x" * 8192], 1, b"\x01" * 32)
    meta = build_snapshot([b"a" * 4096], 1, b"\x01" * 32)
    assert verify_snapshot(meta, [b"a" * 4096]) is True
    assert verify_snapshot(meta, [b"a" * 100]) is False
    with pytest.raises((TypeError, ValueError)):
        page_hash(-1, b"x")
    with pytest.raises((TypeError, ValueError)):
        merkle_root([b"short"])
    with pytest.raises((TypeError, ValueError)):
        snapshot_root(b"short", 1, b"\x01" * 32)


def test_snapshot_manifest_flip_failure_restores_retained(
        tmp_path, monkeypatch):
    from goldenswing.engine.snapshot import SnapshotStore

    store = SnapshotStore(tmp_path / "snap")
    store.write_snapshot(1, b"\x01" * 32, [b"a" * 4096])
    original = store.load_snapshot(1)

    def failing_flip(manifest):
        raise OSError("flip failed")

    monkeypatch.setattr(store, "write_manifest", failing_flip)
    with pytest.raises(OSError):
        store.write_snapshot(1, b"\x02" * 32, [b"b" * 4096])
    monkeypatch.undo()
    assert store.load_snapshot(1) == original
