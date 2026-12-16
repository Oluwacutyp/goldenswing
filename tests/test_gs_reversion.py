"""Slice S6 (REVERSION) — the two mean-reversion playbooks wired
into the S1 shared mechanisms, plus their own reads.

Failing-first: every test below fails on base ``ee37304`` (the
methods/keys it asserts do not exist there) and passes after the
slice lands.  Fixtures are imported from test_mean_reversion.py
(the family's own deterministic H1/M15/M5 builders — the same
pattern that file uses for test_step14_setup_lifecycle).

What this file pins (audit §§4–5, AUCTION S5 precedent):

- S1 wiring: control/ladder arms on ``candidates()`` (the ladder
  arm refuses sub-floor fills on the ACTUAL fill and names the
  structural ladder); ``r_floor`` / ``ladder`` / ``runner_rule`` /
  ``reentry_anchor`` / ``holding_horizon`` / ``expected_hold_bars`` /
  ``setup_expiry`` on the signal context.
- Management clock (audit §4(e)): the M5 instance is managed on
  its trigger clock (M5) — the scalp profile's numbers are trigger
  bars and the turn window's own scale is 24 M5 bars; the M15
  instance keeps the formation clock (H1).  The declaration drives
  the resolved profile (not a rename): validity 24 M5 bars, stall
  by_bar 12 M5 bars, exit_clock M5.
- Divergence as a weighed verdict (both playbooks): the situation
  engine's own RSI-divergence family (regular = reversal, hidden =
  continuation) classified for/against/none/absent against the fade
  direction, read from the snapshot when threaded and from the
  formation frame via the situation's own ``build_tf_state``
  otherwise — never re-derived in the detector.
- Failed continuation: momentum-at-break, divergence and the H4
  regime read recorded on the context (the reads the gate is built
  from — the gate itself is measured first, see the lane record's
  pre-registered rules; its tests land with it).
- Absorption labeled unmeasurable (audit gap 8 root cause): the
  context says so, never fakes a read.
- Per-family measurement (``backtest/family_measurement.py``):
  MFE/MAE/target-reach from bar ranges, realized vs potential R.

The A/B defaults (``default_exit_mode``) and the gate adoptions are
decided by the measurement on the fresh export — see
``~/workspace/gs-reversion-verify/LANE_RECORD.md`` (pre-registered
rules) and ``prove/measure_reversion.py``.  This file pins the
mechanism; the prove script pins the numbers.
"""
from __future__ import annotations

import pandas as pd
import pytest
from conftest import extend_flat
from test_mean_reversion import (
    _exhausted_h1,
    _exhausted_m15,
    _fade_pb,
    _fc_h1,
    _fc_pb,
    _m5_from_h1,
    _m15_from_h1,
    _set_tail,
    _situation,
    _stall_h1,
    _stall_m15,
)

from goldenswing.backtest.family_measurement import (
    measure_outcome,
    summarize_family,
)
from goldenswing.backtest.harness import (
    ExitConfig,
    simulate_signal_v2,
)
from goldenswing.execution.mt5_runner import management_block_for
from goldenswing.live.management_profiles import profile_for
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.mean_reversion import (
    MeanReversionExtensionFadePlaybook,
    MeanReversionFailedContinuationPlaybook,
)


@pytest.fixture(autouse=True)
def _pin_reference_control_arm(monkeypatch):
    """These tests pin the family's construction mechanics
    (gate, turn, context, runner wiring) on single-day
    fixtures, which carry no prior day.  They run on the
    developing-anchor CONTROL arm explicitly; the live
    default (prior_day since the round-5 A/B) and the
    prior-day arm's own firing are pinned in
    test_gs_fade_prior_va.py."""
    for cls in (MeanReversionExtensionFadePlaybook,
                MeanReversionFailedContinuationPlaybook):
        monkeypatch.setattr(
            cls, "default_reference_mode",
            "developing_anchor")

# ------------------------------------------------------------ fixtures

def _fade_run_m15(h1):
    """The stall day on M15 with a run AFTER the turn: the same
    turn tail as _stall_m15 (the turn fires at bar 93), then a
    descent through the POC (~1999.9) and the opposite edge
    (~1998.7) so TP1/TP2 actually bank in the simulation."""
    m15 = _m15_from_h1(h1, extra_bars=24)
    tail = [2011.8, 2011.2, 2011.7, 2011.3, 2010.6, 2010.2,
            2009.8, 2009.4, 2008.0, 2006.5, 2005.0, 2003.5,
            2002.0, 2000.5, 1999.5, 1998.5, 1998.0, 1997.5,
            1997.0, 1996.5, 1996.0, 1995.5, 1995.0, 1994.5]
    return _set_tail(m15, 92, tail)


