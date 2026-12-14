"""Adopt2 audit (2026-12-14 owner chart): manual SHORT ~3700 ran
adverse toward ~3718 before dropping to 3687 (+33). 1.0xATR adoption
SL would have stopped him before direction. Structure SL with
1.5xATR floor must survive the adverse excursion; owner SL untouched;
no profit-lock before +1R."""
from types import SimpleNamespace

import pandas as pd

from goldenswing.execution.executor import OrderResult, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.tick_manager import TickManager


class _Exec:
    def __init__(self, positions=()):
        self._positions = list(positions)
        self.modifies = []

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def pending_orders(self, symbol=None):
        return []

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        for p in self._positions:
            if p.ticket == ticket:
                p.sl, p.tp = sl, tp
        return OrderResult(True, message="done")


def _runner(tmp_path, executor, swing_high=3716.0):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL")
    runner = MT5Runner(cfg, feed=None, executor=executor, senders=[])
    # H1 ATR ~10 (range 10). M15 with a confirmed swing high.
    idx = pd.date_range("2026-12-01", periods=60, freq="h", tz="UTC")
    close = [3700.0] * 60
    h1 = pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close,
         "volume": [100.0] * 60}, index=idx)
    midx = pd.date_range("2026-12-01", periods=80, freq="15min",
                         tz="UTC")
    mclose = [3700.0] * 80
    mhigh = [3705.0] * 80
    mlow = [3695.0] * 80
    mhigh[70] = swing_high  # confirmed fractal swing high
    m15 = pd.DataFrame(
        {"open": mclose, "high": mhigh, "low": mlow,
         "close": mclose, "volume": [100.0] * 80}, index=midx)
    runner._stack = SimpleNamespace(frames={"H1": h1, "M15": m15})
    return runner


def _manual(runner, **kw):
    base = {"ticket": 888, "symbol": runner.cfg.symbol,
            "direction": -1, "volume": 0.02,
            "entry_price": 3700.0, "sl": None, "tp": None,
            "magic": 0, "alert_id": ""}
    base.update(kw)
    return Position(**base)


def test_owner_shape_adverse_first_survives_adoption_sl(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    pos = _manual(runner)
    ex._positions = [pos]
    runner._reconcile(3700.0, {})
    assert ex.modifies, "no protective modify"
    _, sl, tp = ex.modifies[-1]
    # Adverse excursion to ~3718 (1.8xATR) must NOT hit the SL:
    # structure swing 3716 + 0.25ATR buffer, floor 1.5ATR.
    assert sl > 3718.0, f"SL {sl} inside adverse excursion"
    assert tp < 3700.0
    assert 3700.0 - tp >= 1.5 * (sl - 3700.0) - 1e-9


def test_no_structure_floor_is_1p5_atr_not_1(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex, swing_high=3705.0)
    pos = _manual(runner)
    ex._positions = [pos]
    runner._reconcile(3700.0, {})
    _, sl, _tp = ex.modifies[-1]
    assert sl - 3700.0 >= 15.0 - 1e-9  # 1.5 x ATR(10)


def test_price_already_adverse_anchor_not_tightened(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    pos = _manual(runner)
    ex._positions = [pos]
    # Adoption discovered after price already ran to 3714.
    runner._reconcile(3714.0, {})
    _, sl, _tp = ex.modifies[-1]
    assert sl > 3718.0, f"SL {sl} tightened toward price"


def test_owner_sl_never_altered_only_missing_tp_filled(tmp_path):
    ex = _Exec()
    runner = _runner(tmp_path, ex)
    pos = _manual(runner, sl=3730.0)
    ex._positions = [pos]
    runner._reconcile(3700.0, {})
    _, sl, tp = ex.modifies[-1]
    assert sl == 3730.0
    assert tp < 3700.0


def test_manual_no_profit_lock_before_1r():
    tm = TickManager()
    tm.adopt(ticket=1, symbol="XAUUSDm", direction=-1, volume=0.02,
             entry_price=3700.0, sl=3720.0, tp=3670.0,
             playbook="manual")
    # +0.75R = 50% progress to TP: progress lock must not arm.
    actions = tm.on_tick(1, 3685.0)
    assert not [a for a in actions if a.kind == "modify_sl"], actions


def test_market_intent_chase_cap_rests_limit():
    """Measured: market-thesis chase >0.5xATR past entry_ref
    fill expectancy -0.175R (n=19) vs +0.25R at the level;
    cap 0.5 best meanR/candidate. Beyond cap: retest limit."""
    from goldenswing.execution.mt5 import select_order_type
    kind, level, reason = select_order_type(
        direction=-1, price=3680.0, entry_ref=3700.0, atr=10.0,
        intent_family="market")
    assert kind == "limit" and level == 3700.0, (kind, level, reason)
    # Within cap: market thesis still rides.
    kind2, _, _ = select_order_type(
        direction=-1, price=3696.0, entry_ref=3700.0, atr=10.0,
        intent_family="market")
    assert kind2 == "market"
