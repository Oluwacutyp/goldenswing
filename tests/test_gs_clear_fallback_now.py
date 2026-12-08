"""GS startup-clear FALLBACK-NOW (2026-12-08, pid 620).

Owner report, with the 01cb7801 screenshot: pid 620 (same copy, started
2026-12-08 11:27 UTC) was alive at his start's first sight — and then
NOTHING was running anywhere. Both starts died. His challenge, verbatim:
"how will something that started exactly now be older than something
that has been running before I start it."

THE FINDING (settled from code at base 01cb7801): `_own_created_from_rows`
returns `datetime.now()` — "fallback-now" — when the self row is missing
or DATELESS. A just-started process's own row is exactly the one most
likely to be dateless (CIM CreationDate lags for new processes), and the
PARTIAL note does NOT fire for it (the row is present, only its date is
missing). With own_created = now() — LATER than every other row — every
dated row looks OLDER, so the clear kills a YOUNGER concurrent start.
And the other start does the same to this one: its own early enumeration
sees THIS start's row dateless-or-dated depending on timing, and with
fallback-now on either side both target each other. The age rule, which
is sound when both dates are real (P < U and U < P cannot both hold),
inverts. The "times are fouled" is the fallback-now.

THE FIX: never arbitrate on fallback-now. When the self row carries no
CreationDate, wait (bounded) for it to appear; if it never does, kill
NOTHING — age is unprovable, so every row is skipped and named, never
cleared. The other start, with real dates, arbitrates instead.

Failing-first: tests 1, 2, 3, 5 FAIL on base 01cb7801 and pass after.
Test 4 is a PIN: dated self + older twin still kills on both.
"""
import os
from unittest import mock

from tests.test_gs_clear_reason import _ReasonRun
from tests.test_gs_clear_selfkill import (
    _engine_row,
    _supervisor_row,
)
from tests.test_gs_supervisor import _FakeSpawn, _load_run_mt5
from tests.test_gs_supervisor_field_clear import (
    _OLD,
    _SELF_CREATED,
    _DynamicRun,
    _journal_records,
    _rows_for_self,
    _supervise_with_run,
    _supervisor_log,
)

# P's real start: one minute after self's 03:00 — the younger start.
_P_0301 = "20261206030100.000000+000"


def _taskkilled(run):
    """Pids the fake table taskkilled: _ReasonRun records (pid, method)
    tuples, _DynamicRun records plain pids."""
    out = []
    for entry in run.taskkills:
        if isinstance(entry, tuple):
            out.append(entry[0])
        else:
            out.append(entry)
    return out


def _dateless_self_rows(*, extra=()):
    """Fake table whose SELF row is present but DATELESS (no
    CreationDate) — the just-started shape. own_created falls back
    to now()."""
    return _rows_for_self(extra=extra, self_created=None)


# ------------------------------------------------------- the fallback hole


def test_dateless_self_never_kills_older_supervisor(tmp_path):
    """A start whose own row is dateless kills NOTHING: its age is
    unprovable, so the older dated supervisor must survive. Base:
    fallback-now makes the older row look older, so the clear
    taskkills it. Fixed: untouched, still live, self spawns, and
    the log says age is unprovable."""
    mod = _load_run_mt5()
    run = _ReasonRun(_dateless_self_rows(
        extra=[_supervisor_row(4444, _OLD)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the clear killed an older supervisor on fallback-now age")
    assert 4444 in run.live, "the older supervisor must survive"
    assert len(spawn.calls) == 1, "self still spawns its engine"
    assert "age unprovable" in _supervisor_log(tmp_path), (
        "the skip must name the unprovable age")


def test_dateless_self_never_kills_engine(tmp_path):
    """A dateless self row kills no engine either: the engine rule
    also reads own_created, so fallback-now makes every engine look
    older. Base: the older engine is taskkilled. Fixed: untouched,
    still live, self spawns."""
    mod = _load_run_mt5()
    run = _ReasonRun(_dateless_self_rows(
        extra=[_engine_row(4444, _OLD)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 not in _taskkilled(run), (
        "the clear killed an engine on fallback-now age")
    assert 4444 in run.live
    assert len(spawn.calls) == 1


def test_two_concurrent_starts_dateless_self_do_not_mutually_kill(tmp_path):
    """THE 11:27 MUTUAL KILL, reproduced: start A (03:00) and start B
    (03:01, younger) run their clears in sequence. A's early
    enumeration sees its own row DATELESS (CreationDate lags); B's
    later enumeration sees A's row DATED. Base: A kills B on
    fallback-now, then B's clear (own row gone, PARTIAL) kills A on
    fallback-now — ZERO supervisors survive. Fixed: A waits, its row
    dates, A skips B (younger wins), B kills A (older) — exactly one
    survivor, the younger."""
    mod = _load_run_mt5()
    first = [_supervisor_row(5000, None),
             _supervisor_row(6000, _P_0301)]
    later = [_supervisor_row(5000, _SELF_CREATED),
             _supervisor_row(6000, _P_0301)]
    run = _DynamicRun(first=first, later=later, switch_after=1)
    journal_file = tmp_path / "mt5_journal.jsonl"
    alert = lambda t: None  # test-local alert sink
    with mock.patch.object(os, "getpid", return_value=5000):
        mod._startup_clear(tmp_path, journal_file, run, alert,
                           sleep_fn=lambda s: None)
    with mock.patch.object(os, "getpid", return_value=6000):
        mod._startup_clear(tmp_path, journal_file, run, alert,
                           sleep_fn=lambda s: None)
    assert 6000 not in _taskkilled(run), "the younger start was killed"
    assert 5000 in _taskkilled(run), "the older start was never killed"
    assert 6000 in run.live, "the younger start must survive"
    assert 5000 not in run.live, "the older start must be gone"


def test_self_row_dated_late_then_kills(tmp_path):
    """The WAIT: the self row is dateless for the first enumerations,
    then dated. Fixed: the clear waits for the date, journals the
    enumeration with source 'process-table', and then kills the older
    twin on real dates. Base: no wait — the enumeration is journaled
    with source 'fallback-now' (the kill still happens, on the wrong
    clock)."""
    mod = _load_run_mt5()
    first = _rows_for_self(extra=[_supervisor_row(4444, _OLD)],
                           self_created=None)
    later = _rows_for_self(extra=[_supervisor_row(4444, _OLD)])
    run = _DynamicRun(first=first, later=later, switch_after=2)
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in _taskkilled(run), (
        "the older twin must still be killed once dates are real")
    assert 4444 not in run.live
    assert len(spawn.calls) == 1
    enums = [r for r in _journal_records(tmp_path)
             if r.get("type") == "supervisor_field_enumeration"]
    assert enums, "an enumeration record must exist"
    assert enums[-1].get("own_started_source") == "process-table", (
        "the clear must wait for a dated self row, never arbitrate "
        "on fallback-now")


# ------------------------------------------------------- PIN (passes on base AND after)


def test_dated_self_still_kills_older_twin(tmp_path):
    """PIN: when the self row IS dated, the age rule still works — an
    OLDER twin supervisor is still killed, and self spawns. The fix
    must not over-correct into killing nothing."""
    mod = _load_run_mt5()
    run = _ReasonRun(_rows_for_self(
        extra=[_supervisor_row(4444, _OLD)]))
    spawn = _FakeSpawn([1])
    _supervise_with_run(mod, tmp_path, spawn, run, max_attempts=1)
    assert 4444 in _taskkilled(run), (
        "the clear stopped killing an older twin on real dates")
    assert 4444 not in run.live
    assert len(spawn.calls) == 1
