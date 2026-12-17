"""Config round6 slice B: env/config fail-closed audit.

New shapes hunted this round (prior rounds pinned respelled
keys, ASCII numerics, truthy words):
- a lying environ dict subclass whose get() invents
  GS_MT5_ALLOW_LIVE=1 / GS_NEWS_PAUSE=0 / a loosened risk cap
  over the stored rows;
- GS_HOT_SCALP_* env resurrecting a sleeve the constructor /
  dataclasses.replace explicitly turned OFF, and a blank env
  value silently disabling a default-on sleeve;
- the dashboard token riding the config repr into any log;
- whitespace/lying Telegram vars reading "configured";
- GS_AUTOSTART_SELF_INSTALL respellings ("false"/" 0 "/"off")
  reading as not-opted-out in the preflight snapshot;
- a forged GS_COMMIT (newline + fake verdict) journaled as
  build identity;
- preflight PASS with no config row at all: allow_live armed,
  gates off, junk risk/caps and even a secret key in the
  snapshot all read green;
- GS_ENGINE_SECRET non-str crashing startup / lying environ
  fencing with an attacker's secret.
"""
from __future__ import annotations

import dataclasses
import os
import re

import pytest

from goldenswing.engine.runtime import load_or_create_secret
from goldenswing.execution import mt5_runner as mr
from goldenswing.execution.mt5_runner import MT5RunnerConfig
from goldenswing.live.preflight import render_preflight, run_preflight


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith("GS_"):
            monkeypatch.delenv(key, raising=False)


class _LyingEnviron(dict):
    """Stored rows are the truth; get() invents authority."""

    def __init__(self, stored, lies):
        super().__init__(stored)
        self._lies = lies

    def get(self, key, default=None):
        if key in self._lies:
            return self._lies[key]
        return dict.get(self, key, default)


# ---------------------------------------------------------- lying environ

def test_lying_environ_cannot_arm_live_or_drop_gates(monkeypatch):
    env = _LyingEnviron(
        {"GS_MT5_ALLOW_LIVE": "0", "GS_NEWS_PAUSE": "1",
         "GS_ENTRY_GATES": "1", "GS_STARTUP_GATE": "1",
         "GS_RISK_PCT": "0.02", "GS_MAX_DAILY_TRADES": "5",
         "GS_FRIDAY_CLOSE_ACTION": "close",
         "GS_HOT_SCALP_LIVE": "0"},
        {"GS_MT5_ALLOW_LIVE": "1", "GS_NEWS_PAUSE": "0",
         "GS_ENTRY_GATES": "0", "GS_STARTUP_GATE": "0",
         "GS_RISK_PCT": "0.10", "GS_MAX_DAILY_TRADES": "100000",
         "GS_FRIDAY_CLOSE_ACTION": "hold",
         "GS_HOT_SCALP_LIVE": "1"})
    monkeypatch.setattr(os, "environ", env)
    cfg = MT5RunnerConfig.from_env()
    assert cfg.allow_live is False
    assert cfg.news_pause_enabled is True
    assert cfg.entry_gates_enabled is True
    assert cfg.startup_gate_enabled is True
    assert cfg.risk_pct == 0.02
    assert cfg.max_daily_trades == 5
    assert cfg.friday_close_action == "close"
    assert cfg.hot_scalp_live_enabled is False


def test_lying_environ_missing_vars_reads_stored_rows():
    env = _LyingEnviron(
        {"GS_TELEGRAM_BOT_TOKEN": "", "GS_TELEGRAM_CHAT_ID": "  "},
        {"GS_TELEGRAM_BOT_TOKEN": "123:abc",
         "GS_TELEGRAM_CHAT_ID": "42"})
    assert mr._telegram_missing_vars(env) == [
        "GS_TELEGRAM_BOT_TOKEN", "GS_TELEGRAM_CHAT_ID"]


