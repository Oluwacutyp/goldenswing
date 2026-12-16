"""Pool-less filled position gate (round 5).

A layer ADDS risk, so it requires the position's RiskPool
ledger.  Pool-less happens three ways — adoption across a
restart (never passed _pool_for_open), spec/account throwing
at fill, equity <= 0 at fill.  The gate heals the ledger from
the tracked layers first; if healing cannot read
spec/account/equity, the layer refuses fail-closed.  The old
legacy-arithmetic fallback (mult x base risk, no friction
reserve, no headroom ledger) is deleted.  Risk-REDUCING
management (trim/BE/trail/close) is never gated on the pool.

Fixture geometry mirrors test_mt5_layering: base entry 2000,
broker SL 1987.5, 1.0 lot = $1250 risk; equity 67500 gives
envelope 67500 x 0.01 x 2.0 = $1350, headroom $100, layer
0.08 lots over a 12.5 stop distance.
"""
from types import SimpleNamespace

import pytest
from test_mt5_layering import _base_position, _layer_sig, _runner
from test_mt5_manipulation import ASIA, OFF, _df

from goldenswing.execution.executor import Position


def _notes(runner):
    return "\n".join(r.get("text", "")
                     for r in runner.journal.records()
                     if r.get("type") == "note")


def _ready(runner):
    _base_position(runner)
    runner._last_tick = {"mid": 2010.0, "bid": 2009.8,
                         "ask": 2010.2}  # +0.8R
    runner._stack = SimpleNamespace(frames={"H1": _df(OFF + ASIA)})
    return runner


def test_pool_present_layer_unchanged(tmp_path):
    runner = _ready(_runner(tmp_path))
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="MT5-base-1")
    assert pool is not None
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers") == 1
    assert runner.tick_manager.layers(101)[1].volume == \
        pytest.approx(0.08)
    assert "healed missing pool" not in _notes(runner)
    # PREMISE CORRECTION (order5c): base $1250 + layer $100
    # booked in the one ledger, then the breakeven roll refunds
    # the base leg net of friction ($1250 -> $62.5) — the pool
    # sync previously missed the base key (pos alert_id "" vs
    # pool key "MT5-base-1") and silently never refunded.
    assert float(pool.consumption()) == pytest.approx(162.5)


def test_pool_absent_heals_from_tracked_layers(tmp_path):
    # The adopted-position shape: tracked + at broker, no pool.
    runner = _ready(_runner(tmp_path))
    assert 101 not in runner._pools
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers") == 1
    assert runner.tick_manager.layers(101)[1].volume == \
        pytest.approx(0.08)
    pool = runner._pools[101]
    assert float(pool.budget) == pytest.approx(1350.0)
    assert "healed missing pool ledger for ticket 101" in \
        _notes(runner)


def test_pool_absent_unhealable_equity_refuses(tmp_path):
    runner = _ready(_runner(tmp_path))
    runner.feed.account_state = lambda: {
        "equity": 0.0, "balance": 0.0, "free_margin": 0.0}
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers", 0) == 0
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.executor.orders == []
    notes = _notes(runner)
    assert "no pool ledger for filled ticket 101" in notes
    assert "layer REFUSED" in notes
    assert "fails closed" in notes


def test_pool_absent_unhealable_account_read_refuses(tmp_path):
    runner = _ready(_runner(tmp_path))

    def _boom():
        raise RuntimeError("account unreadable")
    runner.feed.account_state = _boom
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers", 0) == 0
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.executor.orders == []
    assert "layer REFUSED" in _notes(runner)


def test_non_risk_sizing_mode_layer_refuses(tmp_path):
    # Owner ruling: legacy sizing never places orders — the
    # layer path was the last hole (it placed via layer_lots).
    runner = _ready(_runner(tmp_path, sizing_mode="legacy"))
    runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="MT5-base-1")
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers", 0) == 0
    assert runner.executor.orders == []
    assert "sizing_mode is not 'risk'" in _notes(runner)


def test_heal_books_every_existing_layer(tmp_path):
    runner = _ready(_runner(tmp_path))
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="MT5-fvg_midline-100-layer",
        playbook="fvg_midline")
    pos = runner.tick_manager.position(101)
    pool = runner._heal_pool(
        101, pos, runner.tick_manager.layers(101))
    assert pool is not None
    # $1250 base + $100 layer: nothing understated.
    assert float(pool.consumption()) == pytest.approx(1350.0)
    assert float(pool.headroom()) == pytest.approx(0.0)


def test_adoption_heals_pool(tmp_path):
    runner = _runner(tmp_path)
    runner.executor._positions.append(Position(
        ticket=777, symbol="XAUUSD", direction=1, volume=1.0,
        entry_price=2000.0, sl=1987.5, tp=2030.0,
        magic=runner.cfg.magic, alert_id="MT5-base-9"))
    runner._adopt_existing(runner.executor)
    assert 777 in runner._pools
    assert float(runner._pools[777].budget) == \
        pytest.approx(1350.0)


def test_management_not_gated_on_pool(tmp_path):
    # Trimming REDUCES risk: a pool-less position must never be
    # stranded unmanageable by the layer gate.
    runner = _ready(_runner(tmp_path))
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="MT5-fvg_midline-100-layer",
        playbook="fvg_midline")
    runner.executor._positions[0].volume = 1.08
    assert 101 not in runner._pools
    msg = runner.trim_top_layer()
    assert "trimmed top layer" in msg
    assert len(runner.tick_manager.layers(101)) == 1


def test_pool_less_layer_fill_is_journaled(tmp_path):
    # A fill that bypassed the gate (pending layer adopted
    # across a restart) books nowhere — journaled, never silent.
    runner = _ready(_runner(tmp_path))
    runner._record_layer_fill(
        "fvg_midline",
        SimpleNamespace(direction=1, score=80.0, index=100),
        fill=2010.0, lots=0.08, stop0=1997.5, stats={})
    assert "filled with NO pool ledger" in _notes(runner)
