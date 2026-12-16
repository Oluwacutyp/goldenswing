"""win6a audit: supervisor/autostart/process-identity degenerate
shapes not covered by win5a.  Mock/scratch only: fake process
tables, fake pids, tmp_path files, symlink/FIFO/hardlink probes
only inside tmp_path, no real process is ever signalled."""
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd

from goldenswing.execution.watchdog import FeedWatchdog, WatchdogConfig


def _load():
    path = (Path(__file__).resolve().parent.parent
            / "scripts" / "run_mt5.py")
    spec = importlib.util.spec_from_file_location(
        "run_mt5_win6a", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


rm = _load()
OWN = os.getpid()
SCRIPT = str(Path(rm.__file__).resolve())
NOW = datetime.now(timezone.utc)
HUGE = 10 ** 400


def row(pid, created, fate="", parent=None, session=1, cmd=None):
    if cmd is None:
        cmd = f'python.exe "{SCRIPT}"' + (f" {fate}" if fate else "")
    return rm._ProcRow(pid, cmd, created, session, parent)


def cim_json(rows):
    return json.dumps([{
        "ProcessId": r.pid, "CommandLine": r.command_line,
        "CreationDate": r.created.isoformat() if r.created else None,
        "SessionId": r.session_id, "ParentProcessId": r.parent_pid,
    } for r in rows])


class FakeRun:
    """CIM tables consumed per enumeration; wmic empty; kills
    recorded, never run."""

    def __init__(self, tables, kill_rc=0):
        self.tables = list(tables)
        self.calls = []
        self.kill_rc = kill_rc
        self.cur = []

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        if argv == rm._PS_LIST:
            if self.tables:
                self.cur = self.tables.pop(0)
            return subprocess.CompletedProcess(
                argv, 0, cim_json(self.cur), "")
        if argv == rm._WMIC_LIST:
            return subprocess.CompletedProcess(
                argv, 0,
                "Node,CommandLine,CreationDate,ProcessId,"
                "SessionId,ParentProcessId\n", "")
        if argv and argv[0] == "taskkill" and len(argv) > 2:
            dead = int(argv[2])
            self.cur = [r for r in self.cur if r.pid != dead]
            self.tables = [[r for r in t if r.pid != dead]
                           for t in self.tables]
        return subprocess.CompletedProcess(
            argv, self.kill_rc, "", "mock")

    @property
    def kills(self):
        return [c for c in self.calls
                if c and (c[0] == "taskkill"
                          or "Terminate" in " ".join(c))]


# ------------------------------------------------ interpreter grammar
@pytest.mark.parametrize("exe", [
    "python_d.exe", "pythonw_d.exe", "python3.13t.exe",
    "python313t.exe", "py_d.exe", "pyw_d.exe",
])
def test_debug_and_freethreaded_interpreters_recognized(exe):
    cmd = rf"{exe} C:\gs\scripts\run_mt5.py"
    assert rm._executed_script(cmd) is not None, cmd
    assert wd.is_gs_cmdline(cmd), cmd
    assert wd.is_devon_cmdline(f"{exe} -m nomorals"), exe


def test_enumeration_filter_covers_debug_launcher():
    for template in (rm._PS_LIST, rm._WMIC_LIST):
        joined = " ".join(template).lower()
        assert "py_d.exe" in joined
        assert "pyw_d.exe" in joined


def test_devon_main_module_spelling():
    # python -m nomorals.__main__ IS Devon; missing it started a
    # duplicate beside the live one.
    assert wd.is_devon_cmdline("python -m nomorals.__main__")
    assert wd.is_devon_cmdline("python -um nomorals.__main__ --x")
    v = wd.devon_verdict([{"pid": 920001, "created": None,
                           "cmdline":
                           "python -m nomorals.__main__"}])
    assert v.alive and v.pids == [920001]


# ------------------------------------------------ canonical identity
def test_canon_casefold_does_not_equate_foreign_copy():
    # NTFS upcases ß to ß, never to SS: casefold() equated a
    # foreign checkout under straße with ours under STRASSE
    # (a kill target / never-start), while the watchdog's
    # lower() kept them apart — the two disagreed.
    foreign = r"C:\straße\gs\scripts\run_mt5.py"
    own = r"C:\STRASSE\gs\scripts\run_mt5.py"
    assert rm._canonical_script_path(foreign) != \
        rm._canonical_script_path(own)
    assert not rm._same_script_path(foreign, own)
    assert wd._canon_path(foreign) != wd._canon_path(own)


@pytest.mark.parametrize("host", ["127.1", "0.0.0.0", "[::1]"])
def test_canon_loopback_admin_share_is_own_copy(host):
    foreign = rf"\\{host}\C$\gs\scripts\run_mt5.py"
    own = r"C:\gs\scripts\run_mt5.py"
    assert rm._same_script_path(foreign, own), host
    assert wd._canon_path(foreign) == wd._canon_path(own), host
    assert not wd._gs_foreign_copy(
        f'python "{foreign}"', Path(r"C:\gs")), host


# ------------------------------------------------ identity mixing
def test_merge_same_cmdline_date_disagreement_is_dateless():
    # Same cmdline, sources disagree on CreationDate by hours:
    # two incarnations of a reused pid.  Keeping the primary's
    # old date dated the younger start as a killable twin.
    cmd = f'python.exe "{SCRIPT}"'
    primary = rm._ProcRow(920002, cmd, NOW - timedelta(hours=2),
                          1, 111)
    secondary = rm._ProcRow(920002, cmd, NOW, 2, 222)
    merged = rm._merge_proc_rows([primary], [secondary])[0]
    assert merged.created is None
    assert merged.session_id is None
    assert merged.parent_pid is None
    assert not rm._row_identified(merged)
    # Sub-second precision skew still merges dated.
    near = rm._ProcRow(920002, cmd,
                       NOW - timedelta(hours=2, milliseconds=400),
                       1, 111)
    merged2 = rm._merge_proc_rows([primary], [near])[0]
    assert merged2.created == NOW - timedelta(hours=2)


def test_merge_session_parent_disagreement_dropped():
    cmd = f'python.exe "{SCRIPT}"'
    primary = rm._ProcRow(920003, cmd, NOW, 1, 111)
    secondary = rm._ProcRow(920003, cmd, NOW, 2, 222)
    merged = rm._merge_proc_rows([primary], [secondary])[0]
    assert merged.created == NOW
    assert merged.session_id is None
    assert merged.parent_pid is None


def test_identity_gate_session_parent_mismatch_is_reuse():
    # Same script/fate/date-window but a different session and
    # parent: a reused pid, not the enumerated twin.
    expected = row(920004, NOW, parent=111, session=1)
    fresh = row(920004, NOW, parent=222, session=2)
    fake = FakeRun([[fresh]] * 4)
    assert rm._verify_row_identity(920004, fake, expected) == "gone"
    same = row(920004, NOW, parent=111, session=1)
    fake2 = FakeRun([[same]] * 4)
    assert rm._verify_row_identity(920004, fake2, expected) == \
        "match"


def test_verdict_duplicate_pid_rows_never_double_count():
    procs = [{"pid": 920005, "created": None,
              "cmdline": r"python C:\gs\scripts\run_mt5.py"},
             {"pid": 920005, "created": None,
              "cmdline": r"python C:\gs\scripts\run_mt5.py"}]
    v = wd.gs_verdict(procs, None, repo=Path(r"C:\gs"))
    assert v.alive and v.pids == [920005]
    # Conflicting rows for one pid are unknown identity, never
    # alive evidence from whichever row came first.
    conflict = [procs[0],
                {"pid": 920005, "created": None,
                 "cmdline": "python other.py"}]
    v2 = wd.gs_verdict(conflict, None, repo=Path(r"C:\gs"))
    assert not v2.alive and v2.pids == []


# ------------------------------------------------ junk rc / results
def test_enumeration_bool_float_rc_is_degraded_not_success():
    def fake(argv):
        if argv == rm._PS_LIST:
            return subprocess.CompletedProcess(
                argv, False, cim_json([row(OWN, NOW)]), "")
        return subprocess.CompletedProcess(
            argv, 0.0,
            "Node,CommandLine,CreationDate,ProcessId,"
            "SessionId,ParentProcessId\n", "")
    rows, err = rm._list_python_processes(fake)
    assert rows and err  # partial/degraded, never clean success
    out = rm._describe_process_owner(
        920006,
        lambda a: subprocess.CompletedProcess(
            a, False, "DOM\\user", ""))
    assert out == ""


def test_kill_command_raising_result_never_escapes():
    class BadRes:
        @property
        def returncode(self):
            raise RuntimeError("boom")

    rc, _o, _e, error = rm._run_kill_command(
        lambda a: BadRes(), rm._TASKKILL, 920007)
    assert rc is None and error

    class BadOwner:
        @property
        def returncode(self):
            raise RuntimeError("boom")

    assert rm._describe_process_owner(
        920007, lambda a: BadOwner()) == ""
    attempt = rm._KillAttempt("taskkill /F", 1, 42, None, "", True)
    assert "42" not in attempt.reason()
    assert not rm._is_access_denied(attempt)


def test_privileged_kill_truthy_string_is_not_killed():
    expected = row(920008, NOW - timedelta(hours=1))
    self_row = row(OWN, NOW)
    table = [self_row, expected]
    fake = FakeRun([table] * 30, kill_rc=1)
    # taskkill stderr says access denied via a custom runner.
    base = fake.__call__

    def run(argv):
        if argv and argv[0] == "taskkill":
            # Refused: the pid stays in every table.
            return subprocess.CompletedProcess(
                argv, 1, "", "Reason: Access is denied.")
        if argv and "Terminate" in " ".join(argv):
            return subprocess.CompletedProcess(argv, 2, "", "")
        return base(argv)

    outcome = rm._terminate_pid_escalated(
        920008, run, expected=expected,
        privileged_kill=lambda pid: ("false", "no"))
    assert not outcome.dead


# ------------------------------------------------ deep / huge JSON
def test_deep_json_never_recursion_crashes(tmp_path):
    deep = "[" * 30000 + "]" * 30000
    (tmp_path / "mt5_HEARTBEAT").write_text(deep, encoding="utf-8")
    assert rm._read_process_heartbeat(tmp_path) is None
    assert rm._read_heartbeat_phase(tmp_path, expected_pid=1) is None
    (tmp_path / "mt5_SUPERVISOR").write_text(deep, encoding="utf-8")
    rm._remove_supervisor_pid_file(
        tmp_path / "mt5_SUPERVISOR", run_id="mine")
    assert wd.gs_pid_record(tmp_path) is None
    (tmp_path / "starts.json").write_text(deep, encoding="utf-8")
    assert wd._load_starts(tmp_path / "starts.json") == []


def test_cim_huge_digit_field_drops_row_not_table():
    text = ('[{"ProcessId":920009,"CommandLine":"python x.py",'
            '"CreationDate":null,"SessionId":' + "9" * 5000 + "},"
            '{"ProcessId":920010,"CommandLine":"python y.py",'
            '"CreationDate":null,"SessionId":1}]')
    rows = rm._parse_cim_json_rows(text)
    assert [r.pid for r in rows] == [920009, 920010]
    assert rows[0].session_id is None
    # A huge-digit pid drops only its own row.
    text2 = ('[{"ProcessId":' + "9" * 5000 +
             ',"CommandLine":"python x.py"},'
             '{"ProcessId":920011,"CommandLine":"python y.py"}]')
    assert [r.pid for r in rm._parse_cim_json_rows(text2)] == [920011]


def test_scan_huge_digit_row_dropped_not_unknown():
    stdout = ('[{"ProcessId":' + str(OWN) +
              ',"CommandLine":"python wd.py","CreationDate":null},'
              '{"ProcessId":' + "9" * 5000 +
              ',"CommandLine":"python C:\\\\gs\\\\scripts'
              '\\\\run_mt5.py","CreationDate":null}]')
    res = subprocess.CompletedProcess([], 0, stdout=stdout,
                                      stderr="")
    procs = wd.scan_processes(runner=lambda s: res,
                              platform="win32")
    assert [p["pid"] for p in procs] == [OWN]


# ------------------------------------------------ marker / phase forging
def test_deliberate_stop_text_one_sanitized_line(tmp_path):
    (tmp_path / "mt5_STOPPED").write_text(
        "clean\nFORGED supervisor line\x1b[31mRED\u202e",
        encoding="utf-8")
    reason = rm._deliberate_stop_reason(tmp_path, 0)
    assert reason is not None
    assert "\n" not in reason and "\x1b" not in reason
    assert "\u202e" not in reason


def test_heartbeat_phase_ansi_cf_sanitized(tmp_path):
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps(
        {"pid": 920012, "phase": "warmup\x1b[2JFORGED\u202e",
         "last_beat_at": time.time()}), encoding="utf-8")
    phase = rm._read_heartbeat_phase(tmp_path, expected_pid=920012)
    assert phase is not None
    assert "\x1b" not in phase and "\u202e" not in phase


