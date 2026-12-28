"""Witness2: default-sibling alarm, segment entries
exact lag + pruned replay, home repair, sandwich
final recheck."""
import hashlib
import json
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


def test_default_sibling_alarm_named(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    d = tmp_path / "parent" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["restore_scope"] == \
        "default_sibling_parent_restore_unprotected"
    assert "default_sibling_parent_restore_" \
        "unprotected" in st["alarms"], st
    # Witness configured: alarm segment gone.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR",
        str(tmp_path / "wit"))
    journal.publish_files(d, [("a.json", b"v2")])
    st = journal.anchor_status(d)
    assert "default_sibling_parent_restore_" \
        "unprotected" not in st["alarms"], st


def test_configured_sibling_alarm_named(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    d = tmp_path / "parent" / "pub"
    d.mkdir(parents=True)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ANCHOR_PATH",
        str(tmp_path / "parent" / "anchor.json"))
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["restore_scope"] == \
        "configured_sibling_parent_restore_" \
        "unprotected", st
    assert "configured_sibling_parent_restore_" \
        "unprotected" in st["alarms"], st


def test_segment_entries_replay_and_exact_lag(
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
    assert segs and all(
        type(s.get("entries")) is list
        and len(s["entries"]) == s["count"]
        for s in segs), segs
    # Pruned txids still in replay ledger.
    state = journal._load_state(
        d, journal._journal_key()[0])
    txids = journal._seen_txids(state)
    assert len(txids) == 20, len(txids)
    assert segs[0]["entries"][0]["txid_sha256"] \
        in txids
    # Entries chain to heads; forged txid breaks it.
    prev = 0
    for s in segs:
        assert journal._segment_chain_ok(s, prev)
        prev = s["upto_seq"]
    # Exact stream lag: record at seq 2 (f1), all
    # intervening publishes touched other names, so
    # stream lag 0 despite pruned segments (union
    # would false-stale).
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
    segs2 = journal._recommit_segments([merged])
    st2 = _seal16(dict(st, pruned_segments=segs2))
    head2 = merged["heads"][1]
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 2, "publish_head": head2,
            "publish_name_hashes":
                journal.name_hashes(["f1.json"])}
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st2, require_current=True,
            keyed=True, authenticated=True,
            require_external_anchor=False)
    assert info.get("stream_seq_lag") == 0, info
    assert refusal is None, refusal


def test_home_repair_relocation_post_migration(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    home = tmp_path / "home"
    d = home / "work" / "pub"
    d.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(
        "XDG_STATE_HOME",
        str(home / ".local" / "state"))
    monkeypatch.setenv("GS_PUBLISH_JOURNAL_WITNESS", "1")
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    assert st["restore_scope"] == \
        "witness_weak_unprotected", st
    # Relocate witness out of home (operator copy),
    # explicit repair env: sticky clears, migration
    # stamp at current seq, pre-repair never earns.
    wit_old = home / ".local" / "state" / \
        "goldenswing-publish-witness"
    wit_new = tmp_path / "wit-new"
    shutil.copytree(wit_old, wit_new)
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_WITNESS")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR", str(wit_new))
    # Without repair env sticky still downgrades.
    st = journal.anchor_status(d)
    assert st["restore_scope"] in (
        "witness_weak_unprotected",
        "unverified_genesis_or_migration"), st
    assert "witness_home_shared" in st["alarms"]
    # Bare 1 names available, never clears.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_HOME_REPAIR", "1")
    journal.publish_files(d, [("a.json", b"v2")])
    st = journal.anchor_status(d)
    assert "witness_home_shared" in st["alarms"], st
    _st = json.loads(
        (d / journal.STATE_NAME).read_text())
    _derived, _ = journal._journal_key(KEY)
    _old_loc = _st["witness_loc_hash"]
    _wit_file = next(wit_new.rglob("*.anchor"))
    _new_loc = hashlib.sha256(
        str(_wit_file).encode()).hexdigest()
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_HOME_REPAIR",
        journal.witness_home_repair_token(
            _derived, _st["dir_id"], _old_loc,
            _new_loc, _st["seq"], _st["head"],
            _st.get("repair_head"),
            _st.get("repair_count") or 0))
    journal.publish_files(d, [("a.json", b"v2b")])
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_WITNESS_HOME_REPAIR")
    journal.publish_files(d, [("a.json", b"v3")])
    st = journal.anchor_status(d)
    assert "witness_home_shared" not in st["alarms"], st
    assert st["restore_scope"] == \
        "witness_external_post_migration", st
    assert st["witness_migration_at_seq"] >= 1


def test_sandwich_final_recheck_swap_after_verify(
        tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        raw = journal.reader_read(held, "a.json")
        assert journal.reader_verify_unchanged(
            held, [("a.json", raw)]) is None
        assert journal.reader_final_recheck(held) \
            is None
        # Swap after verify: final recheck refuses.
        (d / "a.json").unlink()
        (d / "a.json").write_bytes(raw)
        refusal = journal.reader_final_recheck(held)
        assert refusal and "drift" in refusal


def test_segment_pub_plus1_overlap_not_laundered(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    monkeypatch.setattr(journal, "_SEEN_HARD_CAP", 8)
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(
        d, [("a.json", b"1"), ("a.side", b"1")])
    head1 = journal.anchor_status(d)["head"]
    journal.publish_files(d, [("a.json", b"2")])
    for i in range(18):
        journal.publish_files(
            d, [(f"f{i}.json", b"x")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 0, "anchor_head": None}
    post = {"publish_seq": 1, "publish_head": head1,
            "publish_name_hashes":
                journal.name_hashes(
                    ["a.json", "a.side"])}
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, require_current=True,
            keyed=True, authenticated=True,
            require_external_anchor=False)
    assert info.get("stream_seq_lag", 0) >= 1, info
    assert refusal, info


def test_armed_weak_scope_refuses(
        tmp_path, monkeypatch):
    _keyed(monkeypatch)
    d = tmp_path / "parent" / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    head1 = journal.anchor_status(d)["head"]
    journal.publish_files(d, [("b.json", b"v2")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 0, "anchor_head": None}
    post = {"publish_seq": 1,
            "publish_head": head1,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, require_current=True,
            keyed=True, authenticated=True)
    assert refusal and "restore scope" in refusal
    # Explicit named disarm earns, alarmed.
    alarms, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, require_current=True,
            keyed=True, authenticated=True,
            require_external_anchor=False)
    assert refusal is None, refusal
    assert info.get(
        "restore_scope_disarmed_explicit") is True
