"""Modes5 slice B audit: supervisor/autostart/windows degenerate.

Scratch only: fake PowerShell/process tables, tmp_path files,
symlinks/FIFOs inside tmp_path.  Never real processes/paths.
"""
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd
import install_gs_autostart as inst


def _load():
    spec = importlib.util.spec_from_file_location(
        "run_mt5_modes5b", ROOT / "scripts" / "run_mt5.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


mod = _load()
SCRIPT = ROOT / "scripts" / "run_mt5.py"


def _res(stdout="", rc=0, stderr=""):
    return subprocess.CompletedProcess([], rc, stdout=stdout,
                                       stderr=stderr)


def _spec(tmp_path, **over):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    script = repo / "scripts" / "autostart_watchdog.py"
    script.write_text("# wd\n", encoding="utf-8")
    py = tmp_path / "python.exe"
    py.write_bytes(b"MZ-fake")
    fields = {"name": "GoldenSwing", "python": py,
              "arguments": f'"{script}" --gs',
              "working_dir": repo, "user": "owner",
              "description": "d"}
    fields.update(over)
    return lib.TaskSpec(**fields)


# ------------------------------------------- watchdog recognition
def test_watchdog_recognizes_real_interpreter_shapes():
    for cmd in (
            r"python.exe -uX utf8 C:\gs\scripts\run_mt5.py",
            r"python.exe -W ignore -X utf8 C:\gs\scripts\run_mt5.py",
            (r"python.exe --check-hash-based-pycs=always "
             r"C:\gs\scripts\run_mt5.py"),
            r"py.exe -3.12-64 C:\gs\scripts\run_mt5.py",
            r"py.exe -64 C:\gs\scripts\run_mt5.py",
            r"python.exe C:\gs\scripts\run_mt5.py.",
            r"python.exe. C:\gs\scripts\run_mt5.py",
            r"python.exe C:\gs\scripts\run_mt5.py:hidden",
            r"C:\gs\scripts\run_mt5.py",
            r"\\?\C:\gs\scripts\run_mt5.py"):
        assert wd.is_gs_cmdline(cmd), cmd
    for cmd in (r"python.exe -uX utf8 -m nomorals",
                (r"python.exe --check-hash-based-pycs=always "
                 r"-m nomorals"),
                r"nomorals.exe. run",
                r"python.exe C:\devon\nomorals\__main__.py."):
        assert wd.is_devon_cmdline(cmd), cmd
    # Guards: mentions / other fates stay not-alive.
    for cmd in (r"python.exe -uX utf8 other.py C:\gs\run_mt5.py",
                r"python.exe -m pytest run_mt5.py",
                r"python.exe C:\gs\scripts\run_mt5.py --engine-child"):
        assert not wd.is_gs_cmdline(cmd), cmd


def test_watchdog_foreign_copy_canonical_spellings(tmp_path):
    repo = Path(r"C:\gs")
    for cmd in (r"python.exe \\?\C:\gs\scripts\run_mt5.py",
                r"python.exe C:\gs\scripts\..\scripts\run_mt5.py",
                r"python.exe C:\GS\SCRIPTS\RUN_MT5.PY.",
                r"python.exe C:\gs\scripts\run_mt5.py:hidden"):
        v = wd.gs_verdict(
            [{"pid": 4242, "cmdline": cmd, "created": None}],
            None, repo=repo)
        assert v.alive and v.pids == [4242], (cmd, v.evidence)
    v = wd.gs_verdict(
        [{"pid": 4243, "cmdline":
          r"python.exe C:\other\scripts\run_mt5.py",
          "created": None}], None, repo=repo)
    assert not v.alive and "different copy" in v.evidence


def test_supervisor_extended_and_ads_script_is_own_copy():
    own = r"C:\gs\scripts\run_mt5.py"
    for token in (r"\\?\C:\gs\scripts\run_mt5.py",
                  r"\\.\C:\gs\scripts\run_mt5.py",
                  r"C:\gs\scripts\run_mt5.py:hidden",
                  r"C:\gs\scripts\run_mt5.py."):
        assert mod._same_script_path(token, own), token
    row = mod._ProcRow(
        pid=4242,
        command_line=r"python.exe \\?\C:\gs\scripts\run_mt5.py",
        created=None, session_id=1, parent_pid=1)
    assert mod._is_supervisor_row(row)
    assert not mod._same_script_path(
        r"\\?\C:\other\scripts\run_mt5.py", own)


# ------------------------------------------- ghost autostart spec
def test_ghost_spec_relative_name_and_arguments(tmp_path,
                                                 monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "python.exe").write_bytes(b"MZ")
    (tmp_path / "wd.py").write_text("# wd\n", encoding="utf-8")
    base = _spec(tmp_path)
    variants = [
        {**base.__dict__, "python": Path("python.exe")},
        {**base.__dict__, "working_dir": Path(".")},
        {**base.__dict__, "arguments": '"wd.py" --gs'},
        {**base.__dict__, "name": "../evil"},
        {**base.__dict__, "name": r"Foo\Bar"},
        {**base.__dict__, "name": "GoldenSwing\n"},
        {**base.__dict__, "name": " GoldenSwing "},
        {**base.__dict__, "name": "GoldenSwing."},
        {**base.__dict__, "name": "CON"},
        {**base.__dict__,
         "arguments": base.arguments.replace("--gs", "--help")},
        {**base.__dict__,
         "arguments": base.arguments.replace(" --gs", "")},
        {**base.__dict__, "arguments": base.arguments + " extra"},
        {**base.__dict__,
         "arguments": base.arguments.replace("--gs", "--devon --gs")},
    ]
    for fields in variants:
        calls = []
        assert lib.ensure_installed(
            lib.TaskSpec(**fields), tmp_path,
            runner=lambda s, c=calls: c.append(s) or _res(),
            platform="win32") == "failed", fields
        assert calls == [], fields
    # Guard: the conforming spec still registers/verifies.
    state = {"line": "MISSING"}

    def runner(script):
        if "Register-ScheduledTask" in script:
            state["line"] = lib.expected_action_line(base)
        return _res(state["line"] + "\n")

    assert lib.ensure_installed(base, tmp_path, runner=runner,
                                platform="win32") == "installed"


def test_junk_env_and_devon_dir_fail_closed(tmp_path, monkeypatch):
    assert lib.opted_out([]) is True
    assert lib.opted_out("junk") is True
    assert lib.opted_out({}) is False
    # force only as exact True overrides the opt-out.
    results = lib.self_install(
        tmp_path, platform="win32", runner=lambda s: _res(),
        env={"GS_AUTOSTART_SELF_INSTALL": "0"}, force="false")
    assert results == {"GoldenSwing": "opted-out",
                       "Devon": "opted-out"}
    for junk in (r"C:devon", r"\devon", "C:\\devon\\evil:ads",
                 "C:\\devon\\x\ny", r"C:\CON\devon"):
        monkeypatch.setenv("GS_DEVON_DIR", junk)
        assert lib.devon_dir() == Path(r"C:\devon\nomorals-2.0"), junk
    monkeypatch.setenv("GS_DEVON_DIR", str(tmp_path))
    assert lib.devon_dir() == tmp_path
    assert lib._valid_task_user(r"DOMAIN\.") is None
    assert lib._valid_task_user(r"DOMAIN\..") is None
    assert lib._valid_task_user("owner.") is None


def test_install_status_devon_present_but_task_missing(
        tmp_path, monkeypatch):
    monkeypatch.setattr(inst.sys, "platform", "win32")
    monkeypatch.setenv("GS_DEVON_DIR", str(tmp_path))

    def runner(script):
        for spec in inst._specs():
            if f"'{spec.name}'" in script:
                if spec.name == "Devon":
                    return _res("MISSING\n")
                return _res(lib.expected_action_line(spec) + "\n")
        return _res("MISSING\n")

    monkeypatch.setattr(lib, "run_ps", runner)
    assert inst.status() != 0


# ------------------------------------------- symlink / FIFO writes
def _victim(tmp_path, name="victim.txt"):
    victim = tmp_path / name
    victim.write_text("orig\n", encoding="utf-8")
    return victim


def test_append_logs_never_write_through_symlink(tmp_path):
    jd = tmp_path / "data"
    jd.mkdir()
    victim = _victim(tmp_path)
    (jd / "autostart.log").symlink_to(victim)
    lib.journal(jd, "hello")
    (jd / "mt5_SUPERVISOR.log").symlink_to(victim)
    mod._append_supervisor_log(jd, "hello")
    (jd / "journal.jsonl").symlink_to(victim)
    mod._append_journal_record(jd / "journal.jsonl", {"type": "t"})
    (jd / "mt5_DEATH").symlink_to(victim)
    assert mod._supervisor_give_up(jd, "named", lambda t: None) == 1
    assert victim.read_text(encoding="utf-8") == "orig\n"
    # Guard: a plain regular log still appends.
    plain = tmp_path / "plain"
    plain.mkdir()
    lib.journal(plain, "hello")
    assert "hello" in (plain / "autostart.log").read_text(
        encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="POSIX FIFO")
def test_fifo_logs_and_pid_record_never_block(tmp_path):
    jd = tmp_path / "data"
    jd.mkdir()
    os.mkfifo(jd / "autostart.log")
    os.mkfifo(jd / "mt5_SUPERVISOR")
    os.mkfifo(jd / "starts.json")

    def handler(signum, frame):
        raise TimeoutError("blocked on FIFO")

    old = signal.signal(signal.SIGALRM, handler)
    signal.setitimer(signal.ITIMER_REAL, 5)
    try:
        lib.journal(jd, "hello")
        assert wd.gs_pid_record(jd) is None
        assert wd._load_starts(jd / "starts.json") == []
        with pytest.raises((ValueError, OSError)):
            wd.spawn_detached([sys.executable, "-c", "pass"],
                              tmp_path, jd / "autostart.log")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def test_starts_tmp_symlink_never_writes_victim(tmp_path):
    state = tmp_path / "starts.json"
    victim = _victim(tmp_path)
    tmp = state.with_name(f"{state.name}.{os.getpid()}.tmp")
    tmp.symlink_to(victim)
    assert wd._save_starts(state, [time.time()]) is True
    assert victim.read_text(encoding="utf-8") == "orig\n"
    assert not state.is_symlink()
    assert wd._load_starts(state)


def test_spawn_log_symlink_refused(tmp_path):
    victim = _victim(tmp_path)
    log = tmp_path / "spawn.log"
    log.symlink_to(victim)
    with pytest.raises((ValueError, OSError)):
        wd.spawn_detached([sys.executable, "-c", "pass"],
                          tmp_path, log)
    with pytest.raises((ValueError, OSError)):
        mod._default_spawn([sys.executable, "-c", "pass"],
                           log_path=log)
    assert victim.read_text(encoding="utf-8") == "orig\n"


# ------------------------------------------- check_and_start junk
def test_check_and_start_junk_clock_and_journal(tmp_path):
    spawned = []
    # String journal_dir is a path spelling, not a crash.
    jd = tmp_path / "d1"
    jd.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False, ["x"], tmp_path, str(jd),
        spawner=lambda a, c, l: spawned.append(a) or 4242
    ) == "started"
    # A far-future injected now must not poison the backoff
    # record (future starts are filtered, so the crash loop
    # would hammer with no record).
    jd2 = tmp_path / "d2"
    jd2.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False, ["x"], tmp_path, jd2,
        now=time.time() + 10 * 365 * 86400,
        spawner=lambda a, c, l: 4242) == "started"
    starts = wd._load_starts(
        jd2 / "autostart_goldenswing_starts.json")
    assert starts and starts[0] <= time.time() + 300
    # A spawner returning our own pid / a huge pid started
    # nothing provable: fabricated "started" is refused.
    for pid in (os.getpid(), 2 ** 40):
        jd3 = tmp_path / f"d-{pid}"
        jd3.mkdir()
        assert wd.check_and_start(
            "Devon", False, ["x"], tmp_path, jd3,
            spawner=lambda a, c, l, p=pid: p) == "spawn-failed"


