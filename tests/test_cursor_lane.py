"""Cursor/dedupe systemic lane: index identities die on capped
sliding frames.  A position's horizon must count closes, not
frame positions; the signal-gap and trigger identity must ride
timestamps."""
import pandas as pd

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.manager import ExitStepper
from goldenswing.execution.tick_manager import TickManager


def _request(bar_index=999):
    return OrderRequest(symbol="XAUUSD", direction=1, volume=1.0,
                        stop_loss=1990.0, entry_ref=2000.0,
                        targets=[2030.0], atr=10.0,
                        bar_index=bar_index, alert_id="T1")


def test_tick_horizon_counts_closes_on_capped_frame():
    """Frame capped at 1000 bars: bar_index pinned at 999 forever.
    The time stop must still fire after `horizon` closes."""
    mgr = TickManager(exits=ExitConfig(horizon=5))
    mgr.open(ticket=101, request=_request(), fill_price=2000.0,
             entry_bar=999)
    for _ in range(4):
        assert mgr.on_bar_close(101, 999) == []
    actions = mgr.on_bar_close(101, 999)
    assert [a.kind for a in actions] == ["timeout"]


def test_stepper_horizon_counts_bars_on_capped_frame():
    stepper = ExitStepper(exits=ExitConfig(horizon=3))
    pos = stepper.open(ticket=101, request=_request(),
                       fill_price=2000.0, entry_bar=999)
    bar = {"open": 2000.0, "high": 2001.0, "low": 1999.0,
           "close": 2000.0}
    assert stepper.step(pos, bar, 999) == []
    assert stepper.step(pos, bar, 999) == []
    events = stepper.step(pos, bar, 999)
    assert [(e.kind, e.reason) for e in events] == [
        ("close", "timeout")]


def test_signal_gap_rides_timestamps():
    from goldenswing.execution.mt5_runner import _signal_gap_suppressed
    last = pd.Timestamp("2026-12-11 10:00", tz="UTC")
    # Same bar re-evaluated: suppressed.
    assert _signal_gap_suppressed(last, last, "M15", 4)
    # 3 M15 bars later: still inside a 4-bar gap.
    assert _signal_gap_suppressed(
        last, last + pd.Timedelta(minutes=45), "M15", 4)
    # 4 bars later: new event, not suppressed — regardless of
    # where the capped frame positions them.
    assert not _signal_gap_suppressed(
        last, last + pd.Timedelta(minutes=60), "M15", 4)
    assert not _signal_gap_suppressed(None, last, "M15", 4)
    assert not _signal_gap_suppressed(last, last, "M15", 0)
