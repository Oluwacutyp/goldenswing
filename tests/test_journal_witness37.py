"""Witness37: anchor mode vs scope/alarms,
generation auth/window, coordinated replay
vs append witness, placement stamps vs seq,
witness migration segment vs stamp, receipt
vs witness and status shape vs generation
keys coherence trust naming on every return;
incoherent name incoherent, junk/absent
missing, junk/blocked void."""
import copy
import hashlib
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
VOID = ("not_earned_junk_knob_or_blocked_"
        "named_not_authenticity")
TRUSTS = (
    "anchor_mode_scope_coherence_trust",
    "anchor_mode_alarms_coherence_trust",
    "status_generation_auth_window_"
    "coherence_trust",
    "coordinated_snapshot_append_"
    "coherence_trust",
    "ancestor_placement_stamp_seq_"
    "coherence_trust",
    "witness_migration_mode_stamp_"
    "coherence_trust",
    "append_receipt_witness_coherence_trust",
    "status_shape_generation_keys_"
    "coherence_trust")


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)


def _setup(tmp_path, keyed=False, monkeypatch=None,
           configured=False):
    if keyed or configured:
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    d = tmp_path / "a" / "pub"
    d.mkdir(parents=True)
    if configured:
        log = tmp_path / "b" / "append.log"
        log.parent.mkdir(parents=True)
        os.chmod(log.parent, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
            str(log))
        rec = tmp_path / "c" / "receipts"
        rec.mkdir(parents=True)
        os.chmod(rec, 0o700)
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
            str(rec) + "/")
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    for i in range(5):
        journal.publish_files(
            d, [(f"{chr(98 + i)}.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return pre, post, st, tx


def _forge(st, **edit):
    fake = dict(st, **edit)
    fake["status_generation"] = hashlib.sha256(
        json.dumps(
            {k: fake.get(k) for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    return fake


def test_coherence37_genuine_unkeyed(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])
        assert "hmac" not in info[k], k


def test_coherence37_genuine_configured(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, monkeypatch=monkeypatch,
        configured=True)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None, refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])


def test_coherence37_forged_incoherent(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    cases = (
        ({"restore_scope":
          "operator_configured_external"},
         TRUSTS[0]),
        ({"restore_scope":
          "witness_external"}, TRUSTS[0]),
        ({"alarms": st["alarms"][1:]}, TRUSTS[1]),
        ({"alarms": st["alarms"] + ["clean"]},
         TRUSTS[1]),
        ({"alarms": list(reversed(st["alarms"]))},
         TRUSTS[1]),
        ({"status_generation_window": (
            "hmac_key_holder_authenticity_"
            "unkeyed_recompute_forgery_named")},
         TRUSTS[2]),
        ({"status_generation_auth": "hmac-sha256"},
         TRUSTS[2]),
        ({"coordinated_snapshot_replay": (
            "append_witness_configured_current_"
            "keyed_snapshot_replay_refused")},
         TRUSTS[3]),
        ({"coordinated_snapshot_replay": (
            "append_witness_configured_"
            "unauthenticated_named_not_proof")},
         TRUSTS[3]),
        ({"restore_ancestor_placement":
          "earned_separate_mount_domain"},
         TRUSTS[4]),
        ({"restore_ancestor_placement":
          "earned_separate_mount_domain",
          "ancestor_placement_at_seq": 99},
         TRUSTS[4]),
        ({"restore_ancestor_placement":
          "earned_separate_mount_domain",
          "ancestor_placement_at_seq": 1,
          "ancestor_placement_weakened_at_seq": 1},
         TRUSTS[4]),
        ({"witness_migration_at_seq": 1},
         TRUSTS[5]),
        ({"anchor_mode": st["anchor_mode"] +
          "+witness_migrated_at_seq_1",
          "witness_migration_at_seq": 5},
         TRUSTS[5]),
        ({"append_receipt":
          "configured_current_keyed"}, TRUSTS[6]),
        ({"append_witness":
          "configured_current_keyed",
          "append_receipt":
          "configured_current_"
          "unauthenticated_named"}, TRUSTS[6]),
        ({"clean": True}, TRUSTS[7]))
    for edit, bad in cases:
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[bad], \
            (edit, info[bad])


def test_coherence37_junk_absent_blocked(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    for status in ("junk", None):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status)
        assert refusal
        for k in TRUSTS:
            assert info[k], k
            assert "missing_or_junk" in info[k], \
                (k, info[k])
    fake = copy.deepcopy(st)
    for k in ("anchor_mode",
              "status_generation_auth",
              "coordinated_snapshot_replay",
              "restore_ancestor_placement",
              "append_receipt"):
        fake.pop(k, None)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(fake), keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "missing_or_junk" in info[k], \
            (k, info[k])
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal
    for k in TRUSTS:
        assert info[k] == VOID, k
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN")
    for bad in ("x", "", [], 0):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, blocked=bad),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k] == VOID, (k, bad)


def test_coherence37_keyed_hmac(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k] == (
            "coherent_named_hmac_keyed_"
            "generation"), (k, info[k])


def test_coherence37_early_refusal(tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=False,
            authenticated=False,
            require_external_anchor=True)
    assert refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k])


