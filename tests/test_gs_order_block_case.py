"""Order-block case study — the Dec 2-3, 2026 regression fixture.

Owner case (verified in this tree, base 63626225):
  order_block LONG, entry 3,658.5, stop 3,643.7, target 3,690.4
  (2.16R), D1 bearish / H4 flat, volume 0.72x, no lower-TF
  confirmation.  Price swept to a low of 3,641.33 (owner's chart —
  NOT the MT5 export M1 low of 3,637.55, which does not match his
  chart), H1 candles closed below the stop (structural invalidation
  by the OB's own rule), then recovered to 3,690.5.

The four rulings the fixture pins:
  (a) the broker stop sits beyond structural invalidation PLUS a
      volatility buffer — the case stop (3,643.7, ~0.10 ATR past
      invalidation 3,645.63) was inside the sweep zone;
  (b) an H1 close through the far edge INVALIDATES the setup — the
      original trade is dead, never resurrected because price
      eventually hit the old target;
  (c) the recovery is a SEPARATE re-entry candidate (sweep +
      reclaim) with its own entry, stop and risk;
  (d) never move the stop further away after being stopped out.

Plus the three system fixes the case exposed:
  (1) placeholder conviction (SLEEVE_BASE_SCORE 60.0 -> "Marginal
      conviction, score 60") replaced by empirically calibrated
      conviction per playbook/session/regime, separate from risk;
  (2) entry_zone was a single price (entry, entry) — "Zone
      3,658.5-3,658.5" — it must be the full OB rectangle, with the
      proposed entry, the structural invalidation and the buffered
      broker stop as separate objects;
  (3) three confluence systems (live/tf_reader.py, confluence.py,
      v2_confluence/engine.py) unified into one
      opportunity-assessment contract, with correlated evidence
      deduplicated (trendline + fib_flip + fresh_zone are ONE
      directional confirmation, not three; fresh_zone is NOT
      buying-pressure evidence);
  (4) "no lower TF confirms" means WAIT FOR CONFIRMATION, not
      immediate entry, unless the strategy explicitly declares AND
      validates first-touch execution.

Failing-first: every test here fails on base 63626225 (the new
modules do not exist; entry_zone is a point; the reader falls back
to the setup entry; the stop has no calibrated buffer).
"""

import math

import pytest

# The owner's case numbers, as given (his chart is ground truth for
# the fixture — the MT5 export does not reproduce his feed).
CASE_ENTRY = 3658.5
CASE_STOP = 3643.7
CASE_TARGET = 3690.4
CASE_INVALIDATION = 3645.63  # the OB far edge (bottom), from the engine's OB
CASE_OB_TOP = 3658.5
CASE_OB_BOTTOM = 3645.63
CASE_LOW = 3641.33  # owner's chart low (NOT the MT5 M1 low 3637.55)
CASE_RECOVERY = 3690.5
CASE_ATR = 18.89


def _case_bars():
    """Synthetic H1 bars for the Dec 2-3 case, in order.

    Bar 0: the retest — low dips into the OB, close inside the zone.
    Bar 1: the sweep — low 3,641.33 (below the case stop), H1 close
      below the stop (3,642.0) — structural invalidation.
    Bar 2: still below — close 3,640.5 (the setup is dead).
    Bar 3: the reclaim — close back above invalidation (3,652.0).
    Bar 4: the recovery — high reaches the old target 3,690.5.
    """
    return [
        {"open": 3664.0, "high": 3666.0, "low": 3647.0, "close": 3652.0},
        {"open": 3652.0, "high": 3655.0, "low": CASE_LOW, "close": 3642.0},
        {"open": 3642.0, "high": 3646.0, "low": 3638.0, "close": 3640.5},
        {"open": 3640.5, "high": 3654.0, "low": 3640.0, "close": 3652.0},
        {"open": 3652.0, "high": 3692.0, "low": 3650.0, "close": 3688.0},
    ]


# ---------------------------------------------------------- (2) entry zone

