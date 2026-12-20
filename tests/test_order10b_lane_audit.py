"""Order10 slice B audit: adoption/protection degenerate shapes
beyond order9b — a respelled twin leg field (s1=99 beside
sl=None) read as a naked row and widened by computed geometry,
a respelled unreadable flag ("true"/1) ignored the same way,
compound pending kinds (buy limit / sell stop) and Greek-
capital / bytes symbol+kind identities orphaned, a forged
protect slot with corrupt fields or a respelled/dressed key
silencing the alert or bypassing backoff, secret shapes the
adoption redactor missed (Authorization Basic, pwd=, api key
is, URL credentials, JWT, cookie/session/private-key,
zero-width-split runs, homoglyph TAKE forgery) leaking to
journal/alerts/mirror, string-dressed or present-but-junk
broker constraints read as no stops level/grid, an owner leg
exactly at the stops margin hammered, and ticket reuse
(pending alert_id identity swapped under a tracked ticket,
stale duplicate-conflict refusal with no alert).
Owner shape pinned: manual SHORT ~3700, adverse 3718 first,
then 3687.48; SL 3733 survives, TP >= 1.50R, no churn.
Demo-only, max_positions=3 for NEW opens, mirror has no
authority, registry 139."""
import math
import time
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.executor import OrderResult, PendingOrder
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig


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
            if margin and abs(leg - self.ref) <= margin + 1e-9:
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


def _rejecting(r, message="rej"):
    r.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message=message, retcode=10016)


# (1) respelled twin leg / unreadable flag ----------------------
@pytest.mark.parametrize("kw", [
    {"sl": None, "tp": None, "s1": 99.0},
    {"sl": 95.0, "tp": None, "t9": 110.0},
    {"sl": None, "tp": None, "s\u0131": 99.0},
    {"sl": None, "tp": None, "stop_loss": 99.0},
    {"sl": 95.0, "tp": None, "take_profit": 110.0},
])
def test_twin_leg_field_never_replaced(tmp_path, kw):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(**kw)]
    r._reconcile(100.0, {})
    # Ambiguous row: never modified on a guessed reading, and
    # the owner hears it (mirror receives the same alert).
    assert r.executor.modifies == []
    assert r.alerts
    assert any("twin" in n or "ambiguous" in n for n in r.notes)


@pytest.mark.parametrize("flag", ["true", 1, "yes", "TRUE"])
def test_respelled_unreadable_flag_never_replaced(tmp_path, flag):
    r = _runner(tmp_path)
    pos = _pos(sl=None, tp=None)
    pos.sl_unreadable = flag
    assert r._protect_broker_position(pos, 100.0, "t") is False
    assert r.executor.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)


@pytest.mark.parametrize("flag", ["false", 0, False, None, "no"])
def test_readable_flag_still_protects(tmp_path, flag):
    r = _runner(tmp_path)
    pos = _pos(sl=None, tp=None)
    pos.sl_unreadable = flag
    assert r._protect_broker_position(pos, 100.0, "t") is True
    assert r.executor.modifies[0][1] == 97.0


# (2) respelled kind / symbol identities ------------------------
@pytest.mark.parametrize("kind,direction,want", [
    ("buy limit", 1, "limit"), ("sell limit", -1, "limit"),
    ("buy stop", 1, "stop"), ("sell_stop", -1, "stop"),
    ("buylimit", 1, "limit"), ("limit buy", 1, "limit"),
    ("l\u0131mit", 1, "limit"), (b"limit", 1, "limit"),
    (bytearray(b"stop"), -1, "stop"),
])
def test_compound_bytes_pending_kind_adopted(
        tmp_path, kind, direction, want):
    r = _runner(tmp_path)
    r.executor._pendings = [PendingOrder(
        ticket=55, symbol=r.cfg.symbol, kind=kind,
        direction=direction, price=100.0, volume=0.01,
        sl=95.0 if direction > 0 else 105.0,
        tp=110.0 if direction > 0 else 90.0,
        magic=r.cfg.magic, alert_id="A1")]
    r._adopt_existing_pending(r.executor)
    assert 55 in r._pending_orders
    assert r._pending_orders[55].kind == want


@pytest.mark.parametrize("kind,direction", [
    ("sell limit", 1), ("buy stop", -1), ("stop limit", 1),
    ("stop-limit", -1),
])
def test_contradictory_pending_kind_refused(
        tmp_path, kind, direction):
    r = _runner(tmp_path)
    r.executor._pendings = [PendingOrder(
        ticket=55, symbol=r.cfg.symbol, kind=kind,
        direction=direction, price=100.0, volume=0.01,
        sl=95.0 if direction > 0 else 105.0,
        tp=110.0 if direction > 0 else 90.0,
        magic=r.cfg.magic, alert_id="A1")]
    r._adopt_existing_pending(r.executor)
    assert 55 not in r._pending_orders
    assert r.notes


