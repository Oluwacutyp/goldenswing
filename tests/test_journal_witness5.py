"""Witness5: placement-at-seq stamp, mount-domain
attestation, repair receipt chain."""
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

def test_schema6_anchor4_stamp_fields(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    st = json.loads((d / journal.STATE_NAME).read_text())
    an = json.loads((d / journal.ANCHOR_NAME).read_text())
    assert st["schema"] == "publish-journal-state/12"
    assert an["schema"] == "publish-journal-anchor/10"
    for k in ("ancestor_placement_at_seq",
              "ancestor_placement_loc_hash",
              "ancestor_placement_weakened_at_seq",
              "bloom_repair_receipts",
              "bloom_repair_tombstones",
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
        assert k in st, k
    for k in ("ancestor_placement_at_seq",
              "bloom_repair_receipt_hashes",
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
        assert k in an, k
    status = journal.anchor_status(d)
    assert status["ancestor_placement_at_seq"] is None
    assert status["repair_count"] == 0
    # Junk stamp type refuses, never earns.
    st["ancestor_placement_at_seq"] = True
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    assert journal.anchor_status(d)["blocked"]


def test_legacy_migration_never_retroactive(
        tmp_path, monkeypatch):
    monkeypatch.delenv("GS_PUBLISH_JOURNAL_KEY")
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    # Downgrade to state/5 + anchor/3 shapes.
    for name, schema, drop in (
            (journal.STATE_NAME,
             "publish-journal-state/5",
             ("ancestor_placement_at_seq",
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
              "append_receipt_head_hash")),
            (journal.ANCHOR_NAME,
             "publish-journal-anchor/3",
             ("ancestor_placement_at_seq",
              "ancestor_placement_loc_hash",
              "ancestor_placement_weakened_at_seq",
              "bloom_repair_receipt_hashes",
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
              "append_receipt_head_hash"))):
        doc = json.loads((d / name).read_text())
        doc["schema"] = schema
        for k in drop:
            doc.pop(k, None)
        (d / name).write_text(json.dumps(doc))
    journal.publish_files(d, [("a.json", b"v3")])
    st = json.loads((d / journal.STATE_NAME).read_text())
    assert st["schema"] == "publish-journal-state/12"
    assert st["ancestor_placement_at_seq"] is None
    assert st["ancestor_placement_weakened_at_seq"] \
        is not None


def test_placement_stamp_post_seq_only(
        tmp_path, monkeypatch):
    d = tmp_path / "parent" / "pub"
    d.mkdir(parents=True)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR",
        str(tmp_path / "wit"))
    journal.publish_files(d, [("a.json", b"v1")])
    st = journal.anchor_status(d)
    # Earned geometry today cannot earn record at
    # stamp seq; only post-stamp records earn.
    st["restore_ancestor_placement"] = \
        "earned_separate_mount_domain"
    st["ancestor_placement_at_seq"] = st["seq"]
    st["ancestor_placement_attestation"] = (
        "operator_attested_labels_not_"
        "restore_domain_proof")
    _reseal(st)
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
    assert refusal and "never retroactive" in refusal
    assert info["ancestor_placement_at_seq"] == \
        st["seq"]
    # No stamp at all: forged earned value refuses.
    st2 = _reseal(dict(
        st, ancestor_placement_at_seq=None))
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st2, keyed=True,
        authenticated=True,
        require_ancestor_bound=True)
    assert refusal and "stamp" in refusal


def test_mount_geometry_attestation_and_tmpfs(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    cand = tmp_path / "wit" / "a.anchor"
    cand.parent.mkdir()
    cand.write_text("{}")
    # Same tree/device: disclosure.
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned
    # Root-separated different source but tmpfs /
    # unattested: disclosure, named.
    monkeypatch.setattr(
        journal, "_mount_info",
        lambda p: ("tmpfs", "tmpfs", "/", "1",
                   "0:1", "/")
        if "wit" in str(p) else
        ("ext4", "/dev/sda1", "/", "2", "8:1", "/"))
    earned, _loc, domain = \
        journal._placement_geometry(
            d, Path("/wit/a.anchor"))
    assert not earned and "tmpfs" in domain or \
        "unreadable" in domain or \
        "same" in domain


def _crash_journal(d, writes):
    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, writes, _crash_hook=hook, key=KEY)
    return json.loads(
        (d / journal.JOURNAL_NAME).read_text())


def test_repair_receipt_chain_consumes_token(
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
    _st = json.loads(
        (d / journal.STATE_NAME).read_text())
    _derived, _ = journal._journal_key(KEY)
    token = journal.bloom_probable_repair_token(
        _derived, _st["dir_id"], digest,
        doc.get("seq"), _st["seq"], _st["head"],
        _st.get("repair_head"),
        _st.get("repair_count") or 0)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR",
        token)
    out = journal.recover_publish(d, key=KEY)
    assert "bloom_probable_repair" in \
        out["anchor_mode"] or \
        "bloom_probable_repair" in out["auth_mode"]
    st = json.loads((d / journal.STATE_NAME).read_text())
    an = json.loads((d / journal.ANCHOR_NAME).read_text())
    assert st["repair_count"] == 1
    assert len(st["bloom_repair_receipts"]) == 1
    assert st["bloom_repair_receipts"][0][
        "action"] == "bloom_probable"
    assert len(an["bloom_repair_receipt_hashes"]) == 1
    assert an["repair_head"] == st["repair_head"]
    # Left-armed env: token consumed (repair_head
    # moved), never re-fires as fresh repair.
    assert not journal._bloom_probable_repair_ok(
        digest, _derived, journal_seq=doc.get("seq"),
        state=st)
    status = journal.anchor_status(d)
    assert status["repair_count"] == 1
    assert status["bloom_repair_receipts"] == 1