@pytest.mark.parametrize("text", [
    "clean pid:999", "clean pid＝999", "clean ｐｉｄ=999",
    "clean pid=９９９",
])
def test_marker_pid_binding_respellings(text):
    # A twin's marker respelled past the binding regex read as
    # unbound and stopped THIS child deliberately.
    assert not rm._marker_pid_binding_ok(text, 123)
    assert rm._marker_pid_binding_ok("clean pid=123", 123)
    assert rm._marker_pid_binding_ok("clean stop", 123)


def test_supervisor_log_ansi_cf_sanitized(tmp_path):
    rm._append_supervisor_log(tmp_path, "ok\x1b[31mred\u202e")
    text = (tmp_path / "mt5_SUPERVISOR.log").read_text(
        encoding="utf-8")
    assert "\x1b" not in text and "\u202e" not in text


# ------------------------------------------------ supervise junk
def _supervise_once(tmp_path, monkeypatch, spawn, **kw):
    monkeypatch.setattr(rm, "_startup_clear",
                        lambda *a, **k: False)
    return rm._supervise(
        [], spawn=spawn, sleep_fn=lambda s: None,
        journal_dir=tmp_path, alert_fn=lambda t: None,
        max_attempts=1,
        proc_run=lambda a: subprocess.CompletedProcess(
            a, 0, "", ""), **kw)


