"""Config lane: bad env/.env/persisted config fails closed, never
crashes startup, never silently widens risk or authority."""
from __future__ import annotations

import json
import math

import pytest

from goldenswing.execution.mt5_config import LiveConfigStore
from goldenswing.execution.mt5_runner import (
    MT5RunnerConfig,
    _session_multipliers_from_env,
    _time_exit_bars_from_env,
)
from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    import os
    for key in list(os.environ):
        if key.startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _cfg(monkeypatch, **env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return MT5RunnerConfig.from_env()


# ---------------------------------------------------------- risk cap
@pytest.mark.parametrize("raw", ["abc", "nan", "inf", "-inf", "5",
                                 "2", "-1", "0.5", ""])
def test_bad_risk_pct_falls_back_to_default(monkeypatch, raw):
    assert _cfg(monkeypatch, GS_RISK_PCT=raw).risk_pct == 0.02


def test_good_risk_pct_kept(monkeypatch):
    assert _cfg(monkeypatch, GS_RISK_PCT="0.01").risk_pct == 0.01
    assert _cfg(monkeypatch, GS_RISK_PCT="0").risk_pct == 0.0


def test_direct_bad_risk_pct_validated():
    assert MT5RunnerConfig(risk_pct=float("nan")).risk_pct == 0.02
    assert MT5RunnerConfig(risk_pct=5.0).risk_pct == 0.02
    assert MT5RunnerConfig(risk_pct=0.0).risk_pct == 0.0


# ---------------------------------------------------------- booleans
@pytest.mark.parametrize("raw", ["false", "off", "no", "0", "FALSE"])
def test_bool_env_false_words_disable(monkeypatch, raw):
    cfg = _cfg(monkeypatch, GS_NEWS_PAUSE=raw, GS_ENTRY_GATES=raw,
               GS_STARTUP_GATE=raw, GS_LADDER_ENABLED=raw,
               GS_MT5_POLL_COMMANDS=raw)
    assert cfg.news_pause_enabled is False
    assert cfg.entry_gates_enabled is False
    assert cfg.startup_gate_enabled is False
    assert cfg.ladder_enabled is False
    assert cfg.poll_commands is False


def test_bool_env_invalid_keeps_default(monkeypatch):
    cfg = _cfg(monkeypatch, GS_NEWS_PAUSE="banana",
               GS_LADDER_ENABLED="banana")
    assert cfg.news_pause_enabled is True   # gate stays on
    assert cfg.ladder_enabled is False      # opt-in stays off


def test_allow_live_only_exact_one(monkeypatch):
    for raw in ("true", "yes", "on", "2", "01", ""):
        assert _cfg(monkeypatch,
                    GS_MT5_ALLOW_LIVE=raw).allow_live is False
    assert _cfg(monkeypatch, GS_MT5_ALLOW_LIVE="1").allow_live is True


def test_allow_live_direct_truthy_not_enough():
    assert MT5RunnerConfig(allow_live="yes").allow_live is False
    assert MT5RunnerConfig(allow_live=1).allow_live is False
    assert MT5RunnerConfig(allow_live=True).allow_live is True


# ---------------------------------------------------------- numerics
def test_bad_numerics_fall_back_not_crash(monkeypatch):
    cfg = _cfg(monkeypatch, GS_TERMINAL_PORT="abc",
               GS_FRIDAY_CLOSE_HOUR="99", GS_MT5_MARGIN_SHIELD_PCT="nan",
               GS_LOSS_COOLDOWN_SEC="-5", GS_MT5_POLL_INTERVAL="0",
               GS_MAX_DAILY_TRADES="-3", GS_SCALP_CAP_MINUTES="inf",
               GS_LADDER_RUNGS="0")
    assert cfg.terminal_port == 8899
    assert cfg.friday_close_hour == 15
    assert cfg.margin_shield_pct == 40.0
    assert cfg.loss_cooldown_sec == 300.0
    assert cfg.poll_interval_seconds == 30.0
    assert cfg.max_daily_trades == 0
    assert cfg.scalp_cap_minutes == 15.0
    assert cfg.ladder_rungs == 3


def test_ladder_split_rejected_when_degenerate(monkeypatch):
    for raw in ("nan,0.3,0.2", "2,-1,0", "0.6,0.6", "", "x,y"):
        assert _cfg(monkeypatch,
                    GS_LADDER_SPLIT=raw).ladder_split == (0.5, 0.3, 0.2)
    assert _cfg(monkeypatch,
                GS_LADDER_SPLIT="0.6,0.4").ladder_split == (0.6, 0.4)


def test_empty_symbol_falls_back(monkeypatch):
    assert _cfg(monkeypatch, GS_SYMBOL="  ").symbol == "XAUUSD"
    assert _cfg(monkeypatch, GS_SYMBOL=" XAUUSDm ").symbol == "XAUUSDm"


def test_session_multipliers_reject_degenerate(monkeypatch):
    for raw in ('{"london": NaN}', '{"london": Infinity}',
                '{"london": -2}', '{"london": 100}',
                '{"london": true}'):
        monkeypatch.setenv("GS_SESSION_MULTIPLIERS", raw)
        out = _session_multipliers_from_env()
        assert all(math.isfinite(v) and 0 <= v <= 3
                   for v in out.values()), raw
        assert out["london"] == 1.0, raw  # defaults stand, no half map


def test_time_exit_bars_reject_degenerate(monkeypatch):
    for raw in ('{"clean_trend": -5}', '{"clean_trend": 0}',
                '{"clean_trend": true}', '{"clean_trend": 1.9}'):
        monkeypatch.setenv("GS_TIME_EXIT_BARS", raw)
        out = _time_exit_bars_from_env()
        assert out.get("clean_trend", 72) >= 1, raw
        assert out != {"clean_trend": -5}


# ---------------------------------------------------------- demo gate
class _Acct:
    # Coherent account (feed7a identity equity - free == margin):
    # flat account, no used margin.
    balance = equity = margin_free = 100.0
    margin = 0.0
    currency = "USD"
    login = 1
    leverage = 100
    # deliberately NO trade_mode attribute


class _Lib:
    @staticmethod
    def account_info():
        return _Acct()

    @staticmethod
    def last_error():
        return (0, "ok")


def test_missing_trade_mode_is_not_demo():
    feed = MT5Feed(MT5FeedConfig(), mt5_module=_Lib)
    acct = feed.account_state()
    assert acct["trade_mode"] != 0  # unknown, never assumed demo


# ---------------------------------------------------------- persisted
def test_corrupt_persisted_config_pauses_and_reports(tmp_path):
    path = tmp_path / "mt5_config.json"
    path.write_text("{torn")
    store = LiveConfigStore(path)
    values = store.load()
    assert values["paused"] is True       # fail closed, not unpaused
    assert store.load_error               # loud, not silent


def test_persisted_paused_string_honoured(tmp_path):
    path = tmp_path / "mt5_config.json"
    path.write_text(json.dumps({"paused": "true"}))
    assert LiveConfigStore(path).load()["paused"] is True
    path.write_text(json.dumps({"paused": "banana"}))
    store = LiveConfigStore(path)
    assert store.load()["paused"] is True  # unparseable = paused
    assert store.problems


def test_persisted_disabled_non_list_reported(tmp_path):
    path = tmp_path / "mt5_config.json"
    path.write_text(json.dumps({"disabled_playbooks": "qm_m5"}))
    store = LiveConfigStore(path)
    store.load()
    assert store.problems  # kill switch shape broken = loud


def test_persisted_max_layers_non_integral_dropped(tmp_path):
    path = tmp_path / "mt5_config.json"
    path.write_text(json.dumps({"max_layers": 2.9}))
    assert LiveConfigStore(path).load()["max_layers"] == 3
