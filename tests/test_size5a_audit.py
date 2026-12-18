"""Sizing round5 slice A: Kelly/lots/margin degenerate audit.

Sub-tick stops minting VOLUME_MAX, epsilon rounding past budget/cap,
forged sizing results, mutated risk/margin config, zero broker
margin (margin skipped) and fabricated free margin must all fail
closed — refuse or cap named, never oversize, never fabricate.
"""
import math
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from goldenswing.execution.exness_paper import margin_required
from goldenswing.execution.risk import SymbolSpec, gold_spec, size_position
from goldenswing.live.min_lot import evaluate_min_lot
from goldenswing.live.sizing import SizingResult, kelly_fraction, size_for_risk

NAN, INF = float("nan"), float("inf")
SPEC = gold_spec()  # tick 0.01 / $1, vol 0.01..50 step 0.01


# ---------------------------------------------------------- sub-tick stops
@pytest.mark.parametrize("stop", [0.001, 0.009, 1e-9, 5e-324])
def test_subtick_stop_declines_not_volume_max(stop):
    # $20 over a sub-tick stop sized 50 lots (VOLUME_MAX): the stop
    # distance is below one price tick — unrepresentable geometry,
    # and spread alone exceeds it many times over.
    r = size_for_risk(20, stop, SPEC)
    assert not r.ok and r.lots is None


def test_one_tick_stop_still_sizes():
    r = size_for_risk(20, 0.01, SPEC)  # exactly one tick
    assert r.ok and r.lots == Decimal(20)
    r = size_for_risk("0.12", 10.0, SPEC)  # min-floor doctrine
    assert r.ok and r.lots == Decimal(1) / Decimal(100) and r.min_override


@pytest.mark.parametrize("stop", [3999.999, 4000.0 - 1e-9])
def test_size_position_subtick_stop_zero(stop):
    s = size_position(balance=10000, risk_pct=0.02, entry=4000.0,
                      stop=stop, spec=SPEC)
    assert s.lots == 0.0 and s.reason


def test_size_position_legit_unchanged():
    s = size_position(balance=10000, risk_pct=0.02, entry=4010.0,
                      stop=4000.0, spec=SPEC)
    assert s.ok and s.lots == pytest.approx(0.2)
    assert s.risk_money <= 200.0 + 1e-9


# ------------------------------------------------- epsilon rounding up
def test_size_position_epsilon_never_rounds_past_budget():
    # raw = 0.29 - 5e-12 lots: the +1e-9 fudge floored UP to 0.29,
    # risk $290.00 on a $289.999999995 budget — "never rounds up"
    # violated by construction.
    bal = (0.29 - 5e-12) * 1000 / 0.02  # per_lot = $1000 at dist 10
    s = size_position(balance=bal, risk_pct=0.02, entry=4010.0,
                      stop=4000.0, spec=SPEC)
    assert s.risk_money <= bal * 0.02 + 1e-12
    assert s.lots <= 0.28 + 1e-12


def test_size_position_epsilon_never_rounds_past_volume_max():
    spec = SymbolSpec("X", 1.0, 0.01, 0.01, 0.29 - 5e-12, 0.01)
    s = size_position(balance=1e6, risk_pct=0.02, entry=4010.0,
                      stop=4000.0, spec=spec)
    assert s.lots <= spec.volume_max


def test_size_position_binary_error_still_floors_exact_step():
    # 0.29/0.01 == 28.999999999999996 in float: an exact-step raw
    # size must still land on 0.29, not drop a step.
    bal = 0.29 * 1000 / 0.02
    s = size_position(balance=bal, risk_pct=0.02, entry=4010.0,
                      stop=4000.0, spec=SPEC)
    assert s.lots == pytest.approx(0.29)


# ------------------------------------------------------- forged result
@pytest.mark.parametrize("lots", [Decimal("Infinity"), Decimal("NaN"),
                                  Decimal(-1), Decimal(0), "0.01",
                                  True, None, 0.01, INF])
