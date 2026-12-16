"""perf14 audit: snapshot materialization isolation (reader6:
validated plain objects, no _copy_* helpers), _pos_num/midpoint
fast paths, tag_sessions zone-conversion reuse — all
parity-pinned against the generic/junk verdicts they replaced."""
import math

import numpy as np
import pandas as pd

from goldenswing.features.aoc import _pos_num
from goldenswing.reader.reader import MarketReader
from goldenswing.reader.session_timeframes import session_of, tag_sessions
from goldenswing.reader.state import FairValueGap, FlipLevel, LiquidityPool, OrderBlock


def _snap(**over):
    kw = {"t": 20, "ts": pd.Timestamp("2026-01-01", tz="UTC"),
          "close": 3700.0, "atr": 2.0, "trend": "up",
          "swing_highs": [], "swing_lows": [], "pools": [],
          "fvgs": [], "obs": [], "last_event": None,
          "last_sweep": None, "atr_pct": 50.0, "momentum": 0.0,
          "body": 0.0, "bull_disp": 0.0, "bear_disp": 0.0,
          "session": "london", "killzone": True,
          "sess_hi": 3710.0, "sess_lo": 3690.0,
          "high": np.full(25, 3710.0), "low": np.full(25, 3690.0)}
    kw.update(over)
    return MarketReader()._snapshot(**kw)


def test_snapshot_materializes_equal_independent_plain_objects():
    # reader6 replaced the perf14 _copy_* typed copies: the
    # snapshot materializes validated PLAIN objects from the
    # exact validated values, so history cannot be rewritten
    # by mutating the live structures afterwards.
    pool = LiquidityPool(3710.0, "bsl", 3, 10, None, None)
    fvg = FairValueGap(3710.0, 3700.0, 1, 12, None)
    ob = OrderBlock(3710.0, 3690.0, -1, 9, 7, None)
    flip = FlipLevel(3680.0, 8, 1, 5, True)
    snap = _snap(pools=[pool], fvgs=[fvg], obs=[ob], flips=[flip])
    for orig, materialized in ((pool, snap.pools_above[0]),
                               (fvg, snap.active_fvgs[0]),
                               (ob, snap.active_obs[0]),
                               (flip, snap.active_flips[0])):
        assert materialized == orig
        assert materialized is not orig
        assert type(materialized) is type(orig)
    # Later live mutation (sweep/mitigation/reprice) never
    # rewrites the snapshot.
    pool.swept_at = 99
    pool.price = 1.0
    fvg.mitigated_at = 99
    ob.top = 1.0
    flip.active = False
    flip.price = 1.0
    assert snap.pools_above[0].swept_at is None
    assert snap.pools_above[0].price == 3710.0
    assert snap.active_fvgs[0].mitigated_at is None
    assert snap.active_obs[0].top == 3710.0
    assert snap.active_flips[0].active is True
    assert snap.active_flips[0].price == 3680.0
    # A subclass does NOT survive materialization: the plain
    # validated type stands (a lying subclass never reaches
    # consumers) — the opposite of the old _copy_* pin.
    class SubPool(LiquidityPool):
        pass
    sub = SubPool(3690.0, "ssl", 1, 0)
    snap = _snap(pools=[sub])
    assert type(snap.pools_below[0]) is LiquidityPool
    assert snap.pools_below[0].price == 3690.0
    # Swept/mitigated/inactive structures are absent, not copied.
    snap = _snap(
        pools=[LiquidityPool(3710.0, "bsl", 3, 10, swept_at=15)],
        fvgs=[FairValueGap(3710.0, 3700.0, 1, 12, mitigated_at=15)],
        obs=[OrderBlock(3710.0, 3690.0, -1, 9, 7, mitigated_at=15)],
        flips=[FlipLevel(3680.0, 8, 1, 5, False)])
    assert snap.pools_above == [] and snap.active_fvgs == []
    assert snap.active_obs == [] and snap.active_flips == []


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
