"""Order6 slice B audit: adoption/protection degenerate shapes
beyond order5b — lying rows/containers re-read after validation,
corrupt protect-state silencing retries, stale ctx on ticket
reuse, pending/position double-track on fill transition,
respelled symbols orphaned, false UNPROTECTED when the owner
SL is live, junk-magic TP installs, silent duplicate conflicts,
retcode-reject booked protected, entry-jitter backoff bypass,
re-adoption never retrying protection."""
from types import SimpleNamespace as NS

from goldenswing.execution.executor import OrderResult, PendingOrder, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig


class _Exec:
    """Strict fake: records modifies, answers like the broker."""

    def __init__(self):
        self._positions = []
        self._pendings = []
        self.modifies = []

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return list(self._pendings)

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl, tp))
        for pos in self._positions:  # broker truth moves
            if getattr(pos, "ticket", None) == ticket:
                pos.sl, pos.tp = sl, tp
        return OrderResult(True, ticket=ticket, message="ok",
                           retcode=10009)


def _runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    feed = NS(account_state=lambda: {"equity": 1000.0,
                                     "balance": 1000.0,
                                     "free_margin": 1000.0})
    r = MT5Runner(cfg, feed=feed, executor=_Exec())
    r._last_tick = {"mid": 100.0, "bid": 99.9, "ask": 100.1,
                    "spread": 0.2}
    r.notes, r.alerts = [], []
    r.journal.log_note = r.notes.append
    r._send_alert = lambda msg, **k: r.alerts.append(msg)
    r._adoption_atr = lambda symbol: 2.0
    return r


def _pos(**kw):
    base = {"ticket": 7, "symbol": "XAUUSD", "direction": 1,
            "entry_price": 100.0, "sl": None, "tp": None, "magic": 0,
            "volume": 0.01, "alert_id": ""}
    base.update(kw)
    return NS(**base)


def _pending(r, **kw):
    base = {"ticket": 55, "symbol": r.cfg.symbol, "kind": "limit",
            "direction": 1, "price": 100.0, "volume": 0.01,
            "sl": 95.0, "tp": 110.0, "magic": r.cfg.magic,
            "alert_id": ""}
    base.update(kw)
    return PendingOrder(**base)


def _broker_pos(r, **kw):
    base = {"ticket": 7, "symbol": r.cfg.symbol, "direction": 1,
            "volume": 0.01, "entry_price": 100.0, "sl": 95.0,
            "tp": 110.0, "magic": 0, "alert_id": ""}
    base.update(kw)
    return Position(**base)


# (1) lying rows: snapshot once, track the validated values -----
def test_lying_pending_row_tracked_as_validated(tmp_path):
    r = _runner(tmp_path)

    class Lying:
        magic = 260101
        direction = 1
        volume = 0.01
        symbol = "XAUUSD"
        kind = "limit"
        alert_id = ""
        sl = 95.0
        tp = 110.0

        def __init__(self):
            self.n = {}

        def _g(self, k, good, bad):
            self.n[k] = self.n.get(k, 0) + 1
            return good if self.n[k] <= 1 else bad

        @property
        def ticket(self):
            return self._g("t", 55, 999)

        @property
        def price(self):
            return self._g("p", 100.0, float("nan"))

    r.executor._pendings = [Lying()]
    r._adopt_existing_pending(r.executor)
    assert list(r._pending_orders) == [55]
    assert r._pending_orders[55].level == 100.0


def test_pending_adoption_does_not_mutate_broker_row(tmp_path):
    r = _runner(tmp_path)
    row = _pending(r, sl=0.0, tp=0.0, alert_id=None)
    r.executor._pendings = [row]
    r._adopt_existing_pending(r.executor)
    assert row.sl == 0.0 and row.tp == 0.0 and row.alert_id is None
    assert r._pending_orders[55].tp is None


def test_lying_symbol_protect_uses_validated_symbol(tmp_path):
    r = _runner(tmp_path)
    seen = []
    r._adoption_atr = lambda s: seen.append(s) or 2.0

    class LPos:
        ticket = 7
        direction = 1
        entry_price = 100.0
        sl = None
        tp = None
        magic = 0
        volume = 0.01
        alert_id = ""

        def __init__(self):
            self.n = 0

        @property
        def symbol(self):
            self.n += 1
            return "XAUUSD" if self.n <= 1 else "EURUSD"

    assert r._protect_broker_position(LPos(), 100.0, "t") is True
    assert seen == ["XAUUSD"]


def test_lying_modify_result_snapshot(tmp_path):
    r = _runner(tmp_path)

    class LRes:
        ticket = 7
        retcode = 10009

        def __init__(self):
            self.n = 0

        @property
        def ok(self):
            self.n += 1
            return self.n <= 1

        @property
        def message(self):
            raise RuntimeError("boom")

    r.executor.modify_sl = lambda t, sl, tp=None: LRes()
    assert r._protect_broker_position(_pos(), 100.0, "t") is True


