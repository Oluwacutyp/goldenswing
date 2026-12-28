"""Witness9: external append-only witness log.

Configured log refuses coordinated state+anchor
snapshot restore / token replay (allow_rollback does
not override), migration/unconfigured-after-seen/
unauthenticated named never dressed, require-append
gate consumed in seq check, schema state/10+anchor/8.
"""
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
APPEND_ENV = "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH"
REQUIRE_ENV = "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS"


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())


def _setup(tmp_path, monkeypatch):
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    log = tmp_path / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log))
    return d, log


def _snapshot(d):
    return {n: (d / n).read_bytes()
            for n in os.listdir(d)
            if n.startswith(".publish")}


def test_append_current_and_snapshot_restore_refuses(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    snap = _snapshot(d)
    journal.publish_files(d, [("a.json", b"v2")])
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_current_keyed"
    assert st["coordinated_snapshot_replay"] == (
        "append_witness_configured_current_keyed_"
        "snapshot_replay_refused")
    assert not st["blocked"]
    # Coordinated restore of state+anchors: log tail
    # ahead refuses status/publish/reader guard, and
    # allow_rollback does not override.
    for name, raw in snap.items():
        (d / name).write_bytes(raw)
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_blocked"
    assert st["blocked"]
    assert journal.journal_blocks(d)
    with pytest.raises(journal.PublishRefused,
                       match="append witness"):
        journal.publish_files(
            d, [("a.json", b"v3")],
            allow_rollback=True)


def test_append_migration_stamp_and_unconfigured(
        tmp_path, monkeypatch):
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "unconfigured_named_owed"
    assert st["coordinated_snapshot_replay"] == (
        "named_not_closed_external_"
        "append_only_witness_owed")
    # First wiring after completions: migration
    # stamp at current seq, never retroactive.
    log = tmp_path / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log))
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_migration_unverified"
    assert "append_witness_migration_unverified" \
        in st["alarms"]
    journal.publish_files(d, [("a.json", b"v2")])
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_current_keyed"
    assert st[
        "append_witness_migration_at_seq"] == 1
    # Unconfiguring after seen is named, not silent.
    monkeypatch.delenv(APPEND_ENV)
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "unconfigured_after_seen_named"
    assert "append_witness_unconfigured_after_seen" \
        in st["alarms"]


def test_append_junk_inside_parent_and_tamper(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    monkeypatch.setenv(APPEND_ENV, "relative.log")
    with pytest.raises(journal.PublishRefused,
                       match="append witness|APPEND"):
        journal.publish_files(d, [("a.json", b"v1")])
    monkeypatch.setenv(
        APPEND_ENV, str(d.parent / "inside.log"))
    with pytest.raises(journal.PublishRefused,
                       match="inside publish parent"):
        journal.publish_files(d, [("a.json", b"v1")])
    monkeypatch.setenv(APPEND_ENV, str(log))
    journal.publish_files(d, [("a.json", b"v1")])
    # Tamper a log line: chain/MAC refuses.
    lines = log.read_bytes().split(b"\n")
    doc = json.loads(lines[-2])
    doc["seq"] = 99
    lines[-2] = json.dumps(
        doc, sort_keys=True).encode()
    log.write_bytes(b"\n".join(lines))
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_blocked" and st["blocked"]
    with pytest.raises(journal.PublishRefused,
                       match="append witness"):
        journal.publish_files(d, [("a.json", b"v2")])


def test_append_unauthenticated_named_not_proof(
        tmp_path, monkeypatch):
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    d, _log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["append_witness"] == (
        "configured_current_"
        "unauthenticated_named")
    assert st["coordinated_snapshot_replay"] == (
        "append_witness_configured_"
        "unauthenticated_named_not_proof")
    # Key appearing later: unauthenticated log is a
    # downgrade, refused not dressed.
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_blocked"


def test_require_append_gate_seq_check(
        tmp_path, monkeypatch):
    d, _log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1,
           "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    monkeypatch.setenv(REQUIRE_ENV, "junk")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True, authenticated=True)
    assert refusal and "REQUIRE_APPEND" in refusal
    monkeypatch.setenv(REQUIRE_ENV, "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None, refusal
    assert info["append_witness"] == \
        "configured_current_keyed"
    # Missing/behind status never earns.
    st2 = dict(st, append_witness=
               "configured_behind_heal_owed")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st2, keyed=True,
        authenticated=True)
    assert refusal and "append witness" in refusal
    st3 = dict(st)
    del st3["append_witness"]
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st3, keyed=True,
        authenticated=True)
    assert refusal and "append witness" in refusal
    # Migration stamp: record at stamp refuses.
    st4 = dict(st, append_witness_migration_at_seq=
               tx2.seq)
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st4, keyed=True,
        authenticated=True)
    assert refusal and "migration stamp" in refusal


