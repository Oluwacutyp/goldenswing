"""Autostart self-provisioning: idempotent ensure, drift
repair, watchdog liveness decisions, crash-loop backoff.
All PowerShell/process interaction simulated — no Windows."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd


def _res(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(
        [], returncode, stdout=stdout, stderr=stderr)


class FakePS:
    """Simulated Task Scheduler: one task slot per name."""

    def __init__(self, installed=None):
        self.installed = dict(installed or {})
        self.registers = 0

    def __call__(self, script):
        if "Get-ScheduledTask" in script:
            for name, line in self.installed.items():
                if f"'{name}'" in script:
                    return _res(line + "\n")
            return _res("MISSING\n")
        if "Register-ScheduledTask" in script:
            self.registers += 1
            # Actually install: ensure_installed now verifies by
            # re-query (modes4), so the fake must move state.
            import re
            def q(pat):
                m = re.search(pat + r" '((?:[^']|'')*)'", script)
                return m.group(1).replace("''", "'") if m else ""
            name = q(r"-TaskName")
            # win4a: full drift shape (state/enabled/user/
            # actions/trigger types/settings/taskpath).
            self.installed[name] = (
                f"{q(r'-Execute')}|{q(r'-Argument')}"
                f"|wd={q(r'-WorkingDirectory')}"
                "|actions=1|triggers=3"
                "|triggertypes=MSFT_TaskBootTrigger:True::::PT1M:,"
                "MSFT_TaskLogonTrigger:True:::::,"
                f"MSFT_TaskTimeTrigger:True::PT{lib.WATCHDOG_MINUTES}M:::"
                f"|rep=PT{lib.WATCHDOG_MINUTES}M"
                "|repduration=P3650D"
                "|state=Ready|enabled=True"
                f"|user={q(r'-UserId')}"
                "|logon=S4U|runlevel=Highest"
                "|instances=IgnoreNew|restartcount=3"
                "|startwhenavailable=True"
                "|executiontimelimit=PT4M"
                "|disallowstartifonbatteries=False"
                "|stopifgoingonbatteries=False"
                "|runonlyifnetworkavailable=False"
                "|runonlyifidle=False"
                "|disallowstartonremoteappsession=False"
                "|allowhardterminate=True|timestart="
                "|taskpath=\\|")
            return _res()
        return _res()


def _repo(tmp_path):
    # win4a ghost refusal: the watchdog script must really
    # exist in the spec's repo, as on the box.
    (tmp_path / "scripts").mkdir(exist_ok=True)
    (tmp_path / "scripts" / "autostart_watchdog.py").write_text(
        "# watchdog\n", encoding="utf-8")
    return tmp_path


def test_ensure_installs_when_missing_and_journals(tmp_path):
    spec = lib.gs_spec(user="owner", repo=_repo(tmp_path))
    fake = FakePS()
    state = lib.ensure_installed(spec, tmp_path, runner=fake,
                                 platform="win32")
    assert state == "installed"
    assert fake.registers == 1
    assert "GoldenSwing: task installed" in (
        tmp_path / "autostart.log").read_text()


def test_ensure_idempotent_when_conforming(tmp_path):
    spec = lib.gs_spec(user="owner", repo=_repo(tmp_path))
    fake = FakePS({"GoldenSwing": lib.expected_action_line(spec)})
    for _ in range(3):
        assert lib.ensure_installed(
            spec, tmp_path, runner=fake,
            platform="win32") == "present"
    assert fake.registers == 0  # never re-registered


def test_ensure_repairs_drifted_old_installer(tmp_path):
    spec = lib.gs_spec(user="owner", repo=_repo(tmp_path))
    old = r"C:\goldenswing\.venv\Scripts\python.exe|" \
          r'"C:\goldenswing\scripts\run_mt5.py" --detach'
    fake = FakePS({"GoldenSwing": old})
    assert lib.ensure_installed(spec, tmp_path, runner=fake,
                                platform="win32") == "repaired"
    assert fake.registers == 1


def test_ensure_failure_never_raises(tmp_path):
    spec = lib.gs_spec(user="owner", repo=_repo(tmp_path))

    def boom(script):
        raise OSError("powershell gone")

    assert lib.ensure_installed(spec, tmp_path, runner=boom,
                                platform="win32") == "failed"
    assert lib.ensure_installed(spec, tmp_path, runner=boom,
                                platform="linux") == \
        "skipped-nonwindows"


def test_self_install_opt_out(tmp_path):
    results = lib.self_install(
        tmp_path, runner=FakePS(), platform="win32",
        env={"GS_AUTOSTART_SELF_INSTALL": "0"})
    assert set(results.values()) == {"opted-out"}


def test_register_ps_shape():
    spec = lib.gs_spec(user="owner", repo=Path(r"C:\goldenswing"))
    ps = lib.register_ps(spec)
    for needle in ("-LogonType S4U", "-RunLevel Highest",
                   "-AtStartup", "-AtLogOn",
                   "-RepetitionInterval",
                   "-MultipleInstances IgnoreNew",
                   "-StartWhenAvailable",
                   "autostart_watchdog.py"):
        assert needle in ps, needle


def test_watchdog_alive_never_starts(tmp_path):
    calls = []
    result = wd.check_and_start(
        "GoldenSwing", True, ["x"], tmp_path, tmp_path,
        spawner=lambda *a: calls.append(a) or 1)
    assert result == "alive" and calls == []


def test_watchdog_dead_starts_and_journals(tmp_path):
    result = wd.check_and_start(
        "GoldenSwing", False, ["py", "run_mt5.py"], tmp_path,
        tmp_path, now=1000.0, spawner=lambda *a: 4242)
    assert result == "started"
    assert "was dead — started detached (pid 4242)" in (
        tmp_path / "autostart.log").read_text()


def test_crash_loop_backoff(tmp_path):
    starts = []
    now = 10_000.0
    for i in range(6):
        result = wd.check_and_start(
            "GoldenSwing", False, ["x"], tmp_path, tmp_path,
            now=now, spawner=lambda *a: 1)
        starts.append(result)
    assert starts[:2] == ["started", "started"]
    assert "backoff" in starts[2:]
    # Backoff math: capped, decays with time.
    assert wd.backoff_wait_s([now] * 10, now) <= 3600
    assert wd.backoff_wait_s([now - 7200] * 10, now) == 0.0


def test_gs_pid_file_json(tmp_path):
    (tmp_path / "mt5_SUPERVISOR").write_text(json.dumps(
        {"pid": 1234, "run_id": "abc"}))
    assert wd.gs_supervisor_pid(tmp_path) == 1234
    (tmp_path / "mt5_SUPERVISOR").write_text("garbage")
    assert wd.gs_supervisor_pid(tmp_path) is None


def test_pid_alive_simulated():
    assert wd.pid_alive(5, killer=lambda p, s: None)
    def dead(p, s):
        raise ProcessLookupError
    assert not wd.pid_alive(5, killer=dead)
    def foreign(p, s):
        raise PermissionError
    assert wd.pid_alive(5, killer=foreign)
    assert not wd.pid_alive(0)
