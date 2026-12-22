"""Exec round12 slice B: runner dispatch audit.

NEW shapes beyond round11: plain-English / nested-wrapper
dissent beside the judged candidate (side/action/bias,
eligibility synonyms, symbol/magic synonyms, identity
wrappers), the same dissent in feed/tick/account/book at
dispatch (environment/paper/funded account vocabulary,
nested account wrappers, disconnected feed, book rows
dissenting from their direction), callback TOCTOU rebinding
the dispatch locks/inflight/journal/desk/health and the
account vocabulary itself, generator/set dissent in
funnel/runner records, huge entry_bar, and honest-field
overreach (session_*/pin_bar compounds refused as twins —
battery76 shape).  Every degenerate fails closed named;
honest owner payloads still place.  Scratch only.
"""
import threading
from types import SimpleNamespace as NS

import pytest
from test_order6a_lane_audit import PB, _gate_runner, _live_runner, _live_sig, _req

from goldenswing.execution import funnel as fn
from goldenswing.execution import validity
from goldenswing.execution.executor import OrderResult, Position
from goldenswing.execution.mt5_runner import _respelled_twin_fields
from goldenswing.execution.runner import _dispatch_ok, _signal_ok


def _place(tmp_path, mutate=None, sig=None):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = sig or _live_sig()
    if mutate:
        mutate(r, sig)
    stats = {}
    r._place_live_order(PB, sig, stats)
    return r, stats


# ------------------------------------------- candidate dissent
@pytest.mark.parametrize("key,value", [
    ("side", "sell"), ("action", "sell"),
    ("trade_side", "short"), ("bias", "bearish"),
    ("long_short", "short"), ("buy_sell", "sell"),
    ("session_direction", -1), ("kind", "sell"),
    ("eligible", False), ("is_eligible", False),
    ("can_execute", False), ("execution_allowed", False),
    ("tradable", False), ("valid", False),
    ("stale", True), ("expired", True), ("warmup", True),
    ("historical", True), ("replay", True),
    ("symbol", "EURUSD"), ("instrument", "EURUSD"),
    ("magic", 999999), ("magic_number", 999999),
    ("demo", False), ("is_live", True),
    ("environment", "live"), ("stop_loss", 1500.0),
    ("take_profit", 1900.0),
    ("nested", {"direction": -1}),
    ("signal", {"direction": -1}),
    ("candidate", {"side": "sell"}),
    ("order", {"direction": -1}),
    ("execution", {"direction": -1}),
    ("execution_intent", {"direction": -1}),
    ("details", {"side": "sell"}),
    ("meta", {"direction": -1}),
    ("wrapper", {"eligible": False}),
    ("payload", {"action": "sell"}),
])
def test_candidate_plain_nested_dissent_refused(tmp_path, key, value):
    r, stats = _place(
        tmp_path, lambda r, s: setattr(s, key, value))
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


def test_candidate_agreeing_synonyms_still_place(tmp_path):
    def mut(r, s):
        s.side = "buy"
        s.bias = "bullish"
        s.symbol = r.cfg.symbol
        s.magic = r.cfg.magic
        s.eligible = True
        s.nested = {"direction": 1}
        # Evidence context is not identity: a countertrend
        # HTF read in live_context is honest.
        s.live_context = {"direction": -1, "bias": 0}

    r, stats = _place(tmp_path, mut)
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1


def test_honest_session_pin_fields_place(tmp_path):
    # Battery76 shape: session_score / pin_bar_score compound-
    # matched score and every honest candidate refused.
    def mut(r, s):
        s.session_label = "london"
        s.session_bucket = "ny"
        s.session_high = 2010.0
        s.session_low = 1990.0
        s.session_score = 80
        s.session_direction = 1
        s.pin_bar = True
        s.pin_bar_score = 9
        s.pin_bar_bullish = True
        s.sweep_index = 90
        s.planned_targets = [2030.0]

    r, stats = _place(tmp_path, mut)
    assert len(r.executor.orders) == 1
    assert stats.get("executed", 0) == 1
    assert _respelled_twin_fields(
        NS(session_score=80, pin_bar_score=9,
           session_direction=1),
        ("direction", "score", "index")) == []