def test_entry_zone_is_the_full_ob_rectangle():
    import pandas as pd

    from goldenswing.playbooks.order_block import _Engine, _to_signal
    # A minimal H1 frame that produces one OB setup: reuse the
    # engine directly on the case's OB.
    ob = {"direction": 1, "top": CASE_OB_TOP, "bottom": CASE_OB_BOTTOM,
          "ob_idx": 10, "formed_idx": 12}
    setup = _Engine._setup(ob, CASE_ATR, 14)
    assert setup["entry"] == pytest.approx(
        (CASE_OB_TOP + CASE_OB_BOTTOM) / 2.0)  # midpoint limit
    assert setup["invalidation"] == pytest.approx(CASE_OB_BOTTOM)
    sig = _to_signal(setup, pd.Timestamp("2026-12-03 08:00", tz="UTC"))
    # The zone is the OB rectangle, not a point at the entry.
    assert sig.entry_zone[0] == pytest.approx(CASE_OB_BOTTOM)
    assert sig.entry_zone[1] == pytest.approx(CASE_OB_TOP)
    assert sig.entry_zone[0] < sig.entry_zone[1]
    # Entry, invalidation and broker stop are separate objects.
    assert sig.entry_ref == pytest.approx(setup["entry"])
    assert sig.invalidation == pytest.approx(setup["invalidation"])
    assert sig.broker_stop == pytest.approx(setup["stop"])
    assert sig.broker_stop < sig.invalidation < sig.entry_ref


def test_broker_stop_is_beyond_invalidation_plus_buffer():
    from goldenswing.playbooks.order_block import OB_STOP_BUFFER_ATR, _Engine
    # The buffer is calibrated from the measured reclaim-sweep
    # distribution (prove/ob_measurement.json: reclaim sweeps max
    # 0.21 ATR, the case sweep 0.228 ATR) — it covers the
    # distribution with margin, NOT tuned to the Dec 3 trade.
    assert OB_STOP_BUFFER_ATR >= 0.25
    ob = {"direction": 1, "top": CASE_OB_TOP, "bottom": CASE_OB_BOTTOM,
          "ob_idx": 10, "formed_idx": 12}
    setup = _Engine._setup(ob, CASE_ATR, 14)
    # Broker stop = invalidation - buffer*ATR, strictly beyond.
    assert setup["stop"] == pytest.approx(
        CASE_OB_BOTTOM - OB_STOP_BUFFER_ATR * CASE_ATR)
    assert setup["stop"] < CASE_OB_BOTTOM
    # And it survives the case sweep (the point of the buffer):
    # the case low 3,641.33 stays above the buffered stop.
    assert setup["stop"] < CASE_LOW


# ---------------------------------------------------------- (1) conviction

def test_conviction_is_calibrated_not_placeholder():
    from goldenswing.execution.conviction import conviction_for
    # order_block, london / d1_down — the case's own cell (D1
    # bearish, London session): measured n=19, expectancy -0.172R.
    # It must NOT be the 60.0 placeholder ("Marginal").
    c = conviction_for("order_block", "london", "d1_down")
    assert c is not None
    assert c["score"] != 60.0
    assert c["n"] >= 10
    assert c["expectancy"] < 0  # the measurement says this cell loses
    assert c["source"] == "measured"
    # The one positive cell (asian / d1_up, +0.226R) scores higher
    # than any losing cell — conviction tracks the measurement.
    best = conviction_for("order_block", "asian", "d1_up")
    worst = conviction_for("order_block", "late_ny", "d1_down")
    assert best["score"] > worst["score"]
    assert best["expectancy"] > 0 > worst["expectancy"]


def test_conviction_unmeasured_playbook_is_honest():
    from goldenswing.execution.conviction import conviction_for
    # A playbook with no measurement returns None — never a
    # made-up score.  The alert must say "unmeasured", not 60.
    assert conviction_for("no_such_playbook", "london", "d1_up") is None


# ---------------------------------------------------------- (3) confluence

def test_confluence_dedup_correlated_evidence():
    from goldenswing.execution.opportunity_assessment import deduplicate_evidence
    groups = deduplicate_evidence(
        ["trendline", "fib_flip", "fresh_zone"])
    # trendline + fib_flip + fresh_zone are ONE directional
    # confirmation, not three independent ones.
    directional = [g for g in groups if g.kind == "directional"]
    assert len(directional) == 1
    assert sorted(directional[0].members) == [
        "fib_flip", "fresh_zone", "trendline"]
    # fresh_zone is NOT buying-pressure evidence.
    pressure = [g for g in groups if g.kind == "pressure"]
    assert not any("fresh_zone" in g.members for g in pressure)


def test_v2_engine_is_wired_into_the_assessment():
    from goldenswing.execution.opportunity_assessment import assess_opportunity
    from goldenswing.v2_confluence.engine import Factor
    # Two factors from DIFFERENT mechanisms at the same level are
    # independent evidence (count both); two from the SAME source
    # bar are one event (count once) — the v2 engine's rule, now
    # reachable from the execution path through the assessment.
    a = assess_opportunity(
        playbook="order_block", direction=1, entry=CASE_ENTRY,
        invalidation=CASE_INVALIDATION,
        broker_stop=CASE_STOP, targets=[CASE_TARGET],
        session="london", regime="d1_down",
        v2_factors=[
            Factor(category="structure", price=3650.0, anchor_idx=10,
                   label="sr_flip"),
            Factor(category="fvg", price=3650.0, anchor_idx=12,
                   label="bullish_fvg"),
        ])
    assert a.independent_factors == 2
    b = assess_opportunity(
        playbook="order_block", direction=1, entry=CASE_ENTRY,
        invalidation=CASE_INVALIDATION,
        broker_stop=CASE_STOP, targets=[CASE_TARGET],
        session="london", regime="d1_down",
        v2_factors=[
            Factor(category="structure", price=3650.0, anchor_idx=10,
                   label="sr_flip"),
            Factor(category="fvg", price=3650.0, anchor_idx=10,
                   label="bullish_fvg"),
        ])
    # Same source bar: one event described twice.
    assert b.independent_factors == 1


