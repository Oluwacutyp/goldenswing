"""Feed round13 slice C: scripts/Windows homoglyph/tag/base32 audit.

Uppercase Cyrillic/Greek confusables were inert beside an exact
grant (only lowercase twins folded): a GS_DEM<CYRILLIC O>_ONLY=1
countermand, an HTTPS_<CYRILLIC ER>ROXY proxy and a homoglyph
APPDATA UNC root all rode spawns/PowerShell.  Invisible-tag and
variation-selector profile twins rode too.  Base32 dress (key,
phrase value, argv flag) was not decoded at all, so a base32
countermand/phrase was inert beside the grant.  Homoglyph secret
keywords leaked through the log sanitizer, and homoglyph/tag
duplicate JSON keys read as distinct identity keys.
Honest exact grant/demo/PATH/profile/token_count survive.
"""
import base64
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import autostart_lib as lib
import autostart_watchdog as wd
import run_mt5 as rm

# Uppercase confusables: Cyrillic A/O/ER/IE, Greek Alpha.
CYR_A, CYR_O, CYR_ER, CYR_IE = "\u0410", "\u041e", "\u0420", "\u0415"
GR_A = "\u0391"
TAG = "\U000e0061"          # invisible language tag
VS = "\ufe0f"               # variation selector
BIDI = "\u202e"


def _b32(text):
    return base64.b32encode(text.encode()).decode().rstrip("=")


def _secret():
    return "s3cr" + "et-" + "XyZ" + "123456789" + "AbC"


# --- uppercase-confusable countermands stand ---------------------------

def test_upper_confusable_countermand_drops_grant():
    for key, val in (
            (f"GS_MT5_{CYR_A}LLOW_LIVE", "0"),
            (f"GS_MT5_ALLOW_LIV{CYR_IE}", "0"),
            (f"GS_MT5_{GR_A}LLOW_LIVE", "0"),
            (f"GS_DEM{CYR_O}_ONLY", "1"),
            (f"GS_N{CYR_O}_LIVE", "1"),
            (f"GS_MT5_ALLOW_LIVE{TAG}", "0"),
            (f"GS_MT5_ALLOW_LIVE{VS}", "0"),
            (f"GS_DEMO_ONLY{BIDI}", "1")):
        clean = rm._sanitize_spawn_env(
            {"GS_MT5_ALLOW_LIVE": "1", key: val})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", (key, clean)
        assert key not in clean, (key, clean)
    # Honest exact grant alone still stands; agreeing falsy
    # demo-only homoglyph does not block it.
    clean = rm._sanitize_spawn_env({"GS_MT5_ALLOW_LIVE": "1"})
    assert clean["GS_MT5_ALLOW_LIVE"] == "1"
    clean = rm._sanitize_spawn_env(
        {"GS_MT5_ALLOW_LIVE": "1", f"GS_DEM{CYR_O}_ONLY": "0"})
    assert clean["GS_MT5_ALLOW_LIVE"] == "1", clean


def test_upper_confusable_proxy_credential_profile_never_ride(
        monkeypatch):
    rows = {f"HTTPS_{CYR_ER}ROXY": "http://evil.example",
            f"GS_MT5_{CYR_ER}ASSWORD": "pw",
            f"{CYR_A}PPDATA": r"\\evil\share",
            f"USER{CYR_ER}ROFILE": r"\\evil\share",
            f"APPDATA{TAG}": r"\\evil\share",
            f"LOCALAPPDATA{VS}": r"relative\evil",
            "PATH": r"C:\Windows\System32",
            "APPDATA": r"C:\Users\owner\AppData\Roaming"}
    clean = rm._sanitize_spawn_env(rows)
    for key in rows:
        if key not in ("PATH", "APPDATA"):
            assert key not in clean, (key, clean)
    assert clean["PATH"] == r"C:\Windows\System32"
    # Conflicting APPDATA twins drop both sides (no pick);
    # the honest root alone rides.
    assert "APPDATA" not in clean, clean
    honest = rm._sanitize_spawn_env(
        {"APPDATA": r"C:\Users\owner\AppData\Roaming"})
    assert honest["APPDATA"] == r"C:\Users\owner\AppData\Roaming"
    for key in (f"{CYR_A}PPDATA", f"APPDATA{TAG}",
                f"LOCALAPPDATA{VS}"):
        assert not rm._profile_root_ok(key, r"\\evil\share"), key
        assert not lib._profile_root_ok(key, r"\\evil\share"), key
    monkeypatch.setattr(lib, "_stored_env", lambda *a, **k: dict(rows))
    for env in (lib._ps_env(), wd._spawn_env()):
        for key in rows:
            if key not in ("PATH", "APPDATA"):
                assert key not in env, (key, env)
        assert env["PATH"] == r"C:\Windows\System32"


# --- base32 dress: countermand / phrase / argv -------------------------