@pytest.mark.parametrize("symbol", [
    "\u03a7AUUSD",        # Greek Chi for X
    "XA\u03a5USD",        # Greek Upsilon for U
    "XAUU\u0405D",        # Cyrillic Dze for S
    "XAUUS\u00d0",        # Eth for D
    b"XAUUSD", bytearray(b"XAUUSD"),
])
def test_greek_bytes_symbol_adopted_managed(tmp_path, symbol):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(symbol=symbol, sl=None, tp=None)]
    r._reconcile(100.0, {})
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1


def test_bytes_alert_playbook_recovered(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [_pos(
        magic=r.cfg.magic,
        alert_id=b"MT5-sweep_reversal-2026-12-12")]
    r._reconcile(100.0, {})
    assert r.tick_manager.position(7) is not None
    assert any("playbook=sweep_reversal" in n for n in r.notes)


# (3) forged protect slot ----------------------------------------
@pytest.mark.parametrize("slot", [
    {"attempts": 3, "next_ts": "soon", "alerted": True},
    {"attempts": 3, "next_ts": float("nan"), "alerted": True},
    {"attempts": 3, "next_ts": 0.0, "alerted": True},
    {"attempts": 3, "alerted": "true",
     "next_ts": time.monotonic() + 600},
])
def test_corrupt_slot_never_silences_or_blocks(tmp_path, slot):
    r = _runner(tmp_path)
    _rejecting(r)
    r._protect_state = {(7, "XAUUSD", 1, 100.0): dict(slot)}
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is False
    assert any("UNPROTECTED" in a for a in r.alerts)


@pytest.mark.parametrize("key", [
    (7, "xauusd", 1, 100.0),
    ("7", "XAUUSD", True, 100.0),
    (7.0, "XAUUSD", 1, "100.0"),
])
def test_respelled_slot_key_honors_backoff(tmp_path, key):
    r = _runner(tmp_path)
    calls = []
    r.executor.modify_sl = lambda t, sl, tp=None: (
        calls.append(t),
        OrderResult(False, ticket=t, message="rej",
                    retcode=10016))[1]
    r._protect_state = {key: {
        "attempts": 3, "next_ts": time.monotonic() + 600,
        "alerted": True}}
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is False
    assert calls == []  # backoff honored, no hammering


def test_ticket_reuse_volume_fresh_episode_alerts(tmp_path):
    # Same ticket/symbol/direction/entry, different volume: a
    # reused ticket must not inherit the dead position's
    # alerted backoff episode.
    r = _runner(tmp_path)
    _rejecting(r)
    r._protect_state = {(7, "XAUUSD", 1, 100.0, 0.01): {
        "attempts": 3, "next_ts": time.monotonic() + 600,
        "alerted": True}}
    assert r._protect_broker_position(
        _pos(sl=None, tp=None, volume=0.05), 100.0, "t") is False
    assert any("UNPROTECTED" in a for a in r.alerts)


# (4) secret leakage journal / alerts / mirror -------------------
@pytest.mark.parametrize("message,secret", [
    ("Authorization: Basic dXNlcjpwYXNzd29yZA==",
     "dXNlcjpwYXNzd29yZA=="),
    ("pwd=hunter2secret", "hunter2secret"),
    ("api key is abc123secretvalue", "abc123secretvalue"),
    ("https://user:hunter2secret@broker.example/x",
     "hunter2secret"),
    ("t\u043eken=abc123secretvalue", "abc123secretvalue"),
    ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart",
     "eyJhbGciOiJIUzI1NiJ9"),
    ("cookie: session=abc123secretvalue", "abc123secretvalue"),
    ("session_id=abc123secretvalue", "abc123secretvalue"),
    ("private_key abc123secretvalue", "abc123secretvalue"),
    ("sk-live-AAAA\u200bAAAABBBBCCCC", "AAAABBBBCCCC"),
])
def test_secret_shapes_never_leak(tmp_path, message, secret):
    r = _runner(tmp_path)
    _rejecting(r, message=f"broker said {message}")
    r._protect_broker_position(_pos(sl=None, tp=None), 100.0, "t")
    assert r.alerts and all(secret not in a for a in r.alerts)
    assert all(secret not in n for n in r.notes)
    assert all(len(a) <= 1000 for a in r.alerts)


@pytest.mark.parametrize("message", [
    "\u2705\u200bTAKE XAUUSD", "T\u0410KE XAUUSD",
    "TAKE XAUUSD @3700",
])
def test_forged_take_never_reaches_mirror(tmp_path, message):
    r = _runner(tmp_path)
    _rejecting(r, message=message)
    r._protect_broker_position(_pos(sl=None, tp=None), 100.0, "t")
    assert r.alerts
    assert all("TAKE" not in a and "T\u0410KE" not in a
               for a in r.alerts)
    assert all("TAKE" not in n for n in r.notes)


