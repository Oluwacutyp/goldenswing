"""Live rehearsal round 2 (2026-12-14): the owner sequence composed.

Each piece was audited solo (adoption, halt recovery, strict-fake
placement, mirror scoping, preflight).  This rehearses them in ONE
run against the strict fake, across restarts, with the owner's
figures: day start 30.92, dip to 24.70 (-20.1%, halt latched),
manual naked SHORT adopted + protected, equity recovers to 56.14
(balance still 24.70), qualified candidate places, mirror copies
only signals/lifecycle to 8858363750, preflight tells the truth,
restart persists halt/adoption without re-modifying or
re-journaling stale notes.

Composition defects this pins (all failing-first):
1. Adoption sent the SL/TP modify TWICE and alerted twice in one
   reconcile — the protection-retry loop read the stale pre-modify
   position snapshot (real executor.positions() builds fresh
   objects; the solo audit's fake mutated shared objects).
2. Preflight re-journaled the halt-cleared note on EVERY restart
   (stale note read as if it just cleared).
3. Next trading day anchored day-start on floating EQUITY at
   whatever restart moment (56.14 with the manual trade in
   profit); the manual trade merely retracing to balance then
   latched a fabricated 56% drawdown halt.  When balance is
   known, balance anchors the day; equity observes/clears.
4. record_outcome/record_partial cleared a live latch on a
   balance-only (simulated/paper-shaped) figure — the fabricated
   recovery intel3 closed in check_new_trade, still open in the
   outcome path.  Recovery clears only on supplied equity.
"""
import re
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pandas as pd
from mt5_fakes import FakeMT5
from test_order_refusal_codes import FakeFeed, _minimal_stack

from goldenswing.execution.mt5 import MT5Executor
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import RiskConfig, RiskGuards

_COMMENT_RE = re.compile(r"^[A-Za-z0-9_:\-]{0,31}$")
DAY1 = date(2026, 12, 13)


class _Feed(FakeFeed):
    def __init__(self, equity, balance):
        super().__init__()
        self.eq, self.bal = equity, balance

    def account_state(self):
        return {"equity": self.eq, "balance": self.bal,
                "free_margin": 50.0, "trade_mode": 0}


class _Sender:
    mode = "live"

    def __init__(self):
        self.extra_chat_ids = ["8858363750"]
        self.sent = []

    def send_text(self, text, reply_markup=None, mirror=False):
        self.sent.append((mirror, text))
        return SimpleNamespace(delivered=True, detail="")

    def send_photo(self, png, caption, mirror=False):
        self.sent.append((mirror, caption))
        return SimpleNamespace(delivered=True, detail="")


def _frame():
    idx = pd.date_range("2026-12-01", periods=60, freq="h",
                        tz="UTC")
    close = [3738.0 + (i % 5) for i in range(60)]
    return pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close,
         "volume": [100.0] * 60}, index=idx)


def _runner(tmp_path, fake, feed, sender):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        news_pause_enabled=False, symbol="XAUUSDm")
    runner = MT5Runner(cfg, feed=feed,
                       executor=MT5Executor(mt5_module=fake,
                                            magic=260101),
                       senders=[sender])
    _minimal_stack(runner)
    runner._stack = SimpleNamespace(frames={"H1": _frame()})
    runner._last_tick = {
        "time": datetime(2026, 12, 14, 0, 31,
                         tzinfo=timezone.utc),
        "mid": 3733.88, "bid": 3733.76, "ask": 3734.00,
        "spread": 0.24}
    return runner


def _strict_fake():
    fake = FakeMT5(symbols=["XAUUSDm"], digits=3, point=0.001,
                   leverage=2000, base_price=3733.88,
                   tick_script=[(3733.76, 3734.00, 0)])
    # Owner's manual naked SHORT (magic 0, no SL/TP).
    fake.positions_store.append(SimpleNamespace(
        ticket=777, symbol="XAUUSDm",
        type=fake.POSITION_TYPE_SELL, volume=0.01,
        price_open=3738.28, sl=0.0, tp=0.0, magic=0,
        comment="", time=0))
    return fake


