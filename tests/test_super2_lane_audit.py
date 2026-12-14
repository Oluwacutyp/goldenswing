"""Supervisor/autostart audit (2026-12-13): quoted-space paths,
--detach retention, tick-lock stale-break race, POSIX empty
scan, task drift query, kill-switch stickiness vs watchdog."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd
import run_mt5


def _proc(pid, cmdline):
    return {"pid": pid, "cmdline": cmdline, "created": None}


def test_foreign_copy_quoted_space_path(tmp_path):
    repo = tmp_path / "golden swing"
    own = (f'"{repo}\\.venv\\Scripts\\python.exe" '
           f'"{repo}\\scripts\\run_mt5.py"')
    # Windows spellings on any box: build with backslashes.
    own_cmd = ('"C:\\golden swing\\.venv\\Scripts\\python.exe" '
               '"C:\\golden swing\\scripts\\run_mt5.py"')
    foreign_cmd = ('"C:\\other copy\\python.exe" '
                   '"C:\\other copy\\scripts\\run_mt5.py"')
    assert not wd._gs_foreign_copy(own_cmd, Path(r"C:\golden swing"))
    assert wd._gs_foreign_copy(foreign_cmd,
                                Path(r"C:\golden swing"))
    v = wd.gs_verdict([_proc(4242, foreign_cmd)], None,
                      repo=Path(r"C:\golden swing"))
    assert not v.alive and "different copy" in v.evidence
    assert own  # tmp shape documented, unused on POSIX


def test_field_clear_script_token_quoted_space():
    cmd = r'"C:\golden swing\python.exe" "C:\golden swing\scripts\run_mt5.py" --engine-child'
    assert run_mt5._script_path_from_cmdline(cmd) == \
        r"C:\golden swing\scripts\run_mt5.py"


def test_detach_flag_never_reaches_engine(monkeypatch, tmp_path):
    # GS_MT5_DETACHED leaked into the session + --detach passed:
    # supervisor must strip it, not hand it to the engine child
    # argparse (rapid death loop to give-up).
    monkeypatch.setenv("GS_MT5_DETACHED", "1")
    seen = {}
    monkeypatch.setattr(run_mt5, "_self_install_autostart",
                        lambda jd: None)
    def fake_supervise(argv):
        seen["argv"] = list(argv)
        return 0

    monkeypatch.setattr(run_mt5, "_supervise", fake_supervise)
    assert run_mt5.main(["--detach", "--symbol", "XAUUSDm"]) == 0
    assert "--detach" not in seen["argv"]


def test_tick_lock_stale_break_race(tmp_path, monkeypatch):
    # Two ticks break the same stale lock: only one may hold.
    # Simulate the interleaving: tick B unlinks after tick A
    # recreated. The rename-break must make B lose.
    journal = tmp_path / "data"
    journal.mkdir()
    lock = journal / "autostart_goldenswing.lock"
    lock.write_text("1 0 old", encoding="utf-8")
    old = time.time() - wd.LOCK_STALE_S - 60
    os.utime(lock, (old, old))
    real_unlink = Path.unlink
    state = {"raced": False}

    def racing_unlink(self, missing_ok=False):
        # Competitor broke the stale lock and recreated fresh
        # BEFORE our unlink runs: our unlink deletes THEIRS.
        if self == lock and not state["raced"]:
            state["raced"] = True
            lock.write_text("999999 fresh competitor",
                            encoding="utf-8")
            return real_unlink(self, missing_ok=missing_ok)
        return real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", racing_unlink)
    real_rename = os.rename

    def racing_rename(src, dst):
        if Path(src) == lock and not state["raced"]:
            state["raced"] = True
            lock.write_text("999999 fresh competitor",
                            encoding="utf-8")
        return real_rename(src, dst)

    monkeypatch.setattr(os, "rename", racing_rename)
    with wd.tick_lock(journal, "GoldenSwing") as held:
        assert held is False
    # Competitor lock untouched.
    assert lock.read_text(encoding="utf-8") == \
        "999999 fresh competitor"


def test_posix_empty_scan_is_unknown(monkeypatch, tmp_path):
    empty = tmp_path / "proc"
    empty.mkdir()
    real_path = wd.Path

    def fake_path(p="."):
        return empty if str(p) == "/proc" else real_path(p)

    monkeypatch.setattr(wd, "Path", fake_path)
    assert wd.scan_processes(platform="linux") is None


def test_task_drift_query_covers_working_dir_and_repetition():
    spec = lib.gs_spec(repo=Path("/tmp/gsx"))
    q = lib.query_ps(spec)
    expected = lib.expected_action_line(spec)
    assert "WorkingDirectory" in q
    assert "Repetition" in q
    assert str(spec.working_dir) in expected
    assert "PT5M" in expected or "repetition=5" in expected


def test_watchdog_respects_kill_switch(tmp_path):
    journal = tmp_path / "data"
    journal.mkdir()
    (journal / "mt5_KILL").write_text("owner stop",
                                      encoding="utf-8")
    spawned = []
    result = wd.check_and_start(
        "GoldenSwing", False, ["python", "run_mt5.py"],
        tmp_path, journal,
        spawner=lambda *a: spawned.append(a) or 123)
    assert result == "stopped"
    assert spawned == []
    log = (journal / "autostart.log").read_text(encoding="utf-8")
    assert "kill switch" in log.lower()
