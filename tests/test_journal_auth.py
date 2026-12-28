"""Journal authentication + lock cleanup: HMAC when a
key is available, named unauthenticated otherwise,
downgrade/foreign refuse, legacy lock retained for mixed-version exclusion."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location(
    "_t_publish_journal_auth", SCRIPTS / "publish_journal.py")
journal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journal)

KEY = b"k" * 40
OTHER = b"z" * 40


@pytest.fixture(autouse=True)
def _no_env_key(monkeypatch):
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY", raising=False)
    monkeypatch.delenv("GS_TERMINAL_IDENTITY_KEY", raising=False)


def _crash(tmp_path, **kw):
    (tmp_path / "a.json").write_bytes(b"old-a")
    (tmp_path / "commit.json").write_bytes(b"old-c")
    def hook(i, _n):
        if i == 0:
            raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(tmp_path, [
            ("a.json", b"new-a"),
            ("commit.json", b"new-c")],
            _crash_hook=hook, **kw)


def test_authenticated_crash_recovers_with_key(tmp_path):
    _crash(tmp_path, key=KEY)
    doc = json.loads((tmp_path / journal.JOURNAL_NAME)
                     .read_text())
    assert doc["auth"]["mode"] == "hmac-sha256"
    assert "mac" in doc["auth"]
    result = journal.recover_publish(tmp_path, key=KEY)
    assert result["action"] == "rolled_back"
    assert result["auth_mode"] == "hmac-sha256"
    assert (tmp_path / "a.json").read_bytes() == b"old-a"
    # Legacy lock persists by design (mixed-version
    # exclusion); it is never unlinked.
    assert (tmp_path / journal.LOCK_NAME).exists()


def test_tampered_journal_refuses_foreign(tmp_path):
    _crash(tmp_path, key=KEY)
    path = tmp_path / journal.JOURNAL_NAME
    doc = json.loads(path.read_text())
    doc["files"][0]["new_sha256"] = "0" * 64
    path.write_text(json.dumps(doc))
    with pytest.raises(journal.PublishRefused, match="MAC"):
        journal.recover_publish(tmp_path, key=KEY)
    assert path.exists()  # journal kept


def test_wrong_or_missing_key_refuses(tmp_path):
    _crash(tmp_path, key=KEY)
    with pytest.raises(journal.PublishRefused, match="key_id"):
        journal.recover_publish(tmp_path, key=OTHER)
    with pytest.raises(journal.PublishRefused, match="no key"):
        journal.recover_publish(tmp_path)
    assert journal.journal_blocks(tmp_path) is not None
    assert (tmp_path / journal.JOURNAL_NAME).exists()


def test_unauthenticated_named_and_downgrade_refuses(tmp_path):
    _crash(tmp_path)  # no key anywhere
    doc = json.loads((tmp_path / journal.JOURNAL_NAME)
                     .read_text())
    assert doc["auth"]["mode"] == "unauthenticated_no_key"
    assert len(doc["auth"]["dir_binding"]) == 64
    # Key appears later: unauthenticated journal is a
    # downgrade, refused without explicit override.
    with pytest.raises(journal.PublishRefused, match="downgrade"):
        journal.recover_publish(tmp_path, key=KEY)
    result = journal.recover_publish(
        tmp_path, key=KEY, allow_unauthenticated=True)
    assert result["auth_mode"] == \
        "unauthenticated_no_key-downgrade-override"
    assert (tmp_path / "a.json").read_bytes() == b"old-a"


def test_unauthenticated_recovers_named_without_key(tmp_path):
    _crash(tmp_path)
    result = journal.recover_publish(tmp_path)
    assert result["auth_mode"] == "unauthenticated_no_key"


def test_legacy_v1_journal_downgrade_gate(tmp_path):
    _crash(tmp_path)
    path = tmp_path / journal.JOURNAL_NAME
    doc = json.loads(path.read_text())
    doc = {"schema": "publish-journal/1",
           "txid": doc["txid"], "files": doc["files"]}
    path.write_text(json.dumps(doc))
    with pytest.raises(journal.PublishRefused, match="downgrade"):
        journal.recover_publish(tmp_path, key=KEY)
    result = journal.recover_publish(tmp_path)
    assert result["auth_mode"] == \
        "unauthenticated_legacy-unbound-legacy"


def test_weak_key_refuses_never_silent(tmp_path, monkeypatch):
    with pytest.raises(journal.PublishRefused, match="32"):
        journal.publish_files(tmp_path, [("a.json", b"x")],
                              key=b"short")
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY", "short")
    with pytest.raises(journal.PublishRefused, match="32"):
        journal.publish_files(tmp_path, [("a.json", b"x")])


def test_env_key_authenticates(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", "i" * 40)
    _crash(tmp_path)
    doc = json.loads((tmp_path / journal.JOURNAL_NAME)
                     .read_text())
    assert doc["auth"]["mode"] == "hmac-sha256"
    assert journal.recover_publish(
        tmp_path)["auth_mode"] == "hmac-sha256"


def test_legacy_lock_retained_never_unlinked(tmp_path):
    (tmp_path / journal.LOCK_NAME).write_bytes(b"")
    journal.publish_files(tmp_path, [("a.json", b"x")])
    assert (tmp_path / journal.LOCK_NAME).exists()
    assert journal.recover_publish(tmp_path)["action"] == "none"
    assert (tmp_path / journal.LOCK_NAME).exists()


def test_live_directory_lock_refuses(tmp_path):
    fd = os.open(str(tmp_path), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(journal.PublishRefused, match="live"):
            journal.publish_files(tmp_path, [("a.json", b"x")])
        with pytest.raises(journal.PublishRefused, match="live"):
            journal.recover_publish(tmp_path)
    finally:
        os.close(fd)
    journal.publish_files(tmp_path, [("a.json", b"x")])


def test_same_secret_any_source_recovers(tmp_path, monkeypatch):
    _crash(tmp_path, key=KEY)
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY", "k" * 40)
    assert journal.recover_publish(
        tmp_path)["auth_mode"] == "hmac-sha256"


def test_foreign_mid_swap_releases_lock(tmp_path):
    (tmp_path / "a.json").write_bytes(b"old-a")
    (tmp_path / "commit.json").write_bytes(b"old-c")
    def hook(i, _n):
        if i == 0:
            (tmp_path / "commit.json").write_bytes(b"foreign")
    with pytest.raises(journal.PublishRefused, match="foreign"):
        journal.publish_files(tmp_path, [
            ("a.json", b"new-a"),
            ("commit.json", b"new-c")], _crash_hook=hook)
    # Lock not leaked: recovery reaches the journal
    # (and refuses on the foreign commit, by name).
    with pytest.raises(journal.PublishRefused, match="foreign"):
        journal.recover_publish(tmp_path)


def test_legacy_lock_held_refuses(tmp_path):
    lock = tmp_path / journal.LOCK_NAME
    lock.write_bytes(b"")
    fd = os.open(str(lock), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(journal.PublishRefused, match="legacy"):
            journal.publish_files(tmp_path, [("a.json", b"x")])
        assert lock.exists()
    finally:
        os.close(fd)


def test_empty_dedicated_secret_and_env_override(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY", "")
    with pytest.raises(journal.PublishRefused, match="32"):
        journal.publish_files(tmp_path, [("a.json", b"x")])
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    _crash(tmp_path)
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY", "k" * 40)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED", "1")
    assert journal.recover_publish(
        tmp_path)["auth_mode"] == \
        "unauthenticated_no_key-downgrade-override"


def test_weak_identity_key_is_absent_not_brick(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_TERMINAL_IDENTITY_KEY", "short")
    journal.publish_files(tmp_path, [("a.json", b"x")])
    assert (tmp_path / "a.json").read_bytes() == b"x"
