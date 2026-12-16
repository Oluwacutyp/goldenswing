"""win5a audit: supervisor/autostart/process-identity degenerate
shapes not covered by win4a/b/c.  Mock/scratch only: fake process
tables, fake pids, tmp_path files, FIFO/symlink probes only inside
tmp_path, no real process is ever signalled."""
import importlib.util
import json
import os
import subprocess
import sys
import threading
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
        "run_mt5_win5a", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


rm = _load()
OWN = os.getpid()
SCRIPT = str(Path(rm.__file__).resolve())
NOW = datetime.now(timezone.utc)
HUGE = 10 ** 400


def row(pid, created, fate="", parent=None, script=None, cmd=None):
    if cmd is None:
        cmd = f'python.exe "{script or SCRIPT}"' + (
            f" {fate}" if fate else "")
    return rm._ProcRow(pid, cmd, created, 1, parent)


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


def _threaded(fn, timeout=3.0):
    box = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - test probe
            box["error"] = exc

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    assert not t.is_alive(), "blocked (FIFO?)"
    if "error" in box:
        raise box["error"]
    return box.get("value")


# ------------------------------------------------ interpreter grammar
@pytest.mark.parametrize("cmd", [
    r"python.exe -S C:\gs\scripts\run_mt5.py",
    r"python.exe -i C:\gs\scripts\run_mt5.py",
    r"python.exe -Si C:\gs\scripts\run_mt5.py",
    r"python3.12.exe -S C:\gs\scripts\run_mt5.py",
    r"pyw.exe -3 C:\gs\scripts\run_mt5.py",
    r"pyw -3.12-64 C:\gs\scripts\run_mt5.py",
    r"py.exe -3 -S C:\gs\scripts\run_mt5.py",
])
def test_interpreter_spellings_recognized(cmd):
    assert rm._executed_script(cmd) is not None, cmd
    assert wd.is_gs_cmdline(cmd), cmd


@pytest.mark.parametrize("cmd", [
    "python -S -m nomorals",
    "python -i -m nomorals",
    "pyw -3 -m nomorals",
    "pyw.exe -3.12-64 -um nomorals",
])
def test_devon_interpreter_spellings(cmd):
    assert wd.is_devon_cmdline(cmd), cmd


def test_enumeration_filter_covers_matcher_grammar():
    # The matcher accepts py/pyw/pythonX.Y supervisors; a CIM/wmic
    # Name filter of only python.exe/pythonw.exe never enumerates
    # them, so the clear cannot see (or date) that twin at all.
    for template in (rm._PS_LIST, rm._WMIC_LIST):
        joined = " ".join(template).lower()
        assert "py.exe" in joined
        assert "pyw.exe" in joined
        assert "python%.exe" in joined or "python3" in joined


# ------------------------------------------------ canonical identity
def test_canon_relative_dotdot_escape_not_own_copy(tmp_path):
    # ../../scripts/run_mt5.py is a checkout two levels up, not
    # this copy: folding the leading .. away made it read as the
    # repo-root relative spelling (alive for us, never started).
    assert wd._canon_path("../../scripts/run_mt5.py") == \
        "../../scripts/run_mt5.py"
    procs = [{"pid": 910101,
              "cmdline": r"python ..\..\scripts\run_mt5.py",
              "created": None}]
    v = wd.gs_verdict(procs, None, repo=tmp_path)
    assert not v.alive
    assert "different copy" in v.evidence


def test_canon_unc_share_not_popped_by_dotdot():
    # \\server\share\..\share\... cannot climb above the share:
    # Windows resolves it inside the share, a DIFFERENT file.
    foreign = r"\\server\share\..\share\gs\scripts\run_mt5.py"
    own = r"\\server\share\gs\scripts\run_mt5.py"
    assert rm._canonical_script_path(foreign) != \
        rm._canonical_script_path(own)
    assert wd._canon_path(foreign) != wd._canon_path(own)
    assert not rm._same_script_path(foreign, own)


