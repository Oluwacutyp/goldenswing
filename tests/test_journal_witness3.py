"""Witness3: ancestor scope bound, Bloom probable,
sandwich second pass."""
import hashlib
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


def _keyed(monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())


def test_scope_bound_clean_and_weak(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    d = tmp_path / "parent" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["restore_scope_bound"] == \
        "none_parent_restore_unprotected", st
    assert st["pruned_bloom_fp_estimate"] is None
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR",
        str(tmp_path / "wit"))
    journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    assert st["restore_scope"] in (
        "witness_external",
        "witness_external_post_migration"), st
    # Clean scope still bounds at dir+parent only:
    # ancestor restore is named unprotected, never
    # dressed whole-tree.
    assert "ancestor_restore_unprotected" in \
        st["restore_scope_bound"], st
    assert st["restore_scope_bound"].startswith(
        "dir_and_parent_only"), st
    # Seq info carries the same bound.
    pre = {"anchor_seq": 0, "anchor_head": None}
    post = {"publish_seq": st["seq"],
            "publish_head": st["head"],
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True, authenticated=True)
    assert info["restore_scope_bound"] == \
        st["restore_scope_bound"], info


def test_scope_bound_unit():
    b = journal._restore_scope_bound
    assert b("operator_configured_external") == \
        "dir_and_parent_only_ancestor_" \
        "restore_unprotected"
    assert b("witness_external") == \
        "dir_and_parent_only_ancestor_" \
        "restore_unprotected"
    assert "post_migration" in b(
        "witness_external_post_migration")
    assert b("default_sibling_parent_restore_"
             "unprotected") == \
        "none_parent_restore_unprotected"
    assert b("unknown_unverified") == \
        "none_parent_restore_unprotected"
    assert b("unverified_genesis_or_migration") == \
        "unverified_no_restore_bound"
    assert b(None) == \
        "none_parent_restore_unprotected"


def _bloom_only_state(digest, count=5000):
    seg = {"upto_seq": count, "head": "a" * 64,
           "count": count, "name_hashes": None,
           "heads": None,
           "txid_bloom": journal._bloom_of(
               [{"txid_sha256": digest}]),
           "commit": "0" * 64}
    return {"seen": [], "pruned_segments": [seg]}


def test_bloom_probable_not_exact():
    digest = hashlib.sha256(b"tx").hexdigest()
    state = _bloom_only_state(digest)
    assert journal._txid_seen_detail(
        state, digest) == "bloom_probable"
    assert journal._txid_seen(state, digest) is True
    fp = journal._bloom_fp_estimate(state)
    assert fp is not None and 0 <= fp < 1
    saturated = _bloom_only_state(digest)
    saturated["pruned_segments"][0][
        "txid_bloom"] = "f" * (16384 // 4)
    assert journal._bloom_fp_estimate(
        saturated) > 0.99
    # Exact entries answer exact, FP estimate None.
    exact = {"seen": [{"txid_sha256": digest}],
             "pruned_segments": []}
    assert journal._txid_seen_detail(
        exact, digest) == "exact"
    assert journal._bloom_fp_estimate(exact) is None
    other = hashlib.sha256(b"other").hexdigest()
    assert journal._txid_seen_detail(
        {"seen": [], "pruned_segments": []},
        other) == "none"


def test_bloom_probable_record_refuses_named(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    seq_before = journal.anchor_status(d)["seq"]
    monkeypatch.setattr(
        journal, "_txid_seen_detail",
        lambda state, digest, seq=None: "bloom_probable")
    fd = os.open(str(d), os.O_RDONLY)
    try:
        derived, _ = journal._journal_key(KEY)
        with pytest.raises(
                journal.PublishRefused,
                match="txid_bloom_probable_replay"):
            journal._record_seen(
                d, "freshtxid123", derived, fd)
    finally:
        os.close(fd)
    monkeypatch.undo()
    _keyed(monkeypatch)
    # Seq did not advance on probable hit.
    assert journal.anchor_status(d)["seq"] == \
        seq_before
    # Prune path: status carries FP + bound fields.
    monkeypatch.setattr(journal, "_SEEN_HARD_CAP", 4)
    for i in range(10):
        journal.publish_files(
            d, [(f"f{i}.json", b"x")])
    st = journal.anchor_status(d)
    assert "pruned_bloom_fp_estimate" in st
    assert "restore_scope_bound" in st


def test_final_recheck_second_pass_clean(
        tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        raw = journal.reader_read(held, "a.json")
        assert journal.reader_verify_unchanged(
            held, [("a.json", raw)]) is None
        assert journal.reader_final_recheck(
            held) is None
        # Content swap same size after verify refuses.
        (d / "a.json").write_bytes(b"v2")
        refusal = journal.reader_final_recheck(held)
        assert refusal and "drift" in refusal


def test_nested_configured_anchor_weak(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    d = tmp_path / "parent" / "pub"
    d.mkdir(parents=True)
    nested = tmp_path / "parent" / "sub" / "anchor"
    nested.parent.mkdir(parents=True)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ANCHOR_PATH", str(nested))
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    st = journal.anchor_status(d)
    # Anchor nested under publish parent is restored
    # by parent restore: never clean external bound.
    assert st["restore_scope"] == \
        "configured_sibling_parent_restore_" \
        "unprotected", st
    assert st["restore_scope_bound"] == \
        "none_parent_restore_unprotected", st


def test_bloom_seq_proves_fp_and_entries_complete():
    digest = hashlib.sha256(b"tx2").hexdigest()
    state = _bloom_only_state(digest, count=3)
    state["pruned_segments"][0]["upto_seq"] = 3
    assert journal._txid_seen_detail(
        state, digest, seq=4) == "none"
    assert journal._txid_seen_detail(
        state, digest, seq=3) == "bloom_probable"
    # Entries-complete: bloom hit proven FP.
    other = hashlib.sha256(b"other2").hexdigest()
    seg = {"upto_seq": 1, "head": "a" * 64,
           "count": 1, "name_hashes": None,
           "heads": None,
           "entries": [{"txid_sha256": other,
                        "name_hashes": None}],
           "txid_bloom": journal._bloom_of(
               [{"txid_sha256": digest}]),
           "commit": "0" * 64}
    st2 = {"seen": [], "pruned_segments": [seg]}
    assert journal._txid_seen_detail(
        st2, digest) == "none"
    assert journal._txid_seen_detail(
        st2, other) == "exact"
