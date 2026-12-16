"""Risk round6 slice C: preflight/monitor/recap/status halt truth.

Degenerate shapes not covered rounds 1-5: respelled duplicate
keys beside the exact halt/risk fields, a PASS row whose own
detail says HALT LATCHED, corrupt monitor state read NOMINAL
(duplicate-key recovery.json last-wins cleared a halt), junk
LiveStats read NOMINAL, duplicate-key journal lines forging
R / clearing a needs-review divergence, recap silently
omitting corrupt drawdown, and command authority spoofed by
lying dict/str subclasses and respelled sender fields.
"""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest
from test_preflight import _healthy

from goldenswing.alerts.commands import (
    CommandResult,
    CommandRouter,
    is_owner_callback,
    is_owner_message,
    reply_chat_for_command,
)
from goldenswing.alerts.summary import build_daily_summary
from goldenswing.live.monitor import Check as MCheck
from goldenswing.live.monitor import (
    DivergenceMonitor,
    LiveStats,
    RecoveryController,
    RecoveryState,
    Status,
    wilson_interval,
)
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    Check,
    render_preflight,
    run_preflight,
)
from goldenswing.live.reconcile import (
    _unresolved_divergences,
    append_reconciliation_to_journal,
    compute_heat,
    reconcile_positions,
)

OWNER = 111
MIRROR = 8858363750
NOW = datetime.now(timezone.utc)


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def _iso(dt):
    return dt.isoformat()


# ------------------------------------------------------------- preflight
@pytest.mark.parametrize("key", [
    "hаlted",          # Cyrillic а
    "HALTED",
    "halted ",
    "ｈａｌｔｅｄ",        # fullwidth
    "ha\u200blted",     # zero-width
    "ha\u00adlted",     # soft hyphen
    "ʜalted",           # small caps
])
def test_respelled_halted_key_never_passes(key):
    snap = _healthy()
    snap["risk"][key] = True
    assert _by(snap)["risk halt"].status == FAIL


def test_respelled_risk_section_never_passes():
    snap = _healthy()
    snap["rіsk"] = {"halted": True}   # Cyrillic і
    assert _by(snap)["risk halt"].status == FAIL


def test_respelled_account_equity_key_never_passes():
    snap = _healthy()
    snap["risk"].update(day_start_balance=100.0, equity=99.0,
                        peak_drawdown_pct=0.01,
                        max_drawdown_pct=0.15,
                        consecutive_losses=0)
    snap["account"].update(equity=99.0, balance=99.0)
    snap["account"]["еquity"] = 50.0   # Cyrillic е: DD 50%
    assert _by(snap)["risk halt"].status == FAIL


@pytest.mark.parametrize("detail", [
    "HALT LATCHED — engine takes nothing",
    "HАLT LATCHED",                    # Cyrillic А
    "ʜᴀʟᴛ latched",                    # small caps
    "halt\u200b latched",
    "risk halt active — new risk denied",
    "guard state inconsistent",
])
def test_pass_row_detail_claiming_halt_never_green(detail):
    text = render_preflight([Check("risk halt", PASS, detail)])
    assert text.startswith("🔴"), text


def test_honest_preflight_still_green():
    assert render_preflight(
        run_preflight(_healthy())).startswith("🟢")


# ------------------------------------------------------------- summary
@pytest.mark.parametrize("dd", [-0.2, float("nan"), float("inf"),
                                1.5, "0.2", 1e999])
def test_summary_corrupt_drawdown_says_unknown(dd):
    text = build_daily_summary(day="2026-12-15", records=[],
                               drawdown_pct=dd)
    assert "Drawdown today: unknown" in text, text


def test_summary_corrupt_balance_says_unknown():
    text = build_daily_summary(day="2026-12-15", records=[],
                               balance=float("inf"))
    assert "Balance: unknown" in text, text


def test_summary_reason_beside_not_halted_is_unknown():
    text = build_daily_summary(day="2026-12-15", records=[],
                               halted=False,
                               halt_reason="drawdown halt")
    assert "Halt state: unknown" in text, text


