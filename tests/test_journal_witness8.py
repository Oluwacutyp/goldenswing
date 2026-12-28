"""Witness8: serial-unavailable attestation gate,
pre-epoch anchor refusal, incomparable chain,
legacy/pre7 marker consumption, snapshot naming,
splice identity strength."""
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
SERIAL_ENV = ("GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_"
              "UNAVAILABLE_ATTESTED")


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

def _geometry(monkeypatch, pub, serials=(None, None),
              labels=("domain-publish-1",
                      "domain-anchor-2")):
    _pub_dev = os.stat(pub).st_dev
    _cand_dev = os.stat("/dev/null").st_dev
    _pub_mm = f"{os.major(_pub_dev)}:{os.minor(_pub_dev)}"
    _cand_mm = \
        f"{os.major(_cand_dev)}:{os.minor(_cand_dev)}"
    parents = {_pub_mm: {"8:0"}, _cand_mm: {"8:16"}}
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
        journal, "_statfs_magic", lambda p: 0xEF53)
    monkeypatch.setattr(
        journal, "_disk_serial_hash",
        lambda par: serials[0]
        if par == {"8:0"} else serials[1])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_DOMAIN_PUBLISH",
        labels[0])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_PLACEMENT_DOMAIN_ANCHOR",
        labels[1])


def test_serial_unavailable_default_disclosure_optin(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    cand = Path("/dev/null")
    _geometry(monkeypatch, d)
    # Default: both serials unavailable -> disclosure.
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned
    assert "serial_unavailable_both_sides" in domain
    # Junk env: disclosure named, never earns.
    monkeypatch.setenv(SERIAL_ENV, "yes")
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert not earned and "env_junk" in domain
    # Explicit opt-in: attested-only earned, named.
    monkeypatch.setenv(SERIAL_ENV, "1")
    earned, loc1, domain = \
        journal._placement_geometry(d, cand)
    assert earned, domain
    assert "serial_unavailable_attested_only" in domain
    # Toggling opt-in changes loc (stamp restamps).
    monkeypatch.delenv(SERIAL_ENV)
    _e, loc2, _d = journal._placement_geometry(d, cand)
    assert loc1 != loc2
    # Serial-bound labels earn without opt-in.
    pub_serial, cand_serial = "a" * 64, "b" * 64
    _geometry(
        monkeypatch, d,
        serials=(pub_serial, cand_serial),
        labels=(f"domain-{pub_serial[:12]}",
                f"domain-{cand_serial[:12]}"))
    earned, _loc, domain = \
        journal._placement_geometry(d, cand)
    assert earned and "serial_bound" in domain


def _earned_status(tmp_path, monkeypatch,
                   attestation):
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_WITNESS_DIR",
        str(tmp_path / "b" / "wit"))
    journal.publish_files(d, [("a.json", b"v1")])
    journal.publish_files(d, [("a.json", b"v2")])
    st = journal.anchor_status(d)
    st["restore_scope"] = "witness_external"
    st["restore_ancestor_placement"] = \
        "earned_separate_mount_domain"
    st["ancestor_placement_attestation"] = attestation
    st["ancestor_placement_at_seq"] = 1
    _reseal(st)
    pre = {"anchor_seq": 1, "anchor_head": None}
    post = {"publish_seq": st["seq"],
            "publish_head": st["head"],
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return d, st, pre, post


def test_attested_only_gate_consumes_optin(
        tmp_path, monkeypatch):
    _d, st, pre, post = _earned_status(
        tmp_path, monkeypatch,
        "serial_unavailable_attested_only_"
        "not_restore_domain_proof")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True,
            require_ancestor_bound=True)
    assert refusal and "attested-only" in refusal
    assert info["ancestor_placement_attestation"] \
        .startswith("serial_unavailable")
    monkeypatch.setenv(SERIAL_ENV, "junk")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True,
        require_ancestor_bound=True)
    assert refusal and "junk" in refusal
    monkeypatch.setenv(SERIAL_ENV, "1")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True,
        require_ancestor_bound=True)
    assert refusal is None or \
        "attested-only" not in refusal


def _rotate(d, monkeypatch):
    st = json.loads((d / journal.STATE_NAME).read_text())
    derived, _ = journal._journal_key(KEY)
    token = journal.repair_epoch_rotate_token(
        derived, st["dir_id"],
        int(st.get("repair_epoch") or 0),
        st["repair_head"], st["repair_count"],
        journal._repair_keys_hash(st),
        st["seq"], st["head"],
        st["repair_epoch_anchor"])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE", token)
    out = journal.rotate_repair_epoch(d)
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE")
    return out


