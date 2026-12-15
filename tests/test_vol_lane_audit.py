"""Vol-family lane audit: degenerate inputs + lookahead.

Corrupt bar = absent, never evidence; a timestamped
situation snapshot never corroborates bars long before it
existed; index cursors do not die on sliding frames.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from test_vol_expansion import _ACCEPT, _BASE, _COIL, _TRIGGER, _frame

from goldenswing.live import vol_expansion as ve
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.vol_expansion import (
    VolExpansionEscapePlaybook,
    VolFailedExpansionPlaybook,
)

NAN = float("nan")
INF = float("inf")
SNAP = {"situation_id": "s", "per_tf": {
    "H4": {"volatility": {"atr_state": "contracting"}}}}


def _pb(cls=VolExpansionEscapePlaybook, snap=SNAP):
    pb = cls()
    pb.set_formation_tf("H1")
    pb.set_situation(snap)
    return pb


def test_clean_escape_still_fires():
    df = _frame(_BASE + _COIL + [_TRIGGER, _ACCEPT])
    sigs = _pb().live_signal([], len(df) - 1, df)
    assert len(sigs) == 1 and sigs[0].direction == 1


@pytest.mark.parametrize("bar", [
    (2009.0, INF, 2008.6, 2009.8),      # inf high
    (2009.0, 2008.0, 2011.0, 2009.8),   # inverted
    (NAN, 2010.4, 2008.6, 2009.8),      # NaN open
    (2009.0, 2010.4, -5.0, 2009.8),     # negative low
])
def test_corrupt_acceptance_bar_mints_nothing(bar):
    df = _frame(_BASE + _COIL + [_TRIGGER, bar])
    assert _pb().live_signal([], len(df) - 1, df) == []


@pytest.mark.parametrize("bar", [
    (2000.4, 1999.0, 2010.0, 2009.0),   # inverted trigger
    (2000.4, INF, 1999.8, 2009.0),
    (2000.4, 2009.6, NAN, 2009.0),
])
def test_corrupt_trigger_bar_mints_nothing(bar):
    df = _frame(_BASE + _COIL + [bar, _ACCEPT])
    assert _pb().live_signal([], len(df) - 1, df) == []


def test_corrupt_rejection_bar_mints_nothing():
    df = _frame(_BASE + _COIL + [_TRIGGER,
                                 (2008.0, 1998.0, 2009.0, 1999.8)])
    pb = _pb(VolFailedExpansionPlaybook)
    assert pb.live_signal([], len(df) - 1, df) == []


def test_pending_state_never_journals_inf_coil():
    bars = _BASE + _COIL
    bars[-1] = (2000.0, INF, 1999.0, 2000.0)
    assert _pb().pending_state(_frame(bars)) is None


def test_prepared_frame_degenerate_is_absent_not_crash():
    for frame in (None, pd.DataFrame(), _frame(_BASE).drop(
            columns=["close"])):
        prep = ve.PreparedFrame(frame)
        assert ve.sequence_at(prep, 10) is None
        assert prep.squeeze(10) is False
        assert prep.atr(10) is None
    # Numeric strings are junk types, never coerced prices
    # (reader4 features/common: string/bool columns are
    # corrupt reads) — absent, never a crash, never evidence.
    prep = ve.PreparedFrame(_frame(_BASE).astype(str))
    assert prep.atr(79) is None
    assert prep.squeeze(79) is False
    assert ve.sequence_at(prep, 79) is None


def test_corrupt_bars_never_squeeze_or_atr():
    bars = [(2000.0, 2001.0, 1999.0, 2000.2)] * 40
    for bad in [(NAN,) * 4, (2000.0, INF, 1999.0, 2000.0),
                (-2000.0, -1999.0, -2001.0, -2000.0),
                (2000.0, 1999.0, 2001.0, 2000.0), (0.0,) * 4]:
        prep = ve.PreparedFrame(_frame(bars + [bad] * 40))
        assert prep.squeeze(79) is False
        assert prep.atr(79) is None
        assert prep.atr_ratio(79) is None
        assert ve.coil_ending_at(prep, 79) is None


def test_index_and_direction_degenerate():
    prep = ve.PreparedFrame(_frame(_BASE + _COIL))
    for j in (-1, 999, 10.5, True, "5", None):
        assert ve.sequence_at(prep, j) is None
        assert prep.body_dominated(j, 1) is False
        assert np.isnan(prep.bw_percentile(j))
    for d in (0, 2, -5, NAN, True, "1"):
        assert prep.body_dominated(10, d) is False


def test_unsorted_or_duplicate_clock_is_absent():
    df = _frame(_BASE + _COIL + [_TRIGGER, _ACCEPT])
    for bad in (df.iloc[::-1], pd.concat([df, df.iloc[[-1]]])):
        prep = ve.PreparedFrame(bad)
        assert prep.clock_ok is False
        assert ve.sequence_at(prep, len(bad) - 1) is None
        assert _pb().pending_state(bad) is None


def test_geometry_degenerate_returns_none():
    prep = ve.PreparedFrame(_frame(_BASE + _COIL))
    coil = {"high": 2001.0, "low": 1999.0, "mid": 2000.0,
            "width": 2.0, "atr": NAN}
    seq = {"coil": coil, "direction": 0, "event_bar": 10,
           "extreme": INF}
    assert ve.escape_geometry(prep, seq) is None
    assert ve.failed_geometry(prep, seq) is None
    assert ve.escape_geometry(prep, None) is None
    assert ve.failed_geometry(prep, {"coil": coil}) is None


def test_snapshot_lookahead_blocked():
    """A snapshot created long after the acceptance bar
    cannot corroborate it; the same snapshot stamped at
    the bar can."""
    df = _frame(_BASE + _COIL + [_TRIGGER, _ACCEPT]
                + _BASE[:40])
    future = dict(SNAP, created_at=str(df.index[-1]))
    assert _pb(snap=future).live_signal(
        [], len(df) - 1, df) == []
    event = len(_BASE) + len(_COIL) + 1
    contemporaneous = dict(
        SNAP, created_at=str(df.index[event]))
    sigs = _pb(snap=contemporaneous).live_signal(
        [], len(df) - 1, df)
    assert len(sigs) == 1


def test_corroboration_degenerate_snapshot_total():
    df = _frame(_BASE + _COIL)
    for snap in ("x", {"per_tf": "x"},
                 {"per_tf": {"H4": "x"}},
                 {"per_tf": {"H4": {"volatility": "x"}}},
                 {"per_tf": {1: {"volatility": {
                     "atr_state": "contracting"}}}}):
        pb = _pb(snap=snap)
        assert pb._corroboration(df, len(df) - 1) is None


def test_setters_and_state_total():
    pb = _pb()
    pb.set_formation_tf("D1")
    assert pb._tf == "H1"
    pb.set_formation_tf(123)
    assert pb._tf == "H1"
    pb.set_formation_tf("M15")
    assert pb._tf == "M15"
    for state in ({"processed": INF}, {"processed": "x"},
                  None, "x", {"processed": True}):
        pb.import_state(state)
        assert pb._processed == -1
    df = _frame(_BASE + _COIL)
    for t in ("5", 10.5, True, -1, 9999):
        assert pb.live_signal([], t, df) == []


def test_candidates_degenerate():
    pb = _pb()
    ctx = EngineContext(df=_frame(_BASE + _COIL), states=[],
                        years=1.0, instrument="XAUUSD")
    assert pb.candidates(ctx, exit_mode="junk") == []
    ctx.df = None
    assert pb.candidates(ctx) == []


def test_sliding_frame_cursor_survives():
    """Index cursor pinned at cap-1 must not kill later
    bars: the timestamp cursor scans the new bar."""
    df = _frame(_BASE + _COIL + [_TRIGGER, _ACCEPT])
    pb = _pb()
    assert len(pb.live_signal([], len(df) - 1, df)) == 1
    # Slide: drop the first bar, append a fresh acceptance-
    # shaped bar; t is again len-1.
    slid = pd.concat([df.iloc[1:],
                      _frame([_ACCEPT]).set_index(
                          df.index[-1:] + pd.Timedelta(hours=1))])
    sigs = pb.live_signal([], len(slid) - 1, slid)
    assert isinstance(sigs, list)  # scanned, not cursor-dead
    assert pb._processed_ts == str(slid.index[-1])
