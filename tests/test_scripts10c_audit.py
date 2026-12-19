"""Scripts round10 slice C: run_mt5 / autostart_lib /
autostart_watchdog / install_gs_autostart degenerate shapes.

New shapes beyond rounds 1-9 (each reproduced on base
ee47ba1): bare ``git`` version probe resolved through the
repo cwd (the bare-powershell planting shape, one binary
over); forward-slash root-relative Windows paths
(``/repo`` is drive-relative on Windows, the backslash twin
was refused in round 9) and extended-prefix paths with a
junk remainder; rc0 PowerShell answers carrying stderr
partial evidence read as conforming/installed/missing by
ensure/status/uninstall (the scan twin was hardened);
Basic/Digest authorization and --auth/--pwd/--private-key/
session/cookie secret shapes riding journals unredacted;
tick-lock stale window (120s) shorter than one honest tick
(two 60s PowerShell scans), so a live tick's lock broke
mid-recheck and a second tick could duplicate-start;
run_mt5 log appends writing through a symlinked ancestor
(the lib/watchdog copies refuse); SystemRoot/PATH
dot-component disguises (``C:\\Windows\\..\\evil``);
unbounded CLI argv on the watchdog/run_mt5 surfaces.

Scratch only: tmp_path files, fake runners/spawners,
monkeypatched environ/subprocess/os.name.  No real task,
process, or dangerous path is touched; secrets are
runtime-assembled markers.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import autostart_lib as lib
import autostart_watchdog as wd
import install_gs_autostart as inst
import run_mt5 as rm

ROOT = Path(__file__).resolve().parent.parent
MARK = "zz" + "mark" + "zz" + "42"


def _res(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(
        [], returncode, stdout=stdout, stderr=stderr)


def _spec(tmp_path):
    repo = tmp_path / "gs"
    (repo / "scripts").mkdir(parents=True)
    script = repo / "scripts" / "autostart_watchdog.py"
    script.write_text("# watchdog\n", encoding="utf-8")
    py = repo / ".venv" / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"MZ-fake")
    return lib.TaskSpec(
        name="GoldenSwing", python=py,
        arguments=f'"{script}" --gs', working_dir=repo,
        user="owner", description="d")


# ------------------------------------------------ bare git probe
def test_git_version_probe_never_bare_name(tmp_path, monkeypatch):
    """CreateProcess searches the cwd before PATH: a planted
    git.exe in the repo root ran at every engine/supervisor
    start.  The probe must resolve git through the sanitized
    PATH and spawn the absolute binary."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    git = bindir / "git"
    git.write_text("#!/bin/sh\necho abc1234\n", encoding="utf-8")
    git.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    seen = {}

    class Res:
        returncode = 0
        stdout = "abc1234\n"

    def fake_run(argv, **kw):
        seen["argv"] = argv
        seen["kw"] = kw
        return Res()

    monkeypatch.setattr(rm.subprocess, "run", fake_run)
    monkeypatch.setattr(rm, "_ENGINE_CODE_VERSION_CACHE", None)
    assert rm._engine_code_version() == "abc1234"
    assert seen["argv"][0] == str(git)
    assert "GIT_CONFIG_COUNT" not in (seen["kw"].get("env") or {})


def test_git_version_probe_no_path_git_is_unknown(monkeypatch):
    """No git on the sanitized PATH: unknown, never a bare
    name falling back to cwd/PATHEXT resolution."""
    monkeypatch.setenv("PATH", "/nonexistent-gs10c")
    calls = []
    monkeypatch.setattr(
        rm.subprocess, "run",
        lambda *a, **k: calls.append(a))
    monkeypatch.setattr(rm, "_ENGINE_CODE_VERSION_CACHE", None)
    assert rm._engine_code_version() == "unknown"
    assert calls == []


# ------------------------------------------- root-relative paths
def test_forward_slash_root_relative_is_junk_on_windows(
        monkeypatch):
    """``/repo`` on Windows is rooted on the CURRENT DRIVE:
    the registering/spawning process's drive decides where
    the task runs.  The backslash twin was refused in
    round 9; the slash twin read as absolute."""
    monkeypatch.setattr(os, "name", "nt")
    assert lib._path_junk("/repo")
    assert lib._path_junk("/repo/python.exe")
    assert not lib._path_junk(r"C:\repo")
    assert not lib._path_junk(r"\\server\share\repo")
    assert not rm._is_absolute_script_token(
        "/gs/scripts/run_mt5.py")
    assert rm._is_absolute_script_token(
        r"C:\gs\scripts\run_mt5.py")
    assert rm._is_absolute_script_token(
        r"\\server\share\run_mt5.py")
    assert rm._validated_journal_value("/data/j.jsonl") is None
    # A rooted-slash supervisor row is foreign/unproven,
    # never this copy alive.
    assert wd._gs_foreign_copy(
        "python.exe /gs/scripts/run_mt5.py", ROOT)


