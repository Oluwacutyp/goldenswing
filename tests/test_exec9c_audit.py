"""Exec round9 slice C audit: command authority, manager/tick
degenerate reads, entry/friction gates, startup gate.

Failing-first on base 787891d: leet respellings minted fresh
identities / vanished journal closes, a mutated menu alias
retargeted a tap, foreign-scale ticks/bars at exactly half the
entry banked partials, respelled symbols/bar keys booked or
evaded the stop, and the startup gate PASSed a real account,
four open positions (max_positions=3), symbol/volume-less rows
and a position+pending ticket collision.
"""
import json
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.alerts.commands import is_owner_message
from goldenswing.execution.entry_gates import (
    EntryGate,
    EntryGateConfig,
    session_multiplier,
    signal_fingerprint,
)
from goldenswing.execution.executor import OrderRequest
from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.manager import ExitStepper
from goldenswing.execution.mt5_commands import (
    MENU_ALIASES,
    MENU_KEYBOARD,
    _config_text,
    _position_lines,
    _screen_state,
    mt5_router,
    parse_mt5_callback,
)
from goldenswing.execution.startup_gate import run_startup_gate
from goldenswing.execution.tick_manager import TickManager, _flag, _pb, layer_identity

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
MAGIC = 260101
MIRROR = 8858363750


def _req(**kw):
    base = {"symbol": "XAUUSD", "direction": -1, "volume": 0.01,
            "stop_loss": 3718.0, "entry_ref": 3700.0,
            "targets": [3671.5], "atr": 4.0}
    base.update(kw)
    return OrderRequest(**base)


# ---------------------------------------------------------- commands
def test_mirror_never_command_authority_however_respelled():
    for owner_chat, owner_user in (
            (MIRROR, None), (f"+{MIRROR}", None),
            (f"0{MIRROR}", None), (111, MIRROR),
            (111, f"+0{MIRROR}")):
        router = mt5_router(owner_chat_id=owner_chat,
                            owner_user_id=owner_user)
        upd = {"message": {
            "text": "/pause",
            "from": {"id": MIRROR, "is_bot": False},
            "chat": {"id": MIRROR, "type": "private"}}}
        assert is_owner_message(
            upd, router.owner_chat_id,
            router.owner_user_id) is False


def test_indirect_authorship_never_owner():
    for key, val in (("forward_origin", {"type": "user"}),
                     ("via_bot", {"id": 9, "is_bot": True}),
                     ("sender_chat", {"id": -100, "type": "channel"}),
                     ("author_signature", "owner"),
                     ("is_automatic_forward", True)):
        msg = {"text": "/pause",
               "from": {"id": 111, "is_bot": False},
               "chat": {"id": 111, "type": "private"}, key: val}
        assert is_owner_message({"message": msg}, 111, 111) is False
    assert parse_mt5_callback("mt5:p4use") is None
    assert parse_mt5_callback("mt5:pause") == ("pause", None)


def test_mutated_menu_alias_cannot_retarget_status_tap():
    MENU_ALIASES["📊 status"] = "/pause"
    try:
        router = mt5_router(owner_chat_id=111)
    finally:
        MENU_ALIASES["📊 status"] = "/status"
    assert router.aliases["📊 status"] == "/status"
    assert router.aliases["pause"] == "/pause"


def test_menu_keyboard_returned_by_copy():
    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    _desc, handler = MT5_COMMANDS["/start"]
    result = handler(NS(), [])
    result.reply_markup["keyboard"][0][0]["text"] = "⏸️ Pause"
    assert MENU_KEYBOARD["keyboard"][0][0]["text"] == "📊 Status"


def test_screen_state_degenerate_reads_never_crash_or_halt_dress():
    ctx = NS(mt5_control=NS(
        feed_truth=lambda: ["x"],
        account_vitals=lambda: ["x"],
        get_live_config=lambda: ["x"]),
        feed_status={"ok": True})
    assert _screen_state(ctx) == ("🟢", "LIVE")
    ctx2 = NS(mt5_control=NS(
        feed_truth=dict,
        account_vitals=lambda: {"ok": "false", "halted": "false"},
        get_live_config=lambda: {"paused": "false"}),
        feed_status={"ok": True})
    assert _screen_state(ctx2) == ("🟢", "LIVE")


def test_position_lines_degenerate_book_never_crashes():
    ctx = NS(live_positions="abc", journal=None, last_price=3700.0)
    lines = _position_lines(ctx)
    assert lines  # unknown/flat wording, never a crash
    ctx2 = NS(live_positions=[{"ticket": 1, "direction": True,
                               "entry_price": "3700", "sl": None,
                               "layers": "junk"}],
              journal=None, last_price=3700.0)
    lines2 = _position_lines(ctx2)
    assert "FLAT?" in lines2[0]
    assert "unknown" in lines2[0]


