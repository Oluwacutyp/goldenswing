"""Witness anchor, prune checkpoints, sandwich
identity, unkeyed armed earning refusal."""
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


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)
    # Witness18: these fixtures are unkeyed; armed
    # gates earn unkeyed only under explicit opt-in.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_"
        "REQUIRE_GATES", "1")


def test_witness_catches_dir_parent_restore(
        tmp_path, monkeypatch):
    parent = tmp_path / "parent"
    d = parent / "pub"
    d.mkdir(parents=True)
    witness = tmp_path / "witness"
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR", str(witness))
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["restore_scope"] == "witness_external", st
    assert list(witness.glob("witness-*.anchor"))
    snap = tmp_path / "snap"
    shutil.copytree(parent, snap)
    journal.publish_files(d, [("a.json", b"v2")])
    # Whole dir+parent restore; witness survives.
    shutil.rmtree(parent)
    shutil.copytree(snap, parent)
    st = journal.anchor_status(d)
    assert st["blocked"], st
    assert "witness" in st["blocked"] or \
        "rollback" in st["blocked"] or \
        "binding" in st["blocked"]


def test_witness_weak_and_missing_named(
        tmp_path, monkeypatch):
    parent = tmp_path / "parent"
    d = parent / "pub"
    d.mkdir(parents=True)
    # Inside parent: refused, never dressed.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR",
        str(parent / "wit"))
    with pytest.raises(journal.PublishRefused,
                       match="inside publish parent"):
        journal.publish_files(d, [("a.json", b"v1")])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR", "relative")
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(d, [("a.json", b"v1")])
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_WITNESS",
                       "junk")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR")
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(d, [("a.json", b"v1")])
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_WITNESS")
    witness = tmp_path / "witness"
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR", str(witness))
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    journal.publish_files(d, [("a.json", b"v1")])
    assert journal.anchor_status(d)[
        "restore_scope"] == "witness_external"
    # Deleted after marker: blocked.
    for f in witness.glob("witness-*.anchor"):
        f.unlink()
    st = journal.anchor_status(d)
    assert st["blocked"] and "witness" in st["blocked"]
    # Missing-after-marker publish refuses; override
    # heals witness, then unconfigured downgrades.
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("a.json", b"v2")],
                          allow_rollback=True)
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR")
    st = journal.anchor_status(d)
    assert st["restore_scope"] == \
        "witness_unconfigured_unprotected", st
    assert "witness_unconfigured_after_seen" in \
        st["alarms"]


def test_sandwich_byte_identical_restore_identity(
        tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        raw = journal.reader_read(held, "a.json")
        assert journal.reader_verify_unchanged(
            held, [("a.json", raw)]) is None
        # Mutate then restore byte-identical in place.
        (d / "a.json").write_bytes(b"evil")
        (d / "a.json").write_bytes(raw)
        refusal = journal.reader_verify_unchanged(
            held, [("a.json", raw)])
        assert refusal and "identity drift" in refusal
        # Unknown identity refuses.
        assert "identity unknown" in \
            journal.reader_verify_unchanged(
                held, [("never.json", b"x")])


def _record_at(d, name="a.json"):
    st = journal.anchor_status(d)
    pre = {"anchor_seq": st["seq"] - 2,
           "anchor_head": "a" * 64}
    post = {"publish_seq": st["seq"] - 1,
            "publish_head": None,
            "publish_name_hashes":
                journal.name_hashes([name])}
    # publish_head: chain backwards is impossible;
    # use status seen to verify via genuine publish
    # below instead.
    return pre, post, st


def test_unkeyed_armed_never_earns_current(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    tx1 = journal.publish_files(
        d, [("a.json", b"v1"), ("a.side", b"s0")])
    st1 = journal.anchor_status(d)
    journal.publish_files(d, [("a.side", b"s")])
    journal.publish_files(d, [("other.json", b"x")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 0, "anchor_head": None}
    post = {"publish_seq": 1,
            "publish_head": st1["head"],
            "publish_name_hashes":
                journal.name_hashes(
                    ["a.json", "a.side"]),
            "publish_postbind_name_hash":
                journal._sha(b"a.side")}
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st, require_current=True,
        require_external_anchor=False)
    assert info["stream_seq_lag"] == 0
    assert refusal and "unauthenticated" in refusal
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st, require_current=True,
        keyed=True,
        authenticated=True,
        require_external_anchor=False)
    assert refusal is None
    # Witness19: opt-in earns the gate, never clean
    # naming over unkeyed generation.
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st)
    assert refusal is None
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"
    assert tx1.seq == 1


def test_prune_checkpoint_stream_and_ancestry(
        tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "pub"
    d.mkdir()
    for i in range(20):
        journal.publish_files(
            d, [(f"f{i}.json", b"x")])
    st = journal.anchor_status(d)
    segs = st["pruned_segments"]
    assert segs, st
    seg = segs[0]
    upto = seg["upto_seq"]
    assert seg["head"]
    pre = {"anchor_seq": upto - 1,
           "anchor_head": "a" * 64}
    post = {"publish_seq": upto,
            "publish_head": seg["head"],
            "publish_name_hashes":
                journal.name_hashes(
                    [f"f{upto - 1}.json"])}
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st, require_current=True,
        keyed=True,
        authenticated=True,
        require_external_anchor=False)
    assert info["anchor_head_ancestry"] == \
        "verified_checkpoint_segment", info
    assert info["stream_seq_lag"] == 0, info
    assert refusal is None, refusal
    # Overlapping republish after prune: stale.
    journal.publish_files(
        d, [(f"f{upto - 1}.json", b"y")])
    st = journal.anchor_status(d)
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st, require_current=True,
        keyed=True,
        authenticated=True,
        require_external_anchor=False)
    assert info["stream_seq_lag"] >= 1
    assert refusal and "stale" in refusal