def test_posix_absolute_paths_still_honest():
    """Off Windows, /... is genuinely absolute: honest
    journal/spec paths keep working."""
    assert not lib._path_junk("/repo")
    assert rm._is_absolute_script_token("/gs/scripts/run_mt5.py")
    assert rm._validated_journal_value(
        "/data/j.jsonl") == "/data/j.jsonl"
    assert rm._validated_journal_value(
        r"C:\data\j.jsonl") == r"C:\data\j.jsonl"
    assert rm._validated_journal_value(
        r"\\server\share\j.jsonl") == r"\\server\share\j.jsonl"


def test_backslash_root_relative_journal_refused():
    """``\\data\\j.jsonl``: supervisor resolve() and the
    engine's Path() land on different drives' roots."""
    assert rm._validated_journal_value(r"\data\j.jsonl") is None
    assert rm._validated_journal_value(r"\j.jsonl") is None


def test_extended_prefix_junk_remainder_refused():
    """``\\\\?\\foo\\python.exe`` names no file Windows can
    open (extended paths need a drive or UNC remainder),
    yet read as a clean absolute path: a string-perfect
    ghost task."""
    assert lib._path_junk(r"\\?\foo\python.exe")
    assert lib._path_junk("//?/foo/python.exe")
    assert lib._path_junk(r"\\.\foo")
    assert lib._path_junk(r"\\?\UNC\hostonly")
    assert not lib._path_junk(r"\\?\C:\gs\python.exe")
    assert not lib._path_junk(r"\\?\UNC\host\share\gs")
    assert not lib._path_junk("//?/C:/gs/python.exe")


# ------------------------------------- stderr partial evidence
def test_ensure_stderr_partial_never_conforming(tmp_path):
    spec = _spec(tmp_path)
    exp = lib.expected_action_line(spec)
    # rc0 + conforming shape + stderr: a partial CIM answer.
    assert lib.ensure_installed(
        spec, tmp_path,
        runner=lambda s: _res(exp, 0, "CIM partial failure"),
        platform="win32") == "failed"
    # Register rc0 + stderr: not installed on that word.
    seq = [_res("MISSING"), _res("", 0, "register partial"),
           _res(exp)]
    assert lib.ensure_installed(
        spec, tmp_path, runner=lambda s: seq.pop(0),
        platform="win32") == "failed"
    # Verify rc0 + stderr + conforming: unverified.
    seq = [_res("MISSING"), _res(),
           _res(exp, 0, "verify partial")]
    assert lib.ensure_installed(
        spec, tmp_path, runner=lambda s: seq.pop(0),
        platform="win32") == "failed"


def test_ensure_honest_clean_stderr_still_works(tmp_path):
    spec = _spec(tmp_path)
    exp = lib.expected_action_line(spec)
    assert lib.ensure_installed(
        spec, tmp_path, runner=lambda s: _res(exp),
        platform="win32") == "present"
    seq = [_res("MISSING"), _res(), _res(exp)]
    assert lib.ensure_installed(
        spec, tmp_path, runner=lambda s: seq.pop(0),
        platform="win32") == "installed"


def test_install_status_uninstall_stderr_partial(
        tmp_path, monkeypatch):
    spec = _spec(tmp_path)
    monkeypatch.setattr(
        inst.lib, "is_windows_platform", lambda *a, **k: True)
    monkeypatch.setattr(
        inst, "_specs", lambda devon_path=None: [spec])
    monkeypatch.setattr(
        inst.lib, "run_ps",
        lambda s: _res(lib.expected_action_line(spec), 0,
                       "partial CIM error"))
    assert inst.status() == 1
    monkeypatch.setattr(
        inst.lib, "run_ps",
        lambda s: _res("MISSING", 0, "partial CIM error"))
    assert inst.uninstall() == 1
    # Honest clean answers still read healthy.
    monkeypatch.setattr(
        inst.lib, "run_ps",
        lambda s: _res(lib.expected_action_line(spec)))
    assert inst.status() == 0
    monkeypatch.setattr(
        inst.lib, "run_ps", lambda s: _res("MISSING"))
    assert inst.uninstall() == 0