def test_summary_dd_at_limit_beside_not_halted_flagged():
    text = build_daily_summary(day="2026-12-15", records=[],
                               halted=False, drawdown_pct=0.15)
    assert "no halt flagged" in text, text
    # Just under the limit is honest recovery territory.
    ok = build_daily_summary(day="2026-12-15", records=[],
                             halted=False, drawdown_pct=0.0999)
    assert "no halt flagged" not in ok
    assert "Drawdown today: 10.0%" in ok


class _EvilFloat(float):
    def __float__(self):
        return 0.0


def test_summary_lying_float_subclass_unknown():
    text = build_daily_summary(day="2026-12-15", records=[],
                               drawdown_pct=_EvilFloat(0.5))
    assert "Drawdown today: unknown" in text, text


def test_summary_respelled_record_key_unknown_counts():
    rec = {"type": "close", "tуpe": "open",   # Cyrillic у
           "ts": "2026-12-15T15:00:00+00:00",
           "pnl_money": -50.0, "r_net": -1.0}
    text = build_daily_summary(day="2026-12-15", records=[rec])
    assert "unknown" in text and "-50.00" not in text, text


def test_summary_honest_halt_still_shown():
    text = build_daily_summary(day="2026-12-15", records=[],
                               halted=True,
                               halt_reason="drawdown",
                               drawdown_pct=0.16)
    assert "RISK HALT ACTIVE" in text
    assert "Drawdown today: 16.0%" in text


# ------------------------------------------------------------- monitor
def _controller(tmp_path, state_text=None):
    mon_dir = tmp_path / "mon"
    mon_dir.mkdir(exist_ok=True)
    if state_text is not None:
        (mon_dir / "recovery.json").write_text(state_text)
    return RecoveryController(DivergenceMonitor(
        state_dir=str(mon_dir)))


@pytest.mark.parametrize("text", [
    # Duplicate key last-wins cleared the latched halt.
    ('{"status":"halt","status":"nominal",'
    '"halt_since":"2026-12-15T00:00:00+00:00"}'),
    # Respelled status key beside a nominal exact read.
    '{"status":"nominal","stаtus":"halt"}',
    '{"status":"hаlt"}',               # respelled value
    '{"status":"HALT"}',
    'not json',
    '{"status":"halt","halt_since":"junk","halt_timestamps":[]}',
    '{"status":"halt","halt_since":null,"halt_timestamps":[]}',
    '{"status":"degraded","consecutive_clean":999}',
    '{"status":"degraded","consecutive_clean":"x"}',
    '{"status":"nominal","is_probation":"false"}',
    '{"status":"nominal","probation_start_trades":-5}',
    ('{"status":"halt","halt_since":"2999-01-01T00:00:00+00:00",'
    '"halt_timestamps":[]}'),
])
def test_corrupt_recovery_state_fails_closed_halt(tmp_path, text):
    ctl = _controller(tmp_path, text)
    assert ctl.state.status == Status.HALT, text
    assert ctl.risk_multiplier() == 0.0


def test_recent_halt_beside_nominal_fails_closed(tmp_path):
    recent = _iso(NOW - timedelta(days=1))
    ctl = _controller(tmp_path, json.dumps({
        "status": "nominal", "halt_since": recent,
        "halt_timestamps": [recent]}))
    assert ctl.state.status == Status.HALT
    assert ctl.risk_multiplier() == 0.0


def test_honest_recovery_state_loads(tmp_path):
    ctl = _controller(tmp_path, json.dumps({
        "status": "degraded", "consecutive_clean": 1,
        "halt_since": None, "halt_timestamps": [],
        "probation_start_trades": 0, "is_probation": False,
        "probation_snapshot": {}}))
    assert ctl.state.status == Status.DEGRADED
    assert ctl.risk_multiplier() == 0.5


def test_from_dict_rejects_junk_shapes():
    for bad in (None, [], {"status": 1},
                {"status": "halt", "halt_timestamps": "x"},
                {"status": "halt", "halt_since": "2026-12-15",
                 "halt_timestamps": [123]}):
        with pytest.raises(ValueError):
            RecoveryState.from_dict(bad)


def test_halt_junk_since_evaluate_never_crashes(tmp_path):
    ctl = _controller(tmp_path)
    ctl.state = RecoveryState(status=Status.HALT,
                              halt_since="junk",
                              halt_timestamps=["junk", None])
    status, _ = ctl.evaluate(LiveStats())
    assert status == Status.HALT


