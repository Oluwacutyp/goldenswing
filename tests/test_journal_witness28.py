"""Witness28: scope/domain diagnostic trust naming
on every return; missing/junk named, never
dressed by keyed/opt-in trust."""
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
ALLOW = "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_REQUIRE_GATES"


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("GS_PUBLISH_JOURNAL") or \
                name == "GS_TERMINAL_IDENTITY_KEY":
            monkeypatch.delenv(name, raising=False)


def _setup(tmp_path, keyed=False, monkeypatch=None):
    if keyed:
        monkeypatch.setenv(
            "GS_PUBLISH_JOURNAL_KEY", KEY.decode())
    d = tmp_path / "pub"
    d.mkdir(parents=True)
    journal.publish_files(d, [("a.json", b"v1")])
    tx = journal.publish_files(d, [("a.json", b"v2")])
    journal.publish_files(d, [("b.json", b"v3")])
    st = journal.anchor_status(d)
    pre = {"anchor_seq": 1, "anchor_head": "a" * 64}
    post = {"publish_seq": tx.seq,
            "publish_head": tx.head,
            "publish_name_hashes":
                journal.name_hashes(["a.json"])}
    return pre, post, st


def _forge(st, **edit):
    fake = dict(st, **edit)
    fake["status_generation"] = hashlib.sha256(
        json.dumps(
            {k: fake[k] for k in
             journal._STATUS_GENERATION_KEYS},
            sort_keys=True,
            separators=(",", ":")).encode()
    ).hexdigest()
    return fake


TRUSTS = (
    "restore_scope_trust",
    "restore_scope_bound_trust",
    "restore_ancestor_placement_trust",
    "ancestor_placement_attestation_trust",
    "append_witness_trust",
    "append_witness_domain_trust",
    "append_receipt_trust",
    "append_receipt_domain_trust")

CLEAN = {
    "restore_scope": "witness_external",
    "restore_ancestor_placement":
        "earned_separate_mount_domain",
    "ancestor_placement_attestation":
        "operator_attested_labels_"
        "not_restore_domain_proof",
    "append_witness": "configured_current_keyed",
    "append_witness_domain":
        "earned_separate_mount_domain_"
        "attested_not_restore_domain_proof",
    "append_receipt": "configured_current_keyed",
    "append_receipt_domain":
        "earned_separate_mount_domain_"
        "attested_not_restore_domain_proof"}


def test_scope_domain_trust_unkeyed_named(tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, st, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert info[k].startswith(
            "unkeyed_consistency"), k
        assert "hmac_keyed" not in info[k]


def test_scope_domain_trust_forged_clean_named(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    fake = _forge(st, **CLEAN)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=True,
        authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "unkeyed_consistency"), k
    # witness19 downgrade still applies
    assert info["restore_scope"].endswith(
        "_unauthenticated_named")
    assert info["append_witness_domain"].endswith(
        "_unauthenticated_named")


def test_scope_domain_trust_unverified_named(
        tmp_path):
    pre, post, st = _setup(tmp_path)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        dict(st, status_generation="0" * 64),
        keyed=True, authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "generation_unverified"), k


def test_scope_domain_trust_opt_in_named(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = _forge(st, **CLEAN)
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "operator_opt_in" in info[k], k
    assert info["restore_scope"] == "witness_external"


def test_scope_domain_trust_keyed_genuine(
        tmp_path, monkeypatch):
    pre, post, st = _setup(
        tmp_path, keyed=True, monkeypatch=monkeypatch)
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, st, keyed=True,
            authenticated=True)
    assert refusal is None
    for k in TRUSTS:
        assert info[k] == "hmac_keyed_generation", k
    # warning values stay named in their values
    assert "unprotected" in \
        info["restore_scope_bound"]


