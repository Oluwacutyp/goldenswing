"""Witness13: receipt writes/head anchored in
state/12+anchor/10; rollback/fork/downgrade block,
skip-current, genuine /1 + /11//9 migration,
fabricated-status gate consistency."""
import hashlib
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


def _setup(tmp_path, monkeypatch, receipt=True):
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    log = tmp_path / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log))
    recdir = tmp_path / "c" / "receipts"
    recdir.mkdir(parents=True)
    os.chmod(recdir, 0o700)
    if receipt:
        monkeypatch.setenv(RECEIPT_ENV,
                           str(recdir) + "/")
    return d, log, recdir


def _rec(recdir):
    (rec,) = list(recdir.iterdir())
    return rec


def test_receipt_rollback_blocks(tmp_path,
                                 monkeypatch):
    d, _log, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    rec = _rec(recdir)
    early = rec.read_bytes()
    journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    assert st["append_receipt"] == \
        "configured_current_keyed", st
    assert st["append_receipt_writes_anchored"] == \
        st["append_receipt_writes"]
    assert st["append_receipt_head_hash"] == \
        st["append_receipt_chain"]
    assert st["receipt_rollback_window"]
    assert st["identical_copy_window"]
    assert st["post_final_window"]
    assert st["legacy_loc"] == "no_legacy_prefix"
    # Receipt-only rollback to genuine earlier
    # receipt: anchored writes refuse.
    rec.write_bytes(early)
    st = journal.anchor_status(d)
    assert st["blocked"] and "rolled back" in \
        st["blocked"], st
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(d, [("a.json", b"v4")])


def test_receipt_fork_equal_writes_blocks(
        tmp_path, monkeypatch):
    d, _log, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    rec = _rec(recdir)
    doc = json.loads(rec.read_bytes())
    derived, _ = journal._journal_key(KEY)
    body = {k: v for k, v in doc.items()
            if k not in ("mac", "key_id")}
    body["at"] = body["at"] + 7
    fork = dict(body)
    fork["key_id"] = journal._key_id(derived)
    fork["mac"] = journal._receipt_mac(derived, body)
    rec.write_text(json.dumps(
        fork, sort_keys=True,
        separators=(",", ":")) + "\n")
    st = journal.anchor_status(d)
    assert st["blocked"] and "rolled back" in \
        st["blocked"], st


def test_anchored_persisted_skip_current(
        tmp_path, monkeypatch):
    d, _log, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    rec = _rec(recdir)
    w1 = json.loads(rec.read_bytes())["writes"]
    journal.publish_files(d, [("a.json", b"v2")])
    w2 = json.loads(rec.read_bytes())["writes"]
    # One publish = one receipt write (final
    # rewrite skips current receipt).
    assert w2 == w1 + 1, (w1, w2)
    state = json.loads(
        (d / journal.STATE_NAME).read_text())
    assert state["schema"].endswith("/12")
    assert state["append_receipt_writes_anchored"] \
        == w2
    assert state["append_receipt_head_hash"] == \
        hashlib.sha256(rec.read_bytes()).hexdigest()
    anchor = json.loads(
        (d / journal.ANCHOR_NAME).read_text())
    assert anchor["schema"].endswith("/10")
    assert anchor["append_receipt_writes_anchored"] \
        == w2


def test_genuine_v1_migration_upgrades(
        tmp_path, monkeypatch):
    d, log, recdir = _setup(tmp_path, monkeypatch,
                            receipt=False)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    st = journal.anchor_status(d)
    # Hand-place a genuine /1 receipt (anchored=0:
    # pre-witness13 wiring), then enable receipt.
    derived, _ = journal._journal_key(KEY)
    state = json.loads(
        (d / journal.STATE_NAME).read_text())
    lines = log.read_bytes()[:-1].split(b"\n")
    rec = recdir / ("append-receipt-"
                    + journal._append_dir_loc_hash(d)[:32]
                    + ".json")
    body = {
        "schema": "publish-journal-append-receipt/1",
        "dir_id_hash": journal._append_dir_hash(
            state["dir_id"]),
        "dir_loc_hash":
            journal._append_dir_loc_hash(d),
        "log_loc_hash": journal._append_loc_hash(log),
        "entries": len(lines),
        "tail": hashlib.sha256(lines[-1]).hexdigest(),
        "seq": state["seq"], "head": state["head"],
        "domain": journal._append_domain(d, rec),
        "at": 1700000000, "auth": "hmac-sha256"}
    doc = dict(body)
    doc["key_id"] = journal._key_id(derived)
    doc["mac"] = journal._receipt_mac(derived, body)
    rec.write_text(json.dumps(
        doc, sort_keys=True,
        separators=(",", ":")) + "\n")
    monkeypatch.setenv(RECEIPT_ENV, str(recdir) + "/")
    st = journal.anchor_status(d)
    assert st["append_receipt_chain"] == \
        "legacy_v1_migration_named", st
    journal.publish_files(d, [("a.json", b"v3")])
    doc2 = json.loads(rec.read_bytes())
    assert doc2["schema"].endswith("/2")
    st = journal.anchor_status(d)
    assert st["append_receipt_writes_anchored"] == \
        doc2["writes"]


