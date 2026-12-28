"""Counts/refusal registry, hot-scalp JSONL, gate/QM
nested cells, confluence structural shadow marker,
vertical revalidation, hierarchical extracted arm,
context-map loader contract, dilution + unknown
populations, stamp-refusal named rc."""
import ast
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name, base=SCRIPTS):
    spec = importlib.util.spec_from_file_location(
        f"_t_{name}", base / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


reg = _load("replay_basis_registry")
_journal_mod = _load("publish_journal")
_FIELDS = {"spread_price", "spread_source", "overlap_rule",
           "overlap_scope", "overlap_boundary",
           "overlap_comparable_group", "overlap_tie_break"}


def test_counts_registry_and_refusal_rows():
    assert "refusal_split_replay.py" in reg.COUNTS_ONLY
    out = reg.stamp_result_basis(
        "refusal_split_replay.py",
        {"fires_total": 3,
         "terminal_counts": {"a|b|c": 3}})
    # Count maps unstamped per-row; document names source.
    assert out["terminal_counts"] == {"a|b|c": 3}
    assert _FIELDS <= set(out["row_basis"])
    src = (SCRIPTS / "refusal_split_replay.py").read_text()
    assert "stamp_registry_row" not in src
    assert '"row_basis_applies": False' in src
    assert "basis stamp refused" in src


def test_hot_scalp_jsonl_bases_and_legacy_append(tmp_path):
    live = reg.stamp_registry_rows(
        "replay_hot_scalp.py", [{"type": "close"}])
    assert live[0]["spread_source"] == \
        "journal_actuals_spread_basis_unknown"
    shadow = reg.stamp_registry_row(
        "replay_hot_scalp.py", {"event": "candidate"},
        basis="shadow_events")
    assert shadow["spread_source"] == \
        "producer_candidate_charge_not_proven_in_row"
    src = (SCRIPTS / "replay_hot_scalp.py").read_text()
    tree = ast.parse(src)
    fn = [n for n in tree.body if isinstance(
        n, ast.FunctionDef)
        and n.name == "_refuse_legacy_append"]
    assert fn
    ns = {"json": json, "_reg_basis": reg, "_journal": _journal_mod}
    exec(compile(ast.Module(body=fn, type_ignores=[]),
                 "replay_hot_scalp", "exec"), ns)
    legacy = tmp_path / "old.jsonl"
    legacy.write_text('{"event": "candidate"}\n')
    with pytest.raises(ValueError, match="legacy unstamped"):
        ns["_refuse_legacy_append"](legacy)
    stamped = tmp_path / "new.jsonl"
    stamped.write_text(json.dumps(live[0]) + "\n")
    assert ns["_refuse_legacy_append"](stamped) is None
    # Mixed shadow basis into live file refuses.
    mixed = tmp_path / "mixed.jsonl"
    mixed.write_text(json.dumps(shadow) + "\n")
    with pytest.raises(ValueError, match="different basis"):
        ns["_refuse_legacy_append"](mixed)
    assert ns["_refuse_legacy_append"](
        tmp_path / "missing.jsonl") is None


def test_gate_and_qm_nested_cells():
    verdict = {
        "system": "forecast-mtf-v1",
        "gate_set_version": "p5-gates-v1",
        "gates": {"friction": {"verdict": "FAIL"}},
        "live_allowed": False, "status": "blocked",
        "blockers": ["friction"],
        "friction_coverage": {
            "spread_source": "tick_median", "n_fired": 2},
        "rows": {"mtf_usable": 10}, "as_of": "t"}
    # Exact-schema verdict: never stamped inside.
    assert "gate_evaluation.py" not in reg.NESTED
    gsrc = (SCRIPTS / "gate_evaluation.py").read_text()
    assert "exact-schema" in gsrc
    assert verdict["live_allowed"] is False
    qsrc = (SCRIPTS / "qm_validity_replay.py").read_text()
    assert "_cell_basis" in qsrc
    assert "per_subset_bucket" not in qsrc


def test_confluence_structural_shadow_marker():
    csrc = (ROOT / "goldenswing" / "confluence.py") \
        .read_text()
    assert "shadow_candidate=True" in csrc
    src = (SCRIPTS / "run_confluence_book.py").read_text()
    assert 'record.get("shadow_candidate") is True' in src
    assert "cfx-" in src  # close schema, not text spoof


def test_dilution_and_unknown_populations():
    ev = reg.stamp_nested_basis(
        "measure_evidence.py",
        {"samples": 2, "assumptions": {},
         "rows": [{"status": "measured"},
                  {"status": "refused"}],
         "per_direction": {}, "per_category": {}})
    assert _FIELDS <= set(ev["rows"][0])
    assert ev["rows"][1]["row_basis_applies"] is False
    assert "spread_source" not in ev["rows"][1]
    sc = reg.stamp_nested_basis(
        "score_hot_scalp_replay.py",
        {"duplicates": 0, "method": "m",
         "totals": {"resolved": 0},
         "per_strategy": {"a": {"resolved": 0}}})
    assert sc["totals"]["row_basis_applies"] is False
    assert sc["per_strategy"]["a"][
        "row_basis_applies"] is False
    # No resolved rows anywhere: no document overclaim.
    assert "row_basis" not in sc
    with pytest.raises(ValueError,
                       match="unknown nested population"):
        reg.stamp_nested_basis(
            "measure_evidence.py",
            {"rows": [], "per_direction": {},
             "per_category": {},
             "mystery": [{"r": 1.0}]})
    # fx validation cells named non-row.
    fx = reg.stamp_nested_basis(
        "fx_pairs_replay.py",
        {"manifest_kind": "k", "symbols": {"EURUSD": {
            "symbol": "EURUSD",
            "validation": {"M15": {"ok": True}},
            "framework": {"f": {"n": 1}}}}})
    cell = fx["symbols"]["EURUSD"]["validation"]["M15"]
    assert cell["row_basis_applies"] is False


def test_vertical_revalidate_and_hier_extracted(tmp_path):
    src = (SCRIPTS / "vertical_slice.py").read_text()
    tree = ast.parse(src)
    fns = [n for n in tree.body if isinstance(
        n, ast.FunctionDef) and n.name in (
            "_stamp_bundle", "_validate_stamped_bundle")]
    assert len(fns) == 2
    ns = {"_reg_basis": reg, "_journal": _journal_mod}
    exec(compile(ast.Module(body=fns, type_ignores=[]),
                 "vertical_slice", "exec"), ns)
    (tmp_path / "bundle.json").write_text(
        json.dumps({"symbol": "XAUUSD"}))
    (tmp_path / "run_record.json").write_text(json.dumps(
        {"simulated_outcome": {"r_net": 1.0},
         "setups": []}))
    (tmp_path / "bundle.html").write_text("<html></html>")
    assert ns["_stamp_bundle"](tmp_path) is None
    assert ns["_validate_stamped_bundle"](tmp_path) is None
    sidecar = json.loads(
        (tmp_path / "row_basis.json").read_text())
    assert sidecar["chart_pages_row_basis_applies"] \
        is False
    assert sidecar["bundle_json_row_basis_applies"] \
        is False
    # Foreign sidecar basis refuses revalidation.
    sidecar["row_basis"] = {"spread_source": "FAKE"}
    (tmp_path / "row_basis.json").write_text(
        json.dumps(sidecar))
    assert "does not match" in \
        ns["_validate_stamped_bundle"](tmp_path)

    hsrc = (SCRIPTS
            / "experiment_hierarchical_entry.py").read_text()
    assert "def stamp_extracted_arm" in hsrc
    assert '"base_row_basis"' in hsrc
    assert '"hier_row_basis"' in hsrc
    csrc = (SCRIPTS / "measure_context_maps.py").read_text()
    assert "context map basis refused" in csrc


def test_stamp_refusals_named_rc_not_traceback():
    for name in ("fx_pairs_replay.py",
                 "measure_evidence.py",
                 "score_hot_scalp_replay.py",
                 "funnel_seam_replay.py",
                 "backtest_full_engine.py",
                 "backtest_mt5_full.py",
                 "refusal_split_replay.py"):
        src = (SCRIPTS / name).read_text()
        assert "basis stamp refused" in src, name


def test_breaker_regressions():
    with pytest.raises(ValueError):
        reg.stamp_registry_row(
            "replay_hot_scalp.py",
            {"row_basis": {"spread_source": "FAKE"}})
    with pytest.raises(ValueError):
        reg.stamp_nested_basis(
            "score_hot_scalp_replay.py",
            {"totals": {"resolved": 1},
             "per_strategy": {}, "exp_r": 9})
    with pytest.raises(ValueError):
        reg.stamp_nested_basis(
            "fx_pairs_replay.py",
            {"symbols": {"EURUSD": {
                "symbol": "EURUSD",
                "new_r_pop": [{"exp_r": 9}]}},
             "overall": {}})
