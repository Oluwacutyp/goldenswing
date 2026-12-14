"""Config lane 3: bool-word env sites outside the config classes,
demo-gate type strictness, whitespace secret = unconfigured."""
from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in list(os.environ):
        if k.startswith(("GS_", "MT5_")):
            monkeypatch.delenv(k, raising=False)


def test_env_flag_words(monkeypatch):
    from goldenswing.execution.runner import _env_flag
    for raw, want in [("true", True), ("YES", True), ("on", True),
                      ("1", True), ("false", False), ("off", False),
                      ("0", False), ("no", False)]:
        monkeypatch.setenv("GS_X_FLAG", raw)
        assert _env_flag("GS_X_FLAG", not want) is want
    monkeypatch.setenv("GS_X_FLAG", "junk")
    assert _env_flag("GS_X_FLAG", True) is True
    assert _env_flag("GS_X_FLAG", False) is False
    monkeypatch.delenv("GS_X_FLAG")
    assert _env_flag("GS_X_FLAG", True) is True


def test_demo_gate_type_strict():
    from goldenswing.execution.mt5_runner import _is_proven_demo
    assert _is_proven_demo({"trade_mode": 0}) is True
    for junk in (False, 0.0, "0", None, 1, 2, -1):
        assert _is_proven_demo({"trade_mode": junk}) is False
    assert _is_proven_demo({}) is False
    assert _is_proven_demo(None) is False


def test_telegram_whitespace_token_unconfigured(monkeypatch, tmp_path):
    from goldenswing.alerts.telegram import TelegramSender
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "   ")
    s = TelegramSender(chat_id="123", outbox_dir=tmp_path)
    assert not s.bot_token
    monkeypatch.setenv("GS_TELEGRAM_BOT_TOKEN", "  abc:def  ")
    s = TelegramSender(chat_id="123", outbox_dir=tmp_path)
    assert s.bot_token == "abc:def"


def test_allow_live_exact_one(monkeypatch):
    from goldenswing.execution.mt5_runner import MT5RunnerConfig
    for raw in ("true", "yes", "on", "2", "junk"):
        monkeypatch.setenv("GS_MT5_ALLOW_LIVE", raw)
        assert MT5RunnerConfig.from_env().allow_live is False
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    assert MT5RunnerConfig.from_env().allow_live is True
