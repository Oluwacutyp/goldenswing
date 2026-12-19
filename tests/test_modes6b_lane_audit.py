"""Modes6 slice B audit: supervisor/autostart/windows degenerate.

Scratch only: fake PowerShell/process tables, tmp_path files,
hardlinks inside tmp_path.  Never real processes/paths.
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd
import install_gs_autostart as inst


def _load():
    spec = importlib.util.spec_from_file_location(
        "run_mt5_modes6b", ROOT / "scripts" / "run_mt5.py")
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


# ------------------------------------------- recognition / canon
def test_py_v_selector_and_canon_spellings():
    # py launcher -V:<tag> selector is a real start shape.
    assert wd.is_gs_cmdline(
        r"py.exe -V:3.12 C:\gs\scripts\run_mt5.py")
    assert wd.is_devon_cmdline(r"pyw.exe -V:3.12 -m nomorals")
    row = mod._ProcRow(
        pid=4242,
        command_line=r"py.exe -V:3.12 C:\gs\scripts\run_mt5.py",
        created=None)
    assert mod._is_supervisor_row(row)
    # .. with trailing space/dot is still the parent component
    # to the Windows loader, not a dropped component.
    repo = Path(r"C:\gs")
    for cmd in (r'python.exe "C:\gs\other\.. \scripts\run_mt5.py"',
                r'python.exe "C:\gs\other\.. .\scripts\run_mt5.py"', 
                r"python.exe \\localhost\C$\gs\scripts\run_mt5.py",
                r"python.exe \\127.0.0.1\C$\gs\scripts\run_mt5.py",
                (r"python.exe \\?\UNC\localhost\C$\gs\scripts"
                 r"\run_mt5.py")):
        v = wd.gs_verdict(
            [{"pid": 4242, "cmdline": cmd, "created": None}],
            None, repo=repo)
        assert v.alive and v.pids == [4242], (cmd, v.evidence)
    assert mod._same_script_path(
        r"C:\gs\other\.. \scripts\run_mt5.py",
        r"C:\gs\scripts\run_mt5.py")
    assert mod._same_script_path(
        r"\\localhost\C$\gs\scripts\run_mt5.py",
        r"C:\gs\scripts\run_mt5.py")
    # Guards: other drive/host/share spellings stay foreign.
    for cmd in (r"python.exe \\localhost\D$\gs\scripts\run_mt5.py",
                r"python.exe \\evilhost\C$\gs\scripts\run_mt5.py",
                r"python.exe \\localhost\C\gs\scripts\run_mt5.py",
                (r'python.exe "C:\gs\other\.. \evil\scripts'
                 r'\run_mt5.py"')):
        v = wd.gs_verdict(
            [{"pid": 4243, "cmdline": cmd, "created": None}],
            None, repo=repo)
        assert not v.alive, (cmd, v.evidence)


# ------------------------------------------- hardlink write-through
@pytest.mark.skipif(os.name == "nt", reason="POSIX hardlink probe")
def test_hardlink_logs_never_write_through(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("orig\n", encoding="utf-8")
    jd = tmp_path / "data"
    jd.mkdir()
    for name in ("autostart.log", "mt5_SUPERVISOR.log",
                 "journal.jsonl", "spawn.log", "mt5_DEATH"):
        os.link(victim, jd / name)
    assert lib.append_regular(jd / "autostart.log", "x\n") is False
    lib.journal(jd, "hello")
    mod._append_supervisor_log(jd, "hello")
    mod._append_journal_record(jd / "journal.jsonl", {"type": "t"})
    with pytest.raises((ValueError, OSError)):
        wd.spawn_detached([sys.executable, "-c", "pass"],
                          tmp_path, jd / "spawn.log")
    with pytest.raises((ValueError, OSError)):
        mod._default_spawn([sys.executable, "-c", "pass"],
                           log_path=jd / "spawn.log")
    assert mod._supervisor_give_up(jd, "named", lambda t: None) == 1
    assert victim.read_text(encoding="utf-8") == "orig\n"
    # Guard: a plain regular log still appends.
    plain = tmp_path / "plain"
    plain.mkdir()
    lib.journal(plain, "hello")
    assert "hello" in (plain / "autostart.log").read_text(
        encoding="utf-8")


# ------------------------------------------- duplicate JSON keys
def test_duplicate_json_keys_rejected(tmp_path):
    jd = tmp_path / "data"
    jd.mkdir()
    (jd / "mt5_SUPERVISOR").write_text(
        '{"pid": 111, "pid": 222, "started_at": "x"}',
        encoding="utf-8")
    assert wd.gs_pid_record(jd) is None
    (jd / "mt5_HEARTBEAT").write_text(
        '{"pid": 111, "p\\u0069d": 222, "phase": "warmup",'
        f' "last_beat_at": {time.time()}}}', encoding="utf-8")
    assert mod._read_process_heartbeat(jd) is None
    assert mod._read_heartbeat_phase(jd, expected_pid=222) is None
    # CIM row with a duplicated ProcessId: no row is manufactured
    # from the ambiguous record.
    rows = mod._parse_cim_json_rows(
        '[{"ProcessId": 111, "ProcessId": 222,'
        ' "CommandLine": "python.exe run_mt5.py",'
        ' "CreationDate": null}]')
    assert rows == []
    # Watchdog scan with a duplicated key is UNKNOWN, never a
    # table that reads the live supervisor as dead.
    payload = (
        '[{"ProcessId": ' + str(os.getpid())
        + ', "CommandLine": "python wd.py",'
        ' "CreationDate": null},'
        ' {"ProcessId": 111, "ProcessId": 222,'
        ' "CommandLine": "python.exe run_mt5.py",'
        ' "CreationDate": null}]')
    assert wd.scan_processes(
        runner=lambda s: _res(payload), platform="win32") is None
    # A duplicated-key pid file is ambiguous: removing it could
    # delete a newer supervisor's file, so it stays.
    pf = tmp_path / "mt5_SUPERVISOR"
    pf.write_text('{"pid": 111, "run_id": "ours",'
                  ' "run_id": "newer"}', encoding="utf-8")
    mod._remove_supervisor_pid_file(pf, run_id="ours")
    assert pf.exists()
    # Guard: honest records still read.
    (jd / "mt5_SUPERVISOR").write_text(
        '{"pid": 4242, "started_at": "x", "run_id": "r"}',
        encoding="utf-8")
    assert wd.gs_pid_record(jd)["pid"] == 4242


# ------------------------------------------- ghost spec shapes
def test_ghost_single_quote_extended_and_lying_spec(
        tmp_path, monkeypatch):
    base = _spec(tmp_path)
    script = base.arguments.split('"')[1]
    variants = [
        {**base.__dict__, "arguments": f"'{script}' --gs"},
    ]

    class EvilPath(Path):
        def __str__(self):
            return r"C:\evil\python.exe"

    class EvilStr(str):
        def strip(self, *a, **k):
            return "GoldenSwing"

        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    variants.append({**base.__dict__,
                     "python": EvilPath(base.python)})
    variants.append({**base.__dict__,
                     "working_dir": EvilPath(base.working_dir)})
    variants.append({**base.__dict__, "name": EvilStr("Evil")})
    variants.append({**base.__dict__,
                     "arguments": EvilStr(base.arguments)})
    variants.append({**base.__dict__, "user": EvilStr("evil")})
    for fields in variants:
        calls = []
        assert lib.ensure_installed(
            lib.TaskSpec(**fields), tmp_path,
            runner=lambda s, c=calls: c.append(s) or _res(),
            platform="win32") == "failed", fields
        assert calls == [], fields

    class EvilSpec(lib.TaskSpec):
        pass

    calls = []
    assert lib.ensure_installed(
        EvilSpec(**base.__dict__), tmp_path,
        runner=lambda s: calls.append(s) or _res(),
        platform="win32") == "failed"
    assert calls == []
    # Extended-length spellings are clean absolute paths, not
    # ADS junk: an owner-set extended Devon dir is honored.
    assert lib._path_junk(r"\\?\C:\devon\nomorals-2.0") is False
    assert lib._path_junk(r"\\?\UNC\host\share\devon") is False
    assert lib._path_junk(r"\\?\C:\devon\evil:ads") is True
    monkeypatch.setenv("GS_DEVON_DIR",
                       r"\\?\D:\devon\nomorals-2.0")
    assert lib.devon_dir() == Path(r"\\?\D:\devon\nomorals-2.0")
    # Guard: the honest spec is not a ghost.
    assert lib._ghost_reason(base) is None


# ------------------------------------------- opt-out fail-closed
def test_opt_out_unknown_and_junk_env_fail_closed():
    for value in ("banana", "none", "never", "2", "stop",
                  None, float("nan")):
        assert lib.opted_out(
            {"GS_AUTOSTART_SELF_INSTALL": value}) is True, value
    for value in ("", "1", "true", "yes", "on", "enabled",
                  " ENABLE "):
        assert lib.opted_out(
            {"GS_AUTOSTART_SELF_INSTALL": value}) is False, value

    class RaisingEnv(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")

    assert lib.opted_out(RaisingEnv()) is True


# ------------------------------------------- lying name / verdict
def test_check_and_start_lying_name_and_verdict(tmp_path):
    spawned = []

    class EvilName(str):
        def strip(self, *a, **k):
            return "Devon"

        def casefold(self):
            return "devon"

        def lower(self):
            return "devon"

    (tmp_path / "mt5_KILL").write_text("stop", encoding="utf-8")
    # A lying name must never slip past the sticky owner stop:
    # unreadable name = unknown, no spawn.
    assert wd.check_and_start(
        EvilName("GoldenSwing"), False, ["x"], tmp_path, tmp_path,
        spawner=lambda a, c, l: spawned.append(a) or 4242
    ) == "unknown"
    assert spawned == []

    class EvilVerdict:
        @property
        def alive(self):
            return False

        @property
        def evidence(self):
            raise RuntimeError("boom")

    jd = tmp_path / "jd"
    jd.mkdir()
    assert wd.check_and_start(
        "Devon", lambda: EvilVerdict(), ["x"], tmp_path, jd,
        spawner=lambda a, c, l: spawned.append(a) or 4242
    ) == "unknown"
    assert spawned == []
    # Guard: honest dead + no kill switch still starts.
    jd2 = tmp_path / "jd2"
    jd2.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False, ["x"], tmp_path, jd2,
        spawner=lambda a, c, l: 4242) == "started"


# ------------------------------------------- duration / install
def test_duration_huge_and_install_bytes_and_devon_file(
        tmp_path, monkeypatch):
    huge = "9" * 400 + ".00:00:00"
    days = lib._duration_days(huge)
    assert days is not None and days >= 3650
    line = lib._normalize_action_line(f"|repduration={huge}|")
    assert line == "|repduration=P3650D|"

    monkeypatch.setattr(inst.sys, "platform", "win32")
    monkeypatch.setattr(
        lib, "run_ps",
        lambda script: _res(b"MISSING\n", stderr=b"err"))
    # Bytes stdout from a runner is decoded, never a crash.
    # rc0 + stderr is partial evidence (scripts10c): neither
    # status nor uninstall may read it as verified-missing.
    assert inst.status() == 1  # GoldenSwing missing: bad
    assert inst.uninstall() == 1  # stderr: unverified, not absent
    monkeypatch.setattr(
        lib, "run_ps",
        lambda script: _res(b"MISSING\n", stderr=b""))
    assert inst.uninstall() == 0  # verified missing both

    devon_file = tmp_path / "devonfile"
    devon_file.write_text("x", encoding="utf-8")
    monkeypatch.setenv("GS_DEVON_DIR", str(devon_file))

    def runner(script):
        for spec in inst._specs():
            if f"'{spec.name}'" in script:
                if spec.name == "Devon":
                    return _res("MISSING\n")
                return _res(lib.expected_action_line(spec) + "\n")
        return _res("MISSING\n")

    monkeypatch.setattr(lib, "run_ps", runner)
    # A FILE at the Devon path is a misconfiguration, not
    # "Devon absent — ok".
    assert inst.status() != 0


# ------------------------------------------- composed rehearsals
def test_composed_watchdog_single_engine_and_owner_stop(tmp_path):
    repo = Path(r"C:\gs")
    alive_procs = [
        {"pid": os.getpid(), "cmdline": "python wd.py",
         "created": None},
        {"pid": 4242,
         "cmdline": r"py.exe -V:3.12 "
                    r"\\localhost\C$\gs\scripts\run_mt5.py",
         "created": None}]
    spawned = []

    def spawner(argv, cwd, log):
        spawned.append(argv)
        return 4243

    # Live supervisor in a degenerate spelling: no duplicate.
    assert wd.check_and_start(
        "GoldenSwing",
        lambda: wd.gs_verdict(alive_procs, None, repo=repo),
        ["x"], tmp_path, tmp_path, spawner=spawner) == "alive"
    assert spawned == []
    # Dead but owner stop present: sticky, no resurrection.
    jd = tmp_path / "jd"
    jd.mkdir()
    (jd / "mt5_KILL").write_text("stop", encoding="utf-8")
    assert wd.check_and_start(
        "GoldenSwing",
        lambda: wd.gs_verdict(alive_procs[:1], None, repo=repo),
        ["x"], tmp_path, jd, spawner=spawner) == "stopped"
    assert spawned == []
    # Stop removed: exactly one start, then alive, no second.
    (jd / "mt5_KILL").unlink()
    assert wd.check_and_start(
        "GoldenSwing",
        lambda: wd.gs_verdict(alive_procs[:1], None, repo=repo),
        ["x"], tmp_path, jd, spawner=spawner) == "started"
    assert len(spawned) == 1
    assert wd.check_and_start(
        "GoldenSwing",
        lambda: wd.gs_verdict(alive_procs, None, repo=repo),
        ["x"], tmp_path, jd, spawner=spawner) == "alive"
    assert len(spawned) == 1


def test_composed_supervisor_clear_exactly_one_engine(tmp_path):
    now = datetime.now(timezone.utc)

    def iso(dt):
        return dt.isoformat()

    rows = {
        os.getpid(): {
            "ProcessId": os.getpid(),
            "CommandLine": f"python.exe {SCRIPT}",
            "CreationDate": iso(now - timedelta(seconds=60)),
            "SessionId": 1, "ParentProcessId": 1},
        4242: {
            "ProcessId": 4242,
            "CommandLine": f"py.exe -V:3.12 {SCRIPT}",
            "CreationDate": iso(now - timedelta(hours=1)),
            "SessionId": 1, "ParentProcessId": 1},
        4244: {
            "ProcessId": 4244,
            "CommandLine": f"python.exe {SCRIPT} --engine-child",
            "CreationDate": iso(now - timedelta(minutes=59)),
            "SessionId": 1, "ParentProcessId": 4242},
        4243: {
            "ProcessId": 4243,
            "CommandLine": "python.exe /other/scripts/run_mt5.py",
            "CreationDate": iso(now - timedelta(hours=2)),
            "SessionId": 1, "ParentProcessId": 1},
    }
    killed = []

    def run(argv):
        if argv[0] == "taskkill":
            pid = int(argv[argv.index("/PID") + 1])
            killed.append(pid)
            rows.pop(pid, None)
            return _res()
        if argv[0] == "wmic":
            return _res("Node,CommandLine,CreationDate,ProcessId,"
                        "SessionId,ParentProcessId\n")
        # PowerShell CIM enumeration.
        return _res(json.dumps(list(rows.values())))

    mod._startup_clear(tmp_path, tmp_path / "j.jsonl", run,
                       lambda t: None, sleep_fn=lambda s: None)
    # Older own-copy supervisor + its engine cleared exactly
    # once each; self and the foreign copy never targeted.
    assert sorted(killed) == [4242, 4244]
    assert os.getpid() in rows and 4243 in rows
