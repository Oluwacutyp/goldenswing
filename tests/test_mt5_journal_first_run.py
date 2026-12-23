"""First-run journal: missing mt5_journal.jsonl must never
kill startup (live bug 2026-12-23, fresh MT5 reinstall).

Bare filename = no explicit directory -> canonical data/
regardless of cwd; parent+file created safely; existing
journal preserved; corrupt distinct from missing; sibling
state (risk/symbol-map/cache) missing = first run.
"""
import importlib.util
import json
from pathlib import Path

import pytest

from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.mt5_runner import DATA_DIR, MT5RunnerConfig
from goldenswing.live.monitor import LiveStats
from goldenswing.live.reconcile import (
    _closed_trade_ids, _has_reconnection_marker,
    _open_trade_ids, _unresolved_divergences)


def _run_mt5_mod():
    spec = importlib.util.spec_from_file_location(
        "run_mt5_first_run",
        Path(__file__).resolve().parent.parent
        / "scripts" / "run_mt5.py")
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_bare_journal_anchors_data_dir_regardless_cwd(tmp_path,
                                                      monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = MT5RunnerConfig(journal_path="mt5_journal.jsonl",
                          risk_state_path="mt5_risk_state.json",
                          kill_switch_path="mt5_KILL")
    assert cfg.journal_path == DATA_DIR / "mt5_journal.jsonl"
    assert cfg.risk_state_path == DATA_DIR / "mt5_risk_state.json"
    assert cfg.kill_switch_path == DATA_DIR / "mt5_KILL"
    assert not (tmp_path / "mt5_journal.jsonl").exists()


def test_supervisor_engine_agree_on_bare_journal(tmp_path,
                                                 monkeypatch):
    monkeypatch.chdir(tmp_path)
    mod = _run_mt5_mod()
    argv = ["--journal", "mt5_journal.jsonl"]
    assert mod._engine_journal_path("mt5_journal.jsonl") == \
        DATA_DIR / "mt5_journal.jsonl"
    assert mod._journal_dir_from_argv(argv) == DATA_DIR
    assert mod._journal_file_from_argv(
        argv, mod._journal_dir_from_argv(argv)) == \
        DATA_DIR / "mt5_journal.jsonl"


def test_explicit_relative_with_dir_still_pins_cwd(tmp_path,
                                                   monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = MT5RunnerConfig(journal_path="rel/j.jsonl")
    assert cfg.journal_path == tmp_path / "rel/j.jsonl"


def test_fresh_missing_parent_and_file_created(tmp_path):
    path = tmp_path / "deep" / "deeper" / "mt5_journal.jsonl"
    journal = TradeJournal(path)
    assert path.is_file()
    assert journal.records() == []
    journal.log_note("first run")
    assert "first run" in path.read_text(encoding="utf-8")


def test_existing_journal_preserved_not_truncated(tmp_path):
    path = tmp_path / "mt5_journal.jsonl"
    path.write_text('{"type":"note","text":"keep me"}\n',
                    encoding="utf-8")
    journal = TradeJournal(path)
    assert "keep me" in path.read_text(encoding="utf-8")
    assert journal.records()[0]["text"] == "keep me"


def test_corrupt_distinct_from_missing(tmp_path):
    path = tmp_path / "mt5_journal.jsonl"
    path.write_text("not json\n{\"type\":\"note\"}\n",
                    encoding="utf-8")
    journal = TradeJournal(path)
    records, bad = journal.records_with_health()
    assert len(records) == 1 and bad == 1
    # Corrupt content untouched by open.
    assert path.read_text(encoding="utf-8").startswith("not json")


def test_directory_squatting_fails_named(tmp_path):
    path = tmp_path / "mt5_journal.jsonl"
    path.mkdir()
    with pytest.raises(OSError, match="journal path"):
        TradeJournal(path)


def test_startup_readers_missing_is_empty(tmp_path):
    missing = str(tmp_path / "mt5_journal.jsonl")
    assert _open_trade_ids(missing) == {}
    assert _unresolved_divergences(missing) == {}
    assert _closed_trade_ids(missing) == set()
    assert _has_reconnection_marker(missing, "2026-01-01") is False
    assert LiveStats.from_journal(missing).trades == 0


def test_sibling_state_missing_is_first_run(tmp_path):
    from goldenswing.execution.risk import RiskConfig, RiskGuards
    guards = RiskGuards(tmp_path / "mt5_risk_state.json",
                        RiskConfig(),
                        kill_switch_path=tmp_path / "mt5_KILL")
    assert guards.load_error is None
    # Corrupt risk state is NOT first run: fail-closed halt.
    (tmp_path / "mt5_risk_state.json").write_text(
        "{broken", encoding="utf-8")
    guards2 = RiskGuards(tmp_path / "mt5_risk_state.json",
                         RiskConfig(),
                         kill_switch_path=tmp_path / "mt5_KILL")
    assert guards2.load_error is not None
