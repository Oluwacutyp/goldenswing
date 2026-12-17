"""Startup hardening (2026-12-12 audit): simulated startup
failures that read as healthy or kill the start.

- .env written by PowerShell (UTF-16), empty exported vars,
  inline comments, duplicate keys.
- Supervisor alerts need .env loaded in the SUPERVISOR (fresh
  PowerShell / S4U task env has no GS_TELEGRAM_*); backoff must
  reset after a long-lived child; pid-file removal must not
  delete a newer supervisor's file.
- Preflight false-PASS shapes: empty warm report, registry
  subset executing, equity unknown, stale autostart journal.
- Watchdog: spawn failure journaled + backed off (not a crash),
  a different checkout copy is not "alive", PowerShell calls
  time out, task drift covers triggers/principal/settings.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd

from goldenswing.live.preflight import FAIL, PASS, WARN, run_preflight


def _load_run_mt5():
    path = ROOT / "scripts" / "run_mt5.py"
    spec = importlib.util.spec_from_file_location("run_mt5", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    sys.modules["run_mt5"] = mod
    spec.loader.exec_module(mod)
    return mod


def _dotenv_setup(tmp_path, monkeypatch, mod, content, encoding="utf-8"):
    (tmp_path / ".env").write_text(content, encoding=encoding)
    monkeypatch.setattr(mod, "__file__",
                        str(tmp_path / "scripts" / "run_mt5.py"))


# ------------------------------------------------------------- .env

def test_dotenv_utf16_powershell_file_loads(tmp_path, monkeypatch):
    mod = _load_run_mt5()
    # PowerShell Out-File / Set-Content default: UTF-16LE with BOM.
    _dotenv_setup(tmp_path, monkeypatch, mod,
                  "GS_TELEGRAM_CHAT_ID=4242\nGS_SYMBOL=XAUUSDm\n",
                  encoding="utf-16")
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("GS_SYMBOL", raising=False)
    assert mod._load_dotenv() == 2
    assert os.environ["GS_TELEGRAM_CHAT_ID"] == "4242"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"


def test_dotenv_empty_export_does_not_block(tmp_path, monkeypatch):
    mod = _load_run_mt5()
    _dotenv_setup(tmp_path, monkeypatch, mod,
                  "GS_TELEGRAM_CHAT_ID=777\n")
    # A stale empty export in the session must not shadow .env.
    monkeypatch.setenv("GS_TELEGRAM_CHAT_ID", "")
    assert mod._load_dotenv() == 1
    assert os.environ["GS_TELEGRAM_CHAT_ID"] == "777"


def test_dotenv_inline_comment_and_duplicate_last_wins(
        tmp_path, monkeypatch):
    mod = _load_run_mt5()
    _dotenv_setup(
        tmp_path, monkeypatch, mod,
        "GS_SYMBOL=XAUUSD # broker symbol\n"
        "GS_TELEGRAM_CHAT_ID=111\n"
        "GS_TELEGRAM_CHAT_ID=222\n"
        "GS_MODE=first\n"
        "GS_MODE=second\n"
        'GS_QUOTED="a # b" # trailing\n')
    for k in ("GS_SYMBOL", "GS_TELEGRAM_CHAT_ID", "GS_MODE",
              "GS_QUOTED"):
        monkeypatch.delenv(k, raising=False)
    mod._load_dotenv()
    assert os.environ["GS_SYMBOL"] == "XAUUSD"
    # Conflicting duplicates of an AUTHORITY key never last-win:
    # safest value (blank = no chat authority) stands (config7b).
    # Last-wins remains the rule for non-authority duplicates.
    assert os.environ["GS_TELEGRAM_CHAT_ID"] == ""
    assert os.environ["GS_MODE"] == "second"
    assert os.environ["GS_QUOTED"] == "a # b"


# -------------------------------------------------------- supervisor

class _Proc:
    def __init__(self, rc):
        self._rc = rc
        self.pid = 999

    def poll(self):
        return self._rc

    def terminate(self):
        pass

    def kill(self):
        pass


def _no_clear(monkeypatch, mod):
    monkeypatch.setattr(mod, "_startup_clear",
                        lambda *a, **k: False)
    monkeypatch.setattr(mod, "_snapshot_process_table",
                        lambda *a, **k: None)


def test_supervisor_loads_dotenv_for_its_own_alerts(
        tmp_path, monkeypatch):
    mod = _load_run_mt5()
    _no_clear(monkeypatch, mod)
    _dotenv_setup(tmp_path, monkeypatch, mod,
                  "GS_TELEGRAM_CHAT_ID=31337\n")
    monkeypatch.delenv("GS_TELEGRAM_CHAT_ID", raising=False)
    seen = {}

    def spawn(argv, env=None, log_path=None):
        seen["chat"] = os.environ.get("GS_TELEGRAM_CHAT_ID")
        return _Proc(1)

    mod._supervise([], spawn=spawn, sleep_fn=lambda s: None,
                   journal_dir=tmp_path, max_attempts=1,
                   alert_fn=lambda t: None)
    assert seen["chat"] == "31337"


def test_supervisor_backoff_resets_after_long_lived_child(
        tmp_path, monkeypatch):
    mod = _load_run_mt5()
    _no_clear(monkeypatch, mod)
    sleeps = []
    # attempt1 rapid death (lived 1s), attempt2 long-lived
    # (lived 3600s), attempt3 rapid: sleeps 2, then reset to 2,
    # not the climbed 4/8.
    times = iter([0.0, 1.0, 10.0, 3610.0, 4000.0, 4001.0])
    mod._supervise([], spawn=lambda *a, **k: _Proc(1),
                   sleep_fn=sleeps.append, journal_dir=tmp_path,
                   now_fn=lambda: next(times), max_attempts=3,
                   alert_fn=lambda t: None)
    assert sleeps[:3] == [2.0, 2.0, 2.0], sleeps


def test_pid_file_removal_keeps_newer_supervisors_file(tmp_path):
    mod = _load_run_mt5()
    pid_file = tmp_path / "mt5_SUPERVISOR"
    pid_file.write_text(json.dumps(
        {"pid": 555, "run_id": "newer", "started_at": "x"}),
        encoding="utf-8")
    mod._remove_supervisor_pid_file(pid_file, run_id="older")
    assert pid_file.exists()
    mod._remove_supervisor_pid_file(pid_file, run_id="newer")
    assert not pid_file.exists()


# --------------------------------------------------------- preflight

def _healthy():
    return {
        "expected_tfs": ["M5", "H1"],
        "frame_bars": {"M5": 5000, "H1": 1000},
        "warm_report": [{"playbook": "a", "warmed": True}],
        "risk": {"halted": False, "halt_reason": "",
                 "consecutive_losses": 0,
                 "max_consecutive_losses": 6},
        "alert_recipients": ["1"],
        "sender_modes": ["live"],
        "owner_gate_set": True,
        "autostart": {"opted_out": False, "applicable": True,
                      "log_present": True,
                      "last_line": "2026-12-12T21:00:00+00:00 "
                                   "GoldenSwing: alive"},
        "export_fx": {"registered": True, "parse_ok": True,
                      "symbols": 8},
        "registry": {"total": 105, "executing": 105,
                     "disabled": []},
        "account": {"trade_mode": 0, "equity": 30.92},
        "now_iso": "2026-12-12T21:05:00+00:00",
    }


def _by_name(checks):
    return {c.name: c for c in checks}


def test_preflight_healthy_still_passes():
    checks = run_preflight(_healthy())
    assert all(c.status == PASS for c in checks), checks


def test_preflight_empty_warm_report_fails():
    snap = _healthy()
    snap["warm_report"] = []
    c = _by_name(run_preflight(snap))["warmup"]
    assert c.status == FAIL


def test_preflight_registry_subset_warns():
    snap = _healthy()
    snap["registry"] = {"total": 105, "executing": 29,
                        "disabled": []}
    c = _by_name(run_preflight(snap))["registry"]
    assert c.status == WARN
    assert "29/105" in c.detail


def test_preflight_equity_unknown_warns():
    snap = _healthy()
    snap["account"] = {"trade_mode": 0, "equity": None}
    c = _by_name(run_preflight(snap))["account"]
    assert c.status == WARN


def test_preflight_stale_autostart_journal_warns():
    snap = _healthy()
    snap["autostart"]["last_line"] = (
        "2026-11-01T00:00:00+00:00 GoldenSwing: alive")
    c = _by_name(run_preflight(snap))["autostart"]
    assert c.status == WARN
    assert "stale" in c.detail.lower()


# ---------------------------------------------------------- watchdog

def test_watchdog_spawn_failure_journaled_and_backed_off(tmp_path):
    def boom(*a):
        raise OSError("cwd missing")

    result = wd.check_and_start(
        "Devon", False, ["py", "-m", "nomorals"], tmp_path,
        tmp_path, now=1000.0, evidence="scan: dead",
        spawner=boom)
    assert result == "spawn-failed"
    log = (tmp_path / "autostart.log").read_text()
    assert "spawn FAILED" in log
    starts = json.loads(
        (tmp_path / "autostart_devon_starts.json").read_text())
    assert starts == [1000.0]


def test_watchdog_foreign_copy_is_not_alive(tmp_path):
    repo = tmp_path / "goldenswing"
    procs = [{"pid": 42,
              "cmdline": r"python C:\old-copy\scripts\run_mt5.py",
              "created": "2026-12-12T20:00:00Z"}]
    v = wd.gs_verdict(procs, pid_file=None, repo=repo)
    assert not v.alive
    assert "different copy" in v.evidence


def test_watchdog_same_copy_absolute_path_alive(tmp_path):
    repo = tmp_path / "goldenswing"
    cmd = f"python {repo}/scripts/run_mt5.py"
    procs = [{"pid": 42, "cmdline": cmd,
              "created": "2026-12-12T20:00:00Z"}]
    v = wd.gs_verdict(procs, pid_file=None, repo=repo)
    assert v.alive and v.pids == [42]
    # Engine-child alone is not a live supervisor (modes4).
    procs[0]["cmdline"] = cmd + " --engine-child"
    assert not wd.gs_verdict(procs, pid_file=None,
                             repo=repo).alive


def test_run_ps_times_out_instead_of_hanging(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen.update(kw)
        raise subprocess.TimeoutExpired(argv, kw.get("timeout"))

    monkeypatch.setattr(lib.subprocess, "run", fake_run)
    res = lib.run_ps("Get-ScheduledTask")
    assert seen.get("timeout")
    assert res.returncode != 0


def test_task_drift_covers_triggers_and_principal(tmp_path):
    (tmp_path / "scripts").mkdir(exist_ok=True)
    (tmp_path / "scripts" / "autostart_watchdog.py").write_text("# watchdog\n", encoding="utf-8")
    spec = lib.gs_spec(user="owner", repo=tmp_path)
    # Action matches, but the installed task lost its watchdog
    # repetition trigger and S4U principal: must repair.
    drifted = (f"{spec.python}|{spec.arguments}"
               "|triggers=1|logon=Interactive|runlevel=Limited"
               "|instances=Parallel")
    calls = []

    state = {"line": drifted}

    def runner(script):
        calls.append(script)
        if "Register-ScheduledTask" in script:
            # Register actually installs; ensure verifies by
            # re-query (modes4).
            state["line"] = lib.expected_action_line(spec)
            return subprocess.CompletedProcess(
                [], 0, stdout="", stderr="")
        if "Get-ScheduledTask" in script:
            return subprocess.CompletedProcess(
                [], 0, stdout=state["line"], stderr="")
        return subprocess.CompletedProcess(
            [], 0, stdout="", stderr="")

    result = lib.ensure_installed(spec, tmp_path, runner=runner,
                                  platform="win32")
    assert result == "repaired"
    assert any("Register-ScheduledTask" in c for c in calls)
