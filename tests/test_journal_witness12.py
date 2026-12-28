"""Witness12: per-dir receipt derivation, receipt
/2 chain (prev hash + writes, /1 migration),
legacy/pre7/identical windows in status+seq info."""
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
    return d, log, recdir


def test_receipt_dir_derivation_multi_dir(
        tmp_path, monkeypatch):
    d, _log, recdir = _setup(tmp_path, monkeypatch)
    other = tmp_path / "x" / "pub"
    other.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(other, [("a.json", b"w1")])
    journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(other, [("a.json", b"w2")])
    files = sorted(recdir.iterdir())
    assert len(files) == 2
    assert all(f.name.startswith("append-receipt-")
               for f in files)
    for pub in (d, other):
        st = journal.anchor_status(pub)
        assert st["append_receipt"] == \
            "configured_current_keyed", st
        assert st["append_receipt_writes"] >= 2
        assert len(st["append_receipt_chain"]) == 64
        assert st["legacy_loc"] == "no_legacy_prefix"
        assert st["identical_copy_window"]
        assert st["post_final_window"]


def test_receipt_chain_prev_and_writes(
        tmp_path, monkeypatch):
    d, _log, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    (rec,) = list(recdir.iterdir())
    first = rec.read_bytes()
    doc1 = json.loads(first)
    assert doc1["schema"].endswith("/2")
    assert doc1["writes"] >= 1
    assert len(doc1["prev_receipt_hash"]) == 64
    journal.publish_files(d, [("a.json", b"v2")])
    doc2 = json.loads(rec.read_bytes())
    assert doc2["writes"] > doc1["writes"]
    assert doc2["prev_receipt_hash"] not in (
        "0" * 64,
        hashlib.sha256(rec.read_bytes()).hexdigest())
    st = journal.anchor_status(d)
    assert st["append_receipt_writes"] == \
        doc2["writes"]


def test_receipt_v1_migration_and_gate(
        tmp_path, monkeypatch):
    d, _log, recdir = _setup(tmp_path, monkeypatch)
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
    # Genuine status earns: stamp is wiring seq.
    assert st["append_receipt_at_seq"] == 1
    st2 = st
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st2, keyed=True,
            authenticated=True)
    assert refusal is None, refusal
    assert info["append_receipt_writes"] >= 1
    assert info["identical_copy_window"]
    # Legacy /1-shaped status never earns.
    st3 = dict(st, append_receipt_writes=None,
               append_receipt_chain=
               "legacy_v1_migration_named")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st3, keyed=True,
        authenticated=True)
    assert refusal and "receipt" in refusal
    # Downgrade receipt file to /1 (strip chain
    # fields, re-MAC): status reads migration chain,
    # next write upgrades back to /2.
    (rec,) = list(recdir.iterdir())
    doc = json.loads(rec.read_bytes())
    derived, _ = journal._journal_key(KEY)
    body = {k: v for k, v in doc.items()
            if k not in ("mac", "key_id",
                         "prev_receipt_hash", "writes")}
    body["schema"] = \
        "publish-journal-append-receipt/1"
    doc1 = dict(body)
    doc1["key_id"] = journal._key_id(derived)
    doc1["mac"] = journal._receipt_mac(derived, body)
    rec.write_text(json.dumps(
        doc1, sort_keys=True,
        separators=(",", ":")) + "\n")
    st = journal.anchor_status(d)
    assert st["append_receipt_chain"] == \
        "legacy_v1_migration_named", st
    assert st["append_receipt_writes"] is None
    journal.publish_files(d, [("a.json", b"v4")])
    doc2 = json.loads(rec.read_bytes())
    assert doc2["schema"].endswith("/2")
    assert doc2["writes"] >= 2


def test_receipt_dir_identity_reset_blocks(
        tmp_path, monkeypatch):
    d, _log, _recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    # Delete state+anchors at same location: derived
    # receipt (same loc hash) still present, genesis
    # must block, not orphan silently.
    for p in list(d.iterdir()):
        if p.name.startswith(".publish"):
            p.unlink()
    for p in list(d.parent.iterdir()):
        if "anchor" in p.name:
            p.unlink()
    st = journal.anchor_status(d)
    assert st["blocked"], st


def test_receipt_shared_writable_named(
        tmp_path, monkeypatch):
    d, _log, recdir = _setup(tmp_path, monkeypatch)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    os.chmod(recdir, 0o777)
    st = journal.anchor_status(d)
    assert st["append_receipt"] == \
        "configured_current_keyed_shared_" \
        "writable_named", st
