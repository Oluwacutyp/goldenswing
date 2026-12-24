"""Order5 slice A audit: dispatch / TAKE / outcome classification.

Composed live-shape rehearsal: a strict fake broker (comment
alnum+underscore <=24, direction/volume/stop-side enums enforced,
netting merge) under the real _try_layer / _dispatch_order_or_layer
/ _order_outcome paths.  Degenerate inputs must fail closed with a
named refusal — never place, never claim TAKE, never crash unnamed.
"""
import math
import re
from types import SimpleNamespace

import pytest

from goldenswing.execution.executor import OrderRequest, OrderResult, Position
from goldenswing.execution.mt5 import safe_order_comment
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec

NAN = float("nan")
INF = float("inf")
PB = SimpleNamespace(name="fvg_midline")


class StrictBroker:
    """Netting MT5 shape with strict request validation."""

    def __init__(self):
        self.orders = []
        self.violations = []
        self.modifies = []
        self.closes = []
        self._positions = []
        self._ticket = 9000

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return [p for p in self._positions
                if symbol is None or p.symbol == symbol]

    def place_order(self, request):
        comment = safe_order_comment(
            getattr(request, "comment", "")
            or f"GS:{getattr(request, 'alert_id', '')}")
        bad = []
        if not re.fullmatch(r"[A-Za-z0-9_]{1,24}", comment):
            bad.append(f"comment {comment!r}")
        if type(request.direction) is not int \
                or request.direction not in (-1, 1):
            bad.append(f"direction {request.direction!r}")
        vol = request.volume
        if isinstance(vol, bool) or not isinstance(vol, (int, float)) \
                or not math.isfinite(vol) or vol < 0.01 \
                or abs(vol / 0.01 - round(vol / 0.01)) > 1e-6:
            bad.append(f"volume {vol!r}")
        if request.order_kind not in ("market", "limit", "stop"):
            bad.append(f"order_kind {request.order_kind!r}")
        sl, entry = request.stop_loss, request.entry_ref
        if not (isinstance(sl, (int, float))
                and math.isfinite(sl) and sl > 0):
            bad.append(f"sl {sl!r}")
        elif isinstance(entry, (int, float)) and entry > 0 \
                and (entry - sl) * request.direction <= 0:
            bad.append(f"wrong-side sl {sl} vs entry {entry}")
        if type(request.magic) is not int or request.magic <= 0:
            bad.append(f"magic {request.magic!r}")
        self.orders.append(request)
        if bad:
            self.violations.extend(bad)
            return OrderResult(False, message="invalid request",
                               reason_code="order.broker_rejected",
                               retcode=-2)
        self._ticket += 1
        if request.order_kind != "market":
            return OrderResult(True, ticket=self._ticket,
                               price=request.order_price,
                               volume=request.volume)
        for p in self._positions:
            if p.symbol == request.symbol \
                    and p.direction == request.direction:
                total = p.volume + request.volume
                p.entry_price = (p.entry_price * p.volume
                                 + request.entry_ref
                                 * request.volume) / total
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
        return OrderResult(True, ticket=ticket)


def _runner(tmp_path, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False, **cfg_kw)
    feed = SimpleNamespace(
        account_state=lambda: {"equity": 67500.0, "balance": 67500.0,
                               "free_margin": 67500.0,
                               "trade_mode": 0, "login": 123456,
                               "connected": True},
        order_margin=lambda *, volume, price, direction:
            float(volume) * 100.0 * float(price) / 500.0)
    r = MT5Runner(cfg, feed=feed, executor=StrictBroker())
    r._stack = SimpleNamespace(frames={"H1": [0] * 300})
    # Pinned Wednesday tick (test_p3_trader's convention): a
    # timeless tick leaves the evaluation clock on the wall, so
    # on a genuinely closed market (Christmas Eve early close,
    # b88) the market-closed guard refuses every layer and the
    # happy-path / duplicate-pending shapes never run.
    r._last_tick = {"mid": 2010.0, "bid": 2009.8, "ask": 2010.2,
                    "spread": 0.4, "time": "2026-10-14 12:00:00"}
    r.notes = []
    r.journal.log_note = r.notes.append
    r.alerts = []
    r._send_alert = lambda *a, **k: r.alerts.append(a[0] if a else "")
    return r


