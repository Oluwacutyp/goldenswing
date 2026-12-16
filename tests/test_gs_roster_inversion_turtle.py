"""Roster Wave-2 Group D: inversion (audit §5) + turtle_soup (audit §8).

Failing-first lane record.  The audit is the spec:

- inversion (§5, PF 1.14, H2 +12.4R, 1282 trades, decaying — re-measured
  under the Wilder ATR unification, gs-atr-unify; was PF 1.11, H2 +1.6R
  under the old simple-mean ATR): thin FIRST
  — gate on HTF context (D1/H4 bias agreement + fresh-zone confluence,
  Paul §7) in a new experiment on the same window and require the H2
  half to clear PF 1.10 on its own before any exit change.  If no gate
  restores H2, the HTF-gate fix stays open work — no demotion (owner
  order 2026-12-10: no shadow).  Ladder only after the edge is
  restored.  Add per-family measurement (MFE/MAE, target reach rates).
- turtle_soup (§8, PF 1.07, 78 trades, marginal): do NOT ladder a
  PF-1.07 edge.  First re-scope the entry level in a new experiment:
  require the rejection-leg FVG to sit at a session pool (Asia edge)
  or a fresh HTF zone (Paul confluence); if no level restores
  PF >= 1.10 with >= 30 trades on both halves, the level fix stays
  open work — no demotion (owner order 2026-12-10: no shadow).
  Only on a restored edge, test the Nina ladder against fixed 1.5R.
  Calibrate the score OOS or keep it out of live ranking.

Pre-registered rules (written before the experiment numbers were seen):

- INVERSION restoration: the primary gated arm (HTF agreement +
  fresh zone, ``htf_fresh``) clears PF >= 1.10 on BOTH halves with
  >= 30 trades on each half.  The ``htf``-only, ``fresh``-only and
  ``d1``-only arms are diagnostic only — they cannot restore the
  playbook on their own (no cherry-picking across arms).
- TURTLE restoration: the primary re-scoped arm (``either``: session
  pool OR fresh HTF zone, exactly the audit's wording) clears
  PF >= 1.10 on BOTH halves with >= 30 trades on each half.  The
  ``session``-only and ``htf``-only arms are diagnostic only.
- NO DEMOTION (owner order 2026-12-10: no shadow means no shadow):
  a playbook whose edge is not restored stays LIVE while its fix
  work runs — it is not turned off for failing a bar.  The
  restoration verdicts above still describe the EDGE (whether
  the re-scope restored it), not the posture.
- LADDER: no ladder is tested or adopted unless the edge is restored
  first (``LADDER_ADOPTED`` stays False otherwise).
- SCORE: the placeholder 60.0 is NOT calibrated OOS in this lane, so
  the scores stay uncalibrated (``SCORE_CALIBRATED = False``).

Window: the recorded validation window, OANDA XAUUSD H1
2024-10-01 -> 2026-10-11, 11987 bars (``data/`` in-tree).  Halves
split by signal bar at mid, exactly as
``scripts/validate_new_playbooks.py``.  Recorded controls
(reproduced by the probe in prove/inversion-turtle/):

  inversion:   1282 trades, +118.3R, PF 1.14, halves +105.9/+12.4
  turtle_soup:   78 trades,  +2.1R, PF 1.07, halves -0.0/+2.1

The inversion control was re-measured under the Wilder ATR
unification (gs-atr-unify): it read 1282 trades, +97.1R, PF 1.11,
halves +95.5/+1.6 under the old simple-mean ATR.  Same 1282
candidates — the stop buffer (0.25x ATR) is now Wilder, so the
exits move.  The turtle_soup control is unchanged (it does not
size in ATR the same way — its recorded numbers still hold).
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import MIN_PF, MIN_TRADES, summarize
from goldenswing.playbooks.inversion import (
    HTF_FRESH_BARS,
    InversionPlaybook,
    family_measurement,
    htf_bias_context,
    htf_gate,
)
from goldenswing.playbooks.inversion import (
    LADDER_ADOPTED as INV_LADDER_ADOPTED,
)
from goldenswing.playbooks.turtle_soup import (
    LADDER_ADOPTED as TS_LADDER_ADOPTED,
)
from goldenswing.playbooks.turtle_soup import (
    TurtleSoupPlaybook,
    asia_pool_context,
    h4_swing_levels,
    level_gate,
)

DATA = Path(__file__).resolve().parents[1] / "data" \
    / "OANDA_XAU_USD_H1_20241001_20261012.csv"

# Floor-aware selection 2026-12-12 (scripts/floor_repair_replay.py):
# inversion's invalidation is the gap width (median 0.33x ATR;
# 199/624 passed the geometry floor on the MT5 export); the
# producer now selects the nearest confirmed swing in
# [0.50, 1.50]x ATR or abstains.  Re-measured on this OANDA
# window: 1070 trades, +138.3R, PF 1.22, halves +36.4/+101.9.
# Re-measured 2026-12-12 battery under replay parity.
RECORDED = {
    "inversion": {"trades": 1070, "total_r": 224.3, "pf": 1.40,
                  "h1": 72.6, "h2": 151.8},
    # turtle re-measured 2026-12-15 (play5c): 8 of the 78
    # recorded trades were same-bar/same-entry duplicates.
    "turtle_soup": {"trades": 70, "total_r": 7.3, "pf": 1.33,
                    "h1": 2.1, "h2": 5.2},
}


def _df(rows, start="2026-01-04 17:00", volumes=None):
    idx = pd.date_range(start, periods=len(rows), freq="h", tz="UTC")
    vols = volumes if volumes is not None else [1000.0] * len(rows)
    return pd.DataFrame(
        {"open": [r[0] for r in rows], "high": [r[1] for r in rows],
         "low": [r[2] for r in rows], "close": [r[3] for r in rows],
         "volume": vols},
        index=idx,
    )


def _ctx(df):
    return EngineContext(df=df, states=[], years=2.0, instrument="XAUUSD")


def _load_oanda() -> pd.DataFrame:
    df = pd.read_csv(DATA, parse_dates=["ts"])
    df = df.set_index("ts").sort_index()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df[["open", "high", "low", "close", "volume"]]


def _arm(cands, mid):
    rs = [c.outcome.r_net for c in cands]
    first = [c.outcome.r_net for c in cands if c.signal_index < mid]
    second = [c.outcome.r_net for c in cands if c.signal_index >= mid]
    return {"full": summarize(rs), "h1": summarize(first),
            "h2": summarize(second)}


def _print_arm(name: str, arm: dict):
    def _row(tag, s):
        return (f"{tag:>4} trades={s['trades']:>4} "
                f"win={s['win_rate']:.0%} total_R={s['total_r']:+7.1f} "
                f"PF={s['pf']:5.2f} avg_R={s['avg_r']:+.2f} "
                f"maxDD={s['max_dd_r']:7.1f}R")
    print(f"\n== {name} ==")
    print("  " + _row("full", arm["full"]))
    print("  " + _row("H1", arm["h1"]))
    print("  " + _row("H2", arm["h2"]))


def _restored(arm: dict) -> bool:
    """Pre-registered restoration bar: PF >= 1.10 on BOTH halves
    with >= 30 trades on each half."""
    return (arm["h1"]["pf"] >= MIN_PF and arm["h2"]["pf"] >= MIN_PF
            and arm["h1"]["trades"] >= MIN_TRADES
            and arm["h2"]["trades"] >= MIN_TRADES)


# ----------------------------------------------------------------------
# Controls: reproduce the recorded validation numbers on the same window
# ----------------------------------------------------------------------
def test_inversion_control_reproduces_recorded():
    df = _load_oanda()
    cands = InversionPlaybook().candidates(_ctx(df))
    arm = _arm(cands, len(df) // 2)
    _print_arm("inversion control (fixed 1.5R, ungated)", arm)
    rec = RECORDED["inversion"]
    assert arm["full"]["trades"] == rec["trades"]
    assert abs(arm["full"]["total_r"] - rec["total_r"]) < 0.5
    assert abs(arm["full"]["pf"] - rec["pf"]) < 0.02
    assert abs(arm["h1"]["total_r"] - rec["h1"]) < 0.5
    assert abs(arm["h2"]["total_r"] - rec["h2"]) < 0.5


def test_turtle_control_reproduces_recorded():
    df = _load_oanda()
    cands = TurtleSoupPlaybook().candidates(_ctx(df))
    arm = _arm(cands, len(df) // 2)
    _print_arm("turtle_soup control (fixed 1.5R, any FVG)", arm)
    rec = RECORDED["turtle_soup"]
    assert arm["full"]["trades"] == rec["trades"]
    assert abs(arm["full"]["total_r"] - rec["total_r"]) < 0.5
    assert abs(arm["full"]["pf"] - rec["pf"]) < 0.02
    assert abs(arm["h1"]["total_r"] - rec["h1"]) < 0.5
    assert abs(arm["h2"]["total_r"] - rec["h2"]) < 0.5


# ----------------------------------------------------------------------
# Inversion: HTF gate experiment (failing-first: the old behaviour is
# live=True on a decaying edge whose H2 half is flat, PF 1.00)
# ----------------------------------------------------------------------
def test_inversion_htf_gate_experiment():
    df = _load_oanda()
    mid = len(df) // 2
    cands = InversionPlaybook().candidates(_ctx(df))
    d1, h4 = htf_bias_context(df)
    arms = {}
    for mode in ("htf", "htf_fresh", "fresh", "d1"):
        kept = [c for c in cands
                if htf_gate(c.context, d1[c.signal_index],
                            h4[c.signal_index], mode=mode)]
        arms[mode] = _arm(kept, mid)
        _print_arm(f"inversion gate {mode}", arms[mode])
    # The gate must THIN the book: every gated arm fires strictly
    # fewer trades than the 1070-trade control (thinning is the fix).
    for mode, arm in arms.items():
        assert arm["full"]["trades"] < 1070, mode
        assert arm["full"]["trades"] >= 0
    # Pre-registered decision: only the primary arm (htf_fresh) can
    # restore the edge, and only if it clears the bar on both
    # halves.  On the unrepaired population it did NOT restore.
    # Floor-aware selection (2026-12-12) changed the population:
    # htf_fresh now reads 267 trades, +28.7R, PF 1.17, halves
    # PF 1.23/1.12 — restored is True.  The gate itself is NOT
    # wired here (its expectancy +0.11R does not beat the ungated
    # repaired +0.13R on this window; wiring it is its own
    # measured decision) — the live flag never followed the
    # experiment either way (no-shadow owner order 2026-12-10).
    restored = _restored(arms["htf_fresh"])
    print(f"\ninversion primary arm htf_fresh restored={restored}")
    assert restored is True
    assert InversionPlaybook.live is True


def test_inversion_htf_bias_is_causal_and_directional():
    # Rising closes: both HTF biases read long; falling: short.
    up = [(100 + i * 0.5, 101 + i * 0.5, 99 + i * 0.5, 100.5 + i * 0.5)
          for i in range(600)]
    d1, h4 = htf_bias_context(_df(up, start="2025-01-01 00:00"))
    assert d1[-1] == 1 and h4[-1] == 1
    down = [(200 - i * 0.5, 201 - i * 0.5, 199 - i * 0.5, 200.5 - i * 0.5)
            for i in range(600)]
    d1, h4 = htf_bias_context(_df(down, start="2025-01-01 00:00"))
    assert d1[-1] == -1 and h4[-1] == -1
    # Flat closes: no bias (0), never a forced direction.
    flat = [(100.0, 101.0, 99.0, 100.0)] * 600
    d1, h4 = htf_bias_context(_df(flat, start="2025-01-01 00:00"))
    assert d1[-1] == 0 and h4[-1] == 0
    # Real window: weekend calendar gaps must not poison the SMA —
    # both biases are defined (non-zero) for most bars after warm-up.
    df = _load_oanda()
    d1, h4 = htf_bias_context(df)
    assert (d1 != 0).mean() > 0.5
    assert (h4 != 0).mean() > 0.3


def test_inversion_htf_gate_modes():
    setup = {"direction": -1, "zone_formed_idx": 100,
             "inversion_idx": 110, "retest_idx": 115}
    # Short needs both HTF biases short.
    assert htf_gate(setup, -1, -1, mode="htf") is True
    assert htf_gate(setup, -1, 1, mode="htf") is False
    assert htf_gate(setup, 1, -1, mode="htf") is False
    assert htf_gate(setup, 0, -1, mode="htf") is False
    # D1-only ignores H4.
    assert htf_gate(setup, -1, 1, mode="d1") is True
    assert htf_gate(setup, 1, -1, mode="d1") is False
    # Fresh: inversion within HTF_FRESH_BARS of formation passes;
    # a stale inversion (30 bars after formation) fails fresh modes
    # but still passes the bias-only mode.
    stale = dict(setup, inversion_idx=130)
    assert htf_gate(stale, -1, -1, mode="htf_fresh") is False
    assert htf_gate(stale, -1, -1, mode="fresh") is False
    assert htf_gate(stale, -1, -1, mode="htf") is True
    assert htf_gate(setup, -1, -1, mode="htf_fresh") is True
    assert HTF_FRESH_BARS == 24  # repo number: fvg_midline CHOCH freshness


def test_inversion_family_measurement():
    df = _load_oanda()
    cands = InversionPlaybook().candidates(_ctx(df))
    m = family_measurement(df, cands)
    print(f"\ninversion family measurement: {m}")
    assert m["trades"] == len(cands) == 1070
    assert 0.0 <= m["target_reach_1r"] <= 1.0
    assert 0.0 <= m["target_reach_1_5r"] <= 1.0
    assert m["target_reach_1r"] >= m["target_reach_1_5r"]
    assert m["mean_mfe_r"] >= 0.0
    assert m["mean_mae_r"] >= 0.0
    assert m["median_hold_bars"] > 0


def test_inversion_no_ladder_without_restored_edge():
    # The ladder is tested ONLY on a restored edge.  With the edge
    # unrestored (the experiment above), no ladder may be adopted.
    df = _load_oanda()
    mid = len(df) // 2
    cands = InversionPlaybook().candidates(_ctx(df))
    d1, h4 = htf_bias_context(df)
    kept = [c for c in cands
            if htf_gate(c.context, d1[c.signal_index],
                        h4[c.signal_index], mode="htf_fresh")]
    restored = _restored(_arm(kept, mid))
    if not restored:
        assert INV_LADDER_ADOPTED is False


def test_inversion_live_playbook_still_grades():
    # Live, never deleted: candidates() still runs and the
    # playbook is live while the HTF-gate fix work runs
    # (no-shadow owner order 2026-12-10).
    df = _load_oanda()
    cands = InversionPlaybook().candidates(_ctx(df))
    assert len(cands) == 1070
    assert InversionPlaybook.live is True


# ----------------------------------------------------------------------
# Turtle soup: entry-level re-scope experiment (failing-first: the old
# behaviour is live=True on a PF-1.07 edge whose level is a 3-bar FVG)
# ----------------------------------------------------------------------
def test_turtle_level_rescope_experiment():
    df = _load_oanda()
    mid = len(df) // 2
    cands = TurtleSoupPlaybook().candidates(_ctx(df))
    asia_hi, asia_lo = asia_pool_context(df)
    swings = h4_swing_levels(df)
    arms = {}
    for mode in ("session", "htf", "either"):
        kept = []
        for c in cands:
            s = c.context
            atr = s["atr"]
            ok = level_gate(
                s, asia_hi[c.signal_index], asia_lo[c.signal_index],
                swings, mode=mode, atr=atr)
            if ok:
                kept.append(c)
        arms[mode] = _arm(kept, mid)
        _print_arm(f"turtle_soup level {mode}", arms[mode])
    # Every re-scoped arm must fire strictly fewer trades than the
    # 70-trade deduped control (the level, not the chain, is
    # being tested).
    for mode, arm in arms.items():
        assert arm["full"]["trades"] < 70, mode
    # Pre-registered decision: only the primary arm (either) can
    # restore the edge, and only if it clears the bar on both
    # halves with >= 30 trades each.  The experiment did NOT
    # restore it (restored is False) — but the live flag no
    # longer follows the experiment: no-shadow owner order
    # 2026-12-10, the playbook is live while the level fix
    # work runs.
    restored = _restored(arms["either"])
    print(f"\nturtle_soup primary arm either restored={restored}")
    assert restored is False
    assert TurtleSoupPlaybook.live is True


def test_turtle_asia_pool_context_is_real():
    df = _load_oanda()
    asia_hi, asia_lo = asia_pool_context(df)
    assert len(asia_hi) == len(df) == len(asia_lo)
    covered = sum(1 for hi, lo in zip(asia_hi, asia_lo)
                  if hi is not None and lo is not None and hi > lo)
    # Asia ranges freeze at the first London bar most days, so the
    # frozen pool must be present for the large majority of bars.
    assert covered / len(df) > 0.8
    # Frozen pool is flat within a day: consecutive bars usually
    # share the same frozen high.
    same = sum(1 for i in range(len(df) - 1)
               if asia_hi[i] is not None and asia_hi[i] == asia_hi[i + 1])
    assert same / (len(df) - 1) > 0.8


def test_turtle_level_gate_modes():
    # FVG band [100, 102], ATR 1.0, tolerance 0.5 ATR.
    setup = {"fvg_top": 102.0, "fvg_bottom": 100.0,
             "confirm_idx": 50, "retest_idx": 55}
    # At the Asia high (102.5, within 0.5 of the FVG top): session.
    assert level_gate(setup, 102.5, 90.0, {}, mode="session",
                      atr=1.0) is True
    assert level_gate(setup, 102.5, 90.0, {}, mode="either",
                      atr=1.0) is True
    assert level_gate(setup, 102.5, 90.0, {}, mode="htf",
                      atr=1.0) is False
    # Far from any pool and no HTF swing: nothing passes.
    assert level_gate(setup, 110.0, 90.0, {}, mode="session",
                      atr=1.0) is False
    assert level_gate(setup, 110.0, 90.0, {}, mode="either",
                      atr=1.0) is False
    # A fresh H4 swing level at 101.5 (inside the FVG band) passes
    # the htf and either modes, not the session mode.
    swings = [(40, 101.5)]
    assert level_gate(setup, 110.0, 90.0, swings, mode="htf",
                      atr=1.0) is True
    assert level_gate(setup, 110.0, 90.0, swings, mode="either",
                      atr=1.0) is True
    assert level_gate(setup, 110.0, 90.0, swings, mode="session",
                      atr=1.0) is False
    # A STALE swing (formed 200 bars before confirmation) does not
    # count as a fresh HTF zone.
    stale = [(50 - 200, 101.5)]
    assert level_gate(setup, 110.0, 90.0, stale, mode="htf",
                      atr=1.0) is False
    # Missing FVG facts fail closed: no level, no trade.
    assert level_gate({}, 102.5, 90.0, swings, mode="either",
                      atr=1.0) is False


def test_turtle_no_ladder_without_restored_edge():
    df = _load_oanda()
    mid = len(df) // 2
    cands = TurtleSoupPlaybook().candidates(_ctx(df))
    asia_hi, asia_lo = asia_pool_context(df)
    swings = h4_swing_levels(df)
    kept = [c for c in cands
            if level_gate(c.context, asia_hi[c.signal_index],
                          asia_lo[c.signal_index], swings,
                          mode="either", atr=c.context["atr"])]
    restored = _restored(_arm(kept, mid))
    if not restored:
        assert TS_LADDER_ADOPTED is False


def test_turtle_live_playbook_still_grades():
    df = _load_oanda()
    cands = TurtleSoupPlaybook().candidates(_ctx(df))
    # 70, not the recorded 78: play5c dedup removed 8 same-bar/
    # same-entry duplicates (see RECORDED above, already trued).
    assert len(cands) == RECORDED["turtle_soup"]["trades"] == 70
    assert TurtleSoupPlaybook.live is True


# ----------------------------------------------------------------------
# Shared: score stays uncalibrated
# ----------------------------------------------------------------------
def test_scores_not_calibrated_oos():
    # Neither placeholder 60.0 was calibrated OOS in this lane; the
    # audit (§5/§8) requires calibration or exclusion from live
    # ranking.  The scores stay uncalibrated; if a playbook's edge
    # were restored its score would still need a calibration record
    # before ranking.
    from goldenswing.playbooks.inversion import SCORE_CALIBRATED as inv_cal
    from goldenswing.playbooks.turtle_soup import (
        SCORE_CALIBRATED as ts_cal,
    )
    assert inv_cal is False
    assert ts_cal is False
