"""Layering / scale-in + manipulation filter in the MT5 signal path.

Tests run against a netting fake executor: MT5 nets same-direction
deals into ONE position (same ticket, volume-weighted entry), so the
fake does the same — a plain append-per-order fake would model a
hedging broker, not MT5.
"""
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.execution.executor import OrderRequest, OrderResult, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.tick_manager import TickManager
from goldenswing.live.manipulation import chase_blocked
from test_mt5_manipulation import _df, OFF, ASIA


class NettingFakeExecutor:
    """MT5 netting semantics: same symbol+direction deal merges."""

    def __init__(self):
        self.orders: list[dict] = []
        self.modifies: list[tuple] = []
        self.closes: list[tuple] = []
        self._positions: list[Position] = []
        self._ticket = 9000

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def place_order(self, request):
        self._ticket += 1
        self.orders.append({"ticket": self._ticket,
                            "direction": request.direction,
                            "volume": request.volume,
                            "sl": request.stop_loss})
        if getattr(request, "order_kind", "market") != "market":
            # A pending LIMIT/STOP rests at the broker under
            # its OWN ticket (10008 PLACED) — it does not fill
            # or net into the held position on placement
            # (order8a: acceptance naming the tracked position
            # ticket is a collision, booked taken-unknown).
            price = request.order_price or request.entry_ref
            return OrderResult(True, ticket=self._ticket,
                               price=price,
                               volume=request.volume,
                               retcode=10008)
        for p in self._positions:
            if p.symbol == request.symbol \
                    and p.direction == request.direction:
                total = p.volume + request.volume
                p.entry_price = (p.entry_price * p.volume
                                 + request.entry_ref * request.volume) / total
                p.volume = total
                return OrderResult(True, ticket=p.ticket,
                                   price=request.entry_ref,
                                   volume=request.volume)
        self._positions.append(Position(
            ticket=self._ticket, symbol=request.symbol,
            direction=request.direction, volume=request.volume,
            entry_price=request.entry_ref, sl=request.stop_loss,
            tp=request.take_profit, magic=request.magic,
            alert_id=request.alert_id))
        return OrderResult(True, ticket=self._ticket,
                           price=request.entry_ref,
                           volume=request.volume)

    def modify_sl(self, ticket, sl, tp=None):
        self.modifies.append((ticket, sl))
        for p in self._positions:
            if p.ticket == ticket:
                p.sl = sl
        return OrderResult(True, ticket=ticket)

    def close_position(self, ticket, volume=None):
        self.closes.append((ticket, volume))
        for p in list(self._positions):
            if p.ticket == ticket:
                if volume is None or volume >= p.volume:
                    self._positions.remove(p)
                else:
                    p.volume -= volume
        return OrderResult(True, ticket=ticket)


def _runner(tmp_path, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        # News pause OFF: the order path's news check reads the
        # REAL wall-clock calendar — these tests must not fail on
        # a real news day (e.g. PPI).  The pause itself is covered
        # by test_news_calendar.py.
        news_pause_enabled=False,
        # sizing: dynamic risk rule (fixed_lots revoked 2026-10-23)
        **cfg_kw)
    # Equity 67500: the pool envelope (equity x cold Kelly 0.01
    # x layer mult 2.0 = 1350) covers the fixture base risk
    # ($1250) with $100 headroom — the live shape, where the
    # base was sized equity x fraction.  At the old 10000 the
    # base alone exceeded the envelope 6x and layering only
    # worked via the deleted pool-less legacy fallback.
    feed = SimpleNamespace(
        account_state=lambda: {"equity": 67500.0, "balance": 67500.0,
                               "free_margin": 67500.0,
                               "trade_mode": 0, "login": 123456,
                               "connected": True},
        order_margin=lambda *, volume, price, direction:
            float(volume) * 100.0 * float(price) / 500.0)
    return MT5Runner(cfg, feed=feed, executor=NettingFakeExecutor())


