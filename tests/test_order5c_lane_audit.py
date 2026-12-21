"""Orderpath round5 slice C: layer / pool / trim degenerate audit.

Fail-open shapes hunted: junk/NaN/inf/bool/string lots, entry,
stop, direction, flags and counts; layer volume exceeding the
position; duplicate layer keys minting pool headroom; trim
closing the whole position; pool risk undercounted after a
filled layer; stop sync refunding on junk geometry or ignoring
a widened broker stop; layer caps bypassed by junk config;
filled layers re-armed as duplicates.
"""
from types import SimpleNamespace

import pytest
from test_mt5_layering import _base_position, _layer_sig, _runner

from goldenswing.execution.executor import OrderRequest, Position
from goldenswing.execution.risk import gold_spec
from goldenswing.execution.tick_manager import Layer, TickAction, TickManager
from goldenswing.live.stacking import StackingConfig, child_entry_id, evaluate_layer_add

NAN = float("nan")
INF = float("inf")


def _notes(runner):
    return "\n".join(r.get("text", "")
                     for r in runner.journal.records()
                     if r.get("type") == "note")


def _fresh(tmp_path):
    runner = _runner(tmp_path)
    _base_position(runner)
    # Pin the tick clock midweek (battery75): the fake feed
    # carries no market_open claim, so since exec11b the
    # legacy calendar leg judges market-open on the
    # evaluation clock — with no tick time that is the wall
    # clock, and a run inside the daily break / weekly close
    # refused every layer as market_closed before the seam
    # under test (gate_geometry never counted).  Same pin
    # as test_gs_execution_isolation.
    runner._last_tick = {"time": "2026-10-14T12:00:00+00:00",
                         "mid": 2010.0, "bid": 2009.8,
                         "ask": 2010.2}
    return runner


def _tm():
    tm = TickManager()
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=1.0,
                       stop_loss=1990.0, entry_ref=2000.0,
                       targets=[2030.0], atr=10.0, bar_index=5)
    tm.open(ticket=101, request=req, fill_price=2000.0,
            entry_bar=6, broker_sl=1987.5)
    return tm


# ---------------------------------------------------------- stacking
def _stack_args(**over):
    values = {
        "parent_setup_id": "p1", "mode": "pyramid",
        "trigger_id": "t1", "trigger_direction": 1,
        "parent_direction": 1, "parent_open": True,
        "parent_thesis_valid": True, "trigger_fresh": True,
        "trigger_independent": True,
        "trigger_already_used": False,
        "parent_unrealized_r": 0.8, "active_layers": 1,
        "max_layers": 3, "risk_budget_money": 10.0,
        "existing_worst_case_risk_money": 5.0,
        "proposed_worst_case_risk_money": 2.0,
        "broker_stop_verified": True}
    values.update(over)
    return values


def test_stacking_nan_threshold_never_eligible():
    with pytest.raises(ValueError):
        StackingConfig(pyramid_min_favourable_r=NAN)
    with pytest.raises(ValueError):
        StackingConfig(same_setup_min_parent_r=NAN)
    with pytest.raises(ValueError):
        StackingConfig(pyramid_min_favourable_r=INF)
    # A config mutated after construction is re-validated at use:
    # NaN threshold made parent_r < NaN False, so a losing parent
    # pyramided.
    cfg = StackingConfig()
    object.__setattr__(cfg, "pyramid_min_favourable_r", NAN)
    out = evaluate_layer_add(**_stack_args(
        parent_unrealized_r=-5.0, config=cfg))
    assert out["eligible"] is False


@pytest.mark.parametrize("over", [
    {"mode": "junk"}, {"mode": None}, {"mode": 1},
    {"parent_setup_id": None}, {"parent_setup_id": "  "},
    {"parent_setup_id": 123}, {"trigger_id": None},
    {"trigger_id": ""}, {"active_layers": NAN},
    {"active_layers": 1.5}, {"active_layers": True},
    {"active_layers": "1"}, {"max_layers": 0},
    {"max_layers": -1}, {"max_layers": NAN},
    {"max_layers": "3"}, {"max_layers": True},
    {"parent_open": "false"}, {"parent_thesis_valid": "false"},
    {"trigger_fresh": "false"}, {"trigger_independent": "false"},
    {"trigger_already_used": "false"},
    {"broker_stop_verified": "false"},
    {"parent_direction": True, "trigger_direction": True},
    {"parent_direction": 1.0, "trigger_direction": 1.0},
    {"parent_unrealized_r": True}, {"parent_unrealized_r": "0.8"},
    {"risk_budget_money": "10"},
    {"existing_worst_case_risk_money": "5"},
    {"proposed_worst_case_risk_money": True},
    {"config": "junk"},
])
def test_stacking_degenerate_inputs_refuse_not_raise(over):
    out = evaluate_layer_add(**_stack_args(**over))
    assert out["eligible"] is False


