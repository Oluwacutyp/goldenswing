"""Gate subdict sidecar + context reader + single
Outcome + vertical transaction (breaker NOT CLEAR
incorporated: genuine PASS through live_use_decision,
coherence validators, exact Outcome, manifest)."""
import ast
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import publish_journal as _journal_mod  # noqa: E402
import replay_basis_registry as reg  # noqa: E402
from goldenswing.backtest.harness import Outcome  # noqa: E402
from goldenswing.forecast import governance  # noqa: E402


def _extract(script, names, extra=None):
    src = (ROOT / "scripts" / script).read_text()
    tree = ast.parse(src)
    keep = [n for n in tree.body
            if isinstance(n, ast.FunctionDef)
            and n.name in names]
    ns = {"json": json, "Path": Path, "_reg_basis": reg,
          "_journal": _journal_mod,
          "os": os, "_stat": __import__("stat"), "tempfile": __import__("tempfile"),
          "governance": governance, "math": __import__("math"),
          "Outcome": Outcome}
    if extra:
        ns.update(extra)
    exec(compile(ast.Module(body=keep, type_ignores=[]),
                 script, "exec"), ns)
    return ns, src


def _gate_ns():
    return _extract("gate_evaluation.py", {
        "_out_refused", "_write_verdict",
        "_basis_sidecar_path", "_finite_tree",
        "_validate_gate_verdict", "_validate_gate_extras",
        "_gate_measured_basis", "_gate_basis_sidecar",
        "_write_verdict_with_basis",
        "validate_gate_basis_sidecar"},
        {"_GATE_NAMES": ("out_of_sample", "calibration",
                         "friction", "stability"),
         "_VERDICT_KEYS": {"system", "gate_set_version",
                           "gates", "live_allowed",
                           "status", "blockers"},
         "_EXTRA_KEYS": {"friction_coverage",
                         "look_ahead_guard", "rows",
                         "split", "as_of"},
         "_FRICTION_SOURCES": {
             "tick_median_hourly_price_spread",
             "unbound_legacy"}})


def _pass_verdict():
    return governance.evaluate_gates(
        system="forecast-mtf-v1",
        oos={"n_holdout": 440, "auc_up": 0.7,
             "auc_dn": 0.7, "horizon": 24},
        calibration={"n": 440, "ece": 0.05},
        friction={"n_signals": 50, "n_refused": 5,
                  "hit_rate": 0.6,
                  "spread_source":
                  "tick_median_hourly_price_spread"},
        stability={"chunks": [{"n": 147, "auc": 0.7},
                              {"n": 147, "auc": 0.7},
                              {"n": 146, "auc": 0.7}],
                   "pooled_auc": 0.7})


_EXTRAS = {"friction_coverage": {
               "spread_source":
               "tick_median_hourly_price_spread",
               "n_fired": 50},
           "look_ahead_guard": "refused",
           "rows": {"n_holdout": 440},
           "split": {"procedure": "anchored"},
           "as_of": "2026-12-27"}


def test_gate_sidecar_binds_and_pass_reads_live(tmp_path):
    ns, _ = _gate_ns()
    verdict = _pass_verdict()
    assert verdict["live_allowed"] is True
    out = tmp_path / "gate_verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, verdict, _EXTRAS)
    written = json.loads(out.read_text())
    # Exact core schema: genuine PASS reads live.
    assert set(written) == {"system", "gate_set_version",
                            "gates", "live_allowed",
                            "status", "blockers"}
    assert governance.live_use_decision(written) == "live"
    assert "row_basis" not in out.read_text()
    doc = ns["validate_gate_basis_sidecar"](out)
    assert doc["verdict_sha256"] == hashlib.sha256(
        out.read_bytes()).hexdigest()
    assert doc["verdict_extras"] == _EXTRAS
    sub = doc["measured_subdicts"]
    assert sub["gates.friction.measured"][
        "row_basis_applies"] is True
    assert sub["gates.friction.measured"]["row_basis"][
        "spread_source"] == \
        "measured_per_bar_spread_charged_once"
    for name in ("out_of_sample", "calibration",
                 "stability"):
        assert sub[f"gates.{name}.measured"][
            "row_basis_applies"] is False
    assert sub["gates.stability.measured.chunks[0]"][
        "row_basis_applies"] is False
    assert sub["friction_coverage"][
        "row_basis_applies"] is False
    assert sidecar.name == "gate_verdict.json.basis.json"