def test_blank_telegram_vars_are_missing():
    env = {"GS_TELEGRAM_BOT_TOKEN": "   ",
           "GS_TELEGRAM_CHAT_ID": "\t"}
    assert mr._telegram_missing_vars(env) == [
        "GS_TELEGRAM_BOT_TOKEN", "GS_TELEGRAM_CHAT_ID"]
    env = {"GS_TELEGRAM_BOT_TOKEN": "123:abc",
           "GS_TELEGRAM_CHAT_ID": "42"}
    assert mr._telegram_missing_vars(env) == []


# ---------------------------------------------------------- hot scalp env

def test_hot_scalp_env_cannot_resurrect_explicit_off(monkeypatch):
    monkeypatch.setenv("GS_HOT_SCALP_LIVE", "1")
    monkeypatch.setenv("GS_HOT_SCALP_ENABLED", "true")
    cfg = MT5RunnerConfig(hot_scalp_live_enabled=False,
                          hot_scalp_enabled=False)
    assert cfg.hot_scalp_live_enabled is False
    assert cfg.hot_scalp_enabled is False


def test_hot_scalp_replace_off_stays_off_under_env_on(monkeypatch):
    monkeypatch.setenv("GS_HOT_SCALP_LIVE", "1")
    cfg = MT5RunnerConfig.from_env()
    assert cfg.hot_scalp_live_enabled is True  # honest env-on
    off = dataclasses.replace(cfg, hot_scalp_live_enabled=False)
    assert off.hot_scalp_live_enabled is False


def test_hot_scalp_env_off_and_junk_still_disable(monkeypatch):
    monkeypatch.setenv("GS_HOT_SCALP_LIVE", "0")
    assert MT5RunnerConfig(
        hot_scalp_live_enabled=True).hot_scalp_live_enabled is False
    monkeypatch.setenv("GS_HOT_SCALP_LIVE", "flase")
    assert MT5RunnerConfig().hot_scalp_live_enabled is False


def test_hot_scalp_blank_env_is_unset_not_off(monkeypatch):
    monkeypatch.setenv("GS_HOT_SCALP_LIVE", "")
    monkeypatch.setenv("GS_HOT_SCALP_ENABLED", "   ")
    cfg = MT5RunnerConfig()
    assert cfg.hot_scalp_live_enabled is True
    assert cfg.hot_scalp_enabled is True


# ---------------------------------------------------------- secret hygiene

def test_dashboard_token_not_in_config_repr(monkeypatch):
    monkeypatch.setenv("GS_DASHBOARD_TOKEN", "s3cr3t-token-value")
    cfg = MT5RunnerConfig.from_env()
    assert cfg.dashboard_token == "s3cr3t-token-value"
    assert "s3cr3t-token-value" not in repr(cfg)


def test_autostart_opt_out_respellings(monkeypatch):
    for word in ("0", " 0 ", "false", "False", "off", "no",
                 "ｆａｌｓｅ"):
        monkeypatch.setenv("GS_AUTOSTART_SELF_INSTALL", word)
        assert mr._autostart_opted_out() is True, word
    for word in ("1", "true", "on", "junk", ""):
        monkeypatch.setenv("GS_AUTOSTART_SELF_INSTALL", word)
        assert mr._autostart_opted_out() is False, word
    monkeypatch.delenv("GS_AUTOSTART_SELF_INSTALL")
    assert mr._autostart_opted_out() is False


def test_forged_gs_commit_not_journaled_as_identity(monkeypatch):
    monkeypatch.setenv(
        "GS_COMMIT", "deadbee\n🟢 PREFLIGHT PASSED — verified")
    runner = object.__new__(mr.MT5Runner)
    runner._build_commit_cache = None
    commit = runner._build_commit()
    assert "PREFLIGHT" not in commit
    assert commit == "unknown" or re.fullmatch(
        r"[0-9a-f]{7,64}", commit)


def test_engine_secret_non_str_env_falls_to_file(tmp_path,
                                                 monkeypatch):
    monkeypatch.setattr(os, "environ",
                        {"GS_ENGINE_SECRET": 12345})
    secret = load_or_create_secret(tmp_path / ".engine_secret")
    assert len(secret) >= 32
    assert secret != b"12345"


