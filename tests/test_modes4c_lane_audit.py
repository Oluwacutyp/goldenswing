"""Modes4 slice C audit: watchdog/autostart/startup/preflight
PASS-fabrication and unknown-vs-dead defects."""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd
import install_gs_autostart as install

from goldenswing.live.preflight import (
    FAIL,
    PASS,
    Check,
    render_preflight,
    run_preflight,
)
from goldenswing.live.startup import align_gap_sidecars, initialize_engine


def _res(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(
        [], returncode, stdout=stdout, stderr=stderr)


# --- watchdog scan / supervisor shape ---------------------------

def test_partial_scan_own_pid_absent_is_unknown():
    payload = json.dumps([{"ProcessId": 8140,
                           "CommandLine": "python -m nomorals",
                           "CreationDate": None}])
    procs = wd.scan_processes(
        runner=lambda s: _res(payload), platform="win32")
    assert procs is None  # UNKNOWN, never dead
    payload = json.dumps([
        {"ProcessId": os.getpid(), "CommandLine": "python wd.py",
         "CreationDate": None},
        {"ProcessId": 8140, "CommandLine": "python -m nomorals",
         "CreationDate": None}])
    procs = wd.scan_processes(
        runner=lambda s: _res(payload), platform="win32")
    assert [p["pid"] for p in procs] == [os.getpid(), 8140]


def test_alive_only_real_supervisor_shape():
    for cmd in (
            "python scripts/run_mt5.py --detach",
            "python run_mt5.py",
            r".venv\Scripts\python.exe scripts\run_mt5.py --detach",
            'python "C:\\golden swing\\scripts\\run_mt5.py" --detach',
            "python -u scripts/run_mt5.py"):
        assert wd.is_gs_cmdline(cmd), cmd
    for cmd in (
            "python scripts/run_mt5.py --engine-child",
            "python scripts/run_mt5.py --help",
            "python scripts/run_mt5.py -h",
            "python -m pytest run_mt5.py",
            "python -m pytest tests/test_run_mt5.py",
            "pytest run_mt5.py",
            "code run_mt5.py",
            "python editor.py run_mt5.py",
            "python ../other/scripts/run_mt5.py",
            "python other/run_mt5.py",
            "python -c 'import run_mt5'",
            "echo python run_mt5.py",
            "python --help run_mt5.py"):
        assert not wd.is_gs_cmdline(cmd), cmd


# --- ensure_installed -------------------------------------------

def test_ensure_query_failure_is_unknown_not_drift(tmp_path):
    spec = lib.gs_spec(user="owner", repo=tmp_path)
    calls = []

    def runner(script):
        calls.append(script)
        return _res("", returncode=1, stderr="cim down")

    assert lib.ensure_installed(spec, tmp_path, runner=runner,
                                platform="win32") == "failed"
    assert not any("Register-ScheduledTask" in c for c in calls)


def test_ensure_empty_query_is_unknown_not_drift(tmp_path):
    spec = lib.gs_spec(user="owner", repo=tmp_path)
    calls = []

    def runner(script):
        calls.append(script)
        return _res("  \n")

    assert lib.ensure_installed(spec, tmp_path, runner=runner,
                                platform="win32") == "failed"
    assert not any("Register-ScheduledTask" in c for c in calls)


def test_ensure_verifies_after_register(tmp_path):
    (tmp_path / "scripts").mkdir(exist_ok=True)
    (tmp_path / "scripts" / "autostart_watchdog.py").write_text("# watchdog\n", encoding="utf-8")
    spec = lib.gs_spec(user="owner", repo=tmp_path)
    # Register claims success but task still missing on re-query.
    def lying(script):
        if "Get-ScheduledTask" in script:
            return _res("MISSING\n")
        return _res()

    assert lib.ensure_installed(spec, tmp_path, runner=lying,
                                platform="win32") == "failed"
    # Stateful scheduler: register really installs -> installed.
    state = {"line": "MISSING"}

    def honest(script):
        if "Get-ScheduledTask" in script:
            return _res(state["line"] + "\n")
        state["line"] = lib.expected_action_line(spec)
        return _res()

    assert lib.ensure_installed(spec, tmp_path, runner=honest,
                                platform="win32") == "installed"
    state["line"] = "drifted|old"
    assert lib.ensure_installed(spec, tmp_path, runner=honest,
                                platform="win32") == "repaired"


# --- watchdog lock/state/kill/spawn -----------------------------

def test_lock_path_directory_is_broken_not_locked_forever(tmp_path):
    (tmp_path / "autostart_goldenswing.lock").mkdir()
    result = wd.check_and_start(
        "GoldenSwing", False, ["x"], tmp_path, tmp_path,
        now=1000.0, spawner=lambda *a: 4242)
    assert result == "started"


def test_state_path_empty_directory_backoff_persists(tmp_path):
    (tmp_path / "autostart_goldenswing_starts.json").mkdir()
    results = [wd.check_and_start(
        "GoldenSwing", False, ["x"], tmp_path, tmp_path,
        now=1000.0, spawner=lambda *a: 4242) for _ in range(4)]
    assert results == ["started", "started", "started", "backoff"]
    starts = json.loads(
        (tmp_path / "autostart_goldenswing_starts.json").read_text())
    assert starts == [1000.0, 1000.0, 1000.0]


def test_state_path_nonempty_directory_fails_closed(tmp_path):
    state = tmp_path / "autostart_goldenswing_starts.json"
    state.mkdir()
    (state / "junk").write_text("x")
    calls = []
    result = wd.check_and_start(
        "GoldenSwing", False, ["x"], tmp_path, tmp_path,
        now=1000.0, spawner=lambda *a: calls.append(a) or 4242)
    assert result == "unknown" and calls == []


def test_kill_dangling_symlink_and_name_trailing_space(tmp_path):
    (tmp_path / "mt5_KILL").symlink_to(tmp_path / "gone")
    calls = []
    result = wd.check_and_start(
        "GoldenSwing ", False, ["x"], tmp_path, tmp_path,
        now=1000.0, spawner=lambda *a: calls.append(a) or 4242)
    assert result == "stopped" and calls == []


def test_spawner_none_is_spawn_failed(tmp_path):
    result = wd.check_and_start(
        "Devon", False, ["x"], tmp_path, tmp_path,
        now=1000.0, spawner=lambda *a: None)
    assert result == "spawn-failed"


def test_watchdog_main_nonzero_on_unknown_and_spawn_failed(
        monkeypatch):
    for outcome, code in (("unknown", 1), ("spawn-failed", 1),
                          ("alive", 0), ("started", 0),
                          ("stopped", 0), ("backoff", 0)):
        monkeypatch.setattr(wd, "check_and_start",
                            lambda *a, _o=outcome, **k: _o)
        assert wd.main(["--gs"]) == code, outcome


def test_install_status_nonzero_on_query_fail_and_missing(
        tmp_path, monkeypatch):
    monkeypatch.setattr(install.sys, "platform", "win32")
    # Devon dir present on this box: a conforming Devon task
    # whose working_dir is gone is a ghost spec (config7b),
    # never status 0 — point it at a real dir so the
    # conforming case below judges the task strings only.
    monkeypatch.setenv("GS_DEVON_DIR", str(tmp_path))
    monkeypatch.setattr(lib, "run_ps",
                        lambda s: _res("", 1, "cim down"))
    assert install.status() != 0
    monkeypatch.setattr(lib, "run_ps", lambda s: _res("MISSING\n"))
    assert install.status() != 0

    def conforming(script):
        for spec in install._specs():
            if f"'{spec.name}'" in script:
                return _res(lib.expected_action_line(spec) + "\n")
        return _res("MISSING\n")

    monkeypatch.setattr(lib, "run_ps", conforming)
    assert install.status() == 0


def test_gs_spec_junk_repo_no_crash(tmp_path):
    for junk in (123, object(), "", "   ", ["x"]):
        spec = lib.gs_spec(user="owner", repo=junk)
        assert isinstance(spec.working_dir, Path)
    spec = lib.gs_spec(user="owner", repo=str(tmp_path))
    assert spec.working_dir == tmp_path


def test_devon_dir_file_refused(tmp_path, monkeypatch):
    devon_file = tmp_path / "devon-file"
    devon_file.write_text("not a dir")
    monkeypatch.setenv("GS_DEVON_DIR", str(devon_file))
    registers = []

    def runner(script):
        if "Register-ScheduledTask" in script:
            registers.append(script)
            return _res()
        return _res("MISSING\n")

    results = lib.self_install(tmp_path, runner=runner,
                               platform="win32", env={})
    assert results["Devon"] == "skipped-absent"
    assert not any("'Devon'" in r for r in registers)


# --- startup ----------------------------------------------------

class _Tracker:
    def __init__(self, state, update_fn=None):
        self._state = state
        self.state_dir = "/tmp"
        self._update_fn = update_fn

    def update(self, health, now, current_heat_pct=0.0,
               started_at=None):
        if self._update_fn:
            self._update_fn(self, started_at)


def _init(tmp_path, tracker, healthy, status_name="OK"):
    recovery = SimpleNamespace(
        monitor=object(),
        startup_check=lambda jp: (
            SimpleNamespace(name=status_name), "reason"))
    health = SimpleNamespace(healthy=healthy, reason="x",
                             h4_gap_bars=1)
    return initialize_engine(
        journal_path=str(tmp_path / "journal.jsonl"),
        recovery=recovery, gap_tracker=tracker, tracker=object(),
        tracker_state_path=None,
        check_data_health_fn=lambda: health,
        fetch_broker_state=lambda: ([], []),
        fetch_missing_bars=lambda s, e: ([], True),
        last_observed_price_fn=lambda: 1.0,
        recover_fn=lambda **kw: [],
        holding_fn=lambda: False)


def test_startup_gap_close_noop_not_ready_gap_open(tmp_path):
    started = "2026-12-01T00:00:00+00:00"
    tracker = _Tracker({"open_gap": {"started_at": started}})
    report = _init(tmp_path, tracker, healthy=True)
    assert report.ready is False
    assert report.gaps_open == [started]


def test_startup_gap_open_noop_not_ready_gap_open(tmp_path):
    tracker = _Tracker({})
    report = _init(tmp_path, tracker, healthy=False)
    assert report.ready is False
    assert len(report.gaps_open) == 1


def test_startup_gap_close_and_open_verified_ok(tmp_path):
    started = "2026-12-01T00:00:00+00:00"
    tracker = _Tracker(
        {"open_gap": {"started_at": started}},
        lambda t, s: t._state.update(open_gap=None))
    assert _init(tmp_path, tracker, healthy=True).ready is True

    def _open(t, started_at):
        t._state["open_gap"] = {
            "started_at": started_at.isoformat()}

    tracker = _Tracker({}, _open)
    report = _init(tmp_path, tracker, healthy=False)
    assert report.ready is True and len(report.gaps_open) == 1


def test_align_junk_and_future_started_at_refused():
    for bad in ("junk", "2026-13-99", "2999-01-01T00:00:00+00:00",
                "  ", "2026-12-01T99:00:00"):
        tracker = _Tracker({"open_gap": {"started_at": bad}})
        assert align_gap_sidecars(tracker) is None, bad
    tracker = _Tracker(
        {"open_gap": {"started_at": "2026-12-01T00:00:00+00:00"}})
    assert align_gap_sidecars(tracker) is not None


def test_startup_status_name_case_insensitive_halt(tmp_path):
    for name in ("halt", "Halt", " HALT "):
        report = _init(tmp_path, _Tracker({}), healthy=True,
                       status_name=name)
        assert report.ready is False, name
        assert report.startup_status.upper().strip() == "HALT"


# --- preflight --------------------------------------------------

def _healthy():
    return {
        "expected_tfs": ["M5", "H1"],
        "frame_bars": {"M5": 5000, "H1": 1000},
        "warm_report": [{"playbook": "a", "warmed": True}],
        "risk": {"halted": False, "halt_reason": "",
                 "consecutive_losses": 1,
                 "max_consecutive_losses": 6},
        "alert_recipients": ["8858363750"],
        "sender_modes": ["live"],
        "owner_gate_set": True,
        "autostart": {"opted_out": False, "applicable": True,
                      "log_present": True,
                      "last_line": "2026-12-15T00:00:00+00:00 "
                                   "GoldenSwing: alive — scan ok"},
        "export_fx": {"registered": True, "parse_ok": True,
                      "symbols": 28},
        "registry": {"total": 1, "executing": 1, "disabled": []},
        "account": {"trade_mode": 0, "equity": 52.79},
    }


def _by_name(snap):
    return {c.name: c for c in run_preflight(snap)}


def test_preflight_autostart_failure_and_devon_only_fail():
    snap = _healthy()
    snap["autostart"]["last_line"] = (
        "2026-12-15T00:00:00+00:00 GoldenSwing: register "
        "FAILED (exit 1): boom")
    assert _by_name(snap)["autostart"].status == FAIL
    snap = _healthy()
    snap["autostart"]["last_line"] = (
        "2026-12-15T00:00:00+00:00 Devon: alive — scan ok")
    assert _by_name(snap)["autostart"].status == FAIL
    snap = _healthy()
    snap["autostart"]["last_line"] = (
        "2026-12-15T00:00:00+00:00 GoldenSwing: spawn FAILED "
        "(OSError: cwd missing)")
    assert _by_name(snap)["autostart"].status == FAIL


def test_preflight_pass_fabrication_bounds():
    snap = _healthy()
    snap["export_fx"]["symbols"] = 0
    assert _by_name(snap)["export_fx"].status == FAIL
    snap = _healthy()
    snap["risk"]["max_consecutive_losses"] = 0
    assert _by_name(snap)["risk halt"].status == FAIL
    for recipients in ([""], ["   "], ["8858363750", ""]):
        snap = _healthy()
        snap["alert_recipients"] = recipients
        assert _by_name(snap)["mirror scoping"].status != PASS
    for row in ({"playbook": 123, "warmed": True},
                {"warmed": True},
                {"playbook": "  ", "warmed": True}):
        snap = _healthy()
        snap["warm_report"] = [row]
        assert _by_name(snap)["warmup"].status == FAIL, row
    snap = _healthy()
    snap["expected_tfs"] = []
    assert _by_name(snap)["timeframes"].status == FAIL
    snap = _healthy()
    snap["frame_bars"]["M5"] = 10 ** 12
    assert _by_name(snap)["timeframes"].status == FAIL


def test_render_newline_injection_sanitized():
    text = render_preflight(
        [Check("x\n🔴 forged", PASS, "ok\n🟢 PREFLIGHT PASSED")],
        code_version="v1\n🔴 forged2")
    lines = text.splitlines()
    assert not any(line.startswith("🔴 forged") for line in lines)
    assert len(lines) == 3  # headline, code, pass row


def test_generator_input_handled():
    text = render_preflight(iter([Check("a", PASS, "ok")]))
    assert text.startswith("🟢")
    snap = _healthy()
    snap["expected_tfs"] = iter(["M5", "H1"])
    snap["alert_recipients"] = iter(["8858363750"])
    snap["warm_report"] = iter([{"playbook": "a", "warmed": True}])
    snap["sender_modes"] = iter(["live"])
    checks = run_preflight(snap)
    assert all(c.status == PASS for c in checks), checks
