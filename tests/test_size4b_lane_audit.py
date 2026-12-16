"""Sizing round4 slice B: desk Kelly sizing degenerate audit.

Impossible Kelly/risk fractions, sub-tick stop geometry, forged
history aggregates and proposal aliasing must never inflate size,
mint a winrate, or stack a duplicate thesis past the cap.
"""
import math

import pytest

from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    OpportunityLedger,
    TradeOutcome,
    _agg_split,
    _expectancy_split,
    classify_trade_risk,
    size_for_trade,
)
from goldenswing.execution.desks import (
    DeskStats,
    desk_risk_cap,
    evaluate_desk,
)

NAN, INF = float("nan"), float("inf")
HUGE = 10 ** 400


def prop(**kw):
    base = {"playbook": "pb", "direction": 1, "entry": 4300.0,
            "stop": 4290.0, "tp1": 4315.0,
            "invalidation": "close beyond"}
    base.update(kw)
    return DeskProposal(**base)


# ---------------------------------------------------------- desk_risk_cap
def test_impossible_kelly_fraction_mints_no_size():
    # kelly > 1 is impossible evidence (forged winrate > 1): it
    # returned the maximum 0.5% desk size, not zero.
    for kelly in (1.0001, 5, 1e308):
        assert desk_risk_cap(kelly, 0.02) == 0.0
    for risk in (1.0001, 5, 1e308):
        assert desk_risk_cap(0.003, risk) == 0.0
    # Legit fractions still cap at the desk 0.5%.
    assert desk_risk_cap(0.6, 0.02) == pytest.approx(0.005)
    assert desk_risk_cap(1, 1) == pytest.approx(0.005)
    assert desk_risk_cap(0.003, 0.02) == pytest.approx(0.003)


@pytest.mark.parametrize("bad", [NAN, INF, -INF, True, "0.003", b"0.003",
                                 None, HUGE, -0.1, 0])
def test_desk_risk_cap_junk_zero(bad):
    assert desk_risk_cap(bad, 0.02) == 0.0
    assert desk_risk_cap(0.003, bad) == 0.0


# ---------------------------------------------------------- size_for_trade
def test_subtick_stop_never_inflates_size():
    # dist 1e-9 at 4300 sized 5e10 units on a 0.5% budget.
    assert size_for_trade(balance=10000, risk_pct=0.005, entry=4300.0,
                          stop=4300.0 - 1e-9) == 0.0
    assert size_for_trade(balance=100, risk_pct=0.005, entry=4300.0,
                          stop=4300.0 - 9.1e-13) == 0.0
    assert size_for_trade(balance=10000, risk_pct=0.005, entry=4300.0,
                          stop=4299.999) == 0.0  # sub-tick 0.001
    # A legit tight scalp stop still sizes exactly.
    assert size_for_trade(balance=10000, risk_pct=0.005, entry=4300.0,
                          stop=4299.5) == 100.0
    assert size_for_trade(balance=10000, risk_pct=0.005, entry=4300.0,
                          stop=4290.0) == 5.0


def test_tiny_price_universe_no_size():
    assert size_for_trade(balance=1e-285, risk_pct=1, entry=2e-300,
                          stop=1e-300) == 0.0
    assert size_for_trade(balance=1e-310, risk_pct=1, entry=2e-320,
                          stop=1e-320) == 0.0


@pytest.mark.parametrize("bad", [NAN, INF, True, "x", None, HUGE, -5, 0])
def test_size_for_trade_junk_zero(bad):
    assert size_for_trade(balance=bad, risk_pct=0.01, entry=4300,
                          stop=4290) == 0.0
    assert size_for_trade(balance=10000, risk_pct=bad, entry=4300,
                          stop=4290) == 0.0
    assert size_for_trade(balance=10000, risk_pct=0.01, entry=bad,
                          stop=4290) == 0.0


# ------------------------------------------------- proposal geometry
def test_subtick_proposal_rejected_not_proposed():
    p = prop(stop=4300.0 - 1e-9, tp1=4300.0 + 1.5e-9)
    assert "sub-tick" in p.degenerate_reason()
    assert p.tp1_r() == 0.0
    assert classify_trade_risk(p).risk_class == "HIGH"
    assert ConsolidatedDesk().evaluate(p).decision == "REJECT"
    # Legit tight geometry is untouched.  in_killzone is stated
    # explicitly: since geo5c an unmeasured killzone defaults
    # False (unknown is not in-killzone) and classifies MEDIUM
    # outside_killzone — that timing factor is not geometry.
    tight = prop(stop=4299.5, tp1=4300.75, in_killzone=True)
    assert tight.degenerate_reason() == ""
    assert classify_trade_risk(tight).risk_class == "LOW"


def test_tiny_price_proposal_rejected():
    p = prop(entry=2e-300, stop=1e-300, tp1=3.5e-300)
    assert classify_trade_risk(p).risk_class == "HIGH"
    assert ConsolidatedDesk().evaluate(p).decision == "REJECT"


def test_epsilon_atr_desk_plans_nothing():
    def state(atr):
        return {"bias": 1, "regime_confidence": 0.9,
                "volatility": {"atr": atr},
                "phase": {"range_high": 4400.0, "range_low": 4200.0},
                "swings": {
                    "confirmed_low": {"price": 4300.0 - 5e-13},
                    "confirmed_high": {"price": 4350.0}},
                "last_structure_event": {"kind": "bos", "direction": 1},
                "momentum": {"velocity_atr": 0.5}, "last_close": 1}
    sit = {"per_tf": {tf: state(1e-12)
                      for tf in ("D1", "H4", "H1", "M15")}}
    ev = evaluate_desk("intraday", situation=sit, price=4300.0,
                       spread=0.0, utc_hour=10)
    assert ev.plan is None


