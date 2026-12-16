"""GoldenSwing TREND slice (S4): the two trend/momentum playbooks
to real-trader standard.

Spec: audit §3 (trend_impulse_pullback) + §4
(trend_momentum_acceleration) in
``~/workspace/gs-strategy-program-verify/prove/audit-vol-trend.md``.
Audit §1's gaps/exact-fix were lost to a truncation marker in the
audit file itself (line 219 is literally "[truncated 17560 chars]");
the §1 fix was reconstructed by the VOL lane from the code + the
§2/§3/§4 template — recorded in
``~/workspace/gs-vol-verify/LANE_RECORD.md``. No numbers invented;
the only R floor is hot_scalp's 1.50R (conservative fallback).

What this slice does (playbook-owned):
- (a) 1.50R floor on the ACTUAL fill, via the S1 harness ladder
  (``simulate_signal_v2`` with ``ExitConfig(nina_ladder=True)``):
  refuse when no structural target clears the floor; TP1 moves to
  the first clearing target. Wired as the ladder exit arm.
- (b) The Nina ladder named in the signal: pullback TP1 = impulse
  extreme, TP2 = extreme + leg, TP3 = open runner while the trend
  state holds; acceleration TP1 = leg projection, TP2 = projection
  extended by one more leg (entry + 2x leg), TP3 = open runner
  while velocity stays >= 80th percentile and momentum stays
  sustained. Via the shared ``declare_ladder`` (no second ladder).
  Exit arm selected by ``candidates(exit_mode=...)``; the default
  follows the pre-registered A/B rule below.
- (c) Attainable-entry R assessment rides the signal context
  (``r_floor``: the floor assessment on the entry reference).
- (d) Holding horizon declared on the signal (intraday H4-formed /
  swing D1-formed; expected hold one validity window, 16
  management bars) + the setup expiry (the shared 6-bar validity
  window; a formation close beyond the thesis level voids it).
- (e) Hold policy: the S1 shared hold already covers TREND — the
  runner resolves the stamped anchor and ``_shared_hold_for``
  yields on it. Verified here (no new code unless the
  verification fails).
- (f) Re-entry: the signal stamps its anchor explicitly
  (``reentry_anchor``) — pullback: the defended-swing / impulse-
  origin band; acceleration: the broken-swing / origin band
  (the leg).
- (j) Chart fix: the registry comment claimed ``chart_studies`` is
  empty while the specs declare ("atr_band",) — corrected; a new
  "trend_geometry" study draws the family's own geometry
  (impulse origin/extreme, defended swing, turn swing / broken
  swing) from the signal's live_context on the formation clock.
  The ATR band stays, as a volatility-context overlay only.

Shared-path items NOT in this slice (recorded as follow-ups):
(g) trigger-kind stamped from intended_tf (relabeled 16 playbooks);
(h) dual geometry; (i) M30 / confluence / POC / fib-flip / storyline
/ absorption; order-time fill-R refusal (Group C follow-up);
(k) per-family measurement, incl. the 80th-percentile gate's hit
rate (Nina §Measurement).

Window: the recorded OANDA H1 window in-tree (2024-10-01 ->
2026-10-11, 11,987 bars); H4 and D1 resampled from it (the
family's formation clocks are H4/D1, its trigger clocks H1/H4).
Halves split by signal bar at mid, exactly as
``scripts/validate_new_playbooks.py`` and the VOL/ROSTER A/B.

Pre-registered adoption rule (written before the numbers were seen,
same as VOL/ROSTER): adopt the ladder iff OOS (H2) improves on BOTH
total R and PF, AND the full window does not regress on total R.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import extend_flat
from test_trend_momentum import (
    _accel_frames,
    _d1_frames,
    _happy_frames,
    _pullback_pb,
    _situation,
)

from goldenswing.charts.engine import build_entry_study
from goldenswing.charts.signal_model import STUDY_KINDS
from goldenswing.charts.studies import study_series
from goldenswing.execution.playbook_registry import TREND_SPECS
from goldenswing.live import trend_momentum as _tm
from goldenswing.live.reentry import anchor_intact
from goldenswing.live.shared_mechanisms import (
    R_FLOOR,
    hold_policy_decision,
    resolve_reentry_anchor,
)
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import summarize
from goldenswing.playbooks.trend_momentum import (
    TrendImpulsePullbackPlaybook,
    TrendMomentumAccelerationPlaybook,
)

DATA = Path(__file__).resolve().parents[1] / "data"


# ------------------------------------------------------------ fixtures

def _accel_pb(formation, tf="H4", situation=None):
    pb = TrendMomentumAccelerationPlaybook()
    pb.set_formation(formation, tf)
    pb.set_situation(situation if situation is not None
                     else _situation())
    return pb


def _ctx(df):
    return EngineContext(df=df, states=[], years=2.0,
                         instrument="XAUUSD")


def _load_oanda(name):
    df = pd.read_csv(DATA / name, parse_dates=["ts"])
    df = df.set_index("ts").sort_index()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df[["open", "high", "low", "close", "volume"]]


def _resample(df, rule):
    return df.resample(rule).agg(
        {"open": "first", "high": "max", "low": "min",
         "close": "last", "volume": "sum"}).dropna()


def _arm(cands, mid):
    rs = [c.outcome.r_net for c in cands]
    first = [c.outcome.r_net for c in cands if c.signal_index < mid]
    second = [c.outcome.r_net for c in cands if c.signal_index >= mid]
    return {"full": summarize(rs), "h1": summarize(first),
            "h2": summarize(second),
            "indices": [c.signal_index for c in cands]}


def _adopt(control: dict, treatment: dict) -> bool:
    """Pre-registered adoption rule: OOS (H2) improves on total R
    AND PF, and the full window does not regress on total R."""
    return (treatment["h2"]["total_r"] > control["h2"]["total_r"]
            and treatment["h2"]["pf"] > control["h2"]["pf"]
            and treatment["full"]["total_r"]
            >= control["full"]["total_r"])


def _print_ab(name, control, treatment, adopted):
    print(f"\nAB {name}:")
    for arm_name, arm in (("control", control),
                          ("ladder", treatment)):
        print(f"  {arm_name}: trades={arm['full']['trades']} "
              f"R={arm['full']['total_r']:.2f} "
              f"PF={arm['full']['pf']:.2f} "
              f"H1 R={arm['h1']['total_r']:.2f} "
              f"H2 R={arm['h2']['total_r']:.2f} "
              f"H2 PF={arm['h2']['pf']:.2f}")
    print(f"  adopted: {adopted}")


# ============================================ exit-mode wiring (failing-first)

def test_pullback_candidates_accept_exit_mode():
    h1, h4 = _happy_frames()
    h1 = extend_flat(h1)
    pb = _pullback_pb(h4)
    control = pb.candidates(_ctx(h1), exit_mode="control")
    ladder = pb.candidates(_ctx(h1), exit_mode="ladder")
    assert len(control) == 1
    assert control[0].outcome.ladder is False
    # The happy pullback's TP1 (impulse extreme) sits ~1.04R off
    # the fill — sub-floor — so the ladder plans to TP2 (the
    # extreme + leg projection) and keeps the trade.
    assert len(ladder) == 1
    assert ladder[0].outcome.ladder is True
    # The ladder's PLAN moves TP1 to the first clearing
    # target (the extreme + leg projection); whether the
    # price actually reaches it in the fixture's one
    # remaining bar is the outcome, not the plan — the
    # A/B measures the realized R on the real window.
    sig = ladder[0].outcome.signal
    leg = float(sig.live_context["impulse"]["leg"])
    expected_tp1 = (float(sig.live_context["impulse"]
                         ["extreme_price"]) + leg)
    assert ladder[0].outcome.tp1_price == pytest.approx(
        expected_tp1, abs=1e-9)


def test_acceleration_candidates_accept_exit_mode():
    h1, h4 = _accel_frames()
    h1 = extend_flat(h1)
    pb = _accel_pb(h4)
    control = pb.candidates(_ctx(h1), exit_mode="control")
    ladder = pb.candidates(_ctx(h1), exit_mode="ladder")
    assert len(control) == 2
    assert all(c.outcome.ladder is False for c in control)
    # The ladder may only refuse/drop trades the control
    # resolves — it never invents one.
    assert {c.signal_index for c in ladder} <= {
        c.signal_index for c in control}


def test_ladder_arm_entry_set_is_subset_of_control():
    """The ladder can only refuse/drop trades the control resolves
    — it never invents a trade. (Real H1 window, both playbooks.)"""
    h1 = _load_oanda("OANDA_XAU_USD_H1_20241001_20261012.csv")
    h4 = _resample(h1, "4h")
    for cls in (TrendImpulsePullbackPlaybook,
                TrendMomentumAccelerationPlaybook):
        pb = cls()
        pb.set_formation(h4, "H4")
        control = pb.candidates(_ctx(h1), exit_mode="control")
        ladder = pb.candidates(_ctx(h1), exit_mode="ladder")
        assert {c.signal_index for c in ladder} <= {
            c.signal_index for c in control}


# ============================================ ladder naming (failing-first)

def test_acceleration_targets_carry_tp2():
    """Audit §4(b): TP1 = the leg projection, TP2 = the projection
    extended by one more leg (entry + 2x leg)."""
    _h1, h4 = _accel_frames()
    prep = _tm.PreparedFrame(h4)
    acc = _tm.acceleration_at(prep, 120)
    assert acc is not None
    assert len(acc["targets"]) == 2
    assert acc["targets"][0] == pytest.approx(
        acc["entry"] + acc["leg"])
    assert acc["targets"][1] == pytest.approx(
        acc["entry"] + 2.0 * acc["leg"])


def test_pullback_signal_names_the_ladder():
    """Audit §3(b) levels, battery33 floor verdict: the impulse
    extreme pays only 1.04R, under the 1.50R floor; extreme +
    leg pays 4.90R, so TP1 plans further to it and TP2/runner
    are the +1.0R R rungs beyond (runner while the trend
    state holds)."""
    h1, h4 = _happy_frames()
    h1 = extend_flat(h1)
    pb = _pullback_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert "ladder" in ctx
    ladder = ctx["ladder"]
    imp = ctx["impulse"]
    assert ctx["r_floor"]["decision"] == "plan_further"
    assert ladder["tp1"] == pytest.approx(
        float(imp["extreme_price"]) + float(imp["leg"]), abs=1e-9)
    assert ladder["legs"][0]["source"] == "structural_target"
    assert ladder["legs"][0]["r_multiple"] >= 1.50
    risk = float(sigs[0].entry_ref) - float(sigs[0].invalidation)
    assert ladder["tp2"] == pytest.approx(
        ladder["tp1"] + risk, abs=1e-9)
    assert ladder["legs"][1]["source"] == "r_rung"
    assert ladder["runner"] == pytest.approx(
        ladder["tp2"] + risk, abs=1e-9)
    assert "runner_rule" in ctx
    assert "trend" in ctx["runner_rule"].lower()


def test_acceleration_signal_names_the_ladder():
    """Audit §4(b): TP1 = leg projection, TP2 = entry + 2x leg,
    TP3 = open runner while velocity stays >= 80th percentile
    and momentum stays sustained."""
    h1, h4 = _accel_frames()
    h1 = extend_flat(h1)
    pb = _accel_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 2
    sig = sigs[-1]
    ctx = sig.live_context
    assert "ladder" in ctx
    ladder = ctx["ladder"]
    acc = ctx["acceleration"]
    # The entry is the signal's entry_ref (the confirming
    # formation close); the acceleration read carries the
    # leg and the broken swing, not the entry.
    assert ladder["tp1"] == pytest.approx(
        float(sig.entry_ref) + float(acc["leg"]), abs=1e-9)
    assert ladder["tp2"] == pytest.approx(
        float(sig.entry_ref) + 2.0 * float(acc["leg"]), abs=1e-9)
    assert ladder["runner"] is not None
    assert "runner_rule" in ctx
    assert "80" in ctx["runner_rule"]


# ============================================ signal context (failing-first)

def test_pullback_signal_carries_r_floor_assessment():
    h1, h4 = _happy_frames()
    h1 = extend_flat(h1)
    pb = _pullback_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert "r_floor" in ctx
    rf = ctx["r_floor"]
    assert rf["decision"] in ("trade", "plan_further", "refuse",
                              "unassessed")
    assert "first_net_r" in rf
    # The happy pullback's first target (impulse extreme) is
    # sub-floor on its entry reference — the floor plans
    # further to the extreme + leg projection.
    assert rf["decision"] == "plan_further"
    assert rf["first_net_r"] < R_FLOOR
    assert rf["planned_net_r"] >= R_FLOOR


def test_acceleration_signal_carries_r_floor_assessment():
    h1, h4 = _accel_frames()
    h1 = extend_flat(h1)
    pb = _accel_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 2
    ctx = sigs[-1].live_context
    assert "r_floor" in ctx
    assert ctx["r_floor"]["decision"] in (
        "trade", "plan_further", "refuse", "unassessed")


def test_pullback_signal_carries_holding_horizon_and_expiry():
    h1, h4 = _happy_frames()
    h1 = extend_flat(h1)
    pb = _pullback_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert ctx["holding_horizon"] == "intraday"
    # Expected hold is one validity window (16 management bars).
    assert ctx["expected_hold_bars"] == 16
    # The setup expiry: the shared 6-bar validity window; a
    # formation close beyond the impulse origin voids it.
    assert "setup_expiry" in ctx
    assert ctx["setup_expiry"]["void_level"] == pytest.approx(
        float(ctx["impulse"]["origin_price"]), abs=1e-9)


def test_d1_pullback_signal_carries_swing_horizon():
    units, d1 = _d1_frames()
    pb = TrendImpulsePullbackPlaybook()
    pb.set_formation(d1, "D1")
    pb.set_situation(_situation())
    sigs = pb.live_signal([], len(units) - 1, units)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert ctx["holding_horizon"] == "swing"
    assert ctx["expected_hold_bars"] == 16
    assert "setup_expiry" in ctx


def test_acceleration_signal_carries_holding_horizon_and_expiry():
    h1, h4 = _accel_frames()
    h1 = extend_flat(h1)
    pb = _accel_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 2
    ctx = sigs[-1].live_context
    assert ctx["holding_horizon"] == "intraday"
    assert ctx["expected_hold_bars"] == 16
    # A formation close back beyond the broken swing voids it.
    assert "setup_expiry" in ctx
    assert ctx["setup_expiry"]["void_level"] == pytest.approx(
        float(ctx["acceleration"]["broken_swing"]), abs=1e-9)


# ============================================ hold + re-entry (failing-first)

def test_pullback_signal_stamps_reentry_anchor():
    """Audit §3(f): the re-entry zone is the defended-swing /
    impulse-origin band."""
    h1, h4 = _happy_frames()
    h1 = extend_flat(h1)
    pb = _pullback_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    assert "reentry_anchor" in ctx
    anchor = ctx["reentry_anchor"]
    assert anchor["kind"] == "trend_pullback_band"
    assert anchor["tf"] == "H4"
    assert anchor["top"] == pytest.approx(
        float(ctx["pullback"]["extreme_price"]), abs=1e-9)
    assert anchor["bottom"] == pytest.approx(
        float(ctx["impulse"]["origin_price"]), abs=1e-9)


def test_acceleration_signal_stamps_reentry_anchor():
    """Audit §4(f): the re-entry level is the broken swing — the
    anchor band is the leg (origin to broken swing)."""
    h1, h4 = _accel_frames()
    h1 = extend_flat(h1)
    pb = _accel_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 2
    ctx = sigs[-1].live_context
    assert "reentry_anchor" in ctx
    anchor = ctx["reentry_anchor"]
    assert anchor["kind"] == "trend_leg_band"
    assert anchor["tf"] == "H4"
    assert anchor["top"] == pytest.approx(
        float(ctx["acceleration"]["broken_swing"]), abs=1e-9)
    assert anchor["bottom"] == pytest.approx(
        float(ctx["acceleration"]["origin_price"]), abs=1e-9)


def test_trend_anchor_resolves_for_reentry():
    """The S1 shared anchor resolves the stamped anchor
    (precedence 1, explicit) — verification, not new code."""
    h1, h4 = _happy_frames()
    h1 = extend_flat(h1)
    pb = _pullback_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 1
    anchor = resolve_reentry_anchor(
        playbook="trend_impulse_pullback", signal=sigs[0], ctx={})
    assert anchor is not None
    assert anchor["kind"] == "trend_pullback_band"


def test_trend_anchor_is_judgeable_by_the_shared_hold():
    """Audit §3(e): the stamped anchor is judgeable by the S1
    hold — intact while the last close holds inside the band
    (+ 0.25 ATR), broken on a close through its far edge."""
    h1, h4 = _happy_frames()
    h1 = extend_flat(h1)
    pb = _pullback_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 1
    anchor = sigs[0].live_context["reentry_anchor"]
    atr = float(h4["close"].diff().abs().mean())
    # The happy H4 frame's last close sits inside the band.
    assert anchor_intact(h4, direction=1,
                         anchor_top=anchor["top"],
                         anchor_bottom=anchor["bottom"],
                         atr=atr) is True
    # A close through the far edge (below the origin) breaks it.
    broken = h4.copy()
    broken.iloc[-1, broken.columns.get_loc("close")] = \
        anchor["bottom"] - 2.0 * atr
    assert anchor_intact(broken, direction=1,
                         anchor_top=anchor["top"],
                         anchor_bottom=anchor["bottom"],
                         atr=atr) is False
    # And the shared hold policy holds on an intact thesis.
    assert hold_policy_decision(
        thesis_intact=True, structure_intact=True,
        closed_through_invalidation=False,
        within_validity=True)["hold"] is True


# ============================================ chart fix (failing-first)

def test_registry_trend_specs_declare_trend_geometry():
    """Audit §3/§4(j): the registry comment claimed
    chart_studies is empty while the specs declare
    ("atr_band",) — corrected, and the family's own
    geometry study is declared alongside it (the ATR band
    stays as a volatility-context overlay only)."""
    assert [s.name for s in TREND_SPECS] == [
        "trend_impulse_pullback", "trend_momentum_acceleration"]
    for spec in TREND_SPECS:
        assert "trend_geometry" in spec.chart_studies
        assert "atr_band" in spec.chart_studies
    import goldenswing.execution.playbook_registry as reg
    src = Path(reg.__file__).read_text()
    assert "chart_studies is empty by declaration" not in src


def test_trend_geometry_study_is_registered():
    assert "trend_geometry" in STUDY_KINDS
    row = STUDY_KINDS["trend_geometry"]
    assert row.pane == "price"
    assert row.clock_role == "formation"


def test_chart_trend_geometry_draws_signal_levels():
    """Audit (j): the study draws the family's own geometry
    from the signal's live_context — flat levels at the
    impulse origin/extreme, defended swing, turn swing."""
    h1, h4 = _happy_frames()
    h1 = extend_flat(h1)
    pb = _pullback_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 1
    ctx = sigs[0].live_context
    levels = {
        "Impulse origin": float(ctx["impulse"]["origin_price"]),
        "Impulse extreme": float(ctx["impulse"]["extreme_price"]),
        "Defended swing": float(ctx["pullback"]["extreme_price"]),
        "Turn swing": float(ctx["turn"]["swing_price"]),
    }
    comps = study_series(h4, "trend_geometry",
                         {"levels": levels})
    assert comps is not None
    assert set(comps) == set(levels)
    for name, price in levels.items():
        series = comps[name]
        assert len(series) == len(h4)
        assert np.allclose(series[np.isfinite(series)], price)


def test_chart_trend_geometry_without_levels_is_uncomputable():
    """A trend_geometry study with no geometry is not
    computable — named unavailable, never invented."""
    _h1, h4 = _happy_frames()
    assert study_series(h4, "trend_geometry", {}) is None
    assert study_series(h4, "trend_geometry", None) is None


def test_build_entry_study_attaches_trend_geometry():
    """The entry study carries the signal's geometry levels
    on the trend_geometry spec's params (formation clock)."""
    h1, h4 = _happy_frames()
    h1 = extend_flat(h1)
    pb = _pullback_pb(h4)
    sigs = pb.live_signal([], len(h1) - 1, h1)
    assert len(sigs) == 1
    sig = sigs[0]
    es = build_entry_study(
        sig=sig, verdict={}, qm_pattern=None,
        playbook="trend_impulse_pullback",
        declared_studies=("trend_geometry", "atr_band"),
        clocks=None)
    kinds = [s.kind for s in es.studies]
    assert "trend_geometry" in kinds
    geo = next(s for s in es.studies
               if s.kind == "trend_geometry")
    levels = (geo.params or {}).get("levels") or {}
    assert levels.get("Impulse origin") == pytest.approx(
        float(sig.live_context["impulse"]["origin_price"]),
        abs=1e-9)
    assert levels.get("Defended swing") == pytest.approx(
        float(sig.live_context["pullback"]["extreme_price"]),
        abs=1e-9)


