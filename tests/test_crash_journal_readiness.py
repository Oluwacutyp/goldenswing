"""Crash-journal recovery (vertical/context/gate) +
fit-bundle readiness: roll-forward iff commit landed,
else roll-back; foreign modification refuses; readiness
names missing pieces and never fakes PASS."""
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


journal = _load("publish_journal")


def _crash_at(index):
    def hook(i, _name):
        if i == index:
            raise journal.SimulatedCrash()
    return hook


def test_publish_and_recover_none(tmp_path):
    (tmp_path / "a.json").write_bytes(b"old-a")
    journal.publish_files(tmp_path, [
        ("a.json", b"new-a"), ("b.json", b"new-b")])
    assert (tmp_path / "a.json").read_bytes() == b"new-a"
    assert (tmp_path / "b.json").read_bytes() == b"new-b"
    _rec = journal.recover_publish(tmp_path)
    assert _rec.pop("anchor_seq") == 1
    assert len(_rec.pop("anchor_head")) == 64
    assert _rec.pop("state_auth") == \
        "unauthenticated_no_key"
    assert _rec == {
        "action": "none", "files": [],
        "auth_mode": "no_journal",
        "freshness_mode": "no_journal",
        "journal_age_s": None,
        "anchor_mode": "in_dir_anchored[unauthenticated_no_key]+external_anchored[unauthenticated_no_key]+external_default_sibling"
            "+default_sibling_parent_restore_"
            "unprotected"}
    # Legacy lock persists by design: mixed-version
    # exclusion (never unlinked).
    assert (tmp_path / journal.LOCK_NAME).exists()
    assert not list(tmp_path.glob(".journal-*"))
    assert not (tmp_path / journal.JOURNAL_NAME).exists()


def test_crash_before_commit_rolls_back(tmp_path):
    (tmp_path / "a.json").write_bytes(b"old-a")
    (tmp_path / "commit.json").write_bytes(b"old-c")
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(tmp_path, [
            ("a.json", b"new-a"),
            ("created.json", b"new-x"),
            ("commit.json", b"new-c")],
            _crash_hook=_crash_at(1))
    # Half state visible, reader guard blocks.
    assert (tmp_path / "a.json").read_bytes() == b"new-a"
    assert journal.journal_blocks(tmp_path) is not None
    result = journal.recover_publish(tmp_path)
    assert result["action"] == "rolled_back"
    assert (tmp_path / "a.json").read_bytes() == b"old-a"
    assert (tmp_path / "commit.json").read_bytes() == b"old-c"
    assert not (tmp_path / "created.json").exists()
    assert journal.recover_publish(tmp_path)["action"] == "none"


def test_crash_after_commit_rolls_forward(tmp_path):
    (tmp_path / "a.json").write_bytes(b"old-a")
    (tmp_path / "commit.json").write_bytes(b"old-c")
    # Crash after commit swap but before cleanup: simulate
    # by crashing on last index.
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(tmp_path, [
            ("a.json", b"new-a"),
            ("commit.json", b"new-c")],
            _crash_hook=_crash_at(1))
    result = journal.recover_publish(tmp_path)
    assert result["action"] == "rolled_forward"
    assert (tmp_path / "a.json").read_bytes() == b"new-a"
    assert (tmp_path / "commit.json").read_bytes() == b"new-c"


def test_foreign_modification_refuses_journal_kept(tmp_path):
    (tmp_path / "a.json").write_bytes(b"old-a")
    (tmp_path / "commit.json").write_bytes(b"old-c")
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(tmp_path, [
            ("a.json", b"new-a"),
            ("commit.json", b"new-c")],
            _crash_hook=_crash_at(0))
    (tmp_path / "a.json").write_bytes(b"foreign")
    with pytest.raises(journal.PublishRefused,
                       match="foreign"):
        journal.recover_publish(tmp_path)
    assert (tmp_path / journal.JOURNAL_NAME).exists()
    with pytest.raises(journal.PublishRefused,
                       match="recovery owed"):
        journal.publish_files(tmp_path, [("a.json", b"x")])


def test_orphans_cleaned_targets_untouched(tmp_path):
    (tmp_path / "a.json").write_bytes(b"old-a")
    (tmp_path / ".journal-stage-0123456789abcdef-a.json") \
        .write_bytes(b"orphan")
    result = journal.recover_publish(tmp_path)
    assert result["action"] == "orphans_cleaned"
    assert (tmp_path / "a.json").read_bytes() == b"old-a"


def test_junk_journal_refuses(tmp_path):
    (tmp_path / journal.JOURNAL_NAME).write_text("{junk")
    with pytest.raises(journal.PublishRefused):
        journal.recover_publish(tmp_path)
    assert journal.journal_blocks(tmp_path) is not None


