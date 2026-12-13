"""Volume-profile / POC / auction degenerate-input audit.

Corrupt volume or bars must read absent, never fabricate a
POC, an acceptance, or a confirmation.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.live import auction_value as av
from goldenswing.live import developing_value as dv
from goldenswing.live.volume import volume_bonus, volume_features
from goldenswing.live.volume_profile import near_level, volume_profile

NAN = float("nan")
INF = float("inf")


def _frame(n=20, vol=100.0):
    idx = pd.date_range("2026-12-01", periods=n, freq="h",
                        tz="UTC")
    base = np.linspace(2600, 2619, n)
    return pd.DataFrame(
        {"open": base, "high": base + 2, "low": base - 2,
         "close": base + 1, "volume": [vol] * n}, index=idx)


def _assert_absent(profile):
    assert profile["poc"] is None
    assert profile["vah"] is None and profile["val"] is None
    assert profile["high_vol_nodes"] == []
    assert profile["status"] != "ok"


@pytest.mark.parametrize("bad", [NAN, INF, -INF, -50.0])
def test_profile_corrupt_volume_is_absent(bad):
    f = _frame()
    f.loc[f.index[5], "volume"] = bad
    _assert_absent(volume_profile(f))
    assert dv.profile_histogram(f) is None
    assert dv.current_developing(f)["status"] != "ok"


@pytest.mark.parametrize("col,bad", [
    ("high", NAN), ("low", INF), ("high", -1.0)])
def test_profile_corrupt_prices_absent(col, bad):
    f = _frame()
    f.loc[f.index[5], col] = bad
    _assert_absent(volume_profile(f))


def test_profile_inverted_bar_absent():
    f = _frame()
    f.loc[f.index[5], ["high", "low"]] = [2605.0, 2610.0]
    _assert_absent(volume_profile(f))


@pytest.mark.parametrize("kw", [
    {"bins": 0}, {"bins": 2}, {"bins": NAN}, {"bins": 2.5},
    {"bins": "24"}, {"va_pct": NAN}, {"va_pct": 0},
    {"va_pct": -1}, {"va_pct": 2}, {"window": NAN},
    {"window": 2.5}, {"window": "5"}, {"window": 0},
    {"window": -3},
])
def test_profile_degenerate_params_never_raise_or_fabricate(kw):
    _assert_absent(volume_profile(_frame(), **kw))


def test_profile_non_frame_never_raises():
    _assert_absent(volume_profile([1] * 20))
    _assert_absent(volume_profile("nope"))


def test_developing_histogram_parity_narrow_bars():
    # One wide outlier bar + narrow bars between bin
    # centres: developing value must equal volume_profile
    # (the pinned construction parity), volume not dropped.
    idx = pd.date_range("2026-12-01", periods=20, freq="h",
                        tz="UTC")
    rows = [(2600.0, 2601.0)] * 19 + [(2000.0, 3200.0)]
    f = pd.DataFrame(
        {"open": [2600.0] * 20, "high": [r[1] for r in rows],
         "low": [r[0] for r in rows], "close": [2600.0] * 20,
         "volume": [100.0] * 20}, index=idx)
    vp = volume_profile(f)
    state = dv.current_developing(f)
    assert state["status"] == "ok"
    assert state["poc"] == pytest.approx(vp["poc"])
    assert state["vah"] == pytest.approx(vp["vah"])
    assert state["val"] == pytest.approx(vp["val"])
    hist = dv.profile_histogram(f)
    assert hist[1].sum() == pytest.approx(2000.0)


def test_value_area_and_nodes_degenerate():
    assert dv.value_area(np.array([]), np.array([]))["poc"] is None
    assert dv.value_area(
        np.array([1.0, 2.0]), np.array([NAN, 1.0]))["poc"] is None
    assert dv.value_area(
        np.array([1.0, 2.0]), np.array([-1.0, 1.0]))["poc"] is None
    assert dv.nodes(np.array([1.0, 2.0, 3.0]),
                    np.array([1.0, NAN, 1.0]),
                    np.array([0.0, 1.0, 2.0, 3.0])) == {
                        "hvns": [], "lvns": []}


def test_series_out_of_range_and_nat():
    series = dv.DevelopingSeries(_frame())
    assert series.at(99)["status"] == "no frame"
    assert series.at(-99)["status"] == "no frame"
    assert series.day_positions(99) == []
    idx = pd.DatetimeIndex([pd.NaT] * 12)
    f = pd.DataFrame({"high": [2.0] * 12, "low": [1.0] * 12,
                      "volume": [1.0] * 12}, index=idx)
    assert dv.DevelopingSeries(f).at(11)["poc"] is None


def test_migration_degenerate():
    assert dv._migration_word(NAN, 1.0) is None
    assert dv._migration_word(1.0, NAN) is None
    assert dv._migration_word(INF, 1.0) is None
    state = {"status": "ok", "poc": INF, "vah": 0.0,
             "bin_width": 1.0}
    assert dv.migrated_toward(
        state, {"poc": 0.0, "vah": 0.0}, 1) is False
    state = {"status": "ok", "poc": 0.0, "val": 0.0,
             "bin_width": -1.0}
    assert dv.migrated_toward(
        state, {"poc": 0.0, "val": 0.0}, 0) is False


def test_near_level_degenerate():
    assert near_level(100, [None, "x", NAN, INF],
                      tolerance=1) is False
    assert near_level(100, [9999], tolerance=INF) is False
    assert near_level(NAN, [100], tolerance=1) is False
    assert near_level(100, "100", tolerance=1) is False
    assert near_level(100, [100.5], tolerance=1) is True


_BASE = [2000, 2002, 1998, 2001, 1999, 2003, 1997, 2000,
         2002, 1998, 2000]


def _h1(closes, vols, ranges=None):
    bars, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        h, l = ranges[i] if ranges and i in ranges else (
            max(o, c) + 0.4, min(o, c) - 0.4)
        bars.append((o, h, l, c, vols[i]))
        prev = c
    return pd.DataFrame(
        bars, columns=["open", "high", "low", "close",
                       "volume"],
        index=pd.date_range("2026-01-05", periods=len(bars),
                            freq="1h"))


def test_auction_nan_close_never_accepts():
    h1 = _h1(_BASE + [2001, 2009, NAN],
             [100] * 11 + [100, 300, 300],
             ranges={12: (2010.0, 2001.5),
                     13: (2012.0, 2008.0)})
    seq = av.auction_sequence_at(av.PreparedAuction(h1), 13)
    assert seq is None or seq["phase"] != "accepted"
    assert seq is None or seq["outside_closes"] == 1


def test_auction_nan_volume_never_accepts():
    h1 = _h1(_BASE + [2001, 2009, 2011],
             [100] * 11 + [100, 300, 300],
             ranges={12: (2010.0, 2001.5),
                     13: (2012.0, 2008.0)})
    h1.loc[h1.index[13], "volume"] = NAN
    seq = av.auction_sequence_at(av.PreparedAuction(h1), 13)
    assert seq is None or seq["phase"] != "accepted"


def test_prepared_auction_missing_columns():
    prep = av.PreparedAuction(pd.DataFrame({"close": [1.0]}))
    assert prep.atr(0) is None
    assert av.auction_sequence_at(prep, 0) is None
    assert av.lvn_crossing_at(prep, 0, 1.0, 2.0) is None


def test_body_dominated_corrupt():
    assert av.body_dominated(100, 90, 110, 110, 1) is False
    assert av.body_dominated(NAN, 110, 90, 110, 1) is False
    assert av.body_dominated(100, 111, 99, 110, 0) is False
    assert av.body_dominated(100, 111, 99, 110, 1) is True


def test_volume_features_degenerate():
    f = _frame().drop(columns=["close"])
    out = volume_features(f)  # ratio stands, VWAP absent
    assert out["status"] == "ok"
    assert out["vwap"] is None and out["obv"] is None
    f = _frame()
    f.loc[f.index[-1], "volume"] = NAN
    out = volume_features(f)  # last bar corrupt: no stale read
    assert out["volume_ratio"] is None
    assert out["status"] == "no_volume"
    f = _frame()
    f["volume"] = [-100.0] * 19 + [100.0]
    assert volume_features(f)["volume_ratio"] is None
    f = _frame()
    f.loc[f.index[-1], "close"] = NAN
    out = volume_features(f)
    assert out["vwap"] is None and out["obv"] is None
    assert volume_features(_frame(), window=NAN)["status"] \
        == "no_volume"
    assert volume_features(_frame(), window=-1)["status"] \
        == "no_volume"
    f = _frame()
    f["real_volume"] = [0.0] * 19 + [NAN]
    out = volume_features(f)
    assert out["real_volume_available"] is False


def test_volume_bonus_degenerate():
    assert volume_bonus({"volume_ratio": NAN}) == (0.0, "")
    assert volume_bonus({"volume_ratio": INF}) == (0.0, "")
    assert volume_bonus({"volume_ratio": "2"}) == (0.0, "")
    assert volume_bonus({"volume_ratio": -1.0}) == (0.0, "")
    assert volume_bonus("nope") == (0.0, "")