def _late_turn_m15(h1):
    """The stall day on M15, but the turn comes LATE and LOW:
    flat closes after the stall window opens (no break of the
    last confirmed minor swing low), then one drop bar to
    2006.0 — the entry sits ~6 points from the POC, so TP1
    pays well under the 1.50R floor on the fill.  The control
    arm still trades it (today's behaviour); the ladder arm
    must refuse it.  The tail runs through the frame's last
    bar so the open/close chain continues past the drop (the
    fill is the next bar's open — a stale interpolated open
    would gap the fill back up and un-refuse it)."""
    m15 = _m15_from_h1(h1, extra_bars=16)
    tail = [2012.2, 2012.0, 2012.3, 2012.1, 2012.4, 2012.2,
            2012.3, 2012.0, 2012.2, 2012.1, 2012.3, 2012.0,
            2006.0, 2006.2, 2006.0, 2005.8, 2006.1, 2005.9,
            2006.0, 2005.8]
    return _set_tail(m15, 88, tail)


def _textbook_divergence_h1():
    """A 42-bar H1 frame carrying a textbook regular bullish
    divergence: a strong first leg to a low, a bounce, then a
    weaker second leg to a LOWER low — the situation's own
    divergence family reads it active (bull_reg, direction
    +1) from 41 bars on, inactive at 40 (confirmation lag).
    The prices are the read's own textbook shape, not a
    fitted case: any frame with two confirmed pivots and
    |dRSI| >= 2.0 behaves the same."""
    closes = ([2000.0] * 20 + [1998, 1996, 1994, 1992, 1990]
              + [1991, 1992, 1993, 1994]
              + [1993.5, 1993, 1992.5, 1992, 1991.5, 1991,
                 1990.5, 1990, 1989.5, 1989]
              + [1990, 1990.5, 1991])
    return pd.DataFrame({
        "open": closes,
        "high": [c + 0.3 for c in closes],
        "low": [c - 0.3 for c in closes],
        "close": closes,
        "volume": [100] * len(closes)},
        index=pd.date_range("2026-01-05 00:00", periods=len(closes),
                            freq="1h"))


def _h4_from_h1(h1):
    """A real H4 frame resampled from the H1 fixture (the
    HTF read's frame path needs a genuine H4 clock, not an
    M15-density frame relabeled)."""
    return h1.resample("4h").agg(
        {"open": "first", "high": "max", "low": "min",
         "close": "last", "volume": "sum"})


def _fade_candidates(h1, m15, *, mode, cost=None):
    pb = MeanReversionExtensionFadePlaybook()
    pb.set_formation(h1, "H1")
    ctx = EngineContext(df=extend_flat(m15), states=[], years=1.0,
                        instrument="XAUUSD")
    return pb.candidates(ctx, exit_mode=mode, cost=cost)


def _fc_candidates(h1, m15, *, mode, cost=None):
    pb = MeanReversionFailedContinuationPlaybook()
    pb.set_formation(h1, "H1")
    ctx = EngineContext(df=extend_flat(m15), states=[], years=1.0,
                        instrument="XAUUSD")
    return pb.candidates(ctx, exit_mode=mode, cost=cost)


# ------------------------------------------------------- S1 exit arms

def test_control_arm_is_todays_behavior():
    """``exit_mode="control"`` reproduces the current research
    path exactly: the same signal, the same v2 partial+trail
    outcome (no floor, no ladder)."""
    h1 = _stall_h1()
    m15 = _fade_run_m15(h1)
    cands = _fade_candidates(h1, m15, mode="control")
    assert len(cands) == 1
    cand = cands[0]
    assert cand.playbook == "mean_reversion_extension_fade"
    assert cand.outcome.ladder is False
    direct = simulate_signal_v2(
        extend_flat(m15), cand.outcome.signal)
    assert direct is not None
    assert cand.outcome.r_net == pytest.approx(direct.r_net)
    assert "exit arm: control" in cand.thesis


