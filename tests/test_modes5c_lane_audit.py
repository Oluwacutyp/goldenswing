"""Modes5 slice C audit: preflight/startup/startup_gate/health
degenerate shapes not covered rounds 1-4.

Composed lies: each field sane alone, together impossible;
journal encodings that slip the tail-scan prefilter; unknown
startup status read as ready; junk caller shapes (magic/symbol/
positions) filtering the divergence scan blind.
"""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from test_preflight import _healthy

from goldenswing.execution.startup_gate import run_startup_gate
from goldenswing.live.data_health import GapTracker
from goldenswing.live.health import HealthMonitor
from goldenswing.live.preflight import FAIL, PASS, WARN, run_preflight
from goldenswing.live.startup import initialize_engine

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)  # Monday
MAGIC = 260101


def _by(snap):
    return {c.name: c for c in run_preflight(snap)}


# ------------------------------------------------------------- preflight
def test_halted_flag_absent_is_unproven_not_pass():
    snap = _healthy()
    del snap["risk"]["halted"]
    assert _by(snap)["risk halt"].status == WARN


@pytest.mark.parametrize("risk", [
    {"day_start_balance": 100, "equity": 99,
     "max_drawdown_pct": 0},
    {"day_start_balance": -100, "equity": 1,
     "max_drawdown_pct": 0.15},
    {"day_start_balance": 0, "equity": 1,
     "max_drawdown_pct": 0.15},
    {"day_start_balance": "100", "equity": 1,
     "max_drawdown_pct": 0.15},
    {"day_start_balance": 100, "equity": "junk",
     "max_drawdown_pct": 0.15},
])
def test_risk_drawdown_inputs_corrupt_never_pass(risk):
    snap = _healthy()
    snap["risk"].update(risk)
    assert _by(snap)["risk halt"].status != PASS


def test_margin_free_above_equity_is_inconsistent():
    snap = _healthy()
    snap["account"].update(balance=10.0, margin_free=99999.0)
    assert _by(snap)["account"].status != PASS
    snap = _healthy()
    snap["account"].update(balance=52.79, margin_free=52.79)
    assert _by(snap)["account"].status == PASS


@pytest.mark.parametrize("line", [
    "tasks NOT present",
    "watchdog stopped, tasks present",
    "tasks present but watchdog dead",
    "tasks present but disabled",
    "no watchdog tick, tasks present",
    "supervisor exited, tasks present",
])
def test_autostart_negation_lines_fail(line):
    snap = _healthy()
    snap["autostart"]["last_line"] = line
    assert _by(snap)["autostart"].status == FAIL, line


def test_autostart_recovery_line_still_passes():
    snap = _healthy()
    snap["autostart"]["last_line"] = (
        "GoldenSwing: was dead — started detached (pid 42) "
        "watchdog supervisor")
    assert _by(snap)["autostart"].status == PASS


def test_warm_and_disabled_case_duplicates_fail():
    snap = _healthy()
    snap["warm_report"] = [
        {"playbook": "PB1", "warmed": True},
        {"playbook": " pb1 ", "warmed": True}]
    assert _by(snap)["warmup"].status == FAIL
    snap = _healthy()
    snap["registry"].update(disabled=["Alpha", " alpha "])
    assert _by(snap)["registry"].status == FAIL


def test_duplicate_sender_modes_warn():
    snap = _healthy()
    snap["sender_modes"] = ["live", "LIVE"]
    assert _by(snap)["telegram"].status == WARN


# ---------------------------------------------------------------- health
@pytest.mark.parametrize("value", [2, -1, 0.5, -0.0 + 2.0])
def test_market_open_junk_numeric_is_unknown(value):
    h = HealthMonitor()
    h.note_market_open(value)
    assert h.market_open_state is None


def test_market_open_exact_numeric_still_reads():
    h = HealthMonitor()
    h.note_market_open(1)
    assert h.market_open_state is True
    h.note_market_open(0)
    assert h.market_open_state is False


# - startup.py
def _init(tmp_path, status="NOMINAL", recovery="default",
          gap_tracker="default", now=None, recover_fn=None):
    if recovery == "default":
        recovery = SimpleNamespace(
            monitor=SimpleNamespace(),
            startup_check=lambda p: (status, "reason"))
    if gap_tracker == "default":
        gap_tracker = GapTracker(str(tmp_path))
    return initialize_engine(
        journal_path=str(tmp_path / "j.jsonl"), recovery=recovery,
        gap_tracker=gap_tracker, tracker=None,
        tracker_state_path=None,
        check_data_health_fn=lambda: SimpleNamespace(
            healthy=True, reason="ok", h4_gap_bars=0),
        fetch_broker_state=list,
        fetch_missing_bars=lambda a, b: ([], True),
        last_observed_price_fn=lambda: 0.0,
        recover_fn=recover_fn or (lambda **kw: []),
        now=now or NOW)


@pytest.mark.parametrize("status", [None, "GARBAGE", 123,
                                    SimpleNamespace(name=None),
                                    SimpleNamespace(name="")])
