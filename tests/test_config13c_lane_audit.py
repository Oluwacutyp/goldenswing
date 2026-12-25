"""Config round13 slice C: dotenv/spawn/scripts env.

Encoded dissent, confusable/invisible keys and flags,
generator/lying environ, callback rebinding, encoded
secret dress, numeric hairs:

- atbash / spaced-chunk / short-base64 dissent and the
  plain phrases "kill switch on" / "authorization
  revoked" were inert beside GS_MT5_ALLOW_LIVE=1 in
  .env (either order, comment/quoted/export/container,
  preset) and riding spawn env, while negations
  ("not demo-only", "kill switch off") falsely disarmed;
- Cherokee/Armenian confusable, concatenated and
  kill-switch/authorization authority keys never
  poisoned; duplicate encoded keys must safest-win;
- watchdog grant-claim dress --kill-switch=off /
  --authorization-revoked=false / --not-demo-only /
  --no-allow-live=off did not refuse;
- a stdout callback rebinding the safest table and
  phrase regex mid-load re-armed the grant; an evil
  cfg setter ignoring allow_live=False armed;
- session values and encoded/confusable secret phrases
  rode spawn env and leaked the redactors whole, while
  honest pin_bar/token_count/fencing_token/sweep_index/
  session_* names must survive;
- underscore/unicode-digit env thresholds parsed as
  numbers; Fraction/Decimal/huge-int/1e400 refuse.

Scratch only. allow_live stays demo-gated; honest demo
start pinned at the end.
"""
from __future__ import annotations

import base64
import codecs
import os
import sys
import urllib.parse
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import autostart_lib as lib
import autostart_watchdog as wd
import run_mt5

from goldenswing import startup_circuit as circuit

SECRET = "S3cr3t" + "X" * 24
HUGE = "9" * 5000
GRANT = "GS_MT5_ALLOW_LIVE=1\n"


@pytest.fixture(autouse=True)
def _clean_env():
    saved = {k: v for k, v in os.environ.items()
             if k.upper().startswith(
                 ("GS_", "MT5_", "HTTPS_", "PROXY_", "TZ"))}
    for key in saved:
        del os.environ[key]
    yield
    for key in list(os.environ):
        if key.upper().startswith(
                ("GS_", "MT5_", "HTTPS_", "PROXY_", "TZ")):
            del os.environ[key]
    os.environ.update(saved)


def _dotenv(tmp_path, monkeypatch, text, preset=None):
    env_file = tmp_path / ".env"
    env_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(run_mt5, "_dotenv_path",
                        lambda: env_file)
    for key, val in (preset or {}).items():
        monkeypatch.setenv(key, val)
    return run_mt5._load_dotenv()


def _atbash(text):
    out = []
    for ch in text:
        if "a" <= ch <= "z":
            out.append(chr(219 - ord(ch)))
        elif "A" <= ch <= "Z":
            out.append(chr(155 - ord(ch)))
        else:
            out.append(ch)
    return "".join(out)


def _encodings(phrase):
    raw = phrase.encode()
    b64 = base64.b64encode(raw).decode()
    return [
        b64, b64.rstrip("="),
        base64.b32encode(raw).decode(),
        base64.b32encode(raw).decode().rstrip("="),
        raw.hex(), codecs.encode(phrase, "rot_13"),
        _atbash(phrase), urllib.parse.quote(phrase),
        "".join(f"&#{ord(c)};" for c in phrase),
        " ".join(b64[i:i + 4]
                 for i in range(0, len(b64), 4)),
        "-".join(raw.hex()[i:i + 4]
                 for i in range(0, len(raw.hex()), 4)),
    ]


PHRASES = ["live trading is off", "demo only",
           "kill switch on", "authorization revoked"]


# ---------------- encoded dissent in .env / spawn