def test_ladder_arm_keeps_clearing_fade_and_names_ladder():
    """The stall fixture's fade clears the floor on the fill
    (TP1 ~2.8R): the ladder arm keeps it, banks TP1 = POC,
    and names the runner + fractions.  TP2 is the next R rung,
    NOT the opposite edge: VAL sits ~0.3R beyond POC, so the
    S1 1.0R step rule calls it the same rung re-priced (the
    AUCTION lane's pinned S1 contract)."""
    h1 = _stall_h1()
    m15 = _fade_run_m15(h1)
    cands = _fade_candidates(h1, m15, mode="ladder")
    assert len(cands) == 1
    cand = cands[0]
    assert cand.outcome.ladder is True
    assert cand.outcome.tp1_taken is True
    assert cand.outcome.tp2_taken is True
    ctx = cand.context
    assert ctx["r_floor"]["decision"] == "trade"
    assert ctx["r_floor"]["first_net_r"] >= 1.50
    ladder = ctx["ladder"]
    assert ladder["fractions"] == [0.50, 0.25, 0.25]
    legs = {leg["role"]: leg for leg in ladder["legs"]}
    assert legs["tp1"]["price"] == pytest.approx(
        cand.outcome.signal.targets[0])
    assert legs["tp1"]["source"] == "structural_target"
    # The declared ladder is the proposal-time declaration
    # (entry reference + playbook stop); the harness
    # re-declares it on the actual fill + buffered stop, so
    # the executed TP2 rung sits deeper than the proposal one
    # — S1 by design ("the order path re-declares it on the
    # executed geometry at placement").  What must hold on
    # the proposal is the ladder's own contract: TP2 is
    # exactly one 1.0R step beyond TP1.
    assert legs["tp2"]["source"] == "r_rung"
    assert legs["tp2"]["r_multiple"] == pytest.approx(
        legs["tp1"]["r_multiple"] + 1.0, abs=1e-9)
    # And the executed ladder keeps the same shape on its own
    # geometry: TP2 beyond TP1.  (The runner trails — the
    # Outcome carries no fixed runner price; the proposal
    # ladder's runner ordering is asserted on the legs above.)
    assert cand.outcome.tp2_price < cand.outcome.tp1_price
    if cand.direction < 0:
        assert legs["runner"]["price"] < legs["tp2"]["price"]
    else:
        assert legs["runner"]["price"] > legs["tp2"]["price"]
    assert "thesis holds" in ctx["runner_rule"]
    assert "exit arm: ladder" in cand.thesis


def test_ladder_arm_refuses_sub_floor_late_fade():
    """A turn that comes late, near the POC: TP1 pays well
    under 1.50R on the actual fill.  Control trades it (today);
    the ladder refuses it (no candidate)."""
    h1 = _stall_h1()
    m15 = _late_turn_m15(h1)
    ctl = _fade_candidates(h1, m15, mode="control")
    assert len(ctl) == 1
    assert ctl[0].context["r_floor"]["decision"] == "refuse"
    assert ctl[0].context["r_floor"]["first_net_r"] < 1.50
    lad = _fade_candidates(h1, m15, mode="ladder")
    assert lad == []


def test_ladder_arm_refuses_sub_floor_failed_continuation():
    """The failed-continuation fixture's break fires with TP1
    (POC) under the floor on the fill: control trades it, the
    ladder refuses it."""
    h1 = _fc_h1()
    m15 = _m15_from_h1(h1)
    ctl = _fc_candidates(h1, m15, mode="control")
    assert len(ctl) == 1
    assert ctl[0].context["r_floor"]["decision"] == "refuse"
    assert ctl[0].context["r_floor"]["first_net_r"] < 1.50
    lad = _fc_candidates(h1, m15, mode="ladder")
    assert lad == []


def test_candidates_rejects_unknown_exit_mode():
    h1 = _stall_h1()
    m15 = _stall_m15(h1)
    with pytest.raises(ValueError):
        _fade_candidates(h1, m15, mode="sideways")


def test_candidates_cost_threads_the_measurement_spread():
    """The measurement spread ($0.24/trade on the fresh export)
    threads through to the harness cost — both arms measured on
    the same cost."""
    h1 = _stall_h1()
    m15 = _fade_run_m15(h1)
    cheap = _fade_candidates(h1, m15, mode="control", cost=0.24)
    default = _fade_candidates(h1, m15, mode="control")
    assert len(cheap) == len(default) == 1
    assert cheap[0].outcome.r_net > default[0].outcome.r_net


# ------------------------------------------------- S1 context wiring

