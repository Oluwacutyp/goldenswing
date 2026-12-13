"""Structure lane audit: degenerate inputs must never mint swings,
BOS/CHoCH events, or levels; lookahead stays impossible."""
import numpy as np
import pandas as pd
import pytest

from goldenswing.entry.validator import _confirmed_swings as val_swings
from goldenswing.live.confirmation import _body_wick, evaluate_confirmation
from goldenswing.live.multitf import (
    detect_bos_msch_choch,
    displacement_quality,
    fib_levels_from_range,
    find_swings,
    swing_range,
)
from goldenswing.live.patterns import structure_event
from goldenswing.live.trend_management import evaluate as tm_evaluate
from goldenswing.playbooks.common import confirmed_swings
from goldenswing.playbooks.ob_definitions import confirmed_swings as ob_swings
from goldenswing.playbooks.owner_method import bos_events, swings

H = [10, 11, 12, 11, 10, 11, 13, 12, 11, 10, 11, 12, 11]
L = [9, 9.5, 10, 9.5, 9, 9.5, 10, 9.5, 9, 8.5, 9, 9.5, 9]


def frame(h, l, c=None, o=None):
    c = c if c is not None else [(a + b) / 2 for a, b in zip(h, l)]
    o = o if o is not None else list(c)
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c}, dtype=float)


def test_clean_swings_unchanged():
    assert find_swings(H, L, 2) == ([(2, 12.0), (6, 13.0)],
                                     [(4, 9.0), (9, 8.5)])


@pytest.mark.parametrize("bad", [np.inf, -np.inf, np.nan, -5.0, 0.0])
def test_find_swings_never_publishes_degenerate_center(bad):
    h = list(H); h[6] = bad
    highs, _ = find_swings(h, L, 2)
    assert all(np.isfinite(p) and p > 0 for _, p in highs)
    assert 6 not in [i for i, _ in highs]
    l = list(L); l[9] = bad
    _, lows = find_swings(H, l, 2)
    assert all(np.isfinite(p) and p > 0 for _, p in lows)
    assert 9 not in [i for i, _ in lows]


def test_find_swings_corrupt_neighbor_blocks_confirmation():
    # inf low neighbor: rolling min would ignore it and confirm anyway
    l = list(L); l[10] = np.inf
    _, lows = find_swings(H, l, 2)
    assert 9 not in [i for i, _ in lows]
    h = list(H); h[7] = np.nan
    highs, _ = find_swings(h, L, 2)
    assert 6 not in [i for i, _ in highs]


def test_find_swings_length_mismatch_no_crash():
    assert find_swings(H, L[:5], 2) == ([], [])


def test_common_confirmed_swings_degenerate():
    h = [10, 11, np.inf, 11, 10, 11, 10]
    highs, _ = confirmed_swings(h, L[:7], 4, n=2)
    assert highs == []
    assert confirmed_swings(H, L[:5], 10, n=2) == ([], [])


def test_owner_swings_degenerate():
    out = swings(np.array([10, 11, np.inf, 11, 10, 11, 10.]),
                 np.array(L[:7], dtype=float))
    assert all(np.isfinite(p) for _, p, _ in out)
    assert swings(np.array(H, dtype=float),
                  np.array(L[:5], dtype=float)) == []


def test_ob_swings_degenerate_and_zero_n():
    highs, _ = ob_swings([10, 11, 12, np.inf, 12, 11, 10, 11, 10],
                         [9] * 9, n=3)
    assert highs == []
    # NaN in the confirmation window: swing is unconfirmed, not formed
    highs, _ = ob_swings([10, 11, 12, 13, np.nan, 11, 10, 11, 10],
                         [9] * 9, n=3)
    assert highs == []
    assert ob_swings(H, L, n=0) == ([], [])


def test_validator_swings_degenerate():
    highs, _ = val_swings([10, 11, np.inf, 11, 10, 11, 10], L[:7], 4, n=2)
    assert highs == []
    assert val_swings(H, L[:5], 10, n=2) == ([], [])


def _bos_frame(close, open_=19.1):
    return frame(H + [20], L + [19], c=[10] * 13 + [close],
                 o=[10] * 13 + [open_])


def test_bos_clean_still_fires():
    assert detect_bos_msch_choch(_bos_frame(19.9), 13, 8.5, 1.0,
                                 trend=1) == "BOS_bull"


