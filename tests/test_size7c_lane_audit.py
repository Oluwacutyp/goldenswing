"""Sizing round7 slice C: runner/stacking/tick/paper sizing.

Fail-closed contract: respelled/forged identities and modes never
mint a second exposure or a risk mode, guards judge one snapshot
(TOCTOU mutation refuses), tier/partial/paper volumes stay on the
broker grid exactly once, and min-lot size stays bounded by caps.
"""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.paper import PaperExecutor
from goldenswing.execution.tick_manager import TickAction, TickConfig, TickManager
from goldenswing.live.stacking import child_entry_id, evaluate_layer_add

NAN = float("nan")
INF = float("inf")
PB = NS(name="pb")
SIG = NS(entry_ref=100.0, direction=1)
ACCT = {"balance": 10000.0, "equity": 10000.0,
        "free_margin": 9000.0}


def req(**kw):
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
         "stop_loss": 95.0, "entry_ref": 100.0, "targets": [110.0],
         "atr": 2.0, "alert_id": "a1", "bar_index": 0}
    d.update(kw)
    return OrderRequest(**d)


def guard_runner():
    r = object.__new__(MT5Runner)
    r.cfg = NS(symbol="XAUUSD", risk_pct=0.02,
               margin_buffer_pct=5.0, margin_shield_pct=40.0)
    r.notes = []
    r.journal = NS(log_note=r.notes.append)
    spec = NS(volume_step=0.01, volume_min=0.01, volume_max=50.0,
              money_for_move=lambda dist, lots: dist * lots * 100.0)
    r.executor = NS(symbol_spec=lambda s: spec)
    r.guards = NS(check_new_trade=lambda **kw: NS(
        allowed=True, reason=""), _state={}, halted=False)
    r._open_risk_state = lambda spec: (0.0, 0)
    r._open_slot_count = lambda: 0
    r._record_blocked = lambda *a: r.notes.append(a[0])
    r._alignment = NS(golden_swing=False)
    r.feed = NS(order_margin=lambda **kw: 10.0)
    return r


# --------------------------------------------------------- sizing mode
class _EvilStr(str):
    def __str__(self):
        return "risk"


class _EvilObj:
    def __str__(self):
        return "risk"

    def __bool__(self):
        return True


@pytest.mark.parametrize("raw,expected", [
    ("risk", "risk"), (" Risk ", "risk"), ("legacy", "legacy"),
    ("LEGACY\u200b", "legacy"),
    (_EvilStr("legacy"), "invalid"),   # stored legacy, claims risk
    (_EvilObj(), "invalid"),           # __str__ claims risk
    ("r\u0456sk", "invalid"),          # homoglyph is not risk
    (b"risk", "invalid"), (True, "invalid"), (None, "invalid"),
    ("", "invalid"), ("fixed", "invalid"),
])
def test_sizing_mode_never_minted_by_respelling(raw, expected):
    r = guard_runner()
    r.cfg = NS(sizing_mode=raw)
    assert r._sizing_mode() == expected


# ------------------------------------------------------- manifest kelly
def test_manifest_kelly_junk_path_and_forged_fraction(tmp_path):
    r = guard_runner()
    r.cfg = NS(journal_path=123, risk_pct=0.02)
    r._dynamic_risk_fraction = lambda: (0.01, {"fraction": 0.01})
    frac, ev = r._manifest_kelly_fraction()   # must not crash
    assert frac == pytest.approx(0.01)
    # Forged/duplicate-row fraction past the account cap reads as
    # the bounded cold start, named — never the forged number.
    r.cfg = NS(journal_path=str(tmp_path / "j.jsonl"),
               risk_pct=0.02)
    for forged in (0.25, NAN, INF, -0.5, "0.02", True):
        r._dynamic_risk_fraction = lambda f=forged: (
            f, {"fraction": f})
        frac, ev = r._manifest_kelly_fraction()
        assert 0 < frac <= 0.01, forged
        assert ev["fraction"] == pytest.approx(frac)
    # Honest fraction inside the cap stands.
    r._dynamic_risk_fraction = lambda: (0.015, {"fraction": 0.015})
    assert r._manifest_kelly_fraction()[0] == pytest.approx(0.015)


