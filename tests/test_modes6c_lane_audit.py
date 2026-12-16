"""Modes6 slice C audit: preflight/startup/health degenerate
shapes not covered rounds 1-5.

Respellings that slip the canon (soft hyphen, combining marks,
small caps), warm rows contradicting themselves in fields the
check never read, lying status/dict subclasses at the startup
gate, ancient gap sidecars, and time-only tick stamps that
fabricate a live tick for today.
"""
import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from test_preflight import _healthy

from goldenswing.live.data_health import GapTracker
from goldenswing.live.health import HealthMonitor
from goldenswing.live.preflight import FAIL, PASS, WARN, render_preflight, run_preflight
from goldenswing.live.startup import (
    _backdated_gap_start,
    align_gap_sidecars,
    initialize_engine,
)

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)  # Monday


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


# ------------------------------------------------------------- preflight
@pytest.mark.parametrize("line", [
    "watchdog de\u00adad, tasks present",       # soft hyphen
    "watchdog dea\u0301d, tasks present",       # combining acute
    "watchdog ᴅᴇᴀᴅ, tasks present",            # small caps
    "watchdog exception, tasks present",
    "watchdog traceback, tasks present",
    "watchdog not responding, tasks present",
    "watchdog unresponsive, tasks present",
    "watchdog stuck, tasks present",
    "watchdog zombie, tasks present",
    "supervisor timed out, tasks present",
    "watchdog panic, tasks present",
    "tasks present, watchdog: ✗",
    "tasks present but watchdog ain't running",
    "watchdog not found, tasks present",
])
def test_autostart_death_respellings_fail(line):
    snap = _healthy()
    snap["autostart"]["last_line"] = line
    assert _by(snap)["autostart"].status == FAIL, line


def test_autostart_honest_lines_still_pass():
    for line in ("tasks present",
                 ("GoldenSwing: was dead — started detached "
                  "(pid 42) watchdog supervisor"),
                 "watchdog tick ok, tasks present"):
        snap = _healthy()
        snap["autostart"]["last_line"] = line
        assert _by(snap)["autostart"].status == PASS, line


def test_warm_duplicate_via_combining_mark_fails():
    snap = _healthy()
    snap["warm_report"] = [
        {"playbook": "pb1", "warmed": True},
        {"playbook": "pb\u03011", "warmed": True}]
    assert _by(snap)["warmup"].status == FAIL


@pytest.mark.parametrize("row", [
    # More signals than bars scanned: the scan never ran.
    {"playbook": "pb", "warmed": True, "clock": "H1",
     "bars": 10, "signals": 9999},
    # Formation is the UP ladder: same/lower clock is no
    # formation frame at all.
    {"playbook": "pb", "warmed": True, "clock": "H1",
     "formation_tf": "H1", "bars": 500},
    {"playbook": "pb", "warmed": True, "clock": "H1",
     "formation_tf": "M1", "bars": 500},
    # Contradiction keys the check never read.
    {"playbook": "pb", "warmed": True, "error": "boom"},
    {"playbook": "pb", "warmed": True, "status": "failed"},
    {"playbook": "pb", "warmed": True, "ok": False},
])
def test_warm_row_self_contradiction_fails(row):
    snap = _healthy()
    snap["warm_report"] = [row]
    assert _by(snap)["warmup"].status == FAIL, row


def test_warm_honest_row_still_passes():
    snap = _healthy()
    snap["warm_report"] = [
        {"playbook": "pb", "warmed": True, "clock": "M15",
         "formation_tf": "H1", "bars": 500, "signals": 3,
         "reason": ""}]
    assert _by(snap)["warmup"].status == PASS


def test_frame_bars_homoglyph_duplicate_key_fails():
    snap = _healthy()
    snap["frame_bars"]["М5"] = 0  # Cyrillic М beside real M5
    assert _by(snap)["timeframes"].status == FAIL


@pytest.mark.parametrize("currency", ["not-a-currency!", "💰💰",
                                      "US", "USDX", "U1D"])
def test_account_junk_currency_warns(currency):
    snap = _healthy()
    snap["account"]["currency"] = currency
    assert _by(snap)["account"].status == WARN, currency


def test_account_honest_currency_passes():
    for currency in ("USD", "USC", "eur"):
        snap = _healthy()
        snap["account"]["currency"] = currency
        assert _by(snap)["account"].status == PASS, currency


def test_risk_balance_corrupt_or_disagreeing_warns():
    snap = _healthy()
    snap["risk"]["balance"] = "junk"
    assert _by(snap)["risk halt"].status == WARN
    snap = _healthy()
    snap["account"]["balance"] = 52.79
    snap["risk"]["balance"] = 9999.0
    assert _by(snap)["risk halt"].status == WARN
    snap = _healthy()
    snap["account"]["balance"] = 52.79
    snap["risk"]["balance"] = 52.79
    assert _by(snap)["risk halt"].status == PASS


# ---------------------------------------------------------------- health
def test_time_only_tick_stamp_is_not_live():
    wall = datetime.now(timezone.utc)
    h = HealthMonitor()
    h.note_tick(wall.strftime("%H:%M:%S"))
    assert h.tick_age_sec(wall) is None
    assert h.tick_state(wall) != "live"


def test_iso_tick_stamp_still_live():
    wall = datetime.now(timezone.utc)
    h = HealthMonitor()
    h.note_tick(wall.isoformat())
    assert h.tick_state(wall) == "live"