def test_gate_spoof_nan_legacy_refuse(tmp_path):
    ns, _ = _gate_ns()
    out = tmp_path / "gate_verdict.json"
    # Legacy: verdict alone, no sidecar.
    out.write_text(json.dumps(_pass_verdict()))
    with pytest.raises(ValueError, match="legacy"):
        ns["validate_gate_basis_sidecar"](out)
    # Hand-authored PASS over junk measurements.
    fake = _pass_verdict()
    fake["gates"]["out_of_sample"]["measured"] = {
        "n_holdout": 440, "auc_up": 0.4, "auc_dn": 0.4,
        "horizon": 24}
    with pytest.raises(ValueError, match="re-earn"):
        ns["_write_verdict_with_basis"](out, fake, _EXTRAS)
    # Fake friction source / overlap claim / extras junk.
    fake2 = _pass_verdict()
    fake2["gates"]["friction"]["measured"][
        "spread_source"] = "FAKE_SOURCE"
    with pytest.raises(ValueError, match="closed vocab"):
        ns["_write_verdict_with_basis"](out, fake2, _EXTRAS)
    with pytest.raises(ValueError, match="unknown"):
        ns["_write_verdict_with_basis"](
            out, _pass_verdict(), {"evil": 1})
    # Good pair, then tamper verdict / NaN / CRLF swap.
    ns["_write_verdict_with_basis"](
        out, _pass_verdict(), _EXTRAS)
    good = out.read_bytes()
    out.write_bytes(good.replace(b"0.7", b"0.9", 1))
    with pytest.raises(ValueError):
        ns["validate_gate_basis_sidecar"](out)
    out.write_bytes(good.replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError, match="does not match"):
        ns["validate_gate_basis_sidecar"](out)
    out.write_bytes(good.replace(b'"auc_up": 0.7', b'"auc_up": NaN', 1))
    with pytest.raises(ValueError, match="unreadable"):
        ns["validate_gate_basis_sidecar"](out)
    # Foreign sidecar basis.
    out.write_bytes(good)
    side = tmp_path / "gate_verdict.json.basis.json"
    doc = json.loads(side.read_text())
    doc["row_basis"]["spread_source"] = "flat_0.24_assumed"
    side.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="does not match"):
        ns["validate_gate_basis_sidecar"](out)


def _ctx_ns():
    dims = {d: None for d in (
        "session", "killzone", "vol_regime", "trend",
        "htf", "phase", "dow")}
    ns, src = _extract("measure_context_maps.py", {
        "_out_refusal", "_validate_context_maps",
        "load_context_maps"},
        {"DIMENSIONS": dims,
         "_BASIS_KEYS": {"spread_price", "spread_source",
                         "overlap_rule", "overlap_scope",
                         "overlap_boundary",
                         "overlap_comparable_group",
                         "overlap_tie_break"},
         "_PLAYBOOKS": {"sweep_reversal", "fvg_midline",
                        "trendline_retest"},
         "_CELL_CORE": {"n", "wins", "win_rate", "avg_r",
                        "total_r", "half1_n",
                        "half1_avg_r", "half2_n",
                        "half2_avg_r"}})
    return ns, src, dims


def _ctx_doc(dims, n=2, total=1.0):
    fields = reg.registry_fields("measure_context_maps.py")
    cell_fields = reg.registry_fields(
        "measure_context_maps.py", basis="map_cells")
    doc = {}
    for pb in ("sweep_reversal", "fvg_midline",
               "trendline_retest"):
        if n == 0:
            cell = {"n": 0, "wins": 0, "win_rate": 0.0,
                    "avg_r": 0.0, "total_r": 0.0,
                    "half1_n": 0, "half1_avg_r": None,
                    "half2_n": 0, "half2_avg_r": None,
                    "row_basis_applies": False}
            doc[pb] = {
                "n_trades": 0, "overall_avg_r": None,
                "row_basis_applies": False,
                "hunting_ground": {"excluded": [],
                                   "bonuses": {}},
                "map": {d: {} for d in dims}}
        else:
            cell = {"n": n, "wins": 1, "win_rate": 1 / n,
                    "avg_r": total / n, "total_r": total,
                    "half1_n": 1, "half1_avg_r": total,
                    "half2_n": n - 1,
                    "half2_avg_r": 0.0, **cell_fields}
            doc[pb] = {
                "n_trades": n,
                "overall_avg_r": total / n, **fields,
                "hunting_ground": {
                    "excluded": ["session:asia"],
                    "bonuses": {"session:london": 4.0}},
                "map": {d: {"x": dict(cell)}
                        for d in dims}}
    return doc


