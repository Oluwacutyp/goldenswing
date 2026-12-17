"""Preflight/startup degenerate audit (2026-12-13): corrupt
startup reads are absent/unreadable, never a fabricated PASS;
the startup gate never raises and never passes on junk shapes
that would hide a divergence."""
import math

import pandas as pd
import pytest

from goldenswing.execution.startup_gate import (
    _latest_close,
    _scan_journal_tail,
    run_startup_gate,
)
from goldenswing.live.preflight import (
    FAIL,
    PASS,
    WARN,
    Check,
    render_preflight,
    run_preflight,
)
from goldenswing.live.startup import _backdated_gap_start, align_gap_sidecars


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
                      "last_line": "2026-12-13T10:00:00+00:00 tick"},
        "now_iso": "2026-12-13T10:05:00+00:00",
        "export_fx": {"registered": True, "parse_ok": True,
                      "symbols": 28},
        "registry": {"total": 125, "executing": 125,
                     "disabled": []},
        "account": {"trade_mode": 0, "equity": 52.79},
    }


def _check(snap, name):
    return {c.name: c for c in run_preflight(snap)}[name]


def _mut(path, value):
    snap = _healthy()
    node = snap
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return snap


def test_healthy_still_all_pass():
    assert all(c.status == PASS
               for c in run_preflight(_healthy()))


@pytest.mark.parametrize("value", [math.nan, math.inf, -5,
                                   "5000", True, 49.5, None])
def test_corrupt_bar_count_never_passes(value):
    snap = _mut(("frame_bars", "H1"), value)
    assert _check(snap, "timeframes").status == FAIL


def test_bare_string_names_are_one_name_not_chars():
    snap = _healthy()
    snap["expected_tfs"] = "H1"
    snap["alert_recipients"] = "8858363750"
    snap["sender_modes"] = "live"
    checks = {c.name: c for c in run_preflight(snap)}
    assert checks["timeframes"].status == PASS
    assert "8858363750" in checks["mirror scoping"].detail
    assert checks["telegram"].status == PASS


@pytest.mark.parametrize("value", ["false", 1, "yes", None])
def test_warmed_must_be_exactly_true(value):
    snap = _mut(("warm_report",), [{"playbook": "a",
                                     "warmed": value}])
    assert _check(snap, "warmup").status == FAIL


def test_warm_report_junk_shapes_fail_named():
    for report in [{"a": 1}, ["x"], [{"warmed": False}], "x"]:
        snap = _mut(("warm_report",), report)
        c = _check(snap, "warmup")
        assert c.status == FAIL
        assert "check itself broke" not in c.detail


@pytest.mark.parametrize("key,value,status", [
    ("halted", "false", WARN),
    ("consecutive_losses", math.nan, WARN),
    ("consecutive_losses", -3, WARN),
    ("consecutive_losses", "5", WARN),
    ("max_consecutive_losses", math.nan, WARN),
    ("consecutive_losses", 6, FAIL),    # at cap, no halt latched
    ("consecutive_losses", 99, FAIL),
    ("consecutive_losses", 5, WARN),    # one more loss latches
])
def test_risk_degenerate_never_passes(key, value, status):
    snap = _mut(("risk", key), value)
    assert _check(snap, "risk halt").status == status


@pytest.mark.parametrize("modes,status", [
    (["OUTBOX"], FAIL), (["outbox"], FAIL), ([], FAIL),
    (["carrier-pigeon"], WARN), ([123], FAIL), ("outbox", FAIL),
])
def test_sender_modes_exact(modes, status):
    snap = _mut(("sender_modes",), modes)
    assert _check(snap, "telegram").status == status


def test_owner_gate_must_be_exactly_true():
    snap = _mut(("owner_gate_set",), "false")
    assert _check(snap, "telegram").status == WARN


@pytest.mark.parametrize("last_line,status", [
    ("", FAIL), ("garbage tick", WARN),
    ("2027-01-01T00:00:00+00:00 tick", WARN),   # future stamp
    ("2020-01-01T00:00:00 tick", WARN),          # naive = UTC, stale
    ("2026-12-13T10:00:00+00:00 tick", PASS),
])
def test_autostart_journal_freshness_proven(last_line, status):
    snap = _mut(("autostart", "last_line"), last_line)
    assert _check(snap, "autostart").status == status


def test_autostart_log_present_must_be_exactly_true():
    snap = _mut(("autostart", "log_present"), "false")
    assert _check(snap, "autostart").status == FAIL


@pytest.mark.parametrize("key", ["registered", "parse_ok"])
def test_export_fx_flags_exactly_true(key):
    snap = _mut(("export_fx", key), "false")
    assert _check(snap, "export_fx").status == FAIL


@pytest.mark.parametrize("total,executing", [
    (math.nan, math.nan), (125, 200), (125, -1), ("125", 65),
    (True, True), (125.5, 125.5), (125, math.inf), (0, 0),
])
def test_registry_counts_corrupt_never_pass(total, executing):
    snap = _mut(("registry",), {"total": total,
                                 "executing": executing,
                                 "disabled": []})
    assert _check(snap, "registry").status in (WARN, FAIL)