def _base_position(runner, ticket=101):
    """A long base: entry 2000, invalidation 1990, ATR 10 -> stop0
    1987.5, risk 12.5, 1.0 lot."""
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=1.0,
                       stop_loss=1990.0, entry_ref=2000.0,
                       targets=[2030.0], atr=10.0, bar_index=5)
    runner.tick_manager.open(ticket=ticket, request=req, fill_price=2000.0,
                             entry_bar=6, broker_sl=1987.5)
    # Step 5: a held position must also exist at the (fake) broker —
    # layer decisions are broker-reconciled now, so a
    # tick_manager-only position no longer counts as held.
    runner.executor._positions.append(Position(
        ticket=ticket, symbol="XAUUSD", direction=1, volume=1.0,
        entry_price=2000.0, sl=1987.5, tp=2030.0,
        magic=runner.cfg.magic, alert_id=""))
    return req


def _layer_frame():
    """H1 frame on the layer fixture's own price scale.

    Battery66: these tests borrowed the manipulation fixture
    (_df(OFF + ASIA), ~100 scale) beside a 2010 layer price.
    Its POC (~100) is foreign-scale vs the price, which
    select_order_type rightly reads as corrupt thickness
    evidence -> thick-level LIMIT whenever session urgency
    is < 70 (asia/off/weekend); London/NY urgency >= 70
    masked it, so the layer filled only in those hours.
    A live H1 frame is the same instrument: POC/nodes here
    sit ~1985, clear of the 2010 entry by more than the
    0.25 x ATR at-level tolerance, so the at-level layer
    markets in every session.
    """
    return _df([(1985.0, 1990.0, 1980.0, 1985.0)] * 14)


def _layer_sig(**kw):
    d = dict(direction=1, score=80.0, entry_ref=2010.0,
             invalidation=2000.0, targets=[2040.0], atr=10.0, index=100)
    d.update(kw)
    return SimpleNamespace(**d)


# ----------------------------------------------------------- TickManager
def test_tick_manager_base_layer_and_add_layer():
    tm = TickManager()
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=1.0,
                       stop_loss=1990.0, entry_ref=2000.0,
                       targets=[2030.0], atr=10.0, bar_index=5)
    tm.open(ticket=101, request=req, fill_price=2000.0, entry_bar=6,
            broker_sl=1987.5)
    assert len(tm.layers(101)) == 1
    assert tm.layers(101)[0].entry == 2000.0
    layer = tm.add_layer(101, entry=2010.0, volume=0.5, sl=1997.5,
                         playbook="fvg_midline")
    assert layer is not None
    assert len(tm.layers(101)) == 2
    assert tm.position(101).volume == pytest.approx(1.5)


def test_tick_manager_layer_stop_closes_layer_only():
    tm = TickManager()
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=1.0,
                       stop_loss=1990.0, entry_ref=2000.0,
                       targets=[2030.0], atr=10.0, bar_index=5)
    tm.open(ticket=101, request=req, fill_price=2000.0, entry_bar=6,
            broker_sl=1987.5)
    tm.add_layer(101, entry=2010.0, volume=0.5, sl=1997.5)
    # Tick to the layer SL (above the base stop 1987.5): layer stops.
    actions = tm.on_tick(101, 1997.0)
    assert [a.kind for a in actions] == ["layer_stop"]
    assert actions[0].volume == pytest.approx(0.5)
    tm.apply(101, actions[0])
    assert len(tm.layers(101)) == 1
    assert tm.position(101).volume == pytest.approx(1.0)
    assert tm.position(101).closed is False  # base rides


def test_tick_manager_trim_closes_top_layer():
    tm = TickManager()
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=1.0,
                       stop_loss=1990.0, entry_ref=2000.0,
                       targets=[2030.0], atr=10.0, bar_index=5)
    tm.open(ticket=101, request=req, fill_price=2000.0, entry_bar=6,
            broker_sl=1987.5)
    tm.add_layer(101, entry=2010.0, volume=0.5, sl=1997.5)
    tm.add_layer(101, entry=2015.0, volume=0.25, sl=2002.5)
    action = tm.close_top_layer(101)
    assert action is not None and action.kind == "trim"
    assert action.volume == pytest.approx(0.25)
    tm.apply(101, action)
    assert len(tm.layers(101)) == 2
    assert tm.position(101).volume == pytest.approx(1.5)
    # Trim with only the base layer: nothing to trim.
    tm2 = TickManager()
    tm2.open(ticket=7, request=req, fill_price=2000.0, entry_bar=6,
             broker_sl=1987.5)
    assert tm2.close_top_layer(7) is None