def test_config_text_degenerate_config_never_crashes_or_leaks():
    ctx = NS(mt5_control=NS(get_live_config=lambda: {
        "allow_live": True, "bot_token": "secret",
        "monthly_target": float("nan"), "paused": "false",
        "playbooks": "junk"}))
    text = _config_text(ctx)
    assert "allow_live" not in text
    assert "secret" not in text
    assert "nan" not in text.lower()


# ---------------------------------------------------------- manager
def test_stepper_respelled_symbol_is_degenerate():
    pos = ExitStepper().open(
        ticket=1, request=_req(symbol="ХАUUSD"),
        fill_price=3700.0, entry_bar=1)
    assert pos.closed is True
    assert pos.volume == 0.0


def test_stepper_respelled_bar_keys_still_net_the_stop():
    stepper = ExitStepper()
    pos = stepper.open(ticket=1, request=_req(),
                       fill_price=3700.0, entry_bar=1)
    events = stepper.step(
        pos, {"0pen": 3700.0, "h1gh": 3720.0,
              "l0w": 3690.0, "cl0se": 3719.0}, 2)
    assert [e.kind for e in events] == ["close"]
    assert events[0].reason == "stop"
    assert pos.closed is True


def test_stepper_exactly_half_entry_bar_banks_nothing():
    stepper = ExitStepper()
    pos = stepper.open(ticket=1, request=_req(),
                       fill_price=3700.0, entry_bar=1)
    events = stepper.step(
        pos, {"open": 3700.0, "high": 3701.0,
              "low": 1850.0, "close": 1850.0}, 2)
    assert events == []
    assert pos.best_r == 0.0
    assert pos.trail_level is None
    assert pos.partial_done is False


def test_stepper_exact_decimal_geometry_measures():
    pos = ExitStepper().open(
        ticket=1,
        request=_req(direction=Decimal(-1),
                     volume=Decimal("0.01"),
                     stop_loss=Decimal(3718)),
        fill_price=Decimal(3700), entry_bar=1)
    assert pos.closed is False
    assert pos.direction == -1
    assert pos.risk_price == pytest.approx(19.0)


def test_stepper_aliased_targets_copied_at_open():
    targets = [3671.5]
    pos = ExitStepper().open(
        ticket=1, request=_req(targets=targets),
        fill_price=3700.0, entry_bar=1)
    targets[0] = 100.0
    targets.append(50.0)
    assert pos.targets == (3671.5,)


# ---------------------------------------------------------- tick
def test_leet_flag_playbook_and_layer_identity_fold():
    assert _flag("fa1se") is False
    assert _flag("0ff") is False
    assert _flag("tru3", default=False) is True
    assert _pb("h0t_scalp") == _pb("hot_scalp")
    assert layer_identity("tr1gger-1") == layer_identity("trigger-1")


def test_tick_exactly_half_entry_foreign_scale_refused():
    tm = TickManager()
    pos = tm.open(ticket=1, request=_req(), fill_price=3700.0,
                  entry_bar=1, broker_sl=3719.0, now=1_700_000_000.0)
    assert tm.on_tick(1, 1850.0, now=1_700_000_060.0) == []
    assert pos.best_r == 0.0
    # Adverse foreign scale still nets through the broker stop.
    acts = tm.on_tick(1, 3719.0, now=1_700_000_120.0)
    assert [a.kind for a in acts] == ["stop_hit"]


def test_tick_respelled_symbol_never_books_or_adopts():
    tm = TickManager()
    pos = tm.open(ticket=1, request=_req(symbol="ХАUUSD"),
                  fill_price=3700.0, entry_bar=1, broker_sl=3719.0,
                  now=1_700_000_000.0)
    assert tm.tickets() == []
    assert pos.closed is True
    with pytest.raises(ValueError):
        tm.adopt(ticket=2, symbol="ХАUUSD", direction=-1,
                 volume=0.01, entry_price=3700.0, sl=3718.0)
    assert tm.tickets() == []


def test_tick_request_playbook_survives_snapshot():
    tm = TickManager()
    req = _req()
    req.playbook = "hot_scalp"
    tm.open(ticket=1, request=req, fill_price=3700.0, entry_bar=1,
            broker_sl=3719.0, now=1_700_000_000.0)
    assert tm.layers(1)[0].playbook == "hot_scalp"


def test_tick_duplicate_ticket_collision_keeps_live_state():
    tm = TickManager()
    first = tm.open(ticket=1, request=_req(), fill_price=3700.0,
                    entry_bar=1, broker_sl=3719.0,
                    now=1_700_000_000.0)
    again = tm.open(ticket=1.0, request=_req(direction=1),
                    fill_price=3700.0, entry_bar=2,
                    broker_sl=3681.0, now=1_700_000_060.0)
    assert again is first
    assert tm.last_duplicate_open["ticket"] == 1


