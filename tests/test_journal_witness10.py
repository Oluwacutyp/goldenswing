"""Witness10: checkpoint-bound append log, identity
reset at publish path, append domain gate, pre7
require-append refusal, identical/post-final naming.
Schema state/10+anchor/8, append entry/2."""
import json
import os
import shutil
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
DOMAIN_ENV = "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN"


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


def test_checkpoint_truncation_blocks_not_heals(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    for v in (b"v1", b"v2", b"v3"):
        journal.publish_files(d, [("a.json", v)])
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_current_keyed"
    assert st["append_witness_checkpoint_entries"] >= 2
    assert st["identical_copy_window"].endswith(
        "named_not_closed")
    assert st["post_final_window"].endswith(
        "not_closed")
    doc = json.loads(
        (d / journal.STATE_NAME).read_text())
    assert doc["schema"] == "publish-journal-state/12"
    anch = json.loads(
        (d / journal.ANCHOR_NAME).read_text())
    assert anch["schema"] == \
        "publish-journal-anchor/10"
    # Truncate below checkpoint: blocked, no heal.
    lines = log.read_bytes().split(b"\n")
    log.write_bytes(b"\n".join(lines[:1]) + b"\n")
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_blocked" and st["blocked"]
    assert "checkpoint" in st["blocked"]
    with pytest.raises(journal.PublishRefused,
                       match="checkpoint|append"):
        journal.publish_files(d, [("a.json", b"v4")])


def test_identity_reset_same_path_blocks(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    # Delete state+anchors, republish fresh identity
    # at same path: log loc memory blocks.
    for name in os.listdir(d):
        if name.startswith(".publish"):
            os.unlink(d / name)
    # External anchor blocks first; even with
    # allow_rollback the append loc memory refuses.
    with pytest.raises(journal.PublishRefused,
                       match="identity reset"):
        journal.publish_files(
            d, [("a.json", b"new")],
            allow_rollback=True, allow_unbound=True)
    # Entry/2 binds loc+domain.
    derived, _ = journal._journal_key(KEY)
    entries = journal._parse_append_entries(
        log.read_bytes(), derived)
    assert entries[-1]["schema"].endswith("/2")
    assert entries[-1]["dir_loc_hash"] == \
        journal._append_dir_loc_hash(d)
    assert entries[-1]["domain"]


def test_domain_disclosure_and_require_gate(
        tmp_path, monkeypatch):
    d, _log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    # Same-device tmp log: disclosure, never earned.
    assert st["append_witness_domain"].startswith(
        "disclosure_")
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    monkeypatch.setenv(REQUIRE_ENV, "1")
    monkeypatch.setenv(DOMAIN_ENV, "junk")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True, authenticated=True)
    assert refusal and ("DOMAIN" in refusal or
            "generation" in refusal)
    monkeypatch.setenv(DOMAIN_ENV, "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal and ("domain" in refusal or
            "generation" in refusal)
    assert info["identical_copy_window"].endswith(
        "named_not_closed")
    # Witness14: fabricated earned domain in status
    # refuses -- generation binding now verified in
    # seq-check under require gates.
    st2 = dict(st, append_witness_domain=(
        "earned_separate_mount_domain_attested_"
        "not_restore_domain_proof"),
        append_witness_domain_at_seq=1)
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st2, keyed=True,
        authenticated=True)
    assert refusal and "generation" in refusal


def test_pre7_require_append_refuses(
        tmp_path, monkeypatch):
    d, _log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    st = dict(st, pre7_pruned_tombstone_keys=
              "underivable_named",
              pre7_rotation_due=True)
    monkeypatch.setenv(REQUIRE_ENV, "1")
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True, authenticated=True)
    assert refusal and ("pre-/7" in refusal or
            "generation" in refusal)


def test_shared_log_other_path_no_identity_block(
        tmp_path, monkeypatch):
    log = tmp_path / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log))
    for name in ("one", "two"):
        d = tmp_path / name / "pub"
        d.mkdir(parents=True)
        journal.publish_files(d, [("a.json", b"v1")])
        journal.publish_files(d, [("a.json", b"v2")])
        st = journal.anchor_status(d)
        assert st["append_witness"] == \
            "configured_current_keyed", st
        assert not st["blocked"]