# ============================================ verdicts (A/B + gate)

def test_pullback_stays_live_control_default():
    """The pullback clears PF 1.10 on both halves on both
    clocks, both arms (H4: H1 PF 1.42 / H2 PF 1.64 control;
    D1: H1 PF 1.60 / H2 PF 1.82 control) — it stays live.
    The ladder is NOT adopted (H4: H2 R improves by 0.03
    but H2 PF is equal and full R regresses 17.25 ->
    17.04; D1: H2 R and H2 PF are equal) — the default
    stays control."""
    assert TrendImpulsePullbackPlaybook.live is True
    assert TrendImpulsePullbackPlaybook.default_exit_mode \
        == "control"


def test_acceleration_live_ladder_default():
    """The acceleration is LIVE (no-shadow owner order 2026-12-10):
    its D1-formed (swing) instance cannot clear PF 1.10 on H2 on
    either arm (PF 0.24 control / 0.34 ladder, n=9, R -5.65 /
    -4.92) and the ladder does not restore it — the D1 swing
    re-scope is the open fix work (the velocity gate + a
    trend-phase/regime filter for the swing clock; the H2
    failure is the parabolic-top / sharp-reversal mode).  The
    H4-formed instance DOES clear (H1 PF 1.18 / H2 PF 1.85
    ladder) and adopts the ladder, which is the default."""
    assert TrendMomentumAccelerationPlaybook.live is True
    assert TrendMomentumAccelerationPlaybook.default_exit_mode \
        == "ladder"


