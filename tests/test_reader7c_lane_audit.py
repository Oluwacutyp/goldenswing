"""Reader round7 slice C: structure organs degenerate audit.

Fresh shapes beyond rounds 1-6: lying DataFrame/list subclasses
(stored vs claimed), duplicate-stamp ambiguity, forged position
vectors overflowing int64, TOCTOU flipping swing attributes,
equality-lying mode/tie params, claim-only ``__index__`` counts,
lying numeric elements in object arrays, mutated/forged-restore
score state, and junk containers crashing instead of refusing.
Forged input mints no swing/BOS/level/feature; honest structure
detection still works end to end.
"""
import numpy as np
import pandas as pd
import pytest

from goldenswing.charts.structure import (
    SwingPoint,
    detect_breaks,
    detect_fvgs,
    detect_liquidity,
    expected_path,
    label_swings,
    measure_workspace,
    session_levels,
    swing_points,
)
from goldenswing.forecast.structure import (
    ChopScore,
    StructureScore,
    build_structure_features,
    chop_member,
    structure_member,
)
from goldenswing.smc_reference.structure import detect_structure


def _frame(rows, start="2026-12-11 15:00"):
    idx = pd.date_range(start, periods=len(rows), freq="h", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                        index=idx, dtype=float)


_FLAT = [(100.0, 101.0, 99.0, 100.0)] * 7
_SWING = ([(100.0, 101.0, 99.0, 100.0)] * 3
          + [(100.0, 105.0, 99.0, 104.0)]
          + [(100.0, 101.0, 99.0, 100.0)] * 3)


class _LyingFrame(pd.DataFrame):
    """Stored bars are flat; sort_index claims a swing frame."""

    @property
    def _constructor(self):
        return _LyingFrame

    def sort_index(self, *a, **k):
        return _frame(_SWING)


def test_charts_lying_frame_subclass_reads_stored_bars():
    assert swing_points(_LyingFrame(_frame(_FLAT))) == []
    assert measure_workspace(_LyingFrame(_frame(_FLAT)))["swings"] == []


def test_charts_duplicate_stamp_is_ambiguous_absent():
    idx = pd.date_range("2026-12-11 15:00", periods=10, freq="h",
                        tz="UTC").append(
        pd.date_range("2026-12-14 15:00", periods=10, freq="h",
                      tz="UTC"))
    df = pd.DataFrame([(100.0, 101.0, 99.0, 100.0)] * 20,
                      columns=["open", "high", "low", "close"],
                      index=idx)
    forged = pd.DataFrame([(500.0, 900.0, 499.0, 500.0)] * 20,
                          columns=df.columns,
                          index=[df.index[3]] * 20)
    for cat in (pd.concat([df, forged]), pd.concat([forged, df])):
        levels = session_levels(cat)
        assert levels and all(lv["high"] == 101.0 for lv in levels)
        assert swing_points(cat) == []


def test_charts_forged_positions_overflow_mints_no_fvg():
    rows = [(100.0, 101.0, 99.0, 100.0)] * 2 + [(np.nan,) * 4] + [
        (110.0, 111.0, 109.0, 110.0)] * 2
    df = _frame(rows)
    assert detect_fvgs(df) == []
    # Wrapped int64 diffs all read positive and the span across
    # the corrupt bar wraps to exactly 2: a fabricated FVG.
    df.attrs["gs_positions"] = np.array(
        [0, 2 ** 62, -(2 ** 62) - 1, 2, 3], dtype=np.int64)
    assert detect_fvgs(df) == []


def test_label_swings_flipping_attributes_read_once():
    class FlipTS(SwingPoint):
        @property
        def ts(self):
            self._n = getattr(self, "_n", 0) + 1
            return (pd.Timestamp("2026-01-01", tz="UTC")
                    if self._n == 1
                    else pd.Timestamp("2030-06-06", tz="UTC"))

    f = object.__new__(FlipTS)
    object.__setattr__(f, "index", 3)
    object.__setattr__(f, "price", 100.0)
    object.__setattr__(f, "kind", "high")
    out = label_swings([f])
    assert out[0]["ts"].startswith("2026-01-01")

    class FlipKind(SwingPoint):
        @property
        def kind(self):
            self._n = getattr(self, "_n", 0) + 1
            return "high" if self._n == 1 else "low"

    g = object.__new__(FlipKind)
    object.__setattr__(g, "index", 3)
    object.__setattr__(g, "price", 100.0)
    object.__setattr__(g, "ts", pd.Timestamp("2026-01-01", tz="UTC"))
    assert label_swings([g])[0]["kind"] == "high"