def test_stacking_config_degenerate_rejected():
    for kw in ({"max_layers": True}, {"max_layers": 2.9},
               {"max_layers": "2"},
               {"pyramid_min_favourable_r": "0.5"},
               {"pyramid_min_favourable_r": True}):
        with pytest.raises(ValueError):
            StackingConfig(**kw)
    with pytest.raises(ValueError):
        child_entry_id(None, "pyramid", "t1")
    with pytest.raises(ValueError):
        child_entry_id("p1", "pyramid", None)
    # Whitespace variants are the same identity, not a re-arm.
    assert child_entry_id(" p1 ", "pyramid", " t1 ") == \
        child_entry_id("p1", "pyramid", "t1")


# ------------------------------------------------------- tick layers
def test_add_layer_whitespace_alert_dedupes():
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.5, sl=1997.5,
                 alert_id=" layer-1 ")
    again = tm.add_layer(101, entry=2010.0, volume=0.5,
                         sl=1997.5, alert_id="layer-1")
    assert again is not None
    assert len(tm.layers(101)) == 2
    assert tm.position(101).volume == pytest.approx(1.5)


def test_add_layer_on_corrupt_book_refused():
    tm = _tm()
    tm._states[101].layers[0].volume = NAN
    assert tm.add_layer(101, entry=2010.0, volume=0.5,
                        sl=1997.5, alert_id="l1") is None
    tm = _tm()
    # Layer book sum disagrees with tracked volume: stacking on
    # it would bury the disagreement.
    tm._states[101].layers[0].volume = 0.25
    assert tm.add_layer(101, entry=2010.0, volume=0.5,
                        sl=1997.5, alert_id="l1") is None
    assert tm.position(101).volume == pytest.approx(1.0)


def test_layers_copy_drops_junk_shared_objects():
    tm = _tm()
    junk = SimpleNamespace(volume=9.0, sl=1.0)
    tm._states[101].layers.append(junk)
    out = tm.layers(101)
    assert all(isinstance(ly, Layer) for ly in out)
    assert junk not in out


@pytest.mark.parametrize("volume", [NAN, INF, True, "0.5", -1.0])
def test_reduce_layers_junk_volume_never_wipes_book(volume):
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.5, sl=1997.5,
                 alert_id="l1")
    TickManager._reduce_layers(tm._states[101], volume)
    assert [ly.volume for ly in tm.layers(101)] == [1.0, 0.5]


def test_close_top_layer_volume_capped_by_position():
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.5, sl=1997.5,
                 alert_id="l1")
    # Mutated top layer: trim dispatched 50 lots on a 1.5-lot
    # position, closing the whole thing (base included).
    tm._states[101].layers[-1].volume = 50.0
    assert tm.close_top_layer(101) is None
    tm._states[101].layers[-1].volume = 1.5  # == whole position
    assert tm.close_top_layer(101) is None
    tm._states[101].layers[-1].volume = 0.5
    tm._states[101].layers[-1].sl = 1e308
    assert tm.close_top_layer(101) is None
    tm._states[101].layers[-1].sl = 1997.5
    action = tm.close_top_layer(101)
    assert action is not None
    assert action.volume == pytest.approx(0.5)


def test_apply_trim_and_layer_stop_never_close_whole():
    tm = _tm()
    tm.add_layer(101, entry=2010.0, volume=0.5, sl=1997.5,
                 alert_id="l1")
    tm._states[101].layers[-1].volume = 50.0
    tm.apply(101, TickAction("trim", level=1997.5, volume=50.0,
                             reason="trim"))
    assert tm.position(101).closed is False
    assert tm.position(101).volume == pytest.approx(1.5)
    tm.apply(101, TickAction("layer_stop", level=1997.5,
                             volume=50.0, reason="layer_stop"))
    assert tm.position(101).closed is False
    assert tm.position(101).volume == pytest.approx(1.5)


