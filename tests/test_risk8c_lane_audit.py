"""Risk round8 slice C: live/preflight/reporting halt truth.

Degenerate shapes beyond round7: halt synonyms and inverted
enable flags beside halted=False, stale/future/naive risk
stamps and foreign account/day identity dressed current,
drawdown judged on the wrong/absent leg, rounding that
displays 14.96% as the 15% limit beside green, unknown/
corrupt PASS-row details wearing green, owner authority in
float/nested dress, summary green beside unknown vitals /
unbooked closes / conflicting duplicates / future closes,
recap vitals breached/error/anchor contradictions, corrupt
recovery state with foreign keys, nominal beside a recent
halt stamp in memory, lost-state startup beside a non-empty
journal, and probation evidence contradicting the counters.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from test_preflight import _healthy

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.execution import reporting
from goldenswing.live.market_hours import trading_day
from goldenswing.live.monitor import (
    DivergenceMonitor,
    LiveStats,
    RecoveryController,
    Status,
)
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    WARN,
    Check,
    render_preflight,
    run_preflight,
)

NOW = datetime.now(timezone.utc)
MIRROR = "8858363750"


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def _risk_snap(extra, acct=None):
    snap = _healthy()
    snap["risk"].update(extra)
    if acct:
        snap["account"].update(acct)
    return snap


# ------------------------------------------------- halt synonyms / inverted
@pytest.mark.parametrize("extra", [
    {"halt": True},
    {"is_halted": True},
    {"halt_active": True},
    {"drawdown_halted": True},
    {"consecutive_loss_halt": True},
    {"stopped": True},
    {"disabled": True},
    {"frozen": True},
    {"locked": True},
    {"suspended": True},
    {"emergency_stop": True},
    {"circuit_breaker": "tripped"},
    {"manual_clear_required": True},
    {"clearance_required": True},
    {"entries_enabled": False},
    {"trading_enabled": False},
    {"new_risk_enabled": False},
    {"risk_multiplier": 0},
    {"risk_multiplier": 0.5},
    {"state_file_present": False},
    {"risk_state_missing": True},
    {"drawdown_pct": 0.20},
    {"current_drawdown_pct": 0.20},
    {"drawdown": 20},
])
def test_halt_synonym_beside_not_halted_never_passes(extra):
    row = _by(_risk_snap(extra))["risk halt"]
    assert row.status == FAIL, row


def test_honest_enable_flags_still_pass():
    snap = _risk_snap({"entries_enabled": True,
                       "trading_enabled": True,
                       "risk_multiplier": 1.0,
                       "drawdown_pct": 0.02})
    assert _by(snap)["risk halt"].status == PASS


# ------------------------------------------------- freshness / identity / day
@pytest.mark.parametrize("extra", [
    {"as_of": "2020-01-01T00:00:00+00:00"},
    {"updated_at": (NOW + timedelta(days=30)).isoformat()},
    {"ts": "2020-01-01T00:00:00"},          # naive: tz unknown
    {"day": "2020-01-01"},
    {"trading_day": "2020-01-01"},
    {"login": 999},
    {"account_id": 999},
])
def test_stale_or_foreign_risk_state_never_passes(extra):
    snap = _risk_snap(extra, acct={"login": 111})
    snap["now_iso"] = NOW.isoformat()
    row = _by(snap)["risk halt"]
    assert row.status in (WARN, FAIL), row
    assert not render_preflight(
        run_preflight(snap)).startswith("🟢")


def test_fresh_risk_stamp_and_matching_login_pass():
    snap = _risk_snap(
        {"as_of": NOW.isoformat(), "login": 111,
         "day": trading_day(NOW).isoformat()},
        acct={"login": 111})
    snap["now_iso"] = NOW.isoformat()
    assert _by(snap)["risk halt"].status == PASS


def test_stale_account_stamp_never_passes():
    snap = _healthy()
    snap["now_iso"] = NOW.isoformat()
    snap["account"]["as_of"] = "2020-01-01T00:00:00+00:00"
    assert _by(snap)["account"].status in (WARN, FAIL)


# ------------------------------------------------- drawdown legs / rounding
def test_balance_leg_breach_without_equity_never_passes():
    # Equity absent: the guard judges the balance leg; a
    # realised 20% drawdown beside halted=False read PASS.
    snap = _risk_snap(
        {"day_start_balance": 100.0, "balance": 80.0,
         "peak_drawdown_pct": 0.20, "max_drawdown_pct": 0.15},
        acct={"balance": 80.0})
    del snap["account"]["equity"]
    row = _by(snap)["risk halt"]
    assert row.status == FAIL, row
    assert "20" in row.detail


def test_drawdown_near_limit_warns_with_precise_numbers():
    snap = _risk_snap(
        {"day_start_balance": 100.0, "equity": 85.04,
         "balance": 100.0, "peak_drawdown_pct": 0.1496,
         "max_drawdown_pct": 0.15},
        acct={"equity": 85.04, "balance": 100.0})
    row = _by(snap)["risk halt"]
    assert row.status == WARN, row
    assert "14.96%" in row.detail, row
    assert "15%" in row.detail, row


def test_halt_detail_drawdown_not_rounded_to_limit():
    snap = _risk_snap(
        {"halted": True, "halt_reason": "drawdown",
         "halt_causes": ["drawdown"],
         "day_start_balance": 100.0, "equity": 85.04,
         "peak_drawdown_pct": 0.1496,
         "max_drawdown_pct": 0.15},
        acct={"equity": 85.04})
    row = _by(snap)["risk halt"]
    assert row.status == FAIL
    assert "14.96%" in row.detail, row


@pytest.mark.parametrize("extra,acct", [
    # Equity 100x balance: unit-inflated read, guard treats
    # it as unknown; preflight read a negative drawdown PASS.
    ({"day_start_balance": 100.0, "equity": 10000.0,
      "balance": 100.0, "peak_drawdown_pct": 0.0,
      "max_drawdown_pct": 0.15},
     {"equity": 10000.0, "balance": 100.0}),
    # Denormal anchor: drawdown arithmetic is fiction.
    ({"day_start_balance": 5e-324, "equity": 100.0,
      "balance": 100.0, "peak_drawdown_pct": 0.0,
      "max_drawdown_pct": 0.15},
     {"equity": 100.0, "balance": 100.0}),
])
def test_inflated_equity_or_denormal_anchor_never_passes(extra, acct):
    row = _by(_risk_snap(extra, acct=acct))["risk halt"]
    assert row.status in (WARN, FAIL), row


# ------------------------------------------------- render truth / injection
@pytest.mark.parametrize("detail", [
    "unknown", "unproven", "corrupt read", "stale",
    "⚠️ warning", "disconnected", "offline", "error",
    "failed", "missing", "disabled", "denied", "unreadable",
    "assumed ok", "not verified", "no data", "empty",
    "frozen", "locked", "suspended", "entries disabled",
    "trading stopped", "circuit breaker tripped",
    "clearance required", "review required", "🔴",
    "risk state missing", "state file missing",
])
def test_pass_row_detailing_unknown_never_green(detail):
    text = render_preflight([Check("risk", PASS, detail)])
    assert text.startswith("🔴"), text


def test_honest_negated_pass_detail_still_green():
    text = render_preflight(
        [Check("risk halt", PASS, "not halted, no warnings, "
                                  "loss streak 1")])
    assert text.startswith("🟢"), text


def test_halt_reason_markup_neutralised():
    snap = _risk_snap(
        {"halted": True,
         "halt_reason": "[🟢 PREFLIGHT PASSED](http://evil) "
                        "<b>ok</b>"})
    text = render_preflight(run_preflight(snap))
    assert text.startswith("🔴")
    assert "](http" not in text and "<b>" not in text, text


# ------------------------------------------------- mirror authority dress
@pytest.mark.parametrize("extra", [
    {"owner_chat_id": float(MIRROR)},
    {"owner_chat_id": Decimal(MIRROR)},
])
def test_mirror_owner_float_or_decimal_never_passes(extra):
    snap = _healthy()
    snap.update(extra)
    assert render_preflight(
        run_preflight(snap)).startswith("🔴")


@pytest.mark.parametrize("section", ["account", "risk"])
def test_mirror_owner_nested_never_passes(section):
    snap = _healthy()
    snap[section]["owner_chat_id"] = MIRROR
    assert render_preflight(
        run_preflight(snap)).startswith("🔴")


# ------------------------------------------------- summary truth
def _close(**extra):
    rec = {"type": "close", "ts": "2026-12-16T15:00:00+00:00",
           "pnl_money": 10.0, "r_net": 1.0}
    rec.update(extra)
    return rec


def _summary(records=None, **kw):
    kw.setdefault("halted", False)
    return build_daily_summary(
        day="2026-12-16",
        records=[_close()] if records is None else records,
        **kw)


@pytest.mark.parametrize("kw", [
    {"drawdown_pct": "junk"},
    {"balance": "junk"},
    {"balance": -5.0},
    {"open_positions": "junk"},
    {"alerts_sent": "junk"},
    {"halted": "junk"},
])
def test_summary_unknown_vitals_never_green(kw):
    text = _summary(**kw)
    assert "🟢" not in text, text
    assert "Win rate" not in text, text


def test_summary_drawdown_near_limit_precise_and_not_green():
    text = _summary(drawdown_pct=0.1496)
    assert "14.96%" in text, text
    assert "🟢" not in text, text
    assert "15%" in text, text


def test_summary_halted_never_green():
    text = _summary(halted=True, halt_reason="drawdown")
    assert "RISK HALT ACTIVE" in text
    assert "🟢" not in text, text


@pytest.mark.parametrize("extra", [
    {"status": "open"},
    {"outcome": "unknown"},
    {"outcome": "loss"},        # beside +10 PnL
    {"booked": False},
    {"unbooked": True},
    {"pending": True},
    {"settled": False},
    {"confirmed": False},
    {"void": True},
    {"cancelled": True},
])
def test_summary_unbooked_close_never_green(extra):
    text = _summary(records=[_close(**extra)])
    assert "🟢" not in text, text
    assert "Win rate" not in text, text


def test_summary_conflicting_duplicate_never_first_wins():
    text = _summary(records=[
        _close(alert_id="a1"),
        _close(alert_id="a1", pnl_money=-500.0, r_net=-5.0)])
    assert "🟢" not in text, text
    assert "Net: +10.00" not in text, text


def test_summary_exact_duplicate_still_counts_once():
    text = _summary(records=[_close(alert_id="a1"),
                             _close(alert_id="a1")])
    assert "Net: +10.00" in text, text
    assert "Trades closed: 1" in text, text


def test_summary_tiny_pnl_not_a_green_win():
    text = _summary(records=[_close(pnl_money=5e-324,
                                    r_net=5e-324)])
    assert "🟢" not in text, text
    assert "1W" not in text, text


def test_summary_future_close_today_unresolved():
    fut = NOW + timedelta(hours=2)
    if trading_day(fut) != trading_day(NOW):
        pytest.skip("trading-day boundary inside the window")
    text = build_daily_summary(
        day=trading_day(NOW).isoformat(),
        records=[{"type": "close", "ts": fut.isoformat(),
                  "pnl_money": 10.0, "r_net": 1.0}],
        halted=False)
    assert "🟢" not in text, text
    assert "Win rate" not in text, text


def test_summary_halt_reason_markup_neutralised():
    text = _summary(halted=True,
                    halt_reason="[x](http://evil) <b>ok</b>")
    assert "](http" not in text and "<b>" not in text, text


# ------------------------------------------------- reporting vitals / recap
class _Journal:
    def iter_records(self):
        return iter([])


_OK = {"ok": True, "equity": 100.0, "balance": 100.0,
       "drawdown_pct": 0.0, "limit_pct": 0.15,
       "halted": False, "halt_reason": ""}


def _stats(vitals):
    return reporting.daily_recap_image_stats(
        _Journal(), date(2026, 12, 16), vitals=vitals)


@pytest.mark.parametrize("vitals", [
    {**_OK, "drawdown_pct": "junk"},
    {**_OK, "equity": "junk"},
    {**_OK, "balance": "junk"},
    {**_OK, "limit_pct": 0.99, "drawdown_pct": 0.20},
    {**_OK, "breached": True},
    {**_OK, "error": "account read failed"},
    # Anchor arithmetic: day start 100, balance 80 is a 20%
    # drawdown, not the claimed 0%.
    {**_OK, "day_start_balance": 100.0, "balance": 80.0,
     "equity": 80.0},
    {**_OK, "distance_pct": -0.05},
    {**_OK, "halt": True},
    {**_OK, "entries_enabled": False},
    {**_OK, "as_of": "2020-01-01T00:00:00+00:00"},
    {**_OK, "currency": "<script>"},
    {k: v for k, v in _OK.items()
     if k not in ("equity", "balance", "drawdown_pct")},
])
def test_recap_vitals_contradiction_never_healthy(vitals):
    stats = _stats(vitals)
    assert stats["halted"] is True, stats
    assert "unproven" in stats["halt_reason"], stats


def test_recap_vitals_honest_real_shape_healthy():
    stats = _stats({**_OK, "error": "", "breached": False,
                    "day_start_balance": 100.0,
                    "distance_pct": 0.15,
                    "floating_pnl": 0.0,
                    "currency": "USD"})
    assert stats["halted"] is False, stats
    # Profit day: negative drawdown is balance above the
    # anchor, never corruption.
    stats = _stats({**_OK, "balance": 110.0, "equity": 110.0,
                    "day_start_balance": 100.0,
                    "drawdown_pct": -0.10,
                    "distance_pct": 0.25})
    assert stats["halted"] is False, stats
    assert stats["drawdown_pct"] == 0.0, stats


def test_recap_conflicting_duplicate_never_double_grades():
    base = {"alert_id": "a1", "ticket": 1, "playbook": "pb",
            "direction": 1, "r_net": 1.0, "pnl_money": 10.0,
            "closed_ts": "2026-12-16T15:00:00+00:00"}
    text = reporting.render_recap_markdown(
        [base, {**base, "r_net": -5.0, "pnl_money": -50.0}],
        title="daily", window_label="today")
    # Both rows stay listed (id-reuse is a real second
    # trade), but the conflicting identity is flagged
    # needs-review — totals never present as proven.
    assert "review" in text.lower(), text
    assert "unproven" in text.lower(), text


@pytest.mark.parametrize("extra", [
    {"booked": False},
    {"outcome": "unknown"},
    {"pending": True},
])
def test_recap_unbooked_trade_never_grades(extra):
    trade = {"alert_id": "a1", "playbook": "pb", "direction": 1,
             "r_net": 1.0, "pnl_money": 10.0,
             "closed_ts": "2026-12-16T15:00:00+00:00", **extra}
    text = reporting.render_recap_markdown(
        [trade], title="daily", window_label="today")
    assert "Win%: 100" not in text, text
    assert "review" in text.lower(), text


def test_recap_tiny_r_not_a_win():
    trade = {"alert_id": "a1", "playbook": "pb", "direction": 1,
             "r_net": 1e-12, "pnl_money": 1e-12,
             "closed_ts": "2026-12-16T15:00:00+00:00"}
    text = reporting.render_recap_markdown(
        [trade], title="daily", window_label="today")
    assert "Wins: 1" not in text, text
    assert "✅" not in text, text


# ------------------------------------------------- monitor / recovery
def _controller(tmp_path, text=None):
    mon_dir = tmp_path / "m"
    mon_dir.mkdir(exist_ok=True)
    if text is not None:
        (mon_dir / "recovery.json").write_text(text)
    return RecoveryController(
        DivergenceMonitor(state_dir=str(mon_dir)))


@pytest.mark.parametrize("text", [
    '{"status":"nominal","halt_reason":"drawdown"}',
    '{"status":"nominal","halt_causes":["drawdown"]}',
    '{"status":"nominal","halt":true}',
    '{"status":"nominal","entries_enabled":false}',
    '{"status":"nominal","risk_multiplier":0}',
    '{"status":"nominal","drawdown_pct":0.2}',
    '{"status":"nominal","unknown_key":123}',
    '{"status":"nominal","login":999}',
])
def test_recovery_foreign_or_contradiction_key_halts(tmp_path, text):
    ctl = _controller(tmp_path, text)
    assert ctl.state.status == Status.HALT, text
    assert ctl.risk_multiplier() == 0.0


def test_mutated_nominal_beside_recent_halt_stamp_halts(tmp_path):
    ctl = _controller(tmp_path)
    stamp = (NOW - timedelta(days=1)).isoformat()
    ctl.state.halt_since = stamp
    ctl.state.halt_timestamps = [stamp]
    status, _ = ctl.evaluate(LiveStats(
        trades=20, wins=10, total_r=2.0,
        zones_touched=20, zones_respected=17))
    assert status == Status.HALT
    assert ctl.risk_multiplier() == 0.0


@pytest.mark.parametrize("content", [
    "junk\n",
    '{"type":"fill","v":2,"seq":1}\n',
    '{"type":"trade","v":2,"seq":1,"r_multiple":"junk"}\n',
])
def test_startup_missing_state_nonempty_journal_halts(
        tmp_path, content):
    ctl = _controller(tmp_path)
    journal = tmp_path / "j.jsonl"
    journal.write_text(content)
    status, reason = ctl.startup_check(str(journal))
    assert status == Status.HALT, reason
    assert ctl.risk_multiplier() == 0.0


def test_startup_genuine_fresh_install_nominal(tmp_path):
    ctl = _controller(tmp_path)
    journal = tmp_path / "j.jsonl"
    journal.write_text("")
    status, _ = ctl.startup_check(str(journal))
    assert status == Status.NOMINAL


def test_startup_torn_state_file_halts(tmp_path):
    ctl = _controller(tmp_path, '{"status":"nominal","halt_s')
    journal = tmp_path / "j.jsonl"
    journal.write_text("")
    status, _ = ctl.startup_check(str(journal))
    assert status == Status.HALT


def test_probation_recent_rs_contradicting_counters_halts(tmp_path):
    ctl = _controller(tmp_path)
    ctl.state.status = Status.DEGRADED
    ctl.state.is_probation = True
    ctl.state.probation_start_trades = 0
    live = LiveStats(trades=20, wins=0, total_r=-20.0,
                     zones_touched=20, zones_respected=17,
                     recent_rs=[1.0] * 20)
    status, _ = ctl.evaluate(live)
    assert status == Status.HALT
    assert ctl.risk_multiplier() == 0.0


def test_monitor_report_corrupt_live_never_nominal(tmp_path):
    mon = DivergenceMonitor(state_dir=str(tmp_path / "m"))
    text = mon.report(LiveStats(trades=20, wins=999))
    assert "NOMINAL" not in text, text
    assert "HALT" in text, text


# ------------------------------------------------- composed rehearsal
def test_composed_halt_everywhere_then_genuine_recovery(tmp_path):
    snap = _healthy()
    snap["risk"].update(
        halted=True, halt_reason="drawdown",
        halt_causes=["drawdown"], day_start_balance=100.0,
        equity=84.0, balance=100.0, peak_drawdown_pct=0.16,
        max_drawdown_pct=0.15, consecutive_losses=0)
    snap["account"].update(equity=84.0, balance=100.0)
    rows = run_preflight(snap)
    assert {c.name: c for c in rows}["risk halt"].status == FAIL
    assert render_preflight(rows).startswith("🔴")
    summary = _summary(halted=True, halt_reason="drawdown",
                       balance=100.0, drawdown_pct=0.16)
    assert "RISK HALT ACTIVE" in summary
    assert "🟢" not in summary
    stats = _stats({**_OK, "equity": 84.0, "drawdown_pct": 0.16,
                    "halted": True, "halt_reason": "drawdown"})
    assert stats["halted"] is True

    # Genuine recovery below the 10% clear line: every
    # surface legitimately green/healthy again.
    snap["risk"].update(halted=False, halt_reason="",
                        halt_causes=[], equity=96.0,
                        peak_drawdown_pct=0.16)
    snap["account"].update(equity=96.0)
    rows = run_preflight(snap)
    assert {c.name: c for c in rows}["risk halt"].status == PASS
    assert render_preflight(rows).startswith("🟢")
    summary = _summary(halted=False, balance=100.0,
                       drawdown_pct=0.04)
    assert "🟢" in summary, summary
    stats = _stats({**_OK, "equity": 96.0,
                    "drawdown_pct": 0.04})
    assert stats["halted"] is False, stats