@pytest.mark.parametrize("mode,equity", [
    (0, math.nan), (0, math.inf), (False, 10.0), (0, "52"),
    (0, True), ("0", 10.0),
])
def test_account_degenerate_never_passes(mode, equity):
    snap = _mut(("account",), {"trade_mode": mode,
                                "equity": equity})
    checks = [c for c in run_preflight(snap)
              if c.name == "account"]
    assert all(c.status != PASS for c in checks)


def test_render_empty_or_unknown_is_failed_not_green():
    assert render_preflight([]).startswith("🔴")
    assert render_preflight(None).startswith("🔴")
    assert render_preflight(
        [Check("x", "MAYBE", "?")]).startswith("🔴")
    assert render_preflight(
        [Check("x", PASS, "")]).startswith("🟢")


@pytest.mark.parametrize("snap", [None, "x", [], 123])
def test_junk_snapshot_fails_named(snap):
    checks = run_preflight(snap)
    assert checks and all(c.status == FAIL for c in checks)


def test_junk_sections_fail_named_not_broke():
    snap = _healthy()
    snap.update(risk="x", registry="x", account="x",
                autostart="x", export_fx="x", frame_bars=[1])
    for c in run_preflight(snap):
        assert "check itself broke" not in c.detail, c


# ------------------------------------------------ startup gate

def test_scan_junk_tickets_are_bad_lines_never_raise(tmp_path):
    journal = tmp_path / "j.jsonl"
    journal.write_text(
        '{"type":"close","ticket":"abc"}\n'
        '{"type":"close","ticket":1.9}\n'
        '{"type":"close","ticket":true}\n'
        '{"type":"close","ticket":null}\n'
        '{"type":"close","ticket":7}\n'
        '{"type":"open","ticket":-5}\n'
        '[{"type":"close"}]\n'
        '{"type":"note","text":"\\"close\\"","ticket":9}\n',
        encoding="utf-8")
    scan = _scan_journal_tail(journal)
    assert scan.readable
    assert scan.closed_tickets == {7}
    assert scan.open_tickets == set()
    # Junk-ticket closes are bad lines, not history (exec7c):
    # only the ticket-7 close counts; bad_lines HALTs startup.
    assert scan.closes == 1
    assert scan.bad_lines == 6  # abc, 1.9, true, null, -5, list


@pytest.mark.parametrize("max_bytes", [0, -1, None, "x", math.nan])
def test_scan_degenerate_window_defaults(tmp_path, max_bytes):
    journal = tmp_path / "j.jsonl"
    journal.write_text('{"type":"close","ticket":5}\n' * 3,
                       encoding="utf-8")
    scan = _scan_journal_tail(journal, max_bytes=max_bytes)
    assert scan.closes == 3 and not scan.truncated


def test_latest_close_junk_clocks_absent():
    frames = {
        "H4": pd.DataFrame({"close": [1.0]}),  # RangeIndex
    }
    assert _latest_close(frames, "H4") is None
    nat = pd.DataFrame({"close": [1.0]},
                       index=pd.to_datetime([None]))
    assert _latest_close({"H4": nat}, "H4") is None
    assert _latest_close("junk", "H4") is None
    assert _latest_close({}, "X9") is None
    good = pd.DataFrame(
        {"close": [1.0]},
        index=pd.to_datetime(["2026-12-13T08:00:00Z"]))
    assert _latest_close({"H4": good}, "H4") is not None


class _Executor:
    def positions(self, symbol):
        return []


@pytest.mark.parametrize("overrides", [
    {"journal_path": None},
    {"frames": "junk"},
    {"magic": "260101"},
    {"magic": True},
    {"symbol": ""},
    {"executor": None},
])
def test_gate_junk_args_block_never_raise(tmp_path, overrides):
    journal = tmp_path / "j.jsonl"
    journal.write_text("", encoding="utf-8")
    kw = {"journal_path": journal, "symbol": "XAUUSDm",
              "magic": 260101, "executor": _Executor(),
              "frames": {}}
    kw.update(overrides)
    verdict = run_startup_gate(**kw)
    assert verdict.ready is False
    assert verdict.block_reason


def test_backdated_gap_start_degenerate_clamped():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)

    class Health:
        pass

    for value in [math.nan, math.inf, -5, "3", True, None,
                  10 ** 9]:
        health = Health()
        health.h4_gap_bars = value
        start = _backdated_gap_start(health, now)
        assert start < now
        assert (now - start).days <= 367


def test_align_gap_sidecars_junk_absent():
    class Tracker:
        pass

    for state in [None, "x", {"open_gap": {"started_at": 123}},
                  {"open_gap": {"started_at": ""}},
                  {"open_gap": "x"}]:
        tracker = Tracker()
        tracker._state = state
        assert align_gap_sidecars(tracker) is None
    tracker = Tracker()
    tracker._state = {"open_gap": {"started_at": "2026-01-01"}}
    assert align_gap_sidecars(tracker) is not None