def test_fabricated_status_gate(tmp_path,
                                monkeypatch):
    d, _log, _recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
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
    assert info["append_receipt_writes_anchored"] >= 1
    assert info["receipt_rollback_window"]
    for bad in (
            dict(st, append_receipt_writes=1),
            dict(st, append_receipt_head_hash="b" * 64),
            dict(st, append_receipt_writes_anchored=0),
            dict(st, receipt_rollback_window=None)):
        _a, refusal, _i = \
            journal.anchor_record_seq_check(
                pre, post, bad, keyed=True,
                authenticated=True)
        assert refusal and ("receipt" in refusal or
            "generation" in refusal), bad


def test_state11_anchor9_migration(tmp_path,
                                   monkeypatch):
    d, _log, _recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    derived, _ = journal._journal_key(KEY)
    # Downgrade state+anchors to /11//9 shapes
    # (strip anchored fields, re-MAC): genuine
    # pre-witness13 docs must upgrade clean.
    spath = d / journal.STATE_NAME
    state = json.loads(spath.read_text())
    body = {k: v for k, v in state.items()
            if k not in ("mac", "key_id",
                         "append_receipt_writes_"
                         "anchored",
                         "append_receipt_head_hash")}
    body["schema"] = "publish-journal-state/11"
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
                 if k not in (
                     "mac", "key_id",
                     "append_receipt_writes_anchored",
                     "append_receipt_head_hash")}
        abody["schema"] = "publish-journal-anchor/9"
        adoc = dict(abody)
        adoc["key_id"] = journal._key_id(derived)
        adoc["mac"] = journal._anchor_mac(
            derived, abody)
        apath.write_text(json.dumps(
            adoc, indent=2, sort_keys=True) + "\n")
    st = journal.anchor_status(d)
    assert not st["blocked"], st
    journal.publish_files(d, [("a.json", b"v3")])
    state = json.loads(spath.read_text())
    assert state["schema"].endswith("/12")
    assert state["append_receipt_writes_anchored"] >= 1


def test_breaker_fabricated_and_prev_fork(
        tmp_path, monkeypatch):
    d, _log, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    assert st["append_receipt_anchored_lag"] == 0
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    monkeypatch.setenv(REQUIRE_REC_ENV, "1")
    for bad in (
            dict(st, append_receipt_writes=999),
            dict(st, append_receipt_domain=
                 "disclosure_whatever"),
            dict(st, append_receipt_domain=
                 "unconfigured_named_owed"),
            dict(st, append_receipt_anchored_lag=2)):
        _a, refusal, _i = \
            journal.anchor_record_seq_check(
                pre, post, bad, keyed=True,
                authenticated=True)
        assert refusal and ("receipt" in refusal or
            "generation" in refusal), bad
    monkeypatch.delenv(REQUIRE_REC_ENV)
    # Diff-1 prev-hash fork: writes+1, prev junk.
    rec = _rec(recdir)
    doc = json.loads(rec.read_bytes())
    derived, _ = journal._journal_key(KEY)
    body = {k: v for k, v in doc.items()
            if k not in ("mac", "key_id")}
    body["writes"] = doc["writes"] + 1
    body["prev_receipt_hash"] = "c" * 64
    fork = dict(body)
    fork["key_id"] = journal._key_id(derived)
    fork["mac"] = journal._receipt_mac(derived, body)
    rec.write_text(json.dumps(
        fork, sort_keys=True,
        separators=(",", ":")) + "\n")
    st = journal.anchor_status(d)
    assert st["blocked"] and "fork" in st["blocked"], st


def test_breaker_stale_domain_heals(tmp_path,
                                    monkeypatch):
    d, _log, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    rec = _rec(recdir)
    doc = json.loads(rec.read_bytes())
    derived, _ = journal._journal_key(KEY)
    body = {k: v for k, v in doc.items()
            if k not in ("mac", "key_id")}
    body["domain"] = \
        "disclosure_same_domain_as_log_named_not_proof"
    stale = dict(body)
    stale["key_id"] = journal._key_id(derived)
    stale["mac"] = journal._receipt_mac(derived, body)
    rec.write_text(json.dumps(
        stale, sort_keys=True,
        separators=(",", ":")) + "\n")
    # Anchored head mismatch at equal writes blocks
    # (stale-domain rewrite is a fork vs anchor).
    st = journal.anchor_status(d)
    assert st["blocked"], st
