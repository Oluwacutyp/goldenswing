"""Witness14: receipt writes-jump fork blocks,
migration window named, status generation
verified in seq-check under require gates."""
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
RECEIPT_ENV = "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH"
REQUIRE_REC_ENV = \
    "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_RECEIPT"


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
    recdir = tmp_path / "c" / "receipts"
    recdir.mkdir(parents=True)
    os.chmod(recdir, 0o700)
    monkeypatch.setenv(RECEIPT_ENV, str(recdir) + "/")
    return d, recdir


def _forge_receipt(rec, **changes):
    doc = json.loads(rec.read_bytes())
    derived, _ = journal._journal_key(KEY)
    body = {k: v for k, v in doc.items()
            if k not in ("mac", "key_id")}
    body.update(changes)
    fork = dict(body)
    fork["key_id"] = journal._key_id(derived)
    fork["mac"] = journal._receipt_mac(derived, body)
    rec.write_text(json.dumps(
        fork, sort_keys=True,
        separators=(",", ":")) + "\n")
    return doc


def test_writes_jump_current_blocks(tmp_path,
                                    monkeypatch):
    d, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    (rec,) = list(recdir.iterdir())
    doc = _forge_receipt(
        rec, writes=json.loads(
            rec.read_bytes())["writes"] + 5,
        prev_receipt_hash="c" * 64)
    st = journal.anchor_status(d)
    assert st["blocked"] and "jump" in st["blocked"], st
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(d, [("a.json", b"v3")])


def test_writes_plus_one_crash_lag_adopts(
        tmp_path, monkeypatch):
    d, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    (rec,) = list(recdir.iterdir())
    cur = rec.read_bytes()
    doc = json.loads(cur)
    import hashlib
    _forge_receipt(
        rec, writes=doc["writes"] + 1,
        prev_receipt_hash=hashlib.sha256(
            cur).hexdigest())
    st = journal.anchor_status(d)
    assert not st["blocked"], st


def test_generation_verified_gate(tmp_path,
                                  monkeypatch):
    d, _recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    assert journal._status_generation_ok(st)
    assert st["append_receipt_migration_window"] == \
        "anchored_or_unconfigured_no_migration_window"
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    monkeypatch.setenv(REQUIRE_REC_ENV, "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None, refusal
    assert info["status_generation_verified"] is True
    for bad in (
            dict(st, append_receipt_anchored_lag=0,
                 seq=st["seq"] + 9),
            dict(st, status_generation="d" * 64),
            {k: v for k, v in st.items()
             if k != "status_generation"},
            dict(st, append_receipt_migration_window=(
                "pre_anchor_migration_receipt_"
                "rollback_named_until_first_"
                "anchored_publish_not_closed"))):
        _a, refusal, _i = \
            journal.anchor_record_seq_check(
                pre, post, bad, keyed=True,
                authenticated=True)
        assert refusal, bad


def test_migration_window_named(tmp_path,
                                monkeypatch):
    d, recdir = _setup(tmp_path, monkeypatch)
    # Receipt configured but nothing anchored yet:
    # genesis status names the window or anchored
    # form, never absent.
    st = journal.anchor_status(d)
    assert st["append_receipt_migration_window"] in (
        "pre_anchor_migration_receipt_rollback_"
        "named_until_first_anchored_publish_"
        "not_closed",
        "anchored_or_unconfigured_"
        "no_migration_window"), st
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["append_receipt_migration_window"] == \
        "anchored_or_unconfigured_" \
        "no_migration_window", st
    assert journal._status_generation_ok(st)


def _strip_anchored(d):
    derived, _ = journal._journal_key(KEY)
    spath = d / journal.STATE_NAME
    state = json.loads(spath.read_text())
    body = {k: v for k, v in state.items()
            if k not in ("mac", "key_id")}
    body["append_receipt_writes_anchored"] = 0
    body["append_receipt_head_hash"] = None
    doc = dict(body)
    doc["key_id"] = journal._key_id(derived)
    doc["mac"] = journal._state_mac(derived, body)
    spath.write_text(json.dumps(
        doc, indent=2, sort_keys=True) + "\n")
    for apath in [d / journal.ANCHOR_NAME] + [
            p for p in d.parent.iterdir()
            if "anchor" in p.name]:
        anchor = json.loads(apath.read_text())
        abody = {k: v for k, v in anchor.items()
                 if k not in ("mac", "key_id")}
        abody["append_receipt_writes_anchored"] = 0
        abody["append_receipt_head_hash"] = None
        adoc = dict(abody)
        adoc["key_id"] = journal._key_id(derived)
        adoc["mac"] = journal._anchor_mac(
            derived, abody)
        apath.write_text(json.dumps(
            adoc, indent=2, sort_keys=True) + "\n")


def test_breaker_anchored_zero_jump_blocks(
        tmp_path, monkeypatch):
    d, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    _strip_anchored(d)
    (rec,) = list(recdir.iterdir())
    _forge_receipt(rec, writes=999,
                   prev_receipt_hash="c" * 64)
    st = journal.anchor_status(d)
    assert st["blocked"] and "jump" in st["blocked"], st
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(d, [("a.json", b"v3")])


def test_breaker_migration_window_persisted(
        tmp_path, monkeypatch):
    d, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    _strip_anchored(d)
    st = journal.anchor_status(d)
    # Adoption in memory must not name the window
    # closed: persisted anchored is still 0.
    assert st["append_receipt_migration_window"] == \
        "pre_anchor_migration_receipt_rollback_" \
        "named_until_first_anchored_publish_" \
        "not_closed", st
    assert journal._status_generation_ok(st)