def test_canon_ads_only_on_final_component():
    # A directory ADS component (gs:hidden\...) is not traversable
    # to scripts\run_mt5.py; stripping it equated a foreign claim
    # with this copy (a kill target).  Final-component ADS on the
    # script itself still executes the stream.
    foreign = r"C:\gs:hidden\scripts\run_mt5.py"
    own = r"C:\gs\scripts\run_mt5.py"
    assert rm._canonical_script_path(foreign) != \
        rm._canonical_script_path(own)
    assert wd._canon_path(foreign) != wd._canon_path(own)
    assert rm._same_script_path(
        r"C:\gs\scripts\run_mt5.py:hidden", own)


def test_short_name_and_junction_identity_resolves(monkeypatch):
    # 8.3 short dir (GOLDEN~1) / junction spelling of THIS copy
    # read as a foreign copy: watchdog started a duplicate beside
    # the live supervisor and the clear never cleared it.  The
    # Windows resolver seam expands it to the real path.
    own = r"C:\goldenswing\scripts\run_mt5.py"
    short = r"C:\GOLDEN~1\scripts\run_mt5.py"
    monkeypatch.setattr(
        rm, "_windows_resolved_path",
        lambda p: own if "GOLDEN~1" in str(p) else None,
        raising=False)
    assert rm._same_script_path(short, own)
    monkeypatch.setattr(
        wd, "_windows_resolved_path",
        lambda p: own if "GOLDEN~1" in str(p) else None,
        raising=False)
    assert not wd._gs_foreign_copy(
        f'python "{short}"', Path(r"C:\goldenswing"))


# ------------------------------------------------ huge ints / pids
def test_huge_int_never_overflows():
    assert WatchdogConfig(staleness_bars=HUGE).staleness_bars == 3
    assert WatchdogConfig(timeframe_seconds=HUGE) \
        .timeframe_seconds == 3600
    assert wd.backoff_wait_s([HUGE, -HUGE], 1_700_000_000.0) == 0.0
    assert wd.backoff_wait_s([1_700_000_000], HUGE) == 0.0


def test_starts_file_huge_int_not_crash(tmp_path):
    state = tmp_path / "starts.json"
    state.write_text(json.dumps([HUGE, -HUGE, 1_700_000_000]),
                     encoding="utf-8")
    assert wd._load_starts(state) == [1_700_000_000.0]
    assert wd._save_starts(state, [HUGE, 1_700_000_000.0])
    assert json.loads(state.read_text(encoding="utf-8")) == \
        [1_700_000_000.0]


def test_check_and_start_huge_now(tmp_path):
    spawned = []
    out = wd.check_and_start(
        "GoldenSwing", False, ["python", "run_mt5.py"], tmp_path,
        tmp_path, now=HUGE,
        spawner=lambda a, c, log: spawned.append(a) or 910102)
    assert out == "started" and spawned


def test_heartbeat_and_marker_huge_ints(tmp_path):
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps(
        {"pid": 910103, "phase": "run", "last_beat_at": HUGE}),
        encoding="utf-8")
    assert rm._read_heartbeat_phase(
        tmp_path, expected_pid=910103) is None
    (tmp_path / "mt5_STOPPED").write_text("clean", encoding="utf-8")
    assert rm._read_fresh_marker(tmp_path, "mt5_STOPPED", HUGE) \
        is None


def test_watchdog_huge_pid_rejected_everywhere(tmp_path):
    calls = []
    assert not wd.pid_alive(2 ** 32 + 5,
                            killer=lambda p, s: calls.append(p))
    assert calls == []  # never probe a truncated pid
    (tmp_path / "mt5_SUPERVISOR").write_text(json.dumps(
        {"pid": 2 ** 32 + 5, "started_at": "x" * 5000,
         "run_id": "y" * 5000}), encoding="utf-8")
    assert wd.gs_pid_record(tmp_path) is None
    (tmp_path / "mt5_SUPERVISOR").write_text(json.dumps(
        {"pid": 910104, "started_at": "x" * 5000,
         "run_id": "y" * 5000}), encoding="utf-8")
    rec = wd.gs_pid_record(tmp_path)
    assert len(str(rec["started_at"])) <= 64
    assert len(str(rec["run_id"])) <= 64
    procs = [{"pid": 2 ** 32 + 5,
              "cmdline": r"python C:\gs\scripts\run_mt5.py",
              "created": None}]
    assert not wd.gs_verdict(procs, None,
                             repo=Path(r"C:\gs")).alive