def test_huge_entry_bar_refused_named(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    stats = {}
    r._place_live_order(PB, _live_sig(), stats,
                        entry_bar=10 ** 400)
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


# ------------------------------------------------ feed / tick
@pytest.mark.parametrize("key,value", [
    ("is_connected", False), ("connected", False),
    ("market_status", "closed"), ("state", "closed"),
    ("status", "offline"), ("trading_allowed", False),
    ("can_trade", False), ("symbol", "EURUSD"),
    ("environment", "live"), ("demo", False),
    ("is_live", True), ("open", False), ("is_open", False),
    ("stale", True),
])
def test_feed_plain_dissent_refused(tmp_path, key, value):
    r, _stats = _place(
        tmp_path, lambda r, s: setattr(r.feed, key, value))
    assert r.executor.orders == []


@pytest.mark.parametrize("key,value", [
    ("symbol", "EURUSD"), ("stale", True), ("closed", True),
])
def test_tick_plain_dissent_refused(tmp_path, key, value):
    r, _stats = _place(
        tmp_path, lambda r, s: r._last_tick.update({key: value}))
    assert r.executor.orders == []


# ---------------------------------------------------- account
_BASE_ACCT = {"trade_mode": 0, "equity": 67500.0,
              "balance": 67500.0, "free_margin": 67500.0,
              "margin": 0.0}


def _gated(tmp_path, acct):
    r = _gate_runner(tmp_path)
    r.feed = NS(account_state=lambda: acct)
    return r, r._place_order_gated(r.executor, _req())


@pytest.mark.parametrize("extra", [
    {"environment": "live"}, {"environment": "production"},
    {"env": "prod"}, {"account_env": "live"},
    {"account_kind": "real"}, {"kind": "live"},
    {"type": "live"}, {"classification": "real"},
    {"funding": "real money"}, {"funded": True},
    {"is_funded": True}, {"mainnet": True},
    {"production": True}, {"paper": False},
    {"is_paper": False}, {"simulated": False},
    {"virtual": False}, {"practice": False},
    {"sandbox": False}, {"test_account": False},
    {"account": {"trade_mode": 2}},
    {"data": {"trade_mode": 2}},
    {"result": {"demo": False}},
    {"state": {"is_live": True}},
    {"details": {"environment": "live"}},
    {"leverage": 10 ** 400}, {"leverage": "2000"},
    {"margin_level": "junk"}, {"margin_level": -5.0},
    {"stop_out": True},
])
def test_account_plain_nested_dissent_refused(tmp_path, extra):
    r, res = _gated(tmp_path, {**_BASE_ACCT, **extra})
    assert res.ok is False and r.executor.orders == []


def test_account_honest_vocabulary_still_places(tmp_path):
    acct = {**_BASE_ACCT, "environment": "demo",
            "paper": True, "simulated": True,
            "funded": False, "account_kind": "demo",
            "leverage": 2000, "margin_level": 0.0,
            "account": {"trade_mode": 0}}
    r, res = _gated(tmp_path, acct)
    assert res.ok is True and len(r.executor.orders) == 1


def test_account_vocab_rebind_in_callback_refused(tmp_path):
    # The account_state callback rebinds the module synonym
    # vocabulary to empty, then returns a live-dissent
    # account: the send gate judged with the rebound vocab.
    import goldenswing.execution.mt5_runner as mr

    r = _gate_runner(tmp_path)
    saved = mr._ACCT_SYNONYM_FIELDS

    def acct():
        mr._ACCT_SYNONYM_FIELDS = ()
        return {**_BASE_ACCT, "is_live": True,
                "environment": "live"}

    r.feed = NS(account_state=acct)
    try:
        res = r._place_order_gated(r.executor, _req())
    finally:
        mr._ACCT_SYNONYM_FIELDS = saved
    assert res.ok is False and r.executor.orders == []


# ------------------------------------------------------- book
def test_book_row_side_dissent_refused_at_send(tmp_path):
    r = _gate_runner(tmp_path)
    row = NS(ticket=501, symbol="XAUUSD", direction=1,
             side="sell", volume=0.04, entry_price=2000.0,
             sl=1990.0, magic=r.cfg.magic)
    r.executor.positions = lambda symbol=None: [row]
    res = r._place_order_gated(r.executor, _req())
    assert res.ok is False and r.executor.orders == []


def test_pending_book_dissent_refused(tmp_path):
    def mut(r, s):
        r._pending_orders = {
            301: NS(is_layer=False, direction=1, level=1900.0,
                    side="sell")}

    r, _stats = _place(tmp_path, mut)
    assert r.executor.orders == []


# ------------------------------------------- callback TOCTOU
def _desk_flip(tmp_path, flip, nested=False):
    r = _live_runner(tmp_path, lambda req, out: out)
    orig = r._desk_evaluate_order
    done = []

    def desk(pb, s, **kw):
        flip(r, s)
        if nested and not done:
            done.append(True)
            r._place_live_order(PB, _live_sig(), {})
        return orig(pb, s, **kw)

    r._desk_evaluate_order = desk
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    return r, stats


def test_desk_rebind_locks_nested_dispatch_once(tmp_path):
    def flip(r, s):
        r._order_dispatch_lock = threading.Lock()
        r._layer_dispatch_lock = threading.Lock()
        r._mutation_lock = threading.RLock()
        r._order_dispatch_active = False

    r, _stats = _desk_flip(tmp_path, flip, nested=True)
    # Exactly one order total, and it is not the nested
    # unjudged one plus the outer judged one.
    assert len(r.executor.orders) <= 1


@pytest.mark.parametrize("flip", [
    lambda r, s: setattr(r, "journal", NS(
        log_note=lambda *a, **k: None, records=list)),
    lambda r, s: setattr(r, "_desk", NS(
        close_active=lambda *a: None)),
    lambda r, s: setattr(r, "_health", NS(
        tick_state=lambda now: "live", live_era=False)),
    lambda r, s: setattr(r, "_pending_orders", {}),
    lambda r, s: setattr(r, "_foreign_positions", []),
    lambda r, s: setattr(s, "side", "sell"),
    lambda r, s: setattr(s, "score", 0.0),
    lambda r, s: setattr(s, "kind", "sell"),
    lambda r, s: setattr(r.cfg, "max_positions", 1),
    lambda r, s: setattr(r.cfg, "entry_gates_enabled", False),
])
def test_desk_rebind_identity_refused(tmp_path, flip):
    r, stats = _desk_flip(tmp_path, flip)
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


# ---------------------------------------------- runner records
@pytest.mark.parametrize("word", [
    "will not place", "cannot place", "unable to place",
    "no trade", "not traded", "not enough money",
    "market is closed", "suspended", "withdrawn",
    "annulled", "never sent", "did not place",
    "refusing", "rejection", "denial", "paper only",
    "mock", "hypothetical", "would place", "should place",
])
def test_dispatch_ok_plain_refusal_never_placed(word):
    msg = f"✅ {word} 0.04 lots @ 2000.00 (ticket 7001)"
    assert _dispatch_ok(NS(handled=True, message=msg)) is False


@pytest.mark.parametrize("extra", [
    {"status": "refused"}, {"ok": False},
    {"placed": False}, {"success": False},
    {"nested": {"handled": False}},
    {"side": "sell"},
])
def test_dispatch_ok_dissent_fields_never_placed(extra):
    res = NS(handled=True,
             message="✅ placed 0.04 lots @ 2000.00 "
                     "(ticket 7001)")
    for k, v in extra.items():
        setattr(res, k, v)
    assert _dispatch_ok(res) is False


@pytest.mark.parametrize("key,value", [
    ("side", "sell"), ("bias", "bearish"),
    ("eligible", False), ("can_execute", False),
    ("nested", {"direction": -1}),
])
def test_signal_ok_plain_dissent(key, value):
    sig = NS(direction=1, score=80.0, index=100)
    setattr(sig, key, value)
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False


def test_signal_ok_honest_fields_still_pass():
    sig = NS(direction=1, score=80.0, index=100,
             session_score=80, session_direction=1,
             pin_bar=True, pin_bar_score=9,
             sweep_index=90, planned_targets=[2030.0],
             side="buy")
    assert _signal_ok(sig, bar_t=100, n_bars=200) is True


# ------------------------------------------------------ funnel
_FILL = {"result": "accepted", "order_result": "filled"}


@pytest.mark.parametrize("extra", [
    {"can_execute": False}, {"tradable": False},
    {"valid": False}, {"stale": True}, {"expired": True},
    {"warmup": True}, {"historical": True},
    {"replay": True}, {"ok": False}, {"success": False},
    {"placed": False}, {"executed": False},
    {"submitted": False}, {"status": {"refused"}},
    {"nested": {"can_execute": False}},
    {"nested": {"status": {"refused"}}},
    {"status": (x for x in ["refused"])},
])
def test_funnel_plain_set_gen_dissent(extra):
    dec = {**_FILL, **extra}
    assert fn.decision_bucket(dec) != "ordered"
    term = fn.terminal_decision(dec)
    assert not (term["result"] == "accepted"
                and term["order_result"] == "filled")


def test_funnel_honest_fields_still_order():
    dec = {**_FILL, "session_score": 80, "pin_bar": True,
           "planned_targets": [2030.0], "sweep_index": 90}
    assert fn.decision_bucket(dec) == "ordered"


# ---------------------------------------------------- validity
def test_validity_ctx_side_dissent_kills():
    ctx = {"direction": 1, "level": 2000.0,
           "invalidation": 1990.0, "price": 2000.0,
           "atr": 10.0, "side": "sell"}
    ev = validity.gather_evidence(ctx)
    st = validity.ValidityState(prior=0.8)
    assert validity.rejudge(
        st, ev, validity.EvidenceWeights()).alive is False


def test_validity_huge_negative_force_kills():
    ev = [validity.Evidence("breach", -1.0, "", -10 ** 400)]
    st = validity.ValidityState(prior=0.8)
    assert validity.rejudge(
        st, ev, validity.EvidenceWeights()).alive is False


# ------------------------------------------------ composed owner
def test_composed_killzone_far_entry_rests_limit(tmp_path):
    def result(req, out):
        return OrderResult(True, ticket=out.ticket,
                           price=req.order_price,
                           volume=req.volume, retcode=10008)

    r = _live_runner(tmp_path, result)
    r._last_tick = {**(r._last_tick or {}), "mid": 3668.0,
                    "bid": 3667.85, "ask": 3668.15}
    sig = NS(direction=-1, score=80.0, entry_ref=3719.9,
             invalidation=3735.0, targets=[3650.0], atr=10.0,
             index=100, session_label="killzone",
             pin_bar=True, sweep_index=90,
             planned_targets=[3650.0])
    stats = {}
    pre = r._order_snapshot(stats)
    r._dispatch_order_or_layer(PB, sig, stats)
    assert len(r.executor.orders) == 1
    assert r.tick_manager.tickets() == []
    state = next(iter(r._pending_orders.values()))
    assert state.kind == "limit"
    assert state.level == pytest.approx(3719.9)
    assert r._order_outcome(stats, pre, holding=False) == (
        "placed_pending", None)


def test_composed_manual_short_adoption_room(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._adoption_atr = lambda symbol: 5.0
    manual = Position(ticket=401, symbol=r.cfg.symbol,
                      direction=-1, volume=0.04,
                      entry_price=3700.0, sl=None, tp=None,
                      magic=0, alert_id="")
    r.executor._positions.append(manual)
    mods = []
    orig = r.executor.modify_sl
    r.executor.modify_sl = lambda ticket, sl, tp=None: (
        mods.append((ticket, sl, tp)), orig(ticket, sl))[1]
    assert r._adopt_broker_position(
        manual, "reconcile", price=3718.0)
    _t, sl, tp = mods[-1]
    assert sl >= 3733.0 - 7.5
    assert (3700.0 - tp) >= 1.5 * (sl - 3700.0) - 1e-9
    assert r._order_room() is True


def test_layer_room_under_and_at_cap_named(tmp_path):
    # Under max_positions=3 with one held: base order.
    r = _live_runner(tmp_path, lambda req, out: out)
    r._pending_orders = {
        301: NS(is_layer=False, direction=1, level=1900.0)}
    assert r._order_room() is True
    stats = {}
    branch = r._dispatch_order_or_layer(PB, _live_sig(), stats)
    assert branch == "order"
    assert len(r.executor.orders) == 1
    # At cap: layer lane, skip named with exact guard+numbers.
    r2 = _live_runner(tmp_path, lambda req, out: out)
    r2._pending_orders = {
        i: NS(is_layer=False, direction=1, level=1900.0)
        for i in (301, 302, 303)}
    assert r2._order_room() is False
    stats2 = {}
    branch2 = r2._dispatch_order_or_layer(
        PB, _live_sig(), stats2)
    assert branch2 == "layer"
    assert r2.executor.orders == []
    refusal = r2._last_layer_refusal
    assert refusal["code"] == "layer.max_positions"
    assert "3/3" in refusal["reason"]
