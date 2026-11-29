"""Hot Scalp arms the confirmed M5 reversal, not the stale M15 bias.

26 Nov 2026 (Dukascopy XAUUSD, real bars): the M15 ``trend_bias`` stayed
-1 (LH + LL) through the evening fade while M5 printed a confirmed bull
reversal (MSB) at 00:00 UTC 27 Nov and gold ripped to 3666.  The trigger
armed shorts at the 00:50 scan — the live sell ~3571 — because strategies
A/C take their direction entirely from the lagging M15 bias and discard
the contradicting MSB.

ROOT FIX (owner, 2026-11-28: "fix the system so it doesn't go stale"):
the bias read itself is fixed, not overridden at one call site.
``trend_bias`` now takes the faster clock (``faster=m5``) and returns the
MSB direction when a confirmed faster break overturns the swing read, so
every consumer of the bias sees the current direction.  And the flip
happens on the FIRST confirmed break against the bias — a CHoCH (close
beyond the last opposing swing, per confirmation.py: >= 0.1 x ATR,
body-dominated, never wick-only) — not only on MSB.  In the detector's
taxonomy that first break is an MSCH (older level still holding) or a
CHoCH/MSB (older level cleared too); BOS never qualifies, it is a
continuation break.  The 25 Nov 07:30 MSCH_bull against M15 bias -1 is
the first-break proof on real bars: the bias reads long at the 07:45
scan with no MSB anywhere in the window.

The 25 Nov 15:00 breakdown (through 3502.7 to 3426.5) is the control: a
genuine short structure that must still arm short after the fix.  The
18:45 Nov 26 scan is the pre-reversal check: the short fade the old
code armed there rode on a phantom event — the 17:45 bar is an UP bar
misread as a bear break — so the corrected detector sees no event
there and nothing arms; the genuine 17:25 bear break is visible but
too old to arm at 18:45.

Fixtures are real Dukascopy bars (mid OHLC, volume = tick count), sliced
as-of-closed at each scan time.  The 26 Nov fixture carries the real
19:30-22:59 data gap (the 20h-22h tick files were unretrievable when the
fixture was cut); the scans below do not depend on bars inside the gap.
The first break COULD have printed inside the gap (the M15 bias was -1
from 18:30, and no bar survives 19:30-22:59) — the earliest VISIBLE
first break against the short bias is the 00:00 MSB itself.
"""

from pathlib import Path

import pandas as pd

from goldenswing.live.hot_scalp import HotScalpConfig, build_hot_scalp_setups
from goldenswing.live.patterns import structure_event, trend_bias

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _frame(name):
    df = pd.read_csv(FIXTURES / f"{name}.csv")
    df.index = pd.to_datetime(df.pop("timestamp"), utc=True)
    df.index.name = "time"
    return df


def _frames(case, now):
    """Frames sliced to closed bars as-of ``now`` (open + TF <= now).

    The fixture files run to their case's scan time; a scan at an
    earlier time (the pre-reversal check) must not see later bars.
    """
    now_ts = pd.Timestamp(now)
    frames = {}
    for tf, minutes in (("M1", 1), ("M5", 5), ("M15", 15)):
        frame = _frame(f"{case}_{tf.lower()}")
        cutoff = now_ts - pd.Timedelta(minutes=minutes)
        end = int(frame.index.searchsorted(cutoff, side="right"))
        frames[tf] = frame.iloc[:end]
    return frames


def _scan(case, now):
    frames = _frames(case, now)
    return build_hot_scalp_setups("XAUUSD", frames, now, HotScalpConfig())


def _bias(case, now):
    """The bias read itself at a scan: (raw swing bias, corrected bias)."""
    frames = _frames(case, now)
    raw = trend_bias(frames["M15"])
    corrected = trend_bias(frames["M15"], faster=frames["M5"])
    return raw, corrected


def test_reversal_scan_arms_long_not_short():
    """00:50 UTC 27 Nov: MSB_bull printed at 00:00 against M15 bias -1."""
    setups = _scan("hot_scalp_26nov_reversal", "2026-11-27T00:50:00Z")
    assert setups, "no setups armed at the reversal scan"
    directions = {row["direction"] for row in setups}
    assert directions == {1}, f"expected only longs, got {directions}: {setups}"
    assert {row["strategy"] for row in setups} >= {
        "pullback_continuation",
        "breakout_retest",
    }
    assert all("MSB reversal overrides" in row["description"] for row in setups), setups
    assert all(row["context_direction"] == 1 for row in setups)


def test_genuine_breakdown_still_arms_short():
    """16:00 UTC 25 Nov: real breakdown, M15 bias -1, BOS_bear at 15:15."""
    setups = _scan("hot_scalp_25nov_breakdown", "2026-11-25T16:00:00Z")
    assert setups, "no setups armed at the control scan"
    directions = {row["direction"] for row in setups}
    assert directions == {-1}, f"expected only shorts, got {directions}: {setups}"
    assert {row["strategy"] for row in setups} >= {
        "pullback_continuation",
        "breakout_retest",
    }
    assert all("MSB reversal overrides" not in row["description"] for row in setups)


