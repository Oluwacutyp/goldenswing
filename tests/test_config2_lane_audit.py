"""Config lane 2: degenerate config/env fails closed everywhere
the first lane did not reach — direct-construction booleans and
numerics, feed configs, .env shape, sender/brain/engine env."""
from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

import pytest

from goldenswing.alerts.email import EmailSender
from goldenswing.alerts.outbox import resolve_outbox
from goldenswing.engine.runtime import load_or_create_secret
from goldenswing.execution.judgment_brain import (
    BrainJudgmentProvider,
)
from goldenswing.execution.mt5_config import (
    LiveConfigStore,
    parse_set,
)
from goldenswing.execution.mt5_runner import MT5RunnerConfig
from goldenswing.execution.runner import RunnerConfig
from goldenswing.feed.mt5 import MT5FeedConfig, mt5_login_from_env
from goldenswing.feed.oanda import (
    MultiOandaFeed,
    MultiOandaFeedConfig,
    OandaFeedConfig,
)
from goldenswing.feed.poll import FeedConfig


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith(("GS_", "MT5_", "OANDA_")):
            monkeypatch.delenv(key, raising=False)


# ------------------------------------------------ MT5RunnerConfig
@pytest.mark.parametrize("attr", [
    "ladder_enabled", "paused", "manipulation_filter",
    "news_pause_enabled", "entry_gates_enabled",
    "startup_gate_enabled", "hot_scalp_live_enabled",
    "hierarchy_required", "poll_commands", "dxy_enabled",
    "score_decay_enabled", "funnel_enabled",
])
def test_mt5_string_false_is_false(attr):
    # "false" is truthy in Python: it used to ENABLE the ladder.
    assert getattr(MT5RunnerConfig(**{attr: "false"}), attr) \
        is False
    assert getattr(MT5RunnerConfig(**{attr: "true"}), attr) \
        is True
    assert getattr(MT5RunnerConfig(**{attr: "banana"}), attr) \
        is getattr(MT5RunnerConfig(), attr)


def test_mt5_degenerate_numerics_default():
    cfg = MT5RunnerConfig(
        layer_min_profit_r=float("nan"),
        breakeven_backstop_r=-1,
        counter_journey_min_room_r=float("nan"),
        judgment_thesis_ttl_hours=float("inf"),
        judgment_thesis_min_margin=5,
        monthly_target=float("nan"))
    assert cfg.layer_min_profit_r == 0.5
    assert cfg.breakeven_backstop_r == 2.0
    assert cfg.counter_journey_min_room_r == 3.0
    assert cfg.judgment_thesis_ttl_hours == 24.0
    assert cfg.judgment_thesis_min_margin == 0.08
    assert cfg.monthly_target is None


def test_mt5_degenerate_ints_default():
    cfg = MT5RunnerConfig(
        reconcile_every_ticks=0,  # was ZeroDivisionError in loop
        tick_csv_retain_days=-5, magic=True,
        max_daily_trades_per_style=-1, max_positions=99,
        signal_gap_bars=-1, pending_expiry_bars=0)
    assert cfg.reconcile_every_ticks == 20
    assert cfg.tick_csv_retain_days == 30
    assert cfg.magic == 260101
    assert cfg.max_daily_trades_per_style == 12
    assert cfg.max_positions == 3
    assert cfg.signal_gap_bars == 0
    assert cfg.pending_expiry_bars == 4


def test_mt5_maps_and_name_tuples():
    cfg = MT5RunnerConfig(
        session_multipliers={"london": float("nan")},
        time_exit_bars={"clean_trend": -5},
        scalp_playbooks="qm_m5",
        disabled_playbooks="qm_m5",
        execute_playbooks="qm_m5")
    assert all(math.isfinite(v) and 0 <= v <= 3
               for v in cfg.session_multipliers.values())
    assert cfg.time_exit_bars["clean_trend"] >= 1
    # A bare string is one name, never a substring container.
    assert cfg.scalp_playbooks == ("qm_m5",)
    assert cfg.disabled_playbooks == ("qm_m5",)
    assert cfg.execute_playbooks == ("qm_m5",)
    assert MT5RunnerConfig(
        session_multipliers="junk").session_multipliers[
            "london"] == 1.0


