"""Startup preflight: each live defect class, simulated, must
fail loud; a healthy startup passes; render is verdict-first
with zero rows collapsed."""
from goldenswing.alerts.telegram import mirror_worthy
from goldenswing.live.preflight import FAIL, PASS, WARN, render_preflight, run_preflight


def _healthy():
    return {
        "expected_tfs": ["M5", "M15", "H1", "H4", "D1"],
        "frame_bars": {"M5": 5000, "M15": 2000, "H1": 1000,
                       "H4": 500, "D1": 300},
        "warm_report": [{"playbook": f"pb{i}", "warmed": True}
                        for i in range(65)],
        "risk": {"halted": False, "halt_reason": "",
                 "consecutive_losses": 1,
                 "max_consecutive_losses": 6},
        "alert_recipients": ["8858363750"],
        "sender_modes": ["live"],
        "owner_gate_set": True,
        "autostart": {"opted_out": False, "applicable": True,
                      "log_present": True,
                      "last_line": "tasks present"},
        "export_fx": {"registered": True, "parse_ok": True,
                      "symbols": 28},
        "registry": {"total": 65, "executing": 65, "disabled": []},
        "account": {"trade_mode": 0, "equity": 52.79},
    }


def _by_name(checks):
    return {c.name: c for c in checks}


def test_healthy_startup_all_pass():
    checks = run_preflight(_healthy())
    assert all(c.status == PASS for c in checks), checks
    text = render_preflight(checks, code_version="abc123")
    assert text.startswith("🟢 PREFLIGHT PASSED")
    assert "0 warn, 0 fail" in text


def test_empty_tf_starvation_fails_loud():
    snap = _healthy()
    snap["frame_bars"]["M15"] = 0
    c = _by_name(run_preflight(snap))["timeframes"]
    assert c.status == FAIL and "M15" in c.detail


def test_not_warmed_playbook_fails():
    snap = _healthy()
    snap["warm_report"][3] = {"playbook": "qm_m15", "warmed": False}
    c = _by_name(run_preflight(snap))["warmup"]
    assert c.status == FAIL and "qm_m15" in c.detail


def test_stale_halt_latch_fails_with_reason():
    snap = _healthy()
    snap["risk"].update(halted=True,
                        halt_reason="6 consecutive losses")
    c = _by_name(run_preflight(snap))["risk halt"]
    assert c.status == FAIL and "6 consecutive" in c.detail


def test_mirror_predicate_scoping():
    assert mirror_worthy("MT5 engine started") is False
    assert mirror_worthy("⚠️ feed stale") is False
    assert mirror_worthy("GOLD · BUY") is True
    assert mirror_worthy("MT5 CLOSE ticket 1") is True
    assert mirror_worthy("✅ TAKE — ob LONG") is True
    assert mirror_worthy("📅 daily recap", has_chart=True) is False
    snap = _healthy()
    snap["alert_recipients"] = []
    c = _by_name(run_preflight(snap))["mirror scoping"]
    assert c.status == WARN


def test_no_sender_and_outbox_fail():
    snap = _healthy()
    snap["sender_modes"] = []
    assert _by_name(run_preflight(snap))["telegram"].status == FAIL
    snap["sender_modes"] = ["outbox"]
    assert _by_name(run_preflight(snap))["telegram"].status == FAIL


def test_autostart_missing_journal_fails_optout_warns():
    snap = _healthy()
    snap["autostart"]["log_present"] = False
    assert _by_name(run_preflight(snap))["autostart"].status == FAIL
    snap["autostart"].update(log_present=True, opted_out=True)
    assert _by_name(run_preflight(snap))["autostart"].status == WARN


def test_export_fx_unregistered_fails():
    snap = _healthy()
    snap["export_fx"] = {"registered": False}
    assert _by_name(run_preflight(snap))["export_fx"].status == FAIL


def test_zero_executing_and_live_account():
    snap = _healthy()
    snap["registry"]["executing"] = 0
    snap["account"] = {"trade_mode": 2, "equity": 100.0}
    checks = _by_name(run_preflight(snap))
    assert checks["registry"].status == FAIL
    assert checks["account"].status == WARN
    text = render_preflight(run_preflight(snap))
    assert text.startswith("🔴 PREFLIGHT FAILED")
    assert "🔴 registry" in text and "🟡 account" in text


def test_every_earner_has_set_frames_contract():
    """Regression: fvg_limit_h4 shipped without set_frames;
    warmup AttributeError = engine FAILED TO START (6fce2bc)."""
    from goldenswing.execution.mt5_runner import MT5Runner
    for name, (cls, _clock) in MT5Runner._EARNERS.items():
        assert hasattr(cls(), "set_frames"), name


def test_broken_snapshot_never_silent_pass():
    checks = run_preflight({})
    assert not any(c.status == PASS and not c.detail
                   for c in checks)
    assert any(c.status in (WARN, FAIL) for c in checks)