def test_context_carries_s1_wiring_fade():
    h1 = _stall_h1()
    m15 = _stall_m15(h1)
    sig = _fade_pb(h1).live_signal([], len(m15) - 1, m15)[0]
    ctx = sig.live_context
    assert ctx["r_floor"]["decision"] == "trade"
    ladder = ctx["ladder"]
    assert [leg["role"] for leg in ladder["legs"]] == \
        ["tp1", "tp2", "runner"]
    assert "fade thesis holds" in ctx["runner_rule"]
    anchor = ctx["reentry_anchor"]
    assert anchor["kind"] == "value_area"
    assert anchor["top"] == pytest.approx(
        ctx["value"]["vah"])
    assert anchor["bottom"] == pytest.approx(
        ctx["value"]["val"])
    assert anchor["tf"] == "H1"
    assert ctx["holding_horizon"] == "intraday"
    assert ctx["expected_hold_bars"] == 16
    assert ctx["setup_expiry"]["void_level"] == pytest.approx(
        ctx["extension"]["extreme_price"])


def test_context_carries_s1_wiring_failed_continuation():
    h1 = _fc_h1()
    m15 = _m15_from_h1(h1)
    sig = _fc_pb(h1).live_signal([], len(m15) - 1, m15)[0]
    ctx = sig.live_context
    assert ctx["r_floor"]["decision"] == "refuse"
    # Battery33: POC/opposite edge pay 0.78R/0.86R — nothing
    # clears the 1.50R floor, so the declared ladder is empty
    # alongside the refusal (no sub-floor TP1 leg invented).
    assert ctx["r_floor"]["first_net_r"] == pytest.approx(
        0.784, abs=0.01)
    assert ctx["ladder"]["tp1"] is None
    assert ctx["ladder"]["legs"] == []
    assert ctx["reentry_anchor"]["kind"] == "value_area"
    assert ctx["holding_horizon"] == "intraday"
    assert ctx["expected_hold_bars"] == 16


def test_management_block_carries_declared_ladder():
    """Slice S1: the declared ladder rides the management block
    so the order path and the fill can carry it into the
    position context without recomputing it."""
    h1 = _stall_h1()
    m15 = _stall_m15(h1)
    sig = _fade_pb(h1).live_signal([], len(m15) - 1, m15)[0]
    block = management_block_for("mean_reversion_extension_fade",
                                 sig)
    assert block["ladder"] is not None
    assert [leg["role"] for leg in block["ladder"]["legs"]] == \
        ["tp1", "tp2", "runner"]


# ------------------------------------------------- management clock

def test_m5_instance_manages_on_m5_not_h1():
    """Audit §4(e): the M5 fade's management clock is its
    trigger clock (M5), not the formation clock.  The
    declaration drives the resolved profile — validity 24 M5
    bars (2h, the turn window's own scale), stall by_bar 12
    M5 bars, exit_clock M5 — not a rename."""
    h1 = _stall_h1()
    m5 = _m5_from_h1(h1, extra_bars=24)
    m5 = _set_tail(m5, 276, [2011.9, 2011.4, 2010.9, 2011.5,
                             2011.0, 2010.3, 2009.8, 2009.3,
                             2008.9, 2008.5, 2008.1, 2007.7]
                   + [2007.3] * 12)
    sig = _fade_pb(h1, trigger_tf="M5").live_signal(
        [], len(m5) - 1, m5)[0]
    ctx = sig.live_context
    assert ctx["management_horizon"] == "scalp"
    assert ctx["management_context_timeframe"] == "M5"
    assert ctx["scenario_clocks"]["management_tf"] == "M5"
    assert ctx["expected_hold_bars"] == 24
    block = management_block_for("mean_reversion_extension_fade",
                                 sig)
    assert block["management_policy_id"] == "standard_scalp_v1"
    assert block["management_context_timeframe"] == "M5"
    plan = block["management_plan"]
    assert plan["management_tf"] == "M5"
    assert plan["profile"]["validity_window_bars"] == 24
    assert plan["profile"]["exit_clock"] == "M5"
    assert plan["profile"]["stall"]["by_bar"] == 12
    assert plan["time_stop"]["clock"] == "M5"


