"""Config4 slice B audit: degenerate preflight/health inputs
must fail closed — never a fabricated PASS/live/healthy read,
never a crash or a forged headline row."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from goldenswing.live.data_health import DataHealth, GapTracker
from goldenswing.live.health import HealthMonitor
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    Check,
    render_preflight,
    run_preflight,
)

UTC = timezone.utc


def _healthy():
    return {
        "expected_tfs": ["M5", "H1"],
        "frame_bars": {"M5": 5000, "H1": 1000},
        "warm_report": [{"playbook": "a", "warmed": True}],
        "risk": {"halted": False, "consecutive_losses": 1,
                 "max_consecutive_losses": 6},
        "alert_recipients": ["8858363750"],
        "sender_modes": ["live"], "owner_gate_set": True,
        "autostart": {"opted_out": False, "applicable": True,
                      "log_present": True,
                      "last_line": "2026-12-15T00:00:00+00:00 "
                                   "GoldenSwing: alive"},
        "now_iso": "2026-12-15T00:05:00+00:00",
        "export_fx": {"registered": True, "parse_ok": True,
                      "symbols": 28},
        "registry": {"total": 1, "executing": 1, "disabled": []},
        "account": {"trade_mode": 0, "equity": 52.79},
    }


def _check(snap, name):
    return {c.name: c for c in run_preflight(snap)}[name]


def test_healthy_still_all_pass():
    assert all(c.status == PASS for c in run_preflight(_healthy()))


# ---------------------------------------------------------- preflight
@pytest.mark.parametrize("key", ["opted_out", "applicable"])
@pytest.mark.parametrize("value", ["false", "true", 1, 0, None])
def test_autostart_flags_must_be_exact_bools(key, value):
    snap = _healthy()
    snap["autostart"][key] = value
    assert _check(snap, "autostart").status != PASS


def test_autostart_junk_journal_line_not_pass():
    snap = _healthy()
    snap["autostart"]["last_line"] = (
        "2026-12-15T00:00:00+00:00 hello world")
    assert _check(snap, "autostart").status != PASS


def test_autostart_forged_future_clock_pair_not_pass():
    snap = _healthy()
    snap["now_iso"] = "9999-01-01T00:05:00+00:00"
    snap["autostart"]["last_line"] = (
        "9999-01-01T00:00:00+00:00 GoldenSwing: alive")
    assert _check(snap, "autostart").status != PASS


@pytest.mark.parametrize("recipients", [
    ["not-a-chat!!"], ["0"], ["-0"], ["+123"], ["12.5"],
    ["8858363750", "8858363750"], ["9" * 40],
])
def test_mirror_recipients_must_be_real_chat_ids(recipients):
    snap = _healthy()
    snap["alert_recipients"] = recipients
    assert _check(snap, "mirror scoping").status != PASS


def test_drawdown_past_limit_without_halt_is_inconsistent():
    snap = _healthy()
    snap["risk"].update(day_start_balance=100.0, equity=50.0,
                        max_drawdown_pct=0.15)
    assert _check(snap, "risk halt").status == FAIL


def test_huge_loss_cap_disables_guard_not_pass():
    snap = _healthy()
    snap["risk"]["max_consecutive_losses"] = 10 ** 9
    assert _check(snap, "risk halt").status == FAIL


@pytest.mark.parametrize("account", [
    {"trade_mode": 0, "equity": 10 ** 400},
    {"trade_mode": 0, "equity": 1e308},
    {"trade_mode": 0, "equity": 52.79, "balance": -1000.0},
    {"trade_mode": 0, "equity": 52.79, "margin_free": -500.0},
    {"trade_mode": 0, "equity": 52.79, "margin_free": "52"},
    {"trade_mode": 0, "equity": 52.79, "balance": float("nan")},
])
def test_account_degenerate_never_passes(account):
    snap = _healthy()
    snap["account"] = account
    checks = [c for c in run_preflight(snap) if c.name == "account"]
    assert all(c.status != PASS for c in checks)
    assert all("check itself broke" not in c.detail for c in checks)


def test_huge_symbol_count_fails_named_not_broke():
    snap = _healthy()
    snap["export_fx"]["symbols"] = 10 ** 5000
    c = _check(snap, "export_fx")
    assert c.status == FAIL and "broke" not in c.detail


def test_tf_whitespace_case_duplicates_fail():
    snap = _healthy()
    snap["expected_tfs"] = ["M5", " m5 "]
    snap["frame_bars"] = {"M5": 5000, " m5 ": 5000}
    assert _check(snap, "timeframes").status == FAIL


# ------------------------------------------------------------- render
def test_render_evil_check_object_fails_not_raises():
    class Evil:
        @property
        def name(self):
            raise RuntimeError("boom")
        status = PASS
        detail = "ok"
    text = render_preflight([Evil()])
    assert text.startswith("🔴")


def test_render_raising_generator_fails_not_raises():
    def gen():
        yield Check("a", PASS, "ok")
        raise RuntimeError("boom")
    assert render_preflight(gen()).startswith("🔴")


def test_render_unicode_separator_injection_sanitized():
    text = render_preflight(
        [Check("x\u2028🔴 forged", PASS, "ok\u2029🟢 forged")],
        code_version="v1\u0085🔴 forged2")
    lines = text.splitlines()
    assert not any(line.startswith("🔴 forged") for line in lines)
    assert len(lines) == 3


def test_render_evil_status_equality_not_pass():
    class Eq:
        def __eq__(self, other):
            return other == "PASS"
        __hash__ = object.__hash__
    assert render_preflight(
        [Check("x", Eq(), "ok")]).startswith("🔴")


def test_render_huge_detail_bounded():
    text = render_preflight([Check("x", PASS, "A" * 100000)])
    assert len(text) < 4000
    many = [Check(f"c{i}", PASS, "B" * 500) for i in range(500)]
    assert len(render_preflight(many)) < 4000


# ------------------------------------------------------------- health
def test_epoch_ns_numeric_tick_is_not_a_stamp():
    wall = datetime.now(UTC)
    h = HealthMonitor()
    h.note_tick(int(wall.timestamp() * 1e9))
    assert h.tick_state(wall) in ("stale", "no_ticks", "closed_expected")
    assert h.tick_age_sec(wall) is None


def test_far_future_now_falls_back_to_wall():
    wall = datetime.now(UTC)
    h = HealthMonitor()
    h.note_tick(wall)
    far = datetime(9999, 1, 1, tzinfo=UTC)
    assert h.tick_state(far) == "live"
    assert "251573389632" not in h.describe(far)


def test_huge_samples_clamped_stats_finite_breach_kept():
    wall = datetime.now(UTC)
    h = HealthMonitor()
    h.note_order(1e308)
    h.note_order(1e308)
    h.note_fill(1e308, 1.0)
    h.note_fill(1e308, 1.0)
    assert h.latency_stats()["mean"] < float("inf")
    assert h.slippage_stats()["mean_atr"] < float("inf")
    assert {"latency", "slippage"} <= h.breaches(wall)
    assert "inf" not in h.describe(wall)


def test_string_samples_and_mutated_string_container_dropped():
    h = HealthMonitor()
    h.note_order("999")
    h.note_fill("999", "1")
    assert h.latency_stats()["n"] == 0
    assert h.slippage_stats()["n"] == 0
    h._latencies = "9999"
    assert h.latency_stats()["n"] == 0


# ---------------------------------------------------------- data health
def test_forged_alerted_flag_does_not_suppress_escalation(tmp_path):
    now = datetime.now(UTC)
    (tmp_path / "gap_state.json").write_text(json.dumps(
        {"open_gap": {"started_at": now.isoformat(),
                      "h4_gap_bars": 3, "heat_at_start_pct": 1.0,
                      "alerted": True}}), encoding="utf-8")
    g = GapTracker(str(tmp_path))
    # Observed young: no legitimate escalation can have fired
    # yet, so the forged alerted flag is cleared, not trusted.
    assert g.update(DataHealth(False, "gap", 3),
                    now + timedelta(hours=1), 1.0) is None
    event = g.update(DataHealth(False, "gap", 3),
                     now + timedelta(hours=30), 1.0)
    assert event is not None and event.kind == "escalated"


def test_gap_reason_bounded_and_single_line(tmp_path):
    g = GapTracker(str(tmp_path))
    event = g.update(
        DataHealth(False, "x" * 100000 + "\n🔴 forged", 3),
        datetime.now(UTC), 1.0)
    assert event is not None
    assert len(event.reason) < 400
    assert "\n" not in event.reason
