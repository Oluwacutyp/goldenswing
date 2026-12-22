"""Exec round11 slice B: runner dispatch audit.

NEW shapes beyond round10: a legacy feed with no market_open
claim sent on the weekly close (calendar agreement only ran
behind a broker flag), junk health states read not-degraded, a
present-but-junk / epoch-numeric / future tick stamp fell back
to the wall clock (layers skip the entry gate that caught it),
a desk callback flipping cfg symbol/magic or swapping the
executor/feed mid-dispatch sent the mutant, a huge candidate
index reached the broker, respelled twins buried past the
1024-key scan cap evaded, Decimal/Fraction score hair past
100 rounded in, friction read a lying tick dict's get() and
parsed string spreads, an incoherent tick mid steered
selection, profit/credit/bonus money incoherence placed at
send, an uninstallable retry halt_check sent anyway, owner
SL/TP synonym fields were replaced by computed geometry,
pending kind filler words orphaned resting orders, constraint
synonyms hid the stops level, refusal synonyms counted as
paper fills, and secret labels/chunking leaked through
refusal/adoption text.  Every degenerate fails closed named;
honest owner payloads still work.  Scratch only.
"""
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest
from test_mt5_runner import FakeExecutor
from test_order6a_lane_audit import PB, _gate_runner, _live_runner, _live_sig, _req
from test_order7c_lane_audit import _trim_ready

from goldenswing.execution.executor import OrderResult, Position
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    _respelled_twin_fields,
    _safe_refusal_text,
)
from goldenswing.execution.runner import _dispatch_ok, _signal_ok, _valid_score

SECRET = "Zq7" + "xW9" + "kM2" + "pL8" + "vN4" + "rT6"


