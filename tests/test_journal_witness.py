"""Witness migration sticky, home-shared downgrade,
schema-required fields, sandwich btime, pruned
non-boundary ancestry."""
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


def _keyed(monkeypatch):
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_KEY",
                       KEY.decode())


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


def test_pre_marker_migration_sticky_post_earns(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    parent = tmp_path / "parent"
    d = parent / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    heads = {}
    st = journal.anchor_status(d)
    heads[2] = st["head"]
    # First witness wiring after completions is
    # indistinguishable from pre-marker restore +
    # witness deletion: sticky migration seq.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR",
        str(tmp_path / "wit"))
    st = journal.anchor_status(d)
    assert st["witness_migration_at_seq"] == 2, st
    assert st["restore_scope"] == \
        "unverified_genesis_or_migration"
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    heads[3] = st["head"]
    assert st["restore_scope"] == \
        "witness_external_post_migration", st
    assert st["witness_migration_at_seq"] == 2
    journal.publish_files(d, [("a.json", b"v4")])
    st = journal.anchor_status(d)
    # Pre-migration record never earns external.
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 2,
            "publish_head": heads[2],
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True, authenticated=True,
        require_external_anchor=True)
    assert refusal and "restore scope" in refusal
    # Post-migration record earns.
    pre = {"anchor_seq": 2, "anchor_head": heads[2]}
    post = {"publish_seq": 3,
            "publish_head": heads[3],
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True, authenticated=True,
        require_external_anchor=True)
    assert refusal is None, refusal
    assert info["witness_migration_at_seq"] == 2


def test_home_shared_witness_downgrades(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    home = tmp_path / "home"
    d = home / "work" / "pub"
    d.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_WITNESS",
                       "1")
    monkeypatch.delenv("XDG_STATE_HOME",
                       raising=False)
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["restore_scope"] == \
        "witness_weak_unprotected", st
    assert "witness_home_shared" in st["alarms"]


