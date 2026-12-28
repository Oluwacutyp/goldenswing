"""Witness7: repair epoch rotation, chain
recomputation, btrfs/zfs geometry, serial-bound
attestation, fd-statx identity."""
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


def _receipt(n):
    return {"action": "bloom_probable",
            "txid_sha256": f"{n:064x}",
            "journal_seq": n, "state_seq": 1,
            "state_head": "b" * 64, "at": 0,
            "token_hash": "c" * 64}


def test_schema8_anchor6_epoch_status(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    st = json.loads((d / journal.STATE_NAME).read_text())
    an = json.loads(
        (d / journal.ANCHOR_NAME).read_text())
    assert st["schema"] == "publish-journal-state/12"
    assert an["schema"] == "publish-journal-anchor/10"
    assert st["repair_epoch"] == 0
    assert st["repair_epoch_anchor"] is None
    assert st["repair_chain_hashes"] == []
    status = journal.anchor_status(d)
    assert status["repair_epoch"] == 0
    assert status["repair_capacity_remaining"] == 320
    assert status["pre7_pruned_tombstone_keys"] == \
        "none_or_searchable"
    # Junk epoch refuses, never earns.
    st["repair_epoch"] = 1
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    assert journal.anchor_status(d)["blocked"]


def test_chain_recomputation_tamper_refuses(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    st = json.loads((d / journal.STATE_NAME).read_text())
    journal._append_repair_receipt(st, _receipt(1))
    journal._append_repair_receipt(st, _receipt(2))
    assert journal._repair_chain_recomputes(st)
    # Swap ordered hashes: head no longer recomputes.
    st["repair_chain_hashes"] = list(
        reversed(st["repair_chain_hashes"]))
    assert not journal._repair_chain_recomputes(st)
    derived, _ = journal._journal_key(KEY)
    body = {k: v for k, v in st.items()
            if k not in ("mac", "key_id", "state_auth",
                         "anchor_mode")}
    st["mac"] = journal._state_mac(derived, body)
    st["key_id"] = journal._key_id(derived)
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    assert journal.anchor_status(d)["blocked"]


def test_epoch_rotation_token_gates_and_capacity(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    # Bare 1 never rotates.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE", "1")
    with pytest.raises(journal.PublishRefused,
                       match="never rotates"):
        journal.rotate_repair_epoch(d)
    # Wrong token refuses.
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE", "a" * 64)
    with pytest.raises(journal.PublishRefused,
                       match="token mismatch"):
        journal.rotate_repair_epoch(d)
    # Genuine token rotates; capacity restored.
    st = json.loads((d / journal.STATE_NAME).read_text())
    derived, _ = journal._journal_key(KEY)
    token = journal.repair_epoch_rotate_token(
        derived, st["dir_id"], 0, st["repair_head"],
        st["repair_count"],
        journal._repair_keys_hash(st),
        st["seq"], st["head"],
        st["repair_epoch_anchor"])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE", token)
    out = journal.rotate_repair_epoch(d)
    assert out["repair_epoch"] == 1
    assert out["repair_capacity_remaining"] == 320
    st2 = json.loads(
        (d / journal.STATE_NAME).read_text())
    assert st2["repair_epoch_anchor"] == \
        out["repair_epoch_anchor"]
    assert st2["bloom_repair_tombstone_keys"] == []
    # Same token cannot rotate twice (epoch bound).
    with pytest.raises(journal.PublishRefused,
                       match="token mismatch"):
        journal.rotate_repair_epoch(d)
    # No key never rotates.
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    with pytest.raises(journal.PublishRefused,
                       match="without journal key"):
        journal.rotate_repair_epoch(d)


def test_pre_epoch_state_rollback_refuses(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    saved_state = (d / journal.STATE_NAME).read_bytes()
    st = json.loads(saved_state)
    derived, _ = journal._journal_key(KEY)
    token = journal.repair_epoch_rotate_token(
        derived, st["dir_id"], 0, st["repair_head"],
        st["repair_count"],
        journal._repair_keys_hash(st),
        st["seq"], st["head"],
        st["repair_epoch_anchor"])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE", token)
    journal.rotate_repair_epoch(d)
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE")
    # Restore pre-rotation state; HMAC anchor is
    # post-epoch: publish refuses rollback.
    (d / journal.STATE_NAME).write_bytes(saved_state)
    with pytest.raises(journal.PublishRefused,
                       match="repair epoch rollback"):
        journal.publish_files(d, [("a.json", b"v2")])
    # Explicit allow_rollback adopts anchor epoch.
    journal.publish_files(d, [("a.json", b"v2")],
                          allow_rollback=True)
    st2 = json.loads(
        (d / journal.STATE_NAME).read_text())
    assert st2["repair_epoch"] == 1


def _geometry(monkeypatch, fstype, parents, magic,
              labels, serials=(None, None), pub=None):
    _pub_dev = os.stat(pub).st_dev
    _cand_dev = os.stat("/dev/null").st_dev
    _pub_mm = f"{os.major(_pub_dev)}:{os.minor(_pub_dev)}"
    _cand_mm = \
        f"{os.major(_cand_dev)}:{os.minor(_cand_dev)}"
    monkeypatch.setattr(
        journal, "_mount_info",
        lambda p: (fstype, "/dev/sdb1", "/dev", "3",
                   "0:42", "/")
        if str(p).startswith("/dev") else
        ("ext4", "/dev/sda1", "/", "2", _pub_mm, "/"))
    monkeypatch.setattr(
        journal, "_block_parent_ids",
        lambda mm: parents.get("pub")
        if mm == _pub_mm else None)
    monkeypatch.setattr(
        journal, "_source_block_parents",
        lambda mount: parents.get("cand"))
    monkeypatch.setattr(
        journal, "_statfs_magic",
        lambda p: magic
        if str(p).startswith("/dev") else 0xEF53)
    monkeypatch.setattr(
        journal, "_disk_serial_hash",
        lambda par: serials[0]
        if par == parents.get("pub") else serials[1])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_"
        "UNAVAILABLE_ATTESTED", "1")
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_DOMAIN_PUBLISH",
        labels[0])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_DOMAIN_ANCHOR",
        labels[1])


def test_btrfs_source_parents_earn_zfs_disclosure(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    cand = Path("/dev/null")
    labels = ("domain-publish-1", "domain-anchor-2")
    # Btrfs anonymous st_dev + source-device parents
    # disjoint: earned (attestation named).
    _geometry(monkeypatch, "btrfs",
              {"pub": {"8:0"}, "cand": {"8:16"}},
              0x9123683E, labels, pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert earned, domain
    # Btrfs members unverifiable: disclosure named.
    _geometry(monkeypatch, "btrfs",
              {"pub": {"8:0"}}, 0x9123683E, labels,
              pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned and "btrfs_member" in domain
    # ZFS vdevs unverified: disclosure named.
    _geometry(monkeypatch, "zfs",
              {"pub": {"8:0"}}, 0x2FC12FC1, labels,
              pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned and "zfs_vdev" in domain


def test_serial_bound_attestation(tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    cand = Path("/dev/null")
    pub_serial = "a" * 64
    cand_serial = "b" * 64
    # Labels without serial prefix: disclosure.
    _geometry(monkeypatch, "btrfs",
              {"pub": {"8:0"}, "cand": {"8:16"}},
              0x9123683E,
              ("domain-publish-1", "domain-anchor-2"),
              serials=(pub_serial, cand_serial), pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned and "serial_bound" in domain
    # Serial-bound labels: earned.
    _geometry(monkeypatch, "btrfs",
              {"pub": {"8:0"}, "cand": {"8:16"}},
              0x9123683E,
              (f"domain-{pub_serial[:12]}",
               f"domain-{cand_serial[:12]}"),
              serials=(pub_serial, cand_serial), pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert earned, domain
    # Same serial both sides: disclosure.
    _geometry(monkeypatch, "btrfs",
              {"pub": {"8:0"}, "cand": {"8:16"}},
              0x9123683E,
              (f"domain-{pub_serial[:12]}",
               f"domain-{pub_serial[:12]}x"),
              serials=(pub_serial, pub_serial), pub=d)
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned and "same_disk_serial" in domain


def test_fd_statx_identity_single_call(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    with journal.reader_lock(d) as held:
        raw = journal.reader_read(held, "a.json")
        ident = held._read_identities["a.json"]
        # Single fd statx form, or named fallback.
        assert ident[0] in (
            "statx-fd", "stat-splice-fallback")
        st = journal.anchor_status_at(held, d)
        assert journal.reader_final_recheck(
            held, st, d) is None
        assert raw == b"v1"


def test_anchor_chain_mismatch_refuses(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    derived, _ = journal._journal_key(KEY)
    an = json.loads(
        (d / journal.ANCHOR_NAME).read_text())
    an["repair_count"] = 2
    an["repair_chain_base_count"] = 0
    an["repair_chain_hashes"] = ["a" * 64, "b" * 64]
    an["repair_head"] = "f" * 64
    body = {k: v for k, v in an.items()
            if k not in ("mac", "key_id")}
    an["mac"] = journal._anchor_mac(derived, body)
    (d / journal.ANCHOR_NAME).write_text(
        json.dumps(an))
    assert journal.anchor_status(d)["blocked"]
    with pytest.raises(journal.PublishRefused):
        journal.publish_files(d, [("a.json", b"v2")])


def test_status_epoch_blocked_and_generation_fork(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    saved = (d / journal.STATE_NAME).read_bytes()
    st = json.loads(saved)
    derived, _ = journal._journal_key(KEY)
    token = journal.repair_epoch_rotate_token(
        derived, st["dir_id"], 0, st["repair_head"],
        st["repair_count"],
        journal._repair_keys_hash(st),
        st["seq"], st["head"],
        st["repair_epoch_anchor"])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE", token)
    journal.rotate_repair_epoch(d)
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE")
    (d / journal.STATE_NAME).write_bytes(saved)
    status = journal.anchor_status(d)
    assert status["blocked"] and \
        "epoch" in status["blocked"]
    assert status["repair_head"] and \
        status["repair_keys_hash"]


def test_rotation_rescues_union_overflow(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    derived, _ = journal._journal_key(KEY)
    st = json.loads((d / journal.STATE_NAME).read_text())
    st["bloom_repair_tombstone_keys"] = [
        f"{i:064x}" for i in range(320)]
    body = {k: v for k, v in st.items()
            if k not in ("mac", "key_id")}
    st["mac"] = journal._state_mac(derived, body)
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    an = json.loads(
        (d / journal.ANCHOR_NAME).read_text())
    an["bloom_repair_tombstone_keys"] = ["f" * 64]
    body = {k: v for k, v in an.items()
            if k not in ("mac", "key_id")}
    an["mac"] = journal._anchor_mac(derived, body)
    (d / journal.ANCHOR_NAME).write_text(
        json.dumps(an))
    for sib in tmp_path.glob(".*.anchor"):
        sib.write_text(json.dumps(an))
    status = journal.anchor_status(d)
    assert status["repair_capacity_remaining"] == 0
    # Token from status-visible fields after union:
    # rotation archives union instead of bricking.
    st2 = json.loads(
        (d / journal.STATE_NAME).read_text())
    st2["bloom_repair_tombstone_keys"] = sorted(
        set(st2["bloom_repair_tombstone_keys"])
        | {"f" * 64})
    token = journal.repair_epoch_rotate_token(
        derived, st2["dir_id"], 0,
        st2["repair_head"], st2["repair_count"],
        journal._repair_keys_hash(st2),
        st2["seq"], st2["head"],
        st2["repair_epoch_anchor"])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE", token)
    out = journal.rotate_repair_epoch(d)
    assert out["repair_epoch"] == 1
