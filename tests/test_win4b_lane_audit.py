"""win4b lane audit: fail-closed supervisor degenerate shapes.

Mock/scratch only: every proc `run` is a fake recording argv, fake
pids >= 910000 (own pid appears only as an enumeration self row,
never as a kill target), all file writes under tmp_path.
"""
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


def _load():
    path = (Path(__file__).resolve().parent.parent
            / "scripts" / "run_mt5.py")
    spec = importlib.util.spec_from_file_location(
        "run_mt5_win4b", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


rm = _load()
OWN = os.getpid()
SCRIPT = str(Path(rm.__file__).resolve())
NOW = datetime.now(timezone.utc)


def row(pid, created, fate="", parent=None, script=None):
    cmd = f'python.exe "{script or SCRIPT}"' + (f" {fate}" if fate else "")
    return rm._ProcRow(pid, cmd, created, 1, parent)


def cim_json(rows):
    return json.dumps([{
        "ProcessId": r.pid, "CommandLine": r.command_line,
        "CreationDate": r.created.isoformat() if r.created else None,
        "SessionId": r.session_id, "ParentProcessId": r.parent_pid,
    } for r in rows])


class FakeRun:
    """Tables consumed per CIM enumeration; wmic empty rc0 unless
    wmic_fail. Kill commands recorded, never run."""

    def __init__(self, tables, kill_rc=0, wmic_fail=False,
                 cim_fail=False, cim_rc=0):
        self.tables = list(tables)
        self.calls = []
        self.kill_rc = kill_rc
        self.wmic_fail = wmic_fail
        self.cim_fail = cim_fail
        self.cim_rc = cim_rc
        self.cur = []

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        if argv == rm._PS_LIST:
            if self.cim_fail:
                raise OSError("cim down (mock)")
            if self.tables:
                self.cur = self.tables.pop(0)
            return subprocess.CompletedProcess(
                argv, self.cim_rc, cim_json(self.cur), "")
        if argv == rm._WMIC_LIST:
            if self.wmic_fail:
                raise OSError("wmic down (mock)")
            return subprocess.CompletedProcess(
                argv, 0,
                "Node,CommandLine,CreationDate,ProcessId,"
                "SessionId,ParentProcessId\n", "")
        if argv and argv[0] in ("taskkill", "powershell"):
            return subprocess.CompletedProcess(
                argv, self.kill_rc, "", "mock")
        raise AssertionError(f"unexpected mock argv {argv}")

    @property
    def kills(self):
        return [c for c in self.calls
                if c and (c[0] == "taskkill"
                          or "Terminate" in " ".join(c))]


SELF = row(OWN, NOW)
TWIN = row(910001, NOW - timedelta(hours=1))


# ---------------------------------------------------------- valid pid
@pytest.mark.parametrize("junk", [
    "²", "9" * 5000, "١٢٣", 2 ** 63, 2 ** 31, "2147483648",
    "12a", "+12", "-5", 0, -1, True, 12.0, None, "", "  ",
])
def test_valid_pid_junk_never_raises(junk):
    assert rm._valid_pid(junk) is None


@pytest.mark.parametrize("good,want", [(1, 1), ("910001", 910001),
                                       (" 42 ", 42),
                                       (2 ** 31 - 1, 2 ** 31 - 1)])
def test_valid_pid_good(good, want):
    assert rm._valid_pid(good) == want


def test_cim_junk_pid_row_skipped_not_whole_table():
    text = json.dumps([
        {"ProcessId": 910010, "CommandLine": f'python "{SCRIPT}"',
         "CreationDate": NOW.isoformat()},
        {"ProcessId": "²", "CommandLine": "x",
         "CreationDate": NOW.isoformat()},
        {"ProcessId": "9" * 5000, "CommandLine": "x"},
    ])
    rows = rm._parse_cim_json_rows(text)
    assert [r.pid for r in rows] == [910010]
    bom = rm._parse_cim_json_rows("\ufeff" + text)
    assert [r.pid for r in bom] == [910010]


@pytest.mark.parametrize("raw", [
    "99991231235959.000000-720", "00010101000000.000000+840",
    "9999-12-31T23:59:59-12:00", "0001-01-01T00:00:00+14:00",
])
def test_cim_datetime_overflow_is_none(raw):
    assert rm._parse_sup_cim_datetime(raw) is None


def test_owner_lookup_junk_pid_never_runs():
    cap = []
    out = rm._describe_process_owner(
        "1}; Write-Output PWNED; {",
        lambda a: cap.append(a) or subprocess.CompletedProcess(
            a, 0, "DOM\\user", ""))
    assert out == "" and cap == []


def test_terminate_pids_junk_never_raises():
    killed, still = rm._terminate_pids(
        ["²", "9" * 5000], FakeRun([[SELF]]))
    assert killed == [] and still == []


# ------------------------------------------------------- partial scan
def test_partial_scan_returns_degraded_err():
    rows, err = rm._list_python_processes(
        FakeRun([[SELF]], wmic_fail=True))
    assert [r.pid for r in rows] == [OWN]
    assert err and "wmic" in err.lower()


def test_cim_rc_nonzero_with_rows_is_degraded():
    rows, err = rm._list_python_processes(
        FakeRun([[SELF]], cim_rc=1))
    assert [r.pid for r in rows] == [OWN]
    assert err


def test_identity_gate_partial_table_unknown_not_gone():
    gate = rm._verify_row_identity(
        910001, FakeRun([[SELF]], wmic_fail=True), expected=TWIN)
    assert gate == "unknown"


def test_pid_still_present_partial_table_is_true():
    assert rm._pid_still_present(
        910001, FakeRun([[SELF]], wmic_fail=True), TWIN) is True


def test_identity_gate_match_on_partial_table():
    gate = rm._verify_row_identity(
        910001, FakeRun([[SELF, TWIN]], wmic_fail=True),
        expected=TWIN)
    assert gate == "match"


# --------------------------------------------------------- kill ladder
def test_kill_ladder_reverifies_identity_before_each_method():
    foreign = rm._ProcRow(
        910001, 'python.exe "C:\\other\\editor.py"', NOW, 1, None)
    fr = FakeRun([[TWIN], [TWIN], [foreign], [foreign]],
                 kill_rc=1)
    priv = []
    out = rm._terminate_pid_escalated(
        910001, fr, expected=TWIN,
        privileged_kill=lambda p: priv.append(p) or (False, "mock"))
    taskkills = [c for c in fr.calls if c[0] == "taskkill"]
    assert len(taskkills) == 1
    assert priv == []
    assert out.dead is True  # pid reused: original gone


def test_kill_ladder_unknown_reverify_stops():
    # gate match, taskkill, present match, re-verify: table now
    # partial (wmic down from the 3rd enumeration) and twin
    # unseen -> unknown, stop before method 2.
    class FlipRun(FakeRun):
        def __init__(self, tables, **kw):
            super().__init__(tables, **kw)
            self.wmic_calls = 0

        def __call__(self, argv):
            if argv == rm._WMIC_LIST:
                self.wmic_calls += 1
                if self.wmic_calls >= 3:
                    raise OSError("wmic down (mock)")
            return super().__call__(argv)

    fr = FlipRun([[TWIN], [TWIN], [SELF]], kill_rc=1)
    out = rm._terminate_pid_escalated(
        910001, fr, expected=TWIN,
        privileged_kill=lambda p: (False, "mock"))
    assert len([c for c in fr.calls if c[0] == "taskkill"]) == 1
    assert out.dead is False


# ------------------------------------------------------------ ancestors
def test_ancestor_parent_younger_than_self_excluded():
    rows = [row(OWN, NOW, parent=910003),
            row(910003, NOW + timedelta(hours=1))]
    assert rm._ancestor_pids(rows, OWN) == set()


def test_ancestor_older_parent_included():
    rows = [row(OWN, NOW, parent=910003),
            row(910003, NOW - timedelta(hours=1))]
    assert rm._ancestor_pids(rows, OWN) == {910003}


def test_terminate_rechecks_ancestor_before_kill():
    parent = row(910002, NOW - timedelta(hours=2))
    self_with_parent = row(OWN, NOW, parent=910002)
    fr = FakeRun([[self_with_parent, parent]])
    out = rm._terminate_pid_escalated(
        910002, fr, expected=parent,
        privileged_kill=lambda p: (False, "mock"))
    assert fr.kills == []
    assert out.dead is False
    assert out.skipped == "ancestor"


def test_startup_ancestor_appearing_late_never_killed(tmp_path):
    parent = row(910002, NOW - timedelta(hours=2))
    fr = FakeRun([[row(OWN, NOW)],
                  [row(OWN, NOW, parent=910002), parent]])
    alerts = []
    rc = rm._startup_clear(
        tmp_path, tmp_path / "j.jsonl", fr, alerts.append,
        sleep_fn=lambda s: None,
        privileged_kill=lambda p: (False, "mock"))
    assert rc is False
    assert fr.kills == []
    assert alerts == []


# ---------------------------------------------- future / dateless rows
def test_future_dated_twin_named_live_twin(tmp_path, capsys):
    future = row(910004, NOW + timedelta(hours=5))
    fr = FakeRun([[SELF, future]])
    alerts = []
    rm._startup_clear(tmp_path, tmp_path / "j.jsonl", fr,
                      alerts.append, sleep_fn=lambda s: None)
    out = capsys.readouterr().out
    assert fr.kills == []
    assert "LIVE TWIN" in out
    assert alerts and "LIVE TWIN" in alerts[0]
    assert "910004" in alerts[0]


def test_dateless_engine_consistent_with_dateless_supervisor(
        tmp_path, capsys):
    dl_eng = row(910005, None, fate=rm.ENGINE_CHILD_FLAG,
                 parent=999999)
    fr = FakeRun([[SELF, dl_eng]])
    alerts = []
    rm._startup_clear(tmp_path, tmp_path / "j.jsonl", fr,
                      alerts.append, sleep_fn=lambda s: None)
    out = capsys.readouterr().out
    assert fr.kills == []
    assert alerts == []  # skipped-named, not an unkillable twin
    assert "age unprovable" in out


# ------------------------------------------------------------- cmdline
@pytest.mark.parametrize("cmd", [
    f'python.exe -P "{SCRIPT}"',
    f'python.exe -R "{SCRIPT}"',
    f'python.exe -d "{SCRIPT}"',
    f'python.exe -u -P -R -d "{SCRIPT}"',
    f'py.exe -3.12 "{SCRIPT}"',
    f'py.exe -3 "{SCRIPT}"',
    f'py -3.12-64 "{SCRIPT}"',
])
def test_cmdline_flags_and_py_launcher_recognized(cmd):
    r = rm._ProcRow(910006, cmd, NOW)
    assert rm._row_fate(r) == "supervisor"
    assert rm._row_identified(r) is True


@pytest.mark.parametrize("cmd", [
    "python.exe scripts/run_mt5.py",
    "python.exe run_mt5.py",
    r"python.exe scripts\run_mt5.py",
    r"python.exe C:gs\scripts\run_mt5.py",
    "python.exe ./scripts/run_mt5.py",
])
def test_relative_script_path_not_identified(cmd):
    r = rm._ProcRow(910006, cmd, NOW)
    assert rm._row_fate(r) == "supervisor"
    assert rm._row_identified(r) is False
    assert rm._row_script_path(r) is None


def test_cmdline_case_and_trailing_dot_space_normalized():
    for cmd in (f'python.exe "{SCRIPT.upper()}"',
                f'python.exe "{SCRIPT}."',
                f'python.exe "{SCRIPT} "',
                f'python.exe "{SCRIPT}. "'):
        r = rm._ProcRow(910006, cmd, NOW)
        assert rm._row_fate(r) == "supervisor", cmd
        assert rm._row_identified(r) is True, cmd
    assert rm._same_script_path(
        r"C:\GS\SCRIPTS\RUN_MT5.PY.",
        Path(r"c:\gs\scripts\run_mt5.py")) is True
    assert rm._same_script_path(
        r"C:\gs\.\scripts\run_mt5.py",
        Path(r"c:\gs\scripts\run_mt5.py")) is True


# -------------------------------------------------------------- markers
def test_marker_future_dated_rejected(tmp_path):
    p = tmp_path / "mt5_STOPPED"
    p.write_text("clean stop\n")
    future = time.time() + 60
    os.utime(p, (future, future))
    assert rm._deliberate_stop_reason(
        tmp_path, time.time()) is None


def test_marker_pid_binding_mismatch_rejected(tmp_path):
    (tmp_path / "mt5_STOPPED").write_text(
        "twin supervisor clean stop pid=910099\n")
    assert rm._deliberate_stop_reason(
        tmp_path, time.time() - 10) is None
    assert rm._deliberate_stop_reason(
        tmp_path, time.time() - 10,
        expected_pid=910007) is None
    assert rm._deliberate_stop_reason(
        tmp_path, time.time() - 10,
        expected_pid=910099) is not None


def test_marker_unbound_still_honored(tmp_path):
    (tmp_path / "mt5_STOPPED").write_text("clean stop\n")
    assert rm._deliberate_stop_reason(
        tmp_path, time.time() - 10) is not None


def test_marker_fifo_returns_promptly(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("no mkfifo")
    os.mkfifo(tmp_path / "mt5_STOPPED")
    result = []
    t = threading.Thread(
        target=lambda: result.append(rm._deliberate_stop_reason(
            tmp_path, time.time() - 10)), daemon=True)
    t.start()
    t.join(2.0)
    assert not t.is_alive()
    assert result == [None]


def test_heartbeat_phase_plain_str_and_future_beat(tmp_path):
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps({
        "pid": 910007, "phase": {"x": "y"},
        "last_beat_at": time.time()}))
    assert rm._read_heartbeat_phase(
        tmp_path, expected_pid=910007,
        since_wall_ts=time.time() - 10) is None
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps({
        "pid": 910007, "phase": "run",
        "last_beat_at": time.time() + 119}))
    assert rm._read_heartbeat_phase(
        tmp_path, expected_pid=910007,
        since_wall_ts=time.time() - 10) is None
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps({
        "pid": 910007, "phase": "warmup:qm_d1",
        "last_beat_at": time.time()}))
    assert rm._read_heartbeat_phase(
        tmp_path, expected_pid=910007,
        since_wall_ts=time.time() - 10) == "warmup:qm_d1"