def test_m15_instance_keeps_h1_management():
    """The audit §4(e) split: the M15 instance keeps the H1
    management clock — its thesis terms are H1 closes and the
    trend profile's 8 H1 bars are its own scale."""
    h1 = _stall_h1()
    m15 = _stall_m15(h1)
    sig = _fade_pb(h1).live_signal([], len(m15) - 1, m15)[0]
    ctx = sig.live_context
    assert ctx["management_context_timeframe"] == "H1"
    assert ctx["scenario_clocks"]["management_tf"] == "H1"
    assert ctx["expected_hold_bars"] == 16
    block = management_block_for("mean_reversion_extension_fade",
                                 sig)
    assert block["management_context_timeframe"] == "H1"
    assert block["management_plan"]["management_tf"] == "H1"
    assert block["management_plan"]["profile"][
        "validity_window_bars"] == 16


def test_scalp_profile_resolves_on_m5_clock():
    """The shared machinery itself (XD-4): the scalp profile
    on the M5 clock is 1 H1 bar of progress and a 24-M5-bar
    validity — the numbers the M5 declaration resolves to.
    On H1 the same profile is 12 H1 bars / 24 H1 bars: the
    mismatch the audit names."""
    m5 = profile_for(style="scalp", clock_tf="M5")
    assert m5.progress_h1_bars == 1
    assert m5.validity_window_bars == 24
    assert m5.stall_definition["by_bar"] == 12
    assert m5.exit_clock == "M5"
    h1 = profile_for(style="scalp", clock_tf="H1")
    assert h1.progress_h1_bars == 12
    assert h1.validity_window_bars == 24
    assert h1.exit_clock == "H1"


# ------------------------------------------------------- divergence

def _div_snapshot(*, direction, family="bear_reg", active=True):
    """A situation snapshot whose formation-TF momentum block
    carries the given divergence read."""
    snap = _situation(phase="range", bias=0)
    snap["per_tf"]["H1"]["momentum"] = {
        "divergence": {"active": active, "direction": direction,
                       "family": family}}
    return snap


def test_divergence_verdict_classification():
    """The verdict rule, pre-declared from the family's own
    semantics (regular = reversal, hidden = continuation; the
    direction field is the read's implied direction): for iff
    active and pointing with the fade, against iff active and
    pointing with the extension, none iff measured-inactive,
    absent iff unmeasured."""
    pb = MeanReversionExtensionFadePlaybook()
    # Fade direction -1 (short fade of an up-extension).
    assert pb._classify_divergence(
        {"active": True, "direction": -1, "family": "bear_reg"},
        fade_d=-1)["verdict"] == "for"
    assert pb._classify_divergence(
        {"active": True, "direction": 1, "family": "bull_reg"},
        fade_d=-1)["verdict"] == "against"
    assert pb._classify_divergence(
        {"active": True, "direction": -1, "family": "bear_hid"},
        fade_d=-1)["verdict"] == "for"
    assert pb._classify_divergence(
        {"active": True, "direction": 1, "family": "bull_hid"},
        fade_d=-1)["verdict"] == "against"
    assert pb._classify_divergence(
        {"active": False, "direction": 0, "family": None},
        fade_d=-1)["verdict"] == "none"
    assert pb._classify_divergence(None, fade_d=-1)["verdict"] \
        == "absent"
    assert pb._classify_divergence(
        {"active": True, "direction": 1, "family": "bull_reg"},
        fade_d=1)["verdict"] == "for"


def test_fade_divergence_for_from_snapshot():
    """An up-extension fading short with a bearish regular
    divergence live (price higher high, RSI lower high — a
    reversal down) reads FOR the fade, from the snapshot."""
    h1 = _stall_h1()
    m15 = _stall_m15(h1)
    pb = _fade_pb(h1, _div_snapshot(direction=-1,
                                    family="bear_reg"))
    sigs = pb.live_signal([], len(m15) - 1, m15)
    assert len(sigs) == 1
    div = sigs[0].live_context["divergence"]
    assert div["verdict"] == "for"
    assert div["family"] == "bear_reg"
    assert div["source"] == "situation"


def test_fade_divergence_against_from_snapshot():
    """The same fade with a bullish regular divergence live
    (reversal UP — with the extension, against the fade) reads
    AGAINST.  Evidence-only until the measurement adopts the
    refusal (lane record's pre-registered rule): the signal
    still fires here."""
    h1 = _stall_h1()
    m15 = _stall_m15(h1)
    pb = _fade_pb(h1, _div_snapshot(direction=1,
                                    family="bull_reg"))
    sigs = pb.live_signal([], len(m15) - 1, m15)
    assert len(sigs) == 1
    div = sigs[0].live_context["divergence"]
    assert div["verdict"] == "against"
    assert div["source"] == "situation"


