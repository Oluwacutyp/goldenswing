"""win7a audit: supervisor/autostart/process-identity degenerate
shapes beyond win4a-win6a.  Mock/scratch only: fake process
tables, fake pids, tmp_path files; no real process is ever
signalled or spawned (spawners are recording fakes)."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd
import install_gs_autostart as inst

from goldenswing.execution.watchdog import (
    FeedWatchdog,
    WatchdogConfig,
    _append_regular,
    _write_regular,
)

REPO = Path(r"C:\gs")
OWN_CMD = r'python.exe "C:\gs\scripts\run_mt5.py"'


class Evil:
    def __str__(self):
        raise RuntimeError("boom")

    def __format__(self, spec):
        raise RuntimeError("boom")


# ------------------------------------------------ process identity

@pytest.mark.parametrize("cmd", [
    # Single quotes are literal to Windows argv parsing: python
    # cannot open 'C:\...' — a ghost read alive forever.
    r"python.exe 'C:\gs\scripts\run_mt5.py'",
    r"'python.exe' C:\gs\scripts\run_mt5.py",
    # Quoted span concatenated with the next flag is ONE token
    # (script--detach) under CommandLineToArgvW: unopenable.
    r'python.exe "C:\gs\scripts\run_mt5.py"--detach',
    r'python.exe"C:\gs\scripts\run_mt5.py"',
    # py launcher -0 lists interpreters and exits.
    r"py.exe -0 C:\gs\scripts\run_mt5.py",
    r"py.exe -0p C:\gs\scripts\run_mt5.py",
])
def test_ghost_cmdlines_never_alive(cmd):
    assert not wd.is_gs_cmdline(cmd)
    v = wd.gs_verdict(
        [{"pid": 930101, "cmdline": cmd, "created": None}],
        None, repo=REPO)
    assert not v.alive


def test_devon_single_quoted_module_ghost():
    assert not wd.is_devon_cmdline("python.exe -m 'nomorals'")
    assert not wd.is_devon_cmdline("py.exe -0 -m nomorals")


@pytest.mark.parametrize("cmd", [
    # Legacy supervisor-token VALUE is consumed by run_mt5's
    # stripper: --help/--engine-child there are data, and the
    # supervisor runs.  Reading it dead started a duplicate.
    r"python.exe C:\gs\scripts\run_mt5.py --supervisor-token --help",
    r"python.exe C:\gs\scripts\run_mt5.py --supervisor-token --engine-child",
    r"pypy3.exe C:\gs\scripts\run_mt5.py",
    r"pypy.exe C:\gs\scripts\run_mt5.py --detach",
    r"C:\gs\.venv\Scripts\pypyw.exe C:\gs\scripts\run_mt5.py",
])
def test_live_supervisor_shapes_alive(cmd):
    assert wd.is_gs_cmdline(cmd)
    assert not wd._gs_foreign_copy(cmd, REPO)


@pytest.mark.parametrize("host", [
    "127.5.6.7", "127.255.0.9", "[::ffff:127.0.0.1]",
    "[0:0:0:0:0:0:0:1]", "localhost.localdomain",
    "ip6-localhost",
])
def test_loopback_admin_share_respellings_own(host):
    cmd = rf'python.exe "\\{host}\C$\gs\scripts\run_mt5.py"'
    assert wd.is_gs_cmdline(cmd)
    assert not wd._gs_foreign_copy(cmd, REPO)


def test_foreign_loopback_lookalike_stays_foreign():
    cmd = r'python.exe "\\127.999.1.1\C$\gs\scripts\run_mt5.py"'
    assert wd._gs_foreign_copy(cmd, REPO)


class _DictRow(dict):
    pass


def test_lying_dict_subclass_row_is_unknown_not_dead():
    v = wd.gs_verdict(
        [_DictRow(pid=930102, cmdline=OWN_CMD, created=None)],
        None, repo=REPO)
    assert not v.alive
    assert "scan FAILED" in v.evidence


def test_respelled_row_keys_unknown_not_dead():
    v = wd.gs_verdict(
        [{"PID": 930103, "Cmdline": OWN_CMD, "created": None}],
        None, repo=REPO)
    assert not v.alive
    assert "scan FAILED" in v.evidence


def test_huge_cmdline_row_unknown_not_dead():
    v = wd.gs_verdict(
        [{"pid": 930104, "cmdline": OWN_CMD + " " + "x" * 40000,
          "created": None}], None, repo=REPO)
    assert not v.alive
    assert "scan FAILED" in v.evidence


def test_scan_respelled_cim_keys_unknown():
    rows = [{"ProcessId": os.getpid(), "CommandLine": "python",
             "CreationDate": None},
            {"processid": 930105, "commandline": OWN_CMD,
             "creationdate": None}]
    runner = lambda script: subprocess.CompletedProcess(
        [], 0, json.dumps(rows), "")
    assert wd.scan_processes(runner=runner,
                             platform="win32") is None


def test_verdict_junk_repo_never_crashes():
    for repo in (123, Evil(), object()):
        v = wd.gs_verdict(
            [{"pid": 930106, "cmdline": OWN_CMD, "created": None}],
            None, repo=repo)
        assert isinstance(v.alive, bool)


def test_pid_alive_raising_killer_never_crashes():
    def killer(pid, sig):
        raise RuntimeError("boom")
    assert wd.pid_alive(930107, killer=killer) is False


# ------------------------------------------------ tick / backoff

def test_name_variant_shares_tick_lock(tmp_path):
    spawned = []
    with wd.tick_lock(tmp_path, "Golden Swing") as held:
        assert held
        out = wd.check_and_start(
            "GoldenSwing", False, ["python", "run_mt5.py"],
            tmp_path, tmp_path,
            spawner=lambda a, c, log: spawned.append(a) or 930201)
    assert out == "locked"
    assert spawned == []


@pytest.mark.parametrize("bad_now", [1.0, 5e-324, -3600.0])
def test_past_or_denormal_now_never_bypasses_backoff(
        tmp_path, bad_now):
    now = time.time()
    state = tmp_path / "autostart_goldenswing_starts.json"
    assert wd._save_starts(state, [now - 10] * 1
                           + [now - 9, now - 8, now - 7, now - 6])
    spawned = []
    out = wd.check_and_start(
        "GoldenSwing", False, ["python", "run_mt5.py"],
        tmp_path, tmp_path,
        now=(now + bad_now if bad_now == -3600.0 else bad_now),
        spawner=lambda a, c, log: spawned.append(a) or 930202)
    assert out == "backoff"
    assert spawned == []


def test_duplicate_start_timestamps_are_real_starts(tmp_path):
    # Guard: same-second ticks legitimately record duplicate
    # timestamps (modes4c pins [1000.0]*3); deduping them would
    # erase crash-loop evidence.
    now = time.time()
    state = tmp_path / "starts.json"
    state.write_text(json.dumps([now] * 20), encoding="utf-8")
    loaded = wd._load_starts(state)
    assert loaded == [now] * 20
    assert wd.backoff_wait_s(loaded, now) == 3600.0


def test_save_starts_junk_iterable_fails_closed(tmp_path):
    state = tmp_path / "starts.json"

    def gen():
        yield time.time()
        raise RuntimeError("boom")

    assert wd._save_starts(state, gen()) is False
    assert wd._save_starts(state, [time.time()] * 100000) is False
    assert not state.exists()


def test_evidence_raising_or_huge_never_crashes_tick(tmp_path):
    out = wd.check_and_start(
        "GoldenSwing", True, ["python"], tmp_path, tmp_path,
        evidence=Evil())
    assert out == "alive"
    out = wd.check_and_start(
        "GoldenSwing", True, ["python"], tmp_path, tmp_path,
        evidence="x" * 1_000_000)
    assert out == "alive"


def test_tick_lock_junk_name_fails_closed(tmp_path):
    with wd.tick_lock(tmp_path, Evil()) as held:
        assert held is False
    with wd.tick_lock(tmp_path, "x" * 10000) as held:
        assert held is False


def test_tick_lock_write_failure_releases(tmp_path, monkeypatch):
    real_write = os.write

    def boom(fd, data):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(os, "write", boom)
        with wd.tick_lock(tmp_path, "goldenswing") as held:
            assert held is False
    assert os.write is real_write
    # The failed lock must not wedge the next tick.
    with wd.tick_lock(tmp_path, "goldenswing") as held:
        assert held is True


def test_tick_lock_release_never_deletes_competitor(
        tmp_path, monkeypatch):
    lock = tmp_path / "autostart_goldenswing.lock"
    real_read = wd._read_regular_capped
    swapped = []

    def swapping_read(path, cap=65536):
        result = real_read(path, cap)
        if not swapped:
            swapped.append(True)
            # Competitor lock lands between our token read and
            # the release unlink.
            lock.write_text("competitor-token", encoding="utf-8")
        return result

    with wd.tick_lock(tmp_path, "goldenswing") as held:
        assert held
        monkeypatch.setattr(wd, "_read_regular_capped",
                            swapping_read)
    assert lock.read_text(encoding="utf-8") == "competitor-token"


def _partial_write(monkeypatch):
    real_write = os.write
    monkeypatch.setattr(
        os, "write",
        lambda fd, data: real_write(fd, bytes(data[:1])))


def test_partial_writes_never_tear_records(tmp_path, monkeypatch):
    _partial_write(monkeypatch)
    log = tmp_path / "autostart.log"
    assert lib.append_regular(log, "hello journal line\n")
    assert log.read_text(encoding="utf-8") == "hello journal line\n"
    state = tmp_path / "starts.json"
    now = time.time()
    assert wd._save_starts(state, [now - 5, now])
    assert wd._load_starts(state) == [now - 5, now]
    outbox = tmp_path / "outbox.txt"
    assert _append_regular(outbox, "alert line\n")
    assert outbox.read_text(encoding="utf-8") == "alert line\n"
    marker = tmp_path / "marker.armed"
    marker.write_text("old-content-longer", encoding="utf-8")
    assert _write_regular(marker, "new")
    assert marker.read_text(encoding="utf-8") == "new"


def test_spawn_detached_null_and_huge_argv_refused(tmp_path):
    log = tmp_path / "spawn.log"
    with pytest.raises(ValueError):
        wd.spawn_detached(["python\x00evil"], tmp_path, log)
    with pytest.raises(ValueError):
        wd.spawn_detached(["python", "x" * 40000], tmp_path, log)
    assert not log.exists()


def test_watchdog_main_help_plus_junk_refused(capsys):
    for argv in (["--help", "--gs"], ["--gs", "--help"],
                 ["-h", "--devon"]):
        with pytest.raises(SystemExit) as exc:
            wd.main(argv)
        assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        wd.main(["--help"])
    assert exc.value.code == 0


# ------------------------------------------------ autostart lib

def test_opted_out_respelled_key_and_value():
    # Fullwidth key carrying the owner's stop is still the stop.
    assert lib.opted_out({"ＧＳ_AUTOSTART_SELF_INSTALL": "0"})
    assert lib.opted_out({"GS_AUTOSTART_SELF_INSTALL": "０"})

    class Key(str):
        pass

    assert lib.opted_out({Key("gs_autostart_self_install"): "0"})
    # Fullwidth enable spelling is an enable, not junk-off churn.
    assert not lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": "ｔｒｕｅ"})


def _spec(tmp_path, **over):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    script = repo / "scripts" / "autostart_watchdog.py"
    script.write_text("# watchdog\n", encoding="utf-8")
    py = tmp_path / "py" / "python.exe"
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_bytes(b"MZ-fake-python")
    fields = {
        "name": "GoldenSwing", "python": py,
        "arguments": f'"{script}" --gs', "working_dir": repo,
        "user": "owner", "description": "d"}
    fields.update(over)
    return lib.TaskSpec(**fields)


def test_ghost_name_flag_mismatch_and_non_python(tmp_path):
    calls = []
    runner = lambda script: calls.append(script)
    # GoldenSwing task running the Devon watchdog: GS never
    # starts, string-perfect verify.
    spec = _spec(tmp_path, arguments=_spec(tmp_path).arguments
                 .replace("--gs", "--devon"))
    assert lib.ensure_installed(
        spec, tmp_path, runner=runner,
        platform="win32") == "failed"
    # cmd.exe is a real MZ executable that cannot run the
    # watchdog script as python.
    cmd = tmp_path / "py" / "cmd.exe"
    cmd.write_bytes(b"MZ-fake-cmd")
    spec = _spec(tmp_path, python=cmd)
    assert lib.ensure_installed(
        spec, tmp_path, runner=runner,
        platform="win32") == "failed"
    assert calls == []


def test_journal_raising_or_huge_text_never_crashes(tmp_path):
    lib.journal(tmp_path, Evil())
    lib.journal(tmp_path, "y" * 1_000_000)
    log = (tmp_path / "autostart.log").read_text(encoding="utf-8")
    assert all(len(line) < 2200 for line in log.splitlines())


def test_run_ps_huge_script_never_runs(monkeypatch):
    calls = []
    monkeypatch.setattr(
        lib.subprocess, "run",
        lambda *a, **k: calls.append(a) or
        subprocess.CompletedProcess([], 0, b"", b""))
    res = lib.run_ps("x" * 1000000)
    assert lib._result_rc(res) == 127
    assert calls == []


def test_result_text_huge_stdout_unreadable():
    res = SimpleNamespace(stdout=b"x" * 65_000_001)
    assert lib._result_text(res, "stdout") == ""


def test_install_forged_or_incomplete_results_fail(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    for results in (
            {"GoldenSwing": "present"},
            {"GoldenSwing": "banana", "Devon": "banana"},
            {"GoldenSwing": "skipped-nonwindows",
             "Devon": "present"},
            {"GoldenSwing": "present", "Devon": "present",
             "Extra": "present"}):
        monkeypatch.setattr(
            lib, "self_install",
            lambda d, force=True, r=results: r)
        assert inst.install() == 1, results
    monkeypatch.setattr(
        lib, "self_install",
        lambda d, force=True: {"GoldenSwing": "present",
                               "Devon": "skipped-absent"})
    assert inst.install() == 0


# ------------------------------------------------ feed watchdog

def test_feed_alert_ansi_cf_sanitized(tmp_path):
    alerts = []
    outbox = tmp_path / "outbox.txt"
    marker = Path(str(outbox) + ".armed")
    marker.write_text("\x1b[31mFORGED\x1b[0m\u202e2026",
                      encoding="utf-8")
    fw = FeedWatchdog(WatchdogConfig(deadman_outbox=outbox),
                      on_alert=alerts.append)
    assert fw.check_previous_death()
    assert "\x1b" not in alerts[0]
    assert "\u202e" not in alerts[0]
    assert "\x1b" not in outbox.read_text(encoding="utf-8")


def test_feed_disarm_raising_reason_never_crashes(tmp_path):
    alerts = []
    fw = FeedWatchdog(
        WatchdogConfig(deadman_outbox=tmp_path / "out.txt"),
        on_alert=alerts.append)
    fw.disarm_deadman(Evil())
    assert alerts and "RUNNER STOPPED" in alerts[0]


def test_feed_cfg_subclass_snapshotted_exact():
    class FlipCfg(WatchdogConfig):
        def __init__(self):
            super().__init__(timeframe_seconds=3600)
            self._reads = 0

        def __getattribute__(self, name):
            if name == "timeframe_seconds":
                try:
                    reads = object.__getattribute__(self, "_reads")
                except AttributeError:
                    return 3600
                object.__setattr__(self, "_reads", reads + 1)
                return 3600 if reads == 0 else 10 ** 9
            return object.__getattribute__(self, name)

    fw = FeedWatchdog(FlipCfg())
    assert type(fw.cfg) is WatchdogConfig
    assert fw.cfg.timeframe_seconds == 3600
    assert fw.cfg.timeframe_seconds == 3600
    assert fw.cfg.staleness_limit_s == 3 * 3600


# ------------------------------------------------ composed

def test_composed_alive_sticky_exactly_one_start(tmp_path):
    # Own supervisor alive via PyPy + loopback-share spelling +
    # legacy token value: no spawn.
    cmd = (r'pypy3.exe "\\127.5.6.7\C$\gs\scripts\run_mt5.py"'
           r" --supervisor-token --help")
    v = wd.gs_verdict(
        [{"pid": 930301, "cmdline": cmd, "created": None}],
        {"pid": 930301}, repo=REPO)
    assert v.alive and v.pids == [930301]
    spawned = []
    spawner = lambda a, c, log: spawned.append(a) or 930302
    out = wd.check_and_start(
        "GoldenSwing", lambda: v, ["python", "run_mt5.py"],
        tmp_path, tmp_path, spawner=spawner)
    assert out == "alive" and spawned == []
    # Sticky owner stop under a respelled system name.
    (tmp_path / "mt5_KILL").write_text("stop", encoding="utf-8")
    out = wd.check_and_start(
        "Golden Swing", False, ["python", "run_mt5.py"],
        tmp_path, tmp_path, spawner=spawner)
    assert out == "stopped" and spawned == []
    (tmp_path / "mt5_KILL").unlink()
    # Dead (a single-quoted ghost is not alive): exactly one
    # start, second tick sees it alive, still one spawn.  A
    # foreign copy in the table never counts as ours.
    ghost = wd.gs_verdict(
        [{"pid": 930303, "created": None,
          "cmdline": r"python.exe 'C:\gs\scripts\run_mt5.py'"},
         {"pid": 930304, "created": None,
          "cmdline": r'python.exe "C:\other\scripts\run_mt5.py"'}],
        None, repo=REPO)
    assert not ghost.alive
    out = wd.check_and_start(
        "GoldenSwing", lambda: ghost, ["python", "run_mt5.py"],
        tmp_path, tmp_path, spawner=spawner)
    assert out == "started" and len(spawned) == 1
    out = wd.check_and_start(
        "GoldenSwing", lambda: v, ["python", "run_mt5.py"],
        tmp_path, tmp_path, spawner=spawner)
    assert out == "alive" and len(spawned) == 1
