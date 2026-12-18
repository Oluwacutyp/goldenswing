"""Modes round9 slice A audit: supervisor / run_mt5 fate+argv+
singleton degenerate inputs, fail-closed.

Headline shapes (rounds 1-8 may have missed):
- Ghost rows: a run_mt5.py cmdline whose argv main() would
  reject at the console (unknown/duplicate/missing-value/
  invalid-numeric/positional/boolean=value) was still
  classified a live supervisor/engine row — the startup clear
  chased a process that had already exited and could banner
  a LIVE TWIN.  Fate must mirror main()'s argv pipeline.
- Legacy --supervisor-token value consumption drifted from
  the watchdog grammar (win7): --help/--engine-child as the
  token value are data and the supervisor runs, but modes8c's
  stripper stopped consuming flag-shaped values, so main()
  exited on a shape every classifier reads as a live
  supervisor.  Known mode flags are still never eaten.
- --risk-pct/--tick-interval 1e999 parsed to inf (the ascii
  float guard rejected inf spellings, not inf results);
  a 5000-digit --max-ticks raised ValueError out of argparse.
- Marker pid binding ignored homoglyph/zero-width respellings
  (p<cyrllic-i>d=999), honoring a twin's STOPPED marker.
- Heartbeat phase attribution ignored respelled/case-variant
  duplicate identity keys beside the exact pid.
- Spawn env: a respelled GS_MT5_ALLOW_LIVE=0 countermand was
  dropped while the exact =1 rode into the child (conflicting
  duplicates must drop both); PYTHONUSERBASE /
  __PYVENV_LAUNCHER__ / PYTHONSAFEPATH rode unsanitized;
  internal fate keys lost to conflicting case variants.
- Secret leakage: --supervisor-token values (and generic
  password/token flag values) rode raw cmdlines into the
  supervisor log, journal records and Telegram twin alerts.

Mock/scratch only: fake spawns/tables, tmp_path files.  No
real process is signalled or spawned; no MT5.
"""
import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