def test_checkpoint_prefix_rewrite_blocks(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    for v in (b"v1", b"v2", b"v3"):
        journal.publish_files(d, [("a.json", v)])
    # Rewrite prefix with a valid-chain foreign log
    # of same length: checkpoint tail mismatch.
    other = tmp_path / "c" / "pub"
    other.mkdir(parents=True)
    log2 = tmp_path / "e" / "append.log"
    log2.parent.mkdir(parents=True)
    os.chmod(log2.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log2))
    for v in (b"x1", b"x2", b"x3"):
        journal.publish_files(other, [("a.json", v)])
    shutil.copyfile(log2, log)
    monkeypatch.setenv(APPEND_ENV, str(log))
    st = journal.anchor_status(d)
    assert st["blocked"], st


def test_breaker_recheck_and_domain_exact(
        tmp_path, monkeypatch):
    d, _log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    fake = dict(
        st, append_witness_domain=(
            "earned_separate_mount_domain_attested_"
            "not_restore_domain_proof"),
        append_witness_domain_at_seq=1,
        append_witness_checkpoint_entries=999,
        identical_copy_window="closed")
    with journal.reader_lock(d) as held:
        assert journal.reader_status_recheck(
            held, fake, d) is not None
    monkeypatch.setenv(REQUIRE_ENV, "1")
    monkeypatch.setenv(DOMAIN_ENV, "1")
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    evil = dict(fake, append_witness_domain=(
        "earned_separate_mount_domain_evil"))
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, evil, keyed=True,
        authenticated=True)
    assert refusal and ("domain" in refusal or
            "generation" in refusal)
    # Domain standalone (no require-append env)
    # still implies append conditions + auth.
    monkeypatch.delenv(REQUIRE_ENV)
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    assert refusal
    # Missing markers fail closed.
    bare = {k: v for k, v in fake.items()
            if k != "pre7_pruned_tombstone_keys"}
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, bare, keyed=True,
        authenticated=True)
    assert refusal and ("markers" in refusal or
            "generation" in refusal)


def test_breaker_anchor7_upgrade_and_fresh_log(
        tmp_path, monkeypatch):
    d, log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    # Downgrade anchors to genuine /7 shape re-MAC'd.
    derived, _ = journal._journal_key(KEY)
    for path in (d / journal.ANCHOR_NAME,
                 d.parent / (
                     "." + d.name +
                     ".publish-journal.anchor")):
        if not path.exists():
            continue
        doc = json.loads(path.read_text())
        doc["schema"] = "publish-journal-anchor/7"
        for k in ("append_witness_checkpoint_entries",
                  "append_witness_checkpoint_tail",
                  "append_witness_domain",
                  "append_witness_domain_at_seq",
                  "append_receipt_seen",
                  "append_receipt_at_seq",
                  "legacy_prefix_bound_entries",
                  "legacy_prefix_bound_hash",
                  "append_receipt_writes_anchored",
                  "append_receipt_head_hash",
                  "mac", "key_id"):
            doc.pop(k, None)
        doc["mac"] = journal._anchor_mac(derived, doc)
        doc["key_id"] = journal._key_id(derived)
        path.write_text(json.dumps(doc))
    st = journal.anchor_status(d)
    assert not st["blocked"], st
    journal.publish_files(d, [("a.json", b"v3")])
    # Fresh empty log rotation = migration, not brick.
    log2 = tmp_path / "fresh" / "append.log"
    log2.parent.mkdir(parents=True)
    os.chmod(log2.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log2))
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_migration_unverified", st
    journal.publish_files(d, [("a.json", b"v4")])
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_current_keyed"
    assert st[
        "append_witness_migration_at_seq"] == 3


def test_breaker_genesis_identity_reader_guard(
        tmp_path, monkeypatch):
    d, _log = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    for name in os.listdir(d):
        if name.startswith(".publish"):
            os.unlink(d / name)
    ext = d.parent / (
        "." + d.name + ".publish-journal.anchor")
    if ext.exists():
        ext.unlink()
    st = journal.anchor_status(d)
    assert st["blocked"], st
    assert journal.journal_blocks(d)
    with pytest.raises(journal.PublishRefused):
        journal.recover_publish(d)
