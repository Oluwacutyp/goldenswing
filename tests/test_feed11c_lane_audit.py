"""Feed round11 slice C: scripts/Windows degenerate audit.

New shapes past config10c/scripts10c: secret dress echoed by
numeric/unknown/positional/boolean=value argv errors in the
paper/risk/live-runner scripts (run_mt5/install/watchdog already
redact), live-authority synonym env names beside an exact grant
(countermand order-independent, alias alone never grants),
abbreviated/compound/=value live flags the watchdog spawn guard
did not read as arming, TMPDIR/profile-root synonyms riding a
spawn relative/blank/UNC, watchdog ghost cmdlines whose argv
main() would reject at the console, encoded fate flags, and an
ancestor symlink swapped in between tmp write and publish.
Honest demo starts stay working throughout.
"""
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import autostart_lib as lib
import autostart_watchdog as wd
import risk_reset
import run_mt5 as rm

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _secret():
    # Runtime-assembled, never a literal provider-shaped string.
    return "s3cr" + "et-" + "XyZ" + "123456789" + "AbC"


# --- secret dress in argv errors -------------------------------------

def test_argv_errors_never_echo_secret_dress(capsys):
    secret = _secret()
    paper = _load("paper_live")
    exness = _load("paper_live_exness")
    for mod, argv in (
            (paper, [f"--balance={secret}"]),
            (paper, [f"--max-bars={secret}"]),
            (paper, [f"--once={secret}"]),
            (paper, [f"--{secret}"]),
            (paper, [secret]),
            (paper, [f"-{secret}"]),
            (exness, [f"--poll-seconds={secret}"]),
            (exness, [f"--once={secret}"]),
            (exness, [secret]),
    ):
        with pytest.raises(SystemExit):
            mod.main(argv)
        out = capsys.readouterr()
        assert secret not in out.out + out.err, argv
    # run_mt5 numeric type errors echoed the value verbatim.
    for argv in ([f"--max-ticks={secret}"],
                 [f"--risk-pct={secret}"],
                 [f"--tick-interval={secret}"]):
        with pytest.raises(SystemExit):
            rm.main(argv)
        out = capsys.readouterr()
        assert secret not in out.out + out.err, argv
    # risk_reset: unknown/positional/boolean=value/help-plus-junk.
    for argv in (["--reason", "x", f"--kill-switch={secret}"],
                 ["--reason", "x", secret],
                 ["--reason", "x", f"--{secret}"],
                 ["--help", f"--reason={secret}"],
                 ["--reason", "x", "--reason", "y"]):
        with pytest.raises(SystemExit) as exc:
            risk_reset.main(argv)
        out = capsys.readouterr()
        assert secret not in out.out + out.err, argv
        assert exc.value.code != 0, argv
    # watchdog numeric helper echoed too.
    with pytest.raises(Exception) as exc:
        wd._ascii_int(secret)
    assert secret not in str(exc.value)


def test_live_runner_boundary_guard(capsys, monkeypatch):
    live = _load("live_runner")
    secret = _secret()
    calls = []
    monkeypatch.setattr(
        live, "_runner_main",
        lambda argv=None: calls.append(argv) or 0)
    # Abbreviated/synonym/compound live flags never reach the
    # delegate, and no secret dress echoes.
    for argv in (["--liv"], ["--live-mode"], ["--allow-live"],
                 [f"--live={secret}"], [f"--balance={secret}"],
                 [secret], ["--auto", "--auto"],
                 ["--help", "--live"], ["--", "--live"],
                 ["--max-bars", "9" * 40]):
        assert live.main(argv) == 2, argv
        out = capsys.readouterr()
        assert secret not in out.out + out.err, argv
    assert calls == []
    # Honest dry start delegates exactly once.
    assert live.main([]) == 0
    assert live.main(["--max-bars", "3"]) == 0
    assert calls == [[], ["--max-bars", "3"]]


# --- env synonym countermands -----------------------------------------