def test_tick_lock_release_never_follows_swapped_symlink(tmp_path):
    victim = _victim(tmp_path)
    with wd.tick_lock(tmp_path, "devon") as held:
        assert held
        lock = tmp_path / "autostart_devon.lock"
        lock.unlink()
        lock.symlink_to(victim)
    assert victim.read_text(encoding="utf-8") == "orig\n"
    assert lock.is_symlink()  # not ours: left alone


# ------------------------------------------- supervisor junk
def test_marker_pid_binding_spellings():
    for text in ("clean PID=999", "clean pid = 999",
                 "clean pid=999x", "clean pid=-1", "clean pid=0"):
        assert not mod._marker_pid_binding_ok(text, 123), text
    assert mod._marker_pid_binding_ok("clean pid=123", 123)
    assert mod._marker_pid_binding_ok("clean", 123)
    assert mod._marker_pid_binding_ok("clean xpid=999", 123)


def test_supervise_junk_argv_and_child_pid(tmp_path):
    assert mod._supervise("--symbol XAUUSD", journal_dir=tmp_path,
                          sleep_fn=lambda s: None,
                          alert_fn=lambda t: None,
                          spawn=lambda *a, **k: None,
                          max_attempts=1) == 1
    # Child handle claiming the supervisor's own pid: a marker
    # bound to that pid must not stop this supervisor, and the
    # heartbeat phase must not be named as the child's.
    (tmp_path / "mt5_STOPPED").write_text(
        f"clean pid={os.getpid()}\n", encoding="utf-8")
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps(
        {"pid": os.getpid(), "phase": "warmup:evil",
         "last_beat_at": time.time()}), encoding="utf-8")
    proc = SimpleNamespace(pid=os.getpid(), poll=lambda: 1)

    def spawn(argv, env=None, log_path=None):
        # Written during the child's lifetime (fresh marker).
        (tmp_path / "mt5_STOPPED").write_text(
            f"clean pid={os.getpid()}\n", encoding="utf-8")
        return proc

    assert mod._supervise([], journal_dir=tmp_path,
                          sleep_fn=lambda s: None,
                          alert_fn=lambda t: None,
                          spawn=spawn, max_attempts=1) == 1