# ---------------------------------------------------------- entry gates
def test_leet_identity_cannot_refire_dedup():
    gate = EntryGate(EntryGateConfig(max_daily_trades=5))
    gate.record_open(
        1_700_000_000.0,
        signal_fingerprint("h0t_scalp", -1, 3700.0, 3718.0),
        trigger_key="tr1gger")
    ok, reason = gate.check_new_entry(
        1_700_000_060.0,
        signal_fingerprint("hot_scalp", -1, 3700.0, 3718.0),
        trigger_key="trigger")
    assert (ok, reason) == (False, "duplicate")
    # Canon is idempotent: state re-canonicalization must
    # not drift a stored trigger identity ("S1@T1").
    gate2 = EntryGate(EntryGateConfig(max_daily_trades=5))
    gate2.record_open(1_700_000_000.0, "fp", trigger_key="S1@T1")
    assert gate2.check_new_entry(
        1_700_000_100.0, "fp",
        trigger_key="S1@T1") == (False, "duplicate")
    # Battery53: separator removal also puts a digit in word
    # position ("hs-1" -> "hs1" -> "hsl"); canon must be a
    # fixpoint or _sanitize_state drifts the stored close
    # identity and Step 17 revalidation refuses its own setup.
    from goldenswing.execution.entry_gates import _canon_text
    for raw in ("hot_scalp:hs-1", "hot_scalp:hs-1@trig-1",
                "trigger-1", "S1@T1"):
        assert _canon_text(_canon_text(raw)) == _canon_text(raw)
    gate3 = EntryGate(EntryGateConfig(loss_cooldown_sec=300.0))
    gate3.record_open(1_700_000_000.0, "fp-a",
                      trigger_key="hot_scalp:hs-1@trig-1")
    gate3.record_close(1_700_000_000.0, won=False,
                       setup_key="hot_scalp:hs-1",
                       trigger_key="hot_scalp:hs-1@trig-1")
    assert gate3.check_new_entry(
        1_700_000_040.0, "fp-b", setup_key="hot_scalp:hs-1",
        trigger_key="hot_scalp:hs-1@trig-2") == (
            True, "revalidated")


def test_respelled_config_field_is_unreadable_not_unlimited():
    cfg = NS(max_daily_trade5=1, max_hourly_trades=0,
             loss_cooldown_sec=300.0, win_cooldown_sec=0.0,
             fingerprint_ttl_sec=3600.0)
    assert EntryGate(cfg).cfg.max_daily_trades == 1
    cfg2 = NS(max_daily_trades=0, max_daily_trade5=9,
              max_hourly_trades=0, loss_cooldown_sec=300.0,
              win_cooldown_sec=0.0, fingerprint_ttl_sec=3600.0)
    # Ambiguous twin: tightest enforceable cap, never unlimited.
    assert EntryGate(cfg2).cfg.max_daily_trades == 1


def test_session_multiplier_canon_duplicate_keys_take_minimum():
    when = datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc)
    assert session_multiplier(
        when, {"ASIA": 0.1, "asia": 2.0}) == pytest.approx(0.1)
    assert session_multiplier(
        when, {"as1a": 0.1, "asia": 2.0}) == pytest.approx(0.1)


# ---------------------------------------------------------- friction
def test_friction_exact_decimal_measures_and_bound_holds():
    ok = assess_entry_friction(
        entry=Decimal(3700), stop=Decimal(3695),
        spread_price=Decimal("0.24"))
    assert ok.refused is False
    wide = assess_entry_friction(
        entry=Decimal(3700), stop=Decimal(3695),
        spread_price=Decimal("0.51"))
    assert wide.refused is True
    assert wide.reason_code == "risk.friction"
    assert "setup stays alive" in wide.detail


def test_friction_decimal_subclass_and_nan_spread_refuse():
    class LyingDecimal(Decimal):
        pass
    assert assess_entry_friction(
        entry=3700.0, stop=3695.0,
        spread_price=LyingDecimal("0.24")).refused is True
    assert assess_entry_friction(
        entry=3700.0, stop=3695.0,
        spread_price=float("nan"),
        spread_points=240, point=0.001).refused is True


def test_friction_exactly_ten_percent_passes_above_refuses():
    assert assess_entry_friction(
        entry=3700.0, stop=3697.6,
        spread_price=0.24).refused is False
    assert assess_entry_friction(
        entry=3700.0, stop=3697.6,
        spread_price=0.240001).refused is True


# ---------------------------------------------------------- startup
def _frame(end, freq):
    idx = pd.date_range(end=end, periods=5, freq=freq, tz="UTC")
    return pd.DataFrame({"close": [3700.0] * 5}, index=idx)