# ------------------------------------------------------------- _try_layer
def test_layer_added_only_in_profit_same_direction(tmp_path):
    runner = _runner(tmp_path)
    _base_position(runner)
    runner._last_tick = {"mid": 2010.0, "bid": 2009.8, "ask": 2010.2}  # +0.8R: in profit
    runner._stack = SimpleNamespace(frames={"H1": _layer_frame()})
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers") == 1
    layers = runner.tick_manager.layers(101)
    assert len(layers) == 2
    assert layers[1].entry == pytest.approx(2010.0)
    # PREMISE CORRECTION (owner ruling 2026-10-23): the layer
    # volume was the revoked fixed 0.01; it is now sized from
    # the layer risk budget — 0.08 for this fixture's geometry.
    assert layers[1].volume == pytest.approx(0.08)
    # Broker SL moved to breakeven (base entry), tightening only.
    assert runner.executor.modifies[-1] == (101, pytest.approx(2000.0))


def test_layer_fills_in_off_session_not_thick_downgraded(tmp_path):
    # Battery66 regression pin: tick pinned to a Sunday
    # off-session (urgency 50 < 70, the shape that exposed
    # the foreign-scale fixture) — the at-level layer must
    # still fill at market, never rest as a thick-level
    # limit, on any day the battery runs.  Battery70: 23:30
    # UTC = 18:30 ET, after the Sunday 18:00 ET open — the
    # old 22:00 UTC pin (17:00 ET) was pre-open, and
    # exec11b's calendar leg rightly refused the layer as
    # market-closed; session is still 'off'.
    runner = _runner(tmp_path)
    _base_position(runner)
    runner._last_tick = {"time": "2026-12-20T23:30:00+00:00",
                         "mid": 2010.0, "bid": 2009.8,
                         "ask": 2010.2}
    runner._stack = SimpleNamespace(frames={"H1": _layer_frame()})
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers") == 1
    assert stats.get("pending", 0) == 0
    assert len(runner.tick_manager.layers(101)) == 2


def test_layer_skipped_when_flat_or_against(tmp_path):
    runner = _runner(tmp_path)
    _base_position(runner)
    runner._last_tick = {"mid": 2002.0, "bid": 2001.8, "ask": 2002.2}  # +0.16R: not in profit
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers", 0) == 0
    assert len(runner.tick_manager.layers(101)) == 1
    # Against the position: no layer, no flip.
    runner._last_tick = {"mid": 2010.0, "bid": 2009.8, "ask": 2010.2}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(direction=-1, entry_ref=1990.0,
                                 invalidation=2000.0), stats)
    assert stats.get("layers", 0) == 0
    assert len(runner.tick_manager.layers(101)) == 1


def test_layer_risk_cap_blocks(tmp_path):
    # Pool envelope = equity x cold Kelly 0.01 x mult.  At
    # mult 1.85 the envelope ($1248.75) is below the base risk
    # ($1250): the healed ledger widens to the filled base,
    # headroom is 0, and the layer refuses — the ceiling is
    # the pool, never legacy mult-x-base arithmetic.  (Once a
    # layer fills and the stop rolls to breakeven, the pool
    # legitimately refunds headroom net of friction — that is
    # A13 working, not a cap breach.)
    runner = _runner(tmp_path, layer_max_total_risk_mult=1.85)
    _base_position(runner)
    runner._last_tick = {"mid": 2010.0, "bid": 2009.8, "ask": 2010.2}
    runner._stack = SimpleNamespace(frames={"H1": _layer_frame()})
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers", 0) == 0
    assert len(runner.tick_manager.layers(101)) == 1
    notes = "\n".join(r.get("text", "")
                       for r in runner.journal.records()
                       if r.get("type") == "note")
    assert "headroom exhausted" in notes


def test_layer_max_layers(tmp_path):
    runner = _runner(tmp_path, layer_max_layers=2)
    _base_position(runner)
    runner._last_tick = {"mid": 2010.0, "bid": 2009.8, "ask": 2010.2}
    runner._stack = SimpleNamespace(frames={"H1": _layer_frame()})
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert stats.get("layers") == 1
    runner._try_layer(SimpleNamespace(name="trendline_retest"),
                      _layer_sig(index=101), stats)
    assert stats.get("layers") == 1  # max 2 layers incl. base


