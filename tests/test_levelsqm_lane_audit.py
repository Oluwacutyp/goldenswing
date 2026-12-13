"""levels_qm drive-shape audit (2026-12-13).

Re-measurement drive2 threaded the H4 frame with a RangeIndex
(time as a column); h4_level_context died with UFuncTypeError
(float step <= timedelta) instead of failing closed.  Live
frames are UTC DatetimeIndex (TimeframeStack contract) and work.
Pin both: live shape yields context/candidates, degenerate
shapes return None / no candidates, never raise.
"""
import numpy as np
import pandas as pd

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.levels_qm import LevelsQMPlaybook, h4_level_context


def _h4(indexed=True, n=120):
    idx = pd.date_range("2026-01-01", periods=n, freq="4h", tz="UTC")
    rng = np.random.default_rng(7)
    base = 4000.0 + np.cumsum(rng.normal(0.0, 3.0, n))
    df = pd.DataFrame({
        "open": base, "high": base + 2.0, "low": base - 2.0,
        "close": base + 0.5, "volume": 100.0}, index=idx)
    if not indexed:
        df = df.reset_index().rename(columns={"index": "time"})
    return df


def test_live_shape_h4_context_works():
    h4 = _h4()
    ctx = h4_level_context(h4, h4.index[-1] + pd.Timedelta(hours=4),
                           float(h4["low"].iloc[-10]))
    assert ctx is not None
    assert np.isfinite(ctx.level_dist_atr)


def test_range_index_h4_fails_closed_not_raise():
    h4 = _h4(indexed=False)
    assert h4_level_context(h4, pd.Timestamp("2026-01-20", tz="UTC"),
                            4000.0) is None


def test_nat_and_junk_inputs_fail_closed():
    h4 = _h4()
    bad = h4.copy()
    bad.index = pd.DatetimeIndex(
        [pd.NaT] + list(h4.index[1:]))
    assert h4_level_context(bad, h4.index[-1], 4000.0) is None
    assert h4_level_context(h4, h4.index[-1], float("nan")) is None
    assert h4_level_context(h4, h4.index[-1], float("inf")) is None
    assert h4_level_context(None, h4.index[-1], 4000.0) is None


def test_candidates_with_range_index_h4_no_raise_no_signal():
    idx = pd.date_range("2026-01-01", periods=400, freq="15min",
                        tz="UTC")
    base = 4000.0 + np.cumsum(np.sin(np.arange(400) / 9.0) * 2.0)
    m15 = pd.DataFrame({
        "open": base, "high": base + 1.0, "low": base - 1.0,
        "close": base + 0.2, "volume": 100.0}, index=idx)
    pb = LevelsQMPlaybook()
    pb.set_h4_frame(_h4(indexed=False))
    ctx = EngineContext(df=m15, states=[], years=1.0,
                        instrument="XAUUSD")
    assert pb.candidates(ctx) == []
