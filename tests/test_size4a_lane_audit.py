"""Size4a lane audit: degenerate fail-closed sizing/risk guards.

Failing-first probe: gs-size4-verify/probe_a.py (35 failures
pre-fix).  Kelly/leverage live outside the owned files
(execution/risk.py, live/min_lot.py) — not covered here.
"""
import json

import pytest

from goldenswing.execution.risk import (
    RiskConfig,
    RiskGuards,
    SizingResult,
    SymbolSpec,
    drawdown_snapshot,
    gold_spec,
    size_position,
)
from goldenswing.live import min_lot as ml
from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot, min_lot_risk

HUGE = 10 ** 400
BASE = {"sl_distance": 5.0, "target_risk": 1.0,
        "equity": 100.0}


# ---------------------------------------------------------- min_lot
@pytest.mark.parametrize("key", ["sl_distance", "target_risk",
                                 "equity", "free_margin",
                                 "margin_required"])
def test_minlot_huge_int_skips_not_crashes(key):
    # Bare math.isfinite(10**400) raised OverflowError inside
    # the shield instead of skipping.
    d = evaluate_min_lot(**{**BASE, key: HUGE})
    assert d["decision"] == "skip" and d["lots"] == 0.0


@pytest.mark.parametrize("bad", [None, "2", [1], 1.5, True, -1])
def test_minlot_open_trades_junk_skips_every_mode(bad):
    # `open_trades >= 1` is evaluated before the mode test, so
    # junk counts crashed even in PERCENT mode.
    assert evaluate_min_lot(**BASE, open_trades=bad)["decision"] \
        == "skip"


def test_minlot_mode_whitespace_keeps_one_trade_guard():
    d = evaluate_min_lot(**BASE, mode=" fixed_lots ", open_trades=1)
    assert d["decision"] == "skip"


def test_minlot_forged_mode_skips():
    class BadStr:
        def __str__(self):
            raise RuntimeError("boom")
    assert evaluate_min_lot(**BASE, mode=BadStr())["decision"] \
        == "skip"


@pytest.mark.parametrize("bad", ["5", None, True, HUGE,
                                 float("nan"), float("inf")])
def test_min_lot_risk_junk_is_inf(bad):
    assert min_lot_risk(bad) == float("inf")


def test_min_lot_risk_sane_unchanged():
    assert min_lot_risk(-5.0) == 5.0
    assert min_lot_risk(21.25) == pytest.approx(21.25)


def test_minlot_margin_required_without_free_margin_skips():
    d = evaluate_min_lot(**BASE, margin_required=9999.0)
    assert d["decision"] == "skip"
    assert "unverifiable" in d["log"]
    # Both unknown stays the established no-read accept, and a
    # zero requirement needs no cover.
    assert evaluate_min_lot(**BASE)["decision"] == "accept"
    assert evaluate_min_lot(**BASE, margin_required=0.0)["decision"] \
        == "accept"


def test_minlot_doctrine_minimum_still_trades():
    # Owner ruling 2026-10-24 preserved: minimum trades rather
    # than abandoning, flagged past the halt allowance.
    d = evaluate_min_lot(sl_distance=50.0, target_risk=0.1,
                         equity=12.0)
    assert d["decision"] == "accept" and d["lots"] == 0.01
    assert d["exceeds_halt_allowance"] is True


def test_fast_growth_modes_immutable():
    with pytest.raises(AttributeError):
        ml.FAST_GROWTH_MODES.add("PERCENT")


@pytest.mark.parametrize("bad", [{"decision": "accept"}, "skip",
                                 ["x"], {"decision": "skip"},
                                 {"decision": "accept",
                                  "min_risk": "x"}])
def test_describe_min_lot_junk_renders_na(bad):
    assert describe_min_lot(bad, equity=12.0) == "Risk: min lot n/a"


def test_describe_min_lot_junk_equity_and_sane():
    d = evaluate_min_lot(**BASE)
    assert describe_min_lot(d, equity="x") == "Risk: min lot n/a"
    assert "min lot 0.01 risks $5.00" in describe_min_lot(d, equity=100.0)


class LyingFloat(float):
    def __le__(self, other):
        return False

    def __lt__(self, other):
        return False

    def __gt__(self, other):
        return True

    def __ge__(self, other):
        return True


def test_minlot_lying_float_equity_skips():
    d = evaluate_min_lot(sl_distance=5.0, target_risk=1.0,
                         equity=LyingFloat(-100.0))
    assert d["decision"] == "skip"