# ------------------------------------------------------------- guards
def test_risk_guards_honest_and_min_lot_bounded_by_caps():
    r = guard_runner()
    assert r._check_risk_guards(PB, SIG, 0.01, 95.0,
                                dict(ACCT)) is True
    # Min-lot override trades, but the guard cap still binds: a
    # guard refusal on the min lot is a refusal, not an override.
    r.guards = NS(check_new_trade=lambda **kw: NS(
        allowed=False, reason="daily room"), _state={},
        halted=False)
    assert r._check_risk_guards(PB, SIG, 0.01, 95.0,
                                dict(ACCT)) is False


@pytest.mark.parametrize("stop,sig", [
    (100.0, SIG),                       # entry == stop: zero risk
    (100.0001, SIG),                    # epsilon / wrong side
    (105.0, SIG),                       # long stop above entry
    (10.0, SIG),                        # stop 90% away: corrupt
    (95.0, NS(entry_ref=100.0, direction=True)),
    (95.0, NS(entry_ref=100.0, direction="1")),
    (95.0, NS(entry_ref=100.0)),        # direction absent
])
def test_risk_guards_degenerate_geometry_refuses(stop, sig):
    r = guard_runner()
    assert r._check_risk_guards(PB, sig, 0.05, stop,
                                dict(ACCT)) is False
    assert any("risk_guard" in n for n in r.notes)


@pytest.mark.parametrize("state,count", [
    ((NAN, 0), 0), ((-1e9, 0), 0), (("0", 0), 0),
    ((0.0, -1), 0), ((0.0, True), 0), ((0.0, 0.5), 0),
    ((0.0, 0), -1), ((0.0, 0), "0"), ((0.0, 0), NAN),
    (None, 0), ((0.0,), 0),
])
def test_risk_guards_lying_open_book_refuses(state, count):
    # A negative/NaN open-risk read minted headroom inside the
    # guard's room arithmetic; the seam validates its own inputs.
    r = guard_runner()
    r._open_risk_state = lambda spec: state
    r._open_slot_count = lambda: count
    assert r._check_risk_guards(PB, SIG, 0.05, 95.0,
                                dict(ACCT)) is False


def test_risk_guards_zero_risk_money_refuses():
    r = guard_runner()
    r.executor = NS(symbol_spec=lambda s: NS(
        money_for_move=lambda dist, lots: 0.0))
    assert r._check_risk_guards(PB, SIG, 0.05, 95.0,
                                dict(ACCT)) is False


def test_guards_toctou_snapshot_mutation_refuses():
    # Equity collapses inside check_new_trade: the allowed
    # decision judged a snapshot that no longer exists.
    acct = dict(ACCT)
    r = guard_runner()

    def mutating_guard(**kw):
        acct["equity"] = 10.0
        acct["balance"] = 10.0
        return NS(allowed=True, reason="")

    r.guards = NS(check_new_trade=mutating_guard, _state={},
                  halted=False)
    assert r._check_risk_guards(PB, SIG, 0.05, 95.0, acct) is False
    assert any("risk_guard" in n for n in r.notes)
    # Free margin collapses inside order_margin.
    acct = dict(ACCT)
    r = guard_runner()

    def mutating_margin(**kw):
        acct["free_margin"] = 0.0
        return 10.0

    r.feed = NS(order_margin=mutating_margin)
    assert r._check_margin(PB, SIG, 0.05, False, acct) is False
    assert any("margin" in n for n in r.notes)


@pytest.mark.parametrize("is_layer,margin_req", [
    (0, 10.0), ("false", 10.0), (None, 10.0),   # junk layer flag
    (False, 5e-324), (False, 1e-9),             # denormal margin
    (False, Decimal(10)),                     # non-float shape
])
def test_margin_junk_flag_or_denormal_refuses(is_layer, margin_req):
    r = guard_runner()
    r.feed = NS(order_margin=lambda **kw: margin_req)
    assert r._check_margin(PB, SIG, 0.05, is_layer,
                           dict(ACCT)) is False