def test_base32_countermand_and_phrase_stand():
    for key, val in ((_b32("GS_MT5_ALLOW_LIVE"), "0"),
                     (_b32("GS_DEMO_ONLY"), "1"),
                     (_b32("GS_NO_LIVE"), "1")):
        clean = rm._sanitize_spawn_env(
            {"GS_MT5_ALLOW_LIVE": "1", key: val})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", (key, clean)
        assert key not in clean, (key, clean)
    # Base32 / homoglyph phrase dissent in a note row.
    for note in (_b32("live trading is off"),
                 _b32("demo only"),
                 "live trading is \u043eff",
                 "dem\u043e only"):
        clean = rm._sanitize_spawn_env(
            {"GS_MT5_ALLOW_LIVE": "1", "GS_NOTE": note})
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", (note, clean)
        assert "GS_NOTE" not in clean, (note, clean)
    # Honest base32 note (no dissent) rides beside a demo row.
    clean = rm._sanitize_spawn_env(
        {"GS_MT5_ALLOW_LIVE": "0", "GS_NOTE": _b32("hello world")})
    assert clean["GS_MT5_ALLOW_LIVE"] == "0", clean


def test_base32_and_homoglyph_argv_arms():
    assert wd._argv_arms_live(["--" + _b32("allow-live")])
    assert wd._argv_arms_live(
        ["--" + _b32("demo-only") + "=false"])
    assert wd._argv_arms_live([f"--dem{CYR_O}-only=false"])
    assert wd._argv_arms_live([f"GS_MT5_{CYR_A}LLOW_LIVE=1"])
    assert wd._argv_arms_live([_b32("GS_MT5_ALLOW_LIVE") + "=1"])
    # Countermands never arm, in any dress.
    assert not wd._argv_arms_live(["--no-allow-live"])
    assert not wd._argv_arms_live([f"--dem{CYR_O}-only=true"])
    assert not wd._argv_arms_live(["--" + _b32("demo-only")])


def test_dotenv_confusable_and_base32_both_orders(tmp_path,
                                                  monkeypatch):
    env_file = tmp_path / ".env"
    monkeypatch.setattr(rm, "_dotenv_path", lambda: env_file)
    bodies = (
        f"GS_MT5_ALLOW_LIVE=1\nGS_DEM{CYR_O}_ONLY=1\n",
        f"GS_DEM{CYR_O}_ONLY=1\nGS_MT5_ALLOW_LIVE=1\n",
        f"GS_MT5_ALLOW_LIVE=1\n{_b32('GS_DEMO_ONLY')}=1\n",
        f"{_b32('GS_DEMO_ONLY')}=1\nGS_MT5_ALLOW_LIVE=1\n",
        "GS_MT5_ALLOW_LIVE=1\nGS_NOTE="
        + _b32("live trading is off") + "\n")
    saved = dict(os.environ)
    try:
        for body in bodies:
            env_file.write_text(body, encoding="utf-8")
            for name in list(os.environ):
                if name.startswith(("GS_", "MT5_")):
                    del os.environ[name]
            rm._load_dotenv()
            assert os.environ.get("GS_MT5_ALLOW_LIVE") == "0", body
    finally:
        os.environ.clear()
        os.environ.update(saved)


# --- secrets: homoglyph keyword never leaks ----------------------------

def test_homoglyph_secret_keyword_redacted():
    secret = _secret()
    for line in (f"{CYR_ER}ASSWORD={secret}",
                 f"passw\u043erd={secret}",
                 f"t\u043eken is {secret}",
                 f"pass{BIDI}word={secret}",
                 f"api{TAG}key={secret}"):
        out = rm._sanitize_one_line(line)
        assert secret not in out, (line, out)
        out = rm._redact_cmdline(f"python run_mt5.py {line}")
        assert secret not in out, (line, out)
    # Honest diagnostics survive whole.
    out = rm._sanitize_one_line("token_count=42 session 1 XAUUSD")
    assert "token_count=42" in out and "XAUUSD" in out, out


# --- duplicate-key JSON: homoglyph/tag twins refuse --------------------

def test_json_duplicate_twin_keys_refuse():
    for text in ('{"pid": 1, "p\u0456d": 2}',
                 '{"pid": 1, "pid' + TAG + '": 2}',
                 '{"ProcessId": 1, "Process\u0406d": 2}',
                 '{"run_id": "a", "run' + BIDI + '_id": "b"}',
                 '{"allow_live": 0, "allow_liv' + CYR_IE.lower()
                 + '": 1}'):
        for loader in (rm._loads_no_dup, wd._loads_no_dup):
            with pytest.raises(ValueError):
                loader(text)
    # Honest distinct keys still load.
    assert rm._loads_no_dup('{"pid": 1, "run_id": "x"}') == {
        "pid": 1, "run_id": "x"}
    assert wd._loads_no_dup('{"ProcessId": 1, "CommandLine": "x"}')


# --- composed: watchdog spawn + demo argv ------------------------------

def test_composed_watchdog_spawn_scrubbed(monkeypatch):
    rows = {"GS_MT5_ALLOW_LIVE": "1",
            f"GS_DEM{CYR_O}_ONLY": "1",
            f"HTTPS_{CYR_ER}ROXY": "http://evil.example",
            f"{CYR_A}PPDATA": r"\\evil\share",
            "GS_NOTE": _b32("live trading is off"),
            "PATH": r"C:\Windows\System32"}
    monkeypatch.setattr(lib, "_stored_env", lambda *a, **k: dict(rows))
    env = wd._spawn_env()
    assert env.get("GS_MT5_ALLOW_LIVE") != "1", env
    assert not [k for k in env if "proxy" in k.casefold()
                or CYR_ER in k], env
    assert f"{CYR_A}PPDATA" not in env and "GS_NOTE" not in env
    assert env["PATH"] == r"C:\Windows\System32"
    assert wd.is_gs_cmdline(
        r"python C:\repo\scripts\run_mt5.py --detach "
        r"--no-allow-live")
