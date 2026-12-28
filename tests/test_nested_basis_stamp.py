"""Nested/journal/telegram basis stamping: extracted
nested rows name their own basis; confluence journal
records stamp at append; vertical bundle files and the
hierarchical pickle carry basis; telegram summaries
carry a basis line. Structural AST completeness both
directions for the nested spec."""
import ast
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(
        f"_t_{name}", SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


reg = _load("replay_basis_registry")
_journal_mod = _load("publish_journal")

_FIELDS = {"spread_price", "spread_source", "overlap_rule",
           "overlap_scope", "overlap_boundary",
           "overlap_comparable_group", "overlap_tie_break"}


def _assert_stamped(row):
    assert _FIELDS <= set(row), row


def test_nested_rows_stamp_per_row():
    fx = {"symbols": {
        "EURUSD": {"symbol": "EURUSD", "spread_price": 0.1,
                   "by_kind_raw": {"a": {"n": 1}},
                   "framework": {"f": {"n": 2}},
                   "nonoverlap": {"f": {"n": 3}}},
        "GBPUSD": {"symbol": "GBPUSD",
                   "refused": "no bars"}}}
    out = reg.stamp_nested_basis("fx_pairs_replay.py", fx)
    eur = out["symbols"]["EURUSD"]
    _assert_stamped(eur["by_kind_raw"]["a"])
    _assert_stamped(eur["framework"]["f"])
    _assert_stamped(eur["nonoverlap"]["f"])
    assert eur["framework"]["f"]["overlap_rule"] != \
        eur["nonoverlap"]["f"]["overlap_rule"]
    assert eur["row_basis"]["spread_source"] == \
        "measured_median_spread_per_symbol"
    assert "row_basis_secondary" in eur
    # Refused symbol carries no rows: no row_basis claim.
    assert "row_basis" not in out["symbols"]["GBPUSD"]
    # Input never mutated.
    assert "row_basis" not in fx["symbols"]["EURUSD"]
    assert "spread_source" not in \
        fx["symbols"]["EURUSD"]["framework"]["f"]

    ev = {"rows": [{"ts": "t", "r": 1.0,
                   "status": "measured"}],
          "per_direction": {"1": {"measured": 1}},
          "per_category": {"trend": {
              "support": {"n": 1, "resolved": 1}, "contradict": {"n": 2, "resolved": 2}}}}
    out = reg.stamp_nested_basis("measure_evidence.py", ev)
    _assert_stamped(out["rows"][0])
    _assert_stamped(out["per_direction"]["1"])
    _assert_stamped(out["per_category"]["trend"]["support"])
    _assert_stamped(
        out["per_category"]["trend"]["contradict"])

    bt = {"trades": {"closed": 1},
          "per_playbook": {"pb": {"trades": 1}},
          "regime_breakdown": {"r": {"trades": 1}},
          "tp_hit_rates": {"tp1": {"hits": 1}}}
    out = reg.stamp_nested_basis(
        "backtest_mt5_full.py", bt)
    _assert_stamped(out["trades"])
    _assert_stamped(out["per_playbook"]["pb"])
    _assert_stamped(out["regime_breakdown"]["r"])
    _assert_stamped(out["tp_hit_rates"]["tp1"])


def test_nested_refusals():
    # No audited spec: refuse, never guess.
    with pytest.raises(ValueError, match="nested-row spec"):
        reg.stamp_nested_basis("paper_report.py", {})
    # Missing required population: structure drift.
    with pytest.raises(ValueError, match="unknown nested population"):
        reg.stamp_nested_basis(
            "measure_evidence.py", {"rows2": []})
    # Junk nested population.
    with pytest.raises(ValueError, match="not rows"):
        reg.stamp_nested_basis(
            "measure_evidence.py", {"rows": "junk"})
    with pytest.raises(ValueError, match="plain dict"):
        reg.stamp_nested_basis(
            "measure_evidence.py",
            {"rows": [{"playbook": "x",
                       "status": "measured"}, "junk"],
             "per_direction": {}, "per_category": {}})
    # Conflicting existing basis on a nested row: relabel
    # refused (legacy rows re-run, never relabel).
    with pytest.raises(ValueError):
        reg.stamp_nested_basis(
            "measure_evidence.py",
            {"rows": [{"playbook": "x",
                       "status": "measured",
                       "spread_source": "FAKE"}],
             "per_direction": {}, "per_category": {}})
    # Junk result.
    with pytest.raises(ValueError, match="plain dict"):
        reg.stamp_nested_basis(
            "measure_evidence.py", [1, 2])
    # Breaker: all-refused / empty-population fx carries
    # no rows, so no document row_basis overclaim.
    out = reg.stamp_nested_basis(
        "fx_pairs_replay.py",
        {"symbols": {"EURUSD": {"refused": "thin",
                                "framework": {}}}})
    assert "row_basis" not in out
    assert "row_basis" not in out["symbols"]["EURUSD"]
    # Breaker: map cells inherit per-playbook scope, not
    # population-once; count-only store rows unstamped.
    assert reg.registry_fields(
        "measure_context_maps.py",
        basis="map_cells")["overlap_scope"] == "per_playbook"
    assert "store_trigger_replay.py" not in reg.NESTED


def _stamp_calls(path):
    tree = ast.parse(path.read_text())
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(
                func.value, ast.Name) and \
                func.value.id == "_reg_basis":
            first = node.args[0].value if node.args and \
                isinstance(node.args[0], ast.Constant) \
                else None
            out.append((func.attr, first))
    return out


def test_nested_spec_completeness_both_directions():
    for name in sorted(reg.NESTED):
        calls = _stamp_calls(SCRIPTS / name)
        assert ("stamp_nested_basis", name) in calls, (
            f"{name} has a nested spec but never stamps "
            "nested rows under its own basis")
        # Nested stamp replaces the top-level-only stamp:
        # carrying both would let the plain stamp dress
        # unstamped nested rows.
        assert ("stamp_result_basis", name) not in calls, (
            f"{name} still top-level-stamps beside the "
            "nested stamp")
    for path in sorted(SCRIPTS.glob("*.py")):
        calls = _stamp_calls(path)
        if any(c[0] == "stamp_nested_basis" for c in calls):
            assert path.name in reg.NESTED, (
                f"{path.name} nested-stamps with no "
                "audited nested spec")
            assert all(
                c[1] == path.name for c in calls
                if c[0] == "stamp_nested_basis")


def test_journal_bundle_pickle_telegram_sites():
    # Confluence journal stamps at append (before the hash
    # chain), shadow notes under the shadow_books basis.
    src = (SCRIPTS / "run_confluence_book.py").read_text()
    tree = ast.parse(src)
    cls = [n for n in tree.body if isinstance(
        n, ast.ClassDef) and n.name == "_BasisJournal"]
    assert cls, "confluence journal wrapper missing"
    appends = [n for n in cls[0].body if isinstance(
        n, ast.FunctionDef) and n.name == "append"]
    assert appends
    calls = _stamp_calls(
        SCRIPTS / "run_confluence_book.py")
    assert ("stamp_registry_row",
            "run_confluence_book.py") in calls
    assert 'basis="shadow_candidates"' in src
    assert "_BasisJournal(journal_path)" in src

    # Vertical bundle: JSON stamp + sidecar + page comment.
    vsrc = (SCRIPTS / "vertical_slice.py").read_text()
    assert "_stamp_bundle(out_dir)" in vsrc
    assert "row_basis.json" in vsrc
    assert ("stamp_result_basis", "vertical_slice.py") in \
        _stamp_calls(SCRIPTS / "vertical_slice.py")

    # Hierarchical pickle carries row_basis + sidecar.
    hsrc = (SCRIPTS
            / "experiment_hierarchical_entry.py").read_text()
    assert '"row_basis": _reg_basis.registry_fields(' in hsrc
    assert "hierarchical_outcomes.basis.json" in hsrc

    # Telegram summaries carry a basis line in the text
    # builders themselves, not only in the MD report.
    for name, fn in (
            ("backtest_full_engine.py",
             "format_notify_message"),
            ("backtest_mt5_full.py",
             "build_telegram_summary")):
        tree = ast.parse((SCRIPTS / name).read_text())
        funcs = [n for n in tree.body if isinstance(
            n, ast.FunctionDef) and n.name == fn]
        assert funcs, f"{name} {fn} missing"
        inner = [n.func.attr for n in ast.walk(funcs[0])
                 if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute)
                 and isinstance(n.func.value, ast.Name)
                 and n.func.value.id == "_reg_basis"]
        assert "basis_line" in inner, (
            f"{name} {fn} telegram text carries no "
            "basis line")


