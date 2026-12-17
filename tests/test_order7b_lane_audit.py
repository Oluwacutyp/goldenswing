"""Order7 slice B audit: adoption/protection shapes beyond
order6b — Decimal/numpy/Fraction dress on broker rows and reply
retcodes (a Decimal owner SL was replaced/widened, a numpy
ticket/direction/magic orphaned the position), geometry the
protect seam installs but its own needs-protection gate reads
as corrupt (re-modify + re-alert every reconcile forever),
reentrant modify/adopt callbacks double-modifying, exceptions
mid-adoption (heal/journal/frames/alert/set_protection/partial
tick adopt) leaving a tracked position naked, aliased broker
containers mutated by callbacks skipping rows, signature
double-reads flipping identity, a junk first duplicate row
blocking the valid row, respelled protect-slot keys bypassing
backoff, and the owner SHORT 3700 adverse-excursion shape."""
import time
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import numpy as np

from goldenswing.execution.executor import OrderResult, PendingOrder
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig


class _Exec:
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
        for pos in self._positions:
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


# (1) Decimal / numpy / Fraction dress ---------------------------
def test_decimal_owner_sl_never_replaced_or_widened(tmp_path):
    r = _runner(tmp_path)
    pos = _pos(sl=Decimal(99), tp=None)
    assert r._position_needs_protection(pos, price=100.0) is True
    assert r._protect_broker_position(pos, 100.0, "t") is True
    _t, sl, tp = r.executor.modifies[0]
    assert sl == 99.0  # owner stop untouched, only TP filled
    assert tp >= 100.0 + 1.5 * 1.0
    assert r._position_needs_protection(
        _pos(sl=Decimal(95), tp=Decimal(110)),
        price=100.0) is False


def test_decimal_naked_row_adopted_and_protected(tmp_path):
    r = _runner(tmp_path)
    row = _pos(ticket=Decimal(7), direction=Decimal(1),
               entry_price=Decimal(100), volume=Decimal("0.01"),
               magic=Decimal(0))
    assert r._adopt_broker_position(row, "t") is True
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1
    assert r.executor.modifies[0][0] == 7


def test_numpy_dress_row_adopted_manual_tp(tmp_path):
    r = _runner(tmp_path)
    row = _pos(ticket=np.int64(7), direction=np.int64(1),
               entry_price=np.float64(100.0), sl=np.float64(95.0),
               tp=None, magic=np.int64(0),
               volume=np.float64(0.01))
    assert r._position_needs_protection(row, price=100.0) is True
    assert r._adopt_broker_position(row, "t") is True
    assert r.tick_manager.position(7) is not None
    _t, sl, tp = r.executor.modifies[0]
    assert sl == 95.0 and tp >= 107.5


def test_fraction_and_decimal_pending_adopted(tmp_path):
    r = _runner(tmp_path)
    row = NS(ticket=Decimal(55), symbol=r.cfg.symbol,
             kind="limit", direction=Fraction(1, 1),
             price=Decimal(100), volume=Fraction(1, 100),
             sl=Decimal(95), tp=Decimal(110),
             magic=np.int64(r.cfg.magic), alert_id="")
    r.executor._pendings = [row]
    r._adopt_existing_pending(r.executor)
    assert list(r._pending_orders) == [55]
    assert r._pending_orders[55].level == 100.0
    assert r._pending_orders[55].sl == 95.0


