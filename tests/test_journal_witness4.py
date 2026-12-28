"""Witness4: ancestor placement enforcement,
Bloom probable repair, final status recheck."""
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


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())


def _reseal(st):
    # Witness15: edited status must reseal the
    # generation (witness17: HMAC when keyed).
    st["status_generation"] = \
        journal._status_generation_value(
            st, journal._gen_key_or_none()
            if st.get("status_generation_auth")
            == "hmac-sha256" else None)
    return st

def _witness_pub(tmp_path, monkeypatch):
    d = tmp_path / "parent" / "pub"
    d.mkdir(parents=True)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR",
        str(tmp_path / "wit"))
    for v in (b"v1", b"v2", b"v3"):
        journal.publish_files(d, [("a.json", v)])
    return d


def test_ancestor_disclosure_only_refuses_required(
        tmp_path, monkeypatch):
    d = _witness_pub(tmp_path, monkeypatch)
    st = journal.anchor_status(d)
    assert st["restore_scope"] in (
        "witness_external",
        "witness_external_post_migration"), st
    # Same-tree witness: bound disclosure-only.
    assert st["restore_ancestor_placement"] == \
        "disclosure_only_same_tree", st
    pre = {"anchor_seq": 0, "anchor_head": None}
    post = {"publish_seq": st["seq"],
            "publish_head": st["head"],
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True,
            require_ancestor_bound=True)
    assert refusal and "ancestor placement" in refusal
    assert info["require_ancestor_bound"] is True
    # Junk param/env refuse fail-closed.
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, require_ancestor_bound="yes")
    assert refusal and "junk" in refusal
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_ANCESTOR_BOUND",
        "junk")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st)
    assert refusal and "junk" in refusal


def test_ancestor_earned_root_and_hmac_gate(
        tmp_path, monkeypatch):
    d = _witness_pub(tmp_path, monkeypatch)
    # Root-separated same-device / non-regular /
    # non-agreeing candidate earns nothing.
    monkeypatch.setattr(
        journal, "_witness_path",
        lambda directory, dir_id: (
            Path("/dev/null"), "witness_configured_env"))
    assert journal._ancestor_placement(
        d, "witness_external",
        state={"dir_id": "0" * 32, "seq": 3,
               "head": "a" * 64}) == \
        "disclosure_only_same_tree"
    monkeypatch.undo()
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR",
        str(tmp_path / "wit"))
    st = journal.anchor_status(d)
    st["restore_ancestor_placement"] = \
        "earned_separate_mount_domain"
    st["ancestor_placement_at_seq"] = 0
    st["ancestor_placement_attestation"] = (
        "operator_attested_labels_not_"
        "restore_domain_proof")
    _reseal(st)
    pre = {"anchor_seq": 0, "anchor_head": None}
    post = {"publish_seq": st["seq"] - 1,
            "publish_head": "a" * 64,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    # Earned + HMAC: no ancestor refusal.
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True,
        require_ancestor_bound=True)
    assert not refusal or \
        "ancestor" not in refusal, refusal
    # Earned but unauthenticated: never dressed.
    st2 = _reseal(dict(st,
                       state_auth="unauthenticated"))
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st2, keyed=True,
        authenticated=True,
        require_ancestor_bound=True)
    assert refusal and "unauthenticated" in refusal
    # Forged placement value sanitized to unverified.
    st3 = _reseal(dict(
        st, restore_ancestor_placement="earned"))
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st3, require_ancestor_bound=True)
    assert info["restore_ancestor_placement"] == \
        "unverified"
    assert refusal and "ancestor" in refusal


def _crash_journal(d, writes):
    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, writes, _crash_hook=hook, key=KEY)
    return json.loads(
        (d / journal.JOURNAL_NAME).read_text())


