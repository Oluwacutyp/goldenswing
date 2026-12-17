"""win8b audit: watchdog degenerate shapes beyond rounds 4-7.

Fail-closed: a ghost counted alive blocks restart forever, a
live supervisor counted dead starts a duplicate, a poisoned
backoff record hammers a broken install, a forged heartbeat
reads fresh over a dead loop.  Scratch only: fake process
tables, tmp_path files, recording spawners; the one real spawn
is a python -c env print into a tmp log.
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_watchdog as wd

from goldenswing.execution.watchdog import FeedWatchdog

REPO = Path(r"C:\gs")
GS_CMD = r"python C:\gs\scripts\run_mt5.py --detach"
DEVON_CMD = "python -m nomorals"


def _row(pid, cmdline, created=None):
    return {"pid": pid, "cmdline": cmdline, "created": created}


# ------------------------------------------------ fate-arg respellings
@pytest.mark.parametrize("arg", [
    "--help=x", "--hel", "-h=x", "--version", "--vers", "-V",
    "-engine-child", "--engine-child=x", "--engine-chil",
])
def test_gs_fate_arg_respellings_not_alive(arg):
    # argparse exits on every one of these (help/version print,
    # the rest error): counting the ghost alive blocked restart
    # of a dead supervisor forever.
    assert not wd.is_gs_cmdline(
        rf"python C:\gs\scripts\run_mt5.py {arg}"), arg


@pytest.mark.parametrize("arg", [
    "--help=x", "--hel", "-h=x", "--version", "--vers", "-V",
])
def test_devon_fate_arg_respellings_not_alive(arg):
    assert not wd.is_devon_cmdline(f"python -m nomorals {arg}"), arg
    assert not wd.is_devon_cmdline(f"nomorals.exe {arg}"), arg


def test_honest_args_still_alive():
    assert wd.is_gs_cmdline(GS_CMD)
    assert wd.is_gs_cmdline(
        r"python C:\gs\scripts\run_mt5.py --detach "
        r"--no-allow-live")
    assert wd.is_devon_cmdline(DEVON_CMD)
    assert wd.is_devon_cmdline("python -m nomorals --verbose")


# ------------------------------------------------ lying process rows
def test_duplicate_pid_conflicting_identity_unknown():
    conflict = [_row(920104, GS_CMD), _row(920104, "notepad.exe")]
    v = wd.gs_verdict(conflict, None, repo=REPO)
    assert not v.alive and v.pids == []
    # Unknown, not dead: a dead verdict spawns a duplicate
    # beside whichever identity was real.
    assert v.evidence.startswith("scan FAILED"), v.evidence


def test_duplicate_pid_conflicting_created_unknown():
    rows = [_row(920105, GS_CMD, "2026-12-17T00:00:00+00:00"),
            _row(920105, GS_CMD, "2020-01-01T00:00:00+00:00")]
    v = wd.gs_verdict(rows, None, repo=REPO)
    assert not v.alive
    assert v.evidence.startswith("scan FAILED"), v.evidence


def test_duplicate_pid_identical_rows_alive_once():
    v = wd.gs_verdict([_row(920106, GS_CMD)] * 2, None, repo=REPO)
    assert v.alive and v.pids == [920106]


# ------------------------------------------------ pid record respellings
def test_pid_record_respelled_duplicate_keys_refused(tmp_path):
    (tmp_path / "mt5_SUPERVISOR").write_text(
        '{"pid": 920107, "PID": 920108}')
    assert wd.gs_pid_record(tmp_path) is None
    assert wd._clean_pid_file({"pid": 920107, "Pid": 920108}) is None
    (tmp_path / "mt5_SUPERVISOR").write_text(
        '{"pid": 920107, "started_at": "2026-12-17T00:00:00Z"}')
    assert wd.gs_pid_record(tmp_path)["pid"] == 920107


# ------------------------------------------------ sticky name respellings
@pytest.mark.parametrize("name", [
    "GoldenSwing", "Golden Swing", "Golden-Swing!",
    "golden_swing", "Golden\u0301Swing", "GOLDENSWING",
])
def test_kill_switch_honored_for_name_respellings(tmp_path, name):
    # The sticky owner stop must hold under every respelling
    # of the system name, combining marks included: a variant
    # tick resurrecting the supervisor is churn against the
    # owner's stop.
    (tmp_path / "mt5_KILL").write_text("stop")
    spawns = []
    result = wd.check_and_start(
        name, False, ["python", "x.py"], tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242)
    assert result == "stopped", name
    assert spawns == []


# ------------------------------------------------ crash-loop backoff dress
def test_backoff_counts_decimal_fraction_set_generator():
    now = time.time()
    assert wd.backoff_wait_s([Decimal(str(now))] * 10, now) > 0
    assert wd.backoff_wait_s([Fraction(int(now))] * 10, now) > 0
    assert wd.backoff_wait_s({now - i for i in range(10)}, now) > 0
    assert wd.backoff_wait_s((now for _ in range(10)), now) > 0
    assert wd.backoff_wait_s([now] * 10, Decimal(str(now))) > 0
    # Honest shapes unchanged.
    assert wd.backoff_wait_s([now - 7200] * 10, now) == 0.0
    assert wd.backoff_wait_s([], now) == 0.0


def test_backoff_lying_iterable_fails_closed():
    def evil():
        yield time.time()
        raise RuntimeError("boom")

    assert wd.backoff_wait_s(evil(), time.time()) > 0


@pytest.mark.parametrize("content", [
    "garbage", '{"a": 1}', "", "[1,2", "x" * 100000,
])
def test_unreadable_starts_state_refuses_spawn(tmp_path, content):
    # A present-but-unreadable crash-loop record read as []
    # and reset backoff: padding/corrupting one file hammered
    # a broken install every tick.  Fail closed, journaled.
    (tmp_path / "autostart_goldenswing_starts.json").write_text(
        content)
    spawns = []
    result = wd.check_and_start(
        "GoldenSwing", False, ["python", "x.py"],
        tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242)
    assert result == "unknown"
    assert spawns == []


def test_missing_and_valid_starts_state_still_start(tmp_path):
    spawns = []
    result = wd.check_and_start(
        "GoldenSwing", False, ["python", "x.py"],
        tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242)
    assert result == "started" and len(spawns) == 1


# ------------------------------------------------ spawn env injection
def test_spawn_env_never_arms_live(tmp_path, monkeypatch):
    # GS_MT5_ALLOW_LIVE=1 in the watchdog's own environment
    # rode into the spawned supervisor: autostart is demo-only
    # whatever the task environment claims.
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    log = tmp_path / "spawn.log"
    wd.spawn_detached(
        [sys.executable, "-c",
         ("import os; print(os.environ.get("
          "'GS_MT5_ALLOW_LIVE'))")],
        tmp_path, log)
    deadline = time.time() + 10
    text = ""
    while time.time() < deadline:
        if log.exists():
            text = log.read_text(encoding="utf-8",
                                 errors="replace").strip()
            if text:
                break
        time.sleep(0.05)
    assert text == "None", text


# ------------------------------------------------ heartbeat forgery
def test_heartbeat_fresh_content_old_mtime_is_stale(tmp_path):
    # Content copied/forged fresh over a dead loop's file read
    # fresh forever.  beat() writes content and mtime together;
    # age is the OLDER of the two evidences.
    hb = tmp_path / "hb.txt"
    hb.write_text(datetime.now(timezone.utc).isoformat())
    old = time.time() - 86400
    os.utime(hb, (old, old))
    age = FeedWatchdog.heartbeat_age_s(hb)
    assert age is not None and age > 3600


def test_heartbeat_future_mtime_unknown(tmp_path):
    hb = tmp_path / "hb.txt"
    hb.write_text(datetime.now(timezone.utc).isoformat())
    future = time.time() + 86400
    os.utime(hb, (future, future))
    assert FeedWatchdog.heartbeat_age_s(hb) is None


def test_heartbeat_honest_beat_fresh(tmp_path):
    from goldenswing.execution.watchdog import WatchdogConfig
    cfg = WatchdogConfig(heartbeat_path=tmp_path / "hb.txt")
    FeedWatchdog(cfg).beat()
    age = FeedWatchdog.heartbeat_age_s(tmp_path / "hb.txt")
    assert age is not None and age < 60


# ------------------------------------------------ feed watchdog junk state
@pytest.mark.parametrize("junk", ["junk", 12345, 1.5, object()])
def test_junk_last_bar_time_halts_entries(junk):
    # A mutated/corrupted baseline read as "no baseline" and
    # entries stayed allowed on a dead feed forever.
    alerts = []
    watch = FeedWatchdog(on_alert=alerts.append)
    watch.note_bar(datetime.now(timezone.utc)
                   - timedelta(hours=1))
    watch.last_bar_time = junk
    assert watch.check_staleness() is False
    assert watch.entries_allowed is False
    assert alerts


def test_honest_fresh_bar_allows_entries():
    watch = FeedWatchdog()
    watch.note_bar(datetime.now(timezone.utc))
    assert watch.check_staleness() is True


# ------------------------------------------------ composed rehearsal
def test_composed_alive_stopped_dead_unknown_backoff(tmp_path):
    spawns = []

    def spawner(argv, cwd, log):
        spawns.append(list(argv))
        return 4242

    argv = ["python", "run_mt5.py", "--detach", "--no-allow-live"]
    # alive -> no spawn
    result = wd.check_and_start(
        "GoldenSwing",
        lambda: wd.gs_verdict([_row(920201, GS_CMD)], None,
                              repo=REPO),
        argv, tmp_path, tmp_path, spawner=spawner)
    assert result == "alive" and spawns == []
    # unknown (scan failed) -> no duplicate
    result = wd.check_and_start(
        "GoldenSwing", lambda: wd.gs_verdict(None, None),
        argv, tmp_path, tmp_path, spawner=spawner)
    assert result == "unknown" and spawns == []
    # sticky owner stop -> no spawn
    (tmp_path / "mt5_KILL").write_text("stop")
    result = wd.check_and_start(
        "GoldenSwing", False, argv, tmp_path, tmp_path,
        spawner=spawner)
    assert result == "stopped" and spawns == []
    (tmp_path / "mt5_KILL").unlink()
    # dead -> exactly one spawn
    result = wd.check_and_start(
        "GoldenSwing", False, argv, tmp_path, tmp_path,
        spawner=spawner)
    assert result == "started" and len(spawns) == 1
    # crash loop -> backoff honored, no further spawn
    state = tmp_path / "autostart_goldenswing_starts.json"
    now = time.time()
    state.write_text(json.dumps([now - 5] * 10))
    result = wd.check_and_start(
        "GoldenSwing", False, argv, tmp_path, tmp_path,
        spawner=spawner)
    assert result == "backoff" and len(spawns) == 1