# ------------------------------------------------- broker state/gate
def _gate(runner, **over):
    pos = runner.tick_manager.position(101)
    snapshot, fail = runner._layer_broker_state(101, pos)
    kw = {"ticket": 101, "pos": pos,
          "layers": runner.tick_manager.layers(101),
          "snapshot": snapshot, "mid": 2010.0, "lots": 0.08,
          "stop0": 1997.5, "mode": "same_setup",
          "trigger_key": "trig1", "trigger_independent": True,
          "max_layers": 3, "budget": 1350.0, "spec": gold_spec(),
          "pb": SimpleNamespace(name="fvg"), "sig": _layer_sig(),
          "stats": {}}
    kw.update(over)
    if fail is not None and "snapshot" not in over:
        return False
    return runner._layer_policy_gate(**kw)


@pytest.mark.parametrize("mut", [
    lambda p: setattr(p, "sl", INF),
    lambda p: setattr(p, "sl", 2100.0),       # stop crossed mid
    lambda p: setattr(p, "sl", 1999.999999),  # epsilon stop
    lambda p: setattr(p, "sl", "1987.5"),
    lambda p: setattr(p, "direction", -1),    # broker flipped
    lambda p: setattr(p, "volume", "1.0"),
    lambda p: setattr(p, "volume", True),
    lambda p: setattr(p, "entry_price", "2000"),
    lambda p: setattr(p, "magic", "260101"),
    lambda p: setattr(p, "symbol", "EURUSD"),
])
def test_gate_broker_parent_degenerate_refused(tmp_path, mut):
    runner = _fresh(tmp_path)
    mut(runner.executor._positions[0])
    assert _gate(runner) is False


def test_gate_duplicate_parent_and_negative_hedge_refused(tmp_path):
    runner = _fresh(tmp_path)
    runner.executor._positions.append(Position(
        ticket=101, symbol="XAUUSD", direction=1, volume=1.0,
        entry_price=2000.0, sl=INF, tp=0.0,
        magic=runner.cfg.magic, alert_id=""))
    assert _gate(runner) is False

    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    pos.alert_id = "baseA"
    runner.executor._positions[0].alert_id = "baseA"
    runner.executor._positions[0].volume = 1.08
    # A negative-volume hedging row cancelled the excess back to
    # the tracked volume, hiding 0.08 lots of real exposure.
    runner.executor._positions.append(Position(
        ticket=102, symbol="XAUUSD", direction=1, volume=-0.08,
        entry_price=2010.0, sl=1987.5, tp=0.0,
        magic=runner.cfg.magic, alert_id="baseA"))
    assert _gate(runner) is False


def test_gate_manual_adopted_truthy_junk_no_magic_bypass(tmp_path):
    runner = _fresh(tmp_path)
    runner.executor._positions[0].magic = 999999
    runner._position_ctx = {101: {"manual_adopted": "false"}}
    assert _gate(runner) is False


@pytest.mark.parametrize("over", [
    {"mid": True}, {"mid": 0.0}, {"mid": "2010"}, {"mid": NAN},
    {"lots": True, "budget": 1e9}, {"lots": "0.08"},
    {"lots": NAN}, {"lots": -0.08},
    {"stop0": 2020.0},          # wrong side of entry
    {"stop0": 2009.999999},     # epsilon stop
    {"stop0": "1997.5"}, {"max_layers": 0},
    {"max_layers": NAN}, {"max_layers": "3"},
    {"mode": "junk"}, {"mode": None},
    {"trigger_key": ""}, {"trigger_key": None},
    {"trigger_independent": "false"}, {"budget": "1350"},
    {"budget": INF}, {"snapshot": "x"},
    {"snapshot": {"parent": object(), "broker_sl": 1987.5,
                  "broker_entry": 2000.0}},
    {"layers": [Layer(entry=2000.0, volume=-5.0, sl=1987.5,
                      alert_id="b")]},
    {"layers": [Layer(entry=NAN, volume=1.0, sl=1987.5,
                      alert_id="b")]},
    {"layers": [Layer(entry=2000.0, volume=0.01, sl=1987.5,
                      alert_id="b")]},  # sum != tracked volume
])
def test_gate_degenerate_inputs_refuse_not_raise(tmp_path, over):
    runner = _fresh(tmp_path)
    assert _gate(runner, **over) is False


@pytest.mark.parametrize("direction", [True, 1.9, "1", 0, 2])
def test_gate_sig_direction_degenerate_refused(tmp_path, direction):
    runner = _fresh(tmp_path)
    assert _gate(runner, sig=_layer_sig(direction=direction)) \
        is False