def test_supervise_huge_now_never_overflows(tmp_path, monkeypatch):
    spawns = []

    class Proc:
        pid = 920013

        def poll(self):
            return 0

    rc = _supervise_once(
        tmp_path, monkeypatch,
        lambda *a, **k: spawns.append(a) or Proc(),
        now_fn=lambda: HUGE)
    assert rc == 1 and len(spawns) == 1


def test_supervise_raising_pid_property_never_crashes(
        tmp_path, monkeypatch):
    class Proc:
        @property
        def pid(self):
            raise RuntimeError("boom")

        def poll(self):
            return 0

    rc = _supervise_once(tmp_path, monkeypatch,
                         lambda *a, **k: Proc())
    assert rc == 1


def test_supervise_raising_poll_property_is_spawn_failure(
        tmp_path, monkeypatch):
    class Proc:
        pid = 920014

        @property
        def poll(self):
            raise RuntimeError("boom")

    rc = _supervise_once(tmp_path, monkeypatch,
                         lambda *a, **k: Proc())
    assert rc == 1


# ------------------------------------------------ feed watchdog files
def _feed(tmp_path, **kw):
    return FeedWatchdog(WatchdogConfig(
        heartbeat_path=tmp_path / "hb.txt",
        deadman_outbox=tmp_path / "out" / "deadman.log", **kw))


