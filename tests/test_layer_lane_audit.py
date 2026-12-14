"""Layer lane audit — owner live 2026-12-14: 4-6 qualified
signals hit layer_no_order with no reason while a manual SHORT
was open (kijun_bounce M15 SHORT 3697.23/3715.86/3669.27;
qm_m15_daily_hier SHORT 3716.32/3724.89/3699.79).

Root: the roster route got the 2026-11-28 room-under-cap fix
(holding with room -> NEW base order, layer only at cap), but
the three native routes (qm_m5, qm_d1, consolidated-desk
native) still diverted EVERY candidate to _try_layer whenever
any position was held.  With one manual position (slots 1/3)
every qualified native candidate sat out, and the layer skip
carried no reason code on the card.
"""
from types import SimpleNamespace

from goldenswing.execution.executor import OrderRequest, Position
from goldenswing.execution.mt5_runner import MT5Runner, MT5RunnerConfig
from goldenswing.execution.risk import gold_spec


class _Exec:
    def __init__(self):
        self.orders = []
        self._positions = []

    def symbol_spec(self, symbol):
        return gold_spec()

    def positions(self, symbol=None):
        return list(self._positions)


def _runner(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL",
        news_pause_enabled=False)
    feed = SimpleNamespace(
        account_state=lambda: {"equity": 63.95, "balance": 30.92,
                               "free_margin": 63.95},
        order_margin=lambda *, volume, price, direction: 1.0)
    runner = MT5Runner(cfg, feed=feed, executor=_Exec())
    runner._last_tick = {"mid": 3697.23, "bid": 3697.0,
                         "ask": 3697.5, "spread": 0.24}
    runner.calls = []
    runner._place_live_order = (
        lambda pb, sig, stats, **kw: runner.calls.append(
            ("order", pb.name)))
    return runner


def _hold(runner, ticket=101, direction=-1, entry=3700.0):
    req = OrderRequest(symbol=runner.cfg.symbol,
                       direction=direction, volume=0.01,
                       stop_loss=entry - direction * 18.0,
                       entry_ref=entry, targets=[entry + direction * 30],
                       atr=12.0, bar_index=5)
    runner.tick_manager.open(ticket=ticket, request=req,
                             fill_price=entry, entry_bar=6,
                             broker_sl=req.stop_loss)
    runner.executor._positions.append(Position(
        ticket=ticket, symbol=runner.cfg.symbol,
        direction=direction, volume=0.01, entry_price=entry,
        sl=req.stop_loss, tp=0.0, magic=0, alert_id="manual"))


def _sig(direction=-1, entry=3697.23, stop=3715.86, target=3669.27):
    return SimpleNamespace(direction=direction, score=48.3867,
                           entry_ref=entry, invalidation=stop,
                           targets=[target], atr=12.0, index=100)


def test_owner_kijun_manual_short_room_places_base_order(tmp_path):
    runner = _runner(tmp_path)
    _hold(runner)  # manual SHORT, slots 1/3
    stats = {}
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="kijun_bounce"), _sig(), stats,
        signal_ctx={"playbook": "kijun_bounce"})
    assert branch == "order"
    assert runner.calls == [("order", "kijun_bounce")]


def test_owner_qm_daily_manual_short_room_places_base_order(tmp_path):
    runner = _runner(tmp_path)
    _hold(runner)
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="qm_m15_daily_hier"),
        _sig(entry=3716.32, stop=3724.89, target=3699.79), {},
        signal_ctx={"playbook": "qm_m15_daily_hier"})
    assert branch == "order"
    assert runner.calls == [("order", "qm_m15_daily_hier")]