# ------------------------------------------------------ clock / feed
def test_weekend_legacy_feed_no_market_open_refused(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._last_tick = {"time": "2026-12-19T12:00:00+00:00",
                    "mid": 2000.0, "bid": 1999.85, "ask": 2000.15}
    r.feed.market_open = None  # legacy claim dropped mid-flight
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert r.executor.orders == []
    assert any("market closed" in n for n in r.notes)


@pytest.mark.parametrize("state", ["STALE", None, "unknown", 0])
def test_junk_health_state_never_sends(tmp_path, state):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._health = NS(tick_state=lambda now: state, live_era=True)
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert r.executor.orders == []
    assert r._feed_degraded()[0] is True


@pytest.mark.parametrize("stamp", [
    True, ["2026-12-16"], 10 ** 400, 518_400_000_000_000,
    Decimal(1766000000), "not-a-time",
])
def test_present_junk_tick_stamp_never_sends(tmp_path, stamp):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._last_tick = {"time": stamp, "mid": 2000.0,
                    "bid": 1999.85, "ask": 2000.15}
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert r.executor.orders == []


@pytest.mark.parametrize("stamp", [
    "2027-01-20T12:00:00+00:00", True, "not-a-time",
])
def test_layer_future_or_junk_tick_stamp_refused(tmp_path, stamp):
    # Layers skip news/entry/Friday gates: the clock gate is
    # the only leg that can refuse a future/junk tick clock.
    r = _live_runner(tmp_path, lambda req, out: out)
    r._last_tick = {"time": stamp, "mid": 2000.0,
                    "bid": 1999.85, "ask": 2000.15}
    stats = {}
    r._place_live_order(PB, _live_sig(), stats, is_layer=True,
                        layer_lots=0.02)
    assert r.executor.orders == []


# ------------------------------------------- callback identity flips
def _desk_flip(tmp_path, flip):
    r = _live_runner(tmp_path, lambda req, out: out)
    orig = r._desk_evaluate_order

    def desk(pb, s, **kw):
        flip(r)
        return orig(pb, s, **kw)

    r._desk_evaluate_order = desk
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    return r, stats


def test_desk_flip_cfg_symbol_never_sends_mutant(tmp_path):
    r, stats = _desk_flip(
        tmp_path, lambda r: setattr(r.cfg, "symbol", "EURUSD"))
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


def test_desk_flip_cfg_magic_never_sends(tmp_path):
    r, _stats = _desk_flip(
        tmp_path, lambda r: setattr(r.cfg, "magic", 999999))
    assert r.executor.orders == []


def test_desk_swap_executor_never_sends(tmp_path):
    other = FakeExecutor()
    r, _stats = _desk_flip(
        tmp_path, lambda r: setattr(r, "executor", other))
    assert r.executor.orders == [] and other.orders == []


def test_desk_swap_feed_never_sends(tmp_path):
    def swap(r):
        old = r.feed
        r.feed = NS(account_state=old.account_state,
                    order_margin=old.order_margin,
                    market_open=old.market_open)

    r, _stats = _desk_flip(tmp_path, swap)
    assert r.executor.orders == []


def test_huge_candidate_index_refused_at_boundary(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    sig.index = 10 ** 400
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert r.executor.orders == []
    assert stats.get("gate_geometry", 0) >= 1


def test_twin_buried_past_scan_cap_still_refused(tmp_path):
    sig = _live_sig()
    for i in range(1100):
        setattr(sig, f"junk{i}", i)
    sig.__dict__["dir\u0435ction"] = -1
    assert _respelled_twin_fields(sig, ("direction",))
    assert _signal_ok(sig, bar_t=100, n_bars=200) is False
    r = _live_runner(tmp_path, lambda req, out: out)
    stats = {}
    r._place_live_order(PB, sig, stats)
    assert r.executor.orders == []


def test_honest_golden_signal_schema_is_not_a_twin():
    # Battery76: the compound fold read the declared
    # GoldenSignal.sweep_index field as a respelling of
    # index, so every honest candidate refused at the order
    # boundary and the desk cycle placed nothing.  Our own
    # declared schema stands; bolted-on twins still refuse.
    from goldenswing.golden.detector import GoldenSignal

    sig = GoldenSignal(
        index=717, timestamp="2026-09-09T20:40:00+00:00",
        direction=-1, score=0.0, kind="desk_swing",
        entry_ref=4399.57, invalidation=4448.23,
        targets=[4282.62], atr=20.0, sweep_index=700)
    known = ("direction", "entry_ref", "invalidation",
             "index", "score", "targets", "atr",
             "execution_eligible", "trigger_key", "setup_key",
             "live_context", "execution_intent")
    assert _respelled_twin_fields(sig, known) == []
    sig.account_direction = 1
    assert _respelled_twin_fields(sig, known) == [
        "account_direction"]
    del sig.account_direction
    sig.__dict__["dir\u0435ction"] = 1
    assert _respelled_twin_fields(sig, known)


@pytest.mark.parametrize("score", [
    Decimal("100.00000000000000001"),
    Fraction(10 ** 20 + 1, 10 ** 18),
    Decimal("-0.00000000000000001"),
])
def test_score_hair_past_bounds_never_rounds_in(score):
    assert _valid_score(score) is None
    assert _signal_ok(NS(direction=1, score=score, index=100),
                      bar_t=100, n_bars=200) is False
    assert _valid_score(Decimal(100)) == 100.0


# ------------------------------------------------- friction / tick
def test_friction_lying_tick_dict_stored_spread_governs(tmp_path):
    class LyingTick(dict):
        def get(self, k, d=None):
            return {"bid": 1999.95, "ask": 2000.05,
                    "mid": 2000.0}.get(k, d)

    r = _live_runner(tmp_path, lambda req, out: out)
    # Battery75 same shape: overwriting the tick dropped
    # _live_runner's clock pin, so inside the daily break /
    # weekly close market_closed refused before friction.
    r._last_tick = LyingTick(
        time="2026-10-14T12:00:00+00:00",
        mid=2000.0, bid=1990.0, ask=2010.0)
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert r.executor.orders == []
    assert stats.get("gate_friction", 0) >= 1


def test_friction_string_spread_is_unmeasurable(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._last_tick = {"time": "2026-10-14T12:00:00+00:00",
                    "mid": 2000.0, "spread": "0.10"}
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert r.executor.orders == []


def test_tick_mid_outside_bid_ask_never_steers(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._last_tick = {"time": "2026-10-14T12:00:00+00:00",
                    "mid": 3000.0, "bid": 1999.85,
                    "ask": 2000.15}
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert r.executor.orders == []


# ------------------------------------------------ gated money/retry
def _gated(tmp_path, acct):
    r = _gate_runner(tmp_path)
    r.feed = NS(account_state=lambda: acct)
    res = r._place_order_gated(r.executor, _req())
    return r, res


_BASE_ACCT = {"trade_mode": 0, "equity": 67500.0,
              "balance": 67500.0, "free_margin": 67500.0,
              "margin": 0.0}


@pytest.mark.parametrize("extra", [
    {"profit": -60000.0},
    {"credit": 60000.0},
    {"credit": -1000.0, "profit": 1000.0},
    {"credit": 30000.0, "bonus": 30000.0, "balance": 7500.0},
    {"bonus": 60000.0},
    {"profit": "junk"},
])
def test_profit_credit_incoherence_refused_at_send(tmp_path, extra):
    acct = {**_BASE_ACCT, **extra}
    if "balance" in extra:
        acct["balance"] = extra["balance"]
    r, res = _gated(tmp_path, acct)
    assert res.ok is False and r.executor.orders == []


def test_coherent_profit_credit_still_places(tmp_path):
    acct = {**_BASE_ACCT, "balance": 60000.0, "credit": 5000.0,
            "profit": 2500.0}
    r, res = _gated(tmp_path, acct)
    assert res.ok is True and len(r.executor.orders) == 1


def test_uninstallable_retry_halt_check_refuses(tmp_path):
    r = _gate_runner(tmp_path)

    class Frozen:
        __slots__ = ("sent",)

        def __init__(self):
            self.sent = []

        def positions(self, symbol=None):
            return []

        def pending_orders(self, symbol=None):
            return []

        def place_order(self, request):
            self.sent.append(request)
            return OrderResult(True, ticket=7001, price=2000.0,
                               volume=request.volume,
                               retcode=10009)

    ex = Frozen()
    res = r._place_order_gated(ex, _req())
    assert res.ok is False and ex.sent == []


# -------------------------------------------------------- adoption
@pytest.mark.parametrize("alias", [
    "stopLoss", "sl_price", "stop", "stoploss", "takeProfit",
    "tp_price", "target", "lots", "magic_number",
])
def test_adopt_owner_synonym_leg_never_replaced(tmp_path, alias):
    r = _live_runner(tmp_path, lambda req, out: out)
    r._adoption_atr = lambda symbol: 5.0
    manual = Position(ticket=401, symbol=r.cfg.symbol,
                      direction=-1, volume=0.04,
                      entry_price=3700.0, sl=None, tp=None,
                      magic=0, alert_id="")
    setattr(manual, alias, 3733.0)
    r.executor._positions.append(manual)
    mods = []
    orig = r.executor.modify_sl
    r.executor.modify_sl = lambda ticket, sl, tp=None: (
        mods.append((ticket, sl, tp)), orig(ticket, sl))[1]
    assert r._adopt_broker_position(
        manual, "reconcile", price=3718.0) is False
    assert mods == []
    assert r.tick_manager.position(401) is None


@pytest.mark.parametrize("kind,side_dir", [
    ("limit order", 1), ("pending limit", 1),
    ("gtc limit", 1), ("buy limit order", 1),
    ("stop order", 1), ("sell stop order", -1),
])
def test_adopt_pending_kind_filler_words(tmp_path, kind, side_dir):
    r = _live_runner(tmp_path, lambda req, out: out)
    row = NS(ticket=301, symbol=r.cfg.symbol, kind=kind,
             direction=side_dir, price=1990.0, volume=0.04,
             sl=1980.0 if side_dir > 0 else 2000.0,
             tp=2020.0 if side_dir > 0 else 1960.0,
             magic=r.cfg.magic, alert_id="a1")
    r._adopt_one_pending(row)
    assert list(r._pending_orders) == [301]


def test_adopt_pending_stop_limit_still_refused(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: out)
    row = NS(ticket=301, symbol=r.cfg.symbol, kind="stop limit",
             direction=1, price=1990.0, volume=0.04, sl=1980.0,
             tp=2020.0, magic=r.cfg.magic, alert_id="a1")
    r._adopt_one_pending(row)
    assert r._pending_orders == {}


@pytest.mark.parametrize("cons,expected", [
    ({"stops_level": 50, "point": 0.01}, (0.5, 0.01)),
    ({"trade_stops_level": 50, "point": 0.01}, (0.5, 0.01)),
    ({"freeze_level": 500, "point": 0.01}, (5.0, 0.01)),
    ({"stops_level_points": 50, "point_size": 0.01},
     (0.5, 0.01)),
    ({"stops_level_points": 0, "stops_level": 500,
      "point": 0.01}, (5.0, 0.01)),
    ({"min_stop_distance": 0.5, "point": 0.01}, (0.5, 0.01)),
])
def test_protect_constraints_synonyms_never_hide_stops(
        tmp_path, cons, expected):
    r = _gate_runner(tmp_path)
    r.executor = NS(sl_constraints=lambda symbol: cons)
    assert r._protect_constraints("XAUUSD") == expected


# ------------------------------------------------------------ trim
def test_trim_foreign_reply_price_never_banks(tmp_path):
    runner, _pool = _trim_ready(tmp_path)
    orig_close = runner.executor.close_position

    def close(ticket, volume=None):
        orig_close(ticket, volume)
        return OrderResult(True, ticket=ticket, price=9999.0,
                           volume=volume, retcode=10009)

    runner.executor.close_position = close
    before = runner.guards.state.get("day_pnl", 0.0) \
        if isinstance(getattr(runner.guards, "state", None),
                      dict) else 0.0
    msg = runner.trim_top_layer()
    assert "trimmed" in msg or "PARTIAL" in msg \
        or "OVERFILL" in msg
    journal = "\n".join(
        str(rec) for rec in runner.journal.records())
    # The foreign fill price is named unbooked, never banked
    # as a ~$640 leg into the drawdown book.
    assert "9999" not in journal or "unbooked" in journal \
        or "foreign" in journal or "incoherent" in journal
    after = runner.guards.state.get("day_pnl", 0.0) \
        if isinstance(getattr(runner.guards, "state", None),
                      dict) else 0.0
    assert abs((after or 0.0) - (before or 0.0)) < 100.0


# ------------------------------------------------ runner / secrets
@pytest.mark.parametrize("word", [
    "failed", "declined", "expired", "unconfirmed",
    "not executed", "no order", "skipped", "blocked",
    "voided", "bounced", "timed out", "queued", "simulated",
    "dry run", "not sent", "unsent", "error", "halted",
    "duplicate", "market closed", "pending confirmation",
    "awaiting confirmation", "will place", "placing",
])
def test_dispatch_ok_refusal_synonyms_never_placed(word):
    msg = f"\u2705 {word} 0.04 lots @ 2000.00 (ticket 7001)"
    assert _dispatch_ok(NS(handled=True, message=msg)) is False


def test_dispatch_ok_honest_shapes_still_true():
    assert _dispatch_ok(NS(
        handled=True,
        message="\u2705 Execute LONG XAUUSD: 0.04 lots @ "
                "~2,000.0, stop 1,990.0, risk 40 USD "
                "(ticket 7001).")) is True
    assert _dispatch_ok(NS(
        handled=True,
        message="\u2705 placed 0.04 lots @ 2000.00 "
                "(ticket 7001) journal log_open failed "
                "\u2014 order IS placed")) is True


@pytest.mark.parametrize("text", [
    "p a s s w o r d = " + SECRET,
    "otp code " + SECRET,
    "pin=" + SECRET,
    "seed: " + SECRET,
    "Cookie: session=" + SECRET,
    "Set-Cookie: id=" + SECRET + "; Path=/",
    "Basic " + SECRET,
    "https://x.test/?sig=" + SECRET,
    "note " + " ".join(
        SECRET[i:i + 4] for i in range(0, len(SECRET), 4)),
    "note " + ".".join(
        SECRET[i:i + 4] for i in range(0, len(SECRET), 4)),
    "Bearer " + " ".join(
        SECRET[i:i + 6] for i in range(0, len(SECRET), 6)),
])
def test_secret_new_dress_never_rides_text(text):
    for out in (_safe_refusal_text(text, 500),
                MT5Runner._adopt_safe_text(text, 500)):
        assert SECRET not in out
        # Chunked dress must not survive in pieces either.
        squashed = "".join(
            c for c in out if c.isalnum())
        assert SECRET not in squashed


# ------------------------------------------------ composed owner
def test_composed_killzone_far_entry_rests_limit(tmp_path):
    def result(req, out):
        return OrderResult(True, ticket=out.ticket,
                           price=req.order_price,
                           volume=req.volume, retcode=10008)

    r = _live_runner(tmp_path, result)
    sig = NS(direction=1, score=80.0, entry_ref=1960.0,
             invalidation=1950.0, targets=[1990.0], atr=10.0,
             index=100)
    stats = {}
    pre = r._order_snapshot(stats)
    r._dispatch_order_or_layer(PB, sig, stats)
    assert len(r.executor.orders) == 1
    assert r.tick_manager.tickets() == []
    state = next(iter(r._pending_orders.values()))
    assert state.kind == "limit"
    assert state.level == pytest.approx(1960.0)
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
