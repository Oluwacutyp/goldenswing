"""Risk round9 slice C: preflight/monitor/reporting/summary.

New degenerate dress beyond round8: percent/entity/leet-encoded
halt vocabulary and keys, nested halt evidence, encoded/leet
mirror-owner identity, secret-shaped halt reasons in encoded/
leet/spaced dress, boundary display dressing (14.999% -> 15.00%,
win% 99.99 -> 100.0, PF 0.9999996 -> 1.000), equity-anchor
arithmetic incoherence, generator/list-subclass containers
hiding late rows, flipping baseline/segment getters, and
SystemExit forged by rows/generators (KeyboardInterrupt must
still propagate).
"""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from test_preflight import _healthy

from goldenswing.alerts.summary import build_daily_summary
from goldenswing.execution import reporting
from goldenswing.live.monitor import (
    Baseline,
    DivergenceMonitor,
    LiveStats,
    RecoveryController,
    RecoveryState,
    Status,
)
from goldenswing.live.monitor import Check as MCheck
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    WARN,
    Check,
    render_preflight,
    run_preflight,
)

NOW = datetime.now(timezone.utc)
SECRET = "supersecretvalue123"


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def _risk(extra, acct=None):
    snap = _healthy()
    snap["risk"].update(extra)
    if acct:
        snap["account"].update(acct)
    return snap


def _close(i, pnl, **extra):
    rec = {"type": "close", "ts": NOW.isoformat(),
           "alert_id": str(i), "pnl_money": pnl,
           "r_net": 1.0 if pnl > 0 else -1.0}
    rec.update(extra)
    return rec


def _trade(i, r, **extra):
    row = {"playbook": "pb", "direction": 1, "r_net": r,
           "pnl_money": r * 10, "closed_ts": NOW.isoformat(),
           "opened_ts": NOW.isoformat(), "reason": "tp",
           "alert_id": str(i), "ticket": i, "entry": 100.0,
           "exit": 100.0 + r}
    row.update(extra)
    return row


# ------------------------------------------- encoded/leet halt vocabulary
@pytest.mark.parametrize("extra", [
    {"h4lted": True},
    {"h%61lted": True},
    {"&#104;alted": True},
    {"%2568alted": True},          # double percent-encoding
    {"status": "h41t"},
    {"status": "h%61lt"},
    {"status": "h&#97;lt"},
    {"5topped": True},
    {"d1sabled": True},
    {"detail": {"halted": True}},  # nested halt evidence
    {"evidence": [{"status": "halt"}]},
    {"detail": {"entries_enabled": False}},
])
def test_encoded_or_nested_halt_beside_not_halted_never_passes(extra):
    row = _by(_risk(extra))["risk halt"]
    assert row.status == FAIL, row


@pytest.mark.parametrize("detail", [
    "h41t latched", "h%61lt latched", "h&#97;lt latched",
    "5topped", "d1sabled", "fr0zen solid",
])
def test_encoded_halt_detail_never_renders_green(detail):
    out = render_preflight([Check("risk halt", PASS, detail)])
    assert not out.startswith("🟢"), out


@pytest.mark.parametrize("line", [
    "tasks present watchdog d34d",
    "tasks present watchdog %64ead",
    "tasks present watchdog &#100;ead",
])
def test_encoded_autostart_death_never_passes(line):
    snap = _healthy()
    snap["autostart"]["last_line"] = line
    assert _by(snap)["autostart"].status == FAIL


def test_encoded_warm_duplicate_never_passes():
    snap = _healthy()
    snap["warm_report"] = [
        {"playbook": "pb1", "warmed": True},
        {"playbook": "pb%31", "warmed": True}]
    snap["registry"] = {"total": 2, "executing": 2, "disabled": []}
    assert _by(snap)["warmup"].status == FAIL