def test_scan_runner_junk_never_raises():
    assert wd.scan_processes(runner=lambda s: None,
                             platform="win32") is None
    rows = [{"ProcessId": OWN, "CommandLine": "python wd.py",
             "CreationDate": None},
            {"ProcessId": 2 ** 32 + 5,
             "CommandLine": r"python C:\gs\scripts\run_mt5.py",
             "CreationDate": None}]
    res = subprocess.CompletedProcess(
        [], 0, stdout=json.dumps(rows), stderr="")
    procs = wd.scan_processes(runner=lambda s: res,
                              platform="win32")
    assert [p["pid"] for p in procs] == [OWN]


# ------------------------------------------------ kill ladder junk
def test_kill_command_junk_rc_and_bytes_normalized():
    def fake(argv):
        return subprocess.CompletedProcess(
            argv, False, b"ok", b"Reason: Access is denied.")
    rc, stdout, stderr, error = rm._run_kill_command(
        fake, rm._TASKKILL, 910105)
    assert rc not in (0, False)  # bool False is not rc=0 success
    assert isinstance(stdout, str) and isinstance(stderr, str)
    attempt = rm._KillAttempt("taskkill /F", False, "", "", "",
                              False)
    assert "rc=0, gone" not in attempt.reason()
    # A junk pid never reaches the PowerShell template.
    calls = []
    rc, _o, _e, error = rm._run_kill_command(
        lambda a: calls.append(a), rm._PS_TERMINATE,
        "1}; Write-Output PWNED; {")
    assert calls == [] and error


def test_owner_lookup_bytes_stdout():
    out = rm._describe_process_owner(
        910106,
        lambda a: subprocess.CompletedProcess(
            a, 0, b"DOM\\user", b""))
    assert out == "DOM\\user"


def test_terminate_proc_second_ctrl_c_in_sleep(monkeypatch):
    class Proc:
        def terminate(self):
            pass

        def kill(self):
            pass

        def poll(self):
            return None

    def boom(_s):
        raise KeyboardInterrupt

    monkeypatch.setattr(rm.time, "sleep", boom)
    assert rm._terminate_proc(Proc()) is None


# ------------------------------------------------ identity mixing
def test_fill_row_never_mixes_incarnations():
    own_cmd = f'python.exe "{SCRIPT}"'
    primary = rm._ProcRow(910107, own_cmd, None, 1, None)
    secondary = rm._ProcRow(
        910107, r'python.exe "C:\other\scripts\run_mt5.py"',
        NOW, 1, None)
    merged = rm._merge_proc_rows([primary], [secondary])[0]
    # The foreign row's date must not date our cmdline into a
    # killable identity.
    assert merged.created is None
    primary2 = rm._ProcRow(910108, "", NOW, 1, None)
    secondary2 = rm._ProcRow(
        910108, own_cmd, NOW - timedelta(hours=1), 1, None)
    merged2 = rm._merge_proc_rows([primary2], [secondary2])[0]
    assert merged2.created == NOW - timedelta(hours=1)


def test_ancestor_parent_date_precision_tolerance():
    self_row = row(OWN, NOW, parent=910109)
    parent = row(910109, NOW + timedelta(milliseconds=400))
    assert 910109 in rm._ancestor_pids([self_row, parent], OWN)
    reused = row(910109, NOW + timedelta(hours=1))
    assert 910109 not in rm._ancestor_pids([self_row, reused], OWN)


