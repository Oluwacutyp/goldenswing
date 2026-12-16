"""Reader round5 slice B (POC / volume profile / zones).

Probe-confirmed on base ee8b289, composed live shapes:

- A re-delivered (duplicate-timestamp) probe bar counted as a
  SECOND outside close: auction acceptance on one real close,
  and the developing VAH inflated past volume_profile's own
  keep-last dedup — the pinned parity contract broken by the
  feed's most ordinary accident.
- volume_features read a reversed frame's OLDEST bar as the
  last (surge fabricated), double-counted duplicate bars, and
  coerced string/bool volume/close/real_volume columns into
  evidence every sibling module treats as corrupt.
- PreparedAuction coerced string prices into a finite ATR.
- ZoneCache.nearby crashed on Decimal/huge-int price (tick
  path), swap/active/clusters/score crashed on junk entries,
  include_statuses="active" substring-matched statuses.
- Degenerate params crashed (va_pct=10**400 OverflowError,
  developing_state(5), body_dominated huge ints, volume_bonus
  huge ratio) or coerced (va_pct="0.7", near_level strings,
  migrated_toward direction=1.0 / bin_width="1").
- nodes() accepted unsorted centres and labelled shelves on
  the wrong side of the LVN.
- features supply/demand + volume crashed on short states /
  garbage index / mutated config, and a negative mutated
  climax threshold made every bar a climax.
"""
from __future__ import annotations

import math
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from goldenswing.features import supply_demand as sd
from goldenswing.features import volume as fvol
from goldenswing.features.config import FeatureConfig
from goldenswing.live import auction_value as av
from goldenswing.live import developing_value as dv
from goldenswing.live.volume import volume_bonus, volume_features
from goldenswing.live.volume_profile import near_level, volume_profile
from goldenswing.live.zones import (
    StructuralZone,
    ZoneCache,
    active_zones,
    fib_flip_zone_dict,
    find_clusters,
    major_zones,
    score_zone,
)

NAN = float("nan")
INF = float("inf")
HUGE = 10 ** 400

_BASE = [2000, 2002, 1998, 2001, 1999, 2003, 1997, 2000,
         2002, 1998, 2000]


def _h1(closes, vols, ranges=None):
    bars, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        if ranges and i in ranges:
            h, l = ranges[i]
            h, l = max(h, c), min(l, c)
            o = min(max(o, l), h)
        else:
            h, l = max(o, c) + 0.4, min(o, c) - 0.4
        bars.append((o, h, l, c, vols[i]))
        prev = c
    return pd.DataFrame(
        bars, columns=["open", "high", "low", "close", "volume"],
        index=pd.date_range("2026-01-05", periods=len(bars),
                            freq="1h"))


def _probe_frame():
    return _h1(_BASE + [2001, 2009], [100] * 11 + [100, 300],
               ranges={12: (2010.0, 2001.5)})


# ------------------------------------------ duplicate re-delivery

def test_duplicate_probe_bar_never_accepts():
    h1 = _probe_frame()
    dup = pd.concat([h1, h1.iloc[[12]]])  # same bar re-delivered
    seq = av.auction_sequence_at(av.PreparedAuction(dup), 13)
    assert seq is not None
    assert seq["phase"] == "probing"
    assert seq["outside_closes"] == 1
    # Developing state at the duplicate equals the clean state
    # and volume_profile's keep-last read (parity contract).
    state = dv.DevelopingSeries(dup).at(13)
    clean = dv.DevelopingSeries(h1).at(12)
    vp = volume_profile(dup)
    assert state["bars"] == clean["bars"] == 13
    assert av.PreparedAuction(dup).atr(13) == \
        av.PreparedAuction(h1).atr(12)
    for key in ("poc", "vah", "val"):
        assert state[key] == clean[key] == vp[key]