_LIVE_ALIASES = [
    "GS_MT5_LIVE_ENABLE", "GS_MT5_TRADING_LIVE",
    "GS_LIVE_TRADING", "GS_MT5_REAL_TRADING",
    "GS_ALLOW_REAL_MONEY", "GS_MT5_ENABLE_REAL",
    "GS_LIVE_ALLOWED", "MT5_ALLOW_LIVE", "GS_MT5_LIVE_MODE",
    "GS_REAL_MONEY_TRADING", "GS_MT5_GO_REAL",
    "GS_ENABLE_LIVE_TRADING",
]


def test_env_synonym_countermand_beside_grant_both_orders(
        tmp_path, monkeypatch):
    for alias in _LIVE_ALIASES:
        for rows in ({"GS_MT5_ALLOW_LIVE": "1", alias: "0"},
                     {alias: "0", "GS_MT5_ALLOW_LIVE": "1"}):
            clean = rm._sanitize_spawn_env(
                {**rows, "PATH": "/usr/bin"})
            assert clean.get("GS_MT5_ALLOW_LIVE") != "1", rows
            assert alias not in clean, rows
        # Alias alone never grants and never rides a spawn.
        clean = rm._sanitize_spawn_env(
            {alias: "1", "PATH": "/usr/bin"})
        assert "GS_MT5_ALLOW_LIVE" not in clean
        assert alias not in clean
    # .env: alias countermand poisons the exact grant in either
    # line order; alias grant alone loads nothing.
    env_file = tmp_path / ".env"
    monkeypatch.setattr(rm, "_dotenv_path", lambda: env_file)
    for alias in _LIVE_ALIASES[:4]:
        for text in (f"GS_MT5_ALLOW_LIVE=1\n{alias}=0\n",
                     f"{alias}=0\nGS_MT5_ALLOW_LIVE=1\n"):
            monkeypatch.delenv("GS_MT5_ALLOW_LIVE", raising=False)
            env_file.write_text(text)
            rm._load_dotenv()
            assert os.environ.get("GS_MT5_ALLOW_LIVE") == "0", text
        monkeypatch.delenv("GS_MT5_ALLOW_LIVE", raising=False)
        env_file.write_text(f"{alias}=1\n")
        rm._load_dotenv()
        assert "GS_MT5_ALLOW_LIVE" not in os.environ, alias
    # Self-install synonym stop beside an exact opt-in.
    assert lib.opted_out({
        "GS_AUTOSTART_SELF_INSTALL": "1",
        "GS_AUTOSTART_ENABLE": "0"}) is True
    assert lib.opted_out({"GS_AUTOSTART_ENABLE": "1"}) is True


def test_argv_arms_live_synonym_abbrev_value_shapes(tmp_path):
    for argv in (["--liv"], ["--live=1"], ["--live=true"],
                 ["--live-mode"], ["--trading-live"],
                 ["--mt5-live"], ["--go-real"],
                 ["--enable-real"], ["--%6cive"],
                 ["--ʟɪᴠᴇ"], ["--allow-live-trading"],
                 ["--enable-liv"], ["GS_MT5_LIVE_ENABLE=1"]):
        assert wd._argv_arms_live(argv) is True, argv
    for argv in (["--no-allow-live"], ["--no-live"],
                 ["--disable-live"], ["--live=false"],
                 ["--demo"], ["--detach"]):
        assert wd._argv_arms_live(argv) is False, argv
    # Composed: the watchdog refuses to spawn an abbreviated
    # live start, and spawns the honest demo start.
    spawned = []
    result = wd.check_and_start(
        "GoldenSwing", False,
        ["/usr/bin/python3", "/gs/scripts/live_runner.py",
         "--liv"],
        tmp_path, tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 4242)
    assert result == "stopped" and spawned == []
    result = wd.check_and_start(
        "GoldenSwing", False,
        ["/usr/bin/python3", "/gs/scripts/run_mt5.py",
         "--detach", "--no-allow-live"],
        tmp_path, tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 4242)
    assert result == "started" and len(spawned) == 1


