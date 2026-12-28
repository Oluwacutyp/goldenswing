"""External anchor default wiring + genesis honesty:
default sibling anchor catches state+anchor deletion
and whole-directory recreation, opt-out/unavailable
named in_dir_only, genesis unverified, persistent
rollback env armed/vetoed naming, heal ancestry."""
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location(
    "_t_publish_journal_external",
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


def _pub(d, val=b"v1", **kw):
    d.mkdir(parents=True, exist_ok=True)
    return journal.publish_files(
        d, [("a.json", val), ("commit.json", val)], **kw)


def _restore_in_place(snap, d):
    for child in d.iterdir():
        child.unlink()
    for child in snap.iterdir():
        shutil.copy2(child, d / child.name)


def test_default_sibling_created_and_named(tmp_path):
    d = tmp_path / "pub"
    tx = _pub(d, key=KEY)
    ext = journal.default_external_anchor_path(d)
    assert ext.parent == tmp_path
    assert ext.exists()
    assert json.loads(ext.read_text())["seq"] == 1
    assert "external_default_sibling" in tx.anchor_mode
    assert "in_dir_only" not in tx.anchor_mode
    res = journal.recover_publish(d, key=KEY)
    assert "external_anchored" in res["anchor_mode"]
    assert "external_default_sibling" in \
        res["anchor_mode"]


def test_state_and_anchor_deleted_caught(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    os.unlink(d / journal.STATE_NAME)
    os.unlink(d / journal.ANCHOR_NAME)
    with pytest.raises(journal.PublishRefused,
                       match="state missing"):
        journal.recover_publish(d, key=KEY)
    blocked = journal.journal_blocks(d, key=KEY)
    assert blocked and "state missing" in blocked
    with pytest.raises(journal.PublishRefused,
                       match="state missing"):
        _pub(d, b"v2", key=KEY)


def test_whole_dir_recreated_caught(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    _pub(d, b"v2", key=KEY)
    shutil.rmtree(d)
    d.mkdir()
    with pytest.raises(journal.PublishRefused,
                       match="state missing"):
        journal.recover_publish(d, key=KEY)
    res = journal.recover_publish(
        d, key=KEY, allow_rollback=True)
    assert "override_explicit" in res["anchor_mode"]


def test_genesis_unverified_named(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    res = journal.recover_publish(d, key=KEY)
    assert "anchor_genesis_unverified" in \
        res["anchor_mode"]
    tx = _pub(d, key=KEY)
    assert "genesis_unverified" in tx.anchor_mode


def test_optout_named_in_dir_only(tmp_path, monkeypatch):
    d = tmp_path / "pub"
    tx = _pub(d, key=KEY, anchor_path=False)
    assert "external_optout_in_dir_only" in \
        tx.anchor_mode
    assert not journal.default_external_anchor_path(
        d).exists()
    d2 = tmp_path / "pub2"
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ANCHOR_PATH", "none")
    tx = _pub(d2, key=KEY)
    assert "external_optout_in_dir_only" in \
        tx.anchor_mode
    # Opt-out genesis after deletion is unverified,
    # never dressed as proven first use.
    os.unlink(d2 / journal.STATE_NAME)
    os.unlink(d2 / journal.ANCHOR_NAME)
    res = journal.recover_publish(d2, key=KEY)
    assert "genesis_unverified" in res["anchor_mode"]
    assert "external_optout_in_dir_only" in \
        res["anchor_mode"]


def test_configured_env_beats_default(tmp_path,
                                      monkeypatch):
    d = tmp_path / "pub"
    ext = tmp_path / "configured.json"
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ANCHOR_PATH", str(ext))
    tx = _pub(d, key=KEY)
    assert ext.exists()
    assert not journal.default_external_anchor_path(
        d).exists()
    assert "external_configured" in tx.anchor_mode


def test_shared_parent_default_unavailable(tmp_path):
    parent = tmp_path / "shared"
    parent.mkdir()
    os.chmod(parent, 0o777)
    d = parent / "pub"
    try:
        tx = _pub(d, key=KEY)
    finally:
        os.chmod(parent, 0o755)
    assert "external_default_unavailable_shared_parent" \
        in tx.anchor_mode
    assert "in_dir_only" in tx.anchor_mode
    assert not journal.default_external_anchor_path(
        d).exists()


def test_unavailable_after_completions_no_launder(
        tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    ext = journal.default_external_anchor_path(d)
    os.unlink(ext)
    os.chmod(tmp_path, 0o777)
    try:
        with pytest.raises(journal.PublishRefused,
                           match="external_missing"):
            journal.recover_publish(d, key=KEY)
    finally:
        os.chmod(tmp_path, 0o755)


def test_rollback_env_armed_and_vetoed(tmp_path,
                                       monkeypatch):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK", "1")
    res = journal.recover_publish(d, key=KEY)
    assert "allow_rollback_env_armed" in \
        res["anchor_mode"]
    res = journal.recover_publish(
        d, key=KEY, allow_rollback=False)
    assert "allow_rollback_env_vetoed" in \
        res["anchor_mode"]
    snap = (d / journal.STATE_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap)
    res = journal.recover_publish(d, key=KEY)
    assert "rollback_override_env_persistent" in \
        res["anchor_mode"]


def test_heal_ancestry_verified(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    old_anchor = (d / journal.ANCHOR_NAME).read_bytes()
    old_ext = journal.default_external_anchor_path(
        d).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.ANCHOR_NAME).write_bytes(old_anchor)
    journal.default_external_anchor_path(d).write_bytes(
        old_ext)
    res = journal.recover_publish(d, key=KEY)
    assert "heal_forward_ancestry_verified" in \
        res["anchor_mode"]
    assert json.loads(
        (d / journal.ANCHOR_NAME).read_text())["seq"] == 2


def test_heal_fork_unverified(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    _pub(d, b"v2", key=KEY)
    # Forge state head (re-MAC with key): anchor behind
    # at seq1, seen ledger cannot chain to forged head.
    st = json.loads((d / journal.STATE_NAME).read_text())
    derived, _ = journal._journal_key(KEY)
    body = {k: v for k, v in st.items()
            if k not in ("mac", "key_id")}
    body["head"] = "0" * 64
    st = {**body, "key_id": journal._key_id(derived),
          "mac": journal._state_mac(derived, body)}
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    # Roll both anchors back to seq1 shape via seq edit
    # would break MAC; instead publish anchor-behind by
    # restoring seq1 anchors captured pre-v2 is covered
    # above. Here equal-seq fork refuses outright.
    with pytest.raises(journal.PublishRefused,
                       match="state fork"):
        journal.recover_publish(d, key=KEY)


def test_moved_dir_default_anchor_rebinds(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    dst = tmp_path / "elsewhere" / "pub"
    dst.parent.mkdir()
    shutil.copytree(d, dst)
    res = journal.recover_publish(
        dst, key=KEY, allow_unbound=True)
    assert "external_missing_moved_dir_override" in \
        res["anchor_mode"]
    assert journal.default_external_anchor_path(
        dst).exists()
    _pub(dst, b"v2", key=KEY)


def test_default_anchor_junk_preplant_refused(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    ext = journal.default_external_anchor_path(d)
    ext.write_text("junk")
    with pytest.raises(journal.PublishRefused,
                       match="anchor unreadable|anchor"):
        _pub(d, key=KEY)


def test_same_basename_distinct_defaults(tmp_path):
    a = tmp_path / "x" / "pub"
    b = tmp_path / "y" / "pub"
    _pub(a, key=KEY)
    _pub(b, key=KEY)
    ea = journal.default_external_anchor_path(a)
    eb = journal.default_external_anchor_path(b)
    assert ea != eb and ea.exists() and eb.exists()
    assert json.loads(ea.read_text())["dir_id"] != \
        json.loads(eb.read_text())["dir_id"]


def test_legacy_dir_migrates_named(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY, anchor_path=False)
    assert not journal.default_external_anchor_path(
        d).exists()
    tx = _pub(d, b"v2", key=KEY)
    assert "migration_unverified" in tx.anchor_mode
    ext = journal.default_external_anchor_path(d)
    assert json.loads(ext.read_text())["seq"] == 2
    # Marker now recorded: default deletion with
    # in-dir intact refuses, never re-migrates.
    os.unlink(ext)
    with pytest.raises(journal.PublishRefused,
                       match="external_missing"):
        journal.recover_publish(d, key=KEY)


def test_snapshot_restore_delete_sibling_refused(
        tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    snap = tmp_path / "snap"
    shutil.copytree(d, snap)
    _pub(d, b"v2", key=KEY)
    _restore_in_place(snap, d)
    os.unlink(journal.default_external_anchor_path(d))
    assert journal.journal_blocks(d, key=KEY)
    with pytest.raises(journal.PublishRefused,
                       match="external_missing"):
        _pub(d, b"v3", key=KEY)


def test_fork_unverified_heal_gated(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    snap = tmp_path / "snap"
    shutil.copytree(d, snap)
    _pub(d, b"v2", key=KEY)
    _restore_in_place(snap, d)
    # Opt-out cannot surpass a surviving sibling.
    with pytest.raises(journal.PublishRefused,
                       match="rollback"):
        _pub(d, b"fork2", key=KEY, anchor_path=False)
    # Forged-ahead state (re-MAC'd) with anchors behind
    # and unverifiable ancestry: heal is gated.
    st = json.loads((d / journal.STATE_NAME).read_text())
    derived, _ = journal._journal_key(KEY)
    body = {k: v for k, v in st.items()
            if k not in ("mac", "key_id")}
    body["seq"] = 999
    body["head"] = "0" * 64
    st = {**body, "key_id": journal._key_id(derived),
          "mac": journal._state_mac(derived, body)}
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    with pytest.raises(journal.PublishRefused,
                       match="unverifiable ancestry"):
        journal.recover_publish(d, key=KEY)
    res = journal.recover_publish(
        d, key=KEY, allow_rollback=True)
    assert "fork_unverified_override" in \
        res["anchor_mode"]

def test_optout_sibling_ahead_refused(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    snap_state = (d / journal.STATE_NAME).read_bytes()
    snap_anchor = (d / journal.ANCHOR_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap_state)
    (d / journal.ANCHOR_NAME).write_bytes(snap_anchor)
    with pytest.raises(journal.PublishRefused,
                       match="rollback"):
        _pub(d, b"v3", key=KEY, anchor_path=False)


def test_configured_transition_migrates(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    ext = tmp_path / "new-configured.json"
    tx = _pub(d, b"v2", key=KEY, anchor_path=str(ext))
    assert "external_configured_migration_unverified" \
        in tx.anchor_mode
    assert json.loads(ext.read_text())["seq"] == 2
    os.unlink(ext)
    os.unlink(journal.default_external_anchor_path(d))
    with pytest.raises(journal.PublishRefused,
                       match="external_missing"):
        journal.recover_publish(
            d, key=KEY, anchor_path=str(ext))


def test_long_multibyte_name(tmp_path):
    d = tmp_path / ("\U0001f600" * 63)
    tx = _pub(d, key=KEY)
    ext = journal.default_external_anchor_path(d)
    assert ext.exists()
    assert len(ext.name.encode()) <= 255
    assert "external_default_sibling" in tx.anchor_mode


def test_sticky_shared_parent_named(tmp_path):
    parent = tmp_path / "sticky"
    parent.mkdir()
    os.chmod(parent, 0o1777)
    try:
        tx = _pub(parent / "pub", key=KEY)
    finally:
        os.chmod(parent, 0o755)
    assert "sticky_shared_parent" in tx.anchor_mode
    assert journal.default_external_anchor_path(
        parent / "pub").exists()


def test_group_writable_parent_named(tmp_path):
    parent = tmp_path / "grp"
    parent.mkdir()
    os.chmod(parent, 0o775)
    try:
        tx = _pub(parent / "pub", key=KEY)
    finally:
        os.chmod(parent, 0o755)
    assert "group_writable_parent" in tx.anchor_mode


def test_preflight_unwritable_refused(tmp_path,
                                       monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    ext = tmp_path / "ext.json"
    real_access = os.access
    monkeypatch.setattr(
        journal.os, "access",
        lambda p, m: False if str(p) == str(tmp_path)
        else real_access(p, m))
    with pytest.raises(journal.PublishRefused,
                       match="preflight"):
        _pub(d, key=KEY, anchor_path=str(ext))
    assert not (d / "a.json").exists()