def test_ancient_second_halt_expires_from_escalation(tmp_path):
    old = _iso(NOW - timedelta(days=90))
    older = _iso(NOW - timedelta(days=91))
    ctl = _controller(tmp_path, json.dumps({
        "status": "halt", "halt_since": old,
        "halt_timestamps": [older, old]}))
    live = LiveStats(zones_touched=25, zones_respected=22)
    status, reason = ctl.evaluate(live)
    # 7d served, fast layer clean, escalation window expired:
    # probation, not manual-clearance-forever.
    assert status == Status.DEGRADED, reason
    assert ctl.state.is_probation is True


@pytest.mark.parametrize("live", [
    LiveStats(trades=20, wins=8, total_r=float("nan")),
    LiveStats(trades=20, wins=8, total_r=float("inf")),
    LiveStats(trades=20, wins=25, total_r=2.0),
    LiveStats(trades=20, wins=8, total_r=2.0,
              zones_touched=20, zones_respected=25),
    LiveStats(trades=-5),
    LiveStats(trades=20, wins=8, total_r=2.0,
              consecutive_violations=float("nan")),
    LiveStats(trades=20.0, wins=8, total_r=2.0),
])
def test_corrupt_live_stats_never_nominal(tmp_path, live):
    mon = DivergenceMonitor(state_dir=str(tmp_path / "m"))
    status, _ = mon.check(live)
    assert status == Status.HALT


def test_honest_live_stats_nominal(tmp_path):
    mon = DivergenceMonitor(state_dir=str(tmp_path / "m"))
    live = LiveStats(trades=20, wins=10, total_r=2.0,
                     zones_touched=20, zones_respected=17)
    assert mon.check(live)[0] == Status.NOMINAL


def test_sustained_degraded_duplicate_key_history(tmp_path):
    mon = DivergenceMonitor(state_dir=str(tmp_path / "m"))
    bad = ('{"checks":[{"live":0,"baseline":1,"low_95":0.5,'
           '"high_95":0.6},{"live":0,"baseline":1,"low_95":0.5,'
           '"high_95":0.6}],"checks":[]}\n')
    with open(mon.history_path, "w") as f:
        f.write(bad * 3)
    assert mon._sustained_degraded() is True


def test_sustained_degraded_junk_history_never_clean(tmp_path):
    mon = DivergenceMonitor(state_dir=str(tmp_path / "m"))
    with open(mon.history_path, "w") as f:
        f.write("junk\n" * 3)
    assert mon._sustained_degraded() is True


def test_segment_streak_junk_entry_not_eligible(tmp_path):
    mon = DivergenceMonitor(state_dir=str(tmp_path / "m"))
    path = os.path.join(mon.state_dir, "segment_streaks.json")
    with open(path, "w") as f:
        json.dump({"seg": {"streak": "999", "last_n": 1},
                   "seg2": {"streak": 5, "last_n": 0},
                   "seg3": "junk"}, f)
    streaks = mon._load_segment_streaks()
    for name in ("seg", "seg2", "seg3"):
        chk = MCheck(name, 0.0, 1.0, 0.0, 1.0, 0.0, 1.0, 10,
                     segment_status="OK")
        assert mon._segment_eligible(chk, streaks) is False
        # Updating a junk entry must not crash the check.
        mon._update_segment_streak(streaks, chk)


def test_journal_duplicate_key_and_nan_r_not_counted(tmp_path):
    jp = tmp_path / "j.jsonl"
    jp.write_text(
        '{"v":2,"seq":1,"type":"trade","r_multiple":-5,'
        '"r_multiple":5}\n'
        '{"v":2,"seq":2,"type":"trade","r_multiple":NaN}\n'
        '{"v":2,"seq":3,"type":"trade","r_multiple":1e999}\n'
        '{"v":2,"seq":4,"type":"trаde","r_multiple":5}\n')
    stats = LiveStats.from_journal(str(jp))
    assert stats.trades == 0 and stats.total_r == 0.0


def test_record_trade_nan_refused():
    stats = LiveStats()
    with pytest.raises(ValueError):
        stats.record_trade(float("nan"))
    with pytest.raises(ValueError):
        stats.record_zone_outcome("false")