def _base(r, ticket=101, direction=1, entry=2000.0, vol=1.0,
          broker=None):
    req = OrderRequest(symbol="XAUUSD", direction=direction,
                       volume=vol,
                       stop_loss=entry - direction * 10.0,
                       entry_ref=entry,
                       targets=[entry + direction * 30], atr=10.0,
                       bar_index=5)
    r.tick_manager.open(ticket=ticket, request=req, fill_price=entry,
                        entry_bar=6,
                        broker_sl=entry - direction * 12.5)
    pos = Position(ticket=ticket, symbol="XAUUSD",
                   direction=direction, volume=vol,
                   entry_price=entry,
                   sl=entry - direction * 12.5,
                   tp=entry + direction * 30,
                   magic=r.cfg.magic, alert_id="")
    if broker:
        for k, v in broker.items():
            setattr(pos, k, v)
    r.executor._positions.append(pos)
    return pos


def _sig(**kw):
    d = {"direction": 1, "score": 80.0, "entry_ref": 2010.0,
         "invalidation": 2000.0, "targets": [2040.0], "atr": 10.0,
         "index": 100}
    d.update(kw)
    return SimpleNamespace(**d)


def _layer(r, sig=None, stats=None, **kw):
    stats = {} if stats is None else stats
    r._try_layer(PB, sig or _sig(), stats, **kw)
    return stats


def _no_layer(r, stats):
    assert stats.get("layers", 0) == 0
    assert len(r.tick_manager.layers(101)) == 1
    assert r.executor.orders == []
    assert r.executor.violations == []
    assert r._last_layer_refusal and r._last_layer_refusal["code"]


# --- composed happy path under the strict broker -------------------
def test_layer_happy_path_strict_broker(tmp_path):
    r = _runner(tmp_path)
    _base(r)
    stats = _layer(r)
    assert stats.get("layers") == 1
    assert len(r.tick_manager.layers(101)) == 2
    assert r.executor.violations == []
    assert len(r.executor.orders) == 1


# --- (1) broker parent identity / geometry -------------------------
@pytest.mark.parametrize("broker", [
    {"direction": -1},                      # opposite broker parent
    {"symbol": "EURUSD"},                   # wrong symbol
    {"sl": INF},                            # inf stop "verified"
    {"entry_price": INF},
    {"entry_price": NAN},
    {"sl": 2015.0},                         # long SL beyond mid
    {"volume": "1.0"},                      # string volume
    {"volume": True},                       # bool volume == 1.0
    {"ticket": 101.9},                      # truncated ticket match
    {"magic": 260101.9},                    # truncated magic match
    {"direction": 1.9},                     # truncated direction
])
def test_layer_broker_parent_junk_refuses(tmp_path, broker):
    r = _runner(tmp_path)
    _base(r, broker=broker)
    _no_layer(r, _layer(r))


def test_layer_manual_adopted_string_false_no_magic_bypass(tmp_path):
    r = _runner(tmp_path)
    _base(r, broker={"magic": 999})
    r._position_ctx = {101: {"manual_adopted": "false"}}
    _no_layer(r, _layer(r))


def test_layer_duplicate_broker_ticket_rows_refuse(tmp_path):
    # Real parent holds 5.0; a second same-ticket row matching the
    # tracked 1.0 must not become "the parent" by arriving last.
    r = _runner(tmp_path)
    _base(r, broker={"volume": 5.0})
    r.executor._positions.append(Position(
        ticket=101, symbol="XAUUSD", direction=1, volume=1.0,
        entry_price=2000.0, sl=1987.5, tp=2030.0,
        magic=r.cfg.magic, alert_id=""))
    _no_layer(r, _layer(r))