def test_legit_identity_text_survives_redaction(tmp_path):
    r = _runner(tmp_path)
    r._protect_broker_position(_pos(sl=None, tp=None), 100.0, "t")
    assert any("ticket 7" in a and "XAUUSD" in a
               for a in r.alerts)
    assert any("SL 97.00" in n for n in r.notes)


# (5) off-grid / stops-level owner leg, constraints dress --------
def test_string_constraints_read(tmp_path):
    ex = _Exec(stops_points=100)
    ex.sl_constraints = lambda s: {
        "stops_level_points": "100", "freeze_level_points": "0",
        "point": "0.01"}
    r = _runner(tmp_path, ex)
    r._adoption_atr = lambda symbol: 0.02
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is True
    assert 100.0 - ex.modifies[0][1] > 1.0


@pytest.mark.parametrize("cons", [
    {"stops_level_points": 100, "freeze_level_points": 0,
     "point": True},
    {"stops_level_points": "junk", "freeze_level_points": 0,
     "point": 0.01},
    {"stops_level_points": 100, "freeze_level_points": 0,
     "point": -0.01},
    {"stops_level_points": 100, "freeze_level_points": 0,
     "point": 2.0},
])
def test_junk_constraints_abstain_named(tmp_path, cons):
    ex = _Exec(stops_points=100)
    ex.sl_constraints = lambda s: dict(cons)
    r = _runner(tmp_path, ex)
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is False
    assert ex.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)
    assert any("constraints" in n for n in r.notes)


def test_owner_leg_exactly_at_stops_margin_not_hammered(tmp_path):
    ex = _Exec(stops_points=100)  # 1.00 margin, ref 100
    r = _runner(tmp_path, ex)
    assert r._protect_broker_position(
        _pos(sl=None, tp=101.0), 100.0, "t") is False
    assert ex.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)


# (6) ticket reuse -----------------------------------------------
def test_pending_alert_identity_swap_conflict_alerts(tmp_path):
    r = _runner(tmp_path)

    def mk(alert_id):
        return PendingOrder(
            ticket=55, symbol=r.cfg.symbol, kind="limit",
            direction=1, price=100.0, volume=0.01, sl=95.0,
            tp=110.0, magic=r.cfg.magic, alert_id=alert_id)

    r.executor._pendings = [mk("MT5-sweep_reversal-1")]
    r._adopt_existing_pending(r.executor)
    assert r._pending_orders[55].playbook == "sweep_reversal"
    # Same ticket/kind/direction, new alert identity: reuse or
    # corruption — tracked identity kept, conflict alerted,
    # never silently inherited.
    r.executor._pendings = [mk("MT5-other_playbook-2")]
    r._adopt_existing_pending(r.executor)
    assert r._pending_orders[55].alert_id == \
        "MT5-sweep_reversal-1"
    assert any("conflict" in a.lower() for a in r.alerts)


def test_stale_dup_conflict_refusal_alerts(tmp_path):
    r = _runner(tmp_path)
    r._dup_conflict_tickets = {7}
    assert r._protect_broker_position(
        _pos(sl=None, tp=None), 100.0, "t") is False
    assert r.executor.modifies == []
    assert any("UNPROTECTED" in a or "conflict" in a.lower()
               for a in r.alerts)


# (7) composed owner rehearsal -----------------------------------
def test_composed_order10b_owner_short_rehearsal(tmp_path):
    ex = _Exec(stops_points=20)  # 0.20 stops level, 0.01 grid
    ex.ref = 3718.0
    r = _runner(tmp_path, ex)
    r._last_tick = {"mid": 3718.0, "bid": 3717.9, "ask": 3718.1,
                    "spread": 0.2}
    r._adoption_atr = lambda symbol: 10.0
    manual = _pos(direction=-1, entry_price=3700.0, sl=None,
                  tp=None, symbol="XA\u03a5USD", alert_id="A1")
    hedge = _pos(ticket=8, direction=1, entry_price=3718.0,
                 sl=None, tp=None, alert_id="A1")
    ex._positions = [manual, hedge]
    r._reconcile(3718.0, {})
    assert sorted(r.tick_manager.tickets()) == [7, 8]
    short = [m for m in ex.modifies if m[0] == 7]
    assert len(short) == 1
    _t, sl, tp = short[0]
    assert sl == pytest.approx(3733.0)  # entry + 1.5xATR floor
    assert sl > 3718.0  # survives the adverse excursion
    assert 3700.0 - tp >= 1.5 * (sl - 3700.0) - 1e-9
    assert math.isfinite(sl) and math.isfinite(tp)
    ex.ref = 3687.48
    r._last_tick = {"mid": 3687.48, "bid": 3687.38,
                    "ask": 3687.58, "spread": 0.2}
    n = len(ex.modifies)
    r._reconcile(3687.48, {})
    assert len(ex.modifies) == n  # no churn at +33.03
    assert sorted(r.tick_manager.tickets()) == [7, 8]
