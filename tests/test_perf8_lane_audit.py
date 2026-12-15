"""Perf8 audit: mm2 first-event scans, dol/inducement windows,
zones prepared bisect — vs original loops verbatim."""
import numpy as np
import pandas as pd

from goldenswing.live.zones import StructuralZone, _finite, _prepared_others, score_zone
from goldenswing.playbooks.market_maker import Pool
from goldenswing.playbooks.sequence_composition import _first_event


def test_first_event_matches_scan():
    rng = np.random.default_rng(8)
    for _ in range(200):
        mask = rng.random(50) < 0.1
        start, stop = sorted(rng.integers(0, 60, 2))
        expect = next((i for i in range(start, min(stop, 50))
                       if mask[i]), None) \
            if start < 50 else None
        # _first_event slices mask[start:stop] like range bounds
        got = _first_event(mask, int(start), int(stop))
        if stop <= 50:
            assert got == expect


def test_finite_fast_path_verdicts():
    # Reader4: bool/string are junk types, never coerced —
    # True is not a 1.0 level and "1.5" is not a price.
    for x, want in [(1.5, True), (3, True), (float("nan"), False),
                    (float("inf"), False), ("1.5", False),
                    ("x", False), (None, False), (True, False)]:
        assert _finite(x) is want


def _zone(level, tf="H1", atr=10.0, status="active"):
    return StructuralZone(tf=tf, side="support", level=level,
                          top=level + 5, bottom=level - 5,
                          status=status, swing_ts=pd.Timestamp(
                              "2026-12-01", tz="UTC"),
                          atr=atr)


def test_prepared_bisect_matches_full_scan():
    rng = np.random.default_rng(3)
    others = [_zone(float(rng.uniform(4000, 4600)),
                    tf=rng.choice(["H1", "H4", "D1"]),
                    atr=float(rng.uniform(1, 40)))
              for _ in range(300)]
    others.append(_zone(float("nan")))
    others.append(_zone(4300.0, status="broken"))
    prepared = _prepared_others(others)
    assert prepared.levels == sorted(prepared.levels)
    for level in (4050.0, 4300.0, 4550.0):
        z1, z2 = _zone(level), _zone(level)
        s_prepared = score_zone(z1, others, age_d1=2.0,
                                _prepared=prepared)
        s_scan = score_zone(z2, others, age_d1=2.0)
        assert s_prepared == s_scan
        assert (z1.confluence, z1.liquidity) == \
            (z2.confluence, z2.liquidity)


def test_mm2_junk_pools_no_crash():
    # junk pool shapes (side 0, NaN/inf level, far avail) ride
    # the vectorized scans without raising
    from goldenswing.playbooks.market_maker import build_context
    from goldenswing.playbooks.registered_earners import _norm
    from goldenswing.playbooks.sequence_composition import mm2_triggers
    idx = pd.date_range("2026-12-01", periods=400, freq="15min",
                        tz="UTC")
    base = 4300 + np.cumsum(np.random.default_rng(1).normal(0, 2, 400))
    df = pd.DataFrame({"open": base, "high": base + 1,
                       "low": base - 1, "close": base + 0.5,
                       "tick_volume": 100.0}, index=idx)
    m15 = _norm(df)
    ctx = build_context(m15, m15, m15, m15)
    pools = [Pool(level=float("nan"), side=1, avail=0, kind="j"),
             Pool(level=4300.0, side=0, avail=300, kind="j"),
             Pool(level=float("inf"), side=-1, avail=300, kind="j"),
             Pool(level=4300.0, side=1, avail=10 ** 9, kind="j")]
    out, funnel = mm2_triggers(m15, ctx, pools)
    assert funnel["pool"] == 4
    assert isinstance(out, list)