def test_mt5_paths_symbol_host_token():
    cfg = MT5RunnerConfig(
        journal_path="/tmp/x.jsonl", symbol="XAUUSD\x00evil",
        terminal_host="", dashboard_token="  tok  ",
        chart_style="junk", breakeven_mode="junk",
        news_preprint_action="junk")
    assert isinstance(cfg.journal_path, Path)
    assert cfg.symbol == "XAUUSD"
    assert cfg.terminal_host == "127.0.0.1"
    assert cfg.dashboard_token == "tok"
    assert cfg.chart_style == "classic"
    assert cfg.breakeven_mode == "earned"
    assert cfg.news_preprint_action == "be"
    # Junk sizing/judgment modes stay visible: normalizing
    # would widen authority a junk value refused.
    assert MT5RunnerConfig(sizing_mode="legacy").sizing_mode \
        == "legacy"


def test_mt5_from_env_typo_override_raises():
    with pytest.raises(TypeError):
        MT5RunnerConfig.from_env(risk_pcnt=0.01)


# ------------------------------------------------ RunnerConfig
def test_runner_env_bool_words(monkeypatch):
    monkeypatch.setenv("GS_USE_CONFLUENCE", "true")
    monkeypatch.setenv("GS_HIERARCHY_REQUIRED", "true")
    monkeypatch.setenv("GS_AUTO_EXECUTE", "yes")
    cfg = RunnerConfig.from_env()
    # Only-"1" parsing used to read all three as off.
    assert cfg.use_confluence is True
    assert cfg.hierarchy_required is True
    assert cfg.auto_execute is True
    monkeypatch.setenv("GS_USE_CONFLUENCE", "false")
    assert RunnerConfig.from_env().use_confluence is False


def test_runner_validate_degenerate():
    cfg = RunnerConfig(
        auto_execute="false", instrument="  ",
        chart_style="junk", journal_path="/tmp/x.jsonl",
        min_gap_bars=10 ** 9).validate()
    assert cfg.auto_execute is False
    assert cfg.instrument == "XAUUSD"
    assert cfg.chart_style == "signal"
    assert isinstance(cfg.journal_path, Path)
    assert cfg.min_gap_bars == 0


# ------------------------------------------------ feed configs
def test_mt5_feed_config_degenerate():
    cfg = MT5FeedConfig(
        symbol="  ", granularities="H1", auxiliary_tfs="M1",
        login="abc", utc_offset_hours=float("nan"),
        max_connect_attempts=0, max_fetch_retries=-1,
        tick_interval=0, warm_bars={"H1": -5},
        symbol_explicit="false")
    assert cfg.symbol == "XAUUSD"
    assert cfg.granularities == ("H1",)
    assert cfg.auxiliary_tfs == ("M1",)
    assert cfg.login is None
    assert cfg.utc_offset_hours is None  # auto-calibrate
    assert cfg.max_connect_attempts == 5
    assert cfg.max_fetch_retries == 3
    assert cfg.tick_interval == 0.25
    assert cfg.warm_bars["H1"] == 2000
    assert cfg.symbol_explicit is False
    assert MT5FeedConfig(warm_bars="junk").warm_bars["H1"] \
        == 2000
    assert MT5FeedConfig(utc_offset_hours=3).utc_offset_hours \
        == 3.0


def test_login_from_env_never_crashes(monkeypatch):
    monkeypatch.setenv("GS_MT5_LOGIN", "abc")
    assert mt5_login_from_env() is None
    monkeypatch.setenv("GS_MT5_LOGIN", "-5")
    assert mt5_login_from_env() is None
    monkeypatch.setenv("GS_MT5_LOGIN", " 12345 ")
    assert mt5_login_from_env() == 12345
    monkeypatch.delenv("GS_MT5_LOGIN")
    assert mt5_login_from_env() is None


def test_oanda_poll_config_degenerate():
    cfg = OandaFeedConfig(
        poll_seconds=0, max_range_atr_mult=float("nan"),
        stale_poll_minutes=float("nan"), weekend_grace="false",
        cross_check="false", warm_bars=-5, instrument="")
    assert cfg.poll_seconds == 300.0
    assert cfg.max_range_atr_mult == 8.0
    assert cfg.stale_poll_minutes == 30.0
    assert cfg.weekend_grace is False
    assert cfg.cross_check is False
    assert cfg.warm_bars == 2000
    assert cfg.instrument == "XAU_USD"
    multi = MultiOandaFeed(
        MultiOandaFeedConfig(granularities="H1"))
    assert list(multi.feeds) == ["H1"]  # not ['H', '1']
    poll = FeedConfig(poll_seconds=float("nan"),
                      recent_days=-1, weekend_grace="false")
    assert poll.poll_seconds == 300.0
    assert poll.recent_days == 5
    assert poll.weekend_grace is False