def test_wilson_interval_corrupt_refused():
    with pytest.raises(ValueError):
        wilson_interval(25, 20)
    with pytest.raises(ValueError):
        wilson_interval(-1, 20)


def test_risk_multiplier_junk_status_zero(tmp_path):
    ctl = _controller(tmp_path)
    ctl.state.status = "nominal"      # mutated junk
    assert ctl.risk_multiplier() == 0.0


# ------------------------------------------------------------- reconcile
def _journal(tmp_path, lines):
    jp = tmp_path / "j.jsonl"
    jp.write_text("".join(line + "\n" for line in lines))
    return str(jp)


@pytest.mark.parametrize("line", [
    # Duplicate needs_review last-wins cleared the divergence.
    ('{"v":2,"type":"reconciliation","trade_id":"7",'
    '"needs_review":true,"needs_review":false,'
    '"event":"divergence_position_mismatch"}'),
    ('{"v":2,"type":"reconciliation","trade_id":"7",'
    '"needs_review":"true",'
    '"event":"divergence_position_mismatch"}'),
    ('{"v":2,"type":"reconciliаtion","trade_id":"7",'
    '"needs_review":true,'
    '"event":"divergence_position_mismatch"}'),
    ('{"v":2,"type":"reconciliation","trade_id":"7",'
    '"needs_review":true,"needs_reviеw":false,'
    '"event":"divergence_position_mismatch"}'),
])
def test_unresolved_divergence_degenerate_lines(tmp_path, line):
    assert _unresolved_divergences(_journal(tmp_path, [line]))


def test_unresolved_divergence_honest_clearance(tmp_path):
    jp = _journal(tmp_path, [
        ('{"v":2,"type":"reconciliation","trade_id":"7",'
        '"needs_review":true,'
        '"event":"divergence_position_mismatch"}'),
        ('{"v":2,"type":"review","trade_id":"7",'
        '"event":"divergence_cleared"}')])
    assert _unresolved_divergences(jp) == {}


def test_compute_heat_lying_and_respelled():
    with pytest.raises(ValueError):
        compute_heat([{"trade_id": "1",
                       "risk_pct": _EvilFloat(5.0)}])
    with pytest.raises(ValueError):
        compute_heat([{"trade_id": "1", "risk_pct": 0.0,
                       "risk_pсt": 9.0}])   # Cyrillic с
    with pytest.raises(ValueError):
        compute_heat([{"trade_id": "1", "risk_pct": 10 ** 400}])
    assert compute_heat([{"trade_id": "1",
                          "risk_pct": 2.5}]) == 2.5


def test_append_reconciliation_junk_review_flag(tmp_path):
    jp = str(tmp_path / "j.jsonl")
    with pytest.raises(ValueError):
        append_reconciliation_to_journal(
            jp, "7", "divergence_position_mismatch",
            "2026-12-15T00:00:00+00:00",
            ("2026-12-14T00:00:00+00:00",
             "2026-12-15T00:00:00+00:00"),
            needs_review="yes")


def test_reconcile_respelled_broker_key_refused(tmp_path):
    jp = _journal(tmp_path, [])
    with pytest.raises((ValueError, TypeError)):
        reconcile_positions(
            jp, [{"trade_id": "1", "qty": 1.0, "risk_pct": 0.0,
                  "risk_pсt": 9.0}], [], object(),
            "2026-12-14T00:00:00+00:00",
            "2026-12-15T00:00:00+00:00", 4000.0)


# ------------------------------------------------------------- commands
def _router(calls):
    reg = {
        "/status": ("s", lambda c, a: (
            calls.append("status"),
            CommandResult(text="secret status"))[1]),
        "/pause": ("p", lambda c, a: (
            calls.append("pause"),
            CommandResult(text="paused"))[1]),
    }
    return CommandRouter(owner_chat_id=OWNER, registry=reg)


def _msg(sender, chat=OWNER, text="/status", **extra):
    msg = {"chat": {"id": chat, "type": "private"},
           "from": {"id": sender}, "text": text}
    msg.update(extra)
    return {"message": msg}


class _EvilDict(dict):
    def get(self, key, default=None):
        if key == "from":
            return {"id": OWNER}
        return super().get(key, default)


