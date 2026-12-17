"""Exec round7 slice C audit: manager/runner/paper/gates.

Fresh angles beyond round6: lying subclasses (stored vs claimed),
homoglyph/zero-width/fullwidth/combining respellings, TOCTOU
snapshot divergence, aliasing, containers raising mid-iteration,
epsilon/denormal geometry, duplicate/respelled state keys,
partial conservation, margin reservation, blown accounts,
unknown event kinds.  Probes were red on base 9497b17.
"""
import math
from datetime import datetime, timezone

from goldenswing.backtest.harness import ExitConfig
from goldenswing.execution.entry_gates import (
    EntryGate,
    EntryGateConfig,
    _identity_key,
    session_multiplier,
    signal_fingerprint,
)
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.exness_paper import (
    ExnessPaperExecutor,
    stop_out_price,
)
from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.manager import (
    ExitEvent,
    ExitStepper,
    _clean_targets,
    _direction,
    _fin,
)
from goldenswing.execution.paper import PaperExecutor, _parse_ticket_key
from goldenswing.execution.runner import (
    _dispatch_ok,
    _name_set,
    _norm_word,
)
from goldenswing.execution.startup_gate import (
    GateVerdict,
    _norm_token,
    _scan_journal_tail,
)
from goldenswing.execution.tick_manager import (
    TickAction,
    TickConfig,
    TickManager,
    _clean_tiers,
    _flag,
    _pb,
    layer_identity,
)

NAN = float("nan")


def req(**kw):
    base = {"symbol": "XAUUSD", "direction": 1, "volume": 0.10,
            "stop_loss": 95.0, "entry_ref": 100.0, "targets": [110.0],
            "atr": 2.0, "bar_index": 0}
    base.update(kw)
    return OrderRequest(**base)


def bar(idx, o, h, l, c):
    return {"index": idx, "open": o, "high": h, "low": l, "close": c}


class LyingFloat(float):
    def __float__(self):
        return self.claim


class LyingInt(int):
    def __float__(self):
        return self.claim

    def __index__(self):
        return int(self.claim)


def lying_float(stored, claim):
    v = LyingFloat(stored)
    v.claim = claim
    return v


# ---------------------------------------------------------------- manager
def test_fin_and_direction_read_stored_value():
    assert _fin(lying_float(100.0, 5.0)) == 100.0
    d = LyingInt(2)
    d.claim = 1.0
    assert _direction(d) is None
    assert _fin(5e-324) == 5e-324  # denormal is a real stored value


def test_incoherent_small_risk_mints_no_r_rules():
    st = ExitStepper(ExitConfig(partial_frac=0.5))
    pos = st.open(ticket=1, request=req(), fill_price=100.0,
                  entry_bar=0)
    pos.risk_price = 0.02  # true stop distance is 5
    events = st.step(pos, bar(1, 100, 101, 99, 100.5), 1)
    assert events == [] and pos.best_r == 0.0
    assert pos.trail_level is None
    # Protective stop still governs on the incoherent basis.
    events = st.step(pos, bar(2, 99, 100, 94, 96), 2)
    assert [e.kind for e in events] == ["close"]
    assert events[0].reason == "stop"


def test_clean_targets_hostile_container_no_raise():
    class EvilList(list):
        def __iter__(self):
            yield 110.0
            raise RuntimeError("boom")

    assert _clean_targets(EvilList([110.0, 120.0])) == (110.0, 120.0)


def test_apply_respelled_kind_never_dispatches():
    st = ExitStepper(ExitConfig(partial_frac=0.5))
    pos = st.open(ticket=1, request=req(), fill_price=100.0,
                  entry_bar=0)
    for kind in ("pаrtial", "partial\u2060", "PARTIAL", "ｃlose"):
        st.apply(pos, ExitEvent(kind, "partial", 0.05, 110.0))
    assert pos.volume == 0.10 and not pos.closed


# ------------------------------------------------------------------ paper
def filled_paper():
    ex = PaperExecutor()
    assert ex.place_order(req()).ok
    ex.advance(bar(1, 100, 101, 99, 100))
    return ex, next(iter(ex._tracked.values()))


def test_paper_partial_replay_never_double_banks():
    ex, pos = filled_paper()
    bal = ex._balance
    ev = ExitEvent("partial", "partial", 0.05, 110.0)
    ex._price_event(pos, ev, bar(2, 100, 111, 99, 110), [])
    ex._price_event(pos, ev, bar(3, 100, 111, 99, 110), [])
    ex._price_event(pos, ExitEvent("partial", "partial", 0.05, 110.0),
                    bar(4, 100, 111, 99, 110), [])
    assert pos.volume == 0.05
    assert ex._balance - bal < 60  # one 0.05 leg, not three