def test_duplicate_revised_bar_keep_last_everywhere():
    h1 = _probe_frame()
    rev = h1.iloc[[12]].copy()
    rev.iloc[0] = (2001.0, 2002.0, 2000.0, 2001.0, 100.0)
    dup = pd.concat([h1, rev])  # correction: close back inside
    # Keep-last: the probe never happened on the revised bar.
    seq = av.auction_sequence_at(av.PreparedAuction(dup), 13)
    assert seq is None or seq["phase"] == "probing"
    assert seq is None or seq["outside_closes"] == 1
    state = dv.DevelopingSeries(dup).at(13)
    assert state["bars"] == 13
    assert state["poc"] == volume_profile(dup)["poc"]
    # Prefix causality: the read AT the first copy (before the
    # correction exists in the prefix) is the clean read.
    assert dv.DevelopingSeries(dup).at(12)["poc"] == \
        dv.DevelopingSeries(h1).at(12)["poc"]
    assert dv.DevelopingSeries(dup).day_positions(13) == \
        list(range(12)) + [13]


def test_volume_features_ordered_deduped():
    idx = pd.date_range("2026-01-05", periods=30, freq="1h",
                        tz="UTC")
    f = pd.DataFrame({"close": 4000.0, "volume": 100.0},
                     index=idx)
    f.iloc[0, 1] = 10000.0  # oldest bar heavy, last bar normal
    assert volume_features(f)["volume_ratio"] == pytest.approx(1.0)
    # Reversed delivery: last positional is the oldest bar —
    # must not fabricate a surge.
    assert volume_features(f.iloc[::-1])["volume_ratio"] == \
        pytest.approx(1.0)
    # Duplicate last bar counts once (keep-last).
    dup = pd.concat([f, f.iloc[[-1]]])
    assert volume_features(dup)["volume_ratio"] == \
        pytest.approx(1.0)
    # NaT clock: no honest order, absent.
    bad = f.copy()
    bad.index = pd.DatetimeIndex([pd.NaT] + list(idx[1:]))
    assert volume_features(bad)["status"] == "no_volume"


# ------------------------------------------ corrupt column types

def test_volume_features_string_bool_columns_absent():
    idx = pd.date_range("2026-01-05", periods=30, freq="1h",
                        tz="UTC")
    f = pd.DataFrame({"close": 4000.0, "volume": 100.0},
                     index=idx)
    g = f.copy()
    g["volume"] = ["100"] * 29 + ["1000"]
    assert volume_features(g)["status"] == "no_volume"
    g = f.copy()
    g["volume"] = [True] * 30
    assert volume_features(g)["status"] == "no_volume"
    g = f.copy()
    g["close"] = ["4000"] * 30
    out = volume_features(g)  # ratio stands, VWAP absent
    assert out["status"] == "ok" and out["vwap"] is None
    g = f.copy()
    g["real_volume"] = ["5"] * 30
    out = volume_features(g)
    assert out["real_volume_available"] is False
    assert out["real_volume"] is None


def test_prepared_auction_string_bool_prices_absent():
    h1 = _probe_frame()
    for col in ("open", "high", "low", "close"):
        g = h1.copy()
        g[col] = [str(v) for v in h1[col]]
        prep = av.PreparedAuction(g)
        assert prep.atr(12) is None
        assert av.auction_sequence_at(prep, 12) is None
    g = h1.copy()
    for col in ("open", "high", "low", "close"):
        g[col] = [True] * len(g)
    assert av.PreparedAuction(g).atr(12) is None


# ------------------------------------------ degenerate params

def test_profile_params_strict_never_raise():
    f = _probe_frame()
    for kw in ({"va_pct": "0.7"}, {"va_pct": Decimal("0.7")},
               {"va_pct": HUGE}, {"va_pct": True}):
        out = volume_profile(f, **kw)
        assert out["poc"] is None and out["status"] != "ok"
    assert volume_profile(f, va_pct=0.7)["status"] == "ok"


def test_near_level_strict_numerics():
    assert near_level("4000", [4001.0], tolerance=5) is False
    assert near_level(4000.0, ["4001"], tolerance=5) is False
    assert near_level(4000.0, [4001.0], tolerance="5") is False
    assert near_level(HUGE, [4001.0], tolerance=5) is False
    assert near_level(4000.0, [HUGE], tolerance=5) is False
    assert near_level(4000.0, [4001.0], tolerance=5) is True