# --- tmpdir / profile-root synonyms ------------------------------------

def test_tmpdir_profile_synonyms_never_ride_spawn_relative(
        tmp_path, monkeypatch):
    bad = [("TMPDIR", "relative/tmp"), ("TMPDIR", ""),
           ("TMPDIR", "  "), ("TMPDIR", r"\\evil\share"),
           ("TMPDIR", "../escape"),
           ("ALLUSERSPROFILE", "relative"),
           ("PUBLIC", "relative"),
           ("COMMONPROGRAMFILES", "relative"),
           ("HOMEDRIVE", "relative"),
           ("HOMEPATH", r"relative\evil"),
           ("HOMEPATH", r"\\evil\share"),
           ("SYSTEMDRIVE", "relative")]
    for key, value in bad:
        clean = rm._sanitize_spawn_env(
            {key: value, "PATH": "/usr/bin"})
        assert key not in clean, (key, value)
        monkeypatch.setenv(key, value)
        assert key not in wd._spawn_env(), (key, value)
        assert key not in lib._ps_env(), (key, value)
        monkeypatch.delenv(key)
    # Honest absolute values ride.
    clean = rm._sanitize_spawn_env(
        {"TMPDIR": str(tmp_path), "PATH": "/usr/bin"})
    assert clean["TMPDIR"] == str(tmp_path)
    clean = rm._sanitize_spawn_env(
        {"HOMEDRIVE": "C:", "HOMEPATH": r"\Users\owner",
         "SYSTEMDRIVE": "C:", "PATH": "/usr/bin"})
    assert clean["HOMEDRIVE"] == "C:"
    assert clean["HOMEPATH"] == r"\Users\owner"
    assert clean["SYSTEMDRIVE"] == "C:"


# --- ghost cmdlines -----------------------------------------------------

def test_watchdog_ghost_argv_shapes_never_alive():
    base = r"python.exe C:\gs\scripts\run_mt5.py"
    for suffix in (" --unknown-flag", " --allow-live --no-allow-live",
                   " --max-ticks banana", " --max-ticks 99999999999999999999",
                   " positional", " --journal",
                   " --detach=yes", " --%68elp", " --h31p",
                   " --engine-ch1ld", " --journal --help",
                   " --symbol X --symbol Y"):
        assert wd.is_gs_cmdline(base + suffix) is False, suffix
    for suffix in ("", " --detach --no-allow-live",
                   " --journal C:\\gs\\data\\j.jsonl --symbol XAUUSD",
                   " --supervisor-token --help",
                   " --mt5-supervisor"):
        assert wd.is_gs_cmdline(base + suffix) is True, suffix
    # Encoded fate flag: Devon ghost too.
    assert wd.is_devon_cmdline(
        "python -m nomorals --%68elp") is False
    assert wd.is_devon_cmdline("python -m nomorals") is True


# --- ancestor symlink swap before publish -------------------------------

def _swap_ancestor(data: Path, victim: Path):
    orig = data.with_name(data.name + "_orig")
    data.rename(orig)
    data.symlink_to(victim, target_is_directory=True)
    return orig


def test_ancestor_swap_before_publish_never_writes_victim(
        tmp_path, monkeypatch):
    victim = tmp_path / "victim"
    victim.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    real_epoch = wd._epoch_value
    swapped = []

    def swapping_epoch(value):
        if not swapped:
            swapped.append(True)
            _swap_ancestor(data, victim)
        return real_epoch(value)

    monkeypatch.setattr(wd, "_epoch_value", swapping_epoch)
    assert wd._save_starts(data / "starts.json", [1.0]) is False
    assert list(victim.iterdir()) == []

    victim2 = tmp_path / "victim2"
    victim2.mkdir()
    data2 = tmp_path / "data2"
    data2.mkdir()
    real_ancestor = rm._ancestor_is_symlink
    swapped2 = []

    def swapping_ancestor(path):
        result = real_ancestor(path)
        if not swapped2:
            swapped2.append(True)
            _swap_ancestor(data2, victim2)
        return result

    monkeypatch.setattr(rm, "_ancestor_is_symlink",
                        swapping_ancestor)
    rm._write_supervisor_pid_file(
        data2 / "mt5_SUPERVISOR", "run1", "2026-12-21T00:00:00Z")
    assert list(victim2.iterdir()) == []


