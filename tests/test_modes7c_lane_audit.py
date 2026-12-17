"""Modes7 slice C audit: preflight/startup/health degenerate
shapes beyond round6.

Respelled duplicate keys in the sections round6 did not cover,
autostart death vocabulary that still read PASS, PASS rows
detailing a halt, secrets riding rendered verdicts, lying
status objects / sample containers, invalid-offset tick stamps
reading live, duplicate keys in gap sidecars, and a FIFO /
forged-ended data_gaps log at the startup gate.
"""
import json
import os
from collections import deque
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from test_preflight import _healthy

from goldenswing.execution.startup_gate import run_startup_gate
from goldenswing.live.data_health import GapTracker
from goldenswing.live.health import HealthMonitor
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    WARN,
    Check,
    render_preflight,
    run_preflight,
)
from goldenswing.live.startup import initialize_engine

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)  # Monday
SECRET = "SECRETVALUE123456"


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


def _config():
    return {
        "allow_live": False, "paused": False, "news_pause_enabled": True,
        "entry_gates_enabled": True, "startup_gate_enabled": True,
        "hierarchy_required": True, "hot_scalp_live_enabled": True,
        "risk_pct": 0.01, "max_daily_trades": 10, "max_hourly_trades": 5,
        "max_positions": 3, "friday_close_hour": 20,
        "friday_close_action": "close", "margin_shield_pct": 40.0,
        "margin_buffer_pct": 5.0, "poll_interval_seconds": 30.0}


# ------------------------------------------------------------- preflight
@pytest.mark.parametrize("mutate,name", [
    (lambda s: s["autostart"].update({"opted_оut": True}),
     "autostart"),
    (lambda s: s["autostart"].update({"log_presеnt": False}),
     "autostart"),
    (lambda s: s["registry"].update({"executіng": 0}), "registry"),
    (lambda s: s["export_fx"].update({"regіstered": False}),
     "export_fx"),
    (lambda s: s["warm_report"][0].update({"wаrmed": False}),
     "warmup"),
    (lambda s: s["warm_report"][0].update({"errоr": "boom"}),
     "warmup"),
    (lambda s: s.update({"autоstart": {"opted_out": True}}),
     "autostart"),
    (lambda s: s.update({"regіstry": {"total": 65,
                                       "executing": 0}}),
     "registry"),
    (lambda s: s.update({"warm_repоrt": [
        {"playbook": "x", "warmed": False}]}), "warmup"),
    (lambda s: s.update({"expоrt_fx": {"registered": False}}),
     "export_fx"),
])
def test_respelled_duplicate_keys_never_pass(mutate, name):
    snap = _healthy()
    mutate(snap)
    assert _by(snap)[name].status != PASS


@pytest.mark.parametrize("line", [
    "tasks present, watchdog paused",
    "tasks present, watchdog halted",
    "tasks present, watchdog suspended",
    "tasks present, watchdog asleep",
    "tasks present, heartbeat lost",
    "tasks present, watchdog broken",
    "tasks present, supervisor vanished",
    "tasks present, watchdog not working",
    "tasks present, watchdog disappeared",
    "tasks present, supervisor sleeping",
])
def test_autostart_death_vocabulary_fails(line):
    snap = _healthy()
    snap["autostart"]["last_line"] = line
    assert _by(snap)["autostart"].status == FAIL, line


@pytest.mark.parametrize("detail", [
    "HALTED: drawdown",
    "halt: latched",
    "drawdown halt in effect",
    "entries BLOCKED",
    "kill switch active",
    "not ready",
    "hаlt latched",
])
def test_pass_row_detailing_halt_never_green(detail):
    text = render_preflight([Check("risk halt", PASS, detail)])
    assert not text.startswith("🟢"), detail


def test_pass_row_honest_negations_stay_green():
    for detail in ("not halted, loss streak 1",
                   "no halt latched, streak 0",
                   "65/65 executing"):
        text = render_preflight([Check("risk halt", PASS, detail)])
        assert text.startswith("🟢"), detail