def test_own_future_dated_row_kills_nothing(tmp_path):
    # Our own CreationDate a day in the future (junk/clock poison)
    # made every real row "older" — including a younger concurrent
    # start — and the clear killed it: the mutual-kill shape.
    self_row = row(OWN, NOW + timedelta(days=1))
    twin = row(910110, NOW - timedelta(minutes=1))
    table = [self_row, twin]
    fake = FakeRun([table] * 12)
    rm._startup_clear(tmp_path, tmp_path / "j.jsonl", fake,
                      lambda text: None, sleep_fn=lambda s: None)
    assert fake.kills == []
    log = (tmp_path / "mt5_SUPERVISOR.log").read_text(
        encoding="utf-8")
    assert "910110" in log  # named, not silently skipped


def test_snapshot_heartbeat_exact_pid_and_row_sanitized(tmp_path,
                                                         capsys):
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps(
        {"pid": 910111.9, "phase": "warmup\nFORGED",
         "run_id": "r\nFORGED", "last_beat_at": 1.0}),
        encoding="utf-8")
    fake = FakeRun([[row(OWN, NOW)]] * 4)
    rm._snapshot_process_table(
        tmp_path, tmp_path / "j.jsonl", run=fake, attempt=1,
        death="exit 1", child_pid=910111)
    out = capsys.readouterr().out
    assert "\nFORGED" not in out  # one line, never a forged line
    assert "none for pid 910111" in out
    forged = row(910112, NOW, cmd="python run_mt5.py\nFORGED LINE")
    assert "\n" not in rm._fmt_proc_row(forged)
    assert "FORGED LINE" not in rm._fmt_proc_row(forged) or \
        len(rm._fmt_proc_row(forged)) < 600