def test_pre_reversal_phantom_event_gone():
    """18:45 UTC 26 Nov: the short fade the old code armed here rode
    on a PHANTOM event — the 17:45 bar is an UP bar (open 3565.66,
    close 3567.74) that merely closed below the reference low.  By
    the system's own rule (confirmation.py: close in the break
    direction) it is not a bear break, so the corrected detector
    sees no event there and no fade arms.  The genuine quiet bear
    break at 17:25 IS visible — and it now arms (survey finding
    1.6: the 45-minute event age check is gone; a break that
    printed 80 minutes ago and has not been retested is still a
    level waiting for its retest).  Nothing traces to the 17:45
    phantom, and nothing arms long against the bear bias."""
    frames = _frames("hot_scalp_26nov_reversal", "2026-11-26T18:45:00Z")
    m5 = frames["M5"]
    cut = int(m5.index.searchsorted(pd.Timestamp("2026-11-26T17:25:00Z"),
                                    side="right"))
    ev25 = structure_event(m5.iloc[:cut], trend=-1)
    assert ev25["present"] and ev25["direction"] == -1, \
        f"17:25 quiet bear break invisible: {ev25}"
    cut = int(m5.index.searchsorted(pd.Timestamp("2026-11-26T17:45:00Z"),
                                    side="right"))
    ev45 = structure_event(m5.iloc[:cut], trend=-1)
    assert not ev45["present"], \
        f"17:45 up bar still misread as a break: {ev45}"
    setups = _scan("hot_scalp_26nov_reversal", "2026-11-26T18:45:00Z")
    assert setups, "genuine 17:25 break still arms nothing"
    assert all(s["direction"] == -1 for s in setups), \
        f"long fade armed against the bear bias: {setups}"
    assert any(s["strategy"] == "breakout_retest"
               and s["formation_ts"].startswith("2026-11-26T17:30")
               for s in setups), f"17:25 break did not arm: {setups}"
    assert not any(str(s.get("structure_ts", "")).startswith(
        "2026-11-26T17:45") for s in setups), \
        f"17:45 phantom armed a setup: {setups}"


# ---------------------------------------------------------------- bias read
# The fix lives IN trend_bias: the bias itself must read the current
# direction, not the stale swing read.  These tests call the bias read
# directly — no sleeve, no arming — so they fail while the bias still
# reports the old direction and pass once it carries the break.


def test_bias_itself_reads_long_at_reversal():
    """00:50 UTC 27 Nov: the M15 swing read is still -1; the bias is +1."""
    raw, corrected = _bias("hot_scalp_26nov_reversal", "2026-11-27T00:50:00Z")
    assert int(raw["bias"]) == -1, f"raw swing bias not stale: {raw}"
    assert int(corrected["bias"]) == 1, f"bias still stale: {corrected}"
    assert int(corrected["base_bias"]) == -1
    assert int(corrected["overturn"]) == 1
    assert corrected["overturn_kind"] == "MSB"
    assert "MSB reversal overrides" in corrected["detail"]


def test_bias_flips_on_first_break_not_only_msb():
    """07:45 UTC 25 Nov: MSCH_bull at 07:30 against M15 bias -1.

    The first break is an MSCH — the close cleared the last opposing
    swing while the older minor level still held — and no MSB has
    printed anywhere in the window.  The bias reads long on the first
    break; it does not wait for the second.
    """
    raw, corrected = _bias("hot_scalp_25nov_breakdown", "2026-11-25T07:45:00Z")
    assert int(raw["bias"]) == -1, f"raw swing bias not short: {raw}"
    assert int(corrected["bias"]) == 1, f"bias did not flip on MSCH: {corrected}"
    assert int(corrected["base_bias"]) == -1
    assert int(corrected["overturn"]) == 1
    assert corrected["overturn_kind"] == "MSCH"
    assert "MSCH reversal overrides" in corrected["detail"]


def test_bias_flips_short_on_first_bear_break():
    """10:35 UTC 26 Nov: MSB (CHoCH_bear) at 10:20 against M15 bias +1.

    The rule is symmetric: a first bear break against a long bias
    flips it short.  This is not "26 Nov reads long" hardcoded.
    """
    raw, corrected = _bias("hot_scalp_26nov_reversal", "2026-11-26T10:35:00Z")
    assert int(raw["bias"]) == 1, f"raw swing bias not long: {raw}"
    assert int(corrected["bias"]) == -1, f"bias did not flip short: {corrected}"
    assert int(corrected["base_bias"]) == 1
    assert int(corrected["overturn"]) == -1
    assert corrected["overturn_kind"] == "MSB"
    assert "MSB reversal overrides" in corrected["detail"]


def test_bias_stays_short_without_contradicting_break():
    """16:00 UTC 25 Nov: no MSCH/CHoCH/MSB against the -1 bias in window."""
    raw, corrected = _bias("hot_scalp_25nov_breakdown", "2026-11-25T16:00:00Z")
    assert int(raw["bias"]) == -1
    assert int(corrected["bias"]) == -1, f"bias flipped with no break: {corrected}"
    assert int(corrected["base_bias"]) == -1
    assert int(corrected["overturn"]) == 0
    assert corrected["overturn_kind"] is None