def test_layer_hedging_negative_volume_no_match_forgery(tmp_path):
    # Parent really holds 1.5; a -0.5 same-alert row nets the
    # snapshot to the tracked 1.0 and the layer approves on a lie.
    r = _runner(tmp_path)
    _base(r, vol=1.0, broker={"volume": 1.5, "alert_id": "base"})
    r.tick_manager.position(101).alert_id = "base"
    r.executor._positions.append(Position(
        ticket=102, symbol="XAUUSD", direction=1, volume=-0.5,
        entry_price=2000.0, sl=1987.5, tp=2030.0,
        magic=r.cfg.magic, alert_id="base"))
    _no_layer(r, _layer(r))


# --- (2) mutated config / posture / funding junk -------------------
def test_layer_negative_min_profit_r_no_averaging_down(tmp_path):
    r = _runner(tmp_path)
    _base(r)
    r._last_tick = {"mid": 1995.0, "bid": 1994.8, "ask": 1995.2,
                    "spread": 0.4,
                    "time": "2026-10-14 12:00:00"}  # -0.4R parent
    r.cfg.layer_min_profit_r = -1.0
    _no_layer(r, _layer(r, _sig(entry_ref=1995.0,
                                invalidation=1985.0)))


@pytest.mark.parametrize("junk", [[0.5], "0.5", NAN, INF, True, None])
def test_layer_min_profit_r_junk_refuses_named(tmp_path, junk):
    r = _runner(tmp_path)
    _base(r)
    r.cfg.layer_min_profit_r = junk
    _no_layer(r, _layer(r))


@pytest.mark.parametrize("junk", [NAN, INF, "3", [3], None, True, 99])
def test_layer_max_layers_junk_no_crash_no_bypass(tmp_path, junk):
    r = _runner(tmp_path)
    _base(r)
    r.cfg.layer_max_layers = junk
    stats = _layer(r)  # must not crash
    if junk == 99:
        # clamped to the owner's 3: one layer may still place
        assert stats.get("layers", 0) <= 1
    else:
        _no_layer(r, stats)


def test_layer_posture_cap_junk_refuses(tmp_path):
    r = _runner(tmp_path)
    _base(r)
    r._posture = SimpleNamespace(layer_ceiling_cap=NAN, ladder=None)
    _no_layer(r, _layer(r))


def test_layer_funding_junk_events_no_release_no_crash(tmp_path):
    r = _runner(tmp_path)
    _base(r)
    # stop at breakeven + junk funding event, parent only +0.16R:
    # junk must not fund the layer past the profit gate.
    r.tick_manager.note_external_stop(101, 2000.0)
    r.executor._positions[0].sl = 2000.0
    r._last_tick = {"mid": 2002.0, "bid": 2001.8, "ask": 2002.2,
                    "spread": 0.4, "time": "2026-10-14 12:00:00"}
    funding = SimpleNamespace(
        events=[SimpleNamespace(key=["unhashable"], kind="x",
                                invalidation=1999.0)],
        runaway=False)
    _no_layer(r, _layer(r, _sig(entry_ref=2002.0,
                                invalidation=1992.0),
                        funding=funding))


# --- (3) signal geometry / direction junk --------------------------
@pytest.mark.parametrize("sig_kw", [
    {"direction": True},
    {"direction": 1.9},
    {"direction": "1"},
    {"entry_ref": "2010"},
    {"entry_ref": NAN},
    {"entry_ref": True},
    {"invalidation": 2020.0},   # wrong side for a long
    {"invalidation": "2000"},
    {"atr": NAN},
    {"atr": "10"},
    {"score": "junk"},
])
def test_layer_signal_junk_refuses_named(tmp_path, sig_kw):
    r = _runner(tmp_path)
    _base(r)
    stats = _layer(r, _sig(**sig_kw))
    if sig_kw.get("score") == "junk":
        # score is record-only here; a junk score must not crash
        # the layer path either way it lands
        assert r.executor.violations == []
    else:
        _no_layer(r, stats)


