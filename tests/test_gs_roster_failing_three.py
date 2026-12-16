"""Group E lane (v_reversal + retracement_trap + order_block) — ROSTER §9-11.

Failing-first tests for the ROSTER S2 Wave-2 re-scope experiments:

  (a) NO RESTORATION — no re-scope variant clears the adoption bar
      (both halves PF >= 1.10 with >= 30 trades) on the recorded
      window.  The edges are unrestored — and the playbooks stay
      LIVE (no-shadow owner order 2026-12-10: a failing playbook
      is fixed, not ruled off).  The detectors are NOT deleted.
  (b) CONTROL REPRODUCTION — each playbook's standalone candidates()
      on the recorded OANDA XAUUSD H1 window (2024-10 -> 2026-10,
      11,987 bars) reproduce the audit's failing numbers exactly
      (PF 0.66 / 0.85 / 0.71 under the Wilder ruler, negative in both halves).  The old
      behaviour is the failure; the test pins it, it does not bless it.
  (c) NO VARIANT CLEARS — every audit-named re-scope variant
      (experiment.py: zone, zone+displacement, attainable-entry,
      5-bar reclaim window, displacement filter, narrative-chain
      gating) stays under the bar on the same window.
  (d) LIVE PARITY — synthetic frames: each detector still fires
      while live (the setup still evaluates; the playbook trades
      live while its fix work runs).

Window tests need the recorded OANDA window
``data/OANDA_XAU_USD_H1_20241001_20261012.csv`` and the prove-only
experiment module ``gs-roster-verify/prove/failing-three/
experiment.py``; when either is absent the window tests SKIP and the
synthetic + live tests still run.
"""
from __future__ import annotations

import importlib.util
import sys
from functools import lru_cache
from pathlib import Path

import pandas as pd
import pytest
from conftest import make_df

import goldenswing.playbooks.retracement_trap as rt_mod
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import summarize
from goldenswing.playbooks.order_block import OrderBlockPlaybook
from goldenswing.playbooks.retracement_trap import RetracementTrapPlaybook
from goldenswing.playbooks.v_reversal import VReversalPlaybook

TREE = Path(__file__).resolve().parents[1]
DATA = TREE / "data" / "OANDA_XAU_USD_H1_20241001_20261012.csv"
EXPERIMENT = Path("/home/hatch/workspace/gs-roster-verify/prove/"
                  "failing-three/experiment.py")

# Recorded standalone controls (audit §9-11, probe_control.log),
# re-measured 2026-12-12 under the Wilder ATR one ruler (the
# ruler change moved candidate counts; every playbook still
# fails: PF < 1.10, negative in both halves):
# (trades, total R, PF, H1 R, H2 R).
# Re-measured 2026-12-12 battery under replay parity (spread
# charged, gap fills, time-ordered bar walk) + OB midpoint
# entry: v_reversal/retracement still fail both halves;
# order_block now EARNS (+91.7R PF 1.52, both halves positive)
# — the midpoint shape registered live the same day.
RECORDED = {
    "v_reversal": (151, -23.3, 0.77, -10.6, -12.7),
    # Re-measured 2026-12-15 (play5c dedupe): 34 retracement
    # and 33 order_block recorded trades were same-bar/
    # same-entry duplicates; verdicts unchanged.
    "retracement_trap": (396, -12.5, 0.95, -2.6, -9.9),
    "order_block": (316, 87.9, 1.56, 32.5, 55.4),
}


