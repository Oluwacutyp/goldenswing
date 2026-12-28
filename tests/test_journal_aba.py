"""Stream-scoped freshness, pinned status, restore
scope, sandwich re-read: shared-dir unrelated publish
does not stale, overlapping does; whole-restore scope
named/gated; raw-writer mutation refuses."""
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
    _ctx_doc, _ctx_ns, _gate_ns, _verdict)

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


def _seal16(st):
    # Witness16: armed stale gates generation;
    # reseal edited/minimal status fixtures.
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
        journal._status_generation_value(
            doc, journal._gen_key_or_none()
            if doc.get("status_generation_auth")
            == "hmac-sha256" else None)
    return doc


def test_stream_lag_unrelated_vs_overlapping(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    tx = journal.publish_files(
        d, [("a.json", b"v1"), ("a.side", b"s1")])
    assert tx.name_hashes == journal.name_hashes(
        ["a.json", "a.side"])
    post_tx = journal.publish_files(d, [("a.side", b"s2")])
    pre = {"anchor_seq": 0, "anchor_head": None}
    # publish head from status at seq2 chain: use
    # status seen to reconstruct via seq check on
    # genuine status after unrelated publishes.
    journal.publish_files(d, [("other.json", b"x")])
    journal.publish_files(d, [("third.json", b"y")])
    st = journal.anchor_status(d)
    assert st["seen_name_hashes"][-1] == \
        journal.name_hashes(["third.json"])
    assert st["restore_scope"] == \
        "default_sibling_parent_restore_unprotected"
    assert st["status_generation"]
    # Record for seq1 publish: head unknown here, so
    # ancestry unverified would refuse armed; build
    # record from a fresh dir instead below.
    assert post_tx.seq == 2


def test_gate_shared_dir_unrelated_stays_current(
        tmp_path, monkeypatch):
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR",
        "0")  # explicit scope disarm, stream subject
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    ns["_write_verdict_with_basis"](out, _verdict())
    # Unrelated publishes in same directory.
    journal.publish_files(
        tmp_path, [("unrelated.json", b"x")])
    journal.publish_files(
        tmp_path, [("another.json", b"y")])
    info = {}
    ns["validate_gate_basis_sidecar"](
        out, anchor_info=info, require_current=True)
    assert info["anchor_seq_status"] == "current"
    assert info["stream_seq_lag"] == 0
    assert info["seq_lag"] >= 2
    assert info["lag_basis"] == "stream_names"
    assert info["restore_scope"].startswith(
        "default_sibling")
    # Overlapping republish + replay old pair: stale.
    sidecar = Path(str(out) + ".basis.json")
    old_v, old_s = out.read_bytes(), sidecar.read_bytes()
    ns["_write_verdict_with_basis"](out, _verdict())
    out.write_bytes(old_v)
    sidecar.write_bytes(old_s)
    info = {}
    with pytest.raises(ValueError, match="stale seq"):
        ns["validate_gate_basis_sidecar"](
            out, anchor_info=info, require_current=True)
    assert info["stream_seq_lag"] >= 1


def test_context_shared_dir_unrelated_current(
        tmp_path, monkeypatch):
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR",
        "0")
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _src, dims = _ctx_ns()
    path = tmp_path / "context_maps.json"
    ns["publish_context_maps"](path, _ctx_doc(dims))
    journal.publish_files(
        tmp_path, [("unrelated.json", b"x")])
    info = {}
    assert ns["load_context_maps"](
        path, anchor_info=info, require_current=True)
    assert info["stream_seq_lag"] == 0
    assert info["anchor_seq_status"] == "current"


def test_require_external_anchor_scope_gate(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 0, "anchor_head": None}
    post = {"publish_seq": 1,
            "publish_head": st["head"],
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    # cur seq1 == publish seq: postbind absent refusal
    # comes later; external gate fires first.
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st, require_external_anchor=True)
    assert refusal and "restore scope" in refusal
    assert info["require_external_anchor"] is True
    # Junk env fail-closed; explicit False vetoes.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR",
        "yes")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st)
    assert refusal and "fail-closed" in refusal
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st, require_external_anchor=False)
    assert "restore scope" not in (refusal or "")
    assert info["require_external_anchor"] is False
    # Scope naming never dresses default sibling.
    assert journal._restore_scope(
        "external_anchored[hmac]+external_configured") \
        == "operator_configured_external"
    assert journal._restore_scope(None) == \
        "unknown_unverified"
    assert journal._restore_scope(
        "in_dir_anchored+external_optout_in_dir_only") \
        == "in_dir_only_restore_unprotected"