def test_developing_degenerate_entry_points():
    assert dv.developing_state(5, 0)["status"] == "no frame"
    assert dv.developing_state(object(), 0)["poc"] is None
    assert dv.value_area(np.array([1.0, 2.0]),
                         np.array([1.0, 1.0]),
                         va_pct="0.7")["poc"] is None
    assert dv.value_area(np.array([1.0, 2.0]),
                         np.array([1.0, 1.0]),
                         va_pct=HUGE)["poc"] is None
    # Unsorted centres: shelves would label on the wrong side.
    out = dv.nodes(np.array([3.0, 1.0, 2.0]),
                   np.array([10.0, 1.0, 10.0]),
                   np.array([0.0, 1.0, 2.0, 3.0]))
    assert out == {"hvns": [], "lvns": []}
    state = {"status": "ok", "bin_width": 1.0, "poc": 10.0,
             "vah": 11.0}
    ref = {"status": "ok", "poc": 0.0, "vah": 0.0}
    assert dv.migrated_toward(state, ref, 1) is True
    assert dv.migrated_toward(state, ref, 1.0) is False
    assert dv.migrated_toward(
        {**state, "bin_width": "1"}, ref, 1) is False
    assert dv.migrated_toward(
        {**state, "poc": HUGE, "vah": HUGE}, ref, 1) is False


def test_auction_degenerate_entry_points():
    assert av.body_dominated(HUGE, HUGE, 1, HUGE, 1) is False
    assert av.body_dominated("100", 101, 99, 100.9, 1) is False
    assert av.body_dominated(100, 111, 99, 110, 1.0) is False
    assert av.body_dominated(100, 111, 99, 110, 1) is True
    assert av.auction_sequence_at(object(), 0) is None
    assert av.lvn_crossing_at(object(), 0, 1.0, 2.0) is None
    prep = av.PreparedAuction(_probe_frame())
    assert av.lvn_crossing_at(prep, 12, True, 2009.0) is None
    assert av.lvn_crossing_at(prep, 12, HUGE, 2009.0) is None
    assert volume_bonus({"volume_ratio": HUGE}) == (0.0, "")
    assert volume_bonus({"volume_ratio": Decimal(2)}) == (0.0, "")


# ------------------------------------------ zones cache / lists

def _zone(**kw):
    base = {"tf": "D1", "side": "support", "level": 4000.0,
            "top": 4010.0, "bottom": 3990.0, "atr": 20.0,
            "status": "active", "tier": "MAJOR", "score": 80.0}
    base.update(kw)
    return StructuralZone(**base)


def test_cache_nearby_degenerate_numerics():
    cache = ZoneCache()
    cache.swap([_zone()], [], "t1")
    for price, atr, radius in (
            (Decimal(4000), 20.0, 2.0), (4000.0, Decimal(20), 2.0),
            (HUGE, 20.0, 2.0), (4000.0, HUGE, 2.0),
            (4000.0, 1e308, 1e308)):
        _, zones = cache.nearby(price, atr, radius_atr=radius)
        assert zones == []
        _, zones = cache.major_nearby(price, atr,
                                      radius_atr=radius)
        assert zones == []
    _, zones = cache.nearby(4000.0, 20.0)
    assert len(zones) == 1


def test_cache_swap_and_lists_skip_junk():
    cache = ZoneCache()
    cache.swap(None, None, "t0")
    assert cache.stats()["n_zones"] == 0
    cache.swap([None, "junk", _zone()], [object(), None], "t1")
    assert cache.stats()["n_zones"] == 1
    assert cache.stats()["last_outcomes"] == ""
    assert active_zones(None) == []
    assert [z.level for z in active_zones([None, _zone()])] == \
        [4000.0]
    assert major_zones(None) == []
    assert find_clusters(None) == []
    assert find_clusters([None, _zone(), _zone(level=4005.0)])
    # A bare string is one status, never a substring test.
    act = _zone(status="act")
    assert find_clusters([act, _zone(level=4005.0, status="act")],
                         include_statuses="active") == []
    assert find_clusters([_zone(), _zone(level=4005.0)],
                         include_statuses=None) == []
    score, _ = score_zone(_zone(), [None, "junk"], age_d1=1.0)
    assert math.isfinite(score)
    score, tier = score_zone(
        _zone(level=HUGE, top=HUGE, bottom=1.0), [], age_d1=1.0)
    assert (score, tier) == (0.0, "noise")
    score, _ = score_zone(_zone(touches=HUGE), [], age_d1=1.0)
    assert math.isfinite(score)