def test_heartbeat_capped_read(tmp_path):
    (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps({
        "pid": 910007, "phase": "A" * 5_000_000,
        "last_beat_at": time.time()}))
    ph = rm._read_heartbeat_phase(
        tmp_path, expected_pid=910007,
        since_wall_ts=time.time() - 5)
    assert ph is None or len(ph) <= 65536


# ------------------------------------------------------------- pid file
def test_pid_file_tmp_cleanup_on_replace_failure(tmp_path):
    dest = tmp_path / "mt5_SUPERVISOR"
    dest.mkdir()
    rm._write_supervisor_pid_file(dest, "abc123", NOW.isoformat())
    assert [p.name for p in tmp_path.iterdir()
            if p.name.endswith(".tmp")] == []


def test_pid_file_run_id_separators_sanitized(tmp_path):
    dest = tmp_path / "mt5_SUPERVISOR"
    rm._write_supervisor_pid_file(
        dest, "../../evil", NOW.isoformat())  # no ValueError
    assert dest.is_file()
    assert json.loads(dest.read_text())["pid"] == OWN


def test_pid_file_remove_toctou_newer_survives(tmp_path,
                                                monkeypatch):
    pf = tmp_path / "mt5_SUPERVISOR"
    pf.write_text(json.dumps({"pid": 910008, "run_id": "ours"}))
    real_loads = rm.json.loads

    def racing_loads(text, *a, **k):
        pf.write_text(json.dumps(
            {"pid": 910009, "run_id": "newer"}))
        return real_loads(text, *a, **k)

    monkeypatch.setattr(rm.json, "loads", racing_loads)
    rm._remove_supervisor_pid_file(pf, run_id="ours")
    monkeypatch.undo()
    assert pf.exists()
    assert json.loads(pf.read_text())["run_id"] == "newer"