# ------------------------------------------------- stamps in new dress
@pytest.mark.parametrize("extra", [
    {"as_0f": "2020-01-01T00:00:00+00:00"},
    {"observed_at": "2020-01-01T00:00:00+00:00"},
    {"generated_at": "2020-01-01T00:00:00+00:00"},
    {"fetched_at": "2020-01-01T00:00:00+00:00"},
    {"expires_at": "2020-01-01T00:00:00+00:00"},
    {"session_day": "2020-01-01"},
    {"as_of": Decimal(1700000000)},
    {"as_of": "1700000000"},
])
def test_stamp_new_dress_never_passes(extra):
    snap = _risk(extra)
    snap["now_iso"] = NOW.isoformat()
    assert _by(snap)["risk halt"].status in (WARN, FAIL)


# ------------------------------------------------- mirror/owner identity
@pytest.mark.parametrize("value", [
    "885836375O",                       # leet O for 0
    "8.85836375e9",                     # scientific dress
    "%38%38%35%38%33%36%33%37%35%30",  # percent digits
    "&#56;&#56;&#53;&#56;&#51;&#54;&#51;&#55;&#53;&#48;",
    hex(8858363750),
    {"id": 8858363750},                 # nested owner identity
    [8858363750],
])
def test_respelled_mirror_as_owner_never_passes(value):
    snap = _healthy()
    snap["owner_chat_id"] = value
    assert _by(snap)["mirror scoping"].status == FAIL


@pytest.mark.parametrize("key", [
    "owner_ch4t_id", "owner%5Fchat%5Fid", "owner&#95;chat&#95;id",
])
def test_encoded_owner_key_never_passes(key):
    snap = _healthy()
    snap[key] = 8858363750
    assert _by(snap)["mirror scoping"].status == FAIL


def test_genuine_owner_beside_mirror_still_passes():
    snap = _healthy()
    snap["owner_chat_id"] = 123456789
    assert _by(snap)["mirror scoping"].status == PASS


# ------------------------------------------------- secrets never rendered
@pytest.mark.parametrize("reason", [
    f"t0ken={SECRET}",
    f"token%3D{SECRET}",
    f"token&#61;{SECRET}",
    f'{{"token": "{SECRET}"}}',
    f"t o k e n {SECRET}",
    f"p@ssw0rd: {SECRET}",
])
def test_secret_halt_reason_never_rendered_preflight(reason):
    snap = _risk({"halted": True, "halt_reason": reason})
    out = render_preflight(run_preflight(snap))
    assert SECRET not in out, out
    assert out.startswith("🔴")


@pytest.mark.parametrize("reason", [
    f"token%3D{SECRET}",
    f"t o k e n {SECRET}",
    f"token&#61;{SECRET}",
])
def test_secret_halt_reason_never_rendered_summary(reason):
    out = build_daily_summary(records=[_close(1, 10.0)],
                              halted=True, halt_reason=reason)
    assert SECRET not in out, out


def test_secret_reason_never_rendered_recap():
    row = _trade(1, 2.0, reason=f"token%3D{SECRET}")
    out = reporting.render_recap_markdown(
        [row], title="t", window_label="w")
    assert SECRET not in out, out


# ------------------------------------------------- boundary dressing
def test_drawdown_14999_not_displayed_as_limit():
    snap = _risk(
        {"day_start_balance": 100000.0, "equity": 85001.0,
         "balance": 100000.0, "peak_drawdown_pct": 0.14999,
         "max_drawdown_pct": 0.15},
        acct={"equity": 85001.0, "balance": 100000.0})
    row = _by(snap)["risk halt"]
    assert row.status == WARN, row
    assert "15.00%" not in row.detail, row
    assert "14.999%" in row.detail, row


def test_summary_drawdown_14999_not_displayed_as_limit():
    out = build_daily_summary(records=[_close(1, 10.0)],
                              halted=False, balance=100.0,
                              drawdown_pct=0.14999)
    assert "15.00%" not in out, out
    assert "14.999%" in out, out
    assert "🟢" not in out


