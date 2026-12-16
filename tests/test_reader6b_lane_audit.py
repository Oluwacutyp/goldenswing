"""Reader round6 slice B (POC / zones).

Probe-confirmed on base e9efb39, composed live shapes:

- A re-delivered bar broke duplicate-delivery invariance in
  the SECONDARY reads: developing migration compared the
  replacement bar against its own first copy ("steady"
  fabricated), and the auction resolution window aged by
  frame positions, so a duplicate of a later bar expired a
  probe one real bar early.  Features volume/SD counted a
  re-delivered bar twice (RVOL diluted, SD touch minted)
  and read a reversed frame positionally.
- Developing/auction state dicts were cache-aliased: a
  caller mutating a returned state rewrote every later read.
- An epsilon range (span ~1 ulp at 4000) profiled "ok"
  with duplicate bin centres, bin_width 0 and an HVN;
  value_area/nodes labelled negative/duplicate centres.
- Homoglyph/unknown zone side ("suppоrt", "junk") read as
  resistance geometry and entered the cache/clusters as a
  MAJOR; junk tf likewise.  A lying StructuralZone subclass
  crashed ZoneCache.swap, and a frozen snapshot zone's
  .key / score_zone crashed on the immutable guard.
- Evil int/float subclasses (raising __int__/__float__)
  crashed entry points; near_level/migrated_toward raised
  on lying iterables/dicts, and migrated_toward accepted a
  cross-day reference.
- PreparedAuction read a reversed frame's ATR from future
  bars and formed a probe on a geometrically impossible
  bar (open outside its range).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.features import supply_demand as sd
from goldenswing.features import volume as fvol
from goldenswing.features.config import FeatureConfig
from goldenswing.live import auction_value as av
from goldenswing.live import developing_value as dv
from goldenswing.live.volume_profile import near_level, volume_profile
from goldenswing.live.zones import (
    StructuralZone,
    ZoneCache,
    ZoneStore,
    active_zones,
    find_clusters,
    major_zones,
    score_zone,
)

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


def _probe():
    return _h1(_BASE + [2001, 2009], [100] * 11 + [100, 300],
               ranges={12: (2010.0, 2001.5)})


def _zone(**kw):
    base = {"tf": "D1", "side": "support", "level": 4000.0,
            "top": 4010.0, "bottom": 3990.0, "atr": 20.0,
            "status": "active", "tier": "MAJOR", "score": 80.0}
    base.update(kw)
    return StructuralZone(**base)


# -------------------------------------- duplicate-delivery invariance

def test_duplicate_migration_and_expiry_invariance():
    probe = _probe()
    clean = dv.DevelopingSeries(probe).at(12)
    dup = pd.concat([probe, probe.iloc[[12]]])
    state = dv.DevelopingSeries(dup).at(13)
    assert state["migration"] == clean["migration"]
    assert state["prev"] == clean["prev"]
    # Every bar re-delivered: identical developing read.
    dupall = pd.concat([probe.iloc[[i, i]]
                        for i in range(len(probe))])
    state = dv.DevelopingSeries(dupall).at(len(dupall) - 1)
    for key in ("poc", "vah", "val", "migration", "prev"):
        assert state[key] == clean[key]
    # A duplicate of a LATER bar must not age the probe:
    # clean is still probing at its 3rd outside close.
    ext = _h1(_BASE + [2001, 2009, 2009, 2009],
              [100] * 11 + [100, 10, 10, 10],
              ranges={12: (2010.0, 2001.5), 13: (2010.0, 2008.0),
                      14: (2010.0, 2008.0)})
    assert av.auction_sequence_at(
        av.PreparedAuction(ext), 14)["phase"] == "probing"
    dupext = pd.concat([ext.iloc[:14], ext.iloc[[13]],
                        ext.iloc[14:]])
    seq = av.auction_sequence_at(av.PreparedAuction(dupext), 15)
    assert seq["phase"] == "probing"
    assert seq["outside_closes"] == 3


def test_state_dicts_not_cache_aliased():
    ds = dv.DevelopingSeries(_probe())
    state = ds.at(12)
    poc, hvns = state["poc"], list(state["hvns"])
    state["poc"] = 9999.0
    state["hvns"].append(1.0)
    state["lvns"].append({"price": 1.0})
    again = ds.at(12)
    assert again["poc"] == poc and again["hvns"] == hvns
    assert again["lvns"] == []
    prep = av.PreparedAuction(_probe())
    seq = av.auction_sequence_at(prep, 12)
    seq["value"]["poc"] = 9999.0
    seq["ref"]["vah"] = 9999.0
    seq2 = av.auction_sequence_at(prep, 12)
    assert seq2["value"]["poc"] == poc
    assert seq2["ref"]["vah"] != 9999.0
    assert prep.value_at(12)["poc"] == poc


# -------------------------------------- epsilon / degenerate histogram

def test_epsilon_range_is_flat_not_a_profile():
    n = 20
    lo = np.full(n, 4000.0)
    hi = lo.copy()
    hi[0] = 4000.0 + 2 ** -40  # ~2 ulp: bins indistinguishable
    frame = pd.DataFrame(
        {"high": hi, "low": lo, "volume": 100.0},
        index=pd.date_range("2026-01-05", periods=n, freq="1h"))
    out = volume_profile(frame)
    assert out["poc"] is None and out["status"] != "ok"
    state = dv.DevelopingSeries(frame).at(n - 1)
    assert state["status"] != "ok" and state["poc"] is None
    assert state["hvns"] == []
    # Honest range still profiles.
    assert volume_profile(_probe())["status"] == "ok"


def test_value_area_nodes_reject_impossible_centres():
    assert dv.value_area(np.array([-10.0, -9.0, -8.0]),
                         np.array([1.0, 5.0, 1.0]))["poc"] is None
    assert dv.value_area(np.array([10.0, 10.0, 10.0]),
                         np.array([1.0, 5.0, 1.0]))["poc"] is None
    out = dv.nodes(np.array([-10.0, -9.0, -8.0]),
                   np.array([10.0, 1.0, 10.0]),
                   np.array([-11.0, -9.5, -8.5, -7.0]))
    assert out == {"hvns": [], "lvns": []}
    # Honest histogram still reads.
    assert dv.value_area(np.array([9.0, 10.0, 11.0]),
                         np.array([1.0, 5.0, 1.0]))["poc"] == 10.0


# -------------------------------------- zone identity / frozen cache

def test_unknown_side_tf_never_a_zone():
    for kw in ({"side": "supp\u043ert"}, {"side": "Support"},
               {"side": "junk"}, {"tf": "junk"},
               {"tf": "D\u0031".replace("1", "\u0456")}):
        z = _zone(**kw)
        assert active_zones([z]) == []
        assert major_zones([z]) == []
        assert score_zone(z, [], age_d1=1.0) == (0.0, "noise")
        cache = ZoneCache()
        cache.swap([z], [], "t")
        assert cache.stats()["n_zones"] == 0
    assert find_clusters([_zone(side="junk"),
                          _zone(side="junk", level=4005.0)]) == []
    # Unknown side has no proximal/distal edge, not the
    # resistance edge by default.
    assert _zone(side="junk").proximal == 0.0
    assert _zone(side="junk").distal == 0.0
    assert _zone().proximal == 4010.0


def test_frozen_snapshot_zone_usable_and_lying_subclass():
    cache = ZoneCache()
    cache.swap([_zone(swing_ts="2026-01-01")], [], "t")
    _, zones = cache.nearby(4000.0, 20.0)
    assert zones[0].key == ("D1", "support",
                            "2026-01-01T00:00:00")
    score, _tier = score_zone(zones[0], [], age_d1=1.0)
    assert score > 0

    class Lying(StructuralZone):
        @property
        def level(self):
            return 4000.0

        @level.setter
        def level(self, v):
            pass

    z = Lying(tf="D1", side="support", level=4000.0, top=4010.0,
              bottom=3990.0, atr=20.0, status="active",
              tier="MAJOR", score=80.0)
    cache2 = ZoneCache()
    cache2.swap([z], [], "t")  # never crashes the tick path
    assert cache2.stats()["n_zones"] == 0
    assert active_zones([z]) == []
    assert score_zone(z, [], age_d1=1.0) == (0.0, "noise")

    def gen():
        yield _zone()
        raise RuntimeError("boom")

    cache3 = ZoneCache()
    cache3.swap(gen(), [], "t")
    assert cache3.stats()["n_zones"] == 0
    assert active_zones(gen()) == []
    assert find_clusters(gen()) == []


def test_bulk_insert_junk_identity_skipped(tmp_path):
    store = ZoneStore(str(tmp_path / "z.db"))
    assert store.bulk_insert([_zone(side="junk", tf="junk")]) == 0
    assert store.bulk_insert(
        [_zone(swing_ts=["2026-01-01"])]) == 0
    assert store.bulk_insert(
        [_zone(status="junk", swing_ts="2026-01-02")]) == 0
    assert store.bulk_insert(
        [_zone(displacement_atr="x", swing_ts="2026-01-03")]) == 0
    assert store.bulk_insert(
        [_zone(swing_ts="2026-01-04")]) == 1
    assert len(store.active_zones()) == 1


# -------------------------------------- evil numerics / lying inputs

class _EvilInt(int):
    def __int__(self):
        raise RuntimeError("boom")

    def __index__(self):
        raise RuntimeError("boom")


class _EvilFloat(float):
    def __float__(self):
        raise RuntimeError("boom")


def test_evil_numerics_never_raise():
    probe = _probe()
    assert volume_profile(probe, bins=_EvilInt(24))["poc"] is None
    assert volume_profile(
        probe, window=_EvilInt(20))["poc"] is None
    assert volume_profile(
        probe, va_pct=_EvilFloat(0.7))["poc"] is None
    assert dv.DevelopingSeries(probe).at(
        _EvilInt(12))["poc"] is None
    assert dv.DevelopingSeries(probe).day_positions(
        _EvilInt(12)) == []
    assert av.body_dominated(100, 111, 99, 110, _EvilInt(1)) is False
    assert av.auction_sequence_at(
        av.PreparedAuction(probe), _EvilInt(12)) is None
    assert near_level(_EvilFloat(4000.0), [4001.0],
                      tolerance=5) is False

    def gen():
        yield 9999.0
        raise RuntimeError("boom")

    assert near_level(4000.0, gen(), tolerance=5) is False
    state = {"status": "ok", "bin_width": 1.0, "poc": 10.0,
             "vah": 11.0, "day_key": "2026-01-06"}
    ref = {"status": "ok", "poc": 0.0, "vah": 0.0,
           "day_key": "2026-01-05"}
    # Cross-day reference is not migration evidence.
    assert dv.migrated_toward(state, ref, 1) is False
    assert dv.migrated_toward(state, {**ref,
                                      "day_key": "2026-01-06"},
                              1) is True
    assert dv.migrated_toward(state, ref, _EvilInt(1)) is False

    class EvilDict(dict):
        def get(self, k, d=None):
            raise RuntimeError("boom")

    assert dv.migrated_toward(
        EvilDict(state), {**ref, "day_key": "2026-01-06"},
        1) is True


# -------------------------------------- auction geometry / clock

def test_auction_impossible_bar_and_reversed_atr():
    probe = _probe()
    bad = probe.copy()
    bad.iloc[12, 0] = 99999.0  # open outside its range
    assert av.auction_sequence_at(
        av.PreparedAuction(bad), 12) is None
    bad = probe.copy()
    bad.iloc[12, 0] = -5.0
    assert av.auction_sequence_at(
        av.PreparedAuction(bad), 12) is None
    assert av.PreparedAuction(probe).atr(12) is not None
    rev = av.PreparedAuction(probe.iloc[::-1])
    assert rev.atr(0) is None and rev.atr(12) is None
    assert av.auction_sequence_at(rev, 12) is None


# -------------------------------------- features dup / reversed

def test_features_volume_duplicate_and_reversed():
    idx = pd.date_range("2026-01-05", periods=30, freq="1h")
    frame = pd.DataFrame(
        {"open": 4000.0, "high": 4001.0, "low": 3999.0,
         "close": 4000.0, "volume": 100.0}, index=idx)
    frame.iloc[-1, 4] = 1000.0
    clean_rvol, clean_vwap, _ = fvol.volume_arrays(
        frame, FeatureConfig())
    dup = pd.concat([frame, frame.iloc[[-1]]])
    rvol, vwap, available = fvol.volume_arrays(
        dup, FeatureConfig())
    assert available
    assert rvol[-1] == clean_rvol[-1]
    assert vwap[-1] == clean_vwap[-1]
    assert not np.isfinite(rvol[-2])  # superseded copy absent
    out = fvol.compute(frame.iloc[::-1], None, FeatureConfig())
    assert not any(s.climax for s in out)
    rvol, vwap, available = fvol.volume_arrays(
        frame.iloc[::-1], FeatureConfig())
    assert not available and not np.isfinite(rvol).any()


def test_features_sd_duplicate_and_reversed():
    closes = [110, 108, 106, 104, 102, 100.2, 100.1, 100.3,
              105, 106, 107, 108]
    bars, prev = [], closes[0]
    for c in closes:
        bars.append((prev, max(prev, c) + 0.2,
                     min(prev, c) - 0.2, c, 100.0))
        prev = c
    df = pd.DataFrame(
        bars, columns=["open", "high", "low", "close", "volume"],
        index=pd.date_range("2026-01-05", periods=len(bars),
                            freq="1h"))

    class _S:
        atr = 2.0

    clean = sd.compute(df, [_S()] * len(df), FeatureConfig())
    assert len(clean[-1].active) == 1
    assert clean[-1].active[0].touches == 0
    # Re-delivered departure bar mints no touch.
    dup = pd.concat([df, df.iloc[[8]]])
    # (appended copy is out of order; use in-place duplicate)
    dup = pd.concat([df.iloc[:9], df.iloc[[8]], df.iloc[9:]])
    out = sd.compute(dup, [_S()] * len(dup), FeatureConfig())
    assert len(out[-1].active) == 1
    assert out[-1].active[0].touches == 0
    rev = sd.compute(df.iloc[::-1], [_S()] * len(df),
                     FeatureConfig())
    assert all(s.active == () for s in rev)


# -------------------------------------- composed session rehearsal

def test_composed_session_duplicate_invariance():
    # Realistic day: value builds, probe, acceptance on the
    # second outside close with migration; duplicating every
    # bar (feed re-delivery storm) changes nothing.
    closes = _BASE + [2001, 2009, 2010]
    vols = [100] * 11 + [100, 400, 400]
    frame = _h1(closes, vols,
                ranges={12: (2010.0, 2001.5),
                        13: (2011.0, 2008.0)})
    clean_state = dv.DevelopingSeries(frame).at(13)
    clean_seq = av.auction_sequence_at(
        av.PreparedAuction(frame), 13)
    assert clean_seq["phase"] == "accepted"
    assert clean_seq["outside_closes"] == 2
    dup = pd.concat([frame.iloc[[i, i]]
                     for i in range(len(frame))])
    state = dv.DevelopingSeries(dup).at(len(dup) - 1)
    for key in ("poc", "vah", "val", "bars", "migration"):
        assert state[key] == clean_state[key]
    vp = volume_profile(dup)
    assert vp["poc"] == clean_state["poc"]
    seq = av.auction_sequence_at(av.PreparedAuction(dup),
                                 len(dup) - 1)
    assert seq["phase"] == "accepted"
    assert seq["outside_closes"] == 2