def test_pid_file_junk_removed(tmp_path):
    pf = tmp_path / "mt5_SUPERVISOR"
    pf.write_text("[1,2,3]")
    rm._remove_supervisor_pid_file(pf, run_id="ours")
    assert not pf.exists()


# ----------------------------------------------------------------- argv
def test_journal_value_ignores_after_separator():
    assert rm._journal_value_from_argv(
        ["--", "--journal", "/evil/j.jsonl"]) is None
    assert rm._journal_value_from_argv(
        ["--journal", "/ok/j.jsonl", "--",
         "--journal", "/evil/j.jsonl"]) == "/ok/j.jsonl"


def test_strip_legacy_flags_non_str_passthrough():
    assert rm._strip_legacy_supervisor_flags(
        ["--symbol", 123, None]) == ["--symbol", 123, None]
    assert rm._strip_legacy_supervisor_flags(
        ["--", "--mt5-supervisor"]) == ["--", "--mt5-supervisor"]


def test_detach_after_separator_not_consumed(tmp_path,
                                             monkeypatch):
    cap = []
    monkeypatch.setattr(
        rm, "_default_spawn",
        lambda argv, env=None, log_path=None: cap.append(argv))
    monkeypatch.setattr(rm, "_self_install_autostart",
                        lambda d: None)
    with pytest.raises(SystemExit):
        rm.main(["--journal", str(tmp_path / "j.jsonl"),
                 "--", "--detach"])
    assert cap == []