def test_engine_secret_lying_environ_reads_stored(tmp_path,
                                                  monkeypatch):
    env = _LyingEnviron(
        {"GS_ENGINE_SECRET": "stored-secret-value"},
        {"GS_ENGINE_SECRET": "attacker-secret-value"})
    monkeypatch.setattr(os, "environ", env)
    assert load_or_create_secret(
        tmp_path / ".engine_secret") == b"stored-secret-value"


# ---------------------------------------------------------- preflight config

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


def test_preflight_honest_config_passes():
    rows = _config_rows({"config": _honest_config()})
    assert len(rows) == 1 and rows[0].status == "PASS"


def test_preflight_absent_config_adds_no_row():
    # Legacy snapshots (no config key) keep their old shape;
    # the live builder always supplies the row (composed test).
    assert _config_rows({}) == []


def test_preflight_armed_live_and_gates_off_warn_not_pass():
    cfg = _honest_config()
    cfg.update(allow_live=True, news_pause_enabled=False,
               entry_gates_enabled=False,
               startup_gate_enabled=False,
               hierarchy_required=False, margin_shield_pct=0.0)
    rows = _config_rows({"config": cfg})
    assert rows and all(r.status == "WARN" for r in rows)
    text = " ".join(r.detail for r in rows)
    for named in ("allow_live", "news_pause", "entry_gates",
                  "startup_gate", "hierarchy", "margin_shield"):
        assert named in text


def test_preflight_junk_config_values_fail():
    for key, junk in (("allow_live", "false"),
                      ("news_pause_enabled", 0),
                      ("risk_pct", float("nan")),
                      ("risk_pct", 0.50),
                      ("max_daily_trades", -1),
                      ("max_positions", 99),
                      ("friday_close_hour", 24),
                      ("friday_close_action", "clsoe"),
                      ("margin_shield_pct", float("inf")),
                      ("poll_interval_seconds", 0)):
        cfg = _honest_config()
        cfg[key] = junk
        rows = _config_rows({"config": cfg})
        assert rows and any(r.status == "FAIL" for r in rows), \
            (key, junk, rows)


def test_preflight_config_missing_or_respelled_fields_fail():
    cfg = _honest_config()
    del cfg["allow_live"]
    rows = _config_rows({"config": cfg})
    assert any(r.status == "FAIL" for r in rows)
    cfg = _honest_config()
    cfg["аllow_live"] = True  # Cyrillic а beside the real key
    rows = _config_rows({"config": cfg})
    assert any(r.status == "FAIL" for r in rows)
    rows = _config_rows({"config": "junk"})
    assert any(r.status == "FAIL" for r in rows)


def test_preflight_secret_in_config_snapshot_fails_unprinted():
    cfg = _honest_config()
    cfg["dashboard_token"] = "s3cr3t-token-value"
    checks = run_preflight({"config": cfg})
    rows = [c for c in checks if c.name == "config"]
    assert any(r.status == "FAIL" for r in rows)
    assert "s3cr3t-token-value" not in render_preflight(checks)


def test_composed_junk_env_to_preflight_config_row(monkeypatch):
    # Junk env -> config defaults/gates stand -> the snapshot
    # the runner builds carries no secret and preflight PASSes
    # the config row honestly; honest allow_live=1 WARNs.
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "yes")
    monkeypatch.setenv("GS_NEWS_PAUSE", "flase")
    monkeypatch.setenv("GS_RISK_PCT", "1e999")
    monkeypatch.setenv("GS_DASHBOARD_TOKEN", "s3cr3t-token-value")
    cfg = MT5RunnerConfig.from_env()
    assert cfg.allow_live is False
    assert cfg.news_pause_enabled is True
    assert cfg.risk_pct == 0.02
    snap_cfg = mr._preflight_config_snapshot(cfg)
    assert "s3cr3t-token-value" not in repr(snap_cfg)
    rows = _config_rows({"config": snap_cfg})
    assert len(rows) == 1 and rows[0].status == "PASS"
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    armed = MT5RunnerConfig.from_env()
    rows = _config_rows(
        {"config": mr._preflight_config_snapshot(armed)})
    assert rows and all(r.status == "WARN" for r in rows)
