"""anchor_mode caller surfacing + legacy migration
alarm: alarms classified, missing mode alarms,
read-only anchor_status, gate/vertical sidecars bind
publish_anchor_pre (tamper refuses), context publish
returns mode/alarms, readers surface on stderr."""
import ast
import io
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import publish_journal as journal  # noqa: E402
import replay_basis_registry as reg  # noqa: E402
from goldenswing.forecast import governance  # noqa: E402

KEY = b"k" * 40


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for name in ("GS_PUBLISH_JOURNAL_KEY",
                 "GS_TERMINAL_IDENTITY_KEY",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED",
                 "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND",
                 "GS_PUBLISH_JOURNAL_ALLOW_STALE",
                 "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK",
                 "GS_PUBLISH_JOURNAL_ANCHOR_PATH"):
        monkeypatch.delenv(name, raising=False)


def _extract(script, names, extra=None):
    src = (ROOT / "scripts" / script).read_text()
    tree = ast.parse(src)
    keep = [n for n in tree.body
            if isinstance(n, ast.FunctionDef)
            and n.name in names]
    ns = {"json": json, "Path": Path, "_reg_basis": reg,
          "_journal": journal, "os": os,
          "governance": governance,
          "_stat": __import__("stat"),
          "math": __import__("math")}
    if extra:
        ns.update(extra)
    exec(compile(ast.Module(body=keep, type_ignores=[]),
                 script, "exec"), ns)
    return ns, src


def _pub(d, val=b"v1", **kw):
    d.mkdir(parents=True, exist_ok=True)
    return journal.publish_files(
        d, [("a.json", val), ("commit.json", val)], **kw)


def test_alarm_classifier():
    clean = ("in_dir_anchored[hmac]+external_anchored"
             "[hmac]+external_default_sibling"
             "+default_sibling_parent_restore_"
             "unprotected")
    # Default sibling alone is parent-restore
    # unprotected: named alarm, never clean.
    assert journal.anchor_alarms(clean) == [
        "default_sibling_parent_restore_unprotected"]
    assert journal.anchor_alarms(
        "external_default_sibling_migration_unverified"
    ) == ["migration_unverified"]
    assert "genesis_unverified" in journal.anchor_alarms(
        "anchor_genesis_unverified+external_default_sibling")
    assert "override" in journal.anchor_alarms(
        "external_missing_override_env_persistent"
        "+allow_rollback_env_armed")
    assert "in_dir_only" in journal.anchor_alarms(
        "external_optout_in_dir_only")


def test_missing_mode_is_alarm():
    for junk in (None, "", "  ", 7, {}):
        assert journal.anchor_alarms(junk) == [
            "anchor_mode_missing"]


def test_surface_writes_alarm_lines():
    buf = io.StringIO()
    alarms = journal.surface_anchor(
        "x_migration_unverified", where="t", stream=buf)
    assert alarms == ["migration_unverified"]
    assert "ANCHOR-ALARM t: migration_unverified" \
        in buf.getvalue()
    buf2 = io.StringIO()
    assert journal.surface_anchor(
        "in_dir_anchored+external_anchored",
        stream=buf2) == []
    assert buf2.getvalue() == ""


def test_status_genesis_read_only(tmp_path):
    d = tmp_path / "pub"
    d.mkdir()
    st = journal.anchor_status(d, key=KEY)
    assert st["blocked"] is None
    assert "genesis_unverified" in st["alarms"]
    # Read-only: no state/anchor/sibling created.
    assert list(d.iterdir()) == []
    assert list(tmp_path.iterdir()) == [d]