def test_fib_flip_ordered_deduped():
    idx = pd.date_range("2026-09-14", periods=60, freq="1h")
    closes = np.empty(60)
    tri = [4200.0, 4250.0, 4300.0, 4250.0]
    for i in range(30):
        closes[i] = tri[i % 4]
    closes[30:45] = np.linspace(4255.0, 4290.0, 15)
    closes[45:] = np.linspace(4288.0, 4262.0, 15)
    frame = pd.DataFrame(
        {"open": closes - 0.5, "high": closes + 1.0,
         "low": closes - 1.0, "close": closes,
         "volume": np.full(60, 100.0)}, index=idx)
    zone = fib_flip_zone_dict(frame, direction=1, tf="H1")
    assert zone is not None
    # Reversed delivery reads the same flip, not history as now.
    rev = fib_flip_zone_dict(frame.iloc[::-1], direction=1,
                             tf="H1")
    assert rev is not None and rev["level"] == zone["level"]
    assert rev["touches"] == zone["touches"]
    # Duplicate bars do not double-count touches.
    dup = pd.concat([frame, frame.iloc[[-1]]])
    assert fib_flip_zone_dict(dup, direction=1,
                              tf="H1")["touches"] == \
        zone["touches"]
    assert fib_flip_zone_dict(frame, direction=1.0,
                              tf="H1") is None
    bad = frame.copy()
    bad.index = pd.DatetimeIndex([pd.NaT] + list(idx[1:]))
    assert fib_flip_zone_dict(bad, direction=1, tf="H1") is None


# ------------------------------------------ features zones/volume

def test_supply_demand_degenerate_inputs():
    df = pd.DataFrame(
        {"open": [100.0] * 5, "high": [101.0] * 5,
         "low": [99.0] * 5, "close": [100.0] * 5,
         "volume": [10.0] * 5})
    out = sd.compute(df, [], FeatureConfig())
    assert len(out) == 5
    assert all(s.nearest_supply is None and s.active == ()
               for s in out)
    assert sd.compute(None, [], FeatureConfig()) == []
    assert len(sd.compute(df, [object()] * 5, None)) == 5
    cfg = FeatureConfig()
    cfg.sd_pre_bars = -5  # mutated past __post_init__: lookahead
    cfg.sd_depart_body_atr = -1.0
    out = sd.compute(df, [object()] * 5, cfg)
    assert all(s.active == () for s in out)


def test_features_volume_degenerate_inputs():
    df = pd.DataFrame(
        {"open": [100.0] * 5, "high": [101.0] * 5,
         "low": [99.0] * 5, "close": [100.0] * 5,
         "volume": [10.0] * 5},
        index=["a", "b", "c", "d", "e"])
    rvol, vwap, _available = fvol.volume_arrays(
        df, FeatureConfig())
    assert len(rvol) == len(vwap) == 5
    dated = df.set_index(pd.date_range("2026-01-05", periods=5,
                                       freq="1h"))
    cfg = FeatureConfig()
    cfg.vol_window = "20"
    rvol, _, _ = fvol.volume_arrays(dated, cfg)
    assert np.isfinite(rvol).all()
    cfg = FeatureConfig()
    cfg.vol_climax_rvol = -1.0  # mutated: every bar a climax
    out = fvol.compute(dated, None, cfg)
    assert not any(s.climax for s in out)
    assert fvol.compute(None, None, FeatureConfig()) == []