# ------------------------------------------------------------- risk
@pytest.mark.parametrize("key", ["day_start_balance",
                                 "peak_drawdown_pct", "day_realized",
                                 "last_equity", "peak_balance",
                                 "week_start_balance",
                                 "week_realized"])
def test_state_huge_int_field_loads(tmp_path, key):
    # Huge-int JSON fields raised OverflowError out of the
    # RiskGuards constructor (bare math.isfinite in _load).
    p = tmp_path / "s.json"
    p.write_text(json.dumps({key: HUGE}))
    g = RiskGuards(p)
    assert g.load_error and key in g.load_error


def test_state_negative_peak_dd_reset_but_over_100_kept(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"peak_drawdown_pct": -5.0}))
    assert RiskGuards(p).state["peak_drawdown_pct"] == 0.0
    # A negative-balance day legitimately peaks past 100%.
    p.write_text(json.dumps({"peak_drawdown_pct": 1.5}))
    assert RiskGuards(p).state["peak_drawdown_pct"] == 1.5


def test_kill_switch_mutated_junk_fails_closed(tmp_path):
    g = RiskGuards(tmp_path / "s.json")
    g.kill_switch_path = 12345
    d = g.check_new_trade(balance=1000.0, open_risk_money=0.0,
                          new_risk_money=1.0, open_count=0)
    assert d.allowed is False
    # Risk11a: ANY post-construction mutation of the kill path
    # reads active, never inactive — mutating to a nonexistent
    # file beside a real switch must not clear it either.
    g.kill_switch_path = str(tmp_path / "nope")
    assert g.kill_switch_active() is True
    # The honest inactive read comes from construction: a
    # guards instance built on a nonexistent switch path.
    g2 = RiskGuards(tmp_path / "s2.json",
                    kill_switch_path=tmp_path / "nope")
    assert g2.kill_switch_active() is False


def test_config_bool_raising_constructs(tmp_path):
    class BadBoolCfg(RiskConfig):
        def __bool__(self):
            raise RuntimeError("boom")
    assert RiskGuards(tmp_path / "s.json", BadBoolCfg()).halted \
        is False


def test_size_spec_raising_property_refused():
    class RaisingSpec:
        name = "X"

        @property
        def tick_value(self):
            raise RuntimeError("boom")
    r = size_position(balance=1000, risk_pct=0.01, entry=4000,
                      stop=3990, spec=RaisingSpec())
    assert r.lots == 0.0 and r.reason


def test_size_spec_raising_name_refused_with_reason():
    class BadName:
        def __format__(self, spec):
            raise RuntimeError("boom")

        def __str__(self):
            raise RuntimeError("boom")
    spec = SymbolSpec(name=BadName(), tick_value=0.0, tick_size=0.01)
    r = size_position(balance=1000, risk_pct=0.01, entry=4000,
                      stop=3990, spec=spec)
    assert r.lots == 0.0 and "unknown" in r.reason


def test_sizing_result_ok_forged_lots():
    assert SizingResult(lots="x", risk_money=0).ok is False
    assert SizingResult(lots=float("nan"), risk_money=0).ok is False
    assert SizingResult(lots=0.01, risk_money=1).ok is True


def test_size_lying_float_inputs_never_inflate():
    r = size_position(balance=LyingFloat(-5.0), risk_pct=0.01,
                      entry=4000, stop=3990, spec=gold_spec())
    assert r.lots == 0.0
    r = size_position(balance=10000, risk_pct=0.01, entry=4000,
                      stop=3990, spec=gold_spec())
    assert r.lots == 0.1 and r.risk_money <= 100.0


def test_spec_money_lying_tick_never_negative():
    spec = SymbolSpec(name="X", tick_value=LyingFloat(-1.0),
                      tick_size=0.01)
    assert spec.risk_per_lot(10.0) == 0.0
    assert spec.money_for_move(10.0, 0.01) == 0.0


def test_snapshot_lying_float_anchor_absent():
    snap = drawdown_snapshot(day_start_balance=LyingFloat(-100.0),
                             balance=50.0, limit=0.15)
    assert snap["drawdown_pct"] is None
    assert snap["breached"] is False


def test_check_lying_float_balance_refused(tmp_path):
    g = RiskGuards(tmp_path / "s.json")
    d = g.check_new_trade(balance=LyingFloat(-1000.0),
                          open_risk_money=0.0, new_risk_money=1.0,
                          open_count=0)
    assert d.allowed is False
    # And a lying negative balance never anchors the day.
    assert g.state["day_start_balance"] is None
