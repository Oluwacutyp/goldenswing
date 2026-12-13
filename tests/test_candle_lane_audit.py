"""Candle-taxonomy lane: degenerate bars fabricate no pattern,
one corrupt bar does not poison Heikin-Ashi forever."""
import numpy as np
import pandas as pd
import pytest

from goldenswing.charts.engine import heikin_ashi as chart_ha
from goldenswing.experiments.candles import engulfing, is_doji, pin_bar
from goldenswing.live.candle_taxonomy import detect_named_patterns, patterns_at
from goldenswing.playbooks.hierarchy import heikin_ashi as hier_ha

NAN, INF = float("nan"), float("inf")


def _p(o, h, l, c, atr=1.0, i=None):
    o, h, l, c = (np.array(x, float) for x in (o, h, l, c))
    return patterns_at(o, h, l, c, atr,
                       len(o) - 1 if i is None else i)


HAMMER = ([100.0] * 5, [101.0] * 4 + [100.2],
          [99.0] * 4 + [95.0], [100.5] * 4 + [100.1])


def test_clean_hammer_still_fires():
    assert _p(*HAMMER)  # control: clean geometry reads


@pytest.mark.parametrize("idx,val", [(1, INF), (1, NAN), (3, NAN),
                                     (0, 105.0), (3, 98.0)])
def test_corrupt_current_bar_no_pattern(idx, val):
    bars = [list(x) for x in HAMMER]
    bars[idx][-1] = val
    assert _p(*bars) == []


def test_negative_prices_no_pattern():
    bars = [[x - 200 for x in part] for part in HAMMER]
    assert _p(*bars) == []


def test_corrupt_prior_bar_no_engulfing():
    assert _p([100, 100], [101, 103], [99, 99], [NAN, 102.5]) == []
    o, h, l, c = (np.array(x, float) for x in
                  ([100, 100], [101, 103], [99, 99], [NAN, 102.5]))
    assert engulfing(o, h, l, c, 1) == 0


def test_geometry_seams_refuse_corrupt():
    o, h, l, c = (np.array(x, float) for x in
                  ([100.0], [INF], [99.0], [100.1]))
    assert pin_bar(o, h, l, c, 0) == 0
    assert is_doji(o, h, l, c, 1.0, 0) is False


def test_atr_inf_no_tweezer_fabrication():
    # Equal lows + decline + close up: tweezer only via tol;
    # inf ATR made tol infinite.
    o = [110, 108, 106, 104, 103]
    h = [111, 109, 107, 105, 104]
    l = [109, 107, 105, 100, 100.4]
    c = [108, 106, 104, 102, 103.5]
    names = [n for n, _ in _p(o, h, l, c, atr=INF)]
    assert "tweezer_bottom" not in names


def test_index_out_of_bounds_empty():
    assert _p(*HAMMER, i=99) == []
    assert _p(*HAMMER, i=-1) == []


def test_detect_degenerate_frames_empty():
    assert detect_named_patterns(pd.DataFrame({"open": [1, 2]})) == []
    bad = pd.DataFrame({"open": ["a", "b"], "high": [101, 103],
                        "low": [99, 99], "close": [99, 102.5]})
    assert detect_named_patterns(bad) == []
    good = pd.DataFrame({"open": [100, 100], "high": [101, 103],
                         "low": [99, 99], "close": [99, 102.5]})
    assert detect_named_patterns(good, window=0) == []
    assert detect_named_patterns(good, window=-3) == []


def _df(corrupt_at=2, val=NAN):
    df = pd.DataFrame({
        "open": [100., 101, 102, 103, 104],
        "high": [102., 103, 104, 105, 106],
        "low": [99., 100, 101, 102, 103],
        "close": [101., 102, 103, 104, 105]})
    df.loc[corrupt_at, "close"] = val
    return df


@pytest.mark.parametrize("val", [NAN, INF, -5.0])
def test_ha_recovers_after_corrupt_bar(val):
    ha_o, ha_h, ha_l, ha_c = hier_ha(_df(val=val))
    assert np.isnan([ha_o[2], ha_h[2], ha_l[2], ha_c[2]]).all()
    # Reseeded: bars after the corrupt one are finite again.
    assert np.isfinite([ha_o[3], ha_h[3], ha_l[3], ha_c[3],
                        ha_o[4], ha_c[4]]).all()
    chart = chart_ha(_df(val=val))
    assert chart.iloc[2].isna().all()
    assert np.isfinite(chart.iloc[3:].to_numpy()).all()


def test_ha_clean_parity():
    df = _df(corrupt_at=99) if False else pd.DataFrame({
        "open": [100., 101, 102], "high": [102., 103, 104],
        "low": [99., 100, 101], "close": [101., 102, 103]})
    ha_o, ha_h, ha_l, ha_c = hier_ha(df)
    assert ha_c == pytest.approx([100.5, 101.5, 102.5])
    assert ha_o == pytest.approx([100.5, 100.5, 101.0])
    assert (ha_h >= np.maximum(ha_o, ha_c)).all()
    assert (ha_l <= np.minimum(ha_o, ha_c)).all()


def test_ha_inverted_bar_is_absent_not_inverted():
    df = pd.DataFrame({"open": [100., 101], "high": [90., 103],
                       "low": [110., 100], "close": [95., 102]})
    ha_o, ha_h, ha_l, ha_c = hier_ha(df)
    assert np.isnan([ha_o[0], ha_h[0], ha_l[0], ha_c[0]]).all()
    assert np.isfinite([ha_o[1], ha_c[1]]).all()