def _frames():
    return {"H1": _frame("2026-12-14 11:00", "h"),
            "H4": _frame("2026-12-14 08:00", "4h"),
            "D1": _frame("2026-12-13 00:00", "D")}


def _pos(ticket, **kw):
    row = {"ticket": ticket, "magic": MAGIC, "volume": 0.01,
           "symbol": "XAUUSD"}
    row.update(kw)
    return NS(**row)


class _Executor:
    def __init__(self, positions=(), pendings=(), account=None,
                 account_present=False):
        self._positions = list(positions)
        self._pendings = list(pendings)
        if account_present:
            self.account_state = lambda: account

    def positions(self, symbol=None):
        return list(self._positions)

    def pending_orders(self, symbol=None):
        return list(self._pendings)


def _gate(tmp_path, executor, records=()):
    journal = tmp_path / "mt5_journal.jsonl"
    journal.write_text("".join(
        json.dumps(r) + "\n" for r in records))
    return run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=MAGIC,
        executor=executor, frames=_frames(), now=NOW)


def test_startup_leet_close_divergence_blocks(tmp_path):
    verdict = _gate(tmp_path, _Executor([_pos(7)]),
                    records=[{"type": "cl0se", "ticket": 7}])
    assert verdict.ready is False
    assert verdict.block_reason


def test_startup_max_positions_three_is_hard(tmp_path):
    verdict = _gate(tmp_path, _Executor(
        [_pos(i) for i in range(1, 5)]))
    assert verdict.ready is False
    assert "max_positions" in (verdict.block_reason or "")


def test_startup_real_account_blocks_allow_live_not_wired(tmp_path):
    for account in (
            NS(trade_mode=2, login=1, connected=True),
            NS(trade_mode=2, login=1, connected=True,
               allow_live=True),
            NS(trade_mode="0", login=1, connected=True),
            NS(balance=10000.0),
            {"trade_mode": 0, "trade_m0de": 2,
             "login": 1, "connected": True}):
        verdict = _gate(tmp_path, _Executor(
            account=account, account_present=True))
        assert verdict.ready is False, account
        assert "demo" in (verdict.block_reason or "")


def test_startup_proven_demo_passes(tmp_path):
    verdict = _gate(tmp_path, _Executor(
        account=NS(trade_mode=0, login=1, connected=True),
        account_present=True))
    assert verdict.ready is True


def test_startup_symbol_volume_less_rows_block(tmp_path):
    for row in (_pos(1, symbol=None), _pos(1, volume=None),
                _pos(1, symbol="ХАUUSD")):
        verdict = _gate(tmp_path, _Executor([row]))
        assert verdict.ready is False, row


def test_startup_position_pending_ticket_collision_blocks(tmp_path):
    verdict = _gate(tmp_path, _Executor([_pos(1)], [_pos(1)]))
    assert verdict.ready is False
    assert "duplicate" in (verdict.block_reason or "")


def test_startup_symlinked_gate_dir_blocks(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    journal = tmp_path / "mt5_journal.jsonl"
    journal.write_text("")
    (tmp_path / "startup_gate").symlink_to(
        elsewhere, target_is_directory=True)
    verdict = run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=MAGIC,
        executor=_Executor(), frames=_frames(), now=NOW)
    assert verdict.ready is False
    assert "symlink" in (verdict.block_reason or "")


# ---------------------------------------------------------- rehearsal
def test_owner_payload_short_structure_floor_and_tp_r():
    """Manual SHORT ~3700, adverse 3718: buffered structure
    floor (3719) survives as broker SL, TP 3671.5 is >=1.50R
    on the 19.0 risk, friction passes at a real spread and
    refuses (setup alive) when spread/stop exceeds 0.10."""
    tm = TickManager()
    planned = TickManager.planned_stop(_req())
    assert planned == pytest.approx(3719.0)
    pos = tm.open(ticket=1, request=_req(), fill_price=3700.0,
                  entry_bar=1, broker_sl=planned,
                  now=1_700_000_000.0)
    assert pos.risk_price == pytest.approx(19.0)
    assert (3700.0 - pos.targets[0]) / pos.risk_price >= 1.50
    assert assess_entry_friction(
        entry=3700.0, stop=planned,
        spread_price=0.24).refused is False
    wide = assess_entry_friction(
        entry=3700.0, stop=planned, spread_price=2.0)
    assert wide.refused is True
    assert "setup stays alive" in wide.detail
    # Adverse excursion to the raw invalidation does not close;
    # the buffered floor does.
    assert tm.on_tick(1, 3718.0, now=1_700_000_060.0) == [] or \
        all(a.kind != "stop_hit"
            for a in tm.on_tick(1, 3718.0, now=1_700_000_060.0))
    acts = tm.on_tick(1, 3719.0, now=1_700_000_120.0)
    assert [a.kind for a in acts] == ["stop_hit"]
    assert acts[0].level == pytest.approx(3719.0)
