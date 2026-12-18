"""Config4 slice A: env/dotenv/config degenerate audit.

Fail-closed shapes: duplicate JSON keys must not silently unpause,
huge-int JSON must not crash startup, a kill-switch entry with
hand-edit whitespace/case must still kill, a blank duplicate .env
line after a credential is a conflicting duplicate and the
safest (blank) value stands (config8c), internal fate keys are not
loadable from .env, %VAR% is never expanded (and a bare %VAR%
value is a mistaken expansion, not a value), whitespace env is
unset, junk login/symbol/console-env shapes never crash or widen.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import run_mt5

from goldenswing.console import child_env, force_utf8_console
from goldenswing.execution import mt5_config as mc

REAL = mc.ALL_PLAYBOOK_NAMES[0]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in list(os.environ):
        if k.startswith(("GS_", "MT5_")):
            monkeypatch.delenv(k, raising=False)


def _dotenv(tmp_path, monkeypatch, text):
    env_file = tmp_path / ".env"
    if isinstance(text, bytes):
        env_file.write_bytes(text)
    else:
        env_file.write_text(text)
    monkeypatch.setattr(run_mt5, "_dotenv_path", lambda: env_file)
    return env_file


# ------------------------------------------------------- mt5_config
def test_duplicate_json_keys_fail_closed(tmp_path):
    p = tmp_path / "mt5_config.json"
    p.write_text('{"paused": true, "paused": false,'
                 ' "max_layers": 0, "max_layers": 3}')
    store = mc.LiveConfigStore(p)
    values = store.load()
    assert values["paused"] is True
    assert store.load_error  # journaled, never silent


def test_huge_int_and_nonfinite_json_never_crash(tmp_path):
    p = tmp_path / "mt5_config.json"
    p.write_text('{"max_layers": ' + "9" * 5000 + "}")
    store = mc.LiveConfigStore(p)
    assert store.load()["paused"] is True  # was ValueError crash
    assert store.load_error
    for literal in ("NaN", "Infinity", "-Infinity"):
        p.write_text('{"monthly_target": ' + literal
                     + ', "paused": false}')
        store = mc.LiveConfigStore(p)
        assert store.load()["paused"] is True
        assert store.load_error


def test_oversized_config_file_fail_closed(tmp_path):
    p = tmp_path / "mt5_config.json"
    p.write_bytes(b'{"paused": false, "x": "'
                  + b"a" * 2_000_000 + b'"}')
    store = mc.LiveConfigStore(p)
    assert store.load()["paused"] is True
    assert store.load_error


def test_disabled_entry_whitespace_and_case_still_kills():
    values = {"disabled_playbooks": [f"  {REAL}  ", REAL.upper()]}
    assert mc._clean(values)["disabled_playbooks"] == [REAL]
    assert mc.unknown_disabled_names(values) == []
    bare = {"disabled_playbooks": f" {REAL} "}
    assert mc._clean(bare)["disabled_playbooks"] == [REAL]


def test_clean_int_string_shapes():
    assert mc._clean({"max_layers": "02"})["max_layers"] == 2
    assert mc._clean({"max_layers": "-0"})["max_layers"] == 0
    assert mc._clean({"max_layers": " 1 "})["max_layers"] == 1
    # unicode digits / underscores / junk: default, never coerced
    for junk in ("٢", "1_0", "2.0", "", "two", None, True, 2.9,
                 float("nan"), float("inf")):
        assert mc._clean({"max_layers": junk})["max_layers"] == 3


def test_clean_bool_numeric_zero_one():
    assert mc._clean({"paused": 0})["paused"] is False
    assert mc._clean({"paused": 1})["paused"] is True
    assert mc._clean(
        {"manipulation_filter": 0})["manipulation_filter"] is False
    # other numbers are junk: fail-closed defaults stand
    assert mc._clean({"paused": 2})["paused"] is True
    assert mc._clean({"paused": 0.0})["paused"] is True
    assert mc._clean(
        {"manipulation_filter": "false"})["manipulation_filter"] \
        is False


def test_config_problems_names_unhonoured_values():
    problems = mc.config_problems(
        {"manipulation_filter": "junk", "max_layers": "junk",
         "pending_expiry_bars": 99})
    text = " ".join(problems)
    assert "manipulation_filter" in text
    assert "max_layers" in text
    assert "pending_expiry_bars" in text
    assert mc.config_problems(
        {"manipulation_filter": False, "max_layers": 2}) == []


def test_snapshot_from_junk_cfg_is_cleaned():
    cfg = SimpleNamespace(
        paused="false", manipulation_filter="false",
        layer_max_layers="99", pending_expiry_bars="junk",
        monthly_target=float("nan"), risk_pct=float("inf"),
        disabled_playbooks=[f" {REAL} "])
    snap = mc.LiveConfigStore("unused").snapshot_from(cfg)
    assert snap["paused"] is False
    assert snap["manipulation_filter"] is False
    assert snap["max_layers"] == 3
    assert snap["monthly_target"] is None
    assert snap["risk_pct"] is None
    assert snap["disabled_playbooks"] == [REAL]
    assert snap["playbooks"][REAL] is False
    junk = mc.LiveConfigStore("unused").snapshot_from(
        SimpleNamespace(paused="junk", risk_pct="0.02"))
    assert junk["paused"] is True  # unparseable pause fails closed
    assert junk["risk_pct"] is None


def test_describe_change_junk_never_raises():
    assert "monthly_target" in mc.describe_change(
        {"field": "monthly_target", "value": "abc"})
    assert mc.describe_change({"field": "playbook"})
    assert mc.describe_change("junk")


# ------------------------------------------------------------ dotenv
def test_dotenv_blank_duplicate_safest_stands(tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_BOT_TOKEN=real-token\n"
            "GS_TELEGRAM_BOT_TOKEN=\n"
            "GS_TELEGRAM_CHAT_ID=  \n"
            "GS_TELEGRAM_CHAT_ID=123\n")
    run_mt5._load_dotenv()
    # Config8c: credential keys joined the safest-stand map,
    # so a blank duplicate after a set token is a conflicting
    # duplicate (modes8a authority shape) — the safest blank
    # stands and is named in the log, never the earlier
    # credential kept armed under a countermanding line.
    # A blank FIRST line is no conflict: the later real
    # chat id still loads.
    assert os.environ["GS_TELEGRAM_BOT_TOKEN"] == ""
    assert os.environ["GS_TELEGRAM_CHAT_ID"] == "123"


def test_dotenv_whitespace_explicit_env_does_not_shadow(
        tmp_path, monkeypatch):
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "   ")
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_BOT_TOKEN=from-file\n")
    run_mt5._load_dotenv()
    assert os.environ["GS_TELEGRAM_BOT_TOKEN"] == "from-file"


def test_dotenv_internal_fate_keys_not_loadable(tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_MT5_DETACHED=1\nGS_MT5_SUPERVISOR_PID=999\n"
            "GS_OK=1\n")
    assert run_mt5._load_dotenv() == 1
    assert "GS_MT5_DETACHED" not in os.environ
    assert "GS_MT5_SUPERVISOR_PID" not in os.environ


def test_dotenv_percent_var_never_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_SECRET_SOURCE", "s3cr3t")
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_CHAT_ID=%GS_SECRET_SOURCE%\n"
            "GS_SYMBOL=${GS_SECRET_SOURCE}\n"
            "GS_MT5_PASSWORD=%literal%pass\n")
    run_mt5._load_dotenv()
    # bare %VAR%/${VAR} is a mistaken expansion: not loaded at all,
    # and certainly never replaced by the secret's value
    assert "GS_TELEGRAM_CHAT_ID" not in os.environ
    assert "GS_SYMBOL" not in os.environ
    # a password may legitimately contain %...%: kept literal
    assert os.environ["GS_MT5_PASSWORD"] == "%literal%pass"


def test_dotenv_case_and_export_shapes(tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "EXPORT gs_telegram_chat_id=42\n"
            "export MT5_TERMINAL_PATH=/x/terminal64.exe\n")
    run_mt5._load_dotenv()
    assert os.environ["GS_TELEGRAM_CHAT_ID"] == "42"
    assert os.environ["MT5_TERMINAL_PATH"] == "/x/terminal64.exe"


def test_dotenv_huge_value_and_file_skipped(tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_BIG=" + "x" * 100_000 + "\nGS_OK=1\n")
    run_mt5._load_dotenv()
    assert "GS_BIG" not in os.environ
    assert os.environ["GS_OK"] == "1"
    _dotenv(tmp_path, monkeypatch, b"GS_OK2=1\n#" + b"a" * 2_000_000)
    assert run_mt5._load_dotenv() == 0
    assert "GS_OK2" not in os.environ


def test_missing_telegram_vars_whitespace_is_missing():
    assert run_mt5._missing_telegram_vars(
        {"GS_TELEGRAM_BOT_TOKEN": "  ",
         "GS_TELEGRAM_CHAT_ID": "\t"}) == [
             "GS_TELEGRAM_BOT_TOKEN", "GS_TELEGRAM_CHAT_ID"]


# ------------------------------------------------------- env parsing
def test_parse_mt5_login_shapes():
    parse = run_mt5._parse_mt5_login
    assert parse("12345") == 12345
    assert parse(" 0012345 ") == 12345
    assert parse('"12345"') == 12345
    for junk in ("", "  ", None, 12345, "١٢٣", "1_000", "+123",
                 "-5", "0", "12.0", "9" * 100, "%GS_LOGIN%",
                 "123\x00"):
        assert parse(junk) is None, junk


def test_resolve_symbol_quoted_and_junk():
    assert run_mt5._resolve_symbol('"XAUUSDm"', {}) == \
        ("XAUUSDm", True)
    assert run_mt5._resolve_symbol(None,
                                   {"GS_SYMBOL": "'XAUUSD.r'"}) == \
        ("XAUUSD.r", True)
    for junk in ("XAU USD", "%GS_SYMBOL%", "XAUUSD\x00", "A" * 100,
                 "XAUUSD;rm", "${X}"):
        assert run_mt5._resolve_symbol(junk, {}) == \
            ("XAUUSD", False), junk
    # broker suffix shapes stay explicit
    assert run_mt5._resolve_symbol("XAUUSD#", {}) == ("XAUUSD#", True)


def test_run_mt5_import_forces_utf8_env():
    env = {**os.environ, "PYTHONUTF8": "0",
           "PYTHONIOENCODING": "cp1252:strict",
           "PYTHONPATH": str(ROOT / "scripts")}
    out = subprocess.run(
        [sys.executable, "-c",
         ("import os, run_mt5; print(os.environ['PYTHONUTF8'],"
          " os.environ['PYTHONIOENCODING'])")],
        capture_output=True, text=True, env=env, timeout=60,
        check=False)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "1 utf-8:replace"


# ------------------------------------------------------------ console
def test_child_env_junk_base_filtered():
    assert child_env("abc")["PYTHONUTF8"] == "1"
    assert child_env(123)["PYTHONUTF8"] == "1"
    env = child_env({1: 2, "GS_X": None, "GS_Y": "a\x00b",
                     "": "v", "A=B": "v", "GS_OK": "1",
                     "PYTHONUTF8": "0"})
    assert env["GS_OK"] == "1"
    assert env["PYTHONUTF8"] == "1"
    for bad in (1, "GS_X", "GS_Y", "", "A=B"):
        assert bad not in env


def test_force_utf8_console_junk_streams_never_raise():
    class Evil:
        @property
        def encoding(self):
            raise RuntimeError("boom")

        def reconfigure(self, **kw):
            pass

    force_utf8_console([Evil()])
    force_utf8_console("abc")
    force_utf8_console(123)
    force_utf8_console(Evil())  # single stream, not a list
