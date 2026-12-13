"""GoldenSwing engine death — the engine must not die, and when it
does the death must be reported, not silent (owner 2026-12-05:
"it shouldn't be dying" / "it should be working").

Failing-first: every test here fails on the 9821724c base.

The killer (traced 2026-12-05): ``_run_forecast_battery`` loads the
WHOLE journal via ``records_with_health()`` synchronously on the main
thread, right after a retrain completes on the hourly calibration
cycle. On the 2GB box (98% memory on 2026-12-04, /status MemoryError
the same evening) that whole-journal load spikes -> MemoryError ->
the FAILED send cannot allocate under OOM -> re-raise -> the process
exits with the ping as its last word. The streaming primitive
(``TradeJournal.iter_records``) already exists — the battery never
used it. The fix streams the journal and keeps only the forecast +
reconciliation records the battery actually scores.

The safety net (never the fix alone): a restart loop in main() so a
crashed engine comes back by itself; the stop-time cancel can never
kill a clean exit; a BaseException (Ctrl+C / SystemExit) is reported
before it propagates; the death is written to a marker file next to
the journal so the next start reports it even when the Telegram send
could not allocate; and run() resets ``_stopped`` at entry so a
restarted runner actually runs again.

Timing note: a full run(max_ticks=1) takes ~50s on this box (playbook
warming ~25-30s), 2-4x under battery contention. Do not tighten the
waits below.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

from tests.test_forecast_validation import _pair
from tests.test_mt5_startup_progress import (
    RecordingSender,
    _runner,
)


def _load_run_mt5():
    """scripts/run_mt5.py as a module (it is a script, not a package)."""
    path = Path(__file__).resolve().parent.parent / "scripts" / "run_mt5.py"
    spec = importlib.util.spec_from_file_location("run_mt5", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _seed_journal(runner, *, n_notes=2000, n_pairs=6):
    """A months-old journal shape: many note records the battery
    never scores, plus a few forecast/reconciliation pairs it does."""
    for i in range(n_notes):
        runner.journal.append(
            {"type": "note", "text": f"mt5: tick note {i}"})
    for i in range(n_pairs):
        for rec in _pair(i):
            runner.journal.append(rec)
    return n_notes + 2 * n_pairs


def test_battery_streams_journal_no_whole_load(tmp_path, monkeypatch):
    """D1: the forecast battery never loads the whole journal. The
    whole-journal read is patched to raise — the battery must still
    complete, score the forecast pairs, and report the HONEST total
    journal size (not the filtered count)."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    total = _seed_journal(runner)
    monkeypatch.setattr(
        runner.journal, "records_with_health",
        lambda: (_ for _ in ()).throw(
            AssertionError("whole-journal load")))
    runner._run_forecast_battery("test")
    summary = runner._forecast_battery
    assert summary is not None
    # Honest total, not the filtered subset.
    assert summary["journal_records"] == total
    # The pairs were scored (same numbers as the list-based path).
    from goldenswing.forecast.validation import validate
    expected = validate([r for p in (_pair(i) for i in range(6))
                         for r in p])
    assert summary["scored_rows"] == expected["coverage"]["scored_rows"]
    assert summary["forecast_bars"] == expected["coverage"]["forecast_bars"]


def test_position_state_check_streams_journal(tmp_path, monkeypatch):
    """D2: the corrupt-regime position-state check never loads the
    whole journal either — it only needs the unreadable-line count."""
    runner = _runner(tmp_path)
    runner.journal.append({"type": "note", "text": "ok"})
    monkeypatch.setattr(
        runner.journal, "records_with_health",
        lambda: (_ for _ in ()).throw(
            AssertionError("whole-journal load")))

    class _Exec:
        def positions(self):
            return []

    runner.executor = _Exec()
    ok, msg = runner._position_state_trustworthy()
    assert ok is True, msg