def _modifies(fake, since=0):
    return [r for r in fake.sent[since:]
            if r.get("action") == fake.TRADE_ACTION_SLTP]


def test_owner_night_sequence_across_restarts(tmp_path):
    fake = _strict_fake()
    sender = _Sender()
    feed = _Feed(24.70, 24.70)
    runner = _runner(tmp_path, fake, feed, sender)

    # Day start 30.92, equity dips -20.1%: halt latches, named.
    runner.guards.note_balance(30.92)
    decision = runner.guards.check_new_trade(
        balance=24.70, equity=24.70, open_risk_money=0.0,
        new_risk_money=0.1, open_count=1)
    assert not decision.allowed and runner.guards.halted
    assert "20.1%" in decision.reason

    # Manual position adopted + protected while halted: exactly
    # ONE modify and ONE owner alert (mirror=False: the manual
    # adoption is owner business, not a mirrored signal).
    runner._reconcile(3738.28, {})
    manual = fake.positions_store[0]
    assert manual.sl > 3738.28 > manual.tp > 0
    assert runner.tick_manager.position(777) is not None
    assert len(_modifies(fake)) == 1, fake.sent
    adopted = [t for _m, t in sender.sent
               if "adopted + protected" in t]
    assert len(adopted) == 1, sender.sent
    assert all(not m for m, t in sender.sent
               if "adopted + protected" in t)

    # Restart with equity recovered (manual in profit, balance
    # still low): halt persisted across the restart, preflight
    # recovery-clears it, journals the clear ONCE, reports truth,
    # and the preflight itself never mirrors.
    sender2 = _Sender()
    feed.eq = 56.14
    runner2 = _runner(tmp_path, fake, feed, sender2)
    assert runner2.guards.halted  # latch survived restart
    runner2._run_preflight(
        {"equity": 56.14, "balance": 24.70, "trade_mode": 0},
        [{"playbook": "a", "warmed": True}])
    assert not runner2.guards.halted
    journal = (tmp_path / "mt5_journal.jsonl").read_text(
        errors="ignore")
    assert journal.count("drawdown halt cleared") == 1, journal
    preflight = [t for _m, t in sender2.sent if "PREFLIGHT" in t]
    assert len(preflight) == 1
    assert all(not m for m, t in sender2.sent
               if "PREFLIGHT" in t)
    assert "8858363750" in preflight[0]
    assert "risk halt" in preflight[0]
    assert "HALT LATCHED" not in preflight[0]

    # Qualified candidate (qm_m5, the live geometry) places
    # against the strict fake; request is terminal-shaped and
    # the fill/pending alert mirrors to the recipient.  The
    # broker fake carries the SAME owner money as the feed
    # (equity 56.14, balance 24.70): its 10000 default beside
    # the feed read is exactly the stale/foreign disagreement
    # the risk9b send gate refuses.
    fake.balance = 24.70
    fake.equity = 56.14
    sig = SimpleNamespace(
        direction=-1, score=34.3, entry_ref=3733.88,
        invalidation=3741.01,
        targets=[3707.33, 3690.00], atr=5.0,
        index=100,
        timestamp=datetime(2026, 12, 14, 0, 25,
                           tzinfo=timezone.utc))
    stats = {"executed": 0}
    pre = runner2._order_snapshot(stats)
    runner2._place_live_order(SimpleNamespace(name="qm_m5"),
                              sig, stats)
    outcome, code = runner2._order_outcome(stats, pre,
                                           holding=False)
    assert outcome in ("filled", "placed_pending"), (
        outcome, code, stats)
    for request in fake.sent:
        assert _COMMENT_RE.match(request.get("comment", "")), \
            request
        for field in ("price", "sl", "tp"):
            value = request.get(field, 0.0)
            if value:
                assert value == round(value, 3), (field, value)
    mirrored = [t for m, t in sender2.sent if m]
    assert mirrored and any(
        t.startswith(("MT5 FILL", "MT5 PENDING"))
        for t in mirrored), sender2.sent
    # Nothing owner-only leaked into the mirror stream.
    assert all("PREFLIGHT" not in t and "adopted" not in t
               for t in mirrored)

    # Second restart: adoption persists with NO re-modify, halt
    # stays cleared, cleared note is NOT journaled again.
    sender3 = _Sender()
    runner3 = _runner(tmp_path, fake, feed, sender3)
    assert not runner3.guards.halted
    before = len(fake.sent)
    runner3._reconcile(3738.28, {})
    assert runner3.tick_manager.position(777) is not None
    assert _modifies(fake, before) == []
    runner3._run_preflight(
        {"equity": 56.14, "balance": 24.70, "trade_mode": 0},
        [{"playbook": "a", "warmed": True}])
    journal = (tmp_path / "mt5_journal.jsonl").read_text(
        errors="ignore")
    assert journal.count("drawdown halt cleared") == 1, journal