# --------------------------------------------------- redaction
def test_redact_basic_digest_and_session_shapes():
    for text in (
            f"Authorization: Basic {MARK} --symbol XAUUSDm",
            f"Authorization: Digest {MARK}",
            f"Basic {MARK}",
            f"session={MARK}",
            f"session_id={MARK}",
            f"cookie={MARK}",
            f"token_id={MARK}"):
        out = lib._redact_secrets(text)
        assert MARK not in out, text
    # Mode evidence stays visible.
    out = lib._redact_secrets(
        f"Authorization: Basic {MARK} --symbol XAUUSDm")
    assert "--symbol XAUUSDm" in out and "Basic" in out


def test_redact_cmdline_auth_pwd_private_key():
    cmd = (f"python run_mt5.py --auth {MARK} --pwd {MARK} "
           f"--private-key {MARK} --session {MARK} "
           f"Authorization: Basic {MARK} "
           "--no-allow-live --symbol XAUUSDm")
    out = rm._redact_cmdline(cmd)
    assert MARK not in out
    assert "--no-allow-live" in out
    assert "XAUUSDm" in out
    assert MARK not in rm._first_line(
        f"Authorization: Basic {MARK}")
    assert MARK not in rm._first_line(f"session={MARK} failed")


def test_sanitize_one_line_redacts_secrets():
    """Marker/heartbeat/phase text rides the supervisor log,
    journal and alert through _sanitize_one_line, which
    stripped ANSI/bidi but never credentials."""
    out = rm._sanitize_one_line(
        f"phase token={MARK} Basic {MARK} session={MARK}")
    assert MARK not in out
    assert "phase" in out
    # The Windows session id in a LIVE TWIN banner is a
    # diagnostic, not a credential: it survives the log
    # sanitizer, while session=<value> above still masks.
    banner = rm._sanitize_one_line(
        "pid 6140 (started 2026-12-08 09:02 UTC; session 1; "
        "parent 4321); this supervisor: session unknown, "
        "user unknown")
    assert "session 1" in banner
    assert "session unknown" in banner
    assert "parent 4321" in banner


# --------------------------------------------------- tick lock
def test_tick_lock_survives_one_honest_tick(tmp_path):
    """One honest tick runs TWO PowerShell scans (verdict +
    pre-spawn recheck), each allowed PS_TIMEOUT_S: a lock
    aged past 120s can still be a live tick mid-recheck.
    Breaking it lets a second tick duplicate-start."""
    assert wd.LOCK_STALE_S > 2 * lib.PS_TIMEOUT_S
    lock = tmp_path / "autostart_goldenswing.lock"
    lock.write_text("other:1:tok", encoding="utf-8")
    aged = time.time() - (2 * lib.PS_TIMEOUT_S + 30)
    os.utime(lock, (aged, aged))
    with wd.tick_lock(tmp_path, "GoldenSwing") as held:
        assert held is False
    # A genuinely crashed tick's lock still breaks.
    aged = time.time() - (wd.LOCK_STALE_S + 60)
    os.utime(lock, (aged, aged))
    with wd.tick_lock(tmp_path, "GoldenSwing") as held:
        assert held is True