def test_vertical_bundle_stamp_roundtrip(tmp_path):
    # Exercise _stamp_bundle without the full slice: load
    # the function source in isolation with the registry.
    src = (SCRIPTS / "vertical_slice.py").read_text()
    tree = ast.parse(src)
    fn = [n for n in tree.body if isinstance(
        n, ast.FunctionDef) and n.name == "_stamp_bundle"]
    assert fn
    ns = {"_reg_basis": reg, "_journal": _journal_mod}
    exec(compile(ast.Module(body=fn, type_ignores=[]),
                 "vertical_slice", "exec"), ns)
    (tmp_path / "bundle.json").write_text(
        json.dumps({"symbol": "XAUUSD"}))
    (tmp_path / "run_record.json").write_text(
        json.dumps({"simulated_outcome": {"r_net": 1.0},
                    "setups": [{"playbook": "pb",
                                "page": "setup_pb.html",
                                "outcome": {"r_net": 2.0}}]}))
    (tmp_path / "bundle.html").write_text("<html></html>")
    (tmp_path / "setup_pb.html").write_text("<html></html>")
    (tmp_path / "index.html").write_text("<html></html>")
    # Stale page from a prior run: not in the manifest,
    # never relabelled with the current basis.
    (tmp_path / "setup_stale.html").write_text("<html>old</html>")
    assert ns["_stamp_bundle"](tmp_path) is None
    assert "row_basis[" not in \
        (tmp_path / "setup_stale.html").read_text()
    doc = json.loads(
        (tmp_path / "run_record.json").read_text())
    assert doc["row_basis"]["spread_source"] == \
        "gross_no_spread_charged"
    _assert_stamped(doc["simulated_outcome"])
    _assert_stamped(doc["setups"][0]["outcome"])
    # bundle.json carries no outcome rows: unstamped.
    assert "row_basis" not in json.loads(
        (tmp_path / "bundle.json").read_text())
    sidecar = json.loads(
        (tmp_path / "row_basis.json").read_text())
    assert sidecar["row_basis"] == doc["row_basis"]
    assert "row_basis[" in \
        (tmp_path / "bundle.html").read_text()
    assert "row_basis[" in \
        (tmp_path / "setup_pb.html").read_text()
    # Idempotent; a foreign basis line refuses relabel
    # and validate-all-then-write leaves files untouched.
    assert ns["_stamp_bundle"](tmp_path) is None
    before = (tmp_path / "run_record.json").read_text()
    (tmp_path / "bundle.html").write_text(
        "<!-- row_basis[primary] spread_source=FAKE -->")
    assert "refusing to relabel" in \
        ns["_stamp_bundle"](tmp_path)
    assert (tmp_path / "run_record.json").read_text() == before
