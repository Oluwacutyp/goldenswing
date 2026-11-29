"""Hot Scalp arms the confirmed M5 reversal, not the stale M15 bias.

26 Nov 2026 (Dukascopy XAUUSD, real bars): the M15 ``trend_bias`` stayed
-1 (LH + LL) through the evening fade while M5 printed a confirmed bull
reversal (MSB) at 00:00 UTC 27 Nov and gold ripped to 3666.  The trigger
armed shorts at the 00:50 scan — the live sell ~3571 — because strategies
A/C take their direction entirely from the lagging M15 bias and discard
the contradicting MSB.  The fix arms the sleeve in the MSB direction
instead, and vetoes a sweep fade against it.

The 25 Nov 15:00 breakdown (through 3502.7 to 3426.5) is the control: a
genuine short structure that must still arm short after the fix.  The
18:45 Nov 26 scan is the pre-reversal check: no MSB has printed yet, so
the short fade arms exactly as before.

Fixtures are real Dukascopy bars (mid OHLC, volume = tick count), sliced
as-of-closed at each scan time.  The 26 Nov fixture carries the real
19:30-22:59 data gap (the 20h-22h tick files were unretrievable when the
fixture was cut); the scans below do not depend on bars inside the gap.
"""

from pathlib import Path

import pandas as pd

from goldenswing.live.hot_scalp import HotScalpConfig, build_hot_scalp_setups

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _frame(name):
    df = pd.read_csv(FIXTURES / f"{name}.csv")
    df.index = pd.to_datetime(df.pop("timestamp"), utc=True)
    df.index.name = "time"
    return df


def _scan(case, now):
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
    return build_hot_scalp_setups("XAUUSD", frames, now, HotScalpConfig())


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


def test_pre_reversal_fade_unchanged():
    """18:45 UTC 26 Nov: no MSB has printed yet, so the short fade arms."""
    setups = _scan("hot_scalp_26nov_reversal", "2026-11-26T18:45:00Z")
    assert setups, "no setups armed at the pre-reversal scan"
    directions = {row["direction"] for row in setups}
    assert directions == {-1}, f"expected only shorts, got {directions}: {setups}"
    assert all("MSB reversal overrides" not in row["description"] for row in setups)
