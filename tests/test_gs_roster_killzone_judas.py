"""Roster Wave-1 Group A: killzone_open + judas_swing (audit §6/§7).

Failing-first lane record for the Nina ladder A/B + the absorption
read (Paul §7).  The audit is the spec:

- killzone_open (§6, PF 2.23, both halves +): replace fixed 1.5R
  with the Nina ladder (TP1 first opposing pool/structure >= 1.50R
  floor, TP2 next session extreme / HTF level, TP3 open runner) in a
  NEW A/B against the fixed-1.5R control on the same window; adopt
  only on OOS improvement.  Do NOT touch the entry.  Measure the
  holding horizon (MFE/MAE by hold bar); keep the 48-bar max hold.
  Add the absorption read at the broken edge as scored evidence.
- judas_swing (§7, PF 1.93, both halves +): keep the sweep ->
  trigger -> displacement -> holding-retest chain byte-identical
  (the holding filter is load-bearing: PF 1.93 vs 0.99 without it).
  Add the absorption read at the swept Asia level as scored
  evidence.  Ladder by A/B vs fixed-1.5R (same Nina ladder shape).

The 1.50R floor is the conservative fallback from hot scalp, NOT a
Paul/Nina number — no record settles one (shared_mechanisms
R_FLOOR_NOTE).  The ladder reuses the S1 shared mechanism
(``live.shared_mechanisms.declare_ladder``); this lane builds no
second ladder system.

Adoption rule (pre-registered before the A/B numbers were seen):
adopt the ladder iff (a) the OOS half (second half) improves on
BOTH total R and PF vs the control, AND (b) the full window does
not regress on total R.  The production default must equal the
arm this rule selects; the A/B test below derives the expected
default from the rule at runtime and asserts it.

Window: the recorded validation window, OANDA XAUUSD H1
2024-10-01 -> 2026-10-11, 11987 bars (``data/`` in-tree).  Halves
split by signal bar at mid, exactly as
``scripts/validate_new_playbooks.py``.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from goldenswing.live.shared_mechanisms import R_FLOOR
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import TARGET_R, summarize
from goldenswing.playbooks.judas_swing import JudasSwingPlaybook
from goldenswing.playbooks.killzone_open import (
    KillzoneOpenPlaybook,
    absorption_read,
    declare_nina_ladder,
    simulate_ladder_exit,
)

DATA = Path(__file__).resolve().parents[1] / "data" \
    / "OANDA_XAU_USD_H1_20241001_20261012.csv"

# Recorded validation (audit §6/§7, reproduced by
# scripts/validate_new_playbooks.py at base 8a298b69), RE-MEASURED
# under the Wilder ATR unification (gs-atr-unify).  Old readings
# under the simple-mean ATR: killzone_open 191 trades, +108.2R,
# PF 2.23, halves +56.8/+51.4; judas_swing 98 trades, +46.2R,
# PF 1.93, halves +20.6/+25.6.  The Wilder ATR is smaller on this
# window, so the killzone retest tolerance (0.5x ATR) is tighter
# and 9 candidates no longer pass; the judas sweep gate drops 1.
#   killzone_open: 182 trades, +107.4R, PF 2.32, halves +52.2/+55.2
# Session extension 2026-12-12 (owner order; coverage-blind A/B on
# the MT5 export: asia +34.26R / newyork +22.24R extras, both halves
# positive; off gated): OPEN_SESSIONS asia/london/overlap/newyork.
# Re-measured on this OANDA window: 391 trades, +249.5R, PF 2.53,
# halves +133.2/+116.3 (asia 141, london 80, overlap 102, NY 68).
#   judas_swing:    97 trades,  +48.2R, PF 2.01, halves +21.5/+26.7
# Floor-aware selection 2026-12-12 (scripts/floor_repair_replay.py):
# killzone's pullback invalidation sat inside the geometry floor
# (18/198 passed on the MT5 export); the producer now selects the
# nearest structural level in [0.50, 1.50]x ATR or abstains.
# Re-measured on this OANDA window: 371 trades, +180.3R, PF 2.12,
# halves +87.3/+93.1.  Total R is lower than the unrepaired
# population because risk is wider — the unrepaired population
# mostly never traded live (floor-refused), so the live-relevant
# comparison is the MT5 floor-passing subset (+0.331R n=18) vs
# repaired (+0.395R n=189).
# Replay-parity re-measure 2026-12-12: intrabar stop/target in
# time order before the invalidation close, gap fills at open,
# spread/risk charged.  Invalidation-first was stealing
# intrabar targets: killzone 180.3 -> 200.2R, judas 48.2 ->
# 77.5R, both net of spread.
RECORDED = {
    # Re-measured 2026-12-16 (geo5c): a >26h bar gap (weekend/
    # holiday) now resets the session block / armed setup /
    # pending sweep instead of merging a stale pre-range across
    # the gap or retesting a days-old sweep.  Killzone 371 -> 374
    # (fresh post-gap blocks arm legitimately), judas 86 -> 82
    # (stale sweeps dropped); both halves stay positive.
    "killzone_open": {"trades": 374, "total_r": 211.8, "pf": 2.51,
                      "h1": 100.0, "h2": 111.8},
    # judas re-measured 2026-12-15 (play5c): 11 of the 97
    # recorded trades were same-bar/same-entry duplicates from
    # multiple sweeps of one Asia level retesting together.
    "judas_swing": {"trades": 82, "total_r": 73.6, "pf": 3.86,
                    "h1": 38.7, "h2": 34.8},
}


def _df(rows, start="2026-01-04 17:00", volumes=None):
    idx = pd.date_range(start, periods=len(rows), freq="h", tz="UTC")
    vols = volumes if volumes is not None \
        else [1000.0] * len(rows)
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
            "h2": summarize(second),
            "indices": [c.signal_index for c in cands]}


def _adopt(control: dict, treatment: dict) -> bool:
    """Pre-registered adoption rule: OOS (H2) improves on total R
    AND PF, and the full window does not regress on total R."""
    return (treatment["h2"]["total_r"] > control["h2"]["total_r"]
            and treatment["h2"]["pf"] > control["h2"]["pf"]
            and treatment["full"]["total_r"]
            >= control["full"]["total_r"])


def _print_ab(name: str, control: dict, treatment: dict, adopted: bool,
              control_cands, treatment_cands):
    def _row(tag, s):
        return (f"{tag:>9} trades={s['trades']:>4} "
                f"win={s['win_rate']:.0%} total_R={s['total_r']:+7.1f} "
                f"PF={s['pf']:5.2f} avg_R={s['avg_r']:+.2f} "
                f"maxDD={s['max_dd_r']:7.1f}R")
    print(f"\n== {name}: fixed-1.5R control vs Nina ladder ==")
    print("CONTROL   " + _row("full", control["full"]))
    print("          " + _row("H1", control["h1"]))
    print("          " + _row("H2", control["h2"]))
    print("LADDER    " + _row("full", treatment["full"]))
    print("          " + _row("H1", treatment["h1"]))
    print("          " + _row("H2", treatment["h2"]))
    print(f"delta H2 total_R: "
          f"{treatment['h2']['total_r'] - control['h2']['total_r']:+.1f}R, "
          f"delta H2 PF: "
          f"{treatment['h2']['pf'] - control['h2']['pf']:+.2f}, "
          f"delta full total_R: "
          f"{treatment['full']['total_r'] - control['full']['total_r']:+.1f}R")
    print(f"ADOPT LADDER: {'YES' if adopted else 'NO'} "
          f"(rule: H2 total_R and PF improve, full total_R not worse)")
    # Ladder diagnostics: how far is TP1, and where do ladder
    # trades actually exit?  (TP1_R from the declared ladder legs.)
    import numpy as np
    tp1_rs = []
    for cand in treatment_cands:
        legs = cand.context["ladder"]["legs"]
        tp1_rs.append(legs[0]["r_multiple"])
    tp1_rs = np.array(tp1_rs)
    from collections import Counter
    reasons = Counter(c.outcome.exit_reason
                      for c in treatment_cands)
    print(f"ladder diagnostics: TP1_R median={np.median(tp1_rs):.2f} "
          f"p25={np.percentile(tp1_rs, 25):.2f} "
          f"p75={np.percentile(tp1_rs, 75):.2f} "
          f"share TP1 at floor (1.50R)="
          f"{float(np.mean(tp1_rs <= 1.5001)):.0%} "
          f"share TP1 >= 3R={float(np.mean(tp1_rs >= 3.0)):.0%}")
    print(f"ladder exit reasons: {dict(reasons)}")
    ctrl_by_idx = {c.signal_index: c.outcome.r_net
                   for c in control_cands}
    shared = [i for i in treatment["indices"]
              if i in ctrl_by_idx]
    gap = [i for i in control["indices"]
           if i not in set(treatment["indices"])]
    print(f"shared trades: {len(shared)}; ladder drops "
          f"{len(gap)} control-resolved trades "
          f"(hit 1.5R, never reached TP1/invalidation/stop in 48 "
          f"bars): {sum(ctrl_by_idx[i] for i in gap):+.1f}R in the "
          f"control arm")
    print(f"shared-trade total_R: control "
          f"{sum(ctrl_by_idx[i] for i in shared):+.1f}R vs ladder "
          f"{sum(c.outcome.r_net for c in treatment_cands):+.1f}R")


# ------------------------------------------------------- killzone fixtures
# Winter Monday (2026-01-05): off 0-6, Asia 7-13, London open 14.
# Same shape as tests/test_new_playbooks.py KZ_LONDON, plus a
# confirmed swing high at bar 3 (off session, 105.5 — outside the
# Asia block, so the pre-range is untouched) for the ladder test.
KZ_BASE = ([(101.0, 102.0, 100.0, 101.0)] * 7 +   # 0-6: off session
           [(101.0, 102.0, 100.0, 101.0)] * 7 +   # 7-13: Asia range
           [
    (101.0, 103.5, 101.0, 103.0),   # 14: first London bar: BREAKOUT
    (103.0, 103.0, 101.8, 102.5),   # 15: RETEST (low touches 102, holds)
    (102.5, 104.0, 102.0, 103.5),   # 16: TARGET hit (~103.05)
    (103.5, 105.0, 103.0, 104.5),   # 17
])

KZ_LADDER = (
    [(101.0, 102.0, 100.0, 101.0)] * 3 +
    [(101.0, 105.5, 100.0, 101.0)] +   # 3: confirmed swing high 105.5
    [(101.0, 102.0, 100.0, 101.0)] * 3 +   # 4-6: off session
    [(101.0, 102.0, 100.0, 101.0)] * 7 +   # 7-13: Asia range 100-102
    [
        (101.0, 103.5, 101.0, 103.0),   # 14: BREAKOUT
        (103.0, 103.0, 101.8, 102.5),   # 15: RETEST -> signal
        (102.5, 104.0, 102.0, 103.5),   # 16: runs, no leg hit yet
        (103.5, 105.0, 103.0, 104.5),   # 17: runs, no leg hit yet
        (104.5, 106.5, 104.0, 105.0),   # 18: TP1 (105.5) + TP2 hit
        (105.0, 105.5, 99.0, 99.5),     # 19: close < invalidation
        # (repaired structural invalidation is the pre-range low
        # 100.0 — floor-aware selection 2026-12-12)
    ]
)

# --------------------------------------------------------- judas fixtures
# Winter Monday (2026-01-05): off 0-6, Asia 7-13 (range 100-102),
# London from 14.  Bearish Judas, same shape as
# tests/test_new_playbooks_soup_judas.py JUDAS_BEARISH, plus a
# confirmed swing low at bar 3 (off session, 96.5 — outside the
# Asia block, so the Asia range is untouched) for the ladder test.
JUDAS_BASE = (
    [(101.0, 102.0, 100.0, 101.0)] * 7 +   # 0-6: off session
    [(101.0, 102.0, 100.0, 101.0)] * 7 +   # 7-13: Asia range 100-102
    [
        (101.0, 103.5, 101.0, 101.5),   # 14: SWEEP (London, Asia high)
        (101.5, 101.5, 100.0, 100.5),   # 15: TRIGGER (close < sweep close)
        (100.5, 101.0, 99.0, 99.5),     # 16: CONFIRM (low < sweep-bar low)
        (99.5, 102.5, 99.0, 101.0),     # 17: RETEST (holding) -> signal
        (101.0, 101.5, 98.0, 99.0),     # 18: TARGET hit (99.0)
    ]
)

JUDAS_LADDER = (
    [(101.0, 102.0, 100.0, 101.0)] * 3 +
    [(101.0, 102.0, 96.5, 101.0)] +    # 3: confirmed swing low 96.5
    [(101.0, 102.0, 100.0, 101.0)] * 3 +   # 4-6: off session
    [(101.0, 102.0, 100.0, 101.0)] * 7 +   # 7-13: Asia range 100-102
    [
        (101.0, 103.5, 101.0, 101.5),   # 14: SWEEP
        (101.5, 101.5, 100.0, 100.5),   # 15: TRIGGER
        (100.5, 101.0, 99.0, 99.5),     # 16: CONFIRM
        (99.5, 102.5, 99.0, 101.0),     # 17: RETEST (holding) -> signal
        (101.0, 101.5, 98.0, 99.0),     # 18: runs, no leg hit yet
        (99.0, 99.5, 96.0, 97.0),       # 19: TP1 (96.5) hit
        (97.0, 104.5, 97.0, 104.0),     # 20: close > invalidation
    ]
)


# ======================================================= failing-first: ladder
def test_killzone_ladder_tp1_is_first_opposing_pool():
    """TP1 is declared from structure ahead.  Under floor-aware
    selection (2026-12-12) the repaired risk is wider, so the
    confirmed swing high 105.5 sits inside the 1.50R floor and
    TP1 is the floor rung itself (105.82); the ladder still
    banks TP1 and exits the runner on the invalidation close."""
    df = _df(KZ_LADDER)
    pb = KillzoneOpenPlaybook()
    cands = pb.candidates(_ctx(df), exit_mode="ladder")
    assert len(cands) == 1
    ctx = cands[0].context
    assert "ladder" in ctx, "ladder declaration missing from context"
    assert ctx["ladder"]["tp1"] == pytest.approx(105.82, abs=0.01)
    assert ctx["ladder"]["legs"][0]["r_multiple"] >= R_FLOOR
    # TP1 hit at bar 18; bar 19 trades through the stop intrabar
    # before its invalidation close — stop is the time-true exit.
    assert cands[0].outcome.exit_reason == "stop"
    assert cands[0].outcome.r_net == pytest.approx(0.17, abs=0.02)  # net of spread/risk (replay parity)


def test_killzone_control_still_fixed_1p5r():
    """The control arm is byte-identical to the recorded validation
    exit: fixed 1.5R, same entry/stop/invalidation."""
    df = _df(KZ_LADDER)
    pb = KillzoneOpenPlaybook()
    cands = pb.candidates(_ctx(df), exit_mode="control")
    assert len(cands) == 1
    assert 1.3 < cands[0].outcome.r_net < TARGET_R  # 1.5R net of spread
    assert cands[0].outcome.exit_reason == "target"
    assert cands[0].context["entry"] == pytest.approx(102.0)
    # Repaired structural invalidation (pre-range low);
    # the pullback extreme 101.8 rides floor_repair.
    assert cands[0].context["invalidation"] == pytest.approx(100.0)
    assert cands[0].context["floor_repair"][
        "invalidation_orig"] == pytest.approx(101.8)


def test_judas_ladder_tp1_is_first_opposing_pool():
    """TP1 is the first opposing pool (confirmed swing low 96.5),
    NOT the fixed 1.5R target."""
    df = _df(JUDAS_LADDER)
    pb = JudasSwingPlaybook()
    cands = pb.candidates(_ctx(df), exit_mode="ladder")
    assert len(cands) == 1
    ctx = cands[0].context
    assert "ladder" in ctx, "ladder declaration missing from context"
    assert ctx["ladder"]["tp1"] == pytest.approx(96.5)
    assert ctx["ladder"]["legs"][0]["r_multiple"] >= R_FLOOR
    assert cands[0].outcome.exit_reason == "stop"  # intrabar, pre-close


def test_judas_control_still_fixed_1p5r():
    df = _df(JUDAS_LADDER)
    pb = JudasSwingPlaybook()
    cands = pb.candidates(_ctx(df), exit_mode="control")
    assert len(cands) == 1
    assert 1.3 < cands[0].outcome.r_net < TARGET_R  # 1.5R net of spread
    assert cands[0].outcome.exit_reason == "target"


def test_declare_nina_ladder_floor_fallback():
    """No structural level ahead clears the 1.50R floor: TP1 is the
    floor rung itself (1.50R), never a sub-floor pool, never the
    1.0R R-rung fallback of the raw S1 declaration."""
    lad = declare_nina_ladder(entry=100.0, stop=99.0, direction=1,
                              levels_ahead=[100.5, 101.2])
    assert lad.tp1 == pytest.approx(101.5)  # entry + 1.50R
    assert lad.legs[0]["r_multiple"] == pytest.approx(1.5)
    lad2 = declare_nina_ladder(entry=100.0, stop=99.0, direction=1,
                               levels_ahead=[102.5, 104.0])
    assert lad2.tp1 == pytest.approx(102.5)  # first pool >= floor
    assert lad2.tp2 == pytest.approx(104.0)  # next structure


def test_simulate_ladder_exit_banks_legs_and_drops_unresolved():
    """Leg banking (50/25/25) + the drop rule: a runner still open
    at the 48-bar max hold with legs banked exits at that bar's
    close (banked R is real, never discarded); a trade with NOTHING
    banked and no invalidation/stop drops, exactly as simulate_exit
    drops an unresolved fixed-target trade."""
    import numpy as np
    o = np.full(60, 100.0)
    h = np.full(60, 100.0)
    l = np.full(60, 100.0)
    c = np.full(60, 100.0)
    # Long: entry 100, stop 99 (risk 1). TP1 101.5 hit bar 2,
    # TP2 102.5 hit bar 3, runner rides, then invalidation bar 4.
    h[2] = 102.0
    c[2] = 101.6
    h[3] = 103.0
    c[3] = 102.6
    c[4] = 97.5  # close through invalidation 98 -> runner exits here
    lad = declare_nina_ladder(entry=100.0, stop=99.0, direction=1,
                              levels_ahead=[101.5, 102.5])
    sim = simulate_ladder_exit(1, 100.0, 99.0, 98.0, lad,
                               o, h, l, c, 1)
    assert sim is not None
    r, exit_idx, reason = sim
    assert exit_idx == 4 and reason == "invalidation"
    # 0.5*1.5 + 0.25*2.5 + 0.25*(97.5-100) = 0.75+0.625-0.625
    assert r == pytest.approx(0.51)  # 0.75 gross - 0.24 spread/risk
    # Same frame, no invalidation: legs banked, runner open at the
    # max-hold bar (1+48=49) -> exits at that bar's close, booked.
    c2 = np.full(60, 102.6)
    h2 = np.full(60, 103.0)
    l2 = np.full(60, 102.0)
    o2 = np.full(60, 102.6)
    h2[2] = 102.0
    c2[2] = 101.6
    h2[3] = 103.0
    c2[3] = 102.6
    sim2 = simulate_ladder_exit(1, 100.0, 99.0, 98.0, lad,
                                o2, h2, l2, c2, 1)
    assert sim2 is not None
    r2, exit_idx2, reason2 = sim2
    assert exit_idx2 == 49 and reason2 == "max_hold"
    # gap opens at 102.6 beyond both legs: fill at open (geo4)
    # 0.75*2.6 + 0.25*2.6 = 2.6 gross
    assert r2 == pytest.approx(2.36)  # 2.6 gross - spread
    # Nothing banked, no invalidation/stop within the hold: dropped.
    c3 = np.full(60, 100.0)
    h3 = np.full(60, 100.0)
    l3 = np.full(60, 100.0)
    o3 = np.full(60, 100.0)
    sim3 = simulate_ladder_exit(1, 100.0, 99.0, 98.0, lad,
                                o3, h3, l3, c3, 1)
    assert sim3 is None


# =================================================== failing-first: absorption
def test_killzone_absorption_read_on_retest_bar():
    """Retest bar with above-median volume that closes off the
    touched edge: the absorption read is scored evidence on the
    setup (Paul §7).  The old code carries no such read."""
    vols = [1000.0] * len(KZ_BASE)
    vols[15] = 5000.0  # retest bar: 5x median volume at the edge
    df = _df(KZ_BASE, volumes=vols)
    cands = KillzoneOpenPlaybook().candidates(_ctx(df))
    assert len(cands) == 1
    ab = cands[0].context.get("absorption")
    assert ab is not None, "absorption read missing from setup"
    assert ab["volume_ratio"] == pytest.approx(5.0)
    assert ab["rejection_atr"] > 0.25
    assert ab["score"] == 2
    assert ab["read"] == "absorbed"


def test_killzone_absorption_unavailable_without_volume():
    df = _df(KZ_BASE).drop(columns=["volume"])
    cands = KillzoneOpenPlaybook().candidates(_ctx(df))
    assert len(cands) == 1
    ab = cands[0].context.get("absorption")
    assert ab is not None
    assert ab["read"] == "unavailable"
    assert ab["volume_ratio"] is None


def test_judas_absorption_read_on_retest_bar():
    """Swept Asia level, holding retest, above-median volume that
    closes off the level: absorption is scored evidence (Paul §7)."""
    vols = [1000.0] * len(JUDAS_BASE)
    vols[17] = 4000.0  # retest bar: 4x median volume at the level
    df = _df(JUDAS_BASE, volumes=vols)
    cands = JudasSwingPlaybook().candidates(_ctx(df))
    assert len(cands) == 1
    ab = cands[0].context.get("absorption")
    assert ab is not None, "absorption read missing from setup"
    assert ab["volume_ratio"] == pytest.approx(4.0)
    assert ab["rejection_atr"] > 0.25
    assert ab["score"] == 2
    assert ab["read"] == "absorbed"


def test_absorption_read_pure_function():
    import numpy as np
    n = 21
    o = np.full(n, 100.0)
    h = np.full(n, 101.0)
    l = np.full(n, 99.0)
    c = np.full(n, 100.0)
    v = np.full(n, 1000.0)
    h[n - 1] = 102.5
    c[n - 1] = 101.0
    v[n - 1] = 4000.0
    ab = absorption_read(o, h, l, c, v, t=n - 1, level=99.0,
                         direction=1, atr_value=1.0)
    assert ab["volume_ratio"] == pytest.approx(4.0)
    assert ab["rejection_atr"] == pytest.approx(2.0)
    assert ab["score"] == 2
    assert ab["read"] == "absorbed"


# ============================================ entry chains: byte-identical pins
def test_killzone_entry_untouched_in_both_arms():
    """Do NOT touch the entry (§6): entry/stop/invalidation and the
    signal bar are identical in both arms, and match the recorded
    fixture values.  (Uses the LADDER fixture: the short BASE frame
    leaves the ladder runner unresolved, and the ladder arm drops
    unresolved trades exactly like the control — so the pin needs
    a frame where the runner resolves.)"""
    df = _df(KZ_LADDER)
    pb = KillzoneOpenPlaybook()
    ctrl = pb.candidates(_ctx(df), exit_mode="control")[0]
    lad = pb.candidates(_ctx(df), exit_mode="ladder")[0]
    for cand in (ctrl, lad):
        assert cand.signal_index == 15
        assert cand.context["entry"] == pytest.approx(102.0)
        assert cand.context["invalidation"] == pytest.approx(100.0)
        assert cand.direction == 1
        assert cand.context["session"] == "london"
        assert cand.context["breakout_idx"] == 14
        assert cand.context["retest_idx"] == 15


def test_judas_entry_chain_byte_identical_in_both_arms():
    """The sweep -> trigger -> displacement -> holding-retest chain
    (§7): indices, entry, stop, invalidation identical in both arms
    and matching the recorded fixture values.  The holding filter is
    load-bearing and no gate moved.  (Uses the LADDER fixture —
    see the killzone pin above for why.)"""
    df = _df(JUDAS_LADDER)
    pb = JudasSwingPlaybook()
    ctrl = pb.candidates(_ctx(df), exit_mode="control")[0]
    lad = pb.candidates(_ctx(df), exit_mode="ladder")[0]
    for cand in (ctrl, lad):
        assert cand.signal_index == 17
        assert cand.context["entry"] == pytest.approx(102.0)
        assert cand.context["invalidation"] == pytest.approx(103.5)
        assert cand.context["sweep_idx"] == 14
        assert cand.context["trigger_idx"] == 15
        assert cand.context["confirm_idx"] == 16
        assert cand.context["retest_idx"] == 17
        assert cand.context["sweep_session"] == "london"
        assert cand.direction == -1


# ============================================================== A/B: real window
def _ab(playbook_cls, name):
    df = _load_oanda()
    mid = len(df) // 2
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400 / 365.25
    ctx = EngineContext(df=df, states=[], years=years,
                        instrument="XAUUSD")
    pb = playbook_cls()
    control_cands = pb.candidates(ctx, exit_mode="control")
    treatment_cands = pb.candidates(ctx, exit_mode="ladder")
    control = _arm(control_cands, mid)
    treatment = _arm(treatment_cands, mid)
    adopted = _adopt(control, treatment)
    _print_ab(name, control, treatment, adopted,
              control_cands, treatment_cands)
    rec = RECORDED[name]
    # The control arm reproduces the recorded validation exactly:
    # the A/B compares the new exit against the validated exit.
    assert control["full"]["trades"] == rec["trades"]
    assert control["full"]["total_r"] == pytest.approx(rec["total_r"],
                                                       abs=0.5)
    assert control["full"]["pf"] == pytest.approx(rec["pf"], abs=0.03)
    assert control["h1"]["total_r"] == pytest.approx(rec["h1"], abs=0.5)
    assert control["h2"]["total_r"] == pytest.approx(rec["h2"], abs=0.5)
    # Same entry set in both arms, modulo the honest asymmetry:
    # every ladder-resolved trade also resolved in the control
    # (TP1 >= 1.5R, so a ladder resolution implies a control
    # resolution); the ladder may DROP control-resolved trades
    # that hit 1.5R but never reached TP1/invalidation/stop —
    # that give-up is part of what the A/B measures.
    assert set(treatment["indices"]) <= set(control["indices"])
    # The production default is the arm the rule selects.
    default = _arm(pb.candidates(ctx), mid)
    expected = treatment if adopted else control
    assert [c.outcome.r_net for c in pb.candidates(ctx)] == \
        [c.outcome.r_net for c in
         pb.candidates(ctx, exit_mode="ladder" if adopted else "control")]
    assert default["full"]["total_r"] == pytest.approx(
        expected["full"]["total_r"], abs=1e-9)
    return adopted


def test_ab_killzone_ladder_vs_fixed_control():
    assert isinstance(_ab(KillzoneOpenPlaybook, "killzone_open"), bool)


def test_ab_judas_ladder_vs_fixed_control():
    assert isinstance(_ab(JudasSwingPlaybook, "judas_swing"), bool)


# ================================================ holding-horizon measurement
def _measure_horizon(playbook_cls, name):
    """MFE/MAE by hold bar on the CONTROL arm (the validated exit):
    how long the setup's moves actually take, and how much headroom
    past 1.5R the fixed target leaves on the table.  The 48-bar max
    hold stays until this measurement says otherwise."""
    import numpy as np
    df = _load_oanda()
    years = (df.index[-1] - df.index[0]).total_seconds() / 86400 / 365.25
    ctx = EngineContext(df=df, states=[], years=years,
                        instrument="XAUUSD")
    pb = playbook_cls()
    cands = pb.candidates(ctx, exit_mode="control")
    h = df["high"].to_numpy(dtype=float)
    l = df["low"].to_numpy(dtype=float)
    rows = []
    for cand in cands:
        s = cand.context
        d = s["direction"]
        entry, stop = s["entry"], s["stop"]
        risk = (entry - stop) * d
        t0, t1 = cand.entry_index, cand.exit_index
        mfe, mae_pos, mfe_bar = 0.0, 0.0, 0
        for k in range(t0 + 1, t1 + 1):
            if d == 1:
                fav = h[k] - entry
                adv = entry - l[k]
            else:
                fav = entry - l[k]
                adv = h[k] - entry
            fav_r, adv_r = fav / risk, adv / risk
            if fav_r > mfe:
                mfe, mfe_bar = fav_r, k - t0
            mae_pos = max(mae_pos, adv_r)
        rows.append({"hold": t1 - t0, "mfe": mfe, "mae": -mae_pos,
                     "mfe_bar": mfe_bar,
                     "reason": cand.outcome.exit_reason,
                     "r": cand.outcome.r_net})
    holds = np.array([r["hold"] for r in rows], dtype=float)
    mfes = np.array([r["mfe"] for r in rows])
    maes = np.array([r["mae"] for r in rows])
    winners = [r for r in rows if r["r"] > 0]
    print(f"\n== {name}: holding horizon (control arm, "
          f"n={len(rows)}) ==")
    print(f"hold bars: median={np.median(holds):.0f} "
          f"p90={np.percentile(holds, 90):.0f} max={holds.max():.0f}")
    for reason in ("target", "stop", "invalidation"):
        sub = [r for r in rows if r["reason"] == reason]
        if sub:
            print(f"  {reason:>12}: n={len(sub):>3} "
                  f"median hold={np.median([r['hold'] for r in sub]):.0f} "
                  f"median MFE={np.median([r['mfe'] for r in sub]):.2f}R "
                  f"median MAE={np.median([r['mae'] for r in sub]):.2f}R")
    for bar in (1, 2, 3, 6, 12, 24, 48):
        frac = float(np.mean([r["mfe_bar"] <= bar for r in rows]))
        print(f"  MFE reached by bar {bar:>2}: {frac:.0%} of trades")
    for cut in (2.0, 3.0):
        n = sum(1 for r in winners if r["mfe"] >= cut)
        print(f"  winners with MFE >= {cut:.0f}R: {n}/{len(winners)} "
              f"({n / max(len(winners), 1):.0%}) — headroom past 1.5R")
    print(f"  median MFE all={np.median(mfes):.2f}R "
          f"median MAE all={np.median(maes):.2f}R")
    assert len(rows) > 0
    assert all(r["mfe"] >= 0 for r in rows)
    assert all(r["mae"] <= 0 for r in rows)
    assert all(0 <= r["mfe_bar"] <= r["hold"] for r in rows)
    return rows


def test_measure_killzone_holding_horizon():
    _measure_horizon(KillzoneOpenPlaybook, "killzone_open")


def test_measure_judas_holding_horizon():
    _measure_horizon(JudasSwingPlaybook, "judas_swing")