# ------------------------------------------------- (4) wait for confirmation

def test_no_lower_tf_confirmation_means_wait():
    from goldenswing.live.chart_read import ChartRead
    from goldenswing.live.tf_reader import TFReader
    reader = TFReader()
    # A lower-TF read EXISTS (M15, bias agrees) but does NOT
    # confirm (no displacement / no acceptance): the reader must
    # NOT fall back to the setup's own entry.  It waits — unless
    # the strategy declares first-touch AND that declaration is
    # validated.
    reads = {"M15": ChartRead(tf="M15", bias=1,
                              displacement="absent",
                              acceptance="absent"),
             "M5": None}
    _hunt_tf, decision, reason = reader.descent_route(
        "H1", reads, direction=1, confluence={},
        first_touch_declared=False, first_touch_validated=False)
    assert decision == "wait"
    assert "wait" in reason.lower() or "confirmation" in reason.lower()


def test_no_lower_tf_readable_is_not_a_wait():
    from goldenswing.live.tf_reader import TFReader
    reader = TFReader()
    # NO lower TF could be read at all (absent frames — a partial
    # stack): the reader has no measurement, so there is nothing
    # to wait for.  The setup's own entry is used (degraded-data
    # fallback, never a block on missing data).
    _hunt_tf, decision, reason = reader.descent_route(
        "H1", {}, direction=1, confluence={},
        first_touch_declared=False, first_touch_validated=False)
    assert decision == "setup"
    assert "absent" in reason.lower()


def test_first_touch_needs_declaration_and_validation():
    from goldenswing.live.chart_read import ChartRead
    from goldenswing.live.tf_reader import TFReader
    reader = TFReader()
    # A lower-TF read exists but does not confirm.
    reads = {"M15": ChartRead(tf="M15", bias=1,
                              displacement="absent",
                              acceptance="absent"),
             "M5": None}
    # Declared but NOT validated: still waits.
    _, d1, _ = reader.descent_route(
        "H1", reads, direction=1, confluence={},
        first_touch_declared=True, first_touch_validated=False)
    assert d1 == "wait"
    # Declared AND validated: the setup entry may be used.
    _, d2, _ = reader.descent_route(
        "H1", reads, direction=1, confluence={},
        first_touch_declared=True, first_touch_validated=True)
    assert d2 == "setup"


# ------------------------------------------- lifecycle states (b) (c) (d)

def test_h1_close_through_far_edge_invalidates():
    from goldenswing.execution.consolidated_desk import SetupLifecycle
    lc = SetupLifecycle(
        setup_id="ob-dec3", playbook="order_block", direction=1,
        entry=CASE_ENTRY, invalidation=CASE_INVALIDATION,
        broker_stop=CASE_STOP, target=CASE_TARGET,
        ob_top=CASE_OB_TOP, ob_bottom=CASE_OB_BOTTOM)
    assert lc.state == "READY"
    bars = _case_bars()
    assert lc.on_bar(bars[0]) == "READY"
    # Bar 1: H1 close (3,642.0) below the stop/invalidation.
    assert lc.on_bar(bars[1]) == "INVALIDATED"
    # The setup is dead: later bars cannot resurrect it.
    assert lc.on_bar(bars[2]) == "INVALIDATED"
    assert lc.on_bar(bars[3]) == "INVALIDATED"
    assert lc.on_bar(bars[4]) == "INVALIDATED"