def test_scope_domain_trust_junk_values_named(
        tmp_path, monkeypatch):
    class Sub(str):
        pass
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    for field, bad in (
            ("restore_scope", "clean_external"),
            ("restore_scope", None),
            ("restore_scope", 0),
            ("restore_scope", Sub("witness_external")),
            ("restore_ancestor_placement", "earned"),
            ("restore_ancestor_placement",
             Sub("earned_separate_mount_domain")),
            ("ancestor_placement_attestation",
             "attested"),
            ("ancestor_placement_attestation",
             Sub("operator_attested_labels_"
                 "not_restore_domain_proof")),
            ("append_witness", "configured_clean"),
            ("append_witness",
             Sub("configured_current_keyed")),
            ("append_witness_domain",
             "earned_separate_mount_domain"),
            ("append_witness_domain",
             "earned_whatever_named_not_proof"),
            ("append_witness_domain",
             Sub("earned_separate_mount_domain_"
                 "attested_not_restore_domain_proof")),
            ("append_receipt", "configured_clean"),
            ("append_receipt",
             Sub("configured_current_keyed")),
            ("append_receipt_domain", "earned_clean"),
            ("append_receipt_domain",
             "disclosure_clean"),
            ("append_receipt_domain",
             "disclosure_named"),
            ("append_witness_domain",
             "disclosure_earned_clean_keyed_"
             "named_not_proof")):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: bad}),
                keyed=True, authenticated=True)
        assert info[field + "_trust"] == (
            field + "_missing_or_junk_named_"
            "not_authenticity"), (field, bad)
        if isinstance(bad, Sub) and field not in (
                "restore_scope",
                "restore_ancestor_placement",
                "ancestor_placement_attestation"):
            assert info[field] is None, field
        if field == "restore_scope":
            # junk value diagnostic/derived only;
            # bound unprotected, trust missing
            assert info["restore_scope_bound"] == (
                "none_parent_restore_unprotected")
            assert info[
                "restore_scope_bound_trust"] == (
                "restore_scope_bound_missing_or_"
                "junk_named_not_authenticity")


def test_scope_domain_trust_blocked_and_junk(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS",
        "junk")
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post, _forge(st, **CLEAN),
            keyed=True, authenticated=True)
    assert refusal
    for k in TRUSTS:
        assert info[k].startswith(
            "not_earned_junk_knob_or_blocked"), k
    monkeypatch.delenv(
        "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS")
    for status, kwargs in (
            (_forge(st, blocked="x"), {}),
            (st, {"keyed": "yes"}),
            ("junk", {}), (None, {})):
        _a, refusal, info = \
            journal.anchor_record_seq_check(
                pre, post, status, **kwargs)
        assert refusal
        for k in TRUSTS:
            assert info[k]
            assert info[k] != \
                "hmac_keyed_generation"


def test_scope_domain_breaker_cases(
        tmp_path, monkeypatch):
    class Boom(str):
        def __eq__(self, other):
            raise RuntimeError("boom")
        __hash__ = str.__hash__
    class Sub(str):
        pass
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    # evil-eq never crashes info construction
    for field in ("restore_ancestor_placement",
                  "ancestor_placement_attestation",
                  "append_witness", "append_receipt",
                  "repair_chain", "legacy_loc"):
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post,
                _forge(st, **{field: Boom("x")}),
                keyed=True, authenticated=True)
        if field + "_trust" in info:
            assert "missing_or_junk" in \
                info[field + "_trust"], field
    # subclass blocked content refuses always
    _a, refusal, info = \
        journal.anchor_record_seq_check(
            pre, post,
            _forge(st, append_witness=Sub(
                "configured_blocked")),
            keyed=True, authenticated=True)
    assert refusal and "blocked" in refusal
    # present non-str scope reads unknown in info
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post,
        _forge(st, restore_scope=7,
               anchor_mode="external_configured+"
                           "external_anchored"),
        keyed=True, authenticated=True)
    assert info["restore_scope"] == \
        "unknown_unverified"
    # falsy junk blocked voids all eight
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, _forge(st, blocked=[]),
        keyed=True, authenticated=True)
    for k in TRUSTS:
        assert info[k].startswith(
            "not_earned_junk_knob_or_blocked"), k


def test_scope_domain_warning_values_present(
        tmp_path, monkeypatch):
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    fake = _forge(
        st,
        restore_scope=
        "default_sibling_parent_restore_"
        "unprotected",
        restore_ancestor_placement=
        "disclosure_only_same_tree",
        ancestor_placement_attestation=
        "none_or_disclosure_only",
        append_witness="unconfigured_named_owed",
        append_witness_domain=
        "disclosure_same_tree_named_not_proof",
        append_receipt="configured_behind_heal_owed",
        append_receipt_domain=
        "disclosure_junk_path_named")
    _a, _r, info = journal.anchor_record_seq_check(
        pre, post, fake, keyed=False,
        authenticated=False)
    for k in TRUSTS:
        assert "operator_opt_in" in info[k], k
        assert "missing_or_junk" not in info[k], k


def test_scope_domain_missing_not_masked(
        tmp_path, monkeypatch):
    # Placement/attestation info defaults and
    # derived bound never mask raw missing/junk.
    pre, post, st = _setup(tmp_path)
    monkeypatch.setenv(ALLOW, "1")
    for field in ("restore_ancestor_placement",
                  "ancestor_placement_attestation",
                  "append_witness",
                  "append_witness_domain",
                  "append_receipt",
                  "append_receipt_domain"):
        fake = dict(st)
        del fake[field]
        _a, _r, info = \
            journal.anchor_record_seq_check(
                pre, post, fake, keyed=True,
                authenticated=True)
        assert info[field + "_trust"] == (
            field + "_missing_or_junk_named_"
            "not_authenticity"), field
