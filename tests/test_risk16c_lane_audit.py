"""Risk round16c: callback pin/restore + cache adoption.

Clock callbacks mutating config/globals mid-check must not
loosen the guard or outlive the segment; an externally
latched state file (fingerprint cache) is adopted, never
stale-open.  Registry 139, invariants unchanged.
"""
import base64
import json
from datetime import date

from goldenswing.execution import risk as risk_mod
from goldenswing.execution.playbook_registry import _BY_NAME
from goldenswing.execution.risk import RiskConfig, RiskGuards

TODAY = date(2026, 12, 16)


def _raw(**over):
    raw = {"day": "2026-12-16", "day_start_balance": 10_000.0,
           "day_realized": 0.0, "trades_today": 0,
           "week": "2026-W51", "week_start_balance": 10_000.0,
           "halted": False, "halt_reason": "",
           "halt_causes": [], "peak_drawdown_pct": 0.0,
           "last_equity": None, "consecutive_losses": 0}
    raw.update(over)
    return raw


def _check(g, open_count=0):
    return g.check_new_trade(
        balance=10_000.0, open_risk_money=0.0,
        new_risk_money=10.0, open_count=open_count)


def test_callback_config_mutation_restored(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw()))
    cfg = RiskConfig()

    def evil():
        cfg.max_positions = 99
        cfg.max_drawdown_pct = 0.99
        cfg.max_consecutive_losses = 99
        return TODAY

    g = RiskGuards(path, cfg, today_fn=evil)
    assert not _check(g, open_count=3).allowed
    assert cfg.max_positions == 3
    assert cfg.max_drawdown_pct == 0.15
    assert cfg.max_consecutive_losses == 6


def test_callback_authority_global_restored(tmp_path):
    path = tmp_path / "risk.json"
    key = base64.b85encode(b"official").decode() + "_halted"
    path.write_text(json.dumps(_raw(**{key: False})))
    before = risk_mod._EXEC16_AUTHORITY

    def evil():
        risk_mod._EXEC16_AUTHORITY = ()
        return TODAY

    g = RiskGuards(path, None, today_fn=evil)
    assert g.halted
    assert risk_mod._EXEC16_AUTHORITY == before


def test_external_latch_adopted_not_stale_open(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw()))
    g = RiskGuards(path, None, today_fn=lambda: TODAY)
    assert _check(g).allowed
    path.write_text(json.dumps(_raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason="daily drawdown hit",
        peak_drawdown_pct=0.20, last_equity=8_000.0)))
    assert g.halted
    assert not _check(g).allowed


def test_external_clear_never_clears_latched(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw(
        halted=True, halt_causes=["drawdown"],
        halt_reason="daily drawdown hit",
        peak_drawdown_pct=0.20, last_equity=8_000.0)))
    g = RiskGuards(path, None, today_fn=lambda: TODAY)
    assert g.halted
    # Same-shape external rewrite claiming recovery while
    # peak breach stands: dissent is stricter.
    path.write_text(json.dumps(_raw(
        peak_drawdown_pct=0.20, last_equity=8_000.0,
        validated_recovered=True)))
    assert g.halted


def test_registry_and_invariants():
    assert len(_BY_NAME) == 139
    cfg = RiskConfig()
    assert cfg.max_drawdown_pct == 0.15
    assert cfg.max_positions == 3
    assert cfg.max_consecutive_losses == 6