def test_engine_child_detach_after_separator_rejected(
        monkeypatch):
    # --detach after -- is positional data, never a fate flag
    # _strip_detach consumes (the strip-level preservation
    # below) — and since the config10c argv guard, main()
    # rejects separator+data at the console in BOTH fates
    # (mirrors test_detach_after_separator_not_consumed and
    # the modes9a ghost-row shape), instead of dispatching
    # it to _run_engine to die there.  The engine never runs.
    assert rm._strip_detach(["--", "--detach"]) == \
        ["--", "--detach"]
    cap = []
    monkeypatch.setattr(
        rm, "_run_engine", lambda a: cap.append(list(a)) or 0)
    with pytest.raises(SystemExit):
        rm.main(["--engine-child", "--", "--detach"])
    assert cap == []


def test_detach_mkdirs_journal_dir(tmp_path, monkeypatch):
    cap = []
    monkeypatch.setattr(
        rm, "_default_spawn",
        lambda argv, env=None, log_path=None: cap.append(
            (argv, log_path)))
    monkeypatch.delenv("GS_MT5_DETACHED", raising=False)
    journal = tmp_path / "nope" / "sub" / "j.jsonl"
    assert rm.main(["--detach", "--journal", str(journal)]) == 0
    assert cap and Path(cap[0][1]).parent.is_dir()


