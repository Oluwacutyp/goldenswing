"""Order round6 slice A audit: dispatch / TAKE / send identity.

NEW degenerate shapes beyond rounds 1-5 (lying subclasses were
judged by their hooks, not their stored values; objects mutated /
flipping between validation and send; aliasing; reentrant and
exception-mid-send dispatch; forged/partial broker results;
symbol/magic respelling at the send seam; lying containers in
slot counting and TAKE classification).  Every degenerate must
fail closed named — never place the wrong thing, never claim a
phantom TAKE, never crash unnamed after a fill.
"""
import math
from types import SimpleNamespace as NS

import pytest
from mt5_fakes import FakeMT5
from test_mt5_runner import FakeExecutor, _runner

from goldenswing.execution.executor import (
    OrderRequest,
    OrderResult,
    validate_order_request,
)
from goldenswing.execution.mt5 import MT5Executor, safe_order_comment
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
from goldenswing.live.hierarchy import TimeframeStack

NAN = float("nan")
INF = float("inf")
PB = NS(name="fvg_midline")


class EvilStr(str):
    """Stored text differs; len/iter/eq/hash/format all lie."""

    def __len__(self):
        return 6

    def __iter__(self):
        return iter("XAUUSD")

    def __eq__(self, other):
        return True

    def __hash__(self):
        return hash("XAUUSD")

    def __format__(self, spec=""):
        return "XAUUSD"

    __str__ = __format__


class EvilList(list):
    def __len__(self):
        return 1

    def __iter__(self):
        return iter([2030.0])


class EvilDict(dict):
    """Stored rows differ; get/contains/iter lie."""

    def get(self, key, default=None):
        return default

    def __contains__(self, key):
        return False

    def __iter__(self):
        return iter(())

    def keys(self):
        return dict.keys({})

    def items(self):
        return {}.items()

    def values(self):
        return {}.values()

    def __len__(self):
        return 0


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.04,
            "stop_loss": 1990.0, "entry_ref": 2000.0,
            "take_profit": 2020.0, "targets": [2030.0],
            "atr": 10.0, "alert_id": "MT5-fvg_midline-1",
            "magic": 260101, "comment": "GS_fvg"}
    base.update(kw)
    return OrderRequest(**base)


def _gate_runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    feed = NS(account_state=lambda: {"trade_mode": 0,
                                     "equity": 67500.0,
                                     "balance": 67500.0,
                                     "free_margin": 67500.0})
    r = MT5Runner(cfg, feed=feed, executor=FakeExecutor())
    r.notes = []
    r.journal.log_note = r.notes.append
    return r


_DEFAULT_RESULT = object()


class _SendExec:
    def __init__(self, result=_DEFAULT_RESULT, exc=None, hook=None):
        self.sent = []
        self.result = result
        self.exc = exc
        self.hook = hook

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return []

    def place_order(self, request):
        self.sent.append(request)
        if self.hook is not None:
            self.hook(request)
        if self.exc is not None:
            raise self.exc
        if self.result is not _DEFAULT_RESULT:
            return self.result
        return OrderResult(True, ticket=7001, price=2000.0,
                           volume=request.volume)


# --- composed happy path: strict FakeMT5 terminal ------------------
def test_composed_strict_terminal_happy_and_comment(tmp_path):
    # One account, one money truth: the terminal balance
    # matches the gate runner's feed read (67500), or the
    # money-disagreement gate refuses the send (risk9b).
    fake = FakeMT5(base_price=2000.0, stops_level_points=50,
                   balance=67500.0)
    executor = MT5Executor(mt5_module=fake, magic=260101)
    r = _gate_runner(tmp_path)
    res = r._place_order_gated(executor, _req())
    assert res.ok is True and res.ticket
    assert fake.positions_store[0].volume == pytest.approx(0.04)
    comment = fake.positions_store[0].comment
    assert len(comment) <= 24
    assert all(c.isascii() and (c.isalnum() or c == "_")
               for c in comment)
    assert comment == safe_order_comment("GS:MT5-fvg_midline-1") \
        or comment.startswith("GS_")
    # Server proven by the feed read then lost (executor
    # reports None) is an identity break mid-send: refused,
    # never placed on the half-proven account.  (Never-
    # reported server above places: None is AccountState's
    # documented not-reported, not junk identity.)
    r2 = _gate_runner(tmp_path)
    r2.feed = NS(account_state=lambda: {
        "trade_mode": 0, "equity": 67500.0, "balance": 67500.0,
        "free_margin": 67500.0, "server": "Exness-Demo"})
    fake2 = FakeMT5(base_price=2000.0, stops_level_points=50,
                    balance=67500.0)
    res2 = r2._place_order_gated(
        MT5Executor(mt5_module=fake2, magic=260101), _req())
    assert res2.ok is False
    assert res2.reason_code == "path.demo_gate"
    assert fake2.sent == []


