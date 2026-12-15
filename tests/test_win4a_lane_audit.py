"""win4a audit: autostart fail-closed (probe_c slice).

Drift must see disabled/wrong-principal/extra-action/battery
tasks, TaskPath pinned to root, ghost specs refused, junk never
raises, user/path spellings normalized, BOM tolerated, install
surface exit codes honest.  Mock PowerShell only; scratch only.
"""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd
import install_gs_autostart as inst


def _res(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(
        [], returncode, stdout=stdout, stderr=stderr)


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
        arguments=f'"{repo / "scripts" / "autostart_watchdog.py"}" --gs',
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
            return _res()
        return _res(self.line + "\r\n")


# --- (1)(2) drift fields + TaskPath pin -------------------------

def test_query_and_expected_cover_drift_fields(tmp_path):
    spec = _spec(tmp_path)
    q = lib.query_ps(spec)
    for needle in ("-TaskPath '\\'", "$t.State", "Settings.Enabled",
                   "Principal.UserId", "Actions).Count",
                   "CimClassName", "RestartCount",
                   "StartWhenAvailable", "ExecutionTimeLimit",
                   "DisallowStartIfOnBatteries",
                   "StopIfGoingOnBatteries", "$t.TaskPath"):
        assert needle in q, needle
    assert "-TaskPath '\\'" in lib.register_ps(spec)
    exp = lib.expected_action_line(spec)
    for needle in ("|actions=1|", "|state=Ready|",
                   "|enabled=True|", f"|user={spec.user}|",
                   "MSFT_TaskBootTrigger:True",
                   "MSFT_TaskLogonTrigger:True",
                   "MSFT_TaskTimeTrigger:True",
                   "|restartcount=3|", "|startwhenavailable=True|",
                   "|executiontimelimit=PT4M|",
                   "|disallowstartifonbatteries=False|",
                   "|stopifgoingonbatteries=False|",
                   "|taskpath=\\|"):
        assert needle in exp, needle
    # A user change alone must change the expected line.
    other = lib.TaskSpec(**{**spec.__dict__,
                            "user": r"NEWDOMAIN\newuser"})
    assert lib.expected_action_line(other) != exp


@pytest.mark.parametrize("old,new", [
    ("|state=Ready|", "|state=Disabled|"),
    ("|enabled=True|", "|enabled=False|"),
    (r"|user=DOMAIN\owner|", r"|user=DOMAIN\stale|"),
    ("|actions=1|", "|actions=2|"),
    ("MSFT_TaskTimeTrigger:True", "MSFT_TaskTimeTrigger:False"),
    ("MSFT_TaskBootTrigger:True", "MSFT_TaskLogonTrigger:True"),
    ("|restartcount=3|", "|restartcount=0|"),
    ("|startwhenavailable=True|", "|startwhenavailable=False|"),
    ("|executiontimelimit=PT4M|", "|executiontimelimit=PT72H|"),
    ("|disallowstartifonbatteries=False|",
     "|disallowstartifonbatteries=True|"),
    ("|stopifgoingonbatteries=False|",
     "|stopifgoingonbatteries=True|"),
    ("|taskpath=\\|", "|taskpath=\\Sub\\|"),
])
def test_ensure_repairs_each_drift_field(tmp_path, old, new):
    spec = _spec(tmp_path)
    fake = FakePS(lib.expected_action_line(spec).replace(old, new))
    fake.spec = spec
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake,
        platform="win32") == "repaired"
    assert fake.registers == 1


# --- (3) ghost / junk spec refused, never raises ----------------

def test_ensure_refuses_ghost_targets(tmp_path):
    spec = _spec(tmp_path)
    variants = [
        {**spec.__dict__, "python": tmp_path / "gone" / "python.exe"},
        {**spec.__dict__, "working_dir": tmp_path / "gone"},
        {**spec.__dict__,
         "arguments": f'"{tmp_path / "gone" / "autostart_watchdog.py"}" --gs'},
        {**spec.__dict__,
         "arguments": f"{tmp_path / 'gone' / 'autostart_watchdog.py'} --gs"},
        {**spec.__dict__, "arguments": "--gs"},
        {**spec.__dict__, "arguments": ""},
    ]
    zero = tmp_path / "zero.exe"
    zero.write_bytes(b"")
    variants.append({**spec.__dict__, "python": zero})
    for fields in variants:
        fake = FakePS()
        fake.spec = spec
        assert lib.ensure_installed(
            lib.TaskSpec(**fields), tmp_path, runner=fake,
            platform="win32") == "failed", fields
        assert fake.scripts == []  # refused before any PS call
    assert "refused" in (tmp_path / "autostart.log").read_text(
        encoding="utf-8")