def _load_run_mt5():
    spec = importlib.util.spec_from_file_location(
        "run_mt5_modes9a", ROOT / "scripts" / "run_mt5.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


rm = _load_run_mt5()
SCRIPT = r"C:\gs\scripts\run_mt5.py"


def fate(args):
    row = rm._ProcRow(pid=999001, created=None,
                      command_line=f'python.exe "{SCRIPT}" {args}')
    return rm._row_fate(row)


# --------------------------------------------- ghost argv rows
@pytest.mark.parametrize("args", [
    "--bogus", "--allow-liv", "--ALLOW-LIVE", "--allow_live",
    "--ａｌｌｏｗ-live", "-x", "-allow-live", "foo", "-", '""',
    "-- x", "--allow-live --allow-live",
    "--allow-live --no-allow-live",
    "--poll-commands --no-poll-commands",
    "--no-tick-log --no-tick-log", "--detach --detach",
    "--journal a.jsonl --journal b.jsonl",
    "--journal", "--symbol", "--max-ticks",
    "--journal --allow-live", "--symbol -foo",
    "--symbol --", "--max-ticks abc", "--max-ticks 1.5",
    "--max-ticks 1_0", "--risk-pct nan", "--risk-pct inf",
    "--risk-pct 1e999", "--tick-interval 1e999",
    "--allow-live=true", "--no-poll-commands=0",
    "--detach=x", "--mt5-supervisor=x", "--help=x",
    "--symbol x --engine-child",
    "--supervisor-token -- x",
])
def test_ghost_supervisor_argv_never_a_row(args):
    # main() rejects every one of these at the console; the
    # process is already gone, never a twin to clear/banner.
    assert fate(args) is None, args


@pytest.mark.parametrize("args", [
    "--engine-child --bogus",
    "--engine-child --allow-live --no-allow-live",
    "--engine-child --journal",
    "--engine-child --max-ticks abc",
    "--engine-child --mt5-supervisor",
    "--engine-child --supervisor-token abc",
    "--engine-child --detach --detach",
    "--engine-child foo",
    "--engine-child --engine-child",
])
def test_ghost_engine_argv_never_a_row(args):
    assert fate(args) is None, args


@pytest.mark.parametrize("args,want", [
    ("", "supervisor"),
    ("--allow-live", "supervisor"),
    ("--no-allow-live", "supervisor"),
    ("--detach", "supervisor"),
    ("--mt5-supervisor", "supervisor"),
    ("--mt5-supervisor --mt5-supervisor", "supervisor"),
    ("--supervisor-token abc123", "supervisor"),
    ("--supervisor-token=abc123", "supervisor"),
    ("--supervisor-token", "supervisor"),
    # Watchdog grammar (win7): token value is data.
    ("--supervisor-token --help", "supervisor"),
    ("--supervisor-token -h", "supervisor"),
    ("--supervisor-token --engine-child", "supervisor"),
    ("--supervisor-token --bogus", "supervisor"),
    # Known mode flags are never eaten as the token value.
    ("--supervisor-token --allow-live", "supervisor"),
    ("--supervisor-token --journal a.jsonl", "supervisor"),
    ("--journal=a.jsonl --symbol=XAUUSDm", "supervisor"),
    ("--symbol -5", "supervisor"),
    ("--symbol -.5", "supervisor"),
    ("--max-ticks -5", "supervisor"),
    ("--symbol=", "supervisor"),
    ("--journal=", "supervisor"),
    ("--", "supervisor"),
    ("--engine-child", "engine"),
    ("--engine-child --no-allow-live --journal a.jsonl",
     "engine"),
    ("--engine-child --detach", "engine"),
    ("--engine-child --", "engine"),
])
def test_live_argv_shapes_keep_their_fate(args, want):
    assert fate(args) == want, args


# --------------------------- main() composed fate agreement
def _main_supervisor(monkeypatch, argv):
    seen = {}
    monkeypatch.setattr(rm, "_self_install_autostart",
                        lambda d: None)
    monkeypatch.setattr(
        rm, "_supervise",
        lambda a: (seen.__setitem__("argv", list(a)), 7)[1])
    monkeypatch.setattr(rm, "_env_text", lambda *a, **k: None)
    return rm.main(argv), seen.get("argv")


@pytest.mark.parametrize("argv,want", [
    (["--supervisor-token", "--help"], []),
    (["--supervisor-token", "-h"], []),
    (["--supervisor-token", "--engine-child"], []),
    (["--supervisor-token", "--bogus"], []),
    # modes8c preserved: a known mode flag is not eaten.
    (["--supervisor-token", "--allow-live"], ["--allow-live"]),
    (["--supervisor-token", "--journal", "a.jsonl"],
     ["--journal", "a.jsonl"]),
    (["--supervisor-token", "--no-allow-live"],
     ["--no-allow-live"]),
])
def test_main_legacy_token_value_grammar(monkeypatch, argv,
                                         want):
    rc, child = _main_supervisor(monkeypatch, argv)
    assert rc == 7
    # _supervise strips legacy flags before the child spawn.
    assert rm._strip_legacy_supervisor_flags(child) == want


def test_main_engine_child_valid_argv_reaches_engine(
        monkeypatch):
    seen = {}
    monkeypatch.setattr(
        rm, "_run_engine",
        lambda a: (seen.__setitem__("argv", list(a)), 3)[1])
    assert rm.main(["--engine-child", "--no-allow-live"]) == 3
    assert seen["argv"] == ["--no-allow-live"]


# ------------------------------------------ ascii numeric args
@pytest.mark.parametrize("text", ["1e999", "-1e999", "9" * 400,
                                  "1e309"])
def test_ascii_float_rejects_nonfinite_result(text):
    with pytest.raises(Exception) as exc:
        rm._ascii_float_arg(text)
    assert "ASCII" in str(exc.value) or "finite" in str(
        exc.value)


def test_ascii_float_still_accepts_finite():
    assert rm._ascii_float_arg("0.25") == 0.25
    assert rm._ascii_float_arg("1e-999") == 0.0
    assert rm._ascii_float_arg("-2.5e2") == -250.0


@pytest.mark.parametrize("text", ["9" * 5000, "0" * 5000 + "1",
                                  "-" + "9" * 100])
def test_ascii_int_rejects_huge_digit_string_cleanly(text):
    # ArgumentTypeError (argparse exit 2), never ValueError
    # traceback from int()'s digit cap.
    import argparse
    with pytest.raises(argparse.ArgumentTypeError):
        rm._ascii_int_arg(text)


def test_ascii_int_still_accepts_normal():
    assert rm._ascii_int_arg("1000") == 1000
    assert rm._ascii_int_arg("-5") == -5
    assert rm._ascii_int_arg("00042") == 42


# --------------------------------------- marker pid binding
@pytest.mark.parametrize("text", [
    "stop p\u0456d=999",        # Cyrillic i homoglyph
    "stop pid\u200b=999",       # zero-width inside the name
    "stop \uff50\uff49\uff44=999",  # fullwidth pid
    "stop pid\uff1d999",        # fullwidth equals
    "stop PID=999",
    "stop pid:999",
])
def test_marker_respelled_pid_binding_is_a_binding(text):
    # A twin's marker must not stop this child just because
    # the binding was respelled past the literal regex.
    assert rm._marker_pid_binding_ok(text, 123) is False


def test_marker_own_pid_binding_still_honored():
    assert rm._marker_pid_binding_ok("stop pid=123", 123)
    assert rm._marker_pid_binding_ok("clean stop", 123)
    assert rm._marker_pid_binding_ok(
        "stop p\u0456d=123", 123)


# --------------------------------------- heartbeat identity
def _heartbeat(tmp_path, payload):
    (tmp_path / "mt5_HEARTBEAT").write_text(
        json.dumps(payload), encoding="utf-8")


def test_heartbeat_respelled_duplicate_pid_refuses_phase(
        tmp_path):
    now = time.time()
    _heartbeat(tmp_path, {"pid": 4242, "p\u0456d": 9999,
                          "phase": "warmup",
                          "last_beat_at": now})
    assert rm._read_heartbeat_phase(
        tmp_path, expected_pid=4242,
        since_wall_ts=now - 60) is None


def test_heartbeat_case_variant_duplicate_pid_refuses_phase(
        tmp_path):
    now = time.time()
    _heartbeat(tmp_path, {"pid": 4242, "PID": 9999,
                          "phase": "warmup",
                          "last_beat_at": now})
    assert rm._read_heartbeat_phase(
        tmp_path, expected_pid=4242,
        since_wall_ts=now - 60) is None


def test_heartbeat_clean_identity_still_names_phase(tmp_path):
    now = time.time()
    _heartbeat(tmp_path, {"pid": 4242, "phase": "warmup",
                          "run_id": "abc",
                          "last_beat_at": now})
    assert rm._read_heartbeat_phase(
        tmp_path, expected_pid=4242,
        since_wall_ts=now - 60) == "warmup"


# --------------------------------------------- spawn env
def test_spawn_env_respelled_countermand_drops_exact_enable():
    env = {"GS_MT5_ALLOW_LIVE": "1",
           "\uff27\uff33_MT5_ALLOW_LIVE": "0"}  # fullwidth GS
    clean = rm._sanitize_spawn_env(env)
    assert "GS_MT5_ALLOW_LIVE" not in clean


def test_spawn_env_respelled_agreeing_keeps_exact():
    env = {"GS_MT5_ALLOW_LIVE": "0",
           "\uff27\uff33_MT5_ALLOW_LIVE": "0"}
    clean = rm._sanitize_spawn_env(env)
    assert clean.get("GS_MT5_ALLOW_LIVE") == "0"


def test_spawn_env_respelled_only_authority_never_rides():
    env = {"\uff27\uff33_MT5_ALLOW_LIVE": "1"}
    clean = rm._sanitize_spawn_env(env)
    assert not any("ALLOW_LIVE" in k for k in clean)


@pytest.mark.parametrize("key", [
    "PYTHONUSERBASE", "__PYVENV_LAUNCHER__", "PYTHONSAFEPATH",
    "pythonuserbase",
])
def test_spawn_env_interpreter_redirect_vars_dropped(key):
    clean = rm._sanitize_spawn_env({key: "/evil"})
    assert key not in clean
    assert not any(k.upper() == key.upper() for k in clean)


def test_spawn_env_internal_fate_key_exact_wins():
    # The spawner sets the exact spelling; a conflicting case
    # variant from the session must not drop the spawner's
    # supervisor pid / detached marker (or replace it).
    env = {"GS_MT5_SUPERVISOR_PID": "4242",
           "gs_mt5_supervisor_pid": "9999",
           "GS_MT5_DETACHED": "1", "gs_mt5_detached": "0"}
    clean = rm._sanitize_spawn_env(env)
    assert clean["GS_MT5_SUPERVISOR_PID"] == "4242"
    assert clean["GS_MT5_DETACHED"] == "1"


# ------------------------------------------ secret redaction
SECRET = "s3cr3t-token-value-12345"


def test_fmt_proc_row_redacts_supervisor_token():
    row = rm._ProcRow(
        pid=777, created=None,
        command_line=(f'python.exe "{SCRIPT}" '
                      f"--supervisor-token {SECRET}"))
    text = rm._fmt_proc_row(row)
    assert SECRET not in text
    assert "run_mt5.py" in text


@pytest.mark.parametrize("args", [
    f"--supervisor-token={SECRET}",
    f"--password {SECRET}",
    f"--api-key={SECRET}",
    f"GS_MT5_PASSWORD={SECRET}",
])
def test_redact_cmdline_secret_shapes(args):
    cmd = f'python.exe "{SCRIPT}" {args}'
    assert SECRET not in rm._redact_cmdline(cmd)


def test_redact_cmdline_keeps_mode_flags_visible():
    cmd = (f'python.exe "{SCRIPT}" --no-allow-live '
           "--journal a.jsonl")
    out = rm._redact_cmdline(cmd)
    assert "--no-allow-live" in out
    assert "a.jsonl" in out


def test_snapshot_journal_redacts_token(tmp_path):
    row = rm._ProcRow(
        pid=778, created=None,
        command_line=(f'python.exe "{SCRIPT}" '
                      f"--supervisor-token {SECRET}"))
    journal = tmp_path / "j.jsonl"
    # Strict fake enumerator: one row, no real table/kills.
    rm._snapshot_process_table(
        tmp_path, journal,
        run=lambda argv: _fake_table([row]),
        attempt=1, death="exit 1", child_pid=None)
    text = journal.read_text(encoding="utf-8")
    log = (tmp_path / "mt5_SUPERVISOR.log").read_text(
        encoding="utf-8")
    assert SECRET not in text
    assert SECRET not in log


def _fake_table(rows):
    # _list_python_processes consumes CIM JSON / wmic CSV via
    # the run seam; answer CIM with our rows, wmic empty.
    import subprocess
    payload = json.dumps([{
        "ProcessId": r.pid, "CommandLine": r.command_line,
        "CreationDate": None, "SessionId": 1,
        "ParentProcessId": 1} for r in rows])
    return subprocess.CompletedProcess(
        args=[], returncode=0, stdout=payload, stderr="")


# ------------------------------ composed supervise rehearsal
def test_supervise_child_argv_and_env_fail_closed(
        tmp_path, monkeypatch):
    # Strict fake spawn: capture argv/env, die deliberately
    # via a fresh pid-bound STOPPED marker.
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("PYTHONPATH", "/evil")
    calls = []

    class Proc:
        pid = 515001

        def poll(self):
            (tmp_path / "mt5_STOPPED").write_text(
                "clean stop pid=515001", encoding="utf-8")
            return 0

    def spawn(argv, env=None, log_path=None):
        calls.append((list(argv), dict(env or {})))
        return Proc()

    rc = rm._supervise(
        ["--no-allow-live"], spawn=spawn,
        sleep_fn=lambda s: None, journal_dir=tmp_path,
        proc_run=lambda argv: _fake_table([]),
        alert_fn=lambda text: None, max_attempts=3)
    assert rc == 0
    argv, env = calls[0]
    assert argv[2] == "--engine-child"
    assert "--no-allow-live" in argv
    # The spawner's exact supervisor pid rides; the session's
    # code-injection var never reaches the spawn at all.
    assert "PYTHONPATH" not in env
    assert env["GS_MT5_SUPERVISOR_PID"].isdigit()
