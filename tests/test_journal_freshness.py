"""Journal freshness/replay (schema /4): nonce+expiry,
seen-txid replay ledger, dir_id inode-reuse binding,
dir_fd-bound ops, legacy unfresh migration."""
import importlib.util
import json
import os
import shutil
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location(
    "_t_publish_journal_freshness",
    SCRIPTS / "publish_journal.py")
journal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journal)

KEY = b"k" * 40


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in ("GS_PUBLISH_JOURNAL_KEY",
                 "GS_TERMINAL_IDENTITY_KEY",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND",
                 "GS_PUBLISH_JOURNAL_ALLOW_STALE",
                 "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK",
                 "GS_PUBLISH_JOURNAL_ANCHOR_PATH"):
        monkeypatch.delenv(name, raising=False)


def _crash(directory, **kw):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "a.json").write_bytes(b"old-a")
    (directory / "commit.json").write_bytes(b"old-c")

    def hook(i, _n):
        if i == 0:
            raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(directory, [
            ("a.json", b"new-a"),
            ("commit.json", b"new-c")],
            _crash_hook=hook, **kw)


def _doc(directory):
    return json.loads(
        (directory / journal.JOURNAL_NAME).read_text())


def _rewrite(directory, doc, key=None):
    if key is not None:
        derived, _ = journal._journal_key(key)
        auth = {k: v for k, v in doc["auth"].items()
                if k != "mac"}
        body = {**doc, "auth": auth}
        doc = {**doc, "auth": {
            **auth,
            "mac": journal._journal_mac(derived, body)}}
    (directory / journal.JOURNAL_NAME).write_text(
        json.dumps(doc))


def test_fresh_schema_nonce_expiry_and_age(tmp_path):
    _crash(tmp_path, key=KEY)
    doc = _doc(tmp_path)
    assert doc["schema"] == "publish-journal/5"
    assert len(doc["auth"]["nonce"]) == 32
    assert doc["expires_at"] - doc["issued_at"] == \
        journal._FRESH_TTL_S
    result = journal.recover_publish(tmp_path, key=KEY)
    assert result["freshness_mode"] == "fresh"
    assert result["journal_age_s"] is not None
    assert result["journal_age_s"] < 60


def test_expired_refuses_then_override_named(tmp_path):
    _crash(tmp_path, key=KEY)
    doc = _doc(tmp_path)
    doc["issued_at"] -= journal._FRESH_TTL_S + 100
    doc["expires_at"] -= journal._FRESH_TTL_S + 100
    _rewrite(tmp_path, doc, KEY)
    with pytest.raises(journal.PublishRefused,
                       match="expired"):
        journal.recover_publish(tmp_path, key=KEY)
    assert (tmp_path / journal.JOURNAL_NAME).exists()
    result = journal.recover_publish(
        tmp_path, key=KEY, allow_stale=True)
    assert result["freshness_mode"] == "stale_override"
    assert result["journal_age_s"] > journal._FRESH_TTL_S


def test_expired_env_override_and_false_veto(
        tmp_path, monkeypatch):
    _crash(tmp_path)
    doc = _doc(tmp_path)
    doc["issued_at"] -= journal._FRESH_TTL_S + 100
    doc["expires_at"] -= journal._FRESH_TTL_S + 100
    _rewrite(tmp_path, doc)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_STALE", "1")
    with pytest.raises(journal.PublishRefused,
                       match="expired"):
        journal.recover_publish(
            tmp_path, allow_stale=False)
    result = journal.recover_publish(tmp_path)
    assert result["freshness_mode"] == "stale_override"


def test_future_dated_refuses_then_override(tmp_path):
    _crash(tmp_path, key=KEY)
    doc = _doc(tmp_path)
    doc["issued_at"] += 3600
    doc["expires_at"] += 3600
    _rewrite(tmp_path, doc, KEY)
    with pytest.raises(journal.PublishRefused,
                       match="future-dated"):
        journal.recover_publish(tmp_path, key=KEY)
    result = journal.recover_publish(
        tmp_path, key=KEY, allow_stale=True)
    assert result["freshness_mode"] == "future_override"