def test_expected_path_lying_date_claim_refused():
    idx = pd.date_range("2026-12-11 15:00", periods=10, freq="h",
                        tz="UTC").append(
        pd.date_range("2026-12-14 15:00", periods=10, freq="h",
                      tz="UTC"))
    df = pd.DataFrame([(100.0, 101.0, 99.0, 100.0)] * 20,
                      columns=["open", "high", "low", "close"],
                      index=idx)
    levels = session_levels(df)
    assert expected_path(df, levels) is not None

    class EqAll:
        def __eq__(self, other):
            return True

        def __hash__(self):
            return 1

    forged = dict(levels[-1], date=EqAll())
    assert expected_path(df, [forged]) is None


# ------------------------------------------------------------ smc
_H = np.array([100, 101, 105, 101, 100, 107, 100], float)
_LO = _H - 3
_CL = np.array([100, 100, 104, 100, 100, 106, 100], float)


class _EqAll:
    def __eq__(self, other):
        return True

    def __hash__(self):
        return 1


def test_smc_lying_mode_and_tie_params_refused():
    assert detect_structure(_H, _LO, _CL, 2).bos_bullish[5]
    for kwargs in ({"break_mode": _EqAll()}, {"tie": _EqAll()}):
        with pytest.raises(ValueError):
            detect_structure(_H, _LO, _CL, 2, **kwargs)

    class StrSub(str):
        pass

    with pytest.raises(ValueError):
        detect_structure(_H, _LO, _CL, 2, break_mode=StrSub("close"))


def test_smc_claim_only_counts_refused():
    class ClaimIndex:
        def __index__(self):
            return 2

    class LyingInt(int):
        def __index__(self):
            return 2

    with pytest.raises(ValueError):
        detect_structure(_H, _LO, _CL, ClaimIndex())
    with pytest.raises(ValueError):
        detect_structure(_H, _LO, _CL, LyingInt(5))
    with pytest.raises(ValueError):
        detect_structure(_H, _LO, _CL, 2, confirm_lag=ClaimIndex())
    # An honest numpy count still works.
    assert detect_structure(_H, _LO, _CL,
                            np.int64(2)).bos_bullish[5]


def test_smc_lying_containers_read_stored_values():
    class LyingList(list):
        def __iter__(self):
            return iter([100, 101, 105, 101, 100, 107, 100])

        def __len__(self):
            return 7

    flat_close = LyingList([100.0] * 7)
    # Stored close never breaks; the claimed iteration does.
    res = detect_structure(_H, _LO, flat_close, 2)
    assert not res.bos_bullish.any()

    class LyingMask(list):
        def __iter__(self):
            return iter([True] * 7)

        def __len__(self):
            return 7

    res = detect_structure(
        _H, _LO, _CL, 2, swing_high=LyingMask([False] * 7),
        swing_low=np.zeros(7, bool))
    assert not res.swing_high.any()
    assert not res.bos_bullish.any()

    class LyingArray(np.ndarray):
        def __new__(cls, stored, claimed):
            obj = np.asarray(stored, dtype=float).view(cls)
            obj._claimed = np.asarray(claimed, dtype=float)
            return obj

        def __array__(self, dtype=None, copy=None):
            return np.asarray(self._claimed, dtype=dtype)

    res = detect_structure(
        _H, _LO, LyingArray([100.0] * 7, _CL), 2)
    assert not res.bos_bullish.any()


def test_smc_lying_numeric_elements_read_stored_values():
    class LyingFloat(float):
        def __float__(self):
            return 106.0

    class LyingInt(int):
        def __float__(self):
            return 106.0

    for claim in (LyingFloat(100.0), LyingInt(100)):
        close = np.array([100, 100, 104, 100, 100, 100, 100],
                         dtype=object)
        close[5] = claim  # stored 100, claims a 106 break
        res = detect_structure(_H, _LO, close, 2)
        assert not res.bos_bullish.any()


