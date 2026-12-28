"""Anchor record seq/head replay + auth returns:
byte-identical replay named stale, rollback refuses,
legacy seq alarms, validator returns carry auth info,
reader lock read-only/dir-only honesty."""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import publish_journal as journal  # noqa: E402
from test_journal_surfacing import (  # noqa: E402
    _bundle, _ctx_doc, _ctx_ns, _extract, _gate_ns,
    _verdict)

KEY = b"k" * 40


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in ("GS_PUBLISH_JOURNAL_KEY",
                 "GS_TERMINAL_IDENTITY_KEY",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND",
                 "GS_PUBLISH_JOURNAL_ALLOW_STALE",
                 "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK",
                 "GS_PUBLISH_JOURNAL_ANCHOR_PATH",
                 "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT",
                 "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG"):
        monkeypatch.delenv(name, raising=False)


def test_status_and_txid_carry_seq_head(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    st = journal.anchor_status(d)
    assert st["seq"] == 0 and st["head"] is None
    assert "genesis_unverified" in st["alarms"]
    tx = journal.publish_files(d, [("a.json", b"v1")])
    assert tx.seq == 1 and len(tx.head) == 64
    st = journal.anchor_status(d)
    assert st["seq"] == 1 and st["head"] == tx.head
    rec = journal.recover_publish(d)
    assert rec["anchor_seq"] == 1
    assert rec["anchor_head"] == tx.head


def test_seq_check_current_stale_rollback():
    pre = {"anchor_seq": 2, "anchor_head": "a" * 64}
    post = {"publish_seq": 3, "publish_head": "b" * 64,
            "recover_seq": 2,
            "recover_head": "a" * 64}
    alarms, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, {"seq": 4, "head": "c" * 64})
    assert refusal is None
    assert alarms == ["anchor_head_ancestry_unverified"]
    assert info["anchor_seq_status"] == \
        "current_unauthenticated_generation_unverified"
    alarms, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, {"seq": 9, "head": "c" * 64})
    assert refusal is None
    assert alarms == [
        "anchor_head_ancestry_unverified",
        "anchor_record_stale_seq"]
    assert info["anchor_seq_status"] == \
        "stale_seq_unauthenticated_generation_unverified"
    # State rolled back behind the record refuses.
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, {"seq": 2, "head": "a" * 64})
    assert refusal and "rollback" in refusal
    # Post without postbind in state refuses.
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, {"seq": 3, "head": "b" * 64})
    assert refusal and "postbind" in refusal
    # Head mismatch at equal seq refuses.
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, {"seq": 3, "head": "d" * 64})
    assert refusal and "head mismatch" in refusal
    # Incoherent publish seq refuses; junk refuses.
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, {"publish_seq": 2}, {"seq": 4})
    assert refusal
    _a, refusal, _i = journal.anchor_record_seq_check(
        {"anchor_seq": "2"}, post, {"seq": 4})
    assert refusal and "junk" in refusal
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, {"publish_seq": True}, {"seq": 4})
    assert refusal


def test_seq_check_legacy_alarms():
    alarms, refusal, info = \
        journal.anchor_record_seq_check(
            {"anchor_mode": "x"}, {"alarms": []},
            {"seq": 5, "head": "c" * 64})
    assert refusal is None
    assert alarms == ["anchor_seq_missing"]
    assert info["anchor_seq_status"] == "legacy_missing"