def test_fade_divergence_from_frame_without_snapshot():
    """No snapshot threaded: the read comes from the formation
    frame itself, via the situation's own build_tf_state — the
    same function the situation engine runs, never a
    re-derivation in the detector.  The stall fixture's day
    has only 23 H1 bars and the divergence family needs 24
    (RSI 14 + pivots 3+2 + min separation 5), so the read is
    honestly absent — the source names the frame that was
    consulted, the verdict that it measured nothing."""
    h1 = _stall_h1()
    m15 = _stall_m15(h1)
    sigs = _fade_pb(h1).live_signal([], len(m15) - 1, m15)
    assert len(sigs) == 1
    div = sigs[0].live_context["divergence"]
    assert div["source"] == "frame"
    assert div["verdict"] == "absent"
    assert div["family"] is None and div["direction"] is None


def test_fade_divergence_from_frame_reads_active_divergence():
    """The frame path reads a REAL active divergence, not just
    the absence: on the textbook frame the situation's own
    read is bull_reg (direction +1) from 41 bars on.  For a
    short fade (+1 is the extension direction) that is
    "against"; for a long fade it is "for"."""
    h1 = _textbook_divergence_h1()
    pb = _fade_pb(h1)
    pb.set_formation(h1, "H1")
    div = pb._divergence_verdict(-1, f_idx=41)
    assert div["source"] == "frame"
    assert div["family"] == "bull_reg"
    assert div["direction"] == 1
    assert div["verdict"] == "against"
    assert pb._divergence_verdict(1, f_idx=41)["verdict"] == "for"


def test_fade_divergence_read_is_taken_at_the_decision_bar():
    """The read is taken at the decision bar, not any earlier
    bar: on the textbook frame it is inactive at 40 bars
    (confirmation lag — "none") and active at 41 ("against"
    for a short fade).  f_idx is an index, so 40 bars means
    f_idx=39 and 41 bars f_idx=40."""
    h1 = _textbook_divergence_h1()
    pb = _fade_pb(h1)
    pb.set_formation(h1, "H1")
    assert pb._divergence_verdict(-1, f_idx=39)["verdict"] == "none"
    assert pb._divergence_verdict(-1, f_idx=40)["verdict"] == "against"


def test_exhausted_fade_divergence_reads_at_decision_bar():
    """The post-exhaustion fade reads divergence at the
    decision bar (the turn), not at the stall — the read that
    fires with the signal.  The snapshot is threaded but
    carries no momentum block, so the read falls to the
    formation frame; the frame is below the family's floor,
    so the verdict is honestly absent."""
    h1 = _exhausted_h1()
    m15 = _exhausted_m15(h1)
    pb = _fade_pb(h1, _situation(phase="clean_trend", bias=1))
    sigs = pb.live_signal([], len(m15) - 1, m15)
    assert len(sigs) == 1
    div = sigs[0].live_context["divergence"]
    assert div["source"] == "frame"
    assert div["verdict"] == "absent"


# ------------------------------------------- failed continuation reads

def _htf_snapshot(*, phase="clean_trend", bias=1):
    snap = _situation(phase="range", bias=0)
    snap["per_tf"]["H4"] = {"bias": bias,
                            "structure_phase": phase}
    return snap


def test_failed_continuation_records_break_reads():
    """The break is no longer the whole evidence: the signal
    carries momentum-at-break (the trend family's own read),
    the divergence verdict, and the H4 regime read — each with
    its source named."""
    h1 = _fc_h1()
    m15 = _m15_from_h1(h1)
    h4 = _h4_from_h1(h1)
    pb = MeanReversionFailedContinuationPlaybook()
    pb.set_formation(h1, "H1")
    pb.set_situation(_htf_snapshot())
    pb.set_htf_frame(h4, "H4")
    sigs = pb.live_signal([], len(m15) - 1, m15)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    mom = ctx["momentum_at_break"]
    assert mom["state"] in ("sustained", "decaying", "absorbed")
    assert mom["source"] == "formation_frame"
    div = ctx["divergence"]
    assert div["verdict"] in ("for", "against", "none", "absent")
    htf = ctx["htf_regime"]
    assert htf["tf"] == "H4"
    assert htf["structure_phase"] == "clean_trend"
    assert htf["bias"] == 1
    assert htf["source"] == "situation"