def test_coherence37_breaker_regressions(
        tmp_path, monkeypatch):
    pre, post, st, _tx = _setup(tmp_path)

    class BS(str):
        def __bool__(self):
            raise RuntimeError("boom")
    for bad in (BS("x"), BS("")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, {"blocked": bad})
        for k in TRUSTS:
            assert info[k] == VOID, k

    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    for field in ("anchor_mode", "restore_scope",
                  "alarms",
                  "status_generation_auth",
                  "coordinated_snapshot_replay",
                  "restore_ancestor_placement",
                  "witness_migration_at_seq",
                  "append_receipt",
                  "append_witness"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        for k in TRUSTS:
            assert info[k], (field, k)
    fake = _forge(st)
    fake[Boom("clean")] = True
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    assert "incoherent_named" in info[TRUSTS[7]]
    for k, bad in (
            ("anchor_mode", "clean"),
            ("restore_scope", "clean"),
            ("status_generation_auth", "clean"),
            ("coordinated_snapshot_replay",
             "clean"),
            ("witness_migration_at_seq", True),
            ("ancestor_placement_at_seq", -1),
            ("append_receipt", "clean")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **{k: bad}),
                keyed=False, authenticated=False)
        assert any("missing_or_junk" in info[t]
                   or "incoherent_named" in info[t]
                   for t in TRUSTS), (k, bad)


def test_coherence37_breaker_genuine_shapes(
        tmp_path, monkeypatch):
    # Genesis, no state.
    d = tmp_path / "g" / "pub"
    d.mkdir(parents=True)
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    # Producer-coherent forged combos stay
    # coherent named unkeyed: sibling geometry
    # scope downgrade, anchor migration stamp
    # ahead of status stamp, non-earned
    # placement stamps at-or-before seq,
    # shared-writable keyed replay
    # named_not_closed, extra epoch alarm,
    # junk-key generation pair.
    pre, post, st, _tx = _setup(tmp_path / "m")
    for edit in (
            {"anchor_mode": (
                "external_anchored[hmac-sha256]+"
                "external_configured_explicit"),
             "restore_scope": (
                "configured_sibling_parent_"
                "restore_unprotected"),
             "alarms": []},
            {"anchor_mode": st["anchor_mode"] +
             "+witness_migrated_at_seq_99",
             "witness_migration_at_seq": 1},
            {"anchor_mode": st["anchor_mode"] +
             "+witness_migrated_at_seq_99"},
            {"ancestor_placement_at_seq": 5,
             "ancestor_placement_weakened_at_seq":
             6},
            {"append_witness": (
                "configured_current_keyed_"
                "shared_writable_named"),
             "append_receipt":
             "configured_current_keyed"},
            {"alarms": st["alarms"] + [
                "unauthenticated_anchor_fork_"
                "named"]},
            {"status_generation_auth": (
                "junk_key_refused_generation_"
                "never_verifies"),
             "status_generation_window": (
                "junk_key_blocked_generation_"
                "named_never_verifies")}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        for k in TRUSTS:
            assert info[k].startswith(
                "coherent_named_"), \
                (edit, k, info[k])


def test_coherence37_shape_and_mode_junk(
        tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    # Extra key incoherent, absent key missing,
    # junk mode never manufactures coherence.
    fake = _forge(st)
    fake[1] = True
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    assert "incoherent_named" in info[TRUSTS[7]]
    fake = _forge(st)
    fake.pop("status_generation")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    assert "missing_or_junk" in info[TRUSTS[7]]
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, anchor_mode="clean",
            restore_scope="unknown_unverified",
            alarms=["anchor_mode_unknown"]),
        keyed=False, authenticated=False)
    for k in (TRUSTS[0], TRUSTS[1], TRUSTS[5]):
        assert "missing_or_junk" in info[k], \
            (k, info[k])


