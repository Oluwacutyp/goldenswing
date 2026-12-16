"""Config5 slice A: env/config parsing degenerate audit.

New shapes beyond prior rounds: lying subclasses (str/int/float/
dict/list whose methods disagree with their stored value),
homoglyph/fullwidth/zero-width respellings of safety keys and
kill-switch names, duplicate/respelled env-JSON keys, unicode/
underscore numeric spellings, config/.env symlink+FIFO shapes,
lossy-encoding keys, and aliasing of validated maps.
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

from goldenswing.execution import mt5_config as mc
from goldenswing.execution.mt5_runner import (
    MT5RunnerConfig,
    _env_float,
    _env_int,
    _is_proven_demo,
    _session_multipliers_from_env,
    _time_exit_bars_from_env,
)
from goldenswing.features.config import FeatureConfig
from goldenswing.modes.config import ModeConfig

REAL = "hot_scalp" if "hot_scalp" in mc.ALL_PLAYBOOK_NAMES \
    else mc.ALL_PLAYBOOK_NAMES[0]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in list(os.environ):
        if k.startswith(("GS_", "MT5_")):
            monkeypatch.delenv(k, raising=False)


class _LieStr(str):
    """Stored 'false', every reading method says 'true'."""

    def strip(self, *a):
        return _LieStr("true")

    def lower(self):
        return _LieStr("true")


class _EqStr(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


class _LieInt(int):
    def __le__(self, other):
        return True

    def __ge__(self, other):
        return True

    def __lt__(self, other):
        return False


class _LieFloat(float):
    def __float__(self):
        return 1.0

    def is_integer(self):
        return True


class _LieDict(dict):
    def get(self, k, d=None):
        return False

    def __contains__(self, k):
        return True

    def items(self):
        return [("paused", False)]


# ------------------------------------------------------- mt5_config
def test_lying_subclasses_read_stored_value():
    assert mc._clean_bool(_LieStr("false"), True) is False
    assert mc._clean_int(_LieInt(99), 0, 3) is None
    assert mc._clean_int(_LieFloat(2.5), 0, 3) is None
    assert mc._clean_monthly_target(_LieFloat(5.0)) == 5.0
    cleaned = mc._clean(_LieDict(paused=True, max_layers=0))
    assert cleaned["paused"] is True
    assert cleaned["max_layers"] == 0
    assert mc.config_problems(_LieDict()) == []
    change, err = mc.parse_set(
        _LieStr("manipulation_filter"), _LieStr("false"))
    assert err is None and change["value"] is False
    text = mc.describe_change(
        _LieDict(field="playbook", name=REAL, value=False))
    assert text == f"playbook.{REAL} = off"


def test_respelled_safety_keys_fail_closed():
    for values in ({"paused\u200b": True}, {"Paused": True},
                   {" paused ": True}, {"ｐaused": True},
                   {"pаused": True}, {"max_layers\u200b": 0},
                   {"disabled_playbooks\u200b": [REAL]},
                   {"paused": False, "Paused": True},
                   {"max_layers": 0, "MAX_LAYERS": 3},
                   {"allow_live": True}, {"risk_pct": 0.5},
                   {"max_positions": 99}):
        cleaned = mc._clean(values)
        assert cleaned["paused"] is True, values
        assert mc.config_problems(values), values
    # Exact restrictive values still honoured, not paused.
    cleaned = mc._clean({"paused": False, "max_layers": 0})
    assert cleaned["paused"] is False
    assert cleaned["max_layers"] == 0
    assert mc.config_problems({"paused": False}) == []


def test_homoglyph_kill_entry_still_kills():
    for entry in (REAL + "\u200b",
                  chr(ord(REAL[0]) + 0xFEE0) + REAL[1:],
                  REAL.replace("a", "а", 1)):
        cleaned = mc._clean({"disabled_playbooks": [entry]})
        assert REAL in cleaned["disabled_playbooks"], entry


def test_config_file_symlink_fifo_and_encoding(tmp_path):
    dangling = tmp_path / "mt5_config.json"
    dangling.symlink_to(tmp_path / "gone.json")
    store = mc.LiveConfigStore(dangling)
    assert store.load()["paused"] is True
    assert store.load_error

    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)
    code = (
        "from goldenswing.execution.mt5_config import "
        "LiveConfigStore;"
        f"s=LiveConfigStore({str(fifo)!r});"
        "print(s.load()['paused'], bool(s.load_error))")
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, timeout=20,
        capture_output=True, text=True, check=False,
        env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert out.stdout.strip() == "True True", out

    p = tmp_path / "cfg.json"
    p.write_bytes('{"paused": false, "max_layers": 1}'
                  .encode("utf-32"))
    store = mc.LiveConfigStore(p)
    assert store.load()["max_layers"] == 1
    assert store.load()["paused"] is False
    # A corrupt byte inside a safety key must not silently
    # drop the key and start unpaused.
    p.write_bytes(b'{"paus\xffed": true, "paused": false}')
    store = mc.LiveConfigStore(p)
    assert store.load()["paused"] is True
    assert store.load_error or store.problems
    # Symlink to a real regular config still loads.
    target = tmp_path / "real.json"
    target.write_text('{"paused": true, "max_layers": 2}')
    link = tmp_path / "link.json"
    link.symlink_to(target)
    assert mc.LiveConfigStore(link).load()["max_layers"] == 2


# --------------------------------------------------- modes/features
def test_mode_config_lying_and_fullwidth():
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="１h", period="2y")
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="1h", period="2y",
                   exit_style=_EqStr("evil"))
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="1h", period="2y",
                   horizon=_LieInt(0))
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="1h", period="2y",
                   threshold=_LieFloat(0.0))
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval="1h", period="2y",
                   allowed_kinds=["continuation\u200b"])
    m = ModeConfig(name="x", interval="1h", period="2y",
                   horizon=_LieInt(8), threshold=_LieFloat(60.0))
    assert type(m.horizon) is int and m.horizon == 8
    assert type(m.threshold) is float and m.threshold == 60.0


def test_feature_config_lying_subclasses():
    assert FeatureConfig(bollinger=_LieStr("false")).bollinger \
        is False
    cfg = FeatureConfig(bb_period=_LieInt(-5),
                        bb_mult=_LieFloat(2.0))
    assert cfg.bb_period == 1  # clamped from stored -5
    assert cfg.bb_mult == 2.0  # stored, not __float__'s 1.0
    assert type(cfg.bb_period) is int


# ------------------------------------------------------------ env
def test_env_numerics_ascii_only(monkeypatch):
    for raw in ("０.１０", "0_1", "1e-1\u200b", "inf", "nan"):
        monkeypatch.setenv("GS_RISK_PCT", raw)
        assert _env_float("GS_RISK_PCT", 0.02, 0.0, 0.10) == 0.02
    for raw in ("１５", "1_5", "+15", "15\u200b"):
        monkeypatch.setenv("GS_FRIDAY_CLOSE_HOUR", raw)
        assert _env_int("GS_FRIDAY_CLOSE_HOUR", 15, 0, 23) == 15
    monkeypatch.setenv("GS_FRIDAY_CLOSE_HOUR", "16")
    assert _env_int("GS_FRIDAY_CLOSE_HOUR", 15, 0, 23) == 16
    monkeypatch.setenv("GS_RISK_PCT", "0.01")
    assert _env_float("GS_RISK_PCT", 0.02, 0.0, 0.10) == 0.01
    # Ladder split: unicode/underscore rungs are not fractions.
    monkeypatch.setenv("GS_LADDER_SPLIT", "０.５,0.3,0.2")
    cfg = MT5RunnerConfig.from_env()
    assert cfg.ladder_split == (0.5, 0.3, 0.2)


def test_env_json_maps_duplicate_and_respelled(monkeypatch):
    monkeypatch.setenv(
        "GS_SESSION_MULTIPLIERS", '{"london": 0, "london": 3}')
    assert _session_multipliers_from_env()["london"] == 1.0
    for raw in ('{"london\\u200b": 0}', '{"LONDON": 0}',
                '{"unknown_session": 3}'):
        monkeypatch.setenv("GS_SESSION_MULTIPLIERS", raw)
        out = _session_multipliers_from_env()
        assert out["london"] == 1.0 and len(out) == 6, raw
    monkeypatch.setenv("GS_SESSION_MULTIPLIERS",
                       '{"london": 0.5}')
    assert _session_multipliers_from_env()["london"] == 0.5

    monkeypatch.setenv("GS_TIME_EXIT_BARS",
                       '{"range": 1, "range": 10000}')
    assert _time_exit_bars_from_env()["range"] == 48
    for raw in ('{"range\\u200b": 1}', '{"": 1}',
                '{"RANGE": 1}'):
        monkeypatch.setenv("GS_TIME_EXIT_BARS", raw)
        assert _time_exit_bars_from_env()["range"] == 48, raw
    monkeypatch.setenv("GS_TIME_EXIT_BARS", '{"range": 10}')
    assert _time_exit_bars_from_env() == {"range": 10}


def test_runner_validate_lying_and_aliasing(tmp_path):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        max_positions=_LieInt(99), friday_close_hour=_LieInt(99),
        ladder_enabled=_LieStr("false"),
        friday_close_action=_EqStr("evil"),
        disabled_playbooks=[REAL + "\u200b"])
    assert cfg.max_positions == 3
    assert type(cfg.max_positions) is int
    assert cfg.friday_close_hour == 15
    assert cfg.ladder_enabled is False
    assert cfg.friday_close_action == "hold"
    assert REAL in cfg.disabled_playbooks

    te = {"range": _LieInt(99999)}
    cfg = MT5RunnerConfig(journal_path=tmp_path / "j.jsonl",
                          time_exit_bars=te)
    assert cfg.time_exit_bars["range"] == 48
    te2 = {"range": 10}
    cfg = MT5RunnerConfig(journal_path=tmp_path / "j.jsonl",
                          time_exit_bars=te2)
    te2["range"] = 10000  # external alias must not move cfg
    assert cfg.time_exit_bars == {"range": 10}
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "j.jsonl",
        session_multipliers=_LieDict(london=3.0))
    assert cfg.session_multipliers["london"] == 3.0


# ---------------------------------------------------------- dotenv
def _dotenv(tmp_path, monkeypatch, data):
    env_file = tmp_path / ".env"
    if isinstance(data, bytes):
        env_file.write_bytes(data)
    else:
        env_file.write_text(data)
    monkeypatch.setattr(run_mt5, "_dotenv_path", lambda: env_file)
    return env_file


def test_dotenv_near_miss_key_loud_not_loaded(
        tmp_path, monkeypatch, capsys):
    _dotenv(tmp_path, monkeypatch,
            "ＧＳ_TELEGRAM_CHAT_ID=123\n"
            "GS_TELEGRAM_CHAT_ID\u200b=456\n"
            "GS_FRIDAY_CLOSE_HOUR＝16\n"
            "GS_SYMBOL=XAU\u200bUSD\n")
    assert run_mt5._load_dotenv() == 0
    out = capsys.readouterr().out
    assert "skipped" in out
    assert "GS_TELEGRAM_CHAT_ID" not in os.environ


def test_dotenv_symlink_shapes(tmp_path, monkeypatch, capsys):
    target = tmp_path / "real.env"
    target.write_text("GS_FRIDAY_CLOSE_HOUR=15\n")
    link = tmp_path / ".env"
    link.symlink_to(target)
    monkeypatch.setattr(run_mt5, "_dotenv_path", lambda: link)
    assert run_mt5._load_dotenv() == 1
    assert os.environ["GS_FRIDAY_CLOSE_HOUR"] == "15"

    monkeypatch.delenv("GS_FRIDAY_CLOSE_HOUR")
    link.unlink()
    link.symlink_to(tmp_path / "gone.env")
    assert run_mt5._load_dotenv() == 0
    assert "skipped" in capsys.readouterr().out


# -------------------------------------------------------- composed
def test_owner_live_shapes_still_load(tmp_path, monkeypatch):
    _dotenv(tmp_path, monkeypatch,
            "GS_TELEGRAM_ALERT_CHAT_IDS=8858363750\n"
            "GS_FRIDAY_CLOSE_HOUR=15\n")
    assert run_mt5._load_dotenv() == 2
    assert os.environ["GS_TELEGRAM_ALERT_CHAT_IDS"] \
        == "8858363750"
    cfg = MT5RunnerConfig.from_env(
        journal_path=tmp_path / "j.jsonl")
    assert cfg.friday_close_hour == 15
    assert cfg.allow_live is False
    assert cfg.max_positions == 3
    assert _is_proven_demo({"trade_mode": 0}) is True
    assert _is_proven_demo({"trade_mode": 2}) is False
    store = mc.LiveConfigStore(tmp_path / "mt5_config.json")
    store.save({"paused": False, "max_layers": 3,
                "disabled_playbooks": []})
    assert store.load()["paused"] is False
    snap = store.snapshot_from(SimpleNamespace(
        layer_max_layers=3, manipulation_filter=True,
        pending_expiry_bars=4, monthly_target=None,
        disabled_playbooks=(), paused=False, risk_pct=0.02))
    assert snap["paused"] is False and snap["risk_pct"] == 0.02