def test_render_redacts_secrets_everywhere():
    snap = _healthy()
    snap["autostart"]["last_line"] = f"tasks present token={SECRET}"
    assert SECRET not in render_preflight(run_preflight(snap))
    text = render_preflight(
        [Check("account", PASS, f"demo api_key={SECRET}")],
        code_version=f"Bearer {SECRET}")
    assert SECRET not in text
    bot = "123456789:AAE" + "x" * 30
    assert bot not in render_preflight(
        [Check("account", PASS, f"demo {bot}")])


@pytest.mark.parametrize("key", [
    "api-key", "apiKey", "bot-token", "passwd", "auth_token",
    "private_key", "credential", "access_token", "client_secret",
    "telegram_token",
])
def test_config_secret_respellings_fail(key):
    snap = _healthy()
    snap["config"] = _config()
    snap["config"][key] = SECRET
    assert _by(snap)["config"].status == FAIL, key
    assert SECRET not in render_preflight(run_preflight(snap))


def test_config_honest_still_passes():
    snap = _healthy()
    snap["config"] = _config()
    assert _by(snap)["config"].status == PASS
    # Hot-scalp sleeve OFF is not honest-pass: it WARNs named
    # (config7b), so the honest fixture keeps it on.
    snap["config"]["hot_scalp_live_enabled"] = False
    row = _by(snap)["config"]
    assert row.status == WARN and "hot_scalp" in row.detail


@pytest.mark.parametrize("row", [
    {"playbook": "pb", "warmed": True, "failed": True},
    {"playbook": "pb", "warmed": True, "halted": True},
    {"playbook": "pb", "warmed": True, "blocked": True},
])
def test_warm_row_contradiction_keys_fail(row):
    snap = _healthy()
    snap["warm_report"] = [row]
    assert _by(snap)["warmup"].status == FAIL, row


def test_account_epsilon_leverage_warns():
    snap = _healthy()
    snap["account"].update(leverage=1e-9, currency="USD")
    assert _by(snap)["account"].status == WARN
    snap["account"]["leverage"] = 2000
    assert _by(snap)["account"].status == PASS


def test_config_epsilon_margin_warns():
    snap = _healthy()
    snap["config"] = _config()
    snap["config"]["margin_shield_pct"] = 5e-324
    assert _by(snap)["config"].status == WARN


def test_render_flipping_row_read_once():
    # TOCTOU: a row mutated after it is read cannot rewrite
    # the verdict already taken from it, and vice versa.
    row = Check("account", PASS, "demo")

    def gen():
        yield row
        row.status = FAIL
        yield Check("registry", PASS, "65/65 executing")

    assert render_preflight(gen()).startswith("🟢")


# ---------------------------------------------------------------- health
def test_health_lying_sample_containers_read_stored():
    class EvilList(list):
        def __iter__(self):
            return iter([0.1])

    class EvilDeque(deque):
        def __iter__(self):
            return iter([0.1])

    for evil in (EvilList([99.0]), EvilDeque([99.0])):
        h = HealthMonitor()
        h._latencies = evil
        assert h.latency_stats()["max"] == 99.0
        assert "latency" in h.breaches(NOW)


def test_health_invalid_offset_stamp_not_live():
    wall = datetime.now(timezone.utc)
    crafted = (wall + timedelta(hours=1)).strftime(
        "%Y-%m-%dT%H:%M:%S+00:60")
    h = HealthMonitor()
    h.note_tick(crafted)
    assert h.tick_state(wall) != "live"
    fullwidth = wall.isoformat().translate(
        str.maketrans("0123456789", "０１２３４５６７８９"))
    h = HealthMonitor()
    h.note_tick(fullwidth)
    assert h.tick_state(wall) != "live"
    h = HealthMonitor()
    h.note_tick(wall.isoformat())
    assert h.tick_state(wall) == "live"


# --------------------------------------------------------------- startup
def _init(tmp_path, status="NOMINAL", journal=None, reason="r",
          recover_fn=None, alerts=None):
    journal_path = str(tmp_path / "j.jsonl")
    if journal is not None:
        with open(journal_path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in journal)
    return initialize_engine(
        journal_path=journal_path,
        recovery=SimpleNamespace(
            monitor=SimpleNamespace(),
            startup_check=lambda p: (status, reason)),
        gap_tracker=GapTracker(str(tmp_path / "state")),
        tracker=None, tracker_state_path=None,
        check_data_health_fn=lambda: SimpleNamespace(
            healthy=True, reason="ok", h4_gap_bars=0),
        fetch_broker_state=list,
        fetch_missing_bars=lambda a, b: ([], True),
        last_observed_price_fn=lambda: 0.0,
        on_alert=(alerts.append if alerts is not None else None),
        recover_fn=recover_fn or (lambda **kw: []), now=NOW)


