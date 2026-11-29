"""Survey 1.7-remainder (lane 27): the LiveRunner ``forecast_size_mult``
(1.25x) sizing multiplier.

Lane 1.7 removed five invented sizing multipliers from the MT5 path,
but the parallel LiveRunner path kept one: when >= 2 forecast horizons
agreed (``forecast_agreement``), ``_emit_alert`` registered
``forecast_size_mult = engine.cfg.forecast_size_mult`` (1.25, from
``ConfluenceConfig``) into the callback context, and the EXECUTE and
PAPER branches of ``ExecutionCallbackHandler._place`` multiplied the
risk rule by it — so a live order (``scripts/live_runner.py --live
--auto``: ``_run_live_confluence`` builds a real MT5Executor and
auto-dispatches EXECUTE) sized 1.25x the risk rule on horizon
agreement.

The owner's sizing doctrine (2026-10-23→24): size = risk rule x
equity x stop distance x contract specs x costs, rounded DOWN.  A
1.25x forecast multiplier is the same class lane 1.7 removed: the
agreement is evidence (and stays a +2 score bonus in the confluence
engine), never a sizing multiplier.

Setup: balance $10,000, risk_pct 0.01 -> $100 at risk; stop distance
10.0 on the gold spec (tick 0.01, tick value $1) -> 1000 ticks ->
0.10 lots by the risk rule, 0.12 lots at 1.25x ($125 -> 0.125,
step-quantized down to 0.12).  The two agree/disagree horizons are
stubbed through the scorer's rank table, the same shape
``forecast_agreement`` reads.
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.alerts import EmailSender, TelegramSender
from goldenswing.alerts.callbacks import AlertAction
from goldenswing.confluence import ConfluenceConfig
from goldenswing.execution.runner import LiveRunner, RunnerConfig
from goldenswing.golden.detector import GoldenSignal
from goldenswing.reader.reader import MarketReader


def _df(n=200):
    idx = pd.date_range("2025-01-01", periods=n, freq="1h", tz="UTC")
    close = 2000.0 + 0.5 * np.arange(n)
    return pd.DataFrame(
        {"open": close - 0.1, "high": close + 1.0, "low": close - 1.0,
         "close": close, "volume": 1000.0}, index=idx)


def _signal():
    return GoldenSignal(
        index=100, timestamp=pd.Timestamp("2025-01-04 04:00", tz="UTC"),
        direction=1, score=80.0, kind="continuation",
        factors=["trend aligned"], entry_zone=(2049.0, 2051.0),
        entry_ref=2050.0, invalidation=2040.0, targets=[2075.0],
        atr=10.0)


_TAG = {24: "1d", 72: "3d"}


class _Horizon:
    def __init__(self, tag, rank):
        self.tag = tag
        self._rank = rank

    def rank(self, direction, signal_index):
        return self._rank


class _Table:
    """The rank-table shape forecast_agreement reads: scores keyed by
    horizon hours (24 = 1d, 72 = 3d), each a HorizonScores with a
    ``rank(direction, t)`` and a ``tag``."""

    def __init__(self, ranks):
        self.scores = {h: _Horizon(_TAG[h], r)
                       for h, r in ranks.items()}


class _Scorer:
    def __init__(self, table):
        self._table = table

    def note_for(self, signal):
        return None

    def table(self):
        return self._table


def _runner(tmp_path, *, auto_execute):
    cfg = RunnerConfig(
        journal_path=tmp_path / "journal.jsonl",
        risk_state_path=tmp_path / "risk.json",
        kill_switch_path=tmp_path / "KILL",
        forecast_bundle_path=None, auto_execute=auto_execute,
        paper_balance=10_000.0, risk_pct=0.01)
    senders = [TelegramSender(outbox_dir=tmp_path / "outbox"),
               EmailSender(outbox_dir=tmp_path / "outbox")]
    runner = LiveRunner(cfg, senders=senders)
    runner._build_handler(runner.paper)
    return runner


def _emit(tmp_path, *, auto_execute, ranks):
    """One alert through _emit_alert with the given horizon ranks."""
    df = _df()
    states = MarketReader().read(df)
    runner = _runner(tmp_path, auto_execute=auto_execute)
    # No engine argument: _emit_alert no longer takes one (the engine
    # only fed the removed sizing dial).
    alert = runner._emit_alert(df, states[100], _signal(), None,
                               _Scorer(_Table(ranks)))
    assert alert is not None
    return runner, alert


def _opens(runner):
    return [r for r in runner.journal.records() if r["type"] == "open"]


def test_execute_sizes_by_risk_rule_on_horizon_agreement(tmp_path):
    """Both horizons agree (top-decile) -> the live EXECUTE path must
    still size 0.10 lots ($100 at risk), not 0.12 ($125).  On pristine
    _emit_alert registers the 1.25 dial and _place multiplies by it."""
    runner, _alert = _emit(tmp_path, auto_execute=True,
                           ranks={24: 95.0, 72: 95.0})
    opens = _opens(runner)
    assert len(opens) == 1 and opens[0]["source"] == "execute"
    assert opens[0]["volume"] == pytest.approx(0.10)
    assert opens[0]["risk_money"] == pytest.approx(100.0)


def test_paper_sizes_by_risk_rule_on_horizon_agreement(tmp_path):
    """Same agreement through the PAPER (non-fixed) branch: 0.10 lots,
    not 0.12.  On pristine the paper branch multiplies risk_pct by
    the dial too (size_position risk_pct * 1.25)."""
    runner, alert = _emit(tmp_path, auto_execute=False,
                          ranks={24: 95.0, 72: 95.0})
    msg = runner.handler.handle(AlertAction.PAPER, alert)
    assert "refused" not in msg
    opens = _opens(runner)
    assert len(opens) == 1 and opens[0]["source"] == "paper"
    assert opens[0]["volume"] == pytest.approx(0.10)
    assert opens[0]["risk_money"] == pytest.approx(100.0)


def test_no_agreement_sizes_by_risk_rule(tmp_path):
    """Control: no horizon agrees -> the dial was 1.0 even on pristine,
    so this passes before and after.  Pins that the fix changed only
    the agreement path, not the base sizer."""
    runner, _alert = _emit(tmp_path, auto_execute=True,
                           ranks={24: 50.0, 72: 40.0})
    opens = _opens(runner)
    assert len(opens) == 1
    assert opens[0]["volume"] == pytest.approx(0.10)
    assert opens[0]["risk_money"] == pytest.approx(100.0)


def test_forecast_size_mult_field_is_gone(tmp_path):
    """The config knob itself is removed (survey 1.7-remainder): no
    dead multiplier left for a caller to re-wire.  Fails on pristine
    because ConfluenceConfig still carries forecast_size_mult=1.25."""
    assert not hasattr(ConfluenceConfig(), "forecast_size_mult")
    runner = _runner(tmp_path, auto_execute=False)
    runner.handler.register_context("alert-x", phase="test")
    ctx = runner.handler._context_for(
        SimpleNamespace(alert_id="alert-x", kind="continuation"))
    assert "forecast_size_mult" not in ctx