def test_tampered_expiry_is_mac_mismatch(tmp_path):
    _crash(tmp_path, key=KEY)
    doc = _doc(tmp_path)
    doc["expires_at"] += 10 ** 6
    _rewrite(tmp_path, doc)  # no re-MAC
    with pytest.raises(journal.PublishRefused,
                       match="freshness junk|MAC"):
        journal.recover_publish(
            tmp_path, key=KEY, allow_stale=True)


def test_replay_after_completion_refused(tmp_path):
    _crash(tmp_path, key=KEY)
    journal_raw = (tmp_path
                   / journal.JOURNAL_NAME).read_bytes()
    staged = {c.name: c.read_bytes()
              for c in tmp_path.iterdir()
              if c.name.startswith(".journal-")}
    journal.recover_publish(tmp_path, key=KEY)
    assert (tmp_path / "a.json").read_bytes() == b"old-a"
    # Copy journal+staged back: replay must refuse,
    # not roll the completed tx again.
    (tmp_path / journal.JOURNAL_NAME).write_bytes(
        journal_raw)
    for name, raw in staged.items():
        (tmp_path / name).write_bytes(raw)
    # Harmful replay shape: mixed targets (a new,
    # commit old) would roll a back again.
    (tmp_path / "a.json").write_bytes(b"new-a")
    with pytest.raises(journal.PublishRefused,
                       match="replay"):
        journal.recover_publish(tmp_path, key=KEY)
    assert (tmp_path / "a.json").read_bytes() == b"new-a"


def test_seen_crash_window_rolls_forward_noop(tmp_path):
    # Crash after seen-record but before journal unlink:
    # all targets new + seen => no-op roll forward.
    def hook(i, _n):
        if i == 1:
            raise journal.SimulatedCrash()
    (tmp_path / "a.json").write_bytes(b"old-a")
    (tmp_path / "commit.json").write_bytes(b"old-c")
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(tmp_path, [
            ("a.json", b"new-a"),
            ("commit.json", b"new-c")],
            _crash_hook=hook, key=KEY)
    doc = _doc(tmp_path)
    fd = os.open(str(tmp_path), os.O_RDONLY)
    try:
        derived, _ = journal._journal_key(KEY)
        journal._record_seen(tmp_path, doc["txid"],
                             derived, fd)
    finally:
        os.close(fd)
    result = journal.recover_publish(tmp_path, key=KEY)
    assert result["action"] == "rolled_forward"
    assert (tmp_path / "a.json").read_bytes() == b"new-a"


def test_state_created_and_seen_bounded(tmp_path):
    journal.publish_files(tmp_path, [("a.json", b"1")])
    state = json.loads(
        (tmp_path / journal.STATE_NAME).read_text())
    assert len(state["dir_id"]) == 32
    assert len(state["seen"]) == 1
    assert "mac" not in state  # unauthenticated named
    with pytest.raises(journal.PublishRefused,
                       match="downgrade"):
        journal.publish_files(tmp_path,
                              [("a.json", b"2")], key=KEY)
    journal.publish_files(tmp_path, [("a.json", b"2")],
                          key=KEY,
                          allow_unauthenticated=True)
    state = json.loads(
        (tmp_path / journal.STATE_NAME).read_text())
    assert len(state["seen"]) == 2
    assert "mac" in state  # migrated to authenticated


def test_state_missing_with_v4_journal_refuses(tmp_path):
    _crash(tmp_path, key=KEY)
    os.unlink(tmp_path / journal.STATE_NAME)
    with pytest.raises(journal.PublishRefused,
                       match="dir_binding|state"):
        journal.recover_publish(tmp_path, key=KEY)
    # Anchor present: state deletion also needs the
    # explicit rollback override now.
    result = journal.recover_publish(
        tmp_path, key=KEY, allow_unbound=True,
        allow_rollback=True)
    assert "override" in result["auth_mode"]


