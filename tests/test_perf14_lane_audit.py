"""perf14 audit: typed snapshot copies, _pos_num/midpoint fast
paths, tag_sessions zone-conversion reuse — all parity-pinned
against the generic/junk verdicts they replaced."""
import math

import numpy as np
import pandas as pd

from goldenswing.features.aoc import _pos_num
from goldenswing.reader.reader import (
    MarketReader,
    _copy_flip,
    _copy_fvg,
    _copy_ob,
    _copy_pool,
)
from goldenswing.reader.session_timeframes import session_of, tag_sessions
from goldenswing.reader.state import FairValueGap, FlipLevel, LiquidityPool, OrderBlock


def test_typed_copies_equal_and_independent():
    pool = LiquidityPool(3700.0, "bsl", 3, 10, None, None)
    fvg = FairValueGap(3710.0, 3700.0, 1, 12, None)
    ob = OrderBlock(3710.0, 3690.0, -1, 9, 7, None)
    flip = FlipLevel(3680.0, 8, 1, 5, True)
    for orig, cp in ((pool, _copy_pool(pool)), (fvg, _copy_fvg(fvg)),
                     (ob, _copy_ob(ob)), (flip, _copy_flip(flip))):
        assert cp == orig and cp is not orig
    pool.swept_at = 99
    assert _copy_pool(pool).swept_at == 99
    # subclass keeps generic copy (exact type preserved)
    class SubPool(LiquidityPool):
        pass
    sub = SubPool(1.0, "ssl", 1, 0)
    assert type(_copy_pool(sub)) is SubPool


def test_pos_num_verdicts():
    assert _pos_num(1.5) and _pos_num(2)
    assert not _pos_num(0.0) and not _pos_num(-1) and not _pos_num(0)
    assert not _pos_num(float("nan")) and not _pos_num(float("inf"))
    assert not _pos_num(True) and not _pos_num("4000")
    assert not _pos_num(None) and not _pos_num([1])
    assert _pos_num(np.float64(2.5)) and not _pos_num(np.float64(-1))


def test_midpoint_verdicts():
    assert FairValueGap(10.0, 8.0, 1, 0).midpoint == 9.0
    assert math.isnan(FairValueGap(float("inf"), 8.0, 1, 0).midpoint)
    assert math.isnan(FairValueGap(True, 8.0, 1, 0).midpoint)
    assert math.isnan(FairValueGap("10", 8.0, 1, 0).midpoint)
    assert FairValueGap(10, 8, 1, 0).midpoint == 9.0


def test_tag_sessions_parity_dst():
    for start in ("2026-03-07", "2026-10-31", "2026-11-01"):
        idx = pd.date_range(start, periods=600, freq="15min", tz="UTC")
        names, kzs = tag_sessions(idx)
        expect = [session_of(ts) for ts in idx]
        assert names == [e[0] for e in expect]
        assert kzs == [e[1] for e in expect]


def test_reader_snapshot_aliasing_still_isolated():
    rng = np.random.default_rng(7)
    n = 400
    close = 3700 + np.cumsum(rng.normal(0, 2, n))
    df = pd.DataFrame(
        {"open": close, "high": close + 1.0, "low": close - 1.0,
         "close": close},
        index=pd.date_range("2026-11-01", periods=n, freq="5min",
                            tz="UTC"))
    states = MarketReader().read(df)
    assert len(states) == n
    pools = [p for s in states for p in s.pools_above + s.pools_below]
    assert pools
    # earlier snapshots are copies: no shared pool objects
    ids = [id(p) for p in pools]
    assert len(ids) == len(set(ids))
