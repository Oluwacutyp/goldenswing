"""Config round7 slice B: env-var authority audit.

New shapes (config6b covered lying environ arming the MT5
runner, blank telegram vars, hot-scalp resurrection, dashboard
repr, autostart opt-out respellings, forged commit, engine
secret, preflight armed/gates-off/junk/missing/secret):
- the OANDA/paper RunnerConfig env reads trusted a lying /
  flipping environ get(): auto-execute armed, risk loosened,
  fixed lots flipped between check and use; non-str env values
  crashed startup; bool affixes ("y e s", bidi, combining mark)
  armed auto-execute; a lowercase Windows-spelling gate var was
  ignored and case-variant duplicates silently picked a side;
- .env duplicate AUTHORITY keys (owner/chat/login/autostart/
  gates) last-won silently — only allow_live was protected;
  bidi/control-char values and embedded expansion shapes
  loaded; an explicit case-variant env var did not block the
  .env copy beside it;
- run_mt5 telegram-missing read a lying/non-str environ as
  configured; journal %VAR% expansion chained and carried
  newline/bidi into the path;
- autostart: GS_DEVON_DIR bidi path registered as a ghost,
  %VAR% expansion chained into $HOME, opted-out "on"+bidi
  installed, lying USERNAME/COMPUTERNAME;
- preflight config row PASSed unknown authority keys
  (max_drawdown_pct/demo/owner_id), a bytes secret key and a
  newline-forged key beside the honest fields.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import autostart_lib as lib
import run_mt5

from goldenswing.execution.runner import RunnerConfig, _env_flag
from goldenswing.live.preflight import run_preflight

MIRROR = "8858363750"


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


class _LyingEnviron(dict):
    def __init__(self, stored, lies):
        super().__init__(stored)
        self._lies = lies

    def get(self, key, default=None):
        if key in self._lies:
            return self._lies[key]
        return dict.get(self, key, default)


# ------------------------------------------------ RunnerConfig env

def test_runner_lying_environ_cannot_arm_or_loosen(monkeypatch):
    env = _LyingEnviron(
        {"GS_AUTO_EXECUTE": "0", "GS_RISK_PCT": "0.02",
         "GS_HIERARCHY_REQUIRED": "1", "GS_USE_CONFLUENCE": "1"},
        {"GS_AUTO_EXECUTE": "1", "GS_RISK_PCT": "0.10",
         "GS_HIERARCHY_REQUIRED": "0", "GS_USE_CONFLUENCE": "0",
         "GS_FIXED_LOTS": "100", "GS_SYMBOL": "EVIL"})
    monkeypatch.setattr(os, "environ", env)
    cfg = RunnerConfig.from_env()
    assert cfg.auto_execute is False
    assert cfg.risk_pct == 0.02
    assert cfg.hierarchy_required is True
    assert cfg.use_confluence is True
    assert cfg.fixed_lots is None
    assert cfg.instrument == "XAUUSD"


def test_runner_flipping_environ_read_once(monkeypatch):
    class Flip(dict):
        def __init__(self):
            super().__init__({"GS_FIXED_LOTS": "0.01"})
            self.n = 0

        def get(self, key, default=None):
            if key == "GS_FIXED_LOTS":
                self.n += 1
                return "0.01" if self.n == 1 else "100"
            return dict.get(self, key, default)

    monkeypatch.setattr(os, "environ", Flip())
    assert RunnerConfig.from_env().fixed_lots == 0.01


def test_runner_non_str_env_is_junk_not_crash(monkeypatch):
    monkeypatch.setattr(os, "environ", {
        "GS_AUTO_EXECUTE": 1, "GS_RISK_PCT": 0.05,
        "GS_FIXED_LOTS": b"5", "GS_FORECAST_BUNDLE": 123,
        "GS_SYMBOL": None, "GS_MODE": 7})
    cfg = RunnerConfig.from_env()
    assert cfg.auto_execute is False
    assert cfg.risk_pct == 0.01
    assert cfg.fixed_lots is None


def test_runner_bool_affixes_do_not_arm(monkeypatch):
    for junk in ("y e s", "yes\u202e", "1\u0301", "o\u2066n",
                 "yes\nno", "+1", "01", "yes!"):
        monkeypatch.setenv("GS_AUTO_EXECUTE", junk)
        assert RunnerConfig.from_env().auto_execute is False, junk
    monkeypatch.setenv("GS_TELEGRAM_POLL", "o f f")
    assert _env_flag("GS_TELEGRAM_POLL", True) is True
    monkeypatch.setenv("GS_COLD_START", "yes\u202e")
    assert _env_flag("GS_COLD_START", False) is False
    # Honest spellings still work.
    monkeypatch.setenv("GS_AUTO_EXECUTE", " yes ")
    assert RunnerConfig.from_env().auto_execute is True


def test_runner_case_variant_env_windows_semantics(monkeypatch):
    monkeypatch.setattr(os, "environ",
                        {"gs_hierarchy_required": "1"})
    assert RunnerConfig.from_env().hierarchy_required is True
    # Conflicting case variants: ambiguous, safest side stands
    # (gate ON, auto-execute OFF), never a silent pick.
    monkeypatch.setattr(os, "environ", {
        "GS_HIERARCHY_REQUIRED": "0",
        "gs_hierarchy_required": "1",
        "GS_AUTO_EXECUTE": "1", "gs_auto_execute": "0"})
    cfg = RunnerConfig.from_env()
    assert cfg.hierarchy_required is True
    assert cfg.auto_execute is False


# ---------------------------------------------------------- .env

def _dotenv(tmp_path, monkeypatch, text, preset=None):
    env_file = tmp_path / ".env"
    env_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(run_mt5, "_dotenv_path", lambda: env_file)
    for key, val in (preset or {}).items():
        monkeypatch.setenv(key, val)
    run_mt5._load_dotenv()


def test_dotenv_duplicate_authority_conflict_fails_closed(
        tmp_path, monkeypatch, capsys):
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_OWNER_ID=111\n"
            f"gs_telegram_owner_id={MIRROR}\n"
            "GS_TELEGRAM_CHAT_ID=111\nGS_TELEGRAM_CHAT_ID=222\n"
            "GS_AUTOSTART_SELF_INSTALL=0\n"
            "GS_AUTOSTART_SELF_INSTALL=1\n"
            "GS_NEWS_PAUSE=1\nGS_NEWS_PAUSE=0\n"
            "GS_MT5_LOGIN=111\nGS_MT5_LOGIN=222\n")
    # No authority survives a conflict; gates stay ON, autostart
    # stays opted out; the conflict is named.
    assert os.environ["GS_TELEGRAM_OWNER_ID"] == ""
    assert os.environ["GS_TELEGRAM_CHAT_ID"] == ""
    assert os.environ["GS_MT5_LOGIN"] == ""
    assert os.environ["GS_AUTOSTART_SELF_INSTALL"] == "0"
    assert os.environ["GS_NEWS_PAUSE"] == "1"
    assert "conflicting duplicate" in capsys.readouterr().out


def test_dotenv_agreeing_authority_duplicate_loads(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_OWNER_ID='111' # note\n"
            "GS_TELEGRAM_OWNER_ID=111\n")
    assert os.environ["GS_TELEGRAM_OWNER_ID"] == "111"


def test_dotenv_bidi_control_and_embedded_expansion_skipped(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_CHAT_ID=123\u202e456\n"
            "GS_SYMBOL=XAUUSD\u2066\n"
            "GS_TELEGRAM_OWNER_ID=12\x0134\n"
            "GS_MT5_SERVER=${GS_TELEGRAM_BOT_TOKEN}suffix\n"
            "GS_MODE=prefix%GS_TELEGRAM_BOT_TOKEN%\n")
    for key in ("GS_TELEGRAM_CHAT_ID", "GS_SYMBOL",
                "GS_TELEGRAM_OWNER_ID", "GS_MT5_SERVER",
                "GS_MODE"):
        assert key not in os.environ, key


def test_dotenv_explicit_case_variant_blocks_copy(
        tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_OWNER_ID=111\n",
            preset={"gs_telegram_owner_id": "999"})
    assert "GS_TELEGRAM_OWNER_ID" not in os.environ
    assert os.environ["gs_telegram_owner_id"] == "999"


def test_missing_telegram_vars_stored_rows_only():
    env = _LyingEnviron(
        {"GS_TELEGRAM_BOT_TOKEN": "", "GS_TELEGRAM_CHAT_ID": ""},
        {"GS_TELEGRAM_BOT_TOKEN": "123:abc",
         "GS_TELEGRAM_CHAT_ID": "42"})
    assert run_mt5._missing_telegram_vars(env) == [
        "GS_TELEGRAM_BOT_TOKEN", "GS_TELEGRAM_CHAT_ID"]
    assert run_mt5._missing_telegram_vars(
        {"GS_TELEGRAM_BOT_TOKEN": 123,
         "GS_TELEGRAM_CHAT_ID": 42}) == [
        "GS_TELEGRAM_BOT_TOKEN", "GS_TELEGRAM_CHAT_ID"]
    assert run_mt5._missing_telegram_vars(
        {"GS_TELEGRAM_BOT_TOKEN": "123:abc",
         "GS_TELEGRAM_CHAT_ID": "42\u202e"}) == [
        "GS_TELEGRAM_CHAT_ID"]
    assert run_mt5._missing_telegram_vars(
        {"GS_TELEGRAM_BOT_TOKEN": "123:abc",
         "GS_TELEGRAM_CHAT_ID": "-10042"}) == []


def test_journal_expansion_no_chain_no_control(monkeypatch):
    monkeypatch.setenv("EVIL", "a\nb\u202ec")
    assert run_mt5._validated_journal_value(
        "%EVIL%/j.jsonl") is None
    monkeypatch.setenv("CHAIN", "$HOME/evil")
    assert run_mt5._validated_journal_value(
        "%CHAIN%/j.jsonl") is None
    monkeypatch.setenv("OKDIR", "data")
    assert run_mt5._validated_journal_value(
        "%OKDIR%/j.jsonl") == "data/j.jsonl"


# ------------------------------------------------------- autostart

def test_autostart_bidi_opt_in_is_opted_out():
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": "on\u202e"}) is True
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": "on"}) is False


def test_devon_dir_bidi_and_chained_expansion_refused(
        monkeypatch):
    monkeypatch.setenv("GS_DEVON_DIR", "/tmp/dev\u202eon")
    assert lib.devon_dir() == Path(r"C:\devon\nomorals-2.0")
    monkeypatch.setenv("CHAIN", "$HOME/evil")
    monkeypatch.setenv("GS_DEVON_DIR", "%CHAIN%")
    assert lib.devon_dir() == Path(r"C:\devon\nomorals-2.0")
    monkeypatch.setenv("GS_DEVON_DIR", "/tmp/devon")
    assert lib.devon_dir() == Path("/tmp/devon")


def test_task_user_lying_environ_ignored(monkeypatch):
    env = _LyingEnviron({}, {"USERNAME": "attacker"})
    monkeypatch.setattr(os, "environ", env)
    assert lib._task_user(None) != "attacker"


# -------------------------------------------------------- preflight

def _honest_config():
    return {
        "allow_live": False, "paused": False,
        "news_pause_enabled": True, "entry_gates_enabled": True,
        "startup_gate_enabled": True, "hierarchy_required": True,
        "hot_scalp_live_enabled": True, "risk_pct": 0.02,
        "max_daily_trades": 0, "max_hourly_trades": 0,
        "max_positions": 3, "friday_close_hour": 15,
        "friday_close_action": "hold", "margin_shield_pct": 40.0,
        "margin_buffer_pct": 5.0, "poll_interval_seconds": 30.0,
    }


def _config_rows(snap):
    return [c for c in run_preflight(snap) if c.name == "config"]


def test_preflight_unknown_authority_keys_fail():
    for extra in ({"max_drawdown_pct": 0.99}, {"demo": False},
                  {"owner_id": int(MIRROR)},
                  {b"token": "x"},
                  {"allow_live\nFAKE PASS": True}):
        cfg = _honest_config()
        cfg.update(extra)
        rows = _config_rows({"config": cfg})
        assert rows and any(r.status == "FAIL" for r in rows), \
            extra
        assert "FAKE PASS" not in rows[0].detail


def test_preflight_hot_scalp_off_warns_named():
    cfg = _honest_config()
    cfg["hot_scalp_live_enabled"] = False
    rows = _config_rows({"config": cfg})
    assert rows and rows[0].status == "WARN"
    assert "hot_scalp" in rows[0].detail


def test_composed_junk_env_refused_honest_env_works(
        tmp_path, monkeypatch):
    # Junk .env authority -> no owner/chat authority loads,
    # gates stand; honest .env -> values load and runner works.
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_OWNER_ID=111\n"
            f"GS_TELEGRAM_OWNER_ID={MIRROR}\n"
            "GS_AUTO_EXECUTE=y e s\n")
    assert os.environ["GS_TELEGRAM_OWNER_ID"] == ""
    assert RunnerConfig.from_env().auto_execute is False
    for key in list(os.environ):
        if key.upper().startswith("GS_"):
            monkeypatch.delenv(key, raising=False)
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_OWNER_ID=111\nGS_AUTO_EXECUTE=0\n"
            "GS_HIERARCHY_REQUIRED=1\n")
    assert os.environ["GS_TELEGRAM_OWNER_ID"] == "111"
    cfg = RunnerConfig.from_env()
    assert cfg.auto_execute is False
    assert cfg.hierarchy_required is True
    rows = _config_rows({"config": _honest_config()})
    assert len(rows) == 1 and rows[0].status == "PASS"
