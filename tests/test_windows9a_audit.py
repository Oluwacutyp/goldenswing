"""windows9a audit: autostart/install/watchdog/supervisor
Windows-platform degenerate shapes beyond prior rounds.
Scratch only: tmp_path files, fake runners/spawners,
monkeypatched environ/subprocess; no real task, process,
or dangerous path is touched."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import autostart_lib as lib
import autostart_watchdog as wd
import run_mt5 as rm

from goldenswing.execution import watchdog as feed_wd

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
OWN_SCRIPT = str(Path(rm.__file__).resolve())


def _res(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(
        [], returncode, stdout=stdout, stderr=stderr)


# --- PowerShell quoting: smart quotes are delimiters ---------

def test_ps_quote_doubles_smart_single_quotes():
    # PowerShell treats U+2018-U+201B as single-quote
    # delimiters (Microsoft about_Quoting_Rules): a path like
    # C:\O'Brien with a curly apostrophe broke OUT of the
    # single-quoted string _ps_quote built — injection via a
    # directory name.  Doubling is the documented escape.
    assert lib._ps_quote("C:\\O\u2019Brien\\python.exe") == \
        "'C:\\O\u2019\u2019Brien\\python.exe'"
    for q in "\u2018\u201a\u201b":
        assert lib._ps_quote(f"a{q}b") == f"'a{q}{q}b'"
    # ASCII apostrophe still doubles; smart DOUBLE quotes are
    # literal inside a single-quoted string and stay single.
    assert lib._ps_quote("it's") == "'it''s'"
    assert lib._ps_quote("a\u201cb\u201d") == "'a\u201cb\u201d'"


def test_register_ps_smart_quote_path_cannot_break_out(tmp_path):
    repo = tmp_path / "O\u2019Brien" / "gs"
    (repo / "scripts").mkdir(parents=True)
    script = repo / "scripts" / "autostart_watchdog.py"
    script.write_text("# watchdog\n", encoding="utf-8")
    py = repo / ".venv" / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"MZ-fake")
    spec = lib.TaskSpec(
        name="GoldenSwing", python=py,
        arguments=f'"{script}" --gs', working_dir=repo,
        user="owner", description="d")
    seen = {}

    def runner(ps):
        if "Get-ScheduledTask" in ps:
            return _res(lib.expected_action_line(spec) + "\n") \
                if seen.get("registered") else _res("MISSING\n")
        seen["registered"] = ps
        return _res()

    assert lib.ensure_installed(
        spec, tmp_path, runner=runner,
        platform="win32") == "installed"
    # Every curly apostrophe in the emitted PowerShell is
    # doubled (escaped); a lone one would end the string.
    assert "\u2019\u2019" in seen["registered"]
    assert seen["registered"].replace("\u2019\u2019", "") \
        .count("\u2019") == 0


# --- bare system binaries / module planting -------------------

def test_run_ps_absolute_powershell_and_clean_env(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    monkeypatch.setenv("PSModulePath", r"C:\evil\modules")
    monkeypatch.setenv("psmodulepath", r"C:\evil2\modules")
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        seen["kw"] = kw
        return _res(stdout=b"ok\r\n", stderr=b"")

    monkeypatch.setattr(lib.subprocess, "run", fake_run)
    res = lib.run_ps("Get-ScheduledTask")
    assert res.returncode == 0
    # CreateProcess searches the cwd before PATH: a planted
    # powershell.exe in the repo cwd must never be the binary.
    assert seen["argv"][0] == (
        r"C:\Windows\System32\WindowsPowerShell\v1.0"
        r"\powershell.exe")
    # A planted ScheduledTasks module on PSModulePath must not
    # autoload in place of the real cmdlet.
    env = seen["kw"].get("env") or {}
    assert not any(k.casefold() == "psmodulepath" for k in env)
    # Non-terminating cmdlet errors must fail the call, not
    # print partial shape with exit 0.
    assert "$ErrorActionPreference='Stop'" in seen["argv"][-1]


def test_run_ps_junk_systemroot_falls_back_explicit(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"relative\evil")
    monkeypatch.delenv("windir", raising=False)
    seen = {}
    monkeypatch.setattr(
        lib.subprocess, "run",
        lambda argv, **kw: seen.update(argv=argv) or _res())
    lib.run_ps("Get-Date")
    assert seen["argv"][0] == "powershell.exe"


def test_default_proc_run_absolute_system_binaries(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    seen = []

    def fake_run(argv, **kw):
        seen.append(argv)
        return _res(stdout=b"", stderr=b"")

    monkeypatch.setattr(rm.subprocess, "run", fake_run)
    rm._default_proc_run(["taskkill", "/PID", "4242", "/F"])
    rm._default_proc_run(["wmic", "process", "get", "ProcessId"])
    rm._default_proc_run(["powershell", "-Command", "x"])
    assert seen[0][0] == r"C:\Windows\System32\taskkill.exe"
    assert seen[1][0] == r"C:\Windows\System32\wbem\wmic.exe"
    assert seen[2][0] == (
        r"C:\Windows\System32\WindowsPowerShell\v1.0"
        r"\powershell.exe")


# --- task query shape: equivalent path spellings --------------

def test_normalize_equivalent_path_spellings_conform():
    spec = lib.TaskSpec(
        name="GoldenSwing",
        python=Path(r"C:\gs\.venv\Scripts\python.exe"),
        arguments=r'"C:\gs\scripts\autostart_watchdog.py" --gs',
        working_dir=Path(r"C:\gs"), user="owner",
        description="d")
    expected = lib.expected_action_line(spec)
    # The same task stored with a quoted, forward-slashed,
    # extended-length, trailing-dot Execute, forward-slashed
    # script, trailing-backslash working dir and a
    # dot-qualified local principal is the SAME task: reading
    # it as drift re-registered and failed verify every start.
    variant = expected.replace(
        r"C:\gs\.venv\Scripts\python.exe",
        r'"\\?\C:/gs/.venv/Scripts/python.exe."').replace(
        r'"C:\gs\scripts\autostart_watchdog.py"',
        r'"C:/gs/scripts/autostart_watchdog.py"').replace(
        r"|wd=C:\gs|", r"|wd=C:\gs\|").replace(
        "|user=owner|", r"|user=.\owner|")
    assert lib._normalize_action_line(variant, spec) == \
        lib._normalize_action_line(expected, spec)
    # An ADS stream or a different directory is still drift.
    ads = expected.replace("python.exe", "python.exe:hidden")
    assert lib._normalize_action_line(ads, spec) != \
        lib._normalize_action_line(expected, spec)
    other = expected.replace(r"|wd=C:\gs|", r"|wd=C:\other|")
    assert lib._normalize_action_line(other, spec) != \
        lib._normalize_action_line(expected, spec)


# --- partial scans: stderr is evidence ------------------------

def test_scan_stderr_partial_is_unknown():
    payload = json.dumps([{
        "ProcessId": os.getpid(),
        "CommandLine": "python autostart_watchdog.py --gs",
        "CreationDate": None}])
    # rc 0 + rows + an error on stderr is a PARTIAL table:
    # the supervisor row may be the one that failed to read.
    res = _res(payload, stderr="Get-CimInstance: access denied")
    assert wd.scan_processes(
        runner=lambda s: res, platform="win32") is None
    clean = _res(payload, stderr="")
    assert wd.scan_processes(
        runner=lambda s: clean, platform="win32")


def test_list_processes_stderr_partial_is_degraded():
    cim = json.dumps([{
        "ProcessId": 4242, "CommandLine": "python x.py",
        "CreationDate": None, "SessionId": 1,
        "ParentProcessId": 1}])
    wmic_header = ("Node,CommandLine,CreationDate,ProcessId,"
                   "SessionId,ParentProcessId\r\n")

    def run(argv):
        if argv[0] == "powershell":
            return _res(cim, stderr="partial failure")
        return _res(wmic_header)

    rows, err = rm._list_python_processes(run)
    assert rows and "degraded" in err

    def run2(argv):
        if argv[0] == "powershell":
            return _res("[]")
        return _res(
            wmic_header
            + "BOX,python x.py,20261217120000.000000+000,"
              "4243,1,1\r\n",
            stderr="wmic partial")

    rows, err = rm._list_python_processes(run2)
    assert rows and "degraded" in err


# --- respelled identity keys / duplicate CSV columns ----------

def test_cim_respelled_identity_keys_fold_stem():
    for key in ("\uff30rocessId", "Pr\u043ecessId",
                "Process-Id", "Pr0cessId", " ProcessId "):
        text = json.dumps([{
            key: 4242, "CommandLine": "python x.py",
            "CreationDate": None}])
        assert rm._parse_cim_json_rows(text) is None, key
    honest = json.dumps([{
        "ProcessId": 4242, "CommandLine": "python x.py",
        "CreationDate": None, "Name": "python.exe"}])
    assert [r.pid for r in rm._parse_cim_json_rows(honest)] == [4242]


def test_wmic_duplicate_and_respelled_headers_unknown():
    dup = ("Node,CommandLine,CreationDate,ProcessId,ProcessId\r\n"
           "BOX,python x.py,20261217120000.000000+000,4242,9999\r\n")
    assert rm._parse_wmic_csv_rows(dup) is None
    full = ("\uff2eode,CommandLine,CreationDate,ProcessId\r\n"
            "BOX,python x.py,20261217120000.000000+000,4242\r\n")
    # A fullwidth Node header alone is not identity; the
    # identity columns are exact, so the row still parses.
    assert [r.pid for r in rm._parse_wmic_csv_rows(full)] == [4242]
    respelled = ("Node,CommandLine,CreationDate,\uff30rocessId\r\n"
                 "BOX,python x.py,20261217120000.000000+000,4242\r\n")
    assert rm._parse_wmic_csv_rows(respelled) is None


# --- identity mixing: blank row fields date nothing -----------

def test_fill_row_blank_secondary_never_dates_primary():
    cmd = f'python.exe "{OWN_SCRIPT}"'
    primary = rm._ProcRow(4242, cmd, NOW, 1, 111)
    blank = rm._ProcRow(4242, "", NOW + timedelta(hours=1), 2, 222)
    merged = rm._merge_proc_rows([primary], [blank])[0]
    # The blank row may be a reused pid: its date/session/
    # parent are not evidence about the primary cmdline.
    assert merged.created == NOW
    assert merged.session_id == 1
    assert merged.parent_pid == 111
    dateless = rm._ProcRow(4243, cmd, None, None, None)
    merged2 = rm._merge_proc_rows([dateless], [
        rm._ProcRow(4243, "", NOW, 2, 222)])[0]
    assert merged2.created is None
    assert merged2.session_id is None
    assert not rm._row_identified(merged2)
    # Same cmdline in both sources: session/parent still fill.
    same = rm._ProcRow(4244, cmd, NOW, None, None)
    fuller = rm._ProcRow(4244, cmd, NOW, 2, 222)
    merged3 = rm._merge_proc_rows([same], [fuller])[0]
    assert merged3.session_id == 2
    assert merged3.parent_pid == 222


# --- secret leakage -------------------------------------------

def test_redact_secrets_underscore_names_and_quoted_values():
    out = lib._redact_secrets(
        "GS_MT5_PASSWORD=hunter2 GS_TELEGRAM_BOT_TOKEN=abc123 "
        "--client-secret='my pass phrase' secret_key=xyz789 "
        "api_key: qwerty")
    for secret in ("hunter2", "abc123", "my pass", "xyz789",
                   "qwerty"):
        assert secret not in out, out


def test_redact_cmdline_url_and_bearer():
    out = rm._redact_cmdline(
        "python run_mt5.py --url https://user:hunter2@host/x "
        "Authorization: Bearer abc123 --symbol XAUUSDm")
    assert "hunter2" not in out
    assert "abc123" not in out
    assert "XAUUSDm" in out


def test_first_line_sanitizes_and_redacts():
    out = rm._first_line(
        "Reason: token=hunter2 \x1b[31mdenied\u202e")
    assert "hunter2" not in out
    assert "\x1b" not in out
    assert "\u202e" not in out


def test_check_and_start_journal_redacts_evidence(tmp_path):
    result = wd.check_and_start(
        "Devon", False, ["python", "-m", "nomorals"],
        tmp_path, tmp_path,
        spawner=lambda argv, cwd, log: 4242,
        evidence="dead GS_MT5_PASSWORD=hunter2")
    assert result == "started"
    log = (tmp_path / "autostart.log").read_text(
        encoding="utf-8")
    assert "hunter2" not in log


def test_feed_watchdog_alert_redacts_secrets(tmp_path):
    seen = []
    cfg = feed_wd.WatchdogConfig(
        deadman_outbox=tmp_path / "outbox.log")
    dog = feed_wd.FeedWatchdog(cfg, on_alert=seen.append)
    dog._alert("died token=hunter2 GS_MT5_PASSWORD=abc123")
    assert seen and "hunter2" not in seen[0]
    assert "abc123" not in seen[0]
    assert "hunter2" not in (tmp_path / "outbox.log").read_text(
        encoding="utf-8")


# --- PATH expansion injection / spawn env ---------------------

def test_watchdog_spawn_env_path_expansion_resplit(monkeypatch):
    rows = {
        "PATH": ('"C:\\Program Files\\tools";%EVIL%;'
                 "\\\\server\\share\\bin;C:\\ok"),
        "EVIL": r"C:\fine;.",
        "PSModulePath": r"C:\evil\modules",
    }
    monkeypatch.setattr(lib, "_stored_env", lambda: dict(rows))
    env = wd._spawn_env()
    # Quoted honest entry survives unquoted; the %EVIL%
    # expansion is re-split so its "." entry cannot ride;
    # the UNC entry (remote code for a bare argv0) is dropped.
    assert env["PATH"] == (
        r"C:\Program Files\tools;C:\fine;C:\ok")
    assert "PSModulePath" not in env


def test_watchdog_spawn_env_fullwidth_path_key(monkeypatch):
    rows = {"\uff30\uff21\uff34\uff28": r"C:\Windows\System32"}
    monkeypatch.setattr(lib, "_stored_env", lambda: dict(rows))
    env = wd._spawn_env()
    # Emitted under the spelling the child actually looks up.
    assert env.get("PATH") == r"C:\Windows\System32"


def test_run_mt5_spawn_env_path_sanitized():
    env = rm._sanitize_spawn_env({
        "PATH": (r".;relative\bin;%SystemRoot%\system32;"
                 r'"C:\Program Files\x";\\server\share\bin'),
        "SystemRoot": r"C:\Windows",
        "PSModulePath": r"C:\evil\modules",
        "GS_SYMBOL": "XAUUSDm"})
    assert env["PATH"] == (
        r"C:\Windows\system32;C:\Program Files\x")
    assert "PSModulePath" not in env
    assert env["GS_SYMBOL"] == "XAUUSDm"
    full = rm._sanitize_spawn_env(
        {"\uff30\uff21\uff34\uff28": r"C:\Windows\System32"})
    assert full.get("PATH") == r"C:\Windows\System32"


# --- exit-code wrapping ---------------------------------------

def test_huge_returncodes_never_crash_or_wrap():
    huge = 10 ** 5000
    assert "unreadable" in rm._describe_returncode(huge)
    assert "unreadable" in rm._describe_returncode(-huge)
    rc, _o, _e, err = rm._run_kill_command(
        lambda argv: SimpleNamespace(
            returncode=huge, stdout="", stderr=""),
        rm._TASKKILL, 4242)
    assert rc == 1 and err == ""
    cim = json.dumps([{
        "ProcessId": 4242, "CommandLine": "python x.py",
        "CreationDate": None}])

    def run(argv):
        if argv[0] == "powershell":
            return _res(cim, returncode=huge)
        return _res("Node,CommandLine,CreationDate,ProcessId\r\n")

    rows, err = rm._list_python_processes(run)
    assert rows and "degraded" in err


# --- reserved device names ------------------------------------

def test_reserved_conin_conout_and_superscripts():
    assert lib._path_junk(r"C:\gs\CONIN$\x")
    assert lib._path_junk(r"C:\gs\conout$.txt\x")
    assert rm._validated_journal_value(
        "C:\\gs\\COM\u00b9\\journal.jsonl") is None
    assert rm._validated_journal_value(
        r"C:\gs\CONIN$\journal.jsonl") is None
    # COM10 / CONSOLE are ordinary names, still accepted.
    assert rm._validated_journal_value(
        r"C:\gs\COM10\journal.jsonl")
    assert rm._validated_journal_value(
        r"C:\gs\CONSOLE\journal.jsonl")


# --- Devon start command shapes -------------------------------

def _devon_main(monkeypatch, cmd):
    seen = {}
    monkeypatch.setattr(lib, "_stored_env",
                        lambda: {"GS_DEVON_START_CMD": cmd})
    monkeypatch.setattr(
        wd, "check_and_start",
        lambda name, alive, argv, cwd, journal_dir, **kw:
        seen.update(argv=argv, cwd=cwd) or "started")
    assert wd.main(["--devon"]) == 0
    return seen


def test_devon_start_cmd_shell_shapes_fall_back(monkeypatch):
    for cmd in (
            "python -m nomorals && evil.exe",
            "python -m nomorals | evil.exe",
            r"%USERPROFILE%\devon\python.exe -m nomorals",
            "\u201cC:\\devon\\python.exe\u201d -m nomorals"):
        seen = _devon_main(monkeypatch, cmd)
        assert seen["argv"][-2:] == ["-m", "nomorals"], cmd
        assert "&&" not in seen["argv"]
        assert not any("%" in a or "\u201c" in a
                       for a in seen["argv"][:-2]), cmd


def test_devon_start_cmd_relative_argv0_resolves(monkeypatch):
    seen = _devon_main(
        monkeypatch, r".\venv\Scripts\python.exe -m nomorals")
    assert seen["argv"][0].replace("\\", "/").endswith(
        "venv/Scripts/python.exe")
    assert not seen["argv"][0].startswith(".")


# --- wmic UTF-16 without BOM, non-ASCII cmdline ---------------

def test_decode_wmic_utf16_nonascii_cmdline():
    cmd = "python C:\\" + "\u4e2d" * 300 + "\\run_mt5.py"
    text = ("Node,CommandLine,CreationDate,ProcessId\r\n"
            f"BOX,{cmd},20261217120000.000000+000,4242\r\n")
    raw = text.encode("utf-16-le")
    decoded = rm._decode_proc_output(raw)
    assert "\u4e2d" * 10 in decoded
    rows = rm._parse_wmic_csv_rows(decoded)
    assert [r.pid for r in rows] == [4242]
    assert "run_mt5.py" in rows[0].command_line


# --- owner lookup shape ---------------------------------------

def test_describe_process_owner_shape():
    def run_of(out):
        return lambda argv: _res(out)

    assert rm._describe_process_owner(
        4242, run_of("DOM\\owner\r\n")) == "DOM\\owner"
    for junk in ("DOM\\user|token=x", "DOM\\us er",
                 "DOM\\us\u202eer", "DOM\\\\user",
                 "DOM\\user;evil", "DOM\\user\u2019x"):
        assert rm._describe_process_owner(
            4242, run_of(junk)) == "", junk


# --- spawn path junk ------------------------------------------

def test_spawn_detached_refuses_junk_paths(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        wd.subprocess, "Popen",
        lambda argv, **kw: calls.append(argv)
        or SimpleNamespace(pid=4242))
    with pytest.raises(ValueError):
        wd.spawn_detached(
            [r"C:\gs\python.exe:hidden", "-m", "nomorals"],
            tmp_path, tmp_path / "spawn.log")
    with pytest.raises(ValueError):
        wd.spawn_detached(
            [sys.executable, "-m", "nomorals"],
            Path(r"C:\CON"), tmp_path / "spawn.log")
    with pytest.raises(ValueError):
        wd.spawn_detached(
            [sys.executable, "-m", "nomorals"],
            tmp_path, tmp_path / "spawn.log:hidden")
    assert calls == []
    # Honest absolute spawn still works.
    pid = wd.spawn_detached(
        [sys.executable, "-m", "nomorals"],
        tmp_path, tmp_path / "spawn.log")
    assert pid == 4242 and len(calls) == 1


def test_privileged_kill_handle_not_truncated(monkeypatch):
    # ctypes default int restype truncates the pointer-sized
    # HANDLE from OpenProcess/GetCurrentProcess: TerminateProcess
    # and CloseHandle could act on a different object and leak
    # the real handle (slice B residual, kill path).
    import ctypes
    big = 0x1_0000_0042
    seen = {}

    class FakeKernel:
        OpenProcess = staticmethod(lambda *a: big)
        GetCurrentProcess = staticmethod(lambda: big)
        TerminateProcess = staticmethod(
            lambda h, c: seen.setdefault("term", h) or True)
        CloseHandle = staticmethod(
            lambda h: seen.setdefault("closed", []).append(h))
        GetLastError = staticmethod(lambda: 0)

    class FakeAdvapi:
        OpenProcessToken = staticmethod(lambda *a: True)
        LookupPrivilegeValueW = staticmethod(lambda *a: True)
        AdjustTokenPrivileges = staticmethod(lambda *a: True)

    fake = SimpleNamespace(kernel32=FakeKernel(),
                           advapi32=FakeAdvapi())
    monkeypatch.setattr(ctypes, "windll", fake, raising=False)

    class _LAA(ctypes.Structure):
        _fields_ = [("Luid", ctypes.c_uint64),
                    ("Attributes", ctypes.c_uint32)]

    fake_wintypes = SimpleNamespace(
        HANDLE=ctypes.c_void_p, LUID=ctypes.c_uint64,
        DWORD=ctypes.c_uint32, LUID_AND_ATTRIBUTES=_LAA)
    monkeypatch.setitem(sys.modules, "ctypes.wintypes",
                        fake_wintypes)
    # ``from ctypes import wintypes`` returns the package
    # attribute once the real submodule was imported by an
    # earlier test (Linux wintypes has no LUID), ignoring the
    # sys.modules fake — patch the attribute too so the fake
    # binds regardless of test order (battery54).
    monkeypatch.setattr(ctypes, "wintypes", fake_wintypes,
                        raising=False)
    monkeypatch.setattr(rm.os, "name", "nt")
    killed, detail = rm._terminate_process_privileged(4242)
    assert killed, detail
    assert seen["term"] == big
    assert FakeKernel.OpenProcess.restype is ctypes.c_void_p