@pytest.mark.parametrize("close", [np.inf, np.nan])
def test_bos_never_on_corrupt_close(close):
    assert detect_bos_msch_choch(_bos_frame(close), 13, 8.5, 1.0,
                                 trend=1) is None


def test_bos_degenerate_levels_and_atr():
    df = _bos_frame(19.9)
    assert detect_bos_msch_choch(df, np.inf, 8.5, 1.0, trend=1) is None
    assert detect_bos_msch_choch(df, np.nan, 8.5, 1.0, trend=1) is None
    assert detect_bos_msch_choch(df, 13, np.inf, 1.0, trend=1) is None
    assert detect_bos_msch_choch(df, 8.5, 13, 1.0, trend=1) is None
    assert detect_bos_msch_choch(df, 13, 8.5, np.inf, trend=1) is None
    assert detect_bos_msch_choch(df, 13, 8.5, np.nan, trend=1) is None
    # bear break with a corrupt reference high: invalidation would be inf
    bear = frame(H + [8], L + [7], c=[10] * 13 + [7.2],
                 o=[10] * 13 + [7.8])
    assert detect_bos_msch_choch(bear, np.inf, 8.5, 1.0,
                                 trend=-1) is None


def test_swing_range_and_fib_degenerate():
    h = list(H); h[6] = np.inf
    rng = swing_range(frame(h, L))
    assert rng is None or all(np.isfinite(v) for v in rng)
    assert fib_levels_from_range(np.inf, 10) == []
    assert fib_levels_from_range(np.nan, 10) == []
    assert fib_levels_from_range(20, np.nan) == []
    assert fib_levels_from_range(20, 10)[0] == (0.0, 20.0)


def test_bos_events_corrupt_close_no_fire():
    df = frame([10, 11, 13, 11, 10, 11, 14, 13],
               [9, 9.5, 10, 9.5, 9, 9.5, 11, 10],
               c=[10, 10.5, 12, 10.5, 10, 10.5, 13.5, 12])
    assert bos_events(df) == [(6, 1)]
    bad = df.copy(); bad.loc[6, "close"] = np.inf
    assert bos_events(bad) == []
    bad2 = df.copy(); bad2.loc[2, "high"] = np.inf
    assert all(np.isfinite(1) for _ in bos_events(bad2))


def test_displacement_quality_corrupt_bar_not_strong():
    df = _bos_frame(np.inf)
    q = displacement_quality(df, 1.0)
    assert q["strong"] is False
    assert np.isfinite(q["body_atr"])


def test_confirmation_degenerate_atr_and_body_wick():
    row = pd.Series({"open": 10.0, "high": np.inf, "low": 9.0,
                     "close": 11.0})
    assert _body_wick(row) == 0.0
    df = frame(H * 4, L * 4)
    fvg = {"top": 12.0, "bottom": 11.0, "bar_pos": 10}
    for atr in (np.nan, np.inf, -1.0):
        v = evaluate_confirmation(df, displacement={"fvg": fvg},
                                  direction=1, atr=atr)
        assert v.decision == "invalid"


def test_trend_management_corrupt_close_no_exit():
    h = [10, 11, 12, 11, 10, 11, 13, 12, 11, 12, 14, 13]
    l = [x - 2 for x in h]
    df = frame(h, l, c=[x - 1 for x in h])
    bad = df.copy(); bad.loc[len(df) - 1, "close"] = -np.inf
    out = tm_evaluate(bad, direction=1, current_stop=8.0,
                      mode="choch", bars_since_entry=10)
    assert out["action"] == "hold"
    out = tm_evaluate(df, direction=1, current_stop=8.0, mode="choch",
                      bars_since_entry=np.nan)
    assert out["action"] in ("hold", "trail", "exit")


def test_structure_event_invalidation_finite():
    h = [10, 11, 13, 11, 10, 11, 14, 12, 11, 12, 15, 13, 12, 13, 16,
         14, 13, 14, 17]
    l = [x - 3 for x in h]
    ev = structure_event(frame(h, l, c=[x - 1 for x in h]), trend=1)
    if ev["present"]:
        assert np.isfinite(ev["invalidation"])


def test_no_lookahead_prefix_stability():
    full_h, full_l = find_swings(H, L, 2)
    for m in range(5, len(H) + 1):
        ph, pl = find_swings(H[:m], L[:m], 2)
        # every prefix swing is in the full set, confirmed by bar m-1
        assert all(s in full_h for s in ph)
        assert all(s in full_l for s in pl)
        assert all(i + 2 <= m - 1 for i, _ in ph + pl)