# ------------------------------------------------ pid file / markers
def test_pid_file_write_never_through_planted_tmp_symlink(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("keep", encoding="utf-8")
    pid_file = tmp_path / "mt5_SUPERVISOR"
    planted = tmp_path / f"mt5_SUPERVISOR.{OWN}.run123.tmp"
    planted.symlink_to(target)
    rm._write_supervisor_pid_file(pid_file, "run123",
                                  NOW.isoformat())
    assert target.read_text(encoding="utf-8") == "keep"
    assert pid_file.is_file() and not pid_file.is_symlink()
    assert json.loads(pid_file.read_text(encoding="utf-8"))["pid"] \
        == OWN


def test_pid_file_remove_symlink_and_fifo(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text(json.dumps({"pid": OWN, "run_id": "mine"}),
                      encoding="utf-8")
    pid_file = tmp_path / "mt5_SUPERVISOR"
    pid_file.symlink_to(target)
    rm._remove_supervisor_pid_file(pid_file, run_id="mine")
    assert target.exists() and pid_file.is_symlink()
    pid_file.unlink()
    os.mkfifo(pid_file)
    _threaded(lambda: rm._remove_supervisor_pid_file(
        pid_file, run_id="mine"))
    assert pid_file.exists()


# ------------------------------------------------ feed watchdog files
def _feed(tmp_path, **kw):
    return FeedWatchdog(WatchdogConfig(
        heartbeat_path=tmp_path / "hb.txt",
        deadman_outbox=tmp_path / "out" / "deadman.log", **kw))


def test_feed_watchdog_symlink_fifo_never_through(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text(datetime.now(timezone.utc).isoformat(),
                      encoding="utf-8")
    link = tmp_path / "hb.txt"
    link.symlink_to(target)
    assert FeedWatchdog.heartbeat_age_s(link) is None
    wd_obj = _feed(tmp_path)
    (tmp_path / "out").mkdir()
    marker_link = tmp_path / "out" / "deadman.log.armed"
    marker_link.symlink_to(target)
    before = target.read_text(encoding="utf-8")
    wd_obj.arm_deadman()
    assert target.read_text(encoding="utf-8") == before
    out_link = tmp_path / "out" / "deadman.log"
    out_link.symlink_to(target)
    wd_obj._alert("hello")
    assert target.read_text(encoding="utf-8") == before
    # FIFO marker: previous-death check must not block, and an
    # unreadable marker is loud (True), never silent-healthy.
    marker_link.unlink()
    os.mkfifo(marker_link)
    assert _threaded(wd_obj.check_previous_death) is True
    fifo_hb = tmp_path / "fifo_hb"
    os.mkfifo(fifo_hb)
    assert _threaded(
        lambda: FeedWatchdog.heartbeat_age_s(fifo_hb)) is None


def test_feed_watchdog_mutated_junk_never_crashes(tmp_path):
    wd_obj = _feed(tmp_path)
    wd_obj.cfg = "junk"
    wd_obj.note_bar(datetime.now(timezone.utc))
    assert isinstance(wd_obj.check_staleness(), bool)
    wd_obj.beat()
    wd_obj.arm_deadman()
    wd_obj.last_bar_time = "junk"
    wd_obj.note_bar(datetime.now(timezone.utc))
    assert isinstance(wd_obj.check_staleness(), bool)


# ------------------------------------------------ autostart drift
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


@pytest.mark.parametrize("old,new", [
    ("|runonlyifnetworkavailable=False|",
     "|runonlyifnetworkavailable=True|"),
    ("|runonlyifidle=False|", "|runonlyifidle=True|"),
    ("|disallowstartonremoteappsession=False|",
     "|disallowstartonremoteappsession=True|"),
    ("MSFT_TaskLogonTrigger:True::",
     r"MSFT_TaskLogonTrigger:True:DOMAIN\other:"),
    ("MSFT_TaskTimeTrigger:True::PT5M:",
     "MSFT_TaskTimeTrigger:True:::"),
    ("|repduration=P3650D|", "|repduration=P1D|"),
])
def test_ensure_repairs_new_drift_fields(tmp_path, old, new):
    spec = _spec(tmp_path)
    line = lib.expected_action_line(spec)
    assert old in line, old
    fake = FakePS(line.replace(old, new))
    fake.spec = spec
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake, platform="win32") == "repaired"
    assert fake.registers == 1
    q = lib.query_ps(spec)
    for needle in ("RunOnlyIfNetworkAvailable", "RunOnlyIfIdle",
                   "DisallowStartOnRemoteAppSession", "UserId",
                   "Repetition", "Duration", "EndBoundary"):
        assert needle in q, needle


@pytest.mark.parametrize("duration", [
    "P3650DT0H0M0S", "P9999D", "", "3650.00:00:00"])
def test_ensure_repduration_equivalents_present(tmp_path, duration):
    spec = _spec(tmp_path)
    line = lib.expected_action_line(spec).replace(
        "|repduration=P3650D|", f"|repduration={duration}|")
    fake = FakePS(line)
    fake.spec = spec
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake, platform="win32") == "present"
    assert fake.registers == 0


def test_ensure_logon_trigger_own_user_present(tmp_path):
    spec = _spec(tmp_path)
    line = lib.expected_action_line(spec).replace(
        "MSFT_TaskLogonTrigger:True:::",
        r"MSFT_TaskLogonTrigger:True:DOMAIN\owner::")
    fake = FakePS(line)
    fake.spec = spec
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake, platform="win32") == "present"
    assert fake.registers == 0


def test_ghost_exact_user_arguments_description(tmp_path):
    spec = _spec(tmp_path)
    variants = [
        {**spec.__dict__, "user": r" DOMAIN\owner "},
        {**spec.__dict__, "arguments": spec.arguments + " "},
        {**spec.__dict__, "arguments":
         spec.arguments.replace(" --gs", "  --gs")},
        {**spec.__dict__, "description": "bad\x00desc"},
    ]
    for fields in variants:
        fake = FakePS()
        fake.spec = spec
        assert lib.ensure_installed(
            lib.TaskSpec(**fields), tmp_path, runner=fake,
            platform="win32") == "failed", fields
        assert fake.scripts == []


def test_run_ps_and_opt_out_junk(tmp_path):
    assert lib.run_ps(None).returncode == 127
    assert lib.run_ps("echo\x00hi").returncode == 127
    assert lib.run_ps(42).returncode == 127
    assert lib.opted_out({"GS_AUTOSTART_SELF_INSTALL": b"0"})