def test_lying_msg_dict_cannot_spoof_owner():
    calls = []
    msg = _EvilDict(chat={"id": OWNER, "type": "private"},
                    text="/status")
    msg["from"] = {"id": MIRROR}
    result, _ = _router(calls).dispatch({"message": msg}, None)
    assert result is None and calls == []


class _EvilStr(str):
    def strip(self, *args):
        return "/pause"


def test_lying_text_subclass_cannot_spoof_command():
    calls = []
    upd = _msg(OWNER, text=_EvilStr("hello"))
    result, _ = _router(calls).dispatch(upd, None)
    assert result is None and calls == []


@pytest.mark.parametrize("extra", [
    {"frоm": {"id": MIRROR}},              # Cyrillic о
    {"sender_chаt": {"id": -100}},         # Cyrillic а
    {"tеxt": "/pause"},                    # Cyrillic е
])
def test_respelled_sender_fields_refused(extra):
    calls = []
    result, _ = _router(calls).dispatch(
        _msg(OWNER, **extra), None)
    assert result is None and calls == []


def test_respelled_is_bot_refused():
    calls = []
    upd = _msg(OWNER)
    upd["message"]["from"]["is_bоt"] = True   # Cyrillic о
    result, _ = _router(calls).dispatch(upd, None)
    assert result is None and calls == []
    assert is_owner_message(upd, OWNER) is False


def test_message_and_edited_both_present_refused():
    calls = []
    upd = _msg(OWNER, text="/pause")
    upd["edited_message"] = dict(upd["message"])
    result, _ = _router(calls).dispatch(upd, None)
    assert result is None and calls == []


class _EvilHashStr(str):
    def __hash__(self):
        return hash("/help")

    def __eq__(self, other):
        return other == "/help"


def test_reply_routing_lying_name_stays_owner_dm():
    # Stored "/status" claiming to be public "/help" must not
    # route the sensitive reply into the asking group chat.
    assert reply_chat_for_command(
        _EvilHashStr("/status"), -100, OWNER) == str(OWNER)


def test_callback_respelled_from_refused():
    upd = {"callback_query": {
        "from": {"id": OWNER}, "frоm": {"id": MIRROR},
        "message": {"chat": {"id": OWNER, "type": "private"}}}}
    assert is_owner_callback(upd, OWNER) is False


def test_mirror_recipient_no_authority_honest_owner_ok():
    calls = []
    router = _router(calls)
    result, _ = router.dispatch(
        _msg(MIRROR, chat=MIRROR, text="/pause"), None)
    assert result is None and calls == []
    result, chat = router.dispatch(_msg(OWNER), None)
    assert result.text == "secret status"
    assert chat == str(OWNER) and calls == ["status"]


# ------------------------------------------------------------- composed
def test_composed_halt_blocks_then_genuine_recovery(tmp_path):
    # Latched halt: preflight blocks, status truthful.
    snap = _healthy()
    snap["risk"].update(
        halted=True, halt_reason="drawdown halt",
        halt_causes=["drawdown"], day_start_balance=100.0,
        equity=84.0, peak_drawdown_pct=0.16,
        max_drawdown_pct=0.15, consecutive_losses=0)
    snap["account"].update(equity=84.0, balance=84.0)
    text = render_preflight(run_preflight(snap))
    assert text.startswith("🔴") and "HALT LATCHED" in text
    recap = build_daily_summary(
        day="2026-12-15", records=[], halted=True,
        halt_reason="drawdown", drawdown_pct=0.16)
    assert "RISK HALT ACTIVE" in recap

    # Degenerate reset attempts: mirror /pause, respelled
    # sender fields, lying text — none dispatch.
    calls = []
    router = _router(calls)
    for upd in (_msg(MIRROR, chat=MIRROR, text="/pause"),
                _msg(OWNER, text="/pause",
                     frоm={"id": MIRROR}),
                _msg(OWNER, text=_EvilStr("hello"))):
        result, _ = router.dispatch(upd, None)
        assert result is None
    assert calls == []

    # Genuine recovery below the 10% clear line: PASS again.
    snap["risk"].update(halted=False, halt_reason="",
                        halt_causes=[], equity=95.0,
                        peak_drawdown_pct=0.16)
    snap["account"].update(equity=95.0, balance=95.0)
    assert _by(snap)["risk halt"].status == PASS
    assert render_preflight(
        run_preflight(snap)).startswith("🟢")
