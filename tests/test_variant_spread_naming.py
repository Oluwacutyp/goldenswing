"""Variant-script flat-spread naming.

Uniform own-simulate variant scripts charged a flat
hardcoded $0.24 price per trade and printed summary rows
naming no friction basis. Stamped rows now state
spread_price/spread_source (hardcoded flat assumed
unbound, not per-bar measured), verified against the
charged value(s); candidate r_net rows name the producer
stamp basis (test_candidate_spread_naming.py).
Forecast BLOCKED, live_allowed=false; no gate change.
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
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


naming = _load("spread_naming")

EXPECTED = {
    "spread_price": 0.24,
    "spread_source":
        "hardcoded_flat_assumed_unbound_not_per_bar_measured",
}

# Scripts whose stamped rows are charged only in their
# own simulate at the flat value (partial scripts stamp
# only their own-simulate keys; candidate keys unnamed).
STAMPED = (
    "candle_hier_variants", "deadcensus_variants",
    "hierarchy_variants", "hierarchy2_variants",
    "indicator_variants", "indicator2_variants",
    "management_variants", "session_variants",
    "playbook_quality_variants", "weakest_variants",
    "paul_setups_variants", "owner_method_variants",
)
# Candidate-outcome variant scripts: producer charge is
# proven per population from the precharged stamp
# (candidate_named_row), never dressed in this flat basis.
UNSTAMPED = (
    "families_hier_variants", "geometry_variants",
    "invfloor_variants", "qmlevels_hier_variants",
    "roster_hier_variants", "variant_heldout",
)


def test_fields_exact_and_refuse_mismatch():
    assert naming.flat_spread_fields(0.24) == EXPECTED
    assert naming.flat_spread_fields(0.24, 0.24) == EXPECTED
    for bad in [(0.20,), (0.24, 0.45), (None,), ("0.24",),
                (True,), ()]:
        with pytest.raises(ValueError, match="refusing"):
            naming.flat_spread_fields(*bad)


def test_named_row_stamps_without_mutating():
    row = {"n": 3, "exp": 0.5}
    out = naming.named_row(row, 0.24, overlap=("unspaced_all_candidates_v1", "all_candidates"))
    assert {k: out[k] for k in EXPECTED} == EXPECTED
    assert out["overlap_comparable_group"] == \
        "unspaced_all_candidates_v1:all_candidates"
    assert row == {"n": 3, "exp": 0.5}
    # Identical basis re-stamps; conflicting basis refuses.
    assert naming.named_row(out, 0.24, overlap=("unspaced_all_candidates_v1", "all_candidates")) == out
    with pytest.raises(ValueError, match="refusing"):
        naming.named_row({"spread_price": 0.45}, 0.24, overlap=("unspaced_all_candidates_v1", "all_candidates"))
    with pytest.raises(ValueError, match="refusing"):
        naming.named_row({"spread_source": "measured"}, 0.24, overlap=("unspaced_all_candidates_v1", "all_candidates"))
    with pytest.raises(ValueError, match="refusing"):
        naming.named_row([("n", 3)], 0.24, overlap=("unspaced_all_candidates_v1", "all_candidates"))


def test_population_pin():
    for name in STAMPED:
        src = (ROOT / "scripts" / f"{name}.py").read_text(
            encoding="utf-8")
        tree = ast.parse(src)
        imported = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "spread_naming"
            for node in ast.walk(tree))
        called = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "named_row"
            for node in ast.walk(tree))
        assert imported and called, name
        assert "hardcoded_flat_assumed_unbound" in src, name
    for name in UNSTAMPED:
        src = (ROOT / "scripts" / f"{name}.py").read_text(
            encoding="utf-8")
        tree = ast.parse(src)
        calls = {node.func.id for node in ast.walk(tree)
                 if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name)}
        # Candidate rows name the producer stamp basis;
        # the flat named_row must never dress them.
        assert "named_row" not in calls, name
        assert calls & {"candidate_named_row",
                        "candidate_spread_fields"}, name


def test_charged_spread_constants_are_flat():
    # Every stamped script's own SPREAD (where it defines
    # or imports one) is exactly the named flat value, so
    # the stamp cannot dress a different charge.
    for name in STAMPED:
        src = (ROOT / "scripts" / f"{name}.py").read_text(
            encoding="utf-8")
        tree = ast.parse(src)
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "SPREAD"
                    for t in node.targets):
                assert isinstance(node.value, ast.Constant), name
                assert node.value.value == 0.24, name


def test_hierarchy_summ_row_names_basis():
    hier = _load("hierarchy_variants")
    assert hier.SPREAD == 0.24
    row = naming.named_row(hier.summ([0.5, -1.0, 1.5]),
                           hier.SPREAD, overlap=("unspaced_all_candidates_v1", "all_candidates"))
    for key, value in EXPECTED.items():
        assert row[key] == value
    assert row["n"] == 3
    empty = naming.named_row(hier.summ([]), hier.SPREAD, overlap=("unspaced_all_candidates_v1", "all_candidates"))
    assert empty["n"] == 0
    assert empty["spread_source"] == EXPECTED["spread_source"]


def test_hierarchy_importers_stamp_live_global():
    # simulate_m5 charges the live hierarchy_variants.SPREAD
    # global; importers must stamp a live lookup, not an
    # import-time snapshot a monkeypatch would diverge from.
    for name in ("candle_hier_variants", "deadcensus_variants",
                 "hierarchy2_variants", "indicator_variants",
                 "indicator2_variants"):
        src = (ROOT / "scripts" / f"{name}.py").read_text(
            encoding="utf-8")
        assert "import hierarchy_variants as _hier" in src, name
        assert "_hier.SPREAD" in src, name
        assert "SPREAD as _HIER_SPREAD" not in src, name


def test_mutated_hierarchy_spread_refuses_stamp():
    hier = _load("hierarchy_variants")
    original = hier.SPREAD
    try:
        hier.SPREAD = 0.45
        with pytest.raises(ValueError, match="refusing"):
            naming.named_row(hier.summ([0.5]), hier.SPREAD, overlap=("unspaced_all_candidates_v1", "all_candidates"))
    finally:
        hier.SPREAD = original