def test_failed_continuation_htf_from_frame_without_snapshot():
    """No snapshot: the H4 read comes from the threaded H4
    frame's own state, via the situation's build_tf_state.
    The resampled fixture frame is too short for the full
    regime read, so the phase is honestly absent — the test
    pins the source and the shape, not a phase value."""
    h1 = _fc_h1()
    m15 = _m15_from_h1(h1)
    h4 = _h4_from_h1(h1)
    pb = MeanReversionFailedContinuationPlaybook()
    pb.set_formation(h1, "H1")
    pb.set_htf_frame(h4, "H4")
    sigs = pb.live_signal([], len(m15) - 1, m15)
    assert len(sigs) == 1
    htf = sigs[0].live_context["htf_regime"]
    assert htf["tf"] == "H4"
    assert htf["source"] == "frame"
    assert htf["structure_phase"] is None
    assert htf["bias"] is None


def test_failed_continuation_htf_absent_without_frame():
    """No snapshot H4 and no threaded H4 frame: the read is
    ABSENT — recorded, never a refusal on unmeasured evidence."""
    h1 = _fc_h1()
    m15 = _m15_from_h1(h1)
    sigs = _fc_pb(h1).live_signal([], len(m15) - 1, m15)
    assert len(sigs) == 1
    htf = sigs[0].live_context["htf_regime"]
    assert htf["structure_phase"] is None
    assert htf["source"] == "absent"


# ------------------------------------------------------- absorption

def test_absorption_labeled_unmeasurable_on_both():
    """Audit gap 8 root cause: absorption needs resting +
    traded volume at the level; MT5 tick volume has neither.
    The context says so on every signal — never a faked read."""
    h1 = _stall_h1()
    m15 = _stall_m15(h1)
    fade = _fade_pb(h1).live_signal([], len(m15) - 1, m15)[0]
    assert fade.live_context["absorption"]["measured"] is False
    assert "tick volume" in \
        fade.live_context["absorption"]["reason"]
    h1b = _fc_h1()
    m15b = _m15_from_h1(h1b)
    fc = _fc_pb(h1b).live_signal([], len(m15b) - 1, m15b)[0]
    assert fc.live_context["absorption"]["measured"] is False


# ------------------------------------------------- family measurement

def _measured_frame():
    """A 10-bar frame where a long fills at the open of bar 1
    (100), runs to 106 (bar 4), dips to 98 (bar 2) and exits
    at bar 6 — MFE/MAE/TP-reach all hand-computable."""
    bars = [(100, 101, 99, 100, 10), (100, 102, 99.5, 101, 10),
            (101, 103, 98, 99, 10), (99, 104, 99, 103, 10),
            (103, 106, 102, 105, 10), (105, 105.5, 104, 104.5, 10),
            (104.5, 105, 103, 103.5, 10), (103.5, 104, 103, 103, 10),
            (103, 103.5, 102.5, 103, 10), (103, 103.5, 102.5, 103, 10)]
    idx = pd.date_range("2026-01-05 00:00", periods=len(bars),
                        freq="15min")
    return pd.DataFrame(
        bars, columns=["open", "high", "low", "close", "volume"],
        index=idx)


def test_family_measurement_math():
    """MFE/MAE from bar ranges (attainable excursion, not
    closes): fill 100, risk 2 (stop 98), TP1 104 / TP2 106.
    Best high 106 → MFE 3.0R; worst low 98 → MAE 1.0R; both
    targets touched intrabar."""
    from types import SimpleNamespace

    from goldenswing.golden.detector import GoldenSignal

    df = _measured_frame()
    sig = GoldenSignal(index=0, timestamp=df.index[0],
                       direction=1, score=64.0,
                       kind="mean_reversion_extension_fade",
                       factors=["test"], entry_zone=(100, 100),
                       entry_ref=100.0, invalidation=98.0,
                       targets=[104.0, 106.0], atr=2.0)
    oc = simulate_signal_v2(df, sig, exits=ExitConfig(cost=0.0))
    assert oc is not None
    meas = measure_outcome(df, SimpleNamespace(
        outcome=oc, playbook="mean_reversion_extension_fade"))
    assert meas is not None
    # Fill is the open of bar 1 (100); risk = fill - buffered
    # stop (98 - 0.25*2 = 97.5) = 2.5.
    assert meas["risk"] == pytest.approx(2.5)
    assert meas["mfe_r"] == pytest.approx((106 - 100) / 2.5)
    assert meas["mae_r"] == pytest.approx((100 - 98) / 2.5)
    assert meas["tp1_reached"] is True
    assert meas["tp2_reached"] is True
    assert meas["realized_r"] == pytest.approx(oc.r_net)
    assert meas["potential_r"] == pytest.approx(meas["mfe_r"])


