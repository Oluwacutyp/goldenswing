"""Archive index binding generations, both sides stated.

Entries recorded symbol spec but no identity-binding
generation: a v2 (spec-unbound) capture and a v3 one read
alike in the index, and the demo generation was absent
too. Forecast BLOCKED, live_allowed=false throughout.
"""
import copy
from datetime import timedelta

import pytest

import test_archive_symbol_spec as fx
from goldenswing.execution.terminal_snapshot_archive import (
    audit_archive, build_archive_index,
    verified_index_entries)

NOW, KEY = fx.NOW, fx.KEY


def _index(bundles):
    return build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3),
        identity_key=KEY)


def test_entries_state_both_generations():
    bundles = fx.demo_real()
    index = _index(bundles)
    assert [(e["identity_binding_version"],
             e["demo_identity_binding_version"])
            for e in index["entries"]] == [(3, None), (3, 3)]
    verdict = audit_archive(
        bundles, index=index,
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "complete", \
        verdict["findings"]
    assert verdict["index"][
        "identity_binding_bound_entries"] == 2
    assert verdict["live_allowed"] is False


def test_generation_tamper_and_malformed_inconsistent():
    bundles = fx.demo_real()
    index = _index(bundles)
    # Dressing a v3 entry down (or a legacy capture up)
    # disagrees with the presented bundle by name.
    tampered = copy.deepcopy(index)
    tampered["entries"][1][
        "identity_binding_version"] = 2
    tampered["entries"][1][
        "demo_identity_binding_version"] = 2
    verdict = audit_archive(
        bundles, index=fx.rehash_index(tampered),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("identity_binding_version_mismatch" in f
               for f in verdict["findings"])
    assert any(
        "demo_identity_binding_version_mismatch" in f
        for f in verdict["findings"])
    for field, value in (
            ("identity_binding_version", True),
            ("identity_binding_version", 4),
            ("identity_binding_version", "3"),
            ("demo_identity_binding_version", -1),
            ("demo_identity_binding_version", 3.0)):
        bad = copy.deepcopy(index)
        bad["entries"][1][field] = value
        bad = fx.rehash_index(bad)
        verdict = audit_archive(
            bundles, index=bad,
            now=NOW + timedelta(hours=3), identity_key=KEY)
        assert verdict["status"] == "inconsistent", field
        assert any("identity_binding_malformed" in f
                   for f in verdict["findings"]), field
        with pytest.raises(ValueError):
            verified_index_entries(
                bad, now=NOW + timedelta(hours=3))


def test_legacy_generationless_dual_accepts_lone_refuses():
    bundles = fx.demo_real()
    index = _index(bundles)
    legacy = copy.deepcopy(index)
    for entry in legacy["entries"]:
        del entry["identity_binding_version"]
        del entry["demo_identity_binding_version"]
    verdict = audit_archive(
        bundles, index=fx.rehash_index(legacy),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "complete", \
        verdict["findings"]
    assert "index_identity_binding_unbound_legacy" in \
        verdict["owed"]
    assert "archive_index_rebuild_owed" in verdict["owed"]
    assert verdict["index"][
        "identity_binding_bound_entries"] == 0
    # Spec still bound: no spec owed rides along.
    assert "index_symbol_spec_unbound_legacy" not in \
        verdict["owed"]
    lone = copy.deepcopy(index)
    for entry in lone["entries"]:
        del entry["demo_identity_binding_version"]
    verdict = audit_archive(
        bundles, index=fx.rehash_index(lone),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("keys_mismatch" in f
               for f in verdict["findings"])
    # Binding pair without the spec pair is no era.
    nospec = copy.deepcopy(index)
    for entry in nospec["entries"]:
        del entry["symbol_digits"]
        del entry["symbol_point"]
    verdict = audit_archive(
        bundles, index=fx.rehash_index(nospec),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("keys_mismatch" in f
               for f in verdict["findings"])


def test_mixed_index_counts_bound_and_owes():
    bundles = fx.demo_real()
    index = _index(bundles)
    mixed = copy.deepcopy(index)
    del mixed["entries"][0]["identity_binding_version"]
    del mixed["entries"][0][
        "demo_identity_binding_version"]
    verdict = audit_archive(
        bundles, index=fx.rehash_index(mixed),
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "complete", \
        verdict["findings"]
    assert verdict["index"][
        "identity_binding_bound_entries"] == 1
    assert "index_identity_binding_unbound_legacy" in \
        verdict["owed"]


def test_keyless_index_states_no_generation_never_bound():
    bundles = fx.demo_real()
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=3))
    assert [(e["identity_binding_version"],
             e["demo_identity_binding_version"])
            for e in index["entries"]] == [(None, None)] * 2
    # Keyless audit agrees; bound count is 0 despite the
    # fields being present, rebuild owed by name.
    verdict = audit_archive(
        bundles, index=index,
        now=NOW + timedelta(hours=3))
    assert verdict["index"][
        "identity_binding_bound_entries"] == 0
    assert "index_identity_binding_unbound_legacy" in \
        verdict["owed"]
    # Strict context: keyless-built index audited keyed
    # mismatches on generation alone, never silently
    # upgraded (status posture precedent).
    verdict = audit_archive(
        bundles, index=index,
        now=NOW + timedelta(hours=3), identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("identity_binding_version_mismatch" in f
               for f in verdict["findings"])