def test_hot_scalp_plus_manual_short_places_base_order(tmp_path):
    # Owner key fact: ALL layer_no_order came after a hot scalp
    # filled.  Hot scalp + manual short = 2 tickets, slots 2/3:
    # room remains, so qualified shorts place base orders — the
    # old native holding->layer diversion then skipped in
    # _try_layer (tickets != 1) with no reason, blanket.
    runner = _runner(tmp_path)
    _hold(runner, ticket=101, entry=3690.0)   # hot scalp short
    _hold(runner, ticket=102, entry=3700.0)   # manual short
    for name, sig in (
            ("kijun_bounce", _sig()),
            ("qm_m15_daily_hier",
             _sig(entry=3716.32, stop=3724.89, target=3699.79))):
        branch = runner._dispatch_order_or_layer(
            SimpleNamespace(name=name), sig, {},
            signal_ctx={"playbook": name})
        assert branch == "order", name
    assert runner.calls == [("order", "kijun_bounce"),
                            ("order", "qm_m15_daily_hier")]


def test_no_position_and_opposite_with_room_place_base(tmp_path):
    runner = _runner(tmp_path)
    assert runner._dispatch_order_or_layer(
        SimpleNamespace(name="kijun_bounce"), _sig(), {},
        signal_ctx={}) == "order"
    _hold(runner, direction=-1)
    assert runner._dispatch_order_or_layer(
        SimpleNamespace(name="kijun_bounce"),
        _sig(direction=1, entry=3697.23, stop=3678.0,
             target=3725.0), {}, signal_ctx={}) == "order"
    assert len(runner.calls) == 2


def test_at_cap_three_positions_named_max_positions(tmp_path):
    runner = _runner(tmp_path)
    for t in (101, 102, 103):
        _hold(runner, ticket=t)
    stats = {}
    pre = runner._order_snapshot(stats)
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="kijun_bounce"), _sig(), stats,
        signal_ctx={})
    assert branch == "layer"
    assert runner.calls == []
    ores, code = runner._order_outcome(stats, pre, holding=True)
    assert ores == "layer_no_order"
    assert code == "layer.max_positions"
    assert "3/3" in runner._refusal_suffix(code)


def test_at_cap_opposite_named_no_flip(tmp_path):
    runner = _runner(tmp_path)
    _hold(runner, direction=-1)
    runner._pending_orders = {
        1: SimpleNamespace(is_layer=False),
        2: SimpleNamespace(is_layer=False)}
    stats = {}
    pre = runner._order_snapshot(stats)
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="kijun_bounce"),
        _sig(direction=1, entry=3697.23, stop=3678.0,
             target=3725.0), stats, signal_ctx={})
    assert branch == "layer"
    ores, code = runner._order_outcome(stats, pre, holding=True)
    assert (ores, code) == ("layer_no_order",
                            "layer.opposite_direction")
    assert "against" in runner._refusal_suffix(code)


def test_at_cap_same_direction_profit_gate_named(tmp_path):
    runner = _runner(tmp_path)
    _hold(runner, direction=-1, entry=3700.0)
    runner._pending_orders = {
        1: SimpleNamespace(is_layer=False),
        2: SimpleNamespace(is_layer=False)}
    runner._last_tick = {"mid": 3701.0, "bid": 3700.8,
                         "ask": 3701.2, "spread": 0.24}
    stats = {}
    pre = runner._order_snapshot(stats)
    branch = runner._dispatch_order_or_layer(
        SimpleNamespace(name="kijun_bounce"), _sig(), stats,
        signal_ctx={})
    assert branch == "layer"
    ores, code = runner._order_outcome(stats, pre, holding=True)
    assert (ores, code) == ("layer_no_order", "layer.profit_gate")
    suffix = runner._refusal_suffix(code)
    assert "R" in suffix and "required" in suffix


def test_every_route_uses_shared_dispatch():
    import pathlib
    src = pathlib.Path(
        "goldenswing/execution/mt5_runner.py").read_text()
    # roster + qm_m5 + qm_d1 + desk-native
    assert src.count("_dispatch_order_or_layer(") >= 5
    assert "if holding:\n            self._try_layer" not in src
    assert "if _holding:\n            self._try_layer" not in src
