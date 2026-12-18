"""Order9 slice B audit: adoption/protection degenerate shapes
beyond order8b — a present-but-unreadable owner SL/TP read as
missing and widened/replaced by computed geometry, respelled
pending kind / symbol identities orphaned, respelled or
float-dressed broker constraints read as no stops level, a
forged protect slot (alerted with zero attempts) silencing the
first UNPROTECTED alert, secret-shaped identity/message text
leaking into adoption notes and owner alerts, an owner leg the
broker cannot accept (off-grid / inside the stops level)
hammered with rejected modifies, a conflicting pending
duplicate tracked on a guess with no alert, tick adoption
returning a CLOSED tracked position on ticket reuse, and a
homoglyph alert_id losing its playbook identity.
Owner shape pinned: manual SHORT ~3700, adverse 3718 first,
then 3687.48; SL survives the excursion (1.5xATR), TP >= 1.50R,
no churn.  Demo-only, max_positions=3 for NEW opens (existing
owner positions are always protected), mirror has no authority,
registry 139."""
import math
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.executor import OrderResult, PendingOrder
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.tick_manager import TickManager


class _Exec:
    """Strict fake: stops level + price grid enforced broker-real."""

    def __init__(self, stops_points=0, point=0.01):
        self._positions = []
        self._pendings = []
        self.modifies = []
        self.stops_points = stops_points
        self.point = point
        self.ref = 100.0

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return list(self._pendings)

    def sl_constraints(self, symbol):
        return {"stops_level_points": self.stops_points,
                "freeze_level_points": 0, "point": self.point}

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        margin = self.stops_points * self.point
        for leg in (sl, tp):
            if leg is None:
                continue
            if abs(leg / self.point - round(leg / self.point)) > 1e-6:
                return OrderResult(False, ticket=ticket,
                                   message="invalid price grid",
                                   retcode=10016)
            if margin and abs(leg - self.ref) < margin - 1e-9:
                return OrderResult(False, ticket=ticket,
                                   message="invalid stops",
                                   retcode=10016)
        for pos in self._positions:
            if getattr(pos, "ticket", None) == ticket:
                pos.sl, pos.tp = sl, tp
        return OrderResult(True, ticket=ticket, message="ok",
                           retcode=10009)


def _runner(tmp_path, executor=None):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    feed = NS(account_state=lambda: {"equity": 1000.0,
                                     "balance": 1000.0,
                                     "free_margin": 1000.0})
    r = MT5Runner(cfg, feed=feed, executor=executor or _Exec())
    r._last_tick = {"mid": 100.0, "bid": 99.9, "ask": 100.1,
                    "spread": 0.2}
    r.notes, r.alerts = [], []
    r.journal.log_note = r.notes.append
    r._send_alert = lambda msg, **k: r.alerts.append(msg)
    r._adoption_atr = lambda symbol: 2.0
    return r


def _pos(**kw):
    base = {"ticket": 7, "symbol": "XAUUSD", "direction": 1,
            "entry_price": 100.0, "sl": 95.0, "tp": 110.0,
            "magic": 0, "volume": 0.01, "alert_id": ""}
    base.update(kw)
    return NS(**base)


class _LyingFloat(float):
    """Stored 99.0, claims another value through __float__."""

    def __float__(self):
        return 1.0


# (1) present-but-unreadable owner legs are not missing legs ----
@pytest.mark.parametrize("junk_sl", [
    "99.0", float("nan"), float("inf"), -99.0, True, 1e8,
    _LyingFloat(99.0),
])
def test_unreadable_owner_sl_never_widened(tmp_path, junk_sl):
    r = _runner(tmp_path)
    # Computed SL would be 97: wider than the owner's unreadable
    # 99.  Abstain named + UNPROTECTED alert, never modify.
    assert r._protect_broker_position(
        _pos(sl=junk_sl, tp=None), 100.0, "t") is False
    assert r.executor.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)
    assert any("unreadable" in n for n in r.notes)


