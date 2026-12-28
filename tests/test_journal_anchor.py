"""Journal monotonic anchor (schema /5): seq+head chain,
in-dir anchor catches state restore/deletion/fork,
external anchor catches whole-dir restore, overrides
named, legacy migration."""
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location(
    "_t_publish_journal_anchor",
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


def _state(d):
    return json.loads((d / journal.STATE_NAME).read_text())


def _anchor(d):
    return json.loads((d / journal.ANCHOR_NAME).read_text())


def test_seq_head_anchor_advance(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    st, an = _state(d), _anchor(d)
    assert st["schema"] == "publish-journal-state/11"
    assert st["seq"] == an["seq"] == 1
    assert st["head"] == an["head"]
    assert an["dir_id"] == st["dir_id"]
    _pub(d, b"v2", key=KEY)
    assert _state(d)["seq"] == _anchor(d)["seq"] == 2
    assert _state(d)["head"] != st["head"]


def test_journal_carries_seq_in_mac(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    (d / "a.json").write_bytes(b"old")

    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, [("a.json", b"new")], _crash_hook=hook,
            key=KEY)
    doc = json.loads((d / journal.JOURNAL_NAME).read_text())
    assert doc["schema"] == "publish-journal/5"
    assert doc["seq"] == 1
    doc["seq"] = 99
    (d / journal.JOURNAL_NAME).write_text(json.dumps(doc))
    with pytest.raises(journal.PublishRefused,
                       match="MAC mismatch|sequence gap"):
        journal.recover_publish(d, key=KEY)


def test_state_snapshot_restore_refused(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    snap = (d / journal.STATE_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap)
    with pytest.raises(journal.PublishRefused,
                       match="state rollback"):
        journal.recover_publish(d, key=KEY)
    with pytest.raises(journal.PublishRefused,
                       match="state rollback"):
        _pub(d, b"v3", key=KEY)


def test_state_restore_override_named(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    snap = (d / journal.STATE_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap)
    res = journal.recover_publish(
        d, key=KEY, allow_rollback=True)
    assert "rollback_override" in res["anchor_mode"]
    # healed: anchor now matches restored state seq
    assert _anchor(d)["seq"] == 1
    _pub(d, b"v3", key=KEY, allow_rollback=True)


def test_rollback_env_and_veto(tmp_path, monkeypatch):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    snap = (d / journal.STATE_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK", "1")
    journal.recover_publish(d, key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap)
    _pub(d, b"v3", key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap)
    with pytest.raises(journal.PublishRefused,
                       match="rollback"):
        journal.recover_publish(
            d, key=KEY, allow_rollback=False)


def test_state_deleted_anchor_present_refused(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    os.unlink(d / journal.STATE_NAME)
    with pytest.raises(journal.PublishRefused,
                       match="state missing"):
        journal.recover_publish(d, key=KEY)
    # allow_unbound alone does not launder deletion
    with pytest.raises(journal.PublishRefused,
                       match="state missing"):
        journal.recover_publish(
            d, key=KEY, allow_unbound=True)
    res = journal.recover_publish(
        d, key=KEY, allow_rollback=True)
    assert "state_missing_override" in res["anchor_mode"]


def test_forked_state_head_refused(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    st = _state(d)
    derived, _ = journal._journal_key(KEY)
    body = {k: v for k, v in st.items()
            if k not in ("mac", "key_id")}
    body["head"] = "0" * 64
    st = {**body, "key_id": journal._key_id(derived),
          "mac": journal._state_mac(derived, body)}
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    with pytest.raises(journal.PublishRefused,
                       match="state fork"):
        journal.recover_publish(d, key=KEY)


def test_external_anchor_whole_dir_restore(tmp_path):
    d = tmp_path / "pub"
    ext = tmp_path / "anchor.json"
    _pub(d, key=KEY, anchor_path=str(ext))
    snap = tmp_path / "snap"
    shutil.copytree(d, snap)
    _pub(d, b"v2", key=KEY, anchor_path=str(ext))
    # whole-dir restore: state+anchor+journal all old
    shutil.rmtree(d)
    shutil.copytree(snap, d)
    with pytest.raises(journal.PublishRefused,
                       match="rollback|dir_binding"):
        journal.recover_publish(
            d, key=KEY, anchor_path=str(ext))


def test_external_anchor_env(tmp_path, monkeypatch):
    d = tmp_path / "pub"
    ext = tmp_path / "ext-anchor.json"
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ANCHOR_PATH", str(ext))
    _pub(d, key=KEY)
    assert ext.exists()
    assert json.loads(ext.read_text())["seq"] == 1
    res = journal.recover_publish(d, key=KEY)
    assert "external_anchored" in res["anchor_mode"]


def test_external_anchor_junk_path_refused(
        tmp_path, monkeypatch):
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ANCHOR_PATH", "  ")
    with pytest.raises(journal.PublishRefused,
                       match="empty"):
        _pub(tmp_path / "pub", key=KEY)
    with pytest.raises(journal.PublishRefused,
                       match="aliased"):
        _pub(tmp_path / "pub2", key=KEY,
             anchor_path=str(tmp_path / "nope" / "a.json"))


def test_anchor_behind_heals_forward(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    old_anchor = (d / journal.ANCHOR_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.ANCHOR_NAME).write_bytes(old_anchor)
    _pub(d, b"v3", key=KEY)
    assert _anchor(d)["seq"] == _state(d)["seq"] == 3


def test_anchor_deleted_named_missing_heals(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    os.unlink(d / journal.ANCHOR_NAME)
    with pytest.raises(journal.PublishRefused,
                       match="in_dir_missing"):
        journal.recover_publish(d, key=KEY)
    res = journal.recover_publish(
        d, key=KEY, allow_rollback=True)
    assert "in_dir_missing_override" in res["anchor_mode"]
    _pub(d, b"v2", key=KEY)
    assert _anchor(d)["seq"] == 2


def test_anchor_downgrade_gated(tmp_path):
    d = tmp_path / "pub"
    _pub(d)  # unauthenticated anchor
    assert "mac" not in _anchor(d)
    with pytest.raises(journal.PublishRefused,
                       match="anchor unauthenticated|"
                             "state unauthenticated"):
        journal.recover_publish(d, key=KEY)


def test_anchor_tamper_refused(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    an = _anchor(d)
    an["seq"] = 99
    (d / journal.ANCHOR_NAME).write_text(json.dumps(an))
    with pytest.raises(journal.PublishRefused,
                       match="anchor authenticated"):
        journal.recover_publish(d, key=KEY)


def test_unauthenticated_anchor_not_dressed(tmp_path):
    d = tmp_path / "pub"
    _pub(d)
    res = journal.recover_publish(d)
    # Default sibling external anchor, named as such;
    # unauthenticated never dressed as authenticated.
    assert "external_default_sibling" in \
        res["anchor_mode"]
    assert "unauthenticated_no_key" in \
        res["anchor_mode"]
    assert "mac" not in _anchor(d)
    ext = journal.default_external_anchor_path(d)
    assert ext.exists() and "mac" not in json.loads(
        ext.read_text())


def test_reserved_names_refused(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    for name in (journal.STATE_NAME, journal.ANCHOR_NAME,
                 journal.LOCK_NAME):
        with pytest.raises(journal.PublishRefused,
                           match="junk"):
            journal.publish_files(d, [(name, b"x")])


def test_crash_recovery_advances_seq(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    (d / "a.json").write_bytes(b"v1")

    def hook(i, _n):
        if i == 0:
            raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, [("a.json", b"new-a"),
                ("commit.json", b"new-c")],
            _crash_hook=hook, key=KEY)
    res = journal.recover_publish(d, key=KEY)
    assert res["action"] in ("rolled_back",
                             "rolled_forward")
    assert _state(d)["seq"] == 2
    assert _anchor(d)["seq"] == 2


def test_journal_blocks_surfaces_anchor(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    (d / "a.json").write_bytes(b"old")

    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, [("a.json", b"new")], _crash_hook=hook,
            key=KEY)
    blocked = journal.journal_blocks(d, key=KEY)
    assert blocked and "anchor=" in blocked


def test_legacy_authenticated_state2_migrates(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    derived, _ = journal._journal_key(KEY)
    dir_id = "a" * 32
    body = {"schema": "publish-journal-state/2",
            "dir_id": dir_id, "seen": [],
            "dir_binding": journal._dir_binding(d)}
    doc = {**body, "key_id": journal._key_id(derived),
           "mac": journal._state_mac(derived, body)}
    (d / journal.STATE_NAME).write_text(json.dumps(doc))
    _pub(d, key=KEY)
    assert _state(d)["seq"] == 1
    assert _state(d)["dir_id"] == dir_id


def test_allow_unbound_does_not_launder_rollback(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    snap = (d / journal.STATE_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    dst = tmp_path / "dst"
    shutil.copytree(d, dst)
    (dst / journal.STATE_NAME).write_bytes(snap)
    with pytest.raises(journal.PublishRefused,
                       match="rollback"):
        journal.recover_publish(
            dst, key=KEY, allow_unbound=True)
    assert _anchor(dst)["seq"] == 2


def test_transplant_state_mac_still_verified(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    st = _state(d)
    st["seen"] = []
    st["dir_binding"] = "0" * 64
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    with pytest.raises(journal.PublishRefused,
                       match="unverifiable"):
        journal.recover_publish(
            d, key=KEY, allow_unbound=True,
            allow_unauthenticated=False)


def test_external_anchor_inside_dir_refused(tmp_path):
    d = tmp_path / "pub"
    with pytest.raises(journal.PublishRefused,
                       match="inside"):
        _pub(d, key=KEY,
             anchor_path=str(d / "ext.json"))
    with pytest.raises(journal.PublishRefused,
                       match="absolute"):
        _pub(d, key=KEY, anchor_path="relative.json")


def test_external_anchor_deleted_refused(tmp_path):
    d = tmp_path / "pub"
    ext = tmp_path / "ext.json"
    _pub(d, key=KEY, anchor_path=str(ext))
    os.unlink(ext)
    with pytest.raises(journal.PublishRefused,
                       match="external_missing"):
        journal.recover_publish(
            d, key=KEY, anchor_path=str(ext))
    res = journal.recover_publish(
        d, key=KEY, anchor_path=str(ext),
        allow_rollback=True)
    assert "external_missing_override" in \
        res["anchor_mode"]
    assert ext.exists()


def test_override_named_with_journal_and_publish(tmp_path):
    d = tmp_path / "pub"
    tx = _pub(d, key=KEY)
    assert "external_default_sibling" in tx.anchor_mode
    assert "genesis_unverified" in tx.anchor_mode
    assert tx.seq == 1
    snap = (d / journal.STATE_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap)
    tx = _pub(d, b"v3", key=KEY, allow_rollback=True)
    assert "rollback_override" in tx.anchor_mode


def test_journal_blocks_rolled_back_state(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    snap = (d / journal.STATE_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap)
    blocked = journal.journal_blocks(d, key=KEY)
    assert blocked and "rollback" in blocked


def test_seq_gap_refused(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    (d / "a.json").write_bytes(b"old")

    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, [("a.json", b"new")], _crash_hook=hook,
            key=KEY)
    doc = json.loads((d / journal.JOURNAL_NAME).read_text())
    doc["seq"] = 99
    derived, _ = journal._journal_key(KEY)
    auth = {k: v for k, v in doc["auth"].items()
            if k != "mac"}
    body = {**doc, "auth": auth}
    doc["auth"] = {**auth, "mac": journal._journal_mac(
        derived, body)}
    (d / journal.JOURNAL_NAME).write_text(json.dumps(doc))
    with pytest.raises(journal.PublishRefused,
                       match="sequence gap"):
        journal.recover_publish(d, key=KEY)


def test_override_not_consumed_before_completion(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    snap = (d / journal.STATE_NAME).read_bytes()
    _pub(d, b"v2", key=KEY)
    (d / journal.STATE_NAME).write_bytes(snap)

    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, [("a.json", b"v3")], _crash_hook=hook,
            key=KEY, allow_rollback=True)
    assert _anchor(d)["seq"] == 2
    with pytest.raises(journal.PublishRefused,
                       match="rollback"):
        journal.recover_publish(d, key=KEY)