def test_gate_existing_risk_floored_by_pool_consumption(tmp_path):
    runner = _fresh(tmp_path)
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    # Pool books a filled leg the tracked layers do not show:
    # gate arithmetic on tracked layers alone undercounts it.
    runner._pool_book_layer(
        101, lots=0.08, entry=2010.0, stop=1997.5, direction=1,
        alert_id="unbooked-leg")
    assert float(pool.consumption()) == pytest.approx(1350.0)
    assert _gate(runner) is False


# ------------------------------------------------------------- pool
@pytest.mark.parametrize("base_alert,add_alert", [
    ("same", "same"), ("", "")])
def test_heal_duplicate_layer_key_books_reality(
        tmp_path, base_alert, add_alert):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    pos.alert_id = base_alert
    runner.tick_manager._states[101].layers[0].alert_id = \
        base_alert
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id=add_alert)
    pool = runner._heal_pool(
        101, pos, runner.tick_manager.layers(101))
    assert pool is not None
    # $1250 base + $100 layer consumed; no minted headroom.
    assert float(pool.consumption()) == pytest.approx(1350.0)
    assert float(pool.headroom()) == pytest.approx(0.0)


@pytest.mark.parametrize("layer", [
    Layer(entry=2000.0, volume=NAN, sl=1987.5, alert_id="b"),
    Layer(entry=2000.0, volume=-1.0, sl=1987.5, alert_id="b"),
    Layer(entry=2000.0, volume=0.0, sl=1987.5, alert_id="b"),
    Layer(entry="junk", volume=1.0, sl=1987.5, alert_id="b"),
    Layer(entry=2000.0, volume=1.0, sl=NAN, alert_id="b"),
    Layer(entry=2000.0, volume=True, sl=1987.5, alert_id="b"),
    Layer(entry=2000.0, volume="1", sl=1987.5, alert_id="b"),
    # Layer sum understates the tracked 1.0-lot position.
    Layer(entry=2000.0, volume=0.01, sl=1987.5, alert_id="b"),
])
def test_heal_junk_layers_refuse_no_empty_pool(tmp_path, layer):
    runner = _fresh(tmp_path)
    pos = runner.tick_manager.position(101)
    pool = runner._heal_pool(101, pos, [layer])
    assert pool is None
    assert 101 not in runner._pools


def test_pool_book_over_ceiling_books_reality_headroom_zero(
        tmp_path):
    runner = _fresh(tmp_path)
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    assert float(pool.headroom()) == pytest.approx(100.0)
    booked = runner._pool_book_layer(
        101, lots=1.0, entry=2010.0, stop=1997.5, direction=1,
        alert_id="big")
    assert booked is True
    # The filled layer is in the ledger; the next layer cannot
    # re-spend the $100 headroom this fill already blew through.
    assert float(pool.consumption()) == pytest.approx(2500.0)
    assert float(pool.headroom()) == pytest.approx(0.0)
    # layer_ids are canonical identities: the size9a i/l fold
    # (mirroring the tick book) books "big" as "blg".
    assert pool.layer_ids() == ["base", "blg"]


def test_pool_book_no_pool_and_junk_direction_not_success(
        tmp_path):
    runner = _fresh(tmp_path)
    assert runner._pool_book_layer(
        999, lots=0.08, entry=2010.0, stop=1997.5, direction=1,
        alert_id="x") is False
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    for direction in (None, True, 1.9, "1", 2):
        assert runner._pool_book_layer(
            101, lots=0.01, entry=2010.0, stop=1997.5,
            direction=direction,
            alert_id=f"d{direction}") is False
    # Unbookable filled legs drain headroom: unknown exposure
    # never leaves spendable budget behind.
    assert float(pool.headroom()) == pytest.approx(0.0)


