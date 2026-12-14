"""Playbooks degenerate audit: corrupt frames never crash a
registered playbook and never fabricate a candidate."""
import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks.base import EngineContext


def _frame(kind, n=300):
    idx = pd.date_range("2026-12-01", periods=n, freq="15min",
                        tz="UTC")
    base = 3700 + np.cumsum(np.sin(np.arange(n) / 7.0) * 2)
    df = pd.DataFrame(
        {"open": base, "high": base + 3, "low": base - 3,
         "close": base + 1, "tick_volume": 100.0}, index=idx)
    if kind == "nan_all":
        return df.assign(open=np.nan, high=np.nan, low=np.nan,
                         close=np.nan)
    if kind == "inf":
        return df.assign(close=np.inf, high=np.inf)
    if kind == "bool":
        return df.assign(close=True, open=False)
    if kind == "str":
        return df.assign(close="3700", open="x")
    if kind == "unsorted":
        return df.iloc[::-1]
    if kind == "dup":
        out = df.copy()
        out.index = [idx[0]] * n
        return out
    if kind == "tiny":
        return df.iloc[:2]
    if kind == "empty":
        return df.iloc[:0]
    if kind == "flat":
        return df.assign(open=3700., high=3700., low=3700.,
                         close=3700.)
    if kind == "neg":
        return df.assign(open=-5., high=-1., low=-9., close=-5.)
    if kind == "zero":
        return df.assign(open=0., high=0., low=0., close=0.)
    if kind == "mixed_nan":
        out = df.copy()
        out.iloc[::3] = np.nan
        return out
    if kind == "nat_idx":
        out = df.copy()
        out.index = pd.DatetimeIndex([pd.NaT] * n)
        return out
    if kind == "range_idx":
        return df.reset_index(drop=True)
    if kind == "missing_cols":
        return df[["close"]]
    if kind == "huge":
        return df.assign(open=1e308, high=1e308, low=1e308,
                         close=1e308)
    raise ValueError(kind)


KINDS = ["nan_all", "inf", "bool", "str", "unsorted", "dup",
         "tiny", "empty", "flat", "neg", "zero", "mixed_nan",
         "nat_idx", "range_idx", "missing_cols", "huge"]


@pytest.mark.parametrize("kind", KINDS)
def test_registered_playbooks_degenerate_frames(kind):
    frame = _frame(kind)
    for spec in PLAYBOOK_REGISTRY:
        pb = spec.playbook_class()
        if hasattr(pb, "set_frames"):
            try:
                pb.set_frames(frame, frame, frame, frame,
                              m15_df=frame, m1_df=frame)
            except TypeError:
                try:
                    pb.set_frames(frame, frame, frame)
                except TypeError:
                    pb.set_frames()
        if hasattr(pb, "set_situation"):
            pb.set_situation(None)
        cands = pb.candidates(EngineContext(
            df=frame, states=[], years=0.0, instrument="XAUUSD"))
        assert cands == [], (spec.name, kind, len(cands))


def test_engine_context_degenerate_df_reads_empty():
    frame = _frame("str")
    ctx = EngineContext(df=frame, states=[], years=0.0)
    assert len(ctx.df) == 0
    frame = _frame("missing_cols")
    ctx = EngineContext(df=frame, states=[], years=0.0)
    assert len(ctx.df) == 0
