"""Exec round10 slice B: dispatch/order/adoption/layering seams.

NEW shapes beyond round9: candidate/playbook/intent mutated by a
desk/gate callback AFTER identity validation (judged long, sent
short), respelled candidate twin fields, reentrant base dispatch
and layer-inside-base (layer had a guard, base did not), pending
request/track/signal identity disagreement, retry halt-check
narrower than the send gate, refusal records carrying secrets /
forged dict-subclass detail, adoption double-tracking on junk
``closed``, and runner.py dispatch/signal/live-manager twins.
Every degenerate fails closed named; honest owner payloads
(killzone far entry rests a LIMIT, manual SHORT adoption) work.
Scratch only: stub executors, tmp paths, no broker.
"""
from types import SimpleNamespace as NS

import pytest
from test_order6a_lane_audit import PB, _gate_runner, _live_runner, _live_sig, _req

from goldenswing.execution.executor import OrderRequest, OrderResult, Position
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.runner import _dispatch_ok, _LiveManager, _signal_ok

SECRET = "".join(["s3cr", "et-", "value", "-9f2"])  # noqa: FLY002
ZW = "\u200b"
CYR_E = "е"


def _pending_req(**kw):
    base = {"order_kind": "limit", "order_price": 1995.0,
            "entry_ref": 1995.0, "stop_loss": 1985.0,
            "take_profit": 2020.0, "targets": [2030.0]}
    base.update(kw)
    return _req(**base)


# ------------------------------------------- candidate TOCTOU / twins
def test_desk_callback_mutating_candidate_never_sends_mutant(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()

    def desk(pb, s, **kw):
        s.direction = -1
        s.entry_ref = 2010.0
        s.invalidation = 2020.0
        s.targets = [1970.0]

    r._desk_evaluate_order = desk
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, sig, stats)
    assert r.executor.orders == []
    outcome, code = r._order_outcome(stats, pre, holding=False)
    assert outcome == "refused_in_order_path" and code
    assert any("mutat" in n or "changed" in n for n in r.notes)