def test_unreadable_owner_sl_reconcile_no_modify(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(sl="99.0", tp=None)]
    r._reconcile(100.0, {})
    assert r.executor.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)


def test_unreadable_owner_tp_never_replaced(tmp_path):
    r = _runner(tmp_path)
    assert r._protect_broker_position(
        _pos(sl=95.0, tp="101.0"), 100.0, "t") is False
    assert r.executor.modifies == []
    assert any("TP" in a and "95" in a for a in r.alerts)
    assert any("unreadable" in n for n in r.notes)


def test_zero_legs_still_absent_and_protected(tmp_path):
    r = _runner(tmp_path)
    assert r._protect_broker_position(
        _pos(sl=0, tp=0.0), 100.0, "t") is True
    assert r.executor.modifies[0][1] == 97.0


# (2) respelled kind / symbol identities ------------------------
@pytest.mark.parametrize("kind,want", [
    ("l\u0456mit", "limit"),          # Cyrillic i
    ("\uff4c\uff49\uff4d\uff49\uff54", "limit"),  # fullwidth
    ("limit\u200b", "limit"),         # zero width
    ("1imit", "limit"),               # leet
    ("st\u043ep", "stop"),            # Cyrillic o
    ("st0p", "stop"),                 # leet
    (" LIMIT ", "limit"),
])
def test_respelled_pending_kind_adopted(tmp_path, kind, want):
    r = _runner(tmp_path)
    r.executor._pendings = [PendingOrder(
        ticket=55, symbol=r.cfg.symbol, kind=kind, direction=1,
        price=100.0, volume=0.01, sl=95.0, tp=110.0,
        magic=r.cfg.magic, alert_id="A1")]
    r._adopt_existing_pending(r.executor)
    assert 55 in r._pending_orders
    assert r._pending_orders[55].kind == want


@pytest.mark.parametrize("symbol", [
    "XAUUSD\u00ad",      # soft hyphen (Cf)
    "XAUUSD\u2060",      # word joiner (Cf)
    "XAUUSD\u20dd",      # combining enclosing circle (Me)
    "X4UUSD",            # leet
    "XAUU5D",            # leet
    "XAU-USD",           # separator
    "XAU/USD",
])
def test_respelled_symbol_adopted_managed(tmp_path, symbol):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(symbol=symbol, sl=None, tp=None)]
    r._reconcile(100.0, {})
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1


def test_suffix_symbol_stays_foreign_protect_only(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(symbol="XAUUSDm", sl=None,
                                  tp=None)]
    r._reconcile(100.0, {})
    # Never guessed into the engine symbol: protected, not managed.
    assert r.tick_manager.position(7) is None
    assert len(r.executor.modifies) == 1


@pytest.mark.parametrize("kw", [
    {"direction": "BUY"}, {"direction": "+1"},
    {"ticket": "7"}, {"ticket": "\uff17"},
])
def test_string_direction_ticket_refused_named(tmp_path, kw):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(sl=None, tp=None, **kw)]
    r._reconcile(100.0, {})
    assert r.executor.modifies == []
    assert r.tick_manager.tickets() == []
    assert r.notes


# (3) constraints dress ------------------------------------------
def test_respelled_float_constraints_read(tmp_path):
    ex = _Exec(stops_points=100)
    ex.sl_constraints = lambda s: {
        "Stops_Level_Points": 100.0, "Freeze-Level-Points": 0,
        "POINT": 0.01}
    r = _runner(tmp_path, ex)
    r._adoption_atr = lambda symbol: 0.02
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is True
    assert 100.0 - ex.modifies[0][1] >= 1.0