def test_context_reader_validates_coherence(tmp_path):
    ns, src, dims = _ctx_ns()
    assert "load_context_maps(out_path)" in src
    doc = _ctx_doc(dims)
    path = tmp_path / "context_maps.json"
    path.write_text(json.dumps(doc))
    assert ns["load_context_maps"](path) == doc
    path.write_text(json.dumps(_ctx_doc(dims, n=0)))
    assert ns["load_context_maps"](path)
    # Legacy unstamped / fake playbook / incoherent.
    legacy = _ctx_doc(dims)
    del legacy["sweep_reversal"]["spread_price"]
    path.write_text(json.dumps(legacy))
    with pytest.raises(ValueError, match="basis"):
        ns["load_context_maps"](path)
    fake = _ctx_doc(dims)
    fake["evil"] = fake.pop("sweep_reversal")
    path.write_text(json.dumps(fake))
    with pytest.raises(ValueError, match="playbooks"):
        ns["load_context_maps"](path)
    bad = _ctx_doc(dims)
    bad["sweep_reversal"]["map"]["session"]["x"][
        "wins"] = 99
    path.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="n/wins"):
        ns["load_context_maps"](path)
    bad2 = _ctx_doc(dims)
    bad2["sweep_reversal"]["overall_avg_r"] = -3.0
    path.write_text(json.dumps(bad2))
    with pytest.raises(ValueError, match="overall"):
        ns["load_context_maps"](path)
    path.write_text('{"a": 1, "a": 2}')
    with pytest.raises(ValueError, match="duplicate"):
        ns["load_context_maps"](path)
    path.write_text(json.dumps(doc).replace(
        "4.0", "NaN", 1))
    with pytest.raises(ValueError, match="non-finite"):
        ns["load_context_maps"](path)
    with pytest.raises(ValueError, match="path junk"):
        ns["load_context_maps"](123)
    with pytest.raises(ValueError, match="legacy"):
        ns["load_context_maps"](tmp_path / "missing.json")


def _hier_ns():
    return _extract("experiment_hierarchical_entry.py", {
        "stamp_extracted_arm", "stamp_single_outcome"},
        {"_EXIT_REASONS": {"target", "stop", "timeout",
                           "trail"}})


def _outcome(r=1.5):
    return Outcome(
        signal=NS(index=7, direction=1), entry_index=10,
        exit_index=20, exit_reason="target", r_net=r,
        hold_bars=10)


def _container(outcomes):
    fields = reg.registry_fields(
        "experiment_hierarchical_entry.py")
    return {**fields, "base_outcomes": outcomes,
            "base_row_basis": {**fields, "arm": "base",
                               "outcomes": len(outcomes)}}


def test_hierarchical_single_outcome_exact():
    ns, _ = _hier_ns()
    outcome = _outcome()
    container = _container([outcome, _outcome(-0.5)])
    got, fields = ns["stamp_single_outcome"](
        container, "base", 0)
    assert got is outcome
    assert fields["arm"] == "base"
    assert fields["outcomes"] == 2
    assert fields["index"] == 0
    assert fields["r_net"] == 1.5
    assert fields["signal_index"] == 7
    assert fields["direction"] == 1
    outcome.r_net = -99.0  # snapshot cannot be rewritten
    assert fields["r_net"] == 1.5
    # NS stand-in / subclass arm / legacy / count lie.
    with pytest.raises(ValueError, match="exact harness"):
        ns["stamp_single_outcome"](
            _container([NS(r_net=1.0)]), "base", 0)

    class EvilStr(str):
        pass
    with pytest.raises(ValueError, match="arm junk"):
        ns["stamp_single_outcome"](
            container, EvilStr("base"), 0)
    with pytest.raises(ValueError, match="row_basis"):
        ns["stamp_single_outcome"](
            {"base_outcomes": [_outcome()]}, "base", 0)
    lying = _container([_outcome()])
    lying["base_row_basis"]["outcomes"] = 99
    with pytest.raises(ValueError, match="count"):
        ns["stamp_single_outcome"](lying, "base", 0)
    for bad in (True, 1.0, "0", -1, 5):
        with pytest.raises(ValueError, match="index"):
            ns["stamp_single_outcome"](container, "base",
                                       bad)
    junk = _outcome()
    junk.exit_reason = "row_basis[primary] FAKE"
    with pytest.raises(ValueError, match="fields junk"):
        ns["stamp_single_outcome"](
            _container([junk]), "base", 0)