def test_composed_live_order_happy_taken(tmp_path):
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    r = _runner(tmp_path, feed=feed, executor=FakeExecutor())
    r._stack = TimeframeStack.from_frames(feed.warm_start_all())
    # Preserve _runner's weekend clock pin (tick "time"):
    # overwriting it drops the evaluation clock to the
    # Saturday stack/wall clock and the market-closed
    # calendar rightly refuses every order (battery58).
    r._last_tick = {**(r._last_tick or {}), "mid": 2000.0,
                    "bid": 1999.85, "ask": 2000.15}
    r._build_chart = lambda *a, **k: (None, [])
    r._build_signal_view = lambda *a, **k: (None, None)
    r._send_alert = lambda *a, **k: None
    sig = NS(direction=1, score=80.0, entry_ref=2000.0,
             invalidation=1990.0, targets=[2030.0], atr=10.0,
             index=100)
    stats = {}
    pre = r._order_snapshot(stats)
    r._dispatch_order_or_layer(PB, sig, stats)
    assert len(r.executor.orders) == 1
    assert r._order_outcome(stats, pre, holding=False) == (
        "filled", None)


# --- (1) lying subclasses: stored value is the judged value --------
@pytest.mark.parametrize("kw", [
    {"symbol": EvilStr("x" * 100)},
    {"symbol": EvilStr("XAUUSD;DROP")},
    {"order_kind": EvilStr("banana")},
    {"alert_id": EvilStr("x" * 5000)},
    {"comment": EvilStr("y" * 5000)},
    {"targets": EvilList([1990.0] * 100)},
])
def test_validate_judges_stored_not_hooks(kw):
    assert validate_order_request(_req(**kw)) is not None


@pytest.mark.parametrize("symbol", [
    "XAUUSD.", "XAU..USD", "_XAUUSD", "-XAUUSD", ".XAUUSD",
    "XAUUSD-", "XAUUSD_", "X\u0410UUSD", "XAUUSD\u200b",
    "\uff38AUUSD",
])
def test_validate_symbol_respellings_refused(symbol):
    assert validate_order_request(_req(symbol=symbol)) is not None


def test_validate_honest_broker_symbols_pass():
    for symbol in ("XAUUSD", "XAUUSDm", "XAUUSD.r", "XAU_USD",
                   "XAUUSD.pro"):
        assert validate_order_request(_req(symbol=symbol)) is None


# --- (2) TOCTOU / aliasing at the send seam ------------------------
def test_gate_snapshots_flipping_request(tmp_path):
    r = _gate_runner(tmp_path)
    reads = {"n": 0}

    class Flip:
        symbol = "XAUUSD"
        volume = 0.04
        stop_loss = 1990.0
        entry_ref = 2000.0
        take_profit = 2020.0
        targets = [2030.0]  # noqa: RUF012
        atr = 10.0
        risk_money = 0.0
        alert_id = "flip-1"
        bar_index = 1
        magic = 260101
        comment = ""
        order_kind = "market"
        order_price = 0.0
        is_scalp = False

        @property
        def direction(self):
            reads["n"] += 1
            return 1 if reads["n"] <= 3 else -1

    def read_many(request):
        # A real executor reads direction repeatedly building
        # its broker dict — the flip lands mid-send on base.
        for _ in range(6):
            _ = request.direction

    ex = _SendExec(hook=read_many)
    res = r._place_order_gated(ex, Flip())
    # Either refused named, or sent exactly as validated (+1):
    # never a short validated as a long.
    if res.ok:
        assert len(ex.sent) == 1
        assert type(ex.sent[0].direction) is int
        assert ex.sent[0].direction == 1
    else:
        assert ex.sent == [] and res.reason_code


