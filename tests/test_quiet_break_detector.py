"""The event detector sees a quiet break — finding 1.1.

The old detector refused to see a break unless the trigger bar passed
ALL FOUR displacement conditions (body > 1.5x the 20-bar average body,
body > 0.5x ATR14, body/range >= 0.6, close beyond by >= 0.1x ATR).
A quiet grinding close above the last lower high — the most common way
a market actually turns — returned None, so the structure was invisible
to the bias read, the judgment's reaction reads, and Hot Scalp arming
(displacement "none" in 192/295 judgments).

The fix, from the system's own doctrine (confirmation.py): a close
beyond the last opposing swing by >= 0.1x ATR, on a body-dominated bar
(body/wick >= 1.2), closing in the break direction, IS the break.
Bar size is evidence about the QUALITY of the break, not a precondition
for it existing — the displacement measures ride on the event as a
``displacement`` dict with a ``strong`` flag (the old gate's verdict).

Two more defects in the same call path, fixed here:
- ``structure_event`` passed NO config, so the default D1/H4/H1 preset
  was used even for M5 bars.  It now takes a clock-appropriate config
  (explicit, or inferred from the frame's bar spacing).
- Kind labeling read the passed trend as "up unless down": with a
  FLAT (0) bias a bull break was labeled BOS, never CHoCH/MSB — the
  mechanism behind the Hot Scalp ship's 01:00 residual short.  A break
  with no prior trend is a FIRST break (CHoCH), not a continuation.

Real bars are Dukascopy XAUUSD M5 from the Hot Scalp fixtures.
"""
from pathlib import Path

import pandas as pd

from goldenswing.live.multitf import (
    SCALP,
    SWING,
    TimeframeConfig,
    detect_bos_msch_choch,
)
from goldenswing.live.patterns import structure_event

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _m5(case, now):
    """M5 frame sliced to closed bars as-of ``now`` (open + 5min)."""
    df = pd.read_csv(FIXTURES / f"{case}_m5.csv")
    df.index = pd.to_datetime(df.pop("timestamp"), utc=True)
    cutoff = pd.Timestamp(now) - pd.Timedelta(minutes=5)
    end = int(df.index.searchsorted(cutoff, side="right"))
    return df.iloc[:end]


def _mk_bars(rows):
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                        index=pd.date_range("2026-01-01", periods=len(rows),
                                            freq="5min", tz="UTC"))


# ------------------------------------------------------------------- 1.1a
def test_quiet_grinding_close_is_a_break():
    """25 Nov 02:10: close 3559.79 clears the last LH (3555.29) by
    4.50 with a 4.56 body (0.53x ATR, body/wick 2.03) — the ONLY
    failing old leg is body > 1.5x the 20-bar average body."""
    frame = _m5("hot_scalp_25nov_breakdown", "2026-11-25T02:15:00Z")
    ev = structure_event(frame, trend=-1)
    assert ev["present"], f"quiet break invisible: {ev}"
    assert ev["direction"] == 1
    assert ev["kind"] == "MSB", f"expected MSB, got {ev}"
    assert ev["event"] == "CHoCH_bull"


def test_quietest_grind_is_a_break():
    """25 Nov 02:20: close 3564.37, body 2.82 (0.35x ATR) — fails
    ALL THREE old body legs, yet closes $9 past the level."""
    frame = _m5("hot_scalp_25nov_breakdown", "2026-11-25T02:25:00Z")
    ev = structure_event(frame, trend=-1)
    assert ev["present"], f"quiet break invisible: {ev}"
    assert ev["direction"] == 1
    assert ev["kind"] == "MSB", f"expected MSB, got {ev}"


# ------------------------------------------------------------------- 1.1c
def test_flat_bias_break_is_choch_not_bos():
    """27 Nov 00:00 (the confirmed bull reversal): with a FLAT bias
    the same bar the old code called BOS_bull (score 60) is a first
    break — CHoCH_bull / MSB (score 75).  The label must not depend
    on a trend that does not exist."""
    frame = _m5("hot_scalp_26nov_reversal", "2026-11-27T00:05:00Z")
    ev = structure_event(frame, trend=0)
    assert ev["present"], f"reversal bar invisible: {ev}"
    assert ev["direction"] == 1
    assert ev["event"] == "CHoCH_bull", f"expected CHoCH_bull, got {ev}"
    assert ev["kind"] == "MSB", f"expected MSB, got {ev}"
    # Detector level, both directions, synthetic strong bars.
    rows = [(99, 101, 98, 100)] * 9 + [(99, 103, 97, 103)]
    bull = _mk_bars(rows)
    assert detect_bos_msch_choch(bull, 99, 90, 2.0, trend=0,
                                 minor_high=100, minor_low=85) \
        == "CHoCH_bull"
    rows = [(101, 102, 99, 100)] * 9 + [(101, 102, 96, 97)]
    bear = _mk_bars(rows)
    assert detect_bos_msch_choch(bear, 110, 100, 2.0, trend=0,
                                 minor_high=115, minor_low=98) \
        == "CHoCH_bear"