def test_probable_repair_all_old(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"old")])
    doc = _crash_journal(d, [("a.json", b"new")])
    digest = journal._txid_hash(doc["txid"])
    monkeypatch.setattr(
        journal, "_txid_seen_detail",
        lambda state, dg, seq=None:
            "bloom_probable" if dg == digest else "none")
    # No repair env: probable brick, journal kept.
    with pytest.raises(journal.PublishRefused,
                       match="bloom_probable"):
        journal.recover_publish(d, key=KEY)
    assert (d / journal.JOURNAL_NAME).exists()
    # Bare txid hash env: still brick (not a token).
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR",
        digest)
    with pytest.raises(journal.PublishRefused,
                       match="bloom_probable"):
        journal.recover_publish(d, key=KEY)
    # HMAC token bound dir/txid/seq/head + MAC
    # journal: repair retires.
    _st = json.loads(
        (d / journal.STATE_NAME).read_text())
    _derived, _ = journal._journal_key(KEY)
    _token = journal.bloom_probable_repair_token(
        _derived, _st["dir_id"], digest,
        doc.get("seq"), _st["seq"], _st["head"],
        _st.get("repair_head"),
        _st.get("repair_count") or 0)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR",
        _token)
    out = journal.recover_publish(d, key=KEY)
    assert out["action"] in (
        "rolled_back", "rolled_forward"), out
    assert "bloom_probable_repair" in \
        out["anchor_mode"] or \
        "bloom_probable_repair" in out["auth_mode"], out
    assert not (d / journal.JOURNAL_NAME).exists()


def test_probable_repair_junk_and_no_key():
    digest = hashlib.sha256(b"x").hexdigest()
    state = {"dir_id": "0" * 32, "seq": 3,
             "head": "a" * 64}
    assert journal._bloom_probable_repair_ok(
        digest, b"k", journal_seq=2,
        state=state) is False
    os.environ[
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR"] = \
        "junk"
    try:
        with pytest.raises(journal.PublishRefused,
                           match="junk"):
            journal._bloom_probable_repair_ok(
                digest, b"k", journal_seq=2,
                state=state)
        token = journal.bloom_probable_repair_token(
            b"k", state["dir_id"], digest, 2, 3,
            state["head"])
        os.environ[
            "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR"] \
            = token
        # No key / wrong seq / bare hash: never repair.
        assert journal._bloom_probable_repair_ok(
            digest, None, journal_seq=2,
            state=state) is False
        assert journal._bloom_probable_repair_ok(
            digest, b"k", journal_seq=9,
            state=state) is False
        assert journal._bloom_probable_repair_ok(
            digest, b"k", journal_seq=2,
            state=state) is True
    finally:
        os.environ.pop(
            "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR",
            None)


def test_probable_repair_mixed_refuses(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(
        d, [("a.json", b"old-a"), ("b.json", b"old-b")])
    doc = _crash_journal(
        d, [("a.json", b"new-a"), ("b.json", b"new-b")])
    # Mixed targets: a new, b old.
    (d / "a.json").write_bytes(b"new-a")
    digest = journal._txid_hash(doc["txid"])
    monkeypatch.setattr(
        journal, "_txid_seen_detail",
        lambda state, dg, seq=None:
            "bloom_probable" if dg == digest else "none")
    _st = json.loads(
        (d / journal.STATE_NAME).read_text())
    _derived, _ = journal._journal_key(KEY)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR",
        journal.bloom_probable_repair_token(
            _derived, _st["dir_id"], digest,
            doc.get("seq"), _st["seq"], _st["head"],
            _st.get("repair_head"),
            _st.get("repair_count") or 0))
    with pytest.raises(journal.PublishRefused,
                       match="mixed"):
        journal.recover_publish(d, key=KEY)
    assert (d / journal.JOURNAL_NAME).exists()
    assert (d / "b.json").read_bytes() == b"old-b"


def test_final_recheck_status_drift(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        raw = journal.reader_read(held, "a.json")
        st = journal.anchor_status_at(held, d)
        assert journal.reader_final_recheck(
            held, st, d) is None
        # Pair junk refuses.
        assert journal.reader_final_recheck(
            held, st, None)
        # Status drift during sandwich refuses final.
        (d / journal.STATE_NAME).write_bytes(b"junk")
        refusal = journal.reader_final_recheck(
            held, st, d)
        assert refusal and "status" in refusal
        assert raw == b"v1"
