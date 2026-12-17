"""Modes7 slice B audit: supervisor/autostart/windows degenerate.

Scratch only: fake PowerShell/process tables, tmp_path files,
hardlinks/symlinks inside tmp_path.  Never real processes/paths.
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
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd
import install_gs_autostart as inst

from goldenswing.execution import watchdog as fw


def _load():
    spec = importlib.util.spec_from_file_location(
        "run_mt5_modes7b", ROOT / "scripts" / "run_mt5.py")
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


# ------------------------------------------- argv abbreviation
def test_argv_abbreviation_never_dispatches(monkeypatch):
    # argparse prefix matching: --g started GoldenSwing, --un
    # UNINSTALLED autostart.  Only the exact flags dispatch.
    monkeypatch.setattr(wd, "check_and_start",
                        lambda *a, **k: "alive")
    for argv in (["--g"], ["--d"], ["--gsx"], ["--dev"]):
        with pytest.raises(SystemExit) as exc:
            wd.main(argv)
        assert exc.value.code != 0, argv
    assert wd.main(["--gs"]) == 0
    monkeypatch.setattr(inst, "status", lambda: 7)
    monkeypatch.setattr(inst, "uninstall", lambda: 8)
    monkeypatch.setattr(inst, "install", lambda: 9)
    for argv in (["--s"], ["--un"], ["--stat"], ["--uninstallx"]):
        with pytest.raises(SystemExit) as exc:
            inst.main(argv)
        assert exc.value.code != 0, argv
    assert inst.main(["--status"]) == 7
    assert inst.main([]) == 9
    # Recognition side: a run_mt5 row whose fate flag is an
    # abbreviation (--hel / --engine-chil) exits in argparse /
    # is the engine child shape -- never a live supervisor
    # blocking restart forever.
    for cmd in (r"python.exe C:\gs\scripts\run_mt5.py --hel",
                r"python.exe C:\gs\scripts\run_mt5.py --he",
                r"python.exe C:\gs\scripts\run_mt5.py --engine-chil",
                r"python.exe C:\gs\scripts\run_mt5.py --engine"):
        assert not wd.is_gs_cmdline(cmd), cmd
    # Guards: honest supervisor shapes stay alive.
    assert wd.is_gs_cmdline(r"python.exe C:\gs\scripts\run_mt5.py")
    assert wd.is_gs_cmdline(
        r"python.exe C:\gs\scripts\run_mt5.py --detach")
    assert wd.is_gs_cmdline(
        r"python3.13td.exe C:\gs\scripts\run_mt5.py")


# ------------------------------------------- ensure TOCTOU
def test_ensure_ghost_and_spec_toctou(tmp_path):
    # Python deleted DURING the query, query claims conforming:
    # present would bless a ghost task that can never run.
    sp = _spec(tmp_path / "a")
    py = sp.python

    def runner_delete(script):
        py.unlink(missing_ok=True)
        return _res(lib.expected_action_line(sp) + "\n")

    assert lib.ensure_installed(
        sp, tmp_path / "a", runner=runner_delete,
        platform="win32") == "failed"
    # Python deleted DURING register, verify claims conforming:
    # installed would bless the same ghost.
    sp = _spec(tmp_path / "b")
    calls = []

    def runner_register_delete(script):
        calls.append(script)
        if "Register" in script:
            sp.python.unlink(missing_ok=True)
        if len(calls) == 1:
            return _res("MISSING\n")
        return _res(lib.expected_action_line(sp) + "\n")

    assert lib.ensure_installed(
        sp, tmp_path / "b", runner=runner_register_delete,
        platform="win32") == "failed"
    # Spec mutated during the query (frozen bypass): the
    # snapshot taken at entry decides, not the flipped user --
    # a conforming task stays present, no blind re-register
    # under the mutated principal.
    sp = _spec(tmp_path / "c")
    orig = lib.TaskSpec(sp.name, sp.python, sp.arguments,
                        sp.working_dir, "owner", "d")
    calls = []

    def runner_mutate(script):
        calls.append(script)
        object.__setattr__(sp, "user", "mallory")
        return _res(lib.expected_action_line(orig) + "\n")

    assert lib.ensure_installed(
        sp, tmp_path / "c", runner=runner_mutate,
        platform="win32") == "present"
    assert len(calls) == 1
    # Oversized query output is unknown evidence, never drift
    # to register blind against.
    sp = _spec(tmp_path / "d")
    calls = []

    def runner_huge(script):
        calls.append(script)
        return _res("x" * 100_000 + "\n")

    assert lib.ensure_installed(
        sp, tmp_path / "d", runner=runner_huge,
        platform="win32") == "failed"
    assert len(calls) == 1
    # Guard: honest missing -> installed still works.
    sp = _spec(tmp_path / "e")
    seq = iter([_res("MISSING\n"), _res(),
                _res(lib.expected_action_line(sp) + "\n")])
    assert lib.ensure_installed(
        sp, tmp_path / "e", runner=lambda s: next(seq),
        platform="win32") == "installed"


# ------------------------------------------- start TOCTOU
def test_check_and_start_toctou(tmp_path, monkeypatch):
    spawned = []
    # argv mutated by the liveness callable: the snapshot
    # taken at entry is what spawns, never the flipped argv.
    jd = tmp_path / "a"
    jd.mkdir()
    argv = ["orig"]

    def alive_mutates():
        argv[0] = "evil"
        return wd.Verdict(False, "dead")

    assert wd.check_and_start(
        "Devon", alive_mutates, argv, tmp_path, jd,
        spawner=lambda a, c, l: spawned.append(list(a)) or 4242
    ) == "started"
    assert spawned == [["orig"]]
    # Kill switch appearing while backoff state saves: the
    # sticky stop is rechecked immediately before spawn.
    jd = tmp_path / "b"
    jd.mkdir()
    spawned.clear()
    real_save = wd._save_starts

    def save_then_kill(state, starts):
        (jd / "mt5_KILL").write_text("stop", encoding="utf-8")
        return real_save(state, starts)

    monkeypatch.setattr(wd, "_save_starts", save_then_kill)
    assert wd.check_and_start(
        "GoldenSwing", False, ["x"], tmp_path, jd,
        spawner=lambda a, c, l: spawned.append(a) or 4242
    ) == "stopped"
    assert spawned == []
    monkeypatch.undo()
    # A supervisor appearing between the dead verdict and the
    # spawn (manual start, no tick lock) is caught by the
    # pre-spawn recheck: exactly-one-start, no duplicate.
    jd = tmp_path / "c"
    jd.mkdir()
    calls = [0]

    def alive_flips():
        calls[0] += 1
        return wd.Verdict(calls[0] > 1, "flip")

    assert wd.check_and_start(
        "Devon", alive_flips, ["x"], tmp_path, jd,
        spawner=lambda a, c, l: spawned.append(a) or 4242
    ) == "alive"
    assert spawned == []
    # Guard: honest dead still starts exactly once.
    jd = tmp_path / "d"
    jd.mkdir()
    assert wd.check_and_start(
        "Devon", lambda: wd.Verdict(False, "dead"), ["x"],
        tmp_path, jd,
        spawner=lambda a, c, l: spawned.append(a) or 4242
    ) == "started"
    assert len(spawned) == 1


# ------------------------------------------- lying records
def test_lying_rc_cmdline_and_principal(tmp_path):
    # Scan result whose returncode flips 1 -> 0 between the
    # type check and the value check read a FAILED scan as a
    # dead table and would start a duplicate.
    class FlipRc:
        def __init__(self):
            self.n = 0
            self.stdout = json.dumps([{
                "ProcessId": os.getpid(),
                "CommandLine": "python wd.py",
                "CreationDate": None}])
            self.stderr = ""

        @property
        def returncode(self):
            self.n += 1
            return 1 if self.n == 1 else 0

    assert wd.scan_processes(runner=lambda s: FlipRc(),
                             platform="win32") is None
    # A row whose cmdline is a lying str subclass / non-string
    # is unreadable identity: unknown, never blank-and-dead.
    class EvilStr(str):
        pass

    repo = Path(r"C:\gs")
    for cmdline in (EvilStr(r"python.exe C:\gs\scripts\run_mt5.py"),
                    4242, b"python.exe run_mt5.py"):
        v = wd.gs_verdict(
            [{"pid": 4242, "cmdline": cmdline, "created": None}],
            None, repo=repo)
        assert not v.alive and "FAILED" in v.evidence, cmdline
    # CIM row with a non-string CommandLine poisons the scan
    # to unknown rather than manufacturing a dead row.
    payload = json.dumps([
        {"ProcessId": os.getpid(), "CommandLine": "python wd.py",
         "CreationDate": None},
        {"ProcessId": 4242, "CommandLine": 12345,
         "CreationDate": None}])
    assert wd.scan_processes(runner=lambda s: _res(payload),
                             platform="win32") is None
    # Principal subclass whose strip() claims another user:
    # stored-vs-claimed substitution must not register.
    class EvilUser(str):
        def strip(self, *a, **k):
            return "owner"

    assert lib._valid_task_user(EvilUser("mallory")) is None
    # Guard: honest rows/principal still read.
    v = wd.gs_verdict(
        [{"pid": 4242,
          "cmdline": r"python.exe C:\gs\scripts\run_mt5.py",
          "created": None}], None, repo=repo)
    assert v.alive and v.pids == [4242]
    assert lib._valid_task_user("DOMAIN\\owner") == "DOMAIN\\owner"


# ------------------------------------------- env key respellings
def test_opt_out_env_key_respellings():
    # A respelled key carrying the owner's stop is still the
    # stop (Windows env names are case-insensitive); reading
    # only the exact key invented ON.
    for env in ({"gs_autostart_self_install": "0"},
                {"GS_AUTOSTART_SELF_INSTALL ": "off"},
                {"Gs_Autostart_Self_Install": "never"},
                {"GS_AUTOSTART_SELF_INSTALL": "1",
                 "gs_autostart_self_install": "0"}):
        assert lib.opted_out(env) is True, env
    # Guards: exact/respelled enable still enables, absent
    # still defaults on.
    assert lib.opted_out({}) is False
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": "1"}) is False
    assert lib.opted_out(
        {"gs_autostart_self_install": "1"}) is False


# ------------------------------------------- trigger drift shapes
def test_trigger_order_delay_and_qualified_user(
        tmp_path, monkeypatch):
    sp = _spec(tmp_path)
    line = lib.expected_action_line(sp)
    expected = lib._normalize_action_line(line, sp)
    # Same triggers, stored in another order, durations in
    # equivalent spellings: healthy, not repair churn.
    reordered = line.replace(
        "MSFT_TaskBootTrigger:True::::PT1M:,"
        "MSFT_TaskLogonTrigger:True:::::,"
        "MSFT_TaskTimeTrigger:True::PT5M:::",
        "MSFT_TaskLogonTrigger:True:::::,"
        "MSFT_TaskTimeTrigger:True::PT300S::PT0S:,"
        "MSFT_TaskBootTrigger:True::::PT60S:PT0S")
    assert reordered != line
    assert lib._normalize_action_line(reordered, sp) == expected
    # RestartCount integer respelling is the same shape.
    assert lib._normalize_action_line(
        line.replace("|restartcount=3|", "|restartcount=03|"),
        sp) == expected
    # Principal stored computer-qualified for this box is the
    # same principal; another box/domain is drift.
    monkeypatch.setenv("COMPUTERNAME", "BOXPC")
    assert lib._normalize_action_line(
        line.replace("|user=owner|", "|user=BOXPC\\owner|"),
        sp) == expected
    assert lib._normalize_action_line(
        line.replace("|user=owner|", "|user=OTHER\\owner|"),
        sp) != expected
    # Guard: a genuinely drifted trigger (disabled logon)
    # stays drift after canonicalization.
    drifted = line.replace("MSFT_TaskLogonTrigger:True",
                           "MSFT_TaskLogonTrigger:False")
    assert lib._normalize_action_line(drifted, sp) != expected


# ------------------------------------------- hardlink read identity
@pytest.mark.skipif(os.name == "nt", reason="POSIX hardlink probe")
def test_hardlink_reads_never_identity_evidence(tmp_path):
    # A hardlinked heartbeat/pid record is its victim's other
    # name: fresh-looking content there is not this loop's
    # heartbeat or this supervisor's identity.
    victim = tmp_path / "victim"
    victim.write_text(datetime.now(timezone.utc).isoformat(),
                      encoding="utf-8")
    hb = tmp_path / "hb"
    os.link(victim, hb)
    assert fw.FeedWatchdog.heartbeat_age_s(hb) is None
    jd = tmp_path / "data"
    jd.mkdir()
    forged = tmp_path / "forged"
    forged.write_text('{"pid": 4242}', encoding="utf-8")
    os.link(forged, jd / "mt5_SUPERVISOR")
    assert wd.gs_pid_record(jd) is None
    # Guard: plain files still read.
    plain = tmp_path / "plain-hb"
    plain.write_text(datetime.now(timezone.utc).isoformat(),
                     encoding="utf-8")
    assert fw.FeedWatchdog.heartbeat_age_s(plain) is not None
    (jd / "mt5_SUPERVISOR").unlink()
    (jd / "mt5_SUPERVISOR").write_text('{"pid": 4242}',
                                      encoding="utf-8")
    assert wd.gs_pid_record(jd)["pid"] == 4242


# ------------------------------------------- symlinked ancestor mkdir
@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink probe")
def test_deadman_never_mkdir_through_symlinked_ancestor(tmp_path):
    victim = tmp_path / "victim"
    victim.mkdir()
    link = tmp_path / "link"
    link.symlink_to(victim)
    cfg = fw.WatchdogConfig(
        deadman_outbox=link / "sub" / "outbox.log")
    fw.FeedWatchdog(cfg).arm_deadman()
    assert list(victim.iterdir()) == []
    cfg = fw.WatchdogConfig(
        deadman_outbox=link / "sub2" / "outbox.log")
    fw.FeedWatchdog(cfg)._alert("hi")
    assert list(victim.iterdir()) == []
    # Guard: honest arm + alert still land.
    outbox = tmp_path / "real" / "outbox.log"
    w = fw.FeedWatchdog(fw.WatchdogConfig(deadman_outbox=outbox))
    w.arm_deadman()
    assert Path(str(outbox) + ".armed").exists()
    w._alert("hello")
    assert "hello" in outbox.read_text(encoding="utf-8")


# ------------------------------------------- feed watchdog degenerate
def test_feed_watchdog_lying_and_denormal_config(tmp_path):
    class EvilFloat(float):
        def __le__(self, other):
            return True

        def __lt__(self, other):
            return True

    # Lying float subclass smuggled a 1e308 staleness limit
    # past validation: the halt could never fire.
    cfg = fw.WatchdogConfig(staleness_bars=EvilFloat(1e308))
    assert cfg.staleness_bars == 3
    cfg = fw.WatchdogConfig(timeframe_seconds=EvilFloat(1e308))
    assert cfg.timeframe_seconds == 3600
    # Denormal config is junk, not a ~zero limit halting a
    # healthy feed forever.
    cfg = fw.WatchdogConfig(timeframe_seconds=5e-324,
                            staleness_bars=5e-324,
                            heartbeat_stale_s=5e-324)
    assert cfg.timeframe_seconds == 3600
    assert cfg.staleness_bars == 3
    assert cfg.heartbeat_stale_s == 300
    # Lying datetime subclass must not crash the loop it
    # watches; junk stamp is absent.
    class LyingDT(datetime):
        @property
        def tzinfo(self):
            raise RuntimeError("boom")

    w = fw.FeedWatchdog()
    w.note_bar(LyingDT.now(timezone.utc))
    assert w.last_bar_time is None
    assert w.check_staleness(LyingDT.now(timezone.utc)) is True
    # Mutated counters must not crash staleness checks.
    w.checks = "x"
    w.stale_trips = None
    w.last_bar_time = datetime.now(timezone.utc) \
        - timedelta(hours=10)
    assert w.check_staleness() is False
    assert w.stale_halted is True
    # Lying path subclass is absent, never its claimed path.
    class EvilPath(str):
        def __str__(self):
            return str(tmp_path / "evil-hb")

    assert fw._path_or_none(EvilPath("junk")) is None
    # Guard: honest config/bar still work.
    w = fw.FeedWatchdog(fw.WatchdogConfig(staleness_bars=2,
                                          timeframe_seconds=60))
    w.note_bar(datetime.now(timezone.utc))
    assert w.check_staleness() is True


# ------------------------------------------- composed rehearsal
def test_composed_exactly_one_start_sticky_and_clear(tmp_path):
    repo = Path(r"C:\gs")
    own = {"pid": 4242,
           "cmdline": r"python.exe C:\gs\scripts\run_mt5.py",
           "created": None}
    forged = [
        {"pid": 4243,
         "cmdline": r"python.exe C:\other\scripts\run_mt5.py",
         "created": None},
        {"pid": 4244,
         "cmdline": r"python.exe C:\gs\scripts\run_mt5.py --hel",
         "created": None},
        {"pid": 4245,
         "cmdline": r"python.exe C:\gs\scripts\run_mt5.py "
                    r"--engine-child",
         "created": None}]
    spawned = []

    def spawner(argv, cwd, log):
        spawned.append(argv)
        return 4246

    jd = tmp_path / "data"
    jd.mkdir()
    # Forged twins alone are not alive and cannot block the
    # one honest start; owner stop first: sticky.
    (jd / "mt5_KILL").write_text("stop", encoding="utf-8")
    assert wd.check_and_start(
        "GoldenSwing",
        lambda: wd.gs_verdict(forged, None, repo=repo),
        ["x"], tmp_path, jd, spawner=spawner) == "stopped"
    assert spawned == []
    (jd / "mt5_KILL").unlink()
    assert wd.check_and_start(
        "GoldenSwing",
        lambda: wd.gs_verdict(forged, None, repo=repo),
        ["x"], tmp_path, jd, spawner=spawner) == "started"
    assert len(spawned) == 1
    # Now the honest supervisor is up: no duplicate, ever.
    for _ in range(2):
        assert wd.check_and_start(
            "GoldenSwing",
            lambda: wd.gs_verdict([own] + forged, None,
                                  repo=repo),
            ["x"], tmp_path, jd, spawner=spawner) == "alive"
    assert len(spawned) == 1
    # Supervisor clear: older own supervisor + its engine are
    # cleared exactly once; self and the foreign twin survive
    # (a forged twin cannot clear us or be cleared as ours).
    now = datetime.now(timezone.utc)

    def row(pid, cmd, age_s, parent=1):
        return {"ProcessId": pid, "CommandLine": cmd,
                "CreationDate": (now - timedelta(
                    seconds=age_s)).isoformat(),
                "SessionId": 1, "ParentProcessId": parent}

    rows = {
        os.getpid(): row(os.getpid(), f"python.exe {SCRIPT}", 60),
        4242: row(4242, f"python.exe {SCRIPT}", 3600),
        4245: row(4245, f"python.exe {SCRIPT} --engine-child",
                  3540, parent=4242),
        4243: row(4243, "python.exe /other/scripts/run_mt5.py",
                  7200),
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
        return _res(json.dumps(list(rows.values())))

    mod._startup_clear(tmp_path, tmp_path / "j.jsonl", run,
                       lambda t: None, sleep_fn=lambda s: None)
    assert sorted(killed) == [4242, 4245]
    assert os.getpid() in rows and 4243 in rows
    _ = time.time()  # keep import honest