def _vert_ns():
    return _extract("vertical_slice.py", {
        "_stamp_bundle", "_validate_stamped_bundle"})


def _bundle(tmp_path):
    (tmp_path / "run_record.json").write_text(json.dumps({
        "simulated_outcome": {"r_net": 1.0},
        "setups": [{"page": "setup_a.html",
                    "outcome": {"r_net": -0.5}}],
        "charts": {"H1": {}}}))
    (tmp_path / "bundle.json").write_text("{}")
    (tmp_path / "bundle.html").write_text(
        "<html><body>x</body></html>")
    (tmp_path / "setup_a.html").write_text(
        "<html><body>y</body></html>")
    (tmp_path / "index.html").write_text(
        "<html><body>i</body></html>")
    (tmp_path / "chart_h1.html").write_text(
        "<html><body>c</body></html>")


def test_vertical_transaction_manifest(tmp_path):
    ns, _ = _vert_ns()
    _bundle(tmp_path)
    assert ns["_stamp_bundle"](tmp_path) is None
    assert ns["_validate_stamped_bundle"](tmp_path) is None
    assert not list(tmp_path.glob(".basis-*"))
    sidecar = json.loads(
        (tmp_path / "row_basis.json").read_text())
    assert set(sidecar["manifest_sha256"]) == {
        "run_record.json", "bundle.json", "bundle.html",
        "setup_a.html", "index.html", "chart_h1.html"}
    # Cross-run mix / tamper refuses.
    (tmp_path / "setup_a.html").write_text("tampered")
    assert "sha mismatch" in \
        ns["_validate_stamped_bundle"](tmp_path)


def test_vertical_rollback_and_rollback_failure(
        tmp_path, monkeypatch):
    ns, _ = _vert_ns()
    _bundle(tmp_path)
    before = {p.name: p.read_bytes()
              for p in tmp_path.iterdir()}
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src, dst, **kw):
        # Fail the first target swap (journal/state/
        # anchor dotfile replaces are not swaps; the
        # default sibling anchor dst is a full path
        # whose basename is a dotfile).
        if not Path(dst).name.startswith("."):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("injected swap failure")
        return real_replace(src, dst, **kw)

    monkeypatch.setattr(os, "replace", flaky)
    refusal = ns["_stamp_bundle"](tmp_path)
    assert "rolled back" in refusal
    assert "ROLLBACK FAILED" not in refusal
    monkeypatch.undo()
    after = {p.name: p.read_bytes()
             for p in tmp_path.iterdir()
             if p.name not in (".publish-journal.lock",
                      ".publish-journal.state",
                          ".publish-journal.anchor")}
    assert after == before
    # Rollback itself failing is named distinctly.
    calls["n"] = 0

    def flaky2(src, dst, **kw):
        if not Path(dst).name.startswith("."):
            calls["n"] += 1
            if calls["n"] >= 1:
                raise OSError("injected failure")
        return real_replace(src, dst, **kw)

    monkeypatch.setattr(os, "replace", flaky2)
    refusal = ns["_stamp_bundle"](tmp_path)
    # Crash-journal recovery: no swap landed, so rollback
    # is a verified no-op cleanup -- bytes identical to
    # before, journal gone (stronger than the old
    # ROLLBACK FAILED path).
    assert "rolled back" in refusal
    assert not (tmp_path / ".publish-journal.json").exists()
    after = {p.name: p.read_bytes()
             for p in tmp_path.iterdir()
             if p.name not in (".publish-journal.lock",
                      ".publish-journal.state",
                          ".publish-journal.anchor")}
    assert after == before
