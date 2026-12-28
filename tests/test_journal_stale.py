"""Stale-seq refusal policy + reader race narrowing:
require_current/max_seq_lag refuse stale, default
alarms, junk policy fail-closed, env veto named,
reader_read pinned to locked dir inode."""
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
PRE = {"anchor_seq": 2, "anchor_head": "a" * 64}
POST = {"publish_seq": 3, "publish_head": "b" * 64,
        "recover_seq": 2, "recover_head": "a" * 64}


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
    # Witness18: these fixtures are unkeyed; armed
    # gates earn unkeyed only under explicit opt-in.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_"
        "REQUIRE_GATES", "1")


def _chain_status(pub_seq=3, cur=9):
    # Build a genuine seen chain pub_head -> cur head.
    head = "b" * 64
    seen = []
    for seq in range(pub_seq + 1, cur + 1):
        digest = f"{seq:064d}"
        seen.append(digest)
        head = journal.head_chain_next(head, digest, seq)
    return _seal({"seq": cur, "head": head,
                  "seen_txids": seen})


def _seal(st):
    # Witness16: armed stale gates generation, so
    # fixtures carry a full sealed status shape
    # (recompute consistency, not authenticity).
    doc = {k: None for k in
           journal._STATUS_GENERATION_KEYS}
    doc.update({"alarms": [], "seen_txids": [],
                "seen_name_hashes": [],
                "pruned_segments": [],
                "status_generation_auth": (
                    "unkeyed_consistency_named_"
                    "not_authenticity"),
                "status_generation_window": (
                    "field_binding_consistency_"
                    "recompute_forgery_named_not_"
                    "authenticity")})
    doc.update(st)
    _gk = journal._gen_key_or_none()
    if _gk:
        doc["status_generation_auth"] = "hmac-sha256"
        doc["status_generation_window"] = (
            "hmac_key_holder_authenticity_"
            "unkeyed_recompute_forgery_named")
    doc["status_generation"] = \
        journal._status_generation_value(doc, _gk)
    return doc


def test_stale_default_alarms_require_refuses():
    st = _chain_status()
    alarms, refusal, info = \
        journal.anchor_record_seq_check(PRE, POST, st)
    assert refusal is None
    assert alarms == ["anchor_record_stale_seq"]
    assert info["seq_lag"] == 5
    assert info["stale_policy"] == "alarm"
    assert info["stale_policy_source"] == \
        "default_alarm"
    alarms, refusal, info = \
        journal.anchor_record_seq_check(
            PRE, POST, st, require_current=True)
    assert refusal and "stale seq" in refusal
    assert "seq_lag 5" in refusal
    assert alarms == ["anchor_record_stale_seq"]
    assert info["stale_policy"] == "require_current"
    assert info["stale_policy_source"] == "explicit"
    # max lag boundary: lag 5 passes at 5, refuses at 4.
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            PRE, POST, st, max_seq_lag=5)
    assert refusal is None
    assert info["stale_policy"] == "max_seq_lag_5"
    _a, refusal, _i = journal.anchor_record_seq_check(
        PRE, POST, st, max_seq_lag=4)
    assert refusal and "max_seq_lag_4" in refusal
    # Current under require passes (ancestry verified).
    alarms, refusal, info = \
        journal.anchor_record_seq_check(
            PRE, POST, _chain_status(cur=4),
            require_current=True)
    assert refusal is None and alarms == []
    assert info["seq_lag"] == 0
    assert info["anchor_seq_status"] == \
        "current_unauthenticated"


def test_stale_policy_env_and_veto(monkeypatch):
    st = _chain_status()
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT", "1")
    _a, refusal, info = \
        journal.anchor_record_seq_check(PRE, POST, st)
    assert refusal and "require_current" in refusal
    assert info["stale_policy_source"] == \
        "env_persistent"
    # Explicit False vetoes env, named, alarm remains.
    alarms, refusal, info = \
        journal.anchor_record_seq_check(
            PRE, POST, st, require_current=False)
    assert refusal is None
    assert alarms == ["anchor_record_stale_seq"]
    assert info["stale_policy_source"] == \
        "explicit_veto_env"
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG", "2")
    _a, refusal, info = \
        journal.anchor_record_seq_check(PRE, POST, st)
    assert refusal and "max_seq_lag_2" in refusal
    assert info["stale_policy_source"] == \
        "env_persistent"
    # Explicit lag wins over env lag.
    _a, refusal, _i = journal.anchor_record_seq_check(
        PRE, POST, st, max_seq_lag=9)
    assert refusal is None