# ------------------------------------------------------- guard: wick-only
def test_wick_only_break_still_excluded():
    """A close beyond the level on a wick-dominated bar is NOT a
    break (confirmation.py: wick-only is never CHoCH/BOS).  The fix
    removes the SIZE gate, not the shape filter."""
    rows = [(98, 100, 97, 99)] * 29 + [(100.05, 105, 95, 100.1)]
    frame = _mk_bars(rows)
    assert detect_bos_msch_choch(frame, 99, 90, 2.0) is None
    assert structure_event(frame, trend=-1)["present"] is False


# ------------------------------------------------------- quality, not gate
def test_displacement_quality_rides_on_event():
    """The old gate's verdict is quality on the event, not its
    existence: the quiet 02:10 break carries strong=False with its
    ratios; the violent 00:00 reversal bar carries strong=True."""
    quiet = structure_event(
        _m5("hot_scalp_25nov_breakdown", "2026-11-25T02:15:00Z"),
        trend=-1)
    assert quiet["present"]
    q = quiet["displacement"]
    assert q["strong"] is False
    assert q["body_mult"] < 1.5  # the leg that blinded the old gate
    assert q["body_atr"] < 0.6
    assert q["body_wick"] >= 1.2  # shape holds — that is why it counts
    loud = structure_event(
        _m5("hot_scalp_26nov_reversal", "2026-11-27T00:05:00Z"),
        trend=-1)
    assert loud["present"]
    assert loud["displacement"]["strong"] is True
    # The standalone quality function agrees with the event.
    from goldenswing.live.multitf import atr14, displacement_quality

    frame = _m5("hot_scalp_25nov_breakdown", "2026-11-25T02:15:00Z")
    dq = displacement_quality(frame, atr14(frame))
    assert dq["strong"] is False
    assert abs(dq["body_mult"] - q["body_mult"]) < 1e-9


# ------------------------------------------------------- clock-appropriate
def test_preset_inferred_from_bar_spacing():
    """M5 bars get the SCALP preset, not the D1/H4/H1 default."""
    from goldenswing.live.multitf import preset_for_frame

    assert preset_for_frame(_m5("hot_scalp_25nov_breakdown",
                                  "2026-11-25T02:15:00Z")).trigger_tf == "M5"
    assert preset_for_frame(
        pd.DataFrame({"open": [1.0] * 40, "high": [1.0] * 40,
                      "low": [1.0] * 40, "close": [1.0] * 40},
                     index=pd.date_range("2026-01-01", periods=40,
                                         freq="60min", tz="UTC"))
    ).trigger_tf == "H1"
    assert preset_for_frame(
        pd.DataFrame({"open": [1.0] * 40, "high": [1.0] * 40,
                      "low": [1.0] * 40, "close": [1.0] * 40},
                     index=pd.date_range("2026-01-01", periods=40,
                                         freq="15min", tz="UTC"))
    ).trigger_tf == "M15"
    # No datetime index: the legacy default, unchanged.
    legacy = preset_for_frame(pd.DataFrame(
        {"open": [1.0] * 40, "high": [1.0] * 40, "low": [1.0] * 40,
         "close": [1.0] * 40}))
    assert (legacy.bias_tf, legacy.zone_tf, legacy.trigger_tf) \
        == ("D1", "H4", "H1")


def test_explicit_config_is_honoured():
    """A caller-passed config controls the break buffer: a 10x ATR
    buffer swallows the 02:10 break; the default lets it through."""
    frame = _m5("hot_scalp_25nov_breakdown", "2026-11-25T02:15:00Z")
    assert structure_event(
        frame, trend=-1,
        config=TimeframeConfig("H1", "M15", "M5", swing_n=3,
                               breakout_atr=10.0))["present"] is False
    assert structure_event(frame, trend=-1)["present"] is True
    assert SCALP.trigger_tf == "M5" and SWING.trigger_tf == "H1"