def test_create_pool_junk_never_stores_empty_pool(tmp_path):
    runner = _fresh(tmp_path)
    for kw in ({"lots": NAN}, {"lots": -1.0}, {"entry": "x"},
               {"stop": NAN}, {"direction": 2},
               {"direction": True}, {"alert_id": None}):
        args = {"lots": 1.0, "entry": 2000.0, "stop": 1987.5,
                "direction": 1, "alert_id": "base"}
        args.update(kw)
        assert runner._create_pool(555, **args) is None
        assert 555 not in runner._pools
    runner.feed.account_state = lambda: {"equity": INF}
    assert runner._create_pool(
        556, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base") is None
    assert 556 not in runner._pools


def test_pool_sync_junk_stop_no_refund(tmp_path):
    runner = _fresh(tmp_path)
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    runner._pool_sync_stop(101, "base", 1e308)
    assert float(pool.consumption()) == pytest.approx(1250.0)
    assert float(pool.headroom()) == pytest.approx(100.0)
    runner._pool_sync_stop(101, "base", "2000")
    assert float(pool.consumption()) == pytest.approx(1250.0)


def test_pool_sync_widened_broker_stop_books_reality(tmp_path):
    runner = _fresh(tmp_path)
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    # Owner widened the broker stop externally: the ledger must
    # book the larger exposure, not keep the old tight number
    # and mint layer headroom against a wider real stop.
    runner._pool_sync_stop(101, "base", 1900.0)
    assert float(pool.consumption()) == pytest.approx(10000.0)
    assert float(pool.headroom()) == pytest.approx(0.0)


def test_pool_sync_base_key_fallback(tmp_path):
    runner = _fresh(tmp_path)
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base-key")
    # Callers sync by pos.alert_id, which need not equal the
    # pool's base key; the refund must still land on the base.
    runner._pool_sync_stop(101, "", 2000.0)
    assert float(pool.consumption()) < 1250.0


# ------------------------------------------------------ record fill
def test_record_fill_over_ceiling_pool_books_reality(tmp_path):
    runner = _fresh(tmp_path)
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=2010.0, lots=1.0,
        stop0=1997.5, stats={})
    assert len(runner.tick_manager.layers(101)) == 2
    # Booked over the ceiling without widening the envelope;
    # the breakeven roll then refunds the base leg net of
    # friction (1250 -> 62.5), leaving only that honest
    # headroom against the original $1350 budget.
    assert float(pool.budget) == pytest.approx(1350.0)
    assert float(pool.consumption()) == pytest.approx(1312.5)
    assert float(pool.headroom()) == pytest.approx(37.5)


def test_record_fill_opposite_direction_unbooked(tmp_path):
    runner = _fresh(tmp_path)
    stats = {}
    runner._record_layer_fill(
        "fvg", _layer_sig(direction=-1), fill=2010.0, lots=0.08,
        stop0=1997.5, stats=stats)
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.0)
    assert stats.get("layer_fill_unbooked") == 1


def test_record_fill_junk_mid_and_funding_no_crash(tmp_path):
    runner = _fresh(tmp_path)
    runner._last_tick = {"mid": "junk"}
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=2010.0, lots=0.08,
        stop0=1997.5, stats={},
        funding_events=[SimpleNamespace(
            key="e1", invalidation="junk", kind="x")])
    assert len(runner.tick_manager.layers(101)) == 2
    # No stop roll on a junk mid.
    assert runner.executor.modifies == []


def test_record_fill_no_breakeven_roll_above_mid(tmp_path):
    runner = _fresh(tmp_path)
    runner._last_tick = {"mid": 1995.0, "bid": 1994.8,
                         "ask": 1995.2}
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=1996.0, lots=0.08,
        stop0=1983.5, stats={})
    # Breakeven 2000 sits above the 1995 mid: rolling there is
    # a stop through the market, never a tightening.
    assert runner.executor.modifies == []


def test_record_fill_duplicate_tracked_not_rearmed(tmp_path):
    runner = _fresh(tmp_path)
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=2010.0, lots=0.08,
        stop0=1997.5, stats={})
    stats = {}
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=2010.0, lots=0.08,
        stop0=1997.5, stats=stats)
    assert len(runner.tick_manager.layers(101)) == 2
    assert runner.tick_manager.position(101).volume == \
        pytest.approx(1.08)
    assert stats.get("layer_fill_duplicate") == 1


# ------------------------------------------------------------- trim
def test_trim_mutated_top_never_closes_whole(tmp_path):
    runner = _fresh(tmp_path)
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l1")
    runner.executor._positions[0].volume = 1.08
    runner.tick_manager._states[101].layers[-1].volume = 50.0
    msg = runner.trim_top_layer()
    assert "trimmed" not in msg
    assert runner.executor.closes == []
    assert len(runner.executor._positions) == 1


