"""Orderpath2 total rehearsal — owner order 'fix all this thing'
2026-12-14 after repeated live refusals (comment x3, r_floor,
halt latch, adoption).

Every qualified shape all 125 playbooks can emit through the
strict fake terminal; every local-validation refusal named exact,
never order.unknown_broker; owner three rejected candidates exact
numbers place or named legit refusal.
"""
import re
from types import SimpleNamespace

from mt5_fakes import FakeMT5

from goldenswing.execution.assessment_render import freshness_lines
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5 import MT5Executor, build_ladder
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

_COMMENT = re.compile(r"^[A-Za-z0-9_]{1,24}$")


def _fake(**kw):
    kw.setdefault("symbols", ["XAUUSDm"])
    kw.setdefault("digits", 3)
    kw.setdefault("point", 0.001)
    kw.setdefault("tick_script", [(3680.0, 3680.24, 0)] * 8)
    return FakeMT5(**kw)


def _req(**kw):
    base = {"symbol": "XAUUSDm", "direction": -1, "volume": 0.01,
            "stop_loss": 3690.0, "entry_ref": 3680.12,
            "take_profit": 3650.0, "targets": [3650.0], "atr": 10.0,
            "alert_id": "MT5-bpr_hier_m1-2026-12-14-1",
            "magic": 260101}
    base.update(kw)
    return OrderRequest(**base)


# ---------------------------------------------------------- 125 sweep
def test_all_129_playbook_shapes_place_strict():
    assert len(PLAYBOOK_NAMES) == 139
    shapes = 0
    for name in PLAYBOOK_NAMES:
        for direction in (1, -1):
            for kind in ("market", "limit", "stop"):
                for tp in (None, 3700.0 if direction == 1 else 3650.0):
                    fake = _fake()
                    ex = MT5Executor(mt5_module=fake, magic=260101)
                    price = 0.0
                    if kind == "limit":
                        price = 3675.0 if direction == 1 else 3685.0
                    elif kind == "stop":
                        price = 3685.0 if direction == 1 else 3675.0
                    res = ex.place_order(_req(
                        direction=direction,
                        stop_loss=3670.0 if direction == 1 else 3690.0,
                        take_profit=tp, targets=[tp] if tp else [],
                        alert_id=f"MT5-{name}-2026-12-14 10:50:00+00:00",
                        order_kind=kind, order_price=price))
                    shapes += 1
                    assert res.ok, (name, direction, kind, tp,
                                    res.reason_code, res.message)
                    sent = fake.sent[-1]
                    assert _COMMENT.match(sent["comment"]), sent
                    assert fake._validate(sent) is None, sent
    assert shapes == 1668  # 139 registry x 12 shapes (entry-approach +6)


# --------------------------------------------------- owner three cases
def test_owner_bpr_candidate_places_exact():
    fake = _fake(tick_script=[(3681.629, 3681.829, 0)])
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(
        stop_loss=3692.577, entry_ref=3683.11, take_profit=3651.951,
        targets=[3670.58]))
    assert res.ok, res.message
    sent = fake.sent[-1]
    assert sent["price"] == 3681.629 and sent["deviation"] == 201
    assert _COMMENT.match(sent["comment"])


def test_owner_trend_trail_tp_absent_places_exact():
    fake = _fake(tick_script=[(3682.687, 3682.887, 0)])
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(
        stop_loss=3689.552, entry_ref=3680.03, take_profit=None,
        targets=[3663.14],
        alert_id="MT5-trend_ema_bounce_trail-2026-12-14 11:00:00+00:00"))
    assert res.ok, res.message
    assert fake.sent[-1]["tp"] == 0.0
    assert _COMMENT.match(fake.sent[-1]["comment"])


def test_owner_triangle_geometry_places_at_sent_price():
    # r_floor extension is runner-side (a7aff83); executor shape
    # with the extended target must place strict.
    fake = _fake(tick_script=[(3680.89, 3681.13, 0)])
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(
        stop_loss=3691.85, entry_ref=3680.89, take_profit=3659.45,
        targets=[3664.44, 3659.45],
        alert_id="MT5-triangle_break_dn_m15-2026-12-14 10:30:00+00:00"))
    assert res.ok, res.message