def test_gate_replay_stale_named_in_return(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    old_v, old_s = out.read_bytes(), sidecar.read_bytes()
    doc = json.loads(old_s)
    assert doc["publish_anchor_pre"]["anchor_seq"] == 0
    assert doc["publish_anchor_post"]["publish_seq"] == 1
    assert len(
        doc["publish_anchor_post"]["publish_head"]) == 64
    info = {}
    got = ns["validate_gate_basis_sidecar"](
        out, anchor_info=info)
    assert "anchor_validation" not in got
    assert info["anchor_seq_status"] == "current"
    assert info["anchor_auth_alarms"] == []
    # Newer publish supersedes, then byte-identical old
    # pair replayed over it: MAC still valid, current
    # anchor clean -- seq names it stale, in the return.
    ns["_write_verdict_with_basis"](out, _verdict())
    out.write_bytes(old_v)
    sidecar.write_bytes(old_s)
    capsys.readouterr()
    info = {}
    ns["validate_gate_basis_sidecar"](
        out, anchor_info=info)
    assert info["anchor_seq_status"] == "stale_seq"
    assert info["anchor_seq_alarms"] == [
        "anchor_record_stale_seq"]
    assert info["record_publish_seq"] == 1
    assert info["current_seq"] > 2
    assert "anchor_record_stale_seq" in \
        capsys.readouterr().err


def test_gate_unkeyed_auth_in_return(tmp_path):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    ns["_write_verdict_with_basis"](out, _verdict())
    info = {}
    ns["validate_gate_basis_sidecar"](
        out, anchor_info=info)
    assert info["anchor_auth_alarms"] == [
        "anchor_unauthenticated_no_key"]
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"


def test_context_auth_info_out_param(tmp_path):
    ns, _src, dims = _ctx_ns()
    path = tmp_path / "context_maps.json"
    res = ns["publish_context_maps"](path, _ctx_doc(dims))
    assert res["anchor_seq"] == 1
    assert res["anchor_auth"] == "unauthenticated_no_key"
    assert res["anchor_auth_alarms"] == [
        "anchor_unauthenticated_no_key"]
    info = {}
    doc = ns["load_context_maps"](path, anchor_info=info)
    assert doc == _ctx_doc(dims)
    assert info["anchor_auth_alarms"] == [
        "anchor_unauthenticated_no_key"]
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"
    assert info["reader_lock_mode"] == "dir_and_legacy"


def test_context_replay_stale_named(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _src, dims = _ctx_ns()
    path = tmp_path / "context_maps.json"
    ns["publish_context_maps"](path, _ctx_doc(dims))
    trace = tmp_path / "context_maps.json.anchor.json"
    old_m, old_t = path.read_bytes(), trace.read_bytes()
    ns["publish_context_maps"](path, _ctx_doc(dims))
    path.write_bytes(old_m)
    trace.write_bytes(old_t)
    info = {}
    assert ns["load_context_maps"](
        path, anchor_info=info)
    assert info["anchor_seq_status"] == "stale_seq"
    assert info["anchor_auth_alarms"] == []


def test_vertical_auth_info_out_param(tmp_path):
    ns, _ = _extract("vertical_slice.py", {
        "_stamp_bundle", "_validate_stamped_bundle"})
    _bundle(tmp_path)
    assert ns["_stamp_bundle"](tmp_path) is None
    sidecar = json.loads(
        (tmp_path / "row_basis.json").read_text())
    assert sidecar["publish_anchor_post"][
        "publish_seq"] >= 1
    info = {}
    assert ns["_validate_stamped_bundle"](
        tmp_path, anchor_info=info) is None
    assert info["anchor_auth_alarms"] == [
        "anchor_unauthenticated_no_key"]
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"


def test_reader_lock_readonly_existing_lock(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    lock = d / ".publish-journal.lock"
    assert lock.is_file()
    os.chmod(lock, 0o444)
    os.chmod(d, 0o555)
    try:
        with journal.reader_lock(d) as held:
            assert held
            assert held.mode == "dir_and_legacy"
            assert journal.reader_lock_recheck(
                held) is None
    finally:
        os.chmod(d, 0o755)
        os.chmod(lock, 0o644)


def test_reader_lock_dir_only_named_and_recheck(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    os.chmod(d, 0o555)
    try:
        with journal.reader_lock(d) as held:
            if os.geteuid() == 0:
                pytest.skip("root ignores dir mode")
            assert held
            assert held.mode == \
                "dir_only_no_legacy_lock"
            assert held.alarms == [
                "reader_lock_dir_only_no_legacy"]
            assert journal.reader_lock_recheck(
                held) is None
            # Legacy lock appearing mid-read refuses.
            os.chmod(d, 0o755)
            (d / ".publish-journal.lock").write_bytes(b"")
            assert "appeared" in \
                journal.reader_lock_recheck(held)
    finally:
        os.chmod(d, 0o755)


def test_reader_lock_rename_recheck(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        assert held
        d.rename(tmp_path / "moved")
        (tmp_path / "pub").mkdir()
        assert "renamed/replaced" in \
            journal.reader_lock_recheck(held)


def test_reader_lock_dir_only_simulated_ro(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    real_open = os.open

    def fake_open(path, flags, mode=0o777, **kw):
        if str(path).endswith(".publish-journal.lock") \
                and flags & os.O_CREAT:
            raise PermissionError(13, "read-only dir")
        return real_open(path, flags, mode, **kw)
    monkeypatch.setattr(journal.os, "open", fake_open)
    with journal.reader_lock(d) as held:
        assert held
        assert held.mode == "dir_only_no_legacy_lock"
        assert journal.reader_lock_recheck(held) is None
        (d / ".publish-journal.lock").write_bytes(b"")
        assert "appeared" in \
            journal.reader_lock_recheck(held)


def test_seq_check_fork_ancestry_refuses():
    pre = {"anchor_seq": 2, "anchor_head": "a" * 64}
    post = {"publish_seq": 3, "publish_head": "b" * 64,
            "recover_seq": 2, "recover_head": "a" * 64}
    # Forked state at publish+1, seen does not chain.
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, {"seq": 4, "head": "c" * 64,
                    "seen_txids": ["d" * 64] * 4})
    assert refusal and "ancestry" in refusal
    # Genuine chain verifies.
    digest = "e" * 64
    head = journal.head_chain_next("b" * 64, digest, 4)
    alarms, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, {"seq": 4, "head": head,
                        "seen_txids": [digest]},
            keyed=True, authenticated=True)
    assert refusal is None and alarms == []
    assert info["anchor_seq_status"] == "current_unauthenticated_generation_unverified"
    # Witness19: ancestry verified only against
    # unkeyed status names unauthenticated.
    assert info["anchor_head_ancestry"] == (
        "verified_against_status_not_"
        "keyed_generation_named")


def test_seq_check_junk_heads_and_ordering():
    pre = {"anchor_seq": 2, "anchor_head": "a" * 64}
    base = {"publish_seq": 3,
            "publish_head": "b" * 64,
            "recover_seq": 2,
            "recover_head": "a" * 64}
    for bad in ({**base, "recover_head": {"x": 1}},
                {**base, "publish_head": None},
                {**base, "publish_seq": 0},
                {**base, "recover_seq": 3},
                {**base, "recover_seq": None}):
        _a, refusal, _i = \
            journal.anchor_record_seq_check(
                pre, bad, {"seq": 4, "head": "c" * 64})
        assert refusal, bad
    # Mixed generations refuse.
    _a, refusal, _i = journal.anchor_record_seq_check(
        {"anchor_mode": "x"}, base,
        {"seq": 4, "head": "c" * 64})
    assert refusal and "mixed" in refusal
    # Legacy keyed refuses, unkeyed alarms.
    alarms, refusal, _i = \
        journal.anchor_record_seq_check(
            {"anchor_mode": "x"}, {"alarms": []},
            {"seq": 4}, keyed=True)
    assert refusal and "downgrade" in refusal
    assert alarms == ["anchor_seq_missing"]


def test_gate_legacy_sealed_keyed_refuses(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    doc = json.loads(sidecar.read_text())
    # Re-seal pre/post without seq (pre-upgrade shape),
    # MAC valid: keyed validator must refuse legacy.
    pre = {k: doc["publish_anchor_pre"][k] for k in
           ("anchor_mode", "alarms", "blocked")}
    vsha = journal.anchor_bind(
        "gate-verdict", out.name,
        journal._sha(out.read_bytes()),
        journal.dir_bind_token(tmp_path))
    doc["publish_anchor_pre"] = \
        journal.seal_anchor_record(
            pre, "gate-pre", vsha, key=KEY)
    post = {k: doc["publish_anchor_post"][k] for k in
            ("recover_anchor_mode",
             "publish_anchor_mode", "alarms")}
    doc["publish_anchor_post"] = \
        journal.seal_anchor_record(
            post, "gate-post", journal.anchor_bind(
                "gate-post-bind", vsha,
                doc["publish_anchor_pre"]), key=KEY)
    sidecar.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="seq|downgrade"):
        ns["validate_gate_basis_sidecar"](out)


def test_unkeyed_seq_forge_named_unauthenticated(
        tmp_path):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    old_v, old_s = out.read_bytes(), sidecar.read_bytes()
    ns["_write_verdict_with_basis"](out, _verdict())
    doc = json.loads(old_s)
    cur = journal.anchor_status(tmp_path)["seq"]
    doc["publish_anchor_post"]["publish_seq"] = cur - 1
    out.write_bytes(old_v)
    sidecar.write_text(json.dumps(doc))
    # Seq forge alone cannot chain publish_head to
    # current head over the seen ledger: refused.
    with pytest.raises(ValueError, match="ancestry"):
        ns["validate_gate_basis_sidecar"](out)