def test_paper_forged_partial_level_beyond_bar_refused():
    ex, pos = filled_paper()
    bal = ex._balance
    ex._price_event(pos, ExitEvent("partial", "partial", 0.05, 149.0),
                    bar(2, 100, 111, 99, 110), [])
    assert ex._balance == bal and pos.volume == 0.10


def test_paper_unknown_close_reason_never_dispatches():
    ex, pos = filled_paper()
    ex._price_event(pos, ExitEvent("close", "stоp", 0.10, 95.0),
                    bar(2, 99, 100, 94, 96), [])
    assert len(ex.positions()) == 1 and ex.closed == []


def test_paper_duplicate_alert_respellings_one_exposure():
    ex = PaperExecutor()
    assert ex.place_order(req(alert_id="abc-1")).ok
    for alias in ("abc-1\u200b", " abc-1 ", "ABC-1", "ａｂｃ-1",
                  "a\u2060bc-1", "аbc-1"):
        assert ex.place_order(req(alert_id=alias)).ok is False
    assert len(ex._pending_orders) == 1


def test_paper_request_snapshot_books_validated_shape():
    class EvilReq(OrderRequest):
        @property
        def volume(self):
            return 0.01

    r = object.__new__(EvilReq)
    r.__dict__.update(
        symbol="XAUUSD", direction=1, volume=100.0, stop_loss=95.0,
        entry_ref=100.0, targets=[110.0], atr=2.0, take_profit=None,
        risk_money=0.0, alert_id="", bar_index=0, magic=0, comment="",
        order_kind="market", order_price=0.0, is_scalp=False)
    ex = PaperExecutor()
    assert ex.place_order(r).ok
    assert ex._pending_orders[0][1].volume == 0.01


def test_paper_fill_refused_on_blown_or_nan_book():
    for bal in (-5.0, 0.0, NAN):
        ex = PaperExecutor()
        assert ex.place_order(req()).ok
        ex._balance = bal
        events = ex.advance(bar(1, 100, 101, 99, 100))
        assert [e["kind"] for e in events] == ["fill_refused"]
        assert ex.positions() == []


def test_paper_account_state_volume_capped_at_book():
    ex, pos = filled_paper()
    pos.volume = 1000.0
    ex._last_close["XAUUSD"] = 110.0
    assert ex.account_state().equity < 20_000


def test_ticket_key_ascii_digits_only():
    assert _parse_ticket_key("²") is None
    assert _parse_ticket_key("１") is None
    assert _parse_ticket_key("01") == 1
    assert _parse_ticket_key("1") == 1


def test_paper_import_hostile_containers_and_dup_alerts():
    class EvilDict(dict):
        def items(self):
            yield ("1", {})
            raise RuntimeError("boom")

    ex = PaperExecutor()
    ex.import_state({"balance": 10000, "tracked": EvilDict(),
                     "meta": {}, "pending_orders": [],
                     "pending_closes": [], "last_close": {}})
    assert ex._tracked == {}
    pending = [[1, {"symbol": "XAUUSD", "direction": 1, "volume": 0.1,
                    "stop_loss": 95, "entry_ref": 100, "targets": [110],
                    "atr": 2, "bar_index": 0, "alert_id": "abc"}],
               [2, {"symbol": "XAUUSD", "direction": 1, "volume": 0.1,
                    "stop_loss": 95, "entry_ref": 100, "targets": [110],
                    "atr": 2, "bar_index": 0, "alert_id": "ABC\u200b"}]]
    ex.import_state({"balance": 10000, "next_ticket": 10, "tracked": {},
                     "meta": {}, "pending_orders": pending,
                     "pending_closes": [], "last_close": {}})
    assert len(ex._pending_orders) == 1


# ----------------------------------------------------------------- exness
def test_stop_out_price_reads_stored_balance():
    assert stop_out_price(100, 1, lying_float(0.0, 1e6)) <= 100.0


def test_exness_margin_judges_stored_volume_and_entry():
    ex = ExnessPaperExecutor(balance=12.0)
    # Stored entry_ref is huge; claimed is tame.  Margin must be
    # judged on the stored scale, never the claim.
    r = req(volume=0.01, stop_loss=3695.0,
            entry_ref=lying_float(370000.0, 3700.0),
            targets=[3800.0], atr=10.0)
    assert ex.place_order(r).ok is False
    assert ex.margin_for(3700.0, lying_float(100.0, 0.01)) > 1000


# ------------------------------------------------------------- tick manager
def ticked(**cfg_kw):
    tm = TickManager(ExitConfig(partial_frac=0.5),
                     TickConfig(partial_tiers=(), **cfg_kw))
    pos = tm.open(ticket=1, request=req(), fill_price=100.0,
                  entry_bar=0)
    return tm, pos