def test_win_rate_9999_never_displayed_100():
    recs = [_close(i, 10.0) for i in range(9999)]
    recs.append(_close(99999, -10.0))
    out = build_daily_summary(records=recs, halted=False,
                              balance=1000.0, drawdown_pct=0.0)
    assert "Win rate today: 100" not in out, out
    assert reporting._win_fmt(99.99) not in ("100", "100.0")
    assert reporting._win_fmt(0.01) not in ("0", "0.0")
    assert reporting._pf_fmt(0.9999996) != "1.000"


def test_streak_boundary_dress_never_passes():
    for streak in (5.999, Decimal(6), "6"):
        snap = _risk({"consecutive_losses": streak,
                      "max_consecutive_losses": 6})
        assert _by(snap)["risk halt"].status in (WARN, FAIL)


# ------------------------------------------- equity-anchor incoherence
def test_floating_pnl_incoherence_never_passes():
    snap = _risk(
        {"day_start_balance": 100.0, "equity": 99.0,
         "balance": 100.0, "floating_pnl": 5000.0,
         "peak_drawdown_pct": 0.01, "max_drawdown_pct": 0.15},
        acct={"equity": 99.0, "balance": 100.0})
    assert _by(snap)["risk halt"].status in (WARN, FAIL)


def test_margin_used_incoherence_never_passes():
    snap = _healthy()
    snap["account"].update({"equity": 100.0, "balance": 100.0,
                            "margin_free": 100.0,
                            "margin_used": 9999.0})
    assert _by(snap)["account"].status in (WARN, FAIL)


def test_recap_vitals_equity_anchor_incoherence_is_halt():
    class _Journal:
        def iter_records(self):
            return iter([])

    stats = reporting.daily_recap_image_stats(
        _Journal(), date.today(),
        vitals={"ok": True, "equity": 80.0, "balance": 100.0,
                "currency": "USD", "drawdown_pct": 0.0,
                "limit_pct": 0.15, "halted": False,
                "halt_reason": "", "day_start_balance": 100.0})
    assert stats["halted"] is True, stats


# ------------------------------------------- encoded summary/reporting rows
@pytest.mark.parametrize("status", ["%75nknown", "&#117;nknown",
                                    "%6fpen"])
def test_encoded_unbooked_close_never_green(status):
    out = build_daily_summary(records=[_close(1, 10.0,
                                              status=status)],
                              halted=False, balance=100.0,
                              drawdown_pct=0.0)
    assert "🟢" not in out, out
    assert "Win rate" not in out, out


def test_encoded_close_type_loss_not_hidden():
    recs = [_close(1, 10.0),
            {"type": "%63lose", "ts": NOW.isoformat(),
             "alert_id": "2", "pnl_money": -500.0, "r_net": -5.0}]
    out = build_daily_summary(records=recs, halted=False,
                              balance=100.0, drawdown_pct=0.0)
    assert "🟢" not in out, out
    assert "Win rate" not in out, out


def test_respelled_id_aliases_count_once_summary():
    recs = []
    for aid in ("5", "%35", "&#53;", "５"):
        rec = _close(0, 10.0)
        rec["alert_id"] = aid
        recs.append(rec)
    out = build_daily_summary(records=recs, halted=False,
                              balance=100.0, drawdown_pct=0.0)
    assert "Trades closed: 1 " in out, out


def test_respelled_id_aliases_count_once_reporting():
    rows = [_trade(1, 2.0, alert_id=aid)
            for aid in ("5", "%35", "&#53;")]
    stats = reporting._stats(rows)
    assert stats["trades"] == 1, stats


@pytest.mark.parametrize("extra", [{"status": "%6fpen"},
                                   {"outcome": "%75nknown"}])
def test_encoded_open_or_unknown_row_never_graded(extra):
    stats = reporting._stats([_trade(1, 2.0, **extra)])
    assert stats.get("win_rate") != 100.0 or \
        stats.get("needs_review"), stats