def test_recovery_is_a_separate_reclaim_candidate():
    from goldenswing.execution.consolidated_desk import SetupLifecycle
    lc = SetupLifecycle(
        setup_id="ob-dec3", playbook="order_block", direction=1,
        entry=CASE_ENTRY, invalidation=CASE_INVALIDATION,
        broker_stop=CASE_STOP, target=CASE_TARGET,
        ob_top=CASE_OB_TOP, ob_bottom=CASE_OB_BOTTOM)
    bars = _case_bars()
    for b in bars[:3]:
        lc.on_bar(b)
    assert lc.state == "INVALIDATED"
    # Bar 3 reclaims (close back above invalidation): the recovery
    # is a SEPARATE candidate with its own entry/stop/risk — never
    # the original trade coming back to life.
    cand = lc.reclaim_candidate(bars[3])
    assert cand is not None
    assert cand["setup_id"] != "ob-dec3"
    assert cand["kind"] == "sweep_reclaim"
    assert cand["entry"] > CASE_INVALIDATION
    assert cand["stop"] < CASE_INVALIDATION
    assert cand["stop"] < cand["entry"]
    # The original setup stays INVALIDATED even as the reclaim
    # candidate forms.
    assert lc.state == "INVALIDATED"


def test_first_touch_stops_out_before_target_on_the_fixture():
    from goldenswing.execution.consolidated_desk import SetupLifecycle
    # First-touch entry on the fixture: the sweep takes the case
    # stop (3,643.7) before the target — a -1R loss, and the later
    # recovery to 3,690.5 does NOT turn it into a win.
    lc = SetupLifecycle(
        setup_id="ob-dec3", playbook="order_block", direction=1,
        entry=CASE_ENTRY, invalidation=CASE_INVALIDATION,
        broker_stop=CASE_STOP, target=CASE_TARGET,
        ob_top=CASE_OB_TOP, ob_bottom=CASE_OB_BOTTOM)
    bars = _case_bars()
    lc.on_bar(bars[0])  # entered on first touch
    outcome = lc.trade_outcome(bars[1:])
    assert outcome["reason"] == "stop"
    assert outcome["r"] == pytest.approx(-1.0)
    # The recovery bar does not change the booked outcome.
    assert lc.trade_outcome(bars[1:])["reason"] == "stop"


def test_never_widen_the_stop_after_a_stop_out():
    from goldenswing.execution.mt5_runner import MT5Runner
    # The runner refuses any stop modification that moves the stop
    # further from the entry (widens risk) — after a stop-out, and
    # in general.  A long's stop may only move UP (tighter), never
    # DOWN.
    assert MT5Runner._stop_is_widening(
        direction=1, entry=3658.5, old_stop=3643.7,
        new_stop=3640.0) is True
    assert MT5Runner._stop_is_widening(
        direction=1, entry=3658.5, old_stop=3643.7,
        new_stop=3650.0) is False
    assert MT5Runner._stop_is_widening(
        direction=-1, entry=3658.5, old_stop=3670.0,
        new_stop=3675.0) is True
    assert MT5Runner._stop_is_widening(
        direction=-1, entry=3658.5, old_stop=3670.0,
        new_stop=3660.0) is False


# ------------------------------------------------------- replay variants

def test_three_entry_variants_on_the_fixture():
    """First-touch / confirmation / reclaim on the Dec 2-3 fixture.

    first-touch: stopped out (-1R), recovery does not count.
    confirmation: no lower-TF confirmation arrives before the
      invalidation, so no trade (0R, no loss).
    reclaim: enters the sweep+reclaim candidate after bar 3 and
      rides the recovery toward the old target (positive R).
    """
    from goldenswing.execution.ob_replay import replay_variants
    res = replay_variants(_case_bars(), entry=CASE_ENTRY,
                          invalidation=CASE_INVALIDATION,
                          broker_stop=CASE_STOP,
                          target=CASE_TARGET, atr=CASE_ATR)
    assert res["first_touch"]["r"] == pytest.approx(-1.0)
    assert res["first_touch"]["reason"] == "stop"
    assert res["confirmation"]["r"] == pytest.approx(0.0)
    assert res["confirmation"]["reason"] == "no_confirmation"
    assert res["reclaim"]["r"] > 0
    assert res["reclaim"]["reason"] == "target"


def test_variants_on_a_larger_independent_sample():
    """The same three variants on real H1 OB setups OUTSIDE the
    Dec 2-3 window (Jan-Jun 2026 holdout) — the fixture alone must
    never decide the rule.  Metrics, not a verdict on one trade:
    MAE/MFE, stop-before-target, invalidation, reclaim, expectancy.
    """
    from goldenswing.execution.ob_replay import replay_sample
    res = replay_sample()
    assert res["n_setups"] >= 20
    for variant in ("first_touch", "confirmation", "reclaim"):
        m = res[variant]
        for k in ("mae_atr", "mfe_atr", "stop_before_target",
                  "invalidation", "reclaim", "expectancy"):
            assert k in m, f"{variant} missing {k}"
        assert math.isfinite(m["expectancy"])
    # The measurement is recorded, not asserted as a winner: the
    # point is that the variants are MEASURED on the sample.
    assert res["window"] == "2026-01-01/2026-06-30"