@pytest.mark.parametrize("junk", [None, object(), 42, "spec"])
def test_ensure_junk_spec_failed_never_raises(tmp_path, junk):
    calls = []
    assert lib.ensure_installed(
        junk, tmp_path,
        runner=lambda s: calls.append(s) or _res(),
        platform="win32") == "failed"
    assert calls == []


def test_venv_python_zero_byte_and_null_byte(tmp_path):
    zero = tmp_path / "zero_repo" / ".venv" / "Scripts"
    zero.mkdir(parents=True)
    (zero / "python.exe").write_bytes(b"")
    assert lib.venv_python(tmp_path / "zero_repo") == \
        Path(sys.executable)
    assert lib.venv_python(Path("a\0b")) == Path(sys.executable)


# --- (4) _task_user ---------------------------------------------

def test_task_user_validation_and_preference(monkeypatch):
    monkeypatch.setenv("USERNAME", "envuser")
    monkeypatch.setenv("LOGNAME", "stale_env_user")
    assert lib._task_user(r"DOMAIN\owner") == r"DOMAIN\owner"
    assert lib._task_user(" owner ") == "owner"
    assert lib._task_user(None) == "envuser"  # USERNAME > LOGNAME
    for junk in (r"DOMAIN\\", r"\user", "user@", "@domain",
                 "user@domain", "a b", "a\tb", "a\x01b",
                 r"DOMAIN\user\extra", "a/b"):
        assert lib._task_user(junk) == "envuser", junk


def test_task_user_blank_fallback_system(monkeypatch):
    monkeypatch.setenv("USERNAME", "   ")
    monkeypatch.setenv("LOGNAME", "stale_env_user")

    def boom():
        raise KeyError("no user")

    monkeypatch.setattr(lib.getpass, "getuser", boom)
    assert lib._task_user(None) == "SYSTEM"
    assert lib._task_user("") == "SYSTEM"
    monkeypatch.setattr(lib.getpass, "getuser", lambda: "pwduser")
    assert lib._task_user(None) == "pwduser"


# --- (5) path normalization -------------------------------------