def test_stale_policy_junk_fail_closed(monkeypatch):
    st = _chain_status()
    for kw in ({"require_current": "yes"},
               {"require_current": 1},
               {"max_seq_lag": -1},
               {"max_seq_lag": True},
               {"max_seq_lag": 1.5},
               {"max_seq_lag": "3"}):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                PRE, POST, st, **kw)
        assert refusal and "junk" in refusal, kw
        assert info["stale_policy"] == "junk"
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT", "yes")
    _a, refusal, _i = journal.anchor_record_seq_check(
        PRE, POST, st)
    assert refusal and "fail-closed" in refusal
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG", "-3")
    _a, refusal, _i = journal.anchor_record_seq_check(
        PRE, POST, st)
    assert refusal and "fail-closed" in refusal
    # Per-knob: require False does not swallow
    # junk env lag; lag False disarms it named.
    _a, refusal, _i = \
        journal.anchor_record_seq_check(
            PRE, POST, st, require_current=False)
    assert refusal and "fail-closed" in refusal
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            PRE, POST, st, require_current=False,
            max_seq_lag=False)
    assert refusal is None
    assert info["stale_policy"] == "alarm"
    assert info["stale_policy_source"] == \
        "explicit_veto_env"
def test_require_refuses_legacy_preonly_unknown():
    for pre, post, st, frag in (
            ({"anchor_mode": "x"}, {"alarms": []},
             _seal({"seq": 5, "head": "c" * 64}), "legacy"),
            (PRE, None, _seal({"seq": 5, "head": "c" * 64}),
             "pre-only"),
            # Witness16: unknown/missing status
            # under armed policy refuses on
            # generation (stronger than unknown).
            (PRE, POST, {},
             "generation")):
        alarms, refusal, _i = \
            journal.anchor_record_seq_check(
                pre, post, st, require_current=True)
        assert refusal and frag in refusal, frag
        # Default still alarms only.
        _a, refusal2, _i = \
            journal.anchor_record_seq_check(
                pre, post, st)
        assert refusal2 is None, frag


def test_require_refuses_ancestry_unverified():
    # Current seq but no seen ledger to chain.
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            PRE, POST, _seal({"seq": 4,
                                "head": "c" * 64}),
            require_current=True)
    assert refusal and "ancestry unverified" in refusal
    assert info["seq_lag"] == 0


def test_gate_stale_require_refuses_info_named(
        tmp_path, monkeypatch):
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR",
        "0")
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    old_v, old_s = out.read_bytes(), sidecar.read_bytes()
    ns["_write_verdict_with_basis"](out, _verdict())
    out.write_bytes(old_v)
    sidecar.write_bytes(old_s)
    # Historical read: alarm only, named lag/policy.
    info = {}
    ns["validate_gate_basis_sidecar"](
        out, anchor_info=info)
    assert info["anchor_seq_status"] == "stale_seq"
    assert info["seq_lag"] >= 1
    assert info["stale_policy"] == "alarm"
    # Require current: refuses, info still written.
    info = {}
    with pytest.raises(ValueError, match="stale seq"):
        ns["validate_gate_basis_sidecar"](
            out, anchor_info=info,
            require_current=True)
    assert info["stale_policy"] == "require_current"
    assert info["seq_lag"] >= 1
    # Junk policy refuses even before stale verdict.
    with pytest.raises(ValueError, match="junk"):
        ns["validate_gate_basis_sidecar"](
            out, require_current="yes")


