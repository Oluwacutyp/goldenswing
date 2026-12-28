"""Variant/replay rows name their actual spacing.

Non-QM scripts spaced differently under one "non-overlap"
label: busy exit-time per shape+variant, management
fixed-48 same-direction, session stride-8, candidate rows
unspaced, producer one-active, sequential exit-bar.
Every spread-named row must declare (rule, scope); unlike
spacing never shares a comparable group, and only
exit_bar_v1 is canonical. Legacy rows: re-run, never
relabel. Forecast BLOCKED, live_allowed=false.
"""
import ast
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


overlap = _load("overlap_semantics")
naming = _load("spread_naming")

EXPECTED = {
    "candle_hier_variants": ("exit_time_per_variant_v1",
                             "per_shape_variant"),
    "deadcensus_variants": ("exit_time_per_variant_v1",
                            "per_shape_variant"),
    "hierarchy_variants": ("exit_time_per_variant_v1",
                           "per_shape_variant"),
    "hierarchy2_variants": ("exit_time_per_variant_v1",
                            "per_shape_variant"),
    "indicator_variants": ("exit_time_per_variant_v1",
                           "per_shape_variant"),
    "indicator2_variants": ("exit_time_per_variant_v1",
                            "per_shape_variant"),
    "management_variants": (
        "fixed_hold_48_same_direction_v1", "per_direction"),
    "session_variants": ("stride_8_forward_window_v1",
                         "population_once_subsets_inherit"),
    "families_hier_variants": ("candidate_pool_producer_spacing_v1",
                               "per_playbook"),
    "geometry_variants": ("candidate_pool_producer_spacing_v1",
                          "per_subset_bucket"),
    "invfloor_variants": ("candidate_pool_producer_spacing_v1",
                          "per_subset_bucket"),
    "qmlevels_hier_variants": ("candidate_pool_producer_spacing_v1",
                               "per_playbook"),
    "roster_hier_variants": (
        "candidate_pool_producer_spacing_v1",
        "per_playbook"),
    "playbook_quality_variants": (
        "candidate_pool_producer_spacing_v1",
        "per_playbook"),
    "weakest_variants": (
        "candidate_pool_producer_spacing_v1",
        "per_playbook"),
}


def test_unlike_spacing_never_shares_group():
    groups = {
        overlap.overlap_fields(scope, rule)[
            "overlap_comparable_group"]
        for rule, scope in EXPECTED.values()}
    # Busy scripts share one honest group; fixed/stride/
    # pool-per-playbook/pool-pooled are each distinct and
    # none is exit_bar_v1.
    assert "exit_bar_v1:per_shape_variant" not in groups
    assert len(groups) == 5
    for rule, scopes in overlap._ALLOWED_SCOPES.items():
        for scope in scopes:
            fields = overlap.overlap_fields(scope, rule)
            assert fields["overlap_comparable_group"] == \
                f"{rule}:{scope}"
    with pytest.raises(ValueError, match="unknown"):
        overlap.overlap_fields("population", "nonoverlap")
    with pytest.raises(ValueError, match="cannot claim"):
        overlap.overlap_fields("all_candidates", "exit_bar_v1")
    with pytest.raises(ValueError, match="unknown"):
        overlap.overlap_fields("population", ["exit_bar_v1"])
    with pytest.raises(TypeError):
        overlap.overlap_fields("population")
    with pytest.raises(ValueError, match="unknown"):
        overlap.overlap_fields("everywhere", "exit_bar_v1")


def test_stamp_refuses_relabel_and_junk():
    row = overlap.stamp_overlap(
        {"n": 1}, "per_direction",
        "fixed_hold_48_same_direction_v1")
    assert row["overlap_rule"].startswith("fixed_48")
    assert overlap.stamp_overlap(
        row, "per_direction",
        "fixed_hold_48_same_direction_v1") == row
    with pytest.raises(ValueError, match="refusing"):
        overlap.stamp_overlap(row, "per_direction",
                              "exit_bar_v1")
    with pytest.raises(ValueError, match="refusing"):
        overlap.stamp_overlap([("n", 1)], "population", "sequential_exit_bar_v1")


def test_spread_rows_require_overlap_declaration():
    with pytest.raises(ValueError, match="required"):
        naming.named_row({"n": 1}, 0.24)
    with pytest.raises(ValueError, match="required"):
        naming.candidate_named_row({"n": 0}, [])
    with pytest.raises(ValueError, match="required"):
        naming.named_row({"n": 1}, 0.24,
                         overlap="nonoverlap")
    out = naming.named_row(
        {"n": 1}, 0.24,
        overlap=("stride_8_forward_window_v1",
                 "population_once_subsets_inherit"))
    assert out["overlap_boundary"].startswith("sampled_bars")
    assert "not_exit_spaced" in out["overlap_boundary"]


def test_variant_call_sites_declare_expected_overlap():
    for name, expected in EXPECTED.items():
        src = (ROOT / "scripts" / f"{name}.py").read_text(
            encoding="utf-8")
        tree = ast.parse(src)
        declared = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(
                    node.func, ast.Name) and node.func.id in (
                    "named_row", "candidate_named_row"):
                kw = {k.arg: k.value for k in node.keywords}
                assert "overlap" in kw, (name, node.lineno)
                declared.append(ast.literal_eval(kw["overlap"]))
        assert declared, name
        assert expected in declared, (name, declared)
        # Every declaration is an audited pair, not just
        # one of them; own-simulate buckets may also be
        # unspaced per bucket.
        allowed = {expected, (
            "unspaced_all_candidates_v1", "per_subset_bucket"),
            ("exit_time_per_variant_v1", "per_variant")}
        assert set(declared) <= allowed, (name, declared)


def test_replay_scripts_stamp_overlap():
    for name in ("fib_ext_replay", "owner_method_replay",
                 "ob_breaker_hold", "owner_shape_replay",
                 "composition_replay", "sequence_replay",
                 "remeasure_m1bos", "remeasure_fresh_level",
                 "paul_setups_variants",
                 "owner_method_variants"):
        src = (ROOT / "scripts" / f"{name}.py").read_text(
            encoding="utf-8")
        assert "stamp_overlap" in src or \
            "overlap=(" in src, name
        assert "sequential" in src or \
            "producer_one_active_v1" in src, name


def test_producer_and_mixed_labels_not_unspaced():
    owner = (ROOT / "scripts"
             / "owner_method_variants.py").read_text()
    assert 'overlap=("producer_one_active_v1"' in owner
    paul = (ROOT / "scripts"
            / "paul_setups_variants.py").read_text()
    assert "sequential_setup_time_exit_bar_v1" in paul
    assert "candidate_pool_producer_spacing_v1" in paul


def test_no_bare_stats_outputs_in_replays():
    owner = (ROOT / "scripts"
             / "owner_method_replay.py").read_text()
    seg = owner[owner.find("    out: dict ="):
                owner.find("    def nonoverlap")]
    assert "stats(" not in seg.replace("_raw(", "")
    ob = (ROOT / "scripts" / "ob_breaker_hold.py").read_text()
    assert ob.count("= summarize(") == 5
    assert "population_once_subsets_inherit" in ob