def test_margin_honest_layer_shield_still_binds():
    r = guard_runner()
    assert r._check_margin(PB, SIG, 0.05, False,
                           dict(ACCT)) is True
    tight = {"balance": 10000.0, "equity": 10000.0,
             "free_margin": 100.0}
    assert r._check_margin(PB, SIG, 0.05, True, tight) is False


# ------------------------------------------------------------ stacking
def stack_base(**over):
    d = {"parent_setup_id": "p1", "mode": "pyramid",
         "trigger_id": "t1", "trigger_direction": 1,
         "parent_direction": 1, "parent_open": True,
         "parent_thesis_valid": True, "trigger_fresh": True,
         "trigger_independent": True,
         "trigger_already_used": False,
         "parent_unrealized_r": 1.0, "active_layers": 1,
         "max_layers": 3, "risk_budget_money": 100.0,
         "existing_worst_case_risk_money": 50.0,
         "proposed_worst_case_risk_money": 50.0,
         "broker_stop_verified": True}
    d.update(over)
    return d


def test_stacking_honest_layer_eligible_exactly_once_identity():
    out = evaluate_layer_add(**stack_base())
    assert out["eligible"] is True
    # Decimal budget is honest dress (the pool budget IS a
    # Decimal; order6c/7c stored-value read) — eligible at
    # its stored value, never refused for its type.
    out = evaluate_layer_add(
        **stack_base(risk_budget_money=Decimal(100)))
    assert out["eligible"] is True
    # Respelled parent/trigger is the SAME child identity, so a
    # replay under a costume dedups instead of minting a layer.
    assert child_entry_id("P-1", "pyramid", "Trig_1") == \
        child_entry_id("p_1", "pyramid", "trig-1")
    assert child_entry_id("p 1", "pyramid", "t\u200b1") == \
        child_entry_id("p-1", "pyramid", "t1")
    assert child_entry_id("\uff50-1", "pyramid", "t1") == \
        child_entry_id("p-1", "pyramid", "t1")


@pytest.mark.parametrize("over", [
    {"trigger_id": "p1"},                       # trigger == parent
    {"trigger_id": "P\u200b1"},                   # respelled parent
    {"proposed_worst_case_risk_money": 5e-324},  # denormal risk
    {"existing_worst_case_risk_money": 0.0},     # parent risk gone
    {"risk_budget_money": 1e15,
     "existing_worst_case_risk_money": 0.0,
     "proposed_worst_case_risk_money": 1e14},    # forged budget
    {"parent_unrealized_r": 1e308},              # forged excursion
    {"risk_budget_money": Decimal("NaN")},  # non-finite budget
    {"proposed_worst_case_risk_money": 50.01},   # past budget
])
def test_stacking_degenerate_refuses_named(over):
    out = evaluate_layer_add(**stack_base(**over))
    assert out["eligible"] is False
    assert out["reason_code"].startswith("stack.")


# ---------------------------------------------------------------- tick
def tick_pos(volume=0.10, cfg=None):
    tm = TickManager(ExitConfig(partial_frac=0.5),
                     cfg or TickConfig())
    pos = tm.open(ticket=1, request=req(volume=volume),
                  fill_price=100.0, entry_bar=0)
    return tm, pos


def test_tier_decimal_and_duplicate_rows():
    # Decimal fractions are honest schedule shapes; an exact
    # duplicate row must not bank the runner leg at tier 1.
    cfg = TickConfig(partial_tiers=(
        (Decimal(1), Decimal("0.5")), (1.0, 0.5), (2.0, 0.25)))
    assert cfg.partial_tiers == ((1.0, 0.5), (2.0, 0.25))


def test_corrupt_declared_tiers_never_fall_back_to_legacy():
    # A respelled tier fraction dropped the schedule and the
    # legacy 50% pool partial banked MORE than the declared 10%.
    tm, pos = tick_pos(0.03)
    object.__setattr__(tm.tick_cfg, "partial_tiers",
                       ((1.0, "0.10"),))
    acts = [a for a in tm.on_tick(1, 111.0) if a.kind == "partial"]
    assert acts == []
    assert pos.volume == pytest.approx(0.03)