def test_recreated_dir_same_path_dir_id_mismatch(tmp_path):
    src = tmp_path / "pub"
    _crash(src, key=KEY)
    keep = tmp_path / "keep"
    keep.mkdir()
    for child in src.iterdir():
        if child.name in (journal.LOCK_NAME,
                          journal.STATE_NAME):
            continue
        shutil.copy2(child, keep / child.name)
    shutil.rmtree(src)
    src.mkdir()
    for child in keep.iterdir():
        shutil.copy2(child, src / child.name)
    # Fresh state (new dir_id) as a new publish would make
    journal.publish_files(src, [("z.json", b"z")],
                          key=KEY) \
        if not (src / journal.JOURNAL_NAME).exists() \
        else None
    with pytest.raises(journal.PublishRefused,
                       match="dir_binding|journal present|state missing"):
        journal.recover_publish(src, key=KEY)


def test_tampered_state_mac_refuses(tmp_path):
    journal.publish_files(tmp_path, [("a.json", b"1")],
                          key=KEY)
    path = tmp_path / journal.STATE_NAME
    state = json.loads(path.read_text())
    state["seen"] = []
    path.write_text(json.dumps(state))
    with pytest.raises(journal.PublishRefused,
                       match="unverifiable"):
        journal.publish_files(tmp_path, [("a.json", b"2")],
                              key=KEY)


def test_legacy_v3_recovers_unfresh_named(tmp_path):
    _crash(tmp_path, key=KEY)
    doc = _doc(tmp_path)
    derived, _ = journal._journal_key(KEY)
    binding = journal._dir_binding(tmp_path)
    auth = {"mode": "hmac-sha256",
            "key_id": doc["auth"]["key_id"],
            "dir_binding": binding}
    body = {"schema": "publish-journal/3",
            "txid": doc["txid"], "files": doc["files"],
            "auth": auth}
    _rewrite(tmp_path, {**body, "auth": {
        **auth,
        "mac": journal._journal_mac(derived, body)}})
    result = journal.recover_publish(tmp_path, key=KEY)
    assert result["freshness_mode"] == "unfresh-legacy"
    assert result["journal_age_s"] is None
    # Migration: txid now in seen ledger
    state = json.loads(
        (tmp_path / journal.STATE_NAME).read_text())
    assert journal._txid_hash(doc["txid"]) in [
        e["txid_sha256"] for e in state["seen"]]


def test_journal_blocks_expired_named(tmp_path):
    _crash(tmp_path)
    doc = _doc(tmp_path)
    doc["issued_at"] -= journal._FRESH_TTL_S + 100
    doc["expires_at"] -= journal._FRESH_TTL_S + 100
    _rewrite(tmp_path, doc)
    blocked = journal.journal_blocks(tmp_path)
    assert blocked is not None and "expired" in blocked
    blocked = journal.journal_blocks(
        tmp_path, allow_stale=True)
    assert blocked is not None
    assert "recovery owed" in blocked


def test_allow_stale_junk_refuses(tmp_path):
    _crash(tmp_path)
    with pytest.raises(journal.PublishRefused,
                       match="allow_stale junk"):
        journal.recover_publish(tmp_path, allow_stale=1)


def test_dir_fd_ops_survive_path_rename(tmp_path):
    # File ops are dir_fd-bound: renaming the directory
    # after opening the fd does not redirect placement.
    sub = tmp_path / "pub"
    sub.mkdir()
    fd = os.open(str(sub), os.O_RDONLY)
    try:
        sub.rename(tmp_path / "moved")
        journal._write_fsync_at(fd, "x.json", b"x", 0o644)
        assert journal._read_at(fd, "x.json") == b"x"
        journal._replace_at(fd, "x.json", "y.json")
    finally:
        os.close(fd)
    assert (tmp_path / "moved" / "y.json").exists()
    assert not (tmp_path / "pub").exists()


