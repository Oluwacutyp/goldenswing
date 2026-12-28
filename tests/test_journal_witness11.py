"""Witness11: whole-log checkpoint (final-entry
truncation blocks), entry/3 legacy-prefix binding,
append receipt mirror (coordinated restore+truncate
blocks unless receipt restored too), require-receipt
gate, pre7 rotation-due surfacing."""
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


def _setup(tmp_path, monkeypatch, receipt=False):
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    log = tmp_path / "b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(APPEND_ENV, str(log))
    rec = None
    if receipt:
        rec = tmp_path / "c" / "receipt.json"
        rec.parent.mkdir(parents=True)
        os.chmod(rec.parent, 0o700)
        monkeypatch.setenv(RECEIPT_ENV, str(rec))
    return d, log, rec


def test_final_entry_truncation_blocks(
        tmp_path, monkeypatch):
    d, log, _ = _setup(tmp_path, monkeypatch)
    for v in (b"v1", b"v2", b"v3"):
        journal.publish_files(d, [("a.json", v)])
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_current_keyed"
    # Whole-log checkpoint incl. final entry.
    assert st["append_witness_checkpoint_entries"] \
        == len(log.read_bytes().splitlines())
    assert st["append_receipt"] == \
        "unconfigured_named_owed"
    assert st["pre7_rotation_due"] is False
    lines = log.read_bytes().split(b"\n")
    log.write_bytes(b"\n".join(lines[:-2]) + b"\n")
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_blocked" and st["blocked"]
    assert "checkpoint" in st["blocked"]
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(d, [("a.json", b"v4")])


def test_receipt_coordinated_restore_blocks(
        tmp_path, monkeypatch):
    d, log, rec = _setup(tmp_path, monkeypatch,
                         receipt=True)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    snap = {p.name: p.read_bytes()
            for p in d.iterdir()
            if p.name.startswith(".publish")}
    ext = {p: p.read_bytes()
           for p in d.parent.iterdir()
           if "anchor" in p.name}
    log_snap = log.read_bytes()
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    assert st["append_receipt"] == \
        "configured_current_keyed", st
    assert st["append_receipt_at_seq"] == 1
    assert st["append_receipt_domain"].startswith(
        "disclosure_")
    # Coordinated restore state+anchors+log, receipt
    # not restored: blocks naming receipt.
    for name, raw in snap.items():
        (d / name).write_bytes(raw)
    for path, raw in ext.items():
        path.write_bytes(raw)
    log.write_bytes(log_snap)
    st = journal.anchor_status(d)
    assert st["blocked"], st
    assert "receipt" in st["blocked"]
    with pytest.raises(journal.PublishRefused,
                       match="receipt|append"):
        journal.publish_files(d, [("a.json", b"v4")])


def test_receipt_require_gate_and_junk(
        tmp_path, monkeypatch):
    d, _log, _rec = _setup(tmp_path, monkeypatch,
                           receipt=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx2 = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx2.seq,
            "publish_head": tx2.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    monkeypatch.setenv(REQUIRE_REC_ENV, "junk")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True, authenticated=True)
    assert refusal and ("RECEIPT" in refusal or
            "generation" in refusal)
    monkeypatch.setenv(REQUIRE_REC_ENV, "1")
    # Genuine status earns post-stamp (stamp=1).
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None, refusal
    assert info["append_receipt"] == \
        "configured_current_keyed"
    # Record at/before stamp refuses.
    st2 = dict(st, append_receipt_at_seq=3)
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st2, keyed=True,
        authenticated=True)
    assert refusal and ("receipt" in refusal or
            "generation" in refusal)
    st2 = dict(st, append_receipt_at_seq=1)
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st2, keyed=True,
        authenticated=True)
    assert refusal is None, refusal
    # Unconfigured receipt never earns.
    st3 = dict(st, append_receipt=
               "unconfigured_named_owed",
               append_receipt_at_seq=1)
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st3, keyed=True,
        authenticated=True)
    assert refusal and ("receipt" in refusal or
            "generation" in refusal)


def test_legacy_prefix_entry3_binding(
        tmp_path, monkeypatch):
    d, log, _ = _setup(tmp_path, monkeypatch)
    derived, _ = journal._journal_key(KEY)
    body = {"schema":
            "publish-journal-append-witness/1",
            "dir_id_hash": "a" * 64, "seq": 1,
            "head": "b" * 64, "repair_epoch": 0,
            "repair_count": 0,
            "repair_head": "c" * 64,
            "prev": "0" * 64, "at": 1,
            "auth": "hmac-sha256"}
    doc = dict(body)
    doc["key_id"] = journal._key_id(derived)
    doc["mac"] = journal._append_entry_mac(
        derived, body)
    log.write_text(json.dumps(
        doc, sort_keys=True,
        separators=(",", ":")) + "\n")
    os.chmod(log, 0o600)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    entries = journal._parse_append_entries(
        log.read_bytes(), derived)
    assert entries[1]["schema"].endswith("/3")
    assert entries[-1]["legacy_prefix_entries"] == 1
    assert entries[-1]["legacy_prefix_hash"]
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_current_keyed", st
    # Truncate legacy prefix: blocked, never heals.
    lines = log.read_bytes().split(b"\n")
    log.write_bytes(b"\n".join(lines[1:]))
    st = journal.anchor_status(d)
    assert st["blocked"], st


def test_receipt_foreign_and_missing_migration(
        tmp_path, monkeypatch):
    d, _log, rec = _setup(tmp_path, monkeypatch,
                          receipt=True)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    # Missing receipt after seen: sticky marker
    # blocks (deletion bypass closed, breaker 11).
    _saved = rec.read_bytes()
    rec.unlink()
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_blocked", st
    assert "receipt" in st["blocked"]
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(d, [("a.json", b"v3")])
    # Operator restores the receipt itself.
    rec.write_bytes(_saved)
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    assert st["append_receipt"] == \
        "configured_current_keyed", st
    # Foreign receipt (other dir) blocks.
    other = tmp_path / "x" / "pub"
    other.mkdir(parents=True)
    rec2 = tmp_path / "y" / "receipt.json"
    rec2.parent.mkdir(parents=True)
    os.chmod(rec2.parent, 0o700)
    monkeypatch.setenv(RECEIPT_ENV, str(rec2))
    journal.publish_files(other, [("a.json", b"w1")])
    monkeypatch.setenv(RECEIPT_ENV, str(rec))
    rec.write_bytes(rec2.read_bytes())
    st = journal.anchor_status(d)
    assert st["blocked"], st
    assert "receipt" in st["blocked"]



def test_receipt_unconfigure_after_seen_blocks(
        tmp_path, monkeypatch):
    d, _log, _rec = _setup(tmp_path, monkeypatch,
                           receipt=True)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    st = journal.anchor_status(d)
    assert st["append_witness_checkpoint_exact"] \
        is True
    assert st["append_witness_log_entries"] == \
        st["append_witness_checkpoint_entries"]
    monkeypatch.delenv(RECEIPT_ENV)
    st = journal.anchor_status(d)
    assert st["append_witness"] == \
        "configured_blocked", st