def test_lying_status_object_blocks(tmp_path):
    class StrHalt:
        name = "NOMINAL"

        def __str__(self):
            return "HALT"

    class ValueHalt:
        name = "NOMINAL"
        value = "halt"

    for status in (StrHalt(), ValueHalt()):
        report = _init(tmp_path, status=status)
        assert report.ready is False, status


def test_honest_enum_status_still_ready(tmp_path):
    from goldenswing.live.monitor import Status
    report = _init(tmp_path, status=Status.NOMINAL)
    assert report.ready is True, report.ready_reason
    report = _init(tmp_path, status=Status.HALT)
    assert report.ready is False


@pytest.mark.parametrize("event", [
    "divergencе_position_mismatch",
    "divergence-position-mismatch",
    "divergence position mismatch",
])
def test_respelled_divergence_blocks(tmp_path, event):
    journal = [{"v": 2, "type": "reconciliation", "trade_id": "7",
                "needs_review": True, "event": event}]
    report = _init(tmp_path, journal=journal)
    assert report.ready is False, event
    assert report.blocking_divergences == ["7"]


def test_lying_trades_closed_blocks(tmp_path):
    class EvilList(list):
        def __iter__(self):
            return iter(["forged"])

    rep = SimpleNamespace(trades_closed=EvilList(["real"]))
    report = _init(
        tmp_path,
        recover_fn=lambda **kw: [("2026-12-01", None, rep)])
    assert report.ready is False


def test_startup_secret_reason_redacted(tmp_path):
    alerts = []
    report = _init(tmp_path, status="HALT",
                   reason=f"halted token={SECRET}",
                   alerts=alerts)
    assert report.ready is False
    assert SECRET not in report.ready_reason
    assert SECRET not in report.startup_reason
    assert all(SECRET not in a for a in alerts)


# ------------------------------------------------------------ data_health
@pytest.mark.parametrize("content", [
    ('{"open_gap":{"started_at":"2026-12-14T00:00:00+00:00"},'
    '"open_gap":null}'),
    ('{"open_gap":null,"open_gаp":'
    '{"started_at":"2026-12-14T00:00:00+00:00"}}'),
    ('{"open_gap":{"started_at":"2020-01-01T00:00:00+00:00",'
    '"started_at":"2026-12-14T00:00:00+00:00"}}'),
    ('{"open_gap":{"started_at":"2026-12-14T00:00:00+00:00",'
    '"started_аt":"2020-01-01T00:00:00+00:00"}}'),
])
def test_gap_state_duplicate_keys_quarantined(tmp_path, content):
    (tmp_path / "gap_state.json").write_text(content)
    tracker = GapTracker(str(tmp_path))
    assert tracker._state == {"open_gap": None}
    quarantined = [p for p in tmp_path.iterdir()
                   if "corrupt" in p.name or "quarantine" in p.name]
    assert quarantined or tracker.state_error, content


def test_gap_state_fifo_no_hang_named(tmp_path):
    os.mkfifo(tmp_path / "gap_state.json")
    tracker = GapTracker(str(tmp_path))
    assert tracker._state == {"open_gap": None}
    assert tracker.state_error


def test_gap_state_honest_open_gap_kept(tmp_path):
    (tmp_path / "gap_state.json").write_text(json.dumps(
        {"open_gap": {"started_at": "2026-12-14T00:00:00+00:00",
                      "h4_gap_bars": 2, "heat_at_start_pct": 1.0,
                      "alerted": False}}))
    tracker = GapTracker(str(tmp_path))
    assert tracker._state["open_gap"]["h4_gap_bars"] == 2


# ---------------------------------------------------------- startup_gate
def _frame(end, freq):
    idx = pd.date_range(end=end, periods=5, freq=freq, tz="UTC")
    return pd.DataFrame({"close": [2000.0] * 5}, index=idx)