def test_feed_watchdog_hardlink_never_written_through(tmp_path):
    (tmp_path / "out").mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    out = tmp_path / "out" / "deadman.log"
    os.link(victim, out)
    wd_obj = _feed(tmp_path)
    wd_obj._alert("hello")
    assert victim.read_text(encoding="utf-8") == "keep"
    victim2 = tmp_path / "victim2.txt"
    victim2.write_text("keep2", encoding="utf-8")
    marker = tmp_path / "out" / "deadman.log.armed"
    os.link(victim2, marker)
    wd_obj.arm_deadman()
    assert victim2.read_text(encoding="utf-8") == "keep2"


def test_feed_watchdog_symlinked_ancestor_never_through(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "linkdir"
    link.symlink_to(real, target_is_directory=True)
    wd_obj = FeedWatchdog(WatchdogConfig(
        heartbeat_path=link / "hb.txt",
        deadman_outbox=link / "deadman.log"))
    wd_obj.beat()
    wd_obj.arm_deadman()
    wd_obj._alert("hello")
    assert list(real.iterdir()) == []
    (real / "hb.txt").write_text(
        datetime.now(timezone.utc).isoformat(), encoding="utf-8")
    assert FeedWatchdog.heartbeat_age_s(link / "hb.txt") is None


# ------------------------------------------------ autostart ghost/drift
def _spec(tmp_path, user=r"DOMAIN\owner"):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "autostart_watchdog.py").write_text(
        "# watchdog\n", encoding="utf-8")
    py = tmp_path / "py" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"MZ-fake-python")
    return lib.TaskSpec(
        name="GoldenSwing", python=py,
        arguments=f'"{repo / "scripts" / "autostart_watchdog.py"}"'
                  " --gs",
        working_dir=repo, user=user, description="d")


