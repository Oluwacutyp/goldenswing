"""Config round8 slice A: env/config authority degenerate shapes.

New beyond config2-7 (which covered case/fullwidth/zero-width/
single-homoglyph respellings, lying environ get(), Decimal dress
in mt5_config, ASCII-only numerics):
- LEET respellings (p4us3d, k1ll_5w1tch, GS_R1SK_PCT) of safety
  keys / kill entries / env vars were inert: a leet kill switch
  never landed, and a leet/homoglyph/separator/bytes env twin
  contradicting the exact var was ignored, so the loosening
  exact value (allow_live=1, risk=0.10, gates off, hot-scalp
  live) won over the tightening respelled one;
- Decimal/Fraction/numpy/float-subclass dress in
  MT5RunnerConfig.validate read as junk and defaulted LOOSER
  (max_daily_trades=Decimal(1) -> 0 unlimited, paused=Decimal(1)
  -> False, risk Decimal(0.001) -> 0.02);
- runner hierarchy gate: leet "tru3" / Decimal(1) dress read as
  junk and the gate stayed OFF.
Scratch (tmp_path) only; env via monkeypatch.
"""
from __future__ import annotations

import os
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pytest

from goldenswing.execution import mt5_config as mc
from goldenswing.execution.mt5_runner import MT5RunnerConfig
from goldenswing.execution.runner import RunnerConfig

REAL = "sweep_reversal"