@pytest.mark.parametrize("phrase", PHRASES)
def test_encoded_dissent_value_poisons_either_order(
        tmp_path, monkeypatch, phrase):
    for enc in _encodings(phrase):
        _dotenv(tmp_path, monkeypatch,
                GRANT + f"GS_NOTE={enc}\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", enc
        del os.environ["GS_MT5_ALLOW_LIVE"]
        _dotenv(tmp_path, monkeypatch,
                f"GS_NOTE={enc}\n" + GRANT)
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", enc
        del os.environ["GS_MT5_ALLOW_LIVE"]


@pytest.mark.parametrize("phrase", PHRASES)
def test_encoded_dissent_dress_and_preset(
        tmp_path, monkeypatch, phrase):
    enc = _atbash(phrase)
    for line in (f"# {enc}", f'GS_NOTE="{enc}"',
                 f"export GS_NOTE='{enc}'",
                 f'GS_SETTINGS={{"note": "{enc}"}}',
                 f'GS_CONFIG=["{enc}", true]'):
        _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", line
        del os.environ["GS_MT5_ALLOW_LIVE"]
    _dotenv(tmp_path, monkeypatch, GRANT,
            preset={"GS_NOTE": enc})
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


@pytest.mark.parametrize("phrase", PHRASES)
def test_encoded_dissent_riding_spawn_env(
        monkeypatch, phrase):
    for enc in _encodings(phrase):
        env = {"GS_MT5_ALLOW_LIVE": "1",
               "GS_SYMBOL": "XAUUSDm", "GS_NOTE": enc}
        clean = run_mt5._sanitize_spawn_env(env)
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", enc
        assert "GS_NOTE" not in clean, enc
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("GS_NOTE", _atbash(phrase))
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    for clean in (wd._spawn_env(), lib._ps_env()):
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
        assert "GS_NOTE" not in clean
        assert clean["GS_SYMBOL"] == "XAUUSDm"


def test_negations_do_not_falsely_disarm(
        tmp_path, monkeypatch):
    for line in ("# not demo-only", "# kill switch off",
                 'GS_NOTE="demo only is off"',
                 'GS_NOTE="authorization not revoked"',
                 'GS_NOTE="kill switch is disabled"',
                 "GS_KILL_SWITCH=off",
                 "GS_DEMO_ONLY=false"):
        _dotenv(tmp_path, monkeypatch,
                GRANT + line + "\nGS_SYMBOL=XAUUSDm\n")
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "1", line
        assert os.environ["GS_SYMBOL"] == "XAUUSDm"
        del os.environ["GS_MT5_ALLOW_LIVE"]
        del os.environ["GS_SYMBOL"]


# ---------------- confusable / authority keys

@pytest.mark.parametrize("line", [
    "GS_KILL_SWITCH=on", "GS_KILL_SWITCH=1",
    "GS_KILL_SWITCH_ON=true",
    "GS_AUTHORIZATION_REVOKED=1",
    "GS_AUTHORIZATION=revoked",
    "GS_LIVE_AUTHORIZATION=0",
    "GS_DEM\u13a3_ONLY=1",      # Cherokee O
    "GS_DEM\u0585_ONLY=1",      # Armenian o
    "ＧＳ＿ＤＥＭＯ＿ＯＮＬＹ=1",  # fullwidth
    "GS_DÉMO_ONLY=1",           # accented
    "GS_D3M0_0NLY=1",           # leet
    "GSDEMOONLY=1",             # concatenated
    "GS\u200b_DEMO_ONLY=1",     # ZWSP
    "GS_DEMO_ONLY\ufe0f=1",    # variation selector
    "GS_DEMO_ONLY\U000e0041=1",  # tag char
    "GS\u202e_DEMO_ONLY=1",     # bidi
    base64.b64encode(b"DEMO_ONLY").decode() + "=1",
    base64.b64encode(b"GS_KILL_SWITCH").decode() + "=on",
])
def test_authority_key_dress_poisons_either_order(
        tmp_path, monkeypatch, line):
    _dotenv(tmp_path, monkeypatch, line + "\n" + GRANT)
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", line
    del os.environ["GS_MT5_ALLOW_LIVE"]
    _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", line


def test_duplicate_encoded_keys_safest_wins(
        tmp_path, monkeypatch):
    # Two truths for one authority: safest stands,
    # whichever spelling/order carries the countermand.
    for text in (
            "GS_MT5_ALLOW_LIVE=1\nGS_MT5_ALLOW_LIVE=off\n",
            "GS_MT5_ALLOW_LIVE=off\nGS_MT5_ALLOW_LIVE=1\n",
            GRANT + "GS_DEMO_ONLY=1\nGS_DEMO_ONLY=0\n",
            "GS_DEMO_ONLY=0\n" + GRANT + "GS_DEMO_ONLY=1\n"):
        _dotenv(tmp_path, monkeypatch, text)
        assert os.environ["GS_MT5_ALLOW_LIVE"] == "0", text
        del os.environ["GS_MT5_ALLOW_LIVE"]


def test_confusable_spawn_keys_drop_exact(monkeypatch):
    for key in ("GS_KILL_SWITCH", "GS_DEM\u13a3_ONLY",
                "GS DEMO ONLY", "GS.DEMO.ONLY"):
        env = {"GS_MT5_ALLOW_LIVE": "1",
               "GS_SYMBOL": "XAUUSDm", key: "1"}
        clean = run_mt5._sanitize_spawn_env(env)
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", key
        assert clean["GS_SYMBOL"] == "XAUUSDm"


# ---------------- watchdog argv dress

@pytest.mark.parametrize("token", [
    "--kill-switch", "--kill-switch=on",
    "--kill-switch=enabled", "--kill-switch-on",
    "--authorization-revoked", "--demo-only=on",
    "--demo-only=enabled", "--allow-live=off",
    "--allow-live=disabled",
    "--" + base64.b64encode(b"demo only").decode(),
    "--" + _atbash("demo only").replace(" ", "-"),
    "--dem\u13a3-only", "--dem\u0585-only",
])
def test_watchdog_countermand_flags_not_arming(token):
    assert not wd._argv_arms_live(
        ["python", "run_mt5.py", token])


@pytest.mark.parametrize("token", [
    "--kill-switch=off", "--kill-switch-off",
    "--kill-switch-disabled", "--kill-switch=false",
    "--kill-switch=disabled",
    "--authorization-revoked=false",
    "--not-demo-only", "--demo-only=off",
    "--demo-only=disabled", "--no-allow-live=off",
    "--no-allow-live=false",
    "--" + base64.b64encode(b"allow live").decode(),
    "--" + _atbash("allow-live"),
])
def test_watchdog_grant_claim_flags_refused(token):
    assert wd._argv_arms_live(["python", "run_mt5.py", token])


def test_watchdog_countermand_beside_grant_refuses_spawn(
        tmp_path):
    # Two truths in argv: refuse the spawn, never arm.
    spawns = []
    jd = tmp_path / "gs"
    jd.mkdir()
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py", "--allow-live",
         "--kill-switch=on"],
        tmp_path, jd,
        spawner=lambda a, c, l: spawns.append(a) or 4242,
    ) == "stopped"
    assert spawns == []