def test_family_measurement_unreached_targets():
    """A trade that never reaches TP1: reach rates stay honest
    (False, not assumed)."""
    from types import SimpleNamespace

    from goldenswing.golden.detector import GoldenSignal

    df = _measured_frame()
    sig = GoldenSignal(index=0, timestamp=df.index[0],
                       direction=1, score=64.0,
                       kind="mean_reversion_extension_fade",
                       factors=["test"], entry_zone=(100, 100),
                       entry_ref=100.0, invalidation=98.0,
                       targets=[110.0, 112.0], atr=2.0)
    oc = simulate_signal_v2(df, sig, exits=ExitConfig(cost=0.0))
    assert oc is not None
    meas = measure_outcome(df, SimpleNamespace(
        outcome=oc, playbook="mean_reversion_extension_fade"))
    assert meas["tp1_reached"] is False
    assert meas["tp2_reached"] is False


def test_summarize_family_aggregates():
    rows = [
        {"playbook": "p", "signal_index": 1, "entry_index": 2,
         "exit_index": 3, "exit_reason": "target", "risk": 1.25,
         "mfe_r": 2.0, "mae_r": 0.5, "tp1_reached": True,
         "tp2_reached": False, "realized_r": 1.0,
         "potential_r": 2.0},
        {"playbook": "p", "signal_index": 5, "entry_index": 6,
         "exit_index": 7, "exit_reason": "stop", "risk": 1.25,
         "mfe_r": 0.4, "mae_r": 1.0, "tp1_reached": False,
         "tp2_reached": False, "realized_r": -1.0,
         "potential_r": 0.4},
    ]
    agg = summarize_family(rows)
    assert agg["n"] == 2
    assert agg["mean_mfe_r"] == pytest.approx(1.2)
    assert agg["mean_mae_r"] == pytest.approx(0.75)
    assert agg["tp1_reach"] == pytest.approx(0.5)
    assert agg["tp2_reach"] == pytest.approx(0.0)
    assert agg["realized_r"] == pytest.approx(0.0)
    assert agg["potential_r"] == pytest.approx(2.4)


# ------------------------------------------------------- runner wiring

def test_runner_threads_htf_frame_into_failed_continuation(
        tmp_path):
    """Slice S6: the runner threads the stack's H4 frame into
    the reversion playbooks (the set_h4_frame idiom) so the
    failed continuation's H4 regime read is measurable live
    without a snapshot H4 block — the registered setup's
    context carries the read with source "frame"."""
    from test_mean_reversion import _family_runner

    h1 = _fc_h1()
    m15_full = _m15_from_h1(h1)
    fc_idx = _fc_pb(h1).live_signal(
        [], len(m15_full) - 1, m15_full)[0].index
    m15 = m15_full.iloc[:fc_idx + 1]
    runner = _family_runner(tmp_path, h1, m15)
    runner._run_mean_reversion_family(("M15",), {},
                                      source="live_close")
    setups = [s for s in runner._setup_store.active()
              if s.playbook
              == "mean_reversion_failed_continuation"]
    assert len(setups) == 1
    ctx = setups[0].live_context
    htf = ctx["htf_regime"]
    assert htf["tf"] == "H4"
    assert htf["source"] == "frame"
    assert ctx["momentum_at_break"]["state"] in (
        "sustained", "decaying", "absorbed")
    assert ctx["divergence"]["verdict"] in (
        "for", "against", "none", "absent")


# ------------------------------------------------------- POC basis

def test_poc_basis_named_on_every_surface_of_the_signal():
    """POC is a target level on tick volume, never real
    liquidity: the basis rides the value block and the
    family field on every signal."""
    h1 = _stall_h1()
    m15 = _stall_m15(h1)
    sig = _fade_pb(h1).live_signal([], len(m15) - 1, m15)[0]
    ctx = sig.live_context
    assert ctx["volume_basis"] == "tick_volume"
    assert ctx["value"]["volume_basis"] == "tick_volume"
