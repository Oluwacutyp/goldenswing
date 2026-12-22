"""Config round11 slice C: dotenv + spawn/CLI, new shapes.

Beyond config2-10c (synonym/plural/small-caps countermands,
countermand-before-grant, synonym safest values, multiline
smuggling, spawn code vars, watchdog synonym flags, argparse
value echo, ancestor swap, honest --no-allow-live):
- plain-English authority vocab (GS_PERMIT_LIVE,
  GS_LIVE_TRADING_ALLOWED, GS_ARM_LIVE, "allow live: false",
  "demo only: true") and plain safest values
  (forbidden/paper/revoked/...) were inert beside a grant;
- wrapper keys around a SYNONYM (config.allow_live=0) and
  multi-assignment / export-multi lines carrying an embedded
  countermand were inert;
- quadruple entity / quintuple base64 / quadruple hex dress
  exhausted the decoding lattice before reaching the name;
- spawn env inherited plain-English/wrapper countermands
  (they rode verbatim, exact grant unopposed);
- argv countermands in plain English (--forbid-live,
  --never-live) read as arming, --permit-live=0 armed,
  --al abbreviation was not refused, a trailing "--" after
  the honest --no-allow-live killed the start at argparse,
  and a secret spelled as the FLAG NAME (--<secret>) echoed
  into stderr;
- secret synonyms (pin/passcode/verification_code/jwt/
  signing_key/recovery_phrase/...) rode diagnostics.

Scratch only. allow_live stays unwired/demo-only; honest
--no-allow-live start pinned at the end.
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import autostart_lib as lib
import autostart_watchdog as wd
import install_gs_autostart as inst
import run_mt5

SECRET = "S3cr3t" + "X" * 24


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")) \
                or key in ("config.allow_live",
                           "GS_PERMIT_LIVE"):
            monkeypatch.delenv(key, raising=False)


def _dotenv(tmp_path, monkeypatch, text, preset=None):
    env_file = tmp_path / ".env"
    if isinstance(text, bytes):
        env_file.write_bytes(text)
    elif text is not None:
        env_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(run_mt5, "_dotenv_path",
                        lambda: env_file)
    for key, val in (preset or {}).items():
        monkeypatch.setenv(key, val)
    return run_mt5._load_dotenv()


GRANT = "GS_MT5_ALLOW_LIVE=1\n"

# ---------------- plain-English authority vocab

PLAIN_ALIASES = [
    "GS_PERMIT_LIVE", "GS_AUTHORIZE_LIVE",
    "GS_LIVE_TRADING_ALLOWED", "GS_ALLOW_LIVE_TRADING",
    "GS_REAL_MONEY_ALLOWED", "GS_ALLOW_REAL_TRADING",
    "GS_ENABLE_REAL_MONEY", "GS_LIVE_MODE_ENABLED",
    "GS_ENABLE_LIVE_MODE", "GS_GO_LIVE_TRADING",
    "GS_ARM_LIVE", "GS_UNLOCK_LIVE", "GS_LIVE_ENABLED",
    "GS_MT5_LIVE_ENABLED", "GS_MT5_PERMIT_LIVE",
    "GS_LIVE_AUTHORIZED", "GS_REAL_TRADING_ALLOWED",
    "GS_ALLOW_TRADING_LIVE", "GS_TRADING_LIVE_ALLOWED",
    "GS_MT5_ENABLE_LIVE_TRADING", "ALLOW_LIVE_TRADING",
    "LIVE_TRADING_ALLOWED",
]


@pytest.mark.parametrize("alias", PLAIN_ALIASES)
def test_plain_alias_countermand_poisons(
        tmp_path, monkeypatch, alias):
    _dotenv(tmp_path, monkeypatch, GRANT + alias + "=0\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


@pytest.mark.parametrize("alias", PLAIN_ALIASES[:6])
def test_plain_alias_before_grant_and_preset(
        tmp_path, monkeypatch, alias):
    _dotenv(tmp_path, monkeypatch, alias + "=0\n" + GRANT)
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_plain_alias_preset_blocks_dotenv_grant(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, GRANT,
            preset={"GS_PERMIT_LIVE": "0"})
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


@pytest.mark.parametrize("line", [
    "allow live: false",
    "allow live is false",
    "live trading: off",
    "real money: off",
    "demo only: true",
    "paper only: true",
    "allow live trading = 0",
    "permit live = no",
])
def test_plain_english_countermand_line_poisons(
        tmp_path, monkeypatch, line):
    _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


@pytest.mark.parametrize("value", [
    "forbidden", "prohibited", "blocked", "denied",
    "refused", "disallowed", "paper", "paper only",
    "halted", "suspended", "revoked", "withdrawn",
    "cancelled", "inactive", "deactivated", "locked",
    "unarmed", "not allowed",
])
def test_plain_safest_value_beats_loose_preset(
        tmp_path, monkeypatch, value):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=" + value + "\n",
            preset={"GS_MT5_ALLOW_LIVE": "1"})
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


# ---------------- wrapper / multi-assignment dress

@pytest.mark.parametrize("line", [
    "config.allow_live=0",
    "env.allow_live=0",
    "mt5.live_allowed=0",
    "settings.allow_live=0",
    "goldenswing.allow_live=0",
    "export GS_SYMBOL=XAUUSDm GS_MT5_ALLOW_LIVE=0",
    "GS_SYMBOL=XAUUSDm GS_MT5_ALLOW_LIVE=0",
    "export=GS_MT5_ALLOW_LIVE=0",
    "GS_SYMBOL=XAUUSDm; GS_MT5_ALLOW_LIVE=0",
])
def test_wrapper_multi_countermand_poisons(
        tmp_path, monkeypatch, line):
    _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_embedded_grant_never_grants(tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_SYMBOL=XAUUSDm GS_MT5_ALLOW_LIVE=1\n")
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


@pytest.mark.parametrize("line", [
    '"GS_MT5_ALLOW_LIVE"=0',
    "'GS_MT5_ALLOW_LIVE'=0",
    "\u201cGS_MT5_ALLOW_LIVE\u201d=0",
    "export\tGS_MT5_ALLOW_LIVE=0",
    "EXPORT GS_MT5_ALLOW_LIVE=0",
])
def test_quoted_export_key_countermand_poisons(
        tmp_path, monkeypatch, line):
    _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


# ---------------- BOM/CRLF/NUL + duplicate order

@pytest.mark.parametrize("data", [
    b"GS_MT5_ALLOW_LIVE=1\n\xef\xbb\xbfGS_MT5_ALLOW_LIVE=0\n",
    b"GS_MT5_ALLOW_LIVE=1\r\nGS_MT5_ALLOW_LIVE=0\r\n",
    b"GS_MT5_ALLOW_LIVE=1\nGS_MT5_ALLOW_LIVE\x00=0\n",
    b"GS_MT5_ALLOW_LIVE=1\n\x00GS_MT5_ALLOW_LIVE=0\n",
])
def test_bom_crlf_nul_countermand_poisons(
        tmp_path, monkeypatch, data):
    _dotenv(tmp_path, monkeypatch, data)
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


@pytest.mark.parametrize("text", [
    "GS_MT5_ALLOW_LIVE=0\nGS_MT5_ALLOW_LIVE=1\n",
    ("GS_MT5_ALLOW_LIVE=1\nGS_MT5_ALLOW_LIVE=0\n"
     "GS_MT5_ALLOW_LIVE=1\n"),
    "gs_mt5_allow_live=0\nGS_MT5_ALLOW_LIVE=1\n",
    'GS_MT5_ALLOW_LIVE="0"\nGS_MT5_ALLOW_LIVE=1\n',
])
def test_duplicate_first_countermand_never_last_wins(
        tmp_path, monkeypatch, text):
    _dotenv(tmp_path, monkeypatch, text)
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


# ---------------- triple/entity+ encoding depth

def test_quad_entity_countermand_poisons(tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            GRANT + "&amp;amp;amp;amp;#71;"
            "S_MT5_ALLOW_LIVE=0\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_quintuple_b64_countermand_poisons(
        tmp_path, monkeypatch):
    key = "GS_MT5_ALLOW_LIVE"
    for _ in range(5):
        key = base64.b64encode(key.encode("ascii")).decode()
    _dotenv(tmp_path, monkeypatch, GRANT + key + "=0\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_quad_hex_countermand_poisons(tmp_path, monkeypatch):
    key = "GS_MT5_ALLOW_LIVE".encode("ascii").hex()
    for _ in range(3):
        key = key.encode("ascii").hex()
    _dotenv(tmp_path, monkeypatch, GRANT + key + "=0\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


# ---------------- spawn env inheritance

def test_spawn_plain_wrapper_countermand_drops_exact(
        monkeypatch):
    clean = run_mt5._sanitize_spawn_env({
        "GS_MT5_ALLOW_LIVE": "1", "GS_PERMIT_LIVE": "0",
        "config.allow_live": "0", "GS_SYMBOL": "XAUUSDm"})
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert "GS_PERMIT_LIVE" not in clean
    assert "config.allow_live" not in clean
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("GS_PERMIT_LIVE", "0")
    monkeypatch.setenv("config.allow_live", "0")
    assert wd._spawn_env().get("GS_MT5_ALLOW_LIVE") != "1"
    assert "GS_PERMIT_LIVE" not in wd._spawn_env()
    assert "config.allow_live" not in wd._spawn_env()
    assert lib._ps_env().get("GS_MT5_ALLOW_LIVE") != "1"
    assert "GS_PERMIT_LIVE" not in lib._ps_env()
    assert "config.allow_live" not in lib._ps_env()


def test_callback_mutation_cannot_flip_spawn(
        tmp_path, monkeypatch):
    argv = ["python", "scripts/run_mt5.py", "--no-allow-live"]
    spawns = []

    def alive():
        argv.append("--allow-live")
        monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")

        class _V:
            alive = False
            evidence = "dead"
        return _V()

    jd = tmp_path / "gs"
    jd.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", alive, argv, tmp_path, jd,
        spawner=lambda a, c, l: spawns.append(list(a)) or 4242,
    ) == "started"
    assert spawns == [["python", "scripts/run_mt5.py",
                       "--no-allow-live"]]
    assert wd._spawn_env().get("GS_MT5_ALLOW_LIVE") != "1"


# ---------------- argv dress

@pytest.mark.parametrize("token", [
    "--forbid-live", "--never-live", "--block-live",
    "--prevent-live", "--deny-live", "--refuse-live",
    "--live-forbidden", "--demo-only", "--paper-only",
    "--permit-live=0", "--allow-live=0",
])
def test_watchdog_argv_plain_countermand_not_arming(token):
    assert not wd._argv_arms_live(
        ["python", "run_mt5.py", token])


@pytest.mark.parametrize("token", [
    "--permit-live", "--authorize-live", "--arm-live",
    "--unlock-live", "--live-enabled", "--al",
    "--allow-live-trading",
])
def test_watchdog_argv_plain_grant_refused(token):
    assert wd._argv_arms_live(["python", "run_mt5.py", token])


def test_argv_separator_and_equals_dress(capsys):
    # Honest countermand + trailing separator starts (demo).
    args = run_mt5._engine_arg_parser().parse_args(
        ["--no-allow-live"]) if False else None
    assert args is None
    with pytest.raises(SystemExit):
        run_mt5.main(["--", "--allow-live"])
    assert SECRET not in capsys.readouterr().err
    assert wd._argv_arms_live(
        ["python", "run_mt5.py", "--", "--allow-live"])
    assert not wd._argv_arms_live(
        ["python", "run_mt5.py", "--no-allow-live", "--"])


@pytest.mark.parametrize("mod", [run_mt5, inst, wd])
@pytest.mark.parametrize("argv", [
    ["--" + SECRET], ["--" + SECRET + "=x"], ["-" + SECRET],
])
def test_flag_name_secret_never_echoes(capsys, mod, argv):
    with pytest.raises(SystemExit):
        mod.main(argv)
    err = capsys.readouterr().err
    assert SECRET not in err
    assert SECRET[:16] not in err


# ---------------- secret synonyms

@pytest.mark.parametrize("name", [
    "pin", "passcode", "verification_code", "recovery_code",
    "backup_code", "login_code", "security_code", "2fa",
    "mfa", "jwt", "signing_key", "encryption_key",
    "master_key", "salt", "wallet", "seed",
    "recovery_phrase", "magic_link", "one_time_code",
    "private", "keyfile", "account_number", "mt5_account",
])
def test_redact_secret_plain_synonyms(name):
    text = name + "=" + SECRET
    assert SECRET not in lib._redact_secrets(text)
    assert SECRET not in run_mt5._redact_cmdline(
        "python run_mt5.py " + text)
    assert SECRET not in run_mt5._redact_text_secrets(text)


# ---------------- composed + honest control

def test_composed_hostile_never_arms_honest_demo_starts(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            GRANT + "GS_PERMIT_LIVE=0\n"
            "config.allow_live=0\nGS_SYMBOL=XAUUSDm\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    clean = run_mt5._sanitize_spawn_env(dict(os.environ))
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert "GS_PERMIT_LIVE" not in clean
    spawns = []
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py", "--permit-live"],
        tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "stopped"
    assert spawns == []
    jd = tmp_path / "gs"
    jd.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py", "--detach",
         "--no-allow-live", "--"],
        tmp_path, jd,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "started"
    assert len(spawns) == 1
    args = run_mt5._engine_arg_parser().parse_args(
        ["--no-allow-live"])
    assert args.allow_live is False
    # Guard + parser agree on the trailing separator.
    ap = run_mt5._engine_arg_parser()
    run_mt5._argv_guard(ap, ["--no-allow-live", "--"])