# --------------------------------------------------------------- dotenv
def _dotenv(tmp_path, monkeypatch, raw: bytes, keys):
    envf = tmp_path / ".env"
    envf.write_bytes(raw)
    monkeypatch.setattr(rm, "_dotenv_path", lambda: envf)
    for k in keys:
        monkeypatch.delenv(k, raising=False)
    n = rm._load_dotenv()
    return n, {k: os.environ.get(k) for k in keys}


def test_dotenv_split_on_newline_only(tmp_path, monkeypatch):
    keys = ["GS_WIN4B_PW", "GS_WIN4B_CHAT"]
    _, got = _dotenv(
        tmp_path, monkeypatch,
        "GS_WIN4B_PW=foo\u2028GS_WIN4B_CHAT=999\n".encode(), keys)
    assert got["GS_WIN4B_CHAT"] is None
    _, got = _dotenv(
        tmp_path, monkeypatch,
        b"GS_WIN4B_PW=foo\x0bGS_WIN4B_CHAT=888\n", keys)
    assert got["GS_WIN4B_CHAT"] is None


def test_dotenv_utf32_and_utf16_bom(tmp_path, monkeypatch):
    keys = ["GS_WIN4B_PW"]
    _, got = _dotenv(tmp_path, monkeypatch,
                     "GS_WIN4B_PW=secret\n".encode("utf-32"), keys)
    assert got["GS_WIN4B_PW"] == "secret"
    _, got = _dotenv(tmp_path, monkeypatch,
                     "GS_WIN4B_PW=secret2\n".encode("utf-16"), keys)
    assert got["GS_WIN4B_PW"] == "secret2"


