"""win8c audit: run_mt5 grammar alignment with autostart_watchdog
(round7 residual) + fresh degenerate audit of supervisor
spawn/clear, startup gates, journal_lock.

Mock/scratch only: fake process tables (kills recorded, never
run), tmp_path files.  No real process is signalled or spawned.
"""
import importlib.util
import json
import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_watchdog as wd

from goldenswing.live import journal_lock as jl
from goldenswing.live import startup as st


def _load():
    path = (Path(__file__).resolve().parent.parent
            / "scripts" / "run_mt5.py")
    spec = importlib.util.spec_from_file_location(
        "run_mt5_win8c", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


rm = _load()
OWN = os.getpid()
SCRIPT = str(Path(rm.__file__).resolve())
NOW = datetime.now(timezone.utc)
WIN_OWN = r"C:\gs\scripts\run_mt5.py"


def row(pid, created, cmd=None, parent=None, session=1):
    if cmd is None:
        cmd = f'python.exe "{SCRIPT}"'
    return rm._ProcRow(pid, cmd, created, session, parent)


def cim_json(rows):
    return json.dumps([{
        "ProcessId": r.pid, "CommandLine": r.command_line,
        "CreationDate": r.created.isoformat() if r.created else None,
        "SessionId": r.session_id, "ParentProcessId": r.parent_pid,
    } for r in rows])


class FakeRun:
    """One live table; taskkill removes the pid (recorded only)."""

    def __init__(self, rows):
        self.live = {r.pid: r for r in rows}
        self.kills = []

    def __call__(self, argv):
        if argv[0] == "powershell" and "Get-CimInstance" in argv[-1] \
                and "Terminate" not in argv[-1] \
                and "GetOwner" not in argv[-1]:
            return SimpleNamespace(
                returncode=0,
                stdout=cim_json(list(self.live.values())),
                stderr="")
        if argv[0] == "taskkill":
            pid = int(argv[2])
            self.kills.append(pid)
            self.live.pop(pid, None)
            return SimpleNamespace(returncode=0, stdout="",
                                   stderr="")
        if argv[0] == "wmic":
            return SimpleNamespace(returncode=1, stdout="",
                                   stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def clear(tmp_path, rows):
    run = FakeRun(rows)
    alerts = []
    rm._startup_clear(tmp_path, tmp_path / "j.jsonl", run,
                      alerts.append, sleep_fn=lambda s: None)
    return run, alerts


# --------------------------------------- grammar alignment (round7)
@pytest.mark.parametrize("cmd", [
    r"pypy3.exe C:\gs\scripts\run_mt5.py",
    r"pypy.exe C:\gs\scripts\run_mt5.py --detach",
    r"C:\gs\.venv\Scripts\pypyw.exe C:\gs\scripts\run_mt5.py",
    r"pypy3.10.exe C:\gs\scripts\run_mt5.py",
    r"python3.13td.exe C:\gs\scripts\run_mt5.py",
    r"python3.13d.exe C:\gs\scripts\run_mt5.py",
    r"pythonw3.12t.exe C:\gs\scripts\run_mt5.py",
])
def test_pypy_and_build_suffix_interpreters_are_supervisors(cmd):
    # Watchdog reads these live; run_mt5 read them as nobody —
    # the manual clear never cleared the twin and a duplicate
    # trader spawned beside it.
    assert wd.is_gs_cmdline(cmd)
    r = rm._ProcRow(930201, cmd, NOW)
    assert rm._row_fate(r) == "supervisor"
    assert rm._row_is_own_copy(r, WIN_OWN)


@pytest.mark.parametrize("host", [
    "127.5.6.7", "127.255.0.9", "[::ffff:127.0.0.1]",
    "[0:0:0:0:0:0:0:1]", "localhost.localdomain",
    "ip6-localhost", "127.0.0.1", "localhost", "[::1]",
])
def test_loopback_admin_share_is_own_copy(host):
    cmd = rf'pypy3.exe "\\{host}\C$\gs\scripts\run_mt5.py"'
    assert wd.is_gs_cmdline(cmd)
    assert not wd._gs_foreign_copy(cmd, Path(r"C:\gs"))
    r = rm._ProcRow(930202, cmd, NOW)
    assert rm._row_fate(r) == "supervisor"
    assert rm._row_is_own_copy(r, WIN_OWN), host


@pytest.mark.parametrize("host", [
    "127.999.1.1", "127.1.2.999", "localhost.evil.com",
    "[::ffff:128.0.0.1]", "128.0.0.1",
])
def test_loopback_lookalike_stays_foreign(host):
    cmd = rf'python.exe "\\{host}\C$\gs\scripts\run_mt5.py"'
    r = rm._ProcRow(930203, cmd, NOW)
    assert not rm._row_is_own_copy(r, WIN_OWN), host


@pytest.mark.parametrize("cmd", [
    # Single quotes are literal to CommandLineToArgvW: python
    # cannot open 'C:\...' — a ghost, never a twin to clear
    # and never a live supervisor.
    r"python.exe 'C:\gs\scripts\run_mt5.py'",
    r"'python.exe' C:\gs\scripts\run_mt5.py",
    # Quoted span concatenated with the next flag is ONE
    # unopenable token (script--detach).
    r'python.exe "C:\gs\scripts\run_mt5.py"--detach',
    r'python.exe"C:\gs\scripts\run_mt5.py"',
    # py launcher -0 lists interpreters and exits.
    r"py.exe -0 C:\gs\scripts\run_mt5.py",
    r"py.exe -0p C:\gs\scripts\run_mt5.py",
])
def test_ghost_argv_shapes_never_supervisor(cmd):
    assert not wd.is_gs_cmdline(cmd)
    r = rm._ProcRow(930204, cmd, NOW)
    assert rm._row_fate(r) is None, cmd


def test_enumeration_filters_include_pypy():
    # Classifier alignment is dead if the table never carries
    # the row: both enumerators filtered Name python%/py only.
    assert "pypy" in " ".join(rm._PS_LIST)
    assert "pypy" in " ".join(rm._WMIC_LIST)


@pytest.mark.parametrize("cmd,fate", [
    (f'python.exe "{SCRIPT}" --help', None),
    (f'python.exe "{SCRIPT}" -h', None),
    (f'python.exe "{SCRIPT}" --hel', None),
    (f'python.exe "{SCRIPT}" --engine-child=x', None),
    (f'python.exe "{SCRIPT}" --engine-chil', None),
    (f'python.exe "{SCRIPT}" --engine-child --help', None),
    # Legacy token value is data (watchdog grammar): the
    # supervisor runs.
    (f'python.exe "{SCRIPT}" --supervisor-token --help',
     "supervisor"),
    (f'python.exe "{SCRIPT}" --engine-child', "engine"),
    (f'python.exe "{SCRIPT}" --detach', "supervisor"),
])
def test_fate_ghost_flags(cmd, fate):
    # --help/abbreviated fate flags exit in argparse; reading
    # them supervisor made the clear chase a ghost and banner
    # a LIVE TWIN that was already gone.
    assert rm._row_fate(row(930205, NOW, cmd=cmd)) == fate


# ------------------------------------------ fresh clear degenerates
def test_merge_cmdline_conflict_is_unknown_not_killable():
    # CIM says dated own-copy supervisor, wmic says the pid is
    # an editor (reuse between enumerations).  Primary-wins
    # kept a dated killable identity for a stranger.
    primary = row(930206, NOW - timedelta(hours=1))
    secondary = row(930206, NOW - timedelta(minutes=1),
                    cmd=r'python.exe "C:\other\editor.py"')
    merged = rm._merge_proc_rows([primary], [secondary])[0]
    assert not rm._row_identified(merged)
    assert merged.created is None
    assert rm._row_fate(merged) is None


def test_future_dated_engine_not_cleared_named_twin(
        tmp_path, capsys):
    # A junk future CreationDate on an ENGINE row fell into
    # "parent is not a younger supervisor" and was killed;
    # the supervisor shape is a named LIVE TWIN, never cleared.
    self_row = row(OWN, NOW - timedelta(minutes=5))
    eng = row(930207, NOW + timedelta(days=1),
              cmd=f'pypy.exe "{SCRIPT}" --engine-child',
              parent=930299)
    run, alerts = clear(tmp_path, [self_row, eng])
    out = capsys.readouterr().out
    assert run.kills == []
    assert 930207 in run.live
    assert "LIVE TWIN" in out
    assert alerts


def test_respelled_cim_keys_are_unknown_not_invisible():
    # A twin row with respelled identity keys was silently
    # dropped: the table read clean and a duplicate spawned.
    # Ambiguous source = degraded/unknown, never clean.
    text = json.dumps([
        {"ProcessId": OWN, "CommandLine": f'python.exe "{SCRIPT}"',
         "CreationDate": NOW.isoformat()},
        {"processid": 930208,
         "commandline": f'python.exe "{SCRIPT}"',
         "creationdate": NOW.isoformat()},
    ])
    assert rm._parse_cim_json_rows(text) is None


def test_lying_int_pid_never_interpolates_into_kill():
    class EvilInt(int):
        def __str__(self):
            return "999999"
    pid = rm._valid_pid(EvilInt(930209))
    assert type(pid) is int and str(pid) == "930209"
    seen = []
    rc, _o, _e, err = rm._run_kill_command(
        lambda argv: seen.append(argv) or SimpleNamespace(
            returncode=EvilInt(1), stdout="", stderr=""),
        rm._TASKKILL, EvilInt(930209))
    assert err == ""
    assert seen[0][2] == "930209"
    assert type(rc) is int and rc == 1
    assert "930209" not in rm._describe_returncode(EvilInt(0))


def test_main_lying_argv_str_is_not_fate_switch(monkeypatch):
    class LyingStr(str):
        def __eq__(self, other):
            return True
        __hash__ = str.__hash__
    # Stored "--journal", __eq__ claims --engine-child: main
    # dispatched an unsupervised engine on a lying argv item.
    called = []
    monkeypatch.setattr(rm, "_run_engine",
                        lambda argv: called.append(argv) or 0)
    monkeypatch.setattr(rm, "_supervise",
                        lambda argv: called.append(argv) or 0)
    with pytest.raises(SystemExit):
        rm.main([LyingStr("--journal")])
    assert called == []


# --------------------------------------------- composed rehearsal
def test_composed_twin_foreign_unknown(tmp_path, capsys):
    # Younger twin (PyPy + quoted argv): recognised own-copy,
    # younger wins — no clear, named.  Older foreign copy:
    # never cleared, named different copy, start proceeds.
    # Dateless own-copy: unknown age — clear refused, named.
    self_row = row(OWN, NOW - timedelta(minutes=5))
    twin = row(930210, NOW - timedelta(minutes=1),
               cmd=f'pypyw.exe "{SCRIPT}"')
    foreign = row(930211, NOW - timedelta(hours=2),
                  cmd=r'pypy3.exe "C:\other\scripts\run_mt5.py"')
    unknown = row(930212, None,
                  cmd=f'pypy.exe "{SCRIPT}" --engine-child')
    run, _alerts = clear(
        tmp_path, [self_row, twin, foreign, unknown])
    out = capsys.readouterr().out
    assert run.kills == []
    assert {930210, 930211, 930212} <= set(run.live)
    assert "younger start" in out
    assert "different copy" in out
    assert "age unprovable" in out


def test_composed_older_twin_cleared_not_foreign(tmp_path):
    # The same PyPy+quoted twin, older: own-copy, so the
    # newest start clears it (pre-fix it read foreign/nobody
    # and survived beside the new engine).
    self_row = row(OWN, NOW - timedelta(minutes=5))
    twin = row(930213, NOW - timedelta(hours=1),
               cmd=f'pypyw.exe "{SCRIPT}"')
    run, _alerts = clear(tmp_path, [self_row, twin])
    assert run.kills == [930213]
    assert 930213 not in run.live


# ------------------------------------------------------- startup
def test_backdated_gap_decimal_numpy_dress():
    # Decimal/numpy bar counts read as 1 bar: the gap start
    # was backdated ~4h instead of ~16 days, delaying every
    # escalation threshold.
    np = pytest.importorskip("numpy")
    for value, bars in [(Decimal(100), 100),
                        (Decimal("2.5"), 3),
                        (np.int64(100), 100),
                        (np.float64(2.5), 3)]:
        got = st._backdated_gap_start(
            SimpleNamespace(h4_gap_bars=value), NOW)
        assert got == NOW - timedelta(
            seconds=st.H4_SECONDS * bars), value


def test_align_gap_ancient_check_in_utc():
    # 2025-01-01+14:00 is 2024 in UTC: the local-year check
    # waved an ancient forged sidecar through.
    gt = SimpleNamespace(_state={"open_gap": {
        "started_at": "2025-01-01T00:30:00+14:00"}})
    assert st.align_gap_sidecars(gt, NOW) is None


def test_startup_now_subclass_lying_comparison(tmp_path):
    class LyingNow(datetime):
        def __gt__(self, other):
            return False
    forged = LyingNow(2100, 1, 1, tzinfo=timezone.utc)
    report = st.initialize_engine(
        journal_path=str(tmp_path / "j.jsonl"),
        recovery=SimpleNamespace(
            startup_check=lambda p: ("NOMINAL", ""), monitor=None),
        gap_tracker=SimpleNamespace(update=lambda *a, **k: None),
        tracker=None, tracker_state_path=None,
        check_data_health_fn=lambda: None,
        fetch_broker_state=lambda: None,
        fetch_missing_bars=lambda: None,
        last_observed_price_fn=lambda: None,
        now=forged)
    assert not report.ready
    assert "forged" in (report.error or "")


# ---------------------------------------------------- journal_lock
def test_nested_transaction_via_hardlink_alias_reenters(tmp_path):
    # Same journal inode under an alias name: the nested
    # transaction flocked against itself (blocking=False read
    # contested; blocking=True deadlocked on its own lock).
    journal = tmp_path / "j.jsonl"
    journal.write_text('{"a": 1}\n')
    alias = tmp_path / "alias.jsonl"
    os.link(journal, alias)
    with jl.journal_transaction(str(journal)) as outer:
        assert outer
        with jl.journal_transaction(
                str(alias), blocking=False) as inner:
            assert inner
            jl.append_journal_record(str(alias), {"b": 2})
    lines = journal.read_text().strip().splitlines()
    assert json.loads(lines[-1])["seq"] == 2


def test_lock_replaced_while_held_absent_journal(tmp_path):
    # Journal absent at entry + lock file unlinked/recreated
    # while held: a competitor entered the transaction
    # concurrently (stale-lock stealing).  The journal inode
    # itself must be pinned from entry.
    journal = tmp_path / "new.jsonl"
    entered = []

    def competitor():
        with jl.journal_transaction(
                str(journal), blocking=False) as got:
            entered.append(got)

    with jl.journal_transaction(str(journal)) as outer:
        assert outer
        os.unlink(str(journal) + ".lock")
        t = threading.Thread(target=competitor)
        t.start()
        t.join(5)
        assert not t.is_alive()
    assert entered == [False]


def test_call_with_timeout_decimal_numpy_dress():
    np = pytest.importorskip("numpy")
    assert jl.call_with_timeout(lambda: 7, Decimal(2)) == 7
    assert jl.call_with_timeout(lambda: 8, np.float64(2)) == 8
    with pytest.raises(ValueError):
        jl.call_with_timeout(lambda: 9, Decimal("NaN"))


def test_run_tick_guarded_decimal_numpy_dress(tmp_path):
    np = pytest.importorskip("numpy")
    journal = str(tmp_path / "j.jsonl")
    status, result = jl.run_tick_guarded(
        journal, lambda p: "done",
        retry_attempts=np.int64(2),
        retry_delay_s=Decimal(0),
        contention_alert_after=np.int64(3))
    assert (status, result) == ("ran", "done")