def test_unknown_startup_status_blocks_not_ready(tmp_path, status):
    report = _init(tmp_path, status=status)
    assert report.ready is False
    assert "status" in report.ready_reason.lower()


@pytest.mark.parametrize("status", ["NOMINAL", "WATCH", "DEGRADED",
                                    SimpleNamespace(name="nominal")])
def test_known_non_halt_status_still_ready(tmp_path, status):
    assert _init(tmp_path, status=status).ready is True


def test_junk_recovery_and_gap_tracker_report_not_raise(tmp_path):
    assert _init(tmp_path, recovery=None).ready is False
    assert _init(tmp_path, recovery=SimpleNamespace()).ready is False
    assert _init(tmp_path, gap_tracker=None).ready is False


def test_future_now_blocks_not_ready(tmp_path):
    future = datetime.now(timezone.utc) + timedelta(days=365)
    assert _init(tmp_path, now=future).ready is False


def test_recovered_junk_trades_closed_blocks(tmp_path):
    def recover(**kw):
        return [("2026-12-14T00:00:00+00:00", None,
                 SimpleNamespace(trades_closed="111"))]
    assert _init(tmp_path, recover_fn=recover).ready is False


# ---------------------------------------------------------- startup_gate
def _frame(last_open, freq):
    idx = pd.date_range(end=last_open, periods=5, freq=freq, tz="UTC")
    return pd.DataFrame({"close": [2000.0] * 5}, index=idx)


def _frames():
    return {"H1": _frame("2026-12-14 11:00", "h"),
            "H4": _frame("2026-12-14 08:00", "4h"),
            "D1": _frame("2026-12-13 00:00", "D")}


class _Executor:
    def __init__(self, positions=()):
        self._positions = positions

    def positions(self, symbol=None):
        return self._positions


def _pos(ticket=111, magic=MAGIC, volume=0.01):
    return SimpleNamespace(ticket=ticket, magic=magic,
                           volume=volume, symbol="XAUUSD")


def _gate(tmp_path, lines, positions=(), **over):
    journal = tmp_path / "mt5_journal.jsonl"
    journal.write_text("".join(line + "\n" for line in lines))
    kw = {"journal_path": journal, "symbol": "XAUUSD",
          "magic": MAGIC, "executor": _Executor(positions),
          "frames": _frames(), "now": NOW}
    kw.update(over)
    return run_startup_gate(**kw)


_CLOSE = json.dumps({"type": "close", "ticket": 111})


@pytest.mark.parametrize("line", [
    '{"type":"Close","ticket":111}',
    '{"type":" CLOSE ","ticket":111}',
    '{"type":"cl\\u006fse","ticket":111}',
])
def test_gate_close_record_encodings_still_diverge(tmp_path, line):
    verdict = _gate(tmp_path, [line], [_pos()])
    assert verdict.ready is False, verdict.headline


@pytest.mark.parametrize("line", [
    '{"type":"close","ticket":"111"}',
    '{"type":"close","ticket":111.5}',
    '{"type":"close","ticket":true}',
    '{"type":"close","ticket":111',  # complete line, torn JSON
])
def test_gate_unreadable_close_line_blocks(tmp_path, line):
    verdict = _gate(tmp_path, [line], [_pos()])
    assert verdict.ready is False, verdict.headline


def test_gate_torn_final_line_alone_still_passes(tmp_path):
    journal = tmp_path / "mt5_journal.jsonl"
    journal.write_text(_CLOSE + "\n" + '{"type":"clo')
    verdict = run_startup_gate(
        journal_path=journal, symbol="XAUUSD", magic=MAGIC,
        executor=_Executor(), frames=_frames(), now=NOW)
    assert verdict.ready is True, verdict.headline


@pytest.mark.parametrize("over", [
    {"magic": -5}, {"magic": 0}, {"magic": 2 ** 40},
    {"symbol": " XAUUSD "}, {"symbol": "XAU USD"},
    {"symbol": "XAUUSD\nforged"}, {"symbol": ""},
])
def test_gate_junk_magic_or_symbol_blocks(tmp_path, over):
    # No broker positions: only caller-shape validation can block.
    verdict = _gate(tmp_path, [_CLOSE], [], **over)
    assert verdict.ready is False, verdict.headline


@pytest.mark.parametrize("positions", [
    "abc", {111: _pos()}, b"abc", 123,
    [_pos(ticket="111")], [_pos(ticket=111.9)],
    [_pos(ticket=True)], [_pos(magic="260101")],
    [_pos(volume="junk")], [_pos(volume=float("nan"))],
])
def test_gate_junk_broker_positions_block(tmp_path, positions):
    verdict = _gate(tmp_path, [_CLOSE], positions)
    assert verdict.ready is False, verdict.headline


def test_gate_healthy_still_passes(tmp_path):
    verdict = _gate(tmp_path, [_CLOSE], [_pos(ticket=222)])
    assert verdict.ready is True, verdict.headline