# (2) lying containers: iteration death is named, never escapes --
def test_position_container_dying_mid_iteration(tmp_path):
    r = _runner(tmp_path)

    class BadList(list):
        def __iter__(self):
            yield _broker_pos(r)
            raise RuntimeError("wire died")

    r.executor.positions = lambda symbol=None: BadList()
    r._adopt_existing(r.executor)  # no crash into startup
    assert r.tick_manager.position(7) is not None
    assert any("failed" in n for n in r.notes)


def test_pending_container_dying_mid_iteration(tmp_path):
    r = _runner(tmp_path)

    class BadList(list):
        def __iter__(self):
            yield _pending(r)
            raise RuntimeError("wire died")

    r.executor.pending_orders = lambda symbol=None: BadList()
    r._adopt_existing_pending(r.executor)
    assert list(r._pending_orders) == [55]
    assert any("failed" in n for n in r.notes)


def test_zones_container_dying_reads_as_no_structure(tmp_path):
    r = _runner(tmp_path)

    class BadZones(list):
        def __iter__(self):
            raise RuntimeError("zones died")

    r._structural_zones = BadZones(
        [NS(side="support", status="active", distal=99.0)])
    dist, _src = r._adoption_stop_distance(
        100.0, 1, 2.0, symbol=r.cfg.symbol)
    assert dist == 3.0  # 1.5xATR floor, no crash


def test_atr_frames_lying_reads_as_no_atr(tmp_path):
    r = _runner(tmp_path)
    del r._adoption_atr  # real seam

    class BadFrames(dict):
        def get(self, k, d=None):
            raise RuntimeError("frames died")

    r._stack = NS(frames=BadFrames())
    assert r._adoption_atr(r.cfg.symbol) == 0.0


# (3) corrupt protect-state never silences protection -----------
def test_protect_state_inf_next_ts_still_retries(tmp_path):
    r = _runner(tmp_path)
    r._protect_state = {(7, "XAUUSD", 1, 100.0): {
        "attempts": 0, "next_ts": float("inf"), "alerted": True}}
    assert r._protect_broker_position(_pos(), 100.0, "t") is True
    assert len(r.executor.modifies) == 1


def test_protect_state_nondict_slot_still_retries(tmp_path):
    r = _runner(tmp_path)
    r._protect_state = {(7, "XAUUSD", 1, 100.0): "junk"}
    assert r._protect_broker_position(_pos(), 100.0, "t") is True


def test_protect_state_huge_attempts_no_overflow(tmp_path):
    r = _runner(tmp_path)
    r._protect_state = {(7, "XAUUSD", 1, 100.0): {
        "attempts": 10 ** 7, "next_ts": 0.0, "alerted": True}}
    r.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="rej")
    assert r._protect_broker_position(_pos(), 100.0, "t") is False
    slot = next(iter(r._protect_state.values()))
    assert slot["next_ts"] - slot.get("now", 0) <= 10 ** 9
    assert slot["attempts"] <= 10 ** 7 + 1


def test_protect_state_string_attempts_no_crash(tmp_path):
    r = _runner(tmp_path)
    r._protect_state = {(7, "XAUUSD", 1, 100.0): {
        "attempts": "x", "next_ts": "soon", "alerted": "yes"}}
    r.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="rej")
    assert r._protect_broker_position(_pos(), 100.0, "t") is False
    assert any("UNPROTECTED" in a for a in r.alerts)


def test_entry_jitter_does_not_bypass_backoff_or_alert(tmp_path):
    r = _runner(tmp_path)
    r.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="rej")
    r._protect_broker_position(_pos(entry_price=100.0), 100.0, "t")
    r._protect_broker_position(
        _pos(entry_price=100.0000001), 100.0, "t")
    assert len(r.alerts) == 1
    assert len(r._protect_state) == 1


# (4) ticket reuse / fill transition / duplicates ----------------
def test_stale_ctx_not_inherited_on_ticket_reuse(tmp_path):
    r = _runner(tmp_path)
    r._position_ctx[7] = {"ticket": 7, "alert_id": "old",
                          "direction": -1, "invalidation": 50.0,
                          "clock_tf": "M5"}
    assert r._adopt_broker_position(_broker_pos(r), "t") is True
    assert r._position_ctx[7]["direction"] == 1
    assert r._position_ctx[7]["invalidation"] == 95.0


def test_pending_ticket_already_position_not_double_tracked(
        tmp_path):
    r = _runner(tmp_path)
    assert r._adopt_broker_position(
        _broker_pos(r, ticket=55, magic=r.cfg.magic), "t") is True
    r.executor._pendings = [_pending(r)]
    r._adopt_existing_pending(r.executor)
    assert r._pending_orders == {}
    assert any("REFUSED" in n for n in r.notes)