def test_constraints_lookup_canonical_engine_symbol(tmp_path):
    ex = _Exec(stops_points=100)
    seen = []

    def cons(symbol):
        seen.append(symbol)
        if symbol != "XAUUSD":
            return {"stops_level_points": 0,
                    "freeze_level_points": 0, "point": 0.0}
        return {"stops_level_points": 100,
                "freeze_level_points": 0, "point": 0.01}

    ex.sl_constraints = cons
    r = _runner(tmp_path, ex)
    r._adoption_atr = lambda symbol: 0.02
    assert r._protect_broker_position(
        _pos(symbol="xauusd", sl=None, tp=None), 100.0, "t") is True
    assert 100.0 - ex.modifies[0][1] >= 1.0
    assert seen == ["XAUUSD"]


# (4) forged protect slot ----------------------------------------
def test_forged_alerted_zero_attempts_never_silences(tmp_path):
    r = _runner(tmp_path)
    r.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="rej", retcode=10016)
    r._protect_state = {(7, "XAUUSD", 1, 100.0): {
        "attempts": 0, "next_ts": 0.0, "alerted": True}}
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is False
    assert any("UNPROTECTED" in a for a in r.alerts)


# (5) secret leakage / alert size --------------------------------
def test_secret_text_never_leaks_to_alerts_or_notes(tmp_path):
    secret = "sk-live-" + "A" * 32
    r = _runner(tmp_path)
    r.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t,
        message=f"auth token={secret} failed", retcode=10016)
    r._protect_broker_position(
        _pos(sl=None, tp=None, symbol=f"XAUUSD {secret}"),
        100.0, "t")
    assert r.alerts and all(secret not in a for a in r.alerts)
    assert all(secret not in n for n in r.notes)
    assert all(len(a) <= 1000 for a in r.alerts)


def test_duplicate_signature_alert_id_not_printed(tmp_path):
    secret = "sk-live-" + "B" * 32
    r = _runner(tmp_path)
    r.executor._positions = [_pos(alert_id=secret),
                             _pos(sl=99.0, alert_id=secret)]
    r._adopt_existing(r.executor)
    assert all(secret not in n for n in r.notes)
    assert all(secret not in a for a in r.alerts)


def test_huge_symbol_alert_bounded(tmp_path):
    r = _runner(tmp_path)
    r.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="rej", retcode=10016)
    r._protect_broker_position(
        _pos(sl=None, tp=None, symbol="X" * 5000), 100.0, "t")
    assert r.alerts and all(len(a) <= 1000 for a in r.alerts)


# (6) owner leg the broker cannot accept -------------------------
def test_owner_sl_off_grid_tp_modify_not_hammered(tmp_path):
    ex = _Exec(stops_points=0)
    r = _runner(tmp_path, ex)
    assert r._protect_broker_position(
        _pos(sl=95.005, tp=None), 100.0, "t") is False
    assert ex.modifies == []
    assert any("owner SL" in n and "grid" in n for n in r.notes)
    assert r.alerts


def test_owner_tp_inside_stops_sl_modify_not_hammered(tmp_path):
    ex = _Exec(stops_points=100)  # 1.00 margin, ref 100
    r = _runner(tmp_path, ex)
    # Naked SL, owner TP 100.50 inside the stops level: sending
    # both legs rejects the whole modify; abstain named instead.
    assert r._protect_broker_position(
        _pos(sl=None, tp=100.50), 100.0, "t") is False
    assert ex.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)
    assert any("owner TP" in n for n in r.notes)


# (7) conflicting pending duplicate ------------------------------
def test_pending_conflict_alerts(tmp_path):
    r = _runner(tmp_path)
    r.executor._pendings = [
        PendingOrder(ticket=55, symbol=r.cfg.symbol, kind="limit",
                     direction=1, price=100.0, volume=0.01,
                     sl=None, tp=None, magic=r.cfg.magic,
                     alert_id="A1"),
        PendingOrder(ticket=55, symbol=r.cfg.symbol, kind="limit",
                     direction=1, price=100.0, volume=0.01,
                     sl=99.0, tp=110.0, magic=r.cfg.magic,
                     alert_id="A1")]
    r._adopt_existing_pending(r.executor)
    assert any("conflict" in a.lower() for a in r.alerts)