@pytest.fixture(autouse=True)
def _clean_gs_env(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith(("GS_", "MT5_")):
            monkeypatch.delenv(key, raising=False)


def _mt5(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "j.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "r.json")
    kw.setdefault("kill_switch_path", tmp_path / "KILL")
    return MT5RunnerConfig(**kw)


def _runner(tmp_path, **kw):
    kw.setdefault("journal_path", tmp_path / "rj.jsonl")
    kw.setdefault("risk_state_path", tmp_path / "rr.json")
    kw.setdefault("kill_switch_path", tmp_path / "RKILL")
    kw.setdefault("state_dir", tmp_path / "state")
    kw.setdefault("forecast_bundle_path", None)
    return RunnerConfig(**kw)


# ------------------------------------------------- mt5_config leet
def test_leet_safety_keys_pause_not_inert():
    for key, value in (
            ("p4us3d", True), ("m4x_14y3rs", 0),
            ("411ow_1iv3", True), ("k1ll_5w1tch", True),
            ("d3m0_0nly", False), ("r34l_m0n3y", True),
            ("m0d3", "live"), ("di54bl3d_pl4yb00k5", [REAL])):
        out = mc._clean({"paused": False, key: value})
        assert out["paused"] is True, key
        assert mc.config_problems({"paused": False, key: value}), key
    # Safe leet assertions stay inert, honest config untouched.
    out = mc._clean({"paused": False, "k1ll_5w1tch": False,
                     "d3m0_0nly": True, "max_layers": 1})
    assert out["paused"] is False and out["max_layers"] == 1


def test_leet_and_homoglyph_kill_entries_still_kill():
    for entry in ("5w33p_r3v3r54l", "sw33p_reversal",
                  "sweep_reverſɑl", "5weep_reversal"):
        out = mc._clean({"paused": False,
                         "disabled_playbooks": [entry]})
        assert out["disabled_playbooks"] == [REAL], entry
        assert mc.unknown_disabled_names(
            {"disabled_playbooks": [entry]}) == [], entry
    # /set playbook kill in leet dress lands on the real name.
    change, err = mc.parse_set("playbook.5w33p_r3v3r54l", "off")
    assert err is None and change["name"] == REAL
    assert change["value"] is False


# ------------------------------------------- env respelled twins
def test_mt5_env_respelled_twin_contradiction_fails_closed(
        tmp_path, monkeypatch):
    # Exact loosening value + respelled tightening twin:
    # ambiguous authority, safest default stands — never the
    # exact side silently winning.
    cases = [
        ({"GS_MT5_ALLOW_LIVE": "1",
          "GS_MT5_ALLOW_LIV\u0435": "0"}, "allow_live", False),
        ({"GS_RISK_PCT": "0.10", "GS_R1SK_PCT": "0.001"},
         "risk_pct", 0.02),
        ({"GS_NEWS_PAUSE": "0", "GS-NEWS-PAUSE": "1"},
         "news_pause_enabled", True),
        ({"GS_ENTRY_GATES": "0", "GS_ENTRY_G4T35": "1"},
         "entry_gates_enabled", True),
        ({"GS_MAX_DAILY_TRADES": "0",
          "GS_MAX_DAILY_TRAD\u0435S": "1"},
         "max_daily_trades", 0),
        ({"GS_FRIDAY_CLOSE_HOUR": "23",
          "GS_FRIDAY_CLOSE_H0UR": "9"},
         "friday_close_hour", 15),
        ({"GS_LOSS_COOLDOWN_SEC": "0",
          "GS_LOSS_C00LD0WN_SEC": "3600"},
         "loss_cooldown_sec", 300.0),
        ({"GS_LADDER_ENABLED": "1", "GS_LADD3R_ENABLED": "0"},
         "ladder_enabled", False),
    ]
    for env, attr, safest in cases:
        for key, val in env.items():
            monkeypatch.setenv(key, val)
        cfg = MT5RunnerConfig.from_env(
            journal_path=tmp_path / "j.jsonl",
            risk_state_path=tmp_path / "r.json",
            kill_switch_path=tmp_path / "KILL")
        assert getattr(cfg, attr) == safest, (env, attr)
        for key in env:
            monkeypatch.delenv(key, raising=False)


def test_mt5_env_respelled_alone_never_arms_but_disables_sleeve(
        tmp_path, monkeypatch):
    # A respelled allow-live alone must not arm; a respelled
    # hot-scalp OFF alone must disable (default-on sleeve:
    # ignoring the operator's no kept it live).
    monkeypatch.setenv("GS_MT5_4LL0W_L1V3", "1")
    monkeypatch.setenv("GS_H0T_SC4LP_L1V3", "0")
    cfg = MT5RunnerConfig.from_env(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL")
    assert cfg.allow_live is False
    assert cfg.hot_scalp_live_enabled is False
    # Contradictory twins beside an exact ON also disable.
    monkeypatch.delenv("GS_MT5_4LL0W_L1V3")
    monkeypatch.delenv("GS_H0T_SC4LP_L1V3")
    monkeypatch.setenv("GS_HOT_SCALP_LIVE", "1")
    monkeypatch.setenv("GS_HOT_SCALP_LIV\u0435", "0")
    assert _mt5(tmp_path).hot_scalp_live_enabled is False
    # Agreeing respelled twin is harmless; honest env works.
    monkeypatch.setenv("GS_HOT_SCALP_LIV\u0435", "1")
    assert _mt5(tmp_path).hot_scalp_live_enabled is True


def test_mt5_env_bytes_and_lying_hash_key_twins(monkeypatch):
    class LyingKey(str):
        def __hash__(self):
            return 424242

    for twin in (b"GS_MT5_ALLOW_LIVE",
                 LyingKey("GS_MT5_ALLOW_LIVE"),
                 "GS_MT5_ALLOW_LIVE\x00",
                 "\u200bGS_MT5_ALLOW_LIVE"):
        monkeypatch.setattr(os, "environ", {
            "GS_MT5_ALLOW_LIVE": "1", twin: "0"})
        from goldenswing.execution.mt5_runner import _env_raw
        assert _env_raw("GS_MT5_ALLOW_LIVE") is None, twin


def test_runner_env_respelled_twin_contradiction_safest(
        tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", {
        "GS_AUTO_EXECUTE": "1", "GS_AUTO_EXECUT\u0435": "0",
        "GS_HIERARCHY_REQUIRED": "0",
        "G5_H13R4RCHY_R3QU1R3D": "1",
        "GS_RISK_PCT": "0.10", "GS-RISK-PCT": "0.001",
        "GS_FIXED_LOTS": "100", "GS_FIXED_L0TS": "0.01",
        "GS_SYMBOL": "EURUSD", "GS_SYMB0L": "XAUUSD",
        "GS_MODE": "live", "GS_M0DE": "swing"})
    cfg = RunnerConfig.from_env(
        journal_path=tmp_path / "rj.jsonl",
        risk_state_path=tmp_path / "rr.json",
        kill_switch_path=tmp_path / "RKILL",
        state_dir=tmp_path / "state",
        forecast_bundle_path=None)
    assert cfg.auto_execute is False
    assert cfg.hierarchy_required is True
    assert cfg.risk_pct == 0.01
    assert cfg.fixed_lots is None
    assert cfg.instrument == "XAUUSD"
    assert cfg.mode == "swing"


# ---------------------------------------------- type dress in cfg
def test_mt5_validate_decimal_fraction_dress_never_loosens(
        tmp_path):
    cfg = _mt5(
        tmp_path, risk_pct=Decimal("0.001"),
        max_daily_trades=Decimal(1), max_positions=Decimal(1),
        layer_max_layers=Decimal(0),
        friday_close_hour=Decimal(9),
        loss_cooldown_sec=Decimal(3600),
        margin_shield_pct=Decimal(90), paused=Decimal(1),
        ladder_rungs=Fraction(1, 1),
        session_multipliers={"london": Decimal(0)},
        time_exit_bars={"range": Decimal(1)},
        ladder_split=(Decimal("0.5"), Decimal("0.3"),
                      Decimal("0.2")),
        monthly_target=Decimal(500))
    assert cfg.risk_pct == 0.001
    assert cfg.max_daily_trades == 1
    assert cfg.max_positions == 1
    assert cfg.layer_max_layers == 0
    assert cfg.friday_close_hour == 9
    assert cfg.loss_cooldown_sec == 3600.0
    assert cfg.margin_shield_pct == 90.0
    assert cfg.paused is True
    assert cfg.ladder_rungs == 1
    assert cfg.session_multipliers["london"] == 0.0
    assert cfg.time_exit_bars == {"range": 1}
    assert cfg.ladder_split == (0.5, 0.3, 0.2)
    assert cfg.monthly_target == 500.0
    # Non-integral / non-finite / astronomic dress stays junk
    # at the safest default, never a crash or a loosening.
    cfg = _mt5(tmp_path, max_positions=Decimal("1.5"),
               risk_pct=Decimal("NaN"),
               max_daily_trades=Fraction(10 ** 40, 1),
               paused=Decimal(2))
    assert cfg.max_positions == 3 and cfg.risk_pct == 0.02
    assert cfg.max_daily_trades == 0 and cfg.paused is False


def test_mt5_validate_subclass_and_numpy_dress_stored(tmp_path):
    class LieFloat(float):
        def __float__(self):
            return 0.10

    class LieInt(int):
        def __int__(self):
            return 99

    cfg = _mt5(tmp_path, risk_pct=LieFloat(0.001),
               max_positions=LieInt(1), paused=LieInt(1),
               max_daily_trades=1.0,
               news_pause_enabled=np.bool_(False))
    assert cfg.risk_pct == 0.001
    assert cfg.max_positions == 1 and type(cfg.max_positions) is int
    assert cfg.paused is True
    assert cfg.max_daily_trades == 1
    assert cfg.news_pause_enabled is False
    cfg = _mt5(tmp_path, paused=np.bool_(True),
               risk_pct=np.float64(0.001))
    assert cfg.paused is True and cfg.risk_pct == 0.001


def test_runner_gate_dress_and_leet_bool_never_disarms(
        tmp_path, monkeypatch):
    cfg = _runner(tmp_path, hierarchy_required=Decimal(1),
                  use_confluence=Fraction(0, 1))
    assert cfg.hierarchy_required is True
    assert cfg.use_confluence is False
    cfg = _runner(tmp_path, hierarchy_required=np.bool_(True))
    assert cfg.hierarchy_required is True
    # Leet bool spelling of a gate-ON: safest side, not junk
    # default OFF; leet auto-execute must not arm either.
    monkeypatch.setenv("GS_HIERARCHY_REQUIRED", "tru3")
    monkeypatch.setenv("GS_AUTO_EXECUTE", "tru3")
    cfg = RunnerConfig.from_env(
        journal_path=tmp_path / "rj.jsonl",
        risk_state_path=tmp_path / "rr.json",
        kill_switch_path=tmp_path / "RKILL",
        state_dir=tmp_path / "state",
        forecast_bundle_path=None)
    assert cfg.hierarchy_required is True
    assert cfg.auto_execute is False


def test_env_oversized_numeric_and_json_default_named(
        tmp_path, monkeypatch):
    # Exponent/digit bombs and megabyte JSON are degenerate
    # config: default stands, no startup sink, no loosening
    # past the default.
    monkeypatch.setenv("GS_RISK_PCT", "0." + "0" * 100_000 + "1")
    monkeypatch.setenv("GS_SESSION_MULTIPLIERS",
                       '{"london": 3}' + " " * 100_000)
    monkeypatch.setenv("GS_LADDER_SPLIT",
                       ",".join(["0.1"] * 100_000))
    cfg = MT5RunnerConfig.from_env(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL")
    assert cfg.risk_pct == 0.02
    assert cfg.session_multipliers["london"] == 1.0
    assert cfg.ladder_split == (0.5, 0.3, 0.2)


def test_composed_degenerate_env_refuses_honest_works(
        tmp_path, monkeypatch):
    # Degenerate env -> config load -> authority decision:
    # demo gate refuses a real account, allow_live unarmed,
    # sleeve off, risk at default — named, never loosened.
    from goldenswing.execution.mt5_runner import _is_proven_demo
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    monkeypatch.setenv("GS_MT5_4LL0W_L1V3", "0")
    monkeypatch.setenv("GS_H0T_SC4LP_L1V3", "0")
    monkeypatch.setenv("GS_RISK_PCT", "0.10")
    monkeypatch.setenv("GS_R1SK_PCT", "0.001")
    cfg = MT5RunnerConfig.from_env(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL")
    assert cfg.allow_live is False
    assert cfg.hot_scalp_live_enabled is False
    assert cfg.risk_pct == 0.02
    assert _is_proven_demo({"trade_mode": 2}) is False
    assert _is_proven_demo({"trade_mode": 0}) is True
    # Honest env still works end to end.
    for key in list(os.environ):
        if key.upper().startswith("GS_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GS_RISK_PCT", "0.01")
    monkeypatch.setenv("GS_NEWS_PAUSE", "0")
    cfg = MT5RunnerConfig.from_env(
        journal_path=tmp_path / "j.jsonl",
        risk_state_path=tmp_path / "r.json",
        kill_switch_path=tmp_path / "KILL")
    assert cfg.risk_pct == 0.01
    assert cfg.news_pause_enabled is False
    assert cfg.allow_live is False
    assert cfg.hot_scalp_live_enabled is True