def test_append_rotation_epoch_entry(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    st = json.loads(
        (d / journal.STATE_NAME).read_text())
    assert st["schema"] == "publish-journal-state/10"
    assert st["append_witness_seen"] is True
    anch = json.loads(
        (d / journal.ANCHOR_NAME).read_text())
    assert anch["schema"] == \
        "publish-journal-anchor/8"
    assert anch["append_witness_seen"] is True
    derived, _ = journal._journal_key(KEY)
    token = journal.repair_epoch_rotate_token(
        derived, st["dir_id"],
        int(st.get("repair_epoch") or 0),
        st["repair_head"], st["repair_count"],
        journal._repair_keys_hash(st),
        st["seq"], st["head"],
        st["repair_epoch_anchor"])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE", token)
    out = journal.rotate_repair_epoch(d)
    assert out["repair_epoch"] == 1
    entries = journal._parse_append_entries(
        log.read_bytes(), derived)
    assert entries[-1]["repair_epoch"] == 1
    st2 = journal.anchor_status(d)
    assert st2["append_witness"] == \
        "configured_current_keyed"


def test_append_behind_heals_on_publish(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    # Truncate to a valid prefix: behind, named;
    # next publish heals by appending current.
    lines = log.read_bytes().split(b"\n")
    log.write_bytes(b"\n".join(lines[:1]) + b"\n")
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_behind_heal_owed"
    journal.publish_files(d, [("a.json", b"v2")])
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_current_keyed"


def test_append_shared_log_two_dirs(
        tmp_path, monkeypatch):
    log = tmp_path / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log))
    dirs = []
    for name in ("one", "two"):
        d = tmp_path / name / "pub"
        d.mkdir(parents=True)
        journal.publish_files(d, [("a.json", b"v1")])
        dirs.append(d)
    for d in dirs:
        st = journal.anchor_status(d)
        assert st["append_witness"] == \
            "configured_current_keyed"
        assert not st["blocked"]


def test_breaker_migration_behind_tail_stamps(
        tmp_path, monkeypatch):
    # Clone wires log at seq1 fork; main (seq3,
    # unseen) wires same log: behind tail is
    # migration + stamp, pre-wiring record refuses.
    main = tmp_path / "main" / "pub"
    main.mkdir(parents=True)
    journal.publish_files(main, [("a.json", b"v1")])
    snap = _snapshot(main)
    tx2 = journal.publish_files(main, [("a.json", b"v2")])
    journal.publish_files(main, [("a.json", b"v3")])
    clone = tmp_path / "clone" / "pub"
    clone.mkdir(parents=True)
    for name, raw in snap.items():
        (clone / name).write_bytes(raw)
    (clone / "a.json").write_bytes(b"v1")
    log = tmp_path / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log))
    journal.publish_files(
        clone, [("a.json", b"fork")],
        allow_rollback=True, allow_unbound=True)
    st = journal.anchor_status(main)
    assert st["append_witness"] == \
        "configured_migration_unverified", st
    journal.publish_files(main, [("a.json", b"v4")])
    st = journal.anchor_status(main)
    assert st["append_witness"] == \
        "configured_current_keyed"
    assert st[
        "append_witness_migration_at_seq"] == 3
    monkeypatch.setenv(REQUIRE_ENV, "1")
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    assert refusal and "migration stamp" in refusal


def test_breaker_nonascii_mac_and_recover(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    snap = _snapshot(d)
    journal.publish_files(d, [("a.json", b"v2")])
    # No-journal coordinated restore: recover refuses
    # naming append, not clean none.
    for name, raw in snap.items():
        (d / name).write_bytes(raw)
    with pytest.raises(journal.PublishRefused,
                       match="append witness|rollback"):
        journal.recover_publish(d)
    # Non-ASCII mac: blocked/refusal, never TypeError.
    lines = log.read_bytes().split(b"\n")
    doc = json.loads(lines[-2])
    doc["mac"] = "é" * 64
    lines[-2] = json.dumps(
        doc, sort_keys=True).encode()
    log.write_bytes(b"\n".join(lines))
    st = journal.anchor_status(d)
    assert st["blocked"]
    assert journal.journal_blocks(d)
    assert journal.journal_blocks(
        d, names=["other.json"])


def test_breaker_preflight_and_mode_tokens(
        tmp_path, monkeypatch):
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    # Missing log parent under writable ancestor:
    # allowed (append mkdirs), migration token in mode.
    log = tmp_path / "new" / "deep" / "append.log"
    monkeypatch.setenv(APPEND_ENV, str(log))
    tx = journal.publish_files(d, [("a.json", b"v2")])
    assert "append_witness_migration_unverified" \
        in tx.anchor_mode
    assert "append_witness_migration_unverified" \
        in journal.anchor_alarms(tx.anchor_mode)
    # Parent-is-a-file: preflight refuses pre-swap.
    blocker = tmp_path / "blocker"
    blocker.write_bytes(b"x")
    monkeypatch.setenv(
        APPEND_ENV, str(blocker / "append.log"))
    with pytest.raises(journal.PublishRefused,
                       match="preflight|append"):
        journal.publish_files(d, [("a.json", b"v3")])
    assert (d / "a.json").read_bytes() == b"v2"
    # Unconfigure after seen: token in publish mode.
    monkeypatch.delenv(APPEND_ENV)
    tx = journal.publish_files(d, [("a.json", b"v3")])
    assert "append_witness_unconfigured_after_seen" \
        in tx.anchor_mode


def test_breaker_loc_switch_and_shared_writable(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    # Prefix copy at a new path: loc switch is
    # migration, not silent current.
    log2 = tmp_path / "c" / "append.log"
    log2.parent.mkdir(parents=True)
    os.chmod(log2.parent, 0o700)
    lines = log.read_bytes().split(b"\n")
    log2.write_bytes(b"\n".join(lines[:2]) + b"\n")
    monkeypatch.setenv(APPEND_ENV, str(log2))
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_migration_unverified", st
    # Shared-writable log parent: named, never plain
    # current_keyed.
    monkeypatch.setenv(APPEND_ENV, str(log))
    os.chmod(log.parent, 0o770)
    st = journal.anchor_status(d)
    assert st["append_witness"] == (
        "configured_current_keyed_"
        "shared_writable_named")
    monkeypatch.setenv(REQUIRE_ENV, "1")
    pre = {"anchor_seq": 0, "anchor_head": None}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    assert refusal and "append witness" in refusal
    # Blocked fabricated status refuses seq check.
    st2 = dict(st, blocked="tampered",
               append_witness=
               "configured_current_keyed")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st2, keyed=True,
        authenticated=True)
    assert refusal and "blocked" in refusal