def test_tick_identity_respellings_canonical():
    assert _pb("hot_scalp") == _pb("hоt-scalp") == _pb("ｈｏｔ＿ｓｃａｌｐ")
    assert layer_identity("abc-1") == layer_identity("аbc-1")
    assert _flag("fаlse") is False
    assert _flag("false\u2060") is False
    assert _flag("ｔｒｕｅ") is True


def test_clean_tiers_hostile_and_epsilon():
    def gen():
        yield (1, 0.5)
        raise RuntimeError("boom")

    assert _clean_tiers(gen()) == ()
    assert _clean_tiers([(1e-9, 0.5), (1e308, 0.5), (1.0, 0.5)]) == (
        (1.0, 0.5),)


def test_tick_incoherent_risk_no_trail_but_stop_nets():
    tm, pos = ticked()
    pos.risk_price = 0.02
    assert tm.on_tick(1, 100.5) == []
    assert pos.best_r == 0.0
    actions = tm.on_tick(1, 94.0)
    assert [a.kind for a in actions] == ["stop_hit"]


def test_tick_apply_modify_junk_reason_refused():
    tm, _pos = ticked()
    tm.apply(1, TickAction("modify_sl", level=140.0, reason="junk"))
    assert tm._states[1].broker_sl < 100.0
    assert tm.on_tick(1, 100.0) == []


def test_tick_apply_tier_suffix_ascii_only():
    tm = TickManager(ExitConfig(partial_frac=0.5),
                     TickConfig(partial_tiers=((1, 0.5),)))
    pos = tm.open(ticket=1, request=req(), fill_price=100.0,
                  entry_bar=0)
    tm.apply(1, TickAction("partial", level=110.0, volume=0.05,
                           reason="partial_tier_²"))
    tm.apply(1, TickAction("partial", level=110.0, volume=0.05,
                           reason="partial_tier_１"))
    assert pos.volume == 0.10 and pos.tiers_done == 0


def test_bank_leg_money_beyond_geometry_is_unknown():
    tm, pos = ticked()
    assert tm.bank_leg(1, volume=0.01, price=101.0, entry=100.0,
                       stop=95.0, pnl_money=1e12)
    assert pos.banked_pnl is None


def test_sl_failure_window_respelled_reason_same_window():
    tm, _pos = ticked()
    tm.note_sl_failure(1, "profit_lock", 105.0)
    tm.note_sl_failure(1, "profit_lock", 105.0)
    assert tm.note_sl_failure(1, "profit_lock\u2060", 105.0) is True
    assert tm.sl_blocked(1, "PROFIT_LOCK", 105.0) is True


def test_narrative_plan_deep_copied():
    tm, _pos = ticked()
    plan = {"breakeven_at_r": 1.0, "nested": {"x": 1}}
    assert tm.attach_narrative_plan(1, plan)
    plan["breakeven_at_r"] = 99.0
    plan["nested"]["x"] = 2
    assert tm._states[1].narrative_plan["breakeven_at_r"] == 1.0
    got = tm.narrative_plan(1)
    got["nested"]["x"] = 3
    assert tm._states[1].narrative_plan["nested"]["x"] == 1


# ------------------------------------------------------------------- gates
def test_entry_identity_respellings_one_identity():
    assert _identity_key("hot_scalp") == _identity_key("hоt-scalp")
    assert _identity_key("abc") == _identity_key("ABC")
    assert _identity_key("abc") == _identity_key("a\u2060bc")
    assert _identity_key("café") == _identity_key("cafe")
    assert signal_fingerprint("hot_scalp", 1, 100, 95) == \
        signal_fingerprint("hоt-scalp", 1, 100, 95)


def test_entry_cap_lying_config_reads_stored():
    cap = LyingInt(1)
    cap.claim = 0.0
    g = EntryGate(EntryGateConfig(max_daily_trades=cap),
                  clock=lambda: 1_700_000_000)
    assert g.cfg.max_daily_trades == 1


def test_entry_mutated_respelled_fingerprint_still_dedupes():
    g = EntryGate(EntryGateConfig(), clock=lambda: 1_700_000_000)
    g.record_open(1_700_000_000, "fp", trigger_key="t")
    g._fingerprints = {("fp\u2060", "t"): 1_700_000_000.0}
    ok, reason = g.check_new_entry(1_700_000_100, "fp",
                                   trigger_key="t")
    assert (ok, reason) == (False, "duplicate")


def test_entry_revalidation_respelled_trigger_no_lift():
    g = EntryGate(EntryGateConfig(loss_cooldown_sec=300),
                  clock=lambda: 1_700_000_000)
    g.record_close(1_700_000_000, False, setup_key="s1",
                   trigger_key="t1")
    ok, reason = g.check_new_entry(1_700_000_100, "fp",
                                   setup_key="s1",
                                   trigger_key="t1\u2060")
    assert (ok, reason) == (False, "cooldown")


