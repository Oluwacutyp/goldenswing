"""Survey 4.4-remainder (lane 26): the `_held` defense check and the
structure event detector must agree on what counts as a break.

Lane 24 fixed the same contradiction for the flip rule: the flip
used to fire on ANY close through the last defended pivot by
>= 0.1 ATR, including a wick-dominated bar the detector reads as
no break at all.  `_held` — the defense sub-score inside
`_structure` — kept the old read: ANY close through a defended
pivot by >= 0.1 ATR failed the defense, so a wick that merely
probed a pivot scored the level as broken.  The defense sub-score
is evidence only (it never turns direction), but it feeds the
structure geometric mean, so a phantom break zeroes structure.

After the fix a pivot is held unless some bar in the segment
closes through it AND is shaped like a break — the detector's own
criteria, the same definition the flip rule uses (close through
by >= BREAK_MIN_ATR on a body-dominated bar, body/wick >=
BREAK_BODY_WICK_MIN, closing in the break direction).  A
wick-dominated close-through is a probe, not a break.
"""
from test_confluence_rework import _frame

from goldenswing.live.asymmetry import ScoreContext, score_asymmetry


def _defense_fixture_closes():
    """The dead-defense fixture from test_confluence_rework: three
    defended pivots; pivots 1 and 2 are tested and then closed
    through (bars 15 and 25), pivot 3 intact and untested.  The
    close-through bars are WICK-dominated (body/wick 0.92 and 0.67
    at spread 3.0) — probes, not breaks, under the corrected read.
    """
    closes = []
    # Decline to pivot 1 (bar 10, close 90, wick low 88.5).
    closes += [100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0,
               92.0, 91.0, 90.0]
    # Bounce; bar 13 TESTS pivot 1 (wick within 0.25 ATR); bar 15
    # CLOSES THROUGH it (87.5 < 88.5 - breach) on a wick.
    closes += [92.0, 94.0, 90.8, 93.0, 87.5]
    # Recovery, decline to pivot 2 (bar 21, close 95, low 93.5).
    closes += [92.0, 96.0, 100.0, 98.0, 96.5, 95.0]
    # Bar 23 tests pivot 2; bar 25 closes through it on a wick.
    closes += [97.0, 95.8, 96.5, 92.5]
    # Recovery, decline to pivot 3 (bar 31, close 100, low 98.5):
    # intact and never retested.
    closes += [97.0, 101.0, 105.0, 103.0, 101.5, 100.0]
    closes += [103.0, 106.0, 109.0, 108.0, 107.0, 106.0, 105.0]
    return closes


def _loud_closes():
    """Same fixture, but the two close-through bars are
    BODY-dominated breaks: the drops are widened so body/wick
    clears 1.2 (bar 15: 1.33, bar 25: 1.42) — a break both halves
    of the engine can see."""
    closes = _defense_fixture_closes()
    closes[14] = 85.0  # bar 15: 93.0 -> 85.0, body 4.0 / wick 3.0
    closes[24] = 88.0  # bar 25: 96.5 -> 88.0, body 4.25 / wick 3.0
    return closes


def _score(frame, direction):
    atr = float((frame["high"] - frame["low"]).mean())
    return score_asymmetry(ScoreContext(
        direction=direction, frame=frame, atr=atr,
        price=float(frame["close"].iloc[-1])))


def test_wick_dominated_close_through_pivot_holds_defense():
    """Both tested pivots are closed through only by
    wick-dominated bars.  On pristine the defense reads 0.0 —
    the old `_held` failed the defense on any 0.1-ATR close.
    After the fix the defense reads 1.0: a probe is not a break,
    so structure stays alive."""
    frame = _frame(_defense_fixture_closes(), spread=3.0)
    s = _score(frame, direction=1)
    assert not s.flipped
    subs = s.components["structure"].subs
    assert subs["defense"] == 1.0
    assert s.component("structure") > 0.0


def test_wick_dominated_close_through_pivot_holds_defense_short():
    """Mirror for shorts: invert the frame (swing lows become
    swing highs) — a wick-dominated close above a defended swing
    high holds the defense.  The inversion swaps high/low (a
    plain per-column 200-x would leave high < low and a negative
    ATR, which `_structure` reads as no data)."""
    frame = _frame(_defense_fixture_closes(), spread=3.0)
    inv = frame.copy()
    inv["open"] = 200.0 - frame["open"]
    inv["close"] = 200.0 - frame["close"]
    inv["high"] = 200.0 - frame["low"]
    inv["low"] = 200.0 - frame["high"]
    s = _score(inv, direction=-1)
    assert not s.flipped
    subs = s.components["structure"].subs
    assert subs["defense"] == 1.0
    assert s.component("structure") > 0.0


def test_body_dominated_break_still_fails_defense():
    """Control: the same closes through the pivots on
    body-dominated bars fail the defense both before and after
    the fix — a real break still breaks the level."""
    frame = _frame(_loud_closes(), spread=3.0)
    s = _score(frame, direction=1)
    assert not s.flipped
    subs = s.components["structure"].subs
    assert subs["defense"] == 0.0
    assert s.component("structure") == 0.0
