"""Missed-opportunity tracking (P2, owner order 2026-12-11).

The engine must learn from every outcome, including the ones it
did not take: every non-taken candidate gets a missed record, the
counterfactual says what price actually did, and the avoidability
rules say whether the miss was avoidable — in code, never case
by case.

Failing-first: every test here FAILS on base 40be9b15 (no
MissedTracker, no evaluate_counterfactual, no
classify_avoidability, no runner recording) and passes after.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.opportunity import (
    CF_AMBIGUOUS,
    CF_NO_ENTRY,
    CF_STOP_HIT,
    CF_TP1_HIT,
    CF_TP2_HIT,
    CF_UNRESOLVED,
    MISS_AVOIDABLE,
    MISS_CORRECT_REFUSAL,
    MISS_PENDING,
    MISS_UNAVOIDABLE,
    MissedTracker,
    classify_avoidability,
    evaluate_counterfactual,
)

NOW = datetime(2026, 12, 11, 17, 0, tzinfo=timezone.utc)


def _bars(spec):
    """Bars from (minute_offset, high, low, close) tuples."""
    out = []
    for off, high, low, close in spec:
        ts = NOW + timedelta(minutes=int(off))
        out.append({"time": ts, "high": float(high),
                    "low": float(low), "close": float(close)})
    return out


# ------------------------------------------------------- counterfactual
def test_counterfactual_tp1_then_tp2_full_win():
    # LONG 100 / stop 94 / TP1 109 / TP2 112: price walks up.
    bars = _bars([(1, 101, 99, 100.5), (2, 104, 100, 103),
                  (3, 109.5, 103, 109), (4, 112.5, 108, 112)])
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=bars, missed_at=NOW)
    assert cf.outcome == CF_TP2_HIT
    assert cf.tp1_hit and cf.tp2_hit and not cf.stop_hit
    # Halves: 0.5*1.5 + 0.5*2.0 = 1.75 gross, minus 0.24/6 spread.
    assert cf.realized_r_gross == pytest.approx(1.75)
    assert cf.realized_r == pytest.approx(1.75 - 0.04)


def test_counterfactual_single_target_closes_whole_position_at_tp1():
    # One target only: the whole position closes at TP1.
    # A later run to 120 must NOT be credited — there is no
    # remainder, and crediting it would invent a position the
    # plan never held (+24R on a 6.8R plan, the bug the
    # Dec-11 15:15 during-bar seed caught).
    bars = _bars([(1, 101, 99.5, 100.5), (2, 105.5, 100.5, 105),
                  (3, 120, 110, 118)])
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=99.0, targets=[105.0],
        bars=bars, missed_at=NOW)
    assert cf.outcome == CF_TP1_HIT
    assert cf.tp1_hit and not cf.tp2_hit
    assert cf.remainder_outcome.startswith("single target")
    # Whole position at TP1: 5.0 gross, minus 0.24/1 spread.
    assert cf.realized_r_gross == pytest.approx(5.0)
    assert cf.realized_r == pytest.approx(5.0 - 0.24)


def test_counterfactual_tp1_then_breakeven_half_win():
    # TP1 hit, then price comes back to the entry: the stop
    # moved to breakeven after TP1, so the remainder closes
    # at 0R — it can never lose.  0.5*1.5 + 0.5*0 = 0.75.
    bars = _bars([(1, 101, 99, 100.5), (2, 109.5, 103, 109),
                  (3, 110, 93, 95)])
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=bars, missed_at=NOW)
    assert cf.outcome == CF_TP1_HIT
    assert cf.tp1_hit and not cf.stop_hit
    assert cf.remainder_outcome.startswith("stop moved to breakeven")
    assert cf.realized_r_gross == pytest.approx(0.75)
    assert cf.realized_r == pytest.approx(0.75 - 0.04)


def test_counterfactual_stop_first_full_loss():
    bars = _bars([(1, 101, 99, 100.5), (2, 100, 93.5, 94.5)])
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=bars, missed_at=NOW)
    assert cf.outcome == CF_STOP_HIT
    assert cf.realized_r_gross == pytest.approx(-1.0)
    assert cf.realized_r == pytest.approx(-1.04)


def test_counterfactual_no_entry_when_price_never_returns():
    bars = _bars([(1, 112, 105, 110), (2, 115, 108, 112)])
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=bars, missed_at=NOW)
    assert cf.outcome == CF_NO_ENTRY
    assert not cf.entry_filled


def test_counterfactual_ambiguous_when_one_bar_covers_stop_and_tp1():
    # One bar's range covers both the stop and TP1 after the
    # fill: intra-bar order unknown — never guessed.
    bars = _bars([(1, 101, 99, 100.5), (2, 112, 93, 105)])
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=bars, missed_at=NOW)
    assert cf.outcome == CF_AMBIGUOUS


def test_counterfactual_unresolved_inside_horizon():
    bars = _bars([(1, 101, 99, 100.5), (2, 102, 100, 101)])
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=bars, missed_at=NOW, horizon_bars=16)
    assert cf.outcome == CF_UNRESOLVED
    assert cf.entry_filled


def test_counterfactual_short_direction():
    bars = _bars([(1, 101, 99, 100.5), (2, 100, 90.5, 91)])
    cf = evaluate_counterfactual(
        direction=-1, entry=100.0, stop=106.0, targets=[91.0, 88.0],
        bars=bars, missed_at=NOW)
    # The TP1 bar's high also touched the entry: that touch
    # may precede TP1 (stop not yet at breakeven, remainder
    # lives) or follow it (remainder closes at BE) — intra-bar
    # order unknown, so ambiguous, never guessed as BE.
    assert cf.outcome == CF_AMBIGUOUS
    assert cf.tp1_hit is True
    assert cf.realized_r_gross is None


def test_counterfactual_no_stop_level_records_touches_not_r():
    # A reference claim with no GS stop: TP1 is recorded, R is
    # honestly absent, never invented.
    bars = _bars([(1, 3652, 3646, 3650), (2, 3659, 3649, 3658)])
    cf = evaluate_counterfactual(
        direction=1, entry=3650.443, stop=None, targets=[3658.0],
        bars=bars, missed_at=NOW)
    assert cf.outcome == CF_TP1_HIT
    assert cf.realized_r is None


def test_counterfactual_bars_before_miss_are_ignored():
    bars = _bars([(-5, 112, 93, 105), (1, 101, 99, 100.5),
                  (2, 109.5, 103, 109)])
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=bars, missed_at=NOW)
    assert cf.outcome == CF_TP1_HIT  # the pre-miss bar must not count


def test_counterfactual_mae_mfe_in_r():
    bars = _bars([(1, 101, 99, 100.5), (2, 109.5, 98, 109)])
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=bars, missed_at=NOW)
    # Worst low 98 = -0.33R; best high 109.5 = +1.58R.
    assert cf.mae_r == pytest.approx(-2.0 / 6.0)
    assert cf.mfe_r == pytest.approx(9.5 / 6.0)


# ------------------------------------------------------- avoidability
def _won_cf():
    return evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=_bars([(1, 101, 99, 100.5), (2, 109.5, 103, 109)]),
        missed_at=NOW)


def _lost_cf():
    return evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=_bars([(1, 101, 99, 100.5), (2, 100, 93.5, 94.5)]),
        missed_at=NOW)


def test_avoidability_floor_refused_then_won_is_correct_refusal():
    # The floor is a statistical gate (levels target-leg
    # calibration 2026-12-11 kept it at 1.00x ATR) — one
    # winning instance never overturns it.
    verdict, _ = classify_avoidability(
        reason_code="risk.geometry", counterfactual=_won_cf(),
        inv_x=0.07, tgt_x=0.48)
    assert verdict == MISS_CORRECT_REFUSAL
    verdict, _ = classify_avoidability(
        reason_code="risk.geometry", counterfactual=_won_cf(),
        inv_x=0.51, tgt_x=0.77)
    assert verdict == MISS_CORRECT_REFUSAL


def test_avoidability_floor_legs_passing_is_avoidable():
    # The recorded legs pass the floor yet it refused: the
    # refusal itself was wrong (a measurement bug).
    verdict, _ = classify_avoidability(
        reason_code="risk.geometry", counterfactual=_won_cf(),
        inv_x=0.80, tgt_x=1.50)
    assert verdict == MISS_AVOIDABLE


def test_avoidability_floor_refused_then_lost_is_unavoidable():
    verdict, _ = classify_avoidability(
        reason_code="risk.geometry", counterfactual=_lost_cf(),
        inv_x=0.07, tgt_x=0.48)
    assert verdict == MISS_UNAVOIDABLE


def test_avoidability_desk_refused_then_won_is_avoidable():
    verdict, _ = classify_avoidability(
        reason_code="desk.reject", counterfactual=_won_cf())
    assert verdict == MISS_AVOIDABLE


def test_avoidability_wrongsided_then_won_is_avoidable():
    verdict, _ = classify_avoidability(
        reason_code="order.wrong_sided_price",
        counterfactual=_won_cf())
    assert verdict == MISS_AVOIDABLE


def test_avoidability_no_signal_then_won_is_avoidable():
    verdict, _ = classify_avoidability(
        reason_code="route.no_signal", counterfactual=_won_cf())
    assert verdict == MISS_AVOIDABLE


def test_avoidability_market_closed_then_won_is_unavoidable():
    verdict, _ = classify_avoidability(
        reason_code="market_closed", counterfactual=_won_cf())
    assert verdict == MISS_UNAVOIDABLE


def test_avoidability_no_entry_is_unavoidable():
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=_bars([(1, 112, 105, 110)]), missed_at=NOW)
    verdict, _ = classify_avoidability(
        reason_code="desk.reject", counterfactual=cf)
    assert verdict == MISS_UNAVOIDABLE


def test_avoidability_unresolved_is_pending():
    cf = evaluate_counterfactual(
        direction=1, entry=100.0, stop=94.0, targets=[109.0, 112.0],
        bars=_bars([(1, 101, 99, 100.5)]), missed_at=NOW)
    verdict, _ = classify_avoidability(
        reason_code="desk.reject", counterfactual=cf)
    assert verdict == MISS_PENDING


# ------------------------------------------------------- tracker
def _miss(**kw):
    base = {"key": "k-1", "playbook": "levels_h4_sup_buy",
            "direction": 1, "entry_ref": 100.0, "invalidation": 94.0,
            "targets": [109.0, 112.0], "atr": 12.0,
            "trigger_tf": "M15", "reason_code": "desk.reject",
            "missed_at": NOW}
    base.update(kw)
    return base


def test_tracker_records_and_resolves_a_miss():
    tracker = MissedTracker()
    miss = tracker.record_miss(**_miss())
    assert miss.state == "open"
    assert miss.avoidability == MISS_PENDING
    bars = _bars([(1, 101, 99, 100.5), (2, 109.5, 103, 109)])
    tracker.resolve("k-1", bars)
    assert miss.state == "resolved"
    assert miss.counterfactual.outcome == CF_TP1_HIT
    assert miss.avoidability == MISS_AVOIDABLE


def test_tracker_record_is_idempotent_per_key():
    tracker = MissedTracker()
    first = tracker.record_miss(**_miss())
    second = tracker.record_miss(**_miss(
        reason_code="risk.geometry"))
    assert second is first
    assert first.reason_code == "desk.reject"


def test_tracker_pending_miss_stays_open():
    tracker = MissedTracker()
    tracker.record_miss(**_miss())
    bars = _bars([(1, 101, 99, 100.5)])
    miss = tracker.resolve("k-1", bars)
    assert miss.state == "open"
    assert miss.avoidability == MISS_PENDING


def test_tracker_summary_counts_and_costs():
    tracker = MissedTracker()
    tracker.record_miss(**_miss(key="k-1"))
    tracker.record_miss(**_miss(
        key="k-2", reason_code="risk.geometry",
        inv_x=0.07, tgt_x=0.48))
    tracker.record_miss(**_miss(key="k-3",
                               reason_code="market_closed"))
    won = _bars([(1, 101, 99, 100.5), (2, 109.5, 103, 109)])
    tracker.resolve("k-1", won)
    tracker.resolve("k-2", won)
    tracker.resolve("k-3", won)
    summary = tracker.summary()
    assert summary["total"] == 3
    assert summary["avoidable"] == 1
    assert summary["correct_refusal"] == 1
    assert summary["unavoidable"] == 1
    # Only the avoidable win costs R: halves 0.5*1.5 + 0.5*1.5
    # marked at close = 1.5 gross - 0.04 spread = 1.46.
    assert summary["avoidable_cost_r"] == pytest.approx(1.46)
    assert len(summary["recent"]) == 3


# ------------------------------------------------------- runner wiring
class _Journal:
    def __init__(self):
        self.notes: list[str] = []

    def log_note(self, msg):
        self.notes.append(str(msg))


def _bare_runner():
    runner = MT5Runner.__new__(MT5Runner)
    runner._last_broker_refusal = None
    runner._missed = MissedTracker()
    runner.journal = _Journal()
    runner._evaluation_now = lambda: NOW
    return runner


def _sig(**kw):
    base = {"direction": 1, "entry_ref": 3720.80,
            "invalidation": 3714.36, "atr": 12.0, "index": 100,
            "timestamp": NOW, "setup_key": "k-1",
            "targets": [3730.46, 3733.69]}
    base.update(kw)
    return SimpleNamespace(**base)


def test_runner_record_missed_carries_candidate_facts():
    from goldenswing.execution.opportunity import OpportunityTracker

    runner = _bare_runner()
    runner._opportunities = OpportunityTracker()
    miss = runner._record_missed(
        SimpleNamespace(name="levels_h4_sup_buy"), _sig(),
        reason_code="risk.geometry",
        reason_detail="target 0.77x ATR < 1.00x",
        inv_x=0.51, tgt_x=0.77)
    assert miss is not None
    assert miss.playbook == "levels_h4_sup_buy"
    assert miss.entry_ref == pytest.approx(3720.80)
    assert miss.inv_x == pytest.approx(0.51)
    assert miss.tgt_x == pytest.approx(0.77)
    assert miss.trigger_tf == "M15"
    assert any("missed" in n for n in runner.journal.notes)


def test_runner_record_missed_is_idempotent_per_key():
    runner = _bare_runner()
    first = runner._record_missed(
        SimpleNamespace(name="levels_h4_sup_buy"), _sig(),
        reason_code="risk.geometry", reason_detail="floor")
    second = runner._record_missed(
        SimpleNamespace(name="levels_h4_sup_buy"), _sig(),
        reason_code="desk.reject", reason_detail="desk")
    assert second is first
    assert first.reason_code == "risk.geometry"


def test_runner_wrongsided_expiry_records_miss():
    from goldenswing.execution.opportunity import OpportunityTracker

    runner = _bare_runner()
    runner._opportunities = OpportunityTracker()
    runner._last_tick = {"bid": 3720.30, "ask": 3720.55,
                         "mid": 3720.42}
    res = SimpleNamespace(
        ok=False, reason_code="order.wrong_sided_price",
        message="BUY_LIMIT price 3720.80 not below ask 3720.55",
        bid=3720.30, ask=3720.55)
    # Invalidation breached at refusal: bid 3720.30 is below a
    # stop placed above it — force expiry via the breach.
    opp = runner._transition_refused_opportunity(
        SimpleNamespace(name="levels_h4_sup_buy"),
        _sig(invalidation=3721.00), {"entry_clock": "M15"},
        "limit", 3720.80, res, {})
    assert opp.state == "expired"
    miss = runner._missed.get(opp.key)
    assert miss is not None
    assert miss.reason_code == "order.wrong_sided_price"
    assert miss.entry_ref == pytest.approx(3720.80)


def test_runner_sweep_conviction_collapse_records_miss():
    from goldenswing.execution.opportunity import OpportunityTracker

    runner = _bare_runner()
    runner._opportunities = OpportunityTracker()
    runner._last_tick = {"bid": 3720.30, "ask": 3720.55,
                         "mid": 3720.42}
    res = SimpleNamespace(
        ok=False, reason_code="order.wrong_sided_price",
        message="BUY_LIMIT price 3720.80 not below ask 3720.55",
        bid=3720.30, ask=3720.55)
    opp = runner._transition_refused_opportunity(
        SimpleNamespace(name="levels_h4_sup_buy"), _sig(),
        {"entry_clock": "M15"}, "limit", 3720.80, res, {})
    assert opp.state == "awaiting_confirmation"
    assert runner._missed.get(opp.key) is None
    # Owner 2026-12-12: time passing records nothing — three
    # days on, a sweep in a neutral context keeps it awaiting.
    runner._evaluation_now = lambda: NOW + timedelta(days=3)
    runner._sweep_refused_opportunities()
    assert runner._missed.get(opp.key) is None
    # Price closes through the invalidation: conviction
    # collapses, the sweep expires it and records the miss.
    runner._last_tick = {"bid": 3700.0, "ask": 3700.25,
                         "mid": 3700.12}
    runner._sweep_refused_opportunities()
    miss = runner._missed.get(opp.key)
    assert miss is not None
    assert miss.reason_code == "order.wrong_sided_price"


def test_runner_resolve_uses_live_m15_frame():
    from goldenswing.execution.opportunity import OpportunityTracker
    from goldenswing.live.hierarchy import TimeframeStack

    runner = _bare_runner()
    runner._opportunities = OpportunityTracker()
    runner._record_missed(
        SimpleNamespace(name="levels_h4_sup_buy"), _sig(),
        reason_code="desk.reject", reason_detail="desk")
    idx = pd.date_range("2026-12-11 17:00", periods=8, freq="15min",
                        tz="UTC")
    frame = pd.DataFrame(
        {"open": [3720.0] * 8, "high": [3722.0, 3725.0, 3728.0,
                                        3731.0, 3732.0, 3733.0,
                                        3734.0, 3735.0],
         "low": [3719.0, 3720.0, 3722.0, 3724.0, 3726.0, 3728.0,
                 3730.0, 3731.0],
         "close": [3721.0, 3724.0, 3727.0, 3730.0, 3731.0,
                   3732.0, 3733.0, 3734.0],
         "volume": [100] * 8, "real_volume": [0] * 8,
         "spread": [20] * 8}, index=idx)
    runner._stack = TimeframeStack.from_frames({"M15": frame})
    runner._resolve_missed_opportunities()
    miss = runner._missed.all()[0]
    assert miss.state == "resolved"
    # Price walks past TP1 (3730.46) and on to TP2 (3733.69):
    # the full win.
    assert miss.counterfactual.outcome == CF_TP2_HIT
    assert miss.avoidability == MISS_AVOIDABLE
    assert any("resolved" in n for n in runner.journal.notes)


def test_runner_blocked_stats_carries_missed_summary():
    runner = _bare_runner()
    runner._blocked_leg_counts = {"risk_geometry": 1}
    runner._blocked_last = "levels_h4_sup_buy: risk_geometry"
    runner._blocked_last_detail = {
        "playbook": "levels_h4_sup_buy", "leg": "risk_geometry",
        "reason": "risk_geometry"}
    runner._blocked_total = 1
    runner._manipulation_blocked = 0
    runner._confirmation_blocked = 0
    runner._signal_counts = {}
    runner._record_missed(
        SimpleNamespace(name="levels_h4_sup_buy"), _sig(),
        reason_code="risk.geometry", reason_detail="floor")
    stats = runner.blocked_stats()
    assert stats["missed"]["total"] == 1
    assert stats["missed"]["pending"] == 1


def test_status_hub_shows_missed_opportunities(tmp_path, monkeypatch):
    from test_mt5_telegram_control import OWNER, _runner

    from goldenswing.execution.mt5_commands import _mt5_status

    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", OWNER)
    (tmp_path / "mt5_journal.jsonl").write_text("", encoding="utf-8")
    runner = _runner(tmp_path)
    miss = runner._record_missed(
        SimpleNamespace(name="levels_h4_sup_buy"), _sig(),
        reason_code="desk.reject", reason_detail="desk said no")
    # Resolve against bars AFTER the miss was recorded (the
    # miss carries the real wall-clock time): entry 3720.80
    # fills on bar 1, TP1 3730.46 hit on bar 2.
    base = miss.missed_at
    bars = [{"time": base + timedelta(minutes=1),
             "high": 3722.0, "low": 3720.0, "close": 3721.0},
            {"time": base + timedelta(minutes=2),
             "high": 3731.0, "low": 3722.0, "close": 3730.0}]
    runner._missed.resolve(miss.key, bars)
    assert miss.avoidability == MISS_AVOIDABLE
    # The full "why no trades" section (with the missed
    # block) renders in the Details view, not the condensed hub.
    res = _mt5_status(runner._command_context(), ["details"])
    text = res.text or ""
    assert "missed opportunities" in text
    assert "avoidable" in text
    assert "levels_h4_sup_buy" in text