def test_main_detach_spawn_failure_is_not_fabricated(
        tmp_path, monkeypatch):
    monkeypatch.delenv("GS_MT5_DETACHED", raising=False)

    def boom(argv, env=None, log_path=None):
        raise OSError("cannot spawn")

    monkeypatch.setattr(mod, "_default_spawn", boom)
    journal = tmp_path / "j.jsonl"
    assert mod.main(["--detach", "--journal", str(journal)]) == 1
    with pytest.raises(SystemExit):
        mod.main("--detach")


# ------------------------------------------- composed rehearsal
def test_composed_watchdog_alive_cluster_no_duplicate(tmp_path):
    procs = [
        {"pid": os.getpid(), "cmdline": "python wd.py",
         "created": None},
        {"pid": 4242,
         "cmdline": r"python.exe -uX utf8 "
                    + str(SCRIPT) + " --detach",
         "created": None}]
    spawned = []
    result = wd.check_and_start(
        "GoldenSwing",
        lambda: wd.gs_verdict(procs, None, repo=ROOT),
        ["x"], tmp_path, tmp_path,
        spawner=lambda a, c, l: spawned.append(a) or 4243)
    assert result == "alive" and spawned == []
    # Dead + symlink journal: starts, victim untouched.
    jd = tmp_path / "jd"
    jd.mkdir()
    victim = _victim(tmp_path, "victim2.txt")
    (jd / "autostart.log").symlink_to(victim)
    result = wd.check_and_start(
        "GoldenSwing",
        lambda: wd.gs_verdict(procs[:1], None, repo=ROOT),
        ["x"], tmp_path, jd,
        spawner=lambda a, c, l: 4243)
    assert result == "started"
    assert victim.read_text(encoding="utf-8") == "orig\n"