def test_pinned_status_aba_and_generation(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        st = journal.anchor_status_at(held, d)
        assert st["seq"] == 1 and not st["blocked"]
        assert journal.reader_status_recheck(
            held, st, d) is None
        # Path ABA: impostor dir at path, pinned
        # status still original generation.
        d.rename(tmp_path / "moved")
        d.mkdir()
        (d / "a.json").write_bytes(b"evil")
        st2 = journal.anchor_status_at(held, d)
        # Pinned status refuses the ABA name rather
        # than laundering impostor/original status.
        assert st2["blocked"] and \
            "moved/aliased" in st2["blocked"]
        assert journal.reader_status_recheck(
            held, st, d) is not None
        assert "renamed/replaced" in \
            journal.reader_lock_recheck(held)
    # Unheld pinned status refuses, never path-reads.
    bad = journal.anchor_status_at(False, d)
    assert bad["blocked"] and \
        "refusing path read" in bad["blocked"]


def test_sandwich_raw_writer_mutation(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        raw = journal.reader_read(held, "a.json")
        assert journal.reader_verify_unchanged(
            held, [("a.json", raw)]) is None
        # Raw writer, no flock, in-place mutation.
        (d / "a.json").write_bytes(b"v2-raw")
        refusal = journal.reader_verify_unchanged(
            held, [("a.json", raw)])
        assert refusal and "raw writer" in refusal
        # Junk pairs refuse named.
        assert journal.reader_verify_unchanged(
            held, "junk")
        assert journal.reader_verify_unchanged(
            held, [("a.json", "notbytes")])


def test_name_hashes_junk_and_legacy_basis(tmp_path):
    for bad in ([], ["a/b"], [""], "a.json", [3]):
        with pytest.raises(journal.PublishRefused):
            journal.name_hashes(bad)
    # Legacy post without name hashes: directory basis.
    head = "b" * 64
    seen = []
    for seq in range(4, 7):
        digest = f"{seq:064d}"
        seen.append(digest)
        head = journal.head_chain_next(head, digest, seq)
    st = {"seq": 6, "head": head, "seen_txids": seen}
    pre = {"anchor_seq": 2, "anchor_head": "a" * 64}
    post = {"publish_seq": 3, "publish_head": "b" * 64}
    alarms, refusal, info = \
        journal.anchor_record_seq_check(pre, post, st)
    assert refusal is None
    assert info["lag_basis"] == \
        "directory_global_legacy_names"
    assert info["stream_seq_lag"] is None
    assert "anchor_record_stale_seq" in alarms
    # Junk name hashes refuse.
    post2 = dict(post, publish_name_hashes=["zz"])
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post2, st)
    assert refusal and "name_hashes junk" in refusal


def test_postbind_exclusion_not_laundered():
    # Overlapping republish at pub+1 (full name set)
    # counts stale; sidecar-only postbind does not.
    rec = journal.name_hashes(["a.json", "a.side"])
    for first, want_lag in (
            (journal.name_hashes(["a.side"]), 0),
            (rec, 1),
            (journal.name_hashes(["a.json"]), 1)):
        head = "b" * 64
        digest = f"{4:064d}"
        head = journal.head_chain_next(head, digest, 4)
        st = _seal16({"seq": 4, "head": head,
              "seen_txids": [digest],
              "seen_name_hashes": [first]})
        pre = {"anchor_seq": 2,
               "anchor_head": "a" * 64}
        post = {"publish_seq": 3,
                "publish_head": "b" * 64,
                "publish_name_hashes": rec,
                "publish_postbind_name_hash":
                    journal._sha(b"a.side")}
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, st, require_current=True)
        assert info["stream_seq_lag"] == want_lag
        assert (refusal is None) == (want_lag == 0)


def test_breaker_unauth_env_veto_and_weak_scope(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    ns["_write_verdict_with_basis"](out, _verdict())
    # Strip state MAC; env override must not launder
    # through the reader (explicit veto).
    import json as _json
    state = tmp_path / ".publish-journal.state"
    doc = _json.loads(state.read_text())
    doc.pop("mac", None)
    doc.pop("key_id", None)
    state.write_text(_json.dumps(doc))
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED", "1")
    with pytest.raises(ValueError):
        ns["validate_gate_basis_sidecar"](
            out, require_current=True)
    # Weak configured scope never dressed operator.
    for mode in (
            "external_anchored[x]+external_configured"
            "_env_shared_parent",
            "external_heal_forward_ancestry_verified"
            "[x]+external_configured_env",
            "external_unanchored+external_configured_env",
            "external_anchored[x]+external_configured"
            "_env+allow_rollback_env_armed"):
        assert journal._restore_scope(mode) != \
            "operator_configured_external", mode
    assert journal._restore_scope(
        "in_dir_anchored[hmac-sha256]+external_"
        "anchored[hmac-sha256]+external_configured_env") \
        == "operator_configured_external"
    # Ledger bind: record names != ledger at pub seq.
    rec = journal.name_hashes(["a.json", "a.side"])
    head = journal.head_chain_next(
        "b" * 64, f"{4:064d}", 4)
    st = _seal16({"seq": 4, "head": head,
          "seen_txids": [f"{3:064d}", f"{4:064d}"],
          "seen_name_hashes": [
              journal.name_hashes(["never.json"]),
              journal.name_hashes(["a.side"])]})
    _a, refusal, _i = journal.anchor_record_seq_check(
        {"anchor_seq": 2, "anchor_head": "a" * 64},
        {"publish_seq": 3, "publish_head": "b" * 64,
         "publish_name_hashes": rec,
         "publish_postbind_name_hash":
             journal._sha(b"a.side")},
        st, require_current=True)
    assert refusal and "seen ledger" in refusal
    # Minor hardening.
    assert journal.reader_status_recheck(
        False, None, tmp_path)
    assert journal.reader_verify_unchanged(
        False, [])
