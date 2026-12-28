"""Witness6: searchable tombstones + capacity,
parent-block/statfs geometry, dir-pinned sandwich."""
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


def test_schema7_anchor5_attestation_named(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    st = json.loads((d / journal.STATE_NAME).read_text())
    an = json.loads((d / journal.ANCHOR_NAME).read_text())
    assert st["schema"] == "publish-journal-state/12"
    assert an["schema"] == "publish-journal-anchor/10"
    assert st["bloom_repair_tombstone_keys"] == []
    assert an["bloom_repair_tombstone_keys"] == []
    status = journal.anchor_status(d)
    assert status["ancestor_placement_attestation"] \
        == "none_or_disclosure_only"
    # Junk searchable keys refuse, never earn.
    st["bloom_repair_tombstone_keys"] = ["junk"]
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    assert journal.anchor_status(d)["blocked"]


def test_pruned_receipt_already_receipted_retires(
        tmp_path, monkeypatch):
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"old")])

    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, [("a.json", b"new")], _crash_hook=hook)
    doc = json.loads(
        (d / journal.JOURNAL_NAME).read_text())
    digest = journal._txid_hash(doc["txid"])
    # Receipt pruned from the 64-list; only the
    # searchable tombstone key remains.
    st = json.loads((d / journal.STATE_NAME).read_text())
    st["bloom_repair_receipts"] = []
    st["bloom_repair_tombstone_keys"] = [
        journal._repair_tombstone_key(
            st["dir_id"], "bloom_probable", digest,
            doc.get("seq"))]
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    monkeypatch.setattr(
        journal, "_txid_seen_detail",
        lambda state, dg, seq=None:
            "bloom_probable" if dg == digest else "none")
    out = journal.recover_publish(d)
    assert "already_receipted" in out["anchor_mode"] \
        or "already_receipted" in out["auth_mode"]
    assert not (d / journal.JOURNAL_NAME).exists()


def test_repair_capacity_refuses_not_drops():
    receipt = {"action": "bloom_probable",
               "txid_sha256": "a" * 64,
               "journal_seq": 1, "state_seq": 1,
               "state_head": "b" * 64, "at": 0,
               "token_hash": "c" * 64}
    state = {"dir_id": "0" * 32, "repair_count": 320,
             "repair_head": "d" * 64,
             "bloom_repair_receipts": [],
             "bloom_repair_tombstones": [],
             "bloom_repair_tombstone_keys": []}
    with pytest.raises(journal.PublishRefused,
                       match="capacity"):
        journal._append_repair_receipt(state, receipt)
    with pytest.raises(journal.PublishRefused,
                       match="capacity"):
        journal._cap_refuse(list(range(321)), 320)


def _geometry(monkeypatch, parents, magic,
              labels=("domain-publish-1",
                      "domain-anchor-2"), pub=None):
    _pub_dev = os.stat(pub).st_dev
    _cand_dev = os.stat("/dev/null").st_dev
    _pub_mm = f"{os.major(_pub_dev)}:{os.minor(_pub_dev)}"
    _cand_mm = \
        f"{os.major(_cand_dev)}:{os.minor(_cand_dev)}"
    parents = {_pub_mm: parents.get("pub"),
               _cand_mm: parents.get("cand")}
    monkeypatch.setattr(
        journal, "_mount_info",
        lambda p: ("ext4", "/dev/sdb1", "/dev", "3",
                   _cand_mm, "/")
        if str(p).startswith("/dev") else
        ("ext4", "/dev/sda1", "/", "2", _pub_mm, "/"))
    monkeypatch.setattr(
        journal, "_block_parent_ids",
        lambda mm: parents.get(mm))
    monkeypatch.setattr(
        journal, "_statfs_magic", lambda p: magic)
    monkeypatch.setattr(
        journal, "_disk_serial_hash",
        lambda parents: None)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_"
        "UNAVAILABLE_ATTESTED", "1")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_DOMAIN_PUBLISH",
        labels[0])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_DOMAIN_ANCHOR",
        labels[1])


