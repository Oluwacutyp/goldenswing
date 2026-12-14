"""Adoption lane audit (2026-12-13): restart recovery exercised
with the correct magic (260101).

Probe-confirmed defects on base:
- adopted signal_bar=0 -> time stop fired on the FIRST H1 close
  (bar_index ~1999 on the capped frame), whatever the true age;
- broker TP dropped (close classifier could never name a TP hit);
- no management context / playbook identity (D1/H4 positions
  managed on the H1 clock, playbook-keyed rules lost);
- reconcile adopted same-magic positions on FOREIGN symbols and
  managed them against gold prices;
- empty alert_id matched as identity, blocking later adoptions;
- naked adoption (no broker SL) was silent.
"""
from goldenswing.execution.executor import Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.tick_manager import TickManager


class _Exec:
    def __init__(self, positions=(), pendings=()):
        self._positions = list(positions)
        self._pendings = list(pendings)

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def pending_orders(self, symbol=None):
        return list(self._pendings)


def _runner(tmp_path, executor=None):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL")
    return MT5Runner(cfg, feed=None,
                     executor=executor or _Exec(), senders=[])


def _pos(runner, ticket=101, **kw):
    base = {"ticket": ticket, "symbol": runner.cfg.symbol,
            "direction": 1, "volume": 0.02, "entry_price": 4300.0,
            "sl": 4290.0, "tp": 4330.0, "magic": runner.cfg.magic,
            "alert_id": "MT5-owner_ema_dir-2026-12-13 10:00:00+00:00"}
    base.update(kw)
    return Position(**base)


def test_adopted_position_not_timed_out_on_first_close(tmp_path):
    runner = _runner(tmp_path)
    runner._adopt_existing(_Exec(positions=[_pos(runner)]))
    # Capped-frame H1 index: age unknown, horizon counts closes
    # from adoption — no timeout on the first close.
    assert runner.tick_manager.on_bar_close(101, 1999) == []
    pos = runner.tick_manager.position(101)
    assert pos.bars_held == 1


def test_adopt_unknown_age_counts_closes_to_horizon():
    mgr = TickManager()
    mgr.adopt(ticket=1, symbol="XAUUSD", direction=1, volume=0.02,
              entry_price=4300.0, sl=4290.0)
    horizon = mgr.exits.horizon
    for _ in range(horizon - 1):
        assert mgr.on_bar_close(1, 1999) == []
    actions = mgr.on_bar_close(1, 1999)
    assert [a.kind for a in actions] == ["timeout"]


def test_adopted_tp_and_playbook_recovered(tmp_path):
    runner = _runner(tmp_path)
    runner._adopt_existing(_Exec(positions=[_pos(runner)]))
    pos = runner.tick_manager.position(101)
    assert pos.targets == (4330.0,)
    assert runner.tick_manager._states[101].playbook == "owner_ema_dir"
    ctx = runner._position_ctx[101]
    assert ctx["playbook"] == "owner_ema_dir"
    # owner_ema_dir fires on M15: management clock follows it.
    assert ctx["management_clock"] == "M15"
    # Adoption does not eat today's style ceiling.
    assert runner._style_opens_today == {}


def test_adopt_tp_behind_entry_refused():
    mgr = TickManager()
    pos = mgr.adopt(ticket=1, symbol="XAUUSD", direction=1,
                    volume=0.02, entry_price=4300.0, sl=4290.0,
                    tp=4200.0)
    assert pos.targets == ()


def test_reconcile_never_adopts_foreign_symbol(tmp_path):
    runner = _runner(tmp_path)
    foreign = _pos(runner, ticket=202, symbol="EURUSD",
                   entry_price=1.10, sl=1.09, tp=1.13, alert_id="")
    runner.executor = _Exec(positions=[foreign])
    runner._reconcile(4300.0, {})
    assert runner.tick_manager.position(202) is None
    # Noted once, not per reconcile.
    runner._reconcile(4300.0, {})
    notes = [r for r in runner.journal.iter_records()
             if "protect-only" in str(r.get("text", ""))]
    assert len(notes) == 1


def test_empty_alert_id_is_not_identity(tmp_path):
    runner = _runner(tmp_path)
    first = _pos(runner, ticket=301, alert_id="")
    runner._adopt_existing(_Exec(positions=[first]))
    assert runner.tick_manager.position(301) is not None
    # A second empty-alert position appearing later is its own
    # position, not a partial-fill remainder of the first.
    second = _pos(runner, ticket=302, direction=-1,
                  entry_price=4310.0, sl=4320.0, tp=None, alert_id="")
    runner.executor = _Exec(positions=[first, second])
    runner._reconcile(4305.0, {})
    assert runner.tick_manager.position(302) is not None


def test_naked_adoption_is_loud(tmp_path):
    sent = []

    class _Sender:
        def send_text(self, text, reply_markup=None, mirror=False):
            sent.append(text)
            from types import SimpleNamespace
            return SimpleNamespace(delivered=True, detail="")

    runner = _runner(tmp_path)
    runner.senders = [_Sender()]
    runner._adopt_existing(_Exec(positions=[
        _pos(runner, ticket=401, sl=None)]))
    assert runner.tick_manager.position(401) is not None
    # Manual lane: naked is protected or loudly UNPROTECTED,
    # never silently left (no ATR in this fixture -> alert).
    assert any("UNPROTECTED" in s or "protected" in s for s in sent)
    notes = [r for r in runner.journal.iter_records()
             if "NAKED" in str(r.get("text", ""))]
    assert notes


def test_foreign_magic_manual_adopted(tmp_path):
    # Owner gap 2026-12-13: a manual (foreign/zero magic)
    # position on the engine symbol IS adopted + managed.
    runner = _runner(tmp_path)
    runner._adopt_existing(_Exec(positions=[
        _pos(runner, ticket=501, magic=999)]))
    assert runner.tick_manager.position(501) is not None
    assert runner._position_ctx[501]["manual_adopted"] is True
