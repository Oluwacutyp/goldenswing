"""Journal directory binding (schema /3) + mixed-version
publisher exclusion: transplant/moved/recreated refuse,
legacy unbound migration gate, both locks held."""
import fcntl
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location(
    "_t_publish_journal_dirbind",
    SCRIPTS / "publish_journal.py")
journal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journal)

KEY = b"k" * 40


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in ("GS_PUBLISH_JOURNAL_KEY",
                 "GS_TERMINAL_IDENTITY_KEY",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND"):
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


def _copy_tree(src, dst):
    dst.mkdir(parents=True)
    for child in src.iterdir():
        if child.name == journal.LOCK_NAME:
            continue
        shutil.copy2(child, dst / child.name)


def test_bound_journal_schema_and_recovers(tmp_path):
    _crash(tmp_path, key=KEY)
    doc = json.loads(
        (tmp_path / journal.JOURNAL_NAME).read_text())
    assert doc["schema"] == "publish-journal/5"
    assert len(doc["auth"]["dir_binding"]) == 64
    assert str(tmp_path) not in json.dumps(doc)
    result = journal.recover_publish(tmp_path, key=KEY)
    assert result["auth_mode"] == "hmac-sha256"
    assert (tmp_path / journal.LOCK_NAME).exists()


def test_transplanted_journal_refuses(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _crash(src, key=KEY)
    _copy_tree(src, dst)
    with pytest.raises(journal.PublishRefused,
                       match="dir_binding"):
        journal.recover_publish(dst, key=KEY)
    assert (dst / journal.JOURNAL_NAME).exists()
    assert journal.journal_blocks(dst, key=KEY) is not None
    result = journal.recover_publish(
        dst, key=KEY, allow_unbound=True)
    assert result["auth_mode"] == \
        "hmac-sha256-dir-mismatch-override"
    assert (dst / "a.json").read_bytes() == b"old-a"


def test_moved_directory_refuses_then_override(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _crash(src, key=KEY)
    src.rename(dst)
    with pytest.raises(journal.PublishRefused,
                       match="dir_binding"):
        journal.recover_publish(dst, key=KEY)
    result = journal.recover_publish(
        dst, key=KEY, allow_unbound=True)
    assert result["action"] == "rolled_back"


def test_recreated_same_path_refuses(tmp_path):
    src = tmp_path / "pub"
    _crash(src, key=KEY)
    keep = tmp_path / "keep"
    _copy_tree(src, keep)
    shutil.rmtree(src)
    src.mkdir()
    for child in keep.iterdir():
        shutil.copy2(child, src / child.name)
    with pytest.raises(journal.PublishRefused,
                       match="dir_binding"):
        journal.recover_publish(src, key=KEY)


def test_tampered_binding_is_mac_mismatch(tmp_path):
    _crash(tmp_path, key=KEY)
    path = tmp_path / journal.JOURNAL_NAME
    doc = json.loads(path.read_text())
    doc["auth"]["dir_binding"] = "0" * 64
    path.write_text(json.dumps(doc))
    with pytest.raises(journal.PublishRefused, match="MAC"):
        journal.recover_publish(
            tmp_path, key=KEY, allow_unbound=True)


def _downgrade_to_v2(tmp_path):
    path = tmp_path / journal.JOURNAL_NAME
    doc = json.loads(path.read_text())
    derived, _ = journal._journal_key(KEY)
    auth = {"mode": "hmac-sha256",
            "key_id": doc["auth"]["key_id"]}
    body = {"schema": "publish-journal/2",
            "txid": doc["txid"], "files": doc["files"],
            "auth": auth}
    doc = {**body, "auth": {
        **auth, "mac": journal._journal_mac(derived, body)}}
    path.write_text(json.dumps(doc))


def test_authenticated_v2_unbound_migration_gate(tmp_path):
    _crash(tmp_path, key=KEY)
    _downgrade_to_v2(tmp_path)
    with pytest.raises(journal.PublishRefused,
                       match="unbound"):
        journal.recover_publish(tmp_path, key=KEY)
    assert (tmp_path / journal.JOURNAL_NAME).exists()
    result = journal.recover_publish(
        tmp_path, key=KEY, allow_unbound=True)
    assert result["auth_mode"] == \
        "hmac-sha256-unbound-legacy-override"


def test_authenticated_v2_env_override(tmp_path, monkeypatch):
    _crash(tmp_path, key=KEY)
    _downgrade_to_v2(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND", "1")
    assert journal.recover_publish(
        tmp_path, key=KEY)["auth_mode"] == \
        "hmac-sha256-unbound-legacy-override"


def test_unauthenticated_v2_recovers_named_unbound(tmp_path):
    _crash(tmp_path)
    path = tmp_path / journal.JOURNAL_NAME
    doc = json.loads(path.read_text())
    doc = {"schema": "publish-journal/2",
           "txid": doc["txid"], "files": doc["files"],
           "auth": {"mode": "unauthenticated_no_key"}}
    path.write_text(json.dumps(doc))
    result = journal.recover_publish(tmp_path)
    assert result["auth_mode"] == \
        "unauthenticated_no_key-unbound-legacy"


def test_unauthenticated_transplant_refuses(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _crash(src)
    _copy_tree(src, dst)
    with pytest.raises(journal.PublishRefused,
                       match="dir_binding"):
        journal.recover_publish(dst)
    result = journal.recover_publish(
        dst, allow_unbound=True)
    assert result["auth_mode"] == \
        "unauthenticated_no_key-dir-mismatch-override"


def test_relative_and_absolute_same_dir(tmp_path,
                                         monkeypatch):
    src = tmp_path / "pub"
    _crash(src, key=KEY)
    monkeypatch.chdir(tmp_path)
    result = journal.recover_publish("pub", key=KEY)
    assert result["auth_mode"] == "hmac-sha256"


def test_allow_unbound_junk_refuses(tmp_path):
    _crash(tmp_path, key=KEY)
    with pytest.raises(journal.PublishRefused,
                       match="allow_unbound"):
        journal.recover_publish(
            tmp_path, key=KEY, allow_unbound="yes")


def test_old_version_lock_holder_excluded(tmp_path):
    # Old publisher holds only the legacy lock file.
    lock = tmp_path / journal.LOCK_NAME
    lock.write_bytes(b"")
    fd = os.open(str(lock), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(journal.PublishRefused,
                           match="legacy"):
            journal.publish_files(
                tmp_path, [("a.json", b"x")])
        with pytest.raises(journal.PublishRefused,
                           match="legacy"):
            journal.recover_publish(tmp_path)
    finally:
        os.close(fd)


def test_new_publisher_holds_legacy_lock_during_swap(tmp_path):
    # During a new publish, an old-version publisher
    # trying the legacy lock must fail.
    (tmp_path / "a.json").write_bytes(b"old")
    seen = []

    def hook(i, _n):
        fd = os.open(str(tmp_path / journal.LOCK_NAME),
                     os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            seen.append("acquired")
        except OSError:
            seen.append("excluded")
        finally:
            os.close(fd)
    journal.publish_files(
        tmp_path, [("a.json", b"new")], _crash_hook=hook)
    assert seen == ["excluded"]
    assert (tmp_path / journal.LOCK_NAME).exists()


def test_aliased_legacy_lock_refuses(tmp_path):
    target = tmp_path / "elsewhere"
    target.write_bytes(b"")
    (tmp_path / journal.LOCK_NAME).symlink_to(target)
    with pytest.raises(journal.PublishRefused,
                       match="aliased"):
        journal.publish_files(tmp_path, [("a.json", b"x")])
    (tmp_path / journal.LOCK_NAME).unlink()
    os.link(target, tmp_path / journal.LOCK_NAME)
    with pytest.raises(journal.PublishRefused,
                       match="aliased"):
        journal.publish_files(tmp_path, [("a.json", b"x")])


def test_journal_replaced_mid_swap_refuses(tmp_path):
    (tmp_path / "a.json").write_bytes(b"old-a")
    (tmp_path / "commit.json").write_bytes(b"old-c")

    def hook(i, _n):
        if i == 0:
            (tmp_path / journal.JOURNAL_NAME).write_bytes(
                b"foreign")
    with pytest.raises(journal.PublishRefused,
                       match="replaced foreign"):
        journal.publish_files(tmp_path, [
            ("a.json", b"new-a"),
            ("commit.json", b"new-c")], _crash_hook=hook)
    assert (tmp_path / "commit.json").read_bytes() == b"old-c"


def test_rename_replace_mid_swap_refuses(tmp_path):
    src = tmp_path / "pub"
    src.mkdir()
    (src / "a.json").write_bytes(b"old-a")
    (src / "commit.json").write_bytes(b"old-c")

    def hook(i, _n):
        if i == 0:
            moved = tmp_path / "moved"
            src.rename(moved)
            src.mkdir()
            for child in moved.iterdir():
                if child.name != journal.LOCK_NAME:
                    shutil.copy2(child, src / child.name)
            (src / journal.LOCK_NAME).write_bytes(b"")
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(src, [
            ("a.json", b"new-a"),
            ("commit.json", b"new-c")],
            _crash_hook=hook, key=KEY)
    # Commit never swapped into the replacement dir.
    assert (src / "commit.json").read_bytes() == b"old-c"


def test_env_override_vetoed_by_explicit_false(
        tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _crash(src, key=KEY)
    _copy_tree(src, dst)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND", "1")
    with pytest.raises(journal.PublishRefused,
                       match="dir_binding"):
        journal.recover_publish(
            dst, key=KEY, allow_unbound=False)
    assert journal.recover_publish(
        dst, key=KEY)["action"] == "rolled_back"


def test_downgrade_override_named_in_auth_mode(tmp_path):
    _crash(tmp_path)
    result = journal.recover_publish(
        tmp_path, key=KEY, allow_unauthenticated=True)
    assert result["auth_mode"] == \
        "unauthenticated_no_key-downgrade-override"


def test_empty_dir_and_junk_names_refuse(tmp_path):
    with pytest.raises(journal.PublishRefused,
                       match="empty"):
        journal.publish_files("", [("a.json", b"x")])
    assert journal.journal_blocks(
        tmp_path, names=[123]) is not None


def test_refusal_names_env_escape(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _crash(src, key=KEY)
    _copy_tree(src, dst)
    with pytest.raises(journal.PublishRefused) as exc:
        journal.recover_publish(dst, key=KEY)
    assert "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND" in str(exc.value)