# --------------------------------------- append ancestor links
def test_run_mt5_append_refuses_symlinked_ancestor(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises((OSError, ValueError)), \
            rm._open_append_regular(
                link / "mt5_SUPERVISOR.log") as fh:
        fh.write("x\n")
    assert not (real / "mt5_SUPERVISOR.log").exists()
    # Honest direct path still appends.
    with rm._open_append_regular(
            real / "mt5_SUPERVISOR.log") as fh:
        fh.write("x\n")
    assert (real / "mt5_SUPERVISOR.log").read_text(
        encoding="utf-8") == "x\n"


def test_pid_and_death_marker_refuse_symlinked_ancestor(
        tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    rm._write_supervisor_pid_file(
        link / "mt5_SUPERVISOR", "run1", "2026-12-19T00:00:00Z")
    assert not (real / "mt5_SUPERVISOR").exists()
    alerts = []
    assert rm._supervisor_give_up(
        link, "named death", alerts.append) == 1
    assert not (real / "mt5_DEATH").exists()
    assert alerts  # give-up stays loud even when marker refused
    # Honest dir: both land.
    rm._write_supervisor_pid_file(
        real / "mt5_SUPERVISOR", "run1", "2026-12-19T00:00:00Z")
    assert (real / "mt5_SUPERVISOR").exists()
    assert rm._supervisor_give_up(
        real, "named death", alerts.append) == 1
    assert "GIVING UP" in (real / "mt5_DEATH").read_text(
        encoding="utf-8")


# --------------------------------- SystemRoot / PATH disguises
def test_systemroot_dot_component_disguise_refused(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows\..\evil")
    monkeypatch.delenv("windir", raising=False)
    assert lib._powershell_exe() == "powershell.exe"
    assert rm._system_binary("taskkill") == "taskkill.exe"
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    assert lib._powershell_exe().startswith("C:\\Windows\\")
    assert rm._system_binary("taskkill") == \
        r"C:\Windows\System32\taskkill.exe"


def test_spawn_path_dot_component_and_rooted_dropped(
        monkeypatch):
    env = rm._sanitize_spawn_env(
        {"PATH": r"C:\Windows\..\evil;C:\Windows\System32"})
    assert env["PATH"] == r"C:\Windows\System32"
    monkeypatch.setenv(
        "PATH", r"C:\Windows\..\evil;C:\Windows\System32")
    assert wd._spawn_env()["PATH"] == r"C:\Windows\System32"
    # Rooted-slash PATH entry on Windows is drive-relative.
    monkeypatch.setattr(os, "name", "nt")
    env = rm._sanitize_spawn_env(
        {"PATH": r"/evil/bin;C:\Windows\System32"})
    assert env["PATH"] == r"C:\Windows\System32"
    monkeypatch.setenv("PATH", r"/evil/bin;C:\Windows\System32")
    assert wd._spawn_env()["PATH"] == r"C:\Windows\System32"


# ------------------------------------------------------ CLI caps
def test_cli_argv_bounded(monkeypatch):
    with pytest.raises(SystemExit):
        wd.main(["--gs"] + ["x" * 100] * 20)
    with pytest.raises(SystemExit):
        rm._argv_guard(rm._engine_arg_parser(),
                       ["--symbol", "x" * 100000])
    with pytest.raises(SystemExit):
        rm._argv_guard(rm._engine_arg_parser(),
                       ["--no-allow-live"] * 100)
    # Honest shapes pass the guard.
    rm._argv_guard(rm._engine_arg_parser(),
                   ["--detach", "--no-allow-live",
                    "--journal", "data/mt5_journal.jsonl"])


# ------------------------------------------- honest controls
def test_honest_no_allow_live_start_pinned(monkeypatch):
    """--no-allow-live is a start, never a refusal: main
    hands it to the supervisor fate intact, and the
    watchdog spawns it without reading it as arming live."""
    seen = {}
    monkeypatch.setattr(
        rm, "_self_install_autostart", lambda jd: None)
    monkeypatch.setattr(
        rm, "_supervise",
        lambda argv: seen.update(argv=argv) or 0)
    assert rm.main(["--no-allow-live"]) == 0
    assert seen["argv"] == ["--no-allow-live"]
    assert not wd._argv_arms_live(
        ["python.exe", "run_mt5.py", "--detach",
         "--no-allow-live"])


def test_composed_watchdog_tick_honest(tmp_path):
    """Composed rehearsal: dead verdict with secret-bearing
    evidence -> lock -> backoff record -> spawn of the
    honest demo-only argv -> journaled, redacted."""
    spawns = []
    verdict = wd.Verdict(
        False, f"scan: dead; Authorization: Basic {MARK}")
    result = wd.check_and_start(
        "GoldenSwing", lambda: verdict,
        [str(Path(sys.executable)),
         str(ROOT / "scripts" / "run_mt5.py"),
         "--detach", "--no-allow-live"],
        ROOT, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242)
    assert result == "started"
    assert spawns and "--no-allow-live" in spawns[0]
    journal = (tmp_path / "autostart.log").read_text(
        encoding="utf-8")
    assert "started detached" in journal
    assert MARK not in journal
    # Second tick while alive: no duplicate spawn.
    alive = wd.Verdict(True, "scan: run_mt5.py entrypoint")
    result = wd.check_and_start(
        "GoldenSwing", lambda: alive, spawns[0], ROOT, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4243)
    assert result == "alive"
    assert len(spawns) == 1


def test_registry_unchanged_139():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "139" in text