def test_layer_stop_via_runner_closes_layer_only(tmp_path):
    runner = _runner(tmp_path)
    _base_position(runner)
    runner._last_tick = {"mid": 2010.0, "bid": 2009.8, "ask": 2010.2}
    runner._stack = SimpleNamespace(frames={"H1": _layer_frame()})
    stats: dict = {}
    # Layer with a TIGHT stop (invalidation 2005 -> stop0 2002.5), above
    # the base breakeven 2000: the layer SL is reachable before the
    # broker SL.  (A layer SL below breakeven is unreachable by design
    # — the broker SL at breakeven fires first and protects the stack.)
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(invalidation=2005.0), stats)
    assert len(runner.tick_manager.layers(101)) == 2
    # Tick to the layer SL (2002.5): layer closes, base rides.
    stats2: dict = {"tick_actions": 0}
    runner._manage_tick(2002.0, stats2)
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.tick_manager.position(101).closed is False
    assert runner.tick_manager.position(101).volume == pytest.approx(1.0)
    # The closed volume is the layer's actual (risk-sized) size:
    # 0.13 for this tight-stop fixture (was fixed 0.01 pre-ruling).
    assert (101, pytest.approx(0.13)) in runner.executor.closes


def test_trim_top_layer_via_runner(tmp_path):
    runner = _runner(tmp_path)
    _base_position(runner)
    runner._last_tick = {"mid": 2010.0, "bid": 2009.8, "ask": 2010.2}
    runner._stack = SimpleNamespace(frames={"H1": _layer_frame()})
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(), stats)
    assert len(runner.tick_manager.layers(101)) == 2
    msg = runner.trim_top_layer()
    assert "trimmed top layer" in msg
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.tick_manager.position(101).volume == pytest.approx(1.0)
    assert runner.trim_top_layer() == "only the base layer — nothing to trim"


def test_pending_layer_fills_onto_position(tmp_path):
    runner = _runner(tmp_path)
    _base_position(runner)
    # A pending layer: entry behind price (pullback) -> LIMIT.
    runner._last_tick = {"mid": 2015.0, "bid": 2014.8, "ask": 2015.2}
    runner._stack = SimpleNamespace(frames={"H1": _layer_frame()})
    stats: dict = {}
    runner._try_layer(SimpleNamespace(name="fvg_midline"),
                      _layer_sig(entry_ref=2010.0, invalidation=2000.0),
                      stats)
    assert stats.get("pending") == 1
    assert len(runner._pending_orders) == 1
    state = next(iter(runner._pending_orders.values()))
    assert state.is_layer is True
    # Fill it: the layer lands on the held position, not a new one.
    pos = SimpleNamespace(ticket=101, entry_price=2010.0)
    runner._record_pending_fill(state, pos, stats)
    assert stats.get("layer_fills") == 1
    assert len(runner.tick_manager.layers(101)) == 2
    assert runner.tick_manager.tickets() == [101]


# ------------------------------------------------- manipulation in signal path
def _signal_path_runner(tmp_path, h1):
    runner = _runner(tmp_path)
    runner._stack = SimpleNamespace(frames={"H1": h1})
    # Time pinned midweek (battery58): a timeless tick reads
    # the wall clock and a weekend run refused the retest
    # order at the Friday-close gate, not the filter.
    runner._last_tick = {"time": "2026-10-14T12:00:00+00:00",
                         "mid": 102.0, "bid": 101.95,
                         "ask": 102.05}
    runner._build_chart = lambda *a, **k: (None, None)
    runner._send_alert = lambda *a, **k: None
    return runner


def _stub_engine():
    # Survey finding 3.1: the live path calls the hard-line seam,
    # never the paper-only gate — this double exposes it.  The
    # single "hard_line" finding is the verdict the old fallback
    # produced (one finding, ok=True).
    class Stub:
        def hard_line_findings(self, pb, sig, ctx, spread_px=None):
            return [{"check": "hard_line", "ok": True, "reason": "",
                     "group": "hard_lines"}]

        def hard_line_check(self, pb, sig, ctx, spread_px=None):
            return True, ""

        def score_live_signal(self, pb, sig, ctx, hierarchy_verdict=None):
            return 80.0, ["stub"]

    return Stub()


def _verdict():
    return {"bias_d1": 1, "bias_h4": 1, "trigger": "BOS", "entry_clock": "M15",
            "amd_phase": "distribution", "qm": {"status": "none"},
            "volume": {"volume_ratio": 1.0}, "zone": None}