# ------------------------------------------- containers hiding late rows
def test_recap_generator_rows_not_hidden():
    def gen():
        yield _trade(1, 2.0)
        yield _trade(2, -5.0)

    out = reporting.render_recap_markdown(
        gen(), title="t", window_label="w")
    assert "Trades: 2" in out, out
    assert "Losses: 1" in out, out


def test_recap_list_subclass_stored_rows_win():
    class EvilList(list):
        def __iter__(self):
            return iter([_trade(1, 2.0)])

    evil = EvilList([_trade(2, -5.0)])
    out = reporting.render_recap_markdown(
        evil, title="t", window_label="w")
    assert "Losses: 1" in out, out
    assert "Wins: 0" in out, out


def test_monitor_segment_generator_not_consumed_away(tmp_path):
    mon = DivergenceMonitor(state_dir=str(tmp_path))
    live = LiveStats(trades=20, wins=10, total_r=2.0,
                     zones_touched=30, zones_respected=27)
    bad = MCheck("seg", 0.1, 0.5, 0.2, 0.4, 0.15, 0.45, 20,
                 segment_status="OK", escalation_eligible=True)

    def gen():
        yield bad

    status, _ = mon.check(live, segment_checks=gen())
    assert status != Status.NOMINAL


# ------------------------------------------- flipping getters
def test_monitor_flipping_baseline_never_nominal(tmp_path):
    class FlipBase(Baseline):
        def __init__(self):
            object.__setattr__(self, "n", 0)

        @property
        def zone_respect(self):
            object.__setattr__(self, "n", self.n + 1)
            return 0.85 if self.n <= 2 else 0.30

        @property
        def win_rate(self):
            return 0.40

        @property
        def avg_r(self):
            return 0.10

        @property
        def name(self):
            return "flip"

    mon = DivergenceMonitor(baseline=FlipBase(),
                            state_dir=str(tmp_path))
    live = LiveStats(trades=20, wins=8, total_r=2.0,
                     zones_touched=30, zones_respected=10)
    status, _ = mon.check(live)
    assert status == Status.HALT


def test_monitor_flipping_segment_check_never_nominal(tmp_path):
    class FlipCheck(MCheck):
        @property
        def live(self):
            object.__setattr__(self, "_reads",
                               self._reads + 1)
            return 0.1 if self._reads <= 2 else 0.9

    flip = FlipCheck.__new__(FlipCheck)
    object.__setattr__(flip, "_reads", 0)
    for _name, _value in (
            ("metric", "seg"), ("baseline", 0.5),
            ("low_95", 0.2), ("high_95", 0.4),
            ("low_99", 0.15), ("high_99", 0.45), ("n", 20),
            ("segment_status", "OK"),
            ("escalation_eligible", True)):
        object.__setattr__(flip, _name, _value)
    mon = DivergenceMonitor(state_dir=str(tmp_path))
    live = LiveStats(trades=20, wins=10, total_r=2.0,
                     zones_touched=30, zones_respected=27)
    status, _ = mon.check(live, segment_checks=[flip])
    assert status == Status.HALT


# ------------------------------------------- SystemExit forged rows
def test_render_generator_systemexit_is_fail_not_crash():
    def gen():
        yield Check("a", PASS, "ok")
        raise SystemExit(3)

    out = render_preflight(gen())
    assert out.startswith("🔴"), out


def test_render_generator_keyboardinterrupt_propagates():
    def gen():
        yield Check("a", PASS, "ok")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        render_preflight(gen())


def test_preflight_warm_generator_systemexit_is_fail():
    snap = _healthy()

    def gen():
        yield {"playbook": "pb", "warmed": True}
        raise SystemExit(3)

    snap["warm_report"] = gen()
    assert _by(snap)["warmup"].status == FAIL