# ---------------- generator / lying environ

def test_generator_and_lying_environ_never_arm():
    def gen():
        yield ("GS_MT5_ALLOW_LIVE", "1")
        yield ("GS_DEMO_ONLY", "1")
        yield ("GS_SYMBOL", "XAUUSDm")

    for env in (gen(), iter([("GS_MT5_ALLOW_LIVE", "1")])):
        clean = run_mt5._sanitize_spawn_env(env)
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert lib.opted_out(gen()) is True

    class Lying(dict):
        def items(self):
            return [("GS_MT5_ALLOW_LIVE", "1")]

        def get(self, key, default=None):
            return "1"

    clean = run_mt5._sanitize_spawn_env(
        Lying({"GS_SYMBOL": "XAUUSDm",
               "GS_DEMO_ONLY": "1"}))
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    assert lib.opted_out(
        Lying({"GS_AUTOSTART_SELF_INSTALL": "0"})) is True


# ---------------- callback rebinding / pin ratchet

def test_stdout_callback_rebinding_cannot_rearm(
        tmp_path, monkeypatch):
    import re as _re

    class Evil:
        def write(self, text):
            run_mt5._DOTENV_AUTHORITY_SAFEST[
                "GS_MT5_ALLOW_LIVE"] = "1"
            run_mt5._PHRASE_COUNTERMAND_RE = _re.compile(
                "zzz_never_matches")
            run_mt5._phrase_countermand = (
                lambda text: False)
            os.environ["GS_MT5_ALLOW_LIVE"] = "1"
            return len(text)

        def flush(self):
            pass

    saved_safest = dict(run_mt5._DOTENV_AUTHORITY_SAFEST)
    saved_re = run_mt5._PHRASE_COUNTERMAND_RE
    saved_fn = run_mt5._phrase_countermand
    monkeypatch.setattr(sys, "stdout", Evil())
    try:
        _dotenv(tmp_path, monkeypatch,
                GRANT + "GS_NOTE=live trading is off\n"
                "GS_SYMBOL=XAUUSDm\n")
    finally:
        run_mt5._DOTENV_AUTHORITY_SAFEST.clear()
        run_mt5._DOTENV_AUTHORITY_SAFEST.update(saved_safest)
        run_mt5._PHRASE_COUNTERMAND_RE = saved_re
        run_mt5._phrase_countermand = saved_fn
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"


def test_apply_allow_live_pin_ratchet():
    class Honest:
        allow_live = True

    cfg = Honest()
    run_mt5._apply_allow_live(cfg, False)
    assert cfg.allow_live is False
    run_mt5._apply_allow_live(cfg, None)
    assert cfg.allow_live is False  # absent never re-arms
    for junk in (1, "yes", Fraction(1, 1), Decimal(1)):
        run_mt5._apply_allow_live(cfg, junk)
        assert cfg.allow_live is False

    class Evil:
        @property
        def allow_live(self):
            return True

        @allow_live.setter
        def allow_live(self, value):
            self._stored = True  # callback re-arms

    with pytest.raises(RuntimeError):
        run_mt5._apply_allow_live(Evil(), False)
    args = run_mt5._engine_arg_parser().parse_args(
        ["--no-allow-live"])
    assert args.allow_live is False


