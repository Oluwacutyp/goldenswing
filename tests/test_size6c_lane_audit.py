"""Sizing round6 slice C: sizing as consumed live.

Fail-closed contract: partial/tier/trim volumes are broker-step
quantized exactly once and never re-banked, junk account/lots/
spec reads refuse named before any send, and a duplicate paper
candidate never doubles exposure.
"""
from __future__ import annotations

import math
from types import SimpleNamespace as NS

import pytest

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution.executor import OrderRequest, OrderResult
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.paper import PaperExecutor
from goldenswing.execution.tick_manager import TickConfig, TickManager

NAN = float("nan")
INF = float("inf")


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
         "stop_loss": 95.0, "entry_ref": 100.0, "targets": [110.0],
         "atr": 2.0, "alert_id": "a1", "bar_index": 0}
    d.update(kw)
    return OrderRequest(**d)


def tick_pos(volume=0.03, cfg=None, **req_kw):
    tm = TickManager(ExitConfig(partial_frac=0.5),
                     cfg or TickConfig())
    pos = tm.open(ticket=1, request=req(volume=volume, **req_kw),
                  fill_price=100.0, entry_bar=0)
    return tm, pos


def partials(tm, price):
    return [a for a in tm.on_tick(1, price) if a.kind == "partial"]


# ------------------------------------------------------------ tick tiers
@pytest.mark.parametrize("volume,expected", [
    (0.03, [0.01, 0.01, 0.01]),
    (0.05, [0.02, 0.01, 0.02]),
    (0.10, [0.05, 0.02, 0.03]),
])
def test_tier_volumes_step_quantized_cumulative(volume, expected):
    # Raw frac*orig dust (0.015/0.0075 on 0.03) was quantized DOWN
    # by the executor, read as DONE_PARTIAL, the tier never burned
    # and tier 1 re-banked until the whole position was closed.
    tm, pos = tick_pos(volume)
    got = []
    for price in (106.0, 112.0, 117.0):   # past +1R/+2R/+3R
        acts = partials(tm, price)
        assert len(acts) == 1, (price, acts)
        got.append(round(acts[0].volume, 8))
        tm.apply(1, acts[0])
    assert got == expected
    assert sum(got) == pytest.approx(volume)
    assert pos.volume == pytest.approx(0.0)
    assert pos.tiers_done == 3


def test_sub_step_tiers_accumulate_to_a_bankable_leg():
    cfg = TickConfig(partial_tiers=tuple(
        (float(i + 1), 0.10) for i in range(4)))
    tm, pos = tick_pos(0.03, cfg=cfg)
    # Cumulative 10/20/30% of 0.03 is sub-step; 40% banks 0.01.
    for price in (106.0, 112.0, 117.0):
        assert partials(tm, price) == []
    acts = partials(tm, 123.0)
    assert [(a.reason, round(a.volume, 8)) for a in acts] == [
        ("partial_tier_4", 0.01)]
    tm.apply(1, acts[0])
    assert pos.tiers_done == 4
    assert pos.volume == pytest.approx(0.02)


def test_legacy_partial_volume_quantized_down():
    tm, _pos = tick_pos(0.03, cfg=TickConfig(partial_tiers=()))
    acts = partials(tm, 111.0)
    assert [(a.reason, round(a.volume, 8)) for a in acts] == [
        ("partial", 0.01)]


def test_volume_step_junk_reads_as_standing_grid():
    assert TickConfig(volume_step=NAN).volume_step == 0.01
    assert TickConfig(volume_step=0.0).volume_step == 0.01
    assert TickConfig(volume_step=INF).volume_step == 0.01
    assert TickConfig(volume_step="0.001").volume_step == 0.01
    tm, _pos = tick_pos(0.03)
    object.__setattr__(tm.tick_cfg, "volume_step", NAN)
    acts = partials(tm, 106.0)
    assert [round(a.volume, 8) for a in acts] == [0.01]


def test_zero_volume_tier_apply_burns_tier_only():
    # A tier the broker grid cannot bank (coarser spec step than
    # the tick grid) is skipped once, never retried every tick,
    # and no volume/be-earned is fabricated for the skip.
    from goldenswing.execution.tick_manager import TickAction
    tm, pos = tick_pos(0.03)
    tm.apply(1, TickAction("partial", level=105.0, volume=0.0,
                           reason="partial_tier_1"))
    assert pos.tiers_done == 1
    assert pos.volume == pytest.approx(0.03)
    assert not pos.partial_done


