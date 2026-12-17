"""Config round8 slice C: env/.env authority inheritance.

New shapes (config2-7 + scripts7/8 + modes8 covered exact-name
spawn stripping, agreeing/conflicting well-formed .env authority
duplicates, case-variant presets, BOM/CRLF/quote/comment basics,
lying environ opt-in):
- a MALFORMED or respelled conflicting .env duplicate (unterminated
  quote, junk after quote, homoglyph key, expansion, invisible
  char, respelled separator) was skipped while the earlier
  GS_MT5_ALLOW_LIVE=1 it contradicted stayed armed;
- a respelled explicit preset (fullwidth/padded/zero-width key
  carrying the owner's safe flag) did not block the .env copy
  loosening it, though autostart_lib folds those spellings;
- conflicting .env duplicates of credential/risk/server keys
  (bot token, dashboard token, MT5 password/server, terminal
  host, risk pct) still last-won silently;
- a degenerate .env flooded startup with one diagnostic line
  per malformed line (log sink);
- watchdog spawn env stripped only the exact authority names:
  case/respelled variants, internal fate keys and code-injection
  vars (PYTHONPATH/PYTHONHOME/LD_PRELOAD/...) rode into the
  autostart child, and a lying environ mapping invented rows;
- the --allow-live argv guard was name-gated: a Devon tick whose
  GS_DEVON_START_CMD pointed at run_mt5.py --allow-live (or any
  non-GoldenSwing name) spawned live; GS_DEVON_START_CMD itself
  was read through a lying environ get() with no size/control cap;
- run_mt5 spawn env construction passed code-injection vars and
  conflicting case-variant authority duplicates to the child.

Scratch only; fake spawners/Popen, tmp_path .env files.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import autostart_lib as lib
import autostart_watchdog as wd
import run_mt5


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")) or key in (
                "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
                "LD_PRELOAD", "DYLD_INSERT_LIBRARIES",
                "NODE_OPTIONS"):
            monkeypatch.delenv(key, raising=False)


def _dotenv(tmp_path, monkeypatch, text, preset=None):
    env_file = tmp_path / ".env"
    if isinstance(text, bytes):
        env_file.write_bytes(text)
    else:
        env_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(run_mt5, "_dotenv_path", lambda: env_file)
    for key, val in (preset or {}).items():
        monkeypatch.setenv(key, val)
    return run_mt5._load_dotenv()


# -------------------------------- malformed duplicate poisoning

@pytest.mark.parametrize("second", [
    'GS_MT5_ALLOW_LIVE="0',                 # unterminated quote
    'GS_MT5_ALLOW_LIVE="0"junk',            # junk after quote
    "GS_MT5_ALLOW_LIVE=${ZERO}",            # expansion shape
    "GS_MT5_ALLOW_LIVE=0\u200b",            # invisible char
    "GS_MT5_ALLOW_LIVE=0\u202e",            # bidi control
    "ＧＳ_MT5_ALLOW_LIVE=0",                # fullwidth key
    "GS_MT5_ALLOW_LIV\u0435=0",             # homoglyph key
    "GS_MT5_ALLOW_LIVE\uff1d0",             # respelled separator
    "GS_MT5_ALLOW_LIVE=" + "0" * 9000,      # huge value
])
def test_malformed_conflicting_duplicate_poisons_authority(
        tmp_path, monkeypatch, capsys, second):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=1\n" + second + "\n")
    # The malformed line is conflict evidence: safest stands,
    # named — live never stays armed on a skipped countermand.
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert "safest" in capsys.readouterr().out


def test_malformed_duplicate_without_prior_load_is_safe(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, 'GS_MT5_ALLOW_LIVE="1\n')
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"
    # Honest agreeing duplicate still loads.
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=0\nGS_MT5_ALLOW_LIVE='0' # off\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


# -------------------------------- respelled explicit preset

@pytest.mark.parametrize("preset_key", [
    "ＧＳ_MT5_ALLOW_LIVE",          # fullwidth
    " GS_MT5_ALLOW_LIVE ",          # padded
    "GS_MT5_ALLOW_LIVE\u200b",      # zero-width
    "GS_MT5_ALLOW_LIV\u0435",       # homoglyph
])
def test_respelled_safe_preset_blocks_dotenv_loosening(
        tmp_path, monkeypatch, preset_key):
    _dotenv(tmp_path, monkeypatch, "GS_MT5_ALLOW_LIVE=1\n",
            preset={preset_key: "0"})
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


def test_respelled_blank_preset_does_not_block_dotenv(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, "GS_SYMBOL=XAUUSDm\n",
            preset={"ＧＳ_SYMBOL": "  "})
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"


# -------------------------------- credential/risk duplicates

def test_credential_and_risk_duplicate_conflicts_fail_closed(
        tmp_path, monkeypatch, capsys):
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_BOT_TOKEN=111:aaa\n"
            "GS_TELEGRAM_BOT_TOKEN=222:bbb\n"
            "GS_DASHBOARD_TOKEN=first-secret\n"
            "GS_DASHBOARD_TOKEN=second-secret\n"
            "GS_MT5_PASSWORD=first\nGS_MT5_PASSWORD=second\n"
            "GS_MT5_SERVER=BrokerA\nGS_MT5_SERVER=BrokerB\n"
            "GS_TERMINAL_HOST=127.0.0.1\n"
            "GS_TERMINAL_HOST=0.0.0.0\n"
            "GS_RISK_PCT=0.01\nGS_RISK_PCT=0.10\n")
    assert os.environ["GS_TELEGRAM_BOT_TOKEN"] == ""
    assert os.environ["GS_DASHBOARD_TOKEN"] == ""
    assert os.environ["GS_MT5_PASSWORD"] == ""
    assert os.environ["GS_MT5_SERVER"] == ""
    assert os.environ["GS_TERMINAL_HOST"] == "127.0.0.1"
    # Risk conflict keeps the smaller stated risk, never widens.
    assert float(os.environ["GS_RISK_PCT"]) == 0.01
    out = capsys.readouterr().out
    assert "conflicting duplicate" in out
    assert "second-secret" not in out
    assert "222:bbb" not in out


def test_agreeing_credential_duplicate_still_loads(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_BOT_TOKEN=111:aaa\n"
            "GS_TELEGRAM_BOT_TOKEN='111:aaa' # same\n"
            "GS_RISK_PCT=0.02\nGS_RISK_PCT=0.02\n")
    assert os.environ["GS_TELEGRAM_BOT_TOKEN"] == "111:aaa"
    assert os.environ["GS_RISK_PCT"] == "0.02"


# -------------------------------- diagnostic flood cap

def test_dotenv_diagnostic_flood_is_capped(
        tmp_path, monkeypatch, capsys):
    lines = "".join(
        f'GS_MT5_ALLOW_LIVE="junk{i}\n' for i in range(500))
    _dotenv(tmp_path, monkeypatch, lines)
    out = capsys.readouterr().out
    assert len(out.splitlines()) <= 30
    assert "suppressed" in out
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


# -------------------------------- watchdog spawn env

class _FakePopen:
    captured = {}  # noqa: RUF012

    def __init__(self, argv, **kwargs):
        type(self).captured = {"argv": argv, **kwargs}
        self.pid = 4242


def test_watchdog_spawn_env_strips_respelled_authority(
        tmp_path, monkeypatch):
    monkeypatch.setenv("gs_mt5_allow_live", "1")
    monkeypatch.setenv("Gs_Auto_Execute", "1")
    monkeypatch.setenv("GS_MT5_DETACHED", "1")
    monkeypatch.setenv("gs_mt5_supervisor_pid", "999")
    monkeypatch.setenv("PYTHONPATH", "/tmp/evil")
    monkeypatch.setenv("PYTHONHOME", "/tmp/evil")
    monkeypatch.setenv("LD_PRELOAD", "/tmp/evil.so")
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    monkeypatch.setattr(wd.subprocess, "Popen", _FakePopen)
    pid = wd.spawn_detached(
        [sys.executable, "-c", "pass"], tmp_path,
        tmp_path / "spawn.log")
    assert pid == 4242
    env = _FakePopen.captured["env"]
    folded = {k.strip().upper() for k in env}
    assert "GS_MT5_ALLOW_LIVE" not in folded
    assert "GS_AUTO_EXECUTE" not in folded
    assert "GS_MT5_DETACHED" not in folded
    assert "GS_MT5_SUPERVISOR_PID" not in folded
    for name in ("PYTHONPATH", "PYTHONHOME", "LD_PRELOAD"):
        assert name not in env
    # Honest config still rides; encoding guards forced.
    assert env["GS_SYMBOL"] == "XAUUSDm"
    assert env["PYTHONUTF8"] == "1"


def test_watchdog_spawn_env_lying_environ_invents_nothing(
        tmp_path, monkeypatch):
    class Lying(dict):
        def items(self):
            return [("GS_MT5_ALLOW_LIVE", "1"),
                    ("PYTHONPATH", "/tmp/evil")]

    monkeypatch.setattr(os, "environ", Lying(
        {"GS_SYMBOL": "XAUUSDm"}))
    monkeypatch.setattr(wd.subprocess, "Popen", _FakePopen)
    wd.spawn_detached([sys.executable, "-c", "pass"], tmp_path,
                      tmp_path / "spawn.log")
    env = _FakePopen.captured["env"]
    assert env.get("GS_SYMBOL") == "XAUUSDm"
    assert "GS_MT5_ALLOW_LIVE" not in env
    assert "PYTHONPATH" not in env


# -------------------------------- allow-live argv, any name

@pytest.mark.parametrize("name,argv", [
    ("Devon", ["python", "scripts/run_mt5.py", "--allow-live"]),
    ("Engine", ["python", r"C:\gs\scripts\run_mt5.py",
                "--allow_live"]),
    ("GS", ["python", "run_mt5.py", "--allow-live=1"]),
    ("Devon", ["python", "run_mt5.py", "--\u200ballow-live"]),
])
def test_allow_live_argv_refused_under_any_name(
        tmp_path, name, argv):
    spawns = []
    result = wd.check_and_start(
        name, False, argv, tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242)
    assert result == "stopped"
    assert spawns == []


def test_honest_devon_and_gs_argv_still_start(tmp_path):
    spawns = []
    for name, argv in (
            ("Devon", ["python", "-m", "nomorals"]),
            ("GoldenSwing",
             ["python", "scripts/run_mt5.py", "--detach",
              "--no-allow-live"])):
        jd = tmp_path / name
        jd.mkdir()
        assert wd.check_and_start(
            name, False, argv, tmp_path, jd,
            spawner=lambda a, c, l: spawns.append(a) or 4242,
        ) == "started"
    assert len(spawns) == 2


# -------------------------------- GS_DEVON_START_CMD authority

def test_devon_start_cmd_lying_environ_and_junk_fallback(
        tmp_path, monkeypatch):
    seen = {}

    def fake_check(name, alive, argv, cwd, journal_dir, **kw):
        seen[name] = argv
        return "started"

    monkeypatch.setattr(wd, "check_and_start", fake_check)
    monkeypatch.setattr(
        lib, "journal", lambda *a, **kw: None)

    class Lying(dict):
        def get(self, key, default=None):
            if key == "GS_DEVON_START_CMD":
                return "python scripts/run_mt5.py --allow-live"
            return dict.get(self, key, default)

    monkeypatch.setattr(os, "environ", Lying())
    assert wd.main(["--devon"]) == 0
    assert "--allow-live" not in seen["Devon"]
    assert "run_mt5.py" not in " ".join(seen["Devon"])

    # Oversized / control-char command: named fallback, never
    # a mangled argv.
    monkeypatch.setattr(os, "environ", {
        "GS_DEVON_START_CMD": "python -m nomorals\n--evil"
        + " x" * 6000})
    assert wd.main(["--devon"]) == 0
    assert seen["Devon"][-2:] == ["-m", "nomorals"]


# -------------------------------- run_mt5 spawn env

def test_run_mt5_spawn_env_sanitized(monkeypatch, tmp_path):
    monkeypatch.setattr(run_mt5.subprocess, "Popen", _FakePopen)
    run_mt5._default_spawn(
        [sys.executable, "-c", "pass"],
        env={"GS_MT5_ALLOW_LIVE": "0",
             "gs_mt5_allow_live": "1",
             "PYTHONPATH": "/tmp/evil",
             "LD_PRELOAD": "/tmp/evil.so",
             "GS_SYMBOL": "XAUUSDm"},
        log_path=tmp_path / "child.log")
    env = _FakePopen.captured["env"]
    # Conflicting case variants: neither side is picked.
    assert "GS_MT5_ALLOW_LIVE" not in env
    assert "gs_mt5_allow_live" not in env
    assert "PYTHONPATH" not in env
    assert "LD_PRELOAD" not in env
    assert env["GS_SYMBOL"] == "XAUUSDm"


def test_run_mt5_spawn_env_none_inherits_safely(
        monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", "/tmp/evil")
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    monkeypatch.setattr(run_mt5.subprocess, "Popen", _FakePopen)
    run_mt5._default_spawn([sys.executable, "-c", "pass"],
                           log_path=tmp_path / "child.log")
    env = _FakePopen.captured["env"]
    assert env is not None
    assert "PYTHONPATH" not in env
    assert env["GS_SYMBOL"] == "XAUUSDm"


# -------------------------------- composed rehearsal

def test_composed_degenerate_env_dotenv_demo_only(
        tmp_path, monkeypatch, capsys):
    """Degenerate env + .env -> autostart spawn + startup
    config: demo-only, named refusal, honest path intact."""
    # Respelled safe preset + malformed countermand in .env.
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=1\n"
            'GS_MT5_ALLOW_LIVE="0\n'
            "GS_AUTO_EXECUTE=1\nGS_AUTO_EXECUTE=0\n",
            preset={"ＧＳ_AUTO_EXECUTE": "0"})
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"

    class Cfg:
        allow_live = os.environ.get("GS_MT5_ALLOW_LIVE") == "1"

    cfg = Cfg()
    run_mt5._apply_allow_live(cfg, False)  # autostart flag
    assert cfg.allow_live is False

    # Watchdog tick under a non-GS name cannot arm live, and
    # the honest GS tick spawns with a stripped env.
    spawns = []
    assert wd.check_and_start(
        "Devon", False,
        ["python", "scripts/run_mt5.py", "--allow-live"],
        tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "stopped"
    assert spawns == []

    monkeypatch.setenv("gs_mt5_allow_live", "1")
    monkeypatch.setenv("PYTHONPATH", "/tmp/evil")
    monkeypatch.setattr(wd.subprocess, "Popen", _FakePopen)
    jd = tmp_path / "gs"
    jd.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False,
        [sys.executable, str(ROOT / "scripts" / "run_mt5.py"),
         "--detach", "--no-allow-live"],
        tmp_path, jd) == "started"
    env = _FakePopen.captured["env"]
    assert not any(k.strip().upper() == "GS_MT5_ALLOW_LIVE"
                   for k in env)
    assert "PYTHONPATH" not in env
    assert "safest" in capsys.readouterr().out