def test_forged_live_sizing_result_not_ok(lots):
    r = SizingResult("ok", lots, Decimal(0), Decimal(0), Decimal(0),
                     Decimal(0))
    assert not r.ok


def test_sane_live_sizing_result_ok():
    r = size_for_risk(20, 10, SPEC)
    assert r.ok and r.lots == Decimal("0.02")


# ------------------------------------------------------------- Kelly cap
def _runner_stub(**cfg_kw):
    from goldenswing.execution.mt5_runner import MT5Runner
    runner = object.__new__(MT5Runner)
    runner.cfg = NS(risk_pct=0.02, margin_buffer_pct=5.0,
                    margin_shield_pct=40.0, **cfg_kw)
    runner.journal = NS(
        performance=lambda: NS(rows=[{"playbook": "hot_scalp", "r_net": 2.0}
                                     for _ in range(30)]),
        log_note=lambda *a, **k: None)
    runner.guards = NS(state={"consecutive_losses": 0})
    runner._alignment = NS(golden_swing=True)
    runner._blocked = []
    runner._record_blocked = lambda detail, pb: runner._blocked.append(detail)
    return runner


@pytest.mark.parametrize("mutated", [0.5, 5, 1e308, "0.5", True])
def test_mutated_risk_pct_never_raises_kelly_cap(mutated):
    # cfg.risk_pct is config-capped at 0.10; mutated to 0.5 the
    # quarter-Kelly fraction read 0.25 — 25% of equity per trade.
    runner = _runner_stub()
    runner.cfg.risk_pct = mutated
    fraction, _ev = runner._dynamic_risk_fraction()
    assert math.isfinite(fraction) and 0 < fraction <= 0.02


def test_kelly_legit_cap_unchanged():
    ev = kelly_fraction([{"r_net": 2.0} for _ in range(30)], cap=0.02)
    assert ev["fraction"] == pytest.approx(0.02)
    runner = _runner_stub()
    fraction, _ = runner._dynamic_risk_fraction()
    assert fraction == pytest.approx(0.02)


# ------------------------------------------------------------ margin gate
def _margin_runner(margin_req, **cfg_kw):
    runner = _runner_stub(**cfg_kw)
    runner.feed = NS(order_margin=lambda *, volume, price, direction:
                     margin_req)
    return runner


_PB = NS(name="pb")
_SIG = NS(entry_ref=4000.0, direction=1)
_ACCT = {"balance": 100.0, "equity": 100.0, "free_margin": 100.0}


def test_zero_broker_margin_refuses_not_skips():
    # order_calc_margin returning 0 for positive lots skipped the
    # margin gate entirely (buffered 0 <= free, shield post=free).
    runner = _margin_runner(0.0)
    assert runner._check_margin(_PB, _SIG, 0.01, False, dict(_ACCT)) \
        is False


@pytest.mark.parametrize("bad", [True, "2.0", NAN, INF, -1.0, 10 ** 400])
def test_junk_broker_margin_refuses(bad):
    runner = _margin_runner(bad)
    assert runner._check_margin(_PB, _SIG, 0.01, False, dict(_ACCT)) \
        is False


@pytest.mark.parametrize("bad_buffer", [NAN, -100.0, "5", True, 10 ** 400])
def test_mutated_margin_buffer_never_disables_buffer(bad_buffer):
    # margin 98, free 100: the 5% buffer refuses (102.9 > 100);
    # a NaN/negative mutated buffer compared False and passed.
    runner = _margin_runner(98.0)
    runner.cfg.margin_buffer_pct = bad_buffer
    assert runner._check_margin(_PB, _SIG, 0.01, False, dict(_ACCT)) \
        is False


@pytest.mark.parametrize("bad_shield", [NAN, -40.0, "40", True])
def test_mutated_margin_shield_never_disables_shield(bad_shield):
    # Layer: post-order free 30/100 = 30% < 40% shield refuses;
    # NaN shield compared False and passed.
    runner = _margin_runner(70.0)
    runner.cfg.margin_shield_pct = bad_shield
    assert runner._check_margin(_PB, _SIG, 0.01, True, dict(_ACCT)) \
        is False


