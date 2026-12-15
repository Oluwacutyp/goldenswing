"""Desks2 lane audit: degenerate desk inputs are absent/refused,
never a fabricated plan, LOW class, or poisoned stats."""
import math

import pytest

from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    SetupLifecycle,
    TradeLifecycle,
    classify_trade_risk,
)
from goldenswing.execution.desks import (
    DeskState,
    effective_max_hold_secs,
    evaluate_desk,
    liquidity_levels,
    manage_positions,
)

NAN, INF = math.nan, math.inf


def _state(**kw):
    s = {"bias": 1, "regime_confidence": 0.9,
         "volatility": {"atr": 10.0},
         "phase": {"range_high": 4400.0, "range_low": 4200.0},
         "swings": {"confirmed_low": {"price": 4280.0},
                    "confirmed_high": {"price": 4350.0}},
         "momentum": {"velocity_atr": 1.0},
         "last_structure_event": {"kind": "bos", "direction": 1},
         "last_close": "2026-12-13T00:00:00Z"}
    s.update(kw)
    return s


def _sit(**over):
    per = {tf: _state() for tf in
           ("D1", "H4", "H2", "H1", "M15", "M5", "M1")}
    per.update(over)
    return {"per_tf": per}


def _ev(desk="intraday", **kw):
    kw.setdefault("situation", _sit())
    kw.setdefault("price", 4300.0)
    kw.setdefault("spread", 0.24)
    kw.setdefault("utc_hour", 10)
    return evaluate_desk(desk, **kw)


def test_clean_plan_parity():
    ev = _ev()
    assert ev.plan["sl"] == 4278.5 and ev.plan["tp"] == 4350.0


@pytest.mark.parametrize("kw", [
    {"price": NAN}, {"price": INF}, {"price": -4300.0},
    {"price": "4300"}, {"price": True},
    {"spread": NAN}, {"spread": -5.0}, {"spread": "x"},
])
def test_unreadable_price_spread_no_plan(kw):
    assert _ev(**kw).plan is None


def test_inf_atr_no_inf_plan():
    ev = _ev(situation=_sit(M15=_state(volatility={"atr": INF})))
    assert ev.plan is None


def test_bool_bias_no_anchor():
    ev = _ev(situation=_sit(D1=_state(bias=True),
                            H4=_state(bias=True)))
    assert ev.plan is None


def test_inf_range_unmeasured():
    ev = _ev("swing", situation=_sit(
        H2=_state(phase={"range_high": INF, "range_low": 4200.0})))
    assert ev.plan is None


def test_scalp_hour_exact_int():
    assert _ev("scalp", utc_hour="10").plan is None
    assert _ev("scalp", utc_hour=7.5).plan is None
    assert _ev("scalp", utc_hour=10).plan is not None


def test_hold_cap_sanitized():
    assert effective_max_hold_secs("scalp", NAN) == 900
    assert effective_max_hold_secs("scalp", -5) == 900
    with pytest.raises(ValueError):
        effective_max_hold_secs("junk")


def test_stats_corrupt_r_absent():
    st = DeskState("scalp")
    for r in (NAN, INF, True, "x"):
        st.record_close(r, 1000.0)
    assert st.stats.n == 0 and st.stats.sum_r == 0.0
    st.record_close(-1.0, 1000.0)
    assert st.in_cooldown(1001.0) and st.in_cooldown(NAN)


def test_manage_junk_rows_skipped():
    rows = [{"ticket": 1, "desk": "junk", "dir": 1, "opened": 0},
            {"ticket": 2, "desk": "swing", "dir": 0, "opened": 0},
            {"ticket": 3, "desk": "swing", "dir": 1, "opened": NAN},
            {"ticket": 4}, "junk", None]
    assert manage_positions(rows, anchor_side=-1, now=10) == []
    assert manage_positions(None, anchor_side=-1, now=10) == []


def test_liquidity_junk_frame():
    assert liquidity_levels(None) == ([], [])


def _prop(**kw):
    base = {"playbook": "qm_m5", "direction": 1, "entry": 4300.0,
            "stop": 4290.0, "tp1": 4320.0,
            "invalidation": "close below 4290"}
    base.update(kw)
    return DeskProposal(**base)


@pytest.mark.parametrize("kw", [
    {"direction": True}, {"direction": 1.9},
    {"entry": -4300.0, "stop": -4310.0, "tp1": -4280.0},
    {"entry": "4300"}, {"open_positions": 1.5},
    {"consecutive_losses": "2"}, {"tp2": 4280.0},
])
def test_degenerate_proposal_rejected(kw):
    assert ConsolidatedDesk().evaluate(_prop(**kw)).decision == "REJECT"


def test_classify_false_strings_not_low():
    risk = classify_trade_risk(_prop(htf_agrees="false"))
    assert risk.risk_class == "HIGH"
    risk = classify_trade_risk(_prop(opposing_zone="PURPLE"))
    assert risk.risk_class == "MEDIUM"
    risk = classify_trade_risk(_prop(attainable_r="x"))
    assert risk.risk_class == "HIGH"


def test_evaluate_junk_identity_total():
    desk = ConsolidatedDesk()
    assert desk.evaluate(
        _prop(invalidation=123)).decision == "REJECT"
    assert desk.evaluate(
        _prop(playbook=["x"])).decision == "REJECT"  # judgment4: identity exact
    desk.close_active(["x"])


def test_review_junk_bars_no_verdict():
    desk = ConsolidatedDesk()
    desk.evaluate(_prop(invalidation=""))
    assert desk.ledger.review_missed(["x"], [1]) == []
    assert desk.ledger.review_missed([-1], [-2]) == []
    assert desk.ledger.review_missed(None, None) == []
    assert desk.ledger.review_missed_bars([("x", 1, 2), (1, 2)]) == []


def test_lifecycle_bad_event_named():
    dec = ConsolidatedDesk().evaluate(_prop())
    with pytest.raises(ValueError):
        TradeLifecycle(dec).advance(123)


def _setup(**kw):
    base = {"setup_id": "s", "playbook": "ob", "direction": 1,
            "entry": 4300.0, "invalidation": 4290.0,
            "broker_stop": 4285.0, "target": 4340.0,
            "ob_top": 4310.0, "ob_bottom": 4290.0, "atr": 10.0}
    base.update(kw)
    return SetupLifecycle(**base)


@pytest.mark.parametrize("kw", [
    {"direction": 0}, {"direction": 1.9}, {"direction": True},
    {"invalidation": NAN}, {"entry": -1.0},
    {"initial_state": "JUNK"},
])
def test_setup_degenerate_refused(kw):
    with pytest.raises(ValueError):
        _setup(**kw)


def test_setup_junk_bar_absent():
    s = _setup()
    assert s.on_bar({"low": "x", "high": 2, "close": 1}) == "READY"
    assert s.on_bar({"low": 1}) == "READY"
    assert s.trade_outcome(
        [{"low": 4295.0, "high": INF, "close": 4305.0}]
    )["reason"] == "open"
    assert s.on_bar({"low": 4295.0, "high": 4310.0, "close": 4305.0},
                    conviction="x") == "READY"