def test_decimal_atr_and_dressed_retcode_booked(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: Decimal(2)
    r.executor.modify_sl = lambda t, sl, tp=None: NS(
        ok=True, ticket=np.int64(t), message="ok",
        retcode=np.int64(10009))
    assert r._protect_broker_position(_pos(), 100.0, "t") is True


def test_lying_retcode_snapshot_judged_once(tmp_path):
    r = _runner(tmp_path)

    class LRes:
        ok = True
        ticket = 7
        message = "invalid stops"

        def __init__(self):
            self.n = 0

        @property
        def retcode(self):
            self.n += 1
            return 10016 if self.n <= 1 else 10009

    r.executor.modify_sl = lambda t, sl, tp=None: LRes()
    assert r._protect_broker_position(_pos(), 100.0, "t") is False
    assert any("UNPROTECTED" in a for a in r.alerts)


def test_huge_decimal_and_int_rows_refused_no_crash(tmp_path):
    r = _runner(tmp_path)
    for entry in (Decimal("1e999999"), 10 ** 400,
                  Decimal("NaN"), Fraction(10 ** 400, 1)):
        assert r._adopt_broker_position(
            _pos(entry_price=entry), "t") is False
    assert r.tick_manager.position(7) is None
    assert r.executor.modifies == []


# (2) geometry envelope coherence (no re-modify loop) ------------
def test_corrupt_scale_atr_abstains_not_loop(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 40.0  # 40% of entry
    pos = _pos()
    assert r._protect_broker_position(pos, 100.0, "t") is False
    assert r.executor.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)
    # Backoff: immediate retry neither modifies nor re-alerts.
    assert r._protect_broker_position(pos, 100.0, "t") is False
    assert r.executor.modifies == []
    assert len(r.alerts) == 1


def test_owner_wide_risk_tp_abstains_sl_live(tmp_path):
    r = _runner(tmp_path)
    pos = _pos(sl=60.0, tp=None)  # risk 40, 1.5R TP = 160 > +50%
    assert r._protect_broker_position(pos, 100.0, "t") is False
    assert r.executor.modifies == []
    assert not any("UNPROTECTED" in a for a in r.alerts)
    assert any("TP" in a for a in r.alerts)


def test_adverse_crash_ref_abstains_not_loop(tmp_path):
    r = _runner(tmp_path)
    pos = _pos()
    assert r._protect_broker_position(pos, 30.0, "t") is False
    assert r.executor.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)


def test_owner_short_adverse_excursion_shape(tmp_path):
    # Owner live shape: manual SHORT ~3700, price adverse to
    # 3718, later 3687.  Stop keeps full 1.5xATR distance from
    # current price; TP >= 1.50R; then no further protection.
    r = _runner(tmp_path)
    r._last_tick = {"mid": 3718.0, "bid": 3717.9, "ask": 3718.1,
                    "spread": 0.2}
    r._adoption_atr = lambda symbol: 10.0
    row = _pos(direction=-1, entry_price=3700.0)
    assert r._adopt_broker_position(row, "t", price=3718.0) is True
    _t, sl, tp = r.executor.modifies[0]
    assert sl == 3718.0 + 15.0
    assert 3700.0 - tp >= 1.5 * (sl - 3700.0) - 1e-9
    healed = _pos(direction=-1, entry_price=3700.0, sl=sl, tp=tp)
    assert r._position_needs_protection(
        healed, price=3687.0) is False


# (3) reentrancy ---------------------------------------------------
def test_reentrant_modify_callback_single_modify(tmp_path):
    r = _runner(tmp_path)
    orig = r.executor.modify_sl
    depth = [0]

    def reenter(t, sl, tp=None):
        depth[0] += 1
        if depth[0] <= 3:
            r._protect_broker_position(_pos(), 100.0, "re")
            r._adopt_broker_position(_pos(), "re")
        return orig(t, sl, tp)

    r.executor.modify_sl = reenter
    assert r._protect_broker_position(_pos(), 100.0, "t") is True
    assert len(r.executor.modifies) == 1
    assert len(r.alerts) == 1


def test_reentrant_adopt_during_adoption_single_modify(tmp_path):
    r = _runner(tmp_path)
    orig = r.executor.modify_sl

    def reenter(t, sl, tp=None):
        r._adopt_broker_position(_pos(), "re")
        return orig(t, sl, tp)

    r.executor.modify_sl = reenter
    assert r._adopt_broker_position(_pos(), "t") is True
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1


# (4) exception mid-adoption never leaves naked silently ----------
def test_heal_pool_exception_still_protects(tmp_path):
    r = _runner(tmp_path)
    r._heal_pool = lambda *a: (_ for _ in ()).throw(
        RuntimeError("heal died"))
    assert r._adopt_broker_position(_pos(), "t") is True
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1


def test_journal_exception_after_adopt_still_protects(tmp_path):
    r = _runner(tmp_path)

    def jraise(msg):
        if "adopted ticket" in str(msg):
            raise RuntimeError("journal died")
        r.notes.append(msg)

    r.journal.log_note = jraise
    assert r._adopt_broker_position(_pos(), "t") is True
    assert len(r.executor.modifies) == 1


