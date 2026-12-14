"""Desk/status truth audit (desk2 lane).

Surfaces must not dress unknown as flat/zero, foreign exposure
must be visible, manual-adopted only when truly adopted, NaN
renders unknown — never 0.0 / nan.
"""
from __future__ import annotations

from goldenswing.alerts.commands import CommandContext
from goldenswing.charts.desk_web import render_desk_web
from goldenswing.execution.mt5_commands import (
    MT5_COMMANDS,
    _pending_lines,
    _position_lines,
)

NAN = float("nan")


def _ctx(**kw):
    return CommandContext(**kw)


def test_position_nan_entry_sl_render_unknown_not_zero():
    ctx = _ctx(live_positions=[{
        "ticket": 7, "playbook": "manual", "direction": 1,
        "entry_price": NAN, "sl": NAN, "symbol": "XAUUSDm",
        "manual_adopted": True}])
    text = "\n".join(_position_lines(ctx))
    assert "manual-adopted" in text
    assert "0.0" not in text
    assert "nan" not in text.lower()
    assert "unknown" in text


def test_foreign_position_tagged_foreign_not_adopted():
    ctx = _ctx(live_positions=[{
        "ticket": 8, "playbook": "", "direction": -1,
        "entry_price": 1.0850, "sl": 1.0900, "symbol": "EURUSD",
        "foreign": True, "manual_adopted": False}])
    text = "\n".join(_position_lines(ctx))
    assert "EURUSD" in text
    assert "foreign" in text
    assert "manual-adopted" not in text


def test_pending_nan_conviction_and_level_unknown():
    ctx = _ctx(pending_orders=[{
        "ticket": 9, "kind": "limit", "playbook": "qm_m5",
        "direction": 1, "level": NAN, "volume": NAN, "sl": NAN,
        "conviction": NAN}])
    text = "\n".join(_pending_lines(ctx))
    assert "nan" not in text.lower()
    assert "0.0" not in text
    assert "unknown" in text


def test_position_read_failure_is_unknown_not_flat():
    ctx = _ctx(live_positions=[],
               live_positions_error="positions_get failed: boom")
    _desc, handler = MT5_COMMANDS["/position"]
    text = handler(ctx, []).text
    assert "unknown" in text
    assert "flat" not in text
    assert "boom" in text


def test_desk_web_nan_participation_not_zero_percent():
    page = render_desk_web({
        "closed": 2, "expectancy": 0.5, "evaluated": NAN,
        "proposed": 1, "participation_rate": NAN,
        "missed": NAN, "justified": 1})
    assert ">0%<" not in page
    assert "nan" not in page.lower()