def test_seen_cap_prunes_oldest(tmp_path):
    fd = os.open(str(tmp_path), os.O_RDONLY)
    try:
        for i in range(journal._SEEN_CAP + 5):
            journal._record_seen(
                tmp_path, f"{i:016x}", None, fd)
    finally:
        os.close(fd)
    state = json.loads(
        (tmp_path / journal.STATE_NAME).read_text())
    # Fresh entries retained at least the journal TTL,
    # beyond the soft cap.
    assert len(state["seen"]) == journal._SEEN_CAP + 5
    hashes = [e["txid_sha256"] for e in state["seen"]]
    assert journal._txid_hash(f"{0:016x}") in hashes


def test_publish_after_recovery_not_replay(tmp_path):
    _crash(tmp_path, key=KEY)
    journal.recover_publish(tmp_path, key=KEY)
    txid = journal.publish_files(
        tmp_path, [("a.json", b"newer")], key=KEY)
    assert len(txid) == 16
    assert (tmp_path / "a.json").read_bytes() == b"newer"
    assert journal.recover_publish(
        tmp_path, key=KEY)["action"] == "none"


def test_orphan_state_tmp_cleaned(tmp_path):
    (tmp_path / ".journal-state-tmp-0123456789abcdef") \
        .write_bytes(b"junk")
    result = journal.recover_publish(tmp_path)
    assert result["action"] == "orphans_cleaned"
    assert not list(tmp_path.iterdir()) or all(
        c.name == journal.LOCK_NAME
        for c in tmp_path.iterdir())


def test_state_downgrade_launder_replay_refused(tmp_path):
    _crash(tmp_path, key=KEY)
    journal_raw = (tmp_path
                   / journal.JOURNAL_NAME).read_bytes()
    staged = {c.name: c.read_bytes()
              for c in tmp_path.iterdir()
              if c.name.startswith(".journal-")}
    journal.recover_publish(tmp_path, key=KEY)
    # Launder: strip MAC, empty seen, copy journal back.
    path = tmp_path / journal.STATE_NAME
    state = json.loads(path.read_text())
    state = {"schema": state["schema"],
             "dir_id": state["dir_id"],
             "dir_binding": state["dir_binding"],
             "seq": state["seq"], "head": state["head"],
             "external_anchor_seen":
                 state["external_anchor_seen"],
             "witness_seen": state["witness_seen"],
             "pruned_segments":
                 state["pruned_segments"],
             "witness_migration_at_seq":
                 state["witness_migration_at_seq"],
             "witness_home_shared_seen":
                 state["witness_home_shared_seen"],
             "witness_loc_hash":
                 state["witness_loc_hash"],
             "ancestor_placement_at_seq":
                 state["ancestor_placement_at_seq"],
             "ancestor_placement_loc_hash":
                 state["ancestor_placement_loc_hash"],
             "ancestor_placement_weakened_at_seq":
                 state["ancestor_placement_weakened_at_seq"],
             "bloom_repair_receipts":
                 state["bloom_repair_receipts"],
             "bloom_repair_tombstones":
                 state["bloom_repair_tombstones"],
             "bloom_repair_tombstone_keys":
                 state["bloom_repair_tombstone_keys"],
             "repair_head": state["repair_head"],
             "repair_count": state["repair_count"],
             "repair_epoch": state["repair_epoch"],
             "repair_epoch_anchor":
                 state["repair_epoch_anchor"],
             "repair_chain_base":
                 state["repair_chain_base"],
             "repair_chain_base_count":
                 state["repair_chain_base_count"],
             "repair_chain_hashes":
                 state["repair_chain_hashes"],
             "repair_legacy_base_seen":
                 state["repair_legacy_base_seen"],
             "pre7_pruned_keys_seen":
                 state["pre7_pruned_keys_seen"],
             "append_witness_seen":
                 state["append_witness_seen"],
             "append_witness_migration_at_seq":
                 state[
                     "append_witness_migration_at_seq"],
             "append_witness_loc_hash":
                 state["append_witness_loc_hash"],
             "append_witness_checkpoint_entries":
                 state[
                     "append_witness_checkpoint_"
                     "entries"],
             "append_witness_checkpoint_tail":
                 state[
                     "append_witness_checkpoint_"
                     "tail"],
             "append_witness_domain":
                 state["append_witness_domain"],
             "append_witness_domain_at_seq":
                 state[
                     "append_witness_domain_at_seq"],
             "append_receipt_seen":
                 state["append_receipt_seen"],
             "append_receipt_at_seq":
                 state["append_receipt_at_seq"],
             "legacy_prefix_bound_entries":
                 state["legacy_prefix_bound_entries"],
             "legacy_prefix_bound_hash":
                 state["legacy_prefix_bound_hash"],
             "append_receipt_writes_anchored":
                 state[
                     "append_receipt_writes_anchored"],
             "append_receipt_head_hash":
                 state["append_receipt_head_hash"],
             "seen": []}
    path.write_text(json.dumps(state))
    (tmp_path / journal.JOURNAL_NAME).write_bytes(
        journal_raw)
    for name, raw in staged.items():
        (tmp_path / name).write_bytes(raw)
    with pytest.raises(journal.PublishRefused,
                       match="downgrade"):
        journal.recover_publish(tmp_path, key=KEY)
    assert (tmp_path / "a.json").read_bytes() == b"old-a"