def test_devon_dir_normalization(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cases = {
        r'"C:\devon\nomorals-2.0"': Path(r"C:\devon\nomorals-2.0"),
        "relative/devon": tmp_path / "relative" / "devon",
        ".": Path(r"C:\devon\nomorals-2.0"),
        "..": Path(r"C:\devon\nomorals-2.0"),
        "  ": Path(r"C:\devon\nomorals-2.0"),
    }
    for val, want in cases.items():
        monkeypatch.setenv("GS_DEVON_DIR", val)
        assert lib.devon_dir() == want, val
    monkeypatch.setenv("GS_TEST_DEVON", str(tmp_path / "devon"))
    for val in ("%GS_TEST_DEVON%", "$GS_TEST_DEVON",
                '"%GS_TEST_DEVON%"'):
        monkeypatch.setenv("GS_DEVON_DIR", val)
        assert lib.devon_dir() == tmp_path / "devon", val


def test_gs_spec_repo_normalization(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for repo in ("relative/gs", "  relative/gs  ", "../gs",
                 ".", "..", ""):
        assert lib.gs_spec(user="u", repo=repo).working_dir == \
            lib.repo_root(), repo
    assert lib.gs_spec(user="u",
                       repo=f"  {tmp_path}  ").working_dir == tmp_path
    assert lib.gs_spec(user="u",
                       repo=f'"{tmp_path}"').working_dir == tmp_path
    monkeypatch.setenv("GS_TEST_REPO", str(tmp_path))
    assert lib.gs_spec(user="u",
                       repo="%GS_TEST_REPO%").working_dir == tmp_path


# --- (6) BOM ------------------------------------------------------

def test_ensure_bom_stdout_is_present(tmp_path):
    spec = _spec(tmp_path)
    fake = FakePS("\ufeff" + lib.expected_action_line(spec))
    fake.spec = spec
    assert lib.ensure_installed(spec, tmp_path, runner=fake,
                                platform="win32") == "present"
    assert fake.registers == 0


def test_run_ps_decodes_utf8_sig(monkeypatch):
    def fake_run(argv, **kw):
        return subprocess.CompletedProcess(
            argv, 0, stdout=b"\xef\xbb\xbfGoldenSwing\n",
            stderr=b"\xef\xbb\xbferr")

    monkeypatch.setattr(lib.subprocess, "run", fake_run)
    res = lib.run_ps("Get-ScheduledTask")
    assert res.stdout == "GoldenSwing\n"
    assert res.stderr == "err"


# --- (7)(8) install surface + opt-out spellings -------------------

@pytest.mark.parametrize("val", ["0", "false", "no", "off",
                                 "disabled", "disable", " DISABLED "])
def test_opt_out_spellings(tmp_path, val):
    out = lib.self_install(
        tmp_path, runner=lambda s: _res(), platform="linux",
        env={"GS_AUTOSTART_SELF_INSTALL": val})
    assert set(out.values()) == {"opted-out"}


def test_explicit_install_overrides_opt_out(tmp_path, monkeypatch):
    monkeypatch.setattr(inst.sys, "platform", "win32")
    monkeypatch.setenv("GS_AUTOSTART_SELF_INSTALL", "disabled")
    seen = {}

    def fake_self_install(journal_dir, **kw):
        seen.update(kw)
        return {"GoldenSwing": "present", "Devon": "present"}

    monkeypatch.setattr(inst.lib, "self_install", fake_self_install)
    assert inst.install() == 0
    assert seen.get("force") is True
    # force really bypasses the opt-out inside self_install.
    spec = lib.gs_spec()
    out = lib.self_install(
        tmp_path,
        runner=lambda s: _res(lib.expected_action_line(spec)),
        platform="win32",
        env={"GS_AUTOSTART_SELF_INSTALL": "disabled"}, force=True)
    assert out["GoldenSwing"] == "present"


def test_status_devon_absent_healthy_when_gs_ok(monkeypatch, capsys):
    monkeypatch.setattr(inst.sys, "platform", "win32")

    def run(script):
        if "'GoldenSwing'" in script:
            return _res("\ufeff" + lib.expected_action_line(
                lib.gs_spec()) + "\n")
        return _res("MISSING\n")

    monkeypatch.setattr(inst.lib, "run_ps", run)
    assert inst.status() == 0
    assert "Devon" in capsys.readouterr().out
    # GS missing is still unhealthy even if Devon conforms.
    monkeypatch.setattr(
        inst.lib, "run_ps",
        lambda s: _res("MISSING\n") if "'GoldenSwing'" in s
        else _res(lib.expected_action_line(lib.devon_spec())))
    assert inst.status() != 0
    # Devon present-but-drifted is unhealthy.
    monkeypatch.setattr(
        inst.lib, "run_ps",
        lambda s: _res(lib.expected_action_line(lib.gs_spec()))
        if "'GoldenSwing'" in s else _res("drifted|old\n"))
    assert inst.status() != 0


def test_uninstall_missing_idempotent_verified_warns(
        monkeypatch, capsys):
    monkeypatch.setattr(inst.sys, "platform", "win32")
    scripts = []

    def run(script):
        scripts.append(script)
        if "Unregister-ScheduledTask" in script:
            return _res("", 1, "No matching MSFT_ScheduledTask "
                                "objects found")
        return _res("MISSING\n")

    monkeypatch.setattr(inst.lib, "run_ps", run)
    assert inst.uninstall() == 0
    assert any("Unregister-ScheduledTask" in s
               and "-TaskPath '\\'" in s for s in scripts)
    assert any("Get-ScheduledTask" in s for s in scripts)
    out = capsys.readouterr().out
    assert "GS_AUTOSTART_SELF_INSTALL" in out  # re-register warn
    # Still present after unregister: failed, never rc0.
    monkeypatch.setattr(
        inst.lib, "run_ps",
        lambda s: _res() if "Unregister" in s
        else _res(lib.expected_action_line(lib.gs_spec())))
    assert inst.uninstall() != 0


def test_nonwindows_status_uninstall_nonzero(monkeypatch):
    monkeypatch.setattr(inst.sys, "platform", "linux")
    assert inst.status() != 0
    assert inst.uninstall() != 0


# --- (9) watchdog unbalanced-quote start cmd ----------------------

def test_watchdog_unbalanced_quote_journaled_fallback(
        tmp_path, monkeypatch):
    captured = {}
    journals = []
    monkeypatch.setattr(
        wd, "check_and_start",
        lambda name, alive, argv, cwd, jd, **kw:
        captured.update(argv=argv, cwd=cwd) or "started")
    monkeypatch.setattr(wd.lib, "journal",
                        lambda jd, text: journals.append(text))
    monkeypatch.setenv("GS_DEVON_DIR", str(tmp_path))
    monkeypatch.setenv("GS_DEVON_START_CMD",
                       r'"C:\py.exe -m nomorals')
    assert wd.main(["--devon"]) == 0
    assert captured["argv"][1:] == ["-m", "nomorals"]
    assert any("GS_DEVON_START_CMD" in j for j in journals)
    # Balanced quoted cmd still honored, no fallback journal.
    journals.clear()
    monkeypatch.setenv("GS_DEVON_START_CMD",
                       r'"C:\Program Files\py.exe" -m nomorals')
    assert wd.main(["--devon"]) == 0
    assert captured["argv"][-2:] == ["-m", "nomorals"]
    assert "Program Files" in captured["argv"][0]
    assert journals == []