def test_coherence37_breaker_receipt_matrix(
        tmp_path, monkeypatch):
    # G1 genuine: legacy seq0 state, append
    # witness + receipt newly configured, status
    # read only. Genesis witness pairs with a
    # migration receipt (receipt check runs
    # before the tail check).
    d = tmp_path / "g1" / "pub"
    d.mkdir(parents=True)
    (d / journal.STATE_NAME).write_text(json.dumps(
        {"schema": "publish-journal-state/1",
         "dir_id": "ab" * 16, "seen": []}))
    log = tmp_path / "g1b" / "append.log"
    log.parent.mkdir(parents=True)
    os.chmod(log.parent, 0o700)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH",
        str(log))
    rec = tmp_path / "g1c" / "receipts"
    rec.mkdir(parents=True)
    os.chmod(rec, 0o700)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH",
        str(rec) + "/")
    st = journal.anchor_status(d)
    assert st["seq"] == 0 and st["blocked"] is None
    assert st["append_witness"] == \
        "configured_genesis_unverified"
    assert st["append_receipt"] == \
        "configured_migration_unverified"
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": 1,
            "publish_head": "b" * 64}
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "coherent_named_"), (k, info[k], st)
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH")
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH")
    # F1/F2 forged matrix cells name incoherent;
    # producer-reachable cells stay coherent.
    pre, post, st, _tx = _setup(tmp_path / "m")
    owed = "unconfigured_named_owed"
    keyed = "configured_current_keyed"
    shared = ("configured_current_keyed_"
              "shared_writable_named")
    unauth = ("configured_current_"
              "unauthenticated_named")
    behind = "configured_behind_heal_owed"
    migr = "configured_migration_unverified"
    genesis = "configured_genesis_unverified"
    blocked = "configured_blocked"
    for wit, rec_v in (
            (keyed, behind), (shared, behind),
            (unauth, behind), (keyed, migr),
            (shared, migr), (unauth, migr),
            (migr, blocked), (behind, blocked),
            (keyed, blocked), (shared, blocked),
            (unauth, blocked), (genesis, blocked),
            (owed, blocked), (blocked, owed),
            (blocked, blocked), (blocked, keyed),
            ("unconfigured_after_seen_named",
             keyed),
            (unauth, shared), (shared, unauth),
            (keyed, unauth), (unauth, keyed)):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(
                    st, append_witness=wit,
                    append_receipt=rec_v),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[
            TRUSTS[6]], (wit, rec_v, info[TRUSTS[6]])
    for wit, rec_v in (
            (genesis, owed), (genesis, migr),
            (genesis, behind), (genesis, keyed),
            (genesis, shared), (genesis, unauth),
            (migr, owed), (migr, migr),
            (migr, behind), (migr, keyed),
            (migr, unauth), (behind, owed),
            (behind, migr), (behind, behind),
            (behind, shared), (behind, unauth),
            (keyed, owed), (keyed, keyed),
            (keyed, shared), (shared, keyed),
            (shared, shared), (unauth, owed),
            (unauth, unauth), (owed, owed),
            ("unconfigured_after_seen_named",
             owed)):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(
                    st, append_witness=wit,
                    append_receipt=rec_v),
                keyed=False, authenticated=False)
        assert info[TRUSTS[6]].startswith(
            "coherent_named_"), \
            (wit, rec_v, info[TRUSTS[6]])
    # F2 coordinated: blocked witness never
    # rides an unblocked status.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, append_witness=blocked,
            append_receipt=blocked,
            coordinated_snapshot_replay=(
                "named_not_closed_external_"
                "append_only_witness_owed")),
        keyed=False, authenticated=False)
    assert "incoherent_named" in info[TRUSTS[3]]
    assert "incoherent_named" in info[TRUSTS[6]]