def test_dotenv_cp1252_fallback(tmp_path, monkeypatch):
    _, got = _dotenv(
        tmp_path, monkeypatch,
        "GS_WIN4B_PW=pässwörd€\n".encode("cp1252"),
        ["GS_WIN4B_PW"])
    assert got["GS_WIN4B_PW"] == "pässwörd€"


def test_dotenv_quoted_comment_and_invalid_lines(tmp_path,
                                                  monkeypatch):
    keys = ["GS_WIN4B_A", "GS_WIN4B_B", "GS_WIN4B_C"]
    _, got = _dotenv(
        tmp_path, monkeypatch,
        b'GS_WIN4B_A="v" # note\n'
        b'GS_WIN4B_B="abc"junk\n'
        b"not a line\n"
        b"GS_WIN4B_C=val#keep\n"
        b"=orphan\n", keys)
    assert got["GS_WIN4B_A"] == "v"
    assert got["GS_WIN4B_B"] is None  # invalid line skipped
    assert got["GS_WIN4B_C"] == "val#keep"


# -------------------------------------------------------- journal paths
@pytest.mark.parametrize("bad", [
    "CON", "NUL", "nul.jsonl", "COM1", "COM1.jsonl", "LPT9.txt",
    "journal.jsonl.", "dir/CON/j.jsonl", "j.jsonl:hidden",
    r"C:journal.jsonl", "j\x00.jsonl", ".", "..", "/",
    r"C:\\", "data/", "%GS_WIN4B_UNDEFINED_XYZ%/j.jsonl",
])
def test_journal_path_validation_rejects(bad):
    assert rm._engine_journal_path(bad) is None
    assert rm._journal_value_from_argv(["--journal", bad]) is None


def test_journal_path_quoted_and_var_expanded(tmp_path,
                                              monkeypatch):
    monkeypatch.setenv("GS_WIN4B_JDIR", str(tmp_path))
    got = rm._journal_value_from_argv(
        ["--journal", '"%GS_WIN4B_JDIR%/j.jsonl"'])
    assert got == str(tmp_path / "j.jsonl")
    assert rm._engine_journal_path(
        "%GS_WIN4B_JDIR%/j.jsonl") == tmp_path / "j.jsonl"
    assert rm._journal_value_from_argv(
        ["--journal", "rel/j.jsonl"]) == "rel/j.jsonl"
    assert rm._journal_value_from_argv(
        ["--journal", r"\\server\share\j.jsonl"]) is not None


# ------------------------------------------------------------ misc seams
def test_decode_proc_output_utf16le_no_bom():
    text = "python C:\\gs\\scripts\\run_mt5.py --engine-child"
    assert rm._decode_proc_output(
        text.encode("utf-16-le")) == text
    assert rm._decode_proc_output(
        text.encode("utf-16-be")) == text
    assert rm._decode_proc_output(
        "José".encode("cp1252")) == "José"


def test_terminate_proc_poll_verifies_death(monkeypatch):
    monkeypatch.setattr(rm.time, "sleep", lambda s: None)

    class FakeProc:
        def __init__(self):
            self.killed = False
            self.polls = 0
            self.post_kill_polls = 0

        def terminate(self):
            pass

        def poll(self):
            self.polls += 1
            if self.killed:
                self.post_kill_polls += 1
                return -9 if self.post_kill_polls >= 2 else None
            return None

        def kill(self):
            self.killed = True

    fp = FakeProc()
    rm._terminate_proc(fp)
    assert fp.killed
    assert fp.post_kill_polls >= 2  # death poll-verified after kill