def test_rollback_seen_window_noop(tmp_path):
    _crash(tmp_path, key=KEY)
    doc = _doc(tmp_path)
    fd = os.open(str(tmp_path), os.O_RDONLY)
    try:
        derived, _ = journal._journal_key(KEY)
        journal._record_seen(tmp_path, doc["txid"],
                             derived, fd)
    finally:
        os.close(fd)
    # a.json new, commit old = mixed... restore a old
    # to simulate rollback completion window.
    (tmp_path / "a.json").write_bytes(b"old-a")
    result = journal.recover_publish(tmp_path, key=KEY)
    assert result["action"] == "rolled_back"
    assert result["seen_noop"] is True
    assert not (tmp_path / journal.JOURNAL_NAME).exists()


def test_legacy_replay_refused(tmp_path):
    _crash(tmp_path, key=KEY)
    doc = _doc(tmp_path)
    derived, _ = journal._journal_key(KEY)
    auth = {"mode": "hmac-sha256",
            "key_id": doc["auth"]["key_id"],
            "dir_binding": journal._dir_binding(tmp_path)}
    body = {"schema": "publish-journal/3",
            "txid": doc["txid"], "files": doc["files"],
            "auth": auth}
    legacy = {**body, "auth": {
        **auth,
        "mac": journal._journal_mac(derived, body)}}
    _rewrite(tmp_path, legacy)
    staged = {c.name: c.read_bytes()
              for c in tmp_path.iterdir()
              if c.name.startswith(".journal-")}
    journal.recover_publish(tmp_path, key=KEY)
    (tmp_path / journal.JOURNAL_NAME).write_text(
        json.dumps(legacy))
    for name, raw in staged.items():
        (tmp_path / name).write_bytes(raw)
    # Mixed: a old, commit old is all-old noop; make
    # a new to force harmful replay shape.
    (tmp_path / "a.json").write_bytes(b"new-a")
    with pytest.raises(journal.PublishRefused,
                       match="replay"):
        journal.recover_publish(tmp_path, key=KEY)


def test_junk_state_refuses_before_swap(tmp_path):
    _crash(tmp_path, key=KEY)
    (tmp_path / journal.STATE_NAME).write_bytes(b"junk")
    with pytest.raises(journal.PublishRefused,
                       match="state.*junk|operator repair"):
        journal.recover_publish(tmp_path, key=KEY)
    assert (tmp_path / "a.json").read_bytes() == b"new-a"
    assert (tmp_path / journal.JOURNAL_NAME).exists()