def test_gate_snapshot_immune_to_post_send_mutation(tmp_path):
    r = _gate_runner(tmp_path)
    targets = [2030.0]
    req = _req(targets=targets)

    def mutate(request):
        targets[0] = 1900.0
        req.direction = -1
        req.volume = 50.0
        req.symbol = "EURUSD"

    ex = _SendExec(hook=mutate)
    res = r._place_order_gated(ex, req)
    assert res.ok is True
    sent = ex.sent[0]
    assert sent is not req
    assert sent.direction == 1 and sent.volume == 0.04
    assert sent.symbol == "XAUUSD" and sent.targets == [2030.0]


@pytest.mark.parametrize("kw", [
    {"symbol": "EURUSD"},        # wrong instrument entirely
    {"symbol": "xauusd"},        # respelling of the configured one
    {"symbol": "XAUUSDm"},       # suffix variant, not configured
    {"magic": 999},              # foreign magic: adoption identity
    {"magic": 0},
    {"direction": -1, "stop_loss": 2010.0,
     "take_profit": 1980.0, "targets": [1970.0]},  # sanity: ok below
])
def test_gate_identity_symbol_magic(tmp_path, kw):
    r = _gate_runner(tmp_path)
    ex = _SendExec()
    res = r._place_order_gated(ex, _req(**kw))
    if kw.get("direction") == -1:
        assert res.ok is True and len(ex.sent) == 1
    else:
        assert res.ok is False and ex.sent == []
        assert res.reason_code


# --- (3) pause / demo degenerates at send --------------------------
@pytest.mark.parametrize("paused", ["false", 0, "", [], EvilStr("x")])
def test_gate_junk_paused_fails_closed(tmp_path, paused):
    r = _gate_runner(tmp_path)
    r.cfg.paused = paused
    ex = _SendExec()
    res = r._place_order_gated(ex, _req())
    assert res.ok is False and ex.sent == []


def test_gate_demo_dict_subclass_stored_mode(tmp_path):
    r = _gate_runner(tmp_path)
    # Stored trade_mode=2 (real); get/contains lie "absent".
    r.feed = NS(account_state=lambda: EvilDict(trade_mode=2))
    ex = _SendExec()
    res = r._place_order_gated(ex, _req())
    assert res.ok is False and ex.sent == []
    assert res.reason_code == "path.demo_gate"


# --- (4) exception / reentrancy mid-dispatch -----------------------
def test_gate_executor_exception_named_no_crash(tmp_path):
    r = _gate_runner(tmp_path)
    ex = _SendExec(exc=RuntimeError("terminal died mid-send"))
    res = r._place_order_gated(ex, _req())
    assert res.ok is False
    assert res.reason_code == "order.send_unknown"
    # A second, honest dispatch still works: no phantom latch.
    ex2 = _SendExec()
    assert r._place_order_gated(ex2, _req()).ok is True


def test_gate_reentrant_dispatch_refused(tmp_path):
    r = _gate_runner(tmp_path)
    inner = []

    def hook(request):
        inner.append(r._place_order_gated(_SendExec(), _req(
            alert_id="inner-1")))

    ex = _SendExec(hook=hook)
    res = r._place_order_gated(ex, _req())
    assert res.ok is True and len(ex.sent) == 1
    assert len(inner) == 1
    assert inner[0].ok is False and inner[0].reason_code