def test_frames_exception_still_adopts_and_protects(tmp_path):
    r = _runner(tmp_path)

    class BadFrames(dict):
        def get(self, k, d=None):
            raise RuntimeError("frames died")

    r._stack = NS(frames=BadFrames())
    assert r._adopt_broker_position(_pos(), "t") is True
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1


def test_alert_exception_never_escapes_protect(tmp_path):
    r = _runner(tmp_path)
    r._send_alert = lambda msg, **k: (_ for _ in ()).throw(
        RuntimeError("alert died"))
    assert r._protect_broker_position(_pos(), 100.0, "t") is True
    assert len(r.executor.modifies) == 1
    r2 = _runner(tmp_path / "b")
    r2._send_alert = r._send_alert
    r2.executor.modify_sl = lambda t, sl, tp=None: OrderResult(
        False, ticket=t, message="rej")
    assert r2._protect_broker_position(_pos(), 100.0, "t") is False


def test_set_protection_exception_never_escapes(tmp_path):
    r = _runner(tmp_path)
    assert r._adopt_broker_position(
        _pos(sl=95.0, tp=110.0), "t") is True
    r.tick_manager.set_protection = lambda *a, **k: (
        _ for _ in ()).throw(RuntimeError("tick died"))
    assert r._protect_broker_position(_pos(), 100.0, "t") is True
    assert len(r.executor.modifies) == 1
    assert any("set_protection" in n or "tick" in n
               for n in r.notes)


def test_partial_tick_adopt_exception_still_protects(tmp_path):
    r = _runner(tmp_path)
    orig_adopt = r.tick_manager.adopt

    def partial(**kw):
        orig_adopt(**kw)
        raise RuntimeError("adopt died after tracking")

    r.tick_manager.adopt = partial
    assert r._adopt_broker_position(_pos(), "t") is True
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1


def test_tick_adopt_runtime_error_named_refusal(tmp_path):
    r = _runner(tmp_path)
    r.tick_manager.adopt = lambda **kw: (_ for _ in ()).throw(
        RuntimeError("tick died"))
    assert r._adopt_broker_position(_pos(), "t") is False
    assert any("REFUSED" in n for n in r.notes)