def test_desk_refusal_classified_not_unclassified(tmp_path):
    # Degenerate ladder (tp2 nearer than tp1): desk REJECTs, and
    # the funnel code names it — never order.unclassified.
    fake = _strict_fake()
    fake.positions_store.clear()
    sender = _Sender()
    runner = _runner(tmp_path, fake, _Feed(56.14, 24.70), sender)
    sig = SimpleNamespace(
        direction=-1, score=34.3, entry_ref=3733.88,
        invalidation=3741.01, targets=[3707.33, 3718.19],
        atr=5.0, index=100,
        timestamp=datetime(2026, 12, 14, 0, 25,
                           tzinfo=timezone.utc))
    stats = {"executed": 0}
    pre = runner._order_snapshot(stats)
    runner._place_live_order(SimpleNamespace(name="qm_m5"),
                             sig, stats)
    outcome, code = runner._order_outcome(stats, pre,
                                          holding=False)
    assert outcome == "refused_in_order_path"
    assert code == "desk.reject", (code, stats)
    assert fake.sent == []


def _latched(tmp_path, today=DAY1):
    g = RiskGuards(tmp_path / "risk.json", RiskConfig(),
                   today_fn=lambda: today)
    g.note_balance(30.92)
    d = g.check_new_trade(balance=24.70, equity=24.70,
                          open_risk_money=0.0,
                          new_risk_money=0.1, open_count=1)
    assert not d.allowed and g.halted
    return g


def test_next_day_anchor_balance_not_floating_equity(tmp_path):
    _latched(tmp_path)
    # Next trading day, restart while manual trade in profit:
    # balance is known, so balance anchors the day — floating
    # equity at an arbitrary restart moment must not become
    # the drawdown basis.
    g2 = RiskGuards(tmp_path / "risk.json", RiskConfig(),
                    today_fn=lambda: date(2026, 12, 14))
    g2.note_equity(56.14, balance=24.70)
    assert g2.state["day_start_balance"] == 24.70
    assert not g2.halted
    # Manual trade retraces to balance: no fabricated halt.
    d = g2.check_new_trade(balance=24.70, equity=24.70,
                           open_risk_money=0.0,
                           new_risk_money=0.1, open_count=0)
    assert d.allowed, d.reason
    assert not g2.halted


def test_check_new_trade_fresh_day_anchors_balance(tmp_path):
    g = RiskGuards(tmp_path / "risk.json", RiskConfig(),
                   today_fn=lambda: DAY1)
    d = g.check_new_trade(balance=24.70, equity=56.14,
                          open_risk_money=0.0,
                          new_risk_money=0.1, open_count=0)
    assert d.allowed, d.reason
    assert g.state["day_start_balance"] == 24.70


def test_simulated_outcome_cannot_clear_live_latch(tmp_path):
    g = _latched(tmp_path)
    # Paper/confluence-shaped simulated balance: may latch,
    # never clear a live latch.
    g.record_outcome(5.0, 10000.0)
    assert g.halted
    g.record_partial(5.0, 10000.0)
    assert g.halted
    # Genuine live equity evidence clears.
    g.record_outcome(5.0, 24.70, equity=56.14)
    assert not g.halted
