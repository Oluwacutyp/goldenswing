"""Narr2 lane audit: narrative advance idempotence + zone geometry."""
import numpy as np
import pandas as pd

from goldenswing.live.narrative import NarrativeState, advance
from goldenswing.live.zones import StructuralZone, score_zone


def _frame(n=200, freq="15min"):
    idx = pd.date_range("2026-12-01", periods=n, freq=freq, tz="UTC")
    base = np.linspace(3700, 3730, n)
    return pd.DataFrame(
        {"open": base, "high": base + 1, "low": base - 1,
         "close": base + 0.5, "volume": 100.0}, index=idx)


def _frames(n=200):
    return {"M15": _frame(n), "H1": _frame(n, "1h"),
            "H4": _frame(100, "4h")}


def test_advance_same_bar_is_idempotent():
    st = advance(NarrativeState(), _frames())
    bars, ts = st.bars_in_state, st.last_bar_ts
    st = advance(st, _frames())
    assert st.bars_in_state == bars
    assert st.last_bar_ts == ts


def test_advance_older_bar_does_not_regress():
    st = advance(NarrativeState(), _frames())
    bars, ts = st.bars_in_state, st.last_bar_ts
    st = advance(st, _frames(150))
    assert st.bars_in_state == bars
    assert st.last_bar_ts == ts


def test_advance_new_bar_still_counts():
    st = advance(NarrativeState(), _frames(199))
    bars = st.bars_in_state
    st = advance(st, _frames(200))
    assert st.bars_in_state == bars + 1


def _zone(**kw):
    d = {"tf": "H4", "side": "support", "level": 3700.0,
         "top": 3702.0, "bottom": 3698.0}
    d.update(kw)
    return StructuralZone(**d)


def test_score_zone_corrupt_geometry_is_noise():
    for kw in ({"top": float("inf")}, {"bottom": float("nan")},
               {"top": 3690.0, "bottom": 3710.0},
               {"level": 3800.0}, {"level": 3600.0}):
        score, tier = score_zone(_zone(**kw), [], age_d1=1.0)
        assert (score, tier) == (0.0, "noise"), kw


def test_score_zone_clean_geometry_unchanged():
    score, tier = score_zone(_zone(), [], age_d1=1.0)
    assert score == 45.0 and tier == "MINOR"