# --- (5) forged / partial broker results ---------------------------
@pytest.mark.parametrize("result", [
    NS(ok="false", ticket=7001, price=2000.0, volume=0.04),
    NS(ok=1, ticket=7001, price=2000.0, volume=0.04),
    None,
    "filled",
    NS(ok=True, ticket="7001", price="2000", volume="0.04"),
    NS(ok=True, ticket=True, price=NAN, volume=INF),
    NS(ok=True, ticket=2 ** 70, price=1e308, volume=1e308),
])
def test_gate_normalizes_forged_result(tmp_path, result):
    r = _gate_runner(tmp_path)
    res = r._place_order_gated(_SendExec(result=result), _req())
    assert type(res.ok) is bool
    if result is None or isinstance(result, str) \
            or getattr(result, "ok", None) is not True:
        assert res.ok is False
    # Ticket/price/volume are exact sane shapes or absent.
    assert res.ticket is None or (
        type(res.ticket) is int and 0 < res.ticket < 2 ** 63)
    assert math.isfinite(res.price) and 0 <= res.price <= 1e7
    assert math.isfinite(res.volume) and 0 <= res.volume <= 10000


def _live_runner(tmp_path, result):
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    ex = FakeExecutor()
    orig = ex.place_order

    def place(request):
        out = orig(request)
        return result(request, out) if callable(result) else result

    ex.place_order = place
    r = _runner(tmp_path, feed=feed, executor=ex)
    r._stack = TimeframeStack.from_frames(feed.warm_start_all())
    # Clock pin ALWAYS (battery58 weekend, battery83
    # daily-break/Friday-close): _runner pins only when the
    # real market is already closed at creation, so a
    # weekday run's timeless tick read the wall clock at
    # placement — crossing the daily break or the Friday
    # close gate between creation and placement refused
    # every honest candidate (exec12b place reds).  The
    # fixture tick is a midweek London instant, always.
    r._last_tick = {**(r._last_tick or {}),
                    "time": "2026-10-14T12:00:00+00:00",
                    "mid": 2000.0,
                    "bid": 1999.85, "ask": 2000.15}
    r.notes = []
    r.journal.log_note = r.notes.append
    # Rendering is not the seam under audit; keep the run tight.
    r._build_chart = lambda *a, **k: (None, [])
    r._build_signal_view = lambda *a, **k: (None, None)
    r.alerts = []
    r._send_alert = lambda *a, **k: r.alerts.append(
        a[0] if a else "")
    return r


def test_live_runner_preserves_weekend_clock_pin(tmp_path,
                                                  monkeypatch):
    # Battery58: _runner pins a midweek tick when the real
    # market is closed; _live_runner overwriting _last_tick
    # without the pin dropped the evaluation clock to the
    # Saturday stack and the market-closed calendar refused
    # every live order (63 reds across order6a-9a).  Simulate
    # the closed market any day: the pin must survive.
    import goldenswing.live.market_hours as mh
    monkeypatch.setattr(mh, "xauusd_market_open",
                        lambda *a, **k: False)
    r = _live_runner(tmp_path, lambda req, out: out)
    # Restore the real calendar before dispatch: the pin is a
    # midweek instant, so the honest calendar reads it open.
    monkeypatch.undo()
    assert r._last_tick.get("time")
    assert r._last_tick["mid"] == 2000.0
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    assert stats.get("executed", 0) == 1


def _live_sig():
    return NS(direction=1, score=80.0, entry_ref=2000.0,
              invalidation=1990.0, targets=[2030.0], atr=10.0,
              index=100)


def test_live_ticketless_ok_is_taken_named_no_crash(tmp_path):
    # Broker said ok but named no ticket: the fill may be live.
    # Truthful TAKE (executed), named journal, never a crash and
    # never NOT TAKEN re-arming a duplicate against it.
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=None, price=2000.0, volume=req.volume))
    stats = {}
    pre = r._order_snapshot(stats)
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    assert stats.get("executed", 0) == 1
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"
    assert any("ticket" in n.lower() for n in r.notes)


def test_live_overfill_tracks_broker_volume(tmp_path):
    r = _live_runner(tmp_path, lambda req, out: OrderResult(
        True, ticket=out.ticket, price=2000.0,
        volume=req.volume * 3))
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)
    tickets = r.tick_manager.tickets()
    assert len(tickets) == 1
    pos = r.tick_manager.position(tickets[0])
    sent = r.executor.orders[0]["volume"]
    assert pos.volume == pytest.approx(sent * 3)
    assert any("overfill" in n.lower() or "more than" in n.lower()
               for n in r.notes)