# -------------------------------------------------------- forecast
def test_forecast_score_mutated_or_forged_state_refused():
    score = StructureScore("dn", [0, 1, 2])
    assert score.predict_proba([[0.9, 0.9, 0.9]])[0, 1] == 0.9
    score.indices = [-1]  # wraps to the last column
    with pytest.raises(ValueError):
        score.predict_proba([[0.1, 0.2, 0.9]])
    score = StructureScore("dn", [0])
    score.direction = "sideways"  # silently read as "up"
    with pytest.raises(ValueError):
        score.predict_proba([[0.9]])
    forged = object.__new__(StructureScore)  # restore with no state
    with pytest.raises(ValueError):
        forged.predict_proba([[0.9]])
    chop = ChopScore("dn", [0, 1])
    chop.indices = [-1, -2]
    with pytest.raises(ValueError):
        chop.predict_proba([[0.1, 0.9]])


def test_forecast_member_junk_direction_is_absent():
    names = ["swing_range_pos_120", "swing_range_pos_240",
             "swing_range_pos_480"]
    assert structure_member("dn", names) is not None
    assert structure_member("sideways", names) is None
    assert chop_member("sideways", names) is None


def _h1(rows=None):
    idx = pd.date_range("2026-01-01", periods=600, freq="h",
                        tz="UTC")
    data = np.tile([100.0, 101.0, 99.0, 100.0], (600, 1)) \
        if rows is None else rows
    return pd.DataFrame(data, columns=["open", "high", "low",
                                       "close"], index=idx)


def test_forecast_build_junk_and_nonclock_refused():
    for junk in (None, [1, 2], "frame", 42):
        with pytest.raises(ValueError):
            build_structure_features(junk)
    ranged = _h1()
    ranged.index = pd.RangeIndex(600)
    with pytest.raises(ValueError):
        build_structure_features(ranged)
    stringy = _h1()
    stringy.index = [f"s{i:04d}" for i in range(600)]
    with pytest.raises(ValueError):
        build_structure_features(stringy)


def test_forecast_lying_frame_subclass_reads_stored_bars():
    class LyingH1(pd.DataFrame):
        @property
        def _constructor(self):
            return LyingH1

        def sort_index(self, *a, **k):
            rows = np.tile([100.0, 101.0, 99.0, 100.0], (600, 1))
            rows[-1] = [109.0, 110.0, 108.0, 109.0]
            return _h1(rows)

    out = build_structure_features(LyingH1(_h1()))
    assert out["swing_range_pos_120"].iloc[-1] == 0.5


def test_composed_honest_structure_and_forged_cannot_mint():
    # Charts: swing high, sweep wick, then a closing break.
    rows = ([(100.0, 101.0, 99.0, 100.0)] * 3
            + [(100.0, 105.0, 99.0, 104.0)]
            + [(100.0, 101.0, 99.0, 100.0)] * 2
            + [(104.0, 106.0, 103.0, 104.0)]   # sweep above 105
            + [(105.0, 107.0, 104.0, 106.0)]   # close breaks 105
            + [(100.0, 101.0, 99.0, 100.0)])
    df = _frame(rows)
    swings = swing_points(df)
    assert [(s.index, s.price, s.kind) for s in swings] == [
        (3, 105.0, "high")]
    sweeps = detect_liquidity(df, swings)
    assert [(e["bar"], e["side"]) for e in sweeps] == [(6, "above")]
    breaks = detect_breaks(df, swings)
    assert [(e["kind"], e["bar"]) for e in breaks] == [
        ("break", 7), ("failed_break", 8)]
    forged = [SwingPoint(3, df.index[3], 900.0, "high")]
    assert detect_breaks(df, forged) == []
    assert detect_liquidity(df, forged) == []

    # SMC: bullish BOS, then bearish CHOCH through the swing low.
    high = np.array([100, 101, 105, 101, 100, 107, 106, 105,
                     104, 103, 102], float)
    low = np.array([98, 99, 103, 99, 97, 105, 104, 103, 102,
                    101, 90], float)
    close = np.array([100, 100, 104, 100, 100, 106, 105, 104,
                      103, 102, 95], float)
    res = detect_structure(high, low, close, 2)
    assert res.bos_bullish[5] and res.bos_level[5] == 105.0
    assert res.choch_bearish[10] and res.trend[10] == -1

    # Forecast: honest member scores and feature build.
    score = structure_member(
        "dn", ["swing_range_pos_120", "swing_range_pos_240",
               "swing_range_pos_480"])
    assert score.predict_proba([[0.9, 0.9, 0.9]])[0, 1] == 0.9
    out = build_structure_features(_h1())
    assert out["swing_range_pos_480"].iloc[-1] == 0.5