# (8) tick adoption stale state ----------------------------------
def test_tick_adopt_closed_ticket_reuse_fresh():
    tm = TickManager()
    p = tm.adopt(ticket=7, symbol="XAUUSD", direction=1,
                 volume=0.01, entry_price=100.0, sl=95.0)
    p.closed = True
    p2 = tm.adopt(ticket=7, symbol="XAUUSD", direction=-1,
                  volume=0.02, entry_price=101.0, sl=None)
    assert p2 is not p
    assert p2.direction == -1 and p2.closed is False
    assert tm.position(7) is p2


def test_tick_adopt_huge_ticket_bar_refused():
    tm = TickManager()
    with pytest.raises(ValueError):
        tm.adopt(ticket=2 ** 63, symbol="XAUUSD", direction=1,
                 volume=0.01, entry_price=100.0, sl=95.0)
    with pytest.raises(ValueError):
        tm.adopt(ticket=7, symbol="XAUUSD", direction=1,
                 volume=0.01, entry_price=100.0, sl=95.0,
                 entry_bar=10 ** 12)
    assert tm.tickets() == []


# (9) homoglyph alert identity -----------------------------------
def test_homoglyph_alert_playbook_recovered(tmp_path):
    r = _runner(tmp_path)
    alert = "MT5-sweep_rev\u0435rsal-2026-12-12"  # Cyrillic e
    r.executor._positions = [_pos(magic=r.cfg.magic,
                                  alert_id=alert)]
    r._reconcile(100.0, {})
    assert r.tick_manager.position(7) is not None
    assert any("playbook=sweep_reversal" in n for n in r.notes)


# (10) composed owner rehearsal ----------------------------------
def test_composed_order9b_owner_short_rehearsal(tmp_path):
    ex = _Exec(stops_points=20)  # 0.20 stops level, 0.01 grid
    ex.ref = 3718.0
    r = _runner(tmp_path, ex)
    r._last_tick = {"mid": 3718.0, "bid": 3717.9, "ask": 3718.1,
                    "spread": 0.2}
    r._adoption_atr = lambda symbol: 10.0
    manual = _pos(direction=-1, entry_price=3700.0, sl=None,
                  tp=None, symbol="X4UUSD", alert_id="A1")
    hedge = _pos(ticket=8, direction=1, entry_price=3718.0,
                 sl=None, tp=None, alert_id="A1")
    ex._positions = [manual, hedge]
    r._reconcile(3718.0, {})
    assert sorted(r.tick_manager.tickets()) == [7, 8]
    short = [m for m in ex.modifies if m[0] == 7]
    assert len(short) == 1
    _t, sl, tp = short[0]
    assert sl > 3720.0  # survives the 3715-3720 adverse excursion
    assert sl == pytest.approx(3733.0)  # entry + 1.5xATR floor
    assert 3700.0 - tp >= 1.5 * (sl - 3700.0) - 1e-9
    assert math.isfinite(sl) and math.isfinite(tp)
    ex.ref = 3687.48
    r._last_tick = {"mid": 3687.48, "bid": 3687.38,
                    "ask": 3687.58, "spread": 0.2}
    n = len(ex.modifies)
    r._reconcile(3687.48, {})
    assert len(ex.modifies) == n  # no churn at +33.03
    assert sorted(r.tick_manager.tickets()) == [7, 8]


def test_existing_positions_beyond_max_still_protected(tmp_path):
    # max_positions=3 gates NEW opens; owner positions already
    # live are adopted + protected however many there are.
    r = _runner(tmp_path)
    r.executor._positions = [
        _pos(ticket=t, sl=None, tp=None) for t in (7, 8, 9, 10)]
    r._reconcile(100.0, {})
    assert sorted(r.tick_manager.tickets()) == [7, 8, 9, 10]
    assert len(r.executor.modifies) == 4