class FakePS:
    def __init__(self, line="MISSING"):
        self.line = line
        self.scripts = []
        self.registers = 0
        self.spec = None

    def __call__(self, script):
        self.scripts.append(script)
        if "Register-ScheduledTask" in script:
            self.registers += 1
            self.line = lib.expected_action_line(self.spec)
            return subprocess.CompletedProcess([], 0, "", "")
        return subprocess.CompletedProcess(
            [], 0, self.line + "\r\n", "")


def test_ghost_arguments_no_space_and_non_mz_python(tmp_path):
    spec = _spec(tmp_path)
    # "script"--gs concatenates into ONE argv token on Windows:
    # python cannot open it, a ghost that verified perfect.
    nospace = lib.TaskSpec(**{
        **spec.__dict__,
        "arguments": spec.arguments.replace('" --gs', '"--gs')})
    fake = FakePS()
    fake.spec = spec
    assert lib.ensure_installed(
        nospace, tmp_path, runner=fake,
        platform="win32") == "failed"
    assert fake.scripts == []
    # A text file renamed python.exe exists and is non-empty,
    # but can never run the watchdog.
    spec.python.write_bytes(b"not a PE executable at all")
    fake2 = FakePS()
    fake2.spec = spec
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake2,
        platform="win32") == "failed"
    assert fake2.scripts == []


def test_ghost_cf_in_task_name(tmp_path):
    spec = _spec(tmp_path)
    bad = lib.TaskSpec(**{**spec.__dict__,
                          "name": "Golden\u200bSwing"})
    fake = FakePS()
    fake.spec = spec
    assert lib.ensure_installed(
        bad, tmp_path, runner=fake, platform="win32") == "failed"
    assert fake.scripts == []