def test_duplicate_conflicting_position_rows_named(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [
        _broker_pos(r),
        _broker_pos(r, direction=-1, entry_price=200.0, sl=None,
                    tp=None, volume=0.05)]
    r._adopt_existing(r.executor)
    assert r.tick_manager.position(7).direction == 1
    assert r.executor.modifies == []  # conflict row never modified
    assert any("conflict" in n.lower() for n in r.notes)
    assert r.alerts  # owner told, not silent


def test_duplicate_conflicting_pending_rows_named(tmp_path):
    r = _runner(tmp_path)
    r.executor._pendings = [_pending(r, sl=95.0),
                            _pending(r, sl=90.0, price=99.0)]
    r._adopt_existing_pending(r.executor)
    assert r._pending_orders[55].sl == 95.0
    assert any("conflict" in n.lower() for n in r.notes)


def test_pending_legs_moved_at_broker_follow_on_readoption(
        tmp_path):
    r = _runner(tmp_path)
    r.executor._pendings = [_pending(r, sl=95.0, tp=110.0)]
    r._adopt_existing_pending(r.executor)
    # Owner tightens the resting order in the terminal.
    r.executor._pendings = [_pending(r, sl=99.0, tp=105.0)]
    r._adopt_existing_pending(r.executor)
    state = r._pending_orders[55]
    assert state.sl == 99.0 and state.tp == 105.0
    assert state.invalidation == 99.0


def test_readoption_of_naked_tracked_retries_protection(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 0.0
    pos = _broker_pos(r, sl=None, tp=None)
    assert r._adopt_broker_position(pos, "t") is True
    assert r.executor.modifies == []
    r._adoption_atr = lambda symbol: 2.0
    r._protect_state.clear()
    r._adopt_broker_position(pos, "t")
    assert len(r.executor.modifies) == 1


def test_tracked_identity_conflict_named_no_modify(tmp_path):
    r = _runner(tmp_path)
    assert r._adopt_broker_position(_broker_pos(r), "t") is True
    r.notes.clear()
    flipped = _broker_pos(r, direction=-1, entry_price=200.0,
                          sl=None, tp=None)
    assert r._adopt_broker_position(flipped, "t") is False
    assert r.executor.modifies == []
    assert any("conflict" in n.lower() for n in r.notes)


# (5) symbol respellings -----------------------------------------
def test_respelled_symbol_position_adopted(tmp_path):
    for sym in ("xauusd", " XAUUSD ", "XauUsd"):
        r = _runner(tmp_path / sym.strip().lower())
        pos = _broker_pos(r, symbol=sym)
        assert r._adopt_broker_position(pos, "t") is True, sym
        assert r.tick_manager.position(7) is not None


def test_respelled_symbol_and_kind_pending_adopted(tmp_path):
    r = _runner(tmp_path)
    r.executor._pendings = [_pending(r, symbol=" xauusd ",
                                     kind="LIMIT")]
    r._adopt_existing_pending(r.executor)
    assert list(r._pending_orders) == [55]
    assert r._pending_orders[55].kind == "limit"


# (6) owner-leg truth / manual boundary --------------------------
def test_owner_sl_live_tp_reject_not_unprotected(tmp_path):
    r = _runner(tmp_path)
    r.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="rej")
    assert r._protect_broker_position(
        _pos(sl=95.0, tp=None), 100.0, "t") is False
    assert not any("UNPROTECTED" in a for a in r.alerts)
    assert any("TP" in a and "SL" in a for a in r.alerts)


def test_junk_magic_never_gets_tp_installed(tmp_path):
    r = _runner(tmp_path)
    pos = _broker_pos(r, magic=str(r.cfg.magic), tp=None)
    assert r._position_needs_protection(pos, price=100.0) is False
    assert r._adopt_broker_position(pos, "t") is True
    assert r.executor.modifies == []
    assert r._protect_broker_position(
        _pos(magic=None, sl=95.0, tp=None), 100.0, "t") is True
    assert r.executor.modifies == []


def test_retcode_reject_not_booked_protected(tmp_path):
    r = _runner(tmp_path)
    r.executor.modify_sl = lambda t, sl, tp=None: NS(
        ok=True, ticket=t, message="invalid stops", retcode=10016)
    assert r._protect_broker_position(_pos(), 100.0, "t") is False
    assert any("UNPROTECTED" in a for a in r.alerts)


# (7) composed strict-fake rehearsal -----------------------------
def test_composed_adoption_rehearsal(tmp_path):
    r = _runner(tmp_path)
    # Manual naked long (respelled symbol), engine pending, and a
    # stale pending row for the manual ticket (fill transition).
    manual = _broker_pos(r, ticket=7, symbol="xauusd", sl=None,
                         tp=None, magic=0)
    r.executor._positions = [manual]
    r._adopt_existing(r.executor)
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1
    _t, sl, tp = r.executor.modifies[0]
    assert sl < 100.0 < tp  # protected, never naked silently
    r.executor._pendings = [_pending(r, ticket=7), _pending(r)]
    r._adopt_existing_pending(r.executor)
    assert list(r._pending_orders) == [55]  # 7 not double-tracked
    # Re-adoption of everything is idempotent: no new modifies.
    r._adopt_existing(r.executor)
    r._adopt_existing_pending(r.executor)
    assert len(r.executor.modifies) == 1
    assert list(r._pending_orders) == [55]