# ------------------------------------------------------- runner partial
def bare_runner(spec=None, close=None):
    r = object.__new__(MT5Runner)
    r.cfg = NS(symbol="XAUUSD", risk_pct=0.02)
    r.notes = []
    r.journal = NS(log_note=r.notes.append)
    r._position_ctx = {}
    r.calls = []
    r.booked = []
    r.closed = []

    def close_position(ticket, volume=None):
        r.calls.append((ticket, volume))
        return close or OrderResult(
            True, ticket=ticket, volume=volume or 0.0, price=105.0)

    r.executor = NS(symbol_spec=lambda s: spec,
                    close_position=close_position)
    r.tick_manager = NS(
        book_external_partial=lambda t, v: r.booked.append((t, v)))
    r._book_partial_leg = lambda *a, **k: r.booked.append(
        ("leg", k["volume"])) or 1.0
    r._log_management = lambda *a: None
    r._record_close = lambda *a: r.closed.append(a) or True
    r._fmt_leg_money = lambda leg: "$1"
    r._journal_close_failure = lambda *a: None
    return r


SPEC = NS(volume_step=0.01, volume_min=0.01, volume_max=50.0)
POS = NS(volume=0.10, entry_price=100.0, stop0=95.0,
         no_partial=False)


def test_runner_partial_healthy_banks_quantized():
    r = bare_runner(spec=SPEC)
    assert r._runner_partial(1, POS, 0.5, "test", {}, 105.0)
    assert r.calls == [(1, 0.05)]
    assert (1, 0.05) in r.booked


def test_runner_partial_filled_above_request_books_filled():
    # Broker filled the WHOLE position on a 50% partial request:
    # booking only the requested half left a phantom remainder
    # tracked (and managed) after the broker position was gone.
    r = bare_runner(spec=SPEC, close=OrderResult(
        True, ticket=1, volume=0.10, price=105.0))
    assert r._runner_partial(1, POS, 0.5, "test", {}, 105.0)
    assert r.closed, "full fill must record the close"
    r = bare_runner(spec=SPEC, close=OrderResult(
        True, ticket=1, volume=0.07, price=105.0))
    assert r._runner_partial(1, POS, 0.5, "test", {}, 105.0)
    assert (1, 0.07) in r.booked
    assert not r.closed


@pytest.mark.parametrize("spec,pos,price", [
    (None, POS, 105.0),                       # no spec: no assumed grid
    (NS(volume_step=1e-9, volume_min=0.01,
        volume_max=50.0), POS, 105.0),        # dust step
    (NS(volume_step=0.01, volume_min=0.01,
        volume_max=0.01), POS, 105.0),        # above broker maximum
    (SPEC, NS(volume=5000.0, entry_price=100.0, stop0=95.0,
              no_partial=False), 105.0),      # oversize held volume
    (SPEC, POS, NAN),                         # junk booking price
    (SPEC, POS, INF),
    (SPEC, POS, "105"),
])
def test_runner_partial_degenerate_refuses_before_send(spec, pos, price):
    r = bare_runner(spec=spec)
    assert r._runner_partial(1, pos, 0.5, "test", {}, price) is False
    assert r.calls == []
    assert any("REFUSED" in n for n in r.notes)


# ------------------------------------------------- guards / solvency
def guard_runner():
    r = bare_runner(spec=NS(
        volume_step=0.01, volume_min=0.01, volume_max=50.0,
        money_for_move=lambda dist, lots: dist * lots * 100.0))
    r.guards = NS(check_new_trade=lambda **kw: NS(
        allowed=True, reason=""), _state={})
    r._open_risk_state = lambda spec: (0.0, 0)
    r._open_slot_count = lambda: 0
    r._record_blocked = lambda *a: r.notes.append(a[0])
    return r


PB = NS(name="pb")
SIG = NS(entry_ref=100.0, direction=1)
ACCT = {"balance": 10000.0, "equity": 10000.0,
        "free_margin": 9000.0}


def test_risk_guards_healthy_passes():
    assert guard_runner()._check_risk_guards(
        PB, SIG, 0.05, 95.0, dict(ACCT)) is True


@pytest.mark.parametrize("lots,acct", [
    (NAN, ACCT), (INF, ACCT), (0.0, ACCT), (-0.05, ACCT),
    (500.0, ACCT), ("0.05", ACCT), (True, ACCT),
    (0.05, {**ACCT, "equity": "1000000"}),
    (0.05, {**ACCT, "equity": NAN}),
    (0.05, {**ACCT, "balance": -100.0}),
    (0.05, {**ACCT, "balance": "10000"}),
    (0.05, {"balance": 10000.0}),             # equity absent
    (0.05, None),
])
def test_risk_guards_junk_lots_or_account_refuse(lots, acct):
    r = guard_runner()
    assert r._check_risk_guards(PB, SIG, lots, 95.0, acct) is False
    assert any("risk_guard" in n for n in r.notes)