@pytest.mark.parametrize("old,new", [
    ("|allowhardterminate=True|", "|allowhardterminate=False|"),
    ("MSFT_TaskBootTrigger:True::::PT1M:",
     "MSFT_TaskBootTrigger:True::::P3650D:"),
    ("MSFT_TaskLogonTrigger:True:::::,",
     "MSFT_TaskLogonTrigger:True::::P1D:,"),
    ("MSFT_TaskTimeTrigger:True::PT5M:::",
     "MSFT_TaskTimeTrigger:True::PT5M::P1D"),
    ("|timestart=|", "|timestart=2999-01-01T00:00:00|"),
])
def test_ensure_repairs_new_drift_fields(tmp_path, old, new):
    spec = _spec(tmp_path)
    line = lib.expected_action_line(spec)
    assert old in line, old
    fake = FakePS(line.replace(old, new))
    fake.spec = spec
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake,
        platform="win32") == "repaired"
    assert fake.registers == 1
    q = lib.query_ps(spec)
    for needle in ("AllowHardTerminate", "Delay", "RandomDelay",
                   "StartBoundary"):
        assert needle in q, needle


@pytest.mark.parametrize("old,new", [
    (r"|user=DOMAIN\owner|", r"|user=domain\OWNER|"),
    ("|executiontimelimit=PT4M|", "|executiontimelimit=PT240S|"),
    ("|logon=S4U|", "|logon=s4u|"),
    ("|instances=IgnoreNew|", "|instances=ignorenew|"),
    ("|enabled=True|", "|enabled=true|"),
    ("|repduration=P3650D|", "|repduration=P10Y|"),
    ("|timestart=|", "|timestart=2020-01-01T00:00:00|"),
])
def test_ensure_equivalent_spellings_present(tmp_path, old, new):
    # Windows stores principals/enums/durations in its own
    # spelling: reading equivalents as drift made verify fail
    # on a task that WAS installed, every start.
    spec = _spec(tmp_path)
    line = lib.expected_action_line(spec)
    assert old in line, old
    fake = FakePS(line.replace(old, new))
    fake.spec = spec
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake,
        platform="win32") == "present"
    assert fake.registers == 0


def test_ensure_rep_interval_equivalent_present(tmp_path):
    spec = _spec(tmp_path)
    line = lib.expected_action_line(spec).replace(
        "PT5M", "PT300S")
    fake = FakePS(line)
    fake.spec = spec
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake,
        platform="win32") == "present"
    assert fake.registers == 0


def test_ensure_lying_rc_property_never_registers(tmp_path):
    spec = _spec(tmp_path)

    class Flip:
        def __init__(self):
            self.n = 0

        @property
        def returncode(self):
            self.n += 1
            return 1 if self.n == 1 else 0

        stdout = "MISSING"
        stderr = ""

    calls = []

    def runner(script):
        calls.append(script)
        return Flip()

    assert lib.ensure_installed(
        spec, tmp_path, runner=runner,
        platform="win32") == "failed"
    assert len(calls) == 1  # query only, never a blind register


# ------------------------------------------------ watchdog tick junk
def test_tick_lock_planted_trash_names_never_wedge(tmp_path):
    # A directory at the lock path plus a planted predictable
    # trash dir wedged every tick as "locked" forever.
    (tmp_path / "autostart_goldenswing.lock").mkdir()
    planted = tmp_path / f"autostart_goldenswing.{OWN}.dirlock"
    planted.mkdir()
    (planted / "keep").write_text("x", encoding="utf-8")
    with wd.tick_lock(tmp_path, "GoldenSwing") as held:
        assert held
    # Stale lock plus planted stale-trash file: same wedge.
    lock = tmp_path / "autostart_devon.lock"
    lock.write_text("old", encoding="utf-8")
    old = time.time() - 10000
    os.utime(lock, (old, old))
    (tmp_path / f"autostart_devon.{OWN}.stale").write_text(
        "planted", encoding="utf-8")
    with wd.tick_lock(tmp_path, "Devon") as held:
        assert held