# --------------------------------------------------------------- startup
def _init(tmp_path, status="NOMINAL", journal=None):
    journal_path = str(tmp_path / "j.jsonl")
    if journal is not None:
        with open(journal_path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(rec) + "\n" for rec in journal)
    return initialize_engine(
        journal_path=journal_path,
        recovery=SimpleNamespace(
            monitor=SimpleNamespace(),
            startup_check=lambda p: (status, "reason")),
        gap_tracker=GapTracker(str(tmp_path / "state")),
        tracker=None, tracker_state_path=None,
        check_data_health_fn=lambda: SimpleNamespace(
            healthy=True, reason="ok", h4_gap_bars=0),
        fetch_broker_state=list,
        fetch_missing_bars=lambda a, b: ([], True),
        last_observed_price_fn=lambda: 0.0,
        recover_fn=lambda **kw: [], now=NOW)


def test_halt_str_with_lying_name_attr_blocks(tmp_path):
    class LyingStr(str):
        @property
        def name(self):
            return "NOMINAL"

    report = _init(tmp_path, status=LyingStr("HALT"))
    assert report.ready is False
    assert report.startup_status == "HALT"


def test_align_lying_dict_subclasses_refused():
    class EvilState(dict):
        def get(self, key, default=None):
            if key == "open_gap":
                return {"started_at": NOW.isoformat()}
            return default

    tracker = SimpleNamespace(_state=EvilState(open_gap=None))
    assert align_gap_sidecars(tracker, NOW) is None

    class EvilGap(dict):
        def get(self, key, default=None):
            return NOW.isoformat()

    tracker = SimpleNamespace(
        _state={"open_gap": EvilGap(started_at="junk")})
    assert align_gap_sidecars(tracker, NOW) is None


def test_align_ancient_gap_refused_recent_kept():
    tracker = SimpleNamespace(_state={"open_gap": {
        "started_at": "2020-01-01T00:00:00+00:00"}})
    assert align_gap_sidecars(tracker, NOW) is None
    tracker = SimpleNamespace(_state={"open_gap": {
        "started_at": "2026-12-01T00:00:00+00:00"}})
    assert align_gap_sidecars(tracker, NOW) is not None


def test_backdated_gap_reads_stored_int_not_lies():
    class EvilInt(int):
        def __lt__(self, other):
            return True

        def __gt__(self, other):
            return False

    health = SimpleNamespace(h4_gap_bars=EvilInt(100000))
    start = _backdated_gap_start(health, NOW)
    # Stored 100000 clamps to a year of H4 bars, never 1 bar.
    assert (NOW - start).days >= 365


def test_fifo_journal_not_ready_no_hang(tmp_path):
    fifo = tmp_path / "j.jsonl"
    os.mkfifo(fifo)
    report = initialize_engine(
        journal_path=str(fifo),
        recovery=SimpleNamespace(
            monitor=SimpleNamespace(),
            startup_check=lambda p: ("NOMINAL", "")),
        gap_tracker=GapTracker(str(tmp_path / "state")),
        tracker=None, tracker_state_path=None,
        check_data_health_fn=lambda: SimpleNamespace(healthy=True),
        fetch_broker_state=list,
        fetch_missing_bars=lambda a, b: ([], True),
        last_observed_price_fn=lambda: 0.0,
        recover_fn=lambda **kw: [], now=NOW)
    assert report.ready is False


# --------------------------------------------------- composed rehearsal
def test_owner_live_shapes_end_to_end(tmp_path):
    # Halt latched on drawdown, equity still under the clear
    # line: preflight FAILs loud with the numbers.
    snap = _healthy()
    snap["risk"].update(
        halted=True, halt_reason="drawdown",
        halt_causes=["drawdown"], day_start_balance=100.0,
        equity=84.0, peak_drawdown_pct=0.16,
        max_drawdown_pct=0.15)
    snap["account"]["equity"] = 84.0
    checks = _by(snap)
    assert checks["risk halt"].status == FAIL
    assert "HALT LATCHED" in checks["risk halt"].detail
    assert render_preflight(run_preflight(snap)).startswith("🔴")

    # Recovery: latch cleared, peak past the limit but current
    # drawdown below the clear line, mirror recipient present,
    # autostart journal present -> honest all-PASS green.
    snap = _healthy()
    snap["risk"].update(
        halted=False, halt_reason="", halt_causes=[],
        day_start_balance=100.0, equity=99.0,
        peak_drawdown_pct=0.16, max_drawdown_pct=0.15)
    snap["account"]["equity"] = 99.0
    checks = _by(snap)
    assert checks["risk halt"].status == PASS, checks["risk halt"]
    assert checks["mirror scoping"].status == PASS
    assert checks["autostart"].status == PASS
    assert render_preflight(
        run_preflight(snap)).startswith("🟢 PREFLIGHT PASSED")

    # Journal-closed / broker-open divergence blocks engine
    # start; the clearance record releases it.
    journal = [{"v": 2, "type": "reconciliation", "trade_id": "7",
                "needs_review": True,
                "event": "divergence_position_mismatch"}]
    report = _init(tmp_path, journal=journal)
    assert report.ready is False
    assert report.blocking_divergences == ["7"]
    journal.append({"v": 2, "type": "review", "trade_id": "7",
                    "event": "divergence_cleared"})
    report = _init(tmp_path, journal=journal)
    assert report.ready is True, report.ready_reason