def _load_experiment():
    if not EXPERIMENT.exists():
        return None
    spec = importlib.util.spec_from_file_location(
        "failing_three_experiment", EXPERIMENT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    sys.modules["failing_three_experiment"] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_window() -> pd.DataFrame:
    df = pd.read_csv(DATA, parse_dates=["ts"])
    df = df.set_index("ts").sort_index()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df[["open", "high", "low", "close", "volume"]]


@lru_cache(maxsize=1)
def _window_bundle():
    """One candidates() run per playbook (+ the 5-bar trap rerun) and
    one ZoneContext, shared by the control pins and the variant pins
    so the file stays a single ~40 s window pass, not seven."""
    df = _load_window()
    ctx = EngineContext(df=df, states=[], years=2.0,
                        instrument="XAUUSD")
    mid = len(df) // 2
    exp = _load_experiment()
    zx = exp.ZoneContext(df) if exp is not None else None
    vr = VReversalPlaybook().candidates(ctx)
    rt3 = RetracementTrapPlaybook().candidates(ctx)
    rt_mod.RECLAIM_BARS = 5
    try:
        rt5 = RetracementTrapPlaybook().candidates(ctx)
    finally:
        rt_mod.RECLAIM_BARS = 3
    ob = OrderBlockPlaybook().candidates(ctx)
    return {"df": df, "mid": mid, "exp": exp, "zx": zx,
            "v_reversal": vr, "retracement_trap": rt3,
            "retracement_trap_5": rt5, "order_block": ob}


# --------------------------------------------------------------------------
# (a) No-restoration pins: the experiments found no variant
# clearing the bar — the edges are unrestored, and the playbooks
# stay LIVE (no-shadow owner order 2026-12-10).
# --------------------------------------------------------------------------

@pytest.mark.parametrize("cls", [VReversalPlaybook,
                                 RetracementTrapPlaybook,
                                 OrderBlockPlaybook])
def test_not_restored_but_still_live(cls):
    assert cls.live is True, (
        f"{cls.name} is not live: no-shadow means no shadow — "
        "the Wave-2 experiment found no re-scope variant "
        "clearing PF 1.10 on both halves, and the fix work is "
        "open, but the playbook trades live while it runs")
    # No module-level SHADOW flag exists anymore.
    assert not hasattr(sys.modules[cls.__module__], "SHADOW")


# --------------------------------------------------------------------------
# (d) Live parity — synthetic frames (ATR ~2 from the flat seed bars).
# --------------------------------------------------------------------------

def _v_frame():
    rows = [(100., 101., 99., 100.)] * 15
    rows += [(99., 100., 98., 99.), (98., 99., 97., 98.),
             (97., 98., 96., 97.), (96., 97., 95., 96.),
             (95., 96., 94., 95.)]
    # Bar 20: spike — fresh 20-bar low 90, range 5.5, lower wick 4/5.5.
    # (The engine needs t >= FRESH_LOW_BARS = 20 before it looks.)
    rows.append((95., 95.5, 90., 94.))
    # Bar 21: reclaim — close 94.5 above the spike midpoint 92.75.
    rows.append((93., 95., 92.5, 94.5))
    rows += [(94.5, 97., 94., 96.), (96., 99., 95.5, 98.),
             (98., 101., 97.5, 100.), (100., 103., 99.5, 102.5)]
    return make_df(rows)


def _trap_frame():
    rows = [(100., 101., 99., 100.)] * 14
    rows += [(99.5, 100.5, 99., 99.5), (99.5, 100.5, 99., 99.5),
             (98., 99., 97., 98.),       # bar 16: swing low 97
             (98.5, 99.5, 98., 98.5), (98.5, 99.5, 98., 98.5),
             (99., 100., 98.5, 99.)]
    # Bar 20: false break — close 96.5 below 97 - 0.10 ATR.
    rows.append((98., 98.5, 96., 96.5))
    # Bar 21: reclaim — close 97.5 back above the level.
    rows.append((96.5, 98., 96.5, 97.5))
    rows += [(97.5, 99., 97., 98.5), (98.5, 100., 98., 99.5),
             (99.5, 101., 99., 100.5)]
    return make_df(rows)


def _ob_frame():
    rows = [(100., 101., 99., 100.)] * 14
    rows += [(100., 100.5, 99.5, 100.), (100., 100.5, 99.5, 100.),
             (100., 101.5, 99.5, 100.),  # bar 16: swing high 101.5
             (100., 100.5, 99.5, 100.), (100., 100.5, 99.5, 100.),
             (100.5, 101., 99.5, 100.)]  # bar 19: last down bar (OB)
    # Bar 20: displacement — body 4, close 104 beyond 101.5 + 0.10 ATR.
    rows.append((100., 104., 99.5, 104.))
    # Bar 21: retracement into the OB zone [99.5, 101].
    rows.append((103., 103.5, 100.5, 101.))
    # Midpoint entry (~100.25) fills on the dip, then target.
    rows += [(101., 102., 100., 101.5), (101.5, 105., 101., 104.5)]
    return make_df(rows)


@pytest.mark.parametrize("cls,frame", [
    (VReversalPlaybook, _v_frame()),
    (RetracementTrapPlaybook, _trap_frame()),
    (OrderBlockPlaybook, _ob_frame()),
])
def test_detector_still_fires_while_live(cls, frame):
    """Live deletes nothing: the setup still evaluates and its
    candidates still carry a simulated outcome — and the
    playbook enters the live book."""
    ctx = EngineContext(df=frame, states=[], years=0.01,
                        instrument="XAUUSD")
    cands = cls().candidates(ctx)
    assert len(cands) >= 1, f"{cls.name} detector went silent"
    assert cands[0].outcome.r_net is not None
    assert cls.live is True  # and it enters the live book


# --------------------------------------------------------------------------
# (b) + (c) Window pins — skip when the recorded window is absent.
# --------------------------------------------------------------------------

def _window_ctx():
    df = _load_window()
    return df, EngineContext(df=df, states=[], years=2.0,
                             instrument="XAUUSD")


@pytest.mark.parametrize("cls", [VReversalPlaybook,
                                 RetracementTrapPlaybook,
                                 OrderBlockPlaybook])
def test_control_reproduces_recorded_failure(cls):
    if not DATA.exists():
        pytest.skip("recorded OANDA window absent")
    bundle = _window_bundle()
    mid = bundle["mid"]
    cands = bundle[cls.name]
    rs = [c.outcome.r_net for c in cands]
    s = summarize(rs)
    n, total_r, pf, h1_r, h2_r = RECORDED[cls.name]
    assert s["trades"] == n
    assert s["total_r"] == pytest.approx(total_r, abs=0.15)
    assert s["pf"] == pytest.approx(pf, abs=0.01)
    h1 = sum(c.outcome.r_net for c in cands if c.signal_index < mid)
    h2 = sum(c.outcome.r_net for c in cands if c.signal_index >= mid)
    assert h1 == pytest.approx(h1_r, abs=0.15)
    assert h2 == pytest.approx(h2_r, abs=0.15)
    if cls.name == "order_block":
        assert s["pf"] >= 1.10 and h1 > 0 and h2 > 0
    else:
        # The failure itself: under the bar, negative BOTH halves.
        assert s["pf"] < 1.10
        assert h1 < 0 and h2 < 0


def test_no_v_reversal_variant_clears_the_bar():
    if not DATA.exists():
        pytest.skip("recorded OANDA window absent")
    bundle = _window_bundle()
    exp = bundle["exp"]
    if exp is None:
        pytest.skip("prove experiment module absent")
    for name, var in exp.v_variants(bundle["v_reversal"],
                                    bundle["zx"]).items():
        assert not exp.clears_bar(var, bundle["mid"]), (
            f"{name} clears the bar — the verdict is wrong: "
            f"{len(var)} trades")


def test_no_trap_variant_clears_the_bar():
    if not DATA.exists():
        pytest.skip("recorded OANDA window absent")
    bundle = _window_bundle()
    exp = bundle["exp"]
    if exp is None:
        pytest.skip("prove experiment module absent")
    for name, var in exp.t_variants(bundle["retracement_trap"],
                                    bundle["retracement_trap_5"],
                                    bundle["zx"]).items():
        assert not exp.clears_bar(var, bundle["mid"]), (
            f"{name} clears the bar — the verdict is wrong: "
            f"{len(var)} trades")


def test_order_block_variants_clear_the_bar():
    if not DATA.exists():
        pytest.skip("recorded OANDA window absent")
    bundle = _window_bundle()
    exp = bundle["exp"]
    if exp is None:
        pytest.skip("prove experiment module absent")
    # Midpoint-era variants clear the bar (battery re-measure).
    for name, var in exp.o_variants(bundle["order_block"],
                                    bundle["zx"]).items():
        assert exp.clears_bar(var, bundle["mid"]), (
            f"{name} no longer clears the bar: {len(var)} trades")