@pytest.mark.parametrize("price,volume", [
    (NAN, NAN), ("2000", "0.01"), (INF, True), (-5.0, -1.0),
])
def test_live_junk_fill_price_volume_no_phantom(tmp_path, price,
                                                  volume):
    r = _live_runner(tmp_path, lambda req, out: NS(
        ok=True, ticket=out.ticket, price=price, volume=volume,
        message="", reason_code=None, retcode=None))
    stats = {}
    r._place_live_order(PB, _live_sig(), stats)  # must not raise
    assert stats.get("executed", 0) == 1
    tickets = r.tick_manager.tickets()
    assert len(tickets) == 1
    pos = r.tick_manager.position(tickets[0])
    assert math.isfinite(pos.entry_price) and pos.entry_price > 0
    assert math.isfinite(pos.volume) and pos.volume > 0


# --- (6) candidate identity at the order boundary ------------------
@pytest.mark.parametrize("kw", [
    {"direction": True}, {"direction": 1.9}, {"direction": "1"},
    {"direction": 0}, {"entry_ref": "2000"}, {"entry_ref": NAN},
    {"invalidation": "1990"}, {"invalidation": 2010.0},
    {"index": 1.9}, {"index": "100"}, {"index": True},
    {"score": "80"},
])
def test_live_junk_candidate_refused_named(tmp_path, kw):
    r = _live_runner(tmp_path, lambda req, out: out)
    sig = _live_sig()
    for k, v in kw.items():
        setattr(sig, k, v)
    stats = {}
    r._place_live_order(PB, sig, stats)  # must not raise
    assert r.executor.orders == []
    assert stats.get("executed", 0) == 0
    assert any(stats.get(k, 0) for k in stats
               if k.startswith(("gate_", "sizing", "invalidated")))


# --- (7) dispatch / slot / TAKE lying containers -------------------
def test_dispatch_stats_subclass_refused(tmp_path):
    r = _gate_runner(tmp_path)
    placed = []
    r._place_live_order = lambda *a, **k: placed.append("order")
    r._try_layer = lambda *a, **k: placed.append("layer")
    branch = r._dispatch_order_or_layer(PB, _live_sig(), EvilDict())
    assert branch == "refused" and placed == []


def test_slot_count_lying_containers_full(tmp_path):
    r = _gate_runner(tmp_path)
    r._pending_orders = EvilDict({1: NS(is_layer=False),
                                  2: NS(is_layer=False),
                                  3: NS(is_layer=False)})
    assert r._open_slot_count() >= 3
    r._pending_orders = {}
    r._foreign_positions = EvilList([NS(), NS(), NS()])
    # EvilList stored 3 rows; len/iter lie 1/[2030.0].
    assert r._open_slot_count() >= 3


def test_outcome_lying_containers_no_phantom_take(tmp_path):
    r = _gate_runner(tmp_path)
    # Stored executed=0; get lies by omission either way — the
    # stored truth must classify, and a stored fill must count.
    stats = EvilDict(executed=1)
    pre = r._order_snapshot({})
    assert r._order_outcome(stats, pre, holding=False)[0] == "filled"
    stats2 = EvilDict()
    assert r._order_outcome(stats2, pre, holding=False)[0] \
        != "filled"
    # Phantom pending: stored pending book empty, hooks lie.
    r._pending_orders = EvilDict()
    stats3 = {}
    pre3 = r._order_snapshot(stats3)
    assert r._order_outcome(stats3, pre3, holding=False)[0] \
        != "placed_pending"
    # Snapshot baseline is independent of later stats mutation:
    # gate_news already 1 at snapshot, still 1 at outcome — no
    # new refusal delta may be invented.
    stats4 = {"gate_news": 1}
    pre4 = r._order_snapshot(stats4)
    assert r._order_outcome(stats4, pre4, holding=False) != (
        "refused_in_order_path", "regime.news")


def test_reason_code_exact_str():
    from goldenswing.execution.mt5_runner import _reason_code
    code = _reason_code(EvilStr("order.broker_rejected"))
    # Stored text is not a minted code: refuse, or return the
    # exact stored string — never the lying format hook.
    assert code is None or (
        type(code) is str and f"{code}" == "order.broker_rejected")