@pytest.mark.parametrize("volume", [0.015, 5e-324, 0.001, 0.1000000005])
def test_tick_apply_off_grid_partial_never_banks(volume):
    tm, pos = tick_pos(0.10)
    tm.apply(1, TickAction("partial", level=105.0, volume=volume,
                           reason="partial_tier_1"))
    assert pos.volume == pytest.approx(0.10)
    assert pos.tiers_done == 0
    assert not pos.partial_done


def test_tick_apply_on_grid_partial_banks_once():
    tm, pos = tick_pos(0.10)
    act = TickAction("partial", level=105.0, volume=0.05,
                     reason="partial_tier_1")
    tm.apply(1, act)
    tm.apply(1, act)                    # replay: no second bank
    assert pos.volume == pytest.approx(0.05)
    assert pos.tiers_done == 1


# --------------------------------------------------------------- paper
@pytest.mark.parametrize("volume", [0.015, 0.001, 50.01, 0.0])
def test_paper_off_grid_or_outside_spec_refuses(volume):
    p = PaperExecutor(balance=10000.0)
    res = p.place_order(req(volume=volume, alert_id="x"))
    assert not res.ok
    assert res.reason_code == "order.invalid_volume"


@pytest.mark.parametrize("first,second", [
    ("a-1", "a_1"), ("a 1", "a-1"), ("a1.0", "a1"),
    ("", ""),                            # empty identity, same shape
])
def test_paper_respelled_candidate_never_doubles(first, second):
    p = PaperExecutor(balance=10000.0)
    assert p.place_order(req(alert_id=first)).ok
    dup = p.place_order(req(alert_id=second))
    assert not dup.ok
    assert dup.reason_code == "order.duplicate_candidate"
    # A genuinely distinct candidate still queues.
    assert p.place_order(req(alert_id="other-9")).ok


def test_paper_empty_alert_duplicate_after_fill_refuses():
    p = PaperExecutor(balance=10000.0)
    assert p.place_order(req(alert_id="")).ok
    p.advance({"index": 1, "open": 100.0, "high": 101.0,
               "low": 99.0, "close": 100.0})
    assert len(p.positions()) == 1
    assert not p.place_order(req(alert_id="")).ok
    assert len(p.positions()) == 1


def test_paper_partial_close_off_grid_refuses():
    p = PaperExecutor(balance=10000.0)
    assert p.place_order(req()).ok
    p.advance({"index": 1, "open": 100.0, "high": 101.0,
               "low": 99.0, "close": 100.0})
    tkt = p.positions()[0].ticket
    res = p.close_position(tkt, volume=0.015)
    assert not res.ok
    assert p.close_position(tkt, volume=0.05).ok


def test_composed_honest_sized_guarded_forged_twin_refused():
    # Honest candidate: stacking eligible, guards + margin pass,
    # paper queues exactly one exposure.
    assert evaluate_layer_add(**stack_base())["eligible"] is True
    r = guard_runner()
    assert r._check_risk_guards(PB, SIG, 0.05, 95.0,
                                dict(ACCT)) is True
    assert r._check_margin(PB, SIG, 0.05, True,
                           dict(ACCT)) is True
    p = PaperExecutor(balance=10000.0)
    assert p.place_order(req(alert_id="cand-1")).ok
    # Forged twin: respelled identity + off-grid volume + a
    # sizing mode claimed by a lying string — all refused, and
    # the book still holds exactly the one honest exposure.
    assert not p.place_order(
        req(alert_id="cand_1", volume=0.015)).ok
    r.cfg = NS(sizing_mode=_EvilStr("legacy"))
    assert r._sizing_mode() != "risk"
    p.advance({"index": 1, "open": 100.0, "high": 101.0,
               "low": 99.0, "close": 100.0})
    assert len(p.positions()) == 1
    assert p.positions()[0].volume == pytest.approx(0.10)