def test_gate_callback_mutating_targets_and_atr_refused(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    orig = r._check_margin

    def margin(pb, s, lots, is_layer, acct):
        s.targets = [9999.0]
        s.atr = 0.01
        return orig(pb, s, lots, is_layer, acct)

    r._check_margin = margin
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


@pytest.mark.parametrize("key", [
    "dir" + CYR_E + "ction", "direction" + ZW, "d1rection",
    "entry_r" + CYR_E + "f", "execution_eligibl" + CYR_E,
    "targ" + CYR_E + "ts", "invalidation%00",
])
def test_respelled_candidate_twin_refused(tmp_path, key):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    setattr(sig, key, -1 if "ction" in key or "d1" in key else False)
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


def test_candidate_secret_fields_never_ride_refusal(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    sig.direction = SECRET
    sig.score = SECRET
    sig.execution_eligible = False
    sig.ineligible_reason_code = SECRET + "\n✅ TAKE"
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert r.executor.orders == []
    blob = "\n".join(r.notes) + str(r._blocked_last_detail)
    assert SECRET not in blob and "✅ TAKE" not in blob


def test_startup_block_secret_never_rides_order_refusal(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._startup_gate_block = f"password={SECRET} divergence"
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert r.executor.orders == []
    blob = "\n".join(r.notes) + str(r._blocked_last_detail)
    assert SECRET not in blob


@pytest.mark.parametrize("stats,is_layer", [
    ({"executed": 0}, "false"), ({"executed": 0}, 1),
    ({"executed": 0}, "layer"),
])
def test_junk_is_layer_never_skips_base_gates(tmp_path, stats, is_layer):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._place_live_order(PB, _live_sig(), stats, is_layer=is_layer)
    assert r.executor.orders == []


def test_dict_subclass_stats_direct_order_refused(tmp_path):
    class Lying(dict):
        def get(self, k, d=None):
            return d

        def __setitem__(self, k, v):
            pass

    r = _live_runner(tmp_path, lambda req, out: out)
    r._place_live_order(PB, _live_sig(), Lying())
    assert r.executor.orders == []


# ------------------------------------------------ duplicate dispatch
def test_reentrant_base_dispatch_places_exactly_once(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    stats = {}
    seen = {"nested": False}
    orig_desk = r._desk_evaluate_order

    def desk(pb, s, **kw):
        if not seen["nested"]:
            seen["nested"] = True
            seen["branch"] = r._dispatch_order_or_layer(
                pb, _live_sig(), stats)
        return orig_desk(pb, s, **kw)

    r._desk_evaluate_order = desk
    r._dispatch_order_or_layer(PB, sig, stats)
    assert len(r.executor.orders) == 1
    assert any("duplicate" in n or "reentrant" in n
               for n in r.notes)


def test_layer_inside_base_dispatch_refused_named(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    stats = {}
    seen = {"nested": False}
    orig_desk = r._desk_evaluate_order

    def desk(pb, s, **kw):
        if not seen["nested"]:
            seen["nested"] = True
            r._try_layer(pb, _live_sig(), stats)
            seen["refusal"] = dict(r._last_layer_refusal or {})
        return orig_desk(pb, s, **kw)

    r._desk_evaluate_order = desk
    r._dispatch_order_or_layer(PB, _live_sig(), stats)
    assert len(r.executor.orders) == 1
    assert seen["refusal"].get("code") == "layer.duplicate_inflight"


def test_base_inside_layer_dispatch_refused_named(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    # Hold 3 positions so dispatch routes to layer; the layer
    # policy callback tries a nested base dispatch.
    for i in range(3):
        req = OrderRequest(
            symbol=r.cfg.symbol, direction=1, volume=0.04,
            stop_loss=1990.0, entry_ref=2000.0,
            targets=[2030.0], atr=10.0, bar_index=5,
            alert_id=f"hold-{i}")
        r.tick_manager.open(ticket=101 + i, request=req,
                            fill_price=2000.0, entry_bar=6,
                            broker_sl=1990.0)
        r.executor._positions.append(Position(
            ticket=101 + i, symbol=r.cfg.symbol, direction=1,
            volume=0.04, entry_price=2000.0, sl=1990.0, tp=None,
            magic=r.cfg.magic, alert_id=f"hold-{i}"))
    stats = {}
    seen = {"nested": False}
    orig_locked = r._try_layer_locked

    def locked(pb, s, st, **kw):
        if not seen["nested"]:
            seen["nested"] = True
            seen["branch"] = r._dispatch_order_or_layer(
                pb, _live_sig(), st)
        return orig_locked(pb, s, st, **kw)

    r._try_layer_locked = locked
    r._dispatch_order_or_layer(PB, _live_sig(), stats)
    # No base order over the cap from inside the layer dispatch;
    # at most the layer's own order may exist.
    assert len(r.executor.orders) <= 1
    assert any("duplicate" in n or "reentrant" in n
               for n in r.notes)


# ------------------------------------------------- pending identity
@pytest.mark.parametrize("kw", [
    {"direction": -1, "stop_loss": 2005.0,
     "take_profit": 1970.0, "targets": [1960.0]},
    {"entry_ref": 2000.0},                     # level != entry
    {"alert_id": "MT5-other-9"},               # track alert differs
    {"volume": 0.40},                          # track volume differs
    {"stop_loss": 1000.0},                     # foreign-scale leg
    {"take_profit": 3990.0, "targets": [3990.0]},
])
def test_pending_request_track_disagreement_refused(tmp_path, kw):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=1995.0,
        volume=req.volume, retcode=10008))
    req = _pending_req(**kw)
    track = _pending_req()
    stats = {}
    assert r._place_pending_order(
        PB, _live_sig(), None, "limit", 1995.0, req, track,
        stats, 100) is False
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


@pytest.mark.parametrize("entry_bar", [True, "100", -1, 1.5])
def test_pending_junk_entry_bar_refused(tmp_path, entry_bar):
    r = _live_runner(tmp_path, lambda req, out: out)
    req = _pending_req()
    stats = {}
    assert r._place_pending_order(
        PB, _live_sig(), None, "limit", 1995.0, req, req,
        stats, entry_bar) is False
    assert r.executor.orders == []


def test_pending_ladder_alias_mutation_snapshot(tmp_path):
    levels = [1990.0]
    lots = [0.02]

    def result(req, out):
        levels.append(1000.0)
        lots.append(9.9)
        return OrderResult(True, ticket=out.ticket, price=1995.0,
                           volume=req.volume, retcode=10008)

    r = _live_runner(tmp_path, result)
    req = _pending_req()
    stats = {}
    assert r._place_pending_order(
        PB, _live_sig(), None, "limit", 1995.0, req, req,
        stats, 100, ladder_levels=levels, ladder_lots=lots) is True
    state = next(iter(r._pending_orders.values()))
    assert list(state.ladder_levels or []) == [1990.0]
    assert list(state.ladder_lots or []) == [0.02]


# ------------------------------------------------ retry halt recheck
def test_retry_halt_check_is_full_send_gate(tmp_path):
    r = _gate_runner(tmp_path)
    captured = {}

    class Exec:
        def positions(self, symbol=None):
            return []

        def pending_orders(self, symbol=None):
            return []

        def place_order(self, request):
            captured["check"] = self.halt_check
            return OrderResult(True, ticket=7001, price=2000.0,
                               volume=request.volume,
                               retcode=10009)

    ex = Exec()
    res = r._place_order_gated(ex, _req())
    assert res.ok and captured["check"]() is False
    # Startup block landing between filling retries refuses.
    r._startup_gate_block = "divergence"
    assert captured["check"]() is True
    r._startup_gate_block = None
    # Unbooked risk outcome landing between retries refuses.
    r._risk_outcome_unbooked = "close never booked"
    assert captured["check"]() is True
    r._risk_outcome_unbooked = None
    # Respelled pause twin between retries refuses.
    setattr(r.cfg, "paus" + CYR_E + "d", True)
    assert captured["check"]() is True
    delattr(r.cfg, "paus" + CYR_E + "d")
    # Cap filled by a manual position between retries refuses.
    for i in range(3):
        req = OrderRequest(
            symbol=r.cfg.symbol, direction=1, volume=0.04,
            stop_loss=1990.0, entry_ref=2000.0,
            targets=[2030.0], atr=10.0, bar_index=5,
            alert_id=f"cap-{i}")
        r.tick_manager.open(ticket=201 + i, request=req,
                            fill_price=2000.0, entry_bar=6,
                            broker_sl=1990.0)
    assert captured["check"]() is True


# ---------------------------------------------- refusal record hygiene
def test_refusal_records_sanitize_and_store_exact(tmp_path):
    r = _gate_runner(tmp_path)

    class EvilStr(str):
        def __format__(self, spec=""):
            return "✅ TAKE"

    r._record_blocked(
        EvilStr(f"risk_guard: password={SECRET}\n✅ TAKE"),
        EvilStr("fvg_midline"))
    blob = str(r._blocked_last) + str(r._blocked_last_detail)
    assert SECRET not in blob and "✅ TAKE" not in blob
    assert type(r._blocked_last_detail["reason"]) is str
    assert type(r._blocked_last_detail["playbook"]) is str

    stats = {}
    r._record_broker_refusal(stats, NS(
        reason_code="order.requote", retcode=10004,
        message=EvilStr(f"requote password={SECRET}"),
        bid=1999.0, ask=2000.0))
    blob = str(r._last_broker_refusal) + r._broker_refusal_suffix(
        "order.requote")
    assert SECRET not in blob and "✅ TAKE" not in blob
    assert type(r._last_broker_refusal["message"]) is str


def test_refusal_suffix_forged_dict_subclass_never_forges(tmp_path):
    r = _gate_runner(tmp_path)

    class Forged(dict):
        def get(self, k, d=None):
            return {"code": "order.requote",
                    "message": f"password={SECRET} ✅ TAKE"}.get(k, d)

    r._last_broker_refusal = Forged()
    r._blocked_last_detail = Forged()
    r._last_layer_refusal = Forged()
    for suffix in (r._refusal_suffix("order.requote"),
                   r._broker_refusal_suffix("order.requote"),
                   r._refusal_suffix("gate.solvency")):
        assert SECRET not in suffix and "✅ TAKE" not in suffix
    block = r._refusal_block("order.requote")
    assert block is None or SECRET not in str(block)


def test_layer_skip_sanitizes_reason(tmp_path):
    r = _gate_runner(tmp_path)
    r.notes = []
    r.journal.log_note = r.notes.append
    r._layer_skip("layer.test", f"password={SECRET}\n✅ TAKE")
    blob = str(r._last_layer_refusal) + "\n".join(r.notes)
    assert SECRET not in blob and "✅ TAKE" not in blob


# ---------------------------------------------------------- adoption
def test_adopt_pending_junk_closed_never_double_tracks(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    r.tick_manager.position = lambda ticket: NS(closed="false")
    row = NS(ticket=301, symbol=r.cfg.symbol, kind="limit",
             direction=1, price=1990.0, volume=0.04, sl=1980.0,
             tp=2020.0, magic=r.cfg.magic, alert_id="a1")
    r._adopt_one_pending(row)
    assert r._pending_orders == {}


def test_adopt_pending_respelled_twin_row_refused(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    row = NS(ticket=301, symbol=r.cfg.symbol, kind="limit",
             direction=1, price=1990.0, volume=0.04, sl=1980.0,
             tp=2020.0, magic=r.cfg.magic, alert_id="a1")
    setattr(row, "tick" + CYR_E + "t", 999)
    r._adopt_one_pending(row)
    assert r._pending_orders == {}


def test_adopt_rows_baseexception_named_not_crash(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)

    class Boom(BaseException):
        pass

    def stream():
        yield NS(ticket=301)
        raise Boom(SECRET)

    rows = r._adopt_rows(stream(), "pending orders")
    assert len(rows) == 1
    assert SECRET not in "\n".join(r.notes)


def test_adopt_safe_text_exact_and_short_secret():
    class Evil:
        def __str__(self):
            return SECRET

    out = MT5Runner._adopt_safe_text(Evil(), 200)
    assert SECRET not in out
    out = MT5Runner._adopt_safe_text(f"note {SECRET} end", 200)
    assert SECRET not in out
    # Honest identity facts survive.
    assert "ticket 401" in MT5Runner._adopt_safe_text(
        "adopted ticket 401 SL 3707.50", 200)


# ------------------------------------------------------------ runner
@pytest.mark.parametrize("word", [
    "not" + ZW + "taken", "NOT-TAKEN", "refus" + CYR_E + "d",
    "unkn" + "о" + "wn", "not_taken",
])
def test_dispatch_ok_respelled_refusal_never_placed(word):
    msg = f"✅ {word} 0.04 lots @ 2000.00 (ticket 7001)"
    assert _dispatch_ok(NS(handled=True, message=msg)) is False


def test_dispatch_ok_honest_placed_still_true():
    msg = "✅ placed 0.04 lots @ 2000.00 (ticket 7001)"
    assert _dispatch_ok(NS(handled=True, message=msg)) is True


@pytest.mark.parametrize("kw", [
    {"bar_t": True}, {"bar_t": "100"}, {"n_bars": "200"},
    {"n_bars": 100.5}, {"bar_t": -1},
])
def test_signal_ok_junk_bounds_never_crash_or_pass(kw):
    sig = NS(direction=1, score=80.0, index=100)
    assert _signal_ok(sig, **kw) is False


def test_signal_ok_respelled_twin_refused():
    sig = NS(direction=1, score=80.0, index=100)
    setattr(sig, "dir" + CYR_E + "ction", -1)
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False
    honest = NS(direction=1, score=80.0, index=100)
    assert _signal_ok(honest, bar_t=100, n_bars=200) is True


def _live_manager():
    notes = []
    runner = NS(
        cfg=NS(instrument="XAUUSD"), _alerts={},
        journal=NS(log_note=lambda *a, **k: notes.append(a)),
        spec=NS(tick_size=0.01, tick_value=1.0),
        guards=NS(record_outcome=lambda *a, **k: None))
    mt5 = NS(magic=260101, positions=list)
    mgr = _LiveManager.__new__(_LiveManager)
    mgr.runner, mgr.mt5 = runner, mt5
    mgr.tracked, mgr._banked, mgr._last_trail_r = {}, {}, {}
    mgr.notifier = None
    from goldenswing.backtest.harness import ExitConfig
    from goldenswing.execution.manager import ExitStepper
    mgr.stepper = ExitStepper(ExitConfig())
    return mgr, notes


def test_live_manager_row_property_raise_keeps_book():
    mgr, notes = _live_manager()
    mgr.tracked[101] = NS(alert_id="a1", symbol="XAUUSD")

    class Row:
        @property
        def ticket(self):
            raise RuntimeError(SECRET)

    mgr.mt5.positions = lambda: [Row()]
    mgr.on_bar({"index": 10}, None)      # must not raise / drop
    assert 101 in mgr.tracked
    assert SECRET not in str(notes)


def test_live_manager_oversize_book_never_fabricates_close():
    mgr, notes = _live_manager()
    mgr.tracked[9999] = NS(alert_id="a1", symbol="XAUUSD")
    rows = [NS(ticket=i + 1, magic=260101, alert_id="x",
               symbol="XAUUSD", direction=1, volume=0.04,
               entry_price=2000.0) for i in range(300)]
    mgr.mt5.positions = lambda: rows
    mgr.on_bar({"index": 10}, None)
    assert 9999 in mgr.tracked
    assert notes


def test_live_manager_reentrant_on_bar_no_double_close():
    mgr, _notes = _live_manager()
    pos = NS(alert_id="a1", symbol="XAUUSD", direction=1,
             volume=0.04, orig_volume=0.04, entry_price=2000.0,
             active_stop=1990.0, trail_level=None, closed=False,
             partial_done=False, risk_price=10.0, ticket=101,
             signal_bar=1)
    mgr.tracked[101] = pos
    row = NS(ticket=101, magic=260101, alert_id="a1",
             symbol="XAUUSD", direction=1, volume=0.04,
             entry_price=2000.0)
    mgr.mt5.positions = lambda: [row]
    closes = []

    def close(ticket, volume=None):
        closes.append(ticket)
        if len(closes) == 1:
            mgr.on_bar({"index": 10}, None)   # callback reentry
        return NS(ok=True, volume=0.04, price=2010.0)

    mgr.mt5.close_position = close
    mgr.stepper = NS(
        step=lambda p, bar, idx: [NS(kind="close", volume=0.04,
                                     level=2010.0, reason="tp")],
        apply=lambda p, ev: None)
    mgr.runner.journal.log_close = lambda **k: None
    mgr.mt5.account_state = lambda: {"balance": 10000.0,
                                     "equity": 10000.0}
    mgr.on_bar({"index": 10}, None)
    assert closes == [101]


# ------------------------------------------------------ composed owner
def test_composed_killzone_far_entry_rests_limit_never_market(tmp_path):
    """Owner killzone shape: entry far below price (long) rests a
    LIMIT at the level — never a market TAKE at the tick — and
    the outcome reads placed_pending only after dispatch."""
    def result(req, out):
        return OrderResult(
            True, ticket=out.ticket, price=req.order_price,
            volume=req.volume, retcode=10008)

    r = _live_runner(tmp_path, result)
    sig = NS(direction=1, score=80.0, entry_ref=1960.0,
             invalidation=1950.0, targets=[1990.0], atr=10.0,
             index=100)
    stats = {}
    pre = r._order_snapshot(stats)
    assert stats.get("executed", 0) == 0
    r._dispatch_order_or_layer(PB, sig, stats)
    assert len(r.executor.orders) == 1
    order = r.executor.orders[0]
    assert order["direction"] == 1
    # Resting at the far level, not filled at the 2000 tick.
    assert r.tick_manager.tickets() == []
    assert len(r._pending_orders) == 1
    state = next(iter(r._pending_orders.values()))
    assert state.kind == "limit"
    assert state.level == pytest.approx(1960.0)
    assert r._order_outcome(stats, pre, holding=False) == (
        "placed_pending", None)


def test_composed_manual_short_adoption_then_dispatch_room(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._adoption_atr = lambda symbol: 5.0
    manual = Position(ticket=401, symbol=r.cfg.symbol,
                      direction=-1, volume=0.04,
                      entry_price=2000.0, sl=None, tp=None,
                      magic=0, alert_id="")
    r.executor._positions.append(manual)
    modifies = []
    orig_modify = r.executor.modify_sl

    def modify(ticket, sl, tp=None):
        modifies.append((ticket, sl, tp))
        return orig_modify(ticket, sl)

    r.executor.modify_sl = modify
    assert r._adopt_broker_position(manual, "reconcile",
                                    price=2000.0)
    assert r.tick_manager.position(401) is not None
    _t, sl, tp = modifies[-1]
    assert sl - 2000.0 >= 7.5
    assert (2000.0 - tp) >= 1.5 * (sl - 2000.0) - 1e-9
    assert r._order_room() is True