def test_trim_releases_pool_layer(tmp_path):
    runner = _fresh(tmp_path)
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    runner._record_layer_fill(
        "fvg", _layer_sig(), fill=2010.0, lots=0.08,
        stop0=1997.5, stats={})
    # Base refunded to friction reserve at breakeven + $100
    # layer leg.
    assert float(pool.consumption()) == pytest.approx(162.5)
    # Broker truth (order6c trim reconciliation): the filled
    # layer grew the broker position to 1.08 lots.
    runner.executor._positions[0].volume = 1.08
    msg = runner.trim_top_layer()
    assert "trimmed" in msg
    assert float(pool.consumption()) == pytest.approx(62.5)
    assert float(pool.headroom()) == pytest.approx(1287.5)


def test_trim_junk_mid_closes_once_books_apply(tmp_path):
    runner = _fresh(tmp_path)
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l1")
    runner.executor._positions[0].volume = 1.08
    runner._last_tick = {"mid": "junk"}
    msg = runner.trim_top_layer()
    assert "trimmed" in msg
    assert len(runner.executor.closes) == 1
    assert len(runner.tick_manager.layers(101)) == 1
    # Retry cannot close a second leg: the book already moved.
    runner.trim_top_layer()
    assert len(runner.executor.closes) == 1


def test_trim_picks_the_trimmable_ticket(tmp_path):
    runner = _fresh(tmp_path)
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=1.0,
                       stop_loss=1990.0, entry_ref=2000.0,
                       targets=[2030.0], atr=10.0, bar_index=5)
    runner.tick_manager.open(ticket=102, request=req,
                             fill_price=2000.0, entry_bar=6,
                             broker_sl=1987.5)
    runner.tick_manager.add_layer(
        102, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l1")
    # Broker truth for the trimmable ticket (order6c).
    runner.executor._positions.append(Position(
        ticket=102, symbol="XAUUSD", direction=1, volume=1.08,
        entry_price=2000.0, sl=1987.5, tp=2030.0,
        magic=runner.cfg.magic, alert_id=""))
    msg = runner.trim_top_layer()
    assert "trimmed" in msg
    assert runner.executor.closes == [(102, 0.08)]


def test_trim_ambiguous_tickets_refused(tmp_path):
    runner = _fresh(tmp_path)
    runner.tick_manager.add_layer(
        101, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l1")
    req = OrderRequest(symbol="XAUUSD", direction=1, volume=1.0,
                       stop_loss=1990.0, entry_ref=2000.0,
                       targets=[2030.0], atr=10.0, bar_index=5)
    runner.tick_manager.open(ticket=102, request=req,
                             fill_price=2000.0, entry_bar=6,
                             broker_sl=1987.5)
    runner.tick_manager.add_layer(
        102, entry=2010.0, volume=0.08, sl=1997.5,
        alert_id="l2")
    msg = runner.trim_top_layer()
    assert "trimmed" not in msg
    assert runner.executor.closes == []


# ------------------------------------------------------- layer caps
def test_try_layer_junk_layer_cap_config_refuses(tmp_path):
    runner = _fresh(tmp_path)
    runner.cfg.layer_max_layers = "3"
    stats = {}
    runner._try_layer(SimpleNamespace(name="fvg"),
                      _layer_sig(), stats)
    assert stats.get("layers", 0) == 0
    assert len(runner.tick_manager.layers(101)) == 1
    assert runner.executor.orders == []


def test_try_layer_negative_profit_gate_config_refuses(tmp_path):
    runner = _fresh(tmp_path)
    runner.cfg.layer_min_profit_r = -5.0
    runner._last_tick = {"mid": 1990.0, "bid": 1989.8,
                         "ask": 1990.2}  # losing parent
    stats = {}
    runner._try_layer(SimpleNamespace(name="fvg"),
                      _layer_sig(), stats)
    assert stats.get("layers", 0) == 0
    assert runner.executor.orders == []


def test_layer_stop_releases_pool_leg(tmp_path):
    runner = _fresh(tmp_path)
    pool = runner._pool_for_open(
        101, lots=1.0, entry=2000.0, stop=1987.5, direction=1,
        alert_id="base")
    # Tight layer stop (invalidation 2005 -> stop0 2002.5,
    # above the base breakeven the fill rolls to).
    runner._try_layer(SimpleNamespace(name="fvg"),
                      _layer_sig(invalidation=2005.0), {})
    assert len(runner.tick_manager.layers(101)) == 2
    consumption_before = float(pool.consumption())
    assert consumption_before > 62.5
    stats = {"tick_actions": 0}
    runner._manage_tick(2002.0, stats)
    assert len(runner.tick_manager.layers(101)) == 1
    # Only the base leg's friction reserve remains booked.
    assert float(pool.consumption()) == pytest.approx(62.5)