def test_atr_seam_exception_abstains_alerted(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: (_ for _ in ()).throw(
        RuntimeError("atr died"))
    assert r._protect_broker_position(_pos(), 100.0, "t") is False
    assert r.executor.modifies == []
    assert any("UNPROTECTED" in a for a in r.alerts)


def test_foreign_noted_bad_set_still_protect_only(tmp_path):
    r = _runner(tmp_path)
    r._adoption_atr = lambda symbol: 0.001

    class BadSet(set):
        def __contains__(self, x):
            raise RuntimeError("set died")

    r._foreign_magic_noted = BadSet()
    row = _pos(symbol="EURUSD", entry_price=1.1)
    assert r._adopt_broker_position(row, "t") is False
    assert len(r.executor.modifies) == 1  # protected, not managed
    assert r.tick_manager.position(7) is None
    assert any("protect-only" in n for n in r.notes)


# (5) aliased / dying containers, duplicate rows -------------------
def test_aliased_position_container_mutation_skips_nothing(
        tmp_path):
    r = _runner(tmp_path)
    rows = [_pos(ticket=7), _pos(ticket=8)]
    r.executor._positions = rows
    r.executor.positions = lambda symbol=None: rows
    orig = r.executor.modify_sl

    def mut(t, sl, tp=None):
        rows.clear()  # callback mutates the broker container
        return orig(t, sl, tp)

    r.executor.modify_sl = mut
    r._adopt_existing(r.executor)
    assert r.tick_manager.position(7) is not None
    assert r.tick_manager.position(8) is not None


def test_aliased_pending_container_mutation_skips_nothing(
        tmp_path):
    r = _runner(tmp_path)
    rows = [_pending(r, ticket=55), _pending(r, ticket=56)]
    r.executor._pendings = rows
    r.executor.pending_orders = lambda symbol=None: rows
    orig_track = r._track_pending_order

    def mut(order, **kw):
        rows.clear()
        return orig_track(order, **kw)

    r._track_pending_order = mut
    r._adopt_existing_pending(r.executor)
    assert sorted(r._pending_orders) == [55, 56]


def test_signature_double_read_flip_adopted_as_signed(tmp_path):
    r = _runner(tmp_path)

    class Flip:
        symbol = "XAUUSD"
        volume = 0.01
        sl = 95.0
        tp = 110.0
        magic = 0
        alert_id = ""
        ticket = 7

        def __init__(self):
            self.n = {}

        def _g(self, k, good, bad):
            self.n[k] = self.n.get(k, 0) + 1
            return good if self.n[k] <= 1 else bad

        @property
        def direction(self):
            return self._g("d", 1, -1)

        @property
        def entry_price(self):
            return self._g("e", 100.0, 200.0)

    r.executor._positions = [Flip()]
    r._adopt_existing(r.executor)
    tracked = r.tick_manager.position(7)
    assert tracked is not None
    assert tracked.direction == 1
    assert tracked.entry_price == 100.0


def test_junk_first_duplicate_never_blocks_valid_row(tmp_path):
    r = _runner(tmp_path)
    junk = _pos(direction=2, entry_price=100.0)
    valid = _pos()
    r.executor._positions = [junk, valid]
    r._adopt_existing(r.executor)
    assert r.tick_manager.position(7) is not None
    assert len(r.executor.modifies) == 1  # valid row protected


def test_duplicate_magic_conflict_named(tmp_path):
    r = _runner(tmp_path)
    engine = _pos(sl=95.0, tp=None, magic=r.cfg.magic)
    manual = _pos(sl=95.0, tp=None, magic=0)
    r.executor._positions = [engine, manual]
    r._adopt_existing(r.executor)
    assert any("conflict" in n.lower() for n in r.notes)
    assert r.alerts


def test_respelled_protect_slot_keys_honor_backoff(tmp_path):
    r = _runner(tmp_path)
    r._protect_state = {(7, "XAUUSD", 1, 100.0): {
        "Attempts": 3, "Next_Ts": time.monotonic() + 9999,
        "Alerted": True}}
    assert r._protect_broker_position(_pos(), 100.0, "t") is False
    assert r.executor.modifies == []
    assert r.alerts == []


def test_live_map_dressed_ticket_and_conflict_alert(tmp_path):
    r = _runner(tmp_path)
    r.executor._positions = [
        _pos(ticket=np.int64(7), sl=95.0, tp=110.0),
        _pos(ticket=7, direction=-1, entry_price=200.0,
             sl=None, tp=None)]
    live = r._live_positions_map()
    assert list(live) == [7]
    assert live[7].direction == 1
    assert any("duplicate" in n for n in r.notes)
    assert r.alerts  # conflicting duplicate is owner-visible


# (6) composed strict-fake rehearsal -------------------------------
def test_composed_order7b_rehearsal(tmp_path):
    r = _runner(tmp_path)
    r._last_tick = {"mid": 3718.0, "bid": 3717.9, "ask": 3718.1,
                    "spread": 0.2}
    r._adoption_atr = lambda symbol: Decimal(10)
    manual = _pos(ticket=np.int64(7), direction=np.int64(-1),
                  entry_price=Decimal(3700), magic=np.int64(0),
                  volume=Decimal("0.01"))
    foreign = _pos(ticket=8, symbol="EURUSD", entry_price=1.1,
                   sl=Decimal("1.09"), tp=Decimal("1.12"))
    r.executor._positions = [manual, foreign]
    r._adopt_existing(r.executor)
    assert r.tick_manager.position(7) is not None
    assert r.tick_manager.position(8) is None  # protect-only
    assert len(r.executor.modifies) == 1  # manual only; foreign ok
    _t, sl, tp = r.executor.modifies[0]
    assert sl > 3718.0 and tp < 3700.0
    # Pending for the manual ticket is a fill-transition row:
    # never double-tracked.  A real engine pending adopts.
    r.executor._pendings = [_pending(r, ticket=7), _pending(r)]
    r._adopt_existing_pending(r.executor)
    assert list(r._pending_orders) == [55]
    # Idempotent re-adoption: no new modifies.
    r.executor._positions = [
        _pos(direction=-1, entry_price=3700.0, sl=sl, tp=tp)]
    r._adopt_existing(r.executor)
    assert len(r.executor.modifies) == 1