# ---------------------------------------------------------- DeskStats
@pytest.mark.parametrize("kw", [
    {"n": 0, "wins": 5, "sum_r": 0.0},          # winrate > 1
    {"n": -5, "wins": 100, "sum_r": INF},
    {"n": 3, "wins": 2, "sum_r": NAN},          # poisoned expectancy
    {"n": 2, "wins": 2, "sum_r": -50.0},        # all-win, negative sum
    {"n": 10 ** 18, "wins": 10 ** 18, "sum_r": 1e308},
    {"n": True, "wins": "x", "sum_r": "y"},     # crashed record_close
])
def test_desk_stats_forged_aggregate_resets(kw):
    s = DeskStats(**kw)
    assert (s.n, s.wins, s.sum_r) == (0, 0, 0.0)
    s.record_close(1.0)
    assert (s.n, s.wins, s.sum_r) == (1, 1, 1.0)


def test_desk_stats_legit_history_kept_and_mutation_revalidated():
    s = DeskStats(n=3, wins=2, sum_r=1.0)
    assert (s.n, s.wins, s.sum_r) == (3, 2, 1.0)
    s.wins = 99  # forged after construction
    s.record_close(-1.0)
    assert (s.n, s.wins, s.sum_r) == (1, 0, -1.0)


# ------------------------------------------------- ledger aggregates
def test_ledger_forged_stats_absent_not_inflated():
    led = OpportunityLedger()
    led._closed, led._wins, led._sum_r = 2, 5, 3.0
    led._decision_counts = {"PROPOSE": -3, "REJECT": 1}
    st = led.stats()
    assert st["win_rate"] is None and st["expectancy"] is None
    assert st["closed"] == 0
    assert st["evaluated"] == 1 and st["participation_rate"] == 0.0


def test_agg_split_forged_rows_absent():
    for row in ([2, 3.0, 5], [-2, 3.0, 5], [2, INF, 1],
                [2, 1e12, 1], ["x", None, True], "junk", [1, 2]):
        out = _agg_split({"LOW": row})["LOW"]
        assert out == {"closed": 0, "expectancy": None,
                       "win_rate": None, "total_r": None}
    ok = _agg_split({"LOW": [4, 2.0, 3]})["LOW"]
    assert ok["win_rate"] == 0.75 and ok["expectancy"] == 0.5


def test_expectancy_split_consistent_outcomes_only():
    win_neg = TradeOutcome("pb", "LOW", -5.0, "win")
    assert _expectancy_split([win_neg], lambda o: o.risk_class) == {}
    assert _expectancy_split([object()], lambda o: "LOW") == {}
    o = TradeOutcome("pb", "LOW", 2.0, "win")
    out = _expectancy_split([o, o, o], lambda x: x.risk_class)
    assert out["LOW"]["closed"] == 1  # aliased outcome is one trade


def test_forged_outcome_books_unknown():
    led = OpportunityLedger()
    led._apply_outcome(TradeOutcome("pb", "LOW", -5.0, "win"))
    led._apply_outcome(TradeOutcome("pb", "LOW", INF, "win"))
    st = led.stats()
    assert st["closed"] == 0 and st["unknown_outcomes"] == 2
    assert st["win_rate"] == 0.0


# ---------------------------------------------------------- aliasing
def test_mutating_proposal_after_propose_cannot_stack_duplicate():
    desk = ConsolidatedDesk()
    p = prop()
    assert desk.evaluate(p).decision == "PROPOSE"
    # Caller corrupts its object: the active entry must not move.
    p.entry, p.stop, p.tp1, p.direction = 100.0, 200.0, 50.0, -1
    p.open_positions = 99
    other = prop(playbook="other", htf_agrees=False)
    assert desk.evaluate(other).decision == "ABSORBED"
    assert desk._active["pb"].entry == 4300.0


def test_mutating_decision_or_ledger_views_cannot_rewrite_record():
    desk = ConsolidatedDesk()
    decision = desk.evaluate(prop())
    assert decision.decision == "PROPOSE"
    decision.proposal.entry = 100.0
    assert desk._active["pb"].entry == 4300.0
    entries = desk.ledger.entries()
    entries[0].proposal.tp1 = 9999.0
    entries[0].reviewed = True
    fresh = desk.ledger.entries()
    assert fresh[0].proposal.tp1 == 4315.0
    assert fresh[0].reviewed is False
    led = OpportunityLedger()
    led.record_outcome("pb", "LOW", 2.0)
    led.outcomes()[0].r = -99.0
    assert led.outcomes()[0].r == 2.0
    assert math.isfinite(led.stats()["expectancy"])


# ------------------------------------------------- open-risk accounting
@pytest.mark.parametrize("bad", [NAN, INF, True, "2", None, -1, 2.5,
                                 10 ** 9, HUGE])
def test_open_positions_junk_never_proposes(bad):
    assert classify_trade_risk(
        prop(open_positions=bad)).risk_class == "HIGH"
    assert ConsolidatedDesk().evaluate(
        prop(open_positions=bad)).decision == "REJECT"
    assert classify_trade_risk(
        prop(consecutive_losses=bad)).risk_class == "HIGH"