def test_schema_required_fields_old_writer_refuses(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    state = json.loads(
        (d / ".publish-journal.state").read_text())
    assert state["schema"] == \
        "publish-journal-state/12"
    for field in ("witness_seen", "pruned_segments",
                  "witness_migration_at_seq"):
        assert field in state
    anchor = json.loads(
        (d / ".publish-journal.anchor").read_text())
    assert anchor["schema"] == \
        "publish-journal-anchor/10"
    assert "witness_migration_at_seq" in anchor
    # Dropping a required field (old-writer shape)
    # refuses instead of silently losing it.
    del state["witness_seen"]
    (d / ".publish-journal.state").write_text(
        json.dumps(state))
    st = journal.anchor_status(d)
    assert st["blocked"], st


def test_sandwich_rename_restore_timestamps_restored(
        tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        raw = journal.reader_read(held, "a.json")
        info = os.stat(d / "a.json")
        # Byte-identical recreate + restored times.
        (d / "a.json").unlink()
        (d / "a.json").write_bytes(raw)
        os.utime(d / "a.json",
                 ns=(info.st_atime_ns,
                     info.st_mtime_ns))
        refusal = journal.reader_verify_unchanged(
            held, [("a.json", raw)])
        assert refusal and "identity drift" in refusal


def test_pruned_non_boundary_ancestry(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    monkeypatch.setattr(journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "pub"
    d.mkdir()
    for i in range(20):
        journal.publish_files(
            d, [(f"f{i}.json", b"x")])
    st = journal.anchor_status(d)
    segs = st["pruned_segments"]
    assert segs and segs[0].get("heads"), segs
    # Merge the single-entry segments into one
    # multi-entry segment (the >64 merge shape) so a
    # non-boundary seq exists inside it.
    merged = {
        "upto_seq": segs[-1]["upto_seq"],
        "head": segs[-1]["head"],
        "count": sum(x["count"] for x in segs),
        "name_hashes": sorted({
            h for x in segs
            for h in (x["name_hashes"] or [])}),
        "heads": [h for x in segs
                  for h in x["heads"]],
        "entries": [e for x in segs
                    for e in x["entries"]],
        "commit": "0" * 64}
    segs = journal._recommit_segments([merged])
    st = _seal16(dict(st, pruned_segments=segs))
    seg = segs[0]
    assert len(seg["heads"]) == seg["count"]
    # A seq strictly inside the segment (not its
    # boundary) verifies ancestry via per-entry heads.
    mid = seg["upto_seq"] - 1
    assert mid >= 1
    head = seg["heads"][mid - 1] \
        if seg["count"] == seg["upto_seq"] else None
    if head is None:
        pytest.skip("segment does not start at 1")
    pre = {"anchor_seq": mid - 1,
           "anchor_head": "a" * 64}
    post = {"publish_seq": mid,
            "publish_head": head,
            "publish_name_hashes":
                journal.name_hashes(
                    [f"f{mid - 1}.json"])}
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post, st, require_current=True,
        keyed=True, authenticated=True,
        require_external_anchor=False)
    assert info["anchor_head_ancestry"] == \
        "verified_checkpoint_segment", info
    assert refusal is None, refusal
    # Tampered heads break the segment commit:
    # ancestry unverified, armed refuses.
    bad = dict(st)
    bad_segs = [dict(x) for x in segs]
    bad_segs[0]["heads"] = list(bad_segs[0]["heads"])
    bad_segs[0]["heads"][mid - 1] = "b" * 64
    bad["pruned_segments"] = bad_segs
    post_bad = dict(post, publish_head="b" * 64)
    _a, refusal, info = journal.anchor_record_seq_check(
        pre, post_bad, bad, require_current=True,
        keyed=True, authenticated=True,
        require_external_anchor=False)
    assert refusal, info


def test_external_anchor_does_not_launder_migration(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    d = tmp_path / "parent" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    head2 = journal.anchor_status(d)["head"]
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR",
        str(tmp_path / "wit"))
    journal.publish_files(d, [("a.json", b"v3")])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ANCHOR_PATH",
        str(tmp_path / "ext" / "anchor.json"))
    (tmp_path / "ext").mkdir()
    journal.publish_files(d, [("a.json", b"v4")])
    journal.publish_files(d, [("a.json", b"v5")])
    for _p in (tmp_path, tmp_path / "parent",
               tmp_path / "ext", tmp_path / "wit"):
        _p.chmod(0o755)
    st = journal.anchor_status(d)
    assert st["restore_scope"] == \
        "operator_configured_external_post_migration", st
    assert st["witness_migration_at_seq"] == 3
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 2, "publish_head": head2,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True, authenticated=True,
        require_external_anchor=True)
    assert refusal and "restore scope" in refusal


def test_home_shared_sticky_under_home_env_change(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    home = tmp_path / "home"
    d = home / "work" / "pub"
    d.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(
        "XDG_STATE_HOME", str(home / ".local" / "state"))
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_WITNESS", "1")
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["restore_scope"] == \
        "witness_weak_unprotected", st
    monkeypatch.setenv("HOME", str(tmp_path / "other"))
    st = journal.anchor_status(d)
    assert st["restore_scope"] == \
        "witness_weak_unprotected", st
    assert "witness_home_shared" in st["alarms"]


def test_legacy_state_fields_not_dressed_hmac(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    d = tmp_path / "parent" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    # Downgrade state to /4 keeping MAC: legacy MAC
    # body excludes seq/head/markers/segments, so
    # injected fields are unauthenticated naming.
    path = d / journal.STATE_NAME
    state = json.loads(path.read_text())
    state["schema"] = journal._STATE_V4_SCHEMA
    for k in ("witness_seen", "pruned_segments",
              "witness_migration_at_seq",
              "witness_home_shared_seen",
              "witness_loc_hash",
              "ancestor_placement_at_seq",
              "ancestor_placement_loc_hash",
              "ancestor_placement_weakened_at_seq",
              "bloom_repair_receipts",
              "bloom_repair_tombstones",
              "bloom_repair_tombstone_keys",
              "repair_epoch", "repair_epoch_anchor",
              "repair_chain_base",
              "repair_chain_base_count",
              "repair_chain_hashes",
              "repair_legacy_base_seen",
              "pre7_pruned_keys_seen", "repair_head", "repair_count",
              "append_witness_seen",
              "append_witness_migration_at_seq",
              "append_witness_loc_hash",
              "append_witness_checkpoint_entries",
              "append_witness_checkpoint_tail",
              "append_witness_domain",
              "append_witness_domain_at_seq",
                  "append_receipt_seen",
                  "append_receipt_at_seq",
                  "legacy_prefix_bound_entries",
                  "legacy_prefix_bound_hash",
                  "append_receipt_writes_anchored",
                  "append_receipt_head_hash"):
        state.pop(k, None)
    derived = journal._journal_key()[0]
    body = {k: state[k] for k in state
            if k not in ("mac", "key_id", "seq", "head",
                         "external_anchor_seen")}
    state["mac"] = journal._state_mac(derived, body)
    state["key_id"] = journal._key_id(derived)
    path.write_text(json.dumps(state))
    st = journal.anchor_status(d)
    assert st["state_auth"] != "hmac-sha256", st
    assert "legacy_fields_unauthenticated" in \
        st["state_auth"]
    assert st["restore_scope"] == \
        "unverified_genesis_or_migration", st