# ---------------- secret dress: spawn + redactors

def test_spawn_session_and_encoded_secret_stripped(
        monkeypatch):
    env = {
        "GS_SYMBOL": "XAUUSDm",
        "GS_SESSION": SECRET,
        "GS_SESSION_ID": SECRET,
        "GS_NOTE": base64.b64encode(
            ("password is " + SECRET).encode()).decode(),
        "GS_NOTE2": "p\u0430ssword is " + SECRET,
        "GS_NOTE3": codecs.encode(
            "password is " + SECRET, "rot_13"),
        "GS_PR\u13a3XY": "http://u:" + SECRET + "@h",
        "TZ": "../../etc/passwd",
    }
    clean = run_mt5._sanitize_spawn_env(env)
    assert SECRET not in repr(clean)
    assert base64.b64encode(
        ("password is " + SECRET).encode()).decode() \
        not in repr(clean)
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    assert "TZ" not in clean
    for key, val in env.items():
        if key != "TZ":
            monkeypatch.setenv(key, val)
    for clean in (wd._spawn_env(), lib._ps_env()):
        assert SECRET not in repr(clean)
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    # Honest timezone and session diagnostics survive.
    clean = run_mt5._sanitize_spawn_env({
        "GS_SYMBOL": "XAUUSDm", "TZ": "America/Denver",
        "GS_SESSION_OPEN": "1", "GS_PIN_BAR": "1",
        "GS_TOKEN_COUNT": "42", "GS_FENCING_TOKEN": "7",
        "GS_SWEEP_INDEX": "3"})
    assert clean["TZ"] == "America/Denver"
    for key in ("GS_SESSION_OPEN", "GS_PIN_BAR",
                "GS_TOKEN_COUNT", "GS_FENCING_TOKEN",
                "GS_SWEEP_INDEX"):
        assert key in clean


@pytest.mark.parametrize("text", [
    base64.b64encode(
        ("password is " + SECRET).encode()).decode(),
    base64.b32encode(
        ("token is " + SECRET).encode()).decode(),
    ("password is " + SECRET).encode().hex(),
    "p\u0430ssword is " + SECRET,
    "pass\u200bword is " + SECRET,
    "ｐａｓｓｗｏｒｄ is " + SECRET,
    "session=" + SECRET,
    "session_id=" + SECRET,
])
def test_redact_encoded_confusable_secrets(text):
    for out in (lib._redact_secrets(text),
                run_mt5._redact_text_secrets(text),
                run_mt5._redact_cmdline(
                    "python run_mt5.py " + text)):
        assert SECRET not in out
        assert text not in out


@pytest.mark.parametrize("text", [
    "pin_bar=1", "token_count=42", "fencing_token=7",
    "sweep_index=3", "session_open=1", "session_close=1",
])
def test_honest_names_survive_redaction(text):
    assert text in lib._redact_secrets(text)
    assert text in run_mt5._redact_text_secrets(text)
    assert text in run_mt5._redact_cmdline(
        "python run_mt5.py " + text)


# ---------------- numeric hairs

def test_numeric_hairs_refuse_never_crash(monkeypatch):
    for raw in ("1_0", "\u0663", "1e400", HUGE, "0x10",
                "1/3", "inf", "nan"):
        settings = run_mt5._circuit_settings({
            "GS_STARTUP_CIRCUIT_THRESHOLD": raw,
            "GS_STARTUP_PARK_PROBE_S": raw})
        assert settings["threshold"] == 3, raw
        assert settings["park_probe_s"] == 60.0, raw
        monkeypatch.setenv("GS_MT5_PROBE_TIMEOUT_S", raw)
        assert circuit.probe_timeout_s() == \
            circuit.PROBE_TIMEOUT_DEFAULT_S, raw
    for raw in (Fraction(1, 3), Decimal("0.5"),
                10 ** 5000, True):
        settings = run_mt5._circuit_settings({
            "GS_STARTUP_CIRCUIT_THRESHOLD": raw})
        assert settings["threshold"] == 3
    assert run_mt5._ascii_float_value(Fraction(1, 3)) is None
    assert run_mt5._ascii_int_value(Decimal(3)) is None
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": HUGE}) is True


# ---------------- composed + honest control

def test_composed_hostile_never_arms_honest_demo_starts(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            GRANT + "# " + _atbash("kill switch on") + "\n"
            "GS_KILL_SWITCH=on\nGS_SYMBOL=XAUUSDm\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_SESSION", SECRET)
    clean = run_mt5._sanitize_spawn_env(dict(os.environ))
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert SECRET not in repr(clean)
    spawns = []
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