# --- PowerShell quoting --------------------------------------------------

def test_ps_quote_control_chars_refused_smart_quotes_doubled():
    assert lib._ps_quote("O\u2019Brien") == "'O\u2019\u2019Brien'"
    assert lib._ps_quote("a'b") == "'a''b'"
    for bad in ("a\nb", "a\rb", "a\x00b", "a\u2028b",
                "a\u200eb", "a\x1bb"):
        with pytest.raises(ValueError):
            lib._ps_quote(bad)


# --- lying getters / callback TOCTOU / huge ints -------------------------

def test_callback_mutation_and_lying_verdict(tmp_path):
    argv = ["/usr/bin/python3", "/gs/scripts/run_mt5.py",
            "--no-allow-live"]
    spawned = []

    def alive():
        argv.append("--allow-live")  # mutate after snapshot
        return NS(alive=False, evidence="dead")

    result = wd.check_and_start(
        "GoldenSwing", alive, argv, tmp_path, tmp_path,
        now=10 ** 400,
        spawner=lambda a, c, log: spawned.append(list(a)) or 4242)
    assert result == "started"
    assert "--allow-live" not in spawned[0]

    class Lying:
        def __init__(self):
            self.reads = 0

        @property
        def alive(self):
            self.reads += 1
            return self.reads > 1

        @property
        def evidence(self):
            return "dead"

    # Second (pre-spawn) read flips alive: never spawn beside it.
    spawned.clear()
    lying = Lying()
    result = wd.check_and_start(
        "GoldenSwing", lambda: lying, argv[:3], tmp_path,
        tmp_path,
        spawner=lambda a, c, log: spawned.append(a) or 4242)
    # Pre-spawn recheck reads the flipped getter: alive wins.
    assert result == "alive" and spawned == []


# --- honest demo / paper / risk starts -----------------------------------

def test_honest_demo_starts_still_work(tmp_path, monkeypatch, capsys):
    # run_mt5 --no-allow-live countermands an env grant.
    ap = rm._engine_arg_parser()
    rm._argv_guard(ap, ["--no-allow-live"])
    args = ap.parse_args(["--no-allow-live"])
    cfg = NS(allow_live=True)
    rm._apply_allow_live(cfg, args.allow_live)
    assert cfg.allow_live is False
    # paper --once with strict fakes.
    paper = _load("paper_live")
    summary = {k: 0 for k in paper._SUMMARY_COUNTS}
    summary.update(paper_balance=100.0,
                   performance={"overall": {"trades": 0,
                                            "total_r": 0.0}})

    class FakeRunner:
        def __init__(self, cfg):
            self.cfg = cfg

        def run_paper_once(self, feed):
            return summary

    monkeypatch.setattr(paper, "LiveRunner", FakeRunner)
    monkeypatch.setattr(paper, "MultiOandaFeed",
                        lambda cfg: object())
    assert paper.main(["--once"]) == 0
    # risk_reset honest reset in scratch.
    state = tmp_path / "state.json"
    state.write_text(json.dumps(
        {"halted": True, "halt_reason": "test",
         "consecutive_losses": 6}))
    journal = tmp_path / "journal.jsonl"
    rc = risk_reset.main(
        ["--reason", "reviewed", "--state", str(state),
         "--journal", str(journal)])
    assert rc == 0
    assert json.loads(state.read_text())["halted"] is False
    assert journal.exists()
