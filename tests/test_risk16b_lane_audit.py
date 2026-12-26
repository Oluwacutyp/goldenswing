"""Risk round16b: container config dress only tightens.

A dict/ChainMap/mappingproxy stating a looser limit
(max_positions 99, drawdown 0.99, streak 99) governed at
the looser value — container dress bypassed the
tighter-only rule every other dress obeys.  Tighter
container limits still bind; hard invariants stand.
"""
import json
from collections import ChainMap
from datetime import date
from types import MappingProxyType

import pytest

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


def _g(tmp_path, cfg=None, **over):
    path = tmp_path / "risk.json"
    path.write_text(json.dumps(_raw(**over)))
    return RiskGuards(path, cfg, today_fn=lambda: TODAY)


def _check(g, open_count=0):
    return g.check_new_trade(
        balance=10_000.0, open_risk_money=0.0,
        new_risk_money=10.0, open_count=open_count)


def _wrap(kind, field, value):
    if kind == "dict":
        return {field: value}
    if kind == "chainmap":
        return ChainMap({field: value})
    return MappingProxyType({field: value})


@pytest.mark.parametrize("kind", ["dict", "chainmap", "proxy"])
def test_container_loose_max_positions_never_loosens(
        tmp_path, kind):
    cfg = RiskConfig()
    cfg.max_positions = _wrap(kind, "max_positions", 99)
    assert not _check(_g(tmp_path, cfg), open_count=3).allowed


@pytest.mark.parametrize("kind", ["dict", "chainmap", "proxy"])
def test_container_loose_drawdown_never_loosens(tmp_path, kind):
    cfg = RiskConfig()
    cfg.max_drawdown_pct = _wrap(kind, "max_drawdown_pct", 0.99)
    g = _g(tmp_path, cfg, peak_drawdown_pct=0.20,
           last_equity=8_000.0)
    assert g.halted
    assert not _check(g).allowed


@pytest.mark.parametrize("kind", ["dict", "chainmap", "proxy"])
def test_container_loose_streak_never_loosens(tmp_path, kind):
    cfg = RiskConfig()
    cfg.max_consecutive_losses = _wrap(
        kind, "max_consecutive_losses", 99)
    g = _g(tmp_path, cfg, consecutive_losses=6)
    assert not _check(g).allowed


@pytest.mark.parametrize("kind", ["dict", "chainmap", "proxy"])
def test_container_tighter_still_binds(tmp_path, kind):
    cfg = RiskConfig()
    cfg.max_positions = _wrap(kind, "max_positions", 1)
    assert not _check(_g(tmp_path, cfg), open_count=1).allowed
    assert _check(_g(tmp_path, cfg), open_count=0).allowed


def test_container_mixed_twin_tighter_binds(tmp_path):
    cfg = RiskConfig()
    cfg.max_positions = ChainMap(
        {"max_positions": 99}, {"max_positions": 1})
    assert not _check(_g(tmp_path, cfg), open_count=1).allowed


def test_honest_config_stands(tmp_path):
    g = _g(tmp_path, RiskConfig())
    assert not g.halted
    assert _check(g, open_count=2).allowed
    assert not _check(g, open_count=3).allowed