def test_layer_duplicate_pending_not_rearmed(tmp_path):
    r = _runner(tmp_path)
    _base(r)
    r._last_tick = {"mid": 2015.0, "bid": 2014.8, "ask": 2015.2,
                    "spread": 0.4, "time": "2026-10-14 12:00:00"}
    _layer(r)  # pullback entry -> resting layer pending
    assert len(r._pending_orders) == 1
    stats2 = _layer(r)  # same trigger again: no second pending
    assert len(r._pending_orders) == 1
    assert len(r.executor.orders) == 1
    assert r._last_layer_refusal["code"] == "layer.duplicate_pending"
    assert stats2.get("layers", 0) == 0


# --- (4) dispatch slot counting ------------------------------------
@pytest.mark.parametrize("mutate", [
    lambda r: setattr(r, "_pending_orders", [1, 2]),
    lambda r: setattr(r, "_pending_orders", None),
    lambda r: setattr(r, "_foreign_positions", 123),
    lambda r: setattr(r, "_foreign_positions", "abc"),
])
def test_dispatch_junk_slot_state_fails_closed(tmp_path, mutate):
    r = _runner(tmp_path)
    mutate(r)
    placed = []
    r._place_live_order = lambda *a, **k: placed.append(a)
    r._try_layer = lambda *a, **k: placed.append("layer")
    branch = r._dispatch_order_or_layer(PB, _sig(), {})
    assert branch == "layer"
    assert placed == ["layer"]


def test_dispatch_room_places_base_at_cap_layers(tmp_path):
    r = _runner(tmp_path)
    placed = []
    r._place_live_order = lambda *a, **k: placed.append("order")
    r._try_layer = lambda *a, **k: placed.append("layer")
    assert r._dispatch_order_or_layer(PB, _sig(), {}) == "order"
    _base(r)
    _base(r, ticket=102)
    _base(r, ticket=103)
    assert r._dispatch_order_or_layer(PB, _sig(), {}) == "layer"
    assert placed == ["order", "layer"]


# --- (5) outcome classification ------------------------------------
def _outcome(r, stats, pre, holding=False):
    return r._order_outcome(stats, pre, holding=holding)


def test_outcome_junk_counters_never_filled_never_crash(tmp_path):
    r = _runner(tmp_path)
    for junk in ("1", True, NAN, INF, [1], None, -3, 1.5):
        stats = {}
        pre = r._order_snapshot(stats)
        stats["executed"] = junk
        stats["layer_fills"] = junk
        ores, ocode = _outcome(r, stats, pre)
        assert ores not in ("filled", "layer_filled"), junk
        assert ocode  # named, never silent


def test_outcome_junk_stats_keys_no_crash(tmp_path):
    r = _runner(tmp_path)
    stats = {}
    pre = r._order_snapshot(stats)
    stats[123] = 1
    stats["gate_news"] = "x"
    stats["ineligible::"] = 1
    ores, ocode = _outcome(r, stats, pre)
    assert ores == "refused_in_order_path"
    assert ocode and ocode != ""


def test_outcome_counter_reset_named_not_taken(tmp_path):
    r = _runner(tmp_path)
    stats = {"executed": 5}
    pre = r._order_snapshot(stats)
    stats["executed"] = 1  # counter reset under the snapshot
    ores, ocode = _outcome(r, stats, pre)
    assert ores == "refused_in_order_path"
    assert ocode == "order.counter_reset"


def test_outcome_taken_evidence_beats_ineligible(tmp_path):
    # A fill observed in the window is taken, even if an
    # ineligible counter also bumped — NOT TAKEN re-arms a
    # duplicate dispatch against a live position.
    r = _runner(tmp_path)
    stats = {}
    pre = r._order_snapshot(stats)
    stats["ineligible::order.warmup_ineligible"] = 1
    stats["executed"] = 1
    ores, _ = _outcome(r, stats, pre)
    assert ores == "filled"
    stats2 = {}
    pre2 = r._order_snapshot(stats2)
    stats2["ineligible::order.warmup_ineligible"] = 1
    stats2["layer_fills"] = 1
    assert _outcome(r, stats2, pre2, holding=True)[0] == "layer_filled"