def test_gate_pair_crash_recovers(tmp_path):
    gate = _load("gate_evaluation")
    from goldenswing.forecast import governance
    verdict = governance.evaluate_gates(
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
    out = tmp_path / "verdict.json"
    # First publish lands.
    gate._write_verdict_with_basis(out, verdict)
    assert gate.validate_gate_basis_sidecar(out)
    # Crash a second publish mid-swap via journal directly:
    # verdict new, sidecar old -> reader blocks, recovery
    # rolls back to the validated pair.
    sidecar = gate._basis_sidecar_path(out)
    old_verdict = out.read_bytes()
    old_sidecar = sidecar.read_bytes()
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(tmp_path, [
            (out.name, b"{}"),
            (sidecar.name, b"{}")],
            _crash_hook=_crash_at(0))
    with pytest.raises(ValueError, match="recovery owed"):
        gate.validate_gate_basis_sidecar(out)
    assert journal.recover_publish(
        tmp_path)["action"] == "rolled_back"
    assert out.read_bytes() == old_verdict
    assert sidecar.read_bytes() == old_sidecar
    assert gate.validate_gate_basis_sidecar(out)


def test_context_reader_blocks_journal(tmp_path):
    ctx = _load("measure_context_maps")
    path = tmp_path / "context_maps.json"
    path.write_text("{}")
    with pytest.raises(journal.SimulatedCrash):
        journal.publish_files(tmp_path, [
            ("context_maps.json", b"{}"),
            ("commit.json", b"{}")],
            _crash_hook=_crash_at(0))
    with pytest.raises(ValueError, match="recovery owed"):
        ctx.load_context_maps(path)


def test_readiness_names_everything_missing():
    fit = _load("fit_bundle_readiness")
    report = fit.readiness(environ={})
    assert report["ready"] is False
    assert report["missing_or_blocked"] == [
        "mt5_export", "identity_key", "demo_first",
        "fresh_gate"]
    assert report["forecast_status"] == "BLOCKED"
    assert report["live_allowed"] is False
    assert report["promotion_authorized"] is False


def test_readiness_key_present_never_echoed(tmp_path):
    fit = _load("fit_bundle_readiness")
    secret = "k" * 40
    gate = tmp_path / "gate.json"
    gate.write_text(json.dumps(
        {"status": "BLOCKED", "live_allowed": False}))
    report = fit.readiness(
        gate_verdict=gate,
        environ={"GS_TERMINAL_IDENTITY_KEY": secret})
    assert report["pieces"]["identity_key"]["status"] \
        == "present"
    assert secret not in json.dumps(report)
    assert report["pieces"]["fresh_gate"]["status"] \
        == "blocked"
    assert report["ready"] is False


def test_readiness_cli_exit_codes(capsys):
    fit = _load("fit_bundle_readiness")
    assert fit.main([]) == 3
    assert fit.main(["--export", "a", "--export", "b"]) == 2
    assert fit.main(["--export", " "]) == 2


def test_crash_before_journal_recovers(tmp_path):
    # Lock+orphans, no journal: flock died with process.
    (tmp_path / "a.json").write_bytes(b"old-a")
    (tmp_path / journal.LOCK_NAME).write_bytes(b"")
    (tmp_path / ".journal-stage-0123456789abcdef-a.json") \
        .write_bytes(b"orphan")
    (tmp_path / ".journal-tmp-0123456789abcdef") \
        .write_bytes(b"orphan")
    (tmp_path / ".journal-stage-important-notes") \
        .write_bytes(b"user file, not an orphan")
    result = journal.recover_publish(tmp_path)
    assert result["action"] == "orphans_cleaned"
    assert (tmp_path / ".journal-stage-important-notes") \
        .exists()
    journal.publish_files(tmp_path, [("a.json", b"new-a")])
    assert (tmp_path / "a.json").read_bytes() == b"new-a"


def test_readiness_forged_gate_demo_blocked(tmp_path):
    fit = _load("fit_bundle_readiness")
    gate = tmp_path / "gate.json"
    gate.write_text(
        '{"status":"blocked","status":"live",'
        '"live_allowed":true,"blockers":[]}')
    demo = tmp_path / "demo.json"
    demo.write_text(json.dumps({
        "status": "complete", "proof_level": "live_terminal",
        "environment": "real",
        "demo_first": {"required": True, "satisfied": True,
                       "scope":
                       "demo_bundle_reverified_bound"}}))
    report = fit.readiness(
        gate_verdict=gate, terminal_verdict=demo,
        environ={"GS_TERMINAL_IDENTITY_KEY": "k" * 40})
    assert report["pieces"]["fresh_gate"]["status"] \
        == "blocked"
    assert report["pieces"]["demo_first"]["status"] \
        == "blocked"
    assert report["ready"] is False