# ------------------------------------------------ watchdog tick junk
def test_tick_lock_and_state_long_name(tmp_path):
    with wd.tick_lock(tmp_path, "x" * 300) as held:
        assert held
    out = wd.check_and_start(
        "Y" * 300, False, ["python", "x.py"], tmp_path, tmp_path,
        spawner=lambda a, c, log: 910113)
    assert out == "started"


def test_save_starts_failure_cleans_tmp(tmp_path):
    state = tmp_path / "starts.json"
    state.mkdir()
    (state / "keep").write_text("x", encoding="utf-8")
    assert not wd._save_starts(state, [1_700_000_000.0])
    assert list(tmp_path.glob("*.tmp")) == []


def test_kill_switch_name_spelling_sticky(tmp_path):
    (tmp_path / "mt5_KILL").write_text("stop", encoding="utf-8")
    spawned = []
    out = wd.check_and_start(
        "GoldenSwing!", False, ["python", "run_mt5.py"], tmp_path,
        tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 910114)
    assert out == "stopped" and spawned == []


def test_devon_start_cmd_empty_tokens_fallback(tmp_path,
                                               monkeypatch):
    captured = {}
    monkeypatch.setenv("GS_DEVON_START_CMD", "''")
    monkeypatch.setattr(
        wd, "check_and_start",
        lambda name, alive, argv, cwd, journal_dir:
        captured.update(argv=argv) or "alive")
    assert wd.main(["--devon"]) == 0
    assert captured["argv"][-2:] == ["-m", "nomorals"]


# ------------------------------------------------ composed rehearsal
def test_composed_owner_box_shapes(tmp_path):
    # Supervisor+child+venv shim doubling = 4 run_mt5 lines, ONE
    # engine: watchdog sees the two supervisor lines alive, the
    # engine lines never count as the supervisor.
    repo = Path(r"C:\goldenswing")
    script = r"C:\goldenswing\scripts\run_mt5.py"
    procs = [
        {"pid": 910201, "created": None,
         "cmdline": f'python.exe "{script}"'},
        {"pid": 910202, "created": None,
         "cmdline": f'python.exe "{script}"'},
        {"pid": 910203, "created": None,
         "cmdline": f'python.exe "{script}" --engine-child'},
        {"pid": 910204, "created": None,
         "cmdline": f'python.exe "{script}" --engine-child'},
    ]
    v = wd.gs_verdict(procs, {"pid": 910201}, repo=repo)
    assert v.alive and sorted(v.pids) == [910201, 910202]
    # Twin start refused by the watchdog (alive, no spawn), and
    # the owner stop is sticky even when everything is dead.
    spawned = []
    out = wd.check_and_start(
        "GoldenSwing", lambda: v, ["python", script], tmp_path,
        tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 910205)
    assert out == "alive" and spawned == []
    (tmp_path / "mt5_KILL").write_text("stop", encoding="utf-8")
    out = wd.check_and_start(
        "GoldenSwing", False, ["python", script], tmp_path,
        tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 910205)
    assert out == "stopped" and spawned == []
    # Startup clear: newest start clears the older twin supervisor
    # + its engine, never its own venv-shim ancestor.
    shim = row(910206, NOW - timedelta(seconds=5))
    self_row = row(OWN, NOW, parent=910206)
    twin_sup = row(910207, NOW - timedelta(hours=1))
    twin_eng = row(910208, NOW - timedelta(hours=1),
                   fate="--engine-child", parent=910207)
    alive_table = [shim, self_row, twin_sup, twin_eng]
    dead_table = [shim, self_row]
    fake = FakeRun([alive_table] * 5 + [dead_table] * 3)
    rm._startup_clear(tmp_path, tmp_path / "j.jsonl", fake,
                      lambda text: None, sleep_fn=lambda s: None)
    killed = {c[2] for c in fake.kills if c[0] == "taskkill"}
    assert killed == {"910207", "910208"}
