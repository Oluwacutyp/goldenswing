"""Survey 4.4: the asymmetry flip and the structure event detector
must agree on what counts as a turn.

The flip rule used to fire on ANY close through the last defended
pivot by >= 0.1 ATR — including a wick-dominated bar the event
detector reads as no break at all (detect_bos_msch_choch and
confirmation._find_breaks both require a body-dominated bar,
body/wick >= 1.2, closing in the break direction).  The two halves
of the engine held contradictory definitions of a turn.

After the fix the flip fires only on a break the structure system
itself can see: the same 0.1-ATR close AND the detector's shape
criteria.  A quiet close through the pivot kills nothing and flips
nothing; a body-dominated break still flips exactly as before.
"""
import pandas as pd
import pytest
from test_confluence_rework import _frame, _wave

from goldenswing.live.asymmetry import ScoreContext, score_asymmetry
from goldenswing.live.multitf import detect_bos_msch_choch, find_swings

ATR = 0.5
# The flip's distance bar, shared with the detector (0.1 ATR).
BREACH = 0.1 * ATR


def _wave_frame():
    closes = _wave(6, drop=1.5, rise=1.8, low_step=0.3)
    return _frame(closes, spread=0.2)


def _swings(frame):
    return find_swings(frame["high"].to_numpy(dtype=float),
                       frame["low"].to_numpy(dtype=float), 3)


def _append(frame, bar):
    row = pd.DataFrame(
        [{"open": bar["open"], "high": bar["high"], "low": bar["low"],
          "close": bar["close"], "volume": 1000.0}],
        index=pd.DatetimeIndex([frame.index[-1] + pd.Timedelta(hours=1)],
                               tz="UTC"))
    return pd.concat([frame, row])


def _quiet_bar(pivot, *, direction, depth=0.10, body=0.02, wick=0.60):
    """Close `depth` through the pivot on a long wick: a tiny body
    closing in the break direction, body/wick far below 1.2 — the
    detector sees no break on this bar."""
    if direction > 0:
        close = pivot - depth
        open_ = close + body
    else:
        close = pivot + depth
        open_ = close - body
    return {"open": open_, "high": close + wick, "low": close - wick,
            "close": close}


def _loud_bar(pivot, *, direction, depth=0.10):
    """Same close through the pivot, body-dominated (body/wick 3.0)
    — a break both halves of the engine can see."""
    if direction > 0:
        close = pivot - depth
        open_ = close + 0.30
        high, low = close + 0.35, close - 0.05
    else:
        close = pivot + depth
        open_ = close - 0.30
        high, low = close + 0.05, close - 0.35
    return {"open": open_, "high": high, "low": low, "close": close}


def _score(frame, direction, *, allow_flip=True):
    return score_asymmetry(
        ScoreContext(direction=direction, frame=frame, atr=ATR,
                     price=float(frame["close"].iloc[-1])),
        allow_flip=allow_flip)


def _detector(frame, *, direction):
    """What the structure event detector says about the frame's
    last bar (reference levels from the bars before it)."""
    highs, lows = _swings(frame.iloc[:-1])
    return detect_bos_msch_choch(
        frame, float(highs[-1][1]), float(lows[-1][1]), ATR,
        trend=direction, minor_high=float(highs[-2][1]),
        minor_low=float(lows[-2][1]))


def test_quiet_close_through_pivot_does_not_flip():
    """A quiet 0.1-ATR close through the last defended pivot flips
    the evaluated side on pristine while the detector sees no
    break — the 4.4 contradiction, demonstrated in one test."""
    wave = _wave_frame()
    _, lows = _swings(wave)
    pivot = float(lows[-1][1])
    bar = _quiet_bar(pivot, direction=1, depth=0.10)
    frame = _append(wave, bar)
    # The detector sees no break on this bar (wick-dominated).
    assert _detector(frame, direction=1) is None
    s = _score(frame, direction=1)
    assert s.flipped is False
    assert s.direction == 1
    assert "structure_flip" not in s.components["structure"].flags
    assert s.flip_evidence is None


def test_quiet_close_through_pivot_does_not_flip_short():
    """Mirror for shorts: a quiet close above the last defended
    swing high does not flip the evaluated side."""
    wave = _wave_frame()
    # Invert the rising wave: falling structure, swing highs that
    # step down.  The last confirmed swing high is the mirror of
    # the rising wave's last swing low.
    inv = wave.copy()
    # Mirror per field: high/low swap sides.  Inverting each
    # column in place made high < low on every bar — corrupt
    # geometry find_swings now (reader4) refuses to confirm
    # any swing from, so there was no pivot at all.
    inv["open"] = 200.0 - wave["open"]
    inv["close"] = 200.0 - wave["close"]
    inv["high"] = 200.0 - wave["low"]
    inv["low"] = 200.0 - wave["high"]
    highs, _ = _swings(inv)
    pivot = float(highs[-1][1])
    bar = _quiet_bar(pivot, direction=-1, depth=0.10)
    frame = _append(inv, bar)
    assert _detector(frame, direction=-1) is None
    s = _score(frame, direction=-1)
    assert s.flipped is False
    assert s.direction == -1
    assert "structure_flip" not in s.components["structure"].flags
    assert s.flip_evidence is None


def test_body_dominated_break_still_flips():
    """Control: the same close through the pivot on a
    body-dominated bar is a break both halves see — the flip
    still fires, exactly as before."""
    wave = _wave_frame()
    _, lows = _swings(wave)
    pivot = float(lows[-1][1])
    bar = _loud_bar(pivot, direction=1, depth=0.10)
    frame = _append(wave, bar)
    assert _detector(frame, direction=1) == "MSCH_bear"
    s = _score(frame, direction=1)
    assert s.flipped is True
    assert s.direction == -1
    assert s.flip_evidence is not None
    assert s.flip_evidence["breach_atr"] == pytest.approx(0.2, abs=0.02)


def test_flip_evidence_names_the_breaking_bar_not_the_wick():
    """A wick that ran 0.5 ATR through the pivot, then a
    body-dominated bar 0.15 ATR through: the flip's evidence names
    the breaking bar (0.15 ATR), not the wick's excursion."""
    wave = _wave_frame()
    _, lows = _swings(wave)
    pivot = float(lows[-1][1])
    wick_bar = _quiet_bar(pivot, direction=1, depth=0.25)
    frame = _append(wave, wick_bar)
    loud_bar = _loud_bar(pivot, direction=1, depth=0.075)
    frame = _append(frame, loud_bar)
    s = _score(frame, direction=1)
    assert s.flipped is True
    assert s.flip_evidence is not None
    assert s.flip_evidence["breach_atr"] == pytest.approx(0.15, abs=0.02)


def test_allow_flip_false_quiet_close_has_no_flip_flag():
    """At-zone evaluation of a quiet close: no flip fired, so no
    structure_flip flag and no flip evidence — the score prices
    the trade's own direction, not a phantom turn."""
    wave = _wave_frame()
    _, lows = _swings(wave)
    pivot = float(lows[-1][1])
    bar = _quiet_bar(pivot, direction=1, depth=0.10)
    frame = _append(wave, bar)
    s = _score(frame, direction=1, allow_flip=False)
    assert s.flipped is False
    assert s.direction == 1
    assert "structure_flip" not in s.components["structure"].flags
    assert s.flip_evidence is None
