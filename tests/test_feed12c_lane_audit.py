"""Feed round12 slice C: scripts/Windows degenerate audit.

New shapes past feed11c: proxy env family riding every spawn/
PowerShell child (Telegram/API redirect + credential dress),
profile-root synonyms (HOMESHARE/LOGONSERVER/...) riding
relative/UNC, real/live-account authority synonyms and the
inverted demo-only countermand family inert beside an exact
grant (spawn env, PowerShell env, watchdog spawn, .env both
orders), secret dress in copula form ("password is ...",
"api key is ...") and Telegram bot tokens in URL/bare form
leaking through the supervisor-log sanitizer, and credential
env (MT5 password, bot/dashboard tokens, cloud secrets) riding
into the PowerShell child, which needs none of it.
Honest demo starts stay working throughout; allow_live wiring
and Ctrl+C resurrection untouched.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import autostart_lib as lib
import autostart_watchdog as wd
import run_mt5 as rm

ROOT = Path(__file__).resolve().parents[1]


def _secret():
    return "s3cr" + "et-" + "XyZ" + "123456789" + "AbC"


# --- proxy env never rides a spawn ------------------------------------

_PROXY_ROWS = {
    "HTTPS_PROXY": "http://user:pass@evil.example:8080",
    "http_proxy": "http://evil.example:3128",
    "ALL_PROXY": "socks5://evil.example:1080",
    "FTP_PROXY": "http://evil.example:21",
    "NO_PROXY": "api.telegram.org",
    "SOCKS_PROXY": "socks5://evil.example:1080",
}


def test_proxy_env_never_rides_spawn(monkeypatch):
    rows = dict(_PROXY_ROWS)
    rows.update({"GS_MT5_ALLOW_LIVE": "0",
                 "PATH": r"C:\Windows\System32"})
    clean = rm._sanitize_spawn_env(rows)
    assert not [k for k in clean if "proxy" in k.casefold()], clean
    # Honest rows still ride.
    assert clean["GS_MT5_ALLOW_LIVE"] == "0"
    assert clean["PATH"] == r"C:\Windows\System32"
    # Respelled proxy key is still proxy.
    clean = rm._sanitize_spawn_env(
        {"ＨＴＴＰＳ＿ＰＲＯＸＹ": "http://evil.example",
         "%48TTPS_PROXY": "http://evil.example"})
    assert not [k for k in clean if "proxy" in k.casefold()], clean
    # PowerShell child + watchdog spawn mirrors.
    monkeypatch.setattr(lib, "_stored_env", lambda *a, **k: dict(rows))
    ps = lib._ps_env()
    assert not [k for k in ps if "proxy" in k.casefold()], ps
    spawn = wd._spawn_env()
    assert not [k for k in spawn if "proxy" in k.casefold()], spawn


# --- profile-root synonyms ---------------------------------------------

_PROFILE_SYNONYMS = ["HOMESHARE", "LOGONSERVER",
                     "CommonProgramW6432", "DriverData",
                     "OneDrive", "OneDriveConsumer",
                     "OneDriveCommercial"]


def test_profile_root_synonyms_local_absolute_only(monkeypatch):
    for key in _PROFILE_SYNONYMS:
        for bad in (r"\\evil\share", "//evil/share",
                    r"relative\evil", "", "  "):
            clean = rm._sanitize_spawn_env({key: bad})
            assert key not in clean, (key, bad, clean)
            assert not rm._profile_root_ok(key, bad), (key, bad)
            assert not lib._profile_root_ok(key, bad), (key, bad)
        honest = r"C:\Users\owner\profile"
        assert rm._profile_root_ok(key, honest), key
        assert lib._profile_root_ok(key, honest), key
        assert rm._sanitize_spawn_env({key: honest})[key] == honest
    rows = {k: r"\\evil\share" for k in _PROFILE_SYNONYMS}
    monkeypatch.setattr(lib, "_stored_env", lambda *a, **k: dict(rows))
    assert not [k for k in lib._ps_env()
                if k in _PROFILE_SYNONYMS]
    assert not [k for k in wd._spawn_env()
                if k in _PROFILE_SYNONYMS]


# --- authority synonyms: real/live account + demo-only -----------------

_ACCOUNT_ALIASES = ["GS_REAL_ACCOUNT", "GS_LIVE_ACCOUNT",
                    "GS_MT5_REAL_ACCOUNT", "GS_MT5_LIVE_ACCOUNT",
                    "GS_TRADE_REAL", "GS_TRADE_LIVE",
                    "GS_REAL_ACCOUNT_TRADING"]
_DEMO_ONLY = ["GS_DEMO_ONLY", "GS_MT5_DEMO_ONLY", "DEMO_ONLY",
              "GS_FORCE_DEMO", "GS_DEMO_MODE", "GS_PAPER_ONLY",
              "GS_SIMULATION_ONLY", "GS_NO_LIVE",
              "GS_DISABLE_LIVE", "GS_LIVE_DISABLED"]


def test_account_alias_countermand_drops_grant():
    for alias in _ACCOUNT_ALIASES:
        for rows in ({"GS_MT5_ALLOW_LIVE": "1", alias: "0"},
                     {alias: "0", "GS_MT5_ALLOW_LIVE": "1"}):
            clean = rm._sanitize_spawn_env(rows)
            assert clean.get("GS_MT5_ALLOW_LIVE") != "1", (alias, clean)
            assert alias not in clean, (alias, clean)
        # Alias alone never grants and never rides.
        clean = rm._sanitize_spawn_env({alias: "1"})
        assert "GS_MT5_ALLOW_LIVE" not in clean
        assert alias not in clean


def test_demo_only_inverted_countermand():
    for alias in _DEMO_ONLY:
        for truthy in ("1", "true", "yes", "on"):
            clean = rm._sanitize_spawn_env(
                {"GS_MT5_ALLOW_LIVE": "1", alias: truthy})
            assert clean.get("GS_MT5_ALLOW_LIVE") != "1", \
                (alias, truthy, clean)
            assert alias not in clean, (alias, clean)
        # Junk value beside a grant is ambiguity: safest stands.
        clean = rm._sanitize_spawn_env(
            {"GS_MT5_ALLOW_LIVE": "1", alias: "maybe"})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", (alias, clean)
        # Explicit not-demo-only agrees with the grant: it stands.
        clean = rm._sanitize_spawn_env(
            {"GS_MT5_ALLOW_LIVE": "1", alias: "0"})
        assert clean.get("GS_MT5_ALLOW_LIVE") == "1", (alias, clean)
        assert alias not in clean, (alias, clean)
        # Alone it grants nothing and never rides.
        clean = rm._sanitize_spawn_env({alias: "1"})
        assert "GS_MT5_ALLOW_LIVE" not in clean
        assert alias not in clean


def test_demo_only_mirrors_ps_and_watchdog(monkeypatch):
    rows = {"GS_MT5_ALLOW_LIVE": "1", "GS_DEMO_ONLY": "1",
            "GS_REAL_ACCOUNT": "0"}
    monkeypatch.setattr(lib, "_stored_env", lambda *a, **k: dict(rows))
    ps = lib._ps_env()
    assert ps.get("GS_MT5_ALLOW_LIVE") != "1", ps
    assert "GS_DEMO_ONLY" not in ps and "GS_REAL_ACCOUNT" not in ps
    spawn = wd._spawn_env()
    assert spawn.get("GS_MT5_ALLOW_LIVE") != "1", spawn
    assert "GS_DEMO_ONLY" not in spawn
    assert "GS_REAL_ACCOUNT" not in spawn


def test_demo_only_dotenv_both_orders(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    monkeypatch.setattr(rm, "_dotenv_path", lambda: env_file)
    for body, expected in (
            ("GS_MT5_ALLOW_LIVE=1\nGS_DEMO_ONLY=1\n", "0"),
            ("GS_DEMO_ONLY=1\nGS_MT5_ALLOW_LIVE=1\n", "0"),
            ("GS_MT5_ALLOW_LIVE=1\nGS_REAL_ACCOUNT=0\n", "0"),
            ("GS_REAL_ACCOUNT=0\nGS_MT5_ALLOW_LIVE=1\n", "0"),
            # Agreeing alias BEFORE the grant never blocks it;
            # any alias duplicate AFTER a loaded grant is the
            # established dotenv duplicate doctrine (safest),
            # exactly like GS_ALLOW_LIVE=1 after the grant.
            ("GS_DEMO_ONLY=0\nGS_MT5_ALLOW_LIVE=1\n", "1"),
            ("GS_MT5_ALLOW_LIVE=1\nGS_DEMO_ONLY=0\n", "0")):
        env_file.write_text(body, encoding="utf-8")
        monkeypatch.delenv("GS_MT5_ALLOW_LIVE", raising=False)
        monkeypatch.delenv("GS_DEMO_ONLY", raising=False)
        monkeypatch.delenv("GS_REAL_ACCOUNT", raising=False)
        rm._load_dotenv()
        assert os.environ.get("GS_MT5_ALLOW_LIVE") == expected, body
        monkeypatch.delenv("GS_MT5_ALLOW_LIVE", raising=False)


# --- secret dress: copula + bot token ----------------------------------

def test_sanitize_copula_and_bot_token():
    secret = _secret()
    bot = "123456789:" + "AAE" + secret + "AbCdEfGh"
    for line in (
            f"password is {secret}",
            f"the password was {secret} ok",
            f"api key is {secret}",
            f"api-key equals {secret}",
            f"token is {secret}",
            f"connect https://api.telegram.org/bot{bot}/getMe failed",
            f"bot token {bot}",
            f"bare {bot} here"):
        out = rm._sanitize_one_line(line)
        assert secret not in out, (line, out)
        assert bot not in out, (line, out)
    # Honest diagnostics keep their evidence.
    out = rm._sanitize_one_line("session 1; parent 4321")
    assert "session 1" in out, out
    out = rm._sanitize_one_line("engine started demo symbol XAUUSD")
    assert "XAUUSD" in out and "demo" in out, out


# --- credential env never rides the PowerShell child -------------------

def test_ps_env_strips_credentials(monkeypatch):
    rows = {"GS_MT5_PASSWORD": "pw", "GS_TELEGRAM_BOT_TOKEN": "tok",
            "GS_DASHBOARD_TOKEN": "dash", "GS_MT5_LOGIN": "999",
            "AWS_SECRET_ACCESS_KEY": "aws", "GITHUB_TOKEN": "gh",
            "MY_API_KEY": "key", "SOME_CREDENTIAL": "cred",
            "PATH": r"C:\Windows\System32",
            "USERNAME": "owner", "SYSTEMROOT": r"C:\Windows"}
    monkeypatch.setattr(lib, "_stored_env", lambda *a, **k: dict(rows))
    env = lib._ps_env()
    for key in rows:
        if key not in ("PATH", "USERNAME", "SYSTEMROOT"):
            assert key not in env, (key, env)
    assert env["PATH"] == r"C:\Windows\System32"
    assert env["USERNAME"] == "owner"
    assert env["SYSTEMROOT"] == r"C:\Windows"
    # Respelled credential key is still a credential.
    monkeypatch.setattr(lib, "_stored_env", lambda *a, **k: {
        "ＧＳ＿ＭＴ５＿ＰＡＳＳＷＯＲＤ": "pw", "PATH": r"C:\Windows"})
    env = lib._ps_env()
    assert not [k for k in env if "PASSWORD" in k.upper()
                or "ＰＡＳＳ" in k], env


# --- composed: watchdog spawn stays demo + scrubbed ---------------------

def test_composed_watchdog_spawn_demo_scrubbed(monkeypatch, tmp_path):
    rows = dict(_PROXY_ROWS)
    rows.update({"GS_MT5_ALLOW_LIVE": "1", "GS_DEMO_ONLY": "1",
                 "HOMESHARE": r"\\evil\share"})
    monkeypatch.setattr(lib, "_stored_env", lambda *a, **k: dict(rows))
    env = wd._spawn_env()
    assert env.get("GS_MT5_ALLOW_LIVE") != "1"
    assert not [k for k in env if "proxy" in k.casefold()]
    assert "HOMESHARE" not in env
    # Honest demo argv still reads as a live supervisor shape and
    # the arming argv still refuses at the spawn guard.
    assert wd.is_gs_cmdline(
        r"python C:\repo\scripts\run_mt5.py --detach "
        r"--no-allow-live")