def test_tick_lock_name_collision_systems_distinct(tmp_path):
    # Names sanitizing/truncating to the same lock/state file
    # made two systems share one tick lock and backoff record.
    a = "a" * 64 + "GoldenSwing"
    b = "a" * 64 + "Devon"
    with wd.tick_lock(tmp_path, a) as held_a:
        assert held_a
        with wd.tick_lock(tmp_path, b) as held_b:
            assert held_b
    with wd.tick_lock(tmp_path, "GoldenSwing!") as held_a:
        assert held_a
        with wd.tick_lock(tmp_path, "GoldenSwing_") as held_b:
            assert held_b


def test_check_and_start_junk_argv_consumes_no_backoff(tmp_path):
    spawned = []
    for _ in range(3):
        out = wd.check_and_start(
            "GoldenSwing", False, ["python", ""], tmp_path,
            tmp_path,
            spawner=lambda a, c, log: spawned.append(a) or 920015)
        assert out == "spawn-failed" and spawned == []
    # The junk attempt must not be recorded: a valid tick right
    # after still starts (no crash-loop backoff from junk).
    out = wd.check_and_start(
        "GoldenSwing", False, ["python", "run_mt5.py"], tmp_path,
        tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 920015)
    assert out == "started" and spawned


def test_backoff_huge_start_list_bounded():
    starts = [1_700_000_000.0] * 100000
    wait = wd.backoff_wait_s(starts, 1_700_000_100.0)
    assert 0 < wait <= 3600


# ------------------------------------------------ composed rehearsal
def test_composed_exactly_one_start_sticky_foreign(tmp_path):
    # Own supervisor alive via debug interpreter + loopback
    # admin-share spelling: watchdog must not start a twin.
    repo = Path(r"C:\gs")
    procs = [{"pid": 920101, "created": None,
              "cmdline":
              r'python_d.exe "\\127.1\C$\gs\scripts\run_mt5.py"'}]
    v = wd.gs_verdict(procs, {"pid": 920101}, repo=repo)
    assert v.alive and v.pids == [920101]
    spawned = []
    out = wd.check_and_start(
        "GoldenSwing", lambda: v, ["python", "run_mt5.py"],
        tmp_path, tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 920102)
    assert out == "alive" and spawned == []
    # Owner stop sticky when dead.
    (tmp_path / "mt5_KILL").write_text("stop", encoding="utf-8")
    out = wd.check_and_start(
        "GoldenSwing", False, ["python", "run_mt5.py"], tmp_path,
        tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 920102)
    assert out == "stopped" and spawned == []
    (tmp_path / "mt5_KILL").unlink()
    # Own dead: exactly one start across two ticks (second sees
    # the started supervisor alive).
    out = wd.check_and_start(
        "GoldenSwing", False, ["python", "run_mt5.py"], tmp_path,
        tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 920102)
    assert out == "started" and len(spawned) == 1
    out = wd.check_and_start(
        "GoldenSwing", lambda: v, ["python", "run_mt5.py"],
        tmp_path, tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 920103)
    assert out == "alive" and len(spawned) == 1
    # Startup clear: foreign ß-copy never killed, own older twin
    # cleared, ancestor shim survives.
    shim = row(920104, NOW - timedelta(seconds=5))
    self_row = row(OWN, NOW, parent=920104)
    twin = row(920105, NOW - timedelta(hours=1))
    foreign = rm._ProcRow(
        920106,
        r'python.exe "C:\straße\gs\scripts\run_mt5.py"',
        NOW - timedelta(hours=2), 1, None)
    # Own script is the lane tree here; twin uses SCRIPT, the
    # foreign row is a different copy by path either way.
    alive_table = [shim, self_row, twin, foreign]
    dead_table = [shim, self_row, foreign]
    fake = FakeRun([alive_table] * 6 + [dead_table] * 4)
    rm._startup_clear(tmp_path, tmp_path / "j.jsonl", fake,
                      lambda text: None, sleep_fn=lambda s: None)
    killed = {c[2] for c in fake.kills if c[0] == "taskkill"}
    assert killed == {"920105"}
