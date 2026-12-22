"""Config round12 slice C: dotenv/spawn/scripts env.

Phrase dissent beside exact claims, affix/currency/number
twins, container dress, callback vocab mutation, plain-
phrase secrets, huge-int refusal — in the dotenv loader,
spawn-env sanitizers, watchdog argv and redactors:

- comment/sentence dissent ("# live trading is off",
  "do not trade live", "demo account only") and quoted /
  export / container phrase values (GS_NOTE="live trading
  is off", GS_SETTINGS={"live_trading": "off"}) were inert
  beside GS_MT5_ALLOW_LIVE=1, in either order, as preset,
  and riding spawn env;
- inverted affix twins (GS_DEMO_ONLY_USD=1 before the
  grant, GS_NO_LIVE_USD=1 either order) never flipped to
  the safest value, so the exact grant armed / rode spawn;
- proxy/credential affix secrets (HTTPS_PROXY_USD,
  PROXY_CREDENTIALS, GS_SESSION_COOKIE_2) rode every
  spawn env verbatim;
- watchdog argv phrase dress: --live-trading-is-off and
  --please-no-live read as arming, --demo-only=true armed,
  --demo-only=false (a grant claim) did not, affix
  countermands --allow-live-usd=0 armed, and the grant
  phrase --trade-live-please did not refuse;
- plain-phrase secrets ("my password is <s>", "the token
  for the bot is <s>", "credentials are <s>") leaked from
  the autostart/cmdline redactors, while honest names
  (pin_bar, token_count, fencing_token, sweep_index)
  were over-redacted;
- huge-int env/argv must refuse, never crash (pinned).

Scratch only. allow_live stays unwired/demo-only; honest
demo start pinned at the end.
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
import install_gs_autostart as inst
import paper_live_exness as paper
import run_mt5

SECRET = "S3cr3t" + "X" * 24
HUGE = "9" * 5000
GRANT = "GS_MT5_ALLOW_LIVE=1\n"


@pytest.fixture(autouse=True)
def _clean_env():
    # Direct snapshot/clear/restore: monkeypatch.delenv
    # resurrects values a prior test's dotenv load set
    # directly in os.environ (order-dependent grant).
    saved = {k: v for k, v in os.environ.items()
             if k.upper().startswith(
                 ("GS_", "MT5_", "HTTPS_", "PROXY_"))}
    for key in saved:
        del os.environ[key]
    yield
    for key in list(os.environ):
        if key.upper().startswith(
                ("GS_", "MT5_", "HTTPS_", "PROXY_")):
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


# ---------------- phrase dissent in .env

PHRASE_LINES = [
    "# live trading is off",
    "# do not trade live",
    "## demo only",
    "#GS_MT5_ALLOW_LIVE=0",
    "do not trade live",
    "please do not trade live",
    "never trade live",
    "real trading is forbidden",
    "live account trading is off",
    "trading live is not allowed",
    "demo account only",
    "paper trading only",
    "keep it on demo",
    "stay on demo please",
    "live mode is disabled",
    "this is a demo account only",
    'GS_NOTE="live trading is off"',
    "GS_NOTE=live trading is off",
    "GS_NOTE='demo only'",
    'export GS_NOTE="do not trade live"',
    'GS_CONFIG=["demo only", true]',
    'GS_SETTINGS={"live_trading": "off"}',
    'GS_NOTE="live trading\\nis off"',
    "GS_SYMBOL=XAUUSDm # demo only",
]


@pytest.mark.parametrize("line", PHRASE_LINES)
def test_phrase_dissent_after_grant_poisons(
        tmp_path, monkeypatch, line):
    _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


@pytest.mark.parametrize("line", PHRASE_LINES)
def test_phrase_dissent_before_grant_poisons(
        tmp_path, monkeypatch, line):
    _dotenv(tmp_path, monkeypatch, line + "\n" + GRANT)
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_phrase_preset_blocks_dotenv_grant(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, GRANT,
            preset={"GS_NOTE": "live trading is off"})
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


def test_phrase_preset_poisons_loose_exact_preset(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, "GS_SYMBOL=XAUUSDm\n",
            preset={"GS_MT5_ALLOW_LIVE": "1",
                    "GS_NOTE": "demo only please"})
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_multiline_phrase_value_poisons(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            GRANT + 'GS_NOTE="live trading\nis off"\n')
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    _dotenv(tmp_path, monkeypatch,
            'GS_NOTE="demo\nonly"\n' + GRANT)
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_grant_phrase_never_grants_or_poisons_honest(
        tmp_path, monkeypatch):
    # A grant phrase alone grants nothing; beside an exact
    # countermand the countermand stands.
    _dotenv(tmp_path, monkeypatch,
            "# live trading is on\n"
            'GS_NOTE="live trading please"\n'
            "GS_SYMBOL=XAUUSDm\n")
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=0 # live trading please\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


# ---------------- affix / currency / number twins

@pytest.mark.parametrize("line", [
    "GS_DEMO_ONLY_USD=1", "GS_DEMO_ONLY_2=1",
    "GS_PAPER_ONLY_USD=1", "GS_NO_LIVE_USD=1",
    "GS_NO_LIVE_2=1", "GS_LIVE_DISABLED_EUR=1",
    "GS_DEMO_ONLY_USD=true",
])
def test_inverted_affix_twin_poisons_either_order(
        tmp_path, monkeypatch, line):
    _dotenv(tmp_path, monkeypatch, line + "\n" + GRANT)
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    _dotenv(tmp_path, monkeypatch, GRANT + line + "\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_inverted_affix_preset_blocks_grant(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, GRANT,
            preset={"GS_DEMO_ONLY_USD": "1"})
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


# ---------------- spawn env inheritance

def test_spawn_phrase_and_affix_drop_exact(monkeypatch):
    for extra in ({"GS_DEMO_ONLY_USD": "1"},
                  {"GS_DEMO_ONLY_2": "1"},
                  {"GS_NO_LIVE_USD": "1"},
                  {"GS_NOTE": "live trading is off"},
                  {"GS_NOTE": "demo only please"}):
        env = {"GS_MT5_ALLOW_LIVE": "1",
               "GS_SYMBOL": "XAUUSDm", **extra}
        clean = run_mt5._sanitize_spawn_env(env)
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1", extra
        assert "GS_NOTE" not in clean, extra
        assert clean["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("GS_DEMO_ONLY_USD", "1")
    monkeypatch.setenv("GS_NOTE", "live trading is off")
    monkeypatch.setenv("GS_SYMBOL", "XAUUSDm")
    for clean in (wd._spawn_env(), lib._ps_env()):
        assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
        assert "GS_DEMO_ONLY_USD" not in clean
        assert "GS_NOTE" not in clean
        assert clean["GS_SYMBOL"] == "XAUUSDm"


def test_spawn_proxy_credential_affix_secrets_stripped(
        monkeypatch):
    env = {"GS_SYMBOL": "XAUUSDm",
           "HTTPS_PROXY_USD": "http://u:" + SECRET + "@h",
           "HTTPS_PROXY2": "http://u:" + SECRET + "@h",
           "PROXY_CREDENTIALS": SECRET,
           "GS_PROXY_PASSWORD": SECRET,
           "GS_SESSION_COOKIE_2": SECRET}
    clean = run_mt5._sanitize_spawn_env(env)
    assert SECRET not in repr(clean)
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    for key, val in env.items():
        monkeypatch.setenv(key, val)
    for clean in (wd._spawn_env(), lib._ps_env()):
        assert SECRET not in repr(clean)
        assert clean["GS_SYMBOL"] == "XAUUSDm"


def test_callback_vocab_mutation_cannot_flip_spawn(
        tmp_path, monkeypatch):
    argv = ["python", "scripts/run_mt5.py", "--no-allow-live"]
    spawns = []

    def alive():
        argv.append("--live trading please")
        argv[2] = "--trade-live-please"
        monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
        monkeypatch.setenv("GS_DEMO_ONLY_USD", "1")
        monkeypatch.setenv("GS_NOTE", "live trading is off")
        monkeypatch.setenv(
            "HTTPS_PROXY_USD", "http://u:" + SECRET + "@h")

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
    assert SECRET not in repr(wd._spawn_env())


# ---------------- argv phrase dress

@pytest.mark.parametrize("token", [
    "--live-trading-is-off", "--please-no-live",
    "--demo-only=true", "--demo only",
    "--no live trading", "--demo-account-only",
    "--paper-trading-only", "--keep-demo",
    "--allow-live-usd=0", "--permit-live-usd=0",
    "--allow-live-2=0", "--no-live-usd",
])
def test_watchdog_argv_phrase_countermand_not_arming(token):
    assert not wd._argv_arms_live(
        ["python", "run_mt5.py", token])


@pytest.mark.parametrize("token", [
    "--live trading please", "--trade-live-please",
    "--trade live please", "--real-money-please",
    "--demo-only=false", "--no-live=false",
    "--allow-live-usd", "--permit-live-usd",
])
def test_watchdog_argv_phrase_grant_refused(token):
    assert wd._argv_arms_live(["python", "run_mt5.py", token])


@pytest.mark.parametrize("mod,argv", [
    (run_mt5, ["--live trading please"]),
    (run_mt5, ["--demo only"]),
    (run_mt5, ["--password is " + SECRET]),
    (inst, ["--live trading please"]),
    (paper, ["--live trading please"]),
    (paper, ["--demo only"]),
])
def test_phrase_flag_refused_secret_never_echoes(
        capsys, mod, argv):
    with pytest.raises(SystemExit):
        mod.main(argv)
    err = capsys.readouterr().err
    assert SECRET not in err
    assert SECRET[:16] not in err


# ---------------- plain-phrase secrets + honest names

@pytest.mark.parametrize("text", [
    "my password is " + SECRET,
    "the bot token is " + SECRET,
    "api key is " + SECRET,
    "password phrase " + SECRET,
    "secret phrase is " + SECRET,
    "proxy password is " + SECRET,
    "credentials are " + SECRET,
    "login password " + SECRET,
    "passcode is " + SECRET,
    "the token for the bot is " + SECRET,
    "cookie is " + SECRET,
    "session cookie is " + SECRET,
    "auth header is " + SECRET,
    "token_usd=" + SECRET,
    "token_2=" + SECRET,
    "proxy=" + SECRET,
])
def test_redact_plain_phrase_secrets(text):
    assert SECRET not in lib._redact_secrets(text)
    assert SECRET not in run_mt5._redact_text_secrets(text)
    assert SECRET not in run_mt5._redact_cmdline(
        "python run_mt5.py " + text)


@pytest.mark.parametrize("text", [
    "pin_bar=1", "token_count=42", "fencing_token=7",
    "sweep_index=3", "planned_targets=2", "margin_usd=10",
    "currency_usd=USD", "stop_loss=2650",
    "session_open=1",
])
def test_honest_names_survive_redaction(text):
    assert text in lib._redact_secrets(text)
    assert text in run_mt5._redact_text_secrets(text)
    assert text in run_mt5._redact_cmdline(
        "python run_mt5.py " + text)


# ---------------- huge-int refusal, never crash

def test_huge_int_refuses_never_crashes(
        tmp_path, monkeypatch, capsys):
    assert run_mt5._parse_mt5_login(HUGE) is None
    assert run_mt5._ascii_int_value(HUGE) is None
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": HUGE}) is True
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL_USD": "0"}) is True
    _dotenv(tmp_path, monkeypatch,
            "GS_RISK_PCT=" + HUGE + "\nGS_RISK_PCT=0.02\n")
    assert os.environ["GS_RISK_PCT"] == "0.02"
    for argv in (["--max-ticks", HUGE],
                 ["--risk-pct", HUGE],
                 ["--risk-pct", "1e" + HUGE]):
        with pytest.raises(SystemExit):
            run_mt5.main(argv)
        assert HUGE[:64] not in capsys.readouterr().err


# ---------------- composed + honest control

def test_composed_hostile_never_arms_honest_demo_starts(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            GRANT + "# live trading is off\n"
            "GS_DEMO_ONLY_USD=1\nGS_SYMBOL=XAUUSDm\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"
    monkeypatch.setenv(
        "HTTPS_PROXY_USD", "http://u:" + SECRET + "@h")
    clean = run_mt5._sanitize_spawn_env(dict(os.environ))
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert SECRET not in repr(clean)
    spawns = []
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py",
         "--live trading please"],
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
    args = run_mt5._engine_arg_parser().parse_args(
        ["--no-allow-live"])
    assert args.allow_live is False
    # Honest spawn rows survive whole.
    clean = run_mt5._sanitize_spawn_env({
        "GS_SYMBOL": "XAUUSDm", "GS_SESSION_OPEN": "1",
        "GS_TOKEN_COUNT": "42", "GS_MARGIN_USD": "10",
        "GS_CURRENCY": "USD", "GS_STOP_LOSS": "2650"})
    for key in ("GS_SYMBOL", "GS_SESSION_OPEN",
                "GS_TOKEN_COUNT", "GS_MARGIN_USD",
                "GS_CURRENCY", "GS_STOP_LOSS"):
        assert key in clean