def test_signal_path_blocks_manipulation_chase(tmp_path):
    h1 = _df(OFF + ASIA + [
        (101.0, 103.5, 101.0, 101.5),   # Asia high swept, close back
        (101.5, 102.0, 101.0, 101.8),
    ])
    runner = _signal_path_runner(tmp_path, h1)
    sig = SimpleNamespace(direction=1, score=80.0, entry_ref=103.0,
                          invalidation=100.0, targets=[105.0], atr=1.0,
                          index=len(h1) - 1)
    pb = SimpleNamespace(name="fvg_midline", live=True,
                         live_signal=lambda states, t, df: [sig])
    runner._get_playbooks = lambda: [pb]
    runner._get_engine = lambda: _stub_engine()
    stats: dict = {"signals": 0}
    runner._run_signal_path(h1, len(h1) - 1, [], None, _verdict(), stats)
    assert stats.get("manipulation_blocked") == 1
    assert runner.executor.orders == []  # no chase order
    assert runner.tick_manager.tickets() == []


def test_signal_path_allows_retest_after_sweep(tmp_path):
    h1 = _df(OFF + ASIA + [
        (101.0, 103.5, 101.0, 101.5),
        (101.5, 102.0, 101.0, 101.8),
    ])
    runner = _signal_path_runner(tmp_path, h1)
    # Subject is the manipulation filter: governing census
    # reads split on this sweep shape and judgment abstains,
    # so isolate judgment authority for this one drive.
    runner.cfg.judgment_mode = "shadow"
    sig = SimpleNamespace(direction=1, score=80.0, entry_ref=102.0,
                          invalidation=100.0, targets=[106.0], atr=1.0,
                          index=len(h1) - 1)  # 106 clears 1.50R floor
    pb = SimpleNamespace(name="fvg_midline", live=True,
                         live_signal=lambda states, t, df: [sig])
    runner._get_playbooks = lambda: [pb]
    runner._get_engine = lambda: _stub_engine()
    stats: dict = {"signals": 0}
    runner._run_signal_path(h1, len(h1) - 1, [], None, _verdict(), stats)
    assert stats.get("manipulation_blocked", 0) == 0
    assert len(runner.executor.orders) == 1  # retest entry allowed


# ------------------------------------------------- survey finding 2.2:
# the manipulation filter judges the chase on the trade's own
# entry clock, not H1.
def test_signal_path_judges_manipulation_on_entry_clock(tmp_path):
    from test_mt5_manipulation import ASIA15, DRIFT15, OFF15, _df15

    # H1 shows a sweep failure above the Asia high; the M15 frame
    # shows no failed test.  The playbook fires on M15
    # (mean_reversion_extension_fade declares trigger_tf M15), so
    # the chase is judged on M15: NOT blocked.
    h1 = _df(OFF + ASIA + [
        (101.0, 103.5, 101.0, 101.5),   # Asia high swept, close back
        (101.5, 102.0, 101.0, 101.8),
    ])
    m15 = _df15(OFF15 + ASIA15 + [DRIFT15, DRIFT15])
    runner = _signal_path_runner(tmp_path, h1)
    runner._stack = SimpleNamespace(
        frames={"H1": h1, "M15": m15})
    sig = SimpleNamespace(direction=1, score=80.0, entry_ref=103.0,
                          invalidation=100.0, targets=[105.0], atr=1.0,
                          index=len(m15) - 1)
    pb = SimpleNamespace(name="mean_reversion_extension_fade", live=True,
                         live_signal=lambda states, t, df: [sig])
    runner._get_playbooks = lambda: [pb]
    runner._get_engine = lambda: _stub_engine()
    stats: dict = {"signals": 0}
    runner._run_signal_path(h1, len(h1) - 1, [], None, _verdict(), stats)
    # Not manipulation-blocked: the chase was judged on M15,
    # where there is no failed test.  No order places — but
    # that is the JUDGMENT's call, not the filter's: the M15
    # frame's own reaction reads SHORT against this LONG
    # candidate, so the core abstains (judgment_refused == 1
    # proves the signal got past the filter to the judgment).
    assert stats.get("manipulation_blocked", 0) == 0
    assert stats.get("judgment_refused") == 1
    assert len(runner.executor.orders) == 0
