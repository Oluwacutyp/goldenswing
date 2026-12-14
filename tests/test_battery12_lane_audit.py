"""Battery12: play3 wrapper broke exit_mode playbooks roster-wide.

The fixed (self, ctx) candidates wrapper dropped exit_mode/cost
kwargs (154 reds); body validation ValueErrors were swallowed as
no-signal.  Absent tick spread read as corrupt 0.0 in QM routes.
"""
import pandas as pd
import pytest

from goldenswing.confluence import ConfluenceConfig, cost_gate_ok
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.inversion import InversionPlaybook
from goldenswing.playbooks.session_range import SessionOpeningBreakoutPlaybook


def _ctx():
    idx = pd.date_range("2026-01-01", periods=30, freq="h",
                        tz="UTC")
    df = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5,
         "close": 100.0, "volume": 1000.0}, index=idx)
    return EngineContext(df=df, states=[], years=1.0,
                         instrument="XAUUSD")


def test_candidates_kwargs_forwarded_and_validated():
    pb = SessionOpeningBreakoutPlaybook()
    assert isinstance(pb.candidates(_ctx(), cost=0.24), list)
    with pytest.raises(ValueError):
        pb.candidates(_ctx(), cost=float("nan"))
    with pytest.raises(TypeError):
        pb.candidates(_ctx(), no_such_kwarg=1)


def test_candidates_junk_ctx_absent():
    assert InversionPlaybook().candidates(None) == []
    assert InversionPlaybook().candidates("junk") == []


def test_cost_gate_absent_spread_estimates_zero_corrupt():
    class Sig:
        direction = 1
        invalidation = 99.0
        targets = (102.0,)
    ok_none, _ = cost_gate_ok(Sig(), 100.0, ConfluenceConfig(),
                         spread_px=None)
    ok_zero, reason = cost_gate_ok(Sig(), 100.0, ConfluenceConfig(),
                          spread_px=0.0)
    assert ok_none is True
    assert ok_zero is False and "corrupt-spread" in reason