# ============================================ A/B: real windows

def _ab(playbook_cls, name, formation, tf, trigger):
    mid = len(trigger) // 2
    ctx = _ctx(trigger)
    pb = playbook_cls()
    pb.set_formation(formation, tf)
    control_cands = pb.candidates(ctx, exit_mode="control")
    ladder_cands = pb.candidates(ctx, exit_mode="ladder")
    control = _arm(control_cands, mid)
    treatment = _arm(ladder_cands, mid)
    adopted = _adopt(control, treatment)
    _print_ab(f"{name} {tf}", control, treatment, adopted)
    # Same entry set in both arms, modulo the ladder's honest
    # asymmetry: it may refuse (floor) or drop trades the control
    # resolves — it never invents one.
    assert set(treatment["indices"]) <= set(control["indices"])
    # The production default is the arm the rule selects.
    default_cands = pb.candidates(ctx)
    default = _arm(default_cands, mid)
    expected = treatment if adopted else control
    assert default["full"]["total_r"] == pytest.approx(
        expected["full"]["total_r"], abs=1e-9)
    return adopted


def test_ab_pullback_h4():
    h1 = _load_oanda("OANDA_XAU_USD_H1_20241001_20261012.csv")
    h4 = _resample(h1, "4h")
    assert isinstance(
        _ab(TrendImpulsePullbackPlaybook,
            "trend_impulse_pullback", h4, "H4", h1), bool)


def test_ab_acceleration_h4():
    h1 = _load_oanda("OANDA_XAU_USD_H1_20241001_20261012.csv")
    h4 = _resample(h1, "4h")
    assert isinstance(
        _ab(TrendMomentumAccelerationPlaybook,
            "trend_momentum_acceleration", h4, "H4", h1), bool)


def test_ab_pullback_d1():
    h1 = _load_oanda("OANDA_XAU_USD_H1_20241001_20261012.csv")
    h4 = _resample(h1, "4h")
    d1 = _resample(h1, "24h")
    assert isinstance(
        _ab(TrendImpulsePullbackPlaybook,
            "trend_impulse_pullback", d1, "D1", h4), bool)


def test_ab_acceleration_d1():
    h1 = _load_oanda("OANDA_XAU_USD_H1_20241001_20261012.csv")
    h4 = _resample(h1, "4h")
    d1 = _resample(h1, "24h")
    assert isinstance(
        _ab(TrendMomentumAccelerationPlaybook,
            "trend_momentum_acceleration", d1, "D1", h4), bool)