def test_fabricated_free_margin_above_equity_refuses():
    runner = _margin_runner(2.0)
    acct = {"balance": 100.0, "equity": 100.0, "free_margin": 99999.0}
    assert runner._check_margin(_PB, _SIG, 0.01, False, acct) is False


@pytest.mark.parametrize("acct", [
    {"equity": 10 ** 400, "free_margin": 100.0},
    {"equity": "100", "free_margin": 100.0},
    {"equity": 100.0, "free_margin": True},
    {"equity": -5.0, "free_margin": 100.0},
    None, "junk",
])
def test_junk_account_read_refuses_not_crashes(acct):
    runner = _margin_runner(2.0)
    assert runner._check_margin(_PB, _SIG, 0.01, False, acct) is False


@pytest.mark.parametrize("lots", [NAN, INF, 0, -0.01, "0.01", True,
                                  10 ** 400])
def test_junk_lots_refuse_margin_not_crash(lots):
    runner = _margin_runner(2.0)
    assert runner._check_margin(_PB, _SIG, lots, False, dict(_ACCT)) \
        is False


def test_margin_legit_still_passes():
    runner = _margin_runner(2.0)
    assert runner._check_margin(_PB, _SIG, 0.01, False, dict(_ACCT)) \
        is True
    runner = _margin_runner(50.0)
    assert runner._check_margin(_PB, _SIG, 0.01, False,
                                {**_ACCT, "free_margin": 10.0}) is False


# --------------------------------------------------------------- min-lot
def test_minlot_fabricated_free_margin_skips():
    d = evaluate_min_lot(sl_distance=10.0, target_risk=1.0, equity=12.0,
                         free_margin=99999.0, margin_required=2.0)
    assert d["decision"] == "skip" and d["lots"] == 0.0


def test_minlot_legit_margin_still_accepts():
    d = evaluate_min_lot(sl_distance=10.0, target_risk=1.0, equity=100.0,
                         free_margin=90.0, margin_required=2.0)
    assert d["decision"] == "accept"


# ---------------------------------------------------------- exness margin
def test_margin_required_overflow_is_unaffordable_finite():
    m = margin_required(1e308, lot_oz=1e308, leverage=2000.0)
    assert math.isfinite(m) and m >= 1e17


def test_margin_required_absurd_leverage_never_zeroes_margin():
    # Finite leverage 1e308 read as margin ~$0 (skipped); the feed
    # caps account leverage at 100000 — margin never below that.
    m = margin_required(4000.0, lot_oz=1.0, leverage=1e308)
    assert m >= 4000.0 / 100000.0
    assert margin_required(4000.0, 1.0, 2000.0) == pytest.approx(2.0)
    # Established: explicit unlimited leverage is $0 margin.
    assert margin_required(4000.0, 1.0, INF) == 0.0


# ------------------------------------------------------------- callbacks
class _StrictFakeExecutor:
    """Strict fake broker: records orders, enforces volume shape."""

    def __init__(self, balance=10000.0):
        self.balance = balance
        self.orders = []

    def account_state(self):
        return NS(balance=self.balance, equity=self.balance,
                  free_margin=self.balance, currency="USD")

    def open_risk(self, spec):
        return 0.0, 0

    def positions(self):
        return []

    def place_order(self, request):
        vol = request.volume
        assert isinstance(vol, float) and math.isfinite(vol)
        assert SPEC.volume_min <= vol <= SPEC.volume_max, vol
        steps = vol / SPEC.volume_step
        assert abs(steps - round(steps)) < 1e-6, vol
        assert request.stop_loss < request.entry_ref
        self.orders.append(request)
        return NS(ok=True, ticket=4242, message="")