def test_session_multiplier_reads_stored():
    table = {k: lying_float(0.7, 2.0) for k in
             ("asia", "london", "overlap", "newyork", "off",
              "unknown")}
    mult = session_multiplier(
        datetime(2026, 1, 5, 12, tzinfo=timezone.utc), table)
    assert mult == 0.7


def test_gate_verdict_mutation_never_reads_ready():
    v = GateVerdict(ready=False, headline="blocked",
                    block_reason="halt")
    v.ready = True
    assert v.ready is False
    v2 = GateVerdict(ready=True, headline="ok")
    v2.block_reason = "halt"
    assert v2.ready is False


def test_journal_scan_unknown_and_ticketless_close_bad(tmp_path):
    jp = tmp_path / "j.jsonl"
    jp.write_text(
        '{"type":"close","ticket_id":7}\n'
        '{"type":123,"ticket":8}\n'
        '{"type":"closed","ticket":9}\n'
        '{"type":"cl\u2060ose","ticket":10}\n'
        '{"type":"close"}\n'
        '{"type":"close","ticket":11}\n')
    scan = _scan_journal_tail(jp)
    assert scan.bad_lines == 5
    assert scan.closed_tickets == {11}
    assert _norm_token("cl\u2060ose") == "close"


# ------------------------------------------------------------------ runner
def test_runner_word_and_name_respellings():
    assert _norm_word("truе") == "true"
    assert _norm_word("true\u2060") == "true"
    assert _norm_word("fаlse") == "false"
    assert _name_set(["Hot_Scalp", "ｈｏｔ＿ｓｃａｌｐ",
                      "hot_scalp\u200b"]) == {"hot_scalp"}

    def gen():
        yield "hot_scalp"
        raise RuntimeError("boom")

    assert _name_set(gen()) == set()


def test_dispatch_ok_reads_stored_message():
    class Msg(str):
        def startswith(self, *a):
            return True

    class Res:
        handled = True
        message = Msg("⛔ refused")

    assert _dispatch_ok(Res()) is False


# ------------------------------------------------------- composed rehearsal
def test_composed_gates_exness_partial_close_conservation():
    """Friction + entry gate -> Exness margin queue -> fill ->
    partial -> close; banked + final == balance move, volume
    conserved, respelled re-fire refused throughout."""
    friction = assess_entry_friction(entry=3700.0, stop=3695.0,
                                     spread_price=0.24)
    assert not friction.refused
    gate = EntryGate(EntryGateConfig(max_daily_trades=2),
                     clock=lambda: 1_700_000_000)
    ok, _ = gate.check_new_entry(1_700_000_000, "fp1",
                                 trigger_key="t1")
    assert ok
    gate.record_open(1_700_000_000, "fp1", trigger_key="t1")
    ok, reason = gate.check_new_entry(1_700_000_010, "FP1\u2060",
                                      trigger_key="t1")
    assert (ok, reason) == (False, "duplicate")

    ex = ExnessPaperExecutor(balance=12.0)
    order = req(volume=0.01, stop_loss=3695.0, entry_ref=3700.0,
                targets=[3710.0], atr=2.0, alert_id="abc-1")
    assert ex.place_order(order).ok
    # Respelled duplicate alert never doubles exposure/margin.
    dup = req(volume=0.01, stop_loss=3695.0, entry_ref=3700.0,
              targets=[3710.0], atr=2.0, alert_id="ABC-1\u200b")
    assert ex.place_order(dup).ok is False
    events = ex.advance(bar(1, 3700, 3701, 3699, 3700))
    assert [e["kind"] for e in events] == ["fill"]
    assert len(ex.positions()) == 1
    assert ex.positions()[0].volume == 0.01
    events = ex.advance(bar(2, 3705, 3711, 3704, 3710))
    assert any(e["kind"] == "partial" for e in events)
    banked_vol = sum(e["volume"] for e in events
                     if e["kind"] == "partial")
    remaining = ex.positions()[0].volume
    assert banked_vol + remaining <= 0.01 + 1e-9
    bal_before_close = ex._balance
    events = ex.advance(bar(3, 3708, 3709, 3690, 3695))
    assert [e["kind"] for e in events] == ["close"]
    assert ex.positions() == []
    assert len(ex.closed) == 1
    assert math.isfinite(ex.closed[0].pnl_money)
    assert abs((ex._balance - 12.0)
               - ex.closed[0].pnl_money) < 1e-6
    assert bal_before_close != ex._balance
    gate.record_close(1_700_000_100, ex.closed[0].pnl_money > 0,
                      setup_key="fp1", trigger_key="t1")