# ------------------------------------------- local invalid classification
class _InvalidField(FakeMT5):
    """Terminal locally rejects one field, accepts the correction."""

    def __init__(self, field, **kw):
        super().__init__(**kw)
        self.field = field
        self.rejects = 1

    def order_send(self, request):
        if self.rejects and self.field in request:
            # deviation retry sends 20; filling retry sends next mode
            corrected = (
                (self.field == "deviation"
                 and request["deviation"] == 20)
                or (self.field == "type_filling"
                    and len(self.sent) >= 1))
            if not corrected:
                self.sent.append(dict(request))
                self.rejects -= 1
                self._last_error = (
                    -2, f'Invalid "{self.field}" argument')
                return None
        return super().order_send(request)


def test_invalid_deviation_retries_conservative_and_places():
    fake = _InvalidField("deviation", symbols=["XAUUSDm"], digits=3,
                         point=0.001,
                         tick_script=[(3680.0, 3680.24, 0)] * 4)
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req())
    assert res.ok, res.message
    assert fake.sent[-1]["deviation"] == 20
    assert "deviation" in res.message


def test_invalid_filling_tries_next_mode_and_places():
    fake = _InvalidField("type_filling", symbols=["XAUUSDm"],
                         digits=3, point=0.001,
                         tick_script=[(3680.0, 3680.24, 0)] * 4)
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req())
    assert res.ok, res.message
    assert len(fake.sent) >= 2


def test_invalid_volume_local_named_never_unknown():
    class BadVol(FakeMT5):
        def order_send(self, request):
            self.sent.append(dict(request))
            self._last_error = (-2, 'Invalid "volume" argument')
            res = None
            return res
    fake = BadVol(symbols=["XAUUSDm"], digits=3, point=0.001,
                  tick_script=[(3680.0, 3680.24, 0)] * 4)
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req())
    assert not res.ok
    assert res.reason_code == "order.invalid_volume", res.message
    assert "volume" in res.message


def test_invalid_sl_modify_named_never_unknown():
    fake = _fake(stops_level_points=100)
    fake.positions_store.append(SimpleNamespace(
        ticket=5001, symbol="XAUUSDm", type=1, volume=0.01,
        price_open=3683.0, sl=3690.0, tp=3650.0, magic=260101,
        comment="GS_x", time=0))
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.modify_sl(5001, 3680.05)
    assert not res.ok
    assert res.reason_code == "order.invalid_stops", res.message
    assert not fake.sent          # refused pre-send, numbers named


# ------------------------------------------------------- stops level
def test_stops_level_market_refused_pre_send_named():
    fake = _fake(stops_level_points=100)
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(stop_loss=3680.30))  # 0.06 from ask (exit side), inside 0.10 stops level
    assert not res.ok
    assert res.reason_code == "order.invalid_stops", res.message
    assert "100" in res.message and not fake.sent


def test_stops_level_pending_refused_pre_send_named():
    fake = _fake(stops_level_points=100)
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(order_kind="limit", order_price=3685.0,
                              stop_loss=3685.05))
    assert not res.ok
    assert res.reason_code == "order.invalid_stops", res.message
    assert not fake.sent


def test_stops_level_satisfied_places():
    fake = _fake(stops_level_points=100)
    ex = MT5Executor(mt5_module=fake, magic=260101)
    # Stop beyond the 0.10 stops level AND the friction
    # bound (spread 0.24 needs >= 2.40 stop distance).
    res = ex.place_order(_req(stop_loss=3683.0, atr=1.0))
    assert res.ok, res.message


# ---------------------------------------------------------- trade mode
def test_symbol_trade_disabled_refused_pre_send():
    for mode in (0, 3):
        fake = _fake(symbol_trade_mode=mode)
        ex = MT5Executor(mt5_module=fake, magic=260101)
        res = ex.place_order(_req())
        assert not res.ok, mode
        assert res.reason_code in ("order.trade_disabled",
                                   "order.close_only"), res.message
        assert not fake.sent, mode


# ------------------------------------------------------------- ladder
def test_ladder_rung_lots_quantized_to_broker_step():
    zone = {"bottom": 3670.0, "top": 3690.0}
    rungs = build_ladder(direction=1, entry_ref=3680.0, zone=zone,
                         lots=0.01, volume_step=0.01, volume_min=0.01)
    # min-size order cannot ladder: no ladder -> single full pending
    assert rungs == []
    rungs = build_ladder(direction=1, entry_ref=3680.0, zone=zone,
                         lots=0.10, volume_step=0.01, volume_min=0.01)
    assert rungs
    for _lvl, lots in rungs:
        assert lots >= 0.01
        assert abs(lots / 0.01 - round(lots / 0.01)) < 1e-9, lots
    assert sum(lots for _lvl, lots in rungs) <= 0.10 + 1e-9


