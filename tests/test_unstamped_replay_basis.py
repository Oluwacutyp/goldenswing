"""Unstamped replay rows audit: basis vocabulary, pool
split, and registry completeness in both directions."""
import importlib.util
import re
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(
        f"_t_{name}", SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sn = _load("spread_naming")
ov = _load("overlap_semantics")
reg = _load("replay_basis_registry")


class _Outcome:
    r_net = 1.0
    r_gross = 1.24
    r_risk_usd = 1.0
    precharged_spread_usd = 0.24
    exit_reason = "target"


def test_basis_named_row_closed_vocab():
    row = sn.basis_named_row(
        {"n": 1}, "gross_no_spread_charged",
        overlap=("unspaced_all_candidates_v1",
                 "all_candidates"))
    assert row["spread_price"] is None
    assert row["overlap_comparable_group"] == \
        "unspaced_all_candidates_v1:all_candidates"
    with pytest.raises(ValueError):
        sn.basis_named_row({"n": 1}, "flat_024_trust_me",
                           overlap=(
                               "unspaced_all_candidates_v1",
                               "all_candidates"))
    with pytest.raises(ValueError):
        sn.basis_named_row({"n": 1}, "gross_no_spread_charged")
    with pytest.raises(ValueError):  # relabel refusal
        sn.basis_named_row(
            {"n": 1, "spread_source": "gross_no_spread_charged",
             "spread_price": 0.24},
            "gross_no_spread_charged",
            overlap=("unspaced_all_candidates_v1",
                     "all_candidates"))


def test_new_overlap_rules_distinct_groups():
    groups = set()
    for rule, scope in (
            ("sequential_entry_at_or_after_exit_v1",
             "population"),
            ("producer_spacing_inherited_v1", "per_playbook"),
            ("engine_managed_spacing_unknown_v1",
             "population"),
            ("busy_suppression_entry_plus_1_v1", "population"),
            ("one_per_cluster_dedupe_v1", "population"),
            ("one_active_8bar_cooldown_v1", "population"),
            ("sequential_formed_after_exit_v1", "population")):
        fields = ov.overlap_fields(scope, rule)
        groups.add(fields["overlap_comparable_group"])
    assert len(groups) == 7
    with pytest.raises(ValueError):  # contradictory scope
        ov.overlap_fields(
            "all_candidates",
            "sequential_entry_at_or_after_exit_v1")


def test_pool_split_single_vs_pooled():
    single = sn.candidate_named_row(
        {"n": 1}, [_Outcome()],
        overlap=("candidate_pool_producer_spacing_v1",
                 "per_playbook"),
        pool_playbooks={"qm_m5": 1})
    assert single["overlap_pool_kind"] == "single_playbook"
    assert single["overlap_comparable_group"].endswith(
        ":single_playbook:qm_m5")
    pooled = sn.candidate_named_row(
        {"n": 2}, [_Outcome(), _Outcome()],
        overlap=("candidate_pool_producer_spacing_v1",
                 "per_subset_bucket"),
        pool_playbooks={"qm_m5": 1, "fvg_limit": 1})
    assert pooled["overlap_pool_kind"] == \
        "pooled_multi_playbook"
    assert pooled["overlap_pool_playbooks"] == {
        "fvg_limit": 1, "qm_m5": 1}
    assert "single_playbook" not in \
        pooled["overlap_comparable_group"]
    empty = sn.candidate_named_row(
        {"n": 0}, [],
        overlap=("candidate_pool_producer_spacing_v1",
                 "per_playbook"),
        pool_playbooks={})
    assert empty["overlap_pool_kind"] == "empty_pool"


def test_pool_split_refusals():
    with pytest.raises(ValueError):  # unsplit pool
        sn.candidate_named_row(
            {"n": 1}, [_Outcome()],
            overlap=("candidate_pool_producer_spacing_v1",
                     "per_playbook"))
    with pytest.raises(ValueError):  # counts != population
        sn.candidate_named_row(
            {"n": 1}, [_Outcome()],
            overlap=("candidate_pool_producer_spacing_v1",
                     "per_playbook"),
            pool_playbooks={"qm_m5": 2})
    with pytest.raises(ValueError):  # junk count
        sn.candidate_named_row(
            {"n": 1}, [_Outcome()],
            overlap=("candidate_pool_producer_spacing_v1",
                     "per_playbook"),
            pool_playbooks={"qm_m5": True})
    with pytest.raises(ValueError):  # pool on non-pool rule
        sn.candidate_named_row(
            {"n": 1}, [_Outcome()],
            overlap=("unspaced_all_candidates_v1",
                     "all_candidates"),
            pool_playbooks={"qm_m5": 1})


# Structural completeness (AST call sites, never marker
# text): registry scripts registry-stamp their emitted
# rows; own-basis stampers are not registry-listed. Full
# per-script/secondary/extra enforcement lives in
# test_delegate_journal_stamp.py.
import ast as _ast

_REGISTRY_STAMP_CALLS = {"stamp_registry_row",
                         "stamp_registry_rows",
                         "stamp_result_basis", "stamp_nested_basis",
                         "basis_line"}
_OWN_STAMP_CALLS = {"basis_named_row", "named_row",
                    "candidate_named_row", "stamp_overlap",
                    "overlap_fields"}


def _call_names(path):
    names = set()
    for node in _ast.walk(_ast.parse(path.read_text())):
        if isinstance(node, _ast.Call):
            func = node.func
            if isinstance(func, _ast.Attribute):
                names.add(func.attr)
            elif isinstance(func, _ast.Name):
                names.add(func.id)
    return names


def test_registry_completeness_both_directions():
    for path in sorted(SCRIPTS.glob("*.py")):
        if path.name in ("spread_naming.py",
                         "overlap_semantics.py",
                         "replay_basis_registry.py"):
            continue
        names = _call_names(path)
        if path.name in reg.REGISTRY:
            assert names & _REGISTRY_STAMP_CALLS, (
                f"{path.name} is registry-listed but never "
                "stamps emitted rows at a call site")
            assert not names & _OWN_STAMP_CALLS, (
                f"{path.name} stamps its own basis but is "
                "still registry-listed")
        elif names & _REGISTRY_STAMP_CALLS:
            raise AssertionError(
                f"{path.name} registry-stamps but is not "
                "in the audited registry")


def test_registry_entries_valid_vocab():
    for name, (source, rule, scope, why) in \
            reg.REGISTRY.items():
        assert (SCRIPTS / name).exists(), name
        assert source in sn.SPREAD_SOURCES, (name, source)
        ov.overlap_fields(scope, rule)  # raises if invalid
        assert why.strip(), name
    for name, (source, rule, scope) in \
            reg.SECONDARY.items():
        assert name in reg.REGISTRY, name
        assert source in sn.SPREAD_SOURCES, (name, source)
        ov.overlap_fields(scope, rule)
    for name, extras in reg.EXTRA.items():
        assert name in reg.REGISTRY, name
        for key, (source, rule, scope) in extras.items():
            assert source in sn.SPREAD_SOURCES, \
                (name, key, source)
            ov.overlap_fields(scope, rule)


def test_flat_basis_proven_not_asserted():
    with pytest.raises(ValueError):
        sn.basis_named_row(
            {"n": 1}, sn.FLAT_SPREAD_SOURCE,
            overlap=("unspaced_all_candidates_v1",
                     "all_candidates"))
    with pytest.raises(ValueError):
        sn.basis_named_row(
            {"n": 1}, sn.FLAT_SPREAD_SOURCE,
            overlap=("unspaced_all_candidates_v1",
                     "all_candidates"),
            charged=(0.45,))
    row = sn.basis_named_row(
        {"n": 1}, sn.FLAT_SPREAD_SOURCE,
        overlap=("unspaced_all_candidates_v1",
                 "all_candidates"),
        charged=(0.24,))
    assert row["spread_price"] == 0.24
    with pytest.raises(ValueError):  # contradictory fields
        sn.basis_named_row(
            {"n": 1, "spread_precharged_total": 0.45},
            "gross_no_spread_charged",
            overlap=("unspaced_all_candidates_v1",
                     "all_candidates"))


def test_pool_relabel_refused_and_pooled_group_split():
    pooled = sn.candidate_named_row(
        {"n": 2}, [_Outcome(), _Outcome()],
        overlap=("candidate_pool_producer_spacing_v1",
                 "per_subset_bucket"),
        pool_playbooks={"a": 1, "b": 1})
    assert pooled["overlap_comparable_group"].endswith(
        ":pooled:a+b")
    with pytest.raises(ValueError):
        sn.candidate_named_row(
            pooled, [_Outcome(), _Outcome()],
            overlap=("candidate_pool_producer_spacing_v1",
                     "per_subset_bucket"),
            pool_playbooks={"c": 2})