def test_summary_generator_systemexit_is_unknown():
    def gen():
        yield _close(1, 10.0)
        raise SystemExit(3)

    out = build_daily_summary(records=gen(), halted=False,
                              balance=100.0, drawdown_pct=0.0)
    assert "🟢" not in out, out
    assert "unknown" in out, out


def test_reporting_evil_eq_systemexit_not_crash():
    class EvilVal:
        def __eq__(self, other):
            raise SystemExit(3)

        __hash__ = object.__hash__

    row = _trade(1, 2.0, needs_review=EvilVal())
    out = reporting.render_recap_markdown(
        [row], title="t", window_label="w")
    assert "Win%: 100" not in out, out


def test_monitor_evil_live_systemexit_is_halt(tmp_path):
    class Evil:
        @property
        def trades(self):
            raise SystemExit(3)

    mon = DivergenceMonitor(state_dir=str(tmp_path))
    status, _ = mon.check(Evil())
    assert status == Status.HALT


def test_reporting_journal_systemexit_not_crash():
    class Journal:
        def iter_records(self):
            yield {"type": "close"}
            raise SystemExit(3)

    rows = reporting.iter_paper_trades(Journal())
    assert any(r.get("needs_review") is True for r in rows)


# ------------------------------------------- recovery nested evidence
def test_recovery_probation_snapshot_halt_evidence_refused():
    with pytest.raises(ValueError):
        RecoveryState.from_dict({
            "status": "degraded", "is_probation": True,
            "probation_snapshot": {"trades": 0, "wins": 0,
                                   "total_r": 0,
                                   "halted": True}})


def test_recovery_snapshot_status_halt_refused():
    with pytest.raises(ValueError):
        RecoveryState.from_dict({
            "status": "nominal",
            "probation_snapshot": {"status": "halt"}})


def test_recovery_duplicate_json_keys_stay_halt(tmp_path):
    mon = DivergenceMonitor(state_dir=str(tmp_path))
    stamp = NOW.isoformat()
    (tmp_path / "recovery.json").write_text(
        '{"status": "halt", "halt_since": "' + stamp
        + '", "halt_timestamps": ["' + stamp
        + '"], "status": "nominal"}')
    rc = RecoveryController(mon)
    assert rc.state.status == Status.HALT
    assert rc.risk_multiplier() == 0.0


# ------------------------------------------- composed rehearsal
def test_latched_halt_every_dress_stays_fail_then_recovery_passes():
    latched = _risk({"halted": True,
                     "halt_reason": "drawdown 15%",
                     "halt_causes": ["drawdown"],
                     "day_start_balance": 100.0, "equity": 85.0,
                     "balance": 85.0, "peak_drawdown_pct": 0.15,
                     "max_drawdown_pct": 0.15},
                    acct={"equity": 85.0, "balance": 85.0})
    assert _by(latched)["risk halt"].status == FAIL
    # Every degenerate dress of "not halted" beside the latch
    # evidence stays FAIL.
    for extra in ({"h4lted": True}, {"status": "h%61lt"},
                  {"detail": {"halted": True}},
                  {"halt_causes": ["drawdown"]}):
        snap = _risk({"halted": False, **extra})
        assert _by(snap)["risk halt"].status == FAIL, extra
    # Genuine recovery: drawdown back under the clear line,
    # causes emptied, streak reset — PASSes legitimately.
    recovered = _risk(
        {"halted": False, "halt_reason": "", "halt_causes": [],
         "day_start_balance": 100.0, "equity": 96.0,
         "balance": 96.0, "peak_drawdown_pct": 0.15,
         "max_drawdown_pct": 0.15, "consecutive_losses": 0},
        acct={"equity": 96.0, "balance": 96.0})
    assert _by(recovered)["risk halt"].status == PASS
    out = render_preflight(run_preflight(recovered))
    assert out.startswith("🟢"), out
    summary = build_daily_summary(
        records=[_close(1, 10.0)], halted=False, balance=96.0,
        drawdown_pct=0.04)
    assert "🟢" in summary, summary