def test_restart_loop_restarts_after_crash(monkeypatch):
    """D3: main()'s restart loop brings the engine back after a
    crash and names the death for the next run's startup ping."""
    mod = _load_run_mt5()
    calls = []

    class _FakeRunner:
        def __init__(self):
            self.journal = _FakeJournal()
            self._last_death = None

        def run(self, max_ticks=None):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return {"ticks": 5}

    class _FakeJournal:
        def __init__(self):
            self.notes = []

        def log_note(self, text):
            self.notes.append(text)

    runner = _FakeRunner()
    stats = mod._run_with_restart(
        runner, None, sleep_fn=lambda s: None, max_restarts=3)
    assert stats == {"ticks": 5}
    assert len(calls) == 2
    assert runner._last_death == "RuntimeError: boom"
    assert any("boom" in n for n in runner.journal.notes)


def test_restart_loop_does_not_restart_on_ctrl_c():
    """D4: a deliberate stop (KeyboardInterrupt) is NOT restarted —
    the owner stopping the engine must stay stopped."""
    mod = _load_run_mt5()
    calls = []

    class _FakeRunner:
        def __init__(self):
            self.journal = _FakeJournal()
            self._last_death = None

        def run(self, max_ticks=None):
            calls.append(1)
            raise KeyboardInterrupt

    class _FakeJournal:
        def log_note(self, text):
            pass

    with pytest.raises(KeyboardInterrupt):
        mod._run_with_restart(
            _FakeRunner(), None, sleep_fn=lambda s: None,
            max_restarts=3)
    assert len(calls) == 1


def test_clean_exit_survives_cancel_failure(tmp_path, monkeypatch):
    """D5: a cancel failure at engine stop can never kill a clean
    exit — the stop-time cancel is best-effort, never fatal."""
    runner = _runner(tmp_path)
    runner._pending_orders = {999999: {}}
    monkeypatch.setattr(
        runner, "_cancel_pending",
        lambda ticket, reason, stats: (_ for _ in ()).throw(
            RuntimeError("cancel boom")))
    stats = runner.run(max_ticks=1)
    assert stats["ticks"] == 1


def test_keyboard_interrupt_from_pump_reports_then_reraises(
        tmp_path, monkeypatch):
    """D6: a BaseException out of the pump (Ctrl+C) is reported to
    the owner in chat before it propagates — no death is silent."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)

    class _KillingPump:
        def __init__(self, feed, interval=None):
            pass

        def run(self, *args, **kwargs):
            raise KeyboardInterrupt

    monkeypatch.setattr(
        "goldenswing.execution.mt5_runner.TickPump", _KillingPump)
    with pytest.raises(KeyboardInterrupt):
        runner.run(max_ticks=1)
    assert any("KeyboardInterrupt" in t for t in sender.texts), \
        sender.texts


def test_death_marker_written_and_reported(tmp_path, monkeypatch):
    """D7: a death writes a marker next to the journal (a file write
    needs almost no allocation, so it survives OOM); the next start
    reports the previous death in chat and clears the marker."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    monkeypatch.setattr(
        runner.feed, "connect", lambda: (False, "boom"))
    with pytest.raises(RuntimeError):
        runner.run(max_ticks=1)
    marker = Path(runner.cfg.journal_path).with_name("mt5_DEATH")
    assert marker.exists()
    assert "RuntimeError" in marker.read_text(encoding="utf-8")

    sender2 = RecordingSender()
    runner2 = _runner(tmp_path, sender=sender2)
    runner2.run(max_ticks=1)
    assert any("previous run died" in t for t in sender2.texts), \
        sender2.texts
    assert not marker.exists()


def test_runner_reuse_and_restart_line(tmp_path):
    """D8: run() resets _stopped at entry, so a restarted runner
    actually runs again (without the reset the second run exits
    immediately with 0 ticks); and a restart names its cause in the
    startup ping."""
    sender = RecordingSender()
    runner = _runner(tmp_path, sender=sender)
    runner._last_death = "RuntimeError: boom"
    stats1 = runner.run(max_ticks=1)
    assert stats1["ticks"] == 1
    assert any("restarted after: RuntimeError: boom" in t
               for t in sender.texts), sender.texts
    # Second run on the SAME runner object (the restart loop reuses
    # it): the pump must deliver ticks again, not exit at once.
    stats2 = runner.run(max_ticks=1)
    assert stats2["ticks"] == 1