def test_geometry_parent_statfs_label_gates(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    cand = Path("/dev/null")
    # Disjoint parents + matching magic + structured
    # labels: earned (attestation still named).
    _geometry(monkeypatch,
              {"pub": {"8:0"}, "cand": {"8:16"}},
              0xEF53, pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert earned, domain
    # Same-disk partitions, distinct labels: disclosure.
    _geometry(monkeypatch,
              {"pub": {"8:0"}, "cand": {"8:0"}},
              0xEF53, pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned and "same_parent" in domain
    # Unverified parent: fail closed.
    _geometry(monkeypatch, {"pub": {"8:0"}}, 0xEF53, pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned and "unverified" in domain
    # Fake /proc fstype vs statfs magic: disclosure.
    _geometry(monkeypatch,
              {"pub": {"8:0"}, "cand": {"8:16"}},
              0x01021994, pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned and "statfs_magic" in domain
    # Trivial/casefold-equal labels: disclosure.
    _geometry(monkeypatch,
              {"pub": {"8:0"}, "cand": {"8:16"}},
              0xEF53, labels=("Domain-One", "domain-one"),
              pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned and "attestation" in domain


def test_reader_dir_identity_pin(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        raw = journal.reader_read(held, "a.json")
        st = journal.anchor_status_at(held, d)
        assert journal.reader_final_recheck(
            held, st, d) is None
        # Create inside pinned dir during validation:
        # dir identity drifts even though a.json and
        # status bytes are untouched.
        (d / "unrelated.txt").write_bytes(b"x")
        refusal = journal.reader_final_recheck(
            held, st, d)
        assert refusal and "directory identity" in \
            refusal
        assert raw == b"v1"


def test_forged_anchor_keys_not_unioned(
        tmp_path, monkeypatch):
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    _st = json.loads(
        (d / journal.STATE_NAME).read_text())
    forged = journal._repair_tombstone_key(
        _st["dir_id"], "bloom_probable", "e" * 64, 1)
    for path in [d / journal.ANCHOR_NAME] + \
            list(tmp_path.glob(".*.anchor")):
        doc = json.loads(path.read_text())
        doc["bloom_repair_tombstone_keys"] = [forged]
        doc["repair_count"] = 99
        doc["repair_chain_base_count"] = 99
        path.write_text(json.dumps(doc))
    journal.publish_files(d, [("a.json", b"v2")])
    st = json.loads((d / journal.STATE_NAME).read_text())
    assert forged not in \
        st["bloom_repair_tombstone_keys"]
    assert st["repair_count"] != 99


def test_legacy6_migration_preserves_stamp(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    derived, _ = journal._journal_key(KEY)
    stamp_loc = "f" * 64
    # Rewrite as genuine /6 state + /4 anchor (MAC'd
    # without searchable keys), stamp present.
    st = json.loads((d / journal.STATE_NAME).read_text())
    st["schema"] = "publish-journal-state/6"
    st.pop("bloom_repair_tombstone_keys")
    for _k in ("repair_epoch", "repair_epoch_anchor",
               "repair_chain_base",
               "repair_chain_base_count",
               "repair_chain_hashes",
               "repair_legacy_base_seen",
               "pre7_pruned_keys_seen",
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
        st.pop(_k)
    st["ancestor_placement_at_seq"] = 1
    st["ancestor_placement_loc_hash"] = stamp_loc
    body = {k: v for k, v in st.items()
            if k not in ("mac", "key_id")}
    st["mac"] = journal._state_mac(derived, body)
    st["key_id"] = journal._key_id(derived)
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    an = json.loads((d / journal.ANCHOR_NAME).read_text())
    an["schema"] = "publish-journal-anchor/4"
    an.pop("bloom_repair_tombstone_keys")
    for _k in ("repair_epoch", "repair_epoch_anchor",
               "repair_chain_base",
               "repair_chain_base_count",
               "repair_chain_hashes",
               "repair_legacy_base_seen",
               "pre7_pruned_keys_seen",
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
        an.pop(_k)
    an["ancestor_placement_at_seq"] = 1
    an["ancestor_placement_loc_hash"] = stamp_loc
    body = {k: v for k, v in an.items()
            if k not in ("mac", "key_id")}
    an["mac"] = journal._anchor_mac(derived, body)
    an["key_id"] = journal._key_id(derived)
    (d / journal.ANCHOR_NAME).write_text(json.dumps(an))
    for sib in tmp_path.glob(".*.anchor"):
        sib.write_text(json.dumps(an))
    journal.publish_files(d, [("a.json", b"v2")])
    st2 = json.loads(
        (d / journal.STATE_NAME).read_text())
    assert st2["schema"] == "publish-journal-state/12"
    assert st2["ancestor_placement_at_seq"] == 1
    assert st2["ancestor_placement_loc_hash"] == \
        stamp_loc
    assert st2["bloom_repair_tombstone_keys"] == []


def test_genuine_repair_copy_back_retires(
        tmp_path, monkeypatch):
    # Breaker P0: crash after receipt write, before
    # unlink -- identical journal copy back at
    # seq<=state must retire, not brick.
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"old")])

    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, [("a.json", b"new")], _crash_hook=hook)
    doc = json.loads(
        (d / journal.JOURNAL_NAME).read_text())
    saved = (d / journal.JOURNAL_NAME).read_bytes()
    digest = journal._txid_hash(doc["txid"])
    monkeypatch.setattr(
        journal, "_txid_seen_detail",
        lambda state, dg, seq=None:
            "bloom_probable" if dg == digest
            else "none")
    st = json.loads(
        (d / journal.STATE_NAME).read_text())
    derived, _ = journal._journal_key(KEY)
    token = journal.bloom_probable_repair_token(
        derived, st["dir_id"], digest, doc["seq"],
        st["seq"], st["head"],
        st.get("repair_head"),
        st.get("repair_count") or 0)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR",
        token)
    journal.recover_publish(d, key=KEY)
    assert not (d / journal.JOURNAL_NAME).exists()
    # Identical copy back, token now consumed.
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR")
    (d / journal.JOURNAL_NAME).write_bytes(saved)
    out = journal.recover_publish(d, key=KEY)
    assert not (d / journal.JOURNAL_NAME).exists()
    assert "already_receipted" in (
        out["auth_mode"] + out["anchor_mode"]), out
