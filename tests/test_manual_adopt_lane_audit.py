"""Manual position adoption lane audit (2026-12-13, owner live gap).

Owner opened a position MANUALLY on demo (magic 0, no SL/TP);
engine saw it but never adopted/managed it: _adopt_broker_position
refused any magic != cfg.magic, and a naked adoption only alerted
— no protective SL/TP was ever placed.
"""
import math
from types import SimpleNamespace

import pandas as pd

from goldenswing.execution.executor import OrderResult, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig


class _Exec:
    def __init__(self, positions=()):
        self._positions = list(positions)
        self.modifies = []
        self.modify_result = OrderResult(True, message="done")

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def pending_orders(self, symbol=None):
        return []

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        if self.modify_result.ok:
            for p in self._positions:
                if p.ticket == ticket:
                    p.sl, p.tp = sl, tp
        return self.modify_result


def _runner(tmp_path, executor):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL")
    runner = MT5Runner(cfg, feed=None, executor=executor, senders=[])
    # H1 frame with ATR ~10 for geometry.
    idx = pd.date_range("2026-12-01", periods=60, freq="h", tz="UTC")
    close = [4300.0 + (i % 5) for i in range(60)]
    frame = pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close,
         "volume": [100.0] * 60}, index=idx)
    runner._stack = SimpleNamespace(frames={"H1": frame})
    return runner


def _manual(runner, ticket=777, **kw):
    base = {"ticket": ticket, "symbol": runner.cfg.symbol,
            "direction": 1, "volume": 0.02, "entry_price": 4300.0,
            "sl": None, "tp": None, "magic": 0, "alert_id": ""}
    base.update(kw)
    return Position(**base)


def test_manual_naked_position_adopted_and_protected(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    pos = _manual(runner)
    ex._positions = [pos]
    runner._reconcile(4300.0, {})
    tracked = runner.tick_manager.position(777)
    assert tracked is not None, "manual position not adopted"
    assert ex.modifies, "no SL/TP modify sent"
    ticket, sl, tp = ex.modifies[-1]
    assert ticket == 777
    assert sl is not None and math.isfinite(sl) and sl < 4300.0
    assert tp is not None and tp > 4300.0
    # Geometry floors: stop >=0.30 ATR, target >=1.5R and >=1.0 ATR.
    risk = 4300.0 - sl
    assert risk >= 3.0
    assert tp - 4300.0 >= 1.5 * risk - 1e-9
    assert tracked.risk_price > 0
    assert 777 in runner._position_ctx


def test_manual_existing_sltp_respected_never_widened(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    ex._positions = [_manual(runner, sl=4295.0, tp=4320.0)]
    runner._reconcile(4300.0, {})
    assert runner.tick_manager.position(777) is not None
    assert ex.modifies == []


def test_manual_missing_tp_only_filled(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    ex._positions = [_manual(runner, sl=4290.0, tp=None)]
    runner._reconcile(4300.0, {})
    assert ex.modifies
    _t, sl, tp = ex.modifies[-1]
    assert sl == 4290.0  # owner's stop untouched
    assert tp >= 4300.0 + 1.5 * 10.0 - 1e-9


def test_modify_rejected_retries_with_backoff_and_alerts(tmp_path):
    sent = []

    class _Sender:
        def send_text(self, text, reply_markup=None, mirror=False):
            sent.append(text)
            return SimpleNamespace(delivered=True, detail="")

    ex = _Exec()
    ex.modify_result = OrderResult(False, message="requote")
    runner = _runner(tmp_path, ex)
    runner.senders = [_Sender()]
    ex._positions = [_manual(runner)]
    runner._reconcile(4300.0, {})
    assert len(ex.modifies) == 1
    # Immediate reconcile: backoff, no hammering.
    runner._reconcile(4300.0, {})
    assert len(ex.modifies) == 1
    assert any("UNPROTECTED" in s for s in sent)


def test_nan_price_abstains_no_fabricated_geometry(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    ex._positions = [_manual(runner)]
    runner._reconcile(float("nan"), {})
    assert ex.modifies == []


def test_readoption_idempotent_no_double_modify(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    ex._positions = [_manual(runner)]
    runner._reconcile(4300.0, {})
    runner._reconcile(4300.0, {})
    assert len(ex.modifies) == 1


def test_manual_closed_manually_cleans_state(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    ex._positions = [_manual(runner)]
    runner._reconcile(4300.0, {})
    assert runner.tick_manager.position(777) is not None
    ex._positions = []
    runner._reconcile(4310.0, {})
    assert runner.tick_manager.position(777) is None


def test_short_manual_geometry(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    ex._positions = [_manual(runner, direction=-1)]
    runner._reconcile(4300.0, {})
    _t, sl, tp = ex.modifies[-1]
    assert sl > 4300.0 and tp < 4300.0
    assert 4300.0 - tp >= 1.5 * (sl - 4300.0) - 1e-9