def test_context_vertical_stale_require(
        tmp_path, monkeypatch):
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR",
        "0")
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
    with pytest.raises(ValueError, match="stale seq"):
        ns["load_context_maps"](
            path, require_current=True)
    # Vertical: stamp, supersede, replay old bundle
    # sidecar+record is complex; policy junk + current
    # require pass cover wiring here, stale refusal
    # shares the same seq check as gate/context.
    vns, _ = _extract("vertical_slice.py", {
        "_stamp_bundle", "_validate_stamped_bundle"})
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    _bundle(bundle)
    assert vns["_stamp_bundle"](bundle) is None
    assert vns["_validate_stamped_bundle"](
        bundle, require_current=True) is None
    refusal = vns["_validate_stamped_bundle"](
        bundle, require_current="yes")
    assert refusal and "junk" in refusal


def test_reader_read_pinned_inode(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        assert held
        assert journal.reader_read(
            held, "a.json") == b"v1"
        # Rename dir away, replace path with impostor:
        # pinned read still original bytes, recheck
        # refuses the replaced name.
        d.rename(tmp_path / "moved")
        d.mkdir()
        (d / "a.json").write_bytes(b"impostor")
        assert journal.reader_read(
            held, "a.json") == b"v1"
        assert "renamed/replaced" in \
            journal.reader_lock_recheck(held)
        # Rename back: same inode, recheck clean.
        (d / "a.json").unlink()
        d.rmdir()
        (tmp_path / "moved").rename(d)
        assert journal.reader_lock_recheck(
            held) is None
        assert journal.reader_read(
            held, "a.json") == b"v1"


def test_reader_read_junk_and_alias(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    (d / "link.json").symlink_to(d / "a.json")
    os.link(d / "a.json", d / "hard.json")
    with journal.reader_lock(d) as held:
        for bad in ("../a.json", "sub/a.json", "",
                    ".", "..", "a\\b", None, 3):
            with pytest.raises(
                    journal.PublishRefused):
                journal.reader_read(held, bad)
        with pytest.raises(
                (journal.PublishRefused, OSError)):
            journal.reader_read(held, "link.json")
        with pytest.raises(journal.PublishRefused):
            journal.reader_read(held, "hard.json")
        with pytest.raises(OSError):
            journal.reader_read(held, "missing.json")
    with pytest.raises(journal.PublishRefused):
        journal.reader_read(False, "a.json")


def test_reader_lock_legacy_swap_in_pinned_dir(
        tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        assert held.mode == "dir_and_legacy"
        assert journal.reader_lock_recheck(
            held) is None
        lock = d / ".publish-journal.lock"
        lock.rename(d / "lock.old")
        lock.write_bytes(b"")
        assert "replaced" in \
            journal.reader_lock_recheck(held)


def test_armed_lag_refuses_unmeasurable(monkeypatch):
    for pre, post, st in (
            ({"anchor_mode": "x"}, {"alarms": []},
             {"seq": 9, "head": "c" * 64}),
            (PRE, None, {"seq": 9, "head": "c" * 64}),
            (PRE, POST, {}),
            (PRE, POST, {"seq": 4,
                         "head": "c" * 64})):
        _a, refusal, _i = \
            journal.anchor_record_seq_check(
                pre, post, st, max_seq_lag=0)
        assert refusal, (pre, post)
    # Unicode-digit / respelled env lag refuses,
    # never crashes.
    for bad in ("\u00b2", "\u0665", "05x",
                "9" * 100):
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG", bad)
        _a, refusal, _i = \
            journal.anchor_record_seq_check(
                PRE, POST, _chain_status())
        assert refusal and "junk" in refusal, bad
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG")
    # Huge param lag is junk, not armed-in-name.
    _a, refusal, _i = journal.anchor_record_seq_check(
        PRE, POST, _chain_status(),
        max_seq_lag=10 ** 30)
    assert refusal and "junk" in refusal


def test_reader_read_fifo_refuses_not_blocks(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    os.mkfifo(d / "pipe.json")
    with journal.reader_lock(d) as held:
        with pytest.raises(journal.PublishRefused):
            journal.reader_read(held, "pipe.json")


def test_reader_status_recheck_mismatch(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        st = journal.anchor_status(d)
        assert journal.reader_status_recheck(
            held, st, d) is None
        forged = dict(st, seq=99)
        assert "generation unverified" in \
            journal.reader_status_recheck(
                held, forged, d)