# -------------------------------------------------------- partial close
def test_partial_close_exact_step_and_remainder_min():
    fake = _fake()
    fake.positions_store.append(SimpleNamespace(
        ticket=5001, symbol="XAUUSDm", type=0, volume=10.0,
        price_open=3670.0, sl=3660.0, tp=3700.0, magic=260101,
        comment="GS_x", time=0))
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.close_position(5001, volume=0.29)
    assert res.ok, res.message
    assert fake.sent[-1]["volume"] == 0.29      # not float-floored 0.28

    fake2 = _fake()
    orig = fake2.symbol_info

    def si(sym):
        info = orig(sym)
        info.volume_min = 0.02
        return info
    fake2.symbol_info = si
    fake2.positions_store.append(SimpleNamespace(
        ticket=5001, symbol="XAUUSDm", type=1, volume=0.03,
        price_open=3683.0, sl=3690.0, tp=3650.0, magic=260101,
        comment="GS_x", time=0))
    ex2 = MT5Executor(mt5_module=fake2, magic=260101)
    res2 = ex2.close_position(5001, volume=0.02)
    assert not res2.ok
    assert res2.reason_code == "order.invalid_close_volume"
    assert not fake2.sent


# ------------------------------------------------------------ drift
def test_market_drift_stop_collapse_refused_named():
    fake = _fake(tick_script=[(3690.0, 3690.24, 0)])
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(entry_ref=3683.11, stop_loss=3691.46,
                              take_profit=3651.951, atr=10.0))
    assert not res.ok
    assert res.reason_code == "order.price_drifted", res.message
    assert not fake.sent


def test_market_drift_owner_case_still_places():
    # 1.481 adverse on 9.467 risk distance = 15.6% — places.
    fake = _fake(tick_script=[(3681.629, 3681.829, 0)])
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(entry_ref=3683.11, stop_loss=3692.577,
                              take_profit=3651.951, atr=10.0))
    assert res.ok, res.message


# ---------------------------------------------- degenerate spec guards
def test_tiny_volume_step_no_raise():
    fake = _fake()
    orig = fake.symbol_info

    def si(sym):
        info = orig(sym)
        info.volume_step = 1e-320
        return info
    fake.symbol_info = si
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req())          # named refusal, no raise
    assert not res.ok
    assert res.reason_code == "order.invalid_volume", res.message


def test_tick_size_grid_rounding():
    fake = _fake(digits=3)
    orig = fake.symbol_info

    def si(sym):
        info = orig(sym)
        info.trade_tick_size = 0.05
        return info
    fake.symbol_info = si
    fake.tick_script = [(3680.123, 3680.363, 0)] * 4
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(stop_loss=3690.123,
                              take_profit=3650.123))
    assert res.ok, res.message
    sent = fake.sent[-1]
    for field in ("price", "sl", "tp"):
        assert abs(sent[field] / 0.05
                   - round(sent[field] / 0.05)) < 1e-9, sent


def test_freshness_label_names_bar_clock():
    lines = freshness_lines({"data_freshness_s": 54.0,
                             "last_bar_ts": "2026-12-14T11:00:00Z"})
    text = "\n".join(lines)
    assert "54" in text and "closed bar" in text, text


def test_absurd_price_magnitude_refused_named():
    fake = _fake()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(take_profit=1e308, targets=[1e308]))
    assert not res.ok and res.reason_code, res.message
    assert not fake.sent
    fake2 = _fake(tick_script=[(1e308, 1.7e308, 0)])
    ex2 = MT5Executor(mt5_module=fake2, magic=260101)
    res2 = ex2.place_order(_req())
    assert not res2.ok and res2.reason_code == "order.no_tick"
    assert not fake2.sent


def test_volume_epsilon_normalized_to_step_grid():
    fake = _fake()
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.place_order(_req(volume=0.30000000000004))
    assert res.ok, res.message
    assert fake.sent[-1]["volume"] == 0.3


def test_partial_close_above_max_named_refusal():
    fake = _fake()
    fake.positions_store.append(SimpleNamespace(
        ticket=5001, symbol="XAUUSDm", type=0, volume=100.0,
        price_open=3670.0, sl=3660.0, tp=3700.0, magic=260101,
        comment="GS_x", time=0))
    ex = MT5Executor(mt5_module=fake, magic=260101)
    res = ex.close_position(5001, volume=60.0)
    assert not res.ok
    assert res.reason_code == "order.invalid_close_volume"
    assert not fake.sent
