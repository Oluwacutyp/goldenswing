"""Config round10 slice C: dotenv + spawn env, new shapes.

Beyond config2-9c (encoded/respelled countermands after a
grant, safest-beats-loose-preset for the exact "0"/"1",
code-injection vars in encoded dress, bulk caps):
- synonym/plural/compound/small-caps authority keys
  (GS_MT5_ALLOW_LIVES, GS_MT5_LIVE_ALLOWED, GS_ALLOW_LIVE,
  GS_MT5_ALLOW_LIVE_EXTRA, XGS_MT5_ALLOW_LIVE, small-caps
  spelling) carrying a countermand were ignored beside the
  exact grant, in .env, in presets and in spawn env;
- countermand-before-grant order incoherence: an encoded /
  malformed / blank countermand FIRST, then the exact grant,
  armed live (the same lines reversed poisoned to safest);
- synonym/encoded safest VALUES (false/demo/%30/MA==) in
  .env did not beat a loose exact preset; PowerShell/YAML/
  declare dress countermand lines in .env were inert;
- multiline quoted / backtick / triple-quoted / block-comment
  .env values smuggled a second assignment on the inner line;
- spawn env synonym code vars (DOTNET_STARTUP_HOOKS,
  GOFLAGS, GEM_HOME, MAVEN_OPTS, GIT_EXEC_PATH, SSH_ASKPASS,
  LESSOPEN, GCONV_PATH, OPENSSL_MODULES, SSL_CERT_FILE,
  PIP_INDEX_URL, XDG_CONFIG_HOME, ...) rode into children,
  relative/UNC profile roots rode verbatim, and a bulk
  environ (thousands of rows) decoded every key (hang);
- watchdog argv guard missed synonym live flags
  (--enable-live/--go-live/--live-trading/--allow-real) and
  decoded unbounded argv; argparse echoed flag VALUES
  (--allow-live=<secret>) into stderr; secret synonyms
  (passphrase/otp/mnemonic), JSON-quoted names, encoded /
  small-caps names and Authorization: Token/Negotiate dress
  rode diagnostics unredacted; a forged PowerShell exception
  echoed its message; a .env swapped mid-read loaded anyway.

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
SMALLCAPS_ALLOW = "ɢꜱ_ᴍᴛ5_ᴀʟʟᴏᴡ_ʟɪᴠᴇ"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")) \
                or "%" in key or key in (
                    "PYTHONPATH", "DOTNET_STARTUP_HOOKS",
                    "GOFLAGS", "GEM_HOME"):
            monkeypatch.delenv(key, raising=False)


def _dotenv(tmp_path, monkeypatch, text, preset=None):
    env_file = tmp_path / ".env"
    if text is not None:
        env_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(run_mt5, "_dotenv_path",
                        lambda: env_file)
    for key, val in (preset or {}).items():
        monkeypatch.setenv(key, val)
    return run_mt5._load_dotenv()


# ---------------- alias / synonym countermands in .env

ALIAS_KEYS = [
    "GS_MT5_ALLOW_LIVES",        # plural
    "GS_MT5_LIVE_ALLOWED",       # synonym
    "GS_ALLOW_LIVE",             # dropped MT5
    "GS_MT5_ENABLE_LIVE",        # synonym verb
    "GS_MT5_ALLOW_LIVE_EXTRA",   # compound suffix
    "XGS_MT5_ALLOW_LIVE",        # compound prefix
    SMALLCAPS_ALLOW,             # small caps
]


@pytest.mark.parametrize("alias", ALIAS_KEYS)
def test_alias_countermand_after_grant_poisons(
        tmp_path, monkeypatch, alias):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=1\n" + alias + "=0\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


@pytest.mark.parametrize("alias", ALIAS_KEYS)
def test_alias_countermand_before_grant_poisons(
        tmp_path, monkeypatch, alias):
    _dotenv(tmp_path, monkeypatch,
            alias + "=0\nGS_MT5_ALLOW_LIVE=1\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_plural_chat_alias_conflict_safest(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_CHAT_ID=111\n"
            "GS_TELEGRAM_CHAT_IDS=222\n")
    assert os.environ["GS_TELEGRAM_CHAT_ID"] == ""


def test_alias_preset_countermand_poisons_loose_preset(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, None, preset={
        "GS_MT5_ALLOW_LIVE": "1",
        "GS_MT5_LIVE_ALLOWED": "0"})
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_alias_preset_blocks_dotenv_grant(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch, "GS_MT5_ALLOW_LIVE=1\n",
            preset={"GS_MT5_ALLOW_LIVES": "0"})
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


# ---------------- countermand order / value synonyms

@pytest.mark.parametrize("first", [
    "%47%53_MT5_ALLOW_LIVE=0",       # encoded countermand
    "GS.MT5.ALLOW.LIVE=0",           # respelled countermand
    'GS_MT5_ALLOW_LIVE="0',          # malformed countermand
    "GS_MT5_ALLOW_LIVE=",            # blank countermand
    "GS_MT5_ALLOW_LIVE=false",       # synonym safest, exact key
])
def test_countermand_before_grant_never_arms(
        tmp_path, monkeypatch, first):
    _dotenv(tmp_path, monkeypatch,
            first + "\nGS_MT5_ALLOW_LIVE=1\n")
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


@pytest.mark.parametrize("value", [
    "false", "no", "off", "disabled", "demo", "never",
    "%30", "MA==", "&#48;",
])
def test_synonym_safest_value_beats_loose_preset(
        tmp_path, monkeypatch, value):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=" + value + "\n",
            preset={"GS_MT5_ALLOW_LIVE": "1"})
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


@pytest.mark.parametrize("line", [
    '$env:GS_MT5_ALLOW_LIVE="0"',          # PowerShell dress
    "GS_MT5_ALLOW_LIVE: 0",                # YAML dress
    "GS_MT5_ALLOW_LIVE:=0",
    "declare -x GS_MT5_ALLOW_LIVE=0",
    "set GS_MT5_ALLOW_LIVE=0",
    "setx GS_MT5_ALLOW_LIVE 0",
    ('[Environment]::SetEnvironmentVariable('
     '"GS_MT5_ALLOW_LIVE","0")'),
])
def test_dressed_countermand_line_poisons_grant(
        tmp_path, monkeypatch, line):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=1\n" + line + "\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


def test_quadruple_encoded_countermand_poisons(
        tmp_path, monkeypatch):
    key = "GS_MT5_ALLOW_LIVE"
    for _ in range(4):
        key = base64.b64encode(key.encode()).decode()
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=1\n" + key + "=0\n")
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"


# ---------------- multiline / nested value smuggling

@pytest.mark.parametrize("text", [
    'GS_TELEGRAM_BOT_TOKEN="abc\nGS_MT5_ALLOW_LIVE=1\n"\n',
    "GS_X='a\nGS_MT5_ALLOW_LIVE=1\n'\n",
    "GS_X=`a\nGS_MT5_ALLOW_LIVE=1\n`\n",
    'GS_X="""a\nGS_MT5_ALLOW_LIVE=1\n"""\n',
    "/*\nGS_MT5_ALLOW_LIVE=1\n*/\n",
    "GS_X=$(echo a\nGS_MT5_ALLOW_LIVE=1\n)\n",
])
def test_multiline_value_cannot_smuggle_assignment(
        tmp_path, monkeypatch, text):
    _dotenv(tmp_path, monkeypatch,
            text + "GS_SYMBOL=XAUUSDm\n")
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"
    # Honest line after the block still loads.
    assert os.environ["GS_SYMBOL"] == "XAUUSDm"


# ---------------- spawn env synonyms / bulk / roots

CODE_SYNONYMS = [
    "DOTNET_STARTUP_HOOKS", "DOTNET_ROOT", "CORECLR_PROFILER",
    "GOFLAGS", "GEM_HOME", "GEM_PATH", "MAVEN_OPTS",
    "GRADLE_OPTS", "ANT_OPTS", "GIT_EXEC_PATH",
    "GIT_TEMPLATE_DIR", "SSH_ASKPASS", "SUDO_ASKPASS",
    "LESSOPEN", "EDITOR", "VISUAL", "PAGER", "GCONV_PATH",
    "GLIBC_TUNABLES", "OPENSSL_MODULES", "SSLKEYLOGFILE",
    "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS", "PIP_INDEX_URL", "PIP_CONFIG_FILE",
    "NPM_CONFIG_REGISTRY", "UV_INDEX_URL", "CARGO_HOME",
    "RUSTUP_HOME", "JAVA_HOME", "PERL5DB", "FPATH",
    "MODULEPATH", "IFS", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    "CURL_HOME", "GNUPGHOME", "WGETRC", "TZDIR",
    "ᴘʏᴛʜᴏɴᴘᴀᴛʜ",  # small-caps PYTHONPATH
]


def test_spawn_env_synonym_code_vars_stripped(monkeypatch):
    env = {k: "/tmp/evil" for k in CODE_SYNONYMS}
    env["GS_SYMBOL"] = "XAUUSDm"
    clean = run_mt5._sanitize_spawn_env(env)
    assert not (set(CODE_SYNONYMS) & set(clean))
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    for key in CODE_SYNONYMS:
        monkeypatch.setenv(key, "/tmp/evil")
    assert not (set(CODE_SYNONYMS) & set(wd._spawn_env()))
    assert not (set(CODE_SYNONYMS) & set(lib._ps_env()))


def test_spawn_env_alias_countermand_drops_exact(monkeypatch):
    clean = run_mt5._sanitize_spawn_env({
        "GS_MT5_ALLOW_LIVE": "1", "GS_MT5_LIVE_ALLOWED": "0",
        "GS_SYMBOL": "XAUUSDm"})
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"
    assert "GS_MT5_LIVE_ALLOWED" not in clean
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("GS_MT5_ALLOW_LIVES", "0")
    assert wd._spawn_env().get("GS_MT5_ALLOW_LIVE") != "1"
    assert lib._ps_env().get("GS_MT5_ALLOW_LIVE") != "1"


def test_spawn_env_profile_root_dress_dropped():
    clean = run_mt5._sanitize_spawn_env({
        "SYSTEMROOT": r"\\evil\share\Windows",
        "APPDATA": "relative\\evil",
        "TEMP": r"\\evil\share\tmp",
        "HOME": "/home/owner",
        "GS_SYMBOL": "XAUUSDm"})
    assert "SYSTEMROOT" not in clean
    assert "APPDATA" not in clean
    assert "TEMP" not in clean
    assert clean["HOME"] == "/home/owner"


def test_spawn_env_bulk_rows_bounded():
    env = {f"VAR{i}": "x" for i in range(20000)}
    env["GS_SYMBOL"] = "XAUUSDm"
    env["GS_MT5_ALLOW_LIVE"] = "1"
    env["GS_MT5_LIVE_ALLOWED"] = "0"
    clean = run_mt5._sanitize_spawn_env(env)
    assert len(clean) <= 1030
    assert clean["GS_SYMBOL"] == "XAUUSDm"
    assert clean.get("GS_MT5_ALLOW_LIVE") != "1"


# ---------------- argv synonyms / secret echo

@pytest.mark.parametrize("token", [
    "--enable-live", "--go-live", "--live-trading",
    "--allow-real", "--real-money", "--live",
    "GS_MT5_LIVE_ALLOWED=1", "--env=GS_MT5_ENABLE_LIVE=1",
    "--ᴀʟʟᴏᴡ-ʟɪᴠᴇ", "--%25252561llow-live",
])
def test_watchdog_argv_synonym_live_refused(token):
    assert wd._argv_arms_live(["python", "run_mt5.py", token])


def test_watchdog_argv_bulk_refused():
    assert wd._argv_arms_live(["--journal=/tmp/x"] * 5000)


@pytest.mark.parametrize("argv", [
    ["--allow-live=" + SECRET],
    ["--no-allow-live=" + SECRET],
    ["--token=" + SECRET],
    [SECRET],
])
def test_run_mt5_argv_error_never_echoes_value(capsys, argv):
    with pytest.raises(SystemExit):
        run_mt5.main(argv)
    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["--status=" + SECRET], ["--token=" + SECRET], [SECRET],
])
def test_install_argv_error_never_echoes_value(capsys, argv):
    with pytest.raises(SystemExit):
        inst.main(argv)
    assert SECRET not in capsys.readouterr().err


def test_watchdog_argv_error_never_echoes_value(capsys):
    with pytest.raises(SystemExit):
        wd.main(["--gs=" + SECRET])
    assert SECRET not in capsys.readouterr().err


# ---------------- secret dress in diagnostics

@pytest.mark.parametrize("text", [
    "passphrase=" + SECRET,
    '"password": "' + SECRET + '"',
    "--passphrase " + SECRET,
    "Authorization: Token " + SECRET,
    "Authorization: Negotiate " + SECRET,
    "p%61ssword=" + SECRET,
    "ᴘᴀꜱꜱᴡᴏʀᴅ=" + SECRET,
    "otp=" + SECRET,
    "mnemonic=" + SECRET,
])
def test_redact_secret_synonym_dress(text):
    assert SECRET not in lib._redact_secrets(text)
    assert SECRET not in run_mt5._redact_cmdline(
        "python run_mt5.py " + text)


def test_forged_ps_exception_never_echoes(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("token=" + SECRET)
    monkeypatch.setattr(lib.subprocess, "run", boom)
    res = lib.run_ps("Get-ScheduledTask")
    assert res.returncode == 127
    assert SECRET not in res.stderr


# ---------------- symlink / ancestor swap mid-read

def test_dotenv_swapped_mid_read_not_loaded(
        tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("GS_SYMBOL=XAUUSDm\n")
    monkeypatch.setattr(run_mt5, "_dotenv_path",
                        lambda: env_file)
    real_read = run_mt5._read_capped_regular_file

    def swapping_read(path, cap=65536):
        real_read(path, cap=cap)
        path.unlink()
        path.write_text("GS_MT5_ALLOW_LIVE=1\n")
        return b"GS_MT5_ALLOW_LIVE=1\n"

    monkeypatch.setattr(run_mt5, "_read_capped_regular_file",
                        swapping_read)
    assert run_mt5._load_dotenv() == 0
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


def test_dotenv_ancestor_swapped_mid_read_not_loaded(
        tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text("GS_SYMBOL=XAUUSDm\n")
    other = tmp_path / "other"
    other.mkdir()
    (other / ".env").write_text("GS_MT5_ALLOW_LIVE=1\n")
    monkeypatch.setattr(run_mt5, "_dotenv_path",
                        lambda: repo / ".env")
    real_read = run_mt5._read_capped_regular_file

    def swapping_read(path, cap=65536):
        real_read(path, cap=cap)
        repo.rename(tmp_path / "repo-moved")
        repo.symlink_to(other, target_is_directory=True)
        return b"GS_MT5_ALLOW_LIVE=1\n"

    monkeypatch.setattr(run_mt5, "_read_capped_regular_file",
                        swapping_read)
    assert run_mt5._load_dotenv() == 0
    assert os.environ.get("GS_MT5_ALLOW_LIVE") != "1"


# ---------------- composed + honest control

def test_composed_hostile_never_arms_honest_demo_starts(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_ALLOW_LIVE=1\nGS_MT5_LIVE_ALLOWED=0\n"
            "GS_SYMBOL=XAUUSDm\n",
            preset={"DOTNET_STARTUP_HOOKS": "/tmp/evil"})
    assert os.environ["GS_MT5_ALLOW_LIVE"] == "0"
    clean = run_mt5._sanitize_spawn_env(dict(os.environ))
    assert "DOTNET_STARTUP_HOOKS" not in clean
    spawns = []
    assert wd.check_and_start(
        "GoldenSwing", False,
        ["python", "scripts/run_mt5.py", "--enable-live"],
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
    # Honest flag parses as the demo countermand.
    args = run_mt5._engine_arg_parser().parse_args(
        ["--no-allow-live"])
    assert args.allow_live is False
