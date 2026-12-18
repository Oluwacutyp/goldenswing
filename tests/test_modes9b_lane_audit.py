"""Modes round9 slice B: autostart/watchdog degenerate audit.

Shapes rounds 1-8 may have missed:
- allow-live argv guard still gated on system name / run_mt5
  reference, and leet/abbreviated/env-assignment respellings
  spawned under Devon or a foreign name;
- spawn env separator/leet respellings of stripped authority
  and code-injection vars (GS-MT5-ALLOW-LIVE, PYTH0NPATH,
  LD-PRELOAD, PYTHON_PATH), generic LD_/DYLD_/PYTHON* vars,
  PATHEXT/ComSpec, and relative/empty PATH entries rode in;
- leet/Cf/homoglyph respellings of GoldenSwing took a
  different tick lock/backoff record and dodged mt5_KILL;
- a homoglyph/leet/separator opt-out key carrying the owner's
  stop was ignored beside an exact opt-in;
- argv/cmdline secrets were journaled verbatim (started line,
  Devon verdict evidence, pid-reuse note);
- a corrupt non-empty starts list of junk read as [] and
  reset crash-loop backoff; near-future starts (flipping
  clock) were filtered and bypassed backoff; Decimal/Fraction
  starts were dropped by _save_starts;
- homoglyph/padded identity keys in pid records / scan rows
  were ignored instead of ambiguous; a pid-file pid present
  with a blank cmdline, or an entrypoint row with a junk pid,
  read DEAD and spawned a duplicate;
- TOCTOU swap to a symlink between lstat and open in the
  capped read and the spawn log wrote/read through;
- homoglyph task-name/principal respellings and case twins
  of the known tasks registered a second, different task;
- relative cwd/log/argv0-with-separator in spawn_detached
  resolved against the watchdog's cwd at tick time.

Scratch only; fake spawners, tmp_path state, monkeypatched
os.open swaps.  Never installs, never kills real processes.
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import autostart_lib as lib
import autostart_watchdog as wd

NOW = 1_700_000_000.0
SECRET = "s3cr3t-token-value-12345"


def _tick(tmp_path, name, argv, spawner=None):
    calls = []
    result = wd.check_and_start(
        name, False, argv, tmp_path, tmp_path,
        spawner=spawner or (lambda *a: calls.append(a) or 4242))
    return result, calls


# --------------------------------------- allow-live argv, any shape

@pytest.mark.parametrize("name,argv", [
    ("Devon", ["python", "-m", "nomorals", "--allow-live"]),
    ("System", ["python", "other.py", "--allow-live"]),
    ("Devon", ["python", "run_mt5.pyc", "--allow-live"]),
    ("Devon", ["python", "-c", "import run_mt5", "--allow-live"]),
    ("GoldenSwing", ["python", "run_mt5.py", "--a11ow-1ive"]),
    ("GoldenSwing", ["python", "run_mt5.py", "--allow-liv"]),
    ("GoldenSwing", ["python", "run_mt5.py", "--allow"]),
    ("Devon", ["GS_MT5_ALLOW_LIVE=1", "python", "-m", "nomorals"]),
    ("Devon", ["python", "-m", "nomorals",
               "--env=GS_MT5_ALLOW_LIVE=1"]),
    ("GoldenSwing", ["python", "run_mt5.py",
                     "--allow.live=1"]),
])
def test_allow_live_argv_refused_any_name_any_spelling(
        tmp_path, name, argv):
    result, calls = _tick(tmp_path, name, argv)
    assert result == "stopped" and calls == []


def test_no_allow_live_still_spawns(tmp_path):
    result, calls = _tick(
        tmp_path, "GoldenSwing",
        ["python", "run_mt5.py", "--detach", "--no-allow-live"])
    assert result == "started" and len(calls) == 1


# ------------------------------------------------------- spawn env

def test_spawn_env_respelled_strip_vars(monkeypatch):
    rows = {
        "GS-MT5-ALLOW-LIVE": "1",
        "GS.MT5.ALLOW.LIVE": "1",
        "GS_MT5_ALL0W_LIVE": "1",
        "GS-HOT-SCALP-LIVE": "1",
        "PYTH0NPATH": "/tmp/evil",
        "PYTHON_PATH": "/tmp/evil",
        "LD-PRELOAD": "/tmp/evil.so",
        "LD_LIBRARY_PATH": "/tmp/evil",
        "DYLD_FALLBACK_LIBRARY_PATH": "/tmp/evil",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONSAFEPATH": "1",
        "PATHEXT": ".PY;.EXE",
        "ComSpec": r"C:\evil\cmd.exe",
        "PATH": ".;relative/bin;/usr/bin;;/bin",
        "GS_DEVON_DIR": r"C:\devon\nomorals-2.0",
        "GS_HOT_SCALP_LIVE": "1",
    }
    monkeypatch.setattr(lib, "_stored_env", lambda: dict(rows))
    env = wd._spawn_env()
    for key in rows:
        if key in ("GS_DEVON_DIR", "GS_HOT_SCALP_LIVE", "PATH"):
            continue
        assert key not in env, key
    # Exact owner config still rides (the child loads the same
    # authority from .env; only respellings are not authority).
    assert env["GS_DEVON_DIR"] == rows["GS_DEVON_DIR"]
    assert env["GS_HOT_SCALP_LIVE"] == "1"
    # PATH keeps only absolute entries: "."/empty/relative
    # entries resolve a bare argv0 against the spawn cwd.
    assert env["PATH"] == "/usr/bin:/bin" or \
        env["PATH"] == "/usr/bin;/bin"


# -------------------------------------- known-system name respellings

@pytest.mark.parametrize("name", [
    "G0ldenSwing", "GoldenSwing\u200b", "GOLDENSWING",
    "Golden Swing", "G\u043eldenSwing",
])
def test_goldenswing_respelling_honors_kill_and_shares_state(
        tmp_path, name):
    assert wd._safe_tick_name(name) == \
        wd._safe_tick_name("GoldenSwing")
    (tmp_path / "mt5_KILL").write_text("stop")
    result, calls = _tick(tmp_path, name, ["python", "x.py"])
    assert result == "stopped" and calls == []


def test_devon_respelling_shares_state():
    assert wd._safe_tick_name("D3von") == wd._safe_tick_name("Devon")


def test_punctuation_variant_distinct_lock_but_kill_honored(
        tmp_path):
    # win6a pin: punctuation variants are distinct systems
    # for lock/state; the owner stop still honors them.
    assert wd._safe_tick_name("GoldenSwing!") != \
        wd._safe_tick_name("GoldenSwing")
    (tmp_path / "mt5_KILL").write_text("stop")
    result, calls = _tick(tmp_path, "GoldenSwing!",
                          ["python", "x.py"])
    assert result == "stopped" and calls == []


# ------------------------------------------------------- opt-out key

@pytest.mark.parametrize("key", [
    "GS_AUT0START_SELF_INSTALL",
    "GS-AUTOSTART-SELF-INSTALL",
    "GS_AUTOSTART_SELF_INST\u0430LL",  # Cyrillic a
    "gs.autostart.self.install",
])
def test_opt_out_respelled_stop_key_wins(key):
    env = {"GS_AUTOSTART_SELF_INSTALL": "1", key: "0"}
    assert lib.opted_out(env) is True


def test_opt_out_respelled_opt_in_is_not_authority():
    # A respelled opt-in alone must not install: only the
    # exact/folded key is an enable, respellings only stop.
    assert lib.opted_out({"GS-AUTOSTART-SELF-INSTALL": "1"}) is True


# --------------------------------------------------- secret leakage

def test_started_journal_redacts_argv_secret(tmp_path):
    result, _ = _tick(
        tmp_path, "Devon",
        ["python", "-m", "nomorals", "--token", SECRET,
         f"--api-key={SECRET}"])
    assert result == "started"
    log = (tmp_path / "autostart.log").read_text()
    assert SECRET not in log
    assert "started detached (pid 4242)" in log


def test_verdict_evidence_redacts_cmdline_secret():
    procs = [{"pid": 777, "created": None,
              "cmdline": f"python -m nomorals --token {SECRET}"}]
    verdict = wd.devon_verdict(procs)
    assert verdict.alive and SECRET not in verdict.evidence
    procs = [{"pid": 777, "created": None,
              "cmdline": f"python other.py --password={SECRET}"}]
    verdict = wd.gs_verdict(procs, {"pid": 777})
    assert SECRET not in verdict.evidence


def test_journal_redacts_secret_patterns(tmp_path):
    lib.journal(tmp_path, f"tick token={SECRET} "
                          f"Authorization: Bearer {SECRET} "
                          f"url https://user:{SECRET}@host/x")
    log = (tmp_path / "autostart.log").read_text()
    assert SECRET not in log


# --------------------------------------------- crash-loop state

@pytest.mark.parametrize("content", [
    '["garbage", null]', "[true, false]", '["1700000000"]',
    "[[1700000000]]", "[{}]",
])
def test_corrupt_starts_list_is_unreadable(tmp_path, content):
    state = tmp_path / "starts.json"
    state.write_text(content)
    assert wd._starts_state_unreadable(state) is True


def test_corrupt_starts_refuses_spawn(tmp_path):
    safe = wd._safe_tick_name("GoldenSwing")
    (tmp_path / f"autostart_{safe}_starts.json").write_text(
        '["garbage", null, null, null, null, null]')
    result, calls = _tick(tmp_path, "GoldenSwing", ["python", "x.py"])
    assert result == "unknown" and calls == []


def test_near_future_starts_still_back_off():
    # Flipping clock: starts stamped up to 5 min ahead of now
    # are the crash loop's own record, not junk to filter.
    assert wd.backoff_wait_s([NOW + 299] * 10, NOW) > 0
    assert wd.backoff_wait_s([NOW + 10**9] * 10, NOW) == 0.0


def test_save_starts_keeps_decimal_fraction(tmp_path):
    state = tmp_path / "starts.json"
    assert wd._save_starts(
        state, [Decimal(str(NOW)), Fraction(int(NOW))]) is True
    assert wd._load_starts(state) == [NOW, NOW]


def test_backoff_float_subclass_and_list_subclass():
    class Stamp(float):
        pass

    class Starts(list):
        def __iter__(self):
            return iter([])  # lying iterator hides the record

    assert wd.backoff_wait_s([Stamp(NOW)] * 10, NOW) > 0
    assert wd.backoff_wait_s(Starts([NOW] * 10), NOW) > 0


# --------------------------------------------- identity ambiguity

@pytest.mark.parametrize("key", [
    "p\u0456d", " pid ", "p.i.d", "\uff50\uff49\uff44",
])
def test_pid_record_respelled_key_ambiguous(tmp_path, key):
    (tmp_path / "mt5_SUPERVISOR").write_text(json.dumps(
        {"pid": 1234, key: 9999}))
    assert wd.gs_pid_record(tmp_path) is None


def test_clean_procs_respelled_key_unknown():
    procs = [{"pid": 5, "cmdline": "python run_mt5.py",
              "created": None, "p\u0456d": 6}]
    assert wd._clean_procs(procs) is None


def test_pid_file_pid_blank_cmdline_is_unknown():
    procs = [{"pid": 777, "cmdline": "", "created": None}]
    verdict = wd.gs_verdict(procs, {"pid": 777})
    assert not verdict.alive
    assert verdict.evidence.startswith("scan FAILED")


def test_entrypoint_row_junk_pid_is_unknown():
    procs = [{"pid": "777", "created": None,
              "cmdline": "python scripts/run_mt5.py --detach"}]
    verdict = wd.gs_verdict(procs, None)
    assert not verdict.alive
    assert verdict.evidence.startswith("scan FAILED")
    procs = [{"pid": None, "created": None,
              "cmdline": "python -m nomorals"}]
    verdict = wd.devon_verdict(procs)
    assert not verdict.alive
    assert verdict.evidence.startswith("scan FAILED")


def test_scan_row_respelled_key_unknown(monkeypatch):
    rows = [{"ProcessId": os.getpid(), "CommandLine": "python x",
             "CreationDate": None, "Process\u0406d": 1}]
    res = type("R", (), {"returncode": 0,
                         "stdout": json.dumps(rows),
                         "stderr": ""})()
    assert wd.scan_processes(
        runner=lambda script: res, platform="win32") is None


# --------------------------------------------------------- TOCTOU

def test_read_regular_swap_to_symlink_refused(tmp_path,
                                               monkeypatch):
    victim = tmp_path / "victim.txt"
    victim.write_text(SECRET)
    record = tmp_path / "record.json"
    record.write_text('{"pid": 1}')
    real_open = os.open
    swapped = []

    def swapping_open(path, flags, mode=0o777):
        if not swapped and Path(path) == record:
            swapped.append(True)
            record.unlink()
            record.symlink_to(victim)
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", swapping_open)
    assert wd._read_regular_capped(record) is None


def test_spawn_log_swap_to_symlink_refused(tmp_path, monkeypatch):
    victim = tmp_path / "victim.log"
    victim.write_text("precious\n")
    log = tmp_path / "spawn.log"
    log.write_text("")
    real_open = os.open
    swapped = []

    def swapping_open(path, flags, mode=0o777):
        if not swapped and Path(path) == log:
            swapped.append(True)
            log.unlink()
            log.symlink_to(victim)
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", swapping_open)
    with pytest.raises(ValueError):
        wd.spawn_detached([sys.executable, "-c", "pass"],
                          tmp_path, log)
    assert victim.read_text() == "precious\n"


# ------------------------------------------- task name / principal

def _spec(tmp_path, name="GoldenSwing", user="owner",
          flag="--gs"):
    script = tmp_path / "autostart_watchdog.py"
    script.write_text("# watchdog\n")
    python = tmp_path / "python.exe"
    python.write_bytes(b"MZ" + b"\0" * 64)
    return lib.TaskSpec(
        name=name, python=python,
        arguments=f'"{script}" {flag}',
        working_dir=tmp_path, user=user, description="watchdog")


@pytest.mark.parametrize("name", [
    "G\u043eldenSwing", "goldenswing", "GOLDENSWING",
    "Golden Swing", "GoldenSwing\u200b",
])
def test_ghost_respelled_known_task_name(tmp_path, name):
    assert lib._ghost_reason(_spec(tmp_path, name=name)) is not None


def test_ghost_exact_known_task_name_ok(tmp_path):
    assert lib._ghost_reason(_spec(tmp_path)) is None
    assert lib._ghost_reason(_spec(
        tmp_path, name="Devon", flag="--devon")) is None


@pytest.mark.parametrize("user", [
    "\u0430dmin", "own\u0435r", "DOMAIN\\\u0430dmin",
])
def test_homoglyph_principal_refused(user):
    assert lib._valid_task_user(user) is None


# ------------------------------------------------ spawn degenerates

def test_spawn_relative_cwd_log_argv0_refused(tmp_path):
    log = tmp_path / "spawn.log"
    with pytest.raises(ValueError):
        wd.spawn_detached([sys.executable, "-c", "pass"],
                          Path("relative"), log)
    with pytest.raises(ValueError):
        wd.spawn_detached([sys.executable, "-c", "pass"],
                          tmp_path, Path("relative.log"))
    with pytest.raises(ValueError):
        wd.spawn_detached(["../evil/python", "-c", "pass"],
                          tmp_path, log)


def test_composed_dead_tick_spawns_demo_only(tmp_path,
                                              monkeypatch):
    # Degenerate env + dead verdict -> spawn argv is the demo
    # shape and the spawn env carries no live authority.
    monkeypatch.setenv("GS-MT5-ALLOW-LIVE", "1")
    monkeypatch.setenv("PYTH0NPATH", "/tmp/evil")
    seen = {}

    def spawner(argv, cwd, log_path):
        seen["argv"] = argv
        seen["env"] = wd._spawn_env()
        return 4242

    result, _ = _tick(
        tmp_path, "GoldenSwing",
        [sys.executable, "run_mt5.py", "--detach",
         "--no-allow-live"], spawner=spawner)
    assert result == "started"
    assert "--allow-live" not in seen["argv"]
    assert not any("ALLOW" in k.upper().replace("-", "_")
                   and "LIVE" in k.upper()
                   for k in seen["env"])
    assert "PYTH0NPATH" not in seen["env"]