def test_outcome_gate_pass_marker_never_outranks_refusal(tmp_path):
    r = _runner(tmp_path)
    stats = {}
    pre = r._order_snapshot(stats)
    stats["gate_revalidated"] = 1  # pass marker, inserted first
    stats["gate_news"] = 1
    assert _outcome(r, stats, pre) == (
        "refused_in_order_path", "regime.news")
    stats2 = {}
    pre2 = r._order_snapshot(stats2)
    stats2["gate_revalidated"] = 1
    stats2["gate_unknown_thing"] = 1
    stats2["gate_cooldown"] = 1
    assert _outcome(r, stats2, pre2) == (
        "refused_in_order_path", "path.cooldown")


def test_outcome_forged_refusal_detail_no_crash(tmp_path):
    r = _runner(tmp_path)
    stats = {}
    pre = r._order_snapshot(stats)
    stats["broker_refused"] = 1
    r._last_broker_refusal = "forged"
    assert _outcome(r, stats, pre) == (
        "refused_in_order_path", "order.broker_rejected")
    assert r._refusal_suffix("order.broker_rejected") == ""
    r._blocked_last_detail = ["forged"]
    assert r._refusal_suffix("gate.solvency", "pb") == ""
    assert r._refusal_block("gate.solvency", "pb") is None
    r._last_layer_refusal = "forged"
    assert _outcome(r, {}, r._order_snapshot({}),
                    holding=True) == (
        "layer_no_order", "layer.unclassified")


def test_snapshot_clears_stale_refusal_detail(tmp_path):
    r = _runner(tmp_path)
    r._last_broker_refusal = {
        "code": "order.broker_rejected", "retcode": 10004,
        "message": "stale requote"}
    r._record_blocked("risk_guard: stale numbers", "fvg_midline")
    stats = {}
    r._order_snapshot(stats)
    # A later refusal with the same code must not wear the
    # previous attempt's retcode / guard numbers.
    assert r._refusal_suffix("order.broker_rejected") == ""
    assert r._refusal_suffix("gate.solvency", "fvg_midline") == ""


def test_outcome_broker_code_forged_type_generic(tmp_path):
    r = _runner(tmp_path)
    stats = {}
    pre = r._order_snapshot(stats)
    stats["broker_refused"] = 1
    r._last_broker_refusal = {"code": ["x"], "message": "m"}
    assert _outcome(r, stats, pre) == (
        "refused_in_order_path", "order.broker_rejected")


# --- (6) route wiring: desk + hot scalp + roster record ------------
def test_desk_route_uses_shared_dispatch():
    import pathlib
    src = pathlib.Path(
        "goldenswing/execution/mt5_runner.py").read_text()
    desk = src.split("def _execute_desk_candidate", 1)[1] \
        .split("\n    def ", 1)[0]
    assert "_dispatch_order_or_layer(" in desk
    assert "holding=bool(self.tick_manager.tickets())" not in desk


def test_hot_scalp_base_pending_is_taken_not_refused():
    import pathlib
    src = pathlib.Path(
        "goldenswing/execution/mt5_runner.py").read_text()
    hs = src.split("_hs_branch = self._dispatch_order_or_layer", 1)[1] \
        .split("broker_after", 1)[0]
    # a resting base pending resolves the claim as placed_pending,
    # never refused_by_order_path (which re-arms the setup)
    assert "placed_pending" in hs


def test_roster_terminal_record_keeps_rejected_code():
    import pathlib
    src = pathlib.Path(
        "goldenswing/execution/mt5_runner.py").read_text()
    assert '"layer_no_order", "rejected")' in src or \
        '"rejected", "layer_no_order")' in src