def _handler(tmp_path, *, fixed_lots=None, risk_pct=0.01):
    from goldenswing.execution.callbacks import ExecutionCallbackHandler
    from goldenswing.execution.learning import TradeJournal
    from goldenswing.execution.risk import RiskConfig, RiskGuards
    fake = _StrictFakeExecutor()
    guards = RiskGuards(
        tmp_path / "risk.json",
        RiskConfig(max_drawdown_pct=0.0, max_consecutive_losses=0,
                   max_positions=3, max_total_risk_pct=0.0,
                   require_stops=True),
        kill_switch_path=tmp_path / "KILL")
    handler = ExecutionCallbackHandler(
        executor=fake, paper_executor=fake, guards=guards, spec=SPEC,
        journal=TradeJournal(tmp_path / "journal.jsonl"),
        risk_pct=risk_pct, fixed_lots=fixed_lots)
    return handler, fake


def _alert(**kw):
    base = {"alert_id": "a1", "kind": "continuation",
            "instrument": "XAUUSD", "mode": "live", "direction": 1,
            "direction_label": "LONG", "entry_ref": 4000.0,
            "invalidation": 3990.0, "targets": [4020.0], "atr": 5.0,
            "score": 80.0, "bar_index": 7, "factors": []}
    base.update(kw)
    return NS(**base)


def test_callback_qualified_candidate_strict_fake_order(tmp_path):
    from goldenswing.alerts.callbacks import AlertAction
    handler, fake = _handler(tmp_path)
    text = handler.handle(AlertAction.EXECUTE, _alert())
    assert len(fake.orders) == 1
    # $10000 x 1% / ($10 stop x 100) = 0.10 lots, risk <= budget.
    assert fake.orders[0].volume == pytest.approx(0.10)
    assert fake.orders[0].risk_money <= 100.0 + 1e-9
    assert "0.10 lots" in text


@pytest.mark.parametrize("mutated", [5, 0.5, NAN, INF, "0.01", True,
                                     10 ** 400])
def test_callback_mutated_risk_pct_refuses_no_order(tmp_path, mutated):
    from goldenswing.alerts.callbacks import AlertAction
    handler, fake = _handler(tmp_path)
    handler.risk_pct = mutated
    text = handler.handle(AlertAction.EXECUTE, _alert())
    assert fake.orders == [] and "refused" in text


@pytest.mark.parametrize("mutated", [1000.0, INF, NAN, "0.01", True, -1])
def test_callback_mutated_fixed_lots_never_oversizes_paper(tmp_path,
                                                           mutated):
    from goldenswing.alerts.callbacks import AlertAction
    handler, fake = _handler(tmp_path, fixed_lots=0.01)
    handler.fixed_lots = mutated
    handler.handle(AlertAction.PAPER, _alert())
    for order in fake.orders:  # capped at broker max or refused
        assert order.volume <= SPEC.volume_max


def test_callback_subtick_alert_refused_no_order(tmp_path):
    from goldenswing.alerts.callbacks import AlertAction
    handler, fake = _handler(tmp_path)
    text = handler.handle(AlertAction.EXECUTE,
                          _alert(invalidation=3999.999))
    assert fake.orders == [] and "refused" in text


# -------------------------------------------------- composed rehearsal
def test_composed_kelly_sizing_strict_order_shape():
    # Qualified candidate -> Kelly fraction -> Decimal sizing ->
    # strict fake order shape (step/min/max, margin, risk budget).
    ev = kelly_fraction(
        [{"r_net": r} for r in ([2.0] * 15 + [-1.0] * 10)], cap=0.02)
    equity, entry, stop = 5000.0, 4000.0, 3992.0
    result = size_for_risk(equity * ev["fraction"], entry - stop, SPEC)
    assert result.ok and not result.min_override
    lots = float(result.lots)
    assert SPEC.volume_min <= lots <= SPEC.volume_max
    assert abs(lots / SPEC.volume_step
               - round(lots / SPEC.volume_step)) < 1e-9
    assert float(result.realized_risk) <= equity * ev["fraction"] + 1e-9
    margin = margin_required(entry, lot_oz=lots * 100.0, leverage=2000.0)
    assert 0 < margin < equity
    # Same candidate with a sub-tick stop never reaches the order.
    bad = size_for_risk(equity * ev["fraction"], 0.001, SPEC)
    assert not bad.ok and bad.lots is None