def test_status_anchored_clean(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    st = journal.anchor_status(d, key=KEY)
    assert st["blocked"] is None
    assert st["alarms"] == [
        "default_sibling_parent_restore_unprotected"]
    assert "external_anchored" in st["anchor_mode"]


def test_status_blocked_on_deletion(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    os.unlink(d / journal.STATE_NAME)
    os.unlink(d / journal.ANCHOR_NAME)
    st = journal.anchor_status(d, key=KEY)
    assert st["blocked"] and "state missing" in st["blocked"]
    assert st["alarms"] == ["anchor_refused"]


def test_status_journal_present_blocked(tmp_path):
    d = tmp_path / "pub"
    _pub(d, key=KEY)

    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(
            d, [("a.json", b"v2"), ("commit.json", b"v2")],
            key=KEY, _crash_hook=hook)
    st = journal.anchor_status(d, key=KEY)
    assert st["blocked"]
    assert st["alarms"] == ["journal_present"]


def test_status_optout_alarms(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ANCHOR_PATH", "none")
    d = tmp_path / "pub"
    _pub(d, key=KEY)
    st = journal.anchor_status(d, key=KEY)
    assert "in_dir_only" in st["alarms"]


def _gate_ns():
    return _extract("gate_evaluation.py", {
        "_out_refused", "_basis_sidecar_path",
        "_finite_tree", "_validate_gate_verdict",
        "_validate_gate_extras", "_gate_measured_basis",
        "_gate_basis_sidecar", "_write_verdict_with_basis",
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


def _verdict():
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


def test_gate_sidecar_binds_pre_and_alarms(
        tmp_path, capsys):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    doc = json.loads(sidecar.read_text())
    pre = doc["publish_anchor_pre"]
    assert "genesis_unverified" in pre["alarms"]
    assert pre["alarms"] == journal.anchor_alarms(
        pre["anchor_mode"])
    assert "ANCHOR-ALARM gate-pre" in \
        capsys.readouterr().err
    doc2 = ns["validate_gate_basis_sidecar"](out)
    assert doc2["publish_anchor_pre"] == pre
    err = capsys.readouterr().err
    assert "gate-sidecar-pre" in err


def test_gate_sidecar_pre_tamper_refuses(tmp_path):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    doc = json.loads(sidecar.read_text())
    doc["publish_anchor_pre"]["alarms"] = []
    sidecar.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="alarms"):
        ns["validate_gate_basis_sidecar"](out)


def test_gate_legacy_sidecar_alarms_not_silent(
        tmp_path, capsys):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    doc = json.loads(sidecar.read_text())
    del doc["publish_anchor_pre"]
    sidecar.write_text(json.dumps(doc))
    capsys.readouterr()
    # Pre deleted while post carries seq: mixed
    # generations refuse, never silent legacy.
    with pytest.raises(ValueError, match="mixed"):
        ns["validate_gate_basis_sidecar"](out)
    assert "anchor_mode_missing" in capsys.readouterr().err


def _ctx_ns():
    dims = {d: None for d in (
        "session", "killzone", "vol_regime", "trend",
        "htf", "phase", "dow")}
    ns, src = _extract("measure_context_maps.py", {
        "_out_refusal", "_validate_context_maps",
        "publish_context_maps", "load_context_maps"},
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


def _ctx_doc(dims):
    fields = reg.registry_fields("measure_context_maps.py")
    doc = {}
    for pb in ("sweep_reversal", "fvg_midline",
               "trendline_retest"):
        doc[pb] = {
            "n_trades": 0, "overall_avg_r": None,
            "row_basis_applies": False,
            "hunting_ground": {"excluded": [],
                               "bonuses": {}},
            "map": {d: {} for d in dims}}
    assert fields  # registry reachable
    return doc


def test_context_publish_returns_mode(tmp_path, capsys):
    ns, src, dims = _ctx_ns()
    assert "surface_anchor" in src
    path = tmp_path / "context_maps.json"
    res = ns["publish_context_maps"](path, _ctx_doc(dims))
    assert res["anchor_mode"]
    assert isinstance(res["alarms"], list)
    assert ns["load_context_maps"](path)


def test_context_optout_alarm_returned(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ANCHOR_PATH", "none")
    ns, _src, dims = _ctx_ns()
    path = tmp_path / "context_maps.json"
    res = ns["publish_context_maps"](path, _ctx_doc(dims))
    assert "in_dir_only" in res["alarms"]
    assert "ANCHOR-ALARM context-publish" in \
        capsys.readouterr().err


def _bundle(d):
    (d / "run_record.json").write_text(json.dumps({
        "simulated_outcome": {"r_net": 1.0},
        "setups": [{"page": "setup_a.html",
                    "outcome": {"r_net": -0.5}}],
        "charts": {"H1": {}}}))
    (d / "bundle.json").write_text("{}")
    for name in ("bundle.html", "setup_a.html",
                 "index.html", "chart_h1.html"):
        (d / name).write_text("<html><body>x</body></html>")


def test_vertical_sidecar_binds_pre(tmp_path, capsys):
    ns, src = _extract("vertical_slice.py", {
        "_stamp_bundle", "_validate_stamped_bundle"})
    assert "surface_anchor" in src
    _bundle(tmp_path)
    assert ns["_stamp_bundle"](tmp_path) is None
    sidecar = json.loads(
        (tmp_path / "row_basis.json").read_text())
    pre = sidecar["publish_anchor_pre"]
    assert "genesis_unverified" in pre["alarms"]
    assert ns["_validate_stamped_bundle"](tmp_path) is None
    assert "bundle-sidecar-pre" in capsys.readouterr().err


def test_vertical_pre_tamper_refuses(tmp_path):
    ns, _ = _extract("vertical_slice.py", {
        "_stamp_bundle", "_validate_stamped_bundle"})
    _bundle(tmp_path)
    assert ns["_stamp_bundle"](tmp_path) is None
    sidecar = json.loads(
        (tmp_path / "row_basis.json").read_text())
    sidecar["publish_anchor_pre"]["alarms"] = []
    (tmp_path / "row_basis.json").write_text(
        json.dumps(sidecar))
    refusal = ns["_validate_stamped_bundle"](tmp_path)
    assert refusal and "publish_anchor_pre" in refusal


def test_callers_do_not_discard_mode():
    for name in ("gate_evaluation.py",
                 "measure_context_maps.py",
                 "vertical_slice.py"):
        src = (ROOT / "scripts" / name).read_text()
        assert "surface_anchor" in src, name
        assert "anchor_status" in src, name
        # No bare recover/publish call discarding mode.
        for line in src.splitlines():
            stripped = line.strip()
            assert not stripped.startswith(
                "_journal.recover_publish("), (name, line)
            assert not stripped.startswith(
                "_journal.publish_files("), (name, line)


def test_unauthenticated_and_grammar_alarm():
    assert "unauthenticated" in journal.anchor_alarms(
        "in_dir_anchored[unauthenticated_no_key]+"
        "external_anchored[unauthenticated_no_key]")
    assert journal.anchor_alarms("totally_clean") == [
        "anchor_mode_unknown"]
    assert "group_writable_parent" in \
        journal.anchor_alarms(
            "anchor_genesis_unverified+external_default"
            "_sibling_group_writable_parent")


def test_surface_enospc_non_raising():
    class Full:
        def write(self, _s):
            raise OSError("ENOSPC")
        def flush(self):
            raise OSError("ENOSPC")
    assert journal.surface_anchor(
        "x_migration_unverified", stream=Full()) == [
        "migration_unverified"]


def test_status_oserror_blocked(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("denied")
    monkeypatch.setattr(journal, "_load_state", boom)
    st = journal.anchor_status(tmp_path)
    assert st["blocked"] and "unreadable" in st["blocked"]
    assert st["alarms"] == ["anchor_unreadable"]


def test_gate_crash_recovery_artifact_readable(tmp_path):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    ns["_write_verdict_with_basis"](out, _verdict())

    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(tmp_path, [
            (out.name, b"{}"),
            (ns["_basis_sidecar_path"](out).name, b"{}")],
            _crash_hook=hook)
    # Writer recovers first; artifact must validate.
    ns["_write_verdict_with_basis"](out, _verdict())
    doc = ns["validate_gate_basis_sidecar"](out)
    assert doc["publish_anchor_post"]["alarms"] is not None


def test_gate_forged_clean_pre_refuses(tmp_path):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    sidecar = ns["_write_verdict_with_basis"](
        out, _verdict())
    doc = json.loads(sidecar.read_text())
    doc["publish_anchor_pre"] = {
        "anchor_mode": "clean", "alarms": [],
        "blocked": "state deleted"}
    sidecar.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="publish_anchor_pre"):
        ns["validate_gate_basis_sidecar"](out)


def test_vertical_crash_and_legacy(tmp_path, capsys):
    ns, _ = _extract("vertical_slice.py", {
        "_stamp_bundle", "_validate_stamped_bundle"})
    _bundle(tmp_path)
    assert ns["_stamp_bundle"](tmp_path) is None

    def hook(i, _n):
        raise journal.SimulatedCrash()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(tmp_path, [
            ("run_record.json", b"{}"),
            ("row_basis.json", b"{}")], _crash_hook=hook)
    assert ns["_stamp_bundle"](tmp_path) is None
    assert ns["_validate_stamped_bundle"](tmp_path) is None
    # Legacy: strip pre/post, alarm not brick.
    sidecar = json.loads(
        (tmp_path / "row_basis.json").read_text())
    del sidecar["publish_anchor_pre"]
    del sidecar["publish_anchor_post"]
    (tmp_path / "row_basis.json").write_text(
        json.dumps(sidecar))
    capsys.readouterr()
    assert ns["_validate_stamped_bundle"](tmp_path) is None
    assert "anchor_mode_missing" in capsys.readouterr().err


def test_reader_env_override_still_blocks(
        tmp_path, monkeypatch):
    ns, _ = _gate_ns()
    out = tmp_path / "verdict.json"
    ns["_write_verdict_with_basis"](out, _verdict())
    os.unlink(tmp_path / journal.STATE_NAME)
    monkeypatch.setenv(
        "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK", "1")
    with pytest.raises(ValueError):
        ns["validate_gate_basis_sidecar"](out)