def _gate(tmp_path, executor=None):
    journal = tmp_path / "mt5_journal.jsonl"
    if not journal.exists():
        journal.write_text("")
    frames = {"H1": _frame("2026-12-14 11:00", "h"),
              "H4": _frame("2026-12-14 08:00", "4h"),
              "D1": _frame("2026-12-13 00:00", "D")}
    return run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=260101,
        executor=executor or SimpleNamespace(
            positions=lambda s=None: []),
        frames=frames, now=NOW)


def test_gate_gaps_fifo_blocks_no_hang(tmp_path):
    gate = tmp_path / "startup_gate"
    gate.mkdir()
    os.mkfifo(gate / "data_gaps.jsonl")
    verdict = _gate(tmp_path)
    assert verdict.ready is False
    assert verdict.block_reason


@pytest.mark.parametrize("line", [
    ('{"kind":"note","kind":"ended",'
    '"started_at":"2026-12-01T00:00:00+00:00",'
    '"ended_at":"2026-12-02T00:00:00+00:00"}'),
    ('{"kind":"ended","started_at":"2099-01-01T00:00:00+00:00",'
    '"ended_at":"2099-01-02T00:00:00+00:00"}'),
    ('{"kind":"ended","started_at":"2020-01-01T00:00:00+00:00",'
    '"ended_at":"2020-01-02T00:00:00+00:00"}'),
])
def test_gate_forged_ended_gap_no_marker(tmp_path, line):
    gate = tmp_path / "startup_gate"
    gate.mkdir()
    (gate / "data_gaps.jsonl").write_text(line + "\n")
    verdict = _gate(tmp_path)
    assert verdict.ready is False, line
    gate_journal = gate / "gate_journal.jsonl"
    text = (gate_journal.read_text()
            if gate_journal.exists() else "")
    assert "reconnection_complete" not in text


def test_gate_honest_ended_gap_recovers(tmp_path):
    gate = tmp_path / "startup_gate"
    gate.mkdir()
    (gate / "data_gaps.jsonl").write_text(
        '{"kind":"ended","started_at":"2026-12-01T00:00:00+00:00",'
        '"ended_at":"2026-12-02T00:00:00+00:00"}\n')
    verdict = _gate(tmp_path)
    assert verdict.ready is True, verdict.headline
    assert verdict.report.gaps_recovered


def test_gate_secret_exception_redacted(tmp_path):
    def boom(symbol=None):
        raise RuntimeError(f"broker token={SECRET}")

    verdict = _gate(tmp_path, SimpleNamespace(positions=boom))
    assert verdict.ready is False
    assert SECRET not in verdict.headline
    assert all(SECRET not in line for line in verdict.lines)
    assert SECRET not in (verdict.block_reason or "")


# --------------------------------------------------- composed rehearsal
def test_halt_recovery_divergence_and_forged_twin(tmp_path):
    # Halt latched: preflight FAILs, startup refuses.
    snap = _healthy()
    snap["risk"].update(halted=True, halt_reason="drawdown",
                        halt_causes=["drawdown"])
    assert _by(snap)["risk halt"].status == FAIL
    assert render_preflight(run_preflight(snap)).startswith("🔴")
    assert _init(tmp_path, status="HALT").ready is False

    # Genuine recovery: latch cleared, honest snapshot green,
    # engine ready.
    snap = _healthy()
    assert render_preflight(
        run_preflight(snap)).startswith("🟢 PREFLIGHT PASSED")
    assert _init(tmp_path).ready is True

    # Divergence (respelled) blocks again.
    journal = [{"v": 2, "type": "reconciliation", "trade_id": "7",
                "needs_review": True,
                "event": "divergencе_position_mismatch"}]
    assert _init(tmp_path, journal=journal).ready is False

    # Forged twin: respelled duplicate keys + a PASS row
    # detailing the halt + a lying status object never PASSes.
    forged = _healthy()
    forged["registry"]["executіng"] = 0
    forged["autostart"]["opted_оut"] = True
    assert not render_preflight(
        run_preflight(forged)).startswith("🟢")
    assert not render_preflight(
        [Check("risk halt", PASS, "HALTED: drawdown")]
    ).startswith("🟢")

    class LyingStatus:
        name = "NOMINAL"

        def __str__(self):
            return "HALT"

    assert _init(tmp_path, status=LyingStatus()).ready is False