# ------------------------------------------------ sender/brain
def test_email_sender_degenerate():
    assert EmailSender(port=True).port == 587
    assert EmailSender(port=587.9).port == 587
    assert EmailSender(timeout=float("nan")).timeout == 30.0
    assert EmailSender(timeout=-1).timeout == 30.0
    assert EmailSender(host="  ", recipient="a@b").mode \
        == "outbox"


def test_brain_provider_degenerate():
    base = {"GS_JUDGMENT_BRAIN_API_KEY": "k",
            "GS_JUDGMENT_BRAIN_MODEL": "m"}
    assert BrainJudgmentProvider.from_env(
        {**base, "GS_JUDGMENT_BRAIN_URL":
         "file:///etc/passwd"}) is None
    assert BrainJudgmentProvider.from_env(
        {**base, "GS_JUDGMENT_BRAIN_PROVIDER": "junk",
         "GS_JUDGMENT_BRAIN_URL": "https://x.example"}) is None
    assert BrainJudgmentProvider.from_env(
        {"GS_JUDGMENT_BRAIN_API_KEY": 123,
         "GS_JUDGMENT_BRAIN_MODEL": "m"}) is None
    ok = BrainJudgmentProvider.from_env(base)
    assert ok is not None and ok.available()
    direct = BrainJudgmentProvider(
        url="https://x.example", api_key="k", model="m",
        timeout_s=float("nan"))
    assert direct.timeout_s == 15.0


def test_engine_secret_degenerate(tmp_path, monkeypatch):
    path = tmp_path / ".engine_secret"
    path.write_bytes(b"")
    secret = load_or_create_secret(path)
    assert len(secret) >= 32
    assert path.read_bytes() == secret
    monkeypatch.setenv("GS_ENGINE_SECRET", "   ")
    assert load_or_create_secret(path) == secret


def test_outbox_blank_env(monkeypatch):
    monkeypatch.setenv("GS_ALERT_OUTBOX", "   ")
    assert resolve_outbox().name == "alert_outbox"
    assert resolve_outbox("").name == "alert_outbox"


def test_worker_kwargs_degenerate(monkeypatch):
    from goldenswing.execution.mt5_isolated import _WorkerClient
    monkeypatch.setenv("GS_MT5_WORKER_MT5_KWARGS", "{junk")
    with pytest.raises(ValueError, match="not valid JSON"):
        _WorkerClient()
    monkeypatch.setenv("GS_MT5_WORKER_MT5_KWARGS", "[1,2]")
    with pytest.raises(ValueError, match="JSON object"):
        _WorkerClient()


# ------------------------------------------------ persisted/.env
def test_persisted_config_utf16_and_bom(tmp_path):
    path = tmp_path / "mt5_config.json"
    path.write_bytes(json.dumps(
        {"paused": True, "max_layers": 1}).encode("utf-16"))
    values = LiveConfigStore(path).load()  # was UnicodeDecodeError
    assert values["paused"] is True
    assert values["max_layers"] == 1
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(
        {"paused": True}).encode())
    assert LiveConfigStore(path).load()["paused"] is True


def test_parse_set_degenerate():
    assert parse_set("max_layers", None)[0] is None
    assert parse_set("monthly_target", "1e308")[0] is None
    assert parse_set(None, "x")[0] is None


def test_dotenv_degenerate(tmp_path, monkeypatch):
    sys.path.insert(
        0, str(Path(__file__).resolve().parent.parent
               / "scripts"))
    import run_mt5
    env_file = tmp_path / ".env"
    monkeypatch.setattr(run_mt5, "_dotenv_path",
                        lambda: env_file)
    env_file.write_bytes(
        b"GS_FOO=bar\x00baz\n"          # was ValueError crash
        b"GS_FOO-BAR=x\n"               # junk key shape
        b"GS_BAR='unterminated\n"       # quote rode into value
        b"export\tGS_OK=1\n")
    assert run_mt5._load_dotenv() == 1
    assert os.environ["GS_OK"] == "1"
    assert "GS_FOO" not in os.environ
    assert "GS_BAR" not in os.environ