def test_coherence37_breaker_alarms_placement(
        tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    base = st["alarms"]
    fork = "unauthenticated_anchor_fork_named"
    pre_rot = "pre_rotation_predecessor_verified"
    behind_a = "append_witness_behind_heal_owed"
    migr_a = "append_witness_migration_unverified"
    unauth_a = "append_witness_unauthenticated"
    # F4 forged extras: two append extras, a
    # repeated append extra, append before
    # epoch, blocked-only tokens, five epoch
    # extras, append extra mismatching (or
    # missing for) the witness value.
    for edit in (
            {"alarms": base + [behind_a, unauth_a]},
            {"append_witness":
             "configured_migration_unverified",
             "alarms": base + [migr_a, migr_a]},
            {"append_witness":
             "configured_behind_heal_owed",
             "alarms": base + [behind_a, fork]},
            {"alarms": base + ["repair_epoch_blocked"]},
            {"alarms": base + [
                "repair_epoch_blocked", fork]},
            {"append_witness": "configured_blocked",
             "alarms": base + [
                 "append_witness_blocked"]},
            {"alarms": base + [fork] * 5},
            {"append_witness":
             "configured_current_keyed",
             "alarms": base + [behind_a]},
            {"append_witness":
             "configured_behind_heal_owed",
             "alarms": base}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[
            TRUSTS[1]], (edit, info[TRUSTS[1]])
    # Genuine extra shapes stay coherent: up to
    # four per-anchor epoch extras in any
    # interleave, then the matching append
    # extra last.
    for edit in (
            {"alarms": base + [fork] * 4},
            {"alarms": base + [
                fork, pre_rot, fork, pre_rot]},
            {"append_witness":
             "configured_behind_heal_owed",
             "alarms": base + [
                 fork, pre_rot, behind_a]},
            {"append_witness":
             "configured_current_"
             "unauthenticated_named",
             "alarms": base + [unauth_a]}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert info[TRUSTS[1]].startswith(
            "coherent_named_"), \
            (edit, info[TRUSTS[1]])
    # F3 non-earned placement stamps cap at seq
    # (seq is 7); at-or-before stays coherent.
    for place in ("none_weak_scope",
                  "disclosure_only_same_tree",
                  "unverified"):
        for stamp, weak in ((99, 100), (8, None),
                            (5, 8), (None, 99)):
            _a, _r, info = \
                journal.anchor_record_seq_check(
                    pre, post, _forge(
                        st, **{
                            "restore_ancestor_"
                            "placement": place,
                            "ancestor_placement_"
                            "at_seq": stamp,
                            "ancestor_placement_"
                            "weakened_at_seq": weak}),
                    keyed=False,
                    authenticated=False)
            assert "incoherent_named" in info[
                TRUSTS[4]], (place, stamp, weak)
    for stamp, weak in ((7, 7), (5, 6), (None, 7),
                        (0, None), (None, None)):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(
                    st, **{
                        "restore_ancestor_placement":
                        "none_weak_scope",
                        "ancestor_placement_at_seq":
                        stamp,
                        "ancestor_placement_"
                        "weakened_at_seq": weak}),
                keyed=False, authenticated=False)
        assert info[TRUSTS[4]].startswith(
            "coherent_named_"), (stamp, weak)


def test_coherence37_breaker_scope_migration(
        tmp_path):
    pre, post, st, _tx = _setup(tmp_path)
    sibling = ("configured_sibling_parent_"
               "restore_unprotected")
    # F5 sibling downgrade never fires beside
    # witness segments.
    for mode in (
            "witness_anchored[hmac-sha256]+"
            "witness_configured_env+"
            "external_anchored[hmac-sha256]+"
            "external_configured_explicit",
            "external_anchored[hmac-sha256]+"
            "external_configured_explicit+"
            "witness_configured_xdg"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(
                    st, anchor_mode=mode,
                    restore_scope=sibling,
                    alarms=[]),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[
            TRUSTS[0]], (mode, info[TRUSTS[0]])
    # Retained migrated stamp alone (witness
    # since unconfigured) still downgrades.
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(
            st, anchor_mode=(
                "external_anchored[hmac-sha256]+"
                "external_configured_explicit+"
                "witness_migrated_at_seq_7"),
            restore_scope=sibling, alarms=[],
            witness_migration_at_seq=7),
        keyed=False, authenticated=False)
    assert info[TRUSTS[0]].startswith(
        "coherent_named_"), info[TRUSTS[0]]
    # F6 canonical migration segment only.
    for edit in (
            {"anchor_mode": st["anchor_mode"] +
             "+witness_migrated_at_seq_007",
             "witness_migration_at_seq": 7},
            {"anchor_mode": st["anchor_mode"] +
             "+witness_migrated_at_seq_00"},
            {"anchor_mode": st["anchor_mode"] +
             "+witness_migration_unverified"
             "+witness_migration_unverified",
             "witness_migration_at_seq": 7}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert "incoherent_named" in info[
            TRUSTS[5]], (edit, info[TRUSTS[5]])
    for edit in (
            {"anchor_mode": st["anchor_mode"] +
             "+witness_migrated_at_seq_0",
             "witness_migration_at_seq": 0},
            {"anchor_mode": st["anchor_mode"] +
             "+witness_migrated_at_seq_7",
             "witness_migration_at_seq": 7},
            {"anchor_mode": st["anchor_mode"] +
             "+witness_migration_unverified",
             "witness_migration_at_seq": 7}):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, _forge(st, **edit),
                keyed=False, authenticated=False)
        assert info[TRUSTS[5]].startswith(
            "coherent_named_"), \
            (edit, info[TRUSTS[5]])