def test_margin_junk_lots_refuse():
    r = guard_runner()
    r.cfg = NS(symbol="XAUUSD", margin_buffer_pct=5.0,
               margin_shield_pct=40.0)
    r.feed = NS(order_margin=lambda **kw: 10.0)
    r._alignment = NS(golden_swing=False)
    assert r._check_margin(PB, SIG, 0.05, False, dict(ACCT)) is True
    assert r._check_margin(PB, SIG, 500.0, False, dict(ACCT)) is False
    assert r._check_margin(PB, SIG, "0.05", False, dict(ACCT)) is False


# ---------------------------------------------------------------- paper
def test_paper_duplicate_candidate_never_doubles():
    p = PaperExecutor(balance=10000.0)
    assert p.place_order(req()).ok
    dup = p.place_order(req())
    assert not dup.ok and dup.reason_code == "order.duplicate_candidate"
    bar = {"index": 1, "open": 100.0, "high": 101.0,
           "low": 99.0, "close": 100.0}
    p.advance(bar)
    assert len(p.positions()) == 1
    # Still refused while the first is open; a new alert is fine.
    assert not p.place_order(req()).ok
    assert p.place_order(req(alert_id="a2")).ok


@pytest.mark.parametrize("balance", [1e15, "10000"])
def test_paper_junk_balance_reads_as_default(balance):
    p = PaperExecutor(balance=balance)
    assert p.account_state().equity == pytest.approx(10000.0)


@pytest.mark.parametrize("balance", [-5000.0, 0.0])
def test_paper_blown_balance_is_real_not_default(balance):
    # Finite zero/negative is a blown book, not junk: it is
    # preserved exactly and place_order refuses it as blown —
    # resurrecting it as $10,000 queued orders on a dead book.
    p = PaperExecutor(balance=balance)
    assert p.account_state().balance == pytest.approx(balance)
    res = p.place_order(req())
    assert not res.ok and "blown" in res.message


def test_paper_huge_spread_reads_as_default_cost():
    from goldenswing.backtest.harness import COST_PER_OZ
    p = PaperExecutor(balance=10000.0, spread_cost=1e9)
    assert p._half_spread == pytest.approx(COST_PER_OZ / 2.0)
    assert math.isfinite(p._half_spread)


# ------------------------------------------------------------------ trim
def test_trim_junk_action_volume_never_sent():
    from goldenswing.execution.tick_manager import TickAction
    r = bare_runner(spec=SPEC)
    layer = NS(entry=101.0, sl=99.0, volume=0.05, alert_id="l1")
    r.tick_manager = NS(
        tickets=lambda: [1],
        close_top_layer=lambda t: TickAction(
            "trim", level=99.0, volume=NAN, reason="trim"),
        position=lambda t: NS(volume=0.10),
        layers=lambda t: [NS(volume=0.05), layer])
    out = r.trim_top_layer()
    assert r.calls == []
    assert "nothing to trim" in out or "refused" in out


def test_composed_tier_rehearsal_healthy_and_corrupt_grid():
    # Healthy: tick tiers -> runner grid quantization -> apply.
    # Each tier banks exactly once; the position closes at tier 3.
    tm, pos = tick_pos(0.03)
    r = bare_runner(spec=SPEC)
    banked = []
    for price in (106.0, 112.0, 117.0, 117.0):
        for act in partials(tm, price):
            q = r._quantized_partial_volume(pos.volume, act.volume)
            assert q == act.volume and q > 0
            banked.append(q)
            tm.apply(1, act)
    assert banked == [0.01, 0.01, 0.01]
    assert pos.volume == pytest.approx(0.0)
    # Corrupt/coarse broker grid: the leg is sub-minimum, the
    # tier burns once, nothing is sent and volume is untouched.
    coarse = bare_runner(spec=NS(
        volume_step=0.10, volume_min=0.10, volume_max=50.0))
    assert coarse._quantized_partial_volume(0.03, 0.01) == 0.0
    assert coarse._quantized_partial_volume(0.10, NAN) is None
    assert coarse._quantized_partial_volume(NAN, 0.01) is None
    junk = bare_runner(spec=NS(
        volume_step=0.0, volume_min=0.01, volume_max=50.0))
    assert junk._quantized_partial_volume(0.10, 0.05) is None
