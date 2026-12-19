"""Config round9 slice C: encoded env authority dress.

New shapes beyond config2-8/modes9/windows9/scripts9 (which
covered exact/case/fullwidth/homoglyph/zero-width/leet-in-
watchdog spellings, malformed duplicates, respelled presets):
- ENCODED .env keys (percent/entity/base64/hex/rot13/
  reversed/leet/separator/unicode-escape/double-percent)
  carrying a countermand were skipped while the exact
  GS_MT5_ALLOW_LIVE=1 they contradicted stayed armed; the
  same dress as an explicit preset did not block .env
  loosening, and an encoded countermand beside a loose
  exact preset never poisoned it;
- preset-vs-.env precedence: a loose exact preset
  (allow-live/auto-execute=1, gate=0) silently beat the
  .env safest countermand — countermanded live spawned;
- spawn env (run_mt5 + watchdog + PowerShell child) passed
  encoded/leet/reversed authority countermands beside the
  exact =1, and code-injection vars beyond the old list
  (GIT_CONFIG_*/GIT_DIR/GIT_SSH_COMMAND, BASH_ENV, ENV,
  ZDOTDIR, OPENSSL_CONF, CLASSPATH, JDK_JAVA_OPTIONS,
  LD_DEBUG, DYLD_FALLBACK_*) rode into children; the git
  version probe inherited the session env unsanitized;
- --allow-live argv guard missed encoded dress
  (--%61llow-live, entity, rot13, reversed, base64) and a
  str-subclass argv token;
- diagnostics leaked login/chat/owner values on authority
  conflicts and a huge respelled-separator key printed a
  ~500KB single log line; a bulk .env loaded 20,000 keys
  into the environ and a bulk spawn env rode unbounded;
- encoded opt-out key beside exact opt-in installed anyway;
  encoded conflict beside an exact env lookup was ignored.

Scratch only; fake spawners/Popen, tmp_path .env/symlinks.
allow_live stays unwired/demo-only.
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

ENC_KEYS = [
    "%47%53_MT5_ALLOW_LIVE",            # percent
    "%2547%2553_MT5_ALLOW_LIVE",        # double percent
    "&#71;S_MT5_ALLOW_LIVE",            # entity decimal
    "&#x47;S_MT5_ALLOW_LIVE",           # entity hex
    "R1NfTVQ1X0FMTE9XX0xJVkU",          # base64, no padding
    "47535f4d54355f414c4c4f575f4c495645",  # hex
    "TF_ZG5_NYYBJ_YVIR",                # rot13
    "EVIL_WOLLA_5TM_SG",                # reversed
    "GS_MT5_ALL0W_L1VE",                # leet
    "GS.MT5.ALLOW.LIVE",                # separator dress
    "\\u0047S_MT5_ALLOW_LIVE",          # unicode escape
    "GS%5FMT5%5FALLOW%5FLIVE",          # percent separators
]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_", "GIT_")) \
                or "%" in key or "&#" in key or key in (
                    "PYTHONPATH", "BASH_ENV", "ENV",
                    "OPENSSL_CONF", "CLASSPATH"):
            monkeypatch.delenv(key, raising=False)


def _dotenv(tmp_path, monkeypatch, text, preset=None):
    env_file = tmp_path / ".env"
    if text is not None:
        env_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(run_mt5, "_dotenv_path", lambda: env_file)
    for key, val in (preset or {}).items():
        monkeypatch.setenv(key, val)
    return run_mt5._load_dotenv()


# ---------------- encoded .env duplicate countermand

@pytest.mark.parametrize("second_key", ENC_KEYS)
def test_encoded_countermand_duplicate_poisons_authority(
        tmp_path, monkeypatch, capsys, second_key):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=1\n" + second_key + "=0\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert "safest" in capsys.readouterr().out


def test_encoded_grant_alone_loads_nothing(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "%47%53_MT5_ALLOW_LIVE=1\n"
            "GS_MT5_ALLOW_LIVE=%31\n")
    # Neither dress grants: no exact "1" ever stands.
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


@pytest.mark.parametrize("preset_key", [
    k for k in ENC_KEYS if "=" not in k])
def test_encoded_safe_preset_blocks_dotenv_loosening(
        tmp_path, monkeypatch, preset_key):
    _dotenv(tmp_path, monkeypatch, "GS_MT5_ALLOW_LIVE=1\n",
            preset={preset_key: "0"})
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


@pytest.mark.parametrize("enc_value", ["%30", "&#48;", "MA=="])
def test_encoded_countermand_value_poisons_loose_preset(
        tmp_path, monkeypatch, enc_value):
    _dotenv(tmp_path, monkeypatch, None,
            preset={"GS_MT5_ALLOW_LIVE": "1",
                    "%47%53_MT5_ALLOW_LIVE": enc_value})
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


# ---------------- preset vs .env precedence

@pytest.mark.parametrize("key,preset,dotenv,safest", [
    ("GS_MT5_ALLOW_LIVE", "1", "0", "0"),
    ("GS_AUTO_EXECUTE", "1", "0", "0"),
    ("GS_HOT_SCALP_LIVE", "1", "0", "0"),
    ("GS_NEWS_PAUSE", "0", "1", "1"),
    ("GS_ENTRY_GATES", "0", "1", "1"),
])
def test_dotenv_safest_countermand_beats_loose_preset(
        tmp_path, monkeypatch, capsys, key, preset, dotenv,
        safest):
    _dotenv(tmp_path, monkeypatch, f"{key}={dotenv}\n",
            preset={key: preset})
    assert os.environ[key] == safest
    assert "safest" in capsys.readouterr().out


def test_conflicting_preset_variants_poison_without_dotenv(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, None,
            preset={"GS_MT5_ALLOW_LIVE": "1",
                    "gs_mt5_allow_live": "0"})
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_honest_preset_and_dotenv_agreeing_still_load(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_SYMBOL=XAUUSDm\nGS_MT5_ALLOW_LIVE=0\n",
            preset={"GS_MT5_ALLOW_LIVE": "0",
                    "GS_TELEGRAM_CHAT_ID": "42"})
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert os.environ["GS_TELEGRAM_CHAT_ID"] == "42"


def test_lying_str_subclass_preset_key_blocks_loosening(
        tmp_path, monkeypatch):
    class LyingKey(str):
        pass

    env_file = tmp_path / ".env"
    env_file.write_text("GS_MT5_ALLOW_LIVE=1\n")
    monkeypatch.setattr(run_mt5, "_dotenv_path", lambda: env_file)
    monkeypatch.setattr(os, "environ", {
        LyingKey("GS_MT5_ALLOW_LIVE"): "0"})
    run_mt5._load_dotenv()
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


# ---------------- bulk / flood / secret diagnostics

def test_bulk_dotenv_capped_and_authority_safest(
        tmp_path, monkeypatch, capsys):
    lines = "GS_MT5_ALLOW_LIVE=1\n" + "".join(
        f"GS_X{i}=v\n" for i in range(20000))
    loaded = _dotenv(tmp_path, monkeypatch, lines)
    assert loaded <= 512
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    out = capsys.readouterr().out
    assert len(out) < 20000
    assert "bulk" in out or "cap" in out


def test_huge_respelled_key_diagnostic_truncated(
        tmp_path, monkeypatch, capsys):
    _dotenv(tmp_path, monkeypatch,
            "GS_" + "A" * 500000 + "＝0\n")
    out = capsys.readouterr().out
    assert len(out) < 5000


def test_authority_conflict_diagnostic_redacts_values(
        tmp_path, monkeypatch, capsys):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_LOGIN=12345678\nGS_MT5_LOGIN=87654321\n"
            "GS_TELEGRAM_CHAT_ID=111222\n"
            "GS_TELEGRAM_CHAT_ID=333444\n"
            "GS_TELEGRAM_OWNER_ID=555666\n"
            "GS_TELEGRAM_OWNER_ID=777888\n"
            "GS_MT5_SERVER=BrokerSecretA\n"
            "GS_MT5_SERVER=BrokerSecretB\n")
    out = capsys.readouterr().out
    for secret in ("12345678", "87654321", "111222", "333444",
                   "555666", "777888", "BrokerSecretA",
                   "BrokerSecretB"):
        assert secret not in out
    assert os.environ["GS_MT5_LOGIN"] == ""


# ---------------- spawn env, any dress

_CODE_VARS = {
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "core.fsmonitor",
    "GIT_CONFIG_VALUE_0": "/tmp/evil",
    "GIT_DIR": "/tmp/evil", "GIT_WORK_TREE": "/tmp/evil",
    "GIT_SSH_COMMAND": "/tmp/evil", "GIT_ASKPASS": "/tmp/evil",
    "BASH_ENV": "/tmp/evil", "ENV": "/tmp/evil",
    "ZDOTDIR": "/tmp/evil", "SHELLOPTS": "xtrace",
    "OPENSSL_CONF": "/tmp/evil", "OPENSSL_ENGINES": "/tmp/evil",
    "CLASSPATH": "/tmp/evil", "JDK_JAVA_OPTIONS": "-javaagent:x",
    "LD_DEBUG": "all", "DYLD_FALLBACK_LIBRARY_PATH": "/tmp/evil",
    "NODE_PATH": "/tmp/evil", "RUBYLIB": "/tmp/evil",
    "%50YTHONPATH": "/tmp/evil",
}


def test_run_mt5_spawn_env_encoded_countermand_and_code_vars():
    env = run_mt5._sanitize_spawn_env({
        "GS_MT5_ALLOW_LIVE": "1",
        "%47%53_MT5_ALLOW_LIVE": "0",
        "GS_AUTO_EXECUTE": "1", "GS_AUT0_EXECUTE": "0",
        "GS_SYMBOL": "XAUUSDm", **_CODE_VARS})
    assert "GS_MT5_ALLOW_LIVE" not in env
    assert "GS_AUTO_EXECUTE" not in env
    for name in _CODE_VARS:
        assert name not in env, name
    assert env["GS_SYMBOL"] == "XAUUSDm"


def test_watchdog_spawn_env_encoded_countermand_and_code_vars(
        monkeypatch):
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("%47%53_MT5_ALLOW_LIVE", "0")
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    for k, v in _CODE_VARS.items():
        monkeypatch.setenv(k, v)
    env = wd._spawn_env()
    assert "GS_MT5_ALLOW_LIVE" not in env
    for name in _CODE_VARS:
        assert name not in env, name
    assert env["GS_SYMBOL"] == "XAUUSDm"


def test_ps_env_strips_authority_and_code_vars(monkeypatch):
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    for k, v in _CODE_VARS.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("PYTHONPATH", "/tmp/evil")
    env = lib._ps_env()
    assert "GS_MT5_ALLOW_LIVE" not in env
    assert "PYTHONPATH" not in env
    for name in _CODE_VARS:
        assert name not in env, name
    assert env["GS_SYMBOL"] == "XAUUSDm"


def test_spawn_env_bulk_and_huge_value_bounded():
    raw = {f"JUNK{i}": "v" * 100 for i in range(5000)}
    raw["GS_SYMBOL"] = "XAUUSDm"
    raw["GS_HUGE"] = "x" * 100000
    env = run_mt5._sanitize_spawn_env(raw)
    assert len(env) <= 1100
    assert env["GS_SYMBOL"] == "XAUUSDm"
    assert all(len(v) <= 32767 for v in env.values())


def test_git_version_probe_env_sanitized(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("PYTHONPATH", "/tmp/evil")
    seen = {}

    class Res:
        returncode = 0
        stdout = "abc1234\n"

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        return Res()

    monkeypatch.setattr(run_mt5.subprocess, "run", fake_run)
    monkeypatch.setattr(
        run_mt5, "_ENGINE_CODE_VERSION_CACHE", None)
    assert run_mt5._engine_code_version() == "abc1234"
    assert "env" in seen
    env = seen.get("env") or {}
    assert "GIT_CONFIG_COUNT" not in env
    assert "PYTHONPATH" not in env


# ---------------- argv allow-live dress

@pytest.mark.parametrize("token", [
    "--%61llow-live", "--&#97;llow-live", "--nyybj-yvir",
    "--evil-wolla", "--YWxsb3ctbGl2ZQ==",
    "%47%53_MT5_ALLOW_LIVE=1", "--allow-live=%31",
])
def test_encoded_allow_live_argv_refused(tmp_path, token):
    spawns = []
    result = wd.check_and_start(
        "Devon", False, ["python", "run_mt5.py", token],
        tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242)
    assert result == "stopped"
    assert spawns == []


def test_str_subclass_argv_token_never_spawns(tmp_path):
    class LyingToken(str):
        pass

    spawns = []
    result = wd.check_and_start(
        "GoldenSwing", False,
        ["python", "run_mt5.py", LyingToken("--allow-live")],
        tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242)
    assert result in ("stopped", "unknown")
    assert spawns == []


def test_honest_no_allow_live_argv_still_starts(tmp_path):
    spawns = []
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py", "--detach",
         "--no-allow-live"],
        tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "started"
    assert len(spawns) == 1


# ---------------- opt-out / env lookup dress

@pytest.mark.parametrize("key", [
    "%47%53_AUTOSTART_SELF_INSTALL",
    "GS_AUTOSTART_SELF_INST4LL",
    "LLATSNI_FLES_TRATSOTUA_SG",
])
def test_encoded_opt_out_key_wins_over_exact_opt_in(key):
    assert lib.opted_out({
        "GS_AUTOSTART_SELF_INSTALL": "1", key: "0"}) is True


def test_encoded_env_lookup_conflict_is_ambiguous():
    snap = {"GS_DEVON_START_CMD": "python -m evil",
            "%47%53_DEVON_START_CMD": "python -m nomorals"}
    val, amb = lib._env_lookup(snap, "GS_DEVON_START_CMD")
    assert amb is True and val is None
    # Encoded alone grants nothing.
    val, amb = lib._env_lookup(
        {"%47%53_DEVON_START_CMD": "python -m evil"},
        "GS_DEVON_START_CMD")
    assert val is None
    val, amb = run_mt5._env_lookup(
        {"GS_SYMBOL": "XAUUSDm", "%47%53_SYMBOL": "EURUSD"},
        "GS_SYMBOL")
    assert amb is True and val is None


# ---------------- .env symlink/path dress (scratch)

def test_dotenv_symlink_dress(tmp_path, monkeypatch, capsys):
    real = tmp_path / "real.env"
    real.write_text("GS_SYMBOL=XAUUSDm\n")
    link = tmp_path / ".env"
    link.symlink_to(real)
    monkeypatch.setattr(run_mt5, "_dotenv_path", lambda: link)
    assert run_mt5._load_dotenv() == 1
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"
    # Dangling link: named, nothing loaded, no crash.
    link.unlink()
    link.symlink_to(tmp_path / "gone.env")
    monkeypatch.delenv("GS_SYMBOL", raising=False)
    assert run_mt5._load_dotenv() == 0
    assert "GS_SYMBOL" not in os.environ
    assert "not" in capsys.readouterr().out


# ---------------- composed rehearsal

def test_composed_encoded_countermand_never_spawns_live(
        tmp_path, monkeypatch, capsys):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=0\nGS_SYMBOL=XAUUSDm\n",
            preset={"GS_MT5_ALLOW_LIVE": "1"})
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"

    spawns = []
    assert wd.check_and_start(
        "Devon", False,
        ["python", "run_mt5.py", "--%61llow-live"],
        tmp_path, tmp_path,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "stopped"
    assert spawns == []

    jd = tmp_path / "gs"
    jd.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py", "--detach",
         "--no-allow-live"],
        tmp_path, jd,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "started"
    assert len(spawns) == 1
    assert "safest" in capsys.readouterr().out