def test_pre_epoch_anchor_refuses_and_override(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    saved_anchor = (d / journal.ANCHOR_NAME).read_bytes()
    _rotate(d, monkeypatch)
    # Verified predecessor (partial rotation write):
    # heals named, not blocked.
    (d / journal.ANCHOR_NAME).write_bytes(saved_anchor)
    status = journal.anchor_status(d)
    assert not status["blocked"]
    assert "pre_rotation_predecessor_verified" in \
        status["alarms"]
    journal.publish_files(d, [("a.json", b"v15")])
    # Rotate again; epoch-0 anchor is no longer the
    # archived predecessor: refuse as fork/restore.
    _rotate(d, monkeypatch)
    (d / journal.ANCHOR_NAME).write_bytes(saved_anchor)
    status = journal.anchor_status(d)
    assert status["blocked"] and \
        "pre-rotation" in status["blocked"]
    with pytest.raises(journal.PublishRefused,
                       match="pre-rotation"):
        journal.publish_files(d, [("a.json", b"v2")])
    # Explicit override: named migration-unverified.
    journal.publish_files(d, [("a.json", b"v2")],
                          allow_rollback=True)
    st = json.loads((d / journal.STATE_NAME).read_text())
    assert st["repair_epoch"] == 2


def test_incomparable_below_chain_base_refuses(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    # Forge HMAC anchor/state pair: same epoch,
    # anchor count below state chain base.
    st = json.loads((d / journal.STATE_NAME).read_text())
    derived, _ = journal._journal_key(KEY)
    st["repair_count"] = 5
    st["repair_chain_base_count"] = 5
    st["repair_chain_hashes"] = []
    st["repair_chain_base"] = st["repair_head"]
    body = {k: v for k, v in st.items()
            if k not in ("mac", "key_id", "state_auth",
                         "anchor_mode")}
    st["mac"] = journal._state_mac(derived, body)
    st["key_id"] = journal._key_id(derived)
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    status = journal.anchor_status(d)
    assert status["blocked"] and \
        "incomparable" in status["blocked"]
    with pytest.raises(journal.PublishRefused,
                       match="incomparable"):
        journal.publish_files(d, [("a.json", b"v2")])


def test_legacy_pre7_markers_block_earning(
        tmp_path, monkeypatch):
    _d, st, pre, post = _earned_status(
        tmp_path, monkeypatch,
        "operator_attested_labels_"
        "not_restore_domain_proof")
    st["repair_chain"] = "legacy_base_unverified_named"
    _reseal(st)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True,
            require_external_anchor=True)
    assert refusal and "rotation" in refusal
    assert info["repair_chain"] == \
        "legacy_base_unverified_named"
    st["repair_chain"] = "recomputed_current_epoch"
    st["pre7_pruned_tombstone_keys"] = \
        "underivable_named"
    _reseal(st)
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True,
        require_ancestor_bound=True)
    assert refusal and "pre-/7" in refusal
    # Mode alarms surface markers.
    alarms = journal.anchor_alarms(
        "in_dir_anchored[hmac-sha256]+"
        "repair_legacy_base_unverified_named+"
        "pre7_pruned_keys_underivable_named")
    assert "repair_legacy_base_unverified" in alarms
    assert "pre7_pruned_keys_underivable" in alarms


def test_snapshot_replay_named_and_splice_strength(
        tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    status = journal.anchor_status(d)
    assert status["coordinated_snapshot_replay"] == \
        "named_not_closed_external_" \
        "append_only_witness_owed"
    with journal.reader_lock(d) as held:
        journal.reader_read(held, "a.json")
        assert journal.reader_identity_strength(
            held) in ("btime", "no_btime",
                      "stat_splice_fallback")
        held._read_identities["a.json"] = (
            "stat-splice-fallback", 1, 2)
        assert journal.reader_identity_strength(
            held) == "stat_splice_fallback"


def test_env_only_require_and_missing_markers(
        tmp_path, monkeypatch):
    _d, st, pre, post = _earned_status(
        tmp_path, monkeypatch,
        "operator_attested_labels_"
        "not_restore_domain_proof")
    st["repair_chain"] = "legacy_base_unverified_named"
    _reseal(st)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_ANCESTOR_BOUND",
        "1")
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    assert refusal and "legacy" in refusal
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_ANCESTOR_BOUND")
    st2 = dict(st)
    del st2["repair_chain"]
    st2["pre7_pruned_tombstone_keys"] = \
        "none_or_searchable"
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st2, keyed=True,
        authenticated=True,
        require_external_anchor=True)
    # Witness15: missing field fails exact-key
    # generation before marker consumption.
    assert refusal and "generation" in refusal
    # Record at/before migration stamp refuses under
    # require flags regardless of scope.
    st3 = _reseal(dict(
        st, repair_chain="recomputed_current_epoch",
        pre7_pruned_tombstone_keys=
        "none_or_searchable",
        witness_migration_at_seq=st["seq"]))
    _a, refusal, _i = journal.anchor_record_seq_check(
        pre, post, st3, keyed=True,
        authenticated=True,
        require_external_anchor=True)
    assert refusal and "retroactively" in refusal


def test_incomparable_override_and_rotation_heal(
        tmp_path, monkeypatch):
    d = tmp_path / "pub"
    d.mkdir()
    journal.publish_files(d, [("a.json", b"v1")])
    st = json.loads((d / journal.STATE_NAME).read_text())
    derived, _ = journal._journal_key(KEY)
    st["repair_count"] = 5
    st["repair_chain_base_count"] = 5
    st["repair_chain_hashes"] = []
    st["repair_chain_base"] = st["repair_head"]
    body = {k: v for k, v in st.items()
            if k not in ("mac", "key_id", "state_auth",
                         "anchor_mode")}
    st["mac"] = journal._state_mac(derived, body)
    st["key_id"] = journal._key_id(derived)
    (d / journal.STATE_NAME).write_text(json.dumps(st))
    # Rotation token heals instead of bricking.
    out = _rotate(d, monkeypatch)
    assert out["repair_epoch"] == 1
